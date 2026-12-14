"""Offline checks for the seeded project planner."""

from dataclasses import replace

import pytest

from slideshow.auto_mix import resolve_auto
from slideshow.project_model import MotionChoice, SlideshowProject, TransitionChoice


QUIET_KINDS = {"dissolve", "fade", "blur_dissolve", "fade_through_gray"}


def _project(count, seed=14):
    return SlideshowProject.from_paths(
        [f"{i}.jpg" for i in range(count)],
        default_transition=TransitionChoice(kind="auto"),
        default_motion=MotionChoice(kind="auto"),
        seed=seed,
    )


def test_seeded_mix_replays_from_json_without_materialising_the_source():
    project = _project(6)
    saved = project.to_json()
    mix = resolve_auto(project)
    assert project.to_json() == saved
    assert resolve_auto(SlideshowProject.from_json(saved)) == mix

    other = resolve_auto(replace(project, seed=42))
    assert mix.items[0].outgoing_transition != other.items[0].outgoing_transition
    assert mix.items[1].motion != other.items[1].motion
    no_motion = resolve_auto(replace(project, default_motion=MotionChoice(kind="none")))
    assert [item.outgoing_transition for item in mix.items] == [
        item.outgoing_transition for item in no_motion.items
    ]


def test_quiet_effects_dominate_without_repeats():
    mix = resolve_auto(_project(49))
    kinds = [mix.transition_after(i).kind for i in range(48)]
    assert kinds.count("dissolve") + kinds.count("fade") > len(kinds) / 2
    assert 0 < sum(k in {"page_turn", "page_turn_away", "flip", "drop"} for k in kinds) < 10
    for i, kind in enumerate(kinds):
        assert kind not in kinds[max(0, i - 2):i]
    motions = [mix.motion_for(i) for i in range(49)]
    assert {m.kind for m in motions} == {"pan", "zoom_in", "zoom_out"}
    assert all(a.kind != b.kind for a, b in zip(motions, motions[1:]))
    assert all(a != b for a, b in zip(motions, motions[2:]))
    assert all(m.direction != "center" for m in motions if m.kind == "pan")


def test_auto_avoids_fixed_neighbors_and_preserves_overrides():
    project = _project(5)
    project.motion_intensity = 0.5
    first, middle, video, cut, last = project.items
    first.outgoing_transition = TransitionChoice("cross_fade")
    first.motion = MotionChoice("zoom_in")
    middle.outgoing_transition = TransitionChoice("auto", 18, {"easing": "linear"})
    middle.motion = MotionChoice("auto", "left", 0.2, 4, 2, {"custom": True})
    video.path = "video.mov"
    video.outgoing_transition = TransitionChoice("fade", 33)
    video.motion = MotionChoice("zoom_out")
    cut.outgoing_transition = TransitionChoice("auto", 0)
    last.outgoing_transition = TransitionChoice("auto")

    mix = resolve_auto(project)
    assert mix.transition_after(0) == first.outgoing_transition
    assert mix.transition_after(2) == video.outgoing_transition
    assert mix.items[2].motion == video.motion
    chosen = mix.transition_after(1)
    assert chosen.kind not in {"auto", "dissolve", "fade"}
    assert chosen == replace(middle.outgoing_transition, kind=chosen.kind)
    assert mix.motion_for(1) == replace(
        middle.motion, kind="pan", zoom_amount=0.1, rotation_degrees=2
    )
    assert mix.transition_after(3).kind == "none"
    assert mix.transition_after(4).is_cut()


def test_auto_avoids_a_second_flourish_beside_a_fixed_page_variant():
    project = _project(4, seed=14)  # Otherwise the second transition is a page peel.
    project.items[2].outgoing_transition = TransitionChoice("page_curl")
    mix = resolve_auto(project)
    assert mix.transition_after(1).kind not in {"page_turn", "page_turn_away", "drop", "flip"}
    assert mix.transition_after(2).kind == "page_curl"


@pytest.mark.parametrize("path, seconds", [("clip.MOV", None), ("short.jpg", 0.75)])
def test_video_and_brief_stills_stay_static_and_quiet_on_both_sides(path, seconds):
    project = _project(3, seed=42)  # Would otherwise draw a push and a slide.
    project.items[1].path = path
    project.items[1].duration_seconds = seconds
    mix = resolve_auto(project)
    assert mix.motion_for(1).is_static()
    assert not mix.motion_for(0).is_static()
    assert not mix.motion_for(2).is_static()
    for i in (0, 1):
        assert mix.transition_after(i).kind in QUIET_KINDS


def test_brief_explicit_overlap_limits_the_mix_even_on_long_stills():
    project = _project(2, seed=42)
    project.default_transition.duration_frames = 12
    assert resolve_auto(project, fps=24).transition_after(0).kind == "push_left"
    choice = resolve_auto(project, fps=60).transition_after(0)
    assert choice.kind in QUIET_KINDS
    assert choice.duration_frames == 12
