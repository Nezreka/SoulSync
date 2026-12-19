"""the wide episode cards show the show's banner: its backdrop with the title
logo drawn on, bottom left (core/player/banner.py)."""

from __future__ import annotations

import io

from PIL import Image

from core.player import banner


def _png(w, h, color, mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, (w, h), color).save(out, "PNG")
    return out.getvalue()


def _open(data):
    return Image.open(io.BytesIO(data)).convert("RGB")


def test_the_logo_lands_bottom_left_on_a_16_9_card():
    backdrop = _png(1920, 1080, (40, 120, 200))
    logo = _png(400, 120, (255, 255, 255, 255), "RGBA")
    img = _open(banner.compose(backdrop, logo, 780))
    assert img.size == (780, 439)
    # white logo bottom left, the backdrop's own blue untouched top right
    r, g, b = img.getpixel((80, 380))
    assert min(r, g, b) > 220
    r, g, b = img.getpixel((760, 15))
    assert abs(r - 40) < 12 and abs(g - 120) < 12 and abs(b - 200) < 12


def test_no_logo_is_the_backdrop_alone():
    img = _open(banner.compose(_png(1280, 720, (40, 120, 200)), None, 500))
    assert img.size == (500, 281)
    r, g, b = img.getpixel((20, 270))
    assert abs(b - 200) < 12   # no shade either


def test_a_logo_that_wont_open_is_the_backdrop_alone():
    img = _open(banner.compose(_png(1280, 720, (40, 120, 200)), b"not a png", 500))
    assert abs(img.getpixel((20, 270))[2] - 200) < 12


def test_a_tall_backdrop_is_cut_never_stretched():
    img = _open(banner.compose(_png(600, 900, (10, 10, 10)), None, 780))
    assert img.size == (780, 439)


def test_the_cache_keeps_the_newest():
    for i in range(banner._CACHE_MAX + 5):
        banner.remember(("t", i), b"x")
    assert banner.cached(("t", 0)) is None
    assert banner.cached(("t", banner._CACHE_MAX + 4)) == b"x"


# ── the backdrop the logo goes on: one with no words in it ─────────────────
def _never(_ident):
    raise AssertionError("not asked")


def test_a_saved_clean_backdrop_is_used_without_asking():
    assert banner.pick_backdrop("https://x/b.jpg", False, 1, 2, 0, _never, _never) == ("https://x/b.jpg", None)


def test_a_backdrop_the_user_picked_gets_no_logo():
    assert banner.pick_backdrop(None, True, 1, 2, 0, _never, _never) == (None, None)


def test_tmdb_first_then_fanart_and_the_pick_is_saved():
    assert banner.pick_backdrop(None, False, 1, 2, 0, lambda i: "https://t/a.jpg", _never) == (
        "https://t/a.jpg", "https://t/a.jpg")
    assert banner.pick_backdrop(None, False, 1, 2, 0, lambda i: "", lambda i: "https://f/b.jpg") == (
        "https://f/b.jpg", "https://f/b.jpg")


def test_none_anywhere_is_saved_and_asked_again_later():
    url, store = banner.pick_backdrop(None, False, 1, 2, 1000, lambda i: "", lambda i: "")
    assert url is None and store == "none:1000"
    # soon after: not asked
    assert banner.pick_backdrop(store, False, 1, 2, 2000, _never, _never) == (None, None)
    # two weeks on: asked again
    later = 1000 + banner.RETRY_NONE_S + 1
    assert banner.pick_backdrop(store, False, 1, 2, later, lambda i: "https://t/n.jpg", _never)[0] == "https://t/n.jpg"


def test_a_source_that_cant_say_saves_nothing():
    # tmdb off, fanart down: ask again next time, never remember "none"
    assert banner.pick_backdrop(None, False, 1, 2, 0, lambda i: None, lambda i: None) == (None, None)


def test_the_tmdb_pick_skips_backdrops_with_words():
    from core.video.enrichment.clients import pick_clean_backdrop
    got = pick_clean_backdrop([
        {"file_path": "/titled.jpg", "iso_639_1": "en", "vote_average": 9, "width": 3840, "aspect_ratio": 1.78},
        {"file_path": "/small.jpg", "iso_639_1": None, "vote_average": 8, "width": 780, "aspect_ratio": 1.78},
        {"file_path": "/ok.jpg", "iso_639_1": None, "vote_average": 5.2, "width": 1920, "aspect_ratio": 1.78},
        {"file_path": "/best.jpg", "iso_639_1": None, "vote_average": 5.6, "width": 1920, "aspect_ratio": 1.78},
    ])
    assert got == "/best.jpg"
    assert pick_clean_backdrop([{"file_path": "/t.jpg", "iso_639_1": "en", "width": 1920}]) is None
