"""Video playlists & Up-Next queue resolver for SoulSync Player (Web + Android/TV).

Video playlists live in player.db per profile (movies, episodes, YouTube, home
videos) and are swept automatically when a profile is deleted.

Up-Next resolution for manual playback (never used for Guide/live playback):
- Playing any TV episode returns all subsequent owned episodes in that show
  in season/episode order (crossing season boundaries seamlessly).
- Playing any movie that belongs to a TMDB collection (or a SoulSync Collection
  Studio movie collection) returns all subsequent owned movies in that
  collection ordered by release date / year.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

VIDEO_ITEM_TYPES = ("movie", "episode", "youtube", "home")
_ready: set = set()


def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS player_video_playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_player_vpl_profile "
            "ON player_video_playlists (profile_id, updated_at DESC)"
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS player_video_playlist_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_id INTEGER NOT NULL,
                position INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                item_id TEXT NOT NULL,
                title TEXT NOT NULL,
                subtitle TEXT DEFAULT '',
                artwork TEXT,
                duration_s REAL DEFAULT 0,
                parent_id TEXT,
                added_at REAL NOT NULL,
                FOREIGN KEY (playlist_id) REFERENCES player_video_playlists(id) ON DELETE CASCADE
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_player_vpl_items_pl "
            "ON player_video_playlist_items (playlist_id, position)"
        )
        conn.commit()
    _ready.add(key)


# ── Video Playlists CRUD ─────────────────────────────────────────────────

def list_playlists(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = conn.execute(
            """
            SELECT p.*,
                   COUNT(i.id) AS item_count,
                   COALESCE(SUM(i.duration_s), 0) AS total_duration_s,
                   (SELECT artwork FROM player_video_playlist_items
                    WHERE playlist_id = p.id AND artwork IS NOT NULL AND artwork != ''
                    ORDER BY position ASC LIMIT 1) AS cover_artwork
            FROM player_video_playlists p
            LEFT JOIN player_video_playlist_items i ON i.playlist_id = p.id
            WHERE p.profile_id = ?
            GROUP BY p.id
            ORDER BY p.updated_at DESC, p.id DESC
            """,
            (int(profile_id),),
        ).fetchall()
        return [dict(r) for r in rows]


def create_playlist(
    db: Any,
    profile_id: int,
    name: str,
    *,
    description: str = "",
    items: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    ensure_schema(db)
    clean_name = str(name or "").strip()[:120]
    if not clean_name:
        raise ValueError("Playlist name is required.")
    now = time.time()
    with db._get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO player_video_playlists (profile_id, name, description, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (int(profile_id), clean_name, str(description or "").strip()[:500], now, now),
        )
        pid = int(cur.lastrowid)
        conn.commit()
    if items:
        for it in items:
            add_item(db, profile_id, pid, it)
    return get_playlist(db, profile_id, pid) or {"id": pid, "name": clean_name, "items": []}


def get_playlist(db: Any, profile_id: int, playlist_id: int) -> Optional[Dict[str, Any]]:
    ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM player_video_playlists WHERE id = ? AND profile_id = ?",
            (int(playlist_id), int(profile_id)),
        ).fetchone()
        if not row:
            return None
        items = conn.execute(
            "SELECT * FROM player_video_playlist_items WHERE playlist_id = ? ORDER BY position ASC, id ASC",
            (int(playlist_id),),
        ).fetchall()
        out = dict(row)
        out["items"] = [dict(i) for i in items]
        out["item_count"] = len(out["items"])
        out["total_duration_s"] = sum(float(i.get("duration_s") or 0) for i in out["items"])
        return out


def update_playlist(
    db: Any,
    profile_id: int,
    playlist_id: int,
    *,
    name: Optional[str] = None,
    description: Optional[str] = None,
    item_order: Optional[List[int]] = None,
) -> Optional[Dict[str, Any]]:
    ensure_schema(db)
    now = time.time()
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM player_video_playlists WHERE id = ? AND profile_id = ?",
            (int(playlist_id), int(profile_id)),
        ).fetchone()
        if not row:
            return None
        if name is not None:
            clean = str(name).strip()[:120]
            if not clean:
                raise ValueError("Playlist name cannot be empty.")
            conn.execute(
                "UPDATE player_video_playlists SET name = ?, updated_at = ? WHERE id = ?",
                (clean, now, int(playlist_id)),
            )
        if description is not None:
            conn.execute(
                "UPDATE player_video_playlists SET description = ?, updated_at = ? WHERE id = ?",
                (str(description).strip()[:500], now, int(playlist_id)),
            )
        if isinstance(item_order, list) and item_order:
            for pos, entry_id in enumerate(item_order, start=1):
                conn.execute(
                    "UPDATE player_video_playlist_items SET position = ? WHERE id = ? AND playlist_id = ?",
                    (pos, int(entry_id), int(playlist_id)),
                )
            conn.execute(
                "UPDATE player_video_playlists SET updated_at = ? WHERE id = ?",
                (now, int(playlist_id)),
            )
        conn.commit()
    return get_playlist(db, profile_id, playlist_id)


def delete_playlist(db: Any, profile_id: int, playlist_id: int) -> bool:
    ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute(
            "DELETE FROM player_video_playlist_items WHERE playlist_id IN "
            "(SELECT id FROM player_video_playlists WHERE id = ? AND profile_id = ?)",
            (int(playlist_id), int(profile_id)),
        )
        cur = conn.execute(
            "DELETE FROM player_video_playlists WHERE id = ? AND profile_id = ?",
            (int(playlist_id), int(profile_id)),
        )
        conn.commit()
        return cur.rowcount > 0


def add_item(db: Any, profile_id: int, playlist_id: int, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ensure_schema(db)
    itype = str(item.get("item_type") or "").strip().lower()
    iid = str(item.get("item_id") or "").strip()
    if itype not in VIDEO_ITEM_TYPES or not iid:
        raise ValueError("item_type (movie|episode|youtube|home) and item_id are required.")
    now = time.time()
    with db._get_connection() as conn:
        owner = conn.execute(
            "SELECT id FROM player_video_playlists WHERE id = ? AND profile_id = ?",
            (int(playlist_id), int(profile_id)),
        ).fetchone()
        if not owner:
            return None
        row = conn.execute(
            "SELECT COALESCE(MAX(position), 0) FROM player_video_playlist_items WHERE playlist_id = ?",
            (int(playlist_id),),
        ).fetchone()
        pos = int(row[0] or 0) + 1
        cur = conn.execute(
            """
            INSERT INTO player_video_playlist_items
                (playlist_id, position, item_type, item_id, title, subtitle, artwork, duration_s, parent_id, added_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(playlist_id),
                pos,
                itype,
                iid,
                str(item.get("title") or "Untitled").strip()[:200],
                str(item.get("subtitle") or "").strip()[:200],
                str(item.get("artwork") or "").strip() or None,
                float(item.get("duration_s") or 0),
                str(item.get("parent_id") or "").strip() or None,
                now,
            ),
        )
        conn.execute(
            "UPDATE player_video_playlists SET updated_at = ? WHERE id = ?",
            (now, int(playlist_id)),
        )
        conn.commit()
        added = conn.execute(
            "SELECT * FROM player_video_playlist_items WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return dict(added)


def remove_item(db: Any, profile_id: int, playlist_id: int, entry_id: int) -> bool:
    ensure_schema(db)
    with db._get_connection() as conn:
        owner = conn.execute(
            "SELECT id FROM player_video_playlists WHERE id = ? AND profile_id = ?",
            (int(playlist_id), int(profile_id)),
        ).fetchone()
        if not owner:
            return False
        cur = conn.execute(
            "DELETE FROM player_video_playlist_items WHERE id = ? AND playlist_id = ?",
            (int(entry_id), int(playlist_id)),
        )
        if cur.rowcount > 0:
            conn.execute(
                "UPDATE player_video_playlists SET updated_at = ? WHERE id = ?",
                (time.time(), int(playlist_id)),
            )
        conn.commit()
        return cur.rowcount > 0


# ── Up-Next resolver (TV next episodes & Movie collection next films) ────

def resolve_up_next(vdb: Any, item_type: str, item_id: int, *, limit: int = 20) -> Dict[str, Any]:
    """Return ordered upcoming owned items for manual playback of a TV episode
    or a movie belonging to a collection."""
    kind = str(item_type or "").strip().lower()
    cap = max(1, min(50, int(limit or 20)))

    if kind == "episode":
        with vdb._get_connection() as conn:
            cur = conn.execute(
                """
                SELECT e.id, e.show_id, e.season_number, e.episode_number,
                       s.title AS show_title
                FROM episodes e
                JOIN shows s ON s.id = e.show_id
                WHERE e.id = ?
                """,
                (int(item_id),),
            ).fetchone()
            if not cur:
                return {"reason": "none", "items": []}
            cur_s = int(cur["season_number"] or 0)
            cur_e = int(cur["episode_number"] or 0)
            # exclude specials (season 0) unless currently playing a special
            special_clause = "" if cur_s == 0 else "AND e.season_number > 0"
            rows = conn.execute(
                f"""
                SELECT e.id, e.show_id, e.season_number, e.episode_number,
                       e.title, e.runtime_minutes
                FROM episodes e
                WHERE e.show_id = ?
                  AND e.has_file = 1
                  {special_clause}
                  AND (e.season_number > ? OR (e.season_number = ? AND e.episode_number > ?))
                ORDER BY e.season_number ASC, e.episode_number ASC
                LIMIT ?
                """,  # noqa: S608 - static clause only
                (int(cur["show_id"]), cur_s, cur_s, cur_e, cap),
            ).fetchall()
            show_title = str(cur["show_title"] or "")
            items = [
                {
                    "item_type": "episode",
                    "item_id": str(r["id"]),
                    "title": show_title or str(r["title"] or ""),
                    "subtitle": f"S{int(r['season_number'] or 0)} E{int(r['episode_number'] or 0)}"
                    + (f" · {r['title']}" if r["title"] else ""),
                    "artwork": f"/api/video/poster/show/{cur['show_id']}",
                    "duration_s": float((r["runtime_minutes"] or 0) * 60),
                    "parent_id": str(cur["show_id"]),
                }
                for r in rows
            ]
            return {"reason": "next_episode", "label": show_title, "items": items}

    if kind == "movie":
        with vdb._get_connection() as conn:
            cur = conn.execute(
                """
                SELECT id, title, year, release_date, tmdb_collection_id, tmdb_collection_name
                FROM movies WHERE id = ?
                """,
                (int(item_id),),
            ).fetchone()
            if not cur:
                return {"reason": "none", "items": []}

            col_id = cur["tmdb_collection_id"]
            col_name = str(cur["tmdb_collection_name"] or "").strip()
            ordered_movies: List[Any] = []

            if col_id:
                ordered_movies = conn.execute(
                    """
                    SELECT id, title, year, release_date, runtime_minutes
                    FROM movies
                    WHERE tmdb_collection_id = ? AND has_file = 1
                    ORDER BY COALESCE(NULLIF(release_date, ''), printf('%04d-01-01', COALESCE(year, 9999))) ASC,
                             id ASC
                    """,
                    (col_id,),
                ).fetchall()

            # Fallback: SoulSync Collection Studio movie collection if no TMDB collection
            if not ordered_movies:
                try:
                    sc = conn.execute(
                        """
                        SELECT c.id, c.name
                        FROM studio_collections c
                        JOIN studio_collection_items ci ON ci.collection_id = c.id
                        WHERE c.media_type = 'movie' AND ci.item_id = ?
                        ORDER BY c.id ASC LIMIT 1
                        """,
                        (int(item_id),),
                    ).fetchone()
                    if sc:
                        col_name = str(sc["name"] or "")
                        ordered_movies = conn.execute(
                            """
                            SELECT m.id, m.title, m.year, m.release_date, m.runtime_minutes
                            FROM studio_collection_items ci
                            JOIN movies m ON m.id = ci.item_id
                            WHERE ci.collection_id = ? AND m.has_file = 1
                            ORDER BY COALESCE(NULLIF(m.release_date, ''), printf('%04d-01-01', COALESCE(m.year, 9999))) ASC,
                                     m.id ASC
                            """,
                            (int(sc["id"]),),
                        ).fetchall()
                except Exception:  # noqa: BLE001 - studio_collections table may not exist in minimal DBs
                    ordered_movies = []

            if not ordered_movies:
                return {"reason": "none", "items": []}

            ids = [int(m["id"]) for m in ordered_movies]
            if int(item_id) not in ids:
                return {"reason": "none", "items": []}
            # another copy of this movie (a 4k one in its own library), or of one
            # already in line, is not what plays next
            def same(m):
                return (str(m["title"] or "").strip().casefold(), m["year"])
            here = ids.index(int(item_id))
            seen, after = {same(m) for m in ordered_movies[: here + 1]}, []
            for m in ordered_movies[here + 1 :]:
                if same(m) not in seen:
                    seen.add(same(m))
                    after.append(m)
            after = after[:cap]
            items = [
                {
                    "item_type": "movie",
                    "item_id": str(m["id"]),
                    "title": str(m["title"] or ""),
                    "subtitle": str(m["year"]) if m["year"] else col_name,
                    "artwork": f"/api/video/poster/movie/{m['id']}",
                    "duration_s": float((m["runtime_minutes"] or 0) * 60),
                    "parent_id": None,
                }
                for m in after
            ]
            return {"reason": "collection", "label": col_name, "items": items}

    return {"reason": "none", "items": []}
