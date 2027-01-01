"""AcoustID Scanner Job — fingerprints library tracks to detect wrong downloads.

Scans the entire library (not just Transfer) by resolving DB file paths to
actual files on disk. Creates actionable findings that can be fixed:
  - 'retag': Update DB metadata to match what the file actually is
  - 'redownload': Add the expected track to wishlist and delete the wrong file
  - 'delete': Remove the wrong file and its DB record
"""

import bisect
import os
import re
from collections.abc import Mapping
from contextlib import closing
from core.library2.maintenance_subjects import active_file_subjects
from core.library2.maintenance_subjects import subject_details
import time
from difflib import SequenceMatcher
from typing import Any, Dict, Optional

from core import acoustid_account
from core.repair_jobs import register_job
from core.repair_jobs.base import (
    JobContext,
    JobResult,
    RepairJob,
    hand_tagged_path_keys,
    is_hand_tagged_path,
    scoped_file_subjects,
)
from utils.logging_config import get_logger
from core.matching.audio_verification import fingerprint_is_ambiguous, Decision
from core.matching.acoustid_candidates import (
    fingerprint_length_contradicts, top_scored_recordings,
)

logger = get_logger("repair_job.acoustid")

AUDIO_EXTENSIONS = {'.mp3', '.flac', '.ogg', '.opus', '.m4a', '.aac', '.wav', '.wma', '.aiff', '.aif'}


def _import_recording_mbids(subject: Dict[str, Any]) -> frozenset:
    """The AcoustID recordings the import-time check judged this file against.

    Written by the download pipeline into ``pipeline_result_json`` (see
    ``core/library2/autolink._pipeline_result_json``). Empty for files that
    predate it or that SoulSync never downloaded — those simply get no
    identity contract and the scan decides on its own, as it always did.
    """
    import json

    raw = subject.get("pipeline_result_json")
    if not raw:
        return frozenset()
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return frozenset()
    if not isinstance(parsed, dict):
        return frozenset()
    values = parsed.get("acoustid_recording_mbids") or []
    if not isinstance(values, (list, tuple, set)):
        return frozenset()
    return frozenset(str(v) for v in values if v)


def _length_the_source_gave(subject: Dict[str, Any]) -> Optional[float]:
    """seconds the metadata source gave for this song when it was imported
    (#3039). only while the song still has the title it was asked for by:
    matched to another version since, that length is the old one's"""
    import json

    from core.text.normalize import normalize_key
    try:
        asked = (json.loads(subject.get("pipeline_result_json") or "{}") or {}).get("asked_for") or {}
        if normalize_key(asked.get("title") or "") != normalize_key(subject.get("title") or ""):
            return None
        return (int(asked.get("duration_ms") or 0) / 1000.0) or None
    except (AttributeError, TypeError, ValueError):
        return None


def _length_at_the_sources(context: Any, expected: Dict[str, Any], runs: float) -> Optional[float]:
    """seconds, the nearest to ``runs`` that the song's matches give"""
    from core.library2.whose import length_at_sources
    subject = expected.get('lib2_subject') or {}
    if not subject.get('track_id'):
        return None
    try:
        with closing(context.db._get_connection()) as conn:
            return (length_at_sources(conn, int(subject['track_id']), runs * 1000) / 1000.0) or None
    except Exception as e:  # noqa: BLE001 - without it the names decide, as before
        logger.debug("length at the sources unknown for track %s: %s", subject.get('track_id'), e)
        return None


def _import_acoustid_result(subject: Dict[str, Any]) -> str:
    """What the import-time check concluded ('pass', 'skip', ...), or '' for a
    file imported before it was stored (#2886)."""
    import json

    raw = subject.get("pipeline_result_json")
    if not raw:
        return ""
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return ""
    if not isinstance(parsed, dict):
        return ""
    return str(parsed.get("acoustid_result") or "").strip().lower()


# progress is saved this often while a pass runs (#2404). it used to be saved
# every 200 fingerprinted tracks only, so a worker killed before that (the
# oom killer, a restart) lost the whole run and the next one redid the same
# tracks, every day
CHECKPOINT_EVERY_TRACKS = 10
CHECKPOINT_EVERY_SECONDS = 30.0
# how often the scan checks the container's memory, and how often it logs it
# while memory tracking is on (#2891)
MEMORY_CHECK_EVERY = 5
MEMORY_LOG_EVERY = 25

# catalogue rows read at once (#2404). the whole library used to be read up
# front, every subject with its artist bio, lyrics and tag json, ~20-40 KB a
# track: several GB held for a whole pass on a 300k-track library
SUBJECT_PAGE_SIZE = 250


class _PagedTracks(Mapping):
    """the scan's track list, read a page at a time.

    the keys come from a light query over lib2_track_files. it can name a few
    more than the full read would (a locked album, a quarantined path), the
    page read drops those the same way. values are built the way
    _load_db_tracks always built them, only for the page being walked, so
    memory stays flat however big the library is."""

    def __init__(self, context, plan):
        self._context = context
        # parallel lists in key order: the key, and the file id that can own
        # it (a tuple, lowest first, when a track has two primary files).
        # kept lean on purpose, it's held for the whole pass
        self._keys = [key for key, _ids in plan]
        self._fids = [ids[0] if len(ids) == 1 else ids for _key, ids in plan]
        self._page_no = None
        self._page: Dict[str, Dict[str, Any]] = {}

    def _load_page(self, page_no):
        if self._page_no == page_no:
            return self._page
        lo, hi = page_no * SUBJECT_PAGE_SIZE, (page_no + 1) * SUBJECT_PAGE_SIZE
        chunk = [(key, fids if isinstance(fids, tuple) else (fids,))
                 for key, fids in zip(self._keys[lo:hi], self._fids[lo:hi], strict=True)]
        file_ids = [fid for _key, ids in chunk for fid in ids]
        # drop the last page before reading the next, never two at once
        self._page_no, self._page = None, {}
        subjects = scoped_file_subjects(self._context, active_file_subjects(
            self._context.db, self._context.config_manager, file_ids=file_ids))
        by_file = {int(s["file_id"]): s for s in subjects if not s.get("derived_from_file_id")}
        page = {}
        for key, ids in chunk:
            # the lowest file id owns a shared key, as the full read's order did
            subject = next((by_file[fid] for fid in ids if fid in by_file), None)
            if subject is not None:
                page[key] = _track_info(subject)
        self._page_no, self._page = page_no, page
        return page

    def __getitem__(self, key):
        n = bisect.bisect_left(self._keys, key)
        if n >= len(self._keys) or self._keys[n] != key:
            raise KeyError(key)
        return self._load_page(n // SUBJECT_PAGE_SIZE)[key]

    def __iter__(self):
        for n, key in enumerate(self._keys):
            if key in self._load_page(n // SUBJECT_PAGE_SIZE):
                yield key

    def __len__(self):
        return len(self._keys)

    def walk_after(self, checkpoint_id):
        """(how many keys sort past the checkpoint, iterator of (key, info))"""
        start = 0 if checkpoint_id is None else bisect.bisect_right(self._keys, checkpoint_id)

        def _walk():
            for n in range(start, len(self._keys)):
                key = self._keys[n]
                page = self._load_page(n // SUBJECT_PAGE_SIZE)
                if key in page:
                    yield key, page[key]
        return len(self._keys) - start, _walk()


def _track_info(subject: Dict[str, Any]) -> Dict[str, Any]:
    """what the scan reads about one catalogue file"""
    return {
        "entity_id": f"lib2:{subject['track_id']}",
        "title": subject.get("title") or "",
        "artist": subject.get("artist_name") or "",
        "file_path": str(subject["path"]),
        "track_number": subject.get("track_number"),
        "album_title": subject.get("album_title") or "",
        "album_thumb_url": subject.get("album_image"),
        "artist_thumb_url": subject.get("artist_image"),
        "artist_id": subject.get("artist_id"),
        "track_artist": subject.get("artist_name") or "",
        "album_artist": subject.get("artist_name") or "",
        "duration_ms": subject.get("duration") or 0,
        "lib2_file_id": int(subject["file_id"]),
        "lib2_subject": subject,
        "import_recording_mbids": _import_recording_mbids(subject),
        "import_acoustid_result": _import_acoustid_result(subject),
        "source_duration_s": _length_the_source_gave(subject),
        "db_verification_status": subject.get("verification_status"),
    }


def _track_key(track_id, file_id, is_primary) -> str:
    entity = f"lib2:{track_id}"
    return entity if is_primary else f"{entity}#{int(file_id)}"


def _track_plan(context) -> list:
    """[(key, (file ids, lowest first))] for every file the scan could walk,
    sorted by key. one light query, no subject payloads"""
    from core.library2.sql_util import owner_clause

    with closing(context.db._get_connection()) as conn:
        if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_track_files'").fetchone():
            return []
        # a run scoped to a list of files reads only those rows (the path
        # index), not the plan of the whole library filtered page by page
        scope = getattr(context, "scope", None)
        listed = scope.get("file_paths") if isinstance(scope, dict) else None
        narrow, params = "", ()
        if isinstance(listed, (list, tuple, set, frozenset)):
            import json
            narrow = " AND f.path IN (SELECT value FROM json_each(?))"
            params = (json.dumps(sorted({str(p) for p in listed if p})),)
        rows = conn.execute(
            "SELECT f.id, f.track_id, f.is_primary FROM lib2_track_files f "
            "WHERE f.path IS NOT NULL AND f.path<>'' AND f.track_id IS NOT NULL "
            "AND f.derived_from_file_id IS NULL "
            "AND COALESCE(f.file_state,'active')='active'" + narrow
            + owner_clause(column="f.owner_profile_id"), params
        )
        keyed: Dict[str, Any] = {}
        for file_id, track_id, is_primary in rows:
            key = _track_key(track_id, file_id, is_primary)
            had = keyed.get(key)
            keyed[key] = int(file_id) if had is None else tuple(sorted(
                (*(had if isinstance(had, tuple) else (had,)), int(file_id))))
    return [(key, ids if isinstance(ids, tuple) else (ids,)) for key, ids in sorted(keyed.items())]


# a file's mtime comes from whatever wrote it: a nas clock running behind,
# or exfat rounding down to 2 s, can stamp a change made just after a pass
# started as older than the pass. the slack rescans those instead of
# trusting them forever
VERIFIED_CUTOFF_SLACK_S = 600


def clear_rule_from(settings: Dict[str, Any]) -> Dict[str, float]:
    """the thresholds of a "clearly another song" finding, from the job settings"""
    def num(key, default):
        try:
            return float(settings.get(key, default))
        except (TypeError, ValueError):
            return default
    return {'fingerprint': num('clear_min_fingerprint', 0.95),
            'artist': num('clear_min_artist_similarity', 0.60),
            'title': num('clear_max_title_similarity', 0.50)}


def _one_title_holds_the_other(expected_title, heard_title) -> bool:
    """"NIGHT CALLS - WITH SOME GUEST" against "NIGHT CALLS", "Harbour Prod. by
    Someone Else" against "Harbour": one title with words added is the same
    song, however low the similarity of the two strings"""
    from core.matching.audio_verification import _annotations_kept, normalize
    for read in (normalize, _annotations_kept):
        a, b = read(expected_title or ''), read(heard_title or '')
        if not a or not b:
            continue
        short, long_ = sorted((a, b), key=len)
        if short == long_ or f' {short} ' in f' {long_} ':
            return True
    return False


def _scripts(text) -> set:
    """the writing systems of a title's letters: 'latin' or the first word of
    the Unicode name (HANGUL, CJK, CYRILLIC, ...)"""
    import unicodedata
    found = set()
    for ch in str(text or ''):
        if not ch.isalpha():
            continue
        if ch.isascii():
            found.add('latin')
            continue
        name = unicodedata.name(ch, '')
        first = name.split(' ', 1)[0] if name else ''
        found.add('latin' if first == 'LATIN' else first or 'other')
    return found


def _titles_in_other_scripts(expected_title, heard_title) -> bool:
    """"Doll" against "인형": a title and its translation compare as nothing
    alike, and are often the same song"""
    a, b = _scripts(expected_title), _scripts(heard_title)
    return bool(a) and bool(b) and not (a & b)


# a catalogue number names a classical work: "Swimmers, S. 366",
# "Morgen, Op.27, No.4", "Suite in G Minor, HWV 452". The same work is
# titled many ways (by its number, its words, its movement), so a title
# that compares as nothing alike is no sign of other music
_WORK_NUMBER = re.compile(
    r'(?:^|[\s,(:;])(?:(?:op|opus|hwv|bwv|kv|rv|hob|trv|woo|sz|wwv)\.?|[ksdl]\.)\s*\d', re.I)
# a track of a DJ mix or a locked groove runs into the next one, and an a
# cappella is a stem: the fingerprint hears its neighbour, not wrong audio
_RUNS_INTO_OTHERS = re.compile(r'\b(?:mixed|continuous mix|dj mix|locked groove|a ?cappella)\b', re.I)
_PLAIN_WORDS = {'remix', 'remixed', 'version', 'edit', 'radio', 'extended', 'original', 'live',
                'remaster', 'remastered', 'acoustic', 'instrumental', 'english', 'spanish',
                'mix', 'feat', 'featuring', 'with', 'reprise', 'intro', 'outro', 'there', 'their',
                'about', 'never', 'other'}


def _classical_work(*titles) -> bool:
    return any(_WORK_NUMBER.search(str(t or '')) for t in titles)


def _runs_into_others(*titles) -> bool:
    return any(_RUNS_INTO_OTHERS.search(str(t or '')) for t in titles)


def _core_words(title) -> set:
    """the words of a title before any bracket or dash tail, at least five
    letters and not a version word"""
    from core.matching.audio_verification import normalize
    head = re.split(r'\s[-\u2013\u2014]\s|[(\[]', str(title or ''), maxsplit=1)[0]
    return {w for w in normalize(head).split() if len(w) >= 5 and w not in _PLAIN_WORDS}


def _all_words(title) -> set:
    """every word of a title, brackets and dash tail included, at least five
    letters and not a version word"""
    from core.matching.audio_verification import normalize
    return {w for w in normalize(re.sub(r'[()\[\]]', ' ', str(title or ''))).split()
            if len(w) >= 5 and w not in _PLAIN_WORDS}


def _share_a_word_or_part(expected_title, heard_title) -> bool:
    """"El Gran Baboomba" against "Il grande Baboomba", "Our Time / Everybody
    Says Don't" against "Our Time / Anyone Can Whistle": a word or a medley
    part in common is a translation, a spelling or a medley, not other music.
    A word of one title's head may sit in the other's brackets: "Harbour
    Lights: Dance of the Quiet Spirits" against "Melody (Dance of the Quiet
    Spirits) from Harbour Lights" is one piece under two names"""
    from core.matching.audio_verification import normalize
    if _core_words(expected_title) & _core_words(heard_title):
        return True
    if (_core_words(expected_title) & _all_words(heard_title)
            or _core_words(heard_title) & _all_words(expected_title)):
        return True
    parts = lambda t: {normalize(x) for x in str(t or '').split('/') if normalize(x)}  # noqa: E731
    a, b = parts(expected_title), parts(heard_title)
    return len(a) > 1 and len(b) > 1 and bool(a & b)


_ARTIST_SPLIT = re.compile(r'\s+(?:feat\.?|ft\.?|featuring|with|x|vs\.?)\s+|\s*[&,;/+]\s*', re.I)


def _same_artist(expected_artist, heard_artist) -> bool:
    """one artist named in both: the whole name of one of the expected
    artists is a whole name in the heard credit, or the other way round.
    A shared word ("Lina e Rivers", "BIG RIVERS") is not the same artist"""
    from core.matching.audio_verification import normalize

    def names(credit):
        whole = normalize(credit or '')
        parts = {normalize(x) for x in _ARTIST_SPLIT.split(str(credit or ''))}
        return {n for n in parts | {whole} if n}
    a, b = names(expected_artist), names(heard_artist)
    return bool(a & b)


def is_clear_case(rule, *, fingerprint, title_sim, artist_sim, ambiguous, force_imported,
                  expected_title=None, heard_title=None,
                  expected_artist=None, heard_artist=None) -> bool:
    """Another song by the same artist, with nothing to doubt: the fingerprint
    is sure of one recording, the artist agrees and the title does not. A
    different artist can be a wrong library credit rather than wrong audio, a
    close title another version or spelling, a title held in the other the
    same song with words added, and several recordings no single answer:
    those wait for a person. With both titles given the title similarity is
    worked out again here (a stored one can predate a better comparison)."""
    try:
        if expected_title is not None and heard_title is not None:
            from core.matching.audio_verification import normalize
            if not normalize(expected_title or '') or not normalize(heard_title or '') \
                    or str(heard_title).strip() == '?':
                return False      # nothing to compare is never clear
            if _one_title_holds_the_other(expected_title, heard_title):
                return False
            if _titles_in_other_scripts(expected_title, heard_title):
                return False
            if _classical_work(expected_title, heard_title):
                return False
            if _runs_into_others(expected_title, heard_title):
                return False
            if _share_a_word_or_part(expected_title, heard_title):
                return False
        if expected_artist is not None and heard_artist is not None \
                and not _same_artist(expected_artist, heard_artist):
            return False      # a wrong library credit, not wrong audio
        if expected_title is not None and heard_title is not None:
            from core.matching.audio_verification import similarity
            title_sim = similarity(expected_title, heard_title)
        return (not ambiguous and not force_imported
                and float(fingerprint) >= rule['fingerprint']
                and float(artist_sim) >= rule['artist']
                and float(title_sim) < rule['title'])
    except (TypeError, ValueError, KeyError):
        return False


@register_job
class AcoustIDScannerJob(RepairJob):
    job_id = 'acoustid_scanner'
    display_name = 'AcoustID Scanner'
    description = 'Fingerprints library tracks to detect wrong downloads'
    help_text = (
        'Scans your music library by fingerprinting audio files and comparing '
        'them against the AcoustID database. Detects cases where the wrong song '
        'was downloaded — even if the filename and tags look correct.\n\n'
        'When a mismatch is found, you can:\n'
        '• Retag — update the DB record to match the actual audio content\n'
        '• Redownload — add the correct track to your wishlist and remove the wrong file\n'
        '• Delete — remove the wrong file entirely\n\n'
        'The job processes tracks in batches with checkpointing so it resumes '
        'where it left off across runs. Requires an AcoustID API key (Settings).\n\n'
        'With Enable Download Verification turned off in Settings, the scheduled run is '
        'skipped. Run Now still scans, so you can check your library when you choose.\n\n'
        'Settings:\n'
        '- Fingerprint Threshold: Minimum AcoustID match confidence (0.0–1.0)\n'
        '- Title Similarity: How closely the identified title must match\n'
        '- Artist Similarity: How closely the identified artist must match\n'
        '- Batch Size: Tracks scanned between 2 s API pauses. Progress is saved every 10 tracks, '
        'so a run that gets cut off picks up close to where it stopped\n'
        '- Skip Verified: Off by default. When on, tracks already marked verified are '
        'not fingerprinted again unless the file changed since the last clean run\n'
        '- Re-download Clear Wrong Songs: Off by default. When on, a file that is clearly '
        'another song by the same artist is replaced when a scan of the whole library ends: '
        'the right song is downloaded again and the wrong file goes to the deleted-files '
        'folder, at most 25 a day. Locked and hand-tagged files, files you approved, and '
        'everything less sure wait for you\n'
        '- Clear: Fingerprint At Least / Clear: Artist At Least / Clear: Title Below: what '
        'counts as clearly another song (0.0–1.0)'
    )
    icon = 'repair-icon-acoustid'
    default_enabled = True
    default_interval_hours = 24
    default_settings = {
        'fingerprint_threshold': 0.80,
        'title_similarity': 0.70,
        'artist_similarity': 0.60,
        'batch_size': 200,
        'skip_verified': False,
        'auto_redownload_clear': False,
        'clear_min_fingerprint': 0.95,
        'clear_min_artist_similarity': 0.60,
        'clear_max_title_similarity': 0.50,
    }
    auto_fix = False  # User chooses fix action per finding
    supports_file_scope = True
    # a first pass over a big library fingerprints every file (days): it works
    # a turn at a time and lets the other jobs in, and the next turn carries on
    # from the checkpoint. A scoped run (artist, listed files) is never sliced
    resumes_by_itself = True

    def pass_left_unfinished(self, config_manager) -> bool:
        """a whole-library pass stopped part way (a turn, a restart)"""
        if not config_manager:
            return False
        return config_manager.get(f'repair.jobs.{self.job_id}.checkpoint_id', None) is not None

    def scan(self, context: JobContext) -> JobResult:
        result = JobResult()

        settings = self._get_settings(context)
        fp_threshold = settings.get('fingerprint_threshold', 0.80)
        title_threshold = settings.get('title_similarity', 0.70)
        artist_threshold = settings.get('artist_similarity', 0.60)
        batch_size = settings.get('batch_size', 200)
        skip_verified = bool(settings.get('skip_verified'))
        self._clear_rule = clear_rule_from(settings)
        verified_cutoff = None
        if skip_verified:
            verified_cutoff = self._get_cfg(context, 'verified_cutoff')

        # Get AcoustID client
        acoustid_client = context.acoustid_client
        if not acoustid_client:
            try:
                from core.acoustid_client import AcoustIDClient
                acoustid_client = AcoustIDClient()
            except Exception as e:
                logger.warning("AcoustID client not available: %s", e)
                return result

        # Is the client usable AT ALL? `verify_audio_file` probes this per file
        # and answers SKIP when it is not — which for a scan means stamping
        # every row in the library 'skip' ("checked, no claim") and reporting a
        # clean run, wiping whatever earlier scans had concluded. A disabled
        # integration, a missing key or no chromaprint is a property of the RUN,
        # not a verdict about a file, so it belongs here, once, as a refusal to
        # start.
        #
        # "Enable Download Verification" is about new downloads. It used to
        # gate this job too, so turning it off made the scan impossible, which
        # is the opposite of what someone who wants to check on their own time
        # asked for (#2042). A run started by hand scans whatever the setting
        # says. The schedule still follows it: nobody who turned verification
        # off should find their library being fingerprinted every night.
        manual = bool(getattr(context, 'manual', False))
        verifying = getattr(acoustid_client, 'enabled', True)
        if not manual and verifying is False:
            logger.info("AcoustID scheduled scan skipped: download verification is off")
            if context.report_progress:
                context.report_progress(
                    log_line='Not scanned: download verification is off in Settings. '
                             'Run this job by hand to scan anyway.',
                    log_type='info')
            return result
        probe_available = getattr(acoustid_client, 'can_fingerprint', None) if manual else None
        if not callable(probe_available):
            probe_available = getattr(acoustid_client, 'is_available', None)
        if callable(probe_available):
            try:
                available, reason = probe_available()
            except Exception as e:  # noqa: BLE001 — a broken probe is not a verdict
                available, reason = False, f'availability check failed: {e}'
            if not available:
                logger.warning("AcoustID scan not started: %s", reason)
                if context.report_progress:
                    context.report_progress(
                        log_line=f'AcoustID unavailable — nothing scanned: {reason}',
                        log_type='error')
                result.errors += 1
                return result

        # Validate that the configured API key is accepted by AcoustID before
        # scanning thousands of tracks.
        probe_test_key = getattr(acoustid_client, 'test_api_key', None)
        if callable(probe_test_key):
            try:
                valid_key, key_reason = probe_test_key()
            except Exception as e:
                logger.debug("AcoustID pre-flight key test encountered non-fatal error: %s", e)
                valid_key, key_reason = True, str(e)
            if not valid_key:
                logger.warning("AcoustID scan not started: %s", key_reason)
                if context.report_progress:
                    context.report_progress(
                        log_line=(f'AcoustID scan not started: {key_reason}'
                                  if key_reason == acoustid_account.NEEDS_LINK_MESSAGE
                                  else f'AcoustID key invalid — scan aborted: {key_reason}'),
                        log_type='error')
                result.errors += 1
                return result

        # Load all library tracks from DB with their file paths
        db_tracks = self._load_db_tracks(context)
        if not db_tracks:
            logger.info("No library tracks with file paths found")
            return result

        # an artist's (or one own library's) run is not a pass over the
        # library: it never resumes from, saves or clears the library's
        # checkpoint, and never moves the cutoff skip_verified trusts. a
        # scoped run that did lost a stopped library pass and skipped files
        # the pass never re-checked (bpm had the same bug, e6021fe10).
        from core.repair_jobs.base import whole_library_run
        whole_pass = whole_library_run(context)

        # Read checkpoint (last processed track ID) to resume from
        checkpoint_id = None
        if context.config_manager and whole_pass:
            checkpoint_id = context.config_manager.get(
                f'repair.jobs.{self.job_id}.checkpoint_id', None
            )
        if checkpoint_id is not None:
            checkpoint_id = str(checkpoint_id)

        # A pass is a walk through the whole list: it starts when there is no
        # checkpoint and ends when the list runs out. A run that resumes from a
        # checkpoint continues the same pass, so it must never move the cutoff
        # that ``skip_verified`` trusts. The cutoff is the START of the last
        # pass that finished clean: a file changed while the pass was running
        # has a newer mtime and is scanned again by the next one.
        if not whole_pass:
            pass_started_at = None
            pass_dirty = True
        elif checkpoint_id is None:
            pass_started_at = time.time()
            pass_dirty = False
            self._set_cfg(context, 'pass_started_at', pass_started_at)
        else:
            pass_started_at = self._get_cfg(context, 'pass_started_at')
            # A checkpoint with no recorded start (saved before this existed)
            # cannot be vouched for, so this pass never promotes.
            pass_dirty = bool(self._get_cfg(context, 'pass_dirty')) or pass_started_at is None

        # the list in key order, past the checkpoint when resuming. the
        # catalogue is read a page at a time as the walk reaches it (#2404)
        if hasattr(db_tracks, 'walk_after'):
            total, track_iter = db_tracks.walk_after(checkpoint_id)
        else:
            track_list = sorted(db_tracks.items(), key=lambda x: str(x[0]))
            if checkpoint_id is not None:
                track_list = [(tid, info) for tid, info in track_list if str(tid) > checkpoint_id]
            total, track_iter = len(track_list), iter(track_list)
        if checkpoint_id is not None:
            logger.info("Resuming AcoustID scan from checkpoint ID %s (%d tracks remaining)",
                        checkpoint_id, total)

        # a run that never got to say it stopped was killed (the oom killer, a
        # restart). the next one saves after every track for a while, and when
        # the killed run was already doing that, the track it was on is the one
        # that took it down: it's passed over this pass instead of killing
        # every run from now on (#2404)
        inflight = self._get_cfg(context, 'inflight') if whole_pass else None
        killed = isinstance(inflight, dict)
        skip_suspect = killed and bool(inflight.get('strict'))
        strict_left = CHECKPOINT_EVERY_TRACKS if killed else 0
        if killed:
            msg = ('The last AcoustID run was stopped before it finished (the worker was '
                   'restarted or ran out of memory). Saving progress after every track for a while.')
            logger.warning(msg)
            if context.report_progress:
                context.report_progress(log_line=msg, log_type='warning')
        if whole_pass:
            self._set_cfg(context, 'inflight', {'strict': strict_left > 0})

        if context.report_progress:
            context.report_progress(phase=f'Scanning {total} library tracks...', total=total)
        if context.update_progress:
            context.update_progress(0, total)

        hand_tagged = hand_tagged_path_keys(context.db)

        def save_progress(track_id):
            if whole_pass:
                # nothing finished yet: keep the checkpoint we resumed from
                # rather than start the pass over
                self._save_progress(context, track_id if track_id is not None else checkpoint_id,
                                    result, pass_dirty)

        try:
            batch_count = 0
            unread = 0
            # Checkpoint = the last track that FINISHED scanning. Saving the
            # about-to-start track here used to skip one unprocessed track forever
            # on stop/pause (the resume filter keeps only IDs past the checkpoint).
            last_completed_id = None
            since_save = 0
            saved_at = time.monotonic()

            def maybe_save(scanned_one):
                """save often enough that a kill loses a few tracks, not the run"""
                nonlocal since_save, saved_at, strict_left
                if scanned_one:
                    since_save += 1
                strict = strict_left > 0
                if (since_save >= CHECKPOINT_EVERY_TRACKS
                        or (strict and scanned_one)
                        or time.monotonic() - saved_at >= CHECKPOINT_EVERY_SECONDS):
                    save_progress(last_completed_id)
                    since_save, saved_at = 0, time.monotonic()
                if strict and scanned_one:
                    strict_left -= 1
                    if strict_left == 0 and whole_pass:
                        self._set_cfg(context, 'inflight', {'strict': False})

            # #2891: the worker grew to the container's limit and the kernel
            # killed it, and the app with it. near the limit the scan stops
            # at its checkpoint instead, and carries on next run
            from core.diagnostics import memory_guard
            guard = memory_guard.Guard()

            for i, (track_id, track_info) in enumerate(track_iter):
                if context.check_stop():
                    save_progress(last_completed_id)
                    return result
                if whole_pass and i and callable(turn_over := getattr(context, 'slice_over', None)) and turn_over():
                    # turn over: saved where it is, the worker gives it the next
                    # turn once the queued jobs have run
                    save_progress(last_completed_id)
                    result.end_slice()
                    return result
                if i % 10 == 0 and context.wait_if_paused():
                    save_progress(last_completed_id)
                    return result
                if i and i % MEMORY_CHECK_EVERY == 0:
                    if i % MEMORY_LOG_EVERY == 0:
                        self._log_memory(i, total)
                    why = guard.tripped()
                    if why:
                        msg = (f"AcoustID scan stopped to keep SoulSync running: {why}. "
                               f"The next run carries on from here")
                        logger.warning(msg)
                        if context.report_progress:
                            context.report_progress(log_line=msg, log_type='warning')
                        save_progress(last_completed_id)
                        return result

                # Resolve the DB path to an actual file on disk
                file_path = track_info.get('file_path', '')
                if track_info.get('lib2_file_id'):
                    # Library-v2 files carry v2 paths; the legacy resolver's
                    # music_paths/Plex heuristics do not apply to them.
                    if os.path.exists(file_path):
                        resolved = file_path
                    else:
                        from core.library2.paths import resolve_lib2_path
                        resolved = resolve_lib2_path(
                            file_path, config_manager=context.config_manager)
                else:
                    resolved = self._resolve_path(file_path, context)
                if not resolved:
                    # Not looked at, so the pass cannot count as clean (a music
                    # mount that is missing would otherwise "finish" with every
                    # file skipped).
                    pass_dirty = True
                    unread += 1
                    result.skipped += 1
                    continue
                try:
                    from core.library2.manual_skips import check_is_skipped
                    conn = context.db._get_connection()
                    try:
                        skip_acoustid = check_is_skipped(
                            conn,
                            (file_path, resolved),
                            ("acoustid",),
                            # any profile's manual "skip acoustid" covers the
                            # file, not only the admin's (review 5 R5-I-2)
                            profile_id=None,
                        )
                    finally:
                        conn.close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("manual-skip lookup failed for %s: %s", file_path, exc)
                    skip_acoustid = False
                if skip_acoustid:
                    result.skipped += 1
                    if context.report_progress:
                        context.report_progress(
                            log_line=f"Skipped (manual AcoustID override): {os.path.basename(resolved)}",
                            log_type="skip",
                        )
                    continue

                if track_info.get('metadata_locked') or is_hand_tagged_path(resolved, hand_tagged):
                    track_info['hand_tagged'] = True

                # Opt-in: a verified file that has not been touched since the last
                # clean run has nothing new to check. A file written after that
                # run started (re-download, retag, replacement) is scanned again.
                if (verified_cutoff is not None
                        and track_info.get('db_verification_status') == 'verified'
                        and not self._modified_since(
                            resolved, verified_cutoff - VERIFIED_CUTOFF_SLACK_S)):
                    result.skipped += 1
                    last_completed_id = track_id
                    maybe_save(False)
                    if context.update_progress and (i + 1) % 10 == 0:
                        context.update_progress(i + 1, total)
                    continue

                fname = os.path.basename(resolved)
                if skip_suspect:
                    # the killed run was saving after every track, so this is
                    # the one it was fingerprinting when it went down
                    skip_suspect = False
                    pass_dirty = True
                    result.skipped += 1
                    last_completed_id = track_id
                    msg = (f'Skipped {fname} this pass: the last run was stopped while '
                           f'fingerprinting it')
                    logger.warning("AcoustID scan: %s", msg)
                    if context.report_progress:
                        context.report_progress(log_line=msg, log_type='warning')
                    save_progress(last_completed_id)
                    continue

                result.scanned += 1
                batch_count += 1

                if context.report_progress:
                    context.report_progress(
                        scanned=i + 1, total=total,
                        phase=f'Fingerprinting {i + 1} / {total}',
                        log_line=f'Scanning: {fname}',
                        log_type='info'
                    )

                try:
                    status = self._scan_file(
                        resolved, track_info.get("entity_id") or track_id, track_info,
                        acoustid_client, context, result,
                        fp_threshold, title_threshold, artist_threshold
                    )
                    if status == 'abort_invalid_key':
                        logger.warning("Aborting AcoustID scan due to invalid API key")
                        save_progress(last_completed_id)
                        return result
                    if status == 'abort_needs_user_key':
                        # #2318: the rest would all fail the same way
                        logger.warning("Aborting AcoustID scan: the AcoustID account is not linked")
                        if context.report_progress:
                            context.report_progress(
                                log_line='AcoustID scan stopped: link your AcoustID account in '
                                         'Settings, Connections, AcoustID.',
                                log_type='error')
                        save_progress(last_completed_id)
                        return result
                except Exception as e:
                    logger.debug("Error scanning %s: %s", fname, e)
                    result.errors += 1

                # The track has been fully processed at this point (scan attempted,
                # result recorded), so it is safe to advance the checkpoint before
                # the batch pause — a stop during the pause must not reprocess it.
                last_completed_id = track_id
                maybe_save(True)

                # Rate limit: pause between batches to avoid hammering AcoustID API
                if batch_count >= batch_size:
                    batch_count = 0
                    save_progress(last_completed_id)
                    if context.sleep_or_stop(2):
                        return result

                if context.update_progress and (i + 1) % 10 == 0:
                    context.update_progress(i + 1, total)

            # Reached the end of the list: promote the pass to the clean cutoff
            # when nothing in it errored or went unread, then clear the checkpoint.
            # A pass that does not promote is counted and reported, since the only
            # visible effect would be a library that never gets skipped.
            if not whole_pass:
                pass
            elif pass_started_at is not None and not pass_dirty and result.errors == 0:
                self._set_cfg(context, 'verified_cutoff', pass_started_at)
                self._set_cfg(context, 'dirty_passes', 0)
            elif skip_verified:
                # only warn people who turned the setting on. with it off an
                # unresolved path or one rate limit would warn every run about a
                # setting they never touched
                dirty_passes = int(self._get_cfg(context, 'dirty_passes') or 0) + 1
                self._set_cfg(context, 'dirty_passes', dirty_passes)
                msg = (f"AcoustID pass did not finish clean ({result.errors} errors and "
                       f"{unread} unreadable files in this run, earlier runs of the pass may "
                       f"have had more); {dirty_passes} in a row, skip_verified cutoff not moved")
                logger.warning(msg)
                if context.report_progress:
                    context.report_progress(log_line=msg, log_type='warning')
            if whole_pass:
                self._save_checkpoint_id(context, None)

            if context.update_progress:
                context.update_progress(total, total)

            logger.info("AcoustID scan: %d scanned, %d skipped, %d mismatches, %d errors",
                         result.scanned, result.skipped, result.findings_created, result.errors)
            return result
        finally:
            # it got to say it stopped, so the next run is an ordinary one.
            # only a kill skips this
            if whole_pass:
                self._set_cfg(context, 'inflight', None)

    def _scan_file(self, fpath, track_id, expected, acoustid_client, context, result,
                   fp_threshold, title_threshold, artist_threshold):
        """Fingerprint a single file and check for mismatches."""
        fname = os.path.basename(fpath)

        # ONE verification path. Everything from "is AcoustID usable" through
        # the lookup, the confidence floor, the MusicBrainz enrichment of
        # title-less recordings, the lazy alias resolution and the final
        # decision lives in `AcoustIDVerification.verify_audio_file` — the same
        # call the download makes. The scan used to repeat all five steps
        # around a shared decision core, which is precisely where the two drifted
        # apart: the scan never enriched its recordings, and read its expected
        # values from somewhere else. What stays here is what the scan alone
        # has to answer: which files to look at, and what to do with a verdict.
        #
        # The expected artist is the one input the scan must supply itself, so
        # it is resolved before the call rather than after it.
        expected_artist = self._expected_artist(fpath, expected, fname)

        # A human decision is checked BEFORE fingerprinting — the answer cannot
        # change and the API call would be spent for nothing.
        if expected.get('hand_tagged'):
            # hand-tagged: the user typed this release (a live set, a
            # bootleg). it will never fingerprint as the studio cut, and
            # retag/redownload/delete would undo what they asked for. same
            # standing as a human-verified file
            if context.report_progress:
                context.report_progress(
                    log_line=f'Skipped (hand-tagged): {fname}', log_type='skip')
            return

        file_verif_status = None
        try:
            from core.tag_writer import read_file_tags as _rft
            file_verif_status = (_rft(fpath) or {}).get('verification_status')
        except Exception:  # noqa: S110 — verification tag is optional context; None is fine
            pass
        # The tag and the catalogue column are two records of ONE fact, and the
        # tag is the losable one: an import write that did not stick, a copy, a
        # retag. Reading the standing from the tag alone while WRITING to the
        # column is what let a scan demote a verified file to 'unverified' — it
        # saw an untagged file and applied the rule for one. Either record
        # saying so is the file standing verified.
        verif_status = file_verif_status or expected.get('db_verification_status')
        if verif_status == 'human_verified':
            # The user explicitly confirmed this file via the review queue —
            # never second-guess a human decision.
            if context.report_progress:
                context.report_progress(
                    log_line=f'Skipped (human-verified): {fname}', log_type='skip')
            return

        probe: Dict[str, Any] = {}
        try:
            from core.acoustid_verification import (
                AcoustIDVerification, VerificationResult,
            )

            verifier = AcoustIDVerification()
            if acoustid_client is not None:
                verifier.acoustid_client = acoustid_client
            verdict, message = verifier.verify_audio_file(
                fpath, expected['title'], expected_artist, probe,
                min_score=fp_threshold,
                # the one kept from the import, never the library's (#3039)
                expected_duration_s=expected.get('source_duration_s'),
                source_length_s=lambda runs: _length_at_the_sources(context, expected, runs),
                # a run started by hand scans with verification off (#2042)
                require_enabled=not bool(getattr(context, 'manual', False)),
            )
        except Exception as e:
            logger.debug("Fingerprint failed for %s: %s", fname, e)
            result.errors += 1
            if context.report_progress:
                context.report_progress(log_line=f'Error: {fname} — {e}', log_type='error')
            return

        if verdict == VerificationResult.ERROR:
            # Broken, not answered. Leave the column alone so the run does not
            # paint an unchecked library as checked.
            if context.report_progress:
                context.report_progress(
                    log_line=f'Error: {fname} — {message}', log_type='error')
            result.errors += 1
            if probe.get('_acoustid_invalid_key'):
                return 'abort_invalid_key'
            if probe.get('_acoustid_needs_user_key'):
                return 'abort_needs_user_key'
            return

        outcome = probe.get('_acoustid_decision')
        recordings = probe.get('_acoustid_recordings') or []
        best_score = probe.get('_acoustid_best_score') or 0.0
        if outcome is None:
            # The verifier never reached a judgement — no match, or a
            # fingerprint too weak to trust. An inconclusive check is still a
            # check, and recording nothing is what left files reading "Not
            # scanned" after a completed run. 'skip' is the schema's word for
            # "checked, no claim"; it never touches the file's verification
            # standing, so nothing gets demoted for being obscure.
            if context.report_progress:
                context.report_progress(log_line=f'No match: {fname}', log_type='skip')
            self._persist_inconclusive(
                context, track_id, fpath, expected,
                # still nothing on a song approved by its id: the reason it
                # was approved stays on it (#2963)
                None if verif_status == 'id_matched' else message)
            return
        if not any(r.get('title') for r in recordings):
            self._persist_inconclusive(
                context, track_id, fpath, expected,
                'the matched AcoustID recording has no title to compare against')
            return

        # Fingerprint-collision guard: when the match's length is wildly
        # different from the file, the fingerprint hit is a hash collision (the
        # 17-min mashup → 5-min track case), not a real match — skip BEFORE any
        # title/artist/version analysis so it can't surface as a false finding.
        #
        # Judged across ALL top-scoring recordings, not just `recordings[0]`.
        # One AcoustID result carries many recordings sharing its score, in
        # MusicBrainz order — so [0] is an arbitrary pick among equals (the same
        # root cause as #1132). If [0] happened to be a 12-minute live version
        # linked to the same entry, a perfectly ordinary track was skipped with
        # no verification at all. It is only a collision when NO plausible
        # candidate has a compatible length.
        try:
            file_duration_s = (expected.get('duration_ms') or 0) / 1000.0
        except Exception:
            file_duration_s = 0.0
        _judge = top_scored_recordings(recordings)
        if fingerprint_length_contradicts(recordings, file_duration_s):
            if context.report_progress:
                context.report_progress(
                    log_line=(f'Skipped (duration mismatch suggests fingerprint '
                              f'collision): {fname}'),
                    log_type='skip')
            return

        # What the download verified, the scan may not overturn for free.
        # Both paths share this decision core, so a flip can only come from
        # their inputs — and they read the expected title/artist from
        # different places (provider payload vs catalogue row), which for
        # cross-script metadata are different strings for the same thing.
        # Recording MBIDs are not: the same audio fingerprints to the same set
        # every time. So if this file still identifies as the recording it
        # identified when it was verified, the scan has learned nothing new
        # and has no standing to call it a wrong download. A fingerprint that
        # lands on a genuinely different recording IS new information and
        # still fails below. So does one that the length speaks against: a
        # length is no string that reads another way, and the import may have
        # let the file in before it asked for it.
        # Either record of the verdict will do. The tag is the one the import
        # writes onto the file; the catalogue column is the one that survives a
        # later retag or a copy that dropped the tag. They say the same thing,
        # and requiring both would make the contract depend on which of the two
        # a given file still happens to carry.
        _stands_verified = verif_status == 'verified'
        import_mbids = expected.get('import_recording_mbids') or frozenset()
        current_mbids = {
            str(m) for m in (probe.get('_acoustid_recording_mbids') or []) if m
        } or {
            str(r.get('mbid')) for r in recordings if r.get('mbid')
        }
        same_recording_as_import = bool(import_mbids and (import_mbids & current_mbids))
        if outcome.decision == Decision.FAIL and _stands_verified and not outcome.by_length:
            if same_recording_as_import:
                if context.report_progress:
                    context.report_progress(
                        log_line=(f'OK (same recording as at import): {fname}'),
                        log_type='ok')
                self._persist_inconclusive(
                    context, track_id, fpath, expected,
                    'the fingerprint still identifies the recording this file '
                    'was verified against at import')
                return

        # Persist the scan outcome so it feeds the same review pipeline as
        # import-time verification: PASS backfills 'verified' on untagged or
        # previously-unverified files, and on ones approved by their id while
        # AcoustID didn't know the song (#2963); SKIP (ambiguous / cross-script / no
        # hard confirmation) marks untagged files 'unverified' so they surface
        # in the Downloads-page review queue. force_imported is never blessed
        # here (normalize() strips version words, so an instrumental can PASS
        # the title check) and 'verified' is never downgraded by a SKIP (the
        # import-time check ran with richer candidate metadata). FAIL keeps
        # the finding flow below.
        # Judged on `verif_status` — the standing across BOTH records — while
        # `new_status` still starts from it so a file whose tag went missing
        # gets it written back rather than replaced with the scan's guess.
        new_status = verif_status
        if outcome.decision == Decision.PASS and verif_status in (None, '', 'unverified', 'id_matched'):
            new_status = 'verified'
        elif outcome.decision == Decision.SKIP and not verif_status:
            new_status = 'unverified'
        elif (outcome.decision == Decision.SKIP and verif_status == 'unverified'
                and same_recording_as_import
                and expected.get('import_acoustid_result') == 'pass'):
            # Healing, for the files an earlier build of this scanner demoted.
            # It read the standing from the file TAG and wrote to the catalogue
            # COLUMN, so a file whose tag had gone missing was recorded
            # 'unverified' however the import had judged it — and nothing since
            # gives it back, because a SKIP is by design not allowed to move the
            # standing. The one thing that settles it is identity: the
            # fingerprint still lands on the recording the import checked this
            # file against, and the import PASSED it. That is the same evidence
            # the FAIL guard above trusts. An import SKIP stores its recordings
            # too and is how a file gets 'unverified' in the first place: the
            # same inconclusive answer again confirms nothing, so the file
            # stays in Review (#2886). A file imported before the verdict was
            # stored doesn't heal: it's left for a person to look at.
            new_status = 'verified'
        # The fingerprint's own verdict is recorded even when the overall
        # verification standing does not move. Those are different questions —
        # "does this file stand verified" vs "what did the fingerprint check
        # conclude" — and the library's Check column renders the second one.
        # Writing only the first is why a fully scanned library still read
        # "Not scanned": the scan agreed with an already-'verified' file, so
        # nothing at all was written about the check it had just performed.
        self._persist_status(
            context, track_id, fpath,
            (expected.get('file_path') or '').strip() or None,
            new_status, write_tag=(bool(new_status) and new_status != file_verif_status),
            expected=expected, acoustid_status=outcome.decision.value,
            # Without this the row keeps whatever reason was written last —
            # which for a downloaded file is the IMPORT's message. The Check
            # column then renders "Skipped" with a tooltip reading "Audio
            # verified: ... artist 100%", two runs disagreeing in one row.
            acoustid_message=outcome.reason)

        if outcome.decision != Decision.FAIL:
            if context.report_progress:
                context.report_progress(
                    log_line=f'OK ({outcome.decision.value}): {fname} — {outcome.reason}',
                    log_type='ok',
                )
            return

        # #1132: the finding asserts "X is actually Y". Y comes from the
        # recording that best resembles the EXPECTED title — but this code only
        # runs when the expected title is already believed wrong, so that
        # ranking is against noise. When the fingerprint's top-scoring
        # recordings name different songs (an AcoustID entry with several linked
        # recordings, all tied on score), there is no defensible Y and the
        # reported one is effectively arbitrary: a file of "You're the
        # Inspiration" got reported as "Saturday in the Park".
        #
        # The DETECTION stands either way — it only asks whether ANY candidate
        # matched, which ties don't affect. What gets withheld is the single
        # "is actually Y" claim, replaced by the candidate list.
        _ambiguous = fingerprint_is_ambiguous(recordings)

        title_sim = outcome.title_sim
        artist_sim = outcome.artist_sim
        matched_title = outcome.matched_title or '?'
        matched_artist = outcome.matched_artist or '?'

        # Distinct candidate labels for the ambiguous copy — drawn from the
        # TIED TOP scores only (the set the ambiguity verdict was made on).
        # Listing every recording would pad the message with lower-scored
        # links that were never really in contention.
        _cand_labels = []
        _cand_detail = []
        for _r in sorted(_judge, key=lambda r: r.get('score') or 0, reverse=True):
            _lbl = f'"{_r.get("title") or "?"}" by {_r.get("artist") or "?"}'
            if _lbl not in _cand_labels:
                _cand_labels.append(_lbl)
                # structured twin of the label, so the fix dialog's pick-one flow
                # never has to parse a display string back apart
                _cand_detail.append({'title': _r.get('title') or '',
                                     'artist': _r.get('artist') or ''})

        # Mismatch (FAIL) — create finding.
        if context.report_progress:
            context.report_progress(
                log_line=(
                    f'Mismatch: {fname} — expected "{expected["title"]}", '
                    f'fingerprint matches {len(_cand_labels)} different recordings'
                    if _ambiguous else
                    f'Mismatch: {fname} — expected "{expected["title"]}", got "{matched_title}"'
                ),
                log_type='error'
            )
        if context.create_finding:
            _is_force = verif_status == 'force_imported'
            severity = 'info' if _is_force else ('warning' if best_score >= 0.90 else 'info')
            if _ambiguous:
                _title = (
                    f'Force-imported (fallback): "{expected["title"]}" does not match this audio'
                    if _is_force else
                    f'Wrong download: "{expected["title"]}" does not match this audio'
                )
            else:
                _title = (
                    f'Force-imported (fallback): "{expected["title"]}" is actually "{matched_title}"'
                    if _is_force else
                    f'Wrong download: "{expected["title"]}" is actually "{matched_title}"'
                )
            finding_details = {
                'expected_title': expected['title'],
                'expected_artist': expected_artist,
                'acoustid_title': matched_title,
                'acoustid_artist': matched_artist,
                'fingerprint_score': round(best_score, 3),
                'title_similarity': round(title_sim, 3),
                'artist_similarity': round(artist_sim, 3),
                'album_thumb_url': expected.get('album_thumb_url'),
                'artist_thumb_url': expected.get('artist_thumb_url'),
                'artist_id': expected.get('artist_id'),
                'album_title': expected.get('album_title', ''),
                'track_number': expected.get('track_number'),
                'force_imported': verif_status == 'force_imported',
                # #1132: True when the fingerprint's top recordings name
                # different songs, so `acoustid_title`/`acoustid_artist`
                # are one arbitrary pick among equals. Anything that would
                # RETAG from this finding must refuse when this is set.
                'ambiguous': _ambiguous,
                'candidates': _cand_labels[:10],
                'candidates_detail': _cand_detail[:10],
                # clearly another song by the same artist: marked whether or
                # not the automatic re-download is on, so it can be judged
                # before anyone turns it on
                'clear_case': is_clear_case(
                    getattr(self, '_clear_rule', None) or clear_rule_from({}),
                    fingerprint=best_score, title_sim=title_sim, artist_sim=artist_sim,
                    ambiguous=_ambiguous, force_imported=verif_status == 'force_imported',
                    expected_title=expected.get('title') or '', heard_title=matched_title,
                    expected_artist=expected_artist or '', heard_artist=matched_artist or ''),
            }
            subject = expected.get('lib2_subject')
            if subject:
                from core.library2.maintenance_subjects import subject_details
                finding_details.update(subject_details(subject))
            inserted = context.create_finding(
                job_id=self.job_id,
                finding_type='acoustid_mismatch',
                severity=severity,
                entity_type='track',
                entity_id=str(track_id),
                file_path=fpath,
                title=_title,
                description=(
                    (
                        f'Expected "{expected["title"]}" by {expected_artist}, but the audio '
                        f'fingerprint matches none of them. It maps equally well to '
                        f'{len(_cand_labels)} different recordings, so SoulSync cannot say '
                        f'which one this is: {"; ".join(_cand_labels[:5])}'
                        f' (fingerprint: {best_score:.0%})'
                    ) if _ambiguous else
                    f'Expected "{expected["title"]}" by {expected_artist}, '
                    f'but audio fingerprint matches "{matched_title}" by {matched_artist} '
                    f'(fingerprint: {best_score:.0%}, title match: {title_sim:.0%}, '
                    f'artist match: {artist_sim:.0%})'
                ),
                details=finding_details
            )
            if inserted:
                result.findings_created += 1
            else:
                result.findings_skipped_dedup += 1

    def _expected_artist(self, fpath, expected, fname):
        """Which artist value the scan compares against, in priority order:

        1. the catalogue's per-track artist — manually curated or scanner
           populated, so it wins when it is there;
        2. the file's ARTIST tag — ground truth for what is on disk, and the
           rescue for compilation rows whose per-track artist is NULL because
           they predate that column;
        3. the album artist, for files with neither.

        This is the one input the download gets from its provider payload and
        the scan has to derive, which is why it lives here and not in the
        shared verifier.
        """
        track_artist = (expected.get('track_artist') or '').strip()
        if track_artist:
            return track_artist
        file_artist = None
        try:
            from core.tag_writer import read_file_tags
            file_artist = ((read_file_tags(fpath) or {}).get('artist') or '').strip() or None
        except Exception as e:  # noqa: BLE001
            logger.debug("file-tag artist read failed for %s: %s", fname, e)
        return (file_artist
                or (expected.get('album_artist') or '').strip()
                or expected['artist'])

    def _persist_inconclusive(self, context, track_id, fpath, expected, reason):
        """Record "checked, no claim" — the verdict, plus why, and nothing else."""
        self._persist_status(
            context, track_id, fpath,
            (expected.get('file_path') or '').strip() or None,
            None, write_tag=False, expected=expected,
            acoustid_status='skip', acoustid_message=reason,
        )

    def _persist_status(
        self, context, track_id, fpath, db_path, status, write_tag, expected=None,
        acoustid_status=None, acoustid_message=None,
    ):
        """Record what the scan concluded, in both places it belongs.

        ``status`` is the file's overall verification standing and may be
        unchanged (or absent — a FAIL on an untagged file moves nothing).
        ``acoustid_status`` is the fingerprint verdict itself
        (``pass``/``skip``/``fail``), which the library's Check column reads
        and which a scan always produces. Either one alone is enough reason to
        write; only ``status`` reaches the tag and the history projection,
        because those have no notion of a separate fingerprint verdict.
        """
        if not status and not acoustid_status:
            return
        if status and write_tag:
            try:
                from core.tag_writer import write_verification_status

                write_verification_status(fpath, status)
            except Exception as exc:  # noqa: BLE001
                logger.debug("verification tag write failed for %s: %s", fpath, exc)
        file_id = int((expected or {}).get("lib2_file_id") or 0)
        conn = context.db._get_connection()
        try:
            # the history projection first: it finds the row with a filename
            # LIKE that reads the whole library_history table (10 s on a big
            # library), and once the lib2 row is written that read held the
            # write lock. Its own reads come before its writes
            if status:
                self._project_status_to_history(
                    conn, fpath, db_path, status, expected or {})
            if file_id:
                assignments, params = [], []
                if status:
                    assignments.append("verification_status=?")
                    params.append(status)
                if acoustid_status:
                    assignments.append("acoustid_status=?")
                    params.append(acoustid_status)
                if acoustid_message:
                    # The badge's tooltip reads this; "Skipped" with no reason
                    # is only marginally better than "Not scanned".
                    assignments.append(
                        "pipeline_result_json=json_set("
                        "COALESCE(NULLIF(pipeline_result_json,''),'{}'),"
                        "'$.acoustid_message', ?)")
                    params.append(acoustid_message)
                conn.execute(
                    f"UPDATE lib2_track_files SET {', '.join(assignments)}, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (*params, file_id),
                )
            conn.commit()
        finally:
            conn.close()
        if not file_id:
            return
        if context.report_change:
            context.report_change(
                finding_type="acoustid_verification",
                action="verification_status_updated",
                entity_type="track",
                entity_id=track_id,
                file_path=db_path or fpath,
                details={
                    **subject_details((expected or {}).get("lib2_subject") or {}),
                    "verification_status": status,
                    "acoustid_status": acoustid_status,
                },
            )

    def _project_status_to_history(self, conn, fpath, db_path, status, expected):
        """Carry the verdict into the file's ``library_history`` row (#934).

        The Unverified review queue on the Downloads page is still read from
        ``library_history`` (``get_library_history_unverified``), so without this
        a scan verdict never reaches the user: a newly flagged file never shows
        up for review, and a file the scan just verified stays stuck
        'unverified' — which is #934's symptom exactly. Goes when that queue
        reads lib2 (docs §32.3.1 stage 3).

        The stored path is frozen at import time while the file has since moved,
        so an exact-path match alone misses the row — then the status lands
        nowhere and every scan inserts another duplicate. Match exact path
        first, then filename guarded by title, and heal the row's path so later
        scans match cleanly.
        """
        try:
            from core.downloads.history_match import (
                like_filename_filter, pick_history_row,
            )

            cur = conn.cursor()
            current = fpath or db_path
            basename = os.path.basename(current) if current else ''
            clauses, params = [], []
            for path in {p for p in (fpath, db_path) if p}:
                clauses.append("file_path = ?")
                params.append(path)
            if basename:
                clauses.append("file_path LIKE ? ESCAPE '\\'")
                params.append(like_filename_filter(basename))
            row_id = None
            if clauses:
                cur.execute(
                    "SELECT id, file_path, title, download_source FROM library_history "
                    "WHERE " + " OR ".join(clauses), params)
                row_id = pick_history_row(
                    cur.fetchall(), current_paths=(fpath, db_path),
                    basename=basename, title=expected.get('title') or '')
            if row_id is not None:
                cur.execute(
                    "UPDATE library_history SET verification_status = ?, file_path = ? "
                    "WHERE id = ?", (status, current, row_id))
                # Drop the synthetic scan-created duplicates for this exact file
                # (the #934 leftovers). Exact path → collision-free; never
                # touches a real download row.
                cur.execute(
                    "DELETE FROM library_history WHERE id != ? "
                    "AND download_source = 'acoustid_scan' AND file_path = ?",
                    (row_id, current))
            elif status == 'unverified':
                # A file SoulSync never downloaded has no history row at all.
                # Insert one so EVERY scan-flagged file lands in the review
                # queue, not only past downloads; re-scans then match it by path.
                cur.execute(
                    """INSERT INTO library_history
                       (event_type, title, artist_name, album_name, file_path,
                        thumb_url, download_source, verification_status)
                       VALUES ('download', ?, ?, ?, ?, ?, 'acoustid_scan', ?)""",
                    (expected.get('title') or os.path.basename(fpath or ''),
                     expected.get('artist') or None,
                     expected.get('album_title') or None,
                     db_path or fpath,
                     expected.get('album_thumb_url') or None,
                     status))
        except Exception as exc:  # noqa: BLE001
            # The native status write must never be lost to the projection —
            # a v2-only install may have no library_history table at all.
            logger.debug("history projection failed for %s: %s", fpath, exc)

    def _load_db_tracks(self, context: JobContext):
        """every file the scan walks, keyed and sorted, read a page at a time.

        every file of a track, as 3.6.1 fingerprinted every file row: a wrong
        download in a second copy (another library's, a kept format twin) is
        a finding too. a lossy copy soulsync made from one of these files is
        that file's audio, so it is skipped."""
        try:
            return _PagedTracks(context, _track_plan(context))
        except Exception as exc:  # noqa: BLE001
            logger.error("Native AcoustID subject enumeration failed: %s", exc)
            return {}

    def _resolve_path(self, file_path, context):
        """Resolve a DB file path to an actual file on disk."""
        if not file_path:
            return None
        if os.path.exists(file_path):
            return file_path
        # Use the shared library-path resolver — picks up
        # library.music_paths and Plex library locations too.
        from core.library.path_resolver import resolve_library_file_path
        return resolve_library_file_path(
            file_path,
            transfer_folder=context.transfer_folder,
            config_manager=context.config_manager,
        )

    def _save_checkpoint_id(self, context: JobContext, track_id):
        """Save or clear the scan checkpoint by track ID."""
        if context.config_manager:
            context.config_manager.set(
                f'repair.jobs.{self.job_id}.checkpoint_id', track_id
            )

    def _get_cfg(self, context: JobContext, name: str):
        if not context.config_manager:
            return None
        return context.config_manager.get(f'repair.jobs.{self.job_id}.{name}', None)

    def _set_cfg(self, context: JobContext, name: str, value) -> None:
        if context.config_manager:
            context.config_manager.set(f'repair.jobs.{self.job_id}.{name}', value)

    @staticmethod
    def _log_memory(done: int, total: int) -> None:
        """#2891's debug option: while memory tracking is on
        (/api/debug/memory/start), every MEMORY_LOG_EVERY tracks log the
        process and container memory and where it grew"""
        try:
            from core.diagnostics import memory_guard, memory_tracker
            if not memory_tracker.is_tracking():
                return
            top = memory_tracker.report(top=8).get("top_growth") or []
            sites = "; ".join(f"{s['location']} +{s['size_diff_mb']} MB" for s in top)
            logger.info("AcoustID scan memory at %d/%d: %s. grew most at: %s",
                        done, total, memory_guard.describe(), sites or "nothing traced")
        except Exception as exc:  # noqa: BLE001 - a debug line never stops the scan
            logger.debug("AcoustID memory log failed: %s", exc)

    def _save_progress(self, context: JobContext, track_id, result, pass_dirty: bool) -> None:
        """Save the checkpoint together with whether the pass has gone dirty,
        so a resumed run still knows about errors from the run before it."""
        self._set_cfg(context, 'pass_dirty', bool(pass_dirty or result.errors))
        self._save_checkpoint_id(context, track_id)

    @staticmethod
    def _modified_since(path: str, epoch: float) -> bool:
        """True when the file's mtime or ctime is after ``epoch``, or it
        cannot be stat'ed (so it gets scanned rather than silently skipped)."""
        try:
            st = os.stat(path)
        except OSError:
            return True
        return max(st.st_mtime, st.st_ctime) > epoch

    def _get_settings(self, context: JobContext) -> dict:
        if not context.config_manager:
            return self.default_settings.copy()
        cfg = context.config_manager.get(f'repair.jobs.{self.job_id}.settings', {})
        merged = self.default_settings.copy()
        merged.update(cfg)
        return merged

    def estimate_scope(self, context: JobContext) -> int:
        try:
            from core.repair_jobs.base import get_scope_file_paths
            if get_scope_file_paths(context) is None:
                # the light read, never every subject in the library at once
                return sum(len(ids) for _key, ids in _track_plan(context))
            return len({
                int(subject["file_id"])
                for subject in scoped_file_subjects(context, active_file_subjects(context.db, context.config_manager))
                if not subject.get("derived_from_file_id")
            })
        except Exception:
            return 0

