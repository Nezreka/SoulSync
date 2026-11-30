"""Soulseek as an audiobook source.

Prowlarr answers with a release: one torrent or NZB that a client fetches on
its own. Soulseek answers with a FOLDER on one person's machine, and fetching
it means asking for every file in it and following each transfer separately.
The two are different enough that pretending otherwise inside the Prowlarr
module would have made both harder to read, so the shape is translated here
and everything downstream keeps working in releases.

The translation:
  * An slskd AlbumResult becomes an AudiobookRelease with protocol
    ``soulseek``, so the existing ranking scores it against the wanted
    narrator, language and abridgement exactly like a torrent.
  * ``soulseek`` on the release carries what it takes to fetch it back: the
    peer's name, the folder, and every file with its size.
  * A grab starts one transfer per file and hands back all their ids. The
    download row stores them as a JSON list in ``client_id``, and the monitor
    aggregates them into one progress number.

Nothing here reaches into music's soulseek flow. It borrows the client (which
is where the connection, the throttle and the retry live) and does its own
bookkeeping, so a book can never land in a music batch or take a slot the
music pool was counting on.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from collections import OrderedDict
import shutil
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence

from utils.logging_config import get_logger

logger = get_logger("audiobook_soulseek")

# Peers share whole discographies. A search for one book routinely comes back
# with a folder of forty, and downloading that is not what was asked for.
MAX_FILES_PER_BOOK = 400

# Below this a "folder" is a stray sample or a broken share.
MIN_FILES_PER_BOOK = 1

_AUDIO_SUFFIXES = (".mp3", ".m4a", ".m4b", ".flac", ".ogg", ".opus", ".wav", ".aac", ".wma")

# Audiobook-only formats the shared Soulseek search would otherwise drop. Its
# audio filter is music's list, and .m4b is not music, but it is how most
# books are shared.
_SEARCH_EXTRA_EXTENSIONS = (".m4b",)


def _run(coro):
    return asyncio.run(coro)


def is_enabled() -> bool:
    """Whether the audiobook source chain wants Soulseek at all.

    Reads the audiobook chain, never music's. A user who runs Soulseek for
    music and torrents for books gets exactly that.
    """
    try:
        from core.settings import config_manager
        mode = str(config_manager.get("audiobooks.download_source.mode", "hybrid") or "hybrid")
        if mode == "soulseek":
            return True
        if mode in ("torrent", "usenet"):
            return False
        order = config_manager.get("audiobooks.download_source.hybrid_order",
                                   ["torrent", "usenet", "soulseek"])
        return "soulseek" in (order or [])
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Could not read the audiobook source chain: %s", exc)
        return False


def _shared_client():
    """The process-wide Soulseek client.

    Deliberately NOT cached here, and deliberately reading no config here: the
    audiobook side must never consult music's soulseek settings to decide
    anything (tests/test_audiobooks_isolation.py holds that line). The cache and
    the config read both live in core/soulseek_client.py, which owns them.
    """
    from core.soulseek_client import get_shared_soulseek_client
    return get_shared_soulseek_client()


def is_available() -> bool:
    """Whether Soulseek can actually answer: wanted by the chain AND configured.

    The chain saying "ask soulseek" on an install with no slskd URL is not a
    source, it is a setting. The difference matters upstream: a source that was
    never really asked must not count towards "everything is down".
    """
    if not is_enabled():
        return False
    try:
        return bool(str(getattr(_shared_client(), "base_url", "") or ""))
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Could not check whether slskd is configured: %s", exc)
        return False


def audio_files(album: Any) -> List[Dict[str, Any]]:
    """Every audio file in a folder result, as ``{filename, size, duration}``.

    Non-audio is dropped here rather than downloaded and deleted: peers share
    scans, playlists and stray archives alongside the audio, and none of it
    belongs in a book folder.
    """
    files: List[Dict[str, Any]] = []
    for track in getattr(album, "tracks", None) or []:
        name = str(getattr(track, "filename", "") or "")
        if not name or not name.lower().endswith(_AUDIO_SUFFIXES):
            continue
        duration_ms = getattr(track, "duration", None)
        duration_sec = (float(duration_ms) / 1000.0) if duration_ms is not None else None
        files.append({
            "filename": name,
            "size": int(getattr(track, "size", 0) or 0),
            "duration": duration_sec,
        })
    return files


def folder_name(album: Any) -> str:
    """The last path segment of a shared folder, whatever slashes it uses."""
    path = str(getattr(album, "album_path", "") or "")
    parts = [part for part in re.split(r"[\\/]+", path) if part]
    return parts[-1] if parts else str(getattr(album, "album_title", "") or "")


def dominant_format(files: Sequence[Dict[str, Any]]) -> str:
    """The extension most of the files carry, for the format badge."""
    counts: Dict[str, int] = {}
    for entry in files:
        suffix = os.path.splitext(str(entry.get("filename") or ""))[1].lower().lstrip(".")
        if suffix:
            counts[suffix] = counts.get(suffix, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda item: item[1])[0]


def single_file_folder(track: Any) -> Optional[Any]:
    """A lone audio file, shaped like a one-file folder result.

    Books are very often shared as ONE .m4b. The search only groups two or
    more files in a folder into an album and hands a lone file back as a
    track, so without this every single-file book was invisible.
    """
    filename = str(getattr(track, "filename", "") or "")
    match = re.match(r"^(.*[^\\/])[\\/]+[^\\/]+$", filename)
    if not match:
        return None
    album_path = match.group(1)
    return SimpleNamespace(
        username=str(getattr(track, "username", "") or ""),
        album_path=album_path,
        album_title=_folder_of(album_path),
        tracks=[track],
        free_upload_slots=getattr(track, "free_upload_slots", 0),
        queue_length=getattr(track, "queue_length", 0),
        single_file=True,
    )


def _basename(path: str) -> str:
    parts = [part for part in re.split(r"[\\/]+", path) if part]
    return parts[-1] if parts else ""


def _single_file_title(folder: str, filename: str) -> str:
    """What a one-file release is judged on: the folder AND the file name.

    The folder alone is often generic ("Audiobooks") and the file alone can
    drop the narrator the folder carries, so both are kept unless one already
    contains the other.
    """
    stem = os.path.splitext(_basename(filename))[0]

    def flat(text: str) -> str:
        return " ".join(re.findall(r"[a-z0-9]+", text.lower()))

    if not folder or flat(stem) in flat(folder):
        return folder or stem
    if flat(folder) in flat(stem):
        return stem
    return f"{folder} - {stem}"


def album_to_release(album: Any, book: Dict[str, Any]) -> Optional[Any]:
    """Turn one slskd folder into a release the ranker can score.

    Returns None for a folder that is not plausibly this book: no audio, a
    single stray file, or a share so large it is somebody's whole library.
    """
    from core.audiobook_release_search import (
        AudiobookRelease,
        abridgement_verdict,
        detect_bitrate,
        is_abridged,
        language_verdict,
        narrator_verdict,
    )

    files = audio_files(album)
    if not MIN_FILES_PER_BOOK <= len(files) <= MAX_FILES_PER_BOOK:
        return None

    username = str(getattr(album, "username", "") or "")
    album_path = str(getattr(album, "album_path", "") or "")
    if not username or not album_path:
        return None

    # The folder name is what the release title is judged on. It is what a
    # peer actually named the book, so it carries the narrator and the
    # unabridged marker the same way a torrent name does.
    name = folder_name(album)
    single = bool(getattr(album, "single_file", False))
    guid = f"soulseek::{username}::{album_path}"
    if single:
        name = _single_file_title(name, files[0]["filename"])
        # Several lone books can share one peer folder ("Audiobooks").
        guid = f"{guid}::{_basename(files[0]['filename'])}"
    size = sum(int(entry.get("size") or 0) for entry in files)
    durations = [entry["duration"] for entry in files if entry.get("duration") is not None]
    # Missing/zero chapter lengths are unknown, not silence. A partial sum is
    # not a release runtime and must not drive the ranker's hard shortness gate.
    total_duration_sec = (
        sum(durations) if len(durations) == len(files) and all(d > 0 for d in durations)
        else None
    )

    wanted_narrators = book.get("narrator_names") or book.get("narrators") or []

    return AudiobookRelease(
        source="soulseek",
        protocol="soulseek",
        title=name,
        # Shown where an indexer name would be. The peer IS the source here,
        # and knowing who it came from is what lets a user recognise a good one.
        indexer=f"soulseek:{username}",
        size_bytes=size,
        guid=guid,
        download_url=None,
        magnet_uri=None,
        # Free upload slots stand in for seeders: both answer "can I actually
        # get this right now", which is what the ranking uses the number for.
        seeders=int(getattr(album, "free_upload_slots", 0) or 0),
        publish_date=None,
        audio_format=dominant_format(files),
        bitrate_kbps=detect_bitrate(name),
        abridged=is_abridged(name),
        narrator_verdict=narrator_verdict(name, wanted_narrators),
        abridgement_verdict=abridgement_verdict(name, book.get("format_type")),
        language_verdict=language_verdict(name, book.get("language")),
        duration_seconds=total_duration_sec,
        soulseek={
            "username": username,
            "album_path": album_path,
            "files": files,
            "file_count": len(files),
            "single_file": single,
            "queue_length": int(getattr(album, "queue_length", 0) or 0),
            "duration_seconds": total_duration_sec,
        },
    )


def search(
    book: Dict[str, Any],
    limit: int = 25,
    min_relevance: float = 0.5,
    client: Any = None,
    narrator_mode: str = "exact",
) -> List[Any]:
    """Folders on Soulseek that plausibly hold this book, best first.

    Fails open like the Prowlarr search: an unconfigured or unreachable slskd
    returns [], and the caller reports "no releases" rather than a 500.
    """
    from core.audiobook_release_search import (
        build_queries,
        deduplicate,
        rank_releases,
    )

    if client is None and not is_enabled():
        return []

    queries = build_queries(book)
    if not queries:
        return []

    if client is None:
        try:
            client = _shared_client()
        except Exception as exc:                            # noqa: BLE001
            logger.warning("Could not build a Soulseek client: %s", exc)
            return []

    if not str(getattr(client, "base_url", "") or ""):
        logger.debug("slskd is not configured; no Soulseek audiobook search")
        return []

    collected: List[Any] = []
    for query in queries:
        try:
            tracks, albums = _run(client.search(query, extra_extensions=_SEARCH_EXTRA_EXTENSIONS))
        except Exception as exc:                            # noqa: BLE001
            logger.warning("Soulseek audiobook search failed for %r: %s", query, exc)
            continue

        lone = [single_file_folder(track) for track in tracks or []]
        for album in list(albums or []) + [folder for folder in lone if folder is not None]:
            release = album_to_release(album, book)
            if release is not None:
                collected.append(release)

        ranked = rank_releases(deduplicate(collected), book, min_relevance, narrator_mode)
        # Same reason as the Prowlarr search: every query is a real search
        # against the whole network, so stop once one has answered well.
        if len(ranked) >= 5:
            return ranked[:limit]

    return rank_releases(deduplicate(collected), book, min_relevance, narrator_mode)[:limit]


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

def grab(release: Any, save_path: Optional[str] = None, client: Any = None) -> Dict[str, Any]:
    """Start every file in a folder. Returns ``{ok, refs, username, error}``.

    A partial start is still a start: peers drop files, and the completeness
    gate at the end is what decides whether the book is whole, not whether
    every request was accepted up front. Zero accepted is a failure.
    """
    payload = release.get("soulseek") if isinstance(release, dict) \
        else getattr(release, "soulseek", None)
    if not payload:
        return {"ok": False, "error": "That release carries no Soulseek folder.",
                "refs": [], "username": "", "folder": ""}

    username = str(payload.get("username") or "")
    files = payload.get("files") or []
    if not username or not files:
        return {"ok": False, "error": "That Soulseek folder is empty.",
                "refs": [], "username": username, "folder": ""}

    if client is None:
        try:
            client = _shared_client()
        except Exception as exc:                            # noqa: BLE001
            return {"ok": False, "error": f"Soulseek is not reachable: {exc}",
                    "refs": [], "username": username}

    refs: List[str] = []
    for entry in files:
        filename = str(entry.get("filename") or "")
        if not filename:
            continue
        try:
            ref = _run(client.download(username, filename, int(entry.get("size") or 0)))
        except Exception as exc:                            # noqa: BLE001
            logger.debug("Soulseek refused %s: %s", filename, exc)
            continue
        if ref:
            refs.append(str(ref))

    if not refs:
        return {"ok": False, "error": f"{username} accepted none of the files.",
                "refs": [], "username": username, "folder": ""}

    logger.info("Started %d/%d files from %s", len(refs), len(files), username)
    folder = _folder_of(str(payload.get("album_path") or ""))
    if payload.get("single_file") and folder:
        # Point at the file, not its folder: a lone book usually sits in a
        # shared folder like "Audiobooks", and importing that folder would
        # sweep in any other book downloaded from it.
        folder = os.path.join(folder, _basename(str(files[0].get("filename") or "")))
    return {"ok": True, "refs": refs, "username": username,
            "folder": folder, "error": ""}


def _folder_of(album_path: str) -> str:
    parts = [part for part in re.split(r"[\\/]+", album_path) if part]
    return parts[-1] if parts else ""


def encode_refs(refs: Sequence[str], username: str, folder: str = "") -> str:
    """Pack the transfer ids into the single client_id column.

    JSON rather than a new column: the download row is shared with the torrent
    and usenet paths, and adding a column for one source's bookkeeping would
    put a soulseek-shaped hole in both of the others.

    The folder name rides along because slskd reports no save path for a
    folder, and the organizer needs somewhere to copy FROM.
    """
    return json.dumps({"username": username, "refs": list(refs), "folder": folder})


def decode_refs(client_id: Any) -> Dict[str, Any]:
    """Unpack what encode_refs stored. Tolerates a plain id from before it."""
    text = str(client_id or "").strip()
    if not text:
        return {"username": "", "refs": [], "folder": ""}
    try:
        loaded = json.loads(text)
        if isinstance(loaded, dict):
            return {"username": str(loaded.get("username") or ""),
                    "refs": [str(ref) for ref in (loaded.get("refs") or [])],
                    "folder": str(loaded.get("folder") or "")}
    except (ValueError, TypeError):
        pass
    return {"username": "", "refs": [text], "folder": ""}


def landing_path(folder: str, client: Any = None) -> str:
    """Where slskd will have put a folder, as this process can see it.

    slskd downloads into its own configured root and recreates the peer's
    folder under it. The music side already maps that root across a container
    boundary, so its resolver is reused rather than re-derived.
    """
    if not folder:
        return ""
    try:
        if client is None:
            client = _shared_client()
        root = str(getattr(client, "download_path", "") or "")
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Could not read the Soulseek download path: %s", exc)
        return ""
    if not root:
        return ""
    return os.path.join(root, folder)


def remove_landed(path: str, client: Any = None) -> bool:
    """Delete a book's downloaded copy from slskd's folder, once it is imported.

    Only ever something strictly inside the download root: never the root
    itself, and never a path that resolves outside it. A single-file book takes
    its folder with it only when that leaves the folder empty, because a lone
    book usually sits in a shared folder like "Audiobooks".
    """
    if not path:
        return False
    try:
        if client is None:
            client = _shared_client()
        root = str(getattr(client, "download_path", "") or "")
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Could not read the Soulseek download path: %s", exc)
        return False
    if not root:
        return False

    root = os.path.realpath(root)
    target = os.path.realpath(path)
    if target == root or os.path.commonpath([root, target]) != root:
        logger.warning("Not removing %s: it is outside the Soulseek download folder", path)
        return False
    try:
        if os.path.isdir(target):
            shutil.rmtree(target)
        elif os.path.isfile(target):
            os.remove(target)
            parent = os.path.dirname(target)
            if parent != root and not os.listdir(parent):
                os.rmdir(parent)
        else:
            return False
    except OSError as exc:
        logger.warning("Could not remove the downloaded copy %s: %s", target, exc)
        return False
    logger.info("Removed the downloaded copy %s", target)
    return True


# ---------------------------------------------------------------------------
# Following the transfers
# ---------------------------------------------------------------------------

# slskd's own words for a transfer, folded to the three the monitor knows.
_DONE = ("completed, succeeded", "succeeded", "completed")
_FAILED = ("cancelled", "canceled", "errored", "failed", "rejected", "timedout")


def _state_of(status: Any) -> str:
    raw = str(getattr(status, "state", "") or "").strip().lower()
    if any(token in raw for token in _FAILED):
        return "failed"
    if any(token in raw for token in _DONE):
        return "done"
    return "running"


def aggregate(statuses: Sequence[Any], expected: int = 0) -> Dict[str, Any]:
    """Roll per-file transfers into one download's worth of progress.

    A folder is only finished when every file it started is finished. One
    failed file out of thirty is NOT a failed book: the completeness gate
    measures what actually landed against the published runtime, and it is a
    better judge of "is this whole" than a transfer state is. So a partial
    finish reports done and lets the gate decide.
    """
    statuses = list(statuses or [])
    if not statuses:
        return {"state": "queued", "progress": 0.0, "transferred": 0, "size": 0,
                "finished": 0, "failed": 0, "total": expected, "save_path": ""}

    total_size = sum(int(getattr(s, "size", 0) or 0) for s in statuses)
    transferred = sum(int(getattr(s, "transferred", 0) or 0) for s in statuses)

    finished = 0
    failed = 0
    for status in statuses:
        state = _state_of(status)
        if state == "done":
            finished += 1
        elif state == "failed":
            failed += 1

    settled = finished + failed
    expected = expected or len(statuses)

    if settled >= expected and finished == 0:
        state = "failed"
    elif settled >= expected:
        state = "done"
    elif any(_state_of(s) == "running" and any(
        token in str(getattr(s, "state", "")).lower()
        for token in ("inprogress", "downloading", "transferring")
    ) for s in statuses):
        state = "downloading"
    else:
        state = "queued"

    progress = (transferred / total_size * 100.0) if total_size else (
        finished / expected * 100.0 if expected else 0.0
    )

    return {
        "state": state,
        "progress": round(min(progress, 100.0), 2),
        "transferred": transferred,
        "speed": sum(max(0, float(getattr(s, "speed", 0) or 0)) for s in statuses if _state_of(s) not in ("done", "failed")),
        "size": total_size,
        "finished": finished,
        "failed": failed,
        "total": expected,
        "save_path": "",
    }


# The last state each transfer was seen in. slskd forgets a finished transfer
# as soon as anything clears completed downloads, and the music side's cleanup
# does that on a timer without knowing a book is mid-folder. A book whose early
# chapters were cleared then never looked finished, and once the rest were
# cleared too it was failed as "no longer in the client", with every file
# already on disk. Bounded, because nothing tells this module a book is over.
_SEEN_LIMIT = 5000
_seen: "OrderedDict[str, SimpleNamespace]" = OrderedDict()
_seen_lock = threading.Lock()


def _remember(ref: str, status: Any) -> None:
    snapshot = SimpleNamespace(
        id=ref,
        filename=str(getattr(status, "filename", "") or ""),
        state=str(getattr(status, "state", "") or ""),
        size=int(getattr(status, "size", 0) or 0),
        transferred=int(getattr(status, "transferred", 0) or 0),
        speed=0,
    )
    with _seen_lock:
        _seen[ref] = snapshot
        _seen.move_to_end(ref)
        while len(_seen) > _SEEN_LIMIT:
            _seen.popitem(last=False)


def _on_disk(landing: str, filename: str, size: int) -> bool:
    """Whether a cleared transfer's file is sitting where slskd puts it."""
    if not landing or not filename:
        return False
    # a single-file book's landing path is the file itself
    path = landing if os.path.isfile(landing) else os.path.join(landing, _basename(filename))
    try:
        return os.path.isfile(path) and (size <= 0 or os.path.getsize(path) >= size)
    except OSError:
        return False


def _cleared(ref: str, landing: str) -> Optional[SimpleNamespace]:
    """What became of a transfer slskd no longer lists, if it was ever seen.

    Seen finished or failed: that, unchanged. Seen still running: it finished
    between polls if its file is on disk at full size, and otherwise it was
    removed, which is a failure — it will never finish now. Never seen: None,
    since there is nothing to judge it by.
    """
    with _seen_lock:
        last = _seen.get(ref)
    if last is None:
        return None
    if _state_of(last) != "running":
        return last
    finished = _on_disk(landing, last.filename, last.size)
    settled = SimpleNamespace(**vars(last))
    settled.state = "Completed, Succeeded" if finished else "Completed, Errored"
    if finished:
        settled.transferred = settled.size
    _remember(ref, settled)
    return settled


def status_for(client_id: Any, client: Any = None) -> Optional[Dict[str, Any]]:
    """Where a Soulseek book has got to, or None when slskd cannot be asked."""
    unpacked = decode_refs(client_id)
    wanted = set(unpacked["refs"])
    if not wanted:
        return None

    if client is None:
        try:
            client = _shared_client()
        except Exception as exc:                            # noqa: BLE001
            logger.debug("Could not build a Soulseek client to poll: %s", exc)
            return None

    try:
        # One call for everything in flight rather than one per file: a book
        # is dozens of transfers, and slskd should be asked once.
        everything = _run(client.get_all_downloads())
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Soulseek status poll failed: %s", exc)
        return None

    # slskd can acknowledge enqueue without returning a transfer ID. The
    # shared client then returns the full remote filename. Match that fallback
    # only within the submitting peer, never by basename or folder alone.
    filenames = {ref.replace("\\", "/"): ref for ref in wanted if "\\" in ref or "/" in ref}
    peer = unpacked["username"]
    mine = []
    listed = set()
    for status in everything or []:
        transfer_id = str(getattr(status, "id", ""))
        filename = str(getattr(status, "filename", "")).replace("\\", "/")
        username = str(getattr(status, "username", ""))
        if transfer_id in wanted or (peer and username == peer and filename in filenames):
            mine.append(status)
            ref = transfer_id if transfer_id in wanted else filenames[filename]
            listed.add(ref)
            _remember(ref, status)
    landing = landing_path(unpacked["folder"], client)
    for ref in wanted - listed:
        settled = _cleared(ref, landing)
        if settled is not None:
            mine.append(settled)
    rolled = aggregate(mine, expected=len(wanted))
    if not mine:
        rolled["state"] = "unavailable"
    rolled["save_path"] = landing
    return rolled


def cancel(client_id: Any, client: Any = None) -> bool:
    """Stop every transfer behind one book. True when at least one stopped."""
    unpacked = decode_refs(client_id)
    if not unpacked["refs"]:
        return False

    if client is None:
        try:
            client = _shared_client()
        except Exception as exc:                            # noqa: BLE001
            logger.debug("Could not build a Soulseek client to cancel: %s", exc)
            return False

    stopped = 0
    for ref in unpacked["refs"]:
        try:
            if _run(client.cancel_download(ref, username=unpacked["username"] or None,
                                           remove=True)):
                stopped += 1
        except Exception as exc:                            # noqa: BLE001
            logger.debug("Could not cancel %s: %s", ref, exc)
    return stopped > 0
