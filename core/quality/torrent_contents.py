"""Read the file list out of a .torrent, without a new dependency.

#1149 asks for "prefer a release with verified FLAC files over a title-based
guess". We already fetch the .torrent server-side before handing it to the
client (#1139), so the real file list is in memory at exactly the moment we
still have the option not to enqueue it. It was simply never read.

Bencode is a four-token format and only the ``info`` dictionary is needed, so
this is a small decoder rather than a dependency. A self-hosted app pays for
every requirement in install friction, and pulling one in to read a list of
filenames is a poor trade.

CONTRACT: this NEVER raises. A torrent it cannot parse returns None, which
callers must read as "no evidence" and fall back to the title, not as
"rejected" — a decoder bug must not become an outage where nothing downloads.
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("quality.torrent_contents")

# A .torrent is metadata; anything this large is not one, and we would rather
# refuse to parse than chew through it.
MAX_TORRENT_BYTES = 16 * 1024 * 1024


def _decode(data: bytes, index: int) -> Tuple[Any, int]:
    """Decode one bencode value at ``index``; returns (value, next_index)."""
    kind = data[index:index + 1]

    if kind == b'i':                                    # i<int>e
        end = data.index(b'e', index)
        return int(data[index + 1:end]), end + 1

    if kind == b'l':                                    # l<values>e
        values: List[Any] = []
        index += 1
        while data[index:index + 1] != b'e':
            value, index = _decode(data, index)
            values.append(value)
        return values, index + 1

    if kind == b'd':                                    # d<key><value>...e
        out: dict = {}
        index += 1
        while data[index:index + 1] != b'e':
            key, index = _decode(data, index)
            value, index = _decode(data, index)
            if isinstance(key, bytes):
                out[key] = value
        return out, index + 1

    # <length>:<bytes>
    colon = data.index(b':', index)
    length = int(data[index:colon])
    start = colon + 1
    return data[start:start + length], start + length


def _text(raw: Any) -> str:
    if isinstance(raw, bytes):
        return raw.decode('utf-8', errors='replace')
    return str(raw or '')


def torrent_info_hash(payload: Optional[bytes]) -> Optional[str]:
    """The v1 info-hash of a .torrent (sha1 of its raw ``info`` dict), or None.

    It is what a torrent client calls the torrent, so it is how we ask whether
    the client already holds this one. Hashed from the original bytes rather
    than a re-encode, so a non-canonical .torrent still hashes the way the
    client hashed it. Never raises, same contract as the rest of this module.
    """
    if not payload or not isinstance(payload, (bytes, bytearray)):
        return None
    if len(payload) > MAX_TORRENT_BYTES:
        return None
    data = bytes(payload)
    try:
        if data[:1] != b'd':
            return None
        index = 1
        while data[index:index + 1] != b'e':
            key, index = _decode(data, index)
            start = index
            _, index = _decode(data, index)
            if key == b'info':
                import hashlib
                return hashlib.sha1(data[start:index]).hexdigest()
    except Exception as e:
        logger.debug("could not hash .torrent: %s", e)
    return None


def torrent_is_private(payload: Optional[bytes]) -> bool:
    """True when the .torrent says ``private=1`` in its info dict (a private
    tracker's torrent). those trackers count a partial download as a hit and
    run, so such a torrent is never narrowed to some of its files. False when
    it can't be read: nothing to go on, and the pick only saves disk."""
    if not payload or not isinstance(payload, (bytes, bytearray)) or len(payload) > MAX_TORRENT_BYTES:
        return False
    try:
        meta, _ = _decode(bytes(payload), 0)
    except Exception as e:
        logger.debug("could not decode .torrent: %s", e)
        return False
    info = meta.get(b'info') if isinstance(meta, dict) else None
    return isinstance(info, dict) and info.get(b'private') == 1


def torrent_file_entries(payload: Optional[bytes]) -> Optional[List[Tuple[str, int]]]:
    """Every file inside a .torrent as ``(name, size_bytes)``, or None.

    Same decoder and the same contract as ``torrent_file_names`` below — it
    never raises, and None means "could not read it", not "rejected". Sizes are
    the addition: a list of names answers "is this the right book", but only
    the sizes answer "is chapter 12 a real chapter or a 2KB placeholder".
    """
    if not payload or not isinstance(payload, (bytes, bytearray)):
        return None
    if len(payload) > MAX_TORRENT_BYTES:
        logger.debug("torrent payload too large to inspect (%d bytes)", len(payload))
        return None

    try:
        meta, _ = _decode(bytes(payload), 0)
    except Exception as e:
        logger.debug("could not decode .torrent: %s", e)
        return None

    if not isinstance(meta, dict):
        return None
    info = meta.get(b'info')
    if not isinstance(info, dict):
        return None

    files = info.get(b'files')
    if isinstance(files, list):
        entries: List[Tuple[str, int]] = []
        for entry in files:
            if not isinstance(entry, dict):
                continue
            segments = entry.get(b'path') or entry.get(b'path.utf-8')
            if not isinstance(segments, list) or not segments:
                continue
            size = entry.get(b'length')
            entries.append((
                '/'.join(_text(s) for s in segments),
                int(size) if isinstance(size, int) else 0,
            ))
        return entries

    # Single-file torrent: the whole thing is one file.
    name = info.get(b'name')
    if name:
        length = info.get(b'length')
        return [(_text(name), int(length) if isinstance(length, int) else 0)]
    return []


def torrent_files(payload: Optional[bytes]) -> Optional[List[Tuple[str, int]]]:
    """Every file inside a .torrent as ``(name, size)``, or None when it cannot
    be read. Names are relative to the torrent's top folder, in the order the
    .torrent lists them (the order clients number files in).

    Handles both layouts: a multi-file torrent lists ``info.files`` with each
    entry's ``path`` as a segment list, and a single-file torrent has only
    ``info.name``.
    """
    if not payload or not isinstance(payload, (bytes, bytearray)):
        return None
    if len(payload) > MAX_TORRENT_BYTES:
        logger.debug("torrent payload too large to inspect (%d bytes)", len(payload))
        return None

    try:
        meta, _ = _decode(bytes(payload), 0)
    except Exception as e:
        logger.debug("could not decode .torrent: %s", e)
        return None

    if not isinstance(meta, dict):
        return None
    info = meta.get(b'info')
    if not isinstance(info, dict):
        return None

    def _size(entry) -> int:
        length = entry.get(b'length')
        return length if isinstance(length, int) and length >= 0 else -1

    files = info.get(b'files')
    if isinstance(files, list):
        out: List[Tuple[str, int]] = []
        for entry in files:
            if not isinstance(entry, dict):
                continue
            segments = entry.get(b'path')
            if isinstance(segments, list) and segments:
                out.append(('/'.join(_text(s) for s in segments), _size(entry)))
            elif entry.get(b'path.utf-8'):
                utf8 = entry.get(b'path.utf-8')
                if isinstance(utf8, list):
                    out.append(('/'.join(_text(s) for s in utf8), _size(entry)))
        return out

    name = info.get(b'name')
    if name:
        return [(_text(name), _size(info))]
    return []


def torrent_file_names(payload: Optional[bytes]) -> Optional[List[str]]:
    """Every file name inside a .torrent, or None when it cannot be read.

    None and [] mean different things. None is "could not read it" (fall back
    to the title); [] is "read it, and it declares no files", which is itself
    a reason not to trust the release.
    """
    files = torrent_files(payload)
    return None if files is None else [name for name, _ in files]
