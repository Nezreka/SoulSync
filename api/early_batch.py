"""one request for the page shell's first GETs (webui/static/early-data.js).

a cold page load asks for some thirty small things at once: badge counts,
auth probes, worker status. the browser keeps six connections to a host, so
they went out in waves, and the page's own data queued behind them. for an
admin the shell sends them here in one request instead, and each answer
streams back as its own line the moment it's ready, so one slow call holds
up only itself. the player sends its own first calls the same way, for every
profile (PLAYER_URLS), and the rows that can take seconds in a second batch
(SLOW_URLS) with fewer threads and more time.

each url runs through the whole app as its own GET, with this request's
cookies and headers: the same session, gates, permissions and refusals as
if the browser had asked. only the exact urls in the lists below, each once:
this is not a way to reach any other route or query, so a reverse proxy's
per-path rules still see every other call. never a write.

the work runs on one shared pool of WORKERS threads, and a url waits its turn
for one. a url that got none within PATIENCE_S, or isn't done by the deadline,
is answered "skipped" and its caller asks for itself, so a hung url never grows
the thread count.
"""

from __future__ import annotations

import json
import threading
import zlib
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from io import BytesIO
from time import monotonic, sleep

from flask import Blueprint, Response, current_app, request

from core.permissions import signed_in
from core.profile_context import is_admin_request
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
# no thread for this long: the browser's own six connections are faster
PATIENCE_S = 1.0
WORKERS = 6
# the player's slow rows. nothing else waits for them, so they may take their
# time: asked again they would only take it twice
SLOW_DEADLINE_S = 12.0
SLOW_WORKERS = 3

# the urls the shell asks for on every page (early-data.js SHELL), exactly,
# query and all. tests/test_early_batch.py checks the two lists match.
SHELL_URLS = frozenset({
    "/api/auth/plex/available", "/api/auth/oidc/available", "/api/auth/guest/available",
    "/api/auth/proxy", "/api/profiles/me/features",
    "/api/weather", "/api/update-check", "/api/help/status", "/api/server-activity",
    "/api/security/oidc-only", "/api/repair/status", "/api/watchlist/count",
    "/api/requests/music/counts", "/api/issues/counts", "/api/library/v2/scopes",
    "/api/artist_bubbles/hydrate", "/api/search_bubbles/hydrate", "/api/discover_downloads/hydrate",
    "/api/notifications/history?limit=50",
    "/api/video/scan/status", "/api/video/issues/counts", "/api/video/watchlist/counts",
    "/api/video/wishlist/counts", "/api/video/youtube/channels", "/api/video/requests/options",
    "/api/video/overlays/apply/status", "/api/video/collections/sync/status",
    "/api/video/collections/posters/regenerate/status", "/api/video/bulk/status",
})

# what a page of the player asks in its first second (early-data.js PLAYER and
# PLAYER_HOME), and home's rows that can take seconds (PLAYER_SLOW and
# PLAYER_HOME_SLOW). any profile, each url behind its own route's checks
PLAYER_URLS = frozenset({
    "/api/player/settings", "/api/player/setup", "/api/player/libraries", "/api/profiles",
    "/api/player/plugins", "/api/player/social", "/api/player/presence", "/api/friends",
    "/api/player/notifications?limit=50", "/api/player/guide/reminders", "/api/player/offline/settings",
    "/api/player/watchlist", "/api/video/dashboard/continue-watching", "/api/library/v2/recent-albums?limit=50",
    "/api/podcasts/watchlist", "/api/player/reviews/recent", "/api/video/prefs",
    "/api/player/guide/premieres", "/api/player/commercials/config?guide=1", "/api/player/social/inbox",
})
SLOW_URLS = frozenset({
    "/api/games/player/catalog", "/api/player/discover-playlists", "/api/player/collections",
    "/api/audiobooks/library", "/api/player/guide/favorites/now", "/api/video/discover/morelike",
    "/api/video/discover/list?key=trending_movies_today&pages=1",
    "/api/video/discover/list?key=popular_movies&pages=3",
})

# headers a caller may read off the answer
_KEEP_HEADERS = ("content-type", "cache-control", "etag", "last-modified", "vary")

# the sub-request's own: no body, no compression (the stream is answered
# as one), and nothing parsed from the outer request carried over
_DROP = ("HTTP_ACCEPT_ENCODING", "CONTENT_TYPE", "HTTP_CONTENT_TYPE", "werkzeug.request",
         "werkzeug.debug.preserve_context")

# one pool for every batch. _slots says how many of its threads are free: a
# url is only handed over when one is, so nothing sits in the pool's own queue
# behind a hung call
_pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="early-batch")
_slots = threading.BoundedSemaphore(WORKERS)
_slow_pool = ThreadPoolExecutor(max_workers=SLOW_WORKERS, thread_name_prefix="slow-batch")
_slow_slots = threading.BoundedSemaphore(SLOW_WORKERS)
_LOOK_AGAIN_S = 0.02


def create_blueprint():
    return bp


def allowed_url(url, *, admin=False, slow=False) -> bool:
    """one of the lists' urls, exactly as written. the shell's are an admin's."""
    if not isinstance(url, str):
        return False
    if slow:
        return url in SLOW_URLS
    return url in PLAYER_URLS or (admin and url in SHELL_URLS)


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


def _run_slotted(app, environ, url, slots):
    try:
        return run_one(app, environ, url)
    finally:
        slots.release()


def _line(row):
    return json.dumps(row, separators=(",", ":")) + "\n"


def _stream(app, environ, urls, slow=False):
    pool, slots = (_slow_pool, _slow_slots) if slow else (_pool, _slots)
    pending = {}
    waiting = deque(urls)
    begun = monotonic()
    end = begun + (SLOW_DEADLINE_S if slow else DEADLINE_S)
    given_up = end if slow else min(begun + PATIENCE_S, end)
    while waiting or pending:
        # each as soon as a thread is free. this used to hand over six and skip
        # the other twenty, and the browser asked for every one of them again
        while waiting and slots.acquire(blocking=False):
            url = waiting.popleft()
            try:
                pending[pool.submit(_run_slotted, app, environ, url, slots)] = url
            except RuntimeError:  # the pool is shut down (interpreter exit)
                slots.release()
                yield _line(skipped(url))
        now = monotonic()
        if waiting and now >= given_up:
            while waiting:
                yield _line(skipped(waiting.popleft()))
            continue
        if now >= end:
            break
        # threads another batch gives back are seen within a moment
        left = min(end - now, _LOOK_AGAIN_S) if waiting else end - now
        if not pending:
            if waiting:
                sleep(left)
            continue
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


def _packed(lines):
    """gzip with every line sent on its own: some of these answers are long"""
    packer = zlib.compressobj(6, zlib.DEFLATED, 31)
    for line in lines:
        yield packer.compress(line.encode("utf-8")) + packer.flush(zlib.Z_SYNC_FLUSH)
    yield packer.flush()


@bp.route(ROUTE, methods=["GET"])
@signed_in
def early_batch():
    admin = is_admin_request()
    slow = request.args.get("slow") == "1"
    urls = []
    for url in request.args.getlist("u"):
        if allowed_url(url, admin=admin, slow=slow) and url not in urls:
            urls.append(url)
    if not urls:
        return Response("", mimetype="application/x-ndjson")
    app = current_app._get_current_object()
    environ = dict(request.environ)
    lines = _stream(app, environ, urls, slow)
    packed = "gzip" in request.accept_encodings
    response = Response(_packed(lines) if packed else lines, mimetype="application/x-ndjson")
    if packed:
        response.headers["Content-Encoding"] = "gzip"
    response.headers["Vary"] = "Accept-Encoding"
    response.headers["Cache-Control"] = "no-store"
    # nginx and friends: pass each line on as it comes
    response.headers["X-Accel-Buffering"] = "no"
    return response
