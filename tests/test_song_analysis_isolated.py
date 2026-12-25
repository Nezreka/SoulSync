"""song analysis in its own process (core/analysis/isolated.py): a crash, a
hang or runaway memory fails only that song, the governor can pause it, and
the answer is exactly what the in-process analysis gives"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time

import pytest

from core.analysis import isolated as I

FAKE = r'''
import json, os, sys, time
for line in sys.stdin:
    path = json.loads(line)["path"]
    if path in ("crash", "oom", "mixed up"):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tries"), "a") as f:
            f.write(path + "\n")
    if path == "crash":
        os._exit(3)
    if path == "oom":
        os.kill(os.getpid(), 9)
    if path == "mixed up" and os.path.exists(os.path.join(os.environ["NUMBA_CACHE_DIR"], "bad")):
        os._exit(5)
    if path == "hang":
        time.sleep(600)
    if path == "eat":
        hog = bytearray(900 * 1024 * 1024)
        for i in range(0, len(hog), 4096):
            hog[i] = 1
        time.sleep(600)
    if path == "slow":
        time.sleep(1.5)
    if path == "bad":
        sys.stdout.write(json.dumps({"error": "no audio"}) + "\n"); sys.stdout.flush(); continue
    sys.stdout.write(json.dumps({"result": {"path": path, "pid": os.getpid()}}) + "\n")
    sys.stdout.flush()
'''


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_child.py"
    script.write_text(FAKE)
    monkeypatch.setattr(I, "_child_cmd", lambda: [sys.executable, str(script)])
    monkeypatch.setenv("NUMBA_CACHE_DIR", str(tmp_path / "kernels"))
    monkeypatch.setattr(I, "_memory_cap_mb", lambda: 0)
    monkeypatch.setattr(I, "IDLE_EXIT_S", 0)
    I.shutdown()
    yield
    I.shutdown()


class Gov:
    """a governor that says the child is paused for a while"""

    def __init__(self, paused_for=0.0):
        self.until = time.monotonic() + paused_for
        self.registered, self.unregistered = [], []
        self.stopped = False

    def register(self, job, pid, cost):
        self.registered.append((job, pid, cost))

    def unregister(self, job, pid):
        self.unregistered.append((job, pid))

    def is_suspended(self, pid):
        return time.monotonic() < self.until


def test_a_song_is_answered_and_the_child_is_reused(fake):
    a = I.analyze("one.flac", governed=False)
    b = I.analyze("two.flac", governed=False)
    assert a["path"] == "one.flac" and b["path"] == "two.flac"
    assert a["pid"] == b["pid"], "one child for a batch, not one per song"


def test_a_crash_fails_only_that_song_and_the_next_starts_fresh(fake):
    first = I.analyze("one.flac", governed=False)["pid"]
    with pytest.raises(I.AnalysisFailed, match="crashed"):
        I.analyze("crash", governed=False)
    after = I.analyze("two.flac", governed=False)["pid"]
    assert after != first


def test_compiled_code_that_crashes_it_is_thrown_out_and_the_song_gets_its_answer(fake, tmp_path):
    """two processes that compiled into one folder left code that takes down
    every process after them, on every song"""
    (tmp_path / "kernels" / "1").mkdir(parents=True)
    (tmp_path / "kernels" / "1" / "bad").write_text("half of each")
    assert I.analyze("mixed up", governed=False)["path"] == "mixed up"
    assert (tmp_path / "tries").read_text().split("\n")[:-1] == ["mixed up"] * 2
    I.shutdown()
    assert I.analyze("mixed up", governed=False)["path"] == "mixed up"
    assert len((tmp_path / "tries").read_text().split("\n")[:-1]) == 3, "and it stays gone"


def test_a_song_that_always_crashes_is_tried_twice_and_no_more(fake, tmp_path):
    with pytest.raises(I.AnalysisFailed, match="crashed"):
        I.analyze("crash", governed=False)
    assert (tmp_path / "tries").read_text().split() == ["crash", "crash"]


@pytest.mark.skipif(sys.platform == "win32", reason="nothing is killed with -9 there")
def test_out_of_memory_isnt_tried_again(fake, tmp_path):
    with pytest.raises(I.AnalysisFailed, match="crashed"):
        I.analyze("oom", governed=False)
    assert (tmp_path / "tries").read_text().split() == ["oom"]


def test_two_at_once_never_compile_into_one_folder(fake):
    a, b = I._Child(), I._Child(waited_for=True)
    try:
        assert a._kernels.path != b._kernels.path
    finally:
        a.kill()
        b.kill()


def test_a_server_going_down_starts_nothing_new(fake, monkeypatch):
    started = []
    real = I._Child
    monkeypatch.setattr(I, "_Child", lambda *a, **k: started.append(1) or real(*a, **k))
    failed = []

    def ask():
        try:
            I.analyze("hang", governed=False)
        except I.AnalysisFailed as exc:
            failed.append(str(exc))

    with I._LOCK:       # the shared one is on a song
        waiting = threading.Thread(target=ask)
        waiting.start()
        while not I._APART:
            time.sleep(0.02)
        time.sleep(0.3)
        for own in list(I._APART):
            own.kill()
        waiting.join(timeout=20)
    assert failed and started == [1]


def test_a_hang_is_stopped_at_the_timeout(fake):
    t = time.monotonic()
    with pytest.raises(I.AnalysisFailed, match="longer than"):
        I.analyze("hang", governed=False, timeout=1)
    assert time.monotonic() - t < 10
    assert I.analyze("ok.flac", governed=False)["path"] == "ok.flac"


def test_runaway_memory_is_stopped_and_named(fake, monkeypatch):
    pytest.importorskip("psutil")
    monkeypatch.setattr(I, "_memory_cap_mb", lambda: 512)
    with pytest.raises(I.AnalysisFailed, match="512 MB"):
        I.analyze("eat", governed=False, timeout=60)
    assert I.analyze("ok.flac", governed=False)["path"] == "ok.flac"


def test_the_governor_holds_it_and_held_time_isnt_the_timeout(fake):
    gov = Gov(paused_for=3.0)
    out = I.analyze("slow", governor=gov, timeout=1)
    assert out["path"] == "slow", "paused for longer than the timeout, still finished"
    assert gov.registered and gov.registered[0][0] == I.JOB and gov.registered[0][2] == "heavy"
    assert gov.unregistered == [(I.JOB, gov.registered[0][1])]


def test_on_demand_isnt_governed(fake):
    gov = Gov()
    I.analyze("ok.flac", governed=False, governor=gov)
    assert gov.registered == []


def test_somebody_waiting_isnt_behind_a_background_song_thats_held(fake):
    """the governor can hold the background's song for as long as anybody plays
    something, and endless is only ever asked for while something plays"""
    gov = Gov(paused_for=4.0)
    held = threading.Thread(target=lambda: I.analyze("slow", governor=gov, timeout=30))
    held.start()
    while not gov.registered:
        time.sleep(0.02)
    out = I.analyze("mine.flac", governed=False)
    assert held.is_alive(), "answered while the other was still held"
    assert out["path"] == "mine.flac" and out["pid"] != gov.registered[0][1]
    assert not I._APART
    # its own process waits a moment for the next one: starting it is the slow part
    assert I.analyze("mine too.flac", governed=False)["pid"] == out["pid"]
    held.join()
    assert I.analyze("next.flac", governed=False)["pid"] == gov.registered[0][1]


@pytest.mark.skipif(sys.platform != "win32", reason="windows priorities")
def test_a_song_somebody_waits_for_isnt_left_to_idle_time(fake):
    """at idle priority a busy server never gets round to it"""
    psutil = pytest.importorskip("psutil")

    def nice(governor=None):
        out = I.analyze("a.flac", governed=governor is not None, governor=governor)
        return psutil.Process(out["pid"]).nice()

    assert nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS
    assert nice(Gov()) == psutil.IDLE_PRIORITY_CLASS
    assert nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS
    own = I._Child(waited_for=True)
    try:
        assert psutil.Process(own.pid).nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS
    finally:
        own.kill()


def test_the_childs_own_error_comes_through(fake):
    with pytest.raises(I.AnalysisFailed, match="no audio"):
        I.analyze("bad", governed=False)


def test_idle_it_exits_and_gives_its_memory_back(fake, monkeypatch):
    monkeypatch.setattr(I, "IDLE_EXIT_S", 0.3)
    monkeypatch.setattr(I, "_REAPER", None)  # none left armed by an earlier test
    I.analyze("ok.flac", governed=False)
    deadline = time.time() + 20  # a loaded machine: the timer and the exit can lag
    while time.time() < deadline and I.status()["running"]:
        time.sleep(0.05)
    assert not I.status()["running"]


def test_shutdown_leaves_no_child(fake):
    I.analyze("ok.flac", governed=False)
    pid = I.status()["pid"]
    I.shutdown()
    assert not I.status()["running"]
    psutil = pytest.importorskip("psutil")
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE


FFMPEG = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_the_answer_is_exactly_the_in_process_one(tmp_path, monkeypatch):
    pytest.importorskip("librosa")
    from core.analysis import features
    song = tmp_path / "song.flac"
    # a tone with a beep every second, long enough for every measure
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=220:beep_factor=4:duration=40", str(song)],
                   check=True, timeout=120)
    monkeypatch.setattr(I, "IDLE_EXIT_S", 0)
    I.shutdown()
    try:
        here = features.analyze(str(song), runner=features._plain)
        there = I.analyze(str(song), governed=False, timeout=600)
    finally:
        I.shutdown()
    assert there == here


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_endless_runs_in_the_child_too(tmp_path, monkeypatch):
    pytest.importorskip("librosa")
    from core.analysis import endless
    song = tmp_path / "song.flac"
    # a click on every beat over a tone that changes with the bar, twice over
    beat = "0.8*sin(2*PI*(110+55*mod(floor(t/2),4))*t)*exp(-6*mod(t,0.5))"
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"aevalsrc='{beat}':s=44100:d=60", str(song)], check=True, timeout=120)
    monkeypatch.setattr(I, "IDLE_EXIT_S", 0)
    I.shutdown()
    try:
        there = I.analyze(str(song), what="endless", governed=False, timeout=600)
    finally:
        I.shutdown()
    assert there["suited"] and there["version"] == endless.VERSION
    # it comes round every eight seconds, and so do the jumps
    for at, to, _ in there["jumps"]:
        assert abs((at - to) / 8 - round((at - to) / 8)) < 0.001, (at, to)


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_a_blend_is_made_in_the_child_too(tmp_path, monkeypatch):
    pytest.importorskip("librosa")
    one, two, out = (tmp_path / f"{n}.flac" for n in ("one", "two", "out"))
    for path, hz in ((one, 220), (two, 330)):
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"sine=frequency={hz}:duration=40", str(path)], check=True, timeout=120)
    monkeypatch.setattr(I, "IDLE_EXIT_S", 0)
    I.shutdown()
    try:
        made = I.analyze(str(one), what="blend", governed=False, timeout=600,
                         args={"to": str(two), "save": str(out), "a_end": 40.0, "a_cue": 36.0, "beats": False})
    finally:
        I.shutdown()
    assert (made["kind"], made["over_s"], made["seconds"]) == ("fade", 4.0, 14.0)
    assert out.stat().st_size > 10_000


def test_the_background_worker_and_analyse_now_both_use_the_child(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(I, "analyze", lambda path, governed=True, **k: calls.append((path, governed)) or {"x": 1})
    from core.analysis import worker
    assert worker._default_analyze("a.flac") == {"x": 1}
    assert calls == [("a.flac", True)], "the background job is governed"
    calls.clear()
    from core.analysis import music_analysis as M
    song = tmp_path / "b.flac"
    song.write_bytes(b"x")
    with pytest.raises(Exception):  # the stand-in answer isn't a full analysis: only the routing matters
        from database.music_database import MusicDatabase
        M.analyze_track_file(MusicDatabase(str(tmp_path / "m.db")), 1, str(song))
    assert calls == [(str(song), False)], "analyse now runs ungoverned, still in the child"


def test_a_child_that_died_between_songs_is_replaced(fake):
    psutil = pytest.importorskip("psutil")
    first = I.analyze("one.flac", governed=False)["pid"]
    psutil.Process(first).kill()
    psutil.Process(first).wait(timeout=10)
    assert I.analyze("two.flac", governed=False)["pid"] != first


def _gone(pid):
    psutil = pytest.importorskip("psutil")
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:    # also when it ends between the two questions
        return True


def test_however_many_wait_only_two_processes_work_for_them(fake, monkeypatch):
    """each one may take as much memory as the background's own"""
    most, real = [], I._Child.__init__

    def counted(self, *a, **k):
        real(self, *a, **k)
        most.append(self)
    monkeypatch.setattr(I._Child, "__init__", counted)
    out = []
    with I._LOCK:       # the shared one is on a song
        asking = [threading.Thread(target=lambda: out.append(I.analyze("slow", governed=False)["pid"]))
                  for _ in range(5)]
        for t in asking:
            t.start()
        busiest = 0
        while any(t.is_alive() for t in asking):
            busiest = max(busiest, len(I._APART))
            time.sleep(0.02)
    assert len(out) == 5 and busiest == I.APART_MAX == 2
    assert sum(c.alive() for c in most) == 1, "and one of them is kept, not two"


def test_the_spare_one_leaves_when_nobody_comes(fake, monkeypatch):
    monkeypatch.setattr(I, "SPARE_S", 0.3)
    with I._LOCK:
        pid = I.analyze("a.flac", governed=False)["pid"]
        deadline = time.time() + 20
        while time.time() < deadline and not _gone(pid):
            time.sleep(0.05)
        assert _gone(pid) and I._SPARE is None


def test_one_that_grew_isnt_kept_and_shutdown_takes_the_spare(fake, monkeypatch):
    with I._LOCK:
        monkeypatch.setattr(I, "SPARE_MB", -1)
        assert _gone(I.analyze("a.flac", governed=False)["pid"])
        monkeypatch.setattr(I, "SPARE_MB", 800)
        kept = I.analyze("b.flac", governed=False)["pid"]
        assert not _gone(kept)
    I.shutdown()
    assert _gone(kept)
