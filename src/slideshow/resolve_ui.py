"""Native Resolve UI, hosted by the external sidecar (never imported by the launcher)."""

import os
from pathlib import Path
import sys
import traceback
import uuid

from .auto_mix import resolve_auto
from .folder_project import SlideEdit, project_from_folder, slide_paths
from .layout import plan_layout
from .resolve_bridge import ResolveContext
from .timeline_builder import _timeline_fps, build_slideshow
from .transitions import registered_kinds, resolve_duration_frames


CAPTION_POSITIONS = ("top", "center", "bottom")


def project_directory():
    """User-writable build records, separate from source and the image folder."""
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return root / "SlideShowCreator" / "projects"


def validate_timing(project, fps):
    """Check the requested fit with still-image overlaps before importing any media."""
    try:
        plan_layout(
            resolve_auto(project, fps=fps), fps=fps, resolve_duration=resolve_duration_frames
        )
    except ValueError as exc:
        raise ValueError(
            f"{exc} Try changing the total length or clearing fixed photo times."
        ) from exc


def _photo_editor(ui):
    return ui.VGroup([
        ui.Label({"Text": "<b>Individual photos</b>", "Weight": 0}),
        ui.HGroup([
            ui.Label({"Text": "Photo", "Weight": 0}),
            ui.ComboBox({"ID": "Photo", "Events": {"CurrentIndexChanged": True}}),
        ]),
        ui.HGroup([
            ui.Label({"Text": "Fixed seconds", "Weight": 0}),
            ui.LineEdit({
                "ID": "PhotoSeconds", "PlaceholderText": "Use default", "ClearButtonEnabled": True,
            }),
        ]),
        ui.HGroup([
            ui.Label({"Text": "Caption", "Weight": 0}),
            ui.LineEdit({"ID": "Caption", "PlaceholderText": "Optional text on this photo"}),
            ui.Button({"ID": "ClearCaption", "Text": "Clear", "Weight": 0}),
        ]),
        ui.HGroup([
            ui.Label({"Text": "Position", "Weight": 0}),
            ui.ComboBox({"ID": "CaptionPosition"}),
            ui.Label({"Text": "Show for (s)", "Weight": 0}),
            ui.LineEdit({"ID": "CaptionSeconds", "PlaceholderText": "Whole photo"}),
        ]),
    ])


def _look_controls(ui):
    return ui.VGroup([
        ui.Label({"Text": "<b>Look</b>", "Weight": 0}),
        ui.HGroup([
            ui.Label({"Text": "Transition", "Weight": 0}),
            ui.ComboBox({"ID": "Transition"}),
        ]),
        ui.CheckBox({
            "ID": "Stacked",
            "Text": "Stack photos (tilt each print over earlier photos)",
            "Checked": False,
            "Weight": 0,
        }),
        ui.Label({
            "Text": "Auto mixes transitions, favoring dissolves and fades.",
            "WordWrap": True,
            "Weight": 0,
        }),
    ])


class SlideshowDialog:
    def __init__(self, context, ui, dispatcher):
        self.context = context
        self.dispatcher = dispatcher
        self._paths = []
        self._current_path = None
        self._edits = {}
        self.transition_kinds = ["auto", "none"] + list(registered_kinds())
        self.window = dispatcher.AddWindow(
            {
                "ID": "SlideShowCreator",
                "WindowTitle": "SlideShowCreator",
                "Geometry": [100, 90, 900, 410],
            },
            ui.VGroup([
                ui.HGroup([
                    ui.Label({"Text": "Image folder", "Weight": 0}),
                    ui.LineEdit({
                        "ID": "Folder",
                        "PlaceholderText": "Choose a folder or paste its path and press Enter",
                        "Events": {"TextEdited": True, "ReturnPressed": True},
                    }),
                    ui.Button({"ID": "Browse", "Text": "Browse...", "Weight": 0}),
                    ui.Button({"ID": "Refresh", "Text": "Refresh", "Weight": 0}),
                ]),
                ui.HGroup([
                    ui.Label({"Text": "Timeline name", "Weight": 0}),
                    ui.LineEdit({"ID": "Name", "Text": "Slideshow", "Weight": 2}),
                    ui.Label({"Text": "Default seconds per photo", "Weight": 0}),
                    ui.LineEdit({"ID": "Seconds", "Text": "4"}),
                    ui.Label({"Text": "Total length", "Weight": 0}),
                    ui.LineEdit({"ID": "TotalLength", "PlaceholderText": "Optional: 90 or 1:30"}),
                ]),
                ui.Label({
                    "Text": "Photos are alphabetical (no subfolders). "
                            "Total length adjusts only photos without fixed times.",
                    "WordWrap": True,
                    "Weight": 0,
                }),
                ui.HGroup([_photo_editor(ui), _look_controls(ui)]),
                ui.TextEdit({
                    "ID": "Status", "ReadOnly": True,
                    "PlainText": "Choose a folder to see its photos.",
                }),
                ui.HGroup([
                    ui.Button({"ID": "Build", "Text": "Create timeline"}),
                    ui.Button({"ID": "Close", "Text": "Close"}),
                ]),
            ]),
        )
        if self.window is None:
            raise RuntimeError("Resolve UI Manager could not create the SlideShowCreator dialog.")
        self.items = self.window.GetItems()
        self.items["Transition"].AddItems(
            ["Auto (mix)", "None (hard cuts)"] + list(registered_kinds())
        )
        self.items["Transition"].CurrentIndex = self.transition_kinds.index("dissolve")
        self.items["CaptionPosition"].AddItems([p.title() for p in CAPTION_POSITIONS])
        self._set_photos([])
        self.window.On.SlideShowCreator.Close = self.close
        self.window.On.Close.Clicked = self.close
        self.window.On.Browse.Clicked = self.browse
        self.window.On.Folder.TextEdited = self.folder_edited
        self.window.On.Folder.ReturnPressed = self.refresh
        self.window.On.Refresh.Clicked = self.refresh
        self.window.On.Photo.CurrentIndexChanged = self.select_photo
        self.window.On.ClearCaption.Clicked = self.clear_caption
        self.window.On.Build.Clicked = self.build

    def close(self, event):
        self.dispatcher.ExitLoop()

    def browse(self, event):
        try:
            folder = self.context.fusion.RequestDir(self.items["Folder"].Text or "")
        except Exception as exc:
            traceback.print_exc()
            self.items["Status"].PlainText = "Could not open folder picker: {0}".format(exc)
            return
        if folder:
            self.items["Folder"].Text = folder
            self.refresh(event)

    def folder_edited(self, event):
        if self._paths:
            self._set_photos([])
        self.items["Status"].PlainText = "Press Enter or click Refresh to see the photos."

    def refresh(self, event):
        try:
            paths = slide_paths(self.items["Folder"].Text)
        except (OSError, RuntimeError, ValueError) as exc:
            self._set_photos([])
            self.items["Status"].PlainText = str(exc)
            return
        self._set_photos(paths)
        self.items["Status"].PlainText = "Ready. Select a photo to change its time or caption."

    def _remember_photo(self):
        # The picker already points at the new row when CurrentIndexChanged fires.
        if self._current_path is not None:
            self._edits[self._current_path] = SlideEdit(
                seconds=self.items["PhotoSeconds"].Text,
                caption=self.items["Caption"].Text,
                position=CAPTION_POSITIONS[self.items["CaptionPosition"].CurrentIndex],
                caption_seconds=self.items["CaptionSeconds"].Text,
            )

    def _show_photo(self, path):
        self._current_path = path
        edit = self._edits.get(path, SlideEdit())
        self.items["PhotoSeconds"].Text = edit.seconds
        self.items["Caption"].Text = edit.caption
        self.items["CaptionPosition"].CurrentIndex = CAPTION_POSITIONS.index(edit.position)
        self.items["CaptionSeconds"].Text = edit.caption_seconds

    def _set_photos(self, paths):
        self._remember_photo()
        picker = self.items["Photo"]
        self._paths = []  # Ignore selection events during Clear/AddItems.
        picker.Clear()
        selected = None
        if paths:
            self._edits = {path: self._edits[path] for path in paths if path in self._edits}
            picker.AddItems([
                f"{i} of {len(paths)}: {Path(path).name}" for i, path in enumerate(paths, 1)
            ])
            index = paths.index(self._current_path) if self._current_path in paths else 0
            picker.CurrentIndex = index
            selected = paths[index]
        self._paths = paths
        self._show_photo(selected)
        for key in (
            "Photo", "PhotoSeconds", "Caption", "CaptionPosition", "CaptionSeconds", "ClearCaption"
        ):
            self.items[key].Enabled = bool(paths)

    def select_photo(self, event):
        index = self.items["Photo"].CurrentIndex
        if 0 <= index < len(self._paths) and self._paths[index] != self._current_path:
            self._remember_photo()
            self._show_photo(self._paths[index])

    def clear_caption(self, event):
        self.items["Caption"].Text = ""
        self.items["CaptionPosition"].CurrentIndex = CAPTION_POSITIONS.index("center")
        self.items["CaptionSeconds"].Text = ""

    def build(self, event):
        for key in ("Build", "Browse", "Refresh", "Close"):
            self.items[key].Enabled = False
        started_build = False
        saved_path = None
        try:
            self._remember_photo()
            project = project_from_folder(
                self.items["Folder"].Text,
                self.items["Seconds"].Text,
                self.transition_kinds[self.items["Transition"].CurrentIndex],
                self.items["Name"].Text,
                stacked=self.items["Stacked"].Checked,
                total_length=self.items["TotalLength"].Text,
                slide_edits=self._edits,
            )
            paths = [item.path for item in project.items]
            if paths != self._paths:
                self._set_photos(paths)
            # Resolve may have changed projects while this dialog was open.
            resolve_project = self.context.project
            if project.target_total_duration_seconds is not None:
                validate_timing(project, _timeline_fps(resolve_project))
            path = project_directory() / uuid.uuid4().hex / "project.json"
            path.parent.mkdir(parents=True)
            project.save_to_file(str(path))
            saved_path = path
            self.items["Status"].PlainText = "Building {0} slides...".format(len(project.items))
            started_build = True
            result = build_slideshow(project, context=ResolveContext(self.context.resolve))
            self.items["Status"].PlainText = (
                "Created timeline {0!r} in project {1!r} from {2} images.\n"
                "Build record: {3}".format(
                    result.timeline.GetName(), resolve_project.GetName(), len(project.items), path
                )
            )
        except Exception as exc:
            traceback.print_exc()
            message = "Could not create timeline: {0}".format(exc)
            if started_build:
                message += "\nResolve may contain a partial timeline; inspect it before retrying."
            if saved_path:
                message += "\nBuild record: {0}".format(saved_path)
            self.items["Status"].PlainText = message
        finally:
            for key in ("Build", "Browse", "Refresh", "Close"):
                self.items[key].Enabled = True

    def run(self):
        self.window.Show()
        try:
            self.dispatcher.RunLoop()
        finally:
            self.window.Hide()


def main():
    try:
        context = ResolveContext()
        fusion = context.fusion
        ui = fusion.UIManager
        if ui is None:
            raise RuntimeError(
                "UI Manager is unavailable. This Resolve edition/version may not support it; "
                "try Resolve Studio or use scripts\\build_demo_timeline.py."
            )
        import DaVinciResolveScript as bmd

        dispatcher = bmd.UIDispatcher(ui)
        SlideshowDialog(context, ui, dispatcher).run()
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
