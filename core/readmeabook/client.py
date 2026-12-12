"""talks to a ReadMeABook server (#2592).

ReadMeABook (github.com/kikootwo/ReadMeABook) is an audiobook request app. with
its url and an admin api token in settings, soulsync reads the audiobook
requests made there and fills them itself. it only ever reads: approving a
request in ReadMeABook would start ReadMeABook's own search and download.

    GET /api/requests?type=audiobook&status=<group>&take=100&cursor=...
        Authorization: Bearer rmab_...
        -> {requests: [...], nextCursor, counts}

each request has ``audiobook.audibleAsin`` plus title, author and narrator.
ReadMeABook marks a request available on its own when its media server scan
finds the book by ASIN, so nothing has to be written back.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterator, List, Optional

from utils.logging_config import get_logger

logger = get_logger("readmeabook.client")

TIMEOUT_S = 15
PAGE = 100
# a runaway cursor never pages forever
MAX_PAGES = 50


class ReadMeABookError(Exception):
    """``status`` is the HTTP status it answered with; None when it couldn't
    be reached at all."""

    def __init__(self, message: str = "", status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def base_url(url: str) -> str:
    """the server's root: no trailing slash, no /api a person pasted in"""
    u = str(url or "").strip().rstrip("/")
    if u.lower().endswith("/api"):
        u = u[:-4].rstrip("/")
    return u


class ReadMeABook:
    def __init__(self, url: str, token: str, http: Optional[Callable[..., Any]] = None):
        self.base = base_url(url)
        self._token = str(token or "").strip()
        self._http = http

    @property
    def configured(self) -> bool:
        return bool(self.base and self._token)

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        if not self.configured:
            raise ReadMeABookError("no ReadMeABook url or api token")
        http = self._http
        if http is None:
            import requests
            http = requests.request
        try:
            r = http("GET", self.base + path, params=params or {},
                     headers={"Authorization": "Bearer " + self._token, "Accept": "application/json"},
                     timeout=TIMEOUT_S)
        except Exception as e:  # noqa: BLE001 - unreachable is an answer
            raise ReadMeABookError(f"couldn't reach ReadMeABook: {e}") from e
        status = getattr(r, "status_code", 0)
        if status in (401, 403):
            raise ReadMeABookError("ReadMeABook refused the api token (it needs an admin's)", status)
        if status >= 400:
            raise ReadMeABookError(f"ReadMeABook answered {status}", status)
        try:
            return r.json()
        except Exception as e:  # noqa: BLE001
            raise ReadMeABookError("ReadMeABook's answer wasn't json") from e

    def requests(self, status: Optional[str] = None) -> Iterator[Dict[str, Any]]:
        """every audiobook request (of one status group, when given), every page"""
        cursor = None
        for _ in range(MAX_PAGES):
            params: Dict[str, Any] = {"type": "audiobook", "take": PAGE}
            if status:
                params["status"] = status
            if cursor:
                params["cursor"] = cursor
            data = self._get("/api/requests", params) or {}
            for req in data.get("requests") or []:
                if isinstance(req, dict):
                    yield req
            cursor = data.get("nextCursor")
            if not cursor:
                return

    def test(self) -> Dict[str, Any]:
        """{ok, error, count}: one page read, what the settings card's button says"""
        try:
            data = self._get("/api/requests", {"type": "audiobook", "take": 1}) or {}
        except ReadMeABookError as e:
            return {"ok": False, "error": str(e)}
        counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
        return {"ok": True, "error": None, "counts": counts}


def request_book(req: Dict[str, Any]) -> Dict[str, Any]:
    """the book a request names, in the shape the audiobook side reads
    (asin, title, author_names, narrator_names, cover_url, ...)"""
    book = req.get("audiobook") if isinstance(req.get("audiobook"), dict) else {}

    def names(value: Any) -> List[str]:
        if isinstance(value, list):
            return [str(v).strip() for v in value if str(v).strip()]
        return [p.strip() for p in str(value or "").split(",") if p.strip()]

    return {
        "asin": str(book.get("audibleAsin") or book.get("asin") or "").strip(),
        "title": str(book.get("title") or "").strip(),
        "author_names": names(book.get("author")),
        "narrator_names": names(book.get("narrator")),
        "cover_url": str(book.get("coverArtUrl") or ""),
        "release_date": str(book.get("year") or ""),
    }


def request_user(req: Dict[str, Any]) -> Dict[str, str]:
    """who asked: ReadMeABook's list carries the request's ``userId`` and
    ``user: {id, plexUsername}`` (src/app/api/requests/route.ts). the id is
    ReadMeABook's own and never changes, so a mapping hangs off it (#2604);
    the plex username is matched to a profile's name only when exactly one
    profile has it (#2602). a plex account id is read too in case a later
    version sends one"""
    user = req.get("user") if isinstance(req.get("user"), dict) else {}
    uid = str(user.get("id") or req.get("userId") or "").strip()
    return {"id": uid,
            "plex_id": str(user.get("plexId") or user.get("plex_id") or "").strip(),
            "username": str(user.get("username") or user.get("plexUsername") or "").strip()}
