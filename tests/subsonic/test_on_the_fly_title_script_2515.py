"""#2515: an unowned song whose title is in another script ("＊〜アスタリスク〜")
starts from the artist's own upload titled in romaji or english ("*Asterisk"),
pinned down by the channel and a length within 2 s. latin titles never take
this path, odd takes are still refused, and two different uploads that both
fit is too close to call."""
from core.subsonic.on_the_fly import _best_candidate

ENTRIES = [
    {"duration": 326, "channel": "ORANGE RANGE", "title": 'ORANGE RANGE"*ASTERISK "MV'},
    {"duration": 256, "channel": "ORANGE RANGE", "title": "*Asterisk"},
    {"duration": 91, "channel": "『BLEACH』アニメ公式チャンネル and ORANGE RANGE",
     "title": "【期間限定】TVアニメ『BLEACH』OP映像｜「＊〜アスタリスク〜」ORANGE RANGE"},
    {"duration": 96, "channel": "vizmedia", "title": "OPENING 1 | BLEACH | Asterisk by ORANGE RANGE | VIZ"},
    {"duration": 306, "channel": "ORANGE RANGE", "title": "ORANGE RANGE - ＊〜アスタリスク〜"},
]


def test_the_artists_romaji_upload_is_picked():
    best = _best_candidate(ENTRIES, "＊〜アスタリスク〜", "ORANGE RANGE", 255906)
    assert best is not None and best["title"] == "*Asterisk"


def test_odd_takes_are_still_refused():
    entries = [{"duration": 256, "channel": "ORANGE RANGE", "title": "*Asterisk (sped up)"},
               {"duration": 255, "channel": "ORANGE RANGE", "title": "*Asterisk Live"}]
    assert _best_candidate(entries, "＊〜アスタリスク〜", "ORANGE RANGE", 255906) is None


def test_a_fan_channel_is_not_the_artist():
    entries = [{"duration": 256, "channel": "anime songs daily", "title": "Asterisk"}]
    assert _best_candidate(entries, "＊〜アスタリスク〜", "ORANGE RANGE", 255906) is None


def test_a_latin_title_never_takes_this_path():
    # another song of the artist with the same length must not stand in
    entries = [{"duration": 200, "channel": "Some Band", "title": "A Different Song"}]
    assert _best_candidate(entries, "The Song", "Some Band", 200000) is None


def test_two_different_uploads_that_both_fit_are_too_close_to_call():
    entries = [{"duration": 256, "channel": "ORANGE RANGE", "title": "*Asterisk"},
               {"duration": 256.5, "channel": "ORANGE RANGE", "title": "Hana"}]
    assert _best_candidate(entries, "＊〜アスタリスク〜", "ORANGE RANGE", 255906) is None


def test_another_song_titled_in_the_same_script_is_not_ours():
    entries = [{"duration": 256, "channel": "ORANGE RANGE", "title": "花"}]
    assert _best_candidate(entries, "＊〜アスタリスク〜", "ORANGE RANGE", 255906) is None


def test_a_short_name_never_matches_inside_another_word():
    # "AI" is not Aimer's channel, and "Aimer" isn't AI's
    entries = [{"duration": 200, "channel": "Aimer", "title": "Story"}]
    assert _best_candidate(entries, "ストーリー", "AI", 200000) is None


def test_the_topic_channel_counts_as_the_artist():
    entries = [{"duration": 256, "channel": "ORANGE RANGE - Topic", "title": "Asterisk"}]
    assert _best_candidate(entries, "＊〜アスタリスク〜", "ORANGE RANGE", 255906)["title"] == "Asterisk"


def test_two_titles_never_pick_even_a_second_apart():
    entries = [{"duration": 254.5, "channel": "ORANGE RANGE", "title": "*Asterisk"},
               {"duration": 257.5, "channel": "ORANGE RANGE", "title": "Hana"}]
    assert _best_candidate(entries, "＊〜アスタリスク〜", "ORANGE RANGE", 255906) is None


def test_the_original_title_still_wins_when_it_fits():
    entries = [{"duration": 256, "channel": "ORANGE RANGE", "title": "*Asterisk"},
               {"duration": 257, "channel": "ORANGE RANGE - Topic", "title": "＊〜アスタリスク〜"}]
    best = _best_candidate(entries, "＊〜アスタリスク〜", "ORANGE RANGE", 255906)
    assert best["title"] == "＊〜アスタリスク〜"
