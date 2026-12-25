"""a bitrate limit on a stream: the admin's for people away from home, and the
one in a friend server's share. a file over it is converted under it, whichever
way it's asked for, and the file itself is never the address handed out."""

from __future__ import annotations

import pytest

pytest.importorskip("flask")

from flask import Flask, g  # noqa: E402

import api.player_stream as PS  # noqa: E402
import core.player.playable as P  # noqa: E402
from core.player import hwaccel, transcode as T  # noqa: E402
from core.player.playable import Source  # noqa: E402

HOUR = 3600.0
AWAY = {"REMOTE_ADDR": "203.0.113.9"}
HOME = {"REMOTE_ADDR": "192.168.1.20"}


def _file(tmp_path, mbps, **private):
    f = tmp_path / "movie.mkv"
    f.write_bytes(b"x" * 64)
    size = int(mbps * 1_000_000 / 8 * HOUR) if mbps else None
    return Source("file", "video/x-matroska", path=str(f), duration=HOUR if mbps else None,
                  verdict={"verdict": "yes"}, extra={"file": {"size_bytes": size}} if size else {},
                  private={"video_codec": "h264", "audio_codec": "aac", "height": 1080, **private})


@pytest.fixture
def play(monkeypatch, tmp_path):
    state = {"source": _file(tmp_path, 20), "limit": None, "friend": None}
    monkeypatch.setattr(P, "resolve", lambda *a, **k: state["source"])
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: ("libx264", "CPU", [], ""))
    monkeypatch.setattr(T, "can_tonemap", lambda ff: True)
    monkeypatch.setattr(T, "can_tonemap_dv5", lambda ff: True)
    monkeypatch.setattr(PS, "_video_facts", lambda s: {})
    monkeypatch.setattr(PS, "_video_loudness", lambda s: None)
    monkeypatch.setattr(hwaccel, "remote_cap_kbps", lambda: state["limit"])
    app = Flask(__name__)
    app.secret_key = "limit"

    @app.before_request
    def _who():
        g.profile_id = 1
        if state["friend"]:
            g.friend_server = {"id": 1, "name": "Alex", "viewer": "", "share": {"max_kbps": state["friend"]}}
    app.register_blueprint(PS.create_blueprint())

    def ask(env=AWAY, query=""):
        r = app.test_client().get(f"/api/player/playable/movie/5{query}", environ_overrides=env)
        assert r.status_code == 200, r.data
        return r.get_json()

    def plan(env=AWAY, query="", quality="original"):
        with app.test_request_context(f"/x{query}", environ_overrides=env):
            app.preprocess_request()
            return PS._plan_for(state["source"], quality)
    ask.plan, ask.state, ask.app, ask.tmp = plan, state, app, tmp_path
    return ask


def test_a_file_over_the_limit_plays_converted_under_it(play):
    play.state["limit"] = 8000
    got = play()
    assert got["url"].startswith("/api/player/transcode/movie/5") and "/transcode/" in got["url"]
    assert got["transcode"]["video"] == "h264" and got["transcode"]["quality"] == "1080p"
    p = play.plan()
    assert (p.copy_video, p.cap, p.height) == (False, "8M", 1080)


def test_a_copy_that_has_to_be_converted_partway_stays_under_the_limit_too(play, monkeypatch):
    monkeypatch.setattr(PS, "_hevc_encoder", lambda: (True, True, "nvenc"))
    play.state["source"] = _file(play.tmp, 5, video_codec="hevc")
    play.state["limit"] = 8000
    device = "?vout=hevc&containers=ts&codecs=h264,hevc&acodecs=aac"
    p = play.plan(query=device)
    assert p.copy_video and (p.instead.out_codec, p.instead.cap) == ("hevc", "8000k")
    at_home = play.plan(HOME, query=device)
    assert at_home.copy_video and at_home.instead.cap == "20M", "HEVC's own ceiling"


def test_at_home_and_under_the_limit_the_file_plays_as_it_is(play):
    play.state["limit"] = 8000
    assert play(env=HOME)["url"] == "/api/player/stream/movie/5"
    play.state["source"] = _file(play.tmp, 6)
    assert play()["url"] == "/api/player/stream/movie/5" and play.plan().copy_video


@pytest.mark.parametrize("limit,height,cap", [(5000, 720, "4M"), (2000, 480, "1500k"), (800, 480, "800k")])
def test_a_lower_limit_steps_the_picture_down(play, limit, height, cap):
    play.state["limit"] = limit
    p = play.plan()
    assert not p.copy_video and p.height == height and p.cap == cap
    # and it is what ffmpeg is told
    assert hwaccel._cap_bits(p.cap) <= limit * 1000


def test_a_friends_share_limits_every_way_of_asking(play):
    play.state["friend"] = 8000
    assert "/transcode/" in play()["url"]
    for query in ("", "?codecs=h264,hevc&containers=mp4,mov,ts&acodecs=aac"):
        for quality in ("original", "1080p", "nonsense"):
            p = play.plan(query=query, quality=quality)
            assert not p.copy_video and hwaccel._cap_bits(p.cap) <= 8_000_000, (query, quality)
    # the file itself isn't a way round it, known size or not
    for source in (play.state["source"], _file(play.tmp, None)):
        play.state["source"] = source
        assert "/transcode/" in play()["url"] and not play.plan().copy_video
        r = play.app.test_client().get("/api/player/stream/movie/5", environ_overrides=AWAY)
        assert (r.status_code, r.get_json()["error"]) == (403, "over_share_limit")


def test_hdr_converted_for_a_limit_is_tone_mapped(play):
    play.state["limit"] = 8000
    play.state["source"] = _file(play.tmp, 40, video_codec="hevc", height=2160, dynamic_range="HDR10")
    p = play.plan(query="?codecs=h264,hevc&containers=mp4,mkv&acodecs=aac")
    assert not p.copy_video and p.tonemap and p.height <= 1080


def test_a_conversion_the_file_needs_anyway_is_held_under_it_too(play):
    play.state["limit"] = 3000
    play.state["source"] = _file(play.tmp, 20, video_codec="vc1")
    p = play.plan()
    assert not p.copy_video and p.cap == "3000k"
