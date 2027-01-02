"""how loud a video file is, so the player can level a very quiet or very
loud one.

Plex has nothing like it for video. a movie mixed for a cinema plays at
-27 LUFS or lower, a YouTube upload at -14, a TV episode at -24: switching
between them means grabbing the remote. the Loudness maintenance job
(core/video/repair/loudness_job.py) measures each file's main audio track
with ffmpeg ebur128 in the background and keeps it here (video.db
video_file_loudness, by file name + size like video_file_probes). nothing
is ever written into a video file.

reading a whole film takes minutes, so each one first gets LOOKS short looks
spread over its length. that's about 3 seconds, and on a dozen files chosen for
being hard (quiet films with very loud scenes) it was off by 0.1 to 1.6 dB, 2.6
for one. the whole of it is measured once everything else has had its looks. a film somebody starts is looked at right
away (``soon``).

the player gets ``{"integrated_lufs", "true_peak_db", "lra",
"audio_stream"}`` with a video's playable answer and works out the gain
itself (the same rule as music: target minus loudness, capped by peak).
"""

from __future__ import annotations

import math
import queue
import re
import subprocess
import threading
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.loudness")

MAX_ATTEMPTS = 3
# short looks at a film, and how long each is (seconds)
LOOKS, LOOK_S = 20, 6
TABLE = "video_file_loudness"


def file_name(path: Any) -> str:
    """the last path component, whichever separator the server used"""
    return re.split(r"[\\/]", str(path or ""))[-1]


def lookup(conn, name: str, size_bytes: Any) -> Optional[Dict[str, Any]]:
    """the measurement for this file, or None (not measured, or it failed)"""
    if not name or not size_bytes:
        return None
    row = conn.execute(
        f"SELECT integrated_lufs, true_peak_db, lra, audio_stream FROM {TABLE} "
        "WHERE file_name = ? AND size_bytes = ? AND integrated_lufs IS NOT NULL",
        (name, int(size_bytes))).fetchone()
    if not row:
        return None
    return {"integrated_lufs": row[0], "true_peak_db": row[1], "lra": row[2], "audio_stream": row[3]}


def for_source(source: Any) -> Optional[Dict[str, Any]]:
    """a resolved video's measurement, for the playable answer"""
    name = source.private.get("file_name") or (file_name(source.path) if source.path else "")
    size = source.private.get("size_bytes") or (source.extra.get("file") or {}).get("size_bytes")
    if not name or not size:
        return None
    from api.video import get_video_db
    conn = get_video_db()._get_connection()
    try:
        return lookup(conn, name, size)
    finally:
        conn.close()


def unmeasured(conn, limit: int = 50) -> List[Dict[str, Any]]:
    """library files with no measurement (or a failure due another go),
    newest first: tonight's episode is levelled before the back catalogue"""
    rows = conn.execute(
        f"""SELECT f.id AS file_id, f.relative_path, f.size_bytes, f.runtime_seconds,
                   COALESCE(m.title, s.title) AS title, e.season_number AS season, e.episode_number AS episode
              FROM media_files f
              LEFT JOIN movies m ON m.id = f.movie_id
              LEFT JOIN episodes e ON e.id = f.episode_id
              LEFT JOIN shows s ON s.id = e.show_id
             WHERE f.size_bytes > 0
               AND NOT EXISTS (SELECT 1 FROM {TABLE} l
                                WHERE l.size_bytes = f.size_bytes
                                  AND f.relative_path LIKE '%' || l.file_name
                                  AND (l.integrated_lufs IS NOT NULL OR l.attempts >= {MAX_ATTEMPTS}))
             ORDER BY f.id DESC LIMIT ?""", (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def only_looked_at(conn, limit: int = 50) -> List[Dict[str, Any]]:
    """files with nothing but their looks, newest first: measured whole when
    there's time left"""
    rows = conn.execute(
        f"""SELECT f.id AS file_id, f.relative_path, f.size_bytes, f.runtime_seconds,
                   COALESCE(m.title, s.title) AS title, e.season_number AS season, e.episode_number AS episode
              FROM media_files f
              JOIN {TABLE} l ON l.size_bytes = f.size_bytes AND f.relative_path LIKE '%' || l.file_name
              LEFT JOIN movies m ON m.id = f.movie_id
              LEFT JOIN episodes e ON e.id = f.episode_id
              LEFT JOIN shows s ON s.id = e.show_id
             WHERE l.looks > 0 AND l.attempts < {MAX_ATTEMPTS}
             ORDER BY f.id DESC LIMIT ?""", (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def unmeasured_count(conn) -> int:
    return int(conn.execute(
        f"""SELECT COUNT(*) FROM media_files f WHERE f.size_bytes > 0
              AND NOT EXISTS (SELECT 1 FROM {TABLE} l WHERE l.size_bytes = f.size_bytes
                                AND f.relative_path LIKE '%' || l.file_name
                                AND (l.integrated_lufs IS NOT NULL OR l.attempts >= {MAX_ATTEMPTS}))"""
    ).fetchone()[0])


def record(conn, path: str, size_bytes: int, result: Optional[Dict[str, Any]], *,
           audio_stream: int = 0, error: Optional[str] = None) -> None:
    """keep a measurement, or count a failure. a whole one that fails leaves
    what the looks found"""
    name = file_name(path)
    if result is not None:
        conn.execute(
            f"""INSERT INTO {TABLE} (file_name, size_bytes, audio_stream, integrated_lufs, true_peak_db, lra,
                                     looks, measured_at, attempts, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 0, NULL)
                ON CONFLICT(file_name, size_bytes) DO UPDATE SET audio_stream = excluded.audio_stream,
                    integrated_lufs = excluded.integrated_lufs, true_peak_db = excluded.true_peak_db,
                    lra = excluded.lra, looks = excluded.looks, attempts = 0,
                    measured_at = excluded.measured_at, error = NULL""",
            (name, int(size_bytes), int(audio_stream), float(result["integrated_lufs"]),
             result.get("true_peak_db"), result.get("lra"), int(result.get("looks") or 0)))
    else:
        conn.execute(
            f"""INSERT INTO {TABLE} (file_name, size_bytes, audio_stream, measured_at, attempts, error)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP, 1, ?)
                ON CONFLICT(file_name, size_bytes) DO UPDATE SET attempts = {TABLE}.attempts + 1,
                    measured_at = excluded.measured_at, error = excluded.error""",
            (name, int(size_bytes), int(audio_stream), (error or "")[:300]))
    conn.commit()


def measure(path: str, *, runtime_s: Optional[float] = None) -> Dict[str, Any]:
    """ebur128 over the first audio track, video not decoded, low priority.
    a long film gets time in proportion to its length"""
    from core.replaygain import measure_loudness
    timeout = max(600.0, (runtime_s or 0) * 1.5)
    return measure_loudness(path, audio_stream=0, timeout=timeout, low_priority=True,
                            job='video-loudness')


def _seconds(path: str) -> float:
    """how long a file is, 0 when it doesn't say"""
    from core.player import transcode as T
    ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        return 0.0
    res = subprocess.run([T.ffprobe_for(ffmpeg), "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         timeout=60, check=False)
    try:
        seconds = float(res.stdout.decode("utf-8", "replace").strip())
    except ValueError:
        return 0.0
    return seconds if math.isfinite(seconds) else 0.0


def _look(path: str, at: float) -> Optional[float]:
    """how loud a few seconds of a file are (LUFS), None for silence. through
    the governor like every background ffmpeg: a stream that needs the machine
    goes first"""
    from core.replaygain import _background_run, _low_priority_prefix, _parse_ebur128
    res = _background_run(
        [*_low_priority_prefix(), "ffmpeg", "-nostdin", "-hide_banner", "-threads", "1",
         "-ss", f"{at:.1f}", "-t", str(LOOK_S), "-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn",
         "-filter:a", "ebur128", "-f", "null", "-"], job="video-loudness", timeout=60)
    got = _parse_ebur128(res.stderr)
    if got is None:
        raise RuntimeError(f"ffmpeg couldn't read this file (exit {res.returncode})")
    return got["integrated_lufs"] if got["integrated_lufs"] > -69.0 else None


def together(heard: List[float]) -> float:
    """several looks as one loudness, the way a whole film is measured: the
    parts 10 dB under the rest don't count"""
    def mean(values):
        return 10 * math.log10(sum(10 ** (v / 10) for v in values) / len(values))
    floor = mean(heard) - 10
    return round(mean([v for v in heard if v > floor]), 1)


def looks(path: str, seconds: Optional[float] = None, *, look=_look, step=None) -> Optional[Dict[str, Any]]:
    """a file's loudness from short looks over its length, or None when that
    says too little (a clip, half of it silent): then it's measured whole.
    step: called before each look, and may raise to stop"""
    seconds = float(seconds or 0) or _seconds(path)
    if seconds < LOOKS * LOOK_S * 2:
        return None
    heard = []
    for i in range(LOOKS):
        if step is not None:
            step()
        loud = look(path, seconds * (i + 0.5) / LOOKS)
        if loud is not None:
            heard.append(loud)
    if len(heard) < LOOKS // 2:
        return None
    return {"integrated_lufs": together(heard), "true_peak_db": None, "lra": None, "looks": len(heard)}


# ── a film somebody starts ──────────────────────────────────────────────

_soon: "queue.Queue" = queue.Queue(maxsize=20)
_db: Any = None


def begin(db: Any) -> None:
    """the server is up: films that start are looked at from now on"""
    global _db
    if _db is None:
        threading.Thread(target=_keep_looking, name="video-loudness-soon", daemon=True).start()
    _db = db


def soon(source: Any) -> None:
    """somebody starts this film and nobody knows how loud it is: look now.
    it plays as it is this time, and at its level from the next"""
    if _db is None or source.mode != "file" or not source.path:
        return
    size = source.private.get("size_bytes") or (source.extra.get("file") or {}).get("size_bytes")
    if size:
        try:
            _soon.put_nowait((str(source.path), source.private.get("file_name") or file_name(source.path), int(size)))
        except queue.Full:
            pass


def _keep_looking() -> None:
    while True:
        try:
            look_now(_db, *_soon.get())
        except Exception:  # noqa: BLE001 - the job gets to it
            logger.debug("a film that started couldn't be looked at", exc_info=True)


def look_now(db: Any, path: str, name: str, size: int, *, looker=looks) -> bool:
    """looked at and kept. False: somebody already had, or it says too little"""
    conn = db._get_connection()
    try:
        if lookup(conn, name, size) is not None:
            return False
    finally:
        conn.close()
    found = looker(path)
    if found is None:
        return False
    conn = db._get_connection()
    try:
        record(conn, name, size, found)
    finally:
        conn.close()
    return True


__all__ = ["LOOKS", "TABLE", "begin", "file_name", "for_source", "look_now", "looks", "lookup", "measure",
           "only_looked_at", "record", "soon", "together", "unmeasured", "unmeasured_count"]
