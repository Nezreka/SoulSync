"""a playlist as long as a drive, with music from the towns on the way.

paste a google maps directions link. the drive is worked out on openstreetmap's
public servers, wikidata knows which artists come from the towns along it, and
deezer's charts what they're known for. nothing here needs a key.

the route can start at someone's front door, so it's treated that way: it goes
to openstreetmap (the page says so before you ask), and nowhere else. wikidata
only gets points along the road, nothing is logged, and neither the link nor an
address is kept: the playlist remembers the two towns and how long it takes.
"""

from __future__ import annotations

import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, unquote_plus, urljoin, urlparse

import requests

from core import outage
from core.discovery.nearby_shows import km_between
from utils.logging_config import get_logger

logger = get_logger("playlists.road_trip")

VALHALLA_URL = "https://valhalla1.openstreetmap.de/route"
OSRM_URL = "https://routing.openstreetmap.de/routed-car/route/v1/driving"
NOMINATIM_URL = "https://nominatim.openstreetmap.org"
WIKIDATA_URL = "https://query.wikidata.org/sparql"
UA = {"User-Agent": "SoulSync (road trips)", "Accept": "application/json"}

MAX_STOPS = 10
MAX_ANCHORS = 16         # points along the road we ask about
MAX_ARTISTS = 48
SONGS_PER_ARTIST = 8
TOWN_SONGS = 12          # towns whose name we look for in song titles
PER_TOWN = 4             # artists from one town, so a big city isn't the whole drive
NOMINATIM_GAP = 1.1      # its rule is one question a second
LANDS_WITHIN_S = 60      # how close to the drive's length it should end

_nominatim_gate = threading.Lock()
_nominatim_next = [0.0]

_COORD_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
_GOOGLE_RE = re.compile(r"^(?:www\.|maps\.)?google\.(?:com|[a-z]{2,3})(?:\.[a-z]{2})?$")
_SHORT_HOSTS = ("maps.app.goo.gl", "goo.gl")
_TOWN_KEYS = ("city", "town", "village", "municipality", "hamlet", "suburb", "county", "state", "country")


class TripError(ValueError):
    """what went wrong, in words for the page"""


NO_ROUTE = "That link has no start and end. In Google Maps, open the directions and share those."
NO_START = ("That route starts at \"Your location\", which only your phone knows. "
            "Type in where you start, and share it again.")
MAPS_DOWN = "The map service didn't answer. Try again in a moment."
NO_ROAD = "There's no road between those places."
NO_MUSIC = "Couldn't find any artists from the towns on that drive."


@dataclass(frozen=True)
class Song:
    title: str
    artist: str
    duration_s: float
    at: float                    # how far along the drive it belongs, 0 to 1
    place: str = ""
    why: str = ""
    popularity: float = 0.5
    album: str = ""
    image_url: str = ""


# ── the link ────────────────────────────────────────────────────────────────

def _parsed(url: Any):
    raw = str(url or "").strip()
    if not raw or re.search(r"\s", raw):
        return None
    try:
        got = urlparse(raw if "://" in raw else f"https://{raw}")
        return got if got.scheme in ("http", "https") and got.hostname else None
    except ValueError:
        return None


def _is_short(got) -> bool:
    host = got.hostname.lower()
    return host == "maps.app.goo.gl" or (host == "goo.gl" and got.path.startswith("/maps"))


def is_directions_link(url: Any) -> bool:
    got = _parsed(url)
    if got is None:
        return False
    if _is_short(got):
        return True
    if not _GOOGLE_RE.match(got.hostname.lower()):
        return False
    asked = parse_qs(got.query)
    return "/maps/dir" in got.path or ("daddr" in asked and got.path.startswith("/maps")) or (
        "daddr" in asked and got.hostname.lower().startswith("maps."))


def expand(url: str, *, get: Callable[..., Any] = None) -> str:
    """the long link behind a shared one. it only ever follows google"""
    get = get or requests.get
    for _hop in range(5):
        got = _parsed(url)
        if got is None:
            raise TripError(NO_ROUTE)
        host = got.hostname.lower()
        if host == "consent.google.com":        # europe: the real one is in the question
            url = (parse_qs(got.query).get("continue") or [""])[0]
            continue
        if _GOOGLE_RE.match(host):
            return got.geturl()
        if host not in _SHORT_HOSTS:
            raise TripError(NO_ROUTE)
        try:
            answer = get(got.geturl(), allow_redirects=False, headers=UA, timeout=8)
        except requests.RequestException:
            raise TripError("Google didn't open that link. Try again in a moment.") from None
        nxt = (answer.headers or {}).get("Location")
        if not nxt:
            raise TripError(NO_ROUTE)
        url = urljoin(got.geturl(), nxt)
    raise TripError(NO_ROUTE)


def stops(url: str) -> List[str]:
    """where the drive starts, stops and ends, as the link has them"""
    got = _parsed(url)
    if got is None:
        return []
    asked = parse_qs(got.query, keep_blank_values=True)
    one = lambda key: (asked.get(key) or [""])[0].strip()  # noqa: E731
    if one("daddr") or one("destination"):
        begin = one("saddr") or one("origin")
        ends = [x.strip() for x in re.split(r"\s+to:", one("daddr"))] if one("daddr") else []
        via = [x.strip() for x in one("waypoints").split("|")]
        if not begin:
            raise TripError(NO_START)
        return [x for x in [begin, *via, *ends, one("destination")] if x]
    _, found, tail = got.path.partition("/maps/dir/")
    if not found:
        return []
    out: List[str] = []
    for i, part in enumerate(tail.split("/")):
        word = unquote_plus(part).strip()
        if word.startswith("@") or word.startswith("data="):
            break
        if i == 0 and (not word or word.lower() == "my location"):
            raise TripError(NO_START)
        if word:
            out.append(word)
    return out


# ── the drive ───────────────────────────────────────────────────────────────

def _maps(method: str, url: str, **kw) -> Any:
    """one answer from openstreetmap, None when it knows nothing. the log never
    says which question failed: the address is in it"""
    try:
        answer = outage.call("openstreetmap", getattr(requests, method), url, headers=UA, timeout=15, **kw)
        if answer.status_code == 200:
            return answer.json()
    except (requests.RequestException, ValueError) as exc:
        logger.debug("a map lookup failed: %s", type(exc).__name__)
        raise TripError(MAPS_DOWN) from None
    if answer.status_code == 429 or answer.status_code >= 500:
        raise TripError(MAPS_DOWN)
    return None


def _nominatim(what: str, **params) -> Any:
    with _nominatim_gate:           # one at a time, whoever asks
        wait = _nominatim_next[0] - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _nominatim_next[0] = time.monotonic() + NOMINATIM_GAP
        return _maps("get", f"{NOMINATIM_URL}/{what}", params={**params, "format": "jsonv2", "addressdetails": 1})


def _town(found: Any) -> str:
    where = (found or {}).get("address") if isinstance(found, dict) else None
    return next((str(where[k]) for k in _TOWN_KEYS if where.get(k)), "") if isinstance(where, dict) else ""


def locate(stop: str) -> Optional[Tuple[float, float, str]]:
    """a stop as a point, and the town it's in (never the address)"""
    typed = _COORD_RE.match(stop)
    if typed:
        lat, lon = float(typed.group(1)), float(typed.group(2))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return lat, lon, _town(_nominatim("reverse", lat=lat, lon=lon, zoom=10))
    rows = _nominatim("search", q=stop, limit=1)
    try:
        return float(rows[0]["lat"]), float(rows[0]["lon"]), _town(rows[0])
    except (TypeError, KeyError, IndexError, ValueError):
        return None


def decode_polyline(encoded: str, precision: int) -> List[Tuple[float, float]]:
    out, at, here = [], 0, [0, 0]
    while at < len(encoded):
        for axis in (0, 1):
            shift = value = 0
            while at < len(encoded):
                byte = ord(encoded[at]) - 63
                at += 1
                value |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            here[axis] += ~(value >> 1) if value & 1 else value >> 1
        out.append((here[0] / 10 ** precision, here[1] / 10 ** precision))
    return out


def drive(points: Sequence[Tuple[float, float]]) -> Tuple[float, List[Tuple[float, float]]]:
    """(seconds, the road). valhalla first, osrm when it's busy"""
    try:
        answer = _maps("post", VALHALLA_URL, json={
            "locations": [{"lat": lat, "lon": lon} for lat, lon in points], "costing": "auto",
            "directions_type": "none"})
    except TripError:
        answer = None
    trip = (answer or {}).get("trip") if isinstance(answer, dict) else None
    if trip:
        road = [p for leg in trip.get("legs") or [] for p in decode_polyline(leg.get("shape") or "", 6)]
        seconds = float((trip.get("summary") or {}).get("time") or 0)
        if road and seconds > 0:
            return seconds, road
    answer = _maps("get", f"{OSRM_URL}/" + ";".join(f"{lon:.5f},{lat:.5f}" for lat, lon in points),
                   params={"overview": "full", "geometries": "polyline"})
    routes = (answer or {}).get("routes") or []
    if not routes:
        raise TripError(NO_ROAD)
    return float(routes[0].get("duration") or 0), decode_polyline(str(routes[0].get("geometry") or ""), 5)


def anchors(road: Sequence[Tuple[float, float]]) -> Tuple[List[Tuple[float, float, float]], float]:
    """evenly spaced points along the road as (lat, lon, how far along), and how
    many km around each one to look"""
    if not road:
        return [], 0.0
    gone = [0.0]
    for a, b in zip(road, road[1:], strict=False):
        gone.append(gone[-1] + km_between(a[0], a[1], b[0], b[1]))
    total = gone[-1]
    count = min(MAX_ANCHORS, max(2, math.ceil(total / 20) + 1)) if total > 5 else 1
    out, at = [], 0
    for i in range(count):
        want = total * i / (count - 1) if count > 1 else 0.0
        while at < len(gone) - 1 and gone[at] < want:
            at += 1
        out.append((road[at][0], road[at][1], want / total if total else 0.0))
    apart = total / (count - 1) if count > 1 else 0.0
    return out, min(30.0, max(10.0, apart * 0.6))


# ── who comes from there ────────────────────────────────────────────────────

_FROM_HERE = """SELECT ?place ?placeLabel ?artistLabel ?links WHERE {
  { SELECT ?place ?artist ?links WHERE {
      SERVICE wikibase:around {
        ?place wdt:P625 ?where .
        bd:serviceParam wikibase:center "Point(%.3f %.3f)"^^geo:wktLiteral .
        bd:serviceParam wikibase:radius "%.0f" .
      }
      ?place wdt:P1082 ?people . FILTER(?people >= 1000)
      ?artist (wdt:P740|wdt:P19) ?place ; wdt:P434 ?mbid ; wikibase:sitelinks ?links .
    } ORDER BY DESC(?links) LIMIT 80 }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mul" . }
}"""


def _from_here(lat: float, lon: float, km: float) -> List[Dict[str, Any]]:
    """[{artist, place, links}] formed or born around a point, best known first"""
    try:
        answer = outage.call("wikidata", requests.get, WIKIDATA_URL, timeout=30, headers={
            **UA, "Accept": "application/sparql-results+json"},
            params={"query": _FROM_HERE % (lon, lat, km), "format": "json"})
        rows = answer.json()["results"]["bindings"] if answer.status_code == 200 else []
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        logger.debug("wikidata had nothing: %s", type(exc).__name__)
        return []
    out = []
    for row in rows:
        said = {k: str((row.get(k) or {}).get("value") or "") for k in ("placeLabel", "artistLabel", "links")}
        # one without an english name comes back as its number
        if said["artistLabel"] and not re.match(r"^Q\d+$", said["artistLabel"]):
            out.append({"artist": said["artistLabel"], "links": int(float(said["links"] or 0)),
                        "place": "" if re.match(r"^Q\d+$", said["placeLabel"]) else said["placeLabel"]})
    return sorted(out, key=lambda r: -r["links"])


def artists_along(points: Sequence[Tuple[float, float, float]], km: float, most: int) -> List[Dict[str, Any]]:
    """[{artist, place, at}]: every stretch of road gets its turn, so the first
    city doesn't fill the drive"""
    with ThreadPoolExecutor(max_workers=3) as pool:      # wikidata allows five at once
        found = list(pool.map(lambda p: _from_here(p[0], p[1], km), points))
    taken, towns, out = set(), {}, []
    for turn in range(max((len(rows) for rows in found), default=0)):
        for (_, _, at), rows in zip(points, found, strict=True):
            if turn >= len(rows) or len(out) >= most:
                continue
            row = rows[turn]
            name, town = row["artist"].casefold(), row["place"].casefold()
            if name in taken or towns.get(town, 0) >= PER_TOWN:
                continue
            taken.add(name)
            towns[town] = towns.get(town, 0) + 1
            out.append({"artist": row["artist"], "place": row["place"], "at": at})
    return out


# ── their songs ─────────────────────────────────────────────────────────────

def _plain(title: str) -> str:
    return re.sub(r"\s*[\(\[].*?[\)\]]|\s+-\s+.*$", "", title).casefold().strip()


def songs_for(artists: Sequence[Dict[str, Any]], top: Callable[[str, int], List[Dict[str, Any]]] = None,
              ) -> List[Song]:
    from core.holiday_music import policy
    from core.lastfm_fallback import deezer_top_songs
    top, season = top or deezer_top_songs, policy()
    out: List[Song] = []
    for who in artists:
        seen = set()
        for row in top(who["artist"], 20):
            title, length = str(row.get("name") or ""), int(row.get("duration_ms") or 0) / 1000
            if not title or not 45 <= length <= 900 or _plain(title) in seen or len(seen) >= SONGS_PER_ARTIST:
                continue
            album = row.get("album") or {}
            if not season.allows_holiday and season.is_holiday(
                    {"title": title, "artist": who["artist"], "album": album.get("name") or ""}):
                continue
            seen.add(_plain(title))
            out.append(Song(
                title=title, artist=who["artist"], duration_s=length, at=who["at"], place=who["place"],
                why=f"From {who['place']}" if who["place"] else "From along the way",
                popularity=min(1.0, max(0.0, float(row.get("popularity") or 0) / 100)) * (0.9 ** (len(seen) - 1)),
                album=str(album.get("name") or ""),
                image_url=str(((album.get("images") or [{}])[0] or {}).get("url") or "")))
    return out


def songs_named_after(artists: Sequence[Dict[str, Any]],
                      titled: Callable[[str, int], List[Dict[str, Any]]] = None) -> List[Song]:
    """the best known song with a town's name in it, for the towns you pass"""
    from core.lastfm_fallback import deezer_songs_titled
    titled = titled or deezer_songs_titled
    towns: Dict[str, float] = {}
    for who in artists:
        if len(who["place"]) >= 4 and "county" not in who["place"].casefold():
            towns.setdefault(who["place"], who["at"])
    names = list(towns)
    if len(names) > TOWN_SONGS:         # spread over the drive
        names = [names[round(i * (len(names) - 1) / (TOWN_SONGS - 1))] for i in range(TOWN_SONGS)]
    out, taken = [], set()
    for town in names:
        for row in titled(town, 5):
            length = int(row.get("duration_ms") or 0) / 1000
            if not 45 <= length <= 900 or _plain(row["name"]) in taken:
                continue
            taken.add(_plain(row["name"]))
            album = row.get("album") or {}
            out.append(Song(title=row["name"], artist=row["artists"][0]["name"], duration_s=length, at=towns[town],
                            place=town, why=f"Has {town} in its name", popularity=1.0,
                            album=str(album.get("name") or ""),
                            image_url=str(((album.get("images") or [{}])[0] or {}).get("url") or "")))
            break
    return out


# ── putting them in order ───────────────────────────────────────────────────

def schedule(songs: Sequence[Song], seconds: float, *, max_tracks: int = 400) -> List[Song]:
    """songs in the order you pass where they're from, as long as the drive"""
    pool = list(songs)
    chosen: List[Song] = []
    counts: Dict[str, int] = {}
    gone = 0.0
    while pool and len(chosen) < max_tracks and gone < seconds - LANDS_WITHIN_S:
        last = chosen[-1].artist if chosen else None
        pick = min(pool, key=lambda s, along=gone / seconds, last=last: (
            abs(s.at - along) * 1.5 + counts.get(s.artist, 0) * 0.4 - s.popularity * 0.2
            + (2.0 if s.artist == last else 0.0)))
        pool.remove(pick)
        chosen.append(pick)
        counts[pick.artist] = counts.get(pick.artist, 0) + 1
        gone += pick.duration_s
    return _land(chosen, pool, seconds)


def _land(chosen: List[Song], spare: List[Song], seconds: float) -> List[Song]:
    """trade a song for one that makes it end when you get there"""
    for _try in range(3):
        off = sum(s.duration_s for s in chosen) - seconds
        if abs(off) <= LANDS_WITHIN_S / 4 or not chosen:
            break
        best, trade = abs(off), None
        for i, old in enumerate(chosen):
            beside = {chosen[j].artist for j in (i - 1, i + 1) if 0 <= j < len(chosen)}
            if len(chosen) > 1 and abs(off - old.duration_s) + 1 < best:       # one too many
                best, trade = abs(off - old.duration_s) + 1, (i, None)
            for new in spare:
                # it has to be from about the same stretch
                if abs(new.at - old.at) > 0.15 or new.artist in beside:
                    continue
                left = abs(off - old.duration_s + new.duration_s)
                if left + 1 < best:
                    best, trade = left + 1, (i, new)
        if trade is None:
            break
        i, new = trade
        if new is None:
            spare.append(chosen.pop(i))
        else:
            spare.remove(new)
            spare.append(chosen[i])
            chosen[i] = new
    return chosen


def in_words(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    hours, minutes = divmod(minutes, 60)
    return " ".join(x for x in (f"{hours} h" if hours else "", f"{minutes} min" if minutes else "") if x)


def build(url: str, step: Callable[[str], None] = lambda _said: None) -> Dict[str, Any]:
    """the whole trip: {name, about, seconds, songs, short}"""
    step("Opening the link")
    asked = stops(expand(url))
    if len(asked) < 2:
        raise TripError(NO_ROUTE)
    if len(asked) > MAX_STOPS:
        raise TripError(f"That route has more than {MAX_STOPS} stops. Share it with fewer.")
    step("Finding the route")
    places = []
    for i, stop in enumerate(asked):
        found = locate(stop)
        if found is None:
            raise TripError(
                f"The map doesn't know {'the start' if i == 0 else 'the end' if i == len(asked) - 1 else f'stop {i}'}"
                " of that route. Try it with the town's name.")
        places.append(found)
    seconds, road = drive([(lat, lon) for lat, lon, _ in places])
    if seconds < 300:
        raise TripError("That drive takes less than five minutes, too short for a playlist.")
    step("Looking up who comes from the towns on the way")
    points, km = anchors(road)
    want = min(MAX_ARTISTS, max(6, math.ceil(seconds / 210 / 2 * 1.5)))
    artists = artists_along(points, km, want)
    if not artists:
        raise TripError(NO_MUSIC)
    step("Picking their songs")
    songs = schedule(songs_named_after(artists) + songs_for(artists), seconds)
    if not songs:
        raise TripError(NO_MUSIC)
    begin, end = places[0][2], places[-1][2]
    towns = len({s.place for s in songs if s.place})
    way = f" from {begin} to {end}" if begin and end and begin != end else f" around {end}" if end else ""
    long = sum(s.duration_s for s in songs)
    return {
        "name": f"Road trip: {begin} to {end}" if begin and end and begin != end else
                f"Road trip: {end}" if end else "Road trip",
        "about": f"{in_words(seconds)}{way}, with artists from {towns} {'place' if towns == 1 else 'places'} "
                 "on the way, about where you pass them.",
        "seconds": round(seconds), "songs": songs,
        # a long drive through empty country can run out of music
        "short": round(seconds - long) if seconds - long > 180 else 0,
    }
