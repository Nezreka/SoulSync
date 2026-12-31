"""blend: one song going over into the next the way a dj does it, made here as a
piece of sound every player can play between the two.

the beats at the end of the first song and at the start of the second are found
(core/analysis/endless.py), the second is put bar on bar under the first, at the
first one's tempo, and goes back to its own once it's alone. the first keeps
the bass until halfway, then the second has it: two basses at once are mud.

the tempo changes without the pitch and without touching a drum: between two
beats a few milliseconds are left out or played twice, where the sound is most
like itself that far along. a hit is never cut.

the piece starts with ``lead_s`` of nothing but the first song and ends with the
second alone from ``own_s`` on, sample for sample as in their files: a player
goes over from one to the other anywhere in there. without a steady beat in both
it's a plain fade, made the same way.

librosa and numba do the listening, so it runs in the analysis process.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from core.analysis import endless, features

VERSION = 1
SR = features.SR            # listening
LOOK_S = 50.0               # of each song that's listened to
LEAD_S = 2.0                # the first song alone, before anything happens
TAIL_S = 8.0                # the second alone, at the end
BASS_HZ = 180.0
MAX_SHIFT = 0.06            # tempo: more is heard
SAME_TEMPO = 0.003          # less than this needs no way back
EASE_BEATS = 16
MIN_BEATS = 24
UNEVEN = 0.14               # of a beat: more than this between two and it isn't steady
SPLICE_S = 0.012            # one splice moves the song no further than this
LOOSE_S = 0.005             # and lands this close to where it should
TOGETHER_S = 0.02          # two hits further apart are heard as two
FADE_S = 0.016              # how long a splice takes
MIN_FADE_S, MAX_FADE_S = 1.5, 16.0

NO_BEAT, TEMPO, SHORT, LOOSE = "no_beat", "tempo", "short", "loose"


@dataclass
class Grid:
    """beats in seconds of the song, ``bar`` of them to a bar; ``ones``: the
    beats that start one"""
    beats: np.ndarray
    bar: int
    ones: np.ndarray

    @property
    def beat(self) -> float:
        return float(np.median(np.diff(self.beats)))


# ── the beats ────────────────────────────────────────────────────────────

def _beats(y: np.ndarray, bpm: Optional[float]) -> Optional[np.ndarray]:
    """where the beats are, in samples. ``bpm``: what the whole song is known
    for. a few bars can sound like another count of it, so it's looked for close
    to that first"""
    import librosa
    env = librosa.onset.onset_strength(y=y, sr=SR, hop_length=endless.BEAT_HOP, n_fft=1024, aggregate=np.median)
    if not bpm or env.size < 64 or float(env.std()) < 1e-6:
        return endless.beats_of(y)
    fps = SR / endless.BEAT_HOP
    flat = env - env.mean()
    lag = 60.0 * fps / float(bpm)
    lo, hi = int(lag / 1.05), int(np.ceil(lag * 1.05))
    ac = librosa.autocorrelate(flat, max_size=hi + 2)
    if ac.size <= hi or ac[0] <= 0:
        return endless.beats_of(y)
    best = lo + int(np.argmax(ac[lo:hi + 1]))
    if ac[best] / ac[0] < endless.MIN_CONFIDENCE:
        return endless.beats_of(y)
    _, frames = librosa.beat.beat_track(onset_envelope=env, sr=SR, hop_length=endless.BEAT_HOP,
                                        bpm=60.0 * fps / best, trim=True)
    frames = np.asarray(frames, dtype=np.int64)
    return frames * endless.BEAT_HOP if frames.size else None


def _even(beats: np.ndarray) -> np.ndarray:
    """a beat is marked to 6 ms: a line through its neighbours says it closer,
    and still follows a band that speeds up"""
    n = beats.size
    out = beats.copy()
    for i in range(n):
        lo, hi = max(0, i - 4), min(n, i + 5)
        x = np.arange(lo, hi) - i
        slope, at = np.polyfit(x, beats[lo:hi], 1)
        out[i] = at
    return out


# what each beat of a bar is like: the bass drum on one and three, the snare on
# two and four, and the chord that changes on one
_LIKE = {4: {"low": (1.0, -0.7, 0.4, -0.7), "snare": (-0.8, 0.8, -0.8, 0.8), "chord": (1.0, -0.4, 0.2, -0.8)},
         3: {"low": (1.0, -0.5, -0.5), "snare": (-1.0, 0.5, 0.5), "chord": (1.0, -0.5, -0.5)}}
# a song that loses or gains a beat does it seldom: this much has to speak for it
SLIP = 10.0


def _bars(y: np.ndarray, beats: np.ndarray, bar: int) -> np.ndarray:
    """the beats that start a bar, followed from beat to beat: a short bar before
    the chorus moves all that come after it"""
    import librosa
    hop = 256
    spec = np.abs(librosa.stft(y, n_fft=2048, hop_length=hop))
    freqs = librosa.fft_frequencies(sr=SR, n_fft=2048)
    last = spec.shape[1] - 1
    at = np.clip((beats * SR / hop).astype(int), 0, last)

    def rise(lo: float, hi: float) -> np.ndarray:
        band = np.log1p(20 * spec[(freqs >= lo) & (freqs < hi)])
        up = np.maximum(0.0, np.diff(band, axis=1, prepend=band[:, :1])).mean(axis=0)
        return np.array([up[max(0, k - 3):k + 5].max(initial=0.0) for k in at])

    def change(lo: float, hi: float) -> np.ndarray:
        part = np.where(((freqs >= lo) & (freqs < hi))[:, None], spec, 0.0) ** 2
        notes = librosa.feature.chroma_stft(S=part, sr=SR, n_fft=2048, hop_length=hop, tuning=0.0)
        per = np.array([notes[:, a:max(a + 1, b)].mean(axis=1) for a, b in zip(at[:-1], at[1:], strict=True)])
        size = np.linalg.norm(per, axis=1)
        alike = (per[1:] * per[:-1]).sum(axis=1) / np.maximum(size[1:] * size[:-1], 1e-9)
        return np.concatenate([[0.0], 1.0 - alike, [0.0]])

    def told(v: np.ndarray) -> np.ndarray:
        spread = float(v.std())
        return np.clip((v - v.mean()) / spread, -2.5, 2.5) if spread > 1e-9 else np.zeros(v.size)

    clues = {"low": rise(30, 130), "snare": rise(1200, 5000), "chord": change(40, 260) + change(30, SR / 2)}
    fits = sum(np.outer(told(v), np.array(_LIKE[bar][k]) - np.mean(_LIKE[bar][k])) for k, v in clues.items())
    step = np.full((bar, bar), -SLIP)
    for k in range(bar):
        step[k, (k + 1) % bar] = 0.0
    score, back = fits[0].copy(), np.zeros((beats.size, bar), dtype=int)
    for i in range(1, beats.size):
        ways = score[:, None] + step
        back[i] = ways.argmax(axis=0)
        score = ways.max(axis=0) + fits[i]
    place = np.zeros(beats.size, dtype=int)
    place[-1] = int(score.argmax())
    for i in range(beats.size - 1, 0, -1):
        place[i - 1] = back[i][place[i]]
    return np.nonzero(place == 0)[0]


def grid_of(y: np.ndarray, start: float = 0.0, bpm: Optional[float] = None) -> Optional[Grid]:
    """the beats of a piece of a song (mono, at SR) that begins ``start`` seconds
    into it. None without a steady beat"""
    found = _beats(y, bpm)
    if found is None or found.size < MIN_BEATS:
        return None
    beats = _even(found / SR)
    gaps = np.diff(beats)
    beat = float(np.median(gaps))
    if float(np.percentile(np.abs(gaps - beat), 90)) > UNEVEN * beat:
        return None
    bar = endless.bar_of(endless.distances(endless.describe(y, found))) if beats.size >= 48 else 4
    return Grid(beats + start, bar, _bars(y, beats, bar))


def _in_step(b: Grid, one: int, beat: float) -> Optional[np.ndarray]:
    """the second song's beats from ``one`` on, counted in the first one's: a song
    at half or twice the tempo goes with it too. None when they're too far apart"""
    own = b.beats[one:]
    for times in (1, 2, 0.5):
        if abs(b.beat / times / beat - 1.0) > MAX_SHIFT:
            continue
        if times == 1:
            return own
        if times == 2:
            return np.interp(np.arange(2 * own.size - 1) / 2, np.arange(own.size), own)
        return own[::2] if b.bar % 2 == 0 else None
    return None


# ── another tempo ────────────────────────────────────────────────────────

def follow(y: np.ndarray, sr: int, source: np.ndarray, wanted: np.ndarray) -> Tuple[np.ndarray, int]:
    """``y`` (samples x channels) from its beat ``source[0]`` on, so that beat i
    comes at ``wanted[i]`` (both in samples). up to the last beat, and where in
    ``y`` that is: it can go on from there as it is"""
    mono = y.mean(axis=1)
    fade = int(FADE_S * sr)
    ramp = (0.5 - 0.5 * np.cos(np.pi * (np.arange(fade) + 0.5) / fade))[:, None]
    begin = int(wanted[0])
    here = int(source[0]) - begin       # where the song is, less where we are
    pieces: List[Tuple[int, int]] = [(begin, here)]
    for i in range(len(wanted) - 1):
        a, b = int(wanted[i]), int(wanted[i + 1])
        off = int(source[i + 1]) - b - here
        if abs(off) < 0.002 * sr:
            continue
        times = int(np.ceil(abs(off) / (SPLICE_S * sr)))
        # not on a beat, nor right before the next
        first, last = a + int(0.16 * (b - a)), b - int(0.1 * (b - a)) - fade
        for k in range(times):
            left = int(source[i + 1]) - b - here
            step = int(round(left / (times - k)))
            lo = first + (last - first) * k // times
            hi = first + (last - first) * (k + 1) // times
            at, jump = _splice(mono, sr, here, lo, hi, step, fade)
            here += jump
            pieces.append((at, here))
    end = int(wanted[-1])
    out = np.zeros((end - begin, y.shape[1]), dtype=np.float32)
    for n, (at, shift) in enumerate(pieces):
        until = pieces[n + 1][0] + fade if n + 1 < len(pieces) else end
        part = _cut(y, at + shift, until + shift)
        if n:
            part[:fade] *= ramp[:part.shape[0]]
        if n + 1 < len(pieces):
            part[-fade:] *= ramp[::-1][-part.shape[0]:]
        out[at - begin:until - begin] += part
    return out, end + here


def _cut(y: np.ndarray, a: int, b: int) -> np.ndarray:
    out = np.zeros((b - a, y.shape[1]), dtype=np.float32)
    lo, hi = max(0, a), min(y.shape[0], b)
    if hi > lo:
        out[lo - a:hi - a] = y[lo:hi]
    return out


def _splice(mono: np.ndarray, sr: int, here: int, lo: int, hi: int, step: int, fade: int) -> Tuple[int, int]:
    """(at, jump): the place between ``lo`` and ``hi`` where the song sounds most
    like itself about ``step`` samples along, and how far exactly"""
    loose = int(LOOSE_S * sr)
    every = max(1, int(0.004 * sr))
    best = (-np.inf, lo, step)
    for at in range(lo, max(lo + 1, hi), every):
        a = at + here
        one = mono[max(0, a):a + fade]
        two = mono[max(0, a + step - loose):a + step + loose + fade]
        if one.size < fade or two.size < fade + 2 * loose or a < 0 or a + step - loose < 0:
            continue
        match = np.correlate(two, one, mode="valid")
        energy = np.concatenate([[0.0], np.cumsum(two.astype(np.float64) ** 2)])
        there = energy[fade:] - energy[:-fade]
        mine = float(one @ one)
        # close to where it should land counts too, and so does a quiet place
        like = match / np.sqrt(there * mine + 1e-9)
        like = like - 0.12 * np.abs(np.arange(like.size) - loose) / loose - 0.02 * np.sqrt(mine / fade) * 10
        k = int(np.argmax(like))
        if like[k] > best[0]:
            best = (float(like[k]), at, step + k - loose)
    return best[1], best[2]


# ── putting them together ────────────────────────────────────────────────

def _low(y: np.ndarray, sr: int) -> np.ndarray:
    """what's below BASS_HZ; the rest is ``y`` less this, nothing lost or moved"""
    from scipy.signal import fftconvolve, firwin
    taps = int(0.024 * sr) | 1
    return fftconvolve(y, firwin(taps, BASS_HZ, fs=sr)[:, None], mode="same", axes=0).astype(np.float32)


def _under(y: np.ndarray, sr: int, first: int, last: int, top: float = 0.995) -> np.ndarray:
    """two loud songs at once go over full: turned down there. one alone (before
    ``first``, after ``last``) stays as it is"""
    from scipy.ndimage import maximum_filter1d, uniform_filter1d
    peak = np.abs(y[first:last]).max(axis=1)
    if peak.max(initial=0.0) <= top:
        return y
    half = int(0.02 * sr)
    need = top / np.maximum(maximum_filter1d(peak, 2 * half + 1), top)
    soft = uniform_filter1d(need, 2 * half + 1, mode="nearest")
    edge = min(half, soft.size // 2)
    way = np.linspace(0.0, 1.0, edge, endpoint=False)
    soft[:edge] = 1.0 + (soft[:edge] - 1.0) * way
    soft[-edge:] = 1.0 + (soft[-edge:] - 1.0) * way[::-1]
    y[first:last] *= soft[:, None].astype(np.float32)
    return y


def mix(a: np.ndarray, b: np.ndarray, sr: int, at: int, over: int, swap: Optional[int], beat: int) -> np.ndarray:
    """``b`` (which begins at ``at``) comes in under ``a`` for ``over`` samples.
    ``swap``: where the bass changes hands, within one beat"""
    n = at + b.shape[0]
    out = np.zeros((n, a.shape[1]), dtype=np.float32)
    out[:at] = a[:at]
    x = ((np.arange(over) + 0.5) / over * np.pi / 2)[:, None].astype(np.float32)
    down, up = np.cos(x), np.sin(x)
    ends, starts = a[at:at + over], b[:over]
    if swap is None:
        out[at:at + over] = ends * down + starts * up
    else:
        # the split hears a little around itself
        pad = int(0.03 * sr)
        low_a = _low(_cut(a, at - pad, at + over + pad), sr)[pad:pad + over]
        low_b = _low(_cut(b, -pad, over + pad), sr)[pad:pad + over]
        turn = np.clip((np.arange(over) - swap) / max(1, beat) + 0.5, 0, 1)[:, None].astype(np.float32) * np.pi / 2
        out[at:at + over] = ((ends - low_a) * down + (starts - low_b) * up
                             + low_a * np.cos(turn) + low_b * np.sin(turn))
        # the last of the first song's highs and the bass's crossover are done by
        # the end; the second is whole from there on
    out[at + over:] = b[over:]
    return out


def make(a: np.ndarray, a_from: float, b: np.ndarray, b_from: float, sr: int, *, a_end: float, a_cue: float,
         b_cue: float, longest: float = 12.0, keys_fit: bool = True, from_gain: float = 1.0,
         to_gain: float = 1.0, beats: bool = True, bpms: Tuple[Optional[float], Optional[float]] = (None, None)) -> Tuple[np.ndarray, Dict[str, Any]]:
    """the piece of sound and what it is. ``a``: the end of the first song, from
    ``a_from`` seconds on; ``b``: the start of the second. ``a_end``: where the
    first one's sound ends, ``a_cue``: where it's had its say; ``b_cue``: where
    the second really starts"""
    longest = float(np.clip(longest, MIN_FADE_S, MAX_FADE_S))
    plan = None
    why = None
    if beats:
        plan, why = _on_the_beat(a, a_from, b, b_from, sr, a_end, a_cue, b_cue, longest, keys_fit, bpms)
    if plan is None:
        plan = _plain(b, b_from, sr, a_end, a_cue, b_cue, longest)
        plan["why"] = why
    at_s, over = plan.pop("at"), plan.pop("over")
    stem, in_sample = plan.pop("stem"), plan.pop("in")
    first = int(round((at_s - a_from) * sr)) - int(LEAD_S * sr)
    lead = int(LEAD_S * sr)
    if first < 0:
        lead, first = lead + first, 0
    song = _cut(a, first, first + lead + over)
    # the tail: the second song as it is
    tail = min(int(TAIL_S * sr), max(0, b.shape[0] - in_sample))
    stem = np.concatenate([stem, _cut(b, in_sample, in_sample + tail)])
    own = lead + max(over, plan.pop("moved"))
    out = _under(mix(song * from_gain, stem * to_gain, sr, lead, over, plan.pop("swap"), plan.pop("one")),
                 sr, lead, lead + over)
    return out, {**plan, "version": VERSION, "rate": sr,
                 "out_s": round(a_from + first / sr, 6), "lead_s": round(lead / sr, 6),
                 "over_s": round(over / sr, 6), "own_s": round(own / sr, 6),
                 "seconds": round(out.shape[0] / sr, 6),
                 "in_s": round(b_from + (in_sample + tail) / sr, 6)}


def _plain(b: np.ndarray, b_from: float, sr: int, a_end: float, a_cue: float, b_cue: float,
           longest: float) -> Dict[str, Any]:
    fade = float(np.clip(max(4.0, a_end - a_cue), MIN_FADE_S, min(longest, 12.0)))
    over = int(fade * sr)
    begin = max(0, int(round((b_cue - b_from) * sr)))
    return {"kind": "fade", "at": a_end - fade, "over": over, "stem": _cut(b, begin, begin + over),
            "in": begin + over, "moved": over, "swap": None, "one": 0,
            "beats": 0, "tempo": 1.0, "from_bpm": None, "to_bpm": None}


def _on_the_beat(a, a_from, b, b_from, sr, a_end, a_cue, b_cue, longest, keys_fit, bpms):
    import librosa

    def heard(y: np.ndarray) -> np.ndarray:
        return librosa.resample(y.mean(axis=1), orig_sr=sr, target_sr=SR).astype(np.float32)

    until = int((a_end - a_from) * sr)
    grid_a = grid_of(heard(a[:until]), a_from, bpms[0])
    grid_b = grid_of(heard(b), b_from, bpms[1]) if grid_a is not None else None
    if grid_a is None or grid_b is None:
        return None, NO_BEAT
    # a bar of three only goes with a bar of three
    if (grid_a.bar == 3) != (grid_b.bar == 3):
        return None, TEMPO
    starts = [i for i in grid_b.ones if grid_b.beats[i] >= b_cue - 0.06]
    theirs = _in_step(grid_b, int(starts[0]) if starts else 0, grid_a.beat)
    if theirs is None or theirs.size < 2:
        return None, TEMPO
    if not starts:
        return None, SHORT
    pull = grid_a.beat / float(np.median(np.diff(theirs)))
    ease = 0 if abs(pull - 1.0) < SAME_TEMPO else EASE_BEATS
    whole = 12 if grid_a.bar == 3 else 16
    for over in ((whole, whole // 2) if keys_fit else (whole // 2,)):
        if over * grid_a.beat > longest + 0.25 or theirs.size < over + ease + 1:
            continue
        ones = [i for i in grid_a.ones if i + over < grid_a.beats.size and grid_a.beats[i + over] <= a_end + 0.05]
        if ones and theirs[over + ease] + 1.0 < b.shape[0] / sr + b_from:
            break
    else:
        return None, SHORT
    want = min(a_cue, a_end) - over * grid_a.beat
    da = min(ones, key=lambda i: abs(grid_a.beats[i] - want))
    ours, theirs = grid_a.beats[da:da + over + 1], theirs[:over + ease + 1]
    # where the second song's beats go: on the first one's, then their own
    # distances again, bit by bit
    share = 1.0 - (np.arange(ease) + 1.0) / (ease + 1.0)
    after = np.diff(theirs)[over:] * (1.0 + (pull - 1.0) * share)
    wanted = np.concatenate([ours, ours[-1] + np.cumsum(after)])
    at = wanted[0]
    source = np.round((theirs - b_from) * sr).astype(np.int64)
    target = np.round((wanted - at) * sr).astype(np.int64)
    begin = int(target[over])
    late, loose = _apart(a, b, sr, source[:over + 1], target[:over + 1], int(round((at - a_from) * sr)))
    if late and not loose:
        # and once more from there: hits that match all over the place don't settle
        source = source + late
        late, loose = _apart(a, b, sr, source[:over + 1], target[:over + 1], int(round((at - a_from) * sr)))
        loose = loose or abs(late) > 0.01 * sr
    if loose:
        return None, LOOSE
    stem, goes_on = follow(b, sr, source, target)
    return {"kind": "beat", "at": float(at), "over": begin, "stem": stem, "in": int(goes_on),
            "moved": int(target[-1]), "swap": int(target[over // 2]), "one": int(grid_a.beat * sr),
            "beats": over, "tempo": round(1.0 / pull, 4),
            "from_bpm": round(60.0 / grid_a.beat, 1), "to_bpm": round(60.0 * pull / grid_a.beat, 1), "why": None}, None


def _apart(a: np.ndarray, b: np.ndarray, sr: int, source: np.ndarray, target: np.ndarray,
           at: int) -> Tuple[int, bool]:
    """(how much later into the second song to start, in samples, so its hits
    land on the first one's; whether they come and go too much for that).

    two trackers may each be a little off their song's hits, and a band that
    plays loosely has no place where both fit: two drummers apart are worse than
    a fade"""
    import librosa
    hop = 64
    n = int(target[-1])
    song = a[at:at + n].mean(axis=1)
    # roughly at the right tempo is enough to tell
    rough = np.interp(np.arange(n), target, source)
    other = b.mean(axis=1)[np.clip(rough.astype(np.int64), 0, b.shape[0] - 1)]

    def hits(y: np.ndarray) -> np.ndarray:
        y = librosa.resample(y.astype(np.float32), orig_sr=sr, target_sr=SR)
        env = librosa.onset.onset_strength(y=y, sr=SR, hop_length=hop, n_fft=512, aggregate=np.median)
        return np.minimum(env, np.percentile(env, 99) + 1e-9)

    one, two = hits(song), hits(other)
    m = min(one.size, two.size)
    reach = int(0.06 * SR / hop)
    beat = (target[1:] - target[:-1]).mean() / sr * SR / hop
    found = []
    for k in range(1, len(target) - 1):
        c = target[k] / sr * SR / hop
        lo, hi = int(max(reach, c - 1.5 * beat)), int(min(m - reach, c + 1.5 * beat))
        x = one[lo:hi] - one[lo:hi].mean()
        fit = np.zeros(2 * reach + 1)
        for d in range(-reach, reach + 1):
            z = two[lo + d:hi + d] - two[lo + d:hi + d].mean()
            fit[d + reach] = float(x @ z) / (float(np.linalg.norm(x) * np.linalg.norm(z)) + 1e-9)
        best = int(np.argmax(fit))
        if fit[best] > 0.2:
            found.append((best - reach) * hop / SR)
    # two songs whose hits have little to do with each other stay where the
    # trackers put them
    if len(found) < max(3, len(target) // 4):
        return 0, False
    late = float(np.median(found))
    off = np.abs(np.array(found) - late)
    if abs(late) > 0.03 or float(np.percentile(off, 75)) > TOGETHER_S:
        return 0, True
    return int(round(late * sr)), False


# ── from file to file ────────────────────────────────────────────────────

def _sound(path: str, sr: int, start: float, length: float, runner=None) -> np.ndarray:
    cmd = [features._ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1"]
    tidy = []
    if start > 0 and os.path.splitext(path)[1].lower() in (".flac", ".wav"):
        cmd += ["-ss", f"{start:.6f}"]
    elif start > 0:
        # looked up, a spot in an mp3 can be off by a few frames: those are read
        # from their start and counted
        tidy = ["-af", f"aresample={sr},atrim=start_sample={int(round(start * sr))},asetpts=N/SR/TB"]
    cmd += ["-i", path, *tidy, "-t", f"{length:.6f}", "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "2",
            "-ar", str(sr), "-f", "f32le", "pipe:1"]
    res = (runner or features._governed)(cmd, 300)
    out = res.stdout or b""
    if res.returncode != 0 and not out:
        raise RuntimeError((res.stderr or b"").decode("utf-8", "replace")[-300:] or "ffmpeg failed")
    return np.frombuffer(out[: len(out) // 8 * 8], dtype="<f4").reshape(-1, 2)


def analyze(path: str, *, runner=None, to: str = "", save: str = "", rate: int = 44100, a_end: float = 0.0,
            a_cue: float = 0.0, b_cue: float = 0.0, longest: float = 12.0, keys_fit: bool = True,
            from_db: float = 0.0, to_db: float = 0.0, beats: bool = True,
            from_bpm: Optional[float] = None, to_bpm: Optional[float] = None) -> Dict[str, Any]:
    """from ``path`` into ``to``, written to ``save`` (flac)"""
    import soundfile as sf
    # whole seconds are a whole number of samples at every rate
    a_from = float(np.floor(max(0.0, a_end - LOOK_S)))
    b_from = float(np.floor(max(0.0, b_cue - 1.0)))
    a = _sound(path, rate, a_from, a_end - a_from, runner)
    b = _sound(to, rate, b_from, LOOK_S, runner)
    if a.shape[0] < (LEAD_S + MIN_FADE_S) * rate or b.shape[0] < 2 * MIN_FADE_S * rate:
        raise RuntimeError("one of the songs is too short")
    a_end = min(a_end, a_from + a.shape[0] / rate)
    out, about = make(a, a_from, b, b_from, rate, a_end=a_end, a_cue=a_cue, b_cue=b_cue, longest=longest,
                      keys_fit=keys_fit, from_gain=10 ** (from_db / 20), to_gain=10 ** (to_db / 20), beats=beats,
                      bpms=(from_bpm, to_bpm))
    # 16 bits, with the noise that keeps quiet sounds clean
    noise = np.random.default_rng(1)
    dither = (noise.random(out.shape, dtype=np.float32) - noise.random(out.shape, dtype=np.float32)) / 32768.0
    part = f"{save}.part"
    sf.write(part, np.clip(out + dither, -1.0, 1.0 - 1 / 32768), rate, format="FLAC", subtype="PCM_16")
    os.replace(part, save)
    return about


__all__ = ["VERSION", "Grid", "analyze", "follow", "grid_of", "make"]
