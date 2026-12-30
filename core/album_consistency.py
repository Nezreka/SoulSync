"""Picard-style Album Consistency — after all tracks in an album batch finish
post-processing, pick ONE MusicBrainz release and overwrite album-level tags
on every file so they're consistent. Prevents media server album splits.
"""

import os
import re
import threading
from collections import Counter
from core.acceleration import ratio as sequence_ratio
from typing import Any, Dict, List, Optional

from mutagen import File as MutagenFile
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TALB, TPE2, TXXX
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.oggvorbis import OggVorbis
from mutagen.oggopus import OggOpus

from core.metadata.musicbrainz_tags import release_by_artist, track_title_agrees
from utils.logging_config import get_logger

logger = get_logger("album_consistency")

# Tags written to EVERY file (album-level, same value)
_ALBUM_LEVEL_TAGS = [
    'MUSICBRAINZ_RELEASE_ID',
    'MUSICBRAINZ_ALBUMCOMMENT',
    'MUSICBRAINZ_RELEASEGROUPID',
    'MUSICBRAINZ_ALBUMARTISTID',
    'RELEASETYPE',
    'RELEASESTATUS',
    'RELEASECOUNTRY',
    'ORIGINALDATE',
    'ORIGINALYEAR',
    'BARCODE',
    'MEDIA',
    'TOTALDISCS',
    'CATALOGNUMBER',
    'SCRIPT',
    'ASIN',
]

# a track joining the album on disk copies these from the folder. the date
# and label too: a late track that only took the ids kept the year and label
# of the release it was first tagged with, a 1980 single (#1618)
_ADOPTED_TAGS = _ALBUM_LEVEL_TAGS + ['DATE', 'LABEL']

# picard writes these as native id3 frames / an mp4 atom, not TXXX. taken from
# the table write_tag itself writes by (core/metadata/tagfields.py), so this
# reader can't fall behind it: its own copy knew only DATE and LABEL.
from core.metadata.musicbrainz_tags import _NATIVE_TAGS as _NATIVE_TAG_NAMES
from core.metadata.tagfields import FIELDS as _TAG_FIELDS

_NATIVE_ID3 = {t: _TAG_FIELDS[t.lower()].id3 for t in _NATIVE_TAG_NAMES if t != 'LYRICS'}
_NATIVE_MP4 = {t: _TAG_FIELDS[t.lower()].mp4 for t in _NATIVE_TAG_NAMES
               if t != 'LYRICS' and not _TAG_FIELDS[t.lower()].mp4.startswith('----:')}

# Vorbis comment keys (FLAC/OGG) — same as _ALBUM_LEVEL_TAGS (uppercase)
# ID3 TXXX desc mapping
_ID3_TXXX_MAP = {
    'MUSICBRAINZ_RELEASE_ID': 'MusicBrainz Album Id',
    'MUSICBRAINZ_ALBUMCOMMENT': 'MusicBrainz Album Comment',
    'MUSICBRAINZ_RELEASEGROUPID': 'MusicBrainz Release Group Id',
    'MUSICBRAINZ_ALBUMARTISTID': 'MusicBrainz Album Artist Id',
    'MUSICBRAINZ_RELEASETRACKID': 'MusicBrainz Release Track Id',
    'RELEASETYPE': 'MusicBrainz Album Type',
    'RELEASESTATUS': 'MusicBrainz Album Status',
    'RELEASECOUNTRY': 'MusicBrainz Album Release Country',
    'ORIGINALDATE': 'ORIGINALDATE',
    'ORIGINALYEAR': 'originalyear',
    'BARCODE': 'BARCODE',
    'MEDIA': 'MEDIA',
    'TOTALDISCS': 'TOTALDISCS',
    'CATALOGNUMBER': 'CATALOGNUMBER',
    'SCRIPT': 'SCRIPT',
    'ASIN': 'ASIN',
}

# MP4 freeform keys
_MP4_KEY_PREFIX = '----:com.apple.iTunes:'

# ── Picard-style release preference scoring ──
# Preferred countries (higher = better). US/GB/XW(worldwide) are most common
# for English-language music. XE = Europe-wide.
_COUNTRY_SCORES = {
    'US': 10, 'XW': 10, 'GB': 8, 'XE': 7, 'CA': 6, 'AU': 5, 'DE': 4,
    'FR': 4, 'JP': 3, 'NL': 3, 'SE': 3, 'IT': 2,
}

# Preferred formats (higher = better). Digital/CD are the standard;
# vinyl and cassette are niche reissues that often differ from the
# canonical tracklist.
_FORMAT_SCORES = {
    'Digital Media': 10, 'CD': 9, 'Enhanced CD': 8,
    'SACD': 7, 'Hybrid SACD': 7, 'Blu-spec CD': 7,
    'Vinyl': 3, '12" Vinyl': 3, '7" Vinyl': 2,
    'Cassette': 1,
}

# Release status preference
_STATUS_SCORES = {
    'Official': 10, 'Promotion': 5, 'Bootleg': 1, 'Pseudo-Release': 1,
}


def _score_release(
    release: dict,
    expected_track_count: int,
    target_barcode: Optional[str] = None,
    *,
    preferred_script: Optional[str] = None,
) -> float:
    """Score a MusicBrainz release for preference ranking.

    Higher score = better candidate. Factors:
    - Target barcode match (highest priority — exact commercial digital edition)
    - Track count match (most important — wrong count is wrong release)
    - Release status (Official > Promo > Bootleg)
    - Country preference (US/worldwide > regional)
    - Format preference (Digital/CD > Vinyl > Cassette)
    - Has barcode (sign of a real commercial release)
    - Penalize releases with no media info (incomplete data)
    """
    score = 0.0

    # Exact barcode match (+50 points — strongly prefer the commercial edition matching our metadata)
    if target_barcode and release.get('barcode'):
        clean_target = re.sub(r'[^0-9]', '', str(target_barcode)).strip()
        clean_rel = re.sub(r'[^0-9]', '', str(release.get('barcode', ''))).strip()
        if clean_target and clean_rel and (clean_target == clean_rel or clean_target.endswith(clean_rel) or clean_rel.endswith(clean_target)):
            score += 50

    # Track count match (0-40 points, biggest factor)
    media = release.get('media', [])
    mb_track_count = sum(len(m.get('tracks') or m.get('track-list', []))
                         for m in media)
    track_diff = abs(mb_track_count - expected_track_count)
    if track_diff == 0:
        score += 40
    elif track_diff <= 1:
        score += 30
    elif track_diff <= 2:
        score += 20
    elif track_diff <= 5:
        score += 10
    # else: 0 points

    # Status (0-10 points; when preferred_script is english/romanised, a matching
    # Pseudo-Release outranks the original-script Official release so the user gets
    # translated/romanised track titles).
    status = release.get('status', '')
    from core.metadata.script_preference import (
        get_preferred_script,
        normalize_script_preference,
        release_matches_preferred_script,
    )
    script_pref = (
        normalize_script_preference(preferred_script)
        if preferred_script is not None
        else get_preferred_script()
    )
    if (
        script_pref in ('english', 'romanised')
        and status == 'Pseudo-Release'
        and release_matches_preferred_script(release, script_pref)
    ):
        score += 18
    else:
        score += _STATUS_SCORES.get(status, 2)
        if script_pref in ('english', 'romanised') and release_matches_preferred_script(release, script_pref):
            score += 4

    # Country (0-10 points)
    country = release.get('country', '')
    score += _COUNTRY_SCORES.get(country, 1)

    # Format from first medium (0-10 points)
    if media:
        fmt = media[0].get('format', '')
        score += _FORMAT_SCORES.get(fmt, 4)
    else:
        score -= 5  # No media info = suspect

    # Barcode (0-3 points) — real commercial releases have barcodes
    if release.get('barcode'):
        score += 3

    # Date completeness (0-2 points) — prefer releases with full dates
    date = release.get('date', '')
    if len(date) >= 10:
        score += 2  # Full YYYY-MM-DD
    elif len(date) >= 4:
        score += 1  # Year only

    return score


def _normalize_title(s):
    """Normalize a title for comparison."""
    import re
    if not s:
        return ''
    s = s.lower().strip()
    s = re.sub(r'\s*[\(\[].*?[\)\]]\s*', ' ', s)  # Strip parentheticals/brackets
    s = re.sub(r'[^\w\s]', '', s)  # Strip punctuation
    return ' '.join(s.split())


def _credited_to(release, artist_name, mb_service, memo):
    """release_by_artist, with the artist's musicbrainz id: a credit in another
    script ("宇多田ヒカル" for "Hikaru Utada") only matches by id, and a credit
    with the same name but another id is a different band. the id lookup is
    cached (memo, and match_artist's own cache)."""
    if 'mbid' not in memo:
        try:
            memo['mbid'] = (mb_service.match_artist(artist_name) or {}).get('mbid')
        except Exception as e:  # noqa: BLE001 - no id means names only
            logger.debug("match_artist for release check failed: %s", e)
            memo['mbid'] = None
    return release_by_artist(release, artist_name, memo['mbid'], mbid_name=artist_name)


def _find_best_release(album_name, artist_name, track_count, mb_service, barcode: Optional[str] = None):
    """Search MusicBrainz for the best release matching this album.

    Uses Picard-style preference scoring: barcode match, track count match,
    release status, country (US/worldwide preferred), format (Digital/CD
    preferred), barcode presence, and date completeness. Deterministic —
    same inputs always produce the same release.
    """
    try:
        import re

        # Build search name variants
        search_names = [album_name]
        stripped = re.sub(
            r'\s*[\(\[]'
            r'[^)\]]*'
            r'(?:deluxe|expanded|remaster(?:ed)?|anniversary|special|collector|'
            r'limited|bonus|platinum|gold|super\s*deluxe|standard|edition)'
            r'[^)\]]*'
            r'[\)\]]',
            '', album_name, flags=re.IGNORECASE
        ).strip()
        stripped = re.sub(
            r'\s+(?:-\s+)?(?:deluxe|expanded|remaster(?:ed)?|anniversary|special|collector|'
            r'limited|bonus|platinum|gold|super\s*deluxe|standard)'
            r'(?:\s+(?:edition|version))?\s*$',
            '', stripped, flags=re.IGNORECASE
        ).strip()
        if stripped and stripped.lower() != album_name.lower():
            search_names.append(stripped)

        # Collect candidate release MBIDs from all search variants
        candidate_mbids = []

        # If barcode / UPC is provided, search by barcode first
        if barcode:
            try:
                if hasattr(mb_service.mb_client, 'search_release_by_barcode'):
                    barcode_results = mb_service.mb_client.search_release_by_barcode(barcode)
                    for br in (barcode_results or []):
                        br_id = br.get('id', '')
                        if br_id and br_id not in candidate_mbids:
                            candidate_mbids.append(br_id)
            except Exception as e:
                logger.debug("search_release_by_barcode failed: %s", e)

        for name in search_names:
            # Try cached match first
            match = mb_service.match_release(name, artist_name)
            if match and match.get('mbid') and match['mbid'] not in candidate_mbids:
                candidate_mbids.append(match['mbid'])

            # Also try direct search for more candidates
            try:
                search_results = mb_service.mb_client.search_release(name, artist_name, limit=5)
                for sr in (search_results or []):
                    sr_id = sr.get('id', '')
                    if sr_id and sr_id not in candidate_mbids:
                        candidate_mbids.append(sr_id)
            except Exception as e:
                logger.debug("search_release fallback failed: %s", e)

        if not candidate_mbids:
            logger.info(f"No MB release found for '{album_name}' by '{artist_name}'")
            return None

        # Fetch full release data for each candidate and score them
        best_release = None
        best_score = -1
        artist_memo = {}

        for mbid in candidate_mbids[:8]:  # Cap at 8 to limit API calls
            try:
                release = mb_service.mb_client.get_release(
                    mbid, includes=['recordings', 'release-groups', 'labels',
                                    'media', 'artist-credits']
                )
                if not release:
                    continue
                # a same-titled album by another band is not a worse candidate,
                # it's the wrong one: "Mammoth" by Mammoth Mammoth (#1426)
                if not _credited_to(release, artist_name, mb_service, artist_memo):
                    logger.info("Skipping release %s... '%s': not credited to '%s'",
                                mbid[:8], release.get('title'), artist_name)
                    continue

                score = _score_release(release, track_count, target_barcode=barcode)

                if score > best_score:
                    best_score = score
                    best_release = release

            except Exception:
                continue

        if best_release:
            mb_count = sum(len(m.get('tracks') or m.get('track-list', []))
                          for m in best_release.get('media', []))
            logger.info(
                f"Selected release '{best_release.get('title')}' "
                f"({best_release.get('id', '')[:8]}...) — "
                f"score={best_score:.0f}, tracks={mb_count}, "
                f"country={best_release.get('country', '?')}, "
                f"format={best_release.get('media', [{}])[0].get('format', '?')}, "
                f"status={best_release.get('status', '?')}"
            )

        return best_release

    except Exception as e:
        logger.error(f"Error finding best release for '{album_name}': {e}")
        return None


def _resolve_album_release(album_name, artist_name, track_count, mb_service, barcode: Optional[str] = None):
    """Resolve ONE MusicBrainz release for the album, PINNED across runs.

    The bug this fixes (#999-adjacent, Meshuggah "Catch Thirtythree" split): an
    album with several close-scoring MB releases gets a DIFFERENT release picked
    by ``_find_best_release`` on different runs (candidate sets vary with MB API
    timeouts). Album consistency re-runs on every album-completeness / wishlist
    cycle and RE-TAGS, so tracks tagged on different runs ended up with different
    ``MUSICBRAINZ_ALBUMID`` values -> Navidrome split the album.

    So consult the persistent album->release-MBID cache FIRST — the same store
    per-track enrichment (``core/metadata/source.py``) already uses, whose whole
    purpose is "every track of the same album gets the same album MBID". On a hit
    we reuse that exact release forever; on a miss we score a fresh search and
    record the winner so the next run reuses it. Every cache/DB touch is
    defensive: any failure falls straight through to today's search behavior.
    """
    norm_key = artist_key = None
    try:
        from core.metadata.source import normalize_album_cache_key
        norm_key = normalize_album_cache_key(album_name)
        artist_key = (artist_name or "").lower().strip()
    except Exception:   # noqa: BLE001 - key derivation must never break tagging
        norm_key = artist_key = None

    # 1. Reuse a pinned release if this album has been resolved before.
    if norm_key and artist_key:
        try:
            from core.metadata import album_mbid_cache
            pinned = album_mbid_cache.lookup(norm_key, artist_key)
        except Exception:   # noqa: BLE001
            pinned = None
        if pinned:
            try:
                release = mb_service.mb_client.get_release(
                    pinned, includes=['recordings', 'release-groups', 'labels',
                                      'media', 'artist-credits'])
                if release and release.get('id') and _credited_to(release, artist_name, mb_service, {}):
                    logger.info("Album consistency reusing pinned release %s... for '%s'",
                                pinned[:8], album_name)
                    return release
                if release and release.get('id'):
                    logger.info("Pinned release %s... is not by '%s'; re-searching",
                                pinned[:8], artist_name)
            except Exception as e:   # noqa: BLE001 - fall through to a fresh search
                logger.debug("Pinned release %s fetch failed (%s); re-searching", pinned[:8], e)

    # 2. No usable pin — score a fresh search (today's behavior).
    release = _find_best_release(album_name, artist_name, track_count, mb_service, barcode=barcode)

    # 3. Pin the winner so every future run of this album reuses it.
    if release and release.get('id') and norm_key and artist_key:
        try:
            from core.metadata import album_mbid_cache
            album_mbid_cache.record(norm_key, artist_key, release['id'])
        except Exception as e:   # noqa: BLE001 - pinning is best-effort
            logger.debug("Album MBID pin record failed (%s)", e)
    return release


def _match_files_to_tracklist(file_infos, release):
    """Match downloaded files to MB release tracklist entries.
    Returns {file_path: mb_track_entry} for matched files."""
    # Build MB tracklist lookup: (disc, track) -> track entry
    mb_lookup = {}
    for medium in release.get('media', []):
        disc_num = medium.get('position', 1)
        for track in (medium.get('tracks') or medium.get('track-list', [])):
            pos = track.get('position', track.get('number', 0))
            try:
                pos = int(pos)
            except (ValueError, TypeError):
                continue
            mb_lookup[(disc_num, pos)] = track

    matched = {}
    unmatched = []

    # Pass 1: disc+track number match, if the title agrees. a slot alone pairs
    # "Mr. Ed" with another album's "500 Horsepower" (#1426)
    for fi in file_infos:
        key = (fi.get('disc_number', 1), fi.get('track_number', 1))
        if key in mb_lookup and track_title_agrees(fi.get('title'), mb_lookup[key]):
            matched[fi['path']] = mb_lookup[key]
        else:
            unmatched.append(fi)

    # Pass 2: title similarity for unmatched
    remaining_mb = {k: v for k, v in mb_lookup.items() if v not in matched.values()}
    for fi in unmatched:
        norm_title = _normalize_title(fi.get('title', ''))
        best_score = 0
        best_entry = None
        for _key, mb_track in remaining_mb.items():
            recording = mb_track.get('recording', {})
            mb_title = _normalize_title(recording.get('title', ''))
            if not mb_title:
                continue
            score = sequence_ratio(norm_title, mb_title)
            if score > best_score:
                best_score = score
                best_entry = mb_track
        if best_entry and best_score >= 0.70:
            matched[fi['path']] = best_entry
            # Remove from remaining so it's not double-matched
            remaining_mb = {k: v for k, v in remaining_mb.items() if v is not best_entry}

    return matched


def _write_tag_to_file(audio, tag_key, value):
    """Write a single custom tag to an audio file (Mutagen object)."""
    from core.metadata.common import get_mutagen_symbols, get_config_manager
    from core.metadata.source import SOURCE_TAG_CONFIG
    from core.metadata.musicbrainz_tags import write_tag
    cfg = get_config_manager()
    if cfg.get('musicbrainz.embed_tags', True) is False:
        return
    setting = SOURCE_TAG_CONFIG.get(tag_key)
    if setting and cfg.get(setting, True) is False:
        return
    symbols = get_mutagen_symbols()
    if symbols and value is not None:
        write_tag(audio, tag_key, value, symbols)


def _write_standard_tag(audio, tag_name, value):
    """Write album/albumartist standard tags."""
    if value is None:
        return
    try:
        if isinstance(audio.tags, ID3):
            if tag_name == 'album':
                audio.tags.delall('TALB')
                audio.tags.add(TALB(encoding=3, text=[value]))
            elif tag_name == 'albumartist':
                audio.tags.delall('TPE2')
                audio.tags.add(TPE2(encoding=3, text=[value]))
        elif isinstance(audio, (FLAC, OggVorbis, OggOpus)):
            audio[tag_name.upper()] = [value]
        elif isinstance(audio, MP4):
            tag_map = {'album': '\xa9alb', 'albumartist': 'aART'}
            key = tag_map.get(tag_name)
            if key:
                audio[key] = [value]
    except Exception as e:
        logger.debug(f"Failed to write standard tag {tag_name}: {e}")


def _atomic_save(audio):
    """Persist tag changes through the atomic + audio-integrity-verified saver
    (#819/#1000): write into a temp copy, verify the audio is byte-for-byte
    intact, then swap — so a consistency tag write can never truncate or corrupt
    a library file. Aborts (leaves the original untouched) if the write would
    damage the audio."""
    from core.metadata.common import save_audio_file, get_mutagen_symbols
    return save_audio_file(audio, get_mutagen_symbols())


# Audio extensions we consider when looking for an album's existing tracks.
_AUDIO_EXTS = {'.flac', '.mp3', '.m4a', '.mp4', '.ogg', '.oga', '.opus', '.wav', '.aiff', '.aif'}


def _read_tag_from_file(audio, tag_key):
    """Read a single custom album-level tag (mirror of _write_tag_to_file)."""
    from core.metadata.source import ID3_TAG_MAP, VORBIS_TAG_MAP, MP4_TAG_MAP
    try:
        if isinstance(audio.tags, ID3):
            frame, desc = ID3_TAG_MAP.get(tag_key, ('TXXX', tag_key))
            frame = _NATIVE_ID3.get(tag_key, frame)
            if frame != 'TXXX':
                vals = audio.tags.getall(frame)
                if vals and vals[0].text:
                    return str(vals[0].text[0])
            for name in (desc, _ID3_TXXX_MAP.get(tag_key, tag_key)):
                vals = audio.tags.getall('TXXX:' + str(name))
                if vals and vals[0].text:
                    return str(vals[0].text[0])
        elif isinstance(audio, (FLAC, OggVorbis, OggOpus)):
            vals = audio.get(VORBIS_TAG_MAP.get(tag_key, tag_key)) or audio.get(tag_key)
            return str(vals[0]) if vals else None
        elif isinstance(audio, MP4):
            if tag_key in _NATIVE_MP4:
                vals = audio.get(_NATIVE_MP4[tag_key])
                return str(vals[0]) if vals else None
            key = _MP4_KEY_PREFIX + MP4_TAG_MAP.get(tag_key, tag_key)
            vals = audio.get(key)
            if vals:
                return bytes(vals[0]).decode('utf-8', 'ignore')
    except Exception:
        return None
    return None


def _delete_tag_from_file(audio, tag_key):
    """drop one album-level tag, under every key _read_tag_from_file looks at."""
    # no per-tag setting gate: this only drops a value left from the release
    # the file came from. turning a tag's embedding off means "don't write
    # it", not "keep a catalog number that names the wrong release"
    from core.metadata.source import ID3_TAG_MAP, VORBIS_TAG_MAP, MP4_TAG_MAP
    from core.metadata.common import get_config_manager
    if get_config_manager().get('musicbrainz.embed_tags', True) is False:
        return
    try:
        if isinstance(audio.tags, ID3):
            frame, desc = ID3_TAG_MAP.get(tag_key, ('TXXX', tag_key))
            frame = _NATIVE_ID3.get(tag_key, frame)
            if frame != 'TXXX':
                audio.tags.delall(frame)
            for name in (desc, _ID3_TXXX_MAP.get(tag_key, tag_key)):
                audio.tags.delall('TXXX:' + str(name))
        elif isinstance(audio, (FLAC, OggVorbis, OggOpus)):
            for key in {VORBIS_TAG_MAP.get(tag_key, tag_key), tag_key}:
                if key in audio:
                    del audio[key]
        elif isinstance(audio, MP4):
            audio.pop(_NATIVE_MP4.get(tag_key) or _MP4_KEY_PREFIX + MP4_TAG_MAP.get(tag_key, tag_key), None)
    except Exception as e:
        logger.debug(f"Failed to delete tag {tag_key}: {e}")


def _native_tag_policy(path):
    """Read existing Library-v2 manual/pin policy; never refresh or write it."""
    from contextlib import closing
    from database.music_database import get_database
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
    from core.library2.metadata_overrides import get_field_overrides
    from core.library2.validation import edition_reference

    db = get_database()
    if is_hand_tagged_path(path, hand_tagged_path_keys(db)):
        return True, set()
    protected = set()
    fields = {'title': 'ALBUM', 'release_date': 'DATE', 'year': 'DATE',
              'album_type': 'RELEASETYPE', 'label': 'LABEL', 'barcode': 'BARCODE',
              'country': 'RELEASECOUNTRY', 'status': 'RELEASESTATUS'}
    with closing(db._get_connection()) as conn:
        rows = conn.execute(
            "SELECT t.id, t.album_id, al.primary_artist_id, al.canonical_locked "
            "FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id "
            "JOIN lib2_albums al ON al.id=t.album_id "
            "WHERE f.path=? AND COALESCE(f.file_state,'active')='active'", (str(path),)).fetchall()
        for row in rows:
            if row['canonical_locked']:
                return True, set()
            reference = edition_reference(conn, row['id'], {})
            for kind, entity_id in [('release_group', row['album_id']),
                                    ('release_edition', reference.get('edition_id'))]:
                if entity_id:
                    overrides = get_field_overrides(conn, entity_type=kind, entity_id=entity_id)
                    protected.update(fields[k] for k in overrides if k in fields)
            if row['primary_artist_id'] and 'name' in get_field_overrides(
                    conn, entity_type='artist', entity_id=row['primary_artist_id']):
                protected.add('ALBUMARTIST')
    return False, protected


def _apply_adopted_tags(audio, adopt_tags, adopt_album, adopt_artist, protected=()):
    """write the folder's album-level tags onto a new file. a file moving to the
    folder's release also loses the album fields the folder doesn't carry: they
    belong to the release it was tagged with first (that single's catalog number)."""
    from core.metadata.common import get_config_manager
    folder_release = adopt_tags.get('MUSICBRAINZ_RELEASE_ID')
    own_release = _read_tag_from_file(audio, 'MUSICBRAINZ_RELEASE_ID')
    if (folder_release and own_release and own_release != folder_release
            and get_config_manager().get('musicbrainz.embed_tags', True) is not False):
        for tag_key in _ADOPTED_TAGS:
            if tag_key not in adopt_tags and tag_key not in protected:
                _delete_tag_from_file(audio, tag_key)
    for tag_key, value in adopt_tags.items():
        if tag_key not in protected:
            _write_tag_to_file(audio, tag_key, value)
    if adopt_album and 'ALBUM' not in protected:
        _write_standard_tag(audio, 'album', adopt_album)
    if adopt_artist and 'ALBUMARTIST' not in protected:
        _write_standard_tag(audio, 'albumartist', adopt_artist)


def _read_standard_tag(audio, tag_name):
    """Read album/albumartist (mirror of _write_standard_tag)."""
    try:
        if isinstance(audio.tags, ID3):
            frame = 'TALB' if tag_name == 'album' else 'TPE2'
            vals = audio.tags.getall(frame)
            return str(vals[0].text[0]) if vals and vals[0].text else None
        elif isinstance(audio, (FLAC, OggVorbis, OggOpus)):
            vals = audio.get(tag_name.upper()) or audio.get(tag_name)
            return str(vals[0]) if vals else None
        elif isinstance(audio, MP4):
            key = {'album': '\xa9alb', 'albumartist': 'aART'}.get(tag_name)
            vals = audio.get(key) if key else None
            return str(vals[0]) if vals else None
    except Exception:
        return None
    return None


def _sibling_files(file_infos) -> List[str]:
    """The album's pre-existing tracks: audio files sharing a folder with the
    new files but NOT themselves in file_infos."""
    new_paths = {os.path.normpath(fi['path']) for fi in file_infos if fi.get('path')}
    folders = {os.path.dirname(p) for p in new_paths}
    siblings = []
    for folder in folders:
        if not folder:
            continue
        try:
            entries = os.listdir(folder)
        except OSError:
            continue
        for name in entries:
            full = os.path.normpath(os.path.join(folder, name))
            if full in new_paths:
                continue
            if os.path.splitext(name)[1].lower() in _AUDIO_EXTS and os.path.isfile(full):
                siblings.append(full)
    return siblings


def _adopt_album_tags_from_siblings(file_infos):
    """When this album already has tracks on disk, derive the album-level tags to
    write onto the NEW files from those existing siblings (majority value per
    field). Returns (album_tags, album_name, album_artist) or None when there are
    no siblings / nothing worth adopting — the caller then falls back to the
    MusicBrainz release path. Existing files are only READ here, never written."""
    from collections import Counter

    siblings = _sibling_files(file_infos)
    if not siblings:
        return None

    tag_votes = {k: Counter() for k in _ADOPTED_TAGS}
    album_votes: Counter = Counter()
    artist_votes: Counter = Counter()
    read_any = False

    for path in siblings:
        try:
            audio = MutagenFile(path, easy=False)
        except Exception:
            audio = None
        if audio is None:
            continue
        read_any = True
        for k in _ADOPTED_TAGS:
            v = _read_tag_from_file(audio, k)
            if v:
                tag_votes[k][v] += 1
        alb = _read_standard_tag(audio, 'album')
        if alb:
            album_votes[alb] += 1
        aa = _read_standard_tag(audio, 'albumartist')
        if aa:
            artist_votes[aa] += 1

    if not read_any:
        return None

    adopted = {k: c.most_common(1)[0][0] for k, c in tag_votes.items() if c}
    album = album_votes.most_common(1)[0][0] if album_votes else None
    artist = artist_votes.most_common(1)[0][0] if artist_votes else None

    # Nothing to join to (untagged siblings) → let the MB path handle it.
    if not adopted and not album:
        return None
    return adopted, album, artist


def _fold_title(value) -> str:
    """case, whitespace and punctuation folded; edition qualifiers kept."""
    value = (value or '').casefold()
    value = re.sub(r"[^\w\s]", ' ', value)
    return ' '.join(value.split())


def adopt_sibling_tags_for_loose_tracks(file_infos, file_lock_fn=None) -> Dict[str, Any]:
    """a track that landed in an album folder that already holds tracks joins them.

    the album batch path runs run_album_consistency, whose step 0 adopts the
    album-level tags from the files already on disk. a single track (search,
    wishlist, "download the missing one") never got there: it resolved its own
    musicbrainz release, and a different release id from its siblings splits
    the album on navidrome (achilles4). this is that step 0 for any batch
    shape, gated so it can only ever join the album it is already in:

    - siblings are the files NOT in file_infos; new files never vote for
      each other
    - the file's own album tag must agree with the folder's (case and
      punctuation aside). a track filed into the wrong folder, or a folder
      of loose singles, is left exactly as it was
    - only album-level fields are written; title, artist, track number and
      the siblings themselves are never touched
    """
    result = {'written': 0, 'gated': 0, 'no_siblings': 0, 'errors': 0, 'total_files': len(file_infos)}
    by_folder: Dict[str, List[Dict[str, Any]]] = {}
    for fi in file_infos:
        path = fi.get('path')
        if path and os.path.exists(path) and not _native_tag_policy(path)[0]:
            by_folder.setdefault(os.path.dirname(os.path.normpath(path)), []).append(fi)

    for infos in by_folder.values():
        adopted = _adopt_album_tags_from_siblings(infos)
        if not adopted:
            result['no_siblings'] += len(infos)
            continue
        adopt_tags, adopt_album, adopt_artist = adopted
        for fi in infos:
            path = fi['path']
            try:
                lock = file_lock_fn(path) if file_lock_fn else _DummyLock()
                with lock:
                    audio = MutagenFile(path, easy=False)
                    if audio is None:
                        result['errors'] += 1
                        continue
                    own_album = _read_standard_tag(audio, 'album')
                    if own_album and adopt_album and _fold_title(own_album) != _fold_title(adopt_album):
                        logger.info(f"[Album Consistency] Not adopting folder tags for {os.path.basename(path)}: "
                                    f"its album is \"{own_album}\", the folder's is \"{adopt_album}\"")
                        result['gated'] += 1
                        continue
                    skip, protected = _native_tag_policy(path)
                    if skip:
                        continue
                    _apply_adopted_tags(audio, adopt_tags, adopt_album, adopt_artist, protected)
                    _atomic_save(audio)
                    result['written'] += 1
            except Exception as e:
                logger.error(f"Error adopting sibling tags for {path}: {e}")
                result['errors'] += 1
    if result['written']:
        logger.info(f"[Album Consistency] {result['written']}/{len(file_infos)} loose track(s) joined the "
                    f"album already on disk; existing tracks untouched")
    return result


def _album_files_in_folders(paths) -> List[str]:
    """every audio file in the folders the given files sit in, theirs included."""
    found = []
    seen = set()
    for folder in sorted({os.path.dirname(os.path.normpath(p)) for p in paths if p}):
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in entries:
            full = os.path.normpath(os.path.join(folder, name))
            if full not in seen and os.path.splitext(name)[1].lower() in _AUDIO_EXTS and os.path.isfile(full):
                seen.add(full)
                found.append(full)
    return found


def fill_missing_album_ids(target_paths, donor_paths=None, file_lock_fn=None) -> Dict[str, Any]:
    """give the tracks of an album that came out with NO musicbrainz release id
    the album-level tags their own album's other tracks already carry.

    jojo5568: an imported album now and then had every track but one or two
    (usually 01) tagged with the release id, and navidrome showed the album
    twice. each track looks its release up on its own while it is tagged
    (core/metadata/source.py, _process_musicbrainz_source). the first track
    of an album is the one that asks musicbrainz, the rest read the answer it
    cached. musicbrainz answers 503 all the time, and a failed lookup is not
    cached, so the first track (or the first few) was written with no release
    id and the next track's retry found it. nothing went back to the first
    one: auto-import has no album pass at all, and the download batch's pass
    asks musicbrainz again, so it fails in exactly the conditions that caused
    the gap.

    this needs no network: the answer is in the album's other files.

    - ``target_paths``: the files that may be filled. only a target with no
      release id at all is written; a different id is another edition and is
      left alone
    - ``donor_paths``: the album's files to read the answer from. default:
      every audio file in the targets' folders (the targets themselves too:
      one that has an id is a donor, one without never votes)
    - a donor counts only when its album tag folds equal to the target's
    - the donors must agree on ONE release id, or nothing is written
    - only album-level fields (_ALBUM_LEVEL_TAGS) are written, never title,
      artist, track number or a track-level id. a pinned or hand-tagged file
      is skipped and a protected field is never written (_native_tag_policy)
    """
    targets = [os.path.normpath(str(p)) for p in (target_paths or []) if p]
    result = {'written': 0, 'ambiguous': 0, 'no_donor': 0, 'gated': 0, 'errors': 0,
              'total_files': len(targets), 'release_mbids': []}
    if not targets:
        return result

    if donor_paths is None:
        groups = {}
        for path in targets:
            groups.setdefault(os.path.dirname(path), []).append(path)
        plan = [(members, _album_files_in_folders(members)) for members in groups.values()]
    else:
        donors = [os.path.normpath(str(p)) for p in donor_paths if p]
        plan = [(targets, list(dict.fromkeys(donors + targets)))]

    def _read(path):
        try:
            audio = MutagenFile(path, easy=False)
        except Exception:
            return None
        if audio is None:
            return None
        return audio, _read_tag_from_file(audio, 'MUSICBRAINZ_RELEASE_ID'), _read_standard_tag(audio, 'album')

    for members, pool in plan:
        donors = []
        for path in pool:
            read = _read(path)
            if read and read[1]:
                donors.append((path, read[0], read[1], _fold_title(read[2])))
        for path in members:
            read = _read(path)
            if read is None or read[1]:
                continue  # unreadable, or it has a release id of its own
            own_album = _fold_title(read[2])
            if not own_album:
                result['gated'] += 1
                continue
            same = [d for d in donors if d[3] == own_album and d[0] != path]
            if not same:
                result['no_donor'] += 1
                continue
            releases = {d[2] for d in same}
            if len(releases) != 1:
                logger.info(f"[Album Consistency] {os.path.basename(path)} has no release id and its album's "
                            f"tracks carry {len(releases)} different ones; left alone")
                result['ambiguous'] += 1
                continue
            release = next(iter(releases))
            fill = {}
            for key in _ALBUM_LEVEL_TAGS:
                votes = Counter(v for v in (_read_tag_from_file(d[1], key) for d in same) if v)
                if votes:
                    fill[key] = votes.most_common(1)[0][0]
            fill['MUSICBRAINZ_RELEASE_ID'] = release
            try:
                lock = file_lock_fn(path) if file_lock_fn else _DummyLock()
                with lock:
                    audio = MutagenFile(path, easy=False)
                    if audio is None or _read_tag_from_file(audio, 'MUSICBRAINZ_RELEASE_ID'):
                        continue  # written by someone else since it was read
                    skip, protected = _native_tag_policy(path)
                    if skip:
                        continue
                    for key, value in fill.items():
                        if key not in protected:
                            _write_tag_to_file(audio, key, value)
                    _atomic_save(audio)
                    if not _read_tag_from_file(MutagenFile(path, easy=False), 'MUSICBRAINZ_RELEASE_ID'):
                        continue  # the release id tag is switched off in settings
                result['written'] += 1
                if release not in result['release_mbids']:
                    result['release_mbids'].append(release)
            except Exception as e:
                logger.error(f"Error filling album tags for {path}: {e}")
                result['errors'] += 1
    return result


def fill_album_release_ids(paths, tag: str = '[Album Consistency]') -> Dict[str, Any]:
    """fill_missing_album_ids for an import that just finished: the files it
    wrote, the file lock every tag writer shares, and never an exception (the
    files are imported already; this only evens out their album tags)."""
    try:
        from core.metadata.common import get_file_lock
        outcome = fill_missing_album_ids([p for p in paths or [] if p], file_lock_fn=get_file_lock)
        if outcome.get('written'):
            logger.info(f"{tag} {outcome['written']} track(s) had no MusicBrainz release id; "
                        f"gave them the one the rest of their album carries")
        return outcome
    except Exception as e:  # noqa: BLE001 - never fails the import it follows
        logger.error(f"{tag} Release id fill failed (non-fatal): {e}")
        return {}


def _album_track_count(total_tracks, file_infos) -> int:
    """the album's own track count when the source knows it, else the files."""
    try:
        total = int(total_tracks or 0)
    except (TypeError, ValueError):
        total = 0
    return max(total, len(file_infos))


def run_album_consistency(
    file_infos: List[Dict[str, Any]],
    album_name: str,
    artist_name: str,
    mb_service: Any,
    total_discs: int = 1,
    file_lock_fn=None,
    release_mbid=None,
    barcode: Optional[str] = None,
    total_tracks: int = 0,
) -> Dict[str, Any]:
    """
    Picard-style album consistency: pick ONE MusicBrainz release for the album,
    then overwrite album-level tags on all files to match.

    Args:
        file_infos: List of {path, track_number, disc_number, title}
        album_name: Album name from download context
        artist_name: Artist name from download context
        mb_service: MusicBrainzService instance
        total_discs: Number of discs in the album
        file_lock_fn: Optional function(path) -> context manager for thread-safe writes
        release_mbid: Concrete user-selected edition; never reselected or replaced by siblings
        barcode: Optional commercial barcode (UPC/EAN) from source metadata
        total_tracks: the album's track count. the files are only what this
            batch downloaded: 3 late tracks scored a 2-track single above the
            14-track album (#1618)

    Returns:
        {success, release_mbid, matched_tracks, total_files, tags_written, error}
    """
    result = {
        'success': False,
        'release_mbid': None,
        'matched_tracks': 0,
        'total_files': len(file_infos),
        'tags_written': 0,
        'error': None,
    }

    if not file_infos:
        result['error'] = 'No files provided'
        return result

    file_infos = [fi for fi in file_infos if not _native_tag_policy(fi.get('path'))[0]]
    result['protected'] = result['total_files'] - len(file_infos)
    if not file_infos:
        result['error'] = 'Manual file tags or a pinned release protect these files'
        return result

    # Step 0 (#1000): ADOPT the existing album's tags when this album already has
    # tracks on disk. A completing / late-arriving track must JOIN its siblings —
    # copy the album-level tags the existing files already carry onto the NEW
    # files, instead of imposing a freshly-picked MusicBrainz release that can
    # differ from what the siblings hold and actually SPLIT the album. Existing
    # files are never opened for writing here; only the new file_infos are tagged.
    explicit_release = bool(release_mbid)
    adopted = None if explicit_release else _adopt_album_tags_from_siblings(file_infos)
    if adopted:
        adopt_tags, adopt_album, adopt_artist = adopted
        written = 0
        for fi in file_infos:
            path = fi.get('path')
            if not path or not os.path.exists(path):
                continue
            try:
                lock = file_lock_fn(path) if file_lock_fn else _DummyLock()
                with lock:
                    audio = MutagenFile(path, easy=False)
                    if audio is None:
                        continue
                    skip, protected = _native_tag_policy(path)
                    if skip:
                        continue
                    _apply_adopted_tags(audio, adopt_tags, adopt_album, adopt_artist, protected)
                    _atomic_save(audio)
                    written += 1
            except Exception as e:
                logger.error(f"Error adopting album tags for {path}: {e}")
        result['success'] = written > 0
        result['tags_written'] = written
        result['adopted'] = True
        result['release_mbid'] = adopt_tags.get('MUSICBRAINZ_RELEASE_ID')
        logger.info(f"[Album Consistency] Adopted existing album tags for "
                    f"{written}/{len(file_infos)} new file(s); existing tracks untouched")
        return result

    if not mb_service:
        result['error'] = 'MusicBrainz service not available'
        return result

    # Step 1: Resolve the album's release — PINNED across runs (via the persistent
    # album MBID cache) so re-runs can't pick a different release and fracture the
    # album into multiple MUSICBRAINZ_ALBUMIDs.
    if release_mbid:
        release = mb_service.mb_client.get_release(
            release_mbid, includes=['release-groups', 'labels', 'media', 'artist-credits', 'recordings'])
        if not release or release.get('id') != release_mbid:
            result['error'] = 'Selected MusicBrainz release is unavailable; keeping existing tags'
            return result
    else:
        release = _resolve_album_release(album_name, artist_name, _album_track_count(total_tracks, file_infos),
                                         mb_service, barcode=barcode)
    if not release:
        result['error'] = f'No MusicBrainz release found for "{album_name}"'
        return result

    release_mbid = release.get('id', '')
    result['release_mbid'] = release_mbid

    # Step 2: Match files to tracklist
    matched = _match_files_to_tracklist(file_infos, release)
    if explicit_release:
        from core.metadata.musicbrainz_tags import track_matches_title
        titles = {fi['path']: fi.get('title') for fi in file_infos}
        matched = {path: track for path, track in matched.items()
                   if track_matches_title(titles.get(path), track)}
    result['matched_tracks'] = len(matched)

    if len(matched) < len(file_infos) * 0.5:
        result['error'] = (f'Only {len(matched)}/{len(file_infos)} tracks matched the release — '
                          f'aborting to avoid incorrect tagging')
        return result

    # Step 3: Build album-level tags (same for all files)
    from core.metadata.musicbrainz_tags import release_tags
    album_tags = release_tags(release)
    ac = release.get('artist-credit', [])

    # Album name and artist from the release (canonical MB values)
    release_album_name = release.get('title', album_name)
    release_artist_name = artist_name
    if ac:
        # Build full artist credit string
        parts = []
        for credit in ac:
            if isinstance(credit, dict):
                parts.append(credit.get('artist', {}).get('name', ''))
                parts.append(credit.get('joinphrase', ''))
            elif isinstance(credit, str):
                parts.append(credit)
        full_credit = ''.join(parts).strip()
        if full_credit:
            release_artist_name = full_credit

    # Step 4: Write tags to matched files only (unmatched files keep their existing tags)
    tags_written = 0
    for fi in file_infos:
        file_path = fi['path']
        mb_track = matched.get(file_path)

        # Only write to files that matched the tracklist — avoids corrupting
        # bonus tracks or files from a different edition
        if not mb_track:
            continue

        if not os.path.exists(file_path):
            continue

        try:
            if file_lock_fn:
                lock = file_lock_fn(file_path)
            else:
                lock = _DummyLock()

            with lock:
                audio = MutagenFile(file_path, easy=False)
                if audio is None:
                    continue

                skip, protected = _native_tag_policy(file_path)
                if skip:
                    continue
                for tag_key, value in album_tags.items():
                    if tag_key not in protected:
                        _write_tag_to_file(audio, tag_key, value)
                if 'ALBUM' not in protected:
                    _write_standard_tag(audio, 'album', release_album_name)
                if 'ALBUMARTIST' not in protected:
                    _write_standard_tag(audio, 'albumartist', release_artist_name)

                # Write per-track tag (release track ID) if matched
                if mb_track and mb_track.get('id'):
                    _write_tag_to_file(audio, 'MUSICBRAINZ_RELEASETRACKID', mb_track['id'])
                    recording_id = (mb_track.get('recording') or {}).get('id')
                    if recording_id:
                        _write_tag_to_file(audio, 'MUSICBRAINZ_RECORDING_ID', recording_id)

                _atomic_save(audio)
                tags_written += 1

        except Exception as e:
            logger.error(f"Error writing consistency tags to {file_path}: {e}")

    result['tags_written'] = tags_written
    result['success'] = tags_written > 0
    logger.info(f"Album consistency complete: {tags_written}/{len(file_infos)} files tagged "
                f"with release '{release_album_name}' ({release_mbid[:8]}...)")
    return result


class _DummyLock:
    """No-op context manager when no file lock is provided."""
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
