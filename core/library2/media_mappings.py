"""Persistent, server-scoped recognition mappings for Library v2.

Media servers observe an imported catalogue; they do not own it.  A separate
mapping row lets the same artist/release/track be recognised by Plex,
Jellyfin, and Navidrome at the same time without one scan overwriting another.
The old ``server_source``/``server_id`` entity columns remain a compatibility
projection while older call sites and existing databases converge.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

from core.media_server import specs
from utils.logging_config import get_logger

logger = get_logger("library2.media_mappings")

# every server the media-server descriptors call external: a new server's ids
# reach the mappings without another edit here (#1050)
MEDIA_SERVER_SOURCES = frozenset(specs.external_names())
ENTITY_TABLES = {
    "artist": "lib2_artists",
    "album": "lib2_albums",
    "track": "lib2_tracks",
}


# ``server_library_id`` is what lets ONE server carry two libraries. Without it
# `UNIQUE(entity_type, entity_id, server_source)` allows an entity exactly one
# id per server TYPE, so a second Jellyfin music library could never be mapped:
# the first library's row owns the slot.
#
# It is NOT NULL DEFAULT '' on purpose, and the empty string — not NULL — is the
# "the only library there is" value. SQLite counts NULLs as distinct in a UNIQUE
# constraint, so a nullable column here would have quietly switched today's
# dedup off for every existing row: each would compare unequal to every other.
# With '' the constraint means exactly what it meant before.
DDL = """
CREATE TABLE IF NOT EXISTS lib2_media_server_mappings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL CHECK(entity_type IN ('artist','album','track')),
    entity_id INTEGER NOT NULL,
    server_source TEXT NOT NULL,
    server_library_id TEXT NOT NULL DEFAULT '',
    server_id TEXT NOT NULL,
    server_path TEXT,                         -- observed mount, never catalogue ownership
    server_names TEXT,                        -- what the server last called the track (seen_names)
    other_ids TEXT,                           -- ids it had for the track before (json, newest first)
    match_status TEXT NOT NULL DEFAULT 'recognized',
    first_seen_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(entity_type, entity_id, server_source, server_library_id),
    UNIQUE(entity_type, server_source, server_library_id, server_id)
)
"""

_CARRIED_COLUMNS = (
    "id", "entity_type", "entity_id", "server_source", "server_id",
    "match_status", "first_seen_at", "last_seen_at",
)


def _migrate_server_library_id(cursor: Any) -> None:
    """Widen both UNIQUE constraints to include the server library.

    A rebuild, because SQLite cannot alter a constraint. Every existing row
    keeps its id and gets ``server_library_id = ''``, so the pairs the old
    constraints forbade are still forbidden and nothing is re-mapped.

    The delete triggers are dropped FIRST. They live on lib2_artists/albums/
    tracks and name this table in their body, and a modern SQLite rewrites
    such references during ``ALTER TABLE … RENAME`` — which would leave three
    triggers pointing at a table that is about to be dropped.
    ``ensure_media_mapping_schema`` recreates them immediately after.

    Runs once, at the first start after the update, inside the same
    transaction as the rest of the schema init. The copy is one bulk
    ``INSERT … SELECT`` rather than a Python loop, so unlike the backfills
    that once held the write lock for half an hour it is bounded by the table
    size and stays in SQLite's own C path.
    """
    columns = {r[1] for r in cursor.execute(
        "PRAGMA table_info(lib2_media_server_mappings)").fetchall()}
    if not columns or "server_library_id" in columns:
        return
    for table in ENTITY_TABLES.values():
        cursor.execute(f"DROP TRIGGER IF EXISTS trg_{table}_delete_media_mappings")
    cursor.execute(
        "ALTER TABLE lib2_media_server_mappings "
        "RENAME TO lib2_media_server_mappings_pre_library")
    cursor.execute(DDL)
    carried = ", ".join(_CARRIED_COLUMNS)
    cursor.execute(
        f"INSERT INTO lib2_media_server_mappings ({carried}) "
        f"SELECT {carried} FROM lib2_media_server_mappings_pre_library")
    cursor.execute("DROP TABLE lib2_media_server_mappings_pre_library")


def ensure_media_mapping_schema(cursor: Any) -> None:
    cursor.execute(DDL)
    _migrate_server_library_id(cursor)
    columns = {r[1] for r in cursor.execute(
        "PRAGMA table_info(lib2_media_server_mappings)").fetchall()}
    if "server_path" not in columns:
        cursor.execute("ALTER TABLE lib2_media_server_mappings ADD COLUMN server_path TEXT")
    if "server_names" not in columns:
        cursor.execute("ALTER TABLE lib2_media_server_mappings ADD COLUMN server_names TEXT")
    if "other_ids" not in columns:
        cursor.execute("ALTER TABLE lib2_media_server_mappings ADD COLUMN other_ids TEXT")
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_media_mappings_entity "
        "ON lib2_media_server_mappings(entity_type, entity_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_media_mappings_server "
        "ON lib2_media_server_mappings(server_source, entity_type, server_id)"
    )
    # the library coverage check counts and samples a server's tracks under
    # one of its folders: a range on this index, never a table scan
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_media_mappings_track_path "
        "ON lib2_media_server_mappings(server_source, server_path) "
        "WHERE entity_type = 'track'"
    )
    # every quick update reads all of these: only the few songs that have any
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_media_mappings_other_ids "
        "ON lib2_media_server_mappings(server_source, server_id, other_ids) "
        "WHERE other_ids IS NOT NULL"
    )
    for entity_type, table in ENTITY_TABLES.items():
        cursor.execute(
            f"""CREATE TRIGGER IF NOT EXISTS trg_{table}_delete_media_mappings
                AFTER DELETE ON {table}
                BEGIN
                    DELETE FROM lib2_media_server_mappings
                     WHERE entity_type='{entity_type}' AND entity_id=OLD.id;
                END"""
        )


def is_media_server_source(server_source: Any) -> bool:
    return str(server_source or "").strip().lower() in MEDIA_SERVER_SOURCES


def resolve_mapping(cursor: Any, entity_type: str, server_source: Any,
                    server_id: Any, server_library_id: Any = "") -> Optional[int]:
    """Which catalogue row this server id names, inside one server library.

    The library has to be part of the question: the same server id means
    different rows in two libraries of one server, and without it this returns
    whichever row SQLite happens to yield first.
    """
    row = cursor.execute(
        "SELECT entity_id FROM lib2_media_server_mappings "
        "WHERE entity_type=? AND server_source=? AND server_library_id=? AND server_id=?",
        (entity_type, str(server_source), str(server_library_id or ""), str(server_id)),
    ).fetchone()
    return int(row[0]) if row else None


def repoint_server_track_id(cursor: Any, server_source: str, old_id: str, new_id: str) -> None:
    """the server re-keyed a track (navidrome after a rescan, plex after a
    re-add): what remembers the old id follows it. third #1062 review G10-4:
    the scan overwrote the mapping in place and sync_match_cache kept the
    dead id, so every later playlist sync re-resolved those songs. 3.6.1
    repointed it once after the scan. manual matches hold catalogue ids now
    and don't move."""
    try:
        cursor.execute(
            "UPDATE sync_match_cache SET server_track_id=? "
            "WHERE server_source=? AND server_track_id=?",
            (new_id, server_source, old_id))
    except Exception as exc:  # noqa: BLE001 - a cache from before the table: nothing to move
        logger.debug("sync cache repoint skipped: %s", exc)


# no song has this many copies: past it are ids the server gave up long ago
MAX_OTHER_IDS = 20


def _other_ids(kept: Optional[str], left: str, now: str) -> str:
    """the ids a song has besides ``now``, after its link left the id ``left``"""
    ids = dict.fromkeys([left, *json.loads(kept or "[]")])
    ids.pop(now, None)
    return json.dumps(list(ids)[:MAX_OTHER_IDS])


def upsert_mapping(cursor: Any, entity_type: str, entity_id: int,
                   server_source: Any, server_id: Any,
                   server_library_id: Any = "", *, compat: bool = True,
                   server_path: Optional[str] = None,
                   server_names: Optional[str] = None) -> None:
    """Record one positive recognition, safely handling a server re-key.

    Everything here is scoped to ONE server library. Without that, mapping an
    entity in a server's second library deleted the row that mapped the same
    server id in its first -- which is the collision the column was added to
    end, and it stayed live because the value was never written.

    A track whose id changes keeps the one it had in ``other_ids``. A server
    can list a song twice, and the copy that lost the link is no new song.
    """
    source = str(server_source or "").strip().lower()
    sid = str(server_id or "").strip()
    library = str(server_library_id or "")
    if not source or not sid or not is_media_server_source(source):
        return
    # The same server id cannot truthfully identify two catalogue rows IN ONE
    # LIBRARY. A re-match moves it; the entity/source uniqueness below handles
    # a re-key. In another library the same id is a different row and must
    # survive.
    cursor.execute(
        "DELETE FROM lib2_media_server_mappings "
        "WHERE entity_type=? AND server_source=? AND server_library_id=? "
        "  AND server_id=? AND entity_id<>?",
        (entity_type, source, library, sid, int(entity_id)),
    )
    previous = cursor.execute(
        "SELECT server_id, other_ids FROM lib2_media_server_mappings "
        "WHERE entity_type=? AND entity_id=? AND server_source=? AND server_library_id=?",
        (entity_type, int(entity_id), source, library),
    ).fetchone() if entity_type == "track" else None
    moved = previous is not None and str(previous[0] or "") not in ("", sid)
    cursor.execute(
        """INSERT INTO lib2_media_server_mappings(
               entity_type,entity_id,server_source,server_library_id,server_id,server_path,server_names,other_ids,match_status)
           VALUES(?,?,?,?,?,?,?,?,'recognized')
           ON CONFLICT(entity_type,entity_id,server_source,server_library_id)
           DO UPDATE SET
               server_id=excluded.server_id,
               server_path=COALESCE(NULLIF(excluded.server_path, ''), server_path),
               server_names=COALESCE(excluded.server_names, server_names),
               other_ids=COALESCE(excluded.other_ids, other_ids),
               match_status='recognized',
               last_seen_at=CURRENT_TIMESTAMP""",
        (entity_type, int(entity_id), source, library, sid, server_path, server_names,
         _other_ids(previous[1], str(previous[0]), sid) if moved else None),
    )
    if moved:
        repoint_server_track_id(cursor, source, str(previous[0]), sid)
    # Compatibility only.  New code reads the mapping table, so replacing this
    # snapshot cannot erase another server's durable mapping.
    if not compat:
        return
    table = ENTITY_TABLES[entity_type]
    cursor.execute(
        f"UPDATE {table} SET server_source=?,server_id=?,updated_at=CURRENT_TIMESTAMP "
        "WHERE id=? AND (server_source IS NOT ? OR server_id IS NOT ?)",
        (source, sid, int(entity_id), source, sid),
    )


def mapping_sources(cursor: Any, entity_type: str, entity_ids: Iterable[int]
                    ) -> Dict[int, List[str]]:
    ids = sorted({int(value) for value in entity_ids if value is not None})
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = cursor.execute(
        f"SELECT entity_id,server_source FROM lib2_media_server_mappings "
        f"WHERE entity_type=? AND entity_id IN ({marks}) "
        "AND match_status='recognized' ORDER BY server_source",
        [entity_type, *ids],
    ).fetchall()
    result: Dict[int, List[str]] = {entity_id: [] for entity_id in ids}
    for row in rows:
        result[int(row[0])].append(str(row[1]))
    return result


def backfill_legacy_mappings(cursor: Any, *, connection: Any = None,
                             batch_size: int = 500, on_batch=None,
                             should_stop=None) -> int:
    """Converge real media-server stamps from the old one-slot columns.

    The batch predicate has to select exactly what ``upsert_mapping`` will write.
    It is the loop's only exit condition, so a row the SELECT keeps returning and
    the write keeps skipping — a blank ``server_id`` was one — spins here forever.
    two rows stamped with the same server id were another: each write moves the
    id to its row and unmaps the other, which the next batch picked up again,
    for days. a row whose id another row already holds is left to that row.
    """
    changed = 0
    sources = sorted(MEDIA_SERVER_SOURCES)
    marks = ",".join("?" for _ in sources)
    # review 5 R5-F-4: SQL TRIM strips spaces only, upsert_mapping's strip()
    # also tabs and newlines, so a '\t' id was selected and skipped forever.
    # trim the same set here, and walk by id so a row the write skips for any
    # other reason is passed, never selected again
    trimmed = "TRIM(old.server_id, ' ' || char(9) || char(10) || char(11) || char(12) || char(13))"
    for entity_type, table in ENTITY_TABLES.items():
        last_id = 0
        while not (should_stop and should_stop()):
            rows = cursor.execute(
                f"""SELECT id,server_source,server_id FROM {table} old
                     WHERE old.id > ?
                       AND old.server_source IN ({marks})
                       AND old.server_id IS NOT NULL
                       AND {trimmed} <> ''
                       AND NOT EXISTS (
                           SELECT 1 FROM lib2_media_server_mappings m
                            WHERE m.entity_type=? AND m.entity_id=old.id
                              AND m.server_source=old.server_source)
                       AND NOT EXISTS (
                           SELECT 1 FROM lib2_media_server_mappings h
                            WHERE h.server_source=old.server_source
                              AND h.entity_type=?
                              AND h.server_id={trimmed}
                              AND h.server_library_id=''
                              AND h.entity_id<>old.id)
                     ORDER BY old.id
                     LIMIT ?""",
                (last_id, *sources, entity_type, entity_type, max(1, int(batch_size))),
            ).fetchall()
            if not rows:
                break
            last_id = int(rows[-1][0])
            for row in rows:
                upsert_mapping(cursor, entity_type, int(row[0]), row[1], row[2])
            changed += len(rows)
            if connection is not None:
                connection.commit()
            if on_batch is not None:
                on_batch()
    return changed


def track_server_playlists(cursor: Any, track_ids: Iterable[int], server_source: Any,
                           membership: Dict[str, List[str]]) -> Dict[int, List[str]]:
    """The server playlists each catalogue track sits in (upstream e573bd5fc).

    ``membership`` is ``core.library.playlist_membership``'s map of server
    track id -> playlist titles. Upstream reads it by library row id because
    its ``tracks.id`` is the server's id; a catalogue track reaches the server
    through its recognized mappings instead, in any of the server's libraries.
    """
    ids = sorted({int(value) for value in track_ids if value is not None})
    result: Dict[int, List[str]] = {track_id: [] for track_id in ids}
    if not ids or not membership:
        return result
    marks = ",".join("?" for _ in ids)
    rows = cursor.execute(
        f"SELECT entity_id, server_id FROM lib2_media_server_mappings "
        f"WHERE entity_type='track' AND server_source=? AND entity_id IN ({marks}) "
        "AND match_status='recognized'",
        [str(server_source or ""), *ids],
    ).fetchall()
    for row in rows:
        names = result[int(row[0])]
        for title in membership.get(str(row[1]), ()):
            if title not in names:
                names.append(title)
    return result


__all__ = [
    "MEDIA_SERVER_SOURCES", "backfill_legacy_mappings",
    "ensure_media_mapping_schema", "is_media_server_source",
    "mapping_sources", "resolve_mapping", "track_server_playlists",
    "upsert_mapping",
]
