"""a SoulSync screen that doesn't say how it plays (the TV and phone apps)
gets its Direct Play / Transcode badge from what the server really sent"""
from types import SimpleNamespace

from core.player import served


def setup_function():
    served.reset()


def test_the_file_as_it_is_reads_as_direct_play():
    served.note(3, "episode", "42", now=1000.0)
    assert served.recent(3, "episode", "42", now=1100.0) == {"transcode": None}


def test_a_conversion_reads_as_its_plan():
    plan = SimpleNamespace(copy_video=True, copy_audio=False, reasons=["ac3 isn't played here"])
    served.note(3, "movie", "7", plan=plan, quality="720p", now=1000.0)
    got = served.recent(3, "movie", "7", now=1001.0)["transcode"]
    assert got["video"] == "copy" and got["audio"] == "aac" and got["quality"] == "720p"


def test_old_news_and_other_profiles_say_nothing():
    served.note(3, "movie", "7", now=1000.0)
    assert served.recent(3, "movie", "7", now=1000.0 + served.KEEP_SECONDS + 1) is None
    assert served.recent(4, "movie", "7", now=1001.0) is None


def test_paired_apps_get_a_real_product_name():
    from api.player import app_product
    assert app_product("player", "roku", "Streaming Stick 4K") == "SoulSync for Roku"
    assert app_product("player", "android", "NVIDIA SHIELD Android TV") == "SoulSync for Android TV"
    assert app_product("player", "android", "Google Pixel 9") == "SoulSync for Android"
    assert app_product("Plexamp", "android") == "Plexamp"
