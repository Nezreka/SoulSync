"""1-click Guest-to-Server collection import (Phase 7.2).

Idempotently imports a zero-install CC0 demo visitor's ``localStorage``
favorites and playlists into their live SoulSync profile. Matches imported
tracks against ``lib2_tracks`` / ``lib2_artists`` when present (strictly
``lib2_*`` — zero legacy table reads).
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Mapping, Optional

MAX_GUEST_FAVORITES = 500
MAX_GUEST_PLAYLISTS = 50
MAX_TRACKS_PER_PLAYLIST = 500


def ensure_schema(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guest_imported_favorites (
                profile_id TEXT NOT NULL,
                track_key TEXT NOT NULL,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                album TEXT NOT NULL DEFAULT '',
                mbid TEXT,
                isrc TEXT,
                lib2_track_id INTEGER,
                imported_at REAL NOT NULL,
                PRIMARY KEY (profile_id, track_key)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guest_imported_playlists (
                profile_id TEXT NOT NULL,
                guest_playlist_id TEXT NOT NULL,
                name TEXT NOT NULL,
                tracks_json TEXT NOT NULL,
                imported_at REAL NOT NULL,
                PRIMARY KEY (profile_id, guest_playlist_id)
            )
            """
        )
        conn.commit()


def _track_key(track: Mapping[str, Any]) -> str:
    raw_id = str(track.get("id") or "").strip()
    if raw_id:
        return raw_id[:120]
    artist = str(track.get("artist") or "").strip().lower()
    title = str(track.get("title") or "").strip().lower()
    return f"{artist}::{title}"[:180]


def _match_lib2_track_id(conn: Any, title: str, artist: str) -> Optional[int]:
    """Optional best-effort match against lib2_tracks + lib2_artists (never legacy tables)."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "lib2_tracks" not in tables or "lib2_artists" not in tables:
        return None
    row = conn.execute(
        """
        SELECT t.id
        FROM lib2_tracks t
        JOIN lib2_artists a ON a.id = t.artist_id
        WHERE LOWER(t.title) = ? AND LOWER(a.name) = ?
        LIMIT 1
        """,
        (title.strip().lower(), artist.strip().lower()),
    ).fetchone()
    return int(row[0]) if row else None


def import_guest_collection(
    db: Any,
    profile_id: str,
    payload: Mapping[str, Any],
    *,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Idempotently import guest favorites & playlists into ``profile_id``."""
    if not isinstance(payload, Mapping):
        raise ValueError("Guest import payload must be a JSON object")
    ensure_schema(db)
    pid = str(profile_id or "1")
    ts = time.time() if now is None else float(now)

    favorites = payload.get("favorites") or []
    playlists = payload.get("playlists") or []
    if not isinstance(favorites, list) or not isinstance(playlists, list):
        raise ValueError("'favorites' and 'playlists' must be lists")

    fav_imported = 0
    pl_imported = 0
    matched_count = 0

    with db._get_connection() as conn:
        for raw in favorites[:MAX_GUEST_FAVORITES]:
            if not isinstance(raw, Mapping):
                continue
            title = str(raw.get("title") or "").strip()
            artist = str(raw.get("artist") or "").strip()
            if not (title and artist):
                continue
            tkey = _track_key(raw)
            album = str(raw.get("album") or "").strip()
            mbid = str(raw.get("mbid") or "").strip() or None
            isrc = str(raw.get("isrc") or "").strip().upper() or None
            lib2_id = _match_lib2_track_id(conn, title, artist)
            if lib2_id is not None:
                matched_count += 1
            conn.execute(
                """
                INSERT INTO guest_imported_favorites
                    (profile_id, track_key, title, artist, album, mbid, isrc, lib2_track_id, imported_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, track_key) DO UPDATE SET
                    title = excluded.title,
                    artist = excluded.artist,
                    album = excluded.album,
                    lib2_track_id = COALESCE(excluded.lib2_track_id, guest_imported_favorites.lib2_track_id),
                    imported_at = excluded.imported_at
                """,
                (pid, tkey, title[:200], artist[:200], album[:200], mbid, isrc, lib2_id, ts),
            )
            fav_imported += 1

        for idx, pl in enumerate(playlists[:MAX_GUEST_PLAYLISTS], start=1):
            if not isinstance(pl, Mapping):
                continue
            name = str(pl.get("name") or "").strip()
            if not name:
                continue
            gpid = str(pl.get("id") or f"guest-pl-{idx}").strip()[:120]
            raw_tracks = pl.get("tracks") or []
            cleaned_tracks: List[Dict[str, Any]] = []
            if isinstance(raw_tracks, list):
                for tr in raw_tracks[:MAX_TRACKS_PER_PLAYLIST]:
                    if not isinstance(tr, Mapping):
                        continue
                    t_title = str(tr.get("title") or "").strip()
                    t_artist = str(tr.get("artist") or "").strip()
                    if not (t_title and t_artist):
                        continue
                    lib2_id = _match_lib2_track_id(conn, t_title, t_artist)
                    if lib2_id is not None:
                        matched_count += 1
                    cleaned_tracks.append({
                        "id": _track_key(tr),
                        "title": t_title[:200],
                        "artist": t_artist[:200],
                        "album": str(tr.get("album") or "").strip()[:200],
                        "lib2_track_id": lib2_id,
                    })
            conn.execute(
                """
                INSERT INTO guest_imported_playlists
                    (profile_id, guest_playlist_id, name, tracks_json, imported_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, guest_playlist_id) DO UPDATE SET
                    name = excluded.name,
                    tracks_json = excluded.tracks_json,
                    imported_at = excluded.imported_at
                """,
                (pid, gpid, name[:150], json.dumps(cleaned_tracks, ensure_ascii=False), ts),
            )
            pl_imported += 1
        conn.commit()

    return {
        "favorites_imported": fav_imported,
        "playlists_imported": pl_imported,
        "tracks_matched_in_library": matched_count,
    }


def list_imported_guest_data(db: Any, profile_id: str) -> Dict[str, Any]:
    ensure_schema(db)
    pid = str(profile_id or "1")
    with db._get_connection() as conn:
        favs = conn.execute(
            "SELECT track_key, title, artist, album, lib2_track_id FROM guest_imported_favorites "
            "WHERE profile_id = ? ORDER BY imported_at DESC",
            (pid,),
        ).fetchall()
        pls = conn.execute(
            "SELECT guest_playlist_id, name, tracks_json FROM guest_imported_playlists "
            "WHERE profile_id = ? ORDER BY imported_at DESC",
            (pid,),
        ).fetchall()
    return {
        "favorites": [
            {"id": r[0], "title": r[1], "artist": r[2], "album": r[3], "lib2_track_id": r[4]}
            for r in favs
        ],
        "playlists": [
            {"id": r[0], "name": r[1], "tracks": json.loads(r[2] or "[]")}
            for r in pls
        ],
    }
