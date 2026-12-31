"""an encrypted call to another server no longer reads the certificate list again.

requests (and yt-dlp, httpx) hand openssl the path of certifi's list for every
new connection. openssl 3 takes 100 to 400 ms of cpu to read those 113
certificates from the file and a tenth of that to read the same text from
memory. a film page, a picture, a lookup in a worker: each call paid it, and
three in a row were more than a second before anything was sent.

the list stays the one that was asked for. only a file with nothing but
certificates in it is handed over this way, and one that changed is read again.
"""

from __future__ import annotations

import os
import re
import ssl
from typing import Any, Dict, Optional, Tuple

# a short list is quick either way
_MANY = 20
_CERTIFICATE = re.compile(rb"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----")
# path -> ((changed, size), the certificates, or None for "read it the usual way")
_read: Dict[str, Tuple[Tuple[int, int], Optional[str]]] = {}
_theirs = ssl.SSLContext.load_verify_locations


def _certificates(path: Any) -> Optional[str]:
    """the certificates of this file as text, or None when it's not that simple"""
    name = os.fsdecode(path)
    st = os.stat(name)
    stamp = (st.st_mtime_ns, st.st_size)
    kept = _read.get(name)
    if kept is not None and kept[0] == stamp:
        return kept[1]
    with open(name, "rb") as f:
        raw = f.read()
    found = _CERTIFICATE.findall(raw)
    # revocation lists and "trusted" certificates only work from the file
    simple = len(found) >= _MANY and len(found) == raw.count(b"-----BEGIN ")
    text = b"\n".join(found).decode("ascii") if simple else None
    _read[name] = (stamp, text)
    return text


def _load_verify_locations(self: ssl.SSLContext, cafile: Any = None, capath: Any = None, cadata: Any = None) -> None:
    if cafile is not None and capath is None and cadata is None:
        try:
            text = _certificates(cafile)
            if text is not None:
                _theirs(self, None, None, text)
                return
        except (OSError, ValueError, TypeError):
            pass  # the usual way says what's wrong with it
    _theirs(self, cafile, capath, cadata)


def install() -> None:
    ssl.SSLContext.load_verify_locations = _load_verify_locations  # type: ignore[method-assign]


__all__ = ["install"]
