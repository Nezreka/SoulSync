"""Japanese songs on Soulseek (#2958): the artist's name is in one script and the
peers' folders in another, and search text that can't match anything."""

from types import SimpleNamespace

import pytest

from core.matching_engine import MusicMatchingEngine

CAST = ['オグリキャップ (CV. 高柳知葉)', 'エルコンドルパサー (CV. 髙橋ミナミ)', 'シーザリオ (CV. 佐藤榛夏)']


def _wanted(name='Legend-Changer', artists=CAST, album='Legend-Changer', duration_ms=241_600):
    return SimpleNamespace(id='t', name=name, artists=list(artists), album=album, duration_ms=duration_ms,
                           track_number=1, disc_number=1, popularity=0, isrc=None)


def _file(filename, duration=241_600):
    return SimpleNamespace(filename=filename, size=30_000_000, bitrate=900, duration=duration,
                           username='peer', quality='flac', title_score=0.0)


def _score(wanted, file):
    return MusicMatchingEngine().calculate_slskd_match_confidence_enhanced(wanted, file)[0]


@pytest.mark.parametrize('path', [
    r"Music\Uma Musume\Legend-Changer\1-01 Legend-Changer.flac",
    r"music\Oguri Cap (CV - Tomoyo Takayanagi)\Singles\Legend-Changer\01 Legend-Changer.flac",
    r"Music\Umamusume Pretty Derby\[2018-2025] OTHER\[2025.02.25] Legend-Changer\01. Legend-Changer.flac",
    r"Music\Various Artists\Legend-Changer\01 Legend-Changer.flac",
    r"Music\Various Artists - [2025] [LZC-3029] - Legend-Changer\01 Legend-Changer.flac",
])
def test_a_song_filed_under_its_series_is_accepted(path):
    assert _score(_wanted(), _file(path)) > 0.63


def test_a_copy_that_names_the_artist_still_wins():
    named = _score(_wanted(), _file("Music\\オグリキャップ (CV. 高柳知葉)\\Legend-Changer\\01 Legend-Changer.flac"))
    unnamed = _score(_wanted(), _file(r"Music\Uma Musume\Legend-Changer\01 Legend-Changer.flac"))
    assert named > unnamed


def test_japanese_folders_without_the_singers_names():
    wanted = _wanted('日本総大将', ['久保早瑠菜', '千葉梓'], 'WINNING LIVE 17', 250_000)
    path = "音楽\\ウマ娘 プリティーダービー\\WINNING LIVE 17\\03 日本総大将.flac"
    assert _score(wanted, _file(path, 250_000)) > 0.63


@pytest.mark.parametrize('path, duration', [
    # no folder says it is this album
    (r"Music\Uma Musume\Best Songs\01 Legend-Changer.flac", 241_600),
    (r"Music\Various Artists\Best Songs\01 Legend-Changer.flac", 241_600),
    # another song of the album
    (r"Music\Uma Musume\Legend-Changer\02 Next Frontier.flac", 241_600),
    # another length
    (r"Music\Uma Musume\Legend-Changer\01 Legend-Changer.flac", 252_000),
    # the cut without the singers
    (r"Music\Uma Musume\Legend-Changer\03 Legend-Changer (Off Vocal).flac", 241_600),
    (r"Music\Uma Musume\Legend-Changer\03 Legend-Changer (Inst.).flac", 241_600),
    ("Music\\Uma Musume\\Legend-Changer\\03 Legend-Changer (オフボーカル).flac", 241_600),
])
def test_what_stays_refused(path, duration):
    assert _score(_wanted(), _file(path, duration)) <= 0.63


def test_a_cover_single_of_the_same_name_stays_refused():
    wanted = _wanted('残酷な天使のテーゼ', ['高橋洋子'], '残酷な天使のテーゼ')
    path = "音楽\\別の歌手\\残酷な天使のテーゼ\\01 残酷な天使のテーゼ.flac"
    assert _score(wanted, _file(path)) <= 0.63


def test_a_latin_artist_is_still_asked_for():
    wanted = _wanted('Hexagons', ['Muse'], 'Hexagons')
    assert _score(wanted, _file(r"music\lizzylou06\Hexagons\01 Hexagons.flac")) == 0.0
    assert _score(wanted, _file(r"music\Various Artists\Hexagons\01 Hexagons.flac")) == 0.0


def test_an_off_vocal_cut_is_taken_when_asked_for():
    wanted = _wanted('Legend-Changer (Off Vocal)')
    path = "Music\\オグリキャップ (CV. 高柳知葉)\\Legend-Changer\\03 Legend-Changer (Off Vocal).flac"
    assert _score(wanted, _file(path)) > 0.63


def _queries(name, artists, album):
    return MusicMatchingEngine().generate_download_queries(_wanted(name, artists, album))


def test_a_letter_like_sign_is_kept_in_a_search():
    queries = _queries('M@GICAL☆CURE! LOVE ♥ SHOT! (feat. Hatsune Miku)', ['SAWTOWNE'], 'M@GICAL CURE! LOVE SHOT!')
    assert queries and all('mgical' not in q.lower() for q in queries)
    assert any(q.lower().startswith('sawtowne m@gical') for q in queries)
    assert any('a*wy' in q for q in _queries('A*wy', ['Someone'], 'Album'))


def test_a_sign_beside_a_word_is_not_a_wildcard():
    assert all('*' not in q and '@' not in q for q in _queries('*Star* @ Home', ['Someone'], 'Album'))


def test_a_singles_guest_is_left_out_of_its_album():
    queries = _queries("I'll See You Again (feat. Chi Chi)", ['S3RL'], "I'll See You Again (feat. Chi Chi)")
    assert queries and all('featured' not in q for q in queries)


def test_a_song_with_kana_is_never_searched_in_chinese():
    queries = _queries('ひまわりの約束', ['千葉 梓'], 'ひまわり')
    assert any('千葉' in q for q in queries)
    assert all('千叶' not in q for q in queries)


def test_a_song_with_kana_is_still_searched_by_its_title_alone():
    """it had come along with the chinese variant and went with it. it was the
    only one of five queries that found this song (#2971)"""
    from core.downloads.search_queries import automatic_search_queries
    album = '『ウマ娘 プリティーダービー』WINNING LIVE 17'
    song = _wanted('日本総大将', ['千葉 梓', '久保早瑠菜'], album)
    queries = automatic_search_queries(MusicMatchingEngine(), song)
    assert queries[:2] == ['千葉 梓 日本総大将', '日本総大将']
    assert all('千叶' not in q for q in queries)
    # as it is written, not half in chinese
    assert 'ひまわりの約束' in _queries('ひまわりの約束', ['千葉 梓'], 'ひまわり')
    # and no more than before: a short title nothing changes in stays with its artist
    assert '青空' not in _queries('青空', ['みかん'], '青空')


def test_a_chinese_song_still_is():
    assert any('爱' in q for q in _queries('愛你', ['張學友'], '愛你'))


def test_comparing_is_unchanged():
    engine = MusicMatchingEngine()
    assert engine.normalize_string('M@GICAL') == 'mgical'
    assert engine.normalize_string('千葉') == '千叶'
