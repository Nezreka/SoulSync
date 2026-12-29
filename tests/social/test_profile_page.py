"""the profile page: its look (a template and an accent, two names and nothing
else), the songs and covers it gets from your library, and you aren't somebody
to befriend"""

from __future__ import annotations

import sqlite3

import pytest

from core.social import looks, page
from tests import lib2_seed
from tests.social.test_api_social import _joined, _Node, _own_pile, _seed_plays, rig  # noqa: F401

GROUP = "11111111-2222-3333-4444-555555555555"


# ── the look ─────────────────────────────────────────────────────────────

def test_only_names_we_know_are_kept_and_shown(rig):  # noqa: F811
    client = rig["app"].test_client()
    me, = _joined(rig, "Mee")
    save = lambda **f: client.post("/api/social/profile/save", json={"profile_id": me, **f})  # noqa: E731
    for name in looks.TEMPLATES:
        assert save(template_id=name).status_code == 200
        assert rig["player_db"].get_social_profile(me)["template_id"] == name
    for key in looks.ACCENTS:
        assert save(accent=key).status_code == 200
    for bad in ({"template_id": "rainbow"}, {"template_id": 5}, {"template_id": ["paper"]}, {"accent": "#ff0000"},
                {"accent": {"a": 1}}, {"template_id": "paper; background: url(//e.x)"}):
        said = save(**bad)
        assert said.status_code == 400 and "no such" in said.get_json()["message"]
    kept = rig["player_db"].get_social_profile(me)
    assert (kept["template_id"], kept["accent"]) == (looks.TEMPLATES[-1], looks.ACCENTS[-1])
    # back to the default
    assert save(template_id="", accent=None).status_code == 200
    kept = rig["player_db"].get_social_profile(me)
    assert (kept["template_id"], kept["accent"]) == (None, None)


def test_garbage_in_the_database_is_the_default_look(rig):  # noqa: F811
    me, mate = _joined(rig, "Mee", "Mate")
    rig["player_db"].update_social_profile(mate, template_id="<script>", accent="url(//e.x)")
    client = rig["app"].test_client()
    seen = client.get(f"/api/social/view/mate?profile_id={me}").get_json()["profile"]
    assert (seen["template_id"], seen["accent"]) == ("midnight", None)
    rig["player_db"].update_social_profile(mate, template_id="neon_nights", accent="pink")
    seen = client.get(f"/api/social/view/mate?profile_id={me}").get_json()["profile"]
    assert (seen["template_id"], seen["accent"]) == ("neon_nights", "pink")
    card = client.get(f"/api/social/overview?profile_id={me}").get_json()["household"][0]
    assert (card["template_id"], card["accent"]) == ("neon_nights", "pink")


def test_a_strangers_look_is_a_name_or_the_default(rig, monkeypatch):  # noqa: F811
    me, = _joined(rig, "Mee")
    _Node(monkeypatch, bob={"id": "p", "handle": "bob", "display_name": "B", "template_id": "sunset_vinyl",
                            "accent": "purple", "joined": "2026-12"},
          eve={"id": "q", "handle": "eve", "display_name": "E", "template_id": "x' onload=", "accent": 7,
               "joined": "yesterday"})
    see = lambda who: rig["app"].test_client().get(f"/api/social/view/{who}?profile_id={me}").get_json()  # noqa: E731
    bob, eve = see("bob"), see("eve")
    assert (bob["profile"]["template_id"], bob["profile"]["accent"], bob["since"]) == ("sunset_vinyl", "purple", "2026-12")
    assert (eve["profile"]["template_id"], eve["profile"]["accent"], eve["since"]) == ("midnight", None, None)


def test_a_table_from_before_the_templates_gets_the_columns(tmp_path):
    from database.player_database import PlayerDatabase

    path = tmp_path / "player.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE social_profiles_local (profile_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL "
                     "DEFAULT 0, profile_key TEXT, sin_profile_id TEXT, owner_private_key_enc TEXT, owner_public_key "
                     "TEXT, handle TEXT, display_name TEXT, bio TEXT, avatar_data_url TEXT, avatar_color TEXT, "
                     "visibility TEXT NOT NULL DEFAULT 'code_only', show_now_playing INTEGER NOT NULL DEFAULT 0, "
                     "show_top_plays INTEGER NOT NULL DEFAULT 1, show_playlists INTEGER NOT NULL DEFAULT 1, friend_code "
                     "TEXT, accepted_friend_count INTEGER NOT NULL DEFAULT 0, last_synced_at REAL, last_error TEXT, "
                     "hidden_at REAL)")
        conn.execute("INSERT INTO social_profiles_local (profile_id, handle) VALUES (3, 'old')")
    db = PlayerDatabase(str(path))
    assert db.get_social_profile(3)["template_id"] is None
    assert db.update_social_profile(3, template_id="paper", accent="red")["template_id"] == "paper"
    assert db.get_social_profile(3)["handle"] == "old"


def _publisher(rig, monkeypatch, refuse):  # noqa: F811
    """a metasync that keeps what it was sent; `refuse` says no to a payload"""
    from core.player import playlist_catalog as CAT
    from core.social import metasync_social as MS

    me, = _joined(rig, "Mee")
    sent = []

    def call(config, method, path, **kw):
        if path != "/local/social/profile":
            return True, {}
        sent.append(kw["json"])
        no = refuse(kw["json"])
        return (False, no) if no else (True, {"id": "sin-1", "friend_code": "SS-1"})
    monkeypatch.setattr(CAT, "configured", lambda config: True)
    monkeypatch.setattr(CAT, "_call", call)
    return me, sent, lambda: MS.sync_profile(rig["player_db"], rig["music_db"], rig["config"], me)


def test_the_default_look_isnt_sent_at_all(rig, monkeypatch):  # noqa: F811
    me, sent, sync = _publisher(rig, monkeypatch, lambda p: None)
    assert sync()["ok"] and not {"template_id", "accent"} & set(sent[-1])
    rig["player_db"].update_social_profile(me, template_id="midnight")
    assert sync()["ok"] and "template_id" not in sent[-1]
    rig["player_db"].update_social_profile(me, template_id="paper", accent="blue")
    assert sync() | {"profile": 0} == {"ok": True, "profile": 0}
    assert (sent[-1]["template_id"], sent[-1]["accent"]) == ("paper", "blue")


@pytest.mark.parametrize("words", ["unknown field: {}", "{} must be one of: midnight, paper"])
def test_an_older_metasync_still_gets_the_rest_of_the_profile(rig, monkeypatch, words):  # noqa: F811
    # it turns a profile down over one field it doesn't know
    def old(payload):
        extra = [k for k in payload if k in ("template_id", "accent")]
        return {"error": "invalid_social_profile", "pools": [
            {"error": "SIN said 400: {'error': 'invalid_social_profile', "
                      f"'details': ['{words.format(extra[0])}']}}"}]} if extra else None
    me, sent, sync = _publisher(rig, monkeypatch, old)
    rig["player_db"].update_social_profile(me, template_id="mono", bio="hi")
    said = sync()
    assert said["ok"] and said["look_waits"] is True and len(sent) == 2
    assert "template_id" not in sent[1] and sent[1]["bio"] == "hi"
    row = rig["player_db"].get_social_profile(me)
    assert row["template_id"] == "mono" and row["last_error"] is None      # kept here, and tried again tomorrow
    # the page says so
    said = rig["app"].test_client().post("/api/social/profile/save", json={"profile_id": me, "accent": "red"})
    assert said.get_json()["sent"] is True and said.get_json()["look_waits"] is True


def test_any_other_no_is_still_a_no(rig, monkeypatch):  # noqa: F811
    me, sent, sync = _publisher(rig, monkeypatch, lambda p: {"error": "invalid_social_profile", "pools": [
        {"error": "{'details': ['bio must be a string']}"}]})
    rig["player_db"].update_social_profile(me, template_id="mono")
    assert sync()["ok"] is False and len(sent) == 1


def test_a_hidden_profile_leaves_no_look_behind(rig, monkeypatch):  # noqa: F811
    from core.social import metasync_social as MS

    me, sent, sync = _publisher(rig, monkeypatch, lambda p: None)
    rig["player_db"].update_social_profile(me, template_id="mono", accent=None)
    assert sync()["ok"]
    assert MS.hide_profile(rig["player_db"], rig["config"], me) == {"ok": True}
    assert "template_id" not in sent[-1]


def test_your_own_page_says_when_the_look_isnt_out_there(rig, monkeypatch):  # noqa: F811
    me, = _joined(rig, "Mee", template_id="paper")
    node = _Node(monkeypatch, mee={"id": "p", "handle": "mee", "display_name": "Mee", "created_at": "2026-12-28T09:00:00Z"})
    see = lambda: rig["app"].test_client().get(f"/api/social/view/mee?profile_id={me}").get_json()  # noqa: E731
    body = see()
    assert body["profile"]["template_id"] == "paper" and body["own"]["look_waits"] is True
    assert body["since"] == "2026-12"
    node.answers["mee"] = {**node.answers["mee"], "template_id": "paper"}
    assert see()["own"]["look_waits"] is False


# ── you aren't somebody to befriend ──────────────────────────────────────

def test_you_cant_ask_yourself(rig, monkeypatch):  # noqa: F811
    me, = _joined(rig, "Mee", friend_code="SS-AAAA-BBBB")
    node = _Node(monkeypatch, search={"results": [{"id": "1", "handle": "Mee", "display_name": "Mee"},
                                                  {"id": "2", "handle": "meeple", "display_name": "Meeple"}]})
    client = rig["app"].test_client()
    found = client.get(f"/api/social/search?q=mee&profile_id={me}").get_json()["results"]
    assert [(f["handle"], f["you"]) for f in found] == [("Mee", True), ("meeple", False)]
    for target in ({"target_handle": "@MEE"}, {"target_code": " ss-aaaa-bbbb "}):
        said = client.post("/api/social/friends/request", json={"profile_id": me, **target})
        assert said.status_code == 400 and said.get_json()["message"] == "that's you"
    assert not [path for _, path in node.asked if path.endswith("request")]
    assert client.post("/api/social/friends/request",
                       json={"profile_id": me, "target_handle": "meeple"}).status_code == 200


# ── what the page gets from your library ─────────────────────────────────

@pytest.fixture
def shelf(rig):  # noqa: F811
    db = rig["music_db"]
    with db._get_connection() as conn:
        song = lib2_seed.track(conn, "Bjork", "Homogenic", "Joga", track_number=1)
        lib2_seed.track(conn, "Sade", "Love Deluxe", "Pearls", track_number=1, owned=False)
        album = conn.execute("SELECT id FROM lib2_albums WHERE title = 'Homogenic'").fetchone()[0]
        conn.commit()
    return db, song, album


def test_their_songs_are_yours_where_you_have_them(shelf):
    from core.library2.sql_util import ambient_scope

    db, song, album = shelf
    out = page.songs(db, [
        {"title": "Joga", "artist": "Bjork", "album": "Homogenic", "play_count": 9, "duration_ms": 1},
        {"title": "Pearls", "artist": "Sade", "album": "Love Deluxe", "play_count": 4, "release_group_mbid": GROUP},
        {"title": "Nowhere", "artist": "Nobody", "play_count": 2, "release_group_mbid": "../../x"},
        {"title": "", "artist": "Blank"}, "junk"], scope=ambient_scope(), hide_explicit=False)
    assert [(s["position"], s["track_id"], s["album_id"], s["unplayable"], s["play_count"]) for s in out] == [
        (1, song, album, None, 9), (2, None, None, "missing", 4), (3, None, None, "missing", 2)]
    assert [s["image_url"] for s in out] == [
        None, f"https://coverartarchive.org/release-group/{GROUP}/front-250", None]
    assert page.songs(db, None, scope=ambient_scope(), hide_explicit=False) == []


def test_their_albums_have_a_cover_and_your_copy(shelf):
    db, _song, album = shelf
    out = page.albums(db, [{"title": "homogenic ", "artist": "BJORK", "play_count": 5},
                           {"title": "Love Deluxe", "artist": "Sade", "play_count": 3, "release_group_mbid": GROUP}, 7])
    assert [(a["title"], a["album_id"], a["play_count"]) for a in out] == [("homogenic ", album, 5), ("Love Deluxe", None, 3)]
    assert out[0]["image_url"] is None and GROUP in out[1]["image_url"]
    assert page.albums(db, None) == []


def _snap(artists, genres=()):
    return {"period_6m": {"top_artists": [{"name": n, "play_count": c} for n, c in artists],
                          "top_genres": [{"name": n, "share": s} for n, s in genres]}}


def test_what_you_share_comes_with_who_plays_it_how_much(shelf):
    db, *_ = shelf
    mine = _snap([("Bjork", 40), ("Sade", 2), ("Zed", 9)], [("Trip Hop", 0.4), ("Soul", 0.1)])
    theirs = _snap([("BJORK", 30), ("Sade", 90), ("Zed", 9)], [("trip hop", 0.2), ("Soul", 0.5), ("Rock", 0.3)])
    out = page.shared_artists(db, ["Sade", "Bjork", "Zed"], mine, theirs)
    assert [(a["name"], a["mine"], a["theirs"]) for a in out] == [("Bjork", 40, 30), ("Zed", 9, 9), ("Sade", 2, 90)]
    assert out[0]["artist_id"] and out[1]["artist_id"] is None
    assert page.shared_genres(mine, theirs) == ["trip hop", "Soul"]
    assert page.shared_genres(None, theirs) == []


def test_the_page_puts_it_together(rig, shelf):  # noqa: F811
    db, song, album = shelf
    me, mate = _joined(rig, "Mee", "Mate", show_top_plays=True, show_now_playing=True)
    for pid in (me, mate):
        _own_pile(db, pid)
        _seed_plays(db, pid, "Bjork")
    body = rig["app"].test_client().get(f"/api/social/view/mate?profile_id={me}").get_json()
    month = body["profile"]["stats_snapshot"]["period_30d"]
    assert {"track_id", "album_id", "unplayable", "play_count"} <= set(month["top_tracks"][0])
    assert "album_id" in body["profile"]["stats_snapshot"]["top_albums"][0]
    assert [a["name"] for a in body["shared"]] == ["Bjork"] and body["shared"][0]["mine"] == 3
    # your own page has nothing to compare
    own = rig["app"].test_client().get(f"/api/social/view/mee?profile_id={me}").get_json()
    assert (own["shared"], own["shared_genres"], own["taste_match"], own["taste_breakdown"]) == ([], [], None, None)


def test_what_they_play_now_comes_with_your_copy(shelf):
    from core.library2.sql_util import ambient_scope

    db, song, album = shelf
    now = {"track_title": "Joga", "artist_name": "Bjork", "album_name": "Homogenic", "duration_ms": 1000,
           "position_ms": 10, "paused": False, "updated_at": 1, "release_group_mbid": GROUP}
    out = page.playing(db, now, scope=ambient_scope(), hide_explicit=False)
    assert out["song"]["track_id"] == song and out["song"]["album_id"] == album and "release_group_mbid" not in out
    assert page.playing(db, None, scope=ambient_scope(), hide_explicit=False) is None


def test_the_page_knows_the_same_names():
    """the names are kept in python and drawn in typescript"""
    import re
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2]
              / "webui/src/routes/player/social/-looks.ts").read_text(encoding="utf-8")
    for const, names in (("TEMPLATE_IDS", looks.TEMPLATES), ("ACCENT_KEYS", looks.ACCENTS)):
        listed = re.search(rf"export const {const} = \[(.*?)\]", source, re.S).group(1)
        assert re.findall(r"'(\w+)'", listed) == list(names)
