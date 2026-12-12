"""Leaving Soon (#2503, Maintainerr parity): rules put owned titles on a dated
list, everyone gets a grace period to watch, then the rule's action happens.

The loop:

1. **Rules pick titles.** A rule is a movie or show rule set: the smart
   collection fields (genre, year, ratings, added, released, watched, ...)
   plus the ones a cleanup needs (last watched, size, which library,
   requested). Gated titles are never picked: locked (the padlock), marked
   Keep (an exclusion, forever), someone part-way through it, a request not
   watched yet by whoever asked. A title already on the list, done by this
   rule, or rescued in the last ``RESCUE_COOLDOWN_DAYS`` isn't picked again.
2. **A date.** A picked title gets ``leaves_at = now + grace days``, stored as
   wall-clock epoch seconds, so restarts never move it. It shows on its page
   ("Leaving Jan 3") and in a "Leaving Soon" collection on Plex / Jellyfin
   (the collection sync, kind 'leaving'), and the leaving-soon notification
   goes to whoever started it.
3. **Rescue.** Until the date, the title comes off the list (status
   'rescued', with the reason) when anyone watches or starts it, someone
   requests it, it's locked or marked Keep, it no longer matches its rule,
   or its rule is switched off or deleted.
4. **The action**, at the date, checked once more first:
   - ``recycle``: the whole title through Delete Title into the recycle bin,
     never a hard delete: with the recycle bin off, or a folder with nowhere
     to recycle to, nothing happens and the row says why
   - ``unmonitor``: stop following / hunting it
   - ``unwish``: off every wishlist, its downloads cancelled
5. **Undo.** A recycle puts the bin entries back where they were (the next
   scan reads the title in again); an unmonitor follows it again. Either way
   the title is marked Keep, so no rule takes it again.

Everything is off until switched on (``leaving_soon_enabled``), and a rule
starts switched off. ``preview`` is the dry run: the same work with no
writes, every title and the date it would leave.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("video.leaving_soon")

ENABLED_KEY = "leaving_soon_enabled"
KINDS = ("movie", "show")
ACTIONS = ("recycle", "unmonitor", "unwish")
DEFAULT_GRACE_DAYS = 14
MAX_GRACE_DAYS = 365
RESCUE_COOLDOWN_DAYS = 30
COLLECTION_NAME = "Leaving Soon (SoulSync)"
_TABLE = {"movie": "movies", "show": "shows"}


# ── settings ─────────────────────────────────────────────────────────────────

def is_enabled(db) -> bool:
    return str(db.get_setting(ENABLED_KEY) or "0") == "1"


def set_enabled(db, on: bool) -> bool:
    db.set_setting(ENABLED_KEY, "1" if on else "0")
    try:
        ensure_collections(db, on)
    except Exception:   # noqa: BLE001 - the list works without the server collection
        logger.debug("leaving soon collections not set up", exc_info=True)
    return bool(on)


# ── the rule fields a cleanup adds to the smart collection ones ─────────────

def _last_watched_sql(kind: str) -> str:
    """the latest watch anyone made, the server's or a profile's own (NULL:
    never). stamps compared as 'YYYY-MM-DD HH:MM:SS'"""
    if kind == "movie":
        return ("NULLIF(MAX(REPLACE(COALESCE(movies.last_viewed_at, ''), 'T', ' '), "
                "REPLACE(COALESCE((SELECT MAX(ws.last_viewed_at) FROM video_watch_state ws "
                "WHERE ws.kind = 'movie' AND ws.item_id = movies.id), ''), 'T', ' ')), '')")
    return ("NULLIF(MAX(REPLACE(COALESCE((SELECT MAX(e.last_viewed_at) FROM episodes e "
            "WHERE e.show_id = shows.id), ''), 'T', ' '), "
            "REPLACE(COALESCE((SELECT MAX(ws.last_viewed_at) FROM video_watch_state ws "
            "JOIN episodes e2 ON e2.id = ws.item_id WHERE ws.kind = 'episode' "
            "AND e2.show_id = shows.id), ''), 'T', ' ')), '')")


def _size_sql(kind: str) -> str:
    if kind == "movie":
        return "(SELECT COALESCE(SUM(f.size_bytes), 0) FROM media_files f WHERE f.movie_id = movies.id)"
    return ("(SELECT COALESCE(SUM(f.size_bytes), 0) FROM media_files f JOIN episodes e "
            "ON e.id = f.episode_id WHERE e.show_id = shows.id)")


def _days(value: Any) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        from core.video.collections.smart_filter import SmartFilterError
        raise SmartFilterError(f"expected a number of days, got {value!r}") from None
    if n < 0:
        from core.video.collections.smart_filter import SmartFilterError
        raise SmartFilterError("days can't be negative")
    return n


def _extra_rule(rule: Dict[str, Any], kind: str) -> Optional[Tuple[str, list]]:
    """the cleanup fields, or None for a smart collection field"""
    from core.video.collections.smart_filter import SmartFilterError
    field, op, value = rule.get("field"), rule.get("op"), rule.get("value")
    t = _TABLE[kind]
    if field == "last_watched":
        lw = _last_watched_sql(kind)
        if op == "never":
            return f"({lw}) IS NULL", []
        # watch stamps are local time: compared with local now (added_at,
        # CURRENT_TIMESTAMP, is UTC and compared with UTC now below)
        if op == "not_in_last_days":    # never, or not lately
            return (f"(({lw}) IS NULL OR ({lw}) < datetime('now', 'localtime', ?))",
                    [f"-{_days(value)} days"])
        if op == "in_last_days":
            return (f"(({lw}) IS NOT NULL AND ({lw}) >= datetime('now', 'localtime', ?))",
                    [f"-{_days(value)} days"])
        raise SmartFilterError(f"operator {op!r} is not valid for 'last_watched'")
    if field == "added" and op == "older_than_days":
        return f"{t}.added_at <= datetime('now', ?)", [f"-{_days(value)} days"]
    if field == "size_gb":
        try:
            gb = float(value)
        except (TypeError, ValueError):
            raise SmartFilterError(f"expected a size in GB, got {value!r}") from None
        if op == "gte":
            return f"{_size_sql(kind)} >= ?", [gb * 1024 ** 3]
        if op == "lte":
            return f"{_size_sql(kind)} <= ?", [gb * 1024 ** 3]
        raise SmartFilterError(f"operator {op!r} is not valid for 'size_gb'")
    if field == "library":
        ids = [int(v) for v in (value if isinstance(value, (list, tuple)) else [value])
               if str(v).strip().lstrip("-").isdigit()]
        if not ids:
            raise SmartFilterError("'library' needs at least one library")
        marks = ", ".join("?" * len(ids))
        frag = (f"(COALESCE({t}.video_library_id, -1) IN ({marks}) OR EXISTS (SELECT 1 FROM video_title_memberships vm "
                f"WHERE vm.kind = '{kind}' AND vm.title_id = {t}.id AND vm.library_id IN ({marks})))")
        if op == "in":
            return frag, ids + ids
        if op == "not_in":
            return f"NOT {frag}", ids + ids
        raise SmartFilterError(f"operator {op!r} is not valid for 'library'")
    if field == "requested":
        kinds = "('movie')" if kind == "movie" else "('show', 'episode')"
        frag = (f"EXISTS (SELECT 1 FROM video_requests r WHERE r.tmdb_id = {t}.tmdb_id "
                f"AND r.kind IN {kinds} AND r.status IN ('pending', 'approved'))")
        if op != "is":
            raise SmartFilterError(f"operator {op!r} is not valid for 'requested'")
        want = value in (True, "1", "true", "True", "yes")
        return (frag if want else f"NOT {frag}"), []
    return None


_EXTRA_SCHEMA = [
    {"field": "last_watched", "label": "Last watched", "type": "days",
     "ops": ["not_in_last_days", "in_last_days", "never"]},
    {"field": "size_gb", "label": "Size (GB)", "type": "number", "ops": ["gte", "lte"]},
    {"field": "library", "label": "Library", "type": "library", "ops": ["in", "not_in"]},
    {"field": "requested", "label": "Requested", "type": "bool", "ops": ["is"]},
]


def field_schema(db, kind: str) -> List[Dict[str, Any]]:
    """what a rule can test, for the rule builder: the smart collection
    fields (with 'older than N days' on Date added) and the cleanup ones"""
    from core.video.collections.smart_filter import field_schema as smart_schema
    out = []
    for f in smart_schema(kind):
        if f["field"] == "added":
            f = dict(f, ops=list(f["ops"]) + ["older_than_days"])
        out.append(f)
    libs = []
    try:
        from core.video.libraries import list_libraries
        libs = [{"value": x["id"], "label": x["name"]} for x in list_libraries(db, kind)]
    except Exception:   # noqa: BLE001
        libs = []
    for f in _EXTRA_SCHEMA:
        out.append(dict(f, options=libs) if f["field"] == "library" else dict(f))
    return sorted(out, key=lambda x: x["label"].lower())


def compile_rule(definition: Dict[str, Any], kind: str) -> Tuple[str, list]:
    """(where, params) over ``movies`` / ``shows`` for a rule's conditions"""
    from core.video.collections import smart_filter as sf
    if kind not in KINDS:
        raise sf.SmartFilterError(f"kind must be 'movie' or 'show', got {kind!r}")
    rules = (definition or {}).get("rules") or []
    if not rules:
        raise sf.SmartFilterError("the rule has no conditions")
    match = str((definition or {}).get("match", "all")).lower()
    joiner = " OR " if match in ("any", "or") else " AND "
    frags, params = [], []
    for r in rules:
        built = _extra_rule(r, kind)
        frag, ps = built if built is not None else sf._build_rule(r, kind)
        frags.append(frag)
        params.extend(ps)
    return "(" + joiner.join(frags) + ")", params


# ── rules ────────────────────────────────────────────────────────────────────

def _rule_row(r) -> Dict[str, Any]:
    try:
        definition = json.loads(r["definition"] or "{}")
    except (TypeError, ValueError):
        definition = {}
    return {"id": r["id"], "name": r["name"], "kind": r["kind"], "definition": definition,
            "grace_days": int(r["grace_days"] or DEFAULT_GRACE_DAYS), "action": r["action"],
            "enabled": bool(r["enabled"])}


def list_rules(db) -> List[Dict[str, Any]]:
    conn = db._get_connection()
    try:
        return [_rule_row(r) for r in conn.execute(
            "SELECT * FROM video_leaving_rules ORDER BY id").fetchall()]
    finally:
        conn.close()


def get_rule(db, rule_id: Any) -> Optional[Dict[str, Any]]:
    try:
        rid = int(rule_id)
    except (TypeError, ValueError):
        return None
    conn = db._get_connection()
    try:
        r = conn.execute("SELECT * FROM video_leaving_rules WHERE id = ?", (rid,)).fetchone()
    finally:
        conn.close()
    return _rule_row(r) if r else None


def normalize_rule(body: Dict[str, Any]) -> Dict[str, Any]:
    """a rule as given, checked: raises ValueError with a sentence to show"""
    from core.video.collections.smart_filter import SmartFilterError
    body = body if isinstance(body, dict) else {}
    name = " ".join(str(body.get("name") or "").split())[:80]
    if not name:
        raise ValueError("Give the rule a name.")
    kind = str(body.get("kind") or "movie")
    if kind not in KINDS:
        raise ValueError("A rule is for movies or for shows.")
    action = str(body.get("action") or "recycle")
    if action not in ACTIONS:
        raise ValueError("Pick what happens at the end: recycle bin, unmonitor or off the wishlist.")
    try:
        grace = int(body.get("grace_days", DEFAULT_GRACE_DAYS))
    except (TypeError, ValueError):
        raise ValueError("The grace period is a number of days.") from None
    if not 1 <= grace <= MAX_GRACE_DAYS:
        raise ValueError("The grace period is 1 to %d days." % MAX_GRACE_DAYS)
    definition = body.get("definition") if isinstance(body.get("definition"), dict) else {}
    definition = {"match": "any" if str(definition.get("match")) in ("any", "or") else "all",
                  "rules": [r for r in (definition.get("rules") or []) if isinstance(r, dict)][:20]}
    try:
        compile_rule(definition, kind)
    except SmartFilterError as e:
        raise ValueError("That condition doesn't work: %s" % e) from None
    return {"name": name, "kind": kind, "definition": definition, "grace_days": grace,
            "action": action, "enabled": bool(body.get("enabled", False))}


def save_rule(db, body: Dict[str, Any], rule_id: Any = None, *, now: Optional[float] = None) -> Dict[str, Any]:
    r = normalize_rule(body)
    conn = db._get_connection()
    try:
        if rule_id is None:
            cur = conn.execute(
                "INSERT INTO video_leaving_rules (name, kind, definition, grace_days, action, enabled) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (r["name"], r["kind"], json.dumps(r["definition"]), r["grace_days"], r["action"],
                 1 if r["enabled"] else 0))
            rid = cur.lastrowid
        else:
            rid = int(rule_id)
            cur = conn.execute(
                "UPDATE video_leaving_rules SET name=?, kind=?, definition=?, grace_days=?, action=?, "
                "enabled=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (r["name"], r["kind"], json.dumps(r["definition"]), r["grace_days"], r["action"],
                 1 if r["enabled"] else 0, rid))
            if not cur.rowcount:
                raise LookupError("No such rule")
            # its titles on the list follow a new grace period and action. a
            # longer one moves the date out; a shorter one never brings a date
            # people were told closer than MIN_NOTICE_DAYS from now
            at = time.time() if now is None else float(now)
            # a rule turned destructive (it used to unfollow or unwish, now it
            # deletes): what was announced was the milder action, so its titles
            # get a fresh full grace period from now, announced again
            escalated = [x[0] for x in conn.execute(
                "SELECT id FROM video_leaving_soon WHERE rule_id = ? AND status = 'pending' AND action != ?",
                (rid, r["action"])).fetchall()] if r["action"] == "recycle" else []
            new_at = "scheduled_at + ? * 86400"
            # (an empty NOT IN list would be NOT IN (NULL): never true)
            skip = (" AND id NOT IN (%s)" % ",".join("?" * len(escalated))) if escalated else ""
            conn.execute(
                "UPDATE video_leaving_soon SET action = ?, leaves_at = CASE "
                "WHEN %s >= leaves_at THEN %s "
                "ELSE MAX(%s, MIN(leaves_at, ?)) END "
                "WHERE rule_id = ? AND status = 'pending'%s" % (new_at, new_at, new_at, skip),
                (r["action"], r["grace_days"], r["grace_days"], r["grace_days"],
                 at + MIN_NOTICE_DAYS * 86400, rid, *escalated))
            if escalated:
                conn.execute(
                    "UPDATE video_leaving_soon SET action = ?, leaves_at = ? WHERE id IN (%s)"
                    % ",".join("?" * len(escalated)),
                    (r["action"], at + max(r["grace_days"], MIN_NOTICE_DAYS) * 86400, *escalated))
        conn.commit()
    finally:
        conn.close()
    return get_rule(db, rid) or {}


def delete_rule(db, rule_id: Any) -> bool:
    """the rule goes; its titles still waiting come off the list"""
    rid = int(rule_id)
    conn = db._get_connection()
    try:
        conn.execute("UPDATE video_leaving_soon SET status='rescued', reason=?, done_at=? "
                     "WHERE rule_id=? AND status='pending'", ("its rule was deleted", time.time(), rid))
        cur = conn.execute("DELETE FROM video_leaving_rules WHERE id=?", (rid,))
        conn.commit()
        return bool(cur.rowcount)
    finally:
        conn.close()


# ── gates and rescue ─────────────────────────────────────────────────────────

def _stamp_epoch(stamp: Any, *, utc: bool = False) -> Optional[float]:
    """a stored stamp as epoch seconds. watch stamps are local, the way the
    Watched Cleanup reads them; CURRENT_TIMESTAMP columns (requests) are UTC"""
    if not stamp:
        return None
    raw = str(stamp)[:19].replace("T", " ")
    for text, fmt in ((raw, "%Y-%m-%d %H:%M:%S"), (raw[:10], "%Y-%m-%d")):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=timezone.utc).timestamp() if utc else parsed.timestamp()
    return None


def _requester_watched(conn, kind: str, item_id: int, profile_id: Any) -> Optional[float]:
    """when the person who asked for it last watched it, from their own
    watch state (the owner's, profile 1, is the server's own columns too)"""
    try:
        pid = int(profile_id)
    except (TypeError, ValueError):
        return None
    if kind == "movie":
        own = conn.execute("SELECT MAX(last_viewed_at) FROM video_watch_state WHERE profile_id = ? "
                           "AND kind = 'movie' AND item_id = ?", (pid, item_id)).fetchone()[0]
        server = conn.execute("SELECT last_viewed_at FROM movies WHERE id = ?", (item_id,)).fetchone()
    else:
        own = conn.execute("SELECT MAX(ws.last_viewed_at) FROM video_watch_state ws JOIN episodes e "
                           "ON e.id = ws.item_id WHERE ws.profile_id = ? AND ws.kind = 'episode' "
                           "AND e.show_id = ?", (pid, item_id)).fetchone()[0]
        server = conn.execute("SELECT MAX(last_viewed_at) FROM episodes WHERE show_id = ?", (item_id,)).fetchone()
    stamps = [_stamp_epoch(own)]
    if pid == 1 and server:
        stamps.append(_stamp_epoch(server[0]))
    stamps = [s for s in stamps if s is not None]
    return max(stamps) if stamps else None


def _title_facts(conn, kind: str, item_id: int) -> Optional[Dict[str, Any]]:
    """what the gates and the rescue read about one title, or None when it
    is no longer in the library"""
    t = _TABLE[kind]
    row = conn.execute(f"SELECT id, tmdb_id, title, year, COALESCE(hands_off, 0) AS hands_off "
                       f"FROM {t} WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return None
    lw = conn.execute(f"SELECT {_last_watched_sql(kind)} FROM {t} WHERE {t}.id = ?",
                      (item_id,)).fetchone()[0]
    if kind == "movie":
        partway = conn.execute(
            "SELECT (COALESCE(m.view_offset_ms, 0) > 0) OR EXISTS (SELECT 1 FROM video_watch_state ws "
            "WHERE ws.kind = 'movie' AND ws.item_id = m.id AND ws.view_offset_ms > 0) "
            "FROM movies m WHERE m.id = ?", (item_id,)).fetchone()[0]
    else:
        partway = conn.execute(
            "SELECT EXISTS (SELECT 1 FROM episodes e WHERE e.show_id = ? AND COALESCE(e.view_offset_ms, 0) > 0) "
            "OR EXISTS (SELECT 1 FROM video_watch_state ws JOIN episodes e ON e.id = ws.item_id "
            "WHERE ws.kind = 'episode' AND e.show_id = ? AND ws.view_offset_ms > 0)",
            (item_id, item_id)).fetchone()[0]
    tmdb = row["tmdb_id"]
    keep = bool(tmdb) and conn.execute(
        "SELECT 1 FROM video_shelf_life_keep WHERE kind = ? AND tmdb_id = ?", (kind, tmdb)).fetchone() is not None
    rkinds = ("movie",) if kind == "movie" else ("show", "episode")
    reqs = [dict(r) for r in conn.execute(
        "SELECT profile_id, requester_name, status, created_at, available_at FROM video_requests WHERE tmdb_id = ? "
        "AND kind IN (%s) AND status IN ('pending', 'approved')" % ",".join("?" * len(rkinds)),
        (tmdb, *rkinds)).fetchall()] if tmdb else []
    for r in reqs:
        r["requester_watched"] = _requester_watched(conn, kind, item_id, r.get("profile_id"))
    return {"id": row["id"], "tmdb_id": tmdb, "title": row["title"] or "", "year": row["year"],
            "locked": bool(row["hands_off"]), "keep": keep, "partway": bool(partway),
            "last_watched": _stamp_epoch(lw), "requests": reqs}


def _open_request(facts: Dict[str, Any]) -> bool:
    """an approved request not yet marked arrived: the requests side keeps
    its wish filed (keep_monitored), so a title taken now would be grabbed
    straight back"""
    return any(r.get("status") == "approved" and not r.get("available_at") for r in facts["requests"])


def _gate(facts: Dict[str, Any]) -> Optional[str]:
    """why a title is never picked, or None"""
    if facts["locked"]:
        return "locked"
    if facts["keep"]:
        return "marked Keep"
    if facts["partway"]:
        return "someone is part-way through it"
    if _open_request(facts):
        return "someone's request for it is still open"
    for r in facts["requests"]:
        # the person who asked hasn't watched it since asking (their own
        # watch state, not anyone's)
        asked = _stamp_epoch(r.get("created_at"), utc=True)
        seen = r.get("requester_watched")
        if asked and (seen is None or seen < asked):
            return "requested and not watched yet by %s" % (r.get("requester_name") or "whoever asked")
    return None


def _matches(conn, rule: Dict[str, Any], item_id: int) -> bool:
    kind = rule["kind"]
    where, params = compile_rule(rule["definition"], kind)
    t = _TABLE[kind]
    return conn.execute(f"SELECT 1 FROM {t} WHERE {t}.id = ? AND {where}",
                        [item_id, *params]).fetchone() is not None


def _rescue(conn, row: Dict[str, Any], rule: Optional[Dict[str, Any]]) -> Optional[str]:
    """why a title on the list comes off it now, or None"""
    facts = _title_facts(conn, row["kind"], int(row["item_id"]))
    if facts is None:
        return "no longer in the library"
    # rows are kept by the title's id, and an id can be handed to another
    # title after this one left: never act on a different title
    if row.get("tmdb_id") is not None or facts["tmdb_id"] is not None:
        if row.get("tmdb_id") != facts["tmdb_id"]:
            return "no longer the same title"
    elif str(row.get("title") or "").casefold() != str(facts["title"] or "").casefold():
        return "no longer the same title"
    if rule is None:
        return "its rule was deleted"
    if not rule["enabled"]:
        return "its rule was switched off"
    since = float(row["scheduled_at"])
    if facts["last_watched"] is not None and facts["last_watched"] > since:
        return "watched on %s" % datetime.fromtimestamp(facts["last_watched"]).strftime("%b %d").replace(" 0", " ")
    if facts["partway"]:
        return "someone started it"
    if _open_request(facts):
        return "someone's request for it is still open"
    for r in facts["requests"]:
        asked = _stamp_epoch(r.get("created_at"), utc=True)
        if asked is None or asked > since:
            who = r.get("requester_name") or "someone"
            return "requested by %s" % who
    if facts["locked"]:
        return "locked"
    if facts["keep"]:
        return "marked Keep"
    try:
        if not _matches(conn, rule, int(row["item_id"])):
            return "no longer matches the rule"
    except Exception:   # noqa: BLE001 - a rule that won't compile now: let the title go
        return "its rule no longer works"
    return None


# ── candidates ───────────────────────────────────────────────────────────────

def _owned_sql(kind: str) -> str:
    if kind == "movie":
        return "movies.has_file = 1"
    return "EXISTS (SELECT 1 FROM episodes e WHERE e.show_id = shows.id AND e.has_file = 1)"


def _candidates(conn, rule: Dict[str, Any], now: float) -> List[Dict[str, Any]]:
    """the titles this rule would put on the list now (reads only)"""
    kind = rule["kind"]
    t = _TABLE[kind]
    where, params = compile_rule(rule["definition"], kind)
    rows = conn.execute(
        f"SELECT {t}.id FROM {t} WHERE {_owned_sql(kind)} AND {where} ORDER BY {t}.id", params).fetchall()
    cooldown = now - RESCUE_COOLDOWN_DAYS * 86400
    out = []
    for (item_id,) in rows:
        held = conn.execute(
            "SELECT 1 FROM video_leaving_soon WHERE kind = ? AND item_id = ? AND ("
            "status IN ('pending', 'acting') OR (status = 'done' AND rule_id = ?) OR "
            "(status IN ('rescued', 'undone', 'failed') AND COALESCE(done_at, scheduled_at) > ?))",
            (kind, item_id, rule["id"], cooldown)).fetchone()
        if held:
            continue
        facts = _title_facts(conn, kind, int(item_id))
        if facts is None or _gate(facts):
            continue
        out.append(facts)
    return out


def _row(r) -> Dict[str, Any]:
    d = dict(r)
    try:
        d["result"] = json.loads(d.get("result") or "null")
    except (TypeError, ValueError):
        d["result"] = None
    return d


def pending_rows(db) -> List[Dict[str, Any]]:
    """what's on the list, soonest first (one query)"""
    conn = db._get_connection()
    try:
        return [_row(x) for x in conn.execute(
            "SELECT * FROM video_leaving_soon WHERE status = 'pending' ORDER BY leaves_at").fetchall()]
    except Exception:   # noqa: BLE001 - a database from before #2503
        return []
    finally:
        conn.close()


# ── the dry run ──────────────────────────────────────────────────────────────

def preview(db, *, rule: Optional[Dict[str, Any]] = None, now: Optional[float] = None) -> Dict[str, Any]:
    """the dry run: no writes. ``rule`` (a body, saved or not) or every
    switched-on rule. what would be put on the list now and when it would
    leave, what's on it and when, and what's due"""
    now = time.time() if now is None else float(now)
    rules = [dict(normalize_rule(rule), id=rule.get("id") or 0)] if rule is not None else \
        [r for r in list_rules(db) if r["enabled"]]
    conn = db._get_connection()
    try:
        new = []
        for r in rules:
            for f in _candidates(conn, r, now):
                new.append({"rule_id": r["id"], "rule": r["name"], "kind": r["kind"], "item_id": f["id"],
                            "title": f["title"], "year": f["year"], "action": r["action"],
                            "leaves_at": now + r["grace_days"] * 86400})
    finally:
        conn.close()
    pending = pending_rows(db)
    return {"enabled": is_enabled(db), "now": now, "new": new, "pending": pending,
            "due": [p for p in pending if p["leaves_at"] <= now]}


# ── the loop ─────────────────────────────────────────────────────────────────

# one pass at a time in this process: Run now and the 6-hourly job can't
# both act on the same due title (a row is also claimed before it's acted on)
_RUN_LOCK = threading.Lock()
ACTING_STALE_SECONDS = 6 * 3600
# a shorter grace period never brings an announced date closer than this
MIN_NOTICE_DAYS = 3


def _write(db, statements: List[Tuple[str, tuple]]) -> None:
    """a short write transaction: the scan's reads never hold the write lock"""
    if not statements:
        return
    conn = db._get_connection()
    try:
        for sql, args in statements:
            conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _claim(db, row_id: int, now: float) -> bool:
    """take a due row for acting; False when another pass already has it"""
    conn = db._get_connection()
    try:
        cur = conn.execute("UPDATE video_leaving_soon SET status='acting', done_at=? "
                           "WHERE id=? AND status='pending'", (now, row_id))
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


def _playing(db) -> Optional[set]:
    """{(kind, id)} playing or paused on any server right now, empty with no
    server, None when a server can't be asked"""
    try:
        from core.video.repair.shelf_life import _playing_now
        return _playing_now(db)
    except Exception:   # noqa: BLE001 - can't tell: act on nothing this pass
        logger.debug("leaving soon: activity unreadable", exc_info=True)
        return None


def run(db, *, now: Optional[float] = None, act: Optional[Callable] = None,
        sync: Optional[Callable] = None, playing: Optional[Callable] = None) -> Dict[str, Any]:
    """one pass: rescue, put new titles on the list, act on the due ones.
    nothing while the feature is off; {"busy": True} while another pass runs"""
    out: Dict[str, Any] = {"added": 0, "rescued": 0, "done": 0, "failed": 0}
    if not is_enabled(db):
        # an Undo made before it was switched off still finishes
        try:
            _apply_held(db)
        except Exception:   # noqa: BLE001
            logger.debug("leaving soon: held restore failed", exc_info=True)
        return out
    if not _RUN_LOCK.acquire(blocking=False):
        return {**out, "busy": True}
    try:
        return _run(db, out, time.time() if now is None else float(now), act or act_on, sync,
                    playing or _playing)
    finally:
        _RUN_LOCK.release()


def _run(db, out, now, act, sync, playing) -> Dict[str, Any]:
    rules = {r["id"]: r for r in list_rules(db)}
    # 0. a pass that died mid-action
    _write(db, [("UPDATE video_leaving_soon SET status='failed', reason=? WHERE status='acting' "
                 "AND COALESCE(done_at, 0) < ?", ("interrupted while leaving; check it", now - ACTING_STALE_SECONDS))])
    # 1. rescue: read, then one short write
    conn = db._get_connection()
    try:
        rescues = []
        for row in [dict(x) for x in conn.execute(
                "SELECT * FROM video_leaving_soon WHERE status = 'pending'").fetchall()]:
            why = _rescue(conn, row, rules.get(row["rule_id"]))
            if why:
                rescues.append((row, why))
    finally:
        conn.close()
    _write(db, [("UPDATE video_leaving_soon SET status='rescued', reason=?, done_at=? "
                 "WHERE id=? AND status='pending'", (why, now, row["id"])) for row, why in rescues])
    for row, why in rescues:
        out["rescued"] += 1
        logger.info("leaving soon: %s comes off the list (%s)", row["title"], why)
    # 2. new titles: read every rule's picks, then one short write
    conn = db._get_connection()
    try:
        picks = []
        for r in rules.values():
            if not r["enabled"]:
                continue
            try:
                picks += [(r, f) for f in _candidates(conn, r, now)]
            except Exception:   # noqa: BLE001 - one broken rule never stops the others
                logger.warning("leaving soon: rule %s didn't run", r["name"], exc_info=True)
    finally:
        conn.close()
    _write(db, [("INSERT OR IGNORE INTO video_leaving_soon (rule_id, kind, item_id, tmdb_id, title, year, "
                 "scheduled_at, leaves_at, action, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')",
                 (r["id"], r["kind"], f["id"], f["tmdb_id"], f["title"], f["year"], now,
                  now + r["grace_days"] * 86400, r["action"])) for r, f in picks])
    for r, f in picks:
        out["added"] += 1
        logger.info("leaving soon: %s leaves in %d days (%s)", f["title"], r["grace_days"], r["name"])
    # 3. the due ones: checked again, nobody playing it right now, claimed, acted on
    _apply_held(db)
    due = [p for p in pending_rows(db) if p["leaves_at"] <= now]
    for row in due:
        conn = db._get_connection()
        try:
            why = _rescue(conn, row, rules.get(row["rule_id"]))
        finally:
            conn.close()
        if why:
            _finish(db, row["id"], "rescued", why, None, now, only_from=("pending",))
            out["rescued"] += 1
            continue
        # who's watching, asked right before this title's action, not once a pass
        live = playing(db)
        if live is None:
            # can't ask the server who's watching: it waits for the next pass
            logger.info("leaving soon: %s waits, the media server can't say who's watching", row["title"])
            continue
        if (row["kind"], int(row["item_id"])) in live:
            _finish(db, row["id"], "rescued", "someone is watching it right now", None, now,
                    only_from=("pending",))
            out["rescued"] += 1
            continue
        if not _claim(db, row["id"], now):
            continue
        so_far: Dict[str, Any] = {}

        def _progress(partial, rid=row["id"], box=so_far):
            box.clear()
            box.update(partial)
            _note_progress(db, rid, partial)
        try:
            res = act(db, {**row, "_rule": rules.get(row["rule_id"]), "_progress": _progress})
        except Exception as e:   # noqa: BLE001 - one title never stops the rest
            logger.exception("leaving soon: %s failed", row["title"])
            res = {"success": False, "error": str(e) or "it didn't work"}
        if not res.get("success") and so_far:
            # what it managed before it stopped stays, so Undo can still reach it
            res = {**so_far, **res, "trash_entries": res.get("trash_entries") or so_far.get("trash_entries") or []}
        if res.get("success"):
            _finish(db, row["id"], "done", None, res, now)
            out["done"] += 1
            logger.info("leaving soon: %s (%s) done", row["title"], row["action"])
        else:
            _finish(db, row["id"], "failed", res.get("error") or "it didn't work", res, now)
            out["failed"] += 1
    if out["added"] or out["rescued"] or out["done"]:
        try:
            (sync or _sync_collections)(db)
        except Exception:   # noqa: BLE001 - the collection catches up next pass
            logger.debug("leaving soon collection sync failed", exc_info=True)
    return out


def _note_progress(db, row_id: int, partial: Dict[str, Any]) -> None:
    """what an action has done so far (its recycle bin entries, what it
    cleared), written while it runs: a pass that dies part way still leaves
    enough for Undo"""
    try:
        _write(db, [("UPDATE video_leaving_soon SET result=? WHERE id=? AND status='acting'",
                     (json.dumps(partial), row_id))])
    except Exception:   # noqa: BLE001 - bookkeeping never stops the action
        logger.debug("leaving soon: progress note failed", exc_info=True)


def _finish(db, row_id: int, status: str, reason: Optional[str], result: Any, now: float,
            only_from: Tuple[str, ...] = ("acting",)) -> None:
    conn = db._get_connection()
    try:
        conn.execute("UPDATE video_leaving_soon SET status=?, reason=?, result=?, done_at=? WHERE id=? "
                     "AND status IN (%s)" % ",".join("?" * len(only_from)),
                     (status, reason, json.dumps(result) if result is not None else None, now, row_id,
                      *only_from))
        conn.commit()
    finally:
        conn.close()


# ── the actions ──────────────────────────────────────────────────────────────

def _rule_libraries(rule: Optional[Dict[str, Any]]) -> Optional[set]:
    """the libraries a rule is limited to (a Library "is one of" condition
    that every match needs), or None: every library"""
    if not rule:
        return None
    d = rule.get("definition") or {}
    any_match = str(d.get("match", "all")) in ("any", "or")
    found = None
    for c in d.get("rules") or []:
        if c.get("field") == "library" and c.get("op") == "in":
            vals = c.get("value") if isinstance(c.get("value"), (list, tuple)) else [c.get("value")]
            ids = {int(v) for v in vals if str(v).strip().lstrip("-").isdigit()}
            # every condition (match all): the libraries in all of them; any
            # condition: the libraries any of them names
            found = ids if found is None else ((found | ids) if any_match else (found & ids))
    return found


def act_on(db, row: Dict[str, Any]) -> Dict[str, Any]:
    kind, item_id = row["kind"], int(row["item_id"])
    if row["action"] == "recycle":
        rule = row.get("_rule") or {}
        any_match = str((rule.get("definition") or {}).get("match", "all")) in ("any", "or")
        return _recycle(db, kind, item_id, _rule_libraries(rule), progress=row.get("_progress"),
                        loose=any_match)
    if row["action"] == "unmonitor":
        snap = _follow_snapshot(db, kind, item_id, row.get("tmdb_id"))
        if not db.set_monitored(kind, item_id, False):
            return {"success": False, "error": "it's no longer in the library"}
        if kind == "show":
            # a show followed by default (still airing) needs a mute for each
            # profile, and its episodes stop being hunted too
            if row.get("tmdb_id"):
                for pid in snap["profiles"]:
                    db.remove_from_watchlist("show", int(row["tmdb_id"]), profile_id=pid)
            if snap["episodes"]:
                db.set_episodes_monitored(item_id, snap["episodes"], False)
        return {"success": True, "action": "unmonitored", "follows": snap}
    if row["action"] == "unwish":
        tmdb = row.get("tmdb_id")
        if not tmdb:
            return {"success": False, "error": "it has no TMDB id to find its wishes by"}
        from core.video import delete_title
        cancelled = 0
        for dl in db.title_active_downloads(kind, tmdb, [item_id]):
            try:
                delete_title._default_cancel(db, dl)
                cancelled += 1
            except Exception:   # noqa: BLE001
                logger.debug("leaving soon: cancel failed", exc_info=True)
        removed = db.remove_from_wishlist(kind, tmdb_id=int(tmdb), profile_id=None)
        # a followed show stays followed: Stop following is its own action
        return {"success": True, "action": "unwished", "wishlist_removed": removed,
                "downloads_cancelled": cancelled}
    return {"success": False, "error": "unknown action"}


def _profile_ids(db) -> List[int]:
    """every profile: the household's (as Delete Title lists them), and any
    the video side has rows for"""
    from core.video.delete_title import _all_profile_ids
    conn = db._get_connection()
    try:
        ids = {1} | set(_all_profile_ids())
        for table in ("video_watchlist", "video_wishlist", "video_watch_state"):
            try:
                ids |= {int(r[0]) for r in conn.execute(
                    "SELECT DISTINCT profile_id FROM %s WHERE profile_id IS NOT NULL" % table).fetchall()}
            except Exception:   # noqa: BLE001
                continue
        return sorted(ids)
    finally:
        conn.close()


def _follow_snapshot(db, kind: str, item_id: int, tmdb_id: Any) -> Dict[str, Any]:
    """a show's follow rows and its monitored episodes, before Stop following
    changes them, so Undo puts back exactly that"""
    out: Dict[str, Any] = {"watchlist": [], "episodes": [], "profiles": []}
    if kind != "show":
        return out
    conn = db._get_connection()
    try:
        if tmdb_id:
            out["watchlist"] = [dict(r) for r in conn.execute(
                "SELECT * FROM video_watchlist WHERE kind = 'show' AND tmdb_id = ?", (int(tmdb_id),)).fetchall()]
        out["episodes"] = [int(r[0]) for r in conn.execute(
            "SELECT id FROM episodes WHERE show_id = ? AND COALESCE(monitored, 1) = 1", (int(item_id),)).fetchall()]
    finally:
        conn.close()
    out["profiles"] = _profile_ids(db)
    return out


def _restore_follows(db, kind: str, item_id: int, tmdb_id: Any, snap: Dict[str, Any]) -> None:
    db.set_monitored(kind, item_id, True)
    if kind != "show" or not snap:
        return
    if tmdb_id:
        conn = db._get_connection()
        try:
            # the mutes Stop following wrote go; the rows that were there come back
            conn.execute("DELETE FROM video_watchlist WHERE kind = 'show' AND tmdb_id = ?", (int(tmdb_id),))
            conn.commit()
        finally:
            conn.close()
        _restore_snapshot(db, {"video_watchlist": snap.get("watchlist") or []})
    if snap.get("episodes"):
        db.set_episodes_monitored(item_id, snap["episodes"], True)


def _snapshot(db, kind: str, tmdb_id: Any) -> Dict[str, List[Dict[str, Any]]]:
    """the follows and wishes Delete Title clears, kept so Undo can put them back"""
    if not tmdb_id:
        return {}
    conn = db._get_connection()
    try:
        wkinds = ("movie",) if kind == "movie" else ("episode", "show")
        out = {"video_wishlist": [dict(r) for r in conn.execute(
            "SELECT * FROM video_wishlist WHERE tmdb_id = ? AND kind IN (%s)" % ",".join("?" * len(wkinds)),
            (int(tmdb_id), *wkinds)).fetchall()]}
        try:
            out["video_watchlist"] = [dict(r) for r in conn.execute(
                "SELECT * FROM video_watchlist WHERE tmdb_id = ? AND kind = ?", (int(tmdb_id), kind)).fetchall()]
        except Exception:   # noqa: BLE001 - no follows table shape here
            out["video_watchlist"] = []
        try:
            out["video_title_copies"] = [dict(r) for r in conn.execute(
                "SELECT * FROM video_title_copies WHERE tmdb_id = ? AND kind = ?", (int(tmdb_id), kind)).fetchall()]
        except Exception:   # noqa: BLE001
            out["video_title_copies"] = []
        return out
    finally:
        conn.close()


def _restore_snapshot(db, snap: Dict[str, Any]) -> int:
    n = 0
    conn = db._get_connection()
    try:
        for table in ("video_watchlist", "video_wishlist", "video_title_copies"):
            for r in (snap or {}).get(table) or []:
                cols = [c for c in r if c != "id"]
                try:
                    cur = conn.execute("INSERT OR IGNORE INTO %s (%s) VALUES (%s)" % (
                        table, ", ".join(cols), ", ".join("?" * len(cols))), [r[c] for c in cols])
                    n += cur.rowcount
                except Exception:   # noqa: BLE001 - one row that won't go back never stops the rest
                    logger.debug("leaving soon undo: a %s row didn't go back", table, exc_info=True)
        conn.commit()
    finally:
        conn.close()
    return n


def _library_wishes(db, kind: str, tmdb_id: Any, libs: set) -> List[Dict[str, Any]]:
    """the wish rows that hunt the title in these libraries: a second copy's
    own row, or the main wish filed there. left behind, the wishlist would
    grab the version that just left straight back"""
    if not tmdb_id or not libs:
        return []
    wkinds = ("movie",) if kind == "movie" else ("episode", "show")
    marks = ",".join("?" * len(libs))
    conn = db._get_connection()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM video_wishlist WHERE tmdb_id = ? AND kind IN (%s) AND "
            "(video_library_id IN (%s) OR (video_library_id IS NULL AND filed_library_id IN (%s)))"
            % (",".join("?" * len(wkinds)), marks, marks),
            (int(tmdb_id), *wkinds, *libs, *libs)).fetchall()]
    finally:
        conn.close()


def _recycle(db, kind: str, item_id: int, rule_libs: Optional[set] = None, *,
             progress: Optional[Callable] = None, loose: bool = False) -> Dict[str, Any]:
    """into the recycle bin, never a permanent delete: with the bin off, or
    a file with nowhere to be recycled to, nothing is touched.

    the whole title (Delete Title), unless the rule is limited to libraries
    and the title also has files in another one: then only its files in the
    rule's libraries go, file by file, and the other version stays (a rule
    on Movies never takes the Movies 4K file). the wish rows hunting it in
    those libraries go with them, and Undo brings both back.

    ``loose``: a match-any rule, where the title may have matched on
    something other than its library; with none of its files in the rule's
    libraries the whole title goes, as any other match would"""
    from core.video import delete_title, file_ops, organization, recycle
    settings = organization.load(db)
    if not settings.get("recycle_deletes", True):
        return {"success": False, "error": "the recycle bin is off, so nothing was deleted "
                                           "(Settings > Library > Folders, video)"}
    if rule_libs is not None:
        from core.video.libraries import attribute_title, file_libraries
        # read where its files sit now: a file never attributed would be
        # left out, and the title would fall through to a whole-title delete
        attribute_title(db, kind, item_id)
        rows = db.library_title_files(kind, item_id)
        lib_of = file_libraries(db, rows)
        # a file in no library folder counts as somewhere else: it's kept
        title_libs = {lib_of.get(int(r["file_id"])) for r in rows}
        mine = [r for r in rows if lib_of.get(int(r["file_id"])) in rule_libs]
        if title_libs - rule_libs and (mine or not loose):
            if not mine:
                return {"success": False, "error": "none of its files are in the rule's library"}
            from core.video import file_history
            tmdb = _title_tmdb(db, kind, item_id)
            wishes = _library_wishes(db, kind, tmdb, rule_libs)
            res: Dict[str, Any] = {"success": True, "action": "recycled_files", "trash_entries": [],
                                   "file_rows": {}, "restore": {"video_wishlist": wishes}, "tmdb_id": tmdb}
            errors = []
            for r in mine:
                snap = file_history.snapshot_file(db, r["file_id"])
                got = file_ops.delete_to_recycle(db, r["file_id"])
                if got.get("success") and got.get("trash_path"):
                    res["trash_entries"].append(got["trash_path"])
                    if snap:
                        res["file_rows"][got["trash_path"]] = snap
                    if progress:
                        progress(res)
                elif not got.get("success"):
                    errors.append(got.get("error") or "couldn't move it")
            if errors and not res["trash_entries"]:
                return {"success": False, "error": errors[0]}
            if wishes:
                _write(db, [("DELETE FROM video_wishlist WHERE id = ?", (w["id"],)) for w in wishes])
            if kind == "show":
                # an episode whose every file went isn't hunted again
                gone = {int(r["item_id"]) for r in mine}
                kept = {int(r["item_id"]) for r in rows if r not in mine}
                emptied = sorted(gone - kept)
                if emptied:
                    conn = db._get_connection()
                    try:
                        was_on = [int(x[0]) for x in conn.execute(
                            "SELECT id FROM episodes WHERE id IN (%s) AND COALESCE(monitored, 1) = 1"
                            % ",".join("?" * len(emptied)), emptied).fetchall()]
                    finally:
                        conn.close()
                    if was_on:
                        db.set_episodes_monitored(item_id, was_on, False)
                        res["episodes_unmonitored"] = was_on
            res["files_recycled"] = len(res["trash_entries"])
            if errors:
                res["success"] = False
                res["error"] = "only some of its files went: %s" % errors[0]
            return res
    plan = delete_title.plan(db, kind, item_id)
    if not plan:
        return {"success": False, "error": "it's no longer in the library"}
    if plan.get("blocked"):
        return {"success": False, "error": plan["blocked"]}
    for p in [f["path"] for f in plan.get("folders", [])] + [f["path"] for f in plan.get("loose_files", [])]:
        if not recycle.trash_dir_for(p, settings, db):
            return {"success": False, "error": "%s sits outside your library folders, so there's no "
                                               "recycle bin for it. nothing was deleted" % p}
    snap = _snapshot(db, kind, plan.get("tmdb_id"))
    if progress:
        # what Undo needs is written before anything goes
        progress({"restore": snap, "tmdb_id": plan.get("tmdb_id"), "trash_entries": []})
    # a request is never declined because a title left on a schedule
    res = dict(delete_title.run(db, kind, item_id, typed_title=plan["title"], resolved_by=1,
                                deny_requests=False))
    res.setdefault("tmdb_id", plan.get("tmdb_id"))
    res["restore"] = snap
    return res


def _title_tmdb(db, kind: str, item_id: int) -> Optional[int]:
    conn = db._get_connection()
    try:
        r = conn.execute("SELECT tmdb_id FROM %s WHERE id = ?" % _TABLE[kind], (int(item_id),)).fetchone()
        return int(r[0]) if r and r[0] else None
    finally:
        conn.close()


def _owned_again(db, kind: str, tmdb_id: Any) -> bool:
    if not tmdb_id:
        return False
    conn = db._get_connection()
    try:
        return conn.execute("SELECT 1 FROM %s WHERE tmdb_id = ? AND %s LIMIT 1"
                            % (_TABLE[kind], _owned_sql(kind)), (int(tmdb_id),)).fetchone() is not None
    finally:
        conn.close()


def _apply_held(db) -> int:
    """follows and wishes an Undo held back until the title was read in again:
    put back now that it's owned. before that, a wish for a title the library
    doesn't know yet would send the wishlist to download it again"""
    conn = db._get_connection()
    try:
        rows = [_row(r) for r in conn.execute(
            "SELECT * FROM video_leaving_soon WHERE status = 'undone' AND result LIKE '%\"held\"%'").fetchall()]
    finally:
        conn.close()
    done = 0
    for row in rows:
        result = row.get("result") or {}
        held = result.get("held")
        if not held or not _owned_again(db, row["kind"], row.get("tmdb_id")):
            continue
        _restore_snapshot(db, held)
        result.pop("held", None)
        _write(db, [("UPDATE video_leaving_soon SET result=? WHERE id=?", (json.dumps(result), row["id"]))])
        done += 1
    return done


def undo(db, row_id: Any) -> Dict[str, Any]:
    """put a title back: its bin entries where they were (the next scan
    reads it in), the follows and wishes the removal cleared, or follow it
    again. it's marked Keep so no rule takes it again. a removal that
    stopped part-way can be undone too"""
    try:
        rid = int(row_id)
    except (TypeError, ValueError):
        return {"success": False, "error": "No such entry."}
    conn = db._get_connection()
    try:
        r = conn.execute("SELECT * FROM video_leaving_soon WHERE id = ?", (rid,)).fetchone()
    finally:
        conn.close()
    row = _row(r) if r else None
    result0 = (row or {}).get("result") or {}
    entries = result0.get("trash_entries") or []
    snap0 = result0.get("restore") or {}
    if not row or not (row["status"] == "done" or (row["status"] == "failed" and (entries or any(snap0.values())))):
        return {"success": False, "error": "Only a title that left can be put back."}
    if row["action"] == "recycle":
        import os

        from core.video import organization, recycle
        settings = organization.load(db)
        if not entries:
            if row["status"] == "failed" and any(snap0.values()):
                # nothing went to the bin, but its follows and wishes were
                # cleared: those go back, and it's no longer ignored
                _restore_snapshot(db, snap0)
                if row.get("tmdb_id"):
                    db.remove_ignored(row["kind"], row["tmdb_id"])
                keep(db, row["kind"], row.get("tmdb_id"))
                _finish(db, rid, "undone", "put back", result0, time.time(), only_from=("failed",))
                return {"success": True, "message": "Its follows and wishes are back. Marked Keep."}
            return {"success": False, "error": "Nothing of it is in the recycle bin to put back."}
        from core.video import file_history
        result = dict(row.get("result") or {})
        file_rows = result.get("file_rows") or {}
        restored, reowned, errors = 0, 0, []
        for path in entries:
            got = recycle.restore_entry(os.path.dirname(path), os.path.basename(path), settings, db)
            if got.get("success"):
                restored += 1
                # a file that left on its own goes straight back into the library
                if file_rows.get(path) and file_history._restore_row(db, file_rows[path]):
                    reowned += 1
            else:
                errors.append(got.get("error") or "couldn't put it back")
        if not restored:
            keep_days = settings.get("recycle_keep_days", 7)
            return {"success": False, "error": "%s (the recycle bin keeps things %s days)" % (errors[0], keep_days)}
        snap = result.get("restore") or {}
        if row.get("tmdb_id"):
            db.remove_ignored(row["kind"], row["tmdb_id"])
        if result.get("episodes_unmonitored"):
            db.set_episodes_monitored(int(row["item_id"]), result["episodes_unmonitored"], True)
        if reowned and reowned == restored:
            # its files are in the library again, so its wishes can go back now
            _restore_snapshot(db, snap)
            msg = "Put back." if not errors else "Put back, except: %s." % errors[0]
        else:
            # held until the next scan reads it in: a wish for a title the
            # library doesn't know yet would download it all over again
            result["held"] = snap
            msg = "Put back." if not errors else "Put back, except: %s." % errors[0]
            msg += " It's in the library again after the next scan, and its follows and wishes come back then."
        row["result"] = result
    elif row["action"] == "unmonitor":
        _restore_follows(db, row["kind"], int(row["item_id"]), row.get("tmdb_id"),
                         (row.get("result") or {}).get("follows") or {})
        msg = "Followed again."
    else:
        return {"success": False, "error": "Wishes that were removed can't be put back; add it again."}
    keep(db, row["kind"], row.get("tmdb_id"))
    _finish(db, rid, "undone", "put back", row.get("result"), time.time(), only_from=("done", "failed"))
    return {"success": True, "message": msg + " Marked Keep, so no rule takes it again."}


def keep(db, kind: str, tmdb_id: Any, by: Any = None) -> bool:
    """exclude a title forever (Shelf Life's Keep, the same mark): it comes
    off the list now and no rule picks it again"""
    if not tmdb_id:
        return False
    conn = db._get_connection()
    try:
        conn.execute("INSERT OR IGNORE INTO video_shelf_life_keep (kind, tmdb_id, set_by) VALUES (?, ?, ?)",
                     (kind, int(tmdb_id), by))
        conn.execute("UPDATE video_leaving_soon SET status='rescued', reason='marked Keep', done_at=? "
                     "WHERE kind=? AND tmdb_id=? AND status='pending'", (time.time(), kind, int(tmdb_id)))
        conn.commit()
        return True
    finally:
        conn.close()


# ── what pages read ──────────────────────────────────────────────────────────

def for_title(db, kind: str, item_id: Any) -> Optional[Dict[str, Any]]:
    """the title's place on the list, for its page: {leaves_at, action,
    rule} or None"""
    try:
        iid = int(item_id)
    except (TypeError, ValueError):
        return None
    conn = db._get_connection()
    try:
        r = conn.execute(
            "SELECT s.leaves_at, s.action, s.id, r.name AS rule FROM video_leaving_soon s "
            "LEFT JOIN video_leaving_rules r ON r.id = s.rule_id "
            "WHERE s.kind = ? AND s.item_id = ? AND s.status = 'pending'", (kind, iid)).fetchone()
    except Exception:   # noqa: BLE001 - a database from before #2503
        return None
    finally:
        conn.close()
    return dict(r) if r else None


def history(db, limit: int = 50) -> List[Dict[str, Any]]:
    conn = db._get_connection()
    try:
        return [_row(x) for x in conn.execute(
            "SELECT * FROM video_leaving_soon WHERE status NOT IN ('pending', 'acting') "
            "ORDER BY COALESCE(done_at, 0) DESC LIMIT ?", (int(limit),)).fetchall()]
    finally:
        conn.close()


def pending_tmdb_ids(db, kind: str) -> List[int]:
    return [int(p["tmdb_id"]) for p in pending_rows(db) if p["kind"] == kind and p.get("tmdb_id")]


# ── the Leaving Soon collection on the media server ─────────────────────────

def _collection_key(kind: str) -> str:
    return "leaving_soon_collection_%s" % kind


def ensure_collections(db, on: bool) -> None:
    """a "Leaving Soon (SoulSync)" collection per kind (collection kind
    'leaving'; the collection sync pushes it like any other). its own name,
    so a server collection someone else made called "Leaving Soon" is never
    taken over. switched off: ours comes off the server (by the sync ledger,
    never by name) and the definition is switched off"""
    for kind in KINDS:
        did = db.get_setting(_collection_key(kind))
        if did and str(did).isdigit():
            if not on:
                _remove_server_collection(db, int(did))
            db.update_collection_definition(int(did), enabled=bool(on))
            continue
        if not on:
            continue
        new = db.create_collection_definition(
            COLLECTION_NAME, kind="leaving", media_type=kind, definition={},
            summary="Leaving the server soon. Watch it before it goes.", sort_order="release",
            enabled=True)
        if new:
            db.set_setting(_collection_key(kind), str(new))


def _remove_server_collection(db, did: int) -> bool:
    try:
        prev = db.get_collection_sync(did)
        if not prev or not prev.get("server_id"):
            return False
        from core.video.collections.sync import get_collection_source
        source = get_collection_source()
        if source is None or getattr(source, "server_name", None) != prev.get("server_source"):
            return False
        if (source.delete_collection(str(prev["server_id"])) or {}).get("ok"):
            db.delete_collection_sync(did)
            return True
    except Exception:   # noqa: BLE001 - the server catches up next time
        logger.debug("leaving soon: couldn't take the collection off the server", exc_info=True)
    return False


def _sync_collections(db) -> None:
    from core.video.collections.sync import sync_one_now
    for kind in KINDS:
        did = db.get_setting(_collection_key(kind))
        if did and str(did).isdigit():
            try:
                sync_one_now(db, int(did))
            except Exception:   # noqa: BLE001
                logger.debug("leaving soon collection %s sync failed", kind, exc_info=True)


def sync_soon(db) -> None:
    """the collection follows a Keep or a deleted rule without waiting for
    the next pass (in the background: it talks to the media server)"""
    if not is_enabled(db):
        return
    threading.Thread(target=_sync_collections, args=(db,), daemon=True, name="leaving-soon-sync").start()


__all__ = ["ENABLED_KEY", "ACTIONS", "KINDS", "is_enabled", "set_enabled", "field_schema", "compile_rule",
           "list_rules", "get_rule", "save_rule", "delete_rule", "normalize_rule", "preview", "run",
           "act_on", "undo", "keep", "for_title", "history", "pending_tmdb_ids", "pending_rows",
           "ensure_collections", "sync_soon"]
