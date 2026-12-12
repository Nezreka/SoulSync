"""one song downloaded from a 13-song album: the library knows the album has 13
songs (expected_track_count, 13 track rows, edition track_count 13), but only the
downloaded song is on the edition, as on my 3.7.2 library."""
from contextlib import closing

from mutagen.flac import FLAC

from core.library2.editions import backfill_editions
from core.library2.retag import write_tags
from core.library2.validation import import_reference
from core.metadata.source import _apply_metadata_reference
from tests.library2.test_metadata_consistency import library, observe  # noqa: F401 (fixture)


def _state(db):
    with closing(db._get_connection()) as conn:
        return conn.execute('SELECT COUNT(*) FROM lib2_release_tracks WHERE release_edition_id=1').fetchone()[0]


def test_partial_album_download_gets_no_track_total(library, monkeypatch):
    db, path, _ = library
    monkeypatch.setattr('database.music_database.get_database', lambda: db)
    with closing(db._get_connection()) as conn, conn:
        conn.execute('DELETE FROM lib2_release_tracks WHERE track_id != 7')
        conn.execute('UPDATE lib2_release_editions SET is_default=1')  # the album's one edition
        album = conn.execute('SELECT expected_track_count FROM lib2_albums WHERE id=1').fetchone()[0]
        rows = conn.execute('SELECT COUNT(*) FROM lib2_tracks WHERE album_id=1').fetchone()[0]
        edition = conn.execute('SELECT track_count FROM lib2_release_editions WHERE id=1').fetchone()[0]
    print(f"\nlibrary: expected_track_count={album}, track rows={rows}, edition track_count={edition}, "
          f"songs on the edition={_state(db)}")

    reference = import_reference({'lib2_entity': {'track_id': 7}})
    metadata = {'title': 'Track 7', 'track_number': 7, 'total_tracks': 13, 'disc_number': 1}
    _apply_metadata_reference(metadata, reference)
    print(f"import_reference track_count: {reference['track_count']}")
    print(f"import: total_tracks 13 -> {metadata['total_tracks']} after _apply_metadata_reference")

    audio = FLAC(path)
    del audio['tracktotal']
    audio.save()
    observe(library)
    write_tags(db, [7], embed_cover=False)
    print(f"Re-tag write: TRACKTOTAL in file = {FLAC(path).get('tracktotal')}")

    # what the start-up pass (run_library_v2_backfills -> backfill_editions) does
    with closing(db._get_connection()) as conn, conn:
        backfill_editions(conn.cursor())
    print(f"after backfill_editions: songs on the edition={_state(db)}, "
          f"import_reference track_count: {import_reference({'lib2_entity': {'track_id': 7}})['track_count']}")
    observe(library)
    write_tags(db, [7], embed_cover=False)
    print(f"Re-tag write: TRACKTOTAL in file = {FLAC(path).get('tracktotal')}")
    assert metadata['total_tracks'] == 13


def test_the_imports_count_stands_in_only_on_a_one_disc_album():
    """the import's count is the whole album's, the library's is per disc: on
    a second disc, or an album known to have two, it never stands in"""
    def apply(**meta):
        metadata = {'title': 'x', 'track_number': 3, 'total_tracks': 24, 'disc_number': 1, **meta}
        _apply_metadata_reference(metadata, {'track_count': None})
        return metadata['total_tracks']

    assert apply() == 24
    assert apply(disc_number=2) is None
    assert apply(total_discs=2) is None
    metadata = {'title': 'x', 'track_number': 3, 'total_tracks': 24, 'disc_number': 1}
    _apply_metadata_reference(metadata, {'track_count': 12})
    assert metadata['total_tracks'] == 12   # the library's own count still wins
