"""the music services a song you don't own can play from (#2994): what
own_login.py asks of each. finding the song, its address, its sound.

a server can have two logins at each: the one it downloads with, and one only
for playing, which never meets a download.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from flask import Response, make_response

from core.deezer_download_client import _QUALITY_ORDER, DeezerDownloadClient, _get_blowfish_key
from core.player.own_sound import Address, send
from core.qobuz_client import QOBUZ_QUALITY_MAP, QobuzClient
from core.tidal_download_client import TidalDownloadClient
from utils.logging_config import get_logger

logger = get_logger("player.own_services")

DEEZER_ARL = "deezer_download.play_arl"
QOBUZ_SESSION = "qobuz.play_session"
TIDAL_SESSION = "tidal_download.play_session"

_KEEP_S = 20 * 60.0         # the services' addresses live longer than this
_KEEP_MANY = 200
# a login that finds songs and never gets to play one has no plan (any more)
_REFUSALS = 3
_REST_S = 60 * 60.0
# a login that wasn't let in may only have met a bad moment: tried again after this
_AGAIN_S = 10 * 60.0


class DeezerPlayClient(DeezerDownloadClient):
    """the login that's only for playing: the same client with its own token"""

    ARL_KEY = DEEZER_ARL


class QobuzPlayClient(QobuzClient):
    SESSION_KEY = QOBUZ_SESSION


class TidalPlayClient(TidalDownloadClient):
    SESSION_KEY = TIDAL_SESSION


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def right_one(results: Optional[List[Dict[str, Any]]], song: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """the song among a search's results: its artist, its version, its length"""
    from core.deezer_client import DeezerClient
    from core.streaming.deezer_preview import another_length
    fits = [r for r in results or [] if not another_length(r, song["duration_ms"])]
    return DeezerClient._pick_track_by_artist(fits, song["artist"], song["title"])


class Service:
    letter = name = source = ""
    PLAY_KEY = ""           # where the login that's only for playing is saved

    def __init__(self, config: Any, downloader: Callable[[], Any], play_client: Callable[[], Any]):
        self._config, self._downloader, self._make = config, downloader, play_client
        self._lock = threading.Lock()
        self._play: Optional[Tuple[Any, Any, float]] = None     # (which login, its client, since when)
        self._known: Dict[Tuple[str, bool], Tuple[float, Any]] = {}
        self._refused, self._rests_until = 0, 0.0

    @staticmethod
    def _which(saved: Any) -> Any:
        """what tells a saved login from the one before it"""
        return saved

    def _login(self) -> Tuple[Any, bool]:
        """(a client that's signed in, or None; is it only for playing)"""
        which = self._which(self._config.get(self.PLAY_KEY, None) or None)
        if which:
            with self._lock:
                had, now = self._play, time.monotonic()
                if not had or had[0] != which:
                    self._known.clear()
                    self._refused, self._rests_until = 0, 0.0
                    had = None
                if had is None or (now - had[2] > _AGAIN_S and not had[1].is_authenticated()):
                    self._play = (which, self._make(), now)
                client = self._play[1]
            if client.is_authenticated():
                return client, True
        client = self._downloader()
        return (client, False) if client and client.is_authenticated() else (None, False)

    def ready(self) -> bool:
        client, _only_plays = self._login()     # first: a new login ends the rest
        return client is not None and time.monotonic() >= self._rests_until

    def downloading(self) -> bool:
        """is the login that would play this downloading right now"""
        client, only_plays = self._login()
        engine = getattr(client, "_engine", None)
        if only_plays or engine is None:
            return False
        return any(str(r.get("state") or "").startswith(("InProgress", "Initializing"))
                   for r in engine.iter_records_for_source(self.source))

    def find(self, song: Dict[str, Any], *, mp3: bool) -> Optional[Dict[str, Any]]:
        client, _only_plays = self._login()
        hit = self._search(client, song) if client else None
        if not hit or not hit.get("id"):
            return None
        # its address now, not when it plays: found means it can be heard
        address = self._address(str(hit["id"]), mp3)
        if not address:
            self._refused += 1
            if self._refused >= _REFUSALS:
                logger.info("%s has songs this login can't play, leaving it alone for an hour", self.name)
                self._refused, self._rests_until = 0, time.monotonic() + _REST_S
            return None
        self._refused = 0
        return {"id": str(hit["id"]), "mime": address.mime, "image_url": hit.get("image_url"),
                "seconds": _int(hit.get("duration")) or address.seconds}

    def _address(self, track_id: str, mp3: bool) -> Optional[Address]:
        now = time.monotonic()
        with self._lock:
            had = self._known.get((track_id, mp3))
        if had and now - had[0] < _KEEP_S:
            return had[1]
        client, _only_plays = self._login()
        found = self._ask(client, track_id, mp3) if client else None
        if found:
            with self._lock:
                if len(self._known) >= _KEEP_MANY:
                    self._known.pop(next(iter(self._known)))
                self._known[(track_id, mp3)] = (now, found)
        else:
            logger.info("this %s login can't play song %s", self.name, track_id)
        return found

    def _forget(self, track_id: str, mp3: bool) -> None:
        with self._lock:
            self._known.pop((track_id, mp3), None)

    def sound(self, track_id: str, *, mp3: bool, range_header: Optional[str],
              head: bool = False) -> Optional[Response]:
        answer = None
        for _try in range(2):       # an address that stopped working is asked for once more
            address = self._address(track_id, mp3)
            if address is None:
                break
            answer = send(address, range_header, head=head)
            if answer.status_code != 502:
                break
            self._forget(track_id, mp3)
        return answer

    # what each of them does its own way
    def _search(self, client: Any, song: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """what the download client's own search finds, as deezer spells it"""
        from utils.async_helpers import run_async
        tracks, _albums = run_async(client.search(f"{song['artist']} {song['title']}"))
        return right_one([{"id": t.filename.split("||", 1)[0], "title": t.title, "artist": {"name": t.artist},
                           "duration": _int(t.duration) / 1000} for t in tracks], song)

    def _ask(self, client: Any, track_id: str, mp3: bool) -> Optional[Address]:
        raise NotImplementedError


def _best(source: str, mp3: bool, lossy: str, order: List[str], default: str) -> List[str]:
    """the qualities to try, best first, from the one the quality profile asks for"""
    from core.quality.source_map import quality_tier_for_source
    best = lossy if mp3 else quality_tier_for_source(source, default=default)
    return order[order.index(best):] if best in order else list(order)


class DeezerSongs(Service):
    letter, name, source, PLAY_KEY = "d", "Deezer", "deezer", DEEZER_ARL
    _MIME = {"flac": "audio/flac", "mp3_320": "audio/mpeg", "mp3_128": "audio/mpeg"}

    def __init__(self, config, downloader, catalog: Callable[[], Any], play_client=DeezerPlayClient):
        super().__init__(config, downloader, play_client)
        self._catalog = catalog         # the public one: it needs no login

    def _search(self, client, song):
        catalog = self._catalog()
        if not catalog:
            return None
        hit = catalog.search_track(song["artist"], song["title"], pick=lambda found: right_one(found, song))
        album = (hit or {}).get("album") or {}
        return hit and {**hit, "image_url": album.get("cover_xl") or album.get("cover_big")
                        or album.get("cover_medium")}

    def _ask(self, client, track_id, mp3):
        data = client._get_track_data(track_id) or {}
        if not data.get("TRACK_TOKEN"):
            return None
        for quality in _best("deezer", mp3, "mp3_320", _QUALITY_ORDER, "flac"):
            url = client._get_media_url(data["TRACK_TOKEN"], quality)
            if url:
                return Address(url=url, mime=self._MIME[quality], seconds=_int(data.get("DURATION")) or None,
                               size=_int(data.get(f"FILESIZE_{quality.upper()}")),
                               key=_get_blowfish_key(str(data.get("SNG_ID") or track_id)))
        return None


class QobuzSongs(Service):
    letter, name, source, PLAY_KEY = "q", "Qobuz", "qobuz", QOBUZ_SESSION

    def __init__(self, config, downloader, play_client=QobuzPlayClient):
        super().__init__(config, downloader, play_client)

    @staticmethod
    def _which(saved):
        return (saved or {}).get("user_auth_token")

    def _ask(self, client, track_id, mp3):
        # cd quality is as far as it goes: every player here plays that
        for quality in _best("qobuz", mp3, "mp3", ["lossless", "mp3"], "lossless"):
            got = client._get_stream_url(track_id, QOBUZ_QUALITY_MAP[quality]["format_id"])
            if not got or not got.get("url"):
                continue
            if got.get("sample"):       # 30 seconds: no plan, or not in this country
                return None
            lossless = "flac" in str(got.get("mime_type") or "").lower()
            return Address(url=got["url"], mime="audio/flac" if lossless else "audio/mpeg",
                           seconds=_int(got.get("duration")) or None)
        return None


class TidalSongs(Service):
    """tidal sends a song in a few dozen pieces. they're put together in a
    temporary file as soon as the song is found, which is before its turn"""

    letter, name, source, PLAY_KEY = "t", "Tidal", "tidal", TIDAL_SESSION
    _FILES = 12             # as many songs as are kept
    _WAIT_S = 30.0

    def __init__(self, config, downloader, serve_file: Callable[[str], Any], play_client=TidalPlayClient,
                 folder: Optional[str] = None):
        super().__init__(config, downloader, play_client)
        self._serve_file = serve_file
        # this run's own: another soulsync on the same machine keeps its songs
        self._folder = Path(folder or os.path.join(tempfile.gettempdir(), f"soulsync-playing-{os.getpid()}"))
        self._tidying, self._started = threading.Lock(), False
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tidal-song")
        self._files: Dict[Tuple[str, bool], Future] = {}

    @staticmethod
    def _which(saved):
        return (saved or {}).get("refresh_token") or (saved or {}).get("access_token")

    def _ask(self, client, track_id, mp3):
        for quality in _best("tidal", mp3, "high", ["lossless", "high", "low"], "lossless"):
            got = client._get_hls_manifest(track_id, quality=quality)
            if got and got.get("preview"):      # the same in every quality
                return None
            if not got or not got.get("segment_uris"):
                continue
            with self._lock:
                if len(self._files) >= _KEEP_MANY:
                    self._files.pop(next(iter(self._files)))
                self._files[(track_id, mp3)] = self._pool.submit(self._fetch, client, track_id, got, mp3)
            return Address(url="", mime="audio/flac" if quality == "lossless" else "audio/mp4")
        return None

    def _fetch(self, client: Any, track_id: str, manifest: Dict[str, Any], mp3: bool) -> str:
        self._tidy()
        lossless = manifest["quality"] == "lossless"
        name = f"{track_id}{'-small' if mp3 else ''}"
        work = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=self._folder))
        try:
            whole = work / "song.m4a"
            pieces = [u for u in (manifest.get("init_uri"), *manifest["segment_uris"]) if u]
            with ThreadPoolExecutor(max_workers=4) as pool, whole.open("wb") as out:
                for piece in pool.map(client._download_segment_with_retry, pieces):
                    out.write(piece)
            if lossless:
                client._demux_flac(whole, work / "song.flac")
                whole = work / "song.flac"
            else:
                from core.downloads.mp4_remux import remux_to_plain_mp4
                from core.tidal_download_client import _ffmpeg_path
                remux_to_plain_mp4(whole, _ffmpeg_path())
            done = self._folder / f"{name}{whole.suffix}"
            os.replace(whole, done)
            return str(done)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _tidy(self) -> None:
        """only the last songs stay, and none of a run that ended"""
        with self._tidying:
            if not self._started:
                self._started = True
                a_day_ago = time.time() - 24 * 60 * 60
                for ended in self._folder.parent.glob("soulsync-playing-*"):
                    if ended == self._folder or ended.stat().st_mtime < a_day_ago:
                        shutil.rmtree(ended, ignore_errors=True)
            self._folder.mkdir(parents=True, exist_ok=True)
            files = sorted((f for f in self._folder.iterdir() if f.is_file()), key=lambda f: f.stat().st_mtime)
            for old in files[:-self._FILES]:
                try:
                    old.unlink(missing_ok=True)
                except OSError:         # still being played (windows): next time
                    logger.debug("couldn't remove %s yet", old)

    def sound(self, track_id, *, mp3, range_header, head=False):
        for _try in range(2):
            if self._address(track_id, mp3) is None:
                return None
            with self._lock:
                work = self._files.get((track_id, mp3))
            try:
                path = work.result(timeout=self._WAIT_S) if work else ""
            except Exception as e:  # noqa: BLE001 - a piece that didn't come: once more, then the queue goes on
                logger.warning("couldn't put tidal song %s together: %s", track_id, e)
                path = ""
            if path and os.path.isfile(path):
                return make_response(self._serve_file(path))    # it says some things as (json, 503)
            self._forget(track_id, mp3)
        return None
