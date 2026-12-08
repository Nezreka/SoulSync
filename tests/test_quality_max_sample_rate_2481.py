"""#2481: an optional highest sample rate per quality target.

the list works top down, so one copy converted up to 24/192 matched the top
target and every true 24/48 and 16/44.1 copy was dropped untried. a target
can say 'up to 48 kHz' now. without one nothing changes."""
from types import SimpleNamespace as C

from core.quality.model import (
    DEFAULT_RANKED_TARGETS,
    AudioQuality,
    QualityTarget,
    filter_and_rank,
    satisfies_a_target_on_stated_facts,
)

A = C(name='A 24/48', audio_quality=AudioQuality('flac', 1600, 48000, 24))
B = C(name='B 16/44.1', audio_quality=AudioQuality('flac', 900, 44100, 16))
UP = C(name='C 24/192 upconverted', audio_quality=AudioQuality('flac', 5000, 192000, 24))
CAPPED = [QualityTarget(label='FLAC 24-bit up to 48kHz', format='flac', bit_depth=24, max_sample_rate=48000),
          QualityTarget(label='FLAC', format='flac')]


def _names(kept):
    return [c.name for c in kept]


def test_without_a_cap_nothing_changes():
    kept = filter_and_rank([A, B, UP], DEFAULT_RANKED_TARGETS, fallback_enabled=False)
    assert _names(kept) == ['C 24/192 upconverted']


def test_a_capped_top_target_lets_the_true_copy_win():
    kept = filter_and_rank([A, B, UP], CAPPED, fallback_enabled=False)
    assert _names(kept) == ['A 24/48']


def test_an_uncapped_target_lower_down_still_takes_a_hires_copy_as_a_last_resort():
    kept = filter_and_rank([UP], CAPPED, fallback_enabled=False)
    assert _names(kept) == ['C 24/192 upconverted']


def test_no_stated_rate_is_judged_by_the_uncompressed_bitrate():
    cap = CAPPED[0]
    # 24-bit/48 kHz stereo uncompressed is 2304 kbps: a flac above it can't be within
    assert not AudioQuality('flac', 5000, None, 24).matches_target(cap)
    assert AudioQuality('flac', 1800, None, 24).matches_target(cap)
    # nothing to go by: not held against it
    assert satisfies_a_target_on_stated_facts(AudioQuality('flac', None, None, None), [cap])
    assert not satisfies_a_target_on_stated_facts(AudioQuality('flac', None, 96000, 24), [cap])


def test_the_bitrate_ceiling_never_uses_a_minimum_bit_depth():
    """a target's bit_depth is a minimum: '16-bit, up to 48 kHz' must not cap
    a 24/48 flac at the 16-bit uncompressed rate (1536 kbps)"""
    cap16 = QualityTarget(format='flac', bit_depth=16, max_sample_rate=48000)
    assert AudioQuality('flac', 2000, None, None).matches_target(cap16)    # 24-bit ceiling: 2304
    assert AudioQuality('flac', 2000, None, 24).matches_target(cap16)
    assert not AudioQuality('flac', 2000, None, 16).matches_target(cap16)  # a stated 16-bit file


def test_the_cap_survives_a_save_and_load():
    t = QualityTarget.from_dict({'format': 'flac', 'bit_depth': 24, 'max_sample_rate': 48000, 'bogus': 1})
    assert t.max_sample_rate == 48000
    assert t.to_dict()['max_sample_rate'] == 48000
