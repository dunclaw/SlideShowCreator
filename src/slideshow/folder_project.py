"""Create slideshow data from a folder without contacting Resolve."""

from dataclasses import dataclass
import math
from pathlib import Path
import re

from .project_model import FramingSettings, SlideshowProject, TitleSpec, TransitionChoice
from .transitions import registered_kinds


IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".heic"})


def gather_images(folder):
    """Return immediate image files in alphabetical order, as absolute paths."""
    directory = Path(folder).expanduser().resolve()
    if not directory.is_dir():
        raise ValueError("Not an image directory: {0}".format(directory))
    return [
        str(path)
        for path in sorted(directory.iterdir(), key=lambda path: path.name)
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS
    ]


def slide_paths(folder):
    """Use the same nonempty, ordered set for the photo picker and the build."""
    if not str(folder).strip():
        raise ValueError("Choose a folder of images.")
    paths = gather_images(folder)
    if not paths:
        raise ValueError("No supported images found in {0}.".format(folder))
    return paths


def _seconds(value, label):
    try:
        seconds = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label} must be a positive number of seconds.") from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{label} must be a finite, positive number of seconds.")
    return seconds


def _total_seconds(text):
    text = text.strip()
    if not text:
        return None
    if ":" in text:
        match = re.fullmatch(r"(\d+):([0-5]\d(?:\.\d+)?)", text)
        if not match:
            raise ValueError("Enter total length in seconds or minutes:seconds (e.g. 1:30).")
        return _seconds(float(match[1]) * 60 + float(match[2]), "Total length")
    return _seconds(text, "Total length")


@dataclass
class SlideEdit:
    """Keep unfinished entries editable across photo changes; validate at build time."""

    seconds: str = ""
    caption: str = ""
    position: str = "center"
    caption_seconds: str = ""

    def apply_to(self, item):
        name = Path(item.path).name
        if self.seconds.strip():
            item.duration_seconds = _seconds(self.seconds, f"{name}: fixed duration")
            item.locked_duration = True
        if self.caption.strip():
            item.title = TitleSpec(
                self.caption.strip(),
                position=self.position,
                show_for_seconds=(
                    _seconds(self.caption_seconds, f"{name}: caption duration")
                    if self.caption_seconds.strip() else None
                ),
            )


def project_from_folder(
    folder, seconds, transition, name, *, stacked=False, total_length="", slide_edits=None
):
    """Validate dialog input before importing any media or creating a timeline."""
    name = name.strip()
    if not name:
        raise ValueError("Enter a timeline name.")
    seconds = _seconds(seconds, "Slide duration")
    if transition not in ("auto", "none") and transition not in registered_kinds():
        raise ValueError("Unknown transition: {0}".format(transition))
    project = SlideshowProject.from_paths(
        slide_paths(folder),
        name=name,
        default_item_duration_seconds=seconds,
        default_transition=TransitionChoice(kind=transition),
    )
    project.target_total_duration_seconds = _total_seconds(total_length)
    if slide_edits:
        for item in project.items:
            if item.path in slide_edits:
                slide_edits[item.path].apply_to(item)
    if stacked:
        project.framing = FramingSettings(stacked=True, backdrop="accumulate")
    return project
