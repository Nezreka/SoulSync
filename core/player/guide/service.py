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
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.player.guide import assembly as A
from core.player.guide import channels as C
from core.player.guide.schedule import GuideClock, programs_in_window
from utils.logging_config import get_logger

logger = get_logger("player.guide")

INPUTS_TTL = 300.0
KEEP_BUILDS = 24
_lock = threading.Lock()

# an input that fails to load: the guide is built without it (a profile that
# can't see music has no music channels), as the web page's disabled queries do
Fetch = Callable[[str], Optional[Any]]


class InputsUnreadable(RuntimeError):
    """the catalog could not be read: no guide rather than an empty one"""


def gather_inputs(fetch: Fetch) -> Dict[str, Any]:
    """everything the web guide page reads, by the same routes. the catalog
    is the one input the guide cannot do without: unreadable (signed out,
    an error), the build fails and the apps schedule the guide themselves,
    where an empty build would have been kept and shown as no channels"""
    wire = fetch("/api/player/video-catalog?guide=1")
    if wire is None:
        raise InputsUnreadable("the video catalog could not be read")
    music_ok = True
    playlists_wire = fetch("/api/player/playlists")
    if playlists_wire is None:
        music_ok = False
    out: Dict[str, Any] = {
        "catalog_wire": wire if wire.get("success", True) else {},
        "clock": wire.get("clock"),
        "collections": (fetch("/api/player/collections") or {}).get("collections") or [],
        "commercials": fetch("/api/player/commercials/config?guide=1"),
        "premieres": (fetch("/api/player/guide/premieres") or {}).get("premieres") or [],
        "lineup": (fetch("/api/player/guide/lineup") or {}).get("entries") or [],
        "made": fetch("/api/player/guide/channels") or {},
        "playlists": [], "music_channels": [], "music_pool": [],
    }
    if music_ok:
        yours = (playlists_wire or {}).get("yours") or []
        for p in A.first_playlists(yours):
            detail = fetch(f"/api/player/playlists/{p['id']}") or {}
            songs = ((detail.get("playlist") or {}).get("songs")) or []
            out["playlists"].append({"id": p["id"], "name": p.get("name"), "songs": songs})
        out["music_channels"] = (fetch("/api/player/music-channels") or {}).get("channels") or []
        probe = fetch("/api/library/v2/songs?limit=1") or {}
        total = int(((probe.get("pagination") or {}).get("total_count")) or 0)
        out["songs_total"] = total
        if total > 0:
            clock = GuideClock((wire.get("clock") or {}).get("tz"), (wire.get("clock") or {}).get("offset_minutes"))
            page = A.music_pool_page(total, A.js_date_string(time.time() * 1000, clock.zone))
            page_wire = fetch(f"/api/library/v2/songs?limit={A.MUSIC_POOL}&page={page}") or {}
            out["music_pool"] = page_wire.get("songs") or []
    made = out["made"]
    made_list = list(made.get("server") or []) + list(made.get("mine") or [])
    out["made_list"] = made_list
    shows = sorted({c["spec"]["show"] for c in made_list if (c.get("spec") or {}).get("show")})
    out["shows"] = {}
    for sid in shows:
        detail = fetch(f"/api/video/detail/show/{sid}")
        if detail:
            out["shows"][sid] = detail
    person_ids = sorted({p["id"] for c in made_list for p in ((c.get("spec") or {}).get("people") or [])})
    out["people"] = {}
    for pid in person_ids:
        titles = fetch(f"/api/player/guide/people/{pid}")
        if titles:
            out["people"][pid] = titles
    return out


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
        marathons[int(sid)] = {"title": shown["title"], "episodes": C.marathon_items(shown)}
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
    """[start, end, type, item id, detail id, title, subtitle, art, premiere],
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
            p.get("title") or "", p.get("subtitle") or "", p.get("art"), 1 if p.get("premiere") else 0]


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
            "fields": ["start", "end", "type", "id", "detail_id", "title", "subtitle", "art", "premiere"],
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


def _fingerprint(inputs: Dict[str, Any]) -> str:
    return hashlib.sha1(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()


_state: Dict[str, Dict[str, Any]] = {}


def guide_for(who: str, fetch: Fetch, *, now_ms: Optional[float] = None, refresh: bool = False,
              wait: float = 0.0) -> Optional[Dict[str, Any]]:
    """this caller's built guide, or None while the first one is still being
    built (``wait`` seconds at most). inputs are re-read at most every five
    minutes, in the background: an older build is served meanwhile, the
    build redone only when they changed (a new day freezes a new pool)"""
    with _lock:
        st = _state.setdefault(who, {"built": None, "at": 0.0, "fingerprint": None,
                                     "thread": None, "error": None})
        fresh = st["built"] is not None and time.time() - st["at"] < INPUTS_TTL and not refresh
        if fresh:
            return st["built"]
        running = st["thread"] is not None and st["thread"].is_alive()
        if not running:
            st["error"] = None
            st["thread"] = threading.Thread(target=_refresh, args=(who, fetch, now_ms),
                                            name="guide-build", daemon=True)
            st["thread"].start()
        thread, built = st["thread"], st["built"]
    if built is not None and not refresh:
        return built
    if wait > 0:
        thread.join(wait)
    with _lock:
        return _state[who]["built"]


def _refresh(who: str, fetch: Fetch, now_ms: Optional[float]) -> None:
    try:
        inputs = gather_inputs(fetch)
        fingerprint = _fingerprint(inputs) + "|" + time.strftime("%Y-%m-%d")
        with _lock:
            st = _state[who]
            if st["built"] is not None and st["fingerprint"] == fingerprint:
                st["at"] = time.time()
                return
        started = time.monotonic()
        built = build(inputs, now_ms)
        logger.info("guide built for %s: %d channels in %.1fs", who, len(built["channels"]),
                    time.monotonic() - started)
        with _lock:
            st = _state[who]
            st.update(built=built, at=time.time(), fingerprint=fingerprint, error=None)
            while len(_state) > KEEP_BUILDS:
                _state.pop(next(iter(_state)))
    except Exception as exc:  # noqa: BLE001 - the apps fall back to scheduling themselves
        logger.exception("guide: building the schedule for %s failed", who)
        with _lock:
            if who in _state:
                _state[who]["error"] = str(exc)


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
