"""Soulseek/streaming candidate validation — lifted from web_server.py.

Body is byte-identical to the original. ``matching_engine`` and
``download_orchestrator`` are injected via init() because both are
constructed in web_server.py and referenced by name throughout
the body.
"""
from utils.logging_config import get_logger
import copy
import re

from core.settings import config_manager
from core.downloads import decisions as _decisions
from core.downloads.decisions import format_duration as _fmt_dur
from core.downloads.soulseek_identity import match_track
from core.matching_engine import _romanize_kana_only
from core.text.normalize import spell_out_umlauts
from core.imports.file_integrity import (
    _LONGER_VERSION_TOLERANCE_S,
    _SAME_RECORDING_TOLERANCE_S,
    resolve_duration_tolerance,
    same_recording,
)
# One definition of "could this release satisfy the profile", shared with the
# album-bundle picker. It lived here and the picker used the probed-file rule
# instead, so the same release passed per-track and was refused as an album.
from core.quality.model import (
    satisfies_a_target_on_stated_facts as _satisfies_a_target_on_stated_facts,
)

logger = get_logger("downloads.validation")

# Injected at runtime via init().
matching_engine = None
download_orchestrator = None

# Structured-metadata sources: their rows carry real artist/title/album fields,
# so they are scored on those fields instead of on a Soulseek-style filename.
# Soulseek peers use the sharing username, so they are everything else. A mixed
# best-quality pool must score each family with its own checker, not whoever
# happens to be results[0]. This used to be its own copy and lacked 'lidarr',
# so Lidarr rows (filename "<album mbid>||Artist - Album") went through filename
# matching and scored 0.0 against every wanted track (#2215): it is the shared
# set now.
from core.downloads.source_policy import STREAMING_SOURCE_NAMES as _STREAMING_USERNAMES  # noqa: E402


# words a lot of artist names start with. "lil yee" vs "lil jon" scored 0.57
# on the shared "lil " alone, over the 0.5 artist gate, so lil jon's "alive"
# was downloaded for lil yee's "dead or alive". the fuzzy compare looks past
# these; an exact or contained name still matches as before.
_ARTIST_NAME_PREFIXES = frozenset({'lil', 'dj', 'mc', 'the', 'young', 'yung', 'big'})


def _artist_core(name):
    words = name.split()
    if len(words) > 1 and words[0] in _ARTIST_NAME_PREFIXES:
        return ' '.join(words[1:])
    return name


def _fuzzy_artist_similarity(wanted, got):
    """similarity of two artist names that are neither equal nor contained.
    with the shared prefix gone what's left is short, and short strings
    match by accident ("yee" vs "wayne" is 0.5), so two prefixed names have
    to be properly alike to count at all."""
    from core.acceleration import ratio as sequence_ratio
    wanted_core, got_core = _artist_core(wanted), _artist_core(got)
    ratio = sequence_ratio(wanted_core, got_core)
    if wanted_core != wanted and got_core != got and ratio < 0.6:
        return 0.0
    return ratio


def init(matching_engine_obj, download_orchestrator_obj):
    """Bind the matching engine and download orchestrator from web_server."""
    global matching_engine, download_orchestrator
    matching_engine = matching_engine_obj
    download_orchestrator = download_orchestrator_obj


# ``why`` threads through the filters below. None (get_valid_candidates, the
# automatic path) records nothing and does no extra work. A dict
# (evaluate_candidates) collects {id(row): (row, Decision)}; a later lane
# overwrites an earlier one, so the YouTube fallthrough has the last word on
# rows it re-judges.
def _note(why, row, code, detail='', score=None, *, keep_existing=False):
    if why is None or (keep_existing and id(row) in why):
        return
    why[id(row)] = (row, _decisions.reject(code, detail, score))


def _quality_label(row) -> str:
    try:
        return row.audio_quality.label()
    except Exception:  # noqa: BLE001 - a label is decoration
        return str(getattr(row, 'quality', '') or 'unknown')


def _conf_text(value) -> str:
    return 'unscored' if value is None else f"{float(value):.2f}"


def _youtube_probe_targets(profile_id=None):
    """Profile targets for YouTube itag probing. None if the DB is unavailable."""
    try:
        from core.quality.selection import load_profile_by_id, targets_from_profile
        if profile_id:
            targets, _ = targets_from_profile(load_profile_by_id(profile_id))
            return targets
        from core.quality.selection import load_profile_targets
        targets, _ = load_profile_targets()
        return targets
    except Exception:  # noqa: BLE001 - probe still works with search claims
        return None


def _filter_youtube_by_quality(candidates, profile_id=None, why=None):
    """Pre-download: keep YouTube hits the quality profile would accept.

    Called from ``get_valid_candidates`` after match scoring (and on the
    YouTube filename-matching fallback). There is no file yet — ranking
    uses ``youtube_claimed_quality`` (re-encode on → converted output such
    as MP3 320; re-encode off → original Opus/AAC). Only hits within 0.05
    confidence of the top match are probed and ranked, so a distant cover
    cannot beat a better title match on itags. The import quality guard
    later verifies the real file on disk.

    Empty result means the profile rejected them (fallback off). Test stubs
    without ``audio_quality`` pass through unchanged so match-only tests
    stay isolated. Non-YouTube rows in a mixed best-quality pool are kept
    and never enter the YouTube confidence band.
    """
    if not candidates:
        return []
    if not all(hasattr(c, 'audio_quality') for c in candidates):
        return list(candidates)
    yt = [c for c in candidates if getattr(c, 'username', None) == 'youtube']
    other = [c for c in candidates if getattr(c, 'username', None) != 'youtube']
    if not yt:
        return list(other)
    youtube = None
    if download_orchestrator is not None:
        try:
            youtube = download_orchestrator.client('youtube')
        except Exception:  # noqa: BLE001 - probe is optional
            youtube = None
    from core.youtube_client import youtube_quality_rank_band
    band = youtube_quality_rank_band(yt)
    if why is not None and len(band) != len(yt):
        from core.youtube_client import _youtube_match_confidence
        top = max(_youtube_match_confidence(c) for c in yt)
        in_band = {id(c) for c in band}
        for c in yt:
            if id(c) not in in_band:
                conf = _youtube_match_confidence(c)
                _note(why, c, 'outranked',
                      f"match {conf:.2f}, too far behind the best ({top:.2f}) to compete on quality",
                      conf)
    if youtube is not None and hasattr(youtube, 'refresh_claimed_quality'):
        try:
            youtube.refresh_claimed_quality(band, targets=_youtube_probe_targets(profile_id))
        except Exception as e:  # noqa: BLE001 - ranking still uses the search claim
            logger.info("YouTube format probe skipped (%s: %s)", type(e).__name__, e)
    if profile_id:
        from core.quality.selection import (
            load_profile_by_id, rank_with_targets, targets_from_profile,
        )
        targets, fallback_enabled = targets_from_profile(load_profile_by_id(profile_id))
        ranked, _ = rank_with_targets(band, targets, fallback_enabled=fallback_enabled)
    else:
        from core.quality.selection import rank_for_profile
        ranked, _ = rank_for_profile(band)
    if why is not None:
        kept = {id(c) for c in ranked}
        for c in band:
            if id(c) not in kept:
                _note(why, c, 'below_profile',
                      f"{_quality_label(c)} doesn't meet the quality profile",
                      getattr(c, 'confidence', None))
    if not ranked:
        if other:
            return list(other)
        logger.error(
            "[Youtube] No candidates match quality profile - download will fail per user preferences"
        )
        return []
    logger.info(
        "[Youtube] Quality filter: %d/%d candidates remain (best: %s)",
        len(ranked), len(yt), ranked[0].audio_quality.label(),
    )
    return list(other) + list(ranked)


def _torrent_usenet_artist_is_fallback(result):
    """True when a release result has no parsed artist, only a placeholder."""
    if getattr(result, 'username', None) not in ('torrent', 'usenet'):
        return False
    artist = (getattr(result, 'artist', None) or '').strip()
    if not artist:
        return True
    metadata = getattr(result, '_source_metadata', None) or {}
    indexer = str(metadata.get('indexer') or '').strip()
    if artist.lower() in ('torrent', 'usenet', 'unknown artist'):
        return True
    return bool(indexer and artist.lower() == indexer.lower())


def filter_soundcloud_previews(results, expected_track):
    """Drop SoundCloud preview snippets so they never reach the cache,
    the modal, or the auto-download attempt.

    SoundCloud serves a ~30s preview clip for tracks gated behind Go+ /
    login. yt-dlp accepts the preview as the download payload, the
    integrity check catches the truncated file, but the user just sees
    "all candidates failed" with previews still listed in the modal
    (and clickable for manual retry, which downloads another preview).

    Filter at every spot raw search results enter the task: validation
    scoring, modal-cache fallback when validation drops everything,
    and the not-found raw-results cache. Keep candidates that genuinely
    are short (intros, sound effects) when the expected track is also
    short.
    """
    if not results or not expected_track:
        return results
    expected_ms = getattr(expected_track, 'duration_ms', 0) or 0
    if expected_ms <= 0:
        return results
    expected_secs = expected_ms / 1000.0
    if expected_secs <= 60:
        return results

    def _is_preview(r):
        if getattr(r, 'username', None) != 'soundcloud':
            return False
        cand_ms = getattr(r, 'duration', None) or 0
        if cand_ms <= 0:
            return False
        cand_secs = cand_ms / 1000.0
        return cand_secs < 35 or cand_secs < expected_secs * 0.5

    return [r for r in results if not _is_preview(r)]


def _duration_tolerance_seconds(expected_duration_ms):
    """``(tolerance_seconds, user_pinned)`` for the strict duration check.

    The auto default is 3s (5s for tracks over 10 minutes); a configured
    ``post_processing.duration_tolerance_seconds`` overrides it. The flag
    mirrors file_integrity's rule: a user-pinned tolerance is honoured
    symmetrically, while the auto default grants extra room on the longer
    side (see ``_duration_mismatch_exceeds_integrity_tolerance``).
    """
    override = resolve_duration_tolerance(
        config_manager.get('post_processing.duration_tolerance_seconds', 0)
    )
    if override is not None:
        return override, True
    expected_seconds = expected_duration_ms / 1000.0
    return (5.0 if expected_seconds > 600.0 else 3.0), False


def _duration_mismatch_exceeds_integrity_tolerance(expected_duration_ms, candidate_duration_ms,
                                                   is_same_recording=False):
    if not expected_duration_ms or not candidate_duration_ms:
        return False
    tolerance, user_pinned = _duration_tolerance_seconds(expected_duration_ms)
    expected_secs = expected_duration_ms / 1000.0
    cand_secs = candidate_duration_ms / 1000.0
    if is_same_recording and not user_pinned:
        # the import goes by the store's own length for it then
        # (file_integrity.duration_reference_for_context)
        tolerance = max(tolerance, _SAME_RECORDING_TOLERANCE_S)
    if cand_secs > expected_secs and not user_pinned:
        # Longer side on the auto default: post-download integrity grants the
        # 15s longer-version allowance (#937) — a candidate the import would
        # accept must not die in the pre-download strict check (#1640).
        tolerance = max(tolerance, _LONGER_VERSION_TOLERANCE_S)
    return abs(cand_secs - expected_secs) > tolerance


def _youtube_length_refused(expected_duration_ms, candidate) -> bool:
    """the import would turn this video's length away, and the search already
    said it: over half of the YouTube downloads of one day were fetched only
    to be quarantined for it. listed in whole seconds, so one second of doubt
    goes to the candidate."""
    listed = getattr(candidate, 'duration', None) or 0
    if getattr(candidate, 'username', None) != 'youtube' or not listed or not expected_duration_ms:
        return False
    off = listed - expected_duration_ms
    nearer = listed - max(-1000, min(1000, off))
    return _duration_mismatch_exceeds_integrity_tolerance(expected_duration_ms, nearer)


# Version / alternate-recording markers — a candidate carrying one of these
# when the expected title doesn't is a different recording, not the song.
# Shared by the structured scoring lane AND the YouTube fallthrough lane.
_VERSION_KEYWORDS = ['remix', 'live', 'acoustic', 'instrumental', 'radio edit',
                     'extended', 'slowed', 'sped up', 'reverb', 'karaoke',
                     # Producer-tag noise common on SoundCloud — "type beat" is
                     # an instrumental produced in someone's style, tagged with
                     # the artist name to game search. NEVER the real song.
                     'type beat',
                     # YouTube chaff (Kazimir's downloads folder): none of
                     # these are ever the studio recording.
                     'react', 'reaction', 'cover', 'nightcore',
                     'mashup', 'parody', '8d audio', '3d sound']


def _has_version_kw(text, kw) -> bool:
    # WORD-boundary match — a plain substring check penalized "Staying Alive"
    # for containing 'live' and "Undercover" for containing 'cover'.
    return bool(re.search(r'(?<!\w)' + re.escape(kw) + r'(?!\w)', text or ''))


def _count_version_kw(text, kw) -> int:
    """Raw word-boundary occurrence count of a version keyword."""
    return len(re.findall(r'(?<!\w)' + re.escape(kw) + r'(?!\w)', text or ''))


# Separators that end the core title and open a version qualifier:
# "Song - Live", "Song: Acoustic", "Song – Live at Wembley".
_VERSION_MARKER_SEPARATORS = '-–—:|/'


# a title that says it is the clean cut. bracket- or dash-bound and whole
# phrases only: a song called "Mr. Clean" or "Clean" must never match. the
# same marks the soulseek scorer reads (matching_engine.detect_version_type).
_CLEAN_MARKS = (r'\(\s*clean[^)]*\)', r'\[\s*clean[^\]]*\]', r'[-–—]\s*clean\b',
                r'\bclean\s+(?:version|edit)\b', r'\bcensored\b', r'\bedited\s+version\b')


def _marked_clean(title_lower: str) -> bool:
    return any(re.search(mark, title_lower or '') for mark in _CLEAN_MARKS)


def _never_clean_versions() -> bool:
    try:
        return bool(matching_engine._exclude_clean_enabled())
    except Exception:  # noqa: BLE001 - a setting that can't be read is a setting that is off
        return False


# words a folder may leave out or spell another way without it being another
# artist: "Beatles/" for The Beatles, "Peter, Paul & Mary/" for Peter, Paul
# and Mary (the "&" is a space once normalised, so the word "and" is simply
# not there). the check wanted every word of the artist's name in one folder
# and turned both away.
_ARTIST_FILLER_WORDS = frozenset({'the', 'and'})


def _segment_words(segment) -> set:
    """the words a path segment holds. a segment written only in kana also
    holds its romaji, the way the scorer reads it (#2392): "ぬぬぬぬ" names
    "nunununu"."""
    words = set(matching_engine.normalize_string(segment).split())
    romaji = _romanize_kana_only(segment)
    if romaji:
        words |= set(matching_engine.normalize_string(romaji).split())
    return words


def _artist_word_sets(artists, alias_words=()):
    """each artist name (and alias) as the set of words a path segment must
    hold to name them. filler words are not required, unless the name is
    nothing else ("The The"). an artist written only in kana is also asked
    for by its romaji, so a folder spelled "nunununu" names it (#2392)."""
    sets = []
    for artist_name in artists or ():
        # "Die \u00c4rzte" is also filed under "Die Aerzte"
        for spelled in dict.fromkeys((artist_name, spell_out_umlauts(artist_name))):
            words = set(matching_engine.normalize_string(spelled).split())
            if words:
                sets.append((words - _ARTIST_FILLER_WORDS) or words)
        romaji = _romanize_kana_only(str(artist_name or ''))
        if romaji:
            romaji_words = set(matching_engine.normalize_string(romaji).split())
            if romaji_words:
                sets.append((romaji_words - _ARTIST_FILLER_WORDS) or romaji_words)
    for words in alias_words or ():
        words = set(words)
        if words:
            sets.append((words - _ARTIST_FILLER_WORDS) or words)
    return sets


def _path_names_an_artist(filename, artist_word_sets) -> bool:
    """one folder or the file name holds every word of one artist's name.
    per segment, not the whole path: a short name like "Sia" must not be
    found inside a folder called "Enthusiastic"."""
    for segment in re.split(r'[/\\]', filename or ''):
        if not segment:
            continue
        seg_words = _segment_words(segment)
        if seg_words and any(words.issubset(seg_words) for words in artist_word_sets):
            return True
    return False


def _results_naming_the_artist(candidates, spotify_track, alias_words=()):
    """the results whose path names the artist, or [] when there is no artist
    to look for"""
    sets = _artist_word_sets(getattr(spotify_track, 'artists', None) or [], alias_words)
    if not sets:
        return []
    return [c for c in candidates if _path_names_an_artist(getattr(c, 'filename', ''), sets)]


def _has_version_marker(text, kw) -> bool:
    """A version keyword that actually QUALIFIES the title.

    ``_has_version_kw`` answers "does the word appear anywhere", which treats
    a canonical title like "Live Again" as if it were asking for a live
    recording (#1640). A keyword only marks a version when it sits where
    version qualifiers live:
    - inside a parenthesized / bracketed group: "Song (Live)",
      "Song [Acoustic]", "Song (Sped Up)"
    - right after a title/qualifier separator: "Song - Live",
      "Song: Acoustic", "Song – Live at Wembley"
    "Live Again", "Live and Let Die" and "Saturday Night Live" have neither,
    so they don't flip ``expected_is_version`` — while "Track (Live)" and
    "Track - Live" still do. Used for the EXPECTED side only; the candidate
    side keeps the raw word-boundary check so producer-tag / chaff protection
    ("Drake Type Beat", nightcore, covers) is unchanged.
    """
    lowered = (text or '').lower()
    if not lowered or not kw:
        return False
    for match in re.finditer(r'(?<!\w)' + re.escape(kw) + r'(?!\w)', lowered):
        head, tail = lowered[:match.start()], lowered[match.end():]
        # Inside parens/brackets: an opener before the match whose closer
        # comes after it, with no closer in between.
        if (re.search(r'[\(\[\{][^\)\]\}]*$', head)
                and re.match(r'[^\(\[\{]*[\)\]\}]', tail)):
            return True
        # Right after a separator: the match is the qualifier.
        if re.search(r'[' + re.escape(_VERSION_MARKER_SEPARATORS) + r']\s*$', head):
            return True
    return False


# Words a legitimate YouTube upload adds around the real title — never
# identity-bearing. Everything OUTSIDE this set + the wanted title/artist
# words counts as a foreign word (a different song, a reaction, a rename).
_UPLOAD_NOISE_WORDS = frozenset({
    'official', 'video', 'audio', 'music', 'lyrics', 'lyric', 'visualizer',
    'visualiser', 'mv', 'hd', 'hq', '4k', 'full', 'song', 'topic', 'by',
    'ft', 'feat', 'featuring', 'with', 'prod', 'explicit', 'clean',
})


def _title_words_are_expected(candidate_title, expected_title, expected_artists) -> bool:
    """True when every significant word of a candidate's title belongs to the
    wanted TITLE, the wanted ARTIST(s), or known upload noise.

    The apostrophe trap this closes: "We're Shameless" normalizes to
    "were shameless", which is a ~0.9 char-similarity to "we were shameless"
    — a different song by a different artist. Char ratios can't see the
    foreign word; a word-membership check can. Only consulted for YouTube
    candidates with NO artist evidence, so a video titled
    "Artist - Song (Official Video)" (artist parses → evidence) never
    reaches it."""
    cand = matching_engine.normalize_string(candidate_title or '')
    if not cand:
        return False
    allowed = set(_UPLOAD_NOISE_WORDS)
    allowed.update(matching_engine.normalize_string(expected_title or '').split())
    for artist in (expected_artists or []):
        allowed.update(matching_engine.normalize_string(artist).split())
    return all(word in allowed for word in cand.split())


def get_valid_candidates(results, spotify_track, query, profile_id=None):
    """Score each source with its own checker, then return match-passing hits.

    Streaming/torrent rows use title/artist/duration. Soulseek peers use the
    file-path matcher. A mixed best-quality pool must not pick one recipe from
    ``results[0]`` and apply it to every source.

    ``profile_id`` is the item's own quality profile, taken from the wishlist
    row's ``quality_profile_id``. It reaches the Soulseek quality filter so a
    per-item profile decides what is CONSIDERED, not just what survives the
    import guard (#1150). None means the app-wide default, which is what manual
    downloads and staging imports want.
    """
    return _select(results, spotify_track, query, profile_id, None)


def evaluate_candidates(results, spotify_track, query, profile_id=None):
    """Every candidate, each with the :class:`Decision` that settled it.

    Accepted rows come first, in exactly the order ``get_valid_candidates``
    returns them (same code path, so the same survivors in the same order).
    Rejected rows follow in input order. Returns ``[(row, Decision), ...]``.

    Explaining costs a little extra (a quarantine read when Soulseek's
    quality filter drops rows), which is why the automatic path doesn't go
    through here.
    """
    rows = list(results or [])
    why = {}
    accepted = _select(rows, spotify_track, query, profile_id, why)
    out = []
    seen = set()
    for row in accepted:
        seen.add(id(row))
        out.append((row, _decisions.accept(getattr(row, 'confidence', None))))
    for row in rows:
        if id(row) in seen:
            continue
        seen.add(id(row))
        noted = why.get(id(row))
        out.append((row, noted[1] if noted else _decisions.reject(
            'unexplained', score=getattr(row, 'confidence', None))))
    return out


def _select(results, spotify_track, query, profile_id, why):
    if not results:
        return []

    # Pre-filter: drop SoundCloud preview snippets when expected
    # duration is non-trivially long. Same helper is also applied at
    # the modal-cache fallback path so previews never reach the UI.
    kept = filter_soundcloud_previews(results, spotify_track)
    if why is not None and len(kept) != len(results):
        kept_ids = {id(r) for r in kept}
        expected_ms = getattr(spotify_track, 'duration_ms', 0) or 0
        for r in results:
            if id(r) not in kept_ids:
                _note(why, r, 'preview',
                      f"{_fmt_dur(getattr(r, 'duration', 0))} clip for a "
                      f"{_fmt_dur(expected_ms)} track")
    results = kept
    if not results:
        return []

    streaming = [r for r in results if getattr(r, 'username', None) in _STREAMING_USERNAMES]
    p2p = [r for r in results if getattr(r, 'username', None) not in _STREAMING_USERNAMES]

    accepted = []
    if streaming:
        scored = _score_streaming_candidates(streaming, spotify_track, why=why)
        if scored:
            if any(getattr(r, 'username', None) == 'youtube' for r in scored):
                scored = _filter_youtube_by_quality(scored, profile_id, why=why)
            scored = _filter_prowlarr_by_quality(scored, profile_id, why=why)
            accepted.extend(scored)
        elif any(getattr(r, 'username', None) == 'youtube' for r in streaming):
            # YouTube artist data is unreliable; Tidal/Qobuz/etc. do not fall through.
            yt = [r for r in streaming if getattr(r, 'username', None) == 'youtube']
            logger.warning(
                "[Youtube] No streaming results passed validation — falling through to filename matching"
            )
            accepted.extend(_match_filename_candidates(yt, spotify_track, profile_id, why=why))
        else:
            logger.warning(
                "[Streaming] No streaming results passed validation "
                "(threshold: 0.60, artist gate: 0.50) — rejecting streaming candidates"
            )

    if p2p:
        accepted.extend(_match_filename_candidates(p2p, spotify_track, profile_id, why=why))
    accepted = _keep_the_right_guest(accepted, spotify_track, why)
    return _keep_the_named_recording(accepted, spotify_track, why)


def _keep_the_right_guest(accepted, spotify_track, why):
    """an album with "Song" and "Song (feat. X)" on it: the scoring drops the
    credit, so either answers for the other, and on a soundtrack they can be
    the same length too (#2949, #2950). asked for the plain one, a result that
    names X is the other song. asked for X's, results that name X win over the
    ones that don't; when none does, the lengths have already spoken."""
    title = getattr(spotify_track, 'name', '') or ''
    album = getattr(spotify_track, 'album', None)
    if not accepted or not title or not album:
        return accepted
    from core.library2.guest_versions import guests, other_versions
    try:
        from database.music_database import get_database
        others = other_versions(get_database(), title, album)
    except Exception as exc:  # noqa: BLE001 - no proof is the usual scoring
        logger.debug("guest version lookup for %r skipped: %s", title, exc)
        return accepted
    if not others:
        return accepted
    wanted = guests(title)
    unwanted = frozenset().union(*(guests(other) for other in others)) - wanted

    def names(row, who):
        text = matching_engine.normalize_string(
            ' '.join(str(getattr(row, key, '') or '') for key in ('artist', 'title', 'filename')))
        return any((key := matching_engine.normalize_string(name)) and
                   re.search(r'\b' + re.escape(key) + r'\b', text) for name in who)

    kept = [row for row in accepted if not names(row, unwanted)]
    if wanted and any(names(row, wanted) for row in kept):
        kept = [row for row in kept if names(row, wanted)]
    if why is not None:
        kept_ids = {id(row) for row in kept}
        for row in accepted:
            if id(row) not in kept_ids:
                _note(why, row, 'version_conflict',
                      "the album has this song with and without a guest, and this is the other one",
                      getattr(row, 'confidence', None))
    return kept


def _keep_the_named_recording(accepted, spotify_track, why):
    """a track no catalogue has (#2097) is only ever the file whose name says
    so: the usual scoring would take the original for a remix of it."""
    if not accepted:
        return accepted
    from core.playlists import uncatalogued
    if not uncatalogued.track_is_uncatalogued(spotify_track):
        return accepted
    kept = uncatalogued.filter_candidates(accepted, spotify_track)
    if why is not None:
        kept_ids = {id(r) for r in kept}
        for r in accepted:
            if id(r) not in kept_ids:
                _note(why, r, 'version_conflict',
                      "its name doesn't say it is this recording",
                      getattr(r, 'confidence', None))
    return kept


def _filter_prowlarr_by_quality(candidates, profile_id=None, why=None):
    """Apply the item's quality ladder to torrent/Usenet search hits.

    Those sources enter the structured-metadata matching lane because their
    release title is already split into artist/title.  That lane historically
    skipped quality filtering for every non-YouTube source on the assumption
    that the source handled it internally.  Prowlarr does not: its search API
    exposes a release title, not normalized audio properties.  The projection
    now parses those properties, and this is where they become an actual
    profile decision before any torrent/NZB is grabbed.

    Other streaming candidates are preserved unchanged.  A DB/profile read
    failure is also non-fatal; the post-download quality guard remains the
    final authority.
    """
    rows = list(candidates or [])
    prowlarr = [
        row for row in rows
        if getattr(row, 'username', None) in ('torrent', 'usenet')
    ]
    if not prowlarr:
        return rows

    try:
        from core.quality.model import AudioQuality
        from core.quality.selection import load_profile_by_id, targets_from_profile

        profile = load_profile_by_id(profile_id)
        targets, fallback_enabled = targets_from_profile(profile)
        if fallback_enabled or not targets:
            return rows
        ranked = [
            row for row in prowlarr
            if _satisfies_a_target_on_stated_facts(
                AudioQuality(
                    format=str(getattr(row, 'quality', '') or 'unknown'),
                    bitrate=getattr(row, 'bitrate', None),
                    sample_rate=getattr(row, 'sample_rate', None),
                    bit_depth=getattr(row, 'bit_depth', None),
                ),
                targets,
            )
        ]
    except Exception as exc:  # noqa: BLE001 - never turn config I/O into no hits
        logger.debug("Prowlarr quality filtering unavailable: %s", exc)
        return rows

    kept_ids = {id(row) for row in ranked}
    if why is not None:
        for row in prowlarr:
            if id(row) not in kept_ids:
                _note(why, row, 'below_profile',
                      f"{_quality_label(row)} doesn't meet the quality profile",
                      getattr(row, 'confidence', None))
    filtered = [
        row for row in rows
        if getattr(row, 'username', None) not in ('torrent', 'usenet')
        or id(row) in kept_ids
    ]
    if len(ranked) != len(prowlarr):
        logger.info(
            "Prowlarr quality filter: kept %d/%d release(s) for %s",
            len(ranked),
            len(prowlarr),
            f"item profile {profile_id}" if profile_id else "app default",
        )
    return filtered


_TITLE_FEATURE_RE = re.compile(
    r'[(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+([^)\]]+)[)\]]', re.IGNORECASE)


def _credited_in_title(expected_artists, candidate_artist, candidate_title) -> bool:
    """A hit whose artist field names only the lead ("Topic") still credits
    the wanted second artist when its title says "(feat. A7S)".

    every wanted artist has to be named, in the artist field or in the title.
    a title credit for the guest alone used to vouch for any act, so
    "Robbe, Kuokka, ropsu" with "(feat. A7S)" passed as Topic's song
    (review 5 W3-TD-1). a library that credits only the guest has no lead to
    check, so there the title credit is still enough.
    """
    from core.matching.artist_aliases import split_artist_credit
    titled = [name for group in _TITLE_FEATURE_RE.findall(candidate_title or '')
              for name in split_artist_credit(group)]
    if not titled:
        return False
    wanted = [artist for artist in expected_artists if artist]
    return bool(wanted) and all(
        _release_artist_matches([artist], candidate_artist or '')
        or any(_release_artist_matches([artist], name) for name in titled)
        for artist in wanted)


# "(Electronic) Some Artist", "(Rock) [LP] [24/96] Other Band": bracket groups
# some indexers put in front of the artist (#2063).
_LEADING_RELEASE_TAG = re.compile(r'^\s*[\[\(][^\]\)]*[\]\)]\s*')


def _release_artist_matches(expected_artists, candidate_artist):
    """Require a whole artist credit, rather than a name inside another band.

    Some indexers lead a release title with the genre and media tags, and the
    title parser keeps them in the artist ("(Electronic) Some Artist"). The
    name as given is tried first, so an act whose name really starts with a
    bracket ("(hed) p.e.") still matches as itself; then the groups come off
    one at a time, so "(Nu Metal) (hed) p.e." is still tried as "(hed) p.e."."""
    from core.acceleration import ratio as sequence_ratio
    from core.matching.artist_aliases import artist_names_match, symbol_names_match

    def similarity(expected, actual):
        wanted = matching_engine.normalize_string(expected).removeprefix('the ')
        found = matching_engine.normalize_string(actual).removeprefix('the ')
        return sequence_ratio(wanted, found) if wanted and found else 0.0

    def matches(name):
        return any(artist_names_match(artist, name, threshold=0.80, similarity=similarity)[0]
                   or symbol_names_match(artist, name) for artist in expected_artists if artist)

    if matches(candidate_artist):
        return True
    name = (candidate_artist or '').strip()
    while True:
        untagged = _LEADING_RELEASE_TAG.sub('', name, count=1).strip()
        if not untagged or untagged == name:
            return False
        if matches(untagged):
            return True
        name = untagged


def _youtube_handle_aliases(results, expected_artists) -> list:
    """#2353: the @handles of channels named exactly like the artist, as more
    names for them. "彩糸乃七" (@saishinonana) uploads the MV, and her topic
    channel is "Saishinonana - Topic": the handle is the romanized name
    musicbrainz doesn't know for a small artist. only a channel whose name IS
    the artist can lend one, so another artist's topic channel never gets in.
    every result counts, before any filter, so a rejected MV still lends it."""
    wanted = {matching_engine.normalize_string(str(a or '')) for a in expected_artists or [] if a}
    wanted.discard('')
    wanted_raw = {str(a or '').strip().casefold() for a in expected_artists or [] if a}
    handles = []
    for r in results or ():
        if getattr(r, 'username', None) != 'youtube':
            continue
        meta = getattr(r, '_source_metadata', None) or {}
        channel = str(meta.get('channel') or '').strip()
        handle = str(meta.get('channel_handle') or '').strip().lstrip('@')
        if not channel or not handle:
            continue
        if channel.casefold() in wanted_raw or matching_engine.normalize_string(channel) in wanted:
            if handle not in handles:
                handles.append(handle)
    return handles


def _score_streaming_candidates(results, spotify_track, why=None):
    """Match-filter structured-metadata hits (YouTube, Tidal, torrent, …)."""
    source_label = results[0].username.replace('_dl', '').title()
    expected_artists = spotify_track.artists if spotify_track else []
    expected_title = spotify_track.name if spotify_track else ''
    expected_duration = spotify_track.duration_ms if spotify_track else 0

    # Detect if the expected track is a specific version (live, remix, acoustic, etc.)
    expected_title_lower = (expected_title or '').lower()
    _version_keywords = _VERSION_KEYWORDS
    # A keyword only marks the EXPECTED track as a version when it qualifies
    # the title (qualifying position — parens or after a separator), not when
    # it's part of the canonical title itself (#1640: "Live Again",
    # "Saturday Night Live" are not live-recording requests).
    expected_is_version = any(_has_version_marker(expected_title_lower, kw)
                              for kw in _version_keywords)

    scored = []
    _strict_duration_sources = {'tidal', 'qobuz', 'hifi', 'deezer_dl', 'amazon'}
    _handle_aliases = _youtube_handle_aliases(results, expected_artists)
    for r in results:
        # Score using matching engine's generic scorer (same weights as Soulseek).
        if r.username in ('torrent', 'usenet'):
            release_title = (getattr(r, '_source_metadata', None) or {}).get('release_title')
            if release_title:
                from core.download_plugins.torrent import _parse_release_title
                # Scene artist names can themselves contain bare hyphens.
                # Resolve the boundary against real evidence before the artist
                # gate: the requested song/album ending the name ("G-Eazy-
                # Lets_Get_Lost" is not by "G"), else the requested artist
                # starting it. Never substitute a wanted name.
                title_hints = (expected_title, getattr(spotify_track, 'album', None))
                parsed = _parse_release_title(release_title, title_hints=title_hints)
                if parsed == _parse_release_title(release_title):
                    parsed = None
                for artist in sorted((a for a in expected_artists if a), key=len, reverse=True):
                    hinted = _parse_release_title(release_title, artist_hint=artist, title_hints=title_hints)
                    if hinted[0].casefold() == artist.casefold():
                        parsed = hinted
                        break
                if parsed and parsed[0]:
                    r.artist, r.title, r.album = parsed[0], parsed[1], parsed[1]
        # Torrent/usenet release projections sometimes only have the indexer name
        # in the artist field when a title did not parse as "Artist - Release".
        # Treat that as unknown artist, not as a real mismatch.
        has_only_fallback_artist = _torrent_usenet_artist_is_fallback(r)
        candidate_artists = [] if has_only_fallback_artist else ([r.artist] if r.artist else [])
        confidence, match_type = matching_engine.score_track_match(
            source_title=expected_title,
            source_artists=expected_artists,
            source_duration_ms=expected_duration,
            candidate_title=r.title or '',
            candidate_artists=candidate_artists,
            candidate_duration_ms=r.duration or 0,
        )

        # Album-name fallback for torrent / usenet per-track results.
        #
        # When this fallback runs: hybrid mode + non-album batch (single
        # track wishlist / playlist of singles). Album-context batches
        # never reach here — the album-bundle gate in
        # core/downloads/album_bundle_dispatch.py engages the bulk-
        # download flow in single-source mode, and the hybrid chain
        # filter in core/downloads/task_worker.py strips torrent /
        # usenet from album batches in hybrid mode. What's left is the
        # single-track-in-hybrid case where a user is searching for one
        # track and the only torrent / usenet result is the album that
        # contains it.
        #
        # Without this fallback, "Luther (with SZA)" against a
        # candidate titled "GNX (2024) [FLAC]" scores ~0 on track-title
        # alone — even though the album torrent does in fact contain
        # the wanted track. Scoring the candidate title against the
        # wanted track's ALBUM name and taking the max gives album-
        # level releases a fair shot. The Auto-Import sweep then picks
        # the right file out of the downloaded album folder.
        expected_album = getattr(spotify_track, 'album', None) if spotify_track else None
        # Lidarr is an album grabber too, and its album/lookup carries no track
        # lists (only trackCount), so a Lidarr row is the album itself: titled
        # with the album name, like a torrent / usenet release.
        if r.username in ('torrent', 'usenet', 'lidarr') and expected_album:
            album_conf, _ = matching_engine.score_track_match(
                source_title=expected_album,
                source_artists=expected_artists,
                source_duration_ms=0,            # albums don't have one duration
                candidate_title=r.title or '',
                candidate_artists=candidate_artists,
                candidate_duration_ms=0,
            )
            if album_conf > confidence:
                confidence = album_conf
                match_type = 'album_release'

        # Version detection penalty — reject live/remix/acoustic when expecting original
        r_title_lower = (r.title or '').lower()
        is_wrong_version = False
        unpenalized = confidence
        version_detail = ''
        if not expected_is_version:
            # Expecting original — penalize versions
            for kw in _version_keywords:
                # A candidate that MARKS the version (qualifying position) is a
                # different recording even when the expected title contains the
                # same word canonically (#1640: "Live Again" vs
                # "Live Again (Live)" — the raw word check below can't see it
                # because the expected title has the word too). The raw word
                # check stays for chaff that never qualifies ("Drake Type Beat").
                # (expected_is_version=False already means the expected title
                # has no qualifying marker, so no expected-side check needed.)
                #
                # The marker arm additionally requires the candidate to carry
                # MORE occurrences than the expected title: an unparsed artist
                # prefix ahead of a separator ("HALO: Live Again" on
                # SoundCloud, "|" on YouTube) puts the canonical word after a
                # separator without making it a version qualifier.
                if ((_has_version_marker(r_title_lower, kw)
                        and _count_version_kw(r_title_lower, kw)
                        > _count_version_kw(expected_title_lower, kw))
                        or (_has_version_kw(r_title_lower, kw)
                            and not _has_version_kw(expected_title_lower, kw))):
                    confidence *= 0.4  # Heavy penalty
                    is_wrong_version = True
                    version_detail = f"{kw} version, asked for the original"
                    break
        else:
            # Expecting specific version — penalize results that don't have
            # it. A raw word-boundary check alone lets the studio recording
            # through when the expected title carries the keyword canonically
            # ("Live Again" vs the requested "Live Again (Live)"): compare
            # occurrence counts instead, so the candidate must carry at
            # least as many marks of the requested version as the expected
            # title. (Candidate count 0 is always < expected count >= 1, so
            # the old "not present at all" case is subsumed.)
            for kw in _version_keywords:
                if (_has_version_kw(expected_title_lower, kw)
                        and _count_version_kw(r_title_lower, kw)
                        < _count_version_kw(expected_title_lower, kw)):
                    confidence *= 0.5
                    is_wrong_version = True
                    version_detail = f"asked for the {kw} version, this isn't marked {kw}"
                    break

        # "Never download clean versions" (#2081) was only ever checked on
        # Soulseek: on every other source a "Song (Clean)" scored like the
        # original, because the title cleaner strips the bracket before the
        # titles are compared. a clean cut is another version here too,
        # unless the clean cut is what was asked for.
        # (a wanted title with the word in it at all is left alone: on a
        # source that puts the artist in the title, Taylor Swift's song is
        # "Taylor Swift - Clean")
        if (not is_wrong_version and _marked_clean(r_title_lower)
                and not re.search(r'\bclean\b', expected_title_lower)
                and _never_clean_versions()):
            confidence *= 0.4
            is_wrong_version = True
            version_detail = "clean version, and clean versions are switched off"

        # Artist gate — streaming APIs (Tidal/Qobuz/HiFi/Deezer) have reliable metadata,
        # so "My Will" by "B. Starr" should never match expected "B小町".
        # Torrent/usenet must also pass this gate so title-only matches
        # from the wrong artist do not get downloaded. YouTube gets a SOFT
        # version below: its artist field (title-parse or channel) is
        # unreliable, but "no artist evidence at all" now raises the bar
        # instead of waiving it — the old full exemption downloaded
        # "We Were Shameless" by the wrong band for "We're Shameless"
        # (apostrophe folding made the titles near-identical, and nothing
        # else was checked).
        if not has_only_fallback_artist:
            from core.acceleration import ratio as sequence_ratio
            import re as _re
            from core.matching.artist_aliases import symbol_names_match
            _cand_artist_raw = r.artist or ''
            _cand_artist = matching_engine.normalize_string(_cand_artist_raw)
            _best_artist = 0.0
            for _ea in expected_artists:
                # "!!!" normalises to nothing: compare it as it is written
                if symbol_names_match(_ea, _cand_artist_raw):
                    _best_artist = 1.0
                    break
                _ea_norm = matching_engine.normalize_string(_ea)
                if not _ea_norm:
                    continue
                # For short normalized names (e.g. "B小町"→"b"), containment is useless.
                # Compare original Unicode strings directly via similarity instead.
                if len(_ea_norm) <= 2:
                    _best_artist = max(_best_artist, sequence_ratio(_ea.lower(), _cand_artist_raw.lower()))
                elif _re.search(r'\b' + _re.escape(_ea_norm) + r'\b', _cand_artist):
                    _best_artist = 1.0
                    break
                elif _ea_norm == _cand_artist:
                    _best_artist = 1.0
                    break
                else:
                    _best_artist = max(_best_artist, _fuzzy_artist_similarity(_ea_norm, _cand_artist))
            if _best_artist < 0.5 and _credited_in_title(
                    expected_artists, _cand_artist_raw, r.title):
                _best_artist = 1.0
            # a tribute or karaoke act is not the artist it is named after.
            # "queen" is found as a word inside "queen tribute band", which
            # made the artist a perfect match on every source but torrents:
            # same title, same length, accepted. the soulseek scorer turns
            # these away by the folder name; this is the same rule for a
            # source that states the artist.
            _is_derivative = getattr(matching_engine, '_segment_is_derivative_act', None)
            if callable(_is_derivative) and any(
                    _is_derivative(matching_engine.normalize_string(_ea), _cand_artist)
                    for _ea in expected_artists if _ea):
                logger.info(
                    "[%s] Rejecting a tribute/karaoke act: expected=%s candidate=%r title=%r",
                    source_label, list(expected_artists), _cand_artist_raw, r.title or '')
                if why is not None:
                    _note(why, r, 'artist_mismatch',
                          f"{_cand_artist_raw} is a tribute or karaoke act, not "
                          f"{', '.join(expected_artists) or '?'}", confidence)
                continue
            # #2249: YouTube Topic channels often use romanized artist names (e.g.
            # "Saishinonana - Topic" for "彩糸乃七"). Check MusicBrainz/known aliases
            # before rejecting YouTube results on artist score.
            if r.username == 'youtube' and _best_artist < 0.5 and expected_artists:
                try:
                    _yt_aliases = list(_artist_aliases(expected_artists[0]) or [])
                except Exception:
                    _yt_aliases = []
                _yt_aliases += _handle_aliases
                for _al in _yt_aliases:
                    _al_norm = matching_engine.normalize_string(str(_al or ''))
                    if not _al_norm:
                        continue
                    if _al_norm == _cand_artist or (
                        len(_al_norm) > 2 and _re.search(r'\b' + _re.escape(_al_norm) + r'\b', _cand_artist)
                    ) or _fuzzy_artist_similarity(_al_norm, _cand_artist) >= 0.5:
                        _best_artist = 1.0
                        break
            # Raised from 0.4 → 0.5 to close a fencepost bug: SequenceMatcher
            # returns exactly 0.400 for "maduk" vs "tom walker" (5 chars vs
            # 10 chars with 2 coincidental char matches), which bypassed the
            # strict `< 0.4` check and let Tom Walker through as a candidate
            # for a Maduk track. The word-boundary containment check above
            # already short-circuits legitimate formatting variations
            # ("Beatles"/"The Beatles", "Maduk"/"Maduk feat. X") to sim=1.0,
            # so falling to SequenceMatcher means the strings are genuinely
            # different. 0.5 gives a safer buffer without blocking real
            # matches that would have scored above 0.85 anyway.
            if r.username == 'youtube':
                if _best_artist < 0.5:
                    # No artist evidence (random channel, unparsable video
                    # title). The title must then carry the WHOLE identity:
                    # near-exact confidence AND no significant words beyond
                    # the wanted title/artist + upload noise. This is what
                    # rejects "We Were Shameless" (the extra 'we'), reaction
                    # videos and mislabeled uploads while keeping legit
                    # "Song by Artist (lyrics)"-style uploads alive.
                    if confidence < 0.75 or not _title_words_are_expected(
                            r.title, expected_title, expected_artists):
                        logger.info(
                            "[%s] Rejecting candidate without artist evidence: "
                            "expected=%s candidate_artist=%r title=%r conf=%.2f",
                            source_label, list(expected_artists),
                            _cand_artist_raw, r.title or '', confidence,
                        )
                        if why is not None:
                            _note(why, r, 'artist_unverified',
                                  f"no artist evidence and title match {confidence:.2f} < 0.75"
                                  if confidence < 0.75 else
                                  "no artist evidence and the title has words beyond the song",
                                  confidence)
                        continue
            elif r.username in ('torrent', 'usenet') and not _release_artist_matches(
                    expected_artists, _cand_artist_raw):
                logger.info(
                    "[%s] Rejecting candidate due to artist mismatch: "
                    "expected=%s candidate=%r title=%r",
                    source_label,
                    list(expected_artists),
                    _cand_artist_raw,
                    r.title or '',
                )
                if why is not None:
                    _note(why, r, 'artist_mismatch',
                          f"{_cand_artist_raw or 'no artist'} vs {', '.join(expected_artists) or '?'}",
                          confidence)
                continue
            # a near-perfect match may carry an artist spelled its own way
            # (confidence >= 0.85 waives a middling artist score). it must
            # not carry a DIFFERENT artist: the confidence is the engine's,
            # whose artist part still counts a shared first word, so "Lil Jon"
            # scored 0.87 for Lil Yee's song and walked through, undoing the
            # prefix fix above. an artist that is nothing alike (< 0.25 once
            # the common first word is set aside) is refused at any confidence.
            elif _best_artist < 0.5 and (confidence < 0.85 or _best_artist < 0.25):
                if why is not None:
                    _note(why, r, 'artist_mismatch',
                          f"{_cand_artist_raw or 'no artist'} vs {', '.join(expected_artists) or '?'}",
                          confidence)
                continue

        # the title has to be right by itself: the artist and the length are
        # 0.40 of the score, and with them "Fatal Attraction" was fetched for
        # "The Machine". a release from the album grabbers is called like the
        # album, that is asked above
        _is_the_song = getattr(matching_engine, 'title_is_the_song', None)
        if (callable(_is_the_song) and expected_title and r.username not in ('torrent', 'usenet', 'lidarr')
                and not _is_the_song(expected_title, r.title or '', (expected_artists or [''])[0])):
            if why is not None:
                _note(why, r, 'match_weak', f"'{r.title or ''}' is another title than '{expected_title}'", confidence)
            continue

        # the length check comes after the identity checks (#1980). it used to
        # run first, so on a strict source every other artist's song of the
        # same name was filed as "wrong length", never "wrong artist", and the
        # one right-artist version of a different length was lost among them
        if (
            r.username in _strict_duration_sources
            and _duration_mismatch_exceeds_integrity_tolerance(
                expected_duration, r.duration or 0,
                same_recording(getattr(spotify_track, 'isrc', None),
                               (getattr(r, '_source_metadata', None) or {}).get('isrc')))
        ) or _youtube_length_refused(expected_duration, r):
            logger.info(
                "[%s] Rejecting candidate due to duration mismatch before download: "
                "expected %.1fs, candidate %.1fs",
                source_label,
                expected_duration / 1000.0,
                (r.duration or 0) / 1000.0,
            )
            if why is not None:
                _note(why, r, 'duration_mismatch',
                      f"{_fmt_dur(r.duration)} vs expected {_fmt_dur(expected_duration)}")
            continue

        r.confidence = confidence
        r.version_type = 'wrong_version' if is_wrong_version else match_type
        # every best-of copy of a song scores the same here; this says which
        # one is on the album being downloaded (#1866). torrent/usenet rows
        # carry the release name, already scored above.
        _album_match = getattr(matching_engine, 'album_field_match', None)
        if _album_match and r.username not in ('torrent', 'usenet', 'youtube'):
            r.album_match = _album_match(expected_album, getattr(r, 'album', None))
        if confidence >= 0.60:
            scored.append(r)
        elif why is not None:
            # The ×0.4 / ×0.5 penalty caps a wrong version at 0.5, so it can
            # never reach 0.60: the version alone sank it.
            if is_wrong_version:
                _note(why, r, 'version_conflict',
                      f"{version_detail} (match {unpenalized:.2f} before the penalty)", confidence)
            else:
                _note(why, r, 'match_weak', f"match {confidence:.2f} < 0.60", confidence)

    if scored:
        # Sort by confidence (best match first)
        scored.sort(key=lambda x: (x.confidence, getattr(x, 'album_match', 0) or 0),
                    reverse=True)
        best = scored[0]
        logger.info(f"[{source_label}] {len(scored)}/{len(results)} candidates passed validation "
              f"(best: {best.confidence:.2f} '{best.artist} - {best.title}')")
        return scored
    return []


_ZERO_SCORE_VERSIONS = frozenset({'live', 'remix', 'acoustic', 'instrumental', 'slowed', 'sped_up'})


def _artist_aliases(name):
    """other names the library or musicbrainz knows this artist by: the same
    lookup the acoustid check uses, cached per name."""
    from core.acoustid_verification import _resolve_expected_artist_aliases
    return _resolve_expected_artist_aliases(name)


def _unreadable(row) -> bool:
    """the matcher took this file for its album folder, title and length: the
    artist is written in another script than the folders, so a missing name
    says nothing (#2958)"""
    return bool(getattr(row, 'artist_unreadable', False))


def _segments_name(filename, words) -> bool:
    for segment in re.split(r'[/\\]', str(filename or '')):
        seg_words = _segment_words(segment) if segment else set()
        if seg_words and words.issubset(seg_words):
            return True
    return False


def _rescue_by_artist_alias(results, accepted, spotify_track, max_q):
    """Score the refused soulseek files again under each alias of the artist.

    Only files whose path names the alias are rescored, each as if the
    request had named the artist that way. Returns the alias word sets, for
    the path gate after the quality filter. Looked up only when something
    was refused, so a clean search never asks. A file taken without its
    artist's name is asked again as well: under an alias it may name him, and
    is worth more then.
    """
    artists = list(getattr(spotify_track, 'artists', None) or [])
    if not artists or matching_engine is None:
        return []
    there = {id(r) for r in accepted}
    unread = {id(r): getattr(r, 'confidence', None) for r in accepted if _unreadable(r)}
    taken = there - set(unread)
    leftovers = [r for r in results or ()
                 if id(r) not in taken
                 and getattr(r, 'username', None) not in _STREAMING_USERNAMES
                 and (max_q <= 0 or (getattr(r, 'queue_length', 0) or 0) <= max_q)]
    if not leftovers:
        return []
    primary = artists[0].get('name', '') if isinstance(artists[0], dict) else str(artists[0] or '')
    known = {matching_engine.normalize_string(str(a.get('name', '') if isinstance(a, dict) else a))
             for a in artists}
    try:
        aliases = list(_artist_aliases(primary) or [])
    except Exception as exc:  # noqa: BLE001 - no alias is the old behaviour
        logger.debug("artist alias lookup failed for %r: %s", primary, exc)
        return []
    word_sets = []
    for alias in dict.fromkeys(str(a or '').strip() for a in aliases):
        normalized = matching_engine.normalize_string(alias) if alias else ''
        words = set(normalized.split())
        if not words or normalized in known:
            continue
        word_sets.append(words)
        named = [r for r in leftovers if id(r) not in taken and _segments_name(r.filename, words)]
        if not named:
            continue
        alias_track = copy.copy(spotify_track)
        try:
            alias_track.artists = [alias, *artists[1:]]
        except AttributeError:
            continue
        for row in matching_engine.find_best_slskd_matches_enhanced(alias_track, named):
            if id(row) not in taken and not _unreadable(row):
                taken.add(id(row))
                if id(row) not in there:
                    accepted.append(row)
                logger.info("[Soulseek] %s accepted under the artist's alias %r", row.filename, alias)
    for row in accepted:
        if id(row) in unread and id(row) not in taken:
            # no alias named him: as it was taken
            row.confidence, row.artist_unreadable = unread[id(row)], True
    return word_sets


def _note_unmatched(results, matched, max_q, why, spotify_track=None):
    """Say why find_best_slskd_matches_enhanced (+ recovery) left rows out.

    The engine only returns survivors, so read its footprints: its queue gate
    (applied only when something is within the limit), a 0.0 score from a
    strict version reject, otherwise a score at or under its 0.58 bar.

    For YouTube fallthrough rows the structured lane already said why; a
    generic path-score miss on a video title adds nothing, so it doesn't
    overwrite that.
    """
    matched_ids = {id(r) for r in matched}
    queue_gated = max_q > 0 and any(
        (getattr(r, 'queue_length', 0) or 0) <= max_q for r in results)
    for r in results:
        if id(r) in matched_ids:
            continue
        queued = getattr(r, 'queue_length', 0) or 0
        if queue_gated and queued > max_q:
            _note(why, r, 'peer_queue', f"{queued} in the peer's queue, limit {max_q}")
            continue
        conf = getattr(r, 'confidence', None)
        if not conf:
            version = ''
            try:
                version = matching_engine.detect_version_type(r.filename or '')[0]
            except Exception:  # noqa: BLE001 - stub engines, odd filenames
                version = ''
            asked = ''
            if version and spotify_track is not None:
                try:
                    asked = matching_engine.detect_version_type(
                        getattr(spotify_track, 'name', '') or '')[0]
                except Exception:  # noqa: BLE001 - stub engines
                    asked = ''
            # a live file on a live request was refused for something else
            if version in _ZERO_SCORE_VERSIONS and version != asked:
                _note(why, r, 'version_conflict', f"{version} version, asked for the original",
                      0.0, keep_existing=True)
                continue
        _note(why, r, 'match_weak', f"match {_conf_text(conf)}, needs over 0.58", conf,
              keep_existing=True)


def _note_soulseek_quality_drops(before, after, client, why):
    """Split the Soulseek quality filter's drops into quarantine, size, profile.

    filter_results_by_quality_preference does all three and returns only the
    survivors; re-ask the first two questions of just the dropped rows.
    """
    kept = {id(r) for r in after}
    dropped = [r for r in before if id(r) not in kept]
    if not dropped:
        return
    not_quarantined = dropped
    drop_quarantined = getattr(client, '_drop_quarantined_sources', None)
    if callable(drop_quarantined):
        try:
            not_quarantined = drop_quarantined(list(dropped))
        except Exception:  # noqa: BLE001 - explanation only
            not_quarantined = dropped
    clear = {id(r) for r in not_quarantined}
    try:
        from core.downloads.size_limit import (
            configured_limit, size_reject_reason, too_small_for_lossless)
        cap = configured_limit()
        size_why = {id(r): size_reject_reason(r, cap=cap) for r in not_quarantined}
    except Exception:  # noqa: BLE001 - explanation only
        size_why, cap = {}, 0
    for r in dropped:
        conf = getattr(r, 'confidence', None)
        if id(r) not in clear:
            _note(why, r, 'quarantined', "this exact file failed an earlier import", conf)
        elif size_why.get(id(r)) == 'too_small':
            kbps = too_small_for_lossless(r) or 0
            _note(why, r, 'too_small',
                  f"claims {str(getattr(r, 'quality', '') or '').upper()} but its size is only "
                  f"{kbps:.0f} kbit/s: too small to be real lossless audio", conf)
        elif size_why.get(id(r)) == 'too_large':
            size_mb = (getattr(r, 'size', 0) or 0) / 1_000_000
            _note(why, r, 'too_large', f"{size_mb:.0f} MB, over the {cap:g} MB/min limit", conf)
        else:
            _note(why, r, 'below_profile',
                  f"{_quality_label(r)} doesn't meet the quality profile", conf)


def _match_filename_candidates(results, spotify_track, profile_id=None, why=None):
    """Soulseek path matcher, or YouTube structured-score fallthrough."""
    # Uses the existing, powerful matching engine for scoring (Soulseek P2P results)
    _max_q = config_manager.get('soulseek.max_peer_queue', 0) or 0
    initial_candidates = matching_engine.find_best_slskd_matches_enhanced(spotify_track, results, max_peer_queue=_max_q)
    # The generic path scorer can put a structurally unusual but exact title
    # below its 0.58 threshold. It has already scored and version-checked
    # every row (a version reject scores 0.0), so recover Soulseek files that
    # still have positive confidence, an exact-title interpretation, and the
    # artist in their path — the last so the recovery cannot undo the
    # engine's short-title guard for a fuzzy-artist folder. Keep the
    # configured queue gate's all-filtered fallback semantics.
    if results and all(getattr(row, 'username', None) not in _STREAMING_USERNAMES
                       for row in results):
        eligible = list(results)
        if _max_q > 0:
            within_queue = [row for row in eligible
                            if (getattr(row, 'queue_length', 0) or 0) <= _max_q]
            if within_queue:
                eligible = within_queue
        accepted_ids = {id(row) for row in initial_candidates}
        for row in eligible:
            if id(row) in accepted_ids or (getattr(row, 'confidence', 0) or 0) <= 0:
                continue
            identity = match_track(spotify_track, row)
            if identity.matches and identity.artist_path_evidence:
                initial_candidates.append(row)
    # a folder can name the artist the way his own country does (久石譲 for
    # joe hisaishi) or the other way round; the artist's known aliases count
    # as naming him (#2105)
    alias_words = _rescue_by_artist_alias(results, initial_candidates, spotify_track, _max_q)
    if why is not None:
        _note_unmatched(results, initial_candidates, _max_q, why, spotify_track)
    if not initial_candidates:
        return []

    # Identity is evidence for logging/ordering, never a rejection: a parsed
    # title is not authoritative metadata.
    for candidate in initial_candidates:
        if getattr(candidate, 'username', None) in _STREAMING_USERNAMES:
            continue
        identity = match_track(spotify_track, candidate)
        if identity.matches:
            candidate.soulseek_match_evidence = identity

    # Skip quality filtering for streaming source results that somehow got here
    is_streaming_source = initial_candidates[0].username in _STREAMING_USERNAMES if initial_candidates else False

    if is_streaming_source:
        source_label = initial_candidates[0].username.title()
        if any(getattr(c, 'username', None) == 'youtube' for c in initial_candidates):
            quality_filtered_candidates = _filter_youtube_by_quality(
                initial_candidates, profile_id, why=why,
            )
            if not quality_filtered_candidates:
                logger.error("[Quality Filter] No YouTube candidates match quality profile - download will fail per user preferences")
                return []
        else:
            logger.info(f"[{source_label}] Skipping quality filter - streaming source handles quality internally")
            quality_filtered_candidates = initial_candidates
    else:
        # Filter by user's quality profile before artist verification (Soulseek only)
        # Use existing download_orchestrator to avoid re-initializing (which accesses download_path filesystem)
        soulseek = download_orchestrator.client('soulseek')
        # the artist first, then the quality. the quality filter keeps only
        # the best tier present, and it ran before anyone asked whose files
        # they were: FLAC copies in folders that never name the artist
        # ("Album (2010)/01 - Song.flac") won the tier, were then dropped for
        # not naming the artist, and the MP3 320 copies filed properly under
        # "Artist/..." had already been thrown away. "none passed", not found,
        # with the right file in the results. when at least one result names
        # the artist only those are ranked; when none does, nothing changes
        # (the check below turns them away and says why).
        _named = _results_naming_the_artist(initial_candidates, spotify_track, alias_words)
        _named_ids = {id(c) for c in _named}
        _unread = [c for c in initial_candidates if _unreadable(c) and id(c) not in _named_ids]
        _pool = _named or _unread or initial_candidates
        quality_filtered_candidates = soulseek.filter_results_by_quality_preference(
            _pool, profile_id=profile_id)
        if why is not None:
            _note_soulseek_quality_drops(
                _pool, quality_filtered_candidates, soulseek, why)
            _pool_ids = {id(c) for c in _pool}
            for _c in initial_candidates:
                if id(_c) not in _pool_ids:
                    _note(why, _c, 'artist_mismatch',
                          "another copy names the artist" if _named and _unreadable(_c) else
                          f"no folder or filename names "
                          f"{', '.join(map(str, spotify_track.artists or []))}",
                          getattr(_c, 'confidence', None))
        if _named and _unread and not quality_filtered_candidates:
            # the copies that name him are all in a quality this profile doesn't
            # take: the ones in the album's own folder are next (#2958)
            quality_filtered_candidates = soulseek.filter_results_by_quality_preference(
                _unread, profile_id=profile_id)
            if why is not None:
                _note_soulseek_quality_drops(
                    _unread, quality_filtered_candidates, soulseek, why)

        # IMPORTANT: Respect empty results from quality filter
        # If user has strict quality requirements (e.g., FLAC-only with fallback disabled),
        # and no results match, we should fail the download rather than force a fallback.
        # The quality filter already has its own fallback logic controlled by the user's settings.
        if not quality_filtered_candidates:
            logger.error("[Quality Filter] No candidates match quality profile - download will fail per user preferences")
            return []

    verified_candidates = []
    spotify_artists = spotify_track.artists if spotify_track.artists else []

    # Pre-normalize all artist names into word sets using the matching engine
    # This handles Cyrillic, accents, special chars ($), separators, etc.
    artist_word_sets = _artist_word_sets(spotify_artists, alias_words)

    for candidate in quality_filtered_candidates:
        # Streaming results: the matching engine already scored the title.
        # YouTube is the exception — this is the FALLTHROUGH lane for results
        # that failed structured validation, and it used to re-admit exactly
        # the chaff the gate above rejects (wrong-artist near-titles, renamed
        # uploads). Same discipline here: artist evidence in the title/artist
        # fields, or a title made only of wanted words + upload noise.
        if is_streaming_source:
            if candidate.username == 'youtube':
                # A cover/remix/reaction is never rescued by the fallthrough,
                # even from the right artist's own channel.
                _want_lower = (spotify_track.name or '').lower() if spotify_track else ''
                _cand_lower = (candidate.title or '').lower()
                marker = next((kw for kw in _VERSION_KEYWORDS
                               if _has_version_kw(_cand_lower, kw)
                               and not _has_version_kw(_want_lower, kw)), None)
                if marker is not None:
                    logger.info("[Youtube] Fallthrough rejecting %r — alternate "
                                "recording marker", candidate.title or '')
                    _note(why, candidate, 'version_conflict',
                          f"{marker} version, asked for the original",
                          getattr(candidate, 'confidence', None))
                    continue
                if artist_word_sets:
                    cand_text_words = set(matching_engine.normalize_string(
                        f"{candidate.artist or ''} {candidate.title or ''}").split())
                    artist_evident = any(w.issubset(cand_text_words) for w in artist_word_sets)
                    if not artist_evident and not _title_words_are_expected(
                            candidate.title, spotify_track.name if spotify_track else '',
                            spotify_artists):
                        logger.info("[Youtube] Fallthrough rejecting %r — no artist "
                                    "evidence and foreign title words", candidate.title or '')
                        _note(why, candidate, 'artist_unverified',
                              "no artist evidence and the title has words beyond the song",
                              getattr(candidate, 'confidence', None))
                        continue
                # a version taken on purpose is measured against its own length
                _want_ms = (getattr(spotify_track, 'duration_ms', 0) or 0) if spotify_track else 0
                if (not getattr(candidate, 'preferred_version_hit', False)
                        and _youtube_length_refused(_want_ms, candidate)):
                    logger.info("[Youtube] Fallthrough rejecting %r — %s, expected %s",
                                candidate.title or '', _fmt_dur(candidate.duration), _fmt_dur(_want_ms))
                    _note(why, candidate, 'duration_mismatch',
                          f"{_fmt_dur(candidate.duration)} vs expected {_fmt_dur(_want_ms)}",
                          getattr(candidate, 'confidence', None))
                    continue
            verified_candidates.append(candidate)
            continue

        # No artist info available — can't verify, accept candidate
        if not artist_word_sets:
            verified_candidates.append(candidate)
            continue

        # Split the Soulseek path into segments (folders + filename) and check each one.
        # This prevents false positives where a short artist name like "Sia" accidentally
        # matches inside a folder name like "Enthusiastic" — by checking words within
        # individual segments rather than a flat substring of the entire path.
        artist_found = _unreadable(candidate) or _path_names_an_artist(candidate.filename, artist_word_sets)

        if artist_found:
            verified_candidates.append(candidate)
        elif why is not None:
            _note(why, candidate, 'artist_mismatch',
                  f"no folder or filename names {', '.join(map(str, spotify_artists))}",
                  getattr(candidate, 'confidence', None))
    return verified_candidates
