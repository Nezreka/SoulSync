"""read-only library folders: music soulsync reads, plays and catalogues but
never changes (#20 of the aurral review).

a folder in ``library.read_only_paths`` (a subset of ``library.music_paths``,
so scanning, matching and playing work as before) is someone else's: a
shared nas folder, a lidarr library, a collection you keep by hand. nothing
in soulsync may write into it: no tags, no replaygain, no .lrc, no
cover.jpg/artist.jpg/.nfo, no renames or moves, no upgrades, no deletes.

the guard is one chokepoint, not a check at every writer. aurral checks the
folder's owner at each place that writes, so the next writer someone adds
forgets, and a user's files get changed. here a python audit hook sees every
file opened for writing, every remove, rename, move, mkdir and the
in-place tag tools soulsync runs, in this process and in every library it
uses (mutagen included), and refuses any of them under a read-only folder
with EROFS, the error a read-only mount gives. the code that already copes
with a read-only mount (it skips, says so) copes with this the same way.

``is_read_only(path)`` is for the code that should know before it tries:
the scans that would otherwise raise a finding they can never apply, the
upgrader picking what to replace.
"""

from __future__ import annotations

import errno
import os
import sys
import threading
from typing import Any, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library.read_only")

CONFIG_KEY = "library.read_only_paths"

# events that change the filesystem, and which of their arguments is the
# path written. ``open`` is special-cased on its mode.
_PATH_EVENTS = {
    "os.remove": (0,), "os.unlink": (0,), "os.rmdir": (0,), "os.mkdir": (0,),
    "os.rename": (0, 1), "os.replace": (0, 1), "os.truncate": (0,),
    "os.symlink": (1,), "os.link": (1,), "os.chmod": (0,), "os.chown": (0,),
    "os.utime": (0,), "os.removexattr": (0,), "os.setxattr": (0,),
    "shutil.move": (0, 1), "shutil.copyfile": (1,), "shutil.copytree": (1,),
    "shutil.rmtree": (0,), "shutil.copymode": (1,), "shutil.copystat": (1,),
    # windows copies natively (shutil.copy2): its own event
    "_winapi.CopyFile2": (1,),
}
_WRITE_MODES = set("wax+")

# tools that change the files they are given, in place
_IN_PLACE_TOOLS = {"rsgain", "loudgain", "metaflac", "mp3gain", "aacgain", "vorbisgain",
                   "eyed3", "id3v2", "kid3-cli", "mid3v2", "atomicparsley", "tageditor"}
# tools whose last argument is where they write
_OUTPUT_LAST_TOOLS = {"ffmpeg", "sox", "lame", "flac", "opusenc", "oggenc"}

_lock = threading.Lock()
_roots: Tuple[str, ...] = ()
_installed = False


def _norm(path: Any) -> Optional[str]:
    if path is None:
        return None
    try:
        if isinstance(path, int):     # a file descriptor: not a path
            return None
        p = os.fspath(path)
        if isinstance(p, bytes):
            p = os.fsdecode(p)
    except TypeError:
        return None
    if not p:
        return None
    return os.path.normcase(os.path.abspath(p))


def _norm_root(path: Any) -> Optional[str]:
    p = _norm(path)
    if not p:
        return None
    try:
        real = os.path.normcase(os.path.realpath(p))
    except OSError:
        real = p
    return real.rstrip("\\/") or real


def set_roots(paths: Iterable[Any]) -> Tuple[str, ...]:
    """the read-only folders, as configured (the hook reads these)"""
    global _roots
    roots = []
    for p in paths or []:
        r = _norm_root(p)
        if r and r not in roots:
            roots.append(r)
            # a folder reached through a symlink is the same folder
            plain = _norm(p)
            if plain and plain.rstrip("\\/") not in roots:
                roots.append(plain.rstrip("\\/"))
    with _lock:
        _roots = tuple(roots)
    return _roots


def load_roots(config_manager: Any = None) -> Tuple[str, ...]:
    if config_manager is None:
        try:
            from core.settings import config_manager as cm
            config_manager = cm
        except Exception:  # noqa: BLE001 - no config: nothing is read-only
            return set_roots(())
    try:
        raw = config_manager.get(CONFIG_KEY, []) or []
    except Exception:  # noqa: BLE001
        raw = []
    if isinstance(raw, str):
        raw = [raw]
    wanted = [p for p in raw if isinstance(p, str) and p.strip()]
    # a read-only folder can't hold the folders soulsync files music into:
    # every import would fail. such a folder is left unguarded and said so
    managed = []
    for key in MANAGED_KEYS:
        try:
            v = config_manager.get(key, "")
        except Exception:  # noqa: BLE001
            v = ""
        if isinstance(v, str) and v.strip():
            managed.append(v)
    kept = []
    for p in wanted:
        issues = problems([p], managed)
        if issues:
            logger.warning("read-only folder %s not guarded: %s", p, " ".join(issues))
        else:
            kept.append(p)
    return set_roots(kept)


# the folders soulsync writes into, which no read-only folder may hold
MANAGED_KEYS = ("soulseek.transfer_path", "soulseek.download_path", "import.staging_path")


def roots() -> Tuple[str, ...]:
    return _roots


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root + os.sep) or (os.altsep is not None and path.startswith(root + os.altsep))


def root_of(path: Any) -> Optional[str]:
    """the read-only folder holding ``path``, or None"""
    if not _roots:
        return None
    p = _norm(path)
    if not p:
        return None
    for r in _roots:
        if _inside(p, r):
            return r
    return None


def is_read_only(path: Any) -> bool:
    return root_of(path) is not None


def refuse(path: Any, what: str = "change") -> None:
    raise PermissionError(errno.EROFS, f"read-only library folder: soulsync won't {what} files here", os.fspath(path))


def _tool(arg0: Any) -> str:
    name = os.path.basename(str(arg0 or "")).lower()
    for ext in (".exe", ".cmd", ".bat"):
        if name.endswith(ext):
            name = name[: -len(ext)]
    return name


def _split_command_line(line: str) -> List[str]:
    """the arguments of a command line as list2cmdline writes it: spaces
    separate, double quotes group, a backslash before a quote escapes it"""
    out: List[str] = []
    cur: List[str] = []
    quoted = False
    backslashes = 0
    started = False
    for ch in line:
        if ch == "\\":
            backslashes += 1
            continue
        if ch == '"':
            cur.append("\\" * (backslashes // 2))
            if backslashes % 2:
                cur.append('"')
            else:
                quoted = not quoted
            backslashes = 0
            started = True
            continue
        if backslashes:
            cur.append("\\" * backslashes)
            backslashes = 0
        if ch in " \t" and not quoted:
            if started or cur:
                out.append("".join(cur))
            cur, started = [], False
            continue
        cur.append(ch)
        started = True
    if backslashes:
        cur.append("\\" * backslashes)
    if started or cur:
        out.append("".join(cur))
    return out


def _subprocess_target(args: Any) -> Optional[str]:
    """the read-only path a tool would write into, or None"""
    if isinstance(args, bytes):
        args = os.fsdecode(args)
    if isinstance(args, str):
        # windows hands the audit event one command line, built from the list
        # soulsync passed (list2cmdline): split it back
        args = _split_command_line(args)
    try:
        argv = [os.fspath(a) if not isinstance(a, (str, bytes)) else a for a in args]
    except TypeError:
        return None
    if not argv:
        return None
    tool = _tool(argv[0])
    if tool in _IN_PLACE_TOOLS:
        for a in argv[1:]:
            if isinstance(a, (str, bytes)) and is_read_only(a):
                return os.fsdecode(a) if isinstance(a, bytes) else a
    elif tool in _OUTPUT_LAST_TOOLS and len(argv) > 1:
        last = argv[-1]
        if isinstance(last, (str, bytes)) and is_read_only(last):
            return os.fsdecode(last) if isinstance(last, bytes) else last
    return None


def _hook(event: str, args: tuple) -> None:
    if not _roots:
        return
    if event == "open":
        # open(path, mode, flags)
        path = args[0] if args else None
        mode = args[1] if len(args) > 1 else None
        flags = args[2] if len(args) > 2 else 0
        writes = False
        if isinstance(mode, str):
            writes = bool(_WRITE_MODES & set(mode))
        elif isinstance(flags, int) and flags:
            writes = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
        if writes and is_read_only(path):
            refuse(path, "write")
        return
    idx = _PATH_EVENTS.get(event)
    if idx is not None:
        for i in idx:
            if i < len(args) and is_read_only(args[i]):
                refuse(args[i], event.split(".")[-1])
        return
    if event == "subprocess.Popen" and len(args) > 1:
        target = _subprocess_target(args[1])
        if target:
            refuse(target, "write")


def install(config_manager: Any = None) -> None:
    """load the folders and install the guard, once per process"""
    global _installed
    load_roots(config_manager)
    with _lock:
        if _installed:
            return
        _installed = True
    sys.addaudithook(_hook)
    if _roots:
        logger.info("read-only library folders guarded: %s", ", ".join(_roots))


# findings whose fix doesn't touch the file they're about: a missing track
# downloads into the managed library, a dead file or a stale path is a
# database row, a merge is between artists. every other finding on a file in
# a read-only folder would be a fix soulsync can never apply
FINDINGS_SAFE_ON_READ_ONLY = frozenset({
    "incomplete_album", "missing_discography_release", "dead_file", "stale_index_path",
    "artist_merged_by_mistake", "artist_merge_made", "artist_merge_doubt", "canonical_version",
    "provider_id_mismatch", "wrong_recording", "changed_release_facts", "mass_metadata_change",
    "unknown_artist",
})


def skips_finding(finding_type: Any, file_path: Any) -> bool:
    """a finding soulsync shouldn't raise: its fix would change a file in a
    read-only folder, so it would sit on the Tools page forever"""
    return bool(file_path) and str(finding_type or "") not in FINDINGS_SAFE_ON_READ_ONLY \
        and is_read_only(file_path)


def reload_if_installed(config_manager: Any) -> None:
    """settings were saved: the guard follows them (a process that never
    installed it, a test or a cli tool, isn't touched)"""
    if _installed:
        load_roots(config_manager)


def problems(read_only: Iterable[Any], managed: Iterable[Any]) -> List[str]:
    """why a set of read-only folders can't be saved, plain words; [] when fine.
    a read-only folder can't hold the library soulsync files into, the
    download or staging folder, or another read-only folder"""
    out: List[str] = []
    ro = [(p, _norm_root(p)) for p in read_only or [] if isinstance(p, str) and p.strip()]
    mg = [(p, _norm_root(p)) for p in managed or [] if isinstance(p, str) and p.strip()]
    for raw, r in ro:
        if not r:
            continue
        for mraw, m in mg:
            if not m:
                continue
            if _inside(m, r):
                out.append(f"{raw} holds {mraw}, which SoulSync writes into. Pick a folder beside it, not above it.")
        for oraw, o in ro:
            if o and o != r and _inside(o, r):
                out.append(f"{oraw} is already inside {raw}.")
    return out


__all__ = ["CONFIG_KEY", "FINDINGS_SAFE_ON_READ_ONLY", "install", "is_read_only", "load_roots",
           "problems", "refuse", "root_of", "roots", "set_roots", "skips_finding"]
