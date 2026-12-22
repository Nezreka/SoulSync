"""Staging-folder match shortcut for downloads.

`try_staging_match(task_id, batch_id, track, deps)` is the per-track
shortcut the task worker calls before kicking off a Soulseek search.
If the user has dropped audio files matching the track into the
configured staging folder, we copy directly to the transfer dir and
hand off to post-processing — skipping the network round-trip entirely.

1. Pull the staging-file cache for the batch (one scan per batch).
2. Compute version-aware title + artist similarity against each staging
   entry; require title >= 0.80 and combined score >= 0.75.
   Score weighting flips based on whether artist info is available on
   both sides:
   - both have artist: 0.55*title + 0.45*artist
   - either side missing artist: 0.80*title + 0.20*artist (lean on title)
3. Copy the matched file to the transfer dir (suffix "_staging" if a
   file with that name already exists).
4. Mark the task as 'post_processing' with username='staging'.
5. Build a synthetic spotify_artist / spotify_album context (mirrors
   the modal-worker's logic so the path template applies cleanly) and
   store it in matched_downloads_context under "staging_<task_id>".
6. Hand off to `_post_process_matched_download_with_verification` which
   does tagging, path building, AcoustID verification, and DB insertion.

Returns True if the staging shortcut won; False to fall through to the
normal Soulseek search path.

Lifted verbatim from web_server.py. Wide dependency surface
(matching_engine, post-processing helper, file-system helpers, staging
cache, runtime state) all injected via `StagingDeps`.
"""

from __future__ import annotations

from utils.logging_config import get_logger
import os
import re
from dataclasses import dataclass
from typing import Any, Callable

# `shutil` and `SequenceMatcher` are imported inline inside try_staging_match()
# to keep the lift byte-identical with the original web_server.py function body.

from core.runtime_state import (
    download_tasks,
    matched_context_lock,
    matched_downloads_context,
    tasks_lock,
)
from core.text.title_match import strip_with_credits

logger = get_logger("downloads.staging")


def _coerce_positive_int(value: Any, default: int = 0) -> int:
    try:
        coerced = int(str(value).split('/')[0])
    except (TypeError, ValueError):
        return default
    return coerced if coerced > 0 else default


def _extract_explicit_track_number(filename: str) -> int:
    """Extract a track number only when the filename visibly carries one."""
    basename = os.path.splitext(os.path.basename(str(filename or '')))[0].strip()
    if not basename:
        return 0

    match = re.match(r"^\d[\-\.](\d{1,2})\s*[\-\.]\s*", basename)
    if match:
        num = int(match.group(1))
        return num if 1 <= num <= 99 else 0

    match = re.match(r"^\(?(\d{1,3})\)?\s*[\-\.)\]]\s*", basename)
    if match:
        num = int(match.group(1))
        return num if 1 <= num <= 999 else 0

    return 0


def _extract_release_filename_title(stem: str) -> str:
    """Extract the trailing title segment from a release-style filename stem.

    Slskd album bundles often arrive untagged with stems like
    'Artist - Album - 03 - Title' or '03 - Title'. The full stem is too
    noisy to fuzzy-match against a clean Spotify title, so when we
    detect a bare track-number segment between ' - ' delimiters we
    return the trailing segments as an extra match candidate.

    Returns '' when no clear track-number signal is present so we don't
    accidentally extract tails from real song titles that legitimately
    contain ' - ' (e.g. 'Hold Me - Live').
    """
    if not stem:
        return ''
    parts = [p.strip() for p in stem.split(' - ') if p.strip()]
    if len(parts) < 2:
        return ''
    for i, part in enumerate(parts):
        if re.fullmatch(r'\d{1,3}', part) and i < len(parts) - 1:
            return ' - '.join(parts[i + 1:]).strip()
    return ''


def _filename_artist_title_guesses(stem: str) -> list[tuple[str, str]]:
    """(artist, title) guesses from an untagged release-style filename.

    torrent rips often come untagged with names like 'Artist_-_Title',
    'NN - Artist - Title' or 'Artist - Album - NN - Title'. the whole stem
    never scores against a clean title because the artist is glued on.
    these are only guesses, the caller keeps one only when the guessed
    artist really matches the wanted artist, so 'Hold Me - Live' can't
    get split into an artist and a title and match something it isn't.
    """
    text = re.sub(r'_+', ' ', str(stem or ''))
    text = re.sub(r'\s+', ' ', text).strip()
    parts = [p.strip() for p in text.split(' - ') if p.strip()]
    if len(parts) < 2:
        return []
    # '01. Artist - Title' carries the number on the first segment
    lead = re.match(r'^\d{1,3}\.\s+(.+)$', parts[0])
    if lead:
        parts = [lead.group(1)] + parts[1:]
    guesses: list[tuple[str, str]] = []
    if re.fullmatch(r'\d{1,3}', parts[0]):
        # NN - Artist - Title
        if len(parts) >= 3:
            guesses.append((parts[1], ' - '.join(parts[2:])))
    else:
        # Artist - Album - NN - Title
        for i in range(1, len(parts) - 1):
            if re.fullmatch(r'\d{1,3}', parts[i]):
                guesses.append((parts[0], ' - '.join(parts[i + 1:])))
                break
        # Artist - Title
        guesses.append((parts[0], ' - '.join(parts[1:])))
    return guesses



_YEAR = re.compile(r'^(?:19|20)\d{2}$')
_ROMAN = re.compile(r'^(?=[ivxl]{2,}$)l?x{0,3}(?:ix|iv|v?i{0,3})$')
_HAS_DIGIT = re.compile(r'\d')


_NUMBERING_WORDS = frozenset({
    'part', 'pt', 'vol', 'volume', 'chapter', 'chap', 'movement', 'mvt',
    'act', 'book', 'no', 'episode', 'ep', 'teil', 'partie', 'tome',
})


def _title_numbers(words: list[str], other: list[str] = ()) -> set[str]:
    """The words of a title that number it: "billy 4", "part iii",
    "comptine n03", "quelque part v live". Years are not ("2019 remaster" is
    a remaster, not track 2019). A one-letter numeral (i, v, x) counts only
    where a numeral belongs -- last word, after "part"/"vol"/..., or where the
    other title has a roman numeral -- so "what i got" keeps its pronoun."""
    numbers = {w for w in words if _HAS_DIGIT.search(w) and not _YEAR.match(w)}
    numbers |= {w for w in words if _ROMAN.match(w)}
    for i, w in enumerate(words):
        if w not in ('i', 'v', 'x'):
            continue
        if (i == len(words) - 1
                or (i and words[i - 1] in _NUMBERING_WORDS)
                or (i < len(other) and (_ROMAN.match(other[i]) or other[i] in ('i', 'v', 'x'))
                    and other[i] != w)):
            numbers.add(w)
    # "n01" and "1" are the same number
    return {re.sub(r'^\D*0*(?=\d)', '', w) if _HAS_DIGIT.search(w) else w for w in numbers}


def _title_similarity(expected: str, candidate: str) -> float:
    """SequenceMatcher on two normalized titles, without what they share.

    Two different songs from one remastered album end in the same qualifier,
    and a ratio over the whole string reports that qualifier: "wilderness 2019
    digital master" against "interzone 2019 digital master" is 0.85, above
    the 0.80 bar, and Interzone was claimed for Wilderness. So trailing words
    both titles share are left out before comparing, as long as something is
    left on each side.

    And the number of a title is part of its name: "billy 1" / "billy 4",
    "part ii" / "part iii", "comptine n01" / "comptine n03" are 0.86 to 0.97
    apart and different tracks. Only when both titles carry a number: an
    audiobook asks for "Der Fall" and its parts are staged as "Der Fall (Teil
    05)", which the track number then tells apart.
    """
    from difflib import SequenceMatcher

    if expected == candidate:
        return 1.0
    a, b = expected.split(), candidate.split()
    numbers_a, numbers_b = _title_numbers(a, b), _title_numbers(b, a)
    if numbers_a and numbers_b and numbers_a != numbers_b:
        return 0.0
    while len(a) > 1 and len(b) > 1 and a[-1] == b[-1]:
        a, b = a[:-1], b[:-1]
    return SequenceMatcher(None, ' '.join(a), ' '.join(b)).ratio()

# A bracket segment that only says which pressing this is: "(2019 Digital
# Master)", "(Remastered 1998)", "(40th Anniversary Edition)". The title the
# metadata source gives and the one in the file disagree on these all the time
# ("Bad Girl (Remastered 2008)" against "Bad Girl"), and they never name a
# different recording. Only whole segments go: "(Dub / Bonus Track)" keeps
# "Dub", "(Single Version; 2003 Remaster)" keeps "Single Version".
_EDITION_SEGMENT = re.compile(
    r'^(?:\d{4}\s+)?(?:digital(?:ly)?\s+|stereo\s+|mono\s+)?'
    r'(?:re-?\s?master(?:ed)?|remasteris[ée]e?(?:\s+en)?|remasterizad[oa]|rimasterizzat[oa]|digital\s+master|deluxe(?:\s+edition)?|expanded(?:\s+edition)?|'
    r'\d+(?:st|nd|rd|th)\s+anniversary(?:\s+edition)?|anniversary\s+edition|bonus\s+track)'
    r'(?:\s+(?:version|edition))?(?:\s+\d{4})?$'
    r'|^\d{4}$',
    re.IGNORECASE,
)
_BRACKETED = re.compile(r'\s*([\(\[])([^()\[\]]*)([\)\]])')


def _strip_edition_annotations(title: str) -> str:
    """The title without what only names its edition; "(Live at <venue>,
    <date>)" becomes "(Live)" -- the venue is the edition, live is not."""
    def keep(match):
        parts = [p.strip() for p in re.split(r'\s*[;/,]\s*|\s+-\s+', match.group(2))]
        kept = [p for p in parts if p and not _EDITION_SEGMENT.match(p)]
        if not kept:
            return ' '
        if re.match(r'live\b', kept[0], re.IGNORECASE):
            kept = ['Live']
        return f' {match.group(1)}{"; ".join(kept)}{match.group(3)}'

    title = _BRACKETED.sub(keep, str(title or ''))
    title = re.sub(r'\s+-\s+(?:\d{4}\s+)?(?:digital\s+)?re-?master(?:ed)?(?:\s+\d{4})?(?:\s+version)?\s*$',
                   '', title, flags=re.IGNORECASE)
    title = re.sub(r'\s+-\s+live\b.*$', ' (Live)', title, flags=re.IGNORECASE)
    return ' '.join(title.split())


# An exact title outranks one that only matches once its edition is set
# aside: an album holding both "Too Much Too Young" and "Too Much Too Young
# (2002 Remaster)" must give each task its own file. 0.97 of 1.0 still clears
# the 0.80 bar.
_EDITION_MATCH_WEIGHT = 0.97


def _edition_variants(variants: list[str], title: Any, normalize: Callable[[str], str]) -> list[str]:
    """`_staging_title_variants` of the title with its edition set aside, minus
    the ones already in `variants`."""
    stripped = _staging_title_variants(_strip_edition_annotations(str(title or '')), normalize)
    tail = _extract_release_filename_title(str(title or ''))
    stripped += [v for v in _staging_title_variants(_strip_edition_annotations(tail), normalize)
                 if v not in stripped]
    return [v for v in stripped if v not in variants]


def _best_title_similarity(wanted: list[str], wanted_edition: list[str],
                           staged: list[str], staged_edition: list[str]) -> float:
    exact = max((_title_similarity(a, b) for a in wanted for b in staged), default=0.0)
    if exact >= 1.0:
        return exact
    if wanted_edition and staged_edition:
        # both carry an edition note, and it says nothing about which song:
        # "La lettre (Remasterisé en 2002)" against "Plus d'été (Remasterisé
        # en 2004)" is 0.83 as written, 0.56 without the notes
        return _EDITION_MATCH_WEIGHT * max(
            _title_similarity(a, b) for a in wanted_edition for b in staged_edition)
    edition = max((_title_similarity(a, b)
                   for a in wanted + wanted_edition for b in staged + staged_edition), default=0.0)
    return max(exact, edition * _EDITION_MATCH_WEIGHT)


def _staging_title_variants(title: Any, normalize: Callable[[str], str]) -> list[str]:
    """Return conservative title variants for release-file matching.

    Torrent / usenet release files often encode featured artists in the
    filename/title while streaming metadata keeps them in the artist credit.
    Strip only feature/bonus noise here; keep version words like remix,
    extended, live, acoustic, etc. so distinct recordings do not collapse.
    """
    raw = str(title or '').strip()
    if not raw:
        return []

    compacted_separators = re.sub(r'[_]+', ' ', raw)
    compacted_separators = re.sub(r'\s+', ' ', compacted_separators).strip()

    without_feat = re.sub(
        r'\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring)\s+[^)\]]*[\)\]]',
        '',
        strip_with_credits(compacted_separators),
        flags=re.IGNORECASE,
    )
    without_feat = re.sub(
        r'\s+(?:feat\.?|ft\.?|featuring)\s+.*$',
        '',
        without_feat,
        flags=re.IGNORECASE,
    )
    without_bonus = re.sub(
        r'\s*[\(\[]\s*bonus\s+track\s*[\)\]]',
        '',
        without_feat,
        flags=re.IGNORECASE,
    )

    release_tail = _extract_release_filename_title(compacted_separators)

    variants: list[str] = []
    for candidate in (raw, compacted_separators, without_feat, without_bonus, release_tail):
        normalized = normalize(candidate)
        if normalized and normalized not in variants:
            variants.append(normalized)
    return variants


# A staged file whose track number is the wanted track's own number gets this
# much extra score. Only ever a tie-break: the title and artist scores decide
# which files are candidates at all, and a better title match (0.05 and up) is
# never overruled by a number.
_TRACK_NUMBER_TIEBREAK = 0.02


def _wanted_track_position(task_id, track) -> tuple[int, int]:
    """(track number, disc number) the task is asking for, 0 where unknown."""
    number = _coerce_positive_int(getattr(track, 'track_number', 0), 0)
    disc = _coerce_positive_int(getattr(track, 'disc_number', 0), 0)
    if not number or not disc:
        with tasks_lock:
            info = (download_tasks.get(task_id) or {}).get('track_info') or {}
        if isinstance(info, dict):
            number = number or _coerce_positive_int(info.get('track_number'), 0) \
                or _coerce_positive_int(info.get('trackNumber'), 0)
            disc = disc or _coerce_positive_int(info.get('disc_number'), 0) \
                or _coerce_positive_int(info.get('discNumber'), 0)
    return number, disc


def _staged_track_position(staged) -> tuple[int, int]:
    """(track number, disc number) a staged file carries: tags first, then a
    number visibly at the front of the file name."""
    number = _coerce_positive_int(staged.get('track_number'), 0) \
        or _extract_explicit_track_number(staged.get('full_path', ''))
    return number, _coerce_positive_int(staged.get('disc_number'), 0)


@dataclass
class StagingDeps:
    """Bundle of cross-cutting deps the staging-match helper needs."""
    config_manager: Any
    matching_engine: Any
    get_staging_file_cache: Callable[[str], list]
    docker_resolve_path: Callable[[str], str]
    post_process_matched_download_with_verification: Callable
    # Optional batch-field accessor. Returns ``download_batches[batch_id].get(field)``
    # when the runtime state is available, ``None`` otherwise. Injected so
    # this module doesn't have to import from runtime_state directly —
    # keeps the dep surface explicit and the function unit-testable
    # without a live batch dict.
    get_batch_field: Callable[[str, str], Any] = None    # type: ignore[assignment]


def try_staging_match(task_id, batch_id, track, deps: StagingDeps):
    """Check if a matching file exists in the staging folder before downloading.

    Returns True if a match was found and the file was moved to the transfer folder.
    Returns False to fall through to normal download.

    Every silent-False exit point logs at INFO with the rejection reason
    so #706 / #708-class "track staged but never imported, ends up
    re-added to wishlist" loops can be diagnosed from app.log without
    a re-instrumentation round-trip. Per-candidate skips log at DEBUG
    so the noise stays out of INFO unless explicitly turned up.
    """
    track_title = (track.name or '').strip() if hasattr(track, 'name') else ''
    track_artist = (track.artists[0] if (hasattr(track, 'artists') and track.artists) else '').strip()
    # Compact identifier for the log lines below so a multi-batch
    # wishlist run can be greppable per-track.
    _track_label = f"'{track_title}' by '{track_artist}'"

    staging_files = deps.get_staging_file_cache(batch_id or task_id)
    if not staging_files:
        logger.info(
            "[Staging] No match attempted for %s — staging cache empty for batch %s",
            _track_label, batch_id or task_id,
        )
        return False

    if not track_title:
        logger.info(
            "[Staging] No match attempted for task %s — track has empty title",
            task_id,
        )
        return False

    from difflib import SequenceMatcher
    normalize = deps.matching_engine.normalize_string
    version_detector = getattr(type(deps.matching_engine), 'detect_version_type', None)
    wanted_version = (
        deps.matching_engine.detect_version_type(track_title)[0]
        if callable(version_detector) else None
    )
    norm_title = normalize(track_title)
    norm_artist = normalize(track_artist)
    title_variants = _staging_title_variants(track_title, normalize) or [norm_title]
    same_named_version = wanted_version not in (None, 'original')
    score_title_variants = title_variants
    if same_named_version:
        score_title_variants = [
            re.sub(r'\bversion\b', ' ', value).strip()
            for value in title_variants
        ]
    score_title_edition = _edition_variants(title_variants, track_title, normalize)
    if same_named_version:
        score_title_edition = [re.sub(r'\bversion\b', ' ', v).strip() for v in score_title_edition]

    # files this task already claimed and the import turned down. offering
    # one again just repeats the refusal, and the real search never runs
    with tasks_lock:
        tried = set(download_tasks.get(task_id, {}).get('staging_tried_paths') or ())

    best_match = None
    best_score = 0.0
    best_rank = 0.0
    wanted_number, wanted_disc = _wanted_track_position(task_id, track)
    # Track per-candidate scoring so the rejection log can show the
    # near-miss that DID exist (useful when title-sim is 0.79 — one
    # point below the threshold).
    candidate_scores: list = []

    for sf in staging_files:
        if sf.get('full_path') in tried:
            logger.debug(
                "[Staging] Skip candidate %s — this task already tried it",
                os.path.basename(sf.get('full_path', '?')),
            )
            continue
        sf_title_variants = _staging_title_variants(sf['title'], normalize)
        sf_norm_artist = normalize(sf['artist'])

        if not sf_title_variants:
            logger.debug(
                "[Staging] Skip candidate %s — no usable title variants",
                os.path.basename(sf.get('full_path', '?')),
            )
            continue

        # Title similarity (primary)
        candidate_version = (
            deps.matching_engine.detect_version_type(sf['title'])[0]
            if callable(version_detector) else None
        )
        if wanted_version is not None and candidate_version != wanted_version:
            logger.debug(
                "[Staging] Skip candidate %s — version mismatch (%s vs %s)",
                os.path.basename(sf.get('full_path', '?')),
                wanted_version,
                candidate_version,
            )
            continue
        score_candidate_variants = sf_title_variants
        if same_named_version:
            score_candidate_variants = [
                re.sub(r'\bversion\b', ' ', value).strip()
                for value in sf_title_variants
            ]

        candidate_edition = _edition_variants(sf_title_variants, sf['title'], normalize)
        if same_named_version:
            candidate_edition = [re.sub(r'\bversion\b', ' ', v).strip() for v in candidate_edition]
        title_sim = _best_title_similarity(score_title_variants, score_title_edition,
                                           score_candidate_variants, candidate_edition)

        # an untagged file: try reading the artist and title out of the
        # filename. only kept when the guessed artist matches, so this can
        # add a match but never loosen one
        guessed = None
        if (norm_artist and not sf_norm_artist and not sf.get('track_artist')
                and sf['title'] == os.path.splitext(
                    os.path.basename(str(sf.get('full_path') or '')))[0]):
            for g_artist, g_title in _filename_artist_title_guesses(sf['title']):
                g_artist_sim = SequenceMatcher(None, norm_artist, normalize(g_artist)).ratio()
                if g_artist_sim < 0.80:
                    continue
                g_variants = _staging_title_variants(g_title, normalize)
                if same_named_version:
                    g_variants = [re.sub(r'\bversion\b', ' ', v).strip() for v in g_variants]
                if not g_variants:
                    continue
                g_edition = _edition_variants(g_variants, g_title, normalize)
                if same_named_version:
                    g_edition = [re.sub(r'\bversion\b', ' ', v).strip() for v in g_edition]
                g_title_sim = _best_title_similarity(score_title_variants, score_title_edition,
                                                     g_variants, g_edition)
                if g_title_sim < 0.80:
                    continue
                g_combined = (g_title_sim * 0.55) + (g_artist_sim * 0.45)
                if guessed is None or g_combined > guessed[2]:
                    guessed = (g_title_sim, g_artist_sim, g_combined)

        if title_sim < 0.80 and guessed is None:
            logger.debug(
                "[Staging] Skip candidate %s — title_sim=%.2f below 0.80 threshold (%s vs %s)",
                os.path.basename(sf.get('full_path', '?')),
                title_sim, norm_title, '|'.join(sf_title_variants[:3]),
            )
            candidate_scores.append((sf, title_sim, None, 0.0))
            continue

        # Artist similarity (secondary). the per-track artist counts too, so a
        # compilation file tagged 'Various Artists' still matches its performer
        sf_track_artist = normalize(sf.get('track_artist') or '')
        artist_sim = 0.0
        if norm_artist and sf_norm_artist:
            artist_sim = SequenceMatcher(None, norm_artist, sf_norm_artist).ratio()
            if sf_track_artist and sf_track_artist != sf_norm_artist:
                artist_sim = max(artist_sim, SequenceMatcher(None, norm_artist, sf_track_artist).ratio())
        elif not norm_artist and not sf_norm_artist:
            artist_sim = 0.5  # Both unknown — neutral
        elif norm_artist and not sf_norm_artist:
            artist_sim = 0.3  # Staging file lacks artist — partial credit if title is strong
        elif sf_norm_artist and not norm_artist:
            artist_sim = 0.3  # Track lacks artist — same partial credit

        # Combined score: title-weighted (these are user-curated staging files)
        # If artist info is available, require it to match. If not, lean on title.
        if norm_artist and sf_norm_artist:
            combined = (title_sim * 0.55) + (artist_sim * 0.45)
        else:
            combined = (title_sim * 0.80) + (artist_sim * 0.20)
        if title_sim < 0.80:
            combined = 0.0      # the whole-stem reading failed, only the guess can count

        if guessed is not None and guessed[2] > combined:
            title_sim, artist_sim, combined = guessed

        candidate_scores.append((sf, title_sim, artist_sim, combined))

        # Several files can score the same: the parts of one audiobook are
        # all titled alike ('Chapter', 'Teil 03'), so the title cannot tell them
        # apart and the first file in the folder won every task. That pairs
        # tracks with the wrong file, trips the length check on the real pair
        # and sends two tasks after one file. The track number breaks the tie.
        rank = combined
        if combined >= 0.75 and wanted_number:
            file_number, file_disc = _staged_track_position(sf)
            disc_agrees = not (wanted_disc and file_disc) or wanted_disc == file_disc
            if file_number == wanted_number and disc_agrees:
                rank += _TRACK_NUMBER_TIEBREAK

        if rank > best_rank:
            best_rank = rank
            best_score = combined
            best_match = sf

    # A private album-bundle staging folder holds exactly this album's files, so
    # the track number is not a hint there, it is the identity: take the file
    # that carries the wanted number whenever it is an acceptable title match at
    # all, however the title similarities of its look-alikes happen to rank.
    # (Parts of one audiobook are titled alike, and the similarity then varies
    # with the length of the part marker, which has nothing to do with the track.)
    if wanted_number and deps.get_batch_field is not None and batch_id:
        try:
            private_bundle = bool(deps.get_batch_field(batch_id, 'album_bundle_private_staging'))
        except Exception as _exc:  # noqa: BLE001
            logger.debug("get_batch_field failed: %s", _exc)
            private_bundle = False
        if private_bundle:
            numbered = []
            for sf, _title_sim, _artist_sim, _combined in candidate_scores:
                if _combined < 0.75:
                    continue
                file_number, file_disc = _staged_track_position(sf)
                disc_agrees = not (wanted_disc and file_disc) or wanted_disc == file_disc
                if file_number == wanted_number and disc_agrees:
                    numbered.append((_combined, sf))
            if numbered:
                best_score, best_match = max(numbered, key=lambda pair: pair[0])

    # Require high confidence to avoid false positives
    if not best_match or best_score < 0.75:
        # Log the rejection with the best near-miss so we can see why
        # the staged files didn't claim this wishlist track. Pre-fix
        # this returned False silently and the loop "download album,
        # stage files, never claim them, re-add to wishlist" was
        # impossible to debug from logs alone.
        if candidate_scores:
            near_miss = max(candidate_scores, key=lambda c: c[3])
            sf, title_sim, artist_sim, combined = near_miss
            logger.info(
                "[Staging] No match for %s in batch %s — best candidate %s "
                "(title_sim=%.2f, artist_sim=%s, combined=%.2f) below 0.75 threshold",
                _track_label, batch_id or task_id,
                os.path.basename(sf.get('full_path', '?')),
                title_sim,
                f"{artist_sim:.2f}" if artist_sim is not None else 'n/a',
                combined,
            )
        else:
            logger.info(
                "[Staging] No match for %s in batch %s — %d staging files "
                "but none had usable title variants",
                _track_label, batch_id or task_id, len(staging_files),
            )
        return False

    logger.info(f"[Staging] Match found for '{track_title}' by '{track_artist}': "
          f"{os.path.basename(best_match['full_path'])} (score: {best_score:.2f})")

    # Copy the file to the transfer folder
    try:
        transfer_dir = deps.docker_resolve_path(deps.config_manager.get('soulseek.transfer_path', './Transfer'))
        # an own-library profile's batch lands in its folder (#1199)
        try:
            from core.imports.paths import import_owner_id, library_root_for_profile
            transfer_dir = library_root_for_profile(import_owner_id({'batch_id': batch_id})) or transfer_dir
        except Exception as _root_err:  # noqa: BLE001
            logger.debug(f"[Staging] per-profile root lookup failed: {_root_err}")
        # a Lidarr album bundle's files are imported into Lidarr's own folder
        # (lidarr_download.transfer_path), so stage them there too; with
        # import_through_lidarr every source's files wait there for Lidarr
        if batch_id and deps.get_batch_field is not None:
            try:
                from core.imports.paths import imports_through_lidarr, lidarr_transfer_root
                if (imports_through_lidarr()
                        or deps.get_batch_field(batch_id, 'album_bundle_source') == 'lidarr'):
                    transfer_dir = lidarr_transfer_root() or transfer_dir
            except Exception as _exc:  # noqa: BLE001
                logger.debug("lidarr staging root lookup failed: %s", _exc)
        dest_filename = os.path.basename(best_match['full_path'])
        # into its own folder in the library's hidden staging folder, never the
        # library root: the import tags it there and its last step into
        # Artist/Album is a same-drive rename, so the media server and the
        # folder watcher only ever see the finished file (storm: navidrome kept
        # "missing file" ghosts of root copies). it keeps its name (track
        # numbers are read from it), and its own folder means no clash.
        import tempfile
        from core.downloads.atomic_album_publish import release_copies_dir
        copies = release_copies_dir(transfer_dir)
        if copies:
            dest_path = os.path.join(tempfile.mkdtemp(prefix="staged-", dir=copies), dest_filename)
        else:
            # staging unusable (logged with the folder and its owner): the old
            # direct copy, so the match still imports
            os.makedirs(transfer_dir, exist_ok=True)
            dest_path = os.path.join(transfer_dir, dest_filename)
            if os.path.exists(dest_path):
                base, ext = os.path.splitext(dest_filename)
                dest_path = os.path.join(transfer_dir, f"{base}_staging{ext}")

        import shutil
        # held before the copy lands: the folder watcher leaves it to the
        # pipeline, which releases it when post-processing is done
        from core.imports import in_flight
        in_flight.hold(dest_path)
        shutil.copy2(best_match['full_path'], dest_path)
        from core.downloads.atomic_album_publish import note_copy
        note_copy(dest_path, best_match['full_path'])
        logger.info(f"[Staging] Copied into the library's staging folder: {dest_path}")

        # Mark task as completed with staging context.
        # If the batch was populated by the torrent / usenet album-bundle
        # flow, prefer that provenance label over generic 'staging' so the
        # download history reflects the real source. The accessor is
        # injected via StagingDeps so this module doesn't reach into
        # runtime_state directly (see deps.get_batch_field docstring).
        _provenance_override = None
        if batch_id and deps.get_batch_field is not None:
            try:
                _provenance_override = deps.get_batch_field(batch_id, 'album_bundle_source')
            except Exception as _exc:
                logger.debug("get_batch_field failed: %s", _exc)
        _provenance_username = _provenance_override or 'staging'
        _private_album_bundle_staging = False
        if batch_id and deps.get_batch_field is not None:
            try:
                _private_album_bundle_staging = bool(
                    deps.get_batch_field(batch_id, 'album_bundle_private_staging')
                )
            except Exception as _exc:
                logger.debug("get_batch_field failed: %s", _exc)
        with tasks_lock:
            if task_id in download_tasks:
                download_tasks[task_id]['status'] = 'post_processing'
                download_tasks[task_id]['filename'] = dest_path
                download_tasks[task_id]['username'] = _provenance_username
                download_tasks[task_id]['staging_match'] = True
                tried_paths = set(download_tasks[task_id].get('staging_tried_paths') or ())
                tried_paths.add(best_match['full_path'])
                download_tasks[task_id]['staging_tried_paths'] = tried_paths

        if _private_album_bundle_staging:
            try:
                os.remove(best_match['full_path'])
                logger.debug("[Staging] Removed private album-bundle staging file: %s", best_match['full_path'])
            except FileNotFoundError:
                pass
            except Exception as _exc:
                logger.debug("[Staging] Could not remove private album-bundle staging file: %s", _exc)

        # Run post-processing (tagging, AcoustID verification, path building)
        context_key = f"staging_{task_id}"
        with tasks_lock:
            _task = download_tasks.get(task_id, {})
            track_info = _task.get('track_info', {})
            from core.imports.upgrade_intent import CONTEXT_KEY as _UPGRADE_INTENT_KEY
            server_upgrade_intent = _task.get(_UPGRADE_INTENT_KEY)
        if not isinstance(track_info, dict):
            track_info = {}
        else:
            track_info = dict(track_info)

        # Build spotify_artist / spotify_album context so post-processing can apply
        # the path template. Without these, _post_process_matched_download returns
        # early and the file stays at the transfer root with its original filename.
        # Mirror the context-building logic from the sync modal worker.
        has_explicit_context = track_info.get('_is_explicit_album_download', False)

        if has_explicit_context:
            explicit_artist = track_info.get('_explicit_artist_context', {})
            if isinstance(explicit_artist, str):
                explicit_artist = {'name': explicit_artist}
            elif not isinstance(explicit_artist, dict):
                explicit_artist = {}
            spotify_artist_ctx = {
                'id': explicit_artist.get('id', 'staging'),
                'name': explicit_artist.get('name', track_artist),
                'genres': explicit_artist.get('genres', [])
            }
            explicit_album = track_info.get('_explicit_album_context', {})
            if not isinstance(explicit_album, dict):
                explicit_album = {}
            _album_image_url = explicit_album.get('image_url')
            if not _album_image_url and explicit_album.get('images'):
                _imgs = explicit_album['images']
                if isinstance(_imgs, list) and _imgs:
                    _album_image_url = _imgs[0].get('url') if isinstance(_imgs[0], dict) else None
            spotify_album_ctx = {
                'id': explicit_album.get('id', 'staging'),
                'name': explicit_album.get('name', getattr(track, 'album', '') or ''),
                'release_date': explicit_album.get('release_date', ''),
                'image_url': _album_image_url,
                'album_type': explicit_album.get('album_type', 'album'),
                'album_type_locked': bool(explicit_album.get('album_type_locked')),
                'duration_ms': explicit_album.get('duration_ms') or 0,
                'total_tracks': explicit_album.get('total_tracks', 0),
                'total_discs': explicit_album.get('total_discs', 1),
                'artists': explicit_album.get('artists') or [{'name': track_info.get('_fallback_album_artist') or spotify_artist_ctx.get('name', '')}]
            }
            is_album_ctx = True
            has_clean_data = True
        else:
            fallback_album = track_info.get('album', {})
            if isinstance(fallback_album, str):
                fallback_album = {'name': fallback_album}
            elif not isinstance(fallback_album, dict):
                fallback_album = {}
            track_album_name = getattr(track, 'album', '') or fallback_album.get('name', '') or ''
            spotify_artist_ctx = {
                'id': 'staging',
                'name': track_artist or 'Unknown',
                'genres': []
            }
            spotify_album_ctx = {
                'id': 'staging',
                'name': track_album_name,
                'release_date': fallback_album.get('release_date', ''),
                'image_url': fallback_album.get('image_url'),
                'album_type': fallback_album.get('album_type', 'album'),
                'album_type_locked': bool(fallback_album.get('album_type_locked')),
                'total_tracks': fallback_album.get('total_tracks', 0),
                'total_discs': fallback_album.get('total_discs', 1),
                'artists': [{'name': track_artist}] if track_artist else []
            }
            is_album_ctx = bool(
                track_album_name and
                track_album_name.strip() and
                track_album_name.lower() not in ('unknown album', '') and
                track_album_name.lower() != track_title.lower()
            )
            has_clean_data = bool(track_title and track_artist and track_album_name)

        file_track_number = (
            _coerce_positive_int(best_match.get('track_number'), 0) or
            _extract_explicit_track_number(best_match.get('full_path', ''))
        )
        file_disc_number = _coerce_positive_int(best_match.get('disc_number'), 0)
        if _private_album_bundle_staging:
            track_number = (
                file_track_number or
                _coerce_positive_int(track_info.get('track_number'), 0) or
                _coerce_positive_int(track_info.get('trackNumber'), 0) or
                _coerce_positive_int(getattr(track, 'track_number', 0), 0) or
                1
            )
            disc_number = (
                file_disc_number or
                _coerce_positive_int(track_info.get('disc_number'), 0) or
                _coerce_positive_int(track_info.get('discNumber'), 0) or
                _coerce_positive_int(getattr(track, 'disc_number', 0), 0) or
                1
            )
        else:
            track_number = (
                _coerce_positive_int(track_info.get('track_number'), 0) or
                _coerce_positive_int(track_info.get('trackNumber'), 0) or
                _coerce_positive_int(getattr(track, 'track_number', 0), 0) or
                file_track_number
            )
            disc_number = (
                _coerce_positive_int(track_info.get('disc_number'), 0) or
                _coerce_positive_int(track_info.get('discNumber'), 0) or
                _coerce_positive_int(getattr(track, 'disc_number', 0), 0) or
                file_disc_number or
                1
            )
        track_info['track_number'] = track_number
        track_info['disc_number'] = disc_number

        context = {
            'track_info': track_info,
            'spotify_artist': spotify_artist_ctx,
            'spotify_album': spotify_album_ctx,
            'original_search_result': {
                'username': _provenance_username,
                'filename': best_match.get('full_path', ''),
                'title': track_title,
                'artist': track_artist,
                'spotify_clean_title': track_title,
                'spotify_clean_album': spotify_album_ctx.get('name', ''),
                'spotify_clean_artist': track_artist,
                'track_number': track_number,
                'disc_number': disc_number,
            },
            'is_album_download': is_album_ctx,
            'has_clean_spotify_data': has_clean_data,
            'staging_source': True,
        }
        from core.imports.upgrade_intent import attach_upgrade_intent
        attach_upgrade_intent(context, server_upgrade_intent)

        # Store context in the matched downloads context store (used by post-processing)
        with matched_context_lock:
            matched_downloads_context[context_key] = context

        # Trigger post-processing which handles tagging, path building, and DB insertion
        try:
            deps.post_process_matched_download_with_verification(context_key, context, dest_path, task_id, batch_id)
        finally:
            # the import moved it out, kept the library's own file, or failed.
            # a copy it didn't take goes with its folder, but only while the
            # original is still in the import folder: a private album bundle
            # removed its original above, and then the copy is the only one
            # (the startup sweep moves a leftover to the recycle bin, never
            # deletes it)
            from core.downloads.atomic_album_publish import discard_unused_copy
            discard_unused_copy(dest_path, original=best_match['full_path'])
        return True

    except Exception as e:
        logger.error(f"[Staging] Failed to use staging file: {e}")
        return False
