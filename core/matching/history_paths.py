"""Resolve a ``library_history`` row to a playable on-disk file.

Lifted out of ``web_server`` so the fallback chain — and its collision-safety —
is an importable, unit-tested seam.

``resolve_recorded_audio_path`` only answers for the file the row was made for.
A *destructive* delete (``/api/verification/<id>/delete`` → ``os.remove``) and
the orphan cleanup use it: when that file was replaced, the title lookup hands
back the replacement (#3030).

``resolve_history_audio_path`` adds the tracks-table fallback by title, for
playing, comparing and approving an entry.

Side effects are injected so the decision logic is pure:
  - ``exists(path) -> bool``                     (os.path.exists)
  - ``resolve_library_path(raw) -> str | None``  (transfer/download/library prefix swap)
  - ``lookup_titled_paths(title) -> list[str]``  (tracks.file_path WHERE LOWER(title)=LOWER(?))
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional


def resolve_recorded_audio_path(
    row: Dict[str, Any],
    *,
    exists: Callable[[str], bool],
    resolve_library_path: Callable[[str], Optional[str]],
) -> Optional[str]:
    """Return the on-disk path of the file the row recorded, or None when it is
    gone: the recorded path as-is, then the prefix-swap resolver. Never looks
    the song up by title, so another file of it is never returned."""
    raw_path = (row.get("file_path") or "").strip()
    if not raw_path:
        return None
    if exists(raw_path):
        return raw_path
    resolved = resolve_library_path(raw_path)
    return resolved if resolved and exists(resolved) else None


def resolve_history_audio_path(
    row: Dict[str, Any],
    *,
    exists: Callable[[str], bool],
    resolve_library_path: Callable[[str], Optional[str]],
    lookup_titled_paths: Callable[[str], List[str]],
) -> Optional[str]:
    """Return the on-disk path for a history row, or None. Fallback chain:
    1. the recorded path as-is,
    2. the prefix-swap resolver (Docker↔host / transfer→library),
    3. the tracks-table mirror by title (knows the CURRENT path after a rename),
       resolved the same way — but only when it can be picked UNAMBIGUOUSLY.
    """
    recorded = resolve_recorded_audio_path(
        row, exists=exists, resolve_library_path=resolve_library_path)
    if recorded:
        return recorded

    title = (row.get("title") or "").strip()
    if not title:
        return None

    artist = (row.get("artist_name") or "").strip()
    candidates = [p for p in (lookup_titled_paths(title) or []) if p]

    # Same-title collisions across artists exist, and approve() tags this path,
    # so be strict: when the row names an artist, only accept candidates whose
    # path mentions it; with no artist, only an unambiguous single candidate.
    artist_l = artist.lower()
    if artist_l:
        candidates = [p for p in candidates if artist_l in p.lower()]
    elif len(candidates) != 1:
        return None

    for cand in candidates:
        cand_resolved = resolve_library_path(cand)
        if cand_resolved and exists(cand_resolved):
            return cand_resolved
    return None


__all__ = ["resolve_history_audio_path", "resolve_recorded_audio_path"]
