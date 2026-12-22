"""Video download SOURCE config — which source(s) to download from.

Video only ever uses three sources: **soulseek / torrent / usenet** (no streaming
APIs — those are music-only). ``download_mode`` is one of those three, or
``hybrid``; in hybrid mode ``hybrid_order`` is the ordered chain of enabled sources
the (later-phase) engine tries in turn.

Pure normalize here (no DB, no network) so it's unit-tested in isolation. Stored in
video.db's ``video_settings`` (``download_mode`` + ``hybrid_order`` JSON). Isolated:
imports only json/typing plus the equally-pure core.downloads.seed_rules and
remove_completed (its client import is lazy), and the
music side never imports it. Keep it that way — importing core.torrent_clients here
instead ran that package's __init__ and dragged in all four client adapters plus the
config manager, 479 modules to normalise a settings dict.
"""

from __future__ import annotations

import json
from typing import Any

from core.downloads import remove_completed, seed_rules

# friend: linked friends' servers (core/friends), searched last unless placed
SOURCES = ("soulseek", "torrent", "usenet", "extto", "friend")
# friends are never the only source
MODES = ("soulseek", "torrent", "usenet", "extto", "hybrid")


def normalize_mode(value: Any) -> str:
    v = str(value or "").strip().lower()
    return v if v in MODES else "soulseek"


def normalize_hybrid_order(value: Any) -> list:
    """Ordered, de-duped list of valid sources; defaults to ['soulseek']. Accepts a
    JSON string (as stored) or a list (as posted)."""
    arr = value
    if isinstance(arr, str):
        try:
            arr = json.loads(arr)
        except (ValueError, TypeError):
            arr = None
    out = []
    if isinstance(arr, list):
        for s in arr:
            s = str(s or "").strip().lower()
            if s in SOURCES and s not in out:
                out.append(s)
    return out or ["soulseek"]


def _norm_ratio(value: Any) -> float:
    try:
        return max(0.0, min(100.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def _norm_hours(value: Any) -> int:
    try:
        return max(0, min(24 * 365, int(value)))
    except (TypeError, ValueError):
        return 0


def _norm_seed_mode(value: Any) -> str:
    return "client" if str(value or "").strip().lower() == "client" else "soulsync"


MAX_ALT_TITLE_COUNTRIES = 3


def normalize_countries(value: Any) -> list:
    """ISO country codes ('FR', 'DE'), each once, at most three. a stored
    JSON list or a comma string; anything else is none"""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            value = value.split(",")
    out: list = []
    for c in value if isinstance(value, (list, tuple)) else []:
        code = str(c or "").strip().upper()
        if len(code) == 2 and code.isalpha() and code not in out:
            out.append(code)
    return out[:MAX_ALT_TITLE_COUNTRIES]


def load(db) -> dict:
    return {
        "download_mode": normalize_mode(db.get_setting("download_mode")),
        "hybrid_order": normalize_hybrid_order(db.get_setting("hybrid_order")),
        # Seeding lifecycle (arr-parity P5). BOTH goals default 0 = the sweep
        # is OFF and torrents behave exactly as before — managing (and deleting
        # from) someone's torrent client is strictly opt-in.
        "seed_ratio_goal": _norm_ratio(db.get_setting("seed_ratio_goal")),
        "seed_time_goal_hours": _norm_hours(db.get_setting("seed_time_goal_hours")),
        "seed_remove_data": (db.get_setting("seed_remove_data") or "1") != "0",
        # Who enforces the goal: "soulsync" (sweep polls + removes) or "client"
        # (write the ratio/time limit into the torrent client, arr-style).
        "seed_mode": _norm_seed_mode(db.get_setting("seed_mode")),
        # per indexer overrides, arr style. blank field on a rule = inherit the
        # global goal above, so a tracker can set just a ratio.
        "seed_overrides": seed_rules.normalize_overrides(db.get_setting("seed_overrides")),
        # Remove Completed (usenet): off (default) / history / files -- what
        # happens to a usenet job once its import has landed. Opt-in, same
        # rule as the seed sweep. See core.downloads.remove_completed.
        "usenet_remove_completed": remove_completed.normalize(
            db.get_setting("usenet_remove_completed")),
        # A usenet/torrent download the client failed: blocklist that release
        # and grab the next one the profile ranks, arr style. On by default.
        "redownload_failed": (db.get_setting("redownload_failed") or "1") != "0",
        # #2502 (Cleanuparr parity): a .torrent holding a program or shortcut
        # is refused before it reaches the client. On by default: it only
        # ever refuses a download
        "block_unsafe_files": (db.get_setting("block_unsafe_files") or "1") != "0",
        # a download under this speed (KB/s), or with an ETA past this many
        # hours, for half an hour straight goes to the next release. 0 = off
        # (both default off)
        "slow_min_kbps": _norm_slow(db.get_setting("slow_min_kbps"), 100000),
        "slow_max_eta_hours": _norm_slow(db.get_setting("slow_max_eta_hours"), 24 * 30),
        # off: Specials (season 0) are not hunted, except a show that is all
        # specials. see VideoDatabase._apply_specials_policy
        "monitor_specials": (db.get_setting("monitor_specials") or "1") != "0",
        # search a title under the name these countries know it by as well
        # (TMDB's per-country titles, #2367). empty = off
        "alt_title_countries": normalize_countries(db.get_setting("alt_title_countries")),
    }


def _norm_slow(value: Any, cap: int) -> int:
    """a whole number from 0 (off) to ``cap``"""
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return 0
    return max(0, min(cap, n))


def save(db, body: Any) -> dict:
    """Persist whichever known keys are present in ``body``."""
    body = body if isinstance(body, dict) else {}
    if "download_mode" in body:
        db.set_setting("download_mode", normalize_mode(body.get("download_mode")))
    if "hybrid_order" in body:
        db.set_setting("hybrid_order", json.dumps(normalize_hybrid_order(body.get("hybrid_order"))))
    if "seed_ratio_goal" in body:
        db.set_setting("seed_ratio_goal", str(_norm_ratio(body.get("seed_ratio_goal"))))
    if "seed_time_goal_hours" in body:
        db.set_setting("seed_time_goal_hours", str(_norm_hours(body.get("seed_time_goal_hours"))))
    if "seed_remove_data" in body:
        db.set_setting("seed_remove_data", "1" if body.get("seed_remove_data") else "0")
    if "seed_mode" in body:
        db.set_setting("seed_mode", _norm_seed_mode(body.get("seed_mode")))
    if "seed_overrides" in body:
        db.set_setting("seed_overrides", seed_rules.dumps(body.get("seed_overrides")))
    if "usenet_remove_completed" in body:
        db.set_setting("usenet_remove_completed",
                       remove_completed.normalize(body.get("usenet_remove_completed")))
    if "redownload_failed" in body:
        db.set_setting("redownload_failed", "1" if body.get("redownload_failed") else "0")
    if "block_unsafe_files" in body:
        db.set_setting("block_unsafe_files", "1" if body.get("block_unsafe_files") else "0")
    if "slow_min_kbps" in body:
        db.set_setting("slow_min_kbps", str(_norm_slow(body.get("slow_min_kbps"), 100000)))
    if "slow_max_eta_hours" in body:
        db.set_setting("slow_max_eta_hours", str(_norm_slow(body.get("slow_max_eta_hours"), 24 * 30)))
    if "alt_title_countries" in body:
        db.set_setting("alt_title_countries",
                       json.dumps(normalize_countries(body.get("alt_title_countries"))))
    if "monitor_specials" in body:
        before = (db.get_setting("monitor_specials") or "1") != "0"
        after = bool(body.get("monitor_specials"))
        db.set_setting("monitor_specials", "1" if after else "0")
        if after != before:
            db.apply_specials_policy()
    return load(db)


__all__ = ["SOURCES", "MODES", "normalize_mode", "normalize_hybrid_order", "load", "save"]
