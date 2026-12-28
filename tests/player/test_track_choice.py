"""which audio track and subtitle a video starts with (core/player/track_choice)"""

from __future__ import annotations

import pytest
from flask import Flask

from core.player import settings
from core.player import track_choice as C
from core.player.playable import Source
from database.player_database import PlayerDatabase

EN = {"audio_language": "en", "subtitle_language": "en", "subtitles": "auto"}


def a(index, language, title=None, default=False):
    return {"index": index, "language": language, "title": title, "default": default}


def s(ident, language, kind="text", **more):
    return {"id": ident, "language": language, "kind": kind, "forced": False, "external": ident[0] == "x", **more}


@pytest.fixture
def db(tmp_path):
    return PlayerDatabase(str(tmp_path / "player.db"))


@pytest.mark.parametrize("tracks, wanted, at", [
    # an italian or japanese track in front, and flagged as the default
    ([a(0, "ita", default=True), a(1, "eng")], "en", 1),
    ([a(0, "jpn", default=True), a(1, "eng")], "ja", 0),
    ([a(0, "eng"), a(1, "eng", "Atmos", True)], "en", 1),
    # nobody wants to start in the commentary
    ([a(0, "fre"), a(1, "eng", "Director's Commentary"), a(2, "en-US", "Stereo")], "en", 2),
    ([a(0, "eng", "Commentary by the cast", True), a(1, "eng")], "en", 1),
    # not there, or nobody said what it is: the file's own
    ([a(0, "kor", default=True), a(1, "jpn")], "en", 0),
    ([a(0, None), a(1, None, default=True)], "en", 1),
    ([a(0, "ita", default=True), a(1, "eng")], "file", 0),
    ([], "en", 0),
])
def test_the_audio_it_starts_in(tracks, wanted, at):
    assert C.pick_audio(tracks, wanted) == at


SUBS = [s("s0", "eng", forced=True), s("s1", "eng", "image"), s("s2", "eng", sdh=True), s("s3", "eng"),
        s("x0", "en", ai=True), s("x1", "fr")]


def test_subtitles_come_on_when_it_is_spoken_in_another_language():
    assert C.pick_subtitle(SUBS, "jpn", "en", "auto") == "s3", "the plain words, not the picture or the sdh"
    assert C.pick_subtitle(SUBS, "eng", "en", "auto") == "s0", "only the signs"
    assert C.pick_subtitle(SUBS[1:], "eng", "en", "auto") is None
    assert C.pick_subtitle(SUBS, None, "en", "auto") == "s0", "nobody said what's spoken: not foreign"
    assert C.pick_subtitle(SUBS, "eng", "en", "always") == "s3"
    assert C.pick_subtitle(SUBS, "jpn", "en", "off") is None
    assert C.pick_subtitle(SUBS, "jpn", "de", "auto") is None, "none in german: nothing, not an english one"
    assert C.pick_subtitle([s("s1", "eng", "image")], "jpn", "en", "auto") == "s1", "a picture is better than nothing"
    assert C.pick_subtitle([s("x0", "en", ai=True), s("s1", "eng", "image")], "jpn", "en", "auto") == "x0"


def test_the_whole_choice_and_what_has_to_be_drawn_in():
    found = {"audio": [a(0, "jpn")], "subtitles": [s("s0", "fre"), s("s1", "eng", "image")]}
    assert C.choose(found, EN) == {"audio": 0, "subtitle": "s1", "burn": 1, "audio_language": "ja",
                                   "subtitle_language": "en", "by_hand": False, "audio_by_hand": False,
                                   "forced": False,
                                   "file_audio": 0, "audio_count": 1}


def test_a_pick_by_hand_is_kept_for_the_show(db):
    found = {"audio": [a(0, "eng"), a(1, "jpn")], "subtitles": SUBS}
    show = Source("file", "", private={"track_title": "show:tmdb:9"})
    title = C.title_of("episode", 4, show)
    assert title == "show:tmdb:9" and C.title_of("home", 4, Source("file", "")) == "home:4"
    C.keep(db, 2, title, found, {"audio": 1})
    kept = C.kept_for(db, 2, title)
    # the next episode has its tracks the other way round
    turned = {"audio": [a(0, "jpn"), a(1, "eng", default=True)], "subtitles": SUBS}
    assert C.choose(turned, EN, kept)["audio"] == 0
    assert C.choose(turned, EN, kept)["audio_by_hand"] and not C.choose(turned, EN, kept)["by_hand"]
    assert C.choose(turned, EN, kept)["subtitle"] == "s3", "japanese again, so its subtitles come on"
    C.keep(db, 2, title, found, {"subtitle": None})
    kept = C.kept_for(db, 2, title)
    assert kept["audio"] == "ja" and C.choose(turned, EN, kept)["subtitle"] is None, "off stays off"
    C.keep(db, 2, title, found, {"subtitle": "x1"})
    assert C.choose(turned, EN, C.kept_for(db, 2, title))["subtitle"] == "x1"
    assert C.kept_for(db, 3, title) is None and C.kept_for(db, None, title) is None
    for bad in ({"audio": 9}, {"subtitle": "s9"}):
        with pytest.raises(ValueError):
            C.keep(db, 2, title, found, bad)


def test_a_track_nobody_named_is_not_kept(db):
    C.keep(db, 2, "movie:1", {"audio": [a(0, "eng"), a(1, None)]}, {"audio": 1})
    assert C.choose({"audio": [a(0, "eng"), a(1, None)]}, EN, C.kept_for(db, 2, "movie:1"))["audio"] == 0


def test_the_languages_a_profile_never_chose(db, monkeypatch):
    monkeypatch.setattr(C, "server_language", lambda *x: "de")
    got = C.settled(settings.get(db, 2))
    assert (got["audio_language"], got["subtitle_language"], got["subtitles"]) == ("de", "de", "auto")
    settings.put(db, 2, {"audio_language": "fre"})
    got = C.settled(settings.get(db, 2))
    assert (got["audio_language"], got["subtitle_language"]) == ("fr", "fr"), "read in what you listen in"
    settings.put(db, 2, {"audio_language": "file"})
    assert C.settled(settings.get(db, 2))["subtitle_language"] == "de"
    settings.put(db, 2, {"audio_language": None, "subtitle_language": "ja", "subtitles": "always"})
    got = C.settled(settings.get(db, 2))
    assert (got["audio_language"], got["subtitle_language"], got["subtitles"]) == ("de", "ja", "always")


@pytest.mark.parametrize("bad", [{"audio_language": "xx1"}, {"audio_language": 3}, {"subtitle_language": "file"},
                                 {"subtitles": "maybe"}])
def test_not_a_language(db, bad):
    with pytest.raises(settings.SettingsError):
        settings.put(db, 2, bad)


def test_the_server_says_who_lives_here(tmp_path):
    class Db:
        def __init__(self, **rows):
            self.rows = rows

        def get_setting(self, key, default=None):
            return self.rows.get(key, default)

    assert C.server_language(Db()) == "en"
    assert C.server_language(Db(organization='{"subtitle_langs": "de,en"}')) == "de"
    assert C.server_language(Db(quality_profile='{"audio_languages": ["fr"], "audio_language_mode": "prefer"}')) == "fr"
    assert C.server_language(Db(quality_profile='{"audio_languages": ["fr"], "audio_language_mode": "off"}')) == "en"
    assert C.server_language(object()) == "en", "no video side"


def test_every_offered_language_has_a_name():
    names = [x["name"] for x in C.offered()]
    assert names == sorted(names) and len(set(names)) == len(C.LANGUAGES)
    assert {"English", "German", "Japanese", "Norwegian"} <= set(names) and all(len(n) > 2 for n in names)


@pytest.fixture
def client(db, monkeypatch, tmp_path):
    import api.player as player
    import api.player_tracks as R
    import core.player.playable as P
    src = Source("file", "video/x-matroska", path=str(tmp_path / "a.mkv"), extra={"file_id": 3},
                 private={"track_title": "show:tmdb:9", "audio_languages": "it,en"})
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: src)
    found = {"audio": [a(0, "ita", default=True), a(1, "eng")], "subtitles": [s("s0", "eng")], "chapters": []}
    reads = []
    monkeypatch.setattr(R, "source_tracks", lambda x: reads.append(1) or (found, "/m/a.mkv", "ffmpeg", "k"))
    monkeypatch.setattr(player, "player_db", lambda: db)
    monkeypatch.setattr(R, "_profile", lambda: 2)
    app = Flask(__name__)
    app.register_blueprint(R.create_blueprint())
    c = app.test_client()
    c.src, c.reads, c.routes = src, reads, R
    return c


def test_the_routes(client):
    pick = client.get("/api/player/tracks/episode/1").get_json()["pick"]
    assert (pick["audio"], pick["subtitle"]) == (1, None)
    said = client.put("/api/player/track-pick/episode/1", json={"audio": 0}).get_json()
    assert said["success"] and (said["pick"]["audio"], said["pick"]["subtitle"]) == (0, "s0")
    assert client.get("/api/player/tracks/episode/2").get_json()["pick"]["audio"] == 0, "the show's next episode"
    assert client.put("/api/player/track-pick/episode/1", json={"audio": 7}).status_code == 404
    assert client.put("/api/player/track-pick/episode/1", json={}).status_code == 400
    assert client.put("/api/player/track-pick/episode/1", json=["audio"]).status_code == 400


def test_your_language_is_named_first():
    assert C.yours_first("it, eng,fr", "en") == "eng,it,fr"
    assert C.yours_first("en", "en") == "en"
    for said, language in (("it,fr", "en"), ("it,en", None), (None, "en"), ("", "en")):
        assert C.yours_first(said, language) == said


def test_the_language_a_title_is_heard_in(client, monkeypatch):
    import core.player.sources.video as V
    monkeypatch.setattr(V, "track_title", lambda t, i: "show:tmdb:9")
    assert client.routes.wanted_sound("episode", "2") == "en"
    client.put("/api/player/track-pick/episode/1", json={"audio": 0})
    assert client.routes.wanted_sound("episode", "2") == "it", "picked by hand for the show"
    monkeypatch.setattr(V, "track_title", lambda t, i: 1 / 0)
    assert client.routes.wanted_sound("episode", "2") is None


def test_a_4k_film_nobody_may_convert_isnt_converted_for_its_subtitles(client, monkeypatch):
    import api.player_stream as PS
    found = {"audio": [a(0, "jpn")], "subtitles": [s("s0", "eng", "image")], "video": {"codec": "hevc"}}
    assert client.routes.pick_for("movie", "1", client.src, found)["burn"] == 0
    monkeypatch.setattr(PS, "_four_k_refused", lambda *x: "no")
    pick = client.routes.pick_for("movie", "1", client.src, found)
    assert (pick["burn"], pick["subtitle"]) == (None, "s0"), "a device that draws it itself still can"


def test_a_start_reads_the_file_only_when_there_is_a_choice(client):
    assert client.routes.start_pick("episode", "1", client.src)["audio"] == 1
    client.reads.clear()
    client.src.private["audio_languages"] = "en"
    assert client.routes.start_pick("episode", "1", client.src) is None and not client.reads
    assert client.routes.start_pick("episode", "1", client.src, True) and client.reads, "drawn in from the start"
    client.reads.clear()
    client.src.private["audio_languages"] = "ja"
    assert client.routes.start_pick("episode", "1", client.src) and client.reads, "it may need its subtitles"
    client.src.private["audio_languages"] = None
    assert client.routes.start_pick("episode", "1", client.src)["audio"] == 1, "nobody looked yet: read it"
