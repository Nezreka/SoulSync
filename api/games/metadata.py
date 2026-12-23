"""Games metadata: migration from an existing collection, source priority,
field locks, RomM, and media used in place (#2776-#2781).

  GET  /api/games/metadata/migration                  overview: deferred setup, jobs, gaps, priority, media
  POST /api/games/metadata/migration/discover         the gamelists a folder holds, per system
  POST /api/games/metadata/migration/preview          start a preview job (gamelist or romm)
  GET  /api/games/metadata/migration/jobs/<id>        a job's progress and summary
  GET  /api/games/metadata/migration/jobs/<id>/rows   a page of preview rows (?status=&conflicts=1)
  POST /api/games/metadata/migration/jobs/<id>/cancel
  POST /api/games/metadata/migration/jobs/<id>/apply  import with a mode (fill_gaps/import_only/scrape/defer)
  GET  /api/games/metadata/gaps                       owned games still needing online requests
  POST /api/games/metadata/fill-gaps                  ask online only for what's missing (a job)
  GET/POST /api/games/metadata/priority               the source order
  GET  /api/games/metadata/<game_id>/fields           each field's value, source and lock
  POST /api/games/metadata/<game_id>/fields           hand edit (an explicit override of a lock) / lock
  POST /api/games/metadata/locks                      lock or unlock fields of many games
  GET/POST /api/games/romm                            RomM settings (secrets write-only)
  POST /api/games/romm/test                           connection test
  GET  /api/games/romm/platforms                      RomM's platforms with a console guess
  GET  /api/games/media/<key>                         a referenced media file
  GET  /api/games/media/summary, POST /api/games/media/verify, POST /api/games/media/roots

everything but serving media is admin only. a RomM password or token is
never in a response or a log line.
"""

from __future__ import annotations

import re

from flask import abort, jsonify, request, send_file

from core.connect.device_access import device_playback
from core.permissions import signed_in
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.metadata")

_KEY_RE = re.compile(r"^[0-9a-f]{64}$")


def _lib():
    from . import get_games_library

    return get_games_library()


def _body():
    from . import json_object_body

    return json_object_body()


def _job_or_404(job_id: str):
    from core.games.migration import get_job

    job = get_job(job_id)
    if job is None:
        abort(404)
    return job


def register_routes(bp):
    # ── migration ────────────────────────────────────────────────────────
    @bp.route("/metadata/migration", methods=["GET"])
    @admin_only
    def games_meta_migration():
        from core.games import field_state, media_refs, migration, romm

        lib = _lib()
        with lib.db.connect() as conn:
            priority = field_state.read_priority(conn)
        return jsonify({
            "deferred": migration.deferred(lib.db),
            "jobs": migration.latest_jobs(),
            "gaps": migration.count_needing_online(lib.db),
            "priority": list(priority),
            "media": media_refs.summary(lib.db),
            "remaps": [{"from": a, "to": b} for a, b in media_refs.load_remaps(lib.db)],
            "romm": romm.load_config(lib.db),
        })

    @bp.route("/metadata/migration/discover", methods=["POST"])
    @admin_only
    def games_meta_discover():
        from core.games.gamelist import GamelistError, discover

        body, error = _body()
        if error is not None:
            return error
        lib = _lib()
        try:
            found = discover(
                str(body.get("layout") or "batocera"), str(body.get("root") or ""),
                gamelist_root=body.get("gamelist_root") or None, media_root=body.get("media_root") or None,
                overrides={**lib.settings.platform_folder_map, **(body.get("platform_map") or {})},
            )
        except (GamelistError, ValueError) as err:
            return jsonify({"error": str(err)}), 400
        return jsonify({"systems": [
            {"folder": s.folder, "system": s.system, "options": s.options, "state": s.state,
             "has_media_dir": bool(s.media_dir)}
            for s in found
        ]})

    @bp.route("/metadata/migration/preview", methods=["POST"])
    @admin_only
    def games_meta_preview():
        from core.games.migration import MigrationError, start_preview

        body, error = _body()
        if error is not None:
            return error
        try:
            job = start_preview(_lib(), body)
        except MigrationError as err:
            return jsonify({"error": str(err)}), 400
        return jsonify(job.public()), 202

    @bp.route("/metadata/migration/jobs/<job_id>", methods=["GET"])
    @admin_only
    def games_meta_job(job_id: str):
        return jsonify(_job_or_404(job_id).public())

    @bp.route("/metadata/migration/jobs/<job_id>/rows", methods=["GET"])
    @admin_only
    def games_meta_job_rows(job_id: str):
        from core.games.migration import preview_rows

        job = _job_or_404(job_id)
        if job.kind != "preview" or job.status != "done":
            return jsonify({"error": "the preview hasn't finished"}), 409
        try:
            offset = max(0, int(request.args.get("offset", 0)))
            limit = int(request.args.get("limit", 100))
        except ValueError:
            return jsonify({"error": "offset and limit are numbers"}), 400
        return jsonify(preview_rows(
            job, request.args.get("status") or None, offset=offset, limit=limit,
            conflicts_only=request.args.get("conflicts") in ("1", "true"),
        ))

    @bp.route("/metadata/migration/jobs/<job_id>/cancel", methods=["POST"])
    @admin_only
    def games_meta_job_cancel(job_id: str):
        from core.games.migration import cancel_job

        job = _job_or_404(job_id)
        cancel_job(job_id)
        return jsonify(job.public())

    @bp.route("/metadata/migration/jobs/<job_id>/apply", methods=["POST"])
    @admin_only
    def games_meta_apply(job_id: str):
        from core.games.migration import MigrationError, start_apply

        body, error = _body()
        if error is not None:
            return error
        _job_or_404(job_id)
        try:
            job = start_apply(_lib(), job_id, body)
        except MigrationError as err:
            return jsonify({"error": str(err)}), 409
        return jsonify(job.public()), 202

    # ── gaps + priority ──────────────────────────────────────────────────
    @bp.route("/metadata/gaps", methods=["GET"])
    @admin_only
    def games_meta_gaps():
        from core.games.migration import count_needing_online

        return jsonify(count_needing_online(_lib().db, request.args.get("system") or None))

    @bp.route("/metadata/fill-gaps", methods=["POST"])
    @admin_only
    def games_meta_fill_gaps():
        from core.games.migration import start_fill_gaps

        body, error = _body()
        if error is not None:
            return error
        job = start_fill_gaps(_lib(), body.get("system") or None)
        return jsonify(job.public()), 202

    @bp.route("/metadata/priority", methods=["GET", "POST"])
    @admin_only
    def games_meta_priority():
        import json

        from core.games import field_state

        lib = _lib()
        if request.method == "POST":
            body, error = _body()
            if error is not None:
                return error
            order = body.get("order")
            if not isinstance(order, list):
                return jsonify({"error": "order is a list of gamelist, romm, online"}), 400
            lib.db.set_setting(field_state.KEY_PRIORITY, json.dumps(list(field_state.parse_priority(order))))
        with lib.db.connect() as conn:
            return jsonify({"order": list(field_state.read_priority(conn)), "groups": list(field_state.PRIORITY_GROUPS)})

    # ── per-game fields + locks ──────────────────────────────────────────
    @bp.route("/metadata/<int:game_id>/fields", methods=["GET"])
    @admin_only
    def games_meta_fields(game_id: int):
        return jsonify(_fields_payload(game_id))

    @bp.route("/metadata/<int:game_id>/fields", methods=["POST"])
    @admin_only
    def games_meta_fields_save(game_id: int):
        """{field, value?, lock?}: a value is a hand edit (source 'user'),
        written even over a lock (this is the explicit override); lock sets
        or clears the lock"""
        from core.games import field_state

        body, error = _body()
        if error is not None:
            return error
        field = str(body.get("field") or "")
        if field not in field_state.LOCKABLE:
            return jsonify({"error": "unknown field"}), 400
        lib = _lib()
        if lib.db.get_game(game_id) is None:
            return jsonify({"error": "game not found"}), 404
        with lib.db.connect() as conn:
            if "value" in body:
                if field not in field_state.TRACKED_FIELDS:
                    return jsonify({"error": "artwork is locked, not typed in"}), 400
                try:
                    value = _clean_value(field, body.get("value"))
                except ValueError as err:
                    return jsonify({"error": str(err)}), 400
                field_state.override_field(conn, game_id, field, value)
            if "lock" in body:
                field_state.set_locks(conn, [game_id], [field], bool(body.get("lock")))
            conn.commit()
        return jsonify(_fields_payload(game_id))

    @bp.route("/metadata/locks", methods=["POST"])
    @admin_only
    def games_meta_locks():
        """bulk protect: {game_ids: [...] | scope: "imported" | "system",
        system?, fields: [...] | "all", locked}"""
        from core.games import field_state

        body, error = _body()
        if error is not None:
            return error
        scope = body.get("scope")
        if scope in ("imported", "system"):
            ids = _scope_ids(scope, body.get("system"))
            if ids is None:
                return jsonify({"error": "choose a console"}), 400
        else:
            ids = body.get("game_ids")
            if not isinstance(ids, list) or not ids or len(ids) > 50000:
                return jsonify({"error": "game_ids is a list of games"}), 400
            try:
                ids = [int(g) for g in ids]
            except (TypeError, ValueError):
                return jsonify({"error": "game_ids is a list of games"}), 400
        fields = body.get("fields")
        if fields == "all":
            fields = sorted(field_state.LOCKABLE)
        if not isinstance(fields, list) or not fields:
            return jsonify({"error": "fields is a list, or \"all\""}), 400
        lib = _lib()
        with lib.db.connect() as conn:
            known = set()
            for chunk_start in range(0, len(ids), 500):
                chunk = ids[chunk_start:chunk_start + 500]
                ph = ",".join("?" * len(chunk))
                known |= {int(r[0]) for r in conn.execute(f"SELECT id FROM games WHERE id IN ({ph})", chunk)}
            n = field_state.set_locks(conn, sorted(known), fields, bool(body.get("locked", True)))
            conn.commit()
        return jsonify({"games": len(known), "changed": n})

    # ── RomM ─────────────────────────────────────────────────────────────
    @bp.route("/romm", methods=["GET", "POST"])
    @admin_only
    def games_romm_settings():
        from core.games import romm

        lib = _lib()
        if request.method == "POST":
            body, error = _body()
            if error is not None:
                return error
            try:
                written = romm.save_config(lib.db, body)
            except romm.RommError as err:
                return jsonify({"error": str(err)}), 400
            logger.info("RomM settings updated: %s", ", ".join(written) or "nothing")
        return jsonify(romm.load_config(lib.db))

    @bp.route("/romm/test", methods=["POST"])
    @admin_only
    def games_romm_test():
        from core.games import romm
        from core.games.errors import GamesClientError

        body, error = _body()
        if error is not None:
            return error
        try:
            client = romm.client_from_settings(_lib().db, overrides=body)
            return jsonify(client.test())
        except GamesClientError as err:
            return jsonify({"ok": False, "error": str(err)}), 200

    @bp.route("/romm/platforms", methods=["GET"])
    @admin_only
    def games_romm_platforms():
        from core.games import romm
        from core.games.errors import GamesClientError
        from core.games.platform_folders import guess_system

        lib = _lib()
        saved = romm.load_config(lib.db)
        try:
            platforms = romm.client_from_settings(lib.db).platforms()
        except GamesClientError as err:
            return jsonify({"error": str(err)}), 502
        out = []
        for p in platforms:
            slug = str(p.get("fs_slug") or p.get("slug") or "")
            guess, options = guess_system(slug)
            out.append({
                "id": p.get("id"), "slug": slug, "name": p.get("display_name") or p.get("name") or slug,
                "rom_count": p.get("rom_count") or 0,
                "system": saved["platform_map"].get(slug) or guess, "options": options,
            })
        return jsonify({"platforms": out})

    # ── media in place ───────────────────────────────────────────────────
    @bp.route("/media/<key>", methods=["GET"])
    @device_playback
    @signed_in
    def games_media_file(key: str):
        from core.games import media_refs

        if not _KEY_RE.match(key or ""):
            abort(404)
        path, status = media_refs.file_for_key(_lib().db, key)
        if path is None:
            # an offline mount keeps its references: say so, don't 404 them away
            if status == media_refs.STATUS_OFFLINE:
                return jsonify({"error": "the folder this file is on isn't reachable right now"}), 503
            abort(404)
        resp = send_file(path, conditional=True)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Cache-Control"] = "private, max-age=3600"
        return resp

    @bp.route("/media/summary", methods=["GET"])
    @admin_only
    def games_media_summary():
        from core.games import media_refs

        return jsonify(media_refs.summary(_lib().db))

    @bp.route("/media/verify", methods=["POST"])
    @admin_only
    def games_media_verify():
        from core.games import media_refs

        return jsonify(media_refs.verify_refs(_lib().db))

    @bp.route("/media/roots", methods=["POST"])
    @admin_only
    def games_media_roots():
        """{remaps: [{from, to}]} and/or {roots: [{id, path}]}: a root's path
        can change (a new mount point); its references follow"""
        from core.games import media_refs

        body, error = _body()
        if error is not None:
            return error
        lib = _lib()
        if "remaps" in body:
            media_refs.save_remaps(lib.db, media_refs.parse_remaps(body.get("remaps")))
        if isinstance(body.get("roots"), list):
            roots = media_refs.load_roots(lib.db)
            for item in body["roots"]:
                if isinstance(item, dict) and str(item.get("id") or "") in roots and str(item.get("path") or "").strip():
                    roots[str(item["id"])] = str(item["path"]).strip()
            media_refs.save_roots(lib.db, roots)
        return jsonify(media_refs.summary(lib.db))


def _scope_ids(scope: str, system) -> list[int] | None:
    """the games a bulk lock covers: every game a migration brought in, or
    every owned game of one console (one indexed query each)"""
    db = _lib().db
    with db.connect() as conn:
        if scope == "imported":
            return [int(r[0]) for r in conn.execute("SELECT DISTINCT game_id FROM game_import_links")]
        if not system:
            return None
        return [int(r[0]) for r in conn.execute(
            "SELECT DISTINCT r.game_id FROM game_owned_files o JOIN game_roms r ON r.id = o.rom_id "
            "JOIN games g ON g.id = r.game_id JOIN game_systems s ON s.id = g.system_id WHERE s.code = ?",
            (str(system),),
        )]


def _clean_value(field: str, value):
    import json

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if field == "genres":
        items = value if isinstance(value, list) else [p.strip() for p in str(value).split(",")]
        items = [str(i).strip() for i in items if str(i).strip()]
        return json.dumps(items) if items else None
    if field in ("max_players_offline",):
        n = int(value)
        if not 1 <= n <= 64:
            raise ValueError("players is 1 to 64")
        return n
    if field == "rating":
        n = float(value)
        if not 0 <= n <= 100:
            raise ValueError("rating is 0 to 100")
        return n
    if field == "release_date":
        text = str(value).strip()
        if not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", text):
            raise ValueError("release date is YYYY, YYYY-MM or YYYY-MM-DD")
        return text
    text = str(value).strip()
    if len(text) > 20000:
        raise ValueError("too long")
    return text


def _fields_payload(game_id: int) -> dict:
    from core.games import field_state
    from core.games.media_refs import is_ref, lookup, ref_key_of

    from . import art_url

    lib = _lib()
    meta = lib.db.get_metadata(game_id)
    art = []
    for a in lib.db.list_art(game_id):
        row = {"kind": a["kind"], "source": a["source"], "url": art_url(a["local_path"])}
        if is_ref(a["local_path"]):
            ref = lookup(lib.db, ref_key_of(a["local_path"]) or "")
            row["status"] = ref["status"] if ref else "missing"
            row["in_place"] = True
        art.append(row)
    with lib.db.connect() as conn:
        states = field_state.states_for(conn, game_id)
    return {"game_id": game_id, "fields": field_state.field_view(meta, art, states)}
