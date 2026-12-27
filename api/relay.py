"""a request answered by one of the app's own routes, in this process.

the checks, the permission rule and what else has to happen (a client that
reloads, a queue that refreshes) live in the web's route. a v1 route that
wants the same thing sends the request through the app again, with the
caller's own key, so there is one of each. an mcp tool reaches /api/v1 the
same way (api/mcp.py).
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from flask import current_app, request

from core.profile_context import KEY_RELAY

# wsgi environ mark of a request an mcp tool sent. a header can't set it
FROM_MCP = "soulsync.mcp"


def ask(method: str, path: str, raw_key: str, *, query: Optional[Dict[str, Any]] = None,
        body: Any = None, marks: Optional[Dict[str, Any]] = None) -> Tuple[Optional[Dict[str, Any]], int]:
    """(answer, status) of ``method path`` asked with this key. the answer is
    None when it wasn't a json object"""
    from core.request_watchdog import in_process_client
    resp = in_process_client(current_app).open(
        path, method=method, query_string=query or {}, json=body,
        headers={"Authorization": f"Bearer {raw_key}"},
        environ_base={"REMOTE_ADDR": request.remote_addr or "127.0.0.1", **(marks or {})}, buffered=True)
    resp.close()
    data = resp.get_json(silent=True)
    return (data if isinstance(data, dict) else None), resp.status_code


def relay(method: str, path: str, *, query: Optional[Dict[str, Any]] = None,
          body: Any = None) -> Tuple[Optional[Dict[str, Any]], int]:
    """a web route asked by the /api/v1 route that is running, as its caller"""
    from .auth import _request_api_key
    return ask(method, path, _request_api_key(), query=query, body=body, marks={KEY_RELAY: True})


def said(answer: Optional[Dict[str, Any]], status: int) -> Optional[str]:
    """why a relayed request failed, in the route's own words, or None"""
    answer = answer or {}
    if status < 400 and answer.get("success") is not False and answer.get("ok") is not False:
        return None
    error = answer.get("error")
    if isinstance(error, dict):
        error = error.get("message")
    return str(answer.get("message") or error or f"The server answered {status}.")
