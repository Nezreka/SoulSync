"""Regression tests for idle-client gating on the background WebSocket push
loops in web_server.py.

These loops used to run their full cadence (0.5s-10s, forever) regardless of
whether any browser had a socket open — the heaviest, _emit_rate_monitor_loop,
polled ~15 services' rates plus full enrichment status every second even with
zero clients connected. Each loop now checks _has_connected_clients() and
skips the expensive gather/emit work when nobody is listening.

A few loops mix broadcast with functional side effects that must keep running
regardless of listeners (enrichment auto-pause/resume during downloads, the
DB-update stall self-heal). Those tests assert the functional half still runs
with zero clients while the broadcast half is skipped.

Runs the real web_server module code directly (not the fake app in
conftest.py), by driving exactly one loop iteration: patch socketio.sleep to
raise after the first tick so the `while` loop body runs once and then exits.
"""

from unittest.mock import MagicMock

import pytest

import web_server


class _StopAfterOneTick(Exception):
    """Sentinel used to escape a loop's `while True` after one body execution."""


def _run_one_tick(loop_fn):
    """Call loop_fn(), letting its first socketio.sleep() call succeed and its
    second raise, so exactly one iteration of the loop body executes."""
    calls = {"n": 0}

    def fake_sleep(_seconds):
        calls["n"] += 1
        if calls["n"] > 1:
            raise _StopAfterOneTick()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(web_server.socketio, "sleep", fake_sleep)
        with pytest.raises(_StopAfterOneTick):
            loop_fn()


@pytest.fixture(autouse=True)
def _clean_shared_state():
    """Isolate the module-level sets these loops read/mutate across tests."""
    def _clear():
        web_server._connected_sids.clear()
        web_server._resting_sids.clear()
        web_server._download_auto_paused.discard("musicbrainz")
        web_server._download_yield_override.discard("musicbrainz")
        web_server._auto_yield_cause.pop("musicbrainz", None)

    _clear()
    yield
    _clear()


def test_has_connected_clients_reflects_sid_set():
    assert web_server._has_connected_clients() is False
    web_server._connected_sids.add("sid-1")
    assert web_server._has_connected_clients() is True
    web_server._connected_sids.discard("sid-1")
    assert web_server._has_connected_clients() is False


def test_rate_monitor_loop_skips_work_with_no_clients(monkeypatch):
    """The heaviest loop (1s cadence): with zero clients, it must not touch
    the rate tracker or emit anything."""
    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)

    fake_tracker = MagicMock()
    monkeypatch.setitem(
        __import__("sys").modules,
        "core.api_call_tracker",
        MagicMock(api_call_tracker=fake_tracker),
    )

    assert web_server._has_connected_clients() is False
    _run_one_tick(web_server._emit_rate_monitor_loop)

    fake_tracker.get_all_rates.assert_not_called()
    fake_emit.assert_not_called()


def test_rate_monitor_loop_emits_with_a_connected_client(monkeypatch):
    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)

    fake_tracker = MagicMock()
    fake_tracker.get_all_rates.return_value = {}
    monkeypatch.setitem(
        __import__("sys").modules,
        "core.api_call_tracker",
        MagicMock(api_call_tracker=fake_tracker),
    )

    web_server._connected_sids.add("sid-1")
    _run_one_tick(web_server._emit_rate_monitor_loop)

    fake_tracker.get_all_rates.assert_called_once()
    fake_emit.assert_called_once()
    assert fake_emit.call_args[0][0] == "rate-monitor:update"
    # #2208: api rates, worker states and the spotify ban are the admins'
    assert fake_emit.call_args.kwargs.get("to") == web_server.ADMIN_SOCKET_ROOM


def test_enrichment_status_loop_still_auto_pauses_with_no_clients(monkeypatch):
    """The enrichment loop's auto-pause/resume of workers during active
    downloads is functional, not UI — it must run even with zero clients,
    while the stats-gather + emit half must be skipped."""
    fake_worker = MagicMock()
    fake_worker.paused = False
    monkeypatch.setattr(web_server, "mb_worker", fake_worker)
    monkeypatch.setattr(web_server, "_has_active_downloads", lambda: True)
    monkeypatch.setattr(web_server, "_has_active_discovery", lambda: False)

    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)

    assert web_server._has_connected_clients() is False
    _run_one_tick(web_server._emit_enrichment_status_loop)

    assert fake_worker.paused is True, "auto-pause must run regardless of listeners"
    fake_worker.get_stats.assert_not_called()
    fake_emit.assert_not_called()


def test_enrichment_status_loop_emits_with_a_connected_client(monkeypatch):
    fake_worker = MagicMock()
    fake_worker.paused = False
    fake_worker.get_stats.return_value = {}
    monkeypatch.setattr(web_server, "mb_worker", fake_worker)
    monkeypatch.setattr(web_server, "_has_active_downloads", lambda: False)
    monkeypatch.setattr(web_server, "_has_active_discovery", lambda: False)

    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)

    web_server._connected_sids.add("sid-1")
    _run_one_tick(web_server._emit_enrichment_status_loop)

    fake_worker.get_stats.assert_called()
    # #2196: worker status is the admins', sent to their room only
    fake_emit.assert_any_call("enrichment:musicbrainz", {}, to=web_server.ADMIN_SOCKET_ROOM)


def test_tool_progress_loop_self_heal_runs_with_no_clients(monkeypatch):
    """The DB-update stall self-heal (#859) is a functional fix, not UI — it
    must run even with zero clients, while the 4 status emits are skipped."""
    heal_called = []
    monkeypatch.setattr(
        web_server, "_check_db_update_stall", lambda: heal_called.append(True)
    )

    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)

    assert web_server._has_connected_clients() is False
    _run_one_tick(web_server._emit_tool_progress_loop)

    assert heal_called == [True]
    fake_emit.assert_not_called()


def test_sync_progress_loop_reconcile_runs_with_no_clients(monkeypatch):
    """The stuck-'syncing'-state reconcile (#972) is a functional self-heal —
    it must run even with zero clients, while the progress emits are skipped."""
    reconcile_called = []
    monkeypatch.setattr(
        web_server,
        "_reconcile_discovery_sync_phases",
        lambda: reconcile_called.append(True),
    )

    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)

    assert web_server._has_connected_clients() is False
    _run_one_tick(web_server._emit_sync_progress_loop)

    assert reconcile_called == [True]
    fake_emit.assert_not_called()


def test_download_status_loop_skips_slskd_poll_with_no_clients(monkeypatch):
    """Follow-up to the original gating PR: this loop's get_cached_transfer_data()
    is a REAL slskd transfers API call (TTL-cached) made every 2s even with zero
    batches — the worst idle offender. With no clients it must not poll slskd or
    emit; download progression doesn't depend on it (workers poll transfers
    themselves)."""
    fake_fetch = MagicMock()
    monkeypatch.setattr(web_server, "get_cached_transfer_data", fake_fetch)

    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)

    assert web_server._has_connected_clients() is False
    _run_one_tick(web_server._emit_download_status_loop)

    fake_fetch.assert_not_called()
    fake_emit.assert_not_called()


def test_download_status_loop_fetches_with_a_connected_client(monkeypatch):
    fake_fetch = MagicMock(return_value={})
    monkeypatch.setattr(web_server, "get_cached_transfer_data", fake_fetch)

    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)

    # a client watching a batch: the transfers are fetched for it
    _rooms(monkeypatch, {None: {'sid-1': 'e1'}, 'batch:x': {'sid-1': 'e1'}})
    web_server._connected_sids.add("sid-1")
    _run_one_tick(web_server._emit_download_status_loop)

    fake_fetch.assert_called_once()


def _rooms(monkeypatch, rooms):
    manager = MagicMock()
    manager.rooms = {'/': rooms}
    monkeypatch.setattr(web_server.socketio, "server", MagicMock(manager=manager), raising=False)


def test_download_status_loop_builds_only_watched_batches(monkeypatch):
    """every batch in memory was built under tasks_lock and emitted every 2 s,
    to rooms nobody was in: 29% of a core live."""
    built = []
    monkeypatch.setattr(web_server, "_build_batch_status_data",
                        lambda bid, batch, live: built.append(bid) or {'phase': 'x'})
    monkeypatch.setattr(web_server, "get_cached_transfer_data", lambda: {})
    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)
    monkeypatch.setattr(web_server, "download_batches", {'a': {}, 'b': {}, 'c': {}})
    _rooms(monkeypatch, {None: {'sid-1': 'e1'}, 'batch:b': {'sid-1': 'e1'}})
    web_server._connected_sids.add("sid-1")
    _run_one_tick(web_server._emit_download_status_loop)
    assert built == ['b']
    assert [c.kwargs['room'] for c in fake_emit.call_args_list] == ['batch:b']


def test_download_status_loop_does_nothing_when_no_batch_is_watched(monkeypatch):
    fetch = MagicMock(return_value={})
    monkeypatch.setattr(web_server, "get_cached_transfer_data", fetch)
    monkeypatch.setattr(web_server, "_build_batch_status_data", MagicMock())
    monkeypatch.setattr(web_server, "download_batches", {'a': {}})
    _rooms(monkeypatch, {None: {'sid-1': 'e1'}})
    web_server._connected_sids.add("sid-1")
    _run_one_tick(web_server._emit_download_status_loop)
    fetch.assert_not_called()   # no slskd call for nobody
    web_server._build_batch_status_data.assert_not_called()


def test_download_status_loop_builds_everything_when_rooms_are_unreadable(monkeypatch):
    built = []
    monkeypatch.setattr(web_server, "_build_batch_status_data",
                        lambda bid, batch, live: built.append(bid) or {})
    monkeypatch.setattr(web_server, "get_cached_transfer_data", lambda: {})
    monkeypatch.setattr(web_server.socketio, "emit", MagicMock())
    monkeypatch.setattr(web_server, "download_batches", {'a': {}, 'b': {}})
    monkeypatch.setattr(web_server.socketio, "server", None, raising=False)
    web_server._connected_sids.add("sid-1")
    _run_one_tick(web_server._emit_download_status_loop)
    assert built == ['a', 'b']


# the player lies over the manager in a tab: connected, but nobody there sees
# a gauge or a badge (webui/src/shell/manager-rest.ts says so)

def _says(sid, data):
    with web_server.app.test_request_context('/'):
        web_server.request.sid = sid
        web_server.handle_manager_rest(data)


MANAGER_ONLY_LOOPS = [
    "_emit_service_status_loop", "_emit_watchlist_count_loop", "_emit_system_stats_loop",
    "_emit_activity_feed_loop", "_emit_db_stats_loop", "_emit_wishlist_count_loop",
    "_emit_rate_monitor_loop", "_emit_scan_status_loop", "_emit_tool_progress_loop",
    "_emit_video_enrichment_status_loop",
]


@pytest.mark.parametrize("name", MANAGER_ONLY_LOOPS)
def test_nothing_is_counted_or_sent_when_every_tab_shows_the_player(monkeypatch, name):
    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)
    monkeypatch.setattr(web_server, "_check_db_update_stall", lambda: None)
    asked = MagicMock()
    for helper in ("_build_status_payload", "_build_system_stats", "get_database"):
        monkeypatch.setattr(web_server, helper, asked)

    web_server._connected_sids.update({"tv", "phone"})
    _says("tv", {"on": True})
    _says("phone", {"on": True})
    assert web_server._has_connected_clients() is True
    assert web_server._manager_watched() is False
    _run_one_tick(getattr(web_server, name))

    asked.assert_not_called()
    fake_emit.assert_not_called()


def test_a_tab_with_the_player_is_left_out_while_another_shows_the_manager(monkeypatch):
    fake_emit = MagicMock()
    monkeypatch.setattr(web_server.socketio, "emit", fake_emit)
    monkeypatch.setattr(web_server, "_build_system_stats", lambda: {"n": 1})

    web_server._connected_sids.update({"tv", "desk"})
    _says("tv", {"on": True})
    _run_one_tick(web_server._emit_system_stats_loop)
    fake_emit.assert_called_once_with("dashboard:stats", {"n": 1},
                                      to=web_server.ADMIN_SOCKET_ROOM, skip_sid=["tv"])

    # and it's back in once the player closes
    fake_emit.reset_mock()
    _says("tv", {"on": False})
    _run_one_tick(web_server._emit_system_stats_loop)
    fake_emit.assert_called_once_with("dashboard:stats", {"n": 1},
                                      to=web_server.ADMIN_SOCKET_ROOM)


def test_a_worker_still_pauses_for_a_download_while_every_tab_rests(monkeypatch):
    worker = MagicMock(paused=False)
    monkeypatch.setattr(web_server, "mb_worker", worker)
    monkeypatch.setattr(web_server, "_has_active_downloads", lambda: True)
    monkeypatch.setattr(web_server, "_has_active_discovery", lambda: False)
    monkeypatch.setattr(web_server.socketio, "emit", MagicMock())
    web_server._connected_sids.add("tv")
    _says("tv", {"on": True})
    _run_one_tick(web_server._emit_enrichment_status_loop)
    assert worker.paused is True
    worker.get_stats.assert_not_called()


@pytest.mark.parametrize("odd", [None, "on", {}, {"on": "yes"}, {"on": 1}, []])
def test_anything_but_a_plain_yes_leaves_the_tab_awake(odd):
    web_server._connected_sids.add("tv")
    _says("tv", odd)
    assert web_server._manager_watched() is True


def test_a_tab_that_leaves_is_forgotten():
    web_server._connected_sids.add("tv")
    _says("tv", {"on": True})
    web_server._forget_sid("tv")
    assert not web_server._resting_sids
    # a word that arrives after the goodbye isn't kept either
    _says("tv", {"on": True})
    assert not web_server._resting_sids
