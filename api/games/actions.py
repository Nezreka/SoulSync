"""Games action endpoints: import + enrichment runs.

  POST /api/games/import            {folder, system} -> import report
  POST /api/games/enrich            {system?, force?} -> catalog counts
  POST /api/games/enrich/<game_id>  -> one game's enrichment outcome

These mutate the library or spend the user's metadata-service quota,
so they are admin-only, the posture the other sides use for management
surfaces (api/video's access table; core.profile_context.admin_only).

Import accepts a specific system or auto for all installed catalogs.
A missing/empty system is a 400
asking for one — never a silent default to some system the user did
not pick. Bodies must be JSON objects when present; anything else is
a 400, not a 500 from a .get() on a list.
"""

from __future__ import annotations

import threading

from pathlib import Path

from flask import jsonify

from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.actions")

_VALID_WORKERS = ("igdb", "screenscraper")
_worker_lock = threading.Lock()
_worker_running: dict[str, bool] = {"igdb": False, "screenscraper": False}


def _worker_status_payload(library) -> dict:
    """Status snapshot for the Games enrichment workers (IGDB + ScreenScraper).

    Mirrors Video's /api/video/enrichment/status-all shape so the dashboard
    orbs, tooltips, pause/resume clicks, and Manage Workers modal behave
    identically across Music, Video, and Games.
    """
    settings = library.settings
    # of the games you have: the catalogs list tens of thousands nobody asked
    # about, and against those the bar never moved
    owned = "SELECT DISTINCT r.game_id FROM game_owned_files o JOIN game_roms r ON r.id = o.rom_id"
    with library.db.connect() as conn:
        def count(sql: str) -> int:
            return int(conn.execute(f"SELECT COUNT(*) FROM {sql}").fetchone()[0])

        total_games = count(f"({owned})")
        igdb_matched = count(f"game_metadata WHERE igdb_id IS NOT NULL AND game_id IN ({owned})")
        igdb_no_match = count(f"game_metadata WHERE enrichment_state = 'no_match' AND game_id IN ({owned})")
        igdb_errors = count(f"game_metadata WHERE enrichment_state = 'failed' AND game_id IN ({owned})")
        ss_matched = count(f"(SELECT DISTINCT game_id FROM game_art WHERE source = 'screenscraper' "
                           f"AND game_id IN ({owned}))")

    def _entry(svc: str, enabled: bool, matched: int, not_found: int, errors: int) -> dict:
        paused = library.db.get_setting(f"worker_paused_{svc}", "0") == "1"
        with _worker_lock:
            running = bool(_worker_running.get(svc, False))
        complete = bool(enabled and not running and not paused and total_games > 0 and matched >= total_games)
        return {
            "service": svc,
            "enabled": enabled,
            "running": running,
            "paused": paused,
            "idle": complete,
            "current_item": None,
            "progress": {"games": {"matched": matched, "total": total_games}},
            "stats": {"matched": matched, "not_found": not_found, "errors": errors},
        }

    return {
        "services": {
            "igdb": _entry("igdb", bool(settings.igdb_configured), igdb_matched, igdb_no_match, igdb_errors),
            "screenscraper": _entry("screenscraper", bool(settings.screenscraper_configured), ss_matched, 0, 0),
        }
    }


def register_routes(bp):
    @bp.route("/import", methods=["POST"])
    @admin_only
    def games_import():
        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        library = get_games_library()
        folder = (body.get("folder") or library.settings.import_folder or "").strip()
        if not folder:
            return jsonify({
                "error": "a folder to import from is required — set a ROM import folder in Settings or enter one here"
            }), 400
        system = (body.get("system") or "").strip()
        if not system:
            return jsonify({
                "error": "a system is required — pick the system these roms belong to"
            }), 400
        try:
            from core.games.scan_jobs import invalidate_previews

            if "selection" in body:
                from core.games.import_review import accept

                if not isinstance(body["selection"], dict) or not library.settings.library_folder:
                    raise ValueError("Choose a file, game and library folder.")
                report = accept(library, folder, system, body["selection"])
            else:
                report = library.run_import(folder, system)
            invalidate_previews(folder)
        except ValueError as error:
            return jsonify({"error": str(error)}), 400
        except Exception:
            logger.exception("games import failed for %r", folder)
            return jsonify({"error": "import failed"}), 500
        return jsonify(report)

    @bp.route("/import/scan", methods=["POST"])
    @admin_only
    def games_import_scan():
        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        library = get_games_library()
        folder = (body.get("folder") or library.settings.import_folder or "").strip()
        if not folder:
            return jsonify({
                "error": "a folder to scan is required — set a ROM import folder in Settings or enter one here"
            }), 400
        system = (body.get("system") or "").strip()
        if not system:
            return jsonify({
                "error": "a system is required — pick the system these roms belong to"
            }), 400
        if body.get("background"):
            # the page: a job it follows, so a long scan never times out
            # (#2736). the same folder + system joins the running scan (#2737)
            from core.games.scan_jobs import start_preview

            job = start_preview(library, folder, system, reuse_done=bool(body.get("reuse")))
            return jsonify(job.public(with_result=False)), 202
        try:
            preview = library.preview_import(folder, system)
        except ValueError as err:
            return jsonify({"error": str(err)}), 400
        except Exception:
            logger.exception("games import scan failed for %r", folder)
            return jsonify({"error": "scan failed"}), 500
        return jsonify(preview)

    @bp.route("/import/scan/<job_id>", methods=["GET"])
    @admin_only
    def games_import_scan_job(job_id: str):
        from core.games.scan_jobs import get_job

        job = get_job(job_id)
        if job is None:
            # an index job lives in the database now (#2766)
            from core.games import jobs

            from . import get_games_library

            durable = jobs.get_job(get_games_library(), job_id)
            if durable is not None:
                return jsonify(durable)
            return jsonify({"error": "that scan is gone (the server restarted): start it again"}), 404
        return jsonify(job.public(with_result=job.status == "done"))

    @bp.route("/import/scan/<job_id>/cancel", methods=["POST"])
    @admin_only
    def games_import_scan_cancel(job_id: str):
        from core.games.scan_jobs import cancel_job

        job = cancel_job(job_id)
        if job is None:
            return jsonify({"error": "no such scan"}), 404
        return jsonify(job.public(with_result=False))

    @bp.route("/dats/sync/<job_id>", methods=["GET"])
    @admin_only
    def games_dats_sync_job(job_id: str):
        from core.games import jobs

        from . import get_games_library

        job = jobs.get_job(get_games_library(), job_id, with_report=False)
        if job is None:
            return jsonify({"error": "that sync is gone"}), 404
        return jsonify(job)

    @bp.route("/library/index-in-place", methods=["POST"])
    @admin_only
    def games_index_in_place():
        """record a collection's verified roms where they sit, read-only
        (#2738 #2739). the folder's saved collection is indexed as a durable
        job (#2766), followed at /jobs/<job_id>"""
        from core.games import jobs
        from core.games.game_collections import get_or_create

        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        root = (body.get("root") or "").strip()
        if not root:
            return jsonify({"error": "pick the collection's folder"}), 400
        if not Path(root).is_dir():
            return jsonify({"error": f"not a folder: {root}"}), 400
        library = get_games_library()
        job = jobs.start_index(library, get_or_create(library, root))
        return jsonify(job), 202

    @bp.route("/platforms/detect", methods=["POST"])
    @admin_only
    def games_platforms_detect():
        """which console each folder of a ROM library is (#2740 #2742)"""
        from core.games.platform_folders import detect_platforms

        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        library = get_games_library()
        root = (body.get("root") or library.settings.library_folder or "").strip()
        if not root:
            return jsonify({"error": "a folder is required"}), 400
        try:
            return jsonify(detect_platforms(root, library.settings.platform_folder_map))
        except ValueError as err:
            return jsonify({"error": str(err)}), 400

    @bp.route("/dats/sync", methods=["POST"])
    @admin_only
    def games_dats_sync():
        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        system = (body.get("system") or "").strip() or None
        force = bool(body.get("force", False))
        if body.get("background") or isinstance(body.get("systems"), list):
            # several catalogs: a job with a row per console (#2742)
            from core.games.jobs import start_dat_sync
            from core.games.systems import SYSTEM_SPECS

            known = [spec.code for spec in SYSTEM_SPECS]
            wanted = body.get("systems")
            if wanted is None or wanted == "all":
                wanted = known
            wanted = [str(c) for c in wanted if str(c) in known]
            if not wanted:
                return jsonify({"error": "pick at least one supported console"}), 400
            return jsonify(start_dat_sync(get_games_library(), wanted, force=force)), 202
        try:
            res = get_games_library().sync_dats(system=system, force=force)
        except ValueError as err:
            return jsonify({"error": str(err)}), 400
        except Exception:
            logger.exception("games DAT sync failed for %r", system)
            return jsonify({"error": "DAT sync failed"}), 500
        return jsonify(res)

    @bp.route("/import/unverified", methods=["GET"])
    @admin_only
    def games_import_unverified_list():
        from flask import request

        from . import get_games_library

        system = (request.args.get("system") or "").strip() or None
        items = get_games_library().list_unverified_files(system=system)
        return jsonify({"items": items, "count": len(items)})

    @bp.route("/import/unverified/<int:item_id>", methods=["DELETE"])
    @admin_only
    def games_import_unverified_delete(item_id: int):
        from . import get_games_library

        deleted = get_games_library().delete_unverified_file(item_id)
        if not deleted:
            return jsonify({"error": "unverified file not found"}), 404
        return jsonify({"deleted": True, "id": item_id})

    @bp.route("/enrich", methods=["POST"])
    @admin_only
    def games_enrich_catalog():
        from . import get_games_library, json_object_body

        body, error = json_object_body()
        if error is not None:
            return error
        try:
            counts = get_games_library().enrich_catalog(
                body.get("system") or None, force=bool(body.get("force"))
            )
        except Exception:
            logger.exception("games catalog enrichment failed")
            return jsonify({"error": "enrichment failed"}), 500
        return jsonify(counts)

    @bp.route("/enrich/<int:game_id>", methods=["POST"])
    @admin_only
    def games_enrich_game(game_id: int):
        from . import get_games_library

        try:
            outcome = get_games_library().enrich_game(game_id)
        except ValueError:
            return jsonify({"error": "game not found"}), 404
        except Exception:
            logger.exception("games enrichment failed for game %s", game_id)
            return jsonify({"error": "enrichment failed"}), 500
        return jsonify(outcome)

    @bp.route("/enrichment/status-all", methods=["GET"])
    @admin_only
    def games_enrichment_status_all():
        from . import get_games_library

        return jsonify(_worker_status_payload(get_games_library()))

    @bp.route("/enrichment/<svc>/<action>", methods=["POST"])
    @admin_only
    def games_enrichment_worker_action(svc: str, action: str):
        from . import get_games_library

        if svc not in _VALID_WORKERS:
            return jsonify({"error": f"unknown games enrichment worker: {svc}"}), 404
        if action not in ("pause", "resume", "run"):
            return jsonify({"error": f"unknown action: {action}"}), 400
        library = get_games_library()
        if action == "pause":
            library.db.set_setting(f"worker_paused_{svc}", "1")
        elif action == "resume":
            library.db.set_setting(f"worker_paused_{svc}", "0")
        elif action == "run":
            library.db.set_setting(f"worker_paused_{svc}", "0")
            with _worker_lock:
                # one pass asks both services: a second one asked them all again
                already = any(_worker_running.values())
                if not already:
                    _worker_running[svc] = True
            if not already:
                def _run():
                    from core.games.migration import games_needing_online

                    try:
                        # your games, and only what they lack. it went through the whole
                        # catalog, days of requests for games nobody has, and Pause did nothing
                        library.enrichment.enrich_catalog(
                            only_missing=True, game_ids=games_needing_online(library.db),
                            should_stop=lambda: library.db.get_setting(f"worker_paused_{svc}", "0") == "1")
                    except Exception:  # noqa: BLE001
                        logger.exception("games background enrichment failed for %s", svc)
                    finally:
                        with _worker_lock:
                            _worker_running[svc] = False

                threading.Thread(target=_run, daemon=True, name=f"games-enrich-{svc}").start()
        return jsonify(_worker_status_payload(library))
