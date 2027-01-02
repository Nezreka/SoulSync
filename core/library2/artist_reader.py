"""Shared native artist selection, filters, paging and page-scoped rollups.

Response adapters live in queries/MusicDatabase. Upgrade selection uses active
owned file facts and the same live profile cascade/evaluator as acquisition.
"""
from __future__ import annotations

import json
import threading
import time
from contextlib import closing
from typing import Any, Dict, List, Tuple

from core import id_lists
from utils.logging_config import get_logger
from .sql_util import intent_profile_id, monitored_sql, owner_clause, scope_visibility_sql
from .track_files import primary_order

logger = get_logger("library2.artist_reader")

def artist_pagination(page: int, limit: int, total: int) -> Dict[str, Any]:
    page = max(1, int(page))
    limit = max(1, min(int(limit), 500))
    pages = (int(total) + limit - 1) // limit
    return {"page": page, "limit": limit, "total_count": int(total),
            "total_pages": pages, "has_prev": page > 1, "has_next": page < pages}


def _upgradable_artist_ids(conn, predicate: str, params: Dict[str, Any]) -> set[int]:
    """The artists matching ``predicate`` with at least one upgradable track.

    the whole library's counts come from the cache below, so the filter is a
    lookup and not a fresh evaluation of every file in the library"""
    counts = library_upgradable_counts(conn)
    where = f"WHERE {predicate}" if predicate else ""
    return {int(row[0]) for row in conn.execute(
        f"SELECT a.id FROM lib2_artists a {where}", params) if int(row[0]) in counts}


def upgradable_track_counts(conn, predicate: str, params: Dict[str, Any]) -> Dict[int, int]:
    """How many of each matching artist's tracks could be better.

    Evaluate each candidate's scoped primary active file with the live kernel.

    A manual primary choice still wins within the selected library. Historical,
    missing and fileless rows are not evidence of an owned upgrade candidate.
    Profiles and file facts are batched; no Findings or stale wanted quality
    projections decide this filter.
    """
    owner = owner_clause(column="f.owner_profile_id")
    cached = _cached_counts(conn, owner)
    if cached is not None:
        where = f"WHERE {predicate}" if predicate else ""
        ids = [int(row[0]) for row in conn.execute(
            f"SELECT a.id FROM lib2_artists a {where}", params)]
        return {i: cached[i] for i in ids if i in cached}
    return _count_upgradable(conn, predicate, params, owner)


# the filter used to evaluate every file in the library on every click (~310k
# files, 26s on a big library, so the request timed out). the counts are kept
# per library scope. what the user decides lands at once: a profile edit
# changes the profiles' own rows, which are read every time (two rows), and an
# assignment forgets the counts (assign_quality_profile). what the library
# does on its own (imports, upgrades) is picked up by a background recheck once
# the counts are older than this, so it shows on the next click.
_UPGRADE_FRESH = 30.0
# like the worker progress snapshot: a recount never takes more than a tenth
# of the time between recounts. on a library whose count takes minutes, a
# 30s window meant an open tab recounted it back to back while downloads ran
_UPGRADE_COST_FACTOR = 10.0
# two hours at most: with half an hour a count of 5-7 minutes ran nearly a
# fifth of the time
_UPGRADE_FRESH_MAX = 7200.0


def _upgrade_ttl(hit: Dict[str, Any]) -> float:
    cost = float(hit.get("cost") or 0.0)
    return max(_UPGRADE_FRESH, min(_UPGRADE_FRESH_MAX, cost * _UPGRADE_COST_FACTOR))
_upgrade_cache: Dict[Any, Dict[str, Any]] = {}
_upgrade_lock = threading.Lock()
_upgrade_refreshing: set = set()
_upgrade_cold: Dict[Any, threading.Lock] = {}


def _upgrade_fingerprint(conn) -> Tuple[Any, ...]:
    files = conn.execute(
        "SELECT MAX(id), COUNT(*), MAX(updated_at) FROM lib2_track_files").fetchone()
    tracks = conn.execute(
        "SELECT COUNT(*), TOTAL(quality_profile_id) FROM lib2_tracks "
        "WHERE quality_profile_explicit=1").fetchone()
    albums = conn.execute(
        "SELECT COUNT(*), TOTAL(quality_profile_id) FROM lib2_albums "
        "WHERE quality_profile_explicit=1").fetchone()
    artists = conn.execute(
        "SELECT COUNT(*), TOTAL(quality_profile_id), TOTAL(quality_profile_explicit), "
        "TOTAL(COALESCE(canonical_artist_id,0)) FROM lib2_artists").fetchone()
    return (*tuple(files), *tuple(tracks), *tuple(albums), *tuple(artists))


def _profiles_state(conn) -> Tuple[Any, ...]:
    return tuple(tuple(row) for row in conn.execute("SELECT * FROM quality_profiles ORDER BY id"))


def forget_upgradable_counts() -> None:
    """Drop the cached counts, for a write that changes what they'd say."""
    _upgrade_cache.clear()


def refresh_upgradable_counts() -> None:
    """Recheck every cached count in the background now, not on the next
    click (core/library2/library_watch calls it once new files settle).

    A count recounted less than its own window ago (``_upgrade_ttl``: ten
    times what it cost, 30 s to 2 h) waits for the window. While downloads
    run, files settle every minute or two, and on a library whose recount
    takes minutes each settle started one: the refresh thread never rested."""
    now = time.monotonic()
    for key, hit in list(_upgrade_cache.items()):
        if now - hit.get("at", 0.0) < _upgrade_ttl(hit) and hit.get("cost", 0.0) * _UPGRADE_COST_FACTOR > _UPGRADE_FRESH:
            continue
        _refresh_in_background(key, key[1])


def _upgrade_key(conn, owner: str) -> Tuple[str, str]:
    return (str(conn.execute("PRAGMA database_list").fetchone()[2]), owner)


def _cached_counts(conn, owner: str) -> Dict[int, int] | None:
    """the cached library-wide counts, or None when there are none yet"""
    key = _upgrade_key(conn, owner)
    hit = _upgrade_cache.get(key)
    if hit is None or hit["profiles"] != _profiles_state(conn):
        return None
    if time.monotonic() - hit["at"] > _upgrade_ttl(hit):
        _refresh_in_background(key, owner)
    return hit["counts"]


def library_upgradable_counts(conn) -> Dict[int, int]:
    """Every artist's "could be better" count, from the cache when it has one."""
    owner = owner_clause(column="f.owner_profile_id")
    cached = _cached_counts(conn, owner)
    if cached is not None:
        return cached
    # one cold count per library at a time. it's ~40s of sql on a big library,
    # and every click that arrived before the first finished used to start its
    # own: under load one request took 21 minutes (Nov 3 2026). the rest wait
    # for the first and read what it stored.
    key = _upgrade_key(conn, owner)
    with _upgrade_lock:
        cold = _upgrade_cold.setdefault(key, threading.Lock())
    with cold:
        cached = _cached_counts(conn, owner)
        if cached is not None:
            return cached
        began = time.monotonic()
        fingerprint = _upgrade_fingerprint(conn)
        profiles = _profiles_state(conn)
        counts = _count_upgradable(conn, "", {}, owner)
        _upgrade_cache[key] = {
            "at": time.monotonic(), "fingerprint": fingerprint, "profiles": profiles,
            "counts": counts, "cost": time.monotonic() - began}
        return counts


def _refresh_in_background(key, owner: str) -> None:
    with _upgrade_lock:
        if key in _upgrade_refreshing:
            return
        _upgrade_refreshing.add(key)

    def run():
        try:
            from database.music_database import get_database
            with closing(get_database()._get_connection()) as conn:
                if _upgrade_key(conn, owner) != key:
                    return
                began = time.monotonic()
                fingerprint = _upgrade_fingerprint(conn)
                profiles = _profiles_state(conn)
                hit = _upgrade_cache.get(key)
                if hit and hit["fingerprint"] == fingerprint and hit["profiles"] == profiles:
                    hit["at"] = time.monotonic()
                    return
                counts = _count_upgradable(conn, "", {}, owner)
                _upgrade_cache[key] = {
                    "at": time.monotonic(), "fingerprint": fingerprint, "profiles": profiles,
                    "counts": counts, "cost": time.monotonic() - began}
        except Exception as exc:  # noqa: BLE001 - the old counts stay until the next try
            logger.debug("could-be-better refresh failed: %s", exc)
        finally:
            with _upgrade_lock:
                _upgrade_refreshing.discard(key)

    threading.Thread(target=run, name="lib2-upgradable-refresh", daemon=True).start()


def _count_upgradable(conn, predicate: str, params: Dict[str, Any], owner: str) -> Dict[int, int]:
    from .profile_lookup import default_quality_profile_id, resolve_profile_cascade
    from .quality_eval import evaluate_file, profile_targets

    candidates = f"SELECT a.id FROM lib2_artists a WHERE {predicate}" if predicate \
        else "SELECT a.id FROM lib2_artists a"
    # only the columns the evaluator and the primary election read: f.* made
    # every one of the library's file rows a wide copy
    rows = conn.execute(f"""
        WITH candidates AS MATERIALIZED (
            {candidates}
        ), members AS MATERIALIZED (
            SELECT a.id, COALESCE(a.canonical_artist_id,a.id) AS canonical_id
              FROM lib2_artists a
             WHERE COALESCE(a.canonical_artist_id,a.id) IN (SELECT id FROM candidates)
        ), artist_tracks AS MATERIALIZED (
            SELECT m.canonical_id AS artist_id, t.id AS track_id
              FROM members m CROSS JOIN lib2_albums al ON al.primary_artist_id=m.id
              JOIN lib2_tracks t ON t.album_id=al.id
            UNION
            SELECT m.canonical_id, ta.track_id
              FROM members m CROSS JOIN lib2_track_artists ta ON ta.artist_id=m.id
        ), ranked_files AS MATERIALIZED (
            SELECT f.track_id, f.format, f.bitrate, f.sample_rate, f.bit_depth,
                   f.acquired_quality_json, f.retention_json,
                   ROW_NUMBER() OVER (
                PARTITION BY f.track_id ORDER BY {primary_order('f')}) AS file_rank
              FROM (SELECT DISTINCT track_id FROM artist_tracks) at
              CROSS JOIN lib2_track_files f ON f.track_id=at.track_id
             WHERE COALESCE(f.file_state,'active')='active'
               AND f.path IS NOT NULL AND TRIM(f.path)<>''{owner}
        )
        SELECT f.track_id, f.format, f.bitrate, f.sample_rate, f.bit_depth,
               f.acquired_quality_json, f.retention_json,
               at.artist_id, t.quality_profile_id AS tp,
               t.quality_profile_explicit AS te, t.album_id,
               al.quality_profile_id AS ap, al.quality_profile_explicit AS ae,
               al.primary_artist_id, ar.quality_profile_id AS rp,
               ar.quality_profile_explicit AS re
          FROM artist_tracks at JOIN ranked_files f ON f.track_id=at.track_id AND f.file_rank=1
          JOIN lib2_tracks t ON t.id=at.track_id
          JOIN lib2_albums al ON al.id=t.album_id
          LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id
    """, params)
    # read row by row: fetchall() held every file of the library as Python
    # rows at once, several GB on a library of a million files
    default_id = default_quality_profile_id(conn)
    profiles = {int(row['id']): dict(row) for row in conn.execute("SELECT * FROM quality_profiles")}
    settings = {}
    verdicts = {}
    # a library has a few thousand distinct (profile, quality) pairs across its
    # files, so each is judged once
    judged: Dict[Tuple[Any, ...], bool] = {}
    result: Dict[int, int] = {}
    for row in rows:
        tid = int(row['track_id'])
        if tid not in verdicts:
            resolved = resolve_profile_cascade((
                ('track', tid, row['tp'], row['te']),
                ('album', row['album_id'], row['ap'], row['ae']),
                ('artist', row['primary_artist_id'], row['rp'], row['re']),
            ), default_id)
            pid = resolved['id']
            quality = (pid, row['format'], row['bitrate'], row['sample_rate'], row['bit_depth'],
                       row['acquired_quality_json'], row['retention_json'])
            verdict = judged.get(quality)
            if verdict is None:
                if pid not in settings:
                    settings[pid] = profile_targets(profiles.get(pid))
                targets, policy, cutoff = settings[pid]
                verdict = evaluate_file(dict(row), targets, policy, cutoff)['upgrade_candidate'] is True
                judged[quality] = verdict
            verdicts[tid] = verdict
        if verdicts[tid]:
            aid = int(row['artist_id'])
            result[aid] = result.get(aid, 0) + 1
    return result


def _alpha_key(column: str) -> str:
    """Upstream's A-Z key (33da6be49): leading punctuation is skipped, so
    '"Weird Al" Yankovic' files under W and '*NSYNC' under N. One definition,
    shared with the compatibility API in ``database/music_database.py``."""
    from database.music_database import _library_sort_key_sql

    return _library_sort_key_sql(column)


# each sort's keys, first key first. the first one turns with the direction
# (#2107); the rest only break ties
_SORT_KEYS = {
    # An empty or NULL sort_name sorts by the name rather than ahead of A.
    "name": (_alpha_key("COALESCE(NULLIF(a.sort_name, ''), a.name)"),
             "a.name COLLATE NOCASE"),
    "added": ("a.added_at DESC",),
    "recent": ("a.added_at DESC", "a.id DESC"),
    "albums": ("album_count DESC", "a.name COLLATE NOCASE"),
    "tracks": ("track_count DESC", "a.name COLLATE NOCASE"),
}
_SORTS = {name: ", ".join(keys) for name, keys in _SORT_KEYS.items()}


# The two count-based artist sorts read their ordering key from
# `lib2_artist_rollup` (see core/library2/artist_rollup.py for the measurements
# that forced that design). Both used to be a correlated scalar subquery
# injected straight into ORDER BY, so SQLite re-ran them per artist row:
# `sort=albums` was measured at 11.5 s and (on the audit's bigger fixture)
# 46.6 s, with no timeout guard, for one click on a column header
# (perf-audit PERF-01/PERF-04).
_ORDER_ROLLUP_COLUMNS = {"albums": "album_count", "tracks": "track_count"}


_SORT_DIRECTIONS = ("", "asc", "desc")

#: the most ids "select all" hands back in one go (#2109)
MAX_SELECT_IDS = 10000


def _flipped(key: str) -> str:
    """One ORDER BY key turned the other way."""
    if key.endswith(" DESC"):
        return key[: -len(" DESC")]
    if key.endswith(" ASC"):
        return key[: -len(" ASC")] + " DESC"
    return key + " DESC"


# the first key of each sort runs this way unless asked otherwise
_NATURAL_DESC = {"name": False, "added": True, "recent": True, "albums": True, "tracks": True}


def _artist_page_order(sort: str, direction: str = "") -> Tuple[str, str, str, str]:
    """How to order the artist page, and what it costs to compute.

    Returns ``(page_join, page_order, outer_order, needs_rollup)``:

    - ``page_join``    -- join added to the page-id selection.
    - ``page_order``   -- ORDER BY used while choosing the page's artists.
    - ``outer_order``  -- ORDER BY on the final projection, which can only
      reference columns carried through ``page_artists``.
    - ``needs_rollup`` -- the roll-up column, or "" for the cheap sorts.

    ``direction`` (#2107) is "asc", "desc", or "" for the sort's own way.
    """
    sort = sort if sort in _SORTS else "name"
    flip = direction in ("asc", "desc") and (direction == "desc") != _NATURAL_DESC[sort]
    column = _ORDER_ROLLUP_COLUMNS.get(sort)
    if column:
        first = f"COALESCE(ar.{column}, 0) DESC"
        outer_first = "a._order_count DESC"
        if flip:
            first, outer_first = _flipped(first), _flipped(outer_first)
        return (
            "LEFT JOIN lib2_artist_rollup ar ON ar.artist_id=a.id",
            f"{first}, a.name COLLATE NOCASE, a.id",
            f"{outer_first}, a.name COLLATE NOCASE, a.id",
            column,
        )
    keys = list(_SORT_KEYS[sort])
    if flip:
        # the name sort's alpha key and the name itself both turn, or a
        # reversed list is only half reversed
        turn = len(keys) if sort == "name" else 1
        keys = [_flipped(k) for k in keys[:turn]] + keys[turn:]
    plain = ", ".join(keys) + ", a.id"
    return "", plain, plain, ""


class _ProfileWatchlist:
    """The calling profile's legacy watchlist, as one rule used twice.

    Guide §2.6: the global lib2 ``monitored`` flag is the *admin's* intent, and
    other household profiles keep their own watchlist. So membership is decided
    by ``watchlist_artists`` rows for one ``profile_id``, matched exactly the way
    ``MusicDatabase.get_library_artists`` matches them: Spotify id, iTunes id, or
    lowercased name.

    The page filter and ``is_watched`` projection use the identical SQL
    predicate, including SQLite's case folding, so their answers cannot drift.
    """

    def __init__(self, conn, profile_id: int) -> None:
        self.spotify: set = set()
        self.itunes: set = set()
        self.names: set = set()
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='watchlist_artists'"
        ).fetchone()
        if not exists:
            # A fresh install can read the catalogue before the legacy watchlist
            # table exists. Falling back to `monitored` here is exactly the
            # substitution that lost profile scoping in the first place, so the
            # honest reading of "no rows" is "nothing is watched".
            return
        for row in conn.execute(
            "SELECT spotify_artist_id, itunes_artist_id, LOWER(artist_name) AS name_lower "
            "FROM watchlist_artists WHERE profile_id = ?", (int(profile_id),)
        ):
            if row["spotify_artist_id"]:
                self.spotify.add(str(row["spotify_artist_id"]))
            if row["itunes_artist_id"]:
                self.itunes.add(str(row["itunes_artist_id"]))
            if row["name_lower"]:
                self.names.add(str(row["name_lower"]))

    def __bool__(self) -> bool:
        return bool(self.spotify or self.itunes or self.names)

    def sql(self, params: Dict[str, Any]) -> str:
        """A predicate over ``lib2_artists a``, binding into ``params``.

        Returns ``"0"`` for an empty watchlist: nothing can match, and the
        legacy reader says the same.
        """
        parts = []
        for prefix, values, columns in (
            ("wlsp", self.spotify, ("a.spotify_id", "json_extract(a.external_ids,'$.spotify')")),
            ("wlit", self.itunes, ("json_extract(a.external_ids,'$.itunes')",)),
        ):
            if not values:
                continue
            keys = []
            for index, value in enumerate(sorted(values)):
                key = f"{prefix}_{index}"
                params[key] = value
                keys.append(f":{key}")
            joined = ", ".join(keys)
            parts.append("(" + " OR ".join(
                f"({column} IS NOT NULL AND {column} IN ({joined}))"
                for column in columns) + ")")
        if self.names:
            keys = []
            for index, value in enumerate(sorted(self.names)):
                key = f"wlnm_{index}"
                params[key] = value
                keys.append(f":{key}")
            parts.append(f"LOWER(a.name) IN ({', '.join(keys)})")
        return "(" + " OR ".join(parts) + ")" if parts else "0"


def read_artist_page(conn, *, search: str = "", sort: str = "name", monitored: str = "all",
                 page: int = 1, limit: int = 75,
                 include_size: bool = True, letter: str = "all",
                 watchlist_filter: str = "all", source_filter: str = "",
                 quality_filter: str = "", profile_id: int = 1,
                 require_legacy_id: bool = False,
                 review_filter: str = "",
                 direction: str = "",
                 completeness: Dict[str, Any] | None = None,
                 credit: str = "",
                 ids_only: bool = False,
                 collection: bool = False,
                 hide_explicit: bool = False) -> Tuple[List[Dict[str, Any]], int]:
    """Paginated artist overview with per-artist roll-up stats.

    ``monitored`` filters the list: ``'all'`` (default), ``'monitored'``, or
    ``'unmonitored'``.

    ``direction`` turns any sort around; ``completeness`` (from
    ``artist_completeness.completeness_filters``) and the completeness sorts
    read each artist's kept completeness (#2106, #2107). ``credit`` picks the
    release artists (default), the ones only credited on others' tracks
    ("featured"), or both ("all").

    ``collection`` reads ``track_count`` / ``track_files_present`` /
    ``unverified_albums`` by the completeness rule the cards, sorts and
    filters share (``artist_completeness.rule_ctes``), so an artist nobody
    watches is measured against the albums you have. Without it the counts
    are the wanted-or-held ones the older callers have always read.

    ``include_size`` (perf25-03) controls the disk-space roll-up, which needs a
    window function over every file of the page's artists plus a SUM on top of
    it — by far the heaviest part of this query.  The size column is opt-in in
    the artist table (default off), so the caller may switch it off and get
    ``total_size_bytes = 0`` for a value nothing renders.
    """
    # whose library this page is (#1199). Built per call: the scope belongs
    # to whoever is asking, and while SCOPE_PARKED is true it is empty, so
    # every query here is byte for byte the one that ran before.
    tf_owner = owner_clause(column="tf.owner_profile_id")
    album_visible = scope_visibility_sql("album", "al") or "1=1"
    album_monitored = monitored_sql("album", "al")
    track_monitored = monitored_sql("track", "t")
    from .artist_completeness import COMPLETENESS_SORTS
    completeness = completeness or {}
    by_completeness = sort in COMPLETENESS_SORTS
    if direction not in _SORT_DIRECTIONS:
        direction = ""
    page_join, page_order, outer_order, rollup_column = _artist_page_order(
        "name" if by_completeness else sort, "" if by_completeness else direction)
    if rollup_column:
        # Rebuilt only when missing or stale; a few minutes of drift moves an
        # artist by a row, which is the whole reason a cache is acceptable for
        # an ordering key but not for a rendered number.
        from core.library2.artist_rollup import ensure_fresh_artist_rollup
        ensure_fresh_artist_rollup(conn)
    page = max(1, int(page))
    limit = max(1, min(int(limit), 500))
    offset = (page - 1) * limit
    # §40: alias-member rows are folded into their canonical artist's entry
    # (get_artist merges their albums in) and never listed on their own.
    from core.library2.sql_util import library_index_artist_ids_sql
    # library membership walks every artist (files, monitoring, wanted), and
    # the count and the page each walked it: half a second to a second apiece
    # on a big library. it's worked out once per request into a temp table
    # both of them read.
    # The ids themselves are kept between requests (core.library2.member_version)
    # until a table they come from changes: ~1s a page and a scroll, now a
    # counter read and an id insert.
    conn.execute("DROP TABLE IF EXISTS temp.lib2_artist_page_members")
    conn.execute("CREATE TEMP TABLE lib2_artist_page_members (id INTEGER PRIMARY KEY)")
    from core.library2.member_version import cached_member_ids
    member_sql = library_index_artist_ids_sql()
    member_ids = cached_member_ids(conn, member_sql)
    if credit in ("featured", "all"):
        # #2107: the artists only credited on other people's tracks. the
        # library's wider membership (every credit you own or want) less the
        # release artists the page lists by default
        from core.library2.sql_util import library_artist_ids_sql
        index_ids = member_ids if member_ids is not None else id_lists.read(conn, member_sql)
        wide_sql = library_artist_ids_sql()
        wide_ids = cached_member_ids(conn, wide_sql)
        if wide_ids is None:
            wide_ids = id_lists.read(conn, wide_sql)
        index_set = set(index_ids)
        featured = [i for i in wide_ids if i not in index_set]
        member_ids = featured if credit == "featured" else list(index_set | set(featured))
    if member_ids is None:
        conn.execute(f"INSERT OR IGNORE INTO temp.lib2_artist_page_members {member_sql}")
    else:
        id_lists.fill(conn, "temp.lib2_artist_page_members", member_ids)
    clauses, params = ["a.canonical_artist_id IS NULL",
                       "a.id IN (SELECT id FROM temp.lib2_artist_page_members)"], {}
    # ...and, once directories exist, only the ones this library may see: a
    # file of ours hangs off it, or we have monitoring intent on it. Empty
    # while the scope is every library, so an install without own directories
    # -- and every install while SCOPE_PARKED is true -- lists what it listed
    # before (E-03).
    visible = scope_visibility_sql("artist", "va")
    if visible:
        # Across the ALIAS GROUP, not just the canonical row. §40 folds member
        # rows into their canonical entry and get_artist merges their albums in
        # afterwards, so a canonical artist whose owned files all hang off an
        # alias would otherwise be judged fileless and dropped from its owner's
        # own list.
        clauses.append(
            "EXISTS (SELECT 1 FROM lib2_artists va"
            "  WHERE COALESCE(va.canonical_artist_id, va.id) = a.id"
            f"   AND {visible})")
    if search:
        # iss29-D04: spell the alias-membership test so an index can serve it.
        #
        # `COALESCE(member.canonical_artist_id, member.id) = a.id` is not
        # sargable — no index can answer it, and the only artist indexes are
        # `idx_lib2_artists_canonical(canonical_artist_id)` and
        # `idx_lib2_artists_name`. Combined with a leading-wildcard LIKE that
        # made `GET /artists?search=a` a full cross product: ~10^8 row
        # comparisons on a 10k-artist library, evaluated TWICE (the same WHERE
        # is reused by the count and by the page_artists CTE), on the request
        # thread, on every keystroke.
        #
        # The two branches below are exactly equivalent to the COALESCE — the
        # outer query already restricts `a` to canonical rows — and each one is
        # an index lookup.
        # ...and the two branches are kept APART. Written as one EXISTS with an
        # `OR` inside, SQLite could use neither index and fell back to scanning
        # lib2_artists once per candidate artist: 21.7 s on a 12k-artist
        # catalogue for a search matching ten of them (the PERF-08 shape).
        #
        # The second branch is not a subquery at all. `member.canonical_artist_id
        # IS NULL AND member.id = a.id` can only be satisfied by `a` itself,
        # because the outer query already restricts `a` to canonical rows -- so
        # it is a plain column test on the row being examined.
        # The alias branch is an `IN (...)` over a subquery that has no
        # correlation, so SQLite evaluates it ONCE. Written as a correlated
        # `EXISTS (... WHERE member.canonical_artist_id = a.id ...)` it is
        # re-run per candidate artist, and whether that is a seek or a scan
        # depends entirely on how selective ANALYZE believes
        # `idx_lib2_artists_canonical` to be -- on a library with few aliases
        # SQLite sees one distinct value, picks the scan, and the search
        # becomes 12,000 x 12,000: measured at 7.5 s for the count alone,
        # doubled because the same WHERE also drives the page query.
        clauses.append(
            "(a.name LIKE :like ESCAPE '\\' "
            " OR a.id IN (SELECT member.canonical_artist_id FROM lib2_artists member "
            "              WHERE member.canonical_artist_id IS NOT NULL "
            "                AND member.name LIKE :like ESCAPE '\\'))"
        )
        # ...and escape the wildcards. Without ESCAPE, a user typing `%` or `_`
        # was writing pattern syntax rather than searching for the character.
        escaped = (
            str(search)
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        params["like"] = f"%{escaped}%"
    if hide_explicit:
        # here and not after the page is cut, or a page comes back short and
        # the total counts the ones left out (#3233)
        from core.subsonic.library import _has_overrides, clean_artist_sql
        clauses.append(clean_artist_sql("a", _has_overrides(conn)))
    # the monitored flag THIS library sees: the shared library's global
    # column, or an own library's rules (#1199)
    artist_monitored = monitored_sql("artist", "a")
    if monitored == "monitored":
        clauses.append(f"{artist_monitored} = 1")
    elif monitored == "unmonitored":
        clauses.append(f"{artist_monitored} = 0")
    if require_legacy_id:
        clauses.append("a.legacy_artist_id IS NOT NULL")
    if letter and letter != "all":
        from database.music_database import _library_stripped_sql
        stripped = _library_stripped_sql("a.name")
        if letter == "#":
            clauses.append(f"SUBSTR(UPPER({stripped}),1,1) NOT GLOB '[A-Z]'")
        else:
            clauses.append(f"UPPER(SUBSTR({stripped},1,1)) = UPPER(:letter)")
            params["letter"] = letter
    watchlist = _ProfileWatchlist(conn, profile_id)
    watchlist_predicate = watchlist.sql(params)
    if watchlist_filter == "watched":
        clauses.append(watchlist_predicate)
    elif watchlist_filter == "unwatched":
        clauses.append(f"NOT {watchlist_predicate}")
    from .provider_ids import normalize_provider_name
    source = normalize_provider_name(str(source_filter or "").lstrip("!"))
    if source:
        parts = [f"COALESCE(json_extract(a.external_ids, '$.{source}'),'') <> ''"]
        if source in ("spotify", "musicbrainz"):
            parts.append(f"COALESCE(a.{source}_id,'') <> ''")
        predicate = "(" + " OR ".join(parts) + ")"
        clauses.append(f"NOT {predicate}" if str(source_filter).startswith("!") else predicate)
    # #2046: "reviewed" is every album with files locked; "unreviewed" is at
    # least one that is not. an artist with no files is neither
    if review_filter in ("reviewed", "unreviewed"):
        open_album = (
            "EXISTS (SELECT 1 FROM lib2_albums ral WHERE ral.primary_artist_id=a.id"
            " AND NOT EXISTS (SELECT 1 FROM lib2_entity_locks rlk"
            "                  WHERE rlk.entity_type='album' AND rlk.entity_id=ral.id)"
            " AND EXISTS (SELECT 1 FROM lib2_tracks rt JOIN lib2_track_files rf"
            "              ON rf.track_id=rt.id WHERE rt.album_id=ral.id"
            "                AND COALESCE(rf.file_state,'active')='active'))")
        if review_filter == "unreviewed":
            clauses.append(open_album)
        else:
            # from the locks outward: there are few of them
            clauses.append(
                "a.id IN (SELECT ral.primary_artist_id FROM lib2_entity_locks rlk"
                " JOIN lib2_albums ral ON ral.id=rlk.entity_id"
                " WHERE rlk.entity_type='album')")
            clauses.append(f"NOT {open_album}")
    if quality_filter == "upgradable":
        ids = _upgradable_artist_ids(conn, " AND ".join(clauses), params)
        params["upgrade_artists"] = json.dumps(sorted(ids))
        clauses.append("a.id IN (SELECT value FROM json_each(:upgrade_artists))")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    ordered_ids: List[int] | None = None
    if by_completeness or completeness:
        # #2106/#2107: completeness is kept per artist, not in a column, so
        # the matching artists come back in name order and are filtered and
        # sorted against it here. a library is a few thousand artists
        from .artist_completeness import Completeness, artist_completeness, matches, order_ids
        facts = artist_completeness(conn)
        empty = Completeness()
        ordered_ids = [
            int(row[0]) for row in conn.execute(
                f"SELECT a.id FROM lib2_artists a {page_join} {where} ORDER BY {page_order}",
                params)
            if matches(facts.get(int(row[0]), empty), completeness)]
        if by_completeness:
            upgrades = library_upgradable_counts(conn) if sort == "upgrades" else None
            ordered_ids = order_ids(ordered_ids, sort, direction, facts, upgrades)
        total = len(ordered_ids)
    else:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM lib2_artists a {where}", params
        ).fetchone()["c"]

    if ids_only:
        # #2109: "select all that match": every id in list order, no stats
        if ordered_ids is None:
            ordered_ids = [int(row[0]) for row in conn.execute(
                f"SELECT a.id FROM lib2_artists a {page_join} {where} ORDER BY {page_order}",
                params)]
        return [{"id": i} for i in ordered_ids[:MAX_SELECT_IDS]], int(total)

    # I8: disk-space roll-up, kept separate from track_stats below — that CTE's
    # plain (unranked) tf join fans out per historical file row, which would
    # inflate a SUM(size) sharing the same join. This one joins each track's
    # single ADR-03 primary file exactly once.  perf25-03: the window function
    # over every file of the page plus the SUM on top of it is the heaviest
    # part of the statement, so it is only assembled when the caller wants it.
    # The scoping used to be an `EXISTS (...)` on a bare `FROM lib2_track_files`,
    # which the planner served by SCANNING the whole file table and evaluating
    # the EXISTS per row -- 21.7 s on a 288k-track library for a search that
    # matched ten artists (perf-audit PERF-03's shape, here in list_artists).
    # Resolving the page's track ids first and CROSS JOINing from them forces
    # the small side to lead. DISTINCT matters: a track credited to two artists
    # on the page would otherwise enter twice and split its own ROW_NUMBER
    # partition, double-counting the file in the SUM below.
    size_cte = f""",
        page_tracks AS (
            SELECT DISTINCT ta.track_id
              FROM canonical_members cm
              CROSS JOIN lib2_track_artists ta ON ta.artist_id=cm.member_id
        ),
        track_primary_files AS (
            SELECT tf.track_id, tf.size,
                   ROW_NUMBER() OVER (
                       PARTITION BY tf.track_id ORDER BY {primary_order('tf')}
                   ) AS rank
              FROM page_tracks pt
              CROSS JOIN lib2_track_files tf ON tf.track_id=pt.track_id
             WHERE COALESCE(tf.file_state, 'active') <> 'deleted'{tf_owner}
        ),
        artist_size AS (
            SELECT cm.canonical_id AS artist_id,
                   COALESCE(SUM(pf.size), 0) AS total_size_bytes
              FROM canonical_members cm
              CROSS JOIN lib2_track_artists ta ON ta.artist_id=cm.member_id
              JOIN track_primary_files pf ON pf.track_id=ta.track_id AND pf.rank=1
             GROUP BY cm.canonical_id
        )""" if include_size else ""
    size_select = "COALESCE(asz.total_size_bytes, 0)" if include_size else "0"
    size_join = "LEFT JOIN artist_size asz ON asz.artist_id=a.id" if include_size else ""
    order_count_col = f"COALESCE(ar.{rollup_column}, 0)" if rollup_column else "0"

    if collection:
        # #2106: the cards' numbers, by the one rule the kept pass also reads
        # (worked out on its own below, #2854)
        counts_select = ("COALESCE(cc.unverified_albums, 0) AS unverified_albums,"
                         " COALESCE(cc.total, 0) AS track_count,"
                         " COALESCE(cc.present, 0) AS track_files_present,"
                         " COALESCE(cc.watched, 0) AS completeness_watched")
        counts_join = "LEFT JOIN temp.lib2_artist_page_cc cc ON cc.artist_id=a.id"
    else:
        counts_select = ("COALESCE(als.unverified_albums, 0) AS unverified_albums,"
                         " COALESCE(ts.track_count, 0) AS track_count,"
                         " COALESCE(ts.track_files_present, 0) AS track_files_present")
        counts_join = "LEFT JOIN track_stats ts ON ts.artist_id=a.id"

    # #2854: the page and its alias members are worked out first, into temp
    # tables. sqlite copies a CTE's whole body into every place that names it,
    # and the completeness rule names canonical_members ~30 times; with the
    # page query (and every filter's subqueries) inside it, one request opened
    # 400+ cursors, and sqlite 3.54 (the Docker image's since 3.7.3) refuses a
    # statement past 1000 ("VIEWs and/or subqueries nested too deep"). as
    # tables each copy is one cursor
    conn.execute("DROP TABLE IF EXISTS temp.lib2_artist_page_rows")
    conn.execute("CREATE TEMP TABLE lib2_artist_page_rows"
                 " (pos INTEGER PRIMARY KEY, id INTEGER NOT NULL, order_count)")
    if ordered_ids is not None:
        # the page is already chosen: keep its order
        conn.executemany(
            "INSERT INTO temp.lib2_artist_page_rows (pos, id, order_count) VALUES (?, ?, ?)",
            [(pos, aid, pos) for pos, aid in enumerate(ordered_ids[offset:offset + limit], 1)])
    else:
        conn.execute(
            f"""INSERT INTO temp.lib2_artist_page_rows (id, order_count)
                SELECT a.id, {order_count_col}
                  FROM lib2_artists a
                  {page_join}
                  {where}
                 ORDER BY {page_order}
                 LIMIT :limit OFFSET :offset""",
            {**params, "limit": limit, "offset": offset})
    # every listed artist is canonical (the where's first clause), so its alias
    # group is itself plus the rows pointing at it: two index seeks per artist
    conn.execute("DROP TABLE IF EXISTS temp.lib2_artist_page_canon")
    conn.execute("CREATE TEMP TABLE lib2_artist_page_canon"
                 " (member_id INTEGER PRIMARY KEY, canonical_id INTEGER NOT NULL)")
    conn.execute("""INSERT OR IGNORE INTO temp.lib2_artist_page_canon (member_id, canonical_id)
                    SELECT p.id, p.id FROM temp.lib2_artist_page_rows p
                    UNION ALL
                    SELECT member.id, p.id
                      FROM temp.lib2_artist_page_rows p
                      CROSS JOIN lib2_artists member ON member.canonical_artist_id = p.id""")
    if collection:
        # the completeness rule is a statement of its own for the same reason:
        # its CTEs name each other many times over
        from .artist_completeness import _scope_parts, rule_ctes
        conn.execute("DROP TABLE IF EXISTS temp.lib2_artist_page_cc")
        conn.execute(
            "CREATE TEMP TABLE lib2_artist_page_cc AS WITH canonical_members AS ("
            " SELECT member_id, canonical_id FROM temp.lib2_artist_page_canon),"
            + rule_ctes("canonical_members", _scope_parts())
            + " SELECT artist_id, total, present, unverified_albums, watched FROM cc_completeness")
    page_artists = """
            SELECT a.*, p.order_count AS _order_count, p.pos AS _page_pos
              FROM temp.lib2_artist_page_rows p
              CROSS JOIN lib2_artists a ON a.id = p.id"""
    outer_order = "a._page_pos"
    rows = conn.execute(
        f"""
        WITH page_artists AS MATERIALIZED ({page_artists}
        ),
        -- perf25-03: only alias members that fold into an artist ON THIS PAGE
        -- matter (worked out above, #2854)
        canonical_members AS (
            SELECT member_id, canonical_id FROM temp.lib2_artist_page_canon
        ),
        -- perf25-03 scoped these to `page_artists`, but the PLANNER IGNORED
        -- it: `canonical_members` is a MATERIALIZED CTE with no index, so
        -- SQLite estimated its cardinality high and drove the join from
        -- lib2_track_artists instead -- a full scan of the largest junction
        -- table, twice, plus one of lib2_track_files, on every artist page.
        -- CROSS JOIN is an explicit join-order constraint in SQLite, so the
        -- ~78-row page CTE leads and the junction is SEEKed through
        -- idx_lib2_track_artists_artist. `page_artists` is dropped from these
        -- joins because `canonical_members` is already page-scoped.
        -- the artist's OWN releases, as 3.6.1 counted them (album artist):
        -- a feature or a compilation they appear on read "23 albums" in the
        -- table beside "3 albums" on their page
        artist_albums AS (
            SELECT cm.canonical_id AS artist_id, aa.album_id
              FROM canonical_members cm
              CROSS JOIN lib2_album_artists aa ON aa.artist_id=cm.member_id
             WHERE aa.role='primary'
            UNION
            SELECT cm.canonical_id AS artist_id, al.id
              FROM canonical_members cm
              CROSS JOIN lib2_albums al ON al.primary_artist_id=cm.member_id
        ),
        album_stats AS (
            SELECT aa.artist_id,
                   COUNT(DISTINCT CASE
                       WHEN al.album_type <> 'single'
                        AND (al.origin='library' OR {album_monitored}=1)
                       THEN al.id END) AS album_count,
                   COUNT(DISTINCT CASE
                       WHEN al.album_type = 'single'
                        AND (al.origin='library' OR {album_monitored}=1)
                       THEN al.id END) AS single_count,
                   COUNT(DISTINCT CASE
                       WHEN al.expected_track_count IS NULL
                        AND (al.origin='library' OR {album_monitored}=1)
                       THEN al.id END) AS unverified_albums
              FROM artist_albums aa
              -- CROSS JOIN for the same reason as above: with a plain JOIN the
              -- planner scanned all of lib2_albums against the page's few
              -- albums (half the artist page on a 71k-album library, review 5
              -- perf)
              CROSS JOIN lib2_albums al ON al.id=aa.album_id
             -- the same library as the track counters beside them, or the row
             -- reads "41 albums, 1 track present" from two different scopes
             WHERE {album_visible}
             GROUP BY aa.artist_id
        ),
        track_stats AS (
            SELECT cm.canonical_id AS artist_id,
                   COUNT(DISTINCT CASE
                       WHEN COALESCE(w.wanted, {track_monitored})=1
                         OR (tf.id IS NOT NULL AND COALESCE(tf.file_state, 'active') <> 'deleted')
                       THEN t.id END) AS track_count,
                   COUNT(DISTINCT CASE
                       WHEN tf.id IS NOT NULL
                        AND COALESCE(tf.file_state, 'active')
                            NOT IN ('missing_confirmed','deleted')
                       THEN t.id END) AS track_files_present
              FROM canonical_members cm
              CROSS JOIN lib2_track_artists ta ON ta.artist_id=cm.member_id
              JOIN lib2_tracks t ON t.id=ta.track_id
              LEFT JOIN lib2_wanted_tracks w
                     ON w.track_id=t.id AND w.profile_id={intent_profile_id()}
              LEFT JOIN lib2_track_files tf ON tf.track_id=t.id{tf_owner}
             GROUP BY cm.canonical_id
        ){size_cte}
        SELECT a.id, a.legacy_artist_id, a.name, a.sort_name, a.image_url, a.genres,
               a.spotify_id, a.musicbrainz_id, a.external_ids, a.soul_id, a.server_source,
               {watchlist_predicate} AS is_watched,
               {artist_monitored} AS monitored, a.monitor_new_items, a.quality_profile_id,
               a.quality_profile_explicit, a.added_at,
               COALESCE(als.album_count, 0) AS album_count,
               COALESCE(als.single_count, 0) AS single_count,
               {counts_select},
               {size_select} AS total_size_bytes
        FROM page_artists a
        LEFT JOIN album_stats als ON als.artist_id=a.id
        {counts_join}
        {size_join}
        ORDER BY {outer_order}
        """,
        {**params, "limit": limit, "offset": offset},
    ).fetchall()

    result = []
    for row in rows:
        data = dict(row)
        data["is_watched"] = bool(data["is_watched"])
        result.append(data)
    return result, int(total)
