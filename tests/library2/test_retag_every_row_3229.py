"""a re-tag finding closes when the file holds all of its rows, not only the
ones the tag check knows (#3229)."""
import json
from contextlib import closing

import pytest
from mutagen.flac import FLAC

from tests.library2.test_metadata_consistency import library, observe  # noqa: F401 - fixtures

ROWS = [{'field': 'Genre', 'file_key': 'genre', 'file_value': '', 'db_value': 'Rock', 'changed': True},
        {'field': 'BPM', 'file_key': 'bpm', 'file_value': '90', 'db_value': '120', 'changed': True},
        {'field': 'Original Date', 'file_key': 'original_date', 'file_value': '2001-05-01',
         'db_value': '1999-01-01', 'changed': True},
        {'field': 'Lyrics', 'file_key': 'lyrics', 'file_value': '', 'db_value': 'made-up words', 'changed': True}]


def _file(db, path, **tags):
    """the library says 120 and 1999-01-01, the file holds ``tags``"""
    audio = FLAC(path)
    for name, value in tags.items():
        audio[name] = [value]
    audio.save()
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET bpm=120 WHERE id=7')
        conn.execute("UPDATE lib2_albums SET original_release_date='1999-01-01' WHERE id=1")


def _finding(db, path, **details):
    with closing(db._get_connection()) as conn, conn:
        conn.execute("INSERT INTO repair_findings(id, job_id, finding_type, status, entity_type, entity_id, "
                     "file_path, details_json) VALUES(1, 'library_retag', 'library_retag', 'pending', 'track', "
                     "'lib2:7', ?, ?)", (str(path), json.dumps({'diff': ROWS, **details})))


def _state(db):
    with closing(db._get_connection()) as conn:
        return tuple(conn.execute('SELECT status, user_action FROM repair_findings WHERE id=1').fetchone())


CHECK = {'validation': {'checks': {'genre': 'missing', 'title': 'correct', 'artist': 'correct'}}}


@pytest.mark.parametrize('details', [CHECK, {**CHECK, 'required_fields': ['genre']}, {'required_fields': ['genre']}])
@pytest.mark.parametrize('bpm, original, closed', [
    ('90', '2001-05-01', False), ('120', '2001-05-01', False), ('90', '1999-01-01', False),
    ('120', '1999-01-01', True), ('120.0', '1999-01-01', True),
])
def test_the_rows_without_a_check_hold_it_open(library, details, bpm, original, closed):  # noqa: F811
    db, path, _ = library
    _file(db, path, bpm=bpm, originaldate=original)
    _finding(db, path, **details)
    observe(library)          # genre Rock is in the file by now
    assert _state(db) == (('resolved', 'validated') if closed else ('pending', None))


def test_a_row_the_library_has_given_up_does_not(library):  # noqa: F811
    db, path, _ = library
    _file(db, path, bpm='90', originaldate='1999-01-01')
    _finding(db, path, **CHECK)
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET bpm=90 WHERE id=7')
    observe(library)
    assert _state(db) == ('resolved', 'validated')


def test_a_fix_that_was_just_applied_is_judged_as_before(library):  # noqa: F811
    from core.library2.validation import finding_verified
    db, path, _ = library
    _file(db, path, bpm='90', originaldate='2001-05-01')
    file = observe(library)
    finding = {'finding_type': 'library_retag', 'details': {'diff': ROWS, **CHECK}}
    with closing(db._get_connection()) as conn:
        assert finding_verified(conn, finding, [file]) is True
        assert finding_verified(conn, finding, [file], every_row=True) is False
