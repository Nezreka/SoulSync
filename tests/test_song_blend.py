"""blend: one song going over into the next. judged on made-up songs whose beats
and bars are known: the second one's hits land on the first one's, a bar on a
bar, the drums themselves aren't touched, and where only one song plays it is
that song to the sample, so a player can join in and out anywhere there."""

from __future__ import annotations

import numpy as np
import pytest

from core.analysis import blend as B

SR = 44100


def song(bpm, seconds=50.0, first=0.4, seed=1, root=55.0, short_bar=None, drums=True):
    """(stereo samples, beat times, the place in its bar each beat has). a kick on
    one and three, a snare on two and four, a bass note a beat, a chord a bar"""
    rng = np.random.default_rng(seed)
    y = np.zeros(int(seconds * SR))
    beat = 60.0 / bpm
    beats = np.arange(first, seconds, beat)
    place = np.array([(k + (2 if short_bar and k >= short_bar else 0)) for k in range(beats.size)])

    def put(at, s):
        i = int(round(at * SR))
        part = s[:max(0, y.size - i)]
        y[i:i + part.size] += part

    def t(length):
        return np.arange(int(length * SR)) / SR

    for k, at in zip(place, beats, strict=True):
        bar, p = divmod(int(k), 4)
        if drums and p in (0, 2):
            put(at, 0.6 * np.sin(2 * np.pi * 52 * t(0.2)) * np.exp(-t(0.2) / 0.07)
                + 0.15 * rng.standard_normal(t(0.2).size) * np.exp(-t(0.2) / 0.003))
        elif drums:
            put(at, 0.35 * rng.standard_normal(t(0.15).size) * np.exp(-t(0.15) / 0.04))
        note = root * [1.0, 0.794, 1.189, 0.891][bar % 4]
        x = t(beat * 0.95)
        put(at, 0.2 * np.sin(2 * np.pi * note * x) * np.minimum(1, x / 0.01) * np.minimum(1, (x[-1] - x) / 0.02))
        if p == 0:
            x = t(beat * 3.9)
            put(at, 0.05 * sum(np.sin(2 * np.pi * note * h * x) for h in (4, 5, 6))
                * np.minimum(1, x / 0.02) * np.minimum(1, (x[-1] - x) / 0.05))
    return np.stack([y, 0.9 * y], axis=1).astype(np.float32) * 0.6, beats, place % 4


def blend(a, b, **more):
    how = {"a_end": 149.0, "a_cue": 147.0, "b_cue": 0.3, **more}
    return B.make(a, 100.0, b, 0.0, SR, **how)


def hits(y, times, reach=0.04):
    """how far from each time the nearest hit begins, in ms"""
    high = np.abs(np.diff(y.mean(axis=1), prepend=0.0))
    n = int(0.0015 * SR)
    loud = np.sqrt(np.convolve(high ** 2, np.ones(n) / n, mode="same"))
    off = []
    for t in times:
        i, r = int(t * SR), int(reach * SR)
        w = loud[max(0, i - r):i + r]
        off.append((int(np.argmax(np.diff(w))) - min(i, r)) / SR * 1000)
    return np.array(off)


@pytest.mark.parametrize(("one", "two", "beats"), [(120, 120, 16), (124, 120, 16), (118, 124, 16), (140, 70.5, 16)])
def test_the_second_songs_beats_land_on_the_firsts(one, two, beats):
    a, times, place = song(one)
    b, _, _ = song(two, first=0.61, seed=2, root=73.4)
    _, about = blend(a, b)
    assert (about["kind"], about["beats"]) == ("beat", beats)
    # it begins on the first beat of a bar
    at = about["out_s"] + about["lead_s"] - 100.0
    k = int(np.argmin(np.abs(times - at)))
    assert abs(times[k] - at) < 0.025 and place[k] == 0
    # and the second song's drums are where the first one's are: heard alone,
    # each at the volume it has there
    over = about["over_s"]
    only, _ = blend(a, b, from_gain=0.0)
    lead, n = int(about["lead_s"] * SR), int(over * SR)
    up = np.sin((np.arange(n) + 0.5) / n * np.pi / 2)[:, None]
    theirs = only[lead:lead + n] / np.maximum(up, 0.1)
    there = times[k + 2:k + beats - 1] - at
    off = hits(theirs, there if two > 100 else there[(np.arange(there.size)) % 2 == 0])
    assert np.median(np.abs(off)) < 8.0
    assert about["tempo"] == pytest.approx(one / (two if two > 100 else 2 * two), abs=0.004)


def test_where_one_song_plays_alone_it_is_that_song():
    a, _, _ = song(124)
    b, _, _ = song(120, first=0.61, seed=2)
    y, about = blend(a, b, to_gain=0.5)
    lead, own = int(about["lead_s"] * SR), int(about["own_s"] * SR)
    out = int(round((about["out_s"] - 100.0) * SR))
    assert np.array_equal(y[:lead], a[out:out + lead])
    rest = y.shape[0] - own
    back = int(round(about["in_s"] * SR))
    assert rest > 7 * SR
    assert np.allclose(y[own:], 0.5 * b[back - rest:back], atol=1e-6)
    assert abs(y.shape[0] / SR - about["seconds"]) < 1e-3


def test_a_bar_cut_short_moves_the_bars_after_it():
    # most of what's listened to comes before it
    a, times, place = song(120, short_bar=66)
    b, _, _ = song(122, first=0.61, seed=2)
    _, about = blend(a, b)
    at = about["out_s"] + about["lead_s"] - 100.0
    assert place[int(np.argmin(np.abs(times - at)))] == 0


def test_the_bass_is_only_ever_one_songs():
    a, _, _ = song(120)
    b, _, _ = song(120, first=0.61, seed=2, root=73.4)

    def bass(part):
        spec = np.abs(np.fft.rfft(part.mean(axis=1) * np.hanning(part.shape[0])))
        return float(np.sqrt((spec[: int(90 * part.shape[0] / SR)] ** 2).mean()))

    before, after = {}, {}
    for name, alone in (("first", {"to_gain": 0.0}), ("second", {"from_gain": 0.0})):
        y, about = blend(a, b, **alone)
        lead, n = int(about["lead_s"] * SR), int(about["over_s"] * SR)
        # up to a beat before the middle, and from a beat after it
        half = n // 2 - SR // 2
        before[name], after[name] = bass(y[lead:lead + half]), bass(y[lead + n - half:lead + n])
        assert np.abs(y[lead + n // 4:lead + 3 * n // 4]).max() > 0.05     # the rest of it is heard all along
    assert after["first"] < 0.05 * before["first"]
    assert before["second"] < 0.05 * after["second"]


def test_songs_that_dont_go_together_fade():
    a, _, _ = song(120)
    far, _, _ = song(101, seed=2)
    still = (np.random.default_rng(3).standard_normal((50 * SR, 2)) * 0.05).astype(np.float32)
    for b, why in ((far, B.TEMPO), (still, B.NO_BEAT)):
        y, about = blend(a, b)
        assert (about["kind"], about["why"], about["beats"], about["tempo"]) == ("fade", why, 0, 1.0)
        # it's over where the first one is
        assert about["out_s"] + about["lead_s"] + about["over_s"] == pytest.approx(149.0, abs=0.01)
    # and when nobody asked for beats they aren't looked for
    assert blend(a, a, beats=False)[1]["why"] is None


def test_never_longer_than_asked_and_shorter_when_the_keys_clash():
    a, _, _ = song(124)
    b, _, _ = song(122, first=0.61, seed=2)
    assert blend(a, b, longest=5.0)[1]["beats"] == 8
    assert blend(a, b, keys_fit=False)[1]["beats"] == 8
    assert blend(a, b, longest=2.0)[1]["over_s"] <= 2.0


def test_two_loud_songs_stay_under_full():
    # the same loud note in both, in step: together they'd be at 1.39
    x = np.arange(50 * SR) / SR
    note = np.stack([0.98 * np.sin(2 * np.pi * 440 * x)] * 2, axis=1).astype(np.float32)
    y, about = blend(note, note, beats=False)
    assert 0.9 < np.abs(y).max() <= 1.0
    lead, over = int(about["lead_s"] * SR), int(about["over_s"] * SR)
    # turned down smoothly there, and nowhere else
    level = np.array([np.abs(p).max() for p in np.array_split(y[lead:lead + over, 0], 200)])
    assert level.min() > 0.9 and np.abs(np.diff(level)).max() < 0.03
    assert np.abs(y[:lead]).max() == pytest.approx(0.98, abs=1e-3)


def test_a_new_tempo_changes_no_pitch_and_leaves_the_hits_alone():
    beat = SR // 2
    n = 40 * beat
    x = np.arange(n) / SR
    tone = np.sin(2 * np.pi * 440 * x)
    click = np.zeros(n)
    click[::beat] = 1.0
    y = np.stack([0.3 * tone, click], axis=1).astype(np.float32)
    source = np.arange(0, 32) * beat
    wanted = np.round(np.arange(0, 32) * beat * 0.96).astype(int)
    out, on = B.follow(y, SR, source, wanted)
    assert abs(on - source[-1]) < 0.006 * SR
    # every click is there once, whole, and close to its place (the last one is
    # where the piece ends, on either side of it)
    at = np.nonzero(out[:, 1] > 0.99)[0]
    assert len(at) in (31, 32)
    assert np.abs(at[:31] - wanted[:31]).max() < 0.007 * SR
    spec = np.abs(np.fft.rfft(out[:, 0] * np.hanning(out.shape[0])))
    assert np.argmax(spec) * SR / out.shape[0] == pytest.approx(440, abs=0.6)
    # no dips where it was joined
    level = np.sqrt(np.convolve(out[:, 0] ** 2, np.ones(1000) / 1000, mode="valid"))
    assert level[2000:-2000].min() > 0.85 * np.median(level)


def test_from_file_to_file(tmp_path):
    sf = pytest.importorskip("soundfile")
    from core.player.transcode import ffmpeg_path
    if not ffmpeg_path():
        pytest.skip("no ffmpeg here")
    a, _, _ = song(120, 60)
    b, _, _ = song(122, 60, first=0.61, seed=2)
    one, two, out = (tmp_path / f"{n}.wav" for n in ("one", "two", "out"))
    sf.write(one, a, SR, subtype="PCM_16")
    sf.write(two, b, SR, subtype="PCM_16")
    from core.analysis import features
    about = B.analyze(str(one), runner=features._plain, to=str(two), save=str(out), rate=SR, a_end=59.3, a_cue=57.0,
                      b_cue=0.3, from_bpm=120.0, to_bpm=122.0)
    y, rate = sf.read(out, dtype="float32")
    assert rate == SR and about["kind"] == "beat" and y.shape[0] == round(about["seconds"] * SR)
    lead, at = int(about["lead_s"] * SR), int(round(about["out_s"] * SR))
    assert np.abs(y[:lead] - a[at:at + lead]).max() < 3 / 32768
    back = int(round(about["in_s"] * SR))
    assert np.abs(y[-SR:] - b[back - SR:back]).max() < 3 / 32768
