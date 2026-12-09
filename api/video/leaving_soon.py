"""Leaving Soon routes (#2503), admin only (under /api/video/repair).

  GET    /repair/leaving-soon                   everything the card shows
  POST   /repair/leaving-soon/enabled           {on}
  POST   /repair/leaving-soon/rules             a new rule
  PUT    /repair/leaving-soon/rules/<id>        change one
  DELETE /repair/leaving-soon/rules/<id>        delete one (its titles come off the list)
  POST   /repair/leaving-soon/preview           the dry run: {rule?} or every switched-on rule
  POST   /repair/leaving-soon/run               one pass now
  POST   /repair/leaving-soon/<id>/keep         exclude the title forever
  POST   /repair/leaving-soon/<id>/undo         put a title that left back
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video.api.leaving_soon")


def _db():
    from . import get_video_db
    return get_video_db()


def _row(db, row_id):
    conn = db._get_connection()
    try:
        r = conn.execute("SELECT * FROM video_leaving_soon WHERE id = ?", (int(row_id),)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def register_routes(bp):
    from core.video import leaving_soon as ls

    @bp.route("/repair/leaving-soon", methods=["GET"])
    def video_leaving_soon():
        db = _db()
        try:
            view = ls.preview(db)
            return jsonify({"enabled": view["enabled"], "rules": ls.list_rules(db),
                            "pending": view["pending"], "history": ls.history(db, 40),
                            "fields": {"movie": ls.field_schema(db, "movie"),
                                       "show": ls.field_schema(db, "show")}})
        except Exception:
            logger.exception("leaving soon load failed")
            return jsonify({"error": "Couldn't load Leaving Soon."}), 500

    @bp.route("/repair/leaving-soon/enabled", methods=["POST"])
    def video_leaving_soon_enabled():
        body = request.get_json(silent=True) or {}
        return jsonify({"enabled": ls.set_enabled(_db(), bool(body.get("on")))})

    @bp.route("/repair/leaving-soon/rules", methods=["POST"])
    def video_leaving_soon_rule_new():
        try:
            return jsonify({"rule": ls.save_rule(_db(), request.get_json(silent=True) or {})})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    @bp.route("/repair/leaving-soon/rules/<int:rule_id>", methods=["PUT"])
    def video_leaving_soon_rule_save(rule_id):
        try:
            return jsonify({"rule": ls.save_rule(_db(), request.get_json(silent=True) or {}, rule_id)})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except LookupError:
            return jsonify({"error": "No such rule."}), 404

    @bp.route("/repair/leaving-soon/rules/<int:rule_id>", methods=["DELETE"])
    def video_leaving_soon_rule_delete(rule_id):
        if not ls.delete_rule(_db(), rule_id):
            return jsonify({"error": "No such rule."}), 404
        return jsonify({"success": True})

    @bp.route("/repair/leaving-soon/preview", methods=["POST"])
    def video_leaving_soon_preview():
        body = request.get_json(silent=True) or {}
        try:
            out = ls.preview(_db(), rule=body.get("rule") if isinstance(body.get("rule"), dict) else None)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify(out)

    @bp.route("/repair/leaving-soon/run", methods=["POST"])
    def video_leaving_soon_run():
        db = _db()
        if not ls.is_enabled(db):
            return jsonify({"error": "Switch Leaving Soon on first."}), 409
        return jsonify(ls.run(db))

    @bp.route("/repair/leaving-soon/<int:row_id>/keep", methods=["POST"])
    def video_leaving_soon_keep(row_id):
        db = _db()
        row = _row(db, row_id)
        if not row:
            return jsonify({"error": "No such title on the list."}), 404
        from core.profile_context import get_current_profile_id
        ls.keep(db, row["kind"], row["tmdb_id"], by=get_current_profile_id())
        return jsonify({"success": True})

    @bp.route("/repair/leaving-soon/<int:row_id>/undo", methods=["POST"])
    def video_leaving_soon_undo(row_id):
        res = ls.undo(_db(), row_id)
        return jsonify(res), (200 if res.get("success") else 400)
