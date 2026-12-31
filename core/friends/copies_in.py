"""copies of a friend's titles and songs on their way into this library.

a copy starts as an ask (``request``). the friend's server says yes, no, or
that its admin has to look first; nothing downloads and nothing counts as a
download until it is a yes. then it is a source like any other: the video
side's download row carries the copy's ref where a torrent would carry its
hash, the music side runs it as the ``friend`` plugin, and the import files it.

the friend decides the speed. what stops half way, on either side, carries on
from the last byte; a friend that is away is waited for.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

from core.friends import shelf as SHELF
from core.friends import store as S
from core.friends import wire as W
from utils.logging_config import get_logger

logger = get_logger("friend_copies")

PEER_COPIES = W.PEER + "/copies"
FILE = "/api/player/copy/file/"
SOURCE = "friend"
BATCH = 40

ASKED, READY, QUEUED, RUNNING, DONE = "asked", "ready", "queued", "running", "done"
REFUSED, GONE, FAILED, CANCELLED = "refused", "gone", "failed", "cancelled"
WAITING = (ASKED, READY)
MOVING = (QUEUED, RUNNING)
OVER = (DONE, REFUSED, GONE, FAILED, CANCELLED)

CHECK_EVERY = 120.0
GIVE_UP = 3 * 86400.0            # not a byte in this long
ASK_EXPIRES = 30 * 86400.0
KEEP = 30 * 86400.0


def ensure_tables(cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS friend_pulls (
            ref TEXT PRIMARY KEY,
            friend_id INTEGER NOT NULL,
            friend_name TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL,
            item_id INTEGER NOT NULL,
            copy_id TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            subtitle TEXT NOT NULL DEFAULT '',
            size INTEGER NOT NULL DEFAULT 0,
            ext TEXT NOT NULL DEFAULT '',
            etag TEXT NOT NULL DEFAULT '',
            got INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            path TEXT NOT NULL DEFAULT '',
            asked_by TEXT NOT NULL DEFAULT '',
            payload TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL,
            moved_at REAL NOT NULL,
            next_try REAL NOT NULL DEFAULT 0,
            told INTEGER NOT NULL DEFAULT 0
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_friend_pulls_state ON friend_pulls (state, next_try)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_friend_pulls_item ON friend_pulls (friend_id, kind, item_id)")


# ── rows ─────────────────────────────────────────────────────────────────

def _db():
    from database.music_database import get_database
    return get_database()


def _row(raw) -> Dict[str, Any]:
    row = dict(raw)
    try:
        row["payload"] = json.loads(row["payload"] or "{}")
    except ValueError:
        row["payload"] = {}
    return row


def _rows(db, where: str, args: tuple = (), tail: str = "") -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        return [_row(r) for r in conn.execute(f"SELECT * FROM friend_pulls WHERE {where} {tail}", args).fetchall()]  # noqa: S608


def get(db, ref: Any) -> Optional[Dict[str, Any]]:
    rows = _rows(db, "ref = ?", (str(ref or ""),))
    return rows[0] if rows else None


def _set(db, ref: str, *, only: Iterable[str] = (), **changes: Any) -> bool:
    if "payload" in changes:
        changes["payload"] = json.dumps(changes["payload"], default=str)
    names = ", ".join(f"{k} = ?" for k in changes)
    only = tuple(only)
    extra = f" AND state IN ({','.join('?' * len(only))})" if only else ""
    with db._get_connection() as conn:
        n = conn.execute(f"UPDATE friend_pulls SET {names} WHERE ref = ?{extra}",  # noqa: S608
                         (*changes.values(), ref, *only)).rowcount
        conn.commit()
    return bool(n)


# ── asking ───────────────────────────────────────────────────────────────

class Turned(Exception):
    """no copy, and the words why"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _say(friend: Mapping[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    from core.friends import links as F
    try:
        status, answer = W.send(F._identity(), to_id=friend["lookup_id"], addresses=friend["addresses"],
                                pin=friend["cert_fingerprint"], path=PEER_COPIES, payload=payload)
    except W.Unreachable:
        raise Turned("offline", f"{friend['name']} isn't answering right now.") from None
    if status == 404 or not answer.get("ok"):
        raise Turned("out_of_date", f"{friend['name']} needs to update SoulSync first.")
    if answer.get("copies") == "off" and ("want" in payload or "check" in payload):
        raise Turned("off", f"{friend['name']} doesn't let you copy right now.")
    return answer


def words(kind: str, row: Mapping[str, Any]) -> Dict[str, str]:
    if kind == "movie":
        return {"title": str(row.get("title") or ""), "subtitle": str(row.get("year") or "")}
    if kind == "episode":
        number = f"S{int(row.get('season') or 0):02d}E{int(row.get('episode') or 0):02d}"
        return {"title": str(row.get("title") or ""),
                "subtitle": " · ".join(str(x) for x in (number, row.get("name")) if x)}
    return {"title": str(row.get("title") or ""),
            "subtitle": " · ".join(str(x) for x in (row.get("artist"), row.get("album")) if x)}


def _linked(db, friend_id: Any) -> Dict[str, Any]:
    friend = S.get(db, int(friend_id))
    if friend is None or friend["state"] != S.LINKED:
        raise Turned("unlinked", "That server isn't linked any more.")
    return friend


def request(db, friend_id: int, kind: str, item_ids: Iterable[Any], *, by: str, payloads: Mapping[int, Any] = None,
            now: Optional[float] = None) -> List[Dict[str, Any]]:
    """ask a friend for these; one row each, in order. asking again for one
    that is waiting, ready or on its way answers with that one. a no is a row
    too, with the reason. raises Turned when the friend can't be asked at all"""
    now = time.time() if now is None else now
    friend = _linked(db, friend_id)
    ids = list(dict.fromkeys(int(i) for i in item_ids))
    payloads = payloads or {}
    out: Dict[int, Dict[str, Any]] = {}
    live = (*WAITING, *MOVING)
    for r in _rows(db, f"friend_id = ? AND kind = ? AND state IN ({','.join('?' * len(live))})",
                   (friend["id"], kind, *live)):
        out[r["item_id"]] = r
    asking = [i for i in ids if i not in out]
    for start in range(0, len(asking), BATCH):
        part = asking[start:start + BATCH]
        answer = _say(friend, {"v": 1, "want": [{"kind": kind, "id": i} for i in part]})
        said = {a.get("item"): a for a in answer.get("want") or [] if isinstance(a, dict)}
        for i in part:
            a = said.get(i) or {}
            state = {"allowed": READY, "asked": ASKED, "refused": REFUSED}.get(str(a.get("state")), GONE)
            ext = str(a.get("ext") or "").lower()
            row = {"ref": "f" + secrets.token_hex(8), "friend_id": friend["id"], "friend_name": friend["name"],
                   "kind": kind, "item_id": i, "copy_id": str(a.get("copy") or "")[:64], **words(kind, a),
                   "size": max(0, int(a.get("size") or 0)), "ext": ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else "",
                   "state": state, "asked_by": by, "created_at": now, "moved_at": now, "next_try": 0.0,
                   "note": {REFUSED: f"{friend['name']} said no.",
                            GONE: f"{friend['name']} doesn't have it any more."}.get(state, ""),
                   "payload": {**(payloads.get(i) or {}), "theirs": a}}
            if state in (REFUSED, GONE):
                if state == GONE:
                    SHELF.drop(db, friend["id"], kind, i)
                out[i] = row
                if by == "wishlist":
                    continue           # the wishlist asks every round; nothing to keep
            with db._get_connection() as conn:
                conn.execute(
                    "INSERT INTO friend_pulls (ref, friend_id, friend_name, kind, item_id, copy_id, title, subtitle, "
                    "size, ext, state, note, asked_by, payload, created_at, moved_at) VALUES (:ref, :friend_id, "
                    ":friend_name, :kind, :item_id, :copy_id, :title, :subtitle, :size, :ext, :state, :note, "
                    ":asked_by, :payload, :created_at, :moved_at)",
                    {**row, "payload": json.dumps(row["payload"], default=str)})
                conn.commit()
            out[i] = row
    wake()
    return [out[i] for i in ids if i in out]


# ── the bytes ────────────────────────────────────────────────────────────

_speed: Dict[str, Dict[str, float]] = {}      # ref -> {got, bps}, while it runs
_stops: Dict[str, threading.Event] = {}
_lock = threading.Lock()


class Later(Exception):
    """not now: the note to show and how long to leave it"""

    def __init__(self, note: str, wait: float):
        super().__init__(note)
        self.note, self.wait = note, wait


class Over(Exception):
    """it won't come: the state it ends in and why"""

    def __init__(self, state: str, note: str):
        super().__init__(note)
        self.state, self.note = state, note


def folder(ref: str) -> str:
    from core.settings import config_manager
    base = str(config_manager.get("soulseek.download_path", "./downloads") or "./downloads")
    return os.path.join(base, "friends", ref)


def _file_name(pull: Mapping[str, Any]) -> str:
    name = str(pull["payload"].get("file_name") or " ".join(x for x in (pull["title"], pull["subtitle"]) if x))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")[:150] or "copy"
    return name + (pull["ext"] or (".mkv" if pull["kind"] != "track" else ".mp3"))


def _refusal(friend_name: str, status: int, resp) -> Exception:
    try:
        said = json.loads(resp.read(64 * 1024) or b"{}")
    except Exception:  # noqa: BLE001 - a proxy's page, or nothing
        said = {}
    code = str(said.get("error") or status) if isinstance(said, dict) else str(status)
    try:
        wait = max(15.0, min(86400.0, float(resp.headers.get("Retry-After") or 0)))
    except ValueError:
        wait = 60.0
    if code == "daily_limit":
        return Later(f"{friend_name}'s limit for today is reached. It carries on tomorrow.", wait)
    if code in ("one_at_a_time", "busy") or status == 429:
        return Later(f"Waiting its turn at {friend_name}.", wait)
    if code == "unreadable" or status >= 500:
        return Later(f"{friend_name} can't read that file right now.", max(wait, 300.0))
    if code == "waiting":
        return Later(f"Waiting for {friend_name} to say yes.", CHECK_EVERY)
    if code == "refused":
        return Over(REFUSED, f"{friend_name} said no.")
    if code in ("gone", "not_found"):
        return Over(GONE, f"{friend_name} doesn't have it any more.")
    return Over(FAILED, f"{friend_name} doesn't let you copy right now.")


def fetch(db, ref: str, *, stop: Optional[threading.Event] = None,
          progress: Optional[Callable[[int, int, int], None]] = None) -> str:
    """bring one copy home, or the rest of one: its path. raises Later or Over"""
    pull = get(db, ref)
    if pull is None or pull["state"] in OVER:
        raise Over(CANCELLED, "Cancelled")
    stop = stop or threading.Event()
    try:
        friend = _linked(db, pull["friend_id"])
    except Turned as exc:
        raise Over(FAILED, exc.message) from None
    home = folder(ref)
    os.makedirs(home, exist_ok=True)
    path = os.path.join(home, _file_name(pull))
    part = path + ".part"
    got = os.path.getsize(part) if os.path.exists(part) else 0
    if got and not pull["etag"]:
        got = 0
    from core.friends import links as F
    head = {"Range": f"bytes={got}-", "If-Range": pull["etag"]} if got else {}
    try:
        resp, _used = W.fetch(F._identity(), to_id=friend["lookup_id"], addresses=friend["addresses"],
                              pin=friend["cert_fingerprint"], path=FILE + pull["copy_id"], headers=head)
    except W.Unreachable:
        raise Later(f"{friend['name']} isn't answering. It carries on when they are back.", 300.0) from None
    clean = False
    try:
        if resp.status == 416 and got:
            # the file changed under us: from the start
            os.remove(part)
            _set(db, ref, etag="", got=0)
            raise Later("Starting again.", 5.0)
        if resp.status not in (200, 206):
            raise _refusal(friend["name"], resp.status, resp)
        if resp.status == 206:
            m = re.fullmatch(r"bytes (\d+)-\d+/(\d+)", str(resp.headers.get("Content-Range") or ""))
            if not m or int(m.group(1)) != got:
                raise Later("Starting again.", 60.0)
            size = int(m.group(2))
        else:
            got, size = 0, int(resp.headers.get("Content-Length") or 0)
        if size <= 0:
            raise Later(f"{friend['name']} can't read that file right now.", 600.0)
        _set(db, ref, etag=str(resp.headers.get("ETag") or "")[:200], size=size, got=got, state=RUNNING, note="",
             only=(READY, QUEUED, RUNNING))
        saved = seen_at = time.monotonic()
        seen = got
        with open(part, "r+b" if got else "wb") as f:
            f.seek(got)
            f.truncate()
            for chunk in resp.stream(64 * 1024):
                if stop.is_set():
                    raise Over(CANCELLED, "Cancelled")
                f.write(chunk)
                got += len(chunk)
                now = time.monotonic()
                if now - seen_at >= 2:
                    bps = (got - seen) / (now - seen_at)
                    seen, seen_at = got, now
                    _speed[ref] = {"got": got, "bps": bps}
                    if progress:
                        progress(got, size, int(bps))
                if now - saved >= 15:
                    saved = now
                    _set(db, ref, got=got, moved_at=time.time())
            f.flush()
            os.fsync(f.fileno())
        clean = got == size
        if not clean:
            raise Later("The line dropped. It carries on from there.", 15.0)
    except (Later, Over):
        raise
    except OSError as exc:
        if getattr(exc, "errno", None) is not None and not isinstance(exc, (ConnectionError, TimeoutError)):
            logger.warning("friend copy %s: %s", ref, exc)
            raise Later("The download folder can't be written to.", 600.0) from None
        raise Later("The line dropped. It carries on from there.", 15.0) from None
    except Exception as exc:  # noqa: BLE001 - urllib3's own: the line dropped
        logger.debug("friend copy %s: %s", ref, exc)
        raise Later("The line dropped. It carries on from there.", 15.0) from None
    finally:
        _speed.pop(ref, None)
        if clean:
            resp.release_conn()
        else:
            resp.close()
        if os.path.exists(part):
            _set(db, ref, got=os.path.getsize(part))
    os.replace(part, path)
    _set(db, ref, state=DONE, got=got, path=path, note="", moved_at=time.time(), only=(READY, QUEUED, RUNNING))
    wake()
    return path


def _run(db, ref: str, stop: threading.Event) -> None:
    """one video copy on its own thread, until it is here, off or put back"""
    try:
        _settle(db, ref, lambda: fetch(db, ref, stop=stop))
    except Exception:  # noqa: BLE001 - its next try is in a while
        logger.exception("friend copy %s failed", ref)
        _set(db, ref, state=QUEUED, next_try=time.time() + 600, only=(RUNNING, QUEUED))
    finally:
        with _lock:
            _stops.pop(ref, None)
        wake()


def _settle(db, ref: str, work: Callable[[], Any]) -> Optional[str]:
    before = (get(db, ref) or {}).get("got") or 0
    try:
        return work()
    except Later as exc:
        now = time.time()
        pull = get(db, ref) or {}
        moved = {"moved_at": now} if (pull.get("got") or 0) > before else {}
        if not moved and now - float(pull.get("moved_at") or now) > GIVE_UP:
            _finish(db, ref, FAILED, exc.note)
        else:
            _set(db, ref, state=QUEUED, note=exc.note, next_try=now + exc.wait, only=(QUEUED, RUNNING, READY), **moved)
    except Over as exc:
        _finish(db, ref, exc.state, exc.note)
    return None


def _finish(db, ref: str, state: str, note: str) -> None:
    pull = get(db, ref)
    if pull is None:
        return
    _set(db, ref, state=state, note=note, moved_at=time.time(), only=(*WAITING, *MOVING))
    if state == GONE:
        SHELF.drop(db, pull["friend_id"], pull["kind"], pull["item_id"])
    shutil.rmtree(folder(ref), ignore_errors=True)


def cancel(ref: Any, *, db=None) -> bool:
    """not wanted any more: what came so far goes, and the friend is told"""
    db = db or _db()
    pull = get(db, ref)
    if pull is None:
        return False
    with _lock:
        stop = _stops.get(pull["ref"])
    if stop:
        stop.set()
    if pull["state"] not in OVER:
        _set(db, pull["ref"], state=CANCELLED, note="Cancelled", moved_at=time.time(), only=(*WAITING, *MOVING))
        if stop is None:
            shutil.rmtree(folder(pull["ref"]), ignore_errors=True)
        wake()
    return True


# ── a video download's view of it (core/video/client_download.py) ─────────

@dataclass
class Status:
    """what a torrent client would say about a job"""
    state: str
    progress: float = 0.0
    size: int = 0
    downloaded: int = 0
    download_speed: int = 0
    eta: Optional[int] = None
    content_path: Optional[str] = None
    save_path: Optional[str] = None
    name: str = ""
    error: Optional[str] = None
    waiting_in_queue: bool = False
    moving: bool = False


def status(ref: Any, *, db=None) -> Optional[Status]:
    pull = get(db or _db(), ref)
    if pull is None:
        return None
    now = _speed.get(pull["ref"]) or {}
    got, size = int(now.get("got") or pull["got"]), int(pull["size"] or 0)
    out = Status(state="downloading", size=size, downloaded=got, name=pull["title"],
                 progress=min(0.999, got / size) if size else 0.0)
    if pull["state"] == DONE:
        out.state, out.progress, out.content_path = "completed", 1.0, pull["path"]
    elif pull["state"] in OVER:
        out.state, out.error = "failed", pull["note"] or "The copy ended"
    elif pull["state"] == RUNNING and now:
        out.download_speed = int(now["bps"])
        out.eta = int((size - got) / now["bps"]) if now["bps"] > 0 else None
    else:
        out.state, out.waiting_in_queue = "queued", True
    return out


# ── the keeper ───────────────────────────────────────────────────────────

_keeper: Optional[threading.Thread] = None
_wake = threading.Event()
_checked: Dict[int, float] = {}
# what to do with a copy the friend has said yes to: {kind: fn(pull)}, raising
# Later when it can't start yet. core/friends/copies_filing.py sets these
starters: Dict[str, Callable[[Dict[str, Any]], None]] = {}
start_songs: Optional[Callable[[List[Dict[str, Any]]], None]] = None
_paused: Dict[str, float] = {}      # ref -> until: started, and its download will take it


def pause(ref: str, seconds: float) -> None:
    _paused[ref] = time.time() + seconds


def wake() -> None:
    _wake.set()
    start_keeper()


def start_keeper() -> None:
    global _keeper
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    with _lock:
        if _keeper is not None:
            return
        _keeper = threading.Thread(target=_keep, daemon=True, name="FriendCopies")
        _keeper.start()


def _keep() -> None:
    from core.friends import copies_filing  # noqa: F401 - sets the starters
    try:
        restarted(_db())
    except Exception:  # noqa: BLE001
        logger.exception("friend copies: start failed")
    while True:
        try:
            step(_db())
        except Exception:  # noqa: BLE001
            logger.exception("friend copies: round failed")
        _wake.clear()
        _wake.wait(30)


def restarted(db) -> None:
    """the server came back: video carries on, a song starts again (its own
    task is gone, what came so far isn't)"""
    with db._get_connection() as conn:
        conn.execute("UPDATE friend_pulls SET state = ? WHERE state = ? AND kind != 'track'", (QUEUED, RUNNING))
        conn.commit()
    for pull in _rows(db, "kind = 'track' AND state IN (?, ?)", MOVING):
        _set(db, pull["ref"], state=READY, only=MOVING)


def step(db, *, now: Optional[float] = None, spawn: Callable = None) -> None:
    now = time.time() if now is None else now
    _check(db, now)
    for ref in [r for r, until in _paused.items() if until <= now]:
        del _paused[ref]
    ready = [p for p in _rows(db, "state = ? AND next_try <= ?", (READY, now), "ORDER BY created_at LIMIT 500")
             if p["ref"] not in _paused]
    albums: Dict[Any, List[Dict[str, Any]]] = {}
    for pull in ready:
        if pull["kind"] == "track":
            theirs = pull["payload"].get("theirs") or {}
            albums.setdefault((pull["friend_id"], theirs.get("album"), theirs.get("album_artist")), []).append(pull)
        else:
            _begin(db, [pull], now, starters.get(pull["kind"]) and (lambda some: starters[some[0]["kind"]](some[0])))
    for some in albums.values():
        _begin(db, some, now, start_songs)
    _run_next(db, now, spawn or _spawn)
    _tell_done(db)
    _sweep(db, now)
    SHELF.step(db, now=now)


def _check(db, now: float) -> None:
    """has the friend answered what we asked"""
    waiting: Dict[int, List[Dict[str, Any]]] = {}
    for pull in _rows(db, "state = ?", (ASKED,)):
        waiting.setdefault(pull["friend_id"], []).append(pull)
    for fid, pulls in waiting.items():
        if now - _checked.get(fid, 0) < CHECK_EVERY:
            continue
        _checked[fid] = now
        try:
            friend = _linked(db, fid)
            for start in range(0, len(pulls), BATCH):
                part = pulls[start:start + BATCH]
                said = {a.get("copy"): a.get("state") for a in
                        _say(friend, {"v": 1, "check": [p["copy_id"] for p in part]}).get("check") or []}
                for p in part:
                    answer = said.get(p["copy_id"])
                    if answer == "allowed":
                        _set(db, p["ref"], state=READY, note="", moved_at=now, only=(ASKED,))
                    elif answer == "refused":
                        _finish(db, p["ref"], REFUSED, f"{friend['name']} said no.")
                    elif answer == "gone" or now - p["created_at"] > ASK_EXPIRES:
                        _finish(db, p["ref"], GONE, f"{friend['name']} never answered."
                                if answer == "asked" else f"{friend['name']} doesn't have it any more.")
        except Turned as exc:
            if exc.code in ("off", "unlinked"):
                for p in pulls:
                    _finish(db, p["ref"], FAILED, exc.message)
            logger.info("friend copies: %s", exc.message)


def _begin(db, pulls: List[Dict[str, Any]], now: float, starter: Optional[Callable]) -> None:
    if starter is None:
        return
    try:
        starter(pulls)
    except Later as exc:
        for pull in pulls:
            _set(db, pull["ref"], note=exc.note, next_try=now + exc.wait, only=(READY,))
    except Over as exc:
        for pull in pulls:
            _finish(db, pull["ref"], exc.state, exc.note)
    except Exception:  # noqa: BLE001 - the others still start
        logger.exception("friend copy %s didn't start", pulls[0]["ref"])
        for pull in pulls:
            _set(db, pull["ref"], next_try=now + 900, only=(READY,))


def _spawn(db, ref: str) -> None:
    stop = threading.Event()
    with _lock:
        _stops[ref] = stop
    threading.Thread(target=_run, args=(db, ref, stop), daemon=True, name="FriendCopy").start()


def _run_next(db, now: float, spawn: Callable) -> None:
    """one video from each friend at a time, oldest first"""
    with _lock:
        going = set(_stops)
    rows = _rows(db, "kind != 'track' AND state IN (?, ?)", MOVING, "ORDER BY created_at")
    busy = {r["friend_id"] for r in rows if r["ref"] in going}
    for r in rows:
        if r["friend_id"] in busy or r["ref"] in going or r["next_try"] > now:
            continue
        busy.add(r["friend_id"])
        spawn(db, r["ref"])


def _tell_done(db) -> None:
    """the friend's list says so when a copy is here or not wanted"""
    over: Dict[int, List[Dict[str, Any]]] = {}
    for pull in _rows(db, "told = 0 AND copy_id != '' AND state IN (?, ?, ?)", (DONE, CANCELLED, FAILED), "LIMIT 200"):
        over.setdefault(pull["friend_id"], []).append(pull)
    for fid, pulls in over.items():
        try:
            friend = _linked(db, fid)
            for start in range(0, len(pulls), BATCH):
                _say(friend, {"v": 1, "done": [p["copy_id"] for p in pulls[start:start + BATCH]]})
        except Turned as exc:
            if exc.code == "offline":
                continue           # next round
        for p in pulls:
            _set(db, p["ref"], told=1)


def _sweep(db, now: float) -> None:
    """a finished copy's folder goes once the import took the file out of it"""
    for pull in _rows(db, "path != '' AND state = ?", (DONE,)):
        home = folder(pull["ref"])
        if not os.path.exists(pull["path"]):
            shutil.rmtree(home, ignore_errors=True)
            _set(db, pull["ref"], path="")
    # this runs every round (30 s): look first, so a round with nothing to
    # clear never asks for the write lock
    where = f"moved_at < ? AND path = '' AND state IN ({','.join('?' * len(OVER))})"
    args = (now - KEEP, *OVER)
    with db._get_connection() as conn:
        if conn.execute(f"SELECT 1 FROM friend_pulls WHERE {where} LIMIT 1", args).fetchone() is None:  # noqa: S608
            return
        conn.execute(f"DELETE FROM friend_pulls WHERE {where}", args)  # noqa: S608
        conn.commit()


# ── for the admin ────────────────────────────────────────────────────────

def listing(db, *, history: int = 50) -> Dict[str, Any]:
    """copies asked for here: waiting for a yes, on their way, and what was"""
    def seen(r):
        live = _speed.get(r["ref"]) or {}
        out = {k: r[k] for k in ("ref", "friend_id", "friend_name", "kind", "item_id", "title", "subtitle", "size",
                                 "state", "note", "asked_by", "created_at", "moved_at")}
        out["got"] = int(live.get("got") or r["got"])
        out["kbps"] = int(live["bps"] * 8 / 1000) if live else None
        return out
    return {"waiting": [seen(r) for r in _rows(db, "state = ?", (ASKED,), "ORDER BY created_at LIMIT 500")],
            "going": [seen(r) for r in _rows(db, "state IN (?, ?, ?)", (READY, *MOVING),
                                             "ORDER BY state = 'running' DESC, created_at LIMIT 500")],
            "past": [seen(r) for r in _rows(db, f"state IN ({','.join('?' * len(OVER))})", OVER,
                                            f"ORDER BY moved_at DESC LIMIT {int(history)}")]}


def forget(db, friend_id: int) -> None:
    """unlinked: nothing more comes from there. what is here already stays"""
    for pull in _rows(db, "friend_id = ? AND state NOT IN (?, ?, ?, ?, ?)", (int(friend_id), *OVER)):
        cancel(pull["ref"], db=db)
    with db._get_connection() as conn:
        conn.execute("UPDATE friend_pulls SET told = 1 WHERE friend_id = ?", (int(friend_id),))
        conn.commit()
    SHELF.forget(db, friend_id)
    from core.friends import merged
    merged.forget(db, friend_id)


def _reset_for_tests() -> None:
    _speed.clear()
    _stops.clear()
    _checked.clear()
    _paused.clear()


__all__ = ["SOURCE", "ensure_tables", "Turned", "Later", "Over", "request", "words", "fetch", "folder", "cancel",
           "Status", "status", "starters", "pause", "start_keeper", "wake", "restarted", "step", "listing", "forget", "get"]
