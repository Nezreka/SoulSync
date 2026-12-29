"""the music behind another soulsync's link, copied here (#3121).

a link whose maker switched downloads on (core/player/share_files.py) gives its
songs as the files they are. this server opens it like any visitor, leaves out
what it has, and puts the rest in the Import folder, an album at a time: from
there they're filed like anything else that lands in it, under this server's
own names and rules.

nothing the other server says is trusted: the address goes through
core/player/follow_origin.py, a name only ever becomes a name we made, a file is
as big as was said or it's thrown away, and it has to be music.

one copy at a time. it's in the database, because opening a one-time link uses
it up: after a restart it goes on where it was, as long as the visit lasts (24
hours).
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import unicodedata
from collections import Counter
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from core.player import follow_origin as O
from core.player.playlist_follows import _config, _seal
from utils.logging_config import get_logger

logger = get_logger("player.link_import")

PERMISSION = "music.import"
RUNNING, DONE, STOPPED = "running", "done", "stopped"
# a song's. fetched: it's here, and waits for the rest of its album
WAITING, FETCHED, HERE, OWNED, FAILED = "waiting", "fetched", "here", "owned", "failed"
TRIES = 3
BUSY_WAIT = 30.0
SPARE = 500 * 1024 * 1024       # what stays free on the disk
KEPT = 20                       # finished ones the list still shows
PART = ".part"                  # not a music file yet, so nothing picks it up


def ensure_tables(cursor) -> None:
    cursor.execute("CREATE TABLE IF NOT EXISTS link_imports ("
                   "id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER NOT NULL, origin TEXT NOT NULL, "
                   "title TEXT NOT NULL, paths_sealed TEXT, until REAL NOT NULL, home INTEGER NOT NULL DEFAULT 0, "
                   "songs_json TEXT NOT NULL, state TEXT NOT NULL, note TEXT, created_at REAL NOT NULL, "
                   "finished_at REAL)")


_COLUMNS = ("id", "profile_id", "origin", "title", "paths_sealed", "until", "home", "songs_json", "state", "note",
            "created_at", "finished_at")
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM link_imports"  # noqa: S608 - literals


def _rows(db, tail: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        rows = [dict(zip(_COLUMNS, r, strict=True)) for r in conn.execute(f"{_SELECT} {tail}", args).fetchall()]
    return [{**r, "songs": json.loads(r.pop("songs_json"))} for r in rows]


def get(db, ident: Any) -> Optional[Dict[str, Any]]:
    return next(iter(_rows(db, "WHERE id = ?", (int(ident),))), None)


def _set(db, ident: int, **changes: Any) -> None:
    """only while it runs: a copy that was stopped stays stopped"""
    if "songs" in changes:
        changes["songs_json"] = json.dumps(changes.pop("songs"))
    with db._get_connection() as conn:
        conn.execute(f"UPDATE link_imports SET {', '.join(f'{k} = ?' for k in changes)} "  # noqa: S608 - our names
                     "WHERE id = ? AND state = ?", (*changes.values(), int(ident), RUNNING))
        conn.commit()


def view(row: Mapping[str, Any]) -> Dict[str, Any]:
    """as its owner sees it"""
    count = {s: sum(1 for x in row["songs"] if x["state"] == s) for s in (FETCHED, HERE, OWNED, FAILED)}
    return {**{k: row[k] for k in ("id", "title", "origin", "state", "note", "created_at", "finished_at")},
            "total": len(row["songs"]), "size": sum(x["size"] for x in row["songs"] if x["state"] != OWNED),
            "fetched": count[FETCHED], "copied": count[HERE], "owned": count[OWNED], "failed": count[FAILED]}


def listed(db, profile_id: int) -> List[Dict[str, Any]]:
    return [view(r) for r in _rows(db, "WHERE profile_id = ? ORDER BY id DESC LIMIT ?", (int(profile_id), KEPT))]


# ── starting one ─────────────────────────────────────────────────────────

class CantCopy(Exception):
    """in words for the person asking"""


def begin(db, profile_id: int, origin: str, token: str, *, home: bool) -> Dict[str, Any]:
    """opens the link and starts copying what isn't here. raises NotRead, CantCopy"""
    card = O.read_card(origin, token, home=home)
    if not card["files"]:
        raise CantCopy("This link plays, but its files can't be copied. Whoever made it can switch that on.")
    key, until = O.open_visit(origin, token, home=home)
    songs = O.read_files(origin, key, home=home)
    from core.audio_files import MUSIC_EXTENSIONS
    songs = [s for s in songs if s["ext"] in MUSIC_EXTENSIONS]
    if not songs:
        raise CantCopy("None of its files are there right now.")
    # who has one of these addresses has the file, so they're kept like a password
    paths = [s.pop("path") for s in songs]
    here = _owned(db, songs)
    for n, s in enumerate(songs):
        s.update(id=n, state=OWNED if n in here else WAITING)
    with db._get_connection() as conn:
        ident = conn.execute(
            "INSERT INTO link_imports (profile_id, origin, title, paths_sealed, until, home, songs_json, state, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (int(profile_id), origin, card["title"], _seal(json.dumps(paths)), until, int(home), json.dumps(songs), RUNNING,
             time.time())).lastrowid
        conn.execute("DELETE FROM link_imports WHERE state != ? AND profile_id = ? AND id NOT IN "
                     "(SELECT id FROM link_imports WHERE profile_id = ? ORDER BY id DESC LIMIT ?)",
                     (RUNNING, int(profile_id), int(profile_id), KEPT))
        conn.commit()
    wake(db)
    return get(db, ident)


def _plain(title: Any) -> str:
    """a title as it's said: brackets stay, marks and accents don't"""
    text = unicodedata.normalize("NFKD", str(title or "")).casefold()
    return " ".join("".join(c if c.isalnum() else " " for c in text if not unicodedata.combining(c)).split())


def _owned(db, songs: List[Dict[str, Any]]) -> set:
    """the places in ``songs`` of what has a file here, on that album. "(live)"
    or "(remastered)" doesn't matter, unless the link has both"""
    from core.friends.shelf import title_key
    here: Dict[str, set] = {}
    with db._get_connection() as conn:
        for artist in {s["album_artist"] for s in songs}:
            here[artist] = {(title_key(a), form(t)) for t, a in conn.execute(
                "SELECT t.title, al.title FROM lib2_artists ar JOIN lib2_albums al ON al.primary_artist_id = ar.id "
                "JOIN lib2_tracks t ON t.album_id = al.id JOIN lib2_track_files f ON f.track_id = t.id "
                "AND f.file_state = 'active' WHERE ar.name = ? COLLATE NOCASE", (artist,)).fetchall()
                for form in (_plain, lambda x: ("wide", title_key(x)))}
    wide = Counter((s["album_artist"], title_key(s["album"]), title_key(s["title"])) for s in songs)
    out = set()
    for n, s in enumerate(songs):
        album, key = title_key(s["album"]), title_key(s["title"])
        alone = wide[(s["album_artist"], album, key)] == 1
        if (album, _plain(s["title"])) in here[s["album_artist"]] or \
                (alone and (album, ("wide", key)) in here[s["album_artist"]]):
            out.add(n)
    return out


def stop(db, ident: int) -> bool:
    row = get(db, ident)
    if row is None or row["state"] != RUNNING:
        return False
    _set(db, ident, state=STOPPED, note="Stopped.", paths_sealed=None, finished_at=time.time())
    return True


# ── the copying ──────────────────────────────────────────────────────────

_lock = threading.Lock()
_worker: Optional[threading.Thread] = None


def wake(db) -> None:
    """there may be something to copy. also once at the start: what a restart
    cut off goes on"""
    global _worker
    with _lock:
        if _worker is not None and _worker.is_alive():
            return
        _worker = threading.Thread(target=_run, args=(db,), name="link-import", daemon=True)
        _worker.start()


def _run(db) -> None:
    global _worker
    while True:
        with _lock:
            row = next(iter(_rows(db, "WHERE state = ? ORDER BY id LIMIT 1", (RUNNING,))), None)
            if row is None:
                _worker = None
                return
        try:
            work(db, row)
        except Exception:  # noqa: BLE001 - this one is over, the next one has its turn
            logger.exception("copying from a link failed")
            _set(db, row["id"], state=STOPPED, note="Something went wrong here.", finished_at=time.time())


class Ended(Exception):
    """nothing more comes from there. the words say why"""


class Halted(Ended):
    """someone here stopped it"""


def _albums(songs: Iterable[Dict[str, Any]]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    from core.imports.paths import sanitize_filename
    groups: Dict[str, Tuple[str, List[Dict[str, Any]]]] = {}
    for s in songs:
        name = sanitize_filename(" - ".join(x for x in (s["album_artist"], s["album"]) if x) or "Shared music")
        groups.setdefault(name.casefold(), (name, []))[1].append(s)
    return list(groups.values())


def _name(s: Mapping[str, Any]) -> str:
    from core.imports.paths import sanitize_filename
    before = (f"{s['disc']}-" if s["disc"] > 1 else "") + (f"{s['number']:02d} " if s["number"] else "")
    return sanitize_filename(before + (s["title"] or "Song")) + s["ext"]


def work(db, row: Dict[str, Any], *, sleep: Callable[[float], None] = time.sleep, root: Optional[str] = None) -> None:
    """copies one, to its end"""
    if root is None:
        from core.imports.staging import get_staging_path
        root = get_staging_path()
    songs, ident, note = row["songs"], row["id"], None
    coming = [s for s in songs if s["state"] in (WAITING, FETCHED)]
    left = sum(s["size"] for s in coming)
    os.makedirs(root, exist_ok=True)
    try:
        paths = _paths(row)
        if left and shutil.disk_usage(root).free < left + SPARE:
            raise Ended("There isn't enough room on the disk with the Import folder.")
        for folder, album in _albums(coming):
            at = _place(root, folder)
            fetched, end = [], None
            for s in album:
                part = os.path.join(at, _name(s) + PART)
                try:
                    if _fetch(db, row, {**s, "path": paths[s["id"]]}, part, sleep=sleep):
                        fetched.append((s, part))
                    s["state"] = FETCHED if fetched and fetched[-1][0] is s else FAILED
                    _set(db, ident, songs=songs)
                except Ended as e:
                    end = e
                    break
            # all of it at once: an album half in the folder would be filed as half an album
            for s, part in fetched if not isinstance(end, Halted) else ():
                os.replace(part, part[:-len(PART)])
                s["state"] = HERE
            _tidy(at)
            _set(db, ident, songs=songs)
            if end is not None:
                raise end
    except Ended as e:
        note = str(e)
    copied, failed = (sum(1 for s in songs if s["state"] == x) for x in (HERE, FAILED))
    _set(db, ident, state=STOPPED if note else DONE, note=note, songs=songs, paths_sealed=None, finished_at=time.time())
    now = get(db, ident)
    if now and now["state"] != RUNNING and (copied or failed) and now["note"] == note:
        _say(row["title"], copied, failed)


def _paths(row: Mapping[str, Any]) -> List[str]:
    # sealed as json, it comes back as what it was
    paths = _config()._decrypt_value(row["paths_sealed"]) if row.get("paths_sealed") else None
    if not isinstance(paths, list) or len(paths) != len(row["songs"]):
        raise Ended("This server can't read the link it kept any more. Ask for a new one.")
    return paths


def _place(root: str, folder: str) -> str:
    """a folder for one album. never one with something in it, except what a
    restart cut off here"""
    n, at = 1, os.path.join(root, folder)
    while os.path.isdir(at) and not all(x.endswith(PART) for x in os.listdir(at)):
        n += 1
        at = os.path.join(root, f"{folder} ({n})")
    os.makedirs(at, exist_ok=True)
    return at


def _tidy(folder: str) -> None:
    for name in os.listdir(folder):
        if name.endswith(PART):
            os.remove(os.path.join(folder, name))
    if not os.listdir(folder):
        os.rmdir(folder)


def _fetch(db, row: Mapping[str, Any], s: Mapping[str, Any], part: str, *, sleep: Callable[[float], None]) -> bool:
    """is the song at ``part`` now. raises Ended when none of the others will come either"""
    import requests
    tries = 0
    while True:
        now = get(db, row["id"])
        if now is None or now["state"] != RUNNING:
            raise Halted("Stopped.")
        if time.time() >= row["until"]:
            raise Ended("The link's 24 hours were over before everything was here.")
        try:
            have = os.path.getsize(part) if os.path.exists(part) else 0
            if have == s["size"] and _is_music(part, s["ext"]):
                return True             # from before a restart
            if have >= s["size"]:
                have = 0
            status = _pull(row, s, part, have)
        except (O.NotRead, requests.RequestException):
            status = 0
        if status in (200, 206):
            if os.path.getsize(part) == s["size"] and _is_music(part, s["ext"]):
                return True
            if os.path.getsize(part) >= s["size"]:
                os.remove(part)
        elif status == 503:
            # its places are taken. that isn't a try
            sleep(BUSY_WAIT)
            continue
        elif status in (403, 410):
            raise Ended("The link was ended, or doesn't give its files any more.")
        tries += 1
        if tries >= TRIES or status == 404:
            return False
        sleep(5.0 * tries)


def _pull(row: Mapping[str, Any], s: Mapping[str, Any], part: str, have: int) -> int:
    """the status it answered with, and its bytes at the end of ``part``"""
    resp = O.sound(row["origin"], s["path"], f"bytes={have}-" if have else None, home=bool(row["home"]))
    try:
        if resp.status_code not in (200, 206):
            return resp.status_code
        got = have if resp.status_code == 206 else 0
        with open(part, "ab" if got else "wb") as f:
            for chunk in resp.iter_content(256 * 1024):
                got += len(chunk)
                if got > s["size"]:
                    break               # more than it said: whatever that is, it isn't that song
                f.write(chunk)
        if got > s["size"]:
            os.remove(part)
            return 404
        return resp.status_code
    finally:
        resp.close()


def _is_music(path: str, ext: str) -> bool:
    try:
        import mutagen
        with open(path, "rb") as f:
            # the name on the disk ends in .part, and mutagen looks at that too
            f.seek(0)
            named = _Named(f, "song" + ext)
            found = mutagen.File(named)
        return found is not None and getattr(found, "info", None) is not None
    except Exception:  # noqa: BLE001 - it can't be read as music, whatever it is
        return False


class _Named:
    def __init__(self, f, name: str):
        self._f, self.name = f, name

    def __getattr__(self, key: str):
        return getattr(self._f, key)


def _say(title: str, copied: int, failed: int) -> None:
    try:
        from core.runtime_state import add_activity_item
        words = f"{copied} song{'' if copied == 1 else 's'} in the Import folder"
        add_activity_item("⬇️", f"Copied from a link: {title}",
                          words + (f", {failed} didn't come through" if failed else ""), "Now")
    except Exception:  # noqa: BLE001 - the copy is done either way
        logger.debug("no activity line for a copied link", exc_info=True)


__all__ = ["PERMISSION", "ensure_tables", "begin", "stop", "get", "listed", "view", "wake", "work", "CantCopy",
           "RUNNING", "DONE", "STOPPED"]
