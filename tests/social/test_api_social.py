"""api/social.py: the webui contract, with the household path working
with no node configured at all"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

from api import social as api_social
from core.settings import ConfigManager
from database.music_database import MusicDatabase
from database.player_database import PlayerDatabase

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music.db"))
    monkeypatch.setenv("SOULSYNC_CONFIG_PATH", str(tmp_path / "config.json"))
    config = ConfigManager(str(tmp_path / "config.json"))  # no node_url: unconfigured
    music_db = MusicDatabase(str(tmp_path / "music.db"))
    player_db = PlayerDatabase(str(tmp_path / "player.db"))
    # everybody here agreed long ago. asking is tested in test_rules_and_reports.py
    monkeypatch.setattr(api_social.rules, "accepted", lambda db, pid: True)
    api_social.configure(get_database=lambda: music_db, config_manager=config,
                         get_player_database=lambda: player_db)
    app = Flask(__name__)
    app.register_blueprint(api_social.create_blueprint())
    return {"app": app, "music_db": music_db, "player_db": player_db, "config": config}


def _seed_plays(music_db, profile_id, artist, plays=3):
    from core.listening_scope import listening_owner

    owner = listening_owner(music_db, profile_id)
    conn = music_db._get_connection()
    try:
        for i in range(plays):
            stamp = (NOW - timedelta(days=1, seconds=profile_id * 100 + i)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "INSERT INTO listening_history (track_id, title, artist, album, played_at, "
                "duration_ms, server_source, profile_id) VALUES (?, ?, ?, 'Alb', ?, 60000, 'test', ?)",
                (f"{profile_id}-{artist}-{i}", f"{artist} Song {i}", artist, stamp, owner))
        conn.commit()
    finally:
        conn.close()


def _own_pile(music_db, profile_id):
    """a profile with its own listenbrainz account reads its own pile,
    not the shared one (core/listening_scope)"""
    conn = music_db._get_connection()
    try:
        conn.execute("UPDATE profiles SET listenbrainz_token = 'tok' WHERE id = ?", (profile_id,))
        conn.commit()
    finally:
        conn.close()


def test_overview_household_without_node(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Me")
    housemate = music_db.create_profile("Mate")
    _own_pile(music_db, me)
    _own_pile(music_db, housemate)
    _seed_plays(music_db, me, "Shared Band")
    _seed_plays(music_db, housemate, "Shared Band")
    for pid, handle in ((me, "me"), (housemate, "mate")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle,
                                        display_name=handle.title())
    client = rig["app"].test_client()
    body = client.get(f"/api/social/overview?profile_id={me}").get_json()
    assert body["profile"]["handle"] == "me"
    assert body["friends"] == [] and body["incoming"] == [] and body["outgoing"] == []
    assert body["baselines_telemetry"] is None  # no node, no baselines
    assert len(body["household"]) == 1
    card = body["household"][0]
    assert card["source"] == "household"
    assert card["profile_id"] == housemate
    assert card["handle"] == "mate"
    # identical listening: artist overlap is total (0.7 of the score);
    # neither snapshot has genre data, so the genre third contributes 0
    assert card["taste_match"] == 70.0
    assert card["stats_snapshot"]["period_30d"]["play_count"] == 3
    assert card["presence"] is None


def test_view_household_handle(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Me")
    housemate = music_db.create_profile("Mate")
    _own_pile(music_db, me)
    _own_pile(music_db, housemate)
    _seed_plays(music_db, me, "Band A")
    _seed_plays(music_db, housemate, "Band B")
    for pid, handle in ((me, "me"), (housemate, "mate")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle)
    client = rig["app"].test_client()
    body = client.get(f"/api/social/view/mate?profile_id={me}").get_json()
    assert body["profile"]["source"] == "household"
    assert body["taste_match"] == 0.0
    assert [a["name"] for a in body["in_their_rotation"]] == ["Band B"]
    assert body["playlists"] == []


def test_profile_save_without_node_keeps_local_row(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Saver")
    client = rig["app"].test_client()
    body = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": True, "handle": "@Saver", "display_name": "Saver",
        "visibility": "public", "show_now_playing": True}).get_json()
    # enabled but no node: the save is recorded, and that nobody else can see it is said
    assert body["ok"] is True and body["sent"] is False and "MetaSync" in body["message"]
    row = player_db.get_social_profile(me)
    assert row["enabled"] is True and row["handle"] == "saver"
    assert row["owner_public_key"]  # identity was made locally regardless


def test_profile_save_disabled_and_delete(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Quiet")
    client = rig["app"].test_client()
    body = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": False, "handle": "quiet"}).get_json()
    assert body["ok"] is True and body["profile"]["handle"] == "quiet"
    body = client.post("/api/social/profile/delete", json={"profile_id": me}).get_json()
    assert body["ok"] is True
    assert player_db.get_social_profile(me) is None


def test_search_without_node_says_so(rig):
    music_db = rig["music_db"]
    me = music_db.create_profile("Searcher")
    client = rig["app"].test_client()
    body = client.get(f"/api/social/search?q=any&profile_id={me}").get_json()
    assert body["ok"] is False and body["message"]


def _as_profile(client, pid):
    client.application.secret_key = "social-test-secret"
    with client.session_transaction() as sess:
        sess["profile_id"] = pid


def test_member_cannot_act_as_another_profile(rig):
    # the repo convention (api/helpers target_profile_or_error): a
    # plain member's named profile_id is ignored — the call acts on
    # THEIR profile, never the named one
    music_db, player_db = rig["music_db"], rig["player_db"]
    admin = 1                                     # the built-in admin: the victim
    member = music_db.create_profile("Member")    # profile 2: the caller
    for pid, handle in ((admin, "admin1"), (member, "member1")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle)
    client = rig["app"].test_client()
    _as_profile(client, member)
    body = client.post("/api/social/profile/delete", json={"profile_id": admin}).get_json()
    assert body["ok"] is True  # the member deleted their OWN profile
    assert player_db.get_social_profile(member) is None
    assert player_db.get_social_profile(admin) is not None  # untouched
    # reads too: the overview answers for the member, not the named id
    body = client.get(f"/api/social/overview?profile_id={admin}").get_json()
    assert body["profile"] is None  # member's row is gone; admin's never leaks


def test_household_cards_respect_the_subjects_toggles(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Me")
    shy = music_db.create_profile("Shy")
    secretive = music_db.create_profile("Secretive")
    _own_pile(music_db, shy)
    _own_pile(music_db, secretive)
    _seed_plays(music_db, shy, "Shy Band")
    _seed_plays(music_db, secretive, "Secret Band")
    for pid, handle in ((me, "me"), (shy, "shy"), (secretive, "secretive")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle)
    # shy: plays public, presence off. secretive: friends_only.
    player_db.update_social_profile(shy, show_top_plays=True, show_now_playing=False,
                                    show_playlists=True, visibility="public")
    player_db.update_social_profile(secretive, show_top_plays=True, show_now_playing=True,
                                    show_playlists=True, visibility="friends_only")
    from core.player import presence as player_presence

    for pid in (shy, secretive):
        player_presence.forget_profile(pid)  # the store is process-global
        player_presence.beat(pid, {"session": f"s-{pid}", "item_type": "track",
                                   "item_id": f"t-{pid}", "playing": True, "position": 1.0, "duration": 100.0,
                                   "meta": {"title": "Live Song", "subtitle": "Live Band",
                                            "parent_title": "Live Album"}},
                             shared=True)
    client = rig["app"].test_client()
    body = client.get(f"/api/social/overview?profile_id={me}").get_json()
    cards = {c["handle"]: c for c in body["household"]}
    # shy shows their snapshot (toggle on) but no presence (toggle off),
    # even though a shared live session exists
    assert cards["shy"]["stats_snapshot"] is not None
    assert cards["shy"]["presence"] is None
    # friends_only shows the card and nothing else at home either
    assert cards["secretive"]["stats_snapshot"] is None
    assert cards["secretive"]["presence"] is None
    assert cards["secretive"]["playlists"] == []
    for pid in (shy, secretive):
        player_presence.forget_profile(pid)


def test_household_presence_hides_unshared_sessions(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Me")
    mate = music_db.create_profile("Mate")
    for pid, handle in ((me, "me"), (mate, "mate")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle,
                                        show_now_playing=True, visibility="public")
    from core.player import presence as player_presence

    player_presence.forget_profile(mate)  # the store is process-global
    player_presence.beat(mate, {"session": "s-mate", "item_type": "track",
                                "item_id": "t-mate", "playing": True, "position": 1.0, "duration": 100.0,
                                "meta": {"title": "Hidden Song", "subtitle": "Band",
                                         "parent_title": "Album"}},
                         shared=False)  # the player said: not shared
    client = rig["app"].test_client()
    body = client.get(f"/api/social/overview?profile_id={me}").get_json()
    assert body["household"][0]["presence"] is None
    player_presence.forget_profile(mate)


def test_profile_save_validates_like_sin_would(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Valid")
    other = music_db.create_profile("Other")
    player_db.create_social_profile(other, profile_key="k" * 64)
    player_db.update_social_profile(other, handle="taken")
    client = rig["app"].test_client()
    # reserved handle
    resp = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": True, "handle": "admin"})
    assert resp.status_code == 400 and resp.get_json()["ok"] is False
    # malformed handle
    resp = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": True, "handle": "Bad Handle!"})
    assert resp.status_code == 400
    # a handle another profile on THIS server already uses
    resp = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": True, "handle": "taken"})
    assert resp.status_code == 400
    # an over-long bio
    resp = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": False, "bio": "x" * 281})
    assert resp.status_code == 400
    # and a clean save still lands
    resp = client.post("/api/social/profile/save", json={
        "profile_id": me, "enabled": False, "handle": "valid", "display_name": "Valid"})
    assert resp.status_code == 200 and resp.get_json()["ok"] is True
    # the local view never carries the profile_key bearer token
    assert "profile_key" not in resp.get_json()["profile"]


def test_blend_creates_a_real_playlist(rig):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Blender")
    housemate = music_db.create_profile("Mate")
    _own_pile(music_db, me)
    _own_pile(music_db, housemate)
    _seed_plays(music_db, me, "Band A")
    _seed_plays(music_db, housemate, "Band B")
    for pid, handle in ((me, "me"), (housemate, "mate")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle)
    client = rig["app"].test_client()
    body = client.post("/api/social/blend", json={"profile_id": me, "target_handle": "mate"}).get_json()
    assert body["ok"] is True
    assert body["name"] == "Blend with @mate"
    assert body["track_count"] == 6  # 3 + 3, nothing owned (no lib2 tracks seeded)
    assert body["owned_count"] == 0 and body["missing_count"] == 6
    tracks = music_db.get_mirrored_playlist_tracks(body["playlist_id"], profile_id=me)
    assert len(tracks) == 6
    # it's a playlist of theirs, and blending again makes that one new
    again = client.post("/api/social/blend", json={"profile_id": me, "target_handle": "@mate"}).get_json()
    assert again["playlist_id"] == body["playlist_id"]
    from core.playlists import user_playlists
    mine, = user_playlists.list_playlists(music_db, me)
    assert mine["name"] == "Blend with @mate" and mine["track_count"] == 6


def _joined(rig, *names, **shows):
    out = []
    for name in names:
        pid = rig["music_db"].create_profile(name)
        rig["player_db"].create_social_profile(pid, profile_key="k" * 64)
        rig["player_db"].update_social_profile(pid, enabled=True, handle=name.lower(), **shows)
        out.append(pid)
    return out


def test_the_households_plays_are_nobodys_own(rig):
    # without an account of their own somebody reads the shared pile: sent
    # out under their name, that's somebody else's listening
    me, mate = _joined(rig, "Mee", "Mate")
    _seed_plays(rig["music_db"], me, "Admins Band")
    client = rig["app"].test_client()
    body = client.get(f"/api/social/overview?profile_id={me}").get_json()
    assert body["listening"] == "shared"
    assert body["household"][0]["stats_snapshot"] is None and body["household"][0]["taste_match"] is None
    from core.social import metasync_social as MS
    row = rig["player_db"].get_social_profile(me)
    assert MS.build_payload(rig["player_db"], rig["music_db"], rig["config"], row)["stats_snapshot"] == {}
    said = client.post("/api/social/blend", json={"profile_id": me, "target_handle": "mate"})
    assert said.status_code == 400 and "ListenBrainz" in said.get_json()["message"]
    # the admin's pile is theirs, with the others' plays in it: that's told
    assert client.get("/api/social/overview?profile_id=1").get_json()["listening"] == "household"
    _own_pile(rig["music_db"], me)
    _own_pile(rig["music_db"], mate)
    assert client.get("/api/social/overview?profile_id=1").get_json()["listening"] == "own"


def test_the_right_is_asked_on_every_route(rig):
    from core.permissions import CATALOGUE, declared_access
    from core.social.access import PERMISSION
    rules = [r for r in rig["app"].url_map.iter_rules() if r.rule.startswith("/api/social/")]
    assert len(rules) == 14
    for rule in rules:
        # who may only share playlists agrees to the rules as well
        wanted = (("perm_any", (PERMISSION, "share.links")) if rule.rule.startswith("/api/social/rules")
                  else ("perm", PERMISSION))
        assert declared_access(rig["app"].view_functions[rule.endpoint]) == wanted, rule.rule
    assert PERMISSION in CATALOGUE


def test_strangers_are_not_for_children(rig):
    from core import permission_store
    from core.permissions import BUILTIN_TEMPLATES, can
    from core.social.access import allowed
    kids = next(x for x in BUILTIN_TEMPLATES if x["slug"] == "kids")["perms"]
    assert kids["music.social"] is False
    db = rig["music_db"]
    with db._get_connection() as conn:
        kept = conn.execute("SELECT perms FROM permission_templates WHERE slug = 'kids'").fetchone()[0]
    assert '"music.social": false' in kept
    pid = db.create_profile("Grown")
    assert allowed(db, pid) is can(permission_store.context_for(db, pid), "music.social") is True
    assert allowed(db, 99999) is False


class _Node:
    def __init__(self, monkeypatch, **answers):
        from core.player import playlist_catalog as CAT
        self.asked = []
        self.answers = answers
        monkeypatch.setattr(CAT, "configured", lambda config: True)
        monkeypatch.setattr(CAT, "_call", self._call)

    def _call(self, config, method, path, **kw):
        self.asked.append((method, path))
        for part, answer in self.answers.items():
            if path.endswith(part):
                return answer if isinstance(answer, tuple) else (True, answer)
        return True, {}


def test_a_strangers_page_brings_nothing_that_phones_home(rig, monkeypatch):
    # an address as a picture or a colour would tell its server who is looking
    me, = _joined(rig, "Mee")
    _Node(monkeypatch, bob={"id": "p1", "handle": "bob", "display_name": "Bob",
                            "avatar_data_url": "https://evil.example/x.webp", "avatar_color": "url(//e.x/a)",
                            "profile_key": "secret",
                            "playlists": [{"entry_key": "e", "name": "Mix", "share_url": "javascript:alert(1)"}]})
    body = rig["app"].test_client().get(f"/api/social/view/bob?profile_id={me}").get_json()
    assert body["profile"]["avatar_data_url"] == "" and body["profile"]["avatar_color"] == ""
    assert body["playlists"] == []
    assert "secret" not in str(body)


def test_their_playlists_come_with_a_way_to_follow_them(rig, monkeypatch):
    from core.player import follow_origin as O
    monkeypatch.setattr(O, "outside", lambda origin: True)
    me, = _joined(rig, "Mee")
    link = "https://music.example.org/share/" + "a" * 32
    _Node(monkeypatch, bob={"id": "p1", "handle": "bob", "display_name": "Bob", "playlists": [
        {"entry_key": "e", "name": "Mix", "share_url": link, "mode": "mirror", "track_count": 1,
         "tracks": [{"title": "One", "artist": "Band"}]}]})
    found = rig["app"].test_client().get(f"/api/social/view/bob?profile_id={me}").get_json()["playlists"]
    assert [(p["name"], p["share_url"], p["already_followed"]) for p in found] == [("Mix", link, False)]


def test_your_own_page_shows_what_others_see(rig, monkeypatch):
    music_db, player_db = rig["music_db"], rig["player_db"]
    me = music_db.create_profile("Mee")
    _own_pile(music_db, me)
    _seed_plays(music_db, me, "Band A")
    player_db.create_social_profile(me, profile_key="k" * 64)
    player_db.update_social_profile(me, enabled=True, handle="mee", bio="hi", show_top_plays=True)
    ask = lambda: rig["app"].test_client().get(f"/api/social/view/mee?profile_id={me}").get_json()  # noqa: E731

    # without metasync: what this server would send
    body = ask()
    assert (body["profile"]["bio"], body["profile"]["display_name"]) == ("hi", "Mee")
    assert body["profile"]["stats_snapshot"]["period_30d"]["play_count"] == 3
    assert (body["taste_match"], body["in_their_rotation"]) == (None, [])
    assert body["own"] == {"on_metasync": False, "look_waits": False, "visibility": "code_only", "show_top_plays": True,
                           "show_playlists": True}
    # switched off, it isn't on the page either
    player_db.update_social_profile(me, show_top_plays=False)
    body = ask()
    assert body["profile"]["stats_snapshot"] is None and body["own"]["show_top_plays"] is False
    # with metasync: how it stands there
    node = _Node(monkeypatch, mee={"id": "p1", "handle": "mee", "display_name": "Out there", "bio": "old"})
    body = ask()
    assert (body["profile"]["display_name"], body["profile"]["bio"]) == ("Out there", "old")
    assert body["own"]["on_metasync"] is True and "k" * 64 not in str(body)
    node.answers["mee"] = (False, {"error": "not_found"})
    assert ask()["own"]["on_metasync"] is False


def test_a_friend_request_says_what_metasync_said(rig, monkeypatch):
    me, = _joined(rig, "Mee")
    _Node(monkeypatch, request=(False, {"error": "blocked"}))
    client = rig["app"].test_client()
    said = client.post("/api/social/friends/request", json={"profile_id": me, "target_handle": "bob"})
    assert said.status_code == 502 and "can't be sent" in said.get_json()["message"]
    said = client.post("/api/social/friends/request", json={"profile_id": me, "target_handle": "../x"})
    assert said.status_code == 404
    said = client.post("/api/social/friends/request", json={"profile_id": me, "target_code": "SS/../x"})
    assert "friend code" in said.get_json()["message"]


def test_a_friend_code_typed_small_is_the_same_code(rig, monkeypatch):
    # metasync only knows it in capitals, and a phone's keyboard starts small
    me, = _joined(rig, "Mee")
    node = _Node(monkeypatch)
    sent = []
    from core.player import playlist_catalog as CAT
    monkeypatch.setattr(CAT, "_call", lambda config, method, path, **kw:
                        sent.append((kw.get("json") or {}).get("target_code")) or node._call(config, method, path, **kw))
    rig["app"].test_client().post("/api/social/friends/request",
                                  json={"profile_id": me, "target_code": " ss-7kq2-m9xd "})
    assert "SS-7KQ2-M9XD" in sent


def test_metasync_being_away_is_told_and_the_house_still_shows(rig, monkeypatch):
    me, mate = _joined(rig, "Mee", "Mate")
    rig["player_db"].update_social_profile(me, sin_profile_id="sin-1")
    node = _Node(monkeypatch, friends=(False, {"error": "node_unreachable"}))
    body = rig["app"].test_client().get(f"/api/social/overview?profile_id={me}").get_json()
    assert body["trouble"] and body["friends"] == [] and len(body["household"]) == 1
    assert len(node.asked) == 1         # and nothing else is waited for


def test_a_search_metasync_never_answered_is_not_an_empty_one(rig, monkeypatch):
    me = rig["music_db"].create_profile("Searcher")
    client = rig["app"].test_client()
    monkeypatch.setattr(api_social.MS, "search", lambda *a, **k: {"ok": False, "error": "MetaSync didn't answer"})
    answer = client.get(f"/api/social/search?q=any&profile_id={me}")
    assert answer.status_code == 502 and "MetaSync" in answer.get_json()["message"]


def test_a_phone_is_the_profile_it_picked_an_admins_too(rig, monkeypatch):
    """a browser's admin may look after somebody. a phone lies around: naming
    another profile in the request changes nothing"""
    import api.helpers as helpers
    import core.profile_context as context
    from flask import g

    music_db, player_db = rig["music_db"], rig["player_db"]
    me, other = music_db.create_profile("Me"), music_db.create_profile("Mate")
    for pid, handle in ((me, "me"), (other, "mate")):
        player_db.create_social_profile(pid, profile_key="k" * 64)
        player_db.update_social_profile(pid, enabled=True, handle=handle, display_name=handle.title())
    monkeypatch.setattr(helpers, "may_name_profile", lambda request: True)
    monkeypatch.setattr(context, "get_current_profile_id", lambda: me)
    phone = []

    @rig["app"].before_request
    def _a_device():
        g.device_auth = bool(phone)

    client = rig["app"].test_client()
    assert client.get(f"/api/social/overview?profile_id={other}").get_json()["profile"]["handle"] == "mate"
    phone.append(True)
    assert client.get(f"/api/social/overview?profile_id={other}").get_json()["profile"]["handle"] == "me"
    asked = []
    monkeypatch.setattr(api_social.MS, "friend_respond", lambda db, config, pid, *a: asked.append(pid) or {"ok": True})
    assert client.post("/api/social/friends/respond", json={"profile_id": other, "friendship_id": "1", "action": "accept"}).status_code == 200
    assert asked == [me]
    # its own page is made and changed there too, and nobody else's
    said = client.post("/api/social/profile/save", json={"profile_id": other, "display_name": "Kitchen", "enabled": True}).get_json()
    assert said["profile"]["handle"] == "me" and said["profile"]["display_name"] == "Kitchen"
    assert player_db.get_social_profile(other)["display_name"] == "Mate"
    # and taken back there, whoever else it names
    assert client.post("/api/social/profile/delete", json={"profile_id": other}).get_json()["ok"] is True
    assert player_db.get_social_profile(me) is None and player_db.get_social_profile(other) is not None
