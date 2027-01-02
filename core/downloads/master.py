"""Master worker for the missing-tracks download workflow.

`run_full_missing_tracks_process(batch_id, playlist_id, tracks_json, deps)` is
the single 580-line worker that orchestrates the entire pipeline:

  1. PHASE 1 — Analysis: per-track DB ownership check, with album fast path
     (lookup album by name+artist, match tracks within it) plus a
     MusicBrainz release-cache preflight so per-track post-processing all
     uses the same release MBID (prevents Navidrome album splits).
  2. Wishlist removal for tracks already in the library.
  3. Explicit-content filter.
  4. PHASE 2 transition — if nothing missing, mark batch complete, update
     per-source playlist phases, kick auto-wishlist completion handler.
  5. Soulseek album pre-flight — search for a complete album folder before
     falling back to track-by-track search, cache the source for reuse.
  6. Wishlist album grouping — derive per-album disc counts and resolve
     ONE artist context per album so collab albums don't fold-split.
  7. Task creation with explicit album/artist context injection.
  8. Hand off to download monitor + start_next_batch_of_downloads.

Lifted verbatim from web_server.py. Wide dependency surface (config, MB
caches, Soulseek client, source-page state dicts, multiple helper funcs)
all injected via `MasterDeps`.
"""

from __future__ import annotations

import json
from utils.logging_config import get_logger
import re
import time
import uuid
from dataclasses import dataclass
from core.acceleration import ratio as sequence_ratio
from types import SimpleNamespace
from typing import Any, Callable, Optional

from core.downloads import album_bundle_dispatch as _album_bundle_dispatch
from core.downloads.soulseek_identity import assign_album_tracks, enough_of_release
from core.runtime_state import download_batches, download_tasks, tasks_lock

logger = get_logger("downloads.master")


_ALBUM_PREFLIGHT_MIN_SCORE = 0.62
# Folders this close to the best-scored one (and this close in requested-track
# coverage) are the same release as far as scoring can tell; peer
# availability picks between them.
_ALBUM_PREFLIGHT_BAND_WIDTH = 0.06
_ALBUM_PREFLIGHT_COVERAGE_TOLERANCE = 0.05
_EDITION_WORDS = {
    'deluxe', 'expanded', 'anniversary', 'special', 'platinum', 'bonus',
    'remaster', 'remastered', 'edition', 'version',
}
_VARIANT_WORDS = {
    'remix', 'rmx', 'acapella', 'a cappella', 'instrumental', 'karaoke',
    'live', 'demo', 'extended',
}


def _norm_text(value: Any) -> str:
    text = str(value or '').lower()
    text = re.sub(r'[_./\\|()[\]{}:;,+]', ' ', text)
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def _similarity(left: Any, right: Any) -> float:
    a = _norm_text(left)
    b = _norm_text(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return min(len(a), len(b)) / max(len(a), len(b))
    return sequence_ratio(a, b)


def _album_title_similarity(expected: str, artist: str, year: str,
                            album_title: str, album_path: str) -> float:
    """Compare unchanged text, then omit metadata outside one album span."""
    album = _norm_text(expected)
    if not album:
        return 0.0
    artist = _norm_text(artist)
    year = _norm_text(year)
    if len(year) != 4 or not year.isdigit():
        year = ''

    def spans(text: str, word: str, *, whole_word: bool = True) -> list[tuple[int, int]]:
        if not word:
            return []
        pattern = re.escape(word)
        if whole_word:
            pattern = rf'(?<![a-z0-9]){pattern}(?![a-z0-9])'
        return [match.span() for match in re.finditer(
            pattern, text)]

    best = 0.0
    for value in (album_title, album_path):
        text = _norm_text(value)
        best = max(best, _similarity(album, text))
        if best == 1.0:
            return best
        album_spans = spans(text, album) or spans(text, album, whole_word=False)
        if not album_spans:
            continue
        album_start, album_end = album_spans[0]
        removed = sorted(
            (start, end) for start, end in (*spans(text, artist), *spans(text, year))
            if end <= album_start or start >= album_end
        )
        if not removed:
            continue
        pieces = []
        cursor = 0
        for start, end in removed:
            if start > cursor:
                pieces.append(text[cursor:start])
            cursor = max(cursor, end)
        pieces.append(text[cursor:])
        best = max(best, _similarity(album, ''.join(pieces)))
        if best == 1.0:
            return best
    return best


def _album_search_queries(artist: str, album: str, year: str) -> list[str]:
    """Avoid repeating the same term for a self-titled Soulseek album."""
    queries = _album_search_queries_raw(artist, album, year)
    # "-Live-" in a title is a word to exclude on Soulseek (#2885)
    from core.downloads.search_queries import strip_exclusion_dashes
    out: list[str] = []
    for query in queries:
        query = strip_exclusion_dashes(query)
        if query and query not in out:
            out.append(query)
    return out


def _album_search_queries_raw(artist: str, album: str, year: str) -> list[str]:
    clean_artist = re.sub(r'\s*\(.*?\)', '', artist).strip()
    clean_artist = re.sub(
        r'\s*(feat\.?|ft\.?|featuring)\s+.*$', '', clean_artist,
        flags=re.IGNORECASE,
    ).strip()
    if _norm_text(clean_artist) == _norm_text(album):
        return [f'{clean_artist} {year}', album] if year else [album]
    queries = [f'{artist} {album}']
    if clean_artist != artist:
        queries.append(f'{clean_artist} {album}')
    queries.append(album)
    return queries


def _folder_variant_penalty(expected_album_name: str, folder_text: str) -> float:
    expected = _norm_text(expected_album_name)
    folder = _norm_text(folder_text)
    if not folder:
        return 0.0

    penalty = 0.0
    for word in _VARIANT_WORDS:
        if word in folder and word not in expected:
            penalty += 0.12
    for word in _EDITION_WORDS:
        if word in folder and word not in expected:
            penalty += 0.06
    return min(penalty, 0.30)


def _source_quality_score(source: Any) -> float:
    score = getattr(source, 'quality_score', None)
    if callable(score):
        try:
            return float(score())
        except Exception:
            return 0.0
    try:
        return float(score or 0.0)
    except (TypeError, ValueError):
        return 0.0


def owned_hit_is_rerelease_original(db, requested_album: str, expected_year,
                                    db_track) -> bool:
    """True when a global per-track ownership hit landed on the ORIGINAL of the
    re-release being analyzed (5BILLION round 3): the matched track's album is
    the same release family as the requested album (edition-variant name) but
    its year conflicts. Owning the original must not read as owning THIS
    edition. Unrelated albums/compilations return False — the anti-duplicate
    default ('you already have this song') stands for them.

    Fail-open: any missing piece (no year, no album row, lookup error) returns
    False, i.e. the hit counts as owned exactly as before."""
    if not expected_year or not requested_album or db_track is None:
        return False
    try:
        meta = db.get_album_title_year(getattr(db_track, 'album_id', None))
        if not meta:
            return False
        matched_title, matched_year = meta
        same_family = db._string_similarity(
            db._clean_album_title_for_comparison(requested_album),
            db._clean_album_title_for_comparison(matched_title or ''),
        ) >= 0.8
        return bool(same_family and db._release_years_conflict(expected_year, matched_year))
    except Exception:   # noqa: BLE001 - the guard must never break the analysis
        return False


def release_year_of(album_context) -> Optional[str]:
    """Release year of the album being analyzed, or None.

    powers the re-release gate (5BILLION round 3): owning 'Chaosphere' (1998)
    must not read as owning 'Chaosphere (25th Anniversary Remastered 2023 Edition)'.
    """
    if not album_context:
        return None
    year = str(album_context.get('release_date') or album_context.get('year') or '')[:4]
    return year if year.isdigit() else None


def album_tracks_map_for(db, album_context, artist_context, *, alias_cache=None) -> dict:
    """Album fast path: find the album in the db and map its lowercased track
    titles to their rows, so tracks match inside the one album instead of N
    global searches. Empty when the album isn't in the library."""
    album_tracks_map = {}
    if not album_context or not artist_context:
        return album_tracks_map
    album_name = album_context.get('name', '')
    artist_name = artist_context.get('name', '')
    total_tracks = album_context.get('total_tracks', 0) or 0
    if not album_name or not artist_name:
        return album_tracks_map
    try:
        db_album, album_confidence = db.check_album_exists_with_editions(
            title=album_name, artist=artist_name,
            confidence_threshold=0.7,
            expected_track_count=total_tracks if total_tracks > 0 else None,
            expected_year=release_year_of(album_context),
            _alias_cache=alias_cache,
        )
        if db_album and album_confidence >= 0.7:
            db_album_tracks = db.get_tracks_by_album(db_album.id)
            for t in db_album_tracks:
                album_tracks_map[t.title.lower().strip()] = t
            logger.info(f"[Album Analysis] Found album '{db_album.title}' in DB with {len(db_album_tracks)} tracks (confidence: {album_confidence:.2f})")
        else:
            logger.warning(f"[Album Analysis] Album '{album_name}' not found in DB — falling back to per-track search")
    except Exception as album_err:
        logger.error(f"[Album Analysis] Album lookup error: {album_err} — falling back to per-track search")
    return album_tracks_map


def live_manual_match(db, profile_id, track_data, source) -> Optional[dict]:
    """The user's saved manual library match for this track, or None.

    a saved match whose library track no longer exists is not a match, it is
    a stale row (#1138). trusting it marked the track found, pulled it off the
    wishlist and skipped the download, so a song whose file the user had
    deleted silently vanished from every reprocess. dropping it sends the
    track down the normal path like any other missing track.
    """
    from core.library import manual_library_match as _mlm
    stid = track_data.get('spotify_track_id') or track_data.get('source_track_id') or track_data.get('id', '')
    if not stid:
        return None
    match = _mlm.get_match_for_track(db, profile_id, track_data, default_source=source)
    if match and not _mlm.match_is_live(db, match):
        logger.warning(
            "[Manual Match] '%s' has a saved library match (track %s) whose file is "
            "no longer in the library — ignoring the stale match and processing the "
            "track normally. Remove it under Tools -> Manual Library Match to stop "
            "this warning.",
            track_data.get('name', ''), match.get('library_track_id'),
        )
        return None
    return match or None


def _artist_name_of(artist) -> str:
    # both string format and Spotify API format {'name': 'Artist Name'}
    if isinstance(artist, str):
        return artist
    if isinstance(artist, dict) and 'name' in artist:
        return artist['name']
    return str(artist)


def match_track_in_library(db, track_data, *, album_tracks_map, album_context,
                           expected_year, album_only, alias_cache=None,
                           server_source=None, include_downloads=True):
    """Is this track already in the library? -> (found, confidence, db_track).

    the one ownership answer the download analysis gives, lifted out so the
    album modal can show it before anything is downloaded. album_only is the
    allow-duplicates rule for album downloads: only a copy in THIS album counts.

    owned means a live file in this library (the lookups add that clause
    themselves), not a row the active media server mapped: scoping to the
    server called an album SoulSync imported but the server had not scanned
    missing, the modal said so and Begin Analysis fetched it again.
    """
    track_name = track_data.get('name', '')
    artists = track_data.get('artists', [])
    if album_tracks_map:
        # Album-scoped matching: check against known album tracks first
        track_name_lower = track_name.lower().strip()
        # Issue #589 — strip suffixes that just repeat the album
        # context (e.g. "Shy Away (MTV Unplugged Live)" on a
        # "MTV Unplugged" album → "Shy Away") so album-owned
        # tracks don't false-miss when the local DB stored the
        # base title. Only fires inside the album-confirmed
        # scope; global matching elsewhere is unchanged.
        from core.matching.album_context_title import strip_redundant_album_suffix
        album_name = (album_context or {}).get('name', '')
        normalized_title = strip_redundant_album_suffix(track_name, album_name).lower().strip()
        # Direct title match (try both raw and normalized)
        if track_name_lower in album_tracks_map:
            return True, 1.0, album_tracks_map[track_name_lower]
        if normalized_title and normalized_title in album_tracks_map:
            return True, 1.0, album_tracks_map[normalized_title]
        # Fuzzy match against album tracks using string similarity.
        # Compare BOTH the raw and normalized source titles —
        # whichever scores higher wins.
        best_sim = 0.0
        best_track = None
        from core.library2.guest_versions import is_other_song
        for db_title_lower, db_track in album_tracks_map.items():
            if is_other_song(db, track_name, db_track):
                # "Song" is on disk, "Song (feat. X)" of the same album isn't (#2949)
                continue
            sim_raw = db._string_similarity(track_name_lower, db_title_lower)
            sim_norm = db._string_similarity(normalized_title, db_title_lower) if normalized_title else 0.0
            sim = max(sim_raw, sim_norm)
            if sim > best_sim:
                best_sim = sim
                best_track = db_track
        if best_sim >= 0.7:
            return True, best_sim, best_track
        # not in THIS album. with allow-duplicates that's missing; otherwise
        # fall back to a global per-track search
        if album_only:
            return False, 0.0, None
        fallback_album = album_name or None
        for artist in artists:
            db_track, track_confidence = db.check_track_exists(
                track_name, _artist_name_of(artist), confidence_threshold=0.7,
                server_source=server_source, album=fallback_album,
                include_downloads=include_downloads, _alias_cache=alias_cache,
            )
            if db_track and track_confidence >= 0.7:
                # Re-release gate (5BILLION round 3): the hit came from the
                # ORIGINAL of this re-release → not ownership of THIS edition.
                if owned_hit_is_rerelease_original(db, fallback_album, expected_year, db_track):
                    logger.info(
                        "[Album Analysis] '%s' owned only on the original "
                        "release of '%s' — re-release stays missing",
                        track_name, fallback_album)
                    continue
                return True, track_confidence, db_track
        return False, 0.0, None
    if album_only:
        # album download, album not in the db yet → all missing
        return False, 0.0, None
    # Non-album download (playlist/single track) — always check global
    for artist in artists:
        db_track, track_confidence = db.check_track_exists(
            track_name, _artist_name_of(artist), confidence_threshold=0.7,
            server_source=server_source, include_downloads=include_downloads,
            _alias_cache=alias_cache,
        )
        if db_track and track_confidence >= 0.7:
            return True, track_confidence, db_track
    # nobody has it by its title: the same cut under another name of it counts,
    # as it does for the sync ("Sandstorm" and "Sandstorm (Radio Edit)")
    from core.library2.same_cut import find_same_cut
    for artist in artists if track_data.get('duration_ms') else ():
        db_track, track_confidence = find_same_cut(
            db, track_name, _artist_name_of(artist), track_data['duration_ms'], server_source=server_source)
        if db_track:
            return True, track_confidence, db_track
    # or it has the very recording under another name, and a second copy of it
    # would be downloaded next to the first
    from core.sync.owned_placement import owned_recording
    db_track = owned_recording(db, track_data)
    if db_track:
        logger.info("'%s' is in the library as '%s' by '%s'", track_name, db_track.title, db_track.artist_name)
        return True, 0.9, db_track
    return False, 0.0, None


def _wishlist_keys(db, profile_id, alias_cache=None) -> set:
    """the profile's wishlist as presence keys, empty when it can't be read:
    the mark is a hint, never a reason to fail the preview."""
    from core.wishlist.presence import load_wishlist_keys
    try:
        conn = db._get_connection()
        try:
            return load_wishlist_keys(
                conn.cursor(), profile_id,
                artist_aliases=lambda name: db._cached_artist_alias_names(name, alias_cache),
            )
        finally:
            conn.close()
    except Exception as e:
        logger.debug("preview: wishlist keys skipped: %s", e)
        return set()


def _wished(keys, track_data, artist_context) -> bool:
    """on the wishlist under one of the track's credits or the album artist."""
    from core.wishlist.presence import presence_key
    names = [_artist_name_of(a) for a in track_data.get('artists') or []]
    names.append((artist_context or {}).get('name') or '')
    return any(presence_key(track_data.get('name', ''), name) in keys for name in names if name)


def preview_ownership(db, tracks_json, *, album_context, artist_context, is_album,
                      profile_id, source, allow_duplicates) -> list:
    """What Begin Analysis would say is owned, without starting anything.

    same order of questions as the analysis (saved manual match, then the
    library), read-only: no batch, no wishlist removal, no downloads. every
    download dialog shows it the moment it opens, and a missing track the
    user already wants says so (in_wishlist).
    """
    alias_cache = {}
    album_tracks_map = (
        album_tracks_map_for(db, album_context, artist_context, alias_cache=alias_cache)
        if is_album else {}
    )
    expected_year = release_year_of(album_context)
    # the wishlist of the library being worked in (E-12), not the caller's own
    from core.library_scope import acting_profile_id
    wished = _wishlist_keys(db, acting_profile_id(profile_id), alias_cache)
    from core.sync.owned_placement import refused
    from core.wishlist.soundcloud_exact import is_exact_track, upload_acquired
    results = []
    for i, track_data in enumerate(tracks_json or []):
        if not isinstance(track_data, dict):
            continue
        track_index = track_data.get('_original_index', i)
        if is_exact_track(track_data):
            # same as the analysis: an exact soundcloud upload is owned by its
            # own download, never by a library track with the same names
            found = upload_acquired(db, track_data, profile_id)
            confidence = 1.0 if found else 0.0
        elif live_manual_match(db, profile_id, track_data, source):
            found, confidence = True, 1.0
        else:
            found, confidence, matched = match_track_in_library(
                db, track_data,
                album_tracks_map=album_tracks_map,
                album_context=album_context,
                expected_year=expected_year,
                album_only=allow_duplicates and is_album,
                alias_cache=alias_cache,
            )
            if found and refused(db, profile_id, track_data, matched):
                found, confidence = False, 0.0
        results.append({'track_index': track_index, 'found': found, 'confidence': confidence,
                        'in_wishlist': not found and _wished(wished, track_data, artist_context)})
    return results


def release_group_id_of(tracks_json) -> Optional[str]:
    """The MusicBrainz release group every requested track belongs to, or None.

    Wishlist rows carry the id the MusicBrainz worker matched. Tracks without
    one are ignored; tracks that disagree make the answer None.
    """
    groups = set()
    for entry in tracks_json or []:
        if isinstance(entry, dict):
            value = str(entry.get('musicbrainz_release_group_id') or '').strip()
            if value:
                groups.add(value)
    return groups.pop() if len(groups) == 1 else None


def bundle_release_year_of(tracks_json) -> Optional[str]:
    """The release year every requested track's album gives, or None.

    Tells a band's same-titled albums apart in Lidarr. Tracks without a date
    are ignored; tracks that disagree make the answer None. (not
    release_year_of above: that one reads one album context, and a second
    def under its name replaced it for every caller.)
    """
    years = set()
    for entry in tracks_json or []:
        if isinstance(entry, dict):
            album = entry.get('album') if isinstance(entry.get('album'), dict) else {}
            value = str(album.get('release_date') or '')[:4]
            if value.isdigit():
                years.add(value)
    return years.pop() if len(years) == 1 else None


def bundle_release_type_of(tracks_json) -> Optional[str]:
    """The album type every requested track's album gives ('album',
    'single', 'compilation', 'ep'), or None. Tells an album from its
    same-titled single in Lidarr."""
    types = set()
    for entry in tracks_json or []:
        if isinstance(entry, dict):
            album = entry.get('album') if isinstance(entry.get('album'), dict) else {}
            value = str(album.get('album_type') or '').strip().lower()
            if value:
                types.add(value)
    return types.pop() if len(types) == 1 else None


def expected_release_duration_seconds(tracks_json) -> Optional[int]:
    """Total playing time of the requested release, or None if unknown.

    The album-bundle picker refuses a release whose size cannot support the
    quality its title claims, and that comparison needs a duration. The batch's
    own track list is the only place it exists before anything is downloaded.

    EVERY track has to be known. A subtotal is not a duration: ten tracks with
    one known 180 seconds summed to 180, and the size gate then read a
    legitimate 90 MB MP3 album as 4000 kbit/s and refused it. One missing
    duration makes the whole answer None, and None keeps the gate silent,
    which is the safe direction.
    """
    entries = [entry for entry in tracks_json or [] if isinstance(entry, dict)]
    if not entries:
        return None
    total_ms = 0
    for entry in entries:
        raw = entry.get('duration_ms')
        if raw is None:
            nested = entry.get('track')
            if isinstance(nested, dict):
                raw = nested.get('duration_ms')
        try:
            value = int(raw or 0)
        except (TypeError, ValueError):
            return None
        if value <= 0:
            return None
        total_ms += value
    return round(total_ms / 1000)


def _album_context_richness(album_ctx: dict) -> int:
    if not isinstance(album_ctx, dict):
        return 0
    fields = ('id', 'name', 'release_date', 'total_tracks', 'album_type')
    score = sum(1 for field in fields if album_ctx.get(field))
    images = album_ctx.get('images')
    if images:
        score += 1
    artists = album_ctx.get('artists')
    if artists:
        score += 1
    return score


def _score_album_folder(album_result: Any, album_context: dict, artist_context: dict,
                        tracks_json: list[dict], filtered_tracks: list,
                        coverage_score: float | None = None) -> float:
    """Score one slskd folder as a whole release, not as isolated tracks."""
    expected_album = str((album_context or {}).get('name') or '')
    expected_artist = str((artist_context or {}).get('name') or '')
    expected_count = int((album_context or {}).get('total_tracks') or len(tracks_json) or 0)
    expected_year = str((album_context or {}).get('release_date') or '')[:4]

    folder_text = ' '.join(
        str(getattr(album_result, attr, '') or '')
        for attr in ('album_title', 'album_path')
    )
    candidate_tracks = list(filtered_tracks)
    expected_tracks = [track for track in tracks_json if track.get('name')]
    if coverage_score is None:
        coverage_score = assign_album_tracks(
            expected_tracks, candidate_tracks, album=expected_album,
        ).coverage
    # A release's metadata can make a half-album look plausible. Only a
    # folder with enough distinct, profile-eligible titles is a bundle pick;
    # partial folders remain available through the per-track path.
    if expected_tracks and coverage_score < 0.8:
        return 0.0
    album_score = _album_title_similarity(
        expected_album,
        expected_artist,
        expected_year,
        str(getattr(album_result, 'album_title', '') or ''),
        str(getattr(album_result, 'album_path', '') or ''),
    )
    # Artist/(Year) Album/ layouts carry the artist one directory up, so
    # compare against each path segment rather than the whole path.
    album_path = str(getattr(album_result, 'album_path', '') or '')
    artist_score = max(
        _similarity(expected_artist, getattr(album_result, 'artist', '')),
        *(_similarity(expected_artist, segment)
          for segment in re.split(r'[\\/]+', album_path) if segment.strip()),
        0.0,
    )
    if expected_album and album_score < 0.65:
        return 0.0

    actual_count = int(getattr(album_result, 'track_count', 0) or len(getattr(album_result, 'tracks', []) or []))
    if expected_count > 0 and actual_count > 0:
        diff = abs(actual_count - expected_count)
        if diff == 0:
            count_score = 1.0
        elif diff <= 2:
            count_score = 0.75
        elif diff <= 5:
            count_score = 0.35
        else:
            count_score = 0.0
    else:
        count_score = 0.4

    year_score = 0.5
    folder_year = str(getattr(album_result, 'year', '') or '')
    if expected_year and folder_year:
        year_score = 1.0 if expected_year == folder_year else 0.2
    elif expected_year and expected_year in _norm_text(folder_text):
        year_score = 1.0

    quality_count_score = min(1.0, len(filtered_tracks) / max(1, expected_count or actual_count or 1))
    peer_score = _source_quality_score(album_result)
    penalty = _folder_variant_penalty(expected_album, folder_text)

    score = (
        album_score * 0.24
        + artist_score * 0.16
        + count_score * 0.16
        + coverage_score * 0.28
        + year_score * 0.06
        + quality_count_score * 0.06
        + peer_score * 0.04
        - penalty
    )
    return max(0.0, min(score, 1.0))


def _resolve_album_bundle_sources(config_manager: Any) -> list[str]:
    """Return the ordered album-bundle prefix for this batch.

    In single-source mode, the active source may own the whole album if
    it supports album bundles. In hybrid mode, consecutive bundle-capable
    sources at the HEAD of the configured chain may be tried in order. The
    first non-bundle source ends the prefix: skipping over it would violate
    the user's priority by letting a later release source jump ahead.

    Keeping the whole prefix matters for a common ``torrent -> usenet``
    setup. A fallback-eligible miss on torrent must let Usenet try its own
    complete release instead of dropping directly into a per-track flow that
    deliberately excludes both release-level sources.
    """
    capable = _album_bundle_dispatch.album_bundle_sources(config_manager.get)
    mode = (config_manager.get('download_source.mode', 'soulseek') or 'soulseek').lower()
    if mode in capable:
        # after a source of songs, plugins come next by themselves (place_friends)
        return [mode, *_plugins_come_next(capable)] if mode in ('soulseek', 'youtube') else [mode]
    if mode != 'hybrid':
        return []

    order = config_manager.get('download_source.hybrid_order', ['hifi', 'youtube', 'soulseek'])
    if not order:
        order = [config_manager.get('download_source.hybrid_primary', '')]
    # albums can have their own order (download_source.album_hybrid_order):
    # the same sources, rearranged, so torrent can lead for albums only
    from core.downloads.source_policy import album_source_order
    order = album_source_order(order, config_manager.get)

    sources = []
    seen = set()
    for raw_source in order:
        source = str(raw_source or '').lower()
        if source not in capable:
            break
        if source and source not in seen:
            sources.append(source)
            seen.add(source)
    else:
        if 'plugin' not in seen:
            sources += _plugins_come_next(capable)
    return sources


def _plugins_come_next(capable) -> list[str]:
    """a plugin that fetches whole albums is asked after your own sources, unless
    a friend's server, which goes song by song, comes before it"""
    from core.acquisition.catalog import _searched
    return ['plugin'] if 'plugin' in capable and not _searched('friend') else []


def _batch_stopped(batch_id: str) -> bool:
    """cancelled or cleared while a whole album was being fetched"""
    with tasks_lock:
        row = download_batches.get(batch_id)
        return row is None or row.get('phase') == 'cancelled'


@dataclass
class MasterDeps:
    """Bundle of cross-cutting deps the master worker needs."""
    config_manager: Any
    download_orchestrator: Any
    run_async: Callable[..., Any]
    mb_worker: Any
    mb_release_cache: dict
    mb_release_cache_lock: Any
    mb_release_detail_cache: dict
    mb_release_detail_cache_lock: Any
    normalize_album_cache_key: Callable[[str], str]
    check_and_remove_track_from_wishlist_by_metadata: Callable
    is_explicit_blocked: Callable
    youtube_playlist_states: dict
    tidal_discovery_states: dict
    deezer_discovery_states: dict
    spotify_public_discovery_states: dict
    missing_download_executor: Any
    process_failed_tracks_to_wishlist_exact_with_auto_completion: Callable
    source_reuse_logger: Any
    download_monitor: Any
    start_next_batch_of_downloads: Callable[[str], None]
    reset_wishlist_auto_processing: Callable[[], None]


class _BatchStateAccessImpl:
    """Concrete ``BatchStateAccess`` for the runtime ``download_batches``
    dict — wraps the lock + the existing-batch check so the album-
    bundle dispatcher stays decoupled from runtime_state."""

    def update_fields(self, batch_id: str, fields: dict) -> None:
        with tasks_lock:
            row = download_batches.get(batch_id)
            if row is not None:
                # a cancelled one stays cancelled, whatever its source reports later
                row.update({k: v for k, v in fields.items() if k != 'phase'}
                           if row.get('phase') == 'cancelled' else fields)

    def mark_failed(self, batch_id: str, error: str) -> None:
        with tasks_lock:
            row = download_batches.get(batch_id)
            if row is not None and row.get('phase') != 'cancelled':
                row['phase'] = 'failed'
                row['error'] = error
                row['album_bundle_state'] = 'failed'


# Task states that mean a batch still has work in flight. While ANY of a batch's
# tasks is in one of these, a serialized album-pool worker keeps its slot.
_NON_TERMINAL_TASK_STATUSES = ('pending', 'queued', 'searching', 'downloading', 'post_processing')


def _wait_for_batch_drain(batch_id: str, poll_seconds: float = 1.5,
                          max_wait_seconds: float = 3600.0) -> None:
    """Block until every task in ``batch_id`` reaches a terminal state (the batch
    is fully drained), the batch is removed, shutdown is requested, or a safety
    cap elapses.

    Used to make the dedicated album-bundle pool actually SERIALIZE albums: the
    worker holds its pool slot for the album's whole lifetime instead of
    returning the instant downloads are started. That stops every album from
    dumping its tracks into the shared download pool at once (Sokhi: "searching
    for way too many tracks at once"). It's a PASSIVE wait — the downloads are
    driven by the monitor + completion callbacks on other threads, so this never
    drives the work and can't deadlock; worst case the cap releases the slot and
    the downloads simply finish in the background."""
    from core.downloads import monitor as _monitor
    start = time.time()
    while True:
        if getattr(_monitor, 'IS_SHUTTING_DOWN', False):
            return
        with tasks_lock:
            batch = download_batches.get(batch_id)
            if not batch:
                return
            queue = list(batch.get('queue', ()) or ())
            still_working = any(
                download_tasks.get(t, {}).get('status') in _NON_TERMINAL_TASK_STATUSES
                for t in queue
            )
        if not still_working:
            return
        if time.time() - start > max_wait_seconds:
            logger.warning(
                "[Album Serialize] batch %s not drained after %.0fs — releasing the "
                "album-pool slot (its downloads continue in the background)",
                batch_id, max_wait_seconds)
            return
        time.sleep(poll_seconds)


def run_full_missing_tracks_process(batch_id, playlist_id, tracks_json, deps: MasterDeps,
                                    serialize: bool = False):
    """
    A master worker that handles the entire missing tracks process:
    1. Runs the analysis.
    2. If missing tracks are found, it automatically queues them for download.
    """
    # the analysis asks "do we already have this" through the library the
    # batch fills (#1199) -- the one decided when it was created, which for an
    # admin is the library they had selected, not their own. this runs on a
    # pool thread with no request context.
    from core.downloads.queued_tracks import unpack_tracks
    from core.library_scope import batch_scope, library_scope
    with tasks_lock:
        _row = download_batches.get(batch_id)
        _batch = dict(_row or {})
    # a batch waits in its pool until a worker is free (#2242). stopped or
    # cleared while it waited, it must not start: the analysis used to set the
    # phase back to 'analysis' and run the whole album anyway
    if _row is None or _batch.get('phase') == 'cancelled':
        logger.info("Batch %s was %s before it started; not running it", batch_id,
                    'cleared' if _row is None else 'stopped')
        return None
    tracks_json = unpack_tracks(tracks_json)
    with library_scope(batch_scope(_batch)):
        _run_full_missing_tracks_process(batch_id, playlist_id, tracks_json, deps)
    # serialize=True (the album pool): hold this pool slot until the album
    # finishes so only a few albums are ever in flight at once (#740 / Sokhi).
    # waited out here, not inside the worker, so the album's search results,
    # candidate folders and analysis die with the worker's frame instead of
    # living for the whole download (#2242)
    if serialize:
        _wait_for_batch_drain(batch_id)
    return None


def _run_full_missing_tracks_process(batch_id, playlist_id, tracks_json, deps: MasterDeps):
    try:
        # PHASE 1: ANALYSIS
        with tasks_lock:
            if batch_id in download_batches:
                download_batches[batch_id]['phase'] = 'analysis'
                download_batches[batch_id]['analysis_total'] = len(tracks_json)
                download_batches[batch_id]['analysis_processed'] = 0

        from database.music_database import MusicDatabase
        db = MusicDatabase()
        analysis_results = []

        # Get force download flag and album context from batch
        force_download_all = False
        ignore_manual_matches = False
        batch_album_context = None
        batch_artist_context = None
        batch_is_album = False
        batch_profile_id = 1
        batch_quality_profile_id = None
        batch_source = 'spotify'
        batch_playlist_folder_mode = False
        batch_playlist_name = 'Unknown Playlist'
        batch_playlist_id = playlist_id
        batch_source_playlist_ref = ''
        # Issue #797 — per-request "Skip AcoustID verification" toggle from
        # the album-download modal. When set, every track in this batch
        # bypasses the AcoustID quarantine gate (the user has chosen to
        # trust the metadata over fingerprint disagreement — useful for
        # non-English artists whose native-script metadata AcoustID can't
        # reconcile with the romanized request).
        batch_skip_acoustid = False
        batch_check_owned = False
        with tasks_lock:
            if batch_id in download_batches:
                force_download_all = download_batches[batch_id].get('force_download_all', False)
                ignore_manual_matches = download_batches[batch_id].get('ignore_manual_matches', False)
                batch_is_album = download_batches[batch_id].get('is_album_download', False)
                batch_album_context = download_batches[batch_id].get('album_context')
                batch_artist_context = download_batches[batch_id].get('artist_context')
                batch_profile_id = download_batches[batch_id].get('profile_id', 1) or 1
                batch_quality_profile_id = download_batches[batch_id].get('quality_profile_id')
                batch_source = download_batches[batch_id].get('batch_source', 'spotify') or 'spotify'
                batch_playlist_folder_mode = download_batches[batch_id].get('playlist_folder_mode', False)
                batch_playlist_name = download_batches[batch_id].get('playlist_name', 'Unknown Playlist')
                batch_playlist_id = download_batches[batch_id].get('playlist_id', playlist_id)
                batch_source_playlist_ref = (
                    download_batches[batch_id].get('source_playlist_ref') or ''
                ).strip()
                batch_skip_acoustid = bool(download_batches[batch_id].get('skip_acoustid', False))
                batch_check_owned = bool(download_batches[batch_id].get('check_owned_before_download', False))
        # a Library v2 wishlist -- the admin's, or one filling a profile's own
        # library (#1199) -- carries upgrade intents; asked once, off the lock
        from core.library_scope import library_scope_for_profile
        _lib2_wishlist = (int(batch_profile_id or 1) == 1
                          or library_scope_for_profile(batch_profile_id) == int(batch_profile_id))
        # an upgrade intent comes only from what the server stored on the
        # wishlist row, never from the track json this batch was handed (a
        # client can post that). read here, off the lock (review 5 W2-WD-2)
        _stored_upgrade_sources = (
            _stored_wishlist_sources(db, batch_profile_id, tracks_json)
            if playlist_id == 'wishlist' and _lib2_wishlist else {})

        # Most album requests carry one explicit/mirrored profile on the batch.
        # For older/internal callers, recover the same intent from the first
        # stamped track rather than silently reverting the whole-release picker
        # to the app default.
        if batch_quality_profile_id is None:
            for _quality_track in tracks_json or []:
                if isinstance(_quality_track, dict) and _quality_track.get('quality_profile_id') is not None:
                    batch_quality_profile_id = _quality_track['quality_profile_id']
                    break

        from core.downloads.playlist_folder import (
            resolve_playlist_folder_mode_for_batch,
            track_exists_in_playlist_folder_from_track_data,
        )
        effective_playlist_folder_mode, effective_playlist_name = resolve_playlist_folder_mode_for_batch(
            db,
            playlist_id=str(batch_playlist_id),
            playlist_name=batch_playlist_name,
            batch_playlist_folder_mode=batch_playlist_folder_mode,
            profile_id=batch_profile_id,
            source=batch_source,
        )
        if effective_playlist_folder_mode and not batch_playlist_folder_mode:
            with tasks_lock:
                if batch_id in download_batches:
                    download_batches[batch_id]['playlist_folder_mode'] = True
                    download_batches[batch_id]['playlist_name'] = effective_playlist_name

        if force_download_all:
            logger.warning(f"[Force Download] Force download mode enabled for batch {batch_id} - treating all tracks as missing")

        # Allow duplicate tracks across albums — when enabled, only skip tracks already
        # owned in THIS album, not tracks owned in other albums
        allow_duplicates = deps.config_manager.get('wishlist.allow_duplicate_tracks', True)
        if allow_duplicates and batch_is_album:
            logger.info("[Duplicates] Allow duplicate tracks enabled — only checking ownership within target album")

        # PREFLIGHT, run later: pin ONE MusicBrainz release for the album so every
        # downloaded track is tagged with the same release MBID (no navidrome
        # album splits). it used to run HERE, before a single track had been
        # checked: a search plus up to eight full release fetches against a
        # 1 req/s service that has been answering 503 with retries. ten to
        # thirty seconds of nothing on the modal before the first owned /
        # missing mark, on an album you may already own outright. it only
        # matters for tagging files that get downloaded, so it runs once the
        # analysis has found something to download.
        def _preflight_musicbrainz_release():
            if batch_is_album and batch_album_context and batch_artist_context:
                try:
                    album_name_pf = batch_album_context.get('name', '')
                    artist_name_pf = batch_artist_context.get('name', '')
                    if album_name_pf and artist_name_pf:
                        mb_svc = deps.mb_worker.mb_service if deps.mb_worker else None
                        if mb_svc:
                            # the album's pinned release first, then the
                            # album's count, not this batch's: three late tracks
                            # re-searched and scored a 2-track single first (#1618)
                            from core.album_consistency import _album_track_count, _resolve_album_release
                            from core.metadata.musicbrainz_tags import selected_release_id
                            selected = selected_release_id(batch_album_context)
                            barcode_pf = batch_album_context.get('upc') or batch_album_context.get('barcode')
                            release = (mb_svc.mb_client.get_release(
                                selected, includes=['release-groups', 'labels', 'media', 'artist-credits', 'recordings'])
                                if selected else _resolve_album_release(album_name_pf, artist_name_pf,
                                                                    _album_track_count(batch_album_context.get('total_tracks'), tracks_json),
                                                                    mb_svc, barcode=barcode_pf))
                            if release and release.get('id'):
                                release_mbid = release['id']
                                _artist_key = artist_name_pf.lower().strip()
                                _rc_key_norm = (deps.normalize_album_cache_key(album_name_pf), _artist_key)
                                _rc_key_exact = (album_name_pf.lower().strip(), _artist_key)
                                if not selected:
                                    with deps.mb_release_cache_lock:
                                        deps.mb_release_cache[_rc_key_norm] = release_mbid
                                        deps.mb_release_cache[_rc_key_exact] = release_mbid
                                # Also cache the full release detail for tag extraction
                                with deps.mb_release_detail_cache_lock:
                                    deps.mb_release_detail_cache[release_mbid] = release
                                logger.info(f"[Preflight] Pre-cached MB release for '{album_name_pf}': "
                                      f"'{release.get('title', '')}' ({release_mbid[:8]}...)")
                            else:
                                logger.warning(f"[Preflight] No MB release found for '{album_name_pf}' — per-track lookup will be used")
                except Exception as pf_err:
                    logger.error(f"[Preflight] MB release preflight failed: {pf_err}")


        # ALBUM FAST PATH: If this is an album download, try to find the album in the DB first
        # and match tracks within it — faster and more accurate than N global searches
        batch_expected_year = release_year_of(batch_album_context)
        alias_cache = {}
        album_tracks_map = {}
        if batch_is_album and not force_download_all:
            album_tracks_map = album_tracks_map_for(
                db, batch_album_context, batch_artist_context,
                alias_cache=alias_cache)

        # #2221: an auto wishlist batch is force_download_all, and the
        # cycle-start library sweep stops at its time budget. the tracks it
        # did not reach are checked here, each just before it would download,
        # so a budgeted sweep never sends an owned track to download.
        owned_checker = None
        if force_download_all and batch_check_owned and playlist_id == 'wishlist':
            try:
                from core.wishlist.processing import BatchOwnedChecker, batch_owned_check_seconds
                owned_checker = BatchOwnedChecker(
                    db, int(batch_profile_id or 1), tracks_json,
                    deps.config_manager.get_active_media_server(),
                    logger=logger, log_prefix="[Wishlist Batch]",
                    budget_s=batch_owned_check_seconds())
            except Exception as _oc_err:  # noqa: BLE001 - the batch runs as it always did
                logger.warning(f"[Wishlist Batch] Library check unavailable for {batch_id}: {_oc_err}")
                owned_checker = None

        # a playlist that is kept out of the library (core/playlists/apart.py)
        from core.playlists import apart as _apart
        apart_batch = _apart.for_batch(db, batch_profile_id, ref=batch_source_playlist_ref,
                                       name=batch_playlist_name, source=batch_source)

        for i, track_data in enumerate(tracks_json):
            # Use original table index if provided (for partial track selection),
            # otherwise fall back to enumeration index
            track_index = track_data.get('_original_index', i)
            track_name = track_data.get('name', '')
            found, confidence = False, 0.0
            # Additive payload: the owned library track (DatabaseTrack) when this
            # item is found in the library, so downstream (playlist materialization)
            # knows WHERE the real file is without re-matching. None when not owned.
            matched_track = None

            # Manual library matches are authoritative unless the user explicitly
            # requested a force re-download from the normal download modal.
            # an exact soundcloud upload's own matches are read below, by the
            # stricter rule of its own module (a live file, not a track row)
            from core.wishlist.soundcloud_exact import is_exact_track, upload_acquired, upload_file
            _exact = is_exact_track(track_data)
            _manual_match = (
                None if ignore_manual_matches or _exact
                else live_manual_match(db, batch_profile_id, track_data, batch_source)
            )
            if _manual_match:
                logger.info(f"[Manual Match] '{track_name}' already matched in library — skipping download")
                try:
                    deps.check_and_remove_track_from_wishlist_by_metadata(track_data)
                except Exception as _wl_err:
                    logger.debug(f"[Manual Match] Wishlist removal attempt failed: {_wl_err}")
                # a re-download that never happens now: its original comes back (#3235)
                from core.repair_jobs.acoustid_redownload_watch import note_wishlist_owned_elsewhere
                note_wishlist_owned_elsewhere(db, track_data)
                analysis_results.append({
                    'track_index': track_index,
                    'track': track_data,
                    'found': True,
                    'confidence': 1.0,
                    'match_reason': 'manual_library_match',
                    'matched_file_path': _manual_match.get('library_file_path'),
                    'matched_track_id': _manual_match.get('library_track_id'),
                })
                continue

            # an exact soundcloud upload isn't on disk because an "Artist - Title"
            # file with its names is
            if effective_playlist_folder_mode and not force_download_all and not _exact:
                if track_exists_in_playlist_folder_from_track_data(
                    effective_playlist_name,
                    track_data,
                    profile_id=batch_profile_id,
                ):
                    logger.info(
                        f"[Playlist Folder] '{track_name}' already on disk in playlist folder — skipping download"
                    )
                    try:
                        deps.check_and_remove_track_from_wishlist_by_metadata(track_data)
                    except Exception as _wl_err:
                        logger.debug(f"[Playlist Folder] Wishlist removal attempt failed: {_wl_err}")
                    analysis_results.append({
                        'track_index': track_index,
                        'track': track_data,
                        'found': True,
                        'confidence': 1.0,
                        'match_reason': 'playlist_folder_file',
                    })
                    continue

            _kept = apart_batch.here(track_data) if apart_batch and not ignore_manual_matches and not _exact else None
            if _kept:
                analysis_results.append({
                    'track_index': track_index,
                    'track': track_data,
                    'found': True,
                    'confidence': 1.0,
                    'match_reason': 'kept_apart',
                })
                continue

            _defer = getattr(owned_checker, 'should_defer', None)
            if owned_checker is not None and not _exact and _defer is not None and _defer(track_data):
                # not checked, so not downloaded: it stays in the wishlist and
                # a later cycle checks it
                continue
            if owned_checker is not None and not _exact:
                try:
                    _is_owned, _owned_track = owned_checker.check(track_data)
                except Exception as _oc_err:  # noqa: BLE001 - one track's check must not stop the batch
                    logger.debug(f"[Wishlist Batch] Library check failed for '{track_name}': {_oc_err}")
                    _is_owned, _owned_track = False, None
                if _is_owned:
                    analysis_results.append({
                        'track_index': track_index,
                        'track': track_data,
                        'found': True,
                        'confidence': 1.0,
                        'match_reason': 'already_owned',
                        'matched_file_path': getattr(_owned_track, 'file_path', None),
                        'matched_track_id': getattr(_owned_track, 'id', None),
                    })
                    with tasks_lock:
                        if batch_id in download_batches:
                            download_batches[batch_id]['analysis_processed'] = i + 1
                            download_batches[batch_id]['analysis_results'] = analysis_results.copy()
                    continue

            if _exact:
                # an exact soundcloud upload is owned by its own download (its
                # id match or history), never by a library track with the same
                # names. like a manual match it holds under the wishlist's
                # internal force; a force re-download asks again
                found = not ignore_manual_matches and upload_acquired(db, track_data, batch_profile_id)
                confidence = 1.0 if found else 0.0
                if found:
                    # where its file is, for the playlist materialization
                    matched_track = SimpleNamespace(
                        file_path=upload_file(db, track_data, batch_profile_id), id=None)
            # Skip database check if force download is enabled
            elif force_download_all:
                logger.warning(f"[Force Download] Skipping database check for '{track_name}' - treating as missing")
                found, confidence = False, 0.0
            else:
                found, confidence, matched_track = match_track_in_library(
                    db, track_data,
                    album_tracks_map=album_tracks_map,
                    album_context=batch_album_context,
                    expected_year=batch_expected_year,
                    album_only=allow_duplicates and batch_is_album,
                    alias_cache=alias_cache,
                )
                from core.sync.owned_placement import refused
                if found and refused(db, batch_profile_id, track_data, matched_track):
                    # "not this one", said the user: the right song is missing
                    found, confidence, matched_track = False, 0.0, None

            analysis_results.append({
                'track_index': track_index, 'track': track_data, 'found': found, 'confidence': confidence,
                # Additive: real on-disk location of the owned track (None when not
                # owned), so playlist materialization links the right file.
                'matched_file_path': getattr(matched_track, 'file_path', None),
                'matched_track_id': getattr(matched_track, 'id', None),
            })
            
            # WISHLIST REMOVAL: If track is found in database, check if it should be removed from wishlist
            if found and confidence >= 0.7:
                try:
                    if _exact:
                        # the by-metadata remover refuses an exact row; its id is the proof
                        from core.wishlist.resolution import remove_acquired_exact_row
                        remove_acquired_exact_row(track_data, batch_profile_id, db)
                    else:
                        deps.check_and_remove_track_from_wishlist_by_metadata(track_data)
                except Exception as wishlist_error:
                    logger.error(f"[Analysis] Error checking wishlist removal for found track: {wishlist_error}")

            with tasks_lock:
                if batch_id in download_batches:
                    download_batches[batch_id]['analysis_processed'] = i + 1
                    # Store incremental results for live updates
                    download_batches[batch_id]['analysis_results'] = analysis_results.copy()

        if owned_checker is not None:
            owned_checker.finish()

        missing_tracks = [res for res in analysis_results if not res['found']]

        # Filter explicit tracks if content filter is enabled
        if not deps.config_manager.get('content_filter.allow_explicit', True):
            before_count = len(missing_tracks)
            missing_tracks = [res for res in missing_tracks if not deps.is_explicit_blocked(res.get('track', {}))]
            skipped = before_count - len(missing_tracks)
            if skipped > 0:
                logger.warning(f"[Content Filter] Filtered out {skipped} explicit track(s) from download queue")

        # Blocklist (Phase 2a): drop banned artists/albums/tracks before queueing,
        # so a blocked item can't slip in via playlist sync / album download /
        # discography. Same ID-cascade brain as the wishlist guard (Phase 1) —
        # the only other auto-acquisition path. Skipped when the user confirmed
        # "download anyway" at the modal (Phase 2b override).
        _ignore_blocklist = False
        with tasks_lock:
            if batch_id in download_batches:
                _ignore_blocklist = download_batches[batch_id].get('ignore_blocklist', False)
        if not _ignore_blocklist:
            try:
                _bl_before = len(missing_tracks)
                _bl_kept = []
                for res in missing_tracks:
                    reason = db.blocklist_reason_for_track(
                        batch_profile_id, res.get('track', {}), source=batch_source)
                    if reason:
                        logger.info("[Blocklist] Skipping %s '%s' from download queue (%s blocked)",
                                    reason[0], res.get('track', {}).get('name', '?'), reason[0])
                    else:
                        _bl_kept.append(res)
                if len(_bl_kept) != _bl_before:
                    logger.info("[Blocklist] Filtered out %d blocklisted track(s) from download queue",
                                _bl_before - len(_bl_kept))
                missing_tracks = _bl_kept
            except Exception as _bl_err:
                logger.debug("blocklist queue filter skipped: %s", _bl_err)

        with tasks_lock:
            if batch_id in download_batches:
                download_batches[batch_id]['analysis_results'] = analysis_results

        # PHASE 2: TRANSITION TO DOWNLOAD (if necessary)
        if missing_tracks and batch_is_album and batch_album_context and batch_artist_context:
            _preflight_musicbrainz_release()
        if not missing_tracks:
            logger.warning(f"Analysis for batch {batch_id} complete. No missing tracks.")

            # Record sync history — all tracks found, nothing to download
            tracks_found = sum(1 for r in analysis_results if r.get('found'))
            try:
                db_sh = MusicDatabase()
                db_sh.update_sync_history_completion(batch_id, tracks_found=tracks_found, tracks_downloaded=0, tracks_failed=0)
                # Save per-track results (all found, no downloads)
                track_results = []
                for res in analysis_results:
                    td = res.get('track', {})
                    artists = td.get('artists', [])
                    first_artist = (artists[0].get('name', artists[0]) if isinstance(artists[0], dict) else str(artists[0])) if artists else ''
                    alb = td.get('album', '')
                    # Extract image
                    _img = ''
                    _alb_obj = td.get('album', {})
                    if isinstance(_alb_obj, dict):
                        _alb_imgs = _alb_obj.get('images', [])
                        if _alb_imgs and isinstance(_alb_imgs, list) and len(_alb_imgs) > 0:
                            _img = _alb_imgs[0].get('url', '') if isinstance(_alb_imgs[0], dict) else ''
                    track_results.append({
                        'index': res.get('track_index', 0),
                        'name': td.get('name', ''),
                        'artist': first_artist,
                        'album': alb.get('name', '') if isinstance(alb, dict) else str(alb or ''),
                        'image_url': _img,
                        'duration_ms': td.get('duration_ms', 0),
                        'source_track_id': td.get('id', ''),
                        'status': 'found' if res.get('found') else 'not_found',
                        'confidence': round(res.get('confidence', 0.0), 3),
                        'matched_track': None,
                        'download_status': None,
                    })
                if track_results:
                    db_sh.update_sync_history_track_results(batch_id, json.dumps(track_results))
            except Exception as e:
                logger.debug("update sync_history track results failed: %s", e)

            is_auto_batch = False
            with tasks_lock:
                if batch_id in download_batches:
                    is_auto_batch = download_batches[batch_id].get('auto_initiated', False)
                    download_batches[batch_id]['phase'] = 'complete'
                    download_batches[batch_id]['completion_time'] = time.time()  # Track for auto-cleanup

                    # album_bundle_state is a LIVE MIRROR of the plugin's progress
                    # (album_bundle_dispatch._emit writes whatever the last payload
                    # said), and it has no completion value — only 'searching',
                    # 'fallback', 'staged' and 'failed' are ever assigned. Nothing
                    # cleared it, so _build_album_bundle_status kept emitting a
                    # bundle row forever, frozen at the last tick: a finished album
                    # showed "Soulseek downloading release 42%" on the Downloads
                    # page indefinitely.
                    #
                    # Cleared HERE and not earlier: task_worker reads
                    # `album_bundle_state == 'staged'` while the per-track flow
                    # runs, so the field has to survive until the batch is done.
                    # Only the state is dropped — the source/release details stay
                    # for anything that reports on how the album arrived.
                    download_batches[batch_id]['album_bundle_state'] = ''
                    for _mirrored in ('progress', 'speed', 'downloaded', 'count', 'failed'):
                        download_batches[batch_id].pop(f'album_bundle_{_mirrored}', None)

                    # Update YouTube playlist phase to 'download_complete' if this is a YouTube playlist
                    if playlist_id.startswith('youtube_'):
                        url_hash = playlist_id.replace('youtube_', '')
                        if url_hash in deps.youtube_playlist_states:
                            deps.youtube_playlist_states[url_hash]['phase'] = 'download_complete'
                            logger.warning(f"Updated YouTube playlist {url_hash} to download_complete phase (no missing tracks)")

                    # Update Tidal playlist phase to 'download_complete' if this is a Tidal playlist
                    if playlist_id.startswith('tidal_'):
                        tidal_playlist_id = playlist_id.replace('tidal_', '')
                        if tidal_playlist_id in deps.tidal_discovery_states:
                            deps.tidal_discovery_states[tidal_playlist_id]['phase'] = 'download_complete'
                            logger.warning(f"Updated Tidal playlist {tidal_playlist_id} to download_complete phase (no missing tracks)")

                    # Update Deezer playlist phase to 'download_complete' if this is a Deezer playlist
                    if playlist_id.startswith('deezer_'):
                        deezer_playlist_id = playlist_id.replace('deezer_', '')
                        if deezer_playlist_id in deps.deezer_discovery_states:
                            deps.deezer_discovery_states[deezer_playlist_id]['phase'] = 'download_complete'
                            logger.warning(f"Updated Deezer playlist {deezer_playlist_id} to download_complete phase (no missing tracks)")

                    # Update Spotify Public playlist phase to 'download_complete' if this is a Spotify Public playlist
                    if playlist_id.startswith('spotify_public_'):
                        spotify_public_url_hash = playlist_id.replace('spotify_public_', '')
                        if spotify_public_url_hash in deps.spotify_public_discovery_states:
                            deps.spotify_public_discovery_states[spotify_public_url_hash]['phase'] = 'download_complete'
                            logger.warning(f"Updated Spotify Public playlist {spotify_public_url_hash} to download_complete phase (no missing tracks)")

            # Handle auto-initiated wishlist completion even when no missing tracks
            if is_auto_batch and playlist_id == 'wishlist':
                logger.warning("[Auto-Wishlist] No missing tracks found - calling auto-completion handler to toggle cycle and reschedule")
                # the pool thread starts with an empty context, so the batch
                # owner's scope has to travel with the callable (#1199)
                from core.library_scope import carrying_scope
                deps.missing_download_executor.submit(
                    carrying_scope(deps.process_failed_tracks_to_wishlist_exact_with_auto_completion),
                    batch_id)

            # Organize-by-playlist with NOTHING to download (every track already
            # owned): the batch never enters the download/lifecycle path, so build
            # the playlist folder here from the owned files the analysis matched.
            # Gated + non-fatal; runs once after analysis, not in the per-track loop.
            if effective_playlist_folder_mode:
                try:
                    from core.playlists.materialize_service import reconcile_batch_playlists
                    from database.music_database import MusicDatabase as _MDB
                    _batch = download_batches.get(batch_id)
                    if _batch is not None:
                        # We KNOW the intent is organize-by-playlist here (the gate
                        # above). The line-431 sync only writes the dict field when
                        # effective and NOT batch_playlist_folder_mode, so when the
                        # toggle itself drove it the dict field can still be falsy —
                        # which makes reconcile build no batch ref. Make the dict
                        # authoritative so reconcile sees the batch's own playlist.
                        _batch['playlist_folder_mode'] = True
                        if effective_playlist_name:
                            _batch['playlist_name'] = effective_playlist_name
                        _results = reconcile_batch_playlists(_MDB(), _batch, download_tasks, deps.config_manager)
                        if not _results:
                            logger.info(
                                f"[Playlist Folder] All-owned: nothing rebuilt for "
                                f"ref={_batch.get('source_playlist_ref') or _batch.get('playlist_id')} "
                                f"source={_batch.get('batch_source')}"
                            )
                        for _pl_name, _mat in _results:
                            logger.info(
                                f"[Playlist Folder] Rebuilt '{_mat.playlist_dir}' (all owned): "
                                f"{_mat.linked} linked, {_mat.copied} copied, {_mat.removed_stale} stale removed"
                                + (" (symlinks unsupported here → copied)" if _mat.fellback else "")
                            )
                except Exception as _mat_err:
                    logger.error(f"[Playlist Folder] All-owned materialize failed (non-fatal): {_mat_err}")

            return

        logger.warning(f" transitioning batch {batch_id} to download phase with {len(missing_tracks)} tracks.")

        # Read batch context (quick lock) before doing any network I/O
        with tasks_lock:
            if batch_id not in download_batches: return
            batch = download_batches[batch_id]
            batch_album_context = batch.get('album_context')
            batch_artist_context = batch.get('artist_context')
            batch_is_album = batch.get('is_album_download', False)
            batch_private_album_bundle = bool(batch.get('album_bundle_private_staging'))
            batch_lidarr_whole_album = _album_bundle_dispatch.lidarr_whole_album(
                batch, deps.config_manager.get)
            batch_playlist_folder_mode = batch.get('playlist_folder_mode', False)
            batch_playlist_name = batch.get('playlist_name', 'Unknown Playlist')

        # Album-bundle sources download a whole release into private staging,
        # then the normal per-track workers claim those staged files. Run this
        # only after analysis has found missing tracks; otherwise an already
        # owned album would still trigger a release download.
        _bundle_state = _BatchStateAccessImpl()
        _album_bundle_sources = _resolve_album_bundle_sources(deps.config_manager)
        if not batch_lidarr_whole_album:
            # "Whole album via Lidarr" off: the next source gets the album
            _album_bundle_sources = [s for s in _album_bundle_sources if s != 'lidarr']
        _album_bundle_staged = batch_private_album_bundle

        def _configured_bundle_plugin(source):
            """Resolve one release source without turning missing setup into
            a terminal album failure.

            Torrent/Usenet are registered even when Prowlarr or their download
            client has not been configured. Their bundle methods quite rightly
            report that as a failure when called directly, but in a hybrid
            chain an unavailable source means "skip this source", not "abort
            the album and discard every configured fallback after it".
            """
            try:
                plugin = deps.download_orchestrator.client(source)
            except Exception as exc:
                logger.warning(
                    "[Album Bundle] Could not resolve %s; skipping it: %s",
                    source, exc,
                )
                return None
            if plugin is None:
                logger.info("[Album Bundle] %s is unavailable; skipping it", source)
                return None
            configured = getattr(plugin, 'is_configured', None)
            if callable(configured):
                try:
                    if not configured():
                        logger.info(
                            "[Album Bundle] %s is not configured; skipping it",
                            source,
                        )
                        return None
                except Exception as exc:
                    logger.warning(
                        "[Album Bundle] Could not verify %s configuration; "
                        "skipping it: %s", source, exc,
                    )
                    return None
            return plugin

        def _bundle_plugin_kwargs(source=None):
            """What the album plugins need beyond album/artist/staging.

            Both dispatch sites send the same thing, and a key is omitted
            rather than sent as None: the plugins treat a missing duration as
            "no opinion", and an explicit None would have to mean the same,
            twice.
            """
            kwargs = {}
            if batch_quality_profile_id is not None:
                kwargs['quality_profile_id'] = batch_quality_profile_id
            _duration = expected_release_duration_seconds(tracks_json)
            if _duration:
                kwargs['expected_duration_seconds'] = _duration
            if source == 'lidarr':
                # Lidarr looks albums up in MusicBrainz: the id finds the
                # exact release group where a text search often cannot.
                _group = release_group_id_of(tracks_json)
                if _group:
                    kwargs['release_group_id'] = _group
                _year = bundle_release_year_of(tracks_json)
                if _year:
                    kwargs['release_year'] = _year
                _type = bundle_release_type_of(tracks_json)
                if _type:
                    kwargs['release_type'] = _type
            if source == 'plugin':
                kwargs['expected_tracks'] = tracks_json
                kwargs['release_year'] = bundle_release_year_of(tracks_json)
            if source in ('plugin', 'usenet'):
                kwargs['still_wanted'] = lambda: not _batch_stopped(batch_id)
            return kwargs or None

        def _stamp_terminal_bundle_failure():
            """A terminal bundle failure ends the batch with no per-track
            tasks, so the failed-track wishlist step never stamps these
            tracks. Without a stamp the retry backoff never starts and the
            same dead release is fetched again every cycle."""
            try:
                from core.wishlist.processing import (
                    bundle_failure_counts_as_attempt, record_failed_attempts_for_tracks)
                from core.wishlist_service import get_wishlist_service
                with tasks_lock:
                    _row = download_batches.get(batch_id) or {}
                    _reason = _row.get('album_bundle_error') or _row.get('error') or 'Album bundle failed'
                    _profile = _row.get('profile_id', batch_profile_id) or 1
                if not bundle_failure_counts_as_attempt(_reason):
                    logger.info("[Album Bundle] search did not complete (%s); not counting an attempt", _reason)
                    return
                record_failed_attempts_for_tracks(
                    get_wishlist_service(), tracks_json, _reason, _profile)
            except Exception:
                logger.debug("[Album Bundle] could not stamp failed attempt", exc_info=True)

        def _dispatch_bundle_sources(sources):
            """Try an ordered segment. Return True only for a terminal result."""
            nonlocal _album_bundle_staged
            for source in sources:
                if _album_bundle_staged:
                    break
                plugin = _configured_bundle_plugin(source)
                if plugin is None:
                    continue
                if _album_bundle_dispatch.try_dispatch(
                    batch_id=batch_id,
                    is_album=batch_is_album,
                    album_context=batch_album_context,
                    artist_context=batch_artist_context,
                    config_get=deps.config_manager.get,
                    plugin_resolver=lambda _name, _plugin=plugin: _plugin,
                    state=_bundle_state,
                    source_override=source,
                    plugin_kwargs=_bundle_plugin_kwargs(source),
                ):
                    if not _batch_stopped(batch_id):
                        _stamp_terminal_bundle_failure()
                    return True
                if _batch_stopped(batch_id):
                    logger.info("[Album Bundle] Batch %s was cancelled, stopping", batch_id)
                    return True

                with tasks_lock:
                    _bundle_row = download_batches.get(batch_id) or {}
                    _album_bundle_staged = bool(
                        _bundle_row.get('album_bundle_private_staging')
                        and _bundle_row.get('album_bundle_state') == 'staged'
                    )
            return False

        # Soulseek has a richer folder preflight, so split the consecutive
        # release prefix around it. Crucially, the suffix is retained: if
        # Soulseek has no suitable folder/release, a later Usenet source still
        # gets its configured turn.
        try:
            _soulseek_bundle_index = _album_bundle_sources.index('soulseek')
        except ValueError:
            _soulseek_bundle_index = None
        if _soulseek_bundle_index is None:
            _pre_soulseek_sources = _album_bundle_sources
            _post_soulseek_sources = []
        else:
            _pre_soulseek_sources = _album_bundle_sources[:_soulseek_bundle_index]
            _post_soulseek_sources = _album_bundle_sources[_soulseek_bundle_index + 1:]

        if _dispatch_bundle_sources(_pre_soulseek_sources):
            return

        # A successful Torrent/Usenet bundle owns the batch. Refresh this
        # local value after dispatch; the copy read before network I/O is stale.
        batch_private_album_bundle = _album_bundle_staged

        # === ALBUM PRE-FLIGHT: Search for complete album folder before track-by-track ===
        # Only run pre-flight when Soulseek is the download source (or hybrid with soulseek)
        preflight_source = None
        preflight_tracks = None
        scored_albums = []
        # every file the album search turned up, kept on the batch so a track
        # whose download gets quarantined tries the rest before searching again
        _preflight_pool = []
        _soulseek_bundle_plugin = (
            _configured_bundle_plugin('soulseek')
            if _soulseek_bundle_index is not None and not batch_private_album_bundle
            else None
        )
        soulseek_is_source = (
            _soulseek_bundle_plugin is not None
            and not batch_private_album_bundle
        )
        if (batch_is_album and batch_album_context and batch_artist_context
                and soulseek_is_source and not batch_private_album_bundle):
            artist_name = batch_artist_context.get('name', '')
            album_name = batch_album_context.get('name', '')
            if artist_name and album_name:
                try:
                    _sr = deps.source_reuse_logger
                    _sr.info(f"[Album Pre-flight] Searching for '{artist_name} {album_name}'")
                    logger.info(f"[Album Pre-flight] Searching Soulseek for complete album: '{artist_name} - {album_name}'")

                    slsk = _soulseek_bundle_plugin

                    album_queries = _album_search_queries(
                        artist_name, album_name,
                        str((batch_album_context or {}).get('release_date') or '')[:4],
                    )

                    album_results = []
                    track_results = []
                    album_results_by_source = {}
                    for aq in album_queries:
                        _sr.info(f"[Album Pre-flight] Trying query: '{aq}'")
                        track_results, album_results = deps.run_async(slsk.search(aq, timeout=30))
                        _preflight_pool.extend(track_results or [])
                        if album_results:
                            _sr.info(f"[Album Pre-flight] Found {len(album_results)} album results with query: '{aq}'")
                            for ar in album_results:
                                key = (getattr(ar, 'username', ''), getattr(ar, 'album_path', ''))
                                if key[0] and key[1] and key not in album_results_by_source:
                                    album_results_by_source[key] = ar
                        else:
                            _sr.info(f"[Album Pre-flight] No album results for query: '{aq}'")

                    album_results = list(album_results_by_source.values())
                    for _ar in album_results:
                        _preflight_pool.extend(getattr(_ar, 'tracks', None) or [])
                    if album_results:
                        # Score complete folders as releases before falling back to per-track search.
                        scored_albums = []
                        for ar in album_results:
                            if batch_quality_profile_id is None:
                                filtered_tracks = slsk.filter_results_by_quality_preference(ar.tracks)
                            else:
                                filtered_tracks = slsk.filter_results_by_quality_preference(
                                    ar.tracks,
                                    profile_id=batch_quality_profile_id,
                                )
                            if filtered_tracks:
                                folder_match = assign_album_tracks(
                                    [track for track in tracks_json if track.get('name')],
                                    filtered_tracks,
                                    album=str((batch_album_context or {}).get('name') or ''),
                                )
                                folder_coverage = folder_match.coverage
                                if folder_coverage >= 0.8 and not enough_of_release(folder_match):
                                    _sr.info(
                                        f"[Album Pre-flight] {ar.username}:{ar.album_path} misses "
                                        f"{folder_match.expected_count - len(folder_match.pairs)} of "
                                        f"{folder_match.expected_count} tracks, only whole albums are wanted"
                                    )
                                    continue
                                folder_score = _score_album_folder(
                                    ar,
                                    batch_album_context,
                                    batch_artist_context,
                                    tracks_json,
                                    filtered_tracks,
                                    coverage_score=folder_coverage,
                                )
                                scored_albums.append((ar, len(filtered_tracks), folder_score,
                                                      folder_coverage))
                                _sr.info(
                                    f"[Album Pre-flight] Candidate {ar.username}:{ar.album_path} "
                                    f"score={folder_score:.3f}, tracks={ar.track_count}, "
                                    f"quality_tracks={len(filtered_tracks)}"
                                )

                        best_album = None
                        best_score = 0.0
                        if scored_albums:
                            scored_albums.sort(key=lambda x: (x[2], x[1], x[0].quality_score), reverse=True)
                            # Within a narrow correctness band, a live peer is
                            # preferable to a queued crawler. Keep differing
                            # release variants and coverage outside the band.
                            leader = scored_albums[0]
                            leader_variant = _folder_variant_penalty(
                                str((batch_album_context or {}).get('name') or ''),
                                f'{leader[0].album_title} {leader[0].album_path}',
                            )
                            band = [row for row in scored_albums if
                                    leader[2] - row[2] <= _ALBUM_PREFLIGHT_BAND_WIDTH
                                    and abs(leader[3] - row[3]) <= _ALBUM_PREFLIGHT_COVERAGE_TOLERANCE
                                    and _folder_variant_penalty(
                                        str((batch_album_context or {}).get('name') or ''),
                                        f'{row[0].album_title} {row[0].album_path}',
                                    ) == leader_variant]
                            if len(band) > 1:
                                from core.downloads.peer_observation import peer_availability_key, peer_speed

                                band.sort(key=lambda row: peer_availability_key(
                                    row[0], peer_speed(row[0].username),
                                ) + (row[2], row[0].username), reverse=True)
                                band_ids = {id(row) for row in band}
                                scored_albums = band + [row for row in scored_albums
                                                         if id(row) not in band_ids]
                            best_album, _best_filtered_count, best_score, _ = scored_albums[0]
                            if best_score < _ALBUM_PREFLIGHT_MIN_SCORE:
                                _sr.info(
                                    f"[Album Pre-flight] Best folder score {best_score:.3f} below "
                                    f"threshold {_ALBUM_PREFLIGHT_MIN_SCORE:.2f}; falling back"
                                )
                                logger.warning("[Album Pre-flight] No Soulseek folder passed album-level validation")
                                best_album = None

                        if best_album:

                            _sr.info(f"[Album Pre-flight] Best album result: {best_album.username}:{best_album.album_path} "
                                     f"({best_album.track_count} tracks, quality={best_album.dominant_quality}, score={best_score:.3f})")
                            logger.info(f"[Album Pre-flight] Found album folder: {best_album.username} — "
                                  f"{best_album.track_count} tracks ({best_album.dominant_quality})")

                            # Browse the user's folder to get all tracks (may have more than search returned)
                            browse_files = deps.run_async(slsk.browse_user_directory(best_album.username, best_album.album_path))
                            if browse_files:
                                folder_tracks = slsk.parse_browse_results_to_tracks(
                                    best_album.username, browse_files, directory=best_album.album_path
                                )
                                if folder_tracks:
                                    if batch_quality_profile_id is None:
                                        eligible_tracks = slsk.filter_results_by_quality_preference(folder_tracks)
                                    else:
                                        eligible_tracks = slsk.filter_results_by_quality_preference(
                                            folder_tracks, profile_id=batch_quality_profile_id,
                                        )
                                    browse_match = assign_album_tracks(
                                        [track for track in tracks_json if track.get('name')],
                                        eligible_tracks,
                                        album=str((batch_album_context or {}).get('name') or ''),
                                    )
                                    browse_coverage = browse_match.coverage
                                    if not enough_of_release(browse_match):
                                        logger.warning(
                                            '[Album Pre-flight] Browsed folder %s covers only %.0f%% of requested tracks',
                                            best_album.album_path, browse_coverage * 100,
                                        )
                                        folder_tracks = []
                                if folder_tracks:
                                    preflight_source = {
                                        'username': best_album.username,
                                        'folder_path': best_album.album_path
                                    }
                                    preflight_tracks = folder_tracks
                                    _sr.info(f"[Album Pre-flight] Browsed folder: {len(folder_tracks)} audio tracks available")
                                    logger.info(f"[Album Pre-flight] Cached {len(folder_tracks)} tracks from {best_album.username} for source reuse")
                                else:
                                    _sr.info("[Album Pre-flight] Browse returned files but no audio tracks")
                            else:
                                # Browse failed — fall back to using the search result tracks directly
                                _sr.info("[Album Pre-flight] Browse failed, using search result tracks directly")
                                preflight_source = {
                                    'username': best_album.username,
                                    'folder_path': best_album.album_path
                                }
                                preflight_tracks = best_album.tracks
                                logger.info(f"[Album Pre-flight] Using {len(best_album.tracks)} tracks from search results (browse unavailable)")
                        elif not scored_albums:
                            _sr.info("[Album Pre-flight] No album results passed quality filter")
                            logger.warning("[Album Pre-flight] No album results matched quality preferences")
                    else:
                        _sr.info(f"[Album Pre-flight] Search returned no album results (got {len(track_results)} individual tracks)")
                        logger.warning("[Album Pre-flight] No complete album folders found, falling back to track-by-track search")

                except Exception as preflight_err:
                    logger.error(f"[Album Pre-flight] Search failed (non-fatal, falling back to track-by-track): {preflight_err}")
                    deps.source_reuse_logger.info(f"[Album Pre-flight] Exception: {preflight_err}")

        # Soulseek album bundles run after analysis so an already-owned
        # album does not get downloaded just because the source supports a
        # whole-folder flow. When preflight selected a folder, pass that
        # exact source into the bundle downloader so we keep the richer
        # tracklist-aware scoring instead of doing a weaker second pick.
        _bundle_state = _BatchStateAccessImpl()
        if soulseek_is_source:
            _album_bundle_source = 'soulseek'
            _preflight_alternatives = [
                {
                    'username': album.username,
                    'folder_path': album.album_path,
                    'tracks': album.tracks,
                }
                for album, _, score, _ in scored_albums[:5]
                if score >= _ALBUM_PREFLIGHT_MIN_SCORE
                and (not preflight_source or album.username != preflight_source['username']
                     or album.album_path != preflight_source['folder_path'])
            ]
            if _album_bundle_dispatch.try_dispatch(
                batch_id=batch_id,
                is_album=batch_is_album,
                album_context=batch_album_context,
                artist_context=batch_artist_context,
                config_get=deps.config_manager.get,
                plugin_resolver=lambda _name: _soulseek_bundle_plugin,
                state=_bundle_state,
                source_override=_album_bundle_source,
                plugin_kwargs={
                    'expected_tracks': tracks_json,
                    **(
                        {
                            'preferred_source': preflight_source,
                            'preferred_tracks': preflight_tracks,
                            'preferred_alternatives': _preflight_alternatives,
                        }
                        if preflight_source and preflight_tracks else {}
                    ),
                    **(
                        _bundle_plugin_kwargs() or {}
                    ),
                } or None,
            ):
                if not _batch_stopped(batch_id):
                    _stamp_terminal_bundle_failure()
                return
            if _batch_stopped(batch_id):
                logger.info("[Album Bundle] Batch %s was cancelled, stopping", batch_id)
                return

            with tasks_lock:
                _bundle_row = download_batches.get(batch_id) or {}
                _album_bundle_staged = bool(
                    _bundle_row.get('album_bundle_private_staging')
                    and _bundle_row.get('album_bundle_state') == 'staged'
                )

        if not _album_bundle_staged and _dispatch_bundle_sources(_post_soulseek_sources):
            return

        # Soulseek or a source after it may have staged the release. Refresh
        # the local copy before deciding whether to preload Soulseek reuse.
        batch_private_album_bundle = _album_bundle_staged

        with tasks_lock:
            if batch_id not in download_batches: return

            download_batches[batch_id]['phase'] = 'downloading'
            if _preflight_pool:
                _seen_pool, _pool = set(), []
                for _c in _preflight_pool:
                    _key = (getattr(_c, 'username', None), getattr(_c, 'filename', None))
                    if _key[0] and _key[1] and _key not in _seen_pool:
                        _seen_pool.add(_key)
                        _pool.append(_c)
                download_batches[batch_id]['preflight_pool'] = _pool[:800]

            # Store album pre-flight results on batch for source reuse
            # unless the Soulseek album-bundle path already staged a private
            # release. Task workers check source reuse before staging match, so
            # preloading here would make the staged happy path re-download.
            if (
                preflight_source
                and preflight_tracks
                and not download_batches[batch_id].get('album_bundle_private_staging')
            ):
                download_batches[batch_id]['last_good_source'] = preflight_source
                download_batches[batch_id]['source_folder_tracks'] = preflight_tracks
                download_batches[batch_id]['failed_sources'] = set()
                logger.info(f"[Album Pre-flight] Pre-loaded source reuse data on batch {batch_id}")

            # Compute total_discs for multi-disc album subfolder support
            # Use ALL tracks (tracks_json), not just missing ones, to correctly detect multi-disc
            # even when only one disc has missing tracks
            if batch_is_album and batch_album_context:
                total_discs = max((t.get('disc_number') or 1 for t in tracks_json), default=1)
                batch_album_context['total_discs'] = total_discs
                if total_discs > 1:
                    logger.info(f"[Multi-Disc] Detected {total_discs} discs for album '{batch_album_context.get('name')}'")

            # Pre-compute per-album data for wishlist tracks (grouped by album ID)
            # Wishlist tracks aren't batch_is_album but each track has disc_number in spotify_data
            wishlist_album_disc_counts = {}
            wishlist_album_artist_map = {}  # album_id -> resolved artist context (consistent per album)
            wishlist_album_context_map = {}  # album_id -> richest shared album context
            wishlist_album_fallback_artist = {}  # album_id -> singer, when the album has no credit (#1616)
            if playlist_id == 'wishlist':
                import json as _json
                # First pass: collect disc_number and resolve ONE artist per album
                for t in tracks_json:
                    sp_data = t.get('spotify_data', {})
                    if isinstance(sp_data, str):
                        try:
                            sp_data = _json.loads(sp_data)
                        except:
                            sp_data = {}
                    album_val = sp_data.get('album')
                    album_id = album_val.get('id') if isinstance(album_val, dict) else album_val if isinstance(album_val, str) else None
                    # Fallback album key: use album name when ID is missing (e.g. mirrored playlist tracks)
                    if not album_id and isinstance(album_val, dict) and album_val.get('name'):
                        album_id = f"_name_{album_val['name'].lower().strip()}"
                    disc_num = sp_data.get('disc_number') or t.get('disc_number') or 1
                    if album_id:
                        wishlist_album_disc_counts[album_id] = max(
                            wishlist_album_disc_counts.get(album_id, 1), disc_num
                        )
                        if isinstance(album_val, dict):
                            existing_album_ctx = wishlist_album_context_map.get(album_id, {})
                            if _album_context_richness(album_val) > _album_context_richness(existing_album_ctx):
                                wishlist_album_context_map[album_id] = dict(album_val)
                        # Resolve album-level artist once per album (first track wins)
                        if album_id not in wishlist_album_artist_map:
                            _wl_source = t.get('source_info') or {}
                            if isinstance(_wl_source, str):
                                try:
                                    _wl_source = _json.loads(_wl_source)
                                except:
                                    _wl_source = {}
                            _wl_album = album_val if isinstance(album_val, dict) else {}
                            _wl_album_artists = _wl_album.get('artists', [])
                            # Priority: watchlist artist > album artists > track artists
                            if _wl_source.get('watchlist_artist_name'):
                                wishlist_album_artist_map[album_id] = {
                                    'name': _wl_source['watchlist_artist_name'],
                                    'id': _wl_source.get('watchlist_artist_id', '')
                                }
                            elif _wl_source.get('artist_name'):
                                wishlist_album_artist_map[album_id] = {'name': _wl_source['artist_name']}
                            elif _wl_album_artists:
                                _fa = _wl_album_artists[0]
                                wishlist_album_artist_map[album_id] = _fa if isinstance(_fa, dict) else {'name': str(_fa)}
                            else:
                                # #1616: no album credit stored. the singer is
                                # NOT the album artist (a VA soundtrack filed
                                # under whoever sang the first track). the album
                                # lookup at download time fills the real credit;
                                # the singer is only its fallback, one per album
                                # so a failed lookup still keeps one folder
                                wishlist_album_artist_map[album_id] = {}
                                _wl_track_artists = sp_data.get('artists', [])
                                if _wl_track_artists:
                                    _fa = _wl_track_artists[0]
                                    _fallback_name = _fa.get('name', '') if isinstance(_fa, dict) else str(_fa)
                                else:
                                    # Try top-level 'artists' (wishlist format uses plural)
                                    _tl_artists = t.get('artists', [])
                                    if _tl_artists:
                                        _tla = _tl_artists[0]
                                        _fallback_name = _tla.get('name', str(_tla)) if isinstance(_tla, dict) else str(_tla)
                                    else:
                                        _fallback_name = t.get('artist', '')
                                wishlist_album_fallback_artist[album_id] = _fallback_name or 'Unknown Artist'
                            logger.info(f"[Wishlist Album Grouping] Album '{_wl_album.get('name', album_id)}' → artist: "
                                        f"'{wishlist_album_artist_map[album_id].get('name') or '(from the album lookup)'}'")



            # #2068: $explicit in an album folder reads the ALBUM's flag, and most
            # sources only flag tracks. Work it out once over every track of the
            # album (owned ones included), so the folder is the same for all.
            batch_album_explicit = None
            if batch_is_album and batch_album_context:
                from core.imports.paths import album_explicit_flag
                batch_album_explicit = album_explicit_flag(
                    batch_album_context, [r.get('track') or {} for r in analysis_results])

            _upgrade_pairs = []
            for res in missing_tracks:
                task_id = str(uuid.uuid4())
                track_info = res['track'].copy()
                if batch_album_explicit is not None:
                    track_info['_album_explicit'] = batch_album_explicit

                # Add explicit album context to track_info for artist album downloads
                if batch_is_album and batch_album_context and batch_artist_context:
                    track_info['_explicit_album_context'] = batch_album_context
                    track_info['_explicit_artist_context'] = batch_artist_context
                    track_info['_is_explicit_album_download'] = True
                    logger.info(f"[Task Creation] Added explicit album context for: {track_info.get('name')}")

                # SPECIAL WISHLIST HANDLING: Inject album context if available to force grouping
                elif playlist_id == 'wishlist':
                    # Extract spotify_data again since it might be buried
                    spotify_data = track_info.get('spotify_data')
                    if isinstance(spotify_data, str):
                        try:
                            spotify_data = json.loads(spotify_data)
                        except:
                            spotify_data = {}
                    
                    if not spotify_data:
                        spotify_data = {}

                    s_album = spotify_data.get('album') or {}
                    if isinstance(s_album, str):
                        s_album = {'name': s_album}  # Normalize string album to dict
                    s_artists = spotify_data.get('artists', [])

                    # The track's own album artist — ground truth for the #1316
                    # disagreement check below (album.artists[0] of THIS row).
                    _own_aa_artists = s_album.get('artists') or []
                    _own_aa_first = _own_aa_artists[0] if isinstance(_own_aa_artists, list) and _own_aa_artists else None
                    if isinstance(_own_aa_first, dict):
                        _own_album_artist_name = str(_own_aa_first.get('name') or '').strip()
                    else:
                        _own_album_artist_name = str(_own_aa_first or '').strip()

                    # We need at least an album name and artist
                    if s_album and isinstance(s_album, dict) and s_album.get('name'):
                        # Use pre-computed album-level artist for folder consistency.
                        # All tracks from the same album get the same artist context,
                        # preventing folder splits on collab albums (KPOP Demon Hunters, etc.)
                        album_id_for_lookup = s_album.get('id')
                        # Fallback album key: match first-pass logic for missing IDs
                        if not album_id_for_lookup and s_album.get('name'):
                            album_id_for_lookup = f"_name_{s_album['name'].lower().strip()}"
                        if not album_id_for_lookup:
                            album_id_for_lookup = 'wishlist_album'
                        artist_ctx = wishlist_album_artist_map.get(album_id_for_lookup, {})
                        # #1316 (filing side): the map is first-row-wins, so one
                        # poisoned row's album artist would be stamped onto every
                        # other track of the album, and the filing path trusts
                        # _explicit_artist_context unconditionally. Apply the
                        # same disagreement check the tag path uses
                        # (core/metadata/source.py): on disagreement trust this
                        # track's own album artist, loudly — the map is fallback
                        # only.
                        _map_artist_name = str((artist_ctx or {}).get('name') or '').strip()
                        if (_own_album_artist_name
                                and _own_album_artist_name.casefold() != 'unknown artist'
                                and _map_artist_name
                                and _map_artist_name.casefold() != 'unknown artist'
                                and _own_album_artist_name.casefold() != _map_artist_name.casefold()):
                            logger.warning(
                                "[Wishlist] explicit artist context '%s' disagrees with track '%s' "
                                "own album artist '%s' — trusting the track data (#1316)",
                                _map_artist_name, track_info.get('name'), _own_album_artist_name,
                            )
                            artist_ctx = {'name': _own_album_artist_name}
                        if (not (artist_ctx or {}).get('name') and _own_album_artist_name
                                and _own_album_artist_name.casefold() != 'unknown artist'):
                            artist_ctx = {'name': _own_album_artist_name}

                        # Construct a shared album context from the richest track in
                        # this album group so release_date/year and artwork do not
                        # vary per track and split folders.
                        album_id = s_album.get('id', 'wishlist_album')
                        shared_album = wishlist_album_context_map.get(album_id_for_lookup, s_album)
                        album_ctx = {
                            'id': album_id,
                            'name': shared_album.get('name') or s_album.get('name'),
                            'release_date': shared_album.get('release_date', ''),
                            # 0 = unknown, so the album lookup fills it. 1 read as
                            # real and every track tagged 4/1 (#1616)
                            'total_tracks': shared_album.get('total_tracks') or s_album.get('total_tracks') or 0,
                            'total_discs': wishlist_album_disc_counts.get(album_id_for_lookup, 1),
                            'album_type': shared_album.get('album_type') or s_album.get('album_type', 'album'),
                            'album_type_locked': bool(shared_album.get('album_type_locked') or s_album.get('album_type_locked')),
                            'images': shared_album.get('images') or s_album.get('images', []),
                            'artists': shared_album.get('artists') or s_album.get('artists', []),
                            # #2068: the album's own explicit flag when the wish carries one
                            'explicit': (shared_album.get('explicit')
                                         if shared_album.get('explicit') is not None
                                         else s_album.get('explicit')),
                        }

                        track_info['_explicit_album_context'] = album_ctx
                        if (artist_ctx or {}).get('name'):
                            track_info['_explicit_artist_context'] = artist_ctx
                        else:
                            # no album credit: leave the folder to the album
                            # lookup, like download missing does (#1616)
                            track_info['_fallback_album_artist'] = wishlist_album_fallback_artist.get(
                                album_id_for_lookup) or ''
                        track_info['_is_explicit_album_download'] = True
                        logger.info(f"[Wishlist] Added album context for: '{track_info.get('name')}' -> '{album_ctx['name']}'")


                # Issue #797 — propagate the batch-level "skip AcoustID"
                # toggle onto each track so the per-track download context
                # (built in core/downloads/candidates.py) can set the
                # AcoustID quarantine bypass. Mirrors the _playlist_folder_mode
                # threading pattern below.
                if batch_skip_acoustid:
                    track_info['_skip_acoustid'] = True

                # The wishlist row's `quality_profile_id` rides along on
                # track_info into the download/import context. Everything
                # profile-specific (candidate ranking, quality gate, AcoustID
                # strictness, downsample/lossy-copy) is resolved LIVE from it
                # at each pipeline stage — see core/quality/selection.py::
                # load_profile_by_id and core/imports/pipeline.py::
                # _resolve_context_quality_profile. Nothing to do here:
                # deliberately NO per-item AcoustID skip — the profile's
                # acoustid_required is a strictness dial enforced inside the
                # pipeline, not an on/off switch for running the check.

                # Add playlist folder mode flag for sync page playlists and wishlist
                # tracks tied to a mirrored playlist with organize_by_playlist enabled.
                task_pl_folder_mode = batch_playlist_folder_mode
                task_pl_name = batch_playlist_name
                if not task_pl_folder_mode and playlist_id == 'wishlist':
                    wl_source = track_info.get('source_info') or {}
                    if isinstance(wl_source, str):
                        try:
                            wl_source = json.loads(wl_source)
                        except (json.JSONDecodeError, TypeError):
                            wl_source = {}
                    wl_pl_ref = wl_source.get('playlist_id')
                    wl_pl_name = wl_source.get('playlist_name')
                    wl_pl_source = wl_source.get('source') or 'spotify'
                    if wl_pl_ref and hasattr(db, 'resolve_mirrored_playlist'):
                        wl_mirrored = db.resolve_mirrored_playlist(
                            wl_pl_ref,
                            profile_id=batch_profile_id,
                            default_source=wl_pl_source,
                        )
                        if wl_mirrored and wl_mirrored.get('organize_by_playlist'):
                            task_pl_folder_mode = True
                            task_pl_name = wl_pl_name or wl_mirrored.get('name') or batch_playlist_name
                if task_pl_folder_mode:
                    # Organize-by-playlist now imports each track NORMALLY into the
                    # Artist/Album library (i.e. exactly what a normal download does)
                    # — the playlist folder is built as links/copies AFTER the batch
                    # from the real library files. So we deliberately DON'T set
                    # `_playlist_folder_mode` (which routed the real file into a flat
                    # Music/<playlist>/ dump). We keep `_playlist_name` + source_info
                    # — they're download provenance (core/downloads/origin.py).
                    track_info['_playlist_name'] = task_pl_name
                    if batch_source_playlist_ref:
                        track_info['source_info'] = {
                            'playlist_id': batch_source_playlist_ref,
                            'playlist_name': task_pl_name,
                            'source': batch_source,
                        }
                    logger.info(
                        f"[Task Creation] Organize-by-playlist (normal import + "
                        f"materialize after batch): {track_info.get('name')} → {task_pl_name}"
                    )
                else:
                    logger.debug(
                        f"[Debug] Task Creation - playlist folder mode NOT enabled for: "
                        f"{track_info.get('name')}"
                    )

                if apart_batch:
                    apart_batch.mark(track_info)

                # Download-origin provenance: stamp what TRIGGERED this download
                # so the history chokepoint can record it (origin-history modal).
                # Wishlist rows already ride their source_info in track_info
                # (watchlist_artist_name / playlist_name — the deriver reads
                # those directly); this stamp covers DIRECT playlist batches,
                # where the playlist context otherwise only survives in
                # folder mode.
                if '_dl_origin' not in track_info and batch_source_playlist_ref and batch_playlist_name:
                    _prov_si = track_info.get('source_info') or {}
                    if isinstance(_prov_si, str):
                        try:
                            _prov_si = json.loads(_prov_si)
                        except (json.JSONDecodeError, TypeError):
                            _prov_si = {}
                    if not _prov_si.get('watchlist_artist_name'):
                        track_info['_dl_origin'] = 'playlist'
                        track_info['_dl_origin_context'] = (
                            _prov_si.get('playlist_name') or batch_playlist_name
                        )

                from core.imports.upgrade_intent import (
                    CONTEXT_KEY as _UPGRADE_INTENT_KEY,
                    is_upgrade_intent,
                    issue_upgrade_intent,
                )
                _upgrade_intent = track_info.pop(_UPGRADE_INTENT_KEY, None)
                if (
                    not is_upgrade_intent(_upgrade_intent)
                    and playlist_id == 'wishlist'
                    and _lib2_wishlist
                ):
                    _wishlist_row = str(track_info.get('wishlist_id') or '')
                    _stored = (_stored_upgrade_sources.get(int(_wishlist_row))
                               if _wishlist_row.isdigit() else None)
                    # the row this track names, and only when it is that track
                    _upgrade_source = (
                        _stored[1] if _stored
                        and _stored[0] == str(track_info.get('spotify_track_id') or '')
                        else {})
                    if (
                        isinstance(_upgrade_source, dict)
                        and _upgrade_source.get('source') == 'library_v2'
                        and _upgrade_source.get('upgrade_check') is True
                        and _upgrade_source.get('lib2_track_id')
                    ):
                        _upgrade_intent = issue_upgrade_intent(
                            _upgrade_source['lib2_track_id'], origin='wishlist')
                    elif (
                        isinstance(_upgrade_source, dict)
                        and _upgrade_source.get('job') in ('quality_upgrade', 'quality_upgrade_scan')
                        and _upgrade_source.get('original_file_path')
                    ):
                        # a quality upgrade queued before Library v2, or by a
                        # migrated finding: the file it replaces names the
                        # track. without an intent the import treated it as a
                        # plain download (same format: thrown away as already
                        # there; a new format: both copies kept)
                        _upgrade_track = _lib2_track_for_path(
                            db, _upgrade_source['original_file_path'])
                        if _upgrade_track:
                            _upgrade_intent = issue_upgrade_intent(
                                _upgrade_track, origin='wishlist')

                download_tasks[task_id] = {
                    'status': 'pending', 'track_info': track_info,
                    'profile_id': batch_profile_id,
                    'playlist_id': playlist_id, 'batch_id': batch_id,
                    'track_index': res['track_index'], 'retry_count': 0,
                    'cached_candidates': [], 'used_sources': set(),
                    'status_change_time': time.time(),
                    'metadata_enhanced': False
                }
                if is_upgrade_intent(_upgrade_intent):
                    download_tasks[task_id][_UPGRADE_INTENT_KEY] = _upgrade_intent
                    _upgrade_pairs.append((task_id, _upgrade_intent.track_id))
                download_batches[batch_id]['queue'].append(task_id)

        # what each upgrade replaces, for its Downloads row ("MP3 320 → FLAC")
        # and the library's "upgrade queued" badge. read off tasks_lock
        if _upgrade_pairs:
            from core.downloads.upgrade_rows import stamp_tasks as _stamp_upgrade_rows
            _stamp_upgrade_rows(db, _upgrade_pairs)

        deps.download_monitor.start_monitoring(batch_id)
        deps.start_next_batch_of_downloads(batch_id)

        # Album-bundle batches run on the dedicated album pool and pass
        # serialize=True; run_full_missing_tracks_process holds the pool slot
        # until the album drains, once this frame and its search results are
        # gone (#2242). The residual + playlist + manual paths run on the
        # shared download pool and DON'T serialize (blocking there would steal
        # an actual download worker).

    except Exception as e:
        logger.error(f"Master worker for batch {batch_id} failed: {e}")
        import traceback
        traceback.print_exc()

        is_auto_batch = False
        with tasks_lock:
            if batch_id in download_batches:
                is_auto_batch = download_batches[batch_id].get('auto_initiated', False)
                download_batches[batch_id]['phase'] = 'error'
                download_batches[batch_id]['error'] = str(e)

                # Reset YouTube playlist phase to 'discovered' if this is a YouTube playlist on error
                if playlist_id.startswith('youtube_'):
                    url_hash = playlist_id.replace('youtube_', '')
                    if url_hash in deps.youtube_playlist_states:
                        deps.youtube_playlist_states[url_hash]['phase'] = 'discovered'
                        logger.error(f"Reset YouTube playlist {url_hash} to discovered phase (error)")

        # Handle auto-initiated wishlist errors - reset flag
        if is_auto_batch and playlist_id == 'wishlist':
            logger.error("[Auto-Wishlist] Master worker error - resetting auto-processing flag")
            deps.reset_wishlist_auto_processing()


def _stored_wishlist_sources(db, profile_id, tracks) -> dict:
    """wishlist row id -> (row key, source_info) as the server stored them,
    for the rows these tracks name. empty when nothing can be read."""
    ids = sorted({int(t['wishlist_id']) for t in tracks or []
                  if isinstance(t, dict) and str(t.get('wishlist_id') or '').isdigit()})
    out = {}
    if not ids:
        return out
    try:
        with db._get_connection() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                rows = conn.execute(
                    "SELECT id, spotify_track_id, source_info FROM wishlist_tracks"
                    f" WHERE profile_id=? AND id IN ({','.join('?' * len(chunk))})",
                    (int(profile_id or 1), *chunk)).fetchall()
                for row_id, key, raw in rows:
                    try:
                        info = json.loads(raw or '{}')
                    except (TypeError, ValueError):
                        continue
                    if isinstance(info, dict):
                        out[int(row_id)] = (str(key or ''), info)
    except Exception as exc:  # noqa: BLE001 - unreadable: no upgrade authority
        logger.debug("stored wishlist sources unreadable: %s", exc)
    return out


def _lib2_track_for_path(db, path):
    """The Library v2 track whose live file is ``path``, or None."""
    from contextlib import closing
    try:
        with closing(db._get_connection()) as conn:
            row = conn.execute(
                "SELECT track_id FROM lib2_track_files WHERE path=? "
                "AND COALESCE(file_state,'active')='active' LIMIT 1", (str(path),)).fetchone()
    except Exception:  # noqa: BLE001 - no catalogue: no upgrade authority
        return None
    return int(row[0]) if row else None
