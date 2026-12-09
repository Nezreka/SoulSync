"""#2549: re-tag never strips a version word from a file's title.

a file tagged "Wish Liszt (Toy Shop Madness) (Instrumental)" sat under a
library title without the "(Instrumental)". re-tag wrote the plain title over
it, the mirrored playlist that wants the instrumental stopped seeing it as
owned (the matcher reads "(Instrumental)" as another recording, rightly) and
the Wanted tab listed it. the next scan then offered the word back: a loop.

the file's version word is the evidence, so the diff, the writer and the tag
check all keep it. adding a version word the file lacks still writes, and a
title the user set by hand still wins.
"""

import json
from contextlib import closing

from mutagen.flac import FLAC

from core.library2 import retag
from core.library2.validation import settle_scan_findings
from core.tag_writer import build_tag_diff, keeps_version_title, write_tags_to_file
from tests.library2.test_metadata_consistency import (  # noqa: F401 - fixtures
    _no_cover_art_artist_name_search, library, observe,
)

INSTRUMENTAL = 'Wish Liszt (Toy Shop Madness) (Instrumental)'
PLAIN = 'Wish Liszt (Toy Shop Madness)'


def _title_row(file_title, db_title, **db_data):
    rows = build_tag_diff({'title': file_title}, {'title': db_title, **db_data})
    return next(d for d in rows if d['file_key'] == 'title')


def test_the_diff_keeps_a_version_word_the_library_lacks():
    row = _title_row(INSTRUMENTAL, PLAIN)
    assert row['changed'] is False
    assert row['protected'] is True


def test_the_diff_still_adds_a_version_word_the_file_lacks():
    # the stuck file from the issue: applying this puts the word back
    row = _title_row(PLAIN, INSTRUMENTAL)
    assert row['changed'] is True
    assert row['protected'] is False


def test_a_hand_set_title_still_writes():
    row = _title_row(INSTRUMENTAL, PLAIN, _manual_fields={'title': INSTRUMENTAL})
    assert row['changed'] is True


def test_other_title_fixes_still_write():
    assert _title_row('wish list', PLAIN)['changed'] is True
    # a remaster is the same recording, not a version word
    assert _title_row('Song - Remastered 2009', 'Song')['changed'] is True
    assert not keeps_version_title('Song (Live)', 'Song (Live at Wembley)')
    assert keeps_version_title('Song (Live)', 'Song (Acoustic)')


def test_the_writer_keeps_the_version_word(library):
    _db, path, _cfg = library
    audio = FLAC(path)
    audio['title'] = [INSTRUMENTAL]
    audio.save()
    result = write_tags_to_file(str(path), {'title': PLAIN}, embed_cover=False)
    assert result['success'] is True
    assert FLAC(path)['title'] == [INSTRUMENTAL]
    # and still adds it the other way
    audio = FLAC(path)
    audio['title'] = [PLAIN]
    audio.save()
    write_tags_to_file(str(path), {'title': INSTRUMENTAL}, embed_cover=False)
    assert FLAC(path)['title'] == [INSTRUMENTAL]


def test_a_retag_of_the_track_keeps_the_version_word(library):
    db, path, _cfg = library
    audio = FLAC(path)
    audio['title'] = ['Track 7 (Instrumental)']
    audio.save()
    stats = retag.write_tags(db, [7], embed_cover=False,
                             options=retag.retag_options({'fields': ['title']}))
    assert stats.get('errors', 0) in (0, [], None), stats
    assert FLAC(path)['title'] == ['Track 7 (Instrumental)']


def test_the_tag_check_files_no_finding_for_it(library):
    db, path, _cfg = library
    audio = FLAC(path)
    audio['title'] = ['Track 7 (Instrumental)']
    audio.save()
    row = observe(library)
    assert 'title' not in json.loads(row['metadata_gaps_json'])
    with closing(db._get_connection()) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM repair_findings WHERE details_json LIKE '%title%mismatch%'"
        ).fetchone()[0] == 0


def test_an_old_finding_that_strips_the_word_settles(library):
    db, path, cfg = library
    audio = FLAC(path)
    audio['title'] = ['Track 7 (Instrumental)']
    audio.save()
    observe(library)
    with closing(db._get_connection()) as conn, conn:
        conn.execute('DELETE FROM repair_findings')
        payload = {'validation': {'file_id': 1, 'track_id': 7, 'album_id': 1,
                                  'checks': {'title': 'mismatch'}, 'source': 'scan'}}
        conn.execute(
            "INSERT INTO repair_findings(job_id,finding_type,severity,entity_type,entity_id,file_path,"
            "title,description,details_json) VALUES('library_retag','library_retag','info','track',"
            "'lib2:7',?,'Metadata issues','x',?)", (str(path), json.dumps(payload)))
    stats = settle_scan_findings(db, cfg)
    assert stats['closed'] == 1


def test_an_applied_strip_finding_verifies_done(library):
    """a finding filed before the fix asked to strip the word. applying it
    writes nothing to the title now, and the check has to call that done,
    or the finding stays open forever"""
    from core.library2.validation import finding_verified, validate_tags
    db, path, cfg = library
    audio = FLAC(path)
    audio['title'] = ['Track 7 (Instrumental)']
    audio.save()
    row = observe(library)
    with closing(db._get_connection()) as conn:
        checks = validate_tags(conn, 1, {'title': 'Track 7 (Instrumental)'}, cfg)['checks']
        assert checks['title'] == 'differs'
        finding = {'finding_type': 'library_retag', 'details': {'required_fields': ['title']}}
        assert finding_verified(conn, finding, [row]) is True
