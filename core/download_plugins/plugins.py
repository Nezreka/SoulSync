"""plugins as one download source for music.

every plugin that may download is asked, and what they find stands next to each
other like the results of any source. a plugin puts the file into an empty
folder of its own, and only what's really a song in there is taken over.
"""

from __future__ import annotations

import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote, unquote

from core.async_utils import run_blocking
from core.download_plugins.base import DownloadSourcePlugin
from core.download_plugins.types import AlbumResult, DownloadStatus, TrackResult
from core.plugins import host, store
from core.plugins.places import _text
from utils.logging_config import get_logger

logger = get_logger("plugins.downloads")

NAME = "plugin"
FIND_S, DOWNLOAD_S, ALBUM_S = 20.0, 1800.0, 4 * 3600.0
MOST = 30                       # results of one plugin
ALBUM_SONGS = 500               # songs it may leave for one album
SONGS = {".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".aif", ".aiff", ".alac", ".ape", ".wv"}


def _db() -> Any:
    from database.music_database import get_database
    return get_database()


def _number(raw: Any) -> int:
    return int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) and 0 <= raw < 2 ** 53 else 0


def candidate(plugin: Mapping[str, Any], raw: Any) -> Optional[TrackResult]:
    """what a plugin found, in the shape every search result has"""
    from core.quality.model import AudioQuality
    if not isinstance(raw, Mapping) or not isinstance(raw.get("id"), (str, int)) or not str(raw["id"]).strip():
        return None
    key, title, artist = str(raw["id"]), _text(raw.get("title")), _text(raw.get("artist"))
    if len(key) > 1000 or not title or not artist:
        return None
    fmt = _text(raw.get("format"), 10).lower().lstrip(".") or "unknown"
    kbps = _number(raw.get("bitrate")) or None
    out = TrackResult(
        username=NAME, filename=f"{plugin['id']}:{quote(key, safe='')}||{artist} - {title}", size=_number(raw.get("size")),
        bitrate=kbps, duration=_number(raw.get("duration_ms")) or None, quality=fmt, free_upload_slots=999,
        upload_speed=999999, queue_length=0, artist=artist, title=title, album=_text(raw.get("album")) or None,
        track_number=_number(raw.get("track")) or None)
    out._source_metadata = {"source": NAME, "track_id": f"{plugin['id']}:{key}", "isrc": _text(raw.get("isrc"), 20) or None,
                            "plugin": plugin["manifest"]["name"]}
    try:
        out.set_quality(AudioQuality(format=fmt, bitrate=kbps, sample_rate=_number(raw.get("sample_rate")) or None,
                                     bit_depth=_number(raw.get("bit_depth")) or None))
    except Exception:  # noqa: BLE001 - the plain fields still say it
        logger.debug("quality of a plugin's song unreadable", exc_info=True)
    return out


def _songs_in(folder: Path) -> List[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix.lower() in SONGS)


def _album_in(plugin: Mapping[str, Any], folder: Path, said: Any) -> List[Tuple[Path, str]]:
    """(the song, its name for the import) of everything it put there. it may say
    which file is which song, otherwise the files' own names and tags do"""
    from core.imports.paths import sanitize_filename
    inside = [p for p in _songs_in(folder) if p.stat().st_size > 0]
    if len(inside) > ALBUM_SONGS:
        raise host.Broken(f"{plugin['manifest']['name']} left {len(inside)} songs for one album")
    told: Dict[str, Mapping[str, Any]] = {}
    for one in said if isinstance(said, list) else []:
        if isinstance(one, Mapping) and isinstance(one.get("file"), str):
            told[one["file"].replace("\\", "/")] = one
    out = []
    for p in inside:
        where = p.relative_to(folder).as_posix()
        one = told.get(where) or told.get(p.name) or {}
        title, track, disc = _text(one.get("title")), _number(one.get("track")), _number(one.get("disc"))
        name = f"{track:02d} - {title}" if title and track else title or p.stem
        name = (sanitize_filename(name)[:180] or "song") + p.suffix.lower()
        out.append((p, f"Disc {disc}/{name}" if disc > 1 else name))
    return out


def take_albums() -> List[Dict[str, Any]]:
    """the plugins that fetch whole albums"""
    try:
        return [] if host.safe_mode() else store.that_can(_db(), "albums")
    except Exception:  # noqa: BLE001 - before the tables exist
        return []


def _taken(plugin: Mapping[str, Any], folder: Path, said: Any) -> Path:
    """the one song it put there, whatever it calls it"""
    inside = _songs_in(folder)
    name = said.get("file") if isinstance(said, Mapping) else said
    if isinstance(name, str) and name:
        # by comparing with what is there, so no name can lead out of the folder
        inside = [p for p in inside if p.name == Path(name).name] or inside
    inside = [p for p in inside if p.stat().st_size > 0]
    if len(inside) != 1:
        raise host.Broken(f"{plugin['manifest']['name']} left {len(inside) or 'no'} songs in the folder, not one")
    return inside[0]


def _number_in(raw: Any) -> Optional[int]:
    return int(str(raw)) if str(raw or "").isdigit() else None


def _wanted(track: Any) -> Optional[Dict[str, Any]]:
    """a song of the album, as a plugin gets to see it"""
    if not isinstance(track, Mapping) or not _text(track.get("name")):
        return None
    who = [_text(a.get("name") if isinstance(a, Mapping) else a) for a in track.get("artists") or []]
    return {"title": _text(track.get("name")), "artist": ", ".join(w for w in who if w),
            "track": _number(track.get("track_number")), "disc": _number(track.get("disc_number")) or 1,
            "duration_ms": _number(track.get("duration_ms"))}


def _into(took: List[Tuple[Path, str]], staging: Path) -> List[str]:
    """over into the folder the album is put together in, never over another file"""
    out = []
    for path, name in took:
        to = staging / name
        to.parent.mkdir(parents=True, exist_ok=True)
        n = 1
        while to.exists():
            n += 1
            to = staging / Path(name).with_stem(f"{Path(name).stem} ({n})")
        shutil.move(str(path), str(to))
        out.append(str(to))
    return out


class PluginDownloadPlugin(DownloadSourcePlugin):
    def __init__(self) -> None:
        self._engine = None
        self._at_work: Dict[str, str] = {}      # download id -> the plugin that works on it

    def set_engine(self, engine: Any) -> None:
        self._engine = engine

    def is_configured(self) -> bool:
        try:
            return not host.safe_mode() and bool(store.that_can(_db(), "downloads") or take_albums())
        except Exception:  # noqa: BLE001 - before the tables exist
            return False

    async def check_connection(self) -> bool:
        return self.is_configured()

    # ── search ──────────────────────────────────────────────────────────

    async def search(self, query: str, timeout: Optional[int] = None,
                     progress_callback=None) -> Tuple[List[TrackResult], List[AlbumResult]]:
        from core.downloads.track_hint import current_track_hint
        try:
            return await run_blocking(self._search, query, dict(current_track_hint() or {})), []
        except Exception:  # noqa: BLE001 - one source's trouble never ends a search
            logger.exception("plugin search failed")
            return [], []

    @staticmethod
    def _search(query: str, hint: Dict[str, Any]) -> List[TrackResult]:
        db = _db()
        them = [] if host.safe_mode() else store.that_can(db, "downloads")
        song = {"words": str(query)[:300], "title": _text(hint.get("title")), "artist": _text(hint.get("artist")),
                "album": _text(hint.get("album")), "duration_ms": _number(hint.get("duration_ms"))}
        found: Dict[str, List[TrackResult]] = {}

        def ask(plugin: Dict[str, Any]) -> None:
            def check(raw: Any) -> List[TrackResult]:
                if raw is not None and not isinstance(raw, list):
                    raise host.Broken("find() has to answer a list")
                return [c for c in (candidate(plugin, one) for one in (raw or [])[:MOST]) if c]
            try:
                found[plugin["id"]] = host.call(db, plugin, "find", [song], profile=0, seconds=FIND_S, check=check)
            except (host.Stopped, host.Broken) as exc:
                logger.info("%s found nothing: %s", plugin["manifest"]["name"], exc)
        threads = [threading.Thread(target=ask, args=(p,), daemon=True, name="plugin-find") for p in them]
        for t in threads:
            t.start()
        for t in threads:
            t.join(FIND_S + host.START_S)
        return [c for p in them for c in found.get(p["id"], [])]

    # ── download ────────────────────────────────────────────────────────

    async def download(self, username: str, filename: str, file_size: int = 0) -> Optional[str]:
        head, _, words = filename.partition("||")
        ident, _, key = head.partition(":")
        if not ident or not key:
            logger.error("not a plugin's song: %s", filename)
            return None
        if self._engine is None:
            raise RuntimeError("the plugin source has no engine, a download can't start")
        return self._engine.worker.dispatch(
            source_name=NAME, target_id=(ident, unquote(key)), display_name=words, original_filename=filename,
            impl_callable=self._download_sync, extra_record_fields={"track_id": head, "display_name": words,
                                                                    "size": int(file_size or 0)})

    def _download_sync(self, download_id: str, target: Tuple[str, str], display_name: str) -> Optional[str]:
        db = _db()
        plugin = next((p for p in store.that_can(db, "downloads") if p["id"] == target[0]), None)
        if plugin is None:
            raise RuntimeError("That plugin is switched off")
        folder = store.data_folder(plugin["id"]) / ".songs" / uuid.uuid4().hex
        folder.mkdir(parents=True)
        done = threading.Event()
        watch = threading.Thread(target=self._watch, args=(download_id, folder, done), daemon=True, name="plugin-size")
        watch.start()
        artist, _, title = display_name.partition(" - ")
        try:
            self._at_work[download_id] = plugin["id"]
            path = host.call(db, plugin, "download", [{"id": target[1], "title": title, "artist": artist}, str(folder)],
                             profile=0, seconds=DOWNLOAD_S, lane=host.LONG,
                             check=lambda said: _taken(plugin, folder, said))
            if self._cancelled(download_id):
                raise RuntimeError("Cancelled")
            return self._over(path, display_name)
        except (host.Stopped, host.Broken) as exc:
            raise RuntimeError("Cancelled" if self._cancelled(download_id) else str(exc)) from None
        finally:
            self._at_work.pop(download_id, None)
            done.set()
            shutil.rmtree(folder, ignore_errors=True)

    # ── a whole album ───────────────────────────────────────────────────

    def download_album_to_staging(self, album_name: str, artist_name: str, staging_dir: str, progress_callback=None, *,
                                  expected_tracks=None, release_year=None, still_wanted=None,
                                  **_for_others) -> Dict[str, Any]:
        """the plugins that fetch whole albums are asked one after the other, and
        the first that has it is taken. what it leaves goes through the same
        matching and import as an album from any other source"""
        songs = [s for s in (_wanted(one) for one in expected_tracks or []) if s]
        album = {"title": album_name, "artist": artist_name, "year": _number_in(release_year), "songs": songs}
        why = "No plugin has this album"

        def tell(state: str, **more: Any) -> None:
            if progress_callback:
                progress_callback({"state": state, **more})
        db = _db()
        for plugin in take_albums():
            name = plugin["manifest"]["name"]
            tell("searching", query=f"{artist_name} {album_name}", release=name)
            folder = store.data_folder(plugin["id"]) / ".songs" / uuid.uuid4().hex
            folder.mkdir(parents=True)
            done, stopped = threading.Event(), threading.Event()
            watch = threading.Thread(target=self._watch_album, daemon=True, name="plugin-album",
                                     args=(plugin, folder, len(songs), done, stopped, still_wanted, tell))
            watch.start()
            try:
                took = host.call(db, plugin, "album", [album, str(folder)], profile=0, seconds=ALBUM_S, lane=host.LONG,
                                 check=lambda said, p=plugin, f=folder: _album_in(p, f, said))
                if stopped.is_set():
                    break
                if not took:
                    logger.info("%s doesn't have %s by %s", name, album_name, artist_name)
                    continue
                files = _into(took, Path(staging_dir))
                tell("staged", count=len(files))
                return {"success": True, "files": files, "error": None, "fallback": False,
                        "partial": len(files) < len(songs), "expected_count": len(songs) or len(files),
                        "completed_count": len(files)}
            except (host.Stopped, host.Broken) as exc:
                if stopped.is_set():
                    break
                why = str(exc)
                logger.info("%s didn't bring %s by %s: %s", name, album_name, artist_name, exc)
            finally:
                done.set()
                watch.join(5)
                shutil.rmtree(folder, ignore_errors=True)
        return {"success": False, "files": [], "fallback": True, "partial": False, "error": why}

    @staticmethod
    def _watch_album(plugin: Mapping[str, Any], folder: Path, many: int, done: threading.Event, stopped: threading.Event,
                     still_wanted: Any, tell: Any) -> None:
        """how many songs are there, and an end when somebody cancelled it"""
        name, last = plugin["manifest"]["name"], -1
        while not done.wait(1.0):
            if still_wanted is not None and not still_wanted():
                stopped.set()
                host.stop(plugin["id"], host.LONG)
                return
            try:
                there = len(_songs_in(folder))
            except OSError:
                continue
            if there and there != last:
                last = there
                tell("downloading", release=name, count=many or there, downloaded=max(0, there - 1),
                     **({"progress": round(min(99.0, (there - 1) * 100 / many), 1)} if many else {}))

    @staticmethod
    def _over(path: Path, display_name: str) -> str:
        """into the folder every download of this server lands in"""
        from core.imports.paths import sanitize_filename
        from core.settings import config_manager
        into = Path(str(config_manager.get("soulseek.download_path", "./downloads") or "./downloads"))
        into.mkdir(parents=True, exist_ok=True)
        name = sanitize_filename(display_name)[:180] or "song"
        to = into / f"{name}{path.suffix.lower()}"
        n = 1
        while to.exists():
            n += 1
            to = into / f"{name} ({n}){path.suffix.lower()}"
        shutil.move(str(path), str(to))
        return str(to)

    def _cancelled(self, download_id: str) -> bool:
        record = self._engine.get_record(NAME, download_id) if self._engine else None
        return record is None or record.get("state") == "Cancelled"

    def _watch(self, download_id: str, folder: Path, done: threading.Event) -> None:
        """a plugin doesn't say how far it is, its folder does"""
        last = 0
        while not done.wait(1.0):
            if self._cancelled(download_id):
                ident = self._at_work.get(download_id)
                if ident:
                    host.stop(ident, host.LONG)
                return
            got = 0
            for where, _, names in os.walk(folder):
                for name in names:
                    try:
                        got += os.path.getsize(os.path.join(where, name))
                    except OSError:
                        continue
            size = int((self._engine.get_record(NAME, download_id) or {}).get("size") or 0)
            changes: Dict[str, Any] = {"transferred": got, "speed": max(0, got - last)}
            if size:
                changes["progress"] = round(min(99.0, got * 100 / size), 1)
            self._engine.update_record(NAME, download_id, changes)
            last = got

    # ── what is going on ────────────────────────────────────────────────

    @staticmethod
    def _status(record: Mapping[str, Any]) -> DownloadStatus:
        return DownloadStatus(
            id=record["id"], filename=record["filename"], username=record["username"], state=record["state"],
            progress=record["progress"], size=record.get("size", 0), transferred=record.get("transferred", 0),
            speed=record.get("speed", 0), time_remaining=record.get("time_remaining"),
            file_path=record.get("file_path"), error=record.get("error"))

    async def get_all_downloads(self) -> List[DownloadStatus]:
        return [self._status(r) for r in self._engine.iter_records_for_source(NAME)] if self._engine else []

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        record = self._engine.get_record(NAME, download_id) if self._engine else None
        return self._status(record) if record else None

    async def cancel_download(self, download_id: str, username: Optional[str] = None, remove: bool = False) -> bool:
        record = self._engine.get_record(NAME, download_id) if self._engine else None
        if record is None:
            return False
        self._engine.update_record(NAME, download_id, {"state": "Cancelled"})
        ident = self._at_work.get(download_id)
        if ident:
            await run_blocking(host.stop, ident, host.LONG)
        if remove:
            self._engine.remove_record(NAME, download_id)
        return True

    async def clear_all_completed_downloads(self) -> bool:
        for record in list(self._engine.iter_records_for_source(NAME)) if self._engine else []:
            if record.get("state") in {"Completed, Succeeded", "Cancelled", "Errored", "Aborted"}:
                self._engine.remove_record(NAME, record["id"])
        return True


__all__ = ["PluginDownloadPlugin", "candidate", "take_albums", "NAME"]
