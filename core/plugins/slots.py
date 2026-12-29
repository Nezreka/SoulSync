"""Declarative native UI slots, search, actions, playlist importer, and
DownloadSourcePlugin bridge for process-isolated user plugins."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from core.plugins import store
from core.plugins.host import BrokenPluginError, PluginError, PluginHost, get_plugin_host
from utils.logging_config import get_logger

logger = get_logger("plugins.slots")

SLOT_CAPABILITY_MAP = {
    "ui.section": "ui.section",
    "ui.page": "ui.page",
    "ui.sidebar": "ui.sidebar",
    "ui.album_group": "ui.album_group",
}


def collect_ui_slot(
    db: Any,
    slot: str,
    *,
    profile_id: str = "default",
    context: Optional[Mapping[str, Any]] = None,
    host: Optional[PluginHost] = None,
) -> List[Dict[str, Any]]:
    """Collect declarative UI sections from all enabled plugins declaring ``slot``."""
    plugin_host = host or get_plugin_host()
    sections: List[Dict[str, Any]] = []
    for plugin in store.list_plugins(db, enabled_only=True):
        pid = plugin["id"]
        manifest = plugin["manifest"]
        if not store.is_capability_active(db, pid, "ui.section"):
            continue
        declared_slots = manifest.get("slots") or []
        if declared_slots and slot not in declared_slots:
            continue
        try:
            resp = plugin_host.invoke(
                db,
                pid,
                "ui.section",
                {"slot": slot, "context": dict(context or {})},
                profile_id=profile_id,
            )
        except (PluginError, BrokenPluginError) as exc:
            logger.debug("Plugin %s ui.section failed for slot %s: %s", pid, slot, exc)
            continue
        for sec in resp.get("sections") or []:
            sections.append({
                "plugin_id": pid,
                "plugin_name": plugin["name"],
                "slot": slot,
                **sec,
            })
    return sections


def search_plugins(
    db: Any,
    query: str,
    *,
    profile_id: str = "default",
    host: Optional[PluginHost] = None,
) -> List[Dict[str, Any]]:
    """Aggregate unified search items from enabled plugins with ``search`` capability."""
    plugin_host = host or get_plugin_host()
    results: List[Dict[str, Any]] = []
    for plugin in store.list_plugins(db, enabled_only=True):
        pid = plugin["id"]
        if not store.is_capability_active(db, pid, "search"):
            continue
        try:
            resp = plugin_host.invoke(db, pid, "search", {"query": query}, profile_id=profile_id)
        except (PluginError, BrokenPluginError):
            continue
        for item in resp.get("items") or []:
            if isinstance(item, Mapping):
                results.append({"plugin_id": pid, "plugin_name": plugin["name"], **item})
    return results


def invoke_plugin_action(
    db: Any,
    plugin_id: str,
    action_name: str,
    payload: Optional[Mapping[str, Any]] = None,
    *,
    profile_id: str = "default",
    host: Optional[PluginHost] = None,
) -> Any:
    if not store.is_capability_active(db, plugin_id, "action"):
        raise PluginError(f"Plugin {plugin_id!r} does not have 'action' enabled")
    plugin_host = host or get_plugin_host()
    return plugin_host.invoke(
        db,
        plugin_id,
        "action",
        {"action_name": action_name, "payload": dict(payload or {})},
        profile_id=profile_id,
    )


def import_playlist_from_plugin(
    db: Any,
    plugin_id: str,
    url: str,
    *,
    profile_id: str = "default",
    host: Optional[PluginHost] = None,
) -> Dict[str, Any]:
    if not store.is_capability_active(db, plugin_id, "playlist_importer"):
        raise PluginError(f"Plugin {plugin_id!r} does not have 'playlist_importer' enabled")
    plugin_host = host or get_plugin_host()
    return plugin_host.invoke(
        db,
        plugin_id,
        "playlist_importer.import",
        {"url": url},
        profile_id=profile_id,
    )


class PluginDownloadSourceBridge:
    """Adapts a process-isolated plugin with ``download_source`` capability to
    SoulSync's canonical ``DownloadSourcePlugin`` Protocol."""

    def __init__(self, db: Any, plugin_id: str, *, host: Optional[PluginHost] = None) -> None:
        self.db = db
        self.plugin_id = plugin_id
        self.host = host or get_plugin_host()
        self._downloads: Dict[str, Any] = {}

    def is_configured(self) -> bool:
        return store.is_capability_active(self.db, self.plugin_id, "download_source")

    async def check_connection(self) -> bool:
        if not self.is_configured():
            return False
        try:
            resp = self.host.invoke(self.db, self.plugin_id, "download_source.health", {})
            return bool(resp.get("ok", True)) if isinstance(resp, Mapping) else bool(resp)
        except (PluginError, BrokenPluginError):
            return False

    async def search(
        self,
        query: str,
        timeout: Optional[int] = None,
        progress_callback=None,
    ):
        from core.download_plugins.types import TrackResult

        if not self.is_configured():
            return [], []
        resp = self.host.invoke(
            self.db,
            self.plugin_id,
            "download_source.search",
            {"query": query},
            timeout=float(timeout) if timeout else None,
        )
        tracks: List[TrackResult] = []
        for idx, cand in enumerate(resp.get("candidates") or []):
            if not isinstance(cand, Mapping):
                continue
            cand_id = str(cand.get("id") or idx)
            title = str(cand.get("title") or "").strip()
            artist = str(cand.get("artist") or "").strip()
            display = f"{artist} - {title}".strip(" -") or title or cand_id
            tracks.append(
                TrackResult(
                    username=f"plugin:{self.plugin_id}",
                    filename=f"{cand_id}||{display}",
                    size=int(cand.get("size") or 0),
                    bitrate=int(cand["bitrate"]) if cand.get("bitrate") is not None else None,
                    duration=int(cand["duration_ms"]) if cand.get("duration_ms") is not None else None,
                    quality=str(cand.get("quality") or "mp3"),
                    free_upload_slots=1,
                    upload_speed=1_000_000,
                    queue_length=0,
                    artist=artist or None,
                    title=title or None,
                    album=str(cand.get("album") or "") or None,
                    _source_metadata=dict(cand),
                )
            )
        if callable(progress_callback):
            progress_callback(len(tracks))
        return tracks, []

    async def download(
        self,
        username: str,
        filename: str,
        file_size: int = 0,
    ) -> Optional[str]:
        from core.download_plugins.types import DownloadStatus

        if not self.is_configured():
            return None
        resp = self.host.invoke(
            self.db,
            self.plugin_id,
            "download_source.download",
            {"username": username, "filename": filename, "file_size": int(file_size)},
        )
        if not isinstance(resp, Mapping) or not resp.get("download_id"):
            return None
        dl_id = str(resp["download_id"])
        self._downloads[dl_id] = DownloadStatus(
            id=dl_id,
            filename=filename,
            username=username or f"plugin:{self.plugin_id}",
            state=str(resp.get("state") or "Completed"),
            progress=float(resp.get("progress", 100.0)),
            size=int(resp.get("size") or file_size or 0),
            transferred=int(resp.get("transferred") or file_size or 0),
            speed=int(resp.get("speed") or 0),
            file_path=resp.get("file_path"),
            error=resp.get("error"),
        )
        return dl_id

    async def get_all_downloads(self):
        return list(self._downloads.values())

    async def get_download_status(self, download_id: str):
        return self._downloads.get(str(download_id))

    async def cancel_download(
        self,
        download_id: str,
        username: Optional[str] = None,
        remove: bool = False,
    ) -> bool:
        dl = self._downloads.get(str(download_id))
        if dl is None:
            return False
        if remove:
            self._downloads.pop(str(download_id), None)
        else:
            dl.state = "Cancelled"
        return True

    async def clear_all_completed_downloads(self) -> bool:
        done = [
            k for k, v in self._downloads.items()
            if str(v.state).lower() in ("completed", "cancelled", "errored")
        ]
        for k in done:
            self._downloads.pop(k, None)
        return True
