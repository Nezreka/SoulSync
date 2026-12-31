"""Video poster proxy.

GET /api/video/poster/<kind>/<id> streams a movie/show poster from the media
server, server-side (so the Plex token / Jellyfin key never reaches the
browser). Falls back to 404 so the frontend shows its placeholder.
"""

from __future__ import annotations

from core.connect.device_access import device_playback

from flask import Response, abort, request, send_file
from werkzeug.exceptions import HTTPException, NotFound

from utils.logging_config import get_logger

logger = get_logger("video_api.poster")


def _stream_image(upstream):
    """Transfer ownership to Flask even for HEAD and early disconnects."""
    if upstream.status_code != 200:
        upstream.close()
        abort(404)
    try:
        resp = Response(upstream.iter_content(8192),
                        content_type=upstream.headers.get("Content-Type", "image/jpeg"))
        resp.headers["Cache-Control"] = "public, max-age=60, must-revalidate"
        resp.call_on_close(upstream.close)
        return resp
    except Exception:
        upstream.close()
        raise


def _req_width():
    """Optional ?w= thumbnail width (clamped) so the calendar/library don't pull
    full-size art into tiny cells. None = original."""
    try:
        w = request.args.get("w", type=int)
    except Exception:
        w = None
    if not w:
        return None
    return max(48, min(1600, w))


def _cached_file(url):
    """The shared artwork cache's copy of ``url``, or None to stream it live.

    Deliberately best-effort and silent: this is a page full of posters, and a
    cache problem should cost a cache miss, never a broken image. Honours the
    same `image_cache.enabled` switch as the music side, so one toggle governs
    both. a server that doesn't answer is a missing picture: asked again
    without the cache it's the same wait once more."""
    from core.image_cache import ImageHostUnreachable, get_image_cache
    try:
        from core.settings import config_manager
        if config_manager.get("image_cache.enabled", True) is False:
            return None
        return get_image_cache().get_url(url)
    except ImageHostUnreachable:
        abort(404)
    except Exception as exc:
        logger.debug("video art cache miss for %s: %s", url, exc)
        return None


_ART_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def _show_of_episode(episode_id):
    """the show an episode belongs to, or None"""
    from contextlib import closing
    from . import get_video_db
    with closing(get_video_db()._get_connection()) as conn:
        row = conn.execute("SELECT show_id FROM episodes WHERE id=?", (int(episode_id),)).fetchone()
    return row[0] if row else None


def still_or_show_backdrop(stream_art, show_of, episode_id):
    """an episode's still, else its show's backdrop. a just-added episode
    often has a still path the server hasn't made a picture for yet (plex
    answers 404 until it does), and a wide card with nothing in it looks
    broken (#2819): the show's backdrop is the next best wide picture"""
    try:
        return stream_art("episode", episode_id, "poster")
    except NotFound:
        pass
    show_id = show_of(episode_id)
    if not show_id:
        abort(404)
    return stream_art("show", show_id, "backdrop")


def _local_art(path):
    """a local artwork file safe to serve: an image, inside one of the video
    library folders. anything else (a path the db was made to hold that
    points at some other file on the machine) is refused. None when not."""
    import os
    try:
        from core.video.library_roots import library_roots
        from . import get_video_db
        real = os.path.realpath(str(path or ""))
        if not real.lower().endswith(_ART_EXTS) or not os.path.isfile(real):
            return None
        for root in library_roots(get_video_db()):
            base = os.path.realpath(str(root))
            if os.path.normcase(real).startswith(os.path.normcase(base).rstrip("\\/") + os.sep):
                return real
    except Exception:   # noqa: BLE001 - unreadable: not served
        logger.debug("local art refused for %s", path, exc_info=True)
    return None


def _tmdb_resize(url, w, backdrop):
    """Rewrite a TMDB image URL's size segment (/t/p/<size>/...) to a bucket near
    ``w`` so episode stills load small. Best-effort — unchanged if it doesn't match."""
    import re
    buckets = [300, 780, 1280] if backdrop else [185, 342, 500, 780]
    pick = next((b for b in buckets if w <= b), buckets[-1])
    return re.sub(r"/t/p/[^/]+/", "/t/p/w%d/" % pick, url, count=1)


def register_routes(bp):
    def _stream_art(kind, item_id, art):
        from . import get_video_db
        if kind in ("movie", "show"):
            # a kids profile's art for a title over its rating cap reads as
            # missing, like the title itself
            from .kids import library_title_allowed, video_cap
            cap = video_cap()
            if cap is not None and not library_title_allowed(get_video_db(), kind, item_id, cap):
                abort(404)
        ref = get_video_db().get_art_ref(kind, item_id, art)
        if not ref or not ref.get("poster_url"):
            abort(404)
        try:
            import requests
            w = _req_width()
            # an episode's still is 16:9 like a backdrop: sized as one, it
            # isn't fetched three times too tall and cut down (#2819)
            backdrop = art == "backdrop"
            wide = backdrop or kind == "episode"
            path = ref["poster_url"]
            if path.startswith("local:"):
                # the poster.jpg in the title's own folder, found by soulsync's
                # folder scan (core/video/disk_source.py)
                local = _local_art(path[len("local:"):])
                if local is None:
                    abort(404)
                resp = send_file(local, conditional=True)
                resp.headers["Cache-Control"] = "public, max-age=60, must-revalidate"
                return resp
            # Enrichment can store a full external URL (e.g. a TMDB season poster) —
            # stream it directly; otherwise it's a server path needing the token.
            if path.startswith("http://") or path.startswith("https://"):
                if w and "image.tmdb.org" in path:
                    path = _tmdb_resize(path, w, wide)
                # Serve through the shared disk cache. Without this the video
                # side re-fetched every poster from TMDB on EVERY request and
                # leaned entirely on the browser cache — so a hard refresh, a
                # second device, or a cleared browser cache paid for the whole
                # grid again. The music side has cached art for a while; this
                # is the same cache, so both sides share one size limit, one
                # TTL and one Clear button.
                cached = _cached_file(path)
                if cached is not None:
                    resp = send_file(cached.path, mimetype=cached.mime_type, conditional=True)
                    resp.headers["Cache-Control"] = "public, max-age=60, must-revalidate"
                    resp.headers["X-SoulSync-Image-Cache"] = cached.status
                    return resp
                return _stream_image(requests.get(path, timeout=15, stream=True))
            # Art is served from the VIDEO side's effective connection (its own
            # creds, or inherited from music) — that's where the item was scanned.
            from core.video.sources import video_plex_config, video_jellyfin_config
            source = ref.get("server_source")
            fallback = None
            if source == "plex":
                cfg = video_plex_config()
                base, token = cfg.get("base_url"), cfg.get("token")
                if not base or not token:
                    abort(404)
                base = base.rstrip("/")
                params = {"X-Plex-Token": token}
                if w:
                    # Plex photo transcoder → a right-sized JPEG instead of full art;
                    # fall back to the original if a server has transcoding disabled.
                    from urllib.parse import quote
                    h = int(w * (9 / 16 if wide else 3 / 2))
                    url = (base + "/photo/:/transcode?width=%d&height=%d&minSize=1&upscale=1&url=%s"
                           % (w, h, quote(ref["poster_url"], safe="")))
                    fallback = base + ref["poster_url"]
                else:
                    url = base + ref["poster_url"]
            elif source == "jellyfin":
                cfg = video_jellyfin_config()
                base, key = cfg.get("base_url"), cfg.get("api_key")
                if not base:
                    abort(404)
                image = "Backdrop" if backdrop else "Primary"
                url = base.rstrip("/") + f"/Items/{ref['server_id']}/Images/{image}"
                params = {"api_key": key} if key else {}
                if w:
                    params["maxWidth"] = w
                    params["quality"] = 90
            else:
                abort(404)

            # Media-server art gets the SAME disk cache the TMDB branch above has
            # had. Without it every poster in a grid re-fetches from Plex/Jellyfin
            # on EVERY page view, and only the browser cache stood between the
            # server and that cost - so a hard refresh, a second device or a
            # cleared cache paid for the whole grid again.
            #
            # That cost is not theoretical: a Plex poster transcode measures ~97ms
            # on a LAN server, a grid page renders 60 of them, and the app runs one
            # gunicorn worker with eight threads. Sixty blocking proxy fetches
            # therefore occupy every thread for the better part of a second while
            # the page's own API calls queue behind them. Caching turns the repeat
            # visit into a local file read and a 304.
            #
            # An authenticated URL is what gets cached (the token is a query param)
            # - the same thing the music side does for Navidrome covers, and the
            # cache explicitly supports LAN hosts for exactly this reason.
            full_url = url
            if params:
                from urllib.parse import urlencode
                full_url += ("&" if "?" in full_url else "?") + urlencode(params)
            cached = _cached_file(full_url)
            if cached is not None:
                resp = send_file(cached.path, mimetype=cached.mime_type, conditional=True)
                resp.headers["Cache-Control"] = "public, max-age=60, must-revalidate"
                resp.headers["X-SoulSync-Image-Cache"] = cached.status
                return resp

            upstream = requests.get(url, params=params, timeout=15, stream=True)
            if upstream.status_code != 200 and fallback:
                upstream.close()
                upstream = requests.get(fallback, params=params, timeout=15, stream=True)
            return _stream_image(upstream)
        except HTTPException:
            # an expected miss (the server has no picture there yet): a quiet 404,
            # never a traceback per view (an episode's still falls back to its show)
            raise
        except Exception:
            logger.exception("video %s proxy failed for %s/%s", art, kind, item_id)
            abort(404)

    @bp.route("/poster/<kind>/<int:item_id>", methods=["GET"])
    @device_playback
    def video_poster(kind, item_id):
        if kind == "episode":
            return still_or_show_backdrop(_stream_art, _show_of_episode, item_id)
        return _stream_art(kind, item_id, "poster")

    @bp.route("/backdrop/<kind>/<int:item_id>", methods=["GET"])
    @device_playback
    def video_backdrop(kind, item_id):
        return _stream_art(kind, item_id, "backdrop")

    def _clean_backdrop_of(db, conn, row):
        """the show's backdrop with no words in it, looked up once and saved
        (shows.banner_backdrop_url), or None: then no logo goes on"""
        import json
        import time
        from core.player import banner
        show_id, tmdb_id, tvdb_id, saved, locked_raw = row
        try:
            locked = "backdrop_url" in (json.loads(locked_raw) if locked_raw else [])
        except (TypeError, ValueError):
            locked = False

        def tmdb(ident):
            from core.video.enrichment.engine import get_video_enrichment_engine
            return get_video_enrichment_engine().clean_backdrop("show", ident)

        def fanart(ident):
            return banner.fanart_background(ident, (db.get_setting("fanart_api_key") or "").strip())

        url, store = banner.pick_backdrop(saved, locked, tmdb_id, tvdb_id, time.time(), tmdb, fanart)
        if store is not None:
            try:
                conn.execute("UPDATE shows SET banner_backdrop_url=? WHERE id=?", (store, int(show_id)))
                conn.commit()
            except Exception:   # noqa: BLE001 - looked up again next time
                logger.debug("banner backdrop not saved for show %s", show_id, exc_info=True)
        return url

    def _fetch_image(url, w):
        """an image url's bytes, through the shared art cache; None on a miss"""
        if "image.tmdb.org" in url:
            url = _tmdb_resize(url, max(w, 1280), True)
        cached = _cached_file(url)
        if cached is not None:
            with open(cached.path, "rb") as f:
                return f.read()
        import requests
        got = requests.get(url, timeout=15)
        return got.content if got.status_code == 200 else None

    @bp.route("/banner/show/<int:show_id>", methods=["GET"])
    @device_playback
    def video_show_banner(show_id):
        """the show's title logo on a backdrop with no words in it: the wide
        episode cards' picture (core/player/banner.py). no clean backdrop or
        no logo: the show's own backdrop, as it is"""
        import hashlib
        from contextlib import closing
        from core.player import banner
        from .kids import library_title_allowed, video_cap
        from . import get_video_db
        db = get_video_db()
        cap = video_cap()
        if cap is not None and not library_title_allowed(db, "show", show_id, cap):
            abort(404)
        with closing(db._get_connection()) as conn:
            row = conn.execute("SELECT id, tmdb_id, tvdb_id, banner_backdrop_url, locked_fields, logo_url "
                               "FROM shows WHERE id=?", (int(show_id),)).fetchone()
            if not row:
                abort(404)
            logo_url = row[5] or ""
            clean = _clean_backdrop_of(db, conn, tuple(row[:5])) if logo_url.startswith(("http://", "https://")) else None
        w = _req_width() or 780
        ref = db.get_art_ref("show", show_id, "backdrop") or {}
        key = (int(show_id), w, clean or ref.get("poster_url") or "", logo_url if clean else "")
        etag = hashlib.sha1(repr(key).encode("utf-8")).hexdigest()[:20]
        data = banner.cached(key)
        if data is None:
            raw = logo = None
            if clean:
                try:
                    raw = _fetch_image(clean, w)
                    logo = _fetch_image(logo_url, w)
                except Exception:   # noqa: BLE001 - the show's own backdrop instead
                    logger.debug("banner art fetch failed for show %s", show_id, exc_info=True)
                if not raw or not logo:
                    raw = logo = None
            if raw is None:
                # the show's own backdrop through the route every card uses
                # (media server token, disk cache). this request's
                # If-None-Match is for the banner, never the backdrop: without
                # it out of the way the backdrop could answer 304 with no body
                saved = {k: request.environ.pop(k) for k in ("HTTP_IF_NONE_MATCH", "HTTP_IF_MODIFIED_SINCE")
                         if k in request.environ}
                try:
                    resp = _stream_art("show", show_id, "backdrop")
                    resp.direct_passthrough = False
                    raw = resp.get_data()
                finally:
                    request.environ.update(saved)
                if resp.status_code != 200 or not raw:
                    abort(404)
            try:
                data = banner.compose(raw, logo, w)
            except Exception:   # noqa: BLE001 - a backdrop pillow can't open: send it as it is
                logger.debug("banner compose failed for show %s", show_id, exc_info=True)
                out = Response(raw, content_type="image/jpeg")
                out.headers["Cache-Control"] = "public, max-age=60, must-revalidate"
                return out
            banner.remember(key, data)
        out = Response(data, content_type="image/jpeg")
        out.set_etag(etag)
        out.headers["Cache-Control"] = "public, max-age=60, must-revalidate"
        return out.make_conditional(request)

    @bp.route("/img", methods=["GET"])
    @device_playback
    def video_img_proxy():
        """Same-origin image proxy (SSRF-safe allowlist). TMDB for accent-sampling,
        YouTube CDN (avatars/banners/thumbnails) so channel art loads reliably
        regardless of hotlink/CORS policy, and EXT.to release posters for the Fresh
        Releases board.

        EXT.to is not optional here: it serves its poster art with a
        Cross-Origin-Resource-Policy header, so the browser refuses to render it in
        an <img> on our origin at all - 'ERR_BLOCKED_BY_RESPONSE.NotSameOrigin',
        with a URL that is perfectly correct. Same-origin is the only way those
        posters can load."""
        from flask import request
        from urllib.parse import urlparse
        url = request.args.get("u", "")
        if not url.startswith("https://"):
            abort(404)
        host = (urlparse(url).hostname or "").lower()
        # image.tmdb.org + any YouTube image host (yt3/yt4.ggpht, googleusercontent, *.ytimg)
        ok = host == "image.tmdb.org" or any(
            host == s or host.endswith("." + s)
            # exact-or-subdomain, never a bare endswith: that would let
            # 'ext.to.evil.com' through the allowlist
            for s in ("ytimg.com", "ggpht.com", "googleusercontent.com", "ext.to", "extto.com"))
        if not ok:
            abort(404)
        cached = _cached_file(url)
        if cached is not None:
            resp = send_file(cached.path, mimetype=cached.mime_type, conditional=True)
            resp.headers["Cache-Control"] = "public, max-age=604800"
            resp.headers["Access-Control-Allow-Origin"] = "*"
            resp.headers["X-SoulSync-Image-Cache"] = cached.status
            return resp
        try:
            import requests
            # A browser UA — Google's image CDN (yt3/googleusercontent) 403s some
            # avatars when fetched with no User-Agent, which blanked search results.
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            }
            cookies = None
            if host == "ext.to" or host.endswith(".ext.to") or host.endswith("extto.com"):
                # ext.to's art sits behind the same Cloudflare challenge as its
                # pages: a plain GET is answered 403. Reuse the clearance
                # FlareSolverr already solved — and its UA, which the cookie is
                # bound to, so a mismatched agent invalidates it.
                from core.video.extto_search import clearance
                cookies, ua = clearance()
                if ua:
                    headers["User-Agent"] = ua
                headers["Referer"] = "https://ext.to/"
            upstream = requests.get(url, timeout=15, stream=True, headers=headers,
                                    cookies=cookies or None)
            try:
                if upstream.status_code != 200:
                    logger.debug("img proxy upstream %s for %s", upstream.status_code, url)
                    abort(404)
                ctype = upstream.headers.get("Content-Type", "image/jpeg")
                raw_data = upstream.content
            finally:
                upstream.close()
            try:
                from core.image_cache import get_image_cache
                saved = get_image_cache().store_bytes(url, raw_data, ctype)
                resp = send_file(saved.path, mimetype=saved.mime_type, conditional=True)
                resp.headers["Cache-Control"] = "public, max-age=604800"
                resp.headers["Access-Control-Allow-Origin"] = "*"
                resp.headers["X-SoulSync-Image-Cache"] = "miss"
                return resp
            except Exception as store_err:
                logger.debug("image_cache store_bytes failed for %s: %s", url, store_err)
                resp = Response(raw_data, content_type=ctype)
                resp.headers["Cache-Control"] = "public, max-age=604800"
                resp.headers["Access-Control-Allow-Origin"] = "*"
                return resp
        except HTTPException:
            raise   # our own abort(404) above — already handled, don't re-log it
        except Exception:
            logger.exception("video image proxy failed for %s", url)
            abort(404)

    @bp.route("/poster/options/<kind>/<int:tmdb_id>", methods=["GET"])
    def video_poster_options(kind, tmdb_id):
        """Candidate posters for a title (the poster manager grid). Keyed by TMDB id
        so it works for a library item or a fresh search hit alike."""
        from flask import jsonify
        if kind not in ("movie", "show"):
            return jsonify({"posters": []}), 400
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            posters = get_video_enrichment_engine().poster_options(kind, tmdb_id) or []
        except Exception:
            logger.exception("poster options failed for %s %s", kind, tmdb_id)
            posters = []
        return jsonify({"posters": posters})

    @bp.route("/poster/set", methods=["POST"])
    def video_set_poster():
        """Change a movie/show poster: write the chosen image into the item's folder
        as poster.jpg (the server picks it up on its own scan), point the local DB at
        it so it shows immediately, and best-effort push it straight to the media
        server + nudge a rescan.

        Body: {kind: 'movie'|'show', id: <library id>, poster_url: <http(s) image>}.
        Everything after the image fetch is best-effort — a poster still changes even
        if the folder is a container path we can't reach or the server upload API fails;
        the next scan reconciles whatever we couldn't do here."""
        from flask import jsonify, request
        from . import get_video_db
        from core.video.sources import refresh_video_server_sections, set_video_poster

        data = request.get_json(silent=True) or {}
        kind = str(data.get("kind") or "").lower()
        item_id = data.get("id")
        poster_url = str(data.get("poster_url") or "").strip()

        if kind not in ("movie", "show"):
            return jsonify({"ok": False, "error": "kind must be 'movie' or 'show'"}), 400
        if not (poster_url.startswith("http://") or poster_url.startswith("https://")):
            return jsonify({"ok": False, "error": "poster_url must be an http(s) image URL"}), 400
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "id must be an integer"}), 400

        db = get_video_db()
        target = db.poster_set_target(kind, item_id)
        if not target:
            return jsonify({"ok": False, "error": "Item not found"}), 404

        # Fetch the chosen poster once, server-side (so the browser never has to).
        # This is the only genuine failure — everything after is best-effort.
        try:
            import requests
            r = requests.get(poster_url, timeout=20)
            r.raise_for_status()
            img_bytes = r.content
        except Exception as e:
            logger.exception("set_poster: failed to fetch %s", poster_url)
            return jsonify({"ok": False, "error": "Couldn't fetch that image: %s" % e}), 502

        # (1) Best-effort — drop poster.jpg into the item's folder; the server picks
        # this up on its own scan (this is the primary path).
        wrote_folder = False
        path = target.get("path")
        if path:
            try:
                import os
                if os.path.isdir(path):
                    with open(os.path.join(path, "poster.jpg"), "wb") as f:
                        f.write(img_bytes)
                    wrote_folder = True
            except Exception:
                logger.warning("set_poster: folder write skipped for %s", path, exc_info=True)

        # (2) Best-effort — show it now; the next scan reconciles with the server.
        db.set_item_poster_url(kind, item_id, poster_url)

        # (3) Best-effort — push straight to the server so it changes without waiting
        # for a scan (nice-to-have; the server will get it from poster.jpg regardless).
        pushed_server = False
        if target.get("server_id"):
            try:
                pushed_server = bool(set_video_poster(
                    target["server_id"], image_bytes=img_bytes, kind=kind).get("ok"))
            except Exception:
                logger.warning("set_poster: server upload skipped", exc_info=True)

        # (4) Best-effort — nudge the server to re-read the section.
        try:
            refresh_video_server_sections(kind)
        except Exception:
            logger.warning("set_poster: rescan nudge failed", exc_info=True)

        return jsonify({"ok": True, "wrote_folder": wrote_folder, "pushed_server": pushed_server})
