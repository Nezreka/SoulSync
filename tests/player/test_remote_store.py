"""play on's command store (core/player/remote.py): a phone's commands wait
in a screen's inbox until its long poll takes them; the poll is how a screen
reads as online; only so many polls hold a request thread at once."""

from __future__ import annotations

import threading
import time

import pytest

from core.player import remote


@pytest.fixture(autouse=True)
def _clean():
    remote._reset_for_tests()
    yield
    remote._reset_for_tests()


def test_a_command_waits_until_the_screen_asks():
    remote.send("4", "pause")
    remote.send("4", "seek", {"ms": 90000})
    got = remote.wait("4", 0)
    assert [c["action"] for c in got] == ["pause", "seek"]
    assert got[1]["args"] == {"ms": 90000}
    assert remote.wait("4", 0) == []  # taken once


def test_a_waiting_screen_is_woken():
    out = {}

    def poll():
        out["got"] = remote.wait("4", 5)
    t = threading.Thread(target=poll)
    t.start()
    time.sleep(0.2)
    started = time.time()
    remote.send("4", "toggle")
    t.join(3)
    assert [c["action"] for c in out["got"]] == ["toggle"]
    assert time.time() - started < 2


def test_waiting_is_being_online():
    assert not remote.online("4")
    remote.wait("4", 0)
    assert remote.online("4")
    assert not remote.online("4", now=time.time() + remote.ONLINE_SECONDS + 1)


def test_only_known_actions_and_clean_args():
    with pytest.raises(remote.RemoteError):
        remote.send("4", "format_disk")
    with pytest.raises(remote.RemoteError):
        remote.send("4", "play_item", {"title": "no id"})
    with pytest.raises(remote.RemoteError):
        remote.send("4", "seek", {"ms": "soon"})
    cmd = remote.send("4", "play_item", {"item_type": "movie", "item_id": 7, "position_ms": -5,
                                         "evil": "dropped", "title": "x" * 1000})
    assert cmd["args"]["item_id"] == "7" and cmd["args"]["position_ms"] == 0
    assert "evil" not in cmd["args"] and len(cmd["args"]["title"]) == 300


def test_stale_commands_are_dropped():
    remote.send("4", "pause", now=time.time() - remote.COMMAND_TTL - 5)
    assert remote.wait("4", 0) == []


def test_too_many_waits_are_answered_at_once(monkeypatch):
    monkeypatch.setattr(remote, "MAX_WAITERS", 0)
    started = time.time()
    assert remote.wait("4", 5) == []
    assert time.time() - started < 1


def test_enqueue_takes_an_item_and_no_position():
    cmd = remote.send("tv", "enqueue", {"item_type": "episode", "item_id": "402", "parent_id": "40",
                                        "position_ms": 5000, "title": "Half Loop"})
    assert cmd["args"] == {"item_type": "episode", "item_id": "402", "parent_id": "40", "title": "Half Loop"}
    with pytest.raises(remote.RemoteError):
        remote.send("tv", "enqueue", {"title": "nothing to play"})
