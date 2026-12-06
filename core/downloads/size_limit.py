"""Optional pre-download music size-density guard. MB means 1,000,000 bytes.

Unknown sizes/durations cannot be checked and remain eligible. This is a
candidate filter, not a disk quota or a promise about post-processed output.
"""
import re
from math import isfinite

from utils.logging_config import get_logger

logger = get_logger("downloads.size_limit")


def positive_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if isfinite(number) and number > 0 else None


def configured_limit():
    from core.settings import config_manager
    return positive_number(config_manager.get('download_source.max_mb_per_minute', 0)) or 0


def exceeds_size_limit(size_bytes, duration_ms, limit):
    size = positive_number(size_bytes)
    duration = positive_number(duration_ms)
    cap = positive_number(limit)
    if size is None or duration is None or cap is None:
        return False
    return size / 1_000_000 > cap * (duration / 60_000)


# a single track claiming lossless below this can't be real audio: a stub, a
# truncated upload or a mislabelled file. whole releases use 400 kbit/s
# (core/quality/release_format.py); one quiet track (solo piano, mono) can
# dip toward that, so a lone file only gets the floor nothing real goes under.
LOSSLESS_TRACK_FLOOR_KBPS = 128.0

_SILENCE = re.compile(r'\bsilence\b', re.IGNORECASE)
_LOSSLESS = frozenset({'flac', 'alac', 'wav', 'aiff', 'aif', 'ape', 'wv', 'dsd', 'dsf'})
# sources whose size is a release's or an estimate, never one peer's file
_NOT_A_PEER_FILE = frozenset({'torrent', 'usenet', 'lidarr'})


def _is_peer_file(candidate) -> bool:
    from core.downloads.source_policy import STREAMING_SOURCE_NAMES
    name = str(getattr(candidate, 'username', '') or '')
    return bool(name) and name not in STREAMING_SOURCE_NAMES and name not in _NOT_A_PEER_FILE


def too_small_for_lossless(candidate, expected_duration_ms=None):
    """kbit/s when a soulseek file claims lossless but carries less than real
    lossless audio can, else None. no size, no length or not lossless: no
    opinion (fail open). the listing's own length wins over the song's."""
    if not _is_peer_file(candidate):
        return None
    # a real "[silence]" track (a hidden-track gap) compresses to almost
    # nothing: small is what it is
    if _SILENCE.search(str(getattr(candidate, 'filename', '') or '').replace('\\', '/').rsplit('/', 1)[-1]):
        return None
    fmt = str(getattr(candidate, 'quality', '') or '').strip().lower()
    if fmt not in _LOSSLESS:
        return None
    size = positive_number(getattr(candidate, 'size', None))
    duration = positive_number(getattr(candidate, 'duration', None)) or positive_number(expected_duration_ms)
    if size is None or duration is None:
        return None
    kbps = size * 8 / 1000 / (duration / 1000)
    return kbps if kbps < LOSSLESS_TRACK_FLOOR_KBPS else None


def size_reject_reason(candidate, *, expected_duration_ms=None, cap=None):
    """'too_large', 'too_small' or None for one candidate."""
    if getattr(candidate, 'username', '') in _NOT_A_PEER_FILE:
        return None  # whole-release sizes require an album duration
    if too_small_for_lossless(candidate, expected_duration_ms) is not None:
        return 'too_small'
    if cap:
        duration = positive_number(getattr(candidate, 'duration', None)) or expected_duration_ms
        if exceeds_size_limit(getattr(candidate, 'size', None), duration, cap):
            return 'too_large'
    return None


def filter_music_candidates(candidates, *, expected_duration_ms=None):
    """Preserve candidate order; never compare an album's size to one song.

    Drops files over the MB/min cap (when one is set) and soulseek files too
    small to be the lossless audio they claim (always)."""
    cap = configured_limit()
    kept = []
    for candidate in candidates:
        why = size_reject_reason(candidate, expected_duration_ms=expected_duration_ms, cap=cap)
        if why == 'too_large':
            logger.info("Skipping %s: advertised size exceeds %g MB/min",
                        getattr(candidate, 'filename', '?'), cap)
        elif why == 'too_small':
            logger.info("Skipping %s: claims lossless but its size is only %.0f kbit/s",
                        getattr(candidate, 'filename', '?'),
                        too_small_for_lossless(candidate, expected_duration_ms))
        else:
            kept.append(candidate)
    # nothing dropped: the caller's own list back, as before
    return candidates if len(kept) == len(candidates) else kept
