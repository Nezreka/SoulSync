"""the playable route's auto quality: the 4k question, the admin's rule and
the person's answer."""

from __future__ import annotations

import pytest

pytest.importorskip("flask")

from flask import Flask  # noqa: E402

import api.player_stream as PS  # noqa: E402
from core.player import auto_quality as AQ  # noqa: E402

FOURK = {"file_id": 11, "item_id": 5, "height": 2160, "video_codec": "hevc", "dynamic_range": None,
         "size_bytes": 60 * 1024 ** 3, "runtime_seconds": 7200}
HD = {"file_id": 12, "item_id": 6, "height": 1080, "video_codec": "h264", "dynamic_range": None,
      "size_bytes": 8 * 1024 ** 3, "runtime_seconds": 7200}


@pytest.fixture()
def ctx(monkeypatch):
    app = Flask(__name__)
    state = {"versions": [FOURK], "rule": "ask", "copy": {"library_id": 2, "library": "Movies"}}
    import api.player_info as PI
    monkeypatch.setattr(PI, "visible_versions", lambda kind, item_id: list(state["versions"]))
    monkeypatch.setattr(AQ, "policy", lambda: state["rule"])
    monkeypatch.setattr(PS, "_copy_offer", lambda item_type, version: state["copy"])

    def call(query):
        with app.test_request_context(f"/x?{query}"):
            return PS._auto_choice("movie", "5", None)
    return call, state


def test_a_copy_that_plays_as_it_is_needs_no_question(ctx):
    call, state = ctx
    state["versions"] = [FOURK, HD]
    choice, asked = call("q=auto&max_h=1080")
    assert asked is None and choice.version["file_id"] == 12 and not choice.converts


def test_converting_4k_asks_first_with_what_can_be_done(ctx):
    call, _ = ctx
    choice, asked = call("q=auto&max_h=1080")
    assert choice is None
    assert asked["options"] == ["convert", "get_copy"], "an hevc file this browser can't decode can't be tried"
    assert asked["copy"]["library"] == "Movies" and "works the server hard" in asked["message"]


def test_a_device_that_might_decode_it_can_try_the_original(ctx):
    call, _ = ctx
    _, asked = call("q=auto&max_h=1080&codecs=hevc&dec_h=1080")
    assert "original" in asked["options"]
    choice, asked = call("q=auto&max_h=1080&codecs=hevc&dec_h=1080&confirm4k=original")
    assert asked is None and (choice.quality, choice.converts) == ("original", False)


def test_dolby_vision_alone_has_no_original_to_try(ctx):
    call, state = ctx
    state["versions"] = [{**FOURK, "dynamic_range": "DV"}]
    tv = "q=auto&max_h=1080&codecs=h264,hevc&dec_h=1080"
    _, asked = call(tv)
    assert asked["options"] == ["convert", "get_copy"], "it's converted whatever is picked"
    _, asked = call(tv + "&confirm4k=original")
    assert asked is not None, "an older app's pick is asked again, not converted at 4k"
    # with an HDR10 picture under it, or on a dolby vision screen, there is one
    _, asked = call(tv.replace("hevc", "hevc,dv"))
    assert "original" in asked["options"]
    state["versions"] = [{**FOURK, "dynamic_range": "DV HDR10"}]
    _, asked = call(tv)
    assert "original" in asked["options"]


def test_the_copy_with_your_language_plays(ctx, monkeypatch):
    import api.player_tracks as R
    call, state = ctx
    asked_for = []
    monkeypatch.setattr(R, "wanted_sound", lambda t, i: asked_for.append((t, i)) or "en")
    dub = dict(HD, file_id=13, audio_languages="it")
    small = dict(HD, file_id=14, height=720, audio_languages="it,en")
    state["versions"] = [dub, small]
    choice, _ = call("q=auto&max_h=1080")
    assert choice.version["file_id"] == 14 and asked_for == [("movie", "5")]
    # the only one with it is a 4k file nobody may convert: the dub over nothing
    state["versions"], state["rule"] = [dict(FOURK, audio_languages="en"), dub], "never"
    choice, asked = call("q=auto&max_h=1080")
    assert asked is None and choice.version["file_id"] == 13
    state["rule"] = "allow"
    assert call("q=auto&max_h=1080")[0].version["file_id"] == 11
    asked_for.clear()
    state["versions"] = [HD, FOURK]
    call("q=auto&max_h=1080")
    assert not asked_for, "nobody looked into these: nothing to ask"


def test_the_persons_yes_and_the_admins_allow_convert_without_asking(ctx):
    call, state = ctx
    choice, asked = call("q=auto&max_h=1080&confirm4k=convert")
    assert asked is None and choice.converts and choice.quality == "1080p"
    state["rule"] = "allow"
    choice, asked = call("q=auto&max_h=1080")
    assert asked is None and choice.converts


def test_never_offers_no_conversion_even_when_asked(ctx):
    call, state = ctx
    state["rule"] = "never"
    _, asked = call("q=auto&max_h=1080")
    assert asked["never"] and "convert" not in asked["options"]
    # a player that says yes anyway (an old answer remembered) still gets no
    choice, asked = call("q=auto&max_h=1080&confirm4k=convert")
    assert choice is None and asked["never"]
    state["copy"] = None
    _, asked = call("q=auto&max_h=1080")
    assert asked["options"] == []


# ── the route: access first, and never means never ──────────────────────────

@pytest.fixture()
def route(monkeypatch, tmp_path):
    import api.player_info as PI
    import core.player.playable as P
    from core.player import transcode as T
    from core.player.playable import Refused, Source
    state = {"rule": "never", "versions": [FOURK], "refuse": False}
    four_k = Source("file", "video/x-matroska", path=str(tmp_path / "uhd.mkv"), duration=7200.0,
                    verdict={"verdict": "no", "reasons": ["hevc"]}, extra={"file_id": 11},
                    private={"video_codec": "hevc", "audio_codec": "aac", "height": 2160})
    hd = Source("file", "video/mp4", path=str(tmp_path / "hd.mp4"), duration=7200.0,
                verdict={"verdict": "yes"}, extra={"file_id": 12},
                private={"video_codec": "h264", "audio_codec": "aac", "height": 1080})

    def resolve(item_type, item_id, part=None):
        if state["refuse"]:
            raise Refused(403, "forbidden", "Not yours to play.")
        return hd if str(part) == "12" or str(item_id) == "6" else four_k
    monkeypatch.setattr(P, "resolve", resolve)

    def check(item_type):
        if state["refuse"]:
            raise Refused(403, "not_allowed", "That isn't part of your profile.")
    import core.player.sources.video as SV
    monkeypatch.setattr(P, "check", check)  # admit's own: the real admit runs
    monkeypatch.setattr(SV, "admit", lambda kind, item_id: None)
    monkeypatch.setattr(PI, "visible_versions", lambda kind, item_id: list(state["versions"]))
    monkeypatch.setattr(AQ, "policy", lambda: state["rule"])
    monkeypatch.setattr(PS, "_copy_offer", lambda item_type, version: None)
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: ("libx264", "CPU", [], ""))
    monkeypatch.setattr(T, "has_filter", lambda ff, name: True)
    monkeypatch.setattr(T, "stream", lambda job, owner=None, preview=False: iter([b"mp4"]))
    app = Flask(__name__)
    app.register_blueprint(PS.create_blueprint())
    return app.test_client(), state


def test_never_refuses_a_4k_file_picked_at_a_lower_quality_by_hand(route):
    client, state = route
    for q in ("1080p", "720p", "480p"):
        res = client.get(f"/api/player/playable/movie/5?q={q}")
        assert res.status_code == 403 and res.get_json()["error"] == "no_4k_conversion", q
        assert client.get(f"/api/player/transcode/movie/5?q={q}").status_code == 403, "nor straight at the converter"
    state["rule"] = "ask"
    body = client.get("/api/player/playable/movie/5?q=1080p").get_json()
    assert body["success"] and "q=1080p" in body["url"]
    assert client.get("/api/player/transcode/movie/5?q=1080p").status_code == 200


def test_never_still_plays_a_1080p_copy_converted_down(route):
    client, state = route
    body = client.get("/api/player/playable/movie/6?q=480p").get_json()
    assert body["success"] and "q=480p" in body["url"]


def test_someone_who_cant_play_it_gets_no_4k_question(route):
    """the question named the file's height and item before resolve checked access"""
    client, state = route
    state["rule"] = "ask"
    state["refuse"] = True
    res = client.get("/api/player/playable/movie/5?q=auto&max_h=1080")
    body = res.get_json()
    assert res.status_code == 403 and "needs_choice" not in body


def test_a_version_list_that_breaks_judges_the_clicked_copy(route, monkeypatch):
    import api.player_info as PI
    client, state = route
    state["rule"] = "ask"

    def broken(kind, item_id):
        raise RuntimeError("db went away")
    monkeypatch.setattr(PI, "visible_versions", broken)
    res = client.get("/api/player/playable/movie/5?q=auto&max_h=1080")
    assert res.status_code == 200 and res.get_json()["needs_choice"]["height"] == 2160


def test_browser_hevc_declaration_remuxes_mkv_with_full_convert_fallback(route, monkeypatch):
    from core.player import hwaccel, transcode as T
    client, state = route
    state["rule"] = "allow"
    captured = []
    monkeypatch.setattr(T, "stream", lambda job, owner=None, preview=False: captured.append(job.cmd) or iter([b"mp4"]))
    # Browser declaring hevc + ac3 on an HEVC MKV: remux-primary as url + full-convert fallback_url
    res = client.get("/api/player/playable/movie/5?codecs=h264,hevc&acodecs=aac,ac3")
    body = res.get_json()
    assert res.status_code == 200 and body["success"]
    assert "/api/player/transcode/movie/5" in body["url"]
    assert "codecs=" in body["url"] and "hevc" in body["url"]
    assert body["transcode"]["video"] == "copy"
    assert "vcopy=0" in body["fallback_url"]
    assert body["fallback_transcode"]["video"] == "h264"
    # Following the remux url into /api/player/transcode copies HEVC with -tag:v hvc1
    assert client.get(body["url"]).status_code == 200
    remux_cmd = captured[-1]
    assert remux_cmd[remux_cmd.index("-c:v") + 1] == "copy"
    assert remux_cmd[remux_cmd.index("-tag:v") + 1] == "hvc1"
    # Following fallback_url produces a genuine H.264 convert (never copy)
    assert client.get(body["fallback_url"]).status_code == 200
    fb_cmd = captured[-1]
    assert fb_cmd[fb_cmd.index("-c:v") + 1] == "libx264"
    # Kill switch off restores old behavior (no browser copyable, encodes HEVC -> H.264)
    monkeypatch.setattr(hwaccel, "settings", lambda: {
        "slots": 3, "gpu": "auto", "device": "auto", "four_k": "allow",
        "speed": "balanced", "browser_remux": False, "hls_throttle": True, "cast_declarations": True,
    })
    off_body = client.get("/api/player/playable/movie/5?codecs=h264,hevc&acodecs=aac").get_json()
    assert off_body["transcode"]["video"] == "h264"
    assert "fallback_transcode" not in off_body
