"""pull the plug at every step of real code, then see what the restart makes of it.

every change to the disk is a step: a rename, a delete, half a copied file,
whatever the caller names (a database commit). ``Power(n)`` lets n of them
through and dies in front of the next. from then on the "process" is dead:
nothing it still tries (a cleanup in a finally) reaches the disk. ``Killed``
is no Exception, so an ``except Exception`` can't tidy up either, the same as
a real kill.
"""

from __future__ import annotations

import errno
import os
import shutil
import threading
from typing import Callable, Optional


class Killed(BaseException):
    """the machine is off."""


class Power:
    def __init__(self, monkeypatch, steps: Optional[int], *,
                 other_disk: Optional[Callable[[str, str], bool]] = None) -> None:
        self.left = steps            # None: never dies, only counts
        self.used = 0
        self.dead = False
        self.other_disk = other_disk
        self._me = threading.get_ident()
        self._patch(monkeypatch)

    def step(self) -> None:
        if self.dead:
            raise Killed
        if self.left is not None and self.used >= self.left:
            self.dead = True
            raise Killed
        self.used += 1

    def _patch(self, mp) -> None:
        def stepped(real):
            def run(*args, **kwargs):
                if threading.get_ident() == self._me:
                    self.step()
                return real(*args, **kwargs)
            return run

        real_replace, real_copyfile, real_fileobj = os.replace, shutil.copyfile, shutil.copyfileobj

        def replace(src, dst, **kwargs):
            if threading.get_ident() == self._me:
                if self.other_disk and self.other_disk(str(src), str(dst)):
                    raise OSError(errno.EXDEV, "Invalid cross-device link")
                self.step()
            return real_replace(src, dst, **kwargs)

        def copyfile(src, dst, **kwargs):
            if threading.get_ident() != self._me:
                return real_copyfile(src, dst, **kwargs)
            self.step()
            with open(src, "rb") as handle:
                data = handle.read()
            with open(dst, "wb") as handle:
                handle.write(data[:len(data) // 2])
            self.step()              # half of it is there
            return real_copyfile(src, dst, **kwargs)

        def copyfileobj(fsrc, fdst, length=0):
            if threading.get_ident() != self._me:
                return real_fileobj(fsrc, fdst)
            self.step()
            data = fsrc.read()
            fdst.write(data[:len(data) // 2])
            fdst.flush()
            self.step()
            fdst.write(data[len(data) // 2:])
            return None

        self.copy = copyfile
        mp.setattr(os, "replace", replace)
        mp.setattr(shutil, "copyfile", copyfile)
        mp.setattr(shutil, "copyfileobj", copyfileobj)
        for name in ("rename", "remove", "unlink", "rmdir"):
            mp.setattr(os, name, stepped(getattr(os, name)))
