"""a watched folder for playlist files (#3156).

drop csv, tsv, txt, m3u files or a zip of them into it and each becomes a
mirrored playlist, one after the other. a file that's in goes to processed/, one that can't be
read to failed/ with the reason beside it. the files themselves are the queue:
nothing is lost when SoulSync restarts in the middle of a hundred.

the same file dropped again updates the playlist it made (file_lists.key).

only files right in the folder count, only ones nobody is still writing, and
never a folder SoulSync keeps music in: the m3u files there belong to it.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from core.playlists import file_lists
from utils.logging_config import get_logger

logger = get_logger("playlists.file_folder")

KEY = "playlists.file_folder"
DONE, FAILED = "processed", "failed"
REASON = ".error.txt"

LOOK_EVERY = 30.0
#: a file written this recently may still be copying
QUIET_SECONDS = 5.0
#: playlists still being identified before the next file waits. looking songs
#: up is what takes long, and a hundred lists at once would only fill a queue
#: that a restart forgets
MAX_WAITING = 3
SHOWN = 50


def settings(config: Any) -> Dict[str, Any]:
    raw = config.get(KEY, None)
    raw = raw if isinstance(raw, dict) else {}
    try:
        profile_id = int(raw.get("profile_id") or 1)
    except (TypeError, ValueError):
        profile_id = 1
    return {"on": raw.get("on") is True, "path": str(raw.get("path") or "").strip(), "profile_id": profile_id}


def default_path() -> str:
    """beside the database: a folder every install can write to, also in docker"""
    from core.data_dir import data_path
    return os.path.abspath(data_path("playlist-files"))


def resolve(path: str) -> str:
    from core.imports.paths import config_root_path
    if not path:
        return default_path()
    # half a path would land wherever the server was started from
    return config_root_path(path) if re.match(r'([A-Za-z]:)?[\\/]|~', path) else path


def _key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def refused(path: str, config: Any) -> Optional[str]:
    """why this can't be the folder, or None"""
    from core.library.path_moves import library_roots
    if not os.path.isabs(path):
        return "Give the whole path, from the start."
    here = _key(path)
    if any(_inside(here, root.key) for root in library_roots(config)):
        return "That's inside your music library, and the playlist files there belong to it. Pick another folder."
    for setting, name in (("soulseek.download_path", "download folder"), ("import.staging_path", "Import folder")):
        own = str(config.get(setting, "") or "").strip()
        if own and _inside(here, _key(resolve(own))):
            return f"That's inside the {name}, which SoulSync tidies up by itself. Pick another folder."
    return None


def not_writable(path: str) -> Optional[str]:
    """makes the folder and its two subfolders. a file that can't be moved away
    would be imported again and again, so nothing is read before this works."""
    try:
        for folder in (path, os.path.join(path, DONE), os.path.join(path, FAILED)):
            os.makedirs(folder, exist_ok=True)
        probe = os.path.join(path, f".soulsync-{os.getpid()}")
        with open(probe, "w", encoding="utf-8"):
            pass
        os.replace(probe, os.path.join(path, DONE, os.path.basename(probe)))
        os.remove(os.path.join(path, DONE, os.path.basename(probe)))
        return None
    except OSError as e:
        return f"SoulSync can't write in that folder ({e.strerror or e})."


def _wanted(name: str) -> bool:
    ext = os.path.splitext(name)[1].lower()
    return not name.startswith((".", "~")) and (ext in file_lists.TYPES or ext == file_lists.ZIP)


def _free_name(folder: str, name: str) -> str:
    target = os.path.join(folder, name)
    if not os.path.exists(target):
        return target
    stem, ext = os.path.splitext(name)
    stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
    target = os.path.join(folder, f"{stem} {stamp}{ext}")
    n = 2
    while os.path.exists(target):
        target = os.path.join(folder, f"{stem} {stamp} {n}{ext}")
        n += 1
    return target


class FileFolder:
    """``keep(playlist, profile_id)`` saves one playlist and raises when it
    can't. ``waiting()`` is how many playlists are still being identified."""

    def __init__(self, config: Any, keep: Callable[[Dict[str, Any], int], Any],
                 waiting: Callable[[], int] = lambda: 0):
        self.config, self.keep, self.waiting = config, keep, waiting
        self._lock = threading.Lock()
        self._one = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._seen: Dict[str, tuple] = {}
        #: read, but they couldn't be moved away: never a second time
        self._stuck: Dict[str, tuple] = {}
        self._stuck_why = ""
        self.problem: Optional[str] = None
        self.now: Optional[str] = None
        self.last: Optional[Dict[str, Any]] = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def start(self) -> None:
        with self._lock:
            if self.running or not settings(self.config)["on"]:
                return
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(self._stop,),
                                            name="playlist-files", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            self._wake.set()

    def nudge(self) -> None:
        self._wake.set()

    def _run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            pause = LOOK_EVERY
            try:
                if self.look(stop):
                    pause = 1.0
            except Exception:  # noqa: BLE001 - the next look tries again
                logger.exception("looking into the playlist folder failed")
            self._wake.wait(pause)
            self._wake.clear()

    def ready(self, folder: str) -> List[str]:
        """the files that are whole: not written to for a moment, and the same
        size as at the look before"""
        seen, out = {}, []
        with os.scandir(folder) as entries:
            for entry in entries:
                if not _wanted(entry.name) or not entry.is_file(follow_symlinks=False):
                    continue
                info = entry.stat(follow_symlinks=False)
                mark = (info.st_size, info.st_mtime_ns)
                seen[entry.name] = mark
                if self._stuck.get(entry.name) == mark:
                    continue
                if self._seen.get(entry.name) == mark and abs(time.time() - info.st_mtime) >= QUIET_SECONDS:
                    out.append((info.st_mtime_ns, entry.name))
        self._seen = seen
        return [name for _, name in sorted(out)]

    def look(self, stop: Optional[threading.Event] = None) -> bool:
        """takes one file. True when there may be another one right away."""
        with self._one:
            now = settings(self.config)
            if not now["on"]:
                return False
            folder = resolve(now["path"])
            self.problem = refused(folder, self.config)
            if not self.problem and not os.path.isdir(folder):
                # a share that's away. making it here would fill the wrong disk
                self.problem = "The folder isn't there right now."
            if self.problem:
                return False
            before = set(self._seen)
            names = self.ready(folder)
            self._stuck = {name: mark for name, mark in self._stuck.items() if self._seen.get(name) == mark}
            self.problem = self._stuck_why if self._stuck else None
            if not names:
                # just arrived: look again soon instead of in twenty seconds
                return bool(set(self._seen) - before)
            if self.waiting() >= MAX_WAITING:
                return False
            blocked = not_writable(folder)
            if blocked:
                self.problem = blocked
                return False
            for name in names:
                if stop is not None and stop.is_set():
                    return False
                self.now = name
                try:
                    if self._take(folder, name, now["profile_id"]):
                        return len(names) > 1
                finally:
                    self.now = None
            return False

    def _take(self, folder: str, name: str, profile_id: int) -> bool:
        """False: it can't be opened yet"""
        path = os.path.join(folder, name)
        try:
            found = file_lists.read_any(name, path)
        except OSError as e:
            # locked by whoever writes it, or gone again
            logger.info("playlist file %s can't be opened yet: %s", name, e)
            return False
        wrong = list(found["unreadable"])
        if found.get("newpipe"):
            wrong.append({"file": name, "error": "it's a NewPipe backup. Import it on the Playlists page, "
                                                 "where you can pick which playlists you want"})
        kept = []
        for playlist in found["playlists"]:
            try:
                self.keep(playlist, profile_id)
                kept.append(playlist["name"])
            except Exception as e:  # noqa: BLE001 - one bad list doesn't take the others along
                logger.warning("playlist %s from %s wasn't saved: %s", playlist["name"], name, e)
                wrong.append({"file": playlist["file"], "error": f"it couldn't be saved ({e})"})
        target = _free_name(os.path.join(folder, DONE if kept else FAILED), name)
        try:
            shutil.move(path, target)
        except OSError as e:
            self._stuck[name] = self._seen.get(name, ())
            self.problem = self._stuck_why = f"{name} was read, but it can't be moved away ({e.strerror or e})."
        if wrong:
            # beside the file, or by its name when most of its zip did come in
            note = os.path.join(folder, FAILED, os.path.basename(target) + REASON)
            with open(note, "w", encoding="utf-8") as fh:
                fh.writelines((f"{w['file']}: " if len(wrong) > 1 or w["file"] != name else "") + w["error"] + "\n"
                              for w in wrong)
        self.last = {"file": name, "playlists": kept[:SHOWN], "count": len(kept), "failed": len(wrong),
                     "at": time.time()}
        logger.info("playlist file %s: %d playlists in, %d couldn't be read", name, len(kept), len(wrong))
        return True

    def status(self) -> Dict[str, Any]:
        now = settings(self.config)
        folder = resolve(now["path"])
        waiting = done = 0
        failed: List[Dict[str, Any]] = []
        if now["on"]:
            try:
                waiting = sum(_wanted(n) for n in os.listdir(folder))
                done = sum(_wanted(n) for n in os.listdir(os.path.join(folder, DONE)))
                notes = [e for e in os.scandir(os.path.join(folder, FAILED)) if e.name.endswith(REASON)]
                for note in sorted(notes, key=lambda e: e.stat().st_mtime, reverse=True)[:SHOWN]:
                    with open(note.path, encoding="utf-8", errors="replace") as fh:
                        failed.append({"file": note.name[:-len(REASON)], "error": fh.read(2000).strip(),
                                       "at": note.stat().st_mtime})
            except OSError as e:
                logger.debug("playlist folder can't be read: %s", e)
        return {"on": now["on"], "path": now["path"], "folder": folder, "default": default_path(),
                "profile_id": now["profile_id"], "running": self.running, "problem": self.problem,
                "waiting": waiting, "done": done, "failed": failed, "now": self.now, "last": self.last}


_service: Optional[FileFolder] = None


def install(service: FileFolder) -> FileFolder:
    global _service
    _service = service
    return service


def get_service() -> Optional[FileFolder]:
    return _service
