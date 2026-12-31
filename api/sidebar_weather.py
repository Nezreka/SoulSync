"""Sidebar weather: Open-Meteo fetch, 30-minute cache, /api/weather endpoints.

Opt-in and purely additive. A blank/absent ``weather.location`` means the
feature is off; GET then returns ``snapshot: null`` / ``scene: null`` and the
sidebar renders nothing.

Whose weather (#2163): every request answers for the profile asking.
- Admins read and change the install's weather, the config keys below. On a
  single-admin install with no login/PIN ``get_current_profile_id()`` is 1,
  so nothing changes there.
- Everyone else has their own: the same keys, kept per profile in the
  database (``_ProfileWeather``). A member with no location of their own sees
  no weather line at all, never the admin's place, temperature or clock.
  Their PUTs only ever write their own copy.
- A request with no profile (signed out, locked) gets the feature-off
  payload and may not write.

Config keys (dot-notation via ConfigManager):
- ``weather.location`` — raw user string (zip or city). Blank = feature off.
- ``weather.location_name`` / ``weather.latitude`` / ``weather.longitude`` /
  ``weather.country_code`` — from the one-time geocode at set-time.
- ``weather.enabled`` — bool, default True. Master toggle.
- ``weather.use_celsius`` — bool. Auto-set from the geocode country
  (US -> False i.e. degF, everything else -> True i.e. degC); the user can
  flip it afterwards via ``PUT /api/weather/units`` without it being
  re-derived until the location is set again.

Snapshot numeric guarantee:
- ``current.temp`` is always an int. A null current temperature fails the
  whole fetch — the caller falls back to stale/null instead of serving a
  half-null payload.
- Every ``daily`` row carries non-null ``temp_max``/``temp_min``/
  ``weather_code``. Provider rows missing any of those are dropped, so
  ``daily`` may hold fewer than 3 rows.
- ``current.weather_code``, ``current.wind_speed`` and ``precip_probability``
  may still be null when the provider omits them; consumers degrade
  gracefully (unknown condition text, wind treated as calm).
- The cached snapshot keeps the RAW wind speed so the wind-scene threshold
  compares the unrounded value; the JSON response rounds ``wind_speed`` for
  display only.

Stale-serving rule: a stale snapshot is served only when it matches the
currently selected units AND the currently configured coordinates — never a
foreign-units or foreign-location snapshot under the current label.

Threading: ``_cache_lock`` guards only the in-memory ``_cache`` dict and is
never held across disk or network I/O. Slow paths re-check the cache after
re-acquiring the lock, since another thread may have refreshed meanwhile.

Privacy: the JSON responses round latitude/longitude to 2 decimals (~1 km);
the frontend only ever shows the location name. Full precision stays in the
config and sidecar for refetching.

Persistence: the forecast snapshot lives in a small sidecar JSON file next
to the app config (``sidebar_weather_snapshot.json``) — NOT in the main
config — so the 30-minute refresh cadence never rewrites the whole app
config, and restarts keep the last snapshot + its units/coords. That file
is the install's (the admin's) only. Members' snapshots live in a small
in-memory cache keyed by units + coords, so the install's entry is never
replaced by someone else's town.

Failure posture: all Open-Meteo HTTP has a 10s timeout. A failed refresh
serves the stale snapshot when one exists, otherwise ``snapshot: null`` —
weather never 500s the sidebar.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import requests
from flask import Blueprint, jsonify, request

from core.connect.device_access import device_playback

from utils.logging_config import get_logger
from core.permissions import signed_in
from core.security_i18n import weather_text as _wt

logger = get_logger("api.sidebar_weather")

bp = Blueprint("sidebar_weather", __name__)

# Injected by configure() at boot.
config_manager = None
get_database = None

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HTTP_TIMEOUT = 10  # seconds, on every Open-Meteo call
CACHE_TTL_SECONDS = 30 * 60  # lazy 30-min refresh on GET; no scheduler
WIND_SCENE_MPH = 15  # >= 15 mph + no precip -> wind scene
SNAPSHOT_FILENAME = "sidebar_weather_snapshot.json"

# WMO weather_code -> scene. Precipitation wins over wind: the wind scene only
# applies when the code is NOT in the rain/snow sets.
_RAIN_CODES = frozenset(
    {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
)
_SNOW_CODES = frozenset({71, 73, 75, 77, 85, 86})
# 0/1/2/3 + fog (45/48) -> "clear" scene (client renders cloud wisps).

_CONDITION_TEXT = {
    0: ("conditions.clearSky", "Clear sky"),
    1: ("conditions.mainlyClear", "Mainly clear"),
    2: ("conditions.partlyCloudy", "Partly cloudy"),
    3: ("conditions.overcast", "Overcast"),
    45: ("conditions.fog", "Fog"),
    48: ("conditions.depositingRimeFog", "Depositing rime fog"),
    51: ("conditions.lightDrizzle", "Light drizzle"),
    53: ("conditions.drizzle", "Drizzle"),
    55: ("conditions.denseDrizzle", "Dense drizzle"),
    56: ("conditions.lightFreezingDrizzle", "Light freezing drizzle"),
    57: ("conditions.denseFreezingDrizzle", "Dense freezing drizzle"),
    61: ("conditions.slightRain", "Slight rain"),
    63: ("conditions.rain", "Rain"),
    65: ("conditions.heavyRain", "Heavy rain"),
    66: ("conditions.lightFreezingRain", "Light freezing rain"),
    67: ("conditions.heavyFreezingRain", "Heavy freezing rain"),
    71: ("conditions.slightSnow", "Slight snow"),
    73: ("conditions.snow", "Snow"),
    75: ("conditions.heavySnow", "Heavy snow"),
    77: ("conditions.snowGrains", "Snow grains"),
    80: ("conditions.slightRainShowers", "Slight rain showers"),
    81: ("conditions.rainShowers", "Rain showers"),
    82: ("conditions.violentRainShowers", "Violent rain showers"),
    85: ("conditions.slightSnowShowers", "Slight snow showers"),
    86: ("conditions.heavySnowShowers", "Heavy snow showers"),
    95: ("conditions.thunderstorm", "Thunderstorm"),
    96: ("conditions.thunderstormSlightHail", "Thunderstorm with slight hail"),
    99: ("conditions.thunderstormHeavyHail", "Thunderstorm with heavy hail"),
}

# In-memory cache: {"snapshot": dict|None, "units": str|None,
#                   "latitude": float|None, "longitude": float|None}.
# The sidecar file is the durable copy; memory is just the hot path.
_cache = {"snapshot": None, "units": None, "latitude": None, "longitude": None}
_cache_lock = threading.Lock()

# members' snapshots (#2163): {(units, lat, lon): entry}, memory only, the
# oldest dropped past the cap. weather is public data per place, so two
# members in one town share an entry.
_member_cache: "OrderedDict[tuple, dict]" = OrderedDict()
MEMBER_CACHE_MAX = 64


def configure(*, config_manager, get_database=None):
    globals()["config_manager"] = config_manager
    globals()["get_database"] = get_database


def _db():
    if get_database is not None:
        return get_database()
    from database.music_database import get_database as _default
    return _default()


class _ProfileWeather:
    """a member's own weather settings (#2163), the same dot keys as the
    install config so every helper reads either one. kept as one json row in
    the database metadata table, no schema change."""

    def __init__(self, db, profile_id):
        self._db = db
        self._key = f"weather_profile:{int(profile_id)}"
        self._data = None
        self._batching = False

    def _load(self):
        if self._data is None:
            try:
                raw = self._db.get_metadata(self._key)
                data = json.loads(raw) if raw else {}
            except Exception as exc:  # noqa: BLE001 - unreadable reads as unset
                logger.debug("sidebar weather: profile settings unreadable: %s", exc)
                data = {}
            self._data = data if isinstance(data, dict) else {}
        return self._data

    @staticmethod
    def _field(key):
        return key[len("weather."):] if key.startswith("weather.") else key

    def get(self, key, default=None):
        return self._load().get(self._field(key), default)

    def set(self, key, value):
        self._load()[self._field(key)] = value
        if not self._batching:
            self._save()

    def _save(self):
        self._db.set_metadata(self._key, json.dumps(self._load()))

    @contextmanager
    def batch(self):
        self._batching = True
        try:
            yield
        finally:
            self._batching = False
            self._save()


def _viewer_settings():
    """(settings, shared) for this request: an admin gets the install config
    (shared=True), anyone else their own copy, a request with no profile
    (None, False)."""
    from core import profile_context
    if profile_context.is_admin_request():
        return config_manager, True
    pid = profile_context.get_current_profile_id()
    if pid is None:
        return None, False
    try:
        return _ProfileWeather(_db(), int(pid)), False
    except (TypeError, ValueError):
        return None, False


def forget_profile(db, profile_id):
    """a deleted profile's weather goes with it"""
    try:
        db.delete_metadata(f"weather_profile:{int(profile_id)}")
    except Exception as exc:  # noqa: BLE001 - a leftover row is harmless
        logger.debug("sidebar weather: forget %s failed: %s", profile_id, exc)


def create_blueprint():
    return bp


# ---------------------------------------------------------------------------
# pure helpers (no I/O) — the units tests pin these directly
# ---------------------------------------------------------------------------

def scene_for(weather_code, wind_mph):
    """WMO code + wind speed (mph) -> 'rain' | 'snow' | 'wind' | 'clear'.

    Precipitation wins over wind: a rainy code with 40 mph wind is still
    'rain'. Unknown codes fall through to 'clear' (or 'wind' when gusty).
    """
    try:
        code = int(weather_code)
    except (TypeError, ValueError):
        code = None
    if code in _RAIN_CODES:
        return "rain"
    if code in _SNOW_CODES:
        return "snow"
    try:
        wind = float(wind_mph or 0)
    except (TypeError, ValueError):
        wind = 0.0
    if wind >= WIND_SCENE_MPH:
        return "wind"
    return "clear"


def condition_text(weather_code):
    """Human condition string for a WMO weather code."""
    try:
        code = int(weather_code)
    except (TypeError, ValueError):
        return _wt('conditions.unknown', 'Unknown')
    leaf, fallback = _CONDITION_TEXT.get(code, ('conditions.unknown', 'Unknown'))
    return _wt(leaf, fallback)


def _utcnow():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Open-Meteo HTTP
# ---------------------------------------------------------------------------

def _http_get_json(url, params):
    """One GET with a 10s timeout; raises on network/HTTP/JSON failure."""
    resp = requests.get(
        url,
        params=params,
        timeout=HTTP_TIMEOUT,
        headers={"User-Agent": "SoulSyncSidebarWeather/1.0"},
    )
    resp.raise_for_status()
    return resp.json()


def geocode_location(query):
    """Resolve a zip/city string once, at set-time.

    Returns {"name", "latitude", "longitude", "country_code"} or None when the
    geocoder finds nothing / returns garbage. Raises on transport failure.
    """
    data = _http_get_json(GEOCODE_URL, {"name": query, "count": 1, "format": "json"})
    results = (data or {}).get("results") or []
    if not results:
        return None
    first = results[0]
    try:
        lat = float(first["latitude"])
        lon = float(first["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    name = str(first.get("name") or query)
    country = str(first.get("country_code") or "").upper() or None
    return {"name": name, "latitude": lat, "longitude": lon, "country_code": country}


def _round_or_none(value):
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _float_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fetch_snapshot(latitude, longitude, use_celsius):
    """Fetch the 3-day forecast snapshot. Raises on any failure.

    Numeric guarantee (see module docstring): ``current["temp"]`` is always
    an int — a null temperature fails the whole fetch; ``daily`` rows
    missing temp_max/temp_min/weather_code are dropped. The cached
    ``wind_speed`` stays RAW so the scene threshold compares the unrounded
    value (rounding happens in the wire copy only).
    """
    data = _http_get_json(
        FORECAST_URL,
        {
            "latitude": latitude,
            "longitude": longitude,
            # the scene reads the sky as it is: wind direction and gusts
            # shape the wind, cloud cover the clouds, is_day day or night,
            # precipitation how hard it falls, sunrise/sunset the glow
            "current": "temperature_2m,weather_code,wind_speed_10m,"
                       "wind_direction_10m,wind_gusts_10m,is_day,cloud_cover,"
                       "precipitation",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max,sunrise,sunset",
            "temperature_unit": "celsius" if use_celsius else "fahrenheit",
            "wind_speed_unit": "mph",
            "timezone": "auto",
            "forecast_days": 3,
        },
    )
    current = (data or {}).get("current") or {}
    daily = (data or {}).get("daily") or {}

    temp = _round_or_none(current.get("temperature_2m"))
    if temp is None:
        # A snapshot without a current temperature is useless to the
        # sidebar; fail the fetch so the caller falls back to stale/null
        # instead of serving a half-null payload.
        raise ValueError("forecast response has no current temperature_2m")
    code = _round_or_none(current.get("weather_code"))
    wind = _float_or_none(current.get("wind_speed_10m"))
    is_day = current.get("is_day")
    is_day = None if is_day is None else bool(_round_or_none(is_day))

    dates = daily.get("time") or []
    codes = daily.get("weather_code") or []
    tmaxs = daily.get("temperature_2m_max") or []
    tmins = daily.get("temperature_2m_min") or []
    precips = daily.get("precipitation_probability_max") or []
    sunrises = daily.get("sunrise") or []
    sunsets = daily.get("sunset") or []
    days = []
    for i in range(min(3, len(dates))):
        tmax = _round_or_none(tmaxs[i]) if i < len(tmaxs) else None
        tmin = _round_or_none(tmins[i]) if i < len(tmins) else None
        dcode = _round_or_none(codes[i]) if i < len(codes) else None
        if tmax is None or tmin is None or dcode is None:
            continue  # incomplete provider row: never serve a half-null day
        days.append(
            {
                "date": str(dates[i]),
                "temp_max": tmax,
                "temp_min": tmin,
                "weather_code": dcode,
                "condition": condition_text(dcode),
                "precip_probability": (
                    _round_or_none(precips[i]) if i < len(precips) else None
                ),
                # location-local ISO times ("2026-10-06T07:14"), no offset
                "sunrise": str(sunrises[i]) if i < len(sunrises) and sunrises[i] else None,
                "sunset": str(sunsets[i]) if i < len(sunsets) and sunsets[i] else None,
            }
        )

    try:
        offset = int(data.get("utc_offset_seconds") or 0)
    except (TypeError, ValueError):
        offset = 0
    return {
        "fetched_at": _utcnow().isoformat(),
        "utc_offset_seconds": offset,
        "current": {
            "temp": temp,
            "weather_code": code,
            "condition": condition_text(code),
            "wind_speed": wind,  # raw float; the wire copy rounds it
            "wind_gusts": _float_or_none(current.get("wind_gusts_10m")),
            # meteorological: the direction the wind blows FROM, degrees
            "wind_direction": _float_or_none(current.get("wind_direction_10m")),
            "is_day": is_day,
            "cloud_cover": _float_or_none(current.get("cloud_cover")),
            "precipitation": _float_or_none(current.get("precipitation")),
        },
        "daily": days,
    }


# ---------------------------------------------------------------------------
# config + sidecar persistence
# ---------------------------------------------------------------------------

def _snapshot_path():
    base = getattr(config_manager, "config_path", None)
    directory = Path(base).parent if base else Path("config")
    return directory / SNAPSHOT_FILENAME


def _load_sidecar():
    try:
        with open(_snapshot_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("snapshot"), dict):
        return None
    return data


def _save_sidecar(snapshot, units, latitude, longitude):
    try:
        _snapshot_path().parent.mkdir(parents=True, exist_ok=True)
        with open(_snapshot_path(), "w", encoding="utf-8") as fh:
            json.dump(
                {"snapshot": snapshot, "units": units,
                 "latitude": latitude, "longitude": longitude},
                fh,
            )
    except OSError as exc:
        # best-effort: a failed sidecar write must not break the request
        logger.warning("sidebar weather: could not persist snapshot: %s", exc)


def _use_celsius(cfg=None):
    """False for US locations (degF), True elsewhere; default False unset."""
    cfg = config_manager if cfg is None else cfg
    value = cfg.get("weather.use_celsius", None)
    if value is None:
        return False
    return bool(value)


def _location_payload(cfg=None):
    """Configured location block, or None when the feature is off."""
    cfg = config_manager if cfg is None else cfg
    query = (cfg.get("weather.location", "") or "").strip()
    if not query:
        return None
    try:
        lat = float(cfg.get("weather.latitude"))
        lon = float(cfg.get("weather.longitude"))
    except (TypeError, ValueError):
        return None
    return {
        "query": query,
        "name": cfg.get("weather.location_name") or query,
        "latitude": lat,
        "longitude": lon,
        "country_code": cfg.get("weather.country_code"),
    }


def _snapshot_age_seconds(snapshot):
    try:
        fetched = datetime.fromisoformat(snapshot["fetched_at"])
    except (KeyError, TypeError, ValueError):
        return float("inf")
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    return (_utcnow() - fetched).total_seconds()


def _entry_matches(entry, units, latitude, longitude):
    """Identity check for a cache entry: same units AND same coords.

    Freshness is deliberately NOT checked — the stale fallback in
    ``_get_snapshot`` uses this so a stale snapshot is only ever served when
    it is in the currently selected units and for the currently configured
    coordinates. A snapshot in the wrong units or for a previous location
    is never served under the current label.
    """
    entry = entry or {}
    if not isinstance(entry.get("snapshot"), dict):
        return False
    return (entry.get("units") == units
            and entry.get("latitude") == latitude
            and entry.get("longitude") == longitude)


def _entry_usable(entry, units, latitude, longitude):
    """A cached snapshot is usable only if fresh AND matching units+coords."""
    if not _entry_matches(entry, units, latitude, longitude):
        return False
    return _snapshot_age_seconds(entry["snapshot"]) < CACHE_TTL_SECONDS


def _member_key(units, latitude, longitude):
    return (units, round(float(latitude), 4), round(float(longitude), 4))


def _remember_member_snapshot(snapshot, units, latitude, longitude):
    key = _member_key(units, latitude, longitude)
    with _cache_lock:
        _member_cache[key] = {"snapshot": snapshot, "units": units,
                              "latitude": latitude, "longitude": longitude}
        _member_cache.move_to_end(key)
        while len(_member_cache) > MEMBER_CACHE_MAX:
            _member_cache.popitem(last=False)


def _get_member_snapshot(location, units):
    """a member's snapshot: the shared install entry and sidecar are never
    read or written here. fresh cached, else refresh, else the stale entry
    for these coords+units, else None. Never raises."""
    latitude = location["latitude"]
    longitude = location["longitude"]
    key = _member_key(units, latitude, longitude)
    with _cache_lock:
        entry = dict(_member_cache.get(key) or {})
    if _entry_usable(entry, units, latitude, longitude):
        return entry["snapshot"]
    try:
        snapshot = fetch_snapshot(latitude, longitude, units == "celsius")
    except Exception as exc:  # noqa: BLE001 — any failure serves stale/null
        logger.warning("sidebar weather: profile forecast refresh failed: %s", exc)
        return entry["snapshot"] if _entry_matches(entry, units, latitude, longitude) else None
    _remember_member_snapshot(snapshot, units, latitude, longitude)
    return snapshot


def _get_snapshot(location):
    """Fresh-enough cached snapshot, else refresh; stale on failure; None if
    nothing is available. Never raises.

    Threading: ``_cache_lock`` is only ever held for the in-memory dict
    read/mutation — never across the sidecar disk read or the network
    fetch. After each slow step the cache is re-checked under the lock,
    since another thread may have refreshed it meanwhile.
    """
    latitude = location["latitude"]
    longitude = location["longitude"]
    units = "celsius" if _use_celsius() else "fahrenheit"

    with _cache_lock:
        if _entry_usable(_cache, units, latitude, longitude):
            return _cache["snapshot"]
        # Copy for the stale fallback below; the lock is released before
        # any disk or network I/O happens.
        mem_entry = dict(_cache)

    # Disk I/O outside the lock.
    sidecar = _load_sidecar()
    if _entry_usable(sidecar, units, latitude, longitude):
        with _cache_lock:
            # Another thread may have refreshed while we read the disk.
            if _entry_usable(_cache, units, latitude, longitude):
                return _cache["snapshot"]
            _cache.update(sidecar)
            return sidecar["snapshot"]

    # Network I/O outside the lock.
    try:
        snapshot = fetch_snapshot(latitude, longitude, units == "celsius")
    except Exception as exc:  # noqa: BLE001 — any failure serves stale/null
        logger.warning("sidebar weather: forecast refresh failed: %s", exc)
        # Stale fallback: only a snapshot matching the current units+coords
        # may be served — never foreign-units or foreign-location data.
        for entry in (mem_entry, sidecar):
            if _entry_matches(entry, units, latitude, longitude):
                return entry["snapshot"]
        return None

    with _cache_lock:
        # Another thread may have refreshed while we were fetching; prefer
        # the fresh entry instead of a redundant sidecar write.
        if _entry_usable(_cache, units, latitude, longitude):
            return _cache["snapshot"]
        _cache.update({"snapshot": snapshot, "units": units,
                       "latitude": latitude, "longitude": longitude})
    _save_sidecar(snapshot, units, latitude, longitude)
    return snapshot


def _clear_cached_snapshot():
    with _cache_lock:
        _cache.update(
            {"snapshot": None, "units": None, "latitude": None, "longitude": None}
        )
    try:
        _snapshot_path().unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("sidebar weather: could not clear snapshot file: %s", exc)


def _public_location(location):
    """Wire copy of the location block with coords rounded to 2 decimals.

    ~1 km precision is plenty: the frontend only ever shows the name. Full
    precision stays in the config and sidecar for refetching.
    """
    if not location:
        return None
    public = dict(location)
    public["latitude"] = round(location["latitude"], 2)
    public["longitude"] = round(location["longitude"], 2)
    return public


def _display_snapshot(snapshot):
    """Wire copy of a cached snapshot with display rounding applied.

    The cache keeps the raw wind speed so scene_for() compares the
    unrounded value against the wind threshold; only this wire copy rounds
    it for display.
    """
    current = dict(snapshot.get("current") or {})
    current["wind_speed"] = _round_or_none(current.get("wind_speed"))
    return {
        "fetched_at": snapshot.get("fetched_at"),
        "utc_offset_seconds": snapshot.get("utc_offset_seconds"),
        "current": current,
        "daily": [dict(day) for day in (snapshot.get("daily") or [])],
    }


def _off_payload():
    """what a request with no profile gets: the feature off, nothing else"""
    return {"success": True, "enabled": False, "location": None,
            "units": "fahrenheit", "snapshot": None, "scene": None,
            "holidays": False, "own": False}


def _weather_payload(cfg=None, shared=True):
    """the weather for these settings. shared=True is the install's (the
    admin's) and uses its cache + sidecar; a member's own uses theirs."""
    cfg = config_manager if cfg is None else cfg
    enabled = bool(cfg.get("weather.enabled", True))
    location = _location_payload(cfg)
    units = "celsius" if _use_celsius(cfg) else "fahrenheit"
    snapshot = None
    scene = None
    if enabled and location:
        snapshot = _get_snapshot(location) if shared else _get_member_snapshot(location, units)
        if snapshot:
            current = snapshot.get("current") or {}
            # Raw wind: the >= 15 mph threshold compares the unrounded
            # value, so 14.9 mph stays "clear" even though it displays
            # as 15 mph.
            scene = scene_for(current.get("weather_code"),
                              current.get("wind_speed"))
            snapshot = _display_snapshot(snapshot)
    return {
        "success": True,
        "enabled": enabled,
        "location": _public_location(location),
        "units": units,
        "snapshot": snapshot,
        "scene": scene,
        # holiday decorations in the sidebar, on unless turned off
        "holidays": bool(cfg.get("weather.holidays", True)),
        # a member's own weather, not the install's (#2163)
        "own": not shared,
    }


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------

@bp.route("/api/weather", methods=["GET"])
@signed_in
# the app's sidebar paints the same sky (read only, the profile's own weather)
@device_playback
def get_weather():
    # the asking profile's weather (#2163): the install's for an admin, their
    # own for anyone else, off with no profile
    cfg, shared = _viewer_settings()
    if cfg is None:
        return jsonify(_off_payload())
    if not shared and _device_on_an_admin_profile():
        # a paired tv or phone is never an admin (it can't change settings), so
        # the admin's own profile read as a member with no town: the app's
        # sidebar never had a sky. reading the install's weather is safe here,
        # this route only reads and devices can't call the ones that write
        cfg, shared = config_manager, True
    if not shared and _uses_household(cfg):
        return jsonify({**_weather_payload(config_manager, True), "own": False, "household": True})
    payload = _weather_payload(cfg, shared)
    if shared:
        payload["share_household"] = bool(config_manager.get(SHARE_KEY, False))
    return jsonify(payload)


def _device_on_an_admin_profile():
    """a paired device signed in to an admin profile (profile 1, or is_admin)"""
    from flask import g
    try:
        if not getattr(g, "device_auth", False):
            return False
        pid = getattr(g, "profile_id", None)
    except RuntimeError:
        return False
    if pid is None:
        return False
    try:
        if int(pid) == 1:
            return True
        from core.profile_context import is_admin_profile
        return bool(is_admin_profile(int(pid)))
    except Exception:  # noqa: BLE001 - unreadable reads as not an admin
        return False


# a household (kids, a guest, a partner) sits under one sky, a server of
# members around the world doesn't (#2163). off unless the admin turns it on:
# then a member who never set a town of their own reads the install's.
SHARE_KEY = "weather.share_household"


def _uses_household(member_cfg):
    """a member with no town of their own, on an install that shares its weather"""
    if not bool(config_manager.get(SHARE_KEY, False)):
        return False
    if _location_payload(config_manager) is None:
        return False
    return _location_payload(member_cfg) is None


@bp.route("/api/weather/here", methods=["GET"])
@signed_in
# a phone's own spot (lat/lon in the query): the sky where you are, not home
@device_playback
def get_weather_here():
    """weather for a point, for a phone that follows where it is. nothing is
    saved: the profile's town and the web sidebar stay home. the point is
    rounded to a tenth of a degree (about 11 km), so the server never keeps
    more than the town you're in, even in its cache. the profile's own
    switches (shown, holidays, units) still apply."""
    cfg, shared = _viewer_settings()
    if cfg is None:
        return jsonify(_off_payload())
    if not shared and _device_on_an_admin_profile():
        cfg, shared = config_manager, True
    try:
        lat = round(float(request.args.get("lat", "")), 1)
        lon = round(float(request.args.get("lon", "")), 1)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": _wt('errors.latLonRequired', "lat and lon are required")}), 400
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return jsonify({"success": False, "error": _wt('errors.latLonOutOfRange', "lat or lon is out of range")}), 400
    home = _location_payload(cfg) or (_location_payload(config_manager) if _uses_household(cfg) else None)
    units = "celsius" if _use_celsius(cfg) else "fahrenheit"
    enabled = bool(cfg.get("weather.enabled", True))
    snapshot = scene = None
    if enabled:
        snapshot = _get_member_snapshot({"latitude": lat, "longitude": lon}, units)
        if snapshot:
            current = snapshot.get("current") or {}
            scene = scene_for(current.get("weather_code"), current.get("wind_speed"))
            snapshot = _display_snapshot(snapshot)
    return jsonify({
        "success": True,
        "enabled": enabled,
        # no town name: only the point, and the home country for its holidays
        "location": {"latitude": lat, "longitude": lon, "here": True,
                     "country_code": (home or {}).get("country_code")},
        "units": units,
        "snapshot": snapshot,
        "scene": scene,
        "holidays": bool(cfg.get("weather.holidays", True)),
        "own": not shared,
    })


@bp.route("/api/weather/household", methods=["PUT"])
@signed_in
def put_weather_household():
    """the admin's switch: members without a town of their own see the household weather"""
    from core import profile_context
    if not profile_context.is_admin_request():
        return jsonify({"success": False, "error": _wt('errors.adminHouseholdOnly', "Only an admin can share the household weather")}), 403
    data = request.get_json(silent=True) or {}
    if "enabled" not in data:
        return jsonify({"success": False, "error": _wt('errors.enabledRequired', "enabled is required")}), 400
    enabled = bool(data["enabled"])
    config_manager.set(SHARE_KEY, enabled)
    return jsonify({"success": True, "share_household": enabled})


def _no_profile():
    return jsonify({"success": False, "error": _wt('errors.pickProfileFirst', "Pick a profile first")}), 403


@bp.route("/api/weather/location", methods=["PUT"])
@signed_in
def put_weather_location():
    cfg, shared = _viewer_settings()
    if cfg is None:
        return _no_profile()
    data = request.get_json(silent=True) or {}
    if "location" not in data:
        return jsonify({"success": False, "error": _wt('errors.locationRequired', "location is required")}), 400
    raw = data["location"]
    if not isinstance(raw, str):
        return jsonify({"success": False, "error": _wt('errors.locationString', "location must be a string")}), 400
    query = raw.strip()
    if not query:
        # empty string clears the location -> feature off
        _clear_location_config(cfg)
        if shared:
            # only the install's snapshot is the install's to drop
            _clear_cached_snapshot()
        return jsonify(_weather_payload(cfg, shared))

    try:
        geo = geocode_location(query)
    except requests.RequestException as exc:
        logger.warning("sidebar weather: geocode request failed for %r: %s", query, exc)
        return jsonify({"success": False,
                        "error": _wt('errors.geocodeUnreachable', "could not reach the geocoding service")}), 502
    except Exception as exc:  # noqa: BLE001 — never 500 on a lookup problem
        logger.warning("sidebar weather: geocode failed for %r: %s", query, exc)
        return jsonify({"success": False,
                        "error": _wt('errors.locationUnresolved', "could not resolve that location")}), 400
    if not geo:
        return jsonify({"success": False,
                        "error": _wt('errors.locationUnresolved', "could not resolve that location")}), 400

    # Capture the previous coords BEFORE overwriting the config: a failed
    # refresh must not wipe a good stale snapshot when the location is
    # effectively unchanged (see the except branch below).
    prev_location = _location_payload(cfg)
    prev_coords = (prev_location["latitude"], prev_location["longitude"]) \
        if prev_location else None

    # one config write: the units auto-derive from the geocoded country
    # (US -> degF, everything else -> degC); flippable afterwards.
    use_celsius = geo["country_code"] != "US"
    units = "celsius" if use_celsius else "fahrenheit"
    with cfg.batch():
        cfg.set("weather.location", query)
        cfg.set("weather.location_name", geo["name"])
        cfg.set("weather.latitude", geo["latitude"])
        cfg.set("weather.longitude", geo["longitude"])
        cfg.set("weather.country_code", geo["country_code"])
        cfg.set("weather.use_celsius", use_celsius)

    # refresh now so the response carries a live snapshot; a failed fetch
    # still leaves the location saved (stale snapshot preserved when the
    # coords are unchanged, otherwise snapshot: null).
    try:
        snapshot = fetch_snapshot(geo["latitude"], geo["longitude"],
                                  use_celsius)
    except Exception as exc:  # noqa: BLE001 — location saved, snapshot deferred
        logger.warning("sidebar weather: initial forecast fetch failed: %s", exc)
        # Only clear when the coords actually changed, or when the sidecar
        # holds nothing servable for these coords/units: a failed refresh
        # for unchanged coords preserves the stale snapshot. a member's
        # cache is keyed by coords, so it never needs clearing.
        if shared and ((prev_coords != (geo["latitude"], geo["longitude"]))
                       or not _entry_matches(_load_sidecar(), units,
                                             geo["latitude"], geo["longitude"])):
            _clear_cached_snapshot()
    else:
        if not shared:
            _remember_member_snapshot(snapshot, units, geo["latitude"], geo["longitude"])
            return jsonify(_weather_payload(cfg, shared))
        # Lock guards only the in-memory dict mutation; the sidecar write
        # (disk I/O) happens after the lock is released.
        with _cache_lock:
            _cache.update({"snapshot": snapshot, "units": units,
                           "latitude": geo["latitude"],
                           "longitude": geo["longitude"]})
        _save_sidecar(snapshot, units, geo["latitude"], geo["longitude"])
    return jsonify(_weather_payload(cfg, shared))


def _put_flag(key, field):
    """one on/off weather setting for the asking profile, or (response, code)"""
    cfg, _shared = _viewer_settings()
    if cfg is None:
        return _no_profile()
    data = request.get_json(silent=True) or {}
    if "enabled" not in data:
        return jsonify({"success": False, "error": _wt('errors.enabledRequired', "enabled is required")}), 400
    enabled = bool(data["enabled"])
    cfg.set(key, enabled)
    return jsonify({"success": True, field: enabled})


@bp.route("/api/weather/display", methods=["PUT"])
@signed_in
def put_weather_display():
    return _put_flag("weather.enabled", "enabled")


@bp.route("/api/weather/holidays", methods=["PUT"])
@signed_in
def put_weather_holidays():
    return _put_flag("weather.holidays", "holidays")


@bp.route("/api/weather/units", methods=["PUT"])
@signed_in
def put_weather_units():
    cfg, shared = _viewer_settings()
    if cfg is None:
        return _no_profile()
    data = request.get_json(silent=True) or {}
    if "use_celsius" not in data:
        return jsonify({"success": False, "error": _wt('errors.useCelsiusRequired', "use_celsius is required")}), 400
    use_celsius = bool(data["use_celsius"])
    cfg.set("weather.use_celsius", use_celsius)
    # the cached snapshot is in the old units -> next payload refreshes
    return jsonify(_weather_payload(cfg, shared))


def _clear_location_config(cfg=None):
    cfg = config_manager if cfg is None else cfg
    with cfg.batch():
        cfg.set("weather.location", "")
        cfg.set("weather.location_name", "")
        cfg.set("weather.latitude", None)
        cfg.set("weather.longitude", None)
        cfg.set("weather.country_code", None)
