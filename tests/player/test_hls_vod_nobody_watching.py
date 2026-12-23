"""a conversion somebody walked away from: paused, and ended when they don't
come back. a tv whose Home button was pressed never says goodbye"""

from __future__ import annotations

import subprocess
import sys
import time

import psutil
import pytest

from core.player import hls_vod
from core.player.hls_vod import GONE_SECONDS, IDLE_EXPIRE_SECONDS


@pytest.fixture
def manager(tmp_path):
    """real processes in place of ffmpeg"""
    def spawn(_cmd, _dir):
        return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    m = hls_vod.HlsVodManager(cache_root=str(tmp_path / "hls"), max_sessions=2, spawner=spawn)
    yield m
    m.close_all()


def _start(m):
    sid = m.start("/movies/dune.mkv", hls_vod.negotiate_profile({"video": "h264"}))["session_id"]
    return m._sessions[sid]


def _is(sess, *, stopped):
    """the system says so too (a signal takes a moment)"""
    for _ in range(250):
        if (psutil.Process(sess.process.pid).status() == psutil.STATUS_STOPPED) is stopped:
            return True
        time.sleep(0.02)
    return False


def test_it_pauses_while_nobody_asks_and_goes_on_when_they_do(manager):
    sess = _start(manager)
    at = sess.last_touch
    assert manager.reap_idle(now=at + IDLE_EXPIRE_SECONDS - 1) == 0
    assert manager.converting_count() == 1 and _is(sess, stopped=False)
    assert manager.reap_idle(now=at + IDLE_EXPIRE_SECONDS) == 0
    assert _is(sess, stopped=True) and (manager.active_count(), manager.converting_count()) == (1, 0)
    # somebody who paused for a while comes back to the same one
    assert manager.touch(sess.session_id) == sess.work_dir
    assert _is(sess, stopped=False) and manager.converting_count() == 1


@pytest.mark.parametrize("paused_first", [True, False])
def test_it_ends_when_nobody_comes_back(manager, tmp_path, paused_first):
    sess = _start(manager)
    if paused_first:
        manager.reap_idle(now=sess.last_touch + IDLE_EXPIRE_SECONDS)
        assert _is(sess, stopped=True)
    assert manager.reap_idle(now=sess.last_touch + GONE_SECONDS) == 1
    assert sess.process.wait(5) is not None and manager.active_count() == 0
    assert list((tmp_path / "hls").iterdir()) == []


def test_only_one_nobody_is_asking_for_gives_its_slot_up(manager):
    first, second = _start(manager), _start(manager)
    with pytest.raises(RuntimeError, match="busy"):
        _start(manager)
    second.last_touch -= IDLE_EXPIRE_SECONDS + 5
    third = _start(manager)
    assert set(manager._sessions) == {first.session_id, third.session_id}


def test_a_finished_one_does_not_hold_back_background_work(manager):
    sess = _start(manager)
    sess.process.kill()
    sess.process.wait(10)
    assert (manager.active_count(), manager.converting_count()) == (1, 0)
    # and there is nothing to pause any more
    manager.reap_idle(now=sess.last_touch + IDLE_EXPIRE_SECONDS)
    assert not sess.paused


def test_somebody_has_to_look(manager, monkeypatch):
    """nobody starting another one, it still ends"""
    monkeypatch.setattr(hls_vod, "REAP_EVERY_SEC", 0.01)
    sess = _start(manager)
    looking = manager._reaper
    sess.last_touch -= GONE_SECONDS
    looking.join(20)
    assert manager.active_count() == 0 and manager._reaper is None


def test_the_one_in_use_ends_with_the_server(monkeypatch):
    kept = []
    monkeypatch.setattr(hls_vod, "_MANAGER", None)
    monkeypatch.setattr(hls_vod.atexit, "register", kept.append)
    assert kept == [] and hls_vod.get_hls_manager().close_all in kept
