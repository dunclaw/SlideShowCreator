"""Render per-slide overlays as editable Resolve Fusion titles."""

from __future__ import annotations

import math
from typing import Any, List, Sequence

from .fusion_comps import get_active_comp, locked, mark_modified
from .layout import TITLE_TRACK, PlacedTitle
from .project_model import MediaItem


# Fusion positions are normalized, with the origin at the bottom left.
_CENTER_Y = {"top": 0.85, "center": 0.5, "bottom": 0.15}
_TEXT_SIZE = 0.06


def validate_titles(items: Sequence[MediaItem]) -> bool:
    """Reject unsupported templates before importing media; report any overlays."""
    found = False
    for index, item in enumerate(items):
        spec = item.title
        if spec is None or not spec.text.strip():
            continue
        if spec.style != "Text+":
            raise ValueError(
                "Unsupported title style {0!r} on item {1}; only 'Text+' is supported.".format(
                    spec.style, index
                )
            )
        found = True
    return found


def _set_text(item: Any, title: PlacedTitle) -> None:
    comp = get_active_comp(item)
    with locked(comp):
        tools = comp.GetToolList(False, "TextPlus") or {}
        if len(tools) != 1:
            raise RuntimeError(
                "Expected one TextPlus tool in the title for item {0}.".format(title.index)
            )
        tool = next(iter(tools.values()))
        y = _CENTER_Y[title.spec.position]
        tool.SetInput("StyledText", title.spec.text)
        tool.SetInput("Center", [0.5, y])
        tool.SetInput("Size", _TEXT_SIZE)

        # SetInput returns None even on success. Read back the actual inputs.
        center = tool.GetInput("Center") or {}
        if (
            tool.GetInput("StyledText") != title.spec.text
            or not math.isclose(center.get(1, 0), 0.5, abs_tol=1e-6)
            or not math.isclose(center.get(2, 0), y, abs_tol=1e-6)
            or not math.isclose(tool.GetInput("Size") or 0, _TEXT_SIZE, abs_tol=1e-6)
        ):
            raise RuntimeError(
                "Resolve did not apply the Text+ inputs for item {0}.".format(title.index)
            )
    mark_modified(comp)


def insert_titles(timeline: Any, titles: Sequence[PlacedTitle], origin: int) -> List[Any]:
    """Insert on the new timeline's V1, then push it up before placing photos.

    InsertFusionTitleIntoTimeline has no track argument. Locking lower tracks
    prevents insertion rather than retargeting it. Unlike AppendToTimeline,
    timeline video marks are relative to the timeline start, with inclusive out.
    """
    items = []
    for title in titles:
        start = title.record_frame
        end = start + title.length_frames - 1
        if not timeline.SetMarkInOut(start, end, "video"):
            raise RuntimeError("Could not mark the title range for item {0}.".format(title.index))
        try:
            item = timeline.InsertFusionTitleIntoTimeline(title.spec.style)
        finally:
            cleared = timeline.ClearMarkInOut("video")
        if not cleared:
            raise RuntimeError("Could not clear the timeline's title marks.")
        if item is None:
            raise RuntimeError(
                "InsertFusionTitleIntoTimeline failed for item {0} (Text+).".format(title.index)
            )
        if item.GetStart() != origin + start or item.GetDuration() != title.length_frames:
            raise RuntimeError(
                "Resolve misplaced the title for item {0}; expected frames {1}..{2}.".format(
                    title.index, origin + start, origin + end
                )
            )
        _set_text(item, title)
        items.append(item)

    for _ in range(TITLE_TRACK - 1):
        if not timeline.AddTrack("video", {"index": 1}):
            raise RuntimeError("Could not insert a photo track below the titles.")
    for item in items:
        if item.GetTrackTypeAndIndex() != ["video", TITLE_TRACK]:
            raise RuntimeError("Resolve did not move the titles to V{0}.".format(TITLE_TRACK))
    return items
