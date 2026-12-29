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
FIND_S, DOWNLOAD_S = 20.0, 1800.0
MOST = 30                       # results of one plugin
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


def _taken(plugin: Mapping[str, Any], folder: Path, said: Any) -> Path:
    """the one song it put there, whatever it calls it"""
    inside = [p for p in folder.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix.lower() in SONGS]
    name = said.get("file") if isinstance(said, Mapping) else said
    if isinstance(name, str) and name:
        # by comparing with what is there, so no name can lead out of the folder
        inside = [p for p in inside if p.name == Path(name).name] or inside
    inside = [p for p in inside if p.stat().st_size > 0]
    if len(inside) != 1:
        raise host.Broken(f"{plugin['manifest']['name']} left {len(inside) or 'no'} songs in the folder, not one")
    return inside[0]


class PluginDownloadPlugin(DownloadSourcePlugin):
    def __init__(self) -> None:
        self._engine = None
        self._at_work: Dict[str, str] = {}      # download id -> the plugin that works on it

    def set_engine(self, engine: Any) -> None:
        self._engine = engine

    def is_configured(self) -> bool:
        try:
            return not host.safe_mode() and bool(store.that_can(_db(), "downloads"))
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


__all__ = ["PluginDownloadPlugin", "candidate", "NAME"]
