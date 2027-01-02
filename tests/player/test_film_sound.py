"""a film's sound for a living room (core/player/film_sound): loud scenes held
down, voices brought up, every film as loud as the last. the web player and the
app do it themselves, the converter does it for a roku."""

from __future__ import annotations

import math
import re
import shutil
import subprocess

import pytest

pytest.importorskip("flask")

from flask import Flask, g  # noqa: E402

import api.player_stream as PS  # noqa: E402
import core.player.playable as P  # noqa: E402
from core.player import film_sound as FS  # noqa: E402
from core.player import hls_cast as H  # noqa: E402
from core.player import hwaccel  # noqa: E402
from core.player import transcode as T  # noqa: E402
from core.player.playable import Source  # noqa: E402

ROKU = ({"h264", "hevc"}, {"aac", "ac3", "eac3"})
HELD = {"target": -18.0, "preamp": 0.0, "prevent_clipping": True}


def _names(chain):
    return [f.partition("=")[0] for f in chain]


# ── how far a film is moved ─────────────────────────────────────────────

def _loud(lufs, peak=-1.0, track=0):
    return {"integrated_lufs": lufs, "true_peak_db": peak, "audio_stream": track}


@pytest.mark.parametrize("loud, db", [
    (_loud(-16.0), -8.0), (_loud(-28.0), 4.0), (_loud(-24.0), 0.0),
    (_loud(-45.0), 10.0),               # very quiet: that's the mix, not a mistake
    (_loud(float("nan")), 0.0), (None, 0.0), ({}, 0.0), (_loud("loud"), 0.0),
])
def test_an_evened_film_goes_where_the_rules_expect_it(loud, db):
    for even in ("on", "night"):
        assert FS.level_db(loud, even, HELD) == db


def test_without_it_a_film_is_levelled_like_the_web_player_does():
    """five under the music, and never up into clipping"""
    assert FS.level_db(_loud(-16.0), "", HELD) == -7.0
    assert FS.level_db(_loud(-28.0, peak=-3.0), "", HELD) == 3.0
    assert FS.level_db(_loud(-28.0, peak=None), "", HELD) == 0.0
    assert FS.level_db(_loud(-28.0, peak=None), "", {**HELD, "prevent_clipping": False}) == 5.0


def test_another_languages_track_has_another_loudness():
    assert FS.level_db(_loud(-16.0), "on", HELD, audio=1) == 0.0
    assert FS.level_db(_loud(-16.0, track=1), "on", HELD, audio=1) == -8.0


# ── what ffmpeg is told ─────────────────────────────────────────────────

def test_nothing_asked_for_is_nothing_done():
    assert FS.filters() == [] and FS.filters(even="loud") == []
    p = T.plan("hevc", "eac3", copyable=ROKU, audio_channels=6, max_audio_channels=6)
    assert p.copy_audio and not T.shaped(p) and "-af" not in T.sound_args(p)


def test_the_level_comes_before_the_rules_and_the_limiter_last():
    chain = FS.filters(even="on", voices=True, level=-3.0, channels=2)
    assert _names(chain) == ["aformat", "pan", "equalizer", "lowshelf", "volume", "acompressor", "alimiter"]
    assert chain[4] == "volume=-3dB"
    # as wide as a browser's and the app's. ffmpeg's own is wider
    assert chain[3] == "lowshelf=f=180:g=-6:w=0.707"
    # nobody knows the channels: no sharing of sides, that would need two
    assert "pan" not in _names(FS.filters(voices=True))
    assert _names(FS.filters(level=2.0, channels=2)) == ["aformat", "volume", "alimiter"]


def test_surround_is_put_on_two_speakers_before_it_is_held_down():
    """added together afterwards it would go over full scale again"""
    chain = FS.filters(even="night", voices=True, channels=6, out=2)
    assert _names(chain) == ["pan", "acompressor", "alimiter"]
    centre = float(re.search(r"([\d.]+)\*FC", chain[0]).group(1))
    side = float(re.search(r"FL=([\d.]+)\*FL", chain[0]).group(1))
    assert 20 * math.log10(centre / side) == pytest.approx(3.0, abs=0.1)
    plain = FS.filters(even="night", channels=6, out=2)[0]
    assert "FL=1.0*FL+0.707*FC" in plain
    # on surround speakers the centre stays one of its own
    assert FS.filters(voices=True, channels=8, out=6)[0].startswith("pan=5.1|FL=0.63*FL|FR=0.63*FR|FC=1.26*FC|")


def test_the_picture_is_copied_and_the_reasons_say_what_was_done():
    p = T.plan("hevc", "aac", copyable=ROKU, audio_channels=6, max_audio_channels=6, even="night", voices=True,
               level=-4.5)
    assert p.copy_video and not p.copy_audio and p.needed and T.shaped(p)
    assert p.reasons == ["loud scenes held down for the night", "voices brought up", "loudness -4.5 dB"]
    cmd = T.command("ffmpeg", "x.mkv", p, 0, ("libx264", "CPU", [], ""))
    assert cmd[cmd.index("-c:v") + 1] == "copy" and "acompressor" in cmd[cmd.index("-af") + 1]
    seg = H.hls_command("ffmpeg", "x.mkv", p, 0, "/tmp/s", enc=hwaccel.CPU, end_seg=2)
    assert seg[seg.index("-af") + 1] == cmd[cmd.index("-af") + 1]
    # the volume is the last word: turned down, it's quieter and not held less
    both = T.sound_args(T.plan("h264", "aac", gain=50, even="on"))
    assert _names(both[both.index("-af") + 1].split(","))[:4] == ["aformat", "acompressor", "alimiter", "volume"]


def test_a_stored_segment_is_never_served_with_another_sound(monkeypatch):
    monkeypatch.setattr(H, "_ffmpeg_build_id", lambda ff: "ffmpeg 8")

    def sig(ch=6, **kw):
        return H.plan_signature("/x.mkv", T.plan("hevc", "aac", copyable=ROKU, audio_channels=ch, **kw), None,
                                False, "ffmpeg")
    every = [sig(), sig(even="on"), sig(even="night"), sig(voices=True), sig(voices=True, ch=2),
             sig(even="on", voices=True), sig(level=-3.0), sig(even="on", level=-3.0)]
    assert len(set(every)) == len(every)


# ── what comes out ──────────────────────────────────────────────────────

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg isn't installed")


def _heard(chain, layout, centre_db, others_db, seconds=3):
    """a voice in the middle and noise around it, one second quiet, one loud, one
    quiet again: how loud the middle of each second is (dB)"""
    def amp(db):
        return 10 ** (db / 20)
    voice = f"{amp(centre_db)}*sin(2*PI*1000*t)"
    around = f"{amp(others_db)}*sin(2*PI*300*t)*between(t,1,2)"
    speakers = {"5.1": [around, around, voice, around, around, around],
                "stereo": [f"{voice}+{around}"] * 2}[layout]
    src = f"aevalsrc=exprs='{'|'.join(speakers)}':c={layout}:s=48000:d={seconds}"
    res = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", src, "-af",
                          ",".join(chain) or "anull", "-f", "f32le", "-ac", "2", "-"],
                         capture_output=True, timeout=60, check=True)
    import array
    a = array.array("f", res.stdout)

    def part(at):
        cut = a[int((at + .45) * 48000) * 2:int((at + .55) * 48000) * 2]
        return 10 * math.log10(sum(v * v for v in cut) / len(cut) + 1e-12), max(abs(v) for v in cut)
    return [part(s) for s in range(seconds)], max(abs(v) for v in a)


@needs_ffmpeg
def test_the_loud_part_comes_down_and_the_voice_comes_up():
    gap = {}
    for even in ("", "on", "night"):
        chain = FS.filters(even=even, channels=6) or FS._speakers(6, 2, False)
        (quiet, loud, _, after), peak = _heard(chain, "5.1", -34, -8, 4)
        gap[even] = loud[0] - quiet[0]
        if even:
            assert quiet[0] > before + 4 and peak <= 0.92
            assert after[0] == pytest.approx(quiet[0], abs=0.5)     # and back up when it's over
        before = quiet[0] if not even else before
    assert gap[""] > gap["on"] + 10 and gap["on"] > gap["night"] + 3


@needs_ffmpeg
def test_one_loud_side_takes_the_other_down_with_it():
    """each side for itself, a bang on the left would pull the picture to the right"""
    src = "aevalsrc=exprs='0.5*sin(2*PI*300*t)*between(t,1,2)|0.02*sin(2*PI*1000*t)':c=stereo:s=48000:d=2"
    res = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", src, "-af",
                          ",".join(FS.filters(even="on", channels=2)), "-f", "f32le", "-"],
                         capture_output=True, timeout=60, check=True)
    import array
    right = array.array("f", res.stdout)[1::2]
    before, during = (max(abs(v) for v in right[int(t * 48000):int((t + .2) * 48000)]) for t in (.6, 1.6))
    # by the louder side. by the average of both it would be 14
    assert 20 * math.log10(before / during) == pytest.approx(16.9, abs=0.7)


@needs_ffmpeg
@pytest.mark.parametrize("layout, channels, more", [("5.1", 6, 5.0), ("stereo", 2, 2.0)])
def test_clear_voices_lift_speech_over_the_rest(layout, channels, more):
    """a voice against the rumble under it, each on its own"""
    def over(chain):
        voice = _heard(chain, layout, -30, -120, 1)[0][0][0]
        rumble = _heard(chain, layout, -120, -30, 2)[0][1][0]
        return voice - rumble
    plain = FS._speakers(channels, 2, False)
    assert over(FS.filters(voices=True, channels=channels)) > over(plain) + more


# ── the addresses ───────────────────────────────────────────────────────

@pytest.fixture()
def route(monkeypatch, tmp_path):
    import api.player_tracks as PT
    import core.permission_store as PSTORE
    import core.video.loudness as VL
    import database.music_database as MDB
    f = tmp_path / "x.bin"
    f.write_bytes(b"0123")
    film = Source("file", "video/x-matroska", path=str(f), duration=120.0, verdict={"verdict": "yes"},
                  private={"video_codec": "h264", "audio_codec": "aac", "height": 1080, "size_bytes": 4})
    monkeypatch.setattr(P, "resolve", lambda *a, **k: film)
    monkeypatch.setattr(T, "ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(T, "encoder", lambda ff: hwaccel.CPU)
    monkeypatch.setattr(T, "has_filter", lambda ff, name: False)
    monkeypatch.setattr(PS, "_probe_cast_media", lambda s: ("h264", "aac", s.duration))
    monkeypatch.setattr(PSTORE, "context_for",
                        lambda db, pid: {"is_admin": pid == 1, "perms": None, "source": "test"})
    monkeypatch.setattr(MDB, "get_database", lambda: object())
    state = {"loud": _loud(-16.0), "asked": [], "made": [], "closed": [], "soon": []}
    monkeypatch.setattr(PT, "source_probe", lambda s: ({"audio": [{"channels": 6}]}, None))
    monkeypatch.setattr(PS, "_video_loudness", lambda s: state["loud"])
    monkeypatch.setattr(PS, "_level_settings", lambda pid: state["asked"].append(pid) or HELD)
    monkeypatch.setattr(VL, "soon", state["soon"].append)

    def segment(**kw):
        state["made"].append(kw)
        out = tmp_path / f"seg_{len(state['made'])}.ts"
        out.write_bytes(b"TS")
        return out
    monkeypatch.setattr(H, "get_segment_path", segment)
    monkeypatch.setattr(H, "close_others", lambda prefix, keep: state["closed"].append(keep))
    app = Flask(__name__)
    app.secret_key = "film-sound-test"

    @app.before_request
    def _admitted_profile():
        g.profile_id = state.get("pid", 1)
    app.register_blueprint(PS.create_blueprint())
    return app.test_client(), state


def test_a_cast_film_sounds_the_way_the_sender_has_it(route, monkeypatch):
    client, state = route
    monkeypatch.setattr(PS, "_cast_needs_transcode", lambda *a, **k: state.get("needs", False))

    def cast(kind="movie", **body):
        return client.post("/api/player/cast-token", json={"item_type": kind, "item_id": "5", "audio": 0, **body}).get_json()

    def asked(said):
        return said["stream_path"].split("&", 1)[1] if "&" in said["stream_path"] else ""
    # nothing asked for: the file as it is
    for body in ({}, {"even": "off", "voices": False}, {"even": ["on"], "voices": "no"}):
        said = cast(**body)
        assert not said["transcoded"] and "/cast-stream/" in said["stream_path"] and asked(said) == ""
    said = cast(even="night", voices=True, level=True)
    assert said["hls"] and "/cast-hls/movie/5/index.m3u8" in said["stream_path"]
    assert asked(said) == "even=night&voices=1&level=1"
    # and its pieces are made that way, the level worked out once
    pieces = [line for line in client.get(said["stream_path"]).get_data(as_text=True).splitlines() if "seg/" in line]
    assert pieces and all("even=night&voices=1&level_db=-8" in p and "level=1" not in p for p in pieces)
    path = pieces[0] if pieces[0].startswith("/") else said["stream_path"].split("index.m3u8")[0] + pieces[0]
    assert client.get(path).data == b"TS"
    plan = state["made"][-1]["plan"]
    assert (plan.even, plan.voices, plan.level) == ("night", True, -8.0)
    # one level for all is no reason to convert a film, and comes along when it is
    assert not cast(level=True)["transcoded"]
    state["needs"] = True
    assert asked(cast(level=True)) == "level=1"
    # only films and shows have this
    state["needs"] = False
    assert not cast("audiobook", even="on", voices=True)["transcoded"]
    # without a converter it plays as it is
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    assert not cast(even="on")["transcoded"]


def test_playable_says_the_converter_can_do_it(route, monkeypatch):
    client, _ = route
    body = client.get("/api/player/playable/movie/5").get_json()
    assert "channels" in body["film_sound"] and body["url"] == "/api/player/stream/movie/5"
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    assert "film_sound" not in client.get("/api/player/playable/movie/5").get_json()


def test_a_film_asked_for_with_it_comes_converted(route):
    client, state = route
    body = client.get("/api/player/playable/movie/5?even=night&voices=1&level=1").get_json()
    assert body["url"].startswith("/api/player/transcode/movie/5?")
    assert body["url"].endswith("&even=night&voices=1&level_db=-8")
    assert body["transcode"]["video"] == "copy" and body["transcode"]["audio"] == "aac"
    # nobody measured it: it plays evened out, only not moved
    state["loud"] = None
    body = client.get("/api/player/playable/movie/5?even=on").get_json()
    assert "&even=on" in body["url"] and "level" not in body["url"]
    assert client.get("/api/player/playable/movie/5?even=loud&voices=0").get_json()["url"].endswith("stream/movie/5")


def test_voices_only_where_they_have_a_speaker(route, monkeypatch):
    """a browser does stereo itself, and a film isn't converted for that"""
    import api.player_tracks as PT
    client, _ = route
    for channels, made in ((6, True), (2, False), (None, False)):
        monkeypatch.setattr(PT, "source_probe", lambda s, n=channels: ({"audio": [{"channels": n}]}, None))
        body = client.get("/api/player/playable/movie/5?voices=surround").get_json()
        assert body["film_sound"] == {"channels": channels}
        assert ("&voices=1" in body["url"]) is made and ("transcode" in body) is made


def test_a_film_nobody_measured_is_looked_at_when_it_starts(route):
    client, state = route
    client.get("/api/player/playable/movie/5")
    assert state["soon"] == []
    state["loud"] = None
    client.get("/api/player/playable/movie/5")
    assert len(state["soon"]) == 1


def _pieces(client, query, state=None):
    state = {} if state is None else state
    address = client.get("/api/player/playable/movie/5").get_json()["stream_transcode_url"]
    base, _, signed = address.partition("?")
    state["address"] = f"{base}/index.m3u8?{signed}"
    r = client.get(f"{state['address']}&{query}")
    assert r.status_code == 200
    return base, [ln for ln in r.get_data(as_text=True).splitlines() if ln.startswith("seg/")]


def test_every_piece_of_a_film_has_the_same_sound(route):
    """a film measured while it plays would jump in the middle: the playlist
    works the level out once and names it in every piece"""
    client, state = route
    base, segments = _pieces(client, "even=on&voices=1&level=1")
    assert len(segments) == 20
    assert all("level_db=-8.0" in s and "even=on" in s and "voices=1" in s and "level=1" not in s for s in segments)
    state["loud"] = _loud(-30.0)
    assert client.get(f"{base}/{segments[3]}").status_code == 200
    plan = state["made"][-1]["plan"]
    assert (plan.even, plan.voices, plan.level, plan.copy_video) == ("on", True, -8.0, True)
    # another sound is another conversion, and the last one stops
    assert client.get(f"{base}/{segments[3].replace('even=on', 'even=night')}").status_code == 200
    a, b = (m["session_key"] for m in state["made"][-2:])
    assert a != b and state["closed"][-1] == b


def test_level_alone_follows_the_listeners_own_loudness(route):
    client, state = route
    _, segments = _pieces(client, "level=1", state)
    assert all("level_db=-7.0" in s for s in segments)
    # of the profile the address was signed for, not whoever's cookie came along
    assert state["asked"][-1] == 1
    state["pid"] = 7
    client.get(state["address"] + "&level=1")
    assert state["asked"][-1] == 1
    _, plain = _pieces(client, "gain=80")
    assert all("level" not in s for s in plain)
