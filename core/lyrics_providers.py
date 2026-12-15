"""Multi-source lyrics resolver with ISRC-first & ±2s duration matching, caching,
and per-provider rate limiting (Wave 1: best-in-class lyrics).

Sources (each switchable and reorderable in Settings):
- ``lrclib``: LRCLIB (existing shared throttled client, #1879)
- ``paxsenix``: Apple Music & QQ word-by-word lyrics
- ``lyricsplus``: multi-backend word-by-word & TTML lyrics
- ``betterlyrics``: TTML word-by-word lyrics
- ``lrcred``: synced LRC & word-synced lyrics
- ``netease``: NetEase Cloud Music (YRC word-sync, LRC, and bilingual translations)
- ``musixmatch``: Musixmatch anonymous token matcher (graceful fallback when unavailable)

Whisper (#2427) stays the last resort in the caller after online sources miss.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import requests

from core import lyrics_enhanced as LE
from utils.logging_config import get_logger

logger = get_logger("lyrics_providers")

PROVIDER_IDS: Tuple[str, ...] = (
    "lrclib",
    "paxsenix",
    "lyricsplus",
    "betterlyrics",
    "lrcred",
    "netease",
    "musixmatch",
)

WORD_SYNC_PROVIDERS = frozenset({"paxsenix", "lyricsplus", "betterlyrics", "lrcred", "netease"})

PROVIDER_LABELS: Dict[str, str] = {
    "lrclib": "LRCLIB",
    "paxsenix": "Paxsenix (Apple Music / QQ)",
    "lyricsplus": "LyricsPlus",
    "betterlyrics": "BetterLyrics",
    "lrcred": "lrc.red",
    "netease": "NetEase Cloud Music",
    "musixmatch": "Musixmatch",
}

DEFAULT_PROVIDER_ORDER: List[str] = list(PROVIDER_IDS)
DEFAULT_PROVIDER_ENABLED: Dict[str, bool] = {
    "lrclib": True,
    "paxsenix": False,
    "lyricsplus": False,
    "betterlyrics": False,
    "lrcred": False,
    "netease": False,
    "musixmatch": False,
}

DURATION_TOLERANCE_SECONDS = 2.0
PROVIDER_TIMEOUT = (3.0, 6.0)
CACHE_HIT_TTL_SECONDS = 30 * 86400
CACHE_MISS_TTL_SECONDS = 24 * 3600
USER_AGENT = "SoulSync/1.0 (https://github.com/Nezreka/SoulSync)"

_SYNC_RANK = {"none": 0, "plain": 1, "line": 2, "word": 3}

LIB2_LYRICS_CACHE_DDL = """
CREATE TABLE IF NOT EXISTS lib2_lyrics_cache (
    cache_key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    sync_type TEXT NOT NULL DEFAULT 'none',
    synced TEXT,
    enhanced TEXT,
    plain TEXT,
    duration_seconds REAL,
    isrc TEXT,
    matched_by TEXT,
    expires_at REAL NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


@dataclass
class LyricsCandidate:
    source: str
    synced: Optional[str] = None
    enhanced: Optional[str] = None
    plain: Optional[str] = None
    sync_type: str = "none"  # 'word' | 'line' | 'plain' | 'none'
    duration_seconds: Optional[float] = None
    isrc: Optional[str] = None
    matched_by: str = "search"  # 'isrc' | 'exact' | 'search'

    def rank(self) -> int:
        return _SYNC_RANK.get(self.sync_type, 0)


@dataclass
class ProviderOutcome:
    status: str  # 'found' | 'absent' | 'unknown'
    candidate: Optional[LyricsCandidate] = None
    reason: str = ""
    error_kind: str = ""
    retry_after: Optional[float] = None


@dataclass
class MultiSourceResult:
    status: str  # 'found' | 'absent' | 'unknown'
    candidate: Optional[LyricsCandidate] = None
    reason: str = ""
    retryable: bool = False
    tried: Tuple[str, ...] = ()
    from_cache: bool = False


class _ProviderLimiter:
    """Thread-safe per-provider pacing window + 429/5xx cooldown."""

    def __init__(self, max_per_minute: int = 30) -> None:
        self.max_per_minute = max(1, int(max_per_minute))
        self._lock = threading.Lock()
        self._hits: List[float] = []
        self._cooldown_until: float = 0.0

    def allow(self) -> Tuple[bool, float]:
        now = time.monotonic()
        with self._lock:
            if now < self._cooldown_until:
                return False, self._cooldown_until - now
            cutoff = now - 60.0
            self._hits = [t for t in self._hits if t > cutoff]
            if len(self._hits) >= self.max_per_minute:
                return False, max(0.1, (self._hits[0] + 60.0) - now)
            self._hits.append(now)
            return True, 0.0

    def note_backoff(self, seconds: float) -> None:
        with self._lock:
            until = time.monotonic() + max(1.0, min(float(seconds), 120.0))
            if until > self._cooldown_until:
                self._cooldown_until = until

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._cooldown_until = 0.0


_LIMITERS: Dict[str, _ProviderLimiter] = {
    "paxsenix": _ProviderLimiter(25),
    "lyricsplus": _ProviderLimiter(30),
    "betterlyrics": _ProviderLimiter(25),
    "lrcred": _ProviderLimiter(30),
    "netease": _ProviderLimiter(20),
    "musixmatch": _ProviderLimiter(15),
}

_MEM_CACHE_LOCK = threading.Lock()
_MEM_CACHE: "OrderedDict[str, Tuple[float, MultiSourceResult]]" = OrderedDict()
_MEM_CACHE_MAX = 512

_MM_TOKEN_LOCK = threading.Lock()
_MM_TOKEN: Optional[str] = None
_MM_TOKEN_EXPIRES: float = 0.0


def reset_provider_state() -> None:
    """Reset in-memory limiters, cache, and Musixmatch token (for tests)."""
    global _MM_TOKEN, _MM_TOKEN_EXPIRES
    for lim in _LIMITERS.values():
        lim.reset()
    with _MEM_CACHE_LOCK:
        _MEM_CACHE.clear()
    with _MM_TOKEN_LOCK:
        _MM_TOKEN = None
        _MM_TOKEN_EXPIRES = 0.0


def normalize_isrc(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9]", "", str(raw)).upper()
    return cleaned if len(cleaned) == 12 else None


def isrc_matches(expected: Optional[str], candidate: Optional[str]) -> bool:
    e = normalize_isrc(expected)
    c = normalize_isrc(candidate)
    return bool(e and c and e == c)


def duration_matches(
    expected_seconds: Optional[float],
    candidate_seconds: Optional[float],
    tolerance: float = DURATION_TOLERANCE_SECONDS,
) -> bool:
    """True when either side is unknown, or both are within ``±tolerance`` seconds (default 2s)."""
    if expected_seconds is None or candidate_seconds is None:
        return True
    try:
        exp = float(expected_seconds)
        cand = float(candidate_seconds)
    except (TypeError, ValueError):
        return True
    if exp <= 0 or cand <= 0:
        return True
    return abs(exp - cand) <= float(tolerance)


def get_lyrics_source_config(config_manager: Any = None) -> Dict[str, Any]:
    """Read normalized provider order, enabled flags, and ``prefer_word_synced``.

    Kept independent of ``metadata_enhancement.lrclib_enabled`` (which controls
    writing .lrc files after downloads) so turning off post-download .lrc
    generation does not disable LRCLIB in the player's online chain.
    """
    raw = None
    if config_manager is not None:
        try:
            raw = config_manager.get("metadata_enhancement.lyrics_sources", None)
        except Exception:  # noqa: BLE001
            raw = None

    order: List[str] = []
    enabled: Dict[str, bool] = dict(DEFAULT_PROVIDER_ENABLED)
    prefer_word_synced = True

    if isinstance(raw, dict):
        if isinstance(raw.get("order"), list):
            for pid in raw["order"]:
                if isinstance(pid, str) and pid in PROVIDER_IDS and pid not in order:
                    order.append(pid)
        if isinstance(raw.get("enabled"), dict):
            for pid in PROVIDER_IDS:
                if pid in raw["enabled"]:
                    enabled[pid] = bool(raw["enabled"][pid])
        if "prefer_word_synced" in raw:
            prefer_word_synced = bool(raw["prefer_word_synced"])

    for pid in DEFAULT_PROVIDER_ORDER:
        if pid not in order:
            order.append(pid)

    return {
        "order": order,
        "enabled": enabled,
        "prefer_word_synced": prefer_word_synced,
    }


def _make_cache_key(
    title: str,
    artist: str,
    album: Optional[str],
    duration_seconds: Optional[float],
    isrc: Optional[str],
    provider_id: str,
) -> str:
    norm_isrc = normalize_isrc(isrc) or ""
    dur_bucket = str(int(round(float(duration_seconds)))) if duration_seconds else ""
    parts = "|".join([
        provider_id.lower(),
        norm_isrc,
        (artist or "").strip().lower(),
        (title or "").strip().lower(),
        (album or "").strip().lower() if not norm_isrc else "",
        dur_bucket,
    ])
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()[:32]


def ensure_lyrics_cache_schema(conn: Any) -> None:
    if conn is None:
        return
    try:
        conn.execute(LIB2_LYRICS_CACHE_DDL)
    except Exception as exc:  # noqa: BLE001
        logger.debug("lyrics cache schema init skipped: %s", exc)


def _read_db_cache(conn: Any, cache_key: str) -> Optional[ProviderOutcome]:
    if conn is None:
        return None
    try:
        has = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_lyrics_cache'"
        ).fetchone()
        if not has:
            return None
        row = conn.execute(
            "SELECT source, status, sync_type, synced, enhanced, plain, duration_seconds, "
            "isrc, matched_by, expires_at FROM lib2_lyrics_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if not row:
            return None
        if float(row[9] or 0) < time.time():
            return None
        status = str(row[1])
        if status == "found":
            return ProviderOutcome(
                status="found",
                candidate=LyricsCandidate(
                    source=str(row[0]),
                    sync_type=str(row[2] or "plain"),
                    synced=row[3],
                    enhanced=row[4],
                    plain=row[5],
                    duration_seconds=row[6],
                    isrc=row[7],
                    matched_by=str(row[8] or "cache"),
                ),
            )
        if status == "absent":
            return ProviderOutcome(status="absent", error_kind="not_found", reason="cached miss")
    except Exception as exc:  # noqa: BLE001
        logger.debug("lyrics cache read skipped: %s", exc)
    return None


def _write_db_cache(conn: Any, cache_key: str, source: str, outcome: ProviderOutcome) -> None:
    """Cache definitive hits (30d) and definitive misses (24h). Never cache transient errors."""
    if conn is None or outcome.status not in ("found", "absent"):
        return
    try:
        ensure_lyrics_cache_schema(conn)
        now = time.time()
        if outcome.status == "found" and outcome.candidate is not None:
            c = outcome.candidate
            conn.execute(
                """
                INSERT INTO lib2_lyrics_cache
                    (cache_key, source, status, sync_type, synced, enhanced, plain,
                     duration_seconds, isrc, matched_by, expires_at, updated_at)
                VALUES (?, ?, 'found', ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(cache_key) DO UPDATE SET
                    status = 'found',
                    sync_type = excluded.sync_type,
                    synced = excluded.synced,
                    enhanced = excluded.enhanced,
                    plain = excluded.plain,
                    duration_seconds = excluded.duration_seconds,
                    isrc = excluded.isrc,
                    matched_by = excluded.matched_by,
                    expires_at = excluded.expires_at,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    cache_key,
                    source,
                    c.sync_type,
                    c.synced,
                    c.enhanced,
                    c.plain,
                    c.duration_seconds,
                    c.isrc,
                    c.matched_by,
                    now + CACHE_HIT_TTL_SECONDS,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO lib2_lyrics_cache
                    (cache_key, source, status, sync_type, expires_at, updated_at)
                VALUES (?, ?, 'absent', 'none', ?, CURRENT_TIMESTAMP)
                ON CONFLICT(cache_key) DO UPDATE SET
                    status = 'absent',
                    expires_at = excluded.expires_at,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (cache_key, source, now + CACHE_MISS_TTL_SECONDS),
            )
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        logger.debug("lyrics cache write skipped: %s", exc)


def _classify_http(source: str, resp: requests.Response) -> Optional[ProviderOutcome]:
    code = int(getattr(resp, "status_code", 0) or 0)
    if 200 <= code < 300:
        return None
    if code == 404:
        return ProviderOutcome("absent", error_kind="not_found", reason=f"{source} has no lyrics")
    if code == 429:
        ra = resp.headers.get("Retry-After")
        wait_s = 30.0
        try:
            if ra is not None:
                wait_s = max(5.0, float(ra))
        except ValueError:
            wait_s = 30.0
        if source in _LIMITERS:
            _LIMITERS[source].note_backoff(wait_s)
        return ProviderOutcome(
            "unknown",
            error_kind="rate_limited",
            retry_after=wait_s,
            reason=f"{source} rate-limited (429)",
        )
    if 500 <= code < 600:
        if source in _LIMITERS:
            _LIMITERS[source].note_backoff(10.0)
        return ProviderOutcome("unknown", error_kind="server", reason=f"{source} server error ({code})")
    return ProviderOutcome("unknown", error_kind="permanent", reason=f"{source} rejected request ({code})")


def _build_candidate(
    source: str,
    *,
    synced: Optional[str] = None,
    enhanced: Optional[str] = None,
    plain: Optional[str] = None,
    duration_seconds: Optional[float] = None,
    isrc: Optional[str] = None,
    matched_by: str = "search",
) -> Optional[LyricsCandidate]:
    enh = (enhanced or "").strip() or None
    syn = (synced or "").strip() or None
    pln = (plain or "").strip() or None

    if syn and LE.is_enhanced_lrc(syn) and not enh:
        enh = syn
        syn = LE.enhanced_to_line_lrc(enh)
    if enh and not syn:
        syn = LE.enhanced_to_line_lrc(enh)
    if (enh or syn) and not pln:
        pln = LE.lrc_to_plain(syn or enh)

    if enh and LE.is_enhanced_lrc(enh):
        sync_type = "word"
    elif syn and LE.is_synced_lrc(syn):
        sync_type = "line"
    elif pln:
        sync_type = "plain"
    else:
        return None

    return LyricsCandidate(
        source=source,
        synced=syn,
        enhanced=enh,
        plain=pln,
        sync_type=sync_type,
        duration_seconds=duration_seconds,
        isrc=normalize_isrc(isrc),
        matched_by=matched_by,
    )


def _http_get(
    source: str,
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    session: Optional[requests.Session] = None,
    max_wait_seconds: Optional[float] = None,
) -> Tuple[Optional[requests.Response], Optional[ProviderOutcome]]:
    if max_wait_seconds is not None and max_wait_seconds <= 0.05:
        return None, ProviderOutcome("unknown", error_kind="timeout", reason=f"{source} deadline exceeded")
    lim = _LIMITERS.get(source)
    if lim is not None:
        ok, wait_s = lim.allow()
        if not ok:
            return None, ProviderOutcome(
                "unknown",
                error_kind="rate_limited",
                retry_after=wait_s,
                reason=f"{source} busy (cooldown {int(wait_s)}s)",
            )
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json, text/plain, application/xml"}
    if headers:
        hdrs.update(headers)
    timeout: Tuple[float, float] = PROVIDER_TIMEOUT
    if max_wait_seconds is not None:
        rem = max(0.1, float(max_wait_seconds))
        timeout = (min(PROVIDER_TIMEOUT[0], rem), min(PROVIDER_TIMEOUT[1], rem))
    getter = session.get if session is not None else requests.get
    try:
        resp = getter(url, params=params, headers=hdrs, timeout=timeout)
    except requests.exceptions.Timeout:
        return None, ProviderOutcome("unknown", error_kind="timeout", reason=f"{source} timed out")
    except requests.exceptions.RequestException:
        return None, ProviderOutcome("unknown", error_kind="network", reason=f"{source} unreachable")
    err = _classify_http(source, resp)
    if err is not None:
        return None, err
    return resp, None


# ── Individual provider adapters ────────────────────────────────────────────


def _fetch_lrclib(
    title: str,
    artist: str,
    album: Optional[str],
    duration_seconds: Optional[float],
    isrc: Optional[str],
    session: Optional[requests.Session],
    max_wait_seconds: Optional[float],
) -> ProviderOutcome:
    del isrc, session
    from core.lyrics_client import lyrics_client as _lc

    if getattr(_lc, "api", None) is None:
        return ProviderOutcome("unknown", error_kind="unavailable", reason="LRCLIB unavailable")

    dur_int = int(round(duration_seconds)) if duration_seconds else None
    fetch = _lc.lookup_remote_lyrics(
        track_name=title,
        artist_name=artist,
        album_name=album,
        duration_seconds=dur_int,
        max_wait_seconds=max_wait_seconds,
    )
    if fetch is None:
        return ProviderOutcome("unknown", error_kind="unavailable", reason="LRCLIB unavailable")
    if fetch.status == "unknown":
        return ProviderOutcome(
            "unknown",
            error_kind=fetch.error_kind or "unknown",
            reason=fetch.reason or "LRCLIB lookup failed",
            retry_after=fetch.retry_after,
        )
    if fetch.status != "found" or fetch.data is None:
        return ProviderOutcome("absent", error_kind="not_found", reason="LRCLIB has no lyrics")

    cand_dur = getattr(fetch.data, "duration", None)
    if not duration_matches(duration_seconds, cand_dur):
        return ProviderOutcome(
            "absent",
            error_kind="duration_mismatch",
            reason="LRCLIB match duration outside ±2s tolerance",
        )

    cand = _build_candidate(
        "lrclib",
        synced=getattr(fetch.data, "synced_lyrics", None),
        plain=getattr(fetch.data, "plain_lyrics", None),
        duration_seconds=float(cand_dur) if cand_dur is not None else duration_seconds,
        matched_by="exact" if (dur_int and album) else "search",
    )
    if cand is None:
        return ProviderOutcome("absent", error_kind="not_found", reason="LRCLIB record empty")
    return ProviderOutcome("found", candidate=cand)


def _parse_paxsenix_payload(
    payload: Any,
    *,
    expected_duration: Optional[float],
    expected_isrc: Optional[str],
    matched_by: str,
) -> ProviderOutcome:
    if not isinstance(payload, dict):
        return ProviderOutcome("absent", error_kind="not_found")
    cand_dur = payload.get("duration") or payload.get("durationMs")
    if cand_dur is not None:
        try:
            cand_dur_s = float(cand_dur)
            if cand_dur_s > 10000:
                cand_dur_s /= 1000.0
        except (TypeError, ValueError):
            cand_dur_s = None
    else:
        cand_dur_s = None
    cand_isrc = payload.get("isrc")
    if not isrc_matches(expected_isrc, cand_isrc) and not duration_matches(expected_duration, cand_dur_s):
        return ProviderOutcome("absent", error_kind="duration_mismatch")

    enhanced = None
    synced = None
    plain = None
    ttml = payload.get("ttml") or payload.get("ttmlContent")
    if isinstance(ttml, str) and "<tt" in ttml:
        enhanced, synced, plain = LE.ttml_to_enhanced_lrc(ttml)
    if not enhanced and isinstance(payload.get("content"), list):
        enhanced, synced, plain = LE.word_sync_json_to_enhanced_lrc(payload["content"])
    if not synced and isinstance(payload.get("lrc"), str):
        synced = payload["lrc"]
    if not synced and isinstance(payload.get("elrc"), str):
        enhanced = payload["elrc"]
    if not plain and isinstance(payload.get("plain"), str):
        plain = payload["plain"]

    cand = _build_candidate(
        "paxsenix",
        synced=synced,
        enhanced=enhanced,
        plain=plain,
        duration_seconds=cand_dur_s,
        isrc=cand_isrc,
        matched_by="isrc" if isrc_matches(expected_isrc, cand_isrc) else matched_by,
    )
    if cand is None:
        return ProviderOutcome("absent", error_kind="not_found")
    return ProviderOutcome("found", candidate=cand)


def _fetch_paxsenix(
    title: str,
    artist: str,
    album: Optional[str],
    duration_seconds: Optional[float],
    isrc: Optional[str],
    session: Optional[requests.Session],
    max_wait_seconds: Optional[float],
) -> ProviderOutcome:
    deadline = (time.monotonic() + float(max_wait_seconds)) if max_wait_seconds is not None else None
    norm_isrc = normalize_isrc(isrc)
    query = norm_isrc if norm_isrc else f"{artist} {title}".strip()
    resp, err = _http_get(
        "paxsenix",
        "https://lyrics.paxsenix.org/apple-music/search",
        params={"q": query},
        session=session,
        max_wait_seconds=max_wait_seconds,
    )
    if err is not None:
        return err
    try:
        items = resp.json()
    except ValueError:
        return ProviderOutcome("absent", error_kind="not_found")
    if isinstance(items, dict):
        items = items.get("results") or items.get("data") or []
    if not isinstance(items, list) or not items:
        return ProviderOutcome("absent", error_kind="not_found")

    chosen = None
    matched_by = "search"
    for item in items:
        if not isinstance(item, dict):
            continue
        if norm_isrc and isrc_matches(norm_isrc, item.get("isrc")):
            chosen = item
            matched_by = "isrc"
            break
    if chosen is None:
        for item in items:
            if not isinstance(item, dict):
                continue
            d = item.get("duration") or item.get("durationMs")
            ds = (float(d) / 1000.0 if float(d) > 10000 else float(d)) if d is not None else None
            if duration_matches(duration_seconds, ds):
                chosen = item
                matched_by = "exact" if album and (item.get("albumName") or "").lower() == album.lower() else "search"
                break
    if chosen is None or not chosen.get("id"):
        return ProviderOutcome("absent", error_kind="not_found")

    lresp, lerr = _http_get(
        "paxsenix",
        "https://lyrics.paxsenix.org/apple-music/lyrics",
        params={"id": str(chosen["id"])},
        session=session,
        max_wait_seconds=(deadline - time.monotonic()) if deadline is not None else None,
    )
    if lerr is not None:
        return lerr
    try:
        payload = lresp.json()
    except ValueError:
        return ProviderOutcome("absent", error_kind="not_found")
    return _parse_paxsenix_payload(
        payload,
        expected_duration=duration_seconds,
        expected_isrc=norm_isrc,
        matched_by=matched_by,
    )


def _fetch_lyricsplus(
    title: str,
    artist: str,
    album: Optional[str],
    duration_seconds: Optional[float],
    isrc: Optional[str],
    session: Optional[requests.Session],
    max_wait_seconds: Optional[float],
) -> ProviderOutcome:
    norm_isrc = normalize_isrc(isrc)
    params: Dict[str, Any] = {"title": title, "artist": artist}
    if album:
        params["album"] = album
    if duration_seconds:
        params["duration"] = int(round(duration_seconds))
    if norm_isrc:
        params["isrc"] = norm_isrc

    resp, err = _http_get(
        "lyricsplus",
        "https://lyricsplus.prjktla.workers.dev/v2/lyrics/get",
        params=params,
        session=session,
        max_wait_seconds=max_wait_seconds,
    )
    if err is not None:
        return err
    try:
        data = resp.json()
    except ValueError:
        return ProviderOutcome("absent", error_kind="not_found")
    if not isinstance(data, dict):
        return ProviderOutcome("absent", error_kind="not_found")

    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    cand_dur = meta.get("duration") or data.get("duration")
    cand_dur_s: Optional[float] = None
    if cand_dur is not None:
        try:
            v = float(cand_dur)
            cand_dur_s = v / 1000.0 if v > 10000 else v
        except (TypeError, ValueError):
            cand_dur_s = None
    cand_isrc = meta.get("isrc") or data.get("isrc")
    if not isrc_matches(norm_isrc, cand_isrc) and not duration_matches(duration_seconds, cand_dur_s):
        return ProviderOutcome("absent", error_kind="duration_mismatch")

    enhanced = None
    synced = None
    plain = None
    if isinstance(data.get("ttml"), str) and "<tt" in data["ttml"]:
        enhanced, synced, plain = LE.ttml_to_enhanced_lrc(data["ttml"])
    if not enhanced and isinstance(data.get("lyrics"), list):
        enhanced, synced, plain = LE.word_sync_json_to_enhanced_lrc(data["lyrics"])
    if not synced and isinstance(data.get("syncedLyrics"), str):
        synced = data["syncedLyrics"]
    if not plain and isinstance(data.get("plainLyrics"), str):
        plain = data["plainLyrics"]

    cand = _build_candidate(
        "lyricsplus",
        synced=synced,
        enhanced=enhanced,
        plain=plain,
        duration_seconds=cand_dur_s,
        isrc=cand_isrc,
        matched_by="isrc" if isrc_matches(norm_isrc, cand_isrc) else "exact",
    )
    if cand is None:
        return ProviderOutcome("absent", error_kind="not_found")
    return ProviderOutcome("found", candidate=cand)


def _fetch_betterlyrics(
    title: str,
    artist: str,
    album: Optional[str],
    duration_seconds: Optional[float],
    isrc: Optional[str],
    session: Optional[requests.Session],
    max_wait_seconds: Optional[float],
) -> ProviderOutcome:
    norm_isrc = normalize_isrc(isrc)
    params: Dict[str, Any] = {"s": title, "a": artist}
    if album:
        params["al"] = album
    if duration_seconds:
        params["d"] = int(round(duration_seconds))
    if norm_isrc:
        params["isrc"] = norm_isrc

    resp, err = _http_get(
        "betterlyrics",
        "https://lyrics-api.boidu.dev/getLyrics",
        params=params,
        session=session,
        max_wait_seconds=max_wait_seconds,
    )
    if err is not None:
        return err
    try:
        data = resp.json()
    except ValueError:
        return ProviderOutcome("absent", error_kind="not_found")
    if not isinstance(data, dict):
        return ProviderOutcome("absent", error_kind="not_found")

    ttml = data.get("ttml")
    enhanced, synced, plain = (
        LE.ttml_to_enhanced_lrc(ttml) if isinstance(ttml, str) else (None, None, None)
    )
    if not synced and isinstance(data.get("syncedLyrics"), str):
        synced = data["syncedLyrics"]
    if not plain and isinstance(data.get("plainLyrics"), str):
        plain = data["plainLyrics"]

    cand = _build_candidate(
        "betterlyrics",
        synced=synced,
        enhanced=enhanced,
        plain=plain,
        duration_seconds=duration_seconds,
        isrc=data.get("isrc"),
        matched_by="isrc" if isrc_matches(norm_isrc, data.get("isrc")) else "exact",
    )
    if cand is None:
        return ProviderOutcome("absent", error_kind="not_found")
    return ProviderOutcome("found", candidate=cand)


def _fetch_lrcred(
    title: str,
    artist: str,
    album: Optional[str],
    duration_seconds: Optional[float],
    isrc: Optional[str],
    session: Optional[requests.Session],
    max_wait_seconds: Optional[float],
) -> ProviderOutcome:
    norm_isrc = normalize_isrc(isrc)
    params: Dict[str, Any] = {"title": title, "artist": artist}
    if album:
        params["album"] = album
    if duration_seconds:
        params["duration"] = int(round(duration_seconds))
    if norm_isrc:
        params["isrc"] = norm_isrc

    resp, err = _http_get(
        "lrcred",
        "https://lrc.red/api/lyrics",
        params=params,
        session=session,
        max_wait_seconds=max_wait_seconds,
    )
    if err is not None:
        return err
    try:
        data = resp.json()
    except ValueError:
        text_body = (resp.text or "").strip()
        if not text_body:
            return ProviderOutcome("absent", error_kind="not_found")
        cand = _build_candidate("lrcred", synced=text_body if LE.is_synced_lrc(text_body) else None, plain=text_body)
        return ProviderOutcome("found", candidate=cand) if cand else ProviderOutcome("absent", error_kind="not_found")

    if isinstance(data, list):
        matched = None
        for row in data:
            if not isinstance(row, dict):
                continue
            if norm_isrc and isrc_matches(norm_isrc, row.get("isrc")):
                matched = row
                break
            if duration_matches(duration_seconds, row.get("duration")):
                matched = row
                break
        data = matched
    if not isinstance(data, dict):
        return ProviderOutcome("absent", error_kind="not_found")

    cand_dur = data.get("duration")
    if not isrc_matches(norm_isrc, data.get("isrc")) and not duration_matches(duration_seconds, cand_dur):
        return ProviderOutcome("absent", error_kind="duration_mismatch")

    cand = _build_candidate(
        "lrcred",
        synced=data.get("syncedLyrics") or data.get("lrc"),
        enhanced=data.get("enhancedLyrics") or data.get("elrc"),
        plain=data.get("plainLyrics") or data.get("plain"),
        duration_seconds=float(cand_dur) if cand_dur is not None else duration_seconds,
        isrc=data.get("isrc"),
        matched_by="isrc" if isrc_matches(norm_isrc, data.get("isrc")) else "exact",
    )
    if cand is None:
        return ProviderOutcome("absent", error_kind="not_found")
    return ProviderOutcome("found", candidate=cand)


def _fetch_netease(
    title: str,
    artist: str,
    album: Optional[str],
    duration_seconds: Optional[float],
    isrc: Optional[str],
    session: Optional[requests.Session],
    max_wait_seconds: Optional[float],
) -> ProviderOutcome:
    del album, isrc
    deadline = (time.monotonic() + float(max_wait_seconds)) if max_wait_seconds is not None else None
    resp, err = _http_get(
        "netease",
        "https://music.163.com/api/search/get/web",
        params={"s": f"{artist} {title}".strip(), "type": 1, "limit": 8},
        headers={"Referer": "https://music.163.com/"},
        session=session,
        max_wait_seconds=max_wait_seconds,
    )
    if err is not None:
        return err
    try:
        payload = resp.json()
    except ValueError:
        return ProviderOutcome("absent", error_kind="not_found")
    # outside China the API answers 200 with "result" as an encrypted string,
    # not {"songs": [...]}: a miss (cached like one), not a crash (#2756)
    result = payload.get("result") if isinstance(payload, dict) else None
    songs = (result.get("songs") or []) if isinstance(result, dict) else []
    if not isinstance(songs, list) or not songs:
        return ProviderOutcome("absent", error_kind="not_found")

    chosen = None
    for song in songs:
        if not isinstance(song, dict):
            continue
        dur_ms = song.get("duration") or song.get("dt")
        cand_dur = float(dur_ms) / 1000.0 if dur_ms else None
        if duration_matches(duration_seconds, cand_dur):
            chosen = song
            break
    if chosen is None or not chosen.get("id"):
        return ProviderOutcome("absent", error_kind="not_found")

    lresp, lerr = _http_get(
        "netease",
        "https://music.163.com/api/song/lyric",
        params={"id": chosen["id"], "lv": 1, "tv": 1, "yv": 1},
        headers={"Referer": "https://music.163.com/"},
        session=session,
        max_wait_seconds=(deadline - time.monotonic()) if deadline is not None else None,
    )
    if lerr is not None:
        return lerr
    try:
        ldata = lresp.json()
    except ValueError:
        return ProviderOutcome("absent", error_kind="not_found")
    if not isinstance(ldata, dict):
        return ProviderOutcome("absent", error_kind="not_found")

    yrc_raw = ((ldata.get("yrc") or {}).get("lyric") or "").strip()
    lrc_raw = ((ldata.get("lrc") or {}).get("lyric") or "").strip()
    tlrc_raw = ((ldata.get("tlyric") or {}).get("lyric") or "").strip()

    enhanced, synced, plain = LE.yrc_to_enhanced_lrc(yrc_raw) if yrc_raw else (None, None, None)
    if not synced and lrc_raw:
        synced = lrc_raw
    if synced and tlrc_raw:
        synced = LE.merge_bilingual_lrc(synced, tlrc_raw)

    dur_ms = chosen.get("duration") or chosen.get("dt")
    cand = _build_candidate(
        "netease",
        synced=synced,
        enhanced=enhanced,
        plain=plain,
        duration_seconds=float(dur_ms) / 1000.0 if dur_ms else duration_seconds,
        matched_by="search",
    )
    if cand is None:
        return ProviderOutcome("absent", error_kind="not_found")
    return ProviderOutcome("found", candidate=cand)


def _get_musixmatch_token(
    session: Optional[requests.Session],
    max_wait_seconds: Optional[float] = None,
) -> Optional[str]:
    global _MM_TOKEN, _MM_TOKEN_EXPIRES
    now = time.monotonic()
    with _MM_TOKEN_LOCK:
        if _MM_TOKEN and now < _MM_TOKEN_EXPIRES:
            return _MM_TOKEN

    resp, err = _http_get(
        "musixmatch",
        "https://apic-desktop.musixmatch.com/ws/1.1/token.get",
        params={"app_id": "web-desktop-app-v1.0"},
        headers={"Cookie": "x-mxm-token-guid="},
        session=session,
        max_wait_seconds=max_wait_seconds,
    )
    if err is not None or resp is None:
        return None
    try:
        body = resp.json().get("message", {}).get("body", {})
        token = body.get("user_token")
    except Exception:  # noqa: BLE001
        return None
    if not token or token == "UpgradeOnlyUpgradeOnlyUpgradeOnlyUpgradeOnly":
        return None
    with _MM_TOKEN_LOCK:
        _MM_TOKEN = str(token)
        _MM_TOKEN_EXPIRES = now + 600.0
    return _MM_TOKEN


def _fetch_musixmatch(
    title: str,
    artist: str,
    album: Optional[str],
    duration_seconds: Optional[float],
    isrc: Optional[str],
    session: Optional[requests.Session],
    max_wait_seconds: Optional[float],
) -> ProviderOutcome:
    deadline = (time.monotonic() + float(max_wait_seconds)) if max_wait_seconds is not None else None
    token = _get_musixmatch_token(session, max_wait_seconds=max_wait_seconds)
    if not token:
        return ProviderOutcome("unknown", error_kind="unavailable", reason="Musixmatch token unavailable")

    norm_isrc = normalize_isrc(isrc)
    params: Dict[str, Any] = {
        "app_id": "web-desktop-app-v1.0",
        "usertoken": token,
        "format": "json",
        "subtitle_format": "lrc",
        "q_track": title,
        "q_artist": artist,
    }
    if album:
        params["q_album"] = album
    if duration_seconds:
        params["f_subtitle_length"] = int(round(duration_seconds))
        params["f_subtitle_length_max_deviation"] = int(DURATION_TOLERANCE_SECONDS)
    if norm_isrc:
        params["track_isrc"] = norm_isrc

    resp, err = _http_get(
        "musixmatch",
        "https://apic-desktop.musixmatch.com/ws/1.1/matcher.subtitle.get",
        params=params,
        session=session,
        max_wait_seconds=(deadline - time.monotonic()) if deadline is not None else None,
    )
    if err is not None:
        return err
    try:
        msg = resp.json().get("message", {})
        header_code = int((msg.get("header") or {}).get("status_code") or 0)
        body = msg.get("body") or {}
    except Exception:  # noqa: BLE001
        return ProviderOutcome("absent", error_kind="not_found")

    if header_code == 401:
        _LIMITERS["musixmatch"].note_backoff(60.0)
        return ProviderOutcome("unknown", error_kind="rate_limited", reason="Musixmatch rate-limited")
    if header_code == 404 or not isinstance(body, dict):
        return ProviderOutcome("absent", error_kind="not_found")

    sub_body = ((body.get("subtitle") or {}).get("subtitle_body") or "").strip()
    sub_len = (body.get("subtitle") or {}).get("subtitle_length")
    if not duration_matches(duration_seconds, sub_len):
        return ProviderOutcome("absent", error_kind="duration_mismatch")

    cand = _build_candidate(
        "musixmatch",
        synced=sub_body if LE.is_synced_lrc(sub_body) else None,
        plain=sub_body if sub_body and not LE.is_synced_lrc(sub_body) else None,
        duration_seconds=float(sub_len) if sub_len else duration_seconds,
        isrc=norm_isrc,
        matched_by="isrc" if norm_isrc else "exact",
    )
    if cand is None:
        return ProviderOutcome("absent", error_kind="not_found")
    return ProviderOutcome("found", candidate=cand)


_PROVIDER_DISPATCH = {
    "lrclib": _fetch_lrclib,
    "paxsenix": _fetch_paxsenix,
    "lyricsplus": _fetch_lyricsplus,
    "betterlyrics": _fetch_betterlyrics,
    "lrcred": _fetch_lrcred,
    "netease": _fetch_netease,
    "musixmatch": _fetch_musixmatch,
}


def fetch_lyrics_multi_source(
    title: str,
    artist: str,
    *,
    album: Optional[str] = None,
    duration_seconds: Optional[float] = None,
    isrc: Optional[str] = None,
    config_manager: Any = None,
    db_conn: Any = None,
    session: Optional[requests.Session] = None,
    source_override: Optional[str] = None,
    skip_cache: bool = False,
    max_wait_seconds: Optional[float] = 10.0,
    upgrade_budget_seconds: float = 6.0,
) -> MultiSourceResult:
    """Resolve lyrics across enabled providers, preferring word > line > plain.

    - Matches by ISRC first when provided, and rejects candidates outside ``±2s``
      of the track's known duration.
    - Caches hits (30d) and definitive misses (24h) in ``lib2_lyrics_cache``
      and in-memory LRU, never caching transient 429/5xx/timeout errors.
    """
    cfg = get_lyrics_source_config(config_manager)
    if source_override:
        if source_override not in _PROVIDER_DISPATCH:
            return MultiSourceResult("absent", reason=f"Unknown lyrics source: {source_override}")
        chain = [source_override]
    else:
        chain = [pid for pid in cfg["order"] if cfg["enabled"].get(pid, False)]

    if not chain:
        return MultiSourceResult("absent", reason="No online lyrics sources enabled")

    prefer_word = bool(cfg.get("prefer_word_synced", True))
    mem_key = "|".join([
        ",".join(chain),
        "w" if prefer_word else "l",
        normalize_isrc(isrc) or "",
        (artist or "").strip().lower(),
        (title or "").strip().lower(),
        str(int(round(float(duration_seconds)))) if duration_seconds else "",
    ])
    if not skip_cache:
        with _MEM_CACHE_LOCK:
            cached_mem = _MEM_CACHE.get(mem_key)
            if cached_mem and cached_mem[0] > time.monotonic():
                _MEM_CACHE.move_to_end(mem_key)
                res = cached_mem[1]
                return MultiSourceResult(
                    status=res.status,
                    candidate=res.candidate,
                    reason=res.reason,
                    retryable=res.retryable,
                    tried=res.tried,
                    from_cache=True,
                )

    best: Optional[LyricsCandidate] = None
    tried: List[str] = []
    transient_reason = ""
    had_transient = False
    line_found_at: Optional[float] = None
    overall_deadline: Optional[float] = (
        time.monotonic() + float(max_wait_seconds)
        if max_wait_seconds is not None and float(max_wait_seconds) > 0
        else None
    )

    for pid in chain:
        # Enforce overall deadline across the entire provider chain so a song
        # missing from every source cannot stall the player for ~54s.
        remaining: Optional[float] = None
        if overall_deadline is not None:
            remaining = overall_deadline - time.monotonic()
            if remaining <= 0.05:
                had_transient = True
                if not transient_reason:
                    transient_reason = "Lyrics lookup timed out"
                break

        # Once we already have a line-synced hit, only query word-sync-capable providers
        # and respect the upgrade wall-clock budget so interactive playback stays snappy.
        if best is not None and best.sync_type == "line":
            if not prefer_word or pid not in WORD_SYNC_PROVIDERS:
                continue
            if line_found_at is not None and (time.monotonic() - line_found_at) > upgrade_budget_seconds:
                break

        tried.append(pid)
        cache_key = _make_cache_key(title, artist, album, duration_seconds, isrc, pid)
        outcome: Optional[ProviderOutcome] = None
        if not skip_cache:
            outcome = _read_db_cache(db_conn, cache_key)

        if outcome is None:
            fn = _PROVIDER_DISPATCH[pid]
            try:
                outcome = fn(title, artist, album, duration_seconds, isrc, session, remaining)
            except Exception as exc:  # noqa: BLE001
                logger.debug("lyrics provider %s raised: %s", pid, exc)
                outcome = ProviderOutcome("unknown", error_kind="permanent", reason=f"{pid} error")
            if outcome.status in ("found", "absent"):
                _write_db_cache(db_conn, cache_key, pid, outcome)

        if outcome.status == "found" and outcome.candidate is not None:
            cand = outcome.candidate
            if best is None or cand.rank() > best.rank():
                best = cand
                if best.sync_type == "word":
                    break
                if best.sync_type == "line" and line_found_at is None:
                    line_found_at = time.monotonic()
        elif outcome.status == "unknown":
            if outcome.error_kind in ("rate_limited", "server", "timeout", "network"):
                had_transient = True
                if not transient_reason:
                    transient_reason = outcome.reason or f"{pid} temporarily unavailable"
            elif not transient_reason:
                transient_reason = outcome.reason

    if best is not None:
        result = MultiSourceResult("found", candidate=best, tried=tuple(tried))
        with _MEM_CACHE_LOCK:
            _MEM_CACHE[mem_key] = (time.monotonic() + 1800.0, result)
            if len(_MEM_CACHE) > _MEM_CACHE_MAX:
                _MEM_CACHE.popitem(last=False)
        return result

    if had_transient:
        return MultiSourceResult(
            "unknown",
            reason=transient_reason or "Lyrics sources temporarily unavailable",
            retryable=True,
            tried=tuple(tried),
        )

    return MultiSourceResult(
        "absent",
        reason="no lyrics found",
        retryable=False,
        tried=tuple(tried),
    )


def provider_catalog(config_manager: Any = None) -> Dict[str, Any]:
    """Return provider metadata + current enabled/order config for Settings UI."""
    cfg = get_lyrics_source_config(config_manager)
    return {
        "providers": [
            {
                "id": pid,
                "label": PROVIDER_LABELS[pid],
                "word_sync": pid in WORD_SYNC_PROVIDERS,
                "enabled": bool(cfg["enabled"].get(pid, False)),
            }
            for pid in cfg["order"]
        ],
        "order": cfg["order"],
        "enabled": cfg["enabled"],
        "prefer_word_synced": cfg["prefer_word_synced"],
    }


__all__ = [
    "PROVIDER_IDS",
    "WORD_SYNC_PROVIDERS",
    "PROVIDER_LABELS",
    "DEFAULT_PROVIDER_ORDER",
    "DEFAULT_PROVIDER_ENABLED",
    "DURATION_TOLERANCE_SECONDS",
    "LyricsCandidate",
    "ProviderOutcome",
    "MultiSourceResult",
    "normalize_isrc",
    "isrc_matches",
    "duration_matches",
    "get_lyrics_source_config",
    "ensure_lyrics_cache_schema",
    "fetch_lyrics_multi_source",
    "provider_catalog",
    "reset_provider_state",
]
