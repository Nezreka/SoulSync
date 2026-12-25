"""Dolby Vision Profile 5 / 7 / 8 detection, direct-play gating, and tone mapping."""

from __future__ import annotations

from core.player import auto_quality as AQ
from core.player import hls_cast as H
from core.player import hwaccel
from core.player import tracks as K
from core.player import transcode as T
from core.video import mediainfo as MI


def test_mediainfo_distinguishes_dv_profile_5_7_and_8():
    # Profile 5 (IPTPQc2, no HDR10 base layer): even when muxer sets color_transfer=smpte2084,
    # it must NOT be labeled 'DV HDR10' (which would trick HDR10 screens into purple/green).
    p5 = {
        "color_transfer": "smpte2084",
        "side_data_list": [{
            "side_data_type": "DOVI configuration record",
            "dv_profile": 5,
            "dv_bl_signal_compatibility_id": 0,
        }],
    }
    assert MI._dynamic_range(p5) == "DV"

    # Profile 7 (UHD Blu-ray dual-layer, HDR10 base)
    p7 = {
        "color_transfer": "smpte2084",
        "side_data_list": [{"side_data_type": "DOVI configuration record", "dv_profile": 7}],
    }
    assert MI._dynamic_range(p7) == "DV HDR10"

    # Profile 8.1 (HDR10 base) and 8.4 (HLG base) and 8.2 (SDR base)
    p81 = {
        "color_transfer": "smpte2084",
        "side_data_list": [{
            "side_data_type": "DOVI configuration record",
            "dv_profile": 8,
            "dv_bl_signal_compatibility_id": 1,
        }],
    }
    assert MI._dynamic_range(p81) == "DV HDR10"

    p84 = {
        "color_transfer": "arib-std-b67",
        "side_data_list": [{
            "side_data_type": "DOVI configuration record",
            "dv_profile": 8,
            "dv_bl_signal_compatibility_id": 4,
        }],
    }
    assert MI._dynamic_range(p84) == "DV HLG"

    p82 = {
        "color_transfer": "smpte2084",
        "side_data_list": [{
            "side_data_type": "DOVI configuration record",
            "dv_profile": 8,
            "dv_bl_signal_compatibility_id": 2,
        }],
    }
    assert MI._dynamic_range(p82) == "DV"


def test_tracks_parse_probe_extracts_dv_profile_and_bl_compat():
    parsed = K.parse_probe({
        "streams": [{
            "codec_type": "video",
            "codec_name": "hevc",
            "width": 3840,
            "height": 2160,
            "pix_fmt": "yuv420p10le",
            "color_transfer": "smpte2084",
            "side_data_list": [{
                "side_data_type": "DOVI configuration record",
                "dv_profile": 5,
                "dv_bl_signal_compatibility_id": 0,
            }],
        }],
        "format": {"format_name": "mov,mp4", "duration": "3600"},
    })
    assert parsed["video"][0]["dv_profile"] == 5
    assert parsed["video"][0]["dv_bl_compat"] == 0


def test_auto_quality_blocks_dv_profile5_direct_play_on_plain_hdr10_client():
    assert AQ.is_dv_only("DV") is True
    assert AQ.is_dv_only("Dolby Vision") is True
    assert AQ.is_dv_only("DV HDR10") is False
    assert AQ.is_dv_only("DV HLG") is False
    assert AQ.is_dv_only("HDR10") is False

    dv5 = {"video_codec": "hevc", "audio_codec": "aac", "height": 2160, "dynamic_range": "DV"}
    dv8 = {"video_codec": "hevc", "audio_codec": "aac", "height": 2160, "dynamic_range": "DV HDR10"}

    plain_hdr = AQ.Caps(codecs={"h264", "hevc"}, hdr=True)
    dv_client = AQ.Caps(codecs={"h264", "hevc", "dv"}, hdr=True)

    assert AQ.video_plays_as_is(dv5, plain_hdr) is False
    assert AQ.video_plays_as_is(dv8, plain_hdr) is True
    assert AQ.video_plays_as_is(dv5, dv_client) is True


def test_transcode_plan_and_build_use_libplacebo_for_dv_profile5(monkeypatch):
    # Plain HEVC client must NOT stream-copy DV Profile 5 (even if codec_facts overrides mislabeled HDR10).
    p_no_lp = T.plan(
        "hevc", "aac",
        height=2160,
        hdr="DV HDR10",
        codec_facts={"dv_profile": 5, "bit_depth": 10},
        copyable=({"h264", "hevc"}, {"aac"}),
        hevc=True, ten_bit=True, show_hdr=True,
        can_tonemap=True, can_tonemap_dv5=False,
    )
    assert p_no_lp.copy_video is False
    assert p_no_lp.keep_hdr is False
    assert p_no_lp.tonemap is False
    assert any("libplacebo" in r for r in p_no_lp.reasons)

    # A client that explicitly declares DV can stream-copy Profile 5 untouched.
    p_dv_client = T.plan(
        "hevc", "aac",
        height=2160,
        hdr="DV",
        codec_facts={"dv_profile": 5, "bit_depth": 10},
        copyable=({"h264", "hevc", "dv"}, {"aac"}),
    )
    assert p_dv_client.copy_video is True

    # With libplacebo available, both transcode.build() and hls_cast.hls_command()
    # use libplacebo (and never zscale or tonemap_vaapi) for Profile 5.
    monkeypatch.setattr(T, "can_tonemap_dv5", lambda ffmpeg: True)
    monkeypatch.setattr(hwaccel, "tonemap_support", lambda ffmpeg, enc: True)
    p_lp = T.plan(
        "hevc", "aac",
        height=2160,
        hdr="DV",
        copyable=({"h264", "hevc"}, {"aac"}),
        can_tonemap=True, can_tonemap_dv5=True,
    )
    assert p_lp.copy_video is False
    assert p_lp.tonemap is True

    job = T.build("ffmpeg", "/media/dv5.mkv", p_lp, 0.0, hwaccel.CPU, can_tonemap=True)
    vf_arg = job.cmd[job.cmd.index("-vf") + 1]
    assert "libplacebo=" in vf_arg
    assert "zscale=" not in vf_arg
    assert "tonemap_vaapi" not in vf_arg

    hls_cmd = H.hls_command("ffmpeg", "/media/dv5.mkv", p_lp, 0, "/tmp/out", enc=hwaccel.CPU, can_tonemap=True, end_seg=5)
    hls_vf = hls_cmd[hls_cmd.index("-vf") + 1]
    assert "libplacebo=" in hls_vf
    assert "zscale=" not in hls_vf

    # Profile 7 / 8 ('DV HDR10') keeps HDR on 10-bit HEVC + HDR screen and uses zscale on SDR.
    p_dv8_hdr = T.plan(
        "av1", "aac",
        height=2160,
        hdr="DV HDR10",
        copyable=({"h264", "hevc"}, {"aac"}),
        hevc=True, ten_bit=True, show_hdr=True,
        can_tonemap=True, can_tonemap_dv5=False,
    )
    assert p_dv8_hdr.keep_hdr is True
    assert p_dv8_hdr.tonemap is False

    p_dv8_sdr = T.plan(
        "av1", "aac",
        height=2160,
        hdr="DV HDR10",
        copyable=({"h264", "hevc"}, {"aac"}),
        hevc=False, ten_bit=False, show_hdr=False,
        can_tonemap=True, can_tonemap_dv5=False,
    )
    assert p_dv8_sdr.tonemap is True
    job_dv8 = T.build("ffmpeg", "/media/dv8.mkv", p_dv8_sdr, 0.0, hwaccel.CPU, can_tonemap=True)
    vf_dv8 = job_dv8.cmd[job_dv8.cmd.index("-vf") + 1]
    assert "zscale=" in vf_dv8
    assert "libplacebo=" not in vf_dv8


def test_libplacebo_built_in_but_unable_to_run_isnt_used(monkeypatch):
    """a server with libplacebo but no vulkan device (most docker boxes): the
    filter fails at the conversion's start, so profile 5 isn't sent to it"""
    import subprocess as sp

    from core.player import transcode as T

    monkeypatch.setattr(T, "has_filter", lambda ff, name: name == "libplacebo")
    monkeypatch.setattr(T, "_placebo_runs", {})
    runs = []

    def fake_run(cmd, **kw):
        runs.append(cmd)
        return sp.CompletedProcess(cmd, 1, "", "Failed to create Vulkan device")
    monkeypatch.setattr(T.subprocess, "run", fake_run)
    assert T.can_tonemap_dv5("ffmpeg-novk") is False
    assert T.can_tonemap_dv5("ffmpeg-novk") is False
    assert len(runs) == 1                                      # tried once
    monkeypatch.setattr(T.subprocess, "run", lambda cmd, **kw: sp.CompletedProcess(cmd, 0, "", ""))
    assert T.can_tonemap_dv5("ffmpeg-vk") is True


def test_a_probe_that_timed_out_is_asked_again(monkeypatch):
    import subprocess as sp

    from core.player import transcode as T

    monkeypatch.setattr(T, "has_filter", lambda ff, name: True)
    monkeypatch.setattr(T, "_placebo_runs", {})

    def slow(cmd, **kw):
        raise sp.TimeoutExpired(cmd, 30)
    monkeypatch.setattr(T.subprocess, "run", slow)
    assert T.can_tonemap_dv5("ffmpeg-slow") is False
    monkeypatch.setattr(T.subprocess, "run", lambda cmd, **kw: sp.CompletedProcess(cmd, 0, "", ""))
    assert T.can_tonemap_dv5("ffmpeg-slow") is True
