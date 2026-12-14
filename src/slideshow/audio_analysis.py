"""Sidecar-only audio preparation and analysis; cache reads need only Python."""

from __future__ import annotations

import argparse
import json
import math
import warnings
import wave
from dataclasses import asdict, dataclass
from typing import List

from .project_model import AudioSettings
from .soundtrack import Soundtrack, atomic_output


@dataclass(frozen=True)
class AudioAnalysis:
    """Times in seconds relative to the first audio sample."""

    duration_seconds: float
    bpm: float
    beats: List[float]
    downbeats: List[float]
    onsets: List[float]

    def __post_init__(self) -> None:
        if not _number(self.duration_seconds) or not self.duration_seconds or not _number(self.bpm):
            raise ValueError("invalid duration or BPM")
        for hits in (self.beats, self.downbeats, self.onsets):
            if (
                not isinstance(hits, list)
                or any(not _number(t) or t > self.duration_seconds for t in hits)
                or hits != sorted(hits)
            ):
                raise ValueError("invalid or unordered hit times")

    def hits(self, snap_to: str) -> List[float]:
        return {"beat": self.beats, "downbeat": self.downbeats, "onset": self.onsets}[snap_to]


def _number(value) -> bool:
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def _read_cache(track: Soundtrack) -> dict:
    try:
        data = json.loads(track.cache.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"Cannot read beat cache {track.cache}: {exc}. Move any damaged file aside, "
            "then run python -m slideshow.audio_analysis or disable beat sync."
        ) from exc
    # Never overwrite an unrelated file supplied as a cache override.
    if not isinstance(data, dict) or not {"schema_version", "sha256", "analysis"} <= data.keys():
        raise ValueError(f"Not a beat cache: {track.cache}. Choose a different cache path.")
    return data


def _validate_cache(track: Soundtrack, data: dict) -> AudioAnalysis:
    try:
        if data["schema_version"] != 1:
            raise ValueError("unsupported beat cache format")
        if data["sha256"] != track.sha256:
            raise ValueError("soundtrack has changed")
        return AudioAnalysis(**data["analysis"])
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(
            f"Cannot use beat cache {track.cache}: {exc}. "
            "Run python -m slideshow.audio_analysis on the soundtrack or disable beat sync."
        ) from exc


def load_analysis(track: Soundtrack) -> AudioAnalysis:
    """Read only; a build must never implicitly install or run the analyzer."""
    return _validate_cache(track, _read_cache(track))


def prepare_pcm(track: Soundtrack) -> None:
    """Decode once outside the builder, without running beat detection."""
    if track.pcm.is_file():
        return
    try:
        import soundfile as sf
    except ImportError as exc:
        raise RuntimeError("Install the [audio] extra in the sidecar to decode music.") from exc
    with sf.SoundFile(str(track.source)) as source, atomic_output(track.pcm) as pending:
        with sf.SoundFile(
            str(pending), "w", source.samplerate, source.channels, format="WAV", subtype="PCM_16"
        ) as output:
            # Integer reads truncate normalized floating-point WAVs to silence.
            for block in source.blocks(blocksize=65536, dtype="float32"):
                output.write(block)


def _analyze(track: Soundtrack) -> AudioAnalysis:
    try:
        import librosa
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("Install the [audio] extra in the sidecar to analyze music.") from exc

    with wave.open(str(track.pcm), "rb") as audio:
        duration = audio.getnframes() / audio.getframerate()
    if not duration:
        raise ValueError("Soundtrack has no audio samples.")
    samples, rate = librosa.load(str(track.pcm), mono=True)
    strengths = librosa.onset.onset_strength(y=samples, sr=rate)
    tempo, beats = librosa.beat.beat_track(onset_envelope=strengths, sr=rate)
    onsets = librosa.onset.onset_detect(onset_envelope=strengths, sr=rate)

    # Librosa detects beats, not bars. Estimate a 4/4 downbeat phase from
    # the strongest recurring accent rather than assuming beat zero is one.
    downbeats = []
    if len(beats) >= 4:
        phase = max(range(4), key=lambda i: strengths[beats[i::4]].mean())
        downbeats = beats[phase::4]

    def seconds(frames):
        return [float(t) for t in librosa.frames_to_time(frames, sr=rate) if t <= duration]

    return AudioAnalysis(
        duration, float(np.asarray(tempo).item()), seconds(beats), seconds(downbeats), seconds(onsets)
    )


def analyze_soundtrack(settings: AudioSettings) -> AudioAnalysis:
    """Prepare playback media and reuse or refresh the versioned beat sidecar."""
    return analyze_track(Soundtrack(settings))


def analyze_track(track: Soundtrack) -> AudioAnalysis:
    """Use an already identified track without hashing the entire source again."""
    prepare_pcm(track)
    if track.cache.is_file():
        cached = _read_cache(track)
        try:
            return _validate_cache(track, cached)
        except ValueError as exc:
            warnings.warn(f"Refreshing beat cache. {exc}")
    analysis = _analyze(track)
    data = {"schema_version": 1, "sha256": track.sha256, "analysis": asdict(analysis)}
    with atomic_output(track.cache) as pending:
        pending.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
    return analysis


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("soundtrack")
    parser.add_argument("--cache", help="Override the default <soundtrack>.beatcache.json")
    parser.add_argument("--decode-only", action="store_true", help="Prepare PCM without analysis")
    args = parser.parse_args(argv)
    settings = AudioSettings(args.soundtrack, analysis_cache_path=args.cache)
    try:
        if args.decode_only:
            track = Soundtrack(settings)
            prepare_pcm(track)
            print(f"Playback source: {track.pcm}")
        else:
            analysis = analyze_soundtrack(settings)
            print(f"{analysis.duration_seconds:.2f}s, {analysis.bpm:.1f} BPM, "
                  f"{len(analysis.beats)} beats, {len(analysis.downbeats)} estimated downbeats, "
                  f"{len(analysis.onsets)} onsets")
    except (ValueError, RuntimeError, OSError, wave.Error) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
