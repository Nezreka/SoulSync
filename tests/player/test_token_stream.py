"""the token stream: playable mints a cast token into its stream_url so a
player that plays from a bare url (roku's video node) carries the scoped,
expiring token as its credential instead of the long-lived device token,
and /api/player/token-stream checks that token the cast routes' way and
serves the item as it is. the plain stream keeps its own checks."""

from __future__ import annotations

import time

import pytest

pytest.importorskip("flask")

from flask import Flask, g  # noqa: E402

import api.player_stream as PS  # noqa: E402
import core.player.playable as P  # noqa: E402
from core.player.playable import Refused, Source  # noqa: E402

BYTES = b"0123456789abcdef" * 64


@pytest.fixture()
def route(monkeypatch, tmp_path):
    import core.permission_store as PSTORE
    import database.music_database as MDB
    from core.player import transcode as T
    f = tmp_path / "movie.mp4"
    f.write_bytes(BYTES)
    state = {"refuse": False, "parts": [], "profile": 1}
    src = Source("file", "video/mp4", path=str(f), duration=120.0,
                 verdict={"verdict": "yes"}, extra={},
                 private={"video_codec": "h264", "audio_codec": "aac", "height": 1080})

    def resolve(item_type, item_id, part=None):
        state["parts"].append(part)
        if state["refuse"]:
            raise Refused(403, "not_allowed", "That isn't part of your profile.")
        return src
    monkeypatch.setattr(P, "resolve", resolve)
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    monkeypatch.setattr(PSTORE, "context_for",
                        lambda db, pid: {"is_admin": pid == 1, "perms": None, "source": "test"})
    monkeypatch.setattr(MDB, "get_database", lambda: object())
    app = Flask(__name__)
    app.secret_key = "token-stream-test"

    @app.before_request
    def _admitted_profile():
        # the admitted caller these tests play: the real gates have put
        # its profile on g before any view runs. a test that wants to be
        # nobody clears state["profile"] (minting then refuses/omits)
        if state["profile"]:
            g.profile_id = state["profile"]

    app.register_blueprint(PS.create_blueprint())
    return app.test_client(), state, app


def _stream_url(client):
    body = client.get("/api/player/playable/movie/5").get_json()
    assert body["success"], body
    return body


def test_playable_answers_the_plain_url_and_a_token_stream_url(route):
    client, _, _app = route
    body = _stream_url(client)
    assert body["url"] == "/api/player/stream/movie/5"
    url = body["stream_url"]
    assert url.startswith("/api/player/token-stream/movie/5?ct="), url
    token = url.split("ct=", 1)[1]
    with _app.app_context():
        assert PS._verify_cast_token(token, "movie", "5") == (1, None)


def test_the_token_stream_url_plays_and_seeks(route):
    client, _, _app = route
    url = _stream_url(client)["stream_url"]
    res = client.get(url)
    assert res.status_code == 200 and res.data == BYTES
    res = client.get(url, headers={"Range": "bytes=2-5"})
    assert res.status_code == 206 and res.data == BYTES[2:6]
    assert res.headers.get("Content-Range", "").startswith("bytes 2-5/")


def test_the_plain_stream_still_plays_without_a_token(route):
    client, _, _app = route
    res = client.get("/api/player/stream/movie/5")
    assert res.status_code == 200 and res.data == BYTES


def test_the_token_binds_the_part_it_was_minted_for(route):
    client, state, _app = route
    body = client.get("/api/player/playable/movie/5?part=7").get_json()
    url = body["stream_url"]
    assert "part=7" in url
    state["parts"].clear()
    assert client.get(url).status_code == 200
    assert state["parts"] == ["7"]   # the token's part, resolved under it


def test_no_token_and_a_tampered_token_are_refused(route):
    client, _, _app = route
    res = client.get("/api/player/token-stream/movie/5")
    assert res.status_code == 401 and res.get_json()["error"] == "invalid_cast_token"
    token = _stream_url(client)["stream_url"].split("ct=", 1)[1]
    bad = token[:-1] + ("0" if token[-1] != "0" else "1")
    res = client.get(f"/api/player/token-stream/movie/5?ct={bad}")
    assert res.status_code == 401 and res.get_json()["error"] == "invalid_cast_token"


def test_a_token_for_another_item_is_refused(route):
    client, _, _app = route
    token = _stream_url(client)["stream_url"].split("ct=", 1)[1]
    res = client.get(f"/api/player/token-stream/movie/6?ct={token}")
    assert res.status_code == 401 and res.get_json()["error"] == "invalid_cast_token"
    res = client.get(f"/api/player/token-stream/track/5?ct={token}")
    assert res.status_code == 401


def test_an_expired_token_is_refused(route, monkeypatch):
    client, _, app = route
    with monkeypatch.context() as m:
        m.setattr(time, "time", lambda: 1_000_000)
        with app.app_context():
            old = PS._sign_cast_token(1, "movie", "5", None)
    res = client.get(f"/api/player/token-stream/movie/5?ct={old}")
    assert res.status_code == 401 and res.get_json()["error"] == "invalid_cast_token"


def test_a_refused_item_mints_no_stream_url(route):
    client, state, _app = route
    state["refuse"] = True
    res = client.get("/api/player/playable/movie/5")
    assert res.status_code == 403 and "stream_url" not in (res.get_json() or {})


def test_the_cast_token_endpoint_still_mints(route):
    client, _, _app = route
    res = client.post("/api/player/cast-token", json={"item_type": "movie", "item_id": "5"})
    assert res.status_code == 200, res.get_json()
    body = res.get_json()
    assert body["token"] and "ct=" in body["stream_path"]


def test_no_profile_mints_nothing(route):
    """a token names the profile it plays as. with no profile on the
    request there is nobody to mint for — and the old fallback minted
    profile 1's (the admin's) token for whoever asked. playable just
    omits stream_url; cast-token refuses"""
    client, state, _app = route
    state["profile"] = None
    body = client.get("/api/player/playable/movie/5").get_json()
    assert body["success"], body
    assert body["url"] == "/api/player/stream/movie/5"
    assert "stream_url" not in body
    res = client.post("/api/player/cast-token", json={"item_type": "movie", "item_id": "5"})
    assert res.status_code == 401 and res.get_json()["error"] == "no_profile"


def test_the_remote_access_lists_name_the_token_stream():
    """the connect port and the cloudflare tunnel turn a tokenless
    request away unless its path is on the open list: token-stream
    belongs there beside the cast prefixes, or a roku away from home
    gets a 403 for its stream"""
    web_server = pytest.importorskip("web_server")
    for prefixes in (web_server._CONNECT_OPEN_PREFIXES, web_server._TUNNEL_OPEN_PREFIXES):
        assert "/api/player/token-stream/" in prefixes
        assert "/api/player/cast-stream/" in prefixes
        assert "/api/player/cast-hls/" in prefixes


def test_the_profile_gate_exempts_only_the_token_stream():
    from core.security.session_profile import no_profile_request_is_blocked as blocked
    assert blocked("/api/player/token-stream/movie/5", "GET") is False
    assert blocked("/api/player/token-stream/movie/5", "POST") is True
    # a player probing the bytes before it plays sends HEAD: the gate
    # lets it through on the whole signed media-token block, the cast
    # prefixes included (their answers advertise HEAD already)
    assert blocked("/api/player/token-stream/movie/5", "HEAD") is False
    assert blocked("/api/player/cast-stream/movie/5", "HEAD") is False
    assert blocked("/api/player/cast-hls/movie/5/index.m3u8", "HEAD") is False
    # the plain stream is as gated as it ever was
    assert blocked("/api/player/stream/movie/5", "GET") is True
    assert blocked("/api/player/stream/movie/5", "HEAD") is True
    assert blocked("/api/player/cast-stream/movie/5", "GET") is False


def test_a_non_ascii_token_is_a_refusal_not_a_crash(route):
    client, _, _app = route
    # junk on the payload side of the dot: it used to raise inside
    # .encode("ascii"), before the signature could even be refused
    res = client.get("/api/player/token-stream/movie/5",
                     query_string={"ct": "café.0123456789abcdef0123456789abcdef"})
    assert res.status_code == 401 and res.get_json()["error"] == "invalid_cast_token"
    # junk on the signature side: it used to raise inside compare_digest
    b64 = _stream_url(client)["stream_url"].split("ct=", 1)[1].split(".", 1)[0]
    res = client.get("/api/player/token-stream/movie/5",
                     query_string={"ct": f"{b64}.café"})
    assert res.status_code == 401 and res.get_json()["error"] == "invalid_cast_token"
    # the cast routes share the check, and gain the same manners
    res = client.get("/api/player/cast-stream/movie/5",
                     query_string={"ct": "café.0123456789abcdef0123456789abcdef"})
    assert res.status_code == 401 and res.get_json()["error"] == "invalid_cast_token"


def test_an_admin_stop_ends_the_token_stream(route):
    """an admin stopped this profile's screen on this item (server
    activity): the token stream is refused like the plain stream is,
    with the admin's words"""
    client, _, _app = route
    from core.player import presence
    url = _stream_url(client)["stream_url"]
    presence._sessions.clear()
    presence._stops.clear()
    presence.beat(1, {"session": "tv", "item_type": "movie", "item_id": "5",
                      "position": 1, "duration": 120, "playing": True})
    presence.order_stop(1, "tv", "Bedtime")
    try:
        res = client.get(url)
        assert res.status_code == 403
        assert res.get_json() == {"success": False, "error": "stopped", "message": "Bedtime"}
    finally:
        presence._sessions.clear()
        presence._stops.clear()


def test_a_converted_tracks_stream_url_carries_convert_before_the_token(route, monkeypatch):
    """a song whose plain url was given convert=1 (a browser can't play
    it as it is) keeps convert=1 on its stream_url, ahead of the token"""
    client, _, _app = route
    from core.player import song_convert as SC

    class Plan:
        needed = True
        optional = False
        mime = "audio/flac"
        source = "ALAC"

        def public(self, ready):
            return {"from": "ALAC", "to": "FLAC", "ready": bool(ready)}

    class Song:
        plan = Plan()

    src = Source("file", "audio/alac", path="/music/song.m4a", duration=200.0,
                 verdict={"verdict": "yes"}, extra={}, private={})
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: src)
    monkeypatch.setattr(SC, "look", lambda path, mp4=False: Song())
    monkeypatch.setattr(SC, "available", lambda: True)
    monkeypatch.setattr(SC, "kick", lambda song: True)
    body = client.get("/api/player/playable/track/9").get_json()
    assert body["success"], body
    assert body["url"] == "/api/player/stream/track/9?convert=1"
    assert body["stream_url"].startswith("/api/player/token-stream/track/9?convert=1&ct="), body["stream_url"]


def test_the_slow_request_log_blanks_the_token():
    web_server = pytest.importorskip("web_server")
    logged = web_server._path_for_log("/api/player/token-stream/movie/5?part=2&ct=abc.def0123")
    assert logged == "/api/player/token-stream/movie/5?part=2&ct=***"
    # nothing else about the path or the query is touched
    assert web_server._path_for_log("/api/player/stream/movie/5?part=2") == "/api/player/stream/movie/5?part=2"
    assert web_server._path_for_log("/api/discover/list?kind=movie&genre=10749") == \
        "/api/discover/list?kind=movie&genre=10749"


# ── a converted video, and the device a token was minted for ──────────────

def _converting(monkeypatch, state):
    """the file is one the screen can't play (hevc + ac3), and ffmpeg is here"""
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: ("libx264", "CPU", [], ""))
    calls = []

    def fake_send(item_type, item_id, source):
        calls.append((item_type, item_id, dict(PS.request.args)))
        return "converted", 200
    monkeypatch.setattr(PS, "_send_transcode", fake_send)
    return calls


def test_a_converted_video_gets_a_signed_converter_url_not_the_raw_file(route, monkeypatch):
    """roku can't decode the raw file of a video the server converts: its
    stream_url must be the signed converter, like url is the plain one"""
    client, state, _ = route
    calls = _converting(monkeypatch, state)
    import core.player.playable as P_
    src = P_.resolve("movie", "5")
    src.verdict = {"verdict": "no"}
    src.private.update({"video_codec": "hevc", "audio_codec": "ac3"})
    body = _stream_url(client)
    assert body["url"].startswith("/api/player/transcode/movie/5?")
    assert body["stream_url"].startswith("/api/player/token-transcode/movie/5?q="), body["stream_url"]
    assert "ct=" in body["stream_url"]
    assert body["stream_transcode_url"].startswith("/api/player/token-transcode/movie/5?q=original")
    r = client.get(body["stream_url"] + "&t=30")
    assert r.status_code == 200 and r.get_data() == b"converted"
    assert calls and calls[-1][2].get("t") == "30"
    start = client.get(body["stream_url"].replace("/movie/5?", "/movie/5/start?") + "&t=30")
    assert start.status_code == 200 and start.get_json()["success"]


def test_the_token_transcode_route_refuses_a_missing_or_foreign_token(route, monkeypatch):
    client, state, _ = route
    calls = _converting(monkeypatch, state)
    assert client.get("/api/player/token-transcode/movie/5?q=original").status_code == 401
    token = _stream_url(client)["stream_url"].split("ct=", 1)[1]
    assert client.get(f"/api/player/token-transcode/movie/6?ct={token}").status_code == 401
    assert client.get(f"/api/player/token-transcode/movie/5/start?ct=junk").status_code == 401
    assert calls == []


def test_a_browser_token_names_no_device(route):
    import base64
    import json
    client, _, _ = route
    b64 = _stream_url(client)["stream_url"].split("ct=", 1)[1].split(".", 1)[0]
    claims = json.loads(base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)))
    assert "d" not in claims


@pytest.fixture()
def device_route(route, monkeypatch):
    """the same routes, the caller a paired device (row 7) on profile 1"""
    from core.connect import device_tokens as DT
    client, state, app = route
    rows = {7: {"id": 7, "profile_id": 1, "revoked_at": None}}
    monkeypatch.setattr(DT, "get", lambda db, device_id: rows.get(int(device_id)))

    @app.before_request
    def _as_device():
        if state.get("device", True):
            g.device_auth = True
            g.device = {"id": 7, "profile_id": 1}
    return client, state, rows


def test_a_device_token_stops_when_the_device_is_revoked(device_route):
    client, state, rows = device_route
    url = _stream_url(client)["stream_url"]
    assert client.get(url).status_code == 200
    rows[7]["revoked_at"] = "2026-12-10 22:00:00"
    state["device"] = False  # the roku fetching the link brings no header
    assert client.get(url).status_code == 401


def test_a_device_token_stops_when_the_device_is_removed_or_moves_profile(device_route):
    client, state, rows = device_route
    url = _stream_url(client)["stream_url"]
    state["device"] = False
    rows[7]["profile_id"] = 2
    assert client.get(url).status_code == 401
    rows[7]["profile_id"] = 1
    assert client.get(url).status_code == 200
    rows.pop(7)
    assert client.get(url).status_code == 401


# ── a device that says what it plays (roku) ───────────────────────────────

ROKU = "&containers=mkv,mp4&codecs=h264,hevc&acodecs=aac,ac3,eac3"


def _file_is(state_src, video, audio, container=".mkv"):
    from core.video.direct_play import direct_play_verdict
    state_src.verdict = direct_play_verdict("x" + container, video, audio)
    state_src.private.update({"video_codec": video, "audio_codec": audio})


def test_a_device_that_plays_hevc_and_ac3_gets_the_file_not_a_conversion(route, monkeypatch):
    """the browser can't play hevc + ac3 in mkv, a roku can: judged for the
    roku, it plays the file as it is and the server converts nothing"""
    client, state, _ = route
    _converting(monkeypatch, state)
    import core.player.playable as P_
    _file_is(P_.resolve("movie", "5"), "hevc", "ac3")
    browser = _stream_url(client)
    assert browser["url"].startswith("/api/player/transcode/")  # a browser still converts
    body = client.get("/api/player/playable/movie/5?q=original" + ROKU).get_json()
    assert body["verdict"]["verdict"] == "yes" and body["verdict"]["for"] == "device"
    assert body["url"].startswith("/api/player/stream/movie/5")
    assert "transcode" not in body
    assert body["stream_url"].startswith("/api/player/token-stream/movie/5")


def test_a_device_gets_only_what_it_cant_decode_converted(route, monkeypatch):
    """dts it can't decode: converted, but its hevc picture is copied, and
    the converter hears the declaration so it plans the same way"""
    client, state, _ = route
    calls = _converting(monkeypatch, state)
    import core.player.playable as P_
    _file_is(P_.resolve("movie", "5"), "hevc", "dts")
    body = client.get("/api/player/playable/movie/5?q=original" + ROKU).get_json()
    assert body["verdict"]["verdict"] == "no"
    assert body["transcode"]["video"] == "copy" and body["transcode"]["audio"] == "aac"
    assert "acodecs=aac,ac3,eac3" in body["url"] and "containers=mkv,mp4" in body["url"]
    assert body["stream_url"].startswith("/api/player/token-transcode/movie/5?")
    assert "acodecs=aac" in body["stream_url"]
    client.get(body["stream_url"])
    assert calls and calls[-1][2].get("acodecs") == "aac,ac3,eac3"
    plan = PS._plan_for(P_.resolve("movie", "5"), "original")  # outside the request: browser rules
    assert plan.copy_video is False


def test_vcodecs_is_the_direct_play_list_when_sent(route, monkeypatch):
    """the android app sends codecs for auto (hardware decoders only) and
    vcodecs for direct play (software ones too): a vp9 file its software
    decoder plays isn't converted because auto's list left vp9 out"""
    client, state, _ = route
    _converting(monkeypatch, state)
    import core.player.playable as P_
    _file_is(P_.resolve("movie", "5"), "vp9", "ac3")
    android = "&containers=mkv,mp4&codecs=h264,hevc&vcodecs=h264,hevc,vp9&acodecs=aac,ac3"
    body = client.get("/api/player/playable/movie/5?q=original" + android).get_json()
    assert body["verdict"]["verdict"] == "yes" and "transcode" not in body
    # without vcodecs, codecs is the list (the roku sends one for both)
    body = client.get("/api/player/playable/movie/5?q=original&containers=mkv&codecs=h264&acodecs=aac,ac3").get_json()
    assert body["verdict"]["verdict"] == "no"


def test_without_a_declaration_the_browser_rules_stand(route, monkeypatch):
    client, state, _ = route
    _converting(monkeypatch, state)
    import core.player.playable as P_
    _file_is(P_.resolve("movie", "5"), "hevc", "ac3")
    # codecs alone (what auto quality sends from a browser) declares nothing
    body = client.get("/api/player/playable/movie/5?q=original&codecs=h264,hevc").get_json()
    assert body["verdict"].get("for") != "device"
    assert body["url"].startswith("/api/player/transcode/")


def test_the_device_verdict_rules():
    from core.video.direct_play import device_verdict, direct_play_verdict
    roku = dict(containers={".mkv", ".mp4"}, video={"h264", "hevc"}, audio={"aac", "ac3"})
    assert device_verdict(direct_play_verdict("a.mkv", "hevc", "ac3"), **roku)["verdict"] == "yes"
    no = device_verdict(direct_play_verdict("a.avi", "hevc", "ac3"), **roku)
    assert no["verdict"] == "no" and "avi" in no["reasons"][0]
    assert device_verdict(direct_play_verdict("a.mkv", "vc1", "ac3"), **roku)["verdict"] == "no"
    # an unknown part is a maybe, never a no
    assert device_verdict(direct_play_verdict("a.mkv", "hevc", None), **roku)["verdict"] == "maybe"


# ── the token converter as VOD HLS (roku) ────────────────────────────────

def _hls(monkeypatch, state, dur=120.0):
    """a converted file, ffmpeg here, the segment session faked: what each
    segment was asked for (key, index, plan) is recorded"""
    from core.player import hls_cast as H
    from core.player import transcode as T
    calls = _converting(monkeypatch, state)
    monkeypatch.setattr(T, "has_filter", lambda ff, name: False)
    monkeypatch.setattr(PS, "_probe_cast_media", lambda source: ("hevc", "ac3", dur))
    segs, closed = [], []

    import tempfile
    from pathlib import Path
    td = Path(tempfile.mkdtemp(prefix="ss_test_ts_"))

    def fake_segment(session_key, seg_idx, ffmpeg, source_origin, plan, enc=None, can_tonemap=False, t0=0.0):
        segs.append((session_key, seg_idx, plan))
        p = td / f"seg_{seg_idx}.ts"
        p.write_bytes(b"TS%d" % seg_idx)
        return p
    monkeypatch.setattr(H, "get_segment_path", fake_segment)
    monkeypatch.setattr(H, "close_others", lambda prefix, keep: closed.append((prefix, keep)))
    import core.player.playable as P_
    src = P_.resolve("movie", "5")
    src.verdict = {"verdict": "no"}
    src.private.update({"video_codec": "hevc", "audio_codec": "ac3"})
    return calls, segs, closed


def _hls_url(client):
    body = _stream_url(client)
    assert body.get("token_transcode_hls") is True
    url = body["stream_url"]
    path, _, query = url.partition("?")
    return f"{path}/index.m3u8?{query}"


def test_the_token_converter_answers_as_a_vod_hls_playlist(route, monkeypatch):
    """roku's node can't play the converter's fragmented mp4: the same
    signed address with /index.m3u8 is a VOD playlist of the whole item"""
    client, state, _ = route
    _hls(monkeypatch, state, dur=20.0)
    r = client.get(_hls_url(client))
    assert r.status_code == 200, r.get_data()
    assert r.headers["Content-Type"].startswith("application/x-mpegURL")
    text = r.get_data(as_text=True)
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in text and "#EXT-X-ENDLIST" in text
    segs = [ln for ln in text.splitlines() if ln.startswith("seg/")]
    assert len(segs) == 4  # 20 s in 6 s segments
    assert all("ct=" in s and "q=" in s for s in segs)


def test_each_segment_carries_the_picks_and_converts_with_them(route, monkeypatch):
    import api.player_tracks as PT
    client, state, _ = route
    calls, segs, closed = _hls(monkeypatch, state)
    subs = [{"external": False, "kind": "image", "codec": "hdmv_pgs_subtitle"} for _ in range(3)]
    monkeypatch.setattr(PT, "source_tracks",
                        lambda s: ({"audio": [{"codec": "ac3"}, {"codec": "aac"}], "subtitles": subs,
                                    "chapters": []}, "/x", "ffmpeg", "k"))
    url = _hls_url(client) + "&audio=1&burn=2"
    text = client.get(url).get_data(as_text=True)
    seg = next(ln for ln in text.splitlines() if ln.startswith("seg/1.ts"))
    assert "audio=1" in seg and "burn=2" in seg
    base = url.split("/index.m3u8", 1)[0]
    r = client.get(f"{base}/{seg}")
    assert r.status_code == 200 and r.get_data() == b"TS1"
    assert r.headers["Content-Type"] == "video/mp2t"
    key, idx, plan = segs[-1]
    assert plan.burn == 2
    assert idx == 1 and key.endswith(":1:2:0") and key.startswith("token-hls:1:movie:5:")
    assert closed[-1] == ("token-hls:1:movie:5:", key)
    assert calls == []  # never the fragmented mp4 converter


def test_token_hls_keys_by_verified_token_part_and_effective_burn(route, monkeypatch):
    """token-hls must key on the signed token's verified part (even if ?part= is
    omitted or mismatched), on the effective burn (None when dropped), and on
    the output codec/hdr so two clients on the same profile never collide"""
    import api.player_tracks as PT
    client, state, _ = route
    _, segs, _ = _hls(monkeypatch, state)
    monkeypatch.setattr(PT, "source_tracks",
                        lambda s: ({"audio": [{"codec": "ac3"}],
                                    "subtitles": [{"external": False, "kind": "text", "codec": "subrip"}],
                                    "chapters": []}, "/x", "ffmpeg", "k"))
    t1, t2 = _cast_token(client, part=1), _cast_token(client, part=2)
    r1 = client.get(f"/api/player/token-transcode/movie/5/seg/0.ts?ct={t1}&burn=0")
    r2 = client.get(f"/api/player/token-transcode/movie/5/seg/0.ts?ct={t2}&burn=0")
    assert r1.status_code == 200 and r2.status_code == 200
    assert segs[0][2].burn is None
    assert segs[0][0].endswith(":0:None:0")
    assert segs[0][0] != segs[1][0]
    assert ":1:" in segs[0][0] and ":2:" in segs[1][0]


def test_g1_token_hls_master_playlist_and_webvtt_subtitles(route, monkeypatch):
    import api.player_tracks as PT
    from core.player import tracks as K
    client, state, _ = route
    _hls(monkeypatch, state, dur=18.0)
    subs = [{"id": "s0", "index": 0, "external": False, "kind": "text",
             "language": "eng", "label": "English", "default": True, "forced": False}]
    monkeypatch.setattr(PT, "source_tracks",
                        lambda s: ({"audio": [{"codec": "aac"}], "subtitles": subs, "chapters": []},
                                   "/x.mkv", "ffmpeg", ("k",)))
    monkeypatch.setattr(K, "to_vtt",
                        lambda *a, **k: "WEBVTT\n\n00:00:01.000 --> 00:00:03.500\nHello Roku\n\n00:00:10.000 --> 00:00:12.000\nLater cue\n")
    url = _hls_url(client)
    # Default /index.m3u8 stays a plain VOD media playlist (safe for Roku/TV apps)
    plain = client.get(url).get_data(as_text=True)
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in plain and "seg/0.ts" in plain
    assert "#EXT-X-MEDIA:TYPE=SUBTITLES" not in plain
    # Opt-in ?subs=1 (or /master.m3u8) returns the G1 master playlist with AUTOSELECT=NO
    master = client.get(url + "&subs=1").get_data(as_text=True)
    assert '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs"' in master
    assert "AUTOSELECT=NO" in master
    assert 'URI="sub/s0/index.m3u8?' in master
    assert "media.m3u8?" in master
    master2 = client.get(url.replace("/index.m3u8", "/master.m3u8")).get_data(as_text=True)
    assert '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs"' in master2
    # /media.m3u8 serves the VOD video media playlist
    media = client.get(url.replace("/index.m3u8", "/media.m3u8")).get_data(as_text=True)
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in media and "seg/0.ts" in media
    # /sub/s0/index.m3u8 serves the segmented WebVTT playlist
    sub_pl = client.get(url.replace("/index.m3u8", "/sub/s0/index.m3u8")).get_data(as_text=True)
    assert "seg/0.vtt?" in sub_pl and "seg/2.vtt?" in sub_pl
    # /sub/s0/seg/0.vtt carries X-TIMESTAMP-MAP and only segment 0 cues
    vtt0 = client.get(url.replace("/index.m3u8", "/sub/s0/seg/0.vtt"))
    assert vtt0.status_code == 200 and vtt0.headers["Content-Type"].startswith("text/vtt")
    body0 = vtt0.get_data(as_text=True)
    assert "X-TIMESTAMP-MAP=MPEGTS:0,LOCAL:00:00:00.000" in body0
    assert "Hello Roku" in body0 and "Later cue" not in body0


def _one_segment(client, url):
    base = url.split("/index.m3u8", 1)[0]
    seg = next(ln for ln in client.get(url).get_data(as_text=True).splitlines() if ln.startswith("seg/1.ts"))
    r = client.get(f"{base}/{seg}")
    assert r.status_code == 200, r.get_data()


def test_safari_gets_h264_pieces_whatever_it_plays_from_a_file(route, monkeypatch):
    """apple's hls takes only h264 in these pieces: hevc copied into them is
    a black picture on an iphone. and no opus or flac"""
    client, state, _ = route
    _, segs, _ = _hls(monkeypatch, state)
    url = _hls_url(client)
    _one_segment(client, url + "&mp4_codecs=hevc,h264,av1&acodecs=aac,ac3,flac")
    plan = segs[-1][2]
    assert plan.copy_video is False and plan.copy_audio is True
    # one that says nothing about itself gets what every browser plays
    _one_segment(client, url)
    assert segs[-1][2].copy_video is False and segs[-1][2].copy_audio is False


def test_each_tab_has_its_own_conversion(route, monkeypatch):
    """two people on one shared link are one profile: with one conversion
    between them, each new piece moved it to the other's place in the film"""
    client, state, _ = route
    _, segs, closed = _hls(monkeypatch, state)
    url = _hls_url(client)
    _one_segment(client, url + "&ps=tab-one-1")
    _one_segment(client, url + "&ps=tab-two-2")
    one, two = segs[-2][0], segs[-1][0]
    assert one != two
    prefix, keep = closed[-1]
    assert keep == two and two.startswith(prefix) and not one.startswith(prefix)
    # the copied picture didn't play: what's asked for next isn't the same one again
    _one_segment(client, url + "&ps=tab-two-2&vcopy=0")
    assert segs[-1][0] != two and segs[-1][0].startswith(prefix)


def test_a_new_pick_is_a_new_session_key(route, monkeypatch):
    client, state, _ = route
    _, segs, _ = _hls(monkeypatch, state)
    base = _hls_url(client).split("/index.m3u8", 1)
    client.get(f"{base[0]}/seg/0.ts?{base[1]}&audio=0")
    client.get(f"{base[0]}/seg/0.ts?{base[1]}&audio=1")
    assert segs[0][0] != segs[1][0]


def test_the_hls_routes_refuse_a_missing_foreign_or_tampered_token(route, monkeypatch):
    client, state, _ = route
    _, segs, _ = _hls(monkeypatch, state)
    token = _stream_url(client)["stream_url"].split("ct=", 1)[1]
    assert client.get("/api/player/token-transcode/movie/5/index.m3u8?q=original").status_code == 401
    assert client.get(f"/api/player/token-transcode/movie/6/index.m3u8?ct={token}").status_code == 401
    assert client.get("/api/player/token-transcode/movie/5/seg/0.ts?ct=junk").status_code == 401
    assert client.get(f"/api/player/token-transcode/movie/6/seg/0.ts?ct={token}").status_code == 401
    assert segs == []


def test_the_hls_routes_refuse_a_refused_item_and_an_admin_stop(route, monkeypatch):
    client, state, _ = route
    _, segs, _ = _hls(monkeypatch, state)
    url = _hls_url(client)
    state["refuse"] = True
    assert client.get(url).status_code == 403
    state["refuse"] = False
    monkeypatch.setattr(PS, "_admin_stopped", lambda t, i: (PS.jsonify({"success": False}), 403))
    assert client.get(url).status_code == 403
    assert client.get(url.replace("/index.m3u8", "/seg/0.ts")).status_code == 403
    assert segs == []


def test_no_known_length_means_no_playlist(route, monkeypatch):
    client, state, _ = route
    _hls(monkeypatch, state, dur=0.0)
    assert client.get(_hls_url(client)).status_code == 404


# ── the cast HLS (chromecast): a session is per part ────────────────────

def _cast_hls(monkeypatch, state):
    """ffmpeg here and the cast segment session faked, for the cast
    routes: what each segment was asked for (key, index) is recorded"""
    from core.player import hls_cast as H
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: ("libx264", "CPU", [], ""))
    monkeypatch.setattr(T, "has_filter", lambda ff, name: False)
    monkeypatch.setattr(PS, "_probe_cast_media", lambda source: ("hevc", "ac3", 120.0))
    segs = []

    import tempfile
    from pathlib import Path
    td = Path(tempfile.mkdtemp(prefix="ss_test_cs_"))

    def fake_segment(session_key, seg_idx, ffmpeg, source_origin, plan, enc=None, can_tonemap=False):
        segs.append((session_key, seg_idx))
        p = td / f"seg_{seg_idx}.ts"
        p.write_bytes(b"TS%d" % seg_idx)
        return p
    monkeypatch.setattr(H, "get_segment_path", fake_segment)
    return segs


def _cast_token(client, part=None):
    from urllib.parse import parse_qs, urlsplit
    q = f"?part={part}" if part is not None else ""
    body = client.get(f"/api/player/playable/movie/5{q}").get_json()
    assert body["success"], body
    return parse_qs(urlsplit(body["stream_url"]).query)["ct"][0]


def test_two_parts_of_one_item_get_different_cast_sessions(route, monkeypatch):
    """the cast token is minted per part, and part 2 resolved under its
    own token: without the part in the session key it was served part 1's
    segments from part 1's session"""
    client, state, _ = route
    segs = _cast_hls(monkeypatch, state)
    t1, t2 = _cast_token(client, part=1), _cast_token(client, part=2)
    r = client.get(f"/api/player/cast-hls/movie/5/seg/0.ts?ct={t1}")
    assert r.status_code == 200 and r.get_data() == b"TS0"
    r = client.get(f"/api/player/cast-hls/movie/5/seg/0.ts?ct={t2}")
    assert r.status_code == 200 and r.get_data() == b"TS0"
    assert segs[0][0].startswith("cast-hls:1:movie:5:1:")
    assert segs[1][0].startswith("cast-hls:1:movie:5:2:")
    assert segs[0][0] != segs[1][0]
    # the same part again is the same session
    client.get(f"/api/player/cast-hls/movie/5/seg/1.ts?ct={t1}")
    assert segs[2] == (segs[0][0], 1)


# ── a burn the converter can't draw is dropped, never fatal ─────────────

def _plan_with_subs(monkeypatch, subs, burn):
    """_plan_for for an hevc file whose subtitle list is subs, asked to
    burn subs[burn]"""
    import api.player_tracks as PT
    from core.player import transcode as T
    from core.player.playable import Source
    src = Source("file", "video/mp4", path="/x.mkv", duration=120.0,
                 verdict={"verdict": "no"}, extra={},
                 private={"video_codec": "hevc", "audio_codec": "aac", "height": 1080})
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    monkeypatch.setattr(PT, "source_tracks",
                        lambda source: ({"audio": [{"codec": "aac"}], "subtitles": subs,
                                         "chapters": []}, "/x.mkv", "ffmpeg", ("file", "/x.mkv")))
    return PS._plan_for(src, "original", 0, burn)


def test_a_burn_naming_a_text_subtitle_is_dropped_and_said_so(monkeypatch):
    p = _plan_with_subs(monkeypatch,
                        [{"external": False, "kind": "text", "codec": "subrip"}], 0)
    assert p.burn is None
    assert "subtitle burn ignored: not an embedded picture subtitle" in p.reasons
    assert "subtitle burn ignored: not an embedded picture subtitle" in p.public()["reasons"]


def test_a_burn_counted_with_the_sidecars_is_dropped(monkeypatch):
    """the sidecar's place in the longer list names nothing in the file:
    ffmpeg would be handed a subtitle stream that isn't there"""
    subs = [{"external": False, "kind": "text", "codec": "subrip"},
            {"external": True, "kind": "text", "codec": "srt", "path": "/x.en.srt"}]
    p = _plan_with_subs(monkeypatch, subs, 1)
    assert p.burn is None
    assert "subtitle burn ignored: not an embedded picture subtitle" in p.reasons


def test_a_burn_past_the_end_is_dropped(monkeypatch):
    p = _plan_with_subs(monkeypatch,
                        [{"external": False, "kind": "image", "codec": "hdmv_pgs_subtitle"}], 3)
    assert p.burn is None
    assert "subtitle burn ignored: not an embedded picture subtitle" in p.reasons


def test_a_burn_naming_an_embedded_picture_subtitle_is_kept(monkeypatch):
    p = _plan_with_subs(monkeypatch,
                        [{"external": False, "kind": "text", "codec": "subrip"},
                         {"external": False, "kind": "image", "codec": "hdmv_pgs_subtitle"}], 1)
    assert p.burn == 1
    assert p.copy_video is False  # a burn always converts
    assert not any("burn ignored" in r for r in p.reasons)


def test_the_hls_routes_only_convert_what_the_player_plays(route, monkeypatch):
    client, state, _ = route
    _hls(monkeypatch, state)
    assert client.get("/api/player/token-transcode/podcast_episode/5/index.m3u8?ct=x").status_code == 400
    assert client.get("/api/player/token-transcode/podcast_episode/5/seg/0.ts?ct=x").status_code == 400
    # a song only has its sound made at another volume, never the converter's mp4
    assert client.get("/api/player/token-transcode/track/5?ct=x").status_code == 400
    assert client.get("/api/player/token-transcode/track/5/master.m3u8?ct=x").status_code == 400



def test_a_paired_device_keeps_its_declaration_for_the_converter():
    """the android app declares on playable but not on the converter's
    stream: that stream planned by browser rules and copied a 4k av1
    picture to a shield with no av1 decoder (black screen, sound playing).
    the device's last declaration stands in; never another device's, never
    the web player's, and not past the ttl"""
    from flask import Flask, g

    from api import player_stream as PS
    PS._DECLARED.clear()
    app = Flask(__name__)
    with app.test_request_context(
            "/api/player/playable/youtube/x?containers=mp4,mkv&codecs=h264&vcodecs=h264,hevc,vp9&acodecs=aac,opus"):
        g.device = {"id": 7}
        plays = PS._declared_plays()
    assert "av1" not in plays[1] and "opus" in plays[2]
    with app.test_request_context("/api/player/transcode/youtube/x?q=original&t=513.000"):
        g.device = {"id": 7}
        assert PS._declared_plays() == plays
    with app.test_request_context("/api/player/transcode/youtube/x?q=original"):
        g.device = {"id": 8}
        assert PS._declared_plays() is None
    with app.test_request_context("/api/player/transcode/youtube/x?q=original"):
        assert PS._declared_plays() is None          # a browser: browser rules
    PS._DECLARED["7"] = (PS._DECLARED["7"][0] - PS.DECLARED_TTL - 1, plays)
    with app.test_request_context("/api/player/transcode/youtube/x?q=original"):
        g.device = {"id": 7}
        assert PS._declared_plays() is None
    PS._DECLARED.clear()


# ── the profile's languages (core/player/track_choice) ───────────────────

def _spoken(monkeypatch, verdict, pick):
    """a film whose first track isn't the one this profile listens to"""
    import api.player_tracks as TR
    from core.player import transcode as T
    P.resolve("movie", "5").verdict.update(verdict=verdict)
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda *a, **k: ("libx264", "CPU", [], ""))
    monkeypatch.setattr(TR, "start_pick", lambda *a: dict(pick) if pick else None)
    monkeypatch.setattr(TR, "source_tracks", lambda s: None)


ENGLISH = {"audio": 1, "subtitle": None, "burn": None, "audio_language": "en", "subtitle_language": None}


def test_a_file_that_plays_as_it_is_says_which_track_to_turn_to(route, monkeypatch):
    client, _, _app = route
    _spoken(monkeypatch, "yes", ENGLISH)
    body = client.get("/api/player/playable/movie/5?pick=1").get_json()
    assert (body["pick"]["audio"], body["pick"]["made"]) == (1, False)
    assert body["url"] == "/api/player/stream/movie/5", "the device turns to it itself: nothing is converted"
    assert "audio=1" in body["fallback_url"] and "audio=1" in body["stream_fallback_url"]
    # nobody asked, or asked for a track themselves
    assert "pick" not in client.get("/api/player/playable/movie/5").get_json()
    assert client.get("/api/player/playable/movie/5?pick=1&audio=0").get_json()["pick"] is None


def test_a_converted_film_already_has_the_track(route, monkeypatch):
    client, _, _app = route
    _spoken(monkeypatch, "no", {**ENGLISH, "audio": 0, "subtitle": "s2", "burn": 2})
    body = client.get("/api/player/playable/movie/5?pick=1").get_json()
    assert (body["pick"]["made"], body["pick"]["burned"]) == (True, True)
    assert "burn=2" in body["url"] and "burn=2" in body["stream_url"]
    assert "burn" not in body["transcode_url"], "the address other tracks are asked at stays plain"
    _spoken(monkeypatch, "no", ENGLISH)
    body = client.get("/api/player/playable/movie/5?pick=1").get_json()
    assert "audio=1" in body["url"] and body["pick"]["burned"] is False
    _spoken(monkeypatch, "no", None)
    body = client.get("/api/player/playable/movie/5?pick=1").get_json()
    assert body["pick"] is None and "audio=" not in body["url"]


def test_a_film_that_plays_as_it_is_isnt_converted_for_a_few_lines(route, monkeypatch):
    client, _, _app = route
    signs = {**ENGLISH, "burn": 2, "subtitle": "s2", "forced": True}
    _spoken(monkeypatch, "yes", signs)
    pick = client.get("/api/player/playable/movie/5?pick=1").get_json()["pick"]
    assert (pick["burn"], pick["subtitle"]) == (None, "s2")
    _spoken(monkeypatch, "yes", {**signs, "by_hand": True})
    assert client.get("/api/player/playable/movie/5?pick=1").get_json()["pick"]["burn"] == 2, "somebody wants them"
    _spoken(monkeypatch, "no", signs)
    assert client.get("/api/player/playable/movie/5?pick=1").get_json()["pick"]["burned"], "converted anyway"


def test_a_cast_starts_in_the_profiles_language_too(route, monkeypatch):
    client, _, _app = route
    _spoken(monkeypatch, "yes", ENGLISH)
    monkeypatch.setattr(PS, "_probe_cast_media", lambda s: (None, None, 120.0))
    ask = {"item_type": "movie", "item_id": "5"}
    said = client.post("/api/player/cast-token", json=ask).get_json()
    assert "audio=1" in said["stream_path"] and said["transcoded"]
    said = client.post("/api/player/cast-token", json={**ask, "audio": 0}).get_json()
    assert "audio=" not in said["stream_path"]
