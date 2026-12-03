"""help links: a read-only token for the triage prompt.

"Copy prompt" in Problems hands an AI helper (or a person) links into the
help api. those links can't carry the admin key, so they carry their own
token instead:

- it only opens GET /api/help/* (never /api/help/triage itself, never a raw
  log download), checked in web_server's first before_request, ahead of
  every other gate
- it lasts an hour
- there's one at a time: a new prompt replaces the last token, and Revoke
  ends it now
- only its sha256 lives in memory, so a restart ends it too
- it rides in the url as ``help_token``, which the log redaction blanks

a request with the token acts as an admin for that one help route and as
nobody anywhere else.
"""

from __future__ import annotations

import hashlib
import hmac
import posixpath
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import List, Optional
from urllib.parse import urlencode

PARAM = "help_token"
HEADER = "X-Help-Token"
PREFIX = "hl_"
TTL_SECONDS = 3600
ALLOWED_PREFIX = "/api/help/"
# help routes the token never opens, GET or not
DENIED_PREFIXES = ("/api/help/triage", "/api/help/client-errors")
_METHODS = ("GET", "HEAD")

_lock = threading.Lock()
_live: dict = {"hash": None, "expires": 0.0}


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def mint(now: Optional[float] = None) -> tuple:
    """(token, expires_at epoch). the last token stops working."""
    now = time.time() if now is None else now
    raw = PREFIX + secrets.token_urlsafe(24)
    with _lock:
        _live["hash"] = _hash(raw)
        _live["expires"] = now + TTL_SECONDS
        return raw, _live["expires"]


def revoke() -> None:
    with _lock:
        _live["hash"] = None
        _live["expires"] = 0.0


def status(now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    with _lock:
        live = bool(_live["hash"]) and _live["expires"] > now
        return {"active": live, "expires_at": _iso(_live["expires"]) if live else None}


def verify(raw: str, now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    raw = str(raw or "")
    if not raw.startswith(PREFIX) or len(raw) > 100:
        return False
    with _lock:
        want, expires = _live["hash"], _live["expires"]
    if not want or expires <= now:
        return False
    return hmac.compare_digest(_hash(raw), want)


def path_allowed(method: str, path: str) -> bool:
    """what the token may open: a plain GET under /api/help/, minus the
    token's own routes"""
    if str(method or "").upper() not in _METHODS:
        return False
    path = str(path or "")
    # //, /./ and /../ aren't normalised and trusted, they're refused
    if posixpath.normpath(path) != path.rstrip("/") or "\\" in path or "%" in path:
        return False
    if not path.startswith(ALLOWED_PREFIX):
        return False
    return not any(path == p or path.startswith(p + "/") for p in DENIED_PREFIXES)


def _truthy(value) -> bool:
    return str(value or "").lower() in ("1", "true", "yes")


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def gate():
    """web_server's before_request. None for a request without the token;
    with it, a refusal, or None after marking the request as the help link
    (g.help_link_auth) so the gates after this one step aside."""
    from flask import g, jsonify, request

    raw = request.args.get(PARAM) or request.headers.get(HEADER)
    if not raw:
        return None

    def refuse(status_code: int, code: str, words: str):
        return jsonify({"success": False, "error": code, "message": words}), status_code

    if not path_allowed(request.method, request.path):
        return refuse(403, "help_token_scope", "This link only opens SoulSync's help pages.")
    if _truthy(request.args.get("raw")):
        return refuse(403, "help_token_scope", "This link only gets logs with secrets removed.")
    # one credential: never with an api key, a device token or a bearer
    if (request.headers.get("X-API-Key") or request.args.get("api_key")
            or request.headers.get("Authorization") or request.headers.get("X-Device-Token")):
        return refuse(400, "help_token_one_credential", "Send the help link's token on its own.")
    if not verify(raw):
        return refuse(401, "help_token_expired", "This help link has expired. Make a new prompt in Help, Problems.")
    g.help_link_auth = True
    g.is_admin = True
    g.can_download = False
    g.profile_id = None
    g.profile_name = "Help link"
    g.allowed_sides = "none"
    return None


# ---------------------------------------------------------------- the prompt
def link(base: str, path: str, token: str, **params) -> str:
    q = {k: v for k, v in params.items() if v not in (None, "")}
    q[PARAM] = token
    return f"{base.rstrip('/')}{path}?{urlencode(q)}"


def build_prompt(*, base: str, token: str, expires_at: str, version: str, platform: str,
                 problems: List[dict], health: Optional[dict] = None, limit: int = 8) -> str:
    """the text Copy prompt puts on the clipboard"""
    lines = [
        "Help me work out what's wrong with my SoulSync server.",
        "",
        f"SoulSync {version} on {platform}.",
    ]
    if health:
        c = health.get("counts") or {}
        lines.append(f"Health: {c.get('error', 0)} errors, {c.get('warning', 0)} warnings.")
    open_ = [p for p in problems if p.get("state") != "reviewed"][:limit]
    lines.append("")
    if open_:
        lines.append("The problems in the log, newest first:")
        for i, p in enumerate(open_, 1):
            where = f" ({p.get('src')})" if p.get("src") == "browser" else ""
            lines.append(f"{i}. [{p.get('level')}] {p.get('count')}x, last {p.get('last')}{where}: "
                         f"{str(p.get('msg') or '')[:300]}")
            lines.append(f"   lines: {link(base, '/api/help/events', token, fp=p.get('fp'))}")
    else:
        lines.append("Nothing open in the log right now.")
    lines += [
        "",
        f"These links are read only and stop working at {expires_at} (an hour):",
        f"- problems: {link(base, '/api/help/problems', token)}",
        f"- health: {link(base, '/api/help/health', token)}",
        f"- diagnostics (version, services, settings with secrets removed, recent log): "
        f"{link(base, '/api/help/bundle', token)}",
        f"- log lines: {link(base, '/api/help/events', token, level='WARNING')}"
        " (filter with fp=, req=, job=, level=, q=, limit=)",
        "",
        "How to go about it: start with the problems, open the lines for the worst one, and follow its "
        "req (one web request) or job (one download, automation run, repair job or enrichment item) "
        "with /api/help/events?req=... or ?job=... to see what led up to it. Then tell me in plain "
        "words what's wrong, what to change in SoulSync's settings or my setup to fix it, and if it "
        "looks like a bug in SoulSync, write it up as a GitHub issue I can post (no secrets, no "
        "folder names). Don't ask me for API keys or passwords.",
    ]
    return "\n".join(lines) + "\n"
