"""Socket.IO CORS allow-list resolution + rejection logging.

What is in here:

- :func:`resolve_cors_origins` — read the user's
  ``security.cors_origins`` config setting (string, list, or unset) and
  return ``None`` (same origin only — the secure default), the literal
  ``'*'`` (wildcard, opt-in), or a list of explicit origin URLs.

- :func:`will_reject` — the rule: is this origin refused, given the
  resolved allow-list and the request's ``Origin``, ``Host`` and
  ``X-Forwarded-*`` headers.

- :func:`origin_check` — that rule in the shape engineio asks it in. It
  used to be engineio's own, with ours a copy for the log, and the copies
  went apart (#3025). Now there is one, and the refusal is logged where it
  happens. (Without the log the user just sees a half-broken UI with no
  live updates and nothing explaining why.)

- :class:`RejectionLogger` — threadsafe dedup wrapper around the warning
  emitter. Each unique origin is logged once per process so a malicious
  site repeatedly hammering the WS endpoint can't spam logs.

Pure logic, no Flask app dependency. Web_server.py hands the check to
the SocketIO init.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, List, Optional, Set, Union


# What the setting comes down to:
#
# - ``None`` → the page's own address only: ``scheme://Host``, plus
#   ``X-Forwarded-Proto://X-Forwarded-Host`` when a reverse proxy sends those
#   (Caddy and Traefik do by default). THE SECURE DEFAULT.
#
# - ``'*'`` → allow any origin. Insecure; opt-in only.
#
# - ``[origin, ...]`` → these as well. For setups whose Origin matches neither
#   the backend's Host nor any forwarded header.
#
# IMPORTANT: never hand engineio ``[]``. It means "disable CORS handling
# entirely" there, which is identical to the ``'*'`` wildcard from a security
# standpoint.
ResolvedOrigins = Union[List[str], str, None]


def resolve_cors_origins(config_manager: Any) -> ResolvedOrigins:
    """Resolve the configured Socket.IO allow-list.

    Reads ``security.cors_origins`` from ``config_manager`` and normalizes
    whatever shape the user typed (or didn't) into one of three values:

    - ``None`` (the secure default): same origin only, with automatic
      support for X-Forwarded-Host so reverse-proxy users don't need to
      configure anything.
    - ``'*'`` — literal wildcard. Allows any origin. Insecure; opt-in.
    - ``[origin, ...]`` — list of explicit origin URLs. For users behind
      a proxy that doesn't send the forwarded headers OR for custom
      contexts (Electron wrappers, browser extensions).

    Accepts the config value as either a string (comma OR newline
    separated, since the settings UI is a textarea) or a list. Anything
    else falls back to ``None`` — the secure default.
    """
    raw = config_manager.get('security.cors_origins', None) if config_manager else None
    if raw is None:
        return None
    if isinstance(raw, str):
        if not raw.strip():
            return None
        parts = [p.strip() for p in raw.replace('\n', ',').split(',')]
    elif isinstance(raw, (list, tuple)):
        # Drop non-string entries instead of stringifying — `[None]` would
        # otherwise coerce to ``['None']`` and become a junk allow-list entry.
        parts = [p.strip() for p in raw if isinstance(p, str)]
    else:
        return None
    parts = [p for p in parts if p]
    if not parts:
        return None
    if any(p == '*' for p in parts):
        return '*'
    return parts


def will_reject(
    allowed: ResolvedOrigins,
    origin: Optional[str],
    host: str,
    request_scheme: str = '',
    forwarded_host: str = '',
    forwarded_proto: str = '',
) -> bool:
    """Is this origin refused?

    The page's own address is always fine: the full ``{scheme}://{host}`` of
    the request, plus a second one from the forwarded headers when EITHER
    ``X-Forwarded-Proto`` OR ``X-Forwarded-Host`` is present (the request's
    own value stands in for the missing one). Through two proxies each header
    is a list, the first entry is the one the browser used. Comparing scheme
    matters: a TLS-terminating proxy can leave the backend seeing
    ``http://soulsync.foo`` while the browser's Origin is
    ``https://soulsync.foo``.

    No origin is no refusal: browsers always send one for what this guards,
    so that is ``curl`` and the like, which engineio lets in as well.
    """
    if allowed == '*':
        return False
    if not origin:
        return False
    if isinstance(allowed, list) and origin in allowed:
        return False

    candidates = []
    if host:
        scheme = request_scheme or 'http'
        candidates.append(f"{scheme}://{host}")
    if forwarded_host or forwarded_proto:
        f_host = forwarded_host.split(',')[0].strip() if forwarded_host else host
        if f_host:
            f_scheme = (forwarded_proto.split(',')[0].strip()
                        if forwarded_proto
                        else (request_scheme or 'http'))
            candidates.append(f"{f_scheme}://{f_host}")
    return origin not in candidates


def origin_check(allowed: ResolvedOrigins,
                 rejections: Optional['RejectionLogger'] = None) -> Union[str, Callable[..., bool]]:
    """What to hand Flask-SocketIO as ``cors_allowed_origins``.

    our own rule, not ``None`` or the list: python-engineio 4.16 stopped
    reading the forwarded headers unless told to, and every install behind an
    https proxy refused its own page (#3025). and with a list engineio checks
    only the list, so adding a second address locked out the first."""
    if allowed == '*':
        return '*'

    def accepts(origin: Optional[str], environ: Dict[str, Any]) -> bool:
        asked = (allowed, origin, environ.get('HTTP_HOST', ''), environ.get('wsgi.url_scheme', ''),
                 environ.get('HTTP_X_FORWARDED_HOST', ''), environ.get('HTTP_X_FORWARDED_PROTO', ''))
        if not will_reject(*asked):
            return True
        if rejections is not None:
            rejections.maybe_log(*asked)
        return False

    return accepts


class RejectionLogger:
    """Threadsafe dedup wrapper that logs each rejected origin only once.

    Engineio's own word on it goes to a log nobody has. Without a line in ours
    the user sees a half-broken UI (no live progress, no toasts) and has no
    idea what's wrong. :meth:`maybe_log` emits a clear warning the first time
    each unique origin is refused, telling the user where to add it.

    The dedup set is capped (default 100 unique origins) so a hostile
    actor opening connections from many distinct fake origins can't grow
    memory unbounded. When the cap is hit, a single overflow warning is
    emitted and further rejections are silently dropped until the next
    process restart (or :meth:`reset_for_tests` for tests).
    """

    DEFAULT_DEDUP_CAP = 100

    def __init__(self, logger: Any, dedup_cap: int = DEFAULT_DEDUP_CAP):
        self._logger = logger
        self._seen: Set[str] = set()
        self._lock = threading.Lock()
        try:
            self._cap = max(1, int(dedup_cap))
        except (TypeError, ValueError):
            self._cap = self.DEFAULT_DEDUP_CAP
        self._overflow_warned = False

    def maybe_log(
        self,
        allowed: ResolvedOrigins,
        origin: Optional[str],
        host: str,
        request_scheme: str = '',
        forwarded_host: str = '',
        forwarded_proto: str = '',
    ) -> bool:
        """Log a rejection warning if applicable, deduped.

        Returns ``True`` if a warning was emitted this call. Quiet for a
        request that isn't refused.
        """
        if not will_reject(allowed, origin, host, request_scheme,
                           forwarded_host, forwarded_proto):
            return False

        # Pick the message to emit (or bail) under the lock. Actual
        # logger.warning() call happens AFTER the lock releases — keeps
        # the critical section minimal and avoids holding our lock while
        # the logging framework acquires its own internal locks.
        msg: Optional[str] = None
        with self._lock:
            if origin in self._seen:
                return False
            if len(self._seen) >= self._cap:
                if self._overflow_warned:
                    return False  # Already emitted overflow notice; suppress.
                self._overflow_warned = True
                msg = (
                    f"[Socket.IO] Rejection-log dedup cache hit cap "
                    f"({self._cap} unique origins). Suppressing further "
                    f"rejection warnings this session — likely indicates "
                    f"hostile traffic or a misconfigured client. Restart "
                    f"to reset the cache."
                )
            else:
                self._seen.add(origin)
                msg = (
                    f"[Socket.IO] Rejecting live updates (WebSocket and polling) from "
                    f"origin '{origin}' (request Host='{host}'). If this is your "
                    f"reverse-proxy or custom domain, add it to "
                    f"Settings → Security → Allowed WebSocket Origins."
                )
        self._logger.warning(msg)
        return True

    def reset_for_tests(self) -> None:
        """Clear the dedup cache. Test-only."""
        with self._lock:
            self._seen.clear()
            self._overflow_warned = False


def log_startup_status(allowed: ResolvedOrigins, logger: Any) -> None:
    """Emit a one-shot startup log line describing the resolved policy.

    - For ``'*'`` (wildcard) → warning, since it's a security risk.
    - For a non-empty list → info, so the user can confirm their config
      took effect.
    - For ``None`` (same-origin default) → silent. That's the default;
      nothing noteworthy.
    """
    if allowed == '*':
        logger.warning(
            "[Socket.IO] cors_allowed_origins is set to '*' — any website can open "
            "a WebSocket to this instance. Set Settings → Security → Allowed Origins "
            "to a specific list (or leave empty for same-origin only) to lock this down."
        )
    elif allowed:
        logger.info(f"[Socket.IO] Allowed cross-origin connections from: {allowed}")
