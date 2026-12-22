"""Smart playlists: rules over your library that keep themselves filled.

"90s and rock, not played in six months, two songs an artist, 50 songs" is a
playlist nobody has to look after. A song that no longer fits leaves, one that
starts to fit comes in, and nothing else moves: a shuffled one keeps its order
from check to check instead of dealing again (``SORTS['random']``).

It is a mirrored playlist whose source is the library, so everything a
playlist can do works on it: play, sync to a media server, export, covers,
folders. The rules are in ``smart_playlists``, one row per playlist. Turned
off (``live`` 0), it stays exactly as it is.

It is always filled as its owner, whoever's automation or visit asked for it:
their plays, their ratings, and only what their profile may see.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import timedelta
from typing import Any, Dict, Iterable, List, Optional, Set

from core.library2 import song_facts
from core.playlists import smart_rules as R
from core.playlists.smart_rules import RuleError
from utils.logging_config import get_logger

logger = get_logger("playlists.smart")

SOURCE = "soulsync_smart"
BUDGET_S = 25.0               # a rule nobody can wait for says so
CHECK_AFTER_S = 15 * 60       # opening one checks it again after this long
EXACT_COUNT = 20000           # a restricted profile's matches are counted up to here
_STEP = 400


class NotReady(Exception):
    """the library is still being read for the first time"""

    def __init__(self, progress: float):
        super().__init__(f"SoulSync is reading your library for the first time ({int(progress * 100)}%)")
        self.progress = progress


def is_smart(playlist: Optional[Dict[str, Any]]) -> bool:
    return bool(playlist) and playlist.get("source") == SOURCE


# ── filling one ───────────────────────────────────────────────────────────

def _order(conn, spec: Dict[str, Any], ask: R.Asking) -> tuple:
    """(joins, ORDER BY, arguments)"""
    from database.music_database import _library_sort_key_sql
    sort, down = spec["sort"], not spec["reverse"]
    # equal songs always fall the same way round, or a check would shuffle them
    tie = "x.track_id"
    if sort == "random":
        # every song has a place of its own that only the seed moves: one
        # song leaving lets the next in, and the rest stay where they are
        a = (1103515245 + int(spec["seed"]) * 24036583) % 2147483647
        m = f"(x.track_id * {a} % 2147483647)"
        return "", f"{m} * ({m} / 65536 + {int(spec['seed']) % 1009 + 7}) % 2147483647, {tie}", []
    column = {"added": "x.added", "year": "x.year", "length": "x.ms", "bpm": "x.bpm"}.get(sort)
    join, args = "", []
    if sort in ("plays", "last_played"):
        what = "COUNT(*)" if sort == "plays" else "MAX(played_at)"
        join = (f"LEFT JOIN (SELECT lib2_track_id AS id, {what} AS v FROM listening_history "
                "WHERE profile_id = ? AND lib2_track_id IS NOT NULL GROUP BY lib2_track_id) h ON h.id = x.track_id")
        column, args = "h.v", [ask.pile]
    elif sort == "rating":
        join = ("LEFT JOIN subsonic_ratings r ON r.profile_id = ? AND r.kind = 'song' AND r.item_id = x.track_id")
        column, args = "COALESCE(r.rating10, r.rating * 2)", [ask.profile_id]
    elif sort in ("title", "artist"):
        down = not down                     # A to Z first
        if sort == "title":
            join, column = "JOIN lib2_tracks t ON t.id = x.track_id", _library_sort_key_sql("t.title")
        else:
            join = "LEFT JOIN lib2_artists ar ON ar.id = x.artist_id"
            column, tie = "COALESCE(ar.sort_name, ar.name) COLLATE NOCASE", "x.year, x.album_id, x.track_id"
    # what isn't known goes last, whichever way round
    return join, f"{column} IS NULL, {column} {'DESC' if down else 'ASC'}, {tie}", args


def _asking(db: Any, conn, profile_id: int) -> R.Asking:
    from core.listening_scope import listening_owner
    from core.playlists import user_playlists as UP
    from core.playlists.collab import role_of
    from core.playlists.library_ids import library_ids

    def songs(playlist: Dict[str, Any]) -> List[int]:
        return [t for t in library_ids(db, UP._stored_tracks(db, playlist["id"])) if t]

    def songs_in(playlist_id: int) -> Optional[List[int]]:
        p = db.get_mirrored_playlist(int(playlist_id))
        # one that fills itself would send two of them round in circles
        if not p or is_smart(p) or not role_of(db, p, profile_id):
            return None
        return songs(p)

    def liked() -> List[int]:
        p = UP.liked_playlist(db, profile_id)
        return songs(p) if p else []

    return R.Asking(conn, profile_id=profile_id, pile=listening_owner(db, profile_id), songs_in=songs_in, liked=liked)


def _checker(conn, profile_id: int, db: Any):
    """which of these songs the owner may see; None when that's all of them"""
    from core.library2.sql_util import ANY_OWNER, separated
    from core.profile_visibility import rules_of, visible_ids
    rules = rules_of(profile_id, db)
    if not rules.music_allowed:
        return lambda ids: set()
    if not rules.hide_explicit and (rules.music_scope is None or separated(rules.music_scope) is ANY_OWNER):
        return None

    def allow(ids: List[int]) -> Set[int]:
        return visible_ids("track", ids, rules=rules, music_conn=conn)
    return allow


def _turned_away(db: Any, conn, spec: Dict[str, Any], ask: R.Asking) -> Set[tuple]:
    """songs a "not played" or "not in this playlist" rule turns away by name.
    the rule itself asks about a file: the copy on a best of was never played,
    but the song was, from the album or before it was in the library at all"""
    from core.playlists import user_playlists as UP
    from core.text.normalize import artist_name_key
    if spec["match"] != "all":
        return set()
    out: Set[tuple] = set()
    tests = []
    for rule in spec["rules"]:
        field, op, value = rule.get("field"), rule.get("op"), rule.get("value")
        if field == "last_played" and op in ("never", "not_within", "before"):
            since = "" if op == "never" else R._stamp(
                R._local_midnight(value) if op == "before" else ask.now - timedelta(days=value))
            tests.append(lambda n, last, since=since: last >= since)
        elif field == "plays" and op in ("at_most", "is", "between"):
            most = value[1] if op == "between" else value
            tests.append(lambda n, last, most=most: n > most)
        elif (field == "playlist" and op == "not_in") or (field == "liked" and value is False):
            lists = value if field == "playlist" else [(UP.liked_playlist(db, ask.profile_id) or {}).get("id")]
            for row in (r for pid in lists if pid for r in UP._stored_tracks(db, pid)):
                if row.get("track_name") and row.get("artist_name"):
                    out.add((artist_name_key(row["artist_name"]), _version(row["track_name"])))
    if not tests:
        return out
    heard: Dict[tuple, List[Any]] = {}
    for title, artist, n, last in conn.execute(
            "SELECT title, artist, COUNT(*), MAX(played_at) FROM listening_history "
            "WHERE profile_id = ? AND title IS NOT NULL AND artist IS NOT NULL GROUP BY title, artist", (ask.pile,)):
        got = heard.setdefault((artist_name_key(artist), _version(title)), [0, ""])
        got[0] += int(n)
        got[1] = max(got[1], str(last or ""))
    return out | {song for song, (n, last) in heard.items() if any(t(n, last) for t in tests)}


def _song(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"lib2_track_id": int(row["id"]), "track_name": row["title"], "artist_name": row["artist"],
            "album_name": row["album"] or "", "duration_ms": int(row["duration"] or 0),
            "image_url": row["image_url"], "artist_id": row["artist_id"], "album_id": row["album_id"]}


def fill(db: Any, spec: Dict[str, Any], profile_id: int, *, limit: Optional[int] = None) -> Dict[str, Any]:
    """{"tracks", "total", "total_ms"}: the songs, and how many fit in all.
    ``total`` is None when a restricted profile has more than can be counted.
    raises RuleError, or NotReady while the library is read the first time"""
    from core.radio.smart import rows_for
    from core.text.normalize import artist_name_key

    state = song_facts.ready(db)
    if not state["ready"]:
        raise NotReady(state["progress"])
    size = min(int(limit or spec["limit"]), spec["limit"])
    until = time.monotonic() + BUDGET_S
    with db._get_connection() as conn:
        from core.library2.song_search import register_fold
        register_fold(conn)
        ask = _asking(db, conn, profile_id)
        allow = _checker(conn, profile_id, db)
        where, args = R.compile(spec, ask)
        # from here on only this file's own reads: the pool takes the handler
        # off when the connection goes back
        conn.set_progress_handler(lambda: time.monotonic() > until, 20000)
        try:
            table = f"{song_facts.TABLE} x"
            total, total_ms = conn.execute(
                f"SELECT COUNT(*), COALESCE(SUM(x.ms), 0) FROM {table} WHERE {where}", args).fetchone()
            if allow is not None:
                fits = [(int(r[0]), int(r[1] or 0)) for r in conn.execute(
                    f"SELECT x.track_id, x.ms FROM {table} WHERE {where} LIMIT {EXACT_COUNT + 1}", args)]
                total = total_ms = None
                if len(fits) <= EXACT_COUNT:
                    seen = allow([t for t, _ in fits])
                    total, total_ms = len(seen), sum(ms for t, ms in fits if t in seen)
            if spec["sounds_like"]:
                found: Iterable[int] = _by_sound(db, conn, spec, where, args, allow, size)
            else:
                join, order, more = _order(conn, spec, ask)
                found = (int(r[0]) for r in conn.execute(
                    f"SELECT x.track_id FROM {table} {join} WHERE {where} ORDER BY {order}", [*more, *args]))
            picked: List[Dict[str, Any]] = []
            same: Set[tuple] = _turned_away(db, conn, spec, ask)
            by_artist: Dict[str, int] = {}
            by_album: Dict[Any, int] = {}
            for ids in _steps(found):
                keep = set(ids) if allow is None else allow(ids)
                rows = rows_for(conn, [t for t in ids if t in keep])
                for tid in ids:
                    row = rows.get(tid)
                    if not row or not row.get("title") or not row.get("artist"):
                        continue
                    artist = artist_name_key(row["artist"])
                    # the same recording on the album and on a best of is one song
                    song = (artist, _version(row["title"]))
                    if song in same:
                        continue
                    if spec["per_artist"] and by_artist.get(artist, 0) >= spec["per_artist"]:
                        continue
                    if spec["per_album"] and by_album.get(row["album_id"], 0) >= spec["per_album"]:
                        continue
                    same.add(song)
                    by_artist[artist] = by_artist.get(artist, 0) + 1
                    by_album[row["album_id"]] = by_album.get(row["album_id"], 0) + 1
                    picked.append(_song(row))
                    if len(picked) >= size:
                        break
                if len(picked) >= size:
                    break
        except Exception as exc:
            if "interrupted" in str(exc).lower():
                raise RuleError("Those rules take too long on a library this size. "
                                "Add one that narrows it down, like a genre or a year") from exc
            raise
        finally:
            conn.set_progress_handler(None, 0)
    if spec["flow"] and len(picked) > 2:
        from core.playlists.flow_order import order_ids
        at = {t: i for i, t in enumerate(order_ids(db, [p["lib2_track_id"] for p in picked]))}
        picked.sort(key=lambda p: at[p["lib2_track_id"]])
    return {"tracks": picked, "total": total, "total_ms": total_ms}


def _version(title: str) -> str:
    """a title without what only says which edition it came from. a live cut
    or a remix is another song here: someone may be asking for exactly those"""
    from core.playlists.user_playlists import _plain
    return _plain(_EDITION.sub("", title)) or _plain(title) or title


_EDITION = re.compile(r"\s*[\(\[][^)\]]*\b(remaster(ed)?|mono|stereo|album version|original mix|explicit|clean|"
                      r"bonus track|deluxe|anniversary)\b[^)\]]*[\)\]]|\s+-\s+[^-]*\bremaster(ed)?\b.*$", re.I)


def _steps(ids: Iterable[int]) -> Iterable[List[int]]:
    step: List[int] = []
    for t in ids:
        step.append(t)
        if len(step) >= _STEP:
            yield step
            step = []
    if step:
        yield step


def _by_sound(db: Any, conn, spec: Dict[str, Any], where: str, args: List[Any], allow, size: int) -> List[int]:
    """the songs nearest the ones it should sound like, those first. the
    closest are picked whatever the order asked for"""
    from core.analysis import sonic
    among = None
    if spec["rules"]:
        among = {int(r[0]) for r in conn.execute(
            f"SELECT x.track_id FROM {song_facts.TABLE} x WHERE {where}", args)}
    # the seeds count when the rules let them in
    seeds = [t for t in spec["sounds_like"] if among is None or t in among]
    near = sonic.match(db, {t: 1.0 for t in spec["sounds_like"]}, limit=size * 4,
                       per_artist=spec["per_artist"] or size, allowed_ids=among, allow=allow)
    if not near and not sonic.in_index(db, spec["sounds_like"][0]):
        raise RuleError("SoulSync hasn't listened to those songs yet. Pick others, or try again later")
    return seeds + [int(m["track_id"]) for m in near]


# ── what the editor offers ────────────────────────────────────────────────

_offers: Dict[str, tuple] = {}


def offers(db: Any, profile_id: int) -> Dict[str, Any]:
    """what there is to pick from: genres, decades and file types with how many
    songs each has, and how many songs have a tempo. a profile that sees only
    part of the library gets the genres without the counts, which would tell it
    about the rest. {"ready": False, "progress"} until the library is read"""
    from core.analysis.sound_groups import _title_case
    state = song_facts.ready(db)
    if not state["ready"]:
        return {"ready": False, "progress": state["progress"]}
    key = str(getattr(db, "database_path", id(db)))
    with db._get_connection() as conn:
        version = song_facts.version(conn)
        kept = _offers.get(key)
        if not kept or kept[0] != version:
            t = song_facts.TABLE
            genres: Dict[str, int] = {}
            for text, n in conn.execute(f"SELECT g.genres, COUNT(*) FROM {t} x JOIN {song_facts.GENRES} g "
                                        "ON g.id = x.genre_id GROUP BY x.genre_id"):
                for name in json.loads(text):
                    genres[name] = genres.get(name, 0) + int(n)
            total, timed, first, last = conn.execute(
                f"SELECT COUNT(*), COUNT(bpm), MIN(CASE WHEN year > 1000 THEN year END), MAX(year) FROM {t}").fetchone()
            kept = (version, {
                "songs": int(total), "with_bpm": int(timed), "years": [first, last],
                "genres": [{"name": _title_case(g), "songs": n} for g, n in sorted(genres.items(), key=lambda i: (-i[1], i[0]))],
                "decades": [{"year": int(d) * 10, "songs": int(n)} for d, n in conn.execute(
                    f"SELECT year / 10, COUNT(*) FROM {t} WHERE year > 1000 GROUP BY 1 ORDER BY 1")],
                "formats": [{"name": f, "songs": int(n)} for f, n in conn.execute(
                    f"SELECT format, COUNT(*) FROM {t} WHERE format IS NOT NULL GROUP BY 1 ORDER BY 2 DESC")]})
            _offers[key] = kept
        out = dict(kept[1])
        if _checker(conn, profile_id, db) is not None:
            for part in ("genres", "decades", "formats"):
                out[part] = [{k: v for k, v in row.items() if k != "songs"} for row in out[part]]
            out["songs"] = out["with_bpm"] = None
    return {"ready": True, "progress": 1.0, **out}


def playlists_to_pick(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    """the profile's playlists a rule may name: not the ones that fill themselves"""
    from core.playlists.naming import effective_mirrored_name
    rows = db.get_mirrored_playlists(profile_id=int(profile_id), is_request_list=False, backfill_covers=False) or []
    return sorted(({"id": int(p["id"]), "name": effective_mirrored_name(p)} for p in rows if not is_smart(p)),
                  key=lambda p: str(p["name"]).casefold())


def songs_named(db: Any, ids: List[int], profile_id: int) -> List[Dict[str, Any]]:
    """the songs it should sound like, to show by name: gone ones and ones the
    profile may not see are left out, or an id would tell a hidden title"""
    from core.radio.smart import rows_for
    ids = [int(t) for t in ids]
    with db._get_connection() as conn:
        allow = _checker(conn, profile_id, db)
        if allow is not None:
            seen = allow(ids)
            ids = [t for t in ids if t in seen]
        rows = rows_for(conn, ids)
    return [{"id": t, "title": rows[t]["title"], "artist": rows[t]["artist"]} for t in ids if t in rows]


def about() -> Dict[str, Any]:
    """the fields, how each may be asked and what may pick the songs, so the
    editor and the checks here can't disagree"""
    return {"fields": [{"id": f, "label": label, "kind": kind, "unit": unit, "ops": list(R.OPS[kind])}
                       for f, (label, kind, unit) in R.FIELDS.items()],
            "sorts": [{"id": k, "label": v} for k, v in R.SORTS.items()],
            "limits": {"rules": R.MAX_RULES, "seeds": R.MAX_SEEDS, "songs": R.MAX_LENGTH, "default": R.DEFAULT_LENGTH}}


# ── keeping one ───────────────────────────────────────────────────────────

def _row(db: Any, playlist_id: int) -> Optional[Dict[str, Any]]:
    with db._get_connection() as conn:
        r = conn.execute("SELECT * FROM smart_playlists WHERE playlist_id = ?", (int(playlist_id),)).fetchone()
    return dict(r) if r else None


def get(db: Any, playlist_id: int) -> Optional[Dict[str, Any]]:
    """{"rules", "live", "checked_at", "changed_at", "problem"}"""
    row = _row(db, playlist_id)
    if not row:
        return None
    return {"rules": json.loads(row["spec_json"]), "live": bool(row["live"]), "checked_at": row["checked_at"],
            "changed_at": row["changed_at"], "problem": row["problem"]}


def _set(db: Any, playlist_id: int, **cols: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(f"UPDATE smart_playlists SET {', '.join(f'{c} = ?' for c in cols)} WHERE playlist_id = ?",
                     [*cols.values(), int(playlist_id)])
        conn.commit()


def create(db: Any, profile_id: int, name: Any, raw: Any, *, live: bool = True) -> Dict[str, Any]:
    from core.playlists.user_playlists import clean_name
    name, spec = clean_name(name), R.clean(raw)
    _asking_check(db, spec, profile_id)
    pid = db.mirror_playlist(source=SOURCE, source_playlist_id=uuid.uuid4().hex, name=name, tracks=[],
                             profile_id=int(profile_id), edit=True)
    if pid is None:
        raise RuntimeError("the playlist could not be saved")
    with db._get_connection() as conn:
        conn.execute("INSERT INTO smart_playlists(playlist_id, spec_json, live) VALUES (?, ?, 1)",
                     (int(pid), json.dumps(spec)))
        conn.commit()
    playlist = db.get_mirrored_playlist(int(pid))
    out = refresh(db, playlist)
    if not live:
        _set(db, pid, live=0)
    return {"playlist_id": int(pid), **out}


def update(db: Any, playlist: Dict[str, Any], *, name: Any = None, raw: Any = None,
           live: Optional[bool] = None) -> Dict[str, Any]:
    """new rules, another name, or on and off. on again, it catches up at once"""
    from core.playlists.user_playlists import clean_name
    pid = int(playlist["id"])
    was = get(db, pid)
    if raw is not None:
        spec = R.clean(raw)
        _asking_check(db, spec, int(playlist["profile_id"]))
        _set(db, pid, spec_json=json.dumps(spec), problem=None)
    if name is not None and clean_name(name) != playlist.get("name"):
        with db._get_connection() as conn:
            conn.execute("UPDATE mirrored_playlists SET name = ? WHERE id = ?", (clean_name(name), pid))
            conn.commit()
    if live is not None:
        _set(db, pid, live=int(live))
    fresh = db.get_mirrored_playlist(pid)
    if raw is not None or (live and was and not was["live"]):
        return refresh(db, fresh, even_off=raw is not None)
    return {"changed": False, "count": fresh.get("track_count") or 0}


def _asking_check(db: Any, spec: Dict[str, Any], profile_id: int) -> None:
    """a playlist these rules name has to be one this profile can open"""
    def named(rules: List[Dict[str, Any]]) -> Iterable[int]:
        for r in rules:
            if "rules" in r:
                yield from named(r["rules"])
            elif r["field"] == "playlist":
                yield from r["value"]
    wanted = set(named(spec["rules"]))
    if wanted:
        with db._get_connection() as conn:
            ask = _asking(db, conn, profile_id)
            if any(ask.songs_in(p) is None for p in wanted):
                raise RuleError("Pick playlists you can open. One that fills itself can't be used in another")


_filling: Dict[int, threading.Lock] = {}
_filling_lock = threading.Lock()


def refresh(db: Any, playlist: Dict[str, Any], *, even_off: bool = False) -> Dict[str, Any]:
    """check one again and write it down when its songs changed.
    {"changed", "count", "added", "removed"} plus "waiting" while the library
    is read for the first time, or "problem" with why the rules can't run"""
    from core.playlists.library_ids import _stamped
    from core.playlists.user_playlists import _stored_tracks, clean_track
    pid = int(playlist["id"])
    with _filling_lock:
        lock = _filling.setdefault(pid, threading.Lock())
    with lock:
        smart = get(db, pid)
        count = int(playlist.get("track_count") or 0)
        same = {"changed": False, "count": count, "added": 0, "removed": 0}
        if not smart or (not smart["live"] and not even_off):
            return same
        try:
            found = fill(db, smart["rules"], int(playlist["profile_id"]))
        except NotReady as exc:
            return {**same, "waiting": exc.progress}
        except RuleError as exc:
            # its songs stay: a playlist these rules name may come back
            _set(db, pid, checked_at=time.time(), problem=str(exc))
            return {**same, "problem": str(exc)}
        now = [t["lib2_track_id"] for t in found["tracks"]]
        had = [_stamped(r) for r in _stored_tracks(db, pid)]
        # made your own (#2506): what you put in stays, what you took out
        # stays out, and the rules fill in around it
        yours = bool(playlist.get("curated"))
        if now == had and not yours:
            _set(db, pid, checked_at=time.time(), problem=None)
            return same
        tracks = [t for t in (clean_track({"title": s["track_name"], "artist": s["artist_name"],
                                           "album": s["album_name"], "duration_ms": s["duration_ms"],
                                           "image_url": s["image_url"], "lib2_track_id": s["lib2_track_id"]})
                              for s in found["tracks"]) if t]
        if db.mirror_playlist(source=SOURCE, source_playlist_id=playlist["source_playlist_id"],
                              name=playlist["name"], tracks=tracks, profile_id=int(playlist["profile_id"]),
                              edit=not yours) is None:
            raise RuntimeError("the playlist could not be saved")
        if yours:
            now = [_stamped(r) for r in _stored_tracks(db, pid)]
            if now == had:
                _set(db, pid, checked_at=time.time(), problem=None)
                return same
        _set(db, pid, checked_at=time.time(), changed_at=time.time(), problem=None)
        return {"changed": True, "count": len(now), "added": len(set(now) - set(had)),
                "removed": len(set(had) - set(now))}


def _live(db: Any, profile_id: Optional[int], older_than_s: float) -> List[int]:
    with db._get_connection() as conn:
        mine = " AND p.profile_id = ?" if profile_id is not None else ""
        return [int(r[0]) for r in conn.execute(
            "SELECT p.id FROM smart_playlists s JOIN mirrored_playlists p ON p.id = s.playlist_id "
            f"WHERE s.live = 1 AND COALESCE(s.checked_at, 0) <= ?{mine} ORDER BY s.checked_at",
            [time.time() - older_than_s, *([int(profile_id)] if profile_id is not None else [])])]


def refresh_all(db: Any, *, profile_id: Optional[int] = None, older_than_s: float = 0) -> Dict[str, Any]:
    """every live one (of a profile). {"checked", "changed", "failed", "waiting"}"""
    out = {"checked": 0, "changed": 0, "failed": 0, "waiting": 0}
    for pid in _live(db, profile_id, older_than_s):
        playlist = db.get_mirrored_playlist(pid)
        if not playlist:
            continue
        try:
            got = refresh(db, playlist)
        except Exception as exc:  # noqa: BLE001 - one never stops the rest
            out["failed"] += 1
            logger.warning("smart playlist %s didn't refresh: %s", pid, exc)
            continue
        if got.get("waiting") is not None:
            out["waiting"] += 1
            break                            # none of them can be filled yet
        out["checked"] += 1
        out["changed"] += int(got["changed"])
        out["failed"] += int(bool(got.get("problem")))
    return out


_soon: Set[tuple] = set()
#: the test suite may turn this off, as song_facts.BACKGROUND
BACKGROUND = True


def refresh_soon(db: Any, profile_id: int) -> None:
    """the profile opened its playlists: check the ones not checked lately,
    without holding the page up"""
    key = (str(getattr(db, "database_path", id(db))), int(profile_id))
    try:
        if not BACKGROUND or not _live(db, int(profile_id), CHECK_AFTER_S):
            return
    except Exception as exc:  # noqa: BLE001 - the page opens whatever happens here
        logger.debug("smart playlists weren't looked at: %s", exc)
        return
    with _filling_lock:
        if key in _soon:
            return
        _soon.add(key)

    def run():
        try:
            refresh_all(db, profile_id=profile_id, older_than_s=CHECK_AFTER_S)
        except Exception as exc:  # noqa: BLE001 - it's checked again next time
            logger.debug("smart playlists weren't checked: %s", exc)
        finally:
            with _filling_lock:
                _soon.discard(key)

    threading.Thread(target=run, name="smart-playlists", daemon=True).start()


__all__ = ["SOURCE", "NotReady", "RuleError", "is_smart", "fill", "offers", "about", "playlists_to_pick",
           "songs_named", "get", "create", "update", "refresh",
           "refresh_all", "refresh_soon"]
