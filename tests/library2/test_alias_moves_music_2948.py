"""#2948: "Dolphin" and "Дельфин" are one act, spelled two ways. Linking the
alias with its music moves what is there, and what comes in later."""

from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2 import alias_filing as F
from core.library2.artist_aliases import AliasLinkError, link_artist_alias, unlink_artist_alias
from database.music_database import MusicDatabase
from tests.lib2_seed import artist, track

MAIN, ALIAS = "Дельфин", "Dolphin"


@pytest.fixture
def db(tmp_path, monkeypatch):
    database = MusicDatabase(str(tmp_path / "music.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: database)
    from core.imports.library_names import clear_cache
    clear_cache()
    yield database
    clear_cache()


@pytest.fixture
def two(db, tmp_path):
    """each has an album with a file; the alias's provider lists one more"""
    with closing(db._get_connection()) as conn:
        main, alias = artist(conn, MAIN), artist(conn, ALIAS)
        for name, album, number in ((MAIN, "Звезда", 1), (ALIAS, "Star", 2)):
            path = tmp_path / f"{number}.flac"
            path.write_bytes(b"audio")
            track(conn, name, album, f"Song {number}", path=str(path), track_number=number, credit=name)
            conn.execute("INSERT INTO lib2_album_artists(album_id,artist_id,role)"
                         " SELECT id, primary_artist_id, 'primary' FROM lib2_albums WHERE title=?", (album,))
        only_listed = conn.execute(
            "INSERT INTO lib2_albums(primary_artist_id,title,origin) VALUES(?,'Fishes','discography')",
            (alias,)).lastrowid
        conn.execute("INSERT INTO lib2_album_artists(album_id,artist_id,role) VALUES(?,?,'primary')",
                     (only_listed, alias))
        conn.commit()
    return SimpleNamespace(main=main, alias=alias, only_listed=only_listed)


def holdings(conn, artist_id):
    return (sorted(r[0] for r in conn.execute("SELECT title FROM lib2_albums WHERE primary_artist_id=?", (artist_id,))),
            conn.execute("SELECT COUNT(*) FROM lib2_album_artists WHERE artist_id=?", (artist_id,)).fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM lib2_track_artists WHERE artist_id=?", (artist_id,)).fetchone()[0])


def move(conn, two):
    link_artist_alias(conn, two.alias, two.main)
    moved = F.file_under_main(conn, two.alias)
    conn.commit()
    return moved


def test_the_music_moves_and_unlinking_brings_it_back(db, two):
    with closing(db._get_connection()) as conn:
        before = holdings(conn, two.main), holdings(conn, two.alias)
        assert move(conn, two) == {"albums": 1, "main_id": two.main}
        assert holdings(conn, two.main) == (["Star", "Звезда"], 2, 2)
        # what only a provider lists stays with the name it lists it under
        assert holdings(conn, two.alias) == (["Fishes"], 1, 0)
        assert F.file_under_main(conn, two.alias)["albums"] == 0  # again changes nothing
        unlink_artist_alias(conn, two.alias)
        assert (holdings(conn, two.main), holdings(conn, two.alias)) == before
        assert F.filing_id(conn, two.alias) == two.alias


def test_a_credit_the_main_artist_had_too_survives_both_ways(db, two):
    with closing(db._get_connection()) as conn:
        song = conn.execute("SELECT id FROM lib2_tracks WHERE title='Song 1'").fetchone()[0]
        conn.execute("INSERT INTO lib2_track_artists(track_id,artist_id,role) VALUES(?,?,'featured')", (song, two.alias))
        before = holdings(conn, two.main), holdings(conn, two.alias)
        move(conn, two)
        assert conn.execute("SELECT artist_id FROM lib2_track_artists WHERE track_id=?", (song,)).fetchall()[0][0] == two.main
        assert holdings(conn, two.alias)[2] == 0
        unlink_artist_alias(conn, two.alias)
        assert (holdings(conn, two.main), holdings(conn, two.alias)) == before


def test_a_plain_link_leaves_everything_where_it_is(db, two):
    with closing(db._get_connection()) as conn:
        before = holdings(conn, two.main), holdings(conn, two.alias)
        link_artist_alias(conn, two.alias, two.main)
        assert (holdings(conn, two.main), holdings(conn, two.alias)) == before
        assert F.filing_id(conn, two.alias) == two.alias and F.family(conn, two.main) == [two.main]
        with pytest.raises(AliasLinkError):
            F.file_under_main(conn, two.main)  # nobody's alias


def test_linking_it_to_another_artist_takes_its_music_along(db, two):
    with closing(db._get_connection()) as conn:
        move(conn, two)
        third = artist(conn, "Third")
        link_artist_alias(conn, two.alias, third)
        assert holdings(conn, two.main)[0] == ["Звезда"]
        assert holdings(conn, two.alias)[0] == ["Fishes", "Star"]


def test_a_new_download_is_named_and_filed_as_the_main_artist(db, two, tmp_path):
    from core.imports.library_names import clear_cache, library_artist_name
    from core.library2.autolink import link_download_into_library_v2
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_artists SET spotify_id='sp-dolphin' WHERE id=?", (two.alias,))
        conn.commit()
    ask = lambda **ids: library_artist_name(ALIAS, ids)  # noqa: E731
    assert ask(spotify="sp-dolphin") in (None, ALIAS)
    with closing(db._get_connection()) as conn:
        move(conn, two)
    clear_cache()
    assert ask(spotify="sp-dolphin") == MAIN
    clear_cache()
    assert ask() == MAIN  # the name alone, from a file's tags
    path = tmp_path / "new.flac"
    path.write_bytes(b"audio")
    link_download_into_library_v2({"_final_processed_path": str(path), "username": "import", "track_info": {
        "name": "New Song", "artist": ALIAS, "album": "New Album", "track_number": 1}})
    with closing(db._get_connection()) as conn:
        assert "New Album" in holdings(conn, two.main)[0]
        assert conn.execute("SELECT COUNT(*) FROM lib2_artists WHERE name=?", (ALIAS,)).fetchone()[0] == 1


def test_a_file_for_a_release_only_the_alias_listed_goes_to_the_main_artist(db, two, tmp_path):
    from core.library2.autolink import link_download_into_library_v2
    with closing(db._get_connection()) as conn:
        move(conn, two)
    path = tmp_path / "fishes.flac"
    path.write_bytes(b"audio")
    link_download_into_library_v2({"_final_processed_path": str(path), "username": "import", "track_info": {
        "name": "Fish", "artist": ALIAS, "album": "Fishes", "track_number": 1}})
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE title='Fishes'").fetchall()[0][0] == two.main
        assert conn.execute("SELECT COUNT(*) FROM lib2_albums WHERE title='Fishes'").fetchone()[0] == 1


def test_a_server_scan_doesnt_take_the_album_back(db, two):
    from core.library2.media_server_sync import upsert_album
    with closing(db._get_connection()) as conn:
        move(conn, two)
        album = upsert_album(conn.cursor(), server_source="plex", server_id="77", artist_id=two.alias, title="Star",
                             allow_create=True)
        assert conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?", (album,)).fetchone()[0] == two.main
        assert conn.execute("SELECT COUNT(*) FROM lib2_albums WHERE title='Star'").fetchone()[0] == 1


def test_an_update_of_the_aliass_catalogue_knows_the_moved_albums(db, two):
    from core.library2.discography import _existing_release_index
    with closing(db._get_connection()) as conn:
        assert set(_existing_release_index(conn, two.alias)) == {"star", "fishes"}
        move(conn, two)
        for who in (two.alias, two.main):
            assert {"star", "fishes"} <= set(_existing_release_index(conn, who))
        # it credits the alias on what it lists; that credit moves on too
        star = conn.execute("SELECT id FROM lib2_albums WHERE title='Star'").fetchone()[0]
        conn.execute("INSERT INTO lib2_album_artists(album_id,artist_id,role) VALUES(?,?,'primary')", (star, two.alias))
        F.settle(conn, two.alias)
        assert [r[0] for r in conn.execute("SELECT artist_id FROM lib2_album_artists WHERE album_id=?", (star,))] == [two.main]


def test_a_search_tries_the_other_name_last(db, two):
    from core.downloads.search_queries import automatic_search_queries, linked_artist_names
    from core.matching_engine import MusicMatchingEngine
    song = SimpleNamespace(name="Весна (Remastered)", artists=[MAIN], album="Звезда", duration_ms=0)
    assert linked_artist_names(MAIN) == []
    plain = automatic_search_queries(MusicMatchingEngine(), song, linked_artist_names(MAIN))
    with closing(db._get_connection()) as conn:
        link_artist_alias(conn, two.alias, two.main)  # a plain link is enough
        conn.commit()
    assert linked_artist_names(MAIN) == [ALIAS] and linked_artist_names(ALIAS) == [MAIN]
    assert automatic_search_queries(MusicMatchingEngine(), song, linked_artist_names(MAIN)) == [*plain, "Dolphin Весна"]
    assert linked_artist_names("") == linked_artist_names(None) == linked_artist_names("Nobody") == []


def test_a_found_file_under_the_other_name_is_accepted(db, two, monkeypatch):
    import core.acoustid_verification as A
    monkeypatch.setattr(A, "_get_mb_service", lambda: SimpleNamespace(lookup_artist_aliases=lambda name: ["Dolphin", "X"]))
    assert A._resolve_expected_artist_aliases("Somebody") == ["Dolphin", "X"]
    with closing(db._get_connection()) as conn:
        link_artist_alias(conn, two.alias, two.main)
        conn.commit()
    assert A._resolve_expected_artist_aliases(MAIN) == ["Dolphin", "X"]

    def down():
        raise RuntimeError("no network")
    monkeypatch.setattr(A, "_get_mb_service", down)
    assert A._resolve_expected_artist_aliases(MAIN) == [ALIAS]


@pytest.mark.parametrize("moved", [True, False])
def test_a_grab_that_names_the_track_files_it_too(db, two, tmp_path, moved):
    """an interactive grab says which track it is for and no artist is looked up"""
    from core.library2.autolink import link_download_into_library_v2
    with closing(db._get_connection()) as conn:
        song = conn.execute("INSERT INTO lib2_tracks(album_id,title,track_number) VALUES(?,'Fish',1)",
                            (two.only_listed,)).lastrowid
        conn.commit()
        if moved:
            move(conn, two)
    path = tmp_path / "fish.flac"
    path.write_bytes(b"audio")
    link_download_into_library_v2(
        {"_final_processed_path": str(path), "username": "grab", "lib2_entity": {
            "track_id": song, "album_id": two.only_listed, "artist_id": two.alias},
         "track_info": {"name": "Fish", "artist": ALIAS, "album": "Fishes", "track_number": 1}}, raise_on_error=True)
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT track_id FROM lib2_track_files WHERE path=?", (str(path),)).fetchall()[0][0] == song
        assert conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE title='Fishes'").fetchone()[0] == (
            two.main if moved else two.alias)
