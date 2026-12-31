"""Every change of a catalogue field: what it was, what it became, who did it.

One night a scheduled re-tag gave 404 songs another title, and nothing in the
library could say who had done it or what had been there before. So the
database keeps that itself. A trigger on each field writes the old and the new
value down, whatever code runs the UPDATE: no job can write past it.

Who it was is filled in just before the commit (``stamp``, called by the
connection pool, which every connection of the app comes from). A repair job
says its name and run once for all it does (``written_by``). Everybody else is
found by the code that is running: a web request by its endpoint, a worker by
its module. A connection from outside the pool still leaves the change itself,
with nobody's name on it.

``revert`` puts old values back: a whole run, one entity, single changes. A
field somebody changed again since is left alone and reported. What was put
back holds, an automated writer asks ``refused`` first and does not write the
same value again.

A row says what happened and is never changed or deleted once it is stamped.
Relations (an album's artist, a song's album) are written down too, their own
healers put them back. Provider ids have a history of their own
(``identity_history``), stamped the same way.

The rules are in docs/library-v2-data-flow.md, "The history of a field".
"""

from __future__ import annotations

import contextvars
import itertools
import os
import sqlite3
import sys
import time
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.field_history")

TABLES: Dict[str, str] = {"artist": "lib2_artists", "album": "lib2_albums", "track": "lib2_tracks"}

#: what is written down, by entity. left out: ids (identity_history), long
#: texts (lyrics, biographies) and what a job keeps for itself (attempts,
#: counts, play counts)
FIELDS: Dict[str, Tuple[str, ...]] = {
    "artist": ("name", "sort_name", "image_url", "banner_url", "genres", "genres_source", "style", "mood",
               "label", "canonical_artist_id"),
    "album": ("title", "album_type", "secondary_types", "release_date", "year", "date_source",
              "original_release_date", "image_url", "genres", "genres_source", "label", "upc", "explicit",
              "style", "mood", "primary_artist_id"),
    "track": ("title", "track_number", "disc_number", "duration", "track_artist", "original_release_date",
              "bpm", "explicit", "copyright", "style", "mood", "recording_disambiguation", "album_id"),
}
#: a relation takes other rows along, its healer moves it, never ``revert``
RELATIONS = frozenset({"canonical_artist_id", "primary_artist_id", "album_id"})
#: columns that say one thing together, one goes back with the others
_ONE_FACT = (frozenset({"year", "release_date", "date_source"}), frozenset({"genres", "genres_source"}))

# the value columns have no type on purpose: a year stays a number, a title text
FIELD_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS lib2_field_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL CHECK(entity_type IN ('artist','album','track')),
    entity_id INTEGER NOT NULL,
    field TEXT NOT NULL,
    old_value,
    new_value,
    source TEXT,                          -- the provider the value came from
    writer TEXT,                          -- the job, endpoint or module
    run_id TEXT,                          -- one run of it
    change_id TEXT,                       -- one commit
    trail TEXT,                           -- the code that wrote it, innermost first
    by_profile INTEGER,                   -- a person did it, this one
    reverts INTEGER,                      -- the change this one takes back
    stamped INTEGER NOT NULL DEFAULT 1,
    occurred_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""
_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_lib2_field_history_entity ON lib2_field_history(entity_type, entity_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_field_history_run ON lib2_field_history(run_id) WHERE run_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_lib2_field_history_time ON lib2_field_history(occurred_at)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_field_history_reverts ON lib2_field_history(reverts)"
    " WHERE reverts IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_lib2_field_history_open ON lib2_field_history(stamped) WHERE stamped=0",
)
_OPEN = "SELECT 1 FROM lib2_field_history WHERE stamped=0 LIMIT 1"
_OPEN_IDS = "SELECT 1 FROM lib2_external_id_history WHERE stamped=0 LIMIT 1"
#: how many of another connection's rows one commit closes
_CLOSES = 5000


# ── the journal ──────────────────────────────────────────────────────────────

def _trigger(entity_type: str, field: str) -> str:
    return f"trg_lib2_fieldhist_{entity_type}_{field}"


def ensure_field_history_schema(cursor: Any) -> None:
    """the table, its guards, and one trigger per field. idempotent"""
    cursor.execute(FIELD_HISTORY_DDL)
    for statement in _INDEXES:
        cursor.execute(statement)
    # what happened never changes, who it was is filled in once
    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS trg_lib2_field_history_no_update
        BEFORE UPDATE OF id, entity_type, entity_id, field, old_value, new_value, occurred_at ON lib2_field_history
        BEGIN SELECT RAISE(ABORT, 'field history is append-only'); END""")
    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS trg_lib2_field_history_stamped_once
        BEFORE UPDATE ON lib2_field_history WHEN OLD.stamped=1
        BEGIN SELECT RAISE(ABORT, 'field history is append-only'); END""")
    cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS trg_lib2_field_history_no_delete
        BEFORE DELETE ON lib2_field_history
        BEGIN SELECT RAISE(ABORT, 'field history is append-only'); END""")
    for entity_type, table in TABLES.items():
        there = {str(row[1]) for row in cursor.execute(f"PRAGMA table_info({table})").fetchall()}
        for field in FIELDS[entity_type]:
            if field in there:
                cursor.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS {_trigger(entity_type, field)}
                    AFTER UPDATE OF {field} ON {table}
                    FOR EACH ROW WHEN COALESCE(OLD.{field},'') IS NOT COALESCE(NEW.{field},'')
                    BEGIN
                        INSERT INTO lib2_field_history(entity_type, entity_id, field, old_value, new_value, stamped)
                        VALUES('{entity_type}', NEW.id, '{field}', OLD.{field}, NEW.{field}, 0);
                    END""")


# ── who is writing ───────────────────────────────────────────────────────────

class Writer(NamedTuple):
    name: str
    run_id: Optional[str] = None
    #: the person who asked for it
    profile: Optional[int] = None


_WRITER: contextvars.ContextVar[Optional[Writer]] = contextvars.ContextVar("lib2_field_writer", default=None)


def _writer() -> Optional[Writer]:
    """who said its name, else the web request that is running"""
    writer = _WRITER.get()
    if writer is not None and writer.profile is not None:
        return writer
    from core.library2.locks import acting_as_user
    try:
        from flask import has_request_context, request

        from core.profile_context import get_current_profile_id
        asked = has_request_context()
        profile = get_current_profile_id() if asked and acting_as_user() else None
        if writer is None:
            return Writer(f"api:{request.endpoint or request.path}", None, profile) if asked else None
        return writer._replace(profile=profile)
    except Exception as exc:  # noqa: BLE001 - no flask, no request
        logger.debug("no request behind a change: %s", exc)
        return writer


@contextmanager
def written_by(name: str, run_id: Optional[str] = None):
    """everything committed inside is ``name``'s, all of it one run. inside
    another run it stays part of that one (each fix of a bulk fix)"""
    outer = _writer()
    run_id = outer.run_id if outer and outer.run_id else run_id or f"{name}:{uuid.uuid4().hex[:12]}"
    token = _WRITER.set(Writer(str(name), run_id, outer.profile if outer else None))
    try:
        yield _WRITER.get()
    finally:
        _WRITER.reset(token)


def carry(fn: Callable[..., Any]) -> Callable[..., Any]:
    """``fn`` for another thread, still written by whoever hands it over"""
    writer = _writer()
    if writer is None:
        return fn

    def run(*args: Any, **kwargs: Any) -> Any:
        token = _WRITER.set(writer)
        try:
            return fn(*args, **kwargs)
        finally:
            _WRITER.reset(token)

    return run


def note_source(conn: Any, source: Any) -> None:
    """what this transaction wrote since the last call came from ``source``"""
    if source:
        try:
            conn.execute("UPDATE lib2_field_history SET source=? WHERE stamped=0 AND source IS NULL",
                         (str(source).strip().lower(),))
        except sqlite3.OperationalError as exc:  # a database without the journal
            logger.debug("source %s not noted: %s", source, exc)


_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) + os.sep
#: frames that only pass a write on
_PLUMBING = ("database/connection_pool.py", "core/library2/field_history.py", "core/library2/sql_util.py")
_TRAIL = 4


def _frames() -> List[str]:
    """the app's own functions that are running, innermost first"""
    found = []
    frame = sys._getframe(1)
    while frame is not None:
        name = frame.f_code.co_filename
        if name.startswith(_ROOT):
            path = name[len(_ROOT):].replace(os.sep, "/")
            if path not in _PLUMBING and "site-packages/" not in path and not path.startswith(".venv/"):
                found.append(f"{path.removesuffix('.py').replace('/', '.')}.{frame.f_code.co_name}")
        frame = frame.f_back
    return found


def _who() -> Tuple[str, Optional[str], str, Optional[int]]:
    """writer, run, trail and the person, for what is being committed now"""
    frames, writer = _frames(), _writer()
    trail = " < ".join(frames[:_TRAIL])
    if writer:
        return writer.name, writer.run_id, trail, writer.profile
    # a thread's outermost function is the worker it belongs to
    return (frames[-1].rsplit(".", 1)[0] if frames else "unknown"), None, trail, None


def _open(conn: Any, question: str) -> bool:
    try:
        return conn.execute(question).fetchone() is not None
    except sqlite3.OperationalError:
        return False  # no journal in this database


def stamp(conn: Any, age: float = 0.0) -> None:
    """put a name on what the transaction that is about to commit has written.
    ``age``: how long it has been open, in seconds. an older row without a
    name is another connection's: it's closed without one, or every commit
    after this would go through it again. never raises"""
    try:
        tables = [table for table, question in (("lib2_field_history", _OPEN), ("lib2_external_id_history", _OPEN_IDS))
                  if _open(conn, question)]
        if not tables:
            return
        writer, run_id, trail, profile = _who()
        change_id, since = uuid.uuid4().hex[:16], f"-{int(age) + 2} seconds"
        for table in tables:
            conn.execute(
                f"UPDATE {table} SET writer=?, run_id=?, trail=?, by_profile=?, change_id=?, stamped=1"
                " WHERE stamped=0 AND occurred_at>=datetime('now', ?)",
                (writer, run_id, trail, profile, change_id, since))
            conn.execute(f"UPDATE {table} SET stamped=1 WHERE id IN"
                         f" (SELECT id FROM {table} WHERE stamped=0 LIMIT {_CLOSES})")
    except Exception as exc:  # noqa: BLE001 - a name is missing, the change is not
        logger.warning("could not say who wrote a catalogue change: %s", exc)


# ── reading it ───────────────────────────────────────────────────────────────

def _table_there(conn: Any) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_field_history'"
                        ).fetchone() is not None


def _dicts(cursor: Any) -> List[Dict[str, Any]]:
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


#: what a question can be about: what the fields said, or which id of a
#: provider a row had (``identity_history``, read here in the same shape)
HISTORIES: Dict[str, str] = {
    "values": "lib2_field_history",
    "ids": "(SELECT id, entity_type, entity_id, namespace AS field, old_value, new_value, change_source AS source,"
           " writer, run_id, trail, by_profile, occurred_at FROM lib2_external_id_history)",
}
_ID_KINDS = {"album": "release_group"}
# a backup's changes are written later than they happened. ids are always
# written as they happen, and there are millions of them without an index by time
_NEWEST = {"values": "h.occurred_at DESC, h.id DESC", "ids": "h.id DESC"}
# a run that wrote a field twice goes back as one, and only its last change is
# named by the one that took it back. whatever it wrote since the field had the
# value that came back is gone too, or a second undo takes a person's value
_GONE_BACK = (
    "(EXISTS(SELECT 1 FROM lib2_field_history r WHERE r.reverts=h.id)"
    # cross join and the plus: by this field's own changes first. sqlite went
    # through every undo there ever was, for each row
    " OR h.run_id IS NOT NULL AND EXISTS("
    "SELECT 1 FROM lib2_field_history l CROSS JOIN lib2_field_history r CROSS JOIN lib2_field_history f"
    " WHERE l.entity_type=h.entity_type AND l.entity_id=h.entity_id AND l.id>h.id AND l.field=h.field"
    " AND +l.run_id=h.run_id AND r.reverts=l.id"
    " AND f.entity_type=h.entity_type AND f.entity_id=h.entity_id AND f.id<=h.id AND f.field=h.field"
    " AND +f.run_id=h.run_id AND COALESCE(f.old_value,'') IS COALESCE(r.new_value,'')))")
_TAKEN_BACK = {"values": _GONE_BACK, "ids": "0"}


def _asked(history: str, *, entity_type: Optional[str] = None, entity_ids: Iterable[int] = (),
           run_id: Optional[str] = None, fields: Iterable[str] = (), writer: Optional[str] = None,
           source: Optional[str] = None, since: Optional[str] = None,
           until: Optional[str] = None) -> Tuple[str, List[Any]]:
    """the changes a question is about, as sql over ``h``. ``writer`` is part of
    its name, ``since`` and ``until`` are utc as the history writes it"""
    kind = _ID_KINDS.get(entity_type or "", entity_type) if history == "ids" else entity_type
    where, params = ["1=1"], []  # type: List[str], List[Any]
    for clause, value in (("h.entity_type=?", kind), ("h.run_id=?", run_id),
                          ("instr(lower(h.writer), lower(?))", writer), ("h.source=? COLLATE NOCASE", source),
                          ("h.occurred_at>=?", since), ("h.occurred_at<?", until)):
        if value:
            where.append(clause)
            params.append(value)
    for column, values in (("h.entity_id", [int(i) for i in entity_ids]), ("h.field", list(fields))):
        if values:
            where.append(f"{column} IN ({','.join('?' for _ in values)})")
            params += values
    return " AND ".join(where), params


def changes(conn: Any, *, limit: int = 200, offset: int = 0, history: str = "values",
            **asked: Any) -> List[Dict[str, Any]]:
    """the changes ``_asked`` for, newest first, each with ``reverted``: was it
    taken back"""
    if not _table_there(conn):
        return []
    where, params = _asked(history, **asked)
    found = _dicts(conn.execute(
        f"SELECT h.*, {_TAKEN_BACK[history]} AS reverted FROM {HISTORIES[history]} h WHERE {where}"
        f" ORDER BY {_NEWEST[history]} LIMIT ? OFFSET ?", (*params, int(limit), int(offset))))
    kinds = {theirs: ours for ours, theirs in _ID_KINDS.items()}
    return [{**row, "entity_type": kinds.get(row["entity_type"], row["entity_type"])} for row in found]


def runs(conn: Any, *, limit: int = 50, least: int = 1, offset: int = 0, history: str = "values",
         **asked: Any) -> List[Dict[str, Any]]:
    """the runs with at least ``least`` of the changes ``_asked`` for, newest
    first: who, when, how much of what. a first value for an empty field counts
    as ``filled``"""
    if not _table_there(conn):
        return []
    where, params = _asked(history, **asked)
    found = _dicts(conn.execute(
        "SELECT h.run_id, h.writer, MIN(h.occurred_at) AS started_at, MAX(h.occurred_at) AS ended_at,"
        "       COUNT(*) AS changes, SUM(COALESCE(h.old_value,'')='') AS filled,"
        "       COUNT(DISTINCT h.entity_type || h.entity_id) AS entities"
        f"  FROM {HISTORIES[history]} h WHERE h.run_id IS NOT NULL AND {where} GROUP BY h.run_id HAVING COUNT(*)>=?"
        " ORDER BY MAX(h.id) DESC LIMIT ? OFFSET ?", (*params, int(least), int(limit), int(offset))))
    kinds = {theirs: ours for ours, theirs in _ID_KINDS.items()}
    for run in found:
        where, params = _asked(history, **{**asked, "run_id": run["run_id"]})
        run["fields"] = [
            {"entity_type": kinds.get(kind, kind), "field": field, "changes": count, "reverted": back}
            for kind, field, count, back in conn.execute(
                f"SELECT h.entity_type, h.field, COUNT(*), SUM({_TAKEN_BACK[history]}) FROM {HISTORIES[history]} h"
                f" WHERE {where} GROUP BY 1, 2 ORDER BY 3 DESC", params)]
    return found


def names(conn: Any, rows: Iterable[Dict[str, Any]]) -> Dict[Tuple[str, int], str]:
    """{(entity_type, entity_id): what it is called now} for these changes"""
    found: Dict[Tuple[str, int], str] = {}
    for kind, table in TABLES.items():
        ids = sorted({int(row["entity_id"]) for row in rows if row["entity_type"] == kind})
        named = "name" if kind == "artist" else "title"
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            found.update({(kind, row[0]): row[1] for row in conn.execute(
                f"SELECT id, {named} FROM {table} WHERE id IN ({','.join('?' * len(chunk))})", chunk)})
    return found


def before(conn: Any, entity_type: str, entity_id: int, field: str) -> List[Any]:
    """every value the field had before the one it has, newest first"""
    if not _table_there(conn):
        return []
    return [row[0] for row in conn.execute(
        "SELECT old_value FROM lib2_field_history WHERE entity_type=? AND entity_id=? AND field=?"
        " ORDER BY occurred_at DESC, id DESC", (entity_type, int(entity_id), field)) if row[0] not in (None, "")]


# ── taking it back ───────────────────────────────────────────────────────────

def _same(one: Any, other: Any) -> bool:
    return one == other or one in (None, "") and other in (None, "")


BEFORE_THE_JOURNAL = 0  # ``reverts`` of a value nobody wrote down when it came


def refused(conn: Any, entity_type: str, entity_id: int, field: str, value: Any) -> bool:
    """was this very value taken back from the field? an automated writer does
    not write it again. the last word counts: a value put back since is fine"""
    try:
        row = conn.execute(
            "SELECT old_value FROM lib2_field_history"
            " WHERE reverts IS NOT NULL AND entity_type=? AND entity_id=? AND field=?"
            "   AND (old_value=? OR new_value=?) ORDER BY id DESC LIMIT 1",
            (entity_type, int(entity_id), field, value, value)).fetchone()
    except sqlite3.OperationalError:
        return False  # no journal in this database
    return row is not None and row[0] == value


def _to_revert(conn: Any, run_id: Optional[str], change_ids: Sequence[int], entity: Optional[Tuple[str, int]],
               fields: Sequence[str]) -> List[Dict[str, Any]]:
    where, params = ["1=1"], []  # type: List[str], List[Any]
    if run_id:
        where.append("run_id=?")
        params.append(run_id)
    if change_ids:
        where.append(f"id IN ({','.join('?' for _ in change_ids)})")
        params += [int(i) for i in change_ids]
    if entity:
        # a value somebody put back is where it belongs, and what it took back is gone
        where.append("entity_type=? AND entity_id=? AND h.reverts IS NULL")
        params += [entity[0], int(entity[1])]
    if fields:
        where.append(f"field IN ({','.join('?' for _ in fields)})")
        params += list(fields)
    return _dicts(conn.execute(
        "SELECT * FROM lib2_field_history h"
        f" WHERE {' AND '.join(where)} AND NOT {_GONE_BACK}"
        " ORDER BY entity_type, entity_id, field, id", params))


def revert(conn: Any, *, run_id: Optional[str] = None, change_ids: Iterable[int] = (),
           entity: Optional[Tuple[str, int]] = None, fields: Iterable[str] = (),
           only: Optional[Callable[[Dict[str, Any]], bool]] = None, dry_run: bool = False) -> Dict[str, Any]:
    """put back what these changes replaced. does not commit.

    A run that changed a field twice goes back to before the first time.
    ``only`` picks among them, it gets one field's change (entity, field, the
    value before and after). Returns ``reverted`` and ``changed_since`` (the
    field has another value by now, it keeps it), ``gone``, ``locked`` and
    ``relations``, each a list, and the ``tracks`` whose files may follow."""
    change_ids, fields = [int(i) for i in change_ids], {str(f) for f in fields}
    fields = sorted(fields.union(*(fact for fact in _ONE_FACT if fact & fields)))
    if not (run_id or change_ids or entity):
        raise ValueError("say which run, changes or entity to take back")
    done: Dict[str, Any] = {"reverted": [], "changed_since": [], "gone": [], "locked": [], "relations": [],
                            "tracks": []}
    if not _table_there(conn):
        return done
    from core.library2 import locks
    rows = _to_revert(conn, run_id, change_ids, entity, fields)
    tracks: Set[int] = set()
    for (kind, entity_id, field), group in itertools.groupby(
            rows, key=lambda row: (row["entity_type"], row["entity_id"], row["field"])):
        its = list(group)
        change = {"entity_type": kind, "entity_id": entity_id, "field": field, "id": its[-1]["id"],
                  "before": its[0]["old_value"], "after": its[-1]["new_value"], "source": its[-1]["source"]}
        if only is not None and not only(change):
            continue
        if field in RELATIONS:
            done["relations"].append(change)
            continue
        now = conn.execute(f"SELECT {field} FROM {TABLES[kind]} WHERE id=?", (entity_id,)).fetchone()
        if now is None:
            done["gone"].append(change)
        elif _same(now[0], change["before"]):
            continue
        elif not _same(now[0], change["after"]):
            done["changed_since"].append({**change, "now": now[0]})
        else:
            if not dry_run and locks.blocks_entity(kind, entity_id, "metadata", "Rollback", conn=conn):
                done["locked"].append(change)
                continue
            if not dry_run:
                _put_back(conn, kind, entity_id, field, change["before"], [row["id"] for row in its])
            done["reverted"].append(change)
            tracks |= _tracks_of(conn, kind, entity_id)
    done["tracks"] = sorted(tracks)
    return done


def put_right(conn: Any, kind: str, entity_id: int, field: str, value: Any) -> bool:
    """write the right value over a wrong one that the history has no better one
    for. does not commit. This takes the wrong value back like ``revert`` does:
    nobody writes it again (``refused``) and it is no "before" to return to"""
    now = conn.execute(f"SELECT {field} FROM {TABLES[kind]} WHERE id=?", (int(entity_id),)).fetchone()
    if now is None or _same(now[0], value):
        return False
    brought = conn.execute(
        "SELECT MAX(id) FROM lib2_field_history WHERE entity_type=? AND entity_id=? AND field=? AND new_value IS ?",
        (kind, int(entity_id), field, now[0])).fetchone()[0]
    _put_back(conn, kind, int(entity_id), field, value, [brought or BEFORE_THE_JOURNAL])
    return True


def _put_back(conn: Any, kind: str, entity_id: int, field: str, value: Any, reverted: List[int]) -> None:
    conn.execute(f"UPDATE {TABLES[kind]} SET {field}=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (value, entity_id))
    # the trigger has just written this change down: it takes the last one back
    conn.execute(
        "UPDATE lib2_field_history SET reverts=? WHERE id=(SELECT MAX(id) FROM lib2_field_history"
        " WHERE stamped=0 AND entity_type=? AND entity_id=? AND field=?)", (reverted[-1], kind, entity_id, field))


def _tracks_of(conn: Any, kind: str, entity_id: int) -> Set[int]:
    """the songs on disk whose tags show this field. an artist's are too many
    to follow a picture, its name does not change here without them"""
    if kind == "artist":
        return set()
    column = "t.id" if kind == "track" else "t.album_id"
    return {int(row[0]) for row in conn.execute(
        f"SELECT DISTINCT t.id FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id WHERE {column}=?"
        " AND COALESCE(f.file_state,'active')='active'", (entity_id,))}


# ── the time before the journal ──────────────────────────────────────────────

def adopt_backup(conn: Any, path: str, *, label: Optional[str] = None) -> Dict[str, Any]:
    """what changed between a backup of this database and the journal's first
    day, written down as one run, so that it can be read and taken back like
    any other. nothing in the catalogue changes. does not commit.

    A row is the same one when its stable id says so, an artist by the day it
    was added: the file may be another library's."""
    name = label or os.path.basename(str(path))
    run_id = f"backup:{name}"
    if conn.execute("SELECT 1 FROM lib2_field_history WHERE run_id=?", (run_id,)).fetchone():
        return {"run_id": run_id, "changes": 0, "already": True}
    started = time.monotonic()
    written = 0
    old = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        taken_at = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(os.path.getmtime(path)))
        for kind, table in TABLES.items():
            here = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}
            there = {str(r[1]) for r in old.execute(f"PRAGMA table_info({table})")}
            fields = [field for field in FIELDS[kind] if field in here & there]
            same = "added_at" if kind == "artist" else "stable_id"
            select = f"SELECT id, {same}, updated_at, {', '.join(fields)} FROM {table}"
            first = _first_values(conn, kind)
            was = {row[0]: tuple(row) for row in old.execute(select)}
            rows = []
            for row in conn.execute(select):
                row = tuple(row)
                before_ = was.get(row[0])
                if before_ is None or before_[1] and before_[1] != row[1]:
                    continue
                for field, then, now in zip(fields, before_[3:], row[3:], strict=True):
                    known = (row[0], field) in first
                    now = first[(row[0], field)] if known else now
                    if not _same(then, now):
                        at = taken_at if known or not row[2] else max(str(row[2]), taken_at)
                        rows.append((kind, row[0], field, then, now, "before the journal", run_id,
                                     f"between {taken_at} and the first entry of the journal", at))
            conn.executemany(
                "INSERT INTO lib2_field_history(entity_type, entity_id, field, old_value, new_value, writer, run_id,"
                " trail, stamped, occurred_at) VALUES(?,?,?,?,?,?,?,?,1,?)", rows)
            written += len(rows)
    finally:
        old.close()
    logger.info("Took %d changes since the backup %s into the history (%.1fs)", written, name,
                time.monotonic() - started)
    return {"run_id": run_id, "changes": written, "already": False}


def _first_values(conn: Any, kind: str) -> Mapping[Tuple[int, str], Any]:
    """(entity, field) -> the value it had when the journal first saw it change"""
    return {(row[0], row[1]): row[2] for row in conn.execute(
        "SELECT entity_id, field, old_value FROM lib2_field_history WHERE id IN ("
        "  SELECT MIN(id) FROM lib2_field_history WHERE entity_type=? AND COALESCE(run_id,'') NOT LIKE 'backup:%'"
        "  GROUP BY entity_id, field)", (kind,))}


__all__ = ["FIELDS", "FIELD_HISTORY_DDL", "RELATIONS", "TABLES", "Writer", "adopt_backup", "before", "carry",
           "changes", "ensure_field_history_schema", "note_source", "refused", "revert", "runs", "stamp",
           "written_by"]
