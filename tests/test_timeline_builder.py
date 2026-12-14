"""Unit tests for project_model + timeline_builder (no Resolve required).

The Resolve API surface is mocked. The integration test that actually drives
a running Resolve lives in ``scripts/build_demo_timeline.py``.
"""

from __future__ import annotations

import os
import sys
import wave
from unittest.mock import MagicMock, call as mock_call

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from slideshow import timeline_builder as tb
from slideshow import audio_analysis
from slideshow.layout import (
    LOWER_TRACK,
    PlacedClip,
    SEGMENT_BODY,
    SEGMENT_HEAD,
    TimelineLayout,
)
from slideshow.project_model import (
    AudioSettings,
    FramingSettings,
    MediaItem,
    MotionChoice,
    SlideshowProject,
    TitleSpec,
    TransitionChoice,
)
from slideshow.resolve_bridge import ResolveContext
from slideshow.resolve_music import prepare_music


# --------------------------------------------------------------------------- #
# project_model
# --------------------------------------------------------------------------- #

def test_slideshow_project_from_paths_creates_items():
    proj = SlideshowProject.from_paths(["a.jpg", "b.jpg", "c.jpg"])
    assert [i.path for i in proj.items] == ["a.jpg", "b.jpg", "c.jpg"]
    assert proj.default_item_duration_seconds == 4.0


def test_effective_duration_prefers_item_override():
    proj = SlideshowProject(default_item_duration_seconds=4.0)
    item_default = MediaItem(path="x.jpg")
    item_custom = MediaItem(path="y.jpg", duration_seconds=7.5)
    item_zero = MediaItem(path="z.jpg", duration_seconds=0)
    assert proj.effective_duration(item_default) == 4.0
    assert proj.effective_duration(item_custom) == 7.5
    assert proj.effective_duration(item_zero) == 4.0  # 0 → fall back to default


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "seconds, fps, expected",
    [
        (1.0, 24.0, 24),
        (0.5, 24.0, 12),
        (4.0, 30.0, 120),
        (0.0, 24.0, 1),    # clamps to at least 1 frame
        (-1.0, 24.0, 1),
        (1.0 / 24.0, 24.0, 1),  # one-frame slide
        (0.999999, 24.0, 24),   # rounding
    ],
)
def test_seconds_to_frames(seconds, fps, expected):
    assert tb._seconds_to_frames(seconds, fps) == expected


def test_timeline_fps_uses_project_setting():
    proj = MagicMock()
    proj.GetSetting.return_value = "29.97"
    assert tb._timeline_fps(proj) == pytest.approx(29.97)
    proj.GetSetting.assert_called_once_with("timelineFrameRate")


def test_timeline_fps_falls_back_when_setting_invalid():
    proj = MagicMock()
    proj.GetSetting.return_value = None
    assert tb._timeline_fps(proj, fallback=24.0) == 24.0
    proj.GetSetting.return_value = "bogus"
    assert tb._timeline_fps(proj, fallback=25.0) == 25.0


def _fake_pool(available=(), existing=()):
    """A mocked MediaPool whose ImportMedia handles one path per call.

    ``available`` are paths Resolve can import; ``existing`` are paths already
    sitting in the pool (which ``ImportMedia`` refuses to import again).
    """
    pool = MagicMock()

    def _clip(path):
        m = MagicMock()
        m.GetClipProperty.side_effect = lambda prop: (
            path if prop == "File Path" else os.path.basename(path)
        )
        return m

    existing_clips = [_clip(p) for p in existing]
    root = MagicMock()
    root.GetClipList.return_value = existing_clips
    root.GetSubFolderList.return_value = []
    pool.GetRootFolder.return_value = root

    made = {p: _clip(p) for p in available}

    def _import(paths):
        assert len(paths) == 1, (
            "ImportMedia must be called with exactly one path per call, "
            "or Resolve collapses consecutive stills into an image sequence"
        )
        clip = made.get(paths[0])
        return [clip] if clip is not None else []

    pool.ImportMedia.side_effect = _import
    return pool


def test_import_media_preserves_input_order():
    paths = ["D:/abs/a.jpg", "D:/abs/b.jpg", "D:/abs/c.jpg"]
    pool = _fake_pool(available=paths)

    result = tb._import_media(pool, [r"D:\abs\a.jpg", r"D:\abs\b.jpg", r"D:\abs\c.jpg"])

    assert [r.GetClipProperty("File Path") for r in result] == paths
    for call in pool.ImportMedia.call_args_list:
        assert all("\\" not in p for p in call[0][0])


def test_import_media_imports_one_path_per_call():
    """Batching several consecutive stills makes Resolve build an image sequence."""
    paths = ["D:/abs/DSCF0043.JPG", "D:/abs/DSCF0044.JPG", "D:/abs/DSCF0045.JPG"]
    pool = _fake_pool(available=paths)

    tb._import_media(pool, paths)

    assert pool.ImportMedia.call_count == 3
    assert [c[0][0] for c in pool.ImportMedia.call_args_list] == [[p] for p in paths]


def test_import_media_reuses_clips_already_in_the_pool():
    pool = _fake_pool(available=["D:/abs/new.jpg"], existing=["D:/abs/old.jpg"])

    result = tb._import_media(pool, [r"D:\abs\old.jpg", r"D:\abs\new.jpg"])

    assert all(r is not None for r in result)
    # The pre-existing clip must not be re-imported.
    assert pool.ImportMedia.call_count == 1
    assert pool.ImportMedia.call_args[0][0] == ["D:/abs/new.jpg"]


def test_import_media_reports_missing_as_none():
    pool = _fake_pool(available=["D:/abs/present.jpg"])

    result = tb._import_media(pool, [r"D:\abs\present.jpg", r"D:\abs\missing.jpg"])

    assert result[0] is not None
    assert result[1] is None


def test_normalize_for_resolve_uses_forward_slashes():
    out = tb._normalize_for_resolve(r"C:\foo\bar\baz.jpg")
    assert "\\" not in out
    assert out.endswith("/foo/bar/baz.jpg")


def test_motion_is_sliced_with_interpolated_values_for_each_segment():
    project = SlideshowProject.from_paths(
        ["a.jpg", "b.jpg"],
        default_motion=MotionChoice(kind="pan", direction="left"),
    )
    layout = TimelineLayout(
        fps=24.0,
        transitions=[TransitionChoice(kind="dissolve", duration_frames=24)],
    )
    head = PlacedClip(
        index=1,
        track_index=2,
        record_frame=72,
        length_frames=24,
        segment=SEGMENT_HEAD,
    )
    body = PlacedClip(
        index=1,
        track_index=1,
        record_frame=96,
        length_frames=68,
        segment=SEGMENT_BODY,
    )
    # The fitted slide is four frames shorter than the project default.
    layout.clips = [head, body]

    head_motion = tb.TimelineBuilder._motion_for_segment(
        project, layout, head, fps=24.0
    )
    body_motion = tb.TimelineBuilder._motion_for_segment(
        project, layout, body, fps=24.0
    )

    assert head_motion is not None
    assert body_motion is not None
    assert head_motion.center[0][0] == 0
    assert head_motion.center[-1][0] == 24
    assert body_motion.center[0][0] == 0
    assert body_motion.center[-1][0] == 68
    assert head_motion.center[-1][1] == body_motion.center[0][1]
    assert head_motion.center[0][1][0] > body_motion.center[0][1][0] > 0.5
    assert body_motion.center[-1][1] == pytest.approx((0.5, 0.5))


# --------------------------------------------------------------------------- #
# TimelineBuilder
# --------------------------------------------------------------------------- #

def _wire_mock_context(*, fps="24"):
    """Build a mocked ResolveContext with the call graph the builder needs."""
    ctx = ResolveContext(resolve=MagicMock())

    project = MagicMock()
    project.GetSetting.return_value = fps

    media_pool = MagicMock()
    root_folder = MagicMock()
    root_folder.GetSubFolderList.return_value = []
    root_folder.GetClipList.return_value = []
    media_pool.GetRootFolder.return_value = root_folder

    new_folder = MagicMock()
    media_pool.AddSubFolder.return_value = new_folder

    timeline = MagicMock()
    timeline.GetName.return_value = "Slideshow"
    timeline.GetTrackCount.return_value = 1
    timeline.GetStartFrame.return_value = 0
    media_pool.CreateTimelineFromClips.return_value = timeline
    media_pool.CreateEmptyTimeline.return_value = timeline
    media_pool.AppendToTimeline.side_effect = lambda infos: [
        MagicMock(name="timeline-item") for _ in infos
    ]

    ctx.resolve.GetProjectManager.return_value.GetCurrentProject.return_value = project
    project.GetMediaPool.return_value = media_pool

    return ctx, project, media_pool, new_folder, timeline


def _mock_media(names):
    """Wire a pool's ImportMedia to serve one clip per call, in order."""
    items = []
    for name in names:
        m = MagicMock()
        m.GetClipProperty.return_value = name
        items.append(m)
    return items


def _serve_one_at_a_time(pool, items):
    queue = list(items)
    pool._served = list(items)
    pool.ImportMedia.side_effect = lambda paths: [queue.pop(0)] if queue else []


def test_builder_creates_subfolder_and_imports_media():
    ctx, project, mp, new_folder, timeline = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["a.jpg", "b.jpg"]))

    proj = SlideshowProject.from_paths([r"D:\abs\a.jpg", r"D:\abs\b.jpg"], name="Demo")

    out = tb.TimelineBuilder(proj, context=ctx, overlap=False).build()

    assert out.timeline is timeline
    mp.AddSubFolder.assert_called_once()
    mp.SetCurrentFolder.assert_called_once_with(new_folder)
    # One call per path, never batched (image-sequence auto-detection).
    assert mp.ImportMedia.call_count == 2
    for call in mp.ImportMedia.call_args_list:
        paths = call[0][0]
        assert len(paths) == 1
        assert "\\" not in paths[0]

    args, _ = mp.CreateTimelineFromClips.call_args
    assert args[0] == "Demo"
    clip_infos = args[1]
    assert len(clip_infos) == 2
    assert clip_infos[0]["mediaType"] == 1
    # default duration is 4.0s at 24 fps → 96 frames, mark out inclusive = 95
    assert mp._served[0].SetMarkInOut.call_args[0] == (0, int(4.0 * 24) - 1, "video")


def test_builder_raises_when_import_partially_fails():
    ctx, project, mp, _new, _tl = _wire_mock_context()

    found = MagicMock()
    found.GetClipProperty.return_value = "a.jpg"
    _serve_one_at_a_time(mp, [found])

    proj = SlideshowProject.from_paths([r"D:\abs\a.jpg", r"D:\abs\missing.jpg"])
    with pytest.raises(RuntimeError, match="Failed to import"):
        tb.TimelineBuilder(proj, context=ctx).build()


def test_builder_raises_on_empty_project():
    ctx, *_ = _wire_mock_context()
    with pytest.raises(ValueError, match="no items"):
        tb.TimelineBuilder(SlideshowProject(), context=ctx).build()


def test_builder_raises_when_resolve_returns_no_timeline():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    mp.CreateTimelineFromClips.return_value = None
    _serve_one_at_a_time(mp, _mock_media(["a.jpg"]))

    proj = SlideshowProject.from_paths([r"D:\abs\a.jpg"])
    with pytest.raises(RuntimeError, match="returned None"):
        tb.TimelineBuilder(proj, context=ctx, overlap=False).build()


def test_builder_raises_when_empty_timeline_creation_fails():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    mp.CreateEmptyTimeline.return_value = None
    _serve_one_at_a_time(mp, _mock_media(["a.jpg"]))

    proj = SlideshowProject.from_paths([r"D:\abs\a.jpg"])
    with pytest.raises(RuntimeError, match="CreateEmptyTimeline"):
        tb.TimelineBuilder(proj, context=ctx).build()


def test_builder_reuses_existing_subfolder():
    ctx, project, mp, _new, _tl = _wire_mock_context()

    existing = MagicMock()
    existing.GetName.return_value = "SlideShowCreator"
    mp.GetRootFolder.return_value.GetSubFolderList.return_value = [existing]
    _serve_one_at_a_time(mp, _mock_media(["a.jpg"]))

    proj = SlideshowProject.from_paths([r"D:\abs\a.jpg"])
    tb.TimelineBuilder(proj, context=ctx).build()

    mp.AddSubFolder.assert_not_called()
    mp.SetCurrentFolder.assert_called_once_with(existing)


def test_per_item_duration_overrides_default():
    ctx, project, mp, _new, _tl = _wire_mock_context(fps="30")
    _serve_one_at_a_time(mp, _mock_media(["a.jpg", "b.jpg"]))

    proj = SlideshowProject(
        name="X",
        items=[
            MediaItem(path=r"D:\abs\a.jpg", duration_seconds=2.0),
            MediaItem(path=r"D:\abs\b.jpg"),  # falls back to default
        ],
        default_item_duration_seconds=3.0,
    )
    tb.TimelineBuilder(proj, context=ctx, overlap=False).build()

    clip_infos = mp.CreateTimelineFromClips.call_args[0][1]
    assert len(clip_infos) == 2
    # Duration is carried by the mark in/out, not startFrame/endFrame.
    marks = [c.SetMarkInOut.call_args[0] for c in mp._served]
    assert marks == [(0, int(2.0 * 30) - 1, "video"), (0, int(3.0 * 30) - 1, "video")]
    # ...and the marks are cleared again so the user's pool is left alone.
    for clip in mp._served:
        clip.ClearMarkInOut.assert_called_once()


# --------------------------------------------------------------------------- #
# Overlapping layout
# --------------------------------------------------------------------------- #

def _overlap_project(count=3, *, kind="dissolve", frames=24):
    return SlideshowProject(
        name="Demo",
        items=[MediaItem(path="D:\\abs\\s{0}.jpg".format(i)) for i in range(count)],
        default_transition=TransitionChoice(kind=kind, duration_frames=frames),
    )


def test_overlapping_build_splits_slides_across_two_tracks():
    ctx, project, mp, _new, timeline = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(
        ["s0.jpg", "s1.jpg", "s2.jpg"]
    ))

    result = tb.TimelineBuilder(_overlap_project(), context=ctx).build()

    project.SetCurrentTimeline.assert_called_once_with(timeline)
    infos = [call.args[0][0] for call in mp.AppendToTimeline.call_args_list]
    # Slide 0 is whole on V1; slides 1 and 2 split into a V2 head (the
    # overlap window) and a V1 body that keeps the lower track contiguous.
    assert [i["trackIndex"] for i in infos] == [1, 2, 1, 2, 1]
    assert [i["recordFrame"] for i in infos] == [0, 72, 96, 144, 168]
    # Length rides on the pool item's mark in/out, not the clipInfo. Each
    # split slide is marked twice — once per segment — hence the last mark
    # on slides 1 and 2 is the body length.
    marks = [c.SetMarkInOut.call_args[0] for c in mp._served]
    assert marks == [(0, 95, "video"), (0, 71, "video"), (0, 71, "video")]
    assert result.layout.total_frames == 240
    assert len(result.timeline_items) == 5


def test_overlapping_build_offsets_record_frames_by_timeline_start():
    """recordFrame is absolute, and Resolve timelines start at 01:00:00:00.

    Without the offset the clips land an hour before the timeline start:
    they exist and the track header counts them, but nothing is visible and
    playback does nothing.
    """
    ctx, project, mp, _new, timeline = _wire_mock_context()
    timeline.GetStartFrame.return_value = 86400
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))

    tb.TimelineBuilder(_overlap_project(), context=ctx).build()

    infos = [call.args[0][0] for call in mp.AppendToTimeline.call_args_list]
    assert [i["recordFrame"] for i in infos] == [
        86400, 86472, 86496, 86544, 86568
    ]


@pytest.fixture
def music_path(tmp_path):
    path = tmp_path / "music.wav"
    with wave.open(str(path), "wb") as music:
        music.setparams((1, 2, 8000, 0, "NONE", ""))
        music.writeframes(b"\0\0" * 32000)
    return path


def test_cached_music_drives_video_placement_and_has_its_own_a1_item(music_path, monkeypatch):
    ctx, _, mp, _, timeline = _wire_mock_context()
    timeline.GetStartFrame.return_value = 86400
    timeline.GetTrackCount.side_effect = lambda kind: 2 if kind == "video" else 0
    _serve_one_at_a_time(mp, _mock_media(["a.jpg", "b.jpg", "music.wav"]))
    project = _overlap_project(2)
    project.audio = AudioSettings(str(music_path), beat_sync_enabled=True, snap_to="onset")
    with pytest.raises(ValueError, match="Cannot read beat cache"):
        tb.TimelineBuilder(project, context=ctx).build()
    mp.ImportMedia.assert_not_called()
    mp.CreateEmptyTimeline.assert_not_called()
    analysis = audio_analysis.AudioAnalysis(4, 120, [3.5], [3.5], [3.25])
    monkeypatch.setattr(audio_analysis, "_analyze", lambda track: analysis)
    audio_analysis.analyze_soundtrack(project.audio)
    monkeypatch.setattr(audio_analysis, "_analyze", lambda track: pytest.fail("reanalyzed"))
    result = tb.TimelineBuilder(project, context=ctx).build()
    infos = [call.args[0][0] for call in mp.AppendToTimeline.call_args_list]
    assert [i["recordFrame"] for i in infos[:-1]] == [86400, 86466, 86490]
    assert result.layout.total_frames == 168
    timeline.AddTrack.assert_called_once_with("audio", "stereo")
    assert infos[-1] == {
        "mediaPoolItem": mp._served[2], "mediaType": 2, "trackIndex": 1, "recordFrame": 86400
    }
    assert mp.ImportMedia.call_args.args[0] == [music_path.as_posix()]
    assert result.soundtrack_item is not None
    assert result.media_items == mp._served[:2]
    assert len(result.timeline_items) == len(result.layout.clips) == 3
    mp._served[2].ClearMarkInOut.assert_not_called()


def test_flat_build_fades_music_to_fitted_length_without_beat_cache(music_path):
    ctx, _, mp, _, timeline = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["a.jpg", "b.jpg", "music.wav"]))
    project = _overlap_project(2)
    project.soundtrack_path = str(music_path)
    project.target_total_duration_seconds = 3
    result = tb.TimelineBuilder(project, context=ctx, overlap=False).build()
    assert [clip.length_frames for clip in result.layout.clips] == [36, 36]
    timeline.AddTrack.assert_not_called()
    with wave.open(mp.ImportMedia.call_args.args[0][0], "rb") as faded:
        assert faded.getnframes() == 24000
    assert mp.AppendToTimeline.call_args.args[0][0]["mediaType"] == 2


def test_overlapping_build_tolerates_unreadable_start_frame():
    ctx, project, mp, _new, timeline = _wire_mock_context()
    timeline.GetStartFrame.side_effect = RuntimeError("nope")
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))

    tb.TimelineBuilder(_overlap_project(), context=ctx).build()

    infos = [call.args[0][0] for call in mp.AppendToTimeline.call_args_list]
    assert [i["recordFrame"] for i in infos] == [0, 72, 96, 144, 168]


def test_overlapping_build_adds_the_second_video_track():
    ctx, project, mp, _new, timeline = _wire_mock_context()
    timeline.GetTrackCount.return_value = 1
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg"]))

    tb.TimelineBuilder(_overlap_project(2), context=ctx).build()

    timeline.AddTrack.assert_called_once_with("video")


def test_no_extra_track_when_every_transition_is_a_cut():
    ctx, project, mp, _new, timeline = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg"]))

    proj = _overlap_project(2, kind="none", frames=0)
    proj.items[0].title = TitleSpec("  ")
    result = tb.TimelineBuilder(proj, context=ctx).build()

    timeline.AddTrack.assert_not_called()
    timeline.InsertFusionTitleIntoTimeline.assert_not_called()
    infos = [call.args[0][0] for call in mp.AppendToTimeline.call_args_list]
    assert [i["trackIndex"] for i in infos] == [1, 1]
    assert result.comps_applied == 0


def _text_plus_item(start, duration):
    item = MagicMock()
    item.GetStart.return_value = start
    item.GetDuration.return_value = duration
    item.GetTrackTypeAndIndex.return_value = ["video", 3]
    item.GetFusionCompNameList.return_value = ["Composition 1"]
    comp = item.LoadFusionCompByName.return_value
    tool = MagicMock()
    comp.GetToolList.return_value = {1: tool}
    inputs = {}

    def set_input(key, value):
        # Fusion reads a point back as a 1-based table, not a Python list.
        inputs[key] = dict(enumerate(value, 1)) if key == "Center" else value

    tool.SetInput.side_effect = set_input
    tool.GetInput.side_effect = inputs.get
    return item, inputs


@pytest.mark.parametrize("overlap, second_start", [(True, 72), (False, 96)])
def test_text_plus_overlays_use_relative_marks_and_leave_photo_items_aligned(
    overlap, second_start
):
    ctx, _, mp, _, timeline = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))
    proj = _overlap_project()
    proj.items[0].title = TitleSpec("Top", position="top", show_for_seconds=0.001)
    proj.items[1] = MediaItem(path=proj.items[1].path, title_text="Center")
    proj.items[2].title = TitleSpec("Bottom", position="bottom")
    timeline.GetStartFrame.return_value = 86400
    top, top_inputs = _text_plus_item(86400, 1)
    middle, middle_inputs = _text_plus_item(86400 + second_start, second_start)
    bottom, bottom_inputs = _text_plus_item(86400 + 2 * second_start, 96)
    timeline.InsertFusionTitleIntoTimeline.side_effect = [top, middle, bottom]

    def insert_track(track_type, options):
        assert timeline.InsertFusionTitleIntoTimeline.call_count == 3
        mp.AppendToTimeline.assert_not_called()
        return True

    timeline.AddTrack.side_effect = insert_track
    result = tb.TimelineBuilder(proj, context=ctx, overlap=overlap).build()

    assert timeline.SetMarkInOut.call_args_list == [
        mock_call(0, 0, "video"),
        mock_call(second_start, 2 * second_start - 1, "video"),
        mock_call(2 * second_start, 2 * second_start + 95, "video"),
    ]
    assert timeline.InsertFusionTitleIntoTimeline.call_args_list == [mock_call("Text+")] * 3
    assert timeline.AddTrack.call_args_list == [mock_call("video", {"index": 1})] * 2
    assert result.title_items == [top, middle, bottom]
    inputs = [top_inputs, middle_inputs, bottom_inputs]
    assert [(v["StyledText"], v["Center"]) for v in inputs] == [
        ("Top", {1: 0.5, 2: 0.85}),
        ("Center", {1: 0.5, 2: 0.5}),
        ("Bottom", {1: 0.5, 2: 0.15}),
    ]
    assert len(result.timeline_items) == len(result.layout.clips) == (5 if overlap else 3)
    assert len(result.transition_plans) == (2 if overlap else 0)
    assert result.comps_applied == (2 if overlap else 0)
    assert result.item_for_index(1) is result.timeline_items[1]


def test_unsupported_title_style_fails_before_import():
    ctx, _, mp, _, _ = _wire_mock_context()
    proj = _overlap_project(1)
    proj.items[0].title = TitleSpec("Caption", style="Other preset")

    with pytest.raises(ValueError, match="Other preset"):
        tb.TimelineBuilder(proj, context=ctx).build()
    mp.ImportMedia.assert_not_called()


@pytest.mark.parametrize("failure", ["insertion", "duration", "text", "track"])
def test_failed_title_placement_clears_marks_and_stops_before_photo_appends(failure):
    ctx, _, mp, _, timeline = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg"]))
    proj = _overlap_project(1)
    proj.items[0].title = TitleSpec("Caption")
    item, _ = _text_plus_item(0, 96)
    if failure == "insertion":
        item = None
    elif failure == "duration":
        item.GetDuration.return_value = 120
    elif failure == "text":
        comp = item.LoadFusionCompByName.return_value
        comp.GetToolList.return_value[1].SetInput.side_effect = None
    else:
        item.GetTrackTypeAndIndex.return_value = ["video", 1]
    timeline.InsertFusionTitleIntoTimeline.return_value = item

    with pytest.raises(RuntimeError, match="(?i)title|Text\\+"):
        tb.TimelineBuilder(proj, context=ctx).build()
    timeline.ClearMarkInOut.assert_called_once_with("video")
    mp.AppendToTimeline.assert_not_called()


def test_transitions_are_applied_to_every_touched_clip():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))

    result = tb.TimelineBuilder(_overlap_project(), context=ctx).build()

    assert len(result.transition_plans) == 2
    assert all(p is not None for p in result.transition_plans)
    # The split layout always puts the incoming slide on top, so no plan is
    # ever mirrored and a dissolve only ever animates the incoming side.
    # That is exactly one comp per transition, on each slide's V2 head.
    assert result.comps_applied == 2
    for plan in result.transition_plans:
        assert plan.outgoing.is_empty()
        assert plan.incoming.blend == [(0, 0.0), (24, 1.0)]

    segments = [(c.index, c.segment) for c in result.layout.clips]
    for position, (index, segment) in enumerate(segments):
        item = result.timeline_items[position]
        if segment == tb.SEGMENT_HEAD:
            item.LoadFusionCompByName.assert_called()
        else:
            item.LoadFusionCompByName.assert_not_called()


def test_item_for_index_returns_the_head_and_items_for_index_both_halves():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))

    result = tb.TimelineBuilder(_overlap_project(), context=ctx).build()

    assert len(result.items_for_index(0)) == 1
    assert len(result.items_for_index(1)) == 2
    assert result.item_for_index(1) is result.timeline_items[1]
    assert result.items_for_index(1)[1] is result.timeline_items[2]


def test_apply_transitions_can_be_disabled():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg"]))

    result = tb.TimelineBuilder(
        _overlap_project(2), context=ctx, apply_transitions=False
    ).build()

    assert result.comps_applied == 0
    assert result.transition_plans == []
    for item in result.timeline_items:
        item.LoadFusionCompByName.assert_not_called()


@pytest.fixture
def applied_specs(monkeypatch):
    specs = {}
    apply = tb.apply_comp_spec

    def capture(item, spec):
        specs[item] = spec
        return apply(item, spec)

    monkeypatch.setattr(tb, "apply_comp_spec", capture)
    return specs


def test_auto_respects_video_metadata_even_without_a_source_length_cap(applied_specs):
    ctx, _, mp, _, _ = _wire_mock_context()
    _serve_one_at_a_time(mp, [
        _media_with_properties({"Type": "Still"}),
        _media_with_properties({"Type": "Video + Audio"}),
    ])
    project = _overlap_project(2, kind="auto")
    project.seed = 42  # Push on stills, quieter on video despite the .jpg path.
    project.default_motion = MotionChoice(kind="auto")

    result = tb.TimelineBuilder(project, context=ctx, respect_source_length=False).build()

    assert result.transition_plans[0].kind in {
        "fade", "dissolve", "blur_dissolve", "fade_through_gray",
    }
    assert applied_specs[result.item_for_index(0)].motion is not None
    assert applied_specs[result.item_for_index(1)].motion is None


def test_build_raises_when_append_places_nothing():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg"]))
    mp.AppendToTimeline.side_effect = None
    mp.AppendToTimeline.return_value = []

    with pytest.raises(RuntimeError, match="AppendToTimeline placed nothing"):
        tb.TimelineBuilder(_overlap_project(2), context=ctx).build()


def test_item_for_index_maps_back_to_project_items():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))

    result = tb.TimelineBuilder(_overlap_project(), context=ctx).build()

    assert result.item_for_index(1) is result.timeline_items[1]


def test_build_slideshow_helper_returns_a_build_result():
    ctx, project, mp, _new, timeline = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg"]))

    result = tb.build_slideshow(_overlap_project(1), context=ctx)

    assert isinstance(result, tb.BuildResult)
    assert result.timeline is timeline


# --------------------------------------------------------------------------- #
# Source length handling
# --------------------------------------------------------------------------- #

def _media_with_properties(props):
    item = MagicMock()
    item.GetClipProperty.side_effect = lambda key: props.get(key)
    return item


def test_video_source_length_caps_the_clip():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    mp.ImportMedia.return_value = [
        _media_with_properties(
            {"File Name": "clip.mov", "Type": "Video", "Frames": "40"}
        )
    ]

    proj = SlideshowProject(
        name="V", items=[MediaItem(path=r"D:\abs\clip.mov")],
        default_item_duration_seconds=4.0,
    )
    result = tb.TimelineBuilder(proj, context=ctx).build()

    assert result.layout.clips[0].length_frames == 40


def test_still_frame_count_is_ignored():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    mp.ImportMedia.return_value = [
        _media_with_properties(
            {"File Name": "s.jpg", "Type": "Still", "Frames": "1"}
        )
    ]

    proj = SlideshowProject(
        name="S", items=[MediaItem(path=r"D:\abs\s.jpg")],
        default_item_duration_seconds=4.0,
    )
    result = tb.TimelineBuilder(proj, context=ctx).build()

    assert result.layout.clips[0].length_frames == 96


def test_source_length_check_can_be_disabled():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    mp.ImportMedia.return_value = [
        _media_with_properties(
            {"File Name": "clip.mov", "Type": "Video", "Frames": "40"}
        )
    ]

    proj = SlideshowProject(
        name="V", items=[MediaItem(path=r"D:\abs\clip.mov")],
        default_item_duration_seconds=4.0,
    )
    result = tb.TimelineBuilder(
        proj, context=ctx, respect_source_length=False
    ).build()

    assert result.layout.clips[0].length_frames == 96


def test_unreadable_clip_properties_are_treated_as_unbounded():
    broken = MagicMock()
    broken.GetClipProperty.side_effect = Exception("PyRemoteObject says no")
    assert tb._source_frame_count(broken, tb._media_type(broken)) is None


# --------------------------------------------------------------------------- #
# Outgoing-on-top transitions
# --------------------------------------------------------------------------- #


def test_outgoing_on_top_transitions_lift_the_departing_slide():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))

    result = tb.TimelineBuilder(
        _overlap_project(kind="page_turn_away", frames=24), context=ctx
    ).build()

    segments = [(c.index, c.segment, c.track_index) for c in result.layout.clips]
    assert segments == [
        (0, tb.SEGMENT_BODY, 1),
        (0, tb.SEGMENT_TAIL, 2),
        (1, tb.SEGMENT_BODY, 1),
        (1, tb.SEGMENT_TAIL, 2),
        (2, tb.SEGMENT_WHOLE, 1),
    ]


def test_the_lifted_outgoing_clip_is_the_one_that_gets_the_comp():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))

    result = tb.TimelineBuilder(
        _overlap_project(kind="page_turn_away", frames=24), context=ctx
    ).build()

    # Both plans are mirrored, so the rotation lands on the outgoing half...
    assert result.comps_applied == 2
    for plan in result.transition_plans:
        assert plan.incoming.is_empty()
        assert plan.outgoing.page_turn is not None

    # ...and the only clips carrying a comp are the two V2 tails.
    for position, placed in enumerate(result.layout.clips):
        item = result.timeline_items[position]
        if placed.segment == tb.SEGMENT_TAIL:
            item.LoadFusionCompByName.assert_called()
        else:
            item.LoadFusionCompByName.assert_not_called()


def test_v1_stays_gapless_when_sides_are_mixed():
    ctx, project, mp, _new, _tl = _wire_mock_context()
    _serve_one_at_a_time(mp, _mock_media(["s0.jpg", "s1.jpg", "s2.jpg"]))

    proj = _overlap_project(kind="dissolve", frames=24)
    proj.items[0].outgoing_transition = TransitionChoice(
        kind="page_turn_away", duration_frames=24
    )
    result = tb.TimelineBuilder(proj, context=ctx).build()

    lower = sorted(
        (c for c in result.layout.clips if c.track_index == 1),
        key=lambda c: c.record_frame,
    )
    at = 0
    for clip in lower:
        assert clip.record_frame == at
        at += clip.length_frames
    assert at == result.layout.total_frames
    # Slide 1 is uncovered on its left and covered on its right, so it stays
    # whole while carrying both leads.
    (middle,) = result.layout.segments_for_index(1)
    assert middle.segment == tb.SEGMENT_WHOLE
    assert (middle.lead_in_frames, middle.lead_out_frames) == (24, 24)


def _build_framed(project, *, titles=(), prepared_soundtrack=None):
    ctx, settings, mp, _, timeline = _wire_mock_context()
    timeline.InsertFusionTitleIntoTimeline.side_effect = titles
    settings.GetSetting.side_effect = {
        "timelineFrameRate": "24",
        "timelineResolutionWidth": "1920",
        "timelineResolutionHeight": "1080",
    }.get
    media = [
        _media_with_properties({
            "Type": "Still", "Resolution": "1536x2048" if i % 2 else "2048x1536",
        })
        for i in range(len(project.items))
    ]
    if project.audio is not None:
        media.append(_media_with_properties({"Type": "Audio"}))
    _serve_one_at_a_time(mp, media)

    def append(infos):
        item = MagicMock()
        item.GetMediaPoolItem.return_value = infos[0]["mediaPoolItem"]
        return [item]

    mp.AppendToTimeline.side_effect = append
    return tb.TimelineBuilder(
        project, context=ctx, prepared_soundtrack=prepared_soundtrack
    ).build()


def test_auto_mix_drives_duration_layering_split_motion_and_accumulated_pose(
    applied_specs, music_path, monkeypatch
):
    project = _overlap_project(kind="auto", frames=None)
    project.seed = 14  # A dissolve followed by a page peel; different duration caps.
    project.default_item_duration_seconds = 12
    project.default_motion = MotionChoice(kind="auto")
    project.framing = FramingSettings(backdrop="accumulate", stacked=True)
    project.target_total_duration_seconds = 10.5
    project.audio = AudioSettings(str(music_path), beat_sync_enabled=True)
    analysis = audio_analysis.AudioAnalysis(4, 120, [3.75], [], [])
    monkeypatch.setattr(audio_analysis, "_analyze", lambda track: analysis)
    project.items[1].title = TitleSpec("Middle")
    _, prepared = prepare_music(project.audio, music_path.parent / "cache", project=project, fps=24)
    monkeypatch.setattr(tb, "Soundtrack", lambda audio: pytest.fail("Rehashed music during build"))
    saved = project.to_json()
    # Fit to 120 frames each, then snap the dissolve centre from 96 to 90.
    # The title now starts six frames earlier and spans head, body and peel.
    title, _ = _text_plus_item(start=66, duration=126)
    result = _build_framed(project, titles=[title], prepared_soundtrack=prepared)

    assert project.to_json() == saved
    assert result.layout.total_frames == 252
    assert result.title_items == [title]
    expected = [("dissolve", 48), ("page_turn_away", 60)]
    assert [(t.kind, t.duration_frames) for t in result.layout.transitions] == expected
    assert [(p.kind, p.duration_frames) for p in result.transition_plans] == expected
    assert result.transition_plans[1].outgoing.page_turn is not None
    assert [c.segment for c in result.layout.segments_for_index(1)] == [
        tb.SEGMENT_HEAD, tb.SEGMENT_BODY, tb.SEGMENT_TAIL,
    ]
    head, body, tail = [applied_specs[item] for item in result.items_for_index(1)]
    assert head.motion.size[-1][1] == body.motion.size[0][1]
    assert body.motion.size[-1][1] == tail.motion.size[0][1]
    assert head.motion.angle == body.motion.angle == tail.motion.angle
    assert tail.page_turn is not None
    first = applied_specs[result.item_for_index(0)].motion
    assert first.size[-1][0] == 114
    assert first.size[0][1] == pytest.approx(first.size[-1][1] * 1.15)  # Full zoom out.
    (source,) = body.framing.backdrop_sources
    assert source[3] == (first.center[-1][1], first.size[-1][1], first.angle[-1][1], None)


# --------------------------------------------------------------------------- #
# Framing / backdrop placement
# --------------------------------------------------------------------------- #

class TestFramingForClip:
    def _item(self, resolution="1536x2048"):
        mpi = MagicMock()
        mpi.GetClipProperty.return_value = resolution
        item = MagicMock()
        item.GetMediaPoolItem.return_value = mpi
        return item

    def _framing(self, settings, track_index):
        return tb.TimelineBuilder._framing_for(
            self._item(), settings, (3840, 2160), track_index
        )

    def test_backdrop_is_painted_on_the_lower_track(self):
        settings = FramingSettings(backdrop="solid")
        assert self._framing(settings, LOWER_TRACK).backdrop_alpha == 1.0

    def test_backdrop_is_suppressed_on_upper_tracks(self):
        # An opaque backdrop in an upper clip's comp fills the frame and so
        # hides the clip below it — during a transition that blacks out the
        # other half of the transition entirely.
        settings = FramingSettings(backdrop="solid")
        assert self._framing(settings, LOWER_TRACK + 1).backdrop_alpha == 0.0
        assert self._framing(settings, LOWER_TRACK + 1).backdrop_kind == "none"

    def test_blur_backdrop_is_suppressed_on_upper_tracks_too(self):
        # A blur backdrop is just as opaque as a solid one, so it occludes
        # the lower track in exactly the same way.
        settings = FramingSettings(backdrop="blur")
        assert self._framing(settings, LOWER_TRACK).backdrop_kind == "blur"
        assert self._framing(settings, LOWER_TRACK + 1).backdrop_kind == "none"

    def test_accumulate_sources_are_only_attached_to_the_lower_track(self):
        settings = FramingSettings(backdrop="accumulate")
        sources = ((r"D:\photos\old.jpg", 2048, 1536),)
        lower = tb.TimelineBuilder._framing_for(
            self._item(),
            settings,
            (3840, 2160),
            LOWER_TRACK,
            backdrop_sources=sources,
        )
        upper = tb.TimelineBuilder._framing_for(
            self._item(),
            settings,
            (3840, 2160),
            LOWER_TRACK + 1,
            backdrop_sources=sources,
        )
        assert lower.backdrop_sources == sources
        assert upper.backdrop_kind == "none"
        assert upper.backdrop_sources == ()

    def test_upper_track_still_gets_a_frame_sized_canvas(self):
        # Suppressing the backdrop must not suppress the canvas: without it
        # the clip's animation moves in the photo's space, not the frame's.
        framing = self._framing(FramingSettings(backdrop="solid"), LOWER_TRACK + 1)
        assert (framing.frame_width, framing.frame_height) == (3840, 2160)

    def test_fill_applies_on_every_track(self):
        settings = FramingSettings(mode="fill")
        for track in (LOWER_TRACK, LOWER_TRACK + 1):
            assert self._framing(settings, track).mode == "fill"

    def test_source_size_comes_from_the_pool_item(self):
        framing = self._framing(FramingSettings(), LOWER_TRACK)
        assert (framing.source_width, framing.source_height) == (1536, 2048)

    def test_unreadable_resolution_disables_framing(self):
        # Guessing a size would scale the photo wrongly; falling back to
        # Resolve's own letterboxing loses the backdrop but stays correct.
        item = self._item(resolution=None)
        assert tb.TimelineBuilder._framing_for(
            item, FramingSettings(), (3840, 2160), LOWER_TRACK
        ) is None


class TestFadesWholeClip:
    """Only opacity-driven upper clips may carry the persistent backdrop."""

    def test_dissolve_and_dip_halves_carry_it(self):
        from slideshow.transitions.applier import CompSpec

        assert tb._fades_whole_clip(CompSpec(blend=[(0, 0.0), (10, 1.0)]))

    def test_moving_and_additive_halves_do_not(self):
        from slideshow.transitions.applier import CompSpec
        from slideshow.transitions.base import TransformAnimation

        moving = CompSpec(
            transform=TransformAnimation(center=[(0, (1.5, 0.5)), (10, (0.5, 0.5))])
        )
        additive = CompSpec(blend=[(0, 0.0), (10, 1.0)], composite_mode="add")
        assert not tb._fades_whole_clip(moving)
        assert not tb._fades_whole_clip(additive)


class TestSourceSize:
    def test_parses_a_resolution_string(self):
        mpi = MagicMock()
        mpi.GetClipProperty.return_value = "1920x1080"
        assert tb._source_size(mpi) == (1920, 1080)

    @pytest.mark.parametrize("value", [None, "", "banana", "0x0", "1920", "-1x5"])
    def test_rejects_unusable_values(self, value):
        mpi = MagicMock()
        mpi.GetClipProperty.return_value = value
        assert tb._source_size(mpi) is None

    def test_survives_a_raising_pool_item(self):
        mpi = MagicMock()
        mpi.GetClipProperty.side_effect = RuntimeError("boom")
        assert tb._source_size(mpi) is None


def test_posed_page_landing_fades_the_old_print_before_the_fitted_body_cut(applied_specs):
    project = _overlap_project(2, kind="page_turn_roll", frames=12)
    project.framing = FramingSettings(mode="fill", stacked=True, backdrop="solid")
    project.target_total_duration_seconds = 4.5
    result = _build_framed(project)

    outgoing, page, body = [applied_specs[item] for item in result.timeline_items]
    # The first slide fits to 60 frames. Its corners must be gone on frame 59,
    # while the arriving page is still on V2, with the solid background intact.
    assert outgoing.blend == [(55, 1.0), (59, 0.0)]
    assert not outgoing.framing.backdrop_fades
    assert page.page_turn.roll[-1] == (11, 0.0)
    assert body.blend is None


def test_throw_lands_on_the_same_print_in_the_body_page_turn_and_pile(applied_specs):
    project = _overlap_project(4, kind="throw", frames=12)
    project.framing = FramingSettings(mode="fill", stacked=True, backdrop="accumulate")
    project.items[1].outgoing_transition = TransitionChoice("page_turn_roll", 12)
    project.items[2].outgoing_transition = TransitionChoice("page_turn_away", 12)
    result = _build_framed(project)

    assert result.layout.track_count == 2
    first, thrown, body, page, flat, peel, last = [
        applied_specs[item] for item in result.timeline_items
    ]
    assert first.framing.backdrop_sources == ()
    assert thrown.framing.backdrop_kind == "none"
    assert thrown.transform.center[-1] == (11, body.transform.center[0][1])
    assert thrown.transform.angle[-1] == (11, body.transform.angle[0][1])
    assert thrown.transform.size == body.transform.size
    assert body.transform.center[0][1] != (0.5, 0.5)
    assert body.transform.angle[0][1] != 0
    assert 0 < body.transform.size[0][1] < 1

    assert page.page_turn and peel.page_turn
    assert page.page_turn.roll[-1] == (11, 0.0)
    assert body.blend is None  # Accumulate keeps this print beneath the landing page.
    assert all(s.framing.clip_overhang for s in (thrown, body, page, flat, peel, last))
    for name in ("center", "size", "angle"):
        expected = getattr(flat.transform, name)
        assert getattr(page.motion, name) == getattr(peel.motion, name) == expected
    assert flat.framing.backdrop_sources[-1][3] == (
        body.transform.center[0][1], body.transform.size[0][1], body.transform.angle[0][1], None,
    )
    # The peeled print has left the table; it must not pop back underneath.
    assert last.framing.backdrop_sources == flat.framing.backdrop_sources
    # The next print's exposed corners must not pop in on the first flat frame.
    assert last.blend[0] == (0, 0.0)
    assert 0 < last.blend[-1][0] < peel.length_frames and last.blend[-1][1] == 1.0
    assert not last.framing.backdrop_fades


def test_throw_opts_in_only_the_arriving_print_and_keeps_its_motion(applied_specs):
    project = _overlap_project(kind="none")
    project.items[1].outgoing_transition = TransitionChoice("throw", 12)
    project.items[2].motion = MotionChoice("zoom_in", "left", zoom_amount=0.2, rotation_degrees=4)
    result = _build_framed(project)
    assert result.comps_applied == 2  # Only the thrown slide's head and body.
    head, body = [applied_specs[item] for item in result.items_for_index(2)]
    assert head.transform.center[0][1][0] < -0.5
    for name in ("center", "size", "angle"):
        assert getattr(head.transform, name)[-1][1] == getattr(body.transform, name)[0][1]

    # The same seed, with stacking on and no transitions or motion, must
    # recover the exact underlying pose independently of the split.
    saved = SlideshowProject.from_json(project.to_json())
    saved.framing.stacked = True
    saved.items[1].outgoing_transition = None
    saved.items[2].motion = None
    replay = _build_framed(saved)
    pose = applied_specs[replay.item_for_index(2)].transform
    assert pose.angle != applied_specs[replay.item_for_index(1)].transform.angle
    x, y = pose.center[0][1]
    assert body.transform.center[-1][1] == pytest.approx((x + 0.1, y))
    assert body.transform.size[-1][1] == pytest.approx(pose.size[0][1] * 1.2)
    assert head.transform.angle[0][1] == pytest.approx(
        result.transition_plans[1].incoming.transform.angle[0][1] + pose.angle[0][1] + 4
    )
    assert body.transform.angle[-1][1] == pose.angle[0][1]
    saved.seed += 1
    assert tb._resting_poses(saved, [None, None], (1920, 1080))[2].angle != pose.angle


class TestAccumulatedBackdropSources:
    def test_uses_only_prior_photos_and_caps_depth(self, applied_specs):
        count = tb.ACCUMULATE_MAX_DEPTH + 3
        project = SlideshowProject.from_paths(
            [r"D:\photos\{0}.jpg".format(index) for index in range(count)],
            default_transition=TransitionChoice("none"),
        )
        project.framing = FramingSettings(backdrop="accumulate")
        result = _build_framed(project)
        sources = applied_specs[result.item_for_index(count - 1)].framing.backdrop_sources

        assert len(sources) == tb.ACCUMULATE_MAX_DEPTH
        assert sources[0][0].endswith("/2.jpg")
        assert sources[-1][0].endswith("/{0}.jpg".format(count - 2))
        assert sources[-1][1:3] == (1536, 2048)
        assert sources[-1][3] is None  # static slide: settles at identity

    def test_only_settled_photos_join_the_pile_at_their_final_motion_pose(self, applied_specs):
        # A pushed or peeled photo has left the frame; reappearing in the
        # pile at the seam would be a pop.
        project = _overlap_project()
        project.framing = FramingSettings(backdrop="accumulate")
        project.items[0].outgoing_transition = TransitionChoice("push_left", 12)
        project.items[1].motion = MotionChoice(
            kind="zoom_in", direction="center", zoom_amount=0.2, rotation_degrees=4.0
        )
        result = _build_framed(project)
        head, body = [applied_specs[item] for item in result.items_for_index(2)]
        assert head.framing.backdrop_sources == body.framing.backdrop_sources
        (source,) = body.framing.backdrop_sources
        assert source[0].endswith("/s1.jpg")
        assert source[3] == (None, 1.2, 0.0, None)


class TestTimelineFrameSize:
    def test_reads_the_project_setting(self):
        project = MagicMock()
        project.GetSetting.side_effect = lambda key: {
            "timelineResolutionWidth": "1920",
            "timelineResolutionHeight": "1080",
        }[key]
        assert tb._timeline_frame_size(project) == (1920, 1080)

    def test_falls_back_when_the_setting_is_unusable(self):
        project = MagicMock()
        project.GetSetting.return_value = None
        assert tb._timeline_frame_size(project) == tb.DEFAULT_FRAME_SIZE
