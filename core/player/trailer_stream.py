"""Resolve, cache, and stream YouTube trailers for in-app playback (§11)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any

from utils.logging_config import get_logger

logger = get_logger("player.trailer_stream")

_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_CACHE_TTL_S = 20 * 60
_NEG_TTL_S = 60.0
_CACHE_MAX = 128
TRAILER_CACHE_CAP_BYTES = 512 * 1024 * 1024  # 512 MB LRU disk cap

_LOCK = threading.Lock()
# key -> (expires_at, ResolvedTrailer | None); None is a 60s negative entry
_CACHE: OrderedDict[str, tuple[float, ResolvedTrailer | None]] = OrderedDict()
_DISK_LOCK = threading.Lock()


@dataclass(frozen=True)
class ResolvedTrailer:
    key: str
    url: str
    content_type: str
    headers: dict[str, str]
    title: str = ""
    duration_s: float = 0.0
    # Optional 1080p avc1 + mp4a adaptive pair for ffmpeg -c copy disk-cache remux
    adaptive_video_url: str | None = None
    adaptive_audio_url: str | None = None


def validate_key(key: str | None) -> str | None:
    clean = (key or "").strip()
    if not clean or not _KEY_RE.match(clean):
        return None
    return clean


def _hdrs_of(fmt: dict[str, Any], info: dict[str, Any]) -> dict[str, str]:
    raw = fmt.get("http_headers") or info.get("http_headers") or {}
    return {str(k): str(v) for k, v in raw.items() if isinstance(k, str) and v is not None}


def _pick_stream(info: dict[str, Any]) -> tuple[str | None, str, dict[str, str], tuple[str, str] | None]:
    """Choose playable HTTPS stream(s) from yt-dlp info.

    Returns ``(progressive_url, content_type, headers, adaptive_pair)``:
    - Progressive formats carry both audio and video in one URL; on YouTube they
      top out at 720p (a deliberate instant-start fallback when remuxing isn't
      used or fails).
    - When YouTube offers an adaptive ``avc1`` (H.264) video-only stream <=1080p
      (preferring >720p) AND an ``mp4a`` (AAC) audio-only stream, ``adaptive_pair``
      is ``(video_url, audio_url)`` so the server can remux (``ffmpeg -c copy``)
      a 1080p MP4 into the disk cache. VP9/AV1-only adaptive streams are never
      picked for the MP4 cache.
    """
    formats = info.get("formats") or []
    best_prog: dict[str, Any] | None = None
    best_prog_score = -1
    best_avc: dict[str, Any] | None = None
    best_avc_score = -1
    best_aac: dict[str, Any] | None = None
    best_aac_score = -1.0

    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        url = fmt.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            continue
        protocol = str(fmt.get("protocol") or "").lower()
        if protocol and protocol not in ("https", "http"):
            continue
        vcodec = str(fmt.get("vcodec") or "none").lower()
        acodec = str(fmt.get("acodec") or "none").lower()
        height = int(fmt.get("height") or 0)
        ext = str(fmt.get("ext") or "").lower()

        if vcodec != "none" and acodec != "none":
            if height <= 1080:
                score = height * 10 + (5 if ext == "mp4" else 0)
                if score > best_prog_score:
                    best_prog_score = score
                    best_prog = fmt
        elif vcodec.startswith("avc1") and acodec == "none":
            if 0 < height <= 1080:
                score = height * 10 + int(fmt.get("fps") or 0)
                if score > best_avc_score:
                    best_avc_score = score
                    best_avc = fmt
        elif vcodec == "none" and acodec.startswith("mp4a"):
            abr = float(fmt.get("abr") or fmt.get("tbr") or 0.0)
            if abr >= best_aac_score:
                best_aac_score = abr
                best_aac = fmt

    adaptive_pair: tuple[str, str] | None = None
    if best_avc and best_aac:
        prog_h = int(best_prog.get("height") or 0) if best_prog else 0
        avc_h = int(best_avc.get("height") or 0)
        # use the adaptive pair when it reaches higher quality than progressive (e.g. 1080p vs 720p)
        # or when no progressive format exists at all
        if avc_h > prog_h or best_prog is None:
            adaptive_pair = (str(best_avc["url"]), str(best_aac["url"]))

    if best_prog:
        ext = str(best_prog.get("ext") or "mp4").lower()
        ctype = "video/webm" if ext == "webm" else "video/mp4"
        return str(best_prog["url"]), ctype, _hdrs_of(best_prog, info), adaptive_pair

    if adaptive_pair and best_avc is not None:
        return adaptive_pair[0], "video/mp4", _hdrs_of(best_avc, info), adaptive_pair

    direct = info.get("url")
    if isinstance(direct, str) and direct.startswith(("http://", "https://")):
        ext = str(info.get("ext") or "mp4").lower()
        ctype = "video/webm" if ext == "webm" else "video/mp4"
        return direct, ctype, _hdrs_of({}, info), None

    return None, "video/mp4", {}, None


def _cookie_opts_safe() -> dict[str, Any]:
    try:
        from core.video.youtube import _cookie_opts
        out = _cookie_opts()
        return dict(out) if isinstance(out, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _cache_put_locked(key: str, exp: float, val: ResolvedTrailer | None, now: float) -> None:
    if key in _CACHE:
        _CACHE.move_to_end(key)
    _CACHE[key] = (exp, val)
    if len(_CACHE) > _CACHE_MAX:
        expired = [k for k, (e, _) in list(_CACHE.items()) if e <= now and k != key]
        for k in expired:
            _CACHE.pop(k, None)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


def resolve_trailer(key: str, *, ydl_factory: Any = None) -> ResolvedTrailer | None:
    """Resolve a TMDB YouTube trailer key into playable stream URL(s)."""
    clean = validate_key(key)
    if not clean:
        return None

    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(clean)
        if cached is not None and cached[0] > now:
            _CACHE.move_to_end(clean)
            return cached[1]
        if cached is not None:
            _CACHE.pop(clean, None)

    if ydl_factory is None:
        try:
            import yt_dlp
            ydl_factory = yt_dlp.YoutubeDL
        except Exception as exc:
            logger.warning("yt_dlp unavailable for trailer stream: %s", exc)
            return None

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 15,
        "extractor_args": {"youtube": {"player_client": ["ios", "android", "web"]}},
    }
    opts.update(_cookie_opts_safe())
    try:
        with ydl_factory(opts) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={clean}", download=False)
    except Exception as exc:
        logger.warning("Failed to resolve trailer %s: %s", clean, exc)
        with _LOCK:
            _cache_put_locked(clean, time.monotonic() + _NEG_TTL_S, None, time.monotonic())
        return None

    if not isinstance(info, dict):
        with _LOCK:
            _cache_put_locked(clean, time.monotonic() + _NEG_TTL_S, None, time.monotonic())
        return None
    stream_url, ctype, headers, adaptive = _pick_stream(info)
    if not stream_url:
        with _LOCK:
            _cache_put_locked(clean, time.monotonic() + _NEG_TTL_S, None, time.monotonic())
        return None

    resolved = ResolvedTrailer(
        key=clean,
        url=stream_url,
        content_type=ctype,
        headers=headers,
        title=str(info.get("title") or ""),
        duration_s=float(info.get("duration") or 0.0),
        adaptive_video_url=adaptive[0] if adaptive else None,
        adaptive_audio_url=adaptive[1] if adaptive else None,
    )

    now2 = time.monotonic()
    with _LOCK:
        _cache_put_locked(clean, now2 + _CACHE_TTL_S, resolved, now2)

    return resolved


def forget(key: str) -> None:
    """Evict one trailer key from the resolved-URL cache (used on upstream 4xx/5xx)."""
    clean = validate_key(key)
    if not clean:
        return
    with _LOCK:
        _CACHE.pop(clean, None)


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


# ── disk cache (size-capped LRU under player-cache/trailers) ────────────────


def trailer_cache_dir() -> Path:
    """Location for cached trailer files (§11).

    Defaults to the temp/cache working folder so 512 MB of regenerable trailers
    stay off the database disk. Overridable via ``SOULSYNC_TRAILER_CACHE_DIR``
    or ``player.trailer_cache_dir``."""
    env = os.environ.get("SOULSYNC_TRAILER_CACHE_DIR", "").strip()
    if env:
        return Path(env)
    try:
        from config.settings import config_manager
        cfg = str(config_manager.get("player.trailer_cache_dir", "") or "").strip()
        if cfg:
            return Path(cfg)
    except Exception:  # noqa: BLE001
        logger.debug("trailer_cache_dir config lookup failed; using temp dir", exc_info=True)
    import tempfile
    return Path(tempfile.gettempdir()) / "soulsync-trailers"


def cached_file(key: str) -> Path | None:
    """Return an on-disk cached trailer file for ``key`` if present and non-empty."""
    clean = validate_key(key)
    if not clean:
        return None
    root = trailer_cache_dir()
    for ext in (".mp4", ".webm"):
        p = root / f"{clean}{ext}"
        try:
            if p.is_file() and p.stat().st_size > 0:
                try:
                    os.utime(p, None)
                except OSError:
                    pass
                return p
        except OSError:
            continue
    return None


def _evict_disk_locked(cap_bytes: int = TRAILER_CACHE_CAP_BYTES) -> None:
    root = trailer_cache_dir()
    if not root.exists():
        return
    entries: list[tuple[float, int, Path]] = []
    total = 0
    for p in root.iterdir():
        if not p.is_file() or p.suffix not in (".mp4", ".webm"):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        total += st.st_size
        entries.append((st.st_mtime, st.st_size, p))
    if total <= cap_bytes:
        return
    entries.sort(key=lambda x: x[0])
    for _mtime, sz, p in entries:
        if total <= cap_bytes:
            break
        try:
            p.unlink()
            total -= sz
        except OSError:
            pass


def begin_cache_temp(key: str, ext: str = ".mp4") -> Path | None:
    clean = validate_key(key)
    if not clean:
        return None
    safe_ext = ".webm" if ext == ".webm" else ".mp4"
    root = trailer_cache_dir()
    try:
        root.mkdir(parents=True, exist_ok=True)
        return root / f".{clean}.{os.getpid()}.{threading.get_ident()}.tmp{safe_ext}"
    except OSError:
        return None


def commit_cache_temp(tmp: Path, key: str, ext: str = ".mp4", *,
                      cap_bytes: int = TRAILER_CACHE_CAP_BYTES) -> Path | None:
    clean = validate_key(key)
    if not clean or not tmp.is_file():
        return None
    safe_ext = ".webm" if ext == ".webm" else ".mp4"
    dest = trailer_cache_dir() / f"{clean}{safe_ext}"
    try:
        if tmp.stat().st_size <= 0:
            tmp.unlink(missing_ok=True)
            return None
        with _DISK_LOCK:
            os.replace(tmp, dest)
            _evict_disk_locked(cap_bytes)
        return dest
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def remux_adaptive(key: str, resolved: ResolvedTrailer, *,
                   ffmpeg: str | None = None, timeout: float = 45.0) -> Path | None:
    """Remux an adaptive avc1 + mp4a pair (ffmpeg -c copy, zero encode) into
    the trailer disk cache. Returns the cached .mp4 Path, or None on any failure
    so callers fall back seamlessly to the progressive proxy."""
    if not (resolved.adaptive_video_url and resolved.adaptive_audio_url):
        return None
    if ffmpeg is None:
        from core.player import transcode as T
        ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        return None
    tmp = begin_cache_temp(key, ".mp4")
    if tmp is None:
        return None
    hdr_args: list[str] = []
    if resolved.headers:
        hdr_blob = "".join(f"{k}: {v}\r\n" for k, v in resolved.headers.items()
                           if "\r" not in k and "\n" not in k and "\r" not in v and "\n" not in v)
        if hdr_blob:
            hdr_args = ["-headers", hdr_blob]
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        *hdr_args, "-i", resolved.adaptive_video_url,
        *hdr_args, "-i", resolved.adaptive_audio_url,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c", "copy", "-movflags", "+faststart", "-f", "mp4", str(tmp),
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,  # noqa: S603
                             timeout=timeout)
        if res.returncode != 0:
            tmp.unlink(missing_ok=True)
            return None
    except Exception:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        return None
    return commit_cache_temp(tmp, key, ".mp4")
