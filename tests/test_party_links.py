"""a listening party's link: whoever opens it is in the room by name, hears the
room's songs and nothing else, and never runs it. it lasts as long as the
party, and nothing of the people here goes out with it but their names."""

from __future__ import annotations

import time

import pytest

web_server = pytest.importorskip("web_server")

from core.player import party_links as PL  # noqa: E402
from core.player import share_links as SL  # noqa: E402
from tests.test_playlist_share_links import REMOTE, _allow, _anyone, _as, _db, shelf  # noqa: E402,F401


@pytest.fixture(autouse=True)
def quiet():
    PL._said.clear()
    PL._songs.clear()


def _start(ids, *keys, pid=1, **more):
    r = _as(pid).post("/api/player/parties", json={"item_type": "track", "tracks": [ids[k] for k in keys or ("one", "two")],
                                                   "title": "Friday", **more})
    assert r.status_code == 201, r.data
    return r.get_json()["party"]


def _invite(party, pid=1):
    r = _as(pid).post("/api/share-links", json={"kind": "party", "id": party["id"]})
    assert r.status_code == 201, r.data
    return r.get_json()


def _come(shared, name="Ann"):
    r = _anyone(shared["path"].replace("/share/", "/api/shared/") + "/open", "POST", json={"name": name})
    assert r.status_code == 200, r.data
    return r.get_json()


def _ask(guest, path="", method="GET", **kw):
    return _anyone("/api/shared/party" + path, method, key=guest["key"], **kw)


def _host(party, pid=1):
    return _as(pid).get(f"/api/player/parties/{party['id']}").get_json()["party"]


def test_a_guest_comes_in_by_name_and_hears_what_the_room_hears(shelf):
    party = _start(shelf, "one", "two")
    shared = _invite(party)
    # it can't be swapped for a new address, so it doesn't say it can
    assert shared["link"]["kind"] == "party" and shared["link"]["state"] == "live" and not shared["link"]["persistent"]
    # the door says what it is, not who's in there or what's on
    door = _anyone(shared["path"].replace("/share/", "/api/shared/")).get_json()
    assert (door["title"], door["kind"], door["count"], door.get("items")) == ("Friday", "party", 0, None)
    assert "First" not in str(door)
    ann = _come(shared, "  Ann\n\x00 of   the North, with a very long name ")
    room = ann["party"]
    assert room["title"] == "Friday" and room["status"] == "playing" and room["is_member"]
    assert [s["title"] for s in room["music"]["songs"]] == ["First", "Second"]
    assert not room["is_host"] and not room["can_control"]
    # the host sees them come, by the name they gave and as a guest
    assert [li["count"] for li in _as(1).get("/api/share-links").get_json()["links"]
            if li["id"] == shared["link"]["id"]] == [1]
    seen = _host(party)
    guest = next(m for m in seen["members"] if not m["you"])
    assert guest["profile"]["name"] == "Ann of the North, with a (guest)" and guest["profile"]["guest"]
    assert seen["guest_link"] == "on"
    # the room's songs play, with lyrics and cover, another one doesn't
    for path, ok in ((f"/api/player/playable/track/{shelf['one']}", True),
                     (f"/api/player/playable/track/{shelf['out']}", False)):
        r = _anyone(path, key=ann["key"])
        assert (r.status_code == 200) == ok, (path, r.data)
    # a refresh of the page is the same guest again
    back = _anyone("/api/shared/visit", key=ann["key"]).get_json()
    assert back["party"]["id"] == party["id"] and len(back["party"]["members"]) == 2


def test_the_same_link_again_and_a_new_one_after_it_ended(shelf):
    party = _start(shelf)
    first = _invite(party)
    ann = _come(first)
    again = _invite(party)
    assert again["path"] == first["path"]
    assert _ask(ann).status_code == 200
    assert _as(1).delete(f"/api/share-links/{first['link']['id']}").status_code == 200
    assert _ask(ann).status_code == 410
    assert [m["you"] for m in _host(party)["members"]] == [True]
    assert _anyone(first["path"].replace("/share/", "/api/shared/")).status_code == 404
    assert _invite(party)["path"] != first["path"]


def test_a_guest_of_a_jukebox_only_picks(shelf):
    party = _start(shelf, "one", "two", sound="host", player="the-kitchen")
    ann = _come(_invite(party))
    music = ann["party"]["music"]
    # their own phone stays quiet, and the host's device is none of their business
    assert (music["sound"], music["plays"], music["can_add"]) == ("host", False, "yes")
    assert "the-kitchen" not in str(ann)
    songs = _ask(ann, "/songs", "POST", json={"tracks": [shelf["one"]]}).get_json()["party"]["music"]["songs"]
    # before the songs it began with
    assert [(s["title"], s["asked"], s["yours"]) for s in songs] == [("First", 0, False), ("First", 1, True), ("Second", 0, False)]


def test_nothing_of_the_people_here_goes_out_but_names(shelf):
    party = _start(shelf, "one", adds="host")
    ann = _come(_invite(party))
    _as(1).post(f"/api/player/parties/{party['id']}/chat", json={"kind": "chat", "body": "hi"})
    room = _ask(ann).get_json()["party"]
    assert room["host_profile_id"] == 0
    assert set(room["host_profile"]) <= {"name", "avatar_color"}
    assert [m["profile_id"] for m in room["members"]] == [0, 1]
    assert {m["profile_id"] for m in room["messages"]} == {0}
    assert "path" not in str(room["music"]).lower() and "avatar_url" not in str(room)
    song = room["music"]["songs"][0]
    assert song["added_by"] == 0 and "share_pic=" in song["artwork"]
    # the cover opens for them, one of an album that isn't in the room doesn't
    key = song["artwork"].split("share_pic=")[1]
    assert b"not_shared" not in _anyone(song["artwork"]).data
    with _db()._get_connection() as conn:
        other = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (shelf["out"],)).fetchone()[0]
    assert b"not_shared" in _anyone(f"/api/library/v2/artwork/album/{other}?size=thumb&share_pic={key}").data


def test_a_guest_never_runs_the_room(shelf):
    party = _start(shelf, "one", "two", control_mode="everyone", adds="everyone")
    ann = _come(_invite(party))
    room = _ask(ann).get_json()["party"]
    assert not room["can_control"]
    # the room's own routes don't take their key
    for path, method in ((f"/api/player/parties/{party['id']}", "GET"), (f"/api/player/parties/{party['id']}/state", "POST"),
                         (f"/api/player/parties/{party['id']}/songs", "POST"), (f"/api/player/parties/{party['id']}", "DELETE"),
                         ("/api/share-links", "GET"), ("/api/library/v2/quick-search?q=first", "GET")):
        assert _anyone(path, method, key=ann["key"], json={} if method == "POST" else None).status_code == 404, path
    second = room["music"]["songs"][1]["id"]
    # somebody else's song isn't theirs to take away
    assert _ask(ann, f"/songs/{second}", "POST", json={"action": "remove"}).status_code == 400
    assert len(_host(party)["music"]["songs"]) == 2


def test_the_room_ends_with_its_host_and_no_guest_takes_over(shelf):
    party = _start(shelf)
    shared = _invite(party)
    ann = _come(shared)
    assert _as(1).post(f"/api/player/parties/{party['id']}/leave").status_code == 200
    r = _ask(ann)
    assert r.status_code == 404 and "over" in r.get_json()["message"]
    assert _anyone(shared["path"].replace("/share/", "/api/shared/")).status_code == 404
    assert [r for r in SL._rows(_db(), "WHERE kind = 'party' AND ended_at IS NULL", ())] == []


def test_suggesting_and_adding_go_by_the_hosts_rules(shelf):
    party = _start(shelf, "one", adds="suggest")
    ann = _come(_invite(party))
    found = _ask(ann, "/find?q=Second").get_json()["songs"]
    assert [s["title"] for s in found] == ["Second"] and "share_pic=" in found[0]["artwork"]
    r = _ask(ann, "/songs", "POST", json={"tracks": [found[0]["track_id"]]})
    assert r.status_code == 200, r.data
    waiting = _host(party)["music"]["suggestions"]
    assert [(s["title"], s["profile"]["name"]) for s in waiting] == [("Second", "Ann (guest)")]
    # and they may take their own back
    mine = r.get_json()["party"]["music"]["suggestions"]
    assert [s["yours"] for s in mine] == [True]
    assert _ask(ann, f"/songs/{mine[0]['id']}", "POST", json={"action": "dismiss"}).status_code == 200
    assert _host(party)["music"]["suggestions"] == []


def test_a_guests_own_song_goes_out_and_is_never_moved(shelf):
    party = _start(shelf, "one", "two", adds="everyone")
    ann = _come(_invite(party))
    songs = _ask(ann, "/songs", "POST", json={"tracks": [shelf["one"]]}).get_json()["party"]["music"]["songs"]
    assert [s["yours"] for s in songs] == [False, False, True]
    assert _ask(ann, f"/songs/{songs[2]['id']}", "POST", json={"action": "move"}).status_code == 400
    assert len(_host(party)["music"]["songs"]) == 3
    assert _ask(ann, f"/songs/{songs[2]['id']}", "POST", json={"action": "remove"}).status_code == 200
    assert len(_host(party)["music"]["songs"]) == 2


def test_only_the_host_adds(shelf):
    party = _start(shelf, "one", adds="host")
    ann = _come(_invite(party))
    assert _ask(ann, "/find?q=Second").status_code == 403
    assert _ask(ann, "/songs", "POST", json={"tracks": [shelf["two"]]}).status_code == 400
    assert len(_host(party)["music"]["songs"]) == 1


def test_a_guest_finds_and_adds_only_what_the_host_may_play(shelf):
    from tests.test_playlist_share_links import _allow
    db = _db()
    pid = db.create_profile("Clean host", allowed_sides="both")
    try:
        _allow(pid, True, **{"music.hide_explicit": True})
        party = _start(shelf, "one", pid=pid, adds="everyone")
        ann = _come(_invite(party, pid))
        assert _ask(ann, "/find?q=Third").get_json()["songs"] == []
        r = _ask(ann, "/songs", "POST", json={"tracks": [shelf["rude"]]})
        assert r.status_code == 400
        assert _ask(ann, "/songs", "POST", json={"tracks": [shelf["two"]]}).status_code == 200
        assert [s["title"] for s in _ask(ann).get_json()["party"]["music"]["songs"]] == ["First", "Second"]
    finally:
        db.delete_profile(pid)


def test_who_may_not_share_cannot_invite_and_a_lost_right_shuts_the_door(shelf):
    db = _db()
    pid = db.create_profile("Loses it", allowed_sides="both")
    try:
        _allow(pid, True)
        party = _start(shelf, "one", pid=pid)
        assert _host(party, pid)["guest_link"] == "off"
        ann = _come(_invite(party, pid))
        _allow(pid, False)
        assert _host(party, pid)["guest_link"] == "no"
        assert _ask(ann).status_code in (404, 410)
        r = _as(pid).post("/api/share-links", json={"kind": "party", "id": party["id"]})
        assert r.status_code == 403
        # and never for somebody else's party
        other = _as(1).post("/api/share-links", json={"kind": "party", "id": party["id"]})
        assert other.status_code == 403
        assert _as(1).post("/api/share-links", json={"kind": "party", "id": "../../etc"}).status_code == 404
    finally:
        db.delete_profile(pid)


def test_the_host_puts_a_guest_out(shelf):
    party = _start(shelf)
    shared = _invite(party)
    ann, bob = _come(shared), _come(shared, "Bob")
    _ask(ann, "/chat", "POST", json={"kind": "chat", "body": "loud"})
    who = {m["profile"]["name"]: m["profile"].get("guest_id") for m in _host(party)["members"]}
    r = _as(1).delete(f"/api/player/parties/{party['id']}/guests/{who['Ann (guest)']}")
    assert r.status_code == 200
    assert _ask(ann).status_code == 410 and _ask(bob).status_code == 200
    left = _host(party)
    assert "Ann (guest)" not in [m["profile"]["name"] for m in left["members"]]
    # what they said keeps their name
    assert ("loud", "Ann (guest)") in [(m["body"], m["profile"]["name"]) for m in left["messages"]]
    # only the host does that
    db = _db()
    pid = db.create_profile("Member", allowed_sides="both")
    try:
        assert _as(pid).delete(f"/api/player/parties/{party['id']}/guests/{who['Bob (guest)']}").status_code in (400, 403)
        assert _ask(bob).status_code == 200
    finally:
        db.delete_profile(pid)


def test_full_and_too_much_talk(shelf, monkeypatch):
    party = _start(shelf)
    shared = _invite(party)
    monkeypatch.setattr(PL, "MAX_GUESTS", 1)
    ann = _come(shared)
    r = _anyone(shared["path"].replace("/share/", "/api/shared/") + "/open", "POST", json={"name": "Bob"})
    assert r.status_code == 429 and r.get_json()["error"] == "full"
    said = [_ask(ann, "/chat", "POST", json={"kind": "chat", "body": "hey"}).status_code for _ in range(PL.SAY_MOST + 1)]
    assert said == [200] * PL.SAY_MOST + [400]
    assert _ask(ann, "/chat", "POST", data=b"x" * (SL.SAID_LONG + 1)).status_code == 404


def test_someone_who_closed_the_page_is_gone_after_a_while(shelf):
    party = _start(shelf)
    ann = _come(_invite(party))
    assert len(_host(party)["members"]) == 2
    from core.player import parties
    with PL._player_db()._get_connection() as conn:
        conn.execute(f"UPDATE {parties.MEMBERS_TABLE} SET seen_at = ? WHERE profile_id < 0", (time.time() - PL.AWAY_SEC - 5,))
        conn.commit()
    assert len(_host(party)["members"]) == 1
    # the tab was only asleep
    assert _ask(ann).status_code == 200
    assert len(_host(party)["members"]) == 2
    # leaving by the button is at once
    assert _ask(ann, "/leave", "POST", json={}).status_code == 200
    assert len(_host(party)["members"]) == 1 and _ask(ann).status_code == 410


def test_a_key_of_another_kind_of_link_opens_no_room(shelf):
    party = _start(shelf)
    _invite(party)
    r = _as(1).post("/api/share-links", json={"kind": "album", "id": shelf["album"]})
    opened = _anyone(r.get_json()["path"].replace("/share/", "/api/shared/") + "/open", "POST").get_json()
    assert _ask(opened).status_code == 404
    assert _anyone("/api/shared/party", key="nonsense").status_code == 410
    assert _anyone("/api/shared/party", env=REMOTE).status_code in (401, 403, 404)


# ── the pin, browsing and the doorbell (#3121) ───────────────────────────

def _pin(shared, on=True, pid=1):
    return _as(pid).post(f"/api/share-links/{shared['link']['id']}/pin", json={"on": on})


@pytest.fixture
def tries():
    from api import share_links as api
    for limiter in (api._pins, api._pins_anywhere):
        limiter.reset()
    return api


def test_a_party_with_a_pin_lets_nobody_in_by_the_link_alone(shelf, tries):
    party = _start(shelf)
    shared = _invite(party)
    early = _come(shared, "Early")
    pin = _pin(shared).get_json()["link"]["pin"]
    assert len(pin) == 4 and pin.isdigit()
    door = shared["path"].replace("/share/", "/api/shared/")
    # the door says there's a pin, and not even what the party is called
    seen = _anyone(door).get_json()
    assert seen["pin"] is True and "Friday" not in str(seen)
    assert "Friday" not in _anyone(shared["path"]).get_data(as_text=True)
    asked = _anyone(door + "/open", "POST", json={"name": "Ann"})
    assert asked.status_code == 403 and asked.get_json()["error"] == "pin"
    wrong = f"{(int(pin) + 1) % 10_000:04d}"
    assert _anyone(door + "/open", "POST", json={"name": "Ann", "pin": wrong}).status_code == 403
    assert _anyone(door + "/open", "POST", json={"name": "Ann", "pin": pin}).get_json()["party"]["title"] == "Friday"
    # who was in before stays, and asking for the link again says the pin again
    assert _ask(early).status_code == 200
    assert _invite(party)["link"]["pin"] == pin


def test_a_new_pin_ends_the_old_one_and_off_is_off(shelf, tries):
    shared = _invite(_start(shelf))
    door = shared["path"].replace("/share/", "/api/shared/") + "/open"
    first = _pin(shared).get_json()["link"]["pin"]
    second = _pin(shared).get_json()["link"]["pin"]
    assert first != second
    assert _anyone(door, "POST", json={"name": "Ann", "pin": first}).status_code == 403
    assert _pin(shared, False).get_json()["link"]["pin"] is None
    assert _anyone(door, "POST", json={"name": "Ann"}).status_code == 200


def test_guessing_a_pin_is_stopped_after_a_few(shelf, tries):
    shared = _invite(_start(shelf))
    door = shared["path"].replace("/share/", "/api/shared/") + "/open"
    pin = _pin(shared).get_json()["link"]["pin"]
    wrong = [f"{(int(pin) + n) % 10_000:04d}" for n in range(1, 6)]
    # being asked for it isn't a try
    for _ in range(8):
        assert _anyone(door, "POST", json={"name": "Ann"}).status_code == 403
    assert [_anyone(door, "POST", json={"name": "Ann", "pin": w}).status_code for w in wrong] == [403] * 5
    late = _anyone(door, "POST", json={"name": "Ann", "pin": pin})
    assert late.status_code == 429 and late.get_json()["error"] == "slow_down"


def test_only_the_host_sets_the_pin_of_their_party(shelf):
    other = _db().create_profile("Kim")
    _allow(other, True)
    shared = _invite(_start(shelf))
    assert _pin(shared, pid=other).status_code == 404
    assert _as(1).post(f"/api/share-links/{shared['link']['id']}/pin", json={"on": "yes"}).status_code == 400


def test_a_guest_browses_only_where_they_may_add_and_only_what_plays(shelf):
    ann = _come(_invite(_start(shelf, "one", "two", adds="host")))
    assert _ask(ann, "/browse").status_code == 403
    ann = _come(_invite(_start(shelf, "one", "two", adds="everyone")))
    got = _ask(ann, "/browse").get_json()
    assert got["artists"] and got["more"] is False
    who = got["artists"][0]
    albums = _ask(ann, f"/browse?artist={who['id']}").get_json()
    assert albums["artist"]["name"] == who["name"] and albums["albums"]
    songs = _ask(ann, f"/browse?album={albums['albums'][0]['id']}").get_json()
    assert songs["album"]["title"] == albums["albums"][0]["title"] and songs["songs"][0]["track_id"]
    assert _ask(ann, "/browse?artist=999999").status_code == 404
    assert _ask(ann, "/browse?album=999999").status_code == 404
    assert "path" not in str(got) + str(albums) + str(songs)
    # and its covers open for them
    assert "share_pic=" in albums["albums"][0]["artwork"]
    assert b"not_shared" not in _anyone(albums["albums"][0]["artwork"]).data


def test_the_doorbell_rings_for_a_chat_and_when_someone_is_put_out(shelf):
    from core.player import party_bell
    party = _start(shelf)
    ann = _come(_invite(party))
    r = _ask(ann, "/events", buffered=False)
    assert r.status_code == 200 and r.mimetype == "text/event-stream"
    lines = r.iter_encoded()
    assert next(lines) == b": here\n\n"
    _as(1).post(f"/api/player/parties/{party['id']}/chat", json={"kind": "chat", "body": "hi"})
    assert next(lines) == b"data: changed\n\n"
    guest = next(m for m in _host(party)["members"] if not m["you"])["profile"]["guest_id"]
    assert PL.put_out(_db(), party["id"], guest)
    assert next(lines) == b"data: changed\n\n"
    r.close()
    assert not party_bell._ears
    # out: nothing more, and no other way in to it
    assert _ask(ann, "/events").status_code == 410
    assert _anyone("/api/shared/party/events").status_code in (401, 403, 404)


def test_the_doorbell_never_takes_every_request_thread(shelf, monkeypatch):
    from core.player import party_bell
    monkeypatch.setenv("SOULSYNC_REQUEST_THREADS", "8")
    party = _start(shelf)
    lines = [party_bell.listen(party["id"]) for _ in range(3)]
    assert [x is None for x in lines] == [False, False, True]
    r = _as(1).get(f"/api/player/parties/{party['id']}/events")
    assert r.status_code == 503 and r.get_json()["error"] == "busy"
    lines[0].close()
    r = _as(1).get(f"/api/player/parties/{party['id']}/events", buffered=False)
    assert r.status_code == 200
    r.close()
    lines[1].close()
    assert not party_bell._ears
    assert _as(1).get("/api/player/parties/0badcafe/events").status_code == 404


def test_the_doorbell_goes_past_the_gate_again(monkeypatch):
    import threading

    from core.player import party_bell
    now = [0.0]
    gone = []
    line = party_bell._Line(threading.Event(), lambda: gone.append(1), lambda: now[0])
    monkeypatch.setattr(party_bell, "BEAT", 0.01)
    assert next(line) == next(line) == ": here\n\n"
    now[0] = party_bell.LASTS + 1
    assert list(line) == [] and gone
