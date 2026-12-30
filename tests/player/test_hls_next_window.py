"""one ffmpeg makes three minutes of a film. the next one is started before
anybody waits for it, and the last one's pieces stay for whoever is late."""

import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from core.player import hls_cast as H
from core.player import hwaccel
from core.player import transcode as T
from tests.player.test_hls_cast import Proc, copied, fake_ffmpeg  # noqa: F401 - the fixture

W = H.WINDOW_SEGMENTS
NEAR = W - H.NEXT_AHEAD_SEGMENTS


def _film(seconds=3600.0):
    return replace(T.plan("mpeg2video", "ac3", height=720), seconds=seconds)


def _window(cmd, out_dir, code=0, pieces=W):
    start = int(float(cmd[cmd.index("-ss") + 1])) // 6 if "-ss" in cmd else 0
    for i in range(pieces):
        (out_dir / f"seg_{i}.ts").write_bytes(b"%d" % (start + i))
    (out_dir / "list.csv").write_text("".join(f"seg_{i}.ts,{i * 6},{i * 6 + 6}\n" for i in range(pieces)))
    return Proc(code)


def _get(seg, plan=None, key="film", **more):
    return H.get_segment_bytes(key, seg, "ffmpeg", "in.mkv", plan or _film(), enc=hwaccel.CPU, **more)


def _near(plan=None, **more):
    """played from the start to a minute before the window's end"""
    _get(0, plan, **more)
    return _get(NEAR, plan, **more)


def _until(true):
    end = time.monotonic() + 5
    while not true():
        assert time.monotonic() < end
        time.sleep(0.01)


@pytest.fixture
def ffmpeg(fake_ffmpeg):  # noqa: F811
    fake_ffmpeg["fn"] = _window
    yield fake_ffmpeg
    H.close_all()


def test_the_next_window_is_there_before_its_asked_for(ffmpeg):
    runs = ffmpeg["runs"]
    for seg in range(NEAR):
        assert _get(seg) == b"%d" % seg
    assert len(runs) == 1 and H._sessions["film"].next is None
    assert _get(NEAR) == b"%d" % NEAR
    _until(lambda: H._sessions["film"].next)
    assert runs[1][runs[1].index("-ss") + 1] == f"{W * 6}.000"
    first = H._sessions["film"]
    for seg in range(NEAR + 1, W + 3):
        assert _get(seg) == b"%d" % seg
    # nobody started a third, and the second plays now
    assert len(runs) == 2 and H._sessions["film"].before is first and not first.closed


def test_a_late_piece_doesnt_throw_the_new_window_away(ffmpeg):
    """85 and 86 asked for together, the last of one and the first of the next:
    each stopped the other's ffmpeg, and the show stood still for half a minute"""
    _near()
    _until(lambda: H._sessions["film"].next)
    assert _get(W) == b"%d" % W
    assert _get(W - 1) == b"%d" % (W - 1)
    assert _get(W + 1) == b"%d" % (W + 1)
    assert len(ffmpeg["runs"]) == 2
    # ten pieces on nobody is that late anymore
    old = H._sessions["film"].before
    _get(W + H.NEXT_AHEAD_SEGMENTS)
    H.reap_once()
    assert old.closed and H._sessions["film"].before is None and not Path(old.out_dir).exists()


def test_a_piece_thats_ready_doesnt_wait_for_the_next_window(ffmpeg):
    hold = threading.Event()

    def run(cmd, out_dir):
        if len(ffmpeg["runs"]) > 1:
            assert hold.wait(5)
        return _window(cmd, out_dir)

    ffmpeg["fn"] = run
    _near()
    _until(lambda: len(ffmpeg["runs"]) == 2)
    began = time.monotonic()
    assert _get(NEAR + 1) == b"%d" % (NEAR + 1)
    assert time.monotonic() - began < 1
    # its first piece waits for the one being started, and starts none itself
    threading.Timer(0.2, hold.set).start()
    assert _get(W) == b"%d" % W
    assert len(ffmpeg["runs"]) == 2


@pytest.mark.parametrize("why", ["still making this one", "the film ends here", "a preview", "it stopped halfway"])
def test_no_next_window(ffmpeg, why):
    plan, more = _film(W * 6.0 if why == "the film ends here" else 3600.0), {}
    if why == "still making this one":
        ffmpeg["fn"] = lambda cmd, out: _window(cmd, out, code=None)
    elif why == "it stopped halfway":
        ffmpeg["fn"] = lambda cmd, out: _window(cmd, out, pieces=W - 2)
    elif why == "a preview":
        more = {"preview_end_seg": W}
    _near(plan, **more)
    _get(NEAR + 1, plan, **more)
    time.sleep(0.1)
    assert len(ffmpeg["runs"]) == 1 and H._sessions["film"].next is None


def test_a_window_that_failed_early_is_started_again_when_asked_for(ffmpeg):
    def run(cmd, out_dir):
        if len(ffmpeg["runs"]) == 2:
            raise OSError("no ffmpeg just now")
        return _window(cmd, out_dir)

    ffmpeg["fn"] = run
    _near()
    _until(lambda: len(ffmpeg["runs"]) == 2)
    assert _get(W) == b"%d" % W
    assert len(ffmpeg["runs"]) == 3


def test_everything_goes_when_the_film_does(ffmpeg):
    _near()
    _until(lambda: H._sessions["film"].next)
    _get(W)
    second = H._sessions["film"]
    _get(W + NEAR)
    _until(lambda: second.next)
    alive = [second, second.next, second.before]
    assert None not in alive
    # somebody skips far ahead: another ffmpeg, none of these
    assert _get(400) == b"400"
    assert all(s.closed and s.replaced for s in alive)
    assert list(H._sessions) == ["film"] and H.watching_sessions() == 1


def test_a_copied_films_next_stretch_takes_no_slot_that_isnt_free(ffmpeg, monkeypatch):
    monkeypatch.setattr(H, "_max_sessions", lambda: 1)
    ok = {0: (0.0, 0.0)}
    monkeypatch.setattr(H, "copy_ok", lambda ff, src, seg, t0=0.0: ok.get(seg))
    _get(0, key="other")
    _near(replace(copied(), seconds=3600.0))
    assert H._sessions["film"].copy
    _until(lambda: len(ffmpeg["runs"]) == 3)
    _until(lambda: H._start_locks["film"].acquire(blocking=False))
    H._start_locks["film"].release()
    assert H._sessions["film"].next is None and "other" in H._sessions
