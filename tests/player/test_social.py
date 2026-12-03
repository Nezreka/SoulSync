"""the social layer: reactions at moments, the heat line, reactions and
replies on comments, send to, and the sender hearing back"""

from __future__ import annotations

import pytest
from flask import Flask

import api.player as player_api
import api.player_social as social_api
from core.player import notes, notifications, social


@pytest.fixture
def db(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setattr(player_api, "player_db", lambda: db)
    monkeypatch.setattr(player_api, "_may_see_title", lambda t, i: i != "secret")
    # profile 4 is a kid who can't see movie 666; 9 is the guest
    monkeypatch.setattr(social_api, "title_allowed_for", lambda pid, t, i: not (pid == 4 and i == "666"))
    monkeypatch.setattr(social_api, "_guest", lambda pid: pid == 9)
    monkeypatch.setattr(social_api, "_capped", lambda: False)
    import core.guest as guest
    monkeypatch.setattr(guest, "guest_ids", lambda *a, **k: frozenset({9}))
    player_api._who.update({"at": 1e18, "map": {2: {"name": "Ada"}, 3: {"name": "Bo"},
                                                 4: {"name": "Kid"}, 9: {"name": "Guest"}}})
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    app.register_blueprint(social_api.create_blueprint())
    yield app.test_client()
    player_api._who.update({"at": 0.0, "map": {}})


def _as(client, profile_id):
    with client.session_transaction() as sess:
        sess["profile_id"] = profile_id


def _told(db, pid):
    return [(n["kind"], n["title"], n["link"]) for n in notifications.list_for(db, pid)["notifications"]]


# ── reactions at moments ─────────────────────────────────────────────────

def test_reaction_set_is_curated_and_takes_the_emoji_or_its_id():
    assert social.reaction_id("joy") == "joy"
    assert social.reaction_id("\U0001F602") == "joy"
    assert social.reaction_id("❤") == "heart"          # with or without the variation selector
    assert len(social.QUICK) == 6 and set(social.QUICK) <= set(social.REACTION_IDS)
    with pytest.raises(social.SocialError):
        social.reaction_id("\U0001F4A9")                    # not in the set
    cat = social.catalogue()
    assert cat["attribution"].endswith("CC BY 4.0")
    assert all(r["codepoint"] for r in cat["reactions"])


def test_a_burst_of_the_same_reaction_is_one(db):
    a = social.react_at(db, 2, "movie", "7", 61.0, "fire")
    b = social.react_at(db, 2, "movie", "7", 62.5, "fire")
    c = social.react_at(db, 2, "movie", "7", 70.0, "fire")
    d = social.react_at(db, 2, "movie", "7", 62.0, "joy")
    assert b["id"] == a["id"] and b["merged"]
    assert len({a["id"], c["id"], d["id"]}) == 3
    with pytest.raises(social.SocialError):
        social.react_at(db, 2, "movie", "7", None, "fire")


def test_reactions_stay_out_of_the_notes_list(db):
    notes.add(db, 2, "movie", "7", "great", now=1)
    notes.add(db, 2, "movie", "7", "the heist", at=30, now=2)
    social.react_at(db, 2, "movie", "7", 61.0, "fire")
    assert [n["body"] for n in notes.list_for(db, 2, "movie", "7")] == ["great", "the heist"]


def test_moments_follow_whose_reactions_you_see(db):
    social.react_at(db, 2, "movie", "7", 10, "joy")
    social.react_at(db, 3, "movie", "7", 11, "joy")
    social.react_at(db, 3, "movie", "7", 500, "sob")
    assert len(social.moments(db, 2, "movie", "7")["reactions"]) == 3
    social.put_prefs(db, 2, {"see": "mine"})
    assert [r["at"] for r in social.moments(db, 2, "movie", "7")["reactions"]] == [10.0]
    social.put_prefs(db, 2, {"see": "off"})
    assert social.moments(db, 2, "movie", "7")["reactions"] == []
    with pytest.raises(social.SocialError):
        social.put_prefs(db, 2, {"see": "friends"})


def test_heat_and_peaks(db):
    for i, pid in enumerate([2, 3, 5, 6]):
        social.react_at(db, pid, "movie", "7", 600 + i, "scream")
    social.react_at(db, 2, "movie", "7", 3000, "joy")
    social.react_at(db, 3, "movie", "7", 3001, "joy")
    social.react_at(db, 5, "movie", "7", 5000, "sob")          # one alone is no peak
    got = social.moments(db, 2, "movie", "7", duration=6000, buckets=100)
    assert len(got["heat"]) == 100 and max(got["heat"]) == 1.0
    assert got["heat"][10] == 1.0 and got["heat"][50] == 0.5
    assert [(round(p["at"]), p["count"], p["emoji"]) for p in got["peaks"]] == [(602, 4, "scream"), (3000, 2, "joy")]
    assert got["activity"]["people"] == 3                       # not counting me
    assert social.activity_line(got["activity"], comments=2) == "3 people reacted · 2 comments"
    assert "heat" not in social.moments(db, 2, "movie", "7")    # no duration, no line


# ── comments: reactions and replies ──────────────────────────────────────

def test_replies_are_one_level_on_the_same_title(db):
    c = notes.add(db, 2, "movie", "7", "loved it", now=1)
    r = notes.add(db, 3, "movie", "7", "same", parent_id=c["id"], now=2)
    assert r["parent_id"] == c["id"]
    with pytest.raises(notes.NoteError):
        notes.add(db, 2, "movie", "7", "deeper", parent_id=r["id"])       # a reply to a reply
    with pytest.raises(notes.NoteError):
        notes.add(db, 2, "movie", "8", "elsewhere", parent_id=c["id"])    # another title
    mark = notes.add(db, 2, "movie", "7", None, at=5)
    with pytest.raises(notes.NoteError):
        notes.add(db, 2, "movie", "7", "on a mark", parent_id=mark["id"])
    assert [n["body"] for n in notes.list_for(db, 2, "movie", "7")] == ["loved it", "same", ""]
    social.toggle_note_reaction(db, 3, r["id"], "joy")
    assert notes.remove(db, 2, c["id"])                        # the comment takes its reply along
    assert notes.list_for(db, 2, "movie", "7") == [notes.list_for(db, 2, "movie", "7")[0]]
    assert social.note_reactions(db, 2, [r["id"]]) == {}


def test_comment_reactions_toggle_and_count(db):
    c = notes.add(db, 2, "movie", "7", "loved it")
    assert social.toggle_note_reaction(db, 3, c["id"], "heart")["counts"] == {"heart": 1}
    social.toggle_note_reaction(db, 2, c["id"], "heart")
    got = social.toggle_note_reaction(db, 3, c["id"], "heart")
    assert got["added"] is False and got["counts"] == {"heart": 1} and got["mine"] == []
    mark = notes.add(db, 2, "movie", "7", None, at=5)
    assert social.toggle_note_reaction(db, 3, mark["id"], "heart") is None


def test_comment_routes_tell_the_author(client, db):
    _as(client, 2)
    c = client.post("/api/player/notes/movie/7", json={"body": "loved it"}).get_json()["note"]
    _as(client, 3)
    r = client.post("/api/player/notes/movie/7", json={"body": "same", "parent_id": c["id"]})
    assert r.status_code == 200
    got = client.post(f"/api/player/note/{c['id']}/react", json={"emoji": "heart"}).get_json()
    assert got["reactions"] == {"heart": 1} and got["my_reactions"] == ["heart"]
    told = _told(db, 2)
    assert ("comment_reply", "Bo replied to your comment", "/player/movies/7") in told
    assert any(k == "comment_reply" and t.startswith("Bo reacted") for k, t, _ in told)
    listed = client.get("/api/player/notes/movie/7").get_json()["notes"]
    assert listed[0]["reactions"] == {"heart": 1} and listed[1]["parent_id"] == c["id"]
    # reacting to your own comment tells nobody
    _as(client, 2)
    client.post(f"/api/player/note/{c['id']}/react", json={"emoji": "joy"})
    assert not any("Ada" in t for _, t, _l in _told(db, 2))


# ── send to ──────────────────────────────────────────────────────────────

ITEM = {"item_type": "movie", "item_id": "7", "title": "Heat", "subtitle": "1995",
        "artwork": "/api/video/poster/7"}


def test_send_a_moment_arrives_and_is_heard_back(client, db):
    _as(client, 2)
    r = client.post("/api/player/social/send", json={"to": [3], "item": ITEM, "at": 3725,
                                                    "message": "the bank scene", "emoji": "fire"})
    assert r.status_code == 200 and r.get_json()["sent"] == 1
    [(kind, title, link)] = _told(db, 3)
    assert kind == "share" and title == "Ada sent you a moment in Heat at 1:02:05 \U0001F525"
    assert link.startswith("/player/shares/")
    _as(client, 3)
    home = client.get("/api/player/social").get_json()
    assert home["enabled"] and home["unseen"] == 1
    [s] = client.get("/api/player/social/inbox").get_json()["shares"]
    assert (s["from"]["name"], s["at"], s["message"], s["seen"]) == ("Ada", 3725.0, "the bank scene", False)
    one = client.get(f"/api/player/social/share/{s['id']}").get_json()
    assert one["share"]["seen"] and not one["mine"]
    # watching it through finishes it and tells Ada
    client.put("/api/player/progress", json={"item_type": "movie", "item_id": "7",
                                             "position_seconds": 50, "duration_seconds": 6000})
    assert client.get("/api/player/social/inbox").get_json()["shares"][0]["opened"]
    client.post("/api/player/progress/finish", json={"item_type": "movie", "item_id": "7",
                                                     "duration_seconds": 6000})
    assert client.get("/api/player/social/inbox").get_json()["shares"] == []
    assert ("share_reply", "Bo watched Heat", s["link"]) in _told(db, 2)
    # and a reaction back
    back = client.post(f"/api/player/social/share/{s['id']}/reply", json={"emoji": "hundred"})
    assert back.get_json()["share"]["reply_emoji"] == "hundred"
    assert any(t.startswith("Bo reacted \U0001F4AF to Heat") for _, t, _l in _told(db, 2))


def test_the_watcher_decides_whether_the_sender_hears(client, db):
    social.put_prefs(db, 3, {"tell_sender": False})
    _as(client, 2)
    client.post("/api/player/social/send", json={"to": [3], "item": ITEM})
    _as(client, 3)
    client.post("/api/player/progress/finish", json={"item_type": "movie", "item_id": "7", "duration_seconds": 60})
    assert not any(k == "share_reply" for k, _t, _l in _told(db, 2))


def test_an_episode_opens_a_sent_show(db):
    [s] = social.send(db, 2, [3], {"item_type": "show", "item_id": "40", "title": "Severance"})
    assert social.on_progress(db, 3, "episode", "401", True, parent_id="40") == []
    assert social.get_share(db, s["id"])["opened"] and not social.get_share(db, s["id"])["finished"]


def test_who_can_be_sent_what(client, db):
    _as(client, 2)
    people = client.get("/api/player/social/people").get_json()["people"]
    assert {p["name"] for p in people} == {"Bo", "Kid"}         # not me, not the guest
    # the kid can't see 666: left out by name, the rest still get it
    r = client.post("/api/player/social/send", json={"to": [3, 4], "item": dict(ITEM, item_id="666")})
    assert r.get_json()["skipped"] == ["Kid"] and r.get_json()["sent"] == 1
    only_kid = client.post("/api/player/social/send", json={"to": [4], "item": dict(ITEM, item_id="666")})
    assert only_kid.status_code == 400 and only_kid.get_json()["error"] == "nobody_can_see"
    assert client.post("/api/player/social/send", json={"to": [9], "item": ITEM}).status_code == 400
    assert client.post("/api/player/social/send", json={"to": [3], "item": dict(ITEM, item_id="secret")}).status_code == 404
    assert client.post("/api/player/social/send", json={"to": [2], "item": ITEM}).status_code == 400


def test_a_capped_profile_sends_no_free_text(db):
    [s] = social.send(db, 4, [2], ITEM, message="anything at all", emoji="joy", capped=True)
    assert s["message"] == "" and s["emoji"] == "joy"


def test_sending_is_capped_per_day_and_a_resend_replaces(db):
    for i in range(social.SENDS_PER_DAY):
        social.send(db, 2, [3], dict(ITEM, item_id=str(100 + i)), now=1000 + i)
    with pytest.raises(social.SocialError):
        social.send(db, 2, [3], ITEM, now=2000)
    assert social.send(db, 2, [3], ITEM, now=1000 + 86401)
    # the same title again while unopened: one row, the newer
    social.send(db, 5, [6], ITEM, message="one", now=1)
    social.send(db, 5, [6], ITEM, message="two", now=2)
    mine = social.inbox(db, 6, now=3)
    assert [s["message"] for s in mine] == ["two"]


def test_artwork_is_this_server_or_https_only(db):
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "//evil.example/x.png", "http://x/y.png"):
        assert social.send(db, 2, [3], dict(ITEM, artwork=bad))[0]["artwork"] is None
    assert social.send(db, 2, [3], dict(ITEM, artwork="https://image.tmdb.org/t/p/w500/a.jpg"))[0]["artwork"]


def test_shares_are_only_the_two_peoples(client, db):
    [s] = social.send(db, 2, [3], ITEM)
    _as(client, 5)
    assert client.get(f"/api/player/social/share/{s['id']}").status_code == 404
    assert client.post(f"/api/player/social/share/{s['id']}/reply", json={"emoji": "joy"}).status_code == 404
    assert client.delete(f"/api/player/social/share/{s['id']}").status_code == 404
    _as(client, 2)
    assert client.get(f"/api/player/social/share/{s['id']}").get_json()["mine"] is True
    # only the recipient answers or hides it
    assert client.post(f"/api/player/social/share/{s['id']}/reply", json={"emoji": "joy"}).status_code == 404
    _as(client, 3)
    assert client.delete(f"/api/player/social/share/{s['id']}").status_code == 200
    assert client.get("/api/player/social/inbox").get_json()["shares"] == []


def test_the_guest_takes_no_part(client, db):
    social.react_at(db, 2, "movie", "7", 10, "joy")
    _as(client, 9)
    home = client.get("/api/player/social").get_json()
    assert home["enabled"] is False and home["prefs"]["see"] == "off"
    assert client.get("/api/player/social/moments/movie/7").get_json()["reactions"] == []
    assert client.post("/api/player/social/react/movie/7", json={"at": 5, "emoji": "joy"}).status_code == 403
    assert client.post("/api/player/social/send", json={"to": [2], "item": ITEM}).status_code == 403
    assert client.get("/api/player/social/people").get_json()["people"] == []


def test_moment_routes(client, db):
    _as(client, 2)
    r = client.post("/api/player/social/react/episode/9", json={"at": 61, "emoji": "\U0001F631"})
    assert r.get_json()["reaction"]["emoji"] == "scream"
    assert client.post("/api/player/social/react/episode/9", json={"at": 61, "emoji": "nope"}).status_code == 400
    assert client.post("/api/player/social/react/episode/secret", json={"at": 61, "emoji": "joy"}).status_code == 404
    _as(client, 3)
    got = client.get("/api/player/social/moments/episode/9?duration=1200&buckets=60").get_json()
    assert got["reactions"][0]["name"] == "Ada" and len(got["heat"]) == 60
    assert got["line"] == "1 person reacted"


def test_a_deleted_profile_takes_its_social_rows(db):
    social.send(db, 2, [3], ITEM)
    social.put_prefs(db, 2, {"see": "mine"})
    c = notes.add(db, 3, "movie", "7", "hi")
    social.toggle_note_reaction(db, 2, c["id"], "joy")
    social.forget_profile(db, 2)
    assert social.inbox(db, 3) == [] and social.get_prefs(db, 2)["see"] == "everyone"
    assert social.note_reactions(db, 3, [c["id"]]) == {}
