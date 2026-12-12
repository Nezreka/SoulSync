"""stream folders: .strm files and links to a streaming mount (#2565).

some people keep a second folder of stream pointers beside their library:
``.strm`` files (one url inside, the kodi / jellyfin convention) and symlinks
into a FUSE mount or a streaming backend. they want those titles to play when
the server is busy or a drive is full, and to see which titles have one.

this reads those folders, never writes them:

- a ``.strm`` is its first line that isn't blank or a comment. an http(s)
  url plays through soulsync's relay, a path to a file plays as a file
- a symlink to a video file plays as that file
- each one is matched to a library title the way the disk scan names a
  folder: an id tag ({tmdb-603}), else the title and year, and for an
  episode its show and SxxEyy
- what can't play says why: the .strm is empty, the url isn't one soulsync
  can play, the link points at nothing

the links live in ``video_stream_links``, one row per pointer, so a title
can say it has a stream, and the player can pick it.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video_stream_links")

STREAM_PATHS_KEY = "video.stream_paths"
_SXXEXX = re.compile(r"\bS(\d{1,3})[\s._-]?E(\d{1,3})\b", re.I)
_PLAYABLE_SCHEMES = ("http://", "https://")
OK, EMPTY, UNSUPPORTED, UNREACHABLE, UNMATCHED = "ok", "empty", "unsupported", "unreachable", "unmatched"


def stream_paths(config_get: Callable[..., Any]) -> List[str]:
    raw = config_get(STREAM_PATHS_KEY, []) or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(p).strip() for p in raw if str(p or "").strip()]


def read_strm(path: str, read=None) -> str:
    """the first line of a .strm that isn't blank or a comment, trimmed"""
    try:
        text = read(path) if read else open(path, encoding="utf-8", errors="replace").read(8192)
    except OSError:
        return ""
    for line in (text or "").splitlines():
        line = line.strip().lstrip("﻿")
        if line and not line.startswith("#"):
            return line
    return ""


def target_state(target: str, exists: Callable[[str], bool] = os.path.exists) -> tuple:
    """(state, error) for where a pointer leads"""
    if not target:
        return EMPTY, "The .strm file is empty"
    if target.lower().startswith(_PLAYABLE_SCHEMES):
        return OK, None
    if "://" in target:
        scheme = target.split("://", 1)[0]
        return UNSUPPORTED, f"SoulSync can't play {scheme}:// links, only http and https"
    if not exists(target):
        return UNREACHABLE, f"Nothing at {target}"
    return OK, None


def parse_name(path: str) -> Dict[str, Any]:
    """what a pointer is, from its name and folders: a movie, or a show's
    episode. ``{kind, title, year, tmdb_id?, season?, episode?}``"""
    from core.video.disk_source import ids_from_name, title_from_folder
    stem = os.path.splitext(os.path.basename(path))[0]
    parent = os.path.basename(os.path.dirname(path))
    grand = os.path.basename(os.path.dirname(os.path.dirname(path)))
    m = _SXXEXX.search(stem)
    if m:
        # the show folder: the parent, or above a "Season 1" folder
        show_dir = grand if re.match(r"^(season|series|s)\s*\d+$", parent.strip(), re.I) else parent
        ids = ids_from_name(show_dir)
        if not show_dir or show_dir in (".", ""):
            show_dir = stem[:m.start()].strip(" .-_")
        title, year = title_from_folder(show_dir)
        return {"kind": "episode", "title": title, "year": year, "season": int(m.group(1)),
                "episode": int(m.group(2)), **({"tmdb_id": ids["tmdb_id"]} if ids.get("tmdb_id") else {})}
    # a movie: its own folder names it, else the file does
    name_from = parent if parent and _looks_like_title(parent) else stem
    ids = ids_from_name(name_from) or ids_from_name(stem)
    title, year = title_from_folder(name_from)
    return {"kind": "movie", "title": title, "year": year,
            **({"tmdb_id": ids["tmdb_id"]} if ids.get("tmdb_id") else {})}


def _looks_like_title(folder: str) -> bool:
    return bool(re.search(r"[\(\[]\s*(?:19|20)\d{2}\s*[\)\]]|\{tmdb-\d+\}", folder))


def walk(roots: Iterable[str], *, walk_fn=os.walk, islink=os.path.islink,
         readlink=os.path.realpath) -> Iterable[Dict[str, Any]]:
    """every .strm and every symlink to a video file under the stream folders"""
    from core.video.importer import VIDEO_EXTS
    for root in roots:
        for folder, _dirs, files in walk_fn(root, followlinks=False):
            for name in files:
                path = os.path.join(folder, name)
                ext = os.path.splitext(name)[1].lower()
                if ext == ".strm":
                    yield {"path": path, "type": "strm"}
                elif ext in VIDEO_EXTS and islink(path):
                    yield {"path": path, "type": "link", "target": readlink(path)}


def _match(conn, info: Dict[str, Any]) -> Dict[str, Any]:
    """the library title (tmdb id, and for an episode its row) a pointer is"""
    tmdb = info.get("tmdb_id")
    title = (info.get("title") or "").strip()
    year = info.get("year")
    table = "movies" if info["kind"] == "movie" else "shows"
    row = None
    if tmdb:
        row = conn.execute(f"SELECT id, tmdb_id FROM {table} WHERE tmdb_id = ? LIMIT 1", (int(tmdb),)).fetchone()
    if row is None and title:
        sql = f"SELECT id, tmdb_id FROM {table} WHERE LOWER(title) = LOWER(?)"
        args: List[Any] = [title]
        if year:
            sql += " AND (year = ? OR year IS NULL)"
            args.append(int(year))
        row = conn.execute(sql + " ORDER BY id LIMIT 1", args).fetchone()
    if row is None:
        return {"tmdb_id": int(tmdb) if tmdb else None}
    out = {"tmdb_id": row[1], "title_id": row[0]}
    if info["kind"] == "episode":
        ep = conn.execute("SELECT id FROM episodes WHERE show_id = ? AND season_number = ? "
                          "AND episode_number = ? LIMIT 1",
                          (row[0], info["season"], info["episode"])).fetchone()
        out["episode_id"] = ep[0] if ep else None
    return out


def scan(db, roots: Iterable[str], *, entries=None, read=None,
         exists: Callable[[str], bool] = os.path.exists) -> Dict[str, int]:
    """index every pointer under the stream folders into video_stream_links.
    a folder that can't be read leaves its old rows alone"""
    roots = [r for r in roots if r]
    found = list(entries) if entries is not None else list(walk(roots))
    now = time.time()
    counts = {OK: 0, EMPTY: 0, UNSUPPORTED: 0, UNREACHABLE: 0, UNMATCHED: 0}
    conn = db._get_connection()
    try:
        seen = []
        for e in found:
            path = e["path"]
            target = read_strm(path, read) if e["type"] == "strm" else str(e.get("target") or "")
            state, error = target_state(target, exists)
            info = parse_name(path)
            hit = _match(conn, info)
            linked = hit.get("title_id") and (info["kind"] == "movie" or hit.get("episode_id"))
            if state == OK and not linked:
                state, error = UNMATCHED, "Not matched to a title in your library"
            counts[state] += 1
            conn.execute(
                "INSERT INTO video_stream_links (path, link_type, kind, tmdb_id, title, year, "
                " season_number, episode_number, movie_id, episode_id, target, state, error, checked_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET "
                " link_type=excluded.link_type, kind=excluded.kind, tmdb_id=excluded.tmdb_id, "
                " title=excluded.title, year=excluded.year, season_number=excluded.season_number, "
                " episode_number=excluded.episode_number, movie_id=excluded.movie_id, "
                " episode_id=excluded.episode_id, target=excluded.target, state=excluded.state, "
                " error=excluded.error, checked_at=excluded.checked_at",
                (path, e["type"], info["kind"], hit.get("tmdb_id"), info.get("title"), info.get("year"),
                 info.get("season"), info.get("episode"),
                 hit.get("title_id") if info["kind"] == "movie" else None, hit.get("episode_id"),
                 target, state, error, now))
            seen.append(path)
        # gone from a folder that was read: gone
        for root in roots:
            if not os.path.isdir(root) and entries is None:
                continue
            prefix = root.rstrip("/\\")
            rows = conn.execute("SELECT path FROM video_stream_links WHERE path LIKE ? ESCAPE '\\'",
                                (prefix.replace("%", "\\%").replace("_", "\\_") + "%",)).fetchall()
            keep = set(seen)
            gone = [r[0] for r in rows if r[0] not in keep]
            for chunk in range(0, len(gone), 500):
                part = gone[chunk:chunk + 500]
                conn.execute(f"DELETE FROM video_stream_links WHERE path IN ({','.join('?' * len(part))})", part)
        conn.commit()
    finally:
        conn.close()
    logger.info("stream folders: %s", counts)
    return counts


def stream_for(db, kind: str, item_id: int) -> Optional[Dict[str, Any]]:
    """the playable stream of a library movie or episode, or None"""
    col = "movie_id" if kind == "movie" else "episode_id"
    conn = db._get_connection()
    try:
        row = conn.execute(
            f"SELECT path, link_type, target, state, error FROM video_stream_links WHERE {col} = ? "
            "ORDER BY state = 'ok' DESC, checked_at DESC LIMIT 1", (int(item_id),)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {"path": row[0], "type": row[1], "target": row[2], "state": row[3], "error": row[4]}


def streamed_tmdb_ids(db, kind: str, tmdb_ids: Iterable[int]) -> set:
    """which of these titles have a working stream (a show: any episode)"""
    ids = [int(t) for t in tmdb_ids if t]
    if not ids:
        return set()
    link_kind = "movie" if kind == "movie" else "episode"
    out = set()
    conn = db._get_connection()
    try:
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            out |= {int(r[0]) for r in conn.execute(
                "SELECT DISTINCT tmdb_id FROM video_stream_links WHERE kind = ? AND state = 'ok' "
                f"AND tmdb_id IN ({','.join('?' * len(part))})", [link_kind, *part])}
    except Exception as e:  # noqa: BLE001 - an install without the table has no streams
        logger.debug("stream lookup failed: %s", e)
    finally:
        conn.close()
    return out


def summary(db) -> Dict[str, Any]:
    """counts by state, and the ones that need a look"""
    conn = db._get_connection()
    try:
        counts = {r[0]: r[1] for r in conn.execute(
            "SELECT state, COUNT(*) FROM video_stream_links GROUP BY state")}
        problems = [{"path": r[0], "state": r[1], "error": r[2], "title": r[3]} for r in conn.execute(
            "SELECT path, state, error, title FROM video_stream_links WHERE state <> 'ok' "
            "ORDER BY state, path LIMIT 200")]
    finally:
        conn.close()
    return {"counts": counts, "problems": problems}


__all__ = ["scan", "stream_for", "streamed_tmdb_ids", "summary", "read_strm", "parse_name",
           "target_state", "stream_paths", "STREAM_PATHS_KEY"]
