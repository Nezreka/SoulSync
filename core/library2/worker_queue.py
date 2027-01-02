"""Batch selection for enrichment workers, from lib2 (docs §32.3.1 stage 2).

All sixteen workers pick their next item by the same rules: unattempted artists,
then albums, then tracks, then failures whose retry window has expired, with an
optional pinned entity type served first (Manage Enrichment Workers). Legacy drove
that from ``<service>_match_status`` / ``<service>_last_attempted``; this drives it
from :mod:`core.library2.provider_attempts`.

Written once here rather than sixteen times, and it returns the exact dict shape
the workers already consume, so the change inside each one stays small.

Both ``not_found`` and per-item ``error`` outcomes are retried after the configured
window. Source-wide outages are handled before an attempt is recorded and use the
workers' own backoff, so they cannot turn into a tight catalogue-wide retry loop.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Mapping, Optional

from core.library2.provider_attempts import DEFAULT_RETRY_AFTER_DAYS, due_sql, on_attempt
from core.library2.sql_util import ANY_OWNER, owned_sql
from core.library2.artist_credit_gate import worker_credit_ready_sql

ENTITY_ORDER = ("artist", "album", "track")

# name/title plus the artist name the provider query needs, per entity type.
def _provider_id_sql(alias: str, service: str) -> str:
    """The stored id for one service, column or JSON, as a SQL expression.

    ``json_extract`` rather than a LIKE: an id is a value, and matching it as a
    substring of the whole object would collide across services.
    """
    if service in ("spotify", "musicbrainz"):
        column = f"{alias}.{service}_id" if service == "spotify" else f"{alias}.musicbrainz_id"
        return (f"COALESCE(NULLIF({column},''), "
                f"json_extract({alias}.external_ids, '$.{service}'))")
    return f"json_extract({alias}.external_ids, '$.{service}')"


_SOURCES: Dict[str, str] = {
    "artist": "SELECT e.id AS id, e.name AS name, NULL AS artist_name FROM lib2_artists e",
    "album": """
        SELECT e.id AS id, e.title AS name, ar.name AS artist_name
          FROM lib2_albums e
          JOIN lib2_artists ar ON ar.id = e.primary_artist_id
    """,
    # lib2 has no tracks.artist_id the way legacy did
    "track": """
        SELECT e.id AS id, e.title AS name, ar.name AS artist_name
          FROM lib2_tracks e
          JOIN lib2_albums al ON al.id = e.album_id
          JOIN lib2_artists ar ON ar.id = al.primary_artist_id
    """,
}
_TABLES = {"artist": "lib2_artists", "album": "lib2_albums", "track": "lib2_tracks"}
_RETRYABLE = ("not_found", "error")
_STATUSES = frozenset({"matched", "not_found", "error", "skipped"})

# Similar Artists can source only these four provider namespaces.
_HAS_PROVIDER_ID = (
    "COALESCE(e.spotify_id,'') <> '' OR COALESCE(e.musicbrainz_id,'') <> '' "
    "OR COALESCE(json_extract(e.external_ids,'$.spotify'),'') <> '' "
    "OR COALESCE(json_extract(e.external_ids,'$.itunes'),'') <> '' "
    "OR COALESCE(json_extract(e.external_ids,'$.deezer'),'') <> '' "
    "OR COALESCE(json_extract(e.external_ids,'$.musicbrainz'),'') <> ''"
)


def _retryable_sql(retry_statuses: tuple) -> str:
    """Whitelisted against the ledger's own status vocabulary, because it is
    interpolated rather than bound — SQLite cannot parameterize an IN list."""
    wanted = [str(status).strip().lower() for status in retry_statuses]
    unknown = [status for status in wanted if status not in _STATUSES]
    if unknown:
        raise ValueError(f"Unknown attempt status(es): {sorted(unknown)}")
    return ", ".join(f"'{status}'" for status in wanted) or "''"


_PHASES = ("new", "retry")


def _due(retry_statuses: tuple) -> str:
    """when a failed attempt is due again. the plain bound comes first: the due
    index seeks on it, an error's own wait (``due_sql``) only narrows it"""
    if "error" not in [str(status).strip().lower() for status in retry_statuses]:
        return "a.last_attempted_at <= datetime('now', :window)"
    return f"a.last_attempted_at <= datetime('now', :soonest) AND {due_sql('a', ':days')}"


def _unlocked(entity_type: str, alias: str) -> str:
    """#2046: a reviewed and locked album or artist is not enrichment's to
    look at. left out of the queue, the counts and the progress bar alike, so
    a worker neither asks a provider about it nor waits on it forever."""
    from core.library2.locks import unlocked_sql
    return unlocked_sql(entity_type, alias, "metadata")


def _pending_sql(entity_type: str, retry_statuses: tuple = _RETRYABLE,
                 require_provider_id: bool = False,
                 service: str = "spotify", phase: str = "new") -> str:
    """One of the queue's two disjoint halves: never attempted, or due again.

    Deliberately two queries. Ordering both together needs
    ``ORDER BY last_attempted_at IS NOT NULL, ...`` over a LEFT JOIN, which no
    index can serve — so SQLite built a temp b-tree over every artist/album/track
    row before taking the one row a worker asked for, three times per tick.
    Apart, each half stops early like legacy did: ``new`` walks entity ids,
    ``retry`` is driven by ``idx_lib2_provider_attempts_due``. Priority between
    them stays the caller's, which asks for ``new`` first.
    """
    universe = f"AND ({_HAS_PROVIDER_ID})" if require_provider_id else ""
    # The library the user owns, which is all legacy's tables could ever hold.
    # v2 keeps a watched artist's discography and the wishlist in the same
    # tables, and without this every worker enriched those too — work legacy
    # never did, re-asked every retry window, and counted into the denominator.
    owned = (f"AND {owned_sql(entity_type, 'e', scope=ANY_OWNER)} "
             f"AND {worker_credit_ready_sql(entity_type)} "
             f"AND {_unlocked(entity_type, 'e')}")
    if phase == "new":
        # CROSS JOIN pins the walk to the entity table, in id order. Left to
        # itself the planner started a track walk from the albums' artist
        # index and then sorted every unattempted track to hand back one, so
        # the half that is meant to stop at its first row never did.
        source = _SOURCES[entity_type].replace(" JOIN ", " CROSS JOIN ")
        return f"""
            {source}
             WHERE NOT EXISTS (SELECT 1 FROM lib2_provider_attempts a
                                WHERE a.entity_type = :entity
                                  AND a.entity_id = e.id
                                  AND a.service = :service)
               {owned}
               {universe}
             ORDER BY e.id
        """
    # Driven from the due index (CROSS JOIN pins the order): the planner
    # otherwise walked every album/artist to find the few failed attempts.
    source = _SOURCES[entity_type].replace(
        "FROM lib2_", "FROM lib2_provider_attempts a CROSS JOIN lib2_", 1).replace(
        "SELECT e.id AS id", "SELECT a.last_attempted_at AS due_at, e.id AS id", 1)
    return f"""
        {source}
         WHERE a.entity_type = :entity AND a.entity_id = e.id
           AND a.service = :service
           AND a.status IN ({_retryable_sql(retry_statuses)})
           AND {_due(retry_statuses)}
           {owned}
           {universe}
         ORDER BY a.last_attempted_at, e.id
    """


#: An exhausted "never attempted" half answers None by walking every entity
#: (0.5 s per worker tick on 400k tracks). Remember that it was empty while
#: nothing that could change the answer moved: the attempt count (a reset or a
#: retry deletes rows) and the newest entity id. The TTL covers an existing row
#: becoming owned, which neither number shows.
_NEW_IDLE: Dict[tuple, tuple] = {}
_NEW_IDLE_TTL = 600.0
_NEW_IDLE_RECHECK = 30.0


def invalidate_pending_cache():
    """Identity preparation can release existing rows without inserting one."""
    _NEW_IDLE.clear()
    _NEW_CURSOR.clear()
    # the released rows change the totals: recount them at the next read, but
    # never sooner than PROGRESS_SNAPSHOT_TTL after the last pass
    with _progress_lock:
        for snap in _progress_snapshots.values():
            snap["dirty"] = True


def _new_fingerprint(conn, entity_type: str, service: str) -> tuple:
    return (
        conn.execute("SELECT COUNT(*) FROM lib2_provider_attempts "
                     "WHERE entity_type=? AND service=?", (entity_type, service)).fetchone()[0],
        conn.execute(f"SELECT MAX(id) FROM {_TABLES[entity_type]}").fetchone()[0],
    )


def _params(entity_type: str, service: str, retry_after_days: int) -> Dict[str, Any]:
    days = max(0, int(retry_after_days))
    return {"entity": entity_type, "service": str(service).strip().lower(), "days": days,
            "window": f"-{days} days", "soonest": f"-{min(2, 24 * days)} hours"}


#: Where the "never attempted" walk got to, per (database, service, type).
#: The walk is in id order, so every id below the cursor was attempted the
#: last time round; starting from 0 each fetch re-walked all of them (~1s a
#: fetch on 311k tracks once most were done). Reaching the end starts once
#: more from 0, so an older row that only just became owned is still found.
_NEW_CURSOR: Dict[tuple, int] = {}


def _fetch(conn, entity_type: str, service: str, retry_after_days: int,
           retry_statuses: tuple = _RETRYABLE,
           require_provider_id: bool = False,
           phase: str = "new", after: int = 0) -> Optional[Any]:
    key = str(service).strip().lower()
    sql = _pending_sql(entity_type, retry_statuses, require_provider_id, key, phase)
    params = _params(entity_type, key, retry_after_days)
    if phase == "new" and after:
        sql = sql.replace("ORDER BY e.id", "AND e.id >= :after ORDER BY e.id", 1)
        params["after"] = int(after)
    if phase == "retry" and len(set(retry_statuses)) > 1:
        # One status at a time. The due index is in age order within a status,
        # so each of these stops at its first owned row; asked for together,
        # the two statuses' rows had to be gathered and sorted first, every due
        # row with its owned check, to hand back one (a month after a first
        # pass that is a few hundred thousand rows per worker tick).
        oldest = None
        for status in dict.fromkeys(retry_statuses):
            row = conn.execute(
                _pending_sql(entity_type, (status,), require_provider_id, key, phase)
                + " LIMIT 1", params).fetchone()
            if row is not None and (oldest is None or (row["due_at"], row["id"])
                                    < (oldest["due_at"], oldest["id"])):
                oldest = row
        return oldest
    return conn.execute(sql + " LIMIT 1", params).fetchone()


def next_pending(
    conn, service: str, *,
    retry_after_days: int = DEFAULT_RETRY_AFTER_DAYS,
    pinned: Optional[str] = None,
    type_overrides: Optional[Mapping[str, str]] = None,
    entity_types: tuple = ENTITY_ORDER,
    retry_statuses: tuple = _RETRYABLE,
    require_provider_id: bool = False,
) -> Optional[Dict[str, Any]]:
    """The next item this provider should look at, or None when nothing is due.

    ``pinned`` puts one entity type at the front and then falls through to the
    normal order once it is exhausted — unset or exhausted behaves exactly like
    the default artist→album→track chain.

    ``retry_statuses`` defaults to both retryable terminal states. A definitive
    miss is ``not_found`` and provider/network/write failures are ``error``;
    freezing either forever would regress the legacy workers' retry contract.
    Callers may narrow the tuple for a provider with different semantics.
    ``require_provider_id`` narrows the universe to entities already
    matched to a metadata source, for work that is keyed by that id and has
    nothing to do without one.
    """
    overrides = dict(type_overrides or {})
    order = list(entity_types)
    if pinned in order:
        order.remove(pinned)
        order.insert(0, pinned)
    # Phase outside, entity type inside. Legacy ran priorities 1-3 (unattempted
    # artists, albums, tracks) before 4-6 (their expired retries), so a freshly
    # imported album was never queued behind a backlog of artist retries. Asking
    # per entity type instead inverted that; only the loop nesting says so.
    key = str(service).strip().lower()
    for phase in _PHASES:
        for entity_type in order:
            memo = fingerprint = None
            db_file = conn.execute("PRAGMA database_list").fetchone()[2] if phase == "new" else ""
            if db_file:  # in-memory databases share no identity to memoise on
                memo = (db_file, key, entity_type, require_provider_id)
                seen = _NEW_IDLE.get(memo)
                age = time.monotonic() - seen[1] if seen else None
                if age is not None and age < _NEW_IDLE_RECHECK:
                    continue
                fingerprint = _new_fingerprint(conn, entity_type, key)
                if age is not None and age < _NEW_IDLE_TTL and seen[0] == fingerprint:
                    continue
            after = _NEW_CURSOR.get(memo, 0) if memo else 0
            row = _fetch(conn, entity_type, service, retry_after_days,
                         retry_statuses, require_provider_id, phase, after)
            if row is None and after:
                # the end of the walk: once more from the start
                row = _fetch(conn, entity_type, service, retry_after_days,
                             retry_statuses, require_provider_id, phase, 0)
            if memo:
                # inclusive: an item the worker didn't get to is offered again
                _NEW_CURSOR[memo] = int(row["id"]) if row is not None else 0
            if row is None:
                if memo:
                    _NEW_IDLE[memo] = (fingerprint, time.monotonic())
                continue
            item: Dict[str, Any] = {
                "type": overrides.get(entity_type, entity_type),
                "id": int(row["id"]),
                "name": row["name"],
            }
            if row["artist_name"] is not None:
                item["artist"] = row["artist_name"]
            return item
    return None


# a worker's pending count, kept per library and service. the status loop asks
# a RUNNING worker for fresh stats every 2s, and right after a start nearly
# every enrichment worker is running: that was several COUNT(*) passes over the
# catalogue per worker per tick, 1-15s each on a 313k-track library (Nov 3
# 2026). the number is only shown, so 30s old is fine
PENDING_COUNT_TTL = 30.0
_pending_lock = threading.Lock()
_pending_cache: Dict[tuple, tuple] = {}  # key -> (monotonic time, count)


def pending_count(conn, service: str, *,
                  retry_after_days: int = DEFAULT_RETRY_AFTER_DAYS,
                  entity_types: tuple = ENTITY_ORDER,
                  retry_statuses: tuple = _RETRYABLE,
                  require_provider_id: bool = False) -> int:
    """How many items still need this provider looked at (up to
    ``PENDING_COUNT_TTL`` old)."""
    if PENDING_COUNT_TTL <= 0:  # the test suite: always exact
        return _pending_count(conn, service, retry_after_days=retry_after_days,
                              entity_types=entity_types, retry_statuses=retry_statuses,
                              require_provider_id=require_provider_id)
    if not require_provider_id and PROGRESS_SNAPSHOT_TTL > 0:
        shared = _pending_from_snapshot(conn, service, retry_after_days,
                                        entity_types, retry_statuses)
        if shared is not None:
            return shared
    key = (_db_file(conn), str(service).strip().lower(), int(retry_after_days),
           tuple(entity_types), tuple(retry_statuses), bool(require_provider_id))
    now = time.monotonic()
    with _pending_lock:
        hit = _pending_cache.get(key)
    if hit is not None and now - hit[0] < PENDING_COUNT_TTL:
        return hit[1]
    total = _pending_count(conn, service, retry_after_days=retry_after_days,
                           entity_types=entity_types, retry_statuses=retry_statuses,
                           require_provider_id=require_provider_id)
    if not key[0].startswith("conn:"):
        with _pending_lock:
            _pending_cache[key] = (time.monotonic(), total)
    return total


def _pending_count(conn, service: str, *, retry_after_days: int,
                   entity_types: tuple, retry_statuses: tuple,
                   require_provider_id: bool) -> int:
    total = 0
    key = str(service).strip().lower()
    for entity_type in entity_types:
        params = _params(entity_type, key, retry_after_days)
        for phase in _PHASES:
            total += int(conn.execute(
                "SELECT COUNT(*) FROM ("
                + _pending_sql(entity_type, retry_statuses, require_provider_id,
                               key, phase) + ")", params).fetchone()[0])
    return total


def status_counts(conn, service: str, entity_type: str, *,
                  require_provider_id: bool = False) -> Dict[str, int]:
    """Persistent tallies over one entity type: each outcome, plus never-attempted.

    ``total`` counts the same population the queue picks from, so the two agree —
    a tally over a wider universe than the selection would show a percentage that
    never reaches 100. That is why the ownership predicate is not optional here
    (L2-016): v2 keeps discography, wishlist and provider-only rows in the same
    tables, and counting those reported pending work ``next_pending`` can never
    hand out, so the bar sat below 100% forever.
    """
    predicates = [owned_sql(entity_type, "e", scope=ANY_OWNER), worker_credit_ready_sql(entity_type)]
    if require_provider_id:
        predicates.append(f"({_HAS_PROVIDER_ID})")
    universe = "WHERE " + " AND ".join(predicates)
    row = conn.execute(
        f"""
        SELECT
            SUM(CASE WHEN a.status='matched'   THEN 1 ELSE 0 END) AS matched,
            SUM(CASE WHEN a.status='not_found' THEN 1 ELSE 0 END) AS not_found,
            SUM(CASE WHEN a.status='error'     THEN 1 ELSE 0 END) AS error,
            SUM(CASE WHEN a.entity_id IS NULL  THEN 1 ELSE 0 END) AS pending,
            COUNT(*) AS total
          FROM (SELECT e.id, e.spotify_id, e.musicbrainz_id, e.external_ids
                  FROM {_TABLES[entity_type]} e {universe}) e
          LEFT JOIN lib2_provider_attempts a
                 ON a.entity_type=:entity AND a.entity_id=e.id AND a.service=:service
        """,
        {"entity": entity_type, "service": str(service).strip().lower()},
    ).fetchone()
    return {key: int(row[key] or 0)
            for key in ("matched", "not_found", "error", "pending", "total")}


# every service's progress, computed together and kept: per service the two
# counts below cost ~14s on a 311k-track library (the owned check per row), and
# the status page asks for all 15 services at once while the status loop asks
# again every few seconds. one pass for all services is ~30s, so it runs in the
# background and readers get the last snapshot (Oct 31 2026)
PROGRESS_SNAPSHOT_TTL = 300.0
_progress_lock = threading.Lock()
_progress_snapshots: Dict[str, Dict[str, Any]] = {}  # db file -> {"at", "data", "refreshing"}
# the first compute per library, while it runs: at start every status call
# found no snapshot and ran the whole ~30s pass itself, all at once
_progress_first: Dict[str, threading.Event] = {}


def _db_file(conn) -> str:
    try:
        for row in conn.execute("PRAGMA database_list"):
            if row[1] == "main":
                return str(row[2] or "")
    except Exception:  # noqa: BLE001, S110 - an unknown file just isn't shared
        pass
    return f"conn:{id(conn)}"


# retry windows (days) the snapshot counts due failures for. a worker asking
# with another window is counted the old way once and added for the next pass
_snapshot_windows: set = {int(DEFAULT_RETRY_AFTER_DAYS)}
_MAX_SNAPSHOT_WINDOWS = 6
# the attempts table's own primary key index: (entity_type, entity_id, service)
_ATTEMPTS_PK = "sqlite_autoindex_lib2_provider_attempts_1"


def _compute_progress(conn) -> Dict[str, Dict[str, Any]]:
    """{entity_type: {"total": n, "processed": {service: n}, ...}} for every service.

    Both halves are scoped to the OWNED library, matching the universe the
    queue actually works on (`_pending_sql`). Counting every row in the table
    meant a library with any discography or wishlist rows had a denominator
    the worker would never reach, so the bar could not hit 100% however long
    it ran.

    One pass answers every service (Nov 13 2026). The owned check per row is
    the cost, and it was paid per service: each running worker's pending
    count was six catalogue passes of its own, 25s a service on a 319k-track
    library, asked again every 30s by the status loop for as long as a tab
    was open (86% of a core, measured). Here the owned ids are written down
    once per entity type and every service is counted against them, so the
    same pass also carries what `pending_count` needs: per service and status,
    how many attempts and how many are past each retry window."""
    if getattr(conn, "in_transaction", False):
        # the fast pass keeps its ids in temp tables and commits when done;
        # never on a connection that carries someone's open work
        return _compute_progress_plain(conn)
    try:
        return _compute_progress_fast(conn)
    except Exception:  # noqa: BLE001 - an odd schema or no temp space: the plain pass
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001, S110 - nothing open to roll back
            pass
        return _compute_progress_plain(conn)


def _compute_progress_plain(conn) -> Dict[str, Dict[str, Any]]:
    """The same totals with no temp tables; no per-status detail, so pending
    counts fall back to their own queries."""
    out: Dict[str, Dict[str, Any]] = {}
    for entity_type in ENTITY_ORDER:
        table = _TABLES[entity_type]
        owned = (f"{owned_sql(entity_type, 'e', scope=ANY_OWNER)} "
                 f"AND {worker_credit_ready_sql(entity_type)} "
                 f"AND {_unlocked(entity_type, 'e')}")
        total = conn.execute(f"SELECT COUNT(*) FROM {table} e WHERE {owned}").fetchone()[0]
        processed = {
            str(row[0]).strip().lower(): int(row[1] or 0)
            for row in conn.execute(
                f"SELECT a.service, COUNT(*) FROM lib2_provider_attempts a "
                f"WHERE a.entity_type=? AND a.entity_id IN "
                f"(SELECT e.id FROM {table} e WHERE {owned}) GROUP BY a.service",
                (entity_type,))
        }
        out[entity_type] = {"total": int(total or 0), "processed": processed}
    return out


# worker_credit_ready_sql, with the unresolved artists looked up once and not
# once per album and track (thirty LIKEs and eleven json reads each time)
_READY_FROM_TEMP = {
    "artist": "NOT EXISTS (SELECT 1 FROM temp.lib2_q_unresolved u WHERE u.id = e.id)",
    "album": ("NOT EXISTS (SELECT 1 FROM temp.lib2_q_unresolved u "
              "WHERE u.id = e.primary_artist_id)"),
    # Walk only the unresolved artists' albums, once. A correlated
    # NOT EXISTS looked up the parent album for every track in the library.
    "track": ("(e.album_id IS NULL OR e.album_id NOT IN (SELECT al.id "
              "FROM temp.lib2_q_unresolved u CROSS JOIN lib2_albums al "
              "ON al.primary_artist_id = u.id))"),
}


def _attempt_rows(conn, entity_type: str, windows: tuple, source: str, where: str):
    due = "".join(
        f", SUM(CASE WHEN a.last_attempted_at <= datetime('now', '-{int(days)} days') "
        f"THEN 1 ELSE 0 END)" for days in windows)
    return conn.execute(
        f"SELECT a.service, a.status, COUNT(*){due} FROM {source} "
        f"WHERE a.entity_type = :entity {where} GROUP BY a.service, a.status",
        {"entity": entity_type}).fetchall()


def _errors_due(conn, entity_type: str, service: str, windows: tuple, ids: str) -> list:
    """per retry window, how many of our failed asks may be made again. apart
    from the count above because an error's wait goes by its attempts, which the
    due index doesn't carry: only the errors are read from the table. the + keeps
    the walk on that index"""
    cells = ", ".join(f"SUM(CASE WHEN {due_sql('a', str(int(days)))} THEN 1 ELSE 0 END)" for days in windows)
    row = conn.execute(
        f"SELECT {cells} FROM lib2_provider_attempts a WHERE a.entity_type = ? AND a.service = ? "
        f"AND a.status = 'error' AND +a.entity_id IN (SELECT id FROM {ids})",
        (entity_type, service)).fetchone()
    return [int(value or 0) for value in row]


def _end_read(conn) -> None:
    """close the transaction a temp-table write opened (and its snapshot)"""
    try:
        if getattr(conn, "in_transaction", False):
            conn.commit()
    except Exception:  # noqa: BLE001, S110 - the next statement opens a new one anyway
        pass


def _compute_progress_fast(conn) -> Dict[str, Dict[str, Any]]:
    from core.library2.artist_credit_gate import held_from_workers_sql
    from core.library2.locks import unlocked_sql

    windows = tuple(sorted(_snapshot_windows))
    out: Dict[str, Dict[str, Any]] = {}
    temp_tables = ["lib2_q_unresolved"] + [f"lib2_q_{entity}" for entity in ENTITY_ORDER]
    try:
        for name in temp_tables:
            conn.execute(f"DROP TABLE IF EXISTS temp.{name}")
            conn.execute(f"CREATE TEMP TABLE {name}(id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO temp.lib2_q_unresolved "
                     f"SELECT a.id FROM lib2_artists a WHERE {held_from_workers_sql('a')}")
        # nearly always empty once identity preparation has run: then nothing is
        # held, and the track pass skips an album read per track (312k on a
        # 363k-track library) that could only ever answer "not held"
        held_any = conn.execute(
            "SELECT 1 FROM temp.lib2_q_unresolved LIMIT 1").fetchone() is not None
        # end the read after every step: the temp tables stay (they belong to
        # the connection), and a pass kept as one transaction held its read
        # snapshot for up to 20 minutes on a busy library, so no checkpoint
        # could run past it and the WAL grew past a gigabyte
        _end_read(conn)
        for entity_type in ENTITY_ORDER:
            table = _TABLES[entity_type]
            ids = f"temp.lib2_q_{entity_type}"
            ready = f"AND {_READY_FROM_TEMP[entity_type]} " if held_any else ""
            conn.execute(
                f"INSERT INTO {ids} SELECT e.id FROM {table} e "
                f"WHERE {owned_sql(entity_type, 'e', scope=ANY_OWNER)} "
                f"{ready}AND {unlocked_sql(entity_type, 'e', 'metadata', bulk=True)}")
            _end_read(conn)
            total = int(conn.execute(f"SELECT COUNT(*) FROM {ids}").fetchone()[0] or 0)
            # only picks the cheaper way to count below, both give the same
            # numbers: the highest id is one index seek where COUNT(*) walked a
            # whole index (1.9s on 363k tracks, every pass)
            rows_in_table = int(conn.execute(
                f"SELECT MAX(id) FROM {table}").fetchone()[0] or 0)
            tally: Dict[tuple, list] = {}

            def add(rows, sign, tally=tally):
                for row in rows:
                    key = (str(row[0]).strip().lower(), str(row[1]).strip().lower())
                    have = tally.setdefault(key, [0] * (len(row) - 2))
                    for index, value in enumerate(row[2:]):
                        have[index] += sign * int(value or 0)

            if total * 2 >= rows_in_table:
                # most rows are owned: count every attempt off the due index
                # (no table reads), then take away the few that are not ours.
                # the primary key index names the entity, so only those few
                # are read from the table
                add(_attempt_rows(conn, entity_type, windows,
                                  "lib2_provider_attempts a", ""), 1)
                outside = f"AND a.entity_id NOT IN (SELECT id FROM {ids})"
                try:
                    rows = _attempt_rows(
                        conn, entity_type, windows,
                        f"lib2_provider_attempts a INDEXED BY {_ATTEMPTS_PK}", outside)
                except Exception:  # noqa: BLE001 - no such index name: let the planner pick
                    rows = _attempt_rows(conn, entity_type, windows,
                                         "lib2_provider_attempts a", outside)
                add(rows, -1)
            else:
                # most rows are a watched discography: walk only the owned ids
                add(_attempt_rows(
                    conn, entity_type, windows,
                    f"{ids} q CROSS JOIN lib2_provider_attempts a",
                    "AND a.entity_id = q.id"), 1)
            for (service, status), numbers in tally.items():
                if status == "error" and numbers[0] > 0:
                    numbers[1:] = _errors_due(conn, entity_type, service, windows, ids)
            _end_read(conn)
            processed: Dict[str, int] = {}
            attempts: Dict[str, Dict[str, Any]] = {}
            for (service, status), numbers in tally.items():
                if numbers[0] <= 0:
                    continue
                processed[service] = processed.get(service, 0) + numbers[0]
                attempts.setdefault(service, {})[status] = {
                    "n": numbers[0],
                    "due": {days: max(0, numbers[1 + index])
                            for index, days in enumerate(windows)},
                }
            out[entity_type] = {"total": total, "processed": processed,
                                "attempts": attempts, "windows": windows}
    finally:
        for name in temp_tables:
            try:
                conn.execute(f"DROP TABLE IF EXISTS temp.{name}")
            except Exception:  # noqa: BLE001, S110 - the pool clears temp objects anyway
                pass
        try:
            conn.commit()
        except Exception:  # noqa: BLE001, S110 - nothing was open
            pass
    return out


def _pending_from_snapshot(conn, service: str, retry_after_days: int,
                           entity_types: tuple, retry_statuses: tuple) -> Optional[int]:
    """A pending count read off the shared snapshot, or None when it cannot
    answer (a window it has not counted yet, or a plain-pass snapshot)."""
    days = max(0, int(retry_after_days))
    if days not in _snapshot_windows:
        if len(_snapshot_windows) < _MAX_SNAPSHOT_WINDOWS:
            _snapshot_windows.add(days)  # counted from the next pass on
        return None
    wanted = [str(status).strip().lower() for status in retry_statuses]
    if any(status not in _STATUSES for status in wanted):
        return None  # the plain query raises the same error it always did
    try:
        snapshot = _progress_snapshot(conn)
    except Exception:  # noqa: BLE001 - count the plain way
        return None
    key = str(service).strip().lower()
    pending = 0
    for entity_type in entity_types:
        entry = snapshot.get(entity_type) if isinstance(snapshot, dict) else None
        if not entry or "attempts" not in entry or days not in entry.get("windows", ()):
            return None
        pending += max(0, int(entry["total"]) - int(entry["processed"].get(key, 0)))
        by_status = entry["attempts"].get(key, {})
        for status in set(wanted):
            pending += int(by_status.get(status, {}).get("due", {}).get(days, 0))
    return pending


def _refresh_progress(key: str) -> None:
    try:
        from database.music_database import get_database
        conn = get_database()._get_connection()
        began = time.monotonic()
        try:
            data = _compute_progress(conn)
        finally:
            conn.close()
        with _progress_lock:
            _progress_snapshots[key] = {"at": time.monotonic(), "data": data,
                                        "refreshing": False,
                                        "cost": time.monotonic() - began}
    except Exception:  # noqa: BLE001 - keep the last snapshot, try again later
        with _progress_lock:
            snap = _progress_snapshots.get(key)
            if snap:
                snap["refreshing"] = False


# a pass is never more than a tenth of the time between passes: a library
# whose pass takes 30s is recounted every five minutes, not every two. the
# cap is half an hour: at ten minutes a big library's two-minute pass (three
# long reads that hold back every WAL checkpoint) ran every 12-15 minutes
_SNAPSHOT_COST_FACTOR = 10.0
_SNAPSHOT_TTL_MAX = 1800.0


def _snapshot_ttl(snap: Dict[str, Any]) -> float:
    cost = float(snap.get("cost") or 0.0)
    if snap.get("dirty"):
        # rows were released since the last pass: recount soon, not right away
        return PROGRESS_SNAPSHOT_TTL
    return max(PROGRESS_SNAPSHOT_TTL, min(_SNAPSHOT_TTL_MAX, cost * _SNAPSHOT_COST_FACTOR))


def _in_universe(conn, entity_type: str, entity_id: int) -> bool:
    """the one row is in the population the pass counted: owned, credit
    ready, not locked. seeks from the row's own id, never a scan"""
    table = _TABLES[entity_type]
    return conn.execute(
        f"SELECT 1 FROM {table} e WHERE e.id = ? "
        f"AND {owned_sql(entity_type, 'e', scope=ANY_OWNER)} "
        f"AND {worker_credit_ready_sql(entity_type)} AND {_unlocked(entity_type, 'e')}",
        (int(entity_id),)).fetchone() is not None


def _due_flags(conn, attempted_at, windows: tuple, status: Optional[str], attempts: int) -> tuple:
    """per retry window, is an attempt made at ``attempted_at`` (None: now)
    past it. the same comparison the pass makes, so the two never disagree"""
    if not windows:
        return ()
    cells = ", ".join(due_sql("a", str(int(days))) for days in windows)
    row = conn.execute(
        f"SELECT {cells} FROM (SELECT COALESCE(?, CURRENT_TIMESTAMP) AS last_attempted_at, "
        "? AS status, ? AS attempts) a", (attempted_at, status, int(attempts))).fetchone()
    return tuple(bool(value) for value in row)


def _note_attempt(conn, entity_type: str, entity_id: int, service: str,
                  old_status: Optional[str], old_at: Any, old_attempts: int,
                  new_status: str, new_at: Any) -> None:
    """Advance the shared snapshot by one finished item.

    The pass recounts every attempt in the catalogue (40s on a 363k-track
    library, Dec 16 2026), so between passes the counts moved only when the
    next one ran. Each recorded attempt now moves them itself: a first answer
    is one more processed, a repeat moves the item between statuses, and the
    past-the-window counts follow the old and new attempt times. Rows outside
    the counted population are left out, as the pass leaves them out."""
    if PROGRESS_SNAPSHOT_TTL <= 0:
        return
    key = _db_file(conn)
    with _progress_lock:
        snap = _progress_snapshots.get(key)
        data = snap.get("data") if snap else None
        entry = data.get(entity_type) if isinstance(data, dict) else None
        if not entry or "attempts" not in entry:
            return
        windows = tuple(entry.get("windows", ()))
    if not _in_universe(conn, entity_type, entity_id):
        return
    old_due = _due_flags(conn, old_at, windows, old_status, old_attempts) if old_status else ()
    first_error = new_status == "error" and old_status != "error"
    new_due = _due_flags(conn, new_at, windows, new_status, 1 if first_error else old_attempts + 1)
    service = str(service).strip().lower()
    with _progress_lock:
        by_status = entry["attempts"].setdefault(service, {})
        if old_status:
            slot = by_status.get(old_status)
            if slot is not None:
                slot["n"] = max(0, int(slot["n"]) - 1)
                for days, due in zip(windows, old_due, strict=True):
                    if due:
                        slot["due"][days] = max(0, int(slot["due"].get(days, 0)) - 1)
        else:
            entry["processed"][service] = int(entry["processed"].get(service, 0)) + 1
        slot = by_status.setdefault(new_status, {"n": 0, "due": {days: 0 for days in windows}})
        slot["n"] = int(slot["n"]) + 1
        for days, due in zip(windows, new_due, strict=True):
            if due:
                slot["due"][days] = int(slot["due"].get(days, 0)) + 1


on_attempt(_note_attempt)


def _progress_snapshot(conn) -> Dict[str, Dict[str, Any]]:
    if PROGRESS_SNAPSHOT_TTL <= 0:  # no sharing (the test suite): always exact
        return _compute_progress(conn)
    key = _db_file(conn)
    with _progress_lock:
        snap = _progress_snapshots.get(key)
        if snap and snap.get("data") is not None:
            stale = time.monotonic() - snap["at"] >= _snapshot_ttl(snap)
            if stale and not snap["refreshing"] and not key.startswith("conn:"):
                snap["refreshing"] = True
                threading.Thread(target=_refresh_progress, args=(key,), daemon=True,
                                 name="lib2-progress-refresh").start()
            if not stale or not key.startswith("conn:"):
                return snap["data"]
        running = None if key.startswith("conn:") else _progress_first.get(key)
        if running is None and not key.startswith("conn:"):
            first = _progress_first[key] = threading.Event()
        else:
            first = None
    if running is not None:
        # another caller is computing the first snapshot: wait for it
        running.wait(timeout=120)
        with _progress_lock:
            snap = _progress_snapshots.get(key)
        if snap and snap.get("data") is not None:
            return snap["data"]
        return _compute_progress(conn)
    # first read for this library: compute it here, on the caller's connection
    try:
        began = time.monotonic()
        data = _compute_progress(conn)
        with _progress_lock:
            _progress_snapshots[key] = {"at": time.monotonic(), "data": data,
                                        "refreshing": False,
                                        "cost": time.monotonic() - began}
        return data
    finally:
        if first is not None:
            with _progress_lock:
                _progress_first.pop(key, None)
            first.set()


def progress_breakdown(conn, service: str, *,
                       entity_types: tuple = ENTITY_ORDER) -> Dict[str, Dict[str, int]]:
    """Per-entity-type progress, keyed the way the UI already expects.

    Any recorded attempt counts as progress, including ``not_found``: legacy
    counted every non-NULL ``match_status`` the same way, and a bar that only
    counted successes would never reach 100% on a library with obscure releases.
    Read from the shared snapshot above, up to PROGRESS_SNAPSHOT_TTL old.
    """
    snapshot = _progress_snapshot(conn)
    out: Dict[str, Dict[str, int]] = {}
    key = str(service).strip().lower()
    for entity_type in entity_types:
        entry = snapshot.get(entity_type) or {"total": 0, "processed": {}}
        total = int(entry["total"])
        processed = min(int(entry["processed"].get(key, 0)), total)
        out[f"{entity_type}s"] = {
            "matched": processed,
            "total": total,
            "percent": int((processed / total * 100) if total else 0),
        }
    return out


def _reset_progress_snapshots() -> None:
    with _progress_lock:
        _progress_snapshots.clear()
        _progress_first.clear()
    with _pending_lock:
        _pending_cache.clear()


# --- Batch-first selection -------------------------------------------------
#
# Spotify and iTunes both have "every album by this artist" and "every track on
# this album" endpoints, and both build their queue around them: a matched artist
# with unattempted albums is worth ONE call for the whole set, where the individual
# path spends one per album. Falling back to individual lookups only when the parent
# is itself unmatched is what keeps the daily API budget survivable on a large
# library.
#
# That is a different shape from next_pending — it selects a *parent* and then works
# on its children — so it is its own function rather than a flag on that one.

_CHILD = {
    "album": {
        "table": "lib2_albums",
        "title": "title",
        "parent_type": "artist",
        "parent_join": "e.primary_artist_id = :parent",
        "extra": (),
    },
    "track": {
        "table": "lib2_tracks",
        "title": "title",
        "parent_type": "album",
        "parent_join": "e.album_id = :parent",
        "extra": ("track_number",),
    },
}


def _batch_fingerprint(conn, service: str, child: str) -> tuple:
    """What can turn "no parent has a child due" into "one does": a parent
    newly matched, a child's attempt recorded or cleared, a new child row.
    Three reads off indexes. A child that becomes owned, or a lock coming
    off, shows in none of them: those call `invalidate_pending_cache`, and
    the TTL covers anything else."""
    spec = _CHILD[child]
    return (
        conn.execute("SELECT COUNT(*) FROM lib2_provider_attempts WHERE entity_type=? "
                     "AND service=? AND status='matched'",
                     (spec["parent_type"], service)).fetchone()[0],
        conn.execute("SELECT COUNT(*) FROM lib2_provider_attempts WHERE entity_type=? "
                     "AND service=?", (child, service)).fetchone()[0],
        conn.execute(f"SELECT MAX(id) FROM {spec['table']}").fetchone()[0],
    )


def _batch_parent(conn, service: str, child: str) -> Optional[Any]:
    """`_batch_parent_from`, without walking the same parents every call.

    The walk is in parent id order and every parent below the last answer had
    nothing due, so it resumes there and goes round once more from the start
    when it runs out. A worker with no batch left asked this twice per loop
    and each ask read every matched parent with its children (7s for tracks
    on a 73k-album library, Nov 13 2026); an empty answer is now remembered
    for as long as nothing that could change it has moved."""
    key = str(service).strip().lower()
    db_file = conn.execute("PRAGMA database_list").fetchone()[2]
    if not db_file:  # in-memory databases share no identity to memoise on
        return _batch_parent_from(conn, key, child, 0)
    memo = ("batch", db_file, key, child)
    seen = _NEW_IDLE.get(memo)
    fingerprint = _batch_fingerprint(conn, key, child)
    if (seen is not None and seen[0] == fingerprint
            and time.monotonic() - seen[1] < _NEW_IDLE_TTL):
        return None
    after = _NEW_CURSOR.get(memo, 0)
    row = _batch_parent_from(conn, key, child, after)
    if row is None and after:
        row = _batch_parent_from(conn, key, child, 0)
    # inclusive: a parent the worker didn't finish is offered again
    _NEW_CURSOR[memo] = int(row["parent_id"]) if row is not None else 0
    if row is None:
        _NEW_IDLE[memo] = (fingerprint, time.monotonic())
    else:
        _NEW_IDLE.pop(memo, None)
    return row


def _batch_parent_from(conn, service: str, child: str, after: int) -> Optional[Any]:
    """A settled parent, holding a provider id, with at least one child due."""
    # The ownership filter `_pending_sql` applies is needed here too. The
    # single-item path was owned-filtered and the BATCH path was not, so a
    # watchlisted artist with one owned album and sixty provider-only
    # discography releases handed the worker all sixty: it spent API budget
    # matching releases the user does not own, which then became `matched`
    # parents and seeded track_batch work of their own -- while the UI read the
    # owned-filtered pending_count and showed 0 pending / 100%.
    spec = _CHILD[child]
    parent_table = _TABLES[spec["parent_type"]]
    parent_id_sql = _provider_id_sql("p", service)
    if spec["parent_type"] == "artist":
        select = "p.id AS parent_id, p.name AS parent_name, NULL AS grandparent_name"
        child_link = "c.primary_artist_id = p.id"
    else:
        select = ("p.id AS parent_id, p.title AS parent_name, "
                  "ar.name AS grandparent_name")
        child_link = "c.album_id = p.id"
    # CROSS JOIN: walk the parents in id order and stop at the first with a
    # child due. The planner otherwise started from the matched attempts and
    # sorted every qualifying parent to hand back the lowest one.
    grandparent = (
        "CROSS JOIN lib2_artists ar ON ar.id = p.primary_artist_id"
        if spec["parent_type"] == "album" else "")
    return conn.execute(
        f"""
        SELECT {select}, {parent_id_sql} AS provider_id
          FROM {parent_table} p
          {grandparent}
          CROSS JOIN lib2_provider_attempts a
                ON a.entity_type = :parent_type AND a.entity_id = p.id
               AND a.service = :service AND a.status = 'matched'
         WHERE COALESCE({parent_id_sql}, '') <> ''
           AND {worker_credit_ready_sql(spec['parent_type'], 'p')}
           AND {_unlocked(spec['parent_type'], 'p')}
           AND EXISTS (
               SELECT 1 FROM {spec["table"]} c
                 LEFT JOIN lib2_provider_attempts ca
                        ON ca.entity_type = :child_type AND ca.entity_id = c.id
                       AND ca.service = :service
                WHERE {child_link} AND ca.entity_id IS NULL
                  AND {_unlocked(child, "c")}
                  AND {owned_sql(child, "c", scope=ANY_OWNER)})
           AND p.id >= :after
         ORDER BY p.id LIMIT 1
        """,
        {"parent_type": spec["parent_type"], "child_type": child,
         "service": str(service).strip().lower(), "after": int(after or 0)},
    ).fetchone()


def next_batch_pending(conn, service: str, *,
                       retry_after_days: int = DEFAULT_RETRY_AFTER_DAYS,
                       pinned: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The next item for a provider that fetches children in bulk.

    Order: a pinned group first, then unattempted artists, then an album batch, a
    track batch, and finally the individual fallbacks for children whose own parent
    never matched — which is the only case where a per-child lookup is unavoidable.
    Retries reuse the individual shapes.

    The returned dicts are exactly what the Spotify and iTunes workers already
    consume, including the service-prefixed id key (``spotify_artist_id`` /
    ``itunes_artist_id``), so their process methods are untouched.
    """
    key = str(service).strip().lower()
    overrides = {"album": "album_individual", "track": "track_individual"}

    if pinned:
        item = next_pending(conn, key, retry_after_days=retry_after_days,
                            entity_types=(pinned,), type_overrides=overrides)
        if item:
            return item

    artist = next_pending(conn, key, retry_after_days=retry_after_days,
                          entity_types=("artist",))
    if artist:
        return artist

    row = _batch_parent(conn, key, "album")
    if row is not None:
        return {
            "type": "album_batch",
            "artist_id": row["parent_id"],
            "artist_name": row["parent_name"],
            f"{key}_artist_id": row["provider_id"],
            "name": f"Albums for {row['parent_name']}",
        }

    row = _batch_parent(conn, key, "track")
    if row is not None:
        return {
            "type": "track_batch",
            "album_id": row["parent_id"],
            "album_name": row["parent_name"],
            f"{key}_album_id": row["provider_id"],
            "artist_name": row["grandparent_name"],
            "name": f"Tracks on {row['parent_name']}",
        }

    return next_pending(conn, key, retry_after_days=retry_after_days,
                        entity_types=("album", "track"),
                        type_overrides=overrides)


def pending_children(conn, service: str, parent_type: str, parent_id: Any, *,
                     child: str) -> list:
    """The children of one parent that this provider has not looked at yet.

    Owned children only -- see `_batch_parent`. Without this the batch path
    enriched a watched artist's whole discography.
    """
    spec = _CHILD[child]
    columns = ", ".join(("e.id", f"e.{spec['title']}", *(
        f"e.{extra}" for extra in spec["extra"])))
    rows = conn.execute(
        f"""
        SELECT {columns}
          FROM {spec["table"]} e
          LEFT JOIN lib2_provider_attempts a
                 ON a.entity_type = :child_type AND a.entity_id = e.id
                AND a.service = :service
         WHERE {spec["parent_join"]} AND a.entity_id IS NULL
           AND {worker_credit_ready_sql(child)}
           AND {_unlocked(child, "e")}
           AND {owned_sql(child, "e", scope=ANY_OWNER)}
         ORDER BY e.id
        """,
        {"child_type": child, "service": str(service).strip().lower(),
         "parent": parent_id},
    ).fetchall()
    keys = ("id", "title", *spec["extra"])
    return [dict(zip(keys, row, strict=False)) for row in rows]


def record_children(conn, service: str, parent_type: str, parent_id: Any,
                    status: str, *, child: str) -> int:
    """Record one outcome for every child of a parent that is still unattempted.

    A bulk call that failed is a single outcome for the whole set. Children the
    provider has already settled are left alone — the batch was never about them.
    Returns how many were recorded.
    """
    from core.library2.provider_attempts import record_attempt

    children = pending_children(conn, service, parent_type, parent_id, child=child)
    for entry in children:
        record_attempt(conn, entity_type=child, entity_id=entry["id"],
                       service=service, status=status)
    return len(children)


__all__ = ["ENTITY_ORDER", "next_batch_pending", "next_pending", "pending_children",
           "pending_count", "progress_breakdown", "record_children",
           "status_counts"]
