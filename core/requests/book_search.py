"""an approved book is searched now, not at the next wishlist pass (#2641).

the audiobook wishlist worker does the searching (core/audiobook_wishlist_worker,
the same search, ranking and grab as the pass). this only starts it, on its
own thread, for one book: while the audiobook wishlist automation is switched
on, one search per book at a time, and only for a book still waiting (a pass
that got there first has it in hand). nothing found leaves the book wanted for
the pass and its backoff. like video's approved search (#2468).
"""

from __future__ import annotations

import threading
from typing import Any, Dict

from utils.logging_config import get_logger

logger = get_logger("requests.book_search")

_soon_lock = threading.Lock()
_soon: set = set()


def _drain_on() -> bool:
    """is the audiobook wishlist automation switched on. an approval searches
    right away only while it is, like video's (#2468)"""
    from core import audiobook_wishlist_worker as aww
    try:
        from database.music_database import get_database
        row = get_database().get_system_automation_by_action(aww.AUTOMATION_ACTION) or {}
    except Exception:  # noqa: BLE001 - can't tell, so nothing runs on its own
        logger.debug("audiobook wishlist automation lookup failed", exc_info=True)
        return False
    return bool(row.get("enabled"))


def _search_approved_now(asin: str, profile_id: int, db: Any = None) -> Dict[str, Any]:
    from core import audiobook_wishlist_worker as aww
    from core.audiobook_database import STATUS_WANTED, get_audiobook_db
    key = (asin, profile_id)
    try:
        database = db if db is not None else get_audiobook_db()
        row = database.get_wishlist_entry(asin, profile_id=profile_id)
        # only one still waiting: a pass that got there first has it in hand
        if not row or str(row.get("status") or "") != STATUS_WANTED:
            return {"asin": asin, "skipped": True}
        outcome = aww.process_one(row, db=database, auto_grab=True)
        logger.info("Approved audiobook %s searched right away: %s", asin, outcome)
        return outcome
    except Exception:  # noqa: BLE001 - the scheduled pass tries it again
        logger.warning("Searching approved audiobook %s right away failed", asin, exc_info=True)
        return {"asin": asin, "error": "search failed"}
    finally:
        with _soon_lock:
            _soon.discard(key)


def search_approved(asin: str, profile_id: int, *, db: Any = None, wait: bool = False) -> bool:
    """#2641: a book approved for automatic download, or filed straight onto
    a wishlist for someone who gets books (ReadMeABook), is searched now
    rather than at the next wishlist pass. the same search, ranking and grab
    as the pass; nothing found leaves it wanted for the pass and its backoff.
    only while the audiobook wishlist automation is on, one search per book at
    a time. returns whether a search was started (wait runs it here, for tests)"""
    asin = str(asin or "").strip()
    if not asin or not profile_id or not _drain_on():
        return False
    key = (asin, int(profile_id))
    with _soon_lock:
        if key in _soon:
            return False
        _soon.add(key)
    if wait:
        _search_approved_now(asin, int(profile_id), db)
    else:
        threading.Thread(target=_search_approved_now, args=(asin, int(profile_id), db), daemon=True,
                         name="audiobook-approved-search").start()
    return True
