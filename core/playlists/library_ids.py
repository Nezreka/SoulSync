"""which library song each row of a playlist is.

a playlist row is a title and an artist, sometimes with the library id the
matching left on it. anything that works by sound or by plays (suggestions,
ordering by sound) needs the id for every row that has one."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence


def _stamped(row: Dict[str, Any]) -> Optional[int]:
    extra = row.get("extra_data")
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except ValueError:
            return None
    if not isinstance(extra, dict) or extra.get("library_track_id_kind") != "lib2":
        return None
    try:
        return int(extra.get("library_track_id") or 0) or None
    except (TypeError, ValueError):
        return None


def library_ids(database, rows: Sequence[Dict[str, Any]]) -> List[Optional[int]]:
    """one library song id per row, None where the library has no such song"""
    from core.discovery.playable import MAX_RESOLVE, resolve_playable_tracks
    ids = [_stamped(r) for r in rows]
    stamped = sorted({t for t in ids if t})
    if stamped:
        # a song removed since it was matched isn't there to work with
        there = set()
        with database._get_connection() as conn:
            for i in range(0, len(stamped), 800):
                chunk = stamped[i:i + 800]
                there.update(int(r[0]) for r in conn.execute(
                    "SELECT t.id FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id = t.id "
                    "AND COALESCE(f.file_state, 'active') = 'active' "
                    f"WHERE t.id IN ({','.join('?' * len(chunk))})", chunk))
        ids = [t if t in there else None for t in ids]
    missing = [n for n, t in enumerate(ids) if t is None and rows[n].get("track_name") and rows[n].get("artist_name")]
    for i in range(0, len(missing), MAX_RESOLVE):
        part = missing[i:i + MAX_RESOLVE]
        asked = [{"title": rows[n]["track_name"], "artist": rows[n]["artist_name"]} for n in part]
        # one answer per song asked, in the same order, found or not
        answers = resolve_playable_tracks(database, asked).get("queue_tracks") or []
        if len(answers) == len(part):
            for n, answer in zip(part, answers, strict=True):
                ids[n] = int(answer["lib2_track_id"]) if answer.get("lib2_track_id") else None
    return ids


__all__ = ["library_ids"]
