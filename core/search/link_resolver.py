"""Unified music link resolver (Wave 3: paste any link, anywhere).

One resolver for Spotify, Apple Music / iTunes, Tidal, Qobuz, Deezer,
YouTube / YouTube Music, SoundCloud, Bandcamp, MusicBrainz, Discogs, and
song.link / album.link / odesli.co.

Handles tracks, albums, artists, and playlists:
1. Parses any supported URL (or ``spotify:`` URI or bare MusicBrainz UUID)
   with strict host/scheme/port/userinfo checks.
2. Resolves metadata from the owning service first, then walks a visible
   multi-catalog fallback chain (e.g. Deezer -> iTunes -> MusicBrainz) when a
   catalog is unconfigured or misses a field, returning ``resolved_via`` and
   ``catalog_chain`` so the caller can show where the match came from.
3. Enriches canonical IDs (ISRC / MBID) where available.
4. Checks the local SoulSync library (``lib2_tracks`` / ``lib2_albums`` /
   ``lib2_artists``) and computes concrete actions: play on the fly, open album,
   add to wishlist, or download now (including album bundles).
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import parse_qs, urljoin, urlparse

logger = logging.getLogger(__name__)

_MBID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_BANDCAMP_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.bandcamp\.com$")

# links that hold no songs of their own, but make a playlist
PLAYLIST_LINKS = {
    "setlistfm": ("a setlist", "A playlist of what they played"),
    "road_trip": ("a drive", "A playlist for this drive"),
}

# Hosts recognized as pasteable music links (even without scheme).
KNOWN_LINK_HOSTS = frozenset({
    "open.spotify.com",
    "play.spotify.com",
    "music.apple.com",
    "itunes.apple.com",
    "tidal.com",
    "listen.tidal.com",
    "qobuz.com",
    "open.qobuz.com",
    "play.qobuz.com",
    "deezer.com",
    "www.deezer.com",
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "soundcloud.com",
    "www.soundcloud.com",
    "m.soundcloud.com",
    "on.soundcloud.com",
    "bandcamp.com",
    "musicbrainz.org",
    "discogs.com",
    "www.discogs.com",
    "song.link",
    "album.link",
    "artist.link",
    "odesli.co",
    "setlist.fm",
    "www.setlist.fm",
    "maps.app.goo.gl",
    "maps.google.com",
})

FALLBACK_CATALOGS = ("deezer", "itunes", "musicbrainz")

_CACHE_TTL_S = 600.0
_CACHE_MAX = 128
_cache_lock = threading.Lock()
_resolve_cache: "OrderedDict[str, tuple[float, Dict[str, Any]]]" = OrderedDict()


@dataclass(frozen=True)
class ParsedLink:
    """Normalized representation of a pasted music link."""

    service: str  # spotify | itunes | tidal | qobuz | deezer | youtube | soundcloud | bandcamp | musicbrainz | discogs | songlink
    kind: Optional[str]  # track | album | artist | playlist | None
    item_id: str
    canonical_url: str


def _clean_url(raw: Any) -> Optional[tuple[str, Any]]:
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s or len(s) > 2048 or any(c.isspace() for c in s):
        return None
    candidate = s if "://" in s else f"https://{s}"
    try:
        parsed = urlparse(candidate)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if port not in (None, 80, 443):
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return None
    return candidate, parsed


def _kind_from_segment(seg: str) -> Optional[str]:
    k = seg.lower()
    if k in ("album", "albums", "release", "release-group", "master"):
        return "album"
    if k in ("track", "tracks", "recording", "song", "songs"):
        return "track"
    if k in ("artist", "artists"):
        return "artist"
    if k in ("playlist", "playlists", "sets"):
        return "playlist"
    return None


def parse_any_music_link(raw: Any) -> Optional[ParsedLink]:
    """Parse any supported music URL, ``spotify:`` URI, or bare MBID UUID.

    Returns None for plain text search queries or unsupported/unsafe URLs.
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > 2048 or any(c.isspace() for c in text):
        return None

    # 1. Spotify URI: spotify:track:<id> / spotify:album:<id> / spotify:playlist:<id> / spotify:artist:<id>
    if text.lower().startswith("spotify:"):
        parts = text.split(":")
        if len(parts) >= 3:
            kind = _kind_from_segment(parts[1])
            ident = parts[-1]
            if kind and _SAFE_ID_RE.match(ident):
                return ParsedLink(
                    service="spotify",
                    kind=kind,
                    item_id=ident,
                    canonical_url=f"https://open.spotify.com/{kind}/{ident}",
                )
        return None

    # 2. Bare MusicBrainz UUID
    if _MBID_RE.match(text):
        ident = text.lower()
        return ParsedLink(
            service="musicbrainz",
            kind=None,
            item_id=ident,
            canonical_url=f"https://musicbrainz.org/release/{ident}",
        )

    # 3. Require either a scheme or a recognized host so plain text never parses as a URL
    lowered = text.lower()
    has_scheme = "://" in text
    if not has_scheme:
        first_host = lowered.split("/", 1)[0].split("?", 1)[0]
        if first_host not in KNOWN_LINK_HOSTS and not _BANDCAMP_HOST_RE.match(first_host):
            return None

    cleaned = _clean_url(text)
    if not cleaned:
        return None
    full_url, parsed = cleaned
    host = (parsed.hostname or "").lower().rstrip(".")
    bare_host = host[4:] if host.startswith("www.") else host
    segs = [seg for seg in (parsed.path or "").split("/") if seg]
    qs = parse_qs(parsed.query or "")

    # 4. song.link / album.link / artist.link / odesli.co
    if bare_host in ("song.link", "album.link", "artist.link", "odesli.co"):
        kind = {"song.link": "track", "album.link": "album", "artist.link": "artist"}.get(bare_host)
        return ParsedLink(
            service="songlink",
            kind=kind,
            item_id="/".join(segs) or bare_host,
            canonical_url=f"https://{bare_host}/{'/'.join(segs)}" if segs else f"https://{bare_host}",
        )

    # 4b. setlist.fm (single show or artist current tour)
    if bare_host == "setlist.fm":
        from core.concerts_client import parse_setlistfm_url
        sl_parsed = parse_setlistfm_url(full_url)
        if sl_parsed:
            ident = sl_parsed.get("setlist_id") or sl_parsed.get("artist_code") or "setlist"
            return ParsedLink(
                service="setlistfm",
                kind="playlist",
                item_id=ident,
                canonical_url=sl_parsed["url"],
            )
        return None

    # 4c. Google Maps directions -> Road Trip playlist
    if bare_host.startswith(("maps.", "google.", "goo.gl")):
        from core.playlists.road_trip import is_directions_link
        if is_directions_link(full_url):
            return ParsedLink(
                service="road_trip",
                kind="playlist",
                item_id=full_url,
                canonical_url=full_url,
            )

    # 5. Spotify
    if bare_host in ("open.spotify.com", "play.spotify.com"):
        for i, seg in enumerate(segs):
            kind = _kind_from_segment(seg)
            if kind and i + 1 < len(segs) and _SAFE_ID_RE.match(segs[i + 1]):
                ident = segs[i + 1]
                return ParsedLink(
                    service="spotify",
                    kind=kind,
                    item_id=ident,
                    canonical_url=f"https://open.spotify.com/{kind}/{ident}",
                )
        return None

    # 6. Apple Music / iTunes
    if bare_host in ("music.apple.com", "itunes.apple.com"):
        track_i = (qs.get("i") or [None])[0]
        if track_i and track_i.isdigit():
            return ParsedLink(
                service="itunes",
                kind="track",
                item_id=track_i,
                canonical_url=f"https://music.apple.com/{'/'.join(segs)}?i={track_i}",
            )
        for i, seg in enumerate(segs):
            kind = _kind_from_segment(seg)
            if kind and i + 1 < len(segs):
                ident = segs[-1]
                if kind == "playlist" and (ident.startswith("pl.") or _SAFE_ID_RE.match(ident)):
                    return ParsedLink(
                        service="itunes",
                        kind="playlist",
                        item_id=ident,
                        canonical_url=f"https://music.apple.com/{'/'.join(segs)}",
                    )
                if _SAFE_ID_RE.match(ident):
                    return ParsedLink(
                        service="itunes",
                        kind=kind,
                        item_id=ident,
                        canonical_url=f"https://music.apple.com/{'/'.join(segs)}",
                    )
        return None

    # 7. Tidal (tidal.com / listen.tidal.com)
    if bare_host in ("tidal.com", "listen.tidal.com"):
        for i, seg in enumerate(segs):
            kind = _kind_from_segment(seg)
            if kind and i + 1 < len(segs) and _SAFE_ID_RE.match(segs[i + 1]):
                ident = segs[i + 1]
                return ParsedLink(
                    service="tidal",
                    kind=kind,
                    item_id=ident,
                    canonical_url=f"https://tidal.com/browse/{kind}/{ident}",
                )
        return None

    # 8. Qobuz (qobuz.com / open.qobuz.com / play.qobuz.com)
    if bare_host in ("qobuz.com", "open.qobuz.com", "play.qobuz.com"):
        for i, seg in enumerate(segs):
            kind = _kind_from_segment(seg)
            if kind and i + 1 < len(segs):
                ident = segs[-1]
                if _SAFE_ID_RE.match(ident):
                    return ParsedLink(
                        service="qobuz",
                        kind=kind,
                        item_id=ident,
                        canonical_url=f"https://open.qobuz.com/{kind}/{ident}",
                    )
        return None

    # 9. Deezer
    if bare_host == "deezer.com":
        for i, seg in enumerate(segs):
            kind = _kind_from_segment(seg)
            if kind and i + 1 < len(segs) and segs[i + 1].isdigit():
                ident = segs[i + 1]
                return ParsedLink(
                    service="deezer",
                    kind=kind,
                    item_id=ident,
                    canonical_url=f"https://www.deezer.com/{kind}/{ident}",
                )
        return None

    # 10. YouTube / YouTube Music
    from core.search.youtube_link import canonical_url as yt_canonical, parse_youtube_url

    yt = parse_youtube_url(text)
    if yt is not None:
        return ParsedLink(
            service="youtube",
            kind="playlist" if yt["kind"] == "playlist" else "track",
            item_id=yt["id"],
            canonical_url=yt_canonical(yt),
        )

    # 11. SoundCloud
    if bare_host in ("soundcloud.com", "m.soundcloud.com", "on.soundcloud.com"):
        if bare_host == "on.soundcloud.com" and segs:
            return ParsedLink(
                service="soundcloud",
                kind="track",
                item_id=segs[0],
                canonical_url=f"https://on.soundcloud.com/{segs[0]}",
            )
        if len(segs) >= 3 and segs[1].lower() == "sets":
            # a private set only opens with the secret its link ends in
            from core.playlists.soundcloud_sets import parse_link as parse_soundcloud_set
            secret = (parse_soundcloud_set(full_url) or {}).get("secret")
            page = f"{segs[0]}/sets/{segs[2]}" + (f"/{secret}" if secret else "")
            return ParsedLink(
                service="soundcloud",
                kind="playlist",
                item_id=page,
                canonical_url=f"https://soundcloud.com/{page}",
            )
        if len(segs) >= 2 and segs[0].lower() not in ("discover", "search", "stream", "you"):
            return ParsedLink(
                service="soundcloud",
                kind="track",
                item_id=f"{segs[0]}/{segs[1]}",
                canonical_url=f"https://soundcloud.com/{segs[0]}/{segs[1]}",
            )
        return None

    # 12. Bandcamp (<artist>.bandcamp.com/track/<slug> or /album/<slug>)
    if _BANDCAMP_HOST_RE.match(host):
        if len(segs) >= 2 and segs[0].lower() in ("track", "album"):
            kind = segs[0].lower()
            return ParsedLink(
                service="bandcamp",
                kind=kind,
                item_id=f"{host}/{kind}/{segs[1]}",
                canonical_url=f"https://{host}/{kind}/{segs[1]}",
            )
        return ParsedLink(
            service="bandcamp",
            kind="artist",
            item_id=host,
            canonical_url=f"https://{host}",
        )

    # 13. MusicBrainz
    if bare_host == "musicbrainz.org":
        for i, seg in enumerate(segs):
            kind = _kind_from_segment(seg)
            if kind and i + 1 < len(segs) and _MBID_RE.match(segs[i + 1]):
                ident = segs[i + 1].lower()
                return ParsedLink(
                    service="musicbrainz",
                    kind=kind,
                    item_id=ident,
                    canonical_url=f"https://musicbrainz.org/{seg.lower()}/{ident}",
                )
        return None

    # 14. Discogs
    if bare_host == "discogs.com":
        for i, seg in enumerate(segs):
            kind = _kind_from_segment(seg)
            if kind and i + 1 < len(segs):
                m = re.match(r"(\d+)", segs[i + 1])
                if m:
                    ident = m.group(1)
                    return ParsedLink(
                        service="discogs",
                        kind=kind,
                        item_id=ident,
                        canonical_url=f"https://www.discogs.com/{seg.lower()}/{ident}",
                    )
        return None

    return None


def is_music_link(raw: Any) -> bool:
    """True when ``raw`` is a supported music service URL, spotify URI, or MBID."""
    return parse_any_music_link(raw) is not None


# ── Safe OpenGraph / Page Metadata Scraper (for unconfigured Tidal/Qobuz) ───

_OG_META_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](og:title|og:description|og:image|music:musician)["\'][^>]+content=["\']([^"\']*)["\']',
    re.IGNORECASE,
)
_OG_META_REV_RE = re.compile(
    r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\'](og:title|og:description|og:image|music:musician)["\']',
    re.IGNORECASE,
)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def extract_page_hint(html_text: str) -> Dict[str, str]:
    """Extract title / artist / image hints from OpenGraph meta tags or ``<title>``."""
    meta: Dict[str, str] = {}
    for m in _OG_META_RE.finditer(html_text or ""):
        meta.setdefault(m.group(1).lower(), html_lib.unescape(m.group(2)).strip())
    for m in _OG_META_REV_RE.finditer(html_text or ""):
        meta.setdefault(m.group(2).lower(), html_lib.unescape(m.group(1)).strip())

    raw_title = meta.get("og:title") or ""
    if not raw_title:
        tm = _TITLE_RE.search(html_text or "")
        if tm:
            raw_title = html_lib.unescape(tm.group(1)).strip()

    # Strip service suffixes like " | TIDAL", " - Qobuz", " on Spotify"
    cleaned = re.sub(
        r"\s*(?:\|\s*(?:TIDAL|Qobuz|Spotify|Apple Music|Deezer|Bandcamp|SoundCloud)|-\s*(?:TIDAL|Qobuz|YouTube|Spotify))\s*$",
        "",
        raw_title,
        flags=re.IGNORECASE,
    ).strip()

    title = cleaned
    artist = ""
    if " - " in cleaned:
        left, right = cleaned.split(" - ", 1)
        # Tidal/Qobuz titles are typically "Artist - Title" or "Title - Artist"
        # Check og:description ("Listen to X by Y on TIDAL") when available.
        artist, title = left.strip(), right.strip()

    desc = meta.get("og:description") or ""
    by_match = re.search(r"(?:Listen to\s+)?(.+?)\s+by\s+([^·|,\n]+)", desc, re.IGNORECASE)
    if by_match:
        cand_title = by_match.group(1).strip().strip('"').strip("'")
        cand_artist = by_match.group(2).strip().strip(".")
        if cand_title and cand_artist:
            title = cand_title
            artist = cand_artist

    return {
        "title": title,
        "artist": artist,
        "image_url": meta.get("og:image") or "",
    }


MAX_HTTP_BODY_BYTES = 2 * 1024 * 1024  # 2 MB cap on fetched HTML/JSON pages
MAX_HTTP_REDIRECTS = 3

# Additional JSON API hosts allowed for public metadata lookups (e.g. Deezer public playlist API).
_ALLOWED_API_HOSTS = frozenset({"api.deezer.com"})


def _is_allowed_fetch_url(url: str) -> bool:
    """True only when ``url`` passes strict scheme/port/userinfo checks AND targets an allowlisted host."""
    cleaned = _clean_url(url)
    if not cleaned:
        return False
    _, parsed = cleaned
    host = (parsed.hostname or "").lower().rstrip(".")
    bare = host[4:] if host.startswith("www.") else host
    return (
        host in KNOWN_LINK_HOSTS
        or bare in KNOWN_LINK_HOSTS
        or host in _ALLOWED_API_HOSTS
        or bool(_BANDCAMP_HOST_RE.match(host))
    )


def _default_http_get(
    url: str,
    timeout: float = 8.0,
    *,
    max_bytes: int = MAX_HTTP_BODY_BYTES,
    max_redirects: int = MAX_HTTP_REDIRECTS,
    session: Any = None,
) -> Optional[str]:
    """Fetch a page/JSON body safely: re-checks the host allowlist on every redirect
    hop (``allow_redirects=False``) and caps streamed body size at ``max_bytes`` (2 MB)."""
    import requests

    getter = session.get if session is not None else requests.get
    cur_url = url
    headers = {"User-Agent": "Mozilla/5.0 (SoulSync)", "Accept": "text/html,application/json"}

    try:
        for _ in range(max_redirects + 1):
            if not _is_allowed_fetch_url(cur_url):
                logger.debug("link_resolver blocked fetch to non-allowlisted url: %s", cur_url)
                return None
            resp = getter(
                cur_url,
                timeout=timeout,
                headers=headers,
                allow_redirects=False,
                stream=True,
            )
            try:
                status = int(getattr(resp, "status_code", 0) or 0)
                if status in (301, 302, 303, 307, 308):
                    loc = (getattr(resp, "headers", None) or {}).get("Location") or (
                        getattr(resp, "headers", None) or {}
                    ).get("location")
                    if not loc:
                        return None
                    cur_url = urljoin(cur_url, str(loc).strip())
                    continue
                if not getattr(resp, "ok", False):
                    return None
                chunks: List[bytes] = []
                total = 0
                for chunk in resp.iter_content(chunk_size=16384):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        logger.debug("link_resolver aborted response > %d bytes for %s", max_bytes, cur_url)
                        return None
                    chunks.append(chunk)
                encoding = getattr(resp, "encoding", None) or "utf-8"
                return b"".join(chunks).decode(encoding, errors="replace")
            finally:
                close_fn = getattr(resp, "close", None)
                if callable(close_fn):
                    close_fn()
    except Exception as exc:  # noqa: BLE001
        logger.debug("link_resolver http_get failed for %s: %s", cur_url, exc)
    return None


# ── Library Ownership Check ─────────────────────────────────────────────────

def _norm_key(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").casefold()).strip()


def _non_ascii_title_row(conn, kind: str, item: Dict[str, Any]):
    """``(id, album_id | primary_artist_id)`` for a non-ASCII title the title
    probe missed. ``_norm_key`` drops every Cyrillic letter and SQLite
    LOWER() does not fold them, so Сибирь never matched. The artist's rows
    are read through the indexed name_key and the title compared with
    casefold."""
    from core.text.normalize import artist_name_key

    title = str(item.get("title") or "").strip()
    key = artist_name_key(str(item.get("artist") or ""))
    if title.isascii() or not key:
        return None
    if kind == "track":
        sql = (
            "SELECT t.id, t.album_id, t.title "
            "FROM lib2_tracks t "
            "JOIN lib2_albums al ON al.id = t.album_id "
            "JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            "WHERE ar.name_key = ?"
        )
    else:
        sql = (
            "SELECT al.id, al.primary_artist_id, al.title "
            "FROM lib2_albums al "
            "JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            "WHERE ar.name_key = ?"
        )
    folded = title.casefold()
    for r in conn.execute(sql, (key,)):
        if str(r[2] or "").casefold() == folded:
            return (r[0], r[1])
    return None


def check_library_ownership(db: Any, item: Dict[str, Any]) -> Dict[str, Any]:
    """Check whether a resolved track, album, or artist already lives in SoulSync's library."""
    empty = {
        "in_library": False,
        "playable": False,
        "track_id": None,
        "album_id": None,
        "artist_id": None,
        "owned_tracks": 0,
        "total_tracks": int(item.get("total_tracks") or 0),
    }
    if db is None:
        return empty

    kind = item.get("kind")
    isrc = (item.get("isrc") or "").strip().upper()
    mbid = (item.get("mbid") or "").strip().lower()
    rg_id = (item.get("release_group_id") or "").strip().lower()
    title_norm = _norm_key(item.get("title"))
    artist_norm = _norm_key(item.get("artist"))

    try:
        with db._get_connection() as conn:
            if kind == "track":
                row = None
                if isrc:
                    row = conn.execute(
                        "SELECT id, album_id FROM lib2_tracks WHERE UPPER(isrc) = ? LIMIT 1",
                        (isrc,),
                    ).fetchone()
                if row is None and mbid:
                    row = conn.execute(
                        "SELECT id, album_id FROM lib2_tracks WHERE LOWER(musicbrainz_id) = ? LIMIT 1",
                        (mbid,),
                    ).fetchone()
                if row is None and title_norm:
                    rows = conn.execute(
                        "SELECT t.id, t.album_id, t.title, ar.name "
                        "FROM lib2_tracks t "
                        "LEFT JOIN lib2_albums al ON al.id = t.album_id "
                        "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                        "WHERE LOWER(t.title) = ? LIMIT 10",
                        (str(item.get("title") or "").casefold(),),
                    ).fetchall()
                    for r in rows:
                        if not artist_norm or _norm_key(r[3]) == artist_norm or artist_norm in _norm_key(r[3]):
                            row = (r[0], r[1])
                            break
                if row is None:
                    row = _non_ascii_title_row(conn, "track", item)
                if row is not None:
                    return {
                        **empty,
                        "in_library": True,
                        "playable": True,
                        "track_id": int(row[0]),
                        "album_id": int(row[1]) if row[1] is not None else None,
                        "owned_tracks": 1,
                        "total_tracks": 1,
                    }
                return empty

            if kind == "album":
                row = None
                if mbid or rg_id:
                    for col, val in (("musicbrainz_id", mbid), ("musicbrainz_release_group_id", rg_id or mbid)):
                        if not val:
                            continue
                        try:
                            row = conn.execute(
                                f"SELECT id, primary_artist_id FROM lib2_albums WHERE LOWER({col}) = ? LIMIT 1",
                                (val,),
                            ).fetchone()
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("album column %s check skipped: %s", col, exc)
                        if row:
                            break
                if row is None and title_norm:
                    rows = conn.execute(
                        "SELECT al.id, al.primary_artist_id, al.title, ar.name "
                        "FROM lib2_albums al "
                        "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                        "WHERE LOWER(al.title) = ? LIMIT 10",
                        (str(item.get("title") or "").casefold(),),
                    ).fetchall()
                    for r in rows:
                        if not artist_norm or _norm_key(r[3]) == artist_norm or artist_norm in _norm_key(r[3]):
                            row = (r[0], r[1])
                            break
                if row is None:
                    row = _non_ascii_title_row(conn, "album", item)
                if row is not None:
                    alb_id = int(row[0])
                    owned = int(
                        conn.execute("SELECT COUNT(*) FROM lib2_tracks WHERE album_id = ?", (alb_id,)).fetchone()[0]
                    )
                    return {
                        **empty,
                        "in_library": owned > 0,
                        "playable": owned > 0,
                        "album_id": alb_id,
                        "artist_id": int(row[1]) if row[1] is not None else None,
                        "owned_tracks": owned,
                        "total_tracks": max(owned, int(item.get("total_tracks") or 0)),
                    }
                return empty

            if kind == "artist":
                # the catalogue's name_key: SQLite LOWER() leaves Земфира as
                # stored, so a pasted "земфира" never matched
                from core.text.normalize import artist_name_key
                key = artist_name_key(str(item.get("title") or ""))
                row = conn.execute(
                    "SELECT id FROM lib2_artists WHERE name_key = ? LIMIT 1",
                    (key,),
                ).fetchone() if key else None
                if row is not None:
                    return {
                        **empty,
                        "in_library": True,
                        "playable": False,
                        "artist_id": int(row[0]),
                    }
    except Exception as exc:  # noqa: BLE001
        logger.debug("check_library_ownership failed: %s", exc)
    return empty


# ── Helpers for Normalizing Raw Client Responses ────────────────────────────

def _join_artists(artists: Any) -> str:
    if isinstance(artists, str):
        return artists.strip() or "Unknown Artist"
    names: List[str] = []
    for a in artists or []:
        if isinstance(a, dict):
            n = a.get("name")
        else:
            n = a
        if n:
            names.append(str(n))
    return ", ".join(names) if names else "Unknown Artist"


def _pick_image(d: Dict[str, Any]) -> str:
    if d.get("image_url"):
        return str(d["image_url"])
    if d.get("cover_url"):
        return str(d["cover_url"])
    if d.get("thumbnail"):
        return str(d["thumbnail"])
    imgs = d.get("images") or []
    if imgs and isinstance(imgs[0], dict) and imgs[0].get("url"):
        return str(imgs[0]["url"])
    alb = d.get("album")
    if isinstance(alb, dict):
        return _pick_image(alb)
    return ""


def _extract_isrc(d: Dict[str, Any]) -> Optional[str]:
    if d.get("isrc"):
        return str(d["isrc"]).strip().upper()
    ext = d.get("external_ids")
    if isinstance(ext, dict) and ext.get("isrc"):
        return str(ext["isrc"]).strip().upper()
    return None


def _extract_mbid(d: Dict[str, Any], source: str) -> Optional[str]:
    for key in ("mbid", "musicbrainz_id", "recording_id", "release_id"):
        val = d.get(key)
        if val and _MBID_RE.match(str(val)):
            return str(val).lower()
    if source == "musicbrainz" and d.get("id") and _MBID_RE.match(str(d["id"])):
        return str(d["id"]).lower()
    return None


def _normalize_entity(
    d: Dict[str, Any],
    *,
    kind: str,
    source: str,
    url: str,
) -> Dict[str, Any]:
    album_obj = d.get("album")
    album_name = album_obj.get("name", "") if isinstance(album_obj, dict) else str(album_obj or "")
    rel_date = d.get("release_date") or (album_obj.get("release_date", "") if isinstance(album_obj, dict) else "")
    tracks_raw = d.get("tracks")
    if isinstance(tracks_raw, dict):
        tracks_raw = tracks_raw.get("items") or []
    norm_tracks: List[Dict[str, Any]] = []
    if isinstance(tracks_raw, list):
        for t in tracks_raw[:200]:
            if not isinstance(t, dict):
                continue
            inner: Dict[str, Any] = t["track"] if isinstance(t.get("track"), dict) else t
            norm_tracks.append({
                "id": str(inner.get("id") or ""),
                "title": str(inner.get("name") or inner.get("title") or ""),
                "artist": _join_artists(inner.get("artists") or inner.get("artist")),
                "album": (
                    inner["album"].get("name", "")
                    if isinstance(inner.get("album"), dict)
                    else str(inner.get("album") or album_name or d.get("name") or "")
                ),
                "duration_ms": int(inner.get("duration_ms") or 0),
                "isrc": _extract_isrc(inner),
                "image_url": _pick_image(inner) or _pick_image(d),
            })

    return {
        "kind": kind,
        "source": source,
        "id": str(d.get("id") or ""),
        "url": url,
        "title": str(d.get("name") or d.get("title") or ""),
        "artist": (
            str(d.get("name") or d.get("title") or "")
            if kind == "artist"
            else _join_artists(d.get("artists") or d.get("artist") or d.get("owner") or d.get("channel"))
        ),
        "album": str(d.get("name") or d.get("title") or "") if kind == "album" else album_name,
        "image_url": _pick_image(d),
        "duration_ms": int(d.get("duration_ms") or 0),
        "release_date": str(rel_date or ""),
        "total_tracks": int(d.get("total_tracks") or len(norm_tracks) or (1 if kind == "track" else 0)),
        "album_type": str(d.get("album_type") or ("album" if kind == "album" else "")),
        "isrc": _extract_isrc(d),
        "mbid": _extract_mbid(d, source),
        "release_group_id": str(d.get("release_group_id") or "") or None,
        "external_urls": dict(d.get("external_urls") or {source: url}),
        "tracks": norm_tracks,
    }


def _fetch_from_catalog_client(client: Any, source: str, kind: str, item_id: str) -> Optional[Dict[str, Any]]:
    if client is None:
        return None
    if kind == "album":
        if source == "deezer" and hasattr(client, "get_album_metadata"):
            return client.get_album_metadata(item_id, include_tracks=True)
        if hasattr(client, "get_album"):
            try:
                return client.get_album(item_id, include_tracks=True)
            except TypeError:
                return client.get_album(item_id)
    elif kind == "track":
        if hasattr(client, "get_track_details"):
            return client.get_track_details(item_id)
        if hasattr(client, "get_track"):
            return client.get_track(item_id)
    elif kind == "artist":
        if source == "deezer" and hasattr(client, "get_artist_info"):
            return client.get_artist_info(item_id)
        if hasattr(client, "get_artist"):
            return client.get_artist(item_id)
    elif kind == "playlist":
        if hasattr(client, "get_playlist_details"):
            return client.get_playlist_details(item_id)
        if hasattr(client, "get_playlist"):
            return client.get_playlist(item_id)
    return None


def _search_fallback_catalog(
    client: Any,
    source: str,
    kind: str,
    title: str,
    artist: str,
    isrc: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Ask a fallback catalog client for the same track or album when the primary missed."""
    if client is None:
        return None
    query = f"{artist} {title}".strip() if artist and artist.lower() != "unknown artist" else title.strip()
    if not query and not isrc:
        return None

    try:
        if kind == "track":
            if isrc and hasattr(client, "search_tracks"):
                hits = client.search_tracks(f"isrc:{isrc}", limit=3) or []
                if hits:
                    h = hits[0]
                    return h if isinstance(h, dict) else h.__dict__
            if hasattr(client, "search_tracks"):
                hits = client.search_tracks(query, limit=5) or []
                if hits:
                    h = hits[0]
                    return h if isinstance(h, dict) else h.__dict__
        elif kind == "album":
            if hasattr(client, "search_albums"):
                hits = client.search_albums(query, limit=5) or []
                if hits:
                    h = hits[0]
                    return h if isinstance(h, dict) else h.__dict__
        elif kind == "artist":
            if hasattr(client, "search_artists"):
                hits = client.search_artists(title or query, limit=3) or []
                if hits:
                    h = hits[0]
                    return h if isinstance(h, dict) else h.__dict__
    except Exception as exc:  # noqa: BLE001
        logger.debug("fallback catalog %s search failed: %s", source, exc)
    return None


def _default_client_resolver(deps: Any) -> Callable[[str], Any]:
    from core.search.orchestrator import resolve_client

    def _get(source: str) -> Any:
        if source in ("spotify", "itunes", "deezer", "musicbrainz", "discogs"):
            return resolve_client(source, deps)[0]
        if deps is not None:
            if source == "tidal":
                return getattr(deps, "tidal_client", None)
            if source == "qobuz":
                return getattr(deps, "qobuz_client", None)
            if source == "soundcloud":
                return getattr(deps, "soundcloud_client", None)
            if source == "youtube":
                return getattr(deps, "youtube_client", None)
            if source == "bandcamp":
                return getattr(deps, "bandcamp_client", None)
        return None

    return _get


def _build_actions(entity: Dict[str, Any], library: Dict[str, Any]) -> Dict[str, Any]:
    kind = entity.get("kind")
    in_lib = bool(library.get("in_library"))
    return {
        "play_now": bool(library.get("playable") and kind in ("track", "album")),
        "open_album": bool(library.get("album_id") is not None),
        "open_artist": bool(library.get("artist_id") is not None),
        "wishlist": bool(kind in ("track", "album") and not in_lib),
        "download_now": bool(kind in ("track", "album") and not in_lib),
        "import_playlist": bool(kind == "playlist"),
    }


def _fetch_deezer_public_playlist(playlist_id: str, http_get: Callable[[str], Optional[str]]) -> Optional[Dict[str, Any]]:
    raw = http_get(f"https://api.deezer.com/playlist/{playlist_id}")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("error"):
        return None
    tracks = []
    for item in ((data.get("tracks") or {}).get("data") or [])[:200]:
        if not isinstance(item, dict):
            continue
        tracks.append({
            "id": str(item.get("id") or ""),
            "name": item.get("title") or "",
            "artists": [{"name": (item.get("artist") or {}).get("name") or ""}],
            "album": {"name": (item.get("album") or {}).get("title") or "", "image_url": (item.get("album") or {}).get("cover_medium") or ""},
            "duration_ms": int(item.get("duration") or 0) * 1000,
            "isrc": item.get("isrc"),
        })
    return {
        "id": str(data.get("id") or playlist_id),
        "name": data.get("title") or "",
        "artists": [{"name": (data.get("creator") or {}).get("name") or "Deezer"}],
        "image_url": data.get("picture_big") or data.get("picture_medium") or "",
        "total_tracks": int(data.get("nb_tracks") or len(tracks)),
        "tracks": tracks,
        "external_urls": {"deezer": f"https://www.deezer.com/playlist/{playlist_id}"},
    }


def _from_its_page(tgt: ParsedLink, http_get: Callable[[str], Optional[str]]) -> Optional[Dict[str, Any]]:
    if tgt.kind != "playlist":
        return None
    try:
        found = _public_playlist(tgt, http_get)
    except Exception as exc:  # noqa: BLE001 - it isn't public, or the site is down
        logger.info("%s: the public page of playlist %s can't be read: %s", tgt.service, tgt.item_id, exc)
        return None
    return _normalize_entity(found, kind="playlist", source=tgt.service, url=tgt.canonical_url) if found else None


def _public_playlist(tgt: ParsedLink, http_get: Callable[[str], Optional[str]]) -> Optional[Dict[str, Any]]:
    """a public playlist without anybody's login, the way "add by link" reads it"""
    if tgt.service == "deezer":
        return _fetch_deezer_public_playlist(tgt.item_id, http_get)
    if tgt.service == "spotify":
        from core.spotify_public_scraper import fetch_spotify_public
        found = fetch_spotify_public("playlist", tgt.item_id)
    elif tgt.service == "itunes":
        from core.playlists.itunes_link import fetch_itunes_link
        found = fetch_itunes_link(tgt.canonical_url, lambda: None)
    else:
        return None
    if not isinstance(found, dict) or found.get("error") or not found.get("tracks"):
        return None
    return {**found, "artists": [{"name": found.get("subtitle") or found.get("owner") or ""}],
            "total_tracks": len(found["tracks"]), "external_urls": {tgt.service: tgt.canonical_url}}


def _soundcloud_set(url: str) -> Dict[str, Any]:
    from core.playlists import soundcloud_sets
    found = soundcloud_sets.read(url)
    return {"id": found["key"], "title": found["name"], "uploader": found["owner"], "thumbnail": found["image_url"],
            "entries": [{"id": s["id"], "title": s["title"], "uploader": s["artist"],
                         "duration": s["duration_ms"] / 1000} for s in found["tracks"]]}


def makes_a_playlist(raw: str, service: str, ident: str, url: str, title: str, said: str) -> Dict[str, Any]:
    """the answer for a link that holds no songs itself"""
    return {"available": True, "query": raw, "input_service": service, "source": service, "resolved_via": service,
            "catalog_chain": [], "kind": "playlist", "id": ident, "url": url, "title": title, "artist": "",
            "tracks": [], "from_link": True, "message": said + "Playlists, then Add by link.",
            "library": {}, "actions": _build_actions({"kind": "playlist"}, {})}


def resolve_music_link(
    raw: str,
    *,
    deps: Any = None,
    db: Any = None,
    client_resolver: Optional[Callable[[str], Any]] = None,
    http_get: Optional[Callable[[str], Optional[str]]] = None,
    odesli_expand: Optional[Callable[[str], List[str]]] = None,
    youtube_resolve: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
    soundcloud_extract: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
    bandcamp_fetch: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
    fallback_catalogs: Sequence[str] = FALLBACK_CATALOGS,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """Resolve any supported music URL to canonical metadata, library status, and actions."""
    cleaned_raw = str(raw or "").strip()
    if not cleaned_raw:
        return {"available": False, "query": "", "error": "Paste a music link to resolve.", "catalog_chain": []}

    parsed = parse_any_music_link(cleaned_raw)
    if parsed is None:
        return {
            "available": False,
            "query": cleaned_raw,
            "error": (
                "That doesn't look like a supported music link. Paste a URL from Spotify, "
                "Apple Music, Tidal, Qobuz, Deezer, YouTube, SoundCloud, Bandcamp, MusicBrainz, "
                "Discogs, or song.link."
            ),
            "catalog_chain": [],
        }

    if parsed.service in PLAYLIST_LINKS:
        # nothing to look up: the player makes a playlist of these itself
        # (core/playlists/from_link), and only when you ask it to
        name, title = PLAYLIST_LINKS[parsed.service]
        return makes_a_playlist(cleaned_raw, parsed.service, parsed.item_id, parsed.canonical_url, title,
                                f"That's a link to {name}. The player makes a playlist of it: ")

    cache_key = f"{parsed.service}:{parsed.kind or '*'}:{parsed.item_id}"
    if use_cache and client_resolver is None and http_get is None:
        now = time.time()
        with _cache_lock:
            cached = _resolve_cache.get(cache_key)
            if cached and now - cached[0] < _CACHE_TTL_S:
                _resolve_cache.move_to_end(cache_key)
                base = dict(cached[1])
                if db is not None:
                    lib = check_library_ownership(db, base)
                    base["library"] = lib
                    base["actions"] = _build_actions(base, lib)
                return base

    get_client = client_resolver or _default_client_resolver(deps)
    fetch_html = http_get or _default_http_get
    chain: List[Dict[str, str]] = []

    # Step 1: Expand song.link / album.link / odesli.co into ordered service targets.
    targets: List[ParsedLink] = []
    if parsed.service == "songlink":
        if odesli_expand is None:
            from core.search.odesli import expand as _odesli_expand

            expanded_urls = _odesli_expand(cleaned_raw)
        else:
            expanded_urls = odesli_expand(cleaned_raw)
        chain.append({"catalog": "songlink", "status": "expanded" if expanded_urls else "miss"})
        for u in expanded_urls:
            sub = parse_any_music_link(u)
            if sub and sub.service != "songlink" and sub not in targets:
                targets.append(sub)
        if not targets:
            return {
                "available": False,
                "query": cleaned_raw,
                "source": "songlink",
                "error": "song.link couldn't expand that share link to a supported music service.",
                "catalog_chain": chain,
            }
    else:
        targets = [parsed]

    resolved: Optional[Dict[str, Any]] = None
    resolved_via = ""
    hint: Dict[str, str] = {}

    # Step 2: Walk primary parsed target(s)
    for tgt in targets:
        if resolved is not None:
            break

        if tgt.service == "bandcamp":
            try:
                if bandcamp_fetch is not None:
                    bc = bandcamp_fetch(tgt.canonical_url)
                else:
                    from core.bandcamp_client import BandcampClient

                    bc = BandcampClient().get_release_metadata(tgt.canonical_url)
            except Exception as exc:  # noqa: BLE001
                logger.debug("bandcamp resolve failed: %s", exc)
                bc = None
            if bc:
                kind = tgt.kind or ("album" if bc.get("tracks") else "track")
                resolved = _normalize_entity(
                    {
                        "id": tgt.canonical_url,
                        "name": bc.get("title") or bc.get("name") or "",
                        "artists": [{"name": bc.get("artist") or "Unknown Artist"}],
                        "image_url": bc.get("image_url") or "",
                        "release_date": bc.get("release_date") or "",
                        "total_tracks": bc.get("total_tracks") or len(bc.get("tracks") or []),
                        "tracks": bc.get("tracks") or [],
                        "external_urls": {"bandcamp": tgt.canonical_url},
                    },
                    kind=kind,
                    source="bandcamp",
                    url=tgt.canonical_url,
                )
                resolved_via = "bandcamp"
                chain.append({"catalog": "bandcamp", "status": "hit"})
                break
            chain.append({"catalog": "bandcamp", "status": "miss"})
            continue

        if tgt.service == "youtube":
            yt_data = None
            try:
                if youtube_resolve is not None:
                    yt_data = youtube_resolve(tgt.canonical_url)
                else:
                    yt_client = get_client("youtube")
                    if yt_client is not None:
                        from core.search.youtube_link import resolve_youtube_link

                        yt_data = resolve_youtube_link(tgt.canonical_url, yt_client)
            except Exception as exc:  # noqa: BLE001
                logger.debug("youtube link resolve failed: %s", exc)
                yt_data = None

            if yt_data:
                kind = "playlist" if yt_data.get("kind") == "playlist" else "track"
                rows = yt_data.get("results") or []
                first = rows[0] if rows else {}
                resolved = _normalize_entity(
                    {
                        "id": yt_data.get("id") or tgt.item_id,
                        "name": yt_data.get("title") or first.get("title") or "",
                        "artists": [{"name": yt_data.get("channel") or first.get("artist") or "YouTube"}],
                        "image_url": yt_data.get("thumbnail") or first.get("thumbnail") or "",
                        "duration_ms": int((first.get("duration") or 0) * 1000) if kind == "track" else 0,
                        "total_tracks": len(rows) or 1,
                        "tracks": [
                            {
                                "id": str(r.get("video_id") or r.get("id") or ""),
                                "name": r.get("video_title") or r.get("title") or "",
                                "artists": [{"name": r.get("channel") or r.get("artist") or ""}],
                                "duration_ms": int((r.get("duration") or 0) * 1000),
                                "image_url": r.get("thumbnail") or "",
                            }
                            for r in rows
                        ]
                        if kind == "playlist"
                        else [],
                        "external_urls": {"youtube": tgt.canonical_url},
                    },
                    kind=kind,
                    source="youtube",
                    url=tgt.canonical_url,
                )
                resolved_via = "youtube"
                chain.append({"catalog": "youtube", "status": "hit"})
                break
            chain.append({"catalog": "youtube", "status": "miss"})
            page_html = fetch_html(tgt.canonical_url)
            if page_html:
                hint = extract_page_hint(page_html)
            continue

        if tgt.service == "soundcloud":
            sc_info = None
            try:
                if soundcloud_extract is not None:
                    sc_info = soundcloud_extract(tgt.canonical_url)
                elif tgt.kind == "playlist":
                    # a song at a time takes minutes for a long one
                    sc_info = _soundcloud_set(tgt.canonical_url)
                else:
                    sc_client = get_client("soundcloud")
                    if sc_client is not None and hasattr(sc_client, "_extract_url_info"):
                        sc_info = sc_client._extract_url_info(tgt.canonical_url)
            except Exception as exc:  # noqa: BLE001
                logger.debug("soundcloud link resolve failed: %s", exc)
                sc_info = None
            if sc_info:
                entries = sc_info.get("entries")
                kind = "playlist" if (tgt.kind == "playlist" or isinstance(entries, list)) else "track"
                resolved = _normalize_entity(
                    {
                        "id": str(sc_info.get("id") or tgt.item_id),
                        "name": sc_info.get("title") or "",
                        "artists": [{"name": sc_info.get("uploader") or sc_info.get("artist") or "SoundCloud"}],
                        "image_url": sc_info.get("thumbnail") or "",
                        "duration_ms": int((sc_info.get("duration") or 0) * 1000),
                        "total_tracks": len(entries) if isinstance(entries, list) else 1,
                        "tracks": [
                            {
                                "id": str(e.get("id") or ""),
                                "name": e.get("title") or "",
                                "artists": [{"name": e.get("uploader") or ""}],
                                "duration_ms": int((e.get("duration") or 0) * 1000),
                            }
                            for e in (entries or [])
                            if isinstance(e, dict)
                        ],
                        "external_urls": {"soundcloud": tgt.canonical_url},
                    },
                    kind=kind,
                    source="soundcloud",
                    url=tgt.canonical_url,
                )
                resolved_via = "soundcloud"
                chain.append({"catalog": "soundcloud", "status": "hit"})
                break
            chain.append({"catalog": "soundcloud", "status": "miss"})
            page_html = fetch_html(tgt.canonical_url)
            if page_html:
                hint = extract_page_hint(page_html)
            continue

        # Standard catalog client path (spotify, itunes, deezer, musicbrainz, discogs, tidal, qobuz)
        client = None
        try:
            client = get_client(tgt.service)
        except Exception as exc:  # noqa: BLE001
            logger.debug("client_resolver(%s) failed: %s", tgt.service, exc)

        # no login for it: a public playlist can be read all the same
        if client is None and (resolved := _from_its_page(tgt, fetch_html)):
            resolved_via = tgt.service
            chain.append({"catalog": tgt.service, "status": "hit"})
            break

        if client is None:
            chain.append({"catalog": tgt.service, "status": "unconfigured"})
            # Try reading OpenGraph hint from canonical page so multi-catalog fallback can match it
            if not hint and tgt.service in ("tidal", "qobuz", "spotify", "itunes", "deezer"):
                page_html = fetch_html(tgt.canonical_url)
                if page_html:
                    hint = extract_page_hint(page_html)
            continue

        kinds = (tgt.kind,) if tgt.kind else ("album", "track", "artist")
        hit_raw = None
        hit_kind = tgt.kind or "track"
        for k in kinds:
            try:
                hit_raw = _fetch_from_catalog_client(client, tgt.service, k, tgt.item_id)
            except Exception as exc:  # noqa: BLE001
                logger.debug("catalog %s %s %s failed: %s", tgt.service, k, tgt.item_id, exc)
                hit_raw = None
            if hit_raw:
                hit_kind = k
                break

        if hit_raw:
            resolved = _normalize_entity(hit_raw, kind=hit_kind, source=tgt.service, url=tgt.canonical_url)
            resolved_via = tgt.service
            chain.append({"catalog": tgt.service, "status": "hit"})
            break

        # a login that can't see it (spotify's own lists, somebody else's)
        if resolved := _from_its_page(tgt, fetch_html):
            resolved_via = tgt.service
            chain.append({"catalog": tgt.service, "status": "hit"})
            break

        chain.append({"catalog": tgt.service, "status": "miss"})
        if not hint and tgt.service in ("tidal", "qobuz", "spotify", "itunes", "deezer"):
            page_html = fetch_html(tgt.canonical_url)
            if page_html:
                hint = extract_page_hint(page_html)

    # Step 3: Multi-catalog fallback when primary catalog failed or lacked canonical ISRC/MBID
    primary_tgt = targets[0]
    fallback_kind = (resolved or {}).get("kind") or primary_tgt.kind or "track"

    if resolved is None and hint.get("title"):
        for cat in fallback_catalogs:
            if cat == primary_tgt.service:
                continue
            fb_client = None
            try:
                fb_client = get_client(cat)
            except Exception as exc:  # noqa: BLE001
                logger.debug("fallback client %s failed: %s", cat, exc)
            if fb_client is None:
                chain.append({"catalog": cat, "status": "unconfigured"})
                continue
            fb_raw = _search_fallback_catalog(
                fb_client,
                cat,
                fallback_kind,
                hint["title"],
                hint.get("artist", ""),
            )
            if fb_raw:
                resolved = _normalize_entity(fb_raw, kind=fallback_kind, source=cat, url=primary_tgt.canonical_url)
                if hint.get("image_url") and not resolved.get("image_url"):
                    resolved["image_url"] = hint["image_url"]
                resolved["external_urls"][primary_tgt.service] = primary_tgt.canonical_url
                resolved_via = cat
                chain.append({"catalog": cat, "status": "fallback_hit"})
                break
            chain.append({"catalog": cat, "status": "miss"})

        # Even if every catalog missed, return the extracted page hint so the user can still act on it
        if resolved is None:
            resolved = {
                "kind": fallback_kind,
                "source": primary_tgt.service,
                "id": primary_tgt.item_id,
                "url": primary_tgt.canonical_url,
                "title": hint["title"],
                "artist": hint.get("artist") or "Unknown Artist",
                "album": hint["title"] if fallback_kind == "album" else "",
                "image_url": hint.get("image_url") or "",
                "duration_ms": 0,
                "release_date": "",
                "total_tracks": 1 if fallback_kind == "track" else 0,
                "album_type": "album" if fallback_kind == "album" else "",
                "isrc": None,
                "mbid": None,
                "release_group_id": None,
                "external_urls": {primary_tgt.service: primary_tgt.canonical_url},
                "tracks": [],
            }
            resolved_via = f"{primary_tgt.service}:page"

    if resolved is None:
        return {
            "available": False,
            "query": cleaned_raw,
            "source": primary_tgt.service,
            "kind": primary_tgt.kind,
            "url": primary_tgt.canonical_url,
            "error": f"Couldn't resolve that {primary_tgt.service} link across any configured catalog.",
            "catalog_chain": chain,
        }

    # Step 4: Cross-catalog enrichment when a hit is missing ISRC/MBID/image (e.g. YouTube/SoundCloud/Bandcamp)
    needs_enrich = (
        resolved["kind"] in ("track", "album")
        and resolved.get("title")
        and (not resolved.get("isrc") or not resolved.get("mbid"))
        and resolved_via in ("youtube", "soundcloud", "bandcamp", "tidal", "qobuz", "itunes")
    )
    if needs_enrich:
        for cat in fallback_catalogs:
            if cat == resolved_via:
                continue
            try:
                fb_client = get_client(cat)
            except Exception as exc:  # noqa: BLE001
                logger.debug("enrichment client %s failed: %s", cat, exc)
                continue
            if fb_client is None:
                continue
            fb_raw = _search_fallback_catalog(
                fb_client,
                cat,
                resolved["kind"],
                resolved["title"],
                resolved.get("artist", ""),
                isrc=resolved.get("isrc"),
            )
            if fb_raw:
                fb_isrc = _extract_isrc(fb_raw)
                fb_mbid = _extract_mbid(fb_raw, cat)
                enriched = False
                if fb_isrc and not resolved.get("isrc"):
                    resolved["isrc"] = fb_isrc
                    enriched = True
                if fb_mbid and not resolved.get("mbid"):
                    resolved["mbid"] = fb_mbid
                    enriched = True
                if not resolved.get("image_url"):
                    img = _pick_image(fb_raw)
                    if img:
                        resolved["image_url"] = img
                        enriched = True
                if enriched:
                    chain.append({"catalog": cat, "status": "enriched"})
                    break

    library = check_library_ownership(db, resolved)
    actions = _build_actions(resolved, library)

    result = {
        "available": True,
        "query": cleaned_raw,
        "input_service": parsed.service,
        "resolved_via": resolved_via or resolved["source"],
        "catalog_chain": chain,
        **resolved,
        "library": library,
        "actions": actions,
    }
    if parsed.service == "soundcloud" and resolved["kind"] == "playlist":
        result["from_link"] = True      # the player can make it one of your playlists

    if use_cache and client_resolver is None and http_get is None:
        with _cache_lock:
            _resolve_cache[cache_key] = (time.time(), dict(result))
            _resolve_cache.move_to_end(cache_key)
            while len(_resolve_cache) > _CACHE_MAX:
                _resolve_cache.popitem(last=False)

    return result


def reset_cache_for_tests() -> None:
    with _cache_lock:
        _resolve_cache.clear()


__all__ = [
    "KNOWN_LINK_HOSTS",
    "FALLBACK_CATALOGS",
    "ParsedLink",
    "parse_any_music_link",
    "is_music_link",
    "extract_page_hint",
    "check_library_ownership",
    "resolve_music_link",
    "reset_cache_for_tests",
]
