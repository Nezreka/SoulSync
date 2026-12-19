"""How a game looks and starts: stream quality (its bitrate follows), enhanced
3D graphics and the console's start-up intro."""

from __future__ import annotations

from core.games.service import GamesLibrary


def _lib(tmp_path):
    return GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")


def test_the_defaults_are_1080p_enhanced_with_the_intro(tmp_path):
    s = _lib(tmp_path).settings
    assert (s.stream_resolution, s.stream_bitrate_kbps) == (1080, 15000)
    assert s.enhanced_graphics is True and s.console_intro is True
    play = s.play_settings()
    assert play["stream_resolution"] == 1080 and play["console_intro"] is True


def test_high_quality_is_opt_in_and_reversible(tmp_path):
    s = _lib(tmp_path).settings
    assert not s.play_settings()["high_quality_stream"]
    for height, kbps in [(720, 16000), (1080, 35000), (1440, 55000)]:
        s.update({"stream_resolution": height, "high_quality_stream": True})
        assert s.stream_bitrate_kbps == kbps
    s.update({"high_quality_stream": False})
    assert s.stream_bitrate_kbps == 25000


def test_each_quality_has_its_bitrate(tmp_path):
    s = _lib(tmp_path).settings
    s.update({"stream_resolution": 720})
    assert (s.stream_resolution, s.stream_bitrate_kbps) == (720, 8000)
    s.update({"stream_resolution": "1440"})
    assert (s.stream_resolution, s.stream_bitrate_kbps) == (1440, 25000)


def test_a_quality_that_isnt_offered_falls_back_to_1080(tmp_path):
    s = _lib(tmp_path).settings
    s.update({"stream_resolution": 4320})
    assert s.stream_resolution == 1080
    s.update({"stream_resolution": "big"})
    assert s.stream_resolution == 1080


def test_the_switches_turn_off(tmp_path):
    s = _lib(tmp_path).settings
    s.update({"enhanced_graphics": False, "console_intro": "off"})
    assert s.enhanced_graphics is False and s.console_intro is False
    s.update({"console_intro": True})
    assert s.console_intro is True
