"""Atomic album publishing (#999) — opt-in, default off.

When ``album_downloads.atomic_publish`` is on, an album batch's tracks are
post-processed into a private STAGING mirror of their final library paths
instead of straight into the media-library ("transfer") folder, and are moved
into the library only once the WHOLE batch completes — so Plex/Jellyfin/
Navidrome never sees a partial album mid-download. If the batch never completes,
the staged files stay out of the library (quarantine) and the failed tracks stay
retryable in the wishlist.

This module is PURE mechanics — path math + move + DB path fix-up. Every gate
decision and all wiring live at the call sites (the pipeline redirect and the
batch-complete publish), behind the config flag. Nothing here reads config or
touches global state, so it is trivially unit-testable and, until wired, inert.

Scope guardrails baked in here (defensive; the call sites also gate):
  * ``to_staging_path`` returns None unless the final path is genuinely UNDER the
    transfer dir — we never stage a path we can't map back, so a bad input falls
    through to today's direct-publish behavior rather than misplacing a file.
  * ``album_folder_is_fresh`` lets callers restrict atomic mode to a NEW album
    folder (empty / absent), so a completeness-fill into an album the user
    already owns is never re-staged (avoids any quality-replace surprise on an
    existing file — that path keeps today's per-track publish).
"""

from __future__ import annotations

import os
import re
import threading
from typing import Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("downloads.atomic_album_publish")

# The staging tree lives as a hidden folder INSIDE the transfer dir.
#
# It used to be a SIBLING, on the reasoning that a sibling shares the transfer
# dir's filesystem (so publish is an atomic rename) while sitting outside the
# folder media servers scan. That reasoning fails for nearly every Docker user,
# because the transfer dir is itself a bind mount:
#
#     D:/Music:/app/Transfer   →  sibling is /app  →  the CONTAINER's own layer
#
# which is a different filesystem, is usually not writable, and is thrown away
# when the container is recreated. It produced a hard failure, not a degrade —
# mkdir raised PermissionError, the track never left downloads, and the user
# saw "File verification failed: expected file at 08 - Alabama.flac but it was
# not found after processing" with every file still sitting in /app/downloads.
#
# Inside the transfer dir is the only location that is same-filesystem and
# writable BY CONSTRUCTION: if the library is not writable, there is nothing to
# publish into anyway. The dot prefix keeps it out of media-server scans, and
# SoulSync's own scan prunes dot-directories for the same reason.
#
# Public: the manifest and the startup recovery both need to name this folder,
# and a private that three modules import is not private.
STAGING_DIRNAME = ".soulsync_atomic_staging"

# A torrent/usenet release's wanted track (and a track matched in the import
# folder) is COPIED out and handed to the import. The copy used to land loose
# in the library root under its raw name, so the media server and the folder
# watcher saw "/music/02 Song.flac" for as long as the import took, and a
# library row for it stayed behind as a ghost once the import moved it. Each
# copy now gets its own folder here instead. Dot-prefixed, so orphan recovery
# never mistakes it for an album batch to publish.
RELEASE_COPIES_DIRNAME = ".release-copies"

# A Library v2 acquisition's working copy: deterministic on purpose (a resumed
# import finds its own half-done copy by name, FI-03), so it gets a folder of
# its own that no sweep ever touches.
ACQUISITION_DIRNAME = ".acquisition"

# Media servers mostly skip dot-folders on their own, but not all of them, not
# always: Jellyfin has no hidden-folder rule (it honours .ignore), Navidrome
# skips them unless Scanner.IgnoreDotFolders is turned off (an empty .ndignore
# ignores the folder either way), and Plex's scanner is closed source
# (.plexignore is its documented way; its wildcards don't cross folders, so
# every depth staging uses is listed). One of each in the staging folder means
# nothing staged is ever indexed, whatever the server's settings.
STAGING_IGNORE_FILES = {
    ".ignore": "",
    ".ndignore": "",
    ".plexignore": "".join("/".join(["*"] * depth) + "\n" for depth in range(1, 13)),
}

#: a leftover copy younger than this is never swept: another process on the
#: same library (a second container, a test server) may still be importing it
SWEEP_MIN_AGE_S = 6 * 3600


def prepare_staging_parent(transfer_dir: str) -> str:
    """Create ``<library>/.soulsync_atomic_staging`` with the media servers'
    ignore files in it, and return its path. Raises OSError when the folder
    can't be made (the caller decides what that means); a missing ignore file
    is only logged."""
    parent = os.path.join(os.path.normpath(transfer_dir), STAGING_DIRNAME)
    os.makedirs(parent, exist_ok=True)
    for name, body in STAGING_IGNORE_FILES.items():
        target = os.path.join(parent, name)
        if os.path.exists(target):
            continue
        try:
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(body)
        except OSError as exc:
            logger.debug("[Staging] Could not write %s: %s", target, exc)
    return parent


def _owner_of(path: str) -> str:
    try:
        uid = os.stat(path).st_uid
    except OSError:
        return "unknown"
    try:
        import pwd  # noqa: PLC0415 - posix only
        return f"{pwd.getpwuid(uid).pw_name} (uid {uid})"
    except Exception:  # noqa: BLE001 - windows, or a uid with no name
        return f"uid {uid}"


#: staging folders soulsync couldn't write, told to the dashboard once each
_FALLBACK_NOTICED: set = set()
#: copies made straight into a library root because staging was unusable:
#: ours to remove when the import didn't take them (the watcher would adopt them)
_FALLBACK_COPIES: set = set()
#: the file in each copy folder naming where the copy came from
ORIGIN_NAME = ".origin"
#: in the shared library's staging folder: every root that ever held copies,
#: so the sweep still visits a root whose rule or routing was switched off
ROOTS_NAME = ".copy-roots.json"


def _shared_root() -> Optional[str]:
    try:
        from core.imports.paths import shared_transfer_root
        return shared_transfer_root() or None
    except Exception:  # noqa: BLE001 - config unavailable
        return None


_ROOTS_LOCK = threading.Lock()


def _remember_root(transfer_dir: str) -> None:
    import json
    import tempfile
    shared = _shared_root()
    if not shared:
        return
    registry = os.path.join(os.path.normpath(shared), STAGING_DIRNAME, ROOTS_NAME)
    root = os.path.normpath(transfer_dir)
    with _ROOTS_LOCK:
        try:
            known = remembered_roots()
            if root in known:
                return
            os.makedirs(os.path.dirname(registry), exist_ok=True)
            # written whole and renamed into place: two imports at once, or a
            # crash mid-write, never leave a half file that forgets every root
            fd, tmp = tempfile.mkstemp(prefix=".copy-roots.", suffix=".tmp",
                                       dir=os.path.dirname(registry))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(sorted(set(known) | {root}), handle)
                os.replace(tmp, registry)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
        except OSError as exc:
            logger.debug("[Staging] could not remember %s: %s", root, exc)


def remembered_roots() -> list:
    import json
    shared = _shared_root()
    if not shared:
        return []
    registry = os.path.join(os.path.normpath(shared), STAGING_DIRNAME, ROOTS_NAME)
    try:
        with open(registry, encoding="utf-8") as handle:
            data = json.load(handle)
        return [str(r) for r in data if isinstance(r, str)]
    except (OSError, ValueError):
        return []


def _notice_fallback(folder: str, owner: str) -> None:
    if folder in _FALLBACK_NOTICED:
        return
    _FALLBACK_NOTICED.add(folder)
    try:
        from core.runtime_state import add_activity_item
        add_activity_item(
            "⚠️", "SoulSync can't write its staging folder",
            f"{folder} (owned by {owner}): downloads land in the library folder before "
            "they're finished until SoulSync's user can write there", show_toast=True)
    except Exception as exc:  # noqa: BLE001 - the log line already says it
        logger.debug("[Staging] dashboard notice failed: %s", exc)


def staging_subdir(transfer_dir: str, name: str) -> Optional[str]:
    """``<library>/.soulsync_atomic_staging/<name>``, created and writable, or
    None. None is never fatal: the caller goes back to the old direct path
    (visible to the media server for a moment) rather than fail the download.
    The usual cause is a staging folder left owned by another user after a
    PUID change, so the warning (log and dashboard) names the folder and its
    owner."""
    folder = os.path.join(os.path.normpath(transfer_dir), STAGING_DIRNAME, name)
    try:
        prepare_staging_parent(transfer_dir)
        os.makedirs(folder, exist_ok=True)
        if os.access(folder, os.W_OK):
            if name == RELEASE_COPIES_DIRNAME:
                _remember_root(transfer_dir)
            return folder
        raise PermissionError("not writable")
    except OSError as exc:
        blocker = folder if os.path.exists(folder) else os.path.join(
            os.path.normpath(transfer_dir), STAGING_DIRNAME)
        owner = _owner_of(blocker)
        logger.warning(
            "[Staging] Can't use %s (%s, owned by %s). Importing straight into the "
            "library folder instead: your media server may see the file before it is "
            "finished. Give SoulSync's user write access to that folder (or remove it) "
            "to fix this.", folder, exc, owner)
        _notice_fallback(blocker, owner)
        return None


def release_copies_dir(transfer_dir: str) -> Optional[str]:
    """Where a release's audio is copied for its import (see
    RELEASE_COPIES_DIRNAME); None when it can't be used (see staging_subdir)."""
    return staging_subdir(transfer_dir, RELEASE_COPIES_DIRNAME)


def note_copy(copy_path: str, origin: Optional[str]) -> None:
    """Remember where a copy came from (its restore target if a stopped import
    leaves it), and a copy made straight into a library root as ours."""
    if not copy_path:
        return
    folder = os.path.dirname(os.path.normpath(str(copy_path)))
    if os.path.basename(os.path.dirname(folder)) == RELEASE_COPIES_DIRNAME:
        if origin:
            try:
                with open(os.path.join(folder, ORIGIN_NAME), "w", encoding="utf-8") as handle:
                    handle.write(str(origin))
            except OSError as exc:
                logger.debug("[Staging] could not record where %s came from: %s", copy_path, exc)
    else:
        _FALLBACK_COPIES.add(os.path.normcase(os.path.normpath(str(copy_path))))


def drop_release_copy_folder(copy_path: Optional[str]) -> None:
    """A release copy's own folder, once the import moved the file out or it
    was removed. Only that one folder, only when nothing but its origin note
    is left, and only when it is a release-copy folder."""
    if not copy_path:
        return
    folder = os.path.dirname(os.path.normpath(str(copy_path)))
    if os.path.basename(os.path.dirname(folder)) != RELEASE_COPIES_DIRNAME:
        return
    try:
        if set(os.listdir(folder)) <= {ORIGIN_NAME}:
            origin = os.path.join(folder, ORIGIN_NAME)
            if os.path.exists(origin):
                os.remove(origin)
            os.rmdir(folder)
    except OSError:
        pass


def discard_unused_copy(copy_path: Optional[str], *, original: Optional[str] = None) -> bool:
    """Remove a copy the import didn't take (it kept the library's own file,
    or failed) and its folder. Only a copy soulsync made: one in a
    release-copy folder, or one made straight into a library root while
    staging was unusable. With ``original`` given only while the original is
    still there: a copy that became the only one (a private album bundle
    removes its original once claimed) is left for the sweep's recycle bin.
    True when it went."""
    if not copy_path or not os.path.isfile(copy_path):
        drop_release_copy_folder(copy_path)
        return False
    key = os.path.normcase(os.path.normpath(str(copy_path)))
    folder = os.path.dirname(os.path.normpath(str(copy_path)))
    ours = (os.path.basename(os.path.dirname(folder)) == RELEASE_COPIES_DIRNAME
            or key in _FALLBACK_COPIES)
    if not ours:
        return False
    if original is not None and not os.path.isfile(original):
        return False
    try:
        os.remove(copy_path)
    except OSError as exc:
        logger.warning("[Staging] Could not remove the unused copy %s: %s", copy_path, exc)
        return False
    _FALLBACK_COPIES.discard(key)
    drop_release_copy_folder(copy_path)
    return True


def _newest_mtime(folder: str) -> float:
    newest = 0.0
    for dirpath, _dirs, files in os.walk(folder):
        for name in [dirpath] + [os.path.join(dirpath, f) for f in files]:
            try:
                newest = max(newest, os.path.getmtime(name))
            except OSError:
                pass
    return newest


def _restore_target(copy_folder: str, file_name: str) -> str:
    """Where a leftover goes back to from the recycle bin: the import folder,
    where the Import page picks it up, else where the copy came from. Never
    the hidden staging folder, where nothing imports it and the next sweep
    would only recycle it again."""
    try:
        from core.imports.paths import config_root_path
        from core.settings import config_manager
        import_folder = config_root_path(config_manager.get('import.staging_path', '') or '')
        if import_folder:
            return os.path.join(import_folder, file_name)
    except Exception as exc:  # noqa: BLE001 - fall back to the recorded origin
        logger.debug("[Staging] import folder unavailable: %s", exc)
    try:
        with open(os.path.join(copy_folder, ORIGIN_NAME), encoding="utf-8") as handle:
            origin = handle.read().strip()
        if origin:
            return origin
    except OSError:
        pass
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(copy_folder))), file_name)


def _recycle(path: str, original: str, recycle_root: str) -> None:
    import shutil
    from core.library.deleted_quarantine import deleted_quarantine_root, record_deleted_entry
    from core.library import own_writes
    deleted_root = deleted_quarantine_root(recycle_root)
    dest = os.path.join(deleted_root, "leftover copies", os.path.basename(original) or os.path.basename(path))
    base, ext = os.path.splitext(dest)
    n = 1
    while os.path.exists(dest):
        dest = f"{base}_{n}{ext}"
        n += 1
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    own_writes.note(path, dest)
    shutil.move(path, dest)
    record_deleted_entry(deleted_root, dest, original, "release_copy_leftover")


def sweep_release_copies(transfer_dir: str, *, min_age_s: float = SWEEP_MIN_AGE_S,
                         now: Optional[float] = None, recycle_root: Optional[str] = None,
                         stats: Optional[dict] = None) -> int:
    """Move the copies a stopped import left behind into the recycle bin (the
    shared library's deleted files folder, which the Recycle Bin lists and
    purges, whichever library they were in), restorable to the import folder,
    never deleted here; returns how many files went. A copy can be the only
    one left: a private album bundle removes its original once a task claims
    it, and a rejected file set aside as ``.rejected`` is kept on purpose. A
    copy folder touched in the last ``min_age_s`` seconds is left alone (and
    counted in ``stats['skipped']``), so a second process on the same library
    never takes a live import's file."""
    import time

    folder = os.path.join(os.path.normpath(transfer_dir), STAGING_DIRNAME, RELEASE_COPIES_DIRNAME)
    if not os.path.isdir(folder):
        return 0
    recycle_root = recycle_root or _shared_root() or transfer_dir
    now = time.time() if now is None else now
    moved = 0
    try:
        entries = sorted(os.listdir(folder))
    except OSError:
        return 0
    for name in entries:
        copy_folder = os.path.join(folder, name)
        if not os.path.isdir(copy_folder):
            continue
        if now - _newest_mtime(copy_folder) < min_age_s:
            if stats is not None:
                stats['skipped'] = stats.get('skipped', 0) + 1
            continue
        for dirpath, _dirs, files in os.walk(copy_folder):
            for file_name in files:
                if file_name == ORIGIN_NAME:
                    continue
                path = os.path.join(dirpath, file_name)
                try:
                    _recycle(path, _restore_target(copy_folder, file_name), recycle_root)
                    moved += 1
                except Exception as exc:  # noqa: BLE001 - leave it, never delete it
                    logger.warning("[Staging] Leftover copy %s stays where it is: %s", path, exc)
        drop_release_copy_folder(os.path.join(copy_folder, "x"))
    if moved:
        logger.warning("[Staging] %d file(s) a stopped import left in %s moved to the recycle bin "
                       "(restore puts them in the import folder)", moved, folder)
    return moved


def sweep_all_release_copies(roots, *, min_age_s: float = SWEEP_MIN_AGE_S) -> dict:
    """One sweep over every library root a copy can be made under, plus every
    root that ever held copies. Returns ``{'moved': n, 'skipped': n}``."""
    stats: dict = {'moved': 0, 'skipped': 0}
    seen = set()
    for root in list(roots or ()) + remembered_roots():
        key = os.path.normcase(os.path.normpath(str(root or '')))
        if not root or key in seen:
            continue
        seen.add(key)
        try:
            stats['moved'] += sweep_release_copies(root, min_age_s=min_age_s, stats=stats)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Staging] leftover sweep failed for %s: %s", root, exc)
    if stats['skipped']:
        logger.info("[Staging] %d copy folder(s) younger than %d h left for a later sweep",
                    stats['skipped'], int(min_age_s // 3600))
    return stats


def start_leftover_sweeper(roots_fn, *, every_s: float = 3600) -> None:
    """Sweep leftovers every hour, not only at startup: a crash and a quick
    restart would otherwise hide a copy until some much later restart."""
    import threading

    def _loop():
        import time
        while True:
            time.sleep(every_s)
            try:
                sweep_all_release_copies(roots_fn())
            except Exception as exc:  # noqa: BLE001 - a sweep never stops the loop
                logger.debug("[Staging] hourly leftover sweep failed: %s", exc)

    threading.Thread(target=_loop, name="leftover-copy-sweeper", daemon=True).start()


_AUDIO_EXTS = {'.flac', '.mp3', '.m4a', '.mp4', '.ogg', '.oga', '.opus',
               '.wav', '.aiff', '.aif', '.wma', '.alac'}

# The batch manifest (#1289) lives INSIDE the batch's staging root so one
# directory is one self-describing unit: discard takes it with the audio, and a
# startup reconciliation finds it by walking the staging tree alone, with no
# surviving in-memory state to consult. It is deliberately NOT a publishable
# file -- iter_staged_files skips it and a successful publish deletes it, so it
# can never land in the user's library or block the staging prune.
MANIFEST_NAME = ".soulsync_batch.json"


def contains_staging_segment(path: str) -> bool:
    """True when any component of ``path`` is the staging directory.

    The transfer-dir-relative :func:`is_staged_path` needs to know which library
    root a path belongs to. Callers deciding whether a file is safe to treat as
    PUBLISHED often do not -- a completion callback holds a path and nothing
    else -- and for that question the directory name alone is conclusive: the
    only things that ever create this component are staging_root_for_batch
    and the staging subfolders (release copies, acquisition working copies,
    album upgrades): none of those is a published file either."""
    if not path:
        return False
    try:
        parts = os.path.normpath(str(path)).replace('\\', os.sep).split(os.sep)
    except (OSError, ValueError, AttributeError):
        return False
    return STAGING_DIRNAME in parts


def split_staged_path(path: str) -> Optional[Tuple[str, str, str]]:
    """Take a staged file apart into ``(transfer_dir, staging_root, relpath)``.

    The staging layout is self-describing -- ``<transfer>/.soulsync_atomic_staging/
    <batch id>/<library-relative path>`` -- so a staged path alone is enough to
    say which library it belongs to and where in it the file goes. That is what
    lets recovery work from nothing but the tree on disk, after the batch state
    that would normally answer those questions has gone with the process.

    None when ``path`` is not a staged file.
    """
    if not path:
        return None
    try:
        norm = os.path.normpath(str(path))
        parts = norm.split(os.sep)
    except (OSError, ValueError, AttributeError):
        return None
    try:
        idx = parts.index(STAGING_DIRNAME)
    except ValueError:
        return None
    # <transfer>/<staging>/<batch>/<rel...> -- need at least a batch and one rel part
    if len(parts) < idx + 3:
        return None
    # a dot folder in the batch's place (release copies, acquisition working
    # copies, album upgrades) is not a batch: its files have no library path
    # inside it, and mapping one would put a raw copy into the library
    if parts[idx + 1].startswith('.'):
        return None
    # A path whose FIRST component is the staging dir has no library above it,
    # so there is no transfer dir to report. Returning os.sep here would name
    # the filesystem root as the library and map every file into it.
    if idx == 0:
        return None
    transfer_dir = os.sep.join(parts[:idx])
    staging_root = os.sep.join(parts[:idx + 2])
    rel = os.sep.join(parts[idx + 2:])
    return transfer_dir, staging_root, rel


def staging_root_for_batch(transfer_dir: str, batch_id: str) -> str:
    """The private staging root for a batch — a hidden folder INSIDE the
    transfer dir (same filesystem → atomic publish; dot-prefixed so scanners
    skip it). See the note on STAGING_DIRNAME for why not a sibling."""
    return os.path.join(os.path.normpath(transfer_dir), STAGING_DIRNAME, str(batch_id))


def is_staged_path(path: str, transfer_dir: str) -> bool:
    """True when ``path`` is already inside the staging tree.

    Load-bearing now that staging lives UNDER the transfer dir: without it,
    ``to_staging_path`` would happily map an already-staged file into a staging
    mirror of itself, one level deeper on every pass."""
    try:
        path_n = os.path.normpath(os.path.abspath(path))
        root_n = os.path.normpath(os.path.abspath(
            os.path.join(os.path.normpath(transfer_dir), STAGING_DIRNAME)))
    except (OSError, ValueError):
        return False
    return path_n == root_n or path_n.startswith(root_n + os.sep)


def to_staging_path(final_path: str, transfer_dir: str, staging_root: str) -> Optional[str]:
    """Map a track's FINAL library path into its batch staging mirror, preserving
    the relative artist/album/disc/file structure. Returns None if ``final_path``
    is not under ``transfer_dir`` (caller then keeps today's direct publish)."""
    try:
        final_n = os.path.normpath(os.path.abspath(final_path))
        transfer_n = os.path.normpath(os.path.abspath(transfer_dir))
    except (OSError, ValueError):
        return None
    if final_n == transfer_n:
        return None
    prefix = transfer_n + os.sep
    if not final_n.startswith(prefix):
        return None
    # Already staged — mapping it again would nest a staging mirror inside the
    # staging tree. Only reachable since staging moved under the transfer dir.
    if is_staged_path(final_n, transfer_n):
        return None
    rel = final_n[len(prefix):]
    return os.path.join(staging_root, rel)


def to_final_path(staged_path: str, staging_root: str, transfer_dir: str) -> Optional[str]:
    """Inverse of :func:`to_staging_path` — map a staged file back to its final
    library path. None if ``staged_path`` isn't under ``staging_root``."""
    try:
        staged_n = os.path.normpath(os.path.abspath(staged_path))
        root_n = os.path.normpath(os.path.abspath(staging_root))
    except (OSError, ValueError):
        return None
    prefix = root_n + os.sep
    if not staged_n.startswith(prefix):
        return None
    rel = staged_n[len(prefix):]
    return os.path.join(os.path.normpath(transfer_dir), rel)


def album_folder_is_fresh(album_folder: str) -> bool:
    """True when the target album folder holds no audio yet (absent or empty of
    audio). Lets a caller restrict atomic staging to NEW albums so a
    completeness-fill into an owned album keeps today's per-track publish."""
    try:
        if not os.path.isdir(album_folder):
            return True
        for name in os.listdir(album_folder):
            if os.path.splitext(name)[1].lower() in _AUDIO_EXTS:
                return False
        return True
    except OSError:
        # Can't tell → treat as NOT fresh so we fall back to safe per-track publish.
        return False


_DIGIT_RUN = re.compile(r"(\d+)")


def _publish_order_key(path: str) -> tuple:
    """Sort key that reads digit runs as NUMBERS, so 9 comes before 10 and 10
    before 100.

    Plain string order gets that wrong as soon as an album passes 99 tracks:
    post-processing zero-pads track numbers to two digits, so a boxset's
    "100 - Title.flac" sorts in among the ones, ahead of tracks 11-99. Rollback
    stays correct either way -- it walks the files it actually moved, not this
    list -- but the publish log of a partial failure is read by a human, and
    "45 published, 100 failed" has to mean what it appears to say.

    The raw path rides along as the final tiebreaker so two names differing only
    in case or in leading zeros still get a stable order instead of falling back
    on os.walk's.
    """
    chunks = tuple(
        (1, int(chunk), "") if chunk.isdigit() else (0, 0, chunk.lower())
        for chunk in _DIGIT_RUN.split(path)
    )
    return (chunks, path)


def iter_staged_files(staging_root: str) -> List[str]:
    """Every real file under the staging root (audio + sidecars: art, .lrc, …),
    so publish moves the whole prepared album folder, not just the audio."""
    out: List[str] = []
    if not os.path.isdir(staging_root):
        return out
    for root, _dirs, files in os.walk(staging_root):
        for name in files:
            # startswith, not ==: the manifest is replaced atomically through a
            # sibling temp file (mkstemp prefixes it with MANIFEST_NAME), and a
            # hard kill between mkstemp and os.replace — the exact case this
            # feature exists for — leaves one behind. Matching the exact name
            # only would publish that temp file into the library root.
            if name.startswith(MANIFEST_NAME):
                continue  # bookkeeping, not album content — never publish it
            out.append(os.path.join(root, name))
    # SORTED, and it is load-bearing. os.walk hands back directory order, which
    # is the filesystem's business and differs between machines: the same album
    # publishes 01 then 02 on ext4 and 02 then 01 on btrfs. Publish order decides
    # which files are already live when a later one fails, so it decides what the
    # rollback has to undo — and an all-or-nothing publish whose behaviour under
    # failure depends on the host filesystem cannot be reasoned about at all.
    #
    # It also silently disarmed the rollback tests below: on a box that walks
    # 02 first, the failing track is the FIRST one, nothing has published yet,
    # and the rollback never runs. The guard for the db-pointer rollback passed
    # with the rollback deleted.
    out.sort(key=_publish_order_key)
    return out


def publish_album_batch(
    staging_root: str,
    transfer_dir: str,
    move_fn: Callable[[str, str], None],
    db_path_update_fn: Optional[Callable[[str, str], None]] = None,
) -> Dict[str, object]:
    """Move a completed batch's staged files into the live library, then update
    the DB path for each and remove the emptied staging tree.

    Args:
        staging_root: the batch's staging root (from ``staging_root_for_batch``).
        transfer_dir: the live media-library root.
        move_fn: ``move_fn(src, dst)`` — the same atomic mover the pipeline uses
            (creates parent dirs, atomic same-fs / safe cross-fs). Injected so
            this stays pure/testable.
        db_path_update_fn: optional ``fn(staging_path, final_path)`` to repoint a
            track's DB ``file_path`` from staging to final. Injected.

    Returns ``{success, published: [(staging, final)], failed: [(staging, err)],
    rollback_failed: [(final, err)]}``.

    All or nothing (L2-002). "The whole album appears at once" is the entire
    point of atomic publishing, so a per-file failure is not survivable by
    leaving the rest live: the caller would report Complete for an album that is
    half in the library and half in staging, with no retryable task for the
    missing half. Any failure — a move, a mapping, or the DB repoint that tells
    the library where the file now is — rolls every already-moved file back into
    staging and reports ``success=False``, leaving the batch exactly as it was
    so a retry can publish the whole thing.

    ``db_path_update_fn`` may return the number of rows it repointed. Zero rows
    for an AUDIO file means the library still points at a staging path that is
    about to stop existing, which is a failed publish, not a warning.

    A rollback takes the db pointer back with the file. It is called in reverse
    as ``db_path_update_fn(final, staged)``, so the same function that publishes
    a row also un-publishes it, and only for files that really were repointed.
    """
    published: List[Tuple[str, str]] = []
    failed: List[Tuple[str, str]] = []
    # Which files actually had their library row repointed at the final path.
    # Not the same as `published`: a file whose move worked but whose repoint
    # raised is published and NOT repointed, and rolling its db row back would
    # be undoing something that never happened.
    repointed: set = set()

    def _roll_back() -> List[Tuple[str, str]]:
        """Put every published file back in staging, and take the library's
        pointer back with it. Returns what would not go.

        The repoint is the half that is easy to forget. Moving the file back on
        its own leaves the db insisting the track is live at a path that no
        longer exists, which is the same split state the all-or-nothing rule
        exists to prevent, just pointing the other way.

        Order matters: move first, repoint only if that move actually worked. A
        file still sitting at its final path because the rollback could not
        shift it MUST keep a db row that says final, or we would strand a file
        the library can no longer find.
        """
        stuck: List[Tuple[str, str]] = []
        for staged_path, final_path in reversed(published):
            try:
                move_fn(final_path, staged_path)
            except Exception as e:  # noqa: BLE001
                logger.error("[Atomic Publish] rollback failed %s -> %s: %s",
                             final_path, staged_path, e)
                stuck.append((final_path, str(e)))
                continue
            if db_path_update_fn is None or staged_path not in repointed:
                continue
            try:
                db_path_update_fn(final_path, staged_path)
            except Exception as e:  # noqa: BLE001
                logger.error("[Atomic Publish] DB rollback failed %s -> %s: %s",
                             final_path, staged_path, e)
                stuck.append((final_path, f"DB path rollback failed: {e}"))
        return stuck

    for staged in iter_staged_files(staging_root):
        final = to_final_path(staged, staging_root, transfer_dir)
        if not final:
            failed.append((staged, "could not map staged path back to a library path"))
            break
        try:
            move_fn(staged, final)
        except Exception as e:  # noqa: BLE001 — report + keep staged, never lose the file
            logger.error("[Atomic Publish] move failed %s -> %s: %s", staged, final, e)
            failed.append((staged, str(e)))
            break
        published.append((staged, final))
        if db_path_update_fn is not None:
            try:
                rows = db_path_update_fn(staged, final)
            except Exception as e:  # noqa: BLE001
                logger.error("[Atomic Publish] DB path update failed %s -> %s: %s",
                             staged, final, e)
                failed.append((staged, f"DB path update failed: {e}"))
                break
            repointed.add(staged)
            is_audio = os.path.splitext(staged)[1].lower() in _AUDIO_EXTS
            if is_audio and isinstance(rows, int) and rows < 1:
                logger.error("[Atomic Publish] DB path update matched no row for %s", staged)
                failed.append((staged, "DB path update matched no library row"))
                break

    rollback_failed: List[Tuple[str, str]] = []
    if failed:
        rollback_failed = _roll_back()
        published = []
    else:
        # Remove the staging tree only when everything published. The manifest
        # has outlived its purpose at this point and would otherwise keep the
        # root non-empty, so the prune could never remove it.
        for leftover in os.listdir(staging_root) if os.path.isdir(staging_root) else []:
            if leftover.startswith(MANIFEST_NAME):
                try:
                    os.remove(os.path.join(staging_root, leftover))
                except OSError:
                    pass
        prune_empty_tree(staging_root)

    return {"success": not failed, "published": published, "failed": failed,
            "rollback_failed": rollback_failed}


def should_discard_staging(batch: Optional[Dict[str, object]]) -> Tuple[bool, str]:
    """Whether a finished batch's staging tree may be deleted, and why.

    Returns ``(discard, reason)``.

    A staging root is not scratch space. Every file in it is a completed,
    tagged, correctly-named download that cost the user bandwidth and a Soulseek
    slot, and -- before #1289 -- had already had its wishlist row deleted, so
    deleting the tree destroyed both the audio and the only record that anyone
    ever wanted it. The same lesson was learned once already for album-bundle
    staging (#1210), where the fix was to stop deleting and start quarantining.

    So the rule is inverted from what it was: discard ONLY when the user
    explicitly cancelled the batch, because that is the one case where "throw
    the download away" is what was actually asked for. A batch that errored,
    exhausted its publish retries, wedged, or simply went stale keeps its files
    for the startup reconciliation to publish or recover.
    """
    if not batch:
        return False, "no batch"
    if not batch.get('_atomic_active') or not batch.get('_atomic_staging_root'):
        return False, "not a staged batch"
    if batch.get('phase') == 'cancelled':
        return True, "user cancelled the batch"
    return False, f"phase={batch.get('phase')!r} — keeping staged audio for recovery"


def discard_staging_root(staging_root: Optional[str]) -> bool:
    """Remove a batch's staging tree — quarantine cleanup for a cancelled or
    abandoned atomic batch (its downloaded-but-unpublished tracks are dropped so
    they re-download). Returns True if a directory was removed.

    Guarded: only ever removes a path whose immediate parent is the dedicated
    ``STAGING_DIRNAME`` folder, so a blank/misconfigured value can never rmtree
    anything but a genuine staging root. Best-effort; a successfully-published
    batch already had its staging pruned, so this is a no-op there."""
    if not staging_root:
        return False
    import shutil
    try:
        norm = os.path.normpath(staging_root)
        if os.path.basename(os.path.dirname(norm)) != STAGING_DIRNAME:
            return False  # not a staging root — refuse
        if not os.path.isdir(norm):
            return False
        shutil.rmtree(norm, ignore_errors=True)
        return True
    except OSError:
        return False


def prune_empty_tree(root: str) -> None:
    """Remove ``root`` and any now-empty subdirs.

    Public for the startup recovery, which drains a staging tree it did not
    publish and needs the same cleanup. Best-effort; leaves anything
    still holding files untouched."""
    if not os.path.isdir(root):
        return
    for dirpath, _dirs, _files in os.walk(root, topdown=False):
        try:
            os.rmdir(dirpath)
        except OSError:
            pass  # non-empty or gone — leave it


__all__ = [
    "MANIFEST_NAME",
    "STAGING_DIRNAME",
    "prune_empty_tree",
    "contains_staging_segment",
    "split_staged_path",
    "should_discard_staging",
    "staging_root_for_batch",
    "to_staging_path",
    "to_final_path",
    "album_folder_is_fresh",
    "iter_staged_files",
    "publish_album_batch",
    "discard_staging_root",
]
