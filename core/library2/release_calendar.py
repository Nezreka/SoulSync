"""The music release calendar: your artists' releases around today.

Every library artist's catalogue is already in lib2_albums (the library's own
albums, and the discography the Discography Refresh job fills in), with its
release date. So a window of days is one indexed query, with no hosted feed
and no new crawler: what's out lately and what's coming, for the artists you
have or watch.

Each release says where it stands for you:

- ``owned``: a file of it is in the library
- ``wanted``: it's monitored, so the wishlist gets it (on release day, for one
  that isn't out yet)
- ``upcoming``: not out yet, and nothing set to get it
- ``missing``: out, not owned, not wanted

Beside the catalogue, the daily MusicBrainz sweep (core/library2/release_sweep)
adds what your artists have announced or just put out that the catalogue
hasn't seen yet. One the catalogue already has (the same release group, or
the same artist and title) shows once, as the catalogue's.

Only exact dates (YYYY-MM-DD) are placed: a year alone can't be put on a day.
Read only.
"""

from __future__ import annotations

import re
import unicodedata

from datetime import date, timedelta
from typing import Any, Dict, List, Optional

MAX_DAYS = 400
TYPES = ("album", "ep", "single")
SCOPES = ("all", "watchlist")


def _day(value: Any, fallback: date) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return fallback


def _plain(text: Any) -> str:
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"\s*[(\[][^)\]]*[)\]]", " ", text)
    return re.sub(r"[\W_]+", " ", text).strip()


def cover_for(image_url: Any, release_group: Any) -> Optional[str]:
    """a release's cover: its own, else what the Cover Art Archive has for it"""
    if image_url:
        return str(image_url)
    group = str(release_group or "").strip()
    return f"https://coverartarchive.org/release-group/{group}/front-250" if len(group) == 36 else None


def coming_for(conn, artist_id: int, today: Optional[date] = None) -> List[Dict[str, Any]]:
    """What one artist has announced, soonest first: the calendar's releases
    dated after today, for the artist's page. The shared library's intent is
    read the way the calendar reads it, per profile."""
    from core.library2.sql_util import monitored_sql, owned_sql

    today = today or date.today()
    last = today + timedelta(days=MAX_DAYS)
    marks = ",".join("?" for _ in TYPES)
    rows = conn.execute(
        f"SELECT al.id, al.title, al.album_type, al.release_date, al.image_url, ar.name, "
        f"       al.musicbrainz_release_group_id, "
        f"       CASE WHEN {monitored_sql('album', 'al')}=1 THEN 1 ELSE 0 END, "
        f"       CASE WHEN {owned_sql('album', 'al')} THEN 1 ELSE 0 END "
        f"FROM lib2_albums al JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
        f"WHERE al.primary_artist_id = ? AND al.release_date > ? AND al.release_date <= ? "
        f"  AND length(al.release_date) >= 10 AND LOWER(COALESCE(al.album_type, 'album')) IN ({marks})",
        (int(artist_id), f"{today.isoformat()}~", last.isoformat(), *TYPES)).fetchall()
    out, seen = [], set()
    for r in rows:
        key = (_plain(r[1]), str(r[3])[:10])
        if key in seen:
            continue
        seen.add(key)
        out.append({"id": int(r[0]), "title": r[1], "type": str(r[2] or "album").lower(),
                    "date": str(r[3])[:10], "image_url": cover_for(r[4], r[6]),
                    "artist_id": int(artist_id), "artist_name": r[5],
                    "state": "owned" if r[8] else "wanted" if r[7] else "upcoming"})
    out += [{k: v for k, v in rel.items() if k != "on_watchlist"}
            for rel in _swept(conn, today + timedelta(days=1), last, today, "all", out,
                              yours=f"ar.id = {int(artist_id)}")]
    return sorted(out, key=lambda r: (r["date"], str(r["title"]).lower()))


def _swept(conn, first: date, last: date, today: date, scope: str,
           known: List[Dict[str, Any]], yours: str = "1=1") -> List[Dict[str, Any]]:
    """The sweep's releases in the window that the catalogue doesn't have."""
    from core.library2.release_sweep import ensure_table
    from core.library2.sql_util import monitored_sql
    try:
        ensure_table(conn)
        rows = conn.execute(
            "SELECT release_group_mbid, artist_mbid, title, primary_type, release_date "
            "FROM music_release_calendar WHERE release_date >= ? AND release_date <= ?",
            (first.isoformat(), last.isoformat())).fetchall()
    except Exception:  # noqa: BLE001 - no sweep yet: the catalogue alone
        return []
    if not rows:
        return []
    # both spellings, so the plain column's index serves the lookup
    mbids = sorted({v for r in rows for v in (str(r[1]).lower(), str(r[1]).upper())})
    artists: Dict[str, Dict[str, Any]] = {}
    for start in range(0, len(mbids), 500):
        chunk = mbids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        for a in conn.execute(
                f"SELECT ar.id, ar.name, LOWER(ar.musicbrainz_id), "
                f"CASE WHEN {monitored_sql('artist', 'ar')}=1 THEN 1 ELSE 0 END "
                f"FROM lib2_artists ar WHERE ar.musicbrainz_id IN ({marks}) AND {yours}", chunk):
            artists.setdefault(a[2], {"id": int(a[0]), "name": a[1], "watched": bool(a[3])})
    # what the catalogue already has, at any date (it and MusicBrainz can be a
    # day apart): by release group, and by artist + title
    rgs = sorted({v for r in rows for v in (str(r[0]).lower(), str(r[0]).upper())})
    groups = set()
    for start in range(0, len(rgs), 500):
        chunk = rgs[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        groups |= {str(g[0]).lower() for g in conn.execute(
            f"SELECT musicbrainz_release_group_id FROM lib2_albums "
            f"WHERE musicbrainz_release_group_id IN ({marks})", chunk)}
    artist_ids = sorted({a["id"] for a in artists.values()})
    titles = {(r["artist_id"], _plain(r["title"])) for r in known}
    for start in range(0, len(artist_ids), 500):
        chunk = artist_ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        titles |= {(int(t[0]), _plain(t[1])) for t in conn.execute(
            f"SELECT primary_artist_id, title FROM lib2_albums WHERE primary_artist_id IN ({marks})", chunk)}
    out = []
    for rg, artist_mbid, title, kind, day in rows:
        artist = artists.get(str(artist_mbid).lower())
        if not artist or str(rg).lower() in groups or (artist["id"], _plain(title)) in titles:
            continue
        if scope == "watchlist" and not artist["watched"]:
            continue
        out.append({
            "id": f"mb-{rg}",
            "title": title,
            "type": str(kind or "album").lower(),
            "date": day,
            "image_url": cover_for(None, rg),
            "artist_id": artist["id"],
            "artist_name": artist["name"],
            "on_watchlist": artist["watched"],
            "state": "missing" if day <= today.isoformat() else "upcoming",
            "musicbrainz_release_group_id": str(rg),
        })
        titles.add((artist["id"], _plain(title)))
    return out


def read_window(conn, *, start: Any = None, days: Any = 7, scope: str = "all",
                today: Optional[date] = None) -> Dict[str, Any]:
    """Releases dated from ``start`` for ``days`` days.

    ``scope`` ``all``: artists you own something by, or watch; ``watchlist``:
    the artists on your watchlist (monitored) only."""
    from core.library2.sql_util import monitored_sql, owned_sql

    today = today or date.today()
    first = _day(start, today)
    try:
        span = max(1, min(int(days), MAX_DAYS))
    except (TypeError, ValueError):
        span = 7
    last = first + timedelta(days=span - 1)
    scope = scope if scope in SCOPES else "all"

    owned_album = owned_sql("album", "al")
    album_wanted = monitored_sql("album", "al")
    artist_watched = monitored_sql("artist", "ar")
    # an artist you have something by: one of their albums is owned. the
    # catalogue holds every guest and producer too, and the calendar is for
    # the artists that are yours
    yours = (f"({artist_watched}=1 OR EXISTS (SELECT 1 FROM lib2_albums own "
             f"WHERE own.primary_artist_id = ar.id AND {owned_sql('album', 'own')}))")
    who = f"{artist_watched}=1" if scope == "watchlist" else yours
    marks = ",".join("?" for _ in TYPES)
    rows = conn.execute(
        f"SELECT al.id, al.title, al.album_type, al.release_date, al.image_url, "
        f"       al.musicbrainz_release_group_id AS release_group, ar.id AS artist_id, ar.name AS artist_name, "
        f"       CASE WHEN {owned_album} THEN 1 ELSE 0 END AS owned, "
        f"       CASE WHEN {album_wanted}=1 THEN 1 ELSE 0 END AS wanted, "
        f"       CASE WHEN {artist_watched}=1 THEN 1 ELSE 0 END AS watched "
        f"FROM lib2_albums al JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
        f"WHERE al.release_date >= ? AND al.release_date <= ? "
        f"  AND length(al.release_date) = 10 "
        f"  AND LOWER(COALESCE(al.album_type, 'album')) IN ({marks}) "
        f"  AND {who} "
        f"ORDER BY al.release_date, ar.name COLLATE NOCASE, al.title COLLATE NOCASE",
        (first.isoformat(), last.isoformat(), *TYPES)).fetchall()

    releases: List[Dict[str, Any]] = []
    seen = set()
    for r in rows:
        row = dict(r) if hasattr(r, "keys") else dict(zip(
            ("id", "title", "album_type", "release_date", "image_url", "release_group", "artist_id",
             "artist_name", "owned", "wanted", "watched"), r, strict=True))
        # one release per artist, title and day (the catalogue can hold two
        # editions of one release on the same date)
        key = (row["artist_id"], str(row["title"] or "").strip().lower(), row["release_date"])
        if key in seen:
            continue
        seen.add(key)
        out_yet = row["release_date"] <= today.isoformat()
        state = ("owned" if row["owned"] else "wanted" if row["wanted"]
                 else "missing" if out_yet else "upcoming")
        releases.append({
            "id": int(row["id"]),
            "title": row["title"],
            "type": str(row["album_type"] or "album").lower(),
            "date": row["release_date"],
            "image_url": cover_for(row["image_url"], row["release_group"]),
            "artist_id": int(row["artist_id"]),
            "artist_name": row["artist_name"],
            "on_watchlist": bool(row["watched"]),
            "state": state,
        })

    # the sweep's releases follow the same rule: only artists that are yours
    # in this library (an own-library profile never sees the admin's)
    releases += _swept(conn, first, last, today, scope, releases, yours)
    releases.sort(key=lambda r: (r["date"], str(r["artist_name"] or "").lower(), str(r["title"] or "").lower()))

    counts: Dict[str, int] = {}
    for rel in releases:
        counts[rel["state"]] = counts.get(rel["state"], 0) + 1
    return {
        "today": today.isoformat(),
        "start": first.isoformat(),
        "end": last.isoformat(),
        "days": span,
        "scope": scope,
        "total": len(releases),
        "counts": counts,
        "releases": releases,
    }
