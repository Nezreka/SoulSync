"""The original cover, kept when you pick a new one.

Picking a cover (or an artist photo) overwrites ``cover.jpg`` / ``artist.jpg``
in the music folders. Before a folder's file is first replaced, it is copied
into SoulSync's own data folder, next to its database, keyed by the album or
artist. Nothing extra lands in the music folders (a read-only share, a media
server scanning for images: neither sees it), and later picks never replace
a kept copy, so "Revert to original" always means what the folder had before
SoulSync touched it. An album over several folders (one per disc) keeps one
per folder.

A manifest says where each copy came from and when, and the image address
the library had before the first pick (so reverting restores that too).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library.art_backup")

KINDS = ("album", "artist")


def _root(database) -> Path:
    db_path = str(getattr(database, "database_path", "") or os.environ.get("DATABASE_PATH", "database/music_library.db"))
    return Path(db_path).resolve().parent / "art_originals"


def _slot(database, kind: str, entity_id: Any) -> Path:
    if kind not in KINDS:
        raise ValueError(f"kind must be album or artist, got {kind!r}")
    key = hashlib.sha1(f"{kind}:{entity_id}".encode("utf-8")).hexdigest()[:20]
    return _root(database) / f"{kind}-{key}"


def _read(slot: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads((slot / "manifest.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _write(slot: Path, data: Dict[str, Any]) -> None:
    tmp = slot / "manifest.json.tmp"
    tmp.write_text(json.dumps(data), "utf-8")
    os.replace(tmp, slot / "manifest.json")


def original(database, kind: str, entity_id: Any) -> Optional[Dict[str, Any]]:
    """the kept originals' manifest ({files: [...], image_url, kept_at}), or None"""
    data = _read(_slot(database, kind, entity_id))
    if not data:
        return None
    slot = _slot(database, kind, entity_id)
    data["files"] = [f for f in data.get("files") or [] if (slot / f["stored"]).is_file()]
    if not data["files"] and not data.get("image_url"):
        return None
    return data


def keep_original(database, kind: str, entity_id: Any, folders: Iterable[Optional[str]], filename: str,
                  image_url: Optional[str] = None) -> int:
    """copy each folder's ``filename`` aside before it's replaced, once per
    folder. returns how many were kept now"""
    slot = _slot(database, kind, entity_id)
    data = _read(slot) or {"kind": kind, "entity_id": str(entity_id), "files": [], "image_url": None,
                           "kept_at": int(time.time())}
    if image_url and not data.get("image_url") and not data.get("files"):
        # the address the library had before the very first pick
        data["image_url"] = image_url
    known = {f["folder"] for f in data["files"]}
    kept = 0
    for folder in folders or ():
        if not folder or folder in known:
            continue
        src = Path(folder) / filename
        if not src.is_file():
            continue
        try:
            raw = src.read_bytes()
            slot.mkdir(parents=True, exist_ok=True)
            stored = f"{hashlib.sha1(folder.encode('utf-8')).hexdigest()[:12]}{src.suffix.lower() or '.jpg'}"
            tmp = slot / (stored + ".tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, slot / stored)
        except OSError as exc:
            logger.warning("couldn't keep the original %s: %s", src, exc)
            continue
        data["files"].append({"folder": folder, "filename": filename, "stored": stored})
        known.add(folder)
        kept += 1
    if kept or (data.get("image_url") and not (slot / "manifest.json").is_file()):
        try:
            slot.mkdir(parents=True, exist_ok=True)
            _write(slot, data)
        except OSError as exc:
            logger.warning("couldn't note the kept originals for %s %s: %s", kind, entity_id, exc)
    return kept


def restore(database, kind: str, entity_id: Any) -> Optional[Dict[str, Any]]:
    """put each original back in its folder. returns {image_url, bytes (the
    first file's), restored, failed} or None when nothing is kept. what went
    back is forgotten; a folder that couldn't be written keeps its copy"""
    info = original(database, kind, entity_id)
    if info is None:
        return None
    slot = _slot(database, kind, entity_id)
    restored: List[str] = []
    failed: List[Dict[str, str]] = []
    first: Optional[bytes] = None
    left = []
    for f in info["files"]:
        data = (slot / f["stored"]).read_bytes()
        if first is None:
            first = data
        target = os.path.join(f["folder"], f["filename"])
        tmp = target + ".tmp"
        try:
            if not os.path.isdir(f["folder"]):
                raise OSError("the folder isn't there")
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, target)
            restored.append(f["folder"])
        except OSError as exc:
            try:
                os.remove(tmp)
            except OSError:
                pass
            failed.append({"folder": f["folder"], "error": str(exc)})
            left.append(f)
    if left:
        _write(slot, {**info, "files": left})
        for f in info["files"]:
            if f not in left:
                try:
                    (slot / f["stored"]).unlink()
                except OSError:
                    pass
    else:
        forget(database, kind, entity_id)
    return {"image_url": info.get("image_url"), "bytes": first, "restored": restored, "failed": failed}


def forget(database, kind: str, entity_id: Any) -> None:
    slot = _slot(database, kind, entity_id)
    if not slot.is_dir():
        return
    for p in slot.iterdir():
        try:
            p.unlink()
        except OSError:
            pass
    try:
        slot.rmdir()
    except OSError:
        pass
