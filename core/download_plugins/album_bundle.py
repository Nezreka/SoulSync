"""Shared helpers for the album-bundle download flow.

The torrent and usenet download plugins both implement a
``download_album_to_staging`` method that searches Prowlarr for a
whole release, hands it to the active downloader, walks the
resulting audio files, and copies them into the staging folder. The
two implementations share the same release-picker heuristic and the
same staging-path collision logic.

Pulled out of ``core/download_plugins/torrent.py`` so the usenet
plugin doesn't have to import private helpers from a sibling
plugin (Cin's "no leaky module boundaries" standard).

Also exposes ``atomic_copy_to_staging`` — the audio file is copied
to a ``.tmp.<random>`` sidecar first and atomically renamed onto its
final extension. The Auto-Import worker filters by audio extension
so the in-flight ``.tmp`` file is never picked up mid-copy, closing
the race between the album-bundle copy loop and Auto-Import's
folder scan.
"""

from __future__ import annotations

import math
import re
import shutil
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from core.quality.release_format import release_revision
from core.settings import config_manager
from core.text.normalize import spell_out_umlauts
from utils.logging_config import get_logger

logger = get_logger("download_plugins.album_bundle")

# Minimum album-title relevance a Prowlarr candidate must clear to be eligible
# for an album-bundle download (#730). Prowlarr returns broad fuzzy matches — a
# "Heroes" search also returns other Bowie albums — so without this gate the
# most-popular result wins regardless of whether it's the right album. Below
# this floor we refuse the bundle and let the caller fall back to per-track.
_ALBUM_TITLE_RELEVANCE_FLOOR = 0.6


# Album-pick size floor / ceiling. Single-track torrents (~10 MB)
# are rejected when bigger candidates exist; anything past 3 GB is
# treated as suspicious (multi-disc box-set + scans + extras).
ALBUM_PICK_MIN_BYTES = 40 * 1024 * 1024
ALBUM_PICK_MAX_BYTES = 3 * 1024 * 1024 * 1024


# The album-pick heuristic used to carry its own four-entry ladder
# (flac/ogg/aac/mp3). ALAC, WAV, Opus and DSD were not in it and scored zero,
# below MP3. Ranking now goes through ``AudioQuality.tier_score()`` like every
# other stage, so there is one answer to "which of these is better audio".


# Default poll cadence + timeout for the album-download poll loop.
# Both are overridable through config so users with slow trackers
# / large box-sets can extend the deadline without editing code.
DEFAULT_POLL_INTERVAL_SECONDS = 2.0
DEFAULT_POLL_TIMEOUT_SECONDS = 6 * 60 * 60


def get_poll_interval() -> float:
    """Return the per-poll sleep duration (seconds). Configurable via
    ``download_source.album_bundle_poll_interval_seconds``."""
    raw = config_manager.get('download_source.album_bundle_poll_interval_seconds',
                             DEFAULT_POLL_INTERVAL_SECONDS)
    try:
        value = float(raw)
        if value > 0:
            return value
    except (TypeError, ValueError):
        pass
    return DEFAULT_POLL_INTERVAL_SECONDS


def get_poll_timeout() -> float:
    """Return the total deadline for an album-bundle download
    (seconds). Configurable via
    ``download_source.album_bundle_timeout_seconds``."""
    raw = config_manager.get('download_source.album_bundle_timeout_seconds',
                             DEFAULT_POLL_TIMEOUT_SECONDS)
    try:
        value = float(raw)
        if value > 0:
            return value
    except (TypeError, ValueError):
        pass
    return DEFAULT_POLL_TIMEOUT_SECONDS


def quality_score(title: str, quality_guess) -> float:
    """Rank one release title on the shared quality ladder.

    ``quality_guess`` is the function from each plugin that maps a title string
    to a quality string ('flac' / 'mp3' / etc.) — passed in so this module
    doesn't have to import either plugin and risk a circular import. It is the
    FALLBACK: the shared parser reads the title first, and the plugin only
    answers for a release whose title said nothing, so a plugin that knows
    something extra can still place its result.
    """
    return release_quality_score(title, quality_guess)


def release_quality_score(title: str, quality_guess=None,
                          categories=None, file_names=None) -> float:
    """``AudioQuality.tier_score()`` for a release, from whatever it exposes."""
    from core.quality.release_format import audio_quality_from_release

    quality = audio_quality_from_release(title or '', categories, file_names)
    if quality.format == 'unknown' and quality_guess is not None:
        try:
            guessed = quality_guess(title or '')
        except Exception as exc:  # noqa: BLE001 - a plugin hook must not decide the pick
            logger.debug("quality_guess failed for %r: %s", title, exc)
            guessed = None
        if guessed:
            quality.format = str(guessed).lower()
    return quality.tier_score()


def _normalize_release_text(text: str) -> str:
    """Lowercase, fold accents (Björk -> bjork), strip punctuation to spaces.

    NFKD-decompose then drop combining marks so accented characters fold to
    their base letter instead of fragmenting (the naive approach turned
    'Björk' into 'bj rk'). Collapses runs of whitespace.
    """
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = stripped.lower()
    # Punctuation -> space (so "heroes" matches "heroes:" / "heroes -"),
    # then collapse whitespace.
    cleaned = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


# Edition / format / qualifier words that appear in stored album names or
# release titles but say nothing about WHICH album it is. Stripped before
# scoring so "Currents" matches "Currents (Deluxe)" and "Heroes" matches
# "Heroes (2017 Remaster)" — the #730 fix must not reject the RIGHT album just
# because the DB name carries an edition suffix the torrent title lacks.
_ALBUM_NOISE_WORDS = frozenset({
    "deluxe", "edition", "remaster", "remastered", "remasters", "remix",
    "expanded", "anniversary", "bonus", "version", "explicit", "clean",
    "reissue", "special", "limited", "collectors", "collector", "the",
    "ep", "lp", "album", "single", "disc", "cd", "vol", "volume",
    "flac", "mp3", "aac", "ogg", "wav", "alac", "m4a", "320", "256", "192",
    "web", "vinyl", "hi", "res", "hires", "24bit", "16bit", "original",
    "soundtrack", "ost",
})


def _significant_words(normalized: str) -> list:
    """Words that actually identify an album: drop pure-digit tokens (years,
    bitrates) and edition/format noise. Keeps at least the raw words if the
    filter would empty it (e.g. an album literally named '1989' or 'Deluxe')."""
    words = [w for w in normalized.split()
             if w not in _ALBUM_NOISE_WORDS and not w.isdigit()]
    return words or normalized.split()


def album_title_relevance(candidate_title: str, album_name: str) -> float:
    """How well a release title matches the requested album, 0.0–1.0.

    Scores the fraction of the album's SIGNIFICANT words (edition/format/year
    noise removed) that appear as whole words in the candidate title.
    Word-boundary, not substring, so "Heroes" does NOT match "Superheroes" and
    a different album sharing no significant words scores 0 — while "Currents"
    still matches "Currents (Deluxe)" and "Heroes" matches the "2017 Remaster".

    Returns 1.0 when there's no album name to check (can't gate on nothing —
    preserves old behavior for callers that don't pass a title).
    """
    norm_album = _normalize_release_text(album_name)
    if not norm_album:
        return 1.0
    spelled_out = spell_out_umlauts(album_name)
    if spelled_out != album_name:   # "\u00dcber" is also filed as "Ueber"
        return max(_album_words_in_title(candidate_title, norm_album),
                   _album_words_in_title(candidate_title, _normalize_release_text(spelled_out)))
    return _album_words_in_title(candidate_title, norm_album)


def _album_words_in_title(candidate_title: str, norm_album: str) -> float:
    norm_title = _normalize_release_text(candidate_title)
    if not norm_title:
        return 0.0
    album_words = _significant_words(norm_album)
    title_words = set(norm_title.split())
    if not album_words:
        return 1.0
    matched = sum(1 for w in album_words if w in title_words)
    coverage = matched / len(album_words)
    # Full-phrase bonus (idea from contributor PR #731): when the album's core
    # phrase appears intact in the title, we're highly confident it's the right
    # release even if token-coverage is dragged down by a long multi-word name.
    # MUST be word-boundary anchored, NOT a raw substring — a naive
    # `phrase in norm_title` lets "heroes" match "superheroes" and reintroduces
    # the exact wrong-album bug #730 fixes (PR #731's version has this flaw).
    core_phrase = " ".join(album_words)
    if core_phrase and re.search(rf"(?:^| ){re.escape(core_phrase)}(?: |$)", norm_title):
        coverage = max(coverage, 0.9)
    return coverage


# Tribute / cover markers that disqualify a release for an ORIGINAL wishlist
# album (the tribute-picker report). A title like "Animals Reimagined – A
# Tribute to Pink Floyd" contains every significant word of "Animals" BY
# CONSTRUCTION, so the relevance floor above cannot see it — the marker has
# to be named explicitly.
#
# Bare "cover"/"covers" are deliberately NOT markers: tracker/usenet naming
# tags legitimate rips with artwork words ([Covers], [Front Cover],
# [FLAC + CUE + LOG + Covers], "+ Covers") and every seeded lossless copy
# carrying scans would be refused as a "tribute album" (review BLOCK on
# #1641). Real cover albums are caught by the explicit-phrase markers
# ("cover album", "cover version", "cover band", "covers of").
_TRIBUTE_COVER_MARKERS = (
    "tribute",
    "salute",
    "a tribute to",
    "in the style of",
    "cover album",
    "cover version",
    "cover versions",
    "cover band",
    "covers of",
)


def _phrase_in_normalized_text(phrase: str, normalized_text: str) -> bool:
    """Word-boundary (not substring) phrase match on normalized text.

    Same anchoring as the full-phrase bonus in ``album_title_relevance``:
    'cover' must not fire inside 'undercover'.
    """
    if not phrase or not normalized_text:
        return False
    return bool(re.search(rf"(?:^| ){re.escape(phrase)}(?: |$)", normalized_text))


def _has_unexplained_tribute_marker(candidate_title: str, album_name: str,
                                    artist_name: str) -> bool:
    """True when the release title carries a tribute/cover marker that the
    wishlist item does NOT explain.

    The wishlist item explains the marker when the album NAME or the artist
    NAME carries it too: a user who wishlisted a tribute album still gets
    their tribute album, and an artist literally named 'Cover Drive' keeps
    their own releases. Only when the item is an original (no marker in its
    own name or artist) does a marked release get rejected.
    """
    norm_title = _normalize_release_text(candidate_title or "")
    if not norm_title:
        return False
    norm_album = _normalize_release_text(album_name or "")
    norm_artist = _normalize_release_text(artist_name or "")
    for phrase in _TRIBUTE_COVER_MARKERS:
        if not _phrase_in_normalized_text(phrase, norm_title):
            continue
        if _phrase_in_normalized_text(phrase, norm_album):
            continue  # the wishlist item IS this tribute/cover album
        if _phrase_in_normalized_text(phrase, norm_artist):
            continue  # the marker is the artist's own name, not a tribute
        return True
    return False


# Placeholder artist names that carry no identity. "Various Artists" is what
# the metadata layer stores for compilations, but real-world VA release
# titles say "VA - ..." — the placeholder words never appear there, so
# gating on them would refuse every VA bundle. Treated like a missing
# artist name: no opinion (fail open). "Various" included to match
# core/library_reorganize.py's compilation placeholder set.
_ARTIST_PLACEHOLDER_NAMES = frozenset({
    "various artists",
    "various",
    "va",
    "unknown artist",
    "unknown",
})


def _release_has_artist_token(candidate_title: str, artist_name: str) -> bool:
    """True when at least one significant artist word appears (word-boundary)
    in the release title.

    Empty or unparseable artist name -> True (fail open): with no artist
    info to judge by there is no opinion, and the old behavior is kept
    rather than dropping releases we cannot judge.
    """
    normalized = _normalize_release_text(artist_name or "")
    if normalized in _ARTIST_PLACEHOLDER_NAMES:
        # "Various Artists" is what the metadata layer stores for
        # compilations, but real-world VA release titles say "VA - ..." —
        # the placeholder words never appear. A placeholder carries no
        # identity, so like a missing artist name it means no opinion.
        return True
    words = _significant_words(normalized) \
        + _significant_words(_normalize_release_text(spell_out_umlauts(artist_name or "")))
    if not words:
        return True
    title_words = set(_normalize_release_text(candidate_title or "").split())
    return any(w in title_words for w in words)


def profile_allowed_formats(quality_profile_id=None):
    """The formats the caller's quality profile will accept, or None for any.

    Lives here because the torrent and usenet plugins both need it and both
    already share this module's picker (#1149 applies to the hybrid chain, not
    just torrents).

    Resolved LIVE (not snapshotted) through the same primitive every other
    pipeline stage uses, so editing a profile takes effect on the next search
    rather than the next restart. Any failure returns None: a profile we
    cannot read must never become a filter that blocks every download.
    """
    try:
        from core.quality.release_format import allowed_formats_from_profile
        from core.quality.selection import load_profile_by_id
        return allowed_formats_from_profile(load_profile_by_id(quality_profile_id))
    except Exception as e:                        # pragma: no cover - defensive
        logger.debug("Could not resolve profile formats, allowing any: %s", e)
        return None


def profile_quality_targets(quality_profile_id=None):
    """Return ``(ranked targets, fallback_enabled)`` for an album grab.

    ``profile_allowed_formats`` is intentionally only a strict format veto;
    it cannot express MP3-first ladders or distinguish FLAC 16/44 from
    FLAC 24/96.  Album release selection needs the complete target objects as
    well.  Resolution fails open so a transient DB problem never disables an
    otherwise usable download source.
    """
    try:
        from core.quality.selection import load_profile_by_id, targets_from_profile
        return targets_from_profile(load_profile_by_id(quality_profile_id))
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Could not resolve profile quality targets: %s", exc)
        return [], True


def _availability_bucket(candidate) -> float:
    """Seeders (or usenet grabs) rounded to an order of magnitude.

    Availability is a tiebreaker inside one quality bucket, and 41 against 38
    seeders is not a statement about which release is better — compared raw it
    outvoted every key after it, including the size that describes the encode.
    Lidarr rounds to log10 for exactly this reason; ten times the swarm still
    wins, a rounding difference no longer does.
    """
    raw = candidate.seeders if candidate.seeders is not None else (candidate.grabs or 0)
    try:
        value = int(raw or 0)
    except (TypeError, ValueError):
        return 0.0
    return round(math.log10(value)) if value > 0 else 0.0


# Prowlarr's indexer priority is 1 (highest) to 50 (lowest), default 25 — the
# same scale Lidarr uses, and the same job: a tiebreaker between releases that
# are otherwise equal. Negated because the picker takes a maximum.
DEFAULT_INDEXER_PRIORITY = 25


def _indexer_priority_rank(candidate) -> int:
    raw = getattr(candidate, 'indexer_priority', None)
    try:
        priority = int(raw if raw is not None else DEFAULT_INDEXER_PRIORITY)
    except (TypeError, ValueError):
        priority = DEFAULT_INDEXER_PRIORITY
    return -priority


# An NZB whose indexer omitted the publish date sorts below every dated post.
# A neutral 0.0 put it ABOVE everything older than a week, which is backwards:
# on usenet the date is how you judge whether a post is still complete, so a
# post that will not even say is the one we know least about, and there is
# always a dated alternative to prefer.
UNKNOWN_AGE_BUCKET = -99.0


def _usenet_age_bucket(candidate) -> float:
    """How fresh a Usenet post is, in Lidarr's buckets. 0 for anything else.

    A torrent's health is its swarm, and a seeded release is alive whatever its
    post date, so age must not sort torrents at all. That test is the
    candidate's PROTOCOL, not its seeder count: an indexer omitting seeders is
    common enough that the availability gate exempts it by name, and using the
    missing count as "this is usenet" handed those torrents the freshness
    bonus. A Usenet post has no swarm to read, and the older it is the likelier
    it is to be incomplete or past a provider's retention.
    """
    protocol = str(getattr(candidate, 'protocol', '') or '').strip().lower()
    if protocol and protocol != 'usenet':
        return 0.0
    if not protocol and candidate.seeders is not None:
        # No protocol on the object at all: fall back to the old signal rather
        # than treat every candidate as usenet.
        return 0.0
    published = getattr(candidate, 'publish_date', None)
    if not published:
        return UNKNOWN_AGE_BUCKET
    try:
        stamp = datetime.fromisoformat(str(published).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return UNKNOWN_AGE_BUCKET
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    age_hours = (datetime.now(timezone.utc) - stamp).total_seconds() / 3600
    if age_hours < 1:
        return 1000.0
    if age_hours <= 24:
        return 100.0
    age_days = age_hours / 24
    if age_days <= 7:
        return 10.0
    return -round(math.log10(age_days))


def pick_best_album_release(candidates, quality_guess,
                            album_name: str = "",
                            artist_name: str = "",
                            min_seeders: int = 0,
                            allowed_formats=None,
                            allow_mixed: bool = False,
                            quality_targets=None,
                            fallback_enabled: bool = True,
                            expected_duration_seconds=None) -> Optional[object]:
    """Pick the single best torrent / NZB for an album-bundle download.

    Heuristic, in priority order:
    0. Album-TITLE relevance gate (#730): drop candidates whose title doesn't
       sufficiently match the requested album. Prowlarr returns broad fuzzy
       matches, so without this the most-popular result wins even when it's a
       different album. When ``album_name`` is given and NOTHING clears the
       relevance floor, return None — the caller then falls back to per-track
       rather than downloading a confident mismatch.
    0a. IDENTITY gate (artist + tribute markers): the relevance floor only
       scores the ALBUM's words, so "Animals Reimagined – A Tribute to Pink
       Floyd" clears it for a Pink Floyd "Animals" wishlist item and then wins
       on seeders — handing a tribute album to the downloader. Two sub-gates,
       both fail-open:
       - tribute/cover markers: reject a marked release when the wishlist
         item is an original (the marker is unexplained by the album/artist
         name). A wishlisted tribute album still passes — the filter only
         fires when the item is an original.
       - artist tokens: require at least one significant artist word in the
         release title, so a wrong-artist same-name album can't win.
       Only applied when we know the album name (same condition as gate 0);
       without an artist name the artist sub-gate has no opinion (old
       behavior). When nothing clears it, return None — same fallback
       contract as gate 0.
    0b. FORMAT gate (#1149): drop candidates whose format cannot satisfy the
       caller's quality profile. ``allowed_formats=None`` disables it, which
       is what a profile with fallback enabled (or no ranked targets) means
       everywhere else in the pipeline. Quality used to be the SECOND sort key
       after seeders, so a well-seeded MP3 rip beat a FLAC rip with fewer
       seeders no matter what the profile said — sorting cannot express "never
       this", only "prefer that". A release whose format cannot be determined
       is dropped too rather than assumed lossy and ranked.
    0c. SIZE gate: drop candidates whose bytes contradict the quality their
       title claims — a 60 MB "FLAC" of a 45-minute album is a transcode, and
       a release averaging far more than its stated lossy bitrate is not the
       album that was searched for. Same mechanism as Lidarr's
       AcceptableSizeSpecification (expected kbit/s x known duration), and the
       same fail-open contract: without ``expected_duration_seconds`` there is
       no opinion. Runs before availability so the log names the quality lie
       rather than a dead swarm.
    0d. Availability gate (#1139): drop candidates whose indexer-reported
       seeder count is BELOW ``min_seeders``. Sorting by seeders was never
       enough — with every candidate on zero, the sort still handed back a
       release nobody is serving, and the download then sat on "downloading
       metadata" until the deadline. Candidates that report NO seeder count
       at all (``seeders is None``: usenet, and torrent indexers that omit
       the field) are exempt — this only drops releases we positively know
       are dead. ``min_seeders=0`` disables it.
    1. Reasonable album-ish size (40 MB – 3 GB) — drops single-track
       releases that snuck in and quarantines suspicious giants.
    2. When ranked targets are supplied, the best target any available
       release satisfies wins. Exact bitrate / sample-rate / bit-depth
       constraints are honored; with fallback disabled an unproven release is
       refused before it reaches the client.
    3. Within that quality bucket, higher measured quality wins, followed by
       seeders (or Usenet grabs) and size. Without ranked targets the legacy
       seeders-first heuristic is retained.
    """
    if not candidates:
        return None

    # Availability is endpoint-specific. Evaluate all preserved indexers with
    # the release's consistent quality evidence before selecting an endpoint;
    # a low seeder count must not hide an unknown/live alternative.
    from copy import copy
    from core.download_plugins.release_identity import release_sources, release_evidence
    expanded = []
    for candidate in candidates:
        sources = release_sources(candidate)
        if len(sources) == 1:
            expanded.append(candidate)
            continue
        for source in sources:
            endpoint = copy(source)
            endpoint._release_evidence = release_evidence(candidate)
            endpoint._release_sources = [s for s in sources if s is not source]
            expanded.append(endpoint)
    candidates = expanded

    from core.downloads.size_limit import configured_limit, exceeds_size_limit, positive_number
    cap = configured_limit()
    duration = positive_number(expected_duration_seconds)
    if cap and duration:
        candidates = [c for c in candidates
                      if not exceeds_size_limit(getattr(c, 'size', None), duration * 1000, cap)]
        if not candidates:
            logger.info("[Album Bundle] No release meets the %g MB/min size limit", cap)
            return None

    # 0. Title-relevance gate. Only applied when we know the album name; with
    # no name we can't judge relevance, so we don't gate (old behavior).
    if album_name:
        relevant = [
            c for c in candidates
            if album_title_relevance(release_evidence(c).title or "", album_name) >= _ALBUM_TITLE_RELEVANCE_FLOOR
        ]
        if not relevant:
            logger.warning(
                "[Album Bundle] No candidate cleared the title-relevance floor "
                "for '%s' (%d candidates rejected as wrong album) — refusing the "
                "bundle so the caller falls back to per-track.",
                album_name, len(candidates),
            )
            return None
        candidates = relevant

    # 0a. Identity gate (artist + tribute markers). Runs right after the
    # relevance floor so the log names the identity problem ("wrong artist" /
    # "tribute album") rather than a later format/seeder complaint.
    if album_name:
        identified = []
        for c in candidates:
            title = release_evidence(c).title or ""
            if _has_unexplained_tribute_marker(title, album_name, artist_name):
                logger.debug("[Album Bundle] Rejected '%s': tribute/cover marker", title)
                continue
            if not _release_has_artist_token(title, artist_name):
                logger.debug("[Album Bundle] Rejected '%s': no artist token for '%s'",
                             title, artist_name)
                continue
            identified.append(c)
        if not identified:
            logger.warning(
                "[Album Bundle] No candidate cleared the artist/tribute identity "
                "gate for '%s' by '%s' (%d rejected) — refusing the bundle so the "
                "caller falls back to per-track.",
                album_name, artist_name or '?', len(candidates),
            )
            return None
        if len(identified) != len(candidates):
            logger.info("[Album Bundle] Dropped %d candidate(s) failing the "
                        "artist/tribute identity gate",
                        len(candidates) - len(identified))
        candidates = identified

    # 0b. Format gate. Runs before the seeder and size gates so the log says
    # "nothing in the right format" rather than "nothing with enough seeders"
    # when both are true — the first is the actionable one.
    if allowed_formats:
        from core.quality.release_format import evaluate_release

        keeping = []
        for c in candidates:
            ok, why = evaluate_release(
                allowed_formats, release_evidence(c).title or '',
                file_names=getattr(c, 'file_names', None),
                categories=getattr(release_evidence(c), 'categories', None),
                allow_mixed=allow_mixed,
            )
            if ok:
                keeping.append(c)
            else:
                logger.debug("[Album Bundle] Rejected '%s': %s", c.title, why)
        if not keeping:
            logger.warning(
                "[Album Bundle] No candidate for '%s' matches the profile's "
                "formats (%s); %d rejected — refusing the bundle so the caller "
                "falls back rather than queueing something the import will "
                "throw away.",
                album_name or '?', '/'.join(sorted(allowed_formats)), len(candidates),
            )
            return None
        if len(keeping) != len(candidates):
            logger.info("[Album Bundle] Dropped %d candidate(s) failing the format profile",
                        len(candidates) - len(keeping))
        candidates = keeping

    if expected_duration_seconds:
        from core.quality.release_format import (
            audio_quality_from_release,
            size_contradicts_quality,
        )

        plausible = []
        for c in candidates:
            reason = size_contradicts_quality(
                audio_quality_from_release(
                    release_evidence(c).title or '',
                    getattr(release_evidence(c), 'categories', None),
                    getattr(c, 'file_names', None),
                ),
                getattr(c, 'size', None),
                expected_duration_seconds,
            )
            if reason is None:
                plausible.append(c)
            else:
                logger.debug("[Album Bundle] Rejected '%s': %s", c.title, reason)
        if not plausible:
            logger.warning(
                "[Album Bundle] Every candidate for '%s' carries a size its own "
                "quality claim cannot support (%d rejected) — refusing the "
                "bundle so the caller falls back rather than queueing a "
                "mislabelled release.",
                album_name or '?', len(candidates),
            )
            return None
        if len(plausible) != len(candidates):
            logger.info("[Album Bundle] Dropped %d candidate(s) whose size "
                        "contradicts their quality claim",
                        len(candidates) - len(plausible))
        candidates = plausible

    if min_seeders > 0:
        available = [c for c in candidates
                     if c.seeders is None or (c.seeders or 0) >= min_seeders]
        if not available:
            logger.warning(
                "[Album Bundle] Every candidate for '%s' reports fewer than %d "
                "seeders (%d rejected as unavailable) — refusing the bundle so "
                "the caller falls back rather than queueing a dead swarm.",
                album_name or '?', min_seeders, len(candidates),
            )
            return None
        if len(available) != len(candidates):
            logger.info("[Album Bundle] Dropped %d candidate(s) below %d seeders",
                        len(candidates) - len(available), min_seeders)
        candidates = available

    sized = [c for c in candidates
             if ALBUM_PICK_MIN_BYTES <= (c.size or 0) <= ALBUM_PICK_MAX_BYTES]
    pool = sized or list(candidates)
    if not pool:
        return None

    # A profile ladder is an ordering, not merely a set of permitted codecs.
    # The old hardcoded FLAC>AAC>MP3 score contradicted MP3-first profiles and
    # could not distinguish any lossless resolution. Parse every remaining
    # release into the same AudioQuality model used by Soulseek/streaming.
    if quality_targets:
        from core.quality.model import (
            rank_candidate,
            satisfies_a_target_on_stated_facts,
        )
        from core.quality.release_format import audio_quality_from_release

        quality_rows = []
        for candidate in pool:
            # File list over title is decided inside audio_quality_from_release
            # so this stage and the legacy sort below cannot disagree.
            aq = audio_quality_from_release(
                release_evidence(candidate).title or '',
                getattr(release_evidence(candidate), 'categories', None),
                getattr(candidate, 'file_names', None),
            )
            quality_rows.append((rank_candidate(aq, quality_targets), aq, candidate))

        best_target = min(
            (rank[0] for rank, _aq, _candidate in quality_rows),
            default=len(quality_targets),
        )
        if best_target < len(quality_targets):
            quality_rows = [
                row for row in quality_rows if row[0][0] == best_target
            ]
        elif not fallback_enabled:
            # Nothing matched outright, which is NOT the same as the profile
            # refusing these releases. A prowlarr title almost never states a
            # bitrate, and the stock MP3 target asks for 320, so judging a title
            # by the probed-file rule refuses whole albums the per-track lane
            # accepts from the same indexer. Keep the ones that only failed on a
            # bitrate they never claimed, refuse the rest. The post-download
            # probe is still the last word.
            #
            # A hi-res target is NOT relaxed the same way: asking for 24/96 is a
            # narrow, deliberate request, and a bare [FLAC] must not be grabbed
            # on the hope it happens to be hi-res. A whole album is too much
            # bandwidth to spend on that guess.
            provable = [
                row for row in quality_rows
                if satisfies_a_target_on_stated_facts(
                    row[1], quality_targets, unproven_resolution_ok=False,
                )
            ]
            if not provable:
                logger.warning(
                    "[Album Bundle] No candidate for '%s' can satisfy the "
                    "profile's quality targets; refusing an unproven release",
                    album_name or '?',
                )
                return None
            if len(provable) != len(quality_rows):
                logger.info(
                    "[Album Bundle] Kept %d/%d candidate(s) whose stated "
                    "quality the profile can still accept",
                    len(provable), len(quality_rows),
                )
            quality_rows = provable

        preferred_formats = {
            str(target.format).lower()
            for target in quality_targets
            if getattr(target, 'format', None)
        }

        def _profile_score(row) -> tuple:
            _rank, aq, candidate = row
            availability = _availability_bucket(candidate)
            # If no real target matched and fallback is enabled, formats the
            # user named still outrank unrelated formats — same rule as
            # filter_and_rank's fallback path.
            preferred = (
                True if best_target < len(quality_targets)
                else aq.format.lower() in preferred_formats
            )
            # Lidarr's DownloadDecisionComparer order with one deliberate
            # change: indexer priority sits BELOW availability. Lidarr can put
            # it above peers because it has no seeder sort key at all, only a
            # minimum-seeders rejection. We have both, and a preferred indexer
            # is not worth a dead swarm, so priority decides inside one
            # availability bucket rather than across buckets.
            return (
                preferred,
                aq.tier_score(),
                # Only ever a tiebreaker: a repack is the corrected copy of the
                # SAME quality, never a reason to take a worse format.
                release_revision(release_evidence(candidate).title or '').rank,
                availability,
                _indexer_priority_rank(candidate),
                _usenet_age_bucket(candidate),
                candidate.size or 0,
            )

        return max(quality_rows, key=_profile_score)[2]

    def _score(c) -> tuple:
        seeders = c.seeders if c.seeders is not None else (c.grabs or 0)
        return (
            seeders,
            release_quality_score(
                release_evidence(c).title or '', quality_guess,
                getattr(release_evidence(c), 'categories', None),
                getattr(c, 'file_names', None),
            ),
            release_revision(release_evidence(c).title or '').rank,
            c.size or 0,
        )

    return max(pool, key=_score)


def unique_staging_path(staging_dir: Path, src: Path) -> Path:
    """Return a destination path inside ``staging_dir`` that doesn't
    collide with an existing file. Appends ``_1``, ``_2``, ... before
    the extension when needed; gives up after 1000 candidates and
    returns the unsuffixed path so the caller will overwrite (better
    than infinite loop or crash)."""
    dest = staging_dir / src.name
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    for i in range(1, 1000):
        candidate = staging_dir / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
    return dest


def atomic_copy_to_staging(src: Path, dest: Path) -> bool:
    """Copy ``src`` to ``dest`` without exposing a partial file to
    folder scanners.

    The Auto-Import worker filters by audio extension when scanning
    Staging — see ``AUDIO_EXTENSIONS`` in ``core/auto_import_worker.py``.
    Naming the in-flight file ``<dest>.tmp.<random>`` keeps it
    invisible until the rename atomically swings it to its final
    extension. ``os.replace`` (used by ``Path.rename`` on Python 3.x)
    is atomic on the same filesystem, so Auto-Import either sees the
    file at its final name (complete) or doesn't see it at all
    (in flight).

    Returns True on success, False on copy / rename failure. Caller
    is expected to log the failure case so we don't double-log here.
    """
    tmp = dest.with_name(f"{dest.name}.tmp.{uuid.uuid4().hex[:8]}")
    try:
        shutil.copy2(src, tmp)
    except Exception:
        # Best-effort cleanup of the partial file. If unlink fails
        # (locked, permissions) we leave it — Auto-Import ignores it
        # anyway because of the .tmp extension.
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception as cleanup_exc:
            logger.debug("album_bundle tmp cleanup failed: %s", cleanup_exc)
        raise
    try:
        tmp.replace(dest)
        return True
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except Exception as cleanup_exc:
            logger.debug("album_bundle tmp cleanup failed: %s", cleanup_exc)
        raise


# Number of consecutive None-status reads tolerated before treating the
# job as gone. Sized for the SAB queue→history transition window: SAB
# removes the slot from the queue before adding it to history, and on a
# busy server (par2 verify + unrar) that window can be several poll
# intervals. At the default 2s interval, 5 retries = ~10s of tolerance
# before we give up and emit a terminal failure. Override via
# ``download_source.album_bundle_transient_miss_threshold`` for users
# whose servers need more headroom (very large multi-disc box sets,
# slow disks, etc.).
DEFAULT_TRANSIENT_MISS_THRESHOLD = 5


def get_transient_miss_threshold() -> int:
    """Return the configured transient-miss threshold for poll loops."""
    raw = config_manager.get('download_source.album_bundle_transient_miss_threshold',
                             DEFAULT_TRANSIENT_MISS_THRESHOLD)
    try:
        value = int(raw)
        if value > 0:
            return value
    except (TypeError, ValueError):
        pass
    return DEFAULT_TRANSIENT_MISS_THRESHOLD


# How long to keep polling after the client reports terminal success
# but hasn't yet exposed a final save_path. Distinct from the
# transient-miss threshold because the two model different things:
# a transient miss is "the job vanished — fail fast (~10s) so a deleted
# job doesn't hang"; a completed-no-path read is "the download SUCCEEDED
# and the files are on disk — SAB just hasn't finished writing the
# ``storage`` field." The #706 fix reused the 5-poll (~10s) miss window
# here, but #721's own report shows SAB can take 2+ minutes (or, on some
# versions, never expose ``storage`` at all) — so a 10s window false-fails
# a download that actually completed. Expressed in SECONDS (converted to
# a poll count against the live interval) so it's interval-independent.
# Override via ``download_source.album_bundle_completed_no_path_seconds``.
DEFAULT_COMPLETED_NO_PATH_WINDOW_SECONDS = 120.0


def get_completed_no_path_window_seconds() -> float:
    """Return the completed-but-no-save_path tolerance window (seconds)."""
    raw = config_manager.get('download_source.album_bundle_completed_no_path_seconds',
                             DEFAULT_COMPLETED_NO_PATH_WINDOW_SECONDS)
    try:
        value = float(raw)
        if value > 0:
            return value
    except (TypeError, ValueError):
        pass
    return DEFAULT_COMPLETED_NO_PATH_WINDOW_SECONDS


class TransientMissCounter:
    """Bounded retry counter for adapter status reads.

    Both the album-bundle poll (in ``poll_album_download``) and the
    per-track download threads in ``usenet.py`` / ``torrent.py`` need
    the same "tolerate N consecutive missing or unmapped reads before
    declaring the job gone" logic. Lifted into one class so the rule
    is in one place and unit-testable in isolation — the per-track
    paths used to carry inline counters that mirrored this logic by
    hand, which is exactly the kind of duplication that drifts."""

    def __init__(self, threshold: Optional[int] = None) -> None:
        self.threshold = threshold if threshold is not None else get_transient_miss_threshold()
        self.misses = 0

    def record_miss(self) -> bool:
        """Bump the miss counter. Returns True when the counter has
        reached the threshold (caller should give up)."""
        self.misses += 1
        return self.misses >= self.threshold

    def reset(self) -> None:
        """Successful read — reset the counter back to zero."""
        self.misses = 0


def snapshot_incomplete_path(path: str) -> Optional[tuple]:
    """Cheap on-disk fingerprint of a path: total size, file count, and
    latest mtime across every file under it (or a single file's own stat).

    Used as the stability gate for the ``incomplete_path`` fallback
    (P2-21): the client reporting a terminal-success *state* does not mean
    its post-processing (unpack/repair/move) has stopped writing into that
    directory. Two equal snapshots taken one poll apart are the signal
    that writes have actually stopped — a fixed wait window elapsing is
    not. Returns ``None`` if the path doesn't exist or can't be read,
    which the caller treats as "not yet stable"."""
    try:
        p = Path(path)
        if p.is_file():
            st = p.stat()
            return (st.st_size, 1, st.st_mtime)
        if not p.is_dir():
            return None
        total_size = 0
        count = 0
        latest_mtime = 0.0
        for entry in p.rglob('*'):
            if entry.is_file():
                st = entry.stat()
                total_size += st.st_size
                count += 1
                latest_mtime = max(latest_mtime, st.st_mtime)
        return (total_size, count, latest_mtime)
    except OSError:
        return None


def incomplete_path_stability_check(
    raw_path: str,
    prior_path: Optional[str],
    prior_snapshot: Optional[tuple],
    *,
    snapshot_path: Callable[[str], Optional[tuple]] = snapshot_incomplete_path,
    resolve_path: Callable[[str], str] = lambda p: p,
) -> tuple:
    """P2-21 stability gate for the ``incomplete_path`` fallback, shared by
    ``poll_album_download`` and the usenet single-track poll loop.

    ``raw_path`` is the client-reported in-progress directory, which may
    live inside the client's OWN container/mount and not be directly
    readable here. ``resolve_path`` (typically ``resolve_reported_save_path``)
    is applied BEFORE snapshotting so the stability check — and the path
    returned on success — both operate on somewhere this process can
    actually read; snapshotting the raw path meant a remote-mounted
    directory always read as unreadable (``None``) and could never
    stabilize, stalling the fallback until the outer poll deadline instead
    of the intended ~120s window.

    A snapshot with zero files never counts as stable either: the client
    may have just created an empty in-progress directory a moment before
    starting to populate it, and two empty reads in a row would otherwise
    look identical to "writes have stopped".

    Returns ``(stable, resolved_path, new_snapshot)``. Callers should
    remember ``resolved_path``/``new_snapshot`` as ``prior_path``/
    ``prior_snapshot`` for the next poll regardless of ``stable``.
    """
    resolved = resolve_path(raw_path) or raw_path
    current = snapshot_path(resolved)
    stable = (
        current is not None
        and current[1] > 0
        and prior_path == resolved
        and current == prior_snapshot
    )
    return stable, resolved, current


def poll_album_download(
    *,
    get_status: Callable[[], Optional[Any]],
    title: str,
    emit: Callable[..., None],
    complete_states: frozenset,
    failed_states: frozenset = frozenset(['failed']),
    is_shutdown: Optional[Callable[[], bool]] = None,
    transient_miss_threshold: int = DEFAULT_TRANSIENT_MISS_THRESHOLD,
    completed_no_path_threshold: Optional[int] = None,
    poll_interval: Optional[float] = None,
    timeout: Optional[float] = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    snapshot_path: Callable[[str], Optional[tuple]] = snapshot_incomplete_path,
    resolve_path: Callable[[str], str] = lambda p: p,
    stall_check: Optional[Callable[[Any, float], bool]] = None,
    on_stall: Optional[Callable[[], str]] = None,
    log_prefix: str = '[album_bundle]',
) -> Optional[str]:
    """Drive the per-poll status loop for an album-bundle download.

    Lifted out of ``UsenetDownloadPlugin._poll_album_download`` and the
    sibling torrent method so the loop is testable in isolation and so
    both plugins share the same exit semantics.

    Contract:
    - ``get_status()`` returns the adapter status object for the bound
      job, ``None`` when the client doesn't know about the job
      currently (transient or terminal — disambiguated by retry count).
    - ``emit(state, **fields)`` is the plugin's progress callback —
      this function calls it on EVERY successful poll with
      ``state='downloading'`` and ALWAYS calls it once more with
      ``state='failed'`` before returning ``None`` on any failure path,
      so the UI doesn't freeze on the last 'downloading' emit.
    - ``complete_states`` is the adapter's terminal-success set
      ('completed' alone for usenet; 'seeding' + 'completed' for
      torrent because seeding-but-files-on-disk also counts).
    - ``failed_states`` is the explicit-failure set. The adapter-level
      'error' (unmapped state default) is intentionally NOT in here —
      that's treated as a transient miss because a real SAB / NZBGet
      / qBit never returns a literal 'error' state on a healthy job;
      it's only our default fallback for unknown queue strings. Real
      example: SAB's 'Pp' post-processing state was unmapped → became
      'error' → poll infinite-looped until the 6-hour timeout.
    - ``transient_miss_threshold`` is the number of consecutive None /
      'error' reads tolerated before declaring the job gone. Sized for
      the SAB queue→history gap window (~10s) — a vanished job should
      fail fast.
    - ``completed_no_path_threshold`` is a SEPARATE, longer window for
      the "client says complete but no save_path yet" case. The download
      already succeeded, so this defaults to ~120s (configurable via
      ``download_source.album_bundle_completed_no_path_seconds``) instead
      of reusing the 10s miss window — #721 showed SAB can take 2+ minutes
      to write ``storage``. Once the window is exhausted, the loop does
      NOT immediately trust the adapter's ``incomplete_path`` (the on-disk
      in-progress dir) — that path can still be actively written by the
      client's own unpack/repair/move post-processing at the exact moment
      we'd read it (P2-21). It is only accepted once ``snapshot_path``
      reports the SAME fingerprint (size/file-count/mtime) on two polls in
      a row, i.e. the directory has visibly stopped changing; until then
      the loop keeps polling (bounded by the outer ``timeout``, not by
      this window). Terminal ``failed`` only fires when there's no path of
      any kind to scan.

    - ``stall_check(status, now)`` is an optional per-poll "is this job
      making no forward progress" question, and ``on_stall()`` an optional
      cleanup hook that returns the failure reason. Injected rather than
      imported because what counts as a stall is protocol-specific: a
      torrent can sit forever on "downloading metadata" with a byte counter
      that ticks up from protocol noise, which is what
      ``torrent_stall.StallTracker`` knows how to see through. Usenet has no
      equivalent — SAB either downloads or errors — so the usenet caller
      passes neither and the loop behaves exactly as before.

      This is #1139: the per-track torrent path already tracked stalls, but
      the album-bundle path did not, so a dead magnet held an album batch for
      the FULL poll deadline (hours, thousands of polls) while
      ``torrent_stall_timeout_seconds`` was configured and simply never
      consulted.

    Returns the adapter's reported save_path (or, as a last resort, its
    stability-confirmed ``incomplete_path``) on terminal success, or
    ``None`` on any failure (timeout / disappeared / explicit failed /
    stalled / shutdown). On every failure path emits ``'failed'`` once with
    an ``error`` field describing why.
    """
    interval = poll_interval if poll_interval is not None else get_poll_interval()
    deadline = monotonic() + (timeout if timeout is not None else get_poll_timeout())
    last_save_path: Optional[str] = None
    last_incomplete_path: Optional[str] = None
    # Stability gate for the incomplete_path fallback below (P2-21): the
    # snapshot + path it was taken for, so a poll that returns the SAME
    # snapshot for the SAME path counts as "stopped changing".
    last_incomplete_snapshot: Optional[tuple] = None
    last_incomplete_snapshot_path: Optional[str] = None
    misses = TransientMissCounter(transient_miss_threshold)
    # Separate counter for "client reports terminal-success state but no
    # save_path field has landed yet." SAB History flips ``status`` to
    # 'Completed' a few seconds before its post-processing pipeline
    # writes the final ``storage`` field — see issue #721 (Forty Licks
    # stuck at 61%): SAB shows Completed in the UI, but
    # ``_parse_history_slot`` returns ``save_path=None`` for those few
    # seconds because ``storage`` isn't populated yet. Pre-fix the
    # poll returned ``None`` on the first such read, the bundle
    # plugin marked the batch failed, but the UI still displayed the
    # last ``downloading`` progress emit.
    #
    # This window is intentionally LONGER than the transient-miss window:
    # the download already SUCCEEDED, so being patient here is cheap and
    # correct, whereas the original 5-poll (~10s) reuse false-failed real
    # completions (#721 reported SAB taking 2+ minutes). Default ~120s,
    # converted from seconds to a poll count against the live interval.
    if completed_no_path_threshold is None:
        completed_no_path_threshold = max(
            transient_miss_threshold,
            int(get_completed_no_path_window_seconds() / max(interval, 0.001)) or 1,
        )
    completed_no_path_misses = TransientMissCounter(completed_no_path_threshold)
    # Separate counter for "the in-progress path can't be read at all"
    # (as opposed to "readable but still changing"), e.g. no
    # download_source.usenet_path_mappings entry for a split-container /
    # remote-mount deployment. snapshot_path returns None every single
    # poll in that case, so `stable` can never become True — without a
    # cap the stability gate above would poll for the full outer
    # ``timeout`` (hours) before saying anything. A handful of
    # consecutive unreadable polls is enough to conclude the path is
    # genuinely unreachable from here, not just mid-write.
    incomplete_path_unreadable_misses = TransientMissCounter(transient_miss_threshold)

    def _fail(reason: str) -> None:
        try:
            emit('failed', release=title, error=reason)
        except Exception as cb_exc:
            logger.debug("%s terminal emit failed: %s", log_prefix, cb_exc)

    # Heartbeat so the otherwise-silent download loop is diagnosable.
    # The loop emits progress to the UI on every poll but logs nothing
    # during normal operation — which made the #721 "stuck at N%" reports
    # impossible to triage from logs alone (we couldn't tell if the poll
    # was alive, what state SAB returned, or whether it had wedged). Log
    # the raw adapter read at most once per heartbeat interval.
    HEARTBEAT_SECONDS = 30.0
    last_heartbeat = monotonic()
    poll_count = 0

    while monotonic() < deadline:
        if is_shutdown and is_shutdown():
            # Shutdown is a clean exit — don't paint failure on the UI;
            # the app is going away anyway.
            return None

        try:
            status = get_status()
        except Exception as e:
            logger.warning("%s Poll error: %s", log_prefix, e)
            status = None

        poll_count += 1
        now = monotonic()
        if now - last_heartbeat >= HEARTBEAT_SECONDS:
            last_heartbeat = now
            if status is None:
                logger.info("%s '%s' poll #%d: client returned no status (miss %d/%d)",
                            log_prefix, title, poll_count, misses.misses, misses.threshold)
            else:
                logger.info(
                    "%s '%s' poll #%d: state=%r progress=%.2f save_path=%r",
                    log_prefix, title, poll_count,
                    getattr(status, 'state', None), getattr(status, 'progress', 0.0) or 0.0,
                    getattr(status, 'save_path', None),
                )

        if status is None:
            if misses.record_miss():
                logger.error(
                    "%s '%s' missing from client for %d consecutive polls — giving up",
                    log_prefix, title, misses.misses,
                )
                _fail('Disappeared from client (no status after retries)')
                return None
            sleep(interval)
            continue

        # Reset the miss counter only when the adapter returned a state
        # we actually recognise. The default-fallback 'error' is treated
        # as a continuing transient miss below, so it must NOT reset
        # here — otherwise a persistently-unmapped state loops forever.
        if status.state != 'error':
            misses.reset()

        emit('downloading', progress=status.progress, downloaded=status.downloaded,
             speed=status.download_speed)
        if status.save_path:
            last_save_path = status.save_path
        # Remember the in-progress dir too — never used on a normal
        # completion, only as the last-resort fallback below when the
        # final save_path provably never lands.
        incomplete_path = getattr(status, 'incomplete_path', None)
        if incomplete_path:
            last_incomplete_path = incomplete_path

        if status.state in complete_states:
            if last_save_path:
                completed_no_path_misses.reset()
                return last_save_path
            # Terminal-success state but no save_path landed yet.
            # SAB History flips ``Completed`` a few seconds before
            # ``storage`` is populated — give the adapter a generous
            # window before declaring this a hard failure. Without this
            # tolerance, every TAR / unrar-bearing usenet release
            # would race the path-write window and randomly fail.
            if completed_no_path_misses.record_miss():
                # Last resort before failing: SAB finished and the files
                # are physically on disk (#721), but the final ``storage``
                # field never landed. Fall back to the in-progress dir so
                # the bundle can still scan + stage the audio, rather than
                # leaving the user stuck with a completed-in-SAB download
                # that SoulSync never imports.
                if last_incomplete_path:
                    # Don't trust incomplete_path just because the window
                    # elapsed — the client's own post-processing may still
                    # be writing into it. Require the same fingerprint on
                    # two consecutive polls (writes have stopped) before
                    # accepting it; otherwise keep polling, bounded by the
                    # outer deadline rather than this window (P2-21).
                    stable, resolved_incomplete_path, current_snapshot = incomplete_path_stability_check(
                        last_incomplete_path,
                        last_incomplete_snapshot_path,
                        last_incomplete_snapshot,
                        snapshot_path=snapshot_path,
                        resolve_path=resolve_path,
                    )
                    if current_snapshot is None:
                        if incomplete_path_unreadable_misses.record_miss():
                            logger.error(
                                "%s '%s' in-progress path %r could not be read for "
                                "%d consecutive polls — giving up instead of waiting "
                                "out the full timeout.",
                                log_prefix, title, resolved_incomplete_path,
                                incomplete_path_unreadable_misses.misses,
                            )
                            _fail('Client reported success but never provided a save_path')
                            return None
                    else:
                        incomplete_path_unreadable_misses.reset()
                    if stable:
                        logger.warning(
                            "%s '%s' completed on the client but never exposed a "
                            "final save_path after %d polls — falling back to the "
                            "in-progress path %r as a last resort (its contents were "
                            "unchanged across a poll, so post-processing looks done).",
                            log_prefix, title, completed_no_path_misses.misses,
                            resolved_incomplete_path,
                        )
                        return resolved_incomplete_path
                    logger.info(
                        "%s '%s' completed on the client but save_path never landed "
                        "and the in-progress path %r is still changing (or unreadable) "
                        "— waiting for it to stabilize before treating it as final "
                        "(poll %d).",
                        log_prefix, title, resolved_incomplete_path,
                        completed_no_path_misses.misses,
                    )
                    last_incomplete_snapshot = current_snapshot
                    last_incomplete_snapshot_path = resolved_incomplete_path
                    sleep(interval)
                    continue
                logger.error(
                    "%s '%s' reported terminal success but no save_path landed "
                    "after %d consecutive polls — bundle cannot stage. Adapter "
                    "may need new history-slot fallback fields (storage / path "
                    "/ download_path / dirname). Last status: state=%r progress=%r",
                    log_prefix, title, completed_no_path_misses.misses,
                    status.state, status.progress,
                )
                _fail('Client reported success but never provided a save_path')
                return None
            logger.info(
                "%s '%s' is %s on the client but save_path not yet set — "
                "retrying (poll %d/%d)",
                log_prefix, title, status.state,
                completed_no_path_misses.misses, completed_no_path_misses.threshold,
            )
            sleep(interval)
            continue
        if status.state in failed_states:
            error = getattr(status, 'error', None) or 'Client reported failure'
            logger.error("%s '%s' failed: %s", log_prefix, title, error)
            _fail(error)
            return None
        if status.state == 'error':
            # Unmapped adapter state — see contract docstring. Warn so
            # we hear about new states the adapter map needs to grow
            # without breaking the user's download. The miss counter
            # was intentionally NOT reset above for this branch.
            logger.warning(
                "%s '%s' returned unmapped state — treating as transient",
                log_prefix, title,
            )
            if misses.record_miss():
                _fail('Client returned unmapped state repeatedly')
                return None

        # Stall gate. Last, deliberately: a job that reached a terminal state
        # this poll has already returned above, so nothing that actually
        # finished can be killed here for not moving.
        if stall_check is not None and stall_check(status, now):
            reason = 'Stalled (no progress)'
            if on_stall is not None:
                try:
                    reason = on_stall() or reason
                except Exception as exc:      # noqa: BLE001 - cleanup is best-effort
                    logger.warning("%s stall cleanup failed: %s", log_prefix, exc)
            logger.error("%s '%s' stalled — %s", log_prefix, title, reason)
            _fail(reason)
            return None

        sleep(interval)

    logger.error("%s '%s' timed out", log_prefix, title)
    _fail('Download timed out')
    return None


def _candidate_download_roots(config_get: Callable[..., Any]) -> list:
    """Directories where THIS process can read finished downloads — used by
    ``resolve_reported_save_path`` for the basename fallback.

    Order matters: most-specific usenet/torrent roots first, then the
    general Soulseek download / transfer dirs, which in the standard
    shared-volume arr setup are bind-mounted to the very directory the
    usenet client writes its completed downloads into. Relative values
    (e.g. ``./downloads``) resolve against the process CWD — the
    container's ``/app`` — which is exactly where those mounts live.
    """
    roots: list = []
    for key in (
        'download_source.usenet_download_path',
        'usenet_client.completed_path',
        'usenet_client.download_path',
        'download_source.torrent_download_path',
        'soulseek.download_path',
        'soulseek.transfer_path',
    ):
        value = config_get(key, None)
        if value:
            roots.append(str(value))
    seen: set = set()
    out: list = []
    for root in roots:
        if root not in seen:
            seen.add(root)
            out.append(root)
    return out


def resolve_reported_save_path(
    reported_path: Optional[str],
    config_get: Optional[Callable[..., Any]] = None,
    expect_name: Optional[str] = None,
) -> Optional[str]:
    """Translate a downloader-reported save_path into one THIS process can read.

    Usenet / torrent clients report paths from inside THEIR OWN container
    (e.g. SAB hands back ``/data/downloads/music/<album>``); SoulSync often
    mounts the very same files at a different point (``/app/downloads/<album>``).
    Feeding the client's path straight to the audio walker then yields
    "No audio files found" even though the files are physically present —
    the classic arr-stack remote-path mismatch.

    Single-FILE torrents are first-class here, not a directory edge case:
    qBittorrent's ``content_path`` for one names the file itself (the
    standard shape for audiobook downloads, e.g.
    ``\\\\NAS\\Media\\...\\Columbus Day (R.C. Bray).m4b``). Steps 1–3 accept
    an existing file as readily as a directory; step 4 synthesizes
    ``<root>/<expect_name>`` and returns the file itself when that names one.

    Resolution order:
      1. The reported path verbatim, if it's a readable directory or file
         here (deployments that mirror the client's mount paths).
      2. Explicit prefix mappings from ``download_source.usenet_path_mappings``
         — a list of ``{"from": "...", "to": "..."}`` (Sonarr/Radarr-style
         remote path mapping) for non-shared / oddly-mounted layouts.
      3. Basename fallback: a same-named folder or file under a known
         SoulSync download root. Zero-config for the standard shared-volume
         setup — the album folder shows up under SoulSync's own
         ``./downloads`` mount with the same name the client reported. When
         several roots hold the name, the most recently written one wins:
         that is the download that just finished, not a stale copy from an
         earlier grab via another source (single-file audiobooks reuse the
         uploader's canonical filename across sources).
      4. The roots themselves: when the expected name is known and names a
         single FILE under a root, the file itself is returned — never the
         whole root, which would let callers walk every other download in
         the shared folder against this job.

    Returns the best resolved path, or ``reported_path`` unchanged when
    nothing better is found (so the caller's existing "no audio" error still
    surfaces, with both paths logged).
    """
    if not reported_path:
        return reported_path
    if config_get is None:
        config_get = config_manager.get

    def _is_dir(candidate) -> bool:
        try:
            return Path(candidate).is_dir()
        except OSError:
            return False

    def _is_file(candidate) -> bool:
        try:
            return Path(candidate).is_file()
        except OSError:
            return False

    def _exists(candidate) -> bool:
        """A candidate this process can actually hand to a caller: an
        existing directory OR an existing file. The directory-only gates
        this replaces meant a single-FILE torrent's path could never
        resolve — the reported path came back unchanged and the audio
        walker reported "No audio files in the download" for a file that
        was sitting right there."""
        return _is_dir(candidate) or _is_file(candidate)

    def _contains_expected(candidate) -> bool:
        """When the caller told us WHAT should be inside (the torrent/job
        name), an existing-but-content-less directory is the WRONG mount,
        not a resolution. TheHomeGuy's bug: qBittorrent reported its own
        container's '/downloads', a directory by that name happened to
        exist in SoulSync's namespace too, and the verbatim short-circuit
        accepted it — SoulSync then watched an empty folder instead of the
        configured one that actually had the files.

        For a single-FILE candidate the expected name IS the filename:
        qBittorrent names a single-file torrent after its file, so the
        check is a name comparison rather than a directory listing.

        The expected name is client-reported, so only its final component
        is ever used — a name carrying path components ("a/../../b") must
        not escape the candidate or the download root it is joined onto.
        Matching stays exact and case-sensitive, like the directory check
        always was; a renamed file simply fails closed to the caller's
        "no audio" error."""
        if not expect_name:
            return True
        wanted = Path(expect_name).name
        if not wanted:
            return False
        try:
            p = Path(candidate)
            if p.is_file():
                return p.name == wanted
            return (p / wanted).exists()
        except OSError:
            return False

    # 1. Reported path is directly readable — mounts already line up.
    #    Verbatim acceptance requires the expected content when known.
    if _exists(reported_path) and _contains_expected(reported_path):
        return reported_path

    normalized = str(reported_path).replace('\\', '/')

    # 2. Explicit prefix mappings (remote-path-mapping escape hatch).
    #    ``path_mappings`` is the protocol-neutral key; the historical
    #    ``usenet_path_mappings`` keeps working.
    mappings = list(config_get('download_source.path_mappings', None) or []) \
        + list(config_get('download_source.usenet_path_mappings', None) or [])
    if isinstance(mappings, (list, tuple)):
        for mapping in mappings:
            if not isinstance(mapping, dict):
                continue
            frm = str(mapping.get('from') or '').replace('\\', '/').rstrip('/')
            to = str(mapping.get('to') or '')
            if not frm or not to:
                continue
            if normalized == frm or normalized.startswith(frm + '/'):
                rest = normalized[len(frm):].lstrip('/')
                if '..' in Path(rest).parts:
                    # A client-reported path must never escape the mapping
                    # target. The old directory-only gates rejected file
                    # escapes implicitly; the file-aware steps reject them
                    # explicitly instead.
                    continue
                candidate = str(Path(to) / rest) if rest else to
                if _exists(candidate) and _contains_expected(candidate):
                    return candidate

    # 3. Basename fallback under known download roots — covers the standard
    #    shared-volume layout with zero configuration. When several roots
    #    hold the name, the most recently written one wins: that is the
    #    download that just finished, not a stale copy from an earlier grab
    #    via another source (single-file audiobooks reuse the uploader's
    #    canonical filename across sources, and usenet roots sort before
    #    torrent roots). Exact ties keep config order, and anything that
    #    bumps a stale file's mtime (retag jobs, media-server sidecars, a
    #    concurrent grab still being written) can skew the pick toward it —
    #    bounded consequence: the completeness gate stages, never imports, a
    #    short/partial file. A remaining known limitation: Unicode
    #    normalization mismatches (NFC reported vs NFD on disk) fail closed
    #    here, like the directory check always did.
    #
    #    the parent folder is tried first: a client category that saves into
    #    its own subfolder ('audiobooks/Book.m4b') lands one level down, not
    #    at the root. the longer tail is the more specific match, so it wins
    #    over a same-named file sitting at the root.
    tail_parts = [part for part in Path(normalized).parts
                  if part not in ('', '.', '..') and '/' not in part]
    tails = []
    if len(tail_parts) >= 2:
        tails.append(Path(tail_parts[-2]) / tail_parts[-1])
    if tail_parts:
        tails.append(Path(tail_parts[-1]))
    for tail in tails:
        best: Optional[str] = None
        best_mtime = -1.0
        for root in _candidate_download_roots(config_get):
            candidate = Path(root) / tail
            if not (_exists(candidate) and _contains_expected(candidate)):
                continue
            try:
                mtime = candidate.stat().st_mtime
            except OSError:
                mtime = -1.0
            if best is None or mtime > best_mtime:
                best, best_mtime = str(candidate), mtime
        if best is not None:
            return best

    # 4. The roots THEMSELVES. A torrent client reports its save DIRECTORY
    #    (e.g. '/downloads'), not a per-release folder — in the shared-mount
    #    setup the release lands as '<SoulSync download root>/<name>', so the
    #    right resolution of '/downloads' is simply our own configured root.
    #    When the expected name is a single FILE under the root, hand back
    #    the file itself: callers walk whatever they are handed, and the
    #    whole root would donate every other download in the shared folder
    #    to this job's scan. The name is basenamed first (see above) so it
    #    can never escape the root.
    if expect_name:
        wanted = Path(expect_name).name
        for root in _candidate_download_roots(config_get):
            if _is_dir(root) and _contains_expected(root):
                target = Path(root) / wanted
                if _is_file(target):
                    return str(target)
                return str(root)

    # Nothing verifiably better — hand back the reported path unchanged so
    # the caller's "no audio found" error can name it honestly.
    return reported_path


def copy_audio_files_atomically(
    sources: Iterable[Path], staging_dir: Path, remove_source: bool = False,
) -> list:
    """Convenience wrapper: pick a non-colliding staging path for
    each source, copy via ``atomic_copy_to_staging``. Returns the
    list of final destination paths (as strings). Files that fail
    to copy are logged and skipped; the caller decides what to do
    with a partial result.

    ``remove_source=True`` deletes each source AFTER it copies
    successfully — used by the Soulseek bundle path so slskd's
    completed downloads don't pile up in its download folder (#796).
    Kept False for torrent/usenet, whose clients must retain the
    originals (seeding / client-managed)."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    out: list = []
    for src in sources:
        dest = unique_staging_path(staging_dir, src)
        try:
            atomic_copy_to_staging(src, dest)
            out.append(str(dest))
            if remove_source:
                # Only after a verified copy — never lose data on a failed stage.
                try:
                    Path(src).unlink()
                except FileNotFoundError:
                    pass
                except Exception as e:
                    logger.debug("[album_bundle] Could not remove staged source %s: %s", src, e)
        except Exception as e:
            logger.warning("[album_bundle] Failed to stage %s -> %s: %s", src, dest, e)
    return out


# Re-export so callers don't have to remember which module owns
# what. The ``time`` import is kept so plugins can ``from
# core.download_plugins.album_bundle import time`` if they want to,
# avoiding a second std-lib import line for a single use.
__all__ = [
    "ALBUM_PICK_MIN_BYTES",
    "ALBUM_PICK_MAX_BYTES",
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DEFAULT_POLL_TIMEOUT_SECONDS",
    "DEFAULT_TRANSIENT_MISS_THRESHOLD",
    "DEFAULT_COMPLETED_NO_PATH_WINDOW_SECONDS",
    "TransientMissCounter",
    "atomic_copy_to_staging",
    "copy_audio_files_atomically",
    "get_completed_no_path_window_seconds",
    "get_poll_interval",
    "get_poll_timeout",
    "get_transient_miss_threshold",
    "resolve_reported_save_path",
    "pick_best_album_release",
    "poll_album_download",
    "profile_allowed_formats",
    "quality_score",
    "time",
    "unique_staging_path",
]
