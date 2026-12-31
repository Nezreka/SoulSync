"""#3172: a MusicBrainz release became its artist's id.

A single picked from a MusicBrainz search came with its artist's name and no
id, and the search page sent the release's in its place. The library stored it
on the artist, and "Make it perfect" wrote it over thirteen files that had the
right one. Navidrome then found nobody by it and showed another Pandora."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from mutagen import File

from core.imports.context import get_provider_source_ids, is_the_albums_id
from core.library.embedded_id_reconcile import _artist_id_fits
from core.library2 import artist_identity_repair as R
from core.library2 import autolink as A
from core.library2.confirmed_intent import _intent_fields
from core.library2.identity_history import is_a_releases_id
from core.metadata import make_perfect, tag_history, tagfields
from core.metadata.common import get_mutagen_symbols
from core.metadata.musicbrainz_tags import artist_id_goes_in
from tests.lib2_seed import album, artist

RELEASE = "8f062512-0000-4000-8000-00000000000a"
GROUP = "8f062512-0000-4000-8000-00000000000b"
RIGHT = "1f7b9d53-0000-4000-8000-00000000000c"
OTHER = "2a7b9d53-0000-4000-8000-00000000000d"
GUEST = "3b7b9d53-0000-4000-8000-00000000000e"


# --- a download ----------------------------------------------------------------

def _download(artist_id, album_id=RELEASE, source="musicbrainz", **album_ids):
    return {"source": source, "artist": {"name": "Pandora", "id": artist_id},
            "album": {"name": "Trust Me", "id": album_id, **album_ids},
            "track_info": {"name": "Trust Me", "id": "rec-1", "artists": [{"name": "Pandora"}],
                           "album": {"name": "Trust Me", "id": album_id}}}


@pytest.mark.parametrize("context,kept", [
    (_download(RELEASE), ""),
    (_download(RELEASE.upper()), ""),
    (_download(GROUP, release_group_id=GROUP), ""),                     # the page had the group, the album says both
    (_download("77", "77", "deezer"), ""),
    (_download("77", "12", "itunes", external_ids={"itunes": "77"}), ""),
    (_download(RIGHT), RIGHT),
    (_download("77", "78", "deezer"), "77"),
])
def test_the_albums_id_is_not_the_artists(context, kept):
    assert get_provider_source_ids(context)["artist_id"] == kept


def test_a_stand_in_is_no_id():
    assert not is_the_albums_id("from_sync_modal", {"id": "from_sync_modal"})
    assert not is_the_albums_id("", {"id": ""}) and not is_the_albums_id(None, None)


def test_a_confirmed_search_keeps_it_off_too():
    asked = {"album_context": {"id": RELEASE, "name": "Trust Me", "artists": [{"name": "Pandora", "id": RELEASE}]},
             "artist_context": {"id": RELEASE, "name": "Pandora", "source": "musicbrainz"}}
    said = _intent_fields({"name": "Trust Me", "artists": [{"name": "Pandora"}]}, **asked)
    assert said["artist_provider_id"] is None and said["album_artist_provider_id"] is None
    assert said["album_provider_id"] == RELEASE
    asked["artist_context"]["id"] = RIGHT
    assert _intent_fields({"name": "Trust Me", "artists": [{"name": "Pandora"}]}, **asked)["artist_provider_id"] == RIGHT


def test_musicbrainz_names_the_artist_with_the_id():
    from core.musicbrainz_search import MusicBrainzSearchClient

    client = MusicBrainzSearchClient.__new__(MusicBrainzSearchClient)
    release = {"id": RELEASE, "title": "Trust Me", "media": [], "release-group": {"id": GROUP},
               "artist-credit": [{"name": "Pandora", "artist": {"id": RIGHT, "name": "Pandora"}},
                                 {"name": "K. Nine", "artist": {"id": GUEST, "name": "K-Nine"}}]}
    client._client = type("Asked", (), {"get_release": staticmethod(lambda *_a, **_k: release)})()
    assert client._render_release_as_album(RELEASE)["artists"] == [
        {"name": "Pandora", "id": RIGHT}, {"name": "K-Nine", "id": GUEST}]


# --- the library ---------------------------------------------------------------

@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    """a library with every table, for the watchlist and what MusicBrainz said"""
    from contextlib import closing

    from database.music_database import MusicDatabase
    with closing(MusicDatabase(str(tmp_path_factory.mktemp("whole") / "music.db"))._get_connection()) as conn:
        yield conn


def _pandora(conn, held=RELEASE, **ids):
    ids = {"musicbrainz": held, **ids}
    artist_id = artist(conn, "Pandora", musicbrainz_id=ids["musicbrainz"], external_ids=json.dumps(ids))
    album(conn, "Pandora", "Trust Me", musicbrainz_id=RELEASE, musicbrainz_release_group_id=GROUP)
    return artist_id


def _ids(conn, artist_id):
    row = conn.execute("SELECT musicbrainz_id, external_ids FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()
    return row[0], json.loads(row[1] or "{}")


@pytest.mark.parametrize("held", [RELEASE, GROUP])
def test_what_was_stored_comes_off(imported_conn, held):
    pandora = _pandora(imported_conn, held, deezer="77")
    right = artist(imported_conn, "Ada", musicbrainz_id=RIGHT, external_ids=json.dumps({"musicbrainz": RIGHT}))
    imported_conn.execute("INSERT INTO lib2_provider_attempts(entity_type, entity_id, service, status) "
                          "VALUES('artist', ?, 'musicbrainz', 'matched')", (pandora,))

    assert R.take_album_ids_off(imported_conn) == {"ids": 1, "stopped": False, "albums": []}

    assert _ids(imported_conn, pandora) == (None, {"deezer": "77"})
    assert _ids(imported_conn, right)[0] == RIGHT
    # asked for by name again, and a file that still says it doesn't bring it back
    assert not imported_conn.execute("SELECT 1 FROM lib2_provider_attempts WHERE entity_id=? AND service='musicbrainz' "
                                     "AND entity_type='artist'", (pandora,)).fetchall()
    assert not _artist_id_fits(imported_conn, pandora, "musicbrainz", held)
    assert R.take_album_ids_off(imported_conn)["ids"] == 0


def test_the_album_can_be_gone_since(imported_conn):
    pandora = _pandora(imported_conn)
    imported_conn.execute("DELETE FROM lib2_albums WHERE musicbrainz_id=?", (RELEASE,))
    assert is_a_releases_id(imported_conn, RELEASE)
    assert R.take_album_ids_off(imported_conn)["ids"] == 1
    assert _ids(imported_conn, pandora)[0] is None


def test_another_service_only_by_an_album_of_theirs(imported_conn):
    """77 can be one artist's and another one's album at Deezer"""
    mine = artist(imported_conn, "Ada", external_ids=json.dumps({"deezer": "77", "amazon": "Ada"}))
    album(imported_conn, "Ada", "Ada", external_ids=json.dumps({"deezer": "77", "amazon": "Ada"}))
    other = artist(imported_conn, "Bo", external_ids=json.dumps({"deezer": "12"}))
    album(imported_conn, "Ada", "Second", external_ids=json.dumps({"deezer": "12"}))
    assert R.take_album_ids_off(imported_conn)["ids"] == 1
    assert _ids(imported_conn, mine)[1] == {"amazon": "Ada"}
    assert _ids(imported_conn, other)[1] == {"deezer": "12"}


def test_an_artists_id_on_an_album_stays_the_artists(whole):
    ada = artist(whole, "Ada", musicbrainz_id=RIGHT, external_ids=json.dumps({"musicbrainz": RIGHT}))
    album(whole, "Ada", "One", musicbrainz_id=RIGHT)
    whole.execute("INSERT INTO musicbrainz_cache(entity_type, entity_name, musicbrainz_id, metadata_json) "
                  "VALUES('artist', 'Ada', ?, '{}')", (RIGHT,))
    assert R.take_album_ids_off(whole)["ids"] == 0
    assert _ids(whole, ada)[0] == RIGHT


def test_the_watchlists_copy_goes_too(whole):
    _pandora(whole)
    whole.execute("INSERT INTO watchlist_artists(artist_name, musicbrainz_artist_id) VALUES('Pandora', ?)", (RELEASE,))
    assert R.take_album_ids_off(whole)["ids"] == 1
    assert whole.execute("SELECT musicbrainz_artist_id FROM watchlist_artists WHERE artist_name='Pandora'"
                         ).fetchone()[0] is None


def test_the_next_download_doesnt_store_it_again(imported_conn):
    pandora = _pandora(imported_conn, "")
    found = A._find_or_create_artist(imported_conn, "Pandora", spotify_id=RELEASE, source="musicbrainz")
    assert found == pandora and "musicbrainz" not in {k: v for k, v in _ids(imported_conn, pandora)[1].items() if v}


# --- files -----------------------------------------------------------------------

@pytest.mark.parametrize("held,wanted,picked,said", [
    ([], RIGHT, False, "goes"),
    (["not an id"], RIGHT, False, "goes"),
    ([RELEASE], RIGHT, False, "goes"),
    ([RIGHT, GUEST], RIGHT, False, "stays"),        # a duet keeps both
    ([OTHER], RIGHT, False, "differs"),
    ([OTHER], RIGHT, True, "goes"),                 # somebody picked the library's match
])
def test_when_an_artists_id_goes_into_a_file(held, wanted, picked, said):
    assert artist_id_goes_in(held, wanted, picked=picked, wrong=lambda mbid: mbid == RELEASE) == said


@pytest.fixture
def song(imported_conn, tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg needed for temporary audio")
    path = tmp_path / "song.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.2", str(path)], check=True)

    def make(in_file, in_library):
        audio = File(path)
        audio["musicbrainz_artistid"] = in_file
        audio.save()
        from tests.library2.test_retag import _seed_album_with_files
        who, release, track = _seed_album_with_files(imported_conn, path=str(path))
        imported_conn.execute("UPDATE lib2_artists SET musicbrainz_id=? WHERE id=?", (in_library, who))
        imported_conn.execute("UPDATE lib2_albums SET musicbrainz_id=? WHERE id=?", (RELEASE, release))
        imported_conn.commit()

        def run(dry):
            return make_perfect.run_make_it_perfect(imported_conn, "track", track, dry_run=dry)
        return who, run, lambda: tagfields.read(File(path), get_mutagen_symbols(), "musicbrainz_artist_id")
    return make


@pytest.mark.parametrize("in_file,in_library,after,kept", [
    ([RIGHT], RELEASE, [RIGHT], 0),                 # what happened to the thirteen
    ([RIGHT], OTHER, [RIGHT], 1),                   # one of the two is wrong: said, not written
    ([RELEASE], RIGHT, [RIGHT], 0),                 # the thirteen, once the library knows better
    ([RIGHT, GUEST], RIGHT, [RIGHT, GUEST], 0),
])
def test_make_it_perfect_leaves_a_files_own_artist(imported_conn, song, in_file, in_library, after, kept):
    _who, run, read = song(in_file, in_library)
    preview = run(True)
    assert preview["kept_ids"] == kept
    said = [change for change in preview["previews"][0]["changes"] if change["canonical"] == "musicbrainz_artist_id"]
    assert not any(change["changed"] for change in said) or after != in_file
    assert run(False)["success"] and read() == after


def test_a_match_somebody_picked_goes_in(imported_conn, song):
    who, run, read = song([OTHER], RIGHT)
    imported_conn.execute("INSERT INTO lib2_provider_attempts(entity_type, entity_id, service, status) "
                          "VALUES('artist', ?, 'musicbrainz', 'manual')", (who,))
    imported_conn.commit()
    assert run(False)["success"] and read() == [RIGHT]


def test_the_undo_of_a_run_still_holds(imported_conn, song):
    _who, run, read = song([RELEASE], RIGHT)
    done = run(False)
    assert read() == [RIGHT]
    assert tag_history.undo_tag_batch(imported_conn, done["batch_id"])["success"] and read() == [RELEASE]
