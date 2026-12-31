"""the guide's seasonal music (core/player/season_music.py): a channel of
nothing but Christmas songs, and the other holidays with music of their own."""

from __future__ import annotations

import json
from datetime import date

import pytest

from core.player import season_music as M
from core.player import seasons as S
from core.player.guide import channels as C
from database.music_database import MusicDatabase
from tests import lib2_seed as seed

XMAS = S.BY_KEY["christmas"]


@pytest.mark.parametrize("day,mode,music,on", [
    ("2026-12-24", "season", "season", ["christmas"]),
    ("2026-12-24", "off", "season", []),
    ("2026-12-24", "season", "never", []),            # holiday music is turned off for the whole server
    ("2026-12-28", "season", "never", ["newyear"]),   # which is about Christmas, not New Year's
    ("2026-06-01", "season", "always", []),           # the guide has its own setting
    ("2026-11-25", "season", "season", ["christmas"]),   # Thanksgiving has films, and hardly any music
    ("2026-10-20", "season", "season", ["halloween"]),
])
def test_the_music_is_on_when_the_films_are(day, mode, music, on):
    assert [h.key for h in M.on_now(date.fromisoformat(day), mode, music)] == on


def test_all_year_is_every_holiday_with_music():
    assert {h.key for h in M.on_now(date(2026, 6, 1), "always")} == set(M.MUSIC)


@pytest.mark.parametrize("key,title,album,artist,genres,yes", [
    ("christmas", "Jingle Bell Rock", "Rock Hits", "Bobby Helms", [], True),
    ("christmas", "Platinum Bells", "8 Days of Christmas", "Destiny's Child", ["R&B"], True),
    ("christmas", "Snowday", "Snowday", "Frook", ["Holiday"], True),               # its album's genre
    ("christmas", "Go Away", "Everything", "Weezer", ["Rock", "Christmas"], False),  # one tag among others
    ("christmas", "Holiday", "Madonna", "Madonna", ["Pop"], False),
    ("christmas", "Hanukkah Blessings", "Barenaked for the Holidays", "Barenaked Ladies", ["Holiday"], False),
    ("hanukkah", "Hanukkah Blessings", "Barenaked for the Holidays", "Barenaked Ladies", ["Holiday"], True),
    ("hanukkah", "Gelt", "Lofi Hanukkah Music", "Netherfriends", [], True),
    ("halloween", "Monster Mash", "Hits", "Anyone", [], True),
    ("halloween", "Thriller - 2008 Remaster", "Thriller", "Michael Jackson", [], True),
    ("halloween", "Thriller", "Other", "Some Rapper", [], False),                  # another song by that name
    ("halloween", "(Don't Fear) The Reaper", "Agents", "Blue Öyster Cult", [], True),
    ("halloween", "The Cave", "A Lofi Halloween", "Corbin", [], True),
    ("valentines", "Blind Valentine", "Pagans", "Metric", [], True),
    ("valentines", "Only Shallow", "Loveless", "My Bloody Valentine", [], False),  # the band's name
    ("valentines", "It's Now or Never", "The Greatest Love Songs", "Elvis Presley", [], True),
    ("valentines", "Love Song", "Like a Prayer", "Madonna", [], False),
    ("july4", "Star Spangled Banner (Live)", "Winterland", "Jimi Hendrix", [], True),
    ("july4", "Westworld", "America the Beautiful (Soundtrack)", "Joseph Trapanese", [], False),
    ("july4", "Born In The USA", "remixes", "Rebounder", [], True),
    ("newyear", "Titanium", "New Year's Eve Party", "David Guetta", [], True),
    ("newyear", "U Know", "A Raining Cloud, A New Year", "Somebody", [], False),
    ("stpatricks", "The King", "The King", "Mehdibh", ["Celtic"], True),
])
def test_what_belongs(key, title, album, artist, genres, yes):
    song = {"title": title, "album": album, "artist": artist, "genres": json.dumps(genres)}
    assert M.belongs(S.BY_KEY[key], song, {}) is yes


def test_a_flag_set_by_hand_wins():
    song = {"title": "Silent Night", "album": "x", "artist": "Somebody", "genres": "[]"}
    assert M.belongs(XMAS, song, {}) and not M.belongs(XMAS, song, {("track", "somebody|silent night"): False})
    song["title"] = "Fairytale"
    assert not M.belongs(XMAS, song, {}) and M.belongs(XMAS, song, {("track", "somebody|fairytale"): True})


def test_one_of_each_song_and_no_artist_takes_the_channel():
    many = [[i, f"Carol {i}", "Lofi Beats, Guest" if i % 2 else "Lofi Beats", 200, 1] for i in range(1, 61)]
    twice = [[100, "Last Christmas", "Wham!", 200, 2], [101, "Last Christmas (Remastered)", "Wham!", 200, 3],
             [102, "Last Christmas", "Somebody Else", 200, 4]]
    count, got = M.pick(many + twice, most=25)
    assert count == 62 and len(got) == 25
    assert sum(r[2].startswith("Lofi") for r in got) == 23 and len({r[0] for r in got} & {100, 101}) == 1
    assert M.pick(list(reversed(many + twice)), most=25) == (count, got)          # the same on every screen
    assert [r[1] for r in M.pick([[1, "聖夜", "A", 200, 1], [2, "雪", "A", 200, 1]])[1]] != []
    assert M.pick([[1, "聖夜", "A", 200, 1], [2, "雪", "A", 200, 1]])[0] == 2      # names with no latin letters


@pytest.fixture
def library(tmp_path):
    db = MusicDatabase(str(tmp_path / "music.db"))
    conn = db._get_connection()
    for i in range(12):
        seed.track(conn, "Bing Crosby", "Merry Christmas", f"Carol {i}", duration=200000)
        seed.track(conn, "Weezer", "Everything", f"Song {i}", duration=200000,
                   album_cols={"genres": '["Rock", "Christmas"]'})
    seed.track(conn, "Bing Crosby", "Merry Christmas", "Not on disk", duration=200000, owned=False)
    seed.track(conn, "Bing Crosby", "Merry Christmas", "Intro", duration=20000)
    seed.track(conn, "Various Artists", "Party", "Santa Baby", duration=200000, track_artist="Eartha Kitt")
    seed.track(conn, "Bobby Pickett", "Hits", "Monster Mash", duration=200000)
    conn.commit()
    yield conn
    conn.close()


def test_a_channel_of_nothing_but_christmas_songs(library):
    got = M.read(library, [XMAS, S.BY_KEY["halloween"]], flags={})
    assert [(c["id"], c["name"], c["kind"], c["count"]) for c in got] == [
        ("music-season-christmas", "Christmas music", "season", 13)]             # one Halloween song is no channel
    songs = {t[1]: t for t in got[0]["tracks"]}
    assert set(songs) == {f"Carol {i}" for i in range(12)} | {"Santa Baby"}
    assert songs["Santa Baby"][2] == "Eartha Kitt" and songs["Carol 1"][3] == 200


def test_a_flagged_artist_is_looked_through(library):
    got = M.read(library, [XMAS], flags={("artist", "weezer"): True})
    assert got[0]["count"] == 25
    assert M.read(library, [], flags={}) == []


def test_a_profile_that_hides_explicit_music_has_none_of_it(library):
    library.execute("UPDATE lib2_tracks SET explicit = 1 WHERE title = 'Santa Baby'")
    library.commit()
    titles = {t[1] for t in M.read(library, [XMAS], hide_explicit=True, flags={})[0]["tracks"]}
    assert "Santa Baby" not in titles and "Carol 1" in titles


def test_a_big_library_is_read_page_by_page(library, monkeypatch):
    whole = M.read(library, [XMAS], flags={})
    monkeypatch.setattr(M, "_PAGE", 5)
    assert M.read(library, [XMAS], flags={}) == whole


def test_on_the_guide_it_sits_with_the_films_and_counts_as_music():
    c = C.server_music_channel({"id": "music-season-christmas", "name": "Christmas music", "kind": "season",
                                "count": 2001, "tracks": [[i, f"S{i}", "A", 200, 7] for i in range(4)]})
    assert c["kind"] == "season" and c["music"] is True and c["blurb"] == "2,001 songs"
    films = {"id": "season-christmas-movies", "kind": "season"}
    numbered = C.number_channels([{"id": "g", "kind": "genre"}, films, c])
    assert [(x["id"], x["number"]) for x in numbered] == [
        ("season-christmas-movies", 11), ("music-season-christmas", 12), ("g", 101)]
