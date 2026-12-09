"""curated mirrors (#2506): a mirror that is yours to arrange.

a plain mirror is its source: every refresh rewrites the track list in the
source's order. a curated mirror still takes what its source adds, but the
list is yours: tracks you put in (a song from your library, or a
placeholder for one you don't have yet) stay where you put them, the order
you set stays, and with "keep removed tracks" on a song the source drops
stays too, until you remove it. a song you remove stays gone even while the
source still lists it.

the server playlist follows the mirror's order after every sync
(core/sync/playlist_order.align_after_sync), so a song matched late lands
in its place on plex, not at the end.

rows carry an ``origin``: None or 'source' (from the source), 'manual'
(you put it in), 'kept' (the source dropped it, kept by the policy).
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ORIGIN_SOURCE = 'source'
ORIGIN_MANUAL = 'manual'
ORIGIN_KEPT = 'kept'
ORIGINS = (ORIGIN_SOURCE, ORIGIN_MANUAL, ORIGIN_KEPT)


def _sid(track: Dict[str, Any]) -> str:
    """the id the row is stored under: the source's own, or for an id-less
    track (a file import, an itunes song) the ``file:`` id mirror_playlist
    gives it, so an incoming id-less song and its stored row agree"""
    from core.playlists.source_refs import stable_source_track_id
    return stable_source_track_id(track)


def track_identity(track: Dict[str, Any]) -> Tuple[str, str]:
    """what makes two rows the same song: the id it's stored under, else
    (no title at all) its artist."""
    sid = _sid(track)
    if sid:
        return ('id', sid)
    return ('name', ' '.join(str(track.get('artist_name') or '').lower().split()))


def _is_source(row: Dict[str, Any]) -> bool:
    return (row.get('origin') or ORIGIN_SOURCE) in (ORIGIN_SOURCE, ORIGIN_KEPT)


def merge_refresh(current: List[Dict[str, Any]], incoming: List[Dict[str, Any]], *,
                  keep_removed: bool = False,
                  hidden: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """the curated list after its source sent ``incoming``.

    ``current`` is the mirror's rows in its order (each with ``origin``),
    ``incoming`` the source's list. pure: nothing is written.

    - a source song still in the source keeps its place in your order and
      takes the source's fresh data;
    - your own rows stay where they are;
    - a source song the source dropped goes, or stays as 'kept' with
      ``keep_removed``;
    - a song the source added goes in after the song before it in the
      source (and after anything you put right behind that one), or first;
    - a song you removed (its id in ``hidden``) stays out.
    """
    hidden_ids: Set[str] = {str(h) for h in (hidden or []) if str(h or '').strip()}

    def is_hidden(t: Dict[str, Any]) -> bool:
        sid = _sid(t)
        return bool(sid) and sid in hidden_ids

    fresh = [dict(t, origin=ORIGIN_SOURCE) for t in (incoming or []) if not is_hidden(t)]
    waiting: Dict[Tuple[str, str], deque] = defaultdict(deque)
    for i, t in enumerate(fresh):
        waiting[track_identity(t)].append(i)

    placed: List[Dict[str, Any]] = []
    placed_from: Dict[int, int] = {}      # fresh index -> id() of the placed dict
    for row in current or []:
        origin = row.get('origin') or ORIGIN_SOURCE
        if origin == ORIGIN_MANUAL:
            placed.append(row)
            continue
        if is_hidden(row):
            continue
        queue = waiting.get(track_identity(row))
        if queue:
            i = queue.popleft()
            merged = dict(row)
            merged.update({k: v for k, v in fresh[i].items() if v not in (None, '')})
            merged['origin'] = ORIGIN_SOURCE
            # a refresh carries no date added: the row's own stays
            if row.get('added_at'):
                merged['added_at'] = row['added_at']
            placed.append(merged)
            placed_from[i] = id(merged)
        elif keep_removed:
            placed.append(dict(row, origin=ORIGIN_KEPT))

    for i, t in enumerate(fresh):
        if i in placed_from:
            continue
        # anchor: the nearest song before it in the source that's placed
        anchor_at = None
        for j in range(i - 1, -1, -1):
            if j in placed_from:
                target = placed_from[j]
                anchor_at = next(k for k, r in enumerate(placed) if id(r) == target)
                break
        if anchor_at is None:
            # first in the source: before the first source song you have
            at = next((k for k, r in enumerate(placed) if _is_source(r)), len(placed))
        else:
            at = anchor_at + 1
            while at < len(placed) and not _is_source(placed[at]):
                at += 1
        placed.insert(at, t)
        placed_from[i] = id(t)
    return placed


def same_songs(a: Iterable[Dict[str, Any]], b: Iterable[Dict[str, Any]]) -> bool:
    """do two lists hold the same songs, counting repeats (order aside)?"""
    return Counter(track_identity(t) for t in a) == Counter(track_identity(t) for t in b)


__all__ = ['ORIGIN_SOURCE', 'ORIGIN_MANUAL', 'ORIGIN_KEPT', 'ORIGINS',
           'track_identity', 'merge_refresh', 'same_songs']
