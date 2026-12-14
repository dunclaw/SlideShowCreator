"""Toss a print diagonally onto the pile, overshoot, then settle.

The path is relative to the slide's own pose and motion. Reaching neutral
on the last visible frame leaves exactly that underlying transform in place.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from ..fusion_comps import TransformAnimation
from .base import ClipPlan, Transition, TransitionPlan, register, reverse_clip_plan


# Fraction of the visible sweep, Center, Angle. Start clear of the upper
# left corner even with the print rotated, then slide a little past rest.
_PATH = (
    (0.00, (-0.85, 1.35), -32.0),
    (0.40, (0.13, 0.73), -13.0),
    (0.70, (0.54, 0.475), 3.0),
    (0.87, (0.494, 0.504), -0.5),
)


@register("throw")
class Throw(Transition):
    MAX_DURATION_FRAMES = 72

    def plan(
        self,
        duration_frames: int,
        *,
        params: Optional[Dict[str, Any]] = None,
        fps: float = 24.0,
    ) -> TransitionPlan:
        if duration_frames <= 0:
            return TransitionPlan(kind=self.KIND, duration_frames=0)

        last = duration_frames - 1
        center = []
        angle = []
        for fraction, point, degrees in _PATH:
            frame = round(fraction * last)
            if frame >= last or (center and frame == center[-1][0]):
                continue
            center.append((frame, point))
            angle.append((frame, degrees))
        center.append((last, (0.5, 0.5)))
        angle.append((last, 0.0))
        return TransitionPlan(
            kind=self.KIND,
            duration_frames=duration_frames,
            incoming=ClipPlan(transform=TransformAnimation(center=center, angle=angle)),
        )

    def mirror(self, plan: TransitionPlan) -> TransitionPlan:
        # Reverse within the visible window, not one frame beyond the cut.
        if plan.is_cut:
            return plan
        return TransitionPlan(
            kind=plan.kind,
            duration_frames=plan.duration_frames,
            outgoing=reverse_clip_plan(plan.incoming, plan.duration_frames - 1),
        )


__all__ = ["Throw"]
