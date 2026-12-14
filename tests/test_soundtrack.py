"""Small PCM fixtures; neither Resolve nor the audio extra is required."""

import json
import struct
import wave

import pytest

from slideshow import audio_analysis
from slideshow.project_model import AudioSettings
from slideshow.soundtrack import Soundtrack


@pytest.fixture
def song(tmp_path):
    path = tmp_path / "song.wav"
    with wave.open(str(path), "wb") as output:
        output.setparams((2, 2, 8000, 0, "NONE", ""))
        output.writeframes(struct.pack("<hh", 12000, -6000) * 20000)
    return AudioSettings(str(path), analysis_cache_path=str(tmp_path / "cache" / "beats.json"))


def test_fade_is_sample_accurate_stereo_and_reusable(song):
    track = Soundtrack(song)
    original = track.source.read_bytes()
    path = track.playback_path(2)
    assert path.parent == track.cache.parent
    with wave.open(str(path), "rb") as audio:
        assert audio.getnframes() == 16000
        audio.setpos(7999)
        assert struct.unpack("<hh", audio.readframes(1)) == (12000, -6000)
        audio.setpos(12000)
        assert struct.unpack("<hh", audio.readframes(1)) == pytest.approx((6000, -3000), abs=1)
        audio.setpos(15999)
        assert struct.unpack("<hh", audio.readframes(1)) == (0, 0)
    assert track.playback_path(2) == path
    assert track.playback_path(0.5) != path
    assert track.playback_path(2.5) == track.source
    assert track.source.read_bytes() == original


def test_custom_cache_is_validated_and_refreshed_only_by_sidecar(song, monkeypatch):
    track = Soundtrack(song)
    with pytest.raises(ValueError, match="disable beat sync"):
        audio_analysis.load_analysis(track)
    analysis = audio_analysis.AudioAnalysis(2.5, 120, [0.5, 1], [1], [0.4])
    calls = []

    def analyze(source):
        calls.append(source.sha256)
        return analysis

    monkeypatch.setattr(audio_analysis, "_analyze", analyze)
    assert audio_analysis.analyze_soundtrack(song) == analysis
    assert audio_analysis.analyze_soundtrack(song) == analysis
    assert calls == [track.sha256]
    data = json.loads(track.cache.read_text())
    data["analysis"]["beats"] = [0.5, -1]
    track.cache.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="hit times"):
        audio_analysis.load_analysis(track)
    track.source.write_bytes(track.source.read_bytes()[:-2] + b"\0\0")
    changed = Soundtrack(song)
    with pytest.raises(ValueError, match="changed"):
        audio_analysis.load_analysis(changed)
    with pytest.warns(UserWarning, match="Refreshing beat cache"):
        assert audio_analysis.analyze_soundtrack(song) == analysis
    assert calls == [track.sha256, changed.sha256]


def test_float_wav_decode_preserves_signal_when_audio_extra_is_available(tmp_path):
    sf = pytest.importorskip("soundfile")
    path = tmp_path / "float.wav"
    sf.write(path, [0.25, -0.5], 48000, subtype="FLOAT")
    track = Soundtrack(AudioSettings(str(path)))
    audio_analysis.prepare_pcm(track)
    with wave.open(str(track.pcm), "rb") as audio:
        assert struct.unpack("<hh", audio.readframes(2)) == (8192, -16384)
