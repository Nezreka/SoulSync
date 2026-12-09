"""Start + track Soulseek (slskd) downloads for the video pipeline.

Thin wrapper over slskd's transfer API (the same shared instance the music side uses):
  - ``start_download(username, filename, size)`` → POST /transfers/downloads/{username}
  - ``list_downloads()``                         → GET  /transfers/downloads (flattened)
The flatten + state-classification helpers are pure (unit-tested); the HTTP is glue.

Uses shared slskd response parsing and config; no music imports.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import requests
from core.slskd_transfer import acknowledged_transfer_id
from utils.logging_config import get_logger

logger = get_logger("video.slskd_download")


def _conn():
    from core.settings import config_manager
    base = str(config_manager.get("soulseek.slskd_url", "") or "").rstrip("/")
    key = config_manager.get("soulseek.api_key", "") or ""
    return base, ({"X-API-Key": key} if key else {})


def start_download(username: str, filename: str, size_bytes: int = 0) -> dict:
    """Ask slskd to download one file from a user. Returns {ok[, error]}."""
    base, headers = _conn()
    if not base:
        return {"ok": False, "error": "slskd isn't configured"}
    try:
        r = requests.post(base + "/api/v0/transfers/downloads/" + quote(str(username or ""), safe=""),
                          json=[{"filename": filename, "size": int(size_bytes or 0)}],
                          headers=headers, timeout=15)
        r.raise_for_status()
        try:
            # slskd 0.23 and older: a bare 201 with no body is an accepted enqueue
            response = r.json() if (r.text or "").strip() else {}
        except requests.exceptions.JSONDecodeError:
            response = None
        if not acknowledged_transfer_id(response, username, filename):
            return {"ok": False, "error": "slskd did not confirm the download enqueue"}
        return {"ok": True}
    except Exception as e:   # noqa: BLE001 - surface any slskd/network failure to the caller
        return {"ok": False, "error": str(e)}


def _refused(exc: BaseException) -> bool:
    """did the connection never open (nothing listening), as opposed to
    dropping mid-answer? walks the cause chain requests wraps it in"""
    from urllib3.exceptions import NewConnectionError
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, (NewConnectionError, ConnectionRefusedError)):
            return True
        for arg in getattr(cur, 'args', ()) or ():
            if isinstance(arg, (NewConnectionError, ConnectionRefusedError)) or isinstance(
                    getattr(arg, 'reason', None), (NewConnectionError, ConnectionRefusedError)):
                return True
        cur = getattr(cur, 'reason', None) or cur.__cause__ or cur.__context__
    return False


def list_downloads():
    """Current slskd downloads, flattened to one dict per file. None when
    slskd couldn't be read (a timeout, an error answer), [] only when it
    really has none: with lots of transfers slskd answers slowly, and reading
    a failed read as "nothing is downloading" left every row on Connecting
    and then failed it as disappeared (#2500)."""
    base, headers = _conn()
    if not base:
        return []
    try:
        r = requests.get(base + "/api/v0/transfers/downloads", headers=headers, timeout=30)
    except requests.Timeout:
        return None          # slow, still there: unknown this tick
    except requests.ConnectionError as e:
        if _refused(e):
            # slskd isn't running: the downloads really can't go on, so
            # they're missed as before and fail over to the next release
            logger.warning("slskd refused the connection (%s): video soulseek downloads count as gone", e)
            return []
        return None          # dropped mid-answer (overloaded): unknown this tick
    except Exception:   # noqa: BLE001 - unreadable this tick, not empty
        return None
    if r.status_code in (401, 403):
        logger.warning("slskd answered %s for the download list (check its API key): "
                       "video soulseek downloads count as gone", r.status_code)
        return []
    if not r.ok:
        return None          # busy (429), restarting (5xx) or odd: unknown this tick
    try:
        data = r.json()
    except Exception:   # noqa: BLE001 - a half answer is unreadable, not empty
        return None
    return flatten_downloads(data)


def flatten_downloads(data: Any) -> list:
    """slskd's nested users→directories→files → a flat list of file transfers. Pure."""
    out = []
    for user in (data if isinstance(data, list) else []):
        if not isinstance(user, dict):
            continue
        un = user.get("username", "")
        for d in (user.get("directories") or []):
            for f in (d.get("files") or []):
                out.append({
                    "username": un, "filename": f.get("filename", ""), "id": f.get("id", ""),
                    "state": f.get("state", ""), "size": f.get("size", 0) or 0,
                    "transferred": f.get("bytesTransferred", 0) or 0,
                    "speed": f.get("averageSpeed", 0) or 0,   # bytes/sec while moving
                })
    return out


def classify_state(state: Any) -> str:
    """slskd state string → 'completed' | 'cancelled' | 'failed' | 'queued' | 'active'. Pure.

    slskd queues a transfer ("Queued, Remotely/Locally") before a slot frees up and
    it actually starts moving bytes ("InProgress") — those are distinct and must not
    both read as 'downloading'."""
    s = str(state or "").lower()
    if "completed" in s and "succeed" in s:
        return "completed"
    if "cancel" in s:
        return "cancelled"
    if any(x in s for x in ("error", "timed", "failed", "reject")):
        return "failed"
    if "completed" in s:        # completed but not succeeded → treat as failed
        return "failed"
    if "queued" in s or "requested" in s:   # waiting for a slot, not moving bytes yet
        return "queued"
    return "active"


def cancel_download(username: str, filename: str) -> dict:
    """Cancel (and remove) a slskd transfer matching username+filename. Returns
    {ok[, gone][, error]}. 'gone' = the transfer was already absent."""
    base, headers = _conn()
    if not base:
        return {"ok": False, "error": "slskd isn't configured"}
    tid = None
    for t in list_downloads() or []:
        if t.get("username") == username and t.get("filename") == filename:
            tid = t.get("id")
            break
    if not tid:
        return {"ok": True, "gone": True}
    try:
        requests.delete(base + "/api/v0/transfers/downloads/%s/%s" % (quote(str(username or "")), tid),
                        headers=headers, params={"remove": "true"}, timeout=10)
        return {"ok": True}
    except Exception as e:   # noqa: BLE001 - surface the failure; the row is marked cancelled anyway
        return {"ok": False, "error": str(e)}


def eta_seconds(transfer: dict) -> int | None:
    """Remaining seconds from size/transferred/averageSpeed — None when the
    transfer isn't moving (speed 0) or the size is unknown. Pure."""
    transfer = transfer or {}
    size = transfer.get("size", 0) or 0
    speed = transfer.get("speed", 0) or 0
    if not size or speed <= 0:
        return None
    left = max(0, size - (transfer.get("transferred", 0) or 0))
    return int(left / speed)


def progress_pct(transfer: dict) -> float:
    """0–100 from bytesTransferred/size (100 once completed). Pure."""
    transfer = transfer or {}
    if classify_state(transfer.get("state")) == "completed":
        return 100.0
    size = transfer.get("size", 0) or 0
    tr = transfer.get("transferred", 0) or 0
    return round(min(99.0, (tr / size * 100.0) if size else 0.0), 1)


def find_transfer(transfers: list, username: str, filename: str) -> dict:
    """The transfer matching a started download (by username + filename). Pure."""
    for t in (transfers or []):
        if t.get("username") == username and t.get("filename") == filename:
            return t
    return {}


__all__ = ["start_download", "list_downloads", "flatten_downloads", "classify_state",
           "progress_pct", "find_transfer", "cancel_download"]
