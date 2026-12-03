"""one request for the page shell's first GETs (webui/static/early-data.js).

a cold page load asks for some thirty small things at once: badge counts,
auth probes, worker status. the browser keeps six connections to a host, so
they went out in waves, and the page's own data queued behind them. the
shell sends them here in one request instead, and each answer streams back
as its own line the moment it's ready, so one slow call holds up only
itself.

each url runs through the whole app as its own GET, with this request's
cookies and headers: the same session, gates, permissions and refusals as
if the browser had asked. and only the shell's own read-only status calls
(SHELL_PATHS): this is not a way to reach any other route, so a reverse
proxy's per-path rules still see every other call. never a write.
"""

from __future__ import annotations

import json
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from io import BytesIO
from time import monotonic
from urllib.parse import unquote

from flask import Blueprint, Response, current_app, request

from core.permissions import signed_in
from utils.logging_config import get_logger

logger = get_logger("early_batch")

bp = Blueprint("early_batch", __name__)

ROUTE = "/api/batch"
MAX_URLS = 40
MAX_URL_LEN = 512
# an answer bigger than this is left to the browser to fetch itself
MAX_BODY = 2 * 1024 * 1024
# the stream ends by then; anything unfinished is asked again by its caller
DEADLINE_S = 10.0
WORKERS = 6

# the paths the shell asks for on every page (early-data.js SHELL). a url
# outside this list gets no line, and its caller asks for itself.
# tests/test_early_batch.py checks early-data.js asks for nothing else.
SHELL_PATHS = frozenset({
    "/api/auth/plex/available", "/api/auth/oidc/available", "/api/auth/guest/available",
    "/api/auth/proxy", "/api/profiles/me/permissions", "/api/profiles/me/features",
    "/api/weather", "/api/update-check", "/api/help/status", "/api/server-activity",
    "/api/security/oidc-only", "/api/repair/status", "/api/watchlist/count",
    "/api/requests/music/counts", "/api/issues/counts", "/api/library/v2/scopes",
    "/api/library/v2/enabled", "/api/library/v2/import/status",
    "/api/artist_bubbles/hydrate", "/api/search_bubbles/hydrate", "/api/discover_downloads/hydrate",
    "/api/notifications/history",
    "/api/video/scan/status", "/api/video/issues/counts", "/api/video/watchlist/counts",
    "/api/video/wishlist/counts", "/api/video/youtube/channels", "/api/video/requests/options",
    "/api/video/overlays/apply/status", "/api/video/collections/sync/status",
    "/api/video/collections/posters/regenerate/status", "/api/video/bulk/status",
})

# the sub-request's own: no body, no compression (the stream is answered
# as one), and nothing parsed from the outer request carried over
_DROP = ("HTTP_ACCEPT_ENCODING", "CONTENT_TYPE", "HTTP_CONTENT_TYPE", "werkzeug.request",
         "werkzeug.debug.preserve_context")


def create_blueprint():
    return bp


def allowed_url(url) -> bool:
    """a GET this route may run: one of the shell's paths, exactly as
    written (no encoding tricks), with at most a plain query."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL_LEN:
        return False
    if "#" in url or "%" in url or "\\" in url or any(ord(ch) < 32 for ch in url):
        return False
    path = url.split("?", 1)[0]
    return path in SHELL_PATHS


def _sub_environ(environ, url):
    path, _, query = url.partition("?")
    env = {k: v for k, v in environ.items() if k not in _DROP}
    env.update({
        "REQUEST_METHOD": "GET",
        # PATH_INFO is decoded, the way the server hands it over
        "PATH_INFO": unquote(path),
        "QUERY_STRING": query,
        "CONTENT_LENGTH": "0",
        "wsgi.input": BytesIO(b""),
        "RAW_URI": url,
        "REQUEST_URI": url,
    })
    return env


def run_one(app, environ, url):
    """run one GET through the app. returns the line to stream."""
    captured = {}

    def start_response(status, headers, exc_info=None):
        captured["status"] = int(str(status).split(" ", 1)[0])
        captured["headers"] = headers
        return lambda _data: None

    try:
        # a fresh app context: g is per request, never shared with the
        # batch or the other urls
        with app.app_context():
            result = app.wsgi_app(_sub_environ(environ, url), start_response)
            try:
                body = b"".join(result)
            finally:
                close = getattr(result, "close", None)
                if close:
                    close()
    except Exception as exc:  # noqa: BLE001 - one bad url never sinks the batch
        logger.debug("batch: %s failed: %s", url, exc)
        return {"url": url, "status": 0}
    headers = {k.lower(): v for k, v in captured.get("headers", [])}
    ctype = headers.get("content-type", "")
    if (headers.get("content-encoding") or len(body) > MAX_BODY
            or not (ctype.startswith("application/json") or ctype.startswith("text/"))):
        return {"url": url, "status": 0}
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return {"url": url, "status": 0}
    return {"url": url, "status": captured.get("status", 0), "type": ctype, "body": text}


def _stream(app, environ, urls):
    pool = ThreadPoolExecutor(max_workers=min(WORKERS, len(urls)), thread_name_prefix="early-batch")
    try:
        pending = {pool.submit(run_one, app, environ, url) for url in urls}
        end = monotonic() + DEADLINE_S
        while pending:
            left = end - monotonic()
            if left <= 0:
                logger.info("batch: %d of %d urls still running at the deadline", len(pending), len(urls))
                break
            done, pending = wait(pending, timeout=left, return_when=FIRST_COMPLETED)
            for future in done:
                yield json.dumps(future.result(), separators=(",", ":")) + "\n"
    finally:
        # never wait here: a hung url finishes (or not) on its own thread
        pool.shutdown(wait=False, cancel_futures=True)


@bp.route(ROUTE, methods=["GET"])
@signed_in
def early_batch():
    urls = []
    for url in request.args.getlist("u"):
        if allowed_url(url) and url not in urls:
            urls.append(url)
    if not urls:
        return Response("", mimetype="application/x-ndjson")
    if len(urls) > MAX_URLS:
        return {"success": False, "error": f"at most {MAX_URLS} urls"}, 400
    app = current_app._get_current_object()
    environ = dict(request.environ)
    response = Response(_stream(app, environ, urls), mimetype="application/x-ndjson")
    response.headers["Cache-Control"] = "no-store"
    # nginx and friends: pass each line on as it comes
    response.headers["X-Accel-Buffering"] = "no"
    return response
