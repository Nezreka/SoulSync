"""Global Wanted Views for Library v2 (docs §64 I2 / §74): library-wide
"Missing" and "Cutoff Unmet" lists, Lidarr-style — every wanted track across
the whole library, not scoped to one artist/album.

Both lists read the already-materialized wanted projection
(``lib2_wanted_tracks``, see :mod:`core.library2.wanted``) rather than
recomputing monitor-rule priority here, and reuse
:mod:`core.library2.quality_eval` — the exact per-track evaluation
``get_album`` already uses — so this view can never disagree with the
per-album quality badges. Read-only; never raises.
"""

from __future__ import annotations

import copy
import json
import time
from typing import Any, Dict, Iterator, List, Tuple

from core.library2 import ADMIN_PROFILE_ID
from utils.bounded_dict import put_bounded

from .quality_eval import evaluate_file, profile_targets
from .recording_links import owned_by_recording_sql
from .track_files import primary_file_rows

# A track is "consolidated away" when it deliberately has no file while its
# canonical duplicate partner (either link direction) owns one — the user
# just moved/deduped it. Mirrors api/library_v2.py's `_NOT_CONSOLIDATED_SQL`
# (kept duplicated rather than shared across the core/api layer boundary,
# same precedent as quality_upgrade.py/quality_upgrade_scanner.py's
# duplicated `_config_fingerprint`). Missing must never list these — they'd
# nag the user to redownload a duplicate they intentionally removed.
_CONSOLIDATED_ELSEWHERE_TEMPLATE = """
    EXISTS(
        SELECT 1 FROM lib2_tracks o
        JOIN lib2_track_files otf ON otf.track_id = o.id
             AND otf.path IS NOT NULL AND otf.path <> ''
             AND COALESCE(otf.file_state,'active')
                 NOT IN ('missing_confirmed','deleted'){otf_owner}
        WHERE o.id = t.canonical_track_id
           OR o.canonical_track_id = t.id
    )
"""

_HAS_FILE_TEMPLATE = """
    EXISTS (
        SELECT 1 FROM lib2_track_files tf
         WHERE tf.track_id = {track}
           AND tf.path IS NOT NULL AND tf.path <> ''
           AND COALESCE(tf.file_state,'active') NOT IN ('missing_confirmed','deleted'){tf_owner}
    )
"""


def _has_file_sql(track: str = "t.id") -> str:
    """"there is a file for this track" -- in the CALLER's library. Built per
    call because the scope belongs to whoever is asking (#1199)."""
    from core.library2.sql_util import owner_clause
    return _HAS_FILE_TEMPLATE.format(
        track=track, tf_owner=owner_clause(column="tf.owner_profile_id"))


def _fileless_wanted_ids(conn: Any, profile_id: int):
    """The profile's wanted tracks with no file in the caller's library, or
    None when there is no member counter to key them by.

    finding them reads every wanted row, and every imported file is wanted:
    ~0.8 s on 310k tracks, twice a page (the count and the page). every input
    (the wanted rows, the files, the tracks) bumps the member counter, so the
    ids are kept until it moves and are never stale (review 5 perf)."""
    from core.library2.member_version import cached_member_ids
    return cached_member_ids(
        conn,
        "SELECT w.track_id FROM lib2_wanted_tracks w"
        f" WHERE w.profile_id = {int(profile_id)} AND w.wanted = 1"
        f" AND NOT ({_has_file_sql('w.track_id')})")


def _consolidated_elsewhere_sql() -> str:
    """Same, for the duplicate a track was consolidated into."""
    from core.library2.sql_util import owner_clause
    return _CONSOLIDATED_ELSEWHERE_TEMPLATE.format(
        otf_owner=owner_clause(column="otf.owner_profile_id"))

_ROW_SELECT_TEMPLATE = """
    SELECT t.id AS track_id, t.title AS track_title,
           t.track_number, t.disc_number, {monitored} AS monitored,
           al.id AS album_id, al.title AS album_title, al.album_type,
           ar.id AS artist_id, ar.name AS artist_name,
           w.effective_profile_id
"""


def _row_select(profile_id: int) -> str:
    """The row columns, with ``monitored`` as this profile's intent.

    the column on lib2_tracks is the shared library's (the admin's); any other
    profile's wanted rows carry its own rule (review 5 R5-X1-1).
    """
    if int(profile_id) == ADMIN_PROFILE_ID:
        monitored = "t.monitored"
    else:
        monitored = ("COALESCE((SELECT mr.monitored FROM lib2_monitor_rules mr"
                     " WHERE mr.entity_type='track' AND mr.entity_id=t.id"
                     " AND mr.profile_id=:profile_id), 0)")
    return _ROW_SELECT_TEMPLATE.format(monitored=monitored)

_ROW_FROM = """
      FROM lib2_wanted_tracks w
      JOIN lib2_tracks t ON t.id = w.track_id
      JOIN lib2_albums al ON al.id = t.album_id
      JOIN lib2_artists ar ON ar.id = al.primary_artist_id
"""


def _search_clause(search: str) -> Tuple[str, Dict[str, Any]]:
    if not search:
        return "", {}
    return (
        " AND (t.title LIKE :like OR al.title LIKE :like OR ar.name LIKE :like)",
        {"like": f"%{search}%"},
    )


# #2106: one artist's tracks, by credit, the way the artist list counts them
# (an alias member's credits are the canonical artist's). each step is an
# index lookup: the alias members, then idx_lib2_track_artists_artist
_ARTIST_TRACKS = (
    "SELECT ta.track_id FROM lib2_track_artists ta"
    " WHERE ta.artist_id IN (SELECT m.id FROM lib2_artists m WHERE m.id = :artist_id"
    "  UNION SELECT m.id FROM lib2_artists m WHERE m.canonical_artist_id = :artist_id)")


def _artist_clause(artist_id: Any) -> Tuple[str, Dict[str, Any]]:
    if not artist_id:
        return "", {}
    return f" AND t.id IN ({_ARTIST_TRACKS})", {"artist_id": int(artist_id)}


def _row_dict(row: Any) -> Dict[str, Any]:
    return {
        "track_id": row["track_id"],
        "title": row["track_title"],
        "track_number": row["track_number"],
        "disc_number": row["disc_number"],
        "monitored": bool(row["monitored"]),
        "album": {
            "id": row["album_id"],
            "title": row["album_title"],
            "album_type": row["album_type"],
        },
        "artist": {
            "id": row["artist_id"],
            "name": row["artist_name"],
        },
    }


def missing_album_tracks(conn: Any, album_id: int) -> List[Dict[str, Any]]:
    """an album's track rows with no file, by Missing's own rule (#2563): no
    file in the caller's library (a suspected-missing one still counts as a
    file), not consolidated into a copy that has one, and not a recording
    that's on disk under another release. a music app shows these as songs
    it can stream on the fly, so a song you own as a single never streams
    from somewhere else inside the album."""
    rows = conn.execute(
        "SELECT t.id, t.title, t.track_number, t.disc_number, t.duration, "
        "       t.spotify_id, t.isrc, t.track_artist "
        "  FROM lib2_tracks t "
        " WHERE t.album_id = ? AND TRIM(COALESCE(t.title, '')) <> '' "
        f"  AND NOT ({_has_file_sql('t.id')}) AND NOT ({_consolidated_elsewhere_sql()}) "
        f"  AND NOT ({owned_by_recording_sql(conn, 't')}) "
        " ORDER BY COALESCE(t.disc_number, 1), COALESCE(t.track_number, 0), t.id",
        (int(album_id),)).fetchall()
    return [dict(r) for r in rows]


def list_missing(conn: Any, *, search: str = "", page: int = 1, limit: int = 75,
                 profile_id: int = ADMIN_PROFILE_ID,
                 artist_id: int | None = None) -> Tuple[List[Dict[str, Any]], int]:
    """Wanted tracks with no owned file, excluding consolidated duplicates.

    Pure-SQL pagination — "has no file" is a plain EXISTS check, no
    per-track evaluation needed.
    """
    page = max(1, int(page))
    limit = max(1, min(int(limit), 500))
    offset = (page - 1) * limit
    like_sql, like_params = _search_clause(search)
    artist_sql, artist_params = _artist_clause(artist_id)
    like_sql += artist_sql
    like_params.update(artist_params)
    fileless = _fileless_wanted_ids(conn, profile_id)
    # with the kept ids the rest of the rule is asked of those few rows only;
    # the + keeps sqlite on them, off the (profile_id, wanted) index that walks
    # every wanted row
    wanted = "+w.wanted = 1" if fileless is not None else "w.wanted = 1"
    where = (
        f"WHERE w.profile_id = :profile_id AND {wanted} "
        f"AND NOT ({_has_file_sql()}) AND NOT ({_consolidated_elsewhere_sql()})"
        # §49.6(c): the same audio may already be on disk under another
        # release. Listing it as missing would send the user to download a
        # second copy of a file they already have.
        f" AND NOT ({owned_by_recording_sql(conn, 't')})"
        + like_sql
    )
    params: Dict[str, Any] = {"profile_id": int(profile_id), **like_params}
    if fileless is not None:
        where += " AND w.track_id IN (SELECT value FROM json_each(:fileless))"
        params["fileless"] = json.dumps(fileless)

    total = conn.execute(
        f"SELECT COUNT(*) AS c {_ROW_FROM} {where}", params
    ).fetchone()["c"]

    rows = conn.execute(
        f"""{_row_select(profile_id)}
        {_ROW_FROM}
        {where}
        ORDER BY ar.sort_name COLLATE NOCASE, ar.name COLLATE NOCASE,
                 al.title COLLATE NOCASE, t.disc_number, t.track_number
        LIMIT :limit OFFSET :offset""",
        {**params, "limit": limit, "offset": offset},
    ).fetchall()
    return [_row_dict(r) for r in rows], int(total)


#: Candidate rows held in memory at once while evaluating upgrade candidacy.
_EVALUATION_CHUNK = 2000


def list_cutoff_unmet(conn: Any, *, search: str = "", page: int = 1, limit: int = 75,
                      profile_id: int = ADMIN_PROFILE_ID,
                      artist_id: int | None = None) -> Tuple[List[Dict[str, Any]], int]:
    """Wanted tracks with a file that doesn't meet their quality profile's
    cutoff yet.

    Whether a file is an upgrade candidate depends on evaluating it against
    its resolved quality profile's ranked targets — not expressible in SQL —
    so this fetches every wanted+owned candidate, evaluates each in Python
    (grouped by the small set of distinct profiles actually in use, not one
    profile lookup per track), then paginates the filtered result.
    """
    page = max(1, int(page))
    limit = max(1, min(int(limit), 500))
    unmet = _cutoff_unmet_cached(conn, search=search, profile_id=profile_id)
    if artist_id:
        # the kept list is the whole library's; one artist is a slice of it
        mine = {int(r[0]) for r in conn.execute(_ARTIST_TRACKS, {"artist_id": int(artist_id)})}
        unmet = [row for row in unmet if int(row["track_id"]) in mine]
    total = len(unmet)
    offset = (page - 1) * limit
    # copies: the cached rows outlive this request
    return copy.deepcopy(unmet[offset:offset + limit]), total


# every imported file is wanted, so the tab evaluates the whole library
# (~300k files, ~19s) to show 75 rows, and did it again for every page. the
# evaluated list is kept per profile and search while nothing it reads has
# changed: the files (newest id, last update), the wanted flags and the
# quality profiles. a minute at most either way.
_CUTOFF_TTL = 60.0
_cutoff_cache: Dict[Any, Tuple[float, Any, List[Dict[str, Any]]]] = {}


def _cutoff_fingerprint(conn: Any, profile_id: int) -> Tuple[Any, ...]:
    # three reads, each answered by an index (rowid, the smallest index,
    # idx_lib2_track_files_updated). as one statement it was a full scan of
    # the file table, 4.5 s at 300k on every page, hit or miss (review 5
    # R5-G-2)
    files = (
        conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0],
        conn.execute("SELECT COUNT(*) FROM lib2_track_files").fetchone()[0],
        conn.execute("SELECT MAX(updated_at) FROM lib2_track_files").fetchone()[0],
    )
    wanted = conn.execute(
        "SELECT COUNT(*), SUM(wanted), MAX(updated_at) FROM lib2_wanted_tracks "
        "WHERE profile_id=?", (int(profile_id),)).fetchone()
    profiles = conn.execute(
        "SELECT group_concat(id || ':' || COALESCE(updated_at, '')) FROM quality_profiles"
    ).fetchone()
    return (*tuple(files), *tuple(wanted), profiles[0])


def _cutoff_unmet_cached(conn: Any, *, search: str, profile_id: int) -> List[Dict[str, Any]]:
    db_file = conn.execute("PRAGMA database_list").fetchone()[2]
    # the rows depend on which library's files count (_has_file_sql's owner
    # clause): "all libraries" and "shared" both map to profile 1, so the
    # scope is part of the key, or one was served the other's list
    from core.library2.sql_util import owner_clause
    key = (db_file, int(profile_id), search or "", owner_clause(column="tf.owner_profile_id"))
    fingerprint = _cutoff_fingerprint(conn, profile_id)
    hit = _cutoff_cache.get(key)
    if hit and hit[1] == fingerprint and time.monotonic() - hit[0] < _CUTOFF_TTL:
        return hit[2]
    unmet = list(iter_cutoff_unmet(conn, search=search, profile_id=profile_id))
    # keyed by the search text too: every search typed kept its whole list
    put_bounded(_cutoff_cache, key, (time.monotonic(), fingerprint, unmet), 32)
    return unmet


def iter_cutoff_unmet(conn: Any, *, search: str = "",
                      profile_id: int = ADMIN_PROFILE_ID) -> Iterator[Dict[str, Any]]:
    """The Cutoff Unmet rows in list order (also the Songs view's "Could be
    better" filter, upstream #1906)."""
    like_sql, like_params = _search_clause(search)
    where = (
        "WHERE w.profile_id = :profile_id AND w.wanted = 1 "
        f"AND ({_has_file_sql()})"
        + like_sql
    )
    params: Dict[str, Any] = {"profile_id": int(profile_id), **like_params}

    # `evaluate_file` genuinely cannot run in SQL, so every wanted+owned track
    # has to be looked at -- but they must not all be RESIDENT at once. This
    # used to `fetchall()` the whole library and then hand every id to
    # `primary_file_rows` in one `IN (...)`: 36 MB of transient Python objects
    # at 14k tracks, extrapolating to ~800 MB per concurrent request at 320k,
    # on top of the bind-variable ceiling that made it a hard 500 (PERF-02).
    #
    # The cursor is walked in chunks instead. Peak memory is one chunk plus the
    # SURVIVORS, and survivors are by definition the upgrade candidates -- a
    # small fraction of a library, and the only thing `total` needs.
    cursor = conn.execute(
        f"""{_row_select(profile_id)}
        {_ROW_FROM}
        {where}
        ORDER BY ar.sort_name COLLATE NOCASE, ar.name COLLATE NOCASE,
                 al.title COLLATE NOCASE, t.disc_number, t.track_number""",
        params,
    )

    profile_rows: Dict[int, Dict[str, Any]] = {}
    targets_cache: Dict[Any, Tuple[List[Any], str, int]] = {}

    def _targets_for(pid: Any) -> Tuple[List[Any], str, int]:
        if pid not in targets_cache:
            if pid is not None and pid not in profile_rows:
                prow = conn.execute(
                    "SELECT * FROM quality_profiles WHERE id=?", (int(pid),)
                ).fetchone()
                if prow is not None:
                    profile_rows[int(pid)] = dict(prow)
            targets_cache[pid] = profile_targets(profile_rows.get(pid))
        return targets_cache[pid]

    while True:
        chunk = cursor.fetchmany(_EVALUATION_CHUNK)
        if not chunk:
            break
        files = primary_file_rows(conn, [int(r["track_id"]) for r in chunk])
        for row in chunk:
            pid = (int(row["effective_profile_id"])
                   if row["effective_profile_id"] is not None else None)
            targets, policy, cutoff_index = _targets_for(pid)
            file_row = files.get(int(row["track_id"]))
            ev = evaluate_file(file_row, targets, policy, cutoff_index)
            if ev["upgrade_candidate"] is not True:
                continue
            entry = _row_dict(row)
            entry["meets_profile"] = ev["meets_profile"]
            entry["file"] = {
                "format": file_row.get("format") if file_row else None,
                "bitrate": file_row.get("bitrate") if file_row else None,
                "sample_rate": file_row.get("sample_rate") if file_row else None,
                "bit_depth": file_row.get("bit_depth") if file_row else None,
                "quality_tier": file_row.get("quality_tier") if file_row else None,
            }
            yield entry


__all__ = ["iter_cutoff_unmet", "list_missing", "list_cutoff_unmet"]
