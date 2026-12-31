"""Base classes for the multi-job Library Maintenance Worker."""

import os
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional

from core.library.residual_files import is_appledouble
from utils.logging_config import get_logger

logger = get_logger("repair_job.base")

# The recoverable quarantine removed duplicates and dead files move into. Dot-
# prefixed ON PURPOSE: Navidrome, Plex and Jellyfin all skip hidden folders by
# default, so the quarantine stays out of everyone's library with no per-server
# setup. The old bare name put deleted tracks straight back on people's media
# servers (Discord, Jose: "the deleted folder that navidrome still picks up").
DELETED_QUARANTINE_DIRNAME = '.deleted'
LEGACY_DELETED_DIRNAME = 'deleted'


def _id_sort_key(value: Any):
    """The order SQLite's ``ORDER BY id`` gives: integers before text."""
    if isinstance(value, int) and not isinstance(value, bool):
        return (0, value, '')
    return (1, 0, str(value))


def deleted_quarantine_root(transfer_folder: str) -> str:
    """The quarantine folder under ``transfer_folder`` — always the hidden
    spelling, migrating a legacy bare ``deleted`` folder when one exists.

    The migration is a single ``os.rename``, so every file a user already has in
    quarantine disappears from their media server the moment any tool touches the
    quarantine again — no manual cleanup. If both spellings exist (someone made
    ``.deleted`` by hand next to an old ``deleted``) the legacy folder is left
    alone rather than merged: both are still recognised by every walker skip, and
    merging directory trees is how files get clobbered. A failed rename (a media
    server holding the handle, a read-only mount) falls back to the legacy path so
    quarantining KEEPS WORKING exactly as before rather than failing the tool.
    """
    canonical = os.path.join(transfer_folder, DELETED_QUARANTINE_DIRNAME)
    legacy = os.path.join(transfer_folder, LEGACY_DELETED_DIRNAME)
    if os.path.isdir(legacy) and not os.path.exists(canonical):
        try:
            os.rename(legacy, canonical)
            logger.info("Renamed quarantine folder %s -> %s (hidden from media servers)",
                        legacy, canonical)
        except OSError as e:
            logger.warning("Could not rename %s to %s (%s) — using the legacy folder",
                           legacy, canonical, e)
            return legacy
    if os.path.isdir(legacy) and os.path.isdir(canonical):
        logger.info("Both %s and %s exist — new quarantined files go to the hidden one",
                    LEGACY_DELETED_DIRNAME, DELETED_QUARANTINE_DIRNAME)
    return canonical


def get_scope_artist(context: Any) -> Optional[str]:
    """The artist a user-triggered run is scoped to, or None for library-wide.

    Free function (not a JobContext method) so jobs stay compatible with the
    SimpleNamespace context fakes the test suite builds.
    """
    scope = getattr(context, "scope", None)
    if isinstance(scope, dict):
        name = str(scope.get("artist_name") or "").strip()
        return name or None
    return None


def get_scope_artist_ids(context: Any) -> Optional[frozenset]:
    """The catalogue artists a run was asked for by id (another job handing
    its candidates to the job that owns them), or None for a normal run."""
    scope = getattr(context, "scope", None)
    if not isinstance(scope, dict) or "artist_ids" not in scope:
        return None
    out = set()
    for value in scope.get("artist_ids") or ():
        try:
            out.add(int(value))
        except (TypeError, ValueError):
            continue
    return frozenset(out)


def close_clean_findings(db: Any, job_id: str, finding_type: str, entity_type: str,
                         entity_ids: List[str]) -> None:
    """What a pass found nothing wrong with has nothing left to fix. Its open
    finding stayed open forever: a check that changed (a joiner or a curly
    apostrophe no longer counts) left thousands of rows nobody could act on."""
    if not entity_ids:
        return
    conn = db._get_connection()
    try:
        conn.execute(
            "UPDATE repair_findings SET status = 'resolved', user_action = 'obsolete', "
            "resolved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
            "WHERE job_id = ? AND status = 'pending' AND finding_type = ? AND entity_type = ? "
            f"AND entity_id IN ({','.join('?' for _ in entity_ids)})",
            [job_id, finding_type, entity_type, *entity_ids])
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - tidying old rows never fails a scan
        logger.debug("[%s] resolving clean findings failed: %s", job_id, exc)
    finally:
        conn.close()


def scope_findings_only(context: Any) -> bool:
    """A run that may only file findings, whatever the job's own auto-apply
    or live setting says: the repair worker hands a library repair's files
    to Re-tag and Reorganize this way, so nothing changes on disk unasked
    (#2229)."""
    scope = getattr(context, "scope", None)
    return isinstance(scope, dict) and bool(scope.get("findings_only"))


def _file_scope_key(path: Any) -> Optional[str]:
    value = str(path or "").strip().replace("\\", "/")
    if not value:
        return None
    return os.path.normcase(os.path.normpath(value))


def get_scope_file_paths(context: Any) -> Optional[frozenset[str]]:
    """Exact file allowlist for a scoped run; None means library-wide.

    An explicitly empty list remains an empty scope and must never widen into
    a full-library run. Exact paths are used because an artist-name SQL filter
    is not a safe boundary for jobs that move or delete files.
    """
    scope = getattr(context, "scope", None)
    if not isinstance(scope, dict) or "file_paths" not in scope:
        return None
    values = scope.get("file_paths")
    if not isinstance(values, (list, tuple, set, frozenset)):
        return frozenset()
    return frozenset(
        key for value in values if (key := _file_scope_key(value)) is not None
    )


def stop_or_pause(context: Any) -> bool:
    """``check_stop``, and hold here while the job is paused. True = stop.

    Free function like the scope helpers, so a job loop works the same with
    the SimpleNamespace contexts the tests build (no pause there: it only
    stops). Jobs that checked stop but never pause ran on through Pause.
    """
    if context.check_stop():
        return True
    wait = getattr(context, 'wait_if_paused', None)
    return bool(wait()) if callable(wait) else False


def whole_library_run(context: Any) -> bool:
    """True when this run saw every library file: no artist/file scope and no
    one-library scope (#1199). Only then is something a remembered-answer
    memory didn't see this run something that left the library.

    A run started by hand on an install with own libraries reads through the
    library it was started in (E-14), so it sees that library's files only.
    Pruning on that forgot every other library's remembered answers.
    """
    if get_scope_file_paths(context) is not None:
        return False
    try:
        from core.library2.sql_util import owner_clause
        return not owner_clause(column="f.owner_profile_id")
    except Exception:  # noqa: BLE001 - unknown scope: keep the memory
        return False


def file_path_in_scope(path: Any, allowed_paths: Optional[frozenset[str]]) -> bool:
    """Return whether ``path`` is inside an exact per-run file allowlist."""
    if allowed_paths is None:
        return True
    key = _file_scope_key(path)
    return key is not None and key in allowed_paths


def scoped_file_subjects(context: Any, subjects: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Narrow a ``active_file_subjects`` list to this run's file allowlist.

    ``None`` scope is library-wide and returns the list untouched; an explicitly
    empty allowlist returns nothing, never everything. This is the single place
    the file scope is actually applied for the subject-driven jobs -- before it
    existed the scope was resolved, stored, logged, and read by nobody, so
    running a destructive job "for one artist" produced library-wide findings
    that were one "Fix All" away from touching files outside the request.
    """
    allowed = get_scope_file_paths(context)
    if allowed is None:
        return subjects
    if not allowed:
        return []
    return [
        subject for subject in subjects
        if file_path_in_scope(subject.get("path"), allowed)
    ]


class RunFiles:
    """This run's files one by one, a chunk of whole albums in memory at a time.

    The full list holds every song's details at once: gigabytes on a library
    of 312k songs, for as long as the job ran, and one that asks LRClib or
    listens to every file runs for hours. ``total`` is known before the first
    file; the walk may give fewer (locked albums, files gone meanwhile). A
    read that fails ends the walk and is kept in ``failed``: what a finished
    run does (forgetting answers, closing findings) isn't for that one.

    ``read``: the job's own ``active_file_subjects``. ``extensions``: only
    files with one of these.
    """

    def __init__(self, context: Any, read: Callable[..., Any], *, extensions: Any = None,
                 include_missing: bool = False):
        from core.library2.maintenance_subjects import active_file_subject_chunks
        self.total = 0
        self.failed: Optional[Exception] = None
        self._context = context
        self._extensions = None if extensions is None else frozenset(extensions)
        self._first: Optional[List[Dict[str, Any]]] = None
        self._chunks: Any = iter(())
        allowed = get_scope_file_paths(context)
        if allowed is not None and not allowed:
            return
        planned: List[Optional[int]] = []
        self._chunks = active_file_subject_chunks(
            context.db, context.config_manager, read=read, include_missing=include_missing,
            allowed_paths=allowed, on_plan=planned.append)
        self._first = self._next()
        if self.failed is not None:
            return
        if not planned or planned[0] is None:       # read in one go
            self.total = len(self._mine(self._first or []))
        elif self._extensions is None and allowed is None:
            self.total = planned[0]
        else:
            # the plan counts whole albums, every kind of file in them
            from core.library2.maintenance_subjects import indexed_file_states
            self.total = sum(
                1 for _id, path, state, _source in indexed_file_states(context.db)
                if (include_missing or state == "active")
                and self._wanted(path) and file_path_in_scope(path, allowed))

    def _wanted(self, path: Any) -> bool:
        return self._extensions is None or (
            os.path.splitext(str(path or ""))[1].lower() in self._extensions)

    def _mine(self, chunk: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        mine = scoped_file_subjects(self._context, chunk)
        return mine if self._extensions is None else [s for s in mine if self._wanted(s.get("path"))]

    def _next(self) -> Optional[List[Dict[str, Any]]]:
        try:
            return next(self._chunks, None)
        except Exception as exc:  # noqa: BLE001 - the job says what it means for it
            self.failed = exc
            return None

    def chunks(self) -> Iterator[Any]:
        """(this run's files, every file of the same albums), chunk by chunk:
        for a rule about whole albums."""
        chunk, self._first = self._first, None
        while chunk is not None:
            yield self._mine(chunk), chunk
            chunk = None        # gone before the next one is read
            chunk = self._next()

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        for mine, albums in self.chunks():
            yield from mine
            del mine, albums        # not held while the next chunk is read

    def albums(self) -> Iterator[Any]:
        """(album id, its files) in album order, all of them: a run on one
        artist or song takes the albums it touches whole."""
        for _mine, chunk in self.chunks():
            albums: Dict[int, List[Dict[str, Any]]] = {}
            for subject in whole_albums_in_scope(self._context, chunk):
                albums.setdefault(int(subject["album_id"]), []).append(subject)
            yield from sorted(albums.items())
            del _mine, chunk, albums


def artist_scoped_subjects(context: Any, subjects: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The file allowlist when the run has one, else the name-only scope.

    The allowlist already holds the alias group and every track credit; an
    exact lead-credit name check on top of it drops guest and alias tracks.
    """
    artist = get_scope_artist(context)
    if get_scope_file_paths(context) is not None or not artist:
        return scoped_file_subjects(context, subjects)
    return [s for s in subjects if str(s.get("artist_name") or "").casefold() == artist.casefold()]


def whole_albums_in_scope(context: Any, subjects: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every file of each album the run's scope touches. For a job that judges
    an album: the scope picks the albums, the verdict needs all their songs."""
    albums = {s["album_id"] for s in artist_scoped_subjects(context, subjects)}
    return [s for s in subjects if s["album_id"] in albums]


def compares_outside(context: Any) -> bool:
    """A run somebody asked for on one album or song. What it is compared with
    may lie outside of it: a duplicate's other copy and a split album's other
    half do. A bare ``file_paths`` list is exact, nothing beside it is read."""
    scope = getattr(context, "scope", None)
    return isinstance(scope, dict) and bool(scope.get("compare_outside")) and "file_paths" in scope


def get_scope_entities(context: Any, conn: Any) -> Optional[frozenset]:
    """What a scoped run is about for a job that walks catalogue rows and not
    files: ``("track", id)`` and ``("album", id)`` of everything holding one
    of its files, and ``("artist", id)`` when it was asked for an artist. None
    is library-wide."""
    allowed = get_scope_file_paths(context)
    if allowed is None:
        return None
    found = {entity for row in conn.execute(
        "SELECT t.id, t.album_id, f.path FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id "
        "WHERE f.path IS NOT NULL AND f.path<>''") if file_path_in_scope(row[2], allowed)
        for entity in (("track", int(row[0])), ("album", int(row[1])))}
    artist = conn.execute("SELECT COALESCE(canonical_artist_id, id) FROM lib2_artists WHERE id=?",
                          (context.scope.get("artist_id"),)).fetchone()
    return frozenset(found | ({("artist", int(artist[0]))} if artist else set()))


# the files that exist, for a scope: ``what`` says whose
SCOPE_FILES = """SELECT DISTINCT tf.path
                      FROM lib2_track_files tf
                      JOIN lib2_tracks t ON t.id=tf.track_id
                     WHERE tf.path IS NOT NULL AND TRIM(tf.path)<>''
                       AND COALESCE(tf.file_state,'active')='active'
                       AND {what}
                     ORDER BY tf.path"""


def build_release_file_scope(db: Any, kind: str, entity_id: int) -> tuple:
    """``(title, scope)`` of a run on one album or one song (``kind`` album or
    track). One with no file is refused: an empty run would read as "nothing
    wrong with it"."""
    table, column = {"album": ("lib2_albums", "t.album_id"), "track": ("lib2_tracks", "t.id")}[kind]
    conn = db._get_connection()
    try:
        row = conn.execute(f"SELECT title FROM {table} WHERE id=?", (int(entity_id),)).fetchone()
        if row is None:
            raise ValueError(f"Library {kind} not found")
        paths = [r[0] for r in conn.execute(SCOPE_FILES.format(what=f"{column}=?"), (int(entity_id),))]
    finally:
        conn.close()
    if not paths:
        raise ValueError(f"The library has no file of this {kind}, there is nothing to look at")
    return str(row[0] or ""), {"file_paths": paths, "compare_outside": True}


def build_artist_file_scope(db: Any, artist_id: int, artist_name: str = "") -> Dict[str, Any]:
    """Resolve a lib2 artist to exact linked file paths for repair jobs.

    The scope has to be the artist the user is looking at, which is the merged
    alias group the detail page shows — not one row of it (L2-015). It also has
    to be the files that exist: a tombstoned path is not something a scoped
    AcoustID/corruption/ReplayGain/reorganize run can do anything with except
    report errors about. Track credits count as well as album credits, for the
    same reason the detail page lists those releases.
    """
    artist_id = int(artist_id)
    if artist_id <= 0:
        raise ValueError("artist_id must be positive")
    conn = db._get_connection()
    try:
        artist = conn.execute(
            "SELECT name FROM lib2_artists WHERE id=?", (artist_id,)
        ).fetchone()
        if artist is None:
            raise ValueError("Library artist not found")
        from core.library2.artist_aliases import resolve_alias_group
        group = resolve_alias_group(conn, artist_id)
        marks = ",".join("?" for _ in group)
        paths = [
            row[0]
            for row in conn.execute(
                SCOPE_FILES.format(what=f"""(EXISTS (SELECT 1 FROM lib2_album_artists aa
                                     WHERE aa.album_id=t.album_id
                                       AND aa.artist_id IN ({marks}))
                            OR EXISTS (SELECT 1 FROM lib2_track_artists ta
                                        WHERE ta.track_id=t.id
                                          AND ta.artist_id IN ({marks})))"""),
                [*group, *group],
            ).fetchall()
        ]
        resolved_name = str(artist_name or artist[0] or "").strip()
        return {
            "artist_id": artist_id,
            "artist_name": resolved_name,
            "file_paths": paths,
        }
    finally:
        conn.close()


def is_internal_transfer_dir(path: str, transfer_folder: str) -> bool:
    """True for a SoulSync-owned folder inside the library that no maintenance
    job may treat as library content.

    Two of them, for different reasons:

    * ``<transfer>/deleted`` — the recoverable quarantine removed duplicates and
      dead files are moved into (#746). Re-scanning it makes a just-removed file
      reappear as a finding on the next pass.
    * ``<transfer>/.soulsync_atomic_staging`` — a half-downloaded album, mid
      atomic publish. These files are deliberately not in the database yet, so
      the orphan detector would call every one of them an orphan, and the empty
      folder cleaner would delete the tree out from under an in-flight publish.

    Path-based rather than name-based so it works for bottom-up walks too, where
    pruning ``dirs`` in place does nothing.
    """
    try:
        target = os.path.normpath(os.path.abspath(path))
        base = os.path.normpath(os.path.abspath(transfer_folder))
    except (OSError, ValueError):
        return False
    # both quarantine spellings: '.deleted' is what SoulSync writes now, bare
    # 'deleted' is what older installs still carry until the rename migration
    # in deleted_quarantine_root() runs
    for name in (DELETED_QUARANTINE_DIRNAME, LEGACY_DELETED_DIRNAME,
                 '.soulsync_atomic_staging'):
        owned = os.path.join(base, name)
        if target == owned or target.startswith(owned + os.sep):
            return True
    # an album mid-move between music libraries (core/library_rules.py): the
    # copy being filled and the old folder being cleared, at any depth. both
    # hold files that also exist elsewhere: a duplicate finder would delete one
    if target.startswith(base + os.sep):
        for part in os.path.relpath(target, base).split(os.sep):
            if part.lower().endswith(('.soulsync-moving', '.soulsync-old')):
                return True
    return False


def skip_deleted_quarantine(root: str, dirs: list, transfer_folder: str) -> None:
    """In-place prune of SoulSync's own folders from an ``os.walk`` ``dirs``
    list (topdown walks only).

    Named for the quarantine it originally guarded; it now also prunes the
    atomic-publish staging tree, which lives inside the transfer dir since the
    sibling location proved unwritable on Docker. Both are anchored to the
    top level, so a legitimately-named ``deleted`` folder deeper in the library
    is untouched.
    """
    dirs[:] = [d for d in dirs
               if not is_internal_transfer_dir(os.path.join(root, d), transfer_folder)]


def walk_library(root: str):
    """Walk a library tree the way every maintenance job should: SoulSync's own
    folders and macOS AppleDouble sidecars are already gone by the time you see them.

    Yields ``(dirpath, dirnames, filenames)`` like ``os.walk``, minus the
    quarantine / atomic-staging trees and minus ``._``-prefixed files. An
    AppleDouble sidecar (``._01 - Track.flac``) is resource-fork bytes under the
    real file's name and extension, so every extension check in the codebase reads
    one as audio — the orphan detector files a finding for a file no media server
    even shows, and the quality scanner tries to probe it. Nothing else is
    filtered: a hidden *directory* is walked like any other, as it always was.

    Exists because the exclusions used to be a thing each job had to REMEMBER:
    `skip_deleted_quarantine` was called at seven of the eight walk sites, and the
    one that forgot (the quality-upgrade scanner's `estimate_scope`) silently
    counted staged files its own scan would skip. Reach for this instead of
    ``os.walk`` and the whole class of mismatch goes away.
    """
    for dirpath, dirnames, filenames in os.walk(root):
        skip_deleted_quarantine(dirpath, dirnames, root)
        yield dirpath, dirnames, [f for f in filenames if not is_appledouble(f)]


def all_library_roots(context) -> list:
    """Every library root a walking maintenance job should cover: the shared
    transfer folder first, then each own-library root. #1504: walking only
    the shared folder left own libraries invisible to maintenance jobs.

    Returns a list of absolute paths. Own roots that are missing/empty are
    skipped. The shared root is always first so default behavior (no own
    libraries) is exactly today's single-root walk.
    """
    roots = []
    transfer = getattr(context, 'transfer_folder', None)
    if transfer:
        roots.append(transfer)
    try:
        db = getattr(context, 'db', None)
        if db and hasattr(db, 'get_own_library_profiles'):
            for prof in db.get_own_library_profiles() or []:
                root = prof.get('root')
                if root and os.path.isdir(root):
                    # avoid double-walking if an own root equals shared
                    if os.path.normpath(root) not in {os.path.normpath(r) for r in roots}:
                        roots.append(root)
    except Exception as exc:
        logger.debug("all_library_roots own-profile lookup failed: %s", exc)
    return roots


# hand-tagged releases ("tag it yourself"): the user typed every tag for a
# bootleg or live recording no service knows. jobs that would match it to a
# service, renumber it, or offer to delete it must leave it alone.

def hand_tagged_path_keys(db) -> set:
    """every hand-tagged file's path key, once per job run. anything odd
    (no db, old schema, a test double) means nothing is hand-tagged"""
    if db is None:
        return set()
    try:
        keys = db.manual_path_keys()
    except Exception as e:  # noqa: BLE001 - never let the guard crash a job
        logger.debug("hand-tagged keys unavailable: %s", e)
        return set()
    return keys if isinstance(keys, (set, frozenset)) else set()


def is_hand_tagged_path(path, keys) -> bool:
    """true when this file is one the user hand-tagged"""
    if not keys or not path:
        return False
    from database.music_database import MusicDatabase
    return MusicDatabase.manual_path_key(path) in keys


def drop_hand_tagged(context, subjects, path_key: str = 'path') -> list:
    """``subjects`` without the files the user hand-tagged.

    Library v2 keeps no ``metadata_locked`` column on its rows; the lock is the
    remembered file (``manual_metadata_files``), which is also what survives a
    rescan. A job that would retag, renumber, rematch or delete from a service's
    view of the release filters its subjects through this -- the service's view
    is the studio album the user deliberately did not want.
    """
    subjects = list(subjects or [])
    keys = hand_tagged_path_keys(getattr(context, 'db', None))
    if not keys:
        return subjects
    return [s for s in subjects
            if not is_hand_tagged_path((s or {}).get(path_key), keys)]


def drop_hand_tagged_albums(context, subjects, everything=None,
                            path_key: str = 'path', album_key: str = 'album_id') -> list:
    """``subjects`` without any file on an album that has a hand-tagged file.

    3.6.1 locked the whole album when one of its files was hand-tagged, so a
    retag, the live/commentary cleaner or a bpm backfill never compared the
    other files against the service's studio album and split the release the
    user typed. ``drop_hand_tagged`` drops only the file itself. ``everything``
    is the unscoped subject list the albums are judged from, so a scoped run
    still sees a hand-tagged file outside its scope.
    """
    subjects = list(subjects or [])
    keys = hand_tagged_path_keys(getattr(context, 'db', None))
    if not keys:
        return subjects
    pool = subjects if everything is None else list(everything)
    hand_albums = {
        (s or {}).get(album_key) for s in pool
        if is_hand_tagged_path((s or {}).get(path_key), keys)
        and (s or {}).get(album_key) is not None
    }
    return [s for s in subjects
            if not is_hand_tagged_path((s or {}).get(path_key), keys)
            and (s or {}).get(album_key) not in hand_albums]


def has_metadata_locked(cursor, table: str) -> bool:
    """does this table carry metadata_locked yet. very old schemas don't, and
    a missing column just means nothing there is locked"""
    try:
        cursor.execute(f"PRAGMA table_info({table})")
        return any(row[1] == 'metadata_locked' for row in cursor.fetchall())
    except Exception:  # noqa: BLE001
        return False


def not_locked_sql(cursor, table: str, alias: str = '') -> str:
    """an ' AND ...' clause that drops hand-tagged rows, or '' on a schema
    without the column"""
    if not has_metadata_locked(cursor, table):
        return ''
    col = f"{alias}.metadata_locked" if alias else 'metadata_locked'
    return f" AND COALESCE({col}, 0) = 0"



# a discover playlist leaves one or two loose tracks per artist. that's not
# the user asking for the artist, so jobs that fill a whole discography or
# album need a stronger sign (#1572). the watchlist is the deliberate one.

def watchlist_artist_names(cursor) -> set:
    """casefolded names of every watched artist, any profile. no table (old
    schema, test double) means nobody is watched"""
    try:
        cursor.execute("SELECT artist_name FROM watchlist_artists")
        return {str(r[0]).strip().casefold() for r in cursor.fetchall() if r[0]}
    except Exception:  # noqa: BLE001
        return set()

@dataclass
class JobResult:
    """Result of a single job scan run."""
    scanned: int = 0
    findings_created: int = 0
    findings_skipped_dedup: int = 0  # Findings the worker already had a row for
    auto_fixed: int = 0
    errors: int = 0
    skipped: int = 0
    # set when the scan quit before the end for a reason that is not the user's
    # stop (a rate limit, no provider). the run is then recorded as 'stopped'
    # with this as the reason, not 'completed' (#1289)
    stopped_early: str = ''
    # its turn ran out with work left (JobContext.slice_over): the worker goes
    # on with it once nothing else is queued
    unfinished: bool = False

    def end_slice(self) -> None:
        """the run stops here to let other jobs in, and goes on by itself"""
        self.unfinished = True
        self.stopped_early = ('Turn over: other jobs go first, then this one goes on '
                              'where it left off.')


@dataclass
class JobContext:
    """Shared resources passed to every repair job during execution."""

    db: Any                          # MusicDatabase instance
    transfer_folder: str             # Resolved transfer folder path
    config_manager: Any              # ConfigManager instance

    # Optional run scope for user-triggered runs (e.g. {'artist_name': 'Drake'}
    # from a Library artist page). Only jobs declaring supports_artist_scope
    # honor it; scheduled runs never carry one.
    scope: Optional[Dict[str, Any]] = None

    # True when a person started this run (Run Now, a Run a check playbook),
    # False for the schedule. a job can do by hand what it won't do on its own.
    manual: bool = False

    # API clients (may be None if unavailable)
    spotify_client: Any = None
    itunes_client: Any = None
    mb_client: Any = None
    acoustid_client: Any = None
    metadata_cache: Any = None
    stop_event: Optional[threading.Event] = None

    # Callbacks
    create_finding: Optional[Callable] = None
    should_stop: Optional[Callable[[], bool]] = None
    is_paused: Optional[Callable[[], bool]] = None
    update_progress: Optional[Callable[[int, int], None]] = None
    report_progress: Optional[Callable] = None  # Rich progress: (phase, log_line, log_type, scanned, total)
    # Successful in-scan mutations report their concrete subject here.  The
    # worker coalesces these reports and runs the optional Library-v2 bridge
    # after the job releases its own DB/file handles.  Finding-based fixes use
    # the same bridge centrally from RepairWorker.fix_finding().
    report_change: Optional[Callable[..., None]] = None
    # {track_id: [server playlist titles]}, read lazily by jobs that care
    # (duplicate detector keeps the copy a playlist points at). None = unknown
    playlist_membership: Optional[Callable[[], Dict[str, List[str]]]] = None
    # the job's outside services (RepairJob.outage_services)
    outage_services: tuple = ()
    # an unscoped run of a job in core.library2.album_changes.CHANGED_ONLY_JOBS:
    # the albums changed since the job last judged them (an AlbumChanges), so
    # its chunks skip the rest. None: every album, as before
    album_changes: Any = None
    # time.monotonic() at which this run's turn ends (RepairJob.runs_in_slices);
    # None: it may run to the end
    slice_ends: Optional[float] = None

    def slice_over(self) -> bool:
        """True when a long job should save where it is and let others run."""
        return self.slice_ends is not None and time.monotonic() >= self.slice_ends

    def check_stop(self) -> bool:
        """Return True if the worker should stop."""
        if self.stop_event and self.stop_event.is_set():
            return True
        return self.should_stop() if self.should_stop else False

    def scope_artist_name(self) -> Optional[str]:
        """The artist this run is scoped to, or None for a full-library run."""
        return get_scope_artist(self)

    def is_spotify_rate_limited(self) -> bool:
        """Check if Spotify is currently under a global rate limit ban.

        Jobs should call this before making Spotify API calls in their
        scan loops to avoid churning through items uselessly.
        """
        try:
            from core.spotify_client import SpotifyClient
            return SpotifyClient.is_rate_limited()
        except Exception:
            return False

    def waiting_on_outage(self) -> bool:
        """whether a service this job depends on is paused for an outage."""
        if not self.outage_services:
            return False
        try:
            from core import outage
            return any(outage.blocked(key) for key in self.outage_services)
        except Exception:   # noqa: BLE001 - never stop a job over this
            return False

    def wait_if_paused(self):
        """Block until unpaused or stopped. Returns True if should stop.

        also waits out an outage pause on a service the job declared
        (RepairJob.outage_services): calls to it fail at once while paused, and
        a scan racing through its list would read every one as "nothing there"."""
        while (self.is_paused and self.is_paused()) or self.waiting_on_outage():
            if self.check_stop():
                return True
            if self.stop_event:
                self.stop_event.wait(0.2)
            else:
                time.sleep(0.2)
        return self.check_stop()

    def stop_or_paused(self) -> bool:
        """True when the worker should stop or is paused, without waiting.

        For a stop callback handed into work that holds a write transaction:
        wait_if_paused blocks while paused, and a paused job then held the
        write lock for minutes (every other writer got "database is
        locked"). A paused run ends here instead; the next run carries on."""
        return self.check_stop() or bool(self.is_paused and self.is_paused())

    def sleep_or_stop(self, seconds: float, step: float = 0.2) -> bool:
        """Sleep in small increments so stop requests can interrupt quickly."""
        if seconds <= 0:
            return self.check_stop()
        remaining = seconds
        while remaining > 0:
            if self.check_stop():
                return True
            chunk = min(step, remaining)
            if self.stop_event:
                self.stop_event.wait(chunk)
            else:
                import time
                time.sleep(chunk)
            remaining -= chunk
        return self.check_stop()


class RepairJob(ABC):
    """Abstract base class for all repair jobs.

    A job is a fetcher, a healer or a projection writer, never two of them
    (docs/library-v2-data-flow.md, "Three responsibilities"): it reads and
    heals the catalogue, and hands file work to Re-tag / Reorganize
    (``core/repair_jobs/follow.py``). The checklist at the end of that doc is
    the one to go through for a new job.
    """

    # Subclasses MUST set these class attributes
    job_id: str = ''
    display_name: str = ''
    description: str = ''
    help_text: str = ''  # Extended explanation shown in the info modal
    icon: str = ''
    # Authoritative data source used by the scan. Assigned by the registry's
    # exhaustive manifest so a newly registered job cannot silently omit it.
    data_basis: str = ''
    library_v2_effects: frozenset[str] = frozenset()
    # #2046: what a reviewed and locked album means to this job. Assigned by
    # the registry from JOB_LOCK_SCOPE, which every job has to be in.
    lock_scope: str = 'report'
    default_enabled: bool = False
    default_interval_hours: int = 24
    default_settings: Dict[str, Any] = {}
    # Optional {setting_key: [allowed values]} — the UI renders a dropdown for
    # these instead of a free-text box. Keys not listed render by value type.
    setting_options: Dict[str, list] = {}
    auto_fix: bool = False
    # Whether this job's scan honors JobContext.scope['artist_name'] (user-
    # triggered runs from a Library artist page). Library-wide otherwise.
    supports_artist_scope: bool = False
    # Whether this job's scan honors JobContext.scope['file_paths'] -- the
    # exact allowlist `build_artist_file_scope` resolves for a user-triggered
    # run from a Library artist page, `build_release_file_scope` for a run on
    # one album or song.
    #
    # This exists because the scope used to be built, passed, logged and read
    # by NOBODY: `get_scope_file_paths`/`file_path_in_scope` had zero
    # production callers, so "run Library Reorganize for this artist" walked
    # and moved the WHOLE library while the API response and the log line both
    # claimed 180 files. A job that does not declare this now has the scope
    # REFUSED rather than silently widened -- the same fail-closed posture
    # `get_scope_file_paths` already takes for an empty list.
    supports_file_scope: bool = False
    # a whole-library run can take days (a service asked about every album):
    # it works a turn at a time (JobContext.slice_over), remembers each album
    # it finished (album_changes), and the worker goes on with it when idle
    runs_in_slices: bool = False

    def runs_beside(self, settings: dict) -> bool:
        """True when a run with these settings may go on next to another job
        (core/repair_side_lane): it waits for a service most of the time, reads
        the library in chunks, commits in small steps and changes no audio file."""
        return False

    # True for jobs that MOVE or REWRITE real library files based on catalogue
    # paths (reorganize, retag, track numbers, unknown-artist moves, artist
    # splits). When such a job runs LIVE (dry_run off), the worker first proves
    # it can actually SEE the library: with 'Report Real Path' off in Navidrome
    # (or a broken Docker mount) the catalogue holds paths that resolve to
    # nothing — or worse, to the WRONG files via the pattern-probing resolver —
    # and a live run then rearranges a library it is effectively blind to
    # (Discord, Jose: good tracks swept into the deleted quarantine).
    writes_library_files: bool = False

    # Settings a job carried over from 3.6.1 but no longer shows: they stay
    # readable (a saved legacy value keeps its meaning until the user answers
    # with the new switch) but the Tools page doesn't offer them, and the first
    # save that leaves one out drops it. A shown-but-dead "Dry Run" next to
    # "Auto Apply" sent the stale value back on every save, so the new switch
    # snapped back off.
    retired_settings: tuple = ()
    # outside services the scan can't do without (core/outage.py keys).
    # wait_if_paused waits while one is paused for an outage. leave out a
    # source the job only falls back to, or its pause would stall the job
    outage_services: tuple = ()

    @abstractmethod
    def scan(self, context: JobContext) -> JobResult:
        """Execute the job scan. Must be implemented by each job.

        Should periodically call context.check_stop() and
        context.wait_if_paused() to respect worker lifecycle.
        """
        ...

    def estimate_scope(self, context: JobContext) -> int:
        """Optional: return estimated total items for progress bar.
        Return 0 if unknown."""
        return 0

    def get_config_key(self, setting: str) -> str:
        """Get the full config key path for a job setting."""
        return f"repair.jobs.{self.job_id}.{setting}"

    # -- resume after a stop (upstream #1709/#1716) --------------------------
    # A long library-wide pass saves the last item it finished under its own
    # config key, resumes right after it, and clears it at the end. ``scan_key``
    # names what the pass ran under (mode, naming...); a different one starts
    # over, and so does a checkpoint item that is gone.
    #
    # ``scan_key_fields`` names the "|"-separated parts of a job's scan key, so
    # a pass that starts over says which one changed (3.6.1's reorganize did).
    scan_key_fields: tuple = ()

    def resume_index(self, context: JobContext, ids: List[Any], scan_key: str = '') -> int:
        try:
            saved = (context.config_manager.get(self.get_config_key('scan_checkpoint'), None)
                     if context.config_manager else None)
        except Exception as exc:  # noqa: BLE001 - a broken store starts at the top
            logger.warning("[%s] could not read checkpoint: %s", self.job_id, exc)
            return 0
        if not isinstance(saved, dict):
            return 0
        if saved.get('scan') != scan_key:
            logger.info("[%s] starting at the top, %s changed since the last scan",
                        self.job_id, self._changed_scan_parts(saved.get('scan'), scan_key))
            return 0
        keys = [str(i) for i in ids]
        if str(saved.get('id')) in keys:
            index = keys.index(str(saved.get('id'))) + 1
            return index if index < len(keys) else 0
        # upstream #1857: the item is gone (deleted, merged). Starting over threw
        # away the whole pass; with ids in ascending order, carry on from the
        # first one after it -- the one this pass would have reached next.
        order = [_id_sort_key(i) for i in ids]
        if order == sorted(order):
            gone = _id_sort_key(saved.get('id'))
            for index, key in enumerate(order):
                if key > gone:
                    logger.info("[%s] checkpoint %s is gone, resuming at item %d",
                                self.job_id, saved.get('id'), index + 1)
                    return index
        return 0

    def _changed_scan_parts(self, old_key: Any, new_key: str) -> str:
        """Which named parts of the scan key differ, in words."""
        old = str(old_key or '').split('|')
        new = str(new_key or '').split('|')
        names = self.scan_key_fields
        if not names or len(names) != len(new):
            return 'the scan settings'
        changed = [name for n, name in enumerate(names)
                   if (old[n] if n < len(old) else None) != new[n]]
        return ', '.join(changed) or 'the scan settings'

    def save_checkpoint(self, context: JobContext, last_id: Any, scan_key: str = '') -> None:
        """``last_id=None`` clears it: the pass reached the end."""
        if not context.config_manager or not hasattr(context.config_manager, 'set'):
            return
        try:
            context.config_manager.set(
                self.get_config_key('scan_checkpoint'),
                None if last_id is None else {'id': last_id, 'scan': scan_key})
        except Exception as exc:  # noqa: BLE001 - losing it must not fail the scan
            logger.warning("[%s] could not save checkpoint: %s", self.job_id, exc)
