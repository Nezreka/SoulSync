"""ReadMeABook's audiobook requests, filled by soulsync (#2592).

a poller reads the requests made in ReadMeABook and files each one the way a
person asking in soulsync would be: on the audiobook wishlist for a profile
that gets books right away, as a request for an admin for one that asks first,
nothing for one that can't get books. after that soulsync's own search,
download and import take over, and ReadMeABook's media server scan sees the
book land and marks the request available. soulsync never writes to
ReadMeABook (approving there would start its own download).

- off until switched on
- who asked (#2602, #2604): an admin's mapping of that ReadMeABook user (kept
  by ReadMeABook's own user id, which never changes), then the plex account,
  then a profile of exactly that name when only one has it. never a guess
- someone who can't be matched: held until an admin maps them (the default),
  or, when the admin chose it, filed as the profile they picked, with that
  profile's permissions. a held request is filed once its asker is mapped
- every request handled is remembered by its ReadMeABook id, so a restart or
  the next poll never files it twice; a book already in the library is just
  noted
- only requests still waiting are taken (pending, waiting for approval, a
  search or a release, failed). one ReadMeABook is downloading or has done is
  left to it. searching ones only when the admin says ReadMeABook stopped
  getting books, and only once they've sat untouched a while (#2605)
- the same rule answers the settings card's preview, so the test says how many
  requests soulsync would take, not ReadMeABook's own count (#2606)
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("readmeabook.sync")

TAKE_STATUSES = frozenset({"pending", "awaiting_approval", "awaiting_search", "awaiting_release",
                           "failed", "warn"})
SEARCHING = "searching"
MIN_INTERVAL = 30
DEFAULT_STALE_DAYS = 7
UNMATCHED_HOLD = "hold"
UNMATCHED_PROFILE = "profile"
HELD = "held"
# a wishlist row made within this long of the request being handled is the
# one the request made (rows from before made_row was kept)
_SAME_MOMENT_S = 120

_DDL = ("CREATE TABLE IF NOT EXISTS readmeabook_requests ("
        "request_id TEXT PRIMARY KEY, asin TEXT, profile_id INTEGER, outcome TEXT NOT NULL, "
        "detail TEXT, title TEXT, handled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
_USERS_DDL = ("CREATE TABLE IF NOT EXISTS readmeabook_users ("
              "instance TEXT NOT NULL, rmab_user_id TEXT NOT NULL, name TEXT, "
              "profile_id INTEGER, seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
              "PRIMARY KEY (instance, rmab_user_id))")
# added after #2592 shipped: who asked, and whether filing it made the row
_ADDED_COLUMNS = (("rmab_user_id", "TEXT"), ("rmab_user_name", "TEXT"), ("made_row", "INTEGER"))

# what the settings card shows: the last poll and what came of it
status: Dict[str, Any] = {"last_poll": None, "error": None, "taken": 0, "last_counts": {}}


def settings(config) -> Dict[str, Any]:
    def get(key, default=None):
        try:
            return config.get("readmeabook." + key, default)
        except Exception:  # noqa: BLE001
            return default

    def whole(key, default, low):
        try:
            return max(low, int(get(key, default) or default))
        except (TypeError, ValueError):
            return default

    try:
        profile_id = int(get("profile_id", 0) or 0)
    except (TypeError, ValueError):
        profile_id = 0
    unmatched = str(get("unmatched", UNMATCHED_HOLD) or UNMATCHED_HOLD).strip().lower()
    if unmatched not in (UNMATCHED_HOLD, UNMATCHED_PROFILE):
        unmatched = UNMATCHED_HOLD
    return {"enabled": bool(get("enabled", False)), "url": str(get("url", "") or ""),
            "token": str(get("api_token", "") or ""),
            "interval": whole("interval_seconds", 60, MIN_INTERVAL),
            "profile_id": profile_id, "unmatched": unmatched,
            "take_searching": bool(get("take_searching", False)),
            "stale_days": whole("searching_stale_days", DEFAULT_STALE_DAYS, 1)}


def instance_of(cfg: Dict[str, Any]) -> str:
    """which ReadMeABook a user id belongs to: its root url"""
    from core.readmeabook.client import base_url
    return base_url(cfg.get("url") or "").lower()


# ------------------------------------------------------------------ tables

def ensure_tables(conn) -> None:
    conn.execute(_DDL)
    conn.execute(_USERS_DDL)
    have = {r[1] for r in conn.execute("PRAGMA table_info(readmeabook_requests)").fetchall()}
    for col, kind in _ADDED_COLUMNS:
        if col not in have:
            conn.execute(f"ALTER TABLE readmeabook_requests ADD COLUMN {col} {kind}")
    conn.commit()


def _row(conn, request_id: str):
    return conn.execute("SELECT * FROM readmeabook_requests WHERE request_id = ?",
                        (request_id,)).fetchone()


def _seen(conn, request_id: str) -> bool:
    """handled for good. a held request isn't: it's filed once its asker is mapped"""
    row = _row(conn, request_id)
    return row is not None and row["outcome"] != HELD


def _remember(conn, request_id: str, asin: str, profile_id: Optional[int], outcome: str,
              detail: str = "", title: str = "", user: Optional[Dict[str, str]] = None,
              made_row: Optional[bool] = None) -> None:
    user = user or {}
    conn.execute("INSERT OR REPLACE INTO readmeabook_requests "
                 "(request_id, asin, profile_id, outcome, detail, title, rmab_user_id, rmab_user_name, made_row) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (request_id, asin, profile_id, outcome, detail, title, user.get("id") or None,
                  user.get("username") or None, None if made_row is None else int(bool(made_row))))
    conn.commit()


def _legacy_ids(conn) -> set:
    """requests handled before the asker was kept (#2633)"""
    return {r[0] for r in conn.execute(
        "SELECT request_id FROM readmeabook_requests WHERE rmab_user_id IS NULL").fetchall()}


def _backfill_asker(conn, legacy: set, rid: str, user: Dict[str, str]) -> None:
    """stamp who asked on an older row, so its asker's counts and the move
    button see it. only fills a blank, never changes one"""
    if rid not in legacy or not user.get("id"):
        return
    conn.execute("UPDATE readmeabook_requests SET rmab_user_id = ?, rmab_user_name = COALESCE(rmab_user_name, ?) "
                 "WHERE request_id = ? AND rmab_user_id IS NULL",
                 (user["id"], user.get("username") or None, rid))
    conn.commit()
    legacy.discard(rid)


def _note_user(conn, instance: str, user: Dict[str, str]) -> None:
    """remember a ReadMeABook user the card can map, by their own id"""
    uid = user.get("id") or ""
    if not uid:
        return
    conn.execute("INSERT INTO readmeabook_users (instance, rmab_user_id, name) VALUES (?, ?, ?) "
                 "ON CONFLICT(instance, rmab_user_id) DO UPDATE SET name = excluded.name, "
                 "seen_at = CURRENT_TIMESTAMP", (instance, uid, user.get("username") or ""))
    conn.commit()


# --------------------------------------------------------------- who asked

def _usable(prof: Optional[Dict[str, Any]]) -> bool:
    return bool(prof) and not prof.get("disabled") and not prof.get("is_guest")


def _mapped(conn, db, instance: str, uid: str) -> Optional[int]:
    if not uid:
        return None
    row = conn.execute("SELECT profile_id FROM readmeabook_users WHERE instance = ? AND rmab_user_id = ?",
                       (instance, uid)).fetchone()
    if not row or not row["profile_id"]:
        return None
    try:
        prof = db.get_profile(int(row["profile_id"]))
    except Exception:  # noqa: BLE001
        prof = None
    return int(row["profile_id"]) if _usable(prof) else None


def resolve(db, user: Dict[str, str], conn=None, instance: str = "") -> Tuple[Optional[int], str]:
    """(profile id, how) for ReadMeABook's asker, or (None, "unmatched"):
    an admin's mapping, the plex account, then a profile of exactly that name
    when it's the only one. a disabled or guest profile never matches"""
    if conn is not None:
        pid = _mapped(conn, db, instance, user.get("id") or "")
        if pid:
            return pid, "mapped"
    if user.get("plex_id"):
        try:
            prof = db.get_profile_by_plex_account(user["plex_id"])
            if _usable(prof):
                return int(prof["id"]), "plex"
        except Exception:  # noqa: BLE001 - no plex link: the next way
            logger.debug("plex account lookup failed", exc_info=True)
    name = (user.get("username") or "").strip().lower()
    if name:
        try:
            same = [p for p in db.get_all_profiles() or []
                    if str(p.get("name") or "").strip().lower() == name and _usable(p)]
        except Exception:  # noqa: BLE001
            logger.debug("profile name lookup failed", exc_info=True)
            same = []
        if len(same) == 1:
            return int(same[0]["id"]), "name"
    return None, "unmatched"


def match_profile(db, user: Dict[str, str], fallback: int) -> int:
    """resolve(), with the given profile for someone unmatched"""
    pid, _how = resolve(db, user)
    return pid if pid else int(fallback)


# ------------------------------------------------------------- eligibility

def _age_days(req: Dict[str, Any], now: float) -> Optional[float]:
    raw = str(req.get("updatedAt") or req.get("createdAt") or "").strip()
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (now - when.timestamp()) / 86400.0)


def eligible(req: Dict[str, Any], cfg: Dict[str, Any], now: Optional[float] = None) -> Tuple[bool, str]:
    """(take it?, why not). the poller and the preview both ask this"""
    st = str(req.get("status") or "").lower()
    if st in TAKE_STATUSES:
        return True, ""
    if st == SEARCHING:
        if not cfg.get("take_searching"):
            return False, "searching"
        age = _age_days(req, time.time() if now is None else now)
        if age is None or age < cfg.get("stale_days", DEFAULT_STALE_DAYS):
            return False, "searching_recent"
        return True, ""
    return False, st or "unknown"


# ------------------------------------------------------------------- poll

def poll_once(db, config, *, remote=None, audiobook_db=None, book_lookup: Optional[Callable] = None,
              mode_of: Optional[Callable] = None, file_request: Optional[Callable] = None,
              search_soon: Optional[Callable] = None,
              withdraw: Optional[Callable] = None) -> Dict[str, Any]:
    """read ReadMeABook once and file what's new. the keyword arguments are
    seams for tests. returns {"taken": [...], "held": int, "skipped": int, "error": str|None}"""
    from core.readmeabook.client import ReadMeABook, ReadMeABookError, request_book, request_user
    cfg = settings(config)
    out: Dict[str, Any] = {"taken": [], "held": 0, "skipped": 0, "error": None}
    if not cfg["enabled"]:
        return out
    if cfg["unmatched"] == UNMATCHED_PROFILE and not cfg["profile_id"]:
        out["error"] = "Pick the profile unmatched ReadMeABook requests are filed under first."
        status.update(error=out["error"], last_poll=time.time())
        return out
    remote = remote or ReadMeABook(cfg["url"], cfg["token"])
    if audiobook_db is None:
        from core.audiobook_database import get_audiobook_db
        audiobook_db = get_audiobook_db()
        if search_soon is None:
            from core.requests.book_search import search_approved
            search_soon = search_approved
    if mode_of is None:
        from core.permissions import owner_mode
        mode_of = lambda pid: owner_mode(pid, "books.get", db=db)  # noqa: E731
    if file_request is None:
        from core.requests.media import file_book_request
        file_request = lambda pid, book: file_book_request(pid, book, "exact", db=db,  # noqa: E731
                                                          source="readmeabook")
    if book_lookup is None:
        book_lookup = _audible_book
    instance = instance_of(cfg)
    now = time.time()

    conn = db._get_connection()
    try:
        ensure_tables(conn)
        legacy = _legacy_ids(conn)
        for req in remote.requests():
            rid = str(req.get("id") or "").strip()
            if rid in legacy:
                _backfill_asker(conn, legacy, rid, request_user(req))
            if rid and str(req.get("status") or "").lower() == CANCELLED:
                undone = _follow_cancel(db, conn, rid, audiobook_db, withdraw)
                if undone:
                    out.setdefault("cancelled", []).append({"request_id": rid, "result": undone})
            if not rid or _seen(conn, rid):
                out["skipped"] += 1
                continue
            take, _why = eligible(req, cfg, now)
            if not take:
                out["skipped"] += 1          # readmeabook has it in hand, or it's done
                continue
            user = request_user(req)
            _note_user(conn, instance, user)
            book = request_book(req)
            asin = book["asin"]
            if not asin:
                _remember(conn, rid, "", None, "no_asin", "the request has no Audible ASIN", book["title"], user)
                continue
            pid, how = resolve(db, user, conn, instance)
            if pid is None:
                if cfg["unmatched"] == UNMATCHED_PROFILE:
                    pid, how = cfg["profile_id"], "fallback"
                else:
                    # nobody gets someone else's permissions by default (#2602)
                    if _row(conn, rid) is None:
                        logger.info("ReadMeABook request %s (%s) held: %s isn't mapped to a profile",
                                    rid, book["title"], user.get("username") or "the asker")
                    _remember(conn, rid, asin, None, HELD,
                              "waiting for its asker to be mapped to a profile", book["title"], user)
                    out["held"] += 1
                    continue
            if audiobook_db.is_owned(asin):
                _remember(conn, rid, asin, pid, "owned", "already in the library", book["title"], user)
                continue
            full = book_lookup(asin) or {}
            book = {**book, **{k: v for k, v in full.items() if v}}
            if not book.get("title"):
                book["title"] = asin
            outcome, made = _file(pid, book, mode_of, audiobook_db, file_request, search_soon)
            _remember(conn, rid, asin, pid, outcome,
                      "" if outcome != "refused" else "that profile can't get audiobooks", book["title"],
                      user, made)
            out["taken"].append({"request_id": rid, "asin": asin, "profile_id": pid, "outcome": outcome,
                                 "matched_by": how})
            logger.info("ReadMeABook request %s (%s) %s for profile %s (%s)", rid, book["title"], outcome,
                        pid, how)
    except ReadMeABookError as e:
        out["error"] = str(e)
    finally:
        conn.close()
    status.update(last_poll=time.time(), error=out["error"],
                  taken=status.get("taken", 0) + len(out["taken"]))
    return out


CANCELLED = "cancelled"


def _withdraw_pending(db, profile_id: int, asin: str) -> bool:
    """take back the waiting book request soulsync filed, as its asker would.
    one an admin already answered is theirs now and stays"""
    for r in db.list_media_requests(profile_id=int(profile_id), status="pending", kind="audiobook") or []:
        if str(r.get("item_key") or "") == asin:
            return bool(db.delete_media_request(r["id"]))
    return False


def _follow_cancel(db, conn, rid: str, audiobook_db, withdraw: Optional[Callable] = None) -> str:
    """a request cancelled in ReadMeABook is taken back here too (#2648), only
    as far as nothing has started: a request still waiting for an admin is
    withdrawn, a wishlist row filing it made comes off while it's still only
    wanted. a book being downloaded, one another profile wanted itself, or a
    request an admin already answered is left be. once per request.
    returns what was done, or "" when nothing was there to undo"""
    row = _row(conn, rid)
    if row is None or row["outcome"] not in ("wishlisted", "requested"):
        return ""
    asin, pid = row["asin"] or "", row["profile_id"]
    result = "left"
    try:
        if row["outcome"] == "requested" and pid:
            if (withdraw or (lambda p, a: _withdraw_pending(db, p, a)))(int(pid), asin):
                result = "withdrawn"
        elif row["outcome"] == "wishlisted" and pid and _row_was_ours(audiobook_db, row):
            if _wish_status(audiobook_db, asin, pid) in ("wanted", "failed"):
                audiobook_db.remove_from_wishlist(asin, int(pid))
                result = "unwished"
    except Exception:  # noqa: BLE001 - tried again on the next poll
        logger.debug("following ReadMeABook cancel of %s failed", rid, exc_info=True)
        return ""
    conn.execute("UPDATE readmeabook_requests SET outcome = ?, detail = ? WHERE request_id = ?",
                 (CANCELLED, {"withdrawn": "cancelled in ReadMeABook, the request here was withdrawn",
                              "unwished": "cancelled in ReadMeABook, taken off the wishlist"}.get(
                     result, "cancelled in ReadMeABook, already under way here so it carries on"), rid))
    conn.commit()
    logger.info("ReadMeABook request %s was cancelled there: %s", rid, result)
    return result


def _file(pid: int, book: Dict[str, Any], mode_of, audiobook_db, file_request,
          search_soon: Optional[Callable] = None) -> Tuple[str, Optional[bool]]:
    """(outcome, whether a wishlist row was made) under that profile's own rules"""
    mode = mode_of(pid)
    if mode == "download":
        made = bool(audiobook_db.add_to_wishlist(book, profile_id=pid))
        if made and search_soon is not None:
            search_soon(book.get("asin"), pid)      # not at the next wishlist pass (#2641)
        return "wishlisted", made
    if mode == "ask":
        rid_local, why = file_request(pid, book)
        return ("requested" if rid_local or why == "already" else "failed"), None
    return "refused", None


def _audible_book(asin: str) -> Dict[str, Any]:
    """the full book from audible (cover, series, runtime), or {}"""
    try:
        from core.audiobook_client import get_audiobook_client
        item = get_audiobook_client().get_book(asin)
        return item.to_dict() if item else {}
    except Exception:  # noqa: BLE001 - readmeabook's own fields are enough
        logger.debug("audible lookup for %s failed", asin, exc_info=True)
        return {}


# ----------------------------------------------------------------- preview

def preview(db, config, *, remote=None, audiobook_db=None) -> Dict[str, Any]:
    """what soulsync would take, read only (#2606): every request read with the
    poller's own rule, nothing filed. the users it names are remembered so the
    card can map them. {ok, error, total, eligible, handled, held, owned,
    unmatched, by_status, excluded}"""
    from core.readmeabook.client import ReadMeABook, ReadMeABookError, request_book, request_user
    cfg = settings(config)
    out: Dict[str, Any] = {"ok": False, "error": None, "total": 0, "eligible": 0, "handled": 0,
                           "held": 0, "owned": 0, "unmatched": 0, "by_status": {}, "excluded": {}}
    remote = remote or ReadMeABook(cfg["url"], cfg["token"])
    if audiobook_db is None:
        try:
            from core.audiobook_database import get_audiobook_db
            audiobook_db = get_audiobook_db()
        except Exception:  # noqa: BLE001 - the owned count is a nicety
            audiobook_db = None
    instance = instance_of(cfg)
    now = time.time()
    conn = db._get_connection()
    try:
        ensure_tables(conn)
        legacy = _legacy_ids(conn)
        for req in remote.requests():
            out["total"] += 1
            st = str(req.get("status") or "").lower() or "unknown"
            out["by_status"][st] = out["by_status"].get(st, 0) + 1
            rid = str(req.get("id") or "").strip()
            user = request_user(req)
            _note_user(conn, instance, user)
            _backfill_asker(conn, legacy, rid, user)
            row = _row(conn, rid) if rid else None
            if row is not None and row["outcome"] != HELD:
                out["handled"] += 1
                continue
            take, why = eligible(req, cfg, now)
            if not take:
                out["excluded"][why] = out["excluded"].get(why, 0) + 1
                continue
            asin = request_book(req)["asin"]
            if asin and audiobook_db is not None:
                try:
                    if audiobook_db.is_owned(asin):
                        out["owned"] += 1
                        continue
                except Exception:  # noqa: BLE001 - counted as eligible then
                    logger.debug("owned check for %s failed", asin, exc_info=True)
            out["eligible"] += 1
            pid, _how = resolve(db, user, conn, instance)
            if pid is None:
                out["unmatched"] += 1
                if row is not None:
                    out["held"] += 1
        out["ok"] = True
    except ReadMeABookError as e:
        out["error"] = str(e)
    finally:
        conn.close()
    return out


def describe_preview(p: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """the settings card's words for a preview"""
    active = sum(p["by_status"].get(s, 0) for s in ("pending", "awaiting_approval", "awaiting_search",
                                                      "awaiting_release", "searching", "downloading",
                                                      "processing"))
    parts = [f"Connected. ReadMeABook has {p['total']} audiobook requests ({active} still open there)."]
    n = p["eligible"]
    take = f"SoulSync would take {n} request{'' if n == 1 else 's'}"
    if p["unmatched"]:
        if cfg.get("unmatched") == UNMATCHED_PROFILE:
            take += f", {p['unmatched']} of them filed as your chosen profile because their asker isn't matched"
        else:
            take += f", {p['unmatched']} of them held until you map their asker"
    parts.append(take + ".")
    extra = []
    if p["handled"]:
        extra.append(f"{p['handled']} already handled")
    if p["owned"]:
        extra.append(f"{p['owned']} already in the library")
    searching = p["excluded"].get("searching", 0) + p["excluded"].get("searching_recent", 0)
    if searching:
        extra.append(f"{searching} still searching in ReadMeABook, left to it")
    if extra:
        parts.append("Also: " + ", ".join(extra) + ".")
    return " ".join(parts)


# ------------------------------------------------------------------- users

def users(db, config) -> List[Dict[str, Any]]:
    """the ReadMeABook users seen, with who each one files as and how, and
    how many of their requests are held"""
    cfg = settings(config)
    instance = instance_of(cfg)
    conn = db._get_connection()
    try:
        ensure_tables(conn)
        held = {r["rmab_user_id"]: r["n"] for r in conn.execute(
            "SELECT rmab_user_id, COUNT(*) AS n FROM readmeabook_requests WHERE outcome = ? "
            "GROUP BY rmab_user_id", (HELD,)).fetchall()}
        filed = {r["rmab_user_id"]: r["n"] for r in conn.execute(
            "SELECT rmab_user_id, COUNT(*) AS n FROM readmeabook_requests WHERE outcome != ? "
            "GROUP BY rmab_user_id", (HELD,)).fetchall()}
        # filed under some other profile than the one they're mapped to now:
        # what "move earlier requests" would look at (#2633)
        movable: Dict[str, int] = {}
        for r in conn.execute(
                "SELECT q.rmab_user_id AS uid, COUNT(*) AS n FROM readmeabook_requests q "
                "JOIN readmeabook_users u ON u.instance = ? AND u.rmab_user_id = q.rmab_user_id "
                "WHERE u.profile_id IS NOT NULL AND q.outcome IN ('wishlisted', 'requested', 'refused') "
                "AND (q.profile_id IS NULL OR q.profile_id != u.profile_id) GROUP BY q.rmab_user_id",
                (instance,)).fetchall():
            movable[r["uid"]] = r["n"]
        unknown = conn.execute("SELECT COUNT(*) FROM readmeabook_requests WHERE rmab_user_id IS NULL "
                               "AND outcome IN ('wishlisted', 'requested', 'refused')").fetchone()[0]
        rows = conn.execute("SELECT rmab_user_id, name, profile_id FROM readmeabook_users "
                            "WHERE instance = ? ORDER BY LOWER(name)", (instance,)).fetchall()
        out = []
        for r in rows:
            user = {"id": r["rmab_user_id"], "plex_id": "", "username": r["name"] or ""}
            pid, how = resolve(db, user, conn, instance)
            out.append({"rmab_user_id": r["rmab_user_id"], "name": r["name"] or "",
                        "mapped_profile_id": r["profile_id"], "profile_id": pid, "matched_by": how,
                        "held": held.get(r["rmab_user_id"], 0), "filed": filed.get(r["rmab_user_id"], 0),
                        "movable": movable.get(r["rmab_user_id"], 0),
                        # older rows nobody knows the asker of yet: the move reads ReadMeABook for them
                        "unattributed": unknown})
        return out
    finally:
        conn.close()


class MappingError(ValueError):
    pass


def set_mapping(db, config, rmab_user_id: str, profile_id: Optional[int]) -> None:
    """map a ReadMeABook user to a profile, or (None) take the mapping off.
    only a real, enabled, non-guest profile; the user must have been seen"""
    cfg = settings(config)
    instance = instance_of(cfg)
    uid = str(rmab_user_id or "").strip()
    if profile_id:
        prof = db.get_profile(int(profile_id))
        if not prof:
            raise MappingError("That profile doesn't exist.")
        if prof.get("disabled"):
            raise MappingError("That profile is switched off.")
        if prof.get("is_guest"):
            raise MappingError("The Guest profile can't be mapped.")
    conn = db._get_connection()
    try:
        ensure_tables(conn)
        cur = conn.execute("UPDATE readmeabook_users SET profile_id = ? WHERE instance = ? AND rmab_user_id = ?",
                           (int(profile_id) if profile_id else None, instance, uid))
        conn.commit()
        if cur.rowcount == 0:
            raise MappingError("SoulSync hasn't seen that ReadMeABook user yet. Run the test first.")
    finally:
        conn.close()


# --------------------------------------------------------------- reconcile

def reconcile(db, config, rmab_user_id: str, *, apply: bool = False, audiobook_db=None,
              mode_of: Optional[Callable] = None, file_request: Optional[Callable] = None,
              remote=None) -> Dict[str, Any]:
    """the requests of one ReadMeABook user filed under another profile before
    they were mapped (#2604), moved to their profile under its own rules: on
    its wishlist if it gets books, as a request if it asks first, nothing if it
    can't. a wishlist row comes off the old profile only when filing the
    request made it (one that profile wanted itself stays). a book already in
    the library or downloading is left be. apply=False only says what would
    happen. {profile_id, moves: [...], error}"""
    from core.readmeabook.client import ReadMeABook, ReadMeABookError, request_user
    cfg = settings(config)
    instance = instance_of(cfg)
    uid = str(rmab_user_id or "").strip()
    out: Dict[str, Any] = {"profile_id": None, "moves": [], "error": None}
    if audiobook_db is None:
        from core.audiobook_database import get_audiobook_db
        audiobook_db = get_audiobook_db()
    if mode_of is None:
        from core.permissions import owner_mode
        mode_of = lambda pid: owner_mode(pid, "books.get", db=db)  # noqa: E731
    if file_request is None:
        from core.requests.media import file_book_request
        file_request = lambda pid, book: file_book_request(pid, book, "exact", db=db,  # noqa: E731
                                                          source="readmeabook")

    conn = db._get_connection()
    try:
        ensure_tables(conn)
        target = _mapped(conn, db, instance, uid)
        if not target:
            out["error"] = "Map this ReadMeABook user to a profile first."
            return out
        out["profile_id"] = target
        # rows filed before the asker was kept don't say who asked: read
        # ReadMeABook once for them
        theirs = {r["request_id"] for r in conn.execute(
            "SELECT request_id FROM readmeabook_requests WHERE rmab_user_id = ?", (uid,)).fetchall()}
        unknown = conn.execute("SELECT COUNT(*) FROM readmeabook_requests WHERE rmab_user_id IS NULL "
                               "AND outcome IN ('wishlisted', 'requested', 'refused')").fetchone()[0]
        if unknown:
            try:
                remote = remote or ReadMeABook(cfg["url"], cfg["token"])
                for req in remote.requests():
                    if request_user(req).get("id") == uid:
                        theirs.add(str(req.get("id") or "").strip())
            except ReadMeABookError as e:
                out["error"] = f"Couldn't read ReadMeABook to find older requests: {e}"
                return out
        rows = [r for r in (_row(conn, rid) for rid in sorted(theirs)) if r is not None]
        for r in rows:
            if r["outcome"] not in ("wishlisted", "requested", "refused") or r["profile_id"] == target:
                continue
            move = {"request_id": r["request_id"], "title": r["title"], "asin": r["asin"],
                    "from_profile_id": r["profile_id"], "outcome": None, "note": ""}
            asin = r["asin"] or ""
            if asin and audiobook_db.is_owned(asin):
                move["note"] = "already in the library"
                out["moves"].append(move)
                continue
            if r["outcome"] == "requested":
                move["note"] = "filed as a request for an admin under the other profile; decide it on the Requests page"
                out["moves"].append(move)
                continue
            ours = _row_was_ours(audiobook_db, r) if r["outcome"] == "wishlisted" else False
            old_status = _wish_status(audiobook_db, asin, r["profile_id"]) if r["outcome"] == "wishlisted" else None
            if old_status not in (None, "wanted", "failed"):
                move["note"] = "already being downloaded for the other profile"
                out["moves"].append(move)
                continue
            mode = mode_of(target)
            move["outcome"] = {"download": "wishlisted", "ask": "requested"}.get(mode, "refused")
            if r["outcome"] == "wishlisted" and not ours:
                move["note"] = "the other profile wanted it itself, so it stays on its wishlist too"
            if apply:
                if r["outcome"] == "wishlisted" and ours:
                    audiobook_db.remove_from_wishlist(asin, int(r["profile_id"]))
                book = _book_from_wishlist(audiobook_db, asin) or {"asin": asin, "title": r["title"] or asin}
                outcome, made = _file(target, book, mode_of, audiobook_db, file_request)
                move["outcome"] = outcome
                conn.execute("UPDATE readmeabook_requests SET profile_id = ?, outcome = ?, made_row = ?, "
                             "rmab_user_id = ?, detail = ? WHERE request_id = ?",
                             (target, outcome, None if made is None else int(made), uid,
                              "moved to its asker's profile", r["request_id"]))
                conn.commit()
                logger.info("ReadMeABook request %s moved from profile %s to %s (%s)", r["request_id"],
                            r["profile_id"], target, outcome)
            out["moves"].append(move)
        return out
    finally:
        conn.close()


def _wish_row(audiobook_db, asin: str, profile_id) -> Optional[Dict[str, Any]]:
    try:
        conn = audiobook_db._connect()
        row = conn.execute("SELECT * FROM audiobook_wishlist WHERE asin = ? AND profile_id = ?",
                           (asin, int(profile_id))).fetchone()
    except Exception:  # noqa: BLE001
        return None
    return dict(row) if row is not None and hasattr(row, "keys") else None


def _wish_status(audiobook_db, asin: str, profile_id) -> Optional[str]:
    row = _wish_row(audiobook_db, asin, profile_id)
    return str(row.get("status")) if row else None


def _row_was_ours(audiobook_db, r) -> bool:
    """did filing this request make the wishlist row (not the profile itself)"""
    if r["made_row"] is not None:
        return bool(r["made_row"])
    row = _wish_row(audiobook_db, r["asin"] or "", r["profile_id"])
    if not row:
        return False
    try:
        handled_at = datetime.strptime(str(r["handled_at"]), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return abs(float(row.get("added_at") or 0) - handled_at.timestamp()) <= _SAME_MOMENT_S
    except (TypeError, ValueError):
        return False


def _book_from_wishlist(audiobook_db, asin: str) -> Optional[Dict[str, Any]]:
    """the book as some profile's wishlist has it, to file again"""
    try:
        conn = audiobook_db._connect()
        row = conn.execute("SELECT * FROM audiobook_wishlist WHERE asin = ? LIMIT 1", (asin,)).fetchone()
    except Exception:  # noqa: BLE001
        return None
    if row is None or not hasattr(row, "keys"):
        return None
    import json
    d = dict(row)

    def names(raw):
        try:
            v = json.loads(raw or "[]")
            return [str(x) for x in v] if isinstance(v, list) else []
        except ValueError:
            return []
    series = [{"title": d.get("series_title"), "sequence": d.get("series_sequence")}] if d.get("series_title") else []
    return {"asin": asin, "title": d.get("title") or asin, "subtitle": d.get("subtitle") or "",
            "author_names": names(d.get("authors")), "narrator_names": names(d.get("narrators")),
            "series": series, "cover_url": d.get("cover_url") or "",
            "runtime_minutes": d.get("runtime_minutes") or 0, "release_date": d.get("release_date") or "",
            "language": d.get("language") or ""}


# ---------------------------------------------------------------- the card

def handled(db, limit: int = 50) -> list:
    """the requests handled, newest first, for the settings card"""
    conn = db._get_connection()
    try:
        ensure_tables(conn)
        return [dict(r) for r in conn.execute(
            "SELECT request_id, asin, profile_id, outcome, detail, title, handled_at, rmab_user_name "
            "FROM readmeabook_requests ORDER BY handled_at DESC LIMIT ?", (int(limit),)).fetchall()]
    finally:
        conn.close()


_started = False
_start_lock = threading.Lock()
_thread: Optional[threading.Thread] = None
_stop_event = threading.Event()


def start(db_provider: Callable, config) -> None:
    """the poller, once per process. it reads the settings every round, so
    switching it on or changing the interval needs no restart"""
    global _started, _thread, _stop_event
    from core import sides
    if sides.is_off("audiobooks"):   # its requests are audiobooks (#2783)
        return
    with _start_lock:
        if _started:
            return
        if _thread is not None and _thread.is_alive():
            return   # the last loop is still finishing its pass (review L1)
        _started = True
        stop_event = _stop_event = threading.Event()

    def loop():
        while not stop_event.is_set():
            cfg = settings(config)
            if stop_event.wait(cfg["interval"]):
                return
            if not settings(config)["enabled"]:
                continue
            try:
                poll_once(db_provider(), config)
            except Exception:  # noqa: BLE001 - one bad round never stops the poller
                logger.exception("ReadMeABook poll failed")

    _thread = threading.Thread(target=loop, name="readmeabook-poller", daemon=True)
    _thread.start()


def stop(timeout: float = 5.0) -> bool:
    """stop the poller (#2783: audiobooks went off). True when it's gone."""
    global _started, _thread
    with _start_lock:
        t = _thread
        _stop_event.set()
        _started = False
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(timeout)
    # a loop still finishing its pass stays the running one (review L1): a
    # quick off and on must not start a second loop beside it
    with _start_lock:
        if _thread is t and (t is None or not t.is_alive()):
            _thread = None
    return t is None or not t.is_alive()


def is_running() -> bool:
    t = _thread
    return bool(t is not None and t.is_alive())
