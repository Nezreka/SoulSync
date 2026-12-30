"""every background worker in one list, for Settings > System > Tasks.

each row says what the worker is doing (running, idle, paused, failed), what
it's on, when it last finished something, and whether it looks stuck: holding
one item, or one run, far longer than its own normal. the controls are the
endpoints each worker already has, nothing new.

it only reads. a worker's own get_stats() can run whole-table counts, so this
reads the attributes those are built from instead, and a source that fails
leaves its rows out rather than the page.

web_server hands in the globals it owns through configure().
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from core import outage, sides
from core.item_clock import item_timing
from core.tasks_i18n import task_text as _t
from utils.logging_config import get_logger

logger = get_logger("tasks")

# an item held this long, and 20 times this worker's normal, is stuck
ITEM_STUCK_FLOOR = 600.0
ITEM_STUCK_FACTOR = 20.0
# a run this long, and 3 times its last run, is stuck
RUN_STUCK_FLOOR = 1800.0
RUN_STUCK_FACTOR = 3.0
# a run with no normal to go by is stuck after this
RUN_STUCK_BLIND = 6 * 3600.0
# the database update heartbeats; this long without one is stuck (its own
# stall watchdog uses the same 15 min)
HEARTBEAT_STUCK = 900.0

# music enrichment ids and the outside service each one needs
ENRICHMENT_SERVICE = {
    'musicbrainz': 'musicbrainz', 'spotify': 'spotify', 'itunes': 'itunes',
    'deezer': 'deezer', 'lastfm': 'lastfm', 'audiodb': 'audiodb',
    'discogs': 'discogs', 'amazon': 'amazon',
}

_getters: Dict[str, Callable[[], Any]] = {}


def configure(**getters: Callable[[], Any]) -> None:
    """getters for what web_server owns: database, db_update_state,
    metadata_update_state, repair_worker, automation_engine, soulid_worker,
    hydrabase_worker, listening_stats_worker, auto_import_worker, flags."""
    _getters.update(getters)


def _get(name: str) -> Any:
    fn = _getters.get(name)
    if fn is None:
        return None
    try:
        return fn()
    except Exception:   # noqa: BLE001 - a missing worker is a missing row
        return None


def _now() -> float:
    return time.time()


def _epoch(value: Any) -> Optional[float]:
    """an epoch, from an epoch or an iso string (sqlite's 'YYYY-MM-DD HH:MM:SS'
    is utc)."""
    if value is None or value == '':
        return None
    if isinstance(value, (int, float)):
        return float(value) or None
    try:
        stamp = str(value).replace('Z', '+00:00')
        dt = datetime.fromisoformat(stamp)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _item_text(item: Any) -> str:
    if item is None:
        return ''
    if isinstance(item, dict):
        name = item.get('name') or item.get('title') or item.get('display_name') or ''
        kind = item.get('type') or item.get('kind') or ''
        return f"{kind}: {name}".strip(': ') if name else str(kind)
    return str(item)


def _thread_alive(worker: Any) -> Optional[bool]:
    thread = getattr(worker, 'thread', None) or getattr(worker, '_thread', None)
    if thread is None:
        return None
    try:
        return bool(thread.is_alive())
    except Exception:   # noqa: BLE001
        return None


def _control(label: str, url: str, method: str = 'POST') -> Dict[str, str]:
    return {'label': label, 'method': method, 'url': url}


def _row(**kw) -> Dict[str, Any]:
    row = {
        'id': '', 'label': '', 'side': 'music', 'group': '', 'state': 'idle',
        'detail': '', 'started_at': None, 'last_run': None, 'normal_seconds': None,
        'stuck': False, 'stuck_why': '', 'waiting_on': None, 'controls': [],
        'memory_bytes': None,
    }
    row.update(kw)
    return row


def item_stuck(since: Optional[float], avg: Optional[float], now: float) -> bool:
    if since is None:
        return False
    held = now - since
    return held > max(ITEM_STUCK_FLOOR, ITEM_STUCK_FACTOR * (avg or 0.0))


def run_stuck(started: Optional[float], normal: Optional[float], now: float) -> bool:
    if started is None:
        return False
    took = now - started
    if normal and normal > 0:
        return took > max(RUN_STUCK_FLOOR, RUN_STUCK_FACTOR * normal)
    return took > RUN_STUCK_BLIND


def _wait_note(service_key: Optional[str]) -> Optional[Dict[str, Any]]:
    if not service_key:
        return None
    snap = outage.get(service_key).snapshot()
    return snap if snap['paused'] else None


def _item_worker_row(worker: Any, *, id: str, label: str, side: str, group: str,
                     pause_url: str, resume_url: str, service_key: Optional[str],
                     now: float) -> Dict[str, Any]:
    """a worker that walks a queue one item at a time."""
    if worker is None:
        return _row(id=id, label=label, side=side, group=group, state='failed',
                    detail=_t('details.didntStart', "didn't start, see the log"))
    paused = bool(getattr(worker, 'paused', False))
    running = bool(getattr(worker, 'running', False))
    alive = _thread_alive(worker)
    item = getattr(worker, 'current_item', None)
    clock = item_timing(worker)
    wait = _wait_note(service_key)
    row = _row(id=id, label=label, side=side, group=group,
               last_run=clock['last_done_at'], normal_seconds=clock['avg_seconds'])
    if running and alive is False:
        row.update(state='failed', detail=_t('details.threadStopped', 'its thread stopped'))
    elif paused:
        row.update(state='paused', detail=_t('details.paused', 'paused'))
    elif wait:
        row.update(state='paused', waiting_on=wait,
                   detail=_t('details.waitingForService', 'waiting for {{label}}',
                             label=wait['label']))
    elif item is not None:
        row.update(state='running', detail=_item_text(item), started_at=clock['since'])
        if item_stuck(clock['since'], clock['avg_seconds'], now):
            row.update(stuck=True,
                       stuck_why=_t('stuck.onOneItem', 'on one item far longer than usual'))
    elif not running:
        row.update(state='idle', detail=_t('details.notStartedYet', 'not started yet'))
    else:
        row.update(state='idle', detail=_t('details.nothingToDo', 'nothing to do'))
    if paused:
        row['controls'] = [_control(_t('controls.resume', 'Resume'), resume_url)]
    else:
        row['controls'] = [_control(_t('controls.pause', 'Pause'), pause_url)]
    return row


# ── the sources ──

def _music_enrichment(now: float) -> List[Dict[str, Any]]:
    from core.enrichment.services import all_services
    rows = []
    for svc in all_services():
        rows.append(_item_worker_row(
            svc.get_worker(), id=f'enrichment:{svc.id}', label=svc.display_name,
            side='music', group='Enrichment',
            pause_url=f'/api/enrichment/{svc.id}/pause',
            resume_url=f'/api/enrichment/{svc.id}/resume',
            service_key=ENRICHMENT_SERVICE.get(svc.id), now=now))
    return rows


def _music_repair(now: float) -> List[Dict[str, Any]]:
    worker = _get('repair_worker')
    if worker is None:
        return []
    rows = _repair_lane(worker, now)
    # a job that runs next to the others (core/repair_side_lane)
    lane = getattr(worker, '_side_lane', None)
    if lane is not None and getattr(lane, '_current_job_id', None):
        rows += [{**row, 'id': 'repair:side',
                  'label': _t('labels.libraryMaintenanceAlongside', 'Library maintenance (alongside)')}
                 for row in _repair_lane(lane, now)]
    return rows


def _repair_lane(worker, now: float) -> List[Dict[str, Any]]:
    job_id = getattr(worker, '_current_job_id', None)
    enabled = bool(getattr(worker, 'enabled', False))
    alive = _thread_alive(worker)
    row = _row(id='repair', label=_t('labels.libraryMaintenance', 'Library maintenance'),
               side='music', group='Maintenance')
    if job_id:
        started = getattr(worker, '_current_job_started', None)
        last = None
        try:
            last = worker._get_last_run(job_id)
        except Exception:   # noqa: BLE001
            last = None
        # the newest row is this run when it has no finish yet
        normal = None
        if last and last.get('finished_at'):
            normal = last.get('duration_seconds')
        progress = dict(getattr(worker, '_current_progress', {}) or {})
        detail = getattr(worker, '_current_job_name', None) or job_id
        if progress.get('total'):
            detail += _t('details.progressCount', ' ({{done}} of {{total}})',
                         done=progress.get('scanned', 0), total=progress['total'])
        row.update(state='running', detail=detail, started_at=started, normal_seconds=normal,
                   controls=[_control(_t('controls.stop', 'Stop'),
                                      f'/api/repair/jobs/{job_id}/stop')])
        if run_stuck(started, normal, now):
            row.update(stuck=True,
                       stuck_why=_t('stuck.runLongerThanLast',
                                    'this run has gone far longer than the last one'))
    elif getattr(worker, 'running', False) and alive is False:
        row.update(state='failed', detail=_t('details.threadStopped', 'its thread stopped'))
    elif not enabled:
        row.update(state='paused', detail=_t('details.switchedOff', 'switched off'),
                   controls=[_control(_t('controls.resume', 'Resume'), '/api/repair/resume')])
    else:
        row.update(state='idle', detail=_t('details.waitingForNextJob', 'waiting for the next job'),
                   controls=[_control(_t('controls.pause', 'Pause'), '/api/repair/pause')])
    return [row]


def _video_repair(now: float) -> List[Dict[str, Any]]:
    from core.video.repair import worker as vrw
    worker = vrw._worker
    if worker is None:
        return []
    job_id = getattr(worker, '_current_job_id', None)
    paused = bool(getattr(worker, '_paused', False))
    row = _row(id='video-repair', label=_t('labels.videoMaintenance', 'Video maintenance'),
               side='video', group='Maintenance')
    if job_id:
        state = (getattr(worker, '_states', {}) or {}).get(job_id) or {}
        started = state.get('started_at')
        normal = None
        try:
            last = worker.db.repair_last_run(job_id)
            if last and last.get('finished_at'):
                normal = last.get('duration_seconds')
        except Exception:   # noqa: BLE001
            normal = None
        detail = state.get('display_name') or job_id
        if state.get('total'):
            detail += _t('details.progressCount', ' ({{done}} of {{total}})',
                         done=state.get('processed', 0), total=state['total'])
        row.update(state='running', detail=detail, started_at=started, normal_seconds=normal,
                   controls=[_control(_t('controls.stop', 'Stop'),
                                      f'/api/video/repair/jobs/{job_id}/stop')])
        if run_stuck(started, normal, now):
            row.update(stuck=True,
                       stuck_why=_t('stuck.runLongerThanLast',
                                    'this run has gone far longer than the last one'))
    elif paused:
        row.update(state='paused', detail=_t('details.paused', 'paused'),
                   controls=[_control(_t('controls.resume', 'Resume'), '/api/video/repair/resume')])
    else:
        finished = [s.get('finished_at') for s in (getattr(worker, '_states', {}) or {}).values()
                    if s.get('finished_at')]
        row.update(state='idle', detail=_t('details.waitingForNextJob', 'waiting for the next job'),
                   last_run=max(finished) if finished else None,
                   controls=[_control(_t('controls.pause', 'Pause'), '/api/video/repair/pause')])
    return [row]


def _video_enrichment(now: float) -> List[Dict[str, Any]]:
    from core.video.enrichment.engine import peek_video_enrichment_engine
    engine = peek_video_enrichment_engine()
    if engine is None:
        return []
    rows = []
    for sid, worker in list((getattr(engine, 'workers', {}) or {}).items()):
        label = getattr(worker, 'label', None) or getattr(worker, 'display_name', None) or sid
        rows.append(_item_worker_row(
            worker, id=f'video-enrichment:{sid}', label=str(label), side='video',
            group='Enrichment',
            pause_url=f'/api/video/enrichment/{sid}/pause',
            resume_url=f'/api/video/enrichment/{sid}/resume',
            service_key=None, now=now))
    return rows


def _youtube_dates(now: float) -> List[Dict[str, Any]]:
    from core.video import youtube_enrichment as ye
    enricher = getattr(ye, '_enricher', None)
    if enricher is None:
        return []
    stats = enricher.stats()
    current = (stats.get('current_item') or {}).get('name') if stats.get('current_item') else None
    row = _row(id='video-enrichment:youtube', label=_t('labels.youtubeDates', 'YouTube dates'),
               side='video', group='Enrichment')
    if stats.get('paused'):
        row.update(state='paused', detail=_t('details.paused', 'paused'),
                   controls=[_control(_t('controls.resume', 'Resume'),
                                      '/api/video/enrichment/youtube/resume')])
    else:
        row.update(state='running' if current else 'idle',
                   detail=current or _t('details.nothingToDo', 'nothing to do'),
                   controls=[_control(_t('controls.pause', 'Pause'),
                                      '/api/video/enrichment/youtube/pause')])
    return [row]


def _markers(now: float) -> List[Dict[str, Any]]:
    from core.video.markers.job import peek_job
    job = peek_job()
    if job is None:
        return []
    current = getattr(job, 'current', None) or None
    row = _row(id='video-markers', label=_t('labels.skipMarkers', 'Skip markers'),
               side='video', group='Library')
    if getattr(job, 'paused', False):
        row.update(state='paused', detail=_t('details.paused', 'paused'))
    elif current:
        started = current.get('started') if isinstance(current, dict) else None
        row.update(state='running', started_at=started,
                   detail=str(current.get('kind') or _t('details.aFile', 'a file'))
                   if isinstance(current, dict) else _t('details.aFile', 'a file'))
        if item_stuck(started, None, now):
            row.update(stuck=True,
                       stuck_why=_t('stuck.onOneFile', 'on one file far longer than usual'))
    else:
        row.update(state='idle',
                   detail=getattr(job, 'waiting', None) or _t('details.nothingToDo', 'nothing to do'))
    if getattr(job, 'last_error', None) and row['state'] != 'running':
        row['detail'] = str(row['detail']) + _t('details.lastErrorSuffix',
                                                ', last error: {{error}}', error=job.last_error)
    return [row]


def _automations(now: float) -> List[Dict[str, Any]]:
    from core.automation.progress import get_running_progress
    db = _get('database')
    rows = []
    for aid, state in get_running_progress().items():
        if state.get('status') != 'running':
            continue
        started = _epoch(state.get('started_at'))
        normal = None
        if db is not None:
            try:
                hist = db.get_automation_run_history(int(aid), limit=5).get('history') or []
                took = [float(h['duration_seconds']) for h in hist
                        if h.get('status') == 'completed' and h.get('duration_seconds')]
                normal = sum(took) / len(took) if took else None
            except Exception:   # noqa: BLE001
                normal = None
        detail = state.get('phase') or ''
        if state.get('current_item'):
            detail = f"{detail}: {state['current_item']}" if detail else str(state['current_item'])
        row = _row(id=f'automation:{aid}',
                   label=state.get('automation_name') or _t('labels.automation',
                                                            'Automation {{aid}}', aid=aid),
                   side='music', group='Automations', state='running', detail=detail,
                   started_at=started, normal_seconds=normal)
        if run_stuck(started, normal, now):
            row.update(stuck=True,
                       stuck_why=_t('stuck.runningLongerThanUsual',
                                    'running far longer than its usual run'))
        rows.append(row)
    return rows


def _database_update(now: float) -> List[Dict[str, Any]]:
    state = _get('db_update_state')
    if not isinstance(state, dict):
        return []
    row = _row(id='database-update', label=_t('labels.databaseUpdate', 'Database update'),
               side='music', group='Library')
    status = state.get('status')
    if status == 'running':
        beat = state.get('last_progress_at') or None
        detail = state.get('phase') or _t('details.running', 'running')
        if state.get('total'):
            detail += _t('details.progressCount', ' ({{done}} of {{total}})',
                         done=state.get('processed', 0), total=state['total'])
        row.update(state='running', detail=detail,
                   controls=[_control(_t('controls.stop', 'Stop'), '/api/database/update/stop')])
        if beat and now - beat > HEARTBEAT_STUCK:
            row.update(stuck=True, stuck_why=_t('stuck.noProgress15Min', 'no progress for 15 minutes'))
    elif status == 'error':
        row.update(state='failed', detail=state.get('error_message') or _t('details.failed', 'failed'))
    else:
        row.update(state='idle',
                   detail=_t('details.finished', 'finished') if status == 'finished'
                   else _t('details.notRunning', 'not running'))
    return [row]


def _metadata_update(now: float) -> List[Dict[str, Any]]:
    state = _get('metadata_update_state')
    if not isinstance(state, dict):
        return []
    row = _row(id='metadata-update', label=_t('labels.metadataUpdate', 'Metadata update'),
               side='music', group='Library', last_run=_epoch(state.get('completed_at')))
    status = state.get('status')
    if status in ('running', 'stopping'):
        started = _epoch(state.get('started_at'))
        detail = state.get('current_artist') or _t('details.running', 'running')
        if state.get('total'):
            detail += _t('details.progressCount', ' ({{done}} of {{total}})',
                         done=state.get('processed', 0), total=state['total'])
        row.update(state='running', detail=detail, started_at=started,
                   controls=[] if status == 'stopping'
                   else [_control(_t('controls.stop', 'Stop'), '/api/metadata/stop')])
        if run_stuck(started, None, now):
            row.update(stuck=True, stuck_why=_t('stuck.runningOver6Hours', 'running for over 6 hours'))
    elif status == 'error':
        row.update(state='failed', detail=state.get('error') or _t('details.failed', 'failed'))
    else:
        row.update(state='idle', detail=_t('details.notRunning', 'not running'))
    return [row]


def _simple_workers(now: float) -> List[Dict[str, Any]]:
    """the ones with a pause flag and a current item but no item clock."""
    rows = []
    soulid = _get('soulid_worker')
    if soulid is not None:
        rows.append(_item_worker_row(
            soulid, id='soulid', label='SoulID', side='music', group='Enrichment',
            pause_url='', resume_url='', service_key=None, now=now))
        rows[-1]['controls'] = []   # no route for these, the dashboard pauses it with the others
    hydra = _get('hydrabase_worker')
    if hydra is not None:
        paused = bool(getattr(hydra, 'paused', False))
        queued = 0
        try:
            queued = int(hydra.get_stats().get('queue_size') or 0)
        except Exception:   # noqa: BLE001
            queued = 0
        rows.append(_row(
            id='hydrabase', label='Hydrabase', side='music', group='Enrichment',
            state='paused' if paused else ('running' if queued else 'idle'),
            detail=_t('details.paused', 'paused') if paused
            else (_t('details.queued', '{{count}} queued', count=queued) if queued
                  else _t('details.nothingToDo', 'nothing to do')),
            controls=[_control(_t('controls.resume', 'Resume'), '/api/hydrabase-worker/resume')]
            if paused else [_control(_t('controls.pause', 'Pause'), '/api/hydrabase-worker/pause')]))
    stats = _get('listening_stats_worker')
    if stats is not None:
        paused = bool(getattr(stats, 'paused', False))
        item = getattr(stats, 'current_item', None)
        rows.append(_row(
            id='listening-stats', label=_t('labels.listeningStats', 'Listening stats'),
            side='music', group='Library',
            state='paused' if paused else ('running' if item else 'idle'),
            detail=_t('details.paused', 'paused') if paused
            else (_item_text(item) or _t('details.nothingToDo', 'nothing to do'))))
    try:
        from core.library2.loudness_worker import get_worker
        loud = get_worker()
    except Exception:   # noqa: BLE001
        loud = None
    if loud is not None:
        paused = bool(getattr(loud, 'paused', False))
        album = getattr(loud, 'current', None)
        try:
            off = not loud._enabled()
        except Exception:   # noqa: BLE001
            off = False
        rows.append(_row(
            id='loudness', label=_t('labels.loudness', 'Loudness'), side='music', group='Library',
            state='paused' if paused else ('running' if album else 'idle'),
            detail=_t('details.paused', 'paused') if paused
            else (_item_text(album) or (
                _t('details.turnedOffInSettings', 'turned off in Settings') if off
                else _t('details.nothingToDo', 'nothing to do')))))
    auto = _get('auto_import_worker')
    if auto is not None:
        try:
            st = auto.get_status()
        except Exception:   # noqa: BLE001
            st = {}
        busy = st.get('current_status') in ('scanning', 'processing')
        rows.append(_row(
            id='auto-import', label=_t('labels.autoImport', 'Auto import'), side='music',
            group='Library',
            state='paused' if st.get('paused') else ('running' if busy else 'idle'),
            detail=st.get('current_folder') or st.get('current_status')
            or _t('details.watching', 'watching'),
            last_run=_epoch(st.get('last_scan_time'))))
    return rows


def _flags(now: float) -> List[Dict[str, Any]]:
    """the wishlist and watchlist runs: a flag and a timestamp each."""
    flags = _get('flags')
    if not isinstance(flags, dict):
        return []
    rows = []
    for key, label in (('wishlist', _t('labels.wishlistProcessing', 'Wishlist processing')),
                       ('watchlist', _t('labels.watchlistScan', 'Watchlist scan'))):
        f = flags.get(key) or {}
        active = bool(f.get('active'))
        since = f.get('since') or None
        life = f.get('alive_at') or since
        row = _row(id=key, label=label, side='music', group='Automations',
                   state='running' if active else 'idle',
                   detail=_t('details.running', 'running') if active
                   else _t('details.notRunning', 'not running'),
                   started_at=since if active else None)
        if active and life and now - life > HEARTBEAT_STUCK:
            row.update(stuck=True,
                       stuck_why=_t('stuck.noSignOfLife15Min', 'no sign of life for 15 minutes'),
                       controls=[_control(_t('controls.clearStuck', 'Clear stuck'),
                                          '/api/system/tasks/clear-stuck')])
        rows.append(row)
    return rows


def _video_scan(now: float) -> List[Dict[str, Any]]:
    from core.video import scanner as vs
    scanner = getattr(vs, '_scanner', None)
    if scanner is None:
        return []
    st = scanner.get_status()
    row = _row(id='video-scan', label=_t('labels.videoLibraryScan', 'Video library scan'),
               side='video', group='Library', last_run=_epoch(st.get('finished_at')))
    if st.get('state') == 'scanning':
        started = _epoch(st.get('started_at'))
        row.update(state='running',
                   detail=st.get('phase') or _t('details.scanning', 'scanning'),
                   started_at=started,
                   controls=[_control(_t('controls.stop', 'Stop'), '/api/video/scan/stop')])
        if run_stuck(started, None, now):
            row.update(stuck=True, stuck_why=_t('stuck.scanningOver6Hours',
                                                'scanning for over 6 hours'))
    elif st.get('state') == 'error':
        row.update(state='failed', detail=st.get('error') or _t('details.failed', 'failed'))
    else:
        row.update(state='idle', detail=_t('details.notScanning', 'not scanning'))
    return [row]


def _ai_subtitles(now: float) -> List[Dict[str, Any]]:
    from core.video.subtitles.ai import queue as aq
    if not getattr(aq, '_started', False):
        return []
    current = (getattr(aq, '_current', {}) or {}).get('id')
    return [_row(id='ai-subtitles', label=_t('labels.aiSubtitles', 'AI subtitles'), side='video',
                 group='Library',
                 state='running' if current else 'idle',
                 detail=_t('details.job', 'job {{id}}', id=current) if current
                 else _t('details.nothingQueued', 'nothing queued'))]


def _analysis_child(now: float) -> List[Dict[str, Any]]:
    from core.sample import isolated
    st = isolated.status()
    if not st['alive'] and not st['last_done_at']:
        return []
    row = _row(id='analysis-process',
               label=_t('labels.audioAnalysisProcess', 'Audio analysis process'),
               side='music', group='Processes', last_run=st['last_done_at'],
               normal_seconds=st['last_took'], memory_bytes=st['rss_bytes'])
    if st['current']:
        row.update(state='running', detail=st['current'], started_at=st['started_at'])
        if item_stuck(st['started_at'], st['last_took'], now):
            row.update(stuck=True,
                       stuck_why=_t('stuck.onOneFile', 'on one file far longer than usual'))
    elif st['alive']:
        idle_exit = st['idle_exit_seconds']
        row.update(state='idle',
                   detail=_t('details.pidIdleExit',
                             'pid {{pid}}, exits after {{minutes}} min idle',
                             pid=st['pid'], minutes=int(idle_exit // 60))
                   if idle_exit
                   else _t('details.pid', 'pid {{pid}}', pid=st['pid']))
    else:
        row.update(state='idle',
                   detail=_t('details.exited', 'exited, starts again on the next file'))
    return [row]


def _download_cooldowns(now: float) -> List[Dict[str, Any]]:
    """one row per streaming source with a download cooldown (#2414). paused
    while it cools down, with when it is free and how many tracks wait."""
    from core.downloads import source_cooldown
    rows = []
    for snap in source_cooldown.snapshot(now):
        waiting = snap['waiting'] + snap['running']
        line = (_t('details.waitingCount', '{{count}} waiting', count=waiting) if waiting
                else _t('details.nothingWaiting', 'nothing waiting'))
        every = snap['minutes']
        if every:
            step = int(every) if every == int(every) else f'{every:g}'
            pace = _t('details.everyTrackMin', 'one track every {{minutes}} min', minutes=step)
        else:
            pace = _t('details.cooldownOffDraining', 'cooldown off, draining the queue')
        row = _row(id=f"cooldown-{snap['source']}",
                   label=_t('labels.downloadCooldown', '{{name}} download cooldown',
                            name=snap['label']),
                   side='music', group='Downloads', last_run=snap['last_start_at'])
        if snap['cooling']:
            # the outage breaker's shape, so the page says "Waiting ... until"
            row.update(state='paused',
                       detail=_t('details.coolingDown', 'cooling down, {{line}}', line=line),
                       waiting_on={'service': snap['source'], 'label': snap['label'],
                                   'state': 'paused', 'paused': True,
                                   'paused_until': snap['cooling_until'],
                                   'seconds_left': snap['seconds_left'],
                                   'reason': pace, 'failures_in_a_row': 0})
        elif snap['running']:
            row.update(state='running',
                       detail=_t('details.retryingWaitingTrack',
                                 'retrying a waiting track, {{line}}', line=line))
        else:
            row.update(state='idle', detail=f"{pace}, {line}")
        rows.append(row)
    return rows


_SOURCES = (
    _download_cooldowns,
    _music_enrichment, _simple_workers, _music_repair, _automations, _flags,
    _database_update, _metadata_update, _analysis_child,
    _video_enrichment, _youtube_dates, _video_repair, _markers, _video_scan, _ai_subtitles,
)


# the movies & tv rows, and the module each one reads
_VIDEO_MODULES = {
    _video_enrichment: 'core.video.enrichment.engine',
    _youtube_dates: 'core.video.youtube_enrichment',
    _video_repair: 'core.video.repair.worker',
    _markers: 'core.video.markers.job',
    _video_scan: 'core.video.scanner',
    _ai_subtitles: 'core.video.subtitles.ai.queue',
}


# music's own rows (#3051)
_MUSIC_SOURCES = (_music_enrichment, _simple_workers, _music_repair, _flags, _database_update,
                  _metadata_update, _analysis_child)


def _rows_of(source: Callable[[float], List[Dict[str, Any]]], now: float) -> List[Dict[str, Any]]:
    """one source's rows. a side that's off for the whole server has none (it
    sat here as idle, #2973), but for something still finishing its last run;
    and a module it never loaded isn't loaded for the asking (#2783)"""
    module = _VIDEO_MODULES.get(source)
    if source in _MUSIC_SOURCES and sides.is_off('music'):
        return [row for row in source(now) if row['state'] == 'running']
    if module is None or not sides.is_off('video'):
        return source(now)
    if module not in sys.modules:
        return []
    return [row for row in source(now) if row['state'] == 'running']


def collect(now: Optional[float] = None) -> Dict[str, Any]:
    now = _now() if now is None else now
    tasks: List[Dict[str, Any]] = []
    for source in _SOURCES:
        try:
            tasks.extend(_rows_of(source, now))
        except Exception as exc:   # noqa: BLE001 - one source never takes the page
            logger.debug("tasks: %s failed: %s", source.__name__, exc)
    holds: Dict[str, int] = {}
    try:
        from core import background_pause
        holds = background_pause.holders()
    except Exception as exc:   # noqa: BLE001
        logger.debug("tasks: background holds unreadable: %s", exc)
    for row in tasks:
        if row['started_at'] is not None:
            row['running_for'] = max(0, int(now - row['started_at']))
    return {
        'now': now,
        'tasks': tasks,
        'services': outage.snapshot_all(),
        # what paused the workers for now (a scan, a sync), if anything
        'held_for': sorted(holds),
    }
