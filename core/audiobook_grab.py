"""Hand a chosen audiobook release to the shared torrent / usenet client.

MUSIC-SAFE, in the same sense core/video/client_grab.py is: this imports and
CALLS the shared ``core.torrent_clients`` / ``core.usenet_clients`` adapters —
the same clients, the same configuration the music side uses — and never edits
them. Nothing here touches the music download batches, the music worker pool, or
the music wishlist.

The adapters are async; Flask's handlers and the wishlist worker are not, so the
call runs on a throwaway loop. Returns the client's own tracking id (a
qBittorrent info-hash, a SABnzbd nzo_id) which the audiobook download monitor
polls for progress.

Downloads land in the audiobook download directory rather than the music one, so
a half-finished book never appears under a music root where the library scanner
would find it and file chapter files as an album.

Disk space is checked against the SAME floor the music side uses — the
"Minimum free disk space (GB)" setting — because it is usually the same disk,
and an audiobook is large enough to be the thing that fills it.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("audiobook_grab")


def _run(coro):
    """Run one async adapter call from sync code on a throwaway loop."""
    return asyncio.run(coro)


def _category(kind: str) -> str:
    """Downloader category for audiobook grabs.

    Its own category, defaulting to "audiobooks", so a user can route them to a
    different folder in qBittorrent/SAB and so a completed book is never
    mistaken for a music release by anything watching the music category.
    """
    from core.settings import config_manager
    configured = config_manager.get(f"audiobooks.{kind}_category", "") or ""
    return str(configured) or "audiobooks"


def audiobook_download_path() -> Optional[str]:
    """The save path to hand the download client.

    Returns the per-library torrent save path override when configured under
    Library Downloads (``download_routing.libraries.audiobooks.torrent_save_path``),
    otherwise None so the client's own (per-category) download path applies.
    """
    own = str(_routing().get("torrent_save_path") or "").strip()
    return own or None


def has_room() -> tuple:
    """(ok, free_gb, floor_gb) for the folder audiobooks actually download to.

    That is the universal download folder, so this is the SAME probe, the same
    disk and the same "Minimum free disk space (GB)" setting the music side
    refuses downloads on. Delegated rather than re-derived — measuring an
    audiobook-specific folder was checking a volume nothing downloads to.

    Unknown always passes: a probe that fails must never wedge downloads.
    """
    from core.disk_guard import music_has_room

    return music_has_room()


def _routing() -> Dict[str, Any]:
    """The audiobooks library's download routing (Settings > Downloads, per
    library, #2336). Read from the setting itself: audiobooks stay out of the
    music download modules (core.downloads.routing writes the same key)."""
    from core.settings import config_manager
    try:
        table = config_manager.get("download_routing.libraries", {}) or {}
        own = table.get("audiobooks") if isinstance(table, dict) else None
    except Exception:                                       # noqa: BLE001 - the default client
        own = None
    return own if isinstance(own, dict) else {}


def routed_client(side: str) -> Optional[str]:
    """The download client instance audiobooks are routed to, or None for the
    default client."""
    cid = _routing().get(f"{side}_client_id")
    if not cid:
        from core.settings import config_manager
        try:
            assigned = config_manager.get(f"{side}_client.library_assignments", {}) or {}
            cid = assigned.get("audiobooks") if isinstance(assigned, dict) else None
        except Exception:                                   # noqa: BLE001
            cid = None
    cid = str(cid or "").strip()
    return cid if cid and cid != "default" else None


def _routed_category(side: str) -> str:
    """the audiobooks routing's own category, else the audiobook setting's"""
    own = str(_routing().get(f"{side}_category") or "").strip()
    return own or _category(side)


def grab_torrent(url_or_magnet: str, *, save_path: Optional[str] = None,
                 fallback_magnet: Optional[str] = None) -> Dict[str, Any]:
    """Add a magnet or .torrent URL to the active torrent client.

    Returns ``{ok, ref}`` where ref is the info-hash to poll, or
    ``{ok: False, error}`` with a message meant for the user.

    ``fallback_magnet`` is the same release's magnet carried from the search
    hit. The .torrent URL goes first so it can be fetched server-side, but a URL
    this process cannot reach would be a dead end where the magnet still works.
    """
    from core.torrent_clients import get_adapter_for_client

    instance = routed_client("torrent")
    adapter = get_adapter_for_client(instance)
    if adapter is None or not adapter.is_configured():
        return {"ok": False,
                "error": "No torrent client configured — set one on Settings → Downloads."}
    try:
        from core.torrent_clients.base import add_torrent_smart
        ref = _run(add_torrent_smart(
            adapter, url_or_magnet,
            category=_routed_category("torrent"),
            save_path=save_path,
            fallback_magnet=fallback_magnet,
            adopt_existing=True,
        ))
    except Exception as exc:                                # noqa: BLE001
        logger.warning("Audiobook torrent add failed: %s", exc, exc_info=True)
        return {"ok": False, "error": f"Torrent client: {exc}"}
    if not ref:
        return {"ok": False, "error": "The torrent client didn't accept the release."}
    # Apply client-enforced audiobook share limits when configured (#2415)
    try:
        from core.settings import config_manager
        if str(config_manager.get("audiobooks.seed_mode", "soulsync") or "").strip().lower() == "client":
            ratio = config_manager.get("audiobooks.seed_ratio_goal", 0) or 0
            hours = config_manager.get("audiobooks.seed_time_goal_hours", 0) or 0
            if ratio or hours:
                from core.torrent_clients.share_limits import push_seed_goal
                push_seed_goal(adapter, str(ref), ratio, hours)
    except Exception:                                       # noqa: BLE001 - best-effort
        logger.debug("Could not push audiobook share limits for %s", str(ref)[:8], exc_info=True)
    from core.torrent_clients.base import AdoptedRef
    # the client already had it: tracked from where it is, finished or not
    return {"ok": True, "ref": str(ref), "adopted": isinstance(ref, AdoptedRef),
            "client_instance": instance or ""}


def grab_usenet(url_or_nzb: Any, *, save_path: Optional[str] = None) -> Dict[str, Any]:
    """Add an NZB (URL or bytes) to the active usenet client.

    Returns ``{ok, ref}`` where ref is the nzo_id to poll, or
    ``{ok: False, error}``.
    """
    from core.usenet_clients import get_adapter_for_client
    from core.usenet_clients.nzb_fetch import NzbFetchError

    instance = routed_client("usenet")
    adapter = get_adapter_for_client(instance)
    if adapter is None or not adapter.is_configured():
        return {"ok": False,
                "error": "No usenet client configured — set one on Settings → Downloads."}
    try:
        ref = _run(adapter.add_nzb(
            url_or_nzb, category=_routed_category("usenet"), save_path=save_path,
        ))
    except NzbFetchError as exc:
        # #2030: the nzb never reached the client
        return {"ok": False, "error": f"Usenet grab failed: {exc}"}
    except Exception as exc:                                # noqa: BLE001
        logger.warning("Audiobook usenet add failed: %s", exc, exc_info=True)
        return {"ok": False, "error": f"Usenet client: {exc}"}
    if not ref:
        return {"ok": False, "error": "The usenet client didn't accept the NZB."}
    return {"ok": True, "ref": str(ref), "client_instance": instance or ""}


def grab_release(release: Any, save_path: Optional[str] = None) -> Dict[str, Any]:
    """Send one AudiobookRelease to whichever client its protocol needs.

    Accepts the dataclass or the dict form, so an API handler can pass a payload
    straight back from the client without rebuilding it.

    Torrents prefer the .torrent URL with the magnet as a fallback; usenet has
    no such pair and takes the URL alone.
    """
    ok, free, floor = has_room()
    if not ok:
        return {
            "ok": False,
            "error": (f"Only {free:.1f} GB free on the download disk "
                      f"(minimum {floor:.0f} GB). Free some space or lower the "
                      f"limit on Settings."),
        }

    protocol = str(_field(release, "protocol") or "").lower()
    download_url = _field(release, "download_url")
    magnet = _field(release, "magnet_uri")
    target = save_path if save_path is not None else audiobook_download_path()

    if protocol == "torrent":
        primary = download_url or magnet
        if not primary:
            return {"ok": False, "error": "That release has no download link."}
        return grab_torrent(primary, save_path=target,
                            fallback_magnet=magnet if magnet != primary else None)

    if protocol == "usenet":
        if not download_url:
            return {"ok": False, "error": "That release has no NZB link."}
        return grab_usenet(download_url, save_path=target)

    if protocol == "soulseek":
        return grab_soulseek(release)

    return {"ok": False, "error": f"Unsupported release protocol {protocol!r}."}


def grab_soulseek(release: Any) -> Dict[str, Any]:
    """Start every file in a Soulseek folder as one book.

    A folder is many transfers, so the returned ``download_id`` packs all of
    their ids together. The monitor unpacks it and adds the transfers up; no
    other caller has to know the difference.

    No save_path: slskd downloads into its own configured folder and the
    organizer copies out of there, the same way it does for a torrent whose
    client chose the path.
    """
    from core.audiobook_soulseek import encode_refs, grab as start_folder

    started = start_folder(release)
    if not started.get("ok"):
        return {"ok": False, "error": started.get("error") or "Soulseek refused the folder."}

    refs = started["refs"]
    return {
        "ok": True,
        # A short, stable handle for the row and the download card. The first
        # transfer id is unique to this grab and readable, which a JSON blob
        # standing in as a card id would not be.
        "ref": f"slsk:{refs[0]}",
        # Everything needed to follow and cancel the folder, for the client_id
        # column. Separate from ref because a book is many transfers and only
        # this side has to know that.
        "client_ref": encode_refs(refs, started["username"], started.get("folder", "")),
        "client": "soulseek",
        "files": len(refs),
        "error": "",
    }


def _field(release: Any, name: str) -> Any:
    """Read a field off either the dataclass or its dict form."""
    if isinstance(release, dict):
        return release.get(name)
    return getattr(release, name, None)


def record_grab(db: Any, *, asin: str, ref: str, client_ref: str, release: Dict[str, Any],
                title: str = "", author: str = "", cover_url: str = "",
                book: Optional[Dict[str, Any]] = None, profile_id: Any = None,
                client_instance: str = "") -> None:
    """Write down a grab so the monitor follows it to the library.

    Shared by a normal grab and a clients-tab match, so a matched download is
    tracked exactly like a grabbed one: same records, same monitor, same
    failure handling.

    Two records, deliberately. The audiobook database keeps the history and
    the completeness bookkeeping; the shared runtime state puts the book on the
    existing Downloads page with the existing cards, flagged so
    is_music_batch() keeps the music engine off it.
    """
    if ref:
        from core.audiobook_download_state import register_download

        book_info = book or {}
        series_list = book_info.get("series") or []
        protocol = str(release.get("protocol") or "")
        register_download(
            task_id=ref,
            title=str(book_info.get("title") or title or release.get("title") or ""),
            author=(book_info.get("author_names") or [author])[0],
            series=str((series_list[0] or {}).get("title") or "") if series_list else "",
            artwork_url=str(book_info.get("cover_url") or cover_url or ""),
            protocol=protocol,
            size_bytes=int(release.get("size_bytes") or 0),
            username=str(release.get("indexer") or "") if protocol.lower() == "soulseek" else "",
            release_title=str(release.get("title") or ""),
        )
        db.record_download(
            download_id=ref,
            asin=asin,
            title=str(title or release.get("title") or ""),
            source=protocol,
            client_id=client_ref,
            release_title=str(release.get("title") or ""),
            release_guid=str(release.get("guid") or ""),
            indexer=str(release.get("indexer") or ""),
            author=author,
            bytes_total=int(release.get("size_bytes") or 0),
            book=book,
            client_instance=client_instance,
        )

    if ref:
        from core.audiobook_events import announce, first_author, series_title

        book_info = book or {}
        announce("audiobook_grab_started", owner=profile_id,
                 title=book_info.get("title") or title or release.get("title") or "",
                 author=first_author(book_info, author),
                 series=series_title(book_info),
                 protocol=release.get("protocol") or "",
                 release_title=release.get("title") or "")

    if asin:
        from core.audiobook_database import STATUS_GRABBED
        # Only moves a row that already exists: grabbing something that was
        # never wishlisted must not silently add it.
        db.mark_wishlist_status(asin, STATUS_GRABBED, profile_id=profile_id)

    # Something is now downloading, so start watching for it to finish even if
    # the monitor was asleep at boot.
    try:
        from core.audiobook_download_monitor import ensure_started
        ensure_started(force=True)
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Could not wake the download monitor: %s", exc)
