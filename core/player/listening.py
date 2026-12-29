"""listening together: a party that plays music (parties.py has the films).

one queue for the room, one clock. the party row says which song is on and
when it began (``position`` at ``position_at``), like a film's, and the song
after it begins the moment this one's length is over: worked out from the
clock whenever anyone asks, so the room goes on whoever's tab closes and
everybody lands on the same song at the same place.

the host steers (or everyone, ``control_mode``), and says who may add songs
(``adds``): only the host, others by suggestion, or anyone. who may play a
song is not known here: the api asks that for each viewer (player_listening).

a jukebox (``sound`` "host") is a room in one place: only the host's player
makes a sound, everybody else picks. what people ask for comes before the
songs it was started with, and they take turns: five songs from one person
don't push back everybody else's. nobody takes it over when the host goes, a
phone in somebody's pocket would start to play. ``player`` is the one device
that does: the tv plays while the same person picks songs on their phone.
"""

from __future__ import annotations

import json
import re
import secrets
import time
from typing import Any, Dict, Iterable, List, Optional

from core.player import parties as P
from core.player.parties import PartyError
from core.player.party_bell import rings

KIND = "track"
MUSIC_TABLE = "player_listening"
SONGS_TABLE = "player_listening_songs"

ADDS = ("host", "suggest", "everyone")
SOUND = ("all", "host")
PLAYER_KEY = re.compile(r"[A-Za-z0-9_-]{8,64}")
MAX_SONGS = 500
KEEP_PLAYED = 20            # what stays before the song that's on, once the queue is full
MAX_SUGGESTIONS = 20        # waiting, per person
MAX_GUEST_AHEAD = 10        # songs of one guest by link that are still to come

EMPTY_AFTER_SEC = 10 * 60.0  # nobody's player asked for this long: over
HOST_GONE_SEC = 5 * 60.0     # the host's player went quiet: someone who's here steers
HERE_SEC = 60.0
START_IN_SEC = 2.0           # play again: long enough for every player to hear about it first

_PARTY = ("id, host_profile_id, title, item_type, item_id, meta_json, show_id, status, scheduled_for, "
          "control_mode, position, position_at, lobby_track_json, created_at, updated_at")
_SONG = "id, track_id, title, artist, album, album_id, artwork, duration_ms, added_by, asked"
_SONG_KEYS = tuple(_SONG.split(", "))

_ready: set = set()


def ensure_schema(db: Any) -> None:
    P.ensure_schema(db)
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {MUSIC_TABLE} (
                party_id TEXT PRIMARY KEY,
                song_id INTEGER,
                adds TEXT NOT NULL DEFAULT 'suggest',
                finished INTEGER NOT NULL DEFAULT 0,
                rev INTEGER NOT NULL DEFAULT 1,
                sound TEXT NOT NULL DEFAULT 'all',
                player TEXT
            )""")
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {SONGS_TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                party_id TEXT NOT NULL,
                place INTEGER NOT NULL,
                suggested INTEGER NOT NULL DEFAULT 0,
                track_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                artist TEXT,
                album TEXT,
                album_id INTEGER,
                artwork TEXT,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                added_by INTEGER NOT NULL,
                asked INTEGER NOT NULL DEFAULT 0
            )""")
        for table, column, kind in ((MUSIC_TABLE, "sound", "TEXT NOT NULL DEFAULT 'all'"), (MUSIC_TABLE, "player", "TEXT"),
                                    (SONGS_TABLE, "asked", "INTEGER NOT NULL DEFAULT 0")):
            if column not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {SONGS_TABLE}_party ON {SONGS_TABLE} (party_id, suggested, place)")
        conn.commit()
    _ready.add(key)


# ── reading ───────────────────────────────────────────────────────────────

def _row(conn: Any, party_id: str) -> Any:
    return conn.execute(f"SELECT {_PARTY} FROM {P.PARTIES_TABLE} WHERE id = ?", (str(party_id),)).fetchone()


def _songs(conn: Any, party_id: str, *, suggested: bool = False) -> List[Dict[str, Any]]:
    return [dict(zip(_SONG_KEYS, r, strict=True)) for r in conn.execute(
        f"SELECT {_SONG} FROM {SONGS_TABLE} WHERE party_id = ? AND suggested = ? ORDER BY place, id",
        (str(party_id), int(suggested))).fetchall()]


def _music(conn: Any, party_id: str) -> Optional[Dict[str, Any]]:
    r = conn.execute(f"SELECT song_id, adds, finished, rev, sound, player FROM {MUSIC_TABLE} WHERE party_id = ?",
                     (str(party_id),)).fetchone()
    return {"song_id": r[0], "adds": r[1], "finished": bool(r[2]), "rev": int(r[3]), "sound": r[4],
            "player": r[5]} if r else None


def is_jukebox(conn: Any, party_id: str) -> bool:
    return bool(conn.execute(f"SELECT 1 FROM {MUSIC_TABLE} WHERE party_id = ? AND sound = 'host'",
                             (str(party_id),)).fetchone())


def device_key(raw: Any) -> Optional[str]:
    """what a player calls itself, a number it made up"""
    return raw if isinstance(raw, str) and PLAYER_KEY.fullmatch(raw) else None


def elsewhere(db: Any, party_id: str, profile_id: int, player: Optional[str]) -> bool:
    """the host's own second screen on a jukebox: another device of theirs plays"""
    ensure_schema(db)
    with db._get_connection() as conn:
        row, music = _row(conn, party_id), _music(conn, party_id)
    return bool(row and music and music["sound"] == "host" and int(row[1]) == int(profile_id)
                and music["player"] and music["player"] != player)


def about(conn: Any, party: Dict[str, Any], *, rev: Optional[int] = None, full: bool = True) -> Optional[Dict[str, Any]]:
    """the room's music for one viewer. ``rev``: the queue they already have;
    the songs are only sent when it changed. ``full`` off: only the song that's on"""
    music = _music(conn, party["id"])
    if not music:
        return None
    mine = party["can_control"] or music["adds"] == "everyone"
    out = {**music, "can_add": "yes" if mine else ("suggest" if music["adds"] == "suggest" else "no"),
           "plays": music["sound"] == "all" or party["is_host"]}
    if not full:
        song = conn.execute(f"SELECT {_SONG} FROM {SONGS_TABLE} WHERE id = ?", (music["song_id"],)).fetchone()
        return {**out, "song": dict(zip(_SONG_KEYS, song, strict=True)) if song else None}
    if rev is None or rev != music["rev"]:
        out["songs"] = _songs(conn, party["id"])
        out["suggestions"] = _songs(conn, party["id"], suggested=True)
    return out


def _seconds(song: Dict[str, Any]) -> float:
    return max(0, int(song.get("duration_ms") or 0)) / 1000.0


def _face(song: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in (("title", song.get("title")), ("subtitle", song.get("artist")),
                              ("artwork", song.get("artwork"))) if v}


# ── the clock ─────────────────────────────────────────────────────────────

def _put_on(conn: Any, party_id: str, song: Dict[str, Any], *, status: str, position: float, at: float,
            now: float, finished: bool = False, resume_at: Optional[float] = None,
            was: Optional[tuple] = None) -> bool:
    """this song is on. ``was``: only while the clock is still (position,
    position_at): someone who skipped a song meanwhile is right"""
    meta = _face(song)
    if resume_at is not None:
        meta["resume_at"] = round(resume_at, 2)
    guard, args = ("", ()) if was is None else (" AND status = 'playing' AND position = ? AND position_at = ?", was)
    cur = conn.execute(
        f"UPDATE {P.PARTIES_TABLE} SET item_id = ?, meta_json = ?, status = ?, position = ?, position_at = ?, "
        f"updated_at = ? WHERE id = ?{guard}",
        (str(song["track_id"]), json.dumps(meta), status, position, at, now, str(party_id), *args))
    if cur.rowcount:
        conn.execute(f"UPDATE {MUSIC_TABLE} SET song_id = ?, finished = ? WHERE party_id = ?",
                     (song["id"], int(finished), str(party_id)))
    return bool(cur.rowcount)


def catch_up(conn: Any, row: Any, now: float) -> Any:
    """the party row as it is now: songs that ended since anyone asked are
    behind it, a room nobody is in is over, a host who's gone is replaced"""
    if row is None or row[3] != KIND or row[7] == "ended":
        return row
    party_id, host_id, status = row[0], int(row[1]), row[7]
    position, position_at = float(row[10]), float(row[11])
    # a guest by link (below zero) doesn't keep a room going, or take it over
    seen = conn.execute(f"SELECT profile_id, seen_at FROM {P.MEMBERS_TABLE} WHERE party_id = ? AND profile_id > 0 "
                        "ORDER BY joined_at",
                        (party_id,)).fetchall()
    if is_jukebox(conn, party_id):
        # only the host's player is the music. the rest can wait for it, not go on without
        seen = [s for s in seen if int(s[0]) == host_id]
    if not seen or now - max(float(s[1]) for s in seen) > EMPTY_AFTER_SEC:
        conn.execute(f"UPDATE {P.PARTIES_TABLE} SET status = 'ended', updated_at = ? WHERE id = ?", (now, party_id))
        conn.commit()
        return _row(conn, party_id)
    if now - next((float(at) for p, at in seen if int(p) == host_id), 0.0) > HOST_GONE_SEC:
        here = next((int(p) for p, at in seen if now - float(at) <= HERE_SEC), None)
        if here is not None:
            conn.execute(f"UPDATE {P.PARTIES_TABLE} SET host_profile_id = ? WHERE id = ? AND host_profile_id = ?",
                         (here, party_id, host_id))
            conn.commit()
            row = _row(conn, party_id)
    if status != "playing":
        return row
    music = _music(conn, party_id)
    on = conn.execute(f"SELECT duration_ms FROM {SONGS_TABLE} WHERE id = ?",
                      (music["song_id"],)).fetchone() if music else None
    if on is None or not on[0] or position + (now - position_at) < on[0] / 1000.0:
        return row
    songs = _songs(conn, party_id)
    i = next(n for n, s in enumerate(songs) if s["id"] == music["song_id"])
    began = position_at - position
    while _seconds(songs[i]) and now >= began + _seconds(songs[i]):
        if i + 1 >= len(songs):
            _put_on(conn, party_id, songs[i], status="paused", position=_seconds(songs[i]), at=now, now=now,
                    finished=True, was=(position, position_at))
            conn.commit()
            return _row(conn, party_id)
        began += _seconds(songs[i])
        i += 1
    _put_on(conn, party_id, songs[i], status="playing", position=0.0, at=began, now=now,
            was=(position, position_at))
    conn.commit()
    return _row(conn, party_id)


# ── starting, steering ────────────────────────────────────────────────────

def _insert(conn: Any, party_id: str, songs: Iterable[Dict[str, Any]], *, by: int, place: int,
            suggested: bool = False, asked: bool = True) -> List[int]:
    ids = []
    for n, s in enumerate(songs):
        cur = conn.execute(
            f"INSERT INTO {SONGS_TABLE} (party_id, place, suggested, track_id, title, artist, album, album_id, "
            "artwork, duration_ms, added_by, asked) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (party_id, place + n, int(suggested), int(s["track_id"]), str(s["title"] or "Untitled")[:300],
             s.get("artist"), s.get("album"), s.get("album_id"), s.get("artwork"),
             max(0, int(s.get("duration_ms") or 0)), int(by), int(asked)))
        ids.append(int(cur.lastrowid))
    return ids


def _say(conn: Any, party_id: str, profile_id: int, what: str, now: float) -> None:
    # never a song's name: a profile that may not hear it reads this too
    conn.execute(f"INSERT INTO {P.MESSAGES_TABLE} (party_id, profile_id, kind, body, created_at) "
                 "VALUES (?, ?, 'system', ?, ?)", (party_id, int(profile_id), what, now))


def _count(n: int) -> str:
    return "a song" if n == 1 else f"{n} songs"


def start(db: Any, host_profile_id: int, body: Dict[str, Any], songs: List[Dict[str, Any]], *,
          now: Optional[float] = None) -> Dict[str, Any]:
    """a room for these songs, playing from ``index`` at ``position``"""
    ensure_schema(db)
    songs = songs[:MAX_SONGS]
    if not songs:
        raise PartyError("There's nothing here this profile can play")
    t = time.time() if now is None else float(now)
    index = min(max(0, int(body.get("index") or 0)), len(songs) - 1)
    first = songs[index]
    at = max(0.0, P._position(body.get("position") or 0))
    if _seconds(first):
        at = min(at, max(0.0, _seconds(first) - 1.0))
    title = str(body.get("title") or "").strip()[:120] or "Listening together"
    mode = body.get("control_mode") if body.get("control_mode") in P.ALLOWED_CONTROL_MODES else "host"
    sound = body.get("sound") if body.get("sound") in SOUND else "all"
    adds = body.get("adds") if body.get("adds") in ADDS else ("everyone" if sound == "host" else "suggest")
    party_id = secrets.token_hex(4)
    with db._get_connection() as conn:
        P._sweep_stale(conn, t)
        gone = f"(SELECT id FROM {P.PARTIES_TABLE} WHERE status = 'ended' AND item_type = '{KIND}')"
        for table in (SONGS_TABLE, MUSIC_TABLE):
            conn.execute(f"DELETE FROM {table} WHERE party_id IN {gone}")
        ids = _insert(conn, party_id, songs, by=host_profile_id, place=0, asked=False)
        on = {**first, "id": ids[index]}
        conn.execute(
            f"INSERT INTO {P.PARTIES_TABLE} ({_PARTY}) VALUES (?, ?, ?, ?, ?, '{{}}', NULL, 'playing', NULL, ?, 0, ?, "
            "NULL, ?, ?)",
            (party_id, int(host_profile_id), title, KIND, str(first["track_id"]), mode, t, t, t))
        conn.execute(f"INSERT INTO {MUSIC_TABLE} (party_id, song_id, adds, sound, player) VALUES (?, ?, ?, ?, ?)",
                     (party_id, on["id"], adds, sound, device_key(body.get("player"))))
        _put_on(conn, party_id, on, status="playing", position=at, at=t, now=t)
        conn.execute(f"INSERT INTO {P.MEMBERS_TABLE} (party_id, profile_id, status, ready, joined_at, seen_at) "
                     "VALUES (?, ?, 'joined', 1, ?, ?)", (party_id, int(host_profile_id), t, t))
        _say(conn, party_id, host_profile_id, "Started the jukebox" if sound == "host" else "Started listening together", t)
        conn.commit()
        return P._hydrate_party(conn, _row(conn, party_id), int(host_profile_id), t, include_messages=True)


class _Room:
    """one change to a room: who's asking, checked, and what's in it"""

    def __init__(self, conn: Any, party_id: str, profile_id: int, *, is_admin: bool, now: float):
        row = catch_up(conn, _row(conn, party_id), now)
        if not row or row[3] != KIND or row[7] == "ended":
            raise PartyError("This listening party has ended")
        self.conn, self.id, self.me, self.now = conn, row[0], int(profile_id), now
        self.host = int(row[1]) == self.me or is_admin
        here = conn.execute(f"SELECT 1 FROM {P.MEMBERS_TABLE} WHERE party_id = ? AND profile_id = ?",
                            (self.id, self.me)).fetchone()
        if not here and not self.host:
            raise PartyError("Join the listening party first")
        self.steers = self.host or (row[9] == "everyone" and self.me > 0)
        self.status, self.position_at = row[7], float(row[11])
        self.position = P._compute_live_position(row[7], float(row[10]), self.position_at, now)
        self.music = _music(conn, self.id) or {"song_id": None, "adds": "host", "finished": True, "rev": 0, "sound": "all"}
        self.songs = _songs(conn, self.id)
        self.at = next((i for i, s in enumerate(self.songs) if s["id"] == self.music["song_id"]), 0)

    def must_steer(self) -> None:
        if not self.steers:
            raise PartyError("Only the host can control the music here")

    def go(self, index: int, position: float = 0.0) -> None:
        if not 0 <= index < len(self.songs):
            raise PartyError("That's the last song")
        _put_on(self.conn, self.id, self.songs[index], status="playing", position=position, at=self.now, now=self.now)

    def hold(self, *, status: str, position: float, at: float, resume_at: Optional[float] = None) -> None:
        if self.songs:
            _put_on(self.conn, self.id, self.songs[self.at], status=status, position=position, at=at, now=self.now,
                    resume_at=resume_at)

    def changed(self) -> None:
        self.conn.execute(f"UPDATE {MUSIC_TABLE} SET rev = rev + 1 WHERE party_id = ?", (self.id,))
        self.conn.execute(f"UPDATE {P.PARTIES_TABLE} SET updated_at = ? WHERE id = ?", (self.now, self.id))

    def order(self, ids: List[int]) -> None:
        self.conn.executemany(f"UPDATE {SONGS_TABLE} SET place = ? WHERE id = ?",
                              [(n, i) for n, i in enumerate(ids)])

    def done(self) -> Dict[str, Any]:
        self.conn.commit()
        return P._hydrate_party(self.conn, _row(self.conn, self.id), self.me, self.now, include_messages=True)


def _at(body: Dict[str, Any], room: _Room) -> float:
    sent = body.get("position")
    at = room.position if sent is None else max(0.0, P._position(sent))
    length = _seconds(room.songs[room.at]) if room.songs else 0.0
    return min(at, max(0.0, length - 1.0)) if length else at


@rings
def steer(db: Any, party_id: str, profile_id: int, body: Any, *, is_admin: bool = False,
          now: Optional[float] = None) -> Dict[str, Any]:
    """play, resume, pause, seek, next, previous, song (``song_id``), end;
    and the room's settings (``control_mode``, ``adds``, ``sound``, and the
    ``player`` a jukebox plays on)"""
    ensure_schema(db)
    if not isinstance(body, dict):
        raise PartyError("invalid state update")
    t = time.time() if now is None else float(now)
    action = str(body.get("action") or "").strip().lower()
    with db._get_connection() as conn:
        room = _Room(conn, party_id, profile_id, is_admin=is_admin, now=t)
        if action:
            room.must_steer()
        if action in ("play", "resume", "start"):
            if room.music["finished"]:
                room.go(0)
            elif room.status != "playing" or body.get("position") is not None:
                # everyone starts at the same moment, a little from now
                room.hold(status="playing", position=_at(body, room), at=t + START_IN_SEC, resume_at=t + START_IN_SEC)
        elif action == "pause":
            room.hold(status="paused", position=_at(body, room), at=t)
        elif action == "seek":
            if body.get("position") is None:
                raise PartyError("seek requires position")
            room.hold(status=room.status, position=_at(body, room), at=t)
        elif action == "next":
            # two people skipping the same song skip one song
            if body.get("song_id") in (None, room.music["song_id"]):
                room.go(room.at + 1)
        elif action == "previous":
            room.go(room.at if room.position > 3 or room.at == 0 else room.at - 1)
        elif action == "song":
            to = next((i for i, s in enumerate(room.songs) if s["id"] == body.get("song_id")), None)
            if to is None:
                raise PartyError("That song isn't in the queue any more")
            room.go(to)
        elif action == "end":
            if not room.host:
                raise PartyError("Only the host can end the listening party")
            conn.execute(f"UPDATE {P.PARTIES_TABLE} SET status = 'ended', updated_at = ? WHERE id = ?", (t, room.id))
            _say(conn, room.id, profile_id, "Ended the listening party", t)
        elif action:
            raise PartyError("A listening party can't do that")
        if room.host:
            if body.get("control_mode") in P.ALLOWED_CONTROL_MODES:
                conn.execute(f"UPDATE {P.PARTIES_TABLE} SET control_mode = ? WHERE id = ?",
                             (body["control_mode"], room.id))
            if body.get("adds") in ADDS:
                conn.execute(f"UPDATE {MUSIC_TABLE} SET adds = ? WHERE party_id = ?", (body["adds"], room.id))
            if body.get("sound") in SOUND:
                conn.execute(f"UPDATE {MUSIC_TABLE} SET sound = ? WHERE party_id = ?", (body["sound"], room.id))
            # an admin steers other people's rooms too, and never plays them
            if device_key(body.get("player")) and int(_row(conn, room.id)[1]) == room.me:
                conn.execute(f"UPDATE {MUSIC_TABLE} SET player = ? WHERE party_id = ?", (body["player"], room.id))
        return room.done()


# ── the queue ─────────────────────────────────────────────────────────────

@rings
def add(db: Any, party_id: str, profile_id: int, songs: List[Dict[str, Any]], *, where: str = "end",
        is_admin: bool = False, now: Optional[float] = None) -> Dict[str, Any]:
    """songs into the room's queue, or up as suggestions, by what the host
    allows. ``where``: at the "end", "next", or "now" (next, and the first of
    them comes on: for who steers, next for anyone else). the answer's
    ``added`` says which: "queue" or "suggested" """
    ensure_schema(db)
    if not songs:
        raise PartyError("There's nothing here this profile can play")
    t = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        room = _Room(conn, party_id, profile_id, is_admin=is_admin, now=t)
        if not room.steers and room.music["adds"] == "host":
            raise PartyError("Only the host adds songs here")
        if not room.steers and room.music["adds"] == "suggest":
            waiting = [s for s in _songs(conn, room.id, suggested=True) if s["added_by"] == room.me]
            space = MAX_SUGGESTIONS - len(waiting)
            if space <= 0:
                raise PartyError("The host has enough of your suggestions for now")
            top = conn.execute(f"SELECT COALESCE(MAX(place), -1) FROM {SONGS_TABLE} WHERE party_id = ? AND suggested = 1",
                               (room.id,)).fetchone()[0]
            _insert(conn, room.id, songs[:space], by=room.me, place=int(top) + 1, suggested=True)
            _say(conn, room.id, room.me, f"Suggested {_count(len(songs[:space]))}", t)
            room.changed()
            return {**room.done(), "added": "suggested"}
        if room.me < 0:
            ahead = sum(1 for s in room.songs[room.at + 1:] if s["added_by"] == room.me)
            songs, where = songs[:max(0, MAX_GUEST_AHEAD - ahead)], "end"
            if not songs:
                raise PartyError("You have enough songs coming up for now")
        first = _into_queue(room, songs, by=room.me, play_next=where in ("next", "now"))
        if where == "now" and room.steers:
            room.songs = _songs(conn, room.id)
            room.go(next(i for i, s in enumerate(room.songs) if s["id"] == first))
        _say(conn, room.id, room.me, f"Added {_count(len(songs))}", t)
        return {**room.done(), "added": "queue"}


def _in_turn(coming: List[Dict[str, Any]], by: int) -> int:
    """where this person's next song goes among the ones to come: their second
    after everybody's first, and all that was asked for before the rest"""
    asked = [i for i, s in enumerate(coming) if s["asked"]]
    if not asked:
        return 0
    turns: Dict[int, int] = {}
    mine = sum(1 for i in asked if coming[i]["added_by"] == by)
    own = max((i for i in asked if coming[i]["added_by"] == by), default=-1)
    for i in asked:
        who = coming[i]["added_by"]
        if i > own and turns.get(who, 0) > mine:
            return i
        turns[who] = turns.get(who, 0) + 1
    return asked[-1] + 1


def _into_queue(room: _Room, songs: List[Dict[str, Any]], *, by: int, play_next: bool = False) -> int:
    """the first new one's id"""
    have = [s["id"] for s in room.songs]
    songs = songs[:MAX_SONGS - KEEP_PLAYED - 1]
    over = len(have) + len(songs) - MAX_SONGS
    if over > 0:
        # room for more: what played long ago leaves the queue
        gone = have[:min(over, max(0, room.at - KEEP_PLAYED))]
        if len(gone) < over:
            raise PartyError("The queue is full")
        room.conn.executemany(f"DELETE FROM {SONGS_TABLE} WHERE id = ?", [(i,) for i in gone])
        have = have[len(gone):]
        room.songs, room.at = room.songs[len(gone):], room.at - len(gone)
    new = _insert(room.conn, room.id, songs, by=by, place=len(have))
    if room.music["sound"] == "host" and not play_next:
        coming = room.songs[room.at + 1:]
        for i in new:
            coming.insert(_in_turn(coming, int(by)), {"id": i, "added_by": int(by), "asked": 1})
        room.order([*have[:room.at + 1], *(s["id"] for s in coming)])
    else:
        to = room.at + 1 if play_next else len(have)
        room.order([*have[:to], *new, *have[to:]])
    room.changed()
    if room.music["finished"]:
        # the music had run out: on with the first of these
        room.songs = _songs(room.conn, room.id)
        room.go(next(i for i, s in enumerate(room.songs) if s["id"] == new[0]))
    return new[0]


@rings
def change_song(db: Any, party_id: str, profile_id: int, song_id: int, action: str, *,
                before: Optional[int] = None, is_admin: bool = False, now: Optional[float] = None) -> Dict[str, Any]:
    """one song of the room: ``remove`` it, ``move`` it before another
    (or to the end), ``accept`` or ``dismiss`` a suggestion. your own
    song is yours to take back; the rest is for whoever steers"""
    ensure_schema(db)
    t = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        room = _Room(conn, party_id, profile_id, is_admin=is_admin, now=t)
        row = conn.execute(f"SELECT added_by, suggested FROM {SONGS_TABLE} WHERE id = ? AND party_id = ?",
                           (int(song_id), room.id)).fetchone()
        if not row:
            raise PartyError("That song isn't in the queue any more")
        own, waiting = int(row[0]) == room.me, bool(row[1])
        if not (own and action in ("remove", "dismiss")):
            room.must_steer()
        if waiting and action == "accept":
            song = next(s for s in _songs(conn, room.id, suggested=True) if s["id"] == int(song_id))
            conn.execute(f"DELETE FROM {SONGS_TABLE} WHERE id = ?", (int(song_id),))
            _into_queue(room, [song], by=song["added_by"])
        elif waiting and action in ("dismiss", "remove"):
            conn.execute(f"DELETE FROM {SONGS_TABLE} WHERE id = ?", (int(song_id),))
            room.changed()
        elif not waiting and action == "remove":
            if int(song_id) == room.music["song_id"]:
                raise PartyError("That song is on. Skip it instead")
            conn.execute(f"DELETE FROM {SONGS_TABLE} WHERE id = ?", (int(song_id),))
            room.changed()
        elif not waiting and action == "move":
            if int(song_id) == room.music["song_id"]:
                raise PartyError("That song is on")
            ids = [s["id"] for s in room.songs if s["id"] != int(song_id)]
            to = ids.index(before) if before in ids else len(ids)
            ids.insert(max(to, ids.index(room.music["song_id"]) + 1), int(song_id))
            room.order(ids)
            room.changed()
        else:
            raise PartyError("That song can't do that")
        return room.done()


__all__ = ["ADDS", "KIND", "about", "add", "catch_up", "change_song", "device_key", "elsewhere", "ensure_schema", "is_jukebox", "start", "steer"]
