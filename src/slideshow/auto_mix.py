"""Resolve Auto on a build-local project before sizing or layering overlaps."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from random import Random
from typing import Mapping, Optional, Sequence

from .layout import DEFAULT_FPS
from .project_model import MotionChoice, SlideshowProject, TransitionChoice


# Keep the draw order stable and don't count aliases such as cross_fade twice.
_QUIET = {"dissolve": 48, "fade": 32, "blur_dissolve": 12, "fade_through_gray": 6}
_FULL = {
    **_QUIET,
    "slide_left": 3, "slide_right": 3, "push_left": 2, "push_right": 2,
    "drop": 1, "flip": 1, "page_turn": 1, "page_turn_away": 1,
}
_MOTIONS = {"zoom_in": 4, "zoom_out": 4, "pan": 2}
_DIRECTIONS = ("left", "right", "up", "down")
_VIDEO_EXTS = {
    ".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".mts", ".m2ts",
    ".mxf", ".webm", ".wmv",
}


def _family(kind: str) -> str:
    if kind == "cross_fade":
        return "dissolve"
    if kind.startswith("page_") or kind in ("flip_chart", "drop", "throw", "flip"):
        return "flourish"
    if kind.startswith(("slide_", "push_")):
        return kind.split("_")[0]
    return kind


def _pick(
    rng: Random,
    weights: Mapping[str, int],
    choices: Sequence[TransitionChoice | MotionChoice],
    index: int,
) -> str:
    # Earlier Auto entries are already concrete. Look ahead, too, so we
    # don't pick the same effect as a fixed choice on the other side.
    adjacent = {
        _family(choices[i].kind)
        for i in (index - 1, index + 1) if 0 <= i < len(choices)
    }
    candidates = [kind for kind in weights if _family(kind) not in adjacent]
    if index >= 2:
        earlier = _family(choices[index - 2].kind)
        fresh = [kind for kind in candidates if _family(kind) != earlier]
        # Forcing the only remaining motion would produce a three-slide loop.
        if fresh and (len(fresh) > 1 or isinstance(choices[index], TransitionChoice)):
            candidates = fresh
    return rng.choices(candidates, weights=[weights[k] for k in candidates])[0]


def resolve_auto(
    project: SlideshowProject,
    *,
    fps: float = DEFAULT_FPS,
    media_types: Optional[Sequence[str]] = None,
) -> SlideshowProject:
    """Materialise Auto choices without changing the editable project.

    Resolve's media types take precedence over file extensions when known.
    Use unscaled motions here: ``motion_for`` applies intensity at render time.
    """
    if media_types is not None and len(media_types) != len(project.items):
        raise ValueError("media_types must have one entry per project item.")
    transitions = [project.transition_after(i) for i in range(len(project.items))]
    motions = [item.motion or project.default_motion for item in project.items]
    if not any(c.kind == "auto" for c in transitions + motions):
        return project

    videos = []
    for i, item in enumerate(project.items):
        media_type = media_types[i].lower() if media_types is not None else ""
        videos.append(
            "video" in media_type
            or (media_type != "still" and Path(item.path).suffix.lower() in _VIDEO_EXTS)
        )

    # Independent streams: changing motion settings must not reshuffle cuts.
    transition_rng = Random(f"{project.seed}:transitions")
    motion_rng = Random(f"{project.seed}:motions")
    items = []
    for i, item in enumerate(project.items):
        seconds = project.effective_duration(item)
        transition = transitions[i]
        if transition.kind == "auto":
            if transition.is_cut():
                kind = "none"
            else:
                # Bounces and turns need room on both slides and at least
                # half a second to read when the overlap is set explicitly.
                room = (
                    not videos[i] and not videos[i + 1]
                    and min(seconds, project.effective_duration(project.items[i + 1])) >= 2
                    and (transition.duration_frames is None or transition.duration_frames >= fps / 2)
                )
                kind = _pick(transition_rng, _FULL if room else _QUIET, transitions, i)
            transitions[i] = replace(transition, kind=kind)
            item = replace(item, outgoing_transition=transitions[i])

        motion = motions[i]
        if motion.kind == "auto":
            if videos[i] or seconds < 1:
                motions[i] = replace(motion, kind="none")
            else:
                kind = _pick(motion_rng, _MOTIONS, motions, i)
                direction = motion.direction
                if direction == "center":
                    directions = _DIRECTIONS if kind == "pan" else _DIRECTIONS + ("center",) * 4
                    if i >= 2 and motions[i - 2].kind == kind:
                        directions = tuple(d for d in directions if d != motions[i - 2].direction)
                    direction = motion_rng.choice(directions)
                motions[i] = replace(motion, kind=kind, direction=direction)
            item = replace(item, motion=motions[i])
        items.append(item)
    return replace(project, items=items)
