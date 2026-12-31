"""the desktop app holds the server's stdin. it ends when the app lets go of it,
also when nobody said goodbye (core/stop_with_parent.py)."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from core import stop_with_parent as S

HERE = str(Path(__file__).resolve().parent.parent)

#: what web_server.py does, without the server: a handler for the signal, and a
#: main thread that waits the way serve_forever does
SERVER = """
import signal, sys, time
sys.path.insert(0, {here!r})
from core.stop_with_parent import watch
def bye(number, frame):
    print("put away", flush=True)
    sys.exit(0)
signal.signal(signal.SIGINT, bye)
watch(patience=4)
print("up", flush=True)
while True:
    time.sleep(0.1)
"""


def _server(**env):
    return subprocess.Popen([sys.executable, "-c", SERVER.format(here=HERE)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True, env={**os.environ, **env})


def test_it_puts_its_things_away_when_the_app_is_done():
    server = _server(**{S.ASKED: "1"})
    try:
        assert server.stdout.readline().strip() == "up"
        assert server.poll() is None
        server.stdin.close()
        assert server.wait(20) == 0
        assert "put away" in server.stdout.read()
    finally:
        server.kill()


def test_somebody_who_starts_it_by_hand_can_close_stdin():
    server = _server(**{S.ASKED: ""})
    try:
        assert server.stdout.readline().strip() == "up"
        server.stdin.close()
        time.sleep(1)
        assert server.poll() is None
    finally:
        server.kill()


def test_a_thread_that_hangs_does_not_keep_it():
    gone, stopped = threading.Event(), []
    thread = S.watch({S.ASKED: "1"}, stdin=io.BytesIO(b"nothing we read"), patience=0.05,
                     stop=lambda: stopped.append(1), gone=lambda code: gone.set())
    thread.join(5)
    assert stopped == [1] and gone.wait(5)


def test_a_broken_stdin_is_an_end_too():
    class Broken:
        def read(self, _n):
            raise OSError("handle is closed")
    stopped = []
    S.watch({S.ASKED: "1"}, stdin=Broken(), stop=lambda: stopped.append(1),
            gone=lambda code: None).join(5)
    assert stopped == [1]


def test_the_real_server_watches_before_it_starts_its_workers():
    text = Path(HERE, "web_server.py").read_text(encoding="utf-8")
    run = text[text.rindex("if _DIRECT_RUN:"):]
    assert run.index("_watch_parent()") < run.index("start_runtime_services()")
