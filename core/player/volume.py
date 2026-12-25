"""the volume a stream is made at, for a player that can't set it itself.

a browser and the apps turn their own sound up and down. a roku can't: its
video node only mutes. so it asks for the sound at a volume (``?gain=130``,
percent of the file's own) and the conversion makes it so, the picture
copied as it was.

0 to 150, like the web player's slider. past 100 a limiter holds back the
moments that would go over full scale, where they'd crackle. turned down,
there is nothing to hold back.
"""

from __future__ import annotations

from typing import Any, List

FULL = 100
MAX = 150
# a little under full scale: an aac encoder's own rounding goes over what it's given
CEILING = 0.95


def clamp(percent: Any) -> int:
    """a volume somebody sent, 0 to MAX. nothing, or nonsense, is FULL"""
    try:
        value = int(percent)
    except (TypeError, ValueError, OverflowError):
        return FULL
    return max(0, min(MAX, value))


def filters(gain: int) -> List[str]:
    """ffmpeg's filters for that volume, none at FULL"""
    if gain == FULL:
        return []
    out = [f"volume={gain / 100:.2f}"]
    if gain > FULL:
        out.append(f"alimiter=limit={CEILING}:attack=5:release=100:level=0")
    return out
