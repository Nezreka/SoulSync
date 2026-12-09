"""Pure planners for sync-editor playlist mutations (#768 Bug C).

The sync editor's "Find & add" and remove actions rewrite the whole server
playlist from a flat list of track IDs (Subsonic/Navidrome + Jellyfin have no
position-level ops). Two bugs lived in the inline endpoint logic:

* **Duplicate on manual match.** "Find & add" always *inserted* the chosen
  track — but when the user is matching an UNMATCHED source to a server track
  that's already in the playlist (an orphan "extra"), the intent is to LINK
  them, not add a second copy. Each attempt appended another duplicate
  (positions 72, 73, 74…). ``plan_playlist_add`` skips the insert when it's a
  link to an already-present track (the caller still persists the override).

* **Delete removes ALL copies.** The inline remove filtered out *every* entry
  with the target ID. With duplicates present, deleting one removed them all.
  ``remove_one_occurrence`` drops a single entry (duplicates are the same
  track, so removing any one is correct).

Pure, no I/O — the caller fetches the current track-id list and applies the
returned plan to the media-server client.
"""

from __future__ import annotations

from collections import Counter
from typing import List, Optional, Tuple


def plan_playlist_add(
    current_ids: List[str],
    track_id: str,
    *,
    is_link: bool,
    position: Optional[int] = None,
) -> dict:
    """Plan a "Find & add" against a flat track-id playlist.

    ``is_link`` is True when the add carries a ``source_track_id`` (i.e. the
    user is matching an unmatched source to this server track). In that case,
    if the track is ALREADY in the playlist, return ``should_insert=False`` so
    the caller only records the override and never duplicates it.

    Returns ``{'should_insert': bool, 'new_ids': [...]}``. ``new_ids`` equals
    the input (stringified) when no insert is needed."""
    tid = str(track_id)
    current = [str(t) for t in current_ids]
    if is_link and tid in current:
        return {"should_insert": False, "new_ids": current}
    pos = len(current) if position is None else max(0, min(int(position), len(current)))
    new_ids = current[:pos] + [tid] + current[pos:]
    return {"should_insert": True, "new_ids": new_ids}


def remove_one_occurrence(
    track_ids: List[str],
    target_id: str,
    position: Optional[int] = None,
) -> Tuple[List[str], bool]:
    """Remove a SINGLE occurrence of ``target_id`` from a flat id list.

    If ``position`` is given and the id there matches, that exact entry is
    removed (so the user removes the row they clicked); otherwise the first
    matching id is removed. Returns ``(new_ids, removed)``. ``removed`` is
    False when the id isn't present (caller should 404)."""
    target = str(target_id)
    ids = [str(t) for t in track_ids]
    if position is not None and 0 <= position < len(ids) and ids[position] == target:
        return ids[:position] + ids[position + 1:], True
    for idx, tid in enumerate(ids):
        if tid == target:
            return ids[:idx] + ids[idx + 1:], True
    return ids, False


def plan_playlist_reconcile(
    current_ids: List[str],
    desired_ids: List[str],
) -> dict:
    """Plan an in-place reconcile of a server playlist toward a desired tracklist.

    Used by ``sync_mode='reconcile'`` (#792): instead of deleting + recreating
    the playlist (which destroys its custom image, description, and identity),
    the caller keeps the existing playlist object and applies only the delta —
    adding the tracks that are missing and removing the ones no longer in the
    source. Pure, no I/O.

    Returns ``{'add': [...], 'remove': [...]}`` (both lists of string ids):
      - ``add``    — desired ids not currently present, in desired order.
      - ``remove`` — current ids no longer desired (each occurrence kept once;
                     duplicates of a still-desired id are left for the caller's
                     dedupe to handle, never mass-removed).

    Order-preserving and duplicate-safe: a desired id already present is not
    re-added; a current id that's still desired is not removed even if it
    appears more than once.
    """
    desired = [str(t) for t in desired_ids]
    current = [str(t) for t in current_ids]
    current_set = set(current)
    desired_set = set(desired)
    add = [d for d in desired if d not in current_set]
    # Preserve order of removal as it appears in the current list; one entry per
    # id (the caller maps ids back to concrete playlist entries to delete).
    seen_remove = set()
    remove = []
    for c in current:
        if c not in desired_set and c not in seen_remove:
            seen_remove.add(c)
            remove.append(c)
    return {"add": add, "remove": remove}


def plan_playlist_append(
    current_ids: List[str],
    desired_ids: List[str],
) -> List[str]:
    """Plan an append: which desired ids are NOT already in the playlist.

    Used by ``sync_mode='append'`` (#823 round 2): the Jellyfin/Emby and
    Navidrome appends deduped with ``{t.id for t in existing}`` — but their
    track wrappers only define ``ratingKey``, never ``id``, so the existing-ids
    set was ALWAYS empty and every sync re-appended the full matched list
    (every track N times, "skipped 0 already present"). Pure planner so the
    dedupe logic is testable; the caller fetches current ids however its
    server API works and applies the returned adds.

    Order-preserving and duplicate-safe: desired order is kept, ids already
    present are dropped, and duplicates WITHIN desired are emitted once.
    """
    current_set = {str(t) for t in current_ids}
    out: List[str] = []
    seen = set()
    for d in desired_ids:
        tid = str(d)
        if tid and tid not in current_set and tid not in seen:
            seen.add(tid)
            out.append(tid)
    return out


def _artist_keys(value) -> List[str]:
    from core.text.normalize import normalize_key
    names = value if isinstance(value, (list, tuple)) else [value]
    return [k for k in (normalize_key(str(n or '')) for n in names) if k]


def _shares_artist(source_keys, entry_keys) -> bool:
    # substring both ways: "El Puffin; Brendan Mills" holds "El Puffin".
    # a loose overlap only keeps more, never drops more
    entry_joined = ''.join(entry_keys)
    source_joined = ''.join(source_keys)
    return (any(s in entry_joined for s in source_keys)
            or any(e in source_joined for e in entry_keys))


def plan_append_superseded(current_entries, source_hints, desired_ids) -> List[str]:
    """Which entries an append should drop because they were a wrong match
    that the right track has since replaced (#1801).

    append never removes, so a track an older broken sync put on the
    playlist stays there forever, next to the right one. kevin2xk's
    "Seville" by El Puffin sat in the playlist for a Sami Kaur "Seville"
    through #1715, #1721 and #1754.

    an entry goes only when all of these hold:
    - it is not something this sync wants on the playlist
    - its title is the same as a source track's title
    - that source track is matched to a different id that is on the playlist
    - none of its artists line up with that source track's artists

    anything else is left alone, so a track the user added by hand stays.
    an entry with no artist to compare stays too.

    ``current_entries``: ``(id, title, artist)`` per playlist entry, artist a
    string or a list of names. ``source_hints``: ``(title, artists, matched_id)``
    per matched source track. Returns ids, each once, in playlist order.
    """
    from core.text.normalize import normalize_key
    desired = {str(d) for d in desired_ids if str(d)}
    by_title: dict = {}
    for title, artists, matched_id in source_hints or ():
        tkey = normalize_key(str(title or ''))
        mid = str(matched_id or '')
        if not tkey or mid not in desired:
            continue
        by_title.setdefault(tkey, []).append((_artist_keys(artists or []), mid))

    out: List[str] = []
    for entry_id, title, artist in current_entries or ():
        eid = str(entry_id or '')
        if not eid or eid in desired or eid in out:
            continue
        hits = by_title.get(normalize_key(str(title or '')))
        if not hits:
            continue
        entry_keys = _artist_keys(artist)
        if not entry_keys:
            continue
        if any(source_keys and mid != eid and not _shares_artist(source_keys, entry_keys)
               for source_keys, mid in hits):
            out.append(eid)
    return out


def plan_align_rewrite(current_ids, matched_ids, keep_extras: bool = False):
    """Plan the ordered server-track id list to rewrite a playlist as, to align its
    ORDER to the source. Pure — no I/O, no metadata. Used only by the "Align
    playlists" path (never the normal sync); it reshuffles tracks already on the
    server by id and never adds one.

    ``matched_ids``  — server ids of the source-matched tracks, IN SOURCE ORDER
                       (the desired sequence). Every one MUST already be in the
                       playlist — align never injects a track that isn't there.
    ``current_ids``  — the playlist's current server ids, in current server order.
    ``keep_extras``  — True: server tracks not in ``matched_ids`` (extras) are
                       appended after the aligned block, in their current order.
                       False: extras are dropped (server mirrors the source).

    Returns the ordered id list, or ``None`` if any matched id isn't currently in
    the playlist (stale editor data — the caller should reject and have the user
    reload rather than write a list referencing a vanished track).
    """
    current = [str(c) for c in current_ids]
    current_set = set(current)
    matched = [str(m) for m in matched_ids]
    if any(m not in current_set for m in matched):
        return None
    # an id goes in at most as many times as the playlist holds it. two
    # source rows can share one server track (pass 0, #1852), so matched_ids
    # can name it twice, and writing both would add a copy the playlist
    # never had. a song the playlist really holds twice keeps both.
    room = Counter(current)
    ordered = []
    for m in matched:
        if room[m] > 0:
            room[m] -= 1
            ordered.append(m)
    if keep_extras:
        # whatever the aligned block didn't use, in current order
        placed = Counter(ordered)
        for c in current:
            if placed[c] > 0:
                placed[c] -= 1
            else:
                ordered.append(c)
    return ordered


def plan_align_keep_extras_in_place(current_ids, matched_ids):
    """like ``plan_align_rewrite(keep_extras=True)``, but a server track not in
    ``matched_ids`` (one someone added on the server) stays right after the
    track it followed there, instead of going to the end (#2506, a curated
    mirror). extras before any matched track stay first. None when a matched
    id isn't on the playlist, like plan_align_rewrite."""
    aligned = plan_align_rewrite(current_ids, matched_ids, keep_extras=False)
    if aligned is None:
        return None
    current = [str(c) for c in current_ids]
    used = Counter(aligned)
    leading: list = []
    after: dict = {}          # (matched id, its occurrence) -> extras behind it
    seen: Counter = Counter()
    anchor = None
    for c in current:
        if used[c] > 0:
            used[c] -= 1
            seen[c] += 1
            anchor = (c, seen[c])
            continue
        if anchor is None:
            leading.append(c)
        else:
            after.setdefault(anchor, []).append(c)
    out = list(leading)
    seen = Counter()
    for m in aligned:
        seen[m] += 1
        out.append(m)
        out.extend(after.get((m, seen[m]), []))
    return out


VALID_SYNC_MODES = ("replace", "append", "reconcile")


def normalize_sync_mode(requested, configured, default: str = "reconcile") -> str:
    """Resolve the effective playlist sync mode.

    An explicit per-request value wins; otherwise the configured default
    (Settings > Playlist sync mode); anything unrecognized falls back to
    ``default``. Keeping ``reconcile`` in ``VALID_SYNC_MODES`` is load-bearing —
    a validation list that omits it silently downgrades reconcile to replace,
    which is exactly the #792 regression this helper exists to prevent.

    #1289: default is reconcile (safer — preserves server edits) rather than
    replace (wipes them). Existing saved settings are untouched.
    """
    mode = (requested or "") or (configured or "") or default
    return mode if mode in VALID_SYNC_MODES else default


def resolve_sync_mode(own, configured, default: str = "reconcile") -> str:
    """The mode a sync runs in, given a playlist's or pipeline's OWN mode (#1704).

    Unlike a per-request value, a stored own mode that isn't a real one (a stale
    or hand-edited row) falls back to the global setting, not the hardcoded
    default: null or junk both mean "use global".
    """
    return normalize_sync_mode(own if own in VALID_SYNC_MODES else None, configured, default)


__all__ = [
    "plan_playlist_add",
    "remove_one_occurrence",
    "plan_playlist_reconcile",
    "plan_playlist_append",
    "plan_align_rewrite",
    "plan_align_keep_extras_in_place",
    "normalize_sync_mode",
    "resolve_sync_mode",
    "VALID_SYNC_MODES",
]


def playlist_backup_enabled(config) -> bool:
    """should a replace sync copy the server playlist to "<name> Backup" first.

    off unless someone turned it on (#1406). it clutters the server with
    backup playlists, and soulsync already keeps its own copy of the source.
    one place so plex / jellyfin / navidrome can't disagree on the default.
    """
    return bool(config.get('playlist_sync.create_backup', False))
