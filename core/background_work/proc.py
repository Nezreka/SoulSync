"""run a background job's ffmpeg (or fpcalc) where the governor can pause it.

``run`` is subprocess.run for background work: same arguments that matter,
same CompletedProcess back. the difference: the process is registered with
the governor for its whole life, so when a stream needs the machine it is
suspended on the spot and resumed later, and the time it spends suspended
doesn't count toward its timeout. when the server goes down the governor
ends it, and ``run`` raises Stopped (an InterruptedError): the job leaves the
file for next time rather than calling it a failure. a job that's switched
off while it runs passes ``cancel``: once that says yes the process is ended
and ``run`` raises Cancelled (also an InterruptedError).
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from typing import Any, Callable, List, Optional, Sequence

from .governor import HEAVY, get_governor

POLL = 0.25
CANCEL_EVERY = 2.0  # cancel() may read settings: not every poll


class Stopped(InterruptedError):
    """the server went down while this ran: not the file's fault"""


class Cancelled(InterruptedError):
    """the job was switched off while this ran: not the file's fault either"""


def _wants_cancel(cancel: Callable[[], bool]) -> bool:
    try:
        return bool(cancel())
    except Exception:  # noqa: BLE001 - a broken check never ends the work
        return False


def run(cmd: Sequence[str], *, job: str, cost: str = HEAVY, timeout: Optional[float] = None,
        input: Optional[bytes] = None, stdout: Any = subprocess.PIPE,  # noqa: A002 - subprocess's name
        stderr: Any = subprocess.PIPE, capture_output: bool = False, check: bool = False,
        governor: Any = None,
        cancel: Optional[Callable[[], bool]] = None) -> subprocess.CompletedProcess:
    if capture_output:
        stdout = stderr = subprocess.PIPE
    gov = governor or get_governor()
    if getattr(gov, "stopped", False):
        raise Stopped("the server is stopping")
    extra: dict = {}
    if os.name == "nt":  # windows has no nice: its idle priority class instead
        extra["creationflags"] = getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
    proc = subprocess.Popen(list(cmd), stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,  # noqa: S603 - our own argv
                            stdout=stdout, stderr=stderr, **extra)
    gov.register(job, proc.pid, cost)
    out: List[Any] = [None, None]
    err: List[BaseException] = []

    def talk():
        try:
            out[0], out[1] = proc.communicate(input=input)
        except BaseException as exc:  # noqa: BLE001 - handed to the caller
            err.append(exc)

    t = threading.Thread(target=talk, name=f"bg-{job}", daemon=True)
    t.start()
    active = 0.0
    last = time.monotonic()
    asked = last
    try:
        while t.is_alive():
            t.join(POLL)
            now = time.monotonic()
            if cancel is not None and now - asked >= CANCEL_EVERY and t.is_alive():
                asked = now
                if _wants_cancel(cancel):
                    proc.kill()
                    t.join(5)
                    raise Cancelled("switched off")
            if not gov.is_suspended(proc.pid):
                active += now - last
            last = now
            if timeout is not None and active > timeout and t.is_alive():
                proc.kill()
                t.join(5)
                raise subprocess.TimeoutExpired(list(cmd), timeout, output=out[0], stderr=out[1])
    finally:
        gov.unregister(job, proc.pid)
        if proc.poll() is None:  # an exception on our side: leave nothing behind
            try:
                proc.kill()  # a stopped process dies to a kill too
            except Exception:  # noqa: BLE001, S110 - a missing signal counts as none
                pass
    if err:
        raise err[0]
    if proc.returncode != 0 and getattr(gov, "stopped", False):
        raise Stopped("the server is stopping")
    res = subprocess.CompletedProcess(list(cmd), proc.returncode, out[0], out[1])
    if check:
        res.check_returncode()
    return res
