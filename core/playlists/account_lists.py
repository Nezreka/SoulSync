"""the playlists of your account on spotify, tidal, deezer or qobuz.

a list the service didn't give, or gave half of, used to come back as a short
or an empty one: a spotify that was asked too much showed "Liked Songs" and
nothing else, as if the rest was gone (#3157). now the client says it couldn't,
and the page gets the last list that did come through, with the reason."""
from __future__ import annotations

import hashlib
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("playlists.account_lists")

_GROUP = "account_lists"
#: a month: a list this old still says which playlists there are
KEEP_S = 30 * 86400.0


class ListUnavailable(Exception):
    """the service didn't give the whole list. the text is for the page"""

    def __init__(self, words: str, *, signed_out: bool = False, got: Optional[List[Any]] = None):
        super().__init__(words)
        self.signed_out = signed_out
        self.got = list(got or [])      # what did come before it stopped


def account_mark(secret: Any) -> str:
    """which account a kept list is from, without keeping the login itself"""
    return hashlib.sha256(str(secret).encode("utf-8")).hexdigest()[:24] if secret else ""


def fetch_or_last(database: Any, source: str, account: str, ask: Callable[[], List[Any]],
                  row: Callable[[Any], Dict[str, Any]],
                  extras: Optional[Callable[[], Optional[List[Dict[str, Any]]]]] = None,
                  ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """(rows, None), or the last good rows and why they aren't new:
    {"reason", "at"}, "at" None when it's the part that did come this time.

    extras are the entries that aren't real playlists, liked songs mostly. None
    from it means it couldn't be asked. raises ListUnavailable when there's
    nothing to show, and when only signing in again helps."""
    from core.discovery import shelf_store

    key = (source, account)

    def last() -> Dict[str, Any]:
        return (shelf_store.load(database, _GROUP, key, max_age=KEEP_S) if account else None) or {}

    def and_extras(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        more = extras() if extras else []
        if more is None:
            return rows + [r for r in last().get("rows") or [] if r.get("virtual")]
        return rows + [{**r, "virtual": True} for r in more]

    try:
        rows = and_extras([row(p) for p in ask()])
    except ListUnavailable as e:
        if e.signed_out:
            raise
        kept = last()
        if kept.get("rows"):
            logger.info("%s didn't give the playlists (%s), showing the last list", source, e)
            return kept["rows"], {"reason": str(e), "at": kept.get("at")}
        if not e.got:
            raise
        return and_extras([row(p) for p in e.got]), {"reason": str(e), "at": None}
    if account:
        shelf_store.save(database, _GROUP, key, {"rows": rows, "at": time.time()})
    return rows, None


def body(rows: List[Dict[str, Any]], stale: Optional[Dict[str, Any]]) -> Any:
    """what a playlists route sends: the plain list, and only when it's an old
    one the list with the reason"""
    return rows if stale is None else {"playlists": rows, "stale": stale}


def refused(e: ListUnavailable) -> Tuple[Dict[str, str], int]:
    return {"error": str(e)}, 401 if e.signed_out else 503


__all__ = ["ListUnavailable", "account_mark", "body", "fetch_or_last", "refused"]
