"""Native, project-wide photo and transition controls for the folder dialog."""

from dataclasses import replace

from .project_model import (
    DEFAULT_BACKDROP_COLOR,
    DEFAULT_TRANSITION_DURATION_FRAMES,
    FramingSettings,
    MotionChoice,
)


_FRAMING = {"fit": "Fit (whole photo)", "fill": "Fill (crop to frame)"}
_BACKGROUNDS = {
    "none": "None (transparent)",
    "solid": "Solid color",
    "blur": "Blurred photo",
    "accumulate": "Earlier photos",
}
_MOTIONS = {
    "none": "None", "auto": "Auto", "pan": "Pan", "zoom_in": "Zoom in", "zoom_out": "Zoom out",
}
_DIRECTIONS = {
    "center": "Center", "left": "Left", "right": "Right", "up": "Up", "down": "Down",
    "up_left": "Up left", "up_right": "Up right",
    "down_left": "Down left", "down_right": "Down right",
}
_LENGTHS = {"auto": "Automatic", "fixed": "Fixed"}
_TRANSITIONS = {
    "auto": "Auto (mix)",
    "none": "None (hard cuts)",
    "dissolve": "Dissolve",
    "cross_fade": "Cross-fade",
    "smooth_cut": "Smooth cut (short dissolve)",
    "additive_dissolve": "Bright dissolve",
    "non_additive_dissolve": "Lighten dissolve",
    "blur_dissolve": "Blur dissolve",
    "fade": "Fade through black",
    "fade_through_gray": "Fade through gray",
    "fade_through_white": "Fade through white",
    "dip_to_color": "Dip to color (black)",
    "dip_to_image_color": "Dip to next photo's color",
    "blur_through_black": "Blur through black",
    "pixelate": "Pixelate",
    "slide_left": "Slide left",
    "slide_right": "Slide right",
    "slide_top": "Slide up",
    "slide_bottom": "Slide down",
    "push_left": "Push left",
    "push_right": "Push right",
    "push_top": "Push up",
    "push_bottom": "Push down",
    "zoom_in": "Zoom in",
    "zoom_out": "Zoom out",
    "flip": "Flip",
    "drop": "Drop and bounce",
    "throw": "Throw a print",
    "page_turn": "Page turn (lay down)",
    "page_turn_away": "Page turn (lift away)",
    "page_turn_slide": "Page turn with slide",
    "page_turn_zoom": "Page turn with zoom",
    "page_turn_roll": "Page turn with tilt",
    "flip_chart": "Flip chart",
    "page_curl": "Page curl",
}


def _select(combo, choices, label):
    index = combo.CurrentIndex
    if not isinstance(index, int) or not 0 <= index < len(choices):
        raise ValueError(f"Choose a {label}.")
    return list(choices)[index]


def _whole_number(control, label):
    value = control.Value
    if type(value) is not int or not control.Minimum <= value <= control.Maximum:
        raise ValueError(
            f"{label} must be a whole number from {control.Minimum} to {control.Maximum}."
        )
    return value


def _directions(motion):
    if motion == "pan":
        return {key: label for key, label in _DIRECTIONS.items() if key != "center"}
    if motion in ("auto", "none"):
        return {"center": _MOTIONS[motion]}
    return _DIRECTIONS


class LookControls:
    def __init__(self, ui):
        def combo(key):
            return ui.ComboBox({"ID": key, "Events": {"CurrentIndexChanged": True}})

        self.transition_kinds = list(_TRANSITIONS)
        self._previous_background = None
        self.group = ui.VGroup([
            ui.Label({"Text": "<b>Look</b>", "Weight": 0}),
            ui.HGroup([
                ui.Label({"Text": "Framing", "Weight": 0}),
                combo("Framing"),
                ui.CheckBox({
                    "ID": "Stacked", "Text": "Stack photos", "Checked": False, "Weight": 0,
                    "ToolTip": "Tilt each print and keep earlier photos underneath.",
                }),
            ]),
            ui.HGroup([
                ui.Label({"Text": "Background", "Weight": 0}),
                combo("Backdrop"),
                ui.ColorPicker({
                    "ID": "BackdropColor", "Text": "Color", "DoAlpha": False,
                    "Color": dict(zip("RGB", DEFAULT_BACKDROP_COLOR), A=1.0),
                    "ToolTip": "Choose the solid color or the color beneath earlier photos.",
                }),
            ]),
            ui.HGroup([
                ui.Label({"Text": "Motion", "Weight": 0}),
                combo("Motion"),
                ui.Label({"Text": "Direction", "Weight": 0}),
                ui.ComboBox({"ID": "Direction"}),
            ]),
            ui.HGroup([
                ui.Label({"Text": "Intensity", "Weight": 0}),
                ui.Label({"Text": "Gentle", "Weight": 0}),
                ui.Slider({
                    "ID": "Intensity", "Orientation": "Horizontal",
                    "Minimum": 50, "Maximum": 200, "Value": 100,
                    "Events": {"ValueChanged": True},
                }),
                ui.Label({"Text": "Strong", "Weight": 0}),
                ui.Label({"ID": "IntensityValue", "Text": "100%", "Weight": 0}),
            ]),
            ui.HGroup([
                ui.Label({"Text": "Transition", "Weight": 0}),
                combo("Transition"),
            ]),
            ui.HGroup([
                ui.Label({"Text": "Length", "Weight": 0}),
                combo("TransitionLength"),
                ui.LineEdit({
                    "ID": "TransitionFrames", "Text": str(DEFAULT_TRANSITION_DURATION_FRAMES),
                }),
                ui.Label({"Text": "frames", "Weight": 0}),
            ]),
            ui.HGroup([
                ui.Label({"Text": "Variation", "Weight": 0}),
                ui.SpinBox({"ID": "Seed", "Minimum": 0, "Maximum": 999999, "Value": 0}),
                ui.Label({"Text": "Change to vary Auto or print tilts.", "Weight": 0}),
            ]),
        ])

    def setup(self, window, items):
        self.items = items
        for key, choices in (
            ("Framing", _FRAMING), ("Backdrop", _BACKGROUNDS), ("Motion", _MOTIONS),
            ("Transition", _TRANSITIONS), ("TransitionLength", _LENGTHS),
        ):
            items[key].AddItems(list(choices.values()))
            items[key].CurrentIndex = 0
        items["Transition"].CurrentIndex = self.transition_kinds.index("dissolve")
        window.On.Framing.CurrentIndexChanged = self._refresh
        window.On.Backdrop.CurrentIndexChanged = self._refresh
        window.On.Stacked.Clicked = self._refresh
        window.On.Transition.CurrentIndexChanged = self._refresh
        window.On.TransitionLength.CurrentIndexChanged = self._refresh
        window.On.Motion.CurrentIndexChanged = self._motion_changed
        window.On.Intensity.ValueChanged = self._intensity_changed
        self._motion_changed(None)

    @property
    def transition_kind(self):
        return _select(self.items["Transition"], self.transition_kinds, "transition")

    def _motion_changed(self, event):
        motion = _select(self.items["Motion"], _MOTIONS, "motion")
        direction = self.items["Direction"]
        direction.Clear()
        direction.AddItems(list(_directions(motion).values()))
        direction.CurrentIndex = 0
        direction.Enabled = motion not in ("none", "auto")
        self.items["Intensity"].Enabled = motion != "none"
        self.items["IntensityValue"].Enabled = motion != "none"
        self._refresh(event)

    def _intensity_changed(self, event):
        self.items["IntensityValue"].Text = f'{self.items["Intensity"].Value}%'

    def _forced_background(self):
        if self.items["Stacked"].Checked:
            return "accumulate"
        # Even in Fill, a thrown print settles at a tilt and exposes its corners.
        framing = _select(self.items["Framing"], _FRAMING, "framing option")
        if framing == "fill" and self.transition_kind != "throw":
            return "none"
        return None

    def _fixed_length(self):
        return self.transition_kind != "none" and _select(
            self.items["TransitionLength"], _LENGTHS, "transition length"
        ) == "fixed"

    def _uses_seed(self):
        return (
            self.transition_kind in ("auto", "throw") or self.items["Stacked"].Checked
            or _select(self.items["Motion"], _MOTIONS, "motion") == "auto"
        )

    def _refresh(self, event):
        items = self.items
        background = items["Backdrop"]
        forced = self._forced_background()
        background.Enabled = forced is None
        if forced is not None:
            if self._previous_background is None:
                self._previous_background = background.CurrentIndex
            index = list(_BACKGROUNDS).index(forced)
            if background.CurrentIndex != index:
                background.CurrentIndex = index
        elif self._previous_background is not None:
            index = self._previous_background
            self._previous_background = None
            background.CurrentIndex = index
        backdrop = _select(background, _BACKGROUNDS, "background")
        items["BackdropColor"].Enabled = backdrop in ("solid", "accumulate")
        items["Seed"].Enabled = self._uses_seed()
        items["TransitionLength"].Enabled = self.transition_kind != "none"
        items["TransitionFrames"].Enabled = self._fixed_length()

    def apply(self, project):
        """Read active settings only, before timing validation or saving a build record."""
        items = self.items
        frames = None
        if self._fixed_length():
            text = items["TransitionFrames"].Text.strip()
            if not text.isdecimal() or int(text) < 1:
                raise ValueError("Enter a positive whole number of frames for the transition.")
            frames = int(text)

        backdrop = self._forced_background() or _select(
            items["Backdrop"], _BACKGROUNDS, "background"
        )
        color = DEFAULT_BACKDROP_COLOR
        if backdrop in ("solid", "accumulate"):
            rgb = items["BackdropColor"].Color
            try:
                color = tuple(float(rgb[key]) for key in "RGB")
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Choose a background color.") from exc
        framing = FramingSettings(
            mode=_select(items["Framing"], _FRAMING, "framing option"),
            backdrop=backdrop, backdrop_color=color, stacked=items["Stacked"].Checked,
        )
        motion = _select(items["Motion"], _MOTIONS, "motion")
        direction = "center"
        if motion not in ("none", "auto"):
            direction = _select(items["Direction"], _directions(motion), "direction")
        intensity = 100 if motion == "none" else _whole_number(items["Intensity"], "Intensity")
        seed = _whole_number(items["Seed"], "Variation") if self._uses_seed() else 0

        project.framing = framing
        project.default_motion = MotionChoice(kind=motion, direction=direction)
        project.motion_intensity = intensity / 100
        project.seed = seed
        project.default_transition = replace(
            project.default_transition, kind=self.transition_kind, duration_frames=frames
        )
