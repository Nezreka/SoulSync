"""Automation handlers for the Games pillar (§4 Automations).

Registers clean, overlap-guarded handlers mirroring the video/audiobook
automation idiom:
- ``games_process_wishlist``  — drain monitored wishlisted games
- ``games_clean_wishlist``    — prune fulfilled/owned wishlist entries
- ``games_seeding_sweep``     — release completed game torrents meeting seed goals
- ``games_scan_watchlist``    — match series/dev/publisher/scene/DAT watches
- ``games_backup_saves``      — scheduled server-side SRAM backup pass
- ``games_audit_health``      — hash-drift + missing-BIOS health audit
- ``games_sync_dats``         — refresh the No-Intro / Redump catalogs
"""

from __future__ import annotations

import threading
from typing import Any, Dict

from core.automation.deps import AutomationDeps
from core.sides import lazy_module

game_events = lazy_module("core.games.events")   # loaded when a games job runs (#2783)
from utils.logging_config import get_logger

logger = get_logger("automation.games")

_locks: dict[str, threading.Lock] = {
    "wishlist": threading.Lock(),
    "wishlist_cleanup": threading.Lock(),
    "seeding": threading.Lock(),
    "downloads_cleanup": threading.Lock(),
    "watchlist": threading.Lock(),
    "saves": threading.Lock(),
    "health": threading.Lock(),
    "dats": threading.Lock(),
}
_running: dict[str, bool] = {k: False for k in _locks}


def is_running(kind: str) -> bool:
    return bool(_running.get(kind, False))


def _get_library():
    from api.games import get_games_library

    return get_games_library()


def auto_games_process_wishlist(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    automation_id = config.get("_automation_id")
    with _locks["wishlist"]:
        if _running["wishlist"]:
            return {"status": "completed", "skipped": "already_running", "_manages_own_progress": True}
        _running["wishlist"] = True
    try:
        lib = _get_library()
        if not lib.setup_state().get("ready"):
            deps.update_progress(
                automation_id, status="finished", progress=100, phase="Skipped",
                log_line="Games setup not complete — skipping wishlist drain", log_type="info",
            )
            return {"status": "completed", "skipped": "setup_incomplete", "_manages_own_progress": True}
        deps.update_progress(
            automation_id, phase="Searching games wishlist…", progress=15,
            log_line="Searching Prowlarr and Soulseek for monitored wishlisted games", log_type="info",
        )
        res = lib.process_wishlist(system=config.get("system") or None)
        if res.get("grabbed"):
            from core.games.download_monitor import ensure_started

            ensure_started()
        deps.update_progress(
            automation_id, status="finished", progress=100, phase="Complete",
            log_line=(
                f"Checked {res['checked']} game(s): {res['grabbed']} grabbed, "
                f"{res['not_found']} not found, {res['fulfilled']} already owned"
            ),
            log_type="success" if res.get("grabbed") else "info",
        )
        game_events.publish("games_wishlist_processed", {
            k: res.get(k, 0) for k in ("checked", "grabbed", "not_found", "fulfilled")
        })
        return {"status": "completed", **res, "_manages_own_progress": True}
    finally:
        with _locks["wishlist"]:
            _running["wishlist"] = False


def auto_games_clean_wishlist(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    automation_id = config.get("_automation_id")
    with _locks["wishlist_cleanup"]:
        if _running["wishlist_cleanup"]:
            return {"status": "completed", "skipped": "already_running", "_manages_own_progress": True}
        _running["wishlist_cleanup"] = True
    try:
        lib = _get_library()
        deps.update_progress(
            automation_id, phase="Cleaning up games wishlist…", progress=20,
            log_line="Pruning fulfilled and owned games from the wishlist", log_type="info",
        )
        res = lib.cleanup_wishlist(
            system=config.get("system") or None,
            remove_not_found=bool(config.get("remove_not_found", False)),
            max_not_found_days=int(config.get("max_not_found_days") or 30),
        )
        deps.update_progress(
            automation_id, status="finished", progress=100, phase="Complete",
            log_line=(
                f"Checked {res['checked']} game(s): removed {res['removed_owned']} owned/fulfilled"
                + (f", {res['removed_stale']} stale" if res.get("removed_stale") else "")
            ),
            log_type="success" if res.get("removed") else "info",
        )
        return {"status": "completed", **res, "_manages_own_progress": True}
    finally:
        with _locks["wishlist_cleanup"]:
            _running["wishlist_cleanup"] = False


def auto_games_seeding_sweep(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    automation_id = config.get("_automation_id")
    with _locks["seeding"]:
        if _running["seeding"]:
            return {"status": "completed", "skipped": "already_running", "_manages_own_progress": True}
        _running["seeding"] = True
    try:
        deps.update_progress(
            automation_id, phase="Checking seeding game torrents…", progress=15,
            log_line="Judging completed game grabs against seed goals", log_type="info",
        )
        res = _get_library().sweep_seeding()
        deps.update_progress(
            automation_id, status="finished", progress=100, phase="Complete",
            log_line=(
                f"{res['checked']} torrent(s) checked: {res['released']} released, "
                f"{res['seeding']} still seeding"
            ),
            log_type="success" if res.get("released") else "info",
        )
        return {"status": "completed", **res, "_manages_own_progress": True}
    finally:
        with _locks["seeding"]:
            _running["seeding"] = False


def auto_games_clean_downloads(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    """finished game downloads older than N days leave the Downloads list"""
    automation_id = config.get("_automation_id")
    with _locks["downloads_cleanup"]:
        if _running["downloads_cleanup"]:
            return {"status": "completed", "skipped": "already_running", "_manages_own_progress": True}
        _running["downloads_cleanup"] = True
    try:
        try:
            days = max(0, int(config.get("older_than_days", 7)))
        except (TypeError, ValueError):
            days = 7
        res = _get_library().db.clean_finished_downloads(days)
        n = res["removed"] + res["hidden"]
        deps.update_progress(
            automation_id, status="finished", progress=100, phase="Complete",
            log_line=(
                f"cleared {n} finished download(s) older than {days} day(s)"
                if n else f"nothing finished more than {days} day(s) ago"
            ),
            log_type="success" if n else "info",
        )
        return {"status": "completed", **res, "_manages_own_progress": True}
    finally:
        with _locks["downloads_cleanup"]:
            _running["downloads_cleanup"] = False


def auto_games_scan_watchlist(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    automation_id = config.get("_automation_id")
    with _locks["watchlist"]:
        if _running["watchlist"]:
            return {"status": "completed", "skipped": "already_running", "_manages_own_progress": True}
        _running["watchlist"] = True
    try:
        deps.update_progress(
            automation_id, phase="Scanning games watchlist…", progress=20,
            log_line="Matching followed series, studios, scene and DAT watches", log_type="info",
        )
        res = _get_library().scan_watchlist(system=config.get("system") or None)
        deps.update_progress(
            automation_id, status="finished", progress=100, phase="Complete",
            log_line=(
                f"Checked {res['watches_checked']} watch(es): "
                f"{res['matches_found']} match(es), {res['wishlisted_new']} wishlisted"
            ),
            log_type="success" if res.get("wishlisted_new") else "info",
        )
        game_events.publish("games_watchlist_scan_completed", {
            k: res.get(k, 0) for k in ("watches_checked", "matches_found", "wishlisted_new")
        })
        return {"status": "completed", **res, "_manages_own_progress": True}
    finally:
        with _locks["watchlist"]:
            _running["watchlist"] = False


def auto_games_backup_saves(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    automation_id = config.get("_automation_id")
    with _locks["saves"]:
        if _running["saves"]:
            return {"status": "completed", "skipped": "already_running", "_manages_own_progress": True}
        _running["saves"] = True
    try:
        deps.update_progress(
            automation_id, phase="Backing up game saves…", progress=20,
            log_line="Creating scheduled server-side SRAM backups", log_type="info",
        )
        res = _get_library().backup_all_saves(reason="scheduled")
        deps.update_progress(
            automation_id, status="finished", progress=100, phase="Complete",
            log_line=f"Backed up {res.get('backed_up', 0)} save file(s)",
            log_type="success" if res.get("backed_up") else "info",
        )
        game_events.publish("games_save_backed_up", {"backed_up": res.get("backed_up", 0)})
        return {"status": "completed", **res, "_manages_own_progress": True}
    finally:
        with _locks["saves"]:
            _running["saves"] = False


def auto_games_sync_dats(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    """refresh the DAT catalogs (No-Intro, Redump) a console at a time: new
    dumps and fixed entries arrive, the way the manual Sync does it. one
    console failing never stops the rest"""
    automation_id = config.get("_automation_id")
    with _locks["dats"]:
        if _running["dats"]:
            return {"status": "completed", "skipped": "already_running", "_manages_own_progress": True}
        _running["dats"] = True
    try:
        from core.games.systems import SYSTEM_SPECS

        lib = _get_library()
        only = str(config.get("system") or "").strip().lower()
        systems = [s.code for s in SYSTEM_SPECS if not only or s.code == only]
        if not systems:
            deps.update_progress(automation_id, status="finished", progress=100, phase="Skipped",
                                 log_line=f"no supported console called {only!r}", log_type="warning")
            return {"status": "completed", "skipped": "unknown_system", "_manages_own_progress": True}
        force = bool(config.get("refresh", True))
        done, failed = 0, []
        for i, code in enumerate(systems):
            deps.update_progress(automation_id, status="running",
                                 progress=int(100 * i / len(systems)), phase=f"Syncing {code}")
            try:
                lib.ensure_system_dat(code, force=force)
                done += 1
            except Exception as exc:  # noqa: BLE001 - said, and the next console goes on
                logger.warning("DAT sync for %s failed: %s", code, exc)
                failed.append(code)
        deps.update_progress(
            automation_id, status="finished", progress=100, phase="Complete",
            log_line=f"synced {done} catalog(s)" + (f", failed: {', '.join(failed)}" if failed else ""),
            log_type="warning" if failed else "success",
        )
        return {"status": "completed", "synced": done, "failed": failed, "_manages_own_progress": True}
    finally:
        with _locks["dats"]:
            _running["dats"] = False


def auto_games_audit_health(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    automation_id = config.get("_automation_id")
    with _locks["health"]:
        if _running["health"]:
            return {"status": "completed", "skipped": "already_running", "_manages_own_progress": True}
        _running["health"] = True
    try:
        lib = _get_library()
        deps.update_progress(
            automation_id, phase="Auditing games library health…", progress=20,
            log_line="Checking ROM hash integrity and required BIOS files", log_type="info",
        )
        audit = lib.audit_library(verify_hashes=True)
        bios = lib.bios_checklist()
        missing_bios = sum(1 for row in bios.get("systems", []) if row.get("status") in ("missing", "present_but_wrong"))
        drift = len(audit.get("hash_drift", []))
        deps.update_progress(
            automation_id, status="finished", progress=100, phase="Complete",
            log_line=f"Audit complete: {drift} hash drift issue(s), {missing_bios} system(s) missing BIOS",
            log_type="warning" if (drift or missing_bios) else "success",
        )
        return {
            "status": "completed",
            "hash_drift": drift,
            "missing_bios_systems": missing_bios,
            "_manages_own_progress": True,
        }
    finally:
        with _locks["health"]:
            _running["health"] = False
