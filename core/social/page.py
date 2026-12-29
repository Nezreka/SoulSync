"""what a profile page adds to the snapshot it was handed: a song says which of
yours it is, an album has its cover, and the artists you share have faces.

a snapshot only carries names, numbers and MusicBrainz ids. everything here
comes from your own library, under your own rights, so two people looking at
the same page may well see different things to play.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from core.text.normalize import artist_name_key
from core.social import telemetry

SONGS = 20
SHARED = 60
GENRES = 6

_MBID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _title(value: Any) -> str:
    from core.text.normalize import normalize_for_comparison
    return normalize_for_comparison(str(value or ""))


def group_cover(mbid: Any) -> Optional[str]:
    """the cover of an album you don't have, from the Cover Art Archive. only
    a real id gets into the address: somebody else sent it"""
    text = str(mbid or "").lower()
    return f"https://coverartarchive.org/release-group/{text}/front-250" if _MBID.fullmatch(text) else None


def songs(db: Any, tracks: Any, *, scope: Any, hide_explicit: bool, limit: int = SONGS) -> List[Dict[str, Any]]:
    """their most played songs the way a playlist has its songs: with the
    track of yours each one plays, or why it can't"""
    from core.player.playlists import _matched

    rows = [t for t in (tracks if isinstance(tracks, list) else [])
            if isinstance(t, dict) and t.get("title") and t.get("artist")][:limit]
    if not rows:
        return []
    ids, ok, explicit, facts = _matched(
        db, [{"track_name": str(t["title"]), "artist_name": str(t["artist"]),
              "album_name": str(t.get("album") or ""), "extra_data": None} for t in rows],
        scope=scope, hide_explicit=hide_explicit, playlist_id=0)
    out = []
    for n, (t, tid) in enumerate(zip(rows, ids, strict=True)):
        plays = tid is not None and tid in ok
        fact = (facts.get(tid) if plays else None) or {}
        out.append({
            "position": n + 1, "play_count": int(t.get("play_count") or 0),
            "title": str(t["title"]), "artist": str(t["artist"]), "album": str(t.get("album") or ""),
            "duration_ms": fact.get("duration_ms") or int(t.get("duration_ms") or 0),
            "track_id": tid if plays else None,
            "album_id": fact.get("album_id"), "artist_id": fact.get("artist_id"),
            "image_url": None if fact.get("album_id") else group_cover(t.get("release_group_mbid")),
            "unplayable": None if plays else "explicit" if n in explicit else "missing"})
    return out


def albums(db: Any, rows: Any) -> List[Dict[str, Any]]:
    """each album with your copy of it and a cover: by its release group,
    else by its title and artist"""
    from core.library2.sql_util import owned_sql

    rows = [a for a in (rows if isinstance(rows, list) else []) if isinstance(a, dict) and a.get("title")]
    keys = sorted({k for k in (artist_name_key(str(a.get("artist") or "")) for a in rows) if k})
    groups = sorted({str(a["release_group_mbid"]) for a in rows if a.get("release_group_mbid")})
    if not rows:
        return []
    have = f"({owned_sql('album', 'al')})"
    mine: Dict[Any, int] = {}
    with db._get_connection() as conn:
        for name, title, album_id in conn.execute(
                f"""SELECT ar.name_key, al.title, al.id FROM lib2_artists ar
                    JOIN lib2_albums al ON al.primary_artist_id = ar.id
                    WHERE ar.name_key IN ({','.join('?' * len(keys))}) AND {have} ORDER BY al.id""",
                keys) if keys else ():
            mine.setdefault((name, _title(title)), int(album_id))
        for group, album_id in conn.execute(
                f"""SELECT al.musicbrainz_release_group_id, al.id FROM lib2_albums al
                    WHERE al.musicbrainz_release_group_id IN ({','.join('?' * len(groups))}) AND {have}
                    ORDER BY al.id""", groups) if groups else ():
            mine.setdefault(group, int(album_id))
    out = []
    for a in rows:
        album_id = (mine.get(a.get("release_group_mbid"))
                    or mine.get((artist_name_key(str(a.get("artist") or "")), _title(a["title"]))))
        out.append({**a, "album_id": album_id,
                    "image_url": None if album_id else group_cover(a.get("release_group_mbid"))})
    return out


def _plays_by_name(snapshot: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """an artist's plays in the longest period that names them"""
    out: Dict[str, int] = {}
    for period in telemetry.PERIODS:
        for a in ((snapshot or {}).get(period) or {}).get("top_artists") or []:
            if isinstance(a, dict) and a.get("name"):
                name = telemetry.normalize_name(a["name"])
                out[name] = max(out.get(name, 0), int(a.get("play_count") or 0))
    return out


def shared_artists(db: Any, names: Sequence[str], mine: Optional[Dict[str, Any]],
                   theirs: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """the artists you both play, the ones you both play a lot first"""
    from core.player import explore

    yours, others = _plays_by_name(mine), _plays_by_name(theirs)
    rows = [{"name": n, "mine": yours.get(telemetry.normalize_name(n), 0),
             "theirs": others.get(telemetry.normalize_name(n), 0)} for n in dict.fromkeys(names)]
    rows.sort(key=lambda r: (-min(r["mine"], r["theirs"]), -(r["mine"] + r["theirs"]), r["name"].casefold()))
    ways = {p["name"]: p for p in explore.people(db, [r["name"] for r in rows[:SHARED]])}
    return [{**r, **{k: (ways.get(r["name"]) or {}).get(k) for k in ("artist_id", "image_url", "key")}}
            for r in rows[:SHARED]]


def shared_genres(mine: Optional[Dict[str, Any]], theirs: Optional[Dict[str, Any]]) -> List[str]:
    """where your tastes meet: genres that are a good part of both"""
    best: Dict[str, float] = {}
    said: Dict[str, str] = {}
    for period in telemetry.PERIODS:
        a, b = ({telemetry.normalize_name(g["name"]): (str(g["name"]), float(g.get("share") or 0))
                 for g in ((s or {}).get(period) or {}).get("top_genres") or []
                 if isinstance(g, dict) and g.get("name")} for s in (mine, theirs))
        for key in a.keys() & b.keys():
            best[key] = max(best.get(key, 0.0), min(a[key][1], b[key][1]))
            said.setdefault(key, b[key][0])
    return [said[k] for k in sorted(best, key=lambda k: (-best[k], k))[:GENRES] if best[k] > 0]


def playing(db: Any, presence: Optional[Dict[str, Any]], *, scope: Any, hide_explicit: bool) -> Optional[Dict[str, Any]]:
    """what they're playing, with your copy of it and its cover"""
    if not presence:
        return presence
    found = songs(db, [{"title": presence.get("track_title"), "artist": presence.get("artist_name"),
                        "album": presence.get("album_name"), "duration_ms": presence.get("duration_ms"),
                        "release_group_mbid": presence.get("release_group_mbid")}],
                  scope=scope, hide_explicit=hide_explicit, limit=1)
    return {**{k: v for k, v in presence.items() if k != "release_group_mbid"}, "song": found[0] if found else None}


__all__ = ["albums", "group_cover", "playing", "shared_artists", "shared_genres", "songs"]
