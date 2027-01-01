"""
Read audio-file tags and write database metadata back to audio files.

Supported formats are MP3, AIFF (.aiff and .aif), FLAC, Ogg Vorbis,
Ogg Opus, and MP4/M4A. MP3 and AIFF files use ID3v2.4 tags.
Reuses the same Mutagen patterns as _enhance_file_metadata in web_server.py.

This is the codec, not the place that decides what goes into a library file.
A file the library holds gets its tags from Library Re-tag
(``core/library2/retag.py``), which reads the catalogue; a repair job or a
healer that wants a tag written asks Re-tag (``retag.write_approved``,
``RepairWorker.request_projection``) instead of calling these functions. See
docs/library-v2-data-flow.md (the callers left outside Re-tag are listed
there, each with its reason).
"""

import math
import os
import logging
import re
from typing import Dict, Any, Optional, List, Tuple

from mutagen import File as MutagenFile
from mutagen.id3 import ID3, TIT2, TPE1, TALB, TDRC, TRCK, TCON, TPE2, TPOS, TXXX, APIC, TBPM
from mutagen.flac import FLAC, Picture, StreamInfo, VCFLACDict
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from mutagen.oggvorbis import OggVorbis
from mutagen.oggopus import OggOpus
from mutagen.apev2 import APEv2, APENoHeaderError

from core import acceleration
from core import mp4_guard as _mp4_guard

# every writer, not just this one: never tags into a fragmented mp4 as it is
_mp4_guard.install()

logger = logging.getLogger("tag_writer")

# Write support is deliberately narrower than read support.
SUPPORTED_EXTENSIONS = {'.mp3', '.aiff', '.aif', '.flac', '.ogg', '.oga', '.opus', '.m4a', '.mp4', '.dsf', '.dff'}
# WAV remains read-only; AIFF and DSD use the existing ID3 writers and the shared
# container-aware atomic save helper.
READABLE_EXTENSIONS = SUPPORTED_EXTENSIONS | {'.wav'}

# File-field vocabulary shared by repairs. A selected-field write never
# derives a second field (for example ALBUMARTIST) from an ARTIST change.
# (the addresses themselves come from the one table every tag writer shares,
# core/metadata/tagfields.py; this is only which fields a repair may name)
from core.metadata.tagfields import FIELDS as _FIELDS

_TEXT_TAGS = {name: tuple(_FIELDS[field][:3]) for name, field in (
    ('title', 'title'), ('artist', 'artist'), ('album_artist', 'album_artist'), ('album', 'album'),
    ('year', 'date'), ('genre', 'genre'), ('bpm', 'bpm'))}
_FIELD_ALIASES = {'albumartist': 'album_artist', 'date': 'year',
                  'musicbrainz_albumid': 'MUSICBRAINZ_RELEASE_ID',
                  'musicbrainz_releasegroupid': 'MUSICBRAINZ_RELEASEGROUPID'}


def read_tag_field(audio, field: str) -> Any:
    """Read one field using the same codecs as the partial writer, including Opus."""
    if audio is None or audio.tags is None:
        return None
    field = _FIELD_ALIASES.get(field, field)
    if field == 'artists':
        from core.metadata import tagfields
        from core.metadata.common import get_mutagen_symbols

        symbols = get_mutagen_symbols()
        values = tagfields.read(audio, symbols, 'artists')
        if not values and isinstance(audio, MP4):
            values = tagfields.read(audio, symbols, 'artist')  # older M4A files
        return [value for value in values if value]
    if field in ('track_number', 'disc_number', 'total_tracks', 'total_discs'):
        pair = read_number_pair(audio, 'disc' if field in ('disc_number', 'total_discs') else 'track')
        return pair[1 if field.startswith('total_') else 0]
    if field == 'genre':
        # every value, not the first, so a multi-value genre compares whole
        if isinstance(audio.tags, ID3):
            return _genre_read([t for f in audio.tags.getall('TCON') for t in (f.text or [])])[0]
        if isinstance(audio, MP4):
            return _genre_read(audio.tags.get('\xa9gen', []))[0]
        if isinstance(audio, (FLAC, OggVorbis, OggOpus)):
            return _genre_read(audio.get('genre', []))[0]
    if field in _TEXT_TAGS:
        id3, vorbis, mp4 = _TEXT_TAGS[field]
        if isinstance(audio.tags, ID3):
            return _id3_text(audio.tags, id3)
        if isinstance(audio, MP4):
            return _mp4_first(audio, mp4)
        if isinstance(audio, (FLAC, OggVorbis, OggOpus)):
            return _vorbis_first(audio, vorbis)
    if field == 'lyrics':
        if isinstance(audio.tags, ID3):
            frames = audio.tags.getall('USLT')
            return frames[0].text if frames else None
        if isinstance(audio, MP4):
            return _mp4_first(audio, '\xa9lyr')
        return _vorbis_first(audio, 'lyrics') or _vorbis_first(audio, 'unsyncedlyrics')
    from core.metadata.common import get_mutagen_symbols
    from core.metadata.musicbrainz_tags import read_tag
    return read_tag(audio, field.upper(), get_mutagen_symbols())


def read_tag_values(audio, field: str) -> List[str]:
    """Every value of one field as text, [] when it is empty. A release tag
    can hold several (two labels, two catalogue numbers); the rest read
    through ``read_tag_field``."""
    if audio is None or audio.tags is None:
        return []
    field = _FIELD_ALIASES.get(field, field)
    if field in _clearable_identity_tags():
        from core.metadata import tagfields
        from core.metadata.common import get_mutagen_symbols
        from core.metadata.musicbrainz_tags import tag_field
        values = tagfields.read_at(audio, get_mutagen_symbols(), tag_field(field))
    else:
        value = read_tag_field(audio, field)
        values = value if isinstance(value, (list, tuple)) else [value]
    return [str(v).strip() for v in values if v is not None and str(v).strip()]


def set_tag_fields(audio, fields: Dict[str, Any]) -> List[str]:
    """Mutate only selected fields; the caller owns the atomic save."""
    if audio is None:
        raise ValueError('Could not open file with Mutagen')
    if audio.tags is None:
        audio.add_tags()
    if not isinstance(audio.tags, ID3) and not isinstance(audio, (FLAC, OggVorbis, OggOpus, MP4)):
        raise ValueError('Unsupported audio tag format')
    from core.metadata.tag_guards import normalize_unicode_nfc
    values = {_FIELD_ALIASES.get(k, k): normalize_unicode_nfc(v) for k, v in fields.items() if v is not None}
    written = []
    from core.metadata import tagfields
    from core.metadata.common import get_mutagen_symbols
    from core.metadata.musicbrainz_tags import write_tag
    for field, value in values.items():
        if field in ('track_number', 'disc_number', 'total_tracks', 'total_discs'):
            continue
        if field in _TEXT_TAGS:
            id3, vorbis, mp4 = _TEXT_TAGS[field]
            text = ', '.join(str(v) for v in value) if isinstance(value, list) else str(value)
            if field == 'bpm':
                text = str(int(round(float(value))))
            # genre goes in as one value per genre when multi-value is on
            out = _genre_frame_values(text) if field == 'genre' else [text]
            if isinstance(audio.tags, ID3):
                from mutagen import id3 as frames
                audio.tags.delall(id3)
                audio.tags.add(getattr(frames, id3)(encoding=3, text=out))
            elif isinstance(audio, MP4):
                audio[mp4] = [int(text)] if field == 'bpm' else out
            else:
                audio[vorbis] = out
        elif field == 'artists':
            tagfields.write(audio, get_mutagen_symbols(), field, value)
        elif field == 'original_date':
            # ORIGINALDATE and ORIGINALYEAR, the frames the import writes
            write_tag(audio, 'ORIGINALDATE', str(value), get_mutagen_symbols())
            write_tag(audio, 'ORIGINALYEAR', str(value)[:4], get_mutagen_symbols())
        else:
            if field == 'lyrics' and isinstance(audio.tags, ID3):
                audio.tags.delall('USLT')
            write_tag(audio, field.upper(), value, get_mutagen_symbols())
        written.append(field)
    for kind, number_key, total_key in (('track', 'track_number', 'total_tracks'), ('disc', 'disc_number', 'total_discs')):
        if number_key not in values and total_key not in values:
            continue
        old_number, old_total = read_number_pair(audio, kind)
        number, total = values.get(number_key, old_number), values.get(total_key, old_total)
        if number is None:
            raise ValueError(f'Cannot write {kind} total without a number')
        number, total = int(number), int(total or 0)
        if isinstance(audio.tags, ID3):
            from core.metadata.track_number_format import format_track_number_tag
            text = format_track_number_tag(number, total) if kind == 'track' else f'{number}/{total}' if total else str(number)
            frame = TRCK if kind == 'track' else TPOS
            audio.tags.delall('TRCK' if kind == 'track' else 'TPOS')
            audio.tags.add(frame(encoding=3, text=[text]))
        elif isinstance(audio, MP4):
            audio['trkn' if kind == 'track' else 'disk'] = [(number, total)]
        else:
            # Preserve an existing N/M convention while synchronizing separate
            # totals. Untagged/bare Vorbis fields retain the native bare format.
            combined = '/' in str(_vorbis_first(audio, kind + 'number') or '')
            audio[kind + 'number'] = [f'{number}/{total}' if combined and total else str(number)]
            if total:
                audio[kind + 'total'] = audio['total' + kind + 's'] = [str(total)]
        written.extend(k for k in (number_key, total_key) if k in values)
    return written


def write_tag_fields(file_path: str, fields: Dict[str, Any], *, cover_data=None,
                     clear=(), force_locked: bool = False, track_id: Optional[int] = None,
                     return_before: bool = False) -> Dict[str, Any]:
    """Atomically save selected fields, propagating integrity-check failures.

    ``clear`` names fields to take out in the same save: an edition switch
    drops the old release's barcode or label when the new one has none. Only
    a field this writer knows how to remove goes; the rest stay.
    When ``return_before=True``, captures exact raw multi-value ``tagfields.read``
    lists on the already-open ``audio`` object before mutating (zero extra opens)."""
    try:
        if os.path.splitext(file_path)[1].lower() not in SUPPORTED_EXTENSIONS:
            return {'success': False, 'error': 'Unsupported format'}
        skipped_locked: List[str] = []
        if not force_locked:
            from core.metadata.field_locks import (
                canonical_field_name, filter_unlocked_fields, locked_fields_for_file,
            )
            held = locked_fields_for_file(file_path, track_id=track_id)
            if held:
                fields, skipped_locked = filter_unlocked_fields(file_path, fields, locked=held)
                clear = tuple(k for k in (clear or ()) if canonical_field_name(k) not in held)
                if 'cover_art' in held:
                    cover_data = None
                    skipped_locked.append('cover_art')
        audio = MutagenFile(file_path)
        before_values: Dict[str, List[str]] = {}
        if return_before and audio is not None:
            from core.metadata import tagfields as _TF
            from core.metadata.common import get_mutagen_symbols as _get_sym
            from core.metadata.field_locks import canonical_field_name as _canon
            _sym = _get_sym()
            if _sym is not None:
                for _k in list(fields.keys()) + list(clear or ()):
                    _c = _canon(_k)
                    if _c in _TF.FIELDS and _c not in before_values:
                        before_values[_c] = _TF.read(audio, _sym, _c)
        written = set_tag_fields(audio, fields)
        for key in clear or ():
            if key not in fields and _clear_tag_field(audio, _FIELD_ALIASES.get(key, key)):
                written.append(key)
        if cover_data:
            if not _embed_cover_art_data(audio, *cover_data):
                return {'success': False, 'error': 'Cover art could not be embedded'}
            written.append('cover_art')
        if not written:
            res = {'success': True, 'written_fields': []}
            if skipped_locked:
                res['skipped_locked'] = skipped_locked
            if return_before:
                res['before_values'] = before_values
            return res
        from core.metadata.common import save_audio_file, get_mutagen_symbols
        if not save_audio_file(audio, get_mutagen_symbols()):
            return {'success': False, 'error': 'Atomic save aborted by the audio integrity check — tags not written'}
        res = {'success': True, 'written_fields': written}
        if skipped_locked:
            res['skipped_locked'] = skipped_locked
        if return_before:
            res['before_values'] = before_values
        return res
    except Exception as exc:
        return {'success': False, 'error': str(exc)}


def _clearable_identity_tags() -> frozenset:
    """the identity tags ``_clear_tag_field`` may remove: the MusicBrainz
    release tags, and every id a source gives a song, its album or its artist.
    one the automatic fill wrote (#3218) has to come out again on an undo"""
    from core.metadata.musicbrainz_tags import RELEASE_TAGS
    from core.metadata.source import SOURCE_TAG_CONFIG
    return (frozenset(RELEASE_TAGS) | {'MUSICBRAINZ_RECORDING_ID'}
            | frozenset(t for t in SOURCE_TAG_CONFIG if t.endswith(('_TRACK_ID', '_ARTIST_ID', '_ALBUM_ID'))))


def _clear_tag_field(audio, field: str) -> bool:
    """Remove one field from the tags. False when this writer has no clean way."""
    is_id3, is_mp4 = isinstance(audio.tags, ID3), isinstance(audio, MP4)

    def drop(id3, vorbis, mp4):
        if is_id3:
            audio.tags.delall(id3)
        else:
            for key in ([mp4] if is_mp4 else vorbis):
                if key in audio:
                    del audio[key]

    if field in _TEXT_TAGS:
        id3, vorbis, mp4 = _TEXT_TAGS[field]
        drop(id3, [vorbis], mp4)
        return True
    if field == 'artists':
        from core.metadata import tagfields
        from core.metadata.common import get_mutagen_symbols

        return tagfields.remove(audio, get_mutagen_symbols(), field)
    if field == 'cover_art':
        # only the undo of a write that ADDED a cover asks for this: the file
        # had no picture before, so taking every picture out puts it back
        if isinstance(audio, FLAC):
            audio.clear_pictures()
        else:
            drop('APIC', ['metadata_block_picture', 'coverart'], 'covr')
        return True
    if field == 'isrc' or field in _clearable_identity_tags():
        # a tag that names one release (its id, barcode, label): an edition
        # switch takes the old one's out, and its undo takes a new one out
        from core.metadata.common import get_mutagen_symbols
        from core.metadata.musicbrainz_tags import remove_tag
        remove_tag(audio, field.upper(), get_mutagen_symbols())
        return True
    for kind, number_key, total_key in (('track', 'track_number', 'total_tracks'), ('disc', 'disc_number', 'total_discs')):
        frame, atom = ('TRCK', 'trkn') if kind == 'track' else ('TPOS', 'disk')
        if field == number_key:
            drop(frame, [kind + 'number', kind + 'total', 'total' + kind + 's'], atom)
            return True
        if field == total_key:
            number, _ = read_number_pair(audio, kind)
            drop(frame, [kind + 'number', kind + 'total', 'total' + kind + 's'], atom)
            if number:
                if is_id3:
                    audio.tags.add((TRCK if kind == 'track' else TPOS)(encoding=3, text=[str(number)]))
                elif is_mp4:
                    audio[atom] = [(number, 0)]
                else:
                    audio[kind + 'number'] = [str(number)]
            return True
    return False


def restore_tag_fields(file_path: str, before: Dict[str, Any]) -> Dict[str, Any]:
    """Put earlier values back into a file: the undo of a tag write.

    A field that had a value gets it back. A field that was empty is removed
    again, where this writer knows the frame; one it cannot remove cleanly
    (a mood, a style) is left alone and named in ``kept``.
    """
    try:
        if os.path.splitext(file_path)[1].lower() not in SUPPORTED_EXTENSIONS:
            return {'success': False, 'error': 'Unsupported format'}
        audio = MutagenFile(file_path)
        if audio is None or audio.tags is None:
            return {'success': False, 'error': 'Could not open file with Mutagen'}
        restored, kept, values = [], [], {}
        for key, value in before.items():
            field = _FIELD_ALIASES.get(key, key)
            if value not in (None, ''):
                values[field] = value
            elif _clear_tag_field(audio, field):
                restored.append(key)
            else:
                kept.append(key)
        # a total goes back beside its number, so both are parsed as numbers
        for key in ('track_number', 'disc_number', 'total_tracks', 'total_discs'):
            if key in values:
                number = _parse_track_num(str(values[key]).split('/')[0])
                if number is None:
                    kept.append(key)
                    del values[key]
                else:
                    values[key] = number
        restored.extend(set_tag_fields(audio, values))
        if not restored:
            return {'success': True, 'restored_fields': [], 'kept_fields': kept}
        from core.metadata.common import save_audio_file, get_mutagen_symbols
        if not save_audio_file(audio, get_mutagen_symbols()):
            return {'success': False, 'error': 'Atomic save aborted by the audio integrity check — tags not restored'}
        return {'success': True, 'restored_fields': restored, 'kept_fields': kept}
    except Exception as exc:
        return {'success': False, 'error': str(exc)}


def read_number_pair(audio, kind='track') -> Tuple[Optional[int], Optional[int]]:
    """Shared ID3/Vorbis/Opus/MP4 reader, including separate Vorbis totals."""
    tags = getattr(audio, 'tags', None)
    if tags is None:
        return None, None
    if isinstance(tags, ID3):
        value = _id3_text(tags, 'TRCK' if kind == 'track' else 'TPOS')
    elif isinstance(audio, MP4):
        values = tags.get('trkn' if kind == 'track' else 'disk') or []
        return tuple(int(v) or None for v in values[0][:2]) if values else (None, None)
    else:
        value = _vorbis_first(audio, kind + 'number')
    parts = str(value or '').split('/')
    number = _parse_track_num(parts[0])
    total = _parse_track_num(parts[1]) if len(parts) > 1 else None
    if not isinstance(tags, ID3):
        total = _parse_track_num(_vorbis_first(audio, kind + 'total') or _vorbis_first(audio, 'total' + kind + 's')) or total
    return number, total


class _ReadComments(VCFLACDict):
    """a file's comments, looked up through an index. Mutagen walks the whole
    list for every question, and reading a file asks more than thirty"""

    def __init__(self, pairs):
        list.__init__(self, pairs)
        self.vendor = ''
        self._by_key: Dict[str, List[str]] = {}
        for key, value in pairs:
            self._by_key.setdefault(key.lower(), []).append(value)

    def __getitem__(self, key):
        return list.__getitem__(self, key) if isinstance(key, slice) else list(self._by_key[key.lower()])

    def __contains__(self, key):
        return key.lower() in self._by_key


def _open_to_read(file_path: str, ext: str):
    """``MutagenFile`` for a reader that writes nothing. An ordinary FLAC comes
    from the native reader, which steps over its pictures: ``pictures`` says
    how many there are and holds no image. Every other file is Mutagen's."""
    read = getattr(acceleration.native, 'flac_tags', None) if ext == '.flac' else None
    try:
        found = read(file_path) if read is not None and type(file_path) is str else None
    except UnicodeEncodeError:  # a filename with surrogate escapes
        found = None
    if found is None:
        return MutagenFile(file_path)
    comments, samples, rate, pictures = found
    info = StreamInfo.__new__(StreamInfo)
    info.total_samples, info.sample_rate, info.length = samples, rate, samples / float(rate)
    audio = FLAC.__new__(FLAC)
    audio.filename, audio.tags = file_path, _ReadComments(comments)
    audio.metadata_blocks = [info, audio.tags, *(Picture() for _ in range(pictures))]
    return audio


def read_file_tags(file_path: str) -> Dict[str, Any]:
    """
    Read current tags from an audio file. Returns a dict of tag values
    that can be compared against DB metadata.
    """
    result = {
        'title': None,
        'artist': None,
        'album_artist': None,
        'album': None,
        'year': None,
        'genre': None,
        'genre_count': 0,
        'track_number': None,
        'disc_number': None,
        'bpm': None,
        'has_cover_art': False,
        'format': None,
        'error': None,
        'lyrics': None,
        # ReplayGain (None if not present in file)
        'replaygain_track_gain': None,
        'replaygain_track_peak': None,
        'replaygain_album_gain': None,
        'replaygain_album_peak': None,
        # SoulSync verification status ('verified'/'unverified'/'force_imported')
        'verification_status': None,
    }

    if not file_path or not os.path.exists(file_path):
        result['error'] = 'File not found'
        return result

    ext = os.path.splitext(file_path)[1].lower()
    if ext not in READABLE_EXTENSIONS:
        result['error'] = f'Unsupported format: {ext}'
        return result

    audio = None
    try:
        audio = _open_to_read(file_path, ext)
        if audio is None:
            result['error'] = 'Could not read file with Mutagen'
            return result

        result['format'] = ext.lstrip('.').upper()
        result['artists'] = read_tag_field(audio, 'artists')
        from core.metadata.musicbrainz_tags import read_tag
        from core.metadata.common import get_mutagen_symbols
        symbols = get_mutagen_symbols()
        if symbols:
            for key, tag in [('style', 'STYLE'), ('mood', 'MOOD'), ('copyright', 'COPYRIGHT'), ('isrc', 'ISRC')]:
                result[key] = read_tag(audio, tag, symbols)
            # when the release (or the song, #2053) first came out
            result['original_date'] = (read_tag(audio, 'ORIGINALDATE', symbols)
                                       or read_tag(audio, 'ORIGINALYEAR', symbols))
            from core.metadata.source import SOURCE_TAG_CONFIG
            result['source_ids'] = {tag: value for tag in SOURCE_TAG_CONFIG if tag.endswith('ID')
                                    and (value := read_tag(audio, tag, symbols))}
        length = getattr(getattr(audio, 'info', None), 'length', None)
        if length:
            result['duration_ms'] = int(length * 1000)

        if isinstance(audio.tags, ID3):
            # ID3 (MP3 / AIFF / WAV)
            result['title'] = _id3_text(audio.tags, 'TIT2')
            result['artist'] = _id3_text(audio.tags, 'TPE1')
            result['album_artist'] = _id3_text(audio.tags, 'TPE2')
            result['album'] = _id3_text(audio.tags, 'TALB')
            result['year'] = _id3_text(audio.tags, 'TDRC')
            result['genre'], result['genre_count'] = _genre_read(
                [t for f in audio.tags.getall('TCON') for t in (f.text or [])])
            result['track_number'] = _parse_track_num(_id3_text(audio.tags, 'TRCK'))
            result['disc_number'] = _parse_track_num(_id3_text(audio.tags, 'TPOS'))
            bpm_text = _id3_text(audio.tags, 'TBPM')
            if bpm_text:
                try:
                    result['bpm'] = float(bpm_text)
                except (ValueError, TypeError):
                    pass
            result['has_cover_art'] = bool(audio.tags.getall('APIC'))
            for fr in audio.tags.getall('TXXX'):
                if getattr(fr, 'desc', '') == 'SOULSYNC_VERIFICATION' and fr.text:
                    result['verification_status'] = str(fr.text[0])
                    break
            uslt_frames = audio.tags.getall('USLT')
            if uslt_frames and uslt_frames[0].text:
                result['lyrics'] = str(uslt_frames[0].text)

        elif isinstance(audio, (FLAC, OggVorbis)) or type(audio).__name__ == 'OggOpus':
            # FLAC / OGG
            result['title'] = _vorbis_first(audio, 'title')
            result['artist'] = _vorbis_first(audio, 'artist')
            result['album_artist'] = _vorbis_first(audio, 'albumartist')
            result['album'] = _vorbis_first(audio, 'album')
            result['year'] = _vorbis_first(audio, 'date')
            result['genre'], result['genre_count'] = _genre_read(audio.get('genre', []))
            result['track_number'] = _parse_track_num(_vorbis_first(audio, 'tracknumber'))
            result['disc_number'] = _parse_track_num(_vorbis_first(audio, 'discnumber'))
            bpm_val = _vorbis_first(audio, 'bpm')
            if bpm_val:
                try:
                    result['bpm'] = float(bpm_val)
                except (ValueError, TypeError):
                    pass
            # One truth about embedded art across FLAC/Ogg: picture blocks OR
            # the standard Vorbis-comment `metadata_block_picture`. Reporting
            # False for Ogg (as this did) contradicted
            # ``core.metadata.art_apply``, which has always read that comment —
            # so an arted Ogg showed a permanent "missing cover" gap that no
            # Cover-Art-Filler scan raised and no apply could close (T-07).
            result['has_cover_art'] = bool(
                getattr(audio, 'pictures', None)
                or (audio.tags is not None and 'metadata_block_picture' in audio.tags)
            )
            result['verification_status'] = _vorbis_first(audio, 'soulsync_verification')
            result['lyrics'] = _vorbis_first(audio, 'lyrics') or _vorbis_first(audio, 'unsyncedlyrics')

        elif isinstance(audio, MP4):
            # MP4 / M4A
            result['title'] = _mp4_first(audio, '\xa9nam')
            result['artist'] = _mp4_first(audio, '\xa9ART')
            result['album_artist'] = _mp4_first(audio, 'aART')
            result['album'] = _mp4_first(audio, '\xa9alb')
            result['year'] = _mp4_first(audio, '\xa9day')
            result['genre'], result['genre_count'] = _genre_read(
                audio.tags.get('\xa9gen', []) if audio.tags else [])
            bpm = _mp4_first(audio, 'tmpo')
            if bpm is not None:
                try:
                    result['bpm'] = float(bpm)
                except (ValueError, TypeError):
                    pass
            trkn = audio.tags.get('trkn', []) if audio.tags else []
            if trkn:
                result['track_number'] = trkn[0][0] if isinstance(trkn[0], tuple) else None
            disk = audio.tags.get('disk', []) if audio.tags else []
            if disk:
                result['disc_number'] = disk[0][0] if isinstance(disk[0], tuple) else None
            # MP4 stores BPM in the integer `tmpo` atom — the writer sets
            # it (_write_mp4), so the reader must read it back, or every
            # MP4 with a DB BPM previews as changed forever (#1871).
            tmpo = audio.tags.get('tmpo', []) if audio.tags else []
            if tmpo:
                try:
                    result['bpm'] = float(tmpo[0])
                except (ValueError, TypeError, OverflowError):
                    pass
            result['has_cover_art'] = bool(audio.tags.get('covr', [])) if audio.tags else False
            result['lyrics'] = _mp4_first(audio, '\xa9lyr')
            vs = (audio.tags or {}).get('----:com.soulsync:VERIFICATION')
            if vs:
                raw = vs[0]
                result['verification_status'] = (
                    raw.decode('utf-8', 'ignore') if isinstance(raw, bytes) else str(raw)
                )

        result['track_number'], result['total_tracks'] = read_number_pair(audio)
        result['disc_number'], result['total_discs'] = read_number_pair(audio, 'disc')
    except Exception as e:
        result['error'] = str(e)

    # Read existing ReplayGain tags (additive — never raises)
    try:
        from core.replaygain import read_replaygain_tags
        rg = read_replaygain_tags(file_path, audio=audio)
        result['replaygain_track_gain'] = rg.get('track_gain')
        result['replaygain_track_peak'] = rg.get('track_peak')
        result['replaygain_album_gain'] = rg.get('album_gain')
        result['replaygain_album_peak'] = rg.get('album_peak')
    except Exception as e:
        logger.debug("read replaygain tags failed: %s", e)

    return result


# Known placeholder / "we don't really know" metadata values. A match in the
# DB never warrants overwriting a real value already in the file (issue #800:
# a mis-grouped track sits under a "Various Artists" / "[Unknown Album]" record,
# and Write Tags would otherwise stamp that junk over the file's correct tags).
_PLACEHOLDER_META_VALUES = frozenset({
    'various artists', 'various artist',
    'unknown artist', 'unknown album', 'unknown',
    '[unknown album]', '[unknown artist]', '[unknown]',
    'untitled album',
})


def is_placeholder_meta(value: Any) -> bool:
    """True for empty or known-placeholder metadata strings (case-insensitive)."""
    if value is None:
        return True
    s = str(value).strip().lower()
    return s == '' or s in _PLACEHOLDER_META_VALUES


def write_verification_status(file_path: str, status: str) -> bool:
    """Embed the SoulSync verification status into the file's tags.

    Vorbis comment ``SOULSYNC_VERIFICATION`` (FLAC/OGG/Opus), ID3
    ``TXXX:SOULSYNC_VERIFICATION`` (MP3), MP4 freeform
    ``----:com.soulsync:VERIFICATION``. The tag travels with the file so the
    status survives DB resets; the AcoustID scan reads it back via
    ``read_file_tags`` to refresh the DB column and to mark force-imported
    fallbacks in its findings. Never raises; returns success.
    """
    if not status or not file_path or not os.path.exists(file_path):
        return False
    try:
        audio = MutagenFile(file_path)
        if audio is None:
            return False
        if getattr(audio, 'tags', None) is None and hasattr(audio, 'add_tags'):
            audio.add_tags()
        if isinstance(audio.tags, ID3):
            audio.tags.delall('TXXX:SOULSYNC_VERIFICATION')
            audio.tags.add(TXXX(encoding=3, desc='SOULSYNC_VERIFICATION', text=[status]))
        elif isinstance(audio, MP4):
            audio.tags['----:com.soulsync:VERIFICATION'] = [status.encode('utf-8')]
        else:
            # Vorbis-comment family (FLAC / OggVorbis / OggOpus)
            audio['SOULSYNC_VERIFICATION'] = [status]
        audio.save()
        return True
    except Exception as e:
        logger.debug("write_verification_status failed for %s: %s", file_path, e)
        return False


def genre_write_value_is_subset_of_existing(file_genre_str: Any, db_genre_str: Any) -> bool:
    """True when every genre token in ``db_genre_str`` already appears in
    ``file_genre_str``'s (comma/semicolon-split) list — writing the DB
    value would only narrow a richer existing tag, not add information
    (prevents a generic parent genre like "Pop" from overwriting a rich
    file genre list). Shared by ``build_tag_diff`` (the preview) and
    ``write_tags_to_file`` (the actual write) so the two never disagree
    about whether a genre write is a real change."""
    import re
    if not db_genre_str or not file_genre_str:
        return False
    file_genres = [g.strip().lower() for g in re.split(r'[,;]+', str(file_genre_str)) if g.strip()]
    db_genres = [g.strip().lower() for g in re.split(r'[,;]+', str(db_genre_str)) if g.strip()]
    if not db_genres:
        return False
    if not all(g in file_genres for g in db_genres):
        return False
    # #2373: with strict genre filtering on, a file still carrying genres
    # the filter removes (an off-whitelist subgenre, one rolled up to a
    # parent, more than Max genres) is not "richer", it is what the cleanup
    # is for: "Pop" replaces "Pop, Teen Pop, Dance-Pop"
    return not _file_genres_need_cleaning(file_genres)


def _file_genres_need_cleaning(file_genres: list) -> bool:
    try:
        from core.genre_filter import _normalize_for_match, filter_genres
        from core.genre_tree import max_genres
        from core.metadata.common import get_config_manager
        cfg = get_config_manager()
        if not (cfg and cfg.get('genre_whitelist.enabled', False)):
            return False
        kept = filter_genres(list(file_genres), cfg)[:max_genres(cfg)]
        return [_normalize_for_match(g) for g in kept] != [_normalize_for_match(g) for g in file_genres]
    except Exception:  # noqa: BLE001 - can't tell: keep the old, careful answer
        return False


def _genre_tokens(value: Any) -> list:
    """The genres in a comma/semicolon-joined string."""
    import re
    return [g.strip() for g in re.split(r'[,;]+', str(value or '')) if g.strip()]


def guard_placeholder_overwrite(db_val: Any, file_val: Any) -> Any:
    """#800 guard: never replace a real file value with a placeholder.

    Returns ``None`` (skip the write → preserve the file's value) ONLY when the
    DB value is a placeholder/empty (or an album folder's name, #2930) AND the file already holds a real,
    non-placeholder value. Otherwise returns ``db_val`` unchanged — so a
    legitimate value still writes, including a genuine ``Various Artists`` album
    artist on a real compilation (there the file has no conflicting real value,
    so the guard doesn't fire).
    """
    from core.text.release_folder import names_a_release
    if ((is_placeholder_meta(db_val) or names_a_release(db_val))
            and not (is_placeholder_meta(file_val) or names_a_release(file_val))):
        return None
    return db_val


def album_artist_to_write(db_data: Dict[str, Any], file_val: Any, track_artist: Any) -> Any:
    """the library's album artist, or None when the file's stays. one the
    release's own source (or a person) names is written over anything, Various
    Artists included; one nobody vouches for replaces no real name with a
    placeholder (#800) and no Various Artists with a folder's name"""
    db_val = db_data.get('artist_name')
    if db_data.get('album_artist_vouched') is True:
        return db_val
    if guard_placeholder_overwrite(db_val, file_val) is None or keeps_various_album_artist(
            file_val, db_val, track_artist):
        return None
    return db_val


def keeps_various_album_artist(file_val: Any, db_album_artist: Any, db_track_artist: Any) -> bool:
    """the file calls the album various artists and this track is by someone
    other than the library's album artist: the file is right, keep it.

    a library can file a compilation under a folder name ("Official
    Soundtrack", "Playlists"), and a re-tag wrote that name over 1,600 files'
    Various Artists. a one-artist album mis-tagged as various still gets
    corrected, its tracks are by the album artist."""
    try:
        from core.imports.compilation import is_various_artists_name
        if not file_val or not db_album_artist or not is_various_artists_name(str(file_val)):
            return False
        if is_various_artists_name(str(db_album_artist)):
            return False
        performers = _artist_name_set(db_track_artist)
        return bool(performers) and not (_artist_name_set(db_album_artist) & performers)
    except Exception:  # noqa: BLE001 - a compare helper never breaks a write
        return False


def keeps_version_title(file_val: Any, db_val: Any, db_data: Optional[Dict[str, Any]] = None) -> bool:
    """the file's title is the library's plus a version qualifier
    ("Song (Instrumental)" over "Song"): the file is right, keep it.

    an instrumental is another recording. writing the plain title over it made
    a mirrored playlist that wants the instrumental call it missing, and the
    next scan offered the word back (#2549). only a qualifier counts: "Live
    Forever" over "Wonderwall" is a wrong title and still gets fixed. a title
    the user set by hand still writes."""
    try:
        data = db_data or {}
        if data.get('_title_hand_set') or 'title' in (data.get('_manual_fields') or {}):
            return False
        from core.library2.version_words import drops_version_qualifier
        return drops_version_qualifier(file_val, db_val)
    except Exception:  # noqa: BLE001 - a compare helper never breaks a write
        return False


def total_is_settled(key: str, actual: Any, expected: Any, db_data: Dict[str, Any]) -> bool:
    """a track or disc total that differs from the library's and is still fine.

    a multi-disc file may count the whole album (32) where the library counts
    the disc (16), both are in use and neither is wrong. a one-disc release
    with no disc total has nothing missing. 165k findings on one library were
    the second kind."""
    if key == 'total_tracks':
        whole = db_data.get('album_track_total')
        return bool(actual and whole and actual == whole)
    if key == 'total_discs':
        return not actual and expected == 1
    return False


def _normalize_date_str(s: str) -> str:
    """Normalize date/time strings (strip 'T', 'Z', seconds, offsets, and a
    no-information midnight time-of-day) to compare values.

    A bare ``YYYY-MM-DD`` and the same date written as a full ISO timestamp
    (``YYYY-MM-DDT00:00:00Z``, the common shape from taggers that always
    emit a time component) must normalize to the SAME value — the time
    portion carries no real information for a music release date."""
    import re
    if not s:
        return ''
    s = s.replace('T', ' ').replace('Z', '').split('+')[0].strip()
    match = re.match(
        r'^(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}))?(?::\d{2})?(?:\.\d+)?$', s,
    )
    if not match:
        return s
    date_part, time_part = match.group(1), match.group(2)
    if time_part and time_part != '00:00':
        return f'{date_part} {time_part}'
    return date_part


def _stored_bpm(value: Any) -> Optional[int]:
    """The integer BPM a file tag actually stores for ``value`` (#1871).

    SoulSync's tag writers store BPM as an integer — ID3 ``TBPM`` and
    Vorbis ``bpm`` are written as integer text and MP4 ``tmpo`` is an
    integer atom — while the DB keeps the fractional value (e.g. 128.7
    from analysis). The stored integer is the ROUNDED value, matching the
    repair worker's established rule (``int(round(bpm))``, pinned by
    tests/repair/test_bpm_apply_writes_file.py: "rounded, not cut") and
    the enrichment writer in core/metadata/source.py. ``round`` is
    Python's round-half-even (128.5 → 128, 129.5 → 130) — the same
    expression the repair worker already used, kept for consistency
    rather than switched to a different half rule mid-flight.
    Writers and ``build_tag_diff`` both go through this helper so a
    track whose file already holds the stored form of the DB BPM is
    never flagged as changed — and writing tags therefore settles the
    preview instead of re-flagging the same track forever.

    Returns ``None`` for values that are not a finite number: writers
    skip such a BPM instead of failing the whole tag write, and the
    comparison keeps its raw-string verdict for them.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(value)))
    except (ValueError, TypeError, OverflowError):
        return None


def build_tag_diff(file_tags: Dict[str, Any], db_data: Dict[str, Any], *,
                   keep_version_titles: bool = False) -> List[Dict[str, Any]]:
    """
    Compare file tags against DB metadata. Returns a list of diffs:
    [{ field, file_value, db_value, changed, protected }]

    ``protected`` marks a field the #800 guard is holding back: the DB value is
    a placeholder and the file's real value would be preserved, so it's shown
    as no-change rather than a wrong overwrite.

    ``keep_version_titles`` is re-tag's: a file title that is the library's
    plus a version qualifier stays, its row carries ``reason: version_word``
    (#2549). an import or upgrade writing a new file passes nothing.
    """
    fields = [
        ('title', 'title', 'Title'),
        ('artist', 'artist_name', 'Artist'),
        ('album', 'album_title', 'Album'),
        ('album_artist', 'artist_name', 'Album Artist'),
        ('year', 'year', 'Year'),
        ('genre', 'genres', 'Genre'),
        ('track_number', 'track_number', 'Track #'),
        ('disc_number', 'disc_number', 'Disc #'),
        ('bpm', 'bpm', 'BPM'),
        *[(key, key, label) for key, label in [
            ('style', 'Style'), ('mood', 'Mood'), ('copyright', 'Copyright'),
            ('isrc', 'ISRC'), ('lyrics', 'Lyrics'), ('synced_lyrics', 'Synced Lyrics'),
            ('original_date', 'Original Date'), ('originalalbum', 'Original Album'),
            ('label', 'Label'), ('catalognumber', 'Catalog #'), ('barcode', 'Barcode'),
            ('releasecountry', 'Release Country'), ('media', 'Media'),
            ('releasestatus', 'Release Status'), ('releasetype', 'Release Type'),
            ('discsubtitle', 'Disc Subtitle'), ('script', 'Script'), ('asin', 'ASIN'),
            ('explicit', 'Explicit'), ('key', 'Key'), ('composer', 'Composer'),
            ('lyricist', 'Lyricist'), ('conductor', 'Conductor'), ('remixer', 'Remixer'),
            ('producer', 'Producer'), ('engineer', 'Engineer'), ('mixer', 'Mixer'),
            ('arranger', 'Arranger'), ('performer', 'Performer'),
            ('grouping', 'Grouping'), ('work', 'Work'), ('movement', 'Movement'),
            ('language', 'Language'), ('acoustid_id', 'AcoustID'),
        ]
          if db_data.get(key) not in (None, '')],
    ]

    diffs = []
    for file_key, db_key, label in fields:
        file_val = file_tags.get(file_key)
        db_val = db_data.get(db_key)

        # Special: use per-track artist for Artist field when available (DJ mixes, compilations)
        if file_key == 'artist' and db_data.get('track_artist'):
            db_val = db_data['track_artist']

        # Normalize for comparison
        file_str = _normalize_for_compare(file_val)
        db_str = _normalize_for_compare(db_val)

        # Special: genres can be a list in DB
        if db_key == 'genres' and isinstance(db_val, list):
            db_str = ', '.join(db_val) if db_val else ''
            db_val = db_str if db_str else None

        # Compare at the available catalogue precision, using the writer's
        # preservation rule so the preview agrees with the actual retag (#824).
        # More-specific catalogue dates still detect real month/day corrections.
        if db_key == 'year':
            release_date = db_data.get('release_date')
            if release_date:
                db_val = str(release_date)
                db_str = str(release_date).strip()
                if _date_to_write(file_str, db_str) == file_str:
                    file_str = db_str
            elif db_val is not None:
                db_str = str(db_val)
                db_val = str(db_val)
                if file_str and file_str[:4] == db_str:
                    file_str = db_str
        # the original date by the same rule: a file's more precise date of
        # the same year stays (1978-11-10 is never cut back to 1978)
        if db_key == 'original_date' and db_str and file_str and _date_to_write(file_str, db_str) == file_str:
            file_str = db_str

        # Only mark as changed if DB has a value AND it differs from file
        # (writer skips fields where DB value is empty, so don't show them as diffs)
        changed = bool(db_str) and file_str != db_str

        if changed and db_key == 'year':
            # Check if normalized date/time matches to avoid false format-only mismatches
            if _normalize_date_str(file_str) == _normalize_date_str(db_str):
                changed = False

        if changed and file_key in ('artist', 'album_artist') and _same_artist_names(file_val, db_val):
            changed = False

        if changed and db_key == 'genres' and db_val:
            # If the file genres contain the database genres, do not flag as
            # changed (prevents overwriting a rich genre list with a generic
            # parent genre like Pop). write_tags_to_file applies the SAME
            # check before writing, so this preview always matches the
            # actual write outcome.
            if db_data.get('_exact_genres'):
                # one genre for the album and its files (#3217): only the same
                # genres in another order are the same
                changed = {g.casefold() for g in _genre_tokens(file_str)} != {
                    g.casefold() for g in _genre_tokens(db_str)}
            elif genre_write_value_is_subset_of_existing(file_str, db_str):
                changed = False

        if db_key == 'bpm':
            # Compare BPM in the writer's stored (integer) form on BOTH
            # sides (#1871): the DB's fractional 128.7 is stored as 129,
            # so a file holding 129 — or a fractional tag that itself
            # rounds to 129 — is unchanged, while a file whose stored
            # form differs (128, 130, …) is a genuine change. Comparing
            # the raw fractional strings re-flagged every written track
            # forever and caused repeated file saves.
            # A DB BPM that has no stored form at all (non-numeric or
            # non-finite) is one the writers skip, so — like an empty DB
            # value — it can never be a change: flagging it would
            # re-flag the track on every preview while every write
            # rewrites the file without ever settling it.
            db_bpm = _stored_bpm(db_val)
            if db_val is not None and db_bpm is None:
                changed = False
            elif changed:
                file_bpm = _stored_bpm(file_val)
                if file_bpm is not None and db_bpm is not None and file_bpm == db_bpm:
                    changed = False

        # Multi-value genre writing is on and the file still holds several
        # genres as ONE joined value ("Alternative Rock, Art Pop"): media
        # servers read that as one genre, so it is a real change even when
        # the names match. A retag rewrites it as separate values.
        if (not changed and db_key == 'genres' and db_str
                and file_tags.get('genre_count') == 1
                and len(_genre_tokens(file_str)) > 1
                and len(_genre_tokens(db_str)) > 1
                and _multi_artist_write_enabled()):
            changed = True

        # #800 — if the change would replace a real file value with a
        # placeholder (Various Artists / [Unknown Album] / …), hold it back:
        # the writer preserves the file's value, so show it as no-change.
        # A genre borrowed from the artist only fills an empty tag, never
        # replaces the file's own (same hold-back, same preview).
        protected = False
        kept = (album_artist_to_write(db_data, file_val, db_data.get('track_artist'))
                if file_key == 'album_artist' else guard_placeholder_overwrite(db_val, file_val)) is None
        if changed and (kept or (db_key == 'genres' and file_str and db_data.get('genres_from_artist'))):
            changed = False
            protected = True
        reason = None
        if (changed and keep_version_titles and file_key == 'title'
                and keeps_version_title(file_val, db_val, db_data)):
            changed, protected, reason = False, True, 'version_word'

        diffs.append({
            'field': label,
            'file_key': file_key,
            'file_value': str(file_val) if file_val is not None else '',
            'db_value': str(db_val) if db_val is not None else '',
            'changed': changed,
            'protected': protected,
            **({'reason': reason} if reason else {}),
        })

    for key, db_key, number, label in (('total_tracks', 'track_count', 'track_number', 'Track total'),
                                       ('total_discs', 'total_discs', 'disc_number', 'Disc total')):
        actual, expected = file_tags.get(key), db_data.get(db_key)
        # A missing total is filled too, but only beside a number to write it with.
        diffs.append({'field': label, 'file_key': key, 'file_value': str(actual or ''), 'db_value': str(expected or ''),
                      'changed': bool(expected and actual != expected
                                      and (actual or file_tags.get(number) or db_data.get(number))
                                      and not total_is_settled(key, actual, expected, db_data))})

    if db_data.get('known_source_ids') or db_data.get('musicbrainz_release_group_id'):
        from core.metadata.musicbrainz_tags import RELEASE_GROUP_TAG, group_goes_in
        from core.metadata.source import known_source_id_tags
        held, wanted = file_tags.get('source_ids') or {}, known_source_id_tags(db_data)
        for tag, expected in wanted.items():
            actual = held.get(tag)
            group = tag == RELEASE_GROUP_TAG
            diffs.append({'field': 'MUSICBRAINZ RELEASE GROUP ID' if group else tag.replace('_', ' '),
                          'file_key': tag, 'file_value': str(actual or ''), 'db_value': str(expected),
                          'changed': (group_goes_in(held, wanted, db_data.get('musicbrainz_release_id')) if group
                                      else str(actual or '') != str(expected))})

    # The multi-value ARTISTS list (#587 convention), when the user writes it.
    # A matching display string says nothing about it: a credit healed into
    # two artists keeps "Camellia, Toby Fox" as its display with the default
    # separator, and only this row tells Re-tag the files are behind.
    db_artists = [str(n).strip() for n in (db_data.get('artists_list') or []) if str(n or '').strip()]
    if len(db_artists) > 1 and _multi_artist_write_enabled():
        file_artists = [str(n).strip() for n in (file_tags.get('artists') or [])
                        if str(n or '').strip()]
        diffs.append({
            'field': 'Artists',
            'file_key': 'artists',
            'file_value': '; '.join(file_artists),
            'db_value': '; '.join(db_artists),
            'changed': [n.casefold() for n in file_artists] != [n.casefold() for n in db_artists],
        })

    # Cover art — special row
    diffs.append({
        'field': 'Cover Art',
        'file_key': 'cover_art',
        'file_value': 'Embedded' if file_tags.get('has_cover_art') else 'None',
        'db_value': 'Available' if db_data.get('thumb_url') else 'None',
        'changed': not file_tags.get('has_cover_art') and bool(db_data.get('thumb_url')),
    })

    return diffs


def diff_has_actionable_change(diff: List[Dict[str, Any]], embed_cover: bool = True) -> bool:
    """True if writing would actually change the file. #1052 — lets the batch
    write skip files the preview marks unchanged, touching only affected files.

    Mirrors the preview's ``has_changes`` (any diff row ``changed``) with one
    refinement: a cover-only difference counts only when cover embedding is on,
    since with it off the writer wouldn't touch the file for that alone.
    """
    for d in diff:
        if not d.get('changed'):
            continue
        if d.get('file_key') == 'cover_art' and not embed_cover:
            continue
        return True
    return False


def download_cover_art(cover_url: str) -> Optional[Tuple[bytes, str]]:
    """
    Download cover art once. Returns (image_data, mime_type) or None on failure.
    Call this once per album, then pass the result to write_tags_to_file for each track.

    Delegates to ``core.metadata.artwork._fetch_art_bytes`` so the enhanced-
    library-view "Write Tags to File" feature embeds the same highest-
    resolution cover the auto post-process flow does — Spotify master
    (~2000px), iTunes 3000×3000, and Deezer 1900×1900 — with the same
    one-level fallback to the original size if the CDN refuses the upgrade.
    """
    if not cover_url:
        return None
    from core.metadata.artwork import _fetch_art_bytes

    image_data, mime_type = _fetch_art_bytes(cover_url)
    return (image_data, mime_type) if image_data else None


def write_tags_to_file(file_path: str, db_data: Dict[str, Any],
                       embed_cover: bool = True,
                       cover_url: Optional[str] = None,
                       cover_data: Optional[Tuple[bytes, str]] = None,
                       force_locked: bool = False,
                       keep_version_titles: bool = False) -> Dict[str, Any]:
    """
    Write DB metadata into audio file tags. Only writes fields that have DB values.
    Returns { success, written_fields, error }

    For cover art, pass either:
    - cover_url: downloads art on-the-fly (fine for single track)
    - cover_data: (image_bytes, mime_type) tuple from download_cover_art() (preferred for batch)
    """
    if not file_path or not os.path.exists(file_path):
        return {'success': False, 'error': 'File not found'}

    ext = os.path.splitext(file_path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        return {'success': False, 'error': f'Unsupported format: {ext}'}

    try:
        audio = MutagenFile(file_path)
        if audio is None:
            return {'success': False, 'error': 'Could not open file with Mutagen'}

        # Ensure tags exist
        if audio.tags is None:
            audio.add_tags()

        _locked_snapshot = {}
        if not force_locked:
            from core.metadata.common import get_mutagen_symbols as _get_sym
            from core.metadata.field_locks import locked_fields_for_file, snapshot_locked_fields
            _held_locks = locked_fields_for_file(file_path, track_id=db_data.get('track_id'))
            if _held_locks:
                _sym = _get_sym()
                if _sym:
                    _locked_snapshot = snapshot_locked_fields(audio, _sym, _held_locks)
                if 'cover_art' in _held_locks:
                    embed_cover = False

        written = []

        # Build metadata dict from DB data
        title = db_data.get('title')
        artist = db_data.get('track_artist') or db_data.get('artist_name')  # Per-track artist for compilations/DJ mixes
        album = db_data.get('album_title')
        album_artist = db_data.get('artist_name')  # Album artist stays as the album-level artist

        # #800 — never overwrite a real value already in the file with a
        # placeholder DB value (Various Artists / [Unknown Album] / …). A
        # mis-grouped track sits under such a record; writing it would destroy
        # the file's correct tags. Reads the file's current values and skips
        # only the placeholder-over-real fields (legit values, incl. a genuine
        # compilation's Various Artists, still write — see guard docstring).
        try:
            _current = read_file_tags(file_path)
        except Exception:
            _current = {}
        if not _current.get('error'):
            title = guard_placeholder_overwrite(title, _current.get('title'))
            artist = guard_placeholder_overwrite(artist, _current.get('artist'))
            album = guard_placeholder_overwrite(album, _current.get('album'))
            album_artist = album_artist_to_write(db_data, _current.get('album_artist'), artist)
            if keep_version_titles and keeps_version_title(_current.get('title'), title, db_data):
                title = None

        # Phase 9 (#2420, #2426): never write placeholder identity strings even into
        # empty tags, and never write invalid/invented release dates.
        from core.metadata.tag_guards import (
            is_placeholder_value,
            is_valid_release_date,
            normalize_unicode_nfc,
        )
        title = None if (title is not None and is_placeholder_value('title', title)) else normalize_unicode_nfc(title)
        artist = None if (artist is not None and is_placeholder_value('artist', artist)) else normalize_unicode_nfc(artist)
        album = None if (album is not None and is_placeholder_value('album', album)) else normalize_unicode_nfc(album)
        album_artist = None if (album_artist is not None and is_placeholder_value('album_artist', album_artist)) else normalize_unicode_nfc(album_artist)

        # Prefer the full release_date (e.g. 2023-09-01) when the DB has one;
        # fall back to the year-only int. _date_to_write() then writes the full
        # date and still preserves an equally-specific existing file date (#824).
        year = db_data.get('release_date') or db_data.get('year')
        if year is not None and not is_valid_release_date(year):
            year = None
        genres = db_data.get('genres')
        track_num = db_data.get('track_number')
        total_tracks = db_data.get('track_count')
        disc_num = db_data.get('disc_number')
        bpm = db_data.get('bpm')
        # a file that counts the whole album keeps its total (total_is_settled)
        if not _current.get('error') and total_is_settled(
                'total_tracks', _current.get('total_tracks'), total_tracks, db_data):
            total_tracks = _current.get('total_tracks')

        # #2332: "Holiday" rides along when the setting is on (a no-op off,
        # and when it is already there)
        from core.holiday_music import tag_genres
        genres = tag_genres(genres, {'title': title, 'album': album, 'artist': album_artist or artist},
                            borrowed=bool(db_data.get('genres_from_artist')))

        # Genre: list → comma string
        genre_str = None
        if genres:
            if isinstance(genres, list):
                genre_str = ', '.join(genres) if genres else None
            elif isinstance(genres, str):
                genre_str = genres

        # Same guard build_tag_diff's preview applies: don't narrow a
        # richer existing genre tag down to a DB value that's a pure
        # subset of it (prevents a generic parent genre like "Pop" from
        # clobbering a real multi-genre tag). Without this, a batch write
        # (gated on build_tag_diff's verdict) would skip the file, while a
        # single-track write — which calls this function directly — would
        # still overwrite it, silently disagreeing with what the preview
        # told the user.
        if genre_str and not _current.get('error'):
            existing_genre = _current.get('genre')
            if genre_write_value_is_subset_of_existing(existing_genre, genre_str):
                # leave the file's richer genre exactly as it is, values and
                # format alike: rewriting it would split or join it, which
                # the preview promised not to do
                genre_str = None

        # Multi-value artist support — issue #587. Caller can pass
        # `artists_list` (per-track list of contributor names) and the
        # writer respects the user's `metadata_enhancement.tags.write_multi_artist`
        # config the same way the post-download enrichment pipeline does.
        # When the setting is on AND the list has >1 entry:
        #   - ID3 keeps TPE1 as the joined display string (already in `artist`)
        #     and writes a separate TXXX:Artists frame with the list
        #   - Vorbis writes an `artists` multi-value key alongside `artist`
        #   - MP4 writes \xa9ART as the list when on, single string when off
        # When OFF or the list is empty/single — same single-string write
        # as before. Backward compatible for callers that don't pass it.
        artists_list = _resolve_artists_list_for_write(db_data)

        written = []
        if isinstance(audio.tags, ID3) or isinstance(audio, (FLAC, OggVorbis, MP4)) \
                or type(audio).__name__ == 'OggOpus':
            written = _write_fields(audio, title, artist, album_artist, album,
                                    year, genre_str, track_num, total_tracks,
                                    disc_num, bpm, artists_list=artists_list)

        total_discs = db_data.get('total_discs')
        if disc_num is not None and total_discs:
            if isinstance(audio.tags, ID3):
                audio.tags.add(TPOS(encoding=3, text=[f'{disc_num}/{total_discs}']))
            elif isinstance(audio, MP4):
                audio['disk'] = [(disc_num, total_discs)]
            else:
                audio['disctotal'] = [str(total_discs)]
                audio['totaldiscs'] = [str(total_discs)]

        # Embed already-known source IDs (Spotify / iTunes / MusicBrainz) from
        # db_data, reusing the canonical import-time frame writer — no API
        # re-fetch. Only fires when db_data carries id keys, so the plain
        # "write the core tags" callers are unaffected.
        _src_meta = {k: db_data[k] for k in (
            'source', 'source_track_id', 'source_album_id', 'source_artist_id',
            'spotify_track_id', 'spotify_album_id', 'spotify_artist_id',
            'itunes_track_id', 'itunes_album_id', 'itunes_artist_id',
            'musicbrainz_recording_id', 'musicbrainz_release_id', 'musicbrainz_release_group_id',
            'known_source_ids',
        ) if db_data.get(k)}
        if _src_meta:
            try:
                from core.metadata.source import embed_known_source_ids
                if embed_known_source_ids(audio, _src_meta):
                    written.append('source_ids')
            except Exception as e:
                logger.debug("source-id embed skipped for %s: %s", file_path, e)

        from core.metadata.musicbrainz_tags import write_tag
        from core.metadata.common import get_mutagen_symbols
        symbols = get_mutagen_symbols()
        if symbols:
            for key, tag in [('style', 'STYLE'), ('mood', 'MOOD'), ('copyright', 'COPYRIGHT'), ('isrc', 'ISRC'), ('lyrics', 'LYRICS')]:
                value = db_data.get(key)
                if value not in (None, ''):
                    write_tag(audio, tag, value, symbols)
                    written.append(key)
            # the original date the diff compares, by its precision rule
            original = db_data.get('original_date')
            if original not in (None, ''):
                from core.metadata.musicbrainz_tags import read_tag
                existing = read_tag(audio, 'ORIGINALDATE', symbols) or read_tag(audio, 'ORIGINALYEAR', symbols)
                value = _date_to_write(existing, original)
                if value != str(existing or ''):
                    set_tag_fields(audio, {'original_date': value})
                    written.append('original_date')

        # Embed cover art if requested
        if embed_cover:
            art_ok = False
            if cover_data:
                # Use pre-downloaded art (batch mode)
                art_ok = _embed_cover_art_data(audio, cover_data[0], cover_data[1])
            elif cover_url:
                # Download on-the-fly (single track mode)
                art_ok = _embed_cover_art(audio, cover_url)
            if art_ok:
                written.append('cover_art')

        if _locked_snapshot:
            from core.metadata.common import get_mutagen_symbols as _get_sym
            from core.metadata.field_locks import restore_locked_fields
            _sym = _get_sym()
            if _sym:
                restore_locked_fields(audio, _sym, _locked_snapshot)

        # Save — atomically (#819): write into a temp copy + atomic replace so an
        # interrupted/OOM-killed save can never truncate the user's file. Same
        # format kwargs as before, just routed through the shared atomic helper.
        from types import SimpleNamespace
        from core.metadata.common import save_audio_file
        # iss29-E07: a False here means the integrity check aborted the swap —
        # the original is untouched and NOTHING was written. Reporting success
        # made lib2's "Write Tags" count the file as written and persist a tag
        # snapshot for content the file does not contain, so the tag-gap cell
        # showed the gap forever with no way to act on it.
        if not save_audio_file(audio, SimpleNamespace(ID3=ID3, FLAC=FLAC, File=MutagenFile)):
            return {
                'success': False,
                'error': 'Atomic save aborted by the audio integrity check — tags not written',
            }

        return {'success': True, 'written_fields': written}

    except PermissionError:
        return {'success': False, 'error': 'Permission denied — file may be in use'}
    except Exception as e:
        logger.error(f"Error writing tags to {file_path}: {e}")
        return {'success': False, 'error': str(e)}


# ── Format-specific writers ──


def _resolve_artists_list_for_write(db_data: Dict[str, Any]) -> Optional[List[str]]:
    """Pull a multi-value artists list from db_data when caller supplied one.

    Accepts either ``artists_list`` (list of names) or ``artists`` (same
    shape — kept for symmetry with the post-process pipeline's
    ``_artists_list`` field). Drops empty / non-string entries. Returns
    ``None`` when no list was supplied so format writers can branch on
    "single-string only" vs "multi-value too".
    """
    raw = db_data.get('artists_list') or db_data.get('artists') or db_data.get('_artists_list')
    if not raw:
        return None
    if not isinstance(raw, (list, tuple)):
        return None
    cleaned = []
    for entry in raw:
        if isinstance(entry, str):
            text = entry.strip()
            if text:
                cleaned.append(text)
    return cleaned or None


def _multi_artist_write_enabled() -> bool:
    """Read the same config flag the enrichment pipeline reads, so the
    repair-path retag respects the user's choice."""
    try:
        from core.settings import config_manager
        return bool(config_manager.get('metadata_enhancement.tags.write_multi_artist', False))
    except Exception:
        return False


def _date_to_write(existing: Optional[str], year) -> str:
    """Keep a more-specific file date when it agrees with the catalogue's
    known year or month (#824). A conflicting year, month, or day is still
    corrected, and an empty file date receives the catalogue value."""
    year_str = str(year)
    if existing:
        existing = str(existing).strip()
        if len(existing) > 4 and len(year_str) >= 4 and existing[:4] == year_str[:4]:
            if _normalize_date_str(existing) == _normalize_date_str(year_str):
                return existing
            # A partial date cannot correct a day it does not specify, and the
            # first of January is what a bare year is padded to.
            # Full dates still win over conflicting (even longer) timestamps.
            if len(year_str) <= 4 or year_str.endswith('-01-01'):
                return existing
            if (re.fullmatch(r'\d{4}-(?:0[1-9]|1[0-2])', year_str)
                    and existing.startswith(year_str + '-')):
                return existing
    return year_str


def _feat_in_title_enabled() -> bool:
    try:
        from core.settings import config_manager
        return bool(config_manager.get('metadata_enhancement.tags.feat_in_title', False))
    except Exception:
        return False


def _write_fields(audio, title, artist, album_artist, album, year, genre,
                  track_num, total_tracks, disc_num, bpm,
                  artists_list: Optional[List[str]] = None) -> List[str]:
    """the re-tagger's core fields, in any container.

    this was three functions, one per container, each a copy of the download
    tagger's own three. they had drifted from it: an M4A's artist atom took
    the whole artist list even with feat_in_title on (guests in the title AND
    the artist), and got no ARTISTS list. every write now goes through the
    one table the download tagger uses (core/metadata/tagfields.py), so a
    re-tag writes a file the way a download does."""
    from core.metadata import tagfields
    from core.metadata.common import get_mutagen_symbols
    from core.metadata.track_number_format import track_number_known
    symbols = get_mutagen_symbols()
    kind = tagfields.container(audio, symbols)
    put = lambda name, value: tagfields.write(audio, symbols, name, value)  # noqa: E731
    written = []
    if title:
        put('title', title)
        written.append('title')
    if artist:
        # the artist tag is the joined display string; with write_multi_artist
        # the per-artist list goes beside it (TXXX:Artists / ARTISTS, the
        # Picard convention). an M4A's artist atom holds the list itself
        # (#587), except with feat_in_title, where the guests are in the title.
        multi = bool(artists_list and len(artists_list) > 1 and _multi_artist_write_enabled())
        display = [artist]
        if multi and kind == 'mp4' and not _feat_in_title_enabled():
            display = list(artists_list)
        put('artist', display)
        written.append('artist')
        if multi:
            put('artists', list(artists_list))
            written.append('artists_multi')
    if album_artist:
        put('album_artist', album_artist)
        written.append('album_artist')
    if album:
        put('album', album)
        written.append('album')
    if year is not None:
        existing = tagfields.read(audio, symbols, 'date')
        date_val = _date_to_write(existing[0] if existing else None, year)
        put('date', date_val)
        written.append('year')
        # an ORIGINALDATE already in the file gets this date's precision when
        # it's the same year (2020 -> 2020-03-14, #2426). one is never made
        # from this release's own date: a 2020 remaster of a 1975 album would
        # claim 2020 as its original, and the filled field would keep a right
        # date found later out. DATE above carries the full date players read
        try:
            from core.metadata import musicbrainz_tags
            date_str = str(date_val).strip()
            existing_orig = str(musicbrainz_tags.read_tag(audio, 'ORIGINALDATE', symbols) or '').strip()
            if (existing_orig and date_str[:4].isdigit()
                    and existing_orig[:4] == date_str[:4] and len(date_str) > len(existing_orig)):
                musicbrainz_tags.write_tag(audio, 'ORIGINALDATE', date_str, symbols)
                musicbrainz_tags.write_tag(audio, 'ORIGINALYEAR', date_str[:4], symbols)
        except Exception as exc:  # noqa: BLE001
            logger.debug("ORIGINALDATE write skipped: %s", exc)
    if genre:
        put('genre', _genre_frame_values(genre))
        written.append('genre')
    if track_num is not None and track_number_known(track_num):
        # (a 0 is the database's "position unknown": no number is written
        # for it, as the download tagger writes none)
        tagfields.write_track_position(audio, symbols, track_num, total_tracks)
        written.append('track_number')
    if disc_num is not None:
        tagfields.write_disc_position(audio, symbols, disc_num, None)
        written.append('disc_number')
    stored_bpm = _stored_bpm(bpm)
    if stored_bpm is not None:
        put('bpm', stored_bpm)
        written.append('bpm')
    return written


def _embed_cover_art(audio, cover_url: str) -> bool:
    """Download and embed cover art from URL (single-track convenience)."""
    try:
        result = download_cover_art(cover_url)
        if not result:
            return False
        return _embed_cover_art_data(audio, result[0], result[1])
    except Exception as e:
        logger.error(f"Error embedding cover art: {e}")
        return False


def _embed_cover_art_data(audio, image_data: bytes, mime_type: str) -> bool:
    """Embed pre-downloaded cover art bytes into an audio file object."""
    try:
        if not image_data:
            return False

        # the cover as what its bytes are (an image/jpg JPEG and every WebP
        # went into an M4A marked PNG), a JPEG in place of a WebP, and its real
        # size in a FLAC block instead of a made-up 640x640: the same helpers
        # the download tagger uses (core/metadata/cover_art.py)
        from core.metadata.common import get_config_manager, get_mutagen_symbols
        from core.metadata.cover_art import (
            flac_picture, mp4_cover, ogg_picture_comment, prepare_embedded_cover,
        )
        symbols = get_mutagen_symbols()
        # Code default is 0 (preserve original size for existing installs); fresh
        # installs get 1400 from core/settings.py defaults.
        raw_max = get_config_manager().get("metadata_enhancement.embed_art_max_size", 0)
        try:
            max_px = 0 if raw_max is None else int(raw_max)
        except (TypeError, ValueError):
            max_px = 0
        image_data, mime_type = prepare_embedded_cover(image_data, mime_type, max_px=max_px)

        if isinstance(audio.tags, ID3):
            audio.tags.delall('APIC')
            audio.tags.add(APIC(encoding=3, mime=mime_type, type=3, desc='Cover', data=image_data))
        elif isinstance(audio, FLAC):
            audio.clear_pictures()
            audio.add_picture(flac_picture(symbols, image_data, mime_type))
        elif isinstance(audio, MP4):
            audio['covr'] = [mp4_cover(symbols, image_data, mime_type)]
        elif isinstance(audio, (OggVorbis, OggOpus)):
            audio['metadata_block_picture'] = [ogg_picture_comment(symbols, image_data, mime_type)]
        else:
            return False

        return True
    except Exception as e:
        logger.error(f"Error embedding cover art data: {e}")
        return False


# ── Helpers ──

def _genre_read(values) -> tuple:
    """A file's genre as one comparable string, and how many values it is
    stored as. A multi-value genre tag (one value per genre) used to read as
    its FIRST genre only, so every check saw it as narrower than the catalogue
    and a retag folded it back into one joined string."""
    parts = [str(v).strip() for v in (values or []) if str(v).strip()]
    if not parts:
        return None, 0
    return ', '.join(parts), len(parts)


def _genre_frame_values(genre) -> list:
    """What a writer puts in the genre field: one value per genre when the
    user writes multi-value tags (the setting the download pipeline already
    honours), else the single joined string as before."""
    from core.metadata.multi_value import genre_values
    return genre_values(genre, _multi_artist_write_enabled())


def _id3_text(tags, frame_id: str) -> Optional[str]:
    frames = tags.getall(frame_id)
    if frames and frames[0].text:
        return str(frames[0].text[0])
    return None


def _vorbis_first(audio, key: str) -> Optional[str]:
    vals = audio.get(key, [])
    return vals[0] if vals else None


def _mp4_first(audio, key: str) -> Optional[str]:
    vals = audio.tags.get(key, []) if audio.tags else []
    return str(vals[0]) if vals else None


def _parse_track_num(val) -> Optional[int]:
    """Parse track number from '3/12' or '3' format."""
    if val is None:
        return None
    try:
        return int(str(val).split('/')[0])
    except (ValueError, IndexError):
        return None


def _artist_name_set(value) -> set:
    """the artists a tag names, spelling aside"""
    import re as _re
    from core.library2.importer import split_artist_credits
    from core.text.normalize import credit_name_key
    if isinstance(value, (list, tuple)):
        value = '; '.join(str(v) for v in value if v)
    # a <Vocal: Eliana> note is a credit role, never part of a name
    text = _re.sub(r'<[^<>]*>', '', str(value or ''))
    # a leading "The" and case are spelling too (#2217)
    return {n for n in (credit_name_key(p) for p in split_artist_credits(text)) if n}


def _same_artist_names(file_val, db_val) -> bool:
    """Do both sides name the same artists? "8ruki, Flee" and "8ruki; Flee",
    "Jim O’Rourke" and "Jim O'Rourke", "Tōru" and "Toru", and
    "Hiroyuki Sawano <Vocal: Eliana>" and "Hiroyuki Sawano" all did, and the
    re-tag job reported every one as a mismatch: 20k of 24k on one library."""
    try:
        names = _artist_name_set(file_val)
        return bool(names) and names == _artist_name_set(db_val)
    except Exception:  # noqa: BLE001 - a compare helper never breaks the diff
        return False


def _normalize_for_compare(val) -> str:
    """Normalize a value for comparison."""
    if val is None:
        return ''
    if isinstance(val, (list, tuple)):
        return ', '.join(str(v) for v in val) if val else ''
    # Normalize numeric types: 120.0 → '120', 120 → '120'
    if isinstance(val, float):
        # Non-finite floats (a file tag literally reading 'nan'/'inf'
        # parses to one via read_file_tags) have no int form — keep the
        # raw string instead of raising out of build_tag_diff (#1871).
        if not math.isfinite(val):
            return str(val)
        return str(int(val)) if val == int(val) else str(val)
    if isinstance(val, int):
        return str(val)
    return str(val).strip()
