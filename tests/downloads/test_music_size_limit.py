from types import SimpleNamespace

import pytest

from core.downloads import size_limit


@pytest.mark.parametrize('size,duration,cap,exceeds', [
    (35_000_000, 210_000, 10, False),
    (35_000_001, 210_000, 10, True),
    (60_000_000, 360_000, 10, False),
    (180_000_000, 180_000, 10, True),
    (35_000_000, 210_000, 0, False),
    (35_000_000, 210_000, -1, False),
    (0, 210_000, 10, False),
    (35_000_000, None, 10, False),
    (35_000_000, 'bad', 10, False),
    (35_000_000, 210_000, float('nan'), False),
    (35_000_000, 210_000, float('inf'), False),
    (875_001, 210_000, 0.25, True),
])
def test_size_density_boundary(size, duration, cap, exceeds):
    assert size_limit.exceeds_size_limit(size, duration, cap) is exceeds


def test_advertised_duration_wins_and_unknown_duration_uses_track(monkeypatch):
    monkeypatch.setattr(size_limit, 'configured_limit', lambda: 10)
    extended = SimpleNamespace(size=60_000_000, duration=360_000)
    missing = SimpleNamespace(size=35_000_001, duration=None)
    fits = SimpleNamespace(size=35_000_000, duration=None)
    assert size_limit.filter_music_candidates([extended, missing, fits], expected_duration_ms=210_000) == [extended, fits]


def test_unknown_metadata_and_bundle_sizes_are_not_compared_to_track_length(monkeypatch):
    monkeypatch.setattr(size_limit, 'configured_limit', lambda: 10)
    rows = [SimpleNamespace(size=0, duration=210_000),
            SimpleNamespace(size=900_000_000, duration=None),
            SimpleNamespace(username='torrent', size=900_000_000, duration=None)]
    assert size_limit.filter_music_candidates(rows) == rows
    assert size_limit.filter_music_candidates(rows[-1:], expected_duration_ms=210_000) == rows[-1:]


def test_disabled_preserves_candidates(monkeypatch):
    monkeypatch.setattr(size_limit, 'configured_limit', lambda: 0)
    rows = [SimpleNamespace(size=900_000_000, duration=60_000)]
    assert size_limit.filter_music_candidates(rows) is rows


# a soulseek file claiming lossless must be big enough to be lossless audio

def _peer(quality, size, duration_ms, username='peer'):
    return SimpleNamespace(username=username, filename=f'a/01 - song.{quality}',
                           quality=quality, size=size, duration=duration_ms)


@pytest.mark.parametrize('quality,size,duration,dropped', [
    ('flac', 30_000_000, 240_000, False),   # 1000 kbit/s: a normal flac
    ('flac', 4_000_000, 240_000, False),    # 133 kbit/s: quiet mono, still kept
    ('flac', 3_000_000, 240_000, True),     # 100 kbit/s: not real lossless
    ('flac', 600_000, 240_000, True),       # a stub
    ('ALAC', 3_000_000, 240_000, True),
    ('mp3', 3_000_000, 240_000, False),     # lossy: no floor here
    ('flac', 3_000_000, None, False),       # no length: no opinion
    ('flac', 0, 240_000, False),            # no size: no opinion
])
def test_lossless_floor(monkeypatch, quality, size, duration, dropped):
    monkeypatch.setattr(size_limit, 'configured_limit', lambda: 0)  # no cap set
    row = _peer(quality, size, duration)
    assert (size_limit.filter_music_candidates([row]) == []) is dropped


def test_the_floor_uses_the_songs_length_when_the_listing_has_none(monkeypatch):
    monkeypatch.setattr(size_limit, 'configured_limit', lambda: 0)
    row = _peer('flac', 3_000_000, None)
    assert size_limit.filter_music_candidates([row], expected_duration_ms=240_000) == []
    # the listing's own length wins: a 20s flac at 1.2 mbit/s is fine
    short = _peer('flac', 3_000_000, 20_000)
    assert size_limit.filter_music_candidates([short], expected_duration_ms=240_000) == [short]


@pytest.mark.parametrize('username', ['tidal', 'qobuz', 'deezer_dl', 'youtube', 'torrent', 'usenet', 'lidarr', ''])
def test_only_soulseek_peers_get_the_floor(monkeypatch, username):
    # streaming sizes are estimates, release sizes cover an album
    monkeypatch.setattr(size_limit, 'configured_limit', lambda: 0)
    row = _peer('flac', 1_000_000, 240_000, username=username)
    assert size_limit.filter_music_candidates([row]) == [row]


def test_the_reason_says_which(monkeypatch):
    assert size_limit.size_reject_reason(_peer('flac', 1_000_000, 240_000)) == 'too_small'
    assert size_limit.size_reject_reason(_peer('flac', 100_000_000, 240_000), cap=10) == 'too_large'
    assert size_limit.size_reject_reason(_peer('flac', 30_000_000, 240_000), cap=10) is None


def test_a_real_silence_track_is_never_too_small(monkeypatch):
    # a hidden-track gap ("[silence]") compresses to almost nothing
    monkeypatch.setattr(size_limit, 'configured_limit', lambda: 0)
    gap = SimpleNamespace(username='peer', filename='Album/07 - [silence].flac',
                          quality='flac', size=200_000, duration=240_000)
    assert size_limit.filter_music_candidates([gap]) == [gap]
    # "silence" inside another word isn't the silence track
    other = SimpleNamespace(username='peer', filename='Album/07 - Silenced.flac',
                            quality='flac', size=200_000, duration=240_000)
    assert size_limit.filter_music_candidates([other]) == []
