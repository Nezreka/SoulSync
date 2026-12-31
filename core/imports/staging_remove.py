"""take a file out of the import folder that was put there by mistake (#3184).

it goes to the deleted files, so a wrong click can be put back. only what the
import page lists can go: a music file inside the import folder, and never one
an import is working on right now.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("imports.staging_remove")

SOURCE = "import_folder"
MOST = 5000          # files one call takes

GONE = "gone"            # not there any more, or never a file of the import folder
IMPORTING = "importing"
FAILED = "failed"


def _inside(path: str, folder: str) -> bool:
    try:
        return path != folder and os.path.commonpath([folder, path]) == folder
    except ValueError:  # another drive
        return False


def remove(worker: Any, staging: str, transfer: str, files: Iterable[str], *,
           progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
    """move these files to the deleted files, and drop the folders they leave
    with no music in them. ``kept`` says what stayed and why."""
    from core.imports.file_ops import _STAGING_AUDIO_EXTS, clear_finished_staging
    from core.library.deleted_quarantine import quarantine_mover

    root = os.path.realpath(staging) if staging else ""
    busy = {os.path.realpath(f) for f in worker.files_in_work()} if worker is not None else set()
    move = quarantine_mover(transfer, SOURCE)
    picked = list(dict.fromkeys(files))
    gone: List[str] = []
    kept: List[Dict[str, str]] = []
    for done, name in enumerate(picked):
        if progress:
            progress(done, len(picked))
        # the real place, so a link in the import folder can't name a file elsewhere
        path = os.path.realpath(name)
        why = ""
        if (not root or not _inside(path, root) or not os.path.isfile(path)
                or os.path.splitext(path)[1].lower() not in _STAGING_AUDIO_EXTS):
            why = GONE
        elif path in busy:
            why = IMPORTING
        else:
            try:
                move(path)
                gone.append(path)
            except OSError as exc:
                logger.warning("could not take %s out of the import folder: %s", path, exc)
                why = FAILED
        if why:
            kept.append({"name": os.path.basename(name), "why": why})
    if gone:
        clear_finished_staging(staging, gone)
        logger.info("[Import] %d file(s) taken out of the import folder, %d kept", len(gone), len(kept))
    return {"removed": len(gone), "kept": kept}
