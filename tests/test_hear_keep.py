"""like and wishlist under a song Hear found.

hear knows a title and an artist. what goes on either list is the whole song:
its catalogue id, its album, its number on it and its date, or nothing at all.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from flask import Flask

import api.hear_routes as hear_routes
from core.hear import keep

ALBUM = {"id": "77", "name": "Winter Tales", "release_date": "1981-11-03", "album_type": "album", "total_tracks": 3,
         "image_url": "https://pictures.example/77.jpg", "artists": [{"id": "5", "name": "The Artist"}]}


def _hit(tid, name, artist="The Artist", album="Winter Tales"):
    return SimpleNamespace(id=tid, name=name, artists=[artist], album=album, duration_ms=200_000, album_type="album")


def _row(tid, name, number, artists=("The Artist",)):
    return {"id": tid, "name": name, "artists": list(artists), "track_number": number, "disc_number": 1,
            "duration_ms": 200_000, "explicit": False}


class Catalogue:
    def __init__(self, hits, album=ALBUM):
        self.hits, self.album, self.asked = hits, album, []

    def search_tracks(self, query, limit=20, **kw):
        self.asked.append(query)
        return self.hits

    def get_track_details(self, track_id):
        # like musicbrainz: every song says it's number 1
        return {"id": track_id, "track_number": 1, "album": self.album and {"id": self.album["id"], "name": self.album["name"]}}


@pytest.fixture()
def catalogue(monkeypatch):
    """the music catalogue: (search hits, the album's own list)"""
    import core.discovery.scoring as scoring
    import core.metadata.album_tracks as at
    from core.matching_engine import MusicMatchingEngine
    monkeypatch.setattr(scoring, "matching_engine", MusicMatchingEngine(), raising=False)

    def there(hits, rows, *, source="deezer", listed=None, album=ALBUM):
        client = Catalogue(hits, album)
        monkeypatch.setattr(keep, "_catalogues", lambda: [(source, client)])
        monkeypatch.setattr(at, "get_artist_album_tracks",
                            lambda album_id, **kw: {"source": listed or source, "album": dict(album or {}), "tracks": rows})
        return client
    return there


SAID = {"title": "The Song", "artist": "The Artist", "album": "", "recording_mbid": ""}


def test_the_whole_song_comes_from_its_albums_own_list(catalogue):
    catalogue([_hit("9", "The Song")], [_row("8", "Another", 1), _row("9", "The Song", 2)])
    whole = keep.whole_song(SAID)
    assert whole["source"] == "deezer"
    assert (whole["track"]["id"], whole["track"]["track_number"]) == ("9", 2)
    assert (whole["album"]["id"], whole["album"]["release_date"]) == ("77", "1981-11-03")
    assert whole["album"]["images"] == [{"url": ALBUM["image_url"]}]
    assert whole["artist"]["name"] == "The Artist"


@pytest.mark.parametrize("hits", [
    [_hit("1", "The Song (Live)")],
    [_hit("1", "The Song (Karaoke Version)")],
    [_hit("1", "The Song - Remix")],
    [_hit("1", "The Song", album="Live at the Hall")],
    [_hit("1", "The Song", artist="Somebody Else")],
    [_hit("1", "Another Thing Entirely")],
    [],
])
def test_nearly_the_song_is_not_the_song(catalogue, hits):
    catalogue(hits, [_row("1", "The Song", 1)])
    with pytest.raises(keep.NotSure, match="isn't sure"):
        keep.whole_song(SAID)


def test_a_live_song_that_was_heard_is_the_live_one(catalogue):
    catalogue([_hit("1", "The Song"), _hit("2", "The Song (Live)")], [_row("1", "The Song", 1), _row("2", "The Song (Live)", 9)])
    assert keep.whole_song({**SAID, "title": "The Song (Live)"})["track"]["id"] == "2"


def test_the_album_it_was_heard_on_wins(catalogue):
    client = catalogue([_hit("1", "The Song", album="Hits Of The Year"), _hit("9", "The Song")], [_row("9", "The Song", 2)])
    assert keep.whole_song({**SAID, "album": "Winter Tales"})["track"]["id"] == "9"
    assert any("Winter Tales" in q for q in client.asked)


@pytest.mark.parametrize("rows, album", [
    ([_row("9", "The Song", 0)], ALBUM),                       # nobody knows its number
    ([_row("8", "Another", 1)], ALBUM),                        # not on its own album's list
    ([_row("9", "The Song", 2)], {**ALBUM, "name": ""}),
    ([_row("9", "The Song", 2)], None),
])
def test_half_a_song_is_a_no(catalogue, rows, album):
    catalogue([_hit("9", "The Song")], rows, album=album)
    with pytest.raises(keep.NotSure, match="album's details"):
        keep.whole_song(SAID)


def test_another_catalogues_list_brings_its_own_ids(catalogue):
    catalogue([_hit("9", "The Song")], [_row("it-4", "The Song", 4)], listed="itunes")
    whole = keep.whole_song(SAID)
    assert (whole["source"], whole["track"]["id"]) == ("itunes", "it-4")


def test_an_id_that_isnt_spotifys_is_never_called_that(catalogue):
    catalogue([_hit("9", "The Song")], [_row("9", "The Song", 2)], source="spotify")
    with pytest.raises(keep.NotSure):
        keep.whole_song(SAID)


def test_the_next_catalogue_is_asked_while_there_is_time(catalogue, monkeypatch):
    catalogue([], [_row("9", "The Song", 2)])
    first, second = Catalogue([]), Catalogue([_hit("9", "The Song")])
    monkeypatch.setattr(keep, "_catalogues", lambda: [("deezer", first), ("itunes", second)])
    assert keep.whole_song(SAID)["track"]["id"] == "9"
    assert len(second.asked) == 1
    monkeypatch.setattr(keep, "ENOUGH_S", -1.0)
    with pytest.raises(keep.NotSure):
        keep.whole_song(SAID)
    assert len(second.asked) == 1


def test_a_catalogue_that_is_down_says_so(catalogue):
    client = catalogue([], [])
    client.search_tracks = lambda *a, **kw: (_ for _ in ()).throw(OSError("down"))
    with pytest.raises(keep.NotSure, match="can't look songs up right now"):
        keep.whole_song(SAID)


@pytest.fixture()
def app(tmp_path, monkeypatch):
    from database.music_database import MusicDatabase
    import core.hear.sessions as sessions
    import core.library_scope as library_scope
    import core.permissions as permissions
    import core.player.sources.music as music
    import core.playlists.auto_identify as auto_identify
    import core.profile_context as profile_context
    import api.wishlist_routes as wishlist_routes
    db = MusicDatabase(str(tmp_path / "keep.db"))
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name) VALUES (1, 'The Artist')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (1, 'My Own Album', 1)")
        conn.execute("INSERT INTO lib2_tracks (id, title, duration, album_id) VALUES (4, 'Mine Already', 180000, 1)")
        conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (1, 4, '/music/4.flac')")
        conn.commit()
    got = SimpleNamespace(db=db, wished=[], identified=[], refuses=False, can=True)

    def add(runtime, **kw):
        got.wished.append(kw)
        db.add_to_wishlist_detailed(track_data={**kw["track"], "album": kw["album"]}, source_type="album",
                                    source_info=kw["source_context"], profile_id=1, user_initiated=True)
        return {"success": True}, 200

    import core.wishlist.routes as wr
    monkeypatch.setattr(wr, "add_album_track_to_wishlist", add)
    monkeypatch.setattr(wishlist_routes, "_build_wishlist_route_runtime", lambda **kw: SimpleNamespace(profile_id=1))
    monkeypatch.setattr(auto_identify, "request", got.identified.append)
    monkeypatch.setattr(library_scope, "session_scope", lambda: None)
    monkeypatch.setattr(music, "hides_explicit", lambda: False)
    monkeypatch.setattr(profile_context, "get_current_profile_id", lambda: 1)
    monkeypatch.setattr(permissions, "map_refuses", lambda *a: got.refuses)
    monkeypatch.setattr(permissions, "refusal", lambda key: ({"error": key}, 403))
    monkeypatch.setattr(permissions, "enforcing", lambda: True)
    monkeypatch.setattr(permissions, "can", lambda who, what, level=None: got.can or what != "music.get")
    monkeypatch.setattr(sessions, "why_not", lambda config: None)
    hear_routes.configure(get_database=lambda: db, config_manager=None)
    flask_app = Flask(__name__)
    flask_app.register_blueprint(hear_routes.create_blueprint())
    got.client = flask_app.test_client()
    yield got
    hear_routes.configure(get_database=None, config_manager=None)


def _liked(db):
    from core.playlists import user_playlists as up
    playlist = up.liked_playlist(db, 1)
    return [(t["track_name"], t["artist_name"], t["album_name"], t["duration_ms"], json.loads(t["extra_data"] or "{}"))
            for t in db.get_mirrored_playlist_tracks(playlist["id"])] if playlist else []


HEARD = {"title": "The Song", "artist": "The Artist"}


def test_a_wish_is_the_whole_song_and_only_once(app, catalogue):
    catalogue([_hit("9", "The Song")], [_row("9", "The Song", 2)])
    said = app.client.post("/api/hear/wishlist", json=HEARD).get_json()
    assert (said["state"], said["mode"]) == ("added", "download")
    assert said["song"]["album"] == "Winter Tales" and said["song"]["year"] == "1981" and said["song"]["track_number"] == 2
    [wish] = app.wished
    # whose ids these are: a wish that doesn't say is taken for spotify's
    assert wish["source_context"]["metadata_source"] == "deezer"
    assert (wish["track"]["id"], wish["track"]["track_number"], wish["album"]["id"]) == ("9", 2, "77")
    assert app.client.post("/api/hear/wishlist", json=HEARD).get_json()["state"] == "already"
    assert len(app.wished) == 1


def test_a_song_that_is_here_is_no_wish(app, catalogue):
    client = catalogue([_hit("9", "Mine Already")], [_row("9", "Mine Already", 2)])
    said = app.client.post("/api/hear/wishlist", json={**HEARD, "title": "Mine Already"}).get_json()
    assert said["state"] == "owned" and app.wished == [] and client.asked == []


def test_not_sure_is_a_no_in_words_and_nothing_is_written(app, catalogue):
    catalogue([_hit("9", "The Song (Live)")], [])
    for button in ("wishlist", "like"):
        r = app.client.post(f"/api/hear/{button}", json=HEARD)
        assert r.status_code == 409 and "isn't sure" in r.get_json()["message"]
    assert app.wished == [] and _liked(app.db) == []


def test_a_profile_that_asks_first_is_told_so_and_one_that_may_not_is_refused(app, catalogue):
    catalogue([_hit("9", "The Song")], [_row("9", "The Song", 2)])
    app.can = False
    assert app.client.post("/api/hear/wishlist", json=HEARD).get_json()["mode"] == "ask"
    app.refuses = True
    assert app.client.post("/api/hear/wishlist", json={**HEARD, "title": "x"}).status_code == 403


def test_liking_a_song_that_is_here_is_its_library_number(app, catalogue):
    client = catalogue([], [])
    # the names it was heard under don't matter, the library has its own
    said = app.client.post("/api/hear/like", json={"title": "mine already", "artist": "Artist, The", "track_id": 4}).get_json()
    assert said["liked"] is True
    [(title, artist, album, ms, extra)] = _liked(app.db)
    assert (title, artist, album, ms) == ("Mine Already", "The Artist", "My Own Album", 180000)
    assert (extra["library_track_id"], extra["library_track_id_kind"]) == (4, "lib2")
    assert client.asked == [] and len(app.identified) == 1
    app.client.post("/api/hear/like", json={"title": "Mine Already", "artist": "The Artist", "track_id": 4})
    assert len(_liked(app.db)) == 1 and len(app.identified) == 1
    off = app.client.post("/api/hear/like", json={"title": "Mine Already", "artist": "The Artist", "track_id": 4, "on": False})
    assert off.get_json()["liked"] is False and _liked(app.db) == []


def test_liking_a_song_that_isnt_here_brings_its_id(app, catalogue):
    catalogue([_hit("9", "The Song")], [_row("9", "The Song", 2, ["The Artist", "A Guest"])])
    app.client.post("/api/hear/like", json=HEARD)
    [(title, artist, album, ms, extra)] = _liked(app.db)
    assert (title, artist, album, ms) == ("The Song", "The Artist, A Guest", "Winter Tales", 200000)
    assert extra["origin"] == {"source": "deezer", "id": "9"} and extra["artists"] == ["The Artist", "A Guest"]
    app.client.post("/api/hear/like", json={**HEARD, "on": False})
    assert _liked(app.db) == []


def test_the_answer_says_what_is_liked_or_wished_for_already(app, catalogue):
    catalogue([_hit("9", "The Song")], [_row("9", "The Song", 2)])
    rec = {"recording": dict(HEARD), "in_library": False}
    assert keep.standing(app.db, 1, rec) == {"liked": False, "wanted": False}
    app.client.post("/api/hear/like", json=HEARD)
    app.client.post("/api/hear/wishlist", json=HEARD)
    assert keep.standing(app.db, 1, rec) == {"liked": True, "wanted": True}
    # it came: no wish any more
    assert keep.standing(app.db, 1, {**rec, "in_library": True})["wanted"] is False
    assert keep.standing(app.db, 1, {"recording": {"title": "x"}}) == {}


def test_a_song_without_a_name_is_refused(app):
    for body in ({}, {"title": "x"}, {"title": 5, "artist": "y"}, None):
        assert app.client.post("/api/hear/like", json=body).status_code == 400


def test_an_answer_comes_even_when_nobody_can_say_what_is_liked(monkeypatch):
    monkeypatch.setattr(hear_routes, "get_database", lambda: (_ for _ in ()).throw(RuntimeError("busy")))
    assert hear_routes._standing({"recording": dict(HEARD)}) == {}
