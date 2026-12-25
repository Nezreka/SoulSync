"""the volume, for a player that can't turn its own sound up or down: a
roku's video node only mutes. it asks for the stream at a volume (?gain=,
0 to 150 percent of the file's own), and the converter's HLS makes it: a
film's picture copied, a song or a book without one."""

from __future__ import annotations

import dataclasses
import re
import shutil
import subprocess

import pytest

pytest.importorskip("flask")

from flask import Flask, g  # noqa: E402

import api.player_stream as PS  # noqa: E402
import core.player.playable as P  # noqa: E402
from core.player import hls_cast as H  # noqa: E402
from core.player import hwaccel, volume  # noqa: E402
from core.player import transcode as T  # noqa: E402
from core.player.playable import Source  # noqa: E402

ROKU = ({"h264", "hevc"}, {"aac", "ac3", "eac3"})


# ── the range, and what ffmpeg is told ──────────────────────────────────

@pytest.mark.parametrize("sent, volume_is", [
    ("130", 130), (0, 0), ("0", 0), ("151", 150), ("9999", 150), ("-20", 0),
    (None, 100), ("", 100), ("loud", 100), ("1.3", 100), (float("inf"), 100), (float("nan"), 100),
])
def test_a_volume_is_0_to_150_and_nonsense_is_the_files_own(sent, volume_is):
    assert volume.clamp(sent) == volume_is


def test_louder_is_held_back_at_full_scale_and_quieter_has_nothing_to_hold():
    assert volume.filters(100) == []
    assert volume.filters(40) == ["volume=0.40"]
    louder = volume.filters(130)
    assert louder[0] == "volume=1.30" and louder[1].startswith("alimiter=limit=0.95:")
    # the limiter's own levelling would turn everything up to full scale
    assert "level=0" in louder[1].split(":")


def test_a_film_keeps_its_picture_and_only_its_sound_is_made_again():
    p = T.plan("hevc", "eac3", copyable=ROKU, audio_channels=6, max_audio_channels=6, gain=130)
    assert p.copy_video and not p.copy_audio and p.out_channels == 6
    assert p.reasons == ["EAC3 audio to AAC 5.1", "sound at 130% volume"]
    cmd = T.command("ffmpeg", "x.mkv", p, 0, ("libx264", "CPU", [], ""))
    assert cmd[cmd.index("-c:v") + 1] == "copy" and cmd[cmd.index("-c:a") + 1] == "aac"
    assert cmd[cmd.index("-af") + 1].startswith("volume=1.30,alimiter=")
    seg = H.hls_command("ffmpeg", "x.mkv", p, 0, "/tmp/s", enc=hwaccel.CPU, end_seg=2)
    assert seg[seg.index("-af") + 1] == cmd[cmd.index("-af") + 1]


def test_at_full_volume_nothing_changes():
    p = T.plan("hevc", "eac3", copyable=ROKU, gain=100)
    assert p.copy_audio and p.copy_video and p.reasons == [] and not p.needed
    assert "-af" not in T.command("ffmpeg", "x.mkv", p, 0, ("libx264", "CPU", [], ""))


def test_aac_at_another_volume_says_the_volume_and_no_conversion():
    assert T.plan("h264", "aac", gain=80).reasons == ["sound at 80% volume"]
    # a codec the screen can't play is still named
    assert T.plan("h264", "dts", gain=80).reasons == ["DTS audio to AAC", "sound at 80% volume"]


def test_the_volume_goes_with_audio_sync():
    late = T.plan("h264", "aac", delay_ms=250, gain=50)
    assert T.sound_args(late)[1].startswith("adelay=250:all=1,volume=0.50,")


def test_a_stored_segment_is_never_served_at_another_volume(monkeypatch):
    monkeypatch.setattr(H, "_ffmpeg_build_id", lambda ff: "ffmpeg 8")

    def sig(gain):
        return H.plan_signature("/x.mkv", T.plan("hevc", "aac", copyable=ROKU, gain=gain), None, False, "ffmpeg")
    assert len({sig(100), sig(50), sig(130)}) == 3
    # only the sound of a file is another segment than its picture and sound
    song = T.sound_plan(130)
    with_picture = dataclasses.replace(song, picture=True)
    assert (H.plan_signature("/x.mkv", song, None, False, "ffmpeg")
            != H.plan_signature("/x.mkv", with_picture, None, False, "ffmpeg"))


def test_a_song_has_no_picture_whatever_cover_it_carries():
    p = T.sound_plan(130, 200.0)
    cmd = H.hls_command("ffmpeg", "x.flac", p, 0, "/tmp/s", enc=hwaccel.CPU, end_seg=200)
    assert "0:v:0" not in cmd and "-c:v" not in cmd and "-vn" in cmd
    assert cmd[cmd.index("-b:a") + 1] == "256k"


def test_a_songs_segments_are_short_and_a_books_are_not():
    """a player goes on from the start of a segment: a volume turned in the
    middle of a song repeats 2 seconds at most. a book of 20 hours would be
    36,000 lines that way"""
    assert H.segment_seconds(T.sound_plan(130, 215.4)) == 2
    assert H.segment_seconds(T.sound_plan(130, 3600.0)) == 2
    assert H.segment_seconds(T.sound_plan(130, 3600.5)) == 6
    assert H.segment_seconds(T.sound_plan(130, None)) == 6
    assert H.segment_seconds(T.plan("h264", "aac", gain=130)) == H.SEGMENT_SECONDS == 6


def test_a_session_of_a_song_cuts_where_its_playlist_says(monkeypatch, tmp_path):
    """the playlist, ffmpeg and where the session begins have to agree on how
    long a segment is, or a seek lands somewhere else"""
    ran = []

    class _Made(_Proc):
        def __init__(self, cmd, **_kw):
            super().__init__()
            ran.append(cmd)
    monkeypatch.setattr(H.subprocess, "Popen", _Made)
    for seconds, step in ((215.4, 2), (36000.0, 6)):
        sess = H._start("k", 50, "ffmpeg", "x.flac", T.sound_plan(130, seconds), hwaccel.CPU, False, 0.0)
        try:
            cmd = ran[-1]
            assert float(cmd[cmd.index("-ss") + 1]) == 50 * step == sess.first
            assert float(cmd[cmd.index("-segment_times") + 1].split(",")[0]) == step
            # twenty minutes in one go, whatever a segment is
            assert (sess.end_seg - sess.start_seg) * step == 1200 and sess.sound
        finally:
            sess.close()


def test_a_song_being_made_is_never_paused(monkeypatch, tmp_path):
    """a film's ffmpeg is stopped while it's far ahead of the viewer. a
    song's is done in seconds, and with segments this short the pause came
    within 20 seconds of where it plays"""
    import signal
    monkeypatch.setattr(signal, "SIGSTOP", 19, raising=False)
    monkeypatch.setattr(signal, "SIGCONT", 18, raising=False)
    monkeypatch.setattr(H, "_throttle_enabled", lambda: True)
    film, song = _sitting(tmp_path, "film", 1.0), _sitting(tmp_path, "song", 1.0, sound=True)
    sent = []
    monkeypatch.setattr(H.os, "name", "posix")
    for sess in (film, song):
        sess.proc.send_signal = lambda s, k=sess.key: sent.append((k, s))
        sess.produced_frontier = lambda: 40
        sess.sync_throttle(requested_seg=1)
    monkeypatch.undo()
    assert sent == [("film", 19)] and not song.throttled


# ── the routes ──────────────────────────────────────────────────────────

@pytest.fixture()
def route(monkeypatch, tmp_path):
    """a film, a song and a book, and what each segment was asked for"""
    import core.permission_store as PSTORE
    import database.music_database as MDB
    f = tmp_path / "x.bin"
    f.write_bytes(b"0123")
    film = Source("file", "video/x-matroska", path=str(f), duration=120.0, verdict={"verdict": "yes"},
                  private={"video_codec": "h264", "audio_codec": "aac", "height": 1080})
    song = Source("file", "audio/flac", path=str(f), duration=200.0)
    book = Source("file", "audio/mp4", path=str(f), duration=36000.0)
    asked = []

    def resolve(item_type, item_id, part=None):
        asked.append((item_type, item_id, part))
        return {"movie": film, "track": song, "audiobook": book}[item_type]
    monkeypatch.setattr(P, "resolve", resolve)
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: hwaccel.CPU)
    monkeypatch.setattr(T, "has_filter", lambda ff, name: False)
    monkeypatch.setattr(PS, "_probe_cast_media", lambda s: ("", "", s.duration))
    monkeypatch.setattr(PSTORE, "context_for",
                        lambda db, pid: {"is_admin": pid == 1, "perms": None, "source": "test"})
    monkeypatch.setattr(MDB, "get_database", lambda: object())
    made, closed = [], []

    def segment(**kw):
        made.append(kw)
        out = tmp_path / f"seg_{len(made)}.ts"
        out.write_bytes(b"TS")
        return out
    monkeypatch.setattr(H, "get_segment_path", segment)
    monkeypatch.setattr(H, "close_others", lambda prefix, keep: closed.append((prefix, keep)))
    app = Flask(__name__)
    app.secret_key = "volume-test"

    @app.before_request
    def _admitted_profile():
        g.profile_id = 1
    app.register_blueprint(PS.create_blueprint())
    return app.test_client(), asked, made, closed


def _hls(url, gain):
    path, _, query = url.partition("?")
    return f"{path}/index.m3u8?{query}&gain={gain}"


def test_playable_says_how_loud_this_server_goes(route, monkeypatch):
    client, *_ = route
    for path in ("movie/5", "track/5", "audiobook/5?part=2"):
        body = client.get(f"/api/player/playable/{path}").get_json()
        assert body["gain_max"] == 150 and body["stream_transcode_url"].startswith("/api/player/token-transcode/")
        assert "gain" not in body["stream_url"]
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    for path in ("movie/5", "track/5"):
        body = client.get(f"/api/player/playable/{path}").get_json()
        # no ffmpeg, no volume, and nothing that says there is one
        assert "gain_max" not in body and "stream_transcode_url" not in body


def test_a_film_asked_for_at_a_volume_comes_converted(route):
    client, *_ = route
    body = client.get("/api/player/playable/movie/5?gain=130").get_json()
    assert body["url"].startswith("/api/player/transcode/movie/5?") and body["url"].endswith("&gain=130")
    assert body["transcode"]["video"] == "copy" and body["transcode"]["audio"] == "aac"
    assert body["transcode"]["reasons"] == ["sound at 130% volume"]
    own = client.get("/api/player/playable/movie/5?gain=100").get_json()
    assert own["url"] == "/api/player/stream/movie/5" and "transcode" not in own


def test_every_segment_of_a_film_is_made_at_the_volume(route):
    client, _, made, closed = route
    address = client.get("/api/player/playable/movie/5").get_json()["stream_transcode_url"]
    text = client.get(_hls(address, 130)).get_data(as_text=True)
    segments = [ln for ln in text.splitlines() if ln.startswith("seg/")]
    assert len(segments) == 20 and all("gain=130" in s for s in segments)
    base = address.partition("?")[0]
    assert client.get(f"{base}/{segments[3]}").status_code == 200
    assert made[-1]["plan"].gain == 130 and made[-1]["plan"].copy_video
    # another volume is another conversion, and the last one stops
    assert client.get(f"{base}/{segments[3].replace('gain=130', 'gain=60')}").status_code == 200
    assert made[-1]["session_key"] != made[-2]["session_key"]
    assert closed[-1] == ("token-hls:1:movie:5:", made[-1]["session_key"])


@pytest.mark.parametrize("item, seconds, step", [("track/5", 200.0, 2), ("audiobook/B01?part=2", 36000.0, 6)])
def test_a_song_and_a_book_come_at_a_volume_too(route, item, seconds, step):
    client, asked, made, _ = route
    address = client.get(f"/api/player/playable/{item}").get_json()["stream_transcode_url"]
    r = client.get(_hls(address, 70))
    assert r.status_code == 200 and r.headers["Content-Type"].startswith("application/x-mpegURL")
    lines = r.get_data(as_text=True).splitlines()
    segments = [ln for ln in lines if ln.startswith("seg/")]
    total = sum(float(ln[8:-1]) for ln in lines if ln.startswith("#EXTINF:"))
    assert total == pytest.approx(seconds, abs=0.01)
    assert f"#EXT-X-TARGETDURATION:{step}" in lines and len(segments) == seconds / step
    asked.clear()
    base = address.partition("?")[0]
    assert client.get(f"{base}/{segments[0]}").status_code == 200
    plan = made[-1]["plan"]
    assert (plan.gain, plan.picture, plan.seconds) == (70, False, seconds)
    assert H.segment_seconds(plan) == step
    # the part the address was signed for, not the first one
    assert asked[-1][2] == ("2" if "part" in item else None)


def test_a_songs_address_opens_no_other_song(route):
    client, *_ = route
    address = client.get("/api/player/playable/track/5").get_json()["stream_transcode_url"]
    assert client.get(_hls(address.replace("/track/5", "/track/6"), 70)).status_code == 401
    assert client.get(_hls("/api/player/token-transcode/track/5?", 70)).status_code == 401
    seg = address.replace("/track/5?", "/track/6/seg/0.ts?")
    assert client.get(seg).status_code == 401


def test_a_songs_last_moment_is_no_segment_of_its_own(route, monkeypatch):
    client, *_ = route
    address = client.get("/api/player/playable/track/5").get_json()["stream_transcode_url"]
    for seconds, count in ((26.05, 13), (24.2, 13), (3.0, 2), (0.1, 1), (3600.1, 1800), (3601.9, 601)):
        monkeypatch.setattr(PS, "_probe_cast_media", lambda s, d=seconds: ("", "", d))
        text = client.get(_hls(address, 70)).get_data(as_text=True)
        assert text.count("seg/") == count, seconds
    monkeypatch.setattr(PS, "_probe_cast_media", lambda s: ("", "", None))
    assert client.get(_hls(address, 70)).status_code == 404


# ── its equalizer and an even loudness, made here too ───────────────────

@pytest.mark.parametrize("sent, curve", [
    ("6,4,0,0,0", (6.0, 4.0, 0.0, 0.0, 0.0)), ("-2.5, 0,1,0,20", (-2.5, 0.0, 1.0, 0.0, 12.0)),
    ("0,0,0,0,0", ()), ("6,4", ()), ("a,b,c,d,e", ()), ("nan,0,0,0,1", ()), ("", ()), (None, ()),
])
def test_a_curve_is_five_bands_and_nonsense_is_flat(sent, curve):
    assert volume.curve(sent) == curve


def test_a_boost_takes_the_rest_down_so_nothing_goes_over():
    """like the web player's equalizer: the most a band goes up, everything goes down first"""
    made = volume.filters(100, eq=(6.0, 0.0, 0.0, 0.0, -3.0))
    assert made[0] == "volume=-6.0dB"
    assert [m.split(":")[0] for m in made[1:]] == ["equalizer=f=60", "equalizer=f=14000"]
    assert volume.filters(100, eq=(-4.0, 0, 0, 0, 0))[0].startswith("equalizer=f=60:")
    # its level comes after its curve, and only what goes up is held back
    assert volume.filters(100, level=-7.25) == ["volume=-7.25dB"]
    assert [m.partition("=")[0] for m in volume.filters(50, level=3.0)] == ["volume", "volume", "alimiter"]


def test_a_stored_song_is_never_served_with_another_curve_or_level(monkeypatch):
    monkeypatch.setattr(H, "_ffmpeg_build_id", lambda ff: "ffmpeg 8")

    def sig(**kw):
        return H.plan_signature("/x.flac", T.sound_plan(100, 200.0, **kw), None, False, "ffmpeg")
    assert len({sig(), sig(eq=(6.0, 0, 0, 0, 0)), sig(eq=(5.0, 0, 0, 0, 0)), sig(level=-3.0), sig(level=-4.0)}) == 5


def _song(client, query):
    address = client.get("/api/player/playable/track/5").get_json()["stream_transcode_url"]
    base, _, signed = address.partition("?")
    text = client.get(f"{base}/index.m3u8?{signed}&{query}").get_data(as_text=True)
    return base, [ln for ln in text.splitlines() if ln.startswith("seg/")]


def test_only_a_song_is_offered_a_curve_and_an_even_loudness(route, monkeypatch):
    client, *_ = route
    song = client.get("/api/player/playable/track/5").get_json()
    assert song["eq_bands"] == [60, 230, 910, 3600, 14000] and song["levels"] is True
    for other in ("movie/5", "audiobook/5?part=2"):
        body = client.get(f"/api/player/playable/{other}").get_json()
        assert "eq_bands" not in body and "levels" not in body
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    assert "eq_bands" not in client.get("/api/player/playable/track/5").get_json()


def test_every_piece_of_a_song_has_the_curve_and_the_same_level(route, monkeypatch):
    client, _, made, _ = route
    loud = {"track_gain": -8.0, "track_peak": 1.0, "reference_lufs": -18.0}
    monkeypatch.setattr(PS, "_track_loudness", lambda *a, **k: loud)
    monkeypatch.setattr(PS, "_level_settings", lambda pid: {"mode": "smart", "target": -16.0, "preamp": 0.0,
                                                           "prevent_clipping": True})
    base, segments = _song(client, "eq=6,4,0,0,0&level=1")
    assert all("level_db=-6.0" in s and "level=1" not in s for s in segments)
    # measured again in the middle of the song: this play keeps its level
    loud["track_gain"] = 2.0
    assert client.get(f"{base}/{segments[4]}").status_code == 200
    plan = made[-1]["plan"]
    assert (plan.eq, plan.level, plan.gain) == ((6.0, 4.0, 0.0, 0.0, 0.0), -6.0, 100)
    # another curve is another conversion
    assert client.get(f"{base}/{segments[4].replace('eq=6', 'eq=5')}").status_code == 200
    assert made[-1]["session_key"] != made[-2]["session_key"]


def test_a_film_and_a_book_have_no_curve(route):
    client, _, made, _ = route
    address = client.get("/api/player/playable/movie/5").get_json()["stream_transcode_url"]
    base, _, signed = address.partition("?")
    assert client.get(f"{base}/seg/0.ts?{signed}&eq=6,4,0,0,0&level_db=5").status_code == 200
    assert (made[-1]["plan"].eq, made[-1]["plan"].level) == ((), 0.0)


# ── songs have their own room ───────────────────────────────────────────

class _Proc:
    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


def _sitting(tmp_path, key, used, **kw):
    out = tmp_path / key
    out.mkdir()
    return H._HlsSession(key=key, start_seg=0, out_dir=str(out), proc=_Proc(),
                         err_path=out / "log", last_access=used, **kw)


def test_a_song_never_takes_a_films_place_nor_a_film_a_songs(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "_max_sessions", lambda: 2)
    monkeypatch.setattr(H, "LIGHT_SESSIONS", 2)
    here = {k: _sitting(tmp_path, k, used, sound=k.startswith("song"))
            for k, used in (("film1", 1.0), ("film2", 2.0), ("song1", 0.5), ("song2", 3.0))}
    monkeypatch.setattr(H, "_sessions", dict(here))
    assert H.watching_sessions() == 2
    with H._lock:
        H._make_room_locked(light=True)
    assert sorted(H._sessions) == ["film1", "film2", "song2"]
    with H._lock:
        H._make_room_locked()
    assert sorted(H._sessions) == ["film2", "song2"]
    # a preview still can't have a watched slot, however many songs play
    monkeypatch.setattr(H, "_sessions", {k: _sitting(tmp_path, f"{k}-b", 1.0) for k in ("film1", "film2")})
    with H._lock:
        assert H._room_for_preview_locked("new") is False
        with pytest.raises(H.Busy):
            H._make_room_locked(preview=True)


def test_a_film_at_a_volume_takes_no_converter_slot(tmp_path, monkeypatch, route):
    """its picture is copied and only the sound is made, like a song's. it
    used to play as it is: four rokus at 80% volume would leave no slot for
    someone whose film really is converted, or end each other's streams"""
    monkeypatch.setattr(H, "_max_sessions", lambda: 1)
    monkeypatch.setattr(H, "_sessions", {
        **{f"quiet{n}": _sitting(tmp_path, f"quiet{n}", 1.0, copy=True) for n in range(4)},
        "converted": _sitting(tmp_path, "converted", 2.0)})
    with H._lock:
        H._make_room_locked(light=True)
        assert len(H._sessions) == 5
        assert H._room_for_preview_locked("new") is False
        H._make_room_locked()
        assert sorted(H._sessions) == ["quiet0", "quiet1", "quiet2", "quiet3"]
        # with nothing converted a preview has the slot to itself
        assert H._room_for_preview_locked("new") is True
    H._sessions["converted"] = _sitting(tmp_path, "again", 2.0)
    monkeypatch.setattr(hwaccel, "status", lambda ff: {"slots": 1})
    client, *_ = route
    with client.application.test_request_context():
        said = PS._converting_status().get_json()
    assert said["hls_in_use"] == 1


# ── on real ffmpeg ──────────────────────────────────────────────────────

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
real = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="needs ffmpeg and ffprobe")


def _ff(*args):
    run = subprocess.run([FFMPEG, "-y", "-hide_banner", "-nostdin", *map(str, args)],
                         capture_output=True, timeout=120)
    assert run.returncode == 0, run.stderr[-600:]
    return run.stderr.decode("utf-8", "replace")


def _loud(path):
    """(mean, peak) in dB"""
    said = _ff("-i", path, "-af", "volumedetect", "-f", "null", "-")
    return tuple(float(re.search(rf"{w}_volume: (-?[\d.]+) dB", said).group(1)) for w in ("mean", "max"))


def _made(tmp_path, monkeypatch, src, gain, segments, seconds=None):
    monkeypatch.setattr(H, "_sessions", {})
    monkeypatch.setattr(H, "_segment_cache_cap_bytes", lambda: 0)
    plan = T.sound_plan(gain, seconds)
    out = tmp_path / f"at{gain}.ts"
    try:
        with open(out, "wb") as f:
            for k in segments:
                data = H.get_segment_bytes(f"song:{gain}", k, FFMPEG, str(src), plan, enc=hwaccel.CPU)
                assert data and data[0] == 0x47, k  # mpeg-ts
                f.write(data)
    finally:
        H.close_all()
    return out


@real
@pytest.mark.parametrize("channels", [1, 2])
def test_a_song_really_gets_quieter_and_louder(tmp_path, monkeypatch, channels):
    """a 96 kHz flac with a cover, in one channel (an old record, most
    audiobooks) and in two: at 50% it's 6 dB down, at 150% 3.5 dB up and
    never over full scale"""
    cover, src = tmp_path / "c.png", tmp_path / "s.flac"
    _ff("-f", "lavfi", "-i", "color=red:size=64x64", "-frames:v", "1", cover)
    _ff("-f", "lavfi", "-i", "sine=frequency=440:duration=14:sample_rate=96000", "-i", cover,
        "-map", "0:a", "-map", "1:v", "-af", "volume=12dB", "-ac", channels,
        "-c:v", "png", "-disposition:v", "attached_pic", src)
    own, _peak = _loud(src)
    quiet, _ = _loud(_made(tmp_path, monkeypatch, src, 50, range(7), 14.0))
    louder, peak = _loud(_made(tmp_path, monkeypatch, src, 150, range(7), 14.0))
    assert quiet - own == pytest.approx(-6.0, abs=0.6)
    assert louder - own == pytest.approx(3.5, abs=0.6) and peak <= 0.0
    info = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_name,sample_rate,channels",
                           "-of", "csv=p=0", str(tmp_path / "at50.ts")], capture_output=True, timeout=60).stdout.decode()
    assert info.split()[0].strip(",") == f"aac,48000,{channels}" and "png" not in info


@real
def test_a_film_in_one_channel_keeps_its_level(tmp_path):
    """an old film's mono sound at 110%: 0.8 dB up. made stereo on the way
    it came out 2 dB down"""
    src, out = tmp_path / "f.mkv", tmp_path / "o.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=4", "-f", "lavfi", "-i",
        "sine=frequency=440:duration=4", "-af", "volume=6dB", "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a", "ac3", "-ac", "1", src)
    p = T.plan("h264", "ac3", copyable=ROKU, audio_channels=1, max_audio_channels=6, gain=110)
    cmd = T.command(FFMPEG, str(src), p, 0, hwaccel.CPU)
    assert subprocess.run(cmd[:-1] + [str(out)], capture_output=True, timeout=120).returncode == 0
    assert _loud(out)[0] - _loud(src)[0] == pytest.approx(0.8, abs=0.5)


@real
def test_a_song_already_at_full_scale_is_held_back(tmp_path, monkeypatch):
    src = tmp_path / "loud.flac"
    _ff("-f", "lavfi", "-i", "sine=frequency=300:duration=7", "-af", "volume=18dB", src)
    assert _loud(src)[1] > -0.5
    _, peak = _loud(_made(tmp_path, monkeypatch, src, 150, range(4), 7.0))
    assert peak <= 0.0


@real
def test_a_file_shorter_than_it_says_plays_to_the_end_of_its_playlist(tmp_path, monkeypatch):
    """an old mp3's length is a guess: the segments past its real end are
    silent ones, not an error the player stops on"""
    src = tmp_path / "s.mp3"
    _ff("-f", "lavfi", "-i", "sine=frequency=440:duration=8", src)
    out = _made(tmp_path, monkeypatch, src, 80, range(12), 23.0)
    assert out.stat().st_size > 0


@real
def test_a_seek_into_a_song_starts_where_it_should(tmp_path, monkeypatch):
    src = tmp_path / "s.flac"
    _ff("-f", "lavfi", "-i", "sine=frequency=440:duration=40", src)
    out = _made(tmp_path, monkeypatch, src, 120, [12], 40.0)
    first = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "packet=pts_time", "-of", "csv=p=0",
                            "-read_intervals", "%+#1", str(out)], capture_output=True, timeout=60).stdout.decode()
    assert float(first.split()[0].strip(",")) == pytest.approx(24.0, abs=0.1)


@real
def test_a_curve_really_lifts_the_bass_against_the_rest(tmp_path, monkeypatch):
    """bass boost: 60 Hz stays where it was, 5 kHz goes 6 dB down, and
    nothing goes over full scale"""
    for hz, change in ((60, 0.0), (5000, -6.0)):
        src = tmp_path / f"{hz}.flac"
        _ff("-f", "lavfi", "-i", f"sine=frequency={hz}:duration=8:sample_rate=48000", "-af", "volume=15dB", src)
        out = tmp_path / f"{hz}.ts"
        cmd = ["-i", src, *T.sound_args(T.sound_plan(100, 8.0, eq=(6.0, 0, 0, 0, 0))), "-vn", out]
        _ff(*cmd)
        own, made = _loud(src), _loud(out)
        assert made[0] - own[0] == pytest.approx(change, abs=0.7), hz
        assert made[1] <= 0.0
