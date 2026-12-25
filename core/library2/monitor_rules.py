"""Monitor rules with provenance for Library v2 (audit P1-13/P1-14, Phase 1).

The ``monitored`` columns on lib2 rows remain a compatibility projection for
entity toggles and old code. Track acquisition, mirroring and read status use
``lib2_wanted_tracks``. The rules capture WHY a row is (un)monitored — without
that, an album cascade destroys
deliberate per-track choices (P1-14) and nothing can distinguish "the user
chose this" from "an import copied a flag" (P1-13).

``lib2_monitor_rules`` records the intent per (entity, profile):

- ``user_explicit`` — a direct user action on exactly that entity. Survives
  the automatic cascades (profile-assign auto-monitor, new releases); a
  release (un)monitor by the user sets every track of it and replaces it.
- ``cascade``       — a bulk action projected onto the row (album toggle,
  profile-assign auto-monitor). Freely overwritten by later actions.
- ``new_release``   — auto-monitored by the discography "monitor new items"
  enforcement.
- ``wishlist_import`` — a concrete track was present in the admin's legacy
  Wishlist at import time; it beats inherited parent intent but remains
  distinguishable from a direct Library-v2 click.
- ``file_import`` — the track had an active local file during import.  Like a
  Wishlist item this is concrete track-level coverage and therefore beats an
  incomplete release's derived (unmonitored) parent baseline.
- ``legacy_import`` — the flag existed before rules were introduced (or came
  from the legacy import); provenance unknown, never blocks a cascade.

Absence of a rule means "no recorded intent" — the flag is whatever the last
projection wrote, exactly like before this table existed.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.monitor_rules")

PROVENANCE_USER = "user_explicit"
PROVENANCE_CASCADE = "cascade"
PROVENANCE_NEW_RELEASE = "new_release"
PROVENANCE_WISHLIST = "wishlist_import"
PROVENANCE_FILE = "file_import"
PROVENANCE_LEGACY = "legacy_import"

_ENTITY_TABLES = {"artist": "lib2_artists", "album": "lib2_albums", "track": "lib2_tracks"}


def _album_intent_key(row) -> str:
    if row["spotify_id"]:
        return f"spotify:{row['spotify_id']}"
    if row["musicbrainz_id"]:
        return f"musicbrainz:{row['musicbrainz_id']}"
    return f"stable:{row['stable_id']}" if row["stable_id"] else ""


# A destructive rebuild deletes the rules table and rebuilds every local id, so
# the intent it must preserve has to live somewhere that is neither. Holding it
# in the importer's local variable meant a crash between the delete and the
# restore lost exactly the user decisions the reset promised to keep (L2-008):
# the walk checkpoints commit, so the delete is durable long before the restore
# runs, while the resumed process starts with an empty dict. Keyed by run id so
# a resumed run picks up its own snapshot and an abandoned one is identifiable.
IMPORT_INTENT_SNAPSHOT_DDL = """
CREATE TABLE IF NOT EXISTS lib2_import_intent_snapshot (
    run_id TEXT NOT NULL,
    profile_id INTEGER NOT NULL,
    intent_key TEXT NOT NULL,
    monitored INTEGER NOT NULL,
    provenance TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, profile_id, intent_key)
)
"""


def ensure_import_intent_schema(conn) -> None:
    """Create the reset-intent snapshot table. Idempotent."""
    conn.execute(IMPORT_INTENT_SNAPSHOT_DDL)


def persist_album_monitor_intent(
    conn, run_id: str, intent: Dict[str, Tuple[bool, str]], *, profile_id: int = 1,
) -> int:
    """Commit the pre-delete snapshot so a crash cannot take it with it.

    The caller must run this in the SAME transaction as the deletes it protects:
    then the snapshot and the wipe are durable together, never one without the
    other. Every earlier run's rows for this profile go at the same time — the
    caller has already merged them into ``intent``, so this is the whole
    outstanding picture and the table cannot grow one abandoned run at a time.
    """
    ensure_import_intent_schema(conn)
    conn.execute(
        "DELETE FROM lib2_import_intent_snapshot WHERE profile_id=?",
        (int(profile_id),),
    )
    rows = [(str(run_id), int(profile_id), key, 1 if monitored else 0, provenance)
            for key, (monitored, provenance) in intent.items() if key]
    if rows:
        conn.executemany(
            "INSERT INTO lib2_import_intent_snapshot"
            "(run_id, profile_id, intent_key, monitored, provenance) "
            "VALUES(?,?,?,?,?)", rows)
    return len(rows)


def load_album_monitor_intent(
    conn, run_id: Optional[str] = None, *, profile_id: int = 1,
) -> Dict[str, Tuple[bool, str]]:
    """Committed intent still waiting to be restored.

    ``run_id=None`` returns every outstanding run's, which is what a fresh
    destructive rebuild needs: a rebuild that crashed before restoring left the
    rules table empty, so snapshotting the live state alone would record nothing
    and quietly finish the job the crash started.
    """
    ensure_import_intent_schema(conn)
    sql = ("SELECT intent_key, monitored, provenance "
           "FROM lib2_import_intent_snapshot WHERE profile_id=?")
    params: List = [int(profile_id)]
    if run_id is not None:
        sql += " AND run_id=?"
        params.append(str(run_id))
    else:
        sql += " ORDER BY created_at"
    return {
        str(row["intent_key"]): (bool(row["monitored"]), str(row["provenance"]))
        for row in conn.execute(sql, params)
    }


def clear_album_monitor_intent(conn, run_id: str, *, profile_id: int = 1) -> None:
    """Drop the snapshot once its intent is back on real rows."""
    ensure_import_intent_schema(conn)
    conn.execute(
        "DELETE FROM lib2_import_intent_snapshot WHERE run_id=? AND profile_id=?",
        (str(run_id), int(profile_id)),
    )


def snapshot_album_monitor_intent(
    conn, *, profile_id: int = 1
) -> Dict[str, Tuple[bool, str]]:
    """Durable non-legacy album intent keyed independently of local row ids."""
    rows = conn.execute(
        """SELECT al.spotify_id, al.musicbrainz_id, al.stable_id,
                  r.monitored, r.provenance
             FROM lib2_monitor_rules r
             JOIN lib2_albums al ON al.id=r.entity_id
            WHERE r.entity_type='album' AND r.profile_id=?
              AND r.provenance<>'legacy_import'""",
        (int(profile_id),),
    ).fetchall()
    return {
        key: (bool(row["monitored"]), str(row["provenance"]))
        for row in rows
        if (key := _album_intent_key(row))
    }


def restore_album_monitor_intent(
    conn,
    intent: Dict[str, Tuple[bool, str]],
    *,
    profile_id: int = 1,
) -> int:
    """Restore reset-safe album rules onto freshly imported local rows."""
    if not intent:
        return 0
    restored = 0
    rows = conn.execute(
        "SELECT id, spotify_id, musicbrainz_id, stable_id FROM lib2_albums"
    ).fetchall()
    for row in rows:
        saved = intent.get(_album_intent_key(row))
        if saved is None:
            continue
        monitored, provenance = saved
        record_rule(
            conn,
            "album",
            row["id"],
            monitored,
            provenance,
            profile_id=profile_id,
        )
        restored += 1
    return restored


def project_entity_monitor_rules(conn, *, profile_id: int = 1) -> int:
    """Apply artist/album rules to their compatibility monitor columns."""
    updated = 0
    for entity_type, table in (("artist", "lib2_artists"), ("album", "lib2_albums")):
        result = conn.execute(
            f"""UPDATE {table}
                   SET monitored=(
                       SELECT r.monitored FROM lib2_monitor_rules r
                        WHERE r.entity_type=? AND r.entity_id={table}.id
                          AND r.profile_id=?
                   )
                 WHERE EXISTS (
                       SELECT 1 FROM lib2_monitor_rules r
                        WHERE r.entity_type=? AND r.entity_id={table}.id
                          AND r.profile_id=?
                 )""",
            (entity_type, int(profile_id), entity_type, int(profile_id)),
        )
        updated += int(result.rowcount)
    return updated


def record_rule(conn, entity_type: str, entity_id: int, monitored: bool,
                provenance: str, *, profile_id: int = 1) -> None:
    """Upsert the monitor intent for one entity. Does not commit."""
    conn.execute(
        """INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id,
                                          monitored, provenance)
           VALUES(?,?,?,?,?)
           ON CONFLICT(entity_type, entity_id, profile_id) DO UPDATE SET
               monitored=excluded.monitored,
               provenance=excluded.provenance,
               updated_at=CURRENT_TIMESTAMP""",
        (entity_type, int(entity_id), int(profile_id), 1 if monitored else 0,
         provenance))


def record_rules(conn, entity_type: str, entity_ids: Iterable[int],
                 monitored: bool, provenance: str, *, profile_id: int = 1) -> None:
    for eid in entity_ids:
        record_rule(conn, entity_type, eid, monitored, provenance,
                    profile_id=profile_id)


def explicitly_unmonitored_track_ids(conn, track_ids: List[int],
                                     *, profile_id: int = 1) -> set:
    """Which of the given tracks the user explicitly set to unmonitored."""
    if not track_ids:
        return set()
    marks = ",".join("?" for _ in track_ids)
    return {
        r[0] for r in conn.execute(
            f"""SELECT entity_id FROM lib2_monitor_rules
                 WHERE entity_type='track' AND provenance=?
                   AND profile_id=? AND monitored=0
                   AND entity_id IN ({marks})""",
            (PROVENANCE_USER, int(profile_id), *[int(t) for t in track_ids]))
    }


def seed_legacy_rules(cursor) -> int:
    """One-time provenance for flags that predate the rules table.

    Marks every existing entity's current monitored flag as
    ``legacy_import`` — states whose origin is unknown must be labelled as
    such, not mistaken for deliberate choices (they never block a cascade).
    Only fills entities that have NO rule yet, so recorded intent is never
    downgraded. Returns the number of seeded rows.
    """
    seeded = 0
    for entity_type, table in _ENTITY_TABLES.items():
        cursor.execute(
            f"""INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id,
                                               monitored, provenance)
                SELECT ?, e.id, 1, e.monitored, ?
                  FROM {table} e
                 WHERE NOT EXISTS (
                     SELECT 1 FROM lib2_monitor_rules r
                      WHERE r.entity_type=? AND r.entity_id=e.id AND r.profile_id=1)""",
            (entity_type, PROVENANCE_LEGACY, entity_type))
        seeded += cursor.rowcount
    return seeded


# Which of two rules for one entity and profile says what the user wants:
# a choice made by hand beats one an import or a cascade made.
_PROVENANCE_RANK = {PROVENANCE_USER: 5, PROVENANCE_WISHLIST: 4, PROVENANCE_CASCADE: 3,
                    PROVENANCE_NEW_RELEASE: 3, PROVENANCE_FILE: 2, PROVENANCE_LEGACY: 0}


def merge_rules_into(conn, entity_type: str, source_id: int, target_id: int, *,
                     keep: bool = False) -> int:
    """Move ``source_id``'s monitor rules onto ``target_id`` when two rows
    merge. Where both already have a rule for one profile, the one with the
    stronger provenance wins, its monitored value with it (a hand-made
    "monitor" over an import's "unmonitored"); an equal one keeps the
    target's. With ``keep`` the source has them after as before: one row
    becomes two. Returns how many rules the target took from the source."""
    taken = 0
    for row in conn.execute(
            "SELECT id, profile_id, monitored, provenance FROM lib2_monitor_rules"
            " WHERE entity_type=? AND entity_id=?", (entity_type, int(source_id))).fetchall():
        rule_id, profile_id, monitored, provenance = row[0], row[1], row[2], row[3]
        existing = conn.execute(
            "SELECT id, provenance, monitored FROM lib2_monitor_rules"
            " WHERE entity_type=? AND entity_id=? AND profile_id=?",
            (entity_type, int(target_id), profile_id)).fetchone()
        if existing is None:
            if keep:
                record_rule(conn, entity_type, target_id, monitored, provenance, profile_id=profile_id)
            else:
                conn.execute("UPDATE lib2_monitor_rules SET entity_id=? WHERE id=?",
                             (int(target_id), rule_id))
            taken += 1
            continue
        rank, their_rank = _PROVENANCE_RANK.get(provenance, 1), _PROVENANCE_RANK.get(existing[1], 1)
        if rank > their_rank:
            conn.execute(
                "UPDATE lib2_monitor_rules SET monitored=?, provenance=?,"
                " updated_at=CURRENT_TIMESTAMP WHERE id=?", (monitored, provenance, existing[0]))
            taken += 1
        elif (rank == their_rank and rank < _PROVENANCE_RANK[PROVENANCE_USER]
              and monitored and not existing[2]):
            # review 4 R4-A-8: two derived rules that disagree (each server's
            # copy imported its own). which row survives the merge is
            # arbitrary, so it must not decide: wanted stays wanted
            conn.execute("UPDATE lib2_monitor_rules SET monitored=1,"
                         " updated_at=CURRENT_TIMESTAMP WHERE id=?", (existing[0],))
            taken += 1
        if not keep:
            conn.execute("DELETE FROM lib2_monitor_rules WHERE id=?", (rule_id,))
    return taken


def prune_orphaned_rules(cursor) -> int:
    """Drop rules whose entity no longer exists (entity deletes don't cascade
    into this table). Idempotent; run by the deferred backfills and the
    importer. reads first and deletes only what it found: a DELETE ... NOT IN
    holds the write lock for its whole scan even when nothing is orphaned
    (review 5 R5-X2-2)."""
    pruned = 0
    for entity_type, table in _ENTITY_TABLES.items():
        ids = [int(r[0]) for r in cursor.execute(
            f"""SELECT id FROM lib2_monitor_rules
                 WHERE entity_type=?
                   AND entity_id NOT IN (SELECT id FROM {table})""",
            (entity_type,)).fetchall()]
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            cursor.execute(
                f"DELETE FROM lib2_monitor_rules WHERE id IN ({','.join('?' * len(chunk))})",
                chunk)
            pruned += cursor.rowcount
    return pruned


__all__ = [
    "merge_rules_into",
    "PROVENANCE_CASCADE",
    "PROVENANCE_FILE",
    "PROVENANCE_LEGACY",
    "PROVENANCE_NEW_RELEASE",
    "PROVENANCE_USER",
    "PROVENANCE_WISHLIST",
    "explicitly_unmonitored_track_ids",
    "prune_orphaned_rules",
    "project_entity_monitor_rules",
    "record_rule",
    "record_rules",
    "restore_album_monitor_intent",
    "seed_legacy_rules",
    "snapshot_album_monitor_intent",
]
