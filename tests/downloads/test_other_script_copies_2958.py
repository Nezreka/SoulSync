"""#2958, the whole way from a search's results to what gets downloaded.

a japanese song with a cast of singers, filed by peers under its series or in
latin letters. the matcher took those copies, and the check after the quality
filter then turned them away for not naming the artist."""

from __future__ import annotations

import pytest

from core.downloads import validation
from core.downloads.validation import evaluate_candidates
from core.matching_engine import MusicMatchingEngine
from tests.downloads.test_artist_alias_paths_2105 import _row, _Track

CAST = ('オグリキャップ (CV. 高柳知葉)', 'エルコンドルパサー (CV. 髙橋ミナミ)', 'シーザリオ (CV. 佐藤榛夏)')
SONG = _Track('Legend-Changer', CAST, duration_ms=241_600, album='Legend-Changer')
SERIES = [
    r"Music\Uma Musume\Legend-Changer\1-01 Legend-Changer.flac",
    r"music\Oguri Cap (CV - Tomoyo Takayanagi)\Singles\Legend-Changer\01 Legend-Changer.flac",
    r"Music\Umamusume Pretty Derby\[2018-2025] OTHER\[2025.02.25] Legend-Changer\01. Legend-Changer.flac",
    r"Music\Various Artists\Legend-Changer\01 Legend-Changer.flac",
]


class _Slsk:
    """a profile that takes up to 48 kHz"""

    def filter_results_by_quality_preference(self, rows, profile_id=None):
        return [r for r in rows if (r.sample_rate or 0) <= 48_000]


@pytest.fixture
def aliases(monkeypatch):
    known = {}
    monkeypatch.setattr(validation, 'matching_engine', MusicMatchingEngine())
    monkeypatch.setattr(validation, 'download_orchestrator',
                        type('O', (), {'client': lambda self, name: _Slsk() if name == 'soulseek' else None})())
    monkeypatch.setattr(validation, '_artist_aliases', lambda name: known.get(name, []))
    real = validation.config_manager.get
    monkeypatch.setattr(validation.config_manager, 'get',
                        lambda key, default=None: 0 if key == 'soulseek.max_peer_queue' else real(key, default))
    return known


def _file(path, duration=241_600, **over):
    return _row(path, duration=duration, **over)


def _decided(rows, track):
    return {r.filename: d for r, d in evaluate_candidates(rows, track, 'q')}


@pytest.mark.parametrize('path', SERIES)
def test_a_copy_filed_under_the_series_is_downloaded(aliases, path):
    assert _decided([_file(path)], SONG)[path].accepted


def test_the_cut_without_singers_and_other_songs_are_not(aliases):
    wrong = [
        r"Music\Uma Musume\Legend-Changer\03 Legend-Changer (Off Vocal).flac",
        r"Music\Uma Musume\Legend-Changer\02 Next Frontier.flac",
        r"Music\Uma Musume\Best Songs\01 Legend-Changer.flac",
    ]
    got = _decided([_file(p) for p in [SERIES[0], *wrong]], SONG)
    assert [p for p, d in got.items() if d.accepted] == [SERIES[0]]


NAMED = "音楽\\WINNING LIVE 17\\03 久保早瑠菜 & 千葉梓 - 日本総大将.flac"
UNNAMED = "音楽\\ウマ娘 プリティーダービー\\WINNING LIVE 17\\03 日本総大将.flac"
GENERAL = _Track('日本総大将', ('久保早瑠菜', '千葉梓'), duration_ms=250_000, album='WINNING LIVE 17')


def test_a_copy_that_names_the_singers_goes_first(aliases):
    got = _decided([_file(UNNAMED, 250_000), _file(NAMED, 250_000)], GENERAL)
    assert got[NAMED].accepted
    assert not got[UNNAMED].accepted and got[UNNAMED].detail == 'another copy names the artist'


def test_the_albums_folder_is_next_when_their_quality_isnt_wanted(aliases):
    """the reporter's download failed: the copies naming the singers were all 24/96"""
    hires = _file(NAMED, 250_000, bit_depth=24, sample_rate=96_000)
    got = _decided([_file(UNNAMED, 250_000), hires], GENERAL)
    assert got[UNNAMED].accepted
    assert not got[NAMED].accepted and got[NAMED].code != 'artist_mismatch'


def test_an_alias_that_names_nobody_here_changes_nothing(aliases):
    aliases[CAST[0]] = ['Someone Else', 'Uma Musume Project']
    row = _file(SERIES[0])
    assert _decided([row], SONG)[SERIES[0]].accepted
    assert row.artist_unreadable and row.confidence > 0.58


def test_an_alias_that_names_him_is_worth_more(aliases):
    row = _file(SERIES[1])
    _decided([row], SONG)
    without = row.confidence
    aliases[CAST[0]] = ['Oguri Cap']
    assert _decided([row], SONG)[SERIES[1]].accepted
    assert not row.artist_unreadable and row.confidence > without


def test_a_latin_artist_still_has_to_be_named(aliases):
    path = r"music\Various Artists\Hexagons\01 Hexagons.flac"
    assert not _decided([_file(path)], _Track('Hexagons', ('Muse',), 241_600, 'Hexagons'))[path].accepted
