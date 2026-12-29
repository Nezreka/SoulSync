"""the §3.1 stats_snapshot, built from a profile's own listening stats.

the stable surfaces are the ones everything else reads: the
listening_history table in the music database (scoped to the profile's
pile by core/listening_scope.listening_owner) and the lib2 catalogue
rows a play links to, which carry the MusicBrainz ids and genres.

privacy, honestly: listening_history has no per-play private flag to
filter on, because it never needed one — a private session's plays are
not recorded at all (core/personalized/listening_privacy.py: while it's
on, the web player's plays aren't recorded), and a play from a playlist
set to "don't count plays" (mirrored_playlists.private_plays) is kept
out by private_context at record time. so a snapshot over
listening_history excludes private sessions and excluded playlists by
construction. plays carry no playlist id, so nothing more can be
excluded after the fact.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("social.snapshots")

DAYS_30D = 30
DAYS_6M = 180
MAX_ARTISTS = 25
MAX_TRACKS_30D = 100
MAX_TRACKS_6M = 50
MAX_GENRES = 20
MAX_ALBUMS = 12
ARTIST_GENRES = 5


def _genre_names(raw: Any) -> List[str]:
    """genre names from a lib2 genres field (a JSON list), the way
    core/player/playlist_catalog.py reads them"""
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            items = json.loads(raw)
        except ValueError:
            items = raw.split(",")
    else:
        return []
    if not isinstance(items, list):
        return []
    out: List[str] = []
    for g in items:
        name = str((g.get("name") if isinstance(g, dict) else g) or "").strip()
        if name and name.casefold() not in {x.casefold() for x in out}:
            out.append(name)
    return out


def _period(conn, owner: int, since: str, max_tracks: int) -> Dict[str, Any]:
    from core.listening_scope import total_play_ms_sql

    where = "WHERE lh.profile_id = ? AND lh.played_at >= ?"
    args = (owner, since)
    overview = conn.execute(
        f"""WITH plays AS MATERIALIZED (
                SELECT artist, album, title, duration_ms, lib2_track_id
                FROM listening_history lh {where})
            SELECT COUNT(*), {total_play_ms_sql('plays')}, COUNT(DISTINCT artist)
            FROM plays""", args).fetchone()
    play_count = int(overview[0] or 0)
    minutes = int(round((overview[1] or 0) / 60000.0))
    unique_artists = int(overview[2] or 0)

    artist_rows = conn.execute(
        f"""SELECT lh.artist AS name, COUNT(*) AS plays
            FROM listening_history lh {where}
              AND lh.artist IS NOT NULL AND lh.artist != ''
            GROUP BY lh.artist ORDER BY plays DESC, lh.artist LIMIT ?""",
        (*args, MAX_ARTISTS)).fetchall()
    # the catalogue's word on each artist: its mbid and genres, matched
    # through the albums the plays link to, then by name for the rest
    enrichment: Dict[str, Dict[str, Any]] = {}
    if artist_rows:
        names = [r[0] for r in artist_rows]
        marks = ",".join("?" * len(names))
        for name, mbid, genres in conn.execute(
                f"""SELECT ar.name, ar.musicbrainz_id, ar.genres FROM lib2_artists ar
                    WHERE LOWER(ar.name) IN ({marks})""",  # noqa: S608 - placeholders only
                [n.lower() for n in names]).fetchall():
            enrichment.setdefault(str(name).casefold(),
                                  {"mbid": mbid or "", "genres": _genre_names(genres)})
    top_artists: List[Dict[str, Any]] = []
    for name, plays in artist_rows:
        entry: Dict[str, Any] = {"name": str(name), "play_count": int(plays)}
        extra = enrichment.get(str(name).casefold()) or {}
        if extra.get("mbid"):
            entry["mbid"] = str(extra["mbid"])
        if extra.get("genres"):
            entry["genres"] = extra["genres"][:ARTIST_GENRES]
        top_artists.append(entry)

    top_tracks: List[Dict[str, Any]] = []
    for title, artist, album, plays, mbid, rg_mbid, ms in conn.execute(
            f"""SELECT lh.title, lh.artist, lh.album, COUNT(*) AS plays,
                       MAX(t.musicbrainz_id), MAX(al.musicbrainz_release_group_id),
                       MAX(COALESCE(NULLIF(lh.duration_ms, 0), t.duration))
                FROM listening_history lh
                LEFT JOIN lib2_tracks t ON t.id = lh.lib2_track_id
                LEFT JOIN lib2_albums al ON al.id = t.album_id
                {where}
                GROUP BY lh.title, lh.artist, lh.album
                ORDER BY plays DESC, lh.title LIMIT ?""",
            (*args, max_tracks)).fetchall():
        entry = {"title": str(title or ""), "artist": str(artist or ""),
                 "album": str(album or ""), "duration_ms": int(ms or 0),
                 "play_count": int(plays)}
        if mbid:
            entry["recording_mbid"] = str(mbid)
        if rg_mbid:
            entry["release_group_mbid"] = str(rg_mbid)
        top_tracks.append(entry)

    # genre shares over the plays that link to a catalogue album: the
    # album's genres are what a play's genre means everywhere else here
    genre_plays: Dict[str, int] = {}
    genre_total = 0
    for genres, plays in conn.execute(
            f"""SELECT al.genres, COUNT(*) FROM listening_history lh
                JOIN lib2_tracks t ON t.id = lh.lib2_track_id
                JOIN lib2_albums al ON al.id = t.album_id
                {where} GROUP BY al.genres""", args).fetchall():
        names = _genre_names(genres)
        if not names:
            continue
        genre_total += int(plays)
        for name in names:
            genre_plays[name] = genre_plays.get(name, 0) + int(plays)
    top_genres = [{"name": name, "share": round(n / genre_total, 4)}
                  for name, n in sorted(genre_plays.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_GENRES]] \
        if genre_total else []

    return {"minutes": minutes, "play_count": play_count, "unique_artists": unique_artists,
            "top_artists": top_artists, "top_tracks": top_tracks, "top_genres": top_genres}


def _top_albums(conn, owner: int, since: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for title, artist, plays, rg_mbid in conn.execute(
            """SELECT lh.album, lh.artist, COUNT(*) AS plays,
                      MAX(al.musicbrainz_release_group_id)
               FROM listening_history lh
               LEFT JOIN lib2_tracks t ON t.id = lh.lib2_track_id
               LEFT JOIN lib2_albums al ON al.id = t.album_id
               WHERE lh.profile_id = ? AND lh.played_at >= ?
                 AND lh.album IS NOT NULL AND lh.album != ''
               GROUP BY lh.album, lh.artist ORDER BY plays DESC, lh.album LIMIT ?""",
            (owner, since, MAX_ALBUMS)).fetchall():
        entry: Dict[str, Any] = {"title": str(title), "artist": str(artist or ""),
                                 "play_count": int(plays)}
        if rg_mbid:
            entry["release_group_mbid"] = str(rg_mbid)
        out.append(entry)
    return out


def build_snapshot(music_db, profile_id: int, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """the §3.1 stats_snapshot for one profile, exactly the bounded shape
    SIN validates: period_30d / period_6m / top_albums / computed_at"""
    from core.listening_scope import listening_owner

    moment = now or datetime.now(timezone.utc)
    owner = listening_owner(music_db, int(profile_id))
    stamp = "%Y-%m-%d %H:%M:%S"
    since_30d = (moment - timedelta(days=DAYS_30D)).strftime(stamp)
    since_6m = (moment - timedelta(days=DAYS_6M)).strftime(stamp)
    conn = music_db._get_connection()
    try:
        snapshot = {
            "period_30d": _period(conn, owner, since_30d, MAX_TRACKS_30D),
            "period_6m": _period(conn, owner, since_6m, MAX_TRACKS_6M),
            "top_albums": _top_albums(conn, owner, since_6m),
            "computed_at": moment.isoformat().replace("+00:00", "Z"),
        }
    finally:
        conn.close()
    return snapshot


def rebuild_all_enabled(player_db=None, music_db=None, config=None) -> Dict[str, Any]:
    """the daily automation pass: rebuild every enabled profile's
    snapshot and re-sync it to the node. best-effort per profile — one
    profile's failure is its last_error, never the pass's. wired into
    the metasync charts daily handler (core/automation/handlers/
    metasync_charts.py), beside the catalog refresh that rides it"""
    from core.social import metasync_social as MS

    if player_db is None:
        from database.player_database import get_player_database
        player_db = get_player_database()
    if music_db is None:
        from database.music_database import get_database
        music_db = get_database()
    if config is None:
        from core.settings import config_manager
        config = config_manager
    results: Dict[str, Any] = {}
    for row in player_db.list_enabled_social_profiles():
        pid = int(row["profile_id"])
        try:
            results[str(pid)] = MS.sync_profile(player_db, music_db, config, pid)
        except Exception as e:  # noqa: BLE001 - one profile never stops the pass
            logger.warning("social snapshot rebuild failed for profile %s: %s", pid, e)
            results[str(pid)] = {"ok": False, "error": str(e)}
    return {"profiles": results, "count": len(results)}


__all__ = ["build_snapshot", "rebuild_all_enabled"]
