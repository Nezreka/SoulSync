"""The games art cache: artwork files on disk, downloaded once (P1a).

Follows the codebase's image-cache pattern (core/image_cache.py) in
miniature, sized for what games needs: a URL keys a file by its sha256,
stored sharded under the cache dir; downloads are streamed with a size
cap, sniffed for image magic bytes, and committed by a tmp-file +
os.replace so a partial download is never served as art; an existing
file is returned without touching the network. What differs from the
shared image cache is the bookkeeping: there is no browser-facing index
here — the games DB records which file belongs to which game
(database/games_database.py ``game_art``), and this module only owns
the bytes.

``fetch`` returns None for "not there" (404, or a body that is not an
image) and raises :class:`ArtFetchError` for transport failures, so the
enrichment service can tell a miss from an outage.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

from core.games.errors import GamesClientError, redact
from utils.logging_config import get_logger

logger = get_logger("games_artcache")

DEFAULT_MAX_BYTES = 15 * 1024 * 1024
DEFAULT_TIMEOUT = 10.0


class ArtFetchError(GamesClientError):
    """An art download failed in transport (not a 404 — a real failure)."""


def default_art_cache_dir() -> Path:
    """Where game art lives: env override, else ``games_art`` in the data
    folder (``storage/games_art`` where that one is still in use).

    Mirrors the image cache's root convention (SOULSYNC_IMAGE_CACHE_DIR
    / storage/image_cache): GAMES_ART_CACHE_DIR is also the test seam.
    """
    override = os.environ.get("GAMES_ART_CACHE_DIR")
    if override:
        return Path(override)
    from core.data_dir import games_art_dir

    return Path(games_art_dir())


def _sniff_extension(head: bytes) -> str | None:
    """The file extension for a body's real image type, or None.

    Magic bytes only, for the formats the cache stores. A bare
    ISO-BMFF ``ftyp`` box is NOT accepted: it is shared by AVIF, HEIC,
    and plain MP4 video, so it proves nothing about the body being a
    still image.
    """
    if head[:2] == b"\xff\xd8":
        return ".jpg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if head[:4] == b"GIF8":
        return ".gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head[:2] == b"BM":
        return ".bmp"
    return None


def _looks_like_image(head: bytes) -> bool:
    """Whether the body's magic bytes are a known still-image type."""
    return _sniff_extension(head) is not None


class GamesArtCache:
    """Download-once local storage for game artwork files."""

    def __init__(
        self,
        cache_dir: str | Path | None = None,
        *,
        http=None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.cache_dir = Path(cache_dir) if cache_dir is not None else default_art_cache_dir()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if http is None:
            import requests

            http = requests
        self._http = http
        self.max_bytes = int(max_bytes)
        self.timeout = float(timeout)

    @staticmethod
    def key_for_url(url: str) -> str:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()

    def _path_for(self, key: str, extension: str) -> Path:
        return self.cache_dir / key[:2] / key[2:4] / f"{key}{extension}"

    def existing(self, key: str) -> Path | None:
        """the picture with this key, when it's on the disk"""
        folder = self.cache_dir / key[:2] / key[2:4]
        for path in folder.glob(f"{key}.*") if folder.is_dir() else ():
            if path.is_file() and not path.name.endswith(".tmp"):
                return path
        return None

    def import_file(self, source: str | Path) -> Path | None:
        """Copy a local image (a collection's own artwork, #2779) into the
        cache. Keyed by its content, so the same picture is stored once and
        a rerun copies nothing. None when it isn't an image or is too big;
        the source is only read."""
        source = Path(source)
        try:
            if source.stat().st_size > self.max_bytes:
                return None
            with source.open("rb") as handle:
                head = handle.read(12)
                extension = _sniff_extension(head)
                if extension is None:
                    return None
                digest = hashlib.sha256(head)
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
        except OSError as error:
            raise ArtFetchError(f"art file could not be read: {source.name}: {error}") from error
        key = digest.hexdigest()
        existing = self.existing(key)
        if existing is not None:
            return existing
        path = self._path_for(key, extension)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f"{key}.{uuid.uuid4().hex}.tmp")
        try:
            import shutil

            shutil.copyfile(source, tmp_path)
            os.replace(tmp_path, path)
        except OSError as error:
            raise ArtFetchError(f"art file could not be copied: {source.name}: {error}") from error
        finally:
            tmp_path.unlink(missing_ok=True)
        return path

    def fetch(self, url: str, *, follow_redirects: bool = True) -> Path | None:
        """The local file for ``url``, downloading it first if needed.

        None = the URL has no image (404, empty, or not an image).
        Raises ArtFetchError when the download itself fails.
        ``follow_redirects=False`` keeps the request on the host asked
        (a RomM server's artwork, #2777).
        """
        key = self.key_for_url(url)
        existing = self.existing(key)
        if existing is not None:
            return existing
        try:
            kwargs = {} if follow_redirects else {"allow_redirects": False}
            response = self._http.request(
                "GET", url, timeout=self.timeout, stream=True,
                headers={"Accept": "image/*,*/*;q=0.8"}, **kwargs,
            )
        except Exception as error:
            raise ArtFetchError(
                redact(f"art download failed for {url}: {error}")
            ) from error
        try:
            if response.status_code == 404:
                return None
            if response.status_code != 200:
                raise ArtFetchError(
                    f"art download for {url} answered HTTP {response.status_code}"
                )
            folder = self.cache_dir / key[:2] / key[2:4]
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                raise ArtFetchError(
                    redact(f"art cache folder for {url} is not writable: {error}")
                ) from error
            # A tmp name unique to THIS fetch: two games can share one
            # art URL, and concurrent fetches of it must not write
            # through the same tmp file.
            tmp_path = folder / f"{key}.{uuid.uuid4().hex}.tmp"
            total = 0
            head = b""
            try:
                with tmp_path.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        if len(head) < 12:
                            head += chunk[: 12 - len(head)]
                        total += len(chunk)
                        if total > self.max_bytes:
                            raise ArtFetchError(f"art at {url} exceeds the size limit")
                        handle.write(chunk)
            except ArtFetchError:
                tmp_path.unlink(missing_ok=True)
                raise
            except Exception as error:
                tmp_path.unlink(missing_ok=True)
                raise ArtFetchError(
                    redact(f"art download failed for {url}: {error}")
                ) from error
            # The stored extension comes from the sniffed magic bytes,
            # never the server's Content-Type claim.
            extension = _sniff_extension(head) if total > 0 else None
            if extension is None:
                tmp_path.unlink(missing_ok=True)
                logger.debug("Art URL %s did not yield an image (%d bytes)", url, total)
                return None
            path = self._path_for(key, extension)
            try:
                os.replace(tmp_path, path)
            except OSError as error:
                tmp_path.unlink(missing_ok=True)
                # windows refuses the move while another fetch of this same
                # picture is finishing its own: theirs is as good
                existing = self.existing(key)
                if existing is not None:
                    return existing
                raise ArtFetchError(
                    redact(f"art download failed for {url}: {error}")
                ) from error
            logger.debug("Cached art %s -> %s (%d bytes)", url, path, total)
            return path
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

# Module-level singleton, the way get_image_cache() works: the first
# caller builds it, everyone shares the one cache dir.
_cache: GamesArtCache | None = None


def get_art_cache() -> GamesArtCache:
    global _cache
    if _cache is None:
        _cache = GamesArtCache()
    return _cache
