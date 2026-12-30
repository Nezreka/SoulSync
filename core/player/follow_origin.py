"""asking another soulsync server about a playlist link of its
(core/player/playlist_follows.py). nothing here knows about follows: a link
goes in, what that server said comes out.

the address is whatever somebody pasted, so:
* only http(s), no name and password in it, redirects are never followed
* it's asked at a public address. a server at home or on a tailnet can be
  followed by an admin, who could point soulsync there anyway. this machine
  itself and the link-local range (cloud metadata) never
* the address is looked at again once connected, before anything is sent: a
  name can answer one way for the check and another for the connection
* an answer is read up to a size and for a time, and nothing in it is trusted
  to be the right shape
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import re
import socket
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote, urlsplit

from utils.logging_config import get_logger

logger = get_logger("player.follow_origin")

UNREACHABLE = "unreachable"     # no answer, or none that makes sense. says nothing about the link
CLAIMED = "claimed"             # another server is the one that may follow it
CLOCK = "clock"                 # our clock and theirs are too far apart to sign anything
GONE = "gone"                   # the link has ended

TIMEOUT = (6, 20)               # connecting, and each wait for more
READ_FOR = 40.0                 # the whole answer has to be in by then
MAX_ANSWER = 16 * 1024 * 1024
MAX_SONGS = 20_000
MAX_TEXT = 500
ID_KEYS = ("spotify_id", "deezer_id", "tidal_id", "qobuz_id", "itunes_id", "musicbrainz_id", "isrc")

_TOKEN = re.compile(r"[A-Za-z0-9_-]{16,128}")
_SONG = re.compile(r"[0-9]{1,18}")
_SOUND = re.compile(r"(audio/[a-z0-9.+-]{1,60}|application/ogg|video/mp4)", re.I)


class NotRead(Exception):
    """the list or the song couldn't be had. ``why``: one of the four above"""

    def __init__(self, why: str, detail: str = ""):
        super().__init__(detail or why)
        self.why = why


# ── the link ─────────────────────────────────────────────────────────────

def parse_link(text: Any) -> Tuple[Optional[str], Optional[str]]:
    """(the server, the token) out of a pasted link. (None, token) for the
    token alone, which says nothing about where to ask"""
    text = str(text or "").strip()
    if _TOKEN.fullmatch(text):
        return None, text
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None, None
    base, found, token = parts.path.rstrip("/").rpartition("/share/")
    if not found or not _TOKEN.fullmatch(token) or not parts.hostname or parts.scheme not in ("http", "https"):
        return None, None
    if parts.username is not None or parts.password is not None or re.search(r"[^A-Za-z0-9._~/-]", base):
        return None, None
    host = parts.hostname
    host = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "") + base.rstrip("/"), token


def link_key(origin: str, token: str) -> str:
    """the same link has the same key for everyone here"""
    return hashlib.sha256(f"{origin}\n{token}".encode("utf-8")).hexdigest()[:32]


# ── where it may be ──────────────────────────────────────────────────────

def _allowed(address: str, home: bool) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False
    return ip.is_global or home


def outside(origin: str) -> bool:
    """could be a server out there: a name, or an address on the internet"""
    host = (urlsplit(origin).hostname or "").lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return "." in host and not host.endswith((".local", ".localhost", ".lan", ".internal", ".home.arpa"))
    return _allowed(host, False)


def _addresses(host: str) -> List[str]:
    try:
        return sorted({str(info[4][0]) for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)})
    except (OSError, UnicodeError):
        return []


def _check(url: str, home: bool) -> None:
    found = _addresses(urlsplit(url).hostname or "")
    if not found or not all(_allowed(a, home) for a in found):
        raise NotRead(UNREACHABLE, "no server at an address that may be asked")


def _checked(pool_class, home: bool):
    """urllib3's connections, looked at once connected and before anything is
    sent. raises NotRead out of the request"""
    class Connection(pool_class.ConnectionCls):
        def _new_conn(self):
            sock = super()._new_conn()
            if not _allowed(str(sock.getpeername()[0]), home):
                sock.close()
                raise NotRead(UNREACHABLE, "that name leads to an address that may not be asked")
            return sock
    return type(pool_class.__name__, (pool_class,), {"ConnectionCls": Connection})


def _session(home: bool):
    """through a proxy it's the proxy that looks the name up and connects, so
    there only the check before it counts"""
    import requests
    from requests.adapters import HTTPAdapter

    class Adapter(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {
                scheme: _checked(pool, home) for scheme, pool in self.poolmanager.pool_classes_by_scheme.items()}

    session = requests.Session()
    session.mount("http://", Adapter())
    session.mount("https://", Adapter())
    return session


def _open(method: str, url: str, *, headers: Optional[Mapping[str, str]] = None, body: Optional[bytes] = None,
          home: bool = False, timeout: Tuple[float, float] = TIMEOUT):
    """the answer, its body not read yet. close it"""
    import requests
    _check(url, home)
    try:
        with _session(home) as session:
            return session.request(method, url, headers={"Accept-Encoding": "identity", **(headers or {})}, data=body,
                                   timeout=timeout, allow_redirects=False, stream=True)
    except requests.RequestException as e:
        raise NotRead(UNREACHABLE, type(e).__name__) from e


def _ask(method: str, url: str, *, headers: Optional[Mapping[str, str]] = None, body: Optional[bytes] = None,
         home: bool = False) -> Tuple[int, Dict[str, Any]]:
    """(status, the json it answered with). an answer that isn't json is no
    answer: a proxy's own 404 page says nothing about the link"""
    import requests
    resp = _open(method, url, headers=headers, body=body, home=home)
    until, raw = time.monotonic() + READ_FOR, bytearray()
    try:
        for chunk in resp.iter_content(64 * 1024):
            raw += chunk
            if len(raw) > MAX_ANSWER or time.monotonic() > until:
                raise NotRead(UNREACHABLE, "its answer is too long")
    except requests.RequestException as e:
        raise NotRead(UNREACHABLE, type(e).__name__) from e
    finally:
        resp.close()
    try:
        said = json.loads(bytes(raw))
    except (ValueError, RecursionError):
        said = None
    if not isinstance(said, dict):
        raise NotRead(UNREACHABLE, f"HTTP {resp.status_code} without an answer")
    return resp.status_code, said


def _refused(status: int, said: Mapping[str, Any]) -> NotRead:
    code = said.get("error")
    return NotRead(code if code in (CLAIMED, CLOCK, GONE) else UNREACHABLE, f"HTTP {status}")


# ── what it says ─────────────────────────────────────────────────────────

def _text(value: Any, most: int = MAX_TEXT) -> str:
    return str(value)[:most].strip() if isinstance(value, (str, int)) else ""


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _song(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not _text(raw.get("title")):
        return None
    ids = raw.get("ids") if isinstance(raw.get("ids"), dict) else {}
    plays = str(raw.get("id") or "")
    return {"title": _text(raw["title"]), "artist": _text(raw.get("artist")), "album": _text(raw.get("album")),
            "duration_ms": int(max(0, min(_number(raw.get("duration_ms")) or 0, 86_400_000))),
            "ids": {k: _text(ids[k], 80) for k in ID_KEYS if _text(ids.get(k), 80)},
            "id": plays if _SONG.fullmatch(plays) else None}


def read_list(origin: str, token: str, *, identity=None, home: bool = False) -> Dict[str, Any]:
    """the playlist as it stands there. ``identity``: signs the ask, for a
    link this server has claimed. raises NotRead"""
    path = f"/api/shared/{token}/tracks"
    status, said = _ask("GET", origin + path, headers=identity.sign_request("GET", path) if identity else None,
                        home=home)
    if status != 200:
        raise _refused(status, said)
    if said.get("mode") not in ("mirror", "stream") or not isinstance(said.get("tracks"), list):
        raise NotRead(UNREACHABLE, "not a playlist")
    songs = [s for s in (_song(t) for t in said["tracks"][:MAX_SONGS]) if s]
    return {"name": _text(said.get("name"), 200) or "Playlist", "mode": said["mode"], "songs": songs,
            "description": _text(said.get("description"), 2000), "source": _text(said.get("source"), 40) or None,
            "server": _text(said.get("server"), 12) or None, "cover": _text(said.get("cover"), 16) or None}


MAX_COVER = 6 * 1024 * 1024


def read_cover(origin: str, token: str, *, home: bool = False) -> Optional[bytes]:
    """the playlist's picture as that server hands it out, None when it has
    none. whoever gets it makes sure it is one. raises NotRead"""
    import requests
    resp = _open("GET", f"{origin}/api/shared/{token}/cover", home=home, timeout=(4, 10))
    until, raw = time.monotonic() + 15, bytearray()
    try:
        if resp.status_code != 200 or not str(resp.headers.get("Content-Type") or "").lower().startswith("image/"):
            return None
        for chunk in resp.iter_content(64 * 1024):
            raw += chunk
            if len(raw) > MAX_COVER or time.monotonic() > until:
                return None
    except requests.RequestException as e:
        raise NotRead(UNREACHABLE, type(e).__name__) from e
    finally:
        resp.close()
    return bytes(raw) or None


MUSIC = ("album", "track", "playlist")
MAX_FILE = 4 * 1024 ** 3


def read_card(origin: str, token: str, *, home: bool = False) -> Dict[str, Any]:
    """what the link is to, without using it up. raises NotRead"""
    status, said = _ask("GET", f"{origin}/api/shared/{token}", home=home)
    if said.get("error") in ("used", "expired"):
        raise NotRead(GONE, f"HTTP {status}")
    if status != 200:
        raise _refused(status, said)
    return {"kind": _text(said.get("kind"), 20), "title": _text(said.get("title"), 200) or "Shared music",
            "subtitle": _text(said.get("subtitle"), 200), "by": _text(said.get("by"), 80),
            "count": int(max(0, min(_number(said.get("count")) or 0, MAX_SONGS))),
            "files": said.get("files") is True and said.get("kind") in MUSIC}


def _file(raw: Any) -> Optional[Dict[str, Any]]:
    """a song's file as it can be asked for: an address of its own server, and
    a size that makes sense"""
    song = _song(raw)
    size, path = _number(raw.get("size")) if song else None, raw.get("url") if song else None
    if not song or not size or not 0 < size <= MAX_FILE or not isinstance(path, str) or len(path) > 1000 \
            or not re.fullmatch(r"/api/shared/get/[A-Za-z0-9._-]+", path):
        return None

    def whole(key: str, most: int) -> Optional[int]:
        n = _number(raw.get(key))
        return int(n) if n is not None and 0 < n <= most else None
    return {"id": song["id"], "title": song["title"], "artist": song["artist"], "album": song["album"],
            "album_artist": _text(raw.get("album_artist")) or song["artist"], "disc": whole("disc", 99) or 1,
            "number": whole("number", 999), "size": int(size), "path": path,
            "ext": "." + _text(raw.get("name")).rpartition(".")[2].lower()[:8]}


def read_files(origin: str, key: str, *, home: bool = False) -> List[Dict[str, Any]]:
    """the files an opened link gives. raises NotRead"""
    status, said = _ask("GET", f"{origin}/api/shared/files", headers={"X-Share-Key": key}, home=home)
    if status != 200:
        raise _refused(status, said)
    songs = said.get("songs")
    return [s for s in (_file(t) for t in (songs if isinstance(songs, list) else [])[:MAX_SONGS]) if s]


def claim(origin: str, token: str, identity, *, home: bool = False) -> None:
    """from now on only this server may follow it. raises NotRead"""
    path = f"/api/shared/{token}/claim"
    body = json.dumps({"public_key": identity.public_key}, separators=(",", ":")).encode("utf-8")
    status, said = _ask("POST", origin + path, body=body, home=home,
                        headers={**identity.sign_request("POST", path, body), "Content-Type": "application/json"})
    if status != 200:
        raise _refused(status, said)


def open_visit(origin: str, token: str, *, home: bool = False) -> Tuple[str, float]:
    """(the key songs are asked for with, when it runs out)"""
    status, said = _ask("POST", f"{origin}/api/shared/{token}/open", home=home)
    if status != 200:
        raise _refused(status, said)
    key, until = _text(said.get("key"), 200), _number(said.get("watch_until"))
    if not key or until is None:
        raise NotRead(UNREACHABLE, "it didn't open")
    return key, until


def _loudness(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or _number(raw.get("reference_lufs")) is None:
        return None
    return {k: _number(raw.get(k)) for k in ("track_gain", "track_peak", "album_gain", "album_peak", "reference_lufs")}


def find_song(origin: str, key: str, song: str, *, home: bool = False) -> Optional[Dict[str, Any]]:
    """{path, mime, duration, loudness}, or None when that song isn't in the
    playlist any more, or the visit is over"""
    status, said = _ask("GET", f"{origin}/api/player/playable/track/{quote(str(song), safe='')}",
                        headers={"X-Share-Key": key}, home=home)
    if status in (403, 404, 410):
        return None
    path = said.get("url")
    # its own address, never one somewhere else
    if status != 200 or not isinstance(path, str) or not path.startswith("/api/") or len(path) > 4000:
        raise NotRead(UNREACHABLE, f"HTTP {status} for a song")
    return {"path": path, "mime": sound_type(said.get("mime")), "loudness": _loudness(said.get("loudness")),
            "duration": _number(said.get("duration"))}


def sound_type(said: Any) -> str:
    """what it says the sound is, as far as it's a sound: it goes out under our
    own address, and a page there would run as ours"""
    kind = str(said or "").split(";", 1)[0].strip()
    return kind.lower() if _SOUND.fullmatch(kind) else "application/octet-stream"


def sound(origin: str, path: str, range_header: Optional[str], *, home: bool = False):
    """the song's own bytes, not read yet"""
    return _open("GET", origin + path, headers={"Range": range_header} if range_header else None, home=home)


__all__ = ["UNREACHABLE", "CLAIMED", "CLOCK", "GONE", "ID_KEYS", "NotRead", "parse_link", "link_key", "read_list",
           "claim", "open_visit", "read_card", "read_files", "MUSIC", "find_song", "sound", "sound_type"]
