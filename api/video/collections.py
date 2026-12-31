"""Collections API (Collection Studio) — CRUD + live preview + sync for the
SoulSync-managed movie/show collections. Admin-only (gated in __init__.py).

    GET    /api/video/collections                 -> {collections:[...]}   (gallery)
    POST   /api/video/collections                 -> {ok,id}               (create)
    GET    /api/video/collections/<id>            -> {collection:{...}}     (full)
    PUT    /api/video/collections/<id>            -> {ok}                   (patch)
    DELETE /api/video/collections/<id>            -> {ok}
    POST   /api/video/collections/<id>/duplicate  -> {ok,id}
    GET    /api/video/collections/fields          -> {fields,suggestions}   (rule builder)
    GET    /api/video/collections/presets         -> {packs:[...]}          (easy setup)
    POST   /api/video/collections/presets/apply   -> {ok,created,skipped}   (batch create)
    GET    /api/video/collections/<id>/poster     -> image/jpeg             (generated art)
    POST   /api/video/collections/<id>/poster/generate -> {ok,poster_url}   (render one, mode auto|collage)
    POST   /api/video/collections/posters/regenerate -> {ok,total}          (refresh ALL owned art)
    GET    /api/video/collections/server          -> {collections:[...]}    (all ON the server)
    POST   /api/video/collections/server/delete   -> {ok,total}             (start bulk cleanup job)
    GET    /api/video/collections/server/delete/status -> job state         (polling fallback)
    POST   /api/video/collections/server/adopt    -> {ok,total}             (manage existing collections, in the background)
    GET    /api/video/collections/server/adopt/status -> the adopt job's state
    POST   /api/video/collections/convert/plan    -> {ok,total}             (what a rule would change, changes nothing)
    POST   /api/video/collections/convert         -> {ok,total}             (give server collections a rule, in place)
    GET    /api/video/collections/convert/status  -> job state + results    (?since=N: only the newer ones)
    GET    /api/video/collections/convert/history -> {items:[...]}          (what can be undone)
    POST   /api/video/collections/convert/undo    -> {ok,total}
    POST   /api/video/collections/bulk            -> {ok,updated}           (many into a group, or on/off)
    GET    /api/video/collections/order           -> {server,collections}   (the server's own order + headings)
    POST   /api/video/collections/order/refresh   -> {ok,count}
    PUT    /api/video/collections/headings        -> {ok}                   (say what is a heading)
    POST   /api/video/collections/kometa/folder   -> {ok,files}             (YAML of a Kometa folder, for the review)
    GET    /api/video/collections/artwork/default -> {default}              (adopted collections' art source)
    PUT    /api/video/collections/artwork/default -> {ok,default}
    POST   /api/video/collections/artwork/server/preview -> {ok,items,counts} (what a refresh would do)
    POST   /api/video/collections/artwork/server/refresh -> {ok}             (start the refresh job)
    GET    /api/video/collections/artwork/server/status  -> job state        (polling fallback)
    POST   /api/video/collections/preview         -> {ok,count,sample,...}  (live preview)
    POST   /api/video/collections/<id>/sync       -> {ok,...}               (Sync now, one)
    POST   /api/video/collections/sync            -> {ok,started}           (start sync-all job)
    GET    /api/video/collections/sync/status     -> job state              (bell seed / polling)
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.collections")

_UPDATABLE = ("name", "kind", "media_type", "definition", "poster_url", "summary",
              "sort_order", "sync_mode", "pinned", "wishlist_missing", "enabled",
              "window_start", "window_end", "collection_mode", "art_source",
              "custom_poster_url", "shelf")

# where a collection's art comes from (core/video/collections/server_art.py);
# "default" clears the override
_ART_SOURCES = ("default", "follow", "auto", "generated", "custom")

_MODES = ("", "default", "hide", "hideItems", "showItems")

# what a definition carries besides its rule: that the collection was on the
# server first, the one library it keeps to, and the list's order. An editor that
# sends a new rule without them doesn't mean to drop them (#2966)
_CARRIED = ("keep_server_art", "server_library", "rank_order")

# a collection's own home row and guide channel: true, false, or null for the
# default its kind gets (core/player/collections.default_placement)
_PLACEMENT = ("show_on_home", "show_in_guide")


def _placement_in(d, key):
    """what the editor sent for a placement switch: True/False, "default" for
    null, or None when it wasn't sent (or was junk)"""
    if key not in d:
        return None
    v = d[key]
    if v is None or v == "default":
        return "default"
    # an export carries the stored 0/1
    return bool(v) if isinstance(v, (bool, int)) and v in (0, 1) else None


def _with_placement(row):
    """the effective home and guide switches, whether each was chosen, and
    what the default would be, so the editor can show "default (on)"."""
    from core.player.collections import placement, group_of
    row.update(placement(row))
    row["group"] = group_of(row)
    return row


def _clean_md(v):
    """A seasonal-window value: valid 'MM-DD' passes, '' clears, junk → ''."""
    import re
    v = (str(v).strip() if v is not None else "")
    return v if re.match(r"^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$", v) else ""


def _sample_members(rows, limit=24):
    return [{"id": r.get("id"), "title": r.get("title"), "year": r.get("year"),
             "has_poster": bool(r.get("poster_url")), "tmdb_id": r.get("tmdb_id")}
            for r in rows[:limit]]


def register_routes(bp):
    @bp.route("/collections", methods=["GET"])
    def collections_list():
        from . import get_video_db
        from core.video.collections.sync import in_season
        try:
            db = get_video_db()
            # Drain the franchise-id backlog off-request whenever Collection Studio opens
            # (not just the presets browse) so franchise packs stop under-reporting. It's a
            # single-flight background thread that no-ops once the backlog is empty.
            try:
                from core.video.collections.presets import kick_franchise_backfill
                kick_franchise_backfill(db)
            except Exception:   # noqa: BLE001 - a heal-nicety must never block the list
                logger.debug("franchise backfill kick failed", exc_info=True)
            rows = db.list_collection_definitions(with_definition=True)
            from core.video.collections.shelves import SHELVES, put_on_shelves
            put_on_shelves(rows, db.collection_name_hints())
            from core.video.collections.server_art import enrich, get_default
            art_default = get_default(db)
            for r in rows:
                enrich(r, art_default)
                # Only meaningful when a window is set; None = not seasonal.
                r["in_season"] = in_season(r) if (r.get("window_start") and r.get("window_end")) else None
                _with_placement(r)
                r.pop("definition", None)   # the gallery is light rows, the editor GETs the full one
            return jsonify({"collections": rows,
                            "shelves": [{"id": i, "title": t} for i, t in SHELVES]})
        except Exception:
            logger.exception("list collections failed")
            return jsonify({"collections": [], "error": "Failed to load collections"}), 500

    @bp.route("/collections", methods=["POST"])
    def collections_create():
        from . import get_video_db
        d = request.get_json(silent=True) or {}
        try:
            cid = get_video_db().create_collection_definition(
                d.get("name") or "Untitled collection",
                kind=d.get("kind", "smart"), media_type=d.get("media_type", "movie"),
                definition=d.get("definition"), poster_url=d.get("poster_url"),
                summary=d.get("summary"), sort_order=d.get("sort_order", "release"),
                sync_mode=d.get("sync_mode", "sync"), pinned=bool(d.get("pinned")),
                wishlist_missing=bool(d.get("wishlist_missing")),
                enabled=False if d.get("enabled") is False else True,
                window_start=_clean_md(d.get("window_start")),
                window_end=_clean_md(d.get("window_end")),
                collection_mode=(d.get("collection_mode") if d.get("collection_mode") in _MODES else None),
                show_on_home=_placement_in(d, "show_on_home"),
                show_in_guide=_placement_in(d, "show_in_guide"),
                custom_poster_url=d.get("custom_poster_url") or None, shelf=d.get("shelf"))
            if cid is None:
                return jsonify({"ok": False, "error": "Could not create collection"}), 500
            if d.get("art_source") in _ART_SOURCES and d.get("art_source") != "default":
                get_video_db().update_collection_definition(cid, art_source=d["art_source"])
            # Art is default-on: a poster-less collection gets its collage
            # rendered off-request (regenerate any time from the editor).
            if not d.get("poster_url") and not d.get("custom_poster_url"):
                _generate_posters_async([cid])
            return jsonify({"ok": True, "id": cid})
        except Exception:
            logger.exception("create collection failed")
            return jsonify({"ok": False, "error": "Could not create collection"}), 500

    @bp.route("/collections/<int:cid>", methods=["GET"])
    def collections_get(cid):
        from . import get_video_db
        from core.video.collections.server_art import enrich, get_default
        db = get_video_db()
        c = db.get_collection_definition(cid)
        if not c:
            return jsonify({"error": "not found"}), 404
        ledger = db.get_collection_sync(cid) or {}
        c["linked"] = bool(ledger.get("server_id"))
        return jsonify({"collection": _with_placement(enrich(c, get_default(db)))})

    @bp.route("/collections/<int:cid>", methods=["PUT"])
    def collections_update(cid):
        from . import get_video_db
        d = request.get_json(silent=True) or {}
        fields = {k: d[k] for k in _UPDATABLE if k in d}
        if "shelf" in fields and fields["shelf"] is None:
            fields["shelf"] = ""        # back to the group it's worked out to be in
        for w in ("window_start", "window_end"):
            if w in fields:
                fields[w] = _clean_md(fields[w])
        if "collection_mode" in fields and fields["collection_mode"] not in _MODES:
            fields.pop("collection_mode")
        if "art_source" in fields and fields["art_source"] not in _ART_SOURCES:
            return jsonify({"ok": False, "error": "unknown artwork source"}), 400
        for key in _PLACEMENT:
            v = _placement_in(d, key)
            if v is not None:
                fields[key] = v
        try:
            db = get_video_db()
            if isinstance(fields.get("definition"), dict):
                was = (db.get_collection_definition(cid) or {}).get("definition") or {}
                fields["definition"] = {**{k: was[k] for k in _CARRIED if k in was}, **fields["definition"]}
            return jsonify({"ok": db.update_collection_definition(cid, **fields)})
        except Exception:
            logger.exception("update collection %s failed", cid)
            return jsonify({"ok": False, "error": "Could not update collection"}), 500

    @bp.route("/collections/<int:cid>", methods=["DELETE"])
    def collections_delete(cid):
        from . import get_video_db
        db = get_video_db()
        # Drop our definition + ledger; the server collection is left in place
        # (the user can remove it) — we never auto-delete server objects.
        from core.video.collections.sync import forget_fed
        db.delete_collection_sync(cid)
        forget_fed(db, cid)
        ok = db.delete_collection_definition(cid)
        if ok:
            # its cached art goes with it: the generated poster and the
            # server poster (an id can be reused by the next collection)
            from core.video.collections import poster_gen, server_art
            try:
                poster_gen.poster_path(cid).unlink(missing_ok=True)
            except OSError:
                logger.debug("removing the generated poster of %s failed", cid, exc_info=True)
            server_art.forget(cid)
        return jsonify({"ok": ok})

    @bp.route("/collections/bulk", methods=["POST"])
    def collections_bulk():
        """One change to many: {ids, shelf} puts them in a group ("" or null
        takes them out again), {ids, enabled} turns them on or off."""
        from . import get_video_db
        d = request.get_json(silent=True) or {}
        try:
            ids = [int(i) for i in d.get("ids") or []]
        except (TypeError, ValueError):
            ids = []
        fields = {}
        if "shelf" in d:
            fields["shelf"] = d["shelf"] or ""
        if isinstance(d.get("enabled"), bool):
            fields["enabled"] = d["enabled"]
        if not ids or not fields:
            return jsonify({"ok": False, "error": "ids and a change are required"}), 400
        try:
            return jsonify({"ok": True, "updated": get_video_db().update_collection_definitions(ids, **fields)})
        except Exception:
            logger.exception("changing %s collections failed", len(ids))
            return jsonify({"ok": False, "error": "Could not change them"}), 500

    # ── the server's own order and headings (#2942) ───────────────────────────
    @bp.route("/collections/order", methods=["GET"])
    def collections_order():
        """The server's collections in its order, as last listed, with the ones
        read as headings."""
        from . import get_video_db
        from core.video.collections.sync import get_collection_source
        src = get_collection_source()
        rows = get_video_db().list_server_collection_order(src.server_name) if src else []
        return jsonify({"server": src.server_name if src else None, "collections": rows})

    @bp.route("/collections/order/refresh", methods=["POST"])
    def collections_order_refresh():
        from . import get_video_db
        from core.video.collections.shelves import refresh_order
        from core.video.collections.sync import get_collection_source
        src = get_collection_source()
        if src is None or not hasattr(src, "list_collections"):
            return jsonify({"ok": False, "error": "No video server configured (or it can't do collections)"}), 400
        try:
            return jsonify({"ok": True, "count": refresh_order(get_video_db(), src)})
        except Exception:
            logger.exception("reading the server's collection order failed")
            return jsonify({"ok": False, "error": "Could not read collections from the server"}), 502

    @bp.route("/collections/headings", methods=["PUT"])
    def collections_heading():
        """{server_id, heading: true | false | null}: say whether one of the
        server's collections is a heading. null goes by how it looks again."""
        from . import get_video_db
        from core.video.collections.sync import get_collection_source
        d = request.get_json(silent=True) or {}
        src = get_collection_source()
        if src is None or not d.get("server_id") or not isinstance(d.get("heading"), (bool, type(None))):
            return jsonify({"ok": False, "error": "server_id and heading are required"}), 400
        return jsonify({"ok": get_video_db().mark_collection_heading(
            src.server_name, str(d["server_id"]), d.get("heading"))})

    @bp.route("/collections/<int:cid>/duplicate", methods=["POST"])
    def collections_duplicate(cid):
        from . import get_video_db
        db = get_video_db()
        nid = db.duplicate_collection_definition(cid)
        if nid is None:
            return jsonify({"ok": False, "error": "Could not duplicate"}), 500
        copy = db.get_collection_definition(nid) or {}
        if not copy.get("poster_url") and not copy.get("custom_poster_url"):
            # a hand-set url stays, generated art re-renders
            _generate_posters_async([nid])
        return jsonify({"ok": True, "id": nid})

    @bp.route("/collections/fields", methods=["GET"])
    def collections_fields():
        from . import get_video_db
        from core.video.collections.smart_filter import field_schema
        mt = request.args.get("media_type", "movie")
        mt = "show" if mt in ("show", "shows", "tv", "series") else "movie"
        genres = []
        try:
            for g in (get_video_db().top_owned_genres(mt, limit=40) or []):
                genres.append(g.get("name") if isinstance(g, dict) else g)
        except Exception:
            logger.debug("genre suggestions failed", exc_info=True)
        return jsonify({"media_type": mt, "fields": field_schema(mt),
                        "suggestions": {"genre": [g for g in genres if g]}})

    @bp.route("/collections/presets/catalog", methods=["GET"])
    def collections_presets_catalog():
        """Pack identities only (no DB, no network) — the browser paints these
        instantly as skeletons while the full expansion loads."""
        from core.video.collections.presets import pack_catalog
        mt = request.args.get("media_type", "movie")
        mt = "show" if mt in ("show", "shows", "tv", "series") else "movie"
        return jsonify({"media_type": mt, "packs": pack_catalog(mt)})

    # Full-expansion cache: on a big library the aggregate queries take seconds,
    # and the counts barely move between clicks — serve the cached payload for
    # 10 min with FRESH exists-marking (that's the part that changes on apply).
    _preset_cache: dict = {}
    _PRESET_TTL = 600

    def _remark_exists(db, mt, packs):
        try:
            existing = {" ".join((c.get("name") or "").split()).casefold()
                        for c in db.list_collection_definitions() or []
                        if (c.get("media_type") or "movie") == mt}
        except Exception:
            existing = set()
        for p in packs:
            for e in p.get("entries") or []:
                e["exists"] = " ".join((e.get("name") or "").split()).casefold() in existing

    @bp.route("/collections/presets", methods=["GET"])
    def collections_presets():
        import time as _time
        from . import get_video_db
        from core.video.collections.list_sources import build_list_fetcher
        from core.video.collections.presets import list_packs
        mt = request.args.get("media_type", "movie")
        mt = "show" if mt in ("show", "shows", "tv", "series") else "movie"
        try:
            db = get_video_db()
            hit = _preset_cache.get(mt)
            if hit and (_time.monotonic() - hit["ts"]) < _PRESET_TTL:
                _remark_exists(db, mt, hit["packs"])
                return jsonify({"media_type": mt, "packs": hit["packs"]})
            if mt == "movie":
                # Drain the franchise-id backlog off-request so the Franchises
                # pack stops under-reporting (the lazy 20-per-Discover-visit
                # backfill starves it on older libraries).
                from core.video.collections.presets import kick_franchise_backfill
                kick_franchise_backfill(db)
            # The fetcher powers the remote packs' live "owned / chart size"
            # counts (engine-cached; a failed fetch degrades to count=None).
            packs = list_packs(db, mt, fetcher=build_list_fetcher(db))
            _preset_cache[mt] = {"ts": _time.monotonic(), "packs": packs}
            return jsonify({"media_type": mt, "packs": packs})
        except Exception:
            logger.exception("preset browse failed")
            return jsonify({"media_type": mt, "packs": [], "error": "Failed to load presets"}), 500

    @bp.route("/collections/presets/apply", methods=["POST"])
    def collections_presets_apply():
        from . import get_video_db
        from core.video.collections.presets import apply_pack
        d = request.get_json(silent=True) or {}
        mt = "show" if d.get("media_type") in ("show", "shows", "tv", "series") else "movie"
        pack = str(d.get("pack") or "")
        keys = d.get("keys") or []
        if not pack or not isinstance(keys, list) or not keys:
            return jsonify({"ok": False, "error": "pack and keys are required"}), 400
        try:
            from core.video.collections.list_sources import build_list_fetcher
            db = get_video_db()
            r = apply_pack(db, pack, mt, keys,
                           wishlist_missing=bool(d.get("wishlist_missing", False)),
                           fetcher=build_list_fetcher(db))
            _generate_posters_async([c["id"] for c in r["created"]])
            return jsonify({"ok": True, "created": r["created"], "skipped": r["skipped"]})
        except Exception:
            logger.exception("preset apply failed (%s)", pack)
            return jsonify({"ok": False, "error": "Could not create collections"}), 500

    def _generate_posters_async(ids):
        """Collage posters for freshly-applied preset collections, off-request —
        each needs member resolution + up to 4 poster fetches, so a big pack
        would otherwise hang the apply call. Best-effort: cards show art as the
        renders land (the gallery serves whatever exists at read time)."""
        if not ids:
            return
        from . import get_video_db
        db, todo = get_video_db(), list(ids)

        def run():
            try:
                from core.video.collections.poster_gen import generate_for_definitions
                generate_for_definitions(db, todo)
            except Exception:
                logger.exception("preset poster generation failed")

        import threading
        threading.Thread(target=run, name="collection-poster-gen", daemon=True).start()

    @bp.route("/collections/posters/regenerate", methods=["POST"])
    def collections_posters_regenerate():
        """Re-render EVERY collection's artwork with the current pipeline
        (context art first) in the background — only touches generated posters
        and poster-less collections; hand-set poster URLs are never clobbered.
        The next sync pushes the refreshed art (the ?v hash changes)."""
        from . import get_video_db
        from core.video.collections.poster_gen import kick_regenerate_all
        r = kick_regenerate_all(get_video_db())
        if not r.get("ok"):
            return jsonify(r), 409
        return jsonify(r)

    @bp.route("/collections/posters/regenerate/status", methods=["GET"])
    def collections_posters_regenerate_status():
        from core.video.collections.poster_gen import artwork_status
        return jsonify(artwork_status())

    @bp.route("/collections/<int:cid>/poster", methods=["GET"])
    def collections_poster(cid):
        from flask import Response
        from core.video.collections.poster_gen import read_poster
        from core.video.collections.server_art import image_mimetype, read_server_art
        server = request.args.get("art") == "server"
        data = read_server_art(cid) if server else read_poster(cid)
        if not data:
            return jsonify({"error": "no server poster" if server else "no generated poster"}), 404
        resp = Response(data, content_type=(image_mimetype(data) if server else None) or "image/jpeg")
        # Immutable-friendly: the URL carries a content hash (?v=), so a
        # regenerate lands on a fresh URL and this can cache hard.
        resp.headers["Cache-Control"] = "public, max-age=604800"
        return resp

    @bp.route("/collections/<int:cid>/poster/generate", methods=["POST"])
    def collections_poster_generate(cid):
        """Render this collection's artwork. mode 'auto' (default) uses the
        subject's real TMDB art when it has one (franchise/universe title art,
        a director's portrait); 'collage' forces the member-poster collage."""
        from . import get_video_db
        from core.video.collections.poster_gen import generate_for_definition
        db = get_video_db()
        c = db.get_collection_definition(cid)
        if not c:
            return jsonify({"ok": False, "error": "not found"}), 404
        d = request.get_json(silent=True) or {}
        mode = "collage" if d.get("mode") == "collage" else "auto"
        url = generate_for_definition(db, c, mode=mode)
        if not url:
            return jsonify({"ok": False, "error": "Could not generate a poster"}), 500
        return jsonify({"ok": True, "poster_url": url})

    @bp.route("/collections/search_owned", methods=["GET"])
    def collections_search_owned():
        """Owned-title search for the include-override picker."""
        from . import get_video_db
        mt = "show" if request.args.get("media_type") in ("show", "shows", "tv") else "movie"
        q = request.args.get("q", "")
        return jsonify({"results": get_video_db().search_owned_titles(mt, q, limit=10)})

    @bp.route("/collections/titles", methods=["GET"])
    def collections_titles():
        """Titles for override chips: ?media_type=&tmdb_ids=1,2,3."""
        from . import get_video_db
        mt = "show" if request.args.get("media_type") in ("show", "shows", "tv") else "movie"
        try:
            ids = [int(x) for x in (request.args.get("tmdb_ids") or "").split(",") if x.strip()]
        except ValueError:
            ids = []
        return jsonify({"titles": get_video_db().owned_titles_by_tmdb_ids(mt, ids)})

    @bp.route("/collections/preview", methods=["POST"])
    def collections_preview():
        from . import get_video_db
        from core.video.collections.resolver import resolve_collection
        d = request.get_json(silent=True) or {}
        defn = {"media_type": d.get("media_type", "movie"),
                "kind": d.get("kind", "smart"),
                "definition": d.get("definition") or {}}
        # Smart + franchise preview straight from the DB; remote sources (charts/
        # keywords/lists) go through the real fetcher — engine-cached, so the
        # debounced editor preview stays snappy after the first resolve.
        from core.video.collections.list_sources import build_list_fetcher
        db = get_video_db()
        res = resolve_collection(db, defn, list_fetcher=build_list_fetcher(db))
        if not res.ok:
            return jsonify({"ok": False, "error": res.error})
        return jsonify({"ok": True, "media_type": res.media_type,
                        "count": len(res.owned), "missing_count": len(res.missing),
                        "sample": _sample_members(res.owned)})

    @bp.route("/collections/<int:cid>/members", methods=["GET"])
    def collections_members(cid):
        """The resolved OWNED members (for the custom-order editor), pre-sorted
        by the definition's saved order with unlisted members after."""
        from . import get_video_db
        from core.video.collections.list_sources import build_list_fetcher
        from core.video.collections.resolver import resolve_collection
        db = get_video_db()
        c = db.get_collection_definition(cid)
        if not c:
            return jsonify({"ok": False, "error": "not found"}), 404
        res = resolve_collection(db, c, list_fetcher=build_list_fetcher(db))
        if not res.ok:
            return jsonify({"ok": False, "error": res.error})
        order = {int(t): i for i, t in enumerate((c.get("definition") or {}).get("order") or [])
                 if str(t).lstrip("-").isdigit()}
        members = [{"id": m.get("id"), "tmdb_id": m.get("tmdb_id"),
                    "title": m.get("title"), "year": m.get("year")} for m in res.owned]
        members.sort(key=lambda m: (order.get(int(m["tmdb_id"]), 10 ** 9)
                                    if m.get("tmdb_id") is not None else 10 ** 9))
        return jsonify({"ok": True, "members": members})

    @bp.route("/collections/<int:cid>/missing", methods=["GET"])
    def collections_missing(cid):
        """The titles a list collection's source has that the library doesn't —
        the acquisition view behind the preview's '+N missing' badge."""
        from . import get_video_db
        from core.video.collections.list_sources import build_list_fetcher
        from core.video.collections.resolver import resolve_collection
        db = get_video_db()
        c = db.get_collection_definition(cid)
        if not c:
            return jsonify({"ok": False, "error": "not found"}), 404
        res = resolve_collection(db, c, list_fetcher=build_list_fetcher(db))
        if not res.ok:
            return jsonify({"ok": False, "error": res.error})
        return jsonify({"ok": True, "count": len(res.missing), "missing": res.missing})

    @bp.route("/collections/<int:cid>/wishlist_missing", methods=["POST"])
    def collections_wishlist_missing(cid):
        """Wishlist a collection's missing members ON DEMAND (the browser's
        'wishlist all' / per-title buttons) — an explicit user action, so it
        works regardless of the collection's nightly wishlist toggle. Optional
        {tmdb_ids: [...]} restricts to a subset."""
        from . import get_video_db
        from core.video.collections.list_sources import build_list_fetcher
        from core.video.collections.resolver import resolve_collection
        from core.video.collections.sync import wishlist_missing_members
        db = get_video_db()
        c = db.get_collection_definition(cid)
        if not c:
            return jsonify({"ok": False, "error": "not found"}), 404
        res = resolve_collection(db, c, list_fetcher=build_list_fetcher(db))
        if not res.ok:
            return jsonify({"ok": False, "error": res.error})
        missing = res.missing
        d = request.get_json(silent=True) or {}
        if d.get("tmdb_ids"):
            want = {int(x) for x in d["tmdb_ids"] if str(x).strip().isdigit()}
            missing = [m for m in missing if int(m["tmdb_id"]) in want]
        # Explicit action: force the acquire gate open for this run only.
        # Movies → wishlist rows; shows → watchlist FOLLOWS (ended shows skip).
        added = wishlist_missing_members(db, dict(c, wishlist_missing=True), missing,
                                         refeed=True)
        return jsonify({"ok": True, "added": added,
                        "unit": "shows followed" if (c.get("media_type") == "show") else "movies"})

    @bp.route("/collections/<int:cid>/sync", methods=["POST"])
    def collections_sync_one(cid):
        from . import get_video_db
        from core.video.collections.sync import sync_one_now
        db = get_video_db()
        if not db.get_collection_definition(cid):
            return jsonify({"ok": False, "error": "not found"}), 404
        r = sync_one_now(db, cid)
        # No server configured is a client-actionable 400, not a 500.
        if not r.get("ok") and "No video server" in (r.get("error") or ""):
            return jsonify(r), 400
        return jsonify(r)

    @bp.route("/collections/sync", methods=["POST"])
    def collections_sync_all():
        """START the full sync in the background (charts fetch + default-on
        poster generation make it long-running). Progress streams over the
        'collections:sync' socket event (the bell + the studio button);
        GET .../sync/status is the polling fallback."""
        from . import get_video_db
        from core.video.collections.sync_job import start_sync_all
        r = start_sync_all(get_video_db())
        if not r.get("ok"):
            return jsonify(r), 409
        return jsonify(r)

    @bp.route("/collections/sync/status", methods=["GET"])
    def collections_sync_status():
        from core.video.collections.sync_job import status
        return jsonify(status())

    # ── portability: export / import definitions (community sharing) ──────────
    _PORTABLE = ("name", "kind", "media_type", "definition", "summary", "sort_order",
                 "sync_mode", "pinned", "wishlist_missing", "window_start", "window_end",
                 "collection_mode", "show_on_home", "show_in_guide", "shelf")

    @bp.route("/collections/export", methods=["GET"])
    def collections_export():
        """Every definition as portable JSON — no ids, no poster refs, nothing
        machine-local — so a config can be shared and imported anywhere."""
        from . import get_video_db
        db = get_video_db()
        out = []
        for light in db.list_collection_definitions() or []:
            full = db.get_collection_definition(light["id"])
            if full:
                out.append({k: full.get(k) for k in _PORTABLE})
        return jsonify({"soulsync_collections": 1, "collections": out})

    @bp.route("/collections/import", methods=["POST"])
    def collections_import():
        """Import a shared export. Existing names (per media type) are skipped —
        idempotent like preset apply; nothing is overwritten."""
        from . import get_video_db
        db = get_video_db()
        d = request.get_json(silent=True) or {}
        rows = d.get("collections")
        if not isinstance(rows, list) or not rows:
            return jsonify({"ok": False, "error": "collections are required"}), 400
        existing = {((c.get("media_type") or "movie"),
                     " ".join((c.get("name") or "").split()).casefold())
                    for c in db.list_collection_definitions() or []}
        imported, skipped = [], []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = " ".join(str(row.get("name") or "").split())
            mt = row.get("media_type") if row.get("media_type") in ("movie", "show") else "movie"
            kind = row.get("kind") if row.get("kind") in ("smart", "list") else "smart"
            if not name:
                continue
            if (mt, name.casefold()) in existing:
                skipped.append(name)
                continue
            body = dict(row["definition"]) if isinstance(row.get("definition"), dict) else {}
            # about a collection on the server it came from: that one's poster is
            # somebody's choice, and that library may not be here
            body.pop("keep_server_art", None)
            if body.get("server_library") not in db.server_library_names(mt):
                body.pop("server_library", None)
            cid = db.create_collection_definition(
                name, kind=kind, media_type=mt, definition=body,
                summary=row.get("summary"), sort_order=row.get("sort_order") or "release",
                sync_mode="append" if row.get("sync_mode") == "append" else "sync",
                # always lands off. a shared export shouldn't start downloading
                # someone else's list on your box, turn it on per collection (#1807).
                pinned=bool(row.get("pinned")), wishlist_missing=False,
                enabled=True,
                window_start=_clean_md(row.get("window_start")),
                window_end=_clean_md(row.get("window_end")),
                collection_mode=(row.get("collection_mode")
                                 if row.get("collection_mode") in _MODES else None),
                show_on_home=_placement_in(row, "show_on_home"),
                show_in_guide=_placement_in(row, "show_in_guide"),
                shelf=row.get("shelf"))
            if cid is not None:
                existing.add((mt, name.casefold()))
                imported.append({"id": cid, "name": name})
        _generate_posters_async([c["id"] for c in imported])
        return jsonify({"ok": True, "imported": imported, "skipped": skipped})

    # ── server-side collections (cleanup view) ────────────────────────────────
    @bp.route("/collections/server", methods=["GET"])
    def collections_on_server():
        """Everything that exists ON the media server right now — SoulSync-managed
        AND foreign (old Kometa runs, hand-made). Managed ones are marked via the
        sync ledger so the cleanup view can target just the foreign leftovers."""
        from . import get_video_db
        from core.video.collections.sync import get_collection_source
        src = get_collection_source()
        if src is None or not hasattr(src, "list_collections"):
            return jsonify({"ok": False, "error": "No video server configured (or it can't do collections)"}), 400
        try:
            cols = src.list_collections()
        except Exception:
            logger.exception("list server collections failed")
            return jsonify({"ok": False, "error": "Could not read collections from the server"}), 502
        # it's listed anyway: the page's order and headings come from this
        get_video_db().remember_server_collections(src.server_name, cols)
        managed = {}
        for s in get_video_db().list_collection_syncs():
            if s.get("server_source") == src.server_name and s.get("server_id"):
                managed[str(s["server_id"])] = s
        kometa_labels = {"kometa", "pmm", "plex meta manager"}
        from core.video.collections.convert import followed
        follows = followed(get_video_db())
        for c in cols:
            m = managed.get(str(c.get("server_id")))
            c["managed"] = bool(m)
            c["definition_id"] = m.get("definition_id") if m else None
            c["definition_name"] = m.get("definition_name") if m else None
            # adopted ones hold a fixed list until they're given a rule (#2966)
            c["follows"] = bool(m) and m.get("definition_id") in follows
            # Provenance: Kometa labels its collections ('Kometa'/'PMM'); smart
            # (filter-based) collections are never SoulSync's either.
            labels = {str(x).strip().lower() for x in (c.get("labels") or [])}
            c["kometa"] = bool(labels & kometa_labels) and not c["managed"]
        cols.sort(key=lambda c: (c["managed"], not c.get("kometa"), (c.get("name") or "").casefold()))
        return jsonify({"ok": True, "server": src.server_name, "collections": cols})

    @bp.route("/collections/server/delete", methods=["POST"])
    def collections_server_delete():
        """START a background bulk-delete of server collections (a Kometa purge
        can be thousands — far too long for one request). Returns {ok, total}
        immediately; progress streams over the 'collections:cleanup' socket
        event (~1/s) with GET .../delete/status as the polling fallback.
        Managed deletes clear their ledger row; definitions are never touched."""
        from . import get_video_db
        from core.video.collections.server_cleanup import start_delete
        d = request.get_json(silent=True) or {}
        ids = d.get("ids") or []
        if not isinstance(ids, list) or not ids:
            return jsonify({"ok": False, "error": "ids are required"}), 400
        r = start_delete(get_video_db(), ids)
        if not r.get("ok"):
            already = "already running" in (r.get("error") or "")
            return jsonify(r), (409 if already else 400)
        return jsonify(r)

    @bp.route("/collections/server/delete/status", methods=["GET"])
    def collections_server_delete_status():
        from core.video.collections.server_cleanup import status
        return jsonify(status())

    @bp.route("/collections/server/adopt", methods=["POST"])
    def collections_server_adopt():
        """START bringing existing server collections under SoulSync management
        (the Kometa migration path): membership snapshot + ledger binding.
        Append sync mode + the server's own poster are kept — adoption changes
        who manages the collection, not what it looks like.

        A background job like the delete above (#2939): {ok, total} at once,
        progress on 'collections:adopt' and at .../adopt/status, which keeps
        what was left alone and why when it's done. 409 while one is running."""
        from . import get_video_db
        from core.video.collections.server_cleanup import start_adopt
        d = request.get_json(silent=True) or {}
        items = d.get("items") or []
        if not isinstance(items, list) or not items:
            return jsonify({"ok": False, "error": "items are required"}), 400
        r = start_adopt(get_video_db(), items)
        if not r.get("ok"):
            return jsonify(r), (409 if "already being" in (r.get("error") or "") else 400)
        return jsonify(r)

    @bp.route("/collections/server/adopt/status", methods=["GET"])
    def collections_server_adopt_status():
        from core.video.collections.server_cleanup import adopt_status
        return jsonify(adopt_status())

    # ── a rule for a collection that's already on the server (#2966) ──────────
    def _started(r):
        return jsonify(r), (200 if r.get("ok") else 409 if r.get("busy") else 400)

    @bp.route("/collections/convert/plan", methods=["POST"])
    def collections_convert_plan():
        """START looking at server collections: {items: [{server_id, name?,
        kind?, definition?}]}. What each would follow, and what that would add
        and take out. Without a definition it's told from what the collection
        holds. Reads only; the answers are at .../convert/status."""
        from . import get_video_db
        from core.video.collections.convert import start_plan
        d = request.get_json(silent=True) or {}
        return _started(start_plan(get_video_db(), d.get("items")))

    @bp.route("/collections/convert", methods=["POST"])
    def collections_convert():
        """START giving server collections a rule or a list to follow, in place:
        {items: [{server_id, name?, kind, definition, full?, ranked?, by_hand?}]}.
        Same collection, same poster, title, text and place on the server. What
        each one was is written down first, and .../convert/undo puts it back."""
        from . import get_video_db
        from core.video.collections.convert import start_convert
        d = request.get_json(silent=True) or {}
        return _started(start_convert(get_video_db(), d.get("items")))

    @bp.route("/collections/convert/status", methods=["GET"])
    def collections_convert_status():
        from core.video.collections.convert import status
        return jsonify(status(request.args.get("since", 0, type=int)))

    @bp.route("/collections/convert/history", methods=["GET"])
    def collections_convert_history():
        from . import get_video_db
        from core.video.collections.convert import history
        return jsonify({"ok": True, "items": history(get_video_db())})

    @bp.route("/collections/convert/undo", methods=["POST"])
    def collections_convert_undo():
        from . import get_video_db
        from core.video.collections.convert import start_undo
        ids = (request.get_json(silent=True) or {}).get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            return jsonify({"ok": False, "error": "ids are required"}), 400
        return _started(start_undo(get_video_db(), ids))

    # ── artwork from the server (#2791) + the art source default (#2792) ─────
    def _art_opts(d):
        ids = d.get("ids")
        if ids is not None:
            if not isinstance(ids, list):
                return None
            try:
                ids = [int(i) for i in ids]
            except (TypeError, ValueError):
                return None
        flt = d.get("filter") if d.get("filter") in ("all", "missing", "generated") else "all"
        mt = d.get("media_type") if d.get("media_type") in ("movie", "show") else None
        return {"ids": ids, "filter": flt, "media_type": mt,
                "include_custom": bool(d.get("include_custom"))}

    @bp.route("/collections/kometa/folder", methods=["POST"])
    def collections_kometa_folder():
        """the YAML of a Kometa folder on the server, keys blanked, for the
        read-only review (core/video/collections/kometa_folder.py)"""
        from core.video.collections.kometa_folder import FolderError, read_folder
        d = request.get_json(silent=True) or {}
        try:
            resp = jsonify({"ok": True, **read_folder(str(d.get("path") or ""))})
        except FolderError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        except Exception:
            logger.exception("reading a kometa folder failed")
            return jsonify({"ok": False, "error": "Could not read that folder"}), 500
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @bp.route("/collections/artwork/default", methods=["GET"])
    def collections_art_default_get():
        from . import get_video_db
        from core.video.collections.server_art import get_default
        return jsonify({"default": get_default(get_video_db())})

    @bp.route("/collections/artwork/default", methods=["PUT"])
    def collections_art_default_put():
        """The art source adopted collections use when they have no override.
        Display only: nothing is uploaded to the server."""
        from . import get_video_db
        from core.video.collections.server_art import set_default
        d = request.get_json(silent=True) or {}
        if not set_default(get_video_db(), d.get("default")):
            return jsonify({"ok": False, "error": "default must be follow, auto or generated"}), 400
        return jsonify({"ok": True, "default": d.get("default")})

    @bp.route("/collections/artwork/server/preview", methods=["POST"])
    def collections_server_art_preview():
        """What a refresh would do, from one listing of the server (no image
        downloads, no writes)."""
        from . import get_video_db
        from core.video.collections.server_art import preview
        opts = _art_opts(request.get_json(silent=True) or {})
        if opts is None:
            return jsonify({"ok": False, "error": "ids must be a list of collection ids"}), 400
        r = preview(get_video_db(), **opts)
        if not r.get("ok"):
            return jsonify(r), 400
        return jsonify(r)

    @bp.route("/collections/artwork/server/refresh", methods=["POST"])
    def collections_server_art_refresh():
        """START the one-way refresh: re-cache each linked collection's server
        poster in the background (batched, live 'collections:server-art'
        progress, GET .../status as the fallback). Never writes to the server,
        never touches members or definitions."""
        from . import get_video_db
        from core.video.collections.server_art import start_refresh
        opts = _art_opts(request.get_json(silent=True) or {})
        if opts is None:
            return jsonify({"ok": False, "error": "ids must be a list of collection ids"}), 400
        r = start_refresh(get_video_db(), **opts)
        if not r.get("ok"):
            busy = "already running" in (r.get("error") or "")
            return jsonify(r), (409 if busy else 400)
        return jsonify(r)

    @bp.route("/collections/artwork/server/status", methods=["GET"])
    def collections_server_art_status():
        from core.video.collections.server_art import status
        return jsonify(status(with_results=request.args.get("results") == "1"))
