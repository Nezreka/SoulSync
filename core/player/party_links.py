"""inviting someone without an account to a listening party, by link.

the host's link is a standing share link (core/player/share_links.py) of a kind
of its own: whoever opens it gives a name and is in the room, in any browser,
hearing what the room hears. it stands as long as the party does. asking for it
again gives the same address, so sending it to one more person doesn't put the
first ones out.

a guest is in the room with a number of their own, far below zero, that is no
profile's anywhere. they never steer and never become the host, whatever the
room's rules, and a room with only guests left is over. they play the songs in
the room's queue as long as they're in it, and may add or suggest songs when
the host lets others do that: then, and only then, they can look for songs in
the host's library. what the host may not play, their guests can't either.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Iterable, List, Mapping, Optional, Tuple

from core.player import share_links as SL

KIND = MODE = "party"
MAX_GUESTS = 20
NAME_LONG = 24
HERE_SEC = 60.0
AWAY_SEC = 90.0                 # a guest who closed the page isn't listed any more after this
SAY_MOST, SAY_IN = 8, 20.0      # chat, per guest
SONGS_FOR = 10.0
_FIRST_GUEST = 1_000_000_000    # still fits the 32 bits an app keeps a profile's number in


def _player_db():
    from database.player_database import get_player_database
    return get_player_database()


# ── who's who ────────────────────────────────────────────────────────────

def guest_id(visit_id: int) -> int:
    return -(_FIRST_GUEST + int(visit_id))


def visit_of(profile_id: Any) -> Optional[int]:
    """the visit a guest came with, None for anyone else"""
    pid = int(profile_id)
    return -pid - _FIRST_GUEST if pid <= -_FIRST_GUEST else None


def clean_name(raw: Any) -> str:
    kept = "".join(c for c in str(raw or "") if c.isprintable())
    return re.sub(r"\s+", " ", kept).strip()[:NAME_LONG].strip() or "Guest"


def with_guests(db, who: Mapping[int, Any], party: Mapping[str, Any]) -> Mapping[int, Any]:
    """``who`` (profiles by number) and the guests in this party. it's said of
    each that they're a guest, so nobody can come in as somebody else"""
    music = party.get("music") or {}
    seen = {m["profile_id"] for m in (*party.get("members", ()), *party.get("messages", ()))}
    seen.update(s["added_by"] for s in (*music.get("songs", ()), *music.get("suggestions", ())))
    if music.get("song"):
        seen.add(music["song"]["added_by"])
    guests = {pid: visit_of(pid) for pid in seen if visit_of(pid) is not None}
    if not guests:
        return who
    with db._get_connection() as conn:
        marks = ",".join("?" * len(guests))
        names = dict(conn.execute(f"SELECT id, name FROM share_link_visits WHERE id IN ({marks})",  # noqa: S608
                                  tuple(guests.values())).fetchall())
    return {**who, **{pid: {"name": f"{names[visit]} (guest)" if names.get(visit) else "Guest",
                            "guest": True, "guest_id": visit} for pid, visit in guests.items()}}


def still_here(party: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """the members, without guests who closed the page: nobody signs off there"""
    now = party["server_now"]
    return [m for m in party["members"]
            if visit_of(m["profile_id"]) is None or m["you"] or now - m["seen_at"] < AWAY_SEC]


# ── the link ─────────────────────────────────────────────────────────────

def party_id(row: Mapping[str, Any]) -> str:
    """a party's id is eight hex digits, a link's is a number"""
    return f"{int(row['ref_id']):08x}"


def _number(party: Any) -> int:
    if not re.fullmatch(r"[0-9a-f]{8}", str(party or "")):
        raise SL.Shut(404, "no_party", "That listening party is over.")
    return int(str(party), 16)


def _token(secret: bytes, link_id: int, ref_id: int, created_at: float) -> str:
    made = hmac.new(secret, f"party-link:{link_id}:{ref_id}:{created_at!r}".encode("ascii"), hashlib.sha256)
    return base64.urlsafe_b64encode(made.digest()[:24]).decode("ascii")


def _going(party: str) -> Optional[Tuple[int, str]]:
    """(the host, the title) of a listening party that's still on"""
    from core.player import listening
    player = _player_db()
    listening.ensure_schema(player)
    with player._get_connection() as conn:
        row = listening._row(conn, party)
    if not row or row[3] != listening.KIND or row[7] == "ended":
        return None
    return int(row[1]), str(row[2] or "Listening party")


def link_for(db, profile_id: int, party: Any) -> Optional[Dict[str, Any]]:
    """the link this person has out for a party, or None"""
    try:
        number = _number(party)
    except SL.Shut:
        return None
    return SL._one(db, "WHERE profile_id = ? AND kind = ? AND ref_id = ? AND ended_at IS NULL ORDER BY id DESC",
                   (int(profile_id), KIND, number))


def create(db, profile_id: int, party: Any, secret: bytes, *,
           now: Optional[float] = None) -> Tuple[Dict[str, Any], str]:
    """(the link, its token), the same one as long as it stands"""
    now = time.time() if now is None else now
    number = _number(party)
    on = _going(str(party))
    if on is None:
        raise SL.Shut(404, "no_party", "That listening party is over.")
    if on[0] != int(profile_id):
        raise SL.Shut(403, "not_host", "Only the host can invite someone by link.")
    old = link_for(db, profile_id, party)
    if old is not None:
        token = _token(secret, old["id"], number, old["created_at"])
        if hmac.compare_digest(SL._hash(token), old["token_hash"]):
            return old, token
        SL.end(db, old["id"], now=now)      # the server's key changed: nobody can be told that address again
    about = {"title": on[1], "subtitle": "Listening party", "overview": "", "art": None, "wide": None, "count": 0}
    with db._get_connection() as conn:
        # its address is made from its number, which it only has once it's in
        link_id = conn.execute(
            "INSERT INTO share_links (token_hash, profile_id, kind, ref_id, season, about_json, created_at, open_by, mode) "
            "VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)",
            (SL._hash(secrets.token_urlsafe(24)), int(profile_id), KIND, number, json.dumps(about), now, now, MODE)).lastrowid
        token = _token(secret, link_id, number, now)
        conn.execute("UPDATE share_links SET token_hash = ? WHERE id = ?", (SL._hash(token), link_id))
        conn.commit()
    return SL.by_id(db, link_id), token


def standing(db, row: Mapping[str, Any]) -> None:
    """raises Shut once the party is over, and the link goes with it"""
    SL._sharer(db, row["profile_id"])
    if _going(party_id(row)) is None:
        SL.end(db, row["id"])
        raise SL.Shut(404, "gone", "This listening party is over.")


def forget_over(db, rows: Iterable[Mapping[str, Any]]) -> bool:
    """links whose party ended without anybody asking for them. true: there were some"""
    over = [r for r in rows if r["kind"] == KIND and r["ended_at"] is None and _going(party_id(r)) is None]
    for row in over:
        SL.end(db, row["id"])
    return bool(over)


# ── the room's songs, for a guest ────────────────────────────────────────

_songs: Dict[int, Tuple[tuple, float, List[Dict[str, Any]]]] = {}
_songs_lock = threading.Lock()


def items(db, row: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """the songs a guest may play: the queue's, as the host may play them"""
    from core.library_scope import library_scope_for_profile
    from core.player import listening
    from core.player.playlists import playable_ids
    perms, _admin = SL._sharer(db, row["profile_id"])
    hide = bool(perms.get("music.hide_explicit"))
    room = party_id(row)
    player = _player_db()
    listening.ensure_schema(player)
    with player._get_connection() as conn:
        party = listening._row(conn, room)
        if not party or party[7] == "ended":
            return []
        stamp = (hide, *(conn.execute(f"SELECT rev FROM {listening.MUSIC_TABLE} WHERE party_id = ?",  # noqa: S608
                                      (room,)).fetchone() or (0,)))
        now = time.monotonic()
        with _songs_lock:
            kept = _songs.get(int(row["id"]))
        if kept and kept[0] == stamp and now - kept[1] < SONGS_FOR:
            return kept[2]
        queue = listening._songs(conn, room)
    with db._get_connection() as conn:
        ok = playable_ids(conn, {s["track_id"] for s in queue},
                          scope=library_scope_for_profile(int(row["profile_id"])), hide_explicit=hide)
    out = [{"type": "track", "id": str(s["track_id"]), "title": s["title"] or "", "subtitle": s["artist"] or None,
            "duration": round(s["duration_ms"] / 1000) if s["duration_ms"] else None,
            "art": ["album", "album", s["album_id"]] if s["album_id"] else None, "wide": None,
            "parentId": str(s["album_id"]) if s["album_id"] else None, "parentTitle": s["album"] or ""}
           for s in queue if s["track_id"] in ok]
    with _songs_lock:
        for ident in [k for k, v in _songs.items() if now - v[1] >= 10 * SONGS_FOR]:
            del _songs[ident]
        _songs[int(row["id"])] = (stamp, now, out)
    return out


def may_look(db, row: Mapping[str, Any]) -> bool:
    """guests may look for songs only where the host lets others add"""
    from core.player import listening
    with _player_db()._get_connection() as conn:
        music = listening._music(conn, party_id(row))
    return bool(music) and music["adds"] != "host"


def album_shows(db, row: Mapping[str, Any], album_id: int) -> bool:
    """the cover of an album a guest could find a song of"""
    from core.library_scope import library_scope_for_profile
    from core.player.playlists import playable_ids
    if not may_look(db, row):
        return False
    perms, _admin = SL._sharer(db, row["profile_id"])
    with db._get_connection() as conn:
        ids = {int(r[0]) for r in conn.execute("SELECT id FROM lib2_tracks WHERE album_id = ? LIMIT 60",
                                               (int(album_id),)).fetchall()}
        return bool(ids and playable_ids(conn, ids, scope=library_scope_for_profile(int(row["profile_id"])),
                                         hide_explicit=bool(perms.get("music.hide_explicit"))))


# ── coming in, and what's said ───────────────────────────────────────────

def guests_here(row: Mapping[str, Any], now: float) -> int:
    from core.player import parties
    player = _player_db()
    parties.ensure_schema(player)
    with player._get_connection() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {parties.MEMBERS_TABLE} WHERE party_id = ? AND profile_id <= ? "  # noqa: S608
                            "AND seen_at > ?", (party_id(row), -_FIRST_GUEST, now - HERE_SEC)).fetchone()[0]


def open_link(g, db, row: Mapping[str, Any], name: Any, *, now: float) -> Tuple[Dict[str, Any], str]:
    """(the link wearing this visit's hours, the visit key): one more in the room"""
    from core.player import parties
    if row["ended_at"] is not None:
        raise SL._gone()
    standing(db, row)
    room, player = party_id(row), _player_db()
    if guests_here(row, now) >= MAX_GUESTS:
        raise SL.Shut(429, "full", "The room is full right now. Try again in a bit.")
    key = secrets.token_urlsafe(32)
    until = now + SL.WATCH_FOR
    with db._get_connection() as conn:
        conn.execute("DELETE FROM share_link_visits WHERE visit_until < ?", (now,))
        visit = conn.execute("INSERT INTO share_link_visits (link_id, visit_hash, created_at, visit_until, name) "
                             "VALUES (?, ?, ?, ?, ?)", (row["id"], SL._hash(key), now, until, clean_name(name))).lastrowid
        conn.execute("UPDATE share_links SET opened_at = COALESCE(opened_at, ?), "
                     "visit_until = MAX(COALESCE(visit_until, 0), ?) WHERE id = ?", (now, until, row["id"]))
        conn.commit()
    parties.join_party(player, room, guest_id(visit), ready=True, now=now)
    opened = {**SL.by_id(db, row["id"]), "opened_at": now, "visit_until": until, "visit_id": visit}
    SL.become(g, db, opened)
    return opened, key


def put_out(db, party: str, visit: int) -> bool:
    """a guest goes, or the host asks them to: they're out of the room and
    their key opens nothing. what they said keeps their name"""
    from core.player import parties
    with db._get_connection() as conn:
        gone = conn.execute("UPDATE share_link_visits SET visit_hash = ? WHERE id = ? AND link_id IN "
                            "(SELECT id FROM share_links WHERE kind = ? AND ref_id = ?)",
                            (SL._hash(secrets.token_urlsafe(32)), int(visit), KIND, _number(party))).rowcount
        conn.commit()
    return bool(gone) and parties.leave_party(_player_db(), party, guest_id(visit))


def everyone_out(row: Mapping[str, Any]) -> None:
    """the link ended, and with it every key it gave out"""
    from core.player import parties
    player = _player_db()
    parties.ensure_schema(player)
    with player._get_connection() as conn:
        conn.execute(f"DELETE FROM {parties.MEMBERS_TABLE} WHERE party_id = ? AND profile_id <= ?",  # noqa: S608
                     (party_id(row), -_FIRST_GUEST))
        conn.commit()


_said: Dict[int, Deque[float]] = {}


def may_say(guest: int, *, now: Optional[float] = None) -> bool:
    now = time.monotonic() if now is None else now
    for other in [k for k, v in _said.items() if v and now - v[-1] > SAY_IN]:
        _said.pop(other, None)
    said = _said.setdefault(int(guest), deque(maxlen=SAY_MOST))
    if len(said) == SAY_MOST and now - said[0] < SAY_IN:
        return False
    said.append(now)
    return True


# ── opt-in rotating 4-digit access PIN (Phase 4.3) ───────────────────────

SSE_HEARTBEAT_SECONDS = 20.0


def ensure_pin_schema(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS party_access_pins (
                party_id TEXT PRIMARY KEY,
                pin_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                rotated_at REAL NOT NULL
            )
            """
        )
        conn.commit()


def _hash_pin(pin: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{pin}".encode("utf-8")).hexdigest()


def rotate_party_pin(db: Any, party: str, *, enabled: bool = True, now: Optional[float] = None) -> Dict[str, Any]:
    """Generate and persist a fresh cryptographic 4-digit PIN for a listening party."""
    ensure_pin_schema(db)
    pid = str(party).strip().lower()
    pin = f"{secrets.randbelow(10000):04d}"
    salt = secrets.token_hex(16)
    ts = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO party_access_pins (party_id, pin_hash, salt, enabled, rotated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(party_id) DO UPDATE SET
                pin_hash = excluded.pin_hash,
                salt = excluded.salt,
                enabled = excluded.enabled,
                rotated_at = excluded.rotated_at
            """,
            (pid, _hash_pin(pin, salt), salt, 1 if enabled else 0, ts),
        )
        conn.commit()
    return {"party_id": pid, "pin": pin, "enabled": bool(enabled), "rotated_at": ts}


def disable_party_pin(db: Any, party: str) -> None:
    ensure_pin_schema(db)
    with db._get_connection() as conn:
        conn.execute("UPDATE party_access_pins SET enabled = 0 WHERE party_id = ?", (str(party).strip().lower(),))
        conn.commit()


def is_pin_required(db: Any, party: str) -> bool:
    ensure_pin_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT enabled FROM party_access_pins WHERE party_id = ?",
            (str(party).strip().lower(),),
        ).fetchone()
    return bool(row and row[0])


def verify_party_pin(db: Any, party: str, candidate_pin: Any) -> bool:
    """Constant-time 4-digit PIN check. Returns True if PIN is disabled or matches."""
    ensure_pin_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT pin_hash, salt, enabled FROM party_access_pins WHERE party_id = ?",
            (str(party).strip().lower(),),
        ).fetchone()
    if not row or not row[2]:
        return True
    pin_str = str(candidate_pin or "").strip()
    if not re.fullmatch(r"\d{4}", pin_str):
        return False
    expected_hash, salt, _ = row
    computed = _hash_pin(pin_str, salt)
    return hmac.compare_digest(expected_hash, computed)


# ── in-process SSE event hub for real-time guest push ────────────────────

class PartyEventHub:
    """Lightweight thread-safe pub/sub hub for Listen Together SSE clients."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: Dict[str, List[Tuple[threading.Event, Deque[Dict[str, Any]]]]] = {}

    def publish(self, party: str, event: str, data: Mapping[str, Any]) -> int:
        pid = str(party).strip().lower()
        msg = {"event": str(event), "data": dict(data), "ts": time.time()}
        with self._lock:
            subs = list(self._subscribers.get(pid, ()))
            for ev, q in subs:
                q.append(msg)
                ev.set()
            return len(subs)

    def subscribe(self, party: str):
        pid = str(party).strip().lower()
        ev = threading.Event()
        q: Deque[Dict[str, Any]] = deque(maxlen=64)
        pair = (ev, q)
        with self._lock:
            self._subscribers.setdefault(pid, []).append(pair)
        return pid, pair

    def unsubscribe(self, pid: str, pair: Any) -> None:
        with self._lock:
            subs = self._subscribers.get(pid)
            if subs and pair in subs:
                subs.remove(pair)
                if not subs:
                    self._subscribers.pop(pid, None)


party_events = PartyEventHub()


__all__ = ["KIND", "MODE", "MAX_GUESTS", "SSE_HEARTBEAT_SECONDS", "guest_id", "visit_of", "clean_name",
           "with_guests", "still_here", "party_id", "guests_here", "link_for", "create", "standing", "forget_over",
           "items", "may_look", "album_shows", "open_link", "put_out", "everyone_out", "may_say",
           "ensure_pin_schema", "rotate_party_pin", "disable_party_pin", "is_pin_required", "verify_party_pin",
           "PartyEventHub", "party_events"]
