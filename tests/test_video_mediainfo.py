"""ffprobe-backed media verification — the pure parsing seam.

We trust the FILE over the scene name: real dimensions → resolution, real duration to
catch samples, real codec. ffprobe (the subprocess) is injected, so these run without
ffmpeg installed.
"""

from __future__ import annotations

import json

from core.video.mediainfo import parse_ffprobe, probe, resolution_from_dimensions, canonical_aspect


def test_canonical_aspect_buckets_floats_and_strings():
    assert canonical_aspect(1.33) == "4:3"          # Plex-style float
    assert canonical_aspect(1.78) == "16:9"
    assert canonical_aspect("16:9") == "16:9"        # Jellyfin-style string
    assert canonical_aspect(2.0) == "2:1"
    assert canonical_aspect(2.39) == "2.40:1"        # cinemascope
    assert canonical_aspect("2.35:1") == "2.40:1"
    assert canonical_aspect(None) is None
    assert canonical_aspect("") is None
    assert canonical_aspect("garbage") is None


def test_parse_ffprobe_derives_aspect_from_dimensions():
    p = parse_ffprobe({"streams": [{"codec_type": "video", "width": 3840, "height": 1600}]})
    assert p["aspect"] == "2.40:1"
    assert parse_ffprobe({"streams": [{"codec_type": "audio"}]})["aspect"] is None


def test_resolution_buckets_use_the_long_axis():
    assert resolution_from_dimensions(3840, 2160) == "2160p"
    assert resolution_from_dimensions(1920, 1080) == "1080p"
    # a letterboxed 1080p movie is 1920x800 — must NOT read as 720p by its short side
    assert resolution_from_dimensions(1920, 800) == "1080p"
    assert resolution_from_dimensions(1280, 720) == "720p"
    assert resolution_from_dimensions(720, 480) == "480p"
    assert resolution_from_dimensions(0, 0) is None


def test_narrow_full_height_frames_read_by_their_height_2385():
    # 4:3 and other narrow films keep their full height: plex says 1080p
    assert resolution_from_dimensions(1480, 1080) == "1080p"
    assert resolution_from_dimensions(1440, 1080) == "1080p"
    assert resolution_from_dimensions(2880, 2160) == "2160p"
    assert resolution_from_dimensions(960, 720) == "720p"
    # sd stays sd, cropped widescreen still reads by its width
    assert resolution_from_dimensions(640, 480) == "480p"
    assert resolution_from_dimensions(720, 576) == "480p"
    assert resolution_from_dimensions(1920, 1038) == "1080p"
    assert resolution_from_dimensions(4096, 1716) == "2160p"
    # portrait, and a side that wasn't reported
    assert resolution_from_dimensions(1080, 1920) == "1080p"
    assert resolution_from_dimensions(1920, 0) == "1080p"
    assert resolution_from_dimensions(0, 1080) == "1080p"


def _ffprobe_json(width, height, duration, vcodec="hevc", acodec="eac3"):
    return json.dumps({
        "streams": [
            {"codec_type": "video", "codec_name": vcodec, "width": width, "height": height},
            {"codec_type": "audio", "codec_name": acodec},
        ],
        "format": {"duration": str(duration)},
    })


def test_parse_ffprobe_extracts_real_info():
    info = parse_ffprobe(json.loads(_ffprobe_json(1920, 1080, 7200.0)))
    assert info["ok"] is True
    assert info["resolution"] == "1080p"
    assert info["duration_sec"] == 7200.0
    assert info["video_codec"] == "hevc"
    assert info["audio_codec"] == "eac3"


def test_parse_ffprobe_no_video_stream_is_not_ok():
    data = {"streams": [{"codec_type": "audio", "codec_name": "mp3"}], "format": {"duration": "200"}}
    assert parse_ffprobe(data)["ok"] is False
    assert parse_ffprobe({})["ok"] is False


def test_probe_runs_injected_runner():
    info = probe("/x/movie.mkv", runner=lambda p: _ffprobe_json(3840, 2160, 8000))
    assert info["ok"] and info["resolution"] == "2160p"


def test_probe_returns_none_when_unverifiable():
    assert probe("/x/movie.mkv", runner=lambda p: None) is None          # ffprobe couldn't run
    assert probe("/x/movie.mkv", runner=lambda p: "not json") is None     # garbage output
    def boom(_p):
        raise OSError("ffprobe exploded")
    assert probe("/x/movie.mkv", runner=boom) is None                     # crash → unverified
