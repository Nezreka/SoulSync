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
# lossy silence-fraud floor: fake Soulseek peers serving generated silence
# compress to a few kbit/s even in MP3/AAC/Opus/Vorbis.
LOSSY_TRACK_FLOOR_KBPS = 12.0
# tracks shorter than 5 seconds can legitimately compress very tightly.
MIN_FLOOR_DURATION_MS = 5_000.0
# if this many files in a single peer album folder trip the silence-fraud
# floor, condemn the entire folder rather than cherry-picking survivors.
FOLDER_SILENCE_FRAUD_THRESHOLD = 2
# only files as long as a song speak against their folder. real albums hide a
# last song behind dozens of silent seconds-long tracks (Korn, Nine Inch Nails)
FOLDER_SILENCE_MIN_MS = 45_000.0

_SILENCE = re.compile(r'\bsilence\b', re.IGNORECASE)
_LOSSLESS = frozenset({'flac', 'alac', 'wav', 'aiff', 'aif', 'ape', 'wv', 'dsd', 'dsf'})
_LOSSY = frozenset({'mp3', 'm4a', 'aac', 'ogg', 'opus', 'wma', 'mp2', 'mpc'})
# sources whose size is a release's or an estimate, never one peer's file
_NOT_A_PEER_FILE = frozenset({'torrent', 'usenet', 'lidarr'})


def _is_peer_file(candidate) -> bool:
    from core.downloads.source_policy import STREAMING_SOURCE_NAMES
    name = str(getattr(candidate, 'username', '') or '')
    return bool(name) and name not in STREAMING_SOURCE_NAMES and name not in _NOT_A_PEER_FILE


def _candidate_format(candidate) -> str:
    fmt = str(getattr(candidate, 'quality', '') or '').strip().lower()
    if fmt:
        return fmt
    filename = str(getattr(candidate, 'filename', '') or '')
    if '.' in filename:
        return filename.rsplit('.', 1)[-1].strip().lower()
    return ''


def too_small_for_audio(candidate, expected_duration_ms=None):
    """kbit/s when a Soulseek peer file is too small to be real audio in its
    claimed container (lossless < 128 kbit/s, lossy < 12 kbit/s), else None.
    Fails open when size, duration, or format is unknown; exempts ``[silence]``
    tracks and clips shorter than 5 seconds."""
    if not _is_peer_file(candidate):
        return None
    if _SILENCE.search(str(getattr(candidate, 'filename', '') or '').replace('\\', '/').rsplit('/', 1)[-1]):
        return None
    fmt = _candidate_format(candidate)
    if fmt in _LOSSLESS:
        floor = LOSSLESS_TRACK_FLOOR_KBPS
    elif fmt in _LOSSY:
        floor = LOSSY_TRACK_FLOOR_KBPS
    else:
        return None
    size = positive_number(getattr(candidate, 'size', None))
    duration = positive_number(getattr(candidate, 'duration', None)) or positive_number(expected_duration_ms)
    if size is None or duration is None or duration < MIN_FLOOR_DURATION_MS:
        return None
    kbps = size * 8 / 1000 / (duration / 1000)
    return kbps if kbps < floor else None


def too_small_for_lossless(candidate, expected_duration_ms=None):
    """kbit/s when a soulseek file claims lossless but carries less than real
    lossless audio can, else None. Preserved for existing callers."""
    if _candidate_format(candidate) not in _LOSSLESS:
        return None
    return too_small_for_audio(candidate, expected_duration_ms=expected_duration_ms)


def is_silence_fraud_folder(candidates, *, threshold: int = FOLDER_SILENCE_FRAUD_THRESHOLD) -> bool:
    """Return True when a peer album folder contains enough silence-fraud files
    (>= ``threshold``) to condemn the entire folder."""
    if not candidates or threshold <= 0:
        return False
    hits = 0
    for candidate in candidates:
        if (positive_number(getattr(candidate, 'duration', None)) or 0) < FOLDER_SILENCE_MIN_MS:
            continue
        if too_small_for_audio(candidate) is not None:
            hits += 1
            if hits >= threshold:
                return True
    return False


def size_reject_reason(candidate, *, expected_duration_ms=None, cap=None):
    """'too_large', 'too_small' or None for one candidate."""
    if getattr(candidate, 'username', '') in _NOT_A_PEER_FILE:
        return None  # whole-release sizes require an album duration
    if too_small_for_audio(candidate, expected_duration_ms) is not None:
        return 'too_small'
    if cap:
        duration = positive_number(getattr(candidate, 'duration', None)) or expected_duration_ms
        if exceeds_size_limit(getattr(candidate, 'size', None), duration, cap):
            return 'too_large'
    return None


def filter_music_candidates(candidates, *, expected_duration_ms=None):
    """Preserve candidate order; never compare an album's size to one song.

    Drops files over the MB/min cap (when one is set) and soulseek files too
    small to be real audio in their claimed format (always)."""
    cap = configured_limit()
    kept = []
    for candidate in candidates:
        why = size_reject_reason(candidate, expected_duration_ms=expected_duration_ms, cap=cap)
        if why == 'too_large':
            logger.info("Skipping %s: advertised size exceeds %g MB/min",
                        getattr(candidate, 'filename', '?'), cap)
        elif why == 'too_small':
            logger.info("Skipping %s: advertised size is only %.1f kbit/s for %s",
                        getattr(candidate, 'filename', '?'),
                        too_small_for_audio(candidate, expected_duration_ms) or 0.0,
                        _candidate_format(candidate) or 'audio')
        else:
            kept.append(candidate)
    # nothing dropped: the caller's own list back, as before
    return candidates if len(kept) == len(candidates) else kept
