"""#2954: a tempo deezer told the library after the import never reached a file
without one, and a 0 in the file counted as having one."""

from contextlib import closing

import pytest

from core.library2 import tag_fill
from core.library2.tag_cache import plausible_bpm
from core.tag_writer import write_tag_fields
from tests.library2.test_tag_fill import (  # noqa: F401 - the last one is a fixture
    FORMATS, _age, _build, _no_locks_left_over, observe, tags)


def _known(lib, bpm):
    with closing(lib.db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_tracks SET bpm=? WHERE id=7", (bpm,))


def _in_file(lib, bpm):
    assert write_tag_fields(str(lib.path), {'bpm': bpm})['success']
    _age(lib.path)


def _fill(lib):
    # a file somebody touched this minute is left alone
    _age(lib.path)
    return tag_fill.fill_file(lib.db, 1, config=lib.config)


def _bpm(lib):
    return plausible_bpm(tags(lib).get('bpm'))


@pytest.mark.parametrize('ext', FORMATS)
def test_a_known_tempo_reaches_a_file_without_one(tmp_path, monkeypatch, ext):
    lib = _build(tmp_path, monkeypatch, ext)
    observe(lib)
    _known(lib, 124)
    assert not _fill(lib).get('error')
    assert _bpm(lib) == 124
    # and that's it: the next pass has nothing to do
    assert _fill(lib) == {'skip': 'nothing'}


@pytest.mark.parametrize('there, known, after', [(0, 124, 124), (9999, 124, 124), (100, 124, 100), (0, None, None), (0, 0, None)])
def test_only_a_file_without_a_tempo_gets_one(tmp_path, monkeypatch, there, known, after):
    lib = _build(tmp_path, monkeypatch)
    _in_file(lib, there)
    observe(lib)
    _known(lib, known)
    _fill(lib)
    assert _bpm(lib) == after


def test_a_tempo_somebody_took_out_again_stays_out(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch)
    observe(lib)
    _known(lib, 124)
    _fill(lib)
    from mutagen.flac import FLAC
    audio = FLAC(str(lib.path))
    del audio['bpm']
    audio.save()
    observe(lib)
    assert _fill(lib).get('skip') in ('held', 'nothing')
    assert _bpm(lib) is None
