"""the volume a stream is made at, for a player that can't set it itself.

a browser and the apps turn their own sound up and down. a roku can't: its
video node only mutes. so it asks for the sound at a volume (``?gain=130``,
percent of the file's own) and the conversion makes it so, the picture
copied as it was.

0 to 150, like the web player's slider. past 100 a limiter holds back the
moments that would go over full scale, where they'd crackle. turned down,
there is nothing to hold back.

a roku can't change its sound in any other way either, so a song's equalizer
(``?eq=6,4,0,0,0``) and its even loudness (``?level=1``) are made here too.
"""

from __future__ import annotations

import math
from typing import Any, List, Sequence, Tuple

FULL = 100
MAX = 150
# a little under full scale: an aac encoder's own rounding goes over what it's given
CEILING = 0.95
# the equalizer the apps have: these five bands (Hz), each this far up or down (dB)
EQ_BANDS = (60, 230, 910, 3600, 14000)
EQ_MOST = 12.0
# the bands are about two octaves apart: that wide, a curve has no holes
_EQ_WIDTH = 1.9
# an even loudness never moves a song further than this (dB, core/loudness.LIMIT_DB)
LEVEL_MOST = 24.0


def clamp(percent: Any) -> int:
    """a volume somebody sent, 0 to MAX. nothing, or nonsense, is FULL"""
    try:
        value = int(percent)
    except (TypeError, ValueError, OverflowError):
        return FULL
    return max(0, min(MAX, value))


def curve(sent: Any) -> Tuple[float, ...]:
    """an equalizer somebody sent, "6,4,0,0,0": dB for each of EQ_BANDS. flat,
    or nonsense, is ()"""
    try:
        gains = tuple(float(part) for part in str(sent).split(","))
    except ValueError:
        return ()
    if len(gains) != len(EQ_BANDS) or not all(math.isfinite(g) for g in gains):
        return ()
    gains = tuple(round(max(-EQ_MOST, min(EQ_MOST, g)), 1) for g in gains)
    return gains if any(gains) else ()


def level(sent: Any) -> float:
    """how far a song is moved for an even loudness (dB). nonsense is not at all"""
    try:
        db = float(sent)
    except (TypeError, ValueError):
        return 0.0
    return round(max(-LEVEL_MOST, min(LEVEL_MOST, db)), 2) if math.isfinite(db) else 0.0


def filters(gain: int, eq: Sequence[float] = (), level: float = 0.0) -> List[str]:
    """ffmpeg's filters for that volume, curve and level, none when all three
    are the file's own"""
    out = []
    boost = max([0.0, *eq])
    if boost:
        # what a band goes up, everything goes down first, like the web
        # player's equalizer: nothing is driven over full scale
        out.append(f"volume=-{boost:.1f}dB")
    out += [f"equalizer=f={hz}:t=o:w={_EQ_WIDTH}:g={g:.1f}" for hz, g in zip(EQ_BANDS, eq, strict=False) if g]
    if level:
        out.append(f"volume={level:g}dB")
    if gain != FULL:
        out.append(f"volume={gain / 100:.2f}")
    if gain > FULL or level > 0:
        out.append(f"alimiter=limit={CEILING}:attack=5:release=100:level=0")
    return out
