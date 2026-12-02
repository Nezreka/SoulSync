"""request and job ids for log lines.

a request id is set for every http request (web_server's before_request) and
a job id inside the loops that do the work: an automation run, a download
task, a repair job, one enrichment item. the structured log
(utils/structured_log.py) puts both on every line written while they're set,
so one failed download reads as one thread through the log.

contextvars, so two threads never see each other's ids. a new thread starts
with none; that's fine, the loops set their own.
"""

from __future__ import annotations

import functools
import re
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator, Optional

_req: ContextVar[Optional[str]] = ContextVar("soulsync_log_req", default=None)
_job: ContextVar[Optional[str]] = ContextVar("soulsync_log_job", default=None)

# what a proxy may hand us as X-Request-ID; anything else gets a new one
_SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_ID_PART = re.compile(r"[^A-Za-z0-9._-]+")


def new_id() -> str:
    return secrets.token_hex(6)


def clean_request_id(value: Any) -> Optional[str]:
    """a request id from a header, or None when it isn't one we'd log"""
    value = str(value or "").strip()
    return value if _SAFE_ID.match(value) else None


def request_id() -> Optional[str]:
    return _req.get()


def job_id() -> Optional[str]:
    return _job.get()


def set_request_id(value: Optional[str]):
    """sets it and returns the token for :func:`reset_request_id`"""
    return _req.set(value)


def reset_request_id(token) -> None:
    try:
        _req.reset(token)
    except (ValueError, RuntimeError):
        # a token from another context (a reused thread): just clear it
        _req.set(None)


def _part(value: Any) -> str:
    return _ID_PART.sub("-", str(value)).strip("-")[:48] or "x"


def make_job_id(kind: str, ident: Any = None, *, unique: bool = True) -> str:
    """``auto-12-3fa9c1``: the kind, what it's about, and a short random tail
    so two runs of the same thing don't share an id"""
    parts = [_part(kind)]
    if ident not in (None, ""):
        parts.append(_part(ident))
    if unique:
        parts.append(secrets.token_hex(3))
    return "-".join(parts)


@contextmanager
def job(kind: str, ident: Any = None, *, unique: bool = True) -> Iterator[str]:
    """``with job("repair", job_id):`` lines inside carry the job id. a job
    started inside another keeps its own id until it ends, then the outer
    one is back."""
    jid = make_job_id(kind, ident, unique=unique)
    token = _job.set(jid)
    try:
        yield jid
    finally:
        try:
            _job.reset(token)
        except (ValueError, RuntimeError):
            _job.set(None)


def with_job(kind: str, ident: Optional[Callable[..., Any]] = None, *, unique: bool = True):
    """decorator form of :func:`job`. ``ident`` gets the call's arguments and
    returns what the job is about; a failing ``ident`` just leaves it out.
    the function runs exactly as before."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            about = None
            if ident is not None:
                try:
                    about = ident(*args, **kwargs)
                except Exception:  # noqa: BLE001 - a log id never stops the work
                    about = None
            with job(kind, about, unique=unique):
                return fn(*args, **kwargs)
        return wrapper
    return deco


def item_ident(_self, item, *_a, **_k):
    """for an enrichment worker's ``_process_item(self, item)``: type and id"""
    if isinstance(item, dict):
        kind = item.get("type") or ""
        ident = item.get("id")
        if ident is None:
            ident = item.get("name") or ""
        return f"{kind}.{ident}" if kind else ident
    return None
