"""following another server's playlist link (core/player/share_links.py).

a follow is this server keeping up with a playlist that lives on someone
else's: paste their link, and it lands under the playlists page's Shared
tab for as long as the link stands.

two kinds, after the link's own two kinds:

* a *mirror* follow is built here as an ordinary mirrored playlist (the
  same machinery every source's mirror uses, under the source ``shared``)
  and kept in step with the origin's list. the songs are ours to play
  from our own library, matched the way any mirror's are.
* a *stream* follow keeps nothing: its list is read off the origin each
  time it's looked at, and a song plays from the origin, through a visit
  opened there for the asking, only while it's playing.

the link's token is a password for the origin's door, so it's kept sealed
(config_manager's encryption, the way friend-link secrets are) and never
sent anywhere but the origin it came from. a follow may hold the origin
link's claim: then every ask is signed with this server's connect
identity, and the origin answers nobody else's asks for the list.

a link that answers a plain no (404) is over: the follow is removed. for
a mirror follow the playlist and anything downloaded for it stay — only
the keeping-up stops. a server that merely can't be reached (a timeout,
a 5xx, no answer at all) proves nothing: the follow is marked
unreachable and asked again later, never removed on a bad day. and for
a claimed follow even the plain no is doubted before it's believed:
the origin refuses a signed ask for reasons that aren't an ending (a
clock too far from its own makes every signature stale), so the no is
confirmed at the link's browser door — which no claim ever closes —
and only a no there ends the follow.

a pasted link is a stranger's say-so about where this server should
reach out to, so the reaching is fenced: an origin is only ever asked at
a public address (never a loopback, a lan address, a link-local one —
the metadata service lives there — or anything else that isn't the
open internet), a name that answers with even one private address is
refused whole, nothing is asked with a name and password in it,
redirects are never followed, and a song is only ever relayed from the
follow's own origin. a public server on any port, over http or https,
is fine: the fence is about the address, not the shape of it.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.playlist_follows")

SOURCE = "shared"               # the mirrored playlists a follow makes wear this source
TIMEOUT = 15.0                  # an origin gets this long to answer an ask
_ID_KEYS = ("spotify_id", "deezer_id", "tidal_id", "qobuz_id", "itunes_id", "musicbrainz_id", "isrc")


class Unreachable(Exception):
    """the origin couldn't be asked: nothing about the link follows from it"""


class FollowError(Exception):
    """words a person can be told, and the status to tell them with"""

    def __init__(self, status: int, words: str):
        super().__init__(words)
        self.status, self.words = status, words


# ── the follows ──────────────────────────────────────────────────────────

def ensure_tables(cursor) -> None:
    cursor.execute("CREATE TABLE IF NOT EXISTS playlist_follows ("
                   "id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER NOT NULL, "
                   "origin TEXT NOT NULL, token_sealed TEXT NOT NULL, mode TEXT NOT NULL, "
                   "name TEXT NOT NULL DEFAULT '', source TEXT, origin_fingerprint TEXT, "
                   "claimed INTEGER NOT NULL DEFAULT 0, playlist_id INTEGER, follow_key TEXT NOT NULL, "
                   "state TEXT NOT NULL DEFAULT 'ok', track_count INTEGER NOT NULL DEFAULT 0, "
                   "last_synced_at REAL, created_at REAL NOT NULL)")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_playlist_follows_key "
                   "ON playlist_follows (profile_id, follow_key)")


_COLUMNS = ("id", "profile_id", "origin", "token_sealed", "mode", "name", "source", "origin_fingerprint",
            "claimed", "playlist_id", "follow_key", "state", "track_count", "last_synced_at", "created_at")
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM playlist_follows"  # noqa: S608 - literals


def _rows(db, tail: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        return [dict(zip(_COLUMNS, tuple(r), strict=True)) for r in conn.execute(f"{_SELECT} {tail}", args).fetchall()]


def _one(db, tail: str, args: tuple) -> Optional[Dict[str, Any]]:
    rows = _rows(db, tail, args)
    return rows[0] if rows else None


def get(db, follow_id: Any, profile_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    if profile_id is None:
        return _one(db, "WHERE id = ?", (int(follow_id),))
    return _one(db, "WHERE id = ? AND profile_id = ?", (int(follow_id), int(profile_id)))


def for_profile(db, profile_id: int) -> List[Dict[str, Any]]:
    return _rows(db, "WHERE profile_id = ? ORDER BY id", (int(profile_id),))


def by_key(db, profile_id: int, follow_key: str) -> Optional[Dict[str, Any]]:
    return _one(db, "WHERE profile_id = ? AND follow_key = ?", (int(profile_id), follow_key))


def add(db, profile_id: int, *, origin: str, token: str, mode: str, name: str, source: Optional[str],
        origin_fingerprint: Optional[str], claimed: bool, playlist_id: Optional[int], follow_key: str,
        track_count: int, now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    with db._get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO playlist_follows (profile_id, origin, token_sealed, mode, name, source, "
            "origin_fingerprint, claimed, playlist_id, follow_key, state, track_count, last_synced_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?, ?)",
            (int(profile_id), origin, _seal(token), mode, name, source, origin_fingerprint,
             1 if claimed else 0, playlist_id, follow_key, int(track_count), now, now))
        conn.commit()
        follow_id = cur.lastrowid
    return get(db, follow_id)


_EDITABLE = ("name", "source", "origin_fingerprint", "claimed", "playlist_id", "state", "track_count",
             "last_synced_at")


def update(db, follow_id: int, **fields: Any) -> None:
    fields = {k: v for k, v in fields.items() if k in _EDITABLE}
    if not fields:
        return
    if "claimed" in fields:
        fields["claimed"] = 1 if fields["claimed"] else 0
    sets = ", ".join(f"{k} = ?" for k in fields)
    with db._get_connection() as conn:
        conn.execute(f"UPDATE playlist_follows SET {sets} WHERE id = ?", (*fields.values(), int(follow_id)))
        conn.commit()


def remove(db, follow_id: int) -> bool:
    """the follow goes; a mirror follow's playlist and its downloads stay,
    as an ordinary playlist of the follower's from here on"""
    drop_visit(follow_id)
    with db._get_connection() as conn:
        done = conn.execute("DELETE FROM playlist_follows WHERE id = ?", (int(follow_id),)).rowcount
        conn.commit()
    return bool(done)


# ── the token, sealed ────────────────────────────────────────────────────

def _config():
    from core.settings import config_manager
    return config_manager


def _seal(token: str) -> str:
    sealed = _config()._encrypt_value(token)
    if not sealed or not str(sealed).startswith("gAAAAA"):
        raise RuntimeError("a followed link's token could not be sealed")
    return str(sealed)


def token_of(row: Mapping[str, Any]) -> Optional[str]:
    """the link's token in the clear, None when it can't be read (a
    database restored without its key file)"""
    raw = row.get("token_sealed")
    if not raw:
        return None
    value = _config()._decrypt_value(raw)
    return value if isinstance(value, str) and value and value != raw else None


# ── where an origin may be ───────────────────────────────────────────────

def _addresses(host: str) -> List[str]:
    """the addresses a host names, as text: its own, when it's already an
    address; the resolver's answer otherwise. an unanswerable name gives
    none. kept separate so tests can say what a name answers with"""
    import ipaddress
    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        pass
    import socket
    try:
        found = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return []
    return sorted({str(info[4][0]) for info in found})


def _public_host(host: str) -> bool:
    """every address the host names is a public one. a name that answers
    with even one private address is refused whole: it could be answered
    either way, and the private way is the dangerous one"""
    import ipaddress
    addresses = _addresses(host)
    if not addresses:
        return False
    for text in addresses:
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            return False
        if (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
            return False
    return True


def _askable_origin(origin: str) -> bool:
    """what can be settled about an origin without asking the resolver:
    it has a host, it carries no name and password, and when the host is
    an address in itself that address is a public one. a name passes
    here — its addresses are checked when it's asked (``_guard``), so a
    name that answers privately is still never reached"""
    import ipaddress
    from urllib.parse import urlsplit
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    if parts.username or parts.password:
        return False
    try:
        ip = ipaddress.ip_address(parts.hostname)
    except ValueError:
        return True
    return _public_host(str(ip))


def _guard(url: str) -> None:
    """raise Unreachable unless this url may be asked: a plain http(s)
    address, no name and password in it, and a host that names only
    public addresses. every ask the follower makes goes through here
    first, so no path reaches a private address by any door"""
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Unreachable("a link with no server to ask")
    if parts.username or parts.password:
        raise Unreachable("a link that carries a name and password")
    if not _public_host(parts.hostname):
        raise Unreachable("a server at an address that isn't public")


def _same_origin(origin: str, url: str) -> bool:
    """the url is the origin's own: same scheme, same host, same port"""
    from urllib.parse import urlsplit

    def where(text: str):
        parts = urlsplit(text)
        try:
            port = parts.port
        except ValueError:
            return None
        if port is None:
            port = 443 if parts.scheme == "https" else 80
        return parts.scheme, (parts.hostname or "").lower(), port

    return where(origin) is not None and where(origin) == where(url)


# ── reading a pasted link ────────────────────────────────────────────────

def follow_key(origin: str, token: str) -> str:
    """one follow of one link: the same key names its mirror everywhere"""
    return hashlib.sha256(f"{origin}\n{token}".encode("utf-8")).hexdigest()[:32]


def parse_link(text: Any) -> Tuple[Optional[str], Optional[str]]:
    """(origin, token) out of a pasted share link. a bare token parses too
    — with no origin: it names a link but no server to ask for it"""
    text = str(text or "").strip()
    if not text or any(c.isspace() for c in text):
        return None, None
    if "/share/" in text:
        origin, _, token = text.rpartition("/share/")
        token = token.strip("/").split("?")[0].split("#")[0]
        origin = origin.rstrip("/")
        if not token:
            return None, None
        if "://" not in origin:
            origin = "https://" + origin
        if not origin.startswith(("http://", "https://")):
            return None, None
        if not _askable_origin(origin):
            return None, None
        return origin, token
    if "/" not in text and len(text) >= 16:
        return None, text
    return None, None


# ── asking the origin ────────────────────────────────────────────────────

def _request(method: str, url: str, *, headers: Optional[Dict[str, str]] = None,
             body: Optional[bytes] = None, timeout: float = TIMEOUT) -> Tuple[int, Optional[Dict[str, Any]]]:
    """(status, the answer as json) from one ask. raises Unreachable when
    the origin couldn't be asked at all — and when the ask itself isn't
    one this server may make (``_guard``), or the answer is a redirect:
    an origin's doors answer for themselves, never by sending the ask
    somewhere else, so a redirect is treated as no answer"""
    import requests
    _guard(url)
    try:
        resp = requests.request(method, url, headers=headers or {}, data=body, timeout=timeout,
                                allow_redirects=False)
    except requests.RequestException as exc:
        raise Unreachable(type(exc).__name__) from exc
    if 300 <= resp.status_code < 400:
        raise Unreachable(f"the origin answered with a redirect ({resp.status_code})")
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    return resp.status_code, payload if isinstance(payload, dict) else None


def _tracks_path(token: str) -> str:
    return f"/api/shared/{token}/tracks"


def fetch_tracks(origin: str, token: str, identity=None) -> Tuple[int, Optional[Dict[str, Any]]]:
    """the origin's list for a link, signed when an identity is given.
    a 404 here is the origin's plain no: ended, gone, or claimed by
    another server — it never says which"""
    path = _tracks_path(token)
    headers = identity.sign_request("GET", path) if identity is not None else {}
    return _request("GET", origin + path, headers=headers)


def claim_at_origin(origin: str, token: str, identity) -> Tuple[int, Optional[Dict[str, Any]]]:
    """ask to hold the link's claim: the ask carries this server's public
    key and is signed with it, the way the connect service's asks are"""
    path = f"/api/shared/{token}/claim"
    body = json.dumps({"public_key": identity.public_key}, separators=(",", ":")).encode("utf-8")
    headers = {**identity.sign_request("POST", path, body), "Content-Type": "application/json"}
    return _request("POST", origin + path, headers=headers, body=body)


def link_alive(origin: str, token: str) -> Optional[bool]:
    """whether the link still stands, asked at its browser door — the
    look a person's browser makes: True when it answers, False when it
    answers the plain no, None when it couldn't be asked (or answered
    like a server having a bad day). a claim never closes that door,
    so it can tell a link that ended from a machine-door no that was
    about the ask, not the link — a signature the origin's clock calls
    stale, a claim that has moved on"""
    try:
        status, _payload = _request("GET", f"{origin}/api/shared/{token}")
    except Unreachable:
        return None
    if status == 200:
        return True
    if status == 404:
        return False
    return None


# ── keeping a mirror in step ─────────────────────────────────────────────

def mirror_tracks(meta: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """the origin's list in the mirror's shape: each song under the id its
    own source knows it by where it has one, and carrying every id it
    arrived with, so matching here works the way any mirror's does"""
    source = meta.get("source")
    out: List[Dict[str, Any]] = []
    for t in meta.get("tracks") or []:
        ids = t.get("ids") if isinstance(t.get("ids"), dict) else {}
        native = str(ids.get(source) or "") if source else ""
        if not native:
            native = next((str(ids[k]) for k in _ID_KEYS if ids.get(k)), "")
        out.append({"track_name": t.get("title") or "", "artist_name": t.get("artist") or "",
                    "album_name": t.get("album") or "", "duration_ms": int(t.get("duration_ms") or 0),
                    "source_track_id": native,
                    "extra_data": json.dumps(ids) if ids else None})
    return out


def sync(db, follow: Mapping[str, Any], identity=None) -> Tuple[str, Optional[Dict[str, Any]]]:
    """ask the origin how the playlist stands, and settle the follow with
    the answer: ("synced", the list) / ("gone", None) when the origin's
    answer is a plain no / ("unreachable", None) when it couldn't be
    asked, or answered like a server having a bad day. a mirror follow is
    rebuilt from the list; a stream follow only notes it"""
    token = token_of(follow)
    if token is None or (follow["claimed"] and identity is None):
        return "unreachable", None
    try:
        status, meta = fetch_tracks(str(follow["origin"]), token, identity if follow["claimed"] else None)
    except Unreachable:
        update(db, follow["id"], state="unreachable")
        return "unreachable", None
    if status == 404:
        if follow["claimed"] and link_alive(str(follow["origin"]), token) is not False:
            # the machine door's no, but the link still stands at its
            # browser door: the ask was refused, not the link ended —
            # this server's clock too far from the origin's makes every
            # signature stale, and a claim can move on the same way. a
            # bad day, not a death: only the browser door's own no,
            # which no claim can fake, settles an ending
            update(db, follow["id"], state="unreachable")
            return "unreachable", None
        return "gone", None
    if status != 200 or meta is None:
        update(db, follow["id"], state="unreachable")
        return "unreachable", None
    drop_visit(int(follow["id"]))     # the list was just read fresh; no older visit may speak for it
    fields: Dict[str, Any] = {"name": meta.get("name") or follow["name"], "source": meta.get("source"),
                              "track_count": int(meta.get("count") or 0), "state": "ok",
                              "last_synced_at": time.time()}
    if follow["mode"] == "mirror":
        try:
            fields["playlist_id"] = db.mirror_playlist(
                SOURCE, str(follow["follow_key"]), str(meta.get("name") or follow["name"]),
                mirror_tracks(meta), profile_id=int(follow["profile_id"]),
                description=meta.get("description") or None)
        except ValueError:
            # the mirror machinery refuses a list with nothing nameable in
            # it: keep the playlist as it stands rather than lose the follow
            logger.warning("follow %s: the origin's list couldn't be mirrored", follow["id"])
    update(db, follow["id"], **fields)
    return "synced", meta


# ── playing a stream follow from the origin ──────────────────────────────

_visits: Dict[int, Tuple[str, float, List[Dict[str, Any]]]] = {}
_visits_lock = threading.Lock()


def drop_visit(follow_id: int) -> None:
    """forget a follow's standing visit at the origin. a visit settles
    its songs when it opens, and it can stand for a day — so a position
    pressed after the playlist has changed would name a song from the
    old list while the tab shows the new one. whenever the list is read
    fresh (a sync, the tab's own look) the standing visit goes, and the
    next play opens a visit over the list as it stands then"""
    with _visits_lock:
        _visits.pop(int(follow_id), None)


def _open_visit(origin: str, token: str) -> Tuple[str, List[Dict[str, Any]], float]:
    """(visit key, the visit's songs, when the visit ends): a stream link
    opens every time it's asked, each opening a visit of its own"""
    status, payload = _request("POST", f"{origin}/api/shared/{token}/open")
    if status == 404:
        raise FollowError(404, "That link doesn't work any more.")
    if status != 200 or not payload or not payload.get("key"):
        raise Unreachable(f"open answered {status}")
    return str(payload["key"]), list(payload.get("items") or []), float(payload.get("watch_until") or 0)


def stream_address(db, follow: Mapping[str, Any], position: int, *, retried: bool = False) -> Tuple[str, str]:
    """(the origin, a signed address for the song at ``position``): opened
    fresh at the origin when there's no visit standing, or the standing
    one has run out. the address is the origin's own, good for the visit
    it was minted under"""
    token = token_of(follow)
    if token is None:
        raise FollowError(502, "This follow's link can't be read any more.")
    origin = str(follow["origin"])
    with _visits_lock:
        kept = _visits.get(int(follow["id"]))
    if kept is None or time.time() > kept[1] - 60:
        key, items, until = _open_visit(origin, token)
        with _visits_lock:
            _visits[int(follow["id"])] = (key, until, items)
        kept = (key, until, items)
    key, _until, items = kept
    if position < 0 or position >= len(items):
        raise FollowError(404, "That song isn't in the playlist any more.")
    item = items[position]
    status, payload = _request("GET", f"{origin}/api/player/playable/track/{item['id']}",
                               headers={"X-Share-Key": key})
    if status in (404, 410) and not retried:
        # the visit fell between opening and asking: open a fresh one, once
        drop_visit(int(follow["id"]))
        return stream_address(db, follow, position, retried=True)
    if status != 200 or not payload or not payload.get("url"):
        raise Unreachable(f"playable answered {status}")
    return origin, str(payload["url"])


def relay(origin: str, address: str, range_header: Optional[str]):
    """the song itself, asked of the origin and handed on as it comes:
    (the response, to close when done). nothing of it is kept here. the
    address is the origin's word for where its song lives, and it is
    only believed as far as the origin itself: an address naming any
    other server is refused, and the ask is fenced like every other"""
    import requests
    if address.startswith(("http://", "https://")) and not _same_origin(origin, address):
        raise Unreachable("the song's address is not the origin's own")
    url = address if address.startswith(("http://", "https://")) else origin + address
    _guard(url)
    headers = {"Range": range_header} if range_header else {}
    try:
        resp = requests.get(url, headers=headers, stream=True, timeout=TIMEOUT, allow_redirects=False)
    except requests.RequestException as exc:
        raise Unreachable(type(exc).__name__) from exc
    if 300 <= resp.status_code < 400:
        resp.close()
        raise Unreachable(f"the origin answered with a redirect ({resp.status_code})")
    return resp


__all__ = ["SOURCE", "TIMEOUT", "Unreachable", "FollowError", "ensure_tables", "get", "for_profile", "by_key",
           "add", "update", "remove", "token_of", "follow_key", "parse_link", "fetch_tracks", "claim_at_origin",
           "link_alive", "mirror_tracks", "sync", "drop_visit", "stream_address", "relay"]
