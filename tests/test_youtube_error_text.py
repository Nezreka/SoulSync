"""a failed youtube download's reason, as the downloads page shows it.

the row read "[0;31mERROR:[0m [youtube] MTiuktjecdQ: This video is not
available": yt-dlp's colour escapes, and a wording the 'gone' patterns didn't
know, so the raw line was kept as it came."""

from core.youtube_errors import GONE, classify, human_reason, plain_error

RAW = "\x1b[0;31mERROR:\x1b[0m [youtube] MTiuktjecdQ: This video is not available"


def test_not_available_is_gone():
    assert classify(RAW) == GONE
    assert human_reason(RAW) == "Gone from YouTube — removed, private or deleted."


def test_a_raw_line_kept_as_is_loses_the_colours_and_the_error_prefix():
    assert plain_error(RAW) == "[youtube] MTiuktjecdQ: This video is not available"
    assert plain_error("plain words") == "plain words"
    assert plain_error(None) == ""
