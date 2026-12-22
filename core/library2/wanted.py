"""Materialized wanted projection for Library v2 (audit §11.2, ADR-02 Stufe 2).

``lib2_monitor_rules`` records WHY entities are (un)monitored; the
``monitored`` flags remain a compatibility projection. This module owns
``lib2_wanted_tracks``, the effective
wanted state PER TRACK consumed by acquisition/mirroring and computed from
the rules alone, with the deciding
rule level recorded — fast to query, idempotent for acquisition, and
auditable when it disagrees with a flag.

Priority (the audit demands this be pinned in tests before use; see
``tests/library2/test_wanted_projection.py``):

1. **explicit track rule** (``user_explicit``) — a direct user decision on
   exactly this track beats everything, in both directions (P1-14).
2. **imported Wishlist track rule** (``wishlist_import``) — a concrete
   admin-Wishlist item beats inherited album/artist state.
3. **projected track rule** (``cascade`` / ``new_release``) — the most
   recent bulk action projected onto this track (album toggle cascade,
   profile-assign opt-in, new-release enforcement).
4. **deliberate album rule** (anything except ``legacy_import``) — a runtime
   parent choice still beats file-derived upgrade monitoring.
5. **imported file track rule** (``file_import``) — a concrete local file is
   monitored for upgrades even when its release has a derived, incomplete
   ``legacy_import`` baseline.
6. **derived album rule** (``legacy_import``) — decides otherwise unruled
   tracks imported under the release.
7. **artist rule** — any provenance. Note: artist toggles never cascade
   flags onto tracks, so this level is exactly the "monitored heißt nicht
   gesucht" gap (P1-13) the projection closes.
8. **legacy track rule** (``legacy_import``) — a flag whose origin is
   unknown ranks below deliberate parent rules but above the default.
9. **default: unmonitored** — no recorded intent anywhere means not wanted.

Album rules therefore retain their old authority when they reflect a user or
runtime action. Only the importer's derived incomplete-parent baseline is
overridden by concrete file coverage.

``wanted`` is the effective *intent*: whether acquisition should consider
the track at all. Whether a wanted track actually queues (missing file,
upgrade candidate) stays a live decision of the acquisition path
(``wishlist_mirror``) — file state is deliberately NOT materialized here.
"""

from __future__ import annotations

import json

from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.wanted")

PROJECTION_VERSION = 2

#: Ids per `IN (...)` list. SQLite's stock SQLITE_MAX_VARIABLE_NUMBER is
#: 32,766, and every one of these lists is built from a caller-supplied
#: track set that can be a whole artist (perf-audit PERF-07).
_IN_CHUNK = 500

LIB2_WANTED_TRACKS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_wanted_tracks (
    profile_id INTEGER NOT NULL DEFAULT 1,
    track_id INTEGER NOT NULL,
    wanted INTEGER NOT NULL,
    reason TEXT NOT NULL,                 -- deciding rule level (see module doc)
    effective_profile_id INTEGER,         -- resolved quality profile
    projection_version INTEGER NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (profile_id, track_id)
)
"""


def ensure_wanted_schema(cursor: Any) -> None:
    """Create the projection table + index. Idempotent."""
    cursor.execute(LIB2_WANTED_TRACKS_DDL)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_wanted_tracks_wanted "
        "ON lib2_wanted_tracks(profile_id, wanted)")
    # review 4 R4-B-6: "is this track wanted by anyone" (the browse prune,
    # once per artist) had no index on track_id alone; wanted rows only
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_wanted_tracks_track "
        "ON lib2_wanted_tracks(track_id) WHERE wanted = 1")


def _decide(trk_mon: Optional[int], trk_prov: Optional[str],
            alb_mon: Optional[int], alb_prov: Optional[str],
            art_mon: Optional[int], art_prov: Optional[str]) -> tuple:
    """Apply the documented priority to one track's rule set."""
    if trk_prov == "user_explicit":
        return bool(trk_mon), "track_explicit"
    if trk_prov == "wishlist_import":
        return bool(trk_mon), "track_rule:wishlist_import"
    if trk_prov in ("cascade", "new_release"):
        return bool(trk_mon), f"track_rule:{trk_prov}"
    if alb_mon is not None and alb_prov != "legacy_import":
        return bool(alb_mon), f"album_rule:{alb_prov}"
    if trk_prov == "file_import":
        return bool(trk_mon), "track_rule:file_import"
    if alb_mon is not None:
        return bool(alb_mon), f"album_rule:{alb_prov}"
    if art_mon is not None:
        return bool(art_mon), f"artist_rule:{art_prov}"
    if trk_prov == "legacy_import":
        return bool(trk_mon), "track_rule:legacy_import"
    return False, "default_unmonitored"


def recompute_wanted(conn: Any, *, profile_id: int = 1,
                     track_ids: Optional[List[int]] = None,
                     batch_size: int = 0,
                     on_batch: Optional[Callable[[int, int], None]] = None,
                     ) -> Dict[str, Any]:
    """Recompute the projection — fully, or scoped to ``track_ids``.

    Upserts one row per (profile, track); full runs also prune rows of
    deleted tracks. ``flag_mismatches`` counts tracks whose projected wanted
    state differs from the operative ``monitored`` flag — observability for
    the staged ADR-02 cutover, no flags are changed. ``projected`` counts
    every row CONSIDERED (the scope size), not rows actually written — the
    upsert's WHERE clause skips writing/touching ``updated_at`` for rows
    whose wanted/reason/profile/version didn't change, so use ``written``
    (== ``len(changed_track_ids)``) to gauge real write volume. Does not
    commit.

    iss32-M05 — a full recompute used to ``fetchall()`` the join over every
    track and then run one upsert per row, all inside the caller's single
    transaction. At 307,885 tracks that is a multi-minute write lock and a
    result set to match. Pass ``batch_size`` to walk the tracks by keyset
    instead; ``on_batch(done, total)`` then runs after each chunk so the
    caller can commit, checkpoint the WAL and report progress. The function
    still never commits by itself — whether a batch becomes durable is the
    caller's decision, because only the caller knows if it owns the
    transaction.
    """
    stats = {"projected": 0, "wanted": 0, "pruned": 0, "flag_mismatches": 0}
    changed_track_ids: List[int] = []
    scope_sql, scope_args = "", []
    batched = bool(batch_size) and track_ids is None
    if track_ids is not None:
        if not track_ids:
            return stats
        # A scoped call gets one bind variable per track, and its callers can
        # hand it a whole artist -- `POST /<entity>/<eid>/quality-profile` and
        # the monitor route both do. Past SQLite's 32,766-variable default that
        # is a hard 500, so a big artist could neither be given a quality
        # profile nor be monitored. Recurse over chunks instead; the scoped path
        # writes per track, so splitting it changes nothing but the statement
        # size, and the caller still owns the transaction.
        unique_ids = sorted({int(t) for t in track_ids})
        if len(unique_ids) > _IN_CHUNK:
            for start in range(0, len(unique_ids), _IN_CHUNK):
                part = recompute_wanted(
                    conn, profile_id=profile_id,
                    track_ids=unique_ids[start:start + _IN_CHUNK],
                )
                for key in ("projected", "wanted", "pruned", "flag_mismatches"):
                    stats[key] += int(part.get(key, 0))
                changed_track_ids.extend(part.get("changed_track_ids") or [])
            stats["changed_track_ids"] = changed_track_ids
            stats["written"] = len(changed_track_ids)
            return stats
        marks = ",".join("?" for _ in unique_ids)
        scope_sql = f" WHERE t.id IN ({marks})"
        scope_args = unique_ids
    else:
        # read the orphans first, then delete just those: a DELETE ... NOT IN
        # scan is the first write of the run, so it took the write lock for
        # the whole multi-second scan before anything else was decided
        orphans = [int(r[0]) for r in conn.execute(
            "SELECT track_id FROM lib2_wanted_tracks WHERE profile_id=? AND track_id "
            "NOT IN (SELECT id FROM lib2_tracks)", (int(profile_id),))]
        if orphans:
            cur = conn.execute(
                "DELETE FROM lib2_wanted_tracks WHERE profile_id=? AND track_id IN "
                "(SELECT value FROM json_each(?))",
                (int(profile_id), json.dumps(orphans)))
            stats["pruned"] = cur.rowcount
        if batched:
            scope_sql = " WHERE t.id > ? ORDER BY t.id LIMIT ?"

    # The effective-profile cascade columns (track/album/artist) are joined
    # in here so the projection resolves each track's profile from this one
    # query instead of a per-track effective_quality_profile() call — that
    # was an N+1 (a 3-table join + a default-profile lookup PER track) on a
    # full recompute of a large library (review Teil B, efficiency cluster).
    # The artist join is LEFT so a track whose album has a dangling
    # primary_artist_id falls through to the default profile rather than
    # crashing the whole projection (the old per-track resolver used an inner
    # join and would raise LookupError on such a row).
    projection_sql = (
        f"""SELECT t.id AS track_id, t.monitored AS flag,
                   t.quality_profile_id AS trk_prof,
                   COALESCE(t.quality_profile_explicit, 0) AS trk_prof_expl,
                   al.id AS album_id,
                   al.quality_profile_id AS alb_prof,
                   COALESCE(al.quality_profile_explicit, 0) AS alb_prof_expl,
                   al.primary_artist_id AS artist_id,
                   art.quality_profile_id AS art_prof,
                   COALESCE(art.quality_profile_explicit, 0) AS art_prof_expl,
                   tr.monitored AS trk_mon, tr.provenance AS trk_prov,
                   ab.monitored AS alb_mon, ab.provenance AS alb_prov,
                   aa.monitored AS art_mon, aa.provenance AS art_prov,
                   was.wanted AS was_wanted, was.reason AS was_reason,
                   was.effective_profile_id AS was_profile,
                   was.projection_version AS was_version
              FROM lib2_tracks t
              JOIN lib2_albums al ON al.id = t.album_id
              LEFT JOIN lib2_artists art ON art.id = al.primary_artist_id
              LEFT JOIN lib2_monitor_rules tr
                     ON tr.entity_type='track' AND tr.entity_id=t.id
                    AND tr.profile_id=?
              LEFT JOIN lib2_monitor_rules ab
                     ON ab.entity_type='album' AND ab.entity_id=al.id
                    AND ab.profile_id=?
              LEFT JOIN lib2_monitor_rules aa
                     ON aa.entity_type='artist'
                    AND aa.entity_id=al.primary_artist_id
                    AND aa.profile_id=?
              LEFT JOIN lib2_wanted_tracks was
                     ON was.track_id=t.id AND was.profile_id=?{scope_sql}""")

    from core.library2.profile_lookup import (
        default_quality_profile_id,
        resolve_profile_cascade,
    )
    default_profile_id = default_quality_profile_id(conn)

    def _project(rows: Any) -> None:
        # decided for the whole batch first, then only the rows that differ
        # are written: even an upsert that changes nothing takes the write
        # lock, and the first of 2,000 kept it through the other 1,999 (#2937)
        changed = []
        for r in rows:
            wanted, reason = _decide(r["trk_mon"], r["trk_prov"],
                                     r["alb_mon"], r["alb_prov"],
                                     r["art_mon"], r["art_prov"])
            # Same Track > Album > Artist > Global cascade the per-entity
            # effective_quality_profile uses (shared resolve_profile_cascade).
            effective_profile_id = resolve_profile_cascade(
                (
                    ("track", r["track_id"], r["trk_prof"], r["trk_prof_expl"]),
                    ("album", r["album_id"], r["alb_prof"], r["alb_prof_expl"]),
                    ("artist", r["artist_id"], r["art_prof"], r["art_prof_expl"]),
                ),
                default_profile_id,
            )["id"]
            stats["projected"] += 1
            if wanted:
                stats["wanted"] += 1
            if wanted != bool(r["flag"]):
                stats["flag_mismatches"] += 1
            now = (1 if wanted else 0, reason, effective_profile_id, PROJECTION_VERSION)
            if now != (r["was_wanted"], r["was_reason"], r["was_profile"], r["was_version"]):
                changed.append((r["track_id"], now))
        for track_id, now in changed:
            # The WHERE on the upsert skips the write (and its updated_at bump)
            # when nothing changed — a full hourly recompute otherwise re-writes
            # every unchanged row, churning indexes for no reason (review Teil B).
            cur = conn.execute(
                """INSERT INTO lib2_wanted_tracks(
                       profile_id, track_id, wanted, reason,
                       effective_profile_id, projection_version)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(profile_id, track_id) DO UPDATE SET
                       wanted=excluded.wanted,
                       reason=excluded.reason,
                       effective_profile_id=excluded.effective_profile_id,
                       projection_version=excluded.projection_version,
                       updated_at=CURRENT_TIMESTAMP
                   WHERE lib2_wanted_tracks.wanted IS NOT excluded.wanted
                      OR lib2_wanted_tracks.reason IS NOT excluded.reason
                      OR lib2_wanted_tracks.effective_profile_id
                         IS NOT excluded.effective_profile_id
                      OR lib2_wanted_tracks.projection_version
                         IS NOT excluded.projection_version""",
                (int(profile_id), track_id, *now))
            # rowcount is 0 when the upsert's WHERE found nothing to change (a
            # genuine no-op row) — callers (e.g. the wishlist reconcile) use this
            # to re-mirror a track whose wanted/profile state just changed even
            # when it's already wishlisted, without re-touching every unchanged
            # row (review Teil B's original efficiency goal).
            if cur.rowcount:
                changed_track_ids.append(int(track_id))

    base_args = (int(profile_id),) * 4
    if batched:
        total = int(conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0])
        after_id = 0
        while True:
            rows = conn.execute(
                projection_sql, (*base_args, after_id, int(batch_size))).fetchall()
            if not rows:
                break
            # The scope clause orders by t.id, so the last row is the high
            # watermark this chunk consumed.
            after_id = int(rows[-1]["track_id"])
            _project(rows)
            if on_batch is not None:
                on_batch(stats["projected"], total)
    else:
        _project(conn.execute(projection_sql, (*base_args, *scope_args)).fetchall())

    if stats["flag_mismatches"]:
        logger.info("Wanted projection: %d of %d tracks diverge from their "
                    "monitored flag (profile %s)", stats["flag_mismatches"],
                    stats["projected"], profile_id)
    stats["changed_track_ids"] = changed_track_ids
    stats["written"] = len(changed_track_ids)
    return stats


def entity_track_ids(conn: Any, entity: str, entity_id: int) -> List[int]:
    """All lib2 track ids belonging to one artist/album/track.

    Artists scope through every PRIMARY-artist chain in the alias group — the
    same scope presented by artist detail; featured credits don't inherit rules.
    """
    if entity in ("track", "tracks"):
        return [int(entity_id)]
    if entity in ("album", "albums"):
        return [r[0] for r in conn.execute(
            "SELECT id FROM lib2_tracks WHERE album_id=?", (int(entity_id),))]
    if entity in ("artist", "artists"):
        from core.library2.artist_aliases import resolve_alias_group

        artist_ids = resolve_alias_group(conn, entity_id)
        marks = ",".join("?" for _ in artist_ids)
        return [r[0] for r in conn.execute(
            """SELECT t.id FROM lib2_tracks t
               JOIN lib2_albums al ON al.id = t.album_id
              WHERE al.primary_artist_id IN (""" + marks + ")", artist_ids)]
    return []


def recompute_wanted_for_entity(conn: Any, entity: str, entity_id: int,
                                *, profile_id: int = 1) -> Dict[str, int]:
    """Scoped recompute after a monitor mutation on one entity."""
    return recompute_wanted(
        conn, profile_id=profile_id, track_ids=entity_track_ids(conn, entity, entity_id))


def wanted_track_ids(conn: Any, *, profile_id: int = 1) -> List[int]:
    """Track ids the projection currently marks wanted (fast indexed read)."""
    return [r[0] for r in conn.execute(
        "SELECT track_id FROM lib2_wanted_tracks WHERE profile_id=? AND wanted=1",
        (int(profile_id),))]


def track_wanted_states(
    conn: Any, track_ids: List[int], *, profile_id: int = 1
) -> Dict[int, bool]:
    """Current authoritative states for existing tracks.

    Mirror/acquisition consumers must not silently fall back to compatibility
    flags when a projection row is missing or stale.
    """
    normalized = sorted({int(track_id) for track_id in track_ids})
    if not normalized:
        return {}
    rows = []
    for start in range(0, len(normalized), _IN_CHUNK):   # PERF-07, see _IN_CHUNK
        chunk = normalized[start:start + _IN_CHUNK]
        marks = ",".join("?" for _ in chunk)
        rows.extend(conn.execute(
            f"""SELECT t.id, w.wanted, w.projection_version
                  FROM lib2_tracks t
                  LEFT JOIN lib2_wanted_tracks w
                         ON w.track_id=t.id AND w.profile_id=?
                 WHERE t.id IN ({marks})""",
            (int(profile_id), *chunk),
        ).fetchall())
    found = {int(row["id"]): row for row in rows}
    incomplete = [
        track_id for track_id, row in found.items()
        if row["wanted"] is None
        or row["projection_version"] != PROJECTION_VERSION
    ]
    if incomplete:
        raise RuntimeError(
            "wanted projection missing or stale for tracks: "
            + ",".join(str(track_id) for track_id in incomplete[:20])
        )
    return {track_id: bool(row["wanted"]) for track_id, row in found.items()}


def track_is_wanted(conn: Any, track_id: int, *, profile_id: int = 1) -> bool:
    return track_wanted_states(
        conn, [int(track_id)], profile_id=profile_id
    )[int(track_id)]


def wanted_projection_status(conn: Any, *, profile_id: int = 1) -> Dict[str, Any]:
    """Read-only completeness/drift metrics for the staged consumer cutover."""
    profile_id = int(profile_id)
    # one pass over every track (~1.3 s on 310k). everything it reads (the
    # tracks, their monitored flag, the wanted rows) bumps the member counter,
    # so the answer is kept until it moves (review 5 perf)
    from core.library2.member_version import cached
    kept = cached(conn, ("wanted_projection_status", profile_id, PROJECTION_VERSION),
                  lambda c: _projection_status(c, profile_id))
    return dict(kept) if kept is not None else _projection_status(conn, profile_id)


def _projection_status(conn: Any, profile_id: int) -> Dict[str, Any]:
    row = conn.execute(
        """SELECT COUNT(*) AS tracks,
                  SUM(CASE WHEN w.track_id IS NULL THEN 1 ELSE 0 END) AS missing,
                  SUM(CASE WHEN w.track_id IS NOT NULL
                                AND w.projection_version<>? THEN 1 ELSE 0 END) AS stale,
                  SUM(CASE WHEN w.wanted=1 THEN 1 ELSE 0 END) AS wanted,
                  SUM(CASE WHEN w.track_id IS NOT NULL
                                AND w.projection_version=?
                                AND w.wanted<>t.monitored THEN 1 ELSE 0 END)
                      AS flag_mismatches
             FROM lib2_tracks t
             LEFT JOIN lib2_wanted_tracks w
                    ON w.track_id=t.id AND w.profile_id=?""",
        (PROJECTION_VERSION, PROJECTION_VERSION, profile_id),
    ).fetchone()
    values = {
        "profile_id": profile_id,
        "projection_version": PROJECTION_VERSION,
        "tracks": int(row["tracks"] or 0),
        "wanted": int(row["wanted"] or 0),
        "missing": int(row["missing"] or 0),
        "stale": int(row["stale"] or 0),
        "flag_mismatches": int(row["flag_mismatches"] or 0),
    }
    # Flag mismatches are observable migration drift, but can be intentional:
    # parent rules are exactly what the old per-track flag failed to express.
    values["consumer_ready"] = values["missing"] == 0 and values["stale"] == 0
    return values


def ensure_wanted_projection(cursor: Any, *, batch_size: int = 0,
                             on_batch: Optional[Callable[[int, int], None]] = None,
                             ) -> Optional[Dict[str, Any]]:
    """Convergence hook: rebuild the projection when it is
    empty-but-should-not-be or was built by an older priority version.
    Otherwise just prune rows of deleted tracks (cheap).

    iss32-M03: the rebuild branch is the expensive one and the one that fires
    on exactly the install that can least afford it — an interrupted migration
    leaves ``lib2_wanted_tracks`` empty while ``lib2_tracks`` is full, so the
    next start recomputes the entire library. ``batch_size``/``on_batch`` hand
    that cost to the background runner. The table DDL now lives in
    :func:`ensure_wanted_schema`, which the schema step still calls directly.
    """
    ensure_wanted_schema(cursor)
    row = cursor.execute(
        "SELECT COUNT(*), COALESCE(MIN(projection_version), 0) "
        "FROM lib2_wanted_tracks").fetchone()
    have_rows, min_version = int(row[0]), int(row[1])
    tracks_exist = cursor.execute(
        "SELECT 1 FROM lib2_tracks LIMIT 1").fetchone() is not None
    if tracks_exist and (have_rows == 0 or min_version < PROJECTION_VERSION):
        stats = recompute_wanted(cursor, batch_size=batch_size, on_batch=on_batch)
        logger.info("Wanted projection rebuilt: %s", stats)
        return stats
    # read the orphans first, then delete just those, as recompute_wanted
    # does: the DELETE ... NOT IN held the write lock for its whole scan
    # (about 1 s at 300k, every start) while deleting nothing (review 5
    # R5-G-4 / R5-X2-1)
    orphans = [int(r[0]) for r in cursor.execute(
        "SELECT rowid FROM lib2_wanted_tracks WHERE track_id NOT IN "
        "(SELECT id FROM lib2_tracks)").fetchall()]
    for i in range(0, len(orphans), 500):
        cursor.execute(
            "DELETE FROM lib2_wanted_tracks WHERE rowid IN "
            "(SELECT value FROM json_each(?))", (json.dumps(orphans[i:i + 500]),))
    return None


__all__ = [
    "PROJECTION_VERSION",
    "entity_track_ids",
    "ensure_wanted_projection",
    "ensure_wanted_schema",
    "recompute_wanted",
    "recompute_wanted_for_entity",
    "track_is_wanted",
    "track_wanted_states",
    "wanted_projection_status",
    "wanted_track_ids",
]
