"""a FlareSolverr session is a whole Chrome. SoulSync closed it after every EXT.to
search, so the wishlist's parallel searches kept being the first to ask for it.
two first requests at once start two browsers and FlareSolverr forgets one:
14 browsers and 16 GB in ten minutes."""

import threading
import time

import pytest

import core.flaresolverr as fs
import core.video.extto_search as extto

PAGE = '<a href="/a-film-2020-1080p-1014669/">A Film 2020 1080p</a><span>1.95 GB</span>'


class Solver:
    """FlareSolverr's side: what it was asked, and what was open at the time"""

    def __init__(self, page_seconds=0.0):
        self.asked, self.loading, self.overlap, self.page_seconds = [], 0, [], page_seconds
        self.lock = threading.Lock()

    def post(self, url, json=None, timeout=None):
        with self.lock:
            if self.loading:
                self.overlap.append(json["cmd"])
            self.asked.append((json["cmd"], json["session"]))
            self.loading += 1
        time.sleep(self.page_seconds)
        with self.lock:
            self.loading -= 1

        class R:
            status_code = 200

            @staticmethod
            def json():
                return {"status": "ok", "solution": {"status": 200, "response": PAGE, "url": "https://ext.to/"}}
        return R()

    def count(self, cmd):
        return sum(1 for c, _ in self.asked if c == cmd)


@pytest.fixture
def solver(monkeypatch):
    s = Solver()
    monkeypatch.setattr(fs.requests, "post", s.post)
    monkeypatch.setattr(fs, "_sessions", {})
    yield s
    for session in fs._sessions.values():
        if session.timer:
            session.timer.cancel()


def search(q="a film"):
    return extto.extto_search(q, flaresolverr="http://solver:8191", timeout=5,
                              resolve_magnets=False, max_candidates=1)


def test_a_run_of_searches_keeps_one_browser(solver):
    for n in range(5):
        assert search(f"film {n}")["live"]
    assert solver.count("request.get") == 5
    assert solver.count("sessions.destroy") == 0


def test_searches_at_the_same_time_take_turns(solver):
    solver.page_seconds = 0.03
    got = []
    threads = [threading.Thread(target=lambda: got.append(search().get("live"))) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert got == [True] * 6
    assert solver.overlap == []


def test_throwing_a_browser_away_waits_for_the_page_in_it(solver):
    solver.page_seconds = 0.1
    client = extto.FlareSolverrClient("http://solver:8191", timeout=5)
    t = threading.Thread(target=client.request, args=("GET", "https://ext.to/"))
    t.start()
    time.sleep(0.03)
    extto.FlareSolverrClient("http://solver:8191", timeout=5).close()
    t.join(5)
    assert [c for c, _ in solver.asked] == ["request.get", "sessions.destroy"]
    assert solver.overlap == []


def test_the_browser_closes_once_nobody_uses_it(solver, monkeypatch):
    monkeypatch.setattr(fs, "IDLE_CLOSE", 0.25)
    search()
    time.sleep(0.15)
    search()                                      # still wanted: the wait starts over
    time.sleep(0.15)
    assert solver.count("sessions.destroy") == 0
    deadline = time.time() + 5
    while not solver.count("sessions.destroy") and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.4)
    assert solver.count("sessions.destroy") == 1  # once, not every few minutes
    search()                                      # and the next search simply opens another
    assert solver.count("request.get") == 3
    assert fs._sessions[("http://solver:8191", "soulsync-extto")].timer is not None


def test_a_search_that_waits_too_long_says_so(solver):
    client = extto.FlareSolverrClient("http://solver:8191", timeout=-4.95)   # waits 0.1s for its turn
    session = fs._session("http://solver:8191", "soulsync-extto")
    held, done = threading.Event(), threading.Event()

    def hold():
        with session.turn:
            held.set()
            done.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    held.wait(5)
    try:
        with pytest.raises(RuntimeError, match="busy"):
            client.request("GET", "https://ext.to/")
    finally:
        done.set()
        t.join(5)


def test_each_site_has_its_own_browser(solver):
    search()
    fs.FlareSolverrClient("http://solver:8191", session_id="soulsync-beatport").request("GET", "https://x/")
    assert {s for _, s in solver.asked} == {"soulsync-extto", "soulsync-beatport"}
    assert len(fs._sessions) == 2
