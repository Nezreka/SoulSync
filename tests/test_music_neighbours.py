"""music neighbours: what listeners like you play and you haven't."""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from core import listenbrainz_neighbours as N
from core import listenbrainz_public
from core.listenbrainz_manager import ListenBrainzManager


def song(name, artist, plays=10, **more):
    return {"name": name, "artist": artist, "album": "", "plays": plays, "mbid": "", "release_mbid": "", **more}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """a listenbrainz with a few people on it, and this server's history"""
    w = SimpleNamespace(alike=[], month={}, mine=[], artists=[], asked=[])

    def recordings(user, range_="month", limit=100):
        w.asked.append((user, range_))
        return w.mine if user == "me" else w.month.get(user, [])

    monkeypatch.setattr(listenbrainz_public, "similar_users", lambda user: w.alike)
    monkeypatch.setattr(listenbrainz_public, "user_top_recordings", recordings)
    monkeypatch.setattr(listenbrainz_public, "user_top_artists", lambda user: [{"name": a} for a in w.artists])
    monkeypatch.setattr(ListenBrainzManager, "_fetch_cover_art_parallel", lambda self, rows: None)
    path = str(tmp_path / "music.db")
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE profiles (id INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE listening_history (title TEXT, artist TEXT, profile_id INTEGER)")
    w.manager = ListenBrainzManager(path, profile_id=1, token="", base_url="")
    w.manager.client = SimpleNamespace(username="me", base_url="https://api.listenbrainz.org/1",
                                       is_authenticated=lambda: True)

    def played(*rows, profile_id=1):
        with sqlite3.connect(path) as conn:
            conn.executemany("INSERT INTO listening_history VALUES (?, ?, ?)", [(*r, profile_id) for r in rows])
    w.played = played
    w.songs = lambda: [t["track_name"] for t in w.manager.get_cached_tracks(N.PLAYLIST_ID)]
    return w


def person(name, similarity):
    return {"name": name, "similarity": similarity}


def test_the_songs_of_people_like_you_that_you_have_not_played(world):
    world.alike = [person("ada", 0.6), person("bo", 0.4)]
    world.month = {"ada": [song("Heard here", "Someone", 50), song("New", "Nobody", 40), song("Both", "Band", 5)],
                   "bo": [song("Both", "Band", 30), song("Heard there", "Other", 20)]}
    world.mine = [song("Heard There", "Other")]
    world.artists = ["Band"]
    world.played(("heard HERE", "Someone feat. A Guest"))
    assert N.update(world.manager) == "new"
    # the one both play comes first
    assert world.songs() == ["Both", "New"]
    card = world.manager.get_cached_playlists(N.TYPE)[0]
    assert (card["title"], card["creator"], card["track_count"]) == ("From listeners like you", "ada and bo", 2)
    assert card["annotation"]["people"] == [
        {"name": "ada", "similarity": 0.6, "shared": ["Band"]}, {"name": "bo", "similarity": 0.4, "shared": ["Band"]}]


def test_somebody_elses_plays_here_are_not_yours(world):
    world.alike = [person("ada", 0.6)]
    world.month = {"ada": [song("Theirs", "Band")]}
    world.played(("Theirs", "Band"), profile_id=2)
    N.update(world.manager)
    assert world.songs() == ["Theirs"]


def test_one_artist_does_not_fill_it(world):
    world.alike = [person("ada", 0.6)]
    world.month = {"ada": [song(f"Song {i}", "Band", 90 - i) for i in range(9)] + [song("Last", "Other", 1)]}
    N.update(world.manager)
    assert world.songs() == ["Song 0", "Song 1", "Last"]


def test_one_song_under_two_recordings_is_not_two_people():
    twice = [{"similarity": 0.5, "songs": [song("A", "X", 10, mbid="1"), song("A", "X", 10, mbid="2"),
                                           song("B", "Y", 10)]},
             {"similarity": 0.3, "songs": [song("B", "Y", 10)]}]
    assert [s["name"] for s in N.pick(twice, set(), set())] == ["B", "A"]


def test_who_played_nothing_last_month_is_passed_over(world):
    world.alike = [person(f"p{i}", 0.9 - i / 100) for i in range(20)]
    world.month = {f"p{i}": [song(f"Song {i}", f"Band {i}")] for i in range(8, 20)}
    N.update(world.manager)
    assert world.songs() == ["Song 8", "Song 9"]
    assert len([u for u, _ in world.asked if u != "me"]) == N.ASKED


def test_nobody_answering_leaves_the_last_one(world):
    world.alike = [person("ada", 0.6)]
    world.month = {"ada": [song("New", "Band")]}
    N.update(world.manager)
    world.month = {}
    assert N.update(world.manager) == "skipped"
    assert world.songs() == ["New"]


def test_who_it_is_from_moves_with_the_songs(world):
    world.alike, world.month = [person("ada", 0.6)], {"ada": [song("New", "Band")]}
    N.update(world.manager)
    world.alike = [person("cy", 0.7)]
    world.month["cy"] = [song("Newer", "Band")]
    assert world.manager.refresh_playlist(N.PLAYLIST_ID)["result"] == "updated"
    card = world.manager.get_cached_playlists(N.TYPE)[0]
    assert (card["creator"], card["annotation"]["people"][0]["name"]) == ("cy", "cy")


def test_another_server_is_not_asked(world):
    world.alike, world.month = [person("ada", 0.6)], {"ada": [song("New", "Band")]}
    world.manager.client.base_url = "https://maloja.example/apis/listenbrainz/1"
    assert N.update(world.manager) == "skipped"
    assert world.asked == []


def test_the_public_answers_are_read(monkeypatch):
    monkeypatch.setattr(listenbrainz_public.provider_cache, "cached", lambda *a: (a[-1](), "asked"))
    answers = {
        "/user/a%2Fb/similar-users": {"payload": [{"similarity": 0.1, "user_name": "low"}, {"user_name": ""},
                                                  {"similarity": 0.5, "user_name": "high"}]},
        "/stats/user/a%2Fb/recordings": {"payload": {"recordings": [
            {"track_name": "T", "artist_name": "A", "release_name": "R", "listen_count": 3, "recording_mbid": "r",
             "caa_release_mbid": "c", "release_mbid": "x"}, {"track_name": "no artist"}]}},
    }
    monkeypatch.setattr(listenbrainz_public, "_get", lambda url, params=None, timeout=15: answers[
        url.removeprefix(listenbrainz_public.API)])
    assert [p["name"] for p in listenbrainz_public.similar_users("a/b")] == ["high", "low"]
    assert listenbrainz_public.user_top_recordings("a/b") == [
        {"name": "T", "artist": "A", "album": "R", "plays": 3, "mbid": "r", "release_mbid": "c"}]


def test_the_player_shows_it_and_a_read_never_throws_it_away(world):
    from core.player import discovery
    world.alike, world.month = [person("ada", 0.6)], {"ada": [song("New", "Band")]}
    N.update(world.manager)
    card = discovery._listenbrainz(SimpleNamespace(_get_connection=world.manager._get_db_connection), 1)[0]
    assert card["name"] == "From listeners like you"
    assert card["blurb"] == "What ada played last month and you haven't"
    assert json.loads(json.dumps(card["_tracks"]))[0]["track_name"] == "New"
