"""Resolve and stream YouTube trailers directly for in-app playback."""

from __future__ import annotations

from dataclasses import dataclass
import re
import threading
import time
from typing import Any

from utils.logging_config import get_logger

logger = get_logger("player.trailer_stream")

_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_CACHE_TTL_S = 20 * 60
_CACHE_MAX = 128

_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, ResolvedTrailer]] = {}


@dataclass(frozen=True)
class ResolvedTrailer:
    key: str
    url: str
    content_type: str
    headers: dict[str, str]
    title: str = ""
    duration_s: float = 0.0


def validate_key(key: str | None) -> str | None:
    clean = (key or "").strip()
    if not clean or not _KEY_RE.match(clean):
        return None
    return clean


def _pick_stream(info: dict[str, Any]) -> tuple[str | None, str, dict[str, str]]:
    """Choose a single progressive audio+video HTTPS URL from yt-dlp info."""
    formats = info.get("formats") or []
    best_fmt: dict[str, Any] | None = None
    best_score = -1
    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        url = fmt.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            continue
        protocol = str(fmt.get("protocol") or "").lower()
        if protocol and protocol not in ("https", "http"):
            continue
        vcodec = str(fmt.get("vcodec") or "none")
        acodec = str(fmt.get("acodec") or "none")
        if vcodec == "none" or acodec == "none":
            continue
        height = int(fmt.get("height") or 0)
        if height > 1080:
            continue
        ext = str(fmt.get("ext") or "").lower()
        score = height * 10 + (5 if ext == "mp4" else 0)
        if score > best_score:
            best_score = score
            best_fmt = fmt

    if best_fmt:
        ext = str(best_fmt.get("ext") or "mp4").lower()
        ctype = "video/webm" if ext == "webm" else "video/mp4"
        raw_hdrs = best_fmt.get("http_headers") or info.get("http_headers") or {}
        hdrs = {str(k): str(v) for k, v in raw_hdrs.items() if isinstance(k, str) and v is not None}
        return str(best_fmt["url"]), ctype, hdrs

    direct = info.get("url")
    if isinstance(direct, str) and direct.startswith(("http://", "https://")):
        ext = str(info.get("ext") or "mp4").lower()
        ctype = "video/webm" if ext == "webm" else "video/mp4"
        raw_hdrs = info.get("http_headers") or {}
        hdrs = {str(k): str(v) for k, v in raw_hdrs.items() if isinstance(k, str) and v is not None}
        return direct, ctype, hdrs

    return None, "video/mp4", {}


def resolve_trailer(key: str, *, ydl_factory: Any = None) -> ResolvedTrailer | None:
    """Resolve a TMDB YouTube trailer key into a direct playable stream URL."""
    clean = validate_key(key)
    if not clean:
        return None

    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(clean)
        if cached and cached[0] > now:
            return cached[1]

    if ydl_factory is None:
        try:
            import yt_dlp
            ydl_factory = yt_dlp.YoutubeDL
        except Exception as exc:
            logger.warning("yt_dlp unavailable for trailer stream: %s", exc)
            return None

    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 15,
        "extractor_args": {"youtube": {"player_client": ["ios", "android", "web"]}},
    }
    try:
        with ydl_factory(opts) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={clean}", download=False)
    except Exception as exc:
        logger.warning("Failed to resolve trailer %s: %s", clean, exc)
        return None

    if not isinstance(info, dict):
        return None
    stream_url, ctype, headers = _pick_stream(info)
    if not stream_url:
        return None

    resolved = ResolvedTrailer(
        key=clean,
        url=stream_url,
        content_type=ctype,
        headers=headers,
        title=str(info.get("title") or ""),
        duration_s=float(info.get("duration") or 0.0),
    )

    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            expired = [k for k, (exp, _) in _CACHE.items() if exp <= now]
            for k in expired:
                _CACHE.pop(k, None)
            if len(_CACHE) >= _CACHE_MAX:
                _CACHE.clear()
        _CACHE[clean] = (now + _CACHE_TTL_S, resolved)

    return resolved


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()
