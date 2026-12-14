"""First-run and repair checks with no live SDK, package installation or network."""

import hashlib
import io
import json
import subprocess
import sys
from unittest.mock import Mock

import pytest

from scripts import setup_probe as probe, windows_setup as setup
from slideshow import resolve_bridge


@pytest.fixture
def worker(tmp_path):
    return setup.Setup(tmp_path, tmp_path / "Utility", io.StringIO(), Mock())


def test_isolated_probes_survive_crashes_and_timeouts(worker, monkeypatch):
    monkeypatch.setenv("PYTHONHOME", "host")
    monkeypatch.setenv("PYTHONPATH", "host")
    monkeypatch.setenv("PIP_TARGET", "host")
    run = Mock(side_effect=[
        subprocess.CalledProcessError(0xC0000005, "crashed"),
        subprocess.TimeoutExpired("hung", 20),
        None,
    ])
    monkeypatch.setattr(subprocess, "run", run)
    worker.phase(1, "Connecting", "")
    assert worker.choose_python(["crashed", "hung", "working"]) == "working"
    for args, options in run.call_args_list:
        assert args[0][1] == "-I" and args[0][-1] == "candidate"
        assert options["check"] and options["timeout"] > 0
        assert not {"PYTHONHOME", "PYTHONPATH", "PIP_TARGET"} & options["env"].keys()
    run.side_effect = subprocess.CalledProcessError(probe.NO_CONNECTION, "blocked")
    with pytest.raises(setup.SetupError, match="External scripting"):
        worker.choose_python(["blocked"])


def test_candidate_requires_live_connection_and_window_support(monkeypatch):
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(sys, "prefix", sys.base_prefix)
    monkeypatch.setattr(probe.sysconfig, "get_platform", lambda: "win-amd64")
    resolve = Mock()
    get = Mock(side_effect=[resolve_bridge.ResolveNotRunningError("blocked"), resolve, resolve])
    monkeypatch.setattr(resolve_bridge, "get_resolve", get)
    assert probe.main("candidate") == probe.NO_CONNECTION
    resolve.Fusion.return_value.UIManager = None
    assert probe.main("candidate") == probe.NO_UI
    resolve.Fusion.return_value.UIManager = object()
    assert probe.main("candidate") == 0
    resolve.GetProjectManager.assert_not_called()


def test_repair_replaces_only_incomplete_slot_and_publishes_last(worker, monkeypatch):
    worker.destination.mkdir()
    config = worker.destination / "SlideShowCreator.json"
    config.write_text("{broken", encoding="utf-8")
    previous = setup.prepare_slot(worker.home, worker.destination, worker.log) / "Scripts" / "python.exe"
    previous.parent.mkdir(parents=True)
    previous.touch()
    config.write_text(json.dumps({"python": str(previous)}), encoding="utf-8")
    interrupted = setup.prepare_slot(worker.home, worker.destination, worker.log)
    interrupted.mkdir()
    (interrupted / "partial").touch()
    monkeypatch.setattr(setup, "ensure_model", lambda *_: pytest.fail("Download was skipped"))
    commands = []

    def simulate(python, *args, **options):
        commands.append((python, args))
        if args[:2] == ("-m", "venv"):
            assert args[2] == interrupted and not interrupted.exists()
        if options.get("stream"):
            worker.download_progress(["Downloading opencv_contrib_python-4.whl", "Progress 10 of 40"])
        if args[0] == setup.HERE / "install_resolve_launcher.py":
            assert args[-1] == worker.destination
            assert (interrupted / "Lib" / "site-packages" / "slideshow" / "resolve_ui.py").is_file()
            raise PermissionError("cannot replace launcher")

    monkeypatch.setattr(worker, "command", simulate)
    with pytest.raises(PermissionError):
        worker.install(["base"], model=False)
    assert previous.is_file() and json.loads(config.read_text())["python"] == str(previous)
    assert any("25%" in call.args[-1] for call in worker.progress.call_args_list)
    assert all(python == interrupted / "Scripts" / "python.exe" for python, _ in commands[2:])
    assert commands[-2][1][-1] == "installed"
    assert all("scratch" not in args for _, args in commands)


def test_repair_refuses_unowned_folder(worker):
    unrelated = worker.home / "runtime-a" / "engine"
    unrelated.mkdir(parents=True)
    with pytest.raises(setup.SetupError, match="Move that folder"):
        setup.prepare_slot(worker.home, worker.destination, worker.log)
    assert unrelated.is_dir()


def test_model_verified_before_replacement_and_reused(tmp_path, monkeypatch):
    path = tmp_path / "models" / setup.MODEL
    path.parent.mkdir()
    path.write_bytes(b"old")
    monkeypatch.setattr(setup, "MODEL_SIZE", 3)
    monkeypatch.setattr(setup, "MODEL_SHA256", hashlib.sha256(b"new").hexdigest())
    download = Mock(side_effect=[io.BytesIO(b"bad"), io.BytesIO(b"new")])
    monkeypatch.setattr(setup.urllib.request, "urlopen", download)
    with pytest.raises(setup.SetupError, match="verification"):
        setup.ensure_model(tmp_path, Mock())
    assert path.read_bytes() == b"old"
    setup.ensure_model(tmp_path, Mock())
    setup.ensure_model(tmp_path, Mock())
    assert path.read_bytes() == b"new" and download.call_count == 2


@pytest.fixture
def scratch():
    manager = Mock(spec=["GetCurrentProject"])
    project = manager.GetCurrentProject.return_value
    project.GetName.return_value = probe.SCRATCH_PROJECT
    project.GetUniqueId.return_value = "scratch"
    project.GetTimelineCount.return_value = 0
    project.GetCurrentTimeline.return_value = None
    pool = project.GetMediaPool.return_value
    root = pool.GetRootFolder.return_value
    root.GetClipList.return_value = []
    root.GetSubFolderList.return_value = []
    timeline = pool.CreateEmptyTimeline.return_value
    timeline.GetUniqueId.return_value = "new"
    timeline.GetName.return_value = "test"
    timeline.GetTrackCount.return_value = 1
    timeline.GetItemListInTrack.return_value = []
    project.GetTimelineByIndex.return_value = timeline

    def create(name):
        project.GetTimelineCount.return_value = 1
        return timeline

    def remove(timelines):
        assert timelines == [timeline]
        project.GetTimelineCount.return_value = 0
        return True

    pool.CreateEmptyTimeline.side_effect = create
    pool.DeleteTimelines.side_effect = remove
    return manager, project, pool


def test_only_an_empty_named_scratch_project_is_eligible(scratch):
    manager, project, pool = scratch
    project.GetName.return_value = "Family"
    assert probe.check_timeline(manager, "test") == probe.UNSAFE_PROJECT
    project.GetName.return_value = probe.SCRATCH_PROJECT
    pool.GetRootFolder.return_value.GetClipList.return_value = [object()]
    assert probe.check_timeline(manager, "test") == probe.UNSAFE_PROJECT
    pool.GetRootFolder.return_value.GetClipList.return_value = []
    project.GetTimelineCount.return_value = 1
    assert probe.check_timeline(manager, "test") == probe.UNSAFE_PROJECT
    pool.CreateEmptyTimeline.assert_not_called()
    pool.DeleteTimelines.assert_not_called()


def test_verification_removes_only_returned_timeline_and_checks_cleanup(scratch):
    manager, project, pool = scratch
    assert probe.check_timeline(manager, "test") == 0
    pool.DeleteTimelines.assert_called_once_with([pool.CreateEmptyTimeline.return_value])
    pool.DeleteTimelines.side_effect = None
    pool.DeleteTimelines.return_value = True  # Resolve reports success but still lists the timeline.
    with pytest.raises(RuntimeError, match="confirm removal"):
        probe.check_timeline(manager, "test")


@pytest.mark.parametrize("change", ["project", "timeline", "contents"])
def test_verification_refuses_ambiguous_cleanup(scratch, change):
    manager, project, pool = scratch
    if change == "project":
        manager.GetCurrentProject.side_effect = [project, project, Mock()]
    elif change == "timeline":
        project.GetTimelineByIndex.return_value = Mock()
    else:
        pool.CreateEmptyTimeline.return_value.GetItemListInTrack.return_value = [object()]
    with pytest.raises(RuntimeError):
        probe.check_timeline(manager, "test")
    pool.DeleteTimelines.assert_not_called()
