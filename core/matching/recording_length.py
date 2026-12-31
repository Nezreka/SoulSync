"""Are two lengths one recording's? The one rule, with the one value.

The same recording is a second or two longer or shorter from one source to the
next: other silence at the ends, whole seconds here and milliseconds there. The
single, the album cut and the extended one of a song are further apart than
that, and often the length is all that tells them apart. Of 5265 matches with
the very isrc of the file, 98.5% are within three seconds of it.

Every place that asks whether something is a certain recording asks here:
the matches of all sources, AcoustID, what a refresh writes, the wishlist and
playlists, duplicates in the library. A length nobody knows says nothing.

Not asked here is how much a file may be off before it is thrown away or
replaced (``core/imports/file_integrity``, ``album_matching``, the bundle and
album upgrade checks). A complete download that ends on more silence than the
store's is still a good file.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

import math
from typing import Any, Optional

#: the most two copies of one recording are apart
SAME_RECORDING_MS = 3_000


def _ms(value: Any) -> float:
    """0 for what is no length"""
    try:
        length = 0.0 if isinstance(value, bool) else float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return length if length > 0 and math.isfinite(length) else 0.0


def same_length(one_ms: Any, other_ms: Any) -> Optional[bool]:
    """None when either side doesn't know its length"""
    one, other = _ms(one_ms), _ms(other_ms)
    return abs(one - other) <= SAME_RECORDING_MS if one and other else None


def durations_compatible(one_ms: Any, other_ms: Any) -> bool:
    """nothing speaks against it: as long as each other, or one side unknown"""
    return same_length(one_ms, other_ms) is not False


__all__ = ["SAME_RECORDING_MS", "durations_compatible", "same_length"]
