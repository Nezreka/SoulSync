"""ReadMeABook's audiobook requests, filled by soulsync (#2592).

a poller reads the requests made in ReadMeABook and files each one the way a
person asking in soulsync would be: on the audiobook wishlist for a profile
that gets books right away, as a request for an admin for one that asks first,
nothing for one that can't get books. after that soulsync's own search,
download and import take over, and ReadMeABook's media server scan sees the
book land and marks the request available. soulsync never writes to
ReadMeABook (approving there would start its own download).

- off until switched on, and nothing is imported until a profile is picked:
  a request whose asker can't be matched goes to that profile, never to admin
- the asker is matched by plex account first, then by name, when ReadMeABook
  says who it was
- every request handled is remembered by its ReadMeABook id, so a restart or
  the next poll never files it twice; a book already in the library is just
  noted
- only requests still waiting are taken (pending, waiting for approval, a
  search or a release, failed). one ReadMeABook is downloading or has done is
  left to it
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("readmeabook.sync")

TAKE_STATUSES = frozenset({"pending", "awaiting_approval", "awaiting_search", "awaiting_release",
                           "failed", "warn"})
MIN_INTERVAL = 30

_DDL = ("CREATE TABLE IF NOT EXISTS readmeabook_requests ("
        "request_id TEXT PRIMARY KEY, asin TEXT, profile_id INTEGER, outcome TEXT NOT NULL, "
        "detail TEXT, title TEXT, handled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")

# what the settings card shows: the last poll and what came of it
status: Dict[str, Any] = {"last_poll": None, "error": None, "taken": 0, "last_counts": {}}


def settings(config) -> Dict[str, Any]:
    def get(key, default=None):
        try:
            return config.get("readmeabook." + key, default)
        except Exception:  # noqa: BLE001
            return default
    try:
        interval = max(MIN_INTERVAL, int(get("interval_seconds", 60) or 60))
    except (TypeError, ValueError):
        interval = 60
    try:
        profile_id = int(get("profile_id", 0) or 0)
    except (TypeError, ValueError):
        profile_id = 0
    return {"enabled": bool(get("enabled", False)), "url": str(get("url", "") or ""),
            "token": str(get("api_token", "") or ""), "interval": interval, "profile_id": profile_id}


def _seen(conn, request_id: str) -> bool:
    return conn.execute("SELECT 1 FROM readmeabook_requests WHERE request_id = ?",
                        (request_id,)).fetchone() is not None


def _remember(conn, request_id: str, asin: str, profile_id: Optional[int], outcome: str,
              detail: str = "", title: str = "") -> None:
    conn.execute("INSERT OR REPLACE INTO readmeabook_requests "
                 "(request_id, asin, profile_id, outcome, detail, title) VALUES (?, ?, ?, ?, ?, ?)",
                 (request_id, asin, profile_id, outcome, detail, title))
    conn.commit()


def match_profile(db, user: Dict[str, str], fallback: int) -> int:
    """the soulsync profile behind ReadMeABook's asker: plex account, then a
    profile of the same name, else the profile the admin picked"""
    if user.get("plex_id"):
        try:
            prof = db.get_profile_by_plex_account(user["plex_id"])
            if prof and not prof.get("disabled"):
                return int(prof["id"])
        except Exception:  # noqa: BLE001 - no plex link: the next way
            logger.debug("plex account lookup failed", exc_info=True)
    name = (user.get("username") or "").strip().lower()
    if name:
        try:
            for prof in db.get_all_profiles() or []:
                if str(prof.get("name") or "").strip().lower() == name and not prof.get("disabled") \
                        and not prof.get("is_guest"):
                    return int(prof["id"])
        except Exception:  # noqa: BLE001
            logger.debug("profile name lookup failed", exc_info=True)
    return int(fallback)


def poll_once(db, config, *, remote=None, audiobook_db=None, book_lookup: Optional[Callable] = None,
              mode_of: Optional[Callable] = None, file_request: Optional[Callable] = None) -> Dict[str, Any]:
    """read ReadMeABook once and file what's new. the keyword arguments are
    seams for tests. returns {"taken": [...], "skipped": int, "error": str|None}"""
    from core.readmeabook.client import ReadMeABook, ReadMeABookError, request_book, request_user
    cfg = settings(config)
    out: Dict[str, Any] = {"taken": [], "skipped": 0, "error": None}
    if not cfg["enabled"]:
        return out
    if not cfg["profile_id"]:
        out["error"] = "Pick the profile ReadMeABook's requests are filed under first."
        status.update(error=out["error"], last_poll=time.time())
        return out
    remote = remote or ReadMeABook(cfg["url"], cfg["token"])
    if audiobook_db is None:
        from core.audiobook_database import get_audiobook_db
        audiobook_db = get_audiobook_db()
    if mode_of is None:
        from core.permissions import owner_mode
        mode_of = lambda pid: owner_mode(pid, "books.get", db=db)  # noqa: E731
    if file_request is None:
        from core.requests.media import file_book_request
        file_request = lambda pid, book: file_book_request(pid, book, "exact", db=db)  # noqa: E731
    if book_lookup is None:
        book_lookup = _audible_book

    conn = db._get_connection()
    try:
        conn.execute(_DDL)
        conn.commit()
        for req in remote.requests():
            rid = str(req.get("id") or "").strip()
            if not rid or _seen(conn, rid):
                out["skipped"] += 1
                continue
            if str(req.get("status") or "").lower() not in TAKE_STATUSES:
                out["skipped"] += 1          # readmeabook has it in hand, or it's done
                continue
            book = request_book(req)
            asin = book["asin"]
            if not asin:
                _remember(conn, rid, "", None, "no_asin", "the request has no Audible ASIN", book["title"])
                continue
            pid = match_profile(db, request_user(req), cfg["profile_id"])
            if audiobook_db.is_owned(asin):
                _remember(conn, rid, asin, pid, "owned", "already in the library", book["title"])
                continue
            full = book_lookup(asin) or {}
            book = {**book, **{k: v for k, v in full.items() if v}}
            if not book.get("title"):
                book["title"] = asin
            mode = mode_of(pid)
            if mode == "download":
                audiobook_db.add_to_wishlist(book, profile_id=pid)
                outcome = "wishlisted"
            elif mode == "ask":
                rid_local, why = file_request(pid, book)
                outcome = "requested" if rid_local or why == "already" else "failed"
            else:
                outcome = "refused"
            _remember(conn, rid, asin, pid, outcome,
                      "" if outcome != "refused" else "that profile can't get audiobooks", book["title"])
            out["taken"].append({"request_id": rid, "asin": asin, "profile_id": pid, "outcome": outcome})
            logger.info("ReadMeABook request %s (%s) %s for profile %s", rid, book["title"], outcome, pid)
    except ReadMeABookError as e:
        out["error"] = str(e)
    finally:
        conn.close()
    status.update(last_poll=time.time(), error=out["error"],
                  taken=status.get("taken", 0) + len(out["taken"]))
    return out


def _audible_book(asin: str) -> Dict[str, Any]:
    """the full book from audible (cover, series, runtime), or {}"""
    try:
        from core.audiobook_client import get_audiobook_client
        item = get_audiobook_client().get_book(asin)
        return item.to_dict() if item else {}
    except Exception:  # noqa: BLE001 - readmeabook's own fields are enough
        logger.debug("audible lookup for %s failed", asin, exc_info=True)
        return {}


def handled(db, limit: int = 50) -> list:
    """the requests handled, newest first, for the settings card"""
    conn = db._get_connection()
    try:
        conn.execute(_DDL)
        return [dict(r) for r in conn.execute(
            "SELECT request_id, asin, profile_id, outcome, detail, title, handled_at "
            "FROM readmeabook_requests ORDER BY handled_at DESC LIMIT ?", (int(limit),)).fetchall()]
    finally:
        conn.close()


_started = False
_start_lock = threading.Lock()


def start(db_provider: Callable, config) -> None:
    """the poller, once per process. it reads the settings every round, so
    switching it on or changing the interval needs no restart"""
    global _started
    with _start_lock:
        if _started:
            return
        _started = True

    def loop():
        while True:
            cfg = settings(config)
            time.sleep(cfg["interval"])
            if not settings(config)["enabled"]:
                continue
            try:
                poll_once(db_provider(), config)
            except Exception:  # noqa: BLE001 - one bad round never stops the poller
                logger.exception("ReadMeABook poll failed")

    threading.Thread(target=loop, name="readmeabook-poller", daemon=True).start()
