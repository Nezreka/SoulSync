"""Torrent seeding lifecycle for MUSIC grabs (mirror of ``core/video/seeding.py``).

The importer COPIES a finished torrent's file into the library, so the client
keeps seeding — and nothing ever lets go: every music torrent grab seeds forever
(or until the user cleans the client by hand). Radarr/Sonarr manage the tail:
seed until the ratio/time goals are met, then remove the torrent from the client.
This sweep does exactly that for completed MUSIC torrent grabs.

  · goals live in the music download config under the ``torrent_client`` section
    (``seed_ratio_goal`` / ``seed_time_goal_hours``) — BOTH default 0, which
    means the sweep is OFF and behavior is unchanged; managing someone's torrent
    client is strictly opt-in
  · ratio/seeding-time come from the client (qBittorrent reports both); when a
    client doesn't, the time goal falls back to the recorded grab's
    ``completed_at`` age — a conservative floor (import time < seed time)
  · goals met → remove the torrent from the client (``seed_remove_data``,
    default on, also deletes the CLIENT'S copy — the library copy is a separate
    copy made at import and is never touched) and mark the grab ``seed_released``
  · a torrent the client no longer knows (``get_status`` returns None) is marked
    released — nothing left to manage. A transient client error (an exception,
    not a None) is left alone and retried next sweep, so a flaky/unreachable
    client can never trigger an erroneous release.

Only ever touches torrents recorded in ``torrent_seed_grabs`` (grabs SoulSync
itself completed) — never a torrent the user added, and never the video side's
grabs. Usenet never seeds; slskd has no concept of it — torrent grabs only.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("downloads.seeding")

_running = False
_lock = threading.Lock()


def is_running() -> bool:
    return _running


def _coerce_ratio(v: Any) -> float:
    try:
        return max(0.0, float(v))
    except (TypeError, ValueError):
        return 0.0


def _coerce_hours(v: Any) -> int:
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):
        return 0


def _load_cfg() -> Dict[str, Any]:
    """Read + normalize the seeding goals. A malformed stored value defaults to
    OFF (0) rather than crashing the sweep — the goals are opt-in either way."""
    from core.settings import config_manager
    return {
        "seed_ratio_goal": _coerce_ratio(config_manager.get("torrent_client.seed_ratio_goal", 0)),
        "seed_time_goal_hours": _coerce_hours(config_manager.get("torrent_client.seed_time_goal_hours", 0)),
        "seed_remove_data": bool(config_manager.get("torrent_client.seed_remove_data", True)),
    }


def _completed_age_hours(dl: Dict[str, Any], now: Optional[datetime] = None) -> Optional[float]:
    raw = dl.get("completed_at")
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    now = now or datetime.now(timezone.utc)
    return max(0.0, (now - ts).total_seconds() / 3600.0)


def goals_met(status: Any, dl: Dict[str, Any], cfg: Dict[str, Any],
              now: Optional[datetime] = None) -> Optional[str]:
    """Why this torrent may be released, or None to keep seeding. Pure."""
    ratio_goal = float(cfg.get("seed_ratio_goal") or 0)
    time_goal_h = int(cfg.get("seed_time_goal_hours") or 0)
    if ratio_goal and getattr(status, "ratio", None) is not None \
            and status.ratio >= ratio_goal:
        return "ratio %.2f reached the %.2f goal" % (status.ratio, ratio_goal)
    if time_goal_h:
        st = getattr(status, "seeding_time", None)
        if st is not None and st >= time_goal_h * 3600:
            return "seeded %dh (goal %dh)" % (st // 3600, time_goal_h)
        if st is None:
            age = _completed_age_hours(dl, now)
            if age is not None and age >= time_goal_h:
                return "imported %dh ago (goal %dh; client reports no seed time)" % (age, time_goal_h)
    return None


def sweep() -> Dict[str, Any]:
    """One pass over recorded music torrent grabs. Every return carries the
    full {status, checked, released, seeding} key set (plus reason when
    skipped) — one shape, so callers may index directly (the keyless
    already_running skip used to KeyError callers that did)."""
    global _running
    with _lock:
        if _running:
            return {"status": "skipped", "reason": "already_running",
                    "checked": 0, "released": 0, "seeding": 0}
        _running = True
    try:
        music_res = _sweep_inner()
        try:
            sweep_audiobooks()
        except Exception:   # noqa: BLE001 - audiobook sweep never disturbs music sweep
            logger.debug("seeding: audiobook sweep failed", exc_info=True)
        return music_res
    finally:
        with _lock:
            _running = False


def _sweep_inner() -> Dict[str, Any]:
    from database.music_database import get_database
    db = get_database()
    cfg = _load_cfg()
    if not float(cfg.get("seed_ratio_goal") or 0) and not int(cfg.get("seed_time_goal_hours") or 0):
        return {"status": "skipped", "reason": "no_goals_set",
                "checked": 0, "released": 0, "seeding": 0}

    # music's grabs went to the instance the Music library is routed to (#2336)
    from core.torrent_clients import get_adapter_for_library
    adapter = get_adapter_for_library("music")
    if adapter is None:
        return {"status": "skipped", "reason": "no_torrent_client",
                "checked": 0, "released": 0, "seeding": 0}

    rows = db.torrents_awaiting_seed_release()
    released = seeding = 0
    from core.downloads.release_pick import is_claimed
    for dl in rows:
        ref = str(dl["torrent_hash"])
        if is_claimed(ref):
            # a release picked from search is still copying out of this
            # torrent: its data stays until the import lets go
            seeding += 1
            continue
        try:
            status, answered = _poll_status(adapter, ref)
        except Exception:   # noqa: BLE001 - transient client error: leave it, retry next sweep
            logger.debug("seeding: status check failed for %s, retrying next sweep",
                         ref[:8], exc_info=True)
            seeding += 1
            continue
        if not answered:
            seeding += 1
            continue
        if status is None:
            # client genuinely no longer knows it (user removed by hand, or a
            # restart lost it) — nothing left to manage
            db.mark_torrent_seed_released(dl["id"])
            released += 1
            continue
        reason = goals_met(status, dl, cfg)
        if not reason:
            seeding += 1
            continue
        if _remove(adapter, ref, bool(cfg.get("seed_remove_data", True))):
            db.mark_torrent_seed_released(dl["id"])
            released += 1
            logger.info("seeding: released '%s' — %s", dl.get("title") or ref[:8], reason)
        else:
            seeding += 1   # removal failed → try again next sweep
    return {"status": "completed", "checked": len(rows),
            "released": released, "seeding": seeding}


def _load_audiobook_cfg() -> Dict[str, Any]:
    """Read + normalize audiobook seeding goals (#2415). Defaults to 0 (seed forever)."""
    from core.settings import config_manager
    return {
        "seed_ratio_goal": _coerce_ratio(config_manager.get("audiobooks.seed_ratio_goal", 0)),
        "seed_time_goal_hours": _coerce_hours(config_manager.get("audiobooks.seed_time_goal_hours", 0)),
        "seed_remove_data": bool(config_manager.get("audiobooks.seed_remove_data", True)),
        "seed_mode": str(config_manager.get("audiobooks.seed_mode", "soulsync") or "soulsync").strip().lower(),
    }


_released_ab_hashes: set = set()


def sweep_audiobooks() -> Dict[str, Any]:
    """One pass over completed audiobook torrent downloads when SoulSync enforces
    ``audiobooks.seed_ratio_goal`` / ``audiobooks.seed_time_goal_hours`` (#2415).
    No-op unless goals > 0 and ``audiobooks.seed_mode != 'client'``."""
    cfg = _load_audiobook_cfg()
    if cfg.get("seed_mode") == "client" or (
        not float(cfg.get("seed_ratio_goal") or 0) and not int(cfg.get("seed_time_goal_hours") or 0)
    ):
        return {"status": "skipped", "reason": "no_goals_set",
                "checked": 0, "released": 0, "seeding": 0}

    from core.audiobook_database import get_audiobook_db
    from core.torrent_clients import get_adapter_for_client, get_adapter_for_library

    ab_db = get_audiobook_db()
    rows = []
    try:
        all_rows = ab_db.get_downloads(active_only=False)
        rows = [
            r for r in all_rows
            if r.get("status") == "completed"
            and str(r.get("source") or "").lower() == "torrent"
            and str(r.get("client_id") or "").strip()
        ][:200]
    except Exception:   # noqa: BLE001
        return {"status": "skipped", "reason": "db_unavailable",
                "checked": 0, "released": 0, "seeding": 0}

    default_adapter = get_adapter_for_library("audiobooks")
    if default_adapter is None:
        return {"status": "skipped", "reason": "no_torrent_client",
                "checked": 0, "released": 0, "seeding": 0}

    checked = released = seeding = 0
    for row in rows:
        ref = str(row.get("client_id") or "").strip()
        if not ref or ref in _released_ab_hashes:
            continue
        checked += 1
        adapter = default_adapter
        inst = str(row.get("client_instance") or "").strip()
        if inst:
            adapter = get_adapter_for_client(inst) or default_adapter
        try:
            status, answered = _poll_status(adapter, ref)
        except Exception:   # noqa: BLE001 - transient error: retry next sweep
            seeding += 1
            continue
        if not answered:
            seeding += 1
            continue
        if status is None:
            _released_ab_hashes.add(ref)
            released += 1
            continue
        comp_ts = row.get("completed_at")
        dl_meta = {"completed_at": datetime.fromtimestamp(float(comp_ts), tz=timezone.utc).isoformat()
                   if isinstance(comp_ts, (int, float)) and comp_ts > 0 else comp_ts}
        reason = goals_met(status, dl_meta, cfg)
        if not reason:
            seeding += 1
            continue
        if _remove(adapter, ref, bool(cfg.get("seed_remove_data", True))):
            _released_ab_hashes.add(ref)
            released += 1
            logger.info("seeding (audiobooks): released '%s' (%s)", row.get("title") or ref[:8], reason)
        else:
            seeding += 1
    return {"status": "completed", "checked": checked,
            "released": released, "seeding": seeding}


def _poll_status(adapter: Any, ref: str):
    """Ask ``adapter`` for one torrent's status as ``(status, answered)``."""
    from utils.async_helpers import run_async
    checked = getattr(adapter, "get_status_checked", None)
    if callable(checked):
        return run_async(checked(ref))
    return run_async(adapter.get_status(ref)), True


def _remove(adapter: Any, ref: str, delete_files: bool) -> bool:
    """Remove one torrent from the shared client. The delete only ever touches
    the CLIENT'S download copy — the imported library file is a separate copy."""
    from utils.async_helpers import run_async
    try:
        return bool(run_async(adapter.remove(ref, delete_files=delete_files)))
    except Exception:   # noqa: BLE001 - a failed removal retries next sweep
        logger.warning("seeding: removal failed for %s", ref[:8], exc_info=True)
        return False
