"""endless: the places a song can jump between. judged on made-up songs whose
beats and sections are known: every jump lands on the same beat of the same
thing, lined up to well under what an ear can tell, and the joined sound is
no rougher at the seam than the song itself."""

from __future__ import annotations

import numpy as np
import pytest

from core.analysis import endless as E

SR = E.SR
CHORDS = {"A": [(220, 277, 330), (196, 247, 294), (175, 220, 262), (196, 247, 294)],
          "B": [(262, 330, 392), (294, 370, 440), (330, 415, 494), (294, 370, 440)],
          "C": [(147, 175, 220), (165, 196, 247), (139, 165, 208), (165, 208, 247)]}


def tone(freqs, seconds, level, bright):
    t = np.arange(int(seconds * SR)) / SR
    out = sum(np.sin(2 * np.pi * f * h * t) / h ** bright for f in freqs for h in (1, 2, 3, 4))
    return level * out / (len(freqs) * 2) * np.exp(-1.6 * t / seconds)


def song(sections, bpm=120.0, seed=3, noise=0.004, human=0.0, bar=4, drums=True, loud=None):
    """(samples, beat times, the section each beat is in). four bars a section,
    a chord a bar, and a melody that is never quite the same twice"""
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    beats = len(sections) * 4 * bar
    times = np.arange(beats) * beat + 0.5 + rng.normal(0, human, beats)
    y = rng.normal(0, noise, int((times[-1] + 2) * SR))
    where = []
    for n in range(beats):
        sec = sections[n // (4 * bar)]
        chord = CHORDS[sec][(n // bar) % 4]
        a = int(times[n] * SR)
        gain = 1.0 if loud is None else loud[n // (4 * bar)]
        parts = [tone(chord, beat, 0.35, {"A": 1.4, "B": 0.8, "C": 2.2}[sec])]
        parts.append(tone([chord[n % 3] * 2], beat / 2, 0.08 * rng.uniform(0.6, 1.4), 1.0))
        if drums:
            k = np.arange(int(0.12 * SR)) / SR
            parts.append(0.6 * np.sin(2 * np.pi * 55 * k) * np.exp(-28 * k) if n % bar == 0 else
                         0.3 * rng.normal(0, 1, k.size) * np.exp(-60 * k))
        for p in parts:
            end = min(y.size, a + p.size)
            y[a:end] += gain * p[:end - a]
        where.append(sec)
    return (y / np.max(np.abs(y)) * 0.8).astype(np.float32), times, where


def on_beat(times, t):
    """(the beat this moment belongs to, how far before it it is)"""
    n = int(np.searchsorted(times, t - 0.02))
    return n, times[min(n, len(times) - 1)] - t


def joined(y, at, to, fade, seconds=0.5):
    """the sound a jump makes, as the player fades it"""
    a, b, f = int(at * SR), int(to * SR), int(fade * SR)
    before = y[a - int(seconds * SR):a + f].copy()
    after = y[b:b + int(seconds * SR)].copy()
    ramp = np.linspace(0, np.pi / 2, f)
    before[-f:] *= np.cos(ramp)
    after[:f] *= np.sin(ramp)
    out = np.zeros(before.size + after.size - f)
    out[:before.size] += before
    out[before.size - f:] += after
    return out, before.size - f


def rough(y):
    """how much the spectrum changes from one moment to the next"""
    n, hop = 512, 128
    frames = np.lib.stride_tricks.sliding_window_view(y, n)[::hop] * np.hanning(n)
    mag = np.sqrt(np.abs(np.fft.rfft(frames, axis=1)))
    return np.sqrt(np.sum(np.diff(mag, axis=0) ** 2, axis=1))


@pytest.mark.parametrize("bpm,human", [(120.0, 0.0), (97.3, 0.0), (140.0, 0.006)])
def test_every_jump_lands_on_the_same_beat_of_the_same_thing(bpm, human):
    y, times, where = song("CAABABBAAB", bpm=bpm, human=human)
    got = E.of(y)
    assert got["suited"], got["why"]
    assert len(got["jumps"]) >= 8
    beat = 60.0 / bpm
    assert abs(got["beat"] - beat) < 0.02 * beat
    off = []
    for at, to, fade in got["jumps"]:
        (i, early), (j, _) = on_beat(times, at), on_beat(times, to)
        assert where[i] == where[j] and (j - i) % 16 == 0, (at, to)
        off.append(abs((to - times[j]) - (at - times[i])))
        assert -0.02 <= early <= 0.06 and 0.01 <= fade <= 0.05
    # lined up on the sound itself: a drummer that wanders is followed
    assert np.max(off) < 0.004, off


def test_the_seam_is_no_rougher_than_the_song():
    y, _, _ = song("CAABABBAAB")
    jumps = E.of(y)["jumps"]
    for at, to, fade in jumps:
        out, cut = joined(y, at, to, fade)
        a, b, k = int(at * SR), int(to * SR), cut // 128
        # as smooth as the song going on by itself at either place
        itself = max(rough(y[x - cut:x + cut])[k - 4:k + 5].max() for x in (a, b))
        assert rough(out)[k - 4:k + 5].max() <= 1.2 * itself, (at, to)
        # and no step in the wave
        end = cut + int(fade * SR) + 20
        steps = max(np.abs(np.diff(y[x - 20:x + end - cut])).max() for x in (a, b))
        assert np.abs(np.diff(out[cut - 20:end])).max() <= 1.5 * steps, (at, to)
    # the check hears one that is only 25 ms off
    at, to, fade = jumps[0]
    out, cut = joined(y, at, to + 0.025, fade)
    k = cut // 128
    itself = rough(y[int(at * SR) - cut:int(at * SR) + cut])
    assert np.abs(rough(out)[k - 4:k + 5] - itself[k - 4:k + 5]).max() > 0.5 * itself[k - 4:k + 5].max()


def test_it_can_go_on_for_ever():
    y, times, _ = song("CAABABBAAC")
    got = E.of(y)
    back = [(at, to) for at, to, _ in got["jumps"] if to < at]
    assert got["last"] == max(at for at, _ in back)
    # most of the song is heard before the last way back, and past it there's nothing to find
    assert got["last"] > times[-1] * 0.5
    assert all(at <= got["last"] and to < got["last"] for at, to, _ in got["jumps"])
    assert all(abs(to - at) > 5 for at, to, _ in got["jumps"])


def test_a_waltz_jumps_whole_bars():
    y, times, where = song("CAABABBAAB", bar=3, bpm=150.0)
    got = E.of(y)
    assert got["suited"]
    for at, to, _ in got["jumps"]:
        (i, _), (j, _) = on_beat(times, at), on_beat(times, to)
        assert (j - i) % 3 == 0 and where[i] == where[j]
    assert E.bar_of(E.distances(E.describe(y, E.beats_of(y)))) == 3


def test_a_twin_on_another_beat_of_the_bar_isnt_one():
    n = 200
    i, j = np.indices((n, n))
    unlike = np.where(np.isin(np.abs(i - j), (32, 33, 34, 36)), 0.05, 1.0)
    assert {abs(b - a) for a, b in E.choose(unlike, 4)} == {32, 36}
    assert {abs(b - a) for a, b in E.choose(unlike, 3)} == {33, 36}
    # beats to a bar: what comes back whole bars later is what counts
    for bar in (3, 4):
        assert E.bar_of(np.where((i - j) % bar == 0, 0.4, 1.0)) == bar


def test_a_quiet_part_isnt_joined_to_the_same_part_played_loud():
    y, times, where = song("AABBAABB", loud=[1, 1, 1, 1, .25, .25, .25, .25], noise=0.0001)
    half = times[len(times) // 2] - 0.1
    got = E.of(y)
    assert got["suited"], got["why"]
    for at, to, _ in got["jumps"]:
        assert (at < half) == (to < half), (at, to)


def test_it_never_lands_where_only_the_end_is_left():
    unlike = np.ones((200, 200))
    for a, b in ((100, 60), (20, 180), (24, 96), (28, 80)):
        unlike[a, b] = 0.05
    assert sorted(E.choose(unlike, 4)) == [(28, 80), (100, 60)]


def test_songs_it_isnt_for():
    # nothing comes back
    rng = np.random.default_rng(1)
    beats = 170
    y = np.zeros(int(beats * 0.5 * SR) + SR, dtype=np.float32)
    for n in range(beats):
        p = tone(rng.uniform(120, 1500, 3), 0.5, 0.4, rng.uniform(0.3, 2.5)) * rng.uniform(0.2, 1)
        y[int(n * 0.5 * SR):int(n * 0.5 * SR) + p.size] += p.astype(np.float32)
    got = E.of(y)
    assert (got["suited"], got["why"], got["jumps"]) == (False, "nothing_alike", [])
    # no beat to jump on
    assert E.of(rng.normal(0, 0.1, 90 * SR).astype(np.float32))["why"] == "no_beat"
    assert E.of(np.zeros(90 * SR, dtype=np.float32))["why"] == "no_beat"
    assert E.of(np.zeros(20 * SR, dtype=np.float32))["why"] == "short"
    assert E.of(np.zeros(int(E.LONG_S + 1) * SR, dtype=np.float32))["why"] == "long"
