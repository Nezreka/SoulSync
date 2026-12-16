"""the Activity view: the jobs running now and what finished lately (#2769).

    GET  /api/jobs                       ?history=0|1&days=1-7&limit=1-50&system=0|1
         {running, waiting, active: [job], history: [job], sources: [{key, label}]}

running counts what goes on by itself (running, queued, cancelling): the
bell glows and polls for those. waiting counts what waits for someone
(paused, interrupted): listed under Needs you, never a reason to poll.
limit is per source. system=1 (admins) adds the server's own scheduled
system automations to the history, which otherwise leaves them out
    POST /api/jobs/<source>/<job_id>/<action>   cancel | pause | resume

every signed-in profile may ask: a member gets their own jobs (their
automations, their downloads), an admin every job, the server's included
(core/activity). a control is checked twice before it acts: the viewer may
(an admin, or the job's owner) and the job can, now (its source does that,
and the job is in a state to). 404 for a job that isn't running or isn't
the viewer's to see, 403 for one they may see but not change, 409 for an
action the job can't take now.

nothing here starts a job: a refresh reads the same job by its id.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core import activity
from core.permissions import signed_in
from core.profile_context import get_current_profile_id, is_admin_request
from utils.logging_config import get_logger

logger = get_logger("api.activity")

bp = Blueprint("activity_api", __name__)


def viewer() -> activity.Viewer:
    pid = get_current_profile_id()
    try:
        pid = int(pid) if pid is not None else None
    except (TypeError, ValueError):
        pid = None
    return activity.Viewer(profile_id=pid, is_admin=bool(is_admin_request()))


def _int_arg(name: str, default: int) -> int:
    try:
        return int(request.args.get(name) or default)
    except ValueError:
        return default


@bp.route("/api/jobs", methods=["GET"])
@signed_in
def activity_list():
    who = viewer()
    if who.profile_id is None and not who.is_admin:
        return jsonify({"success": False, "error": "Sign in first."}), 401
    active = activity.active_jobs(who)
    out = {
        "success": True,
        **activity.counts(active),
        "active": active,
        "sources": [{"key": s.key, "label": s.label} for s in activity.all_sources()
                    if who.is_admin or s.per_profile],
        "is_admin": who.is_admin,
        "days": activity.HISTORY_DAYS,
    }
    if request.args.get("history", "1") not in ("0", "false", "no"):
        days = _int_arg("days", activity.HISTORY_DAYS)
        out["days"] = max(1, min(days, activity.HISTORY_DAYS))
        system = request.args.get("system", "0") in ("1", "true", "yes")
        out["system"] = bool(system and who.is_admin)
        out["history"] = activity.history(who, days=days, limit=_int_arg("limit", activity.HISTORY_LIMIT),
                                          show_system=system)
    return jsonify(out)


@bp.route("/api/jobs/<source>/<job_id>/<action>", methods=["POST"])
@signed_in
def activity_control(source, job_id, action):
    who = viewer()
    if who.profile_id is None and not who.is_admin:
        return jsonify({"success": False, "error": "Sign in first."}), 401
    try:
        job = activity.control(who, source, job_id, action)
    except activity.ControlError as err:
        return jsonify({"success": False, "error": err.message}), err.status
    return jsonify({"success": True, "job": job})


def create_blueprint() -> Blueprint:
    return bp
