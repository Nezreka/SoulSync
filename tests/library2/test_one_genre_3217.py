"""#3217: the file got one genre at import, the library album another, and every
album that differed waited for a person. one decision now, for both."""

import json
import shutil
from contextlib import closing

import pytest

from core.library2 import genre_source, one_genre, tag_fill
from core.library2.provider_writes import write_provider_enrichment
from core.metadata.one_genre import ARTIST, OWN, UNKNOWN, decide
from core.tag_writer import read_file_tags, write_tag_fields
from tests.library2.test_tag_fill import (  # noqa: F401 - the last one is a fixture
    FORMATS, _age, _build, _cfg, _no_locks_left_over, _settings, fills, observe)

PREFER_ITUNES = {"genre_whitelist.preferred_source": "itunes"}
METAL = {"genres": ["Nu Metal", "Rap Rock"], "by": "merged", "by_song": False}


# ── the decision ─────────────────────────────────────────────────────────────

def test_the_artists_genres_only_fill_a_blank():
    """a game soundtrack got "Chiptune" because its composer once made some"""
    composer = ("spotify", ARTIST, ["Chiptune", "Ambient"])
    assert decide([composer, ("musicbrainz", OWN, ["soundtrack"])], _cfg()) == (["Soundtrack"], "musicbrainz")
    assert decide([composer, ("musicbrainz", OWN, [])], _cfg()) == (["Chiptune", "Ambient"], "artist")
    assert decide([composer, ("library", UNKNOWN, ["Score"])], _cfg()) == (["Score"], "library")
    assert decide([], _cfg()) == ([], None)


def test_several_sources_are_one_list_each_genre_once():
    said = [("deezer", OWN, ["Hip-Hop", "Pop"]), ("lastfm", OWN, ["hip hop", "trap"])]
    assert decide(said, _cfg()) == (["Hip-Hop", "Pop", "Trap"], "merged")
    assert decide(said, _cfg(**{"genre_whitelist.max_genres": 2})) == (["Hip-Hop", "Pop"], "merged")


def test_a_source_picked_in_the_settings_answers_alone():
    said = [("musicbrainz", OWN, ["nu metal", "rap rock"]), ("itunes", OWN, ["Hard Rock"])]
    assert decide(said, _cfg(**PREFER_ITUNES)) == (["Hard Rock"], "itunes")
    # it has nothing of the album's own: the others count as ever
    only_the_artists = [said[0], ("itunes", ARTIST, ["Rock"])]
    assert decide(only_the_artists, _cfg(**PREFER_ITUNES)) == (["Nu Metal", "Rap Rock"], "musicbrainz")


def test_the_genre_list_the_spelling_and_the_artists_own_name_count_once_here():
    strict = _cfg(**{"genre_whitelist.enabled": True, "genre_whitelist.genres": ["Rock", "Jazz"]})
    assert decide([("deezer", OWN, ["Rock", "seen live"])], strict)[0] == ["Rock"]
    unify = _cfg(**{"genre_whitelist.unify_names": True})
    assert decide([("deezer", OWN, ["Electro"]), ("itunes", OWN, ["Electronic"])], unify)[0] == ["Electronic"]
    assert decide([("lastfm", OWN, ["ghost", "metal"])], _cfg(), names=["Ghost"])[0] == ["Metal"]


# ── an import ────────────────────────────────────────────────────────────────

def _lib(tmp_path, monkeypatch, ext="flac", genre="Metal", **settings):
    """track 7 of an album just came in, its file says ``genre``"""
    lib = _build(tmp_path, monkeypatch, ext, _settings(**settings))
    assert write_tag_fields(str(lib.path), {"genre": genre})["success"]
    _say(lib, "[]", None)
    return lib


def _say(lib, genres, source, decided=None):
    with closing(lib.db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET genres=?, genres_source=?, genres_decided=? WHERE id=1",
                     (genres if isinstance(genres, str) else json.dumps(genres), source, decided))


def _album(lib):
    with closing(lib.db._get_connection()) as conn:
        genres, source, decided = conn.execute(
            "SELECT genres, genres_source, genres_decided FROM lib2_albums WHERE id=1").fetchone()
    return json.loads(genres), source, json.loads(decided) if decided else None


def _genre(path):
    return read_file_tags(str(path))["genre"]


def _another(lib, track, genre, *, added="now"):
    path = lib.path.with_name(f"{track:02d} - Track {track}{lib.path.suffix}")
    shutil.copy(lib.path, path)
    assert write_tag_fields(str(path), {"genre": genre})["success"]
    _age(path)
    with closing(lib.db._get_connection()) as conn, conn:
        file_id = conn.execute(
            "INSERT INTO lib2_track_files(track_id,path,format,added_at) VALUES(?,?,?,datetime('now',?))",
            (track, str(path), path.suffix[1:], "+0 day" if added == "now" else added)).lastrowid
    return path, file_id


def _settle(lib, file_id=1, decision=METAL):
    return one_genre.settle(lib.db, [file_id], {"_genre_decided": decision}, lib.config)


@pytest.mark.parametrize("ext", FORMATS)
def test_the_first_song_decides_for_the_album_and_the_next_ones_take_it(tmp_path, monkeypatch, ext):
    lib = _lib(tmp_path, monkeypatch, ext, "Nu Metal, Rap Rock")
    assert _settle(lib) == 0                      # the file already says it
    assert _album(lib) == (["Nu Metal", "Rap Rock"], "merged", ["Nu Metal", "Rap Rock"])
    # a song whose own sources said more, and one that said something else
    for track, genre in ((8, "Nu Metal, Rap Rock, Pop, Rock"), (9, "Pop")):
        path, file_id = _another(lib, track, genre)
        assert _settle(lib, file_id, {**METAL, "genres": ["Pop"]}) == 1
        assert _genre(path) == "Nu Metal, Rap Rock"
    assert _album(lib)[0] == ["Nu Metal", "Rap Rock"] and _genre(lib.path) == "Nu Metal, Rap Rock"


def test_an_album_from_before_is_not_changed_by_a_new_song(tmp_path, monkeypatch):
    lib = _lib(tmp_path, monkeypatch)
    old, _ = _another(lib, 8, "Pop", added="-40 day")
    _say(lib, ["Rock"], "deezer")
    assert _settle(lib) == 1
    assert _album(lib) == (["Rock"], "deezer", None)
    assert (_genre(lib.path), _genre(old)) == ("Rock", "Pop")


def test_an_album_from_before_without_any_takes_it_and_stays_open(tmp_path, monkeypatch):
    lib = _lib(tmp_path, monkeypatch, genre="Nu Metal, Rap Rock")
    old, _ = _another(lib, 8, "Pop", added="-40 day")
    _settle(lib)
    assert _album(lib) == (["Nu Metal", "Rap Rock"], "merged", None) and _genre(old) == "Pop"


def test_genres_nobody_can_say_the_source_of_are_no_reason_to_change_a_new_file(tmp_path, monkeypatch):
    lib = _lib(tmp_path, monkeypatch)
    _another(lib, 8, "Pop", added="-40 day")
    _say(lib, ["Rock"], None)
    assert _settle(lib) == 0 and _genre(lib.path) == "Metal"


def test_what_somebody_chose_goes_into_the_new_file(tmp_path, monkeypatch):
    lib = _lib(tmp_path, monkeypatch)
    with closing(lib.db._get_connection()) as conn, conn:
        from core.library2.metadata_overrides import set_field_override
        set_field_override(conn, entity_type="release_group", entity_id=1, field_name="genres",
                           value=["Synthwave"])
    assert _settle(lib) == 1 and _genre(lib.path) == "Synthwave"
    assert _album(lib)[2] is None


def test_a_provider_the_settings_name_was_there_before_the_first_song(tmp_path, monkeypatch):
    lib = _lib(tmp_path, monkeypatch, **PREFER_ITUNES)
    _say(lib, ["Hard Rock"], "itunes")
    assert _settle(lib) == 1
    assert _album(lib) == (["Hard Rock"], "itunes", ["Hard Rock"]) and _genre(lib.path) == "Hard Rock"


def test_a_matched_album_counts_over_the_artists_genres(tmp_path, monkeypatch):
    lib = _lib(tmp_path, monkeypatch)
    _say(lib, ["Soundtrack"], "deezer")
    _settle(lib, decision={"genres": ["Chiptune"], "by": "artist", "by_song": False})
    assert _album(lib)[:2] == (["Soundtrack"], "deezer") and _genre(lib.path) == "Soundtrack"


def test_a_compilations_songs_keep_their_own(tmp_path, monkeypatch):
    lib = _lib(tmp_path, monkeypatch)
    assert _settle(lib, decision={**METAL, "by_song": True}) == 0 and _album(lib) == ([], None, None)
    with closing(lib.db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_artists SET name='Various Artists'")
    assert _settle(lib) == 0 and _album(lib) == ([], None, None) and _genre(lib.path) == "Metal"


def test_nothing_is_written_into_files_when_that_is_off(tmp_path, monkeypatch):
    lib = _lib(tmp_path, monkeypatch, **{tag_fill.SETTING: "off"})
    assert _settle(lib) == 0 and _genre(lib.path) == "Metal"
    assert _album(lib)[0] == ["Nu Metal", "Rap Rock"]


# ── the providers that come later ────────────────────────────────────────────

def _worker(lib, service, genres):
    """a provider's worker found the album"""
    with closing(lib.db._get_connection()) as conn, conn:
        write_provider_enrichment(conn, entity_type="album", entity_id=1, service=service,
                                  backfill={"genres": json.dumps(genres)})


def _gives_way(lib, provider):
    with closing(lib.db._get_connection()) as conn:
        return genre_source.genres_for_write(conn, "lib2_albums", 1, provider, ["Pop"],
                                             config_manager=lib.config) is not None


@pytest.fixture
def settings_of(monkeypatch):
    def use(lib):
        monkeypatch.setattr(genre_source, "_config", lambda: lib.config)
        return lib
    return use


def test_a_decided_genre_is_not_replaced_by_the_last_provider_that_ran(tmp_path, monkeypatch, settings_of):
    lib = settings_of(_lib(tmp_path, monkeypatch))
    assert _gives_way(lib, "deezer")              # nobody decided yet: as ever
    _settle(lib)
    for provider in ("deezer", "itunes", "plex", None):
        assert not _gives_way(lib, provider), provider


def test_the_source_the_settings_name_takes_it_over_and_the_files_follow(tmp_path, monkeypatch, settings_of):
    lib = settings_of(_lib(tmp_path, monkeypatch, genre="Nu Metal, Rap Rock", **PREFER_ITUNES))
    _settle(lib)
    touched, _ = _another(lib, 8, "My Own Genre")
    _scan(lib)
    _worker(lib, "deezer", ["Pop"])
    assert _album(lib)[0] == ["Nu Metal", "Rap Rock"]
    assert one_genre.follow(lib.db, lib.config) == {"albums": 0, "files": 0, "errors": 0}
    _worker(lib, "itunes", ["Hard Rock"])
    assert _album(lib) == (["Hard Rock"], "itunes", ["Nu Metal", "Rap Rock"])
    _age(lib.path)
    assert one_genre.follow(lib.db, lib.config) == {"albums": 1, "files": 1, "errors": 0}
    assert _genre(lib.path) == "Hard Rock"
    assert _genre(touched) == "My Own Genre"      # somebody tagged this one
    assert _album(lib)[2] == ["Hard Rock"]
    assert one_genre.follow(lib.db, lib.config)["albums"] == 0
    (row,) = fills(lib)                           # listed on the Tools page, with its undo
    assert row["source"] == "genre" and tag_fill.undo_fill(lib.db, row["id"], lib.config)["success"]
    assert _genre(lib.path) == "Nu Metal, Rap Rock"


def test_a_file_that_cannot_be_written_now_is_asked_again(tmp_path, monkeypatch, settings_of):
    lib = settings_of(_lib(tmp_path, monkeypatch, genre="Nu Metal, Rap Rock", **PREFER_ITUNES))
    _settle(lib)
    _scan(lib)
    _worker(lib, "itunes", ["Hard Rock"])
    lib.path.touch()                              # somebody is working on it
    assert one_genre.follow(lib.db, lib.config)["albums"] == 0 and _genre(lib.path) == "Nu Metal, Rap Rock"
    _age(lib.path)
    assert one_genre.follow(lib.db, lib.config)["files"] == 1


def test_what_somebody_picked_since_is_not_written_behind_their_back(tmp_path, monkeypatch, settings_of):
    from core.library2.metadata_overrides import set_field_override
    lib = settings_of(_lib(tmp_path, monkeypatch, genre="Nu Metal, Rap Rock", **PREFER_ITUNES))
    _settle(lib)
    _scan(lib)
    with closing(lib.db._get_connection()) as conn, conn:
        set_field_override(conn, entity_type="release_group", entity_id=1, field_name="genres", value=["Mine"])
    _worker(lib, "itunes", ["Hard Rock"])
    _age(lib.path)
    assert one_genre.follow(lib.db, lib.config)["files"] == 0
    assert _genre(lib.path) == "Nu Metal, Rap Rock"


def test_only_the_artists_genres_give_way_to_any_provider(tmp_path, monkeypatch, settings_of):
    lib = settings_of(_lib(tmp_path, monkeypatch, genre="Chiptune"))
    _settle(lib, decision={"genres": ["Chiptune"], "by": "artist", "by_song": False})
    _scan(lib)
    _worker(lib, "deezer", ["Soundtrack"])
    assert _album(lib)[:2] == (["Soundtrack"], "deezer")
    _age(lib.path)
    assert one_genre.follow(lib.db, lib.config)["files"] == 1 and _genre(lib.path) == "Soundtrack"


def _scan(lib):
    """the library reads its files again"""
    from core.library2.scan import rescan_files
    rescan_files(lib.db, source="import")
