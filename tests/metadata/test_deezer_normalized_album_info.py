"""Regression tests for the Deezer album-type/count corruption.

Verified seam (Sep 28, 2026): ``_build_album_info`` in
``core/metadata/album_tracks.py`` applies the typed ``Album.from_deezer_dict``
converter to already-normalized dicts (the shape the Deezer client's
``get_album()`` returns). The converter only read the RAW keys
(``record_type``/``nb_tracks``), so a normalized ``{'album_type': 'ep',
'total_tracks': 6}`` came out as ``{'album_type': 'album',
'total_tracks': 0}`` — the EP lost both its type signal and its count.

That corrupted dict flows into ``download_discography``
(``result['album']['album_type']``), the enriched album download, and the
album import matcher.
"""
import pytest

from core.metadata.album_tracks import _build_album_info
from core.metadata.types import Album


def _normalized_deezer_ep():
    # Shape returned by the Deezer client's get_album() — already normalized,
    # NOT the raw /album/{id} API payload.
    return {
        'id': '81827',
        'name': 'Collision Course',
        'album_type': 'ep',
        'total_tracks': 6,
        'artists': [{'name': 'Jay-Z'}],
        'release_date': '2004-11-30',
    }


def test_build_album_info_preserves_normalized_deezer_ep():
    info = _build_album_info(
        _normalized_deezer_ep(), '81827',
        album_name='Collision Course', artist_name='Jay-Z', source='deezer',
    )
    assert info['album_type'] == 'ep'
    assert info['total_tracks'] == 6


def test_build_album_info_preserves_normalized_deezer_single():
    d = _normalized_deezer_ep()
    d['album_type'] = 'single'
    d['total_tracks'] = 2
    info = _build_album_info(
        d, '81827', album_name='Collision Course',
        artist_name='Jay-Z', source='deezer',
    )
    assert info['album_type'] == 'single'
    assert info['total_tracks'] == 2


def test_deezer_converter_still_handles_raw_api_shape():
    raw = {
        'id': 81827,
        'title': 'Collision Course',
        'record_type': 'ep',
        'nb_tracks': 6,
        'artist': {'id': 412, 'name': 'Linkin Park'},
        'release_date': '2004-11-30',
    }
    album = Album.from_deezer_dict(raw)
    assert album.album_type == 'ep'
    assert album.total_tracks == 6


def test_deezer_converter_raw_shape_record_type_album_is_trusted():
    # deezer's own record_type is its word, 'album' included: re-guessing it
    # by count made wish you were here (5 tracks, 44 min) an ep (nov 16)
    raw = {
        'id': 999,
        'title': 'Wish You Were Here',
        'record_type': 'album',
        'nb_tracks': 5,
        'artist': {'id': 1, 'name': 'Someone'},
    }
    album = Album.from_deezer_dict(raw)
    assert album.album_type == 'album'
    assert album.total_tracks == 5


def test_deezer_converter_raw_shape_without_type_infers_from_count():
    raw = {'id': 999, 'title': 'Some EP', 'nb_tracks': 5,
           'artist': {'id': 1, 'name': 'Someone'}}
    assert Album.from_deezer_dict(raw).album_type == 'ep'


def test_deezer_converter_normalized_shape_direct():
    album = Album.from_deezer_dict(_normalized_deezer_ep())
    assert album.album_type == 'ep'
    assert album.total_tracks == 6


def _client_answer(source, *, genres=()):
    """a compilation as the client hands it over: the normalized shape"""
    return {'id': '60467892', 'name': 'Night Drive (Original Soundtrack)', 'album_type': 'album',
            'total_tracks': 18, 'release_date': '2018-04-06', 'genres': list(genres),
            'artists': [{'name': 'The Composer', 'id': '77'}], '_source': source}


@pytest.mark.parametrize("genres", [(), ("Rap",)])
@pytest.mark.parametrize("source", ["deezer", "itunes", "qobuz", "spotify"])
def test_the_sources_own_artist_and_title_beat_what_the_caller_assumed(source, genres):
    """a soundtrack opened from a performer's page was filed as the
    performer's: the converters read the raw keys, found no artist in the
    normalized answer and took the caller's. it depended on whether the album
    has genres (with them the converter raised and the old path was right)"""
    info = _build_album_info(_client_answer(source, genres=genres), '60467892',
                             album_name='Night Drive', artist_name='Guest Singer', source=source)
    assert [a['name'] for a in info['artists']] == ['The Composer']
    assert info['artist_name'] == 'The Composer'
    assert str(info['artist_id']) == '77'
    assert info['name'] == 'Night Drive (Original Soundtrack)'


def test_a_release_the_caller_has_no_name_for_is_not_called_by_its_id():
    assert _build_album_info(_client_answer('deezer'), '60467892', source='deezer')['name'] \
        == 'Night Drive (Original Soundtrack)'


def test_the_callers_artist_still_fills_an_answer_that_names_none():
    answer = {**_client_answer('deezer'), 'artists': [{'name': 'Unknown Artist', 'id': ''}]}
    info = _build_album_info(answer, '60467892', artist_name='The Composer', source='deezer')
    assert info['artist_name'] == 'The Composer'
