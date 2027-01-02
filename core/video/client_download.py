"""Monitor a torrent/usenet video download to completion + hand the file to the importer.

The Soulseek path polls slskd transfers; this is the parallel path for torrent/usenet grabs.
``process_client_download`` is PURE (all I/O injected) and returns the SAME patch shape as
``download_monitor.process_download`` — so the monitor's existing progress/failure/completion/
history handling works unchanged. Production wiring reuses the SHARED torrent/usenet client
adapters + ``resolve_reported_save_path`` (music-safe: imported + called, never modified).
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Callable, Optional

from core.video.season_pack import is_pack_download
from core.video.slskd_search import VIDEO_EXTS, _is_video
from utils.logging_config import get_logger

logger = get_logger("video.client_download")

_FAILED_STATES = {"error", "failed"}
_COMPLETE_STATES = {"seeding", "completed", "complete", "succeeded", "finished"}


def _norm_state(status: Any) -> str:
    st = str(getattr(status, "state", "") or "").lower()
    if st in _FAILED_STATES:
        return "failed"
    if st in _COMPLETE_STATES:
        return "completed"
    return "downloading"


def process_client_download(dl: dict, *, get_status: Callable[[str, str], Any],
                            resolve_path: Callable[[Any], Any],
                            find_video: Callable[[Any, Any], Any],
                            organizer: Optional[Callable] = None,
                            import_pack: Optional[Callable] = None,
                            list_files: Optional[Callable[[str, str], Any]] = None) -> dict:
    """Next-state patch for a torrent/usenet download. ``get_status(source, ref)`` returns the
    client's status object (or None if it forgot the job), ``resolve_path`` maps its reported
    save_path to a locally-readable one, ``find_video(root, name)`` returns the main video file
    for THIS job — scoped to its own content (``name`` = the torrent/nzb job name), never the
    largest file in a shared download folder.

    ``import_pack(dl, root, name)`` handles the season-pack case, and exists because
    ``find_video`` is the wrong shape for it: a pack finishes as a FOLDER of episodes, and
    narrowing it to one file means one episode is judged and the rest are abandoned on disk.
    It returns None when the job turns out not to be a folder after all (some 'packs' are a
    single file), so the ordinary path still runs.

    ``list_files(source, ref)`` returns the torrent's own files under its save
    folder (or None): asked only when the content isn't found by its path or
    name, so a folder named unlike the torrent still imports (#2824)."""
    ref = dl.get("client_ref")
    if not ref:
        return {"_missing": True}
    status = get_status(str(dl.get("source") or ""), str(ref))
    if status is None:
        # Client no longer knows the job — could be done+cleared. If we already placed the
        # file, finish; otherwise treat as missing (the monitor decides when to give up).
        if dl.get("dest_path"):
            return {"status": "completed", "progress": 100.0, "dest_path": dl.get("dest_path")}
        return {"_missing": True}
    state = _norm_state(status)
    if state == "failed":
        return {"status": "failed", "error": getattr(status, "error", None) or "Download client reported an error"}
    pct = max(0.0, min(100.0, float(getattr(status, "progress", 0) or 0) * 100.0))
    # Ready to import once the DOWNLOAD is 100% — the byte progress, NOT the seed/upload state.
    # 'seeding'/'stalledUP'/'uploading'/'pausedUP'/'queuedUP' all mean the download is finished;
    # the adapter lumps queuedUP (done, just queued to seed) in with checking/moving under
    # 'queued', so state alone would leave a completed-but-seed-queued torrent stuck on
    # "Downloading 100%" forever. A file that isn't settled on disk yet is handled below
    # (find_video returns nothing → we keep polling), so treating 100% as done is safe.
    if state != "completed" and pct < 100.0:
        speed = int(getattr(status, "download_speed", 0) or 0)
        eta = getattr(status, "eta", None)
        # clients report a huge sentinel (qBittorrent: 8640000s) for "unknown";
        # fall back to computing from speed, else no estimate
        if eta is None or eta >= 604800:
            size = int(getattr(status, "size", 0) or 0)
            done = int(getattr(status, "downloaded", 0) or 0)
            eta = int((size - done) / speed) if (speed > 0 and size > done) else None
        patch = {"status": "downloading", "progress": pct,
                 "speed_bps": speed, "eta_seconds": eta}
        # the client is holding it back on purpose (its own queue, a recheck).
        # that's not a stall, so the monitor keeps the clock off it. usenet's
        # ``queued`` state also covers grabbing/propagating, which can hang, so
        # a usenet job is held only when the adapter says it is plainly waiting
        # its turn: SAB runs one job at a time, and the third job in line can
        # sit behind the others far longer than the stall timeout
        source = str(dl.get("source") or "").lower()
        if (source == "torrent"
                and str(getattr(status, "state", "") or "").lower() == "queued") \
                or (source in ("usenet", "friend") and (getattr(status, "waiting_in_queue", False) is True
                                                        or getattr(status, "held_back", False) is True)):
            patch["_client_queued"] = True
        # still fetching the NZB (SAB's 'Grabbing' placeholder): the job is about
        # to drop out of sight while the client adds its files, so the monitor
        # keeps its new-job grace open instead of treating this as the first report
        if source == "usenet" and getattr(status, "fetching_nzb", False) is True:
            patch["_client_adding"] = True
        # for the slow-download rule (#2502): a paused job isn't slow, and a
        # job whose own speed the client doesn't report is never under a floor
        if str(getattr(status, "state", "") or "").lower() == "paused":
            patch["_client_paused"] = True
        if getattr(status, "speed_known", True) is False:
            patch["_speed_unknown"] = True
        # for the ignore list (#2502): what the client calls it
        if getattr(status, "category", None):
            patch["_category"] = status.category
        if getattr(status, "tracker", None):
            patch["_tracker"] = status.tracker
        return patch
    # the client is still moving the finished files out of its incomplete /
    # temp folder (qbittorrent's 'moving'). content_path still names the temp
    # copy, which is about to vanish: importing from it now failed with
    # "No such file or directory" once the move finished (#2176). wait for it.
    if getattr(status, "moving", False) is True:
        return {"progress": 100.0}
    save, name = _job_content(dl, status, resolve_path)
    job_dir = _usenet_job_dir(dl, save, name, job_name=getattr(status, "name", None))
    # A season pack is a FOLDER of episodes. Falling through to find_video here would pick
    # its largest file, hand that one episode to the importer, and leave the rest on disk —
    # and since a pack row carries no single episode identity, the importer then rejects it
    # outright ("Season/complete packs need manual import"), stranding the whole download.
    if save and import_pack is not None and is_pack_download(dl):
        packed = import_pack(dl, save, name)
        if packed is not None:
            return _with_job_dir(packed, job_dir)
    src = find_video(save, name) if save else None
    if not src and list_files is not None and str(dl.get("source") or "").lower() == "torrent":
        src = video_from_files(dl, status, resolve_path, list_files)
    if not src:
        if dl.get("dest_path"):
            return {"status": "completed", "progress": 100.0, "dest_path": dl.get("dest_path")}
        patch = {"progress": 100.0}   # complete but the file isn't visible yet — keep polling
        # The job's own content IS there, just with nothing playable in it (a
        # disc image, unextracted rars). Tag it, transient, so the monitor's
        # at-completion timeout can tell a junk release from a path problem.
        # Nothing acts on the tag before that timeout: a torrent client may
        # still be moving files in.
        junk = nothing_playable(save, name) if save else None
        if junk:
            patch["_nothing_playable"] = junk
        else:
            _say_not_found(dl, status, save, name)
        return patch
    if organizer is not None:
        patch = organizer(dl, src)
        if _moved_away(patch, src):
            # the file was there a moment ago and is gone now: the client moved
            # it while we copied (a temp/incomplete folder handing off to the
            # final one). not a bad file, and not terminal. keep polling: the
            # next tick asks the client again and finds it where it went. the
            # planned destination the organizer stored is dropped, or a later
            # tick would take it as already placed (#2176)
            logger.info("video download %s: %s moved while importing, looking again",
                        dl.get("id"), src)
            return {"progress": 100.0, "dest_path": None}
        return _with_job_dir(patch, job_dir, src)
    return {"status": "completed", "progress": 100.0, "dest_path": src}


def _moved_away(patch, src) -> bool:
    """An import that failed because its source file vanished mid-import."""
    return isinstance(patch, dict) and patch.get("status") == "import_failed" \
        and bool(src) and not os.path.exists(str(src))


def current_job_file(dl: dict, *, get_status: Optional[Callable[[str, str], Any]] = None,
                     resolve_path: Optional[Callable[[Any], Any]] = None,
                     find_video: Optional[Callable[[Any, Any], Any]] = None) -> Optional[str]:
    """Where a torrent/usenet job's video is NOW, asked fresh from the client,
    or None (no client job, the client forgot it, or nothing found). For an
    unplaced download whose stored path went stale because the client moved
    the file after we read it (#2176)."""
    if str(dl.get("source") or "").lower() not in ("torrent", "usenet", "friend") or not dl.get("client_ref"):
        return None
    row_status, row_resolve = row_seams(dl)
    status = (get_status or row_status)(str(dl.get("source") or ""), str(dl.get("client_ref")))
    if status is None or getattr(status, "moving", False) is True:
        return None
    save, name = _job_content(dl, status, resolve_path or row_resolve)
    if not save:
        return None
    src = (find_video or find_video_file)(save, name)
    return str(src) if src and os.path.exists(str(src)) else None


def current_job_dir(dl: dict, *, get_status: Optional[Callable[[str, str], Any]] = None,
                    resolve_path: Optional[Callable[[Any], Any]] = None) -> Optional[str]:
    """The FOLDER a torrent/usenet job's content is in now, asked fresh from
    the client, or None (no client job, the client forgot it, or the job is a
    single file). Never the shared download folder: a pack placed by hand
    (#2755) imports everything in what this returns."""
    if str(dl.get("source") or "").lower() not in ("torrent", "usenet", "friend") or not dl.get("client_ref"):
        return None
    row_status, row_resolve = row_seams(dl)
    status = (get_status or row_status)(str(dl.get("source") or ""), str(dl.get("client_ref")))
    if status is None or getattr(status, "moving", False) is True:
        return None
    save, name = _job_content(dl, status, resolve_path or row_resolve)
    if not save:
        return None
    if (name is None and not getattr(status, "content_path", None)
            and str(dl.get("source") or "").lower() != "usenet"):
        # a torrent with no content path and no job name: ``save`` is the
        # shared download folder, every job's files. never a pack's own. (a
        # usenet client reports the job's own folder, see _job_content)
        return None
    return find_content_dir(save, name)


def _job_content(dl: dict, status: Any, resolve_path: Callable[[Any], Any]):
    """(root, name) of THIS job's finished content, as the client reports it
    right now: ``name`` is None when ``root`` is already the job's own file or
    folder."""
    # Completed → locate THIS job's finished video file, then import. Prefer the client's
    # exact content_path (this torrent's own file/folder) — the reliable anti-cross-attribution
    # signal: the shared save_path DIR holds every concurrent grab, and the torrent NAME often
    # differs from the real on-disk filename (e.g. name 'Love Island S13E42 1080p WEB H264-SKYFiRE'
    # vs file 'love.island.s13e42.1080p.web.h264-skyfire[EZTVx.to].mkv'), so save_path/name misses.
    # content_path points straight at the content. Fall back to save_path + name scoping for
    # clients that don't report it (never the largest file in the shared folder).
    content = getattr(status, "content_path", None)
    if content:
        save = resolve_path(content)
        name = None                                          # already this job's own content
        if save and _is_shared_root(content, save, status, resolve_path):
            # a resolver that couldn't map the job's own folder fell back to
            # the whole download folder. walking that imports whichever
            # neighbour is largest: look under the save folder instead
            save = None
        if not save or not os.path.exists(str(save)):
            # the content path didn't map, but the save folder does (the one
            # every name-scoped grab resolves through): the content is the
            # same folder or file under it (#2824)
            under = _under_save(content, getattr(status, "save_path", None), resolve_path)
            if under:
                save = under
    else:
        reported = getattr(status, "save_path", None) or getattr(status, "incomplete_path", None)
        save = resolve_path(reported)
        name = getattr(status, "name", None)
        # a usenet client reports the job's OWN folder (sab ``storage``, nzbget
        # FinalDir/DestDir), not the shared parent a torrent client reports.
        # looking for save/name inside it found nothing, so every usenet grab sat
        # at 100% until the stall timer failed it. scope by name only when that
        # subfolder really is there
        if str(dl.get("source") or "").lower() == "usenet" and save and name \
                and not _scoped_content(save, name):
            name = None
    return save, name


def _is_shared_root(content, resolved, status, resolve_path) -> bool:
    """True when ``content`` names the job's own file or folder inside the
    save folder, yet resolved to the save folder itself"""
    save_path = getattr(status, "save_path", None)
    c = str(content or "").replace("\\", "/").rstrip("/").lower()
    b = str(save_path or "").replace("\\", "/").rstrip("/").lower()
    if not b or c == b or not c.startswith(b + "/"):
        return False
    try:
        root = resolve_path(save_path)
        return bool(root) and os.path.isdir(str(root)) and \
            os.path.normcase(os.path.abspath(str(root))) == os.path.normcase(os.path.abspath(str(resolved)))
    except Exception:   # noqa: BLE001
        return False


def _under_save(content, save_path, resolve_path) -> Optional[str]:
    """``content`` (the client's path to the job's own file or folder) found
    under the client's save folder as this process reads it, or None"""
    c = str(content or "").replace("\\", "/").rstrip("/")
    b = str(save_path or "").replace("\\", "/").rstrip("/")
    if not c or not b or not c.lower().startswith(b.lower() + "/"):
        return None
    rel = [p for p in c[len(b) + 1:].split("/") if p]
    if not rel or ".." in rel:
        return None
    root = resolve_path(save_path)
    if not root or not os.path.isdir(str(root)):
        return None
    cand = os.path.join(str(root), *rel)
    return cand if os.path.exists(cand) else None


def video_from_files(dl: dict, status: Any, resolve_path: Callable[[Any], Any],
                     list_files: Callable[[str, str], Any]) -> Optional[str]:
    """The main video among THIS torrent's own files, asked of the client by
    hash and found under its save folder, or None. Never a neighbour's file:
    only paths the client lists for this torrent are looked at (#2824)."""
    try:
        files = list_files(str(dl.get("source") or ""), str(dl.get("client_ref")))
    except Exception:   # noqa: BLE001 - can't ask: nothing found this tick
        logger.debug("file list failed for %s", dl.get("client_ref"), exc_info=True)
        return None
    if not files:
        return None
    root = resolve_path(getattr(status, "save_path", None) or getattr(status, "incomplete_path", None))
    if not root or not os.path.isdir(str(root)):
        return None
    best, best_size = None, -1
    for rel in files:
        parts = [p for p in str(rel or "").replace("\\", "/").split("/") if p]
        if not parts or ".." in parts or not _is_video(parts[-1]) or "sample" in parts[-1].lower():
            continue
        path = os.path.join(str(root), *parts)
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if size > best_size:
            best, best_size = path, size
    if best:
        logger.info("video download %s: found %s from the client's file list",
                    dl.get("id"), best)
    return best


# a finished download whose file isn't found is said once, not every tick
_not_found_said: set = set()


def _say_not_found(dl: dict, status: Any, save, name) -> None:
    key = dl.get("id")
    if key in _not_found_said:
        return
    _not_found_said.add(key)
    logger.info("video download %s: finished in the client, but no video found at %s "
                "(client reports %s). waiting for it", key,
                os.path.join(str(save), str(name)) if save and name else save,
                getattr(status, "content_path", None) or getattr(status, "save_path", None))


def _usenet_job_dir(dl: dict, save, name, job_name=None) -> Optional[str]:
    """The usenet job's OWN download folder, or None.

    What the client reports varies: a folder (nzbget's FinalDir, sab for a
    multi-file job), the shared parent (scoped to ``<save>/<name>``), or -- sab
    for a single-file job -- the finished FILE itself. For a file the job folder
    is its parent, but only when that folder is named after the job
    (``job_name``, case-insensitive, or sab's ``<job>.N`` for a repeat name):
    a category set up without job folders puts the file straight in the
    category folder, which must never be treated as the job's own. torrents
    never get one (the client is still seeding). None unless it really is a
    folder."""
    if str(dl.get("source") or "").lower() != "usenet" or not save:
        return None
    path = _scoped_content(save, name) if name else save
    if path and os.path.isdir(path):
        return str(path)
    if path and os.path.isfile(path) and job_name:
        from core.downloads.remove_completed import matches_job_name
        parent = os.path.dirname(os.path.abspath(str(path)))
        if matches_job_name(os.path.basename(parent), job_name) and os.path.isdir(parent):
            return parent
    return None


def _with_job_dir(patch, job_dir: Optional[str], src=None):
    """Tag a completed import with its usenet job folder (transient
    ``_cleanup_dir``, stripped like the other underscore keys). The monitor
    removes the folder once the row is persisted and it is empty, so a grab no
    longer leaves an empty release folder behind in the client's completed
    folder. Only when the imported file came from inside that folder."""
    if not job_dir or not isinstance(patch, dict) or patch.get("status") != "completed":
        return patch
    if src is not None:
        try:
            inside = os.path.commonpath([os.path.abspath(str(src)), os.path.abspath(job_dir)]) \
                == os.path.abspath(job_dir)
        except ValueError:
            inside = False
        if not inside:
            return patch
    patch["_cleanup_dir"] = job_dir
    return patch


# ── production seams ──────────────────────────────────────────────────────────
def _run(coro):
    return asyncio.run(coro)


def _get_status(source: str, ref: str, client_id: Optional[str] = None):
    """Poll the torrent/usenet client that owns this job (defaulting to global active)."""
    try:
        if source == "torrent":
            from core.torrent_clients import get_adapter_for_client
        else:
            from core.usenet_clients import get_adapter_for_client
        adapter = get_adapter_for_client(client_id)
        if adapter is None:
            return None
        return _run(adapter.get_status(ref))
    except Exception:   # noqa: BLE001 - a poll hiccup = 'unknown this tick', not a failure
        logger.debug("client status poll failed for %s %s", source, ref, exc_info=True)
        return None


def _resolve_path(reported, *, source: str = "torrent", client_id: Optional[str] = None,
                  library_key: Optional[str] = None):
    try:
        if client_id or library_key:
            from core.downloads.routing import resolve_completed_path_for_client
            return resolve_completed_path_for_client(
                reported, source=source, client_id=client_id, library_key=library_key
            )
        from core.download_plugins.album_bundle import resolve_reported_save_path
        return resolve_reported_save_path(reported)
    except Exception:   # noqa: BLE001 - fall back to the raw path if the resolver isn't usable
        return reported


def _largest_video(path) -> Optional[str]:
    """The largest non-sample video file under ``path`` — accepts a single file or a
    directory to walk. This is the 'main movie/episode' pick WITHIN an already-scoped root."""
    if os.path.isfile(path):
        return str(path) if _is_video(str(path)) else None
    if not os.path.isdir(path):
        return None
    best, best_size = None, -1
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            if not _is_video(f) or "sample" in f.lower():
                continue
            p = os.path.join(dirpath, f)
            try:
                sz = os.path.getsize(p)
            except OSError:
                sz = 0
            if sz > best_size:
                best, best_size = p, sz
    return best


def _scoped_content(root, name) -> Optional[str]:
    """The on-disk path of a job's OWN content inside ``root`` — ``root/name`` (a single-file
    torrent's file, or a multi-file torrent's / nzb's folder). Tolerates a case/layout mismatch
    by matching a top-level entry. Returns None when the job's content isn't there — so we never
    fall back to scanning ``root`` itself and picking up a different job's file."""
    direct = os.path.join(root, str(name))
    if os.path.exists(direct):
        return direct
    try:
        for entry in os.listdir(root):
            if entry.lower() == str(name).lower():
                return os.path.join(root, entry)
    except OSError:
        return None
    return None


def find_video_file(root, name=None) -> Optional[str]:
    """The main video file for a download. When ``name`` (the torrent/nzb job name) is given the
    search is SCOPED to that job's own content (``root/name``), so a shared download folder
    holding several concurrent jobs can never leak a neighbour's (often larger) file into this
    import — the cross-attribution bug. With no name we fall back to the largest video in
    ``root`` (single-job folders, e.g. per-job usenet output)."""
    if not root:
        return None
    if name:
        scoped = _scoped_content(root, name)
        return _largest_video(scoped) if scoped else None
    return _largest_video(root)


def nothing_playable(root, name=None) -> Optional[str]:
    """What a finished job holds when it holds files but no playable video, e.g.
    ``'.iso, .jpg, .nfo + a sample'``; None when its content isn't there, is
    empty, or has a real video. Scoped like :func:`find_video_file`, so a
    missing job folder (a path-mapping problem) is never reported as junk."""
    if not root:
        return None
    path = _scoped_content(root, name) if name else str(root)
    if not path or not os.path.exists(path):
        return None
    if os.path.isfile(path):
        names = [os.path.basename(path)]
    else:
        names = [f for _d, _s, files in os.walk(path) for f in files]
    if not names:
        return None
    exts, sample = set(), False
    for f in names:
        if _is_video(f):
            return None                     # a real video: not this case
        ext = os.path.splitext(f)[1].lower() or "(no extension)"
        if ext.lstrip(".") in VIDEO_EXTS:   # _is_video already said it's a sample
            sample = True
            continue
        exts.add(ext)
    if not exts:
        return None                         # only samples: let the old path report it
    ordered = sorted(exts)
    shown = ", ".join(ordered[:5]) + (", ..." if len(ordered) > 5 else "")
    return shown + (" + a sample" if sample else "")


def find_content_dir(root, name=None) -> Optional[str]:
    """This job's own content as a DIRECTORY, or None when it is a single file. The pack
    path needs the folder, not the file inside it, and must never widen to ``root`` — that
    is the shared download dir holding every concurrent grab."""
    if not root:
        return None
    scoped = _scoped_content(root, name) if name else str(root)
    return scoped if scoped and os.path.isdir(scoped) else None


def row_seams(dl: dict):
    """(get_status, resolve_path) for one row: asked of the client instance
    the grab went to, its path mapped by the library routing it was grabbed
    under (#2336). A row with neither uses the default client, as before."""
    client_id = str(dl.get("client_id") or "").strip() or None
    routing_key = str(dl.get("routing_key") or "").strip() or None
    source = str(dl.get("source") or "torrent").lower()
    if source == "friend":
        # a copy from a friend's server: this one is its own client
        from core.friends.copies_in import status as copy_status
        return (lambda _src, ref: copy_status(ref)), (lambda path: path)
    if not client_id and not routing_key:
        return _get_status, _resolve_path

    def status(src, ref):
        return _get_status(src, ref, client_id=client_id)

    def resolve(reported):
        return _resolve_path(reported, source=source, client_id=client_id, library_key=routing_key)
    return status, resolve


def _list_files(source: str, ref: str, client_id: Optional[str] = None):
    """The torrent's own files from the client that owns it, or None"""
    if source != "torrent":
        return None
    try:
        from core.torrent_clients import get_adapter_for_client
        adapter = get_adapter_for_client(client_id)
        fn = getattr(adapter, "list_files", None) if adapter is not None else None
        return _run(fn(ref)) if fn else None
    except Exception:   # noqa: BLE001 - can't ask this tick
        logger.debug("file list failed for %s %s", source, ref, exc_info=True)
        return None


PENDING_PREFIX = "tag:"


def resolve_pending_ref(dl: dict) -> Optional[str]:
    """the hash for a row whose torrent client took the add but hadn't made
    the torrent yet (ref ``tag:...``, #2838), once the client has it; None
    while it's still pending or for any other row"""
    ref = str(dl.get("client_ref") or "")
    if str(dl.get("source") or "").lower() != "torrent" or not ref.startswith(PENDING_PREFIX):
        return None
    try:
        from core.torrent_clients import get_adapter_for_client
        adapter = get_adapter_for_client(str(dl.get("client_id") or "").strip() or None)
        fn = getattr(adapter, "_hash_for", None) if adapter is not None else None
        found = str(fn(ref)) if fn else ref
    except Exception:   # noqa: BLE001 - asked again next tick
        logger.debug("pending ref lookup failed for %s", ref, exc_info=True)
        return None
    return found if found and not found.startswith(PENDING_PREFIX) else None


def process_active_client_download(dl: dict, organizer=None, import_pack=None) -> dict:
    """Production entry: poll the real client + resolve + find the video for one torrent/usenet row."""
    get_status, resolve_path = row_seams(dl)
    client_id = str(dl.get("client_id") or "").strip() or None
    resolved = resolve_pending_ref(dl)
    if resolved:
        # the pending add has its torrent now: the row tracks it by its hash
        dl = {**dl, "client_ref": resolved}

    def list_files(src, ref):
        return _list_files(src, ref, client_id=client_id)
    patch = process_client_download(dl, get_status=get_status, resolve_path=resolve_path,
                                    find_video=find_video_file, organizer=organizer,
                                    import_pack=import_pack, list_files=list_files)
    if resolved and isinstance(patch, dict) and patch and not patch.get("_missing"):
        patch["client_ref"] = resolved
    return patch
