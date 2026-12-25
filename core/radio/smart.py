"""one radio for every place that has one: the player bar, the player, stations
and subsonic apps.

the old picker (``MusicDatabase.get_radio_tracks``) reads genre tags and rolls
dice, and only ever looked at one song. this one starts from the last few
songs played, the newest counting most, and gathers

- songs that sound like them (the sonic index, core/analysis/sonic.py)
- songs by artists similar to theirs (the similar artists the scans keep)
- a few more by the same artists

then draws by weight: how close it sounds, how similar the artist is, what
this profile likes. a song played today mostly sits out, an old favourite
that's been quiet gets a push, a blocked artist never plays. the draw is a
draw, so the same song starts a different radio tomorrow. last, the picks are
put in an order that flows, no artist twice in a row.

songs the analysis hasn't reached weigh in on artists alone, and whatever is
still missing comes from the old picker, so a new library's radio is never
shorter than it was.
"""

from __future__ import annotations

import math
import random
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np

from core.radio.selection import _log_damp
from utils.logging_config import get_logger

logger = get_logger("radio.smart")

ON_DEMAND_MAX = 2            # songs analysed on the spot per request, a few seconds each
ANALYSE_WAIT_S = 6.0         # what a request waits for them. a busy server takes a minute for one
LISTENING_MAX = 4            # songs on their way at once, over all requests
SEEDS = 5                    # how many of the last songs steer it
SEED_FADE = 0.66             # each song further back counts this much of the one after it
SET_SEEDS = 12               # how many songs of an album, artist or playlist stand for it
SIMILAR_ARTISTS = 60
PER_ARTIST_POOL = 12         # songs one artist may put in the draw
SAME_ARTIST_SHARE = 0.2
SOUND_ONLY = 0.2             # an artist we only know by sound, plus
SOUND_GENRE = 0.45           # this much for a full genre match
SOUND_MIN = 0.3              # further off than this isn't alike, only the nearest a small library has
# how much of the draw goes to artists we only know by sound. measured on a real
# library's listening sessions: a similar artist's song lands with what people
# play together nearly four times as often as one that only sounds alike
SOUND_SHARE = 0.3
FEW_SIMILAR = 12             # fewer similar artists in the library than this: ask theirs too
SECOND_HOP = 0.5
PLAYED_TODAY = 0.15
PLAYED_THIS_WEEK = 0.6
OLD_FAVOURITE = 1.5          # OLD_PLAYS or more, none in OLD_QUIET_DAYS
OLD_PLAYS = 3
OLD_QUIET_DAYS = 30
LIKED = 1.6
ANCHOR = 0.6                 # the song the radio started from never counts less than this

Allow = Callable[[List[int]], Set[int]]


def _ints(values: Iterable[Any]) -> List[int]:
    out: List[int] = []
    for v in values or ():
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return out


def _chunks(items: Sequence[Any], n: int = 800):
    for i in range(0, len(items), n):
        yield items[i:i + n]


_ROW_SQL = """
    SELECT t.id, t.title, t.track_number, t.duration, f.path AS file_path, f.bitrate AS bitrate,
           t.album_id, al.primary_artist_id AS artist_id, t.play_count,
           json_extract(t.enrichment, '$.lastfm.playcount') AS lastfm_playcount,
           al.title AS album, al.genres AS album_genres, ar.genres AS artist_genres,
           COALESCE(al.image_url, ar.image_url) AS image_url, ar.name AS artist, t.track_artist
      FROM lib2_tracks t
      JOIN lib2_albums al ON al.id = t.album_id
      JOIN lib2_artists ar ON ar.id = al.primary_artist_id
      JOIN lib2_track_files f ON f.track_id = t.id AND f.is_primary = 1
           AND COALESCE(f.file_state, 'active') = 'active'
           AND f.path IS NOT NULL AND f.path != ''
"""


def rows_for(conn, ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    """playable library rows, the shape get_radio_tracks answers with"""
    out: Dict[int, Dict[str, Any]] = {}
    for chunk in _chunks(list(ids)):
        for r in conn.execute(f"{_ROW_SQL} WHERE t.id IN ({','.join('?' * len(chunk))})", list(chunk)):
            row = dict(r)
            # a compilation's songs go by who sings them
            own = row.pop("track_artist", None)
            if own and str(row["artist"] or "").casefold() in ("various artists", "various", "va"):
                row["artist"] = own
            out[int(row["id"])] = row
    return out


def similar_names(conn, artists: Dict[int, float], profile_id: int) -> Dict[str, Tuple[float, int]]:
    """artist name key -> (how similar 0..1, the one of ``artists`` it's
    similar to), in the library or not. each source counts by its weight"""
    from core.text.normalize import artist_name_key
    if not artists:
        return {}
    source: Dict[str, Tuple[float, int]] = {}
    for chunk in _chunks(list(artists)):
        for r in conn.execute(
                "SELECT id, spotify_id, json_extract(external_ids, '$.deezer'), "
                "json_extract(external_ids, '$.itunes'), musicbrainz_id FROM lib2_artists "
                f"WHERE id IN ({','.join('?' * len(chunk))})", chunk):
            mine = (artists[int(r[0])], int(r[0]))
            for x in tuple(r)[1:]:
                if x and mine > source.get(str(x), (0.0, 0)):
                    source[str(x)] = mine
    best: Dict[str, Tuple[float, int]] = {}
    for chunk in _chunks(sorted(source)):
        for src, name, rank in conn.execute(
                "SELECT source_artist_id, similar_artist_name, similarity_rank FROM similar_artists "
                f"WHERE profile_id IN (?, 1) AND source_artist_id IN ({','.join('?' * len(chunk))})",
                [int(profile_id), *chunk]):
            weight, seed = source[str(src)]
            # rank 1 is the closest; 20 down the list still counts for half
            near = (weight / (1.0 + max(0, int(rank or 1) - 1) / 20.0), seed)
            key = artist_name_key(name or "")
            if key and near > best.get(key, (0.0, 0)):
                best[key] = near
    return best


def _similar_to(conn, artists: Dict[int, float], profile_id: int) -> Dict[int, float]:
    """the same, for the library's own artists, by id"""
    best = similar_names(conn, artists, profile_id)
    out: Dict[int, float] = {}
    for chunk in _chunks(sorted(best)):
        out.update((int(r[0]), best[r[1]][0]) for r in conn.execute(
            f"SELECT id, name_key FROM lib2_artists WHERE name_key IN ({','.join('?' * len(chunk))})", chunk))
    return out


def _similar_artists(conn, artist_ids: Sequence[int], profile_id: int) -> Dict[int, float]:
    """the library's artists similar to the seeds', and when that's only a
    handful, the ones similar to those"""
    out = _similar_to(conn, dict.fromkeys(artist_ids, 1.0), profile_id)
    if 0 < len(out) < FEW_SIMILAR:
        for a, w in _similar_to(conn, out, profile_id).items():
            out[a] = max(out.get(a, 0.0), w * SECOND_HOP)
    keep = sorted(out, key=lambda a: -out[a])[:SIMILAR_ARTISTS]
    return {a: out[a] for a in keep}


def _artist_songs(conn, artist_ids: Sequence[int], rng: random.Random) -> List[int]:
    """playable song ids by these artists, at most PER_ARTIST_POOL each"""
    by: Dict[int, List[int]] = {}
    for chunk in _chunks(list(artist_ids)):
        for tid, artist in conn.execute(
                "SELECT t.id, al.primary_artist_id FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id "
                "JOIN lib2_track_files f ON f.track_id = t.id AND f.is_primary = 1 "
                "AND COALESCE(f.file_state, 'active') = 'active' "
                f"WHERE al.primary_artist_id IN ({','.join('?' * len(chunk))})", list(chunk)):
            by.setdefault(int(artist), []).append(int(tid))
    out: List[int] = []
    for songs in by.values():
        out += songs if len(songs) <= PER_ARTIST_POOL else rng.sample(songs, PER_ARTIST_POOL)
    return out


def listening(conn, owner: int, ids: Sequence[int], now: datetime) -> Dict[int, Tuple[int, float]]:
    """song -> (plays by this listener, days since the last one). what they
    left out of their taste was still heard: it only stops counting"""
    from core.personalized.left_out import TABLE, plays_from
    out: Dict[int, Tuple[int, float]] = {}
    counts = plays_from(conn)
    for chunk in _chunks(list(ids)):
        for tid, n, last in conn.execute(
                "SELECT lib2_track_id, COUNT(*), MAX(played_at) FROM listening_history "
                f"WHERE lib2_track_id IN ({','.join('?' * len(chunk))}) AND +profile_id = ? "
                "GROUP BY lib2_track_id", [*chunk, int(owner)]):
            try:
                at = datetime.fromisoformat(str(last).replace("T", " ")[:19])
                days = max(0.0, (now - at).total_seconds() / 86400.0)
            except ValueError:
                days = 9999.0
            out[int(tid)] = (int(n), days)
        if counts != TABLE:
            kept = {int(t): int(n) for t, n in conn.execute(
                f"SELECT lib2_track_id, COUNT(*) FROM {counts} "
                f"WHERE lib2_track_id IN ({','.join('?' * len(chunk))}) AND +profile_id = ? "
                "GROUP BY lib2_track_id", [*chunk, int(owner)])}
            out.update({t: (kept.get(t, 0), out[t][1]) for t in chunk if t in out})
    return out


def _liked(database, profile_id: int) -> Set[Tuple[str, str]]:
    from core.playlists import user_playlists as UP
    try:
        playlist = UP.liked_playlist(database, int(profile_id))
        rows = UP._stored_tracks(database, playlist["id"]) if playlist else []
        return {UP.track_key(r) for r in rows}
    except Exception as exc:  # noqa: BLE001 - liked songs only add weight
        logger.debug("liked songs unreadable: %s", exc)
        return set()


def listening_factor(plays: int, days: float) -> float:
    """what this listener's own plays do to a song's chances"""
    known = 1.0 + 0.15 * math.log1p(max(0, plays))
    if days < 1.0:
        return known * PLAYED_TODAY
    if days < 7.0:
        return known * PLAYED_THIS_WEEK
    if plays >= OLD_PLAYS and days >= OLD_QUIET_DAYS:
        return known * OLD_FAVOURITE
    return known


def sound_factor(sims: Dict[int, float]) -> Dict[int, float]:
    """similarity -> weight, measured against the pool's own middle: close to
    twice for the nearest, half for the furthest. a pool where everything
    sounds alike changes nothing"""
    if not sims:
        return {}
    mid = float(np.median(list(sims.values())))
    return {t: min(2.0, max(0.5, math.exp(1.9 * (s - mid)))) for t, s in sims.items()}


def _tags(row: Dict[str, Any]) -> Set[str]:
    from core.radio.selection import merge_tags, parse_tags
    return {t.casefold() for t in merge_tags(parse_tags(row.get("album_genres")), parse_tags(row.get("artist_genres")))}


def genre_match(seed_rows: Iterable[Dict[str, Any]], pool: Sequence[Dict[str, Any]]) -> Dict[int, float]:
    """song -> how much of its genres the seeds share, 0..1. a genre half the
    pool has says little, one only a few have says a lot. songs with no genres
    at all aren't in the answer: nothing known isn't a mismatch"""
    want: Set[str] = set()
    for r in seed_rows:
        want |= _tags(r)
    if not want:
        return {}
    tags = {int(r["id"]): _tags(r) for r in pool}
    count: Dict[str, int] = {}
    for ts in tags.values():
        for t in ts:
            count[t] = count.get(t, 0) + 1
    rare = {t: math.log1p(len(pool) / n) for t, n in count.items()}
    out: Dict[int, float] = {}
    for tid, ts in tags.items():
        if ts:
            total = sum(rare[t] for t in ts)
            out[tid] = sum(rare[t] for t in ts & want) / total if total else 0.0
    return out


def draw(pool: Sequence[Dict[str, Any]], weight: Dict[int, float], limit: int, rng: random.Random, *,
         artist_cap: int, album_cap: int = 2, seed_artists: Iterable[int] = (),
         seed_cap: int = 0, skip_songs: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """a weighted draw without replacement, spread over artists and albums.
    ``skip_songs`` (song keys) keeps out other copies of what just played"""
    from core.personalized.daily_mixes import song_key
    seeds = set(seed_artists)
    keyed = sorted(((rng.random() ** (1.0 / max(weight.get(int(r["id"]), 0.0), 1e-9)), i)
                    for i, r in enumerate(pool)), reverse=True)
    out: List[Dict[str, Any]] = []
    artists: Dict[Any, int] = {}
    albums: Dict[Any, int] = {}
    songs: Set[str] = set(skip_songs)
    from_seeds = 0
    for _k, i in keyed:
        if len(out) >= limit:
            break
        r = pool[i]
        song = song_key(r.get("artist"), r.get("title"))
        a, al = r.get("artist_id"), r.get("album_id")
        if song in songs:
            continue
        if (artists.get(a, 0) >= artist_cap or albums.get(al, 0) >= album_cap
                or (a in seeds and from_seeds >= seed_cap)):
            continue
        artists[a] = artists.get(a, 0) + 1
        albums[al] = albums.get(al, 0) + 1
        from_seeds += a in seeds
        songs.add(song)
        out.append(r)
    return out


def flow(rows: List[Dict[str, Any]], idx: Any, start: Optional[int] = None) -> List[Dict[str, Any]]:
    """play order: each next song the one that follows best (sound, key,
    tempo), an artist never twice in a row while someone else can go, and
    not again within three songs if it can wait. songs the analysis hasn't
    reached are spread through, where they were drawn"""
    if len(rows) < 3:
        return rows
    from core.analysis.sonic import _nudge_between
    at = [idx.row.get(int(r["id"]), -1) if idx is not None else -1 for r in rows]
    who = [r.get("artist_id") for r in rows]
    left = list(range(len(rows)))
    count: Dict[Any, int] = {}
    for a in who:
        count[a] = count.get(a, 0) + 1
    last_row = idx.row.get(int(start), -1) if idx is not None and start else -1
    out: List[int] = []
    while left:
        recent = [who[i] for i in out[-3:]]
        prev = recent[-1] if recent else None
        # an artist with half of what's left goes now, or two end up together
        must = next((a for a, n in count.items() if a != prev and n > len(left) // 2), None)
        cost = {i: 0.004 * i for i in left}
        known = [i for i in left if at[i] >= 0]
        if last_row >= 0 and known:
            r = np.array([at[i] for i in known])
            near = idx.vecs[r] @ idx.vecs[last_row] + _nudge_between(idx, last_row, r)
            middle = float(np.median(near))
            for i, s in zip(known, near, strict=True):
                cost[i] -= float(s) - middle
        for i in left:
            if must is not None and who[i] != must:
                cost[i] += 5.0
            if who[i] == prev:
                cost[i] += 10.0
            elif who[i] in recent:
                cost[i] += 0.35
        nxt = min(left, key=cost.__getitem__)
        left.remove(nxt)
        out.append(nxt)
        count[who[nxt]] -= 1
        if at[nxt] >= 0:
            last_row = at[nxt]
    return [rows[i] for i in out]


def pick(database, seeds: Sequence[Any], *, limit: int = 50, exclude: Iterable[Any] = (),
         anchor: Any = None, profile_id: int = 1, allow: Optional[Allow] = None, even: bool = False,
         rng: Optional[random.Random] = None, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """radio rows for ``seeds`` (library song ids, the newest first), at most
    ``limit``; [] when nothing here knows the seeds. ``anchor`` is the song the
    radio started from: it keeps pulling, so an hour in it's still that radio
    and not wherever the last five songs drifted. ``allow`` answers which of a
    list of songs this profile may play. ``even``: the seeds are a set (songs
    of an album, an artist, a playlist), not the last ones played: each counts
    the same, and what's near a few of them is in"""
    from core.discovery.blocked import BlockedArtists
    from core.discovery.feedback import Taste
    from core.holiday_music import policy
    from core.listening_scope import listening_owner

    seeds = _ints(seeds)[:SET_SEEDS if even else SEEDS]
    limit = max(1, int(limit))
    if not seeds:
        return []
    rng = rng or random.Random()
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    out_ids = set(_ints(exclude)) | set(seeds)
    blocked = BlockedArtists.load(database, profile_id)
    skip = blocked.library_artist_ids()
    taste = Taste.load(database, profile_id)
    seed_weight = {t: 1.0 if even else SEED_FADE ** i for i, t in enumerate(seeds)}
    for t in _ints([anchor]):
        seed_weight[t] = max(ANCHOR, seed_weight.get(t, 0.0))
        out_ids.add(t)
        seeds = [*seeds, t] if t not in seeds else seeds

    idx, sims = None, {}
    try:
        from core.analysis import sonic
        idx = sonic.get_index(database)
        sims = {m["track_id"]: m["score"] for m in sonic.match(
            database, seed_weight, limit=limit * 6, per_artist=6, exclude=out_ids, skip_artists=skip,
            blend=not even, allow=allow) if m["score"] >= SOUND_MIN}
    except Exception as exc:  # noqa: BLE001 - no analysis yet is the normal case on a new server
        logger.debug("radio without the sonic index: %s", exc)

    with database._get_connection() as conn:
        seed_rows = rows_for(conn, seeds)
        if not seed_rows:
            return []
        seed_artists = [seed_rows[t]["artist_id"] for t in seeds if t in seed_rows]
        similar = _similar_artists(conn, list(dict.fromkeys(seed_artists)), profile_id)
        by_artist = _artist_songs(
            conn, [a for a in dict.fromkeys([*similar, *seed_artists]) if a not in skip], rng)
        ids = [t for t in dict.fromkeys([*sims, *by_artist]) if t not in out_ids]
        if allow is not None:
            allowed = allow(ids)
            ids = [t for t in ids if t in allowed]
        found = rows_for(conn, ids)
        heard = listening(conn, listening_owner(database, profile_id), list(found), now)

    pool = [found[t] for t in ids if t in found and found[t]["artist_id"] not in skip]
    # christmas songs only in season, unless that's what you're playing (#2332)
    rules = policy(database)
    festive = sum(bool(rules.is_holiday(_holiday_row(r))) for r in seed_rows.values())
    # one christmas song in a playlist doesn't make it a christmas playlist
    if not festive or (even and festive * 2 < len(seed_rows)):
        pool = [r for r in pool if rules.keep(_holiday_row(r))]
    if not pool:
        return []

    if idx is not None:
        # a similar artist's song the sound search didn't bring still has a sound
        rest = [int(r["id"]) for r in pool if int(r["id"]) not in sims and int(r["id"]) in idx.row]
        known = [(idx.row[t], w) for t, w in seed_weight.items() if t in idx.row]
        if rest and known:
            got = sonic.closeness(idx.vecs[[idx.row[t] for t in rest]] @ idx.vecs[[k[0] for k in known]].T,
                                  np.array([k[1] for k in known], np.float32), blend=not even)
            sims.update({t: float(s) for t, s in zip(rest, got, strict=True)})
    sound = sound_factor({int(r["id"]): sims[int(r["id"])] for r in pool if int(r["id"]) in sims})
    liked = _liked(database, profile_id)
    from core.personalized.daily_mixes import song_key
    from core.playlists.user_playlists import track_key
    per_artist: Dict[Any, int] = {}
    for r in pool:
        per_artist[r["artist_id"]] = per_artist.get(r["artist_id"], 0) + 1
    seed_set = set(seed_artists)
    genre = genre_match(seed_rows.values(), pool)
    weight: Dict[int, float] = {}
    for r in pool:
        t, a = int(r["id"]), r["artist_id"]
        if a in seed_set:
            base = 1.0
        elif a in similar:
            base = 0.35 + 0.6 * similar[a]
        else:
            base = SOUND_ONLY + SOUND_GENRE * genre.get(t, 0.3)
        w = base * sound.get(t, 1.0) * listening_factor(*heard.get(t, (0, 9999.0)))
        w *= taste.artist_factor(r.get("artist"))
        if a not in seed_set:
            w *= taste.genre_factor(_tags(r), r.get("artist"))
        if liked and track_key({"track_name": r["title"], "artist_name": r["artist"]}) in liked:
            w *= LIKED
        w *= 1.0 + 0.04 * _log_damp(r.get("lastfm_playcount"))
        # by artist first, then by song: a hundred songs isn't a hundred chances
        weight[t] = w / math.sqrt(per_artist[a])
    only_sound = [t for t in weight if found[t]["artist_id"] not in similar and found[t]["artist_id"] not in seed_set]
    theirs, total = sum(weight[t] for t in only_sound), sum(weight.values())
    if 0 < theirs < total:
        scale = min(1.0, (total - theirs) * SOUND_SHARE / (1 - SOUND_SHARE) / theirs)
        for t in only_sound:
            weight[t] *= scale
    picks = draw(pool, weight, limit, rng, artist_cap=max(2, math.ceil(limit / 12)),
                 seed_artists=seed_set, seed_cap=max(1, math.ceil(limit * SAME_ARTIST_SHARE)),
                 skip_songs={song_key(r["artist"], r["title"]) for r in seed_rows.values()})
    return flow(picks, idx, seeds[0])


_listening: Dict[Tuple[str, int], threading.Event] = {}
_listening_lock = threading.Lock()


def _listen(database, tid: int) -> Optional[threading.Event]:
    """analyse this song in the background, or join whoever is at it. the
    event is set when it's done; None when enough songs are on their way"""
    from core.analysis.worker import analyze_now
    key = (str(getattr(database, "database_path", id(database))), int(tid))
    with _listening_lock:
        if key in _listening:
            return _listening[key]
        if len(_listening) >= LISTENING_MAX:
            return None
        done = _listening[key] = threading.Event()

    def run():
        try:
            analyze_now(database, int(tid))
        except Exception:  # noqa: BLE001
            logger.debug("listening to %s failed", tid, exc_info=True)
        finally:
            with _listening_lock:
                _listening.pop(key, None)
            done.set()
    threading.Thread(target=run, name="radio-listen", daemon=True).start()
    return done


def analyse_missing(database, ids: Sequence[int], *, wait_s: float = ANALYSE_WAIT_S) -> None:
    """the songs a request starts from (and ends on) that the background
    analysis hasn't reached yet are analysed right now, so a radio or a bridge
    works from any song, not only the part of a big library that's done. a
    failure leaves the answer that needs no analysis, and so does one that
    takes longer than ``wait_s``: it goes on by itself, and the songs that
    follow are picked with it"""
    try:
        from core.analysis import sonic
        until = time.monotonic() + wait_s
        started = [_listen(database, int(tid)) for tid in list(ids)[:ON_DEMAND_MAX]
                   if not sonic.in_index(database, tid)]
    except Exception:  # noqa: BLE001 - no analysis on this install
        return
    for done in started:
        if done is not None:
            done.wait(max(0.0, until - time.monotonic()))


def _holiday_row(r: Dict[str, Any]) -> Dict[str, Any]:
    # the album's genres only: an artist's say nothing about one song's season
    return {"title": r.get("title"), "album": r.get("album"), "artist": r.get("artist"),
            "genres": [r.get("album_genres")]}


def visible_to_me(database) -> Optional[Allow]:
    """``allow`` for the profile asking: None when it may play everything"""
    from core.profile_visibility import current_rules, visible_ids
    rules = current_rules()
    if not rules.is_music_restricted:
        return None

    def allow(ids: List[int]) -> Set[int]:
        if not rules.music_allowed or not ids:
            return set()
        with database._get_connection() as conn:
            return {int(t) for t in visible_ids("track", ids, rules=rules, music_conn=conn,
                                                require_owned=(rules.music_scope is not None))}
    return allow


def radio_tracks(database, seeds: Sequence[Any], *, limit: int = 20, exclude: Iterable[Any] = (),
                 anchor: Any = None, profile_id: int = 1, allow: Optional[Allow] = None,
                 analyse: bool = False, rng: Optional[random.Random] = None) -> Dict[str, Any]:
    """{"success", "tracks"}, what ``get_radio_tracks`` answers, picked the new
    way and topped up the old way when that comes back short. ``partial`` when
    the top-up failed, so a caller that keeps the answer knows it's not all.
    ``analyse`` listens to the newest seed first when the background job
    hasn't yet (a few seconds, once per song)"""
    seeds = [s for s in seeds if s not in (None, "")]
    if analyse:
        mine = _ints(seeds[:1])
        if mine and (allow is None or allow(mine)):
            analyse_missing(database, mine)
    exclude = [e for e in (exclude or []) if e not in (None, "")]
    tracks: List[Dict[str, Any]] = []
    if limit > 0:
        try:
            tracks = pick(database, seeds, limit=limit, exclude=exclude, anchor=anchor,
                          profile_id=profile_id, allow=allow, rng=rng)
        except Exception as exc:  # noqa: BLE001 - the old picker still answers
            logger.warning("smart radio failed, using the plain one: %s", exc)
    if tracks and len(tracks) >= limit:
        return {"success": True, "tracks": tracks}
    try:
        more = database.get_radio_tracks(
            seeds[0], limit=limit - len(tracks),
            exclude_ids=[*exclude, *seeds[1:], *(t["id"] for t in tracks)] or None)
    except Exception:
        if not tracks:
            raise
        more = {"success": False}
    if not more.get("success"):
        return {"success": True, "partial": True, "tracks": tracks} if tracks else more
    extra = [dict(t) for t in more.get("tracks") or []]
    if allow is not None and extra:
        ok = allow(_ints(t.get("id") for t in extra))
        extra = [t for t in extra if t.get("id") in ok]
    return {"success": True, "tracks": tracks + extra}


__all__ = ["pick", "radio_tracks", "similar_names", "analyse_missing", "visible_to_me", "flow", "draw", "listening_factor", "sound_factor"]
