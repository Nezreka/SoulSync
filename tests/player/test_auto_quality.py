"""auto quality: the copy that plays as it is first, the least conversion
otherwise, and a 4k conversion flagged so the player can ask."""

from __future__ import annotations

from core.player.auto_quality import Caps, choose, rung_for, spoken_in, target_height


def v(file_id, height, codec="h264", gb=4.0, hdr=None, item_id=1):
    return {"file_id": file_id, "item_id": item_id, "height": height, "video_codec": codec,
            "dynamic_range": hdr, "size_bytes": int(gb * 1024 ** 3), "runtime_seconds": 7200}


FOURK_HEVC = v(1, 2160, "hevc", gb=60, hdr="HDR10")
HD_H264 = v(2, 1080, "h264", gb=8)


def test_a_copy_that_plays_as_it_is_wins_over_converting_the_4k_one():
    c = choose([FOURK_HEVC, HD_H264], Caps(max_height=1080))
    assert (c.version["file_id"], c.quality, c.converts) == (2, "original", False)


def test_a_4k_screen_that_plays_hevc_and_hdr_gets_the_4k_file():
    c = choose([FOURK_HEVC, HD_H264], Caps(max_height=2160, codecs={"hevc"}, hdr=True))
    assert (c.version["file_id"], c.converts) == (1, False)


def test_a_1080p_screen_that_can_decode_4k_plays_it_and_scales_it_itself():
    only_4k = [v(3, 2160, "h264", gb=20)]
    c = choose(only_4k, Caps(max_height=1080))
    assert (c.quality, c.converts) == ("original", False)


def test_a_device_that_cannot_decode_4k_gets_it_converted_and_flagged():
    c = choose([v(3, 2160, "h264", gb=20)], Caps(max_height=1080, decode_height=1080))
    assert c.converts and c.quality == "1080p" and c.big_conversion


def test_a_format_it_cannot_play_is_converted_with_nothing_to_shrink():
    c = choose([v(4, 1080, "hevc")], Caps(max_height=1080))
    assert (c.converts, c.quality, c.big_conversion) == (True, "original", False)
    assert "can't play" in c.why


def test_a_slow_connection_takes_a_smaller_rung():
    # 6 mbps measured: 4.5 usable, so 720p (4 mbps)
    c = choose([v(5, 1080, "h264", gb=8)], Caps(max_height=1080, kbps=6000))
    assert (c.converts, c.quality) == (True, "720p")
    assert "connection" in c.why
    assert target_height(Caps(kbps=1500)) == 480


def test_a_fast_connection_and_a_small_file_play_as_they_are():
    c = choose([v(6, 1080, "h264", gb=2)], Caps(max_height=1080, kbps=50000))
    assert (c.converts, c.quality) == (False, "original")


def test_of_several_copies_that_fit_the_tallest_wins_and_hdr_needs_an_hdr_screen():
    copies = [v(7, 720), v(8, 1080), v(9, 1080, hdr="HDR10")]
    c = choose(copies, Caps(max_height=1440))
    assert c.version["file_id"] == 8


def test_rungs():
    assert rung_for(1050) == "1080p"
    assert rung_for(800) == "720p"
    assert rung_for(300) == "480p"
    assert rung_for(None) == "1080p"


def test_caps_from_the_players_words():
    caps = Caps.from_args({"max_h": "1440", "kbps": "25000.5", "codecs": "HEVC,av01,vp9", "hdr": "1",
                           "dec_h": "2160"})
    assert caps.max_height == 1440 and caps.kbps == 25000 and caps.hdr and caps.decode_height == 2160
    assert caps.codecs == {"hevc", "av1", "vp9", "h264"}
    assert Caps.from_args({}).codecs == {"h264"}


def test_after_stalling_the_cap_steps_it_down():
    c = choose([v(10, 1080, "h264", gb=8)], Caps(max_height=1080, cap=720))
    assert (c.converts, c.quality) == (True, "720p")
    assert Caps.from_args({"cap": "480p"}).cap == 480
    assert Caps.from_args({"cap": "junk"}).cap is None


def test_plays_as_is_checks_audio_codec_and_acodecs():
    ac3_1080 = {"file_id": 1, "height": 1080, "video_codec": "h264", "audio_codec": "ac3",
                "size_bytes": 4 * 1024 ** 3, "runtime_seconds": 7200}
    aac_720 = {"file_id": 2, "height": 720, "video_codec": "h264", "audio_codec": "aac",
               "size_bytes": 2 * 1024 ** 3, "runtime_seconds": 7200}
    # default browser (no ac3): the 1080p picture as it is, only its sound converted
    c = choose([ac3_1080, aac_720], Caps(max_height=1080))
    assert c.version["file_id"] == 1 and c.quality == "original" and c.codec == "copy"
    assert c.converts and not c.loses_quality and not c.big_conversion
    # not on a 720p screen, over a slow connection, after stalling, or with nothing to convert with
    for caps, sound in ((Caps(max_height=720), True), (Caps(max_height=1080, kbps=4500), True),
                        (Caps(max_height=1080, cap=720), True), (Caps(max_height=1080), False)):
        c = choose([ac3_1080, aac_720], caps, sound=sound)
        assert c.version["file_id"] == 2 and not c.converts
    # and never when its picture would have to be converted too
    c = choose([dict(ac3_1080, video_codec="hevc"), aac_720], Caps(max_height=1080))
    assert c.version["file_id"] == 2 and not c.converts
    # Safari/TV declaring ac3: 1080p h264+ac3 plays as-is and wins
    c_ac3 = choose([ac3_1080, aac_720], Caps.from_args({"max_h": "1080", "acodecs": "aac,ac3"}))
    assert c_ac3.version["file_id"] == 1 and not c_ac3.converts


def test_a_copy_without_your_language_steps_back():
    def ids(language, *said):
        return [c["file_id"] for c in spoken_in(
            [{"file_id": i, "audio_languages": s} for i, s in enumerate(said)], language)]
    assert ids("en", "it", "it,eng", None, "", "und,it") == [1, 2, 3, 4], "only the ones known not to have it"
    assert ids("en", "it", "fr") == [0, 1], "nobody has it: all of them"
    assert ids("en", "it", None) == [0, 1], "it may be the italian one after all"
    assert ids(None, "it", "en") == ids("file", "it", "en") == [0, 1]


def test_step2_cost_scoring_respects_quality_floor_and_prefers_audio_only():
    # Quality floor: 2160p + 480p for a 720p target MUST pick 2160p (downscale), never 480p
    uhd = {"file_id": 10, "height": 2160, "video_codec": "hevc", "audio_codec": "aac",
           "size_bytes": 20 * 1024 ** 3, "runtime_seconds": 7200}
    sd = {"file_id": 11, "height": 480, "video_codec": "hevc", "audio_codec": "aac",
          "size_bytes": 1 * 1024 ** 3, "runtime_seconds": 7200}
    c = choose([uhd, sd], Caps(max_height=720))
    assert c.version["file_id"] == 10 and c.quality == "720p" and c.converts
    # Two copies above 720p target: picks the shorter/cheaper-decode 1080p over 2160p
    hd = {"file_id": 12, "height": 1080, "video_codec": "hevc", "audio_codec": "aac",
          "size_bytes": 6 * 1024 ** 3, "runtime_seconds": 7200}
    c2 = choose([uhd, hd, sd], Caps(max_height=720))
    assert c2.version["file_id"] == 12 and c2.quality == "720p"
    # Audio-only beats full video codec swap at the same height
    h264_ac3 = {"file_id": 20, "height": 1080, "video_codec": "h264", "audio_codec": "ac3",
                "size_bytes": 4 * 1024 ** 3, "runtime_seconds": 7200}
    hevc_aac = {"file_id": 21, "height": 1080, "video_codec": "hevc", "audio_codec": "aac",
                "size_bytes": 4 * 1024 ** 3, "runtime_seconds": 7200}
    c3 = choose([hevc_aac, h264_ac3], Caps(max_height=1080))
    assert c3.version["file_id"] == 20 and c3.quality == "original" and not c3.big_conversion
