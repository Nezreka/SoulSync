"""Non-downloading Catalog Favorites & Pre-Release Wait Countdowns.

- **Catalog Favorites:** Lets a profile bookmark unowned catalog albums,
  playlists, or artists without adding them to the download Wishlist.
- **Release Waits:** Lets a profile pre-add announced future albums with a
  countdown badge (``days_until``) and optional release-day auto-wishlisting.
"""

from __future__ import annotations

from datetime import date
import json
import time
from typing import Any, Dict, List, Optional

VALID_FAVORITE_KINDS = frozenset({"album", "artist", "playlist"})


def ensure_tables(cursor: Any) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS catalog_favorites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            external_key TEXT NOT NULL,
            title TEXT NOT NULL,
            subtitle TEXT NOT NULL DEFAULT '',
            image_url TEXT NOT NULL DEFAULT '',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL,
            UNIQUE(profile_id, kind, external_key)
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_catalog_favorites_profile "
        "ON catalog_favorites (profile_id, kind, created_at DESC)"
    )
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS release_waits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id INTEGER NOT NULL,
            release_group_mbid TEXT NOT NULL,
            title TEXT NOT NULL,
            artist TEXT NOT NULL,
            release_date TEXT NOT NULL,
            image_url TEXT NOT NULL DEFAULT '',
            auto_wishlist INTEGER NOT NULL DEFAULT 1,
            triggered_at REAL,
            created_at REAL NOT NULL,
            UNIQUE(profile_id, release_group_mbid)
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_release_waits_due "
        "ON release_waits (triggered_at, release_date)"
    )


def _init(db: Any) -> None:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        conn.commit()


# ── Catalog Favorites ────────────────────────────────────────────────────────

def list_catalog_favorites(db: Any, profile_id: int, *, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    _init(db)
    pid = int(profile_id)
    with db._get_connection() as conn:
        if kind and kind in VALID_FAVORITE_KINDS:
            rows = conn.execute(
                "SELECT id, kind, external_key, title, subtitle, image_url, metadata_json, created_at "
                "FROM catalog_favorites WHERE profile_id = ? AND kind = ? ORDER BY created_at DESC",
                (pid, kind),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, kind, external_key, title, subtitle, image_url, metadata_json, created_at "
                "FROM catalog_favorites WHERE profile_id = ? ORDER BY created_at DESC",
                (pid,),
            ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            meta = json.loads(r[6] or "{}")
        except ValueError:
            meta = {}
        out.append({
            "id": int(r[0]),
            "kind": str(r[1]),
            "external_key": str(r[2]),
            "title": str(r[3]),
            "subtitle": str(r[4]),
            "image_url": str(r[5]),
            "metadata": meta,
            "created_at": float(r[7]),
        })
    return out


def add_catalog_favorite(
    db: Any,
    profile_id: int,
    *,
    kind: str,
    external_key: str,
    title: str,
    subtitle: str = "",
    image_url: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    _init(db)
    clean_kind = str(kind or "").strip().lower()
    if clean_kind not in VALID_FAVORITE_KINDS:
        raise ValueError(f"Unsupported favorite kind: {kind!r}")
    clean_key = str(external_key or "").strip()[:200]
    clean_title = str(title or "").strip()[:240]
    if not clean_key or not clean_title:
        raise ValueError("external_key and title are required")
    now = time.time()
    meta_str = json.dumps(metadata or {})
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO catalog_favorites "
            "(profile_id, kind, external_key, title, subtitle, image_url, metadata_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id, kind, external_key) DO UPDATE SET "
            "title = excluded.title, subtitle = excluded.subtitle, "
            "image_url = excluded.image_url, metadata_json = excluded.metadata_json",
            (int(profile_id), clean_kind, clean_key, clean_title,
             str(subtitle or "")[:240], str(image_url or "")[:512], meta_str, now),
        )
        row_id = conn.execute(
            "SELECT id FROM catalog_favorites WHERE profile_id = ? AND kind = ? AND external_key = ?",
            (int(profile_id), clean_kind, clean_key),
        ).fetchone()[0]
        conn.commit()
    return {
        "id": int(row_id),
        "kind": clean_kind,
        "external_key": clean_key,
        "title": clean_title,
        "subtitle": str(subtitle or "")[:240],
        "image_url": str(image_url or "")[:512],
        "metadata": metadata or {},
        "created_at": now,
    }


def remove_catalog_favorite(db: Any, profile_id: int, *, kind: str, external_key: str) -> bool:
    _init(db)
    with db._get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM catalog_favorites WHERE profile_id = ? AND kind = ? AND external_key = ?",
            (int(profile_id), str(kind).strip().lower(), str(external_key).strip()),
        )
        conn.commit()
        return cur.rowcount > 0


# ── Release Waits (Pre-Release Countdown Badges) ─────────────────────────────

def _parse_iso_date(raw: str) -> Optional[date]:
    text = str(raw or "").strip()
    if len(text) == 4 and text.isdigit():
        text = f"{text}-01-01"
    elif len(text) == 7 and text[4] == "-":
        text = f"{text}-01"
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def days_until_release(release_date: str, *, today: Optional[date] = None) -> Optional[int]:
    parsed = _parse_iso_date(release_date)
    if parsed is None:
        return None
    ref = today or date.today()
    return (parsed - ref).days


def list_release_waits(
    db: Any, profile_id: int, *, include_triggered: bool = False, today: Optional[date] = None,
) -> List[Dict[str, Any]]:
    _init(db)
    pid = int(profile_id)
    with db._get_connection() as conn:
        clause = "" if include_triggered else "AND triggered_at IS NULL"
        rows = conn.execute(
            f"SELECT id, release_group_mbid, title, artist, release_date, image_url, auto_wishlist, triggered_at, created_at "
            f"FROM release_waits WHERE profile_id = ? {clause} ORDER BY release_date ASC, id ASC",
            (pid,),
        ).fetchall()
    return [
        {
            "id": int(r[0]),
            "release_group_mbid": str(r[1]),
            "title": str(r[2]),
            "artist": str(r[3]),
            "release_date": str(r[4]),
            "days_until": days_until_release(str(r[4]), today=today),
            "image_url": str(r[5]),
            "auto_wishlist": bool(r[6]),
            "triggered_at": float(r[7]) if r[7] is not None else None,
            "created_at": float(r[8]),
        }
        for r in rows
    ]


def add_release_wait(
    db: Any,
    profile_id: int,
    *,
    release_group_mbid: str,
    title: str,
    artist: str,
    release_date: str,
    image_url: str = "",
    auto_wishlist: bool = True,
) -> Dict[str, Any]:
    _init(db)
    rg = str(release_group_mbid or "").strip().lower()
    parsed = _parse_iso_date(release_date)
    if not rg or not str(title or "").strip() or parsed is None:
        raise ValueError("release_group_mbid, title, and a valid ISO release_date are required")
    iso_str = parsed.isoformat()
    now = time.time()
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO release_waits "
            "(profile_id, release_group_mbid, title, artist, release_date, image_url, auto_wishlist, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id, release_group_mbid) DO UPDATE SET "
            "title = excluded.title, artist = excluded.artist, release_date = excluded.release_date, "
            "image_url = excluded.image_url, auto_wishlist = excluded.auto_wishlist",
            (int(profile_id), rg, str(title).strip()[:240], str(artist or "").strip()[:240],
             iso_str, str(image_url or "")[:512], 1 if auto_wishlist else 0, now),
        )
        row_id = conn.execute(
            "SELECT id FROM release_waits WHERE profile_id = ? AND release_group_mbid = ?",
            (int(profile_id), rg),
        ).fetchone()[0]
        conn.commit()
    return {
        "id": int(row_id),
        "release_group_mbid": rg,
        "title": str(title).strip()[:240],
        "artist": str(artist or "").strip()[:240],
        "release_date": iso_str,
        "days_until": days_until_release(iso_str),
        "image_url": str(image_url or "")[:512],
        "auto_wishlist": bool(auto_wishlist),
        "triggered_at": None,
        "created_at": now,
    }


def remove_release_wait(db: Any, profile_id: int, release_group_mbid: str) -> bool:
    _init(db)
    with db._get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM release_waits WHERE profile_id = ? AND release_group_mbid = ?",
            (int(profile_id), str(release_group_mbid).strip().lower()),
        )
        conn.commit()
        return cur.rowcount > 0


def due_release_waits(db: Any, *, today: Optional[date] = None) -> List[Dict[str, Any]]:
    """Return all un-triggered release waits with ``auto_wishlist = 1`` whose
    release date is today or earlier."""
    _init(db)
    cutoff = (today or date.today()).isoformat()
    with db._get_connection() as conn:
        rows = conn.execute(
            "SELECT id, profile_id, release_group_mbid, title, artist, release_date, image_url "
            "FROM release_waits WHERE triggered_at IS NULL AND auto_wishlist = 1 AND release_date <= ?",
            (cutoff,),
        ).fetchall()
    return [
        {
            "id": int(r[0]),
            "profile_id": int(r[1]),
            "release_group_mbid": str(r[2]),
            "title": str(r[3]),
            "artist": str(r[4]),
            "release_date": str(r[5]),
            "image_url": str(r[6]),
        }
        for r in rows
    ]


def mark_release_wait_triggered(db: Any, wait_id: int) -> None:
    _init(db)
    with db._get_connection() as conn:
        conn.execute("UPDATE release_waits SET triggered_at = ? WHERE id = ?", (time.time(), int(wait_id)))
        conn.commit()
