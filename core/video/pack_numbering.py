"""Packs numbered another way than TMDB (#2861).

Dragon Ball Z Kai is 6 seasons in one country and 3 in another, a DVD release
cuts a show differently from its broadcast. The library keeps its own
numbering; a show can say its PACKS are numbered by one of the other orderings
TMDB keeps for it (an "episode group") or one of TVDB's (aired, DVD, absolute,
alternate: id ``tvdb:dvd``), and a pack's own SxxEyy is translated onto the
library's before anything is placed. Files that went in by the pack's own
numbers before the order was picked are filed again with refile (#3036).

The translation is built once, when the choice is saved, and kept on the show
(``shows.pack_numbering``) as JSON::

    {"id": "<group id>", "name": "DVD order", "map": [[ps, pe, s, e], ...],
     "aired": ["2011-10-02", ...]}

so an import never waits on, or depends on, TMDB being reachable. ``aired`` is
the day each row's episode was first shown: a library that follows TVDB has
TMDB's S01E59 of Hunter x Hunter as S02E01, and the day is what says so (#3224).

How a group's seasons are numbered: TMDB gives each one an ``order``. A group
named like specials is season 0. The rest keep their order, shifted up by one
when they start at 0 (most groups that have no specials group count from 0:
order 0 is "Season 1"). Episodes are numbered from 1 by their order within
their group.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("video.pack_numbering")

_SPECIALS = re.compile(r"^\s*(specials?|extras?|bonus|ova|season\s*0+)\b", re.IGNORECASE)

# TMDB's group types, for the picker
GROUP_TYPES = {1: "Original air date", 2: "Absolute", 3: "DVD", 4: "Digital",
               5: "Story arc", 6: "Production", 7: "TV"}


def describe_groups(raw: List[dict]) -> List[dict]:
    """TMDB's group list, trimmed for the picker."""
    out = []
    for g in raw or []:
        try:
            gtype = int(g.get("type") or 0)
        except (TypeError, ValueError):
            gtype = 0
        out.append({
            "id": str(g.get("id")),
            "name": str(g.get("name") or "").strip() or GROUP_TYPES.get(gtype, "Another order"),
            "type": gtype,
            "type_name": GROUP_TYPES.get(gtype, ""),
            "seasons": int(g.get("group_count") or 0),
            "episodes": int(g.get("episode_count") or 0),
            "description": str(g.get("description") or "").strip(),
        })
    return out


def _seasons_of(group: Any) -> List[Tuple[int, dict]]:
    """[(season number, TMDB's group)] of an episode group"""
    seasons = [g for g in ((group or {}).get("groups") or []) if isinstance(g, dict)]
    orders = [int(g.get("order") or 0) for g in seasons if not _SPECIALS.match(str(g.get("name") or ""))]
    shift = 1 if orders and min(orders) == 0 else 0
    return [(0 if _SPECIALS.match(str(g.get("name") or "")) else int(g.get("order") or 0) + shift, g)
            for g in seasons]


def season_names(group: Any) -> Dict[int, str]:
    """{season number: its name} where it says more than 'Season 3': a story
    arc's, a volume's"""
    out = {}
    for number, g in _seasons_of(group if isinstance(group, dict) else None):
        name = str(g.get("name") or "").strip()
        if number and name and not re.match(r"^(season|series)?\s*0*\d+$", name, re.IGNORECASE):
            out.setdefault(number, name)
    return out


def build(group: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The stored translation for one TMDB episode group, or None when it
    maps no episodes."""
    if not isinstance(group, dict):
        return None
    rows: List[List[int]] = []
    aired: List[str] = []
    seen = set()
    for pack_season, g in _seasons_of(group):
        eps = sorted((e for e in (g.get("episodes") or []) if isinstance(e, dict)),
                     key=lambda e: int(e.get("order") or 0))
        for i, e in enumerate(eps, start=1):
            s, n = e.get("season_number"), e.get("episode_number")
            if s is None or n is None or (pack_season, i) in seen:
                continue
            seen.add((pack_season, i))
            rows.append([pack_season, i, int(s), int(n)])
            aired.append(str(e.get("air_date") or "")[:10])
    if not rows:
        return None
    return {"id": str(group.get("id") or ""), "name": str(group.get("name") or "").strip(),
            "map": rows, "aired": aired}


TVDB_PREFIX = "tvdb:"


def orders_of(clients: Dict[str, Any], tmdb_id: Any, tvdb_id: Any) -> Dict[str, Any]:
    """every order TMDB and TVDB keep for a show: {groups: what the picker
    lists, tmdb: TMDB's own list, quiet: who didn't answer}"""
    groups, raw, quiet = [], [], []
    try:
        raw = clients["tmdb"].episode_groups(tmdb_id)
        groups = describe_groups(raw)
    except Exception as exc:  # noqa: BLE001 - said on the sheet
        logger.info("TMDB episode groups for %s failed: %s", tmdb_id, exc)
        quiet.append("TMDB")
    # TVDB has orders TMDB lacks: Hunter x Hunter's 7 season DVD cut (#3036)
    tvdb = clients.get("tvdb")
    if tvdb_id and tvdb is not None and tvdb.enabled:
        try:
            groups = groups + describe_tvdb(tvdb.season_orders(tvdb_id))
        except Exception as exc:  # noqa: BLE001 - said on the sheet
            logger.info("TVDB season orders for %s failed: %s", tvdb_id, exc)
            quiet.append("TVDB")
    return {"groups": groups, "tmdb": raw, "quiet": quiet}


def describe_tvdb(orders: List[dict]) -> List[dict]:
    """TVDB's orders in the picker's shape, after TMDB's."""
    return [{"id": TVDB_PREFIX + str(o["type"]), "name": "TVDB: " + str(o["name"]), "type": 0,
             "type_name": "TVDB", "seasons": int(o.get("seasons") or 0), "episodes": 0,
             "description": ""} for o in orders or []]


def build_tvdb(order: Dict[str, Any], numbered: List[dict], aired: List[dict],
               library: Dict[Tuple[int, int], Tuple[Any, Any]]) -> Optional[Dict[str, Any]]:
    """The stored translation for one TVDB order, or None when nothing pairs.

    ``numbered`` is the show's episodes as that order numbers them, ``aired``
    the same episodes (same ids) in TVDB's aired order, ``library`` the show's
    own {(season, episode): (air date, title)}. An episode is TVDB's by its id
    and the library's by when it aired."""
    from core.video.numbering import align
    onto: Dict[Tuple[int, int], Tuple[int, int]] = {}
    for special in (False, True):
        onto.update(align(
            [((e["season_number"], e["episode_number"]), e.get("air_date")) for e in aired or []
             if (e["season_number"] == 0) == special],
            [(k, air) for k, (air, _t) in (library or {}).items() if air and (k[0] == 0) == special]))
    by_id = {e["id"]: onto.get((e["season_number"], e["episode_number"])) for e in aired or []}
    rows, days, seen = [], [], set()
    for e in sorted(numbered or [], key=lambda e: (e["season_number"], e["episode_number"])):
        key, there = (e["season_number"], e["episode_number"]), by_id.get(e["id"])
        if there and key not in seen:
            seen.add(key)
            rows.append([*key, *there])
            days.append(str(library[there][0] or "")[:10])
    if not any(r[0] > 0 for r in rows):
        return None
    return {"id": TVDB_PREFIX + str(order.get("type") or ""),
            "name": "TVDB: " + str(order.get("name") or order.get("type") or ""), "map": rows, "aired": days}


def read_order(db, clients: Dict[str, Any], show_id: int, tmdb_id: Any, tvdb_id: Any,
               order_id: str) -> Optional[Dict[str, Any]]:
    """the translation for an order from the picker, read from whoever keeps
    it. None when it lists nothing; raises when they don't answer."""
    if not order_id.startswith(TVDB_PREFIX):
        got = build(clients["tmdb"].episode_group(order_id))
        from core.video.season_order import of_show
        kept = of_show(db, show_id)
        if got and kept:
            # the library isn't numbered as TMDB has it (#3224)
            pairs = [(row, day, kept.here(row[2:])) for row, day in zip(got["map"], got["aired"], strict=True)]
            got["map"] = [[*row[:2], *there] for row, _day, there in pairs if there]
            got["aired"] = [day for _row, day, there in pairs if there]
        return got
    tvdb, kind = clients["tvdb"], order_id[len(TVDB_PREFIX):]
    order = next((o for o in tvdb.season_orders(tvdb_id) if o["type"] == kind), None)
    return build_tvdb(order, tvdb.order_episodes(tvdb_id, kind), tvdb.order_episodes(tvdb_id, "official"),
                      db.episode_days(show_id)) if order else None


def dumps(numbering: Optional[Dict[str, Any]]) -> Optional[str]:
    return json.dumps(numbering, separators=(",", ":")) if numbering else None


def loads(raw: Any) -> Optional[Dict[str, Any]]:
    """The stored JSON back, or None for nothing or anything unreadable."""
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("map"), list):
        return None
    return data


def _as_the_library_has_it(aired: Dict[Tuple[int, int], str],
                           library: Dict[Tuple[int, int], Tuple[Any, Any]]
                           ) -> Dict[Tuple[int, int], Optional[Tuple[int, int]]]:
    """{an order's episode: the library's number for it} for the ones that
    have another there, None for one that can't be found (#3224).

    only asked when each side has numbers the other doesn't: then the two cut
    the show at other places. with the same numbers on both sides they are the
    same episodes, whatever a day that moved since the order was picked says."""
    from core.video.numbering import _day, align
    out: Dict[Tuple[int, int], Optional[Tuple[int, int]]] = {}
    for special in (False, True):
        ours = {k: _day(air) for k, (air, _t) in library.items() if (k[0] == 0) == special and _day(air)}
        theirs = {k: _day(d) for k, d in aired.items() if (k[0] == 0) == special}
        if not (ours.keys() - theirs.keys()) or not (theirs.keys() - ours.keys()):
            continue
        same = {k for k, day in theirs.items() if day and ours.get(k) == day}
        moved = {k: to for k, to in align(list(theirs.items()), list(ours.items())).items()
                 if k not in same and to != k and to not in same}
        if moved:
            # past this a number can be another episode's: what has no place
            # by its day has none
            out.update({k: moved.get(k) for k in theirs if k not in same})
    return out


def translation(numbering: Optional[Dict[str, Any]],
                library: Optional[Dict[Tuple[int, int], Tuple[Any, Any]]] = None
                ) -> Optional[Dict[Tuple[int, int], Tuple[int, int]]]:
    """{(pack season, pack episode): (season, episode)} or None. ``library`` is
    the show's own {(season, episode): (air date, title)}: with it the answer
    is in the library's numbers, without it in the ones the order was saved
    with."""
    data = loads(numbering) if not isinstance(numbering, dict) else numbering
    if not data:
        return None
    out: Dict[Tuple[int, int], Tuple[int, int]] = {}
    days, aired = data.get("aired") or [], {}
    for i, row in enumerate(data.get("map") or []):
        try:
            ps, pe, s, e = (int(x) for x in row)
        except (TypeError, ValueError):
            continue
        out[(ps, pe)] = (s, e)
        aired[(s, e)] = days[i] if i < len(days) else ""
    if library and any(aired.values()):
        there = _as_the_library_has_it(aired, library)
        out = {k: there.get(v, v) for k, v in out.items()}
        out = {k: v for k, v in out.items() if v}
    return out or None


# ── what is in the library already (#3036) ───────────────────────────────────

def _own_numbers(db, show_id: int, rows: List[dict]) -> Dict[int, Tuple[Tuple[int, int], bool]]:
    """{file id: (the number the file came with, did it come in a pack)} for
    the show's files soulsync downloaded: the download history keeps every
    file's name as it was. found by where it was put, or by its size once it
    was renamed."""
    from core.video.release_parse import parse_release
    from core.video.season_pack import VIDEO_EXTS, episode_keys_for
    base = lambda p: re.split(r"[\\/]", str(p or ""))[-1]  # noqa: E731
    conn = db._get_connection()
    try:
        show = conn.execute("SELECT title, tmdb_id FROM shows WHERE id=?", (int(show_id),)).fetchone()
        if not show:
            return {}
        past = [dict(r) for r in conn.execute(
            "SELECT kind, release_title, filename, dest_path, size_bytes FROM video_download_history "
            "WHERE outcome='completed' AND filename IS NOT NULL AND kind IN ('show', 'episode', 'season') "
            "AND ((media_id=? AND COALESCE(media_source, '')<>'library') "
            "OR (media_id=? AND media_source='library') OR title=? COLLATE NOCASE) ORDER BY id",
            (str(show["tmdb_id"]), str(show_id), show["title"]))]
    finally:
        conn.close()
    by_name, by_size = {}, {}
    for h in past:
        name = base(h["filename"])
        keys = episode_keys_for(name)
        if len(keys) != 1:
            continue
        release = str(h["release_title"] or "")
        in_pack = (parse_release(release).get("episode") is None
                   or (h["kind"] != "episode" and release == h["filename"]
                       and "." + name.rsplit(".", 1)[-1].lower() in VIDEO_EXTS))
        by_name[base(h["dest_path"])] = by_size[h["size_bytes"] or -1] = (keys[0], in_pack)
    out = {}
    for r in rows:
        got = by_name.get(base(r.get("relative_path"))) or by_size.get(r.get("size_bytes") or -2)
        if got:
            out[r["file_id"]] = got
    return out


def _put_there(db, show_id: int) -> set:
    """{(stored path, episode id)} of the files someone filed under another
    episode, or this did, and didn't undo"""
    conn = db._get_connection()
    try:
        return {(r[0], r[1]) for r in conn.execute(
            "SELECT to_stored, to_episode_id FROM video_file_changes WHERE kind='show' AND item_id=? "
            "AND action='reassign' AND undone_at IS NULL", (int(show_id),))}
    finally:
        conn.close()


def refile_plan(db, show_id: int, file_ids: Optional[List[Any]] = None) -> Dict[str, Any]:
    """the show's files that sit under their pack's own numbers, and where the
    order its packs follow puts each. nothing is changed here.

    a file is only listed while it still sits where the pack numbered it: one
    read through the order on its way in, or filed by hand since, is where it
    belongs. ``sure`` says it is known to be the pack's number: soulsync took
    it out of a pack, or there is no such episode. for the rest only you know
    whose numbers they carry.

    ``file_ids``: the ones to move, all the sure ones when not given.
    {order, moves: [{file_id, filename, from, to, title, sure, episode ids}],
    blocked: [{file_id, filename, from, to, why}]} or {error}."""
    numbering = db.show_pack_numbering(show_id)
    if not numbering:
        return {"error": "Pick the order this show's packs are numbered by first."}
    from core.video.library_actions import _label, _name
    rows = db.library_title_files("show", show_id)
    own, placed = _own_numbers(db, show_id, rows), _put_there(db, show_id)
    conn = db._get_connection()
    try:
        episodes = {(int(r["season_number"]), int(r["episode_number"])): dict(r) for r in conn.execute(
            "SELECT id, season_number, episode_number, title, air_date FROM episodes WHERE show_id=?",
            (int(show_id),))}
    finally:
        conn.close()
    order = translation(numbering, {k: (e["air_date"], e["title"]) for k, e in episodes.items()}) or {}
    listed = set(order.values())
    found = []
    for r in rows:
        at = (int(r.get("season") or 0), int(r.get("episode") or 0))
        to = order.get(at)
        named, in_pack = own.get(r["file_id"], (None, False))
        if to is None or to == at or (named and named != at):
            continue
        if (r.get("relative_path"), r["item_id"]) in placed:
            continue
        there = episodes.get(to)
        found.append({
            "file_id": r["file_id"], "filename": _name(r), "from": _label(r), "to": "S%02dE%02d" % to,
            "title": (there or {}).get("title") or "", "from_episode_id": r["item_id"],
            "to_episode_id": (there or {}).get("id"),
            "sure": bool(in_pack or (at not in listed and not (episodes.get(at) or {}).get("air_date")))})
    wanted = {m["file_id"] for m in found if m["sure"]} if file_ids is None else {int(f) for f in file_ids}
    # an episode is free when nothing is filed there, or what is moves out too.
    # one that can't move blocks what wanted its place, so go round until it holds
    blocked: Dict[int, dict] = {}
    while True:
        staying = {r["item_id"] for r in rows
                   if r["file_id"] not in wanted or r["file_id"] in blocked}
        more = {}
        for m in found:
            if m["file_id"] not in wanted or m["file_id"] in blocked:
                continue
            if m["to_episode_id"] is None:
                more[m["file_id"]] = "%s isn't in the library's episode list yet. Refresh the show's details." % m["to"]
            elif m["to_episode_id"] in staying:
                more[m["file_id"]] = "%s already has a file that stays" % m["to"]
        if not more:
            break
        blocked.update({k: {"why": v} for k, v in more.items()})
    return {"order": numbering.get("name") or "", "moves": found,
            "files": sum(1 for m in found if m["file_id"] in wanted and m["file_id"] not in blocked),
            "blocked": [{**{k: m[k] for k in ("file_id", "filename", "from", "to")}, **blocked[m["file_id"]]}
                        for m in found if m["file_id"] in blocked]}


def refile(db, show_id: int, file_ids: Optional[List[Any]] = None) -> Dict[str, Any]:
    """file the ticked ones (or every sure one) where the order has them,
    renamed to match and undone together."""
    from core.video.library_actions import file_under
    plan = refile_plan(db, show_id, file_ids)
    if plan.get("error"):
        return {"success": False, "error": plan["error"]}
    stuck = {b["file_id"] for b in plan["blocked"]}
    wanted = {m["file_id"] for m in plan["moves"] if m["sure"]} if file_ids is None else {int(f) for f in file_ids}
    moves = [m for m in plan["moves"] if m["file_id"] in wanted and m["file_id"] not in stuck]
    if not moves:
        why = plan["blocked"][0]["why"] if plan["blocked"] else "Nothing to file: they are where the order has them."
        return {"success": False, "error": why, "blocked": plan["blocked"]}
    res = file_under(db, moves)
    if res.get("batch"):
        # the seasons only the pack's numbers made ("4 new seasons") go with it
        db.drop_vacated_episodes(show_id, [m["from_episode_id"] for m in moves], res["batch"])
    return {**res, "blocked": plan["blocked"]}
