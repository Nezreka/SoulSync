"""The one request behind all four Tidal searches.

Skowl reported artist matching failing with nothing but
"Tidal artist search failed: 400" in the log (Sept 22 2026): the line could
not say what Tidal objected to, and it was at debug, so it never reached
app.log. #1290 found what it was objecting to: tidal retired
/searchResults/{query}, so every search 400'd INVALID_RESOURCE_ID and read as
"not found". the query is a filter[query] param on /searchResults now.
"""

import types

import pytest
import requests

import core.tidal_client as tidal_mod
from core.tidal_client import TidalClient, _clean_search_query


class _Response:
    def __init__(self, status_code=200, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        return self._payload


def _client(response, calls):
    """A TidalClient with everything but the request stubbed out."""
    client = TidalClient.__new__(TidalClient)
    client.base_url = 'https://openapi.tidal.com/v2'
    client._ensure_valid_token = lambda: True

    def _get(url, params=None, timeout=None):
        calls.append({'url': url, 'params': params})
        return response

    client.session = types.SimpleNamespace(get=_get)
    return client


def _warnings(monkeypatch):
    messages = []
    monkeypatch.setattr(
        tidal_mod.logger, 'warning', lambda msg, *a, **k: messages.append(str(msg))
    )
    return messages


# ── the query ──

def test_ordinary_names_pass_through_untouched():
    # requests encodes the param; no path-segment mangling any more
    assert _clean_search_query('AC/DC') == 'AC/DC'
    assert _clean_search_query('Sigur Rós') == 'Sigur Rós'


def test_whitespace_collapses():
    assert _clean_search_query('  spaced   out  ') == 'spaced out'


def test_the_query_is_capped_at_what_tidal_accepts():
    assert len(_clean_search_query('x' * 1000)) == 256


@pytest.mark.parametrize('value', [None, '', '   '])
def test_an_empty_query_cleans_to_empty_rather_than_raising(value):
    assert _clean_search_query(value) == ''


# ── the shared request ──

def test_the_query_rides_filter_query_not_the_path():
    """#1290: /searchResults/{query} answers 400 INVALID_RESOURCE_ID now."""
    calls = []
    client = _client(_Response(payload={'ok': True}), calls)

    assert client._search_results('Crazy Lixx', 'artists', 'search_artist') == {'ok': True}
    assert calls[0]['url'] == 'https://openapi.tidal.com/v2/searchResults'
    assert calls[0]['params'] == {
        'filter[query]': 'Crazy Lixx', 'countryCode': 'US', 'include': 'artists',
    }


def test_a_slash_in_a_name_stays_in_the_query():
    calls = []
    _client(_Response(payload={}), calls)._search_results('AC/DC', 'artists', 'search_artist')
    assert calls[0]['params']['filter[query]'] == 'AC/DC'
    assert calls[0]['url'].endswith('/searchResults')


def test_no_limit_param_is_sent():
    """the collection endpoint has no limit; an unknown param is a 400 risk."""
    calls = []
    client = _client(_Response(payload={}), calls)
    client.search_tracks('q', limit=3)
    assert 'limit' not in calls[0]['params']


def test_an_empty_query_never_hits_the_network():
    calls = []
    assert _client(_Response(), calls)._search_results('   ', 'artists', 'x') is None
    assert calls == []


def test_a_429_still_raises_for_the_rate_limit_decorator():
    client = _client(_Response(status_code=429), [])
    with pytest.raises(Exception, match='429'):
        client._search_results('q', 'artists', 'search_artist')


def test_a_failure_logs_the_body_tidal_sent_back(monkeypatch):
    """The whole point: "failed: 400" alone could not be acted on."""
    messages = _warnings(monkeypatch)
    client = _client(
        _Response(status_code=400, text='{"errors":[{"code":"INVALID_RESOURCE_ID"}]}'), []
    )

    assert client._search_results('q', 'artists', 'search_artist') is None

    logged = ' '.join(messages)
    assert '400' in logged
    assert 'INVALID_RESOURCE_ID' in logged
    assert 'search_artist' in logged


def test_a_huge_error_body_is_truncated(monkeypatch):
    messages = _warnings(monkeypatch)
    _client(_Response(status_code=400, text='x' * 5000), [])._search_results(
        'q', 'artists', 'search_artist'
    )
    assert len(messages[0]) < 500


# ── ranking ──

def _ranked_payload():
    """the collection shape: ranked ids in data[0], resources in included."""
    return {
        'data': [{
            'id': 'q', 'type': 'searchResults',
            'relationships': {'tracks': {'data': [
                {'id': '3', 'type': 'tracks'}, {'id': '1', 'type': 'tracks'},
            ]}},
        }],
        'included': [
            {'type': 'tracks', 'id': '1', 'attributes': {'title': 'second'}},
            {'type': 'artists', 'id': '9', 'attributes': {'name': 'someone'}},
            {'type': 'tracks', 'id': '3', 'attributes': {'title': 'first'}},
        ],
    }


def test_included_follows_the_search_ranking():
    """json:api promises no order for included; the ranking lives in data."""
    data = _client(_Response(payload=_ranked_payload()), [])._search_results(
        'q', 'tracks', 'search_tracks'
    )
    assert [r['id'] for r in data['included'] if r['type'] == 'tracks'] == ['3', '1']


def test_search_tracks_limit_keeps_the_top_hits(monkeypatch):
    client = _client(_Response(payload=_ranked_payload()), [])
    monkeypatch.setattr(client, '_parse_track_data', lambda item: item['id'], raising=False)

    assert client.search_tracks('q', limit=1) == ['3']


def test_a_payload_without_a_ranking_is_left_alone():
    payload = {'included': [{'type': 'artists', 'id': '2'}, {'type': 'artists', 'id': '1'}]}
    data = _client(_Response(payload=payload), [])._search_results('q', 'artists', 'x')
    assert [r['id'] for r in data['included']] == ['2', '1']


# ── the four callers all go through it ──

def test_search_artist_asks_for_artists_and_picks_the_best_name():
    calls = []
    payload = {
        'included': [
            {'type': 'artists', 'id': '1', 'attributes': {'name': 'AC/DC Tribute'}},
            {'type': 'artists', 'id': '2', 'attributes': {'name': 'AC DC'}},
        ]
    }
    client = _client(_Response(payload=payload), calls)

    result = client.search_artist('AC DC')
    assert calls[0]['params']['include'] == 'artists'
    assert calls[0]['params']['filter[query]'] == 'AC DC'
    assert result['id'] == '2'


def test_search_artist_returns_none_on_a_400_instead_of_raising():
    client = _client(_Response(status_code=400, text='nope'), [])
    assert client.search_artist('Anyone') is None


def _answers(*responses):
    """a client whose requests are answered in this order, and what it asked"""
    calls, left = [], list(responses)
    client = _client(None, calls)
    client.session = types.SimpleNamespace(get=lambda url, params=None, headers=None, timeout=None: (
        calls.append((url.rsplit('/v2/', 1)[-1], params)), left.pop(0))[1])
    return client, calls


def _row(kind, row_id, title, *artists):
    return {'type': kind, 'id': row_id, 'attributes': {'title': title, 'isrc': f'ISRC{row_id}'},
            'relationships': {'artists': {'data': [{'type': 'artists', 'id': one} for one in artists]}}}


_NAMES = [{'type': 'artists', 'id': '10', 'attributes': {'name': 'Binary Finary'}},
          {'type': 'artists', 'id': '20', 'attributes': {'name': 'iamalex'}}]


@pytest.mark.parametrize('find, kind', [('find_albums', 'albums'), ('find_tracks', 'tracks')])
def test_a_search_brings_its_hits_whole_and_with_their_artists(find, kind):
    """a search links to the artists and never names them (#2974): the second
    request does, for all its hits at once and in the search's order"""
    client, calls = _answers(
        _Response(payload={'data': [{'relationships': {kind: {'data': [{'id': '2'}, {'id': '1'}]}}}],
                           'included': [{'type': kind, 'id': '1'}, {'type': kind, 'id': '2'}]}),
        _Response(payload={'data': [_row(kind, '1', '1998', '10'), {'type': kind}, _row(kind, '2', '1998', '20', '10')],
                           'included': _NAMES}))

    found = getattr(client, find)('iamalex', '1998')

    assert calls[0][1]['include'] == kind and calls[0][1]['filter[query]'] == 'iamalex 1998'
    assert calls[1] == (kind, {'countryCode': 'US', 'include': 'artists', 'filter[id]': '2,1'})
    assert [(one['id'], [artist['name'] for artist in one['artists']]) for one in found] == [
        ('2', ['iamalex', 'Binary Finary']), ('1', ['Binary Finary'])]
    assert found[0]['artist'] == {'id': '20', 'name': 'iamalex'} and found[0]['isrc'] == 'ISRC2'


def test_nothing_found_is_one_request():
    client, calls = _answers(_Response(payload={'included': []}))
    assert client.find_tracks('iamalex', '1998') == [] and len(calls) == 1


@pytest.mark.parametrize('responses', [
    [_Response(status_code=400, text='nope')],
    [_Response(payload={'included': [{'type': 'tracks', 'id': '1'}]}), _Response(status_code=500, text='down')],
])
def test_no_answer_is_no_empty_result(responses):
    """"nothing found" is remembered for a month, a failure isn't"""
    client, _calls = _answers(*responses)
    with pytest.raises(requests.RequestException):
        client.find_tracks('iamalex', '1998')


def test_the_song_behind_an_isrc():
    client, calls = _answers(_Response(payload={'data': [_row('tracks', '7', '1998', '20')], 'included': _NAMES}))
    assert [one['artist']['name'] for one in client.tracks_by_isrc('GBAAA9800001')] == ['iamalex']
    assert calls == [('tracks', {'countryCode': 'US', 'include': 'artists', 'filter[isrc]': 'GBAAA9800001'})]


def test_an_isrc_tidal_refuses_from_the_start_is_not_asked_again():
    client, calls = _answers(_Response(status_code=400, text='unknown filter'))
    assert client.tracks_by_isrc('GBAAA9800001') == [] and client.tracks_by_isrc('GBAAA9800002') == []
    assert len(calls) == 1


def test_one_odd_isrc_does_not_end_the_look_ups():
    song = {'data': [_row('tracks', '7', '1998', '20')], 'included': _NAMES}
    client, calls = _answers(_Response(payload=song), _Response(status_code=400, text='bad value'),
                             _Response(payload=song))
    assert [len(client.tracks_by_isrc(code)) for code in ('A', 'B', 'C')] == [1, 0, 1] and len(calls) == 3


@pytest.mark.parametrize('get, kind', [('get_album', 'albums'), ('get_track', 'tracks')])
def test_one_by_its_id_names_its_artists(get, kind):
    client, calls = _answers(_Response(payload={'data': _row(kind, '1', '1998', '20'), 'included': _NAMES}))
    assert getattr(client, get)('1')['artists'] == [{'id': '20', 'name': 'iamalex'}]
    assert calls == [(f'{kind}/1', {'countryCode': 'US', 'include': 'artists'})]


def test_one_by_its_id_comes_without_names_rather_than_not_at_all():
    client, calls = _answers(_Response(status_code=400, text='unknown include'),
                             _Response(payload={'data': _row('albums', '1', '1998', '20')}))
    album = client.get_album('1')
    assert album['title'] == '1998' and 'artists' not in album
    assert calls[1] == ('albums/1', {'countryCode': 'US'})
