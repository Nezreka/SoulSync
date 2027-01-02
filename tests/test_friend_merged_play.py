"""a song that's at a merged friend's plays here (core/friends/merged_play.py):
picked in a list or known by name, on any player, under the listener's limits.
this server is its own friend here (tests/test_friend_place.py)"""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core.friends import merged as M  # noqa: E402
from core.friends import place as P  # noqa: E402
from core.friends import sharing as SH  # noqa: E402
from core.friends import store as S  # noqa: E402
from tests.test_friend_music import songs  # noqa: E402,F401
from tests.test_friend_place import _client, friend  # noqa: E402,F401

FIND = "/api/player/music/missing"
SOUND = b"ID3" + bytes(range(256)) * 40


@pytest.fixture
def played(friend, songs, tmp_path):  # noqa: F811
    """the friend shares music, and it's in the lists here"""
    db, fid = web_server.get_database(), friend["row"]["id"]
    file = tmp_path / "open.mp3"
    file.write_bytes(SOUND)
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET path = ?, format = 'mp3', size = ? WHERE track_id IN (?, ?)",
                     (str(file), len(SOUND), songs["clean"], songs["bad"]))
        conn.commit()
    SH.save_share(db, friend["row"]["lookup_id"], {**SH.NOTHING, "music": True})
    SH._reset_for_tests()
    M.set_on(db, fid, True)
    assert M.sync(db, S.get(db, fid), pause=lambda s: None) >= 2
    friend["sent"].clear()
    return {**friend, **songs, "id": fid, "file": file}


def _ask(who=1, title="Open Song", artist="Friendly Band", **more):
    return _client(who).post(FIND, json={"title": title, "artist": artist, **more})


def test_a_song_picked_in_a_list_plays(played):
    got = _ask(friend={"id": played["id"], "song": played["clean"]}).get_json()
    assert got["success"] and got["service"] == "Alex's place" and got["clip"] is False
    assert got["key"].startswith(f"f{played['id']}-{played['clean']}")
    r = _client().get(got["url"])
    assert r.status_code == 200 and r.data == SOUND
    part = _client().get(got["url"], headers={"Range": "bytes=3-9"})
    assert part.status_code == 206 and part.data == SOUND[3:10]
    # a player that sends no headers
    r = web_server.app.test_client().get(got["stream_url"])
    assert r.status_code == 200 and r.data == SOUND


def test_it_plays_for_a_name_in_another_alphabet(played, monkeypatch):
    monkeypatch.setattr(P, "viewer_name", lambda profile, *, tell: "Иван")
    got = _ask(friend={"id": played["id"], "song": played["clean"]}).get_json()
    assert _client().get(got["url"]).data == SOUND
    for _path, headers in played["sent"]:
        headers["X-Friend-Viewer"].encode("latin-1")        # all a header can hold


def test_one_known_by_name_is_found_there_first(played, monkeypatch):
    from core.player import missing_songs
    monkeypatch.setattr(missing_songs, "find", lambda *a, **k: pytest.fail("looked online"))
    assert _ask().get_json()["key"].startswith(f"f{played['id']}-{played['clean']}")


def test_it_plays_with_the_online_ones_switched_off(played):
    from core.player import settings
    from database.player_database import get_player_database
    db = get_player_database()
    settings.put(db, 1, {"play_missing_songs": False})
    try:
        assert _ask().status_code == 200
        assert _ask(title="Nobody Has It").status_code == 409
    finally:
        settings.put(db, 1, {"play_missing_songs": True})


@pytest.fixture
def online(monkeypatch):
    from core.player import missing_songs
    monkeypatch.setattr(missing_songs, "find", lambda *a, **k: {"key": "s1", "clip": False})


def test_a_friend_that_is_away_is_not_waited_for(played, online):
    played["offline"]()
    assert _ask(friend={"id": played["id"], "song": played["clean"]}).get_json()["key"] == "s1"


def test_what_they_deleted_is_forgotten_and_looked_for_elsewhere(played, online):
    with web_server.get_database()._get_connection() as conn:
        conn.execute("DELETE FROM lib2_track_files WHERE track_id = ?", (played["clean"],))
        conn.commit()
    assert _ask(friend={"id": played["id"], "song": played["clean"]}).get_json()["key"] == "s1"
    played["sent"].clear()
    assert _ask().get_json()["key"] == "s1" and played["sent"] == []


def test_not_for_someone_who_may_not_visit(played, online):
    db = web_server.get_database()
    kid = db.create_profile("Play kid", allowed_sides="both")
    key = _ask().get_json()["key"]
    try:
        P.set_visitors(db, played["id"], [1])
        assert _ask(kid, friend={"id": played["id"], "song": played["clean"]}).get_json()["key"] == "s1"
        assert _client(kid).get(f"{FIND}/{key}").status_code == 404
        P.set_visitors(db, played["id"], [1, kid])
        assert _client(kid).get(f"{FIND}/{key}").status_code == 200
    finally:
        db.delete_profile(kid)


def test_a_clean_listener_hears_no_explicit_song(played, online, monkeypatch):
    rude = {"title": "Rude Song", "friend": {"id": played["id"], "song": played["bad"]}}
    key = _ask(**rude).get_json()["key"]
    assert key.startswith("f")
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda *a, **k: True)
    assert _ask(**rude).get_json()["key"] == "s1"
    assert _client().get(f"{FIND}/{key}").status_code == 404


def test_once_its_off_nothing_of_it_plays(played, online):
    key = _ask().get_json()["key"]
    M.set_on(web_server.get_database(), played["id"], False)
    assert _client().get(f"{FIND}/{key}").status_code == 404
    assert _ask().get_json()["key"] == "s1"


@pytest.mark.parametrize("key", ["f1", "f1-", "f1-2x", "f-1-2", "f1-2/../3", "f99999-1"])
def test_a_made_up_address_goes_nowhere(played, key):
    assert _client().get(f"{FIND}/{key}").status_code == 404
    assert not [p for p, _h in played["sent"] if "stream" in p]
