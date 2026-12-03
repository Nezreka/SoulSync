"""Storage probes: does a folder really work, and how do downloads reach the library.

``deep_probe`` writes a small file, flushes it to disk, reads it back, renames
it and deletes it, and times the whole thing. A network share can accept a
write and then fail the rename (some SMB setups) or hand back stale bytes, and
a sleeping or overloaded mount shows up as slow. ``os.access`` and a bare
create-and-delete catch none of that.

``transfer_probe`` says how a finished download gets from the download folder
into the library: moved instantly (one filesystem), hardlinked (one
filesystem, the torrent keeps seeding from the same bytes), or copied (two
filesystems: slower, and twice the space while it runs).

Probe files start with a dot and ``.soulsync-probe``; scanners skip dot files,
and every probe cleans up after itself even when a step fails.
"""

from __future__ import annotations

import os
import secrets
import time
from typing import Any, Dict

PREFIX = ".soulsync-probe-"
SLOW_MS = 1500
_PAYLOAD = b"soulsync storage probe\n" * 64


def _name(folder: str) -> str:
    return os.path.join(folder, PREFIX + secrets.token_hex(6))


def _gone(*paths: str) -> None:
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


def deep_probe(folder: str) -> Dict[str, Any]:
    """{ok, failed (the step that failed, or None), error, ms, slow}"""
    out: Dict[str, Any] = {"ok": False, "failed": None, "error": None, "ms": None, "slow": False}
    if not folder or not os.path.isdir(folder):
        out.update(failed="find", error="the folder isn't there")
        return out
    first, second = _name(folder), _name(folder)
    started = time.monotonic()
    step = "write"
    try:
        with open(first, "xb") as fh:
            fh.write(_PAYLOAD)
            fh.flush()
            step = "flush"
            os.fsync(fh.fileno())
        step = "read back"
        with open(first, "rb") as fh:
            if fh.read() != _PAYLOAD:
                raise OSError("what came back isn't what was written")
        step = "rename"
        os.replace(first, second)
        step = "delete"
        os.remove(second)
        out["ok"] = True
    except OSError as exc:
        out.update(failed=step, error=str(exc) or exc.__class__.__name__)
    finally:
        _gone(first, second)
    out["ms"] = round((time.monotonic() - started) * 1000)
    out["slow"] = out["ms"] > SLOW_MS
    return out


def transfer_probe(src: str, dst: str) -> Dict[str, Any]:
    """{how: 'move' | 'hardlink' | 'copy' | None, error}: how a file in ``src``
    reaches ``dst``. 'move' means one filesystem and an instant rename (a
    hardlink works there too, unless the share refuses links)"""
    out: Dict[str, Any] = {"how": None, "hardlink": False, "error": None}
    if not (src and dst and os.path.isdir(src) and os.path.isdir(dst)):
        out["error"] = "a folder isn't there"
        return out
    a = _name(src)
    linked = _name(dst)
    moved = _name(dst)
    try:
        with open(a, "xb") as fh:
            fh.write(_PAYLOAD)
        try:
            os.link(a, linked)
            out["hardlink"] = True
        except OSError:
            out["hardlink"] = False
        try:
            os.rename(a, moved)
            out["how"] = "move"
        except OSError:
            # another filesystem: a move is a copy and a delete
            out["how"] = "hardlink" if out["hardlink"] else "copy"
    except OSError as exc:
        out["error"] = str(exc) or exc.__class__.__name__
    finally:
        _gone(a, linked, moved)
    return out
