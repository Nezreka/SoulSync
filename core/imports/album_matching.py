"""Album-track matching helpers — lifted out of
``AutoImportWorker._match_tracks`` so the matching logic is testable in
isolation without instantiating the worker, mocking the metadata
client, or monkey-patching ``_read_file_tags``.

Diagnostic logging:
- Every match decision (matched, rejected by duration, rejected by
  threshold) emits a debug-level log when ``ALBUM_MATCHING_DEBUG`` is
  truthy. Defaults to off so production logs stay clean. Flip via the
  ``SOULSYNC_ALBUM_MATCHING_DEBUG`` env var when investigating
  "nothing matched" reports.

The worker still owns:
- File-system traversal + tag reads
- Metadata client lookup + album_data fetch
- Album-vs-single routing

This module owns:
- Quality-aware deduplication keyed on the ``(disc_number, track_number)``
  position tuple
- Weighted match scoring against the album's tracklist
- Returning the list of (track, file, confidence) matches + leftover
  unmatched files

Both behaviors are pure functions over already-fetched data, so the
test surface is just dicts in / dicts out.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

# Use the project's namespaced logger so diagnostic lines actually
# land in app.log. `logging.getLogger(__name__)` would resolve to
# `core.imports.album_matching` which sits OUTSIDE the `soulsync.*`
# tree the file handler watches, making every "no matches" diagnostic
# silently invisible to anyone debugging an import problem.
from utils.logging_config import get_logger

logger = get_logger("imports.album_matching")


# ---------------------------------------------------------------------------
# Match-scoring weights
# ---------------------------------------------------------------------------
# Each weight is a fraction of the 0..1 confidence score the matcher
# accumulates per (file, track) pair. Sum of all maximum-bonus paths
# equals 1.0 in the happy case (perfect title + artist + position +
# album tag agreement).
#
# History note: the position bonus (30%) used to fire on track_number
# alone, which broke multi-disc albums where every disc has tracks 1..N.
# Disc-aware split (POSITION + CROSS_DISC) shipped 2026-05-09 after
# user reported Mr. Morale & The Big Steppers losing half its tracks
# during auto-import.

TITLE_WEIGHT = 0.45                 # case-folded fuzzy title similarity
ARTIST_WEIGHT = 0.15                # albumartist (or artist) similarity
ARTIST_MISSING_PARTIAL = ARTIST_WEIGHT * 0.5  # when either side lacks artist tag
POSITION_WEIGHT = 0.30              # exact (disc_number, track_number) match
NEAR_POSITION_WEIGHT = 0.12         # off-by-one track number, same disc
CROSS_DISC_POSITION_WEIGHT = 0.05   # same track_number, different disc
ALBUM_WEIGHT = 0.10                 # album tag similarity to target album

# A file scoring below this threshold against every track is treated
# as unmatched. Threshold sits below the per-component partial-match
# floor (~0.5 × 0.45 = 0.22) plus a small position consolation, so
# files with weak title agreement still need at least one strong signal.
MATCH_THRESHOLD = 0.4

# Album-search scoring (identification phase — before tracklist fetch)
ALBUM_SEARCH_NAME_WEIGHT = 0.5
ALBUM_SEARCH_ARTIST_WEIGHT = 0.2
ALBUM_SEARCH_TRACK_COUNT_WEIGHT = 0.3
ALBUM_SEARCH_THRESHOLD = 0.4

# M7: minimum artist similarity a result must clear before its title score
# can pass. Without this, an exact title match (0.5) clears the 0.4
# threshold on a completely wrong artist. Calibrated against the real
# similarity engine (Sep 2026):
#   "Target Artist" vs "Some Other Band": 0.143 -> reject
#   "Metallica" vs "Metallica Tribute Band": 0.581 -> reject
#   Beatles variant 0.778, Kendrick Lamar & SZA 0.875, AC/DC vs ACDC 0.889
#   -> accept. Applies only when BOTH sides name an artist; album-only
#   searches and artist-less results keep the old behavior.
ALBUM_SEARCH_ARTIST_MIN_SIMILARITY = 0.6

_FORMAT_QUALITY_RANK = {
    '.flac': 10, '.wav': 9, '.aiff': 9, '.aif': 9, '.alac': 9, '.ape': 8, '.wv': 8, '.dsf': 8, '.dff': 8,
    '.m4a': 7, '.ogg': 6, '.oga': 6, '.opus': 6, '.mp3': 5, '.wma': 3, '.aac': 5,
}


def default_quality_rank(ext: str) -> int:
    """Higher = better quality. Shared by auto-import and manual album import."""
    return _FORMAT_QUALITY_RANK.get((ext or '').lower(), 1)


def score_album_search_result(
    album_result: Any,
    target_album: str,
    target_artist: Optional[str],
    file_count: int,
) -> float:
    """Score a metadata-source ``search_albums`` hit against folder/tag inputs."""
    from core.imports.text_matching import album_similarity, artist_similarity

    from core.text.title_match import numbers_conflict

    score = 0.0
    name = getattr(album_result, 'name', '') or ''
    # the search for 'group therapy 701' lists 703 and 702 first. artist and
    # track count alone still cleared the threshold, so a numbered release
    # that isn't this one never is (#2134)
    if numbers_conflict(target_album or '', name):
        return 0.0
    score += album_similarity(target_album, name) * ALBUM_SEARCH_NAME_WEIGHT

    if target_artist:
        artists = getattr(album_result, 'artists', None) or []
        r_artist = artists[0] if artists else ''
        if isinstance(r_artist, dict):
            r_artist = r_artist.get('name', '')
        r_artist = str(r_artist)
        artist_sim = artist_similarity(target_artist, r_artist)
        if r_artist and artist_sim < ALBUM_SEARCH_ARTIST_MIN_SIMILARITY:
            # M7: clearly the wrong artist — no title score can rescue it.
            # An exact title (0.5) used to clear the 0.4 threshold alone.
            return 0.0
        score += artist_sim * ALBUM_SEARCH_ARTIST_WEIGHT

    r_tracks = getattr(album_result, 'total_tracks', 0) or 0
    if r_tracks > 0 and file_count > 0:
        count_ratio = 1.0 - abs(r_tracks - file_count) / max(r_tracks, file_count)
        score += max(0.0, count_ratio) * ALBUM_SEARCH_TRACK_COUNT_WEIGHT

    return score


SimilarityFn = Callable[[str, str], float]
QualityRankFn = Callable[[str], int]


# Two files at one (disc, track) position are quality-duplicates of each other ONLY if their titles
# also match this closely. Without it, a mixed-album staging pool (every album has a track 1) collapsed
# DIFFERENT songs to one position and dropped the correct files (#963).
_DEDUPE_SAME_SONG_THRESHOLD = 0.85


def dedupe_files_by_position(
    audio_files: List[str],
    file_tags: Dict[str, Dict[str, Any]],
    *,
    quality_rank: QualityRankFn,
    similarity: Optional[SimilarityFn] = None,
) -> List[str]:
    """Drop quality-duplicate files at the same ``(disc, track)`` position, keeping the
    higher-quality one — but ONLY when the two files are the SAME SONG.

    The position key is ``(disc_number, track_number)`` — NOT ``track_number`` alone. Multi-disc
    albums where every disc has tracks 1..N would otherwise collapse to one disc's worth of files.

    But same position is necessary, NOT sufficient: a staging pool can hold several DIFFERENT albums,
    each with its own track 1..N. Two files sharing a position can be different songs
    (``01 - BLOOD`` vs ``01 - Deuces``); collapsing those dropped the correct file and made the
    matcher assign songs to the wrong slots (manual album match — #963). So a file counts as a
    quality-duplicate only when another file at the same position also matches it by title.

    ``similarity`` is the ``(a, b) -> 0..1`` comparer; when omitted, the engine title cleaner is used.
    Files with ``track_number == 0`` (no tag) all pass through — can't dedupe positions we don't know.
    """
    if similarity is None:
        from core.imports.text_matching import title_similarity
        title_sim = title_similarity
    else:
        title_sim = similarity

    from core.imports.paths import strip_leading_track_number

    def _song_title(fp: str, tags: Dict[str, Any]) -> str:
        title = tags.get('title') or os.path.splitext(os.path.basename(fp))[0]
        return strip_leading_track_number(title)

    # Each position maps to the list of DISTINCT songs kept there (usually one).
    seen_positions: Dict[Tuple[int, int], List[str]] = {}
    deduped: List[str] = []

    for f in audio_files:
        tags = file_tags.get(f, {})
        track_num = tags.get('track_number', 0) or 0
        disc_num = tags.get('disc_number', 1) or 1
        ext = os.path.splitext(f)[1].lower()
        position_key = (disc_num, track_num)

        if track_num > 0 and position_key in seen_positions:
            f_title = _song_title(f, tags)
            dup_of = None
            for prev_f in seen_positions[position_key]:
                prev_title = _song_title(prev_f, file_tags.get(prev_f, {}))
                if title_sim(f_title, prev_title) >= _DEDUPE_SAME_SONG_THRESHOLD:
                    dup_of = prev_f
                    break
            if dup_of is not None:
                # Genuine quality-duplicate of a kept file — keep the higher-quality copy.
                prev_ext = os.path.splitext(dup_of)[1].lower()
                if quality_rank(ext) > quality_rank(prev_ext):
                    deduped.remove(dup_of)
                    deduped.append(f)
                    kept = seen_positions[position_key]
                    kept[kept.index(dup_of)] = f
                continue
            # Same position but a DIFFERENT song (mixed-album pool) — keep both.
            deduped.append(f)
            seen_positions[position_key].append(f)
        else:
            deduped.append(f)
            if track_num > 0:
                seen_positions[position_key] = [f]

    return deduped


def _coerce_disc_number(value: Any, default: int = 1) -> int:
    if value in (None, ''):
        return default
    try:
        return int(str(value).split('/')[0].strip() or default)
    except (TypeError, ValueError):
        return default


def _extract_track_disc(track: Dict[str, Any]) -> int:
    """Pull disc number off an API track dict.

    Different metadata sources spell the field differently:
    Spotify ``disc_number``, Deezer ``disk_number``, iTunes
    ``discNumber``. Default to 1 when missing so single-disc albums
    still match.
    """
    return _coerce_disc_number(
        track.get('disc_number')
        or track.get('disk_number')
        or track.get('discNumber'),
        default=1,
    )


def _extract_track_artist(track: Dict[str, Any]) -> str:
    artists = track.get('artists') or []
    if not artists:
        return ''
    a = artists[0]
    return a.get('name', str(a)) if isinstance(a, dict) else str(a)


def score_file_against_track(
    file_path: str,
    file_tags: Dict[str, Any],
    track: Dict[str, Any],
    *,
    target_album: str,
    similarity: Optional[SimilarityFn] = None,
) -> float:
    """Compute the 0..1 confidence score for matching ``file_path``
    (with its tags) to ``track`` (an API track dict).

    Pure scoring — caller decides what to do with the score (compare
    against ``MATCH_THRESHOLD``, pick best-per-track, etc).

    When ``similarity`` is omitted, uses ``MusicMatchingEngine`` field
    cleaners (title / artist / album) via ``core.imports.text_matching``.
    """
    if similarity is None:
        from core.imports.text_matching import (
            album_similarity,
            artist_similarity,
            title_similarity,
        )
        title_sim = title_similarity
        artist_sim = artist_similarity
        album_sim = album_similarity
    else:
        title_sim = artist_sim = album_sim = similarity

    score = 0.0

    # Title similarity (TITLE_WEIGHT). Falls back to filename stem when
    # the file has no title tag — strip a leading track-number prefix off that
    # stem (#890) so "01 - Sun It Rises" scores against "Sun It Rises".
    title = file_tags.get('title') or os.path.splitext(os.path.basename(file_path))[0]
    from core.imports.paths import strip_leading_track_number
    title = strip_leading_track_number(title)
    track_name = track.get('name', '')
    # another part or episode's file never fills this slot, whatever its
    # position says: 699's intro landed in 696's intro slot by track 1 (#2134)
    from core.text.title_match import numbers_conflict
    if numbers_conflict(title, track_name):
        return 0.0
    score += title_sim(title, track_name) * TITLE_WEIGHT

    # Artist similarity (ARTIST_WEIGHT). Partial credit when either side
    # lacks an artist tag so title-only pairs can still clear threshold.
    file_artist = file_tags.get('artist', '')
    track_artist = _extract_track_artist(track)
    if file_artist and track_artist:
        score += artist_sim(file_artist, track_artist) * ARTIST_WEIGHT
    else:
        score += ARTIST_MISSING_PARTIAL

    # Position match (POSITION_WEIGHT / NEAR_POSITION_WEIGHT /
    # CROSS_DISC_POSITION_WEIGHT). Gates on the (disc, track) tuple
    # rather than track_number alone — see the module docstring's
    # multi-disc history note.
    file_track_num = file_tags.get('track_number', 0) or 0
    track_num = track.get('track_number', 0) or 0
    if file_track_num > 0 and track_num > 0:
        file_disc = file_tags.get('disc_number', 1) or 1
        track_disc = _extract_track_disc(track)
        if file_track_num == track_num and file_disc == track_disc:
            score += POSITION_WEIGHT
        elif file_track_num == track_num and file_disc != track_disc:
            # Same track number, different disc — small consolation so
            # title/artist similarity has to carry the match. Common
            # collision in deluxe / multi-disc releases where every
            # disc has tracks numbered 1..N.
            score += CROSS_DISC_POSITION_WEIGHT
        elif abs(file_track_num - track_num) <= 1 and file_disc == track_disc:
            score += NEAR_POSITION_WEIGHT

    # Album tag bonus (ALBUM_WEIGHT). Helps disambiguate when the
    # target_album name is a strong signal.
    file_album = file_tags.get('album', '')
    if file_album:
        score += album_sim(file_album, target_album) * ALBUM_WEIGHT

    return score


# ---------------------------------------------------------------------------
# Exact-identifier fast paths
# ---------------------------------------------------------------------------
# Tagged libraries (especially Picard / Beets) carry per-recording IDs
# that uniquely identify the track regardless of title spelling, album
# context, or duration drift. When both the file tag AND the metadata
# source's track entry carry the same identifier, no fuzzy matching is
# needed — exact match wins, full confidence, no further scoring.
#
# Order: MBID first (MusicBrainz Recording ID — primary Picard tag),
# then ISRC (International Standard Recording Code — many sources).
# An ISRC can be shared across remasters / region releases of the same
# recording, so MBID is preferred when both are present.

EXACT_MATCH_CONFIDENCE = 1.0


def _track_identifier(track: Dict[str, Any], key: str) -> str:
    """Pull a normalized identifier off a metadata-source track dict.

    Different sources spell ISRC differently — Spotify exposes it on
    ``external_ids.isrc``; iTunes uses ``isrc`` directly when present.
    MBID lives at ``external_ids.mbid`` for some sources, top-level
    ``musicbrainz_id`` / ``mbid`` for others.
    """
    if key == 'isrc':
        # ISRC normalization: uppercase, strip dashes/spaces. Picard writes
        # tags as "USRC1234567" but some sources return "US-RC-12-34567".
        for candidate in (
            track.get('isrc'),
            (track.get('external_ids') or {}).get('isrc'),
        ):
            if candidate:
                return str(candidate).upper().replace('-', '').replace(' ', '').strip()
        return ''
    if key == 'mbid':
        for candidate in (
            track.get('musicbrainz_id'),
            track.get('mbid'),
            (track.get('external_ids') or {}).get('mbid'),
            (track.get('external_ids') or {}).get('musicbrainz'),
        ):
            if candidate:
                return str(candidate).lower().strip()
        return ''
    return ''


def _file_identifier(file_tags: Dict[str, Any], key: str) -> str:
    """Pull a normalized identifier off the file's tag dict."""
    if key == 'isrc':
        raw = file_tags.get('isrc') or ''
        return str(raw).upper().replace('-', '').replace(' ', '').strip()
    if key == 'mbid':
        return str(file_tags.get('mbid') or '').lower().strip()
    return ''


def find_exact_id_matches(
    audio_files: List[str],
    file_tags: Dict[str, Dict[str, Any]],
    tracks: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Pair files to tracks via exact-identifier match (MBID, then ISRC).

    Returns a dict with ``matches`` (one entry per file/track pair that
    matched on a shared identifier) + ``used_files`` (set) +
    ``used_track_indices`` (set). Caller is responsible for feeding the
    leftovers into the fuzzy-scoring path.

    No similarity computation, no I/O. Pure dict-in/dict-out.
    """
    matches: List[Dict[str, Any]] = []
    used_files: Set[str] = set()
    used_track_indices: Set[int] = set()

    for id_key in ('mbid', 'isrc'):
        # Build {identifier_value: track_index} for this key — single pass
        # over tracks, lookup is O(1) per file afterwards.
        track_index_by_id: Dict[str, int] = {}
        for i, track in enumerate(tracks):
            if i in used_track_indices:
                continue
            tid = _track_identifier(track, id_key)
            if tid:
                track_index_by_id[tid] = i

        if not track_index_by_id:
            continue

        for f in audio_files:
            if f in used_files:
                continue
            fid = _file_identifier(file_tags.get(f, {}), id_key)
            if not fid:
                continue
            track_idx = track_index_by_id.get(fid)
            if track_idx is None or track_idx in used_track_indices:
                continue
            matches.append({
                'track': tracks[track_idx],
                'file': f,
                'confidence': EXACT_MATCH_CONFIDENCE,
                'match_type': id_key,
            })
            used_files.add(f)
            used_track_indices.add(track_idx)

    return {
        'matches': matches,
        'used_files': used_files,
        'used_track_indices': used_track_indices,
    }


# ---------------------------------------------------------------------------
# Duration sanity gate
# ---------------------------------------------------------------------------
# A file whose audio length differs from the candidate track's duration
# by more than this tolerance can't possibly be the right track —
# rejecting cross-disc / cross-release / wrong-edit mismatches before
# they hit the post-download integrity check (which catches the same
# problem AFTER the file has been moved). The integrity check stays as
# a defense-in-depth backstop.
#
# Tolerance picked to match standard library-importer behavior:
# Picard ~7s, Beets ~10-15s, Plex ~10s. The post-download integrity
# check uses a stricter ±3s because it's catching truncated downloads
# (same recording, partial bytes — should be byte-exact match) — a
# different problem from "is this the same recording across remasters
# / encodings / streaming services."
#
# Real-world drift between matched-recording sources:
# - FLAC vs MP3 transcode of same master: typically <0.5s
# - Different mastering eras (2009 remaster vs original): 1-3s
# - Different streaming service encodings: 2-7s (varying fade-out)
# - Album version vs "remixed/expanded edition": often >10s — these
#   genuinely should NOT match the original tracklist anyway
#
# 10s tolerance lands in the sweet spot: catches real recording
# mismatches (gross differences = wrong track) while accepting normal
# encoding / mastering drift.

DURATION_TOLERANCE_MS = 10000   # ±10 seconds


def duration_sanity_ok(file_duration_ms: int, track_duration_ms: int) -> bool:
    """True when the file's audio duration is plausibly the track's
    duration, OR when either side has no usable duration info.

    "Either side missing" returns True (don't reject when we can't
    confirm) — gates only on cases where BOTH sides have a number we
    can compare. Files with no length info (rare — corrupt headers,
    streamed-only formats) are deferred to the fuzzy scorer.
    """
    if not file_duration_ms or not track_duration_ms:
        return True
    return abs(int(file_duration_ms) - int(track_duration_ms)) <= DURATION_TOLERANCE_MS


# Per-source duration field conventions for what the matcher RECEIVES
# (after each client's internal normalisation), NOT what each provider's
# raw API returns. Deezer's API returns `duration` in seconds, but
# `DeezerClient.get_album_tracks` converts to `duration_ms` in actual
# ms before returning — so the matcher sees ms, and double-converting
# here turns 255000 into 255000000 (the user-reported "no matches"
# bug from 2026-05-09 — every Deezer-primary user's auto-import broke).
#
# Track entries built by `_build_album_track_entry` carry the source
# name on `source` / `_source` / `provider` so we can dispatch
# deterministically instead of guessing from value magnitude.
_SECONDS_DURATION_SOURCES = frozenset((
    'discogs',        # release tracks expose duration as MM:SS strings
                      # (handled in metadata layer, but defensive here)
    'musicbrainz',    # recording length is sometimes seconds vs ms
                      # depending on which endpoint
))
_MS_DURATION_SOURCES = frozenset((
    'spotify',        # duration_ms (canonical Spotify naming)
    'itunes',         # trackTimeMillis → normalised to duration_ms upstream
    'deezer',         # CLIENT converts seconds → ms before returning
                      # (see core/deezer_client.py:get_album_tracks)
    'qobuz',          # duration_ms
    'tidal',          # duration in seconds OR duration_ms — see below
    'hydrabase',      # duration_ms
    'hifi',           # duration_ms
))


def _track_duration_ms(track: Dict[str, Any]) -> int:
    """Pull track duration in milliseconds — source-aware.

    Different metadata providers spell + scale duration differently:

    - Spotify / iTunes / Qobuz / HiFi / Hydrabase: ``duration_ms`` (ms)
    - Deezer / Discogs: ``duration`` (seconds, int)
    - Tidal: depends on endpoint — usually seconds for browse, ms for
      album tracks; defensive heuristic kicks in if source missing

    Decision order:
    1. If the track carries a source name + that source is in the
       seconds-only list, treat raw value as seconds and × 1000.
    2. If source is ms-only, take the value as-is.
    3. If source unknown / missing (e.g. mocked test data), fall back
       to a magnitude heuristic — values < 30000 treated as seconds.
       This is the legacy behavior, kept as the safety net.
    """
    raw = track.get('duration_ms') or track.get('duration') or 0
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    if value <= 0:
        return 0

    source = (track.get('source') or track.get('_source') or track.get('provider') or '').strip().lower()

    if source in _SECONDS_DURATION_SOURCES:
        return value * 1000
    if source in _MS_DURATION_SOURCES:
        return value

    # Unknown / missing source — fall back to the magnitude heuristic.
    # Anything below 30000 (30 seconds in ms) is implausibly short for
    # a real track and is almost certainly seconds being passed where
    # ms was expected.
    if value < 30000:
        return value * 1000
    return value


def _pair_weight(score: float) -> float:
    """How much a pair counts when files are shared out. Artist, album and
    number alone give half a score to a file with a wrong title, so only what's
    above half says anything; below it a pair only fills a gap."""
    return max(max(score - 0.5, 0.0) ** 2, score * 1e-6)


def match_files_to_tracks(
    audio_files: List[str],
    file_tags: Dict[str, Dict[str, Any]],
    tracks: List[Dict[str, Any]],
    *,
    target_album: str,
    quality_rank: QualityRankFn,
    similarity: Optional[SimilarityFn] = None,
) -> Dict[str, Any]:
    """Match staging files to album tracks.

    Algorithm (in order):

    1. **Exact-identifier fast paths** (``find_exact_id_matches``) —
       pair files to tracks via shared MBID, then ISRC. Picard-tagged
       libraries land here on the first pass with full confidence,
       skipping the fuzzy scorer entirely. Each match carries a
       ``'match_type': 'mbid' | 'isrc'`` field for downstream
       provenance / debug logging.

    2. **Quality dedup** on remaining files — keep the highest-quality
       file per ``(disc, track)`` position.

    3. **Fuzzy scoring** on remaining files vs remaining tracks — title
       + artist + position + album-tag weighted scoring with a duration
       sanity gate (files whose audio length is more than
       ``DURATION_TOLERANCE_MS`` from the candidate track are rejected
       before scoring, regardless of how good the title agreement
       looks).

    Returns a dict with:
    - ``matches``: list of ``{'track': dict, 'file': str, 'confidence': float}``;
      exact-id matches additionally carry ``'match_type'``.
    - ``unmatched_files``: files left over after every track found its
      best (or none) — quality-dedup losers included.
    - ``duplicate_files``: the dedup-loser subset of ``unmatched_files``,
      so a caller can distinguish "a lower-quality copy of a track that
      imported" from "a song nothing claimed".

    Each file matches at most one track. Each track matches at most one
    file. Pure function — no side effects, no I/O, no metadata client.
    """
    matches: List[Dict[str, Any]] = []
    used_files: Set[str] = set()
    used_track_indices: Set[int] = set()

    # Phase 1 — exact identifiers (MBID, then ISRC).
    exact = find_exact_id_matches(audio_files, file_tags, tracks)
    matches.extend(exact['matches'])
    used_files.update(exact['used_files'])
    used_track_indices.update(exact['used_track_indices'])

    # Phase 2 — quality dedup on remaining files.
    remaining_files = [f for f in audio_files if f not in used_files]
    deduped = dedupe_files_by_position(
        remaining_files, file_tags, quality_rank=quality_rank, similarity=similarity)

    # Phase 3 — fuzzy scoring on remaining tracks using exact Kuhn-Munkres
    # maximum-weight bipartite assignment, avoiding both track-order bias
    # (#1289) and greedy suboptimal pairings in adversarial matrices.
    # a good pair counts for much more than two so-so ones (_pair_weight): with
    # the plain scores a bonus track in the folder moved songs to wrong files
    duration_rejected = 0     # diagnostics for the "no matches" case
    sample_rejection_logged = False
    remaining_tracks = [i for i in range(len(tracks)) if i not in used_track_indices]
    candidate_files = [f for f in deduped if f not in used_files]
    edges: list[tuple[int, int, float]] = []
    score_lookup: dict[tuple[int, int], float] = {}
    below_threshold_tracks: set[int] = set()
    for row_idx, i in enumerate(remaining_tracks):
        track = tracks[i]
        track_duration = _track_duration_ms(track)

        for col_idx, f in enumerate(candidate_files):
            tags = file_tags.get(f, {})

            # Duration sanity gate — reject implausible matches before
            # title/artist scoring even runs. Defends against the
            # cross-disc / cross-release wrong-edit problem the post-
            # download integrity check used to catch only AFTER the
            # file had already been moved + tagged + DB-inserted.
            file_duration = tags.get('duration_ms', 0) or 0
            if not duration_sanity_ok(file_duration, track_duration):
                duration_rejected += 1
                # On the FIRST rejection per matcher run, log the actual
                # values so users / reviewers can see whether it's a
                # unit mismatch (seconds vs ms), genuine drift, or some
                # third thing. Logging every rejection would spam the
                # log on a 21-file × 19-track album (399 lines).
                if not sample_rejection_logged:
                    sample_rejection_logged = True
                    raw_dur_ms = track.get('duration_ms')
                    raw_dur = track.get('duration')
                    raw_src = track.get('source') or track.get('_source') or track.get('provider')
                    logger.info(
                        "[Album Matching] First duration rejection in '%s': "
                        "file %r duration_ms=%d, track %r resolved=%d "
                        "(raw duration_ms=%r, raw duration=%r, source=%r)",
                        target_album,
                        os.path.basename(f), file_duration,
                        track.get('name', '?'), track_duration,
                        raw_dur_ms, raw_dur, raw_src,
                    )
                continue

            score = score_file_against_track(
                f, tags, track,
                target_album=target_album,
                similarity=similarity,
            )
            if score >= MATCH_THRESHOLD:
                edges.append((row_idx, col_idx, _pair_weight(score)))
                score_lookup[(row_idx, col_idx)] = score
            else:
                below_threshold_tracks.add(i)

    from core.matching.assignment import max_weight_assignment

    assigned = max_weight_assignment(len(remaining_tracks), len(candidate_files), edges)
    for row_idx, col_idx in assigned:
        i = remaining_tracks[row_idx]
        best_file = candidate_files[col_idx]
        best_score = score_lookup[(row_idx, col_idx)]
        used_files.add(best_file)
        used_track_indices.add(i)
        matches.append({
            'track': tracks[i],
            'file': best_file,
            'confidence': round(best_score, 3),
        })

    # Diagnostic surface — when the matcher returns 0 matches against
    # a non-trivial input, it's nearly always one of: duration gate too
    # strict, title agreement too low, or wrong tracks list passed in.
    # Log a one-line summary at INFO so users grep'ing app.log for
    # "no matches" cases see WHY without needing to bump log level.
    if not matches and (audio_files or tracks):
        logger.info(
            "[Album Matching] No matches: %d files, %d tracks, "
            "%d duration-rejected pairs, %d tracks below threshold. "
            "Album: %r",
            len(audio_files), len(tracks),
            duration_rejected, len(below_threshold_tracks), target_album,
        )

    # Final unmatched list: every file that didn't get used in any
    # phase. Includes quality-dedup losers (lower-quality copies of
    # files we already matched) so the caller can see the full picture.
    # `duplicate_files` names that subset, because the two halves mean
    # opposite things to an importer: a dedup loser is the expected
    # outcome of a healthy album, while an unclaimed file is a song
    # nobody imported. Callers that cannot tell them apart either mark
    # healthy albums 'partial' or silently abandon real songs.
    deduped_set = set(deduped)
    return {
        'matches': matches,
        'unmatched_files': [f for f in audio_files if f not in used_files],
        'duplicate_files': [
            f for f in remaining_files
            if f not in deduped_set and f not in used_files
        ],
    }


# ---------------------------------------------------------------------------
# Album-search disambiguation (variant releases)
# ---------------------------------------------------------------------------
# Metadata sources often return several near-identical album hits ("3
# Nights 4 Days" vs "3 Nights And 4 Days") with nearly the same name
# score. When that happens, prefer the release whose track durations
# align with the staged files.

SIMILAR_ALBUM_SCORE_MARGIN = 0.08


def albums_within_name_margin(
    scored_results: List[Tuple[float, Any]],
    margin: float = SIMILAR_ALBUM_SCORE_MARGIN,
) -> List[Tuple[float, Any]]:
    """Album hits whose name score is within ``margin`` of the top hit.

    Assumes ``scored_results`` is sorted descending by name score. Single
    source of the near-duplicate window so the worker (deciding which
    tracklists to fetch) and ``pick_album_by_duration_fit`` agree.
    """
    if not scored_results:
        return []
    best = scored_results[0][0]
    return [(score, result) for score, result in scored_results if score >= best - margin]


def extract_tracks_from_album_data(album_data: Any) -> List[Dict[str, Any]]:
    """Normalize track lists from ``get_album`` / ``get_album_metadata`` payloads."""
    if not isinstance(album_data, dict):
        return []
    if 'tracks' in album_data:
        raw = album_data['tracks']
        if isinstance(raw, dict) and 'items' in raw:
            return list(raw['items'] or [])
        if isinstance(raw, dict) and 'data' in raw:
            return list(raw['data'] or [])
        if isinstance(raw, list):
            return list(raw)
    if 'items' in album_data and isinstance(album_data['items'], list):
        return list(album_data['items'])
    return []


def score_album_duration_fit(
    file_tags_by_path: Dict[str, Dict[str, Any]],
    tracks: List[Dict[str, Any]],
) -> float:
    """Return 0..1: share of staged files whose duration matches some album track.

    Prefers ``(disc_number, track_number)`` alignment when tags carry
    a position; falls back to any unused track within
    ``DURATION_TOLERANCE_MS``.
    """
    tagged_files = [
        tags for tags in file_tags_by_path.values()
        if int(tags.get('duration_ms') or 0) > 0
    ]
    if not tagged_files or not tracks:
        return 0.0

    used_track_indices: Set[int] = set()
    matches = 0

    for tags in tagged_files:
        file_dur = int(tags.get('duration_ms') or 0)
        file_track_num = int(tags.get('track_number') or 0)
        file_disc = _coerce_disc_number(tags.get('disc_number'), default=1)
        matched = False

        if file_track_num > 0:
            for idx, track in enumerate(tracks):
                if idx in used_track_indices:
                    continue
                track_num = int(track.get('track_number') or 0)
                track_disc = _extract_track_disc(track)
                track_dur = _track_duration_ms(track)
                # Require a REAL track duration here. duration_sanity_ok() returns True when either
                # side is missing (correct for the main matcher: "don't reject when unsure"), but this
                # is a COMPARATIVE scorer — a tracklist with no durations would otherwise score a
                # perfect fit and beat the album whose real durations actually align.
                if (
                    track_num == file_track_num
                    and track_disc == file_disc
                    and track_dur > 0
                    and duration_sanity_ok(file_dur, track_dur)
                ):
                    used_track_indices.add(idx)
                    matches += 1
                    matched = True
                    break

        if not matched:
            for idx, track in enumerate(tracks):
                if idx in used_track_indices:
                    continue
                if file_disc > 0 and _extract_track_disc(track) != file_disc:
                    continue
                track_dur = _track_duration_ms(track)
                if track_dur > 0 and duration_sanity_ok(file_dur, track_dur):
                    used_track_indices.add(idx)
                    matches += 1
                    matched = True
                    break

    return matches / len(tagged_files)


def pick_album_by_duration_fit(
    scored_results: List[Tuple[float, Any]],
    file_tags_by_path: Dict[str, Dict[str, Any]],
    tracks_by_album_id: Dict[str, List[Dict[str, Any]]],
    *,
    similar_margin: float = SIMILAR_ALBUM_SCORE_MARGIN,
) -> Tuple[Any, float, bool]:
    """Pick the best album search hit when several score similarly on name.

    ``scored_results`` is ``[(name_score, album_result), ...]`` sorted
    descending by name_score. Returns ``(album_result, duration_fit,
    used_duration_tiebreak)``.
    """
    if not scored_results:
        raise ValueError("scored_results must not be empty")

    similar = albums_within_name_margin(scored_results, similar_margin)
    if len(similar) <= 1:
        return similar[0][1], 0.0, False

    has_any_duration = any(
        int(tags.get('duration_ms') or 0) > 0
        for tags in file_tags_by_path.values()
    )
    if not has_any_duration:
        return similar[0][1], 0.0, False

    scored_with_tracks: List[Tuple[float, float, Any]] = []
    for name_score, result in similar:
        album_id = str(getattr(result, 'id', '') or '')
        tracks = tracks_by_album_id.get(album_id)
        if not tracks:
            continue
        fit = score_album_duration_fit(file_tags_by_path, tracks)
        scored_with_tracks.append((fit, name_score, result))

    if len(scored_with_tracks) <= 1:
        fit = scored_with_tracks[0][0] if scored_with_tracks else 0.0
        return similar[0][1], fit, False

    scored_with_tracks.sort(key=lambda item: (item[0], item[1]), reverse=True)
    best_fit, _best_name, best_result = scored_with_tracks[0]
    used_tiebreak = best_result is not similar[0][1]
    return best_result, best_fit, used_tiebreak


__all__ = [
    'TITLE_WEIGHT',
    'ARTIST_WEIGHT',
    'POSITION_WEIGHT',
    'NEAR_POSITION_WEIGHT',
    'CROSS_DISC_POSITION_WEIGHT',
    'ALBUM_WEIGHT',
    'MATCH_THRESHOLD',
    'EXACT_MATCH_CONFIDENCE',
    'DURATION_TOLERANCE_MS',
    'ALBUM_SEARCH_NAME_WEIGHT',
    'ALBUM_SEARCH_ARTIST_WEIGHT',
    'ALBUM_SEARCH_TRACK_COUNT_WEIGHT',
    'ALBUM_SEARCH_THRESHOLD',
    'default_quality_rank',
    'score_album_search_result',
    'dedupe_files_by_position',
    'score_file_against_track',
    'find_exact_id_matches',
    'duration_sanity_ok',
    'match_files_to_tracks',
    'SIMILAR_ALBUM_SCORE_MARGIN',
    'albums_within_name_margin',
    'extract_tracks_from_album_data',
    'score_album_duration_fit',
    'pick_album_by_duration_fit',
]
