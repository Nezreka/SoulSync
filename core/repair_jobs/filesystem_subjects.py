"""Filesystem coverage for repair tools that remain useful before import."""

from __future__ import annotations

import os
from pathlib import PurePath
from typing import Any, Iterable

from core.repair_jobs.base import walk_library
from utils.logging_config import get_logger

logger = get_logger("repair_jobs.filesystem_subjects")

AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".wav",
    ".wma", ".aiff", ".aif", ".ape", ".wv", ".dsf", ".dff",
}


def _path_key(path: Any) -> str:
    return os.path.normcase(os.path.realpath(os.path.normpath(str(path or ""))))


def _suffix_key(path: Any, depth: int = 4) -> str:
    parts = str(path or "").replace("\\", "/").lower().split("/")
    return "/".join(parts[-depth:])


def repair_scan_roots(context: Any) -> list[str]:
    """Explicit transfer and configured music roots, de-nested and existing."""
    roots: list[str] = []
    candidates: list[str] = [str(getattr(context, "transfer_folder", "") or "")]
    if getattr(context, "config_manager", None) is not None:
        from core.library2.file_delete import _library_roots

        candidates.extend(_library_roots(context.config_manager))
    # Upstream #1504: own-library roots too, not only the shared folder.
    from core.repair_jobs.base import all_library_roots

    candidates.extend(all_library_roots(context))
    for candidate in candidates:
        resolved = _path_key(candidate)
        if resolved and os.path.isdir(resolved) and resolved not in roots:
            roots.append(resolved)
    def contains(outer: str, inner: str) -> bool:
        try:
            return os.path.commonpath([outer, inner]) == outer
        except ValueError:
            return False

    return [
        root for root in roots
        if not any(other != root and contains(other, root) for other in roots)
    ]


def filesystem_audio_files(
    context: Any,
    *,
    include_indexed: bool = False,
    extensions: Iterable[str] = AUDIO_EXTENSIONS,
) -> list[str]:
    """Walk repair roots and return audio paths, excluding indexed files by default.

    A scoped run (one artist, one album) keeps to its exact file allowlist:
    the lossy converter, ReplayGain and the AAC fixer all added every
    unindexed file on disk to a run asked for one artist, with Fix All
    applying them (the converter with the default profile's delete-original).
    A loose file the allowlist names itself still counts."""
    from core.repair_jobs.base import _file_scope_key, file_path_in_scope, get_scope_file_paths
    scoped = get_scope_file_paths(context)
    if scoped is not None and not scoped:
        return []
    allowed = {str(ext).lower() for ext in extensions}
    indexed_exact: set[str] = set()
    indexed_suffixes: set[str] = set()
    if not include_indexed:
        try:
            from core.library2.maintenance_subjects import indexed_file_paths
            from core.library2.paths import resolve_lib2_path

            # only the paths: every file's details at once is gigabytes on a
            # big library. a locked album's files count too, they aren't loose
            for path in indexed_file_paths(context.db):
                raw = str(path or "")
                resolved = raw if os.path.isfile(raw) else resolve_lib2_path(
                    raw, config_manager=context.config_manager,
                )
                indexed_exact.add(_path_key(resolved or raw))
                indexed_suffixes.add(_suffix_key(raw))
        except Exception as exc:
            # The filesystem scan is specifically the no-catalogue fallback.
            logger.debug(
                "Indexed-file exclusion unavailable; using filesystem fallback: %s",
                exc,
            )

    found: list[str] = []
    seen: set[str] = set()
    # a run on one song goes only where that song can be
    on_the_way = None if scoped is None else {
        _file_scope_key(folder) for path in scoped for folder in PurePath(path).parents}
    for root_dir in repair_scan_roots(context):
        for root, dirs, files in walk_library(root_dir):
            if context.check_stop():
                return found
            if on_the_way is not None:
                dirs[:] = [d for d in dirs if _file_scope_key(os.path.join(root, d)) in on_the_way]
            for name in files:
                if os.path.splitext(name)[1].lower() not in allowed:
                    continue
                path = os.path.join(root, name)
                key = _path_key(path)
                if key in seen:
                    continue
                seen.add(key)
                if not include_indexed and (
                    key in indexed_exact or _suffix_key(path) in indexed_suffixes
                ):
                    continue
                if not file_path_in_scope(path, scoped):
                    continue
                found.append(path)
    return found


__all__ = ["AUDIO_EXTENSIONS", "filesystem_audio_files", "repair_scan_roots"]
