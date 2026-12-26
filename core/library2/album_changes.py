"""Which albums changed since a maintenance job last judged them.

On a library of 1.2M files every whole-library repair job takes hours, and
almost nothing in it changes between two runs. A job that judges each album
from what the database holds about it (its files, tracks, the album row and
its lead artist) gets the same verdict from the same rows, so it only needs
to look at the albums whose rows changed, plus a whole pass now and then for
what lives outside those rows (a catalogue that learned a tracklist, a
service that found a cover, a lock or a hand-tagged file, a credited artist's
new name).

``updated_at`` can't tell: scans and enrichment rewrite rows with the same
values and bump it (98% of the files of that library were "updated" in ten
days). So each album gets a signature, a hash of the columns a verdict reads
(timestamps and counters left out), and a job keeps the signature of every
album it judged. Nothing is written to the audio files.

The tables are this module's own; without it they are simply unused, and
dropping them only makes the next run of each job a whole pass.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("library2.album_changes")

# a whole pass at least this often, whatever changed
FULL_PASS_DAYS = 30.0

# a progress save that meets a locked database is tried this many times, with
# this many seconds more to wait before each try
SAVE_TRIES = 4
SAVE_RETRY_SECONDS = 5.0

# columns that change without changing what a job would decide: timestamps,
# play counters, retry bookkeeping, and an artist's presentation (images,
# biography, enrichment blobs)
_SKIP_SUFFIXES = ("_at",)
_SKIP = {
    "lib2_track_files": {"missing_scan_count", "missing_since", "pipeline_result_json"},
    "lib2_tracks": {"play_count", "last_played", "upgrade_attempt"},
    "lib2_albums": {"tracklist_attempts", "tracklist_error"},
}
_ARTIST_COLUMNS = ("id", "name", "name_key", "sort_name", "spotify_id", "musicbrainz_id",
                   "external_ids", "genres", "aliases", "quality_profile_id",
                   "quality_profile_explicit", "canonical_artist_id", "soul_id")


def _columns(conn, table: str) -> List[str]:
    skip = _SKIP.get(table, set())
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")
            if r[1] not in skip and not r[1].endswith(_SKIP_SUFFIXES)]


def _digest(*parts: Any) -> bytes:
    return hashlib.blake2b(repr(parts).encode("utf-8", "surrogatepass"), digest_size=12).digest()


# what a job wrote about a file's tags, not the tags: validate_tags stores its
# verdict and the time it judged under this key, so every judged album changed
# its own signature and was judged again on the next run
_VERDICT_KEYS = ("_validation",)
# bumped when the signature changes shape: a kept set of another version is
# never reused (shared_album_signatures)
SIGNATURE_VERSION = 2


def _file_column(column: str) -> str:
    """the file column as the signature reads it: tags_json without the
    verdicts jobs keep in it (sqlite's json_remove, in C: no Python per row;
    text that isn't JSON is read as it is)"""
    if column != "tags_json":
        return f"f.{column}"
    paths = ", ".join(f"'$.{k}'" for k in _VERDICT_KEYS)
    return (f"CASE WHEN json_valid(f.tags_json) THEN json_remove(f.tags_json, {paths})"
            f" ELSE f.tags_json END")


def album_signatures(conn, *, include_missing: bool = False,
                     unread: Optional[Set[int]] = None,
                     album_ids: Optional[Iterable[Any]] = None,
                     files_out: Optional[Dict[int, Set[int]]] = None) -> Dict[int, bytes]:
    """{album_id: signature} for every album holding an active file (or a
    missing one, with ``include_missing``). Streams the rows: no table is held
    in memory, only one 12-byte digest per album. ``unread`` collects the
    albums holding a file whose tags were never read: a job that reads them
    within a per-run budget may not have reached them, so they are never
    recorded as judged.

    ``album_ids`` limits it to those albums (each signature is the one the
    whole library would give it); ``files_out`` collects each album's file ids."""
    if album_ids is not None:
        ids = sorted({int(a) for a in album_ids})
        out: Dict[int, bytes] = {}
        for i in range(0, len(ids), 500):
            out.update(_album_signatures(conn, include_missing, unread, ids[i:i + 500], files_out))
        return out
    return _album_signatures(conn, include_missing, unread, None, files_out)


def _album_signatures(conn, include_missing: bool, unread: Optional[Set[int]],
                      ids: Optional[List[int]],
                      files_out: Optional[Dict[int, Set[int]]]) -> Dict[int, bytes]:
    from core.library2.sql_util import owner_clause
    state = ("COALESCE(f.file_state,'active')<>'deleted'" if include_missing
             else "COALESCE(f.file_state,'active')='active'")
    fcols = _columns(conn, "lib2_track_files")
    tcols = _columns(conn, "lib2_tracks")
    acols = _columns(conn, "lib2_albums")
    have = {r[1] for r in conn.execute("PRAGMA table_info(lib2_artists)")}
    rcols = [c for c in _ARTIST_COLUMNS if c in have]

    # the album row and its lead artist, once per album
    marks = ",".join("?" * len(ids)) if ids else ""
    params = list(ids or ())
    heads: Dict[int, bytes] = {}
    for row in conn.execute(
            "SELECT al.id, " + ", ".join(f"al.{c}" for c in acols) + ", "
            + ", ".join(f"ar.{c}" for c in rcols)
            + " FROM lib2_albums al LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
            + (f" WHERE al.id IN ({marks})" if ids else ""), params):
        heads[row[0]] = _digest(tuple(row))

    # the credits of each album's tracks, in a stable order
    credits: Dict[int, Any] = {}
    cur_album, h = None, None
    for album_id, track_id, artist_id, role, position in conn.execute(
            "SELECT t.album_id, ta.track_id, ta.artist_id, ta.role, ta.position "
            "FROM lib2_track_artists ta JOIN lib2_tracks t ON t.id=ta.track_id "
            "WHERE t.album_id IS NOT NULL "
            + (f"AND t.album_id IN ({marks}) " if ids else "")
            + "ORDER BY t.album_id, ta.track_id, ta.artist_id, ta.role, ta.position", params):
        if album_id != cur_album:
            if h is not None:
                credits[cur_album] = h.digest()
            cur_album, h = album_id, hashlib.blake2b(digest_size=12)
        h.update(repr((track_id, artist_id, role, position)).encode("utf-8", "surrogatepass"))
    if h is not None:
        credits[cur_album] = h.digest()

    out: Dict[int, bytes] = {}
    cur_album, h = None, None
    sql = ("SELECT t.album_id, " + ", ".join(_file_column(c) for c in fcols) + ", "
           + ", ".join(f"t.{c}" for c in tcols)
           + " FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
           f" WHERE t.album_id IS NOT NULL AND f.path IS NOT NULL AND f.path<>'' AND {state}"
           + owner_clause(column="f.owner_profile_id")
           + (f" AND t.album_id IN ({marks})" if ids else "")
           + " ORDER BY t.album_id, f.id")

    def _close(album_id, hasher):
        hasher.update(heads.get(album_id, b"-"))
        hasher.update(credits.get(album_id, b"-"))
        out[album_id] = hasher.digest()

    tags_at = 1 + fcols.index("tags_json") if "tags_json" in fcols else None
    id_at = 1 + fcols.index("id") if "id" in fcols else None
    for row in conn.execute(sql, params):
        album_id = row[0]
        if files_out is not None and id_at is not None:
            files_out.setdefault(album_id, set()).add(row[id_at])
        if unread is not None and tags_at is not None and row[tags_at] in (None, "", "{}", "null"):
            unread.add(album_id)
        if album_id != cur_album:
            if h is not None:
                _close(cur_album, h)
            cur_album, h = album_id, hashlib.blake2b(digest_size=12)
        h.update(repr(tuple(row)).encode("utf-8", "surrogatepass"))
    if h is not None:
        _close(cur_album, h)
    return out


# signatures computed for one job are reused by the next ones for this long:
# reading them takes 15 minutes to over an hour on 1.2M files, and the jobs
# of a maintenance round run one after another. a change made in between is
# not lost, only judged on that job's next run after the window
SIGNATURE_REUSE_S = 6 * 3600.0


# two jobs that start together read the library once
_READING = threading.Lock()


def shared_album_signatures(conn, **kw) -> Dict[int, bytes]:
    with _READING:
        return _shared_album_signatures(conn, **kw)


def _shared_album_signatures(conn, *, include_missing: bool = False,
                            unread: Optional[Set[int]] = None,
                            now: Optional[float] = None,
                            reuse_s: Optional[float] = None) -> Dict[int, bytes]:
    """``album_signatures``, kept in lib2_album_signature_cache so the jobs
    that follow (and a restart) reuse them within ``reuse_s``. Any problem
    with the cache means computing them, as before."""
    now = time.time() if now is None else now
    reuse_s = SIGNATURE_REUSE_S if reuse_s is None else reuse_s
    kind = SIGNATURE_VERSION * 10 + (1 if include_missing else 0)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS lib2_album_signature_sets ("
                     " kind INTEGER PRIMARY KEY, computed_at REAL NOT NULL, albums INTEGER NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS lib2_album_signature_cache ("
                     " kind INTEGER NOT NULL, album_id INTEGER NOT NULL, signature BLOB NOT NULL,"
                     " unread INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (kind, album_id)) WITHOUT ROWID")
        conn.commit()
        row = conn.execute("SELECT computed_at, albums FROM lib2_album_signature_sets WHERE kind=?",
                           (kind,)).fetchone()
        if reuse_s > 0 and row and 0 <= now - float(row[0]) < reuse_s:
            cached: Dict[int, bytes] = {}
            for album_id, sig, was_unread in conn.execute(
                    "SELECT album_id, signature, unread FROM lib2_album_signature_cache WHERE kind=?",
                    (kind,)):
                cached[album_id] = bytes(sig)
                if was_unread and unread is not None:
                    unread.add(album_id)
            if len(cached) == int(row[1]):
                logger.info("album signatures reused from %s",
                            time.strftime('%H:%M', time.localtime(float(row[0]))))
                return cached
            if unread is not None:
                unread.clear()
    except Exception as exc:  # noqa: BLE001
        logger.debug("album signature cache unreadable: %s", exc)
    found: Set[int] = set()
    out = album_signatures(conn, include_missing=include_missing, unread=found)
    if unread is not None:
        unread.update(found)
    try:
        # this set, and any kept by an older signature version
        conn.execute("DELETE FROM lib2_album_signature_sets WHERE kind=? OR kind<10", (kind,))
        conn.execute("DELETE FROM lib2_album_signature_cache WHERE kind=? OR kind<10", (kind,))
        items = list(out.items())
        for i in range(0, len(items), 5000):
            conn.executemany("INSERT INTO lib2_album_signature_cache (kind, album_id, signature, unread)"
                             " VALUES (?, ?, ?, ?)",
                             [(kind, a, sig, 1 if a in found else 0) for a, sig in items[i:i + 5000]])
        conn.execute("INSERT INTO lib2_album_signature_sets (kind, computed_at, albums) VALUES (?, ?, ?)",
                     (kind, now, len(out)))
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - only the reuse is lost
        logger.warning("album signatures not kept for reuse: %s", exc)
        try:
            conn.rollback()
        except Exception as rb_exc:  # noqa: BLE001
            logger.debug("signature cache rollback failed: %s", rb_exc)
    return out


def _ensure_tables(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS lib2_job_album_checks ("
                 " job_id TEXT NOT NULL, album_id INTEGER NOT NULL, signature BLOB NOT NULL,"
                 " checked_at REAL NOT NULL DEFAULT 0,"
                 " PRIMARY KEY (job_id, album_id)) WITHOUT ROWID")
    conn.execute("CREATE TABLE IF NOT EXISTS lib2_job_passes ("
                 " job_id TEXT PRIMARY KEY, settings TEXT, last_full_at REAL, pass_started_at REAL)")


def settings_key(settings: Any) -> str:
    try:
        return json.dumps(settings, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(settings)


def _without_defaults(settings: Any, defaults: Optional[Dict[str, Any]]) -> Any:
    """``settings`` less the values that are the job's own defaults: saving
    the settings form sends every field, and a field written out with the
    value it already had is no change."""
    if not defaults or not isinstance(settings, dict):
        return settings
    return {k: v for k, v in settings.items()
            if k not in defaults or type(v) is not type(defaults[k]) or v != defaults[k]}


def _same_settings(stored: Any, current: str, defaults: Optional[Dict[str, Any]]) -> bool:
    if stored == current:
        return True
    try:
        # a pass recorded before default values were left out
        return settings_key(_without_defaults(json.loads(stored), defaults)) == current
    except (TypeError, ValueError):
        return False


class AlbumChanges:
    """One run's view: the albums to judge, and what to remember.

    A whole pass when the job never ran this way, its settings changed, or
    the last whole pass is older than ``FULL_PASS_DAYS``; otherwise only the
    albums whose signature differs from the one the job recorded.

    A job records albums as it finishes them (``checked``), and the worker
    calls ``record_run()`` once a run completed. A run cut short (a restart,
    an OOM kill, a stop) keeps what it recorded: the next run judges only
    the rest, and a whole pass cut short goes on where it was until it is
    done. Never raises: anything wrong means a whole pass, as before."""

    def __init__(self, database: Any, job_id: str, settings: Any = None, *,
                 include_missing: bool = False, full_pass_days: float = FULL_PASS_DAYS,
                 now: Optional[float] = None, defaults: Optional[Dict[str, Any]] = None):
        self.database = database
        self.job_id = job_id
        self.full = True
        self.reason = "first pass"
        self._settings = settings_key(_without_defaults(settings, defaults))
        self._signatures: Dict[int, bytes] = {}
        self._unread: Set[int] = set()
        self._wanted: Optional[Set[int]] = None
        self._include_missing = include_missing
        self.created = time.monotonic()
        self.total_albums = 0
        now = time.time() if now is None else now
        started = time.monotonic()
        try:
            conn = database._get_connection()
            try:
                _ensure_tables(conn)
                conn.commit()
                self._signatures = shared_album_signatures(conn, include_missing=include_missing,
                                                           unread=self._unread, now=now)
                self.total_albums = len(self._signatures)
                row = conn.execute("SELECT settings, last_full_at, pass_started_at"
                                   " FROM lib2_job_passes WHERE job_id=?", (job_id,)).fetchone()
                same = row is not None and _same_settings(row[0], self._settings, defaults)
                last_full = float(row[1]) if same and row[1] is not None else None
                pass_started = float(row[2]) if same and row[2] is not None else None
                in_pass = pass_started is not None and (last_full is None or pass_started > last_full)
                if in_pass:
                    # a whole pass cut short: the albums it did not reach yet,
                    # and the ones that changed since it judged them
                    done = {a: bytes(sig) for a, sig in conn.execute(
                        "SELECT album_id, signature FROM lib2_job_album_checks"
                        " WHERE job_id=? AND checked_at>=?", (job_id, pass_started))}
                    self._wanted = {a for a, sig in self._signatures.items() if done.get(a) != sig}
                    self.reason = (f"resuming the whole pass started "
                                   f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(pass_started))}")
                elif last_full is not None and now - last_full < full_pass_days * 86400:
                    stored = {a: bytes(sig) for a, sig in conn.execute(
                        "SELECT album_id, signature FROM lib2_job_album_checks WHERE job_id=?",
                        (job_id,))}
                    self._wanted = {a for a, sig in self._signatures.items() if stored.get(a) != sig}
                    self.full = False
                    self.reason = "changed albums only"
                else:
                    if row is None:
                        self.reason = "first pass"
                    elif not same:
                        self.reason = "settings changed"
                    else:
                        self.reason = f"last whole pass over {full_pass_days:g} days ago"
                    conn.execute("INSERT OR REPLACE INTO lib2_job_passes"
                                 " (job_id, settings, last_full_at, pass_started_at) VALUES (?, ?, ?, ?)",
                                 (job_id, self._settings, last_full, now))
                    conn.commit()
            finally:
                try:
                    conn.close()
                except Exception as close_exc:  # noqa: BLE001
                    logger.debug("album change check close failed: %s", close_exc)
        except Exception as exc:  # noqa: BLE001 - never stop a job over this
            logger.warning("album change check for %s failed, whole pass: %s", job_id, exc)
            self.full, self.reason, self._wanted = True, "change check failed", None
            self._signatures = {}
        logger.info("%s: %s — %s of %d albums (signatures in %.1fs)", job_id, self.reason,
                    "all" if self._wanted is None else len(self._wanted), self.total_albums,
                    time.monotonic() - started)

    # set by only(): the next turn of this pass (left()) keeps the narrowing,
    # so a job need not work it out again
    narrowed = False

    def only(self, album_ids: Iterable[Any]) -> None:
        """leave out of this run the albums the job has no say about now; they
        are not remembered, so one that qualifies later is judged then"""
        if not self._signatures:
            return
        keep = {int(a) for a in album_ids}
        wanted = set(self._signatures) if self._wanted is None else self._wanted
        self._wanted = wanted & keep
        self.narrowed = True

    def leave_out(self, album_ids: Iterable[Any]) -> None:
        """these albums could not be judged (a service never answered for
        them): this pass ends without them, and as they are not remembered
        the next run judges them"""
        ids = {int(a) for a in album_ids if a is not None}
        if not ids or not self._signatures:
            return
        self._wanted = (set(self._signatures) if self._wanted is None else self._wanted) - ids

    def left(self) -> "AlbumChanges":
        """this same pass without the albums it already went through: the next
        turn of a run that stopped halfway, with no signatures to read again"""
        if self._signatures:
            wanted = set(self._signatures) if self._wanted is None else self._wanted
            self._wanted = wanted - self.__dict__.get("_done", set())
        return self

    def wanted(self, album_id: Any) -> bool:
        """whether this run judges the album"""
        if self._wanted is None:
            return True
        try:
            return int(album_id) in self._wanted
        except (TypeError, ValueError):
            return True

    @property
    def album_count(self) -> Optional[int]:
        return None if self._wanted is None else len(self._wanted)

    def checked(self, album_ids: Iterable[Any], now: Optional[float] = None,
                judged_files: Optional[Dict[Any, Set[Any]]] = None) -> None:
        """remember these albums as judged, with the signature they had when
        the run started (a change made during the run is judged next time).
        An album with a file whose tags were never read is never remembered:
        the job's read budget may not have reached it.

        ``judged_files`` ({album_id: file ids the job judged}): those albums
        keep their signature as it is now, when their files are still exactly
        the ones judged. a job that writes tags (Library Re-tag) changes its
        own albums' signatures, and with the run's first one a restart judged
        every album it had fixed again; an album that gained or lost a file
        meanwhile keeps the first one, so that file is judged next time."""
        if not self._signatures:
            return
        album_ids = list(album_ids)
        at = time.time() if now is None else now
        fresh, fresh_unread = self._judged_signatures(judged_files)
        done = self.__dict__.setdefault("_done", set())
        rows, unread = [], []
        for album_id in album_ids:
            try:
                key = int(album_id)
            except (TypeError, ValueError):
                continue
            signature = self._signatures.get(key)
            if signature is None or not self.wanted(key):
                continue
            done.add(key)
            if key in fresh:
                signature = self._signatures[key] = fresh[key]
                if key in fresh_unread:
                    self._unread.add(key)
                else:
                    self._unread.discard(key)
            if key in self._unread:
                unread.append((self.job_id, key))
            else:
                rows.append((self.job_id, key, signature, at))
        if not rows and not unread:
            return
        # a write another writer holds past the busy timeout is tried again:
        # a lost save made a restart start the chunk (or the pass) over
        for attempt in range(1, SAVE_TRIES + 1):
            try:
                conn = self.database._get_connection()
                try:
                    conn.executemany("DELETE FROM lib2_job_album_checks WHERE job_id=? AND album_id=?", unread)
                    conn.executemany("INSERT OR REPLACE INTO lib2_job_album_checks"
                                     " (job_id, album_id, signature, checked_at) VALUES (?, ?, ?, ?)", rows)
                    if fresh:
                        self._refresh_shared(conn, fresh, fresh_unread)
                    conn.commit()
                finally:
                    conn.close()
                return
            except Exception as exc:  # noqa: BLE001 - judged again next run
                if attempt < SAVE_TRIES and "locked" in str(exc).lower():
                    time.sleep(SAVE_RETRY_SECONDS * attempt)
                    continue
                logger.warning("album checks for %s not saved (%d albums): %s",
                               self.job_id, len(rows), exc)
                return

    def _judged_signatures(self, judged_files) -> tuple:
        """({album: signature now}, {albums with an unread file}) for the
        judged albums whose files are still the ones judged. nothing on any
        problem: the run's first signatures are kept, as before."""
        if not judged_files:
            return {}, set()
        try:
            judged = {int(a): {int(f) for f in files} for a, files in judged_files.items()
                      if a is not None and files}
        except (TypeError, ValueError):
            return {}, set()
        judged = {a: f for a, f in judged.items() if a in self._signatures and self.wanted(a)}
        if not judged:
            return {}, set()
        now_files: Dict[int, Set[int]] = {}
        now_unread: Set[int] = set()
        try:
            conn = self.database._get_connection()
            try:
                now_sigs = album_signatures(conn, include_missing=self._include_missing,
                                            unread=now_unread, album_ids=judged, files_out=now_files)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - the first signatures still do
            logger.debug("judged album signatures for %s skipped: %s", self.job_id, exc)
            return {}, set()
        same = {a: sig for a, sig in now_sigs.items() if now_files.get(a) == judged.get(a)}
        return same, now_unread & set(same)

    def _refresh_shared(self, conn, fresh: Dict[int, bytes], fresh_unread: Set[int]) -> None:
        """the kept signature set holds these albums as they are now, so a
        job or a restart reusing it does not see the job's own changes as new"""
        kind = SIGNATURE_VERSION * 10 + (1 if self._include_missing else 0)
        try:
            conn.executemany("UPDATE lib2_album_signature_cache SET signature=?, unread=?"
                             " WHERE kind=? AND album_id=?",
                             [(sig, 1 if a in fresh_unread else 0, kind, a) for a, sig in fresh.items()])
        except Exception as exc:  # noqa: BLE001 - no kept set: nothing to refresh
            logger.debug("kept album signatures not refreshed: %s", exc)

    def record_run(self, now: Optional[float] = None) -> None:
        """the run went through every album it was given (call it only for a
        run that completed). A whole pass also starts the next window and
        forgets albums gone from the library; a changed-only run keeps the
        window it had."""
        if not self._signatures:
            return
        at = time.time() if now is None else now
        self.checked(self._signatures if self._wanted is None else self._wanted, now=at)
        if not self.full:
            logger.info("%s: changed-only run recorded", self.job_id)
            return
        try:
            conn = self.database._get_connection()
            try:
                conn.execute("UPDATE lib2_job_passes SET last_full_at=? WHERE job_id=?", (at, self.job_id))
                conn.execute("DELETE FROM lib2_job_album_checks WHERE job_id=? AND album_id NOT IN"
                             " (SELECT value FROM json_each(?))",
                             (self.job_id, json.dumps(list(self._signatures))))
                conn.commit()
            finally:
                conn.close()
            logger.info("%s: whole pass recorded", self.job_id)
        except Exception as exc:  # noqa: BLE001 - next run is a whole pass at worst
            logger.warning("whole pass of %s not recorded: %s", self.job_id, exc)


# jobs whose verdict on an album comes from the album's rows (its files,
# tracks, tag snapshots, credits and lead artist), with the column the run
# reads missing files from. Not here: jobs that walk the disk (orphans), page
# through the library with their own cursor (metadata gaps) or keep their
# own recheck memory.
# Cover art reads one file per album from disk (about 70 albums a minute):
# a whole pass of a 250k-album library took longer than its 48-hour
# interval. A cover file put in a folder by hand, with no other change to
# the album, waits for the next whole pass.
CHANGED_ONLY_JOBS = {
    "track_number_repair": False,
    "mbid_mismatch_detector": False,
    "library_retag": False,
    "album_completeness": True,
    "album_edition_review": False,
    "missing_cover_art": False,
    "missing_lyrics": False,
}
# these judge album by album only with this setting on
_ONLY_WITH_SETTING = {"missing_lyrics": "save_directly"}


PASS_NEUTRAL_SETTINGS = ("remember_empty_lookups", "recheck_after_days")

# changed-only runs start at this many library files
# (``repair.changed_only_min_files``). below it a whole pass is quick, and a
# changed-only run has a cost: an album judged while a source was down or
# had nothing yet isn't looked at again until the next whole pass, up to a
# month later. so smaller libraries keep judging every album every run
CHANGED_ONLY_MIN_FILES = 100_000


def _big_enough(database: Any, config_manager: Any) -> bool:
    """the library holds at least the changed-only threshold of files. an
    unreadable count says yes: AlbumChanges falls back to a whole pass on
    its own when the database can't be read"""
    try:
        floor = int(config_manager.get("repair.changed_only_min_files", CHANGED_ONLY_MIN_FILES)
                    if config_manager else CHANGED_ONLY_MIN_FILES)
    except (TypeError, ValueError):
        floor = CHANGED_ONLY_MIN_FILES
    if floor <= 0:
        return True
    try:
        conn = database._get_connection()
        try:
            # LIMIT keeps this cheap however big the table is
            count = conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM lib2_track_files LIMIT ?)",
                                 (floor,)).fetchone()[0]
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("library size unknown for changed-only runs: %s", exc)
        return True
    return int(count or 0) >= floor


def changes_for_run(database: Any, config_manager: Any, job_id: str,
                    run_scope: Optional[Dict[str, Any]] = None) -> Optional[AlbumChanges]:
    """the AlbumChanges of a whole-library run of a job that can use one; None
    for any other run (a scoped run reads only its own files already). A job's
    ``full_pass_days`` setting (default 30) bounds the gap between two whole
    passes; 0 makes every run a whole pass."""
    if job_id not in CHANGED_ONLY_JOBS:
        return None
    if any(k != "library" for k in (run_scope or {})):
        return None
    settings: Dict[str, Any] = {}
    try:
        raw = config_manager.get(f"repair.jobs.{job_id}.settings", {}) if config_manager else {}
        if isinstance(raw, dict):
            settings = dict(raw)
    except Exception:  # noqa: BLE001
        settings = {}
    if job_id in _ONLY_WITH_SETTING and settings.get(_ONLY_WITH_SETTING[job_id]) is not True:
        return None
    # settings that only decide whether a source is asked again, never what
    # an album's verdict is: switching on "remember empty lookups" threw away a
    # whole pass 65k albums in (dec 11), as if every verdict had changed
    for key in PASS_NEUTRAL_SETTINGS:
        settings.pop(key, None)
    try:
        days = float(settings.pop("full_pass_days", FULL_PASS_DAYS))
    except (TypeError, ValueError):
        days = FULL_PASS_DAYS
    if days <= 0:
        return None
    if not _big_enough(database, config_manager):
        return None
    from core.repair_jobs import JOB_REGISTRY
    defaults = getattr(JOB_REGISTRY.get(job_id), "default_settings", None)
    return AlbumChanges(database, job_id, settings,
                        include_missing=CHANGED_ONLY_JOBS[job_id], full_pass_days=days,
                        defaults=defaults)


__all__ = ["AlbumChanges", "CHANGED_ONLY_JOBS", "CHANGED_ONLY_MIN_FILES", "album_signatures", "changes_for_run",
           "settings_key", "FULL_PASS_DAYS"]
