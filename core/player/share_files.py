"""the files behind a music link, for whoever may take them along (#3121).

off until the maker says so on that link, and only for a maker with the
``share.files`` right. a link that only shows the list has no files to give,
and neither has a playlist that's published for everyone to find.

a browser can't send a visit key along with a download, so each visit gets
addresses of its own: signed, for one song or for all of it, and good as long
as that visit is. behind the address the request is the link's visitor like any
other, so what the maker loses, it loses.

another soulsync takes the songs one by one (core/player/link_import.py).
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import os
import time
from contextlib import closing
from typing import Any, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Tuple

from core.library2.album_zip import Entry, album_entries
from core.player import share_links as SL
from utils.logging_config import get_logger

logger = get_logger("player.share_files")

PERMISSION = "share.files"
KINDS = ("album", "track", SL.PLAYLIST_KIND)
ALL = "all"
WANT_KBPS = 50_000              # as fast as one goes. the limit for copies to friends holds these too
PER_LINK = 2
PIECE = 256 * 1024


class Song(NamedTuple):
    id: int
    title: str
    artist: str
    album: str
    album_artist: str
    disc: int
    number: Optional[int]
    year: Optional[int]
    duration_ms: int
    path: str
    size: int
    changed: float


# ── may they ─────────────────────────────────────────────────────────────

def possible(row: Mapping[str, Any]) -> bool:
    """could this link give files away at all"""
    return row["kind"] in KINDS and (row["kind"] != SL.PLAYLIST_KIND or row.get("mode") == "stream")


def published(db, row: Mapping[str, Any]) -> bool:
    if row["kind"] != SL.PLAYLIST_KIND:
        return False
    from core.player import playlist_catalog as CAT
    return bool(CAT.state_of(db, int(row["profile_id"]), int(row["ref_id"])).get("published"))


def allowed(db, row: Mapping[str, Any]) -> bool:
    """does it, right now"""
    from core import permission_store
    from core.permissions import can
    if not row.get("files") or not possible(row):
        return False
    return can(permission_store.context_for(db, int(row["profile_id"])), PERMISSION) and not published(db, row)


def allow(db, row: Mapping[str, Any], on: bool) -> Dict[str, Any]:
    """the maker's switch. raises Shut where it can't be"""
    if on and not possible(row):
        raise SL.Shut(400, "no_files", "Only music that plays from here can be downloaded from a link.")
    if on and published(db, row):
        raise SL.Shut(409, "published", "This playlist is in the MetaSync catalog, where anyone finds it. "
                                        "Take it out there first.")
    with db._get_connection() as conn:
        conn.execute("UPDATE share_links SET files = ? WHERE id = ?", (1 if on else 0, int(row["id"])))
        conn.commit()
    return SL.by_id(db, row["id"])


# ── an address of its own ────────────────────────────────────────────────

def _sign(secret: bytes, body: str) -> str:
    return hmac.new(secret, f"share-files:{body}".encode("ascii"), hashlib.sha256).hexdigest()[:40]


def address(secret: bytes, visit: Mapping[str, Any], what: Any) -> str:
    """``visit``: a request's share_visit. ``what``: a song's id, or ALL"""
    body = f"{int(visit['id'])}.{int(visit['visit_until'] or 0)}.{what}"
    return f"/api/shared/get/{body}.{_sign(secret, body)}"


def opened(db, secret: bytes, key: str) -> Tuple[Dict[str, Any], str]:
    """(the link wearing that visit's hours, what of it). raises Shut"""
    body, _, sig = str(key).rpartition(".")
    if not body.isascii() or not hmac.compare_digest(sig.encode("utf-8"), _sign(secret, body).encode("ascii")):
        raise SL._gone("not_shared")
    link_id, until, what = body.split(".")
    row = SL.by_id(db, int(link_id))
    if row is None or row["ended_at"] is not None or int(until) <= time.time():
        raise SL.Shut(410, "over", "This link has ended.")
    return {**row, "visit_until": float(until)}, what


# ── what there is ────────────────────────────────────────────────────────

def songs(db, visit: Mapping[str, Any], only: Optional[int] = None) -> List[Song]:
    """the link's songs with a file here, in its order. for the request that
    became the visitor (share_links.become)"""
    from core.library_scope import library_scope_for_profile
    from core.player.playlists import playable_ids
    from core.player.sources.music import _from_files, _track_files
    ids = [int(i["id"]) for (kind, _), i in visit["items"].items()
           if kind == "track" and (only is None or int(i["id"]) == only)]
    perms, _admin = SL._sharer(db, visit["profile_id"])
    out: List[Song] = []
    with closing(db._get_connection()) as conn:
        # what its maker may not play any more isn't in it any more
        may = playable_ids(conn, ids, scope=library_scope_for_profile(int(visit["profile_id"])),
                           hide_explicit=bool(perms.get("music.hide_explicit")))
        ids = [i for i in ids if i in may]
        facts: Dict[int, Any] = {}
        for at in range(0, len(ids), 500):
            some = ids[at:at + 500]
            for r in conn.execute(
                    "SELECT t.id, t.title, t.track_artist, al.title, ar.name, t.disc_number, t.track_number, al.year, "
                    "t.duration FROM lib2_tracks t LEFT JOIN lib2_albums al ON al.id = t.album_id "
                    f"LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE t.id IN ({','.join('?' * len(some))})",  # noqa: S608
                    some).fetchall():
                facts[int(r[0])] = r
        for ident in ids:
            r = facts.get(ident)
            found = _from_files(_track_files(conn, ident), ident) if r else None
            if not found or not found.path:
                continue
            try:
                on_disk = os.stat(found.path)
            except OSError:
                continue
            out.append(Song(ident, r[1] or "", r[2] or r[4] or "", r[3] or "", r[4] or r[2] or "", int(r[5] or 1),
                            r[6], r[7], int(r[8] or 0), found.path, on_disk.st_size, on_disk.st_mtime))
    return out


def title(db, row: Mapping[str, Any]) -> str:
    """what the link is to. a playlist may have another name by now"""
    playlist = SL.playlist_row(db, row) if row["kind"] == SL.PLAYLIST_KIND else None
    if playlist:
        from core.playlists.naming import effective_mirrored_name
        return effective_mirrored_name(playlist)
    return SL.about(row)["title"]


def _ext(song: Song) -> str:
    return os.path.splitext(song.path)[1].lower()


def song_name(song: Song) -> str:
    from core.player.offline_jobs import clean_name
    return clean_name(" - ".join(x for x in (song.artist, song.title) if x) or "Song") + _ext(song)


def whole(db, row: Mapping[str, Any], found: List[Song]) -> Tuple[str, List[Entry]]:
    """(what it's called, its files) for all of them as one zip, like the app
    makes one of an album. a playlist keeps its order in the names"""
    if row["kind"] == "album":
        from core.settings import config_manager
        return album_entries(db, config_manager, int(row["ref_id"]), [(s.id, s.path) for s in found])
    from core.player.offline_jobs import clean_name
    name, wide = clean_name(title(db, row) or "Music"), max(2, len(str(len(found))))
    return name, [Entry(f"{name}/{n:0{wide}d} {song_name(s)}", s.size, lambda path=s.path: open(path, "rb"), s.changed)
                  for n, s in enumerate(found, 1)]


# ── sending it ───────────────────────────────────────────────────────────

class Busy(Exception):
    pass


_numbers = itertools.count(1)


def room(link_id: int) -> bool:
    """is there a place for one more"""
    from core.friends import copies_out as OUT
    going = OUT._others("")
    return len(going) < OUT.limits()["at_once"] and \
        sum(1 for v in going.values() if v["lookup_id"] == f"share:{link_id}") < PER_LINK


class Sending:
    """``chunks`` at the speed there's room for, next to the copies friends
    make: an admin's one limit holds both, and what people play goes first.
    it takes its place as it's made and gives it back in ``close``. one that was
    forgotten loses it after a while without a byte (copies_out.QUIET)"""

    def __init__(self, link_id: int, chunks: Iterable[bytes], *, sleep=time.sleep, clock=time.monotonic):
        from core.friends import copies_out as OUT
        self._out, self._chunks, self._sleep, self._clock = OUT, chunks, sleep, clock
        self.key = f"share:{link_id}:{next(_numbers)}"
        if not room(link_id):
            raise Busy()
        with OUT._lock:
            OUT._live[self.key] = {"lookup_id": f"share:{link_id}", "song": True, "want": WANT_KBPS, "kbps": 0,
                                   "at": time.monotonic(), "pos": 0}
        self._gen = self._paced()

    def _paced(self) -> Iterator[bytes]:
        OUT, due, sent, looked, total = self._out, self._clock(), 0, None, 0
        for chunk in self._chunks:
            yield chunk
            sent += len(chunk)
            now = self._clock()
            if looked is None or now - looked > 5:
                looked, total = now, OUT.limits()["total_kbps"]
            kbps = OUT.rate(WANT_KBPS, total=total, away=OUT._away_kbps(),
                            others=[v["want"] for v in OUT._others(self.key).values()])
            with OUT._lock:
                if self.key in OUT._live:
                    OUT._live[self.key].update(kbps=kbps, at=time.monotonic(), pos=sent)
            due = max(due, now - 1.0) + len(chunk) * 8 / 1000.0 / kbps
            wait = due - self._clock()
            if wait > 0:
                self._sleep(min(wait, 5.0))

    def __iter__(self):
        return self

    def __next__(self) -> bytes:
        return next(self._gen)

    def close(self) -> None:
        with self._out._lock:
            self._out._live.pop(self.key, None)
        self._gen.close()
        shut = getattr(self._chunks, "close", None)
        if shut:
            shut()


def a_file(path: str, start: int, end: int) -> Iterator[bytes]:
    """the bytes start..end, both included"""
    with open(path, "rb") as f:
        f.seek(start)
        left = end - start + 1
        while left > 0:
            piece = f.read(min(PIECE, left))
            if not piece:
                raise OSError("the file got shorter")
            left -= len(piece)
            yield piece


__all__ = ["PERMISSION", "KINDS", "ALL", "Song", "Busy", "possible", "published", "allowed", "allow", "address",
           "opened", "songs", "title", "song_name", "whole", "room", "Sending", "a_file"]
