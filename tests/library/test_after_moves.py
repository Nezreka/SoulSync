"""Moved files: the media server is asked to scan when the moves are over.

A finished download did that, Organize didn't. The songs of a renamed album
were gone on the server until its next scan of its own, and a playlist that
synced in between lost them.
"""

from __future__ import annotations

import os
import threading
from types import SimpleNamespace

import pytest

from core.library import after_moves, server_look


class _Clock:
    """time and timers of these tests' own: nothing here waits"""

    def __init__(self):
        self.now = 1000.0
        self.timers = []

    def monotonic(self):
        return self.now

    def Timer(self, seconds, call):
        timer = SimpleNamespace(at=self.now + seconds, call=call, daemon=False,
                                start=lambda: self.timers.append(timer))
        return timer

    def go(self, seconds):
        until = self.now + seconds
        while due := sorted((t for t in self.timers if t.at <= until), key=lambda t: t.at):
            self.timers.remove(due[0])
            self.now = max(self.now, due[0].at)
            due[0].call()
        self.now = until


@pytest.fixture()
def world(monkeypatch):
    from core.settings import config_manager
    clock, asked = _Clock(), []
    world = SimpleNamespace(
        clock=clock, asked=asked, server="plex", organizing=False, automation=True,
        web_scan_manager=SimpleNamespace(request_scan=lambda reason, **how: asked.append((reason, how))),
        automation_engine=SimpleNamespace(is_event_action_enabled=lambda event, action: (
            (event, action) == ("batch_complete", "scan_library") and world.automation)))
    monkeypatch.setattr(after_moves, "time", clock)
    monkeypatch.setattr(after_moves, "threading", SimpleNamespace(Timer=clock.Timer, Lock=threading.Lock))
    monkeypatch.setattr(after_moves, "_moves", after_moves._Moves())
    monkeypatch.setattr(after_moves, "_of_the_server", lambda name: getattr(world, name))
    monkeypatch.setattr(after_moves, "_organizing", lambda: world.organizing)
    monkeypatch.setattr(config_manager, "get_active_media_server", lambda: world.server)
    return world


def _song(folder, name="01.flac"):
    return os.path.join(os.sep, "music", *folder.split("/"), name)


def test_one_scan_for_everything_that_moved(world):
    for n in range(30):
        after_moves.moved(_song("A/Old", f"{n}.flac"), _song("A/New", f"{n}.flac"))
        world.clock.go(1)
    assert world.asked == [], "not while files still move"
    world.clock.go(after_moves.QUIET)
    assert world.asked == [("30 files moved", {"scope": "downloads", "folders": {
        os.path.dirname(_song("A/Old")), os.path.dirname(_song("A/New"))}})]
    world.clock.go(3600)
    assert len(world.asked) == 1 and not world.clock.timers


def test_the_next_move_asks_again(world):
    after_moves.moved(_song("A/Old"), _song("A/New"))
    world.clock.go(60)
    after_moves.moved(_song("B/Old"), _song("B/New"))
    world.clock.go(60)
    assert [reason for reason, _how in world.asked] == ["1 file moved", "1 file moved"]
    assert world.asked[1][1]["folders"] == {os.path.dirname(_song("B/Old")), os.path.dirname(_song("B/New"))}


def test_it_waits_for_organize_to_finish(world):
    """an album takes longer to plan than a scan waits, and a server that scans
    in the middle can find a song at neither place"""
    world.organizing = True
    after_moves.moved(_song("A/Old"), _song("A/New"))
    world.clock.go(600)
    assert world.asked == []
    world.organizing = False
    world.clock.go(after_moves.QUIET)
    assert len(world.asked) == 1


def test_whoever_switched_the_scans_off_gets_none(world):
    world.automation = False
    after_moves.moved(_song("A/Old"), _song("A/New"))
    world.clock.go(60)
    assert world.asked == [] and not world.clock.timers


def test_without_a_media_server_nobody_is_asked(world):
    world.server = "soulsync"
    after_moves.moved(_song("A/Old"), _song("A/New"))
    world.clock.go(60)
    assert world.asked == []


def test_a_big_move_does_not_keep_every_folder(world):
    for n in range(1000):
        after_moves.moved(_song(f"A/Old {n}"), _song(f"A/New {n}"))
    world.clock.go(60)
    ((reason, how),) = world.asked
    assert reason == "1000 files moved"
    assert 25 < len(how["folders"]) <= after_moves._ENOUGH + 1


def test_a_move_never_fails_over_it(world, monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("no")
    world.web_scan_manager.request_scan = broken
    after_moves.moved(_song("A/Old"), _song("A/New"))
    world.clock.go(60)
    monkeypatch.setattr(after_moves, "_organizing", broken)
    after_moves.moved(_song("A/Old"), _song("A/New"))
    world.clock.go(60)
    monkeypatch.setattr(after_moves, "_of_the_server", broken)
    after_moves.moved(_song("A/Old"), _song("A/New"))


# ── who tells it ─────────────────────────────────────────────────────────────

@pytest.fixture()
def told(monkeypatch):
    told = []
    monkeypatch.setattr(after_moves, "moved", lambda src, dst: told.append((str(src), str(dst))))
    return told


def _file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return str(path)


def test_organize_tells_it(tmp_path, told):
    from core.library_reorganize import _rename_track_in_place
    src, dst = _file(tmp_path / "A" / "Old" / "1.flac"), str(tmp_path / "A" / "New" / "1.flac")
    assert _rename_track_in_place(src, dst) == (True, None)
    assert told == [(src, dst)]
    assert _rename_track_in_place(src, dst)[0] is False     # nothing there any more
    assert len(told) == 1


def test_a_rename_in_letter_case_only_tells_it(tmp_path, told):
    from core.library_reorganize import _rename_track_in_place
    src, dst = _file(tmp_path / "A" / "Old" / "1.flac"), str(tmp_path / "A" / "OLD" / "1.flac")
    assert _rename_track_in_place(src, dst) == (True, None)
    assert told == [(src, dst)]


def test_an_undo_tells_it(tmp_path, told):
    from core.library import path_moves
    src, dst = _file(tmp_path / "A" / "New" / "1.flac"), str(tmp_path / "A" / "Old" / "1.flac")
    path_moves._move_file(src, dst)
    assert told == [(src, dst)]


def test_who_asks_for_a_scan_of_their_own_leaves_it_out(told):
    server_look.moved("/music/A/New/1.flac")
    assert told == []


def test_organize_says_when_it_still_has_work(monkeypatch):
    from core import reorganize_queue as rq
    monkeypatch.setattr(rq, "_singleton", None)
    assert rq.has_work() is False
    totals = {"queued": 0, "running": 0, "done": 4}
    monkeypatch.setattr(rq, "_singleton", SimpleNamespace(snapshot=lambda: {"totals": totals}))
    assert rq.has_work() is False
    totals["queued"] = 1
    assert rq.has_work() is True
    totals.update(queued=0, running=1)
    assert rq.has_work() is True
