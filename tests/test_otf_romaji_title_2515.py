"""Regression tests for alternate-script titles on artist's own channel in OTF search (#2515)."""

from core.subsonic.on_the_fly import _best_candidate

ENTRIES = [
    {"duration": 326, "channel": "ORANGE RANGE", "title": 'ORANGE RANGE"*ASTERISK "MV'},
    {"duration": 256, "channel": "ORANGE RANGE", "title": "*Asterisk"},
    {
        "duration": 91,
        "channel": "『BLEACH』アニメ公式チャンネル and ORANGE RANGE",
        "title": "【期間限定】TVアニメ『BLEACH』OP映像｜「＊〜アスタリスク〜」ORANGE RANGE",
    },
    {"duration": 96, "channel": "vizmedia", "title": "OPENING 1 | BLEACH | Asterisk by ORANGE RANGE | VIZ"},
    {"duration": 306, "channel": "ORANGE RANGE", "title": "ORANGE RANGE - ＊〜アスタリスク〜"},
]


def test_romaji_title_upload_on_artist_channel_is_picked():
    best = _best_candidate(ENTRIES, "＊〜アスタリスク〜", "ORANGE RANGE", 255906)
    assert best is not None
    assert best["title"] == "*Asterisk"
    assert best["duration"] == 256


def test_romaji_title_fallback_rejects_odd_takes():
    odd = [
        {"duration": 256, "channel": "ORANGE RANGE", "title": "*Asterisk (sped up)"},
        {"duration": 256, "channel": "ORANGE RANGE", "title": "*Asterisk Live"},
    ]
    assert _best_candidate(odd, "＊〜アスタリスク〜", "ORANGE RANGE", 255906) is None
