"""live tv guide data (#2691 #2693 #2694 #2695 #2696): what the feed says
about a programme (repeat, premiere, quality, rating, every category), a
station's logo, the lineup's groups, and which groups a profile may watch,
enforced on the server."""

from __future__ import annotations

import os
import time

import pytest
from flask import Flask, g

from core.player.live import access, relay, store, xmltv
from tests.player.test_live_tv import _TempPlayerDB

NOW = int(time.time())


def _xml(programmes: str, channels: str = "") -> bytes:
    def ts(off):
        return time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(NOW + off))
    body = programmes.replace("{S}", ts(-600)).replace("{E}", ts(1800))
    return f'<?xml version="1.0"?><tv>{channels}{body}</tv>'.encode()


def _prog(inner: str, ch: str = "fox2") -> str:
    return f'<programme start="{{S}}" stop="{{E}}" channel="{ch}"><title>Game</title>{inner}</programme>'


# ── the feed's marks (#2693) and categories (#2694) ──────────────────────

def test_the_feed_marks_are_read_and_missing_ones_stay_blank():
    _c, progs = xmltv.parse_xmltv(_xml(
        _prog('<category>Sports</category><category>Baseball</category><category>sports</category>'
              '<live/><video><quality>HDTV</quality></video><rating system="VCHIP"><value>TV-PG</value></rating>')
        + _prog('<previously-shown/><category>News</category>', "kpl")
        + _prog('<previously-shown/><new/>', "nbc")
        + _prog('<premiere/><video><quality>4K UHD</quality></video>', "hbo")
        + _prog('', "bare")))
    by = {p["epg_channel_id"]: p for p in progs}
    live = by["fox2"]
    assert live["is_live"] and live["video_quality"] == "HD" and live["rating"] == "TV-PG"
    assert live["categories"] == ["Sports", "Baseball"] and live["category"] == "Sports"
    assert live["is_repeat"] is False and live["is_premiere"] is False
    assert by["kpl"]["is_repeat"] is True                      # previously shown, not new
    assert by["nbc"]["is_repeat"] is False and by["nbc"]["is_new"] is True   # new wins
    assert by["hbo"]["is_premiere"] is True and by["hbo"]["video_quality"] == "UHD"
    bare = by["bare"]
    assert (bare["is_new"], bare["is_live"], bare["is_repeat"], bare["is_premiere"]) == (False,) * 4
    assert bare["video_quality"] is None and bare["rating"] is None and bare["categories"] == []


@pytest.mark.parametrize("q,want", [("HDTV", "HD"), ("1080i", "HD"), ("720p", "HD"), ("SDTV", "SD"),
                                    ("480i", "SD"), ("UHD", "UHD"), ("2160p", "UHD"), ("odd", None)])
def test_video_quality_words(q, want):
    _c, progs = xmltv.parse_xmltv(_xml(_prog(f"<video><quality>{q}</quality></video>")))
    assert progs[0]["video_quality"] == want


def _db(tmp_path):
    db = _TempPlayerDB(str(tmp_path / "player.db"))
    store.ensure_schema(db)
    return db


def _source(db, kind="m3u"):
    return store.add_source(db, kind=kind, name=kind, url="http://x/" + kind)["id"]


def _ch(*, cid, name, group="", logo=None, tvg=None):
    return {"id": cid, "name": name, "stream_url": f"http://x/{cid}", "group_title": group,
            "logo_url": logo, "tvg_id": tvg or cid, "guide_number": cid}


def _channel(db, sid, **kw):
    """one channel as the source's whole lineup (upsert replaces a lineup)"""
    store.upsert_channels(db, sid, [_ch(**kw)])


def test_the_marks_and_categories_are_kept_and_served(tmp_path):
    db = _db(tmp_path)
    sid = _source(db)
    _channel(db, sid, cid="fox2", name="FOX 2", tvg="fox2")
    _c, progs = xmltv.parse_xmltv(_xml(
        _prog('<category>Sports</category><category>Baseball</category><live/>'
              '<video><quality>HDTV</quality></video><rating><value>TV-PG</value></rating>')))
    store.replace_programs(db, sid, progs)
    ch = store.list_channels(db)[0]
    got = store.programs_window(db, NOW - 3600, NOW + 3600)[ch["id"]][0]
    assert got["categories"] == ["Sports", "Baseball"]
    assert (got["is_live"], got["video_quality"], got["rating"], got["is_repeat"]) == (1, "HD", "TV-PG", 0)


def test_a_channel_without_guide_data_is_not_called_live(tmp_path):
    db = _db(tmp_path)
    sid = _source(db)
    _channel(db, sid, cid="ws", name="Weather Scan")
    ch = store.list_channels(db)[0]
    block = store.programs_window(db, NOW - 3600, NOW + 3600)[ch["id"]][0]
    assert block["placeholder"] is True
    assert block["is_live"] == 0 and block["category"] is None and block["categories"] == []


# ── a station's logo (#2691) ─────────────────────────────────────────────

def test_the_logo_is_the_admins_then_the_playlists_then_the_guides(tmp_path):
    db = _db(tmp_path)
    sid = _source(db)
    xml = _source(db, "xmltv")
    store.upsert_channels(db, sid, [_ch(cid="a", name="HGTV East", logo="http://logos/hgtv.png", tvg="hgtv.us"),
                                    _ch(cid="b", name="History East", tvg="history.us"),
                                    _ch(cid="c", name="Weather", tvg="nothing.us")])
    store.replace_epg_channels(db, xml, [{"id": "HISTORY.us", "names": ["History"], "icon_url": "http://epg/h.png"},
                                         {"id": "hgtv.us", "icon_url": "http://epg/hg.png"}])
    by = {c["display_name"]: c for c in store.list_channels(db)}
    assert (by["HGTV East"]["logo"], by["HGTV East"]["logo_source"]) == ("http://logos/hgtv.png", "playlist")
    assert (by["History East"]["logo"], by["History East"]["logo_source"]) == ("http://epg/h.png", "guide")
    assert by["Weather"]["logo"] is None and by["Weather"]["logo_source"] is None
    store.update_channel(db, by["Weather"]["id"], {"custom_logo_url": "https://mine/w.svg"})
    w = store.get_channel(db, by["Weather"]["id"])
    assert (w["logo"], w["logo_source"]) == ("https://mine/w.svg", "custom")
    with pytest.raises(store.LiveStoreError):
        store.update_channel(db, w["id"], {"custom_logo_url": "javascript:alert(1)"})
    store.update_channel(db, w["id"], {"custom_logo_url": ""})
    assert store.get_channel(db, w["id"])["logo"] is None


# ── groups (#2695) and who may watch them (#2696) ───────────────────────

def test_groups_split_and_count():
    assert store.channel_groups("Locals - St. Louis; Sports") == ["Locals - St. Louis", "Sports"]
    assert store.channel_groups(None) == []
    chans = [{"groups": ["MLB"]}, {"groups": ["mlb", "HD"]}, {"groups": []}]
    assert access.lineup_groups(chans) == [{"name": "HD", "channels": 1}, {"name": "MLB", "channels": 2},
                                           {"name": "", "channels": 1}]


STL = {"groups": ["St. Louis locals"]}
DAL = {"groups": ["Dallas locals"]}
NAT = {"groups": ["National"]}
BOTH = {"groups": ["Dallas locals", "National"]}
NONE = {"groups": []}


def test_the_rules_allow_deny_and_deny_wins():
    stl = {"allow": {"st. louis locals", "national"}, "deny": set()}
    assert [access.allowed(c, stl) for c in (STL, DAL, NAT, BOTH, NONE)] == [True, False, True, True, False]
    deny = {"allow": set(), "deny": {"dallas locals"}}
    assert [access.allowed(c, deny) for c in (STL, DAL, NAT, BOTH, NONE)] == [True, False, True, False, True]
    both = {"allow": {"national"}, "deny": {"dallas locals"}}
    assert access.allowed(BOTH, both) is False                 # denied group wins over the allowed one
    assert all(access.allowed(c, None) for c in (STL, DAL, NAT, BOTH, NONE))


def test_a_profiles_own_rule_wins_over_its_template(tmp_path):
    db = _db(tmp_path)
    access.save(db, {"templates": {"3": {"allow": ["St. Louis locals", "National"]}},
                     "profiles": {"7": {"allow": ["Dallas locals", "St. Louis locals", "National"]}},
                     "junk": {}})
    access.forget()
    member = access.rule_for(db, 5, template_id=3)
    assert member == {"allow": {"st. louis locals", "national"}, "deny": set()}
    admin = access.rule_for(db, 7, template_id=3)
    assert "dallas locals" in admin["allow"]
    assert access.rule_for(db, 9, template_id=None) is None      # no rule: every channel
    assert access.rule_for(db, 9, template_id=4) is None
    access.forget()


def test_saved_rules_are_cleaned():
    got = access.normalize({"templates": {"x": {"allow": ["a"]}, "2": {"allow": ["A", "a", " "], "deny": "bad"},
                                          "3": {"allow": [], "deny": []}}})
    assert got == {"templates": {"2": {"allow": ["A"], "deny": []}}, "profiles": {}}


# ── enforced on the routes ───────────────────────────────────────────────

@pytest.fixture()
def lineup(tmp_path, monkeypatch):
    import api.live as live_api
    db = _db(tmp_path)
    monkeypatch.setattr(live_api, "_db", lambda: db)
    live_api._watch_cache.clear()
    access.forget()
    monkeypatch.setattr(access, "_template_of", lambda pid: {5: 3}.get(pid))
    sid = _source(db)
    store.upsert_channels(db, sid, [_ch(cid=cid, name=name, group=group) for cid, name, group in (
        ("2.1", "FOX 2", "St. Louis locals"), ("4.1", "KDFW", "Dallas locals"), ("cnn", "CNN", "National"))])

    def spawn(ch, work_dir):
        open(os.path.join(work_dir, "stream.m3u8"), "w").close()

        class P:
            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return 0
        return P()
    sup = relay.LiveRelaySupervisor(cache_root=str(tmp_path / "live"), spawner=spawn, conf={"video": "copy"})
    monkeypatch.setattr(relay, "get_supervisor", lambda: sup)
    monkeypatch.setattr(live_api, "_tune_wait", lambda: 1.0)
    access.save(db, {"templates": {"3": {"allow": ["St. Louis locals", "National"]}}})
    app = Flask(__name__)
    app.register_blueprint(live_api.create_live_blueprint())
    who = {"pid": 5, "admin": False}

    @app.before_request
    def _as():
        g.profile_id = who["pid"]
        g.is_admin = who["admin"]
        g.can_download = True
    ids = {c["display_name"]: c["id"] for c in store.list_channels(db)}
    yield app.test_client(), ids, who, sup
    sup.stop_all()
    access.forget()


def test_a_member_sees_and_tunes_only_their_groups(lineup):
    c, ids, _who, _sup = lineup
    body = c.get("/api/live/channels").get_json()
    assert sorted(ch["display_name"] for ch in body["channels"]) == ["CNN", "FOX 2"]
    assert [gr["name"] for gr in body["groups"]] == ["National", "St. Louis locals"]
    progs = c.get(f"/api/live/programs?start={NOW - 60}&end={NOW + 3600}").get_json()["programs"]
    assert set(progs) == {ids["CNN"], ids["FOX 2"]}
    assert c.post(f"/api/live/tune/{ids['FOX 2']}").status_code == 200
    blocked = c.post(f"/api/live/tune/{ids['KDFW']}")
    assert blocked.status_code == 403 and blocked.get_json()["error"] == "not_allowed"


def test_a_saved_link_to_a_stream_cant_get_round_the_rule(lineup):
    c, ids, who, sup = lineup
    who.update(pid=1, admin=True)                    # someone allowed starts KDFW
    assert c.post(f"/api/live/tune/{ids['KDFW']}").status_code == 200
    who.update(pid=5, admin=False)                   # the member has its address
    for url in (f"/api/live/stream/{ids['KDFW']}/stream.m3u8", f"/api/live/heartbeat/{ids['KDFW']}",
                f"/api/live/sessions/{ids['KDFW']}/timeshift"):
        r = c.post(url) if "heartbeat" in url else c.get(url)
        assert r.status_code == 403, url


def test_no_rule_is_every_channel(lineup):
    c, ids, who, _sup = lineup
    who.update(pid=9)
    assert len(c.get("/api/live/channels").get_json()["channels"]) == 3


def test_the_admin_sets_rules_and_sees_what_each_would_see(lineup, monkeypatch):
    import database.music_database as mdb_mod
    c, ids, who, _sup = lineup
    who.update(pid=1, admin=True)

    class FakeMDB:
        def list_permission_templates(self):
            return [{"id": 3, "name": "St. Louis viewers"}, {"id": 4, "name": "Dallas viewers"}]

        def get_all_profiles(self):
            return [{"id": 1, "name": "Admin", "template_id": None, "is_admin": 1},
                    {"id": 5, "name": "Kid", "template_id": 3}]
    monkeypatch.setattr(mdb_mod, "MusicDatabase", FakeMDB)
    got = c.put("/api/live/group-access", json={"rules": {
        "templates": {"3": {"allow": ["St. Louis locals", "National"]},
                      "4": {"allow": ["Dallas locals", "National"]}}}}).get_json()
    assert got["success"] and got["channels"] == 3
    sees = {t["name"]: t["sees"] for t in got["templates"]}
    assert sees == {"St. Louis viewers": 2, "Dallas viewers": 2}
    people = {p["name"]: (p["sees"], p["rule_from"]) for p in got["profiles"]}
    assert people == {"Admin": (3, None), "Kid": (2, "template")}
    assert [gr["name"] for gr in got["groups"]] == ["Dallas locals", "National", "St. Louis locals"]
    # the admin's own management list is the whole lineup
    assert len(c.get("/api/live/channels?all=1").get_json()["channels"]) == 3
