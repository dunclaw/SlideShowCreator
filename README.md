# SlideShowCreator

A DaVinci Resolve slideshow creator with a native UI Manager dialog launched
from Resolve's Scripts menu. Inspired by Windows Movie Maker, with rich
Fusion-driven transitions. Choose a soundtrack, fit the slideshow to its
length and optionally align transitions to the music.

## Goals

1. **Ordered media → timeline + transitions.** Drop media into an ordered list; the plug-in builds a Resolve timeline with chosen transitions (push, slide, flip, dissolve, fade, drop, etc.), or an "Auto" mix.
2. **Soundtrack analysis & sync.** Analyze a music track for length, BPM, beats, and downbeats; optionally snap transition points to musical hits.
3. **Titles.** Insert titles at flagged media items via Resolve's Fusion title generators.
4. **Bulk duration adjustment.** Hit a target total length without editing each clip individually.

## Status

Working end-to-end: an ordered list of media becomes a Resolve timeline with
animated transitions between every slide.

- `slideshow.project_model` — the slideshow as data (transitions, framing,
  motions, titles, audio settings, JSON persistence).
- `slideshow.auto_mix` — seeded transition and motion choices made before layout.
- `slideshow.layout` — pure placement maths: V1/V2 photo tracks, optional V3
  titles, clamped overlaps, target-duration fitting and beat snapping.
- `slideshow.audio_analysis` and `slideshow.soundtrack` — optional offline
  music analysis, cached hit times and A1 playback media.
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

Browse to an image folder, choose the default seconds per photo, a transition
and a timeline name, then click **Create timeline**. For a simple slideshow
you can leave all the other fields alone.

- **Photo** lists the images in order. Select one to edit it. Changes stay
  with that file as you switch photos; there's no Apply step. If you paste a
  folder path, press Enter. Click **Refresh** after adding or removing photos.
- **Fixed seconds** sets a time for just that photo. Erase the value to use
  the default again.
- **Caption** adds editable text at the top, center or bottom. **Show for (s)**
  counts from the start of the photo. Leave it blank for the whole photo;
  the next caption takes over if photos overlap. **Clear** removes the caption
  without changing the photo's time.
- **Total length** accepts seconds (`90`) or minutes and seconds (`1:30`).
  It includes transitions and adjusts only photos without a fixed time.
  If it can't fit, change the total or clear some fixed times before retrying.

Images in the folder are sorted alphabetically; subfolders are not scanned.
Supported extensions: JPG/JPEG, PNG, TIF/TIFF, BMP, WebP, HEIC (actual import
support depends on Resolve).

### Look

The defaults show the whole photo without motion, leave the bars transparent
and dissolve between slides. You can change the look for the whole show:

- **Framing:** **Fit** keeps the whole photo. **Fill** crops the edges to
  cover the frame. Choose a **Background** for uncovered areas: transparent,
  a solid color, a blurred copy of the photo or earlier photos. Use the color
  picker to choose the solid color or the base beneath earlier photos. Fill needs
  no background unless you tilt prints with **Stack photos** or **Throw a print**.
- **Motion:** **Auto** mixes pans and zooms on stills of at least one second.
  Choose **Pan**, **Zoom in** or **Zoom out** to set the direction yourself.
  **Center** zooms straight in or out. **Intensity** runs from gentle (50%)
  to strong (200%); 100% is the usual amount of movement.
- **Transition:** **Auto (mix)** favors dissolves and fades, avoids repeating
  adjacent effects and reserves flourishes like page turns for longer stills.
  It doesn't turn on slide motion. **Automatic** length follows the slide
  length. **Fixed** requests a positive whole number of frames; short slides
  can reduce the overlap. Choose **None (hard cuts)** for no overlap.
- **Variation:** change this number for a different Auto mix or different
  print tilts. Reuse it with the same photos, settings and frame rate to
  repeat the result. This is the project's `seed` (default `0`).

For 3D turns, **Page turn (lay down)** brings in the next photo and
**Page turn (lift away)** lifts the outgoing photo. Try a page turn with
a diagonal slide, a zoom toward the camera or a tilt. **Flip chart** swings
down from the top and **Page curl** bends the sheet. These movements settle
before the cut without changing the photo's framing or ongoing pan and zoom.

In project JSON, `default_motion.kind` and `default_transition.kind` can
each be `auto`. Auto leaves video motion alone and uses gentler transitions
on either side of video. Explicit transitions and motions override Auto.

Check **Stack photos** to give each print a small tilt, offset and scale.
Choose **Throw a print** for a diagonal toss that overshoots and settles. Without
the checkbox, only photos arriving by throw receive a pose. Auto never
selects throw. Poses use the same project `seed` independently of Auto.

The checkbox selects **Earlier photos** and saves `framing.stacked: true`
and `framing.backdrop: "accumulate"`. Choose **Earlier photos** without
checking the box to keep previous photos without tilting every print.
Accumulate keeps up to eight earlier photos over `framing.backdrop_color`
(black by default), excluding photos that moved or faded away. In JSON
you can choose another backdrop independently of the poses. Old projects
keep their original framing.

### Adding music

Use **Choose music...** for one local track (for example WAV, MP3 or FLAC).
The dialog shows its duration. **Clear** returns to a silent slideshow.
Music starts with the first photo on A1. Short tracks end naturally; longer
tracks are trimmed with a one-second fade. The original file is unchanged.

- **Fit slides to music** adjusts photos without fixed times to end with the
  song. Leave **Total length** blank when fitting. For a different length,
  turn off fitting and enter your own total. If the song is too short,
  shorten the transitions or clear some fixed times.
- **Align cuts to** moves cuts or transition centers to nearby **Beats**,
  **Downbeats** (estimated first beats of 4/4 bars) or **Onsets** (the start
  of sounds). **Max shift (s)** limits the change in seconds. With no safe
  match, a cut stays put. Alignment never moves a cut next to a fixed-time
  photo. You can combine alignment with fitting.
- **Off** skips beat detection, even when fitting. With alignment on,
  **Create timeline** analyzes the track and reports the tempo when found.
  The first analysis can take a while. **Cancel and close** stops the build
  during preparation; don't switch Resolve projects while building.

Keep the original music file in place. `SlideShowCreator/music` in your local
application data directory holds reusable analysis and any decoded or faded
WAVs that Resolve links to directly. Do not delete those WAVs while in use.

### Build records and troubleshooting

Each build saves a `project.json` before modifying Resolve, under
`SlideShowCreator/projects/<build-id>` in the user's local application data
directory (`%LOCALAPPDATA%` on Windows, `~/Library/Application Support` on macOS,
`$XDG_DATA_HOME` or `~/.local/share` on Linux). The dialog shows the record path.
Music analysis uses a separate per-track cache so that projects can share it;
timeline rebuilding does not rerun analysis.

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
py -3.14 scripts\build_demo_timeline.py <folder-of-images> --transition auto --seed 14
py -3.14 scripts\build_demo_timeline.py <folder-of-images> --stacked --transition throw --seed 14
py -3.14 scripts\build_demo_timeline.py --list-transitions
```

For a read-only check that Resolve, a project, and a timeline are accessible,
run `py -3.14 scripts\live_check.py integration`. Other `live_check.py`
subcommands investigate Fusion behavior and may edit compositions or add them
to clips; run those only on a disposable timeline.

### Per-slide titles

The dialog saves each caption as a `TitleSpec`. You can also attach one in
Python or set the equivalent `title` object on a media item in project JSON.

```python
from slideshow.project_model import SlideshowProject, TitleSpec
from slideshow.timeline_builder import build_slideshow

project = SlideshowProject.load_from_file("project.json")
project.name = "Arrival slideshow"
project.items[0].title = TitleSpec("Arrival", position="bottom", show_for_seconds=2)
result = build_slideshow(project)
```

Each nonblank title becomes one editable **Text+** clip on V3. It starts on
the slide's first frame, including any incoming transition. Omit
`show_for_seconds` for the full slide. A title ends no later than the slide's
last frame or just before the next title starts. Titles cut independently of
photo transitions and never extend the slideshow. Positions are `top`,
`center` (default), and `bottom`; use short captions that fit the frame.
Only the `Text+` style is supported. Standalone title cards are not part of
the project format. Title timing follows the final fitted and snapped slide
positions.

### Music and timing

For music without snapping, add `--soundtrack "D:\Music\theme.wav"` to the
demo command. A 16-bit PCM WAV needs no extra packages. For other formats
supported by libsndfile (including MP3 and FLAC), or for beat detection,
install the audio extra **in the sidecar**, not the launcher interpreter.
Analyze once without Resolve, then build with an open project:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[audio]"
.\.venv\Scripts\python.exe -m slideshow.audio_analysis "D:\Music\theme.mp3"
.\.venv\Scripts\python.exe scripts\build_demo_timeline.py "D:\Photos" --soundtrack "D:\Music\theme.mp3" --snap-to beat --tolerance 0.25 --target-seconds 90
```

- `--snap-to beat`, `downbeat` or `onset` chooses the cached hits. Downbeats
  estimate the strongest recurring accent in **4/4**, not arbitrary meter.
  `--tolerance` is the maximum shift in seconds. Without a safe hit a cut or
  dissolve stays put. An empty stream (e.g. silence) leaves timing unchanged.
- `--target-seconds` is optional, also works without music and includes
  overlaps. Fitting scales unlocked slides before snapping; the clamped
  overlaps, source limits, locks and at least one fully visible frame per
  slide are preserved. Impossible targets fail rather than drift. Use the
  analyzer's reported duration to fit to the song.
- Music starts on **A1** at the first frame. Shorter songs end naturally.
  Longer songs fade to silence over the last second (or the whole show if
  shorter), ending with the picture. The source file is never edited.

The analyzer reuses `<soundtrack>.beatcache.json` when the source content
matches. Use `--cache "D:\Writable\theme.json"` on both commands for an
alternate location. Re-run the analyzer if the cache is missing or stale.
The demo can prepare playback audio without analysis; for direct builder
calls with compressed audio, first run the analyzer with `--decode-only`
if not using beat sync. Keep any `soundtrack.ssc-*.wav` files alongside the
cache: these decoded or faded copies are **linked Resolve media**, not
temporary files. Rebuilds require only the original source, the prepared
media and (for snapping) the JSON cache, not the audio extra.

Still to come: per-clip motion controls (Ken Burns).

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
