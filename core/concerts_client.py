"""Concerts for an artist: upcoming dates and what they actually play live.

Two providers, because they answer two different questions and neither answers
the other's:

  Ticketmaster — "they are playing near you on the 14th". Upcoming dates,
                 venue, city, ticket link. Useless for anything historical.
  Setlist.fm   — "here is the set they played in Berlin last month". Song by
                 song, which is the half that connects to a music library:
                 those song names can become a playlist.

Bandsintown was the obvious pick for the first half and had to be dropped: its
own docs say API access "is available for organizations ... through our
partnership program", and the self-service key is "linked to a single artist" -
for an artist maintaining their own listings, not for looking anybody else up.
Nobody self-hosting this can get a usable key. Ticketmaster's Discovery API
self-registers with a 5000/day free tier, which an individual actually can.

Both are treated as OPTIONAL and independent. One being unconfigured or down
must never blank the other, because most people will only ever set up one.

Rate limits are real on both (Setlist.fm asks for a modest cadence, Ticketmaster
allows 5000 calls a day and 5 a second), so every answer is cached. Concert data
does not move fast: a tour announcement is news over days, not seconds.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional

import requests

from core.outage import call as outage_call
from utils.logging_config import get_logger

logger = get_logger("concerts")

UNNAMED_TOUR_DAYS = 180      # shows this close together are one tour, named or not
SETLISTFM_API = "https://api.setlist.fm/rest/1.0"
TICKETMASTER_API = "https://app.ticketmaster.com/discovery/v2"

# Long on purpose. Tour dates and past setlists are not live data, and both
# providers would rather we asked seldom. A user who just added a key does not
# wait for this: the cache is empty, so the first call goes straight out.
_TTL_SECONDS = 6 * 60 * 60

_cache: Dict[str, tuple] = {}
_cache_lock = threading.Lock()


def _cached(key: str) -> Optional[Any]:
    with _cache_lock:
        hit = _cache.get(key)
    if not hit:
        return None
    stored_at, value = hit
    if time.time() - stored_at > _TTL_SECONDS:
        with _cache_lock:
            _cache.pop(key, None)
        return None
    return value


def _store(key: str, value: Any) -> Any:
    with _cache_lock:
        _cache[key] = (time.time(), value)
    return value


def clear_cache() -> None:
    """Drop everything. Called when the keys change, so a corrected key is not
    shadowed by the failure the old one produced."""
    with _cache_lock:
        _cache.clear()


def _cfg(path: str, default: str = "") -> str:
    try:
        from core.settings import config_manager
        return str(config_manager.get(path, default) or "").strip()
    except Exception:   # noqa: BLE001 - an unreadable config is "not configured"
        return ""


# ── Setlist.fm ───────────────────────────────────────────────────────────────

def setlistfm_configured() -> bool:
    return bool(_cfg("concerts.setlistfm_api_key"))


def _setlist_track_entries(setlist: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flatten a setlist's sets into structured song entries in play order.

    Drops walk-on intro tapes (``tape: true``) and preserves original cover
    attribution (``song.cover.name``) so cover tracks match and download the
    original recording rather than failing under the touring artist's name.
    """
    headliner = str(((setlist.get("artist") or {}).get("name")) or "").strip()
    out: List[Dict[str, Any]] = []
    sets = ((setlist.get("sets") or {}).get("set")) or []
    if isinstance(sets, dict):
        sets = [sets]
    for one in sets:
        songs = (one or {}).get("song") or []
        if isinstance(songs, dict):
            songs = [songs]
        for song in songs:
            if not isinstance(song, dict) or song.get("tape"):
                continue
            name = str(song.get("name") or "").strip()
            if not name:
                continue
            cover_obj = song.get("cover") if isinstance(song.get("cover"), dict) else None
            cover_artist = str((cover_obj or {}).get("name") or "").strip()
            cover_mbid = str((cover_obj or {}).get("mbid") or "").strip()
            out.append({
                "title": name,
                "artist": cover_artist or headliner,
                "performed_by": headliner,
                "is_cover": bool(cover_artist),
                "cover_artist": cover_artist,
                "artist_mbid": cover_mbid if cover_artist else str(((setlist.get("artist") or {}).get("mbid")) or "").strip(),
            })
    return out


def _setlist_songs(setlist: Dict[str, Any]) -> List[str]:
    """Flatten a setlist's sets into song titles, in play order."""
    return [entry["title"] for entry in _setlist_track_entries(setlist)]


_SETLIST_SHOW_RE = re.compile(
    r"^/setlist/[^/]+/[^/]+/[^/]+-([0-9a-f]{6,16})\.html$",
    re.IGNORECASE,
)
_SETLIST_ARTIST_RE = re.compile(
    r"^/setlists/([^/]+)-([0-9a-f]{6,16})\.html$",
    re.IGNORECASE,
)


def parse_setlistfm_url(url: str) -> Optional[Dict[str, str]]:
    """Parse a setlist.fm URL into ``single_show`` or ``artist_tour`` metadata."""
    from urllib.parse import urlparse
    raw = str(url or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        parsed = urlparse(raw)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in ("setlist.fm", "www.setlist.fm"):
        return None
    m_show = _SETLIST_SHOW_RE.match(parsed.path or "")
    if m_show:
        return {"kind": "single_show", "setlist_id": m_show.group(1), "url": raw}
    m_artist = _SETLIST_ARTIST_RE.match(parsed.path or "")
    if m_artist:
        slug = m_artist.group(1).replace("-", " ").strip()
        return {"kind": "artist_tour", "artist_slug": slug, "artist_code": m_artist.group(2), "url": raw}
    return None


def _setlistfm_get(path: str, *, params: Optional[Dict[str, Any]] = None, timeout: int = 12) -> Dict[str, Any]:
    key = _cfg("concerts.setlistfm_api_key")
    if not key:
        raise ValueError("Setlist.fm API key is not configured (Settings > Integrations > Concerts)")
    url = f"{SETLISTFM_API}{path}"
    headers = {"x-api-key": key, "Accept": "application/json", "User-Agent": "SoulSync"}
    last_status = 0
    for attempt in range(2):
        resp = outage_call("setlistfm", requests.get, url, params=params, headers=headers, timeout=timeout)
        last_status = resp.status_code
        if resp.status_code == 429 and attempt == 0:
            time.sleep(0.65)
            continue
        if resp.status_code == 200:
            return resp.json() or {}
        if resp.status_code == 404:
            return {}
        break
    raise RuntimeError(f"Setlist.fm returned HTTP {last_status}")


def _show_date(item: Dict[str, Any]) -> Optional[date]:
    try:
        return datetime.strptime(str(item.get("eventDate") or ""), "%d-%m-%Y").date()
    except ValueError:
        return None


def _tour_of(item: Dict[str, Any]) -> str:
    return str(((item.get("tour") or {}).get("name")) or "").strip()


def _together(latest: Optional[date], other: Optional[date]) -> bool:
    return latest is None or other is None or (latest - other).days <= UNNAMED_TOUR_DAYS


def fetch_setlist_by_id(setlist_id: str, *, timeout: int = 12) -> Optional[Dict[str, Any]]:
    """Fetch one show by its Setlist.fm hex ID with cover-attributed tracks."""
    sid = str(setlist_id or "").strip()
    if not sid:
        return None
    item = _setlistfm_get(f"/setlist/{sid}", timeout=timeout)
    if not item or not item.get("id"):
        return None
    tracks = _setlist_track_entries(item)
    artist = str(((item.get("artist") or {}).get("name")) or "").strip()
    venue = str(((item.get("venue") or {}).get("name")) or "").strip()
    city = str((((item.get("venue") or {}).get("city") or {}).get("name")) or "").strip()
    date_str = str(item.get("eventDate") or "").strip()
    tour = str(((item.get("tour") or {}).get("name")) or "").strip()
    where, played = venue or city, _show_date(item)
    return {
        "id": str(item.get("id")),
        "name": (artist or "Setlist") + (f" at {where}" if where else "") + (
            f", {played.strftime('%b')} {played.day} {played.year}" if played else ""),
        "artist": artist,
        "tour": tour,
        "date": date_str,
        "venue": venue,
        "city": city,
        "url": str(item.get("url") or ""),
        "tracks": tracks,
    }


def build_tour_playlist_tracks(setlists: List[Dict[str, Any]]) -> tuple[str, List[Dict[str, Any]]]:
    """Build a current-tour playlist from newest-first Setlist.fm shows:

    1. Latest non-empty show's songs in exact play order.
    2. Every other song played across the same tour (or recent shows when
       unnamed), ordered by descending play count so tour debuts and surprise
       songs stay live-synced automatically.
    """
    non_empty = [s for s in setlists if _setlist_track_entries(s)]
    if not non_empty:
        return "", []
    latest = non_empty[0]
    tour_name = _tour_of(latest)
    if tour_name:
        matching_shows = [s for s in non_empty if _tour_of(s) == tour_name]
    else:
        # nobody named it: the shows around the latest one, not ten years of them
        since = _show_date(latest)
        matching_shows = [s for s in non_empty if not _tour_of(s) and _together(since, _show_date(s))]

    ordered: List[Dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for entry in _setlist_track_entries(latest):
        key = (entry["artist"].lower(), entry["title"].lower())
        if key not in seen_keys:
            seen_keys.add(key)
            ordered.append(entry)

    counts: Dict[tuple[str, str], int] = {}
    exemplars: Dict[tuple[str, str], Dict[str, Any]] = {}
    for show in matching_shows[1:]:
        show_seen: set[tuple[str, str]] = set()
        for entry in _setlist_track_entries(show):
            key = (entry["artist"].lower(), entry["title"].lower())
            if key in seen_keys or key in show_seen:
                continue
            show_seen.add(key)
            counts[key] = counts.get(key, 0) + 1
            exemplars.setdefault(key, entry)

    extras = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0][1]))
    for key, _count in extras:
        ordered.append(exemplars[key])

    return tour_name, ordered


def _artist_behind(slug: str, code: str, *, timeout: int = 12) -> tuple[str, str]:
    """(name, mbid) of the artist whose page a setlist.fm address is. the
    address only has the name in small letters, and there are many bands called
    the same: the code at its end says which one"""
    data = _setlistfm_get("/search/artists", params={"artistName": slug, "sort": "relevance", "p": 1},
                          timeout=timeout)
    for one in data.get("artist") or []:
        if isinstance(one, dict) and str(one.get("url") or "").lower().endswith(f"-{code.lower()}.html"):
            return str(one.get("name") or "").strip(), str(one.get("mbid") or "").strip()
    return "", ""


def fetch_artist_current_tour(slug: str, code: str = "", *, max_pages: int = 10,
                              timeout: int = 12) -> Optional[Dict[str, Any]]:
    """what an artist plays on their current tour: {name, artist, tour, tracks},
    from as many pages of shows as the tour is long"""
    name, mbid = _artist_behind(slug, code, timeout=timeout) if code else ("", "")
    collected: List[Dict[str, Any]] = []
    first: Optional[Dict[str, Any]] = None
    for page in range(1, max(1, min(10, int(max_pages or 10))) + 1):
        time.sleep(0.6)              # two questions a second is its limit
        if mbid:
            data = _setlistfm_get(f"/artist/{mbid}/setlists", params={"p": page}, timeout=timeout)
        else:
            data = _setlistfm_get("/search/setlists", params={"artistName": slug, "p": page}, timeout=timeout)
        raw = data.get("setlist") or []
        if isinstance(raw, dict):
            raw = [raw]
        if not raw:
            break
        shows = raw if mbid or not code else [
            s for s in raw if str(((s.get("artist") or {}).get("url")) or "").lower().endswith(f"-{code.lower()}.html")]
        collected += shows
        first = first or next((s for s in collected if _setlist_track_entries(s)), None)
        # past the start of this tour: the rest is older
        if first and shows and not any(
                _tour_of(s) == _tour_of(first) and (_tour_of(first) or _together(_show_date(first), _show_date(s)))
                for s in shows):
            break
    tour, tracks = build_tour_playlist_tracks(collected)
    if not tracks:
        return None
    artist = name or str(((collected[0].get("artist") or {}).get("name")) or "").strip() or slug.title()
    return {"name": f"{artist}: {tour or 'current tour'}", "artist": artist, "tour": tour, "tracks": tracks}


def setlistfm_recent(artist_name: str, *, mbid: str = "", limit: int = 5,
                     timeout: int = 12) -> Dict[str, Any]:
    """Recent setlists for an artist, newest first.

    Searches by MBID when we have one. Name matching on setlist.fm is loose
    enough that two bands sharing a name return each other's shows, and an mbid
    is the only thing that actually disambiguates them.
    """
    key = _cfg("concerts.setlistfm_api_key")
    if not key:
        return {"configured": False, "setlists": []}
    ident = (mbid or artist_name or "").strip()
    if not ident:
        return {"configured": True, "setlists": []}

    cache_key = "slfm:%s:%s" % (ident, limit)
    hit = _cached(cache_key)
    if hit is not None:
        return hit

    params: Dict[str, Any] = {"p": 1}
    if mbid:
        params["artistMbid"] = mbid
    else:
        params["artistName"] = artist_name
    try:
        resp = outage_call(
            "setlistfm", requests.get,
            f"{SETLISTFM_API}/search/setlists",
            params=params,
            headers={"x-api-key": key, "Accept": "application/json",
                     "User-Agent": "SoulSync"},
            timeout=timeout,
        )
        # 404 is setlist.fm's "no setlists for this artist", not a failure.
        if resp.status_code == 404:
            return _store(cache_key, {"configured": True, "setlists": []})
        if resp.status_code == 403:
            return {"configured": True, "setlists": [],
                    "error": "Setlist.fm rejected the API key"}
        if resp.status_code == 429:
            return {"configured": True, "setlists": [],
                    "error": "Setlist.fm is rate limiting, try again shortly"}
        if resp.status_code >= 400:
            return {"configured": True, "setlists": [],
                    "error": "Setlist.fm returned %s" % resp.status_code}
        data = resp.json() or {}
    except Exception as exc:   # noqa: BLE001 - a dead provider is not a page error
        logger.debug("setlist.fm lookup failed for %r", ident, exc_info=True)
        return {"configured": True, "setlists": [], "error": str(exc)}

    raw = data.get("setlist") or []
    if isinstance(raw, dict):
        raw = [raw]
    out = []
    for item in raw:
        songs = _setlist_songs(item)
        # A setlist row with no songs is an empty stub - somebody created the
        # show page and never filled it in. Showing it as a concert with no
        # songs reads as a bug in SoulSync.
        if not songs:
            continue
        venue = item.get("venue") or {}
        city = venue.get("city") or {}
        out.append({
            "id": item.get("id"),
            "date": item.get("eventDate"),          # dd-MM-yyyy, per their API
            "venue": venue.get("name") or "",
            "city": city.get("name") or "",
            "country": (city.get("country") or {}).get("name") or "",
            "tour": ((item.get("tour") or {}).get("name")) or "",
            "url": item.get("url") or "",
            "songs": songs,
            "song_count": len(songs),
        })
        if len(out) >= max(1, int(limit)):
            break
    return _store(cache_key, {"configured": True, "setlists": out})


# ── Ticketmaster ─────────────────────────────────────────────────────────────

def ticketmaster_configured() -> bool:
    return bool(_cfg("concerts.ticketmaster_api_key"))


def concert_country() -> str:
    """the two-letter country discovery keeps concerts to, or '' for anywhere.

    only discovery reads this. an artist page still lists every date, since
    you went there to see the whole tour. the inbox is different: it's news
    for you, and a show in perth is not news for someone in ohio."""
    code = _cfg("concerts.country").strip().upper()
    return code if re.fullmatch(r"[A-Z]{2}", code) else ""


def _norm(name: Any) -> str:
    """Loose compare key for artist names: case, accents and punctuation off."""
    import re
    import unicodedata
    raw = unicodedata.normalize("NFKD", str(name or ""))
    raw = "".join(c for c in raw if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", raw.lower())


def _event_is_for_artist(event: Dict[str, Any], artist: str) -> bool:
    """Discovery search is keyword-based and generous with it.

    A search for "Air" comes back with tribute acts, festivals that merely list
    the artist, and unrelated events whose blurb happens to contain the word. So
    an event only counts when one of its ATTRACTIONS is the artist - the
    attraction is Ticketmaster's actual artist entity. Falling back to the event
    NAME is deliberately not done: "An Evening of Air Covers" would pass.
    """
    want = _norm(artist)
    if not want:
        return False
    attractions = ((event.get("_embedded") or {}).get("attractions")) or []
    return any(_norm(a.get("name")) == want for a in attractions)


def ticketmaster_upcoming(artist_name: str, *, limit: int = 10,
                          timeout: int = 12, country_code: str = "") -> Dict[str, Any]:
    """Upcoming dates for an artist, soonest first. ``country_code`` (ISO
    3166 alpha-2) keeps it to one country; empty means anywhere."""
    key = _cfg("concerts.ticketmaster_api_key")
    if not key:
        return {"configured": False, "events": []}
    name = (artist_name or "").strip()
    if not name:
        return {"configured": True, "events": []}

    country_code = (country_code or "").strip().upper()
    cache_key = "tm:%s:%s:%s" % (name.lower(), limit, country_code)
    hit = _cached(cache_key)
    if hit is not None:
        return hit

    try:
        resp = outage_call(
            "ticketmaster", requests.get,
            f"{TICKETMASTER_API}/events.json",
            params={
                "apikey": key,
                "keyword": name,
                "classificationName": "music",
                "sort": "date,asc",
                # over-fetch: the attraction filter below discards most of a
                # keyword search, so asking for exactly `limit` would routinely
                # return two or three real dates
                "size": min(100, max(20, int(limit) * 5)),
                **({"countryCode": country_code} if country_code else {}),
            },
            headers={"Accept": "application/json"},
            timeout=timeout,
        )
        if resp.status_code == 401:
            return {"configured": True, "events": [],
                    "error": "Ticketmaster rejected the API key"}
        if resp.status_code == 429:
            return {"configured": True, "events": [],
                    "error": "Ticketmaster is rate limiting, try again shortly"}
        if resp.status_code >= 400:
            return {"configured": True, "events": [],
                    "error": "Ticketmaster returned %s" % resp.status_code}
        data = resp.json() or {}
    except Exception as exc:   # noqa: BLE001
        logger.debug("ticketmaster lookup failed for %r", name, exc_info=True)
        return {"configured": True, "events": [], "error": str(exc)}

    events = ((data.get("_embedded") or {}).get("events")) or []
    out = []
    for ev in events:
        if not _event_is_for_artist(ev, name):
            continue
        venues = ((ev.get("_embedded") or {}).get("venues")) or []
        venue = venues[0] if venues else {}
        start = (ev.get("dates") or {}).get("start") or {}
        out.append({
            "id": ev.get("id"),
            # dateTime is absent for a date with no announced time; localDate
            # still is, and a date with no time beats no row at all.
            "datetime": start.get("dateTime") or start.get("localDate") or "",
            "title": ev.get("name") or "",
            "venue": venue.get("name") or "",
            "city": (venue.get("city") or {}).get("name") or "",
            "region": (venue.get("state") or {}).get("name") or "",
            "country": (venue.get("country") or {}).get("name") or "",
            "country_code": (venue.get("country") or {}).get("countryCode") or "",
            "url": ev.get("url") or "",
            "tickets_url": ev.get("url") or "",
            "lineup": [a.get("name") for a in
                       (((ev.get("_embedded") or {}).get("attractions")) or [])
                       if a.get("name")],
        })
        if len(out) >= max(1, int(limit)):
            break
    return _store(cache_key, {"configured": True, "events": out})


# ── One call for the artist page ─────────────────────────────────────────────

def artist_concerts(artist_name: str, *, mbid: str = "", upcoming_limit: int = 10,
                    setlist_limit: int = 5) -> Dict[str, Any]:
    """Both halves, each independent.

    One provider being unconfigured, rate limited or down never blanks the
    other - most installs will only ever have one of the two set up, and a page
    that shows nothing because the half you did not configure is missing would
    look broken rather than partial.
    """
    result: Dict[str, Any] = {
        "artist": artist_name,
        "upcoming": [], "setlists": [],
        "providers": {
            "ticketmaster": {"configured": ticketmaster_configured()},
            "setlistfm": {"configured": setlistfm_configured()},
        },
    }

    if result["providers"]["ticketmaster"]["configured"]:
        tm = ticketmaster_upcoming(artist_name, limit=upcoming_limit)
        result["upcoming"] = tm.get("events") or []
        if tm.get("error"):
            result["providers"]["ticketmaster"]["error"] = tm["error"]

    if result["providers"]["setlistfm"]["configured"]:
        slf = setlistfm_recent(artist_name, mbid=mbid, limit=setlist_limit)
        result["setlists"] = slf.get("setlists") or []
        if slf.get("error"):
            result["providers"]["setlistfm"]["error"] = slf["error"]

    return result


# ── Settings test button ─────────────────────────────────────────────────────

def _check_key(name: str, url: str, *, params: Dict[str, Any], headers: Dict[str, str],
               rejected: int) -> tuple:
    """One cheap request. A wrong key gets its own status from each provider
    (401 for ticketmaster, 403 for setlist.fm), so that is the only status
    that means "your key is bad". Anything else is the provider, not you."""
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=10)
    except Exception as exc:   # noqa: BLE001 - a dead host is a failed test, not a crash
        return False, f"{name} unreachable: {exc}"
    if resp.status_code == rejected:
        return False, f"{name} rejected the API key"
    if resp.status_code == 429:
        return False, f"{name} is rate limiting, try again shortly"
    # setlist.fm answers a search with no hits as 404, which still proves the key
    if resp.status_code >= 400 and resp.status_code != 404:
        return False, f"{name} returned {resp.status_code}"
    return True, f"{name} key works"


def check_keys() -> tuple:
    """Test whichever keys are set. Both are optional, so a bad one fails the
    test but an empty one is just skipped."""
    tm_key = _cfg("concerts.ticketmaster_api_key")
    sl_key = _cfg("concerts.setlistfm_api_key")
    if not tm_key and not sl_key:
        return False, "No concert keys set. Add a Ticketmaster or Setlist.fm key."
    results = []
    if tm_key:
        results.append(_check_key(
            "Ticketmaster", f"{TICKETMASTER_API}/events.json",
            params={"apikey": tm_key, "size": 1, "classificationName": "music"},
            headers={"Accept": "application/json"}, rejected=401))
    if sl_key:
        results.append(_check_key(
            "Setlist.fm", f"{SETLISTFM_API}/search/artists",
            params={"artistName": "radiohead", "p": 1},
            headers={"x-api-key": sl_key, "Accept": "application/json", "User-Agent": "SoulSync"},
            rejected=403))
    return all(ok for ok, _ in results), " · ".join(msg for _, msg in results)
