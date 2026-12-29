"""Ephemeral ``_flows/`` isolation staging for Mix Recipes & Rotating Playlists (Phase 4.2).

When ``isolate_in_flows`` is enabled on a recipe or rotating playlist,
downloaded discovery tracks land inside ``<flows_root>/_flows/<recipe_id>/``
rather than polluting the permanent library. Tracks remain playable for their
TTL and are promoted atomically into the permanent library only when the user
favorites them or calls ``promote_flow_track()``. Unpromoted tracks expire and
are swept cleanly on schedule.
"""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

FLOWS_DIRNAME = "_flows"
DEFAULT_FLOW_TTL_DAYS = 14
_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._ -]+")


def ensure_schema(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS flow_recipe_settings (
                recipe_id TEXT PRIMARY KEY,
                isolate_in_flows INTEGER NOT NULL DEFAULT 0,
                ttl_days INTEGER NOT NULL DEFAULT 14,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS flow_staged_tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipe_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                album TEXT NOT NULL DEFAULT '',
                staged_path TEXT NOT NULL,
                promoted_path TEXT,
                status TEXT NOT NULL DEFAULT 'staged',
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_flow_staged_status "
            "ON flow_staged_tracks(status, expires_at)"
        )
        conn.commit()


def _safe_name(value: str, fallback: str = "track") -> str:
    cleaned = _SAFE_SEGMENT.sub("_", (value or "").strip()).strip(". ")
    return cleaned[:120] or fallback


def set_recipe_isolation(
    db: Any,
    recipe_id: str,
    isolate_in_flows: bool,
    *,
    ttl_days: int = DEFAULT_FLOW_TTL_DAYS,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    ensure_schema(db)
    ts = time.time() if now is None else float(now)
    safe_ttl = max(1, min(int(ttl_days or DEFAULT_FLOW_TTL_DAYS), 90))
    with db._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO flow_recipe_settings (recipe_id, isolate_in_flows, ttl_days, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(recipe_id) DO UPDATE SET
                isolate_in_flows = excluded.isolate_in_flows,
                ttl_days = excluded.ttl_days,
                updated_at = excluded.updated_at
            """,
            (str(recipe_id), 1 if isolate_in_flows else 0, safe_ttl, ts),
        )
        conn.commit()
    return {
        "recipe_id": str(recipe_id),
        "isolate_in_flows": bool(isolate_in_flows),
        "ttl_days": safe_ttl,
    }


def is_recipe_isolated(db: Any, recipe_id: str) -> bool:
    ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT isolate_in_flows FROM flow_recipe_settings WHERE recipe_id = ?",
            (str(recipe_id),),
        ).fetchone()
    return bool(row and row[0])


def stage_flow_track(
    db: Any,
    flows_root: Path | str,
    recipe_id: str,
    profile_id: str,
    source_file: Path | str,
    metadata: Mapping[str, Any],
    *,
    ttl_days: int = DEFAULT_FLOW_TTL_DAYS,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Move or copy a freshly downloaded track into ``<flows_root>/_flows/<recipe_id>/``."""
    ensure_schema(db)
    src = Path(source_file)
    if not src.is_file():
        raise FileNotFoundError(f"Source audio file not found: {src}")

    root = Path(flows_root).resolve()
    recipe_dir = (root / FLOWS_DIRNAME / _safe_name(str(recipe_id), "flow")).resolve()
    if root not in recipe_dir.parents:
        raise ValueError("Invalid flows recipe path")
    recipe_dir.mkdir(parents=True, exist_ok=True)

    ext = src.suffix or ".flac"
    artist = str(metadata.get("artist") or "Unknown Artist").strip()
    title = str(metadata.get("title") or src.stem).strip()
    album = str(metadata.get("album") or "").strip()
    base = _safe_name(f"{artist} - {title}", src.stem)
    dest = recipe_dir / f"{base}{ext}"
    counter = 1
    while dest.exists():
        dest = recipe_dir / f"{base} ({counter}){ext}"
        counter += 1

    shutil.move(str(src), str(dest))
    ts = time.time() if now is None else float(now)
    expires_at = ts + max(1, int(ttl_days)) * 86400.0
    with db._get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO flow_staged_tracks
                (recipe_id, profile_id, title, artist, album, staged_path, status, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, 'staged', ?, ?)
            """,
            (str(recipe_id), str(profile_id), title, artist, album, str(dest), ts, expires_at),
        )
        track_id = int(cur.lastrowid)
        conn.commit()
    return {
        "id": track_id,
        "recipe_id": str(recipe_id),
        "profile_id": str(profile_id),
        "title": title,
        "artist": artist,
        "album": album,
        "staged_path": str(dest),
        "status": "staged",
        "expires_at": expires_at,
    }


def promote_flow_track(
    db: Any,
    staged_track_id: int,
    library_dest_dir: Path | str,
) -> Dict[str, Any]:
    """Promote an ephemeral ``_flows/`` track into the permanent library directory."""
    ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT id, recipe_id, profile_id, title, artist, album, staged_path, status "
            "FROM flow_staged_tracks WHERE id = ?",
            (int(staged_track_id),),
        ).fetchone()
    if not row:
        raise KeyError(f"Staged flow track {staged_track_id} not found")
    _, recipe_id, profile_id, title, artist, album, staged_path, status = row
    if status == "promoted":
        return {"id": int(staged_track_id), "status": "promoted", "staged_path": staged_path}

    src = Path(staged_path)
    if not src.is_file():
        raise FileNotFoundError(f"Staged flow file missing on disk: {src}")

    dest_root = Path(library_dest_dir).resolve()
    artist_dir = dest_root / _safe_name(artist, "Unknown Artist")
    album_dir = artist_dir / _safe_name(album or "Singles", "Singles")
    album_dir.mkdir(parents=True, exist_ok=True)
    dest = album_dir / src.name
    counter = 1
    while dest.exists():
        dest = album_dir / f"{src.stem} ({counter}){src.suffix}"
        counter += 1

    shutil.move(str(src), str(dest))
    with db._get_connection() as conn:
        conn.execute(
            "UPDATE flow_staged_tracks SET status = 'promoted', promoted_path = ? WHERE id = ?",
            (str(dest), int(staged_track_id)),
        )
        conn.commit()
    return {
        "id": int(staged_track_id),
        "recipe_id": recipe_id,
        "profile_id": profile_id,
        "title": title,
        "artist": artist,
        "album": album,
        "promoted_path": str(dest),
        "status": "promoted",
    }


def list_staged_tracks(
    db: Any,
    *,
    recipe_id: Optional[str] = None,
    status: str = "staged",
) -> List[Dict[str, Any]]:
    ensure_schema(db)
    sql = (
        "SELECT id, recipe_id, profile_id, title, artist, album, staged_path, promoted_path, status, created_at, expires_at "
        "FROM flow_staged_tracks WHERE status = ?"
    )
    params: List[Any] = [status]
    if recipe_id is not None:
        sql += " AND recipe_id = ?"
        params.append(str(recipe_id))
    sql += " ORDER BY created_at DESC"
    with db._get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [
        {
            "id": r[0],
            "recipe_id": r[1],
            "profile_id": r[2],
            "title": r[3],
            "artist": r[4],
            "album": r[5],
            "staged_path": r[6],
            "promoted_path": r[7],
            "status": r[8],
            "created_at": r[9],
            "expires_at": r[10],
        }
        for r in rows
    ]


def sweep_expired_flows(db: Any, *, now: Optional[float] = None) -> Dict[str, int]:
    """Delete expired unpromoted files from ``_flows/``. Promoted tracks are never touched."""
    ensure_schema(db)
    ts = time.time() if now is None else float(now)
    removed_files = 0
    expired_rows = 0
    with db._get_connection() as conn:
        rows = conn.execute(
            "SELECT id, staged_path FROM flow_staged_tracks "
            "WHERE status = 'staged' AND expires_at <= ?",
            (ts,),
        ).fetchall()
        for track_id, staged_path in rows:
            p = Path(staged_path)
            if p.is_file():
                try:
                    p.unlink()
                    removed_files += 1
                except OSError:
                    pass
            conn.execute(
                "UPDATE flow_staged_tracks SET status = 'expired' WHERE id = ?",
                (track_id,),
            )
            expired_rows += 1
        conn.commit()
    return {"expired": expired_rows, "removed_files": removed_files}
