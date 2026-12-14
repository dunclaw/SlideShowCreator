"""UI and menu handoff coverage without a Resolve installation."""

import json
from pathlib import Path
import runpy
from threading import Event, current_thread, main_thread
from types import SimpleNamespace
import wave

import pytest

from slideshow import audio_analysis, resolve_ui
from slideshow.folder_project import gather_images, project_from_folder
from slideshow.project_model import (
    FramingSettings, MotionChoice, SlideshowProject, TitleSpec, TransitionChoice,
)
from slideshow.soundtrack import Soundtrack
from slideshow.transitions import registered_kinds


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def images(tmp_path):
    for name in ("b.PNG", "a.jpg", "notes.txt"):
        (tmp_path / name).touch()
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "hidden.jpg").touch()
    return tmp_path


def test_folder_project_uses_same_alphabetical_order_as_demo(images):
    assert [Path(path).name for path in gather_images(images)] == ["a.jpg", "b.PNG"]
    project = project_from_folder(str(images), "2.5", "auto", "  Family  ")
    assert project.name == "Family"
    assert project.default_item_duration_seconds == 2.5
    assert project.default_transition.kind == "auto"
    assert project.framing.is_default()
    assert project.target_total_duration_seconds is None
    assert all(item.duration_seconds is None and item.title is None for item in project.items)
    assert all(Path(item.path).is_absolute() for item in project.items)


def test_folder_order_preserves_demo_case_sensitive_sort(images):
    (images / "C.jpg").touch()
    assert [Path(path).name for path in gather_images(images)] == ["C.jpg", "a.jpg", "b.PNG"]


@pytest.mark.parametrize("seconds", ["", "bad", "0", "-1", "nan", "inf", "-inf"])
def test_invalid_duration_is_rejected(images, seconds):
    with pytest.raises(ValueError, match="seconds"):
        project_from_folder(str(images), seconds, "dissolve", "Slideshow")


@pytest.mark.parametrize(
    "folder,transition,name,match",
    [
        ("", "dissolve", "Slides", "Choose a folder"),
        ("missing", "dissolve", "Slides", "Not an image directory"),
        ("", "bogus", "Slides", "Unknown transition"),
        ("", "dissolve", "  ", "timeline name"),
    ],
)
def test_invalid_inputs_are_rejected(folder, transition, name, match):
    with pytest.raises(ValueError, match=match):
        project_from_folder(folder, 4, transition, name)


def test_empty_folder_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="No supported images"):
        project_from_folder(str(tmp_path), 4, "none", "Slides")


class FakeUI:
    def __getattr__(self, kind):
        def create(value, children=None):
            return (kind, value if children is None else children)
        return create


class FakeCombo(SimpleNamespace):
    def __init__(self, events, **attributes):
        super().__init__(**attributes)
        self.events = events
        self.values = []
        self._index = -1

    @property
    def CurrentIndex(self):
        return self._index

    @CurrentIndex.setter
    def CurrentIndex(self, index):
        if self._index != index:
            self._index = index
            handler = getattr(self.events, "CurrentIndexChanged", None)
            if handler:
                handler({"Index": index})

    def Clear(self):
        self.values.clear()
        self.CurrentIndex = -1

    def AddItems(self, values):
        self.values.extend(values)
        if self.CurrentIndex == -1 and self.values:
            self.CurrentIndex = 0


class FakeDispatcher:
    def __init__(self):
        self.items = {}
        self.events = []
        self.exited = False
        self.visible = False

    def AddWindow(self, attributes, layout):
        events = {attributes["ID"]: SimpleNamespace()}

        def queue(key, name, event):
            assert current_thread() is main_thread()
            self.events.append((getattr(getattr(self.window.On, key), name), event))

        def collect(node):
            kind, value = node
            if isinstance(value, list):
                for child in value:
                    collect(child)
            elif isinstance(value, dict) and "ID" in value:
                assert value["ID"] not in events
                on = events[value["ID"]] = SimpleNamespace()
                item = FakeCombo(on, **value) if kind == "ComboBox" else SimpleNamespace(**value)
                if kind == "LineEdit" and not hasattr(item, "Text"):
                    item.Text = ""
                item.Enabled = value.get("Enabled", True)
                item.QueueEvent = lambda name, event: queue(value["ID"], name, event)
                self.items[value["ID"]] = item
        collect(layout)
        self.window = SimpleNamespace(
            On=SimpleNamespace(**events),
            GetItems=lambda: self.items,
            Show=lambda: setattr(self, "visible", True),
            Hide=lambda: setattr(self, "visible", False),
        )
        return self.window

    def deliver_events(self):
        while self.events:
            handler, event = self.events.pop(0)
            handler(event)

    def ExitLoop(self):
        self.exited = True

    def RunLoop(self):
        assert self.visible
        self.window.On.Close.Clicked({})


@pytest.fixture
def dialog(images, monkeypatch, tmp_path):
    context = SimpleNamespace(
        project=SimpleNamespace(
            GetName=lambda: "Open project",
            GetUniqueId=lambda: "original",
            GetSetting=lambda key: "24",
        ),
        fusion=SimpleNamespace(RequestDir=lambda initial: str(images)),
    )
    manager = SimpleNamespace(GetCurrentProject=lambda: context.project)
    context.resolve = SimpleNamespace(GetProjectManager=lambda: manager)
    monkeypatch.setattr(resolve_ui, "project_directory", lambda: tmp_path / "records")
    dispatcher = FakeDispatcher()
    dialog = resolve_ui.SlideshowDialog(context, FakeUI(), dispatcher)
    dialog.browse({})
    yield dialog
    dialog.music.close()


def select(dialog, key, label):
    combo = dialog.items[key]
    combo.CurrentIndex = combo.values.index(label)


def test_default_look_preserves_folder_settings_and_offers_every_transition_once(dialog):
    project = SlideshowProject()
    dialog.look.apply(project)
    assert project == SlideshowProject()
    assert not any(dialog.items[key].Enabled for key in (
        "BackdropColor", "Direction", "Intensity", "TransitionFrames", "Seed",
    ))
    assert sorted(dialog.transition_kinds) == sorted(["auto", *registered_kinds()])
    labels = dialog.items["Transition"].values
    assert len(set(labels)) == len(dialog.transition_kinds)
    assert not any("_" in label for label in labels)
    select(dialog, "Transition", "Page turn (lift away)")
    dialog.look.apply(project)
    assert project.default_transition == TransitionChoice("page_turn_away")


def test_build_saves_json_before_using_existing_builder(dialog, monkeypatch, tmp_path):
    select(dialog, "Transition", "Auto (mix)")
    select(dialog, "TransitionLength", "Fixed")
    assert dialog.items["TransitionFrames"].Enabled
    dialog.items["TransitionFrames"].Text = "18"
    select(dialog, "Framing", "Fill (crop to frame)")
    dialog.items["Stacked"].Checked = True
    dialog.window.On.Stacked.Clicked({})
    assert not dialog.items["Backdrop"].Enabled and dialog.items["BackdropColor"].Enabled
    dialog.items["BackdropColor"].Color = {"R": 0.25, "G": 0.5, "B": 0.75, "A": 1}
    select(dialog, "Motion", "Auto")
    assert not dialog.items["Direction"].Enabled and dialog.items["Intensity"].Enabled
    dialog.items["Intensity"].Value = 50
    dialog.window.On.Intensity.ValueChanged({})
    assert dialog.items["IntensityValue"].Text == "50%"
    assert dialog.items["Seed"].Enabled
    dialog.items["Seed"].Value = 14
    dialog.items["TotalLength"].Text = "1:30.5"
    dialog.items["PhotoSeconds"].Text = "5.5"
    dialog.items["Caption"].Text = "Arrival"
    dialog.items["CaptionPosition"].CurrentIndex = 0
    dialog.items["CaptionSeconds"].Text = "2"
    dialog.items["Photo"].CurrentIndex = 1
    assert not dialog.items["Caption"].Text
    dialog.items["Caption"].Text = "Sunset"
    dialog.items["CaptionPosition"].CurrentIndex = 2
    dialog.items["Photo"].CurrentIndex = 0
    assert dialog.items["Caption"].Text == "Arrival"
    dialog.items["Caption"].Text = "Arriving by train"

    def build(project, context):
        records = list((tmp_path / "records").glob("*/project.json"))
        assert len(records) == 1
        saved = SlideshowProject.load_from_file(str(records[0]))
        assert saved.to_dict() == project.to_dict()
        assert saved.default_transition == TransitionChoice("auto", 18)
        assert saved.framing == FramingSettings("fill", "accumulate", (0.25, 0.5, 0.75), True)
        assert saved.default_motion == MotionChoice("auto")
        assert saved.motion_intensity == 0.5 and saved.seed == 14
        assert saved.target_total_duration_seconds == 90.5
        first, second = saved.items
        assert first.duration_seconds == 5.5 and first.locked_duration
        assert first.title == TitleSpec("Arriving by train", position="top", show_for_seconds=2)
        assert second.duration_seconds is None and not second.locked_duration
        assert second.title == TitleSpec("Sunset", position="bottom")
        assert context.resolve is dialog.context.resolve
        assert not dialog.items["Build"].Enabled
        return SimpleNamespace(timeline=SimpleNamespace(GetName=lambda: project.name))

    monkeypatch.setattr(resolve_ui, "build_slideshow", build)
    dialog.window.On.Build.Clicked({})
    assert "Created timeline 'Slideshow'" in dialog.items["Status"].PlainText
    assert "Build record:" in dialog.items["Status"].PlainText
    assert dialog.items["Build"].Enabled
    assert dialog.items["Browse"].Enabled
    assert dialog.items["Close"].Enabled


def test_background_follows_visible_edges_and_restores_the_fit_choice(dialog):
    project = SlideshowProject()
    select(dialog, "Backdrop", "Solid color")
    assert dialog.items["BackdropColor"].Enabled
    dialog.items["BackdropColor"].Color = {"R": 0.1, "G": 0.2, "B": 0.3}
    dialog.items["Stacked"].Checked = True
    dialog.window.On.Stacked.Clicked({})
    select(dialog, "Framing", "Fill (crop to frame)")
    dialog.items["Stacked"].Checked = False
    dialog.window.On.Stacked.Clicked({})
    assert not dialog.items["Backdrop"].Enabled and not dialog.items["BackdropColor"].Enabled
    dialog.look.apply(project)
    assert project.framing == FramingSettings(mode="fill")

    select(dialog, "Transition", "Throw a print")
    assert dialog.items["Backdrop"].Enabled and dialog.items["Seed"].Enabled
    dialog.look.apply(project)
    assert project.framing == FramingSettings("fill", "solid", (0.1, 0.2, 0.3))
    select(dialog, "Framing", "Fit (whole photo)")
    select(dialog, "Backdrop", "Blurred photo")
    assert not dialog.items["BackdropColor"].Enabled
    dialog.look.apply(project)
    assert project.framing == FramingSettings(backdrop="blur")
    select(dialog, "Backdrop", "Earlier photos")
    dialog.look.apply(project)
    assert project.framing == FramingSettings(backdrop="accumulate", backdrop_color=(0.1, 0.2, 0.3))


def test_pan_moves_by_default_and_disabled_settings_do_not_leak_into_cuts(dialog):
    project = SlideshowProject()
    select(dialog, "Motion", "Pan")
    assert dialog.items["Direction"].Enabled
    assert "Center" not in dialog.items["Direction"].values
    dialog.items["Intensity"].Value = 200
    dialog.look.apply(project)
    assert project.default_motion == MotionChoice("pan", "left")
    assert project.motion_intensity == 2
    select(dialog, "Motion", "Zoom in")
    select(dialog, "Direction", "Down right")
    dialog.look.apply(project)
    assert project.default_motion == MotionChoice("zoom_in", "down_right")
    select(dialog, "Motion", "Zoom out")
    dialog.look.apply(project)
    assert project.default_motion == MotionChoice("zoom_out", "center")

    select(dialog, "TransitionLength", "Fixed")
    dialog.items["TransitionFrames"].Text = "bad"
    select(dialog, "Transition", "None (hard cuts)")
    select(dialog, "Motion", "None")
    assert not dialog.items["TransitionLength"].Enabled
    assert not dialog.items["TransitionFrames"].Enabled
    dialog.look.apply(project)
    assert project.default_transition == TransitionChoice("none")
    assert project.default_motion.is_static() and project.motion_intensity == 1


@pytest.mark.parametrize(
    "key,attribute,value,message",
    [
        ("Seconds", "Text", "nan", "finite, positive"),
        ("PhotoSeconds", "Text", "0", "a.jpg: fixed duration"),
        ("CaptionSeconds", "Text", "inf", "a.jpg: caption duration"),
        ("TotalLength", "Text", "1:60", "minutes:seconds"),
        ("TotalLength", "Text", "-1", "finite, positive"),
        ("TotalLength", "Text", "2", "Cannot fit"),
        ("Transition", "_index", -1, "Choose a transition"),  # Unset without emitting an event.
        ("TransitionFrames", "Text", "0", "positive whole number of frames"),
        ("TransitionFrames", "Text", "1.5", "positive whole number of frames"),
        ("BackdropColor", "Color", {"R": 1}, "Choose a background color"),
        ("Intensity", "Value", float("nan"), "Intensity"),
        ("Seed", "Value", 1.5, "Variation"),
    ],
)
def test_invalid_input_does_not_build_or_write_records(
    dialog, monkeypatch, tmp_path, key, attribute, value, message
):
    def unexpected(*args, **kwargs):
        pytest.fail("Invalid input must not reach Resolve")

    monkeypatch.setattr(resolve_ui, "build_slideshow", unexpected)
    dialog.items["Caption"].Text = "Arrival"
    select(dialog, "TransitionLength", "Fixed")
    dialog.items["TransitionFrames"].Text = "48"  # A 2s target fits only with a shorter overlap.
    select(dialog, "Motion", "Auto")
    select(dialog, "Backdrop", "Solid color")
    setattr(dialog.items[key], attribute, value)
    dialog.items["Photo"].CurrentIndex = 1
    dialog.build({})
    assert message in dialog.items["Status"].PlainText
    assert not (tmp_path / "records").exists()
    assert dialog.items["Build"].Enabled


def test_refresh_keeps_edits_with_files_and_clearing_restores_defaults(dialog, images, monkeypatch):
    items = dialog.items
    items["PhotoSeconds"].Text = "3"
    items["Caption"].Text = "Original"
    items["CaptionSeconds"].Text = "1"
    items["CaptionPosition"].CurrentIndex = 0
    (images / "0.jpg").touch()
    dialog.window.On.Refresh.Clicked({})
    assert items["Photo"].CurrentIndex == 1
    assert items["Caption"].Text == "Original"
    items["Photo"].CurrentIndex = 0
    assert items["Caption"].Text == items["PhotoSeconds"].Text == ""
    items["Caption"].Text = "First"
    items["Photo"].CurrentIndex = 1
    dialog.window.On.ClearCaption.Clicked({})
    assert not items["Caption"].Text and not items["CaptionSeconds"].Text
    assert items["PhotoSeconds"].Text == "3"
    items["PhotoSeconds"].Text = ""
    items["TotalLength"].Text = "12.5"
    (images / "b.PNG").unlink()

    def build(project, context):
        assert project.target_total_duration_seconds == 12.5
        first, second = project.items
        assert Path(first.path).name == "0.jpg" and first.title == TitleSpec("First")
        assert second.title is None
        assert second.duration_seconds is None and not second.locked_duration
        return SimpleNamespace(timeline=SimpleNamespace(GetName=lambda: project.name))

    monkeypatch.setattr(resolve_ui, "build_slideshow", build)
    dialog.build({})
    assert "Created timeline" in items["Status"].PlainText
    assert items["Photo"].values == ["1 of 2: 0.jpg", "2 of 2: a.jpg"]


def test_pasted_folder_disables_stale_editor_and_never_reuses_a_filename(dialog, images):
    other = images / "other"
    other.mkdir()
    (other / "a.jpg").touch()
    items = dialog.items
    items["Caption"].Text = "Old folder"
    items["PhotoSeconds"].Text = "6"
    items["Folder"].Text = str(other)
    dialog.window.On.Folder.TextEdited({})
    assert not items["Photo"].Enabled and not items["Caption"].Enabled
    dialog.window.On.Folder.ReturnPressed({})
    assert items["Photo"].values == ["1 of 1: a.jpg"]
    assert items["Caption"].Enabled
    assert items["Caption"].Text == items["PhotoSeconds"].Text == ""
    (other / "a.jpg").unlink()
    dialog.window.On.Refresh.Clicked({})
    assert "No supported images" in items["Status"].PlainText
    assert not items["Photo"].values and not items["Caption"].Enabled


def test_build_failure_is_visible_and_retry_is_enabled(dialog, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("Import failed")

    monkeypatch.setattr(resolve_ui, "build_slideshow", fail)
    dialog.build({})
    assert "Import failed" in dialog.items["Status"].PlainText
    assert "partial timeline" in dialog.items["Status"].PlainText
    assert dialog.items["Build"].Enabled


def test_no_open_project_does_not_write_or_build(dialog, monkeypatch, tmp_path):
    class MissingProject:
        @property
        def project(self):
            raise RuntimeError("No project is open in DaVinci Resolve.")

    dialog.context = MissingProject()
    dialog.build({})
    assert "No project is open" in dialog.items["Status"].PlainText
    assert not (tmp_path / "records").exists()
    assert dialog.items["Build"].Enabled


def test_folder_picker_cancel_keeps_previous_folder(dialog):
    previous = dialog.items["Folder"].Text
    dialog.context.fusion.RequestDir = lambda initial: None
    dialog.browse({})
    assert dialog.items["Folder"].Text == previous


def test_close_exits_and_hides_window(dialog):
    dialog.run()
    assert dialog.dispatcher.exited
    assert not dialog.dispatcher.visible


@pytest.fixture
def music(dialog, tmp_path):
    song = tmp_path / "a song.wav"
    with wave.open(str(song), "wb") as output:
        output.setparams((1, 2, 8000, 0, "NONE", ""))
        output.writeframes(b"\x10\x01" * 20000)
    dialog.context.fusion.RequestFile = lambda: str(song)
    dialog.window.On.MusicBrowse.Clicked({})
    dialog.dispatcher.deliver_events()
    assert "2.50 s" in dialog.items["MusicInfo"].Text
    return song


def test_music_fades_off_thread_and_fit_and_clear_need_no_analysis(
    dialog, music, monkeypatch, tmp_path
):
    def unexpected(track):
        pytest.fail("Playback and fitting do not need beat detection")

    playback = Soundtrack.playback_path

    def render(track, seconds):
        assert current_thread() is not main_thread()
        return playback(track, seconds)

    monkeypatch.setattr(audio_analysis, "_analyze", unexpected)
    monkeypatch.setattr(Soundtrack, "playback_path", render)
    builds = []

    def build(project, context, prepared_soundtrack=None):
        assert current_thread() is main_thread()
        assert context.project is dialog.context.project
        records = list((tmp_path / "records").glob("*/project.json"))
        assert any(SlideshowProject.load_from_file(p) == project for p in records)
        builds.append((project, prepared_soundtrack))
        return SimpleNamespace(timeline=SimpleNamespace(GetName=lambda: project.name))

    monkeypatch.setattr(resolve_ui, "build_slideshow", build)
    dialog.context.fusion.RequestFile = lambda: None
    dialog.window.On.MusicBrowse.Clicked({})
    dialog.items["Transition"].CurrentIndex = dialog.transition_kinds.index("none")
    dialog.items["Seconds"].Text = "0.5"
    dialog.items["MusicTolerance"].Text = "ignored while off"
    dialog.build({})
    dialog.build({})
    assert not builds and not dialog.items["Build"].Enabled
    assert not dialog.items["Refresh"].Enabled and not dialog.items["Caption"].Enabled
    dialog.dispatcher.deliver_events()
    assert dialog.items["Refresh"].Enabled and dialog.items["Caption"].Enabled
    [(project, prepared)] = builds
    assert not project.audio.beat_sync_enabled and project.target_total_duration_seconds is None
    assert prepared.path.parent == tmp_path / "music"
    with wave.open(str(prepared.path), "rb") as trimmed:
        assert trimmed.getnframes() == 8000

    dialog.items["MusicFit"].Checked = True
    dialog.items["Caption"].Text = "Arrival"
    dialog.items["PhotoSeconds"].Text = "1"
    select(dialog, "Motion", "Zoom in")
    dialog.build({})
    dialog.dispatcher.deliver_events()
    project, prepared = builds[1]
    assert project.target_total_duration_seconds == 2.5
    assert project.items[0].locked_duration and project.items[0].duration_seconds == 1
    assert project.items[0].title == TitleSpec("Arrival")
    assert project.default_motion == MotionChoice("zoom_in")
    assert prepared.path == music
    assert not list(tmp_path.rglob("*.beatcache.json"))
    dialog.window.On.MusicClear.Clicked({})
    dialog.build({})
    project, prepared = builds[2]
    assert project.audio is prepared is None and project.target_total_duration_seconds is None
    assert not dialog.dispatcher.events


def test_music_sync_reuses_analysis_for_all_streams(dialog, music, tmp_path, monkeypatch):
    analysis = audio_analysis.AudioAnalysis(2.5, 120, [0.5, 1], [1], [])
    analyzed = []
    builds = []

    def analyze(track):
        assert current_thread() is not main_thread()
        analyzed.append(track.source)
        return analysis

    def build(project, context, prepared_soundtrack):
        builds.append((project.audio, prepared_soundtrack.hits))
        return SimpleNamespace(timeline=SimpleNamespace(GetName=lambda: project.name))

    monkeypatch.setattr(audio_analysis, "_analyze", analyze)
    monkeypatch.setattr(resolve_ui, "build_slideshow", build)
    dialog.items["MusicFit"].Checked = True
    dialog.items["MusicTolerance"].Text = "0.4"
    for index, stream in enumerate(("beat", "downbeat", "onset"), start=1):
        dialog.items["MusicSync"].CurrentIndex = index
        assert dialog.items["MusicTolerance"].Enabled
        dialog.build({})
        dialog.dispatcher.deliver_events()
        audio, hits = builds[index - 1]
        assert audio.beat_sync_enabled and audio.snap_to == stream
        assert audio.tolerance_seconds == 0.4 and hits == analysis.hits(stream)
        assert "120.0 BPM" in dialog.items["MusicInfo"].Text
        assert Path(audio.analysis_cache_path).parent == tmp_path / "music"
    assert "No onsets" in dialog.items["MusicInfo"].Text
    assert analyzed == [music]
    assert len(list(tmp_path.rglob("*.beatcache.json"))) == 1


def test_music_input_errors_do_not_start_a_build(dialog, music, tmp_path, monkeypatch):
    dialog.items["MusicSync"].CurrentIndex = 1
    for invalid in ("", "nan", "inf", "-0.1"):
        dialog.items["MusicTolerance"].Text = invalid
        dialog.build({})
        assert "Max shift" in dialog.items["Status"].PlainText
        assert not dialog.music.pending
    dialog.items["TotalLength"].Text = "0:12"
    dialog.items["MusicFit"].Checked = True
    dialog.build({})
    assert "Clear the total length" in dialog.items["Status"].PlainText
    assert dialog.items["TotalLength"].Text == "0:12" and not dialog.music.pending
    dialog.items["MusicFit"].Checked = False
    dialog.items["TotalLength"].Text = "0.01"
    dialog.items["MusicTolerance"].Text = "0.25"
    monkeypatch.setattr(audio_analysis, "_analyze", lambda track: pytest.fail("Impossible target"))
    dialog.build({})
    dialog.dispatcher.deliver_events()
    assert "Cannot fit target duration" in dialog.items["Status"].PlainText
    dialog.items["MusicSync"].CurrentIndex = 0
    music.unlink()
    dialog.build({})
    dialog.dispatcher.deliver_events()
    assert "Soundtrack not found" in dialog.items["Status"].PlainText
    assert not (tmp_path / "records").exists()
    assert dialog.items["Build"].Enabled and dialog.items["MusicClear"].Enabled


@pytest.mark.parametrize("close", [False, True])
def test_music_completion_after_close_or_project_switch_is_discarded(
    dialog, music, tmp_path, monkeypatch, close
):
    started, release = Event(), Event()

    def analyze(track):
        started.set()
        assert release.wait(3)
        return audio_analysis.AudioAnalysis(2.5, 120, [1], [], [])

    monkeypatch.setattr(audio_analysis, "_analyze", analyze)
    dialog.items["MusicSync"].CurrentIndex = 1
    dialog.build({})
    job = dialog.music.pending
    try:
        assert started.wait(3)
        assert dialog.items["Close"].Enabled
        if close:
            dialog.window.On.SlideShowCreator.Close({})
        else:
            dialog.context.project.GetUniqueId = lambda: "same name, different project"
    finally:
        release.set()
    job.result(timeout=3)
    dialog.dispatcher.deliver_events()
    assert not (tmp_path / "records").exists()
    if close:
        assert dialog.dispatcher.exited
    else:
        assert "project changed" in dialog.items["Status"].PlainText
        assert dialog.items["Build"].Enabled


def load_launcher(tmp_path):
    module = runpy.run_path(str(ROOT / "scripts" / "SlideShowCreator.py"))
    main = module["main"]
    main.__globals__["__file__"] = str(tmp_path / "SlideShowCreator.py")
    return main


def test_launcher_missing_setup_is_actionable(tmp_path, capsys):
    load_launcher(tmp_path)()
    error = capsys.readouterr().err
    assert "could not start" in error
    assert "Setup.js" in error and "Install or repair" in error
    assert str(tmp_path / "SlideShowCreator.json") in error


def test_launcher_hands_off_to_pinned_python_without_host_environment(tmp_path, monkeypatch):
    main = load_launcher(tmp_path)
    python = tmp_path / "sidecar with spaces" / "python.exe"
    python.parent.mkdir()
    python.touch()
    log = tmp_path / "logs" / "sidecar.log"
    (tmp_path / "SlideShowCreator.json").write_text(
        json.dumps({"python": str(python), "log": str(log)}), encoding="utf-8"
    )
    monkeypatch.setenv("PYTHONHOME", "host-python")
    monkeypatch.setenv("PYTHONPATH", "host-modules")
    calls = []
    monkeypatch.setattr(main.__globals__["subprocess"], "Popen", lambda *a, **kw: calls.append((a, kw)))
    main()
    args, kwargs = calls[0]
    assert args[0] == [str(python), "-I", "-u", "-m", "slideshow.resolve_ui"]
    assert "PYTHONHOME" not in kwargs["env"]
    assert "PYTHONPATH" not in kwargs["env"]
    assert not kwargs.get("shell")
    assert log.exists()


def test_launcher_deleted_venv_is_actionable(tmp_path, capsys):
    (tmp_path / "SlideShowCreator.json").write_text(
        json.dumps({"python": str(tmp_path / "missing.exe"), "log": str(tmp_path / "log")}),
        encoding="utf-8",
    )
    load_launcher(tmp_path)()
    assert "Python is missing" in capsys.readouterr().err


def test_launcher_malformed_config_is_actionable(tmp_path, capsys):
    (tmp_path / "SlideShowCreator.json").write_text("{bad json", encoding="utf-8")
    load_launcher(tmp_path)()
    assert "install_resolve_launcher.py" in capsys.readouterr().err


def test_installer_copies_thin_launcher_and_records_interpreter(tmp_path, monkeypatch):
    installer = runpy.run_path(str(ROOT / "scripts" / "install_resolve_launcher.py"))
    main = installer["main"]
    monkeypatch.setattr(main.__globals__["sys"], "prefix", "sidecar-venv")
    monkeypatch.setattr(main.__globals__["sys"], "base_prefix", "system-python")
    calls = []
    monkeypatch.setattr(
        main.__globals__["subprocess"], "run", lambda *a, **kw: calls.append((a, kw))
    )
    assert main(["--scripts-dir", str(tmp_path)]) == 0
    config = json.loads((tmp_path / "SlideShowCreator.json").read_text(encoding="utf-8"))
    assert config["python"] == main.__globals__["sys"].executable
    assert calls[0][0][0][-1] == "import slideshow.resolve_ui"

    # Resolve's fuscript host runs menu scripts with __file__ = None.
    installed = runpy.run_path(str(tmp_path / "SlideShowCreator.py"))
    assert installed["CONFIG_PATH"] == str(tmp_path / "SlideShowCreator.json")
    launched = []
    launch = installed["main"]
    launch.__globals__["__file__"] = None
    monkeypatch.setattr(
        launch.__globals__["subprocess"], "Popen", lambda *a, **kw: launched.append(a)
    )
    launch()
    assert launched[0][0][0] == config["python"]


def test_installer_rejects_system_python(monkeypatch):
    installer = runpy.run_path(str(ROOT / "scripts" / "install_resolve_launcher.py"))
    monkeypatch.setattr(installer["main"].__globals__["sys"], "prefix", "system")
    monkeypatch.setattr(installer["main"].__globals__["sys"], "base_prefix", "system")
    with pytest.raises(SystemExit, match="2"):
        installer["main"]([])
