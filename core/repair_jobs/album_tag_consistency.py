"""Album Tag Consistency Job — finds albums whose files carry conflicting album tags.

When tracks in the same album have different album names, album artists or
MusicBrainz release ids, media servers like Navidrome split them into
separate albums. The job reads the files' stored tag snapshots (no file is
opened; a file never read is read once through the snapshot fetcher).

The library is the truth, not the majority of the files:

* one album whose files disagree: the files that differ from the library are
  listed with the library's value (Re-tag's own comparison,
  ``retag.stored_differences``); applying hands exactly those tags to Re-tag's
  writer.
* one release filed once per performer (#2072's compilation): applying files
  it under one artist in the library (``release_artist_repair.file_under``)
  and Re-tag writes what the library says then. Written to the files alone,
  the next Re-tag put the performers back. Whose release it is, its provider
  says (``release_credit``); what the files say is a guess, marked as one and
  never applied by a run nobody looks at.
* one release the library holds as several albums of one artist: applying
  gives their files the same album tags (the majority's), so a media server
  shows one album, as #2072 did. That is the one write left outside Re-tag:
  the library still holds several albums, so Re-tag has nothing to write
  there. Settling which release they are in the library is its own change.

For one album the job has no tag codec of its own.

The rule this job follows, and a new one has to: docs/library-v2-data-flow.md
(its checklist at the end) and docs/library-v2-job-map.md.
"""

import json
import os
import re
from contextlib import closing
from typing import Dict, Optional
from core.library2.maintenance_subjects import active_file_subject_chunks, active_file_subjects
from collections import Counter

from core.repair_jobs import register_job
from core.repair_jobs.base import (
    get_scope_artist, JobContext, JobResult, RepairJob, artist_scoped_subjects, drop_hand_tagged,
    compares_outside, whole_albums_in_scope,
)
from utils.logging_config import get_logger

logger = get_logger("repair_job.album_tag_consistency")


MISSING = '(missing)'

_CHECK_FIELDS = (
    ('check_album_name', 'album', 'album_tag'),
    ('check_album_artist', 'albumartist', 'albumartist_tag'),
    ('check_mb_release_id', 'musicbrainz_albumid', 'mbid_tag'),
)


def _detect_inconsistencies(tag_data, check_album, check_artist, check_mbid):
    """Majority-vote inconsistency detection over per-file tag snapshots.

    A track MISSING a tag the others carry is a variant, not a pass. Upstream
    d97a9b3d6 found the hole: navidrome keys an album on album + album artist
    + musicbrainz release id, so one file without the id splits the album
    exactly like one carrying the wrong id, and the version that only compared
    tracks which HAD a value reported that album consistent. A field nobody
    has is still left alone - there is nothing to normalize to.
    """
    enabled = {
        'check_album_name': check_album,
        'check_album_artist': check_artist,
        'check_mb_release_id': check_mbid,
    }
    inconsistencies = []
    for setting_key, field, tag_key in _CHECK_FIELDS:
        if not enabled.get(setting_key, True):
            continue
        present = [t[tag_key] for t in tag_data if t.get(tag_key)]
        if not present:
            continue
        values = [t.get(tag_key) or MISSING for t in tag_data]
        if len(set(values)) <= 1:
            continue
        # majority among the tracks that HAVE a value; a missing tag never wins
        majority = Counter(present).most_common(1)[0][0]
        outliers = [t for t in tag_data if (t.get(tag_key) or MISSING) != majority]
        inconsistencies.append({
            'field': field,
            'canonical': majority,
            'variants': sorted(set(values), key=lambda v: (v == MISSING, v)),
            'outlier_count': len(outliers),
        })
    return inconsistencies


def split_group_key(artist_name, album_title):
    """Upstream split detection folds punctuation but retains edition qualifiers."""
    return tuple(' '.join(re.sub(r'[^\w\s]', ' ', str(v or '').casefold()).split())
                 for v in (artist_name, album_title))


def split_catalogue_state(conn, album_ids):
    """Snapshot the native release identities a reviewed split was based on."""
    state = []
    for album_id in sorted(set(album_ids)):
        row = conn.execute('SELECT id,primary_artist_id,title,year,release_date,canonical_locked,canonical_source,canonical_album_id '
                           'FROM lib2_albums WHERE id=?', (int(album_id),)).fetchone()
        if row is None:
            raise ValueError('Reviewed album no longer exists')
        editions = conn.execute('SELECT id,title,spotify_id,musicbrainz_id,external_ids,is_default '
                                'FROM lib2_release_editions WHERE release_group_id=? ORDER BY id', (int(album_id),)).fetchall()
        state.append({**dict(row), 'editions': [dict(e) for e in editions]})
    return state


def _compatible_split(state, tags):
    """Reject positive evidence of distinct releases; unknown facts may coexist."""
    years = {str(r.get('year') or r.get('release_date') or '')[:4] for r in state}
    years.discard('')
    years.update(str(t['date_tag'])[:4] for t in tags if t.get('date_tag') and str(t['date_tag'])[:4].isdigit())
    if len(years) > 1 or len({t['rg_tag'] for t in tags if t.get('rg_tag')}) > 1:
        return False
    signatures = []
    from core.library2.native_enrich import _stored_source_ids
    for row in state:
        ids = {}
        for edition in row['editions']:
            if edition['is_default']:
                ids = _stored_source_ids(edition)
        if row['canonical_locked'] and row['canonical_source'] and row['canonical_album_id']:
            ids = {row['canonical_source']: str(row['canonical_album_id'])}
        if ids:
            signatures.append(ids)
    for index, first in enumerate(signatures):
        for second in signatures[index + 1:]:
            common = set(first) & set(second)
            if not common or any(first[source] != second[source] for source in common):
                return False
    return True


VARIOUS_ARTISTS = 'Various Artists'
#: same-titled albums the release-id pass will read the tags of. a title this
#: many albums share is a generic one, and reading every file of it is the cost
RELEASE_GROUP_LIMIT = 40
_DISC_FOLDER = re.compile(r'^(cd|disc|disk)\s*\d+$', re.IGNORECASE)


#: album ids a provider minted for one release, from the sources whose stored
#: ids hold up. Measured on a 71k-album library (Nov 13 2026): 3,250 of 62k
#: tidal album ids sat on more than one owned album, one of them on sixteen
#: unrelated artists' albums of the same name, and amazon's were no better, so
#: neither is evidence of anything. Not lastfm either: that one is a url built
#: from the artist and album NAME. qobuz, bandcamp and audiodb joined nothing
#: there, so they are left out until there is something to judge them by.
RELEASE_ID_SOURCES = ('deezer', 'discogs', 'spotify', 'itunes', 'musicbrainz')
#: what two albums are joined on. Not the barcode: on the same library one upc
#: sat on dozens of unrelated artists' same-titled singles.
_JOINING_IDS = RELEASE_ID_SOURCES + ('release_group',)
_SOURCE_LABELS = {'itunes': 'Apple Music', 'musicbrainz': 'MusicBrainz release',
                  'release_group': 'MusicBrainz release group', 'upc': 'barcode',
                  'audiodb': 'TheAudioDB'}


def source_label(source):
    return _SOURCE_LABELS.get(source) or str(source).capitalize()


def album_release_ids(row):
    """``{source: id}`` for one catalogue album: every id that names its release."""
    ids = {}
    try:
        stored = json.loads(row['external_ids'] or '{}')
    except (TypeError, ValueError):
        stored = {}
    if isinstance(stored, dict):
        for source in RELEASE_ID_SOURCES:
            value = str(stored.get(source) or '').strip()
            if value:
                ids[source] = value
    for source, column in (('spotify', 'spotify_id'), ('musicbrainz', 'musicbrainz_id'),
                           ('release_group', 'musicbrainz_release_group_id'), ('upc', 'upc')):
        value = str(row[column] or '').strip()
        if value:
            ids.setdefault(source, value)
    return ids


def albums_sharing_a_release_id(rows):
    """Groups of albums that one provider says are the same release.

    ``rows`` are catalogue albums of one title. Two are joined when any one
    trusted source gave both the same id, whichever source that is: a split album
    often has no MusicBrainz id in its files and the same Deezer or Discogs id
    on every piece (Storm, #2072). Two albums MusicBrainz places in different
    release groups are never joined, whatever else agrees.

    Returns ``[(album ids, source, id), ...]``, the id being the one the most
    albums of the group share.
    """
    ids = {int(row['id']): album_release_ids(row) for row in rows}
    parent = {album: album for album in ids}

    def root(album):
        while parent[album] != album:
            parent[album] = parent[parent[album]]
            album = parent[album]
        return album

    holders = {}
    for album, found in ids.items():
        for pair in found.items():
            if pair[0] in _JOINING_IDS:
                holders.setdefault(pair, []).append(album)
    for (_source, _value), albums in sorted(holders.items()):
        for other in albums[1:]:
            first, second = ids[albums[0]].get('release_group'), ids[other].get('release_group')
            if first and second and first != second:
                continue
            parent[root(other)] = root(albums[0])
    groups = {}
    for album in ids:
        groups.setdefault(root(album), set()).add(album)
    found = []
    for members in groups.values():
        if len(members) < 2:
            continue
        shared = sorted(((len(set(albums) & members), source, value)
                         for (source, value), albums in holders.items()
                         if len(set(albums) & members) >= 2),
                        key=lambda entry: (-entry[0], RELEASE_ID_SOURCES.index(entry[1])
                                           if entry[1] in RELEASE_ID_SOURCES else 99))
        if shared:
            found.append((members, shared[0][1], shared[0][2]))
    return found


def release_folder(path):
    """The folder a release lives in: a file's own, or the one above a disc folder."""
    folder = os.path.dirname(str(path or '').replace('\\', '/').rstrip('/'))
    if _DISC_FOLDER.match(os.path.basename(folder)):
        folder = os.path.dirname(folder)
    return folder


def folder_split_album_artist(tags):
    """The album artist a folder of same-titled files should share, or None:
    a guess from the files, for when no provider names one.

    A compilation ripped with no album artist tag lands on the server as one
    album per track artist (#2072: Wipeout Pulse as sixteen one-track albums).
    When most files already name one album artist, that is it. When nobody
    agrees and three or more artists are in the folder, it is a compilation:
    Various Artists. Two artists splitting a folder evenly is not enough to
    say which.
    """
    named = [t['albumartist_tag'] for t in tags if t.get('albumartist_tag')]
    if named:
        value, count = Counter(named).most_common(1)[0]
        if count * 2 > len(tags):
            return value
    seen = {(t.get('albumartist_tag') or t.get('artist_tag') or '').casefold() for t in tags}
    seen.discard('')
    return VARIOUS_ARTISTS if len(seen) >= 3 else None


def _named_owner(context, album_ids):
    """whose release the providers say the pieces are; one nobody asked yet is
    asked now. None: only the files are left to guess from"""
    from core.library2 import release_credit
    with closing(context.db._get_connection()) as conn:
        owner, waiting = release_credit.owner_named(conn, album_ids)
    if waiting and release_credit.ensure(context.db, waiting, should_stop=context.check_stop):
        with closing(context.db._get_connection()) as conn:
            owner, _still = release_credit.owner_named(conn, album_ids)
    return owner


class _Piece:
    """What the split passes read of one file. They compare albums across the
    whole library, so they need every file at once: the full subject of each
    came to 14 GB on a 1.2M-file library, these few fields to a few hundred
    MB. Reads like the subject dict; the stored tags are fetched when asked."""

    __slots__ = ('file_id', 'track_id', 'album_id', 'artist_id', 'owner_profile_id', 'path',
                 'title', 'track_number', 'disc_number', 'album_title', 'artist_name',
                 'album_artist_name')

    def __init__(self, subject, shared):
        for name in self.__slots__:
            value = subject.get(name)
            if isinstance(value, str) and name not in ('path', 'title'):
                value = shared.setdefault(value, value)
            setattr(self, name, value)

    def get(self, name, default=None):
        return getattr(self, name, default)

    def __getitem__(self, name):
        try:
            return getattr(self, name)
        except AttributeError:
            raise KeyError(name) from None


def _splittable(pieces, about=None):
    """the files whose album title another album of the same library has too:
    every split group shares its title, so the rest can't be in one.
    ``about``: only the titles of these albums (a scoped run's)"""
    albums = {}
    keys = {}
    for piece in pieces:
        title = piece.album_title
        if title not in keys:
            keys[title] = split_group_key('', title)[1]
        albums.setdefault((keys[title], piece.owner_profile_id), set()).add(piece.album_id)
    split = {key for key, ids in albums.items() if len(ids) > 1 and (about is None or not about.isdisjoint(ids))}
    return [p for p in pieces if (keys[p.album_title], p.owner_profile_id) in split]


def _with_stored_tags(conn, subjects):
    """``(subject, tags_json, missing_tags_json)``: from the subject when it
    brings them, else read for the whole group at once"""
    ids = [int(s['file_id']) for s in subjects if isinstance(s, _Piece)]
    stored = {}
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        for row in conn.execute('SELECT id, tags_json, missing_tags_json FROM lib2_track_files '
                                f"WHERE id IN ({','.join('?' * len(part))})", part):
            stored[int(row[0])] = (row[1], row[2])
    for subject in subjects:
        if isinstance(subject, _Piece):
            yield (subject, *stored.get(int(subject['file_id']), (None, None)))
        else:
            yield subject, subject.get('tags_json'), subject.get('missing_tags_json')


#: files whose tags one run remembers between its passes
MAX_REMEMBERED = 50_000

#: snapshots one run may read again (never read, or stored before ids were kept)
MAX_FILE_READS = 2000
#: a consistency field -> the tag field Re-tag writes for it
RETAG_FIELDS = {'album': 'album', 'albumartist': 'album_artist',
                'musicbrainz_albumid': 'MUSICBRAINZ_RELEASE_ID'}


def _read_subject_tags(subjects, context, seen=None):
    """The stored tags of each subject's file. ``seen`` is a ``{file id: tags}``
    memo a caller reading the same files in several passes hands in."""
    from core.library2.tag_cache import stored_snapshot
    budget = getattr(context, '_consistency_reads', None)
    if budget is None:
        budget = [MAX_FILE_READS]
        try:
            context._consistency_reads = budget
        except AttributeError:
            pass
    tags = []
    if seen is not None and len(seen) > MAX_REMEMBERED:
        # the tags are in the database; only "could not be read" is kept
        for file_id in [k for k, v in seen.items() if v]:
            del seen[file_id]
    with closing(context.db._get_connection()) as conn:
        unseen = [s for s in subjects if seen is None or s['file_id'] not in seen]
        loaded = {s['file_id']: (tags_json, missing)
                  for s, tags_json, missing in _with_stored_tags(conn, unseen)}
        for subject in subjects:
            if seen is not None and subject['file_id'] in seen:
                if seen[subject['file_id']]:
                    tags.append(dict(seen[subject['file_id']]))
                continue
            tags_json, missing_tags_json = loaded[subject['file_id']]
            left = budget[0]
            if seen is not None:
                seen[subject['file_id']] = None
            snapshot = stored_snapshot(conn, subject['file_id'], subject.get('path'),
                                       tags_json,
                                       missing_tags_json=missing_tags_json,
                                       need='source_ids', budget=budget)
            if budget[0] != left:
                # a file was read and its snapshot written: the next one is
                # opened without holding the write lock
                conn.commit()
            if not snapshot or not any(k != '_validation' for k in snapshot):
                continue
            ids = snapshot.get('source_ids') or {}
            albumartist = snapshot.get('albumartist')
            if isinstance(albumartist, list):
                albumartist = albumartist[0] if albumartist else None
            tags.append({'track_id': f"lib2:{subject['track_id']}", 'file_id': subject['file_id'],
                'album_id': subject['album_id'], 'owner_profile_id': subject.get('owner_profile_id'),
                'track_title': subject.get('title'), 'file_path': str(subject.get('path') or ''),
                'snapshot': snapshot,
                'album_tag': snapshot.get('album'), 'albumartist_tag': albumartist,
                'mbid_tag': ids.get('MUSICBRAINZ_RELEASE_ID'),
                'artist_tag': snapshot.get('artist'),
                'rg_tag': ids.get('MUSICBRAINZ_RELEASEGROUPID'), 'date_tag': snapshot.get('year')})
            if seen is not None:
                # without the snapshot: no pass that remembers reads it
                seen[subject['file_id']] = {k: v for k, v in tags[-1].items() if k != 'snapshot'}
        conn.commit()   # the snapshots fetched for files never read
    return tags


def files_behind_library(context, tags, fields):
    """the files whose album tags differ from the library's: ``{field:
    (file value, library value)}`` per file id, Re-tag's own comparison on
    the stored snapshot. A field the library holds no value for is no
    difference: nothing would be written."""
    from core.library2.retag import stored_differences
    wanted = [RETAG_FIELDS[f] for f in fields if f in RETAG_FIELDS]
    behind = {}
    with closing(context.db._get_connection()) as conn:
        for tag in tags:
            track_id = int(str(tag['track_id']).split(':')[-1])
            differs = stored_differences(conn, track_id, tag['snapshot'], wanted)
            if differs:
                behind[tag['file_id']] = differs
    return behind


def _against_library(context, tags, inconsistencies):
    """the inconsistencies the library settles: each field's value becomes
    the library's, and only the files that differ from it stay. Answers
    ``(inconsistencies, files)``, both empty when the library holds none of
    the values (there is nothing a write could put right)."""
    behind = files_behind_library(context, tags, [i['field'] for i in inconsistencies])
    settled = []
    for inc in inconsistencies:
        key = RETAG_FIELDS.get(inc['field'])
        values = [d[key][1] for d in behind.values() if key in d]
        if not values:
            continue
        settled.append({**inc, 'canonical': Counter(values).most_common(1)[0][0],
                        'outlier_count': len(values)})
    keys = {RETAG_FIELDS[i['field']] for i in settled}
    return settled, [t for t in tags if keys & set(behind.get(t['file_id']) or {})]


def release_id_gap(tags):
    """``(release id, files without it, files with it)`` when some of an album's
    files carry no MusicBrainz release id and every file that has one carries
    the SAME one; else None.

    jojo5568: an import whose musicbrainz lookup failed for the first track
    (or first few) wrote them with no release id, and navidrome showed the
    album twice. ``_against_library`` drops that finding when the library
    itself holds no release id for the album: nothing to write from. The
    album's own files hold the answer, so applying fills the gaps from them
    (``core.album_consistency.fill_missing_album_ids``). Two different ids
    among the files is two editions, which this never decides; a file whose
    album title differs from the tagged files' is left out."""
    from core.album_consistency import _fold_title
    have = [t for t in tags if t.get('mbid_tag')]
    missing = [t for t in tags if not t.get('mbid_tag')]
    if not have or not missing or len({t['mbid_tag'] for t in have}) != 1:
        return None
    albums = {_fold_title(t.get('album_tag')) for t in have}
    missing = [t for t in missing if _fold_title(t.get('album_tag')) in albums - {''}]
    if not missing:
        return None
    return have[0]['mbid_tag'], missing, have


@register_job
class AlbumTagConsistencyJob(RepairJob):
    job_id = 'album_tag_consistency'
    supports_artist_scope = True
    display_name = 'Album Tag Consistency'
    description = 'Finds albums where tracks have inconsistent tags causing media server splits'
    help_text = (
        'Scans your library for albums whose files carry different album names, album '
        'artists or MusicBrainz release ids, read from the tags the library stored for '
        'each file.\n\n'
        'These inconsistencies cause media servers like Navidrome to split one album '
        'into multiple entries (e.g. "Simulation Theory" and "Simulation Theory (Super Deluxe)").\n\n'
        'The library is the reference, not the majority of the files: a finding lists the '
        'files whose tags differ from the library, and applying it has Library Re-tag write '
        'the library\'s values into them.\n\n'
        'A compilation with no album artist tag, filed as one album per track artist, '
        'is reported too: one folder, one title, several album artists, or the same '
        'title in three or more artist folders whose track numbers fit together as one record, '
        'or same-titled albums whose files carry one MusicBrainz release id wherever they sit, '
        'or that Deezer, Discogs, Spotify, Apple Music or MusicBrainz gave the same album id and '
        'whose track numbers fit together as one record.\n\n'
        'Also reviews album rows with the same artist and title that may have split on your '
        'server. Conflicting years, release identities, editions and library owners are kept '
        'separate. Unify Tags gives their files the same album tags (the most common ones), '
        'so the server shows one album; the albums stay apart in the library. Manual fields, '
        'hand tags and pins are protected.\n\n'
        'Settings:\n'
        '- Check album name: Detect inconsistent album title tags\n'
        '- Check album artist: Detect inconsistent album artist tags\n'
        '- Check MB release ID: Detect inconsistent MusicBrainz Album IDs'
    )
    icon = 'repair-icon-consistency'
    default_enabled = False
    default_interval_hours = 168  # Weekly
    default_settings = {
        'check_album_name': True,
        'check_album_artist': True,
        'check_mb_release_id': True,
    }
    auto_fix = False
    supports_file_scope = True

    def _get_settings(self, context: JobContext) -> dict:
        """Get job settings from config, merged with defaults."""
        cfg = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {})
        merged = dict(self.default_settings)
        if isinstance(cfg, dict):
            merged.update(cfg)
        return merged

    def estimate_scope(self, context: JobContext) -> int:
        try:
            counts: Dict[int, int] = {}
            for subjects in active_file_subject_chunks(
                    context.db, context.config_manager, read=active_file_subjects):
                for subject in artist_scoped_subjects(context, subjects):
                    counts[int(subject["album_id"])] = counts.get(int(subject["album_id"]), 0) + 1
            return sum(1 for count in counts.values() if count >= 2)
        except Exception:
            return 0

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()
        settings = self._get_settings(context)
        check_album = settings.get("check_album_name", True)
        check_artist = settings.get("check_album_artist", True)
        check_mbid = settings.get("check_mb_release_id", True)
        if any((check_album, check_artist, check_mbid)):
            # whole albums, a few thousand files at a time: one album's tracks
            # are compared while its chunk is here, and of each file only what
            # the split passes need is kept
            pieces, shared = [], {}
            about = set() if compares_outside(context) else None
            files = {'done': 0, 'total': None}
            chunks = active_file_subject_chunks(
                context.db, context.config_manager, read=active_file_subjects,
                on_plan=lambda total: files.update(total=total))
            while True:
                try:
                    chunk = next(chunks, None)
                    if chunk is None:
                        break
                    read = len(chunk)
                    everything = chunk
                    in_scope = artist_scoped_subjects if about is None else whole_albums_in_scope
                    chunk = drop_hand_tagged(context, in_scope(context, chunk))
                except Exception as e:
                    logger.warning("V2 subject enumeration failed: %s", e)
                    result.errors += 1
                    return result
                several = files['total'] is not None and (files['done'] or read < files['total'])
                self._scan_native_albums(
                    context, result, chunk, check_album, check_artist, check_mbid,
                    files=files if several else None,
                )
                files['done'] += read
                if several and context.update_progress:
                    context.update_progress(files['done'], files['total'])
                if context.check_stop() or context.wait_if_paused():
                    return result
                if about is not None:
                    # the other half of a split album is on another album: it
                    # is read too, only a split of an asked one is reported
                    about.update(s['album_id'] for s in chunk)
                    chunk = drop_hand_tagged(context, everything)
                pieces.extend(_Piece(s, shared) for s in chunk)
            del shared
            subjects = _splittable(pieces, about)
            del pieces
            if not context.check_stop():
                self._scan_split_groups(context, result, subjects, check_album, check_artist, check_mbid, about)
            if check_artist and not context.check_stop():
                self._scan_folder_splits(context, result, subjects, check_album, check_mbid, about)
        return result

    def _scan_split_groups(self, context, result, subjects, check_album, check_artist, check_mbid, about=None):
        """Review same-name native rows as a group, without merging the catalogue."""
        try:
            groups = {}
            for subject in subjects:
                # one album split across rows shares its ALBUM artist; the
                # first track credit differs on every guest spot and split
                # the album's tracks into groups that never compared
                album_artist = subject.get('album_artist_name') or subject.get('artist_name')
                key = (*split_group_key(album_artist, subject.get('album_title')), subject.get('owner_profile_id'))
                if key[0] and key[1]:
                    groups.setdefault(key, []).append(subject)
            for subjects in groups.values():
                if context.check_stop() or context.wait_if_paused():
                    return
                album_ids = sorted({s['album_id'] for s in subjects})
                if len(album_ids) < 2 or (about is not None and about.isdisjoint(album_ids)):
                    continue
                tags = _read_subject_tags(subjects, context)
                if len({t['album_id'] for t in tags}) < 2:
                    continue
                with closing(context.db._get_connection()) as conn:
                    state = split_catalogue_state(conn, album_ids)
                if not _compatible_split(state, tags):
                    continue
                result.scanned += 1
                inconsistencies = _detect_inconsistencies(tags, check_album, check_artist, check_mbid)
                if not inconsistencies or not context.create_finding:
                    continue
                album_title = subjects[0].get('album_title')
                artist_name = subjects[0].get('album_artist_name') or subjects[0].get('artist_name')
                files = sorted({t['file_id'] for t in tags})
                inserted = context.create_finding(job_id=self.job_id, finding_type='album_tag_inconsistency',
                    severity='warning', entity_type='album', entity_id=f'lib2:{album_ids[0]}', file_path=None,
                    title=f'Split on your server: {album_title} by {artist_name}',
                    description=f'{len(album_ids)} catalogue rows with matching artist/title have inconsistent file tags. Review the listed files.',
                    details={'album_id': f'lib2:{album_ids[0]}', 'album_ids': album_ids, 'server_split': True,
                        'split_catalogue_state': state, 'library_v2_native': True,
                        'library_owner_id': subjects[0].get('owner_profile_id') or 1,
                        'album_title': album_title, 'artist_name': artist_name, 'inconsistencies': inconsistencies,
                        'track_count': len(tags), 'tracks': [{'id': t['track_id'], 'track_id': t['track_id'],
                            'file_id': t['file_id'], 'album_id': t['album_id'], 'owner_profile_id': t['owner_profile_id'],
                            'title': t['track_title'], 'file_path': t['file_path']} for t in tags],
                        'library_v2': {'album_id': album_ids[0], 'album_ids': album_ids, 'artist_id': subjects[0].get('artist_id'),
                            'track_ids': sorted({s['track_id'] for s in subjects}), 'file_ids': files}})
                if inserted:
                    result.findings_created += 1
                else:
                    result.findings_skipped_dedup += 1
        except Exception as exc:
            logger.warning('Native split album scan failed: %s', exc)
            result.errors += 1

    def _scan_folder_splits(self, context, result, subjects, check_album, check_mbid, about=None):
        """One folder, one album title, several album artists (#2072).

        The same-artist pass above cannot see these: a compilation with no
        album artist tag is filed under each track's own artist, so no two of
        its rows share an artist. What they share is the folder and the title.

        Or the tags say so themselves: the same MusicBrainz release id on files
        of same-titled albums, wherever they are kept.

        Or the title and the shelf: an organiser that filed by track artist
        leaves one track in each of ``Skream/Wipeout Pulse``,
        ``Kraftwerk/Wipeout Pulse`` and so on. Those are grouped by the folder
        above the artist folders, and because every artist has a "Greatest
        Hits", that group has to look like one record: three or more albums,
        and no two files holding the same disc and track number.
        """
        try:
            groups, shelves, titled = {}, {}, {}
            for subject in subjects:
                folder = release_folder(subject.get('path'))
                title = split_group_key('', subject.get('album_title'))[1]
                if folder and title:
                    owner = subject.get('owner_profile_id')
                    groups.setdefault((folder.casefold(), title, owner), []).append(subject)
                    titled.setdefault((title, owner), []).append(subject)
                    shelf = os.path.dirname(os.path.dirname(folder))
                    if shelf:
                        shelves.setdefault((shelf.casefold(), title, owner), []).append(subject)
            reported = set()
            read = {}  # the passes below overlap: each file is opened once

            def by_release():
                """Wherever the files sit: albums of one title under different
                album artists whose files carry the same MusicBrainz release id
                are one release, on the tags' own word (#2072, Storm: "I
                thought this was metadata based rather than folder based").
                A title half the library shares ("Greatest Hits") is not read
                through: past RELEASE_GROUP_LIMIT albums the folder passes
                above are the ones that apply."""
                for same_title in titled.values():
                    albums = {s['album_id'] for s in same_title}
                    if not 2 <= len(albums) <= RELEASE_GROUP_LIMIT or albums <= reported:
                        continue
                    if len({str(s.get('album_artist_name') or s.get('artist_name') or '').casefold()
                            for s in same_title}) < 2:
                        continue
                    releases = {}
                    for tag in _read_subject_tags(same_title, context, read):
                        if tag.get('mbid_tag'):
                            releases.setdefault(tag['mbid_tag'], set()).add(tag['file_id'])
                    for file_ids in releases.values():
                        yield [s for s in same_title if s['file_id'] in file_ids], 'release'

            evidence = {}

            def by_catalogue_id():
                """Wherever the files sit and whatever their tags hold: albums
                of one title under different album artists that a provider
                gave the same album id (#2072, Storm: "some albums that are
                split have the same Deezer or Discogs ID, so this could be
                provider agnostic"). Read from the catalogue, no file opened.
                A provider's id is a match somebody's search made, and a search
                by title can land two artists' "Fallen" on one id, so the
                pieces also have to fit together as one record (below)."""
                wanted = {}
                for (title, owner), same_title in titled.items():
                    albums = {s['album_id'] for s in same_title}
                    if not 2 <= len(albums) <= RELEASE_GROUP_LIMIT:
                        continue
                    if len({str(s.get('album_artist_name') or s.get('artist_name') or '').casefold()
                            for s in same_title}) < 2:
                        continue
                    wanted[(title, owner)] = sorted(albums)
                if not wanted:
                    return
                rows = {}
                with closing(context.db._get_connection()) as conn:
                    every = sorted({a for albums in wanted.values() for a in albums})
                    for start in range(0, len(every), 500):
                        part = every[start:start + 500]
                        for row in conn.execute(
                                'SELECT id, spotify_id, musicbrainz_id, musicbrainz_release_group_id, '
                                f"upc, external_ids FROM lib2_albums WHERE id IN ({','.join('?' * len(part))})",
                                part):
                            rows[int(row['id'])] = row
                for key, albums in wanted.items():
                    for members, source, value in albums_sharing_a_release_id(
                            [rows[a] for a in albums if a in rows]):
                        if members <= reported:
                            continue
                        evidence[frozenset(members)] = (source, value)
                        yield [s for s in titled[key] if s['album_id'] in members], 'catalogue'

            def candidates():
                for members in groups.values():
                    yield members, 'folder'
                for members in shelves.values():
                    yield members, 'shelf'
                if context.report_progress:
                    context.report_progress(
                        phase='Comparing same-titled albums across artists...',
                        log_line=(f'{len(titled)} album titles, single-track albums included: '
                                  'looking for one release filed under several album artists'),
                        log_type='info')
                yield from by_release()
                yield from by_catalogue_id()

            for members, kind in candidates():
                if context.check_stop() or context.wait_if_paused():
                    return
                across_folders = kind == 'shelf'
                if kind == 'catalogue':
                    # one record has one track 3: unnumbered files or two on
                    # the same disc and track are two albums of the same name
                    places = [(int(s.get('disc_number') or 1), int(s.get('track_number') or 0))
                              for s in members]
                    if any(track <= 0 for _disc, track in places) or len(set(places)) != len(places):
                        continue
                if kind in ('release', 'catalogue') and {s['album_id'] for s in members} <= reported:
                    continue
                if across_folders:
                    folders = {release_folder(s.get('path')).casefold() for s in members}
                    places = [(int(s.get('disc_number') or 1), int(s.get('track_number') or 0))
                              for s in members]
                    if (len(folders) < 3 or len({s['album_id'] for s in members}) < 3
                            or any(track <= 0 for _disc, track in places)
                            or len(set(places)) != len(places)
                            or {s['album_id'] for s in members} <= reported):
                        continue
                album_ids = sorted({s['album_id'] for s in members})
                artists = {str(s.get('album_artist_name') or s.get('artist_name') or '').casefold()
                           for s in members}
                if len(album_ids) < 2 or len(artists) < 2 or (about is not None and about.isdisjoint(album_ids)):
                    continue
                tags = _read_subject_tags(members, context, read)
                if len({t['album_id'] for t in tags}) < 2:
                    continue
                # positive signs of two releases sharing a folder keep them apart
                years = {str(t['date_tag'])[:4] for t in tags
                         if t.get('date_tag') and str(t['date_tag'])[:4].isdigit()}
                # a provider's own id for the release outranks a year tag: the
                # pieces of one split album are often tagged with different
                # years, and that is one of the things to put right
                if kind == 'catalogue':
                    years = set()
                if len(years) > 1 or len({t['rg_tag'] for t in tags if t.get('rg_tag')}) > 1:
                    continue
                result.scanned += 1
                owner = _named_owner(context, album_ids)
                album_artist = owner['name'] if owner else folder_split_album_artist(tags)
                if not album_artist or not context.create_finding:
                    continue
                filed = {s['file_id']: str(s.get('album_artist_name') or s.get('artist_name') or '')
                         for s in members}
                outliers = [t for t in tags if (t.get('albumartist_tag') or '') != album_artist
                            or filed[t['file_id']].casefold() != album_artist.casefold()]
                variants = sorted({t.get('albumartist_tag') or MISSING for t in tags},
                                  key=lambda v: (v == MISSING, v))
                inconsistencies = [{'field': 'albumartist', 'canonical': album_artist,
                                    'variants': variants, 'outlier_count': len(outliers)}]
                inconsistencies += _detect_inconsistencies(tags, check_album, False, check_mbid)
                with closing(context.db._get_connection()) as conn:
                    state = split_catalogue_state(conn, album_ids)
                album_title = members[0].get('album_title')
                reported.update(album_ids)
                where = {'shelf': 'sit in separate artist folders',
                         'release': 'carry the same MusicBrainz release id'}.get(
                             kind, 'sit in one folder')
                shared_id = evidence.get(frozenset(s['album_id'] for s in members))
                if kind == 'catalogue' and shared_id:
                    where = f'have the same {source_label(shared_id[0])} id ({shared_id[1]})'
                inserted = context.create_finding(
                    job_id=self.job_id, finding_type='album_tag_inconsistency',
                    severity='warning', entity_type='album', entity_id=f'lib2:{album_ids[0]}',
                    file_path=None,
                    title=f'Split by artist on your server: {album_title}',
                    description=(
                        f'{len(album_ids)} albums named "{album_title}" {where} under '
                        f'{len(artists)} different album artists. '
                        + (f'{source_label(owner["provider"])} lists the release as "{album_artist}". '
                           if owner else
                           f'No source says whose release it is: "{album_artist}" is a guess from the files. ')
                        + f'Unify Tags files it under "{album_artist}" in the library and writes '
                          'that album artist to every file, so the server shows one album.'),
                    details={'album_id': f'lib2:{album_ids[0]}', 'album_ids': album_ids,
                        'server_split': True, 'folder_split': True, 'split_evidence': kind,
                        'owner': owner or {'name': album_artist, 'id': None, 'provider': None},
                        'guessed_owner': owner is None,
                        'shared_release_id': ({'source': shared_id[0], 'id': shared_id[1]}
                                              if kind == 'catalogue' and shared_id else None),
                        'split_catalogue_state': state, 'library_v2_native': True,
                        'library_owner_id': members[0].get('owner_profile_id') or 1,
                        'album_title': album_title, 'artist_name': album_artist,
                        'inconsistencies': inconsistencies, 'track_count': len(tags),
                        'tracks': [{'id': t['track_id'], 'track_id': t['track_id'],
                            'file_id': t['file_id'], 'album_id': t['album_id'],
                            'owner_profile_id': t['owner_profile_id'],
                            'title': t['track_title'], 'file_path': t['file_path']} for t in tags],
                        'library_v2': {'album_id': album_ids[0], 'album_ids': album_ids,
                            'artist_id': members[0].get('artist_id'),
                            'track_ids': sorted({s['track_id'] for s in members}),
                            'file_ids': sorted({t['file_id'] for t in tags})}})
                if inserted:
                    result.findings_created += 1
                else:
                    result.findings_skipped_dedup += 1
                if context.report_progress:
                    context.report_progress(
                        log_line=f'Found: {album_title}, split across {len(artists)} album artists',
                        log_type='warning')
        except Exception as exc:
            logger.warning('Folder split album scan failed: %s', exc)
            result.errors += 1

    def _scan_native_albums(self, context: JobContext, result: JobResult, file_subjects,
                            check_album: bool, check_artist: bool, check_mbid: bool,
                            files: Optional[Dict] = None):
        """Library-v2 releases grouped by their native file subjects.

        ``files``: this is one chunk of a run that counts its progress in
        files (``{'done', 'total'}``), not in this call's albums."""
        # One finding per release: its id is the dedup key, so a per-library
        # split would let one library's finding overwrite the other's. The
        # fix still checks each listed file's owner.
        albums = {}
        for subject in file_subjects:
            albums.setdefault(subject['album_id'], []).append(subject)

        # The skip breakdown, ported from the legacy projection this replaced.
        # It is not decoration: an album with two tracks and no stored file paths is
        # the Navidrome-shaped gap, and without the breakdown "Scanned: 1" against a
        # three-album library reads as a broken scan rather than as two deliberate
        # exclusions.
        # The scoped artist's releases, as upstream's album-artist filter: a
        # guest-led first track does not hide one, a guest spot is not one.
        scope_artist = get_scope_artist(context)
        eligible, single_track, no_paths = [], 0, 0
        for album_id, subjects in albums.items():
            if scope_artist and (subjects[0].get('album_artist_name') or '').casefold() != scope_artist.casefold():
                continue
            if len(subjects) < 2:
                single_track += 1
            elif not [s for s in subjects if str(s.get('path') or '').strip()]:
                no_paths += 1
            else:
                eligible.append((album_id, subjects))
        total = len(eligible) + single_track + no_paths
        if context.report_progress and files is None:
            context.report_progress(
                # "Checking 3632 of 12376 albums" read as two thirds of the
                # library being left out (#2072). this step compares the tracks
                # INSIDE an album, which takes two; the split passes after it
                # look at every album, and the log says so
                phase=f'Comparing the tracks inside {len(eligible)} of {total} albums...',
                total=len(eligible),
                log_line=(
                    f'{total} albums in the database — {len(eligible)} eligible, '
                    f'{single_track} single-track, {no_paths} without stored file paths. '
                    'This step compares the tracks inside one album, so it needs two or more. '
                    'Every album, single-track ones included, is then compared with the '
                    'others of its title for a release split across album artists.'
                ),
                log_type='info')
        if context.update_progress and files is None:
            context.update_progress(0, len(eligible))

        unreadable = 0
        for idx, (album_id, subjects) in enumerate(eligible):
            if context.check_stop() or context.wait_if_paused():
                return
            result.scanned += 1
            # G11-8: the bar sat at 0/N for the whole run; 3.6.1 moved it and
            # named an album every 20
            if context.update_progress and files is None:
                context.update_progress(idx + 1, len(eligible))
            if context.report_progress and files is not None and idx == 0:
                context.report_progress(
                    scanned=files['done'], total=files['total'],
                    phase=f"Scanning file {files['done']} / {files['total']}",
                    log_line=f"{subjects[0].get('artist_name')} — {subjects[0].get('album_title')}",
                    log_type='info')
            if context.report_progress and files is None and idx % 20 == 0:
                context.report_progress(
                    scanned=idx + 1, total=len(eligible),
                    phase=f'Scanning {idx + 1} / {len(eligible)}',
                    log_line=f"{subjects[0].get('artist_name')} — {subjects[0].get('album_title')}",
                    log_type='info')

            tag_data = _read_subject_tags(subjects, context)

            if len(tag_data) < 2:
                # Eligible on paper, but the files are not there to read. Counted and
                # reported rather than silently skipped — this is what tells a user
                # their paths have drifted.
                unreadable += 1
                continue

            inconsistencies = _detect_inconsistencies(
                tag_data, check_album, check_artist, check_mbid)
            if not inconsistencies or not context.create_finding:
                continue
            # the library's value is the one the files take, not the majority's
            all_tags = tag_data
            inconsistencies, tag_data = _against_library(context, tag_data, inconsistencies)
            if not inconsistencies:
                # the library holds no release id, but the album's own files
                # agree on one and some files lack it (jojo5568)
                gap = release_id_gap(all_tags) if check_mbid else None
                if gap:
                    self._report_release_id_gap(context, result, album_id, subjects, gap)
                continue

            album_title = subjects[0].get('album_title')
            artist_name = subjects[0].get('artist_name')
            fields_affected = ', '.join(i['field'] for i in inconsistencies)
            total_outliers = len(tag_data)
            desc_parts = []
            for inc in inconsistencies:
                variants_str = ' vs '.join(f'"{v}"' for v in inc['variants'][:3])
                desc_parts.append(f"{inc['field']}: {variants_str}, the library has \"{inc['canonical']}\"")

            inserted = context.create_finding(
                job_id=self.job_id,
                finding_type='album_tag_inconsistency',
                severity='warning',
                entity_type='album',
                entity_id=f"lib2:{album_id}",
                file_path=None,
                title=f'Inconsistent tags: {album_title} by {artist_name}',
                description=(f'{total_outliers} file(s) differ from the library in {fields_affected}. '
                             + '; '.join(desc_parts)
                             + '. Apply has Library Re-tag write the library\'s values into them.'),
                details={
                    'album_id': f"lib2:{album_id}",
                    'album_title': album_title,
                    'artist_name': artist_name,
                    'inconsistencies': inconsistencies,
                    'track_count': len(tag_data),
                    'tracks': [{'id': t['track_id'], 'track_id': t['track_id'], 'file_id': t['file_id'],
                                'album_id': album_id, 'owner_profile_id': t['owner_profile_id'],
                                'title': t['track_title'], 'file_path': t['file_path']} for t in tag_data],
                    'library_v2_native': True,
                    'library_v2': {
                        'artist_id': subjects[0].get('artist_id'),
                        'album_id': album_id,
                        'track_id': None,
                        'file_id': None,
                        'artist_ids': [subjects[0]['artist_id']] if subjects[0].get('artist_id') else [],
                        'album_ids': [album_id],
                        'track_ids': sorted({s['track_id'] for s in subjects}),
                        'file_ids': sorted({s['file_id'] for s in subjects}),
                    },
                },
            )
            if inserted:
                result.findings_created += 1
            else:
                result.findings_skipped_dedup += 1
            if context.report_progress:
                context.report_progress(log_line=f'Found: {album_title} — {fields_affected}',
                                        log_type='warning')

        if unreadable and context.report_progress:
            context.report_progress(
                log_line=(f'{unreadable} album(s) skipped because their files '
                          f'could not be read'),
                log_type='warning')

    def _report_release_id_gap(self, context, result, album_id, subjects, gap):
        """one finding for an album whose files agree on a release id that
        some of them lack. Applying copies the album-level tags from the
        files that have it (``_fix_album_tag_inconsistency``, sibling_fill)."""
        release, missing, have = gap
        album_title = subjects[0].get('album_title')
        artist_name = subjects[0].get('artist_name')
        names = ', '.join(os.path.basename(t['file_path']) for t in missing[:3])
        if len(missing) > 3:
            names += f' and {len(missing) - 3} more'

        def _track(t):
            return {'id': t['track_id'], 'track_id': t['track_id'], 'file_id': t['file_id'],
                    'album_id': album_id, 'owner_profile_id': t['owner_profile_id'],
                    'title': t['track_title'], 'file_path': t['file_path']}

        inserted = context.create_finding(
            job_id=self.job_id,
            finding_type='album_tag_inconsistency',
            severity='warning',
            entity_type='album',
            entity_id=f"lib2:{album_id}",
            file_path=None,
            title=f'Missing release id: {album_title} by {artist_name}',
            description=(f'{len(missing)} of {len(missing) + len(have)} tracks have no MusicBrainz '
                         f'release id ({names}); the other {len(have)} all carry {release}. '
                         'Media servers like Navidrome show the album twice. Apply copies the '
                         'album tags from the tracks that have them.'),
            details={
                'album_id': f"lib2:{album_id}",
                'album_title': album_title,
                'artist_name': artist_name,
                'sibling_fill': True,
                'release_mbid': release,
                'inconsistencies': [{'field': 'musicbrainz_albumid', 'canonical': release,
                                     'variants': [release, MISSING], 'outlier_count': len(missing)}],
                'track_count': len(missing) + len(have),
                'tracks': [_track(t) for t in missing],
                'donor_tracks': [_track(t) for t in have],
                'library_v2_native': True,
                'library_v2': {
                    'artist_id': subjects[0].get('artist_id'),
                    'album_id': album_id,
                    'track_id': None,
                    'file_id': None,
                    'artist_ids': [subjects[0]['artist_id']] if subjects[0].get('artist_id') else [],
                    'album_ids': [album_id],
                    'track_ids': sorted({s['track_id'] for s in subjects}),
                    'file_ids': sorted({s['file_id'] for s in subjects}),
                },
            },
        )
        if inserted:
            result.findings_created += 1
        else:
            result.findings_skipped_dedup += 1
        if context.report_progress:
            context.report_progress(log_line=f'Found: {album_title}: {len(missing)} track(s) without a release id',
                                    log_type='warning')
