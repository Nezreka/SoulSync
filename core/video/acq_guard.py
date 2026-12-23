"""What stops a wished movie or episode grabbing forever (#2838).

Dec 17: a Shogun S01 season pack downloaded fully, but its files weren't found
(the #2824 folder-name bug), so after half an hour the row was marked failed.
The episodes were still wanted, so the hourly wishlist run grabbed them again:
another season pack, then single episodes, then the same episodes again, every
run, until the download drive was nearly full. Nothing counted grabs per
episode, nothing remembered which releases were already tried, and nothing
noticed a loop.

The games side got the same limits the same day (core/games/acq_guard.py).
This is the video version:

- a budget of downloads per wished item, counted per movie / episode in
  video_wish_attempts (survives Clear failed and restarts). Used up, the wish
  stops with a reason and the bell says so; a search you start gives it a
  fresh budget
- a doubling wait between automatic grabs for the same item: 2h after the
  first, then 4h, 8h ... capped at a week
- per-wish blocklist (video_wish_blocklist): every release grabbed for a
  wish, by info hash and by release name. one that didn't land is never
  grabbed for that wish again
- a global breaker: more than BREAKER_MAX_GRABS automatic grabs inside
  BREAKER_WINDOW_MIN minutes pauses automatic video grabs (bell), until you
  resume them or BREAKER_PAUSE_HOURS pass
- parked imports (video_import_parked): a finished download whose files
  couldn't be found or placed keeps its item from being searched while it
  waits, and its IMPORT is tried again (IMPORT_RETRY_HOURS) before anything
  is grabbed again

Wish keys are the drain's own item keys as text: "movie:603",
"movie:603:4" (a copy in library 4), "episode:1234:1:5", "season:1234:1".
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, Iterable, List, Optional

from core.download_plugins.release_identity import normalize_infohash
from utils.logging_config import get_logger

logger = get_logger("video.acq_guard")

#: downloads one wished movie / episode may start on its own before it stops
WISH_ATTEMPT_BUDGET = 5
#: the wait after the first automatic grab; it doubles for each one after
FIRST_DELAY_HOURS = 2
MAX_DELAY_HOURS = 168
#: the breaker: this many automatic grabs inside the window pauses them all
BREAKER_MAX_GRABS = 20
BREAKER_WINDOW_MIN = 60
BREAKER_PAUSE_HOURS = 12
#: when a parked import is tried again, hours after it was parked / last tried
IMPORT_RETRY_HOURS = (1, 4, 12)

_BREAKER_KEY = "video_acq_breaker"


def _clock() -> float:
    """now, as epoch seconds (a seam: tests walk the clock through hours)"""
    return time.time()


# ── keys ────────────────────────────────────────────────────────────────
def key_str(key: Iterable[Any]) -> str:
    return ":".join(str(p) for p in key)


def key_tuple(text: str) -> tuple:
    """a wish key back as the drain's tuple key"""
    parts = str(text or "").split(":")
    out: List[Any] = [parts[0]] + parts[1:2]
    for p in parts[2:]:
        try:
            out.append(int(p))
        except ValueError:
            out.append(p)
    return tuple(out)


def download_keys(kind: str, tmdb_id: Any, season: Any, episode: Any,
                  library_id: Any = None) -> List[str]:
    """the wish keys a download row covers, from its resolved identity"""
    if not tmdb_id:
        return []
    if kind == "movie":
        return [key_str(("movie", tmdb_id, int(library_id)) if library_id else ("movie", tmdb_id))]
    if kind != "episode" or season is None:
        return []
    if episode is None:
        return [key_str(("season", tmdb_id, int(season)))]
    return [key_str(("episode", tmdb_id, int(season), int(episode)))]


def _norm_release(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", ".", str(name or "").lower()).strip(".")


def ref_entries(cand: Dict[str, Any]) -> List[str]:
    """what identifies one release: its info hash, its release name, and for
    a Soulseek file the peer and path"""
    out: List[str] = []
    h = str(cand.get("info_hash") or "").strip().lower()
    h = normalize_infohash(h) or h
    if not h:
        for field in ("magnet_uri", "download_url"):
            m = re.search(r"xt=urn:btih:([0-9a-z]+)", str(cand.get(field) or ""), re.I)
            h = normalize_infohash(m.group(1)) if m else None
            if h:
                break
    if h:
        out.append("hash:" + h)
    source = str(cand.get("source") or "soulseek").lower()
    if source == "soulseek" and cand.get("username") and cand.get("filename"):
        out.append("slsk:%s|%s" % (str(cand["username"]).lower(), str(cand["filename"]).lower()))
    else:
        rel = _norm_release(cand.get("title") or cand.get("filename"))
        if rel:
            out.append("rel:" + rel)
    return out


def grab_delay_hours(grabs: Any) -> int:
    """hours to wait after ``grabs`` automatic grabs for one item before the
    next: none before the first, then 2, 4, 8 ... capped at a week"""
    try:
        n = int(grabs or 0)
    except (TypeError, ValueError):
        n = 0
    if n <= 0:
        return 0
    return min(MAX_DELAY_HOURS, FIRST_DELAY_HOURS << min(n - 1, 20))


# ── the bell ────────────────────────────────────────────────────────────
def _bell(event: str, title: str, subtitle: str, data: Dict[str, Any]) -> None:
    try:
        from core.runtime_state import add_activity_item
        add_activity_item("", title, subtitle, "Now")
    except Exception:  # noqa: BLE001 - the bell is a courtesy
        logger.debug("video guard bell failed", exc_info=True)
    try:
        from core.video.download_events import publish
        publish(event, data)
    except Exception:  # noqa: BLE001
        logger.debug("video guard event %s not published", event, exc_info=True)


# ── attempts + blocklist ────────────────────────────────────────────────
def _rows(db, keys: List[str]) -> Dict[str, Dict[str, Any]]:
    if not keys:
        return {}
    conn = db.connect()
    try:
        got = conn.execute(
            "SELECT * FROM video_wish_attempts WHERE wish_key IN (%s)" % ",".join("?" * len(keys)),
            tuple(keys)).fetchall()
        return {r["wish_key"]: dict(r) for r in got}
    finally:
        conn.close()


def attempts(db, key: str) -> Dict[str, Any]:
    return _rows(db, [key]).get(key) or {"wish_key": key, "grabs": 0}


def stop_wish(db, key: str, reason: str, label: str = "") -> None:
    now = _clock()
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO video_wish_attempts (wish_key, grabs, stopped_at, stop_reason, updated_at) "
            "VALUES (?, 0, ?, ?, ?) ON CONFLICT(wish_key) DO UPDATE SET "
            "stopped_at = excluded.stopped_at, stop_reason = excluded.stop_reason, "
            "updated_at = excluded.updated_at", (key, now, reason, now))
        conn.commit()
    finally:
        conn.close()
    logger.warning("video wish %s (%s) stopped: %s", key, label, reason)
    _bell("video_wish_stopped", "Wished video stopped", "%s: %s" % (label or key, reason),
          {"wish_key": key, "title": label, "reason": reason})


def gate(db, keys: List[str], *, backoff: bool = True, now: Optional[float] = None,
         label: str = "") -> Optional[Dict[str, Any]]:
    """why these wish keys may not get another automatic grab now, or None.
    ``{why, stop}`` for a stopped wish (its budget is used up), ``{why, wait,
    retry_at}`` while its doubling wait runs (``backoff`` False skips that)"""
    now = _clock() if now is None else now
    rows = _rows(db, keys)
    for key in keys:
        row = rows.get(key) or {}
        if row.get("stop_reason"):
            return {"why": str(row["stop_reason"]), "stop": True, "key": key}
        grabs = int(row.get("grabs") or 0)
        if grabs >= WISH_ATTEMPT_BUDGET:
            reason = ("Stopped after %d downloads, none of them landed. "
                      "Search for it yourself to give it a fresh start." % grabs)
            stop_wish(db, key, reason, label)
            return {"why": reason, "stop": True, "key": key}
        if backoff and grabs and row.get("last_grab_at"):
            retry_at = float(row["last_grab_at"]) + grab_delay_hours(grabs) * 3600
            if now < retry_at:
                hours = max(1, int((retry_at - now + 3599) // 3600))
                return {"why": "grabbed %d time(s) already, next try in about %dh" % (grabs, hours),
                        "wait": True, "retry_at": retry_at, "key": key}
    return None


def blocked_entries(db, keys: List[str]) -> set:
    if not keys:
        return set()
    conn = db.connect()
    try:
        got = conn.execute(
            "SELECT entry FROM video_wish_blocklist WHERE wish_key IN (%s)" % ",".join("?" * len(keys)),
            tuple(keys)).fetchall()
        return {r["entry"] for r in got}
    finally:
        conn.close()


def ref_blocked(blocked: set, cand: Dict[str, Any]) -> bool:
    return any(e in blocked for e in ref_entries(cand))


def record_grab(db, keys: List[str], cand: Dict[str, Any], *, auto: bool,
                now: Optional[float] = None) -> None:
    """one grab started for these wish keys: counted, its release blocked
    for them, and (automatic) logged for the breaker"""
    now = _clock() if now is None else now
    release = str(cand.get("title") or cand.get("filename") or "")[:300]
    entries = ref_entries(cand)
    conn = db.connect()
    try:
        for key in keys:
            conn.execute(
                "INSERT INTO video_wish_attempts (wish_key, grabs, last_grab_at, updated_at) "
                "VALUES (?, 1, ?, ?) ON CONFLICT(wish_key) DO UPDATE SET "
                "grabs = grabs + 1, last_grab_at = excluded.last_grab_at, "
                "updated_at = excluded.updated_at", (key, now, now))
            for entry in entries:
                conn.execute(
                    "INSERT OR IGNORE INTO video_wish_blocklist "
                    "(wish_key, entry, release, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                    (key, entry, release, "grabbed for this already", now))
        if auto:
            conn.execute("INSERT INTO video_grab_log (at, wish_key, release) VALUES (?, ?, ?)",
                         (now, ",".join(keys)[:500], release))
            conn.execute("DELETE FROM video_grab_log WHERE at < ?", (now - 86400,))
        conn.commit()
    finally:
        conn.close()


def reset(db, keys: List[str], *, clear_blocklist: bool = False) -> None:
    """a fresh budget (and wait) for these wish keys"""
    if not keys:
        return
    marks = ",".join("?" * len(keys))
    conn = db.connect()
    try:
        conn.execute("DELETE FROM video_wish_attempts WHERE wish_key IN (%s)" % marks, tuple(keys))
        if clear_blocklist:
            conn.execute("DELETE FROM video_wish_blocklist WHERE wish_key IN (%s)" % marks, tuple(keys))
        conn.commit()
    finally:
        conn.close()


def clear_landed(db, keys: List[str]) -> None:
    """a download landed: its items start clean. a season pack clears every
    episode of its season"""
    if not keys:
        return
    conn = db.connect()
    try:
        for key in keys:
            for table in ("video_wish_attempts", "video_wish_blocklist"):
                conn.execute("DELETE FROM %s WHERE wish_key = ?" % table, (key,))
                if key.startswith("season:"):
                    conn.execute("DELETE FROM %s WHERE wish_key LIKE ?" % table,
                                 ("episode:" + key[len("season:"):] + ":%",))
        conn.commit()
    finally:
        conn.close()


# ── the breaker ─────────────────────────────────────────────────────────
def breaker_state(db, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """the pause, while the breaker holds automatic grabs: {paused_at,
    reason, count, window_min, until}; None while they run"""
    try:
        raw = db.get_setting(_BREAKER_KEY)
    except Exception:  # noqa: BLE001 - unreadable reads as running
        return None
    if not raw:
        return None
    try:
        state = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(state, dict) or not state.get("paused"):
        return None
    now = _clock() if now is None else now
    if state.get("until") and now >= float(state["until"]):
        resume(db)
        return None
    return state


def recent_grabs(db, now: Optional[float] = None, window_min: int = BREAKER_WINDOW_MIN) -> int:
    now = _clock() if now is None else now
    conn = db.connect()
    try:
        row = conn.execute("SELECT COUNT(*) AS n FROM video_grab_log WHERE at >= ?",
                           (now - window_min * 60,)).fetchone()
        return int(row["n"] or 0)
    finally:
        conn.close()


def trip_breaker(db, count: int, now: Optional[float] = None) -> Dict[str, Any]:
    now = _clock() if now is None else now
    reason = ("%d video downloads started on their own in %d minutes, more than the %d limit. "
              "Something may be looping, so automatic video downloads are paused for %d hours "
              "or until you resume them." % (count, BREAKER_WINDOW_MIN, BREAKER_MAX_GRABS,
                                              BREAKER_PAUSE_HOURS))
    state = {"paused": True, "paused_at": now, "until": now + BREAKER_PAUSE_HOURS * 3600,
             "reason": reason, "count": int(count), "window_min": BREAKER_WINDOW_MIN}
    db.set_setting(_BREAKER_KEY, json.dumps(state))
    logger.warning("video auto-grabs paused: %s", reason)
    _bell("video_downloads_paused", "Video downloads paused", reason, {"reason": reason})
    return state


def resume(db) -> None:
    db.set_setting(_BREAKER_KEY, "")


def breaker_check(db, now: Optional[float] = None) -> Optional[str]:
    """why an automatic grab may not start now (paused, or this grab would
    trip the breaker), or None"""
    state = breaker_state(db, now)
    if state:
        return "Automatic video downloads are paused: " + str(state.get("reason") or "")
    count = recent_grabs(db, now)
    if count >= BREAKER_MAX_GRABS:
        state = trip_breaker(db, count, now)
        return "Automatic video downloads are paused: " + state["reason"]
    return None


# ── parked imports ──────────────────────────────────────────────────────
def park(db, download_id: int, keys: List[str], error: str,
         now: Optional[float] = None) -> Dict[str, Any]:
    """a finished download whose import failed: its items wait for it. a row
    parked before keeps its retry count. returns {retries, next_retry_at}"""
    now = _clock() if now is None else now
    conn = db.connect()
    try:
        row = conn.execute("SELECT retries FROM video_import_parked WHERE download_id = ?",
                           (int(download_id),)).fetchone()
        retries = int(row["retries"]) if row else 0
        nxt = (now + IMPORT_RETRY_HOURS[retries] * 3600) if retries < len(IMPORT_RETRY_HOURS) else None
        conn.execute(
            "INSERT INTO video_import_parked (download_id, wish_keys, retries, next_retry_at, "
            "last_error, created_at) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(download_id) DO UPDATE SET "
            "wish_keys = excluded.wish_keys, next_retry_at = excluded.next_retry_at, "
            "last_error = excluded.last_error",
            (int(download_id), json.dumps(list(keys)), retries, nxt, str(error or "")[:500], now))
        conn.commit()
    finally:
        conn.close()
    return {"retries": retries, "next_retry_at": nxt}


def parked_keys(db) -> set:
    """the wish keys (as tuples) of every parked download still waiting to be
    imported. a parked row whose download was placed, dismissed or removed
    lets go"""
    conn = db.connect()
    try:
        conn.execute(
            "DELETE FROM video_import_parked WHERE download_id NOT IN ("
            "SELECT id FROM video_downloads WHERE status IN "
            "('import_failed', 'queued', 'downloading', 'importing', 'searching'))")
        conn.commit()
        got = conn.execute("SELECT wish_keys FROM video_import_parked").fetchall()
    finally:
        conn.close()
    out = set()
    for r in got:
        try:
            for k in json.loads(r["wish_keys"] or "[]"):
                out.add(key_tuple(k))
        except (TypeError, ValueError):
            continue
    return out


def retry_parked_imports(db, now: Optional[float] = None) -> int:
    """put every parked download whose next import try is due back in the
    monitor's hands: it finds the finished files and imports them, or parks
    it again after the stall timeout. returns how many went back"""
    now = _clock() if now is None else now
    conn = db.connect()
    try:
        due = conn.execute(
            "SELECT p.download_id, p.retries FROM video_import_parked p "
            "JOIN video_downloads d ON d.id = p.download_id "
            "WHERE d.status = 'import_failed' AND p.next_retry_at IS NOT NULL "
            "AND p.next_retry_at <= ?", (now,)).fetchall()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now))
        for r in due:
            n = int(r["retries"]) + 1
            conn.execute("UPDATE video_import_parked SET retries = ?, next_retry_at = NULL "
                         "WHERE download_id = ?", (n, r["download_id"]))
            conn.execute(
                "UPDATE video_downloads SET status = 'downloading', progress_at = ?, "
                "completed_at = NULL, error = ?, updated_at = datetime('now') WHERE id = ? "
                "AND status = 'import_failed'",
                (stamp, "Trying the import again (%d of %d)" % (n, len(IMPORT_RETRY_HOURS)),
                 r["download_id"]))
        conn.commit()
    finally:
        conn.close()
    if due:
        logger.info("video imports: trying %d parked download(s) again", len(due))
    return len(due)


# ── what the Downloads page (and the API) can read and undo ─────────────
def overview(db) -> Dict[str, Any]:
    """the guards' state: the breaker's pause, the wishes that stopped, the
    wishes in their wait, and the downloads parked for an import retry"""
    now = _clock()
    conn = db.connect()
    try:
        attempts_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM video_wish_attempts ORDER BY updated_at DESC LIMIT 500").fetchall()]
        parked = [dict(r) for r in conn.execute(
            "SELECT p.*, d.title, d.release_title, d.status FROM video_import_parked p "
            "LEFT JOIN video_downloads d ON d.id = p.download_id ORDER BY p.created_at DESC").fetchall()]
        counts = {r["wish_key"]: int(r["n"]) for r in conn.execute(
            "SELECT wish_key, COUNT(*) AS n FROM video_wish_blocklist GROUP BY wish_key").fetchall()}
    finally:
        conn.close()
    wishes = []
    for r in attempts_rows:
        grabs = int(r.get("grabs") or 0)
        retry_at = (float(r["last_grab_at"]) + grab_delay_hours(grabs) * 3600) \
            if grabs and r.get("last_grab_at") else None
        wishes.append({"wish_key": r["wish_key"], "attempts": grabs, "budget": WISH_ATTEMPT_BUDGET,
                       "last_grab_at": r.get("last_grab_at"),
                       "next_try_at": retry_at if retry_at and retry_at > now else None,
                       "stopped_reason": r.get("stop_reason"), "stopped_at": r.get("stopped_at"),
                       "blocked_count": counts.get(r["wish_key"], 0)})
    return {"paused": breaker_state(db), "wishes": wishes,
            "parked": [{"download_id": p["download_id"], "title": p.get("title"),
                        "release_title": p.get("release_title"), "status": p.get("status"),
                        "retries": int(p.get("retries") or 0), "max_retries": len(IMPORT_RETRY_HOURS),
                        "next_retry_at": p.get("next_retry_at"), "last_error": p.get("last_error")}
                       for p in parked],
            "limits": {"budget": WISH_ATTEMPT_BUDGET, "breaker_max": BREAKER_MAX_GRABS,
                       "breaker_window_min": BREAKER_WINDOW_MIN,
                       "breaker_pause_hours": BREAKER_PAUSE_HOURS}}


def wish_blocklist(db, key: str) -> List[Dict[str, Any]]:
    conn = db.connect()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT entry, release, reason, created_at FROM video_wish_blocklist "
            "WHERE wish_key = ? ORDER BY created_at", (key,)).fetchall()]
    finally:
        conn.close()
