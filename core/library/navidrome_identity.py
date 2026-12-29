"""Validate Navidrome playlist IDs and repair confirmed same-path rekeys."""
from collections import defaultdict
from contextvars import ContextVar
from functools import wraps
from inspect import signature
import posixpath
import time


class IdentityError(RuntimeError):
    pass


class InventoryTooLarge(IdentityError):
    """The whole-library read cannot finish: more songs than it can page
    through in its time budget or its safety cap. Not a fault of the
    server; callers fall back to asking about the songs they care about."""


def _path(value):
    return posixpath.normpath(str(value).replace('\\', '/')) if value else ''


def _request(client, endpoint, params=None):
    return client._make_request(endpoint, params, timeout=(3.05, 10))


# How long a playlist write waits out a running library scan. Downloads
# trigger scans, so a pipeline that just fetched tracks routinely reaches its
# write mid-scan; refusing outright threw away a whole sync's matching.
PLAYLIST_WRITE_SCAN_WAIT = 180
_SCAN_POLL_SECONDS = 5


def _scan_stamp(client, wait=0):
    """The scan counter once Navidrome is idle. ``wait`` seconds of polling
    ride out a running (or briefly unreachable) scan before giving up."""
    deadline = time.monotonic() + wait
    while True:
        response = _request(client, 'getScanStatus')
        state = (response or {}).get('scanStatus')
        if isinstance(state, dict) and state.get('scanning') is False:
            return state.get('count')
        if time.monotonic() >= deadline:
            raise IdentityError('Navidrome scan state is unavailable or a scan is running')
        time.sleep(_SCAN_POLL_SECONDS)


def read_inventory(client, page_size=500, scan_wait=0):
    """A fresh, complete OpenSubsonic search3 inventory; never return partial data."""
    before = _scan_stamp(client, wait=scan_wait)
    deadline = time.monotonic() + 60
    songs = {}
    offset = 0
    while offset < 1000000:
        params = dict(query='', artistCount=0, albumCount=0, songCount=page_size, songOffset=offset)
        if time.monotonic() > deadline:
            raise InventoryTooLarge('Navidrome inventory timed out; no changes made')
        # Whole server: a selected folder must not make other live IDs look obsolete.
        response = _request(client, 'search3', params)
        result = (response or {}).get('searchResult3')
        if not isinstance(result, dict):
            raise IdentityError('Incomplete Navidrome song inventory; no changes made')
        page = result.get('song', [])
        if not isinstance(page, list):
            raise IdentityError('Invalid Navidrome song inventory')
        for song in page:
            sid = str(song.get('id') or '') if isinstance(song, dict) else ''
            if not sid or sid in songs:
                raise IdentityError('Missing or repeated song ID in Navidrome inventory')
            songs[sid] = song
        if not page:
            if _scan_stamp(client) != before:
                raise IdentityError('Navidrome library changed while reading its inventory')
            return songs
        # Keep paging even after a short page: servers may cap the requested size.
        offset += len(page)
    raise InventoryTooLarge('Navidrome inventory exceeded its safety limit')


# More ids than this in one targeted lookup is not a rekey but something
# bigger; leave it alone rather than send thousands of requests.
_LOOKUP_LIMIT = 2000


def _get_song(client, sid):
    """The live song for one id, None when Navidrome says it does not have
    it. Anything short of an explicit "not found" (a timeout, an HTTP
    error, a refused login, an unreadable answer) is no evidence and raises: the
    callers only ever act on proof that an id is gone."""
    from core.navidrome_client import last_call_api_error_code
    response = _request(client, 'getSong', {'id': sid})
    song = (response or {}).get('song')
    if isinstance(song, dict) and str(song.get('id') or '') == str(sid):
        return song
    # Subsonic error 70 ("the requested data was not found"), answered to
    # this very call: an HTTP 404 or a timeout leaves the code unset
    if response is None and str(last_call_api_error_code()) == '70':
        return None
    raise IdentityError(f'Navidrome gave no clear answer for song {sid}; no changes made')


def read_songs(client, ids, scan_wait=0):
    """The live songs among ``ids``, one getSong each, and the ids Navidrome
    says it does not have. The same fence as read_inventory: the library
    must be idle before and unchanged after, or nothing is returned."""
    ids = list(dict.fromkeys(str(i) for i in ids if i))
    if not ids:
        return {}, []
    if len(ids) > _LOOKUP_LIMIT:
        raise IdentityError(f'{len(ids)} Navidrome songs to check one by one; no changes made')
    before = _scan_stamp(client, wait=scan_wait)
    songs, gone = {}, []
    for sid in ids:
        song = _get_song(client, sid)
        if song is None:
            gone.append(sid)
        else:
            songs[sid] = song
    if _scan_stamp(client) != before:
        raise IdentityError('Navidrome library changed while checking its songs')
    return songs, gone


def _tail(path):
    """artist/album/file, the part of a path every mount agrees on. soulsync
    writes rows in its own view (/Media/Music/...) while navidrome reports
    its own (/music/...), so a raw compare never matched those rows (#1571)."""
    parts = [p for p in path.split('/') if p]
    return '/'.join(parts[-3:]).casefold() if len(parts) >= 3 else ''


def _by_path(songs):
    paths = defaultdict(list)
    for sid, song in songs.items():
        path = _path(song.get('path'))
        if path:
            paths[path].append(sid)
            tail = _tail(path)
            if tail:
                paths[('tail', tail)].append(sid)
    return paths


def _live_candidates(paths, stored_path):
    """Live song ids at a stored path: the exact path first, then the same
    artist/album/file under another mount. Callers still require exactly one
    and the same recording, so a tail shared by two songs resolves nothing."""
    path = _path(stored_path)
    if not path:
        return []
    exact = paths.get(path)
    if exact:
        return exact
    tail = _tail(path)
    return paths.get(('tail', tail), []) if tail else []


def _rekey_candidates(same_file_ids, old, paths, songs):
    """Live ids that may be this stale row's song, best evidence first.

    1. the path Navidrome reported for it (server_path, #1573), or file_path
       on rows from before that column, exactly
    2. another row for the same local file whose id is live: navidrome
       re-keyed the song and the scan already brought the new row in
    3. the artist/album/file tail of either path (#1571)
    """
    server_path, file_path = old.get('server_path'), old.get('file_path')
    for stored in (server_path, file_path):
        exact = paths.get(_path(stored)) if stored else None
        if exact:
            return exact
    live = [sid for sid in same_file_ids if sid in songs]
    if live:
        return live
    for stored in (server_path, file_path):
        candidates = _live_candidates(paths, stored)
        if candidates:
            return candidates
    return []


def _same_recording(old, song):
    title = ' '.join(str(old.get('title') or '').casefold().split())
    current = ' '.join(str(song.get('title') or '').casefold().split())
    if not title or title != current:
        return False
    from core.matching.recording_length import durations_compatible
    return durations_compatible(old.get('duration'), float(song.get('duration') or 0) * 1000)


# The catalogue is Library v2, so a Navidrome song id is not a row id: it lives
# in lib2_media_server_mappings, with lib2_tracks.server_source/server_id kept as
# a compatibility projection of the last observed one. Both are read, mapping
# first, exactly as get_all_track_ids_for_server resolves a server id.
_TRACK_BY_SERVER_ID = """
    SELECT t.id AS track_id, t.title AS title, t.duration AS duration,
           (SELECT f.path FROM lib2_track_files f
             WHERE f.track_id = t.id
               AND COALESCE(f.file_state, 'active') = 'active'
               AND f.path IS NOT NULL AND TRIM(f.path) <> ''
             ORDER BY f.is_primary DESC, f.id LIMIT 1) AS file_path
      FROM lib2_tracks t
     WHERE t.id = (
             SELECT m.entity_id FROM lib2_media_server_mappings m
              WHERE m.entity_type='track' AND m.server_source='navidrome'
                AND m.server_id = ?
           )
        OR (t.server_source='navidrome' AND t.server_id = ?)
     LIMIT 1
"""


def resolve_tracks(tracks, songs, db, skipped=None, ambiguous=None, complete=True):
    """live navidrome tracks for these ids. an id we can't safely resolve is
    left out instead of sinking the whole write (#1715): one deleted song
    used to block every other track on the playlist. nothing resolving at
    all still raises.

    the left-out ids are split by what the evidence proves (#1754):
    ``skipped`` gets the ones with NO live candidate at all — the verified
    complete inventory holds nothing at their stored path or under their
    file, so the song is gone from the server. ``ambiguous`` gets the ones
    a rekey might explain but cannot prove (several live candidates, or
    the one candidate is a different recording): uncertainty, not
    deletion, and callers must not treat them as missing.

    ``complete=False``: ``songs`` is partial evidence (a library too large
    to read whole), so no candidate proves nothing and the id is ambiguous."""
    from core.navidrome_client import NavidromeTrack
    paths = _by_path(songs)
    resolved = []
    unresolved = []
    uncertain = []
    for track in tracks:
        sid = str(getattr(track, 'ratingKey', None) or getattr(track, 'id', None)
                  or (track.get('id', '') if isinstance(track, dict) else ''))
        if sid not in songs:
            with db._get_connection() as conn:
                row = conn.execute(_TRACK_BY_SERVER_ID, (sid, sid)).fetchone()
                old = dict(row) if row else {}
                # Upstream #1573, on the mapping table: a Navidrome id the scan
                # already filed for another catalogue row of the same local
                # file is the song the server re-keyed to.
                same_file = [str(r[0]) for r in conn.execute(
                    "SELECT m.server_id FROM lib2_media_server_mappings m "
                    "JOIN lib2_track_files f ON f.track_id = m.entity_id "
                    "WHERE m.entity_type='track' AND m.server_source='navidrome' "
                    "AND f.path=? AND COALESCE(f.file_state, 'active')='active' "
                    "AND m.server_id<>?",
                    (old['file_path'], sid))] if old.get('file_path') else []
            candidates = _rekey_candidates(same_file, old, paths, songs) if old else []
            if len(candidates) == 1 and _same_recording(old, songs[candidates[0]]):
                sid = candidates[0]
            elif not candidates and complete:
                unresolved.append(sid)
                continue
            else:
                uncertain.append(sid)
                continue
        resolved.append(NavidromeTrack(songs[sid], None))
    # extend BEFORE the raise: an all-dead write still has to hand its
    # drops to the caller (#1754), or those tracks stay "matched" forever
    if skipped is not None:
        skipped.extend(unresolved)
    if ambiguous is not None:
        ambiguous.extend(uncertain)
    if (unresolved or uncertain) and not resolved:
        raise IdentityError(f'Cannot safely resolve Navidrome song {(unresolved + uncertain)[0]}; playlist left unchanged. Run a library scan.')
    return resolved


def repair_rekeyed_tracks(db, songs, server_ids=None):
    """Re-point Navidrome song ids that the server has reissued.

    Upstream merges two rows of the legacy ``tracks`` table here, because there
    the song id IS the row id: a rekey mints a second row and the repair has to
    move every enrichment column and foreign key onto it before deleting the
    old one. The catalogue does not work that way. A lib2 track keeps its
    identity for life and the server's id is held beside it in
    ``lib2_media_server_mappings``, so a rekey is a stale *mapping* and nothing
    else -- no row is merged, no column is copied, and no catalogue row is ever
    deleted here. Only the mapping table and the two projection columns on
    lib2_tracks are written.

    The safety rules are upstream's, unchanged: never touch an id the server
    still lists, never an unmatched file, never an ambiguous path, and only
    when the file at that path is recognisably the same recording.
    """
    paths = _by_path(songs)
    repaired = 0
    # ``server_ids``: only these mappings (the ids of same-file pairs, with
    # ``songs`` holding just their live answers), for a library too large to
    # read whole. Every other mapping is left alone: an id missing from a
    # partial ``songs`` proves nothing.
    only = sorted({str(i) for i in server_ids}) if server_ids is not None else None
    with db._get_connection() as conn:
        conn.execute('BEGIN IMMEDIATE')
        rows = conn.execute(("""
            SELECT m.id AS mapping_id, m.server_id AS server_id,
                   t.id AS track_id, t.title AS title, t.duration AS duration,
                   (SELECT f.path FROM lib2_track_files f
                     WHERE f.track_id = t.id
                       AND COALESCE(f.file_state, 'active') = 'active'
                       AND f.path IS NOT NULL AND TRIM(f.path) <> ''
                     ORDER BY f.is_primary DESC, f.id LIMIT 1) AS file_path
              FROM lib2_media_server_mappings m
              JOIN lib2_tracks t ON t.id = m.entity_id
             WHERE m.entity_type='track' AND m.server_source='navidrome'
        """ + (f" AND m.server_id IN ({','.join('?' * len(only))})" if only else '')),
            tuple(only or ())).fetchall() if only is None or only else []
        live_ids = {str(r['server_id']) for r in rows if str(r['server_id']) in songs}
        # one pass, not a query per stale row (upstream): the Navidrome ids
        # filed for each local file
        by_file = defaultdict(list)
        for r in rows:
            if r['file_path']:
                by_file[r['file_path']].append(str(r['server_id']))
        for row in rows:
            old_id = str(row['server_id'])
            if old_id in songs:
                continue
            same_file = [i for i in by_file.get(row['file_path'], []) if i != old_id]
            candidates = _rekey_candidates(same_file, dict(row), paths, songs)
            if len(candidates) != 1:
                continue
            new_id = candidates[0]
            if not _same_recording(dict(row), songs[new_id]):
                continue
            if new_id in live_ids:
                # The sync already filed the live id, on this row or on a twin
                # it created for the same file. UNIQUE(entity_type,
                # server_source, server_id) would reject a second claim, and a
                # duplicate catalogue row is core/library2/dedup_repair.py's
                # business, not ours. Drop the obsolete mapping and stop, after
                # the match cache follows the id (G10-4: it kept the dead one)
                from core.library2.media_mappings import repoint_server_track_id
                repoint_server_track_id(conn, 'navidrome', old_id, new_id)
                conn.execute("DELETE FROM lib2_media_server_mappings WHERE id=?",
                             (row['mapping_id'],))
                repaired += 1
                continue
            conn.execute(
                "UPDATE lib2_media_server_mappings "
                "SET server_id=?, last_seen_at=CURRENT_TIMESTAMP WHERE id=?",
                (new_id, row['mapping_id']))
            # the projection follows the mapping, so the compatibility reads
            # (get_all_track_ids_for_server, the server_source CASE in the
            # ownership queries) do not keep answering with the dead id
            conn.execute(
                "UPDATE lib2_tracks SET server_id=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND server_source='navidrome' AND server_id=?",
                (new_id, row['track_id'], old_id))
            for table, column in (('manual_library_track_matches', 'library_track_id'),
                                  ('sync_match_cache', 'server_track_id')):
                try:
                    conn.execute(
                        f'UPDATE {table} SET {column}=? WHERE {column}=? AND server_source=?',
                        (new_id, old_id, 'navidrome'))
                except Exception as exc:  # noqa: BLE001
                    # these two are caches; a schema that predates either of
                    # them must not abort the repair
                    from utils.logging_config import get_logger
                    get_logger('navidrome_identity').debug(
                        "identity repoint skipped for %s.%s: %s", table, column, exc)
            live_ids.add(new_id)
            repaired += 1
        conn.commit()
    return repaired


_active_write = ContextVar('navidrome_validated_write', default=None)


# Paths shared by two or more active files, read off the path index (one
# ordered walk, ~12 s on 1.2M files), and only then the Navidrome mappings of
# those few files. Grouping every mapped file by path from the mapping side
# sorted the whole library in a temp b-tree on each library update: 80 s on
# average, 327 s at worst, before the precheck could say "nothing to do".
_SAME_PATH_PAIRS = """
    WITH shared AS (
        SELECT f.path FROM lib2_track_files f INDEXED BY idx_lib2_track_files_path
         WHERE f.path IS NOT NULL AND f.path <> ''
           AND COALESCE(f.file_state, 'active') = 'active'
         GROUP BY f.path
        HAVING COUNT(DISTINCT f.track_id) > 1
    )
    SELECT f.path AS path, m.entity_id AS track_id, m.server_id AS server_id
      FROM shared
      JOIN lib2_track_files f
        ON f.path = shared.path AND COALESCE(f.file_state, 'active') = 'active'
      JOIN lib2_media_server_mappings m
        ON m.entity_type = 'track' AND m.entity_id = f.track_id
       AND m.server_source = 'navidrome'
"""


def same_path_pairs(db):
    """{path: [navidrome server ids]} for every live file that two or more
    Navidrome-mapped catalogue tracks share: where a rekey shows up, the sync
    files the reissued id beside the one it replaced."""
    with db._get_connection() as conn:
        try:
            rows = conn.execute(_SAME_PATH_PAIRS).fetchall()
        except Exception as exc:  # noqa: BLE001
            if 'no such index' not in str(exc):
                raise
            # a catalogue without the path index (an older schema, a test
            # fixture): the same question without the hint
            rows = conn.execute(_SAME_PATH_PAIRS.replace(
                'INDEXED BY idx_lib2_track_files_path', '')).fetchall()
    tracks = defaultdict(dict)
    for row in rows:
        path, track_id, server_id = (row['path'], row['track_id'], row['server_id']) \
            if hasattr(row, 'keys') else tuple(row)
        tracks[path][track_id] = str(server_id)
    return {path: sorted(ids.values()) for path, ids in tracks.items() if len(ids) > 1}


# The whole-library walk above is 1-3 s with a warm cache but 70-90 s when the
# disk is cold or busy, and it ran after every library update (hourly) with
# the background workers paused. A rekey shows up as a new catalogue track
# filed beside the old one: a new file row or a new Navidrome mapping. So
# between whole walks only the paths of rows added since the last check are
# looked at, plus the shared paths already known. The whole walk still runs
# on the first check of a process and at least once a day, which also
# catches a pair made by a path change of an existing row.
SAME_PATH_FULL_WALK_SECONDS = 24 * 3600
_same_path_state = {}

# NOT INDEXED keeps the first part on the rowid range: a plain UNION let the
# planner walk the whole path index instead (11 s on 1.2M files), and UNION
# ALL needs no sort (the caller makes a set)
_NEW_ROW_PATHS = """
    SELECT f.path FROM lib2_track_files f NOT INDEXED
     WHERE f.id > ? AND f.path IS NOT NULL AND f.path <> ''
    UNION ALL
    SELECT f.path FROM lib2_media_server_mappings m
      JOIN lib2_track_files f ON f.track_id = m.entity_id
     WHERE m.id > ? AND m.entity_type = 'track' AND m.server_source = 'navidrome'
       AND f.path IS NOT NULL AND f.path <> ''
"""

_PAIRS_AMONG = """
    WITH wanted(path) AS (SELECT value FROM json_each(?)),
    shared AS (
        SELECT f.path FROM lib2_track_files f
         WHERE f.path IN (SELECT path FROM wanted)
           AND COALESCE(f.file_state, 'active') = 'active'
         GROUP BY f.path
        HAVING COUNT(DISTINCT f.track_id) > 1
    )
    SELECT f.path AS path, m.entity_id AS track_id, m.server_id AS server_id
      FROM shared
      JOIN lib2_track_files f
        ON f.path = shared.path AND COALESCE(f.file_state, 'active') = 'active'
      JOIN lib2_media_server_mappings m
        ON m.entity_type = 'track' AND m.entity_id = f.track_id
       AND m.server_source = 'navidrome'
"""


def _group_pairs(rows):
    tracks = defaultdict(dict)
    for row in rows:
        path, track_id, server_id = (row['path'], row['track_id'], row['server_id']) \
            if hasattr(row, 'keys') else tuple(row)
        tracks[path][track_id] = str(server_id)
    return {path: sorted(ids.values()) for path, ids in tracks.items() if len(ids) > 1}


def _high_marks(conn):
    def top(table):
        row = conn.execute(f"SELECT MAX(id) FROM {table}").fetchone()
        return int((row[0] if row else 0) or 0)
    return top('lib2_track_files'), top('lib2_media_server_mappings')


def pairs_to_check(db, now=None):
    """same_path_pairs for the post-scan repair, without walking the whole
    library each time: the whole walk on the first check of the process and
    once a day, otherwise only the paths of the file rows and Navidrome
    mappings added since the last check and the shared paths already known.
    Never raises for a missing index (same_path_pairs falls back)."""
    import json
    now = time.time() if now is None else now
    path = getattr(db, 'database_path', None)
    key = path or id(db)
    state = _same_path_state.get(key)
    if state is not None and not path and state.get('db') is not db:
        state = None  # an id reused by another catalogue object
    with db._get_connection() as conn:
        marks = _high_marks(conn)
        if state is not None and now - state['at'] < SAME_PATH_FULL_WALK_SECONDS:
            paths = {str(r[0]) for r in conn.execute(
                _NEW_ROW_PATHS, (state['file_id'], state['map_id']))}
            paths |= state['paths']
            pairs = _group_pairs(conn.execute(
                _PAIRS_AMONG, (json.dumps(sorted(paths)),)).fetchall()) if paths else {}
            state.update(file_id=marks[0], map_id=marks[1], paths=set(pairs))
            return pairs
    pairs = same_path_pairs(db)
    _same_path_state[key] = dict(at=now, file_id=marks[0], map_id=marks[1], paths=set(pairs),
                                 db=None if path else db)
    return pairs


def has_same_path_duplicates(db):
    """Whether any two Navidrome rows share a file path, the only case the
    rekey repair has work for. The one place that knows which table holds
    the server's rows: a catalogue with a different layout changes this
    query and nothing else."""
    return bool(same_path_pairs(db))


def repair_if_needed(db, client):
    """The post-scan repair as one call. Returns the number of rows merged
    (0 when nothing was needed).

    Only the ids of same-path pairs can have been reissued, so those are
    asked about one by one first: when Navidrome still has every one of
    them (the usual case: one file filed under two tracks) there is nothing
    to repair, and no inventory is read. A gone id is repaired from the
    complete inventory as before; a library too large to read whole is
    repaired from the pairs' own live songs, the evidence a rekey leaves."""
    pairs = pairs_to_check(db)
    if not pairs:
        return 0
    ids = sorted({sid for group in pairs.values() for sid in group})
    if len(ids) > _LOOKUP_LIMIT:
        # an album in one file with a cue sheet shares its path too. too many
        # to ask about: the whole list, or nothing on a library too large for it
        return repair_rekeyed_tracks(db, read_inventory(client))
    songs, gone = read_songs(client, ids)
    if not gone:
        return 0
    try:
        return repair_rekeyed_tracks(db, read_inventory(client))
    except InventoryTooLarge:
        return repair_rekeyed_tracks(db, songs, server_ids=ids)


def _songs_for_write(client, db, wanted, current):
    """Live song evidence for a playlist write, and whether it is complete.

    The complete inventory, as before, when the library can be read whole.
    When it is too large for that: the playlist's own entries, one getSong
    for each wanted id it does not hold, and for an id Navidrome says it
    does not have, its same-file siblings and the songs sharing its title.
    That evidence is partial, so an id with no candidate in it is unproven,
    not dead (the second value is False)."""
    try:
        return read_inventory(client, scan_wait=PLAYLIST_WRITE_SCAN_WAIT), True
    except InventoryTooLarge:
        pass
    missing = [sid for sid in wanted if sid not in current]
    songs, gone = read_songs(client, missing, scan_wait=PLAYLIST_WRITE_SCAN_WAIT)
    songs.update(current)
    if not gone:
        return songs, True
    extra = set()
    titles = set()
    with db._get_connection() as conn:
        for sid in gone:
            row = conn.execute(_TRACK_BY_SERVER_ID, (sid, sid)).fetchone()
            if not row:
                continue
            row = dict(row)
            if row.get('title'):
                titles.add(str(row['title']))
            if row.get('file_path'):
                extra.update(str(r[0]) for r in conn.execute(
                    "SELECT m.server_id FROM lib2_media_server_mappings m "
                    "JOIN lib2_track_files f ON f.track_id = m.entity_id "
                    "WHERE m.entity_type='track' AND m.server_source='navidrome' "
                    "AND f.path=? AND COALESCE(f.file_state, 'active')='active' "
                    "AND m.server_id<>?", (row['file_path'], sid)))
    siblings, _ = read_songs(client, sorted(extra - set(songs)))
    songs.update(siblings)
    for title in sorted(titles):
        response = _request(client, 'search3', dict(
            query=title, artistCount=0, albumCount=0, songCount=100))
        result = (response or {}).get('searchResult3')
        if not isinstance(result, dict):
            raise IdentityError('Navidrome title search failed; no changes made')
        wanted_title = ' '.join(title.casefold().split())
        for song in result.get('song', []) or []:
            if (isinstance(song, dict) and song.get('id')
                    and ' '.join(str(song.get('title') or '').casefold().split()) == wanted_title):
                songs.setdefault(str(song['id']), song)
    return songs, False


def validated_playlist_write(method):
    """Validate once across nested update/create calls; verify server contents."""
    @wraps(method)
    def guarded(client, *args, **kwargs):
        if _active_write.get() is client:
            return method(client, *args, **kwargs)
        bound = signature(method).bind(client, *args, **kwargs)
        name = bound.arguments.get('name', bound.arguments.get('playlist_name'))
        tracks = list(bound.arguments['tracks'])
        # The caller can read which of its tracks this write had to drop
        # (server no longer has them) off the client afterwards; reset up
        # front so a write that never reaches resolution cannot leak a
        # previous write's drops into a later sync (#1754). ``skipped``
        # collects the proven-dead ids as resolution finds them — declared
        # here so the except path can still hand them over when
        # resolution itself raises (an all-dead write).
        client._last_validated_write_skipped = []
        skipped = []
        ambiguous = []
        from database.music_database import get_database
        from utils.logging_config import get_logger
        logger = get_logger('navidrome_identity')
        try:
            if not client.ensure_connection():
                return False
            if not tracks and not (
                # #1543: creating an EMPTY playlist is legal (new mirror
                # with no library matches yet). Emptying an existing one
                # via update is still refused — the method itself enforces
                # that, and the sync service never sends empty updates.
                method.__name__ == 'create_playlist'
                and not bound.arguments.get('playlist_id')
            ):
                raise IdentityError('No validated matches; existing playlist left unchanged')
            playlist_id = bound.arguments.get('playlist_id')
            if not playlist_id:
                playlists = client.get_playlists_by_name(name)
                playlist_id = playlists[0].id if playlists else None
            current = {}
            if playlist_id:
                response = _request(client, 'getPlaylist', {'id': playlist_id})
                playlist_data = (response or {}).get('playlist')
                if not isinstance(playlist_data, dict):
                    raise IdentityError('Cannot read current playlist; no changes made')
                current = {str(t['id']): t for t in playlist_data.get('entry', [])}
            wanted = {str(getattr(t, 'ratingKey', None) or getattr(t, 'id', None)
                          or (t.get('id', '') if isinstance(t, dict) else '')) for t in tracks}
            # An unchanged/subset playlist already supplies live song evidence.
            # Only new or stale IDs require a complete catalogue read.
            complete = True
            if wanted <= current.keys():
                songs = current
            else:
                songs, complete = _songs_for_write(client, get_database(), wanted, current)
            # ``complete`` only when it is not: the plain call stays the one
            # every caller and test double already knows
            tracks = resolve_tracks(tracks, songs, get_database(), skipped, ambiguous,
                                    **({} if complete else {'complete': False}))
            # Hand the proven-dead drops to the caller (#1754): a track
            # navidrome no longer has is not on the playlist and not in
            # the library, and the sync layer treats it as missing
            # (wishlist) instead of counting it as synced. Ambiguous ids
            # stay log-only: a rekey might explain them, so they are not
            # evidence of deletion. The log lines stay for diagnosis.
            client._last_validated_write_skipped = list(skipped)
            expected = {str(t.ratingKey) for t in tracks}
            if skipped or ambiguous:
                # an unresolved id might be a song navidrome re-keyed, and
                # the new key could be sitting in this playlist. a write
                # that would drop anything already there waits until we
                # can tell.
                if method.__name__ != 'append_to_playlist' and set(current) - expected:
                    raise IdentityError(f'Cannot safely resolve Navidrome song {(skipped + ambiguous)[0]}; playlist left unchanged. Run a library scan.')
                if skipped:
                    logger.warning('Playlist %r: skipped %d track(s) navidrome no longer has (%s)',
                                   name, len(skipped), ', '.join(skipped[:5]))
                if ambiguous:
                    logger.warning('Playlist %r: left out %d track(s) that could not be safely resolved (%s)',
                                   name, len(ambiguous), ', '.join(ambiguous[:5]))
            if method.__name__ == 'append_to_playlist':
                expected.update(current)
            token = _active_write.set(client)
            try:
                bound.arguments['tracks'] = tracks
                success = method(*bound.args, **bound.kwargs)
            finally:
                _active_write.reset(token)
            if not success:
                return False
            if method.__name__ == 'append_to_playlist':
                # old wrong matches the append took off on purpose (#1801)
                expected -= {str(r) for r in
                             getattr(client, '_last_append_removed', None) or ()}
            playlist_id = bound.arguments.get('playlist_id')
            if not playlist_id:
                playlists = client.get_playlists_by_name(name)
                if not playlists:
                    raise IdentityError('Playlist write could not be verified')
                playlist_id = playlists[0].id
            response = _request(client, 'getPlaylist', {'id': playlist_id})
            actual = (response or {}).get('playlist')
            if not isinstance(actual, dict) or {str(t['id']) for t in actual.get('entry', [])} != expected:
                raise IdentityError('Navidrome did not retain the requested playlist tracks; sync is not complete')
            return True
        except Exception as exc:
            # a write that died during resolution (e.g. every offered
            # track is gone) still hands over the drops it proved, so
            # the caller can treat those tracks as missing (#1754)
            client._last_validated_write_skipped = list(skipped)
            logger.error('Playlist %r not synced: %s', name, exc)
            return False
    return guarded
