"""Shared path and naming helpers for import processing."""

from __future__ import annotations

import contextvars
import json
import os
import re
import threading
import unicodedata
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Optional

from utils.logging_config import get_logger

# Album grouping lives in core.imports.album_naming; this module keeps the
# imported helper because the path builder still needs it.
from core.imports.album_naming import resolve_album_group
from core.imports.album_types import album_types_config, format_album_types
from core.imports.collab_artist import collab_primary
from core.library2.artist_lookup import credit_knowledge
from core.imports.compilation import is_various_artists_credit, is_various_artists_name
from core.imports.library_names import library_names, swap_credit
from core.library.case_folding import resolve_existing_case_dir
from core.text.colons import COLON_MODES, lidarr_smart_colons, replace_colons
from core.text.diacritics import title_first_character
from core.imports.context import (
    extract_artist_name,
    get_import_clean_title,
    get_import_context_album,
    get_import_original_search,
    get_import_source,
    get_import_track_info,
    normalize_import_context,
)

logger = get_logger("imports.paths")


def artist_letter(artist, symbol_fallback=None, *, lidarr=False, lidarr_table=None):
    """The $artistletter value — the ONE implementation all four call sites
    share (both template engines + the music-video path builder).

    Literal mode (default, historical behavior byte-for-byte): the raw first
    character uppercased — '365 Days' → '3', 'Édith Piaf' → 'É'.

    Symbol-fallback mode (file_organization.artistletter_symbol_fallback,
    #1072 QT3496): diacritics fold to their base letter first (Édith → E —
    the iTunes/Plex shelving convention; É belongs under E, not #), then
    anything that doesn't resolve to A-Z (digits, symbols, CJK, Cyrillic,
    ...) lands in one '#' catch-all instead of fragmenting the library into
    per-character folders.

    Lidarr mode (``lidarr=True``, for $albumartisttheletter): lidarr's
    first-character rule. the first character if it is a letter or digit,
    else the second, else '_'; uppercased with its accent dropped
    ('Édith Piaf' → 'E', ':wumpscut:' → 'W', '!!!' → '_'). other scripts
    keep their initial ('坂本龍一' → '坂'). the symbol fallback setting is
    not read in this mode. with Lidarr-style symbols it is lidarr's exact
    TitleFirstCharacter, through its diacritics table ('Øystein' → 'O').

    ``symbol_fallback=None`` reads the config; pass a bool to force either
    mode (tests, previews). ``lidarr_table=None`` reads the symbols setting.
    """
    if lidarr:
        if lidarr_table is None:
            lidarr_table = illegal_character_replacement_mode() == "lidarr"
        if lidarr_table:
            return title_first_character(str(artist or ""))
        for char in str(artist or "")[:2]:
            category = unicodedata.category(char)
            if category[0] == "L" or category == "Nd":
                upper = unicodedata.normalize("NFD", char.upper())
                folded = "".join(c for c in upper if unicodedata.category(c) != "Mn")
                # recomposed, so a hangul syllable stays whole ('웅', not 'ᄋ')
                return unicodedata.normalize("NFC", folded)[:1]
        return "_"
    literal = (artist or "U")[0].upper()
    if symbol_fallback is None:
        try:
            symbol_fallback = bool(_get_config_manager().get(
                "file_organization.artistletter_symbol_fallback", False))
        except Exception:   # config unavailable → historical behavior
            symbol_fallback = False
    if not symbol_fallback:
        return literal
    folded = unicodedata.normalize("NFKD", str(artist or ""))
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    lead = folded[:1].upper()
    return lead if "A" <= lead <= "Z" else "#"


# lidarr's TitlePrefixRegex: a leading article, the name, then any trailing
# "(...)" groups, which stay at the end
_TITLE_PREFIX_RE = re.compile(r"^(The|An|A) (.*?)((?: *\([^)]+\))*)$", re.IGNORECASE)


def title_the(name) -> str:
    """lidarr's article move: 'The Beatles' → 'Beatles, The', 'The Beatles
    (UK)' → 'Beatles, The (UK)', 'A Tribe Called Quest' → 'Tribe Called
    Quest, A'. whole words only, so 'A-ha' and 'Anthrax' stay as they are.
    stripped first: a space either side would keep the article in place."""
    return _TITLE_PREFIX_RE.sub(r"\2, \1\3", str(name or "").strip())


# #1868: the settings page previews templates with values it hasn't saved
# yet. set only inside preview_settings(); everyone else reads the real config.
_PREVIEW_OVERRIDES: contextvars.ContextVar = contextvars.ContextVar(
    "path_preview_overrides", default=None)


class _PreviewConfig:
    """the real config with a few keys answered from the preview instead."""

    def __init__(self, base, overrides: dict):
        self._base = base
        self._overrides = overrides

    def get(self, key, default=None):
        if key in self._overrides:
            return self._overrides[key]
        return self._base.get(key, default)

    def __getattr__(self, name):
        return getattr(self._base, name)


@contextmanager
def preview_settings(overrides: dict):
    """answer these config keys ("file_organization.disc_label" and so on)
    from ``overrides`` for path building on this thread, nothing saved."""
    token = _PREVIEW_OVERRIDES.set(dict(overrides or {}))
    try:
        yield
    finally:
        _PREVIEW_OVERRIDES.reset(token)


def _get_config_manager():
    try:
        from core.settings import config_manager
        base = config_manager
    except Exception:
        class _FallbackConfig:
            @staticmethod
            def get(key, default=None):
                return default

        base = _FallbackConfig()
    overrides = _PREVIEW_OVERRIDES.get()
    return _PreviewConfig(base, overrides) if overrides else base


def _extract_year_from_release_date(release_date) -> str:
    """Return a validated 4-digit year from a release_date, or '' .

    The ``$year`` template variable used to be a blind ``release_date[:4]``
    slice. When something upstream poisons ``release_date`` with a non-date
    value (e.g. the album NAME — #745, where "Mantras (Deluxe)" produced a
    "(Mant)" folder), that slice happily emitted garbage. Validate that the
    leading 4 chars are a plausible year before trusting them. Anything
    that isn't a real year resolves to '' — the template's bracket-cleanup
    then drops the empty ``()`` instead of writing rubbish into the path.
    """
    if not release_date:
        return ""
    candidate = str(release_date)[:4]
    if candidate.isdigit() and 1900 < int(candidate) <= 2100:
        return candidate
    return ""


_MONTH_DAY_RE = re.compile(r"-(\d{2})(?:-(\d{2}))?(?!\d)")


def _extract_date_from_release_date(release_date) -> str:
    """``$date``: the release date as ``YYYY-MM-DD``, or as much of it as is real.

    #3001: sources differ in what they know. Discogs has the year, others
    ``2019-05`` or ``2019-00-00``, iTunes a whole timestamp. The year passes
    the same check as ``$year``; a month, then a day, only follow when the
    calendar has them.
    """
    year = _extract_year_from_release_date(release_date)
    if not year:
        return ""
    found = _MONTH_DAY_RE.match(str(release_date)[4:])
    if found is None or not 1 <= int(found.group(1)) <= 12:
        return year
    month = f"{year}-{found.group(1)}"
    try:
        return date(int(year), int(found.group(1)), int(found.group(2) or 0)).isoformat()
    except ValueError:
        return month


def _get_itunes_client():
    try:
        from core.metadata_service import get_itunes_client
        return get_itunes_client()
    except Exception:
        return None


def _get_album_tracks_for_source(source: str, album_id: str):
    try:
        from core.metadata_service import get_album_tracks_for_source
        return get_album_tracks_for_source(source, album_id)
    except Exception:
        return None


def docker_resolve_path(path_str: str) -> str:
    """Resolve a configured folder to the canonical absolute path this process
    can use: Docker-hosted Windows drives mapped, ``~`` expanded, made absolute.

    Every caller of this hands the result to the filesystem, and several of them
    also STORE it or compare it against a stored value. Returning a relative root
    verbatim (``./Transfer`` is the shipped default) meant the same folder was
    spelled three different ways depending on which code path produced it, and no
    two of them compared equal. Absolutising here is what makes "the path in the
    catalogue", "the path on disk" and "the path in a root comparison" one string.

    An empty value stays empty: ``os.path.abspath('')`` is the CWD, which would
    turn "this folder is not configured" into the application directory.
    """
    if not path_str:
        return path_str
    if os.path.exists("/.dockerenv") and len(path_str) >= 3 and path_str[1] == ":" and path_str[0].isalpha():
        drive_letter = path_str[0].lower()
        rest_of_path = path_str[2:].replace("\\", "/")
        return f"/host/mnt/{drive_letter}{rest_of_path}"
    return os.path.abspath(os.path.expanduser(path_str))


def config_root_path(path_str: Any, default: str = "") -> str:
    """Canonical absolute form of a CONFIGURED root folder.

    Every root in Settings (music library, downloads, import, music videos,
    playlists) may be written relative — ``./Transfer`` is the shipped default
    and what the settings page shows. :func:`docker_resolve_path` only maps
    Windows drive letters, so that value used to reach the filesystem verbatim
    and one folder ended up with three spellings that never compared equal:

      * ``./Transfer/Artist/…``   — the album path builder (raw string)
      * ``Transfer/Artist/…``     — the single/simple builder (``Path()`` eats
        the leading ``./``)
      * ``/app/Transfer/Artist/…``— anything that realpath()s, e.g. the repair
        filesystem scan

    The first two were written into the catalogue, so a stored path depended on
    the process CWD, and every ``startswith(root)`` check silently missed.
    Resolving once, here, is what makes "the path in the catalogue", "the path
    on disk" and "the path in a root comparison" the same string. A root the
    user already gave in full comes back unchanged apart from normalisation.
    """
    raw = str(path_str if path_str not in (None, "") else (default or "")).strip()
    if not raw:
        return ""
    return docker_resolve_path(raw)


# ── the library root a download lands in (#1199) ─────────────────────────────
#
# a profile with a library of its own has its own output folder. a download
# knows its profile through the batch that made it (every batch carries
# profile_id) or an explicit stamp on its context (imports from the page);
# everything else, and every profile on the shared library, lands in the
# configured transfer folder exactly as before.

def import_profile_id(context) -> Optional[int]:
    """the profile a download/import is for, or None when it has none."""
    if not isinstance(context, dict):
        return None
    pid = context.get("profile_id")
    if pid:
        try:
            return int(pid)
        except (TypeError, ValueError):
            pass
    for subkey in ("search_result", "original_search_result", "track_info"):
        sub = context.get(subkey)
        if isinstance(sub, dict) and sub.get("profile_id"):
            try:
                return int(sub["profile_id"])
            except (TypeError, ValueError):
                pass
    batch_id = context.get("batch_id")
    if batch_id:
        try:
            from core.runtime_state import download_batches
            batch = download_batches.get(batch_id) or {}
            pid = batch.get("profile_id")
            return int(pid) if pid else None
        except Exception:  # noqa: BLE001 - runtime state not importable in a bare tool
            return None
    return None


def import_owner_id(context) -> Optional[int]:
    """Which library this download belongs to, as decided ONCE at the start.

    The selected directory lives in the Flask session, and by the time a
    download is organised, post-processed and linked there is no request left
    to read it from -- those stages run on worker threads. So the answer is
    stamped on the batch when the download is created and every later stage
    reads it back here, which is also what keeps the five transfer-root call
    sites from disagreeing about where the file went.

    The KEY is the decision: ``library_owner_id: None`` is "the shared library,
    on purpose" and must not fall through to the download's profile. Falls
    back to resolving it live, for a caller that predates the stamp.
    """
    from core.library_scope import BATCH_OWNER_KEY, batch_library_owner, owner_for_new_file

    def _owner(value):
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    if isinstance(context, dict):
        if BATCH_OWNER_KEY in context:
            return _owner(context[BATCH_OWNER_KEY])
        track_info = context.get("track_info")
        if isinstance(track_info, dict) and BATCH_OWNER_KEY in track_info:
            return _owner(track_info[BATCH_OWNER_KEY])
        batch_id = context.get("batch_id")
        if batch_id:
            try:
                from core.runtime_state import download_batches
                batch = download_batches.get(batch_id)
                if isinstance(batch, dict) and BATCH_OWNER_KEY in batch:
                    return batch_library_owner(batch)
            except Exception as exc:  # noqa: BLE001
                logger.debug("batch %s has no library owner stamp: %s", batch_id, exc)
    return owner_for_new_file(import_profile_id(context))


_notified_own_lib_fallback: set[int] = set()


def reset_own_library_fallback_notifications() -> None:
    """Clear notification throttle state (useful for tests and server switches)."""
    _notified_own_lib_fallback.clear()


def library_root_for_profile(profile_id, *, announce: bool = True) -> Optional[str]:
    """the own-library output folder of a profile (docker-resolved), or None
    when the profile is on the shared library.

    announce=False skips the "own library inactive" warning + notification.
    that's for lookups that aren't routing a download (the wishlist asks on
    every removal and would repeat the warning each time)."""
    if not profile_id:
        return None
    try:
        from database.music_database import get_database
        lib = get_database().get_profile_library(int(profile_id))
    except Exception as exc:  # noqa: BLE001 - no db, no own library
        logger.debug("own library lookup failed for profile %s: %s", profile_id, exc)
        return None
    if lib.get("mode") != "own" or not lib.get("root"):
        return None

    from core.library_scope import own_library_supported
    if not own_library_supported():
        if not announce:
            return None
        pid = int(profile_id)
        cm = _get_config_manager()
        getter = getattr(cm, "get_active_media_server", None)
        active_server = getter() if callable(getter) else (getattr(cm, "get", lambda k, d=None: d)("active_media_server", "unknown") or "unknown")
        shared_root = shared_transfer_root()
        logger.warning(
            "[Own Library] Profile %s has an own library configured (%s), "
            "but active media server '%s' does not support own-library isolation. "
            "Routing download to shared folder: %s",
            pid, lib.get("root"), active_server, shared_root
        )
        if pid not in _notified_own_lib_fallback:
            _notified_own_lib_fallback.add(pid)
            try:
                server_display = (active_server or 'this media server').capitalize()
                get_database().add_notifications([{
                    'type': 'warning',
                    'message': (
                        f"Own library is inactive on {server_display}. "
                        f"Downloads for this profile will route to the shared library folder ({shared_root})."
                    ),
                }], profile_id=pid)
            except Exception as notif_err:  # noqa: BLE001
                logger.debug("failed to dispatch own library fallback notification: %s", notif_err)
        return None

    return config_root_path(lib["root"])



def shared_transfer_root() -> str:
    return config_root_path(_get_config_manager().get("soulseek.transfer_path", "./Transfer"), "./Transfer")


def lidarr_root_for_context(context) -> Optional[str]:
    """The folder for a track that came from Lidarr, or None.

    Lidarr has already imported the whole album into its own root folder; the
    copy SoulSync imports is a duplicate when Lidarr's root is the library the
    media server reads. ``lidarr_download.transfer_path`` sends those copies
    somewhere else (a scratch folder) while every other source keeps the
    transfer folder. Empty (the default) changes nothing.

    With ``lidarr_download.import_through_lidarr`` every download goes there:
    Lidarr imports it into its root folder at the end of the batch
    (core.downloads.lidarr_handoff), so that folder is the library's only way in.
    """
    if not isinstance(context, dict):
        return None
    if imports_through_lidarr():
        return lidarr_transfer_root()
    result = context.get('original_search_result') or context.get('search_result') or {}
    if not isinstance(result, dict) or str(result.get('username') or '').lower() != 'lidarr':
        return None
    return lidarr_transfer_root()


def lidarr_transfer_root() -> Optional[str]:
    """``lidarr_download.transfer_path`` in its canonical form, or None when
    unset. The one spelling for every writer, so a staged album bundle and a
    per-track Lidarr download land in the same folder."""
    path = _get_config_manager().get('lidarr_download.transfer_path', '') or ''
    return config_root_path(path) if str(path).strip() else None


def imports_through_lidarr() -> bool:
    """Whether Lidarr imports every download (``lidarr_download.import_through_lidarr``).

    Needs ``lidarr_download.transfer_path``: SoulSync's files wait there for
    Lidarr, which has to read that folder at the same path. Without one the
    setting does nothing, so no download lands in a folder Lidarr was never
    told about.
    """
    # `is True`: a switch, and a stray string ("false") must not turn it on
    cfg = _get_config_manager()
    return cfg.get('lidarr_download.import_through_lidarr', False) is True and lidarr_transfer_root() is not None


def transfer_root_for_context(context) -> str:
    """Where this download's files go.

    The SELECTED directory wins over the profile that started the download: an
    admin who switched the library page to someone else's directory and grabbed
    a track there meant that directory, and the file has to land where it was
    put (E-04). Only with nothing selected does the download's own profile
    decide, and with neither it is the configured transfer folder -- which is
    every download on an install without own directories. A download headed
    for the shared folder whose album matches a secondary library rule
    (core/library_rules.py) goes to that folder instead.
    """
    from core.audiobook_routing import routed_root_for_context
    routed = routed_root_for_context(context) or lidarr_root_for_context(context)
    if routed:
        return routed
    owner = import_owner_id(context)
    if owner is None:
        # a profile whose own library the media server cannot isolate lands in
        # the shared folder -- and is told so, once (#1276)
        from core.library_scope import own_library_supported
        if not own_library_supported():
            library_root_for_profile(import_profile_id(context))
    own = library_root_for_profile(owner)
    if own:
        return own
    # #2332: an album a secondary library rule matches (holiday music, a
    # genre, an album title) goes to that folder instead of the main one
    from core.library_rules import secondary_root_for_context
    return secondary_root_for_context(context) or shared_transfer_root()


# ── reverse lookup: which profile owns a path (#1504) ─────────────────────────
#
# downloads stamp profile_id into the context going forward; maintenance and
# repair tools work backwards from a file already on disk. these helpers answer
# "whose library is this path in" without touching the database rows.

def _own_library_match(path):
    """(profile_id, canonical_root) of the own library containing path, or None.

    Longest-prefix match so nested roots resolve to the innermost owner.
    Returns None for the shared library (and on any DB error — fail closed)."""
    if not path:
        return None
    try:
        from database.music_database import get_database
        profiles = get_database().get_own_library_profiles()
    except Exception:  # noqa: BLE001 - no db, no own libraries
        return None
    if not profiles:
        return None
    norm_path = os.path.normpath(docker_resolve_path(str(path)))
    best = None  # (root_len, profile_id, norm_root)
    for p in profiles:
        root = p.get("root")
        if not root:
            continue
        norm_root = os.path.normpath(config_root_path(root))
        # directory-boundary prefix match: /a/user1 must not match /a/user1-backup
        if norm_path == norm_root or norm_path.startswith(norm_root + os.sep):
            pid = p.get("id")
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                continue
            if best is None or len(norm_root) > best[0]:
                best = (len(norm_root), pid, norm_root)
    if best is None:
        return None
    return (best[1], best[2])


def profile_id_for_path(path) -> Optional[int]:
    """the profile whose own library contains this path, or None for shared.

    Inverse of library_root_for_profile(). Used by maintenance/repair tools
    (#1504) to route operations to the owning profile instead of assuming the
    shared folder. None means shared library — current behavior everywhere."""
    m = _own_library_match(path)
    return m[0] if m else None


def library_containing(path) -> Optional[str]:
    """the own-library root containing this path, or None for shared.

    Used by the cross-library move guard: a maintenance operation must never
    move a file when library_containing(src) != library_containing(dst).
    None == None for two shared-folder paths, so shared-to-shared moves still
    pass the guard."""
    m = _own_library_match(path)
    return m[1] if m else None


def build_simple_download_destination(context, file_path: str):
    """Build the destination path for a simple download into Transfer."""
    context = normalize_import_context(context)
    search_result = context.get("search_result", {}) or {}
    if not isinstance(search_result, dict):
        search_result = {}

    transfer_dir = Path(transfer_root_for_context(context))
    album_name = None
    original_filename = search_result.get("filename", "")
    if "/" in original_filename or "\\" in original_filename:
        path_parts = original_filename.replace("\\", "/").split("/")
        if len(path_parts) >= 2:
            album_name = path_parts[-2]
    if not album_name:
        album_value = search_result.get("album")
        if isinstance(album_value, dict):
            album_name = album_value.get("name", "")
        else:
            album_name = album_value

    filename = Path(file_path).name
    # a file of a release picked from search lands under its album's artist
    # (core/downloads/release_pick), never loose at the library root
    artist_folder = str(search_result.get("artist_folder") or "").strip()
    if artist_folder.lower() in {"unknown", "unknown artist"}:
        artist_folder = ""
    base_dir = transfer_dir / sanitize_filename(artist_folder) if artist_folder else transfer_dir
    if album_name and str(album_name).lower() not in {"unknown", "unknown album", ""}:
        album_name = sanitize_filename(str(album_name))
        # two albums of one name by one artist (self-titled ones) each keep
        # their own folder; the tags still say the album's own name
        album_folder = str(search_result.get("album_folder") or "").strip()
        destination_dir = base_dir / (sanitize_filename(album_folder) if album_folder else album_name)
    else:
        album_name = ""
        destination_dir = base_dir

    destination_dir.mkdir(parents=True, exist_ok=True)
    return destination_dir / filename, album_name, filename


def _truncate_utf8_bytes(value: str, max_bytes: int) -> str:
    """Truncate to at most ``max_bytes`` UTF-8 bytes without splitting a
    code point. M8: filesystems limit names by BYTES (255), so a 200-char
    CJK name (600 bytes) must be cut by byte length, not char count."""
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    truncated = encoded[:max_bytes]
    while truncated:
        try:
            return truncated.decode("utf-8")
        except UnicodeDecodeError:
            truncated = truncated[:-1]
    return value[:1] if value else value


# lookalikes that are legal on windows, smb, macos and linux (#1867, QT3496).
# '"' is left out: it turns into curly quotes by position.
_LOOKALIKES = {
    ":": "\ua789",  # ꞉ modifier letter colon
    "?": "\uff1f",  # ？ fullwidth question mark
    "/": "\u2215",  # ∕ division slash
    "\\": "\u29f5",  # ⧵ reverse solidus operator
    "*": "\u204e",  # ⁎ low asterisk
    "|": "\u2502",  # │ light vertical bar
    "<": "\u2039",  # ‹ single left angle quote
    ">": "\u203a",  # › single right angle quote
}


def unicode_substitution_enabled() -> bool:
    """file_organization.unicode_substitution, off unless turned on."""
    try:
        return bool(_get_config_manager().get("file_organization.unicode_substitution", False))
    except Exception:   # config unavailable → underscores, as always
        return False


def _colon_mode(value) -> str:
    """a stored colon_replacement as naming reads it: one of the video colon
    modes (delete, dash, space_dash_space, smart), anything else underscore."""
    mode = str(value or "").strip().lower()
    return mode if mode in COLON_MODES else "underscore"


def _symbols_mode(value) -> str:
    """a stored illegal_character_replacement as naming reads it: lidarr, or
    underscore for anything else."""
    mode = str(value or "").strip().lower()
    return mode if mode == "lidarr" else "underscore"


def colon_replacement_mode() -> str:
    """file_organization.colon_replacement: underscore unless set to one of
    the video colon modes (delete, dash, space_dash_space, smart)."""
    try:
        mode = _get_config_manager().get("file_organization.colon_replacement", "underscore")
    except Exception:   # config unavailable → underscores, as always
        return "underscore"
    return _colon_mode(mode)


def illegal_character_replacement_mode() -> str:
    """file_organization.illegal_character_replacement: underscore unless
    set to lidarr."""
    try:
        mode = _get_config_manager().get("file_organization.illegal_character_replacement", "underscore")
    except Exception:   # config unavailable → underscores, as always
        return "underscore"
    return _symbols_mode(mode)


def _naming_modes() -> tuple:
    """(lookalikes, colon mode, symbols mode): read once per render and handed
    down, so a render doesn't go back to the config for every value."""
    return unicode_substitution_enabled(), colon_replacement_mode(), illegal_character_replacement_mode()


# lidarr's stand-ins for the forbidden characters. the colon has its own setting.
_LIDARR_CHARACTERS = str.maketrans({
    "\\": "+", "/": "+", "?": "!", "*": "-", "<": "", ">": "", "|": "", '"': "",
})
_FORBIDDEN_RE = re.compile(r'[<>:"/\\|?*]')
# lidarr's FileNameCleanupRegex: a run of one separator character becomes one
_SEPARATOR_RUN_RE = re.compile(r"([- ._])\1+")
# lidarr's TrimSeparatorsRegex: separators at the end of a track-format component
_TRAILING_SEPARATORS_RE = re.compile(r"[- ._]+$")


def _music_colons(text: str, colon: str) -> str:
    """music's colon mode: smart is lidarr's rule, the rest as video has them."""
    return lidarr_smart_colons(text) if colon == "smart" else replace_colons(text, colon)


def _lidarr_component(component: str, artist_folder: bool) -> str:
    """lidarr's cleanup of a finished component: GetArtistFolder's for the artist folder,
    BuildTrackFileName's (trailing separators dropped) for the rest."""
    if artist_folder:
        return _SEPARATOR_RUN_RE.sub(r"\1", component).strip(" .")
    component = _SEPARATOR_RUN_RE.sub(r"\1", component.strip())
    return _TRAILING_SEPARATORS_RE.sub("", component)


def replace_lidarr_characters(name: str) -> str:
    """'AC/DC' → 'AC+DC', 'Why?' → 'Why!', 'Re*Mix' → 'Re-Mix', <>|" dropped."""
    return name.translate(_LIDARR_CHARACTERS)


def lidarr_clean_value(value: str) -> str:
    """one template value cleaned the way lidarr cleans a token: the colon
    mode, the character map, a run of one separator squeezed to one, then
    leading dots/spaces and trailing spaces trimmed. a trailing dot stays
    ('DAMN.'): the folder or file name around it is still sanitized, which
    drops it only where it would end the name. a colon left by the
    underscore colon mode goes the usual way (lookalike or '_')."""
    return _lidarr_clean(value, _naming_modes())


def _lidarr_clean(value: str, modes: tuple) -> str:
    return _lidarr_clean_text(value, modes) or "_"


# lidarr's TrackTitleTrimCharacters
_TRACK_TITLE_TRIM = " .?"


def _lidarr_track_title(title: str, modes: tuple) -> str:
    """a track title as lidarr's GetTrackTitles gives it: trailing ' .?' trimmed, then cleaned."""
    return _lidarr_clean_text(str(title).rstrip(_TRACK_TITLE_TRIM), modes)


def lidarr_track_title(title: str) -> str:
    """``_lidarr_track_title`` with the configured naming modes."""
    return _lidarr_track_title(title, _naming_modes())


def _lidarr_clean_text(value: str, modes: tuple) -> str:
    lookalikes, colon, _symbols = modes
    text = str(value).strip()
    if colon != "underscore":
        text = _music_colons(text, colon)
    text = replace_lidarr_characters(text)
    text = _SEPARATOR_RUN_RE.sub(r"\1", text)
    text = text.lstrip(" .").rstrip(" ")
    return _FORBIDDEN_RE.sub(
        lambda m: _LOOKALIKES.get(m.group(), "_") if lookalikes else "_", text)


def substitute_lookalikes(name: str) -> str:
    """swap windows-forbidden characters for lookalikes instead of '_'.

    'AC/DC' → 'AC∕DC', 'What's Going On?' → 'What's Going On？'. a quote opens
    at the start or after a space or bracket and closes anywhere else. trailing
    dots become one dot leaders ('DAMN.' → 'DAMN․') so windows can't eat them.
    not the fullwidth stop: it is twice as wide and reads as ". " (#1873).
    leading dots are left alone: the caller still strips those (#1129)."""
    out = []
    for i, ch in enumerate(name):
        if ch == '"':
            prev = name[i - 1] if i else " "
            out.append("\u201c" if prev.isspace() or prev in "([{" else "\u201d")
        else:
            out.append(_LOOKALIKES.get(ch, ch))
    text = "".join(out).rstrip()
    body = text.rstrip(".")
    if body.strip(". "):
        text = body + "\u2024" * (len(text) - len(body))
    return text


def sanitize_filename(filename: str) -> str:
    """Sanitize filename for file system compatibility."""
    return _sanitize(filename, _naming_modes())


def _sanitize(filename: str, modes: tuple) -> str:
    lookalikes, colon, symbols = modes
    # the opt-in modes go first; lookalikes and '_' take whatever they leave
    if colon != "underscore":
        filename = _music_colons(filename, colon)
    if symbols == "lidarr":
        filename = replace_lidarr_characters(filename)
    if lookalikes:
        filename = substitute_lookalikes(re.sub(r"\s+", " ", filename).strip())
    sanitized = _FORBIDDEN_RE.sub("_", filename)
    sanitized = re.sub(r"\s+", " ", sanitized).strip()
    # Windows forbids TRAILING dots/spaces; Unix hides anything with a LEADING
    # dot. #1129: "...Baby One More Time" created a dotfile directory that was
    # invisible to `ls` and that Plex/Jellyfin/Navidrome skip entirely, so the
    # album silently vanished from the library. Strip both ends.
    sanitized = sanitized.strip(". ") or "_"
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)", sanitized, re.IGNORECASE):
        sanitized = "_" + sanitized
    # M8: truncate by UTF-8 BYTES (filesystem limits are byte-based), never
    # splitting a code point. Plain [:200] kept 200 CJK chars = 600 bytes.
    return _shorten(sanitized, _NAME_MAX_BYTES)


_NAME_MAX_BYTES = 200


def _shorten(name: str, max_bytes: int) -> str:
    """``name`` when it fits, else cut and given a short hash of the whole name:
    two long names that start the same (a 12 part classical title, a remix
    list) used to cut to one name and land on each other. the same name always
    gets the same hash, so a re-import finds its own file. the cut never ends
    in a space or dot (windows drops those)."""
    if len(name.encode("utf-8")) <= max_bytes:
        return name
    import hashlib
    tag = " ~" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:6]
    head = _truncate_utf8_bytes(name, max_bytes - len(tag)).rstrip(". ")
    return (head or "_") + tag


def _value_cleaner(modes: tuple):
    """how one template value is cleaned under ``modes``."""
    clean = _lidarr_clean if modes[2] == "lidarr" else _sanitize
    return lambda value: clean(value, modes)


def sanitize_context_values(context: dict) -> dict:
    """Sanitize all string values in a template context for path safety."""
    return _sanitize_context(context, _naming_modes())


def _sanitize_context(context: dict, modes: tuple) -> dict:
    clean = _value_cleaner(modes)
    sanitized = {}
    for key, value in context.items():
        if isinstance(value, str) and value:
            sanitized[key] = clean(value)
        else:
            sanitized[key] = value
    return sanitized


def clean_track_title(track_title: str, artist_name: str) -> str:
    """Clean up track title by removing artist prefix and other noise."""
    original = (track_title or "").strip()
    cleaned = original
    cleaned = re.sub(r"^\d{1,2}[\.\s\-]+", "", cleaned)
    artist_pattern = re.escape(artist_name or "") + r"\s*-\s*"
    cleaned = re.sub(f"^{artist_pattern}", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^[A-Za-z0-9\.]+\s*-\s*\d{1,2}\s*-\s*", "", cleaned)
    quality_patterns = [
        r"\s*[\[\(][0-9]+\s*kbps[\]\)]\s*",
        r"\s*[\[\(]flac[\]\)]\s*",
        r"\s*[\[\(]mp3[\]\)]\s*",
    ]
    for pattern in quality_patterns:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^[-\s\.]+", "", cleaned)
    cleaned = re.sub(r"[-\s\.]+$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned if cleaned else original


# A leading track-number prefix is EITHER a zero-padded number (01, 04, 099 — no
# real song title starts with one), OR a plain number followed by a real separator
# AND a space ("3 - ", "12. "). Deliberately NOT a bare "number space word", so it
# leaves "7 Rings", "99 Luftballons", "50 Ways to Leave Your Lover" and
# "1-800-273-8255" untouched, nor "0700h" (the zero-padded number ends with its digits).
_TRACK_NUM_PREFIX_RE = re.compile(r"^\s*(?:0\d{1,2}(?!\d)[\s._)\-]*|\d{1,3}\s*[._)\-]\s+)(?=\S)")


def strip_leading_track_number(title: str) -> str:
    """Conservatively remove a leading track-number prefix from a track title.

    Fixes #890 — files named ``01 - Sun It Rises.flac`` whose stem leaks into the
    title as ``01 - Sun It Rises``, which then never matches the canonical
    ``Sun It Rises`` (false "missing"). Only strips an unambiguous track-number
    prefix; a coincidental leading number that's part of the title is preserved, and
    it never reduces a title to empty or a bare number."""
    s = (title or "").strip()
    if not s:
        return title or ""
    stripped = _TRACK_NUM_PREFIX_RE.sub("", s, count=1).strip()
    # Keep the original if stripping left nothing real — empty, a bare number, or
    # only punctuation (e.g. "01 - " → "-"). A real title has a letter/digit.
    if stripped.isdigit() or not re.search(r"[^\W_]", stripped):
        return s
    return stripped




def _source_labels_eps(source) -> bool:
    """a metadata source with its own EP label. spotify has none: it calls
    singles and EPs both 'single', which is what the track-count split is for.
    an unknown source might be spotify, so it gets the split too."""
    name = str(source or "").strip().lower()
    return bool(name) and not name.startswith("spotify")


_LOCKED_TYPE_DISPLAY = {
    "album": "Album", "ep": "EP", "single": "Single",
    "compilation": "Compilation", "compile": "Compilation",
}


def get_album_type_display(raw_type, track_count, source: str = "", locked: bool = False,
                           total_ms=None) -> str:
    """Return the display form of an album's type for the $albumtype template variable.

    ``locked``: the type is the section the release sat in on the artist
    page, which the user already saw. it's used as-is, no track-count
    guessing, so the folder always matches the section.
    ``total_ms``: the release's runtime when known. a type the source didn't
    give goes by the store rule, so 5 tracks over 44 minutes is an album."""
    raw = (raw_type or "").strip().lower()
    if locked and raw in _LOCKED_TYPE_DISPLAY:
        return _LOCKED_TYPE_DISPLAY[raw]
    try:
        tc = int(track_count or 0)
    except (TypeError, ValueError):
        tc = 0

    if raw in ("compilation", "compile"):
        return "Compilation"
    if raw in ("single", "ep"):
        # a source with its own EP label means what it says: deezer's 5-track
        # 'single' is a single and its 9-track 'ep' an EP, which is also the
        # section the artist page shows them in. re-judging them by track
        # count filed Daft Punk's singles under EP/ and Above & Beyond's EPs
        # under Album/ (discord, SeadogsBooty)
        if _source_labels_eps(source):
            return "EP" if raw == "ep" else "Single"
        # Unknown track count must not collapse to Single: an EP whose count
        # was lost in a handoff kept getting filed as [Single] (#1064). With
        # no count, trust the source's own word.
        if tc <= 0:
            return "EP" if raw == "ep" else "Single"
        if tc <= 3:
            return "Single"
        if tc <= 6:
            return "EP"
        return "Album"

    # 'album', missing, or anything unrecognized: a bare 'album' is the
    # default fallback at every upstream layer (wishlist payloads,
    # album_grouping, import context) — not a signal. Deezer's track-level
    # responses hardcode album_type='album', so trusting it files every
    # Deezer single/EP under Album/. Verify against the track count (and the
    # runtime when known) when we have one; with no count, keep the "Album"
    # default rather than guessing.
    from core.metadata.release_type import release_type_from_shape
    return _LOCKED_TYPE_DISPLAY[release_type_from_shape(tc, total_ms)]


def _named_artist(*values) -> str:
    """the first real artist name among ``values`` (names, artist dicts or
    lists of them), '' when none names one."""
    for value in values:
        if isinstance(value, (list, tuple)):
            name = _named_artist(*value)
        elif isinstance(value, dict):
            name = str(value.get("name") or "").strip()
        else:
            name = str(value or "").strip()
        if name and name.casefold() not in ("unknown artist", "unknown"):
            return name
    return ""


def _first_album_artist_id(album_ctx) -> str:
    artists = album_ctx.get("artists") if isinstance(album_ctx, dict) else None
    first = artists[0] if isinstance(artists, list) and artists else None
    return str(first.get("id") or "").strip() if isinstance(first, dict) else ""


def explicit_flag(value) -> Optional[bool]:
    """True / False when the source said explicit or not, None when it didn't say.

    sources spell it as a bool, 0/1, or apple's trackExplicitness words."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        word = value.strip().lower()
        if word in ("true", "1", "yes", "explicit"):
            return True
        if word in ("false", "0", "no", "notexplicit", "cleaned", "clean"):
            return False
    return None


def album_explicit_flag(album=None, tracks=()) -> Optional[bool]:
    """Is the album explicit? Its own word first, else what its tracks say.

    An album is explicit when any of its tracks is, and clean only when every
    track is known to be. Most sources flag tracks and say nothing about the
    album, so without this an album folder's $explicit had nothing to read
    and always came out empty (#2068). None when nothing is known."""
    own = explicit_flag((album or {}).get("explicit")) if isinstance(album, dict) else None
    if own is not None:
        return own
    flags = [explicit_flag(t.get("explicit")) for t in tracks or () if isinstance(t, dict)]
    if any(flag is True for flag in flags):
        return True
    if flags and all(flag is False for flag in flags):
        return False
    return None


def resolve_album_explicit(album_context, track_info) -> Optional[bool]:
    """The album's flag for a path: the album context's own, else the one the
    batch or import stamped on the track (``_album_explicit``, worked out over
    the whole album). Never the track's own flag: an explicit album has clean
    tracks too, and reading theirs would file one album in two folders."""
    track_info = track_info if isinstance(track_info, dict) else {}
    for value in ((album_context or {}).get("explicit") if isinstance(album_context, dict) else None,
                  (track_info.get("_explicit_album_context") or {}).get("explicit")
                  if isinstance(track_info.get("_explicit_album_context"), dict) else None,
                  track_info.get("_album_explicit")):
        flag = explicit_flag(value)
        if flag is not None:
            return flag
    return None


# longest first: $contentratingfull starts with $contentrating
_CONTENT_RATING_TOKENS = ("contentratingfull", "contentrating", "explicit")


def _content_rating_values(flag: Optional[bool]) -> dict:
    if flag is True:
        return {"explicit": "[E]", "contentrating": "[E]", "contentratingfull": "[Explicit]"}
    if flag is False:
        return {"explicit": "", "contentrating": "[C]", "contentratingfull": "[Clean]"}
    return {"explicit": "", "contentrating": "", "contentratingfull": ""}


def apply_content_rating(template: str, track_explicit=None, album_explicit=None) -> str:
    """Fill $explicit, $contentrating and $contentratingfull (#1860).

    the filename reads the track's flag, folders read the album's: tracks of
    one album can differ, and a per-track value in a folder would split the
    album across two directories. unknown renders nothing, never a guess."""
    if not template or "$" not in template:
        return template
    folder, sep, filename = template.rpartition("/")

    def fill(part, flag):
        values = _content_rating_values(explicit_flag(flag))
        for name in _CONTENT_RATING_TOKENS:
            part = part.replace("${" + name + "}", values[name]).replace("$" + name, values[name])
        return part

    if not sep:
        return fill(template, track_explicit)
    return fill(folder, album_explicit) + sep + fill(filename, track_explicit)


# #1859: what tells same-named artists apart. replaced before $albumartist and
# $artist, which would otherwise eat the front of these names.
_ARTIST_FACT_NAMES = ("disambiguation", "country", "genre", "info", "composite", "clash")
_ARTIST_FACT_RE = re.compile(
    r"\$\{?(?:albumartist|artist)(?:disambiguation|country|genre|info|composite|clash)(?![a-z])")


def apply_artist_facts(template: str, album_artist: str, track_artist: str, context: dict,
                       hold=None) -> str:
    """Fill $albumartist{disambiguation,country,genre,info,composite,clash} and
    the $artist... set for the track artist.

    info is the first of disambiguation, country, genre. composite is the
    disambiguation, else country and genre together ("US Rock"). clash is info, but
    only when another artist in the library has the same name, so unique
    artists keep a plain folder. all of it comes from what enrichment
    stored; an artist the library doesn't know renders nothing. ``hold``
    puts each value in as a render's held mark."""
    return _apply_artist_facts(template, album_artist, track_artist, context, None, hold)


def _apply_artist_facts(template: str, album_artist: str, track_artist: str, context: dict,
                        modes, hold=None) -> str:
    """apply_artist_facts with the render's naming modes (None reads them) and held values."""
    if not template or not _ARTIST_FACT_RE.search(template):
        return template
    from core.imports.artist_facts import artist_facts, composite_chain, info_chain
    preset = context.get("_artist_facts")
    if isinstance(preset, dict):
        # the settings preview's made-up artists (#1868), not the library's
        album = preset.get("album") or {}
        track = preset.get("track") or album
    else:
        album = artist_facts(album_artist, mbid=context.get("_albumartist_mbid"),
                             source=context.get("_albumartist_source"),
                             source_id=context.get("_albumartist_source_id"),
                             album=context.get("album"))
        same = str(track_artist or "").casefold() == str(album_artist or "").casefold()
        track = album if same else artist_facts(track_artist)
    # a fact is a template value, cleaned the way the others are
    clean = _value_cleaner(modes if modes is not None else _naming_modes())
    result = template
    for prefix, facts in (("albumartist", album), ("artist", track)):
        info = info_chain(facts)
        values = {
            "disambiguation": facts.get("disambiguation", ""),
            "country": facts.get("country", ""),
            "genre": facts.get("genre", ""),
            "info": info,
            "composite": composite_chain(facts),
            "clash": info if facts.get("clash") else "",
        }
        for name in _ARTIST_FACT_NAMES:
            value = clean(values[name]) if values[name] else ""
            if hold is not None:
                value = hold(value)
            result = result.replace("${" + prefix + name + "}", value)
            result = re.sub(r"\$" + prefix + name + r"(?![a-z])", lambda _m, v=value: v, result)
    return result


def medium_count(media: Any) -> Optional[int]:
    """the release's media: real entries of its per-disc list (None is a skipped disc)."""
    if not isinstance(media, (list, tuple)):
        return None
    return sum(1 for m in media if m is not None) or None


def is_multi_disc(media: Any, total_discs: Any, disc_number: Any) -> bool:
    """lidarr's rule: the medium count decides; without one, #981 (2+ discs, or disc 2+)."""
    count = medium_count(media)
    if count is not None:
        return count > 1
    return _coerce_int(total_discs, 1) > 1 or _coerce_int(disc_number, 1) > 1


def media_value(media: Any, media_tag: Any, total_discs: Any, disc_number: Any) -> str:
    """$media, uncleaned: empty on one disc, else the disc's format, the MEDIA tag or "Unknown"."""
    if not is_multi_disc(media, total_discs, disc_number):
        return ""
    disc = _coerce_int(disc_number, 1)
    if isinstance(media, (list, tuple)) and disc <= len(media):
        value = str(media[disc - 1] or "").strip()
        if value:
            return value
    return str(media_tag or "").strip() or "Unknown"


def _media_list(value: Any) -> list:
    """per-disc formats as str (None for a skipped disc), [] when there are none."""
    if not isinstance(value, (list, tuple)):
        return []
    # an album context can be a source's raw payload, where "media" is a list of
    # medium dicts (musicbrainz) and not formats: ignore it, don't count it as discs
    if any(isinstance(m, (dict, list, tuple)) for m in value):
        return []
    return [None if m is None else str(m or "").strip() for m in value]


# while the template's own text is tidied, each value is held as one private-use
# character, so the tidy can't reach into it ("-27" keeps its dash)
_HELD_BASE = 0xF0000
_HELD_RE = re.compile("[\U000F0000-\U000FFFFD]")


class _HeldValues:
    def __init__(self):
        self._values: list = []

    def hold(self, value) -> str:
        """``value``'s mark; an empty value gets none, so the tidy still collapses it."""
        value = "" if value is None else str(value)
        if not value:
            return ""
        self._values.append(value)
        return chr(_HELD_BASE + len(self._values) - 1)

    def fill(self, text: str, token: str, value) -> str:
        return text.replace(token, self.hold(value)) if token in text else text

    def put_back(self, text: str) -> str:
        values = self._values

        def value(match):
            index = ord(match.group()) - _HELD_BASE
            return values[index] if index < len(values) else match.group()

        return _HELD_RE.sub(value, text)


def _replace_template_variables(template: str, context: dict, modes=None) -> str:
    held = _HeldValues()
    return held.put_back(_render_template(template, context, modes, held))


def _render_template(template: str, context: dict, modes, held: _HeldValues) -> str:
    """``template`` with its variables filled in as held values and its own text tidied."""
    if modes is None:
        modes = _naming_modes()
    clean_context = _sanitize_context(context, modes)
    # a name resolved below is a template value too, cleaned the same way
    clean_value = _value_cleaner(modes)
    result = apply_content_rating(template, context.get("explicit"), context.get("album_explicit"))
    template = result

    # an empty name is no name: it rendered an empty folder and put the album
    # at the library root (#2023)
    artist_value = clean_context.get("artist") or "Unknown Artist"
    album_artist_value = clean_context.get("albumartist") or artist_value
    # the same name unsanitized: the collab match reads it (the list's names
    # aren't sanitized either), and $albumartistthe moves its article first
    album_artist_raw = str(context.get("albumartist") or context.get("artist") or "Unknown Artist")
    collab_mode = _get_config_manager().get("file_organization.collab_artist_mode", "first")
    if collab_mode == "first" and album_artist_value:
        artists_list = context.get("_artists_list")
        # the album list can be the combined name itself while the track
        # names the primary on its own, or no list splits it at all (#2028)
        primary = collab_primary(
            album_artist_raw, artists_list, context.get("_track_artists_list"),
            known_names=context.get("_collab_known_names") or (), **credit_knowledge())
        if primary:
            # the list's name is raw: unsanitized, a collab album went to
            # "L.A.B." and a solo one to "L.A.B" (#1954), and a "/" in it
            # made an extra folder. the library's name for it when it has
            # another one (#2165)
            album_artist_raw = swap_credit(primary, context.get("_library_names"))
            album_artist_value = clean_value(album_artist_raw)
        elif artists_list and len(artists_list) == 1:
            itunes_artist_id = context.get("_itunes_artist_id")
            if itunes_artist_id and ("," in album_artist_value or " & " in album_artist_value):
                try:
                    resolved_client = _get_itunes_client()
                    if resolved_client and hasattr(resolved_client, "resolve_primary_artist"):
                        resolved = resolved_client.resolve_primary_artist(itunes_artist_id)
                        if resolved and resolved != album_artist_value:
                            album_artist_raw = swap_credit(resolved, context.get("_library_names"))
                            album_artist_value = clean_value(album_artist_raw)
                except Exception as e:
                    logger.debug("resolve primary artist failed: %s", e)

    # $cdnum — smart CD label for multi-disc filenames. Produces "CD01" /
    # "CD02" etc. when the album has 2+ discs, empty string otherwise.
    # Empty output collapses gracefully via the trailing dash cleanup
    # regex below, so single-disc albums don't end up with "CD01" literal
    # in every name.
    _medium_count = medium_count(context.get("media"))
    _total_discs = (_medium_count if _medium_count is not None
                    else _coerce_int(clean_context.get("total_discs", 1), 1))
    _disc_number = _coerce_int(clean_context.get("disc_number", 1), 1)
    _multi_disc = is_multi_disc(context.get("media"), _total_discs, _disc_number)
    cdnum_value = f"CD{_disc_number:02d}" if _total_discs > 1 else ""
    _media_raw = media_value(context.get("media"), context.get("media_tag"),
                             _total_discs, _disc_number)
    media_value_clean = clean_value(_media_raw) if _media_raw else ""
    _track_number = clean_context.get("track_number", 1)
    track_value = (
        "00" if type(_track_number) is int and _track_number == 0
        else f"{_coerce_int(_track_number, 1):02d}"
    )

    album_artist_letter_value = artist_letter(album_artist_value)
    # lidarr's order: the article moves on the raw name, then it's cleaned.
    # only worked out for a template that asks for it
    uses_the = "albumartistthe" in template
    if uses_the:
        _album_artist_the = title_the(album_artist_raw)
        album_artist_the_value = clean_value(_album_artist_the)
        album_artist_the_letter_value = artist_letter(
            _album_artist_the, lidarr=True, lidarr_table=modes[2] == "lidarr")
    has_albumartist_in_template = bool(re.search(r"\$(?:\{albumartist\}|albumartist(?![a-zA-Z0-9_]))", template))
    has_artist_in_template = bool(re.search(r"\$(?:\{artist\}|artist(?![a-zA-Z0-9_]))", template))

    if has_albumartist_in_template:
        letter_artist_name = album_artist_value
    elif has_artist_in_template:
        letter_artist_name = clean_context.get("artist", "U")
    elif clean_context.get("albumartist") and not is_various_artists_name(album_artist_value):
        letter_artist_name = album_artist_value
    else:
        letter_artist_name = clean_context.get("artist", "U")
    artist_letter_value = artist_letter(letter_artist_name)

    title_value = clean_context.get("title", "Unknown Track")
    raw_title = context.get("title")
    if modes[2] == "lidarr" and isinstance(raw_title, str) and raw_title:
        title_value = _lidarr_track_title(raw_title, modes)

    # the name the library knows the album artist by: the raw one, since the
    # sanitized folder name ("AC_DC") isn't what the artists table holds
    _facts_album_artist = (
        str(context.get("albumartist") or context.get("artist") or "")
        if album_artist_value == clean_context.get("albumartist") else album_artist_value)
    result = _apply_artist_facts(result, _facts_album_artist, context.get("artist"), context, modes,
                                  held.hold)

    bracket_map = {
        "albumartist": album_artist_value,
        "albumartistletter": album_artist_letter_value,
        **({"albumartistthe": album_artist_the_value,
            "albumartisttheletter": album_artist_the_letter_value} if uses_the else {}),
        "albumtype": clean_context.get("albumtype", "Album"),
        "atypes": clean_context.get("atypes", ""),
        "playlist": clean_context.get("playlist_name", ""),
        "artistletter": artist_letter_value,
        "artist": artist_value,
        "album": clean_context.get("album", "Unknown Album"),
        "title": title_value,
        "track": track_value,
        "cdnum": cdnum_value,
        # #981: ${disc}/${discnum} vanish on single-disc albums, matching ${cdnum}
        # (a track on disc 2+ still shows even if total_discs wasn't populated).
        "disc": (str(_disc_number) if _multi_disc else ""),
        "discnum": (str(_disc_number) if _multi_disc else ""),
        "discalways": f"{_disc_number:02d}",
        "discnumalways": str(_disc_number),
        "year": str(clean_context.get("year", "")),
        "date": str(clean_context.get("date") or clean_context.get("year", "")),
        "quality": clean_context.get("quality", ""),
        "disambiguation": clean_context.get("disambiguation", ""),
        # #1536: the RECORDING's disambiguation, distinct from the album's
        # $disambiguation above. Lets a filename tell "Song (acoustic)"
        # from the album version.
        "track_disambiguation": clean_context.get("track_disambiguation", ""),
        # Record label (MusicBrainz label-info, first named label). Empty
        # when the source didn't provide one; the folder cleanup below
        # drops the empty segment like any other unset variable.
        "label": clean_context.get("label", ""),
        # the disc's medium format; vanishes on a single-disc album like $disc
        "media": media_value_clean,
    }
    for var_name, val in bracket_map.items():
        result = held.fill(result, "${" + var_name + "}", val)

    # $discalways / $discnumalways: the disc number on EVERY album, one disc
    # or five. $disc and $discnum drop out on a single-disc album (#981, so
    # nobody gets "01-" stamped on every file), which is wrong for someone who
    # wants every file named 01-06 the same way (#2044). both start with
    # $disc, so they go first, here, before anything can eat that prefix.
    result = held.fill(result, "$discnumalways", str(_disc_number))
    result = held.fill(result, "$discalways", f"{_disc_number:02d}")

    result = held.fill(result, "$disambiguation", clean_context.get("disambiguation", ""))
    result = held.fill(result, "$label", clean_context.get("label", ""))
    # no other variable starts with $media or is a prefix of it
    result = held.fill(result, "$media", media_value_clean)
    # $albumartisttheletter, $albumartistthe and $albumartistletter must
    # replace before $albumartist (longest-prefix-first)
    if uses_the:
        result = held.fill(result, "$albumartisttheletter", album_artist_the_letter_value)
        result = held.fill(result, "$albumartistthe", album_artist_the_value)
    result = held.fill(result, "$albumartistletter", album_artist_letter_value)
    result = held.fill(result, "$albumartist", album_artist_value)
    result = held.fill(result, "$albumtype", clean_context.get("albumtype", "Album"))
    # Order is not load-bearing here — "$atypes" and "$album" share only "$a",
    # so neither can consume the other. ($albumtype above genuinely does start
    # with $album, which is why THAT one has to come first.)
    result = held.fill(result, "$atypes", clean_context.get("atypes", ""))
    result = held.fill(result, "$playlist", clean_context.get("playlist_name", ""))
    result = held.fill(result, "$artistletter", artist_letter_value)
    result = held.fill(result, "$artist", artist_value)
    result = held.fill(result, "$album", clean_context.get("album", "Unknown Album"))
    result = held.fill(result, "$title", title_value)
    # $track_disambiguation must replace before $track: it starts with $track,
    # so the shorter replace would otherwise eat its prefix (longest-prefix-first,
    # same rule the $cdnum/$track pair below follows).
    result = held.fill(result, "$track_disambiguation", clean_context.get("track_disambiguation", ""))
    # $cdnum must replace before $track to follow the longest-prefix-first
    # rule used throughout this function (no current $c* var collides, but
    # ordering matches the web_server.py path-builder for parity).
    result = held.fill(result, "$cdnum", cdnum_value)
    result = held.fill(result, "$track", track_value)
    result = held.fill(result, "$year", str(clean_context.get("year", "")))
    # #3001: a caller that only knows the year still dates the folder
    result = held.fill(result, "$date", str(clean_context.get("date") or clean_context.get("year", "")))

    result = re.sub(r"\s+", " ", result)
    result = re.sub(r"\s*-\s*-\s*", " - ", result)
    result = result.strip()
    return result


# $album as its own token, not the front of $albumartist / $albumtype.
_ALBUM_TOKEN_RE = re.compile(r"\$\{album\}|\$album(?!artist|type)")


def album_name_carries(album_name: str, disambiguation: str) -> bool:
    """Does the album name already say it? whole words, so "live" isn't in "alive"."""
    disambiguation = (disambiguation or "").strip()
    return bool(disambiguation) and re.search(
        r"(?<!\w)" + re.escape(disambiguation) + r"(?!\w)", album_name or "", re.IGNORECASE,
    ) is not None


def with_disambiguation(template: str, disambiguation: str, album_name: str = "") -> str:
    """Give the album folder the release's disambiguation when the template doesn't.

    Callers gate this behind ``file_organization.auto_disambiguation`` (#1352):
    it only runs when the user left the automatic suffix on.

    two releases can share a title, artist and release group and differ only by
    musicbrainz's disambiguation ("baby punk version"). without it in the folder
    they land in one directory and their same-named tracks collide (#1299). so
    the suffix goes on after the last $album in the folder part, unless the
    template already places $disambiguation itself or the album name already
    carries it. no disambiguation means the template comes back untouched.
    """
    disambiguation = (disambiguation or "").strip()
    if not disambiguation or not template:
        return template
    if "$disambiguation" in template or "${disambiguation}" in template:
        return template
    if album_name_carries(album_name, disambiguation):
        return template
    folder, sep, filename = template.rpartition("/")
    if not sep:
        return template
    matches = list(_ALBUM_TOKEN_RE.finditer(folder))
    if not matches:
        return template
    end = matches[-1].end()
    return folder[:end] + " ($disambiguation)" + folder[end:] + sep + filename


# $title as its own token, not the front of $track_disambiguation.
_TITLE_TOKEN_RE = re.compile(r"\$\{title\}|\$title(?![\w])")


def with_track_disambiguation(template: str, track_disambiguation: str, track_title: str = "") -> str:
    """Give the filename the recording's disambiguation when the template doesn't.

    Track-level mirror of ``with_disambiguation`` (#1536): two recordings can
    share a title and differ only by musicbrainz's recording disambiguation
    ("acoustic", "live"). Without it in the filename they land on the same
    name and collide. So the suffix goes on after the last $title in the
    filename part, unless the template already places $track_disambiguation
    itself or the track title already carries it. No disambiguation, or no
    $title token to hang it on, means the template comes back untouched.

    Callers gate this behind ``file_organization.auto_disambiguation`` just
    like the album-level suffix.
    """
    track_disambiguation = (track_disambiguation or "").strip()
    if not track_disambiguation or not template:
        return template
    if "$track_disambiguation" in template or "${track_disambiguation}" in template:
        return template
    if album_name_carries(track_title, track_disambiguation):
        return template
    folder, sep, filename = template.rpartition("/")
    if not sep:
        folder, filename = "", template
    matches = list(_TITLE_TOKEN_RE.finditer(filename))
    if not matches:
        return template
    end = matches[-1].end()
    new_filename = filename[:end] + " ($track_disambiguation)" + filename[end:]
    return folder + sep + new_filename if sep else new_filename


def _auto_disambiguation_enabled() -> bool:
    """Should the album folder get the release's disambiguation unasked?

    #1352: ``with_disambiguation`` rewrites the user's template to keep
    same-named releases in their own folders (#1299). That rewrite is only
    wanted when the user opts in — otherwise the template is respected
    exactly and $disambiguation renders only where explicitly placed.
    Default True: existing installs keep the #1299 behavior.
    """
    try:
        return bool(_get_config_manager().get("file_organization.auto_disambiguation", True))
    except Exception:
        return True


def apply_path_template(template: str, context: dict) -> str:
    """Apply a template to build a path string."""
    return _replace_template_variables(template, context)


# A folder segment that carried nothing but a disc label ("Disc $discnum") has
# to disappear on a single-disc album — leaving a literal "Disc" folder behind
# would silently collapse every disc of a release into one directory.
_DANGLING_DISC_LABEL_RE = re.compile(
    r"^(disc|disk|cd|volume|vol)\s*[.\-\u2013\u2014:]?\s*$", re.IGNORECASE)


def template_uses_disc_variable(template: str) -> bool:
    """Does ``template`` place the disc anywhere, in any of its spellings?

    Must be asked of the RAW template. ``${disc}``, ``${discnum}`` and ``$cdnum``
    are substituted globally, before the rendered path is split into segments, so
    a per-segment look for "$disc" sees only the bare forms and misses the rest.
    """
    return any(token in (template or "")
               for token in ("$disc", "$cdnum", "${disc", "${cdnum"))


def template_uses_disc_family(template: str) -> bool:
    """the disc variables or ``$media``: all vanish on one disc, with a dangling label.
    ``$media`` alone doesn't place the disc, so it keeps the automatic disc folder."""
    return template_uses_disc_variable(template) or any(
        token in (template or "") for token in ("$media", "${media"))


def auto_disc_folder(template: str, total_discs: int, disc_number: int, disc_label: str) -> str:
    """the "Disc 2" folder added under a multi-disc album, or "" when the album
    has one disc, automatic disc folders are off, or the template places the disc itself."""
    if disc_label == "none" or total_discs <= 1 or template_uses_disc_variable(template):
        return ""
    return f"{disc_label} {disc_number}"


def template_keeps_discs_in_one_folder(template: str) -> bool:
    """Do all discs of an album share one folder under ``template``?

    True when the disc is placed in the file name and in no folder segment, so
    neither a "$disc" folder nor the auto "Disc N" folder splits the album. A
    ``$media`` folder splits discs of different formats.
    Asked of the RAW template, like ``template_uses_disc_variable``.
    """
    parts = (template or "").replace("\\", "/").split("/")
    return (template_uses_disc_variable(parts[-1])
            and not any(template_uses_disc_family(p) for p in parts[:-1]))


def looks_like_disc_folder(folder: str, disc_label: str = "Disc") -> bool:
    """is this a per-disc folder ("Disc 1", "CD02", the user's own disc label)?"""
    name = os.path.basename(os.path.normpath(folder or ""))
    match = re.match(r"^(.*?)[\s._-]*\d+$", name)
    if not match:
        return False
    labels = {"disc", "disk", "cd", (disc_label or "").strip().casefold()} - {""}
    return match.group(1).strip().casefold() in labels


_ALBUM_QUALITY_PINS: dict = {}
_ALBUM_QUALITY_PINS_MAX = 2000
_album_quality_lock = threading.Lock()


def pin_album_quality(album_key, quality: str) -> str:
    """the quality an album's folder uses for ``$quality``.

    the first track of an album to land pins it, and every later track of the
    same album gets the same value, so one album never splits across a
    ``FLAC 16bit`` and a ``FLAC 24bit`` folder when its tracks differ. across
    restarts the existing album folder reuse (#829) keeps later tracks in the
    folder the first ones made."""
    quality = str(quality or "")
    if not album_key or not quality:
        return quality
    with _album_quality_lock:
        pinned = _ALBUM_QUALITY_PINS.get(album_key)
        if pinned:
            return pinned
        if len(_ALBUM_QUALITY_PINS) >= _ALBUM_QUALITY_PINS_MAX:
            _ALBUM_QUALITY_PINS.pop(next(iter(_ALBUM_QUALITY_PINS)))
        _ALBUM_QUALITY_PINS[album_key] = quality
        return quality


def _folder_quality_template(template: str) -> str:
    """``${quality}`` in a folder becomes ``$quality`` so the folder pass gives
    it the album's quality, not the one file's."""
    parts = template.split("/")
    if len(parts) < 2 or "${quality}" not in template:
        return template
    return "/".join([p.replace("${quality}", "$quality") for p in parts[:-1]] + parts[-1:])


def _tidy_empty_values(text: str, leading_dash: bool = True) -> str:
    """drop what empty variables leave: empty brackets, edge dashes, runs of spaces."""
    text = re.sub(r"\s*\[\s*\]", "", text)
    text = re.sub(r"\s*\(\s*\)", "", text)
    text = re.sub(r"\s*\{\s*\}", "", text)
    text = re.sub(r"\s*-\s*$", "", text)
    if leading_dash:
        text = re.sub(r"^\s*-\s*", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _clean_folder_segment(part: str, disc_value: str, disc_value_raw: str,
                          template_has_disc: bool = False,
                          quality_value: str = "",
                          held: Optional[_HeldValues] = None,
                          lidarr: Optional[bool] = None) -> str:
    """Resolve one FOLDER segment of a rendered path template.

    ``$quality`` used to be stripped here as filename-only, so
    ``$album. $quality/$track`` gave a folder with no quality (hrk_hrk). it now
    takes the album's quality (``album_quality``, pinned so every track of one
    album lands in one folder). ``$disc`` and ``$discnum`` used to be stripped
    alongside it, undocumented — so a user asking for a disc folder
    got the folder silently deleted from their path, while ``$cdnum`` and the
    ``${...}`` bracket forms (substituted globally, before the path is split)
    worked. Same family of variables, three different behaviours. They now
    substitute here exactly as they do in the filename, and resolve to the empty
    string on a single-disc album — the ``$cdnum`` rule all along (#981).

    ``$cdnum`` is already gone by this point; the replace is kept as a no-op
    guard so a future change to the global pass cannot leak a raw token into a
    directory name. ``held`` is the render's held values, put back at the end.
    ``lidarr``: lidarr's component cleanup, True for an artist folder, False for others.
    """
    if held is None:
        held = _HeldValues()
    had_disc_var = template_has_disc or "$discnum" in part or "$disc" in part
    part = held.fill(part, "$quality", quality_value)
    part = held.fill(part, "$discnum", disc_value_raw)
    part = held.fill(part, "$disc", disc_value)
    part = part.replace("$cdnum", "")
    # Same no-op guard, same reason: $atypes is substituted in the global pass
    # above, and a raw token leaking into a directory name is the failure worth
    # spending one replace to prevent.
    part = part.replace("$atypes", "")
    part = _tidy_empty_values(part)
    if had_disc_var and not disc_value_raw and _DANGLING_DISC_LABEL_RE.match(part):
        return ""
    part = held.put_back(part)
    if lidarr is not None:
        part = _lidarr_component(part, lidarr)
    return part


def _split_rendered_path(full_path: str, context: dict, held: _HeldValues,
                         template_has_disc: bool, modes: tuple,
                         template: str = "") -> tuple[str, str]:
    """(folder, file name) of a rendered path whose values are still held. ``template``
    tells lidarr-style symbols which folders are artist-only."""
    folder_quality = context.get("album_quality") or context.get("quality", "")
    quality_value = context.get("quality", "")
    disc_number = _coerce_int(context.get("disc_number", 1), 1)
    # #981: $disc/$discnum are empty on single-disc albums, same as $cdnum — a
    # single-disc album shouldn't stamp "01-" on every filename. Multi-disc is
    # either 2+ total discs OR a track that's itself on disc 2+ (so a known disc-3
    # track still shows even if total_discs wasn't populated); a per-disc media
    # list's medium count overrides both. The leading-dash cleanup below drops
    # the orphaned separator (e.g. "$disc-$track" -> "$track").
    _multi_disc = is_multi_disc(context.get("media"), context.get("total_discs", 1), disc_number)
    disc_value = f"{disc_number:02d}" if _multi_disc else ""
    disc_value_raw = str(disc_number) if _multi_disc else ""

    lidarr = modes[2] == "lidarr"

    def file_name(name: str, leading_dash: bool) -> str:
        name = held.fill(name, "$quality", quality_value)
        name = held.fill(name, "$discnum", disc_value_raw)
        name = held.fill(name, "$disc", disc_value)
        name = held.put_back(_tidy_empty_values(name, leading_dash))
        if lidarr:
            name = _lidarr_component(name, artist_folder=False)
        return _sanitize(name, modes)

    path_parts = full_path.split("/")
    if len(path_parts) > 1:
        template_parts = template.split("/")
        if len(template_parts) != len(path_parts):
            template_parts = [""] * len(path_parts)
        cleaned_folders = []
        for part, template_part in zip(path_parts[:-1], template_parts[:-1], strict=True):
            trim = _is_artist_folder(template_part) if lidarr else None
            part = _clean_folder_segment(part, disc_value, disc_value_raw,
                                         template_has_disc, folder_quality, held, trim)
            if part:
                cleaned_folders.append(part)
        sanitized_folders = [_sanitize(part, modes) for part in cleaned_folders]
        folder_path = os.path.join(*sanitized_folders) if sanitized_folders else ""
        # Leading dash cleanup — lets $cdnum at the start of a filename
        # cleanly disappear on single-disc albums (empty-value case).
        return folder_path, file_name(path_parts[-1], leading_dash=True)

    return "", file_name(full_path, leading_dash=False)


def get_file_path_from_template_raw(template: str, context: dict) -> tuple[str, str]:
    """Build file path using a user-provided template string directly."""
    # #1352: the auto-suffix rewrites the template; only do it when enabled.
    if _auto_disambiguation_enabled():
        template = with_disambiguation(template, context.get("disambiguation", ""), context.get("album", ""))
        # #1536: same for the recording's disambiguation on the filename.
        template = with_track_disambiguation(
            template, context.get("track_disambiguation", ""), context.get("title", ""))
    _template_has_disc = template_uses_disc_family(template)
    template = _folder_quality_template(template)
    # the naming modes, read once for the values, the folders and the name
    modes = _naming_modes()
    held = _HeldValues()
    full_path = _render_template(template, context, modes, held)
    return _split_rendered_path(full_path, context, held, _template_has_disc, modes, template)


_ARTIST_TOKEN_RE = re.compile(r"\$\{(?:album)?artist[a-z]*\}|\$(?:album)?artist[a-z]*")


def _is_artist_folder(segment: str) -> bool:
    """is this template folder only artist variables and fixed text?"""
    return bool(_ARTIST_TOKEN_RE.search(segment)) and "$" not in _ARTIST_TOKEN_RE.sub("", segment)


def artist_folder_names(artist_name: str) -> set:
    """Every folder name the path templates give this artist.

    auto-import reads the artist off the folder an album sits in. a folder the
    template named ("Nirvana (UK)", "AC_DC") says nothing new about who the
    artist is, so the import has to know its own handwriting (#2045)."""
    name = str(artist_name or "").strip()
    if not name:
        return set()
    names = {sanitize_filename(name)}
    try:
        templates = _get_config_manager().get("file_organization.templates", {}) or {}
    except Exception:
        templates = {}
    seen = set()
    for template in templates.values():
        if not isinstance(template, str):
            continue
        for segment in template.replace("\\", "/").split("/")[:-1]:
            if segment in seen:
                continue
            seen.add(segment)
            if not _is_artist_folder(segment):
                continue
            try:
                folder, _file = get_file_path_from_template_raw(
                    segment + "/x", {"artist": name, "albumartist": name})
            except Exception as e:
                logger.debug("artist folder render failed for %r: %s", segment, e)
                continue
            if folder:
                names.add(folder)
    return names


_SINGLE_PATH_DEFAULTS = frozenset({
    "$albumartist/$albumartist - $title/$title",
    "$artist/$artist - $title/$title",
})


def is_single_path_customized() -> bool:
    """Has the user actually customized the Single Path template?

    Explicitly-typed singles are routed through ``album_path`` (so $albumtype
    in the ALBUM template keeps working), which silently ignores a customized
    ``single_path``. A stored template that is empty or one of the known
    defaults means "not customized" — anything else is the user's explicit
    choice and must win for singles.
    """
    try:
        templates = _get_config_manager().get("file_organization.templates", {}) or {}
    except Exception:
        return False
    template = str(templates.get("single_path") or "").strip()
    return bool(template) and template not in _SINGLE_PATH_DEFAULTS


def get_file_path_from_template(context: dict, template_type: str = "album_path") -> tuple[str, str]:
    """Build complete file path using configured templates."""
    if not _get_config_manager().get("file_organization.enabled", True):
        return None, None

    templates = _get_config_manager().get("file_organization.templates", {})
    template = templates.get(template_type)
    # The settings page used to seed the singles input with this exact string
    # and Save persisted it — so most installs carry the old default without
    # ever having customized anything. A stored value that IS the old default
    # upgrades to the new one (same pattern as the YouTube template upgrade);
    # anything the user actually edited is untouched.
    if template_type == "single_path" and template == "$artist/$artist - $title/$title":
        template = None
    if not template:
        default_templates = {
            "album_path": "$albumartist/$albumartist - $album/$track - $title",
            # $albumartist, not $artist, for the FOLDER identity: only
            # $albumartist honors the Collaborative Album Artist setting, so a
            # multi-artist single ("A, B & C") files under its main artist when
            # the mode is 'first' (TheHomeGuy). For single-artist tracks the two
            # are identical; users with a CUSTOM template are untouched.
            "single_path": "$albumartist/$albumartist - $title/$title",
            "compilation_path": "Compilations/$album/$track - $artist - $title",
            "playlist_path": "$playlist/$artist - $title",
        }
        template = default_templates.get(template_type, "$artist/$album/$track - $title")

    # #1352: the auto-suffix rewrites the template; only do it when enabled.
    if _auto_disambiguation_enabled():
        template = with_disambiguation(template, context.get("disambiguation", ""), context.get("album", ""))
        # #1536: same for the recording's disambiguation on the filename.
        template = with_track_disambiguation(
            template, context.get("track_disambiguation", ""), context.get("title", ""))
    _template_has_disc = template_uses_disc_family(template)
    template = _folder_quality_template(template)
    # the naming modes, read once for the values, the folders and the name
    modes = _naming_modes()
    held = _HeldValues()
    full_path = _render_template(template, context, modes, held)
    return _split_rendered_path(full_path, context, held, _template_has_disc, modes, template)


def _max_disc_number(album_tracks: Any) -> int:
    items = []
    if isinstance(album_tracks, dict):
        items = album_tracks.get("items") or album_tracks.get("tracks") or []
    elif isinstance(album_tracks, list):
        items = album_tracks

    max_disc = 1
    for track in items:
        if not isinstance(track, dict):
            continue
        try:
            disc_number = int(track.get("disc_number", 1) or 1)
        except (TypeError, ValueError):
            disc_number = 1
        if disc_number > max_disc:
            max_disc = disc_number
    return max_disc


def _coerce_int(value: Any, default: int = 1) -> int:
    try:
        coerced = int(value)
    except (TypeError, ValueError):
        return default
    return coerced if coerced > 0 else default


def _reachable_original_file(original_path: Any) -> str | None:
    """An enhance/upgrade's existing library file AS THIS PROCESS SEES IT, or ``None``.

    ``None`` means "do not replace in place": either the recorded path can't be
    mapped onto anything this process can see, or its folder no longer exists.
    The caller then builds the normal template destination (#1109) instead of
    trying to ``makedirs`` a media-server-only root such as ``/music``.

    Returns the resolved FILE, not just its folder, because the caller needs
    both halves of the destination to come from the SAME candidate. It used to
    return only the parent, leaving the caller to rebuild the filename from the
    RECORDED path with ``os.path.basename`` — which does not split backslashes
    on posix. A library scanned on Windows (``\\\\server\\share\\...``) while
    SoulSync runs in Linux therefore produced a destination whose "filename"
    was the entire recorded path, and every upgrade died on the move (#1215).
    The resolver already normalizes separators; keeping its answer whole is the
    fix.

    Note this only ever RETURNS an existing file — it never creates anything.
    That is the whole point: the old behaviour created the media server's path
    inside the container.
    """
    if not isinstance(original_path, str) or not original_path.strip():
        return None
    candidates = [original_path]
    try:
        from core.library.path_resolver import resolve_library_file_path
        resolved = resolve_library_file_path(
            original_path, config_manager=_get_config_manager())
        if resolved:
            candidates.append(resolved)
    except Exception as exc:  # noqa: BLE001 - resolution is best-effort
        logger.debug("[Enhance] library path resolution failed for %r: %s",
                     original_path, exc)
    roots = _configured_root_dirs()
    for candidate in candidates:
        parent = os.path.dirname(candidate)
        if not parent or not os.path.isdir(parent):
            continue
        # A ROOT is not an album folder. When the recorded file sits loose in
        # the Transfer/download root or a library root, that root exists, so
        # "replace in place" would drop the upgrade straight back into the root
        # — the exact symptom #1109 was reported as. Falling through to the
        # template files it under Artist/Album instead, and the retirement step
        # then removes the loose original.
        if os.path.normpath(parent) in roots:
            logger.debug(
                "[Enhance] original sits in a library root (%s) — filing the "
                "upgrade by template instead of replacing in place", parent)
            continue
        return candidate
    return None


def _configured_root_dirs() -> set[str]:
    """Normalized roots that must never be treated as an album folder."""
    roots: set[str] = set()
    try:
        cfg = _get_config_manager()
        raw = [cfg.get("soulseek.transfer_path", "./Transfer"),
               cfg.get("soulseek.download_path", "./downloads")]
        music_paths = cfg.get("library.music_paths", []) or []
        if isinstance(music_paths, str):
            music_paths = [music_paths]
        raw.extend(music_paths)
        for value in raw:
            if isinstance(value, str) and value.strip():
                roots.add(config_root_path(value))
    except Exception as exc:  # noqa: BLE001 - a missing config must not block the upgrade
        logger.debug("[Enhance] could not read the configured roots: %s", exc)
    return roots


def _artist_identity(artist_context, source) -> dict:
    """the ids that pin down which library artist this is (#1859)."""
    if not isinstance(artist_context, dict):
        return {}
    return {
        "_albumartist_mbid": str(artist_context.get("musicbrainz_id") or ""),
        "_albumartist_source": str(source or ""),
        "_albumartist_source_id": str(artist_context.get("id") or ""),
    }


def _explicit_artist_overruled(context, original_search, track_info, album_context, explicit):
    """``(album artist, artists)`` when the track's own album artist outranks
    the explicit artist context, the same answer the ALBUMARTIST tag takes
    (core.metadata.source.album_artist_override). None otherwise, and when
    there is no explicit context at all."""
    if not ((isinstance(explicit, dict) and explicit.get("name"))
            or (isinstance(explicit, str) and explicit)):
        return None
    try:
        from core.metadata.source import album_artist_override, evaluate_batch_album_distrust
        verdict = context.get("_batch_album_distrust_verdict") if isinstance(context, dict) else None
        if not (isinstance(verdict, dict) and "distrusted" in verdict):
            verdict = evaluate_batch_album_distrust(original_search, track_info, album_context, explicit)
        override = album_artist_override(verdict)
    except Exception as exc:  # noqa: BLE001 - the explicit context names the folder as before
        logger.debug("album artist override check failed: %s", exc)
        return None
    if not override:
        return None
    name, artists = override
    return name, (artists if isinstance(artists, list) and artists else None)


def _with_library_names(template_context: dict, context, artist_context) -> None:
    """name the folder after the library artist the download belongs to
    (#2165): the source can call them "Machine Gun Kelly" while the library,
    which finds them by id, calls them "mgk". only whole credits change, so a
    feature keeps its own name."""
    names = library_names(context, artist_context)
    if not names:
        return
    template_context["_library_names"] = names
    for key in ("artist", "albumartist"):
        template_context[key] = swap_credit(template_context.get(key), names)


def exact_upload_path(context, path: str) -> str:
    """``path`` with ``[<soundcloud id>]`` on its file stem when the import is
    an exact soundcloud upload (core/wishlist/soundcloud_exact), else as it is.
    the upload is tagged with the original's names, so every template would
    otherwise file it on the original's own path. idempotent."""
    from core.wishlist.soundcloud_exact import exact_id_of, sc_id_of
    info = get_import_track_info(normalize_import_context(context)) if isinstance(context, dict) else None
    sc_id = sc_id_of(exact_id_of(info))
    if not sc_id or not path:
        return path
    stem, ext = os.path.splitext(path)
    suffix = f" [{sc_id}]"
    return path if stem.endswith(suffix) else f"{stem}{suffix}{ext}"


def build_final_path_for_track(context, artist_context, album_info, file_ext, create_dirs: bool = True):
    """Shared path builder used by both post-processing and verification.
    An exact soundcloud upload's path carries its id (``exact_upload_path``)."""
    final_path, is_replace = _template_final_path(context, artist_context, album_info, file_ext,
                                                  create_dirs=create_dirs)
    return exact_upload_path(context, final_path), is_replace


def _template_final_path(context, artist_context, album_info, file_ext, create_dirs: bool = True):
    """The template destination behind ``build_final_path_for_track``.

    ``create_dirs`` gates the directory-creation side effects. The download
    import flow leaves it True (it's about to write the file there). The
    library-reorganize PREVIEW passes False so a dry run can compute the exact
    destination path WITHOUT physically creating the folder — fixes #767 (dry
    run was leaving empty destination folders behind)."""
    _real_makedirs = os.makedirs

    def _ensure_dir(path, **_kw):
        if create_dirs:
            _real_makedirs(path, exist_ok=True)

    context = normalize_import_context(context)
    transfer_dir = transfer_root_for_context(context)
    track_info = get_import_track_info(context)
    original_search = get_import_original_search(context)
    album_context = get_import_context_album(context)
    source = get_import_source(context)
    artist_name = extract_artist_name(artist_context)

    # R4F3: when the batch album context was distrusted (verdict stashed on
    # the context by pipeline.py before filing), the stranger's album
    # identity must not shape the filing path. Substitute the track's own
    # album year/type/artist at the read sites below. The album NAME is left
    # alone — it may be unrecoverable (the honest #1567 limit) — but the
    # file is now filed under the track's own artist, not the stranger's,
    # and never under the stranger's year or a poisoned Compilations/ type.
    _path_distrusted = bool(
        isinstance(context, dict) and context.get("_batch_album_distrusted"))
    _path_own_album = (
        (context.get("_track_own_provider_album") or {})
        if isinstance(context, dict) else {})
    _path_own_artist = ""
    _path_own_artists = (
        (context.get("_track_own_artist_display_names") or [])
        if isinstance(context, dict) else [])
    if _path_own_artists and _path_own_artists[0]:
        _path_own_artist = str(_path_own_artists[0])
    if _path_distrusted and _path_own_artist:
        artist_name = _path_own_artist

    source_info = track_info.get("source_info") or {}
    if isinstance(source_info, str):
        try:
            source_info = json.loads(source_info)
        except (json.JSONDecodeError, TypeError):
            source_info = {}
    if not isinstance(source_info, dict):
        source_info = {}
    replace_original = source_info.get("enhance") or source_info.get("job") == "quality_upgrade"
    if replace_original and source_info.get("original_file_path"):
        original_file = _reachable_original_file(source_info["original_file_path"])
        if original_file:
            # Folder AND stem from the resolved file, swapping only the
            # extension. Splitting the RECORDED path here is what produced a
            # windows path as a filename (#1215).
            final_path = os.path.splitext(original_file)[0] + file_ext
            logger.info("[Enhance] Using original file location: %s", final_path)
            return final_path, True
        # #1109: `original_file_path` is the path as RECORDED, which is usually
        # the media server's view of the library ("/music/…") rather than
        # anything this process can reach. The old code ran makedirs on it
        # unconditionally — creating a bogus container-local tree at best, and
        # at worst dying with PermissionError, which aborted post-processing
        # and left the finished upgrade sitting unsorted in the library root.
        # An unreachable original is not a destination: fall through to the
        # normal template so the upgrade still lands in Artist/Album.
        logger.info(
            "[Enhance] Original location %r is not reachable from here — "
            "using the normal template destination instead.",
            source_info["original_file_path"])

    # R4F3: a stranger's year (e.g. 2001) must not date the folder — then it is
    # the track's own provider album year, or no year at all.
    release_date = ((_path_own_album if _path_distrusted else album_context) or {}).get("release_date") or ""
    year = _extract_year_from_release_date(release_date)
    full_date = _extract_date_from_release_date(release_date)

    raw_album_type = ""
    if not _path_distrusted:
        # R4F3: when distrusted, none of the type sources are trustworthy
        # (the batch context's "compilation" claim is the stranger's) —
        # leave the type empty so the track files as a regular album under
        # its own artist instead of under Compilations/.
        if album_context:
            raw_album_type = (
                album_context.get("album_type", "")
                or album_context.get("record_type", "")
                or ""
            )
        if not raw_album_type and isinstance(album_info, dict):
            raw_album_type = (
                album_info.get("album_type", "")
                or album_info.get("record_type", "")
                or ""
            )
        if not raw_album_type and isinstance(context, dict):
            raw_album_type = (
                context.get("album_type", "")
                or context.get("record_type", "")
                or ""
            )
    raw_album_type = str(raw_album_type or "").strip().lower()
    if raw_album_type in ("compile", "compilations"):
        raw_album_type = "compilation"

    # R4F3: when distrusted, the "explicit compilation" flags are the
    # stranger's — skip them (raw_album_type stays empty, see above).
    is_explicit_comp = False
    if not _path_distrusted:
        is_explicit_comp = (
            (album_context and bool(album_context.get("is_compilation")))
            or (isinstance(album_info, dict) and bool(album_info.get("is_compilation")))
            or (isinstance(context, dict) and bool(context.get("is_compilation")))
        )
    if is_explicit_comp:
        raw_album_type = "compilation"

    # L2: resolve the track count from the same chain import album building
    # uses (core/imports/context.py): album_context -> track_info ->
    # album_info -> 0. Reading only album_context left $albumtype blind
    # when the count arrived on track_info or album_info.
    total_tracks = (
        (album_context.get("total_tracks") if album_context else None)
        or track_info.get("total_tracks")
        or (album_info.get("total_tracks") if isinstance(album_info, dict) else None)
        or 0
    )
    # reorganize names the source its release type came from; a download's
    # type came from the source it was downloaded from
    _type_source = (context.get("_album_type_source") if isinstance(context, dict) else None) or source
    _type_locked = bool(
        (album_context and album_context.get("album_type_locked"))
        or (isinstance(album_info, dict) and album_info.get("album_type_locked"))
    )
    # the release's runtime, when the album context carried it
    album_runtime_ms = _coerce_int(
        album_context.get("duration_ms") if album_context else None, 0)
    album_type_display = get_album_type_display(
        raw_album_type, total_tracks, _type_source, _type_locked, album_runtime_ms or None)
    if isinstance(context, dict):
        # the inputs that decided the release type, kept on the Library v2
        # album at registration so a reorganize files the release where this
        # download did (core/library2/reorganize_plan.py)
        context["_filed_release"] = {
            "type": raw_album_type or "album",
            "total_tracks": _coerce_int(total_tracks, 0),
            "duration_ms": album_runtime_ms,
            "source": str(_type_source or ""),
            "locked": _type_locked,
            "secondary_types": [
                str(value) for value in ((album_context or {}).get("secondary_types") or [])
                if value
            ],
            # #1299: the release's disambiguation the folder was built with, so
            # a reorganize keeps "Album (baby punk version)" apart from "Album"
            "disambiguation": str((album_context or {}).get("disambiguation") or "").strip(),
            # the date behind the folder's year and the album's artists: the
            # release's next song gets the same when its source is down (#2974)
            "release_date": str(release_date) if year else "",
            "artists": [] if _path_distrusted else [
                str(name) for artist in (album_context or {}).get("artists") or ()
                if (name := artist.get("name") if isinstance(artist, dict) else artist)],
        }

    # $atypes: every qualifier the release actually carries, bracketed, and
    # nothing at all for a plain album — the beets convention, so a library
    # organised by beets before SoulSync keeps one layout instead of two.
    # Computed here so the album and single contexts below cannot disagree.
    try:
        # Only single<->ep is resolved from the track count, and only when the
        # source actually said one of them. get_album_type_display infers a
        # type from the count alone when the source is silent, which is right
        # for $albumtype — it must always produce a word — and wrong here: a
        # release tagged only [live] would start claiming [EP] off a five-track
        # count that nobody called an EP. $atypes says nothing when the source
        # says nothing; that is the whole point of it.
        _raw_primary = str(
            (album_context or {}).get("album_type")
            or (album_context or {}).get("record_type")
            or ""
        ).strip().lower()
        _atypes_primary = (
            album_type_display.strip().lower() if _raw_primary in ("single", "ep") else None
        )
        atypes_value = format_album_types(
            album_context,
            album_types_config(_get_config_manager()),
            is_various_artists=is_various_artists_credit(album_context),
            primary_override=_atypes_primary,
        )
    except Exception as _at_err:  # noqa: BLE001 - a label must never fail an import
        logger.debug("[atypes] could not build release-type labels: %s", _at_err)
        atypes_value = ""

    # An explicitly-typed single (the source said "single", so is_album is True
    # via explicit_release_type) still belongs on the SINGLE template when the
    # user customized it — otherwise the custom single_path is silently dead
    # and every single lands in its own title-named folder via album_path.
    # Default/empty single_path keeps the album_path routing so $albumtype in
    # the ALBUM template keeps filing singles under "Singles".
    _single_template_override = (
        bool(album_info)
        and bool(album_info.get("is_album"))
        and raw_album_type == "single"
        and is_single_path_customized()
    )

    if album_info and album_info.get("is_album") and not _single_template_override:
        clean_track_name = get_import_clean_title(context, album_info=album_info, default=original_search.get("title", "Unknown Track"))
        raw_track_number = album_info.get("track_number", 1)
        track_number = (0 if raw_album_type in ("compilation", "compile") and raw_track_number == 0
                        else _coerce_int(raw_track_number, 1))
        disc_number = _coerce_int(album_info.get("disc_number", 1), 1)
        _artists = original_search.get("artists") or track_info.get("artists") or []
        _album_ctx = album_context
        _itunes_aid = None
        _is_itunes = source == "itunes" or (isinstance(artist_context, dict) and str(artist_context.get("id", "")).isdigit() and source != "deezer")
        if _is_itunes and isinstance(artist_context, dict):
            _aid = artist_context.get("id", "")
            if str(_aid).isdigit():
                _itunes_aid = str(_aid)
        if not _itunes_aid and _album_ctx:
            _ext = _album_ctx.get("external_urls", {})
            if isinstance(_ext, dict) and _ext.get("itunes_artist_id"):
                _itunes_aid = _ext["itunes_artist_id"]
        # an itunes album names its primary's id even when the download
        # context's artist carries none
        if not _itunes_aid and source == "itunes" and _album_ctx:
            _aid = _first_album_artist_id(_album_ctx)
            if _aid.isdigit():
                _itunes_aid = _aid

        _artist_name = artist_name
        if raw_album_type in ("compilation", "compile") and _artists:
            _first_track_artist = _artists[0]
            _track_artist_name = (
                _first_track_artist.get("name") if isinstance(_first_track_artist, dict)
                else str(_first_track_artist)
            )
            if _track_artist_name:
                _artist_name = _track_artist_name
        _album_artist_name = artist_name
        _album_artists_for_collab = None
        _explicit_artist_ctx = track_info.get("_explicit_artist_context") if isinstance(track_info, dict) else None
        if _path_distrusted and _path_own_artist:
            # R4F3: the explicit artist context is the stranger's — the
            # album-artist slot takes the track's own artist.
            _album_artist_name = _path_own_artist
        elif _explicit_overruled := _explicit_artist_overruled(
                context, original_search, track_info, album_context, _explicit_artist_ctx):
            # #2222: the ALBUMARTIST tag takes the track's own album artist
            # when the explicit context names someone else (#1316); the
            # folder has to say the same, or the file lands in a second
            # artist folder ("Δέσποινα Βανδή/" next to "Despina Vandi/")
            _album_artist_name, _album_artists_for_collab = _explicit_overruled
        elif isinstance(_explicit_artist_ctx, dict) and _explicit_artist_ctx.get("name"):
            _album_artist_name = _explicit_artist_ctx["name"]
            _album_artists_for_collab = [_explicit_artist_ctx]
        elif isinstance(_explicit_artist_ctx, str) and _explicit_artist_ctx:
            _album_artist_name = _explicit_artist_ctx
            _album_artists_for_collab = [{"name": _explicit_artist_ctx}]
        else:
            _sa_artists = _album_ctx.get("artists", []) if _album_ctx else []
            if _sa_artists:
                _first_sa = _sa_artists[0]
                if isinstance(_first_sa, dict) and _first_sa.get("name"):
                    _album_artist_name = _first_sa["name"]
                elif isinstance(_first_sa, str) and _first_sa:
                    _album_artist_name = _first_sa
                _album_artists_for_collab = _sa_artists

        # #989: an iTunes single's collection carries a placeholder album artist
        # ("Unknown Artist") — or none — while the track artist ($artist) is real.
        # Don't let that bury the file under "Unknown Artist"; fall back to the real
        # track artist so $albumartist matches $artist.
        if (not _album_artist_name or _album_artist_name == "Unknown Artist") and \
                _artist_name and _artist_name != "Unknown Artist":
            _album_artist_name = _artist_name

        # Check if the release or album artist indicates a compilation
        from core.imports.compilation import is_various_artists_name
        if raw_album_type != "compilation" and (
            is_various_artists_name(_album_artist_name) or is_various_artists_name(artist_name)
        ):
            # a single or an ep by various artists too: its file is tagged as
            # a compilation either way, and it got a "Various Artists" artist
            # folder next to the real artists (#2962). $albumtype still says
            # Single or EP, that is what it is
            if raw_album_type in ("", "album"):
                album_type_display = "Compilation"
            raw_album_type = "compilation"

        # $artist is the track's artist, $albumartist the album's. only checking
        # compilations named a label comp credited to its dj after the dj, while
        # the tags said the real artist ("Vlad Jet - Blue Skies" by Framewerk)
        if _artists:
            _first_ta = _artists[0]
            _track_artist_cand = _first_ta.get("name") if isinstance(_first_ta, dict) else str(_first_ta)
            if _track_artist_cand:
                _artist_name = _track_artist_cand
        elif (raw_album_type in ("compilation", "compile", "compilations") or is_explicit_comp) \
                and track_info.get("artist"):
            _artist_name = track_info["artist"]
        if not _artist_name:
            _artist_name = _named_artist(original_search.get("artist"), track_info.get("artist"))

        # #2023: an album whose download named no artist anywhere above (an
        # empty artist context and album credit) rendered an empty
        # $albumartist, and the album folder landed at the library root next
        # to the artist's real folder. the track's own artist is the next best
        # answer, the one #989 gives an itunes single
        if not _album_artist_name or _album_artist_name == "Unknown Artist":
            _album_artist_name = _named_artist(_artist_name) or _album_artist_name

        template_context = {
            "artist": _artist_name,
            "albumartist": _album_artist_name,
            "album": album_info["album_name"],
            "title": clean_track_name,
            "track_number": track_number,
            "disc_number": disc_number,
            "year": year,
            "date": full_date,
            "quality": context.get("_audio_quality", ""),
            "albumtype": album_type_display,
            "atypes": atypes_value,
            "_artists_list": _album_artists_for_collab if _album_artists_for_collab else _artists,
            "_track_artists_list": _artists,
            # names this download vouches for, so a credit given as one
            # string can still be split on 'first listed' (#2028)
            "_collab_known_names": [n for n in (artist_name, _artist_name) if n],
            "_itunes_artist_id": _itunes_aid,
            # #1299: the one thing telling same-named releases apart.
            "disambiguation": str((album_context or {}).get("disambiguation") or "").strip(),
            # #1536: the one thing telling same-titled recordings apart.
            "track_disambiguation": str((track_info or {}).get("disambiguation") or "").strip(),
            # Record label for $label (MusicBrainz label-info; empty when
            # the source didn't provide one).
            "label": str((album_context or {}).get("label") or "").strip(),
            # $media: per-disc formats, and the file's MEDIA tag as fallback
            "media": _media_list((album_context or {}).get("media")),
            "media_tag": str((album_context or {}).get("media_tag") or "").strip(),
            # #1860: $explicit / $contentrating
            "explicit": (track_info or {}).get("explicit"),
            "album_explicit": resolve_album_explicit(album_context, track_info),
            # #1859: who the album artist is, for $albumartistinfo and friends
            **_artist_identity(artist_context, source),
        }
        _with_library_names(template_context, context, artist_context)
        # A caller that KNOWS the disc count is authoritative: re-deriving it from
        # a live provider tracklist made the destination depend on whether that
        # lookup happened to succeed, so a cache miss or an offline provider filed
        # two tracks of one album in two folders (Album/01.flac vs
        # Album/Disc 1/01.flac).
        #
        # "Knows" has to be stated, not inferred from the value. Almost every
        # context builder writes `.get("total_discs", 1)` (core/downloads/
        # candidates.py, staging.py, master.py) and a Spotify album object carries
        # no disc count at all, so a bare 1 means "nobody told me". Reading that as
        # a declaration would silence the #981 lookup for playlist and wishlist
        # downloads and file a disc-1 track of a real 2-disc release flat.
        _declared_total_discs = bool(
            album_context.get("total_discs_declared")) if album_context else False
        total_discs = _coerce_int(
            album_context.get("total_discs") if album_context else None, 1)
        # the medium count decides, as in lidarr: one medium numbered 3 is one disc
        _medium_count = medium_count(template_context["media"])

        if _medium_count is not None:
            total_discs = _medium_count
        elif total_discs <= 1 and album_context and album_context.get("id"):
            if disc_number > 1:
                # A track that is itself on disc 2+ proves the release is
                # multi-disc whatever the caller said.
                total_discs = disc_number
            elif not _declared_total_discs:
                try:
                    _album_tracks = _get_album_tracks_for_source(source, str(album_context["id"]))
                    if _album_tracks:
                        total_discs = _max_disc_number(_album_tracks)
                        if total_discs > 1:
                            album_context["total_discs"] = total_discs
                            logger.info(
                                "[Multi-Disc] Resolved %s discs for single-track download of %r",
                                total_discs,
                                album_context.get("name"),
                            )
                except Exception as _disc_err:
                    logger.warning("[Multi-Disc] Could not resolve total_discs: %s", _disc_err)

        # $quality in a folder is the album's: the first track's, pinned so
        # the album never splits across two quality folders
        template_context["album_quality"] = pin_album_quality(
            (str(template_context.get("albumartist") or "").casefold(),
             str(template_context.get("album") or "").casefold(),
             str(template_context.get("year") or ""),
             str(template_context.get("disambiguation") or "").casefold()),
            template_context.get("quality", ""))

        # Now that total_discs is fully resolved, expose it to the template
        # so $cdnum can decide between "CDxx" and an empty string.
        template_context["total_discs"] = total_discs

        _template_key = "compilation_path" if raw_album_type in ("compilation", "compile", "compilations") else "album_path"

        album_template = _get_config_manager().get("file_organization.templates", {}).get(_template_key, "") or ""
        disc_label = _get_config_manager().get("file_organization.disc_label", "Disc")
        # no auto disc folder when the template places the disc itself
        disc_folder = auto_disc_folder(album_template, total_discs, disc_number, disc_label)

        folder_path, filename_base = get_file_path_from_template(template_context, _template_key)

        # #829: if this album already lives in a single folder on disk, drop the
        # new track there instead of a freshly-templated folder — this is what
        # keeps an album from splitting when $albumtype/$year drift between
        # batches (wishlist, Album Completeness, a missed track later). Strict
        # match + transfer-dir-only + single-folder-only inside the resolver;
        # any miss falls through to the template path below. Best-effort.
        # Compilations skip reuse — their namespace moved from artist-based to
        # Compilations/, so matching an old artist folder would scatter tracks.
        # Multi-disc albums skip reuse too (#1009): their correct layout is
        # SEVERAL folders (one per disc — $cdnum/$disc templates or the auto
        # "Disc N" folder), but the resolver can only answer "the album's one
        # existing folder" (DatabaseTrack carries no disc number). Mid-download
        # that one folder is whichever disc landed first, so every later track
        # of a box set would be funneled into it — collapsing all discs into a
        # single disc folder and colliding same-numbered filenames.
        # That does not hold when the template puts the disc in the FILE NAME
        # and in no folder ("$album/$cdnum-$track - $title"): every disc then
        # shares one folder by design, the resolver's one folder is the right
        # one, and the disc number in the name keeps filenames apart. Skipping
        # reuse there split the album instead — a missing track whose release
        # carried another $year (a remaster) got a second album folder.
        # Reorganize disables reuse outright (`_no_album_folder_reuse`): its whole
        # job is to move albums OUT of the folder they currently sit in, and the
        # resolver would answer with exactly that folder — making every reorganize
        # compute "destination == current location" and no-op (the template-change
        # complaint from TheHomeGuy).
        reuse_folder = None
        _multi_disc_album = is_multi_disc(template_context["media"], total_discs, disc_number)
        # only when the disc really renders: $cdnum/$disc are empty for an
        # album that resolved to one disc, so a stray disc 2 keeps the skip.
        _discs_share_one_folder = (
            total_discs > 1 and template_keeps_discs_in_one_folder(album_template))
        # With automatic disc folders off, use the rendered path rather than
        # sending tracks back into folders from the previous layout.
        if (filename_base and disc_label != "none"
                and (not _multi_disc_album or _discs_share_one_folder)
                and raw_album_type not in ("compilation", "compile", "compilations")
                and not context.get("_no_album_folder_reuse")):
            try:
                from core.library.existing_album_folder import resolve_existing_album_folder
                from database.music_database import get_database
                try:
                    _active_server = _get_config_manager().get_active_media_server()
                except Exception:
                    _active_server = None
                _spotify_album_id = (album_context.get("id")
                                     if album_context and str(source).startswith("spotify") else None)
                _expected_tracks = None
                if album_context and album_context.get("total_tracks"):
                    _expected_tracks = _coerce_int(album_context.get("total_tracks"), 0) or None
                from core.metadata.musicbrainz_tags import selected_release_id
                from core.metadata.release_type import SONGS_SAY_ALBUM
                # an "album" of a few songs that came with a deezer song is
                # nobody's word on it. an EP the library knows as one got a
                # second folder for it (#2974)
                _nobody_said = (raw_album_type == "album" and not _type_locked
                                and not (album_context or {}).get("_album_type_known")
                                and _type_source in SONGS_SAY_ALBUM and (_expected_tracks or 0) <= 6)
                reuse_folder = resolve_existing_album_folder(
                    db=get_database(),
                    transfer_dir=transfer_dir,
                    album_name=album_info.get("album_name"),
                    album_artist=template_context.get("albumartist"),
                    spotify_album_id=_spotify_album_id,
                    active_server=_active_server,
                    expected_track_count=_expected_tracks,
                    config_manager=_get_config_manager(),
                    musicbrainz_release_id=selected_release_id(album_context),
                    disambiguation=template_context.get("disambiguation", ""),
                    # A single/EP sharing the album's title is a different
                    # release — never let it reuse the album's folder.
                    incoming_album_type="" if _nobody_said else raw_album_type,
                    # #2023: a layout with an artist folder never reuses an
                    # album folder that sits at the library root. no template
                    # (None) means the Artist/Artist - Album fallback below
                    min_depth=2 if folder_path is None else min(
                        2, len([p for p in folder_path.replace("\\", "/").split("/") if p])),
                )
            except Exception as _reuse_err:
                logger.debug("[Existing Album Folder] lookup failed: %s", _reuse_err)
                reuse_folder = None
        # an album started under an old per-disc layout sits in "Disc 1" with
        # only disc 1 downloaded. that one folder is not the album's folder,
        # so a disc 2 track must not go into it.
        if reuse_folder and _multi_disc_album and looks_like_disc_folder(reuse_folder, disc_label):
            logger.info("[Existing Album Folder] %s is a disc folder, not reusing it for a "
                        "one-folder multi-disc template", reuse_folder)
            reuse_folder = None
        if reuse_folder and filename_base:
            final_path = os.path.join(reuse_folder, filename_base + file_ext)
            _ensure_dir(reuse_folder, exist_ok=True)
            return final_path, True

        if folder_path and filename_base:
            # #1091: steer into the folder that already exists when it differs
            # only in case. Without this, metadata casing that disagrees with
            # disk makes a SECOND folder on case-sensitive filesystems (the
            # album splits in Jellyfin) and, on case-insensitive ones, records
            # a path that is not how the directory is actually spelled.
            # Resolved once and used for BOTH the created directory and the
            # returned path, so the two can never disagree.
            if disc_folder:
                album_dir = resolve_existing_case_dir(
                    transfer_dir, os.path.join(folder_path, disc_folder))
            else:
                album_dir = resolve_existing_case_dir(transfer_dir, folder_path)
            final_path = os.path.join(album_dir, filename_base + file_ext)
            _ensure_dir(album_dir, exist_ok=True)
            return final_path, True

        _fallback_album = album_info["album_name"]
        _disambiguation = template_context.get("disambiguation", "")
        if _disambiguation and not album_name_carries(_fallback_album, _disambiguation):
            _fallback_album = f"{_fallback_album} ({_disambiguation})"
        album_name_sanitized = sanitize_filename(_fallback_album)
        if raw_album_type in ("compilation", "compile"):
            album_relative = os.path.join("Compilations", album_name_sanitized)
        else:
            artist_name_sanitized = sanitize_filename(template_context["albumartist"])
            album_folder_name = f"{artist_name_sanitized} - {album_name_sanitized}"
            album_relative = os.path.join(artist_name_sanitized, album_folder_name)
        fallback_disc = auto_disc_folder("", total_discs, disc_number, disc_label)
        if fallback_disc:
            album_relative = os.path.join(album_relative, fallback_disc)
        # #1091, same rule on the no-template path.
        album_dir = resolve_existing_case_dir(transfer_dir, album_relative)
        _ensure_dir(album_dir, exist_ok=True)
        final_track_name_sanitized = sanitize_filename(clean_track_name)
        new_filename = f"{track_number:02d} - {final_track_name_sanitized}{file_ext}"
        return os.path.join(album_dir, new_filename), True

    clean_track_name = get_import_clean_title(context, album_info=album_info, default=original_search.get("title", "Unknown Track"))
    _artists = original_search.get("artists") or track_info.get("artists") or []
    _album_ctx = album_context
    _itunes_aid = None
    _is_itunes = source == "itunes" or (isinstance(artist_context, dict) and str(artist_context.get("id", "")).isdigit() and source != "deezer")
    if _is_itunes and isinstance(artist_context, dict):
        _aid = artist_context.get("id", "")
        if str(_aid).isdigit():
            _itunes_aid = str(_aid)
    if not _itunes_aid and _album_ctx:
        _ext = _album_ctx.get("external_urls", {})
        if isinstance(_ext, dict) and _ext.get("itunes_artist_id"):
            _itunes_aid = _ext["itunes_artist_id"]
    # an itunes album names its primary's id even when the download
    # context's artist carries none
    if not _itunes_aid and source == "itunes" and _album_ctx:
        _aid = _first_album_artist_id(_album_ctx)
        if _aid.isdigit():
            _itunes_aid = _aid

    # a release typed single files under its own credit, like an album does.
    # the download's artist is the track's, so a single credited to
    # "Creed, 3 Doors Down & Finger Eleven" went under whichever of them sang
    # this track (#2028)
    if not _named_artist(artist_name):
        # #2023: same as the album branch, never an empty artist folder
        artist_name = _named_artist(
            _artists, original_search.get("artist"), track_info.get("artist")) or artist_name
    _single_album_artist = artist_name
    _single_artists_list = _artists
    if _single_template_override and _album_ctx:
        _credit = [a for a in (_album_ctx.get("artists") or [])
                   if (a.get("name") if isinstance(a, dict) else a)]
        if _credit:
            _first = _credit[0]
            _first_name = str(_first.get("name") if isinstance(_first, dict) else _first)
            if _first_name != "Unknown Artist":
                _single_album_artist = _first_name
                _single_artists_list = _credit

    # #2044: a release the source typed a single can hold several tracks (a
    # 4-track maxi single). on a customized single template every one of them
    # was numbered 01. a lone track with no release behind it is still 1
    _single_track_number = _single_disc_number = _single_total_discs = 1
    _single_media: list = []
    if _single_template_override:
        _single_track_number = _coerce_int(album_info.get("track_number", 1), 1)
        _single_disc_number = _coerce_int(album_info.get("disc_number", 1), 1)
        # the release's medium count decides when its per-disc list is known
        _single_media = _media_list((_album_ctx or {}).get("media"))
        _single_count = medium_count(_single_media)
        _single_total_discs = _single_count if _single_count is not None else max(
            _single_disc_number,
            _coerce_int((_album_ctx or {}).get("total_discs"), 1))

    template_context = {
        "artist": artist_name,
        "albumartist": _single_album_artist,
        "album": album_info.get("album_name", clean_track_name) if album_info else clean_track_name,
        "title": clean_track_name,
        "track_number": _single_track_number,
        "disc_number": _single_disc_number,
        "total_discs": _single_total_discs,
        "media": _single_media,
        "year": year,
        "date": full_date,
        "quality": context.get("_audio_quality", ""),
        "albumtype": album_type_display,
        "atypes": atypes_value,
        "_artists_list": _single_artists_list,
        "_track_artists_list": _artists,
        "_collab_known_names": [artist_name] if artist_name else [],
        "_itunes_artist_id": _itunes_aid,
        # #1299: the release's disambiguation, read as the album branch does.
        "disambiguation": str((_album_ctx or {}).get("disambiguation") or "").strip(),
        # #1536: recording disambiguation for the single filename.
        "track_disambiguation": str((track_info or {}).get("disambiguation") or "").strip(),
        # #1860: $explicit / $contentrating
        "explicit": (track_info or {}).get("explicit"),
        "album_explicit": resolve_album_explicit(_album_ctx, track_info),
        **_artist_identity(artist_context, source),
    }
    _with_library_names(template_context, context, artist_context)

    folder_path, filename_base = get_file_path_from_template(template_context, "single_path")
    if filename_base:
        if folder_path:
            # #1788: steer into the folder that already exists when it differs only
            # in case, identical to the album path above (#1091).
            single_dir = resolve_existing_case_dir(transfer_dir, folder_path)
            final_path = os.path.join(single_dir, filename_base + file_ext)
            _ensure_dir(single_dir, exist_ok=True)
        else:
            final_path = os.path.join(transfer_dir, filename_base + file_ext)
            _ensure_dir(transfer_dir, exist_ok=True)
        return final_path, True

    artist_name_sanitized = sanitize_filename(template_context["artist"])
    final_track_name_sanitized = sanitize_filename(clean_track_name)
    single_folder_name = f"{artist_name_sanitized} - {final_track_name_sanitized}"
    single_relative = os.path.join(artist_name_sanitized, single_folder_name)
    # #1788, same rule on the no-template singles path.
    single_dir = resolve_existing_case_dir(transfer_dir, single_relative)
    _ensure_dir(single_dir, exist_ok=True)
    new_filename = f"{final_track_name_sanitized}{file_ext}"
    return os.path.join(single_dir, new_filename), True
