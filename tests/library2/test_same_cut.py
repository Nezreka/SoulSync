"""A song the library has under another name of its cut.

The playlist says "Sandstorm" and 3:45, the file is "Sandstorm (Radio Edit)"
and 3:46. The sync called it missing on every run, put it on the wishlist and
fetched it a second time. Equal length makes the two one recording; everything
that names another take stays another song.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

from core.library2.same_cut import CONFIDENCE, find_same_cut, same_cut, without_cut
from database.music_database import MusicDatabase
from tests import lib2_seed
from tests.sync.test_issue_1721_stale_sync_match_cache import _db_only_match, _media_match, _track


@pytest.mark.parametrize("title, bare", [
    ("Sandstorm (Radio Edit)", "Sandstorm"),
    ("Sandstorm - Radio Edit", "Sandstorm"),
    ("Sandstorm [radio edit]", "Sandstorm"),
    ("Sandstorm Radio Edit", "Sandstorm"),
    ("Arabian Night - Original Mix", "Arabian Night"),
    ("HE^RT (Album Mix)", "HE^RT"),
    ("Jumper - 1998 Edit", "Jumper"),
    ("Song (7\" Version)", "Song"),
    ("Song (Radio Edit) [2011 Remaster]", "Song"),
    ("Song - Single Version / Mono", "Song"),
    ("Song - Single Version - 2015 Remaster", "Song"),
    ("Song (Album Version (Explicit))", "Song"),
    ("Orinoco Flow (Sail Away) - Single Version", "Orinoco Flow (Sail Away)"),
])
def test_only_the_name_of_the_cut_is_left_out(title, bare):
    assert without_cut(title) == bare


@pytest.mark.parametrize("title", [
    "Song (Live)", "Song - Live at Wembley", "Song (Acoustic Version)", "Song (Instrumental)", "Song (Extended Mix)",
    "Song (Club Mix)", "Song (Tiësto Edit)", "Song - Tiësto Remix", "Song (Slowed Version)", "Song (Demo)",
    "Song (Karaoke Version)", "Song (Taylor's Version)", "Song (English Version)", "Song (12\" Mix)", "Song (Pt. 2)",
    "Song (1998)", "Song (ライブ・バージョン)", "Song (Sped Up)", "Radio/Video", "Rock-A-Bye", "Song 2", "(Original Mix)",
    "Radio Edit", "",
])
def test_everything_else_stays_in_the_title(title):
    assert without_cut(title) == title


def test_the_length_decides():
    assert same_cut("Sandstorm", 225_000, "Sandstorm (Radio Edit)", 226_500)
    assert same_cut("Sandstorm (Radio Edit)", 226_500, "Sandstorm", 225_000)
    assert same_cut("Sandstorm - Original Mix", 445_000, "Sandstorm (Album Version)", 444_000)
    assert not same_cut("Praise You (Radio Edit)", 228_000, "Praise You", 324_000)
    assert not same_cut("Sandstorm", 225_000, "Sandstorm (Radio Edit)", 228_100)


@pytest.mark.parametrize("ms, other_ms", [(None, 226_500), (225_000, None), (0, 0), ("", 226_500), ("soon", 226_500)])
def test_a_missing_length_proves_nothing(ms, other_ms):
    assert not same_cut("Sandstorm", ms, "Sandstorm (Radio Edit)", other_ms)


def test_another_song_or_another_take_of_the_same_length_is_no_match():
    assert not same_cut("Sandstorm", 225_000, "Sandstorm (Instrumental)", 225_000)
    assert not same_cut("Sandstorm (Radio Edit)", 225_000, "Sandstorm (Live)", 225_000)
    assert not same_cut("Sandstorm (Radio Edit)", 225_000, "Feel the Beat (Radio Edit)", 225_000)
    # two titles that name no cut are the title matcher's question, not this one's
    assert not same_cut("Sandstorm", 225_000, "Sandstorm", 225_000)


@pytest.fixture()
def db(tmp_path):
    base = MusicDatabase(str(tmp_path / "music.db"))
    conn = base._get_connection()
    rows = [("Darude", "Sandstorm", "Sandstorm (Radio Edit)", 226_500, "t-edit"),
            ("Darude", "Sandstorm", "Sandstorm (Extended Mix)", 445_000, "t-long"),
            ("Darude", "Before the Storm", "Feel the Beat", 251_000, "t-feel"),
            ("Darude", "Before the Storm", "Out of Control (Instrumental)", 219_000, "t-inst"),
            ("Tiësto", "In My Memory", "Lethal Industry", 407_000, "t-lethal")]
    for artist, album, title, ms, server_id in rows:
        track_id = lib2_seed.track(conn, artist, album, title, server_source="navidrome", server_id=server_id,
                                   duration=ms, album_cols={"server_source": "navidrome", "server_id": f"al-{album}"})
        conn.execute("INSERT INTO lib2_track_artists (track_id, artist_id) SELECT t.id, al.primary_artist_id"
                     " FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id WHERE t.id=?", (track_id,))
    conn.commit()
    conn.close()
    return base


def _playlist_song(**changes):
    return _track(**{"id": "sp-sand", "source_track_id": "sp-sand", "name": "Sandstorm", "artists": ["Darude"],
                     "album": "Before the Storm, Special Edition", "duration_ms": 225_000, **changes})


@pytest.mark.parametrize("ask", [_media_match, _db_only_match])
def test_the_sync_finds_the_radio_edit(db, ask):
    found, confidence = ask(db, _playlist_song())
    assert found is not None and found.id == "t-edit"
    assert confidence == CONFIDENCE
    # and remembers it, as a guess of its own and not as your pick
    assert db.read_sync_match_cache("sp-sand", "navidrome")["confidence"] == CONFIDENCE


@pytest.mark.parametrize("ask", [_media_match, _db_only_match])
@pytest.mark.parametrize("changes", [
    {"duration_ms": 0},                                              # no length: nothing says so
    {"duration_ms": 300_000},                                        # neither of the two on disk
    {"artists": ["Someone Else"]},                                   # another artist's Sandstorm
    {"name": "Out of Control", "duration_ms": 219_000},              # the library's one has no singing
])
def test_the_sync_still_misses_what_is_not_there(db, ask, changes):
    found, confidence = ask(db, _playlist_song(**changes))
    assert found is None and confidence < 0.7


@pytest.mark.parametrize("ask", [_media_match, _db_only_match])
def test_a_song_with_the_title_itself_comes_first(db, ask):
    """also when another of its artists has it and the first one has the edit"""
    conn = db._get_connection()
    lib2_seed.track(conn, "Tiësto", "Kaleidoscope", "Sandstorm", server_source="navidrome", server_id="t-plain",
                    duration=232_000, album_cols={"server_source": "navidrome", "server_id": "al-k"})
    conn.commit()
    conn.close()
    found, confidence = ask(db, _playlist_song(artists=["Darude", "Tiësto"]))
    assert found.id == "t-plain" and confidence > CONFIDENCE


def test_of_several_the_album_wins_then_the_length(db):
    conn = db._get_connection()
    for album, ms, server_id in (("Trance Hits", 227_000, "t-hits"), ("Best Of", 225_200, "t-best")):
        lib2_seed.track(conn, "Darude", album, "Sandstorm - Radio Edit", server_source="navidrome",
                        server_id=server_id, duration=ms,
                        album_cols={"server_source": "navidrome", "server_id": f"al-{album}"})
    conn.commit()
    conn.close()

    def pick(album):
        return find_same_cut(db, "Sandstorm", "Darude", 225_000, server_source="navidrome", album=album)[0].id
    assert pick("Trance Hits") == "t-hits"
    assert pick(None) == "t-best"
    assert pick("No Such Album") == "t-best"


def test_a_copy_the_server_does_not_know_yet_comes_last(db):
    conn = db._get_connection()
    lib2_seed.track(conn, "Darude", "Best Of", "Sandstorm - Radio Edit", duration=225_000,
                    path="/music/Darude/Best Of/01.flac", server_source="navidrome")
    conn.commit()
    conn.close()
    # the new download is the closer one, but the server can't put it on a playlist yet
    assert find_same_cut(db, "Sandstorm", "Darude", 225_000)[0].album_title == "Best Of"
    known = [t.server_id_known for t in db.search_tracks(title="Radio Edit", artist="Darude", server_source="navidrome")]
    assert sorted(known) == [False, True]
    assert find_same_cut(db, "Sandstorm", "Darude", 225_000, server_source="navidrome")[0].id == "t-edit"


def test_a_cover_band_with_the_name_in_its_own_is_another_artist(db):
    conn = db._get_connection()
    lib2_seed.track(conn, "Darude Tribute Band", "Covers", "Rush (Radio Edit)", duration=200_000,
                    path="/music/Darude Tribute Band/Covers/01.flac")
    conn.commit()
    conn.close()
    assert find_same_cut(db, "Rush", "Darude Tribute Band", 200_000)[0].title == "Rush (Radio Edit)"
    assert find_same_cut(db, "Rush", "Darude", 200_000) == (None, 0.0)


def test_the_artist_is_also_looked_up_by_another_of_their_names(db):
    with patch.object(type(db), "_cached_artist_alias_names", lambda self, name, cache=None: ["Darude"]):
        assert find_same_cut(db, "Sandstorm", "Ville Virtanen", 225_000, server_source="navidrome")[0].id == "t-edit"
    assert find_same_cut(db, "Sandstorm", "Ville Virtanen", 225_000, server_source="navidrome") == (None, 0.0)


def test_the_download_window_and_the_playlist_check_agree(db):
    from core.downloads.master import match_track_in_library
    song = {"name": "Sandstorm", "artists": [{"name": "Darude"}], "duration_ms": 225_000}

    def owned(track, **scope):
        return match_track_in_library(db, track, **{"album_tracks_map": {}, "album_context": None, "expected_year": None,
                                                    "album_only": False, "server_source": "navidrome", **scope})
    found, confidence, track = owned(song)
    assert found and track.id == "t-edit" and confidence == CONFIDENCE
    assert owned({**song, "duration_ms": 300_000})[0] is False
    assert owned({"name": "Sandstorm", "artists": ["Darude"]})[0] is False
    # an album you download is that album: a cut on another one doesn't fill its place
    assert owned(song, album_only=True)[0] is False
    assert owned(song, album_tracks_map={"feel the beat": track}, album_context={"name": "Before the Storm"})[0] is False


def test_the_playlist_check_passes_the_length_on():
    from core.playlists.library_check import _query_track
    row = {"track_name": "Sandstorm", "artist_name": "Darude", "duration_ms": 225_000, "source_track_id": "sp-1"}
    assert _query_track(row, {})["duration_ms"] == 225_000
    matched = {"matched_data": {"id": "dz-1", "name": "Sandstorm", "artists": ["Darude"], "duration_ms": 224_000}}
    assert _query_track(row, matched)["duration_ms"] == 224_000
    del matched["matched_data"]["duration_ms"]
    assert _query_track(row, matched)["duration_ms"] == 225_000


def _owned(db, **asked):
    from core.wishlist.library_match import find_owned_match
    return find_owned_match(db, asked.pop("title", "Sandstorm"), ["Darude"], asked.pop("album", "Before the Storm"),
                            "navidrome", strict_identity=True, **{"duration_ms": 225_000, **asked})


def test_a_wish_it_made_before_goes(db):
    track, confidence, artist = _owned(db)
    assert track.title == "Sandstorm (Radio Edit)" and artist == "Darude" and confidence == CONFIDENCE
    assert _owned(db, duration_ms=None) is None
    assert _owned(db, duration_ms=300_000) is None


def test_a_version_the_release_lists_beside_it_is_another_song(db, monkeypatch):
    """a release that has the song twice says itself that the two aren't one"""
    monkeypatch.setattr("core.library2.guest_versions.is_other_song",
                        lambda _db, _title, track: track.title == "Sandstorm (Radio Edit)")
    assert find_same_cut(db, "Sandstorm", "Darude", 225_000) == (None, 0.0)


def test_a_file_that_is_still_being_made_is_no_copy(db, tmp_path):
    from core.downloads.atomic_album_publish import STAGING_DIRNAME
    song = tmp_path / STAGING_DIRNAME / "rush.flac"
    song.parent.mkdir()
    song.write_bytes(b"x")
    conn = db._get_connection()
    lib2_seed.track(conn, "Darude", "Rush", "Rush (Radio Edit)", path=str(song), duration=200_000)
    conn.commit()
    conn.close()
    assert _owned(db, title="Rush", duration_ms=200_000) is None


def test_everybody_who_asks_hands_the_length_over():
    """without it the wish for a song you have stays, and is downloaded again"""
    import ast
    from pathlib import Path
    asked = []
    for folder in ("core", "services", "api"):
        for path in Path(folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "find_owned_match(" in text:
                asked += [(f"{path}:{node.lineno}", {k.arg for k in node.keywords}) for node in ast.walk(ast.parse(text))
                          if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "find_owned_match"]
    assert len(asked) >= 5
    assert [where for where, given in asked if "duration_ms" not in given] == []


def test_a_wish_for_a_certain_album_waits_for_that_album(db):
    assert _owned(db, require_album=True) is None
    assert _owned(db, require_album=True, album="Sandstorm")[0].title == "Sandstorm (Radio Edit)"


def test_a_song_the_server_has_not_seen_counts_when_its_file_is_there(db, tmp_path):
    song = tmp_path / "rush.flac"
    song.write_bytes(b"x")
    conn = db._get_connection()
    lib2_seed.track(conn, "Darude", "Rush", "Rush (Radio Edit)", path=str(song), duration=200_000)
    lib2_seed.track(conn, "Darude", "Rush", "Music (Radio Edit)", path=str(tmp_path / "gone.flac"), duration=200_000)
    conn.commit()
    conn.close()
    assert _owned(db, title="Rush", duration_ms=200_000)[0].file_path == str(song)
    assert _owned(db, title="Music", duration_ms=200_000) is None
    os.remove(song)
    assert _owned(db, title="Rush", duration_ms=200_000) is None


def _row(name, ms, **more):
    return {"id": more.pop("id", ""), "name": name, "title": name, "artist": more.pop("artist", "Darude"),
            "duration_ms": ms, "duration": ms, **more}


def test_the_server_tab_pairs_what_the_sync_paired():
    from core.sync.playlist_reconcile import reconcile_playlist
    source = [_row("Sandstorm", 225_000, source_track_id="sp-1")]
    server = [_row("Sandstorm (Radio Edit)", 226_500, id="nd-1")]
    (pair,) = reconcile_playlist(source, server)
    assert (pair["match_status"], pair["confidence"], pair["server_track"]["id"]) == ("matched", CONFIDENCE, "nd-1")

    for other in (_row("Sandstorm (Radio Edit)", 300_000, id="nd-1"),
                  _row("Sandstorm (Radio Edit)", 226_500, id="nd-1", artist="Someone Else")):
        assert [e["match_status"] for e in reconcile_playlist(source, [other])] == ["missing", "extra"]
    assert [e["match_status"] for e in reconcile_playlist(source, server, rejected_pairs={("sp-1", "nd-1")})] == [
        "missing", "extra"]


def test_the_server_tab_leaves_each_row_its_own_title():
    """the first row must not take the song that carries the second row's name"""
    from core.sync.playlist_reconcile import reconcile_playlist
    source = [_row("Sandstorm", 225_000, source_track_id="sp-1"),
              _row("Sandstorm (Radio Edit)", 225_000, source_track_id="sp-2")]
    pairs = reconcile_playlist(source, [_row("Sandstorm (Radio Edit)", 226_500, id="nd-1")])
    assert [p["match_status"] for p in pairs] == ["missing", "matched"]
