"""blends: the piece of sound between two songs, for every player that can play
one file after another (core/analysis/blend.py makes it).

asked for while the first song plays and made once, in the analysis process.
what it is and where it starts and ends is kept beside it, and it's played like
any other item ("blend" in core/player/playable.py): signed addresses, ranges
and the converter all work for it. the oldest go when there are many.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.blend")

TIMEOUT_S = 90.0
FAILED_FOR_S = 900.0
AT_ONCE = 2
KEEP_BYTES = 400 * 1024 * 1024
MODES = ("dj", "smart_fades")

_lock = threading.Lock()
_running: set = set()
_failed: Dict[str, float] = {}


def folder() -> Path:
    from core.image_cache import cache_root
    return cache_root() / "blends"


def _stamp(path: str) -> Optional[str]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return f"{path}:{st.st_size}:{int(st.st_mtime)}"


def _heard(db: Any, file_id: Any) -> Optional[Dict[str, Any]]:
    """what the analysis knows of the file that plays: another copy of the song
    begins and ends elsewhere"""
    from core.analysis import music_analysis
    music_analysis.ensure_tables(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT duration_s, bpm, camelot, leading_silence_s, trailing_silence_s, mix_in_s, mix_out_s "
            "FROM lib2_music_analysis WHERE file_id = ? AND duration_s > 0", (file_id,)).fetchone()
    if row is None:
        return None
    return dict(zip(("duration_s", "bpm", "camelot", "leading_silence_s", "trailing_silence_s", "mix_in_s",
                     "mix_out_s"), row, strict=True))


def _rate(source: Any) -> int:
    """the first song's own rate, so a player needn't change its output for it"""
    rate = int(((source.extra or {}).get("audio") or {}).get("sample_rate") or 44100)
    while rate > 48000:
        rate //= 2
    return rate if rate in (32000, 44100, 48000) else 44100


def _analyze(path: str, args: Dict[str, Any]) -> Dict[str, Any]:
    from core.analysis import isolated
    # somebody hears it in a moment, so it isn't held back like the background's
    return isolated.analyze(path, what="blend", governed=False, timeout=TIMEOUT_S, args=args)


def none(why: str) -> Dict[str, Any]:
    """nothing between these two: the next song just starts"""
    return {"kind": "none", "why": why}


def ask(db: Any, one: Tuple[int, Any], two: Tuple[int, Any], *, mode: str = "dj", longest: float = 12.0,
        from_db: float = 0.0, to_db: float = 0.0,
        analyze: Callable[[str, Dict[str, Any]], Dict[str, Any]] = _analyze,
        now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """``one`` and ``two``: (track id, its Source). what's between them, or None
    while it's being made: ask again in a moment"""
    from core.analysis import automix, sonic
    from core.analysis.blend import VERSION
    t = time.time() if now is None else now
    (a_id, a), (b_id, b) = one, two
    stamps = [_stamp(s.path) if s.mode == "file" and s.path else None for s in (a, b)]
    if None in stamps:
        return none("unreadable")
    metas = automix.get_track_album_meta(db, [a_id, b_id])
    heard = [_heard(db, s.private.get("file_id")) for s in (a, b)]
    if automix.is_continuous_album_segue(metas.get(a_id), metas.get(b_id), *heard):
        return none("album")
    if None in heard:
        return none("not_analysed")
    first, second = heard
    end = max(0.0, first["duration_s"] - (first["trailing_silence_s"] or 0.0))
    if min(end, second["duration_s"]) < 30.0:
        return none("short")
    lead = second["leading_silence_s"] or 0.0
    args = {"to": b.path, "rate": _rate(a), "a_end": round(end, 3),
            # never before two thirds of the first, nor past a quarter of the second
            "a_cue": round(min(end, max(end * 0.65, first["mix_out_s"] or end)), 3),
            "b_cue": round(min(second["duration_s"] * 0.25, second["mix_in_s"] or lead), 3),
            "longest": round(float(longest), 1),
            "keys_fit": sonic.camelot_compatible(first["camelot"], second["camelot"]) >= 0.5,
            "from_bpm": first["bpm"], "to_bpm": second["bpm"], "beats": mode == "dj",
            "from_db": round(float(from_db), 1), "to_db": round(float(to_db), 1)}
    key = hashlib.sha256(json.dumps([VERSION, stamps, args], sort_keys=True).encode()).hexdigest()[:32]
    have = about(key)
    if have is not None:
        return have
    with _lock:
        if t - _failed.get(key, float("-inf")) < FAILED_FOR_S:
            return none("unreadable")
        if key in _running or len(_running) >= AT_ONCE:
            return None
        _running.add(key)

    def run() -> None:
        try:
            folder().mkdir(parents=True, exist_ok=True)
            made = analyze(a.path, {**args, "save": str(folder() / f"{key}.flac")})
            note = {**made, "key": key, "from": int(a_id), "to": int(b_id)}
            part = folder() / f"{key}.json.part"
            part.write_text(json.dumps(note), encoding="utf-8")
            os.replace(part, folder() / f"{key}.json")
            _tidy()
        except Exception:  # noqa: BLE001 - the player goes on without one
            logger.warning("couldn't make a blend from track %s to %s", a_id, b_id, exc_info=True)
            with _lock:
                if len(_failed) > 500:
                    _failed.clear()
                _failed[key] = time.time() if now is None else now
        finally:
            with _lock:
                _running.discard(key)

    threading.Thread(target=run, name="blend", daemon=True).start()
    return None


def about(key: str) -> Optional[Dict[str, Any]]:
    """what's known of a blend that's there, None for one that isn't"""
    if len(key) != 32 or not all(c in "0123456789abcdef" for c in key):
        return None
    sound = folder() / f"{key}.flac"
    try:
        note = json.loads((folder() / f"{key}.json").read_text(encoding="utf-8"))
        os.utime(sound)            # the ones in use are the last to go
    except (OSError, ValueError):
        return None
    return note


def path_of(key: str) -> str:
    return str(folder() / f"{key}.flac")


def _tidy(keep: int = KEEP_BYTES) -> None:
    files: List[Tuple[float, int, Path]] = []
    for f in folder().glob("*.flac"):
        try:
            st = f.stat()
        except OSError:
            continue
        files.append((st.st_mtime, st.st_size, f))
    size = sum(s for _, s, _ in files)
    for _, s, f in sorted(files, key=lambda x: x[0]):
        if size <= keep:
            break
        try:
            f.unlink()             # one that's being sent on windows stays till next time
            f.with_suffix(".json").unlink(missing_ok=True)
            size -= s
        except OSError:
            continue


__all__ = ["MODES", "about", "ask", "folder", "none", "path_of"]
