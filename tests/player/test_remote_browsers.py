"""your other browsers: what plays in them, their queue, and orders for them.
only the same profile's, an admin's own too, and never the guest's."""

from __future__ import annotations

import pytest
from flask import Flask, g

from core import guest, profile_notify
from core.player import browsers as B
from core.player import presence, remote

T0 = 1_700_000_000.0
ME, OTHER, GUEST = 1, 2, 9


@pytest.fixture(autouse=True)
def nudges(monkeypatch):
    """the socket events, as (room, session, what)"""
    sent = []
    monkeypatch.setattr(guest, "guest_ids", lambda db=None: frozenset({GUEST}))
    monkeypatch.setattr(presence, "_sessions", {})
    monkeypatch.setattr(presence, "_stops", {})
    monkeypatch.setattr(B, "_browsers", {})
    remote._reset_for_tests()
    before = profile_notify._emitter
    profile_notify.register_emitter(
        lambda event, d, to: sent.append((event, to, d["session"], d["what"])))
    yield sent
    profile_notify._emitter = before
    remote._reset_for_tests()


def beat(pid, session, *, now=T0, item="1", playing=True, position=10, told=None, device=None, **more):
    body = {"session": session, "item_type": "track", "item_id": item, "position": position,
            "duration": 200, "playing": playing, "meta": {"title": f"Song {item}", "subtitle": "Someone"},
            "remote": {"key": "pc", "volume": 80, "muted": False, **(told or {})}, **more}
    presence.beat(pid, body, now=now, device_id=device,
                  client={"product": "SoulSync player", "device": "Chrome", "platform": "Windows"})
    return B.beat(pid, body, now=now)


def test_your_other_browsers_and_what_they_play(nudges):
    beat(ME, "work", playing=False)
    beat(ME, "home", item="7", told={"key": "laptop"})
    beat(OTHER, "theirs")
    rows = B.listing(ME, mine="phone", key="pc", now=T0 + 5)
    assert [(r["session"], r["name"], r["same_browser"]) for r in rows] == [
        ("home", "Chrome on Windows", False), ("work", "Chrome on Windows", True)]
    assert rows[0]["now"] == {"item_type": "track", "item_id": "7", "position": 15.0, "duration": 200.0,
                              "playing": True, "live": False, "title": "Song 7", "subtitle": "Someone",
                              "artwork": None, "href": None}
    assert (rows[0]["volume"], rows[0]["muted"], rows[1]["now"]["position"]) == (80, False, 10.0)
    # the one that asks isn't one of the others
    assert [r["session"] for r in B.listing(ME, mine="home", now=T0)] == ["work"]


def test_one_that_takes_no_orders_or_is_a_paired_screen_isnt_there():
    presence.beat(ME, {"session": "old", "item_type": "track", "item_id": "1", "position": 0}, now=T0)
    assert B.beat(ME, {"session": "old"}, now=T0) is None
    beat(ME, "tv", device="4")
    assert B.listing(ME, now=T0) == []


def test_a_session_named_like_someone_elses_is_still_only_your_own():
    """the browser makes its session's name up, so a name is no key to it"""
    for first, then in ((ME, OTHER), (OTHER, ME)):
        beat(first, "same", item=str(first))
        beat(then, "same", item=str(then))
        assert B.look(ME, "same", now=T0)["now"]["item_id"] == str(ME)
        assert B.look(OTHER, "same", now=T0)["now"]["item_id"] == str(OTHER)
        B.tell(OTHER, "same", "pause", now=T0)
        assert B.orders(ME, "same", now=T0) == []


def test_an_order_is_fetched_once_and_nudges_its_page(nudges):
    beat(ME, "home")
    nudges.clear()
    cmd = B.tell(ME, "home", "seek", {"ms": 61000, "junk": 1}, now=T0)
    assert nudges == [("player:remote", "profile:1", "home", "order")]
    assert B.orders(ME, "home", now=T0 + 1) == [{"id": cmd["id"], "action": "seek", "args": {"ms": 61000}}]
    assert B.orders(ME, "home", now=T0 + 1) == []


def test_a_lost_nudge_comes_with_the_next_beat_unless_its_old():
    beat(ME, "home")
    B.tell(ME, "home", "pause", now=T0)
    assert [o["action"] for o in beat(ME, "home", now=T0 + 8)["orders"]] == ["pause"]
    B.tell(ME, "home", "play", now=T0 + 9)
    # a page that slept doesn't start playing half a minute later
    assert beat(ME, "home", now=T0 + 40)["orders"] == []


def test_orders_that_make_no_sense():
    beat(ME, "home")
    for action, args in (("format", {}), ("volume", {}), ("volume", {"percent": "loud"}),
                         ("jump", {"index": 2}), ("jump", {"item_id": "4"}), ("seek", {}),
                         ("play_item", {"item_type": "track", "item_id": "1"})):
        with pytest.raises(remote.RemoteError):
            B.tell(ME, "home", action, args, now=T0)
    assert B.tell(ME, "home", "volume", {"percent": 400}, now=T0)["args"] == {"percent": 100}
    assert B.tell(ME, "home", "jump", {"index": 2, "item_id": 4}, now=T0)["args"] == {"index": 2, "item_id": "4"}


def test_a_paired_screen_is_never_sent_a_browsers_orders():
    for action, args in (("volume", {"percent": 5}), ("jump", {"index": 1, "item_id": "2"})):
        with pytest.raises(remote.RemoteError, match="unknown action"):
            remote.send("4", action, args)


def test_nobody_else_sees_or_drives_it():
    beat(ME, "home")
    assert B.listing(OTHER, now=T0) == []
    for ask in (lambda: B.look(OTHER, "home", now=T0), lambda: B.tell(OTHER, "home", "pause", now=T0),
                lambda: B.orders(OTHER, "home", now=T0),
                lambda: B.say(OTHER, "home", {"items": []}, now=T0)):
        with pytest.raises(B.NotThere):
            ask()


def test_the_guest_is_many_people_so_none_drives_another():
    assert beat(GUEST, "sofa") is None
    assert B.listing(GUEST, now=T0) == []
    with pytest.raises(B.NotThere):
        B.tell(GUEST, "sofa", "pause", now=T0)


def test_its_queue_is_asked_for_while_somebody_looks(nudges):
    assert beat(ME, "home") == {"orders": [], "watched": False, "known": False}
    nudges.clear()
    assert B.look(ME, "home", now=T0)["queue"] is None
    assert nudges == [("player:remote", "profile:1", "home", "look")]
    assert beat(ME, "home", now=T0 + 1)["watched"] is True
    B.say(ME, "home", {"items": [{"item_type": "track", "item_id": 5, "duration": 200.5,
                                  "meta": {"title": "Five", "junk": "x"}},
                                 {"item_type": "track", "item_id": "x:1", "missing": True}],
                       "index": 41, "first": 40, "total": 90}, now=T0 + 1)
    seen = B.look(ME, "home", now=T0 + 2)
    assert seen["queue"] == {
        "items": [{"item_type": "track", "item_id": "5", "duration": 200.5, "missing": False,
                   "meta": {"title": "Five"}},
                  {"item_type": "track", "item_id": "x:1", "duration": None, "missing": True, "meta": {}}],
        "index": 41, "first": 40, "total": 90, "fixed": False}
    assert beat(ME, "home", now=T0 + 3) == {"orders": [], "watched": True, "known": True}
    # not looked at for a while: it's asked again, what it said then is old
    assert beat(ME, "home", now=T0 + 30)["watched"] is False
    assert B.look(ME, "home", now=T0 + 40)["queue"] is None


def test_a_queue_that_isnt_one_is_refused():
    beat(ME, "home")
    for body in (None, {}, {"items": "no"}, {"items": [{"item_type": "advert", "item_id": "1"}]},
                 {"items": [{"item_type": "track"}]}):
        with pytest.raises(ValueError):
            B.say(ME, "home", body, now=T0)


def test_the_others_hear_of_a_change_but_not_of_every_beat(nudges):
    beat(ME, "home")
    beat(ME, "home", now=T0 + 8, position=18)
    assert [n[3] for n in nudges] == ["changed"]
    beat(ME, "home", now=T0 + 9, playing=False)
    beat(ME, "home", now=T0 + 10, item="2")
    assert [n[3] for n in nudges] == ["changed"] * 3


def test_one_that_stopped_or_went_quiet_is_gone(nudges):
    beat(ME, "home")
    B.tell(ME, "home", "next", now=T0)
    nudges.clear()
    presence.stop(ME, "home")
    B.gone(ME, "home")
    assert nudges == [("player:remote", "profile:1", "home", "changed")]
    B.gone(ME, "home")
    assert len(nudges) == 1
    # an order for its last life doesn't reach the next
    assert beat(ME, "home", now=T0 + 1)["orders"] == []
    beat(ME, "work")
    assert B.listing(ME, now=T0 + presence.STALE_SECONDS + 5) == []
    assert B._browsers == {}


# ── over the wire ─────────────────────────────────────────────────────────

@pytest.fixture
def ask(monkeypatch):
    from api import player, player_remote
    who = {}
    monkeypatch.setattr(player, "_profile", lambda: who["id"])
    monkeypatch.setattr(player, "_shares", lambda pid: False)
    app = Flask(__name__)
    app.testing = True
    app.register_blueprint(player.bp)
    app.register_blueprint(player_remote.bp)

    @app.before_request
    def _who():
        g.profile_id, g.is_admin = who["id"], who["admin"]
        g.device = who["device"]

    c = app.test_client()

    def go(profile, method, path, json=None, admin=False, device=None):
        who.update(id=profile, admin=admin, device={"id": device} if device else {})
        r = c.open("/api/player" + path, method=method, json=json,
                   headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0"})
        return r.status_code, r.get_json()
    return go


BEAT = {"session": "home", "item_type": "track", "item_id": "1", "position": 5, "playing": True,
        "meta": {"title": "One"}, "remote": {"key": "pc", "volume": 50}}


def test_the_routes(ask, nudges):
    assert ask(ME, "POST", "/presence", BEAT)[1]["remote"] == {"orders": [], "watched": False, "known": False}
    code, got = ask(ME, "GET", "/remote/browsers?session=here&key=pc")
    assert code == 200 and [(b["session"], b["name"], b["same_browser"]) for b in got["browsers"]] == [
        ("home", "Chrome on Windows", True)]
    assert ask(ME, "GET", "/remote/browsers/home")[1]["browser"]["queue"] is None
    assert ask(ME, "PUT", "/remote/browsers/home/queue",
               {"items": [{"item_type": "track", "item_id": "1"}], "index": 0})[0] == 200
    assert ask(ME, "GET", "/remote/browsers/home")[1]["browser"]["queue"]["total"] == 1
    assert ask(ME, "PUT", "/remote/browsers/home/queue", {})[0] == 400
    assert ask(ME, "POST", "/remote/browsers/home/command", {"action": "next"})[0] == 200
    assert ask(ME, "POST", "/remote/browsers/home/command", {"action": "explode"})[0] == 400
    assert [o["action"] for o in ask(ME, "GET", "/remote/browsers/home/orders")[1]["orders"]] == ["next"]
    nudges.clear()
    assert ask(ME, "DELETE", "/presence?session=home")[0] == 200
    assert nudges == [("player:remote", "profile:1", "home", "changed")]
    assert ask(ME, "GET", "/remote/browsers")[1]["browsers"] == []


def test_an_admin_doesnt_drive_a_members_browser(ask):
    ask(OTHER, "POST", "/presence", {**BEAT, "session": "theirs"})
    assert ask(ME, "GET", "/remote/browsers", admin=True)[1]["browsers"] == []
    for method, path, body in (("GET", "", None), ("GET", "/orders", None), ("PUT", "/queue", {"items": []}),
                               ("POST", "/command", {"action": "pause"})):
        code, got = ask(ME, method, "/remote/browsers/theirs" + path, body, admin=True)
        assert (code, got["error"]) == (404, "not_found"), path


def test_a_paired_screens_beat_and_a_stopped_ones_bring_no_orders(ask):
    assert "remote" not in ask(ME, "POST", "/presence", BEAT, device=4)[1]
    ask(ME, "POST", "/presence", BEAT)
    presence.order_stop(ME, "home", "bedtime")
    got = ask(ME, "POST", "/presence", BEAT)[1]
    assert got["stop"] == {"message": "bedtime"} and "remote" not in got


def test_signed_out(ask):
    assert ask(None, "GET", "/remote/browsers")[0] == 401
    assert ask(None, "POST", "/remote/browsers/home/command", {"action": "pause"})[0] == 401
