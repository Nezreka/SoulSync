"""check a folder the setup flow is about to save.

answers the questions people get wrong on day one: does it exist, can
soulsync write there, how much room is left, and is it a windows path typed
into a linux container. a check creates nothing, a missing folder only reports
whether it could be. the setup guide's last step asks for the missing ones to
be made (``create``): it has just told the person they are.

two softer notes ride along for the settings page: a folder sitting inside
another one being checked (``inside``: that row's key), and in docker a folder
on no mapped volume (``unmapped``), which lives in the container and is gone
the next time it's recreated.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from typing import Callable, Optional

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def _nearest_existing_parent(path: str, isdir: Callable[[str], bool]) -> Optional[str]:
    current = os.path.dirname(os.path.abspath(path))
    while current:
        if isdir(current):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    return None


def _probe_writable(folder: str) -> bool:
    """os.access lies on network shares and some docker mounts, so write a
    throwaway file instead"""
    try:
        fd, name = tempfile.mkstemp(prefix=".soulsync-write-test-", dir=folder)
        os.close(fd)
        os.remove(name)
        return True
    except OSError:
        return False


def _is_read_only_mount(folder: str) -> bool:
    """is the filesystem itself mounted read-only (docker :ro, an ro nfs
    export): no owner or PUID change can make that writable (#2743)"""
    try:
        return bool(os.statvfs(folder).f_flag & getattr(os, "ST_RDONLY", 1))
    except (OSError, AttributeError):
        return False


READ_ONLY_MESSAGE = (
    "This folder is on a read-only mount. SoulSync can read from it (scans, "
    "import previews, playing), but filing, renaming and downloads need a "
    "folder it can write to. Changing the owner or PUID/PGID won't help: "
    "mount it read-write if SoulSync should write here"
)


def _runs_as() -> Optional[tuple]:
    """(uid, gid) soulsync runs as, None where there's no such thing (windows)"""
    try:
        return os.getuid(), os.getgid()
    except AttributeError:
        return None


def _owner(path: str) -> Optional[tuple]:
    try:
        st = os.stat(path)
        return st.st_uid, st.st_gid
    except (OSError, AttributeError):
        return None


def _can_change(st, uid: int, gid: int) -> bool:
    """write bits only, no probe: whether this user may change the entry"""
    if uid == 0:
        return True
    if st.st_uid == uid:
        return bool(st.st_mode & 0o200)
    if st.st_gid == gid:
        return bool(st.st_mode & 0o020)
    return bool(st.st_mode & 0o002)


# the check runs as someone types a path, so the look is small and remembered
SAMPLE_ENTRIES = 2000      # files and folders looked at inside a folder
SAMPLE_SECONDS = 0.75
CACHE_SECONDS = 120.0
_stuck_cache: dict = {}


def stuck_files(folder: str, who: tuple, *, limit: int = SAMPLE_ENTRIES,
                seconds: float = SAMPLE_SECONDS, clock=time.monotonic) -> Optional[dict]:
    """files and folders inside ``folder`` soulsync can't change (another
    owner, no write bit), from a capped look: a library half owned by root
    lets soulsync write new albums but fails every retag, move and delete on
    the old ones. None when everything looked at is fine"""
    uid, gid = who
    deadline = clock() + seconds
    looked = stuck = 0
    owners: dict = {}
    example = ""
    full_stop = False
    try:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in dirs + files:
                if looked >= limit or clock() > deadline:
                    full_stop = True
                    break
                looked += 1
                full = os.path.join(root, name)
                try:
                    st = os.lstat(full)
                except OSError:
                    continue
                if _can_change(st, uid, gid):
                    continue
                stuck += 1
                key = (st.st_uid, st.st_gid)
                owners[key] = owners.get(key, 0) + 1
                if not example:
                    example = full
            if full_stop:
                break
    except OSError:
        return None
    if not stuck:
        return None
    top = max(owners, key=owners.get)
    return {"count": stuck, "looked": looked, "owner": "%s:%s" % top, "example": example,
            "partial": full_stop}


def cached_stuck_files(folder: str, who: tuple, *, clock=time.monotonic) -> Optional[dict]:
    key = (folder, who)
    hit = _stuck_cache.get(key)
    if hit and clock() - hit[0] < CACHE_SECONDS:
        return hit[1]
    found = stuck_files(folder, who)
    if len(_stuck_cache) > 64:
        _stuck_cache.clear()
    _stuck_cache[key] = (clock(), found)
    return found


def _owner_label(owner: Optional[tuple]) -> str:
    if not owner:
        return "another user"
    return "%s:%s%s" % (owner[0], owner[1], " (root)" if owner[0] == 0 else "")


def check_path(path: str, *, docker: bool,
               isdir: Callable[[str], bool] = os.path.isdir,
               exists: Callable[[str], bool] = os.path.exists,
               writable: Callable[[str], bool] = _probe_writable,
               disk_usage: Callable[[str], object] = shutil.disk_usage,
               runs_as: Callable[[], Optional[tuple]] = _runs_as,
               owner_of: Callable[[str], Optional[tuple]] = _owner,
               read_only: Callable[[str], bool] = _is_read_only_mount,
               scan_stuck: Optional[Callable[[str, tuple], Optional[dict]]] = cached_stuck_files) -> dict:
    """{state, message, free_bytes, resolved}. state is ok, create (missing but
    its parent is writable, soulsync makes it on first use) or problem"""
    raw = (path or "").strip()
    out = {"path": raw, "resolved": "", "state": "problem", "message": "", "free_bytes": None}
    if not raw:
        out["message"] = "Pick a folder"
        return out
    if "\x00" in raw:
        out["message"] = "That isn't a valid folder path"
        return out
    if docker and _WINDOWS_DRIVE.match(raw):
        out["message"] = ("That's a Windows path. Inside Docker use the container path "
                          "from your compose file, like /app/downloads")
        return out

    resolved = os.path.abspath(raw)
    out["resolved"] = resolved

    def free(folder):
        try:
            return int(disk_usage(folder).free)
        except OSError:
            return None

    if exists(resolved) and not isdir(resolved):
        out["message"] = "That's a file, not a folder"
        return out

    if isdir(resolved):
        out["free_bytes"] = free(resolved)
        who = runs_as()
        if not writable(resolved):
            if read_only(resolved):
                out["read_only"] = True
                out["message"] = READ_ONLY_MESSAGE
                return out
            out["message"] = _cant_write(who, owner_of(resolved), docker)
            return out
        out["state"] = "ok"
        if who is not None and scan_stuck is not None:
            stuck = scan_stuck(resolved, who)
            if stuck:
                out["stuck"] = stuck
                out["note"] = _stuck_note(stuck, who)
        return out

    parent = _nearest_existing_parent(resolved, isdir)
    if parent is None or not writable(parent):
        out["message"] = ("This folder doesn't exist and SoulSync can't create it. "
                          + ("Is the volume mapped in your compose file?" if docker
                             else "Create it first, or pick another"))
        return out
    out["free_bytes"] = free(parent)
    out["state"] = "create"
    out["message"] = "Doesn't exist yet. SoulSync creates it on first use"
    return out


def _cant_write(who: Optional[tuple], owner: Optional[tuple], docker: bool) -> str:
    if who is None or owner is None:
        return ("SoulSync can't write here. Check the folder's owner, "
                "or PUID and PGID in Docker")
    me = "%s:%s" % who
    chown = "sudo chown -R %s <the folder on the host>" % me
    if docker and owner[0] != 0:
        fix = "set PUID=%s and PGID=%s in Docker, or run %s" % (owner[0], owner[1], chown)
    else:
        fix = "run %s" % chown
    return ("SoulSync runs as %s and this folder belongs to %s, so it can't write here. "
            "To fix it, %s" % (me, _owner_label(owner), fix))


def _stuck_note(stuck: dict, who: tuple) -> str:
    me = "%s:%s" % who
    owner = tuple(int(x) for x in stuck["owner"].split(":"))
    count = "%s%s" % (stuck["count"], "+" if stuck.get("partial") else "")
    return ("%s files or folders in here belong to %s and SoulSync (%s) can't change them, "
            "so retagging, moving or deleting them fails. To fix it, run sudo chown -R %s "
            "<the folder on the host>" % (count, _owner_label(owner), me, me))


def _unescape_mount(field: str) -> str:
    # mountinfo writes a space as \040, a tab as \011 and so on
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def mount_points(mountinfo: str = "/proc/self/mountinfo") -> list:
    """every mount point this process sees, [] when it can't tell"""
    try:
        with open(mountinfo, encoding="utf-8", errors="replace") as fh:
            return [_unescape_mount(line.split()[4]) for line in fh if len(line.split()) > 4]
    except OSError:
        return []


def _within(child: str, parent: str) -> bool:
    if parent == "/":
        return child.startswith("/")
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def _inside(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:   # different drives on windows
        return False


def on_mapped_volume(resolved: str, mounts: list) -> Optional[bool]:
    """False when the deepest mount holding the folder is the container's own
    root, None when there's nothing to go on"""
    if not mounts or not resolved.startswith("/"):
        return None
    deepest = max((m for m in mounts if _within(resolved, m)), key=len, default=None)
    if deepest is None:
        return None
    return deepest != "/"


def _make(path: str, before: dict, *, docker: bool, **kwargs) -> dict:
    """make a folder that was only missing, and look at it again"""
    try:
        os.makedirs(before["resolved"], exist_ok=True)
    except OSError as exc:
        return {**before, "state": "problem",
                "message": "SoulSync couldn't create this folder: %s" % (exc.strerror or exc)}
    return check_path(path, docker=docker, **kwargs)


def check_paths(paths: dict, *, docker: bool, mounts: Optional[list] = None,
                create: bool = False, **kwargs) -> dict:
    """check several at once and flag two rows pointing at the same folder,
    a download folder that is also the library is how half-finished albums
    end up in plex. ``create`` makes the ones that are only missing"""
    results = {key: check_path(value, docker=docker, **kwargs)
               for key, value in (paths or {}).items()}
    seen = {}
    for key, result in results.items():
        resolved = result.get("resolved")
        if not resolved:
            continue
        norm = os.path.normcase(os.path.normpath(resolved))
        if norm in seen and result["state"] != "problem":
            result["state"] = "problem"
            result["message"] = "Same folder as another row. Each one needs its own"
        seen.setdefault(norm, key)
    if create:
        for key, result in results.items():
            if result["state"] == "create":
                results[key] = _make(paths[key], result, docker=docker, **kwargs)
    # a folder inside another row's folder: the library inside the download
    # folder gets half-finished files scanned, the other way round imports
    # the library into itself
    norms = {key: os.path.normcase(os.path.normpath(r["resolved"]))
             for key, r in results.items() if r.get("resolved")}
    for key, norm in norms.items():
        parents = [other for other, onorm in norms.items()
                   if other != key and onorm != norm and _inside(norm, onorm)]
        if parents:
            results[key]["inside"] = max(parents, key=lambda other: len(norms[other]))
    if docker:
        mounts = mount_points() if mounts is None else mounts
        for result in results.values():
            if result.get("resolved") and result["state"] != "problem":
                if on_mapped_volume(result["resolved"], mounts) is False:
                    result["unmapped"] = True
    return results
