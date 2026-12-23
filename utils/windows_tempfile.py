"""On Windows a temp file in a folder SoulSync may not write to never fails.

Windows answers "access denied" both for a folder that is closed to us and for
a name that is a folder already, so tempfile takes it for a name clash and tries
the next name. It gives up after tempfile.TMP_MAX names, and there that is
2,147,483,647: the thread that wrote its test file into a write-protected folder
(the folder check of the setup guide and of Settings, a tag write, a download
finishing) was gone for good, at a full core.

A hundred names are plenty (eight random characters each). After them mkstemp
raises FileExistsError, an OSError, which is what every caller already expects
from a folder it can't write to.
"""

from __future__ import annotations

import os
import tempfile

NAME_TRIES = 100


def install(*, windows: bool = os.name == "nt") -> None:
    """linux and mac tell the two apart and raise at once: nothing to do there"""
    if windows and tempfile.TMP_MAX > NAME_TRIES:
        tempfile.TMP_MAX = NAME_TRIES
