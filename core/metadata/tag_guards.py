"""Tag guard rails: no placeholders (#2420), no invented dates (#2426),
Unicode NFC normalization, and duration/length mismatch checks (Phase 9).

Every guard here is pure, deterministic, and side-effect-free so tag writers,
enrichment pipelines, and repair jobs can share the exact same rules.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from core.matching.recording_length import SAME_RECORDING_MS
from core.text.release_folder import names_a_release

# Minimum plausible recorded music year (Edison phonograph 1877).
MIN_PLAUSIBLE_YEAR = 1877

# Placeholder strings that must never be written into core identity tags (#2420).
# Only strings that no real release has ever used. Short/symbolic names like
# "-" (Ed Sheeran), "?" (XXXTentacion), "Album" (Public Image Ltd), "Untitled"
# (Korn), "NA", and "None" are real release/artist/track names and must stay allowed.
# "Various Artists" is also allowed (valid compilation album_artist; #800 handles
# Various Artists over a real album_artist).
PLACEHOLDER_STRINGS = frozenset({
    "",
    "unknown",
    "unknown artist",
    "unknown album",
    "unknown track",
    "unknown title",
    "no artist",
    "no album",
    "no title",
})

_IDENTITY_FIELDS = frozenset({
    "artist",
    "album_artist",
    "albumartist",
    "artist_name",
    "track_artist",
    "album",
    "album_title",
    "title",
})

_DATE_FIELDS = frozenset({
    "date",
    "year",
    "release_date",
    "originaldate",
    "original_date",
    "originalyear",
})

_DATE_RE = re.compile(
    r"^(?P<y>\d{4})(?:-(?P<m>\d{2})(?:-(?P<d>\d{2}))?)?(?:[T ].*)?$"
)


def normalize_unicode_nfc(value: Any) -> Any:
    """Recursively normalize strings to Unicode NFC form.

    Turns macOS NFD decomposed sequences (e.g. ``e\\u0301``) into canonical
    precomposed NFC (``\\u00e9``) so tags sort, search, and round-trip cleanly
    across every player and OS.
    """
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, list):
        return [normalize_unicode_nfc(v) for v in value]
    if isinstance(value, tuple):
        return tuple(normalize_unicode_nfc(v) for v in value)
    return value


def is_placeholder_value(field: str, value: Any) -> bool:
    """True when ``value`` is a placeholder junk string for an identity tag (#2420)."""
    fname = str(field or "").strip().lower()
    if fname not in _IDENTITY_FIELDS:
        return False
    if value is None:
        return True
    if isinstance(value, (list, tuple)):
        if not value:
            return True
        return all(is_placeholder_value(fname, v) for v in value)
    text = normalize_unicode_nfc(str(value)).strip()
    stripped = text.strip("[]<>").strip().casefold()
    if stripped in PLACEHOLDER_STRINGS:
        return True
    # an album folder's name is no artist: never written over the file's own (#2930)
    return fname in ("artist", "album_artist", "albumartist") and names_a_release(text)


def is_valid_release_date(value: Any, *, max_year: Optional[int] = None) -> bool:
    """True if ``value`` is a real, non-invented release date (#2426).

    Rejects:
    - Year < 1877 (e.g. 0000, 0001, 1000) or > current_year + 1 (e.g. 2099, 9999)
    - Invalid calendar months (00, 13..99) or days (00, 32..99, Feb 30, etc.)
    - Non-date junk strings ("unknown", "none", "NaN")
    """
    if value is None:
        return False
    text = str(value).strip()
    if not text:
        return False
    m = _DATE_RE.match(text)
    if not m:
        return False
    year = int(m.group("y"))
    upper = max_year if max_year is not None else (datetime.date.today().year + 1)
    if year < MIN_PLAUSIBLE_YEAR or year > upper:
        return False
    if m.group("m") is not None:
        month = int(m.group("m"))
        if month < 1 or month > 12:
            return False
        if m.group("d") is not None:
            day = int(m.group("d"))
            try:
                datetime.date(year, month, day)
            except ValueError:
                return False
    return True


def date_precision(value: Any) -> int:
    """Return 3 for YYYY-MM-DD, 2 for YYYY-MM, 1 for YYYY, 0 for invalid/empty."""
    if not is_valid_release_date(value):
        return 0
    m = _DATE_RE.match(str(value).strip())
    if not m:
        return 0
    if m.group("d") is not None:
        return 3
    if m.group("m") is not None:
        return 2
    return 1


def should_keep_existing_date(existing: Any, candidate: Any) -> bool:
    """True when ``existing`` is a valid date with strictly higher precision for the
    same year than ``candidate`` (e.g. keeping '2014-09-19' over '2014')."""
    if not is_valid_release_date(existing):
        return False
    if not is_valid_release_date(candidate):
        return True
    e_str = str(existing).strip()
    c_str = str(candidate).strip()
    if e_str[:4] == c_str[:4] and date_precision(e_str) > date_precision(c_str):
        return True
    return False


def check_duration_match(
    file_duration_sec: Optional[float],
    expected_duration_sec: Optional[float],
    *,
    min_tolerance_sec: float = SAME_RECORDING_MS / 1000,
    relative_tolerance: float = 0.0,
) -> Dict[str, Any]:
    """Compare an audio file's actual length against candidate metadata duration.

    Returns ``{ok, diff_sec, tolerance_sec, reason}``. If either side is missing
    or <= 0, returns ``ok=True`` (nothing to reject on).
    """
    if (
        file_duration_sec is None
        or expected_duration_sec is None
        or file_duration_sec <= 0
        or expected_duration_sec <= 0
    ):
        return {"ok": True, "diff_sec": 0.0, "tolerance_sec": min_tolerance_sec, "reason": None}

    diff = abs(float(file_duration_sec) - float(expected_duration_sec))
    tol = max(float(min_tolerance_sec), float(expected_duration_sec) * float(relative_tolerance))
    if diff <= tol:
        return {"ok": True, "diff_sec": round(diff, 2), "tolerance_sec": round(tol, 2), "reason": None}
    return {
        "ok": False,
        "diff_sec": round(diff, 2),
        "tolerance_sec": round(tol, 2),
        "reason": (
            f"Duration mismatch: file is {file_duration_sec:.1f}s vs expected "
            f"{expected_duration_sec:.1f}s (diff {diff:.1f}s > tolerance {tol:.1f}s)"
        ),
    }


def sanitize_tag_fields(
    fields: Dict[str, Any],
    *,
    existing_tags: Optional[Dict[str, Any]] = None,
    file_duration_sec: Optional[float] = None,
    expected_duration_sec: Optional[float] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Apply all Phase 9 guard rails to a tag dict before writing.

    Returns ``(clean_fields, warnings)``:
    - NFC-normalizes every string / list of strings.
    - Drops placeholder identity values (#2420).
    - Drops invalid/invented release dates (#2426) and preserves higher-precision
      existing dates for the same year.
    - Checks duration mismatch and appends a warning (caller may abort on mismatch).
    """
    clean: Dict[str, Any] = {}
    warnings: List[str] = []
    existing = existing_tags or {}

    dur = check_duration_match(file_duration_sec, expected_duration_sec)
    if not dur["ok"] and dur["reason"]:
        warnings.append(dur["reason"])

    for key, raw_val in (fields or {}).items():
        val = normalize_unicode_nfc(raw_val)
        lname = str(key or "").strip().lower()
        if lname in _IDENTITY_FIELDS and is_placeholder_value(lname, val):
            warnings.append(f"Dropped placeholder value for {key}: {val!r}")
            continue
        if lname in _DATE_FIELDS:
            if not is_valid_release_date(val):
                warnings.append(f"Dropped invalid date for {key}: {val!r}")
                continue
            prev = existing.get(key) or existing.get("date") or existing.get("year")
            if prev and should_keep_existing_date(prev, val):
                warnings.append(f"Kept more precise existing date {prev!r} over {val!r}")
                continue
        clean[key] = val

    return clean, warnings


__all__ = [
    "MIN_PLAUSIBLE_YEAR",
    "PLACEHOLDER_STRINGS",
    "normalize_unicode_nfc",
    "is_placeholder_value",
    "is_valid_release_date",
    "date_precision",
    "should_keep_existing_date",
    "check_duration_match",
    "sanitize_tag_fields",
]
