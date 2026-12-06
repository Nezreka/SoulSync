"""Sidebar weather backend (api/sidebar_weather.py).

Pins: WMO code -> scene mapping (every group incl. boundaries), condition
text, geocode parsing, 30-min lazy cache refresh + stale-serving, and the
endpoint contracts (GET shape, PUT location save/clear, PUT display toggle,
PUT units, 400 on unresolvable location, US->F / else->C unit auto-detect).

HTTP is monkeypatched throughout — these tests never touch Open-Meteo.

Note: the design doc said tests/api/test_sidebar_weather.py, but the repo
has no tests/api/ directory; tests live flat in tests/, so this follows the
repo convention.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests
from flask import Flask

import api.sidebar_weather as sw

_ROOT = Path(sw.__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# fakes
# ---------------------------------------------------------------------------

class _FakeConfig:
    """Dot-notation get/set/batch + a config_path, like ConfigManager."""

    def __init__(self, tmp_path):
        self._data = {}
        self.config_path = tmp_path / "config.json"

    def get(self, key, default=None):
        node = self._data
        for part in key.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node

    def set(self, key, value):
        node = self._data
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    @contextmanager
    def batch(self):
        yield


_GEOCODE_US = {
    "results": [
        {"name": "Medford", "latitude": 42.3265, "longitude": -122.8756,
         "country_code": "US", "admin1": "Oregon"}
    ]
}
_GEOCODE_DE = {
    "results": [
        {"name": "Berlin", "latitude": 52.52, "longitude": 13.405,
         "country_code": "DE"}
    ]
}


def _forecast(current_code=1, wind=8.2, temp=68.4):
    return {
        "utc_offset_seconds": -25200,
        "current": {"temperature_2m": temp, "weather_code": current_code,
                    "wind_speed_10m": wind},
        "daily": {
            "time": ["2026-10-06", "2026-10-07", "2026-10-08"],
            "weather_code": [current_code, 2, 61],
            "temperature_2m_max": [70.1, 72.5, 65.0],
            "temperature_2m_min": [52.3, 54.0, 50.2],
            "precipitation_probability_max": [5, 10, 80],
        },
    }


def _fake_http(monkeypatch, geocode=_GEOCODE_US, forecast=None,
               fail_prefixes=()):
    """Monkeypatch sw._http_get_json; return the list of (url, params) calls."""
    forecast = _forecast() if forecast is None else forecast
    calls = []

    def _fake(url, params):
        calls.append((url, params))
        for prefix in fail_prefixes:
            if url.startswith(prefix):
                raise requests.ConnectionError("boom")
        if url.startswith(sw.GEOCODE_URL):
            return geocode
        if url.startswith(sw.FORECAST_URL):
            return forecast
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(sw, "_http_get_json", _fake)
    return calls


def _forecast_calls(calls):
    return [c for c in calls if c[0].startswith(sw.FORECAST_URL)]


@pytest.fixture
def cfg(tmp_path):
    fake = _FakeConfig(tmp_path)
    sw.configure(config_manager=fake)
    sw._cache.update(
        {"snapshot": None, "units": None, "latitude": None, "longitude": None}
    )
    return fake


@pytest.fixture
def client(cfg):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(sw.create_blueprint())
    return app.test_client()


def _put_location(client, monkeypatch, query="97501", **kw):
    calls = _fake_http(monkeypatch, **kw)
    resp = client.put("/api/weather/location", json={"location": query})
    return resp, calls


# ---------------------------------------------------------------------------
# WMO -> scene mapping
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("code", [51, 53, 55, 56, 57, 61, 63, 65, 66, 67,
                                  80, 81, 82, 95, 96, 99])
def test_scene_rain_group(code):
    assert sw.scene_for(code, 0) == "rain"


@pytest.mark.parametrize("code", [71, 73, 75, 77, 85, 86])
def test_scene_snow_group(code):
    assert sw.scene_for(code, 0) == "snow"


@pytest.mark.parametrize("code", [0, 1, 2, 3, 45, 48])
def test_scene_clear_group(code):
    assert sw.scene_for(code, 5) == "clear"


def test_scene_wind_boundary():
    # production-realistic shapes: scene_for compares the RAW wind float
    # against the threshold; rounding is display-only.
    assert sw.scene_for(1, 14.9) == "clear"
    assert sw.scene_for(1, 15.0) == "wind"
    assert sw.scene_for(1, 40.0) == "wind"


def test_scene_precip_wins_over_wind():
    assert sw.scene_for(61, 40) == "rain"
    assert sw.scene_for(71, 40) == "snow"
    assert sw.scene_for(95, 60) == "rain"


def test_scene_unknown_code_falls_back():
    assert sw.scene_for(999, 0) == "clear"
    assert sw.scene_for(None, 0) == "clear"
    assert sw.scene_for(999, 20) == "wind"


# ---------------------------------------------------------------------------
# condition text
# ---------------------------------------------------------------------------

def test_condition_text_groups():
    assert sw.condition_text(0) == "Clear sky"
    assert sw.condition_text(1) == "Mainly clear"
    assert sw.condition_text(2) == "Partly cloudy"
    assert sw.condition_text(3) == "Overcast"
    assert sw.condition_text(45) == "Fog"
    assert sw.condition_text(53) == "Drizzle"
    assert sw.condition_text(63) == "Rain"
    assert sw.condition_text(73) == "Snow"
    assert sw.condition_text(95) == "Thunderstorm"
    assert sw.condition_text(999) == "Unknown"
    assert sw.condition_text(None) == "Unknown"


# ---------------------------------------------------------------------------
# geocode parsing
# ---------------------------------------------------------------------------

def test_geocode_parses_first_result(cfg, monkeypatch):
    _fake_http(monkeypatch)
    geo = sw.geocode_location("97501")
    assert geo == {"name": "Medford", "latitude": 42.3265,
                   "longitude": -122.8756, "country_code": "US"}


@pytest.mark.parametrize("payload", [{}, {"results": []}, {"results": [{}]},
                                      {"results": [{"name": "x"}]}])
def test_geocode_unresolvable_returns_none(cfg, monkeypatch, payload):
    _fake_http(monkeypatch, geocode=payload)
    assert sw.geocode_location("nowhere") is None


def test_http_timeout_is_10s(monkeypatch):
    """Pin the timeout on the actual requests call, not the constant's value."""
    seen = {}

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {}

    def _fake_get(url, params=None, timeout=None, headers=None):
        seen["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr(sw.requests, "get", _fake_get)
    sw._http_get_json("https://example.test/forecast", {"a": "b"})
    assert seen["timeout"] == 10


# ---------------------------------------------------------------------------
# cache: 30-min refresh + stale serving
# ---------------------------------------------------------------------------

def test_get_serves_fresh_cache_without_refetch(client, monkeypatch):
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    assert len(_forecast_calls(calls)) == 1
    # second GET inside the 30-min window must not hit the network again
    resp = client.get("/api/weather")
    assert resp.status_code == 200
    assert len(_forecast_calls(calls)) == 1
    assert resp.get_json()["snapshot"] is not None


def test_get_refreshes_after_30_minutes(client, monkeypatch):
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    later = datetime.now(timezone.utc) + timedelta(minutes=31)
    monkeypatch.setattr(sw, "_utcnow", lambda: later)
    resp = client.get("/api/weather")
    assert resp.status_code == 200
    assert len(_forecast_calls(calls)) == 2


def test_get_serves_stale_snapshot_when_refresh_fails(client, monkeypatch):
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    fresh_fetched_at = resp.get_json()["snapshot"]["fetched_at"]
    # age the cache past the TTL and break the forecast endpoint
    later = datetime.now(timezone.utc) + timedelta(minutes=31)
    monkeypatch.setattr(sw, "_utcnow", lambda: later)
    monkeypatch.setattr(
        sw, "_http_get_json",
        lambda url, params: (_ for _ in ()).throw(
            requests.ConnectionError("down")) if url.startswith(sw.FORECAST_URL)
        else _GEOCODE_US,
    )
    resp = client.get("/api/weather")
    assert resp.status_code == 200
    body = resp.get_json()
    # stale snapshot served, never a 500
    assert body["snapshot"]["fetched_at"] == fresh_fetched_at
    assert body["scene"] == "clear"


def test_get_snapshot_null_when_no_cache_and_fetch_fails(client, monkeypatch):
    resp, calls = _put_location(client, monkeypatch,
                                fail_prefixes=(sw.FORECAST_URL,))
    # location saved, but no snapshot could be fetched
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["location"]["query"] == "97501"
    assert body["snapshot"] is None
    assert body["scene"] is None
    # a later GET also fails gracefully
    resp = client.get("/api/weather")
    assert resp.status_code == 200
    assert resp.get_json()["snapshot"] is None


def test_stale_snapshot_not_served_after_units_flip(client, monkeypatch):
    # B1: a cached fahrenheit snapshot + a failed refresh after flipping to
    # celsius must NOT serve the stale fahrenheit data labeled as celsius.
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    assert resp.get_json()["units"] == "fahrenheit"
    # break the forecast endpoint; the fahrenheit snapshot stays cached
    # (PUT /units deliberately does not clear it)
    monkeypatch.setattr(
        sw, "_http_get_json",
        lambda url, params: (_ for _ in ()).throw(
            requests.ConnectionError("down")) if url.startswith(sw.FORECAST_URL)
        else _GEOCODE_US,
    )
    resp = client.put("/api/weather/units", json={"use_celsius": True})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["units"] == "celsius"
    assert body["snapshot"] is None
    assert body["scene"] is None
    # and a plain GET agrees
    body = client.get("/api/weather").get_json()
    assert body["snapshot"] is None


def test_stale_snapshot_not_served_for_changed_location(client, monkeypatch,
                                                        cfg):
    # B1: pins _get_snapshot's stale-fallback contract directly. Simulates
    # the desync window where the config already points at the new location
    # while the cache and sidecar still hold the old city's snapshot: with
    # the refresh fetch failing, the old city's data must never be served
    # under the new location's name.
    resp, _ = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    assert resp.get_json()["snapshot"] is not None
    cfg.set("weather.location", "Berlin")
    cfg.set("weather.location_name", "Berlin")
    cfg.set("weather.latitude", 52.52)
    cfg.set("weather.longitude", 13.405)
    cfg.set("weather.country_code", "DE")
    # keep fahrenheit units so ONLY the coords differ
    monkeypatch.setattr(
        sw, "_http_get_json",
        lambda url, params: (_ for _ in ()).throw(
            requests.ConnectionError("down")) if url.startswith(sw.FORECAST_URL)
        else _GEOCODE_DE,
    )
    body = client.get("/api/weather").get_json()
    assert body["location"]["name"] == "Berlin"
    assert body["snapshot"] is None
    assert body["scene"] is None


def test_location_change_with_failed_fetch_serves_no_old_city_data(
        client, monkeypatch):
    # B1 end-to-end: change location with the forecast fetch failing. The
    # old city's snapshot must never appear under the new location's name.
    resp, _ = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    monkeypatch.setattr(
        sw, "_http_get_json",
        lambda url, params: (_ for _ in ()).throw(
            requests.ConnectionError("down")) if url.startswith(sw.FORECAST_URL)
        else _GEOCODE_DE,
    )
    resp = client.put("/api/weather/location", json={"location": "Berlin"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["location"]["name"] == "Berlin"
    assert body["snapshot"] is None
    assert body["scene"] is None


def test_snapshot_survives_restart_via_sidecar(client, monkeypatch, cfg):
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    sidecar = Path(cfg.config_path).parent / sw.SNAPSHOT_FILENAME
    assert sidecar.exists()
    # simulate a restart: drop the in-memory cache, keep the sidecar file
    sw._cache.update(
        {"snapshot": None, "units": None, "latitude": None, "longitude": None}
    )
    resp = client.get("/api/weather")
    assert resp.status_code == 200
    assert len(_forecast_calls(calls)) == 1  # no refetch, came from sidecar
    assert resp.get_json()["snapshot"] is not None


def test_corrupt_sidecar_json_triggers_refetch(client, monkeypatch, cfg):
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    assert len(_forecast_calls(calls)) == 1
    sidecar = Path(cfg.config_path).parent / sw.SNAPSHOT_FILENAME
    sidecar.write_text("{not valid json", encoding="utf-8")
    # simulate a restart: drop the in-memory cache, keep the corrupt file
    sw._cache.update(
        {"snapshot": None, "units": None, "latitude": None, "longitude": None}
    )
    resp = client.get("/api/weather")
    assert resp.status_code == 200
    assert len(_forecast_calls(calls)) == 2  # corrupt sidecar ignored, refetched
    assert resp.get_json()["snapshot"] is not None


# ---------------------------------------------------------------------------
# snapshot numeric guarantee (M5): non-nulls or the fetch fails
# ---------------------------------------------------------------------------

def test_fetch_snapshot_drops_daily_rows_with_null_temps(monkeypatch):
    forecast = _forecast()
    forecast["daily"]["temperature_2m_max"] = [70.1, None, 65.0]
    forecast["daily"]["weather_code"] = [1, 2, None]
    _fake_http(monkeypatch, forecast=forecast)
    snap = sw.fetch_snapshot(42.3265, -122.8756, False)
    # row 2 dropped (null temp_max), row 3 dropped (null weather_code)
    assert [d["date"] for d in snap["daily"]] == ["2026-10-06"]
    for day in snap["daily"]:
        assert day["temp_max"] is not None
        assert day["temp_min"] is not None
        assert day["weather_code"] is not None


def test_fetch_snapshot_fails_when_current_temp_null(monkeypatch):
    _fake_http(monkeypatch, forecast=_forecast(temp=None))
    with pytest.raises(ValueError, match="temperature_2m"):
        sw.fetch_snapshot(42.3265, -122.8756, False)


def test_get_snapshot_null_when_current_temp_missing(client, monkeypatch):
    # A null current temp fails the whole fetch -> stale/null path, never 500.
    resp, _ = _put_location(client, monkeypatch, forecast=_forecast(temp=None))
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["snapshot"] is None
    assert body["scene"] is None


def test_fetch_snapshot_daily_shorter_than_3_rows(monkeypatch):
    forecast = _forecast()
    forecast["daily"]["time"] = ["2026-10-06", "2026-10-07"]
    _fake_http(monkeypatch, forecast=forecast)
    snap = sw.fetch_snapshot(42.3265, -122.8756, False)
    assert [d["date"] for d in snap["daily"]] == ["2026-10-06", "2026-10-07"]


def test_location_payload_none_when_coords_missing(cfg):
    cfg.set("weather.location", "97501")
    assert sw._location_payload() is None  # no lat/lon configured
    cfg.set("weather.latitude", "not-a-float")
    cfg.set("weather.longitude", -122.8756)
    assert sw._location_payload() is None  # unparseable lat
    cfg.set("weather.location", "   ")
    assert sw._location_payload() is None  # blank query = feature off


# ---------------------------------------------------------------------------
# endpoint contracts
# ---------------------------------------------------------------------------

def test_get_shape_matches_contract(client, monkeypatch):
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    body = client.get("/api/weather").get_json()
    assert body["success"] is True
    assert body["enabled"] is True
    assert body["units"] == "fahrenheit"
    loc = body["location"]
    # wire coords are rounded to 2 decimals (~1 km); config keeps full precision
    assert loc == {"query": "97501", "name": "Medford", "latitude": 42.33,
                   "longitude": -122.88, "country_code": "US"}
    snap = body["snapshot"]
    assert set(snap) == {"fetched_at", "utc_offset_seconds", "current", "daily"}
    assert snap["utc_offset_seconds"] == -25200
    cur = snap["current"]
    assert cur == {"temp": 68, "weather_code": 1, "condition": "Mainly clear",
                   "wind_speed": 8, "wind_gusts": None, "wind_direction": None,
                   "is_day": None, "cloud_cover": None, "precipitation": None}
    assert len(snap["daily"]) == 3
    day = snap["daily"][0]
    assert day == {"date": "2026-10-06", "temp_max": 70, "temp_min": 52,
                   "weather_code": 1, "condition": "Mainly clear",
                   "precip_probability": 5, "sunrise": None, "sunset": None}
    assert body["scene"] == "clear"


def test_get_feature_off_with_no_location(client, monkeypatch):
    _fake_http(monkeypatch)
    body = client.get("/api/weather").get_json()
    assert body == {"success": True, "enabled": True, "location": None,
                    "units": "fahrenheit", "snapshot": None, "scene": None,
                    "holidays": True, "own": False,
                    # the admin sees the household switch (off by default)
                    "share_household": False}
    assert _forecast_calls([]) == []


def test_put_location_us_gets_fahrenheit(client, monkeypatch, cfg):
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    assert cfg.get("weather.location") == "97501"
    assert cfg.get("weather.location_name") == "Medford"
    assert cfg.get("weather.latitude") == 42.3265
    assert cfg.get("weather.longitude") == -122.8756
    assert cfg.get("weather.country_code") == "US"
    assert cfg.get("weather.use_celsius") is False
    body = resp.get_json()
    assert body["units"] == "fahrenheit"
    # the forecast itself was requested in fahrenheit
    assert _forecast_calls(calls)[0][1]["temperature_unit"] == "fahrenheit"


def test_put_location_non_us_gets_celsius(client, monkeypatch, cfg):
    resp, calls = _put_location(client, monkeypatch, query="Berlin",
                                geocode=_GEOCODE_DE)
    assert resp.status_code == 200
    assert cfg.get("weather.use_celsius") is True
    body = resp.get_json()
    assert body["units"] == "celsius"
    assert _forecast_calls(calls)[0][1]["temperature_unit"] == "celsius"
    assert body["snapshot"]["current"]["temp"] == 68  # rounded from 68.4


def test_put_location_empty_string_clears(client, monkeypatch):
    resp, _ = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    assert resp.get_json()["snapshot"] is not None
    resp = client.put("/api/weather/location", json={"location": ""})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["location"] is None
    assert body["snapshot"] is None
    assert body["scene"] is None


def test_put_location_missing_key_400(client, monkeypatch):
    _fake_http(monkeypatch)
    resp = client.put("/api/weather/location", json={})
    assert resp.status_code == 400
    assert resp.get_json() == {"success": False, "error": "location is required"}


def test_put_location_unresolvable_400(client, monkeypatch):
    resp, _ = _put_location(client, monkeypatch, query="nowhere",
                            geocode={"results": []})
    assert resp.status_code == 400
    assert resp.get_json()["success"] is False


def test_put_location_geocode_transport_failure_is_not_500(client, monkeypatch):
    _fake_http(monkeypatch, fail_prefixes=(sw.GEOCODE_URL,))
    resp = client.put("/api/weather/location", json={"location": "97501"})
    assert resp.status_code == 502
    assert resp.get_json()["success"] is False


def test_put_location_failed_refetch_preserves_stale_for_same_coords(
        client, monkeypatch):
    # N3: re-PUT the identical location with the forecast endpoint down. The
    # coords didn't change and the sidecar holds a good stale snapshot, so
    # the failed refresh must preserve it instead of wiping the cache.
    resp, _ = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    old_snapshot = resp.get_json()["snapshot"]
    assert old_snapshot is not None
    # age the snapshot past the TTL, then re-PUT with the forecast down
    later = datetime.now(timezone.utc) + timedelta(minutes=31)
    monkeypatch.setattr(sw, "_utcnow", lambda: later)
    monkeypatch.setattr(
        sw, "_http_get_json",
        lambda url, params: (_ for _ in ()).throw(
            requests.ConnectionError("down")) if url.startswith(sw.FORECAST_URL)
        else _GEOCODE_US,
    )
    resp = client.put("/api/weather/location", json={"location": "97501"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["location"]["name"] == "Medford"
    assert body["snapshot"] is not None
    assert body["snapshot"]["fetched_at"] == old_snapshot["fetched_at"]


def test_put_display_toggle(client, monkeypatch):
    _fake_http(monkeypatch)
    resp = client.put("/api/weather/display", json={"enabled": False})
    assert resp.status_code == 200
    assert resp.get_json() == {"success": True, "enabled": False}
    # disabled -> GET reports the toggle and no snapshot
    body = client.get("/api/weather").get_json()
    assert body["enabled"] is False
    assert body["snapshot"] is None
    assert body["scene"] is None
    resp = client.put("/api/weather/display", json={"enabled": True})
    assert resp.get_json() == {"success": True, "enabled": True}


def test_put_display_missing_key_400(client, monkeypatch):
    _fake_http(monkeypatch)
    resp = client.put("/api/weather/display", json={})
    assert resp.status_code == 400
    assert resp.get_json()["success"] is False


def test_put_units_flips_and_refetches(client, monkeypatch, cfg):
    resp, calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200
    assert resp.get_json()["units"] == "fahrenheit"
    resp = client.put("/api/weather/units", json={"use_celsius": True})
    assert resp.status_code == 200
    assert cfg.get("weather.use_celsius") is True
    body = resp.get_json()
    assert body["units"] == "celsius"
    # the stale fahrenheit snapshot was discarded; a celsius fetch happened
    assert _forecast_calls(calls)[-1][1]["temperature_unit"] == "celsius"


def test_put_units_missing_key_400(client, monkeypatch):
    _fake_http(monkeypatch)
    resp = client.put("/api/weather/units", json={})
    assert resp.status_code == 400
    assert resp.get_json()["success"] is False


def test_wind_scene_end_to_end(client, monkeypatch):
    resp, _ = _put_location(client, monkeypatch,
                            forecast=_forecast(current_code=1, wind=22.0))
    assert resp.status_code == 200
    assert resp.get_json()["scene"] == "wind"


def test_wind_threshold_uses_raw_wind_end_to_end(client, monkeypatch):
    # N2: 14.9 mph rounds to 15 for display but must NOT trip the wind
    # scene — the threshold compares the raw value.
    resp, _ = _put_location(client, monkeypatch,
                            forecast=_forecast(current_code=1, wind=14.9))
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["snapshot"]["current"]["wind_speed"] == 15  # display rounding
    assert body["scene"] == "clear"  # raw 14.9 < 15


def test_fetch_snapshot_keeps_raw_wind(monkeypatch):
    _fake_http(monkeypatch, forecast=_forecast(current_code=1, wind=14.9))
    snap = sw.fetch_snapshot(42.3265, -122.8756, False)
    assert snap["current"]["wind_speed"] == 14.9  # raw; the scene compares this
    assert sw.scene_for(snap["current"]["weather_code"],
                        snap["current"]["wind_speed"]) == "clear"


def test_rain_scene_end_to_end(client, monkeypatch):
    resp, _ = _put_location(client, monkeypatch,
                            forecast=_forecast(current_code=63, wind=22.0))
    assert resp.status_code == 200
    assert resp.get_json()["scene"] == "rain"


# ---------------------------------------------------------------------------
# auth
# ---------------------------------------------------------------------------

class _FakeDb:
    """the metadata table, which is all a member's weather needs"""

    def __init__(self):
        self.rows = {}
        self.writes = 0

    def get_metadata(self, key):
        return self.rows.get(key)

    def set_metadata(self, key, value):
        self.writes += 1
        self.rows[key] = value

    def delete_metadata(self, key):
        return self.rows.pop(key, None) is not None


@pytest.fixture
def db(cfg):
    fake = _FakeDb()
    sw.configure(config_manager=cfg, get_database=lambda: fake)
    sw._member_cache.clear()
    yield fake
    sw._member_cache.clear()


def _as(monkeypatch, pid, admin=False):
    """the request comes from this profile"""
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: admin)
    monkeypatch.setattr("core.profile_context.get_current_profile_id", lambda: pid)


def _admin_in_medford(client, monkeypatch):
    _as(monkeypatch, 1, admin=True)
    resp, _calls = _put_location(client, monkeypatch)
    assert resp.status_code == 200


def test_member_never_sees_the_admins_weather(client, monkeypatch, cfg, db):
    """#2163: a member's sidebar showed the admin's town, temp and clock."""
    _admin_in_medford(client, monkeypatch)
    _as(monkeypatch, 5)
    calls = _fake_http(monkeypatch)
    body = client.get("/api/weather").get_json()
    assert body["location"] is None
    assert body["snapshot"] is None and body["scene"] is None
    assert body["own"] is True
    assert "Medford" not in json.dumps(body)
    assert _forecast_calls(calls) == []


def test_the_household_switch_is_off_until_the_admin_turns_it_on(client, monkeypatch, cfg, db):
    """#2163 stays fixed by default: a member somewhere else never sees your town."""
    _admin_in_medford(client, monkeypatch)
    assert client.get("/api/weather").get_json()["share_household"] is False
    _as(monkeypatch, 5)
    assert client.get("/api/weather").get_json()["location"] is None
    # and a member can't turn it on
    assert client.put("/api/weather/household", json={"enabled": True}).status_code == 403
    assert cfg.get(sw.SHARE_KEY, False) is False


def _on_a_device(client, pid):
    """the request comes from a paired device signed in to this profile: never an admin"""
    from flask import g

    def _device():
        g.device_auth = True
        g.profile_id = pid

    # the app already served the setup requests, so the hook goes straight in
    client.application.before_request_funcs.setdefault(None, []).append(_device)


def test_the_admin_on_a_paired_tv_sees_the_household_weather(client, monkeypatch, cfg, db):
    """a device is never an admin, so the admin's app read as a member with no town."""
    _admin_in_medford(client, monkeypatch)
    _as(monkeypatch, 1, admin=False)
    _on_a_device(client, 1)
    _fake_http(monkeypatch)
    body = client.get("/api/weather").get_json()
    assert body["location"]["name"] == "Medford"
    assert body["scene"]


def test_a_member_on_a_paired_tv_still_gets_only_their_own(client, monkeypatch, cfg, db):
    _admin_in_medford(client, monkeypatch)
    _as(monkeypatch, 5, admin=False)
    monkeypatch.setattr("core.profile_context.is_admin_profile", lambda pid: False)
    _on_a_device(client, 5)
    assert client.get("/api/weather").get_json()["location"] is None


def test_a_phone_away_from_home_gets_the_weather_where_it_is(client, monkeypatch, cfg, db):
    """on holiday the sky showed home's weather. the point is rounded and saved nowhere."""
    _admin_in_medford(client, monkeypatch)
    calls = _fake_http(monkeypatch)
    body = client.get("/api/weather/here?lat=40.71234&lon=-74.00611").get_json()
    assert body["success"] is True and body["scene"]
    assert body["location"] == {"latitude": 40.7, "longitude": -74.0, "here": True, "country_code": "US"}
    # asked about the rounded spot, never the exact one
    forecast = _forecast_calls(calls)
    assert forecast and "40.71234" not in forecast[0][0] and "-74.00611" not in forecast[0][0]
    # home is untouched
    assert cfg.get("weather.location_name") == "Medford"
    assert client.get("/api/weather").get_json()["location"]["name"] == "Medford"


def test_a_point_needs_real_numbers(client, monkeypatch, cfg, db):
    _as(monkeypatch, 5)
    assert client.get("/api/weather/here?lat=north&lon=1").status_code == 400
    assert client.get("/api/weather/here?lat=91&lon=0").status_code == 400
    assert client.get("/api/weather/here").status_code == 400


def test_a_member_who_turned_weather_off_stays_off_away_too(client, monkeypatch, cfg, db):
    _as(monkeypatch, 5)
    client.put("/api/weather/display", json={"enabled": False})
    calls = _fake_http(monkeypatch)
    body = client.get("/api/weather/here?lat=40.7&lon=-74.0").get_json()
    assert body["enabled"] is False and body["snapshot"] is None
    assert _forecast_calls(calls) == []


def test_a_shared_household_gives_kids_the_family_weather(client, monkeypatch, cfg, db):
    """the kids' profile, in the same house, had no sky at all."""
    _admin_in_medford(client, monkeypatch)
    resp = client.put("/api/weather/household", json={"enabled": True})
    assert resp.get_json() == {"success": True, "share_household": True}
    _as(monkeypatch, 5)
    _fake_http(monkeypatch)
    body = client.get("/api/weather").get_json()
    assert body["location"]["name"] == "Medford"
    assert body["snapshot"] is not None and body["scene"]
    assert body["own"] is False and body["household"] is True
    # nothing written to the member's own row
    assert "weather_profile:5" not in db.rows


def test_a_members_own_town_still_wins_over_the_household(client, monkeypatch, cfg, db):
    _admin_in_medford(client, monkeypatch)
    client.put("/api/weather/household", json={"enabled": True})
    _as(monkeypatch, 5)
    _fake_http(monkeypatch, geocode=_GEOCODE_DE)
    client.put("/api/weather/location", json={"location": "Berlin"})
    body = client.get("/api/weather").get_json()
    assert body["location"]["name"] == "Berlin" and body["own"] is True
    assert "household" not in body


def test_member_sets_their_own_place(client, monkeypatch, cfg, db, tmp_path):
    _admin_in_medford(client, monkeypatch)
    admin_snapshot = dict(sw._cache)
    sidecar_before = sw._snapshot_path().read_text(encoding="utf-8")
    _as(monkeypatch, 5)
    _fake_http(monkeypatch, geocode=_GEOCODE_DE)
    resp = client.put("/api/weather/location", json={"location": "Berlin"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["location"]["name"] == "Berlin"
    assert body["units"] == "celsius"
    assert body["snapshot"] is not None
    # written to their own row, the install's config untouched
    assert json.loads(db.rows["weather_profile:5"])["location_name"] == "Berlin"
    assert cfg.get("weather.location_name") == "Medford"
    assert cfg.get("weather.use_celsius") is False
    # the install's cache and sidecar still hold the admin's town
    assert sw._cache == admin_snapshot
    assert sw._snapshot_path().read_text(encoding="utf-8") == sidecar_before
    # and each side reads its own
    assert client.get("/api/weather").get_json()["location"]["name"] == "Berlin"
    _as(monkeypatch, 1, admin=True)
    admin_view = client.get("/api/weather").get_json()
    assert admin_view["location"]["name"] == "Medford"
    assert admin_view["own"] is False


def test_members_dont_share_settings(client, monkeypatch, db):
    _as(monkeypatch, 5)
    _fake_http(monkeypatch, geocode=_GEOCODE_DE)
    client.put("/api/weather/location", json={"location": "Berlin"})
    _as(monkeypatch, 6)
    assert client.get("/api/weather").get_json()["location"] is None


def test_member_toggles_only_touch_their_own(client, monkeypatch, cfg, db):
    _admin_in_medford(client, monkeypatch)
    _as(monkeypatch, 5)
    _fake_http(monkeypatch, geocode=_GEOCODE_DE)
    client.put("/api/weather/location", json={"location": "Berlin"})
    assert client.put("/api/weather/units", json={"use_celsius": False}).status_code == 200
    assert client.put("/api/weather/display", json={"enabled": False}).status_code == 200
    assert client.put("/api/weather/holidays", json={"enabled": False}).status_code == 200
    mine = json.loads(db.rows["weather_profile:5"])
    assert mine["use_celsius"] is False
    assert mine["enabled"] is False and mine["holidays"] is False
    assert cfg.get("weather.enabled", True) is True
    assert cfg.get("weather.holidays", True) is True
    assert cfg.get("weather.use_celsius") is False  # medford's, as the admin left it


def test_member_clear_leaves_the_install_snapshot(client, monkeypatch, cfg, db):
    _admin_in_medford(client, monkeypatch)
    _as(monkeypatch, 5)
    _fake_http(monkeypatch, geocode=_GEOCODE_DE)
    client.put("/api/weather/location", json={"location": "Berlin"})
    resp = client.put("/api/weather/location", json={"location": ""})
    assert resp.get_json()["location"] is None
    assert sw._cache["snapshot"] is not None
    assert sw._snapshot_path().exists()
    assert cfg.get("weather.location") == "97501"


def test_member_snapshot_is_cached(client, monkeypatch, db):
    _as(monkeypatch, 5)
    calls = _fake_http(monkeypatch, geocode=_GEOCODE_DE)
    client.put("/api/weather/location", json={"location": "Berlin"})
    client.get("/api/weather")
    client.get("/api/weather")
    assert len(_forecast_calls(calls)) == 1


def test_member_cache_is_capped(monkeypatch, db):
    _fake_http(monkeypatch)
    for i in range(sw.MEMBER_CACHE_MAX + 5):
        sw._get_member_snapshot({"latitude": float(i), "longitude": 0.0}, "celsius")
    assert len(sw._member_cache) == sw.MEMBER_CACHE_MAX


def test_no_profile_gets_nothing_and_cannot_write(client, monkeypatch, cfg, db):
    _admin_in_medford(client, monkeypatch)
    _as(monkeypatch, None)
    body = client.get("/api/weather").get_json()
    assert body["enabled"] is False and body["location"] is None and body["snapshot"] is None
    for path, payload in (("/api/weather/location", {"location": "Berlin"}),
                          ("/api/weather/display", {"enabled": False}),
                          ("/api/weather/holidays", {"enabled": False}),
                          ("/api/weather/units", {"use_celsius": True})):
        assert client.put(path, json=payload).status_code == 403, path
    assert db.rows == {}
    assert cfg.get("weather.location") == "97501"


def test_profile_weather_batch_writes_once(db):
    store = sw._ProfileWeather(db, 7)
    with store.batch():
        store.set("weather.location", "x")
        store.set("weather.latitude", 1.0)
    assert db.writes == 1
    assert sw._ProfileWeather(db, 7).get("weather.location") == "x"


def test_profile_weather_unreadable_row_reads_as_unset(db):
    db.rows["weather_profile:7"] = "{not json"
    assert sw._ProfileWeather(db, 7).get("weather.location", "") == ""


def test_forget_profile_drops_their_weather(db):
    db.rows["weather_profile:7"] = "{}"
    sw.forget_profile(db, 7)
    assert "weather_profile:7" not in db.rows


def test_deleting_a_profile_forgets_its_weather():
    src = (_ROOT / "api" / "user_profiles.py").read_text(encoding="utf-8")
    assert "_forget_weather(database, profile_id)" in src


# ---------------------------------------------------------------------------
# wiring
# ---------------------------------------------------------------------------

def test_webserver_registers_sidebar_weather_blueprint():
    src = (_ROOT / "web_server.py").read_text(encoding="utf-8")
    assert ("from api.sidebar_weather import configure as _cfg_sw, "
            "create_blueprint as _bp_sw") in src
    assert "_cfg_sw(config_manager=config_manager, get_database=get_database)" in src
    assert "app.register_blueprint(_bp_sw())" in src


# -- the scene reads the real sky (wind direction/gusts, cloud, day, precip) --

def test_fetch_snapshot_carries_what_the_scene_needs(monkeypatch):
    forecast = _forecast()
    forecast["current"].update({"wind_direction_10m": 250, "wind_gusts_10m": 31.4,
                                "is_day": 0, "cloud_cover": 72, "precipitation": 1.2})
    forecast["daily"]["sunrise"] = ["2026-10-06T07:14", "2026-10-07T07:15", "2026-10-08T07:16"]
    forecast["daily"]["sunset"] = ["2026-10-06T18:41", "2026-10-07T18:39", "2026-10-08T18:38"]
    calls = _fake_http(monkeypatch, forecast=forecast)
    snap = sw.fetch_snapshot(42.3265, -122.8756, False)
    cur = snap["current"]
    assert (cur["wind_direction"], cur["wind_gusts"], cur["is_day"],
            cur["cloud_cover"], cur["precipitation"]) == (250.0, 31.4, False, 72.0, 1.2)
    assert (snap["daily"][0]["sunrise"], snap["daily"][0]["sunset"]) == (
        "2026-10-06T07:14", "2026-10-06T18:41")
    params = calls[-1][1]
    for field in ("wind_direction_10m", "wind_gusts_10m", "is_day", "cloud_cover", "precipitation"):
        assert field in params["current"]
    assert "sunrise" in params["daily"] and "sunset" in params["daily"]


def test_fetch_snapshot_tolerates_a_provider_without_the_scene_fields(monkeypatch):
    _fake_http(monkeypatch)
    snap = sw.fetch_snapshot(42.3265, -122.8756, False)
    cur = snap["current"]
    assert (cur["wind_direction"], cur["wind_gusts"], cur["is_day"],
            cur["cloud_cover"], cur["precipitation"]) == (None, None, None, None, None)
    assert snap["daily"][0]["sunrise"] is None


# -- holiday decorations switch --

def test_holidays_on_by_default_and_switchable(client, monkeypatch):
    _fake_http(monkeypatch)
    assert client.get("/api/weather").get_json()["holidays"] is True
    resp = client.put("/api/weather/holidays", json={"enabled": False})
    assert resp.get_json() == {"success": True, "holidays": False}
    assert client.get("/api/weather").get_json()["holidays"] is False
    client.put("/api/weather/holidays", json={"enabled": True})
    assert client.get("/api/weather").get_json()["holidays"] is True


def test_holidays_missing_key_400(client, monkeypatch):
    _fake_http(monkeypatch)
    resp = client.put("/api/weather/holidays", json={})
    assert resp.status_code == 400
