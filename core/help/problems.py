"""Problems: the structured log's warnings and errors, grouped.

reads app.jsonl and its backups (utils/structured_log.py). lines with the
same fingerprint are one problem: how many times, first and last seen, the
latest line as the sample. a problem marked reviewed stays out of the open
list until it happens again after the mark.

reading is incremental. each file is remembered by its inode with how far it
was read, so a poll reads only what was written since, and a rotation
(app.jsonl becomes app.jsonl.1, same inode) costs nothing. a file whose
first bytes changed under the same inode is read again from the start.

the reviewed marks live in ``.problems-reviewed.json`` in the log folder:
they're about these files, and go when the logs do.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional

from utils.logging_config import redact
from utils.structured_log import BACKUPS, sidecar_path

LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
PROBLEM_LEVELS = (b'"level":"WARNING"', b'"level":"ERROR"', b'"level":"CRITICAL"')
MAX_GROUPS = 500
REVIEWED_FILE = ".problems-reviewed.json"
REVIEWED_CAP = 500
_FP_RE = re.compile(r"^[0-9a-f]{12}$")
_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")
_HEAD = 256


def structured_files(app_log: Path) -> List[Path]:
    """app.jsonl, app.jsonl.1, app.jsonl.2: newest first"""
    side = sidecar_path(app_log)
    return [side] + [side.with_name(f"{side.name}.{n}") for n in range(1, BACKUPS + 1)]


def is_fp(value) -> bool:
    return bool(_FP_RE.match(str(value or "")))


def is_id(value) -> bool:
    return bool(_ID_RE.match(str(value or "")))


# ---------------------------------------------------------------- grouping
def _add(groups: dict, e: dict) -> None:
    fp = e.get("fp")
    if not is_fp(fp):
        return
    ts = str(e.get("ts") or "")
    g = groups.get(fp)
    level = str(e.get("level") or "WARNING")
    if g is None:
        if len(groups) >= MAX_GROUPS:
            return
        groups[fp] = g = {"fp": fp, "level": level, "logger": e.get("logger") or "",
                          "count": 0, "first": ts, "last": ts, "msg": "", "err": None,
                          "src": e.get("src") or "server", "req": None, "job": None}
    g["count"] += 1
    if LEVELS.get(level, 0) > LEVELS.get(g["level"], 0):
        g["level"] = level
    if ts and (not g["first"] or ts < g["first"]):
        g["first"] = ts
    if ts >= (g["last"] or ""):
        g["last"] = ts
        g["msg"] = str(e.get("msg") or "")[:2000]
        g["req"] = e.get("req")
        g["job"] = e.get("job")
        if e.get("profile"):
            g["profile"] = e.get("profile")
        if e.get("err"):
            g["err"] = str(e["err"])[:6000]


def _merge(into: dict, groups: dict) -> None:
    for fp, g in groups.items():
        have = into.get(fp)
        if have is None:
            if len(into) < MAX_GROUPS:
                into[fp] = dict(g)
            continue
        have["count"] += g["count"]
        if LEVELS.get(g["level"], 0) > LEVELS.get(have["level"], 0):
            have["level"] = g["level"]
        if g["first"] and (not have["first"] or g["first"] < have["first"]):
            have["first"] = g["first"]
        if (g["last"] or "") > (have["last"] or ""):
            for k in ("last", "msg", "req", "job", "profile"):
                if g.get(k) is not None:
                    have[k] = g[k]
            if g.get("err"):
                have["err"] = g["err"]
        elif not have.get("err") and g.get("err"):
            have["err"] = g["err"]


_lock = threading.Lock()
_files: Dict[tuple, dict] = {}


def reset_cache() -> None:
    with _lock:
        _files.clear()


def _key(st: os.stat_result, path: Path) -> tuple:
    if st.st_ino:
        return ("ino", st.st_dev, st.st_ino)
    return ("path", str(path))


def _scan(path: Path) -> Optional[dict]:
    """the groups in one file, reading only what's new since last time"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = _key(st, path)
    try:
        with open(path, "rb") as fh:
            head = fh.read(_HEAD)
            ent = _files.get(key)
            if ent is None or ent["head"] != head[: len(ent["head"])] or st.st_size < ent["offset"]:
                ent = {"offset": 0, "groups": {}, "head": head}
            if len(ent["head"]) < len(head):
                ent["head"] = head
            fh.seek(ent["offset"])
            for raw in fh:
                if not raw.endswith(b"\n"):
                    break  # half written; next time
                ent["offset"] += len(raw)
                if not any(m in raw for m in PROBLEM_LEVELS):
                    continue
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    _add(ent["groups"], e)
    except OSError:
        return None
    _files[key] = ent
    ent["seen"] = True
    return ent["groups"]


def group_all(paths: Iterable[Path]) -> Dict[str, dict]:
    with _lock:
        for ent in _files.values():
            ent["seen"] = False
        out: Dict[str, dict] = {}
        for path in paths:
            groups = _scan(Path(path))
            if groups:
                _merge(out, groups)
        for key in [k for k, v in _files.items() if not v.get("seen")]:
            del _files[key]
        return out


# ---------------------------------------------------------------- reviewed
def _reviewed_path(log_dir: Path) -> Path:
    return Path(log_dir) / REVIEWED_FILE


def load_reviewed(log_dir: Path) -> Dict[str, str]:
    try:
        data = json.loads(_reviewed_path(log_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: str(v) for k, v in data.items() if is_fp(k) and isinstance(v, str)}


def _save_reviewed(log_dir: Path, data: Dict[str, str]) -> None:
    if len(data) > REVIEWED_CAP:
        keep = sorted(data.items(), key=lambda kv: kv[1])[-REVIEWED_CAP:]
        data = dict(keep)
    path = _reviewed_path(log_dir)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def mark_reviewed(log_dir: Path, fp: str, at: Optional[str] = None) -> str:
    at = at or now_iso()
    with _lock:
        data = load_reviewed(log_dir)
        data[fp] = at
        _save_reviewed(log_dir, data)
    return at


def unmark_reviewed(log_dir: Path, fp: str) -> None:
    with _lock:
        data = load_reviewed(log_dir)
        if data.pop(fp, None) is not None:
            _save_reviewed(log_dir, data)


# ---------------------------------------------------------------- hints
# a problem a Health check or a docs article explains. matched on the
# message (and the logger, where the words alone say too little). health is
# an id prefix: the problem links to whichever matching finding Health has
# right now, else just to the article.
HINTS = (
    {"id": "db-locked", "msg": r"database is locked|database table is locked",
     "doc": "set-db-maintenance",
     "why": "Two things tried to write to the database at once. One retried or gave up."},
    {"id": "disk-full", "msg": r"no space left on device|disk (is )?full|errno 28\b",
     "health": "disk.", "doc": "gs-folders",
     "why": "A drive ran out of space."},
    {"id": "permission", "msg": r"permission denied|read-only file system|errno 13\b|errno 30\b",
     "health": "paths.", "doc": "gs-docker",
     "why": "SoulSync couldn't write to a folder. In Docker that's usually PUID/PGID or a volume."},
    {"id": "missing-path", "msg": r"no such file or directory|errno 2\b|path does not exist",
     "health": "paths.", "doc": "gs-folders",
     "why": "A file or folder SoulSync expected isn't there."},
    {"id": "media-server", "logger": r"plex|jellyfin|navidrome|emby|media_server",
     "msg": r"connect|timed? ?out|refused|unreachable|401|unauthori[sz]ed|ssl",
     "health": "services.media_server", "doc": "set-media",
     "why": "The media server didn't answer or turned SoulSync away."},
    {"id": "soulseek", "msg": r"slskd|soulseek",
     "health": "services.download.", "doc": "set-download",
     "why": "Soulseek (slskd) didn't answer or refused."},
    {"id": "spotify-rate", "msg": r"rate.?limit|429|too many requests", "logger": r"spotify",
     "health": "services.spotify_rate_limit", "doc": "sync-spotify",
     "why": "Spotify asked SoulSync to slow down. It waits and carries on."},
    {"id": "automation", "logger": r"automation",
     "health": "automations.failed", "doc": "auto-history",
     "why": "An automation run failed. Its history says which step."},
    {"id": "worker", "logger": r"_worker$|enrichment",
     "health": "workers.", "doc": "dash-workers",
     "why": "A background worker hit an error on one item and moved on."},
    {"id": "post-processing", "logger": r"post_?process|import|tag",
     "doc": "search-postprocess",
     "why": "A download couldn't be tagged, moved or imported."},
    {"id": "slow-request", "msg": r"^slow request", "doc": "ts-common",
     "why": "A page waited more than a second for the server."},
    {"id": "browser", "src": "browser", "doc": "ts-debug",
     "why": "A page hit an error in someone's browser. Worth reporting with the steps."},
)
_HINT_RES = [({k: re.compile(v, re.I) for k, v in h.items() if k in ("msg", "logger")}, h) for h in HINTS]


def hint_for(problem: dict, findings: Optional[List[dict]] = None) -> Optional[dict]:
    """the first hint that fits, with the live Health finding when there is one"""
    msg = str(problem.get("msg") or "")
    logger = str(problem.get("logger") or "")
    src = problem.get("src") or "server"
    for res, h in _HINT_RES:
        if h.get("src") and h["src"] != src:
            continue
        if "msg" in res and not res["msg"].search(msg):
            continue
        if "logger" in res and not res["logger"].search(logger):
            continue
        out = {"id": h["id"], "why": h["why"]}
        if h.get("doc"):
            out["doc"] = h["doc"]
        prefix = h.get("health")
        if prefix:
            for f in findings or []:
                fid = str(f.get("id") or "")
                if f.get("severity") in ("error", "warning") and (
                        fid == prefix or (prefix.endswith(".") and fid.startswith(prefix))):
                    out["health"] = {"id": fid, "title": f.get("title") or fid,
                                     "severity": f.get("severity")}
                    break
        return out
    return None


# ---------------------------------------------------------------- the list
def problems(paths: Iterable[Path], log_dir: Path, *, findings: Optional[List[dict]] = None,
             limit: int = 200) -> dict:
    """{"problems": [...], "open": n, "reviewed": n}. open first, newest first."""
    groups = group_all(paths)
    reviewed = load_reviewed(log_dir)
    out = []
    for g in groups.values():
        p = dict(g)
        at = reviewed.get(p["fp"])
        if at is None:
            p["state"] = "open"
        elif (p["last"] or "") > at:
            p["state"] = "back"        # happened again after the mark
        else:
            p["state"] = "reviewed"
        p["reviewed_at"] = at
        p["hint"] = hint_for(p, findings)
        out.append(p)
    out.sort(key=lambda p: p["last"] or "", reverse=True)
    out.sort(key=lambda p: p["state"] == "reviewed")
    limit = max(1, min(int(limit or 200), MAX_GROUPS))
    return {
        "problems": out[:limit],
        "open": sum(1 for p in out if p["state"] != "reviewed"),
        "reviewed": sum(1 for p in out if p["state"] == "reviewed"),
        "total": len(out),
    }


# ---------------------------------------------------------------- lines
def _iter_lines(paths: List[Path], needles: List[bytes]) -> Iterator[dict]:
    """every entry in the files, oldest first, that has all the needles in
    its raw bytes (a cheap pass before json)"""
    for path in reversed(list(paths)):
        try:
            fh = open(path, "rb")
        except OSError:
            continue
        with fh:
            for raw in fh:
                if not raw.endswith(b"\n"):
                    break
                if needles and not all(n in raw for n in needles):
                    continue
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    yield e


def lines(paths: Iterable[Path], *, fp: str = "", req: str = "", job: str = "",
          level: str = "", src: str = "", q: str = "", since: str = "", until: str = "",
          logger: str = "", job_prefix: str = "", limit: int = 200) -> List[dict]:
    """matching entries, newest first, redacted again on the way out (a line
    written before a redaction rule existed is still on disk). ``logger`` is
    part of its name, ``job_prefix`` the start of a job id (every run of a job)"""
    limit = max(1, min(int(limit or 200), 1000))
    needles: List[bytes] = []
    if fp:
        needles.append(f'"fp":"{fp}"'.encode())
    if req:
        needles.append(f'"req":"{req}"'.encode())
    if job:
        needles.append(f'"job":"{job}"'.encode())
    if job_prefix:
        needles.append(f'"job":"{job_prefix}'.encode())
    if src:
        needles.append(f'"src":"{src}"'.encode())
    min_level = LEVELS.get(str(level or "").upper(), 0)
    ql, named = str(q or "").lower()[:200], str(logger or "").lower()
    keep: deque = deque(maxlen=limit)
    for e in _iter_lines(list(paths), needles):
        if min_level and LEVELS.get(str(e.get("level")), 0) < min_level:
            continue
        if since and str(e.get("ts") or "") < since or until and str(e.get("ts") or "") >= until:
            continue
        if named and named not in str(e.get("logger") or "").lower():
            continue
        if ql and ql not in (str(e.get("msg") or "") + "\n" + str(e.get("err") or "")).lower():
            continue
        keep.append(e)
    out = []
    for e in reversed(keep):
        row = {k: e.get(k) for k in ("ts", "level", "logger", "msg", "req", "job", "fp", "err", "src",
                                     "profile", "page") if e.get(k) is not None}
        for k in ("msg", "err"):
            if isinstance(row.get(k), str):
                row[k] = redact(row[k])
        out.append(row)
    return out
