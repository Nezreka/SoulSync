"""the DJ: songs of your own library worked into what's playing.

three of its modes put a song between the ones in the queue (a bridge to the
next, a sound-alike, a second one by the same artist), three hold on to the
song they start from (its mood, its artist, its years) and the queue waits,
and one does something else every time.

the player sends the songs it has coming and gets back what goes where. it
owns the queue, this only picks. every song is one the profile may play, and
blocked artists, christmas in july and a song that's in the queue already
stay out, the same as in a radio (core/player/radio.py).
"""

from __future__ import annotations

import random
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from core.radio.smart import analyse_missing
from utils.logging_config import get_logger

logger = get_logger("player.dj")

# what the button offers, in this order. the players show these words, so they
# read the same on a phone, a tv and in the browser. ``holds``: the queue waits
MODES: List[Dict[str, Any]] = [
    {"id": "bridge", "name": "Bridge", "holds": False,
     "about": "A song between every two that leads from one to the next."},
    {"id": "twin", "name": "Sound-alikes", "holds": False,
     "about": "After every song, the one that sounds most like it."},
    {"id": "double", "name": "Two in a row", "holds": False,
     "about": "Every artist gets a second song."},
    {"id": "mood", "name": "Same mood", "holds": True,
     "about": "Keeps to how this song feels. Your queue waits."},
    {"id": "artist", "name": "Same artist", "holds": True,
     "about": "Stays with who's playing. Your queue waits."},
    {"id": "era", "name": "Same years", "holds": True,
     "about": "Songs from around the year this one came out. Your queue waits."},
    {"id": "surprise", "name": "Surprise me", "holds": False,
     "about": "Something else after every song."},
]
HOLDS = {m["id"] for m in MODES if m["holds"]}
IDS = [m["id"] for m in MODES]

QUEUE_MAX = 8                # songs of the queue one request plans for
HOLD_COUNT = 5               # songs a mode that holds on puts ahead
HOLD_MAX = 20
LOOK = 40                    # the best songs a pick is made from
LOOK_WIDE = 240              # the nearest by sound, before anything else is known about them
# how much who it's by and its genre count next to the sound. by sound alone a
# show tune sat between two rappers: it was the nearest, and nobody would play it
FIT = 0.5
FIT_MOOD = 0.4               # a feeling crosses genres more easily
ANOTHER_TAKE = 0.15          # an instrumental, a demo or a slowed copy only when it's that much nearer
YEARS = (2, 5, 10)           # either side of the song's own. wider when that's too few
YEARS_ENOUGH = 60
MAX_POOL = 400               # songs of one artist or a few years that are weighed

WORDS = {
    "not_playable": "That song isn't one of yours to play.",
    "no_next": "Nothing comes after this song yet, so there's no gap to fill.",
    "already": "Every artist here already has two in a row.",
    "no_year": "Nobody knows when this song came out.",
    "no_more": "Nothing else in your library fits right now.",
}


class Desk:
    """what every pick of one request shares: who's asking, and what's out"""

    def __init__(self, conn, music_db: Any, *, scope: Any, hide_explicit: bool, profile_id: int,
                 used: Sequence[int], rng: random.Random):
        from core.discovery.blocked import BlockedArtists
        from core.discovery.feedback import Taste
        from core.holiday_music import policy
        from core.listening_scope import listening_owner
        from core.radio import smart
        self.conn, self.db, self.rng, self.profile_id = conn, music_db, rng, profile_id
        self.scope, self.hide_explicit = scope, hide_explicit
        self.skip = BlockedArtists.load(music_db, profile_id).library_artist_ids()
        self.taste = Taste.load(music_db, profile_id)
        self.owner = listening_owner(music_db, profile_id)
        self.liked = smart._liked(music_db, profile_id)
        self.now = datetime.now(timezone.utc).replace(tzinfo=None)
        self.rules = policy(music_db)
        self.rows: Dict[int, Dict[str, Any]] = {}
        self.ok: Dict[int, bool] = {}
        self._similar: Dict[Tuple[int, ...], Dict[int, float]] = {}
        self.used: Set[int] = {int(i) for i in used}
        self.songs: Set[str] = {self._song(r) for r in self.look(list(self.used)).values()}
        self.festive = False
        try:
            from core.analysis import sonic
            self.idx = sonic.get_index(music_db)
        except Exception as exc:  # noqa: BLE001 - no analysis yet is how a new server starts
            logger.debug("the dj has no sonic index: %s", exc)
            self.idx = None

    def look(self, ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
        from core.radio.smart import rows_for
        new = [int(i) for i in ids if int(i) not in self.rows]
        if new:
            self.rows.update(rows_for(self.conn, new))
        return {int(i): self.rows[int(i)] for i in ids if int(i) in self.rows}

    @staticmethod
    def _song(row: Dict[str, Any]) -> str:
        from core.personalized.daily_mixes import song_key
        return song_key(row.get("artist"), row.get("title"))

    def holiday(self, row: Dict[str, Any]) -> bool:
        from core.radio.smart import _holiday_row
        return bool(self.rules.is_holiday(_holiday_row(row)))

    def playable(self, ids: Sequence[int]) -> Set[int]:
        from core.player.playlists import playable_ids
        new = [int(i) for i in ids if int(i) not in self.ok]
        if new:
            may = playable_ids(self.conn, new, scope=self.scope, hide_explicit=self.hide_explicit)
            self.ok.update((i, i in may) for i in new)
        return {int(i) for i in ids if self.ok[int(i)]}

    def may(self, ids: Sequence[int]) -> Set[int]:
        """the ones of these it may pick: playable, and not out for a reason"""
        from core.personalized.daily_mixes import is_filler
        rows = self.look([i for i in ids if int(i) not in self.used])
        out = self.playable(list(rows))
        return {i for i in out if rows[i].get("artist_id") not in self.skip
                and self._song(rows[i]) not in self.songs and not is_filler(rows[i]["title"], rows[i]["duration"])
                and (self.festive or self.rules.allows_holiday or not self.holiday(rows[i]))}

    def take(self, track_id: int) -> int:
        self.used.add(int(track_id))
        row = self.look([track_id]).get(int(track_id))
        if row:
            self.songs.add(self._song(row))
        return int(track_id)

    def known(self, track_id: int) -> bool:
        return self.idx is not None and int(track_id) in self.idx.row

    def weights(self, ids: Sequence[int]) -> Dict[int, float]:
        """how much this listener would like to hear each, the sound aside"""
        from core.playlists.user_playlists import track_key
        from core.radio import smart
        heard = smart.listening(self.conn, self.owner, list(ids), self.now)
        out: Dict[int, float] = {}
        for i, r in self.look(ids).items():
            w = smart.listening_factor(*heard.get(i, (0, 9999.0))) * self.taste.artist_factor(r.get("artist"))
            if self.liked and track_key({"track_name": r["title"], "artist_name": r["artist"]}) in self.liked:
                w *= smart.LIKED
            out[i] = w
        return out

    def near(self, track_id: int, ids: Sequence[int]) -> Dict[int, float]:
        """how alike each sounds to this song, for the ones that were analysed"""
        if not self.known(track_id):
            return {}
        have = [int(i) for i in ids if int(i) in self.idx.row]
        if not have:
            return {}
        sims = self.idx.vecs[[self.idx.row[i] for i in have]] @ self.idx.vecs[self.idx.row[int(track_id)]]
        return {i: float(s) for i, s in zip(have, sims, strict=True)}

    def fit(self, songs: Sequence[int], ids: Sequence[int]) -> Dict[int, float]:
        """how well each goes with these songs by who it's by and its genre,
        0..1, counted the way a radio does"""
        from core.radio import smart
        mine = self.look(songs)
        rows = self.look(ids)
        theirs = {r["artist_id"] for r in mine.values()}
        similar = self.similar(theirs)
        genre = smart.genre_match(mine.values(), list(rows.values()))
        return {i: 1.0 if r["artist_id"] in theirs else 0.35 + 0.6 * similar[r["artist_id"]]
                if r["artist_id"] in similar else smart.SOUND_ONLY + smart.SOUND_GENRE * genre.get(i, 0.3)
                for i, r in rows.items()}

    def similar(self, artists: Set[int]) -> Dict[int, float]:
        from core.radio import smart
        key = tuple(sorted(a for a in artists if a))
        if key not in self._similar:
            self._similar[key] = smart._similar_artists(self.conn, key, self.profile_id) if key else {}
        return self._similar[key]

    def performer(self, track_id: int) -> Tuple[Optional[int], str]:
        """who plays it. the album's artist says nothing on a compilation"""
        row = self.look([track_id]).get(int(track_id)) or {}
        album_artist = self.conn.execute("SELECT name FROM lib2_artists WHERE id = ?",
                                         (row.get("artist_id"),)).fetchone()
        name = str(album_artist[0] if album_artist else "")
        if name.casefold() not in ("various artists", "various", "va"):
            return row.get("artist_id"), name
        credit = self.conn.execute(
            "SELECT a.id, a.name FROM lib2_track_artists ta JOIN lib2_artists a ON a.id = ta.artist_id "
            "WHERE ta.track_id = ? ORDER BY ta.role = 'featured', ta.position, a.id", (int(track_id),)).fetchone()
        return (int(credit[0]), str(credit[1])) if credit else (None, str(row.get("artist") or ""))

    def songs_by(self, artist_id: int) -> List[int]:
        """their songs, on their own records and on other people's"""
        ids = [int(r[0]) for r in self.conn.execute(
            "SELECT own.id FROM lib2_albums al JOIN lib2_tracks own ON own.album_id = al.id "
            "WHERE al.primary_artist_id = ? "
            "UNION SELECT track_id FROM lib2_track_artists WHERE artist_id = ? AND role = 'primary'",
            (int(artist_id), int(artist_id)))]
        if len(ids) > MAX_POOL:
            ids = self.rng.sample(ids, MAX_POOL)
        ok = self.may(ids)
        return [i for i in ids if i in ok]


def _around(desk: Desk, songs: Sequence[int], *, others: bool = False) -> List[int]:
    """what could go with these: the nearest by sound, and songs by artists
    like theirs. ``others``: by somebody else"""
    from core.analysis import sonic
    from core.radio import smart
    mine = {r["artist_id"] for r in desk.look(songs).values()}
    skip = set(desk.skip) | (mine if others else set())
    found = [int(m["track_id"]) for m in sonic.match(
        desk.db, {int(s): 1.0 for s in songs}, limit=LOOK_WIDE, per_artist=4, exclude=desk.used,
        skip_artists=skip, blend=True, allow=desk.may)]
    by = smart._artist_songs(desk.conn, [a for a in desk.similar(mine) if a not in skip], desk.rng)
    ok = desk.may(by)
    return list(dict.fromkeys([*found, *(i for i in by if i in ok)]))


def _best(desk: Desk, ids: Sequence[int], score: Dict[int, float]) -> Optional[int]:
    """the best of them. one that was on today or this week, and another take
    of a song (a demo, a slowed copy), come after one that's nearly as good"""
    from core.personalized.recipes import _ANOTHER_TAKE
    from core.radio import smart
    top = sorted((i for i in ids if i in score), key=lambda i: -score[i])[:12]
    if not top:
        return None
    rows, heard = desk.look(top), smart.listening(desk.conn, desk.owner, top, desk.now)

    def worth(i: int) -> float:
        days = heard.get(i, (0, 9999.0))[1]
        return (score[i] - (0.3 if days < 1 else 0.1 if days < 7 else 0.0)
                - (ANOTHER_TAKE if _ANOTHER_TAKE.search(str(rows[i].get("title") or "")) else 0.0))
    return max(top, key=worth)


def _by_name(desk: Desk, songs: Sequence[int], count: int = 1, *, others: bool = True) -> List[int]:
    """a song nobody has listened to yet goes by similar artists, like a radio"""
    from core.radio import smart
    mine = {r["artist_id"] for r in desk.look(songs).values()} if others else set()

    def allow(ids):
        ok = desk.may(ids)
        return {i for i in ok if desk.rows[i]["artist_id"] not in mine} if mine else ok
    rows = smart.pick(desk.db, songs, limit=count, exclude=desk.used, profile_id=desk.profile_id,
                      allow=allow, even=len(songs) > 1, rng=desk.rng)
    return [int(r["id"]) for r in rows]


def _bridge(desk: Desk, song: int, after: Optional[int]) -> List[int]:
    if after is None:
        return []
    if not (desk.known(song) and desk.known(after)):
        return _by_name(desk, [song, after])
    from core.analysis.sonic import _nudge_between
    # by somebody else, or it's no way from one to the other. a small library may have nobody
    pool = ([i for i in _around(desk, [song, after], others=True) if desk.known(i)]
            or [i for i in _around(desk, [song, after]) if desk.known(i)])
    if not pool:
        return []
    idx = desk.idx
    at = np.array([idx.row[i] for i in pool])
    a, b = idx.row[int(song)], idx.row[int(after)]
    fit = desk.fit([song, after], pool)
    from_a, to_b = idx.vecs[at] @ idx.vecs[a], idx.vecs[at] @ idx.vecs[b]
    # as near to both as it gets: near to only one of them is no bridge
    score = (np.minimum(from_a, to_b) + 0.25 * np.maximum(from_a, to_b) + FIT * np.array([fit.get(i, 0.0) for i in pool])
             + _nudge_between(idx, a, at) + _nudge_between(idx, b, at))
    got = _best(desk, pool, dict(zip(pool, score.tolist(), strict=True)))
    return [got] if got else []


def _twin(desk: Desk, song: int, _after: Optional[int] = None) -> List[int]:
    if not desk.known(song):
        return _by_name(desk, [song])
    pool = [i for i in _around(desk, [song], others=True) if desk.known(i)]
    near, fit = desk.near(song, pool), desk.fit([song], pool)
    got = _best(desk, pool, {i: near[i] + FIT * fit.get(i, 0.0) for i in pool})
    return [got] if got else []


def _double(desk: Desk, song: int, _after: Optional[int] = None) -> List[int]:
    artist, _name = desk.performer(song)
    return _from_pool(desk, song, desk.songs_by(artist), 1, per_artist=1) if artist else []


def _from_pool(desk: Desk, song: int, pool: List[int], count: int, *, per_artist: int) -> List[int]:
    """a weighted draw: what this listener likes, leaning to what sounds like ``song``"""
    from core.radio import smart
    if not pool:
        return []
    weight = desk.weights(pool)
    sound = smart.sound_factor(desk.near(song, pool))
    fit = desk.fit([song], pool)
    rows = desk.look(pool)
    draw = smart.draw(list(rows.values()), {i: weight[i] * sound.get(i, 1.0) * fit[i] ** 2 for i in rows}, count, desk.rng,
                      artist_cap=per_artist, album_cap=max(2, count // 2), skip_songs=desk.songs)
    return [int(r["id"]) for r in smart.flow(draw, desk.idx, int(song))]


def _mood(desk: Desk, song: int, count: int) -> List[int]:
    """how a song feels: how loud, bright, heavy on the drums, fast and minor
    it is. who it's by and its genre count for less here"""
    if not desk.known(song):
        return _by_name(desk, [song], count, others=False)
    idx = desk.idx
    ids = [i for i in _around(desk, [song]) if desk.known(i)]
    if not ids:
        return []
    from core.radio import smart
    near, fit = desk.near(song, ids), desk.fit([song], ids)
    at, here = [idx.row[i] for i in ids], idx.row[int(song)]
    apart = np.sqrt(np.mean((idx.feel[at] - idx.feel[here]) ** 2, axis=1))
    pace = np.ones(len(ids))
    bpm = float(idx.bpm[here])
    if np.isfinite(bpm) and bpm > 0:
        theirs = np.nan_to_num(idx.bpm[at], nan=bpm * 1.1)
        off = np.minimum.reduce([np.abs(theirs - bpm), np.abs(theirs * 2 - bpm), np.abs(theirs / 2 - bpm)])
        pace = np.exp(-off / 25.0)
    likes = desk.weights(ids)
    weight = {i: likes.get(i, 1.0) * float(np.exp(3.0 * (near[i] + FIT_MOOD * fit[i]) - 1.6 * a) * p)
              for i, a, p in zip(ids, apart, pace, strict=True)}
    rows = desk.look(ids)
    # the forty that feel most like it. a draw over all of them lets a far one in now and then
    best = sorted(rows, key=lambda i: -weight[i])[:LOOK]
    draw = smart.draw([rows[i] for i in best], weight, count, desk.rng, artist_cap=max(1, count // 4),
                      skip_songs=desk.songs)
    return [int(r["id"]) for r in smart.flow(draw, idx, int(song))]


# when a song came out: its own first release, or the album's. a compilation's
# year is the compilation's, not its songs'
_OUT = ("COALESCE(NULLIF(CAST(substr(t.original_release_date, 1, 4) AS INTEGER), 0), "
        "CASE WHEN al.album_type = 'compilation' THEN NULL ELSE "
        "COALESCE(NULLIF(CAST(substr(al.original_release_date, 1, 4) AS INTEGER), 0), al.year) END)")


def _year(desk: Desk, song: int) -> Optional[int]:
    r = desk.conn.execute(f"SELECT {_OUT} FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
                          "WHERE t.id = ?", (int(song),)).fetchone()
    return int(r[0]) if r and r[0] and 1900 < int(r[0]) < 2200 else None


def _era(desk: Desk, song: int, count: int) -> List[int]:
    year = _year(desk, song)
    if year is None:
        return []
    ids: List[int] = []
    span = 0
    for span in YEARS:
        # by the album's year first, which the index answers alone. a few years
        # of a big library are fifty thousand songs, too many to read one by one
        ids = [int(r[0]) for r in desk.conn.execute(
            "SELECT t.id FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id "
            "WHERE al.year BETWEEN ? AND ?", (year - span, year + span)) if int(r[0]) not in desk.used]
        if len(ids) >= YEARS_ENOUGH:
            break
    if len(ids) > MAX_POOL:
        # half of them for their sound, half for the luck of it
        near = desk.near(song, ids)
        best = sorted(near, key=lambda i: -near[i])[:MAX_POOL // 2]
        taken = set(best)
        rest = [i for i in ids if i not in taken]
        ids = best + desk.rng.sample(rest, min(len(rest), MAX_POOL - len(best)))
    # the album's year can be a reissue's, so the ones weighed are asked for their own
    theirs = {int(r[0]): r[1] for r in desk.conn.execute(
        f"SELECT t.id, {_OUT} FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
        f"WHERE t.id IN ({','.join('?' * len(ids))})", ids)}
    ids = [i for i in ids if theirs.get(i) and abs(int(theirs[i]) - year) <= span]
    ok = desk.may(ids)
    return _from_pool(desk, song, [i for i in ids if i in ok], count, per_artist=max(1, count // 4))


def _surprise(desk: Desk, song: int, after: Optional[int]) -> Tuple[str, List[int]]:
    ways = ["twin", "double", "mood", "era"] + (["bridge"] if after else [])
    desk.rng.shuffle(ways)
    for way in ways:
        got = (_mood(desk, song, 1) if way == "mood" else _era(desk, song, 1) if way == "era"
               else _BETWEEN[way](desk, song, after))
        if got:
            return way, got
    return "surprise", []


_BETWEEN = {"bridge": _bridge, "twin": _twin, "double": _double}
_STAY = {"mood": _mood, "era": _era}


def _hold(desk: Desk, mode: str, start: int, count: int) -> Tuple[List[int], Optional[str]]:
    if mode == "artist":
        artist, _name = desk.performer(start)
        pool = desk.songs_by(artist) if artist else []
        return _from_pool(desk, start, pool, count, per_artist=count), None
    if mode == "era" and _year(desk, start) is None:
        return [], "no_year"
    return _STAY[mode](desk, start, count), None


def picks(conn, music_db: Any, mode: str, queue: Sequence[int], *, scope: Any, hide_explicit: bool,
          start: Optional[int] = None, last: bool = False, recent: Sequence[int] = (),
          exclude: Sequence[int] = (), count: int = HOLD_COUNT, profile_id: int = 1,
          rng: Optional[random.Random] = None) -> Dict[str, Any]:
    """{"mode", "holds", "picks": [{"at", "mode", "track"}], "planned", "reason", "message"}.

    ``queue`` is the songs to plan for, in order (the one playing first when
    it has no song of the DJ's after it yet), ``last`` whether anything comes
    after them. ``at`` is which of them a pick goes after, and ``planned`` how
    many of them, from the front, have had their turn: the rest is asked about
    again when it's closer. ``start`` is the song a mode that holds on was
    switched on with. ``recent`` is what just played, newest first, ``exclude``
    what else shouldn't come"""
    queue = [int(i) for i in queue][:QUEUE_MAX]
    rng = rng or random.Random()
    holds = mode in HOLDS
    begin = int(start) if holds and start else (queue[0] if queue else None)
    out: Dict[str, Any] = {"mode": mode, "holds": holds, "picks": [], "planned": 0, "reason": None, "message": None}

    def nothing(reason: str) -> Dict[str, Any]:
        return {**out, "reason": reason, "message": WORDS[reason]}

    if begin is None:
        return nothing("not_playable")
    if not holds:
        analyse_missing(music_db, queue[:2])
    elif mode != "artist":
        analyse_missing(music_db, [begin])
    desk = Desk(conn, music_db, scope=scope, hide_explicit=hide_explicit, profile_id=profile_id,
                used=[*queue, *recent, *exclude, begin], rng=rng)
    if begin not in desk.playable([begin]):
        return nothing("not_playable")
    here = [r for r in desk.look([begin, *queue]).values()]
    desk.festive = bool(here) and sum(desk.holiday(r) for r in here) * 2 >= len(here)

    made: List[Tuple[int, str, int]] = []
    if holds:
        got, why = _hold(desk, mode, begin, max(1, min(int(count or HOLD_COUNT), HOLD_MAX)))
        if why:
            return nothing(why)
        made = [(0, mode, i) for i in got]
        out["planned"] = min(1, len(queue))
    else:
        by = {i: desk.performer(i)[0] for i in queue} if mode == "double" else {}
        before = desk.performer(recent[0])[0] if mode == "double" and recent else None
        twos = 0
        for n, song in enumerate(queue):
            after = queue[n + 1] if n + 1 < len(queue) else None
            if after is None and not last:
                break                      # what comes next isn't known here
            if after is None and mode == "bridge":
                break
            if n and desk.idx is not None and mode in ("bridge", "twin", "surprise") and not (
                    desk.known(song) and (after is None or desk.known(after))):
                break                      # its turn comes, and it can be listened to until then
            way, got = mode, []
            if mode == "double" and by[song] and by[song] in (
                    by.get(after), by.get(queue[n - 1]) if n else before):
                twos += 1
            elif mode == "surprise":
                way, got = _surprise(desk, song, after)
            else:
                got = _BETWEEN[mode](desk, song, after)
            made += [(n, way, desk.take(i)) for i in got]
            out["planned"] = n + 1
        if not out["planned"]:
            return nothing("no_next")
        if not made and twos == out["planned"]:
            return nothing("already") | {"planned": out["planned"]}
    if not made:
        return nothing("no_more") | {"planned": out["planned"]}
    from core.player.playlists import _facts
    from core.player.radio import _row
    facts = _facts(conn, [i for _n, _w, i in made])
    return {**out, "picks": [{"at": n, "mode": way, "track": _row(i, facts[i])} for n, way, i in made if i in facts]}


__all__ = ["MODES", "IDS", "HOLDS", "QUEUE_MAX", "picks"]
