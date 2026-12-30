"""the Processync worker channel: pairing claims, heartbeats and the
job exchange, plus the admin surface Settings > Devices > Workers
drives (design-worker.md §4).

two doors, two credentials, never mixed:

- the channel door is signed with the worker's own Ed25519 key and
  checked by the web_server worker gate before any of these views run;
  the gate leaves the paired worker on g.worker (or the pairing claim
  on g.worker_claim for the poll). a session, a device token or an api
  key gets nothing here.
- the admin door is the owner's session (@admin_only), the same as the
  rest of the devices surface.

enrollment itself is unsigned: the claim a worker opens is bound to
its key, shows its owner a short code, and does nothing until an admin
approves it here. approving creates the worker switched OFF.
"""

from __future__ import annotations

import json
import logging
import time

from flask import Blueprint, g, jsonify, request, send_file

from core.connect.identity import b64url_decode
from core.devices_i18n import _t
from core.permissions import public, worker_only
from core.profile_context import admin_only
from core.workers import service, store

logger = logging.getLogger(__name__)

_get_database = None
_config_manager = None


def configure(*, get_database, config_manager, get_video_database=None) -> None:
    global _get_database, _config_manager
    _get_database = get_database
    _config_manager = config_manager
    if get_video_database is not None:
        service.set_video_db_getter(get_video_database)


def _db():
    return _get_database()


def _secret_hex() -> str:
    from core.connect.server_key import server_identity
    return server_identity(_db(), _config_manager).key


def _body() -> dict:
    return request.get_json(silent=True) or {}


def _refuse(status: int, code: str, words: str):
    return jsonify({"error": code, "message": words}), status


def _flag_reason(stored):
    """the reason stored on the row is the store's own English constant; say it
    in the reader's language (anything else on the row is data and stays)"""
    if stored == store.FLAG_REASON:
        return _t("workers.flagReason", store.FLAG_REASON)
    return stored


def _worker_public(row) -> dict:
    flagged = store.worker_flagged(row, now=time.time())
    return {
        "id": row["id"],
        "name": row["name"] or row["lookup_id"][:12],
        "fingerprint": row["lookup_id"][:12],
        "platform": row["platform"],
        "worker_version": row["worker_version"],
        "enabled": bool(row["enabled"]),
        "revoked": row["revoked_at"] is not None,
        # the §10 flag: the server stopped offering this worker jobs
        # for a while because its work was not checking out
        "flagged": flagged,
        "flagged_reason": _flag_reason(row["flagged_reason"]) if flagged else None,
        "flagged_until": row["flagged_until"] if flagged else None,
        "jobs_completed": store.count_completed(_db(), int(row["id"])),
        "jobs_failed": int(row["jobs_failed"] or 0),
        "last_seen_at": row["last_seen_at"],
        "created_at": row["created_at"],
    }


def create_blueprint() -> Blueprint:
    bp = Blueprint("workers_api", __name__)

    # ── enrollment ────────────────────────────────────────────────

    @bp.post("/api/workers/claims")
    @public
    def open_claim():
        body = _body()
        try:
            public_key = b64url_decode(str(body.get("public_key") or ""))
        except Exception:  # noqa: BLE001
            public_key = b""
        if len(public_key) != 32:
            return _refuse(400, "bad_key", _t("workers.badKey",
                                              "that public key does not check out"))
        # who is asking, by the codebase's own reckoning (the connect
        # stack's client_ip): the per-address claim caps in the store
        # are what stop one caller minting keys to hold every slot
        from core.connect.public_url import client_ip
        made = store.create_claim(
            _db(), secret_hex=_secret_hex(), public_key=public_key,
            hostname=str(body.get("hostname") or ""), platform=str(body.get("platform") or ""),
            worker_version=str(body.get("worker_version") or ""), now=time.time(),
            source_ip=client_ip(request.remote_addr or "", request.headers))
        if made is None:
            return _refuse(429, "too_many_claims", _t(
                "workers.tooManyClaims",
                "too many pairing asks are waiting on this server; "
                "approve or deny some in Settings first"))
        return jsonify({"claim_id": made["claim_id"], "short_code": made["code"],
                        "expires_in": store.CLAIM_LIFETIME_S})

    @bp.get("/api/workers/claims/<claim_id>")
    @worker_only
    def poll_claim(claim_id):
        # the gate verified the signature against this claim's key and
        # left the claim on g; anything else reaching here is refused
        claim = getattr(g, "worker_claim", None)
        if claim is None or claim["id"] != claim_id:
            return _refuse(403, "not_your_claim", _t(
                "workers.notYourClaim", "that pairing ask is not this key's"))
        return jsonify({"status": store.claim_status(claim, now=time.time())})

    # ── admin: pairing asks ───────────────────────────────────────

    @bp.get("/api/workers/claims")
    @admin_only
    def list_claims():
        return jsonify({"success": True,
                        "claims": store.pending_claims(_db(), now=time.time())})

    @bp.post("/api/workers/claims/<claim_id>/approve")
    @admin_only
    def approve_claim(claim_id):
        worker = store.approve_claim(_db(), claim_id, now=time.time())
        if worker is None:
            return _refuse(404, "no_such_claim", _t(
                "workers.claimGoneExpired",
                "that pairing ask is gone, already answered, or expired"))
        return jsonify({"success": True, "worker": _worker_public(worker)})

    @bp.post("/api/workers/claims/<claim_id>/deny")
    @admin_only
    def deny_claim(claim_id):
        if not store.deny_claim(_db(), claim_id):
            return _refuse(404, "no_such_claim", _t(
                "workers.claimGone", "that pairing ask is gone or already answered"))
        return jsonify({"success": True})

    # ── admin: the workers themselves ─────────────────────────────

    @bp.get("/api/workers")
    @admin_only
    def list_workers():
        return jsonify({"success": True,
                        "enabled": service.master_enabled(_config_manager),
                        # song analysis is switched off: nothing for them to do
                        "analysis_on": service.analysis_on(_config_manager),
                        # the per-type switches (workers.<type>.enabled)
                        "loudness_enabled": service.type_config_enabled(
                            _config_manager, store.JOB_LOUDNESS),
                        "markers_enabled": service.type_config_enabled(
                            _config_manager, store.JOB_MARKERS),
                        "thumbnails_enabled": service.type_config_enabled(
                            _config_manager, store.JOB_THUMBNAILS),
                        "hear_enabled": service.type_config_enabled(
                            _config_manager, store.JOB_HEAR),
                        "workers": [_worker_public(r) for r in store.all_workers(_db())]})

    @bp.patch("/api/workers/<int:worker_id>")
    @admin_only
    def change_worker(worker_id):
        body = _body()
        changed = False
        if "enabled" in body:
            changed = store.set_enabled(_db(), worker_id, bool(body.get("enabled"))) or changed
        if "name" in body:
            changed = store.rename(_db(), worker_id, str(body.get("name") or "")) or changed
        row = store.worker_by_id(_db(), worker_id)
        if row is None:
            return _refuse(404, "no_such_worker", _t("workers.noWorker", "no worker by that id"))
        return jsonify({"success": True, "changed": changed, "worker": _worker_public(row)})

    @bp.delete("/api/workers/<int:worker_id>")
    @admin_only
    def revoke_worker(worker_id):
        if not store.revoke(_db(), worker_id, now=time.time()):
            return _refuse(404, "no_such_worker", _t(
                "workers.noLiveWorker", "no live worker by that id"))
        # revocation ends the worker's leases in the store; its staged
        # sheets are filesystem, so the sweep takes them with it. the
        # revocation has already committed: a sweep that fails (the
        # cache root, the database) must not report it as failed —
        # the sheets are swept again on the next claim
        try:
            service.sweep_staging(_db(), now=time.time())
        except Exception:  # noqa: BLE001 - housekeeping, never the answer
            logger.exception("staging sweep failed after revoking worker %s", worker_id)
        return jsonify({"success": True})

    @bp.patch("/api/workers/settings")
    @admin_only
    def change_settings():
        body = _body()
        if "enabled" in body and _config_manager is not None:
            _config_manager.set("workers.enabled", bool(body.get("enabled")))
        # one switch per job type, beside the master switch
        for field, job_type in (("loudness_enabled", store.JOB_LOUDNESS),
                                ("markers_enabled", store.JOB_MARKERS),
                                ("thumbnails_enabled", store.JOB_THUMBNAILS),
                                ("hear_enabled", store.JOB_HEAR)):
            if field in body and _config_manager is not None:
                _config_manager.set(f"workers.{job_type}.enabled", bool(body.get(field)))
        return jsonify({"success": True,
                        "enabled": service.master_enabled(_config_manager),
                        "loudness_enabled": service.type_config_enabled(
                            _config_manager, store.JOB_LOUDNESS),
                        "markers_enabled": service.type_config_enabled(
                            _config_manager, store.JOB_MARKERS),
                        "thumbnails_enabled": service.type_config_enabled(
                            _config_manager, store.JOB_THUMBNAILS),
                        "hear_enabled": service.type_config_enabled(
                            _config_manager, store.JOB_HEAR)})

    # ── the channel: heartbeat ────────────────────────────────────

    @bp.post("/api/workers/heartbeat")
    @worker_only
    def heartbeat():
        worker = getattr(g, "worker", None)
        if worker is None:
            return _refuse(401, "worker_unknown", _t("workers.notPaired", "this worker is not paired with this server"))
        body = _body()
        caps = body.get("capabilities")
        store.touch(_db(), int(worker["id"]),
                    worker_version=str(body.get("worker_version") or worker["worker_version"]),
                    capabilities_json=json.dumps(caps)[:4000] if caps is not None else None,
                    now=time.time())
        worker = store.worker_by_id(_db(), int(worker["id"])) or worker  # what it can do, as just said
        return jsonify({
            "enabled": service.worker_wanted(_config_manager, worker),
            "server_time": int(time.time()),
        })

    # ── the channel: jobs ─────────────────────────────────────────

    @bp.post("/api/workers/jobs/claim")
    @worker_only
    def claim_job():
        worker = getattr(g, "worker", None)
        if worker is None:
            return _refuse(401, "worker_unknown", _t("workers.notPaired", "this worker is not paired with this server"))
        body = _body()
        types = body.get("types") or [store.JOB_ANALYSIS]
        if not isinstance(types, list):
            types = [store.JOB_ANALYSIS]
        # leases lapse lazily, and a lapsed (or revoked) thumbnails
        # job's staged sheets go with the sweep that runs here. the
        # sweep is housekeeping: if it fails (the cache root, the
        # database), claims for every job type must still answer
        try:
            service.sweep_staging(_db(), now=time.time())
        except Exception:  # noqa: BLE001 - housekeeping, never the answer
            logger.exception("staging sweep failed on the claim route")
        # the worker's order is the server's order: the first type that
        # leases wins; a type this worker may not have is skipped
        many = body.get("max_jobs")
        many = many if isinstance(many, int) and not isinstance(many, bool) else 1
        for job_type in types:
            if job_type not in store.JOB_TYPES:
                continue
            if job_type == store.JOB_HEAR and many > 1:
                docs = service.offer_hear_jobs(_db(), _config_manager, worker, many, now=time.time())
                if docs:
                    return jsonify({"jobs": docs})
                continue
            doc = service.offer_job(_db(), _config_manager, worker, str(job_type),
                                    now=time.time())
            if doc is not None:
                return jsonify(doc)
        return "", 204

    @bp.get("/api/workers/jobs/<job_id>/input")
    @worker_only
    def job_input(job_id):
        worker = getattr(g, "worker", None)
        if worker is None:
            return _refuse(401, "worker_unknown", _t("workers.notPaired", "this worker is not paired with this server"))
        job = store.job_by_id(_db(), job_id)
        if not store.job_held_by(job, int(worker["id"]), now=time.time()):
            return _refuse(403, "not_your_job", _t(
                "workers.jobNotYoursRead", "that job is not this worker's to read"))
        local = service.resolve_job_input(_db(), _config_manager, job)
        if not local:
            return _refuse(404, "input_gone", _t(
                "workers.fileGone", "that file is not on this server anymore"))
        answer = send_file(local, conditional=True)
        if job["job_type"] in store.VIDEO_JOBS and request.method == "GET" and answer.status_code in (200, 206):
            # a whole film, not one song: it makes way for the streams as it goes
            start = answer.content_range.start if answer.status_code == 206 else 0
            answer.direct_passthrough = False
            answer.call_on_close(getattr(answer.response, "close", lambda: None))
            answer.response = service.paced(local, start, answer.content_length)
        return answer

    @bp.post("/api/workers/jobs/<job_id>/heartbeat")
    @worker_only
    def job_heartbeat(job_id):
        worker = getattr(g, "worker", None)
        if worker is None:
            return _refuse(401, "worker_unknown", _t("workers.notPaired", "this worker is not paired with this server"))
        if not store.extend_lease(_db(), job_id, int(worker["id"]), now=time.time()):
            return _refuse(403, "not_your_job", _t(
                "workers.leaseNotYours", "that job's lease is not this worker's to extend"))
        return jsonify({"success": True})

    @bp.post("/api/workers/jobs/<job_id>/result-file/<name>")
    @worker_only
    def job_result_file(job_id, name):
        """one sheet of a thumbnails job, posted raw before its result.
        the sheets wait in the job's staging area until the result
        checks them against its manifest. a refusal past the size
        caps cleans the staging area up; a malformed name refuses
        only that upload — the job and its earlier sheets stand."""
        worker = getattr(g, "worker", None)
        if worker is None:
            return _refuse(401, "worker_unknown", _t("workers.notPaired", "this worker is not paired with this server"))
        job = store.job_by_id(_db(), job_id)
        if not store.job_held_by(job, int(worker["id"]), now=time.time()):
            return _refuse(403, "not_your_job", _t(
                "workers.jobNotYoursFinish", "that job is not this worker's to finish"))
        if job["job_type"] != store.JOB_THUMBNAILS:
            return _refuse(400, "wrong_job_type", _t(
                "workers.thumbnailOnly", "only a thumbnails job takes sheet uploads"))
        try:
            size = service.save_result_file(job, name, request.get_data(cache=True) or b"")
        except service.SheetTooLarge as e:
            service.discard_staged(job_id)
            return _refuse(413, "sheet_refused", str(e))
        except service.InvalidResult as e:
            return _refuse(400, "sheet_refused", str(e))
        return jsonify({"success": True, "size_bytes": size})

    @bp.post("/api/workers/jobs/<job_id>/result")
    @worker_only
    def job_result(job_id):
        worker = getattr(g, "worker", None)
        if worker is None:
            return _refuse(401, "worker_unknown", _t("workers.notPaired", "this worker is not paired with this server"))
        job = store.job_by_id(_db(), job_id)
        if not store.job_held_by(job, int(worker["id"]), now=time.time()):
            return _refuse(403, "not_your_job", _t(
                "workers.jobNotYoursFinish", "that job is not this worker's to finish"))
        try:
            service.record_result(_db(), worker, job, _body(), now=time.time(),
                                  config_manager=_config_manager)
        except service.InvalidResult as e:
            return _refuse(400, "invalid_result", str(e))
        return jsonify({"success": True})

    @bp.post("/api/workers/jobs/<job_id>/fail")
    @worker_only
    def job_fail(job_id):
        worker = getattr(g, "worker", None)
        if worker is None:
            return _refuse(401, "worker_unknown", _t("workers.notPaired", "this worker is not paired with this server"))
        job = store.job_by_id(_db(), job_id)
        if not store.job_held_by(job, int(worker["id"]), now=time.time()):
            return _refuse(403, "not_your_job", _t(
                "workers.jobNotYoursFinish", "that job is not this worker's to finish"))
        service.record_failure(_db(), worker, job,
                               str(_body().get("error") or "worker failed"),
                               now=time.time())
        return jsonify({"success": True})

    return bp
