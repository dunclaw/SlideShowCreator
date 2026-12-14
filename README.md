# SlideShowCreator

A DaVinci Resolve slideshow creator with a native UI Manager dialog launched
from Resolve's Scripts menu. Inspired by Windows Movie Maker, with rich
Fusion-driven transitions. The builder and CLI also support soundtracks, beat
sync and total-duration fitting. Music controls in the dialog are still planned.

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
- `slideshow.auto_mix` — seeded transition and motion choices made before layout.
- `slideshow.layout` — pure placement maths: V1/V2 photo tracks, optional V3
  titles, clamped overlaps, target-duration fitting and beat snapping.
- `slideshow.audio_analysis` and `slideshow.soundtrack` — optional offline
  music analysis, cached hit times and A1 playback media.
- `slideshow.transitions` — plans each transition, then merges the two
  plans that meet on a clip and builds its Fusion node graph.
- `slideshow.timeline_builder` — the Resolve plumbing that joins them.

## Use inside Resolve

The menu script is a small, stdlib-only launcher. It starts a separate Python
environment (the **sidecar**), which displays a native Resolve UI Manager dialog
and talks to the running application through its scripting API. No packages are
installed into the Python interpreter Resolve discovered.

Developer setup on Windows, from this checkout (a non-technical first-run setup
wizard is tracked separately in [#14](https://github.com/dunclaw/SlideShowCreator/issues/14)):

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

1. Start Resolve and open a project. Enable **Preferences > System > General >
   External scripting using = Local** if your edition exposes that setting.
2. Choose **Workspace > Scripts > SlideShowCreator** (under Utility if your
   version shows it as a submenu). Restart Resolve if the new item is not listed.
3. Browse to an image folder, set seconds per slide, choose a transition, enter
   a timeline name, then click **Create timeline**.

Images in the folder are sorted alphabetically; subfolders are not scanned.
Supported extensions: JPG/JPEG, PNG, TIF/TIFF, BMP, WebP, HEIC (actual import
support depends on Resolve). **Auto** favors dissolves and fades, avoids
repeating adjacent effects, and reserves flourishes like page turns for
longer stills. The transition selector doesn't turn on slide motion.

The project JSON stores an integer `seed` (default `0`, including older
projects). Rebuilding the same project with the same media and frame rate
repeats the mix; change the seed for a different mix. Set `default_motion.kind`
to `auto` for pans and zooms on stills of at least one second. Auto leaves
video motion alone and uses gentler transitions on either side of video.
Explicit transitions and motions override Auto.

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

## Command-line development

Try it against a running Resolve with an open project:

```
py -3.14 scripts\build_demo_timeline.py <folder-of-images> --transition slide_left
py -3.14 scripts\build_demo_timeline.py <folder-of-images> --transition auto --seed 14
py -3.14 scripts\build_demo_timeline.py --list-transitions
```

For a read-only check that Resolve, a project, and a timeline are accessible,
run `py -3.14 scripts\live_check.py integration`. Other `live_check.py`
subcommands investigate Fusion behavior and may edit compositions or add them
to clips; run those only on a disposable timeline.

### Per-slide titles

Attach a `TitleSpec` in Python or set the equivalent `title` object on a media
item in project JSON. The folder dialog does not edit titles.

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

Still to come: per-clip motion controls (Ken Burns) and the music picker.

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
