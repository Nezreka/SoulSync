"""Games jobs and saved collections (#2766 #2767 #2768 #2770-#2775).

  GET  /api/games/jobs                     ?kind=&collection_id=&active=1|0&limit=
  GET  /api/games/jobs/<job_id>            one job with its report
  POST /api/games/jobs/<job_id>/pause      an index stops at the next file
  POST /api/games/jobs/<job_id>/resume     carries on from its checkpoint
  POST /api/games/jobs/<job_id>/cancel     keeps what was indexed and the report

  GET    /api/games/collections            saved collections, with their jobs
  POST   /api/games/collections            {root, name?} -> the collection (made once per folder)
  GET    /api/games/collections/<id>
  PATCH  /api/games/collections/<id>       {name?, root?, folder_map?: {folder: code | "" | null}}
  DELETE /api/games/collections/<id>       forgets the saved choices, never a record or a file
  POST   /api/games/collections/<id>/detect    look at its folders again, flag new / missing
                                                (202 while looking, 409 if a look is running)
  GET    /api/games/collections/<id>/detect    the running or last look
  POST   /api/games/collections/<id>/index     {folders?: [...]} start (or resume) indexing

  POST /api/games/dats/readiness           {systems: [...]} which catalogs are here, missing, old

Admin-only: they read server folders and change the library.
"""

from __future__ import annotations

from flask import jsonify, request

from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.jobs")


def _flag(name: str):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    return raw.lower() in ("1", "true", "yes")


def register_routes(bp):
    @bp.route("/jobs", methods=["GET"])
    @admin_only
    def games_jobs_list():
        from core.games import jobs

        from . import get_games_library

        try:
            collection_id = int(request.args["collection_id"]) if request.args.get("collection_id") else None
            limit = int(request.args.get("limit") or 50)
        except ValueError:
            return jsonify({"error": "collection_id and limit are numbers"}), 400
        return jsonify({"jobs": jobs.list_jobs(
            get_games_library(), kind=request.args.get("kind") or None,
            collection_id=collection_id, active=_flag("active"), limit=limit,
        )})

    @bp.route("/jobs/<job_id>", methods=["GET"])
    @admin_only
    def games_job_get(job_id: str):
        from core.games import jobs

        from . import get_games_library

        job = jobs.get_job(get_games_library(), job_id)
        if job is None:
            return jsonify({"error": "no such job"}), 404
        return jsonify(job)

    @bp.route("/jobs/<job_id>/<action>", methods=["POST"])
    @admin_only
    def games_job_action(job_id: str, action: str):
        from core.games import jobs

        from . import get_games_library

        fn = {"pause": jobs.pause, "resume": jobs.resume, "cancel": jobs.cancel}.get(action)
        if fn is None:
            return jsonify({"error": "pause, resume or cancel"}), 404
        job = fn(get_games_library(), job_id)
        if job is None:
            return jsonify({"error": "no such job"}), 404
        return jsonify(job)

    @bp.route("/collections", methods=["GET"])
    @admin_only
    def games_collections_list():
        from core.games.game_collections import with_state

        from . import get_games_library

        library = get_games_library()
        return jsonify({"collections": [with_state(library, c) for c in library.db.jobs.list_collections()]})

    @bp.route("/collections", methods=["POST"])
    @admin_only
    def games_collections_create():
        from core.games.game_collections import get_or_create, with_state

        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        root = str(body.get("root") or "").strip()
        if not root:
            return jsonify({"error": "enter the collection's folder, as the server sees it"}), 400
        library = get_games_library()
        collection = get_or_create(library, root, body.get("name"))
        return jsonify(with_state(library, collection))

    def _collection_or_404(collection_id: int):
        from . import get_games_library

        library = get_games_library()
        collection = library.db.jobs.get_collection(collection_id)
        if collection is None:
            return library, None, (jsonify({"error": "no such collection"}), 404)
        return library, collection, None

    @bp.route("/collections/<int:collection_id>", methods=["GET"])
    @admin_only
    def games_collection_get(collection_id: int):
        from core.games.game_collections import with_state

        library, collection, err = _collection_or_404(collection_id)
        if err:
            return err
        return jsonify(with_state(library, collection))

    @bp.route("/collections/<int:collection_id>", methods=["PATCH"])
    @admin_only
    def games_collection_update(collection_id: int):
        from core.games.game_collections import _resolved, merge_folder_map, with_state

        from . import json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        library, collection, err = _collection_or_404(collection_id)
        if err:
            return err
        fields: dict = {}
        if "root" in body or "folder_map" in body:
            from core.games import jobs

            if jobs.list_jobs(library, kind=jobs.KIND_INDEX, collection_id=collection_id, active=True, limit=1):
                # a paused job resumes with the plan it started with
                return jsonify({
                    "error": "this collection has indexing in progress or paused: finish or cancel it "
                    "before changing its folder or consoles",
                }), 409
        if isinstance(body.get("name"), str) and body["name"].strip():
            fields["name"] = body["name"].strip()
        if isinstance(body.get("root"), str) and body["root"].strip():
            root = _resolved(body["root"].strip())
            other = library.db.jobs.collection_by_root(root)
            if other is not None and other["id"] != collection_id:
                return jsonify({"error": "another collection already uses that folder"}), 409
            if root != collection["root"]:
                fields["root"] = root
                fields["folders"] = []  # a different folder: look at it afresh
        if "folder_map" in body:
            if not isinstance(body["folder_map"], dict):
                return jsonify({"error": "folder_map maps folder names to consoles"}), 400
            fields["folder_map"] = merge_folder_map(collection.get("folder_map") or {}, body["folder_map"])
        updated = library.db.jobs.update_collection(collection_id, **fields)
        return jsonify(with_state(library, updated))

    @bp.route("/collections/<int:collection_id>", methods=["DELETE"])
    @admin_only
    def games_collection_delete(collection_id: int):
        from core.games import jobs

        library, collection, err = _collection_or_404(collection_id)
        if err:
            return err
        if jobs.list_jobs(library, kind=jobs.KIND_INDEX, collection_id=collection_id, active=True, limit=1):
            return jsonify({"error": "cancel its indexing first"}), 409
        library.db.jobs.delete_collection(collection_id)
        return jsonify({"deleted": True, "id": collection_id})

    def _detect_answer(run: dict):
        if run["state"] == "running":
            return jsonify({"looking": True, "started_at": run["started_at"]}), 202
        if run["state"] == "failed":
            return jsonify({"error": run["error"]}), 500
        return jsonify(run["result"])

    @bp.route("/collections/<int:collection_id>/detect", methods=["POST"])
    @admin_only
    def games_collection_detect(collection_id: int):
        """look at the folders again, in the background: answered when done
        within a few seconds, else 202 and polled with GET. a look already
        running for this collection is never started twice (409)"""
        from core.games.game_collections import _DETECT_WAIT_S, start_detect

        library, collection, err = _collection_or_404(collection_id)
        if err:
            return err
        run, started = start_detect(library, collection)
        if not started:
            return jsonify({"error": "already looking at this collection", "looking": True}), 409
        run["done"].wait(_DETECT_WAIT_S)
        return _detect_answer(run)

    @bp.route("/collections/<int:collection_id>/detect", methods=["GET"])
    @admin_only
    def games_collection_detect_status(collection_id: int):
        from core.games.game_collections import detect_status

        run = detect_status(collection_id)
        if run is None:
            return jsonify({"error": "not looked at since the server started"}), 404
        return _detect_answer(run)

    @bp.route("/collections/<int:collection_id>/index", methods=["POST"])
    @admin_only
    def games_collection_index(collection_id: int):
        from pathlib import Path

        from core.games import jobs

        from . import json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        library, collection, err = _collection_or_404(collection_id)
        if err:
            return err
        only = body.get("folders")
        if only is not None and not (isinstance(only, list) and all(isinstance(f, str) for f in only)):
            return jsonify({"error": "folders is a list of folder names"}), 400
        if not Path(collection["root"]).is_dir():
            return jsonify({"error": f"can't reach {collection['root']}: is the drive or share mounted?"}), 400
        try:
            job = jobs.start_index(library, collection, only_folders=only or None)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(job), 202

    @bp.route("/dats/readiness", methods=["POST"])
    @admin_only
    def games_dats_readiness():
        from core.games.game_collections import catalog_readiness

        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        systems = body.get("systems")
        if not isinstance(systems, list):
            return jsonify({"error": "systems is a list of console codes"}), 400
        return jsonify({"systems": catalog_readiness(get_games_library(), [str(s) for s in systems])})
