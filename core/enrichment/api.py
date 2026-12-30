"""Generic Flask routes for enrichment-bubble status / pause / resume.

Replaces 30 near-identical per-service routes that web_server.py used
to hand-roll. The blueprint reads the registry in ``core.enrichment.services``
and dispatches:

    GET  /api/enrichment/<service_id>/status
    POST /api/enrichment/<service_id>/pause
    POST /api/enrichment/<service_id>/resume

A 404 is returned for unknown service ids. every route here is admin only
(#2196): the workers, what they matched and the controls are server
maintenance, and nothing a member uses reads them. Per-service quirks (Spotify
rate-limit guard, auto-pause token cleanup, persisted-pause config keys)
are encoded as data on the ``EnrichmentService`` descriptor — there is
no branching on service id inside this module.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from flask import Blueprint, jsonify, request

from core.enrichment.services import EnrichmentService, get_service
from core.enrichment.unmatched import (
    SERVICE_ENTITY_SUPPORT,
    UnmatchedQueryError,
    supported_entity_types,
)
from utils.logging_config import get_logger
from core.profile_context import admin_only


logger = get_logger("enrichment.api")


# Hooks the host wires up so the blueprint can persist pause state and
# clean up auto-pause / yield-override sets without circular imports.
_config_set: Optional[Callable[[str, Any], None]] = None
_config_get: Optional[Callable[[str, Any], Any]] = None
_auto_paused_discard: Optional[Callable[[str], None]] = None
_yield_override_add: Optional[Callable[[str], None]] = None
_db_getter: Optional[Callable[[], Any]] = None


def configure(
    *,
    config_set: Optional[Callable[[str, Any], None]] = None,
    config_get: Optional[Callable[[str, Any], Any]] = None,
    auto_paused_discard: Optional[Callable[[str], None]] = None,
    yield_override_add: Optional[Callable[[str], None]] = None,
    db_getter: Optional[Callable[[], Any]] = None,
) -> None:
    """Wire host-side mutators that the generic routes call after pause/resume.

    Each is optional — pass None for hosts that don't have a corresponding
    mechanism (e.g. tests). ``db_getter`` returns the live ``MusicDatabase``
    for the unmatched-browser routes; ``config_get``/``config_set`` read and
    write the per-worker priority override.
    """
    global _config_set, _config_get, _auto_paused_discard, _yield_override_add, _db_getter
    _config_set = config_set
    _config_get = config_get
    _auto_paused_discard = auto_paused_discard
    _yield_override_add = yield_override_add
    _db_getter = db_getter


def _persist_paused(service: EnrichmentService, paused: bool) -> None:
    if not service.config_paused_key or _config_set is None:
        return
    try:
        _config_set(service.config_paused_key, paused)
    except Exception as e:
        logger.warning(
            "Persisting pause flag for %s failed: %s", service.id, e
        )


def _yield_name(service: EnrichmentService):
    from core.enrichment.yield_policy import yield_name_for_service
    return yield_name_for_service(service.id, service.auto_pause_token)


def _drop_auto_pause_marker(service: EnrichmentService) -> None:
    name = _yield_name(service)
    if name is None or _auto_paused_discard is None:
        return
    try:
        _auto_paused_discard(name)
    except Exception as e:
        logger.debug("auto-pause marker discard: %s", e)


def _add_yield_override(service: EnrichmentService) -> None:
    name = _yield_name(service)
    if name is None or _yield_override_add is None:
        return
    try:
        _yield_override_add(name)
    except Exception as e:
        logger.debug("yield override add: %s", e)


# ── status TTL cache ─────────────────────────────────────────────────────────
# get_stats() runs live COUNT queries; right after a restart those contend with
# the resuming workers and take seconds each. The frontend's fallback pollers
# (pre-websocket-connect) then stack duplicate heavy reads until the request
# queue is saturated — which delays the socket handshake that would silence
# them. A short per-service cache caps the cost at one stats read per service
# per window no matter how many polls pile up. Time source injectable for tests.
_STATUS_TTL_SECONDS = 2.0
# Idle services keep their answer far longer: get_stats() runs ~6 whole-table
# aggregates against a multi-GB library db, and the dashboard's 10s fallback
# poll re-collected all ~18 services through this cache with a 2s TTL — i.e.
# always cold (perf sweep, Aug 2026). A RUNNING service's numbers move, so it
# keeps the short TTL; pause/resume still reflect instantly because those
# endpoints call _invalidate_status_cache.
_STATUS_IDLE_TTL_SECONDS = 30.0
_status_cache: dict = {}          # service_id -> (monotonic_ts, stats_dict)
_status_cache_lock = threading.Lock()
_status_cleared = 0               # a pause while something counts: that count is from before
# the bell asks every 3 seconds, and counting takes seconds on a big library
_STALE_FOR_SECONDS = 300.0
_counting_behind: set = set()
_behind: Optional[ThreadPoolExecutor] = None


def _cached_stats(service: EnrichmentService, now: Optional[float] = None) -> dict:
    t = time.monotonic() if now is None else now
    with _status_cache_lock:
        hit = _status_cache.get(service.id)
        if hit:
            ttl = _STATUS_TTL_SECONDS if hit[1].get('running') else _STATUS_IDLE_TTL_SECONDS
            if t - hit[0] < ttl:
                return hit[1]
        cleared = _status_cleared
    worker = service.get_worker()
    stats = service.fallback_status() if worker is None else worker.get_stats()
    with _status_cache_lock:
        if cleared == _status_cleared:
            _status_cache[service.id] = (t, stats)
    return stats


def stats_at_hand(service: EnrichmentService) -> dict:
    """what was counted last, with a new count behind it: a page that asks again
    in a moment never waits for one. nothing counted lately: it's counted now"""
    global _behind
    with _status_cache_lock:
        hit = _status_cache.get(service.id)
        if hit and time.monotonic() - hit[0] < _STALE_FOR_SECONDS:
            if service.id not in _counting_behind:
                _counting_behind.add(service.id)
                if _behind is None:
                    _behind = ThreadPoolExecutor(1, thread_name_prefix="enrichment-counts")
                _behind.submit(_count_behind, service)
            return hit[1]
    return _cached_stats(service)


def _count_behind(service: EnrichmentService) -> None:
    try:
        _cached_stats(service)
    except Exception as e:   # noqa: BLE001 - the old numbers stay a little longer
        logger.debug("counting %s behind the bell failed: %s", service.id, e)
    finally:
        with _status_cache_lock:
            _counting_behind.discard(service.id)


def _invalidate_status_cache(service_id: Optional[str] = None) -> None:
    """Drop cached stats (one service, or all) — pause/resume must reflect
    immediately, not after the TTL."""
    global _status_cleared
    with _status_cache_lock:
        _status_cleared += 1
        if service_id is None:
            _status_cache.clear()
        else:
            _status_cache.pop(service_id, None)


def create_blueprint() -> Blueprint:
    """Build the Flask blueprint — call once during host startup."""
    bp = Blueprint('enrichment_api', __name__)

    @bp.route('/api/enrichment/status-all', methods=['GET'])
    @admin_only
    def enrichment_status_all():
        """Every service's status in ONE response — the page-load hydrate
        (replaces ~13 individual /status requests). Collected CONCURRENTLY:
        a serial pass would SUM the slow collectors (jiosaavn/bandcamp run
        3-4s cold) into a 10s+ request. A failing service degrades to its own
        error field, never the whole bundle."""
        from core.enrichment.services import all_services
        services = all_services()

        def one(svc):
            try:
                return svc.id, _cached_stats(svc)
            except Exception as e:   # noqa: BLE001 - per-service isolation
                logger.error("status-all: %s failed: %s", svc.id, e)
                return svc.id, {'error': str(e)}

        out = {}
        if services:
            with ThreadPoolExecutor(max_workers=min(8, len(services))) as ex:
                for sid, payload in ex.map(one, services):
                    out[sid] = payload
        return jsonify({'services': out}), 200

    @bp.route('/api/enrichment/<service_id>/status', methods=['GET'])
    @admin_only
    def enrichment_status(service_id: str):
        service = get_service(service_id)
        if service is None:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        try:
            return jsonify(_cached_stats(service)), 200
        except Exception as e:
            logger.error("Error getting %s enrichment status: %s", service.id, e)
            return jsonify({'error': str(e)}), 500

    @bp.route('/api/enrichment/<service_id>/pause', methods=['POST'])
    @admin_only
    def enrichment_pause(service_id: str):
        service = get_service(service_id)
        if service is None:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        worker = service.get_worker()
        if worker is None:
            return jsonify({
                'error': f'{service.display_name} enrichment worker not initialized',
            }), 400
        try:
            worker.pause()
            _invalidate_status_cache(service.id)   # the click must reflect instantly
            _persist_paused(service, True)
            _drop_auto_pause_marker(service)
            logger.info("%s worker paused via UI", service.display_name)
            return jsonify({'status': 'paused'}), 200
        except Exception as e:
            logger.error("Error pausing %s worker: %s", service.id, e)
            return jsonify({'error': str(e)}), 500

    @bp.route('/api/enrichment/<service_id>/resume', methods=['POST'])
    @admin_only
    def enrichment_resume(service_id: str):
        service = get_service(service_id)
        if service is None:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        worker = service.get_worker()
        if worker is None:
            return jsonify({
                'error': f'{service.display_name} enrichment worker not initialized',
            }), 400
        # Pre-resume guard (e.g. Spotify rate-limit ban). Returns
        # (http_status, error_message) when blocking, None when ok.
        if service.pre_resume_check is not None:
            try:
                blocked = service.pre_resume_check()
            except Exception as e:
                logger.error("Pre-resume check for %s raised: %s", service.id, e)
                blocked = None
            if blocked is not None:
                http_status, message = blocked
                payload: dict = {'error': message}
                if http_status == 429:
                    payload['rate_limited'] = True
                return jsonify(payload), http_status
        try:
            worker.resume()
            _invalidate_status_cache(service.id)   # the click must reflect instantly
            _persist_paused(service, False)
            _drop_auto_pause_marker(service)
            _add_yield_override(service)
            logger.info("%s worker resumed via UI", service.display_name)
            return jsonify({'status': 'running'}), 200
        except Exception as e:
            logger.error("Error resuming %s worker: %s", service.id, e)
            return jsonify({'error': str(e)}), 500

    @bp.route('/api/enrichment/<service_id>/breakdown', methods=['GET'])
    @admin_only
    def enrichment_breakdown(service_id: str):
        """matched / not_found / pending tallies per entity type for the modal."""
        if service_id not in SERVICE_ENTITY_SUPPORT:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        if _db_getter is None:
            return jsonify({'error': 'database unavailable'}), 503
        try:
            db = _db_getter()
            if request.args.get('fresh'):
                # the Refresh button: the library itself may have moved
                from core.enrichment.unmatched import invalidate_unmatched_snapshots
                invalidate_unmatched_snapshots(universe=True)
            entities = list(supported_entity_types(service_id))
            # artists, albums and tracks are read side by side: the first open
            # waits for the slowest of them, not for all three in a row
            if len(entities) > 1:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=len(entities)) as pool:
                    counts = list(pool.map(
                        lambda entity: db.get_enrichment_breakdown(service_id, entity), entities))
            else:
                counts = [db.get_enrichment_breakdown(service_id, entity) for entity in entities]
            breakdown = dict(zip(entities, counts, strict=True))
            return jsonify({'service': service_id, 'breakdown': breakdown}), 200
        except UnmatchedQueryError as e:
            return jsonify({'error': str(e)}), 400
        except Exception as e:
            logger.error("Error building %s enrichment breakdown: %s", service_id, e)
            return jsonify({'error': str(e)}), 500

    @bp.route('/api/enrichment/<service_id>/unmatched', methods=['GET'])
    @admin_only
    def enrichment_unmatched(service_id: str):
        """Paginated list of items this source hasn't matched (for manual match).

        Query params: ``entity_type`` (artist|album|track), ``status``
        (not_found|pending|unmatched), ``q`` (name search), ``limit``, ``offset``.
        """
        if service_id not in SERVICE_ENTITY_SUPPORT:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        if _db_getter is None:
            return jsonify({'error': 'database unavailable'}), 503

        entity_type = (request.args.get('entity_type') or 'artist').strip()
        status = (request.args.get('status') or 'not_found').strip()
        query = (request.args.get('q') or '').strip() or None
        try:
            limit = int(request.args.get('limit', 50))
            offset = int(request.args.get('offset', 0))
        except (TypeError, ValueError):
            return jsonify({'error': 'limit/offset must be integers'}), 400

        try:
            result = _db_getter().get_enrichment_unmatched(
                service_id, entity_type, status, query, limit, offset
            )
        except UnmatchedQueryError as e:
            return jsonify({'error': str(e)}), 400
        except Exception as e:
            logger.error("Error listing %s unmatched %ss: %s", service_id, entity_type, e)
            return jsonify({'error': str(e)}), 500

        result.update({
            'service': service_id,
            'entity_type': entity_type,
            'status': status,
            'limit': limit,
            'offset': offset,
            'entity_types': list(supported_entity_types(service_id)),
        })
        return jsonify(result), 200

    @bp.route('/api/enrichment/<service_id>/retry', methods=['POST'])
    @admin_only
    def enrichment_retry(service_id: str):
        """Re-queue item(s) so the worker re-attempts them.

        Body: ``entity_type`` (artist|album|track), ``scope`` (item|failed),
        ``entity_id`` (required when scope='item'). 'failed' re-queues every
        not_found item of that entity type.
        """
        if service_id not in SERVICE_ENTITY_SUPPORT:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        if _db_getter is None:
            return jsonify({'error': 'database unavailable'}), 503

        data = request.get_json(silent=True) or {}
        entity_type = (data.get('entity_type') or 'artist').strip()
        scope = (data.get('scope') or 'item').strip()
        entity_id = data.get('entity_id')
        try:
            count = _db_getter().reset_enrichment(service_id, entity_type, scope, entity_id)
        except UnmatchedQueryError as e:
            return jsonify({'error': str(e)}), 400
        except Exception as e:
            logger.error("Error re-queuing %s %s (%s): %s", service_id, entity_type, scope, e)
            return jsonify({'error': str(e)}), 500
        return jsonify({'success': True, 'reset': count, 'service': service_id,
                        'entity_type': entity_type, 'scope': scope}), 200

    @bp.route('/api/enrichment/retry-all-failed', methods=['POST'])
    @admin_only
    def enrichment_retry_all_failed():
        """The hub-level sweep (video parity): re-queue every not_found item
        across ALL workers and ALL entity types in one shot. Per-service
        failures are skipped, not fatal — one broken worker must not block
        the rest of the sweep."""
        if _db_getter is None:
            return jsonify({'error': 'database unavailable'}), 503
        db = _db_getter()
        total = 0
        per_service: dict = {}
        for service_id, entities in SERVICE_ENTITY_SUPPORT.items():
            svc_total = 0
            for entity_type in entities:
                try:
                    svc_total += int(db.reset_enrichment(service_id, entity_type,
                                                         'failed', None) or 0)
                except Exception as e:
                    logger.warning("retry-all sweep: %s/%s failed: %s",
                                   service_id, entity_type, e)
            if svc_total:
                per_service[service_id] = svc_total
            total += svc_total
        logger.info("Enrichment retry-all sweep re-queued %d item(s) across %d worker(s)",
                    total, len(per_service))
        return jsonify({'success': True, 'reset': total, 'services': per_service}), 200

    @bp.route('/api/enrichment/<service_id>/verify-matches', methods=['POST'])
    @admin_only
    def enrichment_verify_matches(service_id: str):
        """Targeted repair of the pre-fix corruption classes for one worker
        (MusicDatabase.verify_enrichment_matches): reset every artist
        id-collision cluster (the smear fingerprint) and every matched row
        with a degenerate title (the empty-normalization class). Pure SQL +
        a local title scan — no API calls; the fixed worker rematches the
        reset rows on its next pass."""
        if service_id not in SERVICE_ENTITY_SUPPORT:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        if _db_getter is None:
            return jsonify({'error': 'database unavailable'}), 503
        try:
            result = _db_getter().verify_enrichment_matches(service_id)
        except Exception as e:
            logger.error("verify-matches failed for %s: %s", service_id, e)
            return jsonify({'error': str(e)}), 500
        return jsonify({'success': True, 'service': service_id, **result}), 200

    @bp.route('/api/enrichment/verify-matches', methods=['POST'])
    @admin_only
    def enrichment_verify_matches_all():
        """The hub-level Verify matches: the same repair across ALL workers.
        The degenerate-title scan is service-independent, so it runs once and
        every service resets against it. Per-service failures are skipped,
        not fatal — same contract as retry-all-failed."""
        if _db_getter is None:
            return jsonify({'error': 'database unavailable'}), 503
        db = _db_getter()
        try:
            degenerates = db.degenerate_entity_ids()
        except Exception as e:
            logger.error("verify-matches degenerate scan failed: %s", e)
            degenerates = {}
        totals = {'collision_clusters': 0, 'collision_rows': 0, 'degenerate_reset': 0}
        per_service: dict = {}
        for service_id in SERVICE_ENTITY_SUPPORT:
            try:
                result = db.verify_enrichment_matches(service_id, degenerates=degenerates)
            except Exception as e:
                logger.warning("verify-matches sweep: %s failed: %s", service_id, e)
                continue
            touched = (result.get('collision_rows', 0) or 0) + (result.get('degenerate_reset', 0) or 0)
            if touched:
                per_service[service_id] = result
            for k in totals:
                totals[k] += result.get(k, 0) or 0
        logger.info("Enrichment verify-matches sweep: %s across %d worker(s)",
                    totals, len(per_service))
        return jsonify({'success': True, 'services': per_service, **totals}), 200

    @bp.route('/api/enrichment/<service_id>/priority', methods=['GET'])
    @admin_only
    def enrichment_get_priority(service_id: str):
        """Return the pinned 'process this group first' entity for a worker."""
        if service_id not in SERVICE_ENTITY_SUPPORT:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        priority = ''
        if _config_get is not None:
            try:
                priority = (_config_get(f'{service_id}_enrichment_priority', '') or '').strip().lower()
            except Exception as e:
                logger.debug("reading %s priority: %s", service_id, e)
        if priority not in supported_entity_types(service_id):
            priority = ''
        return jsonify({'service': service_id, 'priority': priority,
                        'entity_types': list(supported_entity_types(service_id))}), 200

    @bp.route('/api/enrichment/<service_id>/priority', methods=['POST'])
    @admin_only
    def enrichment_set_priority(service_id: str):
        """Pin (or clear) the entity type the worker should process first.

        Body: ``entity`` = 'artist'|'album'|'track' to pin, or '' / null / 'none'
        to clear. Must be an entity type the source actually enriches.
        """
        if service_id not in SERVICE_ENTITY_SUPPORT:
            return jsonify({'error': f'Unknown enrichment service: {service_id}'}), 404
        if _config_set is None:
            return jsonify({'error': 'config unavailable'}), 503
        data = request.get_json(silent=True) or {}
        entity = (data.get('entity') or '').strip().lower()
        if entity in ('none', 'clear'):
            entity = ''
        if entity and entity not in supported_entity_types(service_id):
            return jsonify({'error': f'{service_id} does not enrich {entity!r}'}), 400
        try:
            _config_set(f'{service_id}_enrichment_priority', entity)
        except Exception as e:
            logger.error("setting %s priority: %s", service_id, e)
            return jsonify({'error': str(e)}), 500
        logger.info("%s enrichment priority set to %r via UI", service_id, entity or '(none)')
        return jsonify({'success': True, 'service': service_id, 'priority': entity}), 200

    return bp
