"""a download's own ReplayGain is kept across tagging; a broken value ('NaN
dB' as an album gain) isn't (#2759): SoulSync reads it as no value
(core/loudness.py), every other player reads it from the file."""

import pytest

from tests.metadata.test_post_processing_hardening import (
    CORE,
    FORMATS,
    SYMBOLS,
    _audio,
    _enhance,
    _open,
    _replaygain,
)


def _write(audio, values):
    for key, text in values.items():
        if isinstance(audio.tags, SYMBOLS.ID3):
            audio.tags.add(SYMBOLS.TXXX(encoding=3, desc=key, text=[text]))
        elif isinstance(audio, SYMBOLS.MP4):
            audio["----:com.apple.iTunes:" + key] = [SYMBOLS.MP4FreeForm(text.encode())]
        else:
            audio[key] = [text]
    audio.save()


@pytest.mark.parametrize("ext", FORMATS)
def test_a_broken_kept_gain_is_dropped_and_good_ones_stay(tmp_path, ext):
    path = _audio(tmp_path, ext)
    _write(_open(path), {"replaygain_track_gain": "+0.10 dB", "replaygain_track_peak": "0.98",
                         "replaygain_album_gain": "NaN dB", "replaygain_album_peak": "inf"})
    ok, _ = _enhance(path, dict(CORE))
    kept = _replaygain(_open(path))
    assert ok
    assert kept.get("REPLAYGAIN_TRACK_GAIN") == "+0.10 dB" and kept.get("REPLAYGAIN_TRACK_PEAK") == "0.98"
    assert "REPLAYGAIN_ALBUM_GAIN" not in kept and "REPLAYGAIN_ALBUM_PEAK" not in kept
