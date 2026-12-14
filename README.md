# SlideShowCreator

A DaVinci Resolve slideshow creator with a native UI Manager dialog launched
from Resolve's Scripts menu. Inspired by Windows Movie Maker, with rich
Fusion-driven transitions. Soundtrack analysis, beat sync, and titles are planned.

## Goals

1. **Ordered media → timeline + transitions.** Drop media into an ordered list; the plug-in builds a Resolve timeline with chosen transitions (push, slide, flip, dissolve, fade, drop, etc.), or an "Auto" mix.
2. **Soundtrack analysis & sync.** Analyze a music track for length, BPM, beats, and downbeats; optionally snap transition points to musical hits.
3. **Titles.** Insert titles at flagged media items via Resolve's Fusion title generators.
4. **Bulk duration adjustment.** Hit a target total length without editing each clip individually.

## Status

Working end-to-end: an ordered list of media becomes a Resolve timeline with
animated transitions between every slide.

- `slideshow.project_model` — the slideshow as data (24 transition kinds,
  motions, titles, audio settings, JSON persistence).
- `slideshow.layout` — pure placement maths: alternating V1/V2 tracks,
  record frames, clamped overlaps.
- `slideshow.transitions` — plans each transition, then merges the two
  plans that meet on a clip and builds its Fusion node graph.
- `slideshow.timeline_builder` — the Resolve plumbing that joins them.

## Windows: install or repair

1. **Extract the whole SlideShowCreator ZIP** to a folder. Start Resolve. Under
   **Preferences > System > General**, set **External scripting using** to
   **Local** if available. Your edition must support external scripting and UI Manager.
2. Double-click **Setup.js** in the extracted folder. If Windows opens a text editor,
   use **Open with > Microsoft Windows Based Script Host**. If you need Python,
   setup offers the [64-bit Python 3.14 installer](https://www.python.org/ftp/python/3.14.11/python-3.14.11-amd64.exe).
   Leave **Tcl/Tk** selected. **Add Python to PATH** is optional. Restart Resolve
   and reopen **Setup.js** after installing Python.
3. Choose **Install or repair**. Allow several minutes and internet access for
   hundreds of MB of photo and music tools. Uncheck the optional face detector
   to skip its download. Setup shows the current step and download progress.
4. Once connected, open a project and choose **Workspace > Scripts > SlideShowCreator**
   (possibly under **Utility**). Restart Resolve if the menu item is missing.

Installation does not edit projects. For an **optional timeline check**, keep setup
open, create and open a separate blank Resolve project named **SlideShowCreator Setup**,
then choose **Check test project...** and confirm. Leave it open and untouched
until setup finishes. Setup checks for an empty project with that exact name,
creates one uniquely named empty timeline and verifies its removal. It never
creates, switches, saves or deletes projects. If cleanup cannot be confirmed,
inspect the named test timeline before retrying.

For missing files, interrupted downloads or a broken menu item, run **Install or
repair** again. The setup log is `%LOCALAPPDATA%\SlideShowCreator\setup.log`.
Keep Python installed. You can move or remove the extracted folder after setup;
extract it again for repairs. Setup does not change your PATH or install packages
into your system Python.

## Use inside Resolve

Browse to an image folder, set seconds per slide, choose a transition, enter
a timeline name, then click **Create timeline**.

Images in the folder are sorted alphabetically; subfolders are not scanned.
Supported extensions: JPG/JPEG, PNG, TIF/TIFF, BMP, WebP, HEIC (actual import
support depends on Resolve). **Auto currently uses dissolve**, not an auto-mix.
The existing builder controls framing and overlap exactly as in the CLI.

Each build saves a `project.json` before modifying Resolve, under
`SlideShowCreator/projects/<build-id>` in the user's local application data
directory (`%LOCALAPPDATA%` on Windows, `~/Library/Application Support` on macOS,
`$XDG_DATA_HOME` or `~/.local/share` on Linux). The dialog shows the record path.
Future analysis belongs in the sidecar and stores its numeric results in this
JSON; timeline rebuilding must not rerun analysis.

Invalid input and build failures appear in the dialog. A failed build can leave
a partial timeline; inspect it before retrying. If the launcher cannot start,
look in **Workspace > Console** for setup instructions. If no dialog appears,
check `SlideShowCreator.log` beside the installed launcher for the traceback.
Some Resolve editions/versions restrict UI Manager or external scripting;
the command-line workflow remains available when UI Manager is unavailable.

## Developer installation

The menu script is a small, stdlib-only launcher. It starts a separate Python
environment (the **sidecar**), which displays a native Resolve UI Manager dialog
and talks to the running application through its scripting API. No packages are
installed into the Python interpreter Resolve discovered.

Windows setup probes registered standard x64 CPython 3.10-3.14 installations in
separate processes. It installs the audio and vision wheels pinned in
`scripts/requirements-windows.txt` and a copy of `src/slideshow` under
`%LOCALAPPDATA%\SlideShowCreator`. It alternates `runtime-a` and `runtime-b`
so the launcher keeps pointing at the previous copy until the new one passes
its checks. The optional [OpenCV Zoo YuNet model](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet)
is SHA-256 checked before publication to `models\face_detection_yunet_2023mar.onnx`
under the same folder. If Script Host is unavailable, `scripts\setup_windows.pyw`
can run directly with a supported Python and will probe that installation.

Alternatively, for an editable installation from this checkout on Windows:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe scripts\install_resolve_launcher.py
```

On macOS/Linux, create the venv with a known-good 64-bit Python and use
`.venv/bin/python` for the two subsequent commands.

The installer copies `SlideShowCreator.py` and an adjacent `SlideShowCreator.json`
into Resolve's **per-user Fusion/Scripts/Utility** directory. The JSON records
the absolute sidecar Python path; the launcher does not depend on Resolve's
working directory. `--scripts-dir <directory>` overrides the destination.
Keep this checkout and venv in place; rerun installation if you move them.

## Command-line development

Try it against a running Resolve with an open project:

```
py -3.14 scripts\build_demo_timeline.py <folder-of-images> --transition slide_left
py -3.14 scripts\build_demo_timeline.py --list-transitions
```

For a read-only check that Resolve, a project, and a timeline are accessible,
run `py -3.14 scripts\live_check.py integration`. Other `live_check.py`
subcommands investigate Fusion behavior and may edit compositions or add them
to clips; run those only on a disposable timeline.

Still to come: auto-mix, per-clip motion (Ken Burns), bulk duration fitting,
titles, and soundtrack analysis / beat sync.

## Target environment

- DaVinci Resolve 20+ (free or Studio) on Windows / macOS / Linux
- A known-good Python 3.10 or 3.14 (64-bit) for the sidecar.
  **Avoid Python 3.12** on Windows: it crashes loading `fusionscript.dll`.
  Use `py -3.14 ...` (or `py -3.10 ...`) to invoke the helper scripts.
- Resolve must also discover a system Python 3.6+ to run the thin menu launcher.
  The launcher does not import `fusionscript` in that interpreter.
- UI Manager and external scripting API access in your Resolve edition/version.

## License

TBD
