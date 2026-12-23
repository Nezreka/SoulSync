"""YouTube download quality profile — the small, yt-dlp-shaped seam (resolution
ceiling + codec + container + 60fps/HDR flags), isolated from the music side and
separate from the main Radarr-style video quality profile."""

from __future__ import annotations

import json

from core.video.youtube_quality import (
    CODECS,
    CONTAINERS,
    RESOLUTIONS,
    default_profile,
    format_selection,
    load,
    normalize,
    save,
)


def test_default_shape():
    d = default_profile()
    assert d["max_resolution"] == "1080p" and d["video_codec"] == "any"
    assert d["container"] == "mp4"
    assert d["prefer_60fps"] is True and d["allow_hdr"] is False


def test_constants():
    assert "best" in RESOLUTIONS and "2160p" in RESOLUTIONS   # no-cap + 4K offered
    assert CODECS == ("any", "av1", "vp9", "h264")
    assert CONTAINERS == ("mp4", "mkv", "webm")


def test_normalize_garbage_returns_default():
    assert normalize(None) == default_profile()
    assert normalize("nope") == default_profile()
    assert normalize(42) == default_profile()


def test_normalize_validates_enums_and_coerces_flags():
    out = normalize({"max_resolution": "2160p", "video_codec": "av1",
                     "container": "mkv", "prefer_60fps": 0, "allow_hdr": 1})
    assert out["max_resolution"] == "2160p" and out["video_codec"] == "av1"
    assert out["container"] == "mkv"
    assert out["prefer_60fps"] is False and out["allow_hdr"] is True


def test_normalize_rejects_unknown_values():
    bad = normalize({"max_resolution": "9000p", "video_codec": "theora", "container": "avi"})
    assert bad["max_resolution"] == "1080p"      # falls back to default
    assert bad["video_codec"] == "any"
    assert bad["container"] == "mp4"


class _FakeDB:
    def __init__(self):
        self._kv = {}

    def get_setting(self, key, default=None):
        return self._kv.get(key, default)

    def set_setting(self, key, value):
        self._kv[key] = value


def test_load_default_when_unset():
    assert load(_FakeDB()) == default_profile()


def test_save_then_load_roundtrips_normalized():
    db = _FakeDB()
    saved = save(db, {"max_resolution": "best", "container": "webm", "allow_hdr": True})
    assert saved["max_resolution"] == "best" and saved["container"] == "webm"
    assert saved["allow_hdr"] is True
    assert json.loads(db.get_setting("youtube_quality_profile"))["container"] == "webm"
    assert load(db) == saved


def test_load_recovers_from_corrupt_json():
    db = _FakeDB()
    db.set_setting("youtube_quality_profile", "{nope")
    assert load(db) == default_profile()


# ── yt-dlp format mapping (what the downloader passes through) ────────────────
def test_format_selection_default_steers_avc1_mp4a_with_height_gate_and_capped_tail():
    sel = format_selection(default_profile())
    parts = sel["format"].split("/")
    # leads with height-gated avc1+mp4a (height>720 and height<=1080)
    assert parts[0] == "bv*[height<=1080][height>720][vcodec^=avc1][dynamic_range^=?SDR]+ba[acodec^=mp4a]"
    assert parts[1] == "bv*[height<=1080][height>720][vcodec^=avc1][dynamic_range^=?SDR]+ba"
    # no uncapped best fallback tail anywhere in the chain
    assert "bv*+ba" not in parts and "b" not in parts
    assert any(p.startswith("wv*[height>1080]") for p in parts)
    assert sel["merge_output_format"] == "mp4"
    assert sel["format_sort"] == ["res:1080", "vcodec:h264", "acodec:m4a", "fps", "hdr:SDR"]


def test_format_selection_best_has_no_height_cap():
    sel = format_selection({"max_resolution": "best", "video_codec": "any",
                            "prefer_60fps": False, "allow_hdr": True})
    assert sel["format"] == "bv*+ba/b"
    assert sel["format_sort"] == ["res"]          # no codec/fps/sdr prefs → just highest res


def test_format_selection_2160p_and_mkv_are_unsteered():
    sel = format_selection({"max_resolution": "2160p", "video_codec": "vp9",
                            "container": "mkv", "prefer_60fps": True, "allow_hdr": False})
    assert sel["format"].startswith("bv*[height<=2160][dynamic_range^=?SDR]+ba/")
    assert "vcodec^=avc1" not in sel["format"]
    assert "bv*+ba" not in sel["format"].split("/")
    assert sel["format_sort"] == ["res:2160", "vcodec:vp9", "fps", "hdr:SDR"]
    assert sel["merge_output_format"] == "mkv"
    # 2160p MP4 with any codec is also unsteered (YouTube serves no h264 above 1080p)
    sel_4k_mp4 = format_selection({"max_resolution": "2160p", "video_codec": "any",
                                   "container": "mp4", "prefer_60fps": True, "allow_hdr": False})
    assert "vcodec^=avc1" not in sel_4k_mp4["format"]
    assert "vcodec:h264" not in sel_4k_mp4["format_sort"]


def test_format_selection_allow_hdr_drops_sdr_filter_and_rank():
    sel = format_selection({"max_resolution": "1080p", "video_codec": "any",
                            "prefer_60fps": True, "allow_hdr": True})
    assert "hdr:SDR" not in sel["format_sort"]
    assert "dynamic_range" not in sel["format"]


def test_format_selection_normalizes_garbage_input():
    assert format_selection("nope") == format_selection(default_profile())


def test_yt_dlp_selector_picks_avc1_at_ceiling_and_falls_back_to_1080p_vp9_over_720p_avc1():
    import pytest
    yt_dlp = pytest.importorskip("yt_dlp")
    sel_dict = format_selection(default_profile())
    ydl = yt_dlp.YoutubeDL({"quiet": True, "format_sort": sel_dict["format_sort"]})
    selector = ydl.build_format_selector(sel_dict["format"])

    base = [
        {"format_id": "v720_avc", "url": "https://x/1", "vcodec": "avc1.64001f", "acodec": "none",
         "height": 720, "ext": "mp4", "dynamic_range": "SDR"},
        {"format_id": "v1080_vp9", "url": "https://x/2", "vcodec": "vp09.00.40", "acodec": "none",
         "height": 1080, "ext": "webm", "dynamic_range": "SDR"},
        {"format_id": "v1080_hdr", "url": "https://x/3", "vcodec": "vp09.02.51", "acodec": "none",
         "height": 1080, "ext": "webm", "dynamic_range": "HDR10"},
        {"format_id": "a_mp4a", "url": "https://x/4", "vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a"},
        {"format_id": "a_opus", "url": "https://x/5", "vcodec": "none", "acodec": "opus", "ext": "webm"},
    ]
    # Load-bearing regression fixture: avc1 only up to 720p, VP9 at 1080p, ceiling 1080 -> MUST pick 1080p VP9
    picked_no_1080_avc = [f["format_id"] for f in selector({"formats": base, "incomplete_formats": False})]
    assert picked_no_1080_avc[0].startswith("v1080_vp9+")

    # When 1080p avc1 exists, picks 1080p avc1 + mp4a AAC
    with_1080_avc = base + [
        {"format_id": "v1080_avc", "url": "https://x/6", "vcodec": "avc1.640028", "acodec": "none",
         "height": 1080, "ext": "mp4", "dynamic_range": "SDR"},
    ]
    picked_avc = [f["format_id"] for f in selector({"formats": with_1080_avc, "incomplete_formats": False})]
    assert picked_avc == ["v1080_avc+a_mp4a"]

    # When only above-cap formats exist (1440p and 4320p), picks closest (1440p), never 8K
    above_only = [
        {"format_id": "v1440", "url": "https://x/7", "vcodec": "av01.0.12M", "acodec": "none",
         "height": 1440, "ext": "mp4", "dynamic_range": "SDR"},
        {"format_id": "v4320", "url": "https://x/8", "vcodec": "av01.0.16M", "acodec": "none",
         "height": 4320, "ext": "mp4", "dynamic_range": "SDR"},
        base[3],
    ]
    picked_above = [f["format_id"] for f in selector({"formats": above_only, "incomplete_formats": False})]
    assert picked_above == ["v1440+a_mp4a"]
