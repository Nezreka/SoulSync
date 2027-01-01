"""songs a browser can't play, converted once and kept (core/player/song_convert.py),
and the player's routes that hand them out (api/player_stream.py).

the plan is tested as plain data; everything else runs real ffmpeg on tiny
real files (alac, 24-bit alac, aiff, wma, opus in .mka) next to an aac .m4a
and an mp3 that must never be converted. skipped without ffmpeg."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time

import pytest
from flask import Flask

from core.player import playable as P
from core.player import song_convert as SC
from core.player.playable import Source

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
real = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="needs ffmpeg and ffprobe")

SECONDS = 3.0


# ── the plan, as data ─────────────────────────────────────────────────────

def F(codec, bits=16, rate=44100):
    return SC.Facts(codec=codec, bits=bits, rate=rate, channels=2, duration=SECONDS)


@pytest.mark.parametrize("ext,facts,target,copy,bits", [
    # never touched
    (".mp3", None, None, False, 0),
    (".flac", None, None, False, 0),
    (".ogg", None, None, False, 0),
    (".opus", None, None, False, 0),
    (".wav", F("pcm_s16le", 16), None, False, 0),
    # a 24 bit wav fails in some browsers (#2417): its lossless copy
    (".wav", F("pcm_s24le", 24), "flac", False, 24),
    (".aac", None, None, False, 0),
    (".m4a", F("aac"), None, False, 0),
    (".m4a", F("mp3"), None, False, 0),
    (".mp4", F("flac", 24), None, False, 0),
    # lossless to flac, at the source's depth
    (".m4a", F("alac", 16), "flac", False, 16),
    (".m4a", F("alac", 24, 96000), "flac", False, 24),
    (".aiff", F("pcm_s16be", 16), "flac", False, 16),
    (".aif", F("pcm_s24be", 24), "flac", False, 24),
    (".aiff", F("pcm_f32be", 32), "flac", False, 24),
    (".ape", F("ape", 16), "flac", False, 16),
    (".wv", F("wavpack", 24), "flac", False, 24),
    (".wma", F("wmalossless", 16), "flac", False, 16),
    (".dsf", F("dsd_lsbf_planar", 0, 352800), "flac", False, 24),
    # the right audio in a box a browser doesn't open: copied, not encoded
    (".mka", F("opus"), "ogg", True, 0),
    (".mka", F("flac", 24), "flac", True, 0),
    (".caf", F("aac"), "m4a", True, 0),
    # lossy a browser can't play: aac
    (".wma", F("wmav2"), "m4a", False, 0),
    (".mpc", F("musepack8"), "m4a", False, 0),
    # unreadable: named by its extension, or played as it is
    (".aiff", None, "flac", False, 24),
    (".wma", None, "m4a", False, 0),
    (".m4a", None, None, False, 0),
    (".xyz", None, None, False, 0),
])
def test_the_plan_goes_by_the_real_codec(ext, facts, target, copy, bits):
    p = SC.plan_from(ext, facts)
    assert p.target == target
    if target:
        assert p.copy is copy
        if not copy and target == "flac":
            assert p.bits == bits


def test_names_people_see():
    p = SC.plan_from(".m4a", F("alac"))
    assert p.public(False) == {"from": "ALAC", "to": "FLAC", "ready": False}
    assert SC.plan_from(".aiff", F("pcm_s24be", 24)).source == "AIFF"
    assert SC.plan_from(".wma", F("wmav2")).public(True) == {"from": "WMA", "to": "AAC", "ready": True}
    assert SC.plan_from(".dsf", F("dsd_lsbf_planar", 0)).rate == SC.DSD_RATE


def test_the_command_keeps_depth_and_drops_pictures():
    cmd = SC.command("ffmpeg", "in.m4a", "out.part", SC.plan_from(".m4a", F("alac", 24)))
    assert cmd[cmd.index("-c:a") + 1] == "flac"
    assert cmd[cmd.index("-sample_fmt") + 1] == "s32" and "24" in cmd
    assert "-vn" in cmd and cmd[cmd.index("-map") + 1] == "0:a:0"
    assert cmd[-3:] == ["-f", "flac", "out.part"]
    lossy = SC.command("ffmpeg", "in.wma", "out.part", SC.plan_from(".wma", F("wmav2")))
    assert "+faststart" in lossy and lossy[lossy.index("-b:a") + 1] == "256k"
    copied = SC.command("ffmpeg", "in.mka", "out.part", SC.plan_from(".mka", F("opus")))
    assert copied[copied.index("-c:a") + 1] == "copy" and copied[-2] == "ogg"


# ── real files ────────────────────────────────────────────────────────────

def _make(path, *args, rate=44100):
    p = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"sine=frequency=440:duration={SECONDS}:sample_rate={rate}", "-ac", "2", *args,
                        str(path)], capture_output=True, timeout=120)
    if p.returncode != 0:
        pytest.skip("this ffmpeg can't make the test file: " + p.stderr.decode("utf-8", "replace")[-200:])
    return str(path)


def _probe(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries",
                          "stream=codec_name,sample_rate,bits_per_raw_sample,bits_per_sample,channels"
                          ":format=duration,format_name", "-of", "json", str(path)],
                         capture_output=True, text=True, timeout=60).stdout
    data = json.loads(out)
    s = data["streams"][0]
    return {"codec": s["codec_name"], "rate": int(s["sample_rate"]),
            "bits": int(s.get("bits_per_raw_sample") or s.get("bits_per_sample") or 0),
            "duration": float(data["format"]["duration"]), "format": data["format"]["format_name"]}


@pytest.fixture(scope="module")
def songs(tmp_path_factory):
    if not (FFMPEG and FFPROBE):
        pytest.skip("needs ffmpeg and ffprobe")
    d = tmp_path_factory.mktemp("songs")
    return {
        "alac": _make(d / "alac.m4a", "-c:a", "alac", "-sample_fmt", "s16p"),
        "alac24": _make(d / "alac24.m4a", "-c:a", "alac", "-sample_fmt", "s32p", rate=96000),
        "aiff": _make(d / "song.aiff", "-c:a", "pcm_s24be"),
        "aiff32": _make(d / "s32.aiff", "-c:a", "pcm_s32be", rate=48000),
        "wma": _make(d / "song.wma", "-c:a", "wmav2", "-b:a", "128k"),
        "opus_mka": _make(d / "song.mka", "-c:a", "libopus", "-b:a", "96k", rate=48000),
        "aac": _make(d / "aac.m4a", "-c:a", "aac", "-b:a", "128k"),
        "mp3": _make(d / "song.mp3", "-c:a", "libmp3lame", "-b:a", "128k"),
    }


@pytest.fixture
def cache(tmp_path, monkeypatch):
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: FFMPEG)
    SC.set_root(tmp_path / "cache")
    runs = []
    real_command = SC.command

    def counted(*a, **k):
        runs.append(a[1])
        return real_command(*a, **k)

    monkeypatch.setattr(SC, "command", counted)
    yield runs
    SC.set_root(None)


def _copy(songs, name, tmp_path):
    src = songs[name]
    dst = tmp_path / ("src-" + os.path.basename(src))
    shutil.copyfile(src, dst)
    return str(dst)


@real
def test_only_what_a_browser_cant_play_is_converted(songs, cache):
    for name in ("aac", "mp3"):
        assert not SC.look(songs[name]).plan.needed, name
    assert SC.look(songs["alac"]).plan.target == "flac"
    assert SC.look(songs["aiff"]).plan.target == "flac"
    assert SC.look(songs["wma"]).plan.target == "m4a"
    assert SC.look(songs["opus_mka"]).plan == SC.Plan("ogg", "Opus", copy=True)
    # mp3 and aac never reach ffmpeg at all
    assert SC.for_browser(songs["mp3"]) == (songs["mp3"], None)
    assert SC.for_browser(songs["aac"]) == (songs["aac"], None)
    assert cache == []


@real
@pytest.mark.parametrize("name,codec,rate,bits", [
    ("alac", "flac", 44100, 16),
    ("alac24", "flac", 96000, 24),
    ("aiff", "flac", 44100, 24),
    # 32 bit has no browser-safe flac: 24
    ("aiff32", "flac", 48000, 24),
    ("wma", "aac", 44100, 0),
    ("opus_mka", "opus", 48000, 0),
])
def test_the_converted_file_is_real_and_as_long(songs, cache, name, codec, rate, bits):
    song = SC.look(songs[name])
    out = SC.ready_path(song, wait=120)
    assert out.is_file() and out.parent.parent == SC.root()
    got = _probe(out)
    assert got["codec"] == codec and got["rate"] == rate
    if bits:
        assert got["bits"] == bits
    assert abs(got["duration"] - SECONDS) < 0.1, got
    # never written beside the source
    assert sorted(os.listdir(os.path.dirname(songs[name]))) == sorted(os.path.basename(p) for p in songs.values())


@real
def test_a_second_play_reuses_the_copy(songs, cache):
    first = SC.ready_path(SC.look(songs["alac"]), wait=120)
    again = SC.ready_path(SC.look(songs["alac"]), wait=120)
    assert first == again and len(cache) == 1


@real
def test_a_file_is_probed_once(songs, cache, monkeypatch):
    calls = []
    real_probe = SC.probe
    monkeypatch.setattr(SC, "probe", lambda fp, path: calls.append(path) or real_probe(fp, path))
    SC.look(songs["alac"])
    SC.look(songs["alac"])
    assert len(calls) == 1
    # remembered across a restart too (the index, not just memory)
    SC._memo.clear()
    assert SC.look(songs["alac"]).plan.target == "flac" and len(calls) == 1


@real
def test_an_edited_file_is_converted_again(songs, cache, tmp_path):
    src = _copy(songs, "alac", tmp_path)
    old = SC.ready_path(SC.look(src), wait=120)
    # a re-tag or a new rip: new bytes, new time
    _make(src, "-c:a", "alac", "-sample_fmt", "s32p", rate=48000)
    st = os.stat(src)
    os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    song = SC.look(src)
    assert not song.ready
    new = SC.ready_path(song, wait=120)
    assert new != old and not old.exists()
    assert _probe(new)["rate"] == 48000 and len(cache) == 2


@real
def test_two_plays_at_once_convert_once(songs, cache, monkeypatch):
    # slow the one conversion down so the others arrive while it runs
    real_run = subprocess.run

    def slow(*a, **k):
        time.sleep(0.5)
        return real_run(*a, **k)

    monkeypatch.setattr(SC.subprocess, "run", slow)
    got, errors = [], []

    def play():
        try:
            got.append(SC.ready_path(SC.look(songs["aiff"]), wait=120))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=play) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors and len(got) == 5 and len(set(got)) == 1
    assert len(cache) == 1


@real
def test_a_song_is_read_ahead_in_big_pieces(songs, cache, tmp_path, monkeypatch):
    """a busy drive makes every small read wait in line"""
    read, real = [], SC._read_ahead

    def noted(path, stop):
        read.append((path, stop.is_set()))
        real(path, stop)
    monkeypatch.setattr(SC, "_read_ahead", noted)
    src = _copy(songs, "alac", tmp_path)
    SC.ready_path(SC.look(str(src)))
    assert read == [(str(src), False)]

    # it goes through the whole file, and stops when ffmpeg is done with it
    big = tmp_path / "big.flac"
    big.write_bytes(b"x" * 1000)
    monkeypatch.setattr(SC, "PIECE", 100)

    class Counted(threading.Event):
        asked = 0

        def is_set(self):
            self.asked += 1
            return super().is_set()
    stop = Counted()
    real(str(big), stop)
    assert stop.asked == 11
    stop, stop.asked = Counted(), 0
    stop.set()
    real(str(big), stop)
    assert stop.asked == 1
    # a file that's gone is ffmpeg's to report
    real(str(tmp_path / "gone.flac"), threading.Event())


def test_a_failed_conversion_says_so_and_isnt_hammered(songs, cache, tmp_path):
    bad = tmp_path / "broken.aiff"
    bad.write_bytes(b"FORM" + os.urandom(2000))
    song = SC.look(str(bad))
    assert song.plan.target == "flac"
    with pytest.raises(SC.Failed):
        SC.ready_path(song, wait=60)
    with pytest.raises(SC.Failed):
        SC.ready_path(song, wait=60)
    assert len(cache) == 1
    assert not any(p.name.endswith(".part") for p in SC.root().rglob("*"))


def test_no_ffmpeg_is_said_out_loud(tmp_path, monkeypatch):
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    SC.set_root(tmp_path / "cache")
    try:
        f = tmp_path / "x.aiff"
        f.write_bytes(b"x" * 100)
        song = SC.look(str(f))
        assert song.plan.target == "flac"
        with pytest.raises(SC.Failed) as e:
            SC.ready_path(song, wait=1)
        assert "ffmpeg" in str(e.value)
    finally:
        SC.set_root(None)


# ── keeping it under its size ────────────────────────────────────────────

def _fill(n, size):
    made = []
    now = time.time()
    for i in range(n):
        key = f"{i:02d}" + "a" * 38
        f = SC.root() / key[:2] / f"{key}.flac"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * size)
        # i=0 played longest ago
        os.utime(f, (now - 1000 + i, now - 1000 + i))
        made.append(f)
    return made


def test_eviction_keeps_it_under_the_cap_oldest_first(tmp_path):
    SC.set_root(tmp_path / "cache")
    try:
        files = _fill(10, 1000)
        assert SC.usage()["bytes"] == 10_000 and SC.usage()["songs"] == 10
        gone = SC.evict(cap=4500)
        assert gone == 6
        assert [f.exists() for f in files] == [False] * 6 + [True] * 4
        assert SC.usage()["bytes"] <= 4500
        # the song just made stays even when it's the oldest
        more = _fill(3, 1000)
        SC.evict(cap=1500, keep=more[0])
        assert more[0].exists()
        assert SC.usage()["bytes"] <= 2000
        # a half-written one is left alone unless a crash left it a day ago
        part = SC.root() / "zz" / "zz.flac.1.2.part"
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(b"x" * 5000)
        SC.evict(cap=0)
        assert part.exists() and SC.usage()["songs"] == 0
        old = time.time() - 90000
        os.utime(part, (old, old))
        SC.evict(cap=0)
        assert not part.exists()
    finally:
        SC.set_root(None)


def test_playing_a_song_moves_it_to_the_back(tmp_path):
    SC.set_root(tmp_path / "cache")
    try:
        files = _fill(3, 1000)
        SC.touch(files[0])
        SC.evict(cap=2000)
        assert files[0].exists() and not files[1].exists() and files[2].exists()
    finally:
        SC.set_root(None)


class FakeConfig:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


def test_the_size_setting(tmp_path, monkeypatch):
    import core.settings as cs
    fake = FakeConfig()
    monkeypatch.setattr(cs, "config_manager", fake)
    SC.set_root(tmp_path / "cache")
    try:
        assert SC.cap_gb() == 5 and SC.cap_bytes() == 5 * 1024 ** 3
        assert SC.save_cap_gb(20) == 20 and fake.data["player.song_cache"] == {"gb": 20}
        for bad in (0, 501, "lots", None):
            with pytest.raises(ValueError):
                SC.save_cap_gb(bad)
        fake.data["player.song_cache"] = {"gb": "junk"}
        assert SC.cap_gb() == 5
        fake.data["player.song_cache"] = {"gb": 99999}
        assert SC.cap_gb() == 500
    finally:
        SC.set_root(None)


def test_the_cache_lives_beside_the_databases_never_in_temp(monkeypatch, tmp_path):
    SC.set_root(None)
    monkeypatch.delenv("SOULSYNC_SONG_CACHE_DIR", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "music_library.db"))
    assert SC.root() == tmp_path / "data" / "player-cache" / "songs"
    monkeypatch.setenv("SOULSYNC_SONG_CACHE_DIR", str(tmp_path / "elsewhere"))
    assert SC.root() == tmp_path / "elsewhere"


# ── the routes ───────────────────────────────────────────────────────────

@pytest.fixture
def client(songs, cache, monkeypatch):
    import api.player_stream as S
    sources = {name: Source("file", "audio/mp4", path=path, duration=SECONDS,
                            private={"file_id": None, "track_id": 1})
               for name, path in songs.items()}

    def fake(item_type, item_id, part=None):
        return sources[item_id]

    monkeypatch.setattr(P, "resolve", fake)
    app = Flask(__name__)
    app.secret_key = "test"

    @app.before_request
    def _admitted_profile():
        # the admitted caller: the real gates have put its profile on g
        # before the view runs (cast-token mints for that profile, and
        # refuses when there is none)
        from flask import g
        g.profile_id = 1

    app.register_blueprint(S.create_blueprint())
    return app.test_client()


@real
def test_playable_offers_the_converted_copy_only_when_needed(client):
    body = client.get("/api/player/playable/track/alac").get_json()
    assert body["url"] == "/api/player/stream/track/alac?convert=1"
    assert body["mime"] == "audio/flac"
    assert body["converted"]["from"] == "ALAC" and body["converted"]["to"] == "FLAC"
    for name in ("aac", "mp3"):
        plain = client.get(f"/api/player/playable/track/{name}").get_json()
        assert plain["url"] == f"/api/player/stream/track/{name}" and "converted" not in plain
    # the first ask started it in the background: a later one finds it ready
    deadline = time.time() + 60
    while time.time() < deadline:
        if client.get("/api/player/playable/track/alac").get_json()["converted"]["ready"]:
            break
        time.sleep(0.2)
    else:
        raise AssertionError("never got ready")


@real
def test_the_converted_copy_is_served_with_ranges(client, songs):
    whole = client.get("/api/player/stream/track/alac?convert=1")
    assert whole.status_code == 200 and whole.headers["Content-Type"].startswith("audio/flac")
    assert whole.data[:4] == b"fLaC"
    part = client.get("/api/player/stream/track/alac?convert=1", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.data == whole.data[100:200]
    assert part.headers["Content-Range"].endswith(f"/{len(whole.data)}")
    # a HEAD (the player getting the next song ready) converts without the bytes
    head = client.head("/api/player/stream/track/aiff?convert=1")
    assert head.status_code == 200 and head.data == b""
    assert SC.look(songs["aiff"]).ready


@real
def test_music_apps_and_the_plain_stream_still_get_the_file(client, songs):
    raw = client.get("/api/player/stream/track/alac")
    with open(songs["alac"], "rb") as fh:
        assert raw.data == fh.read()
    # an mp3 asked for converted is just the mp3
    mp3 = client.get("/api/player/stream/track/mp3?convert=1")
    with open(songs["mp3"], "rb") as fh:
        assert mp3.data == fh.read()


@real
def test_a_song_that_cant_be_converted_answers_503(client, songs, tmp_path, monkeypatch):
    bad = tmp_path / "broken.aiff"
    bad.write_bytes(b"FORM" + os.urandom(2000))
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: Source("file", "audio/aiff", path=str(bad)))
    res = client.get("/api/player/stream/track/x?convert=1")
    assert res.status_code == 503 and res.get_json()["error"] == "convert_failed"


# ── a smaller copy, for a slow or metered connection ──────────────────────

def _big(codec, kbps, rate=44100, channels=2):
    return SC.Facts(codec=codec, bits=16, rate=rate, channels=channels, duration=200.0), kbps * 1000 // 8 * 200


@pytest.mark.parametrize("song,kbps,made,rate,channels", [
    (_big("flac", 950), 320, True, 0, 0),
    (_big("flac", 950), 128, True, 0, 0),
    # 96 kHz isn't worth its bits here, and six channels are mixed down
    (_big("flac", 4600, 96000), 256, True, 48000, 0),
    (_big("alac", 5000, 176400), 256, True, 44100, 0),
    (_big("dsd_lsbf_planar", 5600, 2822400), 320, True, 44100, 0),
    (_big("flac", 3000, 48000, 6), 256, True, 0, 2),
    # a quiet mono recording that's smaller already
    (_big("flac", 240), 256, False, 0, 0),
    # lossy: only when it saves something
    (_big("mp3", 320), 128, True, 0, 0),
    (_big("mp3", 320), 256, False, 0, 0),
    (_big("aac", 256), 256, False, 0, 0),
    # nobody asked, or not for one there is
    (_big("flac", 950), 0, False, 0, 0),
    (_big("flac", 950), 90, False, 0, 0),
    # unreadable
    ((SC.Facts(codec=""), 40_000_000), 128, False, 0, 0),
    ((None, 40_000_000), 128, False, 0, 0),
])
def test_what_gets_a_smaller_copy(song, kbps, made, rate, channels):
    plan = SC.smaller(*song, kbps)
    assert plan.needed is made
    if made:
        assert (plan.target, plan.kbps, plan.rate, plan.channels) == ("m4a", kbps, rate, channels)
        cmd = SC.command("ffmpeg", "in", "out", plan)
        assert cmd[cmd.index("-b:a") + 1] == f"{kbps}k"
        assert ("-ar" in cmd, "-ac" in cmd) == (bool(rate), bool(channels))


@pytest.fixture
def loud(tmp_path, client, monkeypatch):
    """noise, so a flac of it is really big"""
    path = tmp_path / "noise.flac"
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"anoisesrc=d={SECONDS}:c=pink:r=96000:a=0.4", "-ac", "2", "-c:a", "flac", str(path)],
                   check=True, timeout=60)
    before = P.resolve
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: Source(
        "file", "audio/flac", path=str(path), duration=SECONDS) if i == "loud" else before(t, i, part))
    return str(path)


@real
def test_a_smaller_copy_is_made_once_and_served_with_ranges(client, loud, cache):
    whole = client.get("/api/player/stream/track/loud?kbps=128")
    assert whole.status_code == 200 and whole.headers["Content-Type"].startswith("audio/mp4")
    assert len(whole.data) < os.path.getsize(loud) / 4
    copy = SC.look_smaller(loud, 128)
    facts = _probe(copy.out)
    assert copy.ready and facts["codec"] == "aac" and facts["rate"] == 48000
    assert abs(facts["duration"] - SECONDS) < 0.1
    part = client.get("/api/player/stream/track/loud?kbps=128", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.data == whole.data[100:200] and len(cache) == 1
    # another size is another file, and the song itself is still there
    other = client.get("/api/player/stream/track/loud?kbps=256")
    assert len(whole.data) < len(other.data) and len(cache) == 2
    with open(loud, "rb") as fh:
        assert client.get("/api/player/stream/track/loud").data == fh.read()


@real
def test_a_small_song_comes_as_it_is(client, songs, cache):
    with open(songs["mp3"], "rb") as fh:
        assert client.get("/api/player/stream/track/mp3?kbps=256").data == fh.read()
    # and one only a browser needs converted still is
    assert client.get("/api/player/stream/track/wma?kbps=256&convert=1").headers["Content-Type"].startswith("audio/mp4")
    assert client.get("/api/player/stream/track/mp3?kbps=lots").status_code == 200


@real
def test_when_it_cant_be_made_it_sends_to_the_song_itself(client, loud, cache, monkeypatch):
    monkeypatch.setattr(SC, "ready_path", lambda *a, **k: (_ for _ in ()).throw(SC.Failed("no")))
    res = client.get("/api/player/stream/track/loud?kbps=128&art=1", headers={"Range": "bytes=0-9"})
    # a redirect: what was kept under this address never goes on in another file
    assert res.status_code == 302 and res.headers["Location"] == "?kbps=0&art=1"
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    assert client.get("/api/player/stream/track/loud?kbps=128").headers["Location"] == "?kbps=0"
    assert client.get("/api/player/stream/track/loud?kbps=0").status_code == 200


@real
def test_playable_offers_the_smaller_copy(client, loud, songs):
    body = client.get("/api/player/playable/track/loud?kbps=128").get_json()
    assert body["url"] == "/api/player/stream/track/loud?kbps=128" and body["mime"] == "audio/mp4"
    assert body["smaller"]["kbps"] == 128
    # and on the bytes, for a player that loads them ahead
    assert client.get("/api/player/stream/track/loud?kbps=128").headers["X-Song-Kbps"] == "128"
    assert "X-Song-Kbps" not in client.get("/api/player/stream/track/mp3?kbps=128").headers
    small = client.get("/api/player/playable/track/mp3?kbps=128").get_json()
    assert small["url"] == "/api/player/stream/track/mp3" and "smaller" not in small


@real
@pytest.mark.parametrize("name,query,codec", [
    ("alac", "format=mp3", "mp3"), ("aac", "format=mp3", "mp3"), ("loud", "format=mp3&kbps=128", "mp3"),
    ("wma", "format=mp3&convert=1", "mp3"),
])
def test_who_asks_for_an_mp3_gets_one(client, loud, songs, tmp_path, name, query, codec):
    """a game that only plays mp3 (TimeSync)"""
    got = client.get(f"/api/player/stream/track/{name}?{query}")
    assert got.status_code == 200 and got.headers["Content-Type"].startswith("audio/mpeg")
    (tmp_path / "got").write_bytes(got.data)
    facts = _probe(tmp_path / "got")
    assert (facts["codec"], facts["channels"] if "channels" in facts else 2) == (codec, 2)
    assert abs(facts["duration"] - SECONDS) < 0.2
    part = client.get(f"/api/player/stream/track/{name}?{query}", headers={"Range": "bytes=10-19"})
    assert part.status_code == 206 and part.data == got.data[10:20]


@real
def test_an_mp3_stays_as_it_is_and_a_smaller_one_is_still_an_mp3(client, songs, tmp_path, monkeypatch):
    with open(songs["mp3"], "rb") as fh:
        assert client.get("/api/player/stream/track/mp3?format=mp3").data == fh.read()
    with open(songs["mp3"], "rb") as fh:    # 128 already: nothing to win
        assert client.get("/api/player/stream/track/mp3?format=mp3&kbps=128").data == fh.read()
    big = _make(tmp_path / "big.mp3", "-c:a", "libmp3lame", "-b:a", "320k")
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: Source("file", "audio/mpeg", path=big, duration=SECONDS))
    with open(big, "rb") as fh:
        assert client.get("/api/player/stream/track/big?format=mp3").data == fh.read()
    small = client.get("/api/player/stream/track/big?format=mp3&kbps=128")
    # the aac copy everybody else gets for ?kbps= is no use to who can't play it
    assert small.headers["Content-Type"].startswith("audio/mpeg")
    assert len(small.data) < os.path.getsize(big) / 2
    offer = client.get("/api/player/playable/track/big?format=mp3&kbps=128").get_json()
    assert offer["url"].endswith("format=mp3&kbps=128") and offer["mime"] == "audio/mpeg"


def test_no_ffmpeg_never_sends_what_an_mp3_player_cant_play(tmp_path, monkeypatch):
    import api.player_stream as S
    monkeypatch.setattr(SC, "available", lambda: False)
    app = Flask(__name__)
    app.register_blueprint(S.create_blueprint())
    for name, status in (("song.flac", 503), ("song.mp3", 200)):
        (tmp_path / name).write_bytes(b"x" * 64)
        monkeypatch.setattr(P, "resolve", lambda t, i, part=None, name=name: Source(
            "file", "audio/x", path=str(tmp_path / name), duration=SECONDS))
        got = app.test_client().get("/api/player/stream/track/1?format=mp3")
        assert got.status_code == status
        if status == 503:
            assert "ffmpeg" in got.get_json()["message"]


@real
def test_an_edited_file_drops_its_smaller_copies(client, loud, cache):
    old = SC.ready_path(SC.look_smaller(loud, 128), wait=60)
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anoisesrc=d=2:c=pink:r=44100:a=0.4", "-c:a", "flac", loud], check=True, timeout=60)
    st = os.stat(loud)
    os.utime(loud, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert not SC.look_smaller(loud, 128).ready and not old.exists()


# ── flac for apple's browsers: the same sound in an mp4 ───────────────────

@pytest.fixture
def flac(tmp_path, client, monkeypatch):
    path = _make(tmp_path / "song.flac", "-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24",
                 rate=96000)
    before = P.resolve
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: Source(
        "file", "audio/flac", path=path, duration=SECONDS) if i == "flac" else before(t, i, part))
    return path


def _sound(path):
    out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a", "-c:a", "pcm_s32le", "-f", "md5",
                          "-"], capture_output=True, text=True, timeout=60).stdout
    assert out.startswith("MD5=")
    return out


def test_what_goes_in_an_mp4_for_a_browser_that_cant_seek_in_flac():
    boxed = SC.seekable(SC.NATIVE, ".FLAC")
    assert (boxed.target, boxed.copy, boxed.optional, boxed.mime) == ("fmp4", True, True, "audio/mp4")
    # what would have become a flac is made in the mp4 at once, and is still needed
    alac = SC.seekable(SC.plan_from(".m4a", F("alac", 24)), ".m4a")
    assert (alac.target, alac.copy, alac.bits, alac.optional) == ("fmp4", False, 24, False)
    for ext, facts in ((".mp3", None), (".m4a", F("aac")), (".wma", F("wmav2")), (".opus", None)):
        plain = SC.plan_from(ext, facts)
        assert SC.seekable(plain, ext) == plain


@real
def test_safari_gets_the_same_sound_with_an_index_in_front(client, flac):
    client.set_cookie("ss_flac", "mp4")
    body = client.get("/api/player/playable/track/flac").get_json()
    assert body["url"] == "/api/player/stream/track/flac?convert=1&flac=mp4" and body["mime"] == "audio/mp4"
    # nothing is converted, so nobody is told it is
    assert "converted" not in body
    whole = client.get(body["url"])
    assert whole.status_code == 200 and whole.headers["Content-Type"].startswith("audio/mp4")
    assert whole.data.index(b"moov") < whole.data.index(b"mdat") and b"fLaC" in whole.data
    part = client.get(body["url"], headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.data == whole.data[100:200]
    out = SC.look(flac, mp4=True).out
    assert _probe(out)["codec"] == "flac" and _probe(out)["bits"] == 24 and _probe(out)["rate"] == 96000
    assert _sound(out) == _sound(flac)


@real
def test_an_app_can_ask_for_it_without_the_cookie(client, flac):
    assert client.get("/api/player/playable/track/flac?flac=mp4").get_json()["mime"] == "audio/mp4"
    assert client.get("/api/player/stream/track/flac?convert=1&flac=mp4").mimetype == "audio/mp4"


@real
def test_every_other_browser_still_gets_the_flac_itself(client, flac, cache):
    body = client.get("/api/player/playable/track/flac").get_json()
    assert body["url"] == "/api/player/stream/track/flac"
    with open(flac, "rb") as fh:
        whole = fh.read()
    assert client.get("/api/player/stream/track/flac?convert=1").data == whole
    # and the plain address is always the file, whoever asks
    client.set_cookie("ss_flac", "mp4")
    assert client.get("/api/player/stream/track/flac").data == whole
    assert cache == []


@real
def test_a_song_safari_cant_play_goes_straight_into_the_mp4(client, songs, cache):
    client.set_cookie("ss_flac", "mp4")
    body = client.get("/api/player/playable/track/aiff").get_json()
    assert body["converted"]["to"] == "FLAC" and body["mime"] == "audio/mp4"
    assert client.get(body["url"]).mimetype == "audio/mp4"
    assert cache == [songs["aiff"]]
    # an aac or an mp3 is left alone
    assert client.get("/api/player/playable/track/mp3").get_json()["url"] == "/api/player/stream/track/mp3"


@real
def test_a_flac_that_cant_be_wrapped_plays_as_it_is(client, tmp_path, cache, monkeypatch):
    bad = tmp_path / "odd.flac"
    bad.write_bytes(b"ID3" + os.urandom(2000))
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: Source("file", "audio/flac", path=str(bad)))
    client.set_cookie("ss_flac", "mp4")
    res = client.get("/api/player/stream/track/x?convert=1&flac=mp4")
    assert res.status_code == 200 and res.data == bad.read_bytes() and res.mimetype == "audio/flac"
    assert SC.for_browser(str(bad), mp4=True) == (str(bad), None)


@real
def test_a_chromecast_never_gets_the_mp4(client, flac, monkeypatch):
    import api.player_stream as S
    monkeypatch.setattr(S, "_cast_lan_http_origin", lambda: None)
    monkeypatch.setattr(S, "_connect_tls_kind", lambda: "")
    import core.permission_store as ps
    monkeypatch.setattr(ps, "context_for", lambda db, pid: {"is_admin": True, "perms": None})
    import database.music_database as mdb
    monkeypatch.setattr(mdb, "get_database", lambda: None)
    client.set_cookie("ss_flac", "mp4")
    tok = client.post("/api/player/cast-token", json={"item_type": "track", "item_id": "flac"}).get_json()
    assert tok["content_type"] == "audio/flac"
    tok = client.post("/api/player/cast-token", json={"item_type": "track", "item_id": "alac"}).get_json()
    assert tok["content_type"] == "audio/flac"


def test_a_flac_is_offered_as_it_is_without_ffmpeg(tmp_path, monkeypatch):
    import api.player_stream as S
    path = tmp_path / "song.flac"
    path.write_bytes(b"fLaC")
    monkeypatch.setattr(SC, "available", lambda: False)
    app = Flask(__name__)
    with app.test_request_context("/?flac=mp4"):
        out = {"url": "/x"}
        S._offer_song_conversion(out, Source("file", "audio/flac", path=str(path)))
    assert out == {"url": "/x"}


def test_playable_says_when_there_is_no_ffmpeg(tmp_path, monkeypatch):
    import api.player_stream as S
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    SC.set_root(tmp_path / "cache")
    try:
        f = tmp_path / "x.aiff"
        f.write_bytes(b"x" * 100)
        monkeypatch.setattr(P, "resolve", lambda t, i, part=None: Source("file", "audio/aiff", path=str(f)))
        app = Flask(__name__)
        app.register_blueprint(S.create_blueprint())
        body = app.test_client().get("/api/player/playable/track/1").get_json()
        assert body["verdict"]["verdict"] == "no" and "ffmpeg" in body["transcode_unavailable"]
        assert "converted" not in body and "convert=1" not in body["url"]
    finally:
        SC.set_root(None)


@real
def test_a_cast_gets_the_converted_copy(client, monkeypatch):
    import api.player_stream as S
    monkeypatch.setattr(S, "_cast_lan_http_origin", lambda: None)
    monkeypatch.setattr(S, "_connect_tls_kind", lambda: "")
    import core.permission_store as ps
    monkeypatch.setattr(ps, "context_for", lambda db, pid: {"is_admin": True, "perms": None})
    import database.music_database as mdb
    monkeypatch.setattr(mdb, "get_database", lambda: None)
    tok = client.post("/api/player/cast-token", json={"item_type": "track", "item_id": "alac"}).get_json()
    assert tok["content_type"] == "audio/flac" and tok["transcoded"] is False and tok["hls"] is False
    got = client.get(tok["stream_path"], headers={"Range": "bytes=0-3"})
    assert got.status_code == 206 and got.data == b"fLaC"
    assert got.headers["Access-Control-Allow-Origin"] == "*"
    # an mp3 casts as itself, as before
    tok = client.post("/api/player/cast-token", json={"item_type": "track", "item_id": "mp3"}).get_json()
    assert tok["content_type"] == "audio/mp4"


def test_a_wav_plays_as_it_is_only_when_every_browser_can_2417():
    from core.player.song_convert import Facts, NATIVE, plan_from
    assert plan_from(".wav", Facts("pcm_s16le", bits=16, channels=2)) is NATIVE
    assert plan_from(".wav", Facts("pcm_u8", bits=8, channels=1)) is NATIVE
    assert plan_from(".wav", None) is NATIVE  # couldn't read it: the browser tries
    for facts in (Facts("pcm_s24le", bits=24, channels=2), Facts("pcm_f32le", bits=32, channels=2),
                  Facts("pcm_s16le", bits=16, channels=6), Facts("adpcm_ima_wav", channels=2)):
        plan = plan_from(".wav", facts)
        assert plan is not NATIVE and plan.target in ("flac", "m4a"), facts

def test_one_new_probe_does_not_flush_every_playing_song(monkeypatch):
    facts = SC.Facts(codec="mp3")
    monkeypatch.setattr(SC, "_memo", {})
    monkeypatch.setattr(SC, "MEMO_SIZE", 2)
    monkeypatch.setattr(SC, "_remembered", lambda *_: (facts, None))
    for path in ("old", "playing", "new"):
        assert SC._facts(path, 1, 1, path) is facts
    assert set(SC._memo) == {"playing", "new"}


def test_a_stalled_share_can_only_tie_up_the_read_ahead_budget(monkeypatch):
    readers = threading.BoundedSemaphore(1)
    monkeypatch.setattr(SC, "_readers", readers)
    monkeypatch.setattr(SC, "PIECE", 8)
    opened = []

    def broken(*args, **kwargs):
        opened.append(1)
        raise OSError("unavailable")

    monkeypatch.setattr(SC, "open", broken, raising=False)
    with readers:
        SC._read_ahead("busy", threading.Event())
        assert not opened
    SC._read_ahead("missing", threading.Event())
    assert opened == [1]
    assert readers.acquire(blocking=False)
