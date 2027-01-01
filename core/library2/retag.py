"""Phase C: tag preview + re-tag for Library v2 tracks.

Reuses the proven tag engine (``core/tag_writer``: ``read_file_tags`` /
``build_tag_diff`` / ``write_tags_to_file`` with its placeholder-overwrite
guards) — only the DB side of the diff comes from the ``lib2_*`` tables
instead of the legacy library.

Cover embedding uses the lib2 artwork cache (media-server-independent, already
resolved from the files' own embedded art or providers) instead of a
``thumb_url`` download.

Re-tag is the projection writer for tags (docs/library-v2-data-flow.md): the
one place a library file's tags are written from the catalogue. Jobs hand it
files through ``write_approved`` (an approved finding) or
``RepairWorker.request_projection`` (a live run); the few writers left
outside it are listed in that doc under "Existing migration boundary". It
never repairs the catalogue itself: a wrong value is a healer's to fix, then
Re-tag writes it.
"""

from __future__ import annotations

import json
from contextlib import closing
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from core.library2.sql_util import pick
from utils.logging_config import get_logger

logger = get_logger("library2.retag")

# Caps a single PREVIEW request (an artist page fits comfortably); the write
# path processes any number of tracks in MAX_TRACKS-sized query batches.
MAX_TRACKS = 500

# "argument not supplied" — distinct from a supplied NULL image_url.
_UNSET = object()
RETAG_SOURCES = ('auto', 'spotify', 'itunes', 'deezer', 'musicbrainz', 'tidal', 'qobuz', 'discogs', 'bandcamp')


def retag_options(options=None) -> Dict[str, Any]:
    """Shared preview/job/write policy; legacy dry_run=False is explicit opt-in."""
    raw = dict(options or {})
    result = {
        'depth': raw.get('depth', raw.get('enrichment_depth', 'light')),
        'mode': raw.get('mode', 'overwrite'),
        'cover_art': raw.get('cover_art', 'fill_missing'),
        'lyrics': raw.get('lyrics', 'skip'),
        'source': raw.get('source', 'auto') or 'auto',
        'auto_apply': raw.get('auto_apply', raw.get('dry_run') is False) is True,
        # which differences the tag scan files as something to fix
        # (validation.quiet_differences)
        'flag_genre_differences': raw.get('flag_genre_differences') is True,
        'flag_year_differences': raw.get('flag_year_differences') is True,
    }
    if raw.get('dry_run') is True:
        result['auto_apply'] = False
    result['dry_run'] = not result['auto_apply']
    for key, choices in {'depth': ('light', 'full'), 'mode': ('overwrite', 'fill_missing'),
                         'cover_art': ('replace', 'fill_missing', 'skip'), 'lyrics': ('fetch', 'skip'),
                         'source': RETAG_SOURCES}.items():
        if result[key] not in choices:
            raise ValueError(f'Invalid retag {key}: {result[key]}')
    if 'fields' in raw:
        if not isinstance(raw['fields'], (list, tuple, set)):
            raise ValueError('Retag fields must be a list')
        result['fields'] = list(raw['fields'])
    if raw.get('approved') is True:
        # a finding the user approved: its ReplayGain goes over the file's
        # own. the #800 guard holds here too: a finding shows only what
        # ``stored_differences`` calls a change, never a placeholder over a
        # real file value, so the write may not do more than that
        result['approved'] = True
    if raw.get('exact_genres') is True:
        # the album's one genre decision (#3217): a file with more genres than
        # the library gets the library's too
        result['exact_genres'] = True
    if raw.get('clear'):
        # identity tags the catalogue holds no value for any more: an approved
        # finding takes them out of the file (MBID Mismatch)
        result['clear'] = [str(tag) for tag in raw['clear']]
    return result


_POLICY_DATA_KEYS = {
    'title': 'title', 'artist': 'track_artist', 'album_artist': 'artist_name',
    'album': 'album_title', 'year': 'year', 'genre': 'genres',
    'track_number': 'track_number', 'disc_number': 'disc_number',
    'total_tracks': 'track_count', 'total_discs': 'total_discs',
    'bpm': 'bpm', 'style': 'style', 'mood': 'mood', 'copyright': 'copyright',
    'isrc': 'isrc', 'lyrics': 'lyrics', 'artists': 'artists_list',
    'original_date': 'original_date',
}


#: a scan check -> the tag field (or cover) a fix for it writes
_CHECK_FIELDS = {
    'title': 'title', 'artist': 'artist', 'album': 'album', 'albumartist': 'album_artist',
    'year': 'year', 'genre': 'genre', 'track_number': 'track_number', 'disc_number': 'disc_number',
    'total_tracks': 'total_tracks', 'total_discs': 'total_discs',
    'cover': 'cover_art', 'artwork_sidecar': 'cover_art', 'artwork_database': 'cover_art',
}


def scan_finding_parts(details: Dict[str, Any]) -> Dict[str, list]:
    """A scan-made finding's fields, split by what a fix would do to the file.

    ``fill``: blank in the file, so writing it loses nothing. ``replace``:
    the file holds a value and the library holds another, so writing it
    throws the file's away. Both as tag field names (``album_artist``,
    ``cover_art``).
    """
    checks = (details.get('validation') or {}).get('checks') or {}
    parts = {'fill': set(), 'replace': set()}
    for key, state in checks.items():
        field = _CHECK_FIELDS.get(key)
        if field and state == 'missing':
            parts['fill'].add(field)
        elif field and state == 'mismatch':
            parts['replace'].add(field)
    parts['replace'] -= parts['fill']
    return {name: sorted(fields) for name, fields in parts.items()}


def quiet_fields(details: Dict[str, Any]) -> set:
    """The tag fields this finding saw differ and the settings leave alone
    ('differs': Flag Year / Genre Differences off), as tag field names."""
    checks = (details.get('validation') or {}).get('checks') or {}
    return {_CHECK_FIELDS[k] for k, v in checks.items() if v == 'differs' and k in _CHECK_FIELDS}


def without_quiet(details: Dict[str, Any]) -> List[Dict[str, Any]]:
    """the changed rows of a finding's ``diff`` a fix would write: a genre or
    year the settings leave alone is not among them (#2476, #3215)"""
    quiet = quiet_fields(details)
    return [d for d in details.get('diff') or () if d.get('changed')
            and ('artist' if d.get('file_key') == 'artists' else d.get('file_key')) not in quiet]


def stored_diff_options(details: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The write a job-filed finding (one with a stored ``diff``) is allowed
    when that diff holds a difference the settings leave alone (#2476): the
    rows it showed, minus those. None when nothing in it is quiet, so the
    finding writes as it always did."""
    quiet = quiet_fields(details)
    rows = [d for d in details.get('diff') or () if d.get('changed')]
    keys = {'artist' if d.get('file_key') == 'artists' else d.get('file_key') for d in rows}
    if not quiet or not keys & quiet:
        return None
    return retag_options({'fields': sorted(k for k in keys - quiet if k),
                          'cover_art': 'fill_missing', 'lyrics': 'skip'})


def scan_finding_options(details: Dict[str, Any], *, fill_only: bool = False) -> Optional[Dict[str, Any]]:
    """The write a scan-made finding is allowed: the fields it flagged.

    ``fill_only`` is what a bulk run gets: only the tags that are blank in
    the file, and never over a value that is there (``mode: fill_missing``
    holds that even if the file changed since the scan).

    A finding the tag scan files has no options of its own, and applying it
    took the Write Tags path: every core tag rewritten from the library and
    the embedded cover replaced, for a finding that said "total_discs:
    missing". On one library that was 182k files, 57k genres and 13k artist
    credits nobody had been shown. It writes what it reported and fills a
    cover only where there is none. None when the finding flagged nothing.
    """
    validation = details.get('validation') or {}
    if fill_only:
        if not validation:
            return None
        return retag_options({'fields': scan_finding_parts(details)['fill'], 'mode': 'fill_missing',
                              'cover_art': 'fill_missing', 'lyrics': 'skip'})
    flagged = set(details.get('required_fields') or ())
    flagged.update(k for k, v in (validation.get('checks') or {}).items() if v in ('missing', 'mismatch'))
    # a difference the settings say to leave alone is not written, however it
    # got onto the list of what this finding once needed
    flagged -= {k for k, v in (validation.get('checks') or {}).items() if v == 'differs'}
    if not validation and not flagged:
        return None
    # nothing flagged any more: an empty list writes nothing, where None
    # would mean "every field"
    fields = sorted({_CHECK_FIELDS[k] for k in flagged if k in _CHECK_FIELDS})
    return retag_options({'fields': fields, 'cover_art': 'fill_missing', 'lyrics': 'skip'})


def _policy_diff(file_tags, db_data, options):
    from core.metadata.musicbrainz_tags import RELEASE_GROUP_TAG, RELEASE_ID_TAG
    from core.tag_writer import build_tag_diff
    selected = options.get('fields')
    diff = build_tag_diff(file_tags, db_data, keep_version_titles=True)
    for item in diff:
        key = item['file_key']
        # the ARTISTS list belongs to the artist field
        chosen = 'artist' if key == 'artists' else key
        if key == RELEASE_GROUP_TAG and selected is not None and key not in selected:
            chosen = RELEASE_ID_TAG   # and a release's group to the release
        if selected is not None and chosen not in selected and _POLICY_DATA_KEYS.get(chosen) not in selected:
            item['changed'] = False
        elif key == 'cover_art':
            item['changed'] = (options['cover_art'] != 'skip' and bool(db_data.get('thumb_url'))
                               and (options['cover_art'] == 'replace' or not file_tags.get('has_cover_art')))
        elif key == 'lyrics' and options['lyrics'] == 'skip':
            item['changed'] = False
        elif options['mode'] == 'fill_missing' and not _nothing_there(key, item.get('file_value')):
            # whose release it is, on its source's word: not written over the
            # file in this mode, and not passed over either (refiled_options)
            item['refiled'] = bool(item['changed'] and key == 'album_artist'
                                   and db_data.get('album_artist_vouched'))
            item['changed'] = False
    rows = {item['file_key']: item for item in diff}
    group, release = rows.get(RELEASE_GROUP_TAG), rows.get(RELEASE_ID_TAG)
    if (group and release and not release['changed'] and release['file_value']
            and release['file_value'].lower() != release['db_value'].lower()):
        # the file keeps its other release: the library's group isn't that one's
        group['changed'] = False
    return diff


def refiled_options(options: Dict[str, Any], entry: Dict[str, Any]) -> Dict[str, Any]:
    """the write a finding offers that also shows an album artist "fill
    missing" left alone: the fields it showed, over what the file has"""
    keys = {'artist' if d['file_key'] == 'artists' else d['file_key']
            for d in [*entry['diff'], *entry['refiled']]}
    return {**options, 'mode': 'overwrite', 'fields': sorted(keys)}


def _nothing_there(key, value) -> bool:
    """the file has no value to keep. a bpm of 0.0 (or 9999) is none (#2954)"""
    if key == 'bpm':
        from core.library2.tag_cache import plausible_bpm
        return plausible_bpm(value) is None
    return value in ('', None, '0')


def _lyrics_for_row(row):
    """Reuse LRClib's lookup/cache, without its unchecked embedding side effect."""
    from core.lyrics_client import lyrics_client
    data = row['db_data']
    # Existing sidecars are user content; reuse them before looking remotely.
    for file in [{'path': row.get('file_path')}, *(row.get('sibling_files') or [])]:
        from core.library2.paths import resolve_lib2_path
        path = resolve_lib2_path(file.get('path')) if file.get('path') else None
        if path:
            for suffix in ('.lrc', '.txt'):
                sidecar = os.path.splitext(path)[0] + suffix
                if os.path.isfile(sidecar):
                    with open(sidecar, encoding='utf-8') as handle:
                        text = handle.read().strip()
                    if text:
                        return text
    lookup = row.get('provider_lookup') or data
    duration = int(lookup['duration'] / 1000) if lookup.get('duration') else None
    lyrics = lyrics_client._fetch_remote_lyrics(lookup.get('title') or '',
                lookup.get('artist_name') or '', lookup.get('album_title'), duration)
    return (getattr(lyrics, 'synced_lyrics', None) or getattr(lyrics, 'plain_lyrics', None)) if lyrics else data.get('lyrics')


class FileOwnershipChanged(ValueError):
    """the reviewed file belongs to another track (or library) now"""


def repair_field_protection(database, file_path, fields, *, track_id=None, file_id=None,
                            follows_file_tags=False):
    """Revalidate file ownership and manual fields immediately before a repair.

    ``follows_file_tags``: the caller writes the file and then has the Library
    take the file's tags again (tags_to_library.apply). A value the Library
    took from a file tag is then not something to protect: it follows the file
    it came from (#2084). An edit typed in by hand still is.
    """
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
    from core.library2.paths import resolve_lib2_path
    keys = hand_tagged_path_keys(database)
    if is_hand_tagged_path(file_path, keys) or is_hand_tagged_path(resolve_lib2_path(file_path), keys):
        return {}
    if track_id is not None:
        # another file of the album is hand-tagged: the album is the user's
        # (3.6.1's album lock), so a finding filed earlier writes nothing
        from core.library2.validation import album_is_hand_tagged
        with closing(database._get_connection()) as conn:
            if album_is_hand_tagged(conn, int(track_id)):
                return {}
    if track_id is None:
        return dict(fields)
    from core.library2.track_files import writable_file_rows
    from core.library2.metadata_overrides import get_field_overrides
    with closing(database._get_connection()) as conn:
        files = writable_file_rows(conn, int(track_id))
        target = resolve_lib2_path(file_path) or file_path
        if not any((file_id is None or f['id'] == file_id) and
                   (f['path'] == file_path or resolve_lib2_path(f['path']) == target) for f in files):
            raise FileOwnershipChanged('Reviewed file no longer belongs to this track/library')
        rows = _track_rows(conn, [int(track_id)])
        if not rows:
            raise ValueError('Track no longer exists')
        row = rows[0]
        data = _db_data_for_row(conn, row)
        protected = set()
        for entity, entity_id, mapping in (
            ('track', track_id, {'track_number': 'track_number', 'disc_number': 'disc_number', 'bpm': 'bpm', 'title': 'title'}),
            ('release_group', row['album_id'], {'title': 'album', 'year': 'year', 'release_date': 'year', 'genres': 'genre'}),
            ('artist', row['album_artist_id'], {'name': 'albumartist'}),
            ('release_edition', data.get('edition_id'), {'title': 'album', 'release_date': 'year'}),
        ):
            if entity_id:
                overrides = get_field_overrides(conn, entity_type=entity, entity_id=int(entity_id))
                if follows_file_tags:
                    from core.library2.tags_to_library import FILE_TAGS_REASON
                    overrides = {k: v for k, v in overrides.items()
                                 if (getattr(v, 'reason', None) or '') != FILE_TAGS_REASON}
                protected.update(mapping[k] for k in overrides if k in mapping)
        # Number/identity repairs cannot replace a pinned edition's reference.
        album = conn.execute('SELECT canonical_locked FROM lib2_albums WHERE id=?', (row['album_id'],)).fetchone()
        if album and album[0]:
            protected.add('musicbrainz_albumid')
        if 'track_number' in protected:
            protected.add('total_tracks')
        if 'disc_number' in protected:
            protected.add('total_discs')
        return {k: v for k, v in fields.items() if k not in protected}


def _track_rows(conn, track_ids: List[int]) -> List[Any]:
    """Track+album metadata rows for the given ids (single query batch).

    The file path comes from a correlated subquery picking the PRIMARY file
    (ADR-03) — a bare-column GROUP BY would let SQLite pick an arbitrary
    file when a track has several.
    """
    from core.library2.sql_util import owner_clause
    from core.library2.track_files import primary_order

    if not track_ids:
        return []
    # the file IN THE LIBRARY BEING WORKED ON (#1199): the primary election is
    # per track across every library, and a retag started in one must not
    # write into another library's copy
    owner = owner_clause(column="tf.owner_profile_id")
    batch = track_ids[:MAX_TRACKS]
    marks = ",".join("?" for _ in batch)
    return conn.execute(
        f"""SELECT t.id, t.title, t.duration, t.track_number, t.disc_number,
                   t.spotify_id, t.musicbrainz_id, t.album_id, t.bpm, t.isrc, t.style, t.mood, t.copyright, t.genius_lyrics, t.external_ids,
                   t.track_artist AS own_artist, t.original_release_date AS track_original_date,
                   al.title AS album_title, al.album_type, al.year, al.release_date, al.genres,
                   al.original_release_date AS album_original_date,
                   al.expected_track_count, al.track_count,
                   al.image_url AS album_image_url,
                   al.primary_artist_id AS album_artist_id,
                   ar.name AS album_artist_name, ar.genres AS album_artist_genres,
                   (SELECT tf.id FROM lib2_track_files tf
                     WHERE tf.track_id = t.id AND tf.path IS NOT NULL AND tf.path <> ''
                       AND COALESCE(tf.file_state,'active')
                           NOT IN ('missing_confirmed','deleted'){owner}
                     ORDER BY {primary_order('tf')} LIMIT 1) AS file_id,
                   (SELECT tf.path FROM lib2_track_files tf
                     WHERE tf.track_id = t.id AND tf.path IS NOT NULL AND tf.path <> ''
                       AND COALESCE(tf.file_state,'active')
                           NOT IN ('missing_confirmed','deleted'){owner}
                     ORDER BY {primary_order('tf')} LIMIT 1) AS file_path
            FROM lib2_tracks t
            JOIN lib2_albums al ON al.id = t.album_id
            LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
           WHERE t.id IN ({marks})
           ORDER BY al.id, COALESCE(t.disc_number,1), t.track_number, t.id""",
        batch,
    ).fetchall()


def album_track_ids(conn, album_id: int) -> List[int]:
    return [r["id"] for r in conn.execute(
        "SELECT id FROM lib2_tracks WHERE album_id=? ORDER BY COALESCE(disc_number,1), track_number, id",
        (album_id,))]


def artist_track_ids(conn, artist_id: int) -> List[int]:
    from core.library2.artist_aliases import artist_track_scope_ids

    return artist_track_scope_ids(conn, artist_id)


def _genres_list(raw: Any) -> List[str]:
    try:
        val = json.loads(raw) if isinstance(raw, str) else (raw or [])
        return [str(g) for g in val if str(g)] if isinstance(val, list) else []
    except (ValueError, TypeError):
        return []


def _once(seen: Optional[Dict[Any, Any]], read, conn, *about) -> Any:
    """``read(conn, *about)``, asked once for all rows of one batch. ``seen``
    is the batch's own and goes with it; None asks every time"""
    if seen is None:
        return read(conn, *about)
    key = (read, *about)
    if key not in seen:
        seen[key] = read(conn, *about)
    return seen[key]


def _row_of(conn, table: str, row_id: Any) -> Any:
    return conn.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()


def _overrides_of(conn, entity_type: str, entity_id: Any) -> Dict[str, Any]:
    from core.library2.metadata_overrides import get_field_overrides
    return get_field_overrides(conn, entity_type=entity_type, entity_id=int(entity_id))


def _credited_artists(conn, track_id: int, seen: Optional[Dict[Any, Any]] = None) -> List[str]:
    rows = conn.execute(
        """SELECT ar.id, ar.name FROM lib2_track_artists ta
           JOIN lib2_artists ar ON ar.id = ta.artist_id
          WHERE ta.track_id=? ORDER BY ta.position""", (track_id,)).fetchall()
    # ARCH-04: a corrected artist name is an override on the artist, and the
    # tags have to carry the same effective value the page shows — otherwise
    # retag keeps proposing (and writing back) the old ARTIST credit.
    from core.library2.metadata_overrides import effective_artist_names

    names = _once(seen, effective_artist_names, conn, tuple(r["id"] for r in rows))
    # one credit per artist, spelling aside: a track credited to "Chamber
    # Orchestra of London" and to a second row "The Chamber Orchestra Of
    # London" wrote both into ARTIST, and every scan filed the file for the
    # duplicate (#2217)
    from core.text.normalize import dedupe_credit_names
    return dedupe_credit_names(n for n in (names.get(int(r["id"]), r["name"]) for r in rows) if n)


def _album_cover_source(
    conn, album_id: int, image_url: Any = _UNSET,
) -> Optional[str]:
    """A usable album-cover URL, or None — the user's manual override first,
    then the album's stored provider ``image_url`` (Guide §2.1 order).

    A *presence* signal only: ``_album_cover_data`` owns the actual resolution.
    Deliberately DB-only — ``artwork._provider_art_url`` would issue a live
    provider lookup, and this runs once per track of a preview.

    ``image_url`` may be passed in when the caller already selected it, so a
    500-track preview does not re-query one row per track.
    """
    from core.library2.artwork import manual_art_override_url

    override = manual_art_override_url(conn, "album", int(album_id))
    if override:
        return override
    if image_url is _UNSET:
        row = conn.execute(
            "SELECT image_url FROM lib2_albums WHERE id=?", (int(album_id),)
        ).fetchone()
        image_url = row["image_url"] if row else None
    return str(image_url).strip() or None if image_url else None


#: ``db_data`` key -> (override entity, override field). lib2 keeps a per-field
#: user override layer and EVERY read path projects it — the Library page shows
#: ``effective["title"]``, not ``lib2_tracks.title``. Re-tag read the base row
#: instead, so a title someone had corrected by hand was overwritten in the file
#: with the value the page no longer showed. Hand beats provider, here too.
_OVERRIDE_FIELDS = {
    "title": ("track", "title"),
    "track_number": ("track", "track_number"),
    "disc_number": ("track", "disc_number"),
    "bpm": ("track", "bpm"),
    "style": ("track", "style"),
    "mood": ("track", "mood"),
    "album_title": ("release_group", "title"),
    "year": ("release_group", "year"),
    "release_date": ("release_group", "release_date"),
    "genres": ("release_group", "genres"),
}


def _apply_overrides(conn, row: Any, data: Dict[str, Any],
                     seen: Optional[Dict[Any, Any]] = None) -> Dict[str, str]:
    """Overlay this track's and album's hand-set values onto ``data``.

    Returns ``{db_data_key: the value the catalogue would have written}`` for
    every field a person overrode — the diff CARRIES the provider's suggestion
    rather than dropping it, because "keep mine" and "take the new one" is the
    user's call to make per field, not ours to make once for everyone.
    """
    manual: Dict[str, str] = {}
    by_entity = {}
    for entity_type, entity_id in (("track", row["id"]),
                                   ("release_group", row["album_id"])):
        if entity_id:
            try:
                by_entity[entity_type] = _once(seen, _overrides_of, conn, entity_type, entity_id)
            except Exception:  # noqa: BLE001 - a missing override table is not an error
                by_entity[entity_type] = {}
    for data_key, (entity_type, field_name) in _OVERRIDE_FIELDS.items():
        override = (by_entity.get(entity_type) or {}).get(field_name)
        if override is None:
            continue
        if data_key == "title":
            # hand-set, even when it equals the catalogue: re-tag's version
            # word guard never holds a title the user chose (#2549)
            data["_title_hand_set"] = True
        catalogue_value = data.get(data_key)
        value = override.value
        if data_key == "genres":
            value = _genres_list(value)
        if value == catalogue_value:
            continue
        # Stored RAW, not str(): `track_number` reaches the tag writer as an
        # int, and round-tripping the displaced value through str() would hand
        # it '1' if the user later releases the field. `_annotate_manual`
        # stringifies for display, which is the only place a string is wanted.
        manual[data_key] = catalogue_value
        data[data_key] = value
    return manual


def _performers(artists: List[str], album_artist: Any, own_artist: Any,
                source_album_artist: Any = None) -> List[str]:
    """the credits that belong in the ARTIST tag.

    the upgrade import credits every track to its album artist as well as to
    whoever the track's own artist names. on an album filed under someone
    else (a soundtrack folder, a compilation, a guest's song on a mixtape)
    that put the album artist in front of the performer: "Official
    Soundtrack; Michael Giacchino" over a file that said "Michael Giacchino".
    the track's own artist says who performs it, so an album artist it does
    not name stays out of the tag."""
    if len(artists) < 2 or not album_artist or not own_artist:
        return artists
    try:
        from core.tag_writer import _artist_name_set
        # Membership comes from the catalogue's source credit; a manual
        # display-name override must not turn the album performer into an
        # unrelated curator and remove them from ARTIST/ARTISTS.
        if source_album_artist and _artist_name_set(source_album_artist) & _artist_name_set(own_artist):
            return artists
        album_names = _artist_name_set(album_artist)
        if not album_names or album_names & _artist_name_set(own_artist):
            return artists
        kept = [a for a in artists if not (_artist_name_set(a) & album_names)]
        return kept or artists
    except Exception:  # noqa: BLE001 - the full credit list is the fallback
        return artists


def _artist_joiner() -> str:
    """the user's artist separator, as the download path writes it. the tag
    was always joined with "; ", whatever the setting said."""
    try:
        from core.metadata.common import get_config_manager
        joiner = get_config_manager().get("metadata_enhancement.tags.artist_separator", ", ")
        return joiner if isinstance(joiner, str) and joiner.strip() else ", "
    except Exception:  # noqa: BLE001
        return ", "


def _date_only(value: Any) -> Any:
    """a release date without a time of day. itunes dates come as
    2019-02-22T08:00:00Z and were written into the tag like that."""
    text = str(value or "").strip()
    match = re.match(r"^(\d{4}-\d{2}-\d{2})[T ]", text)
    return match.group(1) if match else value


def _db_data_for_row(conn, row: Any, seen: Optional[Dict[Any, Any]] = None) -> Dict[str, Any]:
    """Shape a lib2 track row into the ``db_data`` dict core/tag_writer reads.

    ``seen``: what the rows of one batch share (their album, its artist, its
    edition), read once for all of them (``_once``)."""
    artists = _credited_artists(conn, row["id"], seen)
    # ARCH-04: the ALBUMARTIST tag comes from the same effective projection.
    from core.library2.metadata_overrides import effective_artist_name
    from core.library2.release_credit import vouched

    album_artist_name = _once(
        seen, effective_artist_name, conn, row["album_artist_id"], row["album_artist_name"])
    own_artist = row["own_artist"] if "own_artist" in row.keys() else None
    artists = _performers(artists, album_artist_name, own_artist, row['album_artist_name'])
    if artists:
        # a guest the library has no artist for is still on the song: without
        # this Re-tag proposed taking them out of a correct file (#2959)
        from core.library2.provider_credits import guests_not_in_library
        from core.text.normalize import dedupe_credit_names
        artists = dedupe_credit_names(
            artists + guests_not_in_library(conn, row["id"], (own_artist, row["title"]), artists))
    track_artist = _artist_joiner().join(artists) if artists else (album_artist_name or "")
    data: Dict[str, Any] = {
        "title": row["title"],
        "artist_name": album_artist_name or (artists[0] if artists else None),
        "album_artist_vouched": _once(seen, vouched, conn, row["album_id"], row["album_artist_name"]),
        "track_artist": track_artist or None,
        "album_title": row["album_title"],
        "year": row["year"],
        "release_date": _date_only(row["release_date"]),
        "genres": _genres_list(row["genres"]),
        "track_number": row["track_number"],
        "disc_number": row["disc_number"],
        "bpm": row["bpm"],
        "style": row["style"],
        "mood": row["mood"],
        "copyright": row["copyright"],
        "lyrics": row["genius_lyrics"],
        "isrc": row["isrc"],
        "track_count": row["expected_track_count"] or row["track_count"],
    }
    keys = row.keys()
    # a song's own first release; the album's, unless the album is a
    # compilation: its first release is no song's (#2053)
    original = ((row["track_original_date"] if "track_original_date" in keys else None)
                or (row["album_original_date"] if "album_original_date" in keys
                    and str(row["album_type"] or "").lower() != "compilation" else None))
    if original:
        # #2053: when the song (on a compilation) or the release first came
        # out, the ORIGINALDATE tag, as the import writes it when enabled
        from core.metadata.common import get_config_manager
        if get_config_manager().get("musicbrainz.tags.original_date", True) is not False:
            data["original_date"] = _date_only(original)
    from core.library2.validation import edition_reference
    edition_reference(conn, row['id'], data)
    # Explicit user overrides still win over the edition's catalogue values.
    manual = {}
    if data.get('edition_id'):
        overrides = _once(seen, _overrides_of, conn, 'release_edition', data['edition_id'])
        for key, field in [('album_title', 'title'), ('release_date', 'release_date')]:
            if field in overrides and overrides[field].value != data.get(key):
                manual[key] = data.get(key)
                data[key] = overrides[field].value
    overridden = _apply_overrides(conn, row, data, seen)
    manual.update(overridden)
    if "year" in overridden and data.get("release_date"):
        # a hand-set year beats the provider's date: the diff and the writer
        # read release_date first, so it wrote '1999-05-01' over the user's
        # 2001. the date stays when its year agrees, as reorganize does
        # (review 5 R5-F-3)
        from core.library2.release_dates import album_release_date
        adjusted = album_release_date(data["release_date"], data["year"]) or None
        if adjusted != data["release_date"]:
            # releasing the year hands the provider's date back with it
            data["_release_date_before_year"] = data["release_date"]
            data["release_date"] = adjusted
    if not data["genres"] and _genres_list(row["album_artist_genres"]):
        # The import's order (artist genres, then album, core/metadata/source.py):
        # an album with none fills an EMPTY tag from its artist (build_tag_diff).
        # all of them: the one Max genres cut comes after roll-up (#2373)
        data.update(genres=_genres_list(row["album_artist_genres"]), genres_from_artist=True)
    if data.get("genres") and "genres" not in manual:
        # #1057: the strict whitelist applies at the tag write too, so Write
        # Tags cleans genres stored before it was on (media-server genres, the
        # artist fallback). 3.6.1 filtered here; v2 wrote them unfiltered.
        # strict off is a no-op; a genre the user set by hand is theirs
        from core.genre_filter import filter_genres
        from core.genre_tree import max_genres
        from core.metadata.common import get_config_manager
        cfg = get_config_manager()
        # roll-up, then the one Max genres (#2373), before Holiday below
        data["genres"] = filter_genres(
            list(data["genres"]),
            cfg,
            artist_names=[data.get("artist_name"), data.get("track_artist")],
        )[:max_genres(cfg)]
    # #2332: the "Holiday" genre (setting on, holiday music): a retag keeps it
    from core.holiday_music import tag_genres
    holiday = tag_genres(data.get("genres") or [], {
        "title": data.get("title"), "album": data.get("album_title"),
        "artist": data.get("artist_name")}, borrowed=bool(data.get("genres_from_artist")))
    if holiday != (data.get("genres") or []):
        data["genres"] = holiday
    data["_manual_fields"] = manual
    # ``build_tag_diff`` renders its Cover Art row from ``thumb_url``. Without
    # it the preview claimed "Cover Art: None → None, unchanged" for every lib2
    # track, so a file with no embedded art still reported "Tags match" while
    # the gap column said the cover was missing (T-04). Any usable album cover
    # counts here — the cached artwork file OR the provider image_url that
    # ``_album_cover_data`` can still materialize.
    cover_source = _once(seen, _album_cover_source, conn, row["album_id"], row["album_image_url"])
    if cover_source:
        data["thumb_url"] = cover_source
    if len(artists) > 1:
        data["artists_list"] = artists
    if row["spotify_id"]:
        data["spotify_track_id"] = row["spotify_id"]
    if row["musicbrainz_id"]:
        data["musicbrainz_recording_id"] = row["musicbrainz_id"]
    from core.library2.native_enrich import _stored_source_ids
    known = {}
    album_row = _once(seen, _row_of, conn, 'lib2_albums', row['album_id'])
    if album_row is not None and 'musicbrainz_release_group_id' in album_row.keys():
        # one for all the album's editions (#2979)
        data['musicbrainz_release_group_id'] = album_row['musicbrainz_release_group_id'] or None
    if data.get('edition_id'):
        album_row = _once(seen, _row_of, conn, 'lib2_release_editions', data['edition_id'])
    artist_row = _once(seen, _row_of, conn, 'lib2_artists', row['album_artist_id'])
    # the *_ARTIST_ID tags sit beside ARTIST: the album artist's ids only when
    # the track credits them. a soundtrack's cast id beside Donny Osmond told
    # every reader the cast was him (#2762)
    artist_kind = 'artist'
    track_credit = data.get('track_artist')
    if artist_row is not None and track_credit:
        from core.library2.artist_id_names import id_names_fit_credits
        if not id_names_fit_credits([artist_row['name']],
                                    [track_credit] + list(data.get('artists_list') or [])):
            # kept as the album artist's (the refresh below reads them), never
            # written as the track artist's id tag
            artist_kind = 'album_artist'
    for kind, entity in [('track', row), ('album', album_row), (artist_kind, artist_row)]:
        if entity is not None:
            for source, value in _stored_source_ids(entity).items():
                known.setdefault(source, {})[kind] = value
    data['known_source_ids'] = known
    if (known.get('musicbrainz') or {}).get('album'):
        data['musicbrainz_release_id'] = known['musicbrainz']['album']
    return data


def track_contexts(conn, track_ids: List[int], *, lyrics: bool = True) -> List[Dict[str, Any]]:
    """Materialize all DB metadata needed by preview/write before file I/O.

    The provider lookup context only serves the lyrics search; skip it when
    lyrics are not fetched.
    """
    contexts: List[Dict[str, Any]] = []
    from core.library2.track_files import writable_file_rows
    from core.library2.metadata_context import track_metadata_contexts
    for start in range(0, len(track_ids), MAX_TRACKS):
        batch = track_ids[start:start + MAX_TRACKS]
        lookup = track_metadata_contexts(conn, batch, purpose='provider_lookup') if lyrics else {}
        seen: Dict[Any, Any] = {}
        for row in _track_rows(conn, batch):
            context = dict(row)
            context["db_data"] = _db_data_for_row(conn, row, seen)
            context['provider_lookup'] = lookup.get(row['id'])
            # dd28-38: a track may legitimately own several files (FLAC + MP3).
            # The preview stays primary-centric — one diff per track is what
            # the user reads — but the write has to reach all of them, or
            # "Write Tags" quietly leaves the secondary file behind.
            context["sibling_files"] = [
                {"id": f["id"], "path": f["path"]}
                for f in writable_file_rows(conn, row["id"])
                if f["id"] != row["file_id"]
            ]
            contexts.append(context)
    return contexts


#: ``db_data`` key -> the ``file_key`` ``build_tag_diff`` labels it with, for
#: the fields a person can override. Only these can carry a conflict.
_MANUAL_DIFF_KEYS = {
    "title": "title",
    "album_title": "album",
    "year": "year",
    "genres": "genre",
    "track_number": "track_number",
    "disc_number": "disc_number",
    "bpm": "bpm",
    "style": "style",
    "mood": "mood",
}


def _annotate_manual(diff: List[Dict[str, Any]],
                     manual_fields: Dict[str, str]) -> List[Dict[str, Any]]:
    """Mark the rows a user override is driving, and carry what it displaced.

    Deliberately here and not in ``core/tag_writer.build_tag_diff``: that
    function is shared with the legacy import path, and the override layer is a
    Library-v2 concern. ``manual`` is always present — the UI branches on it,
    and an absent key reads as undefined, which would render the conflict
    control on every row.
    """
    by_file_key = {
        _MANUAL_DIFF_KEYS[data_key]: (data_key, displaced)
        for data_key, displaced in manual_fields.items()
        if data_key in _MANUAL_DIFF_KEYS
    }
    for row in diff:
        row["manual"] = row.get("file_key") in by_file_key
        if row["manual"]:
            data_key, displaced = by_file_key[row["file_key"]]
            # `field` is a display label and `file_key` is the tag name;
            # `overwrite_manual` looks up neither. Carrying the db_data key
            # means the UI does not need its own copy of that mapping — one
            # that could drift and make a release silently miss.
            row["manual_key"] = data_key
            # What the catalogue would have written. The user settles it per
            # field; without this value there is nothing to settle it against.
            row["provider_value"] = (
                ", ".join(str(v) for v in displaced)
                if isinstance(displaced, list)
                else ("" if displaced is None else str(displaced))
            )
    return diff


def tag_preview(contexts: List[Dict[str, Any]], *, on_observation=None, options=None,
                hand_tagged_keys=None, file_is_the_track: bool = False) -> List[Dict[str, Any]]:
    """Per-track diff of file tags vs a materialized lib2 snapshot. Never raises.

    ``file_is_the_track``: the user said this file is this track (a slot
    move), so its title is written even over a version word (#2549 keeps
    those on a plain re-tag)."""
    from core.library2.paths import resolve_lib2_path
    from core.tag_writer import build_tag_diff, read_file_tags
    from core.repair_jobs.base import is_hand_tagged_path

    out: List[Dict[str, Any]] = []
    for row in contexts:
        row = {**row, 'db_data': dict(row['db_data'])}
        if file_is_the_track:
            row['db_data']['_title_hand_set'] = True
        policy = retag_options(options) if options is not None else None
        entry: Dict[str, Any] = {
            "track_id": row["id"],
            **pick(row, "title", "track_number", "album_id", "album_title", "album_type",
                   "file_path"),
        }
        entry.update({key: row['db_data'].get(key) for key in ('title', 'track_number', 'album_title')})
        if hand_tagged_keys:
            files = [{'id': row['file_id'], 'path': row['file_path']}, *row.get('sibling_files', [])]
            files = [f for f in files if not is_hand_tagged_path(f['path'], hand_tagged_keys)
                     and not is_hand_tagged_path(resolve_lib2_path(f['path']), hand_tagged_keys)]
            if not files:
                entry.update(protected=True, has_changes=False, diff=[])
                out.append(entry)
                continue
            row.update(file_id=files[0]['id'], file_path=files[0]['path'], sibling_files=files[1:])
            entry['file_path'] = row['file_path']
        if not row["file_path"]:
            entry.update(error="No file", has_changes=False, diff=[])
            out.append(entry)
            continue
        # Stored paths are the legacy/media-server view; resolve to this
        # process's filesystem before touching the file.
        abs_path = resolve_lib2_path(row["file_path"])
        if not abs_path:
            entry.update(error="File not found on disk", has_changes=False, diff=[])
            out.append(entry)
            continue
        try:
            file_tags = read_file_tags(abs_path)
            if on_observation:
                from core.metadata.art_apply import folder_has_cover_sidecar
                file_tags['cover_sidecar'] = folder_has_cover_sidecar(os.path.dirname(abs_path))
                on_observation(row['file_id'], file_tags)
                entry['validation'] = file_tags.get('_validation')
            if file_tags.get("error"):
                entry.update(error=file_tags["error"], has_changes=False, diff=[])
                out.append(entry)
                continue
            # AIFF is read (#1919) but not written: no change to offer
            from core.tag_writer import SUPPORTED_EXTENSIONS
            if os.path.splitext(abs_path)[1].lower() not in SUPPORTED_EXTENSIONS:
                entry.update(error=f"Unsupported format: {os.path.splitext(abs_path)[1].lower()}",
                             has_changes=False, diff=[])
                out.append(entry)
                continue
            # fill_missing never replaces a file's lyrics: no remote lookup then.
            if (policy and policy['lyrics'] == 'fetch' and ('fields' not in policy or 'lyrics' in policy['fields'])
                    and (policy['mode'] == 'overwrite' or not file_tags.get('lyrics') or row.get('sibling_files'))):
                row['db_data']['lyrics'] = _lyrics_for_row(row)
            diff = _annotate_manual(
                _policy_diff(file_tags, row['db_data'], policy) if policy
                else build_tag_diff(file_tags, row["db_data"], keep_version_titles=True),
                row["db_data"].get("_manual_fields") or {},
            )
            changed = [d for d in diff if d.get("changed")]
            refiled = [d for d in diff if d.get("refiled")]
            # what re-tag leaves alone on purpose, and why (#2549)
            kept = [d for d in diff if d.get("reason")]
            # The write reaches every sibling file (dd28-38), so the preview
            # must show what it would change there too, labelled by file.
            for sibling in row.get("sibling_files") or []:
                sibling_path = resolve_lib2_path(sibling["path"])
                sibling_tags = read_file_tags(sibling_path) if sibling_path else {}
                if sibling_tags.get("error") or not sibling_tags:
                    continue
                name = os.path.basename(sibling_path)
                changed += [
                    {**d, "field": f"{d['field']} ({name})", "file_id": sibling["id"]}
                    for d in _annotate_manual(_policy_diff(sibling_tags, row['db_data'], policy) if policy
                                              else build_tag_diff(sibling_tags, row["db_data"], keep_version_titles=True),
                                              row["db_data"].get("_manual_fields") or {})
                    if d.get("changed")]
            entry.update(
                diff=changed,
                refiled=refiled,
                kept=kept,
                has_changes=bool(changed),
                # Counted here so the bulk prompt can say "23 findings, 4 of
                # them hand-set" without the caller walking every diff row.
                has_manual_conflict=any(d.get("manual") for d in changed),
            )
            if policy:
                entry['retag_options'] = policy
                entry['lyrics_value'] = row['db_data'].get('lyrics') if policy['lyrics'] == 'fetch' else None
        except Exception as e:  # noqa: BLE001
            entry.update(error=str(e), has_changes=False, diff=[])
        out.append(entry)
    return out


def _album_cover_data(database, album_id: int) -> Optional[Tuple[bytes, str]]:
    """The album's cover as ``(bytes, mime)`` for embedding, or None.

    The cached artwork file is the fast path. It is frequently absent — a cold
    cache, an ``invalidate_artwork`` after a repair, or a "Refresh & Scan",
    which *deletes* exactly these files before rescanning. ``artwork_file`` only
    builds a path, so the old cache-only lookup returned None in all of those
    cases and no cover was ever embedded, even when the album carried a valid
    provider ``image_url`` (T-05).

    The fallback delegates to ``build_artwork``, the one resolver that honours
    Guide §2.1's order (manual override → embedded art → provider) and its own
    per-entity single-flight lock — no second download path here. It is only
    entered when a cover source actually exists, so a routine full-library
    retag over art-less albums still costs nothing.
    """
    from core.library2 import artwork as artwork_mod

    try:
        path = artwork_mod.artwork_file(database, "album", album_id)
        if path.exists():
            return path.read_bytes(), "image/jpeg"
    except Exception as e:  # noqa: BLE001
        logger.debug("album cover read failed (%s): %s", album_id, e)
        return None

    conn = database._get_connection()
    try:
        if not _album_cover_source(conn, album_id):
            return None
        from core.settings import config_manager

        built = artwork_mod.build_artwork(
            database, conn, config_manager, "album", int(album_id),
        )
    except Exception as e:  # noqa: BLE001 — a provider hiccup is not a write failure
        logger.debug("album cover build failed (%s): %s", album_id, e)
        return None
    finally:
        conn.close()
    if not built:
        return None
    try:
        with open(built, "rb") as handle:
            return handle.read(), "image/jpeg"
    except OSError as e:
        logger.debug("built album cover unreadable (%s): %s", album_id, e)
        return None


def _preferred_cover_data(database, album_id: int,
                          data: Dict[str, Any]) -> Optional[Tuple[bytes, str]]:
    """Re-tag's "replace" cover from the user's cover-art sources, or None.

    3.6.1's Library Re-tag asked ``metadata_enhancement.album_art_order``
    first, the same list the download embed uses, so changing those sources
    and re-tagging pulled fresh art from them. ``_album_cover_data`` hands
    back the cover the album already has (cache, then its files), which made
    "replace" re-embed the old cover. Same picker and minimum size as the
    download path. None, and the album's own cover is used, when no order is
    set, when the album has a cover picked by hand (that always wins), or
    when no source had one. Never raises.
    """
    try:
        from core.metadata.common import get_config_manager
        config_manager = get_config_manager()
        order = config_manager.get('metadata_enhancement.album_art_order')
        if not isinstance(order, (list, tuple)) or not order:
            return None
        from core.library2.artwork import manual_art_override_url
        with closing(database._get_connection()) as conn:
            if manual_art_override_url(conn, "album", int(album_id)):
                return None
        from core.metadata import artwork as metadata_artwork
        from core.metadata.art_lookup import select_preferred_art_url
        artist = data.get('artist_name') or ''
        album = data.get('album_title') or ''
        if not artist or not album:
            return None
        validate, fetched = metadata_artwork._min_size_art_validator(
            config_manager.get('metadata_enhancement.min_art_size', 1000))
        url = select_preferred_art_url(
            artist, album,
            {'artist': artist, 'album_artist': artist, 'album': album,
             'musicbrainz_release_id': data.get('musicbrainz_release_id')},
            order, validate=validate)
        if not url:
            return None
        image, mime = fetched.get(url) or metadata_artwork._fetch_art_bytes(url)
        if not image:
            return None
        return image, mime or "image/jpeg"
    except Exception as e:  # noqa: BLE001 - the album's own cover is the fallback
        logger.debug("preferred cover for album %s failed: %s", album_id, e)
        return None


def _persist_file_tags(database, file_id: int, file_tags: Dict[str, Any], config=None, source='retag') -> bool:
    """Persist one tag-cache result in a short transaction."""
    from core.library2.tag_cache import persist_tag_cache

    with closing(database._get_connection()) as conn:
        persisted = persist_tag_cache(conn, int(file_id), file_tags, config, source=source)
        conn.commit()
        from core.library2.validation import notify_changes
        notify_changes([file_id])
        return persisted


def _release_manual_fields(db_data: Dict[str, Any], track_id: Any,
                           released: Any) -> None:
    """Hand back the catalogue value for the fields the user released.

    ``released`` is either ``True`` (the bulk "apply everything, including the
    hand-set ones" choice) or an iterable of ``(track_id, db_data_key)`` pairs.
    Per-pair on purpose: settling the track title must not silently hand the
    album title over with it.
    """
    manual = db_data.get("_manual_fields") or {}
    if not manual or not released:
        return
    if released is True:
        keys = set(manual)
    else:
        keys = {
            field for tid, field in released
            if str(tid) == str(track_id) and field in manual
        }
    for key in keys:
        db_data[key] = manual[key]
    if "year" in keys and "_release_date_before_year" in db_data:
        db_data["release_date"] = db_data.pop("_release_date_before_year")


# the tags a library write may add beyond 3.6.1's core set, and the settings
# that let the download path write each one
_EXTRA_TAG_SETTINGS = {
    "style": ("audiodb.tags.style",),
    "mood": ("audiodb.tags.mood",),
    "isrc": ("musicbrainz.tags.isrc", "deezer.tags.isrc", "tidal.tags.isrc",
             "hifi.tags.isrc", "qobuz.tags.isrc"),
    "copyright": ("tidal.tags.copyright", "qobuz.tags.copyright", "hifi.tags.copyright"),
}


def _gate_extra_tags(data: Dict[str, Any], policy: Dict[str, Any], legacy: bool) -> Dict[str, Any]:
    """What a library write may put in a file beyond the core tags.

    Write Tags (and the retag a new album cover starts) wrote the catalogue's
    Genius plain-text lyrics over a file's synced lyrics, plus style, mood,
    copyright and ISRC with their tag settings off. 3.6.1's Write Tags wrote
    none of those. The plain write keeps to that; the Retag modal writes them
    only where their setting allows, and lyrics only when it fetched them.
    """
    data = dict(data)
    if legacy:
        for key in ("style", "mood", "copyright", "isrc", "lyrics"):
            data.pop(key, None)
        return data
    if policy.get('lyrics') != 'fetch':
        data.pop('lyrics', None)
    from core.metadata.common import get_config_manager
    cfg = get_config_manager()
    for key, settings in _EXTRA_TAG_SETTINGS.items():
        if not any(cfg.get(setting, True) is not False for setting in settings):
            data.pop(key, None)
    return data


def _change_record(file, diff, written, before, after, cover):
    """What one write changed in one file, kept so it can be shown and undone.

    ``before`` is the value read just ahead of the write; ``after`` is read
    back from the file, so it is what the file holds and not what was asked.
    """
    rows = []
    for item in diff:
        key = item.get('file_key')
        if key not in written or key == 'cover_art':
            continue
        new = after.get(key)
        if new in (None, ''):  # ids and extras the snapshot does not carry
            new = written[key]
        if isinstance(new, (list, tuple)):
            new = ', '.join(str(v) for v in new)
        row = {'key': key, 'label': item.get('field') or key,
               'before': item.get('file_value') or '', 'after': str(new)}
        if key == 'artists':
            row['before_values'] = before.get(key) or None
        rows.append(row)
    return {'file_id': file['id'], 'path': file['path'], 'fields': rows,
            'cover': ('replaced' if before.get('has_cover_art') else 'added') if cover else None}


def _write_policy_tags(database, track_ids, policy, *, file_ids=None,
                       protect_hand_tagged=False, overwrite_manual=None,
                       progress=None, lyrics_value=None, legacy=False, record_changes=False,
                       file_is_the_track=False, new_files=False):
    """Policy adapter around effective metadata, diff and the partial writer."""
    from core.library import server_look
    from core.library2.paths import resolve_lib2_path
    from core.library2.tag_cache import read_tag_snapshot
    from core.metadata.common import get_file_lock
    from core.tag_writer import write_tag_fields, write_tags_to_file, build_tag_diff, _multi_artist_write_enabled
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
    stats = {'written': 0, 'skipped': 0, 'failed': 0, 'errors': [], 'batch_id': None}
    history_changes = []
    history_covers = []
    # only a caller that keeps them asks: an artist-wide write would carry
    # every old lyric sheet back in its reply
    changes = stats.setdefault('changes', []) if record_changes else None
    selected = set(file_ids) if file_ids is not None else None
    covers = {}
    # #2408: with "Apply ReplayGain tags" on, a file the loudness check
    # measured gets that ReplayGain too, never over what the file has. a
    # write the user approved for ReplayGain (a ReplayGain Filler finding)
    # writes the stored measurement whatever the switch says, over the
    # file's own: that is what the finding offered
    from core.library2 import loudness_worker as loud
    from core.metadata.common import get_config_manager
    approved_rg = bool(policy.get('approved')) and 'replaygain' in (policy.get('fields') or ())
    fill_replaygain = approved_rg or loud.writes_on(get_config_manager())
    rg_keys = None
    from core.library2 import locks
    with closing(database._get_connection()) as conn:
        rows = track_contexts(conn, track_ids, lyrics=policy['lyrics'] == 'fetch')
        held = locks.lock_map(conn)
    for i, row in enumerate(rows):
        if progress:
            progress('retag', i, len(rows))
        files = [{'id': row['file_id'], 'path': row['file_path']}, *row['sibling_files']]
        files = [f for f in files if f['id'] and (selected is None or f['id'] in selected)]
        if not files:
            stats['skipped'] += 1
            continue
        # #2046: a reviewed and locked album is not retagged by a job. counted
        # apart so a run can say why it left these alone
        if held and locks.blocks('album', row['album_id'], 'tags', 'Tag write', known=held):
            stats['skipped'] += 1
            stats['locked'] = stats.get('locked', 0) + 1
            continue
        try:
            # Reproject overrides for this track rather than trust an old finding.
            data = row['db_data']
            if not legacy:
                with closing(database._get_connection()) as conn:
                    fresh = _track_rows(conn, [row['id']])
                    if not fresh:
                        raise ValueError('Track no longer exists')
                    data = _db_data_for_row(conn, fresh[0])
            _release_manual_fields(data, row['id'], overwrite_manual)
            data = _gate_extra_tags(data, policy, legacy)
            if policy.get('exact_genres'):
                data['_exact_genres'] = True
            if file_is_the_track:
                data['_title_hand_set'] = True
            if policy['lyrics'] == 'fetch' and ('fields' not in policy or 'lyrics' in policy['fields']):
                data['lyrics'] = lyrics_value if lyrics_value is not None else _lyrics_for_row({**row, 'db_data': data})
            for index, file in enumerate(files):
                try:
                    path = resolve_lib2_path(file['path'])
                    if not path:
                        raise ValueError(f"File not found on disk: {file['path']}")
                    if protect_hand_tagged:
                        keys = hand_tagged_path_keys(database)
                        if is_hand_tagged_path(file['path'], keys) or is_hand_tagged_path(path, keys):
                            stats['skipped'] += 1
                            # counted apart, like a lock: a caller can say why
                            stats['hand_tagged'] = stats.get('hand_tagged', 0) + 1
                            continue
                    # #2978: a file that just moved: Navidrome finds it at its
                    # new place first, then it follows the new tags as well
                    if not new_files:
                        server_look.before_tags([path], say=progress and (
                            lambda words, at=i: progress(words, at, len(rows))))
                    # Reorganize's mover holds the same lock: a move of this
                    # file finishes first, or waits until the write is done
                    with get_file_lock(path):
                        if not os.path.exists(path):
                            raise ValueError(f"File moved while it was being tagged: {file['path']}")
                        rg_written = False
                        if fill_replaygain:
                            if rg_keys is None:
                                rg_keys = hand_tagged_path_keys(database)
                            rg_written = loud.write_stored(database, file['id'], row['id'], file['path'],
                                                           local=path, keys=rg_keys, replace=approved_rg)
                            stats['replaygain'] = stats.get('replaygain', 0) + int(rg_written)
                        tags = read_tag_snapshot(path)
                        if tags.get('error') and not legacy:
                            raise ValueError(tags['error'])
                        legacy_diff = build_tag_diff(tags, data, keep_version_titles=True) if legacy else []
                        legacy_changed = bool(tags.get('error')) or any(item.get('changed') for item in legacy_diff)
                        cover = None
                        # #2046: tags open, artwork locked: the tags are written,
                        # the cover in the file stays the one that was reviewed
                        art_open = not (held and locks.blocks(
                            'album', row['album_id'], 'artwork', 'Cover embed', known=held))
                        if (art_open and policy['cover_art'] != 'skip' and
                                ('fields' not in policy or 'cover_art' in policy['fields']) and
                                (policy['cover_art'] == 'replace' or not tags.get('has_cover_art')
                                 or (legacy and (legacy_changed or index > 0)))):
                            if row['album_id'] not in covers:
                                # replace asks the user's cover sources first (3.6.1)
                                covers[row['album_id']] = (
                                    (policy['cover_art'] == 'replace' and not legacy
                                     and _preferred_cover_data(database, row['album_id'], data))
                                    or _album_cover_data(database, row['album_id']))
                            cover = covers[row['album_id']]
                        diff_data = {**data, 'thumb_url': 'resolved' if cover else None}
                        if legacy:
                            if not legacy_changed and not cover and index == 0:
                                _persist_file_tags(database, file['id'], tags)
                                stats['written' if rg_written else 'skipped'] += 1
                                continue
                            result = write_tags_to_file(path, data, embed_cover=bool(cover), cover_data=cover,
                                                        keep_version_titles=True)
                            if result.get('success'):
                                stats['written'] += 1
                                after = read_tag_snapshot(path)
                                if changes is not None:
                                    changes.append(_change_record(
                                        file, legacy_diff,
                                        {i['file_key']: i.get('db_value') for i in legacy_diff if i.get('changed')},
                                        tags, after, cover))
                                _persist_file_tags(database, file['id'], after)
                            else:
                                stats['failed'] += 1
                                stats['errors'].append({'track_id': row['id'], 'file_id': file['id'], 'error': result.get('error') or 'Tag write failed'})
                            continue
                        diff = _policy_diff(tags, diff_data, policy)
                        from core.metadata.source import known_source_id_tags
                        sources = known_source_id_tags(data)
                        fields = {}
                        for item in diff:
                            key = item['file_key']
                            if not item.get('changed') or key == 'cover_art':
                                continue
                            value = sources.get(key) if key in sources else data.get(_POLICY_DATA_KEYS.get(key, key))
                            if key == 'year':
                                value = data.get('release_date') or value
                            if key == 'artist':
                                value = value or data.get('artist_name')
                            if value is not None:
                                fields[key] = value
                        clear = [tag for tag in policy.get('clear') or ()
                                 if tag not in sources and (tags.get('source_ids') or {}).get(tag)]
                        if not fields and not cover and not clear:
                            _persist_file_tags(database, file['id'], tags)
                            stats['written' if rg_written else 'skipped'] += 1
                            continue
                        from core.metadata import field_locks as _FL
                        from core.metadata import tag_history as _TH
                        from core.metadata import tagfields as _TF

                        # Extract old cover bytes ONLY when replacing an existing cover.
                        _old_cov_bytes, _old_cov_mime = (
                            _TH._extract_cover_bytes(path)
                            if (cover is not None and tags.get('has_cover_art'))
                            else (None, None)
                        )
                        result = write_tag_fields(
                            path, fields, cover_data=cover, clear=clear,
                            track_id=row['id'], return_before=True,
                        )
                        if not result.get('success'):
                            stats['failed'] += 1
                            stats['errors'].append({'track_id': row['id'], 'file_id': file['id'], 'error': result.get('error')})
                            continue
                        stats['written'] += 1
                        # Exact raw multi-value before-lists captured inside write_tag_fields
                        # (zero extra file opens; preserves multi-value genre & ARTISTS lists!).
                        _before_by_canon = result.get('before_values') or {}
                        _written_set = set(result.get('written_fields') or ())
                        _skipped_set = {_FL.canonical_field_name(s) for s in (result.get('skipped_locked') or ())}
                        for _fk, _fval in fields.items():
                            _canon = _FL.canonical_field_name(_fk)
                            if _canon not in _TF.FIELDS or _canon in _skipped_set:
                                continue
                            if _written_set and _fk not in _written_set and _canon not in _written_set:
                                continue
                            _bvals = _before_by_canon.get(_canon, [])
                            _avals = _TH._norm_field_list(_fval)
                            if _bvals != _avals:
                                history_changes.append((row['id'], path, _canon, _bvals, _avals))
                        for _ck in clear:
                            _canon = _FL.canonical_field_name(_ck)
                            if _canon not in _TF.FIELDS or _canon in _skipped_set:
                                continue
                            _bvals = _before_by_canon.get(_canon, [])
                            if _bvals:
                                history_changes.append((row['id'], path, _canon, _bvals, []))
                        if cover is not None and 'cover_art' not in _skipped_set and (
                            not _written_set or 'cover_art' in _written_set
                        ):
                            if _old_cov_bytes != cover[0]:
                                history_covers.append((
                                    row['id'], path, _old_cov_mime, _old_cov_bytes,
                                    1 if _old_cov_bytes else 0,
                                ))
                        after = read_tag_snapshot(path)
                        if changes is not None:
                            changes.append(_change_record(file, diff, fields, tags, after, cover))
                        _persist_file_tags(database, file['id'], after)
                except Exception as exc:
                    stats['failed'] += 1
                    stats['errors'].append({'track_id': row['id'], 'file_id': file['id'], 'error': str(exc)})
        except Exception as exc:
            stats['failed'] += 1
            stats['errors'].append({'track_id': row['id'], 'error': str(exc)})
    if selected is not None and not any(f['id'] in selected for row in rows for f in
            [{'id': row['file_id']}, *row['sibling_files']]):
        stats['failed'] += 1
        stats['errors'].append({'error': 'Reviewed file no longer belongs to this track/library'})
    if history_changes or history_covers:
        try:
            from core.metadata.consensus import record_field_provenance
            from core.metadata.tag_history import record_external_batch
            prov_source = (
                str(policy.get('source') or '').strip().lower()
                if policy.get('source') and str(policy.get('source')).lower() != 'auto'
                else 'library'
            )
            hconn = database._get_connection()
            try:
                stats['batch_id'] = record_external_batch(
                    hconn,
                    label=f"Retag ({len({c[1] for c in history_changes} | {c[1] for c in history_covers})} files)",
                    changes=history_changes,
                    cover_backups=history_covers,
                )
                for tid, _fp, canon, _bvals, avals in history_changes:
                    if tid is not None and avals:
                        record_field_provenance(
                            hconn,
                            int(tid),
                            canon,
                            avals[0] if len(avals) == 1 else ", ".join(avals),
                            [prov_source],
                            0.85,
                        )
                hconn.commit()
            finally:
                hconn.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("retag tag_history recording skipped: %s", exc)
    return stats


def write_tags(database, track_ids: List[int], *, embed_cover: bool = True,
               force_cover: bool = False, overwrite_manual: Any = None,
               progress=None, file_ids=None, protect_hand_tagged: bool = True,
               options=None, lyrics_value=None, record_changes: bool = False,
               file_is_the_track: bool = False, new_files: bool = False) -> Dict[str, Any]:
    """Write lib2 DB metadata into the files' tags.

    ``overwrite_manual`` releases fields a person set by hand back to the
    catalogue value — ``True`` for all of them, or an iterable of
    ``(track_id, field)`` pairs for an explicit per-field choice. Omitted, the
    hand-set value wins, which is the rule everywhere else in Library v2.

    Returns ``{written, skipped, failed, errors: [...]}``. Cover art comes from
    the lib2 artwork cache (fetched once per album). Files that already match
    are counted as skipped (the writer only writes fields with DB values, and
    ``build_tag_diff`` decides nothing changed). Any number of tracks is
    processed — ``MAX_TRACKS`` is only the per-query batch size, never a
    silent cap on a write the user asked for.

    ``force_cover`` bypasses the unchanged-text-diff fastpath so the album
    cover gets (re-)embedded even when no text field changed — ``build_tag_diff``
    only compares text fields (docs §"A1"), so a cover-only change would
    otherwise be silently skipped forever.

    ``new_files``: an import just brought these, no media server knows them
    yet. ``progress(stage, current, total)`` says ``retag`` for a file being
    written, and what it waits for otherwise.
    """
    from core.metadata.common import get_config_manager
    policy = retag_options(options)
    if not embed_cover or not get_config_manager().get('metadata_enhancement.embed_album_art', True):
        policy['cover_art'] = 'skip'
    elif force_cover and options is None:
        policy['cover_art'] = 'replace'
    return _write_policy_tags(database, track_ids, policy, file_ids=file_ids,
                              protect_hand_tagged=protect_hand_tagged,
                              overwrite_manual=overwrite_manual, progress=progress,
                              lyrics_value=lyrics_value, legacy=options is None,
                              record_changes=record_changes,
                              file_is_the_track=file_is_the_track, new_files=new_files)


def write_approved(database, track_ids: List[int], fields: List[str], *,
                   file_ids=None, cover: bool = False, clear=()) -> Dict[str, Any]:
    """the file write a finding the user approved asks for: exactly
    ``fields``, the catalogue's effective values (overrides win), through
    this writer's own rules (hand-tagged files, album locks, the library path
    resolver). a healer calls this instead of a tag codec of its own when the
    user said the file changes now; a heal nobody asked about goes through
    ``RepairWorker.request_projection`` and this job's own settings.
    ``cover`` embeds the album's cover where the file has none. ``clear``
    names identity tags (``MUSICBRAINZ_RECORDING_ID``) to take out of the
    file where the catalogue no longer holds a value for them: the approved
    half of a heal that rejected an id. ``replaygain`` among the fields
    writes the loudness the library measured for the file, over its own.
    With no fields only what the settings add goes in (ReplayGain with
    "Apply ReplayGain tags" on, never over the file's own)."""
    fields = list(fields) + (['cover_art'] if cover else [])
    return write_tags(database, list(track_ids), embed_cover=cover, file_ids=file_ids,
                      protect_hand_tagged=True,
                      options={'fields': fields, 'cover_art': 'fill_missing' if cover else 'skip',
                               'lyrics': 'skip', 'clear': list(clear), 'approved': True})


def stored_differences(conn, track_id: int, snapshot: Dict[str, Any],
                       fields: List[str]) -> Dict[str, Tuple[str, str]]:
    """``{field: (file value, catalogue value)}`` for the ``fields`` in which a
    file's STORED tag snapshot differs from the catalogue's effective values:
    Re-tag's own comparison (``build_tag_diff``, overrides and the edition
    reference included), without opening the file. A job that checks a few
    fields of many files asks this instead of comparing the files with each
    other. A field the catalogue holds no value for is no difference."""
    from core.library2.validation import _cached_reader_tags
    rows = _track_rows(conn, [int(track_id)])
    if not rows or not snapshot:
        return {}
    data = _db_data_for_row(conn, rows[0])
    diff = _policy_diff(_cached_reader_tags(snapshot), data,
                        retag_options({'fields': list(fields), 'cover_art': 'skip', 'lyrics': 'skip'}))
    return {item['file_key']: (item.get('file_value') or '', item.get('db_value') or '')
            for item in diff if item.get('changed') and item.get('db_value')}


__all__ = [
    "stored_differences",
    "write_approved",
    "tag_preview",
    "track_contexts",
    "write_tags",
    "album_track_ids",
    "artist_track_ids",
    "MAX_TRACKS",
]


def refresh_metadata(database, track_ids, *, source='auto', **kwargs):
    """Reuse native refresh; an explicit provider never borrows another ID."""
    from core.library2.native_enrich import refresh_native_metadata, refresh_native_entity_metadata
    if source in (None, '', 'auto'):
        return refresh_native_metadata(database, track_ids, **kwargs)
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
    from core.library2.paths import resolve_lib2_path
    from core.library2.match_status import configured_services
    from core.library2.editions import album_release_ids
    from core.metadata.cache import refresh_cached_entity
    source = str(source).strip().lower()
    result = {'refreshed': 0, 'unavailable': 0, 'errors': []}
    available = configured_services()
    if available is not None and source not in available:
        result['unavailable'] += 1
        return result
    targets = {}
    keys = hand_tagged_path_keys(database)
    with closing(database._get_connection()) as conn:
        for row in track_contexts(conn, track_ids, lyrics=False):
            if not row.get('file_path') or is_hand_tagged_path(row['file_path'], keys) or is_hand_tagged_path(resolve_lib2_path(row['file_path']), keys):
                continue
            data = row['db_data']
            ids = data.get('known_source_ids') or {}
            album = conn.execute('SELECT * FROM lib2_albums WHERE id=?', (row['album_id'],)).fetchone()
            # A pin applies to the whole release context, so an explicit source
            # cannot refresh the group from a different release namespace.
            pinned_source = album['canonical_source'] if album['canonical_locked'] else None
            if pinned_source and pinned_source != source:
                result['unavailable'] += 1
                continue
            album_id = (album_release_ids(album).get(source) if pinned_source else
                        (ids.get(source) or {}).get('album'))
            for kind, entity_id, provider_id in (
                ('track', row['id'], (ids.get(source) or {}).get('track')),
                ('album', row['album_id'], album_id),
                ('artist', row['album_artist_id'], (ids.get(source) or {}).get('artist')
                 or (ids.get(source) or {}).get('album_artist')),
            ):
                if entity_id and provider_id:
                    targets[(kind, entity_id, str(provider_id))] = str(provider_id)
    for (kind, entity_id, provider_id) in targets:
        if kwargs.get('check_stop') and kwargs['check_stop']():
            break
        try:
            with closing(database._get_connection()) as conn:
                with refresh_cached_entity(source, kind, provider_id):
                    metadata = refresh_native_entity_metadata(conn, kind, entity_id, {source: provider_id},
                                                              asked_for=True)
                conn.commit()
            result['refreshed' if metadata is not None else 'unavailable'] += 1
        except Exception as exc:
            result['errors'].append({'entity_type': kind, 'entity_id': entity_id, 'source': source, 'error': str(exc)})
    return result
