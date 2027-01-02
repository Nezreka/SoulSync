"""Changing a show to another season order, and back (#3224).

``plan`` says what would happen and changes nothing. ``start`` does it: the
media server is told its order, the files get their new names, and the
library's numbers follow in one piece. Whatever fails on the way, everything
done so far is put back, also after a crash (``recover``).

The media server finds the renamed files when it scans. Until it has them all
``arriving`` keeps its old numbers out of the library.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from core.video import season_order as so
from core.video import season_order_files as sof
from core.video.season_order import Number, Order
from utils.logging_config import get_logger

logger = get_logger("video.season_order_run")

#: how long the library waits for the media server to find the renamed files
SERVER_HAS = _dt.timedelta(hours=24)
_AWAY = 100000          # where numbers are parked while they change places
_SHOWN = 300            # files a preview lists
_JOBS: Dict[int, Dict[str, Any]] = {}
_LOCK = threading.Lock()


SAME = "This order numbers the show just as it is."


class NotNow(Exception):
    """a reason the order can't be used, in the words the sheet shows"""


def _younger(at: str, than: _dt.timedelta) -> bool:
    now = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    return now - _dt.datetime.strptime(at, "%Y-%m-%d %H:%M:%S") < than


def _code(n: Number) -> str:
    return "S%02dE%02d" % tuple(n)


def _codes(ns: List[Number]) -> str:
    return "-".join([_code(ns[0])] + ["E%02d" % n[1] for n in ns[1:]])


# ── the media server's side ──────────────────────────────────────────────────

_JF_TMDB = {1: "originalAirDate", 2: "absolute", 3: "dvd", 4: "digital", 5: "storyArc", 6: "production", 7: "tv"}
_JF_TVDB = {"official": "", "dvd": "dvd", "absolute": "absolute", "alternate": "alternate",
            "regional": "regional", "altdvd": "altdvd", "alttwo": "alttwo"}
_PLEX_TVDB = {"official": "aired", "dvd": "dvd", "absolute": "absolute"}


def server_value(server: str, prefs: Dict[str, Any], order_id: str, groups: List[dict],
                 group: Optional[dict] = None) -> str:
    """what the server's own order setting has to be for ``order_id``. raises
    NotNow when it can't show the order. ``groups`` is TMDB's list of them,
    ``group`` the one in question when it has been read."""
    kind = order_id[len("tvdb:"):] if order_id.startswith("tvdb:") else None
    if server == "plex":
        values = prefs.get("values") or {}
        if not values:
            raise NotNow("Plex has no episode orders for this show. Its library has to use Plex's own TV agent.")
        if kind is None:
            # some versions list TMDB's groups by their id
            value = next((v for v in values if order_id in v), None)
        else:
            value = _PLEX_TVDB.get(kind)
        if value is None or value not in values:
            raise NotNow("Plex can't show this order. It has: %s."
                         % ", ".join(sorted({v for k, v in values.items() if k})))
        return value
    if server == "jellyfin":
        asks = prefs.get("asks")
        if kind is not None:
            if asks != "tvdb":
                raise NotNow("Jellyfin only knows TVDB's orders through its TheTVDB plugin. Install it and put "
                             "it first for episodes in the settings of this library.")
            if kind not in _JF_TVDB:
                raise NotNow("Jellyfin can't show this order.")
            return _JF_TVDB[kind]
        if asks != "tmdb":
            raise NotNow("Jellyfin can only show TMDB's orders when TheMovieDb comes first for episodes "
                         "in the settings of this library.")
        about = next((g for g in groups if str(g.get("id")) == order_id), None)
        word = _JF_TMDB.get(int((about or {}).get("type") or 0))
        first = next((g for g in groups if g.get("type") == (about or {}).get("type")), None)
        if not word or not first or str(first.get("id")) != order_id:
            raise NotNow("Jellyfin only shows the first order of each kind TMDB has, and this isn't it.")
        if group is not None and not _jellyfin_counts_alike(group):
            raise NotNow("TMDB counts the seasons of this order from 0, and Jellyfin would show them one off.")
        return word
    return ""


def _jellyfin_counts_alike(group: dict) -> bool:
    """Jellyfin takes a group's ``order`` as the season number as it is"""
    from core.video.pack_numbering import _seasons_of
    return all(int(g.get("order") or 0) == number and sorted(
        int(e.get("order") or 0) for e in g.get("episodes") or []) == list(range(len(g.get("episodes") or [])))
               for number, g in _seasons_of(group))


def _source(server: str) -> Any:
    from core.video.sources import source_for_server
    return source_for_server(server)


# ── what would change ────────────────────────────────────────────────────────

def _rows(conn: Any, tmdb_id: int) -> List[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, title, server_source, server_id, tvdb_id, hands_off FROM shows WHERE tmdb_id=? ORDER BY id",
        (int(tmdb_id),))]


def _episodes(conn: Any, show_id: int) -> List[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT e.id, e.season_number, e.episode_number, e.title, e.air_date, e.monitored, e.has_file, "
        "EXISTS (SELECT 1 FROM media_files f WHERE f.episode_id=e.id) AS filed FROM episodes e "
        "WHERE e.show_id=? AND e.episode_number IS NOT NULL ORDER BY e.season_number, e.episode_number",
        (int(show_id),))]


class Plan:
    """one change, worked out. ``public`` is what the sheet gets"""

    def __init__(self, db: Any, show_id: int, order_id: Optional[str]):
        self.db, self.show_id, self.order_id = db, int(show_id), str(order_id or "")
        self.problems: List[str] = []       # nothing is done while there is one
        self.blocked: List[dict] = []       # the same, about one file
        self.moves: List[dict] = []         # videos that get another name
        self.todo: List[list] = []          # every step on the disk, in order
        self.maps: Dict[int, Dict[Number, Number]] = {}     # per show row: old number -> new
        self.drops: Dict[int, List[int]] = {}               # episode ids nobody knows any more
        self.numbers: Dict[Number, Number] = {}             # of the whole show, for wishes
        self.server_sets: List[dict] = []   # [{server_id, was, to}]
        self.changed = 0
        conn = db._get_connection()
        try:
            me = conn.execute("SELECT tmdb_id FROM shows WHERE id=?", (self.show_id,)).fetchone()
            if not me:
                raise NotNow("No such show.")
            if not me[0]:
                raise NotNow("This show has no TMDB match yet.")
            self.tmdb_id = int(me[0])
            self.shows = _rows(conn, self.tmdb_id)
            self.eps = {s["id"]: _episodes(conn, s["id"]) for s in self.shows}
        finally:
            conn.close()
        self.me = next(s for s in self.shows if s["id"] == self.show_id)
        self.server = str(self.me["server_source"] or "")
        self.source: Any = None
        self.cur = so.current(db, self.tmdb_id)
        run = (so.stored(db, self.tmdb_id) or Order("", "", [])).run
        if run and run.get("state") == "moving":
            raise NotNow("This show's order is being changed right now.")
        if run and _younger(run["at"], SERVER_HAS):
            raise NotNow("%s hasn't found the renamed files yet. Once it has, you can pick another order."
                         % str(self.me["server_source"] or "The media server").title())
        if not self.order_id and not self.cur:
            raise NotNow("This show has its usual order already.")
        self._ready()
        if not self.problems:
            self._numbers()
            self._server()
            self._files()

    # who is in the way
    def _ready(self) -> None:
        from core.video.server_links import enabled
        db, ids = self.db, [s["id"] for s in self.shows]
        if any(s["hands_off"] for s in self.shows):
            self.problems.append("This show is locked. Open the padlock first.")
        if enabled(db) and len({s["server_source"] for s in self.shows}) > 1:
            self.problems.append("This show is on Plex and on Jellyfin, and the two are linked. Only one of "
                                 "them could follow the order.")
        conn = db._get_connection()
        try:
            if conn.execute("SELECT 1 FROM video_stream_links WHERE kind='episode' AND tmdb_id=? LIMIT 1",
                            (self.tmdb_id,)).fetchone():
                self.problems.append("This show has stream links, and those keep the numbers in their own names.")
        finally:
            conn.close()
        if db.title_active_downloads("show", self.tmdb_id, ids):
            self.problems.append("Something of this show is still downloading. Wait until it's in the library.")
        from core.video.scanner import get_video_scanner
        if (get_video_scanner(db).get_status() or {}).get("state") == "running":
            self.problems.append("A library scan is running. Try again when it's done.")

    # which episode gets which number
    def _numbers(self) -> None:
        self.new: Optional[Order] = None
        tvdb_id = next((s["tvdb_id"] for s in self.shows if s["tvdb_id"]), None)
        if self.order_id:
            try:
                self.new = so.read(self.db, self.tmdb_id, tvdb_id, self.order_id)
            except Exception as exc:  # noqa: BLE001 - said on the sheet
                logger.info("season order %s of %s failed: %s", self.order_id, self.tmdb_id, exc)
                raise NotNow("%s didn't answer. Try again in a minute."
                             % ("TVDB" if self.order_id.startswith("tvdb:") else "TMDB")) from exc
            if not self.new:
                raise NotNow("This order has none of the show's episodes.")
        usual = {(a, b): (c, d) for a, b, c, d in ((self.cur.before if self.cur else {}).get("numbers") or [])}
        days = {r.tmdb: r.day for r in (self.new or self.cur).rows}
        old_usual: Dict[Number, Number] = {}
        for show in [self.me] + [s for s in self.shows if s is not self.me]:
            eps = self.eps[show["id"]]
            have = {(e["season_number"], e["episode_number"]): e for e in eps}
            if self.cur:
                known = {h: self.cur.tmdb(h) for h in have}
            else:
                known = so.library_to_tmdb({k: e["air_date"] for k, e in have.items()}, days)
            known = {h: t for h, t in known.items() if t}
            to: Dict[Number, Number] = {}
            used = set()
            for h, t in known.items():
                there = self.new.here(t) if self.new else usual.get(t, t)
                if there and there not in used:
                    to[h] = there
                    used.add(there)
                if not self.cur:
                    old_usual.setdefault(t, h)
            self.drops[show["id"]] = []
            for h, e in have.items():
                if h in to:
                    continue
                # neither TMDB nor the order has it. it stays where it is when
                # nobody wants the number
                if h not in used:
                    to[h] = h
                    used.add(h)
                elif e["filed"]:
                    self.problems.append(
                        "SoulSync can't tell which episode %s is, and this order has another one there. "
                        "Move or remove its file first." % _code(h))
                else:
                    self.drops[show["id"]].append(e["id"])
            self.maps[show["id"]] = to
            if show is self.me:
                self.changed = sum(1 for h, n in to.items() if h != n)
        for t in days:
            was = self.cur.here(t) if self.cur else old_usual.get(t, t)
            now = self.new.here(t) if self.new else usual.get(t, t)
            if was and now:
                self.numbers[was] = now
        if self.new:
            self.new.before = self.cur.before if self.cur else {
                "numbers": [[*t, *h] for t, h in sorted(old_usual.items()) if t != h]}

    # can the media server follow
    def _server(self) -> None:
        if self.server not in ("plex", "jellyfin"):
            return
        name = self.server.title()
        try:
            self.source = _source(self.server)
            if self.source is None:
                raise RuntimeError("not connected")
            groups, group = [], None
            if self.new and not self.order_id.startswith("tvdb:"):
                tmdb = so._clients(self.db)["tmdb"]
                groups, group = tmdb.episode_groups(self.tmdb_id), tmdb.episode_group(self.order_id)
            kept = (self.cur.before if self.cur else {}).get("server") or {}
            for show in self.shows:
                if show["server_source"] != self.server:
                    continue
                prefs = self.source.season_order_prefs(show["server_id"])
                to = (server_value(self.server, prefs, self.order_id, groups, group) if self.new
                      else str(kept.get(str(show["server_id"])) or ""))
                self.server_sets.append({"server_id": str(show["server_id"]), "was": prefs["now"], "to": to})
        except NotNow as exc:
            self.problems.append(str(exc))
        except Exception as exc:  # noqa: BLE001 - said on the sheet
            logger.info("%s didn't say how it orders %s: %s", name, self.tmdb_id, exc)
            self.problems.append("%s didn't answer. Try again in a minute." % name)
        if self.new and not self.cur:
            self.new.before["server"] = {s["server_id"]: s["was"] for s in self.server_sets}

    # what each file is called then
    def _files(self) -> None:
        from core.video.file_ops import Locator, name_check, same_path
        from core.video.library_actions import _local_show_folder
        from core.video.library_manage import show_folder_of
        from core.video.release_parse import parse_release
        from core.video.season_pack import VIDEO_EXTS
        disk = Locator(self.db)
        pairs: List[Tuple[str, str]] = []
        nfo: List[list] = []
        listing: Dict[str, List[str]] = {}
        self.stored: List[dict] = []
        by_local: Dict[str, dict] = {}

        def names(folder: str) -> List[str]:
            if folder not in listing:
                try:
                    listing[folder] = os.listdir(folder)
                except OSError:
                    listing[folder] = []
            return listing[folder]

        for show in sorted(self.shows, key=lambda s: s["server_source"] != self.server):
            to = self.maps[show["id"]]
            files: Dict[str, List[dict]] = {}
            for r in self.db.library_title_files("show", show["id"]):
                files.setdefault(str(r["relative_path"]), []).append(r)
            # the number an anime episode's name counts by is the library's own
            after = {n: i for i, n in enumerate(sorted({n for n in to.values() if n[0] > 0}), start=1)}
            for stored, held in files.items():
                name = stored.replace("\\", "/").rsplit("/", 1)[-1]
                old = sorted({(int(r["season"] or 0), int(r["episode"] or 0)) for r in held})
                # a server that names one episode of a double: the file's own
                # name says which others it holds
                said = parse_release(name)
                if len(old) == 1 and said.get("episode_end") and (said.get("season"), said.get("episode")) == old[0]:
                    old = [(old[0][0], e) for e in range(old[0][1], int(said["episode_end"]) + 1)]
                new = sorted(to.get(o) or self.numbers.get(o) or o for o in old)
                local = disk.locate(held[0])
                ours = show["server_source"] == self.server
                if not ours:
                    # left over from a server that isn't used now: its path
                    # follows when it is one of the files that move
                    there = by_local.get(os.path.normcase(local or ""))
                    if there:
                        self.stored += [{"id": r["file_id"], "was": stored, "from": local, "to": there["to"]}
                                        for r in held]
                    continue
                if old == new:
                    continue
                here = {"filename": name, "from": _codes(old), "to": _codes(new)}
                if len({n[0] for n in new}) > 1 or [n[1] for n in new] != list(
                        range(new[0][1], new[0][1] + len(new))):
                    self.blocked.append({**here, "why": "This file holds %d episodes, and the order puts them "
                                         "in different places." % len(old)})
                    continue
                if not local:
                    self.blocked.append({**here, "why": "SoulSync can't reach this file."})
                    continue
                show_dir = _local_show_folder(local, stored)
                row = dict(held[0], absolute_number=after.get(new[0]), season=new[0][0], episode=new[0][1])
                template, conforms = None, False
                if len(old) == 1:
                    roots, settings = disk.roots("episode"), disk.settings()
                    is_now = name_check(held[0], local, roots, settings)["path"]
                    conforms = bool(is_now and same_path(is_now, local))
                    template = name_check(row, local, roots, settings)["path"]
                elif sof.swap_number(name, old, new) is None:
                    self.blocked.append({**here, "why": "Its name doesn't have the episode's number, and it holds "
                                         "more than one."})
                    continue
                if not conforms and said.get("air_date") and sof.swap_number(name, old, new) is None:
                    continue        # named by the day it aired: still right
                try:
                    want = sof.renamed(local, old, new, show_dir=show_dir, template=template, conforms=conforms,
                                       dirs=[d for d in names(show_dir) if os.path.isdir(os.path.join(show_dir, d))])
                except ValueError:
                    self.blocked.append({**here, "why": "Its name doesn't have the episode's number, and SoulSync "
                                         "can't work out a new one."})
                    continue
                if same_path(local, want) and local == want:
                    continue
                title = " + ".join(str(r["episode_title"] or "") for r in held if r["episode_title"])
                move = {**here, "title": title, "path": local, "want": want,
                        "new_name": os.path.relpath(want, show_dir).replace("\\", "/")}
                self.moves.append(move)
                by_local[os.path.normcase(local)] = {"to": want}
                self.stored += [{"id": r["file_id"], "was": stored, "from": local, "to": want} for r in held]
                pairs.append((local, want))
                folder = os.path.dirname(local)
                near = names(folder)
                stem, new_stem = os.path.splitext(name)[0], os.path.splitext(want)[0]
                base = os.path.basename(local)
                for n in sof.beside(base, near, [v for v in near if os.path.splitext(v)[1].lower() in VIDEO_EXTS]):
                    rest = n[len(os.path.splitext(base)[0]):]
                    pairs.append((os.path.join(folder, n), new_stem + rest))
                    if rest.lower() == ".nfo":
                        nfo.append([new_stem + rest, [list(o) for o in old],
                                    [list(to.get(o) or self.numbers.get(o) or o) for o in old], "nfo"])
                del stem
        for a, b in sof.taken(pairs, os.path.lexists):
            self.blocked.append({"filename": os.path.basename(a), "from": "", "to": "",
                                 "why": "“%s” is already there." % os.path.basename(b)})
        self.todo = [list(s) for s in sof.steps(pairs)] + nfo if not self.blocked else []

    @property
    def ok(self) -> bool:
        return not self.problems and not self.blocked and bool(
            self.changed or self.cur or any(a != b for a, b in self.numbers.items()))

    @property
    def digest(self) -> str:
        """changes when what would be done does: you agree to a preview, not
        to whatever the disk looks like later"""
        what = [self.order_id, self.todo, sorted((k, sorted(m.items())) for k, m in self.maps.items()),
                self.server_sets]
        return hashlib.sha1(json.dumps(what).encode()).hexdigest()[:16]

    def public(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "order": {"id": self.order_id or None, "name": self.new.name if self.new else "The usual order"}
            if not self.problems or getattr(self, "new", None) else None,
            "can": self.ok, "blocked": self.blocked[:_SHOWN],
            "problems": self.problems or ([] if self.ok or self.blocked else [SAME]),
            "episodes": self.changed, "files": len(self.moves),
            "moves": [{k: m[k] for k in ("filename", "new_name", "from", "to", "title")} for m in self.moves[:_SHOWN]],
            "server": self.server.title() if self.server in ("plex", "jellyfin") else None, "digest": self.digest}
        if not self.problems:
            to = self.maps[self.show_id]
            eps = [(to.get((e["season_number"], e["episode_number"])), e) for e in self.eps[self.show_id]]
            seasons: Dict[int, Dict[str, int]] = {}
            for n, e in eps:
                if n:
                    s = seasons.setdefault(n[0], {"episodes": 0, "owned": 0})
                    s["episodes"] += 1
                    s["owned"] += 1 if e["filed"] else 0
            out["seasons"] = [{"season": n, "name": (self.new.seasons.get(n) if self.new else None) or "", **s}
                              for n, s in sorted(seasons.items())]
            if self.new:
                filed = {to[(e["season_number"], e["episode_number"])] for _n, e in eps
                         if e["filed"] and (e["season_number"], e["episode_number"]) in to}
                out["not_listed"] = [_code(r.here) for r in self.new.rows
                                     if not r.listed and r.tmdb[0] > 0 and r.here in filed][:_SHOWN]
        return out


def options(db: Any, show_id: int) -> Dict[str, Any]:
    """``state`` and every order there is: {..., orders: [{id, name, ...,
    usable, why}], note}. one the media server can't show says so up front"""
    from core.video.pack_numbering import orders_of
    out = state(db, show_id)
    conn = db._get_connection()
    try:
        me = conn.execute("SELECT tmdb_id, tvdb_id, server_source, server_id FROM shows WHERE id=?",
                          (int(show_id),)).fetchone()
    finally:
        conn.close()
    if not me or not me["tmdb_id"]:
        return {**out, "orders": [], "note": "This show has no TMDB match yet." if me else "No such show."}
    found = orders_of(so._clients(db), me["tmdb_id"], me["tvdb_id"])
    notes = ["%s didn't answer. Try again in a minute." % " and ".join(found["quiet"])] if found["quiet"] else []
    server, prefs, why_all = str(me["server_source"] or ""), {}, None
    if found["groups"] and server in ("plex", "jellyfin"):
        try:
            prefs = _source(server).season_order_prefs(me["server_id"])
        except Exception as exc:    # noqa: BLE001 - said on the sheet
            logger.info("%s didn't say how it orders show %s: %s", server, show_id, exc)
            why_all = "%s didn't answer. Try again in a minute." % server.title()
            notes.append(why_all)
    orders = []
    for g in found["groups"]:
        why = why_all
        if not why:
            try:
                server_value(server, prefs, str(g["id"]), found["tmdb"])
            except NotNow as exc:
                why = str(exc)
        orders.append({**g, "usable": why is None, "why": why})
    return {**out, "orders": orders, **({"note": " ".join(notes)} if notes else {})}


def plan(db: Any, show_id: int, order_id: Optional[str]) -> Dict[str, Any]:
    recover(db, show_id)
    try:
        return Plan(db, show_id, order_id).public()
    except NotNow as exc:
        return {"can": False, "problems": [str(exc)], "blocked": [], "moves": [], "files": 0, "episodes": 0}


# ── doing it ─────────────────────────────────────────────────────────────────

def _claim(tmdb_id: int, job: Dict[str, Any]) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """(mine, what was there). only who has it may move a show's files: a
    change, or putting a cut off one back"""
    with _LOCK:
        had = _JOBS.get(tmdb_id)
        if (had or {}).get("running"):
            return False, had
        _JOBS[tmdb_id] = job
        return True, had


def _let_go(tmdb_id: int, had: Optional[Dict[str, Any]]) -> None:
    with _LOCK:
        if had is None:
            _JOBS.pop(tmdb_id, None)
        else:
            _JOBS[tmdb_id] = had


def start(db: Any, show_id: int, order_id: Optional[str], digest: str, *, background: bool = True) -> Dict[str, Any]:
    """make the change a preview showed. {success} or {success: False, error}"""
    recover(db, show_id)
    conn = db._get_connection()
    try:
        row = conn.execute("SELECT tmdb_id FROM shows WHERE id=?", (int(show_id),)).fetchone()
    finally:
        conn.close()
    tmdb_id = int(row[0] or 0) if row else 0
    job = {"running": True, "phase": "server", "done": 0, "total": 0, "error": None}
    # before looking: a second click must not plan with what the first changes
    if not _claim(tmdb_id, job)[0]:
        return {"success": False, "error": "This show's order is being changed already."}
    refused: Optional[Dict[str, Any]] = {"success": False, "error": "It didn't start. Look in the log."}
    try:
        p = Plan(db, show_id, order_id)
        if not p.ok:
            refused = {"success": False, "error": (p.problems or [b["why"] for b in p.blocked] or [SAME])[0]}
        elif p.digest != digest:
            refused = {"success": False, "changed": True,
                       "error": "Something changed since you looked. Check the list again."}
        else:
            refused = None
    except NotNow as exc:
        refused = {"success": False, "error": str(exc)}
    finally:
        if refused:
            _let_go(tmdb_id, None)
    if refused:
        return refused
    job["total"] = len(p.todo)
    if background:
        threading.Thread(target=_change, args=(db, p, job, True), daemon=True,
                         name="video-season-order-%s" % p.tmdb_id).start()
    else:
        _change(db, p, job)
    return {"success": True, "files": len(p.moves), "episodes": p.changed}


def _change(db: Any, p: Plan, job: Dict[str, Any], background: bool = False) -> None:
    done = {"steps": 0, "server": 0}
    steps_conn = None
    try:
        marks = {}
        if hasattr(p.source, "watch_marks"):
            # kept by the episode's number there, so they have to move along
            marks = {s["server_id"]: [[u, [[*k, v["played"], v["at"], v["last"]] for k, v in m.items()]]
                                      for u, m in p.source.watch_marks(s["server_id"]).items()]
                     for s in p.server_sets}
        _journal(db, p, {"state": "moving", "steps": p.todo, "server": p.server, "sets": p.server_sets})
        for s in p.server_sets:
            done["server"] += 1
            if s["was"] != s["to"]:
                p.source.set_season_order(s["server_id"], s["to"])
        job["phase"] = "files"
        steps_conn = db._get_connection()

        def save(i: int) -> None:
            steps_conn.execute("INSERT INTO show_season_order_steps (tmdb_id, step) VALUES (?,?) "
                               "ON CONFLICT(tmdb_id) DO UPDATE SET step=excluded.step", (p.tmdb_id, i))
            steps_conn.commit()

        def tick(i: int) -> None:
            done["steps"] = job["done"] = i

        sof.Mover(p.todo, save).forward(tick)
        save(len(p.todo))
        job["phase"] = "library"
        _renumber(db, p, marks)
        job["phase"] = "done"
    except Exception as exc:   # noqa: BLE001 - everything goes back, and the sheet says why
        logger.exception("season order of %s: putting everything back", p.tmdb_id)
        stuck = sof.Mover(p.todo).back(done["steps"])
        _servers_back(p.source, p.server_sets[:done["server"]])
        _forget_run(db, p.tmdb_id)
        job["error"] = ("It didn't work, and everything is back where it was: %s" % exc if not stuck else
                        "It didn't work (%s), and %d files couldn't be put back. They still have their new names: %s"
                        % (exc, len(stuck), ", ".join(os.path.basename(s) for s in stuck[:3])))
        job["running"] = False
        return
    finally:
        if steps_conn is not None:
            steps_conn.close()
    try:
        _after(db, p)
    finally:
        job["running"] = False
    if background:
        _wait_for_server(db, p)


def _wait_for_server(db: Any, p: Plan, every: float = 30.0, times: int = 240) -> None:
    """read the show from the server until it has the renamed files. without
    this the library has to wait for its next scan"""
    from core.video.show_sync import sync_show
    for _ in range(times):
        kept = so.stored(db, p.tmdb_id)
        if not p.server_sets or not kept or not kept.run:
            return
        time.sleep(every)
        try:
            sync_show(db, p.show_id, remove_when_gone=False)
        except Exception as exc:   # noqa: BLE001 - asked again in a moment
            logger.debug("season order: the server isn't there yet: %s", exc)


def _journal(db: Any, p: Plan, run: dict) -> None:
    """write down what is about to happen, before it does"""
    conn = db._get_connection()
    try:
        row = p.cur or Order("", "", [], {}, p.tmdb_id, read_at=so._now())
        row.run = run
        so.save(conn, row)
        conn.execute("INSERT OR REPLACE INTO show_season_order_steps (tmdb_id, step) VALUES (?, 0)", (p.tmdb_id,))
        conn.commit()
    finally:
        conn.close()


def _forget_run(db: Any, tmdb_id: int) -> None:
    conn = db._get_connection()
    try:
        conn.execute("UPDATE show_season_orders SET run=NULL WHERE tmdb_id=?", (int(tmdb_id),))
        conn.execute("DELETE FROM show_season_orders WHERE tmdb_id=? AND order_id=''", (int(tmdb_id),))
        conn.execute("DELETE FROM show_season_order_steps WHERE tmdb_id=?", (int(tmdb_id),))
        _sync_again(conn, tmdb_id)
        conn.commit()
    finally:
        conn.close()


def _sync_again(conn: Any, tmdb_id: Any) -> None:
    """TMDB's list is read once more when the numbers stand: what came in
    while they changed had nowhere to go"""
    conn.execute("UPDATE shows SET episodes_synced=0 WHERE tmdb_id=?", (int(tmdb_id),))


def _servers_back(source: Any, sets: List[dict]) -> None:
    for s in sets:
        try:
            if s["was"] != s["to"]:
                source.set_season_order(s["server_id"], s["was"])
        except Exception:   # noqa: BLE001 - the files and the library are what matter
            logger.warning("the server's order of show %s couldn't be put back", s["server_id"], exc_info=True)


_MOVING = ("SELECT o.tmdb_id, o.run, s.step FROM show_season_orders o LEFT JOIN show_season_order_steps s "
           "ON s.tmdb_id=o.tmdb_id WHERE o.run IS NOT NULL")


def _moving(db: Any, where: str = "", *args: Any) -> List[Tuple[int, dict, int]]:
    conn = db._get_connection()
    try:
        rows = [(int(r[0]), json.loads(r[1]), int(r[2] or 0)) for r in conn.execute(_MOVING + where, args)]
    finally:
        conn.close()
    return [r for r in rows if r[1].get("state") == "moving"]


def recover(db: Any, show_id: Any = None, tmdb_id: Any = None) -> int:
    """put back what a change left half done when SoulSync stopped in it"""
    if show_id is not None:
        rows = _moving(db, " AND o.tmdb_id=(SELECT tmdb_id FROM shows WHERE id=?)", int(show_id))
    elif tmdb_id is not None:
        rows = _moving(db, " AND o.tmdb_id=?", int(tmdb_id))
    else:
        rows = _moving(db)
    put_back = 0
    for of, _run, _step in rows:
        mine, had = _claim(of, {"running": True, "phase": "back", "done": 0, "total": 0, "error": None})
        if not mine:
            continue
        try:
            put_back += _put_back(db, of)
        finally:
            _let_go(of, had)
    return put_back


def _put_back(db: Any, tmdb_id: int) -> int:
    # read again now that nobody else can change it: a change that was just
    # finishing is no cut off one
    found = _moving(db, " AND o.tmdb_id=?", tmdb_id)
    if not found:
        return 0
    _of, run, step = found[0]
    mover = sof.Mover(run.get("steps") or [])
    files = [s for s in mover.todo[:step + 1] if len(s) == 2]
    if files and not any(os.path.lexists(a) or os.path.lexists(b) for a, b in files):
        # the drive isn't there (yet): nothing is lost as long as the list is
        logger.warning("season order of %s was cut off, and its files can't be reached right now", tmdb_id)
        return 0
    logger.warning("season order of %s was cut off: putting it back", tmdb_id)
    for s in mover.back(mover.cut_off_at(step)):
        logger.error("%s has to be renamed by hand", s)
    try:
        source = _source(run.get("server")) if run.get("sets") else None
        if source is not None:
            _servers_back(source, run["sets"])
    except Exception:   # noqa: BLE001 - not connected right after a start
        logger.warning("the server's order of %s couldn't be put back", tmdb_id, exc_info=True)
    _forget_run(db, tmdb_id)
    return 1


# ── the library's numbers ────────────────────────────────────────────────────

_WISH = "episode:%d:%d:%d"


def _renumber(db: Any, p: Plan, marks: Dict[str, Any]) -> None:
    """every number the library keeps, in one transaction. episode ids stay:
    files, watched marks, subtitles and the player's places hang on them"""
    from core.video.mass_rename import _inverse_reroot
    conn = db._get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if p.new and not p.cur:
            p.new.before["seasons"] = {str(s["id"]): [dict(r) for r in conn.execute(
                "SELECT season_number, title, overview, poster_url, monitored, monitor_locked FROM seasons "
                "WHERE show_id=?", (s["id"],))] for s in p.shows}
            p.new.before["scene"] = {str(s["id"]): [list(r) for r in conn.execute(
                "SELECT season_number, episode_number, scene_season, scene_episode FROM episode_scene_numbers "
                "WHERE show_id=?", (s["id"],))] for s in p.shows}
        for show in p.shows:
            _renumber_show(conn, p, show["id"])
        _renumber_wishes(conn, p.tmdb_id, p.numbers)
        arrive: Dict[str, List[Number]] = {}
        for f in p.stored:
            f["now"] = _inverse_reroot(f["to"], f["from"], f["was"])
            if "\\" in f["was"] and "/" not in f["was"]:
                f["now"] = f["now"].replace("/", "\\")
            conn.execute("UPDATE media_files SET relative_path=? WHERE id=?", (f["now"], f["id"]))
            conn.execute("UPDATE video_file_libraries SET relative_path=? WHERE media_file_id=?", (f["now"], f["id"]))
        _rename_facts(conn, p)
        for r in conn.execute(
                "SELECT f.relative_path, e.season_number, e.episode_number, s.server_source FROM media_files f "
                "JOIN episodes e ON e.id=f.episode_id JOIN shows s ON s.id=e.show_id WHERE s.tmdb_id=?", (p.tmdb_id,)):
            if r[3] == p.server:
                arrive.setdefault(r[0], []).append((r[1], r[2]))
        moved = {f["now"] for f in p.stored}
        other = {b for a, b in p.numbers.items() if a != b}
        waits = bool(p.server_sets)
        run = {"state": "waiting", "at": so._now(), "marks": marks,
               "map": [[*a, *b] for a, b in p.numbers.items()],
               "files": {k: v for k, v in arrive.items() if k in moved or other.intersection(v)},
               "gone": sorted({f["was"] for f in p.stored} - moved)} if waits else None
        order = p.new or Order("", "", [], {}, p.tmdb_id, read_at=so._now())
        order.run = run
        if order.id or run:
            so.save(conn, order)
        else:
            conn.execute("DELETE FROM show_season_orders WHERE tmdb_id=?", (p.tmdb_id,))
        conn.execute("DELETE FROM show_season_order_steps WHERE tmdb_id=?", (p.tmdb_id,))
        _sync_again(conn, p.tmdb_id)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _renumber_show(conn: Any, p: Plan, show_id: int) -> None:
    to = p.maps[show_id]
    for eid in p.drops.get(show_id) or []:
        conn.execute("DELETE FROM subtitle_wanted WHERE video_kind='episode' AND video_id=?", (eid,))
        conn.execute("DELETE FROM episodes WHERE id=?", (eid,))
    gone = set(p.drops.get(show_id) or [])
    eps = [e for e in p.eps[show_id] if e["id"] not in gone]
    seasons = {r["season_number"]: dict(r) for r in conn.execute("SELECT * FROM seasons WHERE show_id=?", (show_id,))}
    was: Dict[int, set] = {}
    now: Dict[int, set] = {}
    for e in eps:
        old = (e["season_number"], e["episode_number"])
        was.setdefault(old[0], set()).add(e["id"])
        now.setdefault(to[old][0], set()).add(e["id"])
    came = {e["id"]: e["season_number"] for e in eps}
    flags = {e["id"]: e["monitored"] for e in eps}
    moving = [e for e in eps if to[(e["season_number"], e["episode_number"])] != (e["season_number"], e["episode_number"])]
    conn.executemany("UPDATE episodes SET season_number=season_number+? WHERE id=?",
                     [(_AWAY, e["id"]) for e in moving])
    kept = ((p.cur.before if p.cur else {}).get("seasons") or {}).get(str(show_id)) if not p.new else None
    usual = {s["season_number"]: s for s in kept or []}
    ids: Dict[int, int] = {}
    for n, members in now.items():
        if n not in seasons:
            conn.execute("INSERT INTO seasons (show_id, season_number) VALUES (?,?)", (show_id, n))
        ids[n] = conn.execute("SELECT id FROM seasons WHERE show_id=? AND season_number=?", (show_id, n)).fetchone()[0]
        if was.get(n) == members:
            continue
        # another set of episodes: TMDB's words and poster were for the old one
        facts = usual.get(n) or {"title": (p.new.seasons.get(n) if p.new else None), "overview": None,
                                 "poster_url": None}
        from_flags = {(seasons.get(came[i]) or {}).get("monitored", 1) for i in members}
        if n in usual:
            on, locked = usual[n]["monitored"], usual[n]["monitor_locked"]
        else:
            on = from_flags.pop() if len(from_flags) == 1 else int(any(flags[i] for i in members))
            locked = int(not from_flags and all((seasons.get(came[i]) or {}).get("monitor_locked") for i in members))
        conn.execute("UPDATE seasons SET title=?, overview=?, poster_url=?, monitored=?, monitor_locked=? WHERE id=?",
                     (facts["title"], facts["overview"], facts["poster_url"], on, locked, ids[n]))
    for e in moving:
        n = to[(e["season_number"], e["episode_number"])]
        conn.execute("UPDATE episodes SET season_number=?, episode_number=?, season_id=? WHERE id=?",
                     (*n, ids[n[0]], e["id"]))
    for n in set(was) - set(now):
        conn.execute("DELETE FROM seasons WHERE show_id=? AND season_number=? AND NOT EXISTS "
                     "(SELECT 1 FROM episodes e WHERE e.season_id=seasons.id)", (show_id, n))
    conn.execute("DELETE FROM episode_scene_numbers WHERE show_id=?", (show_id,))
    scene = [(*r.here, *r.release) for r in p.new.rows if r.here != r.release] if p.new else \
        ((p.cur.before.get("scene") or {}).get(str(show_id)) or [])
    conn.executemany("INSERT INTO episode_scene_numbers (show_id, season_number, episode_number, scene_season, "
                     "scene_episode) VALUES (?,?,?,?,?)", [(show_id, *r) for r in scene])
    # an order its packs follow says where each file goes in the library
    from core.video.pack_numbering import dumps, loads
    packs = loads(conn.execute("SELECT pack_numbering FROM shows WHERE id=?", (show_id,)).fetchone()[0])
    if packs:
        packs["map"] = [[a, b, *(to.get((s, e)) or p.numbers.get((s, e)) or (s, e))] for a, b, s, e in packs["map"]]
        conn.execute("UPDATE shows SET pack_numbering=? WHERE id=?", (dumps(packs), show_id))


def _renumber_wishes(conn: Any, tmdb_id: int, numbers: Dict[Number, Number]) -> None:
    """wishes, requests and what stops a wish: kept by the show's id and the
    episode's number"""
    moving = {a: b for a, b in numbers.items() if a != b}
    for table, where in (("video_wishlist", "kind='episode' AND "), ("video_requests", "kind='episode' AND "),
                         ("video_airing_offers", "")):
        conn.executemany(
            "UPDATE %s SET season_number=season_number+%d WHERE %stmdb_id=? AND season_number=? AND episode_number=?"
            % (table, _AWAY, where), [(tmdb_id, *a) for a in moving])
        conn.executemany(
            "UPDATE OR REPLACE %s SET season_number=?, episode_number=? WHERE %stmdb_id=? AND season_number=? "
            "AND episode_number=?" % (table, where),
            [(*b, tmdb_id, a[0] + _AWAY, a[1]) for a, b in moving.items()])
    for table in ("video_wish_attempts", "video_wish_blocklist", "video_grab_log"):
        conn.executemany("UPDATE OR REPLACE %s SET wish_key=? WHERE wish_key=?" % table,
                         [("~" + _WISH % (tmdb_id, *a), _WISH % (tmdb_id, *a)) for a in moving])
        conn.executemany("UPDATE OR REPLACE %s SET wish_key=? WHERE wish_key=?" % table,
                         [(_WISH % (tmdb_id, *b), "~" + _WISH % (tmdb_id, *a)) for a, b in moving.items()])
    changed = {s for pair in moving.items() for s, _e in pair}
    for n in changed:
        # a season pack tried before was another season's
        for table in ("video_wish_attempts", "video_wish_blocklist"):
            conn.execute("DELETE FROM %s WHERE wish_key=?" % table, ("season:%d:%d" % (tmdb_id, n),))
    seasons: Dict[int, set] = {}
    for a, b in numbers.items():
        seasons.setdefault(a[0], set()).add(b[0])
    for rid, raw in conn.execute("SELECT id, requested_seasons FROM video_requests WHERE tmdb_id=? AND kind='show' "
                                 "AND requested_seasons IS NOT NULL", (tmdb_id,)).fetchall():
        try:
            asked = [int(s) for s in json.loads(raw)]
        except (TypeError, ValueError):
            continue
        conn.execute("UPDATE video_requests SET requested_seasons=? WHERE id=?",
                     (json.dumps(sorted(set().union(*(seasons.get(s) or {s} for s in asked)))) if asked else raw, rid))


def _rename_facts(conn: Any, p: Plan) -> None:
    """what was measured in a file is kept by its name: loudness, preview
    thumbnails, its languages. measured again only if that were lost"""
    renames = {(os.path.basename(f["from"]), os.path.basename(f["to"])) for f in p.stored}
    for table in ("video_file_loudness", "video_preview_thumbs", "video_file_probes"):
        conn.executemany("UPDATE OR REPLACE %s SET file_name=? WHERE file_name=?" % table,
                         [("\x01" + a, a) for a, b in renames if a != b])
        conn.executemany("UPDATE OR REPLACE %s SET file_name=? WHERE file_name=?" % table,
                         [(b, "\x01" + a) for a, b in renames if a != b])
    conn.executemany("UPDATE video_marker_sidecars SET path=? WHERE media_file_id=?",
                     [(os.path.splitext(f["to"])[0] + os.path.splitext(r[0])[1], f["id"]) for f in p.stored
                      for r in conn.execute("SELECT path FROM video_marker_sidecars WHERE media_file_id=?",
                                            (f["id"],)).fetchall()])


def _after(db: Any, p: Plan) -> None:
    """the history, the manager's list and the media server. nothing here can
    undo the change any more, so nothing here may fail it"""
    from core.video import file_history
    batch = uuid.uuid4().hex
    conn = db._get_connection()
    try:
        now = {f["from"]: f for f in p.stored}
        conn.executemany(
            "INSERT INTO video_file_changes (action, kind, item_id, title, label, file_id, from_path, to_path, "
            "from_stored, to_stored, batch) VALUES ('order','show',?,?,?,?,?,?,?,?,?)",
            [(p.show_id, p.me["title"], "%s to %s" % (m["from"], m["to"]), now[m["path"]]["id"], m["path"], m["want"],
              now[m["path"]]["was"], now[m["path"]]["now"], batch) for m in p.moves])
        conn.commit()
    except Exception:   # noqa: BLE001
        logger.debug("season order: history not written", exc_info=True)
    finally:
        conn.close()
    assert "order" in file_history.ACTIONS
    try:
        from core.video import library_manager
        library_manager.refresh(db, "shows", [s["id"] for s in p.shows])
    except Exception:   # noqa: BLE001 - it is built again anyway
        logger.debug("season order: manager list not refreshed", exc_info=True)
    for s in p.server_sets:
        try:
            p.source.refresh_sections("show")
            p.source.refresh_show(s["server_id"])
        except Exception:   # noqa: BLE001 - its own scan finds them too
            logger.warning("season order: the server wasn't told to scan", exc_info=True)


# ── the media server comes back with the renamed files ───────────────────────

def _path(value: Any) -> str:
    return str(value or "").replace("\\", "/")


def _files_of(ep: dict) -> List[dict]:
    files = ep.get("files") or ep.get("file") or []
    return [files] if isinstance(files, dict) else list(files)


def arriving(db: Any, server_source: str, item: dict) -> Optional[dict]:
    """called with a show as the media server has it, before the library takes
    it over. None says not yet: the show's order just changed and the server
    still has the old names. otherwise the show, with the watched marks it
    should have."""
    conn = db._get_connection()
    try:
        if not conn.execute("SELECT 1 FROM show_season_orders LIMIT 1").fetchone():
            return item
        row = conn.execute("SELECT tmdb_id FROM shows WHERE server_source=? AND server_id=?",
                           (server_source, str(item.get("server_id")))).fetchone()
        tmdb_id = (row[0] if row else None) or item.get("tmdb_id")
        kept = conn.execute("SELECT * FROM show_season_orders WHERE tmdb_id=?", (tmdb_id,)).fetchone()
        if not kept:
            return item
        order = so._from_db(kept)
        if not order.run:
            if not so.still_follows(order, [((se.get("season_number"), ep.get("episode_number")), ep.get("air_date"))
                                            for se in item.get("seasons") or [] for ep in se.get("episodes") or []]):
                logger.warning("%s is back in its usual season order on the media server", item.get("title"))
                conn.execute("DELETE FROM show_season_orders WHERE tmdb_id=?", (tmdb_id,))
                conn.commit()
            return item
    finally:
        conn.close()
    run = order.run or {}
    if run.get("state") == "moving":
        # cut off by a restart: the old names are back after this, unless the
        # drive isn't there. one that is running now isn't touched
        return item if recover(db, tmdb_id=tmdb_id) else None
    want = {_path(k): {tuple(n) for n in v} for k, v in (run.get("files") or {}).items()}
    gone = {_path(g) for g in run.get("gone") or []}
    has: Dict[str, set] = {}
    for season in item.get("seasons") or []:
        for ep in season.get("episodes") or []:
            for f in _files_of(ep):
                has.setdefault(_path(f.get("relative_path") or f.get("path")), set()).add(
                    (season["season_number"], ep.get("episode_number")))
    there = all(v <= has.get(k, set()) for k, v in want.items())
    if not there:
        if _younger(run["at"], SERVER_HAS):
            return None
        logger.warning("season order of %s: the server still numbers it another way, its numbers count", tmdb_id)
    # an old name it still lists is only a memory of the file
    for season in item.get("seasons") or []:
        keep = []
        for ep in season.get("episodes") or []:
            files = _files_of(ep)
            left = [f for f in files if _path(f.get("relative_path") or f.get("path")) not in gone]
            if len(left) != len(files):
                ep.pop("file", None)
                ep["files"] = left
            if left or not files:
                keep.append(ep)
        season["episodes"] = keep
    item["seasons"] = [s for s in item.get("seasons") or [] if s["episodes"]]
    if there and run.get("marks"):
        _marks_back(db, server_source, item, run)
    _forget_run(db, int(tmdb_id))
    return item


def _marks_back(db: Any, server_source: str, item: dict, run: dict) -> None:
    """watched marks under the new numbers: on the server for everybody, and
    in this read of it for the library"""
    to = {(a, b): (c, d) for a, b, c, d in run.get("map") or []}
    marks = {u: {to.get((s, e), (s, e)): {"played": p, "at": at, "last": last} for s, e, p, at, last in rows}
             for u, rows in (run["marks"].get(str(item.get("server_id"))) or [])}
    if not marks:
        return
    try:
        source = _source(server_source)
        changed = source.put_watch_marks(item["server_id"], marks)
        logger.info("season order: %d watched marks moved with their episodes", changed)
    except Exception:   # noqa: BLE001 - the library's own are right either way
        logger.warning("season order: the server's watched marks couldn't be moved", exc_info=True)
    conn = db._get_connection()
    try:
        ours = {(r[0], r[1]): r for r in conn.execute(
            "SELECT e.season_number, e.episode_number, e.play_count, e.last_viewed_at, e.view_offset_ms "
            "FROM episodes e JOIN shows s ON s.id=e.show_id WHERE s.server_source=? AND s.server_id=?",
            (server_source, str(item.get("server_id"))))}
    finally:
        conn.close()
    for season in item.get("seasons") or []:
        for ep in season["episodes"]:
            r = ours.get((season["season_number"], ep.get("episode_number")))
            if r:
                ep.update(play_count=r[2], last_viewed_at=r[3], view_offset_ms=r[4])


def state(db: Any, show_id: int) -> Dict[str, Any]:
    """{current: {id, name} | None, newer, running, phase, done, total, failed,
    waiting, cut_off, server}: what the sheet shows, and asks again while something happens"""
    recover(db, show_id)
    conn = db._get_connection()
    try:
        row = conn.execute("SELECT o.* FROM show_season_orders o JOIN shows s ON s.tmdb_id=o.tmdb_id WHERE s.id=?",
                           (int(show_id),)).fetchone()
        tmdb = conn.execute("SELECT tmdb_id, server_source FROM shows WHERE id=?", (int(show_id),)).fetchone()
    finally:
        conn.close()
    order = so._from_db(row) if row else None
    server = str(tmdb["server_source"] or "") if tmdb else ""
    with _LOCK:
        job = dict(_JOBS.get(int(tmdb[0])) or {}) if tmdb and tmdb[0] else {}
    return {"current": {"id": order.id, "name": order.name} if order and order.id else None,
            "newer": bool(order and order.id and order.newer),
            "running": bool(job.get("running")), "phase": job.get("phase"), "done": job.get("done") or 0,
            "total": job.get("total") or 0, "failed": job.get("error"),
            "server": server.title() if server in ("plex", "jellyfin") else None,
            "cut_off": bool(order and (order.run or {}).get("state") == "moving" and not job.get("running")),
            "waiting": bool(order and (order.run or {}).get("state") == "waiting")}
