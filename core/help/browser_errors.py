"""errors from the browser, into the server's log.

the page posts window errors, unhandled promise rejections and React error
boundary catches to POST /api/help/client-errors (webui/src/platform/
error-reporting.ts). here they're cleaned, limited and logged through the
``soulsync.browser`` logger at ERROR, so they land in app.log and app.jsonl
(``src: "browser"``) next to the server's own, show up in Problems and go out
with the report bundle.

what's kept: the kind, the message, the stack (15 frames), the page's path
and the profile's name. never a query string or a fragment (tokens ride
there), never an ip or a profile id. the redaction runs on all of it.

limits: 20 a client and 120 in all every 5 minutes, and the same error
inside a minute is counted, not logged again.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Dict, Optional, Tuple

from utils.logging_config import get_logger, redact
from utils.structured_log import cut_stack_text, fingerprint

logger = get_logger("browser")

KINDS = {"error": "Page error", "rejection": "Unhandled promise", "react": "React error"}
PER_CLIENT = (20, 300.0)
OVERALL = (120, 300.0)
DEDUPE_SECONDS = 60.0
MSG_CAP = 500
STACK_CAP = 6000
_MAX_KEYS = 1000

# a stack's :line:col after the query stays
_TAIL = r"(?=(?::\d+){1,2}(?:[\s\"'<>()]|$)|[\s\"'<>()]|$)"
_URL_QUERY = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s?#\"'<>()]*)[?#][^\s\"'<>()]*?" + _TAIL, re.I)
_PATH_QUERY = re.compile(r"((?:^|[\s(\"'])/[\w./~-]*)\?[^\s\"'<>()]*?" + _TAIL)


def strip_queries(text: str) -> str:
    """urls and paths without their query strings and fragments"""
    text = _URL_QUERY.sub(r"\1", str(text or ""))
    return _PATH_QUERY.sub(r"\1", text)


def _page(value) -> str:
    page = str(value or "").strip()
    page = re.split(r"[?#]", page, maxsplit=1)[0]
    if "://" in page:
        page = "/" + page.split("://", 1)[1].partition("/")[2]
    if not page.startswith("/"):
        page = "/" + page
    return re.sub(r"[^\w./~-]", "", page)[:200] or "/"


def clean(payload) -> Optional[dict]:
    """the posted error as we'd log it, or None when it isn't one"""
    if not isinstance(payload, dict):
        return None
    kind = str(payload.get("kind") or "")
    if kind not in KINDS:
        return None
    message = redact(strip_queries(str(payload.get("message") or "").strip()))[:MSG_CAP]
    if not message:
        return None
    stack = payload.get("stack")
    stack = redact(strip_queries(cut_stack_text(str(stack)[:STACK_CAP * 2]))) if stack else ""
    source = strip_queries(str(payload.get("source") or ""))[:300]
    return {"kind": kind, "message": message, "stack": stack[:STACK_CAP],
            "page": _page(payload.get("page")), "source": redact(source)}


class _Window:
    """n hits a window per key"""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.hits: Dict[str, deque] = {}

    def allow(self, key: str, now: float) -> bool:
        q = self.hits.get(key)
        if q is None:
            if len(self.hits) >= _MAX_KEYS:
                self.prune(now)
            q = self.hits[key] = deque()
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True

    def prune(self, now: float) -> None:
        for k in [k for k, q in self.hits.items() if not q or now - q[-1] > self.window]:
            del self.hits[k]


_lock = threading.Lock()
_client = _Window(*PER_CLIENT)
_overall = _Window(*OVERALL)
_seen: Dict[str, list] = {}   # fp -> [last logged, repeats since]


def reset() -> None:
    with _lock:
        _client.hits.clear()
        _overall.hits.clear()
        _seen.clear()


def record(payload, *, profile_name: str, client_key: str,
           now: Optional[float] = None) -> Tuple[int, dict]:
    """(status, body). 400 for junk, 429 over the limit, 202 otherwise
    (``logged`` false when it was a repeat inside a minute)"""
    now = time.monotonic() if now is None else now
    err = clean(payload)
    if err is None:
        return 400, {"success": False, "error": "Not an error report"}
    fp = fingerprint(f"{err['kind']} {err['message']}", "browser")
    with _lock:
        last = _seen.get(fp)
        if last is not None and now - last[0] < DEDUPE_SECONDS:
            last[1] += 1
            return 202, {"success": True, "logged": False}
        if not _overall.allow("*", now) or not _client.allow(str(client_key or "?"), now):
            return 429, {"success": False, "error": "Too many error reports, try again later"}
        repeats = last[1] if last is not None else 0
        if len(_seen) >= _MAX_KEYS:
            for k in [k for k, v in _seen.items() if now - v[0] > DEDUPE_SECONDS]:
                del _seen[k]
        _seen[fp] = [now, 0]
    profile = str(profile_name or "")[:60]
    extra = {"profile": profile, "page": err["page"], "kind": err["kind"]}
    if repeats:
        extra["repeats"] = repeats
    if err["source"]:
        extra["source"] = err["source"]
    logger.error("%s on %s: %s", KINDS[err["kind"]], err["page"], err["message"],
                 extra={"soulsync_src": "browser", "soulsync_err": err["stack"] or None,
                        "soulsync_extra": extra})
    return 202, {"success": True, "logged": True}
