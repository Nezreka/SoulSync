"""Merged Friend Libraries mode (Phase 4.1).

Allows opting in per friend server (``merge_music``) to index their shared
music manifest into ``friend_library_tracks`` under canonical ``friend://<link_id>/<track_id>``
URIs, merge results into local library search with local-wins deduplication,
mark offline friends cleanly as ``available = 0``, and enforce a strict
non-transitive export guard so friend tracks are never re-exported to a
third friend server.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

FRIEND_URI_PREFIX = "friend://"
_FRIEND_URI_RE = re.compile(r"^friend://(\d+)/(.+)$")


def ensure_schema(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS friend_library_settings (
                link_id INTEGER PRIMARY KEY,
                merge_music INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS friend_library_tracks (
                uri TEXT PRIMARY KEY,
                link_id INTEGER NOT NULL,
                remote_track_id TEXT NOT NULL,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                album TEXT NOT NULL DEFAULT '',
                duration_ms INTEGER,
                mbid TEXT,
                isrc TEXT,
                available INTEGER NOT NULL DEFAULT 1,
                synced_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_friend_library_tracks_link "
            "ON friend_library_tracks(link_id, available)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_friend_library_tracks_search "
            "ON friend_library_tracks(available, artist, title)"
        )
        conn.commit()


def make_friend_uri(link_id: int, remote_track_id: Any) -> str:
    return f"{FRIEND_URI_PREFIX}{int(link_id)}/{str(remote_track_id).strip()}"


def parse_friend_uri(uri: Any) -> Optional[Tuple[int, str]]:
    if not isinstance(uri, str):
        return None
    m = _FRIEND_URI_RE.match(uri.strip())
    if not m:
        return None
    return int(m.group(1)), m.group(2)


def is_exportable_to_friends(track: Mapping[str, Any]) -> bool:
    """Non-transitive export guard: friend-merged tracks MUST NEVER be
    re-exported to another friend server."""
    if not isinstance(track, Mapping):
        return False
    if track.get("source") == "friend_merged" or track.get("is_friend_track"):
        return False
    for key in ("uri", "file_path", "path", "id"):
        val = track.get(key)
        if isinstance(val, str) and val.startswith(FRIEND_URI_PREFIX):
            return False
    return True


def filter_exportable_manifest(tracks: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Strip any friend:// tracks before serving a server's own manifest."""
    return [dict(t) for t in tracks if is_exportable_to_friends(t)]


def set_merge_music(db: Any, link_id: int, enabled: bool, *, now: Optional[float] = None) -> Dict[str, Any]:
    ensure_schema(db)
    ts = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO friend_library_settings (link_id, merge_music, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(link_id) DO UPDATE SET
                merge_music = excluded.merge_music,
                updated_at = excluded.updated_at
            """,
            (int(link_id), 1 if enabled else 0, ts),
        )
        conn.commit()
    return {"link_id": int(link_id), "merge_music": bool(enabled), "updated_at": ts}


def get_merge_music(db: Any, link_id: int) -> bool:
    ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT merge_music FROM friend_library_settings WHERE link_id = ?",
            (int(link_id),),
        ).fetchone()
    return bool(row and row[0])


def sync_friend_manifest(
    db: Any,
    link_id: int,
    tracks: Iterable[Mapping[str, Any]],
    *,
    now: Optional[float] = None,
) -> Dict[str, int]:
    """Index a friend's shared music manifest into ``friend_library_tracks``.

    Tracks that disappear from the friend's manifest are marked ``available = 0``
    so queued references degrade gracefully rather than vanishing mid-session.
    """
    ensure_schema(db)
    ts = time.time() if now is None else float(now)
    lid = int(link_id)
    seen_uris: Set[str] = set()
    upserted = 0

    with db._get_connection() as conn:
        for raw in tracks:
            if not isinstance(raw, Mapping):
                continue
            # Refuse to ingest transitive friend:// entries from peers
            if not is_exportable_to_friends(raw):
                continue
            remote_id = str(raw.get("track_id") or raw.get("id") or "").strip()
            title = str(raw.get("title") or "").strip()
            artist = str(raw.get("artist") or raw.get("artist_name") or "").strip()
            if not (remote_id and title and artist):
                continue
            uri = make_friend_uri(lid, remote_id)
            seen_uris.add(uri)
            album = str(raw.get("album") or raw.get("album_title") or "").strip()
            duration_ms = raw.get("duration_ms")
            try:
                dur = int(duration_ms) if duration_ms is not None else None
            except (TypeError, ValueError):
                dur = None
            mbid = str(raw.get("mbid") or raw.get("recording_mbid") or "").strip() or None
            isrc = str(raw.get("isrc") or "").strip().upper() or None
            conn.execute(
                """
                INSERT INTO friend_library_tracks
                    (uri, link_id, remote_track_id, title, artist, album, duration_ms, mbid, isrc, available, synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(uri) DO UPDATE SET
                    title = excluded.title,
                    artist = excluded.artist,
                    album = excluded.album,
                    duration_ms = excluded.duration_ms,
                    mbid = excluded.mbid,
                    isrc = excluded.isrc,
                    available = 1,
                    synced_at = excluded.synced_at
                """,
                (uri, lid, remote_id, title, artist, album, dur, mbid, isrc, ts),
            )
            upserted += 1

        if seen_uris:
            placeholders = ",".join("?" for _ in seen_uris)
            cur = conn.execute(
                f"UPDATE friend_library_tracks SET available = 0 "  # noqa: S608
                f"WHERE link_id = ? AND uri NOT IN ({placeholders}) AND available = 1",
                (lid, *seen_uris),
            )
            marked_unavailable = cur.rowcount
        else:
            cur = conn.execute(
                "UPDATE friend_library_tracks SET available = 0 WHERE link_id = ? AND available = 1",
                (lid,),
            )
            marked_unavailable = cur.rowcount
        conn.commit()
    return {"upserted": upserted, "marked_unavailable": max(0, marked_unavailable)}


def set_friend_availability(db: Any, link_id: int, available: bool) -> int:
    """Flip availability for all indexed tracks from a friend server (e.g. offline/online)."""
    ensure_schema(db)
    with db._get_connection() as conn:
        cur = conn.execute(
            "UPDATE friend_library_tracks SET available = ? WHERE link_id = ?",
            (1 if available else 0, int(link_id)),
        )
        conn.commit()
        return max(0, cur.rowcount)


def _canonical_keys(track: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str], Tuple[str, str]]:
    isrc = str(track.get("isrc") or "").strip().upper() or None
    mbid = str(track.get("mbid") or track.get("recording_mbid") or "").strip().lower() or None
    artist = re.sub(r"\s+", " ", str(track.get("artist") or track.get("artist_name") or "").strip().lower())
    title = re.sub(r"\s+", " ", str(track.get("title") or "").strip().lower())
    return isrc, mbid, (artist, title)


def merged_search(
    db: Any,
    local_tracks: Iterable[Mapping[str, Any]],
    query: str,
    *,
    include_unavailable: bool = False,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Search merged local + opted-in friend tracks with local-wins resolution."""
    ensure_schema(db)
    q = (query or "").strip().lower()
    safe_limit = max(1, min(int(limit or 50), 200))

    seen_isrc: Set[str] = set()
    seen_mbid: Set[str] = set()
    seen_name: Set[Tuple[str, str]] = set()
    merged: List[Dict[str, Any]] = []

    for loc in local_tracks:
        if not isinstance(loc, Mapping):
            continue
        title = str(loc.get("title") or "")
        artist = str(loc.get("artist") or loc.get("artist_name") or "")
        album = str(loc.get("album") or loc.get("album_title") or "")
        if q and q not in f"{title} {artist} {album}".lower():
            continue
        isrc, mbid, name_key = _canonical_keys(loc)
        if isrc:
            seen_isrc.add(isrc)
        if mbid:
            seen_mbid.add(mbid)
        if name_key[0] and name_key[1]:
            seen_name.add(name_key)
        entry = dict(loc)
        entry.setdefault("source", "local")
        entry.setdefault("available", True)
        merged.append(entry)

    avail_clause = "" if include_unavailable else "AND t.available = 1"
    pattern = f"%{q}%" if q else "%"
    with db._get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT t.uri, t.link_id, t.remote_track_id, t.title, t.artist, t.album,
                   t.duration_ms, t.mbid, t.isrc, t.available
            FROM friend_library_tracks t
            JOIN friend_library_settings s ON s.link_id = t.link_id
            WHERE s.merge_music = 1
              {avail_clause}
              AND (LOWER(t.title) LIKE ? OR LOWER(t.artist) LIKE ? OR LOWER(t.album) LIKE ?)
            ORDER BY t.available DESC, t.title ASC
            LIMIT ?
            """,
            (pattern, pattern, pattern, safe_limit * 2),
        ).fetchall()

    for uri, link_id, remote_id, title, artist, album, dur, mbid, isrc, avail in rows:
        candidate = {
            "uri": uri,
            "link_id": link_id,
            "remote_track_id": remote_id,
            "title": title,
            "artist": artist,
            "album": album,
            "duration_ms": dur,
            "mbid": mbid,
            "isrc": isrc,
            "available": bool(avail),
            "source": "friend_merged",
            "is_friend_track": True,
        }
        c_isrc, c_mbid, c_name = _canonical_keys(candidate)
        if (c_isrc and c_isrc in seen_isrc) or (c_mbid and c_mbid in seen_mbid) or (
            c_name[0] and c_name[1] and c_name in seen_name
        ):
            continue
        if c_isrc:
            seen_isrc.add(c_isrc)
        if c_mbid:
            seen_mbid.add(c_mbid)
        if c_name[0] and c_name[1]:
            seen_name.add(c_name)
        merged.append(candidate)
        if len(merged) >= safe_limit:
            break

    return merged[:safe_limit]
