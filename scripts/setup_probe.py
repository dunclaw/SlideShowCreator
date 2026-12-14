"""Disposable process: an incompatible fusionscript.dll can crash Python."""

from pathlib import Path
import sys
import sysconfig


SCRATCH_PROJECT = "SlideShowCreator Setup"
NO_CONNECTION = 10
NO_UI = 11
UNSAFE_PROJECT = 12


def empty_project(project):
    if project is None or project.GetName() != SCRATCH_PROJECT:
        return False
    root = project.GetMediaPool().GetRootFolder()
    return (
        project.GetTimelineCount() == 0
        and project.GetCurrentTimeline() is None
        and root.GetClipList() == []
        and root.GetSubFolderList() == []
    )


def check_timeline(manager, name):
    """Never create, open, save or delete a project, or delete by timeline name."""
    project = manager.GetCurrentProject()
    if not empty_project(project):
        return UNSAFE_PROJECT
    project_id = project.GetUniqueId()
    pool = project.GetMediaPool()

    def still_open():
        current = manager.GetCurrentProject()
        return (
            current is not None and current.GetUniqueId() == project_id
            and current.GetName() == SCRATCH_PROJECT
        )

    if not project_id or not empty_project(project) or not still_open():
        return UNSAFE_PROJECT
    timeline = pool.CreateEmptyTimeline(name)
    if timeline is None or not still_open() or project.GetTimelineCount() != 1:
        raise RuntimeError("Could not confirm creation of " + name)
    created_id = timeline.GetUniqueId()
    listed = project.GetTimelineByIndex(1)
    if not created_id or listed is None or listed.GetUniqueId() != created_id:
        raise RuntimeError("Cannot identify the new timeline; refusing cleanup.")
    for kind in ("video", "audio", "subtitle"):
        for index in range(1, timeline.GetTrackCount(kind) + 1):
            if timeline.GetItemListInTrack(kind, index) != []:
                raise RuntimeError("Timeline contents changed; refusing cleanup.")
    if timeline.GetName() != name or not still_open():
        raise RuntimeError("Timeline or project changed; refusing cleanup.")
    if not pool.DeleteTimelines([timeline]) or not still_open() or not empty_project(project):
        raise RuntimeError("Could not confirm removal of " + name)
    return 0


def main(mode, *args):
    if mode == "candidate":
        if (
            sys.implementation.name != "cpython"
            or not (3, 10) <= sys.version_info[:2] <= (3, 14)
            or sysconfig.get_platform() != "win-amd64"
            or sysconfig.get_config_var("Py_GIL_DISABLED")
            or sys.prefix != sys.base_prefix
        ):
            raise RuntimeError("Expected standard Windows x64 CPython 3.10-3.14.")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    elif mode not in ("installed", "scratch") or sys.prefix == sys.base_prefix:
        raise RuntimeError("Expected an installed SlideShowCreator environment.")

    from slideshow.resolve_bridge import get_resolve, ResolveNotRunningError

    try:
        resolve = get_resolve()
    except ResolveNotRunningError as exc:
        print(exc)
        return NO_CONNECTION
    if not resolve.GetVersionString():
        return NO_CONNECTION
    fusion = resolve.Fusion()
    if fusion is None or fusion.UIManager is None:
        return NO_UI
    if mode == "scratch":
        return check_timeline(resolve.GetProjectManager(), args[0])
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
