"""#2890: a re-tag finding about nothing but the cover never closed.

no source had a cover for the album, so the fix stopped before the check that
knows there is nothing to write. most of the files had a cover of their own,
which is the one the library shows. closing it is only half of it: the scan has
to stop filing the same thing for every file of the album.
"""

import io
import json
import time
from contextlib import closing
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC, Picture

from core.library2 import no_cover, provider_adapters
from core.library2.validation import finding_verified
from core.repair_worker import (
    RETAG_COVER_NOT_ASKED, RETAG_KEEPS_FILE_COVER, RETAG_NO_COVER_FOUND, RepairWorker,
)
from tests.library2.test_metadata_consistency import (  # noqa: F401 - fixtures
    _no_cover_art_artist_name_search, library, observe,
)


@pytest.fixture
def coverless(library, monkeypatch):
    """an album without a picture, covers switched on, and sources that have
    none. ``asked`` collects every time they were asked"""
    db, path, _ = library
    config = SimpleNamespace(get=lambda key, default=None: {
        'metadata_enhancement.embed_album_art': True,
        'metadata_enhancement.cover_art_download': False,
        'repair.jobs.library_retag': {'enabled': True}}.get(key, default))
    monkeypatch.setattr('core.metadata.common.get_config_manager', lambda: config)
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET image_url=NULL, spotify_id='sp-album' WHERE id=1")
    asked = []
    monkeypatch.setattr(provider_adapters, 'fetch_artwork_url', lambda kind, **kw: asked.append(kw) or None)
    worker = object.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, config, None
    return SimpleNamespace(db=db, path=path, config=config, worker=worker, asked=asked,
                           scan=lambda: observe((db, path, config)))


def _with_its_own_cover(path):
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', (8, 8), 'red').save(out, 'JPEG')
    audio, picture = FLAC(path), Picture()
    picture.type, picture.mime, picture.data = 3, 'image/jpeg', out.getvalue()
    audio.add_picture(picture)
    audio.save()


def _findings(lib, status='pending'):
    with closing(lib.db._get_connection()) as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM repair_findings WHERE status=? ORDER BY id', (status,))]


@pytest.mark.parametrize('own_cover, says', [(True, RETAG_KEEPS_FILE_COVER), (False, RETAG_NO_COVER_FOUND)])
def test_a_finding_about_nothing_but_the_cover_closes_and_stays_closed(coverless, own_cover, says):
    if own_cover:
        _with_its_own_cover(coverless.path)
    coverless.scan()
    (finding,) = _findings(coverless)
    checks = json.loads(finding['details_json'])['validation']['checks']
    assert checks['artwork_database'] == 'missing'
    assert checks['cover'] == ('correct' if own_cover else 'missing')

    before = coverless.path.read_bytes()
    result = coverless.worker.fix_finding(finding['id'])
    assert result['success'] is True and result['message'] == says, result
    assert _findings(coverless) == []
    assert coverless.path.read_bytes() == before
    # looked up by the album's own id, not by its name alone
    assert coverless.asked[0]['source_ids'] == {'spotify': 'sp-album'}

    # the file is read again: nothing new to say, so nothing is filed
    coverless.scan()
    assert _findings(coverless) == []


def test_the_sources_are_asked_once_for_an_album(coverless):
    coverless.scan()
    details = json.loads(_findings(coverless)[0]['details_json'])
    for _ in range(3):
        coverless.worker._fix_library_retag('track', 'lib2:7', str(coverless.path), dict(details))
    assert len(coverless.asked) == 1
    # a person pressing the button on this one gets a fresh answer
    coverless.worker._fix_library_retag('track', 'lib2:7', str(coverless.path),
                                        {**details, '_explicit_single_fix': True})
    assert len(coverless.asked) == 2


@pytest.mark.parametrize('own_cover', [True, False])
def test_a_source_that_did_not_answer_is_not_a_no(coverless, monkeypatch, own_cover):
    from core.lookup_failures import report_lookup_failure
    monkeypatch.setattr(provider_adapters, 'fetch_artwork_url', lambda kind, **kw: report_lookup_failure())
    if own_cover:
        _with_its_own_cover(coverless.path)
    coverless.scan()
    result = coverless.worker.fix_finding(_findings(coverless)[0]['id'])
    with closing(coverless.db._get_connection()) as conn:
        assert no_cover.nobody_has_one(conn, 1) is False
    if own_cover:
        # the library shows the file's own cover either way
        assert result['success'] is True, result
    else:
        assert result['success'] is False and result['error'] == RETAG_COVER_NOT_ASKED
        assert len(_findings(coverless)) == 1


def test_it_is_filed_again_when_asking_again_makes_sense(coverless):
    coverless.scan()
    coverless.worker.fix_finding(_findings(coverless)[0]['id'])

    def known():
        with closing(coverless.db._get_connection()) as conn:
            return no_cover.nobody_has_one(conn, 1)
    assert known() is True
    with closing(coverless.db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET musicbrainz_id='new-id' WHERE id=1")
    assert known() is False
    coverless.scan()
    assert len(_findings(coverless)) == 1

    no_cover.remember(coverless.db, 1)
    assert known() is True
    with closing(coverless.db._get_connection()) as conn, conn:
        conn.execute("UPDATE repair_empty_lookups SET checked_at=?", (time.time() - 31 * 86400,))
    assert known() is False


def test_the_other_tags_are_filed_as_before(coverless):
    no_cover.remember(coverless.db, 1)
    audio = FLAC(coverless.path)
    audio['title'] = ['Something Else']
    audio.save()
    coverless.scan()
    (finding,) = _findings(coverless)
    assert finding['description'] == 'title: mismatch'


def test_a_folder_without_its_cover_is_still_filed(coverless):
    """the file's own cover can go there, no source needed"""
    no_cover.remember(coverless.db, 1)
    issues = {'artwork_database': 'missing', 'artwork_sidecar': 'missing', 'title': 'mismatch'}
    file = {'track_id': 7}
    with closing(coverless.db._get_connection()) as conn:
        def left(cover):
            return no_cover.without_cover_rows(
                conn, file, {'album_id': 1, 'checks': {**issues, 'cover': cover}},
                {**issues, **({'cover': 'missing'} if cover == 'missing' else {})})
        assert left('correct') == {'artwork_sidecar': 'missing', 'title': 'mismatch'}
        assert left('missing') == {'title': 'mismatch'}
        # the album has a picture now: every row counts again
        conn.execute("UPDATE lib2_albums SET image_url='https://example.test/cover' WHERE id=1")
        assert left('correct') == issues


def test_a_count_the_library_had_the_day_of_the_scan_does_not_hold_it_open(coverless):
    """49903: the finding was filed with a total of 2, the library has no
    count any more"""
    checks = {'cover': 'missing', 'total_tracks': 'unknown', 'edition': 'correct'}
    finding = {'finding_type': 'library_retag', 'details': {
        'required_fields': ['cover', 'total_tracks'],
        'diff': [{'field': 'track_count', 'file_key': 'total_tracks', 'file_value': 13, 'db_value': 2, 'changed': True}]}}
    file = {'tags_json': json.dumps({'total_tracks': 13, '_validation': {'checks': checks}}), 'track_id': 7}
    with closing(coverless.db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET expected_track_count=NULL WHERE id=1")
        conn.execute("DELETE FROM lib2_release_tracks")
        conn.execute("DELETE FROM lib2_release_editions")
        assert finding_verified(conn, finding, [file]) is True
        # a count it does have, and the file's is another one: still open
        conn.execute("UPDATE lib2_albums SET expected_track_count=2 WHERE id=1")
        assert finding_verified(conn, finding, [file]) is False
