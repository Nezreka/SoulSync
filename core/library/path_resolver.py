"""Resolve database-stored file paths to actual files on disk.

Database track rows store file paths as the media server reported them
(`/music/Artist/Album/track.flac`, `H:\\Music\\Artist\\...`, etc). When
SoulSync runs in Docker, those paths don't exist as-is inside the
container — the user's library is bind-mounted at a container path
(commonly `/music`) that has nothing to do with what Plex/Jellyfin
recorded. Same problem for native installs that point at a NAS via SMB:
the path the media server scanned isn't the path SoulSync reads.

The resolver tries the raw path first (cheap happy-path), then walks
progressively shorter suffixes against every configured base directory:
the transfer folder, the slskd download folder, every configured Plex
library location, and every entry in the user's `library.music_paths`
config. The longest matching suffix wins only when it identifies one physical
file; a stored path under a known root keeps that root's identity.

This module replaces four duplicated copies of the same function (each
with the same incomplete logic) that lived in
`core/repair_worker.py` and three modules under `core/repair_jobs/`.
The duplicates only checked the transfer + download folders and
silently returned None for files in the actual media-server library —
which is why, for example, the Album Completeness "Auto-Fill" button
returned ``Could not determine album folder from existing tracks`` for
every Docker user (issue #476).

The web server has its own near-duplicate at
``web_server.py:_resolve_library_file_path`` which already covers the
full search space; this module is the lifted, shared version usable
from any background worker.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger


logger = get_logger("library.path_resolver")


@dataclass
class ResolveAttempt:
    """Diagnostic record for a single `resolve_library_file_path` call.

    Returned by `resolve_library_file_path_with_diagnostic` so callers
    that need to surface a useful error message (instead of just a
    silent None) can describe what was tried. Pure data — no side
    effects, no rendering opinions.

    Fields:
        raw_path_existed: True if `os.path.exists(file_path)` returned
            True at the start of the resolver. When this is True the
            resolver short-circuits and `base_dirs_tried` will be empty.
        base_dirs_tried: The ordered list of base directories the
            resolver suffix-walked against (already filtered by
            `os.path.isdir`).
        had_config_manager: Whether a config_manager was supplied. Useful
            for distinguishing "no candidates discovered" from "couldn't
            even read config to discover".
        had_plex_client: Same, for the Plex API probe.
    """
    raw_path_existed: bool = False
    base_dirs_tried: List[str] = field(default_factory=list)
    had_config_manager: bool = False
    had_plex_client: bool = False


def _docker_resolve_path(path_str: Any) -> Optional[str]:
    """Translate Windows-style paths to the Docker container layout.

    Mirrors ``core/imports/paths.docker_resolve_path`` but kept local to
    avoid a cross-package import in case this module is consumed early
    in a job startup. Returns the input unchanged outside Docker.
    """
    if not isinstance(path_str, str):
        return None
    if (
        os.path.exists("/.dockerenv")
        and len(path_str) >= 3
        and path_str[1] == ":"
        and path_str[0].isalpha()
    ):
        drive_letter = path_str[0].lower()
        rest = path_str[2:].replace("\\", "/")
        return f"/host/mnt/{drive_letter}{rest}"
    return path_str


def _collect_base_dirs(
    transfer_folder: Optional[str],
    download_folder: Optional[str],
    config_manager: Any,
    plex_client: Any,
    *,
    include_missing: bool = False,
) -> list[str]:
    """Build the ordered list of base directories to probe."""
    candidates: list[Optional[str]] = []

    if transfer_folder:
        candidates.append(_docker_resolve_path(transfer_folder))
    if download_folder:
        candidates.append(_docker_resolve_path(download_folder))

    if config_manager is not None:
        try:
            transfer_cfg = config_manager.get("soulseek.transfer_path", "") or ""
            download_cfg = config_manager.get("soulseek.download_path", "") or ""
            if transfer_cfg:
                candidates.append(_docker_resolve_path(transfer_cfg))
            if download_cfg:
                candidates.append(_docker_resolve_path(download_cfg))
        except Exception as e:
            logger.debug("soulseek paths read failed: %s", e)

    # Plex-reported library locations (handles "Plex scanned at /music but
    # SoulSync mounts at /library" cases).
    if plex_client is not None:
        try:
            server = getattr(plex_client, "server", None)
            music_library = getattr(plex_client, "music_library", None)
            if server is not None and music_library is not None:
                for loc in getattr(music_library, "locations", []) or []:
                    if loc:
                        candidates.append(loc)
        except Exception as e:
            logger.debug("plex locations read failed: %s", e)

    # User-configured library music paths (Settings → Library → Music Paths).
    if config_manager is not None:
        try:
            music_paths = config_manager.get("library.music_paths", []) or []
            if isinstance(music_paths, str):
                music_paths = [music_paths]
            if isinstance(music_paths, Iterable):
                for p in music_paths:
                    if isinstance(p, str) and p.strip():
                        candidates.append(_docker_resolve_path(p.strip()))
        except Exception as e:
            logger.debug("music paths read failed: %s", e)

    # Normalize to absolute forms so resolution does NOT depend on the calling
    # thread's CWD. A relative config like "./Transfer" otherwise only resolves
    # when os.path.isdir("./Transfer") happens to be true from the current CWD —
    # which fails in background workers whose CWD isn't the app root, leaving
    # base_dirs empty and every track "unresolved". For each candidate we try
    # the raw form first (cheap, preserves an already-absolute path), then its
    # os.path.abspath() form so "./Transfer" → "/app/Transfer".
    expanded: list[str] = []
    for c in candidates:
        if not c:
            continue
        expanded.append(c)
        if not os.path.isabs(c):
            expanded.append(os.path.abspath(c))

    # De-duplicate while preserving order, drop empties / non-existent dirs.
    seen: set[str] = set()
    out: list[str] = []
    for c in expanded:
        if not c or c in seen:
            continue
        seen.add(c)
        if include_missing or os.path.isdir(c):
            out.append(c)
    return out


def library_base_dirs(
    config_manager: Any = None,
    *,
    transfer_folder: Optional[str] = None,
    download_folder: Optional[str] = None,
    plex_client: Any = None,
) -> List[str]:
    """The existing directories a stored library path can be resolved against.

    The public form of the search roots the suffix walk uses: transfer and
    download folders, Plex-reported library locations, and
    ``library.music_paths``. Callers that need to judge whether some path
    belongs to the library at all — rather than resolve one file — ask here,
    instead of reaching for the private collector.
    """
    return _collect_base_dirs(transfer_folder, download_folder, config_manager, plex_client)


def is_deleted_quarantine_path(path: Any) -> bool:
    """Recognize SoulSync's recycle directory in local and server paths."""
    return isinstance(path, str) and ".deleted" in path.replace("\\", "/").lower().split("/")


def resolve_library_file_path(
    file_path: Any,
    *,
    transfer_folder: Optional[str] = None,
    download_folder: Optional[str] = None,
    config_manager: Any = None,
    plex_client: Any = None,
    library_root: Optional[str] = None,
    allow_fuzzy: bool = True,
) -> Optional[str]:
    """Resolve a stored DB path to an actual file on disk.

    Args:
        file_path: The path as recorded in the database (may not exist
            as-is in the current process's filesystem view).
        transfer_folder: Optional explicit transfer-folder override
            (bypasses the config_manager lookup). Useful when the caller
            already cached one.
        library_root: When set, only resolve inside this library; never fall back
            to the shared transfer folder or another configured music root.
        download_folder: Optional explicit download-folder override.
        config_manager: When provided, the resolver also pulls
            ``soulseek.transfer_path``, ``soulseek.download_path``, and
            ``library.music_paths`` from config to expand the search.
        plex_client: When provided, every Plex-reported music-library
            location is added to the search.
        allow_fuzzy: When False, skip sibling-album and synthesized-filename
            directory scans; exact suffix probes still run across all roots.

    Returns:
        The unambiguous most-specific path on disk, or None when no match is found.
        Never raises — failure is the None return.
    """
    resolved, _ = resolve_library_file_path_with_diagnostic(
        file_path,
        transfer_folder=transfer_folder,
        download_folder=download_folder,
        config_manager=config_manager,
        plex_client=plex_client,
        library_root=library_root,
        allow_fuzzy=allow_fuzzy,
    )
    return resolved


def resolve_library_file_path_with_diagnostic(
    file_path: Any,
    *,
    transfer_folder: Optional[str] = None,
    download_folder: Optional[str] = None,
    config_manager: Any = None,
    plex_client: Any = None,
    library_root: Optional[str] = None,
    allow_fuzzy: bool = True,
) -> Tuple[Optional[str], ResolveAttempt]:
    """Same as ``resolve_library_file_path`` but also returns a
    ``ResolveAttempt`` describing what the resolver tried.

    Use this when you need to surface a useful "we tried X, Y, Z" error
    to the user instead of a silent None. Issue #558 (gabistek, Navidrome
    on Docker): the resolver was returning None because Navidrome doesn't
    expose library filesystem paths via API (unlike Plex), and the user
    hadn't configured ``library.music_paths``. The Album Completeness
    fix endpoint surfaced a generic "Could not determine album folder"
    error with no diagnostic — user had no way to know what to configure.
    """
    attempt = ResolveAttempt(
        had_config_manager=config_manager is not None,
        had_plex_client=plex_client is not None,
    )

    if not isinstance(file_path, str) or not file_path or is_deleted_quarantine_path(file_path):
        return None, attempt

    from core.library.path_mappings import foreign_rooted
    if not foreign_rooted(file_path) and os.path.exists(file_path):
        if library_root and not _inside_library_root(file_path, library_root):
            return None, attempt
        attempt.raw_path_existed = True
        return file_path, attempt

    # a folder override the user set (Settings > Library > Folders) is asked
    # before any guessing: it is the user's own word for where this mount is
    override = _from_override(file_path)
    if override and (not library_root or _inside_library_root(override, library_root)):
        return override, attempt

    path_parts = [part for part in file_path.replace("\\", "/").split("/") if part]
    if not path_parts or ".." in path_parts:
        return None, attempt
    # A missing mount is still a declared root. Dropping it here would let an
    # absent file become an independent copy in a different mounted library.
    known_roots = _collect_base_dirs(
        transfer_folder, download_folder, config_manager, plex_client,
        include_missing=True,
    )
    if library_root:
        known_roots.append(library_root)
    stored_root = _matching_root(_docker_resolve_path(file_path), known_roots)
    if stored_root and library_root and not _inside_library_root(stored_root, library_root):
        return None, attempt
    selected_root = stored_root or library_root
    base_dirs = (_collect_base_dirs(selected_root, None, None, None) if selected_root else
                 _collect_base_dirs(transfer_folder, download_folder, config_manager, plex_client))
    attempt.base_dirs_tried = list(base_dirs)
    if not base_dirs:
        return None, attempt

    def allowed(candidate):
        return (
            not is_deleted_quarantine_path(candidate)
            and (not library_root or _inside_library_root(candidate, library_root))
            and (not stored_root or _matching_root(candidate, known_roots) == stored_root)
        )

    # Compare the same suffix across ALL roots before dropping a segment. A
    # transfer-folder basename must not beat another root's artist/album/file.
    for i in range(len(path_parts)):
        matches = []
        for base in base_dirs:
            candidate = os.path.join(base, *path_parts[i:])
            if os.path.exists(candidate) and allowed(candidate):
                matches.append(candidate)
        if matches:
            return _single_physical_match(matches), attempt

    if not allow_fuzzy:
        return None, attempt

    folded = _resolve_ignoring_case(path_parts, base_dirs, accept=allowed)
    if folded:
        return folded, attempt

    sibling = _resolve_via_sibling_album_folder(path_parts, base_dirs)
    if sibling and allowed(sibling):
        return _unless_another_records(file_path, sibling), attempt
    # Filename wrong as well as the album folder — Navidrome synthesizes the
    # whole path from tags, so no exact segment is left to match on (#1127).
    resolved = _resolve_via_synthesized_filename(path_parts, base_dirs)
    if resolved and not allowed(resolved):
        resolved = None
    return _unless_another_records(file_path, resolved), attempt


def _from_override(file_path: str) -> Optional[str]:
    """the user's folder override for this path, when one finds the file"""
    try:
        from core.library.path_mappings import local_path
        return local_path(file_path, media_type="music")
    except Exception as exc:  # noqa: BLE001 - the resolver never raises
        logger.debug("folder override lookup failed for %r: %s", file_path, exc)
        return None


def _unless_another_records(file_path: str, found: Optional[str]) -> Optional[str]:
    """A last-resort match, unless the Library records that file under another
    record (core/library2/paths.held_by_another_record). Both last resorts
    answer "which file did this path mean", and the old record of a file that
    moved means none: the file they find is another record's."""
    if not found:
        return found
    try:
        from core.library2.paths import held_by_another_record
        if held_by_another_record(file_path, found):
            logger.debug("%r is not on disk; the file found for it, %s, belongs "
                         "to another record", file_path, found)
            return None
    except Exception as exc:  # noqa: BLE001 - the resolver never raises
        logger.debug("holder check failed for %r: %s", file_path, exc)
    return found


def _inside_library_root(path, root):
    try:
        base = os.path.normcase(os.path.realpath(root.replace("\\", "/")))
        candidate = os.path.normcase(os.path.realpath(path.replace("\\", "/")))
        return os.path.commonpath([base, candidate]) == base
    except (ValueError, OSError):
        return False


def _matching_root(path, roots):
    """The deepest declared physical root, including unavailable roots."""
    matches = [os.path.normcase(os.path.realpath(root.replace("\\", "/"))) for root in roots
               if _inside_library_root(path, root)]
    return max(matches, key=len) if matches else None


def _single_physical_match(matches):
    """Aliases need filesystem identity; equal names or bytes do not prove it."""
    first = matches[0]
    for candidate in matches[1:]:
        try:
            if not os.path.samefile(first, candidate):
                return None
        except OSError:
            return None
    return first


def _resolve_ignoring_case(path_parts: List[str], base_dirs: List[str], *, accept=None) -> Optional[str]:
    """the suffix walk again, with case folded on every segment.

    plex reports the folder as it was when plex scanned it, so a folder renamed
    to "Bring Me The Horizon" keeps coming back as "Bring Me the Horizon" and
    never exists here on a case-sensitive mount. each segment has to match ONE
    entry ignoring case (find_on_disk), so a split folder or two files that
    differ only by case still refuse.

    a suffix only gets walked when its first folder exists under the base in
    some case, from the cached listing, so a genuine miss costs no listdirs.
    """
    from core.library.case_folding import _dir_listing
    from core.library.path_resolve import find_on_disk

    parts = [p for p in path_parts if p]
    matches = []
    for base in base_dirs:
        listing = _dir_listing(base)
        for i in range(0, len(parts) - 1):
            if parts[i].casefold() not in listing:
                continue
            found = find_on_disk(base, parts[i:], fold_case=True)
            if found and os.path.isfile(found) and (accept is None or accept(found)):
                logger.debug("resolved %r ignoring case: %s", parts[-1], found)
                matches.append(found)
    return _single_physical_match(matches) if matches else None


def _own_album_folders(path_parts: List[str], base_dirs: List[str]) -> List[str]:
    """the stored path's own album folder, where it exists under a base.

    both last resorts below are for a path whose ALBUM segment is wrong. when
    that folder is there, the segment is right and a file missing from it is
    gone, not elsewhere: wolf39us deleted `Maroon 5/2014 - V/15 - Lost
    Stars.flac` and Refresh kept finding `2014 - Lost Stars/01 - Lost
    Stars.flac` in another album folder, so the record never went missing
    (and was measured as that other file)."""
    if len(path_parts) < 3:
        return []
    artist_segment, album_segment = path_parts[-3], path_parts[-2]
    if not artist_segment or not album_segment or "." in (artist_segment, album_segment) \
            or ".." in (artist_segment, album_segment):
        return []
    folders = []
    for base in base_dirs:
        folder = os.path.join(base, artist_segment, album_segment)
        if os.path.isdir(folder) and folder not in folders:
            folders.append(folder)
    return folders


def _resolve_via_sibling_album_folder(
    path_parts: List[str], base_dirs: List[str]
) -> Optional[str]:
    """Last resort for a reported path whose ALBUM segment is wrong (#1127).

    Suffix-walking can only drop leading segments, so it repairs a wrong
    *prefix* but never a wrong *interior* segment. Navidrome's Subsonic API
    reports a song's ``path`` synthesized as ``<AlbumArtist>/<Album>/<file>``
    rather than the true relative path, so anyone whose folders aren't named
    exactly ``<Album>`` gets a path that can never resolve. With the template
    ``$albumartist/$albumartist - $album/...`` the DB holds
    ``Beck/Guero/01-01 - E-Pro.flac`` while disk holds
    ``Beck/Beck - Guero/01-01 - E-Pro.flac`` — same artist folder, same
    filename, different album folder. That made Dead File Cleaner call every
    file unreachable and Album Completeness refuse to fix anything.

    So: keep the artist folder and the filename, and look one level down for
    the file under a DIFFERENTLY-NAMED album folder.

    Deliberately conservative — it returns a match only when exactly ONE album
    folder under that artist holds a file with this basename. Callers include
    Dead File Cleaner, which DELETES what it resolves; guessing between two
    albums that both contain "01 - Intro.flac" would be worse than failing.
    Cost is one ``scandir`` per (base dir, artist folder).
    """
    if len(path_parts) < 3:
        return None
    basename = path_parts[-1]
    artist_segment = path_parts[-3]
    if not basename or not artist_segment or artist_segment in (".", ".."):
        return None
    matches: List[str] = []
    for base in base_dirs:
        artist_dir = os.path.join(base, artist_segment)
        if not os.path.isdir(artist_dir):
            continue
        try:
            entries = list(os.scandir(artist_dir))
        except OSError as e:
            logger.debug("sibling-album scan failed for %s: %s", artist_dir, e)
            continue
        for entry in entries:
            try:
                if not entry.is_dir():
                    continue
            except OSError:
                continue
            candidate = os.path.join(entry.path, basename)
            if not is_deleted_quarantine_path(candidate) and os.path.exists(candidate) and candidate not in matches:
                matches.append(candidate)

    if not matches:
        return None

    resolved = _single_physical_match(matches)
    if resolved:
        logger.debug("resolved %r via sibling album folder: %s", basename, resolved)
    return resolved


# A leading track / disc-track number on a filename: "01 - ", "01-01 - ",
# "1-01 ", "01. ", "01_". Anchored at the start and followed by a separator, so
# a title that simply BEGINS with digits ("1979.flac", "99 Luftballons.flac")
# keeps its name — those have no separator run after the number.
_LEADING_TRACK_NUM = re.compile(
    r"^\d{1,3}[-_.]\d{1,3}[\s._-]+"   # disc-track: "01-01 - ", "1-01 ", "01-01. "
    r"|^\d{1,3}\s*[-_.]\s*"           # track + a real separator: "01 - ", "01.", "01_"
)


def _leading_track(basename: str) -> Optional[int]:
    """the track number a filename starts with ("15 - x" 15, "01-01 - x" 1),
    None without one"""
    m = _LEADING_TRACK_NUM.match(basename or "")
    if not m:
        return None
    digits = re.findall(r"\d{1,3}", m.group(0))
    return int(digits[-1]) if digits else None


def _strip_track_number(basename: str) -> str:
    """Name with any leading track / disc-track numbering removed, lowercased.

    ``"01-01 - E-Pro"``, ``"01 - E-Pro"`` and ``"E-Pro"`` all reduce to
    ``"e-pro"``. Works on a full filename too, but the resolver hands it the
    extension-less stem so the extension stays a separate, explicit rule.

    Only the ANCHORED leading run goes — the title itself may contain dashes
    ("E-Pro") or start with digits ("1979", "99 Luftballons"), and collapsing
    those onto a shared identity is how the wrong file gets deleted.
    """
    stripped = _LEADING_TRACK_NUM.sub("", basename or "", count=1).strip()
    return (stripped or (basename or "")).lower()


# the synthesized basename split into its parts: "01-04 - Tether" is disc 01,
# track 04, title "Tether". the disc is optional ("04 - Tether").
_SYNTH_NAME = re.compile(r"^(?:\d{1,3}-)?(?P<track>\d{1,3})\s+-\s+(?P<title>.+)$")

# a physical "<artist> - <album> - <track> - <title>" filename (#1298). the
# prefix is checked against the artist and album the path names, not guessed.
_PREFIXED_NAME = re.compile(
    r"^(?P<prefix>.+?)\s+-\s+(?:\d{1,3}-)?(?P<track>\d{1,3})\s+-\s+(?P<title>.+)$")

# characters a tagger or navidrome writes in place of one a filename can't hold.
# navidrome turns "Science/Visions" into "Science_Visions", a tagger may have
# written "Science+Visions", so all of these compare as one slot.
_FILENAME_SUBSTITUTES = re.compile(r'[/\\_+:*?"<>|-]')


def _loose(text: str) -> str:
    return _FILENAME_SUBSTITUTES.sub("_", text or "").casefold().strip()


# a name's numbering with or without a separator after it: "04 - Title",
# "04 Title", "01-04 Title", "04. Title". only used where the track number
# has to AGREE with the made-up path's, so "99 Luftballons" stays a title
# everywhere else.
_ANY_NUMBERING = re.compile(r"^(?:\d{1,3}[-_.])?(?P<track>\d{1,3})(?:\s*[-_.]\s*|\s+)(?P<title>.+)$")


def _key(text: str) -> str:
    """letters and digits only, case folded: a colon a filesystem can't hold,
    a dash or a doubled space is not a different name"""
    return "".join(ch for ch in str(text or "").casefold() if ch.isalnum())


def _numbered(stem: str) -> Optional[Tuple[int, str]]:
    """(track number, title key) of a numbered name, None without numbering"""
    m = _ANY_NUMBERING.match(stem or "")
    if not m:
        return None
    title = _key(m.group("title"))
    return (int(m.group("track")), title) if title else None


def _same_album_folder(folder: str, album_segment: str) -> bool:
    """the folder is the album the path names, spelled another way: the
    colon dropped ("FS3: X" as "FS3 X"), or the artist or year in front
    ("Beck - Guero", "2019 Guero")"""
    want, have = _key(album_segment), _key(folder)
    return bool(want) and (have == want or have.endswith(want))


def _prefixed_name_matches(entry_base: str, artist: str, album: str,
                           track: int, title: str) -> bool:
    """``"CHVRCHES - The Bones of What You Believe - 04 - Tether"`` against the
    synthesized artist, album, track and title. every one of them has to agree."""
    m = _PREFIXED_NAME.match(entry_base)
    if not m or int(m.group("track")) != track:
        return False
    if _loose(m.group("title")) != _loose(title):
        return False
    return _loose(m.group("prefix")) == _loose(f"{artist} - {album}")


def _resolve_via_synthesized_filename(
    path_parts: List[str], base_dirs: List[str]
) -> Optional[str]:
    """Last resort for a reported path whose FILENAME is wrong too (#1127).

    ``_resolve_via_sibling_album_folder`` assumes the basename is real and only
    the album folder is wrong. For Navidrome that assumption doesn't hold: the
    Subsonic ``path`` is synthesized from tags end to end, filename included, so
    the DB holds ``Beck/Guero/01-01 - E-Pro.flac`` while a single-disc album
    organised by SoulSync's own template is on disk as
    ``Beck/Beck - Guero/01 - E-Pro.flac``. SoulSync never writes a ``01-``
    disc prefix on a single-disc album (#981), so that leading ``01-`` can only
    have come from the tag — which is exactly what the second reporter noticed.

    With both the album folder AND the filename wrong there is nothing left to
    match on exactly, so this compares the filename with its leading track /
    disc-track numbering removed, plus the extension, across every album folder
    under the artist.

    Runs ONLY after every exact strategy has already failed, so it can never
    change a path that resolves today — it can only turn a None into a hit.

    Conservative by design: exactly ONE file across all album folders may match,
    and the extension must be identical. Dead File Cleaner DELETES what this
    resolves, so an ambiguous guess is far worse than failing.

    #1298: a library named ``Artist - Album - NN - Title`` has the numbering in
    the middle, so stripping a leading number never lines up. when the plain
    comparison finds nothing, a file is taken only if its artist, album, track
    number and title all agree with the synthesized path.
    """
    if len(path_parts) < 3:
        return None
    basename = path_parts[-1]
    artist_segment = path_parts[-3]
    if not basename or not artist_segment or artist_segment in (".", ".."):
        return None

    # Stem and extension compared separately. Folding the extension into the
    # stem also works, but then the extension rule is implicit and a later
    # change to the stripping could drop it without anything noticing.
    wanted_base, wanted_ext = os.path.splitext(basename)
    wanted_stem = _strip_track_number(wanted_base)
    if not wanted_stem or not wanted_ext:
        return None
    synth = _SYNTH_NAME.match(wanted_base)
    album_segment = path_parts[-2]
    # the album folder is there, so a same-titled file in ANOTHER album folder
    # is only this one when its track number agrees too: wolf39us deleted
    # `2014 - V/15 - Lost Stars.flac` and this found the single's
    # `01 - Lost Stars.flac`. a renamed folder (#1127, numbering 01-01 vs 01)
    # keeps its number, so it still resolves
    own_folders = {os.path.normcase(f) for f in _own_album_folders(path_parts, base_dirs)}
    wanted_track = _leading_track(wanted_base)

    matches: List[str] = []
    prefixed: List[str] = []
    # Discord, Dec 17 (Navidrome on Synology): the made-up path says
    # "FS3: VIRTUA CLOUDS 3/04 - Title.mp3", the disk "FS3 VIRTUA CLOUDS 3/04
    # Title.mp3". a name with no separator after its number never peeled, so
    # thousands of files that play in Navidrome were Dead Files. taken only
    # when the album folder is the same album, the track number agrees and
    # the title is the same letter for letter, and only when nothing else
    # matched
    wanted_numbered = _numbered(wanted_base)
    renumbered: List[str] = []
    for base in base_dirs:
        artist_dir = os.path.join(base, artist_segment)
        if not os.path.isdir(artist_dir):
            continue
        try:
            artist_entries = list(os.scandir(artist_dir))
        except OSError as e:
            logger.debug("synthesized-name scan failed for %s: %s", artist_dir, e)
            continue
        # is_dir() stats, and a broken symlink raises. Skip that one entry
        # rather than abandoning the whole artist — same as the sibling step.
        album_dirs = []
        for e in artist_entries:
            try:
                if not is_deleted_quarantine_path(e.path) and e.is_dir():
                    album_dirs.append(e)
            except OSError:
                continue
        for album_dir in album_dirs:
            elsewhere = bool(own_folders) and os.path.normcase(album_dir.path) not in own_folders
            try:
                entries = list(os.scandir(album_dir.path))
            except OSError:
                continue
            for entry in entries:
                try:
                    if not entry.is_file():
                        continue
                except OSError:
                    continue
                entry_base, entry_ext = os.path.splitext(entry.name)
                if entry_ext.lower() != wanted_ext.lower():
                    continue
                if elsewhere and (wanted_track is None
                                  or _leading_track(entry_base) != wanted_track):
                    continue
                if _strip_track_number(entry_base) == wanted_stem:
                    if entry.path not in matches:
                        matches.append(entry.path)
                elif synth and album_segment and _prefixed_name_matches(
                        entry_base, artist_segment, album_segment,
                        int(synth.group("track")), synth.group("title")):
                    if entry.path not in prefixed:
                        prefixed.append(entry.path)
                elif (wanted_numbered and album_segment
                        and _numbered(entry_base) == wanted_numbered
                        and _same_album_folder(album_dir.name, album_segment)):
                    if entry.path not in renumbered:
                        renumbered.append(entry.path)

    # the plain match wins outright, so a path that resolved before #1298
    # still resolves the same way and can't turn ambiguous
    if not matches:
        matches = prefixed or renumbered
    if not matches:
        return None
    resolved = _single_physical_match(matches)
    if resolved:
        logger.debug(
            "resolved %r via synthesized-filename fallback: %s", basename, resolved)
    return resolved


__all__ = [
    "ResolveAttempt",
    "resolve_library_file_path",
    "resolve_library_file_path_with_diagnostic",
    "resolve_via_last_resort_fallbacks",
]


def resolve_via_last_resort_fallbacks(
    file_path: Any, base_dirs: List[str]
) -> Optional[str]:
    """Both interior-segment fallbacks, for callers with their own base-dir logic.

    ``web_server.py::_resolve_library_file_path`` is a near-duplicate resolver
    with its own confusable-tolerant scan, and it never had the #1127 sibling
    step at all — so the same library resolved from a repair job and failed from
    the web server. One entry point, both callers, no drift.

    Expects every exact strategy to have failed already.
    """
    if not isinstance(file_path, str) or not file_path or not base_dirs or is_deleted_quarantine_path(file_path):
        return None
    path_parts = file_path.replace("\\", "/").split("/")
    return _unless_another_records(
        file_path,
        _resolve_via_sibling_album_folder(path_parts, base_dirs)
        or _resolve_via_synthesized_filename(path_parts, base_dirs))
