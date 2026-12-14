"""Tests for src/slideshow/project_model.py."""

from __future__ import annotations

import json
import os
import tempfile

import pytest

import slideshow.project_model as pm
from slideshow.project_model import (
    DEFAULT_MOTION_ZOOM_AMOUNT,
    PROJECT_SCHEMA_VERSION,
    AudioSettings,
    MediaItem,
    MotionChoice,
    SlideshowProject,
    TitleSpec,
    TransitionChoice,
)


# --------------------------------------------------------------------------- #
# TransitionChoice
# --------------------------------------------------------------------------- #

class TestTransitionChoice:
    def test_defaults(self):
        t = TransitionChoice()
        assert t.kind == "dissolve"
        # None means "size it against the slide" — see issue #1.
        assert t.duration_frames is None
        assert t.params == {}
        assert not t.is_cut()

    def test_is_cut_for_none_kind(self):
        assert TransitionChoice(kind="none").is_cut()

    def test_is_cut_for_zero_frames(self):
        assert TransitionChoice(kind="dissolve", duration_frames=0).is_cut()

    def test_rejects_unknown_kind(self):
        with pytest.raises(ValueError, match="Unknown transition kind"):
            TransitionChoice(kind="warp_speed")

    def test_rejects_negative_duration(self):
        with pytest.raises(ValueError, match="duration_frames must be >= 0"):
            TransitionChoice(kind="dissolve", duration_frames=-1)

    @pytest.mark.parametrize(
        "kind",
        [
            "none", "auto",
            "dissolve", "cross_fade",
            "additive_dissolve", "non_additive_dissolve",
            "blur_dissolve", "dip_to_color",
            "fade", "fade_through_gray",
            "blur_through_black", "pixelate", "smooth_cut",
            "slide_left", "slide_right", "slide_top", "slide_bottom",
            "push_left", "push_right", "push_top", "push_bottom",
            "zoom_in", "zoom_out", "flip", "drop", "throw",
        ],
    )
    def test_all_documented_kinds_accepted(self, kind):
        TransitionChoice(kind=kind)  # no raise

    def test_dip_to_color_carries_color_param(self):
        # The transition framework reads ``params["color"]``; the model
        # itself just stores arbitrary params.
        t = TransitionChoice(kind="dip_to_color", params={"color": "#ff8800"})
        assert t.params["color"] == "#ff8800"
        assert TransitionChoice.from_dict(t.to_dict()) == t

    def test_to_dict_includes_params_copy(self):
        params = {"easing": "ease_out", "bounce": 0.3}
        t = TransitionChoice(kind="drop", duration_frames=18, params=params)
        d = t.to_dict()
        assert d == {
            "kind": "drop",
            "duration_frames": 18,
            "params": {"easing": "ease_out", "bounce": 0.3},
        }
        d["params"]["easing"] = "linear"  # mutating dict must not affect original
        assert t.params["easing"] == "ease_out"

    def test_round_trip(self):
        t = TransitionChoice(kind="slide_left", duration_frames=12,
                             params={"easing": "ease_in"})
        t2 = TransitionChoice.from_dict(t.to_dict())
        assert t2 == t

    def test_from_dict_tolerates_missing_keys(self):
        t = TransitionChoice.from_dict({})
        assert t.kind == "dissolve"
        assert t.duration_frames is None
        assert t.params == {}

    def test_from_dict_tolerates_null_params(self):
        t = TransitionChoice.from_dict({"kind": "fade", "params": None})
        assert t.params == {}

    def test_unresolved_duration_survives_json(self):
        t = TransitionChoice(kind="dissolve")
        payload = json.loads(json.dumps(t.to_dict()))
        assert payload["duration_frames"] is None
        assert TransitionChoice.from_dict(payload) == t

    def test_a_saved_explicit_duration_is_not_reinterpreted(self):
        # Projects written before durations could be derived carry a real
        # number, and reloading one must not change how it plays.
        t = TransitionChoice.from_dict({"kind": "dissolve", "duration_frames": 24})
        assert t.duration_frames == 24

    def test_unresolved_duration_is_not_a_cut(self):
        # "Not decided yet" and "no transition" are different things.
        assert not TransitionChoice(kind="dissolve").is_cut()

    def test_negative_duration_still_rejected(self):
        with pytest.raises(ValueError):
            TransitionChoice(kind="dissolve", duration_frames=-1)


# --------------------------------------------------------------------------- #
# TitleSpec
# --------------------------------------------------------------------------- #

class TestTitleSpec:
    def test_defaults(self):
        t = TitleSpec(text="Hello")
        assert t.text == "Hello"
        assert t.position == "center"
        assert t.style == "Text+"
        assert t.show_for_seconds is None

    def test_rejects_unknown_position(self):
        with pytest.raises(ValueError, match="position must be one of"):
            TitleSpec(text="x", position="diagonal")

    @pytest.mark.parametrize("seconds", [0, -2, float("inf"), float("nan")])
    def test_rejects_invalid_duration(self, seconds):
        with pytest.raises(ValueError, match="show_for_seconds must be positive"):
            TitleSpec(text="x", show_for_seconds=seconds)

    def test_round_trip(self):
        t = TitleSpec(text="Beach Day", position="bottom",
                      style="MyTitleMacro", show_for_seconds=3.5)
        assert TitleSpec.from_dict(t.to_dict()) == t

    def test_from_dict_defaults(self):
        t = TitleSpec.from_dict({"text": "X"})
        assert t.position == "center"
        assert t.style == "Text+"
        assert t.show_for_seconds is None


# --------------------------------------------------------------------------- #
# MotionChoice
# --------------------------------------------------------------------------- #

class TestMotionChoice:
    def test_defaults(self):
        m = MotionChoice()
        assert m.kind == "none"
        assert m.direction == "center"
        assert m.zoom_amount == DEFAULT_MOTION_ZOOM_AMOUNT
        assert m.rotation_degrees == 0.0
        assert m.duration_seconds is None
        assert m.params == {}
        assert m.is_static()

    def test_is_static_for_non_none_kinds(self):
        assert not MotionChoice(kind="pan", direction="left").is_static()
        assert not MotionChoice(kind="zoom_in").is_static()
        assert not MotionChoice(kind="auto").is_static()

    def test_rejects_unknown_kind(self):
        with pytest.raises(ValueError, match="Unknown motion kind"):
            MotionChoice(kind="warp")

    def test_rejects_unknown_direction(self):
        with pytest.raises(ValueError, match="Unknown motion direction"):
            MotionChoice(kind="pan", direction="diagonal")

    def test_rejects_negative_zoom(self):
        with pytest.raises(ValueError, match="zoom_amount must be >= 0"):
            MotionChoice(kind="zoom_in", zoom_amount=-0.1)

    def test_rejects_non_positive_duration(self):
        with pytest.raises(ValueError, match="duration_seconds must be > 0"):
            MotionChoice(kind="zoom_in", duration_seconds=0)
        with pytest.raises(ValueError, match="duration_seconds must be > 0"):
            MotionChoice(kind="zoom_in", duration_seconds=-2.5)

    @pytest.mark.parametrize("kind",
                             ["none", "auto", "pan", "zoom_in", "zoom_out"])
    def test_all_kinds_accepted(self, kind):
        # ``pan`` needs a directional bias; everything else is happy with
        # the default "center".
        direction = "left" if kind == "pan" else "center"
        MotionChoice(kind=kind, direction=direction)

    @pytest.mark.parametrize("direction",
                             ["center", "up", "down", "left", "right",
                              "up_left", "up_right", "down_left", "down_right"])
    def test_all_directions_accepted(self, direction):
        MotionChoice(kind="zoom_in", direction=direction)

    def test_round_trip_minimal(self):
        m = MotionChoice()
        assert MotionChoice.from_dict(m.to_dict()) == m

    def test_round_trip_full(self):
        m = MotionChoice(
            kind="zoom_in",
            direction="up_right",
            zoom_amount=0.3,
            rotation_degrees=-5.0,
            duration_seconds=4.5,
            params={"easing": "ease_in_out"},
        )
        assert MotionChoice.from_dict(m.to_dict()) == m

    def test_from_dict_tolerates_missing_keys(self):
        m = MotionChoice.from_dict({})
        assert m.kind == "none"
        assert m.direction == "center"
        assert m.zoom_amount == DEFAULT_MOTION_ZOOM_AMOUNT
        assert m.params == {}

    def test_plan_transform_tracks_a_full_slide_motion(self):
        m = MotionChoice(kind="pan", direction="left", zoom_amount=0.15)
        motion = m.plan_transform(48)

        assert motion.center[0][1][0] > 0.5
        assert motion.center[-1][1] == (0.5, 0.5)
        assert motion.size[0][1] == pytest.approx(1.15)
        assert motion.size[-1][1] == pytest.approx(1.15)

    def test_auto_cannot_be_rendered_without_the_project_mix(self):
        with pytest.raises(ValueError, match="auto"):
            MotionChoice(kind="auto").plan_transform(48)

    @pytest.mark.parametrize(
        "kind, direction",
        [
            ("pan", "left"),
            ("pan", "up_right"),
            ("zoom_in", "down_right"),
            ("zoom_out", "up_left"),
        ],
    )
    @pytest.mark.parametrize("zoom_amount", [0.05, 0.15, 0.3, 0.45])
    def test_directional_offset_never_exceeds_the_crop_margin(
        self, kind, direction, zoom_amount
    ):
        # The pan/zoom must never drift the image further than its own
        # zoom covers, or a transparent gap opens up at the frame edge
        # (visible as a sudden "crop" that snaps once neighbouring
        # segments stop masking it).
        m = MotionChoice(kind=kind, direction=direction, zoom_amount=zoom_amount)
        motion = m.plan_transform(48)

        for frame, center in motion.center:
            size_at_frame = next(s for f, s in motion.size if f == frame)
            margin = (size_at_frame - 1.0) / 2.0
            assert abs(center[0] - 0.5) <= margin + 1e-9
            assert abs(center[1] - 0.5) <= margin + 1e-9

    def test_zoom_in_lands_on_direction_as_it_crops_in(self):
        # zoom_in has no crop margin at the start (it's a plain fit), so
        # the pan must be applied where the crop actually is: the end.
        m = MotionChoice(kind="zoom_in", direction="down_right", zoom_amount=0.2)
        motion = m.plan_transform(48)

        assert motion.center[0][1] == (0.5, 0.5)
        assert motion.center[-1][1][0] < 0.5
        assert motion.center[-1][1][1] < 0.5
        assert motion.size[0][1] == pytest.approx(1.0)
        assert motion.size[-1][1] == pytest.approx(1.2)

    def test_zoom_out_lands_on_center_as_it_settles(self):
        # zoom_out is the mirror image: crop margin exists at the start,
        # so that's where the pan lives; it settles to plain centre.
        m = MotionChoice(kind="zoom_out", direction="up_left", zoom_amount=0.2)
        motion = m.plan_transform(48)

        assert motion.center[0][1][0] > 0.5
        assert motion.center[0][1][1] > 0.5
        assert motion.center[-1][1] == (0.5, 0.5)
        assert motion.size[0][1] == pytest.approx(1.2)
        assert motion.size[-1][1] == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# AudioSettings
# --------------------------------------------------------------------------- #

class TestAudioSettings:
    def test_defaults(self):
        a = AudioSettings(soundtrack_path="C:/songs/x.mp3")
        assert a.soundtrack_path == "C:/songs/x.mp3"
        assert a.beat_sync_enabled is False
        assert a.snap_to == "beat"
        assert a.tolerance_seconds == 0.25
        assert a.analysis_cache_path is None

    def test_rejects_unknown_snap_target(self):
        with pytest.raises(ValueError, match="snap_to must be one of"):
            AudioSettings(soundtrack_path="x.mp3", snap_to="badanimal")

    @pytest.mark.parametrize("tolerance", [-0.1, float("inf"), float("nan")])
    def test_rejects_invalid_tolerance(self, tolerance):
        with pytest.raises(ValueError, match="tolerance_seconds must be >= 0"):
            AudioSettings(soundtrack_path="x.mp3", tolerance_seconds=tolerance)

    def test_round_trip(self):
        a = AudioSettings(
            soundtrack_path="C:/songs/x.mp3",
            beat_sync_enabled=True,
            snap_to="downbeat",
            tolerance_seconds=0.5,
            analysis_cache_path="C:/cache/x.json",
        )
        assert AudioSettings.from_dict(a.to_dict()) == a


# --------------------------------------------------------------------------- #
# MediaItem
# --------------------------------------------------------------------------- #

class TestMediaItem:
    def test_minimal_construction(self):
        m = MediaItem(path="a.jpg")
        assert m.path == "a.jpg"
        assert m.duration_seconds is None
        assert m.title is None
        assert m.title_text is None
        assert m.motion is None
        assert m.outgoing_transition is None
        assert m.locked_duration is False

    def test_duration_override(self):
        m = MediaItem(path="a.jpg", duration_seconds=5.5)
        assert m.duration_seconds == 5.5

    def test_non_positive_duration_collapses_to_none(self):
        # Preserves existing behaviour from the MVP slice — non-positive
        # overrides fall through to the project default.
        assert MediaItem(path="a", duration_seconds=0).duration_seconds is None
        assert MediaItem(path="a", duration_seconds=-1).duration_seconds is None

    def test_title_text_back_compat_kwarg(self):
        m = MediaItem(path="a.jpg", title_text="Hello")
        assert isinstance(m.title, TitleSpec)
        assert m.title.text == "Hello"
        assert m.title_text == "Hello"

    def test_title_and_title_text_mutually_exclusive(self):
        with pytest.raises(TypeError, match="either title"):
            MediaItem(path="a", title=TitleSpec(text="X"), title_text="Y")

    def test_full_construction(self):
        title = TitleSpec(text="Sunset", position="bottom")
        trans = TransitionChoice(kind="slide_left", duration_frames=18)
        motion = MotionChoice(kind="zoom_in", direction="up_right",
                              zoom_amount=0.25)
        m = MediaItem(
            path="a.jpg",
            duration_seconds=3.0,
            title=title,
            motion=motion,
            outgoing_transition=trans,
            locked_duration=True,
        )
        assert m.title is title
        assert m.motion is motion
        assert m.outgoing_transition is trans
        assert m.locked_duration is True

    def test_round_trip_minimal(self):
        m = MediaItem(path="a.jpg")
        assert MediaItem.from_dict(m.to_dict()) == m

    def test_round_trip_full(self):
        m = MediaItem(
            path="a.jpg",
            duration_seconds=2.5,
            title=TitleSpec(text="X", position="top", show_for_seconds=1.0),
            motion=MotionChoice(kind="pan", direction="left",
                                zoom_amount=0.1, rotation_degrees=2.0),
            outgoing_transition=TransitionChoice(kind="fade", duration_frames=12),
            locked_duration=True,
        )
        assert MediaItem.from_dict(m.to_dict()) == m

    def test_from_dict_accepts_legacy_title_text_key(self):
        m = MediaItem.from_dict({"path": "a.jpg", "title_text": "Old"})
        assert m.title is not None
        assert m.title.text == "Old"


# --------------------------------------------------------------------------- #
# SlideshowProject
# --------------------------------------------------------------------------- #

class TestSlideshowProjectDefaults:
    def test_defaults(self):
        p = SlideshowProject()
        assert p.name == "Slideshow"
        assert p.items == []
        assert p.default_item_duration_seconds == 4.0
        assert p.default_transition.kind == "dissolve"
        assert p.default_motion.kind == "none"
        assert p.motion_intensity == 1.0
        assert p.audio is None
        assert p.target_total_duration_seconds is None
        assert p.soundtrack_path is None

    def test_default_transition_is_per_instance(self):
        # Guard against the mutable-default-arg footgun.
        p1 = SlideshowProject()
        p2 = SlideshowProject()
        p1.default_transition.duration_frames = 99
        assert p2.default_transition.duration_frames is None

    def test_default_motion_is_per_instance(self):
        p1 = SlideshowProject()
        p2 = SlideshowProject()
        p1.default_motion.zoom_amount = 0.9
        assert p2.default_motion.zoom_amount == DEFAULT_MOTION_ZOOM_AMOUNT


class TestSlideshowProjectFromPaths:
    def test_basic(self):
        p = SlideshowProject.from_paths(["a.jpg", "b.jpg", "c.jpg"])
        assert [it.path for it in p.items] == ["a.jpg", "b.jpg", "c.jpg"]
        assert p.name == "Slideshow"
        assert p.default_item_duration_seconds == 4.0
        assert p.default_transition.kind == "dissolve"
        assert p.default_motion.kind == "none"

    def test_with_overrides(self):
        p = SlideshowProject.from_paths(
            ["a.jpg"], name="My Show", default_item_duration_seconds=3.0,
            default_transition=TransitionChoice(kind="fade", duration_frames=12),
            default_motion=MotionChoice(kind="zoom_in", direction="center",
                                        zoom_amount=0.2),
            motion_intensity=0.5,
        )
        assert p.name == "My Show"
        assert p.default_item_duration_seconds == 3.0
        assert p.default_transition.kind == "fade"
        assert p.default_transition.duration_frames == 12
        assert p.default_motion.kind == "zoom_in"
        assert p.default_motion.zoom_amount == 0.2
        assert p.motion_intensity == 0.5


class TestSlideshowProjectEffectiveDuration:
    def test_item_override_wins(self):
        p = SlideshowProject(default_item_duration_seconds=4.0)
        assert p.effective_duration(MediaItem(path="a", duration_seconds=2.5)) == 2.5

    def test_falls_back_to_default_for_none(self):
        p = SlideshowProject(default_item_duration_seconds=4.0)
        assert p.effective_duration(MediaItem(path="a")) == 4.0


class TestTransitionAfter:
    def test_uses_item_override_when_set(self):
        custom = TransitionChoice(kind="slide_left", duration_frames=10)
        p = SlideshowProject(items=[
            MediaItem(path="a", outgoing_transition=custom),
            MediaItem(path="b"),
        ])
        assert p.transition_after(0) is custom

    def test_falls_back_to_default_transition(self):
        p = SlideshowProject(items=[MediaItem(path="a"), MediaItem(path="b")])
        assert p.transition_after(0).kind == "dissolve"

    def test_last_item_returns_hard_cut(self):
        p = SlideshowProject(items=[MediaItem(path="a"), MediaItem(path="b")])
        t = p.transition_after(1)
        assert t.is_cut()
        assert t.kind == "none"

    def test_out_of_range_raises(self):
        p = SlideshowProject(items=[MediaItem(path="a")])
        with pytest.raises(IndexError):
            p.transition_after(5)
        with pytest.raises(IndexError):
            p.transition_after(-1)


class TestMotionFor:
    def test_uses_item_override_when_set(self):
        custom = MotionChoice(kind="pan", direction="right")
        p = SlideshowProject(items=[
            MediaItem(path="a", motion=custom),
            MediaItem(path="b"),
        ])
        assert p.motion_for(0) is custom

    def test_falls_back_to_default_motion(self):
        p = SlideshowProject(
            default_motion=MotionChoice(kind="zoom_in", direction="center"),
            items=[MediaItem(path="a"), MediaItem(path="b")],
        )
        m = p.motion_for(0)
        assert m.kind == "zoom_in"
        # The default isn't a per-item override.
        assert p.items[0].motion is None

    def test_global_intensity_scales_default_motion_without_mutating_it(self):
        original = MotionChoice(
            kind="zoom_in",
            direction="center",
            zoom_amount=0.2,
            rotation_degrees=4.0,
        )
        p = SlideshowProject(
            default_motion=original,
            motion_intensity=0.5,
            items=[MediaItem(path="a")],
        )

        scaled = p.motion_for(0)

        assert scaled.zoom_amount == pytest.approx(0.1)
        assert scaled.rotation_degrees == pytest.approx(2.0)
        assert original.zoom_amount == pytest.approx(0.2)
        assert original.rotation_degrees == pytest.approx(4.0)

    def test_global_intensity_scales_item_override(self):
        p = SlideshowProject(
            motion_intensity=2.0,
            items=[
                MediaItem(
                    path="a",
                    motion=MotionChoice(kind="pan", zoom_amount=0.1),
                )
            ],
        )

        assert p.motion_for(0).zoom_amount == pytest.approx(0.2)

    def test_zero_global_intensity_disables_motion(self):
        p = SlideshowProject(
            default_motion=MotionChoice(kind="pan", direction="left"),
            motion_intensity=0.0,
            items=[MediaItem(path="a")],
        )

        assert p.motion_for(0).is_static()

    def test_out_of_range_raises(self):
        p = SlideshowProject(items=[MediaItem(path="a")])
        with pytest.raises(IndexError):
            p.motion_for(5)
        with pytest.raises(IndexError):
            p.motion_for(-1)


class TestTotalDuration:
    def test_sums_effective_durations(self):
        p = SlideshowProject(
            default_item_duration_seconds=3.0,
            items=[
                MediaItem(path="a"),                       # 3.0 (default)
                MediaItem(path="b", duration_seconds=5),   # 5.0
                MediaItem(path="c"),                       # 3.0
            ],
        )
        assert p.total_default_duration_seconds() == pytest.approx(11.0)


class TestSoundtrackBackCompat:
    def test_setter_creates_audio(self):
        p = SlideshowProject()
        p.soundtrack_path = "C:/song.mp3"
        assert p.audio is not None
        assert p.audio.soundtrack_path == "C:/song.mp3"

    def test_setter_replaces_existing(self):
        p = SlideshowProject(audio=AudioSettings(soundtrack_path="x.mp3",
                                                 beat_sync_enabled=True))
        p.soundtrack_path = "y.mp3"
        assert p.audio.soundtrack_path == "y.mp3"
        # Preserves other audio settings.
        assert p.audio.beat_sync_enabled is True

    def test_setter_none_clears_audio(self):
        p = SlideshowProject(audio=AudioSettings(soundtrack_path="x.mp3"))
        p.soundtrack_path = None
        assert p.audio is None
        assert p.soundtrack_path is None


class TestValidate:
    def test_valid_project(self):
        p = SlideshowProject.from_paths(["a.jpg", "b.jpg"])
        assert p.validate() == []

    def test_zero_default_duration(self):
        p = SlideshowProject(default_item_duration_seconds=0)
        problems = p.validate()
        assert any("default_item_duration_seconds" in m for m in problems)

    @pytest.mark.parametrize("value", [-1.0, float("inf"), float("nan")])
    def test_invalid_target_duration(self, value):
        p = SlideshowProject(target_total_duration_seconds=value)
        problems = p.validate()
        assert any("target_total_duration_seconds" in m for m in problems)

    @pytest.mark.parametrize("value", [-0.1, float("inf"), float("nan")])
    def test_invalid_motion_intensity(self, value):
        problems = SlideshowProject(motion_intensity=value).validate()
        assert any("motion_intensity" in m for m in problems)

    def test_empty_item_path(self):
        p = SlideshowProject(items=[MediaItem(path=""), MediaItem(path="b")])
        problems = p.validate()
        assert any("items[0]" in m for m in problems)
        assert not any("items[1]" in m for m in problems)


# --------------------------------------------------------------------------- #
# JSON round-trip
# --------------------------------------------------------------------------- #

class TestJsonRoundTrip:
    def _make_full_project(self) -> SlideshowProject:
        return SlideshowProject(
            name="Hawaii 2024",
            seed=73,
            default_item_duration_seconds=5.0,
            default_transition=TransitionChoice(kind="fade", duration_frames=18),
            default_motion=MotionChoice(kind="zoom_in", direction="center",
                                        zoom_amount=0.12),
            motion_intensity=0.75,
            audio=AudioSettings(
                soundtrack_path="C:/music/aloha.mp3",
                beat_sync_enabled=True,
                snap_to="downbeat",
                tolerance_seconds=0.4,
            ),
            target_total_duration_seconds=120.0,
            items=[
                MediaItem(
                    path="C:/pics/1.jpg",
                    title=TitleSpec(text="Arrival", position="bottom"),
                    motion=MotionChoice(kind="pan", direction="left",
                                        zoom_amount=0.1),
                ),
                MediaItem(
                    path="C:/pics/2.jpg",
                    duration_seconds=3.0,
                    outgoing_transition=TransitionChoice(
                        kind="slide_left", duration_frames=12,
                        params={"easing": "ease_out"},
                    ),
                ),
                MediaItem(
                    path="C:/pics/3.jpg",
                    motion=MotionChoice(kind="zoom_out", direction="down_right",
                                        rotation_degrees=-4.0),
                    locked_duration=True,
                ),
            ],
        )

    def test_to_from_dict_round_trip(self):
        p = self._make_full_project()
        p2 = SlideshowProject.from_dict(p.to_dict())
        assert p2 == p

    def test_to_from_json_round_trip(self):
        p = self._make_full_project()
        p2 = SlideshowProject.from_json(p.to_json())
        assert p2 == p

    def test_to_dict_contains_schema_version(self):
        p = SlideshowProject()
        assert p.to_dict()["schema_version"] == PROJECT_SCHEMA_VERSION

    def test_to_json_is_valid_unicode_text(self):
        p = SlideshowProject(items=[
            MediaItem(path="a.jpg", title=TitleSpec(text="Café résumé ☕")),
        ])
        text = p.to_json()
        # No escaped Unicode; ensure_ascii=False is intentional.
        assert "Café" in text
        # And it round-trips through stdlib json cleanly.
        json.loads(text)

    def test_save_and_load_from_file(self):
        p = self._make_full_project()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "show.sscproj")
            p.save_to_file(path)
            loaded = SlideshowProject.load_from_file(path)
        assert loaded == p

    def test_from_dict_rejects_newer_schema(self):
        with pytest.raises(ValueError, match="newer than supported"):
            SlideshowProject.from_dict({
                "schema_version": PROJECT_SCHEMA_VERSION + 1,
                "name": "X",
            })

    @pytest.mark.parametrize("seed", [None, True, 1.5, "random"])
    def test_invalid_seed_is_not_silently_replaced(self, seed):
        with pytest.raises(ValueError, match="seed"):
            SlideshowProject.from_dict({"seed": seed})

    def test_from_dict_accepts_legacy_soundtrack_path_field(self):
        # Older saved projects had a top-level soundtrack_path string, no
        # AudioSettings block. Make sure those still load cleanly.
        loaded = SlideshowProject.from_dict({
            "name": "Legacy",
            "soundtrack_path": "C:/old.mp3",
            "items": [],
        })
        assert loaded.audio is not None
        assert loaded.audio.soundtrack_path == "C:/old.mp3"

    def test_from_dict_tolerates_missing_optional_fields(self):
        # A barely-populated dict should still produce a valid project
        # using all the documented defaults.
        loaded = SlideshowProject.from_dict({})
        assert loaded.name == "Slideshow"
        assert loaded.seed == 0
        assert loaded.items == []
        assert loaded.default_item_duration_seconds == 4.0
        assert loaded.default_transition.kind == "dissolve"
        assert loaded.default_motion.kind == "none"
        assert loaded.motion_intensity == 1.0
        assert loaded.audio is None
        assert loaded.target_total_duration_seconds is None

    def test_from_dict_accepts_pre_motion_payload(self):
        # Projects saved before MotionChoice was added didn't have a
        # ``default_motion`` field or per-item ``motion`` field; loading
        # them must still produce a working project with sensible
        # defaults (kind="none" → no motion applied at build time).
        loaded = SlideshowProject.from_dict({
            "schema_version": 1,
            "name": "Old Show",
            "default_item_duration_seconds": 4.0,
            "default_transition": {"kind": "dissolve", "duration_frames": 24},
            "items": [
                {"path": "a.jpg", "title_text": "Hi"},
                {"path": "b.jpg"},
            ],
        })
        assert loaded.default_motion.kind == "none"
        assert all(it.motion is None for it in loaded.items)
        assert loaded.items[0].title is not None
        assert loaded.items[0].title.text == "Hi"


# --------------------------------------------------------------------------- #
# FramingSettings
# --------------------------------------------------------------------------- #

class TestFramingSettings:
    def test_defaults_reproduce_resolves_own_behaviour(self):
        settings = pm.FramingSettings()
        assert settings.mode == "fit"
        assert settings.backdrop == "none"
        assert settings.is_default()
        assert settings.backdrop_alpha == 0.0

    def test_a_backdrop_makes_it_non_default(self):
        assert not pm.FramingSettings(backdrop="solid").is_default()
        assert pm.FramingSettings(backdrop="solid").backdrop_alpha == 1.0

    def test_fill_makes_it_non_default(self):
        assert not pm.FramingSettings(mode="fill").is_default()

    def test_rejects_unknown_mode(self):
        with pytest.raises(ValueError, match="mode"):
            pm.FramingSettings(mode="stretch")

    def test_accumulate_is_supported(self):
        settings = pm.FramingSettings.from_dict({"backdrop": "accumulate"})
        assert settings.backdrop_alpha == 1.0
        assert not settings.is_default()
        assert not settings.stacked  # Older piles should not suddenly change pose.

    def test_stacking_is_an_explicit_opt_in(self):
        assert not pm.FramingSettings(stacked=True).is_default()
        with pytest.raises(ValueError, match="stacked"):
            pm.FramingSettings.from_dict({"stacked": "false"})

    def test_rejects_unimplemented_backdrop(self):
        # Better to fail loudly than to silently ignore a backdrop the
        # builder cannot draw yet.
        with pytest.raises(ValueError, match="backdrop"):
            pm.FramingSettings(backdrop="dominant")

    def test_rejects_out_of_range_colour(self):
        with pytest.raises(ValueError, match="backdrop_color"):
            pm.FramingSettings(backdrop="solid", backdrop_color=(1.5, 0.0, 0.0))

    def test_colour_is_normalised_to_a_tuple_of_floats(self):
        settings = pm.FramingSettings(backdrop="solid", backdrop_color=[0, 1, 0])
        assert settings.backdrop_color == (0.0, 1.0, 0.0)

    def test_round_trips_through_a_dict(self):
        settings = pm.FramingSettings(
            mode="fill", backdrop="solid", backdrop_color=(0.1, 0.2, 0.3)
        )
        assert pm.FramingSettings.from_dict(settings.to_dict()) == settings

    def test_project_round_trips_framing(self):
        project = pm.SlideshowProject(name="p")
        project.framing = pm.FramingSettings(mode="fill", backdrop="solid", stacked=True)
        restored = pm.SlideshowProject.from_json(project.to_json())
        assert restored.framing == project.framing

    def test_project_without_framing_gets_the_default(self):
        # Files written before framing existed must still load.
        restored = pm.SlideshowProject.from_dict({"name": "p", "items": []})
        assert restored.framing == pm.FramingSettings()
