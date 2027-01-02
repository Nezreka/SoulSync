"""The video library manager's API (admin).

GET /api/video/manager/titles          one page of movies, shows or anime, as rows
GET /api/video/manager/files           one page of video files, as rows
GET /api/video/manager/facets          what there is to filter by, with counts
GET /api/video/manager/ids             every id the filters match ("select all")
GET /api/video/manager/rename-preview  what Rename would do to a selection
GET /api/video/manager/delete-preview  what Delete would take with it
GET /api/video/manager/move-preview    what moving a selection to a library would do
GET /api/video/manager/libraries       the libraries a title can move to
GET /api/video/manager/history         file changes, newest first (one title or all)
POST /api/video/manager/history/<id>/undo     put one change back
POST /api/video/manager/history/undo-batch    put a whole bulk run back
GET|PUT /api/video/manager/views       the saved views
GET /api/video/manager/episodes/<show> a show's episodes with their files
POST /api/video/manager/renumber/<show>  file a run of files under other episodes
GET, POST /api/video/manager/season-order/<show>  keep a show in another season order

The bulk operations go through /api/video/bulk. Admin for every method: the
rows carry file paths.
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.manager")

#: files one rename preview lists. the count of files that would change is
#: always the whole selection's
_PREVIEW_FILES = 200
_MAX_IDS = 2000
_VIEWS_KEY = "video_manager_views"


def _ids():
    raw = str(request.args.get("ids") or "")
    out = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out[:_MAX_IDS]


# which media server the video side reads from. working it out reads and
# decrypts both servers' settings, about a sixth of a second, and the manager
# asks on every page turn and every filter: the answer is kept a few seconds.
# keyed on the resolver itself, so a test that swaps it never reads another's
_server_cache: dict = {}
_SERVER_TTL = 15.0


def _active_server(db):
    import time

    from core.video import sources
    resolver = sources.resolve_video_server
    key = (id(resolver), str(getattr(db, "database_path", "")))
    hit = _server_cache.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _SERVER_TTL:
        return hit[1]
    server = resolver()
    if len(_server_cache) > 16:
        _server_cache.clear()
    _server_cache[key] = (now, server)
    return server


def _shelf_life(db, kind: str):
    """the Shelf Life job's last result for one side, ({id: {score, gate,
    gate_text}}, threshold), or (None, None) while the job is off or has stored
    nothing for that side: a score nobody refreshes would read as a live
    verdict. the manager is the admin's, so this is too."""
    from core.video import shelf_life
    sl_kind = "show" if kind in ("shows", "anime") else "movie"
    try:
        from core.video.repair.worker import get_video_repair_worker
        cfg = get_video_repair_worker().job_config("shelf_life")
        if not cfg.get("enabled") or not db.shelf_life_scored(sl_kind):
            return None, None
        stored = db.shelf_life_badges(sl_kind)
        threshold = (cfg.get("settings") or {}).get("threshold")
    except Exception:   # noqa: BLE001 - a badge never breaks the library page
        logger.debug("shelf life badges skipped", exc_info=True)
        return None, None
    try:
        threshold = int(threshold if threshold is not None else shelf_life.DEFAULT_THRESHOLD)
    except (TypeError, ValueError):
        threshold = shelf_life.DEFAULT_THRESHOLD
    return ({item_id: {"score": s["score"], "gate": s["gate"],
                       "gate_text": shelf_life.GATE_TEXT.get(s["gate"]) if s["gate"] else None}
             for item_id, s in stored.items()}, threshold)


def register_routes(bp):
    def _ctx():
        from core.video import library_manager
        from core.video.watch_scope import current_watcher

        from . import get_video_db
        db = get_video_db()
        server = _active_server(db)
        # the tab that is not open is summed up in the background, so it is
        # ready by the time it is clicked
        asked = request.args.get("kind")
        if asked in library_manager.KINDS:
            library_manager.warm(db, "shows" if asked == "movies" else "movies", server)
        return db, server, current_watcher().rows

    @bp.route("/manager/titles", methods=["GET"])
    def video_manager_titles():
        from core.video import library_manager
        try:
            db, server, watcher = _ctx()
            kind = request.args.get("kind", "movies")
            shelf, threshold = _shelf_life(db, kind)
            out = library_manager.titles(db, kind, request.args.to_dict(), server_source=server,
                                         watcher=watcher, shelf_life=shelf)
            if threshold is not None:
                out["shelf_life_threshold"] = threshold
            from .library import _display_titles
            _display_titles(db, kind, out.get("items"))
            return jsonify({"success": True, **out})
        except Exception:
            logger.exception("library manager titles failed")
            return jsonify({"success": False, "error": "Could not load the library"}), 500

    @bp.route("/manager/files", methods=["GET"])
    def video_manager_files():
        from core.video import library_manager
        try:
            db, server, _watcher = _ctx()
            return jsonify({"success": True, **library_manager.files(
                db, request.args.to_dict(), server_source=server)})
        except Exception:
            logger.exception("library manager files failed")
            return jsonify({"success": False, "error": "Could not load the files"}), 500

    @bp.route("/manager/facets", methods=["GET"])
    def video_manager_facets():
        from core.video import library_manager
        from core.video import quality_profile as qp
        from core.video.libraries import ANIME_BUILTINS, list_libraries
        try:
            db, server, watcher = _ctx()
            kind = request.args.get("kind", "movies")
            out = library_manager.facets(db, kind, server_source=server, watcher=watcher)
            title_kind = "show" if kind in ("shows", "anime") else "movie"
            # with an anime library usable the page has an Anime tab, and
            # each tab's library pick lists that side's libraries only
            anime_on = library_manager.anime_side_on(db)
            try:
                profiles = [{"id": p.get("id"), "name": p.get("name")}
                            for p in qp.list_profiles(db) if p.get("id")]
            except Exception:   # noqa: BLE001 - no named profiles is a normal install
                profiles = []
            try:
                counts = out.get("library_counts") or {}
                # titles in each library, by where their files sit (#2501): a
                # movie with a 1080p and a 4K version counts in both
                libraries = [{"id": x["id"], "name": x["name"], "count": int(counts.get(str(x["id"]), 0))}
                             for x in list_libraries(db, title_kind) if x.get("usable")
                             and (title_kind == "movie" or not anime_on
                                  or (x.get("builtin") in ANIME_BUILTINS) == (kind == "anime"))]
            except Exception:   # noqa: BLE001
                libraries = []
            return jsonify({"success": True, **out, "quality_profiles": profiles,
                            "libraries": libraries, "anime_side": anime_on})
        except Exception:
            logger.exception("library manager facets failed")
            return jsonify({"success": False, "error": "Could not load the filters"}), 500

    @bp.route("/manager/ids", methods=["GET"])
    def video_manager_ids():
        from core.video import library_manager
        try:
            db, server, watcher = _ctx()
            ids = library_manager.title_ids(db, request.args.get("kind", "movies"),
                                            request.args.to_dict(), server_source=server,
                                            watcher=watcher, cap=_MAX_IDS + 1)
            return jsonify({"success": True, "ids": ids[:_MAX_IDS],
                            "truncated": len(ids) > _MAX_IDS})
        except Exception:
            logger.exception("library manager ids failed")
            return jsonify({"success": False, "error": "Could not select the titles"}), 500

    @bp.route("/manager/rename-preview", methods=["GET"])
    def video_manager_rename_preview():
        """what Rename would do to these titles' files: each file that is not
        named by the template, with the name it would get."""
        from core.video import bulk_ops, file_ops

        from . import get_video_db
        kind = request.args.get("kind", "movie")
        ids = _ids()
        if kind not in ("movie", "show") or not ids:
            return jsonify({"success": False, "error": "kind and ids are required"}), 400
        db = get_video_db()
        # only the files in the library the page is filtered to (#2660):
        # another library's copy of the same title is left alone
        lib = request.args.get("video_library")
        lib = int(lib) if str(lib or "").isdigit() and int(lib) > 0 else None
        file_ids = [f for item_id in ids for f in bulk_ops._title_file_ids(db, kind, item_id)]
        out = file_ops.rename_preview(db, file_ids, library_id=lib, limit=_PREVIEW_FILES)
        return jsonify({"success": True, **out})

    @bp.route("/manager/delete-preview", methods=["GET"])
    def video_manager_delete_preview():
        """what deleting these titles would take with it, added up."""
        from core.video import delete_title

        from . import get_video_db
        kind = request.args.get("kind", "movie")
        ids = _ids()
        if kind not in ("movie", "show") or not ids:
            return jsonify({"success": False, "error": "kind and ids are required"}), 400
        db = get_video_db()
        titles, files, size, blocked = [], 0, 0, []
        for item_id in ids:
            try:
                plan = delete_title.plan(db, kind, item_id)
            except Exception:   # noqa: BLE001
                logger.exception("delete preview failed for %s %s", kind, item_id)
                plan = None
            if not plan:
                continue
            titles.append(plan.get("title"))
            files += int(plan.get("files") or 0)
            size += int(plan.get("size_bytes") or 0)
            if plan.get("blocked"):
                blocked.append({"title": plan.get("title"), "reason": plan["blocked"]})
        return jsonify({"success": True, "titles": len(titles), "sample": titles[:8],
                        "files": files, "size_bytes": size, "blocked": blocked})

    # ── move to another library ─────────────────────────────────────────────

    @bp.route("/manager/libraries", methods=["GET"])
    def video_manager_libraries():
        from core.video import libraries

        from . import get_video_db
        kind = "show" if request.args.get("kind") in ("show", "shows") else "movie"
        import shutil

        def free(folder):
            try:
                return shutil.disk_usage(folder).free
            except OSError:
                return None                     # a drive that is not mounted right now
        db = get_video_db()
        libs = []
        for x in libraries.list_libraries(db, kind):
            if not x.get("usable"):
                continue
            # a library can sit on many drives: each is somewhere a title can move to
            folders = [{"path": f, "primary": i == 0, "free_bytes": free(f)}
                       for i, f in enumerate(libraries.library_folders(db, x))]
            libs.append({"id": x["id"], "name": x["name"], "path": x["path"],
                         "is_default": x["is_default"], "folders": folders})
        return jsonify({"success": True, "libraries": libs})

    @bp.route("/manager/move-preview", methods=["GET"])
    def video_manager_move_preview():
        from core.video import bulk_ops

        from . import get_video_db
        kind = "show" if request.args.get("kind") in ("show", "shows") else "movie"
        try:
            library_id = int(request.args.get("library_id") or 0)
        except ValueError:
            library_id = 0
        db = get_video_db()
        folder = (request.args.get("folder") or "").strip() or None
        # one copy of one title (#2656)
        file_ids = [int(x) for x in str(request.args.get("file_ids") or "").split(",") if x.strip().isdigit()]
        files = size = copy = skipped = held = links = 0
        profile = None
        sample, error, why = [], None, {}
        for item_id in _ids():
            # by_hand: one title moved from its own page, which a padlock allows
            if request.args.get("by_hand") != "1" and db.is_hands_off(kind, item_id):
                held += 1
                continue
            plan = bulk_ops.move_plan(db, kind, item_id, library_id, folder, file_ids or None)
            if plan.get("error"):
                error = plan["error"]
                break
            files += plan["files"]
            size += plan["size_bytes"]
            copy += plan["copy_bytes"]
            links += plan.get("links_broken") or 0
            profile = plan.get("profile") or profile
            skipped += len(plan["skipped"])
            for skip in plan["skipped"]:
                why[skip["reason"]] = why.get(skip["reason"], 0) + 1
            for mv in plan["moves"]:
                if len(sample) < _PREVIEW_FILES:
                    sample.append({"from": mv["from"], "to": mv["to"]})
        if error:
            return jsonify({"success": False, "error": error}), 409
        free = None
        try:
            import shutil

            where = bulk_ops.move_root(db, kind, library_id, folder)
            free = shutil.disk_usage(where.get("root") or "").free
        except OSError:
            free = None
        return jsonify({"success": True, "files": files, "size_bytes": size, "copy_bytes": copy,
                        "skipped": skipped, "held": held, "free_bytes": free,
                        # the commonest reason a file stays put, to say it plainly
                        "skipped_why": max(why, key=why.get) if why else None,
                        "enough_room": free is None or free > copy, "moves": sample,
                        "links_broken": links, "profile": profile})

    # ── history and undo ────────────────────────────────────────────────────

    def _refresh_titles(db, titles):
        from core.video import library_manager
        by_kind = {}
        for t in titles or []:
            if t.get("kind") and t.get("item_id"):
                by_kind.setdefault("shows" if t["kind"] == "show" else "movies", []).append(
                    int(t["item_id"]))
        for kind, ids in by_kind.items():
            try:
                library_manager.refresh(db, kind, ids)
            except Exception:   # noqa: BLE001 - a stale row is not a failed undo
                logger.debug("manager refresh after undo failed", exc_info=True)

    @bp.route("/manager/history", methods=["GET"])
    def video_manager_history():
        from core.video import file_history

        from . import get_video_db
        item_id = request.args.get("id")
        try:
            out = file_history.changes(
                get_video_db(), kind=request.args.get("kind"),
                item_id=int(item_id) if str(item_id or "").isdigit() else None,
                limit=int(request.args.get("limit") or 100),
                offset=int(request.args.get("offset") or 0))
        except ValueError:
            return jsonify({"success": False, "error": "limit and offset must be numbers"}), 400
        return jsonify({"success": True, **out})

    @bp.route("/manager/history/<int:change_id>/undo", methods=["POST"])
    def video_manager_undo(change_id):
        from core.video import file_history

        from . import get_video_db
        db = get_video_db()
        res = file_history.undo(db, change_id)
        if res.get("success"):
            _refresh_titles(db, [res])
        return jsonify(res), (200 if res.get("success") else 409)

    @bp.route("/manager/history/undo-batch", methods=["POST"])
    def video_manager_undo_batch():
        from core.video import file_history

        from . import get_video_db
        batch = str((request.get_json(silent=True) or {}).get("batch") or "").strip()
        if not batch:
            return jsonify({"success": False, "error": "batch is required"}), 400
        db = get_video_db()
        res = file_history.undo_batch(db, batch)
        _refresh_titles(db, res.get("titles"))
        return jsonify(res), (200 if res.get("undone") else 409)

    # ── saved views ─────────────────────────────────────────────────────────

    @bp.route("/manager/views", methods=["GET", "PUT"])
    def video_manager_views():
        import json

        from . import get_video_db
        db = get_video_db()
        if request.method == "PUT":
            views = (request.get_json(silent=True) or {}).get("views")
            if not isinstance(views, list) or len(views) > 50:
                return jsonify({"success": False, "error": "views must be a list of up to 50"}), 400
            clean = []
            for v in views:
                name = str((v or {}).get("name") or "").strip()[:60] if isinstance(v, dict) else ""
                if not name or not isinstance(v.get("state"), dict):
                    return jsonify({"success": False,
                                    "error": "each view needs a name and a state"}), 400
                clean.append({"name": name, "state": v["state"]})
            text = json.dumps(clean)
            if len(text) > 100_000:
                return jsonify({"success": False, "error": "too much to save"}), 400
            db.set_setting(_VIEWS_KEY, text)
            return jsonify({"success": True, "views": clean})
        try:
            views = json.loads(db.get_setting(_VIEWS_KEY) or "[]")
        except ValueError:
            views = []
        return jsonify({"success": True, "views": views if isinstance(views, list) else []})

    # ── episodes and renumbering ────────────────────────────────────────────

    @bp.route("/manager/episodes/<int:show_id>", methods=["GET"])
    def video_manager_episodes(show_id):
        from core.video import library_actions

        from . import get_video_db
        return jsonify({"success": True, **library_actions.show_episodes(get_video_db(), show_id)})

    @bp.route("/manager/season-order/<int:show_id>", methods=["GET"])
    def video_manager_season_order(show_id):
        """the season order the show is kept in and the ones it could have
        (#3224). ?state=1 leaves the list out: what to ask while it changes."""
        from core.video import season_order_run as run

        from . import get_video_db
        look = run.state if request.args.get("state") else run.options
        return jsonify({"success": True, **look(get_video_db(), show_id)})

    @bp.route("/manager/season-order/<int:show_id>", methods=["POST"])
    def video_manager_season_order_set(show_id):
        """body {order_id | null}: what would happen, nothing is changed. with
        {apply: true, digest} it happens, digest being the preview's. null is
        the usual order."""
        from core.video import season_order_run as run

        from . import get_video_db
        body = request.get_json(silent=True) or {}
        order_id = body.get("order_id")
        if order_id is not None and not (isinstance(order_id, str) and order_id):
            return jsonify({"success": False, "error": "Pick an order."}), 400
        if not body.get("apply"):
            return jsonify({"success": True, **run.plan(get_video_db(), show_id, order_id)})
        res = run.start(get_video_db(), show_id, order_id, str(body.get("digest") or ""))
        return jsonify(res), (200 if res.get("success") else 409)

    @bp.route("/manager/renumber/<int:show_id>", methods=["POST"])
    def video_manager_renumber(show_id):
        """body {file_ids, season, start_episode, apply}, or {by_order: true,
        file_ids?, apply} to file them where the order the show's packs are
        numbered by has them (#3036). without apply it answers with the plan
        and changes nothing."""
        from core.video import library_actions, library_manager, pack_numbering

        from . import get_video_db
        body = request.get_json(silent=True) or {}
        db = get_video_db()
        if body.get("by_order"):
            picked = body.get("file_ids")
            if picked is not None and not (isinstance(picked, list) and all(
                    isinstance(f, int) and not isinstance(f, bool) for f in picked)):
                return jsonify({"success": False, "error": "Pick the files to move."}), 400
            plan_it, do_it, args = pack_numbering.refile_plan, pack_numbering.refile, (db, show_id, picked)
        else:
            plan_it, do_it = library_actions.renumber_plan, library_actions.renumber
            args = (db, show_id, body.get("file_ids") or [], body.get("season"),
                    body.get("start_episode"))
        if not body.get("apply"):
            plan = plan_it(*args)
            return jsonify({"success": not plan.get("error"), **plan}), \
                (409 if plan.get("error") else 200)
        try:
            res = do_it(*args)
        except Exception:
            logger.exception("renumber failed for show %s", show_id)
            return jsonify({"success": False, "error": "Renumber failed. See app.log."}), 500
        if res.get("success"):
            library_manager.refresh(db, "shows", [show_id])
        return jsonify(res), (200 if res.get("success") else 409)
