"""the quality badges in the playable answer (core/player/quality_badges):
what the picture and sound are, direct or converted, and nothing a player
would have to guess at."""

from __future__ import annotations

import json

import pytest
from flask import Flask, g

from core.player import playable as P
from core.player import quality_badges as Q
from core.player.playable import Source
from tests.player.test_playable import vdb  # noqa: F401  (fixture)


def _nothing_unknown(value):
    """no null, no empty string, no empty object anywhere in the block"""
    if isinstance(value, dict):
        assert value, "an empty object was sent"
        for v in value.values():
            _nothing_unknown(v)
    else:
        assert value not in (None, ""), "an unknown fact was sent"


def test_a_4k_dolby_vision_atmos_file_played_as_it_is():
    src = Source("file", private={"resolution": "2160p", "height": 2160, "dynamic_range": "DV HDR10",
                                  "audio_codec": "truehd", "audio_channels": 8, "atmos": True})
    assert Q.block(src, {}) == {
        "resolution": "4K", "hdr": "Dolby Vision",
        "audio": {"codec": "TrueHD", "channels": "7.1", "atmos": True},
        "delivery": "direct"}


def test_unknown_facts_are_left_out_never_sent_empty():
    """a youtube file with no probe, a stream-folder copy: delivery alone"""
    for private in ({}, {"resolution": None, "height": None, "dynamic_range": "", "audio_codec": None,
                         "audio_channels": None, "atmos": False},
                    {"dynamic_range": "SDR", "resolution": "", "audio_channels": 0}):
        out = Q.block(Source("relay", private=private), {})
        assert out == {"delivery": "direct"}
        _nothing_unknown(out)
    # some known, some not: only the known
    out = Q.block(Source("file", private={"height": 720, "audio_codec": "aac"}), {})
    assert out == {"resolution": "720p", "audio": {"codec": "AAC"}, "delivery": "direct"}
    _nothing_unknown(out)


def test_converted_says_what_the_viewer_gets():
    src = Source("file", private={"resolution": "4k", "dynamic_range": "HDR10", "audio_codec": "dts",
                                  "audio_channels": 6})
    plan = {"video": "h264", "audio": "aac", "quality": "1080p", "tonemap": True, "reasons": []}
    out = Q.block(src, {"transcode": plan})
    assert out["delivery"] == "converted" and out["converted_to"] == "1080p · SDR · AAC stereo"
    # the source's own facts stay: the badges say what the file is
    assert (out["resolution"], out["hdr"], out["audio"]) == ("4K", "HDR10", {"codec": "DTS", "channels": "5.1"})
    # only the codec changed, the picture's size kept
    out = Q.block(src, {"transcode": {"video": "h264", "audio": "copy", "quality": "original"}})
    assert out["converted_to"] == "H.264"
    # only the sound
    out = Q.block(src, {"transcode": {"video": "copy", "audio": "aac", "quality": "original"}})
    assert out["converted_to"] == "AAC stereo"


@pytest.mark.parametrize("raw,badge", [
    ("DV", "Dolby Vision"), ("DV HDR10", "Dolby Vision"), ("Dolby Vision", "Dolby Vision"),
    ("HDR10+", "HDR10+"), ("HDR10", "HDR10"), ("HLG", "HLG"), ("HDR", "HDR"),
    ("SDR", None), ("", None), (None, None)])
def test_hdr_badge(raw, badge):
    assert Q.hdr_badge(raw) == badge


def test_a_portrait_home_video_is_not_called_4k():
    assert Q.block(Source("file", private={"height": 1920, "width": 1080}), {})["resolution"] == "1080p"
    assert Q.block(Source("file", private={"height": 1080, "width": 1920}), {})["resolution"] == "1080p"


def test_a_movie_source_carries_its_files_facts(vdb):  # noqa: F811
    import api.video as video_api
    conn = video_api.get_video_db()._get_connection()
    conn.execute("UPDATE media_files SET resolution='2160p', dynamic_range='HDR10+', audio_codec='eac3', "
                 "audio_channels=6, atmos=1 WHERE id=10")
    conn.commit()
    conn.close()
    from core.player.sources import video
    out = Q.block(video.locate("movie", "1"), {})
    assert out == {"resolution": "4K", "hdr": "HDR10+",
                   "audio": {"codec": "EAC3", "channels": "5.1", "atmos": True}, "delivery": "direct"}


# ── the route ────────────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    import api.player_stream as S
    from core.player import auto_quality as AQ
    from core.player import transcode as T
    sources = {
        "hevc": Source("relay", "video/x-matroska", url="http://plex/secret", duration=60.0,
                       verdict={"verdict": "no"},
                       private={"video_codec": "hevc", "audio_codec": "truehd", "height": 2160,
                                "resolution": "4k", "dynamic_range": "DV", "audio_channels": 8, "atmos": True}),
        "h264": Source("relay", "video/mp4", url="http://plex/secret", duration=60.0,
                       verdict={"verdict": "yes"},
                       private={"video_codec": "h264", "audio_codec": "aac", "height": 1080,
                                "resolution": "1080p", "audio_channels": 2}),
    }
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: sources[i])
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: ("libx264", "CPU", [], ""))
    # what the machine's own ffmpeg can do isn't the badges' business: a ci box
    # whose probe came back empty lost the "SDR"
    monkeypatch.setattr(T, "has_filter", lambda ff, name: True)
    monkeypatch.setattr(T, "can_tonemap_dv5", lambda ff: True)
    monkeypatch.setattr(AQ, "policy", lambda: "ask")
    app = Flask(__name__)

    @app.before_request
    def _admitted_profile():
        g.profile_id = 1

    app.register_blueprint(S.create_blueprint())
    return app.test_client()


def test_playable_sends_the_badges(client):
    direct = client.get("/api/player/playable/movie/h264").get_json()
    assert direct["quality"] == {"resolution": "1080p", "audio": {"codec": "AAC", "channels": "Stereo"},
                                 "delivery": "direct"}
    converted = client.get("/api/player/playable/movie/hevc").get_json()
    assert converted["transcode"]
    assert converted["quality"] == {"resolution": "4K", "hdr": "Dolby Vision",
                                    "audio": {"codec": "TrueHD", "channels": "7.1", "atmos": True},
                                    "delivery": "converted", "converted_to": "H.264 · SDR · AAC stereo"}
    smaller = client.get("/api/player/playable/movie/h264?q=720p").get_json()
    assert smaller["quality"]["delivery"] == "converted" and smaller["quality"]["converted_to"] == "720p"
    assert "secret" not in json.dumps(converted)


def test_songs_have_no_video_badges(client, monkeypatch, tmp_path):
    f = tmp_path / "a.flac"
    f.write_bytes(b"x" * 10)
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: Source("file", "audio/flac", path=str(f)))
    assert "quality" not in client.get("/api/player/playable/track/1").get_json()
