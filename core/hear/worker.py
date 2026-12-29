"""the Hear fingerprint scan: fp v1 for every song in the library, in
the background, handed to the paired MetaSync node as it goes.

SoulSync's job because SoulSync holds the files (design section 4).
this is the analysis family's shape (core/analysis/worker.py): one
daemon thread, one song per step, the governor's gate before every
song at HEAVY (it decodes), resumable because the state table
(core/hear/store.py) is the progress, and an honest status() with
counts, rate and eta for the background strip.

a song needs work when it has no state row, when its row came from a
file that has since been replaced, when its row is an older format
version, or when its last try failed and the retry hour has passed.
state is written only when the node says it took the blob: a song the
node never got is not done, whatever the extractor produced.

on by default when a MetaSync node is configured (design section 10.3):
no node, nowhere for a blob to go, so the job waits and says so. there
is no import-tail hook in the analysis pipeline to ride (new imports
are ordinary new lib2_track_files rows), so new songs are picked up by
this scan like any other backlog song: the pick order is new files
first, then the backlog newest to oldest, the analysis worker's order.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.background_work.live_counts import CAUGHT_UP
from core.hear import client as hear_client
from core.hear import store
from core.hear.fpv1 import FORMAT_VERSION
from utils.logging_config import get_logger

logger = get_logger("hear.worker")

JOB = "hear-fingerprints"
ENABLED_KEY = "hear.compute_enabled"
MAX_ATTEMPTS = 3
RETRY_AFTER_S = 24 * 3600
IDLE_SLEEP_S = 30 * 60
COUNTS_MAX_AGE_S = 45
UNREACHABLE_RETRY_S = 3600
FAIL_STREAK = 5
REST_S = 600
REST_MAX_S = 6 * 3600
PREFLIGHT_OK_S = 60
PREFLIGHT_REST_S = 120
MAX_TRACK_S = 30 * 60

# node answers that mean the node could not take ingests at all, as
# opposed to this one song failing: the node is down, unconfigured,
# too old for hear, or refusing this server's key. a systemic failure
# rests the job and stamps NOTHING per-track — the AcoustID job's
# pre-flight lesson: a three-day outage must not spend every song's
# three attempts while the node simply was not there.
SYSTEMIC_ERRORS = ("node_unreachable", "no_hear", "metasync_not_configured",
                   "no_catalog", "http_401", "http_403")


class TrackTooLong(Exception):
    """a track past the fingerprint length cap: skipped, not failed"""

# the storage estimate the settings card shows before a scan: the P0
# battery measured about 169 KB per track all-in (blob + index) on its
# corpus, about 224 KB normalized to a 4-minute track; 200 KB is the
# honest round planning number (contract: track count x ~200 KB).
EST_BYTES_PER_TRACK = 200 * 1024


def _on(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() not in ("0", "false", "off", "no", "")
    return bool(v)


def compute_default(config: Any) -> bool:
    """compute is on by default when a MetaSync node is configured"""
    return hear_client.configured(config)


def _live_file_sql(f: str = "f") -> str:
    return (f"COALESCE({f}.file_state, 'active') NOT IN ('deleted', 'missing_confirmed', 'missing_suspected') "
            f"AND COALESCE({f}.import_status, 'imported') = 'imported' AND {f}.track_id IS NOT NULL "
            f"AND COALESCE({f}.is_primary, 1) = 1")


def _needs_sql(a: str = "a", f: str = "f") -> str:
    replaced = (f"({a}.file_id IS NOT NULL AND {a}.file_id <> {f}.id AND NOT EXISTS ("
                  f"SELECT 1 FROM lib2_track_files old WHERE old.id = {a}.file_id "
                  f"AND old.track_id = {a}.track_id AND {_live_file_sql('old')}))")
    return (f"({a}.track_id IS NULL OR {replaced} OR (COALESCE({a}.format_version, 0) < :version "
            f"AND ({a}.error IS NULL OR ({a}.attempts < {MAX_ATTEMPTS} "
            f"AND {a}.fingerprinted_at < :retry_before))))")


def next_file(conn, *, above: Optional[int] = None, below: Optional[int] = None,
              now: Optional[float] = None, skip: Any = None) -> Optional[Dict[str, Any]]:
    """the newest file needing a fingerprint: past ``above`` (new
    arrivals) or under ``below`` (the backlog), leaving out ``skip``"""
    import json as _json
    where: List[str] = []
    params: Dict[str, Any] = {"version": FORMAT_VERSION,
                              "retry_before": (now or time.time()) - RETRY_AFTER_S}
    if above is not None:
        where.append("f.id > :above")
        params["above"] = int(above)
    if below is not None:
        where.append("f.id < :below")
        params["below"] = int(below)
    if skip:
        where.append("f.id NOT IN (SELECT value FROM json_each(:skip))")
        params["skip"] = _json.dumps(sorted(int(x) for x in skip))
    row = conn.execute(
        f"""SELECT f.id, f.track_id, f.path FROM lib2_track_files f
              LEFT JOIN lib2_hear_fingerprints a ON a.track_id = f.track_id
             WHERE {' AND '.join(where) or '1=1'} AND {_live_file_sql('f')} AND {_needs_sql('a')}
             ORDER BY f.id DESC LIMIT 1""", params).fetchone()
    return dict(row) if row else None


def track_identity(conn, track_id: int) -> Dict[str, Any]:
    """the identity the node stores beside the blob: what this server
    knows the recording as (recording mbid is lib2_tracks.musicbrainz_id,
    and may be null)"""
    row = conn.execute(
        """SELECT t.title, t.musicbrainz_id, t.duration_ms,
                  COALESCE(t.track_artist, ar.name) AS artist, al.title AS album
             FROM lib2_tracks t
             LEFT JOIN lib2_albums al ON al.id = t.album_id
             LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            WHERE t.id = ?""", (int(track_id),)).fetchone()
    if not row:
        return {"title": "", "artist": "Unknown artist", "album": None,
                "recording_mbid": None, "duration_s": 0.0}
    d = dict(row)
    return {"title": str(d.get("title") or ""), "artist": str(d.get("artist") or "Unknown artist"),
            "album": d.get("album"), "recording_mbid": d.get("musicbrainz_id"),
            "duration_s": (float(d.get("duration_ms") or 0) / 1000.0)}


def fingerprint_file(path: str) -> tuple:
    """decode one file and extract its blob: (blob bytes, landmark count).

    the decode is fpv1's own (ffmpeg to mono 11,025 Hz), so the blob a
    library song gets is the blob the one reference extractor makes.
    (the analysis family decodes through the governor's isolated
    process runner; hear's decode is the vendored reference's own, and
    routing it through that runner would mean re-implementing the
    reference decoder — the length cap below is what bounds it here.)
    tracks past MAX_TRACK_S are refused before any blob is made: a
    fingerprint of a two-hour file is not a song fingerprint, and its
    decode is not a background-sized cost."""
    from core.hear import fpv1
    pcm = fpv1.decode_pcm(path)
    if len(pcm) > MAX_TRACK_S * fpv1.SAMPLE_RATE:
        raise TrackTooLong(f"track runs past the {MAX_TRACK_S // 60} minute fingerprint cap")
    hashes, offsets = fpv1.extract_landmarks(pcm)
    return fpv1.encode_blob(hashes, offsets), len(hashes)


class HearFingerprintWorker:
    def __init__(self, db: Any, config_manager: Any = None, *,
                 extract: Optional[Callable[[str], tuple]] = None,
                 ingest: Optional[Callable[..., tuple]] = None,
                 resolve: Optional[Callable[[str], Optional[str]]] = None,
                 gate: Optional[Callable[[], Optional[str]]] = None,
                 preflight: Optional[Callable[..., tuple]] = None,
                 remove: Optional[Callable[..., tuple]] = None):
        self.db = db
        self.config_manager = config_manager
        self._extract = extract
        self._ingest = ingest
        self._resolve = resolve
        self._gate = gate
        self._preflight = preflight
        self._remove = remove
        self._preflight_ok_at = 0.0
        self.running = False
        self.paused = False
        self.waiting: Optional[str] = None
        self.current: Optional[Dict[str, Any]] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._seen_up_to: Optional[int] = None
        self._cursor: Optional[int] = None
        self.stats = {"fingerprinted": 0, "failed": 0, "unreachable": 0,
                      "missing": 0, "skipped": 0, "started": time.time()}
        self._unreachable: Dict[int, float] = {}
        self._fail_streak = 0
        self._rest_until = 0.0
        self._rest_why: Optional[str] = None
        from core.background_work.live_counts import LiveCounts
        self._counts = LiveCounts(self._count_now, "hear-fingerprints")

    # settings
    def _get(self, key: str, default: Any) -> Any:
        try:
            return self.config_manager.get(key, default) if self.config_manager else default
        except Exception:  # noqa: BLE001
            return default

    def enabled(self) -> bool:
        v = self._get(ENABLED_KEY, None)
        if v is None:
            return compute_default(self.config_manager)
        return _on(v)

    # lifecycle
    def start(self) -> None:
        if self.running:
            return
        store.ensure_tables(self.db)
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="hear-fingerprints")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self.running = False

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False
        self._wake.set()

    def room(self) -> Optional[str]:
        if self._gate is not None:
            return self._gate()
        try:
            from core.background_work import HEAVY, get_governor
            return get_governor().gate(JOB, HEAVY)
        except Exception:  # noqa: BLE001
            return None

    def _skip(self) -> list:
        now = time.time()
        for fid, at in list(self._unreachable.items()):
            if now - at >= UNREACHABLE_RETRY_S:
                self._unreachable.pop(fid, None)
        return list(self._unreachable)

    def _pick(self, conn) -> Optional[Dict[str, Any]]:
        skip = self._skip()
        if self._seen_up_to is None:
            top = conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0] or 0
            self._seen_up_to = int(top)
            self._cursor = int(top) + 1
        fresh = next_file(conn, above=self._seen_up_to, skip=skip)
        if fresh:
            return fresh
        top = conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0] or 0
        self._seen_up_to = max(self._seen_up_to, int(top))
        row = next_file(conn, below=self._cursor, skip=skip)
        if row:
            self._cursor = int(row["id"])
        else:
            self._cursor = self._seen_up_to + 1
        return row

    def _rest(self, why: str, seconds: float) -> None:
        self._rest_until = time.time() + seconds
        self._rest_why = why

    def _node_ready(self) -> bool:
        """pre-flight, the AcoustID job's pattern: before a scan pass,
        ask the node whether it can take ingests at all. cached for a
        minute so a healthy pass costs one status call, and a failed
        one rests the job (in step) instead of spending attempts"""
        if time.time() - self._preflight_ok_at < PREFLIGHT_OK_S:
            return True
        preflight = self._preflight or (lambda cfg: hear_client.node_status(cfg))
        try:
            ok, _answer = preflight(self.config_manager)
        except Exception:  # noqa: BLE001 - a pre-flight that blew up is a no
            ok = False
        if ok:
            self._preflight_ok_at = time.time()
        return bool(ok)

    def _systemic_rest(self, why: str) -> bool:
        self._preflight_ok_at = 0.0
        self._rest(why, PREFLIGHT_REST_S)
        self.waiting = why
        return False

    def _per_file_failure(self, row, exc: BaseException) -> None:
        """one song failed for its own reasons: stamp the attempt. and
        when the song's file was replaced, the node is still answering
        with the OLD file's blob — take it off the node rather than
        leave a wrong identity answering, possibly forever. the remove
        is ordered only for genuine per-file failures: during a
        systemic outage nothing is removed (the node cannot be reached
        to remove it anyway, and its stored blob is replaced by the
        re-ingest when the node comes back — see step)."""
        track_id, file_id = int(row["track_id"]), int(row["id"])
        logger.debug("hear fingerprint failed for track %s: %s", track_id, exc)
        with self.db._get_connection() as conn:
            prior = store.state_for(conn, track_id)
            store.save_failure(conn, track_id, file_id, f"{type(exc).__name__}: {exc}")
            conn.commit()
        if prior and prior.get("file_id") not in (None, file_id) and not prior.get("error"):
            remove = self._remove or (lambda cfg, **kw: hear_client.remove(cfg, **kw))
            try:
                remove(self.config_manager, track_id=track_id)
            except Exception:  # noqa: BLE001 - best effort; the state row keeps the retry
                logger.debug("hear remove after failed re-ingest failed", exc_info=True)
        self.stats["failed"] += 1
        self._fail_streak += 1
        if self._fail_streak % FAIL_STREAK == 0:
            rounds = self._fail_streak // FAIL_STREAK
            self._rest(f"{self._fail_streak} songs in a row failed, resting a while",
                       min(REST_MAX_S, REST_S * 2 ** (rounds - 1)))

    def step(self) -> bool:
        """fingerprint one song and hand it to the node. False when
        there was nothing to do, no room, or no node to hand it to"""
        if self._rest_until > time.time():
            self.waiting = self._rest_why
            return False
        if not hear_client.configured(self.config_manager):
            self.waiting = "MetaSync isn't set up on this server yet"
            return False
        if not self._node_ready():
            return self._systemic_rest("the MetaSync node isn't answering, resting a while")
        why = self.room()
        if why:
            self.waiting = why
            return False
        with self.db._get_connection() as conn:
            row = self._pick(conn)
            ident = track_identity(conn, int(row["track_id"])) if row else None
        if not row:
            self.waiting = CAUGHT_UP
            return False
        self.waiting = None
        self.current = {"track_id": int(row["track_id"]), "file_id": int(row["id"]), "since": time.time()}
        try:
            from core.background_work import get_governor
            get_governor().note(JOB, current=self.current)
        except Exception:  # noqa: BLE001, S110
            pass
        resolve = self._resolve or _default_resolve
        local = resolve(row["path"])
        if not local:
            self._unreachable[int(row["id"])] = time.time()
            self.stats["unreachable"] += 1
            self.current = None
            return True
        try:
            if ident["duration_s"] > MAX_TRACK_S:
                raise TrackTooLong(f"track runs past the {MAX_TRACK_S // 60} minute fingerprint cap")
            blob, count = (self._extract or fingerprint_file)(local)
        except TrackTooLong as exc:
            with self.db._get_connection() as conn:
                store.save_skip(conn, int(row["track_id"]), int(row["id"]), str(exc))
                conn.commit()
            self.stats["skipped"] += 1
            self.current = None
            return True
        except InterruptedError as exc:
            self._rest(str(exc) or "the server is stopping", REST_S)
            self.current = None
            return False
        except Exception as exc:  # noqa: BLE001 - a decode failure is this file's own
            if not resolve(row["path"]):
                self._unreachable[int(row["id"])] = time.time()
                self.stats["unreachable"] += 1
                self.current = None
                return True
            self._per_file_failure(row, exc)
            self.current = None
            return True
        ingest = self._ingest or (lambda **kw: hear_client.ingest(self.config_manager, **kw))
        try:
            ok, answer = ingest(track_id=int(row["track_id"]),
                                recording_mbid=ident["recording_mbid"], title=ident["title"],
                                artist=ident["artist"], album=ident["album"],
                                duration_s=ident["duration_s"], blob=blob)
        except Exception:  # noqa: BLE001 - a transport that raised is a node that can't be asked
            self.current = None
            return self._systemic_rest("the MetaSync node isn't answering, resting a while")
        if not ok:
            code = str((answer or {}).get("error") or "node_refused")
            self.current = None
            if code in SYSTEMIC_ERRORS:
                return self._systemic_rest("the MetaSync node isn't answering, resting a while")
            self._per_file_failure(row, RuntimeError(code))
            return True
        with self.db._get_connection() as conn:
            store.save_done(conn, int(row["track_id"]), int(row["id"]),
                            landmarks=int(count), blob_digest=hear_client.blob_digest_hex(blob))
            conn.commit()
        self.stats["fingerprinted"] += 1
        self._fail_streak = 0
        self.current = None
        return True

    def _sleep(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _run(self) -> None:
        self._sleep(90)
        while not self._stop.is_set():
            try:
                if self.paused or not self.enabled():
                    self.waiting = "paused" if self.paused else "switched off"
                    self._sleep(30)
                    continue
                if self.step():
                    continue
                self._sleep(15 if self.waiting != CAUGHT_UP else IDLE_SLEEP_S)
            except Exception:  # noqa: BLE001 - the job never dies
                logger.exception("hear fingerprint loop")
                self._sleep(60)
        self.running = False

    def _count(self, max_age: float) -> Optional[tuple]:
        return self._counts.get(max_age)

    def _count_now(self) -> tuple:
        store.ensure_tables(self.db)
        with self.db._get_connection() as conn:
            done = conn.execute("SELECT COUNT(*) FROM lib2_hear_fingerprints WHERE format_version >= ? "
                                "AND error IS NULL", (FORMAT_VERSION,)).fetchone()[0]
            failed = conn.execute("SELECT COUNT(*) FROM lib2_hear_fingerprints WHERE error IS NOT NULL "
                                  f"AND attempts >= {MAX_ATTEMPTS}").fetchone()[0]
            total = conn.execute(f"SELECT COUNT(*) FROM lib2_track_files f WHERE {_live_file_sql('f')}"
                                 ).fetchone()[0]
        return int(done), int(failed), int(total)

    def status(self, max_age: float = 0, counts: bool = True) -> Dict[str, Any]:
        got = self._count(max_age) if counts else None
        elapsed = max(1.0, time.time() - self.stats["started"])
        rate = self.stats["fingerprinted"] / elapsed * 3600
        if got is None:
            done = failed = total = left = None
        else:
            done, failed, total = (int(x) for x in got)
            left = max(0, total - done - failed)
        return {"enabled": self.enabled(), "running": self.running, "paused": self.paused,
                "waiting": self.waiting, "current": self.current, "done": done,
                "failed": failed, "total": total, "left": left,
                "per_hour": round(rate, 1),
                "eta_s": int(left / rate * 3600) if rate > 0 and left else None,
                "session": dict(self.stats)}


def _default_resolve(stored: str) -> Optional[str]:
    from core.library2.paths import resolve_lib2_path
    return resolve_lib2_path(stored)


_worker: Optional[HearFingerprintWorker] = None


def get_worker() -> Optional[HearFingerprintWorker]:
    return _worker


def start_worker(db: Any, config_manager: Any = None) -> HearFingerprintWorker:
    global _worker
    if _worker is None:
        _worker = HearFingerprintWorker(db, config_manager)
        from core.library2.migration_gate import defer_or_start
        defer_or_start(_worker, db)
    return _worker


def remove_track(db: Any, config_manager: Any, track_id: int) -> None:
    """a track left the library: its blob leaves the node too, and its
    scan state goes with it. best-effort, never raises — the node call
    failing leaves nothing behind here, and the blob on an unreachable
    node is derived data the node can drop on its own."""
    try:
        store.ensure_tables(db)
        with db._get_connection() as conn:
            known = store.state_for(conn, int(track_id))
            if known is not None:
                store.forget(conn, int(track_id))
                conn.commit()
        if known is not None:
            hear_client.remove(config_manager, track_id=int(track_id))
    except Exception:  # noqa: BLE001
        logger.debug("hear remove failed for track %s", track_id, exc_info=True)
