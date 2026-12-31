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
excluded after the fact. one exclusion DOES happen at read time: a
pile's taste-only imports (spotify / youtube takeout kept out of
stats) — build_snapshot reads inside listening_scope.stats_view, the
same view the stats page uses, so the snapshot and the stats page
always agree about what counts.

whose listening it is matters more than anything else here. a profile
without an account of its own reads the shared pile (profile 1's), so its
"top artists" are the household's. that's fine on its own stats page, and
not something to send out under its name: snapshot_for has nothing for it.
"""

from __future__ import annotations

import json
import threading
import time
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
# what metasync takes. one field over it, and it turns the whole profile down
NAME_CHARS = 512
GENRE_CHARS = 100
ID_CHARS = 64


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
        if name and len(name) <= GENRE_CHARS and name.casefold() not in {x.casefold() for x in out}:
            out.append(name)
    return out


def _named(value: Any) -> str:
    return str(value or "").strip()[:NAME_CHARS]


def _id(value: Any) -> str:
    """one MusicBrainz id. an artist once held the ids of everybody on a song"""
    from core.library2.provider_ids import one_mbid
    text = one_mbid(value)
    return text if len(text) <= ID_CHARS else ""


# a play without a title or an artist can't be named on anybody's page
_HAS_NAMES = " AND TRIM(COALESCE(lh.{0}, '')) != '' AND TRIM(COALESCE(lh.artist, '')) != ''"


def _period(conn, owner: int, since: str, max_tracks: int) -> Dict[str, Any]:
    from core.listening_scope import stats_exclusion_sql, total_play_ms_sql

    # the exclusion is '' unless build_snapshot opened a stats_view —
    # it always does (a snapshot IS a stats read: taste-only imports
    # stay out of it, exactly like the stats page)
    where = "WHERE lh.profile_id = ? AND lh.played_at >= ?" + stats_exclusion_sql(owner, "lh")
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

    # group by the catalogue artist the plays link to (through track ->
    # album -> primary artist, name-matched), not by the raw name
    # string: two different artists who share a name must not collapse
    # into one entry with one of their mbids, and the same artist's
    # plays must not split by spelling variants the catalogue resolved
    artist_rows = [(name, _id(mbid) or None, genres, plays) for name, mbid, genres, plays in conn.execute(
        f"""SELECT lh.artist AS name, ar.musicbrainz_id AS mbid, ar.genres AS genres,
                   COUNT(*) AS plays
            FROM listening_history lh
            LEFT JOIN lib2_tracks t ON t.id = lh.lib2_track_id
            LEFT JOIN lib2_albums al ON al.id = t.album_id
            LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                 AND LOWER(ar.name) = LOWER(lh.artist)
            {where}
              AND TRIM(COALESCE(lh.artist, '')) != ''
            GROUP BY lh.artist, ar.musicbrainz_id, ar.genres
            ORDER BY plays DESC, lh.artist LIMIT ?""",
        (*args, MAX_ARTISTS * 2)).fetchall()]
    # merge the grouped rows back into one entry per artist: plays with
    # no catalogue link (mbid None) join the name's mbid entry when the
    # name has exactly one; the name-only remainder keeps the catalogue's
    # word by name (genres), the way it was enriched before
    enrichment: Dict[str, Dict[str, Any]] = {}
    names = sorted({str(r[0]) for r in artist_rows if r[1] is None})
    if names:
        marks = ",".join("?" * len(names))
        for name, mbid, genres in conn.execute(
                f"""SELECT ar.name, ar.musicbrainz_id, ar.genres FROM lib2_artists ar
                    WHERE LOWER(ar.name) IN ({marks})""",  # noqa: S608 - placeholders only
                [n.lower() for n in names]).fetchall():
            enrichment.setdefault(str(name).casefold(),
                                  {"mbid": _id(mbid), "genres": _genre_names(genres)})
    merged: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    mbids_by_name: Dict[str, set] = {}
    for name, mbid, _genres, _plays in artist_rows:
        if mbid:
            mbids_by_name.setdefault(str(name).casefold(), set()).add(str(mbid))
    for name, mbid, genres, plays in artist_rows:
        extra = enrichment.get(str(name).casefold()) or {}
        effective_mbid = str(mbid) if mbid else ""
        if not effective_mbid:
            known = mbids_by_name.get(str(name).casefold()) or set()
            effective_mbid = next(iter(known)) if len(known) == 1 else str(extra.get("mbid") or "")
        key = f"mbid:{effective_mbid}" if effective_mbid else f"name:{str(name).casefold()}"
        if key not in merged:
            merged[key] = {"name": _named(name), "play_count": 0,
                           "mbid": effective_mbid,
                           "genres": _genre_names(genres) or list(extra.get("genres") or [])}
            order.append(key)
        merged[key]["play_count"] += int(plays)
    top_artists: List[Dict[str, Any]] = []
    for key in sorted(order, key=lambda k: -merged[k]["play_count"])[:MAX_ARTISTS]:
        entry: Dict[str, Any] = {"name": merged[key]["name"],
                                 "play_count": merged[key]["play_count"]}
        if merged[key]["mbid"]:
            entry["mbid"] = merged[key]["mbid"]
        if merged[key]["genres"]:
            entry["genres"] = merged[key]["genres"][:ARTIST_GENRES]
        top_artists.append(entry)

    # the mbids are the MODAL ones (the ids most of the group's linked
    # plays carry), never MAX(): MAX picks an arbitrary id — the
    # alphabetically last one — which can name a different recording
    # than the one actually played
    modal_mbids: Dict[Any, Any] = {}
    modal_rgs: Dict[Any, Any] = {}
    for title, artist, album, mbid, n in conn.execute(
            f"""SELECT lh.title, lh.artist, lh.album, t.musicbrainz_id, COUNT(*) AS n
                FROM listening_history lh
                JOIN lib2_tracks t ON t.id = lh.lib2_track_id
                {where} AND t.musicbrainz_id IS NOT NULL AND t.musicbrainz_id != ''
                GROUP BY lh.title, lh.artist, lh.album, t.musicbrainz_id""", args).fetchall():
        group = (title, artist, album)
        if group not in modal_mbids or n > modal_mbids[group][1]:
            modal_mbids[group] = (mbid, n)
    for title, artist, album, rg, n in conn.execute(
            f"""SELECT lh.title, lh.artist, lh.album, al.musicbrainz_release_group_id, COUNT(*) AS n
                FROM listening_history lh
                JOIN lib2_tracks t ON t.id = lh.lib2_track_id
                JOIN lib2_albums al ON al.id = t.album_id
                {where} AND al.musicbrainz_release_group_id IS NOT NULL
                     AND al.musicbrainz_release_group_id != ''
                GROUP BY lh.title, lh.artist, lh.album, al.musicbrainz_release_group_id""",
            args).fetchall():
        group = (title, artist, album)
        if group not in modal_rgs or n > modal_rgs[group][1]:
            modal_rgs[group] = (rg, n)
    top_tracks: List[Dict[str, Any]] = []
    for title, artist, album, plays, ms in conn.execute(
            f"""SELECT lh.title, lh.artist, lh.album, COUNT(*) AS plays,
                       MAX(COALESCE(NULLIF(lh.duration_ms, 0), t.duration))
                FROM listening_history lh
                LEFT JOIN lib2_tracks t ON t.id = lh.lib2_track_id
                {where}{_HAS_NAMES.format("title")}
                GROUP BY lh.title, lh.artist, lh.album
                ORDER BY plays DESC, lh.title LIMIT ?""",
            (*args, max_tracks)).fetchall():
        entry = {"title": _named(title), "artist": _named(artist),
                 "album": _named(album), "duration_ms": max(0, int(ms or 0)),
                 "play_count": int(plays)}
        group = (title, artist, album)
        if group in modal_mbids and _id(modal_mbids[group][0]):
            entry["recording_mbid"] = _id(modal_mbids[group][0])
        if group in modal_rgs and _id(modal_rgs[group][0]):
            entry["release_group_mbid"] = _id(modal_rgs[group][0])
        top_tracks.append(entry)

    # genre shares over the plays that link to a catalogue album: the
    # album's genres are what a play's genre means everywhere else
    # here. a play's credit SPLITS across its album's genres — full
    # credit to every genre made the shares sum to the genre count
    # (an all-two-genre library read as 200%), not to 1
    genre_plays: Dict[str, float] = {}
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
            genre_plays[name] = genre_plays.get(name, 0.0) + int(plays) / len(names)
    top_genres = [{"name": name, "share": round(n / genre_total, 4)}
                  for name, n in sorted(genre_plays.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_GENRES]] \
        if genre_total else []

    return {"minutes": minutes, "play_count": play_count, "unique_artists": unique_artists,
            "top_artists": top_artists, "top_tracks": top_tracks, "top_genres": top_genres}


def _top_albums(conn, owner: int, since: str) -> List[Dict[str, Any]]:
    from core.listening_scope import stats_exclusion_sql

    where = ("WHERE lh.profile_id = ? AND lh.played_at >= ?" + stats_exclusion_sql(owner, "lh")
             + _HAS_NAMES.format("album"))
    args = (owner, since)
    # modal release-group id per (album, artist), as in _period: MAX()
    # would name an arbitrary pressing, not the one played
    modal_rgs: Dict[Any, Any] = {}
    for title, artist, rg, n in conn.execute(
            f"""SELECT lh.album, lh.artist, al.musicbrainz_release_group_id, COUNT(*) AS n
                FROM listening_history lh
                JOIN lib2_tracks t ON t.id = lh.lib2_track_id
                JOIN lib2_albums al ON al.id = t.album_id
                {where} AND al.musicbrainz_release_group_id IS NOT NULL
                     AND al.musicbrainz_release_group_id != ''
                GROUP BY lh.album, lh.artist, al.musicbrainz_release_group_id""",
            args).fetchall():
        group = (title, artist)
        if group not in modal_rgs or n > modal_rgs[group][1]:
            modal_rgs[group] = (rg, n)
    out: List[Dict[str, Any]] = []
    for title, artist, plays in conn.execute(
            f"""SELECT lh.album, lh.artist, COUNT(*) AS plays
               FROM listening_history lh
               {where}
               GROUP BY lh.album, lh.artist ORDER BY plays DESC, lh.album LIMIT ?""",
            (*args, MAX_ALBUMS)).fetchall():
        entry: Dict[str, Any] = {"title": _named(title), "artist": _named(artist),
                                 "play_count": int(plays)}
        group = (title, artist)
        if group in modal_rgs and _id(modal_rgs[group][0]):
            entry["release_group_mbid"] = _id(modal_rgs[group][0])
        out.append(entry)
    return out


def build_snapshot(music_db, profile_id: int, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """the §3.1 stats_snapshot for one profile, exactly the bounded shape
    SIN validates: period_30d / period_6m / top_albums / computed_at"""
    from core.listening_scope import listening_owner, stats_view

    moment = now or datetime.now(timezone.utc)
    owner = listening_owner(music_db, int(profile_id))
    stamp = "%Y-%m-%d %H:%M:%S"
    since_30d = (moment - timedelta(days=DAYS_30D)).strftime(stamp)
    since_6m = (moment - timedelta(days=DAYS_6M)).strftime(stamp)
    conn = music_db._get_connection()
    try:
        # a snapshot is a stats read: inside stats_view the queries'
        # stats_exclusion_sql drops this pile's taste-only imports
        with stats_view(music_db):
            snapshot = {
                "period_30d": _period(conn, owner, since_30d, MAX_TRACKS_30D),
                "period_6m": _period(conn, owner, since_6m, MAX_TRACKS_6M),
                "top_albums": _top_albums(conn, owner, since_6m),
                "computed_at": moment.isoformat().replace("+00:00", "Z"),
            }
    finally:
        conn.close()
    return snapshot


def keeps_own(music_db, profile_id: int) -> bool:
    """is the listening this profile sees its own?"""
    from core.listening_scope import listening_owner
    return listening_owner(music_db, int(profile_id)) == int(profile_id)


def counts_others(music_db, profile_id: int) -> bool:
    """the shared pile holds what everybody without an account of their own
    plays. whoever it's sent for should know that"""
    from core.listening_scope import SHARED_OWNER
    if int(profile_id) != SHARED_OWNER:
        return False
    try:
        return any(int(p["id"]) != SHARED_OWNER and not keeps_own(music_db, int(p["id"]))
                   for p in music_db.get_all_profiles())
    except Exception:  # noqa: BLE001 - can't tell: say so rather than not
        return True


KEEP_S = 600
_kept: Dict[Any, Any] = {}
_kept_lock = threading.Lock()


def snapshot_for(music_db, profile_id: int, *, fresh: bool = False) -> Optional[Dict[str, Any]]:
    """the profile's snapshot, None when the listening isn't its own. the page
    asks for one per person in the house, so each is kept ten minutes"""
    if not keeps_own(music_db, profile_id):
        return None
    key = (str(getattr(music_db, "database_path", id(music_db))), int(profile_id))
    with _kept_lock:
        had = _kept.get(key)
    if had and not fresh and time.monotonic() - had[0] < KEEP_S:
        return had[1]
    made = build_snapshot(music_db, profile_id)
    with _kept_lock:
        _kept[key] = (time.monotonic(), made)
    return made


def rebuild_all_enabled(player_db=None, music_db=None, config=None) -> Dict[str, Any]:
    """the daily automation pass: rebuild every enabled profile's
    snapshot and re-sync it to the node, and finish what couldn't be told
    to it before: a profile switched off, not allowed any more or deleted
    is taken off there too. best-effort per profile — one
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
    from core.social.access import allowed

    MS.finish_removals(player_db, config)
    for row in player_db.list_social_profiles():
        pid = int(row["profile_id"])
        on = row["enabled"] and allowed(music_db, pid)
        if not on and not MS.still_out(row):
            continue
        try:
            results[str(pid)] = (MS.sync_profile(player_db, music_db, config, pid) if on
                                 else MS.hide_profile(player_db, config, pid))
        except Exception as e:  # noqa: BLE001 - one profile never stops the pass
            logger.warning("social snapshot rebuild failed for profile %s: %s", pid, e)
            results[str(pid)] = {"ok": False, "error": str(e)}
    return {"profiles": results, "count": len(results)}


__all__ = ["build_snapshot", "counts_others", "keeps_own", "rebuild_all_enabled", "snapshot_for"]
