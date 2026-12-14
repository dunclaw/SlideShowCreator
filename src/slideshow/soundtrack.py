"""Dependency-free playback media for Resolve. Never edit the original track."""

from __future__ import annotations

import hashlib
import tempfile
import wave
from array import array
from contextlib import contextmanager
from pathlib import Path

from .project_model import AudioSettings


@contextmanager
def atomic_output(path: Path):
    """Do not expose a partial cache or WAV to another build."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        pending = Path(temp.name)
    try:
        yield pending
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


class Soundtrack:
    """Identify sidecars by content, so earlier timelines keep their own media."""

    def __init__(self, settings: AudioSettings, *, cache_directory: Path | None = None):
        self.source = Path(settings.soundtrack_path).expanduser().resolve()
        if not self.source.is_file():
            raise ValueError("Soundtrack not found: {0}".format(self.source))
        digest = hashlib.sha256()
        with self.source.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        self.sha256 = digest.hexdigest()
        self._stem = "soundtrack.ssc-" + self.sha256[:24]
        if settings.analysis_cache_path:
            self.cache = Path(settings.analysis_cache_path).expanduser().resolve()
        elif cache_directory is not None:
            self.cache = cache_directory / (self._stem + ".beatcache.json")
        else:
            self.cache = Path(str(self.source) + ".beatcache.json")
        if self.cache == self.source:
            raise ValueError("Choose a beat cache path different from the soundtrack.")
        self.pcm = self.cache.parent / (self._stem + ".wav")
        try:
            with wave.open(str(self.source), "rb") as audio:
                if audio.getsampwidth() == 2:
                    self.pcm = self.source
        except (wave.Error, EOFError):
            # Encoded tracks use the sidecar's decoded PCM copy.
            pass

    def playback_path(self, seconds: float) -> Path:
        """Keep shorter music intact; bake a one-second fade into longer music.

        Resolve 20's scripting API has no audio fade control. The generated WAV
        is persistent media, not a temporary file: Resolve links to it by path.
        """
        if not self.pcm.is_file():
            raise ValueError(
                "Prepare this soundtrack with python -m slideshow.audio_analysis "
                "in the audio sidecar first: {0}".format(self.source)
            )
        with wave.open(str(self.pcm), "rb") as audio:
            if audio.getsampwidth() != 2 or not audio.getnframes():
                raise ValueError("Expected nonempty 16-bit PCM audio: {0}".format(self.pcm))
            frames = round(seconds * audio.getframerate())
            if frames <= 0:
                raise ValueError("Cannot place music on an empty timeline.")
            if audio.getnframes() <= frames:
                return self.pcm
            path = self.cache.parent / f"{self._stem}-{frames}.wav"
            if path.exists():
                with wave.open(str(path), "rb") as rendered:
                    if (
                        rendered.getnframes() != frames
                        or rendered.getframerate() != audio.getframerate()
                        or rendered.getnchannels() != audio.getnchannels()
                        or rendered.getsampwidth() != 2
                    ):
                        raise ValueError(f"Invalid faded audio. Move {path} aside and rebuild.")
            else:
                with atomic_output(path) as pending, wave.open(str(pending), "wb") as output:
                    _write_faded(audio, output, frames)
            return path


def _write_faded(audio: wave.Wave_read, output: wave.Wave_write, frames: int) -> None:
    channels = audio.getnchannels()
    output.setparams(audio.getparams())
    output.setnframes(frames)
    fade = min(frames, audio.getframerate())
    remaining = frames - fade
    while remaining:
        count = min(remaining, 65536)
        block = audio.readframes(count)
        if len(block) != 2 * channels * count:
            raise ValueError("Soundtrack ended before its reported duration.")
        output.writeframesraw(block)
        remaining -= count
    samples = array("h", audio.readframes(fade))
    if len(samples) != fade * channels:
        raise ValueError("Incomplete soundtrack fade; check the source file.")
    for i, sample in enumerate(samples):
        samples[i] = round(sample * (fade - 1 - i // channels) / max(1, fade - 1))
    output.writeframes(samples.tobytes())
