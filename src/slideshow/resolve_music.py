"""Native music controls. Only the file and layout work runs outside the UI thread."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
import math
from pathlib import Path
import traceback
import wave

from .audio_analysis import analyze_track, prepare_pcm
from .project_model import AudioSettings, SlideshowProject
from .resolve_bridge import ResolveContext
from .soundtrack import Soundtrack
from .timeline_builder import DEFAULT_TIMELINE_FPS, PreparedSoundtrack, _timeline_fps, plan_timeline


_SYNC = (None, "beat", "downbeat", "onset")


def music_group(ui):
    return ui.VGroup([
        ui.HGroup([
            ui.Label({"Text": "Music", "Weight": 0}),
            ui.LineEdit({"ID": "MusicFile", "ReadOnly": True, "PlaceholderText": "No music"}),
            ui.Button({"ID": "MusicBrowse", "Text": "Choose music...", "Weight": 0}),
            ui.Button({"ID": "MusicClear", "Text": "Clear", "Weight": 0}),
            ui.Button({"ID": "MusicPoll", "Hidden": True}),
        ]),
        ui.HGroup([
            ui.CheckBox({"ID": "MusicFit", "Text": "Fit slides to music", "Checked": False}),
            ui.Label({"Text": "Align cuts to", "Weight": 0}),
            ui.ComboBox({"ID": "MusicSync", "Events": {"CurrentIndexChanged": True}}),
            ui.Label({"Text": "Max shift (s)", "Weight": 0}),
            ui.LineEdit({"ID": "MusicTolerance", "Text": "0.25", "MaximumSize": [80, 32]}),
        ]),
        ui.Label({"ID": "MusicInfo", "Text": "", "Weight": 0, "WordWrap": True}),
    ])


def prepare_music(
    audio: AudioSettings,
    cache_directory: Path,
    *,
    project: SlideshowProject | None = None,
    fps: float = DEFAULT_TIMELINE_FPS,
    fit: bool = False,
) -> tuple[str, PreparedSoundtrack | None]:
    """Preview duration on selection; prepare the exact A1 media only for a build."""
    track = Soundtrack(audio, cache_directory=cache_directory)
    prepare_pcm(track)
    with wave.open(str(track.pcm), "rb") as pcm:
        if pcm.getsampwidth() != 2 or not pcm.getnframes():
            raise ValueError("Choose a music file with playable audio.")
        seconds = pcm.getnframes() / pcm.getframerate()
    info = f"Music: {seconds:.2f} s"
    if project is None:
        return info + ". Longer tracks fade out with the slideshow.", None

    audio.soundtrack_path = str(track.source)
    audio.analysis_cache_path = str(track.cache)
    project.audio = audio
    if fit:
        project.target_total_duration_seconds = seconds
    # Snapping trades frames between neighbours without changing the end.
    # Reject impossible fits before paying for detection.
    _, layout = plan_timeline(project, fps)
    hits = []
    if audio.beat_sync_enabled:
        analysis = analyze_track(track)
        hits = analysis.hits(audio.snap_to)
        if analysis.bpm:
            info += f", {analysis.bpm:.1f} BPM"
        if hits:
            info += f", {len(hits)} {audio.snap_to}" + ("s" if len(hits) != 1 else "")
        else:
            info += f". No {audio.snap_to}s detected; cuts stay in place."
    path = track.playback_path(layout.total_seconds)
    return info, PreparedSoundtrack(replace(audio), hits, path, layout.total_seconds)


class MusicControls:
    def __init__(self, window, items, context, cache_directory):
        self.items = items
        self.context = context
        self.cache_directory = cache_directory
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.closed = False
        items["MusicSync"].AddItems([
            "Off", "Beats", "Downbeats (estimated 4/4)", "Onsets (new sounds)",
        ])
        window.On.MusicBrowse.Clicked = self.browse
        window.On.MusicClear.Clicked = self.clear
        window.On.MusicSync.CurrentIndexChanged = self._refresh
        window.On.MusicPoll.Clicked = self._poll
        self.clear()

    def _refresh(self, event=None):
        selected = bool(self.items["MusicFile"].Text) and not self.pending
        for key in ("MusicClear", "MusicFit", "MusicSync"):
            self.items[key].Enabled = selected
        self.items["MusicTolerance"].Enabled = selected and self.items["MusicSync"].CurrentIndex > 0

    def clear(self, event=None):
        if self.closed or self.pending:
            return
        self.items["MusicFile"].Text = ""
        self.items["MusicFit"].Checked = False
        self.items["MusicSync"].CurrentIndex = 0
        self.items["MusicTolerance"].Text = "0.25"
        self.items["MusicInfo"].Text = ""
        self._refresh()

    def browse(self, event):
        if self.closed or self.pending:
            return
        try:
            path = self.context.fusion.RequestFile()
            if path:
                self.items["MusicFile"].Text = path
                self._start(AudioSettings(path), "Reading music...")
        except Exception as exc:
            traceback.print_exc()
            self.items["Status"].PlainText = f"Could not choose music: {exc}"

    def prepare(self, project, create):
        """Snapshot the controls and Resolve identity before starting a build."""
        fit = self.items["MusicFit"].Checked
        if fit and project.target_total_duration_seconds is not None:
            raise ValueError("Clear the total length or turn off Fit slides to music.")
        sync = _SYNC[self.items["MusicSync"].CurrentIndex]
        audio = AudioSettings(self.items["MusicFile"].Text)
        if sync:
            if len(project.items) < 2:
                raise ValueError("Aligning cuts needs at least two photos. Set Align cuts to Off.")
            try:
                shift = float(self.items["MusicTolerance"].Text)
            except ValueError:
                shift = math.nan
            if not math.isfinite(shift) or shift < 0:
                raise ValueError("Max shift must be a finite number of seconds, zero or more.")
            audio = replace(audio, beat_sync_enabled=True, snap_to=sync, tolerance_seconds=shift)

        current = self.context.project
        project_id = current.GetUniqueId()
        if not project_id:
            raise RuntimeError("Could not identify the open Resolve project. Reopen it and retry.")
        guarded = ResolveContext(self.context.resolve, expected_project_id=project_id)
        self._start(
            audio, "Analyzing music..." if sync else "Preparing music...",
            done=lambda prepared: create(project, guarded, prepared_soundtrack=prepared),
            project=project, fps=_timeline_fps(current), fit=fit,
        )

    def _start(self, audio, message, done=None, **options):
        if done:
            self.items["Status"].PlainText = message
        else:
            self.items["MusicInfo"].Text = message
        self.items["Close"].Text = "Cancel and close"
        self.done = done
        self.disabled = []
        try:
            for key, item in self.items.items():
                if key in ("SlideShowCreator", "MusicPoll", "Close", "Status", "MusicInfo"):
                    continue
                if (done or key == "Build" or key.startswith("Music")) and item.Enabled:
                    self.disabled.append(item)
                    item.Enabled = False
            self.pending = self.executor.submit(prepare_music, audio, self.cache_directory, **options)
            self.items["MusicPoll"].QueueEvent("Clicked", {})
        except Exception:
            self._reset()
            raise

    def _reset(self):
        self.pending = self.done = None
        for item in self.disabled:
            item.Enabled = True
        self.items["Close"].Text = "Close"
        self._refresh()

    def _poll(self, event):
        if self.closed or not self.pending:
            return
        try:
            # Yield to queued close events even if the job finishes during
            # this short wait. Only the UI thread can queue another click.
            if not self.pending.done():
                wait([self.pending], timeout=0.04)
                self.items["MusicPoll"].QueueEvent("Clicked", {})
                return
            info, prepared = self.pending.result()
            self.items["MusicInfo"].Text = info
            if self.done:
                self.done(prepared)
        except Exception as exc:
            traceback.print_exc()
            self.items["MusicInfo"].Text = "Music not ready. Check the file and timing or clear it."
            self.items["Status"].PlainText = f"Could not prepare music: {exc}"
        self._reset()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.pending = self.done = None
        self.executor.shutdown(wait=False, cancel_futures=True)
