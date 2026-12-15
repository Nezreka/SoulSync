"""A whole cover art pass trusts the stored cover verdict of a file that has
not changed since it was read, instead of opening one audio file per album."""

import json

import test_missing_cover_art as base  # noqa: F401 - stubs and helpers
from test_missing_cover_art import _make_context, _make_db, _patch_artwork, _patch_disk, _found
from core.repair_jobs import missing_cover_art as mca


def _store(conn, path, *, size, cover):
    conn.execute("UPDATE lib2_track_files SET size=?, tags_json=?",
                 (size, json.dumps({"cover": cover, "title": "Track"})))
    conn.commit()


def _song(tmp_path, data=b"x" * 100):
    song = tmp_path / "01.flac"
    song.write_bytes(data)
    return str(song)


def test_an_unchanged_file_is_not_opened(monkeypatch, tmp_path):
    path = _song(tmp_path)
    conn = _make_db(album_image='https://has/thumb', file_path=path)
    _store(conn, path, size=100, cover=True)
    read = []
    _patch_disk(monkeypatch, resolved=path, embedded=False, sidecar=True, record=read)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(_make_context(conn))

    assert path not in read                 # the audio file was never opened
    assert result.findings_created == 0     # stored: it carries a cover


def test_a_stored_missing_cover_is_still_flagged(monkeypatch, tmp_path):
    path = _song(tmp_path)
    conn = _make_db(album_image='https://has/thumb', file_path=path)
    _store(conn, path, size=100, cover=False)
    _patch_disk(monkeypatch, resolved=path, embedded=True, sidecar=True)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(_make_context(conn))

    assert result.findings_created == 1


def test_a_file_whose_size_changed_is_read_again(monkeypatch, tmp_path):
    path = _song(tmp_path)
    conn = _make_db(album_image='https://has/thumb', file_path=path)
    _store(conn, path, size=90, cover=False)   # stored before a cover was embedded
    read = []
    _patch_disk(monkeypatch, resolved=path, embedded=True, sidecar=True, record=read)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(_make_context(conn))

    assert path in read
    assert result.findings_created == 0


def test_the_folder_cover_file_is_still_looked_up_live(monkeypatch, tmp_path):
    path = _song(tmp_path)
    conn = _make_db(album_image='https://has/thumb', file_path=path)
    _store(conn, path, size=100, cover=True)
    _patch_disk(monkeypatch, resolved=path, embedded=True, sidecar=False)
    _patch_artwork(monkeypatch, album=_found())

    result = mca.MissingCoverArtJob().scan(
        _make_context(conn, **{'metadata_enhancement.cover_art_download': True}))

    assert result.findings_created == 1     # no cover.jpg in the folder
