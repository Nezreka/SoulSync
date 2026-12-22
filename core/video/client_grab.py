"""Hand a chosen torrent/usenet release off to the SHARED download client.

MUSIC-SAFE: imports and CALLS the shared ``core.torrent_clients`` / ``core.usenet_clients``
adapters (same config the music side uses) — never edits them. The adapter methods are async;
we run them on a private event loop so the sync grab handler + monitor can call in. Returns a
small result carrying the client's tracking id (qBittorrent info-hash / SAB nzo_id), which the
video monitor polls for progress + completion.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("video.client_grab")


def _run(coro):
    """Run an async adapter call from sync code on a throwaway loop (no running loop here)."""
    return asyncio.run(coro)


def _torrent_category(client_id: Optional[str] = None) -> str:
    """the category of the client instance a grab goes to (#2336), else the
    default client's"""
    if client_id:
        from core.torrent_clients import get_client_profile
        own = str((get_client_profile(client_id) or {}).get("category") or "").strip()
        if own:
            return own
    from core.settings import config_manager
    return str(config_manager.get("torrent_client.category", "") or "soulsync")


def _usenet_category(client_id: Optional[str] = None) -> str:
    if client_id:
        from core.usenet_clients import get_client_profile
        own = str((get_client_profile(client_id) or {}).get("category") or "").strip()
        if own:
            return own
    from core.settings import config_manager
    return str(config_manager.get("usenet_client.category", "") or "soulsync")


def grab_torrent(url_or_magnet: str, *, save_path: Optional[str] = None,
                 fallback_magnet: Optional[str] = None, category: Optional[str] = None,
                 client_id: Optional[str] = None, refuse_unsafe: bool = False) -> dict:
    """Add a magnet/.torrent URL to the chosen (or global default) torrent client.
    Returns ``{ok, ref, client_id}`` (ref = the info-hash to poll) or ``{ok: False, error}``.

    ``refuse_unsafe`` (#2502): a .torrent holding a program or a shortcut is
    refused before it reaches the client: ``{ok: False, error, unsafe: True}``.
    a magnet has no file list yet, so it goes through (the importer still
    only ever takes a video)."""
    from core.torrent_clients import get_adapter_for_client
    adapter = get_adapter_for_client(client_id)
    if adapter is None or not adapter.is_configured():
        return {"ok": False, "error": "No torrent client configured — set it on Settings → Downloads."}
    from core.torrent_clients.base import ReleaseRejected

    def verify(names):
        from core.video.download_rules import judge
        why = judge(names)
        return (False, why) if why else (True, None)
    try:
        from core.torrent_clients.base import add_torrent_smart
        # a video library's own category / label (#2029), else the client's
        ref = _run(add_torrent_smart(adapter, url_or_magnet, category=category or _torrent_category(client_id),
                                     save_path=save_path, fallback_magnet=fallback_magnet,
                                     verify_files=verify if refuse_unsafe else None))
    except ReleaseRejected as rejected:
        logger.warning("torrent refused before the client: %s", rejected.reason)
        return {"ok": False, "error": rejected.reason, "unsafe": True}
    except Exception as e:   # noqa: BLE001 - surface the client error to the grab handler
        logger.warning("torrent add failed: %s", e, exc_info=True)
        return {"ok": False, "error": "Torrent client: " + str(e)}
    if not ref:
        return {"ok": False, "error": "The torrent client didn't accept the release."}
    from core.torrent_clients.base import AdoptedRef
    if isinstance(ref, AdoptedRef):
        # the client already had it: its files were there before this grab
        # and are never ours to delete (a slow or stalled one is let go
        # without them)
        remember_adopted(str(ref))
    out = {"ok": True, "ref": str(ref), "client_id": client_id or "default"}
    if isinstance(ref, AdoptedRef):
        out["adopted"] = True
    return out


ADOPTED_KEY = "video_adopted_torrent_refs"


def remember_adopted(ref: str) -> None:
    try:
        import json

        import api.video as video_api
        db = getattr(video_api, "_video_db", None)
        if db is None:
            return   # no server database open; removal keeps files when it can't tell anyway
        refs = [r for r in json.loads(db.get_setting(ADOPTED_KEY) or "[]") if r != ref]
        db.set_setting(ADOPTED_KEY, json.dumps((refs + [ref])[-500:]))
    except Exception:   # noqa: BLE001 - bookkeeping never fails a grab
        logger.debug("could not note an adopted torrent", exc_info=True)


def was_adopted(db, ref: Any) -> bool:
    """the grab picked up a torrent the client already had"""
    if not ref:
        return False
    try:
        import json
        return str(ref) in json.loads(db.get_setting(ADOPTED_KEY) or "[]")
    except Exception:   # noqa: BLE001 - unknown: treat as adopted, keep the files
        return True


def grab_usenet(url_or_nzb: Any, *, save_path: Optional[str] = None,
                category: Optional[str] = None, client_id: Optional[str] = None) -> dict:
    """Add an NZB (URL or bytes) to the chosen (or global default) usenet client.
    Returns ``{ok, ref, client_id}`` (ref = the nzo_id/NZBID to poll) or ``{ok: False, error}``."""
    from core.usenet_clients import get_adapter_for_client
    adapter = get_adapter_for_client(client_id)
    if adapter is None or not adapter.is_configured():
        return {"ok": False, "error": "No usenet client configured — set it on Settings → Downloads."}
    from core.usenet_clients.nzb_fetch import NzbFetchError
    try:
        ref = _run(adapter.add_nzb(url_or_nzb, category=category or _usenet_category(client_id),
                                   save_path=save_path))
    except NzbFetchError as e:
        # #2030: the nzb never reached the client
        return {"ok": False, "error": "Usenet grab failed: " + str(e)}
    except Exception as e:   # noqa: BLE001
        logger.warning("usenet add failed: %s", e, exc_info=True)
        return {"ok": False, "error": "Usenet client: " + str(e)}
    if not ref:
        return {"ok": False, "error": "The usenet client didn't accept the NZB."}
    return {"ok": True, "ref": str(ref), "client_id": client_id or "default"}


def _refuse_unsafe() -> bool:
    """the video downloads setting (#2502), on unless switched off"""
    try:
        from api.video import get_video_db
        from core.video.download_config import load
        return bool(load(get_video_db()).get("block_unsafe_files", True))
    except Exception:   # noqa: BLE001 - unreadable: the safe default
        return True


def grab(source: str, url: Any, *, save_path: Optional[str] = None,
         fallback_magnet: Optional[str] = None, category: Optional[str] = None,
         client_id: Optional[str] = None, refuse_unsafe: Optional[bool] = None) -> dict:
    """Dispatch a grab by source (torrent | usenet)."""
    extra: dict[str, Any] = {}
    if category:
        extra["category"] = category
    if client_id:
        extra["client_id"] = client_id
    if str(source).lower() == "torrent":
        # None: the setting; a caller says False for a release on the ignore list
        return grab_torrent(url, save_path=save_path, fallback_magnet=fallback_magnet,
                            refuse_unsafe=_refuse_unsafe() if refuse_unsafe is None else refuse_unsafe,
                            **extra)
    if str(source).lower() == "usenet":
        return grab_usenet(url, save_path=save_path, **extra)
    return {"ok": False, "error": "Unsupported source %r" % source}


def remove(source: str, ref: Any, *, delete_files: bool = True,
           client_id: Optional[str] = None) -> bool:
    """Take one job out of the torrent/usenet client that owns it. A torrent
    the client already had before SoulSync grabbed it (adopted) never loses
    its files here, whoever asks: the slow rule, a stall, Delete Title or the
    Downloads page."""
    source = str(source or "").lower()
    if source == "friend":
        from core.friends.copies_in import cancel
        return cancel(ref) if ref else False
    if not ref or source not in ("torrent", "usenet"):
        return False
    if delete_files and source == "torrent":
        try:
            # the handle the server already opened, never a new one: with
            # none there's no telling, so the files stay
            import api.video as video_api
            db = getattr(video_api, "_video_db", None)
            if db is None or was_adopted(db, ref):
                delete_files = False
        except Exception:  # noqa: BLE001 - can't tell: keep the files
            delete_files = False
    try:
        if source == "torrent":
            from core.torrent_clients import get_adapter_for_client
        else:
            from core.usenet_clients import get_adapter_for_client
        adapter = get_adapter_for_client(client_id)
        if adapter is None or not adapter.is_configured():
            return False
        return bool(_run(adapter.remove(str(ref), delete_files=delete_files)))
    except Exception as e:  # noqa: BLE001 - leaving the job behind is the old behaviour
        logger.warning("%s remove of %s failed: %s", source, ref, e)
        return False
