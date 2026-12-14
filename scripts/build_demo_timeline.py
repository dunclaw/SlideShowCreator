"""Integration demo: build a slideshow timeline from a folder of images.

Usage (Resolve must be running and have an open project):
    py -3.14 scripts\\build_demo_timeline.py <folder> [options]

Options of note:
    --transition KIND   transition between slides (default: dissolve, auto for a mix).
                        Use ``--list-transitions`` to see them all.
    --seed N            repeatable Auto mix and print poses (default: 0).
    --stacked           tilt and offset every print; pairs with --transition throw.
    --frames N          transition length in frames. Omit it and the length
                        is derived from the slide length, which is normal.
    --sweep             build one timeline that uses a *different* transition
                        at every slide boundary, and print where each one
                        lands. The fastest way to eyeball the whole library.
    --flat              build the old single-track, hard-cut timeline
                        instead — handy for A/B debugging.

Picks up all common image files in the folder, sorted alphabetically.
"""

from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "src")
sys.path.insert(0, SRC)

from slideshow.project_model import (  # noqa: E402
    BACKDROP_KINDS,
    FRAMING_MODES,
    SNAP_TARGETS,
    AudioSettings,
    FramingSettings,
    SlideshowProject,
    TransitionChoice,
)
from slideshow.audio_analysis import prepare_pcm  # noqa: E402
from slideshow.resolve_bridge import ResolveNotRunningError  # noqa: E402
from slideshow.soundtrack import Soundtrack  # noqa: E402
from slideshow.timeline_builder import build_slideshow  # noqa: E402
from slideshow.transitions import registered_kinds  # noqa: E402
from slideshow.folder_project import gather_images as _gather  # noqa: E402


def _timecode(frame: int, fps: float) -> str:
    """Frame count to ``MM:SS+ff``, measured from the start of the timeline."""
    seconds, remainder = divmod(int(frame), int(round(fps)))
    minutes, seconds = divmod(seconds, 60)
    return "{0:02d}:{1:02d}+{2:02d}".format(minutes, seconds, remainder)


def _report_sweep(result, kinds, fps: float) -> None:
    """Print where each transition in a sweep lands, so it can be found."""
    layout = result.layout
    if layout is None:
        return
    print("  transition map (timeline frame / timecode from start):")
    for index, kind in enumerate(kinds):
        head = layout.segments_for_index(index + 1)[0]
        print(
            "    {0:>6} {1}  {2:<20} slides {3} -> {4}".format(
                head.record_frame,
                _timecode(head.record_frame, fps),
                kind,
                index,
                index + 1,
            )
        )


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", nargs="?", help="Folder of images to add to the slideshow")
    p.add_argument("--seconds", type=float, default=4.0, help="Per-slide seconds")
    p.add_argument("--target-seconds", type=float, help="Fit unlocked slides to this total length")
    p.add_argument("--soundtrack", help="Music file to place on A1")
    p.add_argument("--snap-to", choices=sorted(SNAP_TARGETS), help="Snap to cached music hits")
    p.add_argument("--tolerance", type=float, default=0.25, help="Maximum timing shift in seconds")
    p.add_argument("--cache", help="Override the default <soundtrack>.beatcache.json")
    p.add_argument(
        "--fit",
        choices=FRAMING_MODES,
        default="fit",
        help=(
            "How each photo is sized into the frame: 'fit' shows all of it and "
            "leaves bars, 'fill' covers the frame and crops the overhang"
        ),
    )
    p.add_argument(
        "--backdrop",
        choices=BACKDROP_KINDS,
        help="What shows behind the photo (default: accumulate with --stacked, otherwise none)",
    )
    p.add_argument(
        "--stacked",
        action="store_true",
        help="Give each photo a seeded tilt, offset and scale",
    )
    p.add_argument(
        "--backdrop-color",
        default="0,0,0",
        help="Comma-separated R,G,B in 0..1 for the solid or accumulate backdrop",
    )
    p.add_argument("--name", default="SlideShowCreator Demo", help="Timeline name")
    p.add_argument(
        "--transition", default="dissolve", help="Transition kind between slides"
    )
    p.add_argument("--seed", type=int, default=0, help="Seed for the Auto mix and print poses")
    p.add_argument(
        "--frames",
        type=int,
        default=None,
        help=(
            "Transition length in frames. Omit to derive it from the slide "
            "length, which is the normal path."
        ),
    )
    p.add_argument(
        "--flat",
        action="store_true",
        help="Build the legacy single-track timeline with hard cuts",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Use only the first N images (0 = all)",
    )
    p.add_argument(
        "--sweep",
        action="store_true",
        help="Use a different transition at every slide boundary, covering "
             "every registered kind, and print where each one lands",
    )
    p.add_argument(
        "--kinds",
        default="",
        help="Comma-separated transition kinds to sweep, in order, instead of "
             "every registered kind. Implies --sweep",
    )
    p.add_argument(
        "--list-transitions",
        action="store_true",
        help="Print every available transition kind and exit",
    )
    args = p.parse_args(argv)

    transition_kinds = ["auto"] + registered_kinds()
    if args.list_transitions:
        for kind in transition_kinds:
            print(kind)
        return 0

    if not args.folder:
        p.error("folder is required unless --list-transitions is given")
    if (args.snap_to or args.cache) and not args.soundtrack:
        p.error("--snap-to and --cache require --soundtrack")
    if not os.path.isdir(args.folder):
        print("Not a directory: {0}".format(args.folder), file=sys.stderr)
        return 2

    if args.kinds:
        args.sweep = True

    sweep_kinds = list(registered_kinds()) if args.sweep else []
    if args.kinds:
        sweep_kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
        unknown = [k for k in sweep_kinds if k not in registered_kinds()]
        if unknown:
            print(
                "Unknown transition kind(s): {0}".format(", ".join(unknown)),
                file=sys.stderr,
            )
            return 2
    if args.sweep and args.flat:
        p.error("--sweep needs the overlapping layout, so it can't be used with --flat")
    if args.stacked and args.flat:
        p.error("--stacked needs Fusion comps, so it can't be used with --flat")

    paths = _gather(args.folder)
    if args.sweep:
        # One more slide than transitions, and no wrapping: reusing an image
        # either side of a boundary would make the transition hard to read.
        needed = len(sweep_kinds) + 1
        if len(paths) < needed:
            print(
                "--sweep needs at least {0} images, found {1} in {2}".format(
                    needed, len(paths), args.folder
                ),
                file=sys.stderr,
            )
            return 2
        paths = paths[:needed]
    elif args.limit > 0:
        paths = paths[: args.limit]
    if not paths:
        print("No images found in {0}".format(args.folder), file=sys.stderr)
        return 2

    if not args.sweep and args.transition not in transition_kinds:
        print(
            "Unknown transition {0!r}. Known kinds: {1}".format(
                args.transition, ", ".join(transition_kinds)
            ),
            file=sys.stderr,
        )
        return 2

    name = args.name
    if args.sweep and name == p.get_default("name"):
        name = "SSC Transition Sweep"

    project = SlideshowProject.from_paths(
        paths, name=name, default_item_duration_seconds=args.seconds, seed=args.seed
    )
    project.default_transition = TransitionChoice(
        kind=args.transition, duration_frames=args.frames
    )
    project.framing = FramingSettings(
        mode=args.fit,
        stacked=args.stacked,
        backdrop=args.backdrop or ("accumulate" if args.stacked else "none"),
        backdrop_color=tuple(float(c) for c in args.backdrop_color.split(",")),
    )
    if args.sweep:
        for item, kind in zip(project.items, sweep_kinds):
            item.outgoing_transition = TransitionChoice(
                kind=kind, duration_frames=args.frames
            )

    try:
        project.target_total_duration_seconds = args.target_seconds
        if args.soundtrack:
            project.audio = AudioSettings(
                os.path.abspath(args.soundtrack),
                beat_sync_enabled=bool(args.snap_to),
                snap_to=args.snap_to or "beat",
                tolerance_seconds=args.tolerance,
                analysis_cache_path=args.cache,
            )
            prepare_pcm(Soundtrack(project.audio))
        result = build_slideshow(project, overlap=not args.flat)
    except ResolveNotRunningError as exc:
        print("FAIL: {0}".format(exc), file=sys.stderr)
        return 3
    except Exception as exc:
        print("FAIL: {0}".format(exc), file=sys.stderr)
        return 4

    print(
        "Built timeline {0!r} with {1} slides ({2:.1f}s nominal).".format(
            result.timeline.GetName(), len(paths), args.seconds
        )
    )
    if result.layout is not None:
        print(
            "  layout: {0} frames on {1} video track(s), {2} transition(s) "
            "of {3!r}, {4} Fusion comp(s) written.".format(
                result.layout.total_frames,
                result.layout.track_count,
                len(result.transition_plans),
                "sweep" if args.sweep else args.transition,
                result.comps_applied,
            )
        )
        if args.sweep:
            _report_sweep(result, sweep_kinds, result.layout.fps)
    return 0


if __name__ == "__main__":
    sys.exit(main())
