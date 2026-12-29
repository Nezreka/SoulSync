"""Road Trip playlist generator (zero API keys, 100% open data).

Turns a Google Maps directions URL (including ``maps.app.goo.gl`` short links)
into a drive-duration-matched playlist of songs tied to towns and local artists
along the route using OpenStreetMap (Valhalla/OSRM + Nominatim), Wikidata
SPARQL, and MusicBrainz.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote, urlparse

import requests

from utils.logging_config import get_logger

logger = get_logger("playlists.road_trip")

VALHALLA_URL = "https://valhalla1.openstreetmap.de/route"
OSRM_URL = "https://routing.openstreetmap.de/routed-car/route/v1/driving"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"

_COORD_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
_SHORT_MAPS_HOSTS = frozenset({"maps.app.goo.gl", "goo.gl"})
_MAPS_HOSTS = frozenset({
    "google.com", "www.google.com", "maps.google.com", "maps.app.goo.gl", "goo.gl",
})


@dataclass(frozen=True)
class RoadTripCandidate:
    title: str
    artist: str
    duration_s: float
    route_fraction: float  # 0.0 (origin) .. 1.0 (destination)
    place: str = ""
    reason: str = ""
    recording_mbid: str = ""
    artist_mbid: str = ""
    popularity: float = 0.5


def is_google_maps_directions_url(url: str) -> bool:
    raw = str(url or "").strip()
    if not raw:
        return False
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        parsed = urlparse(raw)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if host in _SHORT_MAPS_HOSTS:
        return host == "maps.app.goo.gl" or parsed.path.startswith("/maps")
    if host.endswith(".google.com") or host in _MAPS_HOSTS:
        return "/maps/dir/" in parsed.path
    return False


def expand_short_maps_url(url: str, *, timeout: int = 8) -> str:
    raw = str(url or "").strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in _SHORT_MAPS_HOSTS:
        return raw
    resp = requests.get(
        raw,
        allow_redirects=True,
        headers={"User-Agent": "SoulSync/3.7"},
        timeout=timeout,
    )
    return str(resp.url or raw)


def parse_google_maps_waypoints(url: str) -> List[str]:
    """Extract ordered origin/stop/destination tokens from a Google Maps ``/maps/dir/`` URL."""
    raw = str(url or "").strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    path = parsed.path or ""
    marker = "/maps/dir/"
    idx = path.find(marker)
    if idx < 0:
        return []
    tail = path[idx + len(marker):]
    waypoints: List[str] = []
    for seg in tail.split("/"):
        cleaned = unquote(seg).replace("+", " ").strip()
        if not cleaned or cleaned.startswith("@") or cleaned.startswith("data="):
            break
        waypoints.append(cleaned)
    return waypoints


def _geocode_waypoint(token: str, *, timeout: int = 8) -> Optional[Tuple[float, float, str]]:
    m = _COORD_RE.match(token)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
            return (lat, lon, token)
    resp = requests.get(
        NOMINATIM_URL,
        params={"q": token, "format": "json", "limit": 1},
        headers={"User-Agent": "SoulSync/3.7"},
        timeout=timeout,
    )
    if resp.status_code != 200:
        return None
    rows = resp.json() or []
    if not rows:
        return None
    top = rows[0]
    return (float(top["lat"]), float(top["lon"]), str(top.get("display_name") or token).split(",")[0])


def decode_polyline(encoded: str, *, precision: int = 6) -> List[Tuple[float, float]]:
    """Decode a Valhalla (precision=6) or OSRM/Google (precision=5) polyline."""
    scale = 10 ** precision
    coords: List[Tuple[float, float]] = []
    index = 0
    lat = 0
    lon = 0
    length = len(encoded)
    while index < length:
        for is_lon in (False, True):
            shift = 0
            result = 0
            while index < length:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if (result & 1) else (result >> 1)
            if is_lon:
                lon += delta
            else:
                lat += delta
        coords.append((lat / scale, lon / scale))
    return coords


def sample_route_points(points: Sequence[Tuple[float, float]], *, max_points: int = 80) -> List[Tuple[float, float, float]]:
    """Sample up to ``max_points`` evenly spaced ``(lat, lon, route_fraction)`` tuples."""
    if not points:
        return []
    if len(points) == 1:
        return [(points[0][0], points[0][1], 0.0)]
    count = min(max(2, max_points), len(points))
    out: List[Tuple[float, float, float]] = []
    last = len(points) - 1
    for i in range(count):
        frac = i / (count - 1)
        idx = round(frac * last)
        lat, lon = points[idx]
        out.append((lat, lon, frac))
    return out


def route_waypoints(coords: Sequence[Tuple[float, float]], *, timeout: int = 15) -> Tuple[float, List[Tuple[float, float]]]:
    """Compute ``(duration_seconds, polyline_points)`` via Valhalla with OSRM fallback."""
    if len(coords) < 2:
        raise ValueError("At least two route waypoints are required")
    try:
        body = {
            "locations": [{"lat": lat, "lon": lon} for lat, lon in coords],
            "costing": "auto",
        }
        resp = requests.post(
            VALHALLA_URL,
            json=body,
            headers={"User-Agent": "SoulSync/3.7"},
            timeout=timeout,
        )
        if resp.status_code == 200:
            trip = (resp.json() or {}).get("trip") or {}
            duration_s = float((trip.get("summary") or {}).get("time") or 0.0)
            pts: List[Tuple[float, float]] = []
            for leg in trip.get("legs") or []:
                shape = leg.get("shape") or ""
                if shape:
                    pts.extend(decode_polyline(shape, precision=6))
            if duration_s > 0 and pts:
                return duration_s, pts
    except requests.RequestException as exc:
        logger.debug("Valhalla route failed, trying OSRM: %s", exc)

    coord_str = ";".join(f"{lon:.5f},{lat:.5f}" for lat, lon in coords)
    resp = requests.get(
        f"{OSRM_URL}/{coord_str}",
        params={"overview": "full", "geometries": "polyline"},
        headers={"User-Agent": "SoulSync/3.7"},
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Route lookup failed (HTTP {resp.status_code})")
    routes = (resp.json() or {}).get("routes") or []
    if not routes:
        raise RuntimeError("No driving route found between waypoints")
    best = routes[0]
    return float(best.get("duration") or 0.0), decode_polyline(str(best.get("geometry") or ""), precision=5)


def schedule_road_trip(
    candidates: Sequence[RoadTripCandidate],
    drive_duration_s: float,
    *,
    max_tracks: int = 200,
) -> List[RoadTripCandidate]:
    """Greedy cost-function scheduler matching tracks to route progress and total drive length.

    Walks from ``elapsed = 0`` to ``drive_duration_s``. At each step picks the
    unused track minimizing route-position lag + artist-repeat penalty + end-of-
    drive overshoot penalty (landing cleanly within ~1-2 minutes of the drive).
    """
    target_s = max(60.0, float(drive_duration_s or 0.0))
    pool = [c for c in candidates if c.title and c.artist and c.duration_s > 15.0]
    if not pool:
        return []

    chosen: List[RoadTripCandidate] = []
    used_indices: set[int] = set()
    used_titles: set[tuple[str, str]] = set()
    artist_counts: Dict[str, int] = {}
    elapsed = 0.0

    while len(chosen) < max_tracks and elapsed < target_s - 45.0:
        remaining = target_s - elapsed
        progress = min(1.0, elapsed / target_s)
        best_idx = -1
        best_cost = math.inf

        for idx, cand in enumerate(pool):
            if idx in used_indices:
                continue
            key = (cand.artist.lower(), cand.title.lower())
            if key in used_titles:
                continue
            # Distance between where the song belongs along the drive and current progress
            route_dist = abs(cand.route_fraction - progress)
            repeat_penalty = artist_counts.get(cand.artist.lower(), 0) * 0.45
            pop_bonus = -0.15 * max(0.0, min(1.0, cand.popularity))
            # In the final 10 minutes, strongly favor a track that lands right at arrival
            end_penalty = 0.0
            if remaining <= 600.0:
                delta = abs(remaining - cand.duration_s)
                overshoot = max(0.0, cand.duration_s - remaining)
                end_penalty = (delta / 180.0) + (overshoot / 60.0)
            elif cand.duration_s > remaining + 120.0:
                end_penalty = 2.0

            cost = route_dist + repeat_penalty + pop_bonus + end_penalty
            if cost < best_cost:
                best_cost = cost
                best_idx = idx

        if best_idx < 0:
            break
        picked = pool[best_idx]
        # Stop if adding this track would wildly overshoot a short remaining window
        if chosen and elapsed + picked.duration_s > target_s + 180.0 and remaining < 120.0:
            break
        used_indices.add(best_idx)
        used_titles.add((picked.artist.lower(), picked.title.lower()))
        artist_counts[picked.artist.lower()] = artist_counts.get(picked.artist.lower(), 0) + 1
        chosen.append(picked)
        elapsed += picked.duration_s

    return chosen


def _wikidata_artists_along_route(
    sampled: Sequence[Tuple[float, float, float]], *, timeout: int = 15,
) -> List[Dict[str, Any]]:
    """Query Wikidata SPARQL for towns (pop >= 1,000) and local artists near sampled points."""
    if not sampled:
        return []
    # Stride to at most 12 anchor centers to keep the SPARQL query fast and polite.
    step = max(1, len(sampled) // 12)
    anchors = list(sampled[::step])[:12]
    values = " ".join(f'("Point({lon:.4f} {lat:.4f})"^^geo:wktLiteral {frac:.3f})' for lat, lon, frac in anchors)
    sparql = f"""
    SELECT DISTINCT ?artistLabel ?mbid ?placeLabel ?frac WHERE {{
      VALUES (?center ?frac) {{ {values} }}
      SERVICE wikibase:around {{
        ?place wdt:P625 ?loc .
        bd:serviceParam wikibase:center ?center .
        bd:serviceParam wikibase:radius "15" .
      }}
      ?place wdt:P1082 ?pop . FILTER(?pop >= 1000)
      ?artist (wdt:P740|wdt:P19) ?place ;
              wdt:P434 ?mbid .
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en" . }}
    }} LIMIT 120
    """
    try:
        resp = requests.get(
            WIKIDATA_SPARQL_URL,
            params={"query": sparql, "format": "json"},
            headers={"Accept": "application/sparql-results+json", "User-Agent": "SoulSync/3.7"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return []
        bindings = ((resp.json() or {}).get("results") or {}).get("bindings") or []
    except requests.RequestException as exc:
        logger.debug("Wikidata road-trip query failed: %s", exc)
        return []

    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for row in bindings:
        mbid = str((row.get("mbid") or {}).get("value") or "").strip()
        name = str((row.get("artistLabel") or {}).get("value") or "").strip()
        place = str((row.get("placeLabel") or {}).get("value") or "").strip()
        if not mbid or not name or mbid in seen:
            continue
        seen.add(mbid)
        try:
            frac = float((row.get("frac") or {}).get("value") or 0.5)
        except ValueError:
            frac = 0.5
        out.append({"artist": name, "artist_mbid": mbid, "place": place, "route_fraction": frac})
    return out


def _top_recordings_for_artist(artist_mbid: str, *, limit: int = 3, timeout: int = 8) -> List[Dict[str, Any]]:
    try:
        resp = requests.get(
            "https://musicbrainz.org/ws/2/recording",
            params={"artist": artist_mbid, "limit": limit, "fmt": "json"},
            headers={"Accept": "application/json", "User-Agent": "SoulSync/3.7"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return []
        return (resp.json() or {}).get("recordings") or []
    except requests.RequestException:
        return []


def build_road_trip_playlist(maps_url: str) -> Dict[str, Any]:
    """End-to-end Road Trip builder from a Google Maps directions link."""
    expanded = expand_short_maps_url(maps_url)
    tokens = parse_google_maps_waypoints(expanded)
    if len(tokens) < 2:
        raise ValueError("Paste a Google Maps directions link with a start and destination")

    geocoded: List[Tuple[float, float, str]] = []
    for tok in tokens[:8]:
        pt = _geocode_waypoint(tok)
        if pt:
            geocoded.append(pt)
    if len(geocoded) < 2:
        raise ValueError("Could not geocode the route start and destination")

    duration_s, poly = route_waypoints([(lat, lon) for lat, lon, _ in geocoded])
    sampled = sample_route_points(poly, max_points=80)
    local_artists = _wikidata_artists_along_route(sampled)

    candidates: List[RoadTripCandidate] = []
    for item in local_artists[:30]:
        recs = _top_recordings_for_artist(item["artist_mbid"], limit=2)
        for rec in recs:
            title = str(rec.get("title") or "").strip()
            length_ms = int(rec.get("length") or 210_000)
            if not title:
                continue
            candidates.append(RoadTripCandidate(
                title=title,
                artist=item["artist"],
                duration_s=max(30.0, length_ms / 1000.0),
                route_fraction=item["route_fraction"],
                place=item["place"],
                reason=f"From {item['place']}" if item["place"] else "Along your route",
                recording_mbid=str(rec.get("id") or ""),
                artist_mbid=item["artist_mbid"],
            ))

    scheduled = schedule_road_trip(candidates, duration_s)
    origin_label = geocoded[0][2]
    dest_label = geocoded[-1][2]
    mins = max(1, round(duration_s / 60.0))
    return {
        "name": f"Road Trip: {origin_label} → {dest_label}",
        "description": f"Drive-matched playlist ({mins} min) across {len({c.place for c in scheduled if c.place})} towns along your route.",
        "duration_s": round(duration_s),
        "origin": origin_label,
        "destination": dest_label,
        "source_url": expanded,
        "tracks": [
            {
                "title": c.title,
                "artist": c.artist,
                "duration_ms": int(round(c.duration_s * 1000)),
                "recording_mbid": c.recording_mbid,
                "artist_mbid": c.artist_mbid,
                "place": c.place,
                "reason": c.reason,
            }
            for c in scheduled
        ],
    }
