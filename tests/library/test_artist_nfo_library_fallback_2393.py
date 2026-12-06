"""#2393 (PfannkuchenWolf): import-time artist.nfo and pictures hung on the
file's MusicBrainz id.

the id is only in the file when MusicBrainz answered for it, so with
MusicBrainz slow or down the import wrote neither artist.nfo nor
poster.jpg / background.jpg. the folder was then never tried again that
run, even when a later file had the id. and Deezer and Spotify were never
asked for a picture, so artists only they have a photo for never got one.
"""
from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET

import pytest

MBID = "7361605f-ac00-4310-8728-3c60768327f6"
SPOTIFY_PHOTO = "https://i.scdn.co/image/ab6761610000e5eb0123"


class Config:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def library(tmp_path, monkeypatch):
    """a library with the artist, its ids, and the file's tags without an mbid."""
    from database.music_database import MusicDatabase
    import database.music_database as music_database
    from tests import lib2_seed

    db = MusicDatabase(str(tmp_path / "music.db"))
    with db._get_connection() as conn:
        lib2_seed.artist(conn, "Metal Scar Radio", musicbrainz_id=MBID,
                         external_ids=json.dumps({"deezer": "102456832"}),
                         image_url=SPOTIFY_PHOTO)
        conn.commit()
    monkeypatch.setattr(music_database, "get_database", lambda: db)

    folder = tmp_path / "music" / "Metal Scar Radio"
    album = folder / "Yi"
    album.mkdir(parents=True)
    track = album / "01 - The World Is Waking.flac"
    track.write_bytes(b"fake-audio")
    import core.library.file_tags as file_tags
    monkeypatch.setattr(file_tags, "read_embedded_tags",
                        lambda p: {"available": True, "tags": {"albumartist": "Metal Scar Radio"}})
    return db, str(track), str(folder)


def _cfg(tmp_path):
    return Config(**{"library.write_artist_nfo": True,
                     "library.music_paths": [str(tmp_path / "music")]})


def test_the_import_falls_back_to_the_library_artists_ids(tmp_path, library):
    from core.library.artist_nfo import ensure_artist_nfo_for_track
    _, track, folder = library
    calls = []
    ok, detail = ensure_artist_nfo_for_track(
        track, _cfg(tmp_path), library_lookup=True,
        artwork=lambda *a, **k: calls.append((a, k)))
    assert ok, detail
    root = ET.parse(os.path.join(folder, "artist.nfo")).getroot()
    assert root.findtext("name") == "Metal Scar Radio"
    assert root.findtext("musicbrainzartistid") == MBID
    assert calls == [((folder, "Metal Scar Radio", MBID),
                      {"deezer_id": "102456832", "fallback_photo": SPOTIFY_PHOTO})]


def test_the_pipeline_asks_for_the_library_fallback(monkeypatch):
    """the import path is what turns the lookup on."""
    import core.library.artist_nfo as artist_nfo
    from core.imports import pipeline
    seen = {}
    monkeypatch.setattr(artist_nfo, "ensure_artist_nfo_for_track",
                        lambda *a, **k: seen.update(k) or (False, "stub"))
    pipeline._maybe_write_artist_nfo({}, "/x/y.flac", Config())
    assert seen.get("library_lookup") is True
    assert seen.get("artwork") is artist_nfo.schedule_artist_artwork


def test_two_library_artists_that_disagree_give_no_id(tmp_path, library):
    from core.library.artist_nfo import library_artist_ids
    from tests import lib2_seed
    db, _, _ = library
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (name, name_key, musicbrainz_id, image_url) "
                     "VALUES ('Metal Scar Radio', 'metal scar radio x', ?, ?)",
                     ("0383dadf-2a4e-4d10-a46a-e9e041da8eb3", SPOTIFY_PHOTO))
        conn.commit()
    ids = library_artist_ids("metal scar radio", db)
    assert ids["mbid"] == "" and ids["deezer_id"] == "102456832"
    assert ids["photo"] == SPOTIFY_PHOTO
    assert lib2_seed  # the seed helper made the first row


def test_only_a_spotify_photo_is_used_as_the_last_resort():
    from core.library.artist_nfo import spotify_photo_url
    assert spotify_photo_url(SPOTIFY_PHOTO) == SPOTIFY_PHOTO
    assert spotify_photo_url("/library/metadata/12/thumb") == ""
    assert spotify_photo_url("/api/image-cache/abc") == ""
    assert spotify_photo_url("https://cdn-images.dzcdn.net/images/artist/x/1000x1000.jpg") == ""


def test_the_picture_lookup_asks_deezer_and_spotify(tmp_path):
    from core.library.artist_image import write_artist_artwork
    asked = []

    class Art:
        fits_photo = fits_background = None

        def candidates(self, name, mbid="", deezer_id="", fallback_photo=""):
            asked.append((name, mbid, deezer_id, fallback_photo))
            return {"photos": [], "backgrounds": []}

        def first_that_fits(self, options, check):
            return None

    write_artist_artwork(str(tmp_path), "Metal Scar Radio", "", deezer_id="102456832",
                         fallback_photo=SPOTIFY_PHOTO, artwork=Art())
    assert asked == [("Metal Scar Radio", "", "102456832", SPOTIFY_PHOTO)]


def test_a_folder_is_tried_again_when_a_later_file_brings_an_id(tmp_path, monkeypatch):
    import core.library.artist_image as artist_image
    import core.library.artist_nfo as artist_nfo

    class Inline:
        def __init__(self, target, **_kw):
            self.target = target

        def start(self):
            self.target()

    ran = []
    monkeypatch.setattr(artist_nfo.threading, "Thread", Inline)
    monkeypatch.setattr(artist_nfo, "_artwork_tried", {})
    monkeypatch.setattr(artist_image, "write_artist_artwork",
                        lambda folder, name, mbid, **ids: ran.append((mbid, ids)) or {})
    folder = str(tmp_path)
    assert artist_nfo.schedule_artist_artwork(folder, "Metal Scar Radio", "")
    assert not artist_nfo.schedule_artist_artwork(folder, "Metal Scar Radio", "")
    assert artist_nfo.schedule_artist_artwork(folder, "Metal Scar Radio", MBID)
    assert not artist_nfo.schedule_artist_artwork(folder, "Metal Scar Radio", MBID)
    assert artist_nfo.schedule_artist_artwork(folder, "Metal Scar Radio", MBID,
                                              deezer_id="102456832")
    assert [mbid for mbid, _ in ran] == ["", MBID, MBID]


def test_the_backfill_hands_deezer_and_spotify_to_the_pictures(tmp_path, library, monkeypatch):
    from core.repair_jobs import artist_nfo_backfill
    from core.repair_jobs.base import JobContext
    from tests import lib2_seed
    db, track, folder = library
    with db._get_connection() as conn:
        lib2_seed.track(conn, "Metal Scar Radio", "Yi", "The World Is Waking", path=track)
        conn.commit()
    asked = []
    monkeypatch.setattr(artist_nfo_backfill, "_write_artwork",
                        lambda folder, name, mbid, **ids: asked.append((folder, mbid, ids)))
    ctx = JobContext(db=db, transfer_folder=str(tmp_path), config_manager=Config(),
                     create_finding=None)
    result = artist_nfo_backfill.ArtistNfoBackfillJob().scan(ctx)
    assert result.auto_fixed == 1
    assert asked == [(folder, MBID, {"deezer_id": "102456832", "fallback_photo": SPOTIFY_PHOTO})]
