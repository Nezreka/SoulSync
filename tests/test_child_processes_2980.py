"""a server that is killed leaves programs running (#2980): 14 frozen song
analyses and a day old ffmpeg on a raspberry pi, each keeping its memory, so
the next server was killed sooner. and in a container it's the container's
memory that runs out, not the computer's."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from core import child_processes
from core.analysis import isolated as I
from core.background_work import governor as G
from core.background_work import proc
from core.diagnostics import memory_guard

psutil = pytest.importorskip("psutil")

ROOT = Path(__file__).resolve().parents[1]
MB = 1024 * 1024
FENCED = child_processes._programs      # what every other test gets
SLEEP = [sys.executable, "-c", "import time; time.sleep(600)"]

# the "server": starts a program that starts one itself, freezes the first
SERVER = """
import subprocess, sys, time
import psutil
from core import child_processes
child_processes.SERVER = sys.argv[1]
inner = "import sys, time; print('up', flush=True); time.sleep(600)"
outer = ("import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', " + repr(inner) + "], stdout=subprocess.PIPE); "
         "p.stdout.readline(); print(p.pid, flush=True); p.wait()")
child = subprocess.Popen([sys.executable, "-c", outer], stdout=subprocess.PIPE, text=True, env=child_processes.env())
grandchild = int(child.stdout.readline())
psutil.Process(child.pid).suspend()
print(child.pid, grandchild, flush=True)
time.sleep(600)
"""


@pytest.fixture(autouse=True)
def programs(monkeypatch):
    """the pids end_leftovers gets to see: what the test started, nothing else"""
    pids: list[int] = []
    monkeypatch.setattr(child_processes, "_programs",
                        lambda: [psutil.Process(pid) for pid in pids if psutil.pid_exists(pid)])
    return pids


@pytest.fixture()
def server(monkeypatch, start, programs):
    """a server with a frozen program and that one's own. the mark has a name of
    its own here: another run of these tests looks for its own"""
    monkeypatch.setattr(child_processes, "SERVER", f"SOULSYNC_TEST_{uuid.uuid4().hex.upper()}")
    started = subprocess.Popen([sys.executable, "-c", SERVER, child_processes.SERVER], cwd=ROOT,
                               stdout=subprocess.PIPE, text=True)
    pids = [int(pid) for pid in started.stdout.readline().split()]
    left = [psutil.Process(pid) for pid in pids]
    stranger = start()              # looked at first, and never marked
    programs += [started.pid, *pids]
    yield started, left
    assert stranger.poll() is None
    for process in [started, *left]:
        try:
            process.kill()
        except (psutil.Error, OSError):
            pass
    started.wait(20)


def _running(process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def _wait(until, seconds=20.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if until():
            return True
        time.sleep(0.05)
    return bool(until())


@pytest.mark.parametrize("known", [True, False])
def test_what_a_killed_server_left_is_ended(server, known):
    started, left = server
    started.kill()
    if known:                       # else whoever started it hasn't asked how it ended: linux keeps its number
        started.wait(20)
    assert _gone(started.pid)
    assert all(_running(p) for p in left), "that's the bug: they stay"
    assert child_processes.end_leftovers() == 2
    assert _wait(lambda: not any(_running(p) for p in left)), "the frozen one too"
    assert child_processes.end_leftovers() == 0


@pytest.fixture()
def start(programs):
    """``start(env)``: a program that does nothing, for end_leftovers to see"""
    started = []

    def one(env=None):
        started.append(subprocess.Popen(SLEEP, env=env))
        programs.append(started[-1].pid)
        return started[-1]
    yield one
    for program in started:
        program.kill()
        program.wait(20)


def test_nobody_elses_programs_are_touched(server, start):
    _started, left = server
    mine = start(child_processes.env())     # this server's own
    strangers = [start(), start({**os.environ, child_processes.SERVER: "none"})]
    assert child_processes.end_leftovers() == 0
    # the other server is alive, and so are its programs
    assert all(_running(p) for p in left)
    assert all(p.poll() is None for p in (mine, *strangers))


def test_a_number_goes_to_the_next_program(start, monkeypatch):
    """here it's this server that got the number of the one that's gone"""
    left = start(child_processes.env())
    assert child_processes.end_leftovers() == 0
    real = psutil.Process.create_time
    monkeypatch.setattr(psutil.Process, "create_time", lambda p: real(p) + (3600 if p.pid == os.getpid() else 0))
    assert child_processes.end_leftovers() == 1 and left.wait(20) is not None


def test_a_containers_programs_are_left_alone(server, monkeypatch):
    """a SoulSync on the computer itself sees those of one in docker, whose
    server's number is another program's out here"""
    started, left = server
    started.kill()
    started.wait(20)

    def unreadable(_path):
        raise PermissionError
    monkeypatch.setattr(child_processes, "_LINUX", True)
    monkeypatch.setattr(os, "readlink", lambda path: "pid:[1]" if path == "/proc/self/ns/pid" else "pid:[2]")
    assert child_processes.end_leftovers() == 0
    monkeypatch.setattr(os, "readlink", unreadable)
    assert child_processes.end_leftovers() == 0, "nobody can say: it stays"
    assert all(_running(p) for p in left)
    monkeypatch.setattr(os, "readlink", lambda _path: "pid:[1]")
    assert child_processes.end_leftovers() == 2


def test_looking_never_stops_a_server_from_starting(monkeypatch):
    monkeypatch.setattr(child_processes, "_programs", lambda: 1 / 0)
    assert child_processes.end_leftovers() == 0


def test_no_other_test_can_end_a_program():
    assert list(FENCED()) == [], "tests/conftest.py: the clean-up sees no program there"


def test_a_background_program_carries_the_mark_and_goes_first():
    told = proc.run([sys.executable, "-c", "import os, sys; sys.stdout.write(os.environ['%s'])" % child_processes.SERVER],
                    job="test", governor=G.never_pauses())
    assert told.stdout.decode() == str(os.getpid())
    if sys.platform.startswith("linux"):
        score = proc.run(["sh", "-c", "sleep 0.5; cat /proc/$$/oom_score_adj"], job="test", governor=G.never_pauses())
        assert score.stdout.strip() == b"1000", "out of memory, linux ends this and not the server"


@pytest.mark.parametrize("module", [
    "core/background_work/proc.py", "core/analysis/isolated.py", "core/sample/isolated.py", "core/player/hls_cast.py",
    "core/player/hls_vod.py", "core/player/live/relay.py", "core/player/offline_jobs.py", "core/player/song_convert.py",
    "core/player/transcode.py"])
def test_every_long_program_the_server_starts_is_marked(module):
    nodes = list(ast.walk(ast.parse((ROOT / module).read_text(encoding="utf-8"))))

    def marks(value):
        return isinstance(value, ast.Call) and ast.unparse(value.func) == "child_processes.env"
    names = {name.id for node in nodes if isinstance(node, ast.Assign) and marks(node.value) for name in node.targets}
    given = [next((word.value for word in node.keywords if word.arg == "env"), None) for node in nodes
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "Popen"]
    assert given
    assert all(marks(env) or getattr(env, "id", "") in names for env in given), "env=child_processes.env()"


def test_a_server_looks_before_it_takes_its_own_memory(monkeypatch):
    looks = []
    monkeypatch.setattr(child_processes, "end_leftovers", lambda: looks.append(1))
    from core import temp_leftovers

    def tired(_seconds, naps=[]):  # noqa: B006 - counts over the calls
        naps.append(1)
        if len(naps) > 2:
            raise SystemExit
    monkeypatch.setattr(temp_leftovers.time, "sleep", tired)
    monkeypatch.setattr(temp_leftovers, "sweep", lambda: 0)
    monkeypatch.setattr(temp_leftovers.threading, "Thread", lambda target, **kw: type("T", (), {"start": lambda self: pytest.raises(SystemExit, target)})())
    temp_leftovers.start()
    assert looks == [1, 1], "and again later, for one that was slow to go"
    wsgi = (ROOT / "wsgi.py").read_text(encoding="utf-8")
    assert "\nchild_processes.end_leftovers()\n" in wsgi
    assert wsgi.index("end_leftovers()") < wsgi.index("StartupApplication(")
    services = (ROOT / "web_server.py").read_text(encoding="utf-8").split("\ndef start_runtime_services(")[1].split("\ndef ")[0]
    assert "child_processes.end_leftovers()" in services


# ── a container's memory ─────────────────────────────────────────────────────


@pytest.fixture()
def container(tmp_path, monkeypatch):
    """``set(limit_mb, used_mb, computer_free_mb)``; the computer has 16 GB"""
    def set_(limit, used, free=8000):
        (tmp_path / "max").write_text(f"{limit * MB}\n" if limit else "max\n")
        (tmp_path / "stat").write_text(f"anon {used * MB}\nfile {900 * MB}\n")
        monkeypatch.setattr(memory_guard, "LIMIT_FILES", (str(tmp_path / "max"),))
        monkeypatch.setattr(memory_guard, "STAT_FILES", (str(tmp_path / "stat"),))
        monkeypatch.setattr(psutil, "virtual_memory", lambda: type("M", (), {
            "available": free * MB, "total": 16000 * MB})())
    return set_


def test_the_memory_that_is_scarcest_counts(container, monkeypatch):
    container(1000, 700)                           # the computer has 8 of 16 GB left
    assert memory_guard.free_share() == pytest.approx(0.3)
    assert memory_guard.short_of(300 * MB) is None
    assert memory_guard.short_of(301 * MB) == (301 * MB, 300 * MB)
    assert memory_guard.short_of(250 * MB, 0.08) == (330 * MB, 300 * MB)
    container(1000, 700, free=160)                 # the computer has less than the container may take
    assert memory_guard.free_share() == pytest.approx(0.01)
    assert memory_guard.short_of(200 * MB) == (200 * MB, 160 * MB)
    container(1000, 1200)
    assert memory_guard.free_share() == 0
    container(None, 700)                           # no limit
    assert memory_guard.free_share() == pytest.approx(0.5) and memory_guard.short_of(7000 * MB) is None
    monkeypatch.setattr(psutil, "virtual_memory", lambda: 1 / 0)
    assert memory_guard.free_share() == 1 and memory_guard.short_of(7000 * MB) is None, "nobody says"


def test_a_full_container_is_low_on_memory(container):
    gov = G.Governor(setting=lambda key, default: default)
    container(1000, 950)                           # half of the computer's memory is free
    gov.refresh()
    assert gov.gate("music-analysis", G.HEAVY) == G.LOW_MEMORY
    assert gov.pressure.free_memory == pytest.approx(0.05)
    container(None, 950)
    gov.refresh()
    assert gov.pressure.free_memory == pytest.approx(0.5)


# ── a song's analysis ────────────────────────────────────────────────────────

FAKE = """
import json, os, sys, time
for line in sys.stdin:
    path = json.loads(line)["path"]
    if path == "long":
        time.sleep(600)
    print(json.dumps({"result": {"path": path, "pid": os.getpid()}}), flush=True)
"""


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_child.py"
    script.write_text(FAKE)
    monkeypatch.setattr(I, "_child_cmd", lambda: [sys.executable, str(script)])
    monkeypatch.setenv("NUMBA_CACHE_DIR", str(tmp_path / "kernels"))
    monkeypatch.setattr(I, "_memory_cap_mb", lambda: 0)
    monkeypatch.setattr(I, "IDLE_EXIT_S", 0)
    monkeypatch.setattr(memory_guard, "spaces", lambda: [(4000 * MB, 5000 * MB)])
    I.shutdown()
    yield
    I.shutdown()


class Paused:
    """a governor that froze everything, and says why"""

    stopped = False

    def __init__(self, why):
        self.why, self.pid = why, None

    def register(self, _job, pid, _cost):
        self.pid = pid

    def unregister(self, _job, _pid):
        pass

    def is_suspended(self, _pid):
        return True

    def gate_reason(self, _cost):
        return self.why


def _gone(pid):
    return _wait(lambda: not psutil.pid_exists(pid) or not _running(psutil.Process(pid)))


def test_frozen_for_memory_it_gives_its_memory_back(fake):
    """frozen, it holds what everybody waits for: it stayed frozen for good"""
    gov = Paused(G.LOW_MEMORY)
    asked = time.monotonic()
    with pytest.raises(proc.Parked, match="low on memory"):
        I.analyze("long", governor=gov)
    assert time.monotonic() - asked < 30 and _gone(gov.pid)
    assert I.analyze("next", governed=False)["pid"] != gov.pid


def test_any_other_pause_ends_it_after_a_while(fake, monkeypatch):
    monkeypatch.setattr(proc, "MAX_SUSPENDED", 2.0)
    gov = Paused("someone is playing something")
    asked = time.monotonic()
    with pytest.raises(proc.Parked, match="someone is playing"):
        I.analyze("long", governor=gov)
    assert time.monotonic() - asked >= 1.9 and _gone(gov.pid)


def test_none_is_started_without_room_for_it(fake, monkeypatch):
    started = []
    real = I._Child
    monkeypatch.setattr(I, "_Child", lambda *a, **k: started.append(1) or real(*a, **k))

    def free(mb):
        monkeypatch.setattr(memory_guard, "spaces", lambda: [(mb * MB, 5000 * MB)])
    free(120)
    for governor, needs in ((None, 500), (G.never_pauses(), 900)):
        with pytest.raises(I.NoRoom, match=f"needs {needs} MB, 120 MB are free") as failed:
            I.analyze("one", governed=governor is not None, governor=governor)
        assert isinstance(failed.value, I.AnalysisFailed) and isinstance(failed.value, InterruptedError)
    free(899)       # it fits, but the governor would stop it for the 8% that have to stay free
    with pytest.raises(I.NoRoom):
        I.analyze("one", governor=G.never_pauses())
    assert not started
    assert I.analyze("one", governed=False)["path"] == "one", "somebody waits, and it fits"
    free(120)       # it's up and has its memory
    assert I.no_room() is None
    assert I.analyze("two", governor=G.never_pauses())["path"] == "two"
    assert started == [1]
    with I._LOCK, pytest.raises(I.NoRoom):      # it's busy. another beside it needs its own
        I.analyze("three", governed=False)


@pytest.fixture()
def worker(tmp_path, monkeypatch):
    from core.analysis import worker as W

    class Db:
        def _get_connection(self):
            raise AssertionError("nothing is picked and nothing is written")
    monkeypatch.setattr("core.background_work.get_governor", G.never_pauses)
    return W.MusicAnalysisWorker(Db(), None)


def test_the_background_job_waits_for_room_before_it_picks_a_song(fake, worker, monkeypatch):
    monkeypatch.setattr(memory_guard, "spaces", lambda: [(120 * MB, 1000 * MB)])
    assert worker.step() is False
    assert worker.waiting == "not enough free memory: it needs 580 MB, 120 MB are free"
    monkeypatch.setattr(memory_guard, "spaces", lambda: [(900 * MB, 1000 * MB)])
    assert worker.room() is None


def test_a_song_that_had_to_make_room_isnt_a_failed_one(worker, monkeypatch):
    from contextlib import nullcontext

    from core.analysis import worker as W

    class Conn:
        def execute(self, *_a):
            return self

        def fetchone(self):
            return None
    worker.db._get_connection = lambda: nullcontext(Conn())
    monkeypatch.setattr(worker, "room", lambda: None)
    monkeypatch.setattr(worker, "_pick", lambda conn: {"id": 1, "track_id": 1, "path": "a.flac"})
    monkeypatch.setattr(W, "save_failure", lambda *a: pytest.fail("not the song's fault"))
    worker._resolve = lambda path: path
    for error in (proc.Parked(G.LOW_MEMORY), I.NoRoom("not enough free memory"), InterruptedError()):
        worker._rest_until = 0

        def analyze(_path, error=error):
            raise error
        worker._analyze = analyze
        assert worker.step() is False
        assert worker.stats["failed"] == 0 and worker._rest_until > time.time() + 60
        assert worker._rest_why == (str(error) or "the server is stopping")
