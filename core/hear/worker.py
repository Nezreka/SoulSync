"""the Hear fingerprints: every song in the library, in the background, handed
to the MetaSync next to this server.

the analysis job's shape (core/analysis/worker.py): one song at a time through
the governor, new files first, then the rest from newest to oldest. a file that
was replaced is done again. the work itself runs in the analysis process.

a song is done when MetaSync has it, not before. so MetaSync is asked first
whether it's there and knows Hear at all: one that's off, or from before Hear,
is no reason to read a drive full of music and count it against the songs.

on by itself once MetaSync is connected, up to ``ON_BY_ITSELF`` songs. a big
library takes days and tens of GB on MetaSync's machine: that's asked first
(Settings > Connections > MetaSync).

a song that leaves the library is taken off MetaSync too, once a day.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.background_work.live_counts import CAUGHT_UP
from core.hear import client as hear_client
from core.hear import store
from core.hear.fpv1 import FORMAT_VERSION, decode_blob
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
NODE_GOOD_FOR_S = 600        # how long "MetaSync is there" is believed
SWEEP_EVERY_S = 24 * 3600
SWEEP_BATCH = 200

# about 140 KB a song on MetaSync's machine: the v2 packed store's
# measured cost (the fingerprint, compressed, plus its packed index)
BYTES_PER_SONG = 140 * 1024
ON_BY_ITSELF = 50_000        # songs: 7 GB
SIZE_GOOD_FOR_S = 1800
MOST_BLOB = 12 + 8 * 250_000   # what MetaSync takes for one song

NOT_SET_UP = "MetaSync isn't set up on this server yet"
TOO_OLD = "this MetaSync doesn't know Hear yet, it needs an update"
NOT_THERE = "MetaSync isn't answering"
ASKS_FIRST = "a library this big waits for a yes"


def _on(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() not in ("0", "false", "off", "no", "")
    return bool(v)


def library_songs(conn) -> int:
    """how many songs there are to do, one file each"""
    return int(conn.execute(f"SELECT COUNT(*) FROM lib2_track_files f WHERE {_live_file_sql('f')}").fetchone()[0])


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
    """what MetaSync keeps beside a fingerprint"""
    row = conn.execute(
        """SELECT t.title, t.musicbrainz_id, t.duration, COALESCE(NULLIF(t.track_artist, ''), ar.name), al.title
             FROM lib2_tracks t
             LEFT JOIN lib2_albums al ON al.id = t.album_id
             LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            WHERE t.id = ?""", (int(track_id),)).fetchone()
    title, mbid, ms, artist, album = tuple(row) if row else ("", None, 0, "", None)
    return {"title": str(title or "").strip(), "artist": str(artist or "").strip(),
            "album": album or None, "recording_mbid": mbid or None, "duration_s": float(ms or 0) / 1000.0}


def gone(conn, limit: int = SWEEP_BATCH) -> List[int]:
    """songs MetaSync still has that aren't in the library any more. a drive
    that's off isn't gone: only a file that was deleted is"""
    return [int(r[0]) for r in conn.execute(
        """SELECT a.track_id FROM lib2_hear_fingerprints a
            WHERE NOT EXISTS (SELECT 1 FROM lib2_track_files f
                               WHERE f.track_id = a.track_id AND COALESCE(f.file_state, 'active') <> 'deleted')
            LIMIT ?""", (int(limit),)).fetchall()]


def fingerprint_file(path: str) -> tuple:
    from core.hear import extract
    return extract.fingerprint_file(path)


class HearFingerprintWorker:
    def __init__(self, db: Any, config_manager: Any = None, *,
                 extract: Optional[Callable[[str], tuple]] = None,
                 ingest: Optional[Callable[..., tuple]] = None,
                 resolve: Optional[Callable[[str], Optional[str]]] = None,
                 gate: Optional[Callable[[], Optional[str]]] = None,
                 node: Optional[Callable[[], tuple]] = None):
        self.db = db
        self.config_manager = config_manager
        self._extract = extract
        self._ingest = ingest
        self._resolve = resolve
        self._gate = gate
        self._node = node
        self._node_good_until = 0.0
        self._songs: Optional[int] = None
        self._songs_at = 0.0
        self._swept_at = 0.0
        self.running = False
        self.paused = False
        self.waiting: Optional[str] = None
        self.current: Optional[Dict[str, Any]] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._picking = threading.Lock()        # processync takes from the same list
        self._seen_up_to: Optional[int] = None
        self._cursor: Optional[int] = None
        self.stats = {"fingerprinted": 0, "failed": 0, "unreachable": 0,
                      "missing": 0, "started": time.time()}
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

    def _library(self) -> int:
        """how many songs, looked at now and then"""
        now = time.time()
        if self._songs is None or now - self._songs_at > SIZE_GOOD_FOR_S:
            with self.db._get_connection() as conn:
                self._songs = library_songs(conn)
            self._songs_at = now
        return self._songs

    def enabled(self) -> bool:
        return self.why_off() is None

    def why_off(self) -> Optional[str]:
        v = self._get(ENABLED_KEY, None)
        if v is not None:
            return None if _on(v) else "switched off"
        if not hear_client.configured(self.config_manager):
            return NOT_SET_UP
        try:
            return ASKS_FIRST if self._library() > ON_BY_ITSELF else None
        except Exception:  # noqa: BLE001 - can't count it: not the time to start
            logger.debug("couldn't count the library", exc_info=True)
            return "the library is busy"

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

    def wake(self) -> None:
        """a switch was moved: look now, not in half an hour"""
        self._rest_until = 0.0
        self._node_good_until = 0.0
        self._wake.set()

    def room(self) -> Optional[str]:
        if self._gate is not None:
            return self._gate()
        try:
            from core.analysis import isolated
            from core.background_work import HEAVY, get_governor
            return get_governor().gate(JOB, HEAVY) or isolated.no_room()
        except Exception:  # noqa: BLE001
            return None

    def _skip(self) -> list:
        now = time.time()
        for fid, at in list(self._unreachable.items()):
            if now - at >= UNREACHABLE_RETRY_S:
                self._unreachable.pop(fid, None)
        return list(self._unreachable)

    def _pick(self, conn, also_not: Any = ()) -> Optional[Dict[str, Any]]:
        with self._picking:
            return self._next(conn, also_not)

    def _next(self, conn, also_not: Any) -> Optional[Dict[str, Any]]:
        from core.workers.store import JOB_HEAR, live_claimed_file_ids
        skip = {*self._skip(), *live_claimed_file_ids(conn, job_type=JOB_HEAR), *also_not}
        if self.current:
            skip.add(int(self.current["file_id"]))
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

    def node_there(self) -> Optional[str]:
        """why MetaSync can't take a fingerprint now, None when it can"""
        if time.time() < self._node_good_until:
            return None
        ok, answer = (self._node or (lambda: hear_client.node_status(self.config_manager)))()
        if ok:
            self._node_good_until = time.time() + NODE_GOOD_FOR_S
            return None
        return TOO_OLD if hear_client.said_no(answer) == hear_client.NO_HEAR else NOT_THERE

    def _put_back(self, file_id: int) -> None:
        """this song wasn't the problem: it's the next one again"""
        if self._cursor is not None and int(file_id) == self._cursor:
            self._cursor = int(file_id) + 1

    def step(self) -> bool:
        """one song. False when there was nothing to do, no room, or no
        MetaSync to give it to"""
        if self._rest_until > time.time():
            self.waiting = self._rest_why
            return False
        if not hear_client.configured(self.config_manager):
            self.waiting = NOT_SET_UP
            return False
        why = self.room()
        if why:
            self.waiting = why
            return False
        why = self.node_there()
        if why:
            self.waiting = why
            self._rest(why, REST_MAX_S if why == TOO_OLD else REST_S)
            return False
        with self.db._get_connection() as conn:
            row = self._pick(conn)
            ident = track_identity(conn, int(row["track_id"])) if row else None
        if not row:
            self.waiting = CAUGHT_UP
            return False
        self.waiting = None
        file_id, track_id = int(row["id"]), int(row["track_id"])
        if ident is None or not (ident["title"] and ident["artist"]):
            # nothing to call it by, and MetaSync wants a name. a later pass
            # looks again
            self._unreachable[file_id] = time.time()
            return True
        self.current = {"track_id": track_id, "file_id": file_id, "since": time.time()}
        try:
            from core.background_work import get_governor
            get_governor().note(JOB, current=self.current)
        except Exception:  # noqa: BLE001, S110
            pass
        try:
            return self._do(row, file_id, track_id, ident)
        finally:
            self.current = None

    def _do(self, row: Dict[str, Any], file_id: int, track_id: int, ident: Dict[str, Any]) -> bool:
        resolve = self._resolve or _default_resolve
        local = resolve(row["path"])
        if not local:
            self._unreachable[file_id] = time.time()
            self.stats["unreachable"] += 1
            return True
        try:
            blob, count = (self._extract or fingerprint_file)(local)
        except InterruptedError as exc:
            self._put_back(file_id)
            self._rest(str(exc) or "the server is stopping", 60)
            self.waiting = self._rest_why
            return False
        except Exception as exc:  # noqa: BLE001 - one bad song never stops the job
            if not resolve(row["path"]):
                self._unreachable[file_id] = time.time()
                self.stats["unreachable"] += 1
                return True
            return self._failed(track_id, file_id, f"{type(exc).__name__}: {exc}")
        return self.hand_over(track_id, file_id, ident, blob, int(count)) is None

    def hand_over(self, track_id: int, file_id: int, ident: Dict[str, Any], blob: bytes, count: int) -> Optional[str]:
        """a finished fingerprint, made here or by a processync, goes to
        MetaSync. None: it's done with. else why MetaSync can't take any now,
        and the song is the next one again"""
        ingest = self._ingest or (lambda **kw: hear_client.ingest(self.config_manager, **kw))
        ok, answer = ingest(track_id=track_id, blob=blob, **ident)
        if not ok:
            # MetaSync's trouble, or this song's? it says when it's asked again
            self._node_good_until = 0.0
            why = self.node_there()
            if why:
                self._put_back(file_id)
                self._rest(why, REST_S)
                self.waiting = why
                return why
            self._failed(track_id, file_id, f"MetaSync: {hear_client.said_no(answer)}")
            return None
        with self.db._get_connection() as conn:
            store.save_done(conn, track_id, file_id, landmarks=int(count),
                            blob_digest=hear_client.blob_digest_hex(blob))
            conn.commit()
        self.stats["fingerprinted"] += 1
        self._fail_streak = 0
        return None

    # ── a processync does some of it ──

    def open_for_others(self) -> bool:
        """may another machine take songs off the list. why this one waits (it's
        busy, its ffmpeg is broken) doesn't matter to that one; MetaSync being
        away does"""
        if self.paused or self.why_off():
            return False
        if self._rest_until > time.time() and self._rest_why in (NOT_THERE, TOO_OLD):
            return False
        why = self.node_there()
        if why:
            self._rest(why, REST_MAX_S if why == TOO_OLD else REST_S)
        return why is None

    def next_for_others(self, also_not: Any = ()) -> Optional[Dict[str, Any]]:
        """the next song that has a name and a file: {id, track_id, local}"""
        for _ in range(200):
            with self.db._get_connection() as conn:
                row = self._pick(conn, also_not)
                ident = track_identity(conn, int(row["track_id"])) if row else None
            if not row:
                return None
            local = (self._resolve or _default_resolve)(row["path"]) if ident["title"] and ident["artist"] else None
            if local:
                return {"id": int(row["id"]), "track_id": int(row["track_id"]), "local": local}
            self._unreachable[int(row["id"])] = time.time()
        return None

    def _failed(self, track_id: int, file_id: int, why: str) -> bool:
        logger.debug("no fingerprint for track %s: %s", track_id, why)
        with self.db._get_connection() as conn:
            store.save_failure(conn, track_id, file_id, why)
            conn.commit()
            now = store.state_for(conn, track_id) or {}
        if now.get("blob_digest") and int(now.get("attempts") or 0) >= MAX_ATTEMPTS:
            # the file it was made from is gone and the new one can't be read:
            # nobody knows any more that it's still this song
            if hear_client.remove(self.config_manager, track_id=track_id)[0]:
                with self.db._get_connection() as conn:
                    store.no_print(conn, track_id)
                    conn.commit()
        self.stats["failed"] += 1
        self._fail_streak += 1
        if self._fail_streak % FAIL_STREAK == 0:
            rounds = self._fail_streak // FAIL_STREAK
            self._rest(f"{self._fail_streak} songs in a row failed, resting a while",
                       min(REST_MAX_S, REST_S * 2 ** (rounds - 1)))
        return True

    def sweep(self) -> int:
        """take the songs that left the library off MetaSync, a batch at a
        time. how many went; one MetaSync didn't take is tried again"""
        if time.time() - self._swept_at < SWEEP_EVERY_S or self.node_there():
            return 0
        with self.db._get_connection() as conn:
            ids = gone(conn)
        done = 0
        for track_id in ids:
            if self._stop.is_set() or not remove_track(self.db, self.config_manager, track_id):
                return done
            done += 1
        if len(ids) < SWEEP_BATCH:
            self._swept_at = time.time()
        return done

    def _sleep(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _run(self) -> None:
        self._sleep(90)
        while not self._stop.is_set():
            try:
                why = "paused" if self.paused else self.why_off()
                if why:
                    self.waiting = why
                    self._sleep(30)
                    continue
                if self.step():
                    continue
                if self.waiting == CAUGHT_UP and self.sweep():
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
            total = library_songs(conn)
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


def read_blob(raw: Any) -> tuple:
    """(the blob, how many landmarks) of what another machine sent. ValueError
    says what's wrong with it"""
    import base64
    import binascii
    if not isinstance(raw, str) or not raw or len(raw) > MOST_BLOB * 4 // 3 + 4:
        raise ValueError("there is no fingerprint in it, or one that's too big")
    try:
        blob = base64.b64decode(raw, validate=True)
        if len(blob) < 12:
            raise ValueError("it's too short")
        hashes, _offsets = decode_blob(blob)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"that isn't a fingerprint: {exc}") from None
    return blob, len(hashes)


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


def remove_track(db: Any, config_manager: Any, track_id: int) -> bool:
    """take one song off MetaSync, and what we know about it here once it did"""
    ok, answer = hear_client.remove(config_manager, track_id=int(track_id))
    if not ok:
        logger.debug("track %s is still on MetaSync: %s", track_id, hear_client.said_no(answer))
        return False
    with db._get_connection() as conn:
        store.forget(conn, int(track_id))
        conn.commit()
    return True
