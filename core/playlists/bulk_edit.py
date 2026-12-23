"""several songs of a playlist at once: take them out, move them to the top or
the end, copy or move them to another playlist.

one edit is one transaction over both playlists, the one the songs go to
first, so a failure leaves both exactly as they were. nothing is rewritten:
rows keep their ids, so an identify that is running still lands on them, and
a playlist of thousands moves only its positions.

a page can be behind (someone else edited, another tab). each picked song
says where it was and which song it was (``key``, the row's source_track_id):
it's found again if it moved, and left alone when it's gone, never swapped
for whatever sits in its place now. every song gets an answer of its own.

undo is one step. it holds which row was where and only the songs that went,
in memory, for half an hour. it's refused once either playlist has changed.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from collections import OrderedDict, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.playlists import collab
from core.playlists import user_playlists as UP
from utils.logging_config import get_logger

logger = get_logger("playlists.bulk_edit")

ACTIONS = ('remove', 'top', 'bottom', 'copy', 'move')
MAX_SONGS = 20000

# what became of each song
REMOVED, MOVED, COPIED = 'removed', 'moved', 'copied'
ALREADY_THERE = 'already_there'     # the other playlist has it, so it stayed where it was
GONE = 'gone'                       # not in this playlist any more
HIDDEN = 'hidden'                   # explicit, and this profile hides those

UNDO_FOR_S = 30 * 60
_ASIDE = 10_000_000     # further than any playlist is long
UNDO_KEEP = 40
UNDO_ROWS = 30_000      # songs held for all of them together: each keeps its match data

_undo: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_undo_lock = threading.Lock()

_LIGHT = ("id", "track_name", "artist_name", "album_name", "source_track_id", "added_at", "origin")


class Changed(UP.UserPlaylistError):
    """the playlist isn't how the edit left it, so it can't be put back."""


def _rows(conn, playlist_id: int) -> List[Dict[str, Any]]:
    """the rows in order, without the match data: that can be megabytes."""
    return [dict(r) for r in conn.execute(
        f"SELECT {', '.join(_LIGHT)} FROM mirrored_playlist_tracks WHERE playlist_id = ? ORDER BY position",
        (int(playlist_id),))]


def _full(conn, ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    ids = list(ids)
    out: Dict[int, Dict[str, Any]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in conn.execute(
                f"SELECT * FROM mirrored_playlist_tracks WHERE id IN ({','.join('?' * len(chunk))})", chunk):
            out[int(r['id'])] = dict(r)
    return out


def _state(rows: Iterable[Dict[str, Any]]) -> str:
    """what the playlist holds, in order. identify filling in a match isn't a change."""
    h = hashlib.sha1()
    for r in rows:
        h.update(json.dumps([r.get(k) for k in _LIGHT if k != 'id'], default=str).encode())
    return h.hexdigest()


def _find(rows: List[Dict[str, Any]], songs: Iterable[Any]) -> Tuple[List[Dict[str, Any]], List[Optional[int]]]:
    """(the picks, where each one is now). None: not in the list any more."""
    picks: List[Dict[str, Any]] = []
    seen = set()
    for raw in songs or []:
        if not isinstance(raw, dict):
            continue
        try:
            position = int(raw.get('position') or 0)
        except (TypeError, ValueError):
            position = 0
        key = str(raw.get('key') or '').strip()
        if (position, key) not in seen:
            seen.add((position, key))
            picks.append({'position': position, 'key': key})
    at: List[Optional[int]] = [None] * len(picks)
    taken = set()
    by_key = defaultdict(list)
    for i, r in enumerate(rows):
        if r['source_track_id']:
            by_key[str(r['source_track_id'])].append(i)
    # the ones still where they were first, so a song that moved can't take
    # the place of its own second copy
    for n, p in enumerate(picks):
        i = p['position'] - 1
        if p['key'] and 0 <= i < len(rows) and str(rows[i]['source_track_id'] or '') == p['key']:
            at[n] = i
            taken.add(i)
    for n, p in enumerate(picks):
        if at[n] is None and p['key']:
            left = [i for i in by_key.get(p['key'], ()) if i not in taken]
            if left:
                at[n] = min(left, key=lambda i: abs(i - (p['position'] - 1)))
                taken.add(at[n])
    return picks, at


def _write_order(conn, playlist_id: int, ids: List[int]) -> None:
    """these rows, in this order, 1 to n. (playlist, position) is unique, so
    everything steps aside first."""
    conn.execute("UPDATE mirrored_playlist_tracks SET position = position + ? WHERE playlist_id = ?",
                 (_ASIDE, int(playlist_id)))
    conn.executemany("UPDATE mirrored_playlist_tracks SET position = ? WHERE id = ?",
                     [(n, i) for n, i in enumerate(ids, start=1)])
    conn.execute("UPDATE mirrored_playlists SET track_count = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                 (len(ids), int(playlist_id)))


def _drop(conn, ids: List[int]) -> None:
    conn.executemany("DELETE FROM mirrored_playlist_tracks WHERE id = ?", [(i,) for i in ids])


_COPIED_COLUMNS = ("track_name", "artist_name", "album_name", "duration_ms", "image_url", "source_track_id",
                   "extra_data", "added_at", "added_by_profile_id", "origin")


def _insert(conn, playlist_id: int, row: Dict[str, Any], row_id: Optional[int] = None) -> int:
    """a new row, out of the way below zero until the order is written."""
    lowest = conn.execute("SELECT MIN(position) FROM mirrored_playlist_tracks WHERE playlist_id = ?",
                          (int(playlist_id),)).fetchone()[0]
    names = ("playlist_id", "position", *_COPIED_COLUMNS, *(("id",) if row_id else ()))
    values = [int(playlist_id), min(0, int(lowest or 0)) - 1, *(row.get(c) for c in _COPIED_COLUMNS)]
    if row_id:
        values.append(int(row_id))
    cur = conn.execute(f"INSERT INTO mirrored_playlist_tracks ({', '.join(names)}) "
                       f"VALUES ({', '.join('?' * len(names))})", values)
    return int(cur.lastrowid)


def _elsewhere(extra: Any) -> Any:
    """a song's match data, for a copy in another playlist: where it stands on
    the first one's server copy isn't true of the second."""
    from core.playlists.track_status import parse_extra
    data = parse_extra(extra)
    kept = {k: v for k, v in data.items() if not k.startswith('server_placement')}
    return extra if len(kept) == len(data) else (json.dumps(kept) if kept else None)


def _hidden_list(conn, playlist_id: int) -> List[str]:
    row = conn.execute("SELECT curated_hidden FROM mirrored_playlists WHERE id = ?", (int(playlist_id),)).fetchone()
    try:
        hidden = json.loads((row[0] if row else None) or '[]')
    except (TypeError, ValueError):
        return []
    return [str(h) for h in hidden] if isinstance(hidden, list) else []


def _save_hidden(conn, playlist_id: int, hidden: List[str]) -> None:
    conn.execute("UPDATE mirrored_playlists SET curated_hidden = ? WHERE id = ?",
                 (json.dumps(hidden[-5000:]), int(playlist_id)))


def edit(db: Any, playlist: Dict[str, Any], action: str, songs: Iterable[Any], *,
         dest: Optional[Dict[str, Any]] = None, allow_duplicates: bool = False,
         actor: Optional[int] = None, hide_explicit: bool = False) -> Dict[str, Any]:
    """do it, and say what became of each song. the caller has checked that
    ``actor`` may edit ``playlist`` (read it, for a copy) and ``dest``.
    ``hide_explicit``: a member who hides explicit songs can't carry off the
    ones they aren't shown."""
    if action not in ACTIONS:
        raise UP.UserPlaylistError('Unknown action')
    going = action in ('copy', 'move')
    if going and not dest:
        raise UP.UserPlaylistError('Pick a playlist')
    if going and int(dest['id']) == int(playlist['id']):
        raise UP.UserPlaylistError("That's the playlist they're in")
    songs = list(songs or [])
    if not songs:
        raise UP.UserPlaylistError('No songs picked')
    if len(songs) > MAX_SONGS:
        raise UP.UserPlaylistError(f'At most {MAX_SONGS:,} songs at a time')
    pid = int(playlist['id'])
    undo: List[Dict[str, Any]] = []
    with UP._edit_lock, db._get_connection() as conn:
        # the write lock first: nothing may change between reading and writing
        conn.execute("BEGIN IMMEDIATE")
        try:
            rows = _rows(conn, pid)
            picks, at = _find(rows, songs)
            outcome: List[str] = [GONE] * len(picks)
            # in the playlist's own order, whatever order the page showed
            order = sorted((n for n in range(len(picks)) if at[n] is not None), key=lambda n: at[n])
            dest_count = None
            if going:
                order, dest_count = _carry(db, conn, dest, rows, at, order, outcome, undo, copying=action == 'copy',
                                           allow_duplicates=allow_duplicates, actor=actor,
                                           hide_explicit=hide_explicit)
            chosen = {at[n] for n in order}
            if action in ('remove', 'move') and chosen:
                _take_out(conn, playlist, rows, chosen, undo)
                for n in order:
                    outcome[n] = REMOVED if action == 'remove' else MOVED
                count = len(rows) - len(chosen)
            elif action in ('top', 'bottom') and chosen:
                picked = [i for i in range(len(rows)) if i in chosen]
                rest = [i for i in range(len(rows)) if i not in chosen]
                new = picked + rest if action == 'top' else rest + picked
                if new != sorted(new):
                    _write_order(conn, pid, [rows[i]['id'] for i in new])
                    where = {i: n for n, i in enumerate(new)}
                    undo.append({'id': pid, 'name': _name(playlist), 'state': _state([rows[i] for i in new]),
                                 'before': [where[i] for i in range(len(rows))], 'log': 'reordered'})
                for n in order:
                    outcome[n] = MOVED
                count = len(rows)
            else:
                count = len(rows)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    done = len(order)
    if done and actor is not None:
        if going:
            UP._log(db, dest, int(actor), 'added', done)
        if action in ('remove', 'move'):
            UP._log(db, playlist, int(actor), 'removed', done)
        elif action in ('top', 'bottom') and undo:
            UP._log(db, playlist, int(actor), 'reordered')
    out: Dict[str, Any] = {
        'songs': [{'position': p['position'], 'outcome': o} for p, o in zip(picks, outcome, strict=True)],
        'counts': {k: outcome.count(k) for k in dict.fromkeys(outcome)},
        'track_count': count,
        'undo': _remember(actor, undo) if undo else None,
    }
    if going:
        out['to'] = {'id': int(dest['id']), 'name': _name(dest), 'track_count': dest_count}
    return out


def _name(playlist: Dict[str, Any]) -> str:
    from core.playlists.naming import effective_mirrored_name
    return effective_mirrored_name(playlist) or 'The playlist'


def _carry(db, conn, dest, rows, at, order, outcome, undo, *, copying, allow_duplicates, actor, hide_explicit):
    """the songs into the other playlist: (the picks that went, its new count)."""
    there = _rows(conn, dest['id'])
    have = {UP.track_key(r) for r in there}
    full = _full(conn, [rows[at[n]]['id'] for n in order])
    if hide_explicit and order:
        shown = [dict(full[rows[at[n]]['id']]) for n in order]
        collab.mask_explicit(db, shown)
        for n, row in zip(list(order), shown, strict=True):
            if row.get('hidden'):
                outcome[n] = HIDDEN
                order.remove(n)
    went, new_ids, added = [], [], []
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    for n in order:
        row = full[rows[at[n]]['id']]
        key = UP.track_key(row)
        if key in have and not allow_duplicates:
            outcome[n] = ALREADY_THERE
            continue
        have.add(key)
        new = dict(row, extra_data=_elsewhere(row.get('extra_data')), added_at=now, added_by_profile_id=actor,
                   # put in by hand: a curated mirror's refresh leaves it (#2506)
                   origin='manual' if UP.is_curated_mirror(dest) else None)
        new_ids.append(_insert(conn, dest['id'], new))
        added.append(new)
        outcome[n] = COPIED if copying else MOVED
        went.append(n)
    if went:
        # Liked Songs is newest first
        top = UP.is_liked_playlist(dest)
        ids = [r['id'] for r in there]
        _write_order(conn, dest['id'], new_ids + ids if top else ids + new_ids)
        shift = len(new_ids) if top else 0
        undo.append({'id': int(dest['id']), 'name': _name(dest),
                     'state': _state(added + there if top else there + added),
                     'before': [i + shift for i in range(len(there))], 'log': 'removed', 'count': len(went)})
    return went, len(there) + len(went)


def _take_out(conn, playlist, rows, chosen, undo) -> None:
    gone = [rows[i]['id'] for i in range(len(rows)) if i in chosen]
    kept = [i for i in range(len(rows)) if i not in chosen]
    saved = _full(conn, gone)
    entry = {'id': int(playlist['id']), 'name': _name(playlist), 'log': 'added', 'count': len(gone)}
    if UP.is_curated_mirror(playlist):
        # a source song you took out stays out, refresh after refresh (#2506)
        hidden = _hidden_list(conn, playlist['id'])
        new = [s for s in dict.fromkeys(str(r['source_track_id'] or '') for r in saved.values()
                                        if (r.get('origin') or 'source') != 'manual') if s and s not in hidden]
        if new:
            _save_hidden(conn, playlist['id'], hidden + new)
            entry['unhide'] = new
    _drop(conn, gone)
    _write_order(conn, playlist['id'], [rows[i]['id'] for i in kept])
    where = {i: n for n, i in enumerate(kept)}
    entry['state'] = _state([rows[i] for i in kept])
    entry['before'] = [where[i] if i in where else saved[rows[i]['id']] for i in range(len(rows))]
    undo.append(entry)


# ── undo ─────────────────────────────────────────────────────────────────


def _remember(actor: Optional[int], playlists: List[Dict[str, Any]]) -> str:
    token = secrets.token_urlsafe(16)
    with _undo_lock:
        _undo[token] = {'actor': actor, 'at': time.monotonic(), 'playlists': playlists,
                        'rows': sum(1 for p in playlists for b in p['before'] if isinstance(b, dict))}
        while len(_undo) > UNDO_KEEP or (len(_undo) > 1 and sum(e['rows'] for e in _undo.values()) > UNDO_ROWS):
            _undo.popitem(last=False)
    return token


def undo(db: Any, token: Any, actor: Optional[int]) -> List[int]:
    """put the last edit back, both playlists or neither. the ids it touched."""
    with _undo_lock:
        entry = _undo.get(str(token or ''))
        if entry and (entry['actor'] != actor or time.monotonic() - entry['at'] > UNDO_FOR_S):
            entry = None
    if not entry:
        raise Changed("That can't be undone any more")
    with UP._edit_lock, db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            now = {}
            for p in entry['playlists']:
                playlist = db.get_mirrored_playlist(p['id'])
                # still theirs to change: the owner can have taken them off it
                if not playlist or not collab.allows(collab.role_of(db, playlist, actor), 'edit'):
                    raise Changed(f"{p['name']} isn't yours to change any more")
                now[p['id']] = _rows(conn, p['id'])
                if _state(now[p['id']]) != p['state']:
                    raise Changed(f"{p['name']} changed since, so this can't be undone")
            for p in entry['playlists']:
                rows = now[p['id']]
                stays = {i for i in p['before'] if isinstance(i, int)}
                _drop(conn, [r['id'] for i, r in enumerate(rows) if i not in stays])
                _write_order(conn, p['id'], [
                    rows[b]['id'] if isinstance(b, int) else _insert(conn, p['id'], b, b['id'])
                    for b in p['before']])
                if p.get('unhide'):
                    back = set(p['unhide'])
                    _save_hidden(conn, p['id'], [h for h in _hidden_list(conn, p['id']) if h not in back])
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    with _undo_lock:
        _undo.pop(str(token), None)
    if actor is not None:
        for p in entry['playlists']:
            UP._log(db, db.get_mirrored_playlist(p['id']) or {}, int(actor), p['log'], p.get('count') or 1)
    return [p['id'] for p in entry['playlists']]


__all__ = ['ACTIONS', 'Changed', 'edit', 'undo']
