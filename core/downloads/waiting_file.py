"""a file that waits in quarantine only because AcoustID couldn't be asked about
it: "only verified" is on, and there was an outage or a rate limit.

nothing speaks against that file. when its song comes up again (the wishlist)
AcoustID is asked about it once more, instead of fetching the song a second
time: a lookup that works lets the pipeline judge the file like any other, one
that doesn't leaves it waiting. so an outage costs no downloads, and nobody has
to approve a night's worth of songs by hand.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Dict, List, Optional

from core.runtime_state import download_tasks, matched_context_lock, matched_downloads_context, tasks_lock
from utils.logging_config import get_logger

logger = get_logger("downloads.waiting_file")

#: set by the pipeline on a file it held for this reason
NOT_ASKED = "_acoustid_not_asked"
#: AcoustID didn't answer: the other songs of the run don't ask in that time
_REST_S = 300.0
_rests_until = 0.0
# what a sidecar says never changes, its name is new for every file
_read: Dict[str, Optional[Dict[str, Any]]] = {}


def _words(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _name_of(value: Any) -> str:
    return _words(value.get("name") if isinstance(value, dict) else value)


def _which_song(track_info: Any) -> Optional[tuple]:
    """the wish: the same song of the same release. a song wished for from two
    albums is two files"""
    if not isinstance(track_info, dict) or not track_info.get("name"):
        return None
    artists = track_info.get("artists") or [track_info.get("artist")]
    return _words(track_info["name"]), _name_of(artists[0] if artists else ""), _name_of(track_info.get("album"))


def _what_waits(sidecar_path: str) -> Optional[Dict[str, Any]]:
    from core.imports.paths import import_profile_id
    try:
        with open(sidecar_path, encoding="utf-8") as f:
            sidecar = json.load(f)
        context = sidecar.get("context")
        if not isinstance(context, dict) or context.get(NOT_ASKED) is not True:
            return None
        source = context.get("original_search_result") or {}
        return {"song": _which_song(context.get("track_info")), "profile": import_profile_id(context),
                "source": f"{source.get('username')}_{source.get('filename')}"}
    except Exception as exc:  # noqa: BLE001 - an unreadable one waits for the person
        logger.debug("sidecar %s not read: %s", sidecar_path, exc)
        return None


def waiting_for(quarantine_dir: str, track_info: Any, profile_id: Any = None) -> List[Dict[str, Any]]:
    """the files that wait for this very song, newest first, ``{"id", "source"}`` each"""
    song = _which_song(track_info)
    if song is None or not os.path.isdir(quarantine_dir):
        return []
    found = []
    names = {name for name in os.listdir(quarantine_dir) if name.endswith(".json")}
    for gone in [path for path in list(_read) if os.path.basename(path) not in names]:
        _read.pop(gone, None)
    for name in sorted(names, reverse=True):
        path = os.path.join(quarantine_dir, name)
        if path not in _read:
            _read[path] = _what_waits(path)
        its = _read[path]
        if its and its["song"] == song and (its["profile"] or 1) == (profile_id or 1):
            found.append({"id": name[:-len(".json")], "source": its["source"]})
    return found


def _still_waits(file_path: str, sidecar_path: str) -> Optional[str]:
    """why the import would only hold the file again, None when it wouldn't.
    raises ValueError for a file AcoustID can never be asked about"""
    global _rests_until
    from core.acoustid_client import AcoustIDClient
    from core.imports.pipeline import _acoustid_required
    client = AcoustIDClient()
    with open(sidecar_path, encoding="utf-8") as f:
        context = json.load(f).get("context") or {}
    # switched off since: it's let in like every other file
    if not client.is_available()[0] or not _acoustid_required(context):
        return None
    if time.monotonic() < _rests_until:
        return "AcoustID didn't answer a moment ago"
    lookup = client.lookup_with_status(file_path) or {}
    why = str(lookup.get("error") or "AcoustID lookup failed")
    if lookup.get("status") == "fingerprint_error":
        raise ValueError(why)
    if lookup.get("status") not in ("error", "no_backend", "unavailable"):
        return None
    _rests_until = time.monotonic() + _REST_S
    return why


def _not_again(task_id: str, source: str) -> None:
    with tasks_lock:
        if task_id in download_tasks:
            its = download_tasks[task_id]
            its["used_sources"] = set(its.get("used_sources") or ()) | {source}


def try_waiting_file(task_id: str, batch_id: Optional[str], track: Any, *, quarantine_dir: str, restore_dir: str,
                     post_process: Callable, on_download_completed: Callable) -> bool:
    """True when the song's own file was here: it went to the import, or it
    still waits and the task is over. False to search as usual"""
    from core.imports.paths import import_profile_id
    from core.imports.quarantine import approve_quarantine_entry, get_quarantine_entry_stream_info
    from core.imports.upgrade_intent import CONTEXT_KEY, attach_upgrade_intent
    with tasks_lock:
        task = download_tasks.get(task_id) or {}
        track_info, intent = task.get("track_info"), task.get(CONTEXT_KEY)
        if not task or task.get("_user_manual_pick") or task.get("_waiting_file_tried"):
            return False
        task["_waiting_file_tried"] = True
    name, still = getattr(track, "name", ""), None
    for entry in waiting_for(quarantine_dir, track_info,
                             import_profile_id({"track_info": track_info, "batch_id": batch_id})):
        held = get_quarantine_entry_stream_info(quarantine_dir, entry["id"])
        try:
            still = held and _still_waits(held[0], os.path.join(quarantine_dir, f"{entry['id']}.json"))
        except ValueError as exc:
            logger.info("'%s' is here, but AcoustID can't read that file, looking for another: %s", name, exc)
            _not_again(task_id, entry["source"])
            continue
        if held:
            break
    else:
        return False

    if still:
        logger.info("'%s' is here and waits, AcoustID still can't be asked: %s", name, still)
        with tasks_lock:
            if task_id in download_tasks:
                download_tasks[task_id].update(
                    status="failed", quarantine_entry_id=entry["id"],
                    error_message=f"Already downloaded: the file waits in Downloads, Quarantine until AcoustID "
                                  f"can be asked about it ({still}).")
        if batch_id:
            on_download_completed(batch_id, task_id, False)
        return True

    restored = approve_quarantine_entry(quarantine_dir, entry["id"], restore_dir)
    if restored is None:
        return False
    path, context, _trigger = restored
    logger.info("'%s' was here already, asking AcoustID about it again: %s", name, path)
    context.pop(NOT_ASKED, None)
    context.update(task_id=task_id, batch_id=batch_id)
    attach_upgrade_intent(context, intent)
    context_key = f"waiting_{task_id}"
    with tasks_lock:
        if task_id in download_tasks:
            download_tasks[task_id].update(status="post_processing", filename=path)
    _not_again(task_id, entry["source"])    # not the song after all: the next one is another file
    with matched_context_lock:
        matched_downloads_context[context_key] = context
    post_process(context_key, context, path, task_id, batch_id)
    return True


__all__ = ["NOT_ASKED", "try_waiting_file", "waiting_for"]
