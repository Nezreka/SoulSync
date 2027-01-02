"""Read-only metadata checks and the shared, transactional finding boundary."""

import json
import logging
import threading
import time
from datetime import datetime, timezone

_change_emitter = None


def notify_changes(file_ids=()):
    """Called only after commit; notification failure cannot undo persistence."""
    if _change_emitter:
        try:
            _change_emitter({'file_ids': list(file_ids)})
        except Exception:
            logging.getLogger(__name__).debug('Library change notification failed', exc_info=True)


def edition_reference_rows(conn, track_ids):
    """Batch the edition bindings shared by read-only metadata lookups."""
    marks = ','.join('?' for _ in track_ids)
    rows = {}
    for row in conn.execute(
        "SELECT rt.*, e.track_count, e.disc_count, e.title AS edition_title FROM lib2_release_tracks rt "
        f"JOIN lib2_release_editions e ON e.id=rt.release_edition_id WHERE rt.track_id IN ({marks})", track_ids):
        rows.setdefault(int(row['track_id']), []).append(row)
    bound = {int(row[0]) for row in conn.execute(
        f"SELECT t.id FROM lib2_tracks t WHERE t.id IN ({marks}) AND EXISTS "
        "(SELECT 1 FROM lib2_release_editions e WHERE e.release_group_id=t.album_id)", track_ids)}
    return rows, bound


def edition_reference(conn, track_id, data, *, rows=None, has_edition=None, lookup_only=False):
    """Use a concrete owning edition; an ambiguous release is never guessed."""
    rows = rows if rows is not None else conn.execute(
        "SELECT rt.*, e.track_count, e.disc_count, e.title AS edition_title FROM lib2_release_tracks rt "
        "JOIN lib2_release_editions e ON e.id=rt.release_edition_id WHERE rt.track_id=?", (track_id,),
    ).fetchall()
    positions = {(r['track_number'], r['disc_number'] or 1) for r in rows}
    discs = {r['disc_count'] for r in rows}
    if len(rows) > 1 and len(positions) == 1 and rows[0]['track_number']:  # same slot on every edition
        (track, disc), = positions
        data.update(track_number=track, disc_number=disc, track_count=None,
                    total_discs=discs.pop() if len(discs) == 1 else None, edition_status='correct')
    elif len(rows) > 1:
        data.update(track_number=None, disc_number=None, track_count=None, total_discs=None, edition_status='unknown')
    elif rows:
        row = rows[0]
        data.update(track_number=row['track_number'], disc_number=row['disc_number'],
                    total_discs=row['disc_count'], edition_status='correct', edition_id=row['release_edition_id'])
        if not lookup_only:
            # A row without a position (a second copy from an earlier single
            # download) is no slot: complete when the count matches every row
            # or every numbered one, and only numbered rows make a disc's total.
            counts = conn.execute(
                "SELECT COUNT(*), COUNT(track_number), SUM(CASE WHEN disc_number=? AND track_number IS NOT NULL "
                "THEN 1 ELSE 0 END) FROM lib2_release_tracks WHERE release_edition_id=?",
                (row['disc_number'], row['release_edition_id']),
            ).fetchone()
            data['track_count'] = counts[2] if row['track_count'] in (counts[0], counts[1]) and row['track_count'] else None
            # the whole release's count: a multi-disc file may carry this one
            data['album_track_total'] = row['track_count'] if data['track_count'] else None
        if row['title_override']:
            data['title'] = row['title_override']
        if row['edition_title']:
            data['album_title'] = row['edition_title']
    else:
        ambiguous = has_edition
        if ambiguous is None:
            album = conn.execute('SELECT album_id FROM lib2_tracks WHERE id=?', (track_id,)).fetchone()
            ambiguous = album and conn.execute('SELECT 1 FROM lib2_release_editions WHERE release_group_id=?', (album[0],)).fetchone()
        data['edition_status'] = 'unknown' if ambiguous else 'not_checked'
        if ambiguous:
            data.update(track_number=None, disc_number=None, track_count=None)
    return data


def import_reference(context):
    """A Library-bound download uses the same payload as retag and validation."""
    from contextlib import closing
    from core.downloads.origin import _parse_source_info
    from core.imports.context import get_import_track_info
    from core.library2.retag import _track_rows, _db_data_for_row
    track = get_import_track_info(context)
    native = context.get('lib2_entity') or track.get('lib2_entity') or {}
    track_id = native.get('track_id') or _parse_source_info(track.get('source_info')).get('lib2_track_id')
    if not track_id:
        return None
    from database.music_database import get_database
    with closing(get_database()._get_connection()) as conn:
        rows = _track_rows(conn, [int(track_id)])
        if not rows:
            return None
        data = _db_data_for_row(conn, rows[0])
        # the release's type: a soundtrack's songs keep their own singers (#2785)
        data['_album_type'] = rows[0]['album_type'] if 'album_type' in rows[0].keys() else None
        return data


#: the tags an import fills from the library when the file came out blank:
#: the ones the tag check compares (status.EXPECTED_TAGS), never a cover
#: (the import embeds its own) and never a value the file already has. and
#: the album's release group: musicbrainz didn't answer for this song, the
#: library knows it from the album's others (#2979)
IMPORT_FILL_FIELDS = ('title', 'artist', 'album', 'album_artist', 'year', 'genre',
                      'track_number', 'disc_number', 'total_tracks', 'total_discs',
                      'MUSICBRAINZ_RELEASEGROUPID')


def fill_known_blanks(database, file_ids, config=None) -> int:
    """Write what the library knows into the tags an import left blank.

    The tag writer works from the download's metadata; the library row is
    made after it, from more than that (the artist's genres already on file,
    the edition's disc count). Every blank the library could fill was then
    filed by the import's own tag check as a Library Re-tag finding, a
    hundred and more per import (#2217). This is the write "Fix all safe"
    would make, done as part of the import: blanks only, the hand-tagged
    files left alone, and only when post-processing writes tags at all.
    Returns how many files were written. Never raises."""
    try:
        if config is None:
            from core.metadata.common import get_config_manager
            config = get_config_manager()
        # post-processing off, or "Fill empty tags automatically" set to Off:
        # SoulSync writes nothing into the file on its own
        from core.library2.tag_fill import fill_mode
        if fill_mode(config) == 'off':
            return 0
        from contextlib import closing
        with closing(database._get_connection()) as conn:
            marks = ','.join('?' for _ in file_ids)
            tracks = sorted({int(r[0]) for r in conn.execute(
                f'SELECT track_id FROM lib2_track_files WHERE id IN ({marks}) AND track_id IS NOT NULL',
                list(file_ids))}) if file_ids else []
        if not tracks:
            return 0
        from core.library2.retag import write_tags
        stats = write_tags(database, tracks, embed_cover=False, protect_hand_tagged=True,
                           file_ids=list(file_ids), new_files=True,
                           options={'mode': 'fill_missing', 'cover_art': 'skip', 'lyrics': 'skip',
                                    'fields': list(IMPORT_FILL_FIELDS)})
        if stats.get('failed'):
            logging.getLogger(__name__).debug('import blank-tag fill: %s', stats.get('errors'))
        return int(stats.get('written') or 0)
    except Exception:  # noqa: BLE001 - the import is done; a fill is a bonus
        logging.getLogger(__name__).debug('import blank-tag fill failed', exc_info=True)
        return 0


def refresh_imported_metadata(database, paths, *, fill_blanks: bool = False):
    """Read the final published files, including retained companion copies.

    ``fill_blanks`` is for an import that just tagged these files: what the
    library knows and the file left blank is written first
    (``fill_known_blanks``). A re-index (full refresh, a media server's file)
    never writes a file, so it leaves it off."""
    from contextlib import closing
    from core.library2.scan import rescan_files
    from core.library2.status import _coerce_tags
    with closing(database._get_connection()) as conn:
        ids = [row[0] for path in paths for row in conn.execute('SELECT id FROM lib2_track_files WHERE path=?', (str(path),))]
    if ids and fill_blanks:
        fill_known_blanks(database, ids)
    rescan_files(database, file_ids=ids, source='import')
    with closing(database._get_connection()) as conn:
        states = [(_coerce_tags(row[0]).get('_validation') or {}).get('status', 'unknown') for fid in ids
                  for row in conn.execute('SELECT tags_json FROM lib2_track_files WHERE id=?', (fid,))]
    return 'issues' if 'issues' in states else 'correct' if states and all(s == 'correct' for s in states) else 'unknown'


def artwork_checks(image_url, tags, config):
    enabled = lambda key: config.get('metadata_enhancement.' + key, True)
    return {
        'artwork_database': 'correct' if image_url else 'missing',
        'cover': 'not_required' if not enabled('embed_album_art') else 'not_checked' if 'has_cover_art' not in tags
                 else 'correct' if tags.get('has_cover_art') else 'missing',
        'artwork_sidecar': 'not_required' if not enabled('cover_art_download') else 'not_checked' if 'cover_sidecar' not in tags
                           else 'correct' if tags.get('cover_sidecar') else 'missing',
    }


def metadata_states(database, paths):
    """Download history reads the same persisted file verdict as Library."""
    from contextlib import closing
    from core.library2.status import _coerce_tags
    paths, result = list(dict.fromkeys(paths)), {}
    with closing(database._get_connection()) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='lib2_track_files'").fetchone():
            return result
        for start in range(0, len(paths), 500):
            chunk = paths[start:start + 500]
            for row in conn.execute(f"SELECT path,tags_json FROM lib2_track_files WHERE path IN ({','.join('?' for _ in chunk)}) AND COALESCE(file_state,'active')<>'deleted'", chunk):
                result[row[0]] = (_coerce_tags(row[1]).get('_validation') or {}).get('status', 'unknown')
    return result


#: where "the file says something else" is as often the file being right as
#: the catalogue: a genre is taste ("Electro" against "Electronic"), a year is
#: the pressing against the original release. On one library, replacing these
#: with the catalogue's would have dropped a genre from 45,702 files and moved
#: 13,143 to another year. They are compared and shown, but they are only
#: filed as something to fix when the setting says so.
OPINION_FIELDS = ('genre', 'year')


def quiet_differences(config):
    """The tags whose difference from the library is not a fault to fix.

    ``repair.jobs.library_retag.settings``: ``flag_genre_differences`` and
    ``flag_year_differences``, both off unless set. A tag that is BLANK in
    the file is never quiet: filling it loses nothing.
    """
    try:
        settings = config.get('repair.jobs.library_retag.settings', {}) or {}
    except Exception:  # noqa: BLE001 - an unreadable setting keeps the quiet default
        settings = {}
    if not isinstance(settings, dict):
        settings = {}
    return frozenset(field for field in OPINION_FIELDS
                     if settings.get(f'flag_{field}_differences') is not True)


def validate_tags(conn, file_id, tags, config):
    from core.library2.retag import _track_rows, _db_data_for_row
    from core.tag_writer import build_tag_diff, total_is_settled
    from core.library2.status import EXPECTED_TAGS

    file = conn.execute('SELECT track_id, owner_profile_id FROM lib2_track_files WHERE id=?', (file_id,)).fetchone()
    rows = _track_rows(conn, [file['track_id']]) if file and file['track_id'] else []
    if not rows:
        return {'status': 'unknown', 'checks': {}, 'source': 'file', 'checked_at': datetime.now(timezone.utc).isoformat()}
    data = _db_data_for_row(conn, rows[0])
    checks = {}
    for diff in build_tag_diff(tags, data, keep_version_titles=True):
        key = 'albumartist' if diff['file_key'] == 'album_artist' else diff['file_key']
        if key not in EXPECTED_TAGS or key == 'cover':
            continue
        if key == 'title' and diff.get('reason') == 'version_word':
            # the file names a version the library's title lacks (#2549):
            # kept on the record, never a fix that strips it
            checks[key] = 'differs'
            continue
        # Empty in the file AND the catalogue: a retag has nothing to write, so
        # "missing" would raise a finding whose fix can only fail its re-check.
        checks[key] = ('not_required' if not diff['file_value'] and not diff['db_value']
                       else 'missing' if not diff['file_value'] else 'unknown' if not diff['db_value'] or diff.get('protected')
                       else 'mismatch' if diff['changed'] else 'correct')
    for key, number, expected in (('total_tracks', 'track_number', data.get('track_count')),
                                  ('total_discs', 'disc_number', data.get('total_discs'))):
        actual = tags.get(key)
        # A known total the file lacks is written like any other tag; it needs a
        # number to sit beside, else nothing could ever write it (build_tag_diff).
        checks[key] = ('unknown' if not expected else 'correct' if actual == expected
                       # the album's own count, or no disc total on one disc
                       else ('correct' if actual else 'not_required') if total_is_settled(key, actual, expected, data)
                       else 'mismatch' if actual
                       else 'missing' if tags.get(number) or data.get(number) else 'unknown')
    for key in quiet_differences(config):
        if checks.get(key) == 'mismatch':
            # seen and kept on the record, not something to fix
            checks[key] = 'differs'
    checks.update(artwork_checks(rows[0]['album_image_url'], tags, config))
    checks['edition'] = data.get('edition_status', 'not_checked')
    return {'status': 'issues' if any(v in ('missing', 'mismatch') for v in checks.values())
            else 'unknown' if any(v in ('unknown', 'not_checked') for v in checks.values()) else 'correct',
            'checks': checks, 'reference': data, 'source': 'file', 'owner_profile_id': file['owner_profile_id'],
            'file_id': file_id, 'track_id': file['track_id'], 'album_id': rows[0]['album_id'],
            'checked_at': datetime.now(timezone.utc).isoformat()}


_JSON_LINKS = {'key': None, 'at': 0.0, 'links': {}, 'gen': 0, 'cost': 0.0}
# one whole pass at a time: when the map aged out every post-processing worker
# and the running repair job rebuilt it at once, each pass (236k findings)
# slowed the others down to about a minute and no track was post-processed
_JSON_LINKS_LOCK = threading.Lock()
# a finding whose details were edited to name a file is seen within this
# long; new findings are added as they come (_json_file_links)
_JSON_LINKS_TTL = 300.0
# ...or this many times what the last whole build took, when that is longer:
# on 330k pending findings a build took 70-120 s, and rebuilding it every
# 5 min only because it aged was a third of a Library Re-tag pass
_JSON_LINKS_COST_FACTOR = 10.0


def _links_ttl():
    return max(_JSON_LINKS_TTL, _JSON_LINKS_COST_FACTOR * float(_JSON_LINKS.get('cost') or 0.0))
# the pending count (a finding put back to pending) is read at most this
# often while the newest id stays the same: counting 236k pending findings
# twice per file was a third of a cover art scan. a new finding (a newer id)
# is still seen on the next call
_JSON_LINKS_COUNT_EVERY = 30.0


def _json_file_links(conn):
    """``{file_id: {finding ids}}`` for pending findings that name a file in
    their details (``library_v2.file_id`` / ``validation.file_id``).

    reading that means parsing every pending finding's details, 16mb on a
    library with eight thousand retag findings, so it's built once and reused
    while the pending set is the same (count and newest id) and for at most a
    minute. a file id kept as a json string counts too, as it did when this was
    compared against the integer column.

    a finding that closed since the map was built does not throw it away: its
    id stays in the map and the readers ask for ``status='pending'`` rows by
    id, so it is simply not found. only a new finding (a newer id) or more
    pending rows than before (one put back) means the map is missing something.
    without that, a bulk fix closing one finding per file rebuilt the whole
    map per file, the same quadratic pass the inserts used to cause.
    """
    db_file = conn.execute("PRAGMA database_list").fetchone()[2]
    now = time.monotonic()
    cached = _JSON_LINKS['key']
    if (cached is not None and cached[0] == db_file
            and now - _JSON_LINKS['at'] < _links_ttl()
            and now - _JSON_LINKS.get('counted', 0.0) < _JSON_LINKS_COUNT_EVERY):
        newest = conn.execute("SELECT MAX(id) FROM repair_findings").fetchone()[0]
        if newest == cached[2]:
            return _JSON_LINKS['links']
    count, newest = conn.execute(
        "SELECT (SELECT COUNT(*) FROM repair_findings WHERE status='pending'), "
        "(SELECT MAX(id) FROM repair_findings)").fetchone()
    key = (db_file, count, newest)
    _JSON_LINKS['counted'] = now
    same_db = cached is not None and cached[0] == db_file
    # a map only out of date by age is not rebuilt inside someone's write
    # transaction: the whole pass (70k findings, 5-7 s) held the write lock
    # for every writer of the process. the next warm_finding_links, outside
    # a transaction, rebuilds it (and past three times the age, a caller that
    # only ever asks inside transactions gets it rebuilt anyway)
    age = now - _JSON_LINKS['at']
    ttl = _links_ttl()
    fresh = same_db and (age < ttl or (
        getattr(conn, "in_transaction", False) and age < 3 * ttl))
    if fresh and cached[2] == newest and (count or 0) <= (cached[1] or 0):
        # the count kept is the most the map has seen, never lowered: a
        # finding closed since is still in the map, so counting it again (a
        # reader that does not see the close yet, or the closing transaction
        # rolled back) does not mean one is missing. lowered by a writer that
        # saw its own uncommitted close, the next reader's count looked like
        # a finding put back and rebuilt the whole map, over and over
        return _JSON_LINKS['links']
    # only newer findings since the map was built: read just those. a job
    # filing findings one by one rebuilt the whole map (49k findings, 93mb of
    # json, 2.5s) for every finding it filed. the map's age is kept, so the
    # whole pass still runs once a minute
    grown = (count or 0) - (cached[1] or 0) if fresh else None
    if (fresh and cached[2] is not None and newest is not None and newest > cached[2]
            and grown is not None and grown <= newest - cached[2]):
        links = _JSON_LINKS['links']
        _add_json_links(links, _json_link_rows(conn, " AND id > ?", (cached[2],)))
        _JSON_LINKS['key'] = (db_file, max(count or 0, cached[1] or 0), newest)
        return links
    # a map that is only old by age is still right for every finding it has:
    # while another thread rebuilds it, use it instead of a second pass
    only_aged = (same_db and cached[2] == newest
                 and (count or 0) <= (cached[1] or 0))
    gen = _JSON_LINKS.get('gen', 0)
    if not _JSON_LINKS_LOCK.acquire(blocking=not only_aged):
        return _JSON_LINKS['links']
    try:
        done = _JSON_LINKS['key']
        if (_JSON_LINKS.get('gen', 0) != gen and done is not None and done[0] == db_file
                and done[2] == newest and (count or 0) <= (done[1] or 0)):
            return _JSON_LINKS['links']  # built while this one waited
        links = {}
        started = time.monotonic()
        _add_json_links(links, _json_link_rows(conn))
        _JSON_LINKS.update(key=key, at=now, links=links,
                           gen=_JSON_LINKS.get('gen', 0) + 1,
                           cost=time.monotonic() - started)
        return links
    finally:
        _JSON_LINKS_LOCK.release()


_JSON_LINKS_SQL = (
    "SELECT id, json_extract(details_json,'$.library_v2.file_id') AS lv2, "
    "json_extract(details_json,'$.validation.file_id') AS val FROM repair_findings "
    "WHERE status='pending' AND details_json LIKE '%file_id%' "
    "AND json_valid(details_json)")


def _json_link_rows(conn, where="", params=()):
    """``[(finding id, library_v2 file id, validation file id), ...]`` read
    as one json row. python's sqlite module gives the GIL back for every row
    it steps: with the post-processing workers busy, the 236k rows of a whole
    pass each waited for it and the pass took minutes (2 s in sqlite itself),
    most of a cover art scan. one row is one wait."""
    row = conn.execute(
        "SELECT json_group_array(json_array(id, lv2, val)) FROM ("
        + _JSON_LINKS_SQL + where + ")", params).fetchone()
    return json.loads(row[0]) if row and row[0] else []


def forget_pending_count():
    """findings were put back to pending: count them on the next lookup
    instead of after the interval (_JSON_LINKS_COUNT_EVERY)"""
    _JSON_LINKS['counted'] = 0.0


def _add_json_links(links, rows):
    for finding_id, lv2, val in rows:
        for value in (lv2, val):
            if value is not None:
                links.setdefault(str(value).strip(), set()).add(finding_id)


def warm_finding_links(conn):
    """build the file -> finding map now, before the caller writes anything.
    rebuilt inside a write transaction it parsed every pending finding with
    the write lock held: 7-10 s per file under the folder watcher on dec 2."""
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='repair_findings'").fetchone():
            _json_file_links(conn)
    except Exception:  # noqa: BLE001 - the reader builds it later if this can't
        logging.getLogger(__name__).debug('warming finding links failed', exc_info=True)


def same_validation(a, b):
    """two validation results say the same thing. ``checked_at`` is when, not
    what, so a rescan that found nothing new doesn't rewrite the row for it"""
    def _strip(value):
        if isinstance(value, dict):
            return {k: _strip(v) for k, v in value.items() if k != 'checked_at'}
        if isinstance(value, list):
            return [_strip(v) for v in value]
        return value
    return _strip(a) == _strip(b)


def _note_own_finding(conn, finding_id, file_id):
    """Keep the links cache current across a finding this module just wrote.

    The cache is keyed on the pending count and the newest id, so every insert
    used to throw it away and the next file re-parsed every pending finding:
    a tag precache over a big upgrade inserts one per file with issues, which
    made the pass quadratic, all of it under the write lock. The new row is
    pending and names exactly this file, so it is added in place."""
    if not finding_id or file_id is None or _JSON_LINKS['key'] is None:
        return
    db_file, count, newest = _JSON_LINKS['key']
    try:
        if conn.execute("PRAGMA database_list").fetchone()[2] != db_file:
            return
        # only when the cache was current right before this insert: then the
        # live key is the cached one plus this row
        if time.monotonic() - _JSON_LINKS.get('counted', 0.0) < _JSON_LINKS_COUNT_EVERY:
            # counted recently and nothing put back since (forget_pending_count):
            # the newest id is enough. counting the pending findings (150k+)
            # for every finding a retag filed, inside its write transaction,
            # was half of the job's time once it filed one per few files
            before = conn.execute("SELECT MAX(id) FROM repair_findings WHERE id < ?",
                                  (int(finding_id),)).fetchone()[0]
            live_count = (count or 0) + 1
        else:
            live_count, before = conn.execute(
                "SELECT (SELECT COUNT(*) FROM repair_findings WHERE status='pending'), "
                "(SELECT MAX(id) FROM repair_findings WHERE id < ?)", (int(finding_id),)).fetchone()
    except Exception:  # noqa: BLE001 - an unreadable connection keeps the old key
        return
    # fewer pending than the map saw is fine: findings closed since, see
    # _json_file_links. more, or another id in between, and the map is stale
    if newest != before or (live_count - 1) > (count or 0):
        return
    _JSON_LINKS['links'].setdefault(str(file_id).strip(), set()).add(int(finding_id))
    _JSON_LINKS['key'] = (db_file, max(live_count, (count or 0) + 1), int(finding_id))


def _pending_findings_for_files(conn, file_ids):
    """``[{**finding, 'subject_file_id': id}, ...]``: each pending finding that
    names one of these files, by path, by file/track/album/artist id, or by the
    file id in its details.

    one indexed lookup per kind of link. it used to be a single join with all
    of them ORed, which matched every file against every pending finding with
    json parsing in between: seconds an album, a minute for an artist's
    appears-on page.
    """
    marks = ','.join('?' for _ in file_ids)
    subjects = conn.execute(
        f"SELECT tf.id, tf.path, t.id AS track_id, t.album_id, a.primary_artist_id "
        f"FROM lib2_track_files tf JOIN lib2_tracks t ON t.id=tf.track_id "
        f"JOIN lib2_albums a ON a.id=t.album_id WHERE tf.id IN ({marks})", list(file_ids),
    ).fetchall()
    if not subjects:
        return []
    by_path, by_key = {}, {}
    for row in subjects:
        fid = int(row['id'])
        if row['path']:
            by_path.setdefault(row['path'], set()).add(fid)
        # file and track ids only count for a finding with no path of its own
        by_key.setdefault(('file', f"lib2:{fid}", True), set()).add(fid)
        by_key.setdefault(('track', f"lib2:{row['track_id']}", True), set()).add(fid)
        by_key.setdefault(('album', f"lib2:{row['album_id']}", False), set()).add(fid)
        by_key.setdefault(('artist', f"lib2:{row['primary_artist_id']}", False), set()).add(fid)

    pairs = {}

    def _take(finding_rows, fids_of):
        for found in finding_rows:
            for fid in fids_of(found):
                pairs.setdefault((found['id'], fid), found)

    paths = list(by_path)
    for i in range(0, len(paths), 500):
        part = paths[i:i + 500]
        _take(conn.execute(
            f"SELECT * FROM repair_findings WHERE status='pending' AND file_path IN "
            f"({','.join('?' for _ in part)})", part).fetchall(),
            lambda f: by_path.get(f['file_path'], ()))
    for entity_type in ('file', 'track', 'album', 'artist'):
        keys = [k for k in by_key if k[0] == entity_type]
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            needs_no_path = part[0][2]
            # "no path of its own" is checked here, not in the sql: there it
            # steered sqlite onto the path index, which matches every pathless
            # finding, instead of the entity index
            found = conn.execute(
                f"SELECT * FROM repair_findings WHERE status='pending' AND entity_type=? "
                f"AND entity_id IN ({','.join('?' for _ in part)})",
                [entity_type, *[k[1] for k in part]]).fetchall()
            if needs_no_path:
                found = [f for f in found if f['file_path'] is None]
            _take(found,
                  lambda f, t=entity_type, n=needs_no_path: by_key.get((t, f['entity_id'], n), ()))
    links = _json_file_links(conn)
    by_finding = {}
    for fid in file_ids:
        for finding_id in links.get(str(fid), ()):
            by_finding.setdefault(finding_id, set()).add(int(fid))
    found_ids = list(by_finding)
    for i in range(0, len(found_ids), 500):
        part = found_ids[i:i + 500]
        _take(conn.execute(
            f"SELECT * FROM repair_findings WHERE status='pending' AND id IN "
            f"({','.join('?' for _ in part)})", part).fetchall(),
            lambda f: by_finding.get(f['id'], ()))

    out = []
    for (_finding_id, fid), found in pairs.items():
        finding = dict(found)
        finding['subject_file_id'] = fid
        out.append(finding)
    return out


def linked_findings_many(conn, files):
    """Resolve findings in bounded batches; retain file and library ownership."""
    files = {int(f['id']): f for f in files if f}
    result = {fid: [] for fid in files}
    if not files or not conn.execute("SELECT 1 FROM sqlite_master WHERE name='repair_findings'").fetchone():
        return result
    ids = list(files)
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        rows = _pending_findings_for_files(conn, chunk)
        for row in rows:
            finding = dict(row)
            fid = finding.pop('subject_file_id')
            try:
                details = json.loads(finding.get('details_json') or '{}')
            except (TypeError, ValueError):
                details = {}
            owner = details.get('library_owner_id', details.get('owner_profile_id'))
            if owner is None:
                owner = (details.get('validation') or {}).get('owner_profile_id')
            if owner is None and ('library_owner_id' in details or 'owner_profile_id' in (details.get('validation') or {})):
                owner = 1
            if owner is not None and int(owner) != int(files[fid].get('owner_profile_id') or 1):
                continue
            finding['details'] = details
            result[fid].append(finding)
    return result


def linked_findings(conn, file):
    return linked_findings_many(conn, [file]).get(file['id'], []) if file else []


def album_is_hand_tagged(conn, track_id) -> bool:
    """one of this track's album's files is one the user tagged by hand.
    3.6.1 locked the whole album then: the user typed the release, and the
    service's studio tracklist must not be written over the rest of it"""
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='manual_metadata_files'").fetchone():
            return False
        from database.music_database import MusicDatabase
        paths = [r[0] for r in conn.execute(
            """SELECT f.path FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id
                WHERE t.album_id=(SELECT album_id FROM lib2_tracks WHERE id=?)
                  AND COALESCE(f.file_state,'active')<>'deleted'""", (int(track_id),))]
        keys = sorted({MusicDatabase.manual_path_key(p) for p in paths if p})
        if not keys:
            return False
        return conn.execute(
            f"SELECT 1 FROM manual_metadata_files WHERE path_key IN ({','.join('?' for _ in keys)}) LIMIT 1",
            keys).fetchone() is not None
    except Exception:  # noqa: BLE001 - an unreadable lock never blocks a scan
        return False


def retag_job_on(config) -> bool:
    """is Library Re-tag switched on? the scan only files new Re-tag findings
    when it is: switched off, nothing should keep showing up (#2576).
    off by default, like the job; an unreadable setting counts as off"""
    if config is None:
        try:
            from core.metadata.common import get_config_manager
            config = get_config_manager()
        except Exception:  # noqa: BLE001 - no config: the job's default
            return False
    try:
        job = config.get('repair.jobs.library_retag', {}) or {}
    except Exception:  # noqa: BLE001
        return False
    return isinstance(job, dict) and job.get('enabled') is True


def persist_validation(conn, file_id, validation, config=None):
    """Called inside the same transaction as file observations; no file writes."""
    file = dict(conn.execute('SELECT * FROM lib2_track_files WHERE id=?', (file_id,)).fetchone())
    findings = linked_findings(conn, file)
    issues = {k: v for k, v in validation['checks'].items() if v in ('missing', 'mismatch')}
    from core.library2.no_cover import without_cover_rows
    issues = without_cover_rows(conn, file, validation, issues)
    if issues and file.get('track_id') and album_is_hand_tagged(conn, file['track_id']):
        # nothing to re-tag on a release the user typed: no finding, and one
        # filed before goes away rather than wait to be applied
        issues = {}
        for finding in findings:
            if finding.get('finding_type') == 'library_retag' and finding.get('status') == 'pending':
                conn.execute("UPDATE repair_findings SET status='resolved', user_action='hand_tagged_album', "
                             "resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                             (finding['id'],))
        # review 4 R4-B-8: no return here. with no issues left, the file's
        # other verified findings (cover art, track numbers) still close
        findings = [f for f in findings if not (
            f.get('finding_type') == 'library_retag' and f.get('status') == 'pending')]
    current = [f for f in findings if f['details'].get('validation')]
    for finding in current:
        if not issues and finding_verified(conn, finding, [file], every_row=True):
            conn.execute("UPDATE repair_findings SET status='resolved', user_action='validated', "
                         "resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?", (finding['id'],))
        elif issues:
            required = finding['details'].get('required_fields') or [k for k, v in (finding['details']['validation'].get('checks') or {}).items() if v in ('missing', 'mismatch')]
            details = {**finding['details'], 'validation': validation, 'required_fields': sorted(set(required) | set(issues))}
            encoded = json.dumps(details)
            if same_validation(json.loads(encoded), finding['details']):
                continue  # nothing new: no write, no lock
            conn.execute('UPDATE repair_findings SET details_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?',
                         (encoded, finding['id']))  # merge: keeps diff, manual flags, owner
    for finding in findings:
        if finding in current or finding.get('file_path') != file['path']:
            continue
        if finding_verified(conn, finding, [file], every_row=True):
            conn.execute("UPDATE repair_findings SET status='resolved', user_action='validated', "
                         "resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?", (finding['id'],))
    from core.library.read_only import skips_finding
    if issues and skips_finding('library_retag', file['path']):
        issues = {}   # a read-only folder: a re-tag can never be applied there
    if issues and not current and not retag_job_on(config):
        # Re-tag is switched off (#2576): only what tag fill writes on its own
        # gets a finding (fill drains them and closes each one). a difference
        # only Re-tag would replace is left alone, so nothing piles up under
        # a job that is off
        from core.library2.tag_fill import fill_mode
        mode = fill_mode(config)
        if mode == 'off':
            issues = {}
        elif mode != 'update':
            issues = {k: v for k, v in issues.items() if v == 'missing'}
    if issues and not current and not any(f['finding_type'] == 'library_retag' for f in findings) and conn.execute("SELECT 1 FROM sqlite_master WHERE name='repair_findings'").fetchone():
        dismissed = conn.execute("SELECT 1 FROM repair_findings WHERE finding_type='library_retag' AND file_path=? AND status='dismissed'", (file['path'],)).fetchone()
        if not dismissed:
            cur = conn.execute(
                "INSERT INTO repair_findings(job_id,finding_type,severity,entity_type,entity_id,file_path,title,description,details_json) "
                "VALUES('library_retag','library_retag','info','track',?,?,?,?,?)",
                (f"lib2:{file['track_id']}", file['path'], 'Metadata issues', ', '.join(f'{k}: {v}' for k, v in issues.items()),
                 json.dumps({'validation': validation})),
            )
            _note_own_finding(conn, cur.lastrowid, validation.get('file_id'))


def _cached_reader_tags(snapshot):
    """a cached tag snapshot in the shape the tag reader hands validate_tags"""
    tags = {k: v for k, v in snapshot.items() if k != '_validation'}
    tags['album_artist'] = tags.pop('albumartist', None)
    if 'cover' in tags:
        tags['has_cover_art'] = tags.pop('cover')
    return tags


def settle_scan_findings(database, config=None, *, should_stop=None, batch=200):
    """Re-check the findings the tag scan filed against the tags it cached.

    A rule that stops counting something as an issue (a one-disc release with
    no disc total, an album-wide track total, artists spelled another way)
    left its findings open until each file was next read: 183k of them on one
    library. This re-runs the check from the cached tags, no file is opened.
    A finding with nothing left is closed, one that still stands gets its
    current list of issues. Short transactions, one batch each.
    """
    from contextlib import closing
    from core.library2.status import _coerce_tags
    from core.metadata.common import get_config_manager
    config = config or get_config_manager()
    stats = {'checked': 0, 'closed': 0, 'updated': 0}
    last = 0
    while not (should_stop and should_stop()):
        with closing(database._get_connection()) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='repair_findings'").fetchone():
                return stats
            rows = conn.execute(
                "SELECT id, details_json FROM repair_findings WHERE finding_type='library_retag' "
                "AND status='pending' AND id>? ORDER BY id LIMIT ?", (last, int(batch))).fetchall()
            if not rows:
                return stats
            # read everything first, write at the end: the write lock is held
            # for the updates only
            closes, updates, files = [], [], []
            for row in rows:
                last = int(row['id'])
                try:
                    details = json.loads(row['details_json'] or '{}')
                except (TypeError, ValueError):
                    continue
                old = details.get('validation') or {}
                if details.get('diff') or not old.get('file_id'):
                    continue  # a re-tag job's own finding keeps its reviewed diff
                file = conn.execute("SELECT id, tags_json, missing_tags_json FROM lib2_track_files WHERE id=? "
                                    "AND COALESCE(file_state,'active')<>'deleted'", (old['file_id'],)).fetchone()
                snapshot = _coerce_tags(file['tags_json']) if file else {}
                if not snapshot or not any(k != '_validation' for k in snapshot):
                    continue  # never read, or unreadable: the next scan decides
                stats['checked'] += 1
                new = validate_tags(conn, file['id'], _cached_reader_tags(snapshot), config)
                if new.get('status') == 'unknown' and not new.get('checks'):
                    continue
                new['source'] = old.get('source') or 'scan'
                if ((old.get('checks') or {}).get('genre') == 'mismatch'
                        and new['checks'].get('genre') == 'correct' and 'genre_count' not in snapshot
                        and 'genre' not in quiet_differences(config)):
                    # several genres in one value is a mismatch the cache
                    # cannot see (it keeps no value count): the next read decides
                    new['checks']['genre'] = 'mismatch'
                    new['status'] = 'issues'
                issues = {k: v for k, v in new['checks'].items() if v in ('missing', 'mismatch')}
                if issues == {k: v for k, v in (old.get('checks') or {}).items() if v in ('missing', 'mismatch')}:
                    continue
                snapshot['_validation'] = new
                try:
                    missing = json.loads(file['missing_tags_json'] or '[]') or []
                except (TypeError, ValueError):
                    missing = []
                # only if the scan has not read the file again meanwhile
                files.append((json.dumps(snapshot, sort_keys=True),
                              json.dumps(list(dict.fromkeys([*missing, *issues]))),
                              file['id'], file['tags_json']))
                if not issues:
                    closes.append(last)
                else:
                    details.update(validation=new, required_fields=sorted(issues))
                    updates.append((', '.join(f'{k}: {v}' for k, v in issues.items()), json.dumps(details), last))
            if files:
                conn.executemany("UPDATE lib2_track_files SET tags_json=?, metadata_gaps_json=? "
                                 "WHERE id=? AND tags_json=?", files)
                conn.executemany(
                    "UPDATE repair_findings SET status='resolved', user_action='obsolete', "
                    "resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",
                    [(i,) for i in closes])
                conn.executemany(
                    "UPDATE repair_findings SET description=?, details_json=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=? AND status='pending' AND title='Metadata issues'", updates)
                conn.commit()
                stats['closed'] += len(closes)
                stats['updated'] += len(updates)
    return stats


def finding_summary(conn, file, findings=None):
    audio_types = {'acoustid_mismatch', 'corrupt_audio', 'fake_lossless', 'short_preview_track', 'dead_file', 'path_mismatch', 'stale_index_path'}
    findings = linked_findings(conn, file) if findings is None else findings
    return [{k: f.get(k) for k in ('id', 'finding_type', 'job_id', 'title', 'last_error', 'updated_at')}
            | {'category': 'check' if f['finding_type'] in audio_types or f['finding_type'].startswith('quality_') else 'metadata'} for f in findings]


def _diff_rows(details):
    """a re-tag finding's changed rows, by the name finding_verified checks them under"""
    return {('albumartist' if d.get('file_key') == 'album_artist' else 'cover' if d.get('file_key') == 'cover_art'
             else d.get('file_key')): d for d in (details.get('diff') or []) if d.get('changed')}


def _tag_now_matches(tags, key, wanted) -> bool:
    """is ``wanted`` what the file's tag snapshot holds for this row? source
    ids sit under ``source_ids``; everything else is a top-level tag. text is
    compared as text, a number as a number (a BPM of 120 and "120.0")."""
    have = (tags.get('source_ids') or {}).get(key)
    if have in (None, ''):
        have = tags.get(key) if tags.get(key) not in (None, '') else tags.get(str(key).lower())
    if have in (None, '') or wanted in (None, ''):
        return False
    a, b = str(have).strip(), str(wanted).strip()
    if a.casefold() == b.casefold():
        return True
    try:
        return round(float(a)) == round(float(b))
    except (TypeError, ValueError):
        return False


def _agrees_with_library_now(conn, file, tags, key) -> bool:
    """the file's tag agrees with what the library holds NOW for this row
    (or the library holds nothing for it any more). a finding keeps the
    library value from the day it was scanned: once the library changed or
    lost it, the file could never match that and the finding never closed
    (#2624)"""
    track_id = file.get('track_id') if hasattr(file, 'get') else None
    if not track_id:
        return False
    try:
        from core.library2.retag import stored_differences
        return key not in stored_differences(conn, int(track_id), tags, [key])
    except Exception as exc:  # noqa: BLE001 - unverified stays unverified
        logging.getLogger(__name__).debug("current library value for %s not compared: %s", key, exc)
        return False


def _no_cover_to_give(conn, file) -> bool:
    """the file's album has no stored picture and no cover picked by hand,
    so a re-tag has no cover to embed or write next to it"""
    if conn is None or not file.get('track_id'):
        return False
    try:
        row = conn.execute("SELECT al.id, al.image_url FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
                           "WHERE t.id=?", (int(file['track_id']),)).fetchone()
        if not row or str(row[1] or '').strip():
            return False
        from core.library2.artwork import manual_art_override_url
        return not manual_art_override_url(conn, 'album', int(row[0]))
    except Exception:  # noqa: BLE001 - not sure: the finding stays open
        return False


def finding_verified(conn, finding, files, *, every_row=False):
    """Only close a supported issue on positive evidence, never on a skipped read.

    ``every_row``: nobody applied anything, the file was only read again. then a
    re-tag finding's other rows (a BPM, an original date, a source id: the check
    has no entry for those) have to hold too. a fixed genre used to close it
    with the wrong BPM still in the file (#3229)."""
    kind = finding['finding_type']
    if kind not in ('library_retag', 'missing_cover_art', 'track_number_mismatch'):
        return None
    for file in files:
        tags = json.loads(file['tags_json'] or '{}')
        validation = tags.get('_validation') or {}
        checks = validation.get('checks') or {}
        if not checks:
            return False
        if kind == 'library_retag':
            details = finding.get('details') or {}
            required = details.get('required_fields') or [k for k, v in (details.get('validation') or {}).get('checks', {}).items() if v in ('missing', 'mismatch')]
            if not required:
                required = [('albumartist' if d.get('file_key') == 'album_artist' else 'cover' if d.get('file_key') == 'cover_art' else d.get('file_key'))
                            for d in details.get('diff', []) if d.get('changed')]
            elif every_row:
                required = [*required, *(k for k in _diff_rows(details)
                                         if k not in required and checks.get(k) is None)]
            if not required:
                return None
            # 'differs': a difference the settings say to leave alone
            for k in required:
                state = checks.get(k)
                if state is None and k in _diff_rows(details):
                    # #2292: a row the validator has no check for (ISRC, a
                    # source id, BPM). the check list only knows the core
                    # fields, so these read as "unverified" forever and a
                    # finding that only wrote them could never close: 1,536
                    # of one library's 1,749. they are confirmed the direct
                    # way, by what is in the file now.
                    if not _tag_now_matches(tags, k, _diff_rows(details)[k].get('db_value')) \
                            and not _agrees_with_library_now(conn, file, tags, k):
                        return False
                    continue
                if state == 'missing' and k in ('cover', 'artwork_sidecar', 'artwork_database') \
                        and _no_cover_to_give(conn, file):
                    # #2383: the album has no picture anywhere (its link was
                    # dead and nothing replaced it): nothing to write, so the
                    # row can't hold the finding open. the library's own
                    # picture too (#2890)
                    continue
                if (state == 'unknown' and k in ('total_tracks', 'total_discs')
                        and checks.get('edition') != 'unknown'
                        and (not (_diff_rows(details).get(k) or {}).get('db_value')
                             or _agrees_with_library_now(conn, file, tags, k))):
                    # the library has no count for the album: a re-tag has
                    # nothing to write, and the field held the finding open
                    # forever (#2890). it may have had one the day this was
                    # filed. an edition it can't tell apart is "can't say
                    # yet", not "nothing to write"
                    continue
                if state not in ('correct', 'not_required', 'differs'):
                    return False
        elif kind == 'missing_cover_art':
            # #2169: judge only what apply can fill. with no cover in the
            # library and none found, apply writes the files' own cover to
            # the folder and has nothing to save, so the finding never closed
            details = finding.get('details') or {}
            keys = ('cover', 'artwork_sidecar')
            if details.get('found_artwork_url') or not details.get('db_missing', True):
                keys += ('artwork_database',)
            if any(checks.get(k) not in ('correct', 'not_required') for k in keys):
                return False
        elif kind == 'track_number_mismatch':
            # Judge only what the fix wrote: requiring a correct disc tag the
            # fix never touches kept every disc-less file's finding open forever.
            details = finding.get('details') or {}
            wrote = {'disc_number': not details.get('disc_ok', True) and details.get('disc_number'),
                     'total_tracks': details.get('total_tracks')}
            if checks.get('track_number') != 'correct' or any(
                    v and checks.get(k) in ('missing', 'mismatch') for k, v in wrote.items()):
                return False
            # A finding that only corrects the total needs it positively confirmed.
            if wrote['total_tracks'] and details.get('current_track_num') == details.get(
                    'correct_track_num') and checks.get('total_tracks') != 'correct':
                return False
            target = finding.get('details', {}).get('new_filename')
            if target:
                import os
                if os.path.basename(file['path']) != target:
                    return False
        else:
            return None
    return bool(files)


def verify_finding_change(database, kind, entity_type, entity_id, path, details, config):
    from contextlib import closing
    from core.library2.maintenance_sync import _resolve_links
    with closing(database._get_connection()) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='lib2_track_files'").fetchone():
            return None
        links = _resolve_links(conn, entity_type=entity_type, entity_id=entity_id, file_path=path,
                               details=details, config_manager=config, artist_files=False)
        ids = links['files'] if kind == 'missing_cover_art' else links.get('direct_files') or links['files']
        owner = details.get('library_owner_id', (details.get('validation') or {}).get('owner_profile_id'))
        if owner is None and ('library_owner_id' in details or 'owner_profile_id' in (details.get('validation') or {})):
            owner = 1
        files = [dict(row) for row in conn.execute(
            f"SELECT * FROM lib2_track_files WHERE id IN ({','.join('?' for _ in ids)}) AND file_state<>'deleted'", ids,
        )] if ids else []
        if owner is not None:
            files = [f for f in files if int(f.get('owner_profile_id') or 1) == int(owner)]
        if not files:
            return False if kind in ('track_number_mismatch', 'missing_cover_art') or details.get('validation') else None
        return finding_verified(conn, {'finding_type': kind, 'details': details}, files)
