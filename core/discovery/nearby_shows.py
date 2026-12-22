"""Shows near you: every concert in your area by an artist you care about.

one ticketmaster area search (a point and a radius) per refresh, instead of
one search per artist, so every artist counts at once: the ones you watch,
own, play, and are recommended. each show says why it's here.

- the area is the profile's own: a city or postal code it typed, turned
  into a point by a geocoder that's sent only that text. never the ip.
- the search is cached per area for 12 hours and refreshed in the
  background; a page never waits on ticketmaster
- an event only counts when one of its attractions is the artist (a tribute
  night or a festival blurb that names them doesn't), the same rule the
  artist page uses
"""

from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

import requests

from utils.logging_config import get_logger

logger = get_logger("discovery.nearby_shows")

GEOCODER = "https://geocoding-api.open-meteo.com/v1/search"
FRESH_FOR_S = 12 * 3600
RETRY_AFTER_S = 30 * 60
PAGE_SIZE = 199          # ticketmaster pages stop at size * page < 1000
MAX_PAGES = 5
DAYS_AHEAD = 365
RADIUS_KM = (10, 400)    # the slider's ends
DEFAULT_RADIUS_KM = 80
UA = {"User-Agent": "SoulSync (concerts)", "Accept": "application/json"}

# why a show is here, closest to you first
REASONS = ("watchlist", "library", "listened", "recommended")


def ensure_tables(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS concert_areas (
        profile_id INTEGER PRIMARY KEY,
        label TEXT NOT NULL,
        lat REAL NOT NULL,
        lon REAL NOT NULL,
        radius_km INTEGER NOT NULL,
        country_code TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS concert_area_events (
        area_key TEXT PRIMARY KEY,
        fetched_at REAL NOT NULL,
        events_json TEXT,
        error TEXT)""")


# ---- the area ------------------------------------------------------------------

_BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"


def geohash(lat: float, lon: float, precision: int = 7) -> str:
    """the point as ticketmaster's geoPoint wants it"""
    lat_lo, lat_hi, lon_lo, lon_hi = -90.0, 90.0, -180.0, 180.0
    out, bits, ch, even = [], 0, 0, True
    while len(out) < precision:
        if even:
            mid = (lon_lo + lon_hi) / 2
            if lon >= mid:
                ch, lon_lo = ch | (1 << (4 - bits)), mid
            else:
                lon_hi = mid
        else:
            mid = (lat_lo + lat_hi) / 2
            if lat >= mid:
                ch, lat_lo = ch | (1 << (4 - bits)), mid
            else:
                lat_hi = mid
        even = not even
        bits += 1
        if bits == 5:
            out.append(_BASE32[ch])
            bits, ch = 0, 0
    return "".join(out)


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def geocode(text: str, http=requests) -> List[Dict[str, Any]]:
    """places matching what the person typed (a city or a postal code).
    only that text leaves the server"""
    q = " ".join(str(text or "").split())[:80]
    if len(q) < 2:
        return []
    res = http.get(GEOCODER, params={"name": q, "count": 8, "language": "en", "format": "json"},
                   headers=UA, timeout=10)
    if getattr(res, "status_code", 200) != 200:
        return []
    out = []
    for r in (res.json() or {}).get("results") or []:
        try:
            lat, lon = float(r["latitude"]), float(r["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        parts = [r.get("name"), r.get("admin1"), r.get("country")]
        out.append({"label": ", ".join(p for p in parts if p), "lat": round(lat, 4), "lon": round(lon, 4),
                    "country_code": str(r.get("country_code") or "").upper()})
    return out


def get_area(database, profile_id: int) -> Optional[Dict[str, Any]]:
    with database._get_connection() as conn:
        ensure_tables(conn)
        row = conn.execute("SELECT label, lat, lon, radius_km, country_code FROM concert_areas WHERE profile_id = ?",
                           (int(profile_id),)).fetchone()
    if not row:
        return None
    return {"label": row[0], "lat": row[1], "lon": row[2], "radius_km": row[3], "country_code": row[4] or ""}


def set_area(database, profile_id: int, area: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """store the profile's area (None clears it). raises ValueError on nonsense"""
    with database._get_connection() as conn:
        ensure_tables(conn)
        if area is None:
            conn.execute("DELETE FROM concert_areas WHERE profile_id = ?", (int(profile_id),))
            conn.commit()
            return None
        try:
            lat, lon = float(area["lat"]), float(area["lon"])
            radius = int(area.get("radius_km") or DEFAULT_RADIUS_KM)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("an area needs lat, lon and a radius") from exc
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("that isn't a place on earth")
        radius = max(RADIUS_KM[0], min(RADIUS_KM[1], radius))
        label = " ".join(str(area.get("label") or "").split())[:120] or f"{lat:.2f}, {lon:.2f}"
        code = str(area.get("country_code") or "").upper()[:2]
        conn.execute("""INSERT INTO concert_areas (profile_id, label, lat, lon, radius_km, country_code)
                        VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(profile_id) DO UPDATE SET label=excluded.label,
                        lat=excluded.lat, lon=excluded.lon, radius_km=excluded.radius_km,
                        country_code=excluded.country_code""",
                     (int(profile_id), label, round(lat, 4), round(lon, 4), radius, code))
        conn.commit()
    return get_area(database, profile_id)


def area_key(area: Dict[str, Any]) -> str:
    # ~5 km cells: two profiles in one town share a search
    return f"{geohash(area['lat'], area['lon'], 5)}:{int(area['radius_km'])}"


# ---- the search ----------------------------------------------------------------

def _event(ev: Dict[str, Any], lat: float, lon: float) -> Optional[Dict[str, Any]]:
    venues = ((ev.get("_embedded") or {}).get("venues")) or []
    venue = venues[0] if venues else {}
    start = (ev.get("dates") or {}).get("start") or {}
    when = start.get("dateTime") or start.get("localDate") or ""
    if len(when) < 10:
        return None
    km = None
    loc = venue.get("location") or {}
    try:
        km = round(km_between(lat, lon, float(loc["latitude"]), float(loc["longitude"])), 1)
    except (KeyError, TypeError, ValueError):
        if ev.get("distance") is not None:
            try:
                d = float(ev["distance"])
                km = round(d * 1.609 if str(ev.get("units") or "").upper().startswith("MI") else d, 1)
            except (TypeError, ValueError):
                km = None
    images = sorted((ev.get("images") or []), key=lambda i: -(i.get("width") or 0))
    wide = next((i.get("url") for i in images if str(i.get("ratio")) == "16_9" and (i.get("width") or 0) <= 1200),
                images[0].get("url") if images else None)
    return {
        "id": ev.get("id"),
        "datetime": when,
        "date": when[:10],
        "title": ev.get("name") or "",
        "venue": venue.get("name") or "",
        "city": (venue.get("city") or {}).get("name") or "",
        "region": (venue.get("state") or {}).get("name") or "",
        "country": (venue.get("country") or {}).get("name") or "",
        "country_code": (venue.get("country") or {}).get("countryCode") or "",
        "km": km,
        "url": ev.get("url") or "",
        "image": wide,
        "lineup": [a.get("name") for a in (((ev.get("_embedded") or {}).get("attractions")) or []) if a.get("name")],
    }


def search_area(area: Dict[str, Any], key: str, http=requests, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """every music event in the area over the next year, soonest first"""
    now = now or datetime.now(timezone.utc)
    params = {
        "apikey": key,
        "classificationName": "music",
        "geoPoint": geohash(area["lat"], area["lon"], 7),
        "radius": int(area["radius_km"]),
        "unit": "km",
        "sort": "date,asc",
        "size": PAGE_SIZE,
        "startDateTime": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endDateTime": (now + timedelta(days=DAYS_AHEAD)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    from core.concerts_client import TICKETMASTER_API
    out: List[Dict[str, Any]] = []
    seen = set()
    for page in range(MAX_PAGES):
        res = http.get(f"{TICKETMASTER_API}/events.json", params={**params, "page": page},
                       headers={"Accept": "application/json"}, timeout=20)
        status = getattr(res, "status_code", 200)
        if status == 401:
            raise RuntimeError("Ticketmaster rejected the API key")
        if status == 429:
            if out:
                break          # keep what came; the next refresh gets the rest
            raise RuntimeError("Ticketmaster is rate limiting, try again shortly")
        if status >= 400:
            if out:
                break
            raise RuntimeError(f"Ticketmaster returned {status}")
        data = res.json() or {}
        for ev in ((data.get("_embedded") or {}).get("events")) or []:
            e = _event(ev, area["lat"], area["lon"])
            if e and e["id"] not in seen:
                seen.add(e["id"])
                out.append(e)
        info = data.get("page") or {}
        if page + 1 >= int(info.get("totalPages") or 0):
            break
    return out


# area key -> set when its search is done. a search for one area runs once at
# a time; whoever else wants it (the page, the inbox) waits for that one
_running: Dict[str, threading.Event] = {}
_lock = threading.Lock()


def cached_events(database, area: Dict[str, Any]) -> Dict[str, Any]:
    with database._get_connection() as conn:
        ensure_tables(conn)
        row = conn.execute("SELECT fetched_at, events_json, error FROM concert_area_events WHERE area_key = ?",
                           (area_key(area),)).fetchone()
    if not row:
        return {"fetched_at": None, "events": [], "error": None}
    try:
        events = json.loads(row[1] or "[]")
    except ValueError:
        events = []
    return {"fetched_at": row[0], "events": events, "error": row[2]}


def refresh(database, area: Dict[str, Any], key: str, http=requests) -> bool:
    """search now (in the caller's thread). a failure keeps the last good
    events and says so"""
    k = area_key(area)
    try:
        events = search_area(area, key, http)
        with database._get_connection() as conn:
            ensure_tables(conn)
            conn.execute("""INSERT INTO concert_area_events (area_key, fetched_at, events_json, error)
                            VALUES (?, ?, ?, NULL) ON CONFLICT(area_key) DO UPDATE SET
                            fetched_at=excluded.fetched_at, events_json=excluded.events_json, error=NULL""",
                         (k, time.time(), json.dumps(events)))
            conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001 - the last search still answers
        logger.warning("nearby shows search failed: %s", exc)
        with database._get_connection() as conn:
            ensure_tables(conn)
            conn.execute("""INSERT INTO concert_area_events (area_key, fetched_at, error) VALUES (?, ?, ?)
                            ON CONFLICT(area_key) DO UPDATE SET fetched_at=excluded.fetched_at,
                            error=excluded.error""", (k, time.time(), str(exc)[:200]))
            conn.commit()
        return False


def _is_stale(database, area: Dict[str, Any]) -> bool:
    with database._get_connection() as conn:
        ensure_tables(conn)
        row = conn.execute("SELECT fetched_at, error FROM concert_area_events WHERE area_key = ?",
                           (area_key(area),)).fetchone()
    return not row or time.time() - float(row[0] or 0) >= (RETRY_AFTER_S if row[1] else FRESH_FOR_S)


def _claim(area: Dict[str, Any]) -> Optional[threading.Event]:
    """the search slot for this area, or None when a search already has it"""
    k = area_key(area)
    with _lock:
        if k in _running:
            return None
        done = _running[k] = threading.Event()
        return done


def _release(area: Dict[str, Any], done: threading.Event) -> None:
    with _lock:
        if _running.get(area_key(area)) is done:
            del _running[area_key(area)]
    done.set()


def refresh_if_stale(database, area: Dict[str, Any], key: str, *, force: bool = False) -> bool:
    """start a background search when the area's is old (12 h, 30 min after
    a failure). True when one started"""
    if not force and not _is_stale(database, area):
        return False
    done = _claim(area)
    if done is None:
        return False

    def run():
        try:
            refresh(database, area, key)
        finally:
            _release(area, done)
    threading.Thread(target=run, name=f"nearby-shows-{area_key(area)}", daemon=True).start()
    return True


def ensure_fresh(database, area: Dict[str, Any], key: str, *, wait_s: float = 120) -> Dict[str, Any]:
    """the area's events, searching first when they're old. when the page's
    background search is already running this waits for it instead of asking
    ticketmaster a second time"""
    if _is_stale(database, area):
        done = _claim(area)
        if done is None:
            with _lock:
                running = _running.get(area_key(area))
            if running is not None:
                running.wait(wait_s)
        else:
            try:
                refresh(database, area, key)
            finally:
                _release(area, done)
    return cached_events(database, area)


def is_running(area: Dict[str, Any]) -> bool:
    with _lock:
        return area_key(area) in _running


# ---- who you care about ----------------------------------------------------------

def _norm(name: Any) -> str:
    from core.concerts_client import _norm as norm
    return norm(name)


def your_artists(database, profile_id: int, *, recommended_limit: int = 300) -> Dict[str, Dict[str, str]]:
    """loose name key -> {name, reason}, the closest reason winning: watched,
    owned, played this year, recommended"""
    out: Dict[str, Dict[str, str]] = {}

    def add(names: Iterable[Any], reason: str):
        for n in names:
            k = _norm(n)
            if k and k not in out:
                out[k] = {"name": str(n), "reason": reason}
    try:
        add((w.artist_name for w in database.get_watchlist_artists(profile_id=profile_id) or []), "watchlist")
    except Exception as exc:  # noqa: BLE001
        logger.debug("watchlist unreadable: %s", exc)
    try:
        from core.library2.sql_util import owned_sql
        with database._get_connection() as conn:
            add((r[0] for r in conn.execute(
                f"SELECT a.name FROM lib2_artists a WHERE {owned_sql('artist', 'a')}")), "library")
    except Exception as exc:  # noqa: BLE001
        logger.debug("library artists unreadable: %s", exc)
    try:
        from core.listening_scope import listening_owner, owner_clause
        scope = owner_clause(listening_owner(database, profile_id), 'lh')
        since = (datetime.now() - timedelta(days=365)).strftime('%Y-%m-%d %H:%M:%S')
        from core.personalized.left_out import plays_from
        with database._get_connection() as conn:
            add((r[0] for r in conn.execute(
                f"SELECT lh.artist FROM {plays_from(conn)} lh WHERE lh.played_at >= ? AND {scope} "
                f"GROUP BY lower(lh.artist) HAVING COUNT(*) >= 3", (since,))), "listened")
    except Exception as exc:  # noqa: BLE001
        logger.debug("listening unreadable: %s", exc)
    try:
        add((a.similar_artist_name for a in
             database.get_top_similar_artists(limit=recommended_limit, profile_id=profile_id) or []), "recommended")
    except Exception as exc:  # noqa: BLE001
        logger.debug("recommendations unreadable: %s", exc)
    return out


ARTISTS_FRESH_S = 30 * 60
_artists: Dict[Any, Any] = {}
_artist_locks: Dict[Any, threading.Lock] = {}


def artists_for(database, profile_id: int) -> Dict[str, Dict[str, str]]:
    """your_artists, kept for half an hour. the owned part reads every artist
    in the library (3-5 s on a big one) and the page asks every few seconds
    while a search runs, so it can't run per request. one at a time per
    profile: a second caller waits for the first one's answer"""
    slot = (str(getattr(database, "database_path", id(database))), int(profile_id))
    with _lock:
        lock = _artist_locks.setdefault(slot, threading.Lock())
    with lock:
        hit = _artists.get(slot)
        if hit and time.time() - hit[0] < ARTISTS_FRESH_S:
            return hit[1]
        found = your_artists(database, profile_id)
        _artists[slot] = (time.time(), found)
        return found


def forget_artists() -> None:
    _artists.clear()


def matches(events: List[Dict[str, Any]], artists: Dict[str, Dict[str, str]],
            *, include: Iterable[str] = REASONS) -> List[Dict[str, Any]]:
    """the events one of your artists plays, each with who and why"""
    want = set(include)
    rank = {r: i for i, r in enumerate(REASONS)}
    out = []
    for e in events:
        who = []
        for name in e.get("lineup") or []:
            a = artists.get(_norm(name))
            if a and a["reason"] in want:
                who.append({"name": name, "reason": a["reason"]})
        if who:
            who.sort(key=lambda w: rank[w["reason"]])
            # artist_name: the act you know best on the bill (blocked-artist
            # filters and the inbox read it)
            out.append({**e, "artists": who, "reason": who[0]["reason"], "artist_name": who[0]["name"]})
    return out


def for_profile(database, profile_id: int, key: Optional[str], *,
                artists_fn: Optional[Callable[..., Dict[str, Dict[str, str]]]] = None) -> Dict[str, Any]:
    """the profile's shows from the cached search (starting a fresh one in
    the background when it's old)"""
    area = get_area(database, profile_id)
    if not area:
        return {"area": None, "shows": [], "configured": bool(key)}
    if not key:
        return {"area": area, "shows": [], "configured": False}
    started = refresh_if_stale(database, area, key)
    cached = cached_events(database, area)
    artists = (artists_fn or artists_for)(database, profile_id)
    shows = matches(cached["events"], artists)
    return {"area": area, "shows": shows, "configured": True, "fetched_at": cached["fetched_at"],
            "error": cached["error"], "refreshing": started or is_running(area),
            "events_in_area": len(cached["events"])}


def ics(shows: List[Dict[str, Any]], *, now: Optional[datetime] = None) -> str:
    """the shows as a calendar file (all-day when there's no set time)"""
    now = now or datetime.now(timezone.utc)

    def esc(text: Any) -> str:
        return (str(text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
                .replace("\n", "\\n"))
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SoulSync//Shows near you//EN", "CALSCALE:GREGORIAN"]
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    for s in shows:
        when = str(s.get("datetime") or "")
        lines += ["BEGIN:VEVENT", f"UID:{esc(s.get('id'))}@soulsync", f"DTSTAMP:{stamp}"]
        if len(when) > 10 and when.endswith("Z"):
            start = datetime.strptime(when[:19], "%Y-%m-%dT%H:%M:%S")
            lines += [f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}",
                      f"DTEND:{(start + timedelta(hours=3)).strftime('%Y%m%dT%H%M%SZ')}"]
        else:
            day = datetime.strptime(when[:10], "%Y-%m-%d")
            lines += [f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                      f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}"]
        place = ", ".join(p for p in (s.get("venue"), s.get("city")) if p)
        lines += [f"SUMMARY:{esc(s.get('title'))}", f"LOCATION:{esc(place)}"]
        if s.get("url"):
            lines.append(f"URL:{esc(s['url'])}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
