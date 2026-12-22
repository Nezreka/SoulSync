"""#2936: freed memory stayed in a heap per thread, and the container only grew."""

import subprocess
import sys
from pathlib import Path

import pytest

from core import memory_return as mr

ROOT = Path(__file__).resolve().parents[1]
MB = 1024 * 1024


class _Glibc:
    def __init__(self):
        self.heaps, self.trims = [], 0

    def mallopt(self, what, value):
        self.heaps.append((what, value))
        return 1

    def malloc_trim(self, pad):
        self.trims += 1
        return 1


def _start(env, monkeypatch):
    started = []
    monkeypatch.setattr(mr.threading, "Thread", lambda **kw: type("T", (), {"start": lambda s: started.append(kw["name"])})())
    lib = _Glibc()
    return mr.start(env, lib), lib.heaps, started


def test_two_heaps_unless_somebody_chose(monkeypatch):
    for env, count in [({}, 2), ({"SOULSYNC_MALLOC_ARENAS": "4"}, 4), ({"SOULSYNC_MALLOC_ARENAS": "lots"}, 2)]:
        assert _start(env, monkeypatch) == (True, [(-8, count)], ["memory-return"])
    # their own number stands, and freed memory is still handed back
    assert _start({"MALLOC_ARENA_MAX": "8"}, monkeypatch) == (True, [], ["memory-return"])
    assert _start({"SOULSYNC_MALLOC_ARENAS": "0"}, monkeypatch) == (False, [], [])


def test_nothing_to_do_without_glibc(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert mr.start({}) is False


def test_it_asks_only_after_real_growth():
    lib, sizes = _Glibc(), iter([300, 340, 370, 310, 330, 290, 350, 355, 300])
    r = mr.Returner(lib.malloc_trim, lambda: next(sizes) * MB)
    assert r.tick() is False        # 300: the first look
    assert r.tick() is False        # 340
    assert r.tick() is True         # 370, and 310 after
    assert r.tick() is False        # 330: 20 more than it was left at
    assert r.tick() is False        # 290: down by itself, so it counts from there
    assert r.tick() is False        # 350: 60 more
    assert r.tick() is True         # 355
    assert lib.trims == 2


def test_the_server_starts_it_before_it_loads_the_app():
    src = (ROOT / "wsgi.py").read_text(encoding="utf-8")
    assert src.index("\nmemory_return.start()") < src.index("\napplication = ")


CODE = """
import gc, json, sys, threading
sys.path.insert(0, %r)
from core import memory_return as mr
if mr._glibc() is None: print(-1); raise SystemExit
if sys.argv[1] == "on": mr.start({})
base = mr.resident_bytes(); turn = threading.Semaphore(4); cache = []
def work(k):
    for i in range(3):
        with turn:
            rows = [[n, "artist %%d" %% (n %% 900), "title %%d" %% n * 3, "https://img/%%032x" %% n] for n in range(20000)]
            page = json.loads(json.dumps(rows)); cache.append([bytes(600 + n * 60) for n in range(60)]); del cache[:-20]
            big = [bytes(600 + n * 40) for n in range(1200)]
ts = [threading.Thread(target=work, args=(k,)) for k in range(24)]
[t.start() for t in ts]; [t.join() for t in ts]
rows = page = None; gc.collect()
if sys.argv[1] == "on": mr.Returner(mr._glibc().malloc_trim, iter([0, 1 << 40, 0]).__next__).tick() or mr._glibc().malloc_trim(0)
print((mr.resident_bytes() - base) // 1048576)
""" % str(ROOT)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="glibc only")
def test_threads_give_their_memory_back():
    """the real thing, each in a process of its own"""
    kept = {how: int(subprocess.run([sys.executable, "-c", CODE, how], capture_output=True, text=True,
                                    timeout=60, check=True).stdout) for how in ("on", "off")}
    if kept["on"] < 0:
        pytest.skip("not glibc")
    assert kept["on"] < 90 and kept["on"] < kept["off"]
