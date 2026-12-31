"""#2614: the discover warmer warmed every shelf as every enabled profile,
every 25 minutes, from 15 seconds after boot. on a 60-profile install that was
1,140 requests a sweep, run through the library upgrade and on top of people
using the app. now: everyone on a small install, the admin and the recently
active on a big one, never during the upgrade, and out of people's way."""

from __future__ import annotations

import sqlite3
import time

import pytest

from core.discovery import warm_scope


@pytest.fixture(autouse=True)
def _fresh():
    warm_scope._reset_for_tests()
    yield
    warm_scope._reset_for_tests()


def _profiles(n, **extra):
    return [{"id": i, "is_admin": i == 1, **extra} for i in range(1, n + 1)]


def test_a_small_install_warms_everyone_enabled():
    profiles = _profiles(warm_scope.ALL_PROFILES_UP_TO) + [{"id": 99, "disabled": 1}]
    ids = [p["id"] for p in warm_scope.profiles_to_warm(profiles)]
    assert ids == list(range(1, warm_scope.ALL_PROFILES_UP_TO + 1))


def test_a_big_install_warms_the_admin_and_the_recently_active():
    profiles = _profiles(60)
    warm_scope.note_request_end(warm_scope.note_request_start(17))
    ids = [p["id"] for p in warm_scope.profiles_to_warm(profiles)]
    assert ids == [1, 17]


def test_someone_not_seen_for_days_stops_being_warmed():
    profiles = _profiles(60)
    warm_scope.note_request_start(17)
    later = time.time() + (warm_scope.ACTIVE_HOURS + 1) * 3600
    assert [p["id"] for p in warm_scope.profiles_to_warm(profiles, now=later)] == [1]


class _Db:
    def __init__(self, rows):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE profile_devices (id TEXT, owner_id INTEGER, "
                          "last_seen TIMESTAMP, revoked_at TIMESTAMP)")
        self.conn.executemany("INSERT INTO profile_devices VALUES (?,?,?,?)", rows)

    def _get_connection(self):
        return self.conn


def test_a_signed_in_device_seen_lately_counts_as_active():
    db = _Db([
        ("a", 30, "2999-01-01 00:00:00", None),            # seen now
        ("b", 31, "2000-01-01 00:00:00", None),            # long gone
        ("c", 32, "2999-01-01 00:00:00", "2999-01-01"),     # revoked
    ])
    ids = [p["id"] for p in warm_scope.profiles_to_warm(_profiles(60), db)]
    assert ids == [1, 30]


def test_no_devices_table_is_no_signal_not_a_crash():
    class Broken:
        def _get_connection(self):
            raise sqlite3.OperationalError("no such table")
    assert [p["id"] for p in warm_scope.profiles_to_warm(_profiles(60), Broken())] == [1]


def test_the_warmer_waits_while_someone_is_waiting_on_a_page():
    clock = [100.0]
    token = warm_scope.note_request_start(2, now=clock[0])
    slept = []

    def sleep(s):
        slept.append(s)
        clock[0] += s
        if len(slept) == 3:
            warm_scope.note_request_end(token)

    assert warm_scope.wait_for_quiet(sleep=sleep, clock=lambda: clock[0]) is True
    assert len(slept) == 3


def test_it_gives_up_waiting_instead_of_stalling_forever():
    clock = [100.0]
    warm_scope.note_request_start(2, now=clock[0])

    def sleep(s):
        clock[0] += s

    assert warm_scope.wait_for_quiet(max_wait=2.0, sleep=sleep, clock=lambda: clock[0]) is False


def test_a_long_open_stream_does_not_count_as_busy():
    warm_scope.note_request_start(2, now=0.0)
    assert warm_scope.people_busy(now=1.0) is True
    assert warm_scope.people_busy(now=warm_scope.BUSY_REQUEST_SECONDS + 1) is False

def test_a_buffering_player_can_delay_warmup_but_never_forever(monkeypatch):
    from core.background_work import governor
    from types import SimpleNamespace
    checks = []
    clock = [0.0]
    monitor = SimpleNamespace(pressed=lambda cost: checks.append(cost) or "buffering")
    monkeypatch.setattr(governor, "current_governor", lambda: monitor)

    def sleep(n):
        clock[0] += n

    assert not warm_scope.wait_for_quiet(sleep=sleep, clock=lambda: clock[0])
    assert set(checks) == {governor.HEAVY}
    assert 2 <= clock[0] <= 2 + warm_scope.BUSY_POLL_SECONDS


def test_warmer_defers_once_per_sweep_with_a_deadline(monkeypatch):
    from core.background_work import governor
    elapsed = [0.0]

    def sleep(seconds):
        elapsed[0] += seconds

    monkeypatch.setattr(governor, "playback_under_pressure", lambda: elapsed[0] < 1)
    warm_scope.wait_for_playback(sleep=sleep, clock=lambda: elapsed[0])
    assert elapsed[0] == governor.SAMPLE_SECONDS
    monkeypatch.setattr(governor, "playback_under_pressure", lambda: True)
    warm_scope.wait_for_playback(5, sleep=sleep, clock=lambda: elapsed[0])
    assert elapsed[0] == governor.SAMPLE_SECONDS + 5
