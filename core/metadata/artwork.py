"""Album artwork helpers for metadata enrichment."""

from __future__ import annotations

import errno
import os
import re
import threading
import time
import urllib.request
from collections import OrderedDict
from ipaddress import ip_address
from urllib.parse import parse_qs, quote, urlparse

from core.imports.context import get_import_context_album, get_import_context_artist
from core.metadata.common import (
    get_config_manager,
    get_image_dimensions,
    get_mutagen_symbols,
)
from utils.http_identity import APP_USER_AGENT
from utils.logging_config import get_logger as _create_logger

# image hosts refuse the bare library client name (#2079)
_IMAGE_FETCH_HEADERS = {"Accept": "image/*", "User-Agent": APP_USER_AGENT}

__all__ = [
    "embed_album_art_metadata",
    "download_cover_art",
    "is_internal_image_host",
    "is_image_proxy_url",
    "is_placeholder_image_url",
    "is_soulsync_image_url",
    "normalize_image_url",
    "usable_remote_image_url",
]


logger = _create_logger("metadata.artwork")

# A FLAC METADATA_BLOCK header carries its length in 24 bits, so no single block
# can exceed 2**24 - 1 bytes. The picture block also holds the mime string, a
# description and five 32-bit fields, so leave a little room rather than sitting
# exactly on the ceiling.
FLAC_MAX_PICTURE_BYTES = (1 << 24) - 1 - 4096


def _shrink_for_flac(image_data: bytes, mime_type: str):
    """Re-encode cover art down to something a FLAC picture block can hold.

    Returns JPEG bytes, or None when Pillow is unavailable or the image cannot
    be read. None means "write the tags without art", which is strictly better
    than the whole save failing.

    Quality first, then dimensions: a 4000px cover re-encoded at quality 85 is
    usually well under the limit already, and halving the pixels is a bigger
    loss than dropping a little JPEG quality.
    """
    try:
        import io as _io

        from PIL import Image
    except Exception:  # noqa: BLE001 - Pillow missing is not an error here
        return None
    try:
        with Image.open(_io.BytesIO(image_data)) as img:
            img = img.convert("RGB")
            for quality in (85, 70, 55):
                buf = _io.BytesIO()
                img.save(buf, format="JPEG", quality=quality, optimize=True)
                if buf.tell() <= FLAC_MAX_PICTURE_BYTES:
                    return buf.getvalue()
            # Still too big at low quality, so it is the pixel count. Step the
            # long edge down until it fits.
            side = max(img.size)
            while side > 500:
                side //= 2
                copy = img.copy()
                copy.thumbnail((side, side))
                buf = _io.BytesIO()
                copy.save(buf, format="JPEG", quality=85, optimize=True)
                if buf.tell() <= FLAC_MAX_PICTURE_BYTES:
                    return buf.getvalue()
    except Exception as exc:  # noqa: BLE001 - a cover we cannot re-encode is not fatal
        logger.debug("Could not resize album art for FLAC: %s", exc)
    return None



# Query-string keys whose values must be masked when a media-server
# URL ends up in a log line. Plex uses X-Plex-Token, Jellyfin uses
# X-Emby-Token / api_key, Navidrome's Subsonic auth uses t (token) +
# s (salt) + p (password fallback). Logs end up persisted to disk —
# leaking any of these gives full read access to the user's library.
_REDACT_QUERY_KEYS = (
    'x-plex-token', 'x-emby-token', 'api_key', 'apikey',
    't', 's', 'p', 'token', 'password',
)
_REDACT_KEYS_ALT = '|'.join(re.escape(k) for k in _REDACT_QUERY_KEYS)
# Plain form: `?key=value` or `&key=value`. Anchored on `?` / `&` (or
# string start) so short keys like `t` only match at parameter
# boundaries — not as a substring of `format=Jpg`.
_REDACT_QUERY_RE = re.compile(
    r'(?i)(?P<lead>^|[?&])(?P<key>' + _REDACT_KEYS_ALT + r')=(?P<val>[^&\s]+)'
)
# URL-encoded form: `%3Fkey%3Dvalue` or `%26key%3Dvalue`. The image
# proxy wraps the original URL via `?url=<encoded>`, so the auth
# params end up encoded inside another URL. Without this second pass
# the encoded form survives plain redaction and ships to logs intact.
_REDACT_QUERY_RE_ENCODED = re.compile(
    r'(?i)(?P<lead>%3F|%26)(?P<key>' + _REDACT_KEYS_ALT + r')%3D(?P<val>[^%&\s]+?)(?=%26|&|\s|$)'
)


def _redact_url_secrets(url: str | None) -> str:
    """Mask sensitive query parameters in a URL so the result is safe
    to log. Handles both the plain form (``?token=abc``) and the URL-
    encoded form (``%3Ftoken%3Dabc``) — the latter shows up when an
    auth-bearing URL is wrapped inside another URL's query string
    (e.g. our `/api/image-proxy?url=<encoded-plex-url>` flow).

    Returns ``''`` for None/empty input. Idempotent (safe to call on
    already-redacted strings)."""
    if not url:
        return ''
    out = str(url)
    out = _REDACT_QUERY_RE.sub(
        lambda m: f"{m.group('lead')}{m.group('key')}=***REDACTED***",
        out,
    )
    out = _REDACT_QUERY_RE_ENCODED.sub(
        lambda m: f"{m.group('lead')}{m.group('key')}%3D***REDACTED***",
        out,
    )
    return out


# Provider "we have no picture" images. They are real, loadable URLs, so every
# `if url:` check passes and the UI paints a generic grey star as if it were the
# artist's photo — worse than an empty slot, which at least falls back to the
# app's own placeholder. Two call sites had grown their own private copy of this
# set (`core.artists.liked_match`, `MusicDatabase._is_placeholder_image`); they
# now share this one so a newly discovered placeholder is rejected everywhere.
PLACEHOLDER_IMAGE_MARKERS = (
    '2a96cbd8b46e442fc41c2b86b821562f',   # Last.fm default star
    # deezer's "this artist has no picture": the md5 of an empty string. the url
    # is well formed and starts with https, so every "is there an image" check
    # that looks for http let it through, and breakbot and billie eilish sat on
    # the watchlist with a mic icon while their library rows had good plex
    # thumbs (upstream 62e/f86f7521a).
    'd41d8cd98f00b204e9800998ecf8427e',
    # deezer's grey silhouette for an artist with no photo, served under its
    # own hashes: shared by dozens of unrelated artists, and it showed on the
    # library grid as if it were their picture
    'e23066163f21176a822b54001ee648a2',
    'ebcf22e5c3a0eb3178b8a6f6bc1a5a6c',
)

# deezer also answers with the hash simply MISSING from the path, which no
# substring marker can catch.
_DEEZER_EMPTY_PATHS = ('/images/artist//', '/images/cover//', '/images/playlist//')

# SoulSync's OWN browser-facing image endpoints. These are already renderable
# and must never be run through a media-server rebuild — `/api/library/v2/
# artwork/...` in particular starts with `/api/`, which `normalize_image_url`
# used to read as "old Navidrome API path" and rewrite into a Subsonic URL,
# turning a working local artwork URL into an unreachable media-server one.
# /api/navidrome/cover/ is SoulSync's own cover route: a second pass used to
# read it as an old Navidrome path and send it to Navidrome, which 404s (#2520)
_SOULSYNC_IMAGE_PATH_PREFIXES = ('/api/image-cache/', '/api/library/v2/artwork/', '/api/navidrome/cover/')


def is_placeholder_image_url(url: str | None) -> bool:
    """True for a known provider placeholder ("no image available") picture.

    Empty input is NOT a placeholder — it is simply missing. Callers that treat
    both the same should test `not url or is_placeholder_image_url(url)`.
    """
    if not url or not isinstance(url, str):
        return False
    value = url.lower()
    if any(marker in value for marker in PLACEHOLDER_IMAGE_MARKERS):
        return True
    if 'dzcdn.net' in value or 'deezer.com' in value:
        return any(path in value for path in _DEEZER_EMPTY_PATHS)
    return False


def is_soulsync_image_url(url: str | None) -> bool:
    """True for a URL served by SoulSync itself (proxy, cache, lib2 artwork)."""
    if not url or not isinstance(url, str):
        return False
    try:
        path = urlparse(url).path or ''
    except Exception:
        return False
    return path == '/api/image-proxy' or path.startswith(_SOULSYNC_IMAGE_PATH_PREFIXES)


def usable_remote_image_url(url: str | None) -> str | None:
    """The URL if a browser anywhere can load it directly, else None.

    "Anywhere" is the point: a media-server relative path, a Docker-internal
    host and a provider placeholder all *look* like images but render as a
    broken tile for the user. Callers use this to decide whether a stored
    `image_url` can be handed to a client as-is or whether they must fall back
    to SoulSync's own artwork endpoint.
    """
    if not url or not isinstance(url, str):
        return None
    candidate = url.strip()
    if not candidate.startswith(('http://', 'https://')):
        return None
    if is_internal_image_host(candidate):
        return None
    if is_placeholder_image_url(candidate):
        return None
    return candidate


def _active_client_image_url(thumb_url: str) -> str | None:
    """The active media server client's rebuilt URL, None when there is no
    engine yet, no client, no hook, or the reference is not the server's."""
    try:
        from core.media_server.engine import get_media_server_engine
        client = get_media_server_engine().active_client()
        hook = getattr(client, 'image_url', None)
        return hook(thumb_url) if callable(hook) else None
    except Exception as exc:  # noqa: BLE001 - artwork must never fail a page
        logger.debug("active client image_url failed: %s", exc)
        return None


def normalize_image_url(thumb_url: str | None) -> str | None:
    """Convert media-server image URLs into browser-safe URLs."""
    if not thumb_url:
        return None

    try:
        if is_soulsync_image_url(thumb_url):
            # Already normalized for browser use; avoid wrapping it in another
            # proxy layer — and, for `/api/library/v2/artwork/...`, avoid the
            # `/api/` rule below mistaking our own artwork endpoint for a legacy
            # Navidrome path and rewriting it into an unreachable Subsonic URL.
            return thumb_url

        # Check if it's a localhost URL or relative path that needs fixing
        needs_fixing = (
            thumb_url.startswith('http://localhost:') or
            thumb_url.startswith('https://localhost:') or
            thumb_url.startswith('http://127.0.0.1:') or
            thumb_url.startswith('https://127.0.0.1:') or
            thumb_url.startswith('http://host.docker.internal:') or
            thumb_url.startswith('https://host.docker.internal:') or
            (thumb_url.startswith('http://') and is_internal_image_host(thumb_url)) or
            thumb_url.startswith('/library/') or  # Plex relative paths
            thumb_url.startswith('/Items/') or    # Jellyfin relative paths
            thumb_url.startswith('/api/') or      # Old Navidrome API paths
            thumb_url.startswith('/rest/')        # Navidrome Subsonic API paths
        )

        if needs_fixing:
            cfg = get_config_manager()
            active_server = cfg.get_active_media_server()
            logger.debug("Fixing URL: %s, Active server: %s", thumb_url, active_server)

            # The active client knows its own base URL and auth; ask it
            # first. The per-server branches below stay for a client
            # without the hook.
            rebuilt = _active_client_image_url(thumb_url)
            if rebuilt:
                logger.debug("Fixed URL: %s", _redact_url_secrets(rebuilt))
                return rebuilt if is_image_proxy_url(rebuilt) else _browser_safe_image_url(rebuilt)

            if active_server == 'plex':
                plex_config = cfg.get_plex_config()
                plex_base_url = plex_config.get('base_url', '')
                plex_token = plex_config.get('token', '')

                if plex_base_url and plex_token:
                    # Extract the path from URL
                    if thumb_url.startswith('/library/'):
                        # Already a path
                        path = thumb_url
                    else:
                        # Full localhost URL, extract path
                        parsed = urlparse(thumb_url)
                        path = parsed.path

                    # Construct proper Plex URL with token
                    fixed_url = f"{plex_base_url.rstrip('/')}{path}?X-Plex-Token={plex_token}"
                    logger.debug("Fixed URL: %s", _redact_url_secrets(fixed_url))
                    return _browser_safe_image_url(fixed_url)

            elif active_server == 'jellyfin':
                jellyfin_config = cfg.get_jellyfin_config()
                jellyfin_base_url = jellyfin_config.get('base_url', '')
                jellyfin_token = jellyfin_config.get('api_key', '')

                if jellyfin_base_url:
                    # Extract the path from URL
                    if thumb_url.startswith('/Items/') or thumb_url.startswith('/api/'):
                        # Already a path
                        path = thumb_url
                    else:
                        # Full localhost URL, extract path
                        parsed = urlparse(thumb_url)
                        path = parsed.path

                    # Construct proper Jellyfin URL with token
                    if jellyfin_token:
                        separator = '&' if '?' in path else '?'
                        fixed_url = f"{jellyfin_base_url.rstrip('/')}{path}{separator}X-Emby-Token={jellyfin_token}"
                    else:
                        fixed_url = f"{jellyfin_base_url.rstrip('/')}{path}"
                    logger.debug("Fixed URL: %s", _redact_url_secrets(fixed_url))
                    return _browser_safe_image_url(fixed_url)

            elif active_server == 'navidrome':
                parsed_cover = urlparse(thumb_url)
                cover_id = parse_qs(parsed_cover.query).get('id', [''])[0]
                if parsed_cover.path.rstrip('/').endswith('/getCoverArt') and cover_id:
                    # Keep the cover identity, not a newly salted auth URL. The
                    # existing proxy authenticates and caches when the image is
                    # requested, outside library JSON serialization.
                    return '/api/navidrome/cover/' + quote(cover_id, safe='')
                navidrome_config = cfg.get_navidrome_config()
                navidrome_base_url = navidrome_config.get('base_url', '')
                navidrome_username = navidrome_config.get('username', '')
                navidrome_password = navidrome_config.get('password', '')

                if navidrome_base_url and navidrome_username and navidrome_password:
                    # Extract the path from URL
                    if thumb_url.startswith('/rest/'):
                        # Already a Subsonic API path
                        path = thumb_url
                    else:
                        # Full localhost URL, extract path
                        parsed = urlparse(thumb_url)
                        path = parsed.path

                    # Generate Subsonic API authentication.
                    #
                    # The salt is DERIVED, not random. A fresh `secrets.token_hex()`
                    # per call produced a different URL every time the same cover
                    # was normalized, and the image cache keys on the full URL
                    # (`ImageCache.key_for_url`) — so one artist photo minted a new
                    # cache entry on every page render. A production cache held 602
                    # such rows, none of them ever served. Deriving the salt from
                    # (password, path) keeps the URL stable for a given image while
                    # still rotating whenever the password changes. It leaks
                    # nothing: the token md5(password+salt) is already in the URL,
                    # and the salt is a one-way digest of the password, not the
                    # password itself.
                    import hashlib
                    salt = hashlib.sha256(
                        f"soulsync-subsonic-salt/{navidrome_password}/{path}".encode()
                    ).hexdigest()[:12]
                    token = hashlib.md5((navidrome_password + salt).encode()).hexdigest()

                    # Add authentication parameters to the URL
                    separator = '&' if '?' in path else '?'
                    auth_params = f"u={navidrome_username}&t={token}&s={salt}&v=1.16.1&c=SoulSync&f=json"

                    # Construct proper Navidrome Subsonic URL
                    fixed_url = f"{navidrome_base_url.rstrip('/')}{path}{separator}{auth_params}"
                    logger.debug("Fixed URL: %s", _redact_url_secrets(fixed_url))
                    return _browser_safe_image_url(fixed_url)

            logger.warning("No configuration found for %s or unsupported server type", active_server)

        # Return a browser-safe URL even if no server-specific rebuild was possible.
        return _browser_safe_image_url(thumb_url)

    except Exception as exc:
        logger.error("Error fixing image URL '%s': %s", _redact_url_secrets(thumb_url), exc)
        return _browser_safe_image_url(thumb_url)


def usable_image_url(url: str | None) -> bool:
    """a non-empty url that is not a known placeholder."""
    if not url:
        return False
    value = str(url).strip()
    return bool(value) and value.lower() != 'none' and not is_placeholder_image_url(value)


def is_image_proxy_url(url: str) -> bool:
    """Return True for SoulSync image proxy/cache URLs, absolute or relative.

    Narrower than :func:`is_soulsync_image_url`, which also covers the
    Library-v2 artwork endpoint. Kept as the answer to "is this URL already
    going through the proxy/cache?" — a different question from "is this URL
    ours and already browser-safe?".
    """
    if not url:
        return False

    try:
        parsed = urlparse(url)
        return (parsed.path == '/api/image-proxy' or parsed.path.startswith('/api/image-cache/')
                or parsed.path.startswith('/api/navidrome/cover/'))
    except Exception:
        return False


def is_internal_image_host(url: str) -> bool:
    """Return True when an image URL points at a host the browser likely cannot reach directly."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or '').strip('[]').lower()
        if not host:
            return False

        if host in {'localhost', '127.0.0.1', '::1', 'host.docker.internal'}:
            return True

        # Single-label hosts are usually Docker service names or local LAN aliases.
        if '.' not in host:
            return True

        try:
            ip = ip_address(host)
            return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved
        except ValueError:
            return False
    except Exception:
        return False


def _browser_safe_image_url(url: str) -> str:
    """Return a browser-safe image URL, proxying internal hosts through SoulSync."""
    if not url:
        return url

    if is_soulsync_image_url(url):
        return url

    if url.startswith('http://') or url.startswith('https://'):
        try:
            from core.image_cache import cached_image_url

            cached_url = cached_image_url(url)
            if cached_url:
                return cached_url
        except Exception as exc:
            logger.debug("image cache URL registration failed: %s", exc)

        if is_internal_image_host(url):
            return f"/api/image-proxy?url={quote(url, safe='')}"
        return url

    # Relative media-server paths should already have been expanded before this point.
    return url


def _upgrade_art_url(art_url: str) -> str:
    """Rewrite a source CDN art URL to the highest resolution that source
    serves, so embedded tag art is as sharp as the cover.jpg in the folder.

    - Spotify (i.scdn.co): request the original uploaded master (~2000px+).
    - iTunes (mzstatic.com): bump the size segment to 3000x3000.
    - Deezer (dzcdn): rewrite to 1900x1900 (CDN serves larger than the API's
      1000px cover_xl).

    Unrecognized URLs are returned unchanged. Both the embed and cover.jpg
    paths call this so the two never diverge in quality again.
    """
    if not art_url:
        return art_url
    if "i.scdn.co" in art_url:
        try:
            from core.spotify_client import _upgrade_spotify_image_url

            return _upgrade_spotify_image_url(art_url)
        except Exception as e:
            logger.debug("upgrade spotify image url failed: %s", e)
    elif "mzstatic.com" in art_url:
        return re.sub(r"\d+x\d+bb", "3000x3000bb", art_url)
    elif "dzcdn" in art_url:
        try:
            from core.deezer_client import _upgrade_deezer_cover_url

            return _upgrade_deezer_cover_url(art_url)
        except Exception as e:
            logger.debug("upgrade deezer image url failed: %s", e)
    elif "coverartarchive.org" in art_url:
        # MusicBrainz art arrives as Cover Art Archive thumbnails
        # (/front-250 — see musicbrainz_search._cover_art_url). Upgrade to the
        # bare /front ORIGINAL — native resolution, frequently 3000px+ (#806:
        # the old /front-1200 cap left MusicBrainz as the one source still
        # below native while iTunes already shipped 3000x3000 — and bare
        # /front URLs from release-group lookups bypassed the cap anyway,
        # so the policy was inconsistent in practice). The original redirects
        # to archive.org, which can be flaky, so `_fetch_art_bytes` inserts a
        # /front-1200 midpoint fallback before the original-size URL:
        # flakiness degrades to the old 1200px behavior, never below it.
        return re.sub(r"/front(-\d+)?$", "/front", art_url)
    elif "static.qobuz.com" in art_url:
        return re.sub(r"_(?:230|600)\.jpg$", "_org.jpg", art_url)
    elif "resources.tidal.com" in art_url:
        return re.sub(r"/\d+x\d+\.jpg$", "/origin.jpg", art_url)
    return art_url


# Negative cache for CAA originals: art is fetched PER TRACK, and the bare
# /front original rides archive.org. During an archive.org outage every track
# would otherwise pay a 10s timeout before falling back — a 12-track album
# would eat +2 minutes. One failure puts originals on cooldown; fetches go
# straight to the 1200px CDN (the pre-#806 behavior, full speed) until then.
_caa_original_down_until = 0.0
_CAA_ORIGINAL_COOLDOWN_S = 600


# L3: bounded album-scoped artwork byte cache. Enhancement embeds art per
# track, so without this a 12-track album fetched the identical cover 12
# times. Entries are keyed by (album identity, URL): bounded (FIFO eviction
# at _ART_FETCH_CACHE_MAX) so memory stays small; failures are NEVER cached
# so a transient 404/timeout doesn't poison the rest of the batch; and one
# album's bytes are never served to another album.
_art_fetch_cache: "OrderedDict[tuple, tuple[bytes, str]]" = OrderedDict()
_ART_FETCH_CACHE_MAX = 64
_art_fetch_cache_lock = threading.Lock()


def _art_cache_key_for(metadata: dict) -> tuple:
    """Stable album identity for the L3 art cache, from the fields that are
    constant across an album's tracks."""
    md = metadata if isinstance(metadata, dict) else {}
    artist = str(md.get("album_artist") or md.get("artist") or "").strip().lower()
    album = str(md.get("album") or "").strip().lower()
    release = str(md.get("musicbrainz_release_id") or "").strip().lower()
    art_url = str(md.get("album_art_url") or "").strip().lower()
    return (artist, album, release, art_url)


def _cached_fetch_art_bytes(art_url: str, album_key: tuple):
    """URL->bytes fetch scoped to one album's batch (see _art_fetch_cache).
    Cache hits skip the network; misses delegate to _fetch_art_bytes and
    only successes are stored."""
    key = (album_key, art_url)
    with _art_fetch_cache_lock:
        if key in _art_fetch_cache:
            _art_fetch_cache.move_to_end(key)
            return _art_fetch_cache[key]
    # Call the module global by name so tests can stub _fetch_art_bytes.
    data, mime = _fetch_art_bytes(art_url)
    if data:
        with _art_fetch_cache_lock:
            _art_fetch_cache[key] = (data, mime)
            while len(_art_fetch_cache) > _ART_FETCH_CACHE_MAX:
                _art_fetch_cache.popitem(last=False)
    return data, mime


def _library_artwork_bytes(art_url: str):
    """(bytes, mime) for one of SoulSync's own library artwork links, or None"""
    import re as _re
    match = _re.match(r"^/api/library/v2/artwork/(album|artist)/(\d+)", art_url or "")
    if not match:
        return None
    kind, entity_id = match.group(1), int(match.group(2))
    try:
        from database.music_database import get_database
        database = get_database()
        table = "lib2_albums" if kind == "album" else "lib2_artists"
        with database._get_connection() as conn:
            row = conn.execute(f"SELECT image_url FROM {table} WHERE id=?", (entity_id,)).fetchone()
        remote = usable_remote_image_url(row[0]) if row else None
        if remote:
            data, mime = _fetch_art_bytes(remote)
            if data:
                return data, mime
        from core.library2.artwork import artwork_file, is_cached_jpeg
        cached = artwork_file(database, kind, entity_id)
        if cached.is_file() and is_cached_jpeg(cached):
            return cached.read_bytes(), "image/jpeg"
    except Exception as exc:  # noqa: BLE001 - no art is a soft miss
        logger.debug("library artwork %s not resolved: %s", art_url, exc)
    return None


def _media_server_art_bytes(reference: str):
    """``(bytes, mime)`` for a cover reference only the media server can
    answer, else ``(None, None)``. asks the active server's client for the
    address to download from; a client without one has no such references."""
    try:
        from core.media_server.engine import get_media_server_engine
        client = get_media_server_engine().active_client()
        hook = getattr(client, "image_fetch_url", None)
        url = hook(reference) if callable(hook) else None
        if not url or not str(url).startswith(("http://", "https://")):
            return None, None
        import requests
        response = requests.get(url, timeout=10)      # the user's own media server
        if response.status_code != 200 or not response.content:
            return None, None
        mime = (response.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
        if not mime.startswith("image/"):
            # a subsonic error comes back as 200 with an xml or json body
            return None, None
        return response.content, mime
    except Exception as exc:  # noqa: BLE001 - no cover is the answer, never a failed tag write
        logger.debug("media-server cover fetch failed for %s: %s", reference, exc)
        return None, None


def _art_urlopen(url: str, req, *, original: bool = False):
    """urlopen, through the cover art archive's outage breaker when the url
    is the archive's. not for the bare /front original: archive.org refuses
    that one often while the 1200px copy works, it has its own cooldown above,
    and counting it would pause the copy that works."""
    if "coverartarchive.org" in url and not original:
        from core.outage import urlopen as outage_urlopen
        return outage_urlopen('coverartarchive', req, timeout=10)
    return urllib.request.urlopen(req, timeout=10)


def _fetch_art_bytes(art_url: str):
    """Fetch artwork bytes at the highest resolution the source serves.

    Upgrades the URL via `_upgrade_art_url`, then walks a fallback chain so a
    refused size degrades gracefully and never regresses below the original
    URL's behavior. For Cover Art Archive that chain is
    original (/front) -> 1200px CDN thumbnail -> the original sized URL.

    Returns `(image_data, mime_type)` or `(None, None)` on failure.
    """
    global _caa_original_down_until
    if not art_url:
        return None, None
    # SoulSync's own `/api/library/v2/artwork/<kind>/<id>` link leads the
    # images of every library-started download. urlopen can't fetch it, and
    # taking it as "no art" left those downloads without cover.jpg (3.6.1's
    # payload led with the provider's CDN link). resolve it here instead: the
    # release's own CDN cover, else the artwork SoulSync already cached.
    if not str(art_url).startswith(('http://', 'https://')):
        local = _library_artwork_bytes(str(art_url))
        if local is not None:
            return local
        # a media server's own cover reference (navidrome's
        # /rest/getCoverArt?id=..., or its proxy path): fetched from the
        # server, signed in. taking it as "no art" left every album whose art
        # came from navidrome without an embedded cover or a cover.jpg (#2293)
        return _media_server_art_bytes(str(art_url))
    upgraded = _upgrade_art_url(art_url)
    is_caa_original = "coverartarchive.org" in upgraded and upgraded.endswith("/front")

    attempts = []
    if not (is_caa_original and time.time() < _caa_original_down_until):
        attempts.append(upgraded)
    if is_caa_original:
        # Midpoint fallback: the 1200px CDN thumbnail (the pre-#806 behavior),
        # tried BEFORE the original sized URL so a flaky archive.org degrades
        # to 1200px — never all the way down to the 250px thumbnail.
        attempts.append(upgraded + "-1200")
    elif "resources.tidal.com" in upgraded and upgraded.endswith("/origin.jpg"):
        attempts.append(upgraded[:-len("/origin.jpg")] + "/1280x1280.jpg")
    elif "static.qobuz.com" in upgraded and upgraded.endswith("_org.jpg"):
        attempts.append(upgraded[:-len("_org.jpg")] + "_600.jpg")
    if art_url not in attempts:
        attempts.append(art_url)

    last_err = None
    for i, candidate in enumerate(attempts):
        try:
            # a named client: Discogs' image host refuses "Python-urllib" (#2079)
            req = urllib.request.Request(candidate, headers=_IMAGE_FETCH_HEADERS)
            with _art_urlopen(candidate, req, original=is_caa_original and candidate == upgraded) as response:
                return response.read(), (response.info().get_content_type() or "image/jpeg")
        except Exception as fetch_err:
            last_err = fetch_err
            if is_caa_original and candidate == upgraded:
                # archive.org refused the original — cool down so the next
                # tracks of this batch skip straight to the CDN thumbnail.
                _caa_original_down_until = time.time() + _CAA_ORIGINAL_COOLDOWN_S
                logger.info(
                    "CAA original refused (%s); using 1200px CDN for the next %d min",
                    fetch_err, _CAA_ORIGINAL_COOLDOWN_S // 60,
                )
            elif i < len(attempts) - 1:
                logger.info("Art URL refused (%s); falling back to next size", fetch_err)
    logger.error("Art fetch failed after %d attempt(s): %s", len(attempts), last_err)
    return None, None


def _min_size_art_validator(min_px, fetch_fn=None, *, reject_upscaled: bool = False):
    """Build a ``(validate, cache)`` pair for the preferred-art resolver.

    ``validate(source, url)`` fetches the candidate cover, caches its bytes (so
    the winning source isn't fetched twice), and accepts it only when its
    shortest side is at least ``min_px`` (and not an upscaled fake when
    ``reject_upscaled=True``). A too-small or upscaled cover is rejected so the
    resolver falls through to the next source instead of letting it win on
    priority alone. Images whose dimensions can't be read are accepted.
    ``min_px <= 0`` disables the size gate.
    """
    cache = {}
    _fetch = fetch_fn or _fetch_art_bytes

    def validate(_source, url):
        res = _fetch(url)
        cache[url] = res
        data = res[0] if res else None
        if not data:
            return False
        if min_px and min_px > 0:
            dims = get_image_dimensions(data)
            if dims and min(dims[0] or 0, dims[1] or 0) < min_px:
                return False
        if reject_upscaled:
            from core.metadata.art_quality import is_upscaled_fake
            if is_upscaled_fake(data):
                logger.info("Rejected upscaled fake cover art candidate from %s", _source)
                return False
        return True

    return validate, cache


def embed_album_art_metadata(audio_file, metadata: dict):
    cfg = get_config_manager()
    symbols = get_mutagen_symbols()
    if not symbols:
        return False

    try:
        image_data = None
        mime_type = None

        if metadata.get("_manual"):
            return _embed_manual_art(audio_file, metadata, symbols)

        # L3: album-scoped URL->bytes fetch shared across this album's
        # per-track calls, so the same cover isn't re-downloaded per track.
        _album_key = _art_cache_key_for(metadata)

        def _album_fetch(url):
            return _cached_fetch_art_bytes(url, _album_key)

        # User-preferred cover-art source. When album_art_order is a non-empty
        # list it is the SOLE authority for preferred art (put 'caa' in it to use
        # Cover Art Archive), and the legacy prefer_caa_art toggle below is
        # skipped. With no list this is a no-op and behavior is exactly as before.
        album_art_order = cfg.get("metadata_enhancement.album_art_order")
        art_list_active = isinstance(album_art_order, (list, tuple)) and len(album_art_order) > 0
        try:
            from core.metadata.art_lookup import select_preferred_art_url
            _validate, _art_cache = _min_size_art_validator(
                cfg.get("metadata_enhancement.min_art_size", 1000),
                fetch_fn=_album_fetch,
                reject_upscaled=bool(cfg.get("metadata_enhancement.reject_upscaled_art", True)),
            )
            preferred_url = select_preferred_art_url(
                metadata.get("album_artist") or metadata.get("artist"),
                metadata.get("album"),
                metadata,
                album_art_order,
                validate=_validate,
            )
            if preferred_url:
                cached = _art_cache.get(preferred_url)
                image_data, mime_type = cached if (cached and cached[0]) else _album_fetch(preferred_url)
        except Exception as exc:
            logger.debug("Preferred art-source selection failed: %s", exc)

        release_mbid = metadata.get("musicbrainz_release_id")
        if not image_data and not art_list_active and release_mbid and cfg.get("metadata_enhancement.prefer_caa_art", False):
            try:
                # 1200px CDN thumbnail, not the flaky bare /front original.
                caa_url = f"https://coverartarchive.org/release/{release_mbid}/front-1200"
                req = urllib.request.Request(caa_url, headers=_IMAGE_FETCH_HEADERS)
                with _art_urlopen(caa_url, req) as response:
                    image_data = response.read()
                    mime_type = response.info().get_content_type() or "image/jpeg"
                if not image_data or len(image_data) <= 1000:
                    image_data = None
            except Exception:
                image_data = None

        if not image_data:
            art_url = metadata.get("album_art_url")
            # Prefer the pinned release's OWN cover over a release-group / provider
            # representative (usually the standard edition); fall back to art_url
            # when the release has no art of its own. Keeps embedded art in sync
            # with cover.jpg (same preference + fetch).
            from core.metadata.caa_art import fetch_release_preferred_art
            image_data, mime_type, used_url = fetch_release_preferred_art(
                release_mbid, art_url, fetch_fn=_album_fetch)
            if not image_data:
                if not art_url and not release_mbid:
                    logger.warning("No album art URL available for embedding.")
                return False
            if release_mbid and used_url and used_url != art_url:
                logger.info("Embedding release-specific art (edition match): %s", release_mbid)

        if not image_data:
            logger.error("Failed to download album art data.")
            return False

        return _write_embedded_art(audio_file, image_data, mime_type, symbols)
    except Exception as exc:
        logger.error("Error embedding album art: %s", exc)
        return False


def _write_embedded_art(audio_file, image_data: bytes, mime_type: str, symbols) -> bool:
    """put the cover into the file's tags, fitted to what the container allows"""
    # A FLAC metadata block carries a 24-bit length, so nothing over
    # 16,777,215 bytes can ever be written. mutagen only finds out at SAVE
    # time and raises "block is too long to write", which fails the whole
    # tag write — the track ends up with no art AND no tags, and the log
    # says "Album art successfully embedded" right before it (Boulder,
    # Aug 2026, a 1-09 capaz.flac from LA CIUDAD).
    #
    # Some CDNs serve genuinely huge originals (#806 deliberately prefers
    # the original over the 1200px thumbnail), so this is reachable on
    # ordinary downloads.
    # the cover as what its bytes are, and a JPEG in place of a WebP: a CDN's
    # mime label was written into the file as it came (core/metadata/cover_art.py)
    from core.metadata.art_preservation import _is_ogg
    from core.metadata.cover_art import (
        flac_picture,
        mp4_cover,
        ogg_picture_comment,
        prepare_embedded_cover,
    )
    # Code default is 0 (preserve original size for existing installs); fresh
    # installs get 1400 from core/settings.py defaults.
    raw_max = get_config_manager().get("metadata_enhancement.embed_art_max_size", 0)
    try:
        max_px = 0 if raw_max is None else int(raw_max)
    except (TypeError, ValueError):
        max_px = 0
    image_data, mime_type = prepare_embedded_cover(image_data, mime_type, max_px=max_px)

    if isinstance(audio_file, symbols.FLAC) and len(image_data) > FLAC_MAX_PICTURE_BYTES:
        shrunk = _shrink_for_flac(image_data, mime_type)
        if shrunk is None:
            logger.warning(
                "Album art is %.1f MB, over the %.1f MB a FLAC picture block can hold, "
                "and it could not be resized — writing tags without art rather than "
                "failing the whole save.",
                len(image_data) / 1048576, FLAC_MAX_PICTURE_BYTES / 1048576)
            return False
        logger.info("Album art resized to fit a FLAC picture block (%.1f MB -> %.1f MB).",
                    len(image_data) / 1048576, len(shrunk) / 1048576)
        image_data, mime_type = shrunk, "image/jpeg"

    if isinstance(audio_file.tags, symbols.ID3):
        audio_file.tags.add(symbols.APIC(encoding=3, mime=mime_type, type=3, desc="Cover", data=image_data))
    elif isinstance(audio_file, symbols.FLAC):
        audio_file.add_picture(flac_picture(symbols, image_data, mime_type))
    elif isinstance(audio_file, symbols.MP4):
        audio_file["covr"] = [mp4_cover(symbols, image_data, mime_type)]
    elif _is_ogg(audio_file, symbols):
        # an Ogg file's cover is a comment. there was no branch for it: nothing
        # was written, "successfully embedded" was logged and True returned
        audio_file["metadata_block_picture"] = [ogg_picture_comment(symbols, image_data, mime_type)]
    else:
        # a container with nowhere to put a cover is not a success: the caller
        # keeps the art the file came with instead of believing it was replaced
        logger.info("This file type takes no embedded cover; none was written.")
        return False

    logger.info("Album art successfully embedded.")
    return True


def _embed_manual_art(audio_file, metadata: dict, symbols) -> bool:
    """embed the user's own cover on a hand-tagged file, never a looked-up one"""
    from core.metadata.manual import read_manual_cover
    image_data, mime_type = read_manual_cover(metadata.get("_manual_cover_path"))
    if not image_data and metadata.get("album_art_url"):
        image_data, mime_type = _fetch_art_bytes(metadata.get("album_art_url"))
    if not image_data:
        return False
    return _write_embedded_art(audio_file, image_data, mime_type or "image/jpeg", symbols)


def download_cover_art(album_info: dict, target_dir: str, context: dict = None, force: bool = False):
    """Write cover.jpg into ``target_dir``.

    ``force`` bypasses the import-time "Download cover.jpg to album folder"
    toggle — used by the Cover Art Filler, whose whole job is to add cover art
    (if you explicitly run the filler you want the sidecar regardless of the
    auto-import preference). The import pipeline calls this WITHOUT force, so it
    still honors the user's setting.
    """
    cfg = get_config_manager()
    if not force and cfg.get("metadata_enhancement.cover_art_download", True) is False:
        return

    try:
        cover_path = os.path.join(target_dir, "cover.jpg")
        album_info = album_info or {}
        release_mbid = album_info.get("musicbrainz_release_id")
        # When a preferred-art priority list is configured it is the sole
        # authority, so the legacy CAA toggle is neutralized for this whole
        # function (it gates the existing-file upgrade logic too).
        _art_order = cfg.get("metadata_enhancement.album_art_order")
        _art_list_active = isinstance(_art_order, (list, tuple)) and len(_art_order) > 0
        prefer_caa = cfg.get("metadata_enhancement.prefer_caa_art", False) and not _art_list_active

        if os.path.exists(cover_path):
            if release_mbid and prefer_caa:
                try:
                    existing_size = os.path.getsize(cover_path)
                    if existing_size > 200_000:
                        return
                    is_upgrade = True
                except Exception:
                    return
            else:
                return
        else:
            is_upgrade = False

        image_data = None

        from core.metadata.manual import is_manual_context, manual_cover_path, read_manual_cover
        if is_manual_context(context):
            # a hand-tagged release: the user's cover or nothing. the lookups
            # below match by artist + album name and would find the studio cover
            image_data, _ = read_manual_cover(manual_cover_path(context))
            if not image_data:
                album_ctx = get_import_context_album(context) or {}
                art_url = album_info.get("album_image_url") or album_ctx.get("image_url")
                image_data = _fetch_art_bytes(art_url)[0] if art_url else None
            if not image_data:
                return
            from core.metadata.cover_art import write_cover_sidecar_atomic
            write_cover_sidecar_atomic(target_dir, image_data, "cover.jpg")
            logger.info("Cover art saved (hand-tagged): %s", cover_path)
            return

        # User-preferred cover-art source (no-op unless album_art_order is set).
        # cover.jpg only supports the artist+album sources here (no MBID in
        # album_info), which matches today's CAA-only special-casing.
        try:
            from core.metadata.art_lookup import select_preferred_art_url
            artist_ctx = get_import_context_artist(context) if context else {}
            _validate, _art_cache = _min_size_art_validator(
                cfg.get("metadata_enhancement.min_art_size", 1000),
                reject_upscaled=bool(cfg.get("metadata_enhancement.reject_upscaled_art", True)),
            )
            preferred_url = select_preferred_art_url(
                (artist_ctx or {}).get("name"),
                album_info.get("album_name"),
                album_info,
                cfg.get("metadata_enhancement.album_art_order"),
                validate=_validate,
            )
            if preferred_url:
                cached = _art_cache.get(preferred_url)
                pref_data = cached[0] if (cached and cached[0]) else _fetch_art_bytes(preferred_url)[0]
                if pref_data and len(pref_data) > 1000:
                    image_data = pref_data
        except Exception as exc:
            logger.debug("Preferred art-source selection failed: %s", exc)

        if not image_data and release_mbid and prefer_caa:
            try:
                # 1200px CDN thumbnail, not the flaky bare /front original.
                caa_url = f"https://coverartarchive.org/release/{release_mbid}/front-1200"
                req = urllib.request.Request(caa_url, headers=_IMAGE_FETCH_HEADERS)
                with _art_urlopen(caa_url, req) as response:
                    image_data = response.read()
                if not image_data or len(image_data) <= 1000:
                    image_data = None
            except Exception:
                image_data = None

        if is_upgrade and not image_data:
            logger.error("CAA upgrade failed - keeping existing cover.jpg")
            return

        if not image_data:
            art_url = album_info.get("album_image_url")
            if not art_url and context:
                album_ctx = get_import_context_album(context)
                art_url = album_ctx.get("image_url")
                if not art_url and album_ctx.get("images"):
                    images = album_ctx.get("images", [])
                    if images and isinstance(images[0], dict):
                        art_url = images[0].get("url", "")
                if art_url:
                    logger.info("Using cover art URL from album context")
            # Prefer the pinned release's OWN cover over a release-group / provider
            # representative (which is usually the standard edition), falling back
            # to art_url when the release has no art of its own. Upgrades to the
            # source's highest resolution via _fetch_art_bytes (shared with the
            # tag-embed path so cover.jpg and embedded art match).
            from core.metadata.caa_art import fetch_release_preferred_art
            image_data, _, used_url = fetch_release_preferred_art(
                release_mbid, art_url, fetch_fn=_fetch_art_bytes)
            if not image_data:
                if not art_url and not release_mbid:
                    logger.warning("No cover art URL available for download.")
                return
            if release_mbid and used_url and used_url != art_url:
                logger.info("Using release-specific cover.jpg (edition match): %s", release_mbid)

        if not image_data:
            return

        from core.metadata.cover_art import write_cover_sidecar_atomic
        write_cover_sidecar_atomic(target_dir, image_data, "cover.jpg")
        logger.info("Cover art downloaded to: %s", cover_path)
    except Exception as exc:
        # A read-only mount (EROFS) is a "can't write" condition the caller
        # needs to surface (cover-art filler #804/Tim/Sokhi) — but we must NOT
        # re-raise (import callers aren't wrapped here). Record it on the
        # context so callers that care can detect it, instead of just spamming
        # the log with a swallowed error.
        if getattr(exc, "errno", None) == errno.EROFS:
            if isinstance(context, dict):
                context["_cover_read_only"] = True
            logger.warning("cover.jpg write blocked — read-only filesystem: %s", cover_path)
        else:
            logger.error("Error downloading cover.jpg: %s", exc)
