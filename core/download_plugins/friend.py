"""a friend's SoulSync as a download source for music.

search looks at the list kept here (core/friends/shelf.py), never at the
friend: their server hears about a song only when a copy of it is asked for.
where the friend wants to be asked first, a search asks and finds nothing;
the song is searched again when they say yes.

the friend sends at four times listening speed, one song at a time.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from core.async_utils import run_blocking
from core.download_plugins.base import DownloadSourcePlugin
from core.download_plugins.types import AlbumResult, DownloadStatus, TrackResult
from core.friends import copies_in as IN
from core.friends import shelf as SHELF
from utils.logging_config import get_logger

logger = get_logger("friend_downloads")

NAME = IN.SOURCE
PATIENCE = 600.0        # waiting for its turn this long is still this download


def _db():
    from database.music_database import get_database
    return get_database()


def candidate(row: Mapping[str, Any], friend_name: str = "") -> TrackResult:
    """a song on a friend's list in the shape every search result has"""
    from core.quality.model import AudioQuality
    q = row.get("quality") or {}
    fmt = str(q.get("format") or (row.get("ext") or "").lstrip(".") or "unknown").lower()
    kbps = int(q.get("bitrate") or 0) or None
    if kbps and kbps > 20_000:
        kbps //= 1000
    out = TrackResult(
        username=NAME, filename=f"{int(row['friend_id'])}:{int(row['id'])}||{row.get('artist') or ''} - {row.get('title') or ''}",
        size=int(row.get("size") or 0), bitrate=kbps, duration=int(row.get("duration_ms") or 0) or None, quality=fmt,
        free_upload_slots=999, upload_speed=999999, queue_length=0, artist=row.get("artist"), title=row.get("title"),
        album=row.get("album"), track_number=row.get("track"))
    out._source_metadata = {"source": NAME, "track_id": f"{row['friend_id']}:{row['id']}", "isrc": row.get("isrc"),
                            "musicbrainz_id": row.get("mbid"), "friend": friend_name}
    try:
        out.set_quality(AudioQuality(format=fmt, bitrate=kbps, sample_rate=q.get("sample_rate"),
                                     bit_depth=q.get("bit_depth")))
    except Exception:  # noqa: BLE001 - the plain fields still say it
        logger.debug("quality of a friend's song unreadable", exc_info=True)
    return out


def _best(row: Mapping[str, Any]) -> tuple:
    q = row.get("quality") or {}
    lossless = str(q.get("format") or "").lower() in ("flac", "alac", "wav", "aiff")
    return (lossless, int(q.get("bit_depth") or 0), int(q.get("sample_rate") or 0), int(q.get("bitrate") or 0))


class FriendDownloadPlugin(DownloadSourcePlugin):
    def __init__(self):
        self._engine = None

    def set_engine(self, engine):
        self._engine = engine

    def is_configured(self) -> bool:
        try:
            return bool(SHELF.searched(_db()))
        except Exception:  # noqa: BLE001 - before the tables exist
            return False

    async def check_connection(self) -> bool:
        return self.is_configured()

    # ── search ──────────────────────────────────────────────────────────

    async def search(self, query: str, timeout: Optional[int] = None,
                     progress_callback=None) -> Tuple[List[TrackResult], List[AlbumResult]]:
        from core.downloads.track_hint import current_track_hint
        try:
            return await run_blocking(self._search, query, dict(current_track_hint() or {})), []
        except Exception:  # noqa: BLE001 - one source's trouble never ends a search
            logger.exception("friend search failed")
            return [], []

    def _search(self, query: str, hint: Dict[str, Any]) -> List[TrackResult]:
        from core.friends import store as S
        db = _db()
        artist = str(hint.get("artist") or "")
        if hint.get("title"):
            rows = SHELF.songs(db, hint["title"])
        else:
            # a typed search: "artist title", or either way round
            words = SHELF.title_key(query).split()
            rows = [r for n in range(len(words)) for r in SHELF.songs(db, " ".join(words[n:]))
                    if set(words[:n]) <= set(SHELF.title_key(r.get("artist")).split())]
        if artist:
            wanted = SHELF.title_key(artist)
            rows = [r for r in rows if _same_artist(wanted, r)]
        if not rows:
            return []
        names = {f["id"]: f["name"] for f in S.every(db)}
        open_ones, to_ask = [], {}
        for r in rows:
            if SHELF.settings(db, r["friend_id"])["mode"] == "auto" or _allowed(db, r):
                open_ones.append(r)
            else:
                to_ask.setdefault(r["friend_id"], []).append(r)
        if not open_ones and hint.get("title"):
            for fid, some in to_ask.items():
                if self._ask(db, fid, max(some, key=_best), hint):
                    break            # one friend at a time
        return [candidate(r, names.get(r["friend_id"], "")) for r in sorted(open_ones, key=_best, reverse=True)]

    @staticmethod
    def _ask(db, friend_id: int, row: Dict[str, Any], hint: Dict[str, Any]) -> bool:
        """true when the ask waits for an answer over there"""
        try:
            got = IN.request(db, friend_id, "track", [row["id"]], by="wishlist",
                             payloads={row["id"]: {"wish": {"title": hint.get("title"), "artist": hint.get("artist")}}})
        except IN.Turned as exc:
            logger.info("friend copy not asked for: %s", exc.message)
            return False
        return bool(got) and got[0]["state"] in (IN.ASKED, IN.READY)

    # ── download ────────────────────────────────────────────────────────

    async def download(self, username: str, filename: str, file_size: int = 0) -> Optional[str]:
        head, _, words = filename.partition("||")
        friend_id, _, item_id = head.partition(":")
        if not friend_id.isdigit() or not item_id.isdigit():
            logger.error("not a friend's song: %s", filename)
            return None
        if self._engine is None:
            raise RuntimeError("the friend source has no engine, a download can't start")
        return self._engine.worker.dispatch(
            source_name=NAME, target_id=(int(friend_id), int(item_id)), display_name=words, original_filename=filename,
            impl_callable=self._download_sync, extra_record_fields={"track_id": head, "display_name": words})

    def _download_sync(self, download_id: str, target: Tuple[int, int], display_name: str) -> Optional[str]:
        db = _db()
        try:
            pull = IN.request(db, target[0], "track", [target[1]], by="wishlist")[0]
        except IN.Turned as exc:
            raise RuntimeError(exc.message) from None
        if pull["state"] == IN.ASKED:
            raise RuntimeError(f"Waiting for {pull['friend_name']} to say yes.")
        if pull["state"] in IN.OVER:
            raise RuntimeError(pull["note"])
        ref = pull["ref"]
        self._note(download_id, ref=ref, size=pull["size"])
        IN._set(db, ref, state=IN.QUEUED, only=(IN.READY,))

        def cancelled() -> bool:
            record = self._engine.get_record(NAME, download_id)
            return record is None or record.get("state") == "Cancelled"

        def progress(got: int, size: int, bps: int) -> None:
            if cancelled():
                stop.set()
                return
            self._note(download_id, transferred=got, size=size, speed=bps, progress=round(min(99.9, got * 100 / size), 1),
                       time_remaining=int((size - got) / bps) if bps else None)

        import threading
        stop, since = threading.Event(), time.monotonic()
        while True:
            try:
                path = IN.fetch(db, ref, stop=stop, progress=progress)
                self._note(download_id, transferred=pull["size"], progress=100.0)
                return path
            except IN.Over as exc:
                IN._finish(db, ref, exc.state, exc.note)
                raise RuntimeError(exc.note) from None
            except IN.Later as exc:
                if exc.wait > 120 or time.monotonic() - since > PATIENCE:
                    # allowed, just not now (their limit for today, away): it
                    # keeps its yes and starts by itself when the time comes
                    IN._set(db, ref, state=IN.READY, note=exc.note, next_try=time.time() + exc.wait,
                            only=(IN.QUEUED, IN.RUNNING))
                    raise RuntimeError(exc.note) from None
                for _ in range(int(max(1, exc.wait))):
                    if cancelled():
                        IN.cancel(ref, db=db)
                        raise RuntimeError("Cancelled") from None
                    time.sleep(1)

    def _note(self, download_id: str, **changes: Any) -> None:
        if self._engine is not None:
            self._engine.update_record(NAME, download_id, changes)

    # ── what is going on ────────────────────────────────────────────────

    @staticmethod
    def _status(record: Mapping[str, Any]) -> DownloadStatus:
        return DownloadStatus(
            id=record["id"], filename=record["filename"], username=record["username"], state=record["state"],
            progress=record["progress"], size=record.get("size", 0), transferred=record.get("transferred", 0),
            speed=record.get("speed", 0), time_remaining=record.get("time_remaining"),
            file_path=record.get("file_path"), error=record.get("error"))

    async def get_all_downloads(self) -> List[DownloadStatus]:
        return [self._status(r) for r in self._engine.iter_records_for_source(NAME)] if self._engine else []

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        record = self._engine.get_record(NAME, download_id) if self._engine else None
        return self._status(record) if record else None

    async def cancel_download(self, download_id: str, username: Optional[str] = None, remove: bool = False) -> bool:
        record = self._engine.get_record(NAME, download_id) if self._engine else None
        if record is None:
            return False
        self._engine.update_record(NAME, download_id, {"state": "Cancelled"})
        if record.get("ref"):
            await run_blocking(IN.cancel, record["ref"])
        if remove:
            self._engine.remove_record(NAME, download_id)
        return True

    async def clear_all_completed_downloads(self) -> bool:
        for record in list(self._engine.iter_records_for_source(NAME)) if self._engine else []:
            if record.get("state") in {"Completed, Succeeded", "Cancelled", "Errored", "Aborted"}:
                self._engine.remove_record(NAME, record["id"])
        return True


def _same_artist(wanted: str, row: Mapping[str, Any]) -> bool:
    """the same artist, or one credited with others"""
    for name in (row.get("artist"), row.get("album_artist")):
        theirs = SHELF.title_key(name)
        if theirs and (theirs == wanted or f" {wanted} " in f" {theirs} " or f" {theirs} " in f" {wanted} "):
            return True
    return False


def _allowed(db, row: Mapping[str, Any]) -> bool:
    """an ask they already said yes to, and not held back until later"""
    return bool(IN._rows(db, "friend_id = ? AND kind = 'track' AND item_id = ? AND state = ? AND next_try <= ?",
                         (row["friend_id"], row["id"], IN.READY, time.time())))


__all__ = ["FriendDownloadPlugin", "candidate", "NAME"]
