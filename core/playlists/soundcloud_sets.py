"""a soundcloud set, which is what they call a playlist, read without a login.

their own answer names the first few songs and only numbers the rest, so the
rest is asked for fifty at a time: a set of 200 songs is five small requests.
yt-dlp finds the key their web player uses, we already have it for downloads.

a private set opens with its share link, which carries a secret ("/s-..."). it
stays in the link we keep for the next refresh and goes nowhere else.

likes and reposts aren't read: soundcloud only hands those to a browser.
"""

from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional
from urllib.parse import parse_qs, urljoin, urlparse

from core.discovery.isrc_match import clean_isrc

HOSTS = frozenset({"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"})
SHORT_HOST = "on.soundcloud.com"
AT_ONCE = 50
MAX_HOPS = 4

_PART = re.compile(r"[\w\-:.]{1,200}", re.ASCII)
_SECRET = re.compile(r"s-[A-Za-z0-9]{2,60}")

Ask = Callable[[str, Dict[str, Any]], Any]


class SetError(Exception):
    """the set can't be read, in words for the page"""


class SetGone(SetError):
    """soundcloud says there is no such set: deleted or private, it won't say which"""


NOT_A_SET = "That isn't a SoundCloud playlist. Open the playlist there and copy its link."
GONE = "SoundCloud doesn't know that playlist. If it's private, use its share link."


def _split(url: Any):
    text = str(url or "").strip()
    if not text or re.search(r"\s", text):
        return None
    try:
        parts = urlparse(text if "://" in text else f"https://{text}")
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    return (host, parts) if parts.scheme in ("http", "https") else None


def is_short_link(url: Any) -> bool:
    """a link from the app's share button: only opening it tells what it is"""
    found = _split(url)
    return bool(found) and found[0] == SHORT_HOST and len(found[1].path.strip("/")) > 1


def parse_link(url: Any) -> Optional[Dict[str, Optional[str]]]:
    """{user, slug, secret, url} for a set's page, None for anything else"""
    found = _split(url)
    if not found or found[0] not in HOSTS:
        return None
    parts = [p for p in found[1].path.split("/") if p]
    if len(parts) not in (3, 4) or parts[1].lower() != "sets":
        return None
    user, _, slug = parts[:3]
    if not _PART.fullmatch(user) or not _PART.fullmatch(slug):
        return None
    secret = parts[3] if len(parts) == 4 else (parse_qs(found[1].query).get("secret_token") or [None])[0]
    if secret and not _SECRET.fullmatch(secret):
        return None
    page = f"https://soundcloud.com/{user}/sets/{slug}"
    return {"user": user, "slug": slug, "secret": secret, "url": f"{page}/{secret}" if secret else page}


def key_of(link: Dict[str, Optional[str]]) -> str:
    """what a mirror of it is filed under. without the secret: a new share link
    is still the same set"""
    return "set:" + hashlib.sha256(f"{link['user']}/{link['slug']}".lower().encode()).hexdigest()[:20]


def expand(url: str, get: Optional[Callable[..., Any]] = None) -> str:
    """where a short link goes, only ever following soundcloud itself"""
    if get is None:
        import requests
        get = requests.get
    for _ in range(MAX_HOPS):
        if not is_short_link(url):
            break
        answer = get(url, allow_redirects=False, timeout=15)
        url = urljoin(url, str(answer.headers.get("Location") or ""))
    return url


@contextmanager
def _soundcloud() -> Iterator[Ask]:
    """their web player's own questions, asked as nobody: what one profile's
    link opens mustn't depend on whose soundcloud login the server has"""
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, "socket_timeout": 20}) as ydl:
        reader = ydl.get_info_extractor("SoundcloudSet")
        reader.initialize()

        def ask(path: str, query: Dict[str, Any]) -> Any:
            return reader._call_api(reader._API_V2_BASE + path, "set", note=False, query=query,
                                    headers=reader._HEADERS)
        yield ask


def _status(exc: BaseException) -> Optional[int]:
    return getattr(getattr(exc, "cause", None), "status", None)


def read(url: Any, *, ask: Optional[Ask] = None, get: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    """{name, owner, image_url, url, key, tracks} of the set behind ``url``.
    raises SetError when it isn't one or isn't there, and whatever went wrong
    when soundcloud didn't answer: half a set is never handed over as all of it"""
    link = parse_link(expand(str(url or "").strip(), get))
    if link is None:
        raise SetError(NOT_A_SET)
    if ask is None:
        with _soundcloud() as own:
            return _read(link, own)
    return _read(link, ask)


def _read(link: Dict[str, Optional[str]], ask: Ask) -> Dict[str, Any]:
    try:
        found = ask("resolve", {"url": link["url"]})
    except Exception as exc:
        if _status(exc) in (401, 403, 404):
            raise SetGone(GONE) from None
        raise
    if not isinstance(found, dict) or found.get("kind") not in ("playlist", "system-playlist"):
        raise SetError(NOT_A_SET)
    rows = [r for r in found.get("tracks") or [] if isinstance(r, dict) and r.get("id")]
    known = {r["id"]: r for r in rows if r.get("title")}
    rest = [r["id"] for r in rows if r["id"] not in known]
    for at in range(0, len(rest), AT_ONCE):
        query = {"ids": ",".join(str(i) for i in rest[at:at + AT_ONCE])}
        if link["secret"]:
            query.update(playlistId=found.get("id"), playlistSecretToken=link["secret"])
        known.update({r["id"]: r for r in ask("tracks", query) or [] if isinstance(r, dict) and r.get("title")})
    # one that's still only a number was taken down since
    songs = [_song(known[r["id"]], found) for r in rows if r["id"] in known]
    return {"name": str(found.get("title") or "").strip() or "SoundCloud playlist",
            "owner": str((found.get("user") or {}).get("username") or "").strip(),
            "image_url": _picture(found.get("artwork_url")) or next((s["image_url"] for s in songs if s["image_url"]), None),
            "url": link["url"], "key": key_of(link), "tracks": songs}


def _picture(url: Any) -> Optional[str]:
    return str(url).replace("-large.", "-t500x500.") if url else None


def _same(a: str, b: str) -> bool:
    return "".join(a.split()).casefold() == "".join(b.split()).casefold()


def _song(row: Dict[str, Any], found: Dict[str, Any]) -> Dict[str, Any]:
    """one song: who it's by is the label's word when there is one, then the
    "Artist - Title" most uploads are called, then whoever uploaded it"""
    from core.soundcloud_client import SoundcloudClient
    label = row.get("publisher_metadata")
    label = label if isinstance(label, dict) else {}
    title = " ".join(str(row["title"]).split())
    uploader = str((row.get("user") or {}).get("username") or "").strip()
    artist, name = SoundcloudClient._split_artist_from_title(title, uploader)
    by = " ".join(str(label.get("artist") or "").split())
    if by:
        # "Artist - Title" only loses its front when that is the artist
        artist, name = by, (name if _same(artist, by) else title)
    album = str(label.get("album_title") or "").strip() or (str(found.get("title") or "") if found.get("is_album") else "")
    page = str(row.get("permalink_url") or "")
    if page and row.get("secret_token") and "/s-" not in page:
        page = f"{page}/{row['secret_token']}"
    picture = _picture(row.get("artwork_url") or (row.get("user") or {}).get("avatar_url"))
    # a preview of a paid song says 30 s in "duration"
    length = int(row.get("full_duration") or row.get("duration") or 0)
    return {"id": str(row["id"]), "title": name, "artist": artist or "Unknown Artist", "album": album or None,
            "duration_ms": length, "image_url": picture,
            "upload": {"url": page, "uploader": uploader, "title": title, "isrc": clean_isrc(label.get("isrc")) or None,
                       # a preview or a blocked one can't be had from here
                       "whole": row.get("policy") not in ("SNIP", "BLOCK")}}


def songs_for_mirror(found: Dict[str, Any]) -> List[Any]:
    from core.playlists.sources.base import NormalizedTrack
    return [NormalizedTrack(position=at, track_name=s["title"], artist_name=s["artist"], album_name=s["album"],
                            duration_ms=s["duration_ms"], image_url=s["image_url"], source_track_id=s["id"],
                            extra={"upload": s["upload"]})
            for at, s in enumerate(found["tracks"], start=1)]
