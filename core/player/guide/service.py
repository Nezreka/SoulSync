"""The guide, scheduled on the server for the TV and phone apps.

Every app used to lay out the whole guide itself: the web page in
TypeScript, Android in Kotlin, the Roku in BrightScript. A Roku took about
two minutes for 940 channels, and while it did, playback starved. Now the
server builds each profile's channels and their day once, from the same
inputs each app fetched (read here through the same routes, with the
caller's own credentials, so permissions, kids caps and the day's frozen
pool all apply exactly as before), and hands out windows of it.

The schedules are the web guide's (a port, parity-tested): the same channel
airs the same thing at the same minute on every screen, whichever computes it.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.player import timings
from core import sides
from core.player.guide import assembly as A
from core.player.guide import channels as C
from core.player.guide.schedule import GuideClock, programs_in_window
from utils.logging_config import get_logger

logger = get_logger("player.guide")

INPUTS_TTL = 300.0
KEEP_BUILDS = 24
# a guide nobody opened for this long is let go: each profile's is its own, and
# on a big library that's tens of MB (#2936). a daily viewer never waits for one
IDLE_SECONDS = 48 * 3600.0
# the inputs read side by side (in-process requests, mostly waiting on the db)
FETCH_WORKERS = 6
# Multiple profiles can open the guide at once. Share the input workers
# across builds, leaving request threads and the database pool room.
_input_pool = ThreadPoolExecutor(max_workers=FETCH_WORKERS, thread_name_prefix="guide-input")
_lock = threading.Lock()

# an input that fails to load: the guide is built without it (a profile that
# can't see music has no music channels), as the web page's disabled queries do
Fetch = Callable[[str], Optional[Any]]


class InputsUnreadable(RuntimeError):
    """the catalog could not be read: no guide rather than an empty one"""


# only these parts of an answer decide whether the guide changed. premieres say
# what time it is, so their bytes are new on every read, and a playlist's card
# has a cover and an edit date no channel shows
_ASKED: Dict[str, Callable[[dict], Any]] = {
    "/api/player/guide/premieres": lambda a: a.get("premieres"),
    "/api/player/playlists": lambda a: [(p.get("id"), p.get("name")) for p in A.first_playlists(a.get("yours") or [])],
}


class WireInput(dict):
    """Keep a digest of the authorized bytes without re-encoding large JSON arrays."""

    def __init__(self, value: dict, raw: bytes):
        super().__init__(value)
        self.revision = hashlib.sha256(raw).hexdigest()


def _isolated_read(fetch: Fetch, path: str):
    # The worker can serve a different profile on its next request.
    return Context().run(fetch, path)


def _fetch_all(fetch: Fetch, paths: List[str]) -> List[Optional[Any]]:
    """the reads side by side, answers in the order asked. each is an
    in-process request with its own test client, so they run on worker
    threads as they do on the build's own; on a busy server one slow read
    (the songs page, 8-13 s) no longer waits behind every other"""
    if len(paths) <= 1:
        return [fetch(p) for p in paths]
    # a read that raises fails the build, as it did one after another
    return list(_input_pool.map(_isolated_read, [fetch] * len(paths), paths))


def gather_inputs(fetch: Fetch) -> Dict[str, Any]:
    """everything the web guide page reads, by the same routes. the catalog
    is the one input the guide cannot do without: unreadable (signed out,
    an error), the build fails and the apps schedule the guide themselves,
    where an empty build would have been kept and shown as no channels"""
    revisions = []

    def read(paths):
        answers = dict(zip(paths, _fetch_all(fetch, paths), strict=True))
        for path, answer in answers.items():
            # A missing response must invalidate the previous profile view.
            part = _ASKED.get(path)
            revisions.append((path, None if answer is None else _fingerprint(part(answer) if part else answer)))
        return answers

    first = ["/api/player/video-catalog?guide=1", "/api/player/playlists", "/api/player/collections",
             "/api/player/commercials/config?guide=1", "/api/player/guide/premieres",
             "/api/player/guide/lineup", "/api/player/guide/channels", "/api/player/music-channels",
             "/api/player/guide/seasons"]
    music_on = not sides.is_off("music")
    paths = [p for p in first if music_on or p not in ("/api/player/playlists", "/api/player/music-channels")]
    answers = read(paths)
    (wire, playlists_wire, collections, commercials, premieres, lineup_wire, made,
     music_channels, seasons) = (answers.get(p) for p in first)
    if wire is None:
        raise InputsUnreadable("the video catalog could not be read")
    # music turned off for the server (#3051): its reads still answer, and the
    # guide went on having channels of it
    music_ok = music_on and playlists_wire is not None
    out: Dict[str, Any] = {
        "catalog_wire": wire if wire.get("success", True) else {},
        "clock": wire.get("clock"),
        "collections": (collections or {}).get("collections") or [],
        "commercials": commercials,
        "premieres": (premieres or {}).get("premieres") or [],
        "lineup": (lineup_wire or {}).get("entries") or [],
        "made": made or {},
        "seasons": (seasons or {}).get("channels") or [],
        "playlists": [], "music_channels": [], "music_pool": [],
    }
    made = out["made"]
    made_list = list(made.get("server") or []) + list(made.get("mine") or [])
    out["made_list"] = made_list
    # a marathon's show, and every picked show: the catalog only samples episodes
    shows = sorted({c["spec"]["show"] for c in made_list if (c.get("spec") or {}).get("show")}
                   | {int(p["id"]) for c in made_list for p in ((c.get("spec") or {}).get("picks") or [])
                      if p.get("type") == "show" and isinstance(p.get("id"), int)})
    person_ids = sorted({p["id"] for c in made_list for p in ((c.get("spec") or {}).get("people") or [])})

    # the second wave, all at once: playlist details, today's songs,
    # the marathon shows and the people channels' titles
    second: List[str] = []
    picked = []
    pool_path = None
    if music_ok:
        picked = A.first_playlists((playlists_wire or {}).get("yours") or [])
        second += [f"/api/player/playlists/{p['id']}" for p in picked]
        out["music_channels"] = (music_channels or {}).get("channels") or []
        if (music_channels or {}).get("busy"):
            out["music_pending"] = True
        clock = GuideClock((wire.get("clock") or {}).get("tz"), (wire.get("clock") or {}).get("offset_minutes"))
        pool_path = A.music_pool_path(A.js_date_string(time.time() * 1000, clock.zone))
        second.append(pool_path)
    second += [f"/api/video/detail/show/{sid}" for sid in shows]
    second += [f"/api/player/guide/people/{pid}" for pid in person_ids]
    answers = read(second)

    for p in picked:
        detail = answers.get(f"/api/player/playlists/{p['id']}") or {}
        # The guide retains these inputs for previews. Exclude image URLs,
        # edit keys and other metadata that never reaches a channel.
        songs = [{field: song.get(field) for field in ("track_id", "title", "artist", "duration_ms", "album_id")}
                 for song in ((detail.get("playlist") or {}).get("songs") or [])]
        out["playlists"].append({"id": p["id"], "name": p.get("name"), "songs": songs})
    if pool_path:
        out["music_pool"] = (answers.get(pool_path) or {}).get("songs") or []
    out["shows"] = {}
    for sid in shows:
        detail = answers.get(f"/api/video/detail/show/{sid}")
        if detail:
            out["shows"][sid] = detail
    out["people"] = {}
    for pid in person_ids:
        titles = answers.get(f"/api/player/guide/people/{pid}")
        if titles:
            out["people"][pid] = titles
    return WireInput(out, json.dumps(revisions).encode())


def build(inputs: Dict[str, Any], now_ms: Optional[float] = None) -> Dict[str, Any]:
    """the profile's numbered channels, each with its broadcast options"""
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    clock_raw = inputs.get("clock") or {}
    clock = GuideClock(clock_raw.get("tz"), clock_raw.get("offset_minutes"))
    catalog = C.decode_catalog(inputs.get("catalog_wire") or {})
    today = (now_ms // C.DAY_MS) * C.DAY_MS

    marathons = {}
    for sid, show in (inputs.get("shows") or {}).items():
        shown = _shown_title(show)
        marathons[int(sid)] = {"title": shown["title"], "episodes": C.marathon_items(shown),
                               "seasons": C.marathon_seasons(shown)}
    # keyed by person id: an int when gathered, a string once through json
    people = {str(k): v for k, v in (inputs.get("people") or {}).items()}

    def people_for(spec):
        lst = [people.get(str(p["id"])) for p in spec.get("people") or []]
        if not lst or any(x is None for x in lst):
            return None
        return {"movies": {m for x in lst for m in x.get("movies") or []},
                "shows": {s for x in lst for s in x.get("shows") or []}}

    parts = {
        "catalog": catalog,
        "studioCollections": inputs.get("collections"),
        "musicPool": A.music_pool_tracks(inputs.get("music_pool") or []),
        "playlists": inputs.get("playlists") or [],
        "seasons": inputs.get("seasons") or [],
        "musicChannels": inputs.get("music_channels") or [],
        "made": inputs.get("made_list") or [],
        "marathons": marathons,
        "peopleFor": people_for,
        "today": today,
    }
    all_channels = A.guide_channel_list(parts, now_ms, clock.zone)
    lined = C.apply_lineup(all_channels, inputs.get("lineup") or [])
    commercials = A.shared_commercials(inputs.get("commercials"))
    channels = A.scheduled_channels(lined, today, commercials, inputs.get("premieres"), clock)
    return {"clock": clock, "clock_raw": clock_raw, "channels": channels, "days": {}, "built_at": now_ms}


def _shown_title(show: Dict[str, Any]) -> Dict[str, Any]:
    """showDetailQuery's shownTitle: display_title wins when there is one"""
    return {**show, "title": show["display_title"]} if show.get("display_title") else show


# ── the wire ───────────────────────────────────────────────────────────────

_KINDS = ("movie", "episode", "youtube", "home", "track", "commercial")


def _program_row(p: Dict[str, Any], base_s: int) -> List[Any]:
    """[start, end, type, item id, detail id, title, subtitle, art, premiere, wide],
    start and end in seconds after the window's base_s: small numbers, exact
    even where a JSON parser reads every number as a 32-bit float (a Roku)"""
    key = str(p.get("key") or "")
    kind, _, item_id = key.partition(":")
    href = p.get("href") or ""
    detail = None
    for prefix in ("/player/movies/", "/player/tv/", "/player/music/album/"):
        if href.startswith(prefix):
            tail = href[len(prefix):].split("?")[0].split("/")[0]
            detail = int(tail) if tail.isdigit() else None
    return [int(p["start"] // 1000) - base_s, int(p["end"] // 1000) - base_s, p.get("kind") or kind, item_id, detail,
            p.get("title") or "", p.get("subtitle") or "", p.get("art"), 1 if p.get("premiere") else 0,
            p.get("wide")]


def window(built: Dict[str, Any], frm_ms: float, to_ms: float, *, offset: int = 0,
           limit: Optional[int] = None, only: Optional[set] = None) -> Dict[str, Any]:
    clock = built["clock"]
    chans = built["channels"]
    base_s = int(frm_ms // 1000)
    if only:
        chans = [c for c in chans if c["id"] in only]
    total = len(chans)
    picked = chans[offset: offset + limit] if limit else chans[offset:]
    out = []
    for c in picked:
        opts = dict(c.get("schedule") or {})
        opts["ordered"] = c.get("ordered")
        programs = programs_in_window(c["id"], c["pool"], frm_ms, to_ms, opts, clock,
                                      day_cache=built["days"].setdefault(c["id"], {}))
        out.append({"id": c["id"], "number": c.get("number"), "name": c["name"], "kind": c["kind"],
                    "blurb": c.get("blurb") or "", "music": bool(c.get("music")),
                    "ordered": bool(c.get("ordered")), "art": C.channel_art(c),
                    "programs": [_program_row(p, base_s) for p in programs]})
    return {"success": True, "version": 1, "from": int(frm_ms), "to": int(to_ms), "total": total,
            "base_s": str(base_s), "offset": offset, "clock": built["clock_raw"],
            "fields": ["start", "end", "type", "id", "detail_id", "title", "subtitle", "art", "premiere", "wide"],
            "channels": out}


def favorites_now(built: Dict[str, Any], favorites: List[str], now_ms: float,
                  ahead_ms: float = 3 * 3_600_000) -> Dict[str, Any]:
    """home's Favorite channels row: the profile's favorite channels in its
    own order, each with its programs from what's on now to ``ahead_ms`` on
    (enough to tune it, as the guide does), one window over the favorites
    only. ``now`` is the index of the program airing at now_ms in each
    channel's programs (-1 when nothing is). a favorite the guide no longer
    has (gone, hidden in the lineup) is left out."""
    # every channel id has text, so no favorites matches none (an empty
    # ``only`` would mean every channel)
    got = window(built, now_ms, now_ms + ahead_ms, only=set(favorites) or {""})
    by_id = {c["id"]: c for c in got["channels"]}
    base_s = int(got["base_s"])
    now_s = int(now_ms // 1000) - base_s
    out = []
    for cid in favorites:
        c = by_id.get(cid)
        if c is None:
            continue
        c["now"] = next((i for i, p in enumerate(c["programs"]) if p[0] <= now_s < p[1]), -1)
        out.append(c)
    return {**got, "total": len(out), "now": int(now_ms), "channels": out}


def _fingerprint(inputs: Any) -> str:
    if isinstance(inputs, WireInput):
        return inputs.revision
    return hashlib.sha1(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()


def _channel_sig(c: Dict[str, Any]) -> str:
    """what a channel's day is scheduled from: the same id, pool, options
    and order make the same programs, so a rebuild keeps its schedules"""
    raw = json.dumps([c.get("id"), c.get("pool"), c.get("schedule"), c.get("ordered")],
                     sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha1(raw.encode()).hexdigest()


def carry_days(previous: Optional[Dict[str, Any]], built: Dict[str, Any]) -> int:
    """sign the new build's channels and hand over the previous build's
    scheduled days for every channel that didn't change (a five-minute
    refresh whose inputs moved, someone watched a film, rebuilt every
    channel's day from nothing before). a channel kept also keeps the pool it
    had: the days point at its items, so the new one would be a second copy.
    returns how many were kept"""
    sigs = {c["id"]: _channel_sig(c) for c in built["channels"]}
    built["sigs"] = sigs
    if not previous or previous.get("clock_raw") != built.get("clock_raw"):
        return 0
    old_sigs = previous.get("sigs") or {}
    old_days = previous.get("days") or {}
    old_pools = {c["id"]: c["pool"] for c in previous.get("channels") or []}
    kept = 0
    for c in built["channels"]:
        cid = c["id"]
        if old_sigs.get(cid) != sigs[cid]:
            continue
        c["pool"] = old_pools.get(cid, c["pool"])
        days = old_days.get(cid)
        if days:
            built["days"][cid] = days
            kept += 1
    return kept


def default_window(now_ms: float) -> Tuple[int, int]:
    """the window the apps ask for when they open the guide: from the half
    hour before now, four hours on (the route's own default)"""
    frm = int(((now_ms - 1_800_000) // 1_800_000) * 1_800_000)
    return frm, frm + 4 * 3_600_000


def warm_days(who: str, built: Dict[str, Any], now_ms: Optional[float] = None) -> int:
    """schedule every channel's day for the default window into the build's
    day cache. stops when the build is replaced; yields between channels so
    request threads keep their share of the interpreter. returns how many
    channels it scheduled"""
    frm, to = default_window(time.time() * 1000 if now_ms is None else now_ms)
    clock = built["clock"]
    done = 0
    started = time.monotonic()
    for c in built["channels"]:
        with _lock:
            st = _state.get(who)
            if st is None or st["built"] is not built:
                return done
        opts = dict(c.get("schedule") or {})
        opts["ordered"] = c.get("ordered")
        try:
            programs_in_window(c["id"], c["pool"], frm, to, opts, clock,
                               day_cache=built["days"].setdefault(c["id"], {}))
        except Exception:  # noqa: BLE001 - a page schedules it itself then
            logger.debug("guide: warming %s failed", c.get("id"), exc_info=True)
        done += 1
        time.sleep(0)
    logger.info("guide warmed for %s: %d channels in %.1fs", who, done, time.monotonic() - started)
    return done


_state: Dict[str, Dict[str, Any]] = {}


def stale(who: Optional[str] = None) -> None:
    """a channel or the lineup changed: the next ask waits for a build that
    read the inputs after this (who: one profile; None: everyone, a server
    channel is on every guide), answering "still building" rather than the
    old guide when it takes longer than the ask can wait"""
    now = time.time()
    with _lock:
        for key, st in _state.items():
            if who is None or key == who:
                st["at"] = 0.0
                st["dirty"] = now
                # a build already reading the inputs may have read them before the change
                st["again"] = True


def cache_counts() -> Dict[str, int]:
    """Cheap process-local counts to compare with memory across idle periods."""
    with _lock:
        guides = [st["built"] for st in _state.values() if st.get("built")]
        return {"guides": len(guides),
                "channels": sum(len(g.get("channels", ())) for g in guides),
                "schedule_days": sum(len(days) for g in guides for days in list(g.get("days", {}).values())),
                "scheduled_channels": sum(len(g.get("days", ())) for g in guides),
                "building": sum(_alive(st) for st in _state.values())}


def _let_go(now: float) -> None:
    """drop the guides nobody opened for a while (the caller holds the lock)"""
    for who in [k for k, st in _state.items()
                if now - st.get("used", now) > IDLE_SECONDS and not _alive(st)]:
        del _state[who]


def _alive(st: Dict[str, Any]) -> bool:
    return st["thread"] is not None and st["thread"].is_alive()


def _current(st: Dict[str, Any]) -> bool:
    """the build there read the inputs after the last change"""
    return st["built"] is not None and st.get("fresh_from", 0.0) >= st.get("dirty", 0.0)


def _start(who: str, st: Dict[str, Any], fetch: Fetch, now_ms: Optional[float]) -> None:
    st["error"] = None
    st["again"] = False
    st["thread"] = threading.Thread(target=_refresh, args=(who, fetch, now_ms),
                                    name="guide-build", daemon=True)
    st["thread"].start()


def guide_for(who: str, fetch: Fetch, *, now_ms: Optional[float] = None, refresh: bool = False,
              wait: float = 0.0) -> Optional[Dict[str, Any]]:
    """this caller's built guide, or None while a build is still being made
    (``wait`` seconds at most): the day's first, or one after a change. inputs
    are re-read at most every five minutes, in the background, an older build
    served meanwhile; the build redone only when they changed (a new day
    freezes a new pool). every change through the routes marks itself
    (stale), so ``refresh`` (an app that just saved a channel) adds nothing:
    marking again here would make each of the apps' asks after a 202 a new
    change, and the build would never catch up"""
    with _lock:
        st = _state.setdefault(who, {"built": None, "at": 0.0, "fingerprint": None,
                                     "thread": None, "error": None})
        st["used"] = time.time()
        _let_go(st["used"])
        current = _current(st)
        if current and time.time() - st["at"] < INPUTS_TTL:
            return st["built"]
        if not _alive(st):
            _start(who, st, fetch, now_ms)
        elif not current and st.get("started", 0.0) < st.get("dirty", 0.0):
            # the build under way read the inputs before the change: one more after it
            st["again"] = True
        if current:
            # only the five minutes ran out: the re-read goes on in the background
            return st["built"]
    deadline = time.monotonic() + wait
    while True:
        with _lock:
            st = _state.get(who)
            if st is None:
                return None
            if _current(st):
                return st["built"]
            if not _alive(st):
                if st.get("error"):
                    # the build failed: the last guide beats none (None: the apps build it)
                    return st["built"]
                # it finished just before the change: build once more
                _start(who, st, fetch, now_ms)
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.05)


def _refresh(who: str, fetch: Fetch, now_ms: Optional[float]) -> None:
    built = None
    try:
        while True:
            with _lock:
                st = _state.get(who)
                if st is None:
                    return
                st["again"] = False
                started = st["started"] = time.time()
            built = _build_once(who, fetch, now_ms) or built
            with _lock:
                st = _state.get(who)
                if st is None:
                    return
                if st["built"] is not None:
                    st["fresh_from"] = max(st.get("fresh_from", 0.0), started)
                if not st.get("again"):
                    break
    except Exception as exc:  # noqa: BLE001 - the apps fall back to scheduling themselves
        logger.exception("guide: building the schedule for %s failed", who)
        with _lock:
            if who in _state:
                _state[who]["error"] = str(exc)
        return
    if built is not None:
        # the day's schedules are worked out now, off the build thread, so the
        # apps' pages come back cached instead of each one scheduling its 60
        # channels while the tv waits, and a change meanwhile builds at once
        threading.Thread(target=warm_days, args=(who, built, now_ms), name="guide-warm",
                         daemon=True).start()


def _build_once(who: str, fetch: Fetch, now_ms: Optional[float]) -> Optional[Dict[str, Any]]:
    """read the inputs and build when they changed: the new build, or None
    when the last one still stands"""
    started = timings.perf_counter()
    inputs = gather_inputs(fetch)
    timings.record("guide_inputs", started)
    hashing = timings.perf_counter()
    fingerprint = _fingerprint(inputs) + "|" + time.strftime("%Y-%m-%d")
    timings.record("guide_fingerprint", hashing)
    # Retry a transient channel timeout on the next visit after 30 seconds.
    # Never reuse channels from a profile that may have lost access.
    age = max(0, INPUTS_TTL - 30) if inputs.get("music_pending") else 0
    with _lock:
        st = _state.get(who)
        if st is None:
            return None
        if st["built"] is not None and st["fingerprint"] == fingerprint:
            st["at"] = time.time() - age
            return None
    scheduling = timings.perf_counter()
    built = build(inputs, now_ms)
    with _lock:
        previous = _state[who]["built"] if who in _state else None
    kept = carry_days(previous, built)
    timings.record("guide_schedule", scheduling)
    timings.record("guide_build", started)
    logger.info("guide built for %s: %d channels in %.1fs (%d schedules kept)", who,
                len(built["channels"]), timings.perf_counter() - started, kept)
    with _lock:
        st = _state.get(who)
        if st is None:
            return None
        st.update(built=built, at=time.time() - age, fingerprint=fingerprint, error=None,
                  inputs=inputs, catalog=None)
        while len(_state) > KEEP_BUILDS:
            _state.pop(next(iter(_state)))
    return built


PREVIEW_HOURS = 6


def preview(who: str, fetch: Fetch, spec: Dict[str, Any], *, channel_id: Optional[str] = None,
            now_ms: Optional[float] = None, hours: int = PREVIEW_HOURS) -> Dict[str, Any]:
    """what a channel being made would air: its pool counted and the next
    hours scheduled exactly as the guide would (by the channel's own id when
    it is being changed, so the preview is the real schedule). ``spec`` is
    already cleaned. reads the guide's last inputs, fetching only the picked
    shows' episodes it doesn't have yet"""
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    with _lock:
        st = _state.get(who) or {}
        inputs, catalog = st.get("inputs"), st.get("catalog")
    if inputs is None:
        inputs = gather_inputs(fetch)
        catalog = None
        with _lock:
            _state.setdefault(who, {"built": None, "at": 0.0, "fingerprint": None,
                                    "thread": None, "error": None}).update(inputs=inputs, catalog=None)
    if catalog is None:
        catalog = C.decode_catalog(inputs.get("catalog_wire") or {})
        with _lock:
            if who in _state and _state[who].get("inputs") is inputs:
                _state[who]["catalog"] = catalog
    clock_raw = inputs.get("clock") or {}
    clock = GuideClock(clock_raw.get("tz"), clock_raw.get("offset_minutes"))
    today = (now_ms // C.DAY_MS) * C.DAY_MS

    wanted = {int(p["id"]) for p in spec.get("picks") or [] if p.get("type") == "show"}
    if spec.get("show"):
        wanted.add(int(spec["show"]))
    known = {int(k): v for k, v in (inputs.get("shows") or {}).items()}
    missing = sorted(wanted - set(known))
    paths = [f"/api/video/detail/show/{sid}" for sid in missing]
    paths += [f"/api/player/guide/people/{p['id']}" for p in spec.get("people") or []]
    answers = dict(zip(paths, _fetch_all(fetch, paths), strict=True)) if paths else {}
    for sid in missing:
        detail = answers.get(f"/api/video/detail/show/{sid}")
        if detail:
            known[sid] = detail
    full = {}
    for sid in wanted:
        if sid in known:
            shown = _shown_title(known[sid])
            full[sid] = {"title": shown["title"], "episodes": C.marathon_items(shown),
                         "seasons": C.marathon_seasons(shown)}
    people = None
    if spec.get("people"):
        lst = [answers.get(f"/api/player/guide/people/{p['id']}") for p in spec["people"]]
        if all(x is not None for x in lst):
            people = {"movies": {m for x in lst for m in x.get("movies") or []},
                      "shows": {s for x in lst for s in x.get("shows") or []}}

    cid = channel_id or "preview"
    saved = {"id": cid[5:] if cid.startswith("made-") else cid, "scope": "mine", "spec": spec}
    channel = C.spec_channel(saved, catalog, today, full.get(spec.get("show")) if spec.get("show") else None,
                             people, {}, full)
    base_s = int(now_ms // 1000)
    if channel is None:
        return {"success": True, "count": 0, "hours": 0, "blurb": C.spec_blurb(spec), "programs": [],
                "base_s": str(base_s), "art": []}
    options = A.schedule_options(today, A.shared_commercials(inputs.get("commercials")), None, clock)
    if channel.get("air"):
        options = {**options, **channel["air"]}
    options["ordered"] = channel.get("ordered")
    programs = programs_in_window(channel["id"], channel["pool"], now_ms, now_ms + hours * 3_600_000,
                                  options, clock)
    pool = channel["pool"]
    return {"success": True, "count": len(pool), "hours": round(sum(i.get("seconds") or 0 for i in pool) / 3600, 1),
            "blurb": channel.get("blurb") or "", "art": C.channel_art(channel), "base_s": str(base_s),
            "fields": ["start", "end", "type", "id", "detail_id", "title", "subtitle", "art", "premiere", "wide"],
            "programs": [_program_row(p, base_s) for p in programs]}


def failed(who: str) -> Optional[str]:
    """why the last build for `who` failed, when there is no build to serve
    and none running: the route answers that at once, so an app falls
    back to scheduling the guide itself rather than waiting it out"""
    with _lock:
        st = _state.get(who)
        if not st or st["built"] is not None:
            return None
        if st["thread"] is not None and st["thread"].is_alive():
            return None
        return st["error"]


def reset() -> None:
    with _lock:
        _state.clear()
