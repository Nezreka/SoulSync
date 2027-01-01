"""what a linked friend's server can reach here: the player's read routes, as
a profile that exists only on its request, held to the share its admin gave."""

from __future__ import annotations

import json

import pytest

web_server = pytest.importorskip("web_server")

from core.connect.identity import ServerIdentity  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.friends import links as F  # noqa: E402
from core.friends import sharing as SH  # noqa: E402
from core.friends import store as S  # noqa: E402
from core.friends import wire as W  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}
FRIEND = ServerIdentity(key=bytes([11] * 32).hex())
STRANGER = ServerIdentity(key=bytes([12] * 32).hex())


@pytest.fixture
def friend(monkeypatch):
    db = web_server.get_database()
    row = S.save_link(db, lookup_id=FRIEND.lookup_id, public_key=FRIEND.public_key, name="Alex's place",
                      addresses=[], cert_fingerprint="ab" * 32, own_secret=S.new_secret(),
                      their_secret=S.new_secret())
    SH._reset_for_tests()
    yield row
    S.remove(db, row["id"])
    SH.forget(db, FRIEND.lookup_id)


def _share(**kw):
    SH.save_share(web_server.get_database(), FRIEND.lookup_id, {**SH.NOTHING, **kw})


def _ask(path, who=FRIEND, env=REMOTE, method="GET", viewer="Mia", sign_as=None):
    headers = W.sign(who, sign_as or F._identity().lookup_id, path, b"", method="GET")
    headers[SH.VIEWER_HEADER] = viewer
    c = web_server.app.test_client()
    return c.open(path, method=method, headers=headers, environ_overrides=env)


@pytest.mark.parametrize("name, header, read", [
    ("José", "José", "José"),                               # as every version sends it
    ("Иван", "UTF-8''%D0%98%D0%B2%D0%B0%D0%BD", "Иван"),
    ("caf\udce9", "UTF-8''caf%3F", "caf?"),                # bytes that are no letter
    ("Two\r\nLines", "UTF-8''Two%0D%0ALines", "TwoLines"),
])
def test_the_viewers_name_in_a_header(name, header, read):
    assert SH.write_viewer(name) == header
    assert SH.read_viewer(header) == read


def test_nothing_is_shared_until_the_admin_says(friend):
    r = _ask("/api/player/libraries")
    assert (r.status_code, r.get_json()["error"]) == (403, "nothing_shared")
    _share(libraries=[1])
    r = _ask("/api/player/libraries")
    assert r.status_code == 200, r.data
    names = {lib["kind"] for lib in r.get_json().get("libraries", [])}
    assert names == {"movie"}            # the TV library wasn't given


def test_only_the_shared_routes_and_only_to_read(friend):
    _share(libraries=[1, 2])
    for path in ("/api/profiles", "/api/settings", "/api/player/progress", "/api/games/sessions",
                 "/api/devices", "/api/friend-servers"):
        assert _ask(path).status_code in (403, 404), path
    assert _ask("/api/player/libraries", method="POST").status_code == 404
    assert _ask("/api/player/libraries", env={}).status_code == 404       # the web port


def test_a_stranger_a_wrong_signature_and_an_ended_link_learn_nothing(friend):
    _share(libraries=[1])
    assert _ask("/api/player/libraries", who=STRANGER).get_json()["error"] == "not_linked"
    assert _ask("/api/player/libraries", sign_as=STRANGER.lookup_id).status_code == 403
    path = "/api/player/libraries"
    headers = W.sign(FRIEND, F._identity().lookup_id, path + "?x=1", b"", method="GET")
    r = web_server.app.test_client().get(path, headers=headers, environ_overrides=REMOTE)
    assert r.status_code == 403                                            # signed for another address
    S.update(web_server.get_database(), friend["id"], state=S.ENDED)
    assert _ask("/api/player/libraries").get_json()["error"] == "not_linked"


def test_it_is_a_profile_that_records_nothing_and_is_in_no_list(friend):
    from core.guest import is_guest
    _share(libraries=[1])
    assert is_guest(SH.virtual_id(friend["id"]))
    profiles = web_server.get_database().get_all_profiles()
    assert all(p["id"] >= 0 for p in profiles)


def test_youtube_downloads_are_in_no_share(friend, monkeypatch):
    import api.player as player
    asked = []

    def read(movies, shows, youtube, *, force=False):
        asked.append((bool(movies), bool(shows), bool(youtube)))
        return {"movies": [], "shows": [], "recent_episodes": [], "youtube": [{"id": "abc", "title": "Mine"}]}
    monkeypatch.setattr(player, "_read_catalog", read)
    _share(libraries=[1, 2])
    for path in ("/api/player/video-catalog", "/api/player/video-catalog?guide=1"):
        got = _ask(path)
        assert got.status_code == 200 and got.get_json()["youtube"] == [] and got.get_json()["kinds"]["youtube"] is False
    assert asked and not any(y for _m, _s, y in asked)


def test_a_title_page_is_what_can_be_played_not_how_it_is_kept(friend, monkeypatch):
    from api.video import get_video_db

    def ep(n, owned):
        return {"id": n, "episode_number": n, "title": f"E{n}", "owned": owned, "monitored": True,
                "wanted": None if owned else "wanted"}
    show = {"id": 5, "kind": "show", "title": "Bluey", "content_rating": "TV-Y", "tmdb_id": None,
            "monitored": True, "locked_fields": ["title"], "release_group_block": ["X"], "preferred_sources": ["usenet"],
            "season_count": 3, "episode_total": 4, "episode_owned": 2, "seasons": [
                {"season_number": 0, "episode_monitored": 1, "episodes": [ep(1, False)]},
                {"season_number": 1, "episode_monitored": 2, "episodes": [ep(2, True), ep(3, False)]},
                {"season_number": 2, "episode_monitored": 1, "episodes": [ep(4, True)]}]}
    monkeypatch.setattr(type(get_video_db()), "show_detail", lambda *a, **k: json.loads(json.dumps(show)))
    monkeypatch.setattr("api.video.kids.library_title_allowed", lambda *a, **k: True)
    _share(libraries=[1, 2])
    r = _ask("/api/video/detail/show/5")
    assert r.status_code == 200, r.data
    got = r.get_json()
    assert [(s["season_number"], [e["id"] for e in s["episodes"]]) for s in got["seasons"]] == [(1, [2]), (2, [4])]
    assert (got["season_count"], got["episode_total"], got["episode_owned"]) == (2, 2, 2)
    for word in ("wanted", "monitored", "locked_fields", "release_group", "preferred_sources", "hands_off"):
        assert word not in r.get_data(as_text=True)


def test_a_token_address_plays_for_the_friend_and_nobody_else(friend, monkeypatch, tmp_path):
    """a roku plays from the address alone, fetched through its own server"""
    import api.player_stream as PS
    import core.player.playable as P
    from core.permissions import can
    f = tmp_path / "movie.mp4"
    f.write_bytes(b"0123456789" * 20)

    def resolve(item_type, item_id, part=None):
        if not can(None, "movies.access"):
            raise P.Refused(403, "not_allowed", "That isn't part of your profile.")
        return P.Source("file", "video/mp4", path=str(f), duration=100.0, verdict={"verdict": "yes"},
                        extra={"file": {"size_bytes": 200}}, private={"video_codec": "h264", "audio_codec": "aac"})
    monkeypatch.setattr(P, "resolve", resolve)
    monkeypatch.setattr(PS, "_probe_cast_media", lambda source: ("h264", "aac", 100.0))
    monkeypatch.setattr(PS, "_video_facts", lambda source: {})
    _share(libraries=[1])
    with web_server.app.app_context():
        theirs, admins, other = (PS._sign_cast_token(pid, "movie", "5", None)
                                 for pid in (SH.virtual_id(friend["id"]), 1, SH.virtual_id(friend["id"] + 1)))
    paths = ("/api/player/token-stream/movie/5?ct=", "/api/player/token-transcode/movie/5/index.m3u8?ct=")
    for path in paths:
        assert _ask(path + theirs).status_code == 200, path
        # someone else's token, and theirs without the friend's signature
        assert _ask(path + admins).status_code == 401 and _ask(path + other).status_code == 401
        assert web_server.app.test_client().get(path + theirs, environ_overrides=REMOTE).status_code == 401
    # what they share now decides, not what they shared when it was made
    _share(libraries=[2])
    assert [_ask(path + theirs).status_code for path in paths] == [403, 403]


def test_streams_at_once(friend):
    _share(libraries=[1], streams=1)
    live = {"id": friend["id"], "share": {"streams": 1}, "viewer": "Mia"}
    assert SH.admit_play(live, "movie", "1", now=0)
    assert SH.admit_play(live, "movie", "1", now=10)                        # the same play, another range
    assert not SH.admit_play({**live, "viewer": "Leo"}, "movie", "2", now=11)
    assert SH.admit_play(live, "movie", "3", now=12)                        # Mia moved on
    assert SH.admit_play({**live, "viewer": "Leo"}, "movie", "2", now=12 + SH.STREAM_QUIET + 1)


def test_where_files_are_and_who_lives_here_never_leave():
    out = SH.scrub({"title": "Up", "file_path": "D:/Movies/Up.mkv", "poster": "/api/video/poster/movie/1",
                    "files": [{"path": "/mnt/media/up.mkv", "size": 1}], "note": "C:\\x", "watched_by": [1],
                    "profile_id": 3, "server_url": "http://plex:32400", "share": "\\\\nas\\movies"})
    assert out == {"title": "Up", "poster": "/api/video/poster/movie/1", "files": [{"size": 1}], "note": None,
                   "share": None}


def test_the_share_is_checked():
    libs = [{"id": 1, "kind": "movie"}, {"id": 2, "kind": "show"}, {"id": 9, "kind": "home"}]
    ok = SH.clean({"libraries": [2, 1, 1], "max_rating": "PG-13", "max_kbps": 6000, "streams": 2}, libs)
    assert ok == {"libraries": [1, 2], "music": False, "max_rating": "PG-13", "max_kbps": 6000, "streams": 2,
                  "copies": "off", "copy_day": {"movie": 3, "episode": 20, "track": 200}}
    for bad in ({"libraries": [9]}, {"libraries": [1], "max_rating": "NC-17"}, {"libraries": [1], "streams": 0},
                {"libraries": [1], "max_kbps": 100}, {"libraries": ["x"]}, None):
        with pytest.raises(SH.ShareError):
            SH.clean({"streams": 1, **bad} if isinstance(bad, dict) else bad, libs)
    assert SH.perms(ok, libs) == {"movies.access": True, "tv.access": True, "video.library": True,
                                  "music.access": False, "music.library": False, "music.hide_explicit": True,
                                  "movies.max_rating": "PG-13", "tv.max_rating": "follow"}


def test_every_shared_route_is_real_and_reads(friend):
    rules = {}
    for r in web_server.app.url_map.iter_rules():
        rules.setdefault(r.rule, set()).update(r.methods)
    for rule in SH.ROUTES:
        assert rule in rules, rule
        assert "GET" in rules[rule], rule


def test_every_picture_a_card_shows_is_shared(friend):
    """the episode cards' show banner wasn't: every one was blank at a friend's"""
    from core.player import card_art
    urls = [*card_art.episode_art(1, 2, 3, True, True, True).values(), *card_art.episode_art(1, 2, 3, True, False, False).values(),
            *card_art.movie_art(4, True, True).values()]
    adapter = web_server.app.url_map.bind("localhost")
    rules = {adapter.match(u.split("?")[0], method="GET", return_rule=True)[0].rule for u in urls}
    assert len(rules) == 3 and rules <= SH.ROUTES, rules - SH.ROUTES


def test_the_admin_sets_the_share(friend):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = 1
    got = c.get(f"/api/friend-servers/{friend['id']}/share").get_json()
    assert got["share"]["libraries"] == [] and {"movie", "show"} <= {lib["kind"] for lib in got["libraries"]}
    r = c.put(f"/api/friend-servers/{friend['id']}/share", json={"libraries": [1], "max_rating": "PG",
                                                                  "max_kbps": 4000, "streams": 1})
    assert r.status_code == 200, r.data
    assert SH.share_of(web_server.get_database(), FRIEND.lookup_id)["max_rating"] == "PG"
    assert c.put(f"/api/friend-servers/{friend['id']}/share", json={"libraries": [77]}).status_code == 400
