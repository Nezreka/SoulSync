"""library maintenance and the metadata history on /api/v1.

for a script or an ai with an admin key that looks after a library: which jobs
there are and what they found, one fix or a few at a time, and who changed what
in the catalogue, with the way back. the web's own routes and the repair
worker do the work (api/relay.py); this keeps the answers short and holds what
nobody clicked to a stricter rule:

- a group fix takes ids, never "all", and only the types the finding catalogue
  calls safe (core/repair_fix_kinds.py). the others are fixed one at a time and
  only once somebody said yes (``confirmed``)
- so is a run of a job that would change files, tags or the wishlist without
  filing findings first
- a file is deleted one at a time, after a look at which one it is, and over mcp
  only while the switch in settings allows it
- a key is not the person at the page: what is locked as reviewed stays, unless
  that one finding was confirmed

admin keys only, reading too: findings name files on disk, and the web shows
neither page to anyone else.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Tuple

from flask import request

from core.repair_fix_kinds import takes_a_file
from utils.logging_config import get_logger

from .auth import require_api_key
from .helpers import api_error, api_success, build_pagination, parse_pagination
from .mcp import files_must_stay
from .relay import relay, said

logger = get_logger("api.maintenance")

FIX_MOST = 20       # findings one group fix takes
MARK_MOST = 100     # findings one dismiss or reopen takes
TEXT_MOST = 300     # of a value in a list

# what a fix does, in words, for the natures a group fix leaves alone
NATURE_WORDS = {
    "files": "it moves or rewrites files",
    "acquires": "it starts downloads",
    "decision": "it needs somebody's decision",
    "destructive": "it removes files or library entries",
}

# why a job is not run on one artist, album or song
NOT_SCOPED = "can't be run on one artist, album or song, only on the whole library"

# what a job changes (RepairJob.library_v2_effects), in words
EFFECT_WORDS = {
    "delete": "removes files",
    "discography": "adds releases to artists",
    "new_file": "writes new files",
    "path": "moves files",
    "tags": "writes tags into files",
    "wanted": "changes what is wanted, which starts downloads",
}


def _worker():
    from .repair import _repair_worker
    return _repair_worker()


def _cut(value: Any, most: int = TEXT_MOST) -> Any:
    return value[:most] + "…" if isinstance(value, str) and len(value) > most else value


def _pick(row: Optional[Dict[str, Any]], *keys: str) -> Dict[str, Any]:
    """these keys of a row, without the ones that say nothing"""
    return {key: _cut(row[key]) for key in keys if row and row.get(key) not in (None, "", [], {})}


def _body() -> Dict[str, Any]:
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _ids(most: int) -> Tuple[List[int], Any]:
    """(the ids of the body, None) or (nothing, the refusal)"""
    raw = _body().get("ids")
    if not isinstance(raw, list) or not raw or any(isinstance(i, bool) or not isinstance(i, int) for i in raw):
        return [], api_error("BAD_REQUEST", "ids must be a list of finding ids.", 400)
    ids = list(dict.fromkeys(raw))
    if len(ids) > most:
        return [], api_error("BAD_REQUEST", f"At most {most} findings at a time.", 400)
    return ids, None


def _relayed(method: str, path: str, keep=None, *, code: str = "MAINTENANCE_ERROR", **kw):
    """one of the web's routes as the answer; ``keep`` shortens it"""
    answer, status = relay(method, path, **kw)
    why = said(answer, status)
    if why:
        return api_error(code, why, status if status >= 400 else 500)
    answer.pop("success", None)
    return api_success(keep(answer) if keep else answer)


# ── jobs ─────────────────────────────────────────────────────────────────────

def _run_row(run):
    return _pick(run, "job_id", "status", "started_at", "finished_at", "duration_seconds", "items_scanned",
                 "findings_created", "auto_fixed", "errors", "error_text")


def _job_row(worker, job):
    row = _pick(job, "job_id", "display_name", "description", "category", "interval_hours", "next_run")
    row.update(enabled=bool(job["enabled"]), running=bool(job["is_running"]),
               waiting=job["job_id"] in list(getattr(worker, "_force_run_queue", None) or []),
               can_be_scoped=bool(job.get("supports_file_scope")),
               pending_findings=job["pending_findings_count"], last_run=_run_row(job.get("last_run")) or None)
    return row


def _alone_does(worker, job_id) -> List[str]:
    """what a run changes without filing findings first, as it is set now"""
    return [EFFECT_WORDS.get(effect, effect) for effect in worker.changes_without_asking(job_id)]


def _job(worker, job_id):
    return next((job for job in worker.get_all_job_info() if job["job_id"] == job_id), None)


def _progress(job_id):
    """how far the run is, with the end of its log"""
    answer, status = relay("GET", "/api/repair/progress")
    state = (answer or {}).get(job_id) if status < 400 else None
    if not isinstance(state, dict):
        return None
    return {**_pick(state, "status", "phase", "progress", "processed", "total", "scanned", "current_item"),
            "log": [_cut(line.get("text", line) if isinstance(line, dict) else line)
                    for line in (state.get("log") or [])[-15:]]}


# ── findings ─────────────────────────────────────────────────────────────────

def _types(worker):
    return {kind["type"]: kind for kind in worker.get_finding_type_catalog()}


def _finding_row(item):
    row = _pick(item, "id", "finding_type", "severity", "status", "title", "job_id", "entity_type", "entity_id",
                "file_path", "last_error", "user_action", "created_at", "resolved_at", "needs_you")
    if item.get("locked"):
        row["locked"] = True
    return row


def _finding(worker, finding_id):
    """one finding whole, without what only the page draws or the worker counts"""
    found = worker.get_findings(finding_ids=[finding_id], limit=1)["items"]
    if not found:
        return None

    def told(row):
        return {key: value for key, value in row.items() if value is not None
                and not key.startswith(("_", "dedup_")) and not key.endswith("thumb_url")}
    return {**told(found[0]), "details": told(found[0].get("details") or {})}


def _alone(kind) -> Optional[str]:
    """why a finding of this type is no group fix's, None when it is"""
    if not kind or not kind["fixable"]:
        return "there is no fix for it, only dismiss"
    return None if kind["safe"] else NATURE_WORDS.get(kind["nature"], NATURE_WORDS["decision"])


def _fix_summary(kind):
    """what fixing one of this type means"""
    if not kind:
        return {"fixable": False}
    why = _alone(kind)
    return {**_pick(kind, "type", "label", "verb", "nature", "direction", "confirm", "choices"),
            "fixable": kind["fixable"], "in_a_group": why is None, **({"because": why} if why else {})}


def _held_back(kind, off) -> Dict[str, Any]:
    """which answers of a fix can't be given while deleting is ``off``"""
    if not off:
        return {}
    held = [answer for answer in kind.get("choices") or {} if takes_a_file(kind["type"], answer)]
    if not kind.get("choices") and takes_a_file(kind["type"]):
        held = ["every answer"]
    return {"not_allowed": held, "not_allowed_because": off} if held else {}


def _history_run(run_id) -> Optional[str]:
    """the run id when the metadata history has something under it"""
    from core.library2 import field_history
    from database.music_database import get_database
    conn = get_database()._get_connection()
    try:
        return run_id if field_history.changes(conn, run_id=run_id, limit=1) else None
    finally:
        conn.close()


def _fix_group(worker, ids):
    """fix the safe ones among ``ids`` as one run, and say how each ended"""
    from core.library2 import locks
    from core.library2.field_history import written_by

    def read():
        return {item["id"]: item for item in worker.get_findings(finding_ids=ids, limit=len(ids))["items"]}

    types, before, out = _types(worker), read(), {}
    for fid in ids:
        item = before.get(fid)
        why = None if item else "no such finding"
        if item and item["status"] != "pending":
            why = f"it is {item['status']} already"
        why = why or _alone(types.get(item["finding_type"]))
        if why:
            out[fid] = {"id": fid, **_pick(item, "finding_type", "title"), "result": "refused", "why": why}
    run_id = f"api-fix:{uuid.uuid4().hex[:12]}"
    todo = [fid for fid in ids if fid not in out]
    if todo:
        with locks.automation(), written_by("api", run_id):
            ended = worker.bulk_fix_findings(finding_ids=todo, unattended=True)
        errors = {e["id"]: e["error"] for e in ended.get("errors") or []}
        after = read()
        for fid in todo:
            now = after.get(fid) or {}
            fixed = now.get("status") not in (None, "pending")
            out[fid] = {"id": fid, **_pick(before[fid], "finding_type", "title"),
                        "result": "fixed" if fixed else "failed" if fid in errors else "left open"}
            if not fixed:
                out[fid]["why"] = _cut(errors.get(fid) or now.get("last_error")
                                       or "a group fix leaves this one to a person")
    results = [out[fid] for fid in ids]
    return {"results": results, "fixed": sum(r["result"] == "fixed" for r in results),
            "history_run_id": _history_run(run_id) if todo else None}


# ── a song's files ───────────────────────────────────────────────────────────

def _song_files(track_id) -> List[Dict[str, Any]]:
    from database.music_database import get_database
    conn = get_database()._get_connection()
    try:
        return [dict(row) for row in conn.execute(
            """SELECT tf.id AS file_id, tf.path, tf.size, tf.format, tf.bitrate, tf.sample_rate, tf.bit_depth,
                      tf.is_primary, t.title, t.album_id, al.title AS album, ar.name AS artist
                 FROM lib2_track_files tf JOIN lib2_tracks t ON t.id = tf.track_id
                 JOIN lib2_albums al ON al.id = t.album_id JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                WHERE tf.track_id = ? AND tf.file_state <> 'deleted' ORDER BY tf.is_primary DESC, tf.id""",
            (track_id,))]
    finally:
        conn.close()


def _told_file(row) -> Dict[str, Any]:
    return {**_pick(row, "file_id", "title", "artist", "album", "path", "size", "format", "bitrate", "sample_rate",
                    "bit_depth"), "is_primary": bool(row["is_primary"])}


# ── the metadata history ─────────────────────────────────────────────────────

def _entity(kind, raw) -> Tuple[Optional[int], Any]:
    """(catalogue id, None) of an id from a finding, the library or the
    history, else (None, the refusal)"""
    from core.library2 import field_history, v1_ids
    from database.music_database import get_database
    kind = str(kind or "").strip().lower()
    if kind not in field_history.TABLES:
        return None, api_error("BAD_REQUEST", f"entity_type must be one of {', '.join(field_history.TABLES)}.", 400)
    conn = get_database()._get_connection()
    try:
        found = v1_ids.resolve(conn, kind, raw)
    except v1_ids.AmbiguousId as e:
        return None, api_error("BAD_REQUEST", str(e), 400)
    finally:
        conn.close()
    if found is None:
        return None, api_error("NOT_FOUND", f"No {kind} with that id.", 404)
    return found, None


def _about(asked) -> Tuple[Optional[Tuple[str, int]], Any]:
    """(kind, catalogue id) of the one artist, album or song a request names,
    None when it names none; and the refusal"""
    named = [kind for kind in ("artist", "album", "track") if asked.get(f"{kind}_id")]
    if len(named) > 1:
        return None, api_error("BAD_REQUEST", "Send only one of artist_id, album_id and track_id.", 400)
    if not named:
        return None, None
    found, refused = _entity(named[0], asked[f"{named[0]}_id"])
    return (None, refused) if refused else ((named[0], found), None)


def _native(entity_id) -> str:
    """an id as every v1 route takes it"""
    from core.library2.v1_ids import NATIVE_PREFIX
    return f"{NATIVE_PREFIX}{entity_id}"


def _change_row(row):
    out = _pick(row, "id", "entity_type", "name", "field", "source", "writer", "run_id", "occurred_at", "now")
    out["entity_id"] = _native(row["entity_id"])
    for key in ("old_value", "new_value", "before", "after"):
        if key in row:
            out[key] = _cut(row[key])
    if row.get("reverted"):
        out["taken_back"] = True
    return out


def _run_summary(run):
    return {**_pick(run, "run_id", "writer", "started_at", "ended_at", "changes", "filled", "entities"),
            "fields": {f"{f['entity_type']}.{f['field']}": f["changes"] for f in run["fields"][:12]},
            "taken_back": sum(f["reverted"] or 0 for f in run["fields"])}


def _reverted(answer):
    """what a revert did or would do, a few examples of each"""
    counts = {key: n for key, n in answer["counts"].items() if n}
    return {"dry_run": answer["dry_run"], "counts": counts, "songs": answer["songs"],
            "files": answer.get("projection"),
            "examples": {key: [_change_row(row) for row in answer[key][:10]] for key in counts},
            **({"note": "Nothing was changed yet. Send dry_run false to take these back."} if answer["dry_run"]
               else {})}


def register_routes(bp):

    def route(rule, methods=("GET",)):
        """a maintenance route: an api key, a repair worker to ask, and every
        library (a key has no library picked in a header)"""
        import functools

        from core.library_scope import library_scope

        def deco(view):
            @functools.wraps(view)
            def run(*args, **kwargs):
                worker = _worker()
                if worker is None:
                    return api_error("NOT_AVAILABLE", "Library maintenance isn't running on this server.", 503)
                try:
                    with library_scope(None):
                        return view(worker, *args, **kwargs)
                except Exception as e:  # noqa: BLE001 - the caller gets the message, the log the trace
                    logger.exception("%s failed", request.path)
                    return api_error("MAINTENANCE_ERROR", str(e), 500)
            return bp.route("/maintenance" + rule, methods=list(methods))(require_api_key(run))
        return deco

    @route("/jobs")
    def maintenance_jobs(worker):
        """Every maintenance job, with its last and next run."""
        return api_success({"maintenance_on": bool(worker._sync_master()),
                            "jobs": [_job_row(worker, job) for job in worker.get_all_job_info()]})

    @route("/jobs/<job_id>")
    def maintenance_job(worker, job_id):
        """One job: what it does, how it is set, its last runs and how far it is."""
        job = _job(worker, job_id)
        if job is None:
            return api_error("NOT_FOUND", "No such maintenance job.", 404)
        return api_success({
            **_job_row(worker, job), "help": job["help_text"], "settings": job["settings"],
            "default_settings": job["default_settings"], "setting_options": job["setting_options"],
            "changes_without_asking": _alone_does(worker, job_id),
            "runs": [_run_row(run) for run in worker.get_history(job_id=job_id, limit=10)],
            "progress": _progress(job_id)})

    @route("/jobs/<job_id>/run", ["POST"])
    def maintenance_job_run(worker, job_id):
        """Run a job now, on the whole library or on one artist, album or song.
        Body: {artist_id | album_id | track_id, confirmed?}."""
        body, job = _body(), _job(worker, job_id)
        if job is None:
            return api_error("NOT_FOUND", "No such maintenance job.", 404)
        about, refused = _about(body)
        if refused:
            return refused
        if about and not job["supports_file_scope"]:
            return api_error("BAD_REQUEST", f"{job['display_name']} {NOT_SCOPED}.", 400)
        if _job_row(worker, job)["waiting"] or job["is_running"]:
            return api_success({"job_id": job_id, "started": False,
                                "note": "It is running already." if job["is_running"] else "It is waiting to run already."})
        off = files_must_stay() if "delete" in worker.changes_without_asking(job_id) else None
        if off:
            return api_error("DELETING_OFF",
                             f"{job['display_name']} removes files by itself, as it is set now. {off}", 403)
        alone = _alone_does(worker, job_id)
        if alone and body.get("confirmed") is not True:
            return api_success({
                "job_id": job_id, "started": False, "needs_confirmation": True, "would_change": alone,
                "settings": job["settings"],
                "note": f"As it is set now, {job['display_name']} does this by itself instead of filing findings. "
                        "Ask first, then send confirmed true."})
        return _relayed("POST", f"/api/repair/jobs/{job_id}/run", lambda answer: {
            "job_id": job_id, "started": True, **(_pick(answer, "scoped_to", "scope_files") if about else {}),
            "note": "It runs in the background, after any job before it."},
            body={f"{about[0]}_id": about[1]} if about else {})

    @route("/check", ["POST"])
    def maintenance_check(worker):
        """Look one artist, album or song over with every job that is switched
        on and can keep to it, or with ``job_ids``. Only the jobs that file
        findings: one that acts by itself is run on its own. The answer names
        the switched off ones too, somebody may want them this once.
        Body: {artist_id | album_id | track_id, job_ids?}."""
        body = _body()
        about, refused = _about(body)
        if refused or not about:
            return refused or api_error("BAD_REQUEST", "Send an artist_id, an album_id or a track_id.", 400)
        wanted = body.get("job_ids")
        if wanted is not None and not isinstance(wanted, list):
            return api_error("BAD_REQUEST", "job_ids is a list of job ids.", 400)
        jobs = worker.get_all_job_info()
        started, left_out, off, target = [], [], [], {}
        unknown = sorted({str(w) for w in wanted or ()} - {job["job_id"] for job in jobs})
        if unknown:
            return api_error("NOT_FOUND", f"No such maintenance job: {', '.join(unknown)}.", 404)
        for job in jobs:
            job_id = job["job_id"]
            if wanted and job_id not in wanted or not (wanted or job["supports_file_scope"]):
                continue
            if not (wanted or job["enabled"]):
                off.append(job_id)
                continue
            alone = _alone_does(worker, job_id)
            why = NOT_SCOPED if not job["supports_file_scope"] else \
                f"does this by itself, run it on its own: {', '.join(alone)}" if alone else None
            if not why:
                answer, status = relay("POST", f"/api/repair/jobs/{job_id}/run", body={f"{about[0]}_id": about[1]})
                if status < 400:
                    started.append(job_id)
                    target = _pick(answer, "scoped_to", "scope_files")
                    continue
                why = said(answer, status)
            left_out.append({"job_id": job_id, "why": why})
        if left_out and not started and not target and len({row["why"] for row in left_out}) == 1:
            return api_error("BAD_REQUEST", left_out[0]["why"], 400)
        return api_success({**target, "started": started, "left_out": left_out,
                            **({"switched_off": off} if off else {}),
                            "note": "They run one after the other in the background. The findings about it: "
                                    f"{about[0]}_id {_native(about[1])}."})

    @route("/jobs/<job_id>/stop", ["POST"])
    def maintenance_job_stop(worker, job_id):
        """Stop a running job, or take a waiting one out of the queue."""
        if _job(worker, job_id) is None:
            return api_error("NOT_FOUND", "No such maintenance job.", 404)
        return _relayed("POST", f"/api/repair/jobs/{job_id}/stop")

    @route("/runs")
    def maintenance_runs(worker):
        """The last job runs, newest first."""
        _page, limit = parse_pagination(request, default_limit=20, max_limit=100)
        return api_success({"runs": [_run_row(run) for run in worker.get_history(
            job_id=request.args.get("job_id") or None, limit=limit)]})

    @route("/finding-groups")
    def maintenance_finding_groups(worker):
        """The open findings counted by type, with what a fix of each type does."""
        types = _types(worker)
        groups = worker.get_finding_groups(job_id=request.args.get("job_id") or None,
                                           severity=request.args.get("severity") or None)
        counts = worker.get_findings_counts()
        return api_success({"counts": {key: counts[key] for key in ("pending", "resolved", "dismissed", "auto_fixed")},
                            "groups": [
            {"finding_type": g["finding_type"], "count": g["pending"], "severity": g["severity_max"],
             "job_ids": g["job_ids"], "fix": _fix_summary(types.get(g["finding_type"]))}
            for g in groups if g["pending"]]})

    @route("/findings")
    def maintenance_findings(worker):
        """Findings, newest first. ?status is pending unless said, or all.
        ?artist_id, ?album_id or ?track_id: only what is about that one."""
        page, limit = parse_pagination(request, default_limit=25, max_limit=100)
        ask = request.args.get
        status = ask("status") or "pending"
        about, refused = _about(request.args)
        if refused:
            return refused
        found = worker.get_findings(
            job_id=ask("job_id") or None, status=None if status == "all" else status,
            severity=ask("severity") or None, finding_type=ask("finding_type") or None, q=ask("search") or None,
            page=page - 1, limit=limit, about=about)
        return api_success({"findings": [_finding_row(item) for item in found["items"]]},
                           pagination=build_pagination(page, limit, found["total"]))

    @route("/findings/<int:finding_id>")
    def maintenance_finding(worker, finding_id):
        """One finding with everything known about it, and what a fix would do."""
        item = _finding(worker, finding_id)
        if item is None:
            return api_error("NOT_FOUND", "No such finding.", 404)
        return api_success({**item, "fix": _fix_summary(_types(worker).get(item["finding_type"]))})

    @route("/findings/fix", ["POST"])
    def maintenance_findings_fix(worker):
        """Fix a few findings. Body: {ids}. Only types that write SoulSync's own
        data or tags; the rest come back refused, each with why."""
        ids, refused = _ids(FIX_MOST)
        return refused or api_success(_fix_group(worker, ids))

    @route("/findings/<int:finding_id>/fix", ["POST"])
    def maintenance_finding_fix(worker, finding_id):
        """Fix one finding of any type. Body: {confirmed, fix_action?}. Without
        confirmed nothing happens and the answer says what would."""
        body, item = _body(), _finding(worker, finding_id)
        if item is None:
            return api_error("NOT_FOUND", "No such finding.", 404)
        kind = _types(worker).get(item["finding_type"])
        if item["status"] != "pending" or not (kind and kind["fixable"]):
            why = f"It is {item['status']} already." if item["status"] != "pending" else "There is no fix for it."
            return api_error("BAD_REQUEST", why, 400)
        off = files_must_stay()
        if body.get("confirmed") is not True:
            return api_success({"fixed": False, "needs_confirmation": True, "finding": item,
                                "fix": {**_fix_summary(kind), **_held_back(kind, off)},
                                "note": "Nothing was changed. Ask first, then send confirmed true, with one of the "
                                        "choices as fix_action if there are any."})
        if off and takes_a_file(kind["type"], body.get("fix_action")):
            return api_error("DELETING_OFF", f"This can remove a file. {off}", 403)
        return _relayed("POST", f"/api/repair/findings/{finding_id}/fix", lambda answer: {
            "fixed": True, **_pick(answer, "action", "message", "partial"),
            "history_run_id": _history_run(f"finding:{finding_id}")},
            body={"fix_action": body.get("fix_action") or None})

    @route("/findings/<int:finding_id>/undo", ["POST"])
    def maintenance_finding_undo(worker, finding_id):
        """Put the file tags a fix changed back, and open the finding again."""
        return _relayed("POST", f"/api/repair/findings/{finding_id}/undo")

    @route("/findings/dismiss", ["POST"])
    def maintenance_findings_dismiss(worker):
        """Dismiss a few open findings: they aren't raised again. Body: {ids}."""
        ids, refused = _ids(MARK_MOST)
        if refused:
            return refused
        pending = worker.ids_in_view(ids, status="pending")
        done = worker.bulk_update_findings(pending, "dismiss") if pending else 0
        return api_success({"dismissed": done, "not_open": sorted(set(ids) - set(pending))})

    @route("/findings/reopen", ["POST"])
    def maintenance_findings_reopen(worker):
        """Open dismissed or resolved findings again. Body: {ids}."""
        ids, refused = _ids(MARK_MOST)
        if refused:
            return refused
        done = [fid for fid in ids if worker.reopen_finding(fid)]
        return api_success({"reopened": len(done), "not_reopened": sorted(set(ids) - set(done))})

    # ---- one wrong file ----

    @route("/delete-file", ["POST"])
    def maintenance_delete_file(worker):
        """Take one file of one song off the library, into the deleted files.
        Body: {track_id, file_id?, preview_token?, download_again?}. Without
        the preview_token of the answer before, nothing happens and the answer
        says which file it is. A song with several files needs the file_id."""
        off = files_must_stay()
        if off:
            return api_error("DELETING_OFF", off, 403)
        body = _body()
        track_id, refused = _entity("track", body.get("track_id"))
        if refused:
            return refused
        files = _song_files(track_id)
        asked = body.get("file_id") or (files[0]["file_id"] if len(files) == 1 else None)
        if not files:
            return api_error("NOT_FOUND", "This song has no file.", 404)
        if asked is None:
            return api_success({"deleted": False, "files": [_told_file(f) for f in files],
                                "note": "This song has several files. Send the file_id of the wrong one."})
        file = next((f for f in files if f["file_id"] == asked), None)
        if file is None:
            return api_error("NOT_FOUND", "This song has no file with that file_id.", 404)
        web = f"/api/library/v2/albums/{file['album_id']}/file-delete"
        if not body.get("preview_token"):
            def shown(answer):
                item = (answer["files"] or [{"reason": "in the library of one person, who removes it there"}])[0]
                can = bool(item.get("deletable")) or item["reason"] == "already_gone"
                return {"deleted": False, "needs_confirmation": can, "file": {
                            **_told_file(file), **_pick(item, "path", "size"),
                            **({} if item.get("deletable") else {"why": item["reason"]})},
                        **({"preview_token": answer["preview_token"]} if can else {}),
                        "note": "Nothing was deleted. Show the person which file it is and ask. Then send the "
                                "preview_token, and download_again false if the song shouldn't be looked for again. "
                                "The file goes to the deleted files, where it can be put back." if can else
                                "This file can't be deleted from here."}
            return _relayed("GET", f"{web}-preview", shown, query={"file_ids": str(asked)})
        again = body.get("download_again") is not False
        return _relayed("POST", web, lambda answer: {
            "deleted": answer["operation"]["status"] == "completed", "file": _told_file(file), "download_again": again,
            **({"why": why} if (why := [i["error"] for i in answer["operation"]["items"] if i.get("error")]) else {})},
            body={"preview_token": str(body["preview_token"]), "file_ids": [asked],
                  **({} if again else {"unmonitor": True})})

    @route("/deleted-files")
    def maintenance_deleted_files(worker):
        """What was deleted and can be put back, the last one first. ?search in
        the path, ?page, ?limit."""
        page, limit = parse_pagination(request, max_limit=100)
        wanted = (request.args.get("search") or "").strip().casefold()

        def shown(answer):
            rows = [row for row in answer["entries"] if wanted in str(row["original_path"]).casefold()]
            rows.sort(key=lambda row: row["deleted_at"] or "", reverse=True)
            return {"files": [_pick(row, "id", "original_path", "size", "deleted_at", "source")
                              for row in rows[(page - 1) * limit:page * limit]],
                    "total": len(rows), "page": page, "keep_days": answer["keep_days"]}
        return _relayed("GET", "/api/deleted-files", shown)

    @route("/deleted-files/restore", ["POST"])
    def maintenance_restore_files(worker):
        """Put deleted files back where they were. Body: {ids}, at most 20.
        Never over a file that is there now."""
        ids = _body().get("ids")
        if not isinstance(ids, list) or not 0 < len(ids) <= FIX_MOST or not all(isinstance(i, str) for i in ids):
            return api_error("BAD_REQUEST", f"ids must be a list of 1 to {FIX_MOST} ids from the deleted files.", 400)
        note = ("They are back on disk. The library still counts them as deleted: run orphan_file_detector, then fix "
                "its finding with index.")
        return _relayed("POST", "/api/deleted-files/restore",
                        lambda answer: {**_pick(answer, "restored", "errors"), "note": note}, body={"ids": ids})

    # ---- who changed what in the catalogue ----

    @bp.route("/metadata-history", methods=["GET"])
    @require_api_key
    def metadata_history():
        """The changes of one run (run_id) or about one artist, album or track
        (entity_type, entity_id), only some fields if asked. With neither, the
        runs, newest first."""
        page, limit = parse_pagination(request, default_limit=50, max_limit=200)
        kind, run_id = request.args.get("entity_type"), request.args.get("run_id")
        if not (kind or run_id):
            return _relayed("GET", "/api/library/v2/metadata-history",
                            lambda answer: {"runs": [_run_summary(run) for run in answer["runs"]]},
                            query={"limit": limit})
        # one more than the page: is there another
        query = {"limit": limit + 1, "offset": (page - 1) * limit, "fields": request.args.get("fields") or ""}
        if run_id:
            query["run_id"] = run_id
        if kind:
            entity_id, refused = _entity(kind, request.args.get("entity_id"))
            if refused:
                return refused
            query.update(entity_type=kind.strip().lower(), entity_id=entity_id)
        return _relayed("GET", "/api/library/v2/metadata-history", lambda answer: {
            "changes": [_change_row(row) for row in answer["changes"][:limit]], "page": page,
            "has_next": len(answer["changes"]) > limit}, query=query)

    @bp.route("/metadata-history/revert", methods=["POST"])
    @require_api_key
    def metadata_history_revert():
        """Take changes back: a run (run_id), some (change_ids) or all about one
        artist, album or track (entity_type, entity_id), only some fields if
        asked. A dry run unless dry_run is false. What is locked stays."""
        from core.library2 import locks
        body = {key: value for key, value in _body().items() if value not in (None, "", [])}
        if body.get("entity_type"):
            body["entity_id"], refused = _entity(body["entity_type"], body.get("entity_id"))
            if refused:
                return refused
        with locks.automation():
            return _relayed("POST", "/api/library/v2/metadata-history/revert", _reverted, body=body)

    @bp.route("/metadata-history/backups", methods=["GET"])
    @require_api_key
    def metadata_history_backups():
        """SoulSync's own database backups, newest first."""
        return _relayed("GET", "/api/database/backups", lambda answer: {
            "backups": [_pick(b, "filename", "created", "size_mb", "version") for b in answer["backups"]]})

    @bp.route("/metadata-history/adopt-backup", methods=["POST"])
    @require_api_key
    def metadata_history_adopt_backup():
        """Read what changed since a backup into the history. Body: {filename}.
        Changes no metadata."""
        return _relayed("POST", "/api/library/v2/metadata-history/adopt-backup", body=_body())

    @bp.route("/metadata-history/tag-writes", methods=["GET"])
    @require_api_key
    def metadata_history_tag_writes():
        """What was written into the tags of music files, newest first."""
        _page, limit = parse_pagination(request, default_limit=20, max_limit=100)
        return _relayed("GET", "/api/library/v2/tag-history/batches", query={"limit": limit})

    @bp.route("/metadata-history/tag-writes/<batch_id>/undo", methods=["POST"])
    @require_api_key
    def metadata_history_tag_write_undo(batch_id):
        """Put the tags of one such write back into the files."""
        return _relayed("POST", f"/api/library/v2/tag-history/batches/{batch_id}/undo")
