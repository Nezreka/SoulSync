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


# --- one board and one login per configured client (round 2) ------------------
# the factories build a new adapter on every call, so a board or a login kept
# on the adapter was one per download again in production

from core.torrent_clients import status_board as sb  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_registry():
    sb.reset_shared()
    yield
    sb.reset_shared()


def _config(monkeypatch, values):
    from core.settings import config_manager
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: values.get(key, default))


def test_thirty_downloads_each_building_its_adapter_cost_one_read_and_one_login(monkeypatch):
    import core.torrent_clients as tc
    import core.torrent_clients.qbittorrent as q
    _config(monkeypatch, {"torrent_client.type": "qbittorrent", "torrent_client.url": "http://qbit:8080",
                          "torrent_client.username": "admin", "torrent_client.password": "pw"})
    logins, infos = [], []
    lock = threading.Lock()

    def make_session():
        s = MagicMock()

        def post(url, **kw):
            with lock:
                logins.append(url)
            time.sleep(0.05)
            return _resp(200)

        def request(method, url, **kw):
            if url.endswith("/api/v2/torrents/info"):
                with lock:
                    infos.append(kw["params"]["hashes"])
                time.sleep(0.3)
                return _resp(200, [_qbit_item(h) for h in kw["params"]["hashes"].split("|")])
            return _resp(404)
        s.post.side_effect = post
        s.request.side_effect = request
        s.cookies.get.return_value = "sid"
        return s
    monkeypatch.setattr(q.http_requests, "Session", make_session)

    hashes = [f"{i:040x}" for i in range(30)]
    board = sb.board_of(tc.get_active_adapter())
    for h in hashes:          # the steady state: every download already watched
        board._watched[h] = board._now()
    out = {}

    def poll(h):
        out[h] = tc.get_active_adapter()._get_status_sync(h)   # a new adapter, as each worker gets
    threads = [threading.Thread(target=poll, args=(h,)) for h in hashes]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(infos) == 1, infos
    assert len(logins) == 1, logins
    assert all(out[h] is not None and out[h].download_speed == 50000 for h in hashes)


def test_two_clients_never_share_and_new_credentials_start_over(monkeypatch):
    import core.torrent_clients as tc
    values = {"torrent_client.type": "qbittorrent", "torrent_client.url": "http://qbit:8080",
              "torrent_client.username": "admin", "torrent_client.password": "pw"}
    _config(monkeypatch, values)
    one = sb.board_of(tc.get_active_adapter())
    assert sb.board_of(tc.get_active_adapter()) is one
    values["torrent_client.url"] = "http://other:8080"
    assert sb.board_of(tc.get_active_adapter()) is not one
    values["torrent_client.url"] = "http://qbit:8080"
    values["torrent_client.password"] = "changed"
    assert sb.board_of(tc.get_active_adapter()) is not one
    # the password itself is never kept, only a hash of it
    assert all("changed" not in str(k) and k[3] != "pw" for k in sb._SHARED)


def test_a_read_that_breaks_never_leaves_the_board_stuck():
    class Bad:
        @property
        def id(self):
            raise RuntimeError("bad row")
    calls = []

    def fetch(ids):
        calls.append(ids)
        return [Bad()]
    board = StatusBoard(fetch, wait_timeout=30)
    assert board.get("aa") is None
    t0 = time.monotonic()
    assert board.get("aa") is None        # reads again, never waits on a dead read
    assert time.monotonic() - t0 < 5
    assert len(calls) == 2


def test_waiters_wait_as_long_as_the_read_can_take():
    assert sb.wait_timeout_for(15, 0) == sb.wait_timeout_for(15, 100)
    assert sb.wait_timeout_for(15, 250) > sb.wait_timeout_for(15, 100)
    assert sb.wait_timeout_for(15, 30) >= 15 * 2   # a login and a read


def test_removed_and_paused_torrents_leave_the_read():
    a = _qbit()
    a._call = lambda *args, **kw: _resp(200)
    a._stop_start = lambda *args: True
    board = sb.board_of(a)
    board._watched["aa"] = board._now()
    board._watched["bb"] = board._now()
    a._remove_sync("aa", False)
    a._pause_sync("bb")
    assert "aa" not in board._watched and "bb" not in board._watched


# --- round 3: logins that survive sharing ---------------------------------------

class _DelugeWeb:
    """a deluge web api: a session is good once auth.login said yes, until
    expire() drops every cookie it handed out"""

    def __init__(self):
        self.logins = 0
        self.calls = []
        self.good = set()
        self.denied = 0
        self.lock = threading.Lock()

    def expire(self):
        with self.lock:
            self.good.clear()

    def session(self):
        web = self
        s = MagicMock()

        def post(url, json=None, **kw):
            method = json["method"]
            with web.lock:
                web.calls.append(method)
                if method == "auth.login":
                    web.logins += 1
                    web.good.add(id(s))
                    return _resp(200, {"result": True, "error": None, "id": json["id"]})
                authed = id(s) in web.good
            time.sleep(0.02)
            if not authed:
                with web.lock:
                    web.denied += 1
                return _resp(200, {"result": None, "id": json["id"],
                                   "error": {"message": "Not authenticated", "code": 1}})
            if method == "core.get_torrents_status":
                ids = json["params"][0].get("id") or []
                return _resp(200, {"result": {h: {"name": h, "state": "Downloading", "progress": 40.0,
                                                  "total_size": 10, "total_done": 4,
                                                  "download_payload_rate": 9} for h in ids},
                                   "error": None, "id": json["id"]})
            if method == "core.add_torrent_magnet":
                return _resp(200, {"result": "ab" * 20, "error": None, "id": json["id"]})
            return _resp(200, {"result": True, "error": None, "id": json["id"]})
        s.post.side_effect = post
        return s


def _deluge_config(monkeypatch):
    import core.torrent_clients.deluge as d
    _config(monkeypatch, {"torrent_client.type": "deluge", "torrent_client.url": "http://deluge:8112",
                          "torrent_client.password": "pw"})
    web = _DelugeWeb()
    monkeypatch.setattr(d.http_requests, "Session", web.session)
    return web


def test_deluge_a_poll_before_any_add_logs_in_once_and_works(monkeypatch):
    # a restart resumes polling before anything is added: the first call must
    # log in, not publish a bare session every other call then shares
    import core.torrent_clients as tc
    web = _deluge_config(monkeypatch)
    st = tc.get_active_adapter()._get_status_sync("aa")
    assert st is not None and st.download_speed == 9
    assert tc.get_active_adapter()._add_torrent_sync("magnet:?xt=urn:btih:ab", "music", None) == "ab" * 20
    assert web.logins == 1, web.calls
    # it logged in first: no call went out on a session that wasn't logged in
    assert web.calls[0] == "auth.login" and web.denied == 0, web.calls


def test_deluge_an_expired_session_logs_in_again_once(monkeypatch):
    import core.torrent_clients as tc
    web = _deluge_config(monkeypatch)
    assert tc.get_active_adapter()._get_all_sync() == []
    web.expire()
    out = []

    def call():
        out.append(tc.get_active_adapter()._rpc_sync("web.connected", []))
    threads = [threading.Thread(target=call) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert out == [True] * 12
    assert web.logins == 2, web.calls       # the first login and one more


def test_qbit_a_client_that_is_down_costs_one_login_not_one_each(monkeypatch):
    import core.torrent_clients.qbittorrent as q
    a = _qbit()
    logins = []
    lock = threading.Lock()

    def make_session():
        s = MagicMock()

        def post(url, **kw):
            with lock:
                logins.append(url)
            time.sleep(0.4)            # the login's timeout
            raise ConnectionError("refused")
        s.post.side_effect = post
        return s
    monkeypatch.setattr(q.http_requests, "Session", make_session)
    out = []
    t0 = time.monotonic()
    threads = [threading.Thread(target=lambda: out.append(a._call("GET", "/api/v2/torrents/info")))
               for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    took = time.monotonic() - t0
    assert out == [None] * 10
    assert len(logins) == 1, len(logins)
    assert took < 2.0, took          # one timeout, not ten in a row
    # a poll right after doesn't wait out another timeout
    assert a._call("GET", "/api/v2/torrents/info") is None
    assert len(logins) == 1
    # but a connection test the user asked for tries again
    assert a._check_connection_sync() is False
    assert len(logins) == 2


def test_a_paused_torrent_is_read_again_not_reported_gone():
    # the seeding check calls get right after a pause: an id left in the last
    # read's asked list came back None ("gone") and the torrent was released
    calls = []

    def fetch(ids):
        calls.append(list(ids))
        return [_st(i, state="paused") for i in ids]
    board = StatusBoard(fetch, max_age=60)
    assert board.get("bb") is not None
    board.forget("bb")
    st = board.get("bb")
    assert st is not None and st.state == "paused"
    assert len(calls) == 2


def test_the_adapter_reads_a_paused_torrent_again():
    a = _qbit()
    a._stop_start = lambda *args: True
    a._fetch_many_sync = lambda ids: [_st(i, state="paused") for i in ids]
    board = sb.board_of(a)
    board._max_age = 60
    assert a._get_status_sync("bb") is not None
    a._pause_sync("bb")
    assert a._get_status_sync("bb") is not None


def test_shared_entries_nobody_uses_are_dropped():
    old = sb.shared_client("qbittorrent", "http://qbit:8080", "admin", "old")
    old.used -= sb._IDLE_SECONDS + 1
    new = sb.shared_client("qbittorrent", "http://qbit:8080", "admin", "new")
    assert old.key not in sb._SHARED and new.key in sb._SHARED
    # the one asked for is never the one dropped
    new.used -= sb._IDLE_SECONDS + 1
    assert sb.shared_client("qbittorrent", "http://qbit:8080", "admin", "new") is new


@pytest.mark.parametrize("poll", [1.0, 2.0])
def test_one_failed_login_never_fails_a_download(monkeypatch, poll):
    # every poll inside the "login just failed" window is a miss to the
    # download, and enough misses fail it as gone from the client. one failed
    # login (qbittorrent restarting) must leave misses to spare
    import core.torrent_clients.qbittorrent as q
    from core.download_plugins.album_bundle import TransientMissCounter
    _config(monkeypatch, {"download_source.album_bundle_poll_interval_seconds": poll})
    clock = _Clock()
    monkeypatch.setattr(sb, "_clock", clock)
    logins = []

    def make_session():
        s = MagicMock()

        def post(url, **kw):
            logins.append(url)
            if len(logins) == 1:
                raise ConnectionError("restarting")
            return _resp(200)
        s.post.side_effect = post
        s.request.return_value = _resp(200)
        s.cookies.get.return_value = "sid"
        return s
    monkeypatch.setattr(q.http_requests, "Session", make_session)
    a = _qbit()
    misses = TransientMissCounter()
    assert misses.threshold == 5
    seen = []
    for _ in range(20):
        ok = a._call("GET", "/api/v2/torrents/info") is not None
        seen.append(ok)
        if ok:
            misses.reset()
        else:
            assert not misses.record_miss(), f"failed as gone at poll {len(seen)}: {seen}"
        clock.t += poll
    assert seen[0] is False and seen[-1] is True
    assert len(logins) == 2


def test_the_failed_login_window_stays_inside_the_miss_threshold(monkeypatch):
    values = {"download_source.album_bundle_poll_interval_seconds": 1,
              "download_source.album_bundle_transient_miss_threshold": 5}
    _config(monkeypatch, values)
    assert sb.login_retry_after() == 2.0
    values["download_source.album_bundle_poll_interval_seconds"] = 30
    assert sb.login_retry_after() == sb.LOGIN_RETRY_AFTER      # capped
    values["download_source.album_bundle_transient_miss_threshold"] = 2
    assert sb.login_retry_after() == 1.0                       # floor


def test_status_board_query_distinguishes_answered_from_failed():
    board = StatusBoard(lambda ids: [_st("aa")])
    assert board.query("") == (None, False)
    st, answered = board.query("aa")
    assert answered is True and st is not None and st.id == "aa"
    assert board.query("missing") == (None, True)

    fail_board = StatusBoard(lambda ids: None)
    assert fail_board.query("aa") == (None, False)

    def boom(_ids):
        raise RuntimeError("client down")

    err_board = StatusBoard(boom)
    assert err_board.query("aa") == (None, False)

    started = threading.Event()
    release = threading.Event()

    def slow_fail(ids):
        started.set()
        release.wait(2)
        return None

    wait_board = StatusBoard(slow_fail, wait_timeout=0.05)
    t = threading.Thread(target=lambda: wait_board.query("aa"))
    t.start()
    started.wait(2)
    # Waiter times out before slow fetch finishes -> (None, False)
    assert wait_board.query("bb") == (None, False)
    release.set()
    t.join(5)


def test_adapters_get_status_checked_distinguishes_failure_from_forgotten():
    import asyncio

    qb = _qbit()
    qb_sess = MagicMock()
    qb_sess.request.return_value = _resp(500)
    qb._session = qb_sess
    assert asyncio.run(qb.get_status_checked("aa")) == (None, False)

    qb_ok = _qbit()
    qb_ok_sess = MagicMock()
    qb_ok_sess.request.return_value = _resp(200, [])
    qb_ok._session = qb_ok_sess
    assert asyncio.run(qb_ok.get_status_checked("aa")) == (None, True)

    tr = TransmissionAdapter.__new__(TransmissionAdapter)
    tr._rpc = lambda *_a, **_k: None
    assert asyncio.run(tr.get_status_checked("aa")) == (None, False)

    tr_ok = TransmissionAdapter.__new__(TransmissionAdapter)
    tr_ok._rpc = lambda *_a, **_k: {"torrents": []}
    assert asyncio.run(tr_ok.get_status_checked("aa")) == (None, True)

    dl = DelugeAdapter.__new__(DelugeAdapter)
    dl._rpc_sync = lambda *_a, **_k: None
    assert asyncio.run(dl.get_status_checked("aa")) == (None, False)

    dl_ok = DelugeAdapter.__new__(DelugeAdapter)
    dl_ok._rpc_sync = lambda *_a, **_k: {}
    assert asyncio.run(dl_ok.get_status_checked("aa")) == (None, True)
