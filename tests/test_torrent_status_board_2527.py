"""#2527: with many downloads at once the Downloads page lost track of the
torrent client while the Clients tab (one read of everything) was right.

Every download polled its own torrent, so 20-30 grabs meant 15+ requests a
second queued on eight control threads behind a 15s timeout, and rows showed
whatever they last managed to read. Now one batched, single-flight read
serves every poll, and a 403 doesn't make every poller log in again."""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock

import pytest

from core.torrent_clients.base import TorrentStatus
from core.torrent_clients.deluge import DelugeAdapter
from core.torrent_clients.qbittorrent import QBittorrentAdapter
from core.torrent_clients.status_board import StatusBoard
from core.torrent_clients.transmission import TransmissionAdapter


def _st(tid, progress=0.5, speed=1000, state="downloading"):
    return TorrentStatus(id=tid, name=tid, state=state, progress=progress, size=100,
                         downloaded=int(progress * 100), download_speed=speed, upload_speed=0)


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# --- the board ---------------------------------------------------------------

def test_many_pollers_at_once_share_one_read():
    calls = []
    gate = threading.Event()

    def fetch(ids):
        calls.append(list(ids))
        gate.wait(2)           # a slow client: everyone arrives while this read is out
        return [_st(i) for i in ids]

    board = StatusBoard(fetch, max_age=5.0)
    board.get("h0")            # first ask: watched from now on
    calls.clear()
    board._at = float("-inf")  # stale, so the next asks need a read
    ids = [f"h{i}" for i in range(30)]
    for i in ids:              # all thirty are being watched
        board._watched[i] = board._now()
    out = {}
    threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, board.get(i))) for i in ids]
    for t in threads:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in threads:
        t.join(5)
    assert len(calls) == 1, calls          # one read for thirty pollers
    assert sorted(calls[0]) == sorted(ids)
    assert all(out[i] is not None and out[i].id == i for i in ids)


def test_a_fresh_read_is_reused_and_a_stale_one_refreshed():
    clock = _Clock()
    calls = []
    board = StatusBoard(lambda ids: calls.append(list(ids)) or [_st(i) for i in ids],
                        max_age=1.0, now=clock)
    assert board.get("a").id == "a"
    assert board.get("a").id == "a"
    assert len(calls) == 1
    clock.t += 1.5
    board.get("a")
    assert len(calls) == 2


def test_a_failed_read_is_unknown_not_gone():
    board = StatusBoard(lambda ids: None)
    assert board.get("a") is None
    # and the next poll tries again rather than trusting a failed snapshot
    calls = []
    board._fetch_many = lambda ids: calls.append(1) or [_st(i) for i in ids]
    assert board.get("a").id == "a"
    assert calls == [1]


def test_a_torrent_missing_from_a_good_read_is_gone():
    board = StatusBoard(lambda ids: [_st("a")])
    assert board.get("a").id == "a"
    assert board.get("b") is None   # asked about, not in the answer


def test_a_torrent_added_mid_read_gets_its_own_next_read():
    started = threading.Event()
    release = threading.Event()
    calls = []

    def fetch(ids):
        calls.append(list(ids))
        if len(calls) == 1:
            started.set()
            release.wait(2)
        return [_st(i) for i in ids]

    board = StatusBoard(fetch)
    t = threading.Thread(target=lambda: board.get("old"))
    t.start()
    started.wait(2)
    res = {}
    t2 = threading.Thread(target=lambda: res.__setitem__("new", board.get("new")))
    t2.start()
    time.sleep(0.1)
    release.set()
    t.join(5)
    t2.join(5)
    assert res["new"] is not None and res["new"].id == "new"
    assert "new" in calls[-1]


def test_hashes_match_whatever_their_case():
    board = StatusBoard(lambda ids: [_st("abcdef")])
    assert board.get("ABCDEF").id == "abcdef"


# --- qBittorrent ---------------------------------------------------------------

def _resp(code, body=None):
    r = MagicMock()
    r.status_code = code
    r.ok = 200 <= code < 400
    r.json.return_value = body
    r.text = ""
    return r


def _qbit():
    a = QBittorrentAdapter.__new__(QBittorrentAdapter)
    a._session = None
    a._session_lock = threading.Lock()
    a._url = "http://qbit:8080"
    a._username = "admin"
    a._password = "x"
    a._category = "soulsync"
    a._save_path = ""
    a._start_torrents = False
    return a


def _qbit_item(h, progress=0.4, state="downloading", dlspeed=50000):
    return {"hash": h, "name": h, "state": state, "progress": progress, "size": 1000,
            "downloaded": int(progress * 1000), "dlspeed": dlspeed, "upspeed": 0,
            "num_seeds": 3, "num_leechs": 1, "eta": 60, "save_path": "/dl"}


def test_qbit_thirty_parallel_polls_cost_one_info_request():
    a = _qbit()
    a._board = StatusBoard(a._fetch_many_sync, max_age=5.0)
    infos = []
    lock = threading.Lock()

    def request(method, url, **kw):
        if url.endswith("/api/v2/torrents/info"):
            with lock:
                infos.append(kw.get("params", {}).get("hashes", ""))
            time.sleep(0.3)   # qBittorrent under load
            return _resp(200, [_qbit_item(h) for h in kw["params"]["hashes"].split("|")])
        return _resp(404)

    sess = MagicMock()
    sess.request.side_effect = request
    a._session = sess
    hashes = [f"{i:040x}" for i in range(30)]
    for h in hashes:
        a._board._watched[h] = a._board._now()
    out = {}
    threads = [threading.Thread(target=lambda h=h: out.__setitem__(h, a._get_status_sync(h)))
               for h in hashes]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(infos) == 1, infos
    assert sorted(infos[0].split("|")) == sorted(hashes)
    assert all(out[h].download_speed == 50000 and abs(out[h].progress - 0.4) < 1e-9 for h in hashes)


def test_qbit_a_failed_read_is_none_and_not_empty():
    a = _qbit()
    sess = MagicMock()
    sess.request.return_value = _resp(500)
    a._session = sess
    assert a._fetch_many_sync(["aa"]) is None
    assert a._get_status_sync("aa") is None


def test_qbit_expired_session_logs_in_once_for_many_pollers():
    a = _qbit()
    logins = []
    expired = MagicMock()
    # every poller is already out on the old session before the first answer
    stagger = iter([0.15 + i * 0.03 for i in range(40)])
    stagger_lock = threading.Lock()

    def late_403(*a, **kw):
        # requests already out on the old session come back at different
        # times, some after another poller has logged in again
        with stagger_lock:
            delay = next(stagger)
        time.sleep(delay)
        return _resp(403)
    expired.request.side_effect = late_403

    def make_session():
        s = MagicMock()

        def post(url, **kw):
            logins.append(1)
            time.sleep(0.05)
            return _resp(200)
        s.post.side_effect = post
        s.request.return_value = _resp(200, [])
        s.cookies.get.return_value = "sid"
        return s

    a._session = expired
    import core.torrent_clients.qbittorrent as q
    orig = q.http_requests.Session
    q.http_requests.Session = make_session
    try:
        threads = [threading.Thread(target=lambda: a._call("GET", "/api/v2/app/version"))
                   for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
    finally:
        q.http_requests.Session = orig
    assert len(logins) == 1, f"{len(logins)} logins for one expired session"


# --- Transmission + Deluge ------------------------------------------------------

def test_transmission_reads_every_watched_torrent_in_one_call():
    a = TransmissionAdapter.__new__(TransmissionAdapter)
    seen = []

    def rpc(method, args):
        seen.append((method, list(args.get("ids") or [])))
        return {"torrents": [{"hashString": h, "name": h, "status": 4, "percentDone": 0.5,
                              "totalSize": 10, "downloadedEver": 5, "rateDownload": 7,
                              "rateUpload": 0} for h in args["ids"]]}
    a._rpc = rpc
    out = a._fetch_many_sync(["a1", "b2"])
    assert seen == [("torrent-get", ["a1", "b2"])]
    assert {s.id for s in out} == {"a1", "b2"}


def test_deluge_reads_every_watched_torrent_in_one_call():
    a = DelugeAdapter.__new__(DelugeAdapter)
    seen = []

    def rpc(method, params):
        seen.append((method, params[0]))
        return {h: {"name": h, "state": "Downloading", "progress": 50.0, "total_size": 10,
                    "total_done": 5, "download_payload_rate": 7} for h in params[0]["id"]}
    a._rpc_sync = rpc
    out = a._fetch_many_sync(["a1", "b2"])
    assert seen == [("core.get_torrents_status", {"id": ["a1", "b2"]})]
    assert {s.id for s in out} == {"a1", "b2"}


@pytest.mark.parametrize("cls", [QBittorrentAdapter, TransmissionAdapter, DelugeAdapter])
def test_an_adapter_built_without_init_still_gets_a_board(cls):
    a = cls.__new__(cls)
    a._fetch_many_sync = lambda ids: [_st(i) for i in ids]
    assert a._get_status_sync("x").id == "x"
