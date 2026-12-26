"""Robust completed-download file finder.

Walks a download directory (and optional transfer directory) to find
the local file matching an API-reported remote filename. Handles:

- Arbitrary subdirectory layouts (slskd flat / username-prefixed /
  remote-tree-preserved). Pre-extract callers in the Soulseek
  album-bundle path tried three hard-coded candidate paths and
  silently failed on layouts that didn't match — see issue #715
  (Billy Ocean album task fails after slskd finishes downloading
  release). The per-track flow already used a recursive walk and
  worked; the bundle path didn't, so users on common slskd configs
  with username-prefixed downloads saw bundles time out 22 minutes
  after slskd reported every transfer Completed.
- slskd dedup suffix ``_<10-or-more-digit-timestamp>`` appended when
  a file with the same basename already exists.
- YouTube / Tidal encoded filename format ``id||title`` — the
  ``||`` half is the human title and used for matching.
- Multiple files sharing a basename — disambiguates by counting
  how many remote-path directory components appear in the local
  path.

This was lifted verbatim from ``web_server._find_completed_file_robust``
so both the per-track download poll AND the Soulseek album-bundle
poll go through one finder. Pre-extract the bundle path probed
three hard-coded candidates only, which is why bundle downloads
on slskd setups with username-prefixed download dirs silently
timed out (#715).
"""

from __future__ import annotations

from utils.logging_config import get_logger
import os
import re
import time
from difflib import SequenceMatcher
from typing import Optional, Tuple

from unidecode import unidecode

logger = get_logger("downloads.file_finder")


AUDIO_EXTENSIONS = frozenset({
    '.mp3', '.flac', '.m4a', '.aac', '.ogg', '.opus', '.wav', '.wma',
    '.alac', '.aiff', '.aif', '.dsf', '.dff', '.ape',
})

# slskd appends a 10+ digit timestamp suffix when a file with the
# same basename already exists. Match-strip those so we still
# resolve the transfer.
_SLSKD_DEDUP_SUFFIX = re.compile(r'_\d{10,}$')

# AcoustID-quarantined files live under this dirname and must be
# skipped — they are known-wrong matches the verifier rejected.
_QUARANTINE_DIRNAME = 'ss_quarantine'

# Confidence floor for accepting a fuzzy basename match. Anything
# below this is treated as "no match" so we don't drag in unrelated
# files.
_FUZZY_THRESHOLD = 0.85
_DEFAULT_LIBRARY_SEARCH_SECONDS = 60.0


def library_search_seconds() -> Optional[float]:
    """how long one search of the music library folder may walk
    (``downloads.library_file_search_seconds``, 0 = no limit)"""
    try:
        from core.settings import config_manager
        value = float(config_manager.get('downloads.library_file_search_seconds',
                                         _DEFAULT_LIBRARY_SEARCH_SECONDS))
    except Exception:  # noqa: BLE001 - garbage config falls back to the default
        return _DEFAULT_LIBRARY_SEARCH_SECONDS
    return value if value > 0 else None


def _is_audio_candidate(path: str) -> bool:
    return os.path.splitext(str(path or ''))[1].lower() in AUDIO_EXTENSIONS


def _normalize_for_finding(text: str) -> str:
    """Match-engine-style normalisation for fuzzy filename comparison.

    Lowercases, transliterates unicode, drops bracketed content
    ("(Remastered 2016)", "[FLAC]"), strips punctuation, collapses
    whitespace. Mirrors ``matching_engine.py``'s text normaliser so
    finder + matcher agree on equivalence.
    """
    if not text:
        return ""
    text = unidecode(text).lower()
    text = re.sub(r'[._/]', ' ', text)
    # Strip ONLY balanced bracket pairs (tags like "[FLAC]", "(Remastered 2016)").
    # The old combined pattern r'[\[\(].*?[\]\)]' allowed MISMATCHED delimiters, so a
    # lone unbalanced '[' — slskd reports "[34 - You & Me (Flume Remix)" but saves the
    # file as "34 - You & Me (Flume Remix)" — matched from that '[' all the way to the
    # next ')', eating the entire title and collapsing the search target to "flac". The
    # file then scored 0.40 against the real on-disk name and was reported "not found"
    # despite sitting right there. Per-delimiter pairs can't over-consume; a stray
    # unbalanced bracket simply survives to the alphanumeric strip below.
    text = re.sub(r'\[[^\]]*\]', '', text)
    text = re.sub(r'\([^)]*\)', '', text)
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    return ' '.join(text.split()).strip()


def _encoded_display_name(api_filename: str) -> Optional[str]:
    """The display name out of an ``id||...||name`` dispatch key, else None.

    These are NOT filesystem paths. A source encodes what its worker needs to
    start the download, and the finder only wants the human-readable tail so it
    can match the file that landed on disk.

    Most sources encode two parts, ``id||name``. SoundCloud encodes THREE,
    ``id||url||name``, because its worker needs the permalink to download at all
    (core/soundcloud_client.py splits with maxsplit=2). Reading everything after
    the FIRST separator therefore made the search target
    ``https://soundcloud.com/...||SSIO - Alles oder Nix``, and nothing on disk is
    called that - so the file was never found, never imported and never tagged.
    The download looked finished and the file just sat in the completed folder
    (#1239).

    The three-part shape is recognised by its url rather than by counting, so a
    title that happens to contain ``||`` keeps reading exactly as it did before.
    """
    if not api_filename or '||' not in api_filename:
        return None
    parts = api_filename.split('||')
    if len(parts) > 2 and parts[1].startswith(('http://', 'https://')):
        return parts[-1]
    return api_filename.split('||', 1)[1]


def _extract_basename(api_filename: str) -> str:
    """Cross-platform rightmost-separator split for a real remote PATH.

    A YouTube/Tidal/Qobuz ``id||title`` encoded filename is handled by
    returning the title VERBATIM: the title is not a filesystem path, so a '/'
    in it (e.g. the Sawano track ``YouSeeBIGGIRL/T:T``) is part of the name and
    must NOT be split on (issue #835)."""
    if not api_filename:
        return ""
    encoded = _encoded_display_name(api_filename)
    if encoded is not None:
        return encoded
    last_slash = max(api_filename.rfind('/'), api_filename.rfind('\\'))
    return api_filename[last_slash + 1:] if last_slash != -1 else api_filename


def _api_dir_parts(api_filename: str) -> list[str]:
    """Lowercased remote-path directory components, sans the
    filename itself. Used to disambiguate when several local files
    share the same basename — the one whose path mirrors the
    remote folder structure wins."""
    if not api_filename:
        return []
    normalized = api_filename.replace('\\', '/')
    return [p.lower() for p in normalized.split('/')[:-1] if p]


def _path_matches_api_dirs(file_path: str, api_dirs: list[str]) -> bool:
    """``True`` iff every remote directory component appears as a
    path part of the local file. Cheap "is this file on a sibling
    tree" check."""
    if not api_dirs:
        return False
    path_parts = set(p.lower() for p in file_path.replace('\\', '/').split('/'))
    return all(d in path_parts for d in api_dirs)


# a different performance of the song, not a label on the same one: a
# "(Remastered 2016)" or "[FLAC]" on one name and not the other is still the
# same file, a "(Live)" is not
_PERFORMANCE_WORDS = ("live", "remix", "acoustic", "instrumental", "demo", "karaoke")


def _track_marks(name: str) -> Tuple[tuple, frozenset]:
    """what tells one track's file from another's when the names are close:
    its numbers (outside brackets: a "(2016 Remaster)" is not a position) and
    the performance words anywhere in it."""
    stem = os.path.splitext(unidecode(str(name or "")).lower())[0]
    stem = _SLSKD_DEDUP_SUFFIX.sub('', stem)
    words = frozenset(w for w in re.findall(r'[a-z]+', stem) if w in _PERFORMANCE_WORDS)
    bare = re.sub(r'\[[^\]]*\]|\([^)]*\)', ' ', stem)
    numbers = tuple(int(n) for n in re.findall(r'\d+', bare))
    return numbers, words


def _same_track_marks(first: str, second: str) -> bool:
    """False when the two names are provably two tracks: both carry numbers
    and they differ, or one is a live/remix/... and the other is not. a name
    with no number at all against one with (a client that adds "01 - ")
    proves nothing and passes."""
    (n1, w1), (n2, w2) = _track_marks(first), _track_marks(second)
    if n1 and n2 and n1 != n2:
        return False
    return w1 == w2


_locked_folders_said: set = set()


def _note_locked_folder(error: OSError) -> None:
    """os.walk skips a folder it may not open without a word, and the file in
    it was only ever "not found" (#3058). said once per folder."""
    folder = getattr(error, "filename", None) or ""
    if not isinstance(error, PermissionError) or folder in _locked_folders_said:
        return
    if len(_locked_folders_said) > 500:
        _locked_folders_said.clear()
    _locked_folders_said.add(folder)
    logger.warning("SoulSync isn't allowed to open %s, so a download in it can't be found", folder)


def why_not_found(download_dir: str) -> str:
    """what to tell someone whose finished download isn't in the download
    folder: the folder is missing, one in it can't be opened, or the client
    saves somewhere else."""
    if not os.path.isdir(download_dir):
        return f"the download folder ({download_dir}) doesn't exist"
    locked: list[str] = []

    def _locked(error: OSError) -> None:
        if isinstance(error, PermissionError):
            locked.append(str(getattr(error, "filename", "") or download_dir))

    # an album folder, or a user's folder with album folders in it
    for root, dirs, _files in os.walk(download_dir, onerror=_locked):
        if locked:
            return (f"it finished, but SoulSync isn't allowed to open {locked[0]}. "
                    "Run slskd and SoulSync as the same user (the same PUID and PGID in Docker)")
        if os.path.relpath(root, download_dir).count(os.sep) >= 1:
            dirs[:] = []
    if locked:
        return (f"it finished, but SoulSync isn't allowed to open {locked[0]}. "
                "Run slskd and SoulSync as the same user (the same PUID and PGID in Docker)")
    return (f"it finished, but the file isn't in SoulSync's download folder ({download_dir}). "
            "slskd has to save into that same folder")


def _search_in_directory(
    search_dir: str,
    location_name: str,
    target_basename: str,
    normalized_target: str,
    api_dirs: list[str],
    budget_s: Optional[float] = None,
    clock=time.monotonic,
) -> Tuple[Optional[str], float]:
    """Walk ``search_dir`` once, return (best_match, similarity).

    ``budget_s`` stops the walk after that many seconds with the best match
    found so far: the music library folder holds the whole collection, and an
    unbounded walk of it (a download whose file had already gone) kept every
    post-processing worker busy for most of an hour, the whole download queue
    stalled behind them (dec 11).

    Priority order, highest first:
      1. Exact basename match with directory-structure confirmation
      2. Exact basename match without disambiguation (when no api_dirs)
      3. slskd-dedup-suffix basename match (same two tiers as exact)
      4. Best fuzzy basename match above ``_FUZZY_THRESHOLD``
    """
    best_fuzzy_path: Optional[str] = None
    highest_fuzzy_similarity = 0.0
    exact_matches: list[str] = []

    deadline = None if not budget_s else clock() + budget_s
    for root, dirs, files in os.walk(search_dir, onerror=_note_locked_folder):
        if deadline is not None and clock() >= deadline:
            logger.warning(
                "Stopped searching %s after %.0fs without an exact match for %s",
                location_name, budget_s, target_basename,
            )
            break
        # Strip quarantine subdir from the walk in place — these
        # files are known-bad and matching them would re-poison the
        # post-process pipeline.
        dirs[:] = [d for d in dirs if d != _QUARANTINE_DIRNAME]

        for filename in files:
            file_path = os.path.join(root, filename)
            if not _is_audio_candidate(file_path):
                continue

            # Tier 1 + 2: exact basename match. An extensionless encoded
            # title (``id||title``) matches the stem exactly; letting it fall
            # to the fuzzy tier picked 'ANGEL (Live).flac' over 'ANGEL.flac'.
            stem, ext = os.path.splitext(filename)
            if target_basename in (filename, stem):
                if api_dirs and _path_matches_api_dirs(file_path, api_dirs):
                    logger.info(
                        "Found path-confirmed match in %s: %s",
                        location_name, file_path,
                    )
                    return file_path, 1.0
                if not api_dirs:
                    logger.info(
                        "Found exact match in %s: %s",
                        location_name, file_path,
                    )
                    return file_path, 1.0
                exact_matches.append(file_path)
                continue

            # Tier 3: slskd dedup suffix.
            stripped_stem = _SLSKD_DEDUP_SUFFIX.sub('', stem)
            if stripped_stem != stem and stripped_stem + ext == target_basename:
                if api_dirs and _path_matches_api_dirs(file_path, api_dirs):
                    logger.info(
                        "Found path-confirmed dedup match in %s: %s",
                        location_name, file_path,
                    )
                    return file_path, 1.0
                if not api_dirs:
                    logger.info(
                        "Found dedup-suffix match in %s: %s",
                        location_name, file_path,
                    )
                    return file_path, 1.0
                exact_matches.append(file_path)
                continue

            # Tier 4: fuzzy basename match. Cheaper than path-walking
            # the whole tree a second time, so always compute and
            # keep the best one as a fallback.
            #
            # Encoded dispatch keys (``id||title``) are extensionless by
            # construction, but the file on disk carries an audio
            # extension — comparing the extensionless target against the
            # full on-disk name drags the score under the 0.85 floor
            # (issue #1366: 'PRYVT - ANGEL' vs 'PRYVT - ANGEL.flac'
            # scored 0.839, so a completed download was reported "not
            # found" while sitting in the folder). Compare against the
            # stem as well and take the better score; the full-name
            # comparison is unchanged, so every previously-accepted
            # match still passes.
            normalized_file = _normalize_for_finding(filename)
            normalized_stem = _normalize_for_finding(stem)
            similarity = max(
                SequenceMatcher(
                    None, normalized_target, normalized_file,
                ).ratio(),
                SequenceMatcher(
                    None, normalized_target, normalized_stem,
                ).ratio(),
            )
            # a close name is not the same file when what tells two tracks
            # apart differs: "01 - Intro" and "02 - Intro" score 0.93,
            # "Track01" and "Track02" 0.9, and with the brackets dropped
            # "Song (Live)" IS "Song". this tier then handed a task its
            # neighbour's file (or a stale one), and nothing downstream
            # checks a title: a same-length neighbour was imported under
            # this track's tags.
            if similarity > 0 and not _same_track_marks(target_basename, filename):
                similarity = 0.0
            if similarity > highest_fuzzy_similarity:
                highest_fuzzy_similarity = similarity
                best_fuzzy_path = file_path

    if exact_matches:
        if len(exact_matches) == 1:
            logger.info(
                "Found exact match in %s: %s",
                location_name, exact_matches[0],
            )
            return exact_matches[0], 1.0
        # Multiple basename collisions — pick the one whose path
        # carries the most of the remote directory tree (album
        # folder etc.). Breaks ties deterministically.
        best = exact_matches[0]
        best_score = -1
        for m in exact_matches:
            m_parts = set(p.lower() for p in m.replace('\\', '/').split('/'))
            score = sum(1 for d in api_dirs if d in m_parts)
            if score > best_score:
                best_score = score
                best = m
        logger.info(
            "Found %d files named '%s' in %s, picked best path match: %s",
            len(exact_matches), target_basename, location_name, best,
        )
        return best, 1.0

    return best_fuzzy_path, highest_fuzzy_similarity


def find_completed_audio_file(
    download_dir: str,
    api_filename: str,
    transfer_dir: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Locate a completed download's local file via recursive walk.

    Tries the downloads tree first; if nothing above the fuzzy
    threshold lands AND a transfer_dir was passed, tries that too.

    Returns ``(file_path, location)`` where ``location`` is
    ``'downloads'`` / ``'transfer'`` / ``None``. Both elements are
    ``None`` when the file isn't found anywhere — callers should
    treat that as "not yet" (still mid-write) or "lost".
    """
    # YouTube / Tidal / Qobuz encoded filenames carry the id ahead of ``||``.
    # The title half is NOT a filesystem path: a '/' in it (e.g. the Sawano
    # track ``YouSeeBIGGIRL/T:T``) is part of the title, so it must NOT be
    # basename-split or read as a remote directory component — doing so
    # truncated the search target to ``T:T`` and the real file was never found,
    # quarantining valid downloads (issue #835). Real remote paths (Soulseek)
    # still get basename + dir-component extraction.
    encoded_title = _encoded_display_name(api_filename)
    if encoded_title is not None:
        target_basename = encoded_title
        api_dirs = []
    else:
        target_basename = _extract_basename(api_filename)
        api_dirs = _api_dir_parts(api_filename)
    normalized_target = _normalize_for_finding(target_basename)

    best_dl_path, dl_sim = _search_in_directory(
        download_dir, 'downloads', target_basename, normalized_target, api_dirs,
    )

    if dl_sim > _FUZZY_THRESHOLD:
        if dl_sim < 1.0:
            logger.info(
                "Found fuzzy match in downloads (%.2f): %s",
                dl_sim, best_dl_path,
            )
        return (best_dl_path, 'downloads')

    if transfer_dir and os.path.exists(transfer_dir):
        best_tx_path, tx_sim = _search_in_directory(
            transfer_dir, 'transfer', target_basename, normalized_target, api_dirs,
            budget_s=library_search_seconds(),
        )
        if tx_sim > _FUZZY_THRESHOLD:
            if tx_sim < 1.0:
                logger.info(
                    "Found fuzzy match in music library folder (%.2f): %s",
                    tx_sim, best_tx_path,
                )
            return (best_tx_path, 'transfer')

    return (None, None)


__all__ = ['find_completed_audio_file', 'why_not_found', 'AUDIO_EXTENSIONS']
