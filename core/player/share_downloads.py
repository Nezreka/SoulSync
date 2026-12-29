"""Public share-link ZIP64 downloads and direct file-copy import (Phase 4.4).

* ``allow_download`` is **off by default** per share link and strictly admin-gated.
* Streaming uncompressed ZIP64 (``ZIP_STORED``, ``allowZip64=True``) supports
  multi-GB lossless FLAC albums/playlists without recompressing audio.
* Direct file-copy import copies shared tracks into another SoulSync install
  while reusing already-present local files by SHA-256 content hash or
  normalized ``(artist, album, title)`` key.
"""

from __future__ import annotations

import hashlib
import io
import re
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


def ensure_schema(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS share_link_download_flags (
                link_id INTEGER PRIMARY KEY,
                allow_download INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.commit()


def set_allow_download(db: Any, link_id: int, allow: bool, *, now: Optional[float] = None) -> Dict[str, Any]:
    ensure_schema(db)
    ts = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO share_link_download_flags (link_id, allow_download, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(link_id) DO UPDATE SET
                allow_download = excluded.allow_download,
                updated_at = excluded.updated_at
            """,
            (int(link_id), 1 if allow else 0, ts),
        )
        conn.commit()
    return {"link_id": int(link_id), "allow_download": bool(allow), "updated_at": ts}


def is_download_allowed(db: Any, link_id: int) -> bool:
    """Default-closed: returns False unless explicitly enabled for this link."""
    ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT allow_download FROM share_link_download_flags WHERE link_id = ?",
            (int(link_id),),
        ).fetchone()
    return bool(row and row[0])


def sanitize_archive_name(raw_name: str, fallback: str = "track") -> str:
    parts = [p for p in str(raw_name or "").replace("\\", "/").split("/") if p and p not in (".", "..")]
    cleaned_parts = [_SAFE_NAME.sub("_", p).strip(". ")[:120] for p in parts]
    cleaned_parts = [p for p in cleaned_parts if p]
    return "/".join(cleaned_parts) or fallback


def build_zip64_file(
    entries: Iterable[Mapping[str, Any]],
    *,
    dest_file: Optional[Path] = None,
) -> Path:
    """Build an uncompressed ZIP64 archive (ZIP_STORED, allowZip64=True) from file entries.

    Each entry must have ``path`` (existing file path) and optional ``arcname``.
    """
    target = dest_file or Path(tempfile.mkstemp(prefix="soulsync_share_", suffix=".zip")[1])
    used_names: Set[str] = set()
    with zipfile.ZipFile(target, mode="w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for idx, entry in enumerate(entries, start=1):
            src = Path(str(entry.get("path") or ""))
            if not src.is_file():
                continue
            raw_arc = str(entry.get("arcname") or src.name)
            arc = sanitize_archive_name(raw_arc, f"track_{idx:03d}{src.suffix}")
            base = arc
            suffix_num = 1
            while arc.lower() in used_names:
                p = Path(base)
                arc = str(p.with_name(f"{p.stem} ({suffix_num}){p.suffix}")).replace("\\", "/")
                suffix_num += 1
            used_names.add(arc.lower())
            zf.write(src, arcname=arc)
    return target


def stream_zip64_chunks(
    entries: Iterable[Mapping[str, Any]],
    *,
    chunk_size: int = 65536,
) -> Iterator[bytes]:
    """Stream an uncompressed ZIP64 archive in chunks and remove its temp file afterward."""
    tmp_path = build_zip64_file(entries)
    try:
        with tmp_path.open("rb") as fh:
            while True:
                buf = fh.read(chunk_size)
                if not buf:
                    break
                yield buf
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def import_shared_files(
    target_root: Path | str,
    entries: Iterable[Mapping[str, Any]],
    *,
    existing_hashes: Optional[Set[str]] = None,
    existing_keys: Optional[Set[Tuple[str, str, str]]] = None,
) -> Dict[str, Any]:
    """Direct file-copy import from a share link into a SoulSync target directory.

    Reuses already-present local copies matched by SHA-256 content hash or
    normalized ``(artist, album, title)`` key instead of duplicating audio files.
    """
    root = Path(target_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    known_hashes = set(existing_hashes or ())
    known_keys = set(existing_keys or ())

    copied: List[Dict[str, Any]] = []
    reused: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        src = Path(str(entry.get("path") or ""))
        artist = str(entry.get("artist") or "Unknown Artist").strip()
        album = str(entry.get("album") or "Shared").strip()
        title = str(entry.get("title") or src.stem).strip()
        norm_key = (artist.lower(), album.lower(), title.lower())

        if norm_key in known_keys:
            reused.append({"title": title, "artist": artist, "album": album, "reason": "local_metadata_match"})
            continue
        if not src.is_file():
            skipped.append({"title": title, "artist": artist, "reason": "source_missing"})
            continue
        digest = str(entry.get("sha256") or "").strip().lower() or sha256_file(src)
        if digest in known_hashes:
            reused.append({"title": title, "artist": artist, "album": album, "sha256": digest, "reason": "local_hash_match"})
            continue

        dest_dir = (root / sanitize_archive_name(artist, "Unknown Artist") / sanitize_archive_name(album, "Shared")).resolve()
        if root not in dest_dir.parents and dest_dir != root:
            skipped.append({"title": title, "artist": artist, "reason": "invalid_destination"})
            continue
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_name = sanitize_archive_name(src.name, f"{title}{src.suffix}")
        dest = dest_dir / dest_name
        counter = 1
        while dest.exists():
            dest = dest_dir / f"{Path(dest_name).stem} ({counter}){src.suffix}"
            counter += 1
        shutil.copy2(str(src), str(dest))
        known_hashes.add(digest)
        known_keys.add(norm_key)
        copied.append({
            "title": title,
            "artist": artist,
            "album": album,
            "path": str(dest),
            "sha256": digest,
        })

    return {
        "copied_count": len(copied),
        "reused_count": len(reused),
        "skipped_count": len(skipped),
        "copied": copied,
        "reused": reused,
        "skipped": skipped,
    }


def zip64_entry_names(raw_bytes: bytes) -> List[str]:
    """Helper to inspect archive entry names from ZIP64 bytes (for verification/tests)."""
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        return zf.namelist()
