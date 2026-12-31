"""#3034: the local bpm was always a step of one grid (140 came out as 143.6)."""

import numpy as np
import pytest

pytest.importorskip("librosa")
sf = pytest.importorskip("soundfile")

from core.sample import analyze as A  # noqa: E402

SR = 22050


def _clicks(path, bpm, seconds=60):
    """the reporter's own click track: a kick on the beat, a hat between"""
    y = np.zeros(int(SR * seconds), dtype=np.float32)
    t = np.arange(int(0.03 * SR)) / SR
    kick = (np.sin(2 * np.pi * 60 * t) * np.exp(-t * 60)).astype(np.float32)
    hat = (np.random.default_rng(0).standard_normal(t.size) * np.exp(-t * 300) * 0.3).astype(np.float32)
    n = 0
    while n * 60 / bpm < seconds - 0.6:
        i, j = int(n * 60 / bpm * SR), int((n + 0.5) * 60 / bpm * SR)
        y[i:i + kick.size] += kick
        y[j:j + hat.size] += hat
        n += 1
    sf.write(str(path), y, SR)
    return str(path)


@pytest.mark.parametrize("bpm", [100.0, 128.0, 140.0, 174.0])
def test_the_real_tempo_not_the_next_step(tmp_path, bpm):
    result = A.analyze_track(_clicks(tmp_path / "c.wav", bpm))
    assert abs(result["bpm"] - bpm) <= 0.5
    assert result["bpm_sure"] is True


def test_unsure_when_the_two_disagree_and_the_beat_is_faint(monkeypatch):
    import core.analysis.features as features
    monkeypatch.setattr(features, "tempo", lambda y, sr: (91.0, 0.2))
    assert A._tempo_of(None, SR, 143.6) == (143.6, False)
    monkeypatch.setattr(features, "tempo", lambda y, sr: (91.0, 0.7))
    assert A._tempo_of(None, SR, 143.6) == (91.0, True)
    monkeypatch.setattr(features, "tempo", lambda y, sr: (140.1, 0.2))
    assert A._tempo_of(None, SR, 143.6) == (140.1, True)
    monkeypatch.setattr(features, "tempo", lambda y, sr: (None, 0.0))
    assert A._tempo_of(None, SR, 143.6) == (143.6, False)


def test_without_the_precise_one_the_beat_tracker_still_answers(monkeypatch):
    import core.analysis.features as features

    def broken(y, sr):
        raise ImportError("no librosa")
    monkeypatch.setattr(features, "tempo", broken)
    assert A._tempo_of(None, SR, 129.2) == (129.2, False)
