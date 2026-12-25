"""#2974: the deluxe edition somebody force downloads while the library holds
the standard one. Its songs come in even though the same ones are here. The
one that failed went on the wishlist, and the next check took it off again
because "the album" had it: the deluxe stayed one song short for good."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from core.downloads.wishlist_failed import add_failed_tracks_to_wishlist
from core.wishlist.library_match import (
    THIS_EDITION,
    _same_album,
    names_its_edition,
    wishlist_row_requires_album,
)
from core.wishlist.processing import (
    BatchOwnedChecker,
    build_wishlist_source_context,
    resolve_failed_track_requeue_provenance,
)
from core.wishlist.service import WishlistService
from database.music_database import MusicDatabase
from tests.support.catalogue_seed import seed_library_track

DELUXE = {"id": "deluxe-1", "name": "Rumours (Deluxe Edition)", "images": [], "album_type": "album", "total_tracks": 27}
SONG = {"id": "dreams-1", "name": "Dreams", "artists": [{"name": "Fleetwood Mac"}], "album": DELUXE,
        "track_number": 2, "disc_number": 1, "source": "deezer"}
BATCH = {"playlist_id": "album_deluxe-1", "playlist_name": "[Fleetwood Mac] Rumours (Deluxe Edition)", "profile_id": 1,
         "is_album_download": True, "force_download_all": True, "force_replace": True,
         "album_context": DELUXE, "artist_context": {"name": "Fleetwood Mac"}}


@pytest.fixture
def library(tmp_path, monkeypatch):
    """the standard album, whole"""
    db = MusicDatabase(database_path=str(tmp_path / "music.db"))
    wishes = WishlistService()
    wishes._database = db
    monkeypatch.setattr("core.wishlist.processing.get_wishlist_service", lambda: wishes)

    def own(album):
        path = tmp_path / album / "02 - Dreams.flac"
        path.parent.mkdir()
        path.write_bytes(b"audio")
        with db._get_connection() as conn:
            seed_library_track(conn, artist="Fleetwood Mac", album=album, title="Dreams",
                               album_server_id=album, track_server_id=f"{album}/2",
                               server_source="plex", file_path=str(path))

    own("Rumours")
    return SimpleNamespace(db=db, wishes=wishes, own=own)


def failed(library, batch, track=None):
    """the batch's song fails; the wish it leaves"""
    track = dict(track or SONG)
    add_failed_tracks_to_wishlist(batch, [{"track_name": "Dreams", "track_data": track, "spotify_track": track,
                                           "failure_reason": "no source"}], library.wishes)
    wishes = library.wishes.get_wishlist_tracks_for_download(profile_id=1)
    assert len(wishes) == 1
    return wishes[0]


def owned(library, wish):
    """what the check before a wishlist download says, and does"""
    checker = BatchOwnedChecker(library.db, 1, [wish], "plex", recheck_after_s=0)
    found, _track = checker.check(wish)
    assert bool(library.wishes.get_wishlist_tracks_for_download(profile_id=1)) is not found
    return found


def test_the_standard_album_does_not_answer_for_the_deluxe(library):
    wish = failed(library, BATCH)
    assert wishlist_row_requires_album(wish) == THIS_EDITION
    assert not owned(library, wish)
    # it comes in at last, and is off the list
    library.own("Rumours (Deluxe Edition)")
    assert owned(library, wish)


def test_a_wish_that_fails_again_still_names_it(library):
    wish = failed(library, BATCH)
    # the wishlist's own batch: it skips the owned check for all, and forces nothing
    again = failed(library, {"playlist_id": "wishlist", "playlist_name": "Wishlist (Album: Rumours)", "profile_id": 1,
                             "is_album_download": True, "force_download_all": True, "album_context": DELUXE}, wish)
    assert names_its_edition(again) and not owned(library, again)


def test_without_force_an_edition_is_the_album(library):
    wish = failed(library, {**BATCH, "force_download_all": False, "force_replace": False})
    assert wishlist_row_requires_album(wish) is True
    assert owned(library, wish)


def test_the_same_edition_downloaded_again_is_there_already(library):
    """force download of an album you have: a song that fails still has its old file"""
    library.own("Rumours [Deluxe Edition]")
    assert owned(library, failed(library, BATCH))


def test_the_library_sweep_agrees(library, monkeypatch):
    from core.downloads import cleanup

    class ThisLibrary(MusicDatabase):
        def __new__(cls, *_a, **_k):
            return library.db

    monkeypatch.setattr("core.wishlist_service.get_wishlist_service", lambda: library.wishes)
    monkeypatch.setattr("database.music_database.MusicDatabase", ThisLibrary)
    monkeypatch.setattr("database.music_database.get_database", lambda *_a, **_k: library.db)
    config = SimpleNamespace(get_active_media_server=lambda: "plex")
    failed(library, BATCH)
    cleanup.cleanup_wishlist_after_db_update(config)
    assert len(library.wishes.get_wishlist_tracks_for_download(profile_id=1)) == 1
    library.own("Rumours (Deluxe Edition)")
    cleanup.cleanup_wishlist_after_db_update(config)
    assert not library.wishes.get_wishlist_tracks_for_download(profile_id=1)


@pytest.mark.parametrize("batch, marked", [
    ({"is_album_download": True, "force_replace": True}, True),
    ({"is_album_download": True, "force_download_all": True}, False),     # the wishlist's own
    ({"force_replace": True}, False),                                     # a playlist has no edition
])
def test_only_a_forced_album_names_its_edition(batch, marked):
    assert ("this_edition" in build_wishlist_source_context(batch)) is marked


def test_a_song_that_belongs_to_a_playlist_leaves_the_mark_behind():
    """its wish goes back to the playlist, and that one wants the song"""
    wish = {**SONG, "source_type": "playlist", "source_info": {"playlist_id": 9, "playlist_name": "Jam Skatin"}}
    source_type, context = resolve_failed_track_requeue_provenance({**BATCH, "playlist_id": "wishlist"}, wish)
    assert source_type == "playlist" and "this_edition" not in context


@pytest.mark.parametrize("asked, here, same", [
    ("Rumours (Deluxe Edition)", "Rumours", False),
    ("Rumours", "Rumours (Deluxe Edition)", False),
    ("Rumours (Deluxe Edition)", "rumours - deluxe edition", True),
    ("\u00f7", "\u00f7", True),                    # no letter in it at all
    ("\u00f7", "\u00d7", False),
    ("\u00f7 (Deluxe)", "\u00f7", False),
])
def test_which_album_is_this_very_edition(asked, here, same):
    assert _same_album(asked, here, THIS_EDITION) is same


def test_the_mark_is_read_however_the_wish_is_stored():
    wish = {"source_type": "album", "album": DELUXE}
    assert names_its_edition({**wish, "source_info": {"this_edition": True}})
    assert names_its_edition({**wish, "source_info": json.dumps({"this_edition": True})})
    for other in (None, "", "{", "[]", "[" * 3000, {}, {"this_edition": "yes"}):
        assert not names_its_edition({**wish, "source_info": other})
    # a playlist's wish is for the song
    assert wishlist_row_requires_album({"source_type": "playlist", "source_info": {"this_edition": True}}) is False
