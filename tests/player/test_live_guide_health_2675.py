"""#2675: guide data health, a per-source time shift, a refresh interval,
and the background pass that refreshes the guide and stops idle relays."""

from __future__ import annotations

import time

from core.player.live import health, scheduler, store
from tests.player.test_live_tv import _TempPlayerDB


def _db(tmp_path):
    return _TempPlayerDB(str(tmp_path / "player.db"))


def _channels(db, src_id):
    store.upsert_channels(db, src_id, [
        {"name": "BBC America", "guide_number": "103", "tvg_id": "bbca.us", "stream_url": "http://x/1"},
        {"name": "Nowhere TV", "guide_number": "104", "tvg_id": "", "stream_url": "http://x/2"},
    ])


def test_matched_and_unmatched_channels_and_now_next(tmp_path):
    db = _db(tmp_path)
    m3u = store.add_source(db, kind="m3u", name="Lineup", url="http://x/l.m3u")
    guide = store.add_source(db, kind="xmltv", name="Guide", url="http://user:secret@x/epg.xml?token=abc")
    _channels(db, m3u["id"])
    now = time.time()
    store.replace_programs(db, guide["id"], [
        {"epg_channel_id": "bbca.us", "start_ts": now - 600, "end_ts": now + 1200, "title": "Doctor Who"},
        {"epg_channel_id": "bbca.us", "start_ts": now + 1200, "end_ts": now + 4800, "title": "Top Gear"},
    ])
    out = health.epg_health(db, now)
    assert out["counts"] == {"matched": 1, "unmatched": 1}
    first, second = out["channels"]
    assert first["display_name"] == "Nowhere TV" and first["matched_by"] is None   # unmatched first
    assert second["matched_by"] == "tvg-id" and second["now"]["title"] == "Doctor Who"
    assert second["next"]["title"] == "Top Gear"
    assert "bbca.us" in out["guide_ids"]
    src = next(s for s in out["sources"] if s["id"] == guide["id"])
    assert src["programs"] == 2 and src["coverage_end"] == now + 4800


def test_a_manual_guide_id_wins(tmp_path):
    db = _db(tmp_path)
    m3u = store.add_source(db, kind="m3u", name="Lineup", url="http://x/l.m3u")
    guide = store.add_source(db, kind="xmltv", name="Guide", url="http://x/epg.xml")
    _channels(db, m3u["id"])
    now = time.time()
    store.replace_programs(db, guide["id"], [
        {"epg_channel_id": "nowhere.tv", "start_ts": now - 60, "end_ts": now + 60, "title": "News"}])
    nowhere = next(c for c in store.list_channels(db) if c["display_name"] == "Nowhere TV")
    store.update_channel(db, nowhere["id"], {"epg_id": "nowhere.tv"})
    ch = next(c for c in health.epg_health(db, now)["channels"] if c["id"] == nowhere["id"])
    assert ch["matched_by"] == "guide id" and ch["now"]["title"] == "News"


def test_errors_lose_their_credentials():
    said = health.sanitize("404 for http://bob:hunter2@host/get.php?username=bob&password=hunter2&type=m3u")
    assert "hunter2" not in said and "bob:" not in said
    assert "type=m3u" in said


def test_a_time_shift_moves_the_listings(tmp_path):
    db = _db(tmp_path)
    guide = store.add_source(db, kind="xmltv", name="Guide", url="http://x/epg.xml")
    store.set_source_meta(db, guide["id"], offset_minutes=-60)
    now = time.time()
    store.replace_programs(db, guide["id"], [
        {"epg_channel_id": "a", "start_ts": now + 7200, "end_ts": now + 9000, "title": "Late Show"}])
    with db._get_connection() as conn:
        start = conn.execute("SELECT start_ts FROM live_programs").fetchone()[0]
    assert start == now + 3600


def test_the_refresh_interval_is_kept_in_bounds(tmp_path):
    db = _db(tmp_path)
    assert health.refresh_hours(db) == 12.0
    store.set_setting(db, health.REFRESH_KEY, 6)
    assert health.refresh_hours(db) == 6.0
    store.set_setting(db, health.REFRESH_KEY, 0)
    assert health.refresh_hours(db) == 1.0


def test_a_pass_reaps_and_refreshes_when_due(tmp_path, monkeypatch):
    from core.player.live import refresh, relay
    db = _db(tmp_path)
    reaped, refreshed = [], []
    monkeypatch.setattr(relay, "get_supervisor",
                        lambda: type("S", (), {"reap_idle": lambda self, now: reaped.append(now)})())
    monkeypatch.setattr(refresh, "refresh_due_sources",
                        lambda db, interval_hours, now: refreshed.append(interval_hours) or {})
    last = scheduler.tick(db, 1000.0, 0.0)
    assert reaped == [1000.0] and refreshed == [12.0] and last == 1000.0
    # the refresh is checked every ten minutes, the reaper every pass
    assert scheduler.tick(db, 1030.0, last) == last
    assert len(reaped) == 2 and len(refreshed) == 1


def test_the_loop_never_starts_under_pytest():
    assert scheduler.ensure_started(lambda: None) is False


def test_routes_shift_a_source_and_set_the_interval(tmp_path, monkeypatch):
    from flask import Flask

    import api.live as live_api
    from core.player.live import refresh
    db = _db(tmp_path)
    monkeypatch.setattr(live_api, "_db", lambda: db)
    monkeypatch.setattr(refresh, "refresh_source", lambda db, sid: {"ok": True, "programs": 0})
    guide = store.add_source(db, kind="xmltv", name="Guide", url="http://x/epg.xml")
    app = Flask(__name__)
    app.register_blueprint(live_api.create_live_blueprint())

    @app.before_request
    def _admin():
        from flask import g
        g.profile_id = 1
        g.is_admin = True

    c = app.test_client()
    r = c.patch(f"/api/live/sources/{guide['id']}", json={"offset_minutes": 90})
    assert r.status_code == 200 and r.get_json()["source"]["meta"]["offset_minutes"] == 90
    assert c.patch(f"/api/live/sources/{guide['id']}", json={"offset_minutes": 5000}).status_code == 400
    assert c.put("/api/live/settings", json={"refresh_hours": 6}).get_json()["refresh_hours"] == 6.0
    assert c.put("/api/live/settings", json={"refresh_hours": 0}).status_code == 400
    body = c.get("/api/live/epg-health").get_json()
    assert body["sources"][0]["offset_minutes"] == 90 and body["refresh_hours"] == 6.0


def test_guide_sources_default_on_and_an_admin_hides_one(tmp_path, monkeypatch):
    """#2673: which channel sources the guide shows"""
    from flask import Flask

    import api.live as live_api
    db = _db(tmp_path)
    monkeypatch.setattr(live_api, "_db", lambda: db)
    app = Flask(__name__)
    app.register_blueprint(live_api.create_live_blueprint())

    @app.before_request
    def _admin():
        from flask import g
        g.profile_id = 1
        g.is_admin = True

    c = app.test_client()
    assert c.get("/api/live/guide-sources").get_json()["sources"] == {
        "iptv": True, "ota": True, "generated": True, "custom": True}
    r = c.put("/api/live/guide-sources", json={"generated": False, "nonsense": False})
    assert r.get_json()["sources"] == {"iptv": True, "ota": True, "generated": False, "custom": True}
    assert c.get("/api/live/guide-sources").get_json()["sources"]["generated"] is False
