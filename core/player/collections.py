"""the collections an admin built in collection studio, as the player shows
them: each one's owned members (library ids), so a profile sees a shelf of
what's on disk. the player intersects these with its own catalog, so a
kids profile never sees a member its cap hides.

nothing here resolves on a request. home used to resolve every collection
inside a 12s budget, newest-edited first, so the same handful (the director
shelves edited last) were all that ever fit. now each collection's members are
saved in collection_members by the nightly sync and by a background refresh
here, and the read is one query.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("player.collections")

# a smart shelf follows the library (the signature catches titles landing),
# this catches metadata changes (a studio or genre filled in later)
LOCAL_MAX_AGE = timedelta(hours=6)
# a remote chart moves daily, and the nightly sync refreshes it too
REMOTE_MAX_AGE = timedelta(hours=24)
# a big import changes the library every few seconds: redo the smart shelves
# at most this often, not once per title
LIBRARY_GAP = timedelta(minutes=10)

# list sources that find their owned members in the library alone
_LOCAL_LIST_SOURCES = {"tmdb_collection", "franchise", "static"}
_CHART_SOURCES = {"tmdb_chart", "imdb_chart"}
_FRANCHISE_SOURCES = {"tmdb_collection", "franchise", "tmdb_union"}
_PEOPLE_FIELDS = {"actor", "director", "writer", "producer", "composer", "person"}

# home deals these out in turn so it's never a wall of one type. people go
# last: a director shelf is fine, twenty of them in a row isn't
GROUP_ORDER = ("franchise", "chart", "studio", "network", "theme", "list", "other", "people")

# a home row needs this many titles the profile can see, or it isn't drawn
# (a kids profile with one title of a trending chart gets no row of one)
HOME_ROW_MIN = 3


def _source(row: Dict[str, Any]) -> str:
    return str((row.get("definition") or {}).get("source") or "").lower()


def is_local(row: Dict[str, Any]) -> bool:
    """resolves from the library alone, no remote list to fetch"""
    return row.get("kind") != "list" or _source(row) in _LOCAL_LIST_SOURCES


def group_of(row: Dict[str, Any]) -> str:
    body = row.get("definition") or {}
    if row.get("kind") == "list":
        src = _source(row)
        if src in _CHART_SOURCES:
            return "chart"
        if src in _FRANCHISE_SOURCES:
            return "franchise"
        if src == "tmdb_keyword":
            return "theme"
        return "list"
    fields = {str(r.get("field") or "") for r in (body.get("rules") or []) if isinstance(r, dict)}
    if fields & _PEOPLE_FIELDS:
        return "people"
    if fields == {"studio"}:
        return "studio"
    if fields == {"network"}:
        return "network"
    if row.get("window_start") and row.get("window_end"):
        return "theme"
    return "other"


# ── home row and guide channel ───────────────────────────────────────────────
# each collection can have its own row on home (plex's promote to home) and
# its own live channel in the guide. an admin sets either one, or leaves it
# NULL and gets the default below. this is the only place the default lives:
# the web, the app and the editor all read what the api says.

# charts that are worth a home row on their own. the rest of the charts are long
# (top 250) or slow movers, they stay in the collections row
_HOME_CHARTS = {"trending_movies", "trending_shows"}
# the groups that make a good channel: a franchise or a studio plays well 24/7,
# a director or a network shelf is a mixed bag
_GUIDE_GROUPS = {"franchise", "studio"}


def is_seasonal(row: Dict[str, Any]) -> bool:
    return bool(row.get("window_start") and row.get("window_end"))


def _in_season(row: Dict[str, Any], today=None) -> bool:
    from core.video.collections.sync import in_season
    return is_seasonal(row) and in_season(row, today=today)


def _is_home_chart(row: Dict[str, Any]) -> bool:
    body = row.get("definition") or {}
    return (row.get("kind") == "list" and _source(row) == "tmdb_chart"
            and str(body.get("chart") or "") in _HOME_CHARTS)


def default_placement(row: Dict[str, Any], today=None) -> Dict[str, bool]:
    """what a collection gets when nobody chose. home: pinned, the trending
    charts and a seasonal one while it's in season. guide: pinned, franchises,
    studios and a seasonal one while it's in season. people, networks, themes,
    the other charts, lists and the rest get neither."""
    pinned = bool(row.get("pinned"))
    seasonal_now = _in_season(row, today)
    return {
        "home": pinned or seasonal_now or _is_home_chart(row),
        "guide": pinned or seasonal_now or group_of(row) in _GUIDE_GROUPS,
    }


def placement(row: Dict[str, Any], today=None) -> Dict[str, bool]:
    """the effective home and guide switches, and whether an admin set each"""
    default = default_placement(row, today)
    out: Dict[str, bool] = {}
    for key, col in (("home", "show_on_home"), ("guide", "show_in_guide")):
        chosen = row.get(col)
        out[key] = default[key] if chosen is None else bool(chosen)
        out[f"{key}_explicit"] = chosen is not None
        out[f"{key}_default"] = default[key]
    return out


# a row titled after the time ("this week") keeps it at the end:
# "Trending This Week" -> "Trending movies this week"
_TIME_TAILS = ("this week", "today", "this month", "this year", "right now")


def _with_kind(name: str, media_type: str) -> str:
    noun = "shows" if media_type == "show" else "movies"
    low = name.lower()
    if low.endswith(" " + noun):
        return name
    for tail in _TIME_TAILS:
        if low.endswith(" " + tail):
            head = name[: len(name) - len(tail)].rstrip()
            return f"{head} {noun} {tail}"
    return f"{name} {noun}"


def home_titles(cols: List[Dict[str, Any]]) -> Dict[int, str]:
    """each home row's title: the collection's name, and when two rows would
    share one, the kind goes in ("Trending movies this week", "Trending shows
    this week"). the collection's own name never changes."""
    seen: Dict[str, int] = {}
    for c in cols:
        key = " ".join(str(c.get("name") or "").split()).casefold()
        seen[key] = seen.get(key, 0) + 1
    out: Dict[int, str] = {}
    for c in cols:
        name = str(c.get("name") or "Untitled collection")
        key = " ".join(name.split()).casefold()
        out[int(c["id"])] = _with_kind(name, c.get("media_type") or "movie") if seen[key] > 1 else name
    return out


# ── members in the collection's own order ────────────────────────────────────

def order_owned(definition: Dict[str, Any], owned: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """the resolved members in the order the collection asks for, same as the
    server gets: a custom order, a chart's rank, or release, title, rating or
    newest added. a home row shows the posters in it"""
    from core.video.collections.sync import _ranked_default
    items = list(owned or [])
    so = (definition or {}).get("sort_order")
    if so == "custom":
        order = ((definition or {}).get("definition") or {}).get("order") or []
        pos: Dict[int, int] = {}
        for i, t in enumerate(order):
            try:
                pos.setdefault(int(t), i)
            except (TypeError, ValueError):
                continue
        tail = len(pos)
        return sorted(items, key=lambda m: pos.get(int(m["tmdb_id"]), tail)
                      if m.get("tmdb_id") is not None else tail)
    if _ranked_default(definition):
        return items   # the resolver already has a chart in rank order
    if so == "alpha":
        return sorted(items, key=lambda m: str(m.get("title") or "").casefold())
    if so == "rating":
        return sorted(items, key=lambda m: -(float(m.get("rating") or 0)))
    if so == "added":
        return sorted(items, key=lambda m: str(m.get("added_at") or ""), reverse=True)
    # release, oldest first, the way plex sorts a collection by release
    return sorted(items, key=lambda m: (not m.get("release_date"), str(m.get("release_date") or ""),
                                        str(m.get("title") or "").casefold()))


def _eligible(row: Dict[str, Any], today=None) -> bool:
    from core.video.collections.sync import in_season
    if not row.get("enabled", 1):
        return False
    if (row.get("definition") or {}).get("acquire_only"):
        return False
    if row.get("window_start") and row.get("window_end") and not in_season(row, today=today):
        return False
    return True


def _parse(ts) -> Optional[datetime]:
    try:
        return datetime.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def needs_resolve(row: Dict[str, Any], library_sig: str,
                  now: Optional[datetime] = None) -> Optional[str]:
    """why this shelf should be resolved again: 'full', 'library' (only the
    library moved, so a franchise needn't fetch its tmdb list again) or None."""
    if row.get("resolved_at") is None:
        return "full"
    if row.get("def_updated_at") != row.get("updated_at"):
        return "full"
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    at = _parse(row.get("resolved_at"))
    local = is_local(row)
    if at is None or now - at > (LOCAL_MAX_AGE if local else REMOTE_MAX_AGE):
        return "full"
    if (local and library_sig and row.get("library_sig") != library_sig
            and now - at >= LIBRARY_GAP):
        return "library"
    return None


def _shape(row: Dict[str, Any], members: List[int], today=None,
           art_default: Optional[str] = None) -> Dict[str, Any]:
    from core.video.collections.server_art import display_poster
    media_type = "show" if row.get("media_type") == "show" else "movie"
    member_posters = [f"/api/video/poster/{media_type}/{mid}?w=342" for mid in members[:4]]
    # the art the studio card shows: the server's own poster for an adopted
    # collection, soulsync's for its own, a hand-set one when set (#2792)
    raw_poster = display_poster(row, art_default)
    if isinstance(raw_poster, str) and raw_poster.startswith("/api/video/collections/"):
        raw_poster = "/api/player/collections/" + raw_poster[len("/api/video/collections/"):]
    return {
        "id": row["id"],
        "name": row.get("name") or "Untitled collection",
        "media_type": media_type,
        "group": group_of(row),
        "summary": row.get("summary"),
        "poster": raw_poster or (member_posters[0] if member_posters else None),
        "member_posters": member_posters,
        "pinned": bool(row.get("pinned")),
        "members": members,
        "missing": int(row.get("missing") or 0),
        "seasonal": is_seasonal(row),
        **placement(row, today),
    }


def read(db, *, today=None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """every collection's saved members, at once. `pending` counts the ones
    waiting on a background resolve (never resolved, edited, or the library
    moved under them). what they last held is served meanwhile."""
    rows = db.collection_shelves()
    sig = db.library_signature()
    from core.video.collections.server_art import get_default
    art_default = get_default(db)
    out: List[Dict[str, Any]] = []
    pending = 0
    for row in rows:
        if not _eligible(row, today=today):
            continue
        if needs_resolve(row, sig, now):
            pending += 1
        members = [int(m) for m in (row.get("members") or []) if m is not None]
        if members:
            out.append(_shape(row, members, today, art_default))
    return {"collections": home_order(out), "pending": pending}


def home_order(cols: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """pinned first, then the rest dealt out one group at a time (franchise,
    chart, studio, network ...), biggest first inside each group. a shelf of
    one title goes after everything with two or more."""
    def size(c):
        return len(c.get("members") or [])

    def name_key(c):
        return (str(c.get("name") or "").lower(), c.get("media_type") or "", c.get("id") or 0)

    pinned = sorted((c for c in cols if c.get("pinned")), key=name_key)
    rest = [c for c in cols if not c.get("pinned")]

    def deal(items):
        buckets: Dict[str, List[Dict[str, Any]]] = {}
        for c in sorted(items, key=lambda c: (-size(c), *name_key(c))):
            buckets.setdefault(c.get("group") or "other", []).append(c)
        order = [g for g in GROUP_ORDER if g in buckets]
        order += sorted(g for g in buckets if g not in GROUP_ORDER)
        out: List[Dict[str, Any]] = []
        while any(buckets[g] for g in order):
            for g in order:
                if buckets[g]:
                    out.append(buckets[g].pop(0))
        return out

    return (pinned + deal([c for c in rest if size(c) >= 2])
            + deal([c for c in rest if size(c) < 2]))


# ── saving resolves ───────────────────────────────────────────────────────────

def resolve_one(db, row: Dict[str, Any], *, list_fetcher=None, library_sig: str = "",
                reason: str = "full") -> bool:
    """resolve one shelf and save it, with the same resolver the sync uses"""
    from core.video.collections.resolver import resolve_collection
    only_library = reason == "library" and row.get("kind") == "list"
    res = resolve_collection(db, row, list_fetcher=None if only_library else list_fetcher)
    if not res.ok:
        return db.record_collection_members(
            row["id"], media_type=res.media_type, member_ids=None,
            def_updated_at=row.get("updated_at"), library_sig=library_sig, error=res.error)
    members = [m["id"] for m in order_owned(row, res.owned) if m.get("id") is not None]
    # only the library moved: the franchise's tmdb list didn't, keep its missing count
    missing = (row.get("missing") or 0) if only_library else len(res.missing or [])
    return db.record_collection_members(
        row["id"], media_type=res.media_type, member_ids=members, missing=missing,
        def_updated_at=row.get("updated_at"), library_sig=library_sig)


def remember(db, definition: Dict[str, Any], res) -> None:
    """the sync already resolved this one, save it for the player too.
    best-effort, a failure here never touches the sync."""
    try:
        did = definition.get("id")
        if did is None or not hasattr(db, "record_collection_members"):
            return
        sig = db.library_signature() if hasattr(db, "library_signature") else ""
        if not res.ok:
            db.record_collection_members(did, media_type=res.media_type, member_ids=None,
                                         def_updated_at=definition.get("updated_at"),
                                         library_sig=sig, error=res.error)
            return
        db.record_collection_members(
            did, media_type=res.media_type,
            member_ids=[m["id"] for m in order_owned(definition, res.owned)
                        if m.get("id") is not None],
            missing=len(res.missing or []), def_updated_at=definition.get("updated_at"),
            library_sig=sig)
    except Exception:  # noqa: BLE001
        logger.debug("saving collection members failed", exc_info=True)


def refresh(db, *, list_fetcher=None, now: Optional[datetime] = None, today=None) -> int:
    """resolve every shelf that needs it: pinned first, then the never resolved,
    then the library-only ones before the remote lists. returns how many."""
    rows = db.collection_shelves()
    sig = db.library_signature()
    todo = []
    for row in rows:
        if not _eligible(row, today=today):
            continue
        why = needs_resolve(row, sig, now)
        if why:
            todo.append(((not row.get("pinned"), row.get("resolved_at") is not None,
                          not is_local(row), row["id"]), why, row))
    todo.sort(key=lambda t: t[0])
    fetcher = list_fetcher
    done = 0
    for _key, why, row in todo:
        if fetcher is None and row.get("kind") == "list" and why == "full":
            from core.video.collections.sync import _default_fetcher
            fetcher = _default_fetcher(db, None)
        try:
            resolve_one(db, row, list_fetcher=fetcher, library_sig=sig, reason=why)
            done += 1
        except Exception:  # noqa: BLE001 - one bad shelf never stops the rest
            logger.debug("collection %s resolve failed", row.get("id"), exc_info=True)
    return done


# ── the background refresh ────────────────────────────────────────────────────

_refresh_lock = threading.Lock()
_refreshing = False


def _run(db) -> None:
    global _refreshing
    try:
        n = refresh(db)
        if n:
            logger.info("player collections: resolved %d in the background", n)
    except Exception:  # noqa: BLE001
        logger.debug("player collections refresh failed", exc_info=True)
    finally:
        with _refresh_lock:
            _refreshing = False


def _spawn(db) -> None:
    threading.Thread(target=_run, args=(db,), daemon=True, name="player-collections").start()


def refresh_in_background(db) -> bool:
    """start a refresh unless one is running. never waits on it."""
    global _refreshing
    from core.video import background_gate
    if background_gate.paused():
        return False   # nobody uses video and an admin paused it (#2523)
    with _refresh_lock:
        if _refreshing:
            return False
        _refreshing = True
    try:
        _spawn(db)
    except Exception:  # noqa: BLE001
        with _refresh_lock:
            _refreshing = False
        logger.debug("could not start the collections refresh", exc_info=True)
        return False
    return True
