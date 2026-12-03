"""one request for the page shell's first GETs (webui/static/early-data.js).

a cold page load asks for some thirty small things at once: badge counts,
auth probes, worker status. the browser keeps six connections to a host, so
they went out in waves, and the page's own data queued behind them. for an
admin the shell sends them here in one request instead, and each answer
streams back as its own line the moment it's ready, so one slow call holds
up only itself.

each url runs through the whole app as its own GET, with this request's
cookies and headers: the same session, gates, permissions and refusals as
if the browser had asked. only the exact urls in SHELL_URLS, each once:
this is not a way to reach any other route or query, so a reverse proxy's
per-path rules still see every other call. never a write.

the work runs on one shared pool of WORKERS threads. a url that can't get a
thread right away, or isn't done by the deadline, is answered "skipped" and
its caller asks for itself, so a hung url never grows the thread count.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from io import BytesIO
from time import monotonic

from flask import Blueprint, Response, current_app, request

from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("early_batch")

bp = Blueprint("early_batch", __name__)

ROUTE = "/api/batch"
# an answer bigger than this is left to the browser to fetch itself
MAX_BODY = 2 * 1024 * 1024
# the stream ends by then and the rest is answered "skipped". short on
# purpose: a proxy that buffers the stream holds every badge until the end,
# and past this the browser asking for itself is the faster way
DEADLINE_S = 3.0
WORKERS = 6

# the urls the shell asks for on every page (early-data.js SHELL), exactly,
# query and all. tests/test_early_batch.py checks the two lists match.
SHELL_URLS = frozenset({
    "/api/auth/plex/available", "/api/auth/oidc/available", "/api/auth/guest/available",
    "/api/auth/proxy", "/api/profiles/me/features",
    "/api/weather", "/api/update-check", "/api/help/status", "/api/server-activity",
    "/api/security/oidc-only", "/api/repair/status", "/api/watchlist/count",
    "/api/requests/music/counts", "/api/issues/counts", "/api/library/v2/scopes",
    "/api/library/v2/enabled", "/api/library/v2/import/status",
    "/api/artist_bubbles/hydrate", "/api/search_bubbles/hydrate", "/api/discover_downloads/hydrate",
    "/api/notifications/history?limit=50",
    "/api/video/scan/status", "/api/video/issues/counts", "/api/video/watchlist/counts",
    "/api/video/wishlist/counts", "/api/video/youtube/channels", "/api/video/requests/options",
    "/api/video/overlays/apply/status", "/api/video/collections/sync/status",
    "/api/video/collections/posters/regenerate/status", "/api/video/bulk/status",
})

# headers a caller may read off the answer
_KEEP_HEADERS = ("content-type", "cache-control", "etag", "last-modified", "vary")

# the sub-request's own: no body, no compression (the stream is answered
# as one), and nothing parsed from the outer request carried over
_DROP = ("HTTP_ACCEPT_ENCODING", "CONTENT_TYPE", "HTTP_CONTENT_TYPE", "werkzeug.request",
         "werkzeug.debug.preserve_context")

# one pool for every batch. _slots says how many of its threads are free: a
# url is only handed over when one is, so nothing queues behind a hung call
_pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="early-batch")
_slots = threading.BoundedSemaphore(WORKERS)


def create_blueprint():
    return bp


def allowed_url(url) -> bool:
    """one of the shell's urls, exactly as written."""
    return isinstance(url, str) and url in SHELL_URLS


def _sub_environ(environ, url):
    path, _, query = url.partition("?")
    env = {k: v for k, v in environ.items() if k not in _DROP}
    env.update({
        "REQUEST_METHOD": "GET",
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": "0",
        "wsgi.input": BytesIO(b""),
        "RAW_URI": url,
        "REQUEST_URI": url,
    })
    return env


def skipped(url):
    return {"url": url, "status": 0, "skipped": True}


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
        return skipped(url)
    headers = {k.lower(): v for k, v in captured.get("headers", [])}
    ctype = headers.get("content-type", "")
    if (headers.get("content-encoding") or len(body) > MAX_BODY
            or not (ctype.startswith("application/json") or ctype.startswith("text/"))):
        return skipped(url)
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return skipped(url)
    return {
        "url": url,
        "status": captured.get("status", 0),
        "headers": {k: headers[k] for k in _KEEP_HEADERS if k in headers},
        "body": text,
    }


def _run_slotted(app, environ, url):
    try:
        return run_one(app, environ, url)
    finally:
        _slots.release()


def _line(row):
    return json.dumps(row, separators=(",", ":")) + "\n"


def _stream(app, environ, urls):
    pending = {}
    for url in urls:
        if not _slots.acquire(blocking=False):
            # every thread is busy (maybe hung): the browser asks for itself
            yield _line(skipped(url))
            continue
        try:
            pending[_pool.submit(_run_slotted, app, environ, url)] = url
        except RuntimeError:  # the pool is shut down (interpreter exit)
            _slots.release()
            yield _line(skipped(url))
    end = monotonic() + DEADLINE_S
    while pending:
        left = end - monotonic()
        if left <= 0:
            break
        done, _ = wait(list(pending), timeout=left, return_when=FIRST_COMPLETED)
        for future in done:
            pending.pop(future, None)
            yield _line(future.result())
    if pending:
        logger.info("batch: %d of %d urls still running at the deadline", len(pending), len(urls))
        # their threads finish on their own and give their slot back; the
        # browser asks for these itself
        for url in pending.values():
            yield _line(skipped(url))


@bp.route(ROUTE, methods=["GET"])
@admin_only
def early_batch():
    urls = []
    for url in request.args.getlist("u"):
        if allowed_url(url) and url not in urls:
            urls.append(url)
    if not urls:
        return Response("", mimetype="application/x-ndjson")
    app = current_app._get_current_object()
    environ = dict(request.environ)
    response = Response(_stream(app, environ, urls), mimetype="application/x-ndjson")
    response.headers["Cache-Control"] = "no-store"
    # nginx and friends: pass each line on as it comes
    response.headers["X-Accel-Buffering"] = "no"
    return response
