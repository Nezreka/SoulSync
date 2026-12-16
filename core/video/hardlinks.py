"""Can a torrent's file go into the library as a hardlink, and did it (#2763).

A hardlink is the same file under a second name: the torrent keeps seeding
the bytes the library plays, and the disk holds them once. It can only be
made inside one mount. In Docker the download folder and the library are
usually two volume mounts (``-v /data/torrents:/downloads -v
/data/media:/library``), and a link between them fails with EXDEV even when
both sit on one physical disk. The import then copies, which is correct but
takes the disk twice, and it used to say so only in an info log line.

This module keeps that from being silent:

* ``note_result`` records what the last torrent import did, logs a failed
  link once per pair of mounts (a warning, not a line per file), and keeps
  the outcome for the settings row and the health check;
* ``check`` makes a real hardlink between two folders and says what happened,
  for the "Check hardlinks" button;

Mount points are read from ``/proc/self/mountinfo`` (a bind mount of the same
file system shares its ``st_dev``, so ``os.path.ismount`` can't see it), with
an ``ismount`` walk where there is no procfs.
"""

from __future__ import annotations

import errno
import json
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.hardlinks")

# where the last torrent import's outcome is kept (video_settings)
SETTING_KEY = "hardlink_last_result"
PROBE_PREFIX = ".soulsync-linkcheck-"

_lock = threading.Lock()
_warned: set = set()          # (src mount, dst mount) pairs already logged
_last: Optional[dict] = None  # this process's latest outcome


def _unescape(field: str) -> str:
    # mountinfo escapes space, tab, newline and backslash as octal
    out, i = [], 0
    while i < len(field):
        if field[i] == "\\" and i + 3 < len(field) and field[i + 1:i + 4].isdigit():
            out.append(chr(int(field[i + 1:i + 4], 8)))
            i += 4
        else:
            out.append(field[i])
            i += 1
    return "".join(out)


def mount_points(mountinfo: str = "/proc/self/mountinfo") -> List[str]:
    """every mount point the process sees, or [] without procfs"""
    try:
        with open(mountinfo, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        parts = line.split(" ")
        if len(parts) > 4:
            out.append(_unescape(parts[4]))
    return out


def mount_of(path: str, mounts: Optional[List[str]] = None) -> str:
    """the mount point holding ``path``: the longest mount point it sits
    under. Falls back to walking up until ``os.path.ismount``."""
    p = os.path.abspath(str(path or "") or ".")
    try:
        p = os.path.realpath(p)
    except OSError:
        pass
    if mounts is None:
        mounts = mount_points()
    best = ""
    for m in mounts:
        mm = m.rstrip("/") or "/"
        if p == mm or p.startswith(mm.rstrip("/") + "/") or mm == "/":
            if len(mm) > len(best):
                best = mm
    if best:
        return best
    cur = p
    while True:
        try:
            if os.path.ismount(cur):
                return cur
        except OSError:
            pass
        parent = os.path.dirname(cur)
        if parent == cur:
            return cur
        cur = parent


def _folder(path: str) -> str:
    p = str(path or "")
    return p if os.path.isdir(p) else (os.path.dirname(p) or p)


def explain(src: str, dst: str, error: Any = None, *,
            src_mount: Optional[str] = None, dst_mount: Optional[str] = None) -> str:
    """the sentence the settings row and the health check show"""
    code = getattr(error, "errno", None)
    if src_mount is None:
        src_mount = mount_of(src)
    if dst_mount is None:
        dst_mount = mount_of(dst)
    if code == errno.EXDEV or (src_mount and dst_mount and src_mount != dst_mount):
        return ("Hardlinks aren't possible here: %s and %s are on different mounts. "
                "Mount a common parent folder into the container."
                % (_folder(src), _folder(dst)))
    if code in (errno.EPERM, errno.EACCES):
        return ("Hardlinks aren't possible here: the file system or share at %s refuses "
                "them (%s). Files are copied instead." % (_folder(dst), error))
    return "Hardlinks aren't possible here: %s. Files are copied instead." % (error or "the link failed")


def note_result(src_path: str, dest_path: str, linked: bool, error: Any = None) -> dict:
    """record what a torrent import did. A failed link is logged as a warning
    once per pair of mounts; every outcome becomes the latest one, which the
    organizer keeps in the database (``remember``)."""
    global _last
    src_mount, dst_mount = mount_of(src_path), mount_of(os.path.dirname(str(dest_path or "")))
    info = {"ok": bool(linked), "at": int(time.time()),
            "download_dir": _folder(os.path.dirname(str(src_path or ""))),
            "library_dir": os.path.dirname(str(dest_path or "")),
            "download_mount": src_mount, "library_mount": dst_mount,
            "error": None if linked else (str(error) if error else "the link failed"),
            "errno": None if linked else getattr(error, "errno", None)}
    info["message"] = (
        "Hardlinked: the torrent and the library share one file on disk, so it takes the space once."
        if linked else explain(src_path, dest_path, error, src_mount=src_mount, dst_mount=dst_mount))
    with _lock:
        _last = info
        pair = (src_mount, dst_mount)
        first = not linked and pair not in _warned
        if first:
            _warned.add(pair)
    if first:
        logger.warning("video import: couldn't hardlink from %s into %s (%s). %s",
                       info["download_dir"], info["library_dir"], info["error"], info["message"])
    return info


def remember(db, info: Optional[dict]) -> None:
    """keep the latest outcome in the video settings, best effort"""
    if not info or db is None:
        return
    try:
        db.set_setting(SETTING_KEY, json.dumps(info))
    except Exception:   # noqa: BLE001 - a status line, never the import
        logger.debug("could not keep the hardlink result", exc_info=True)


def last_result(db=None) -> Optional[dict]:
    """the latest outcome kept in the database (the organizer keeps every
    one); this process's own only when there is no database to ask"""
    if db is None:
        with _lock:
            return dict(_last) if _last is not None else None
    try:
        raw = db.get_setting(SETTING_KEY)
        val = json.loads(raw) if raw else None
        return val if isinstance(val, dict) else None
    except Exception:   # noqa: BLE001
        return None


def check(download_dir: str, library_dir: str) -> dict:
    """make a real hardlink from ``download_dir`` into ``library_dir`` and
    say what happened: {ok, download_dir, library_dir, download_mount,
    library_mount, error, message}. Cleans up after itself."""
    out: Dict[str, Any] = {"ok": False, "download_dir": download_dir, "library_dir": library_dir,
                           "download_mount": None, "library_mount": None,
                           "error": None, "message": ""}
    for label, p in (("download", download_dir), ("library", library_dir)):
        if not p or not os.path.isdir(p):
            out["error"] = "the %s folder isn't there" % label
            out["message"] = "Couldn't check: the %s folder %s isn't there." % (label, p or "(not set)")
            return out
    out["download_mount"], out["library_mount"] = mount_of(download_dir), mount_of(library_dir)
    token = secrets.token_hex(6)
    a = os.path.join(download_dir, PROBE_PREFIX + token)
    b = os.path.join(library_dir, PROBE_PREFIX + token)
    made = []           # only what this call created is removed after
    try:
        with open(a, "xb") as fh:
            made.append(a)
            fh.write(b"soulsync hardlink check\n")
        try:
            os.link(a, b)
            made.append(b)
            out["ok"] = os.path.samefile(a, b)
            if not out["ok"]:
                out["error"] = "the second name isn't the same file"
        except OSError as exc:
            out["error"] = str(exc) or exc.__class__.__name__
            out["message"] = explain(download_dir, library_dir, exc,
                                     src_mount=out["download_mount"],
                                     dst_mount=out["library_mount"])
    except OSError as exc:
        out["error"] = str(exc) or exc.__class__.__name__
        out["message"] = "Couldn't write a test file in %s: %s" % (download_dir, out["error"])
    finally:
        for p in made:
            try:
                os.remove(p)
            except OSError:
                pass
    if out["ok"]:
        out["message"] = ("Hardlinks work: %s and %s share a mount, so a seeding torrent "
                          "takes the disk once." % (download_dir, library_dir))
    elif not out["message"]:
        out["message"] = explain(download_dir, library_dir, out["error"],
                                 src_mount=out["download_mount"], dst_mount=out["library_mount"])
    return out


def pairs_to_check(download_dirs: List[str], library_dirs: List[str], limit: int = 6) -> List[tuple]:
    """(download folder, library folder) pairs worth a real link test: every
    download folder against every library folder, folders that exist only,
    and one pair per pair of mounts (two library folders on one mount answer
    the same)"""
    out, seen = [], set()
    dls = [d for d in dict.fromkeys(str(x or "").strip() for x in download_dirs) if d and os.path.isdir(d)]
    libs = [d for d in dict.fromkeys(str(x or "").strip() for x in library_dirs) if d and os.path.isdir(d)]
    mounts = mount_points()
    for d in dls:
        for lib in libs:
            key = (mount_of(d, mounts), mount_of(lib, mounts))
            if key in seen:
                continue
            seen.add(key)
            out.append((d, lib))
            if len(out) >= limit:
                return out
    return out


def remember_check(db, result: dict) -> None:
    """a passing Check hardlinks is the newest word: the copied-not-linked
    warning clears until a torrent import says otherwise"""
    global _last
    if not result or not result.get("ok"):
        return
    info = {"ok": True, "at": int(time.time()), "checked": True,
            "download_dir": result.get("download_dir"), "library_dir": result.get("library_dir"),
            "download_mount": result.get("download_mount"),
            "library_mount": result.get("library_mount"), "error": None, "errno": None,
            "message": result.get("message") or "Hardlinks work"}
    with _lock:
        _last = info
    remember(db, info)


def transfer_note(how: str, message: str = "") -> str:
    """the download row's import note: how the file went in, as JSON"""
    return json.dumps({"transfer": how, "transfer_note": message})


def _reset_for_tests() -> None:
    global _last
    with _lock:
        _last = None
        _warned.clear()


__all__ = ["mount_points", "mount_of", "explain", "note_result", "remember", "last_result",
           "check", "remember_check", "pairs_to_check", "transfer_note", "SETTING_KEY"]
