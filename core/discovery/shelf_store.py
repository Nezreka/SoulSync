"""Answers that took long to compute, kept on disk across a restart.

The discover shelves and the library counts live in process caches. On a
1.2M-track library refilling them reads for minutes each, so after every
restart the first page opened put one such request on each request thread and
nothing else, the home page included, was served until they were done. The
last answer is written next to the database and served while the background
warmer builds the new one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("discovery.shelf_store")

FOLDER = "answer_cache"
#: older than this is computed again rather than shown
MAX_AGE_S = 2 * 86400.0


def _folder(database: Any) -> Optional[Path]:
    path = getattr(database, "database_path", None)
    if not isinstance(path, (str, os.PathLike)) or not str(path) or str(path) == ":memory:":
        return None
    return Path(path).parent / FOLDER


def _file(folder: Path, group: str, key: Any) -> Path:
    name = re.sub(r"[^A-Za-z0-9_]+", "_", group)
    return folder / f"{name}-{hashlib.sha256(repr(key).encode()).hexdigest()[:24]}.json"


def save(database: Any, group: str, key: Any, value: Any) -> None:
    try:
        folder = _folder(database)
        if folder is None:
            return
        folder.mkdir(exist_ok=True)
        target = _file(folder, group, key)
        partial = target.with_suffix(f".{os.getpid()}.part")
        partial.write_text(json.dumps({"at": time.time(), "key": repr(key), "value": value}),
                           encoding="utf-8")
        os.replace(partial, target)
    except Exception as exc:  # noqa: BLE001 - it only costs the head start
        logger.debug("answer not kept (%s): %s", group, exc)


def load(database: Any, group: str, key: Any, max_age: float = MAX_AGE_S) -> Any:
    """The kept value, or None when there is none, it is too old or unreadable."""
    try:
        folder = _folder(database)
        if folder is None:
            return None
        kept = json.loads(_file(folder, group, key).read_text(encoding="utf-8"))
        if kept["key"] != repr(key) or not 0 <= time.time() - kept["at"] < max_age:
            return None
        return kept["value"]
    except FileNotFoundError:
        return None
    except Exception as exc:  # noqa: BLE001
        logger.debug("kept answer unreadable (%s): %s", group, exc)
        return None


def drop(database: Any, group: str) -> None:
    """Forget a group's answers; "name_*" is every group starting so."""
    try:
        folder = _folder(database)
        if folder is None or not folder.is_dir():
            return
        name = re.sub(r"[^A-Za-z0-9_*]+", "_", group)
        for path in folder.glob(f"{name}-*.json"):
            path.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("kept answers not dropped (%s): %s", group, exc)


def has_any(database: Any, group: str) -> bool:
    try:
        folder = _folder(database)
        return folder is not None and next(folder.glob(f"{group}*-*.json"), None) is not None
    except Exception:  # noqa: BLE001
        return False


__all__ = ["drop", "has_any", "load", "save"]
