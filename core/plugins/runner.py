"""runs one plugin, in a process of its own. started by core/plugins/host.py with
``python -I``, so nothing of SoulSync can be imported from here.

that keeps a plugin's crash, hang and memory out of the server. it is not a
cage: a plugin is a program on this computer and can do what a program can.

one json object per line, both ways. the server says ``{"id", "do", "args",
"settings", "mine", "profile"}``, this answers ``{"id", "ok", ...}``, and while
a plugin works on that it may ask the server something back.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import traceback
from typing import Any, Dict

MOST = 4 * 1024 * 1024          # bytes in one answer


class Stop(Exception):  # noqa: N818 - a plugin author reads and writes this name: raise ctx.Stop("...")
    """what a plugin raises to say something to the person: no error of its own"""


class Line:
    """the way to the server. nothing a plugin prints or reads can get into it"""

    def __init__(self) -> None:
        self._in = os.fdopen(os.dup(0), "rb")
        self._out = os.fdopen(os.dup(1), "wb")
        nothing = os.open(os.devnull, os.O_RDONLY)
        os.dup2(nothing, 0)
        os.close(nothing)
        os.dup2(2, 1)           # print() and programs it starts write to the log
        sys.stdin = open(0, "r", closefd=False, encoding="utf-8")  # noqa: SIM115 - for as long as this runs
        sys.stdout = sys.stderr
        self._lock = threading.Lock()
        self._call = ""

    def say(self, what: Dict[str, Any]) -> None:
        self._out.write(json.dumps(what).encode("ascii") + b"\n")
        self._out.flush()

    def next(self) -> Dict[str, Any]:
        line = self._in.readline()
        if not line:
            raise EOFError
        return json.loads(line)

    def open(self, call: str) -> None:
        self._call = call

    def close(self, answer: Dict[str, Any]) -> None:
        """a question of one of its threads is answered first, and none comes after"""
        with self._lock:
            self._call = ""
            self.say(answer)

    def ask(self, name: str, args: Dict[str, Any]) -> Any:
        with self._lock:
            if not self._call:
                raise RuntimeError("SoulSync can only be asked while it waits for this plugin")
            self.say({"id": self._call, "ask": str(name), "args": args})
            got = self.next()
        if not got.get("ok"):
            raise Stop(str(got.get("error") or "SoulSync said no"))
        return got.get("result")


class Context:
    """what every function of a plugin gets first"""

    Stop = Stop

    def __init__(self, line: Line, folder: str) -> None:
        self._line = line
        self.folder = folder            # its own, kept over updates
        self.settings: Dict[str, Any] = {}
        self.mine: Dict[str, Any] = {}
        self.profile = 0

    def ask(self, what: str, /, **args: Any) -> Any:
        """ask SoulSync, with the rights of the person this is for"""
        return self._line.ask(what, args)

    @staticmethod
    def log(*words: Any) -> None:
        print(*words, file=sys.stderr, flush=True)


def _load(folder: str):
    path = os.path.join(folder, "main.py")
    # what it brought along comes before what is installed here
    sys.path[:0] = [folder, os.path.join(folder, "lib")]
    spec = importlib.util.spec_from_file_location("main", path)
    if spec is None or spec.loader is None:
        raise ImportError("there is no main.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["main"] = module
    spec.loader.exec_module(module)
    return module


def _short(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:500]


def _run(module: Any, ctx: Context, asked: Dict[str, Any]) -> Dict[str, Any]:
    ctx.settings, ctx.mine = asked.get("settings") or {}, asked.get("mine") or {}
    ctx.profile = asked.get("profile") or 0
    try:
        run = getattr(module, asked["do"], None)
        if not callable(run):
            raise AttributeError(f"main.py has no {asked['do']}()")
        answer = {"ok": True, "result": run(ctx, *(asked.get("args") or []))}
        if len(json.dumps(answer)) > MOST:
            raise ValueError("the answer is too big")
        return answer
    except Stop as exc:
        return {"ok": False, "stop": str(exc)[:500]}
    except BaseException as exc:  # noqa: BLE001 - sys.exit() in a plugin too: only this call fails
        traceback.print_exc()
        return {"ok": False, "error": _short(exc)}


def main() -> int:
    folder, data = sys.argv[1], sys.argv[2]
    line = Line()
    try:
        module = _load(folder)
    except BaseException as exc:  # noqa: BLE001
        traceback.print_exc()
        line.say({"ready": False, "error": _short(exc)})
        return 1
    line.say({"ready": True, "has": [n for n in dir(module) if callable(getattr(module, n, None))]})
    ctx = Context(line, data)
    while True:
        try:
            asked = line.next()
        except (EOFError, OSError):
            return 0                # the server let go of it, or is gone
        line.open(asked["id"])
        line.close({"id": asked["id"], **_run(module, ctx, asked)})


if __name__ == "__main__":
    code = main()
    sys.stderr.flush()
    os._exit(code)                  # a thread a plugin left behind doesn't keep it here
