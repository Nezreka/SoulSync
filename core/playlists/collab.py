"""shared playlists: one of your playlists, opened up to other profiles here.

the owner is still the playlist row's profile_id. everyone else is a row in
playlist_members with a role:

  owner   everything: tracks, name, cover, settings, sync, members, delete
  editor  add, remove and reorder songs
  viewer  play it, nothing else

only a user playlist can be shared. a mirror's songs belong to its source and
get rewritten on the next refresh, so letting someone edit one would be a lie,
and Liked Songs is one person's hearts. request lists are a download tool.

every edit says who made it: each track row keeps who added it
(mirrored_playlist_tracks.added_by_profile_id) and playlist_activity keeps a
short log ("Sam added 3 songs"). a burst of adds by one person is one line.

when the owner's profile is deleted the playlist goes to the editor who joined
first. with no editor it goes with the owner, like any of their playlists.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("playlists.collab")

OWNER = 'owner'
EDITOR = 'editor'
VIEWER = 'viewer'
MEMBER_ROLES = (EDITOR, VIEWER)

# what each role may do. 'read' is open and play, 'edit' is the songs,
# 'own' is everything else about the playlist
_ALLOWED = {
    OWNER: {'read', 'edit', 'own'},
    EDITOR: {'read', 'edit'},
    VIEWER: {'read'},
}

MAX_MEMBERS = 50
ACTIVITY_KEEP = 50
# adds (or removes) by one person this close together are one line
ACTIVITY_MERGE_MINUTES = 30


class CollabError(ValueError):
    """a refused request: the message is safe to show."""


class NotAllowed(CollabError):
    """a member asking for something their role doesn't give them."""


def ensure_schema(cursor) -> None:
    """the member and activity tables, the added-by column and the plays
    switch. safe to run on every boot, an existing install just gains them."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS playlist_members (
            playlist_id INTEGER NOT NULL,
            profile_id INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('editor', 'viewer')),
            invited_by INTEGER,
            joined_at TEXT NOT NULL,
            PRIMARY KEY (playlist_id, profile_id),
            FOREIGN KEY (playlist_id) REFERENCES mirrored_playlists(id) ON DELETE CASCADE
        )
    """)
    # "what's shared with me" reads by profile; the primary key covers by playlist
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_playlist_members_profile "
                   "ON playlist_members (profile_id, playlist_id)")
    # actor_profile_id, not profile_id: the profile delete sweep takes every
    # table with a profile_id column, and the playlist's history should keep
    # "Sam added 3 songs" after Sam's profile goes. the name rides along.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS playlist_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            playlist_id INTEGER NOT NULL,
            actor_profile_id INTEGER,
            actor_name TEXT,
            action TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 1,
            subject_profile_id INTEGER,
            subject_name TEXT,
            detail TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (playlist_id) REFERENCES mirrored_playlists(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_playlist_activity_playlist "
                   "ON playlist_activity (playlist_id, id)")
    for table, col, decl in (
        ('mirrored_playlist_tracks', 'added_by_profile_id', 'INTEGER DEFAULT NULL'),
        # "don't count plays from this playlist": plays started from it stay
        # out of history, stats, taste and scrobbles
        ('mirrored_playlists', 'private_plays', 'INTEGER NOT NULL DEFAULT 0'),
    ):
        cols = {r[1] for r in cursor.execute(f"PRAGMA table_info({table})").fetchall()}
        if cols and col not in cols:
            try:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                logger.info("Added %s column to %s", col, table)
            except sqlite3.OperationalError:
                pass  # a parallel boot got there first


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _stamp(dt: Optional[datetime] = None) -> str:
    return (dt or _now()).strftime('%Y-%m-%d %H:%M:%S')


def _pid(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def owner_of(playlist: Optional[Dict[str, Any]]) -> int:
    return _pid((playlist or {}).get('profile_id')) or 1


def share_refusal(playlist: Optional[Dict[str, Any]]) -> Optional[str]:
    """why this playlist can't have members, or None."""
    from core.playlists.user_playlists import is_liked_playlist, is_user_playlist
    if not playlist:
        return 'Playlist not found'
    if playlist.get('is_request_list'):
        return "Request lists can't be shared"
    if not is_user_playlist(playlist):
        return "A mirrored playlist follows its source, so it can't be shared. Copy it to My Playlists first"
    if is_liked_playlist(playlist):
        return "Liked Songs is yours alone"
    return None


def shareable(playlist: Optional[Dict[str, Any]]) -> bool:
    return share_refusal(playlist) is None


def allows(role: Optional[str], need: str) -> bool:
    return bool(role) and need in _ALLOWED.get(role, ())


def _member_role(conn, playlist_id: int, profile_id: int) -> Optional[str]:
    row = conn.execute(
        "SELECT role FROM playlist_members WHERE playlist_id = ? AND profile_id = ?",
        (int(playlist_id), int(profile_id))).fetchone()
    return row[0] if row else None


def role_of(db: Any, playlist: Optional[Dict[str, Any]], profile_id: Any) -> Optional[str]:
    """owner, editor, viewer, or None (not theirs)."""
    if not playlist:
        return None
    pid = _pid(profile_id) or 1
    if owner_of(playlist) == pid:
        return OWNER
    if not shareable(playlist):
        return None
    try:
        with db._get_connection() as conn:
            return _member_role(conn, playlist['id'], pid)
    except sqlite3.Error as e:
        logger.debug("reading playlist %s membership failed: %s", playlist.get('id'), e)
        return None


def _profiles(conn, ids: Iterable[Any]) -> Dict[int, Dict[str, Any]]:
    """the faces: name, colour and picture of each profile still here."""
    wanted = sorted({p for p in (_pid(i) for i in ids) if p is not None})
    if not wanted:
        return {}
    cols = {r[1] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()}
    url = "avatar_url" if "avatar_url" in cols else "NULL"
    out = {}
    marks = ",".join("?" * len(wanted))
    for r in conn.execute(f"SELECT id, name, avatar_color, {url} FROM profiles WHERE id IN ({marks})",
                          wanted).fetchall():
        out[int(r[0])] = {'id': int(r[0]), 'name': r[1], 'avatar_color': r[2] or None,
                          'avatar_url': r[3] or None}
    return out


def face(conn, profile_id: Any) -> Optional[Dict[str, Any]]:
    pid = _pid(profile_id)
    return _profiles(conn, [pid]).get(pid) if pid is not None else None


def members(db: Any, playlist: Dict[str, Any]) -> Dict[str, Any]:
    """the owner and everyone else, editors first, each by when they joined."""
    owner = owner_of(playlist)
    with db._get_connection() as conn:
        rows = conn.execute(
            "SELECT profile_id, role, joined_at FROM playlist_members WHERE playlist_id = ? "
            "ORDER BY CASE role WHEN 'editor' THEN 0 ELSE 1 END, joined_at, rowid",
            (int(playlist['id']),)).fetchall()
        faces = _profiles(conn, [owner, *(r[0] for r in rows)])
    out = []
    for r in rows:
        f = faces.get(int(r[0]))
        if not f:
            continue  # a profile that went without the sweep catching it
        out.append({**f, 'role': r[1], 'joined_at': r[2]})
    return {'owner': faces.get(owner) or {'id': owner, 'name': None, 'avatar_color': None,
                                          'avatar_url': None},
            'members': out}


def member_count(db: Any, playlist_id: int) -> int:
    with db._get_connection() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM playlist_members WHERE playlist_id = ?",
                                (int(playlist_id),)).fetchone()[0])


def _may_join(db: Any, profile_id: int) -> Optional[str]:
    """why this profile can't be added to a playlist, or None."""
    try:
        from core.guest import is_guest
        if is_guest(profile_id, db):
            return "The Guest profile can't join a playlist"
    except Exception as e:  # noqa: BLE001 - an install without a guest
        logger.debug("guest check failed: %s", e)
    try:
        from core import permissions as P
        from core.permission_store import context_for
        if not hasattr(db, 'get_permission_inputs'):
            return None
        ctx = context_for(db, profile_id)
        if ctx.get('is_admin') or P.can(ctx, 'music.access'):
            return None
    except Exception as e:  # noqa: BLE001 - can't read their rights, don't add them
        logger.debug("permission check for profile %s failed: %s", profile_id, e)
    return "That profile doesn't have music"


def candidates(db: Any, playlist: Dict[str, Any]) -> List[Dict[str, Any]]:
    """who the owner could add: every other profile with music that isn't in yet."""
    owner = owner_of(playlist)
    with db._get_connection() as conn:
        taken = {int(r[0]) for r in conn.execute(
            "SELECT profile_id FROM playlist_members WHERE playlist_id = ?",
            (int(playlist['id']),)).fetchall()}
        ids = [int(r[0]) for r in conn.execute("SELECT id FROM profiles ORDER BY id").fetchall()]
        faces = _profiles(conn, ids)
    out = []
    for pid in ids:
        if pid == owner or pid in taken or pid not in faces:
            continue
        if _may_join(db, pid) is None:
            out.append(faces[pid])
    return out


def _require_owner(db: Any, playlist: Dict[str, Any], actor: Any) -> int:
    pid = _pid(actor) or 1
    if role_of(db, playlist, pid) != OWNER:
        raise NotAllowed('Only the owner can change who has this playlist')
    return pid


def _clean_role(role: Any) -> str:
    role = str(role or '').strip().lower()
    if role not in MEMBER_ROLES:
        raise CollabError('Pick editor or viewer')
    return role


def add_member(db: Any, playlist: Dict[str, Any], actor: Any, profile_id: Any,
               role: Any = EDITOR) -> Dict[str, Any]:
    """the owner adds a profile. a profile already in gets the new role."""
    refusal = share_refusal(playlist)
    if refusal:
        raise CollabError(refusal)
    actor = _require_owner(db, playlist, actor)
    role = _clean_role(role)
    target = _pid(profile_id)
    if target is None:
        raise CollabError('Pick a profile')
    if target == owner_of(playlist):
        raise CollabError("You already own this playlist")
    if not db.get_profile(target):
        raise CollabError('No such profile')
    why = _may_join(db, target)
    if why:
        raise CollabError(why)
    with db._get_connection() as conn:
        before = _member_role(conn, playlist['id'], target)
        if before is None and member_count(db, playlist['id']) >= MAX_MEMBERS:
            raise CollabError(f'A playlist can have {MAX_MEMBERS} people at most')
        if before is None:
            conn.execute(
                "INSERT INTO playlist_members (playlist_id, profile_id, role, invited_by, joined_at) "
                "VALUES (?, ?, ?, ?, ?)", (int(playlist['id']), target, role, actor, _stamp()))
        elif before != role:
            conn.execute("UPDATE playlist_members SET role = ? WHERE playlist_id = ? AND profile_id = ?",
                         (role, int(playlist['id']), target))
        conn.commit()
    if before is None:
        log(db, playlist, actor, 'added_member', subject=target, detail=role)
    elif before != role:
        log(db, playlist, actor, 'changed_role', subject=target, detail=role)
    logger.info("playlist %s: profile %s is now %s (by %s)", playlist['id'], target, role, actor)
    return {'profile_id': target, 'role': role, 'added': before is None}


def set_role(db: Any, playlist: Dict[str, Any], actor: Any, profile_id: Any, role: Any) -> Dict[str, Any]:
    actor = _require_owner(db, playlist, actor)
    role = _clean_role(role)
    target = _pid(profile_id)
    with db._get_connection() as conn:
        cur = conn.execute("UPDATE playlist_members SET role = ? WHERE playlist_id = ? AND profile_id = ?",
                           (role, int(playlist['id']), target))
        conn.commit()
        changed = cur.rowcount > 0
    if not changed:
        raise CollabError("That profile isn't on this playlist")
    log(db, playlist, actor, 'changed_role', subject=target, detail=role)
    return {'profile_id': target, 'role': role}


def remove_member(db: Any, playlist: Dict[str, Any], actor: Any, profile_id: Any) -> bool:
    """the owner takes someone off, or a member leaves (removes themselves)."""
    actor_id = _pid(actor) or 1
    target = _pid(profile_id)
    if target is None:
        raise CollabError('Pick a profile')
    leaving = target == actor_id
    if leaving:
        if role_of(db, playlist, actor_id) == OWNER:
            raise CollabError("You own this playlist. Delete it instead, or give it to someone first")
    else:
        _require_owner(db, playlist, actor_id)
    with db._get_connection() as conn:
        cur = conn.execute("DELETE FROM playlist_members WHERE playlist_id = ? AND profile_id = ?",
                           (int(playlist['id']), target))
        conn.commit()
        gone = cur.rowcount > 0
    if gone:
        if leaving:
            log(db, playlist, actor_id, 'left')
        else:
            log(db, playlist, actor_id, 'removed_member', subject=target)
    return gone


def shared_with(db: Any, profile_id: Any, *, roles: Iterable[str] = MEMBER_ROLES) -> List[Tuple[Dict[str, Any], str]]:
    """the playlists other profiles shared with this one, with its role in each."""
    pid = _pid(profile_id) or 1
    wanted = [r for r in roles if r in MEMBER_ROLES]
    if not wanted:
        return []
    marks = ",".join("?" * len(wanted))
    with db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT m.playlist_id, m.role FROM playlist_members m "
            f"JOIN mirrored_playlists p ON p.id = m.playlist_id "
            f"WHERE m.profile_id = ? AND m.role IN ({marks}) AND p.profile_id != ?",
            [pid, *wanted, pid]).fetchall()
    out = []
    for r in rows:
        playlist = db.get_mirrored_playlist(int(r[0]))
        if playlist and shareable(playlist):
            out.append((playlist, r[1]))
    return out


def shared_flags(db: Any, playlist_ids: Iterable[Any]) -> Dict[int, int]:
    """how many members each of these playlists has (only the shared ones)."""
    ids = sorted({p for p in (_pid(i) for i in playlist_ids) if p is not None})
    if not ids:
        return {}
    out: Dict[int, int] = {}
    with db._get_connection() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            for r in conn.execute(
                    f"SELECT playlist_id, COUNT(*) FROM playlist_members WHERE playlist_id IN ({marks}) "
                    f"GROUP BY playlist_id", chunk).fetchall():
                out[int(r[0])] = int(r[1])
    return out


# ── activity ─────────────────────────────────────────────────────────────


def log(db: Any, playlist: Dict[str, Any], actor: Any, action: str, *, count: int = 1,
        subject: Any = None, detail: Optional[str] = None) -> None:
    """one line on the playlist's activity. best effort: a failed log never
    fails the edit it describes. Liked Songs keeps none, it's never shared."""
    if not shareable(playlist):
        return
    actor_id = _pid(actor)
    subject_id = _pid(subject)
    try:
        with db._get_connection() as conn:
            names = _profiles(conn, [actor_id, subject_id])
            actor_name = (names.get(actor_id) or {}).get('name')
            subject_name = (names.get(subject_id) or {}).get('name') if subject_id is not None else None
            now = _now()
            if action in ('added', 'removed', 'reordered'):
                last = conn.execute(
                    "SELECT id, actor_profile_id, action, created_at FROM playlist_activity "
                    "WHERE playlist_id = ? ORDER BY id DESC LIMIT 1", (int(playlist['id']),)).fetchone()
                if last and last[1] == actor_id and last[2] == action:
                    try:
                        then = datetime.strptime(str(last[3]), '%Y-%m-%d %H:%M:%S')
                    except ValueError:
                        then = None
                    if then and now - then <= timedelta(minutes=ACTIVITY_MERGE_MINUTES):
                        bump = 0 if action == 'reordered' else int(count)
                        conn.execute("UPDATE playlist_activity SET count = count + ?, created_at = ? "
                                     "WHERE id = ?", (bump, _stamp(now), int(last[0])))
                        conn.commit()
                        return
            conn.execute(
                "INSERT INTO playlist_activity (playlist_id, actor_profile_id, actor_name, action, count, "
                "subject_profile_id, subject_name, detail, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(playlist['id']), actor_id, actor_name, action, max(1, int(count)), subject_id,
                 subject_name, detail, _stamp(now)))
            # a short log, not a history: the newest ACTIVITY_KEEP stay
            conn.execute(
                "DELETE FROM playlist_activity WHERE playlist_id = ? AND id NOT IN "
                "(SELECT id FROM playlist_activity WHERE playlist_id = ? ORDER BY id DESC LIMIT ?)",
                (int(playlist['id']), int(playlist['id']), ACTIVITY_KEEP))
            conn.commit()
    except sqlite3.Error as e:
        logger.debug("playlist %s activity log failed: %s", playlist.get('id'), e)


def activity_text(entry: Dict[str, Any], viewer: Any = None) -> str:
    """the line people read: "Sam added 3 songs", "You left"."""
    me = _pid(viewer)
    who = 'You' if me is not None and entry.get('actor_id') == me else (entry.get('actor') or 'Someone')
    subject = entry.get('subject') or 'someone'
    if me is not None and entry.get('subject_id') == me:
        subject = 'you'
    n = int(entry.get('count') or 1)
    songs = f"{n} song{'' if n == 1 else 's'}"
    action = entry.get('action')
    if action == 'added':
        return f"{who} added {songs}"
    if action == 'removed':
        return f"{who} removed {songs}"
    if action == 'reordered':
        return f"{who} changed the order"
    if action == 'added_member':
        role = entry.get('detail') or EDITOR
        return f"{who} added {subject} as {'an editor' if role == EDITOR else 'a viewer'}"
    if action == 'changed_role':
        role = entry.get('detail') or EDITOR
        return f"{who} made {subject} {'an editor' if role == EDITOR else 'a viewer'}"
    if action == 'removed_member':
        return f"{who} took {subject} off the playlist"
    if action == 'left':
        return f"{who} left"
    if action == 'took_over':
        return f"{who} took over the playlist"
    return f"{who} changed the playlist"


def recent_activity(db: Any, playlist: Dict[str, Any], *, limit: int = 5,
                    viewer: Any = None) -> List[Dict[str, Any]]:
    """the newest few lines, each with who did it (their face when they're still here)."""
    limit = max(1, min(int(limit), ACTIVITY_KEEP))
    with db._get_connection() as conn:
        rows = conn.execute(
            "SELECT actor_profile_id, actor_name, action, count, subject_profile_id, subject_name, "
            "detail, created_at FROM playlist_activity WHERE playlist_id = ? ORDER BY id DESC LIMIT ?",
            (int(playlist['id']), limit)).fetchall()
        faces = _profiles(conn, [r[0] for r in rows] + [r[4] for r in rows])
    out = []
    for r in rows:
        actor = faces.get(_pid(r[0])) if r[0] is not None else None
        subject = faces.get(_pid(r[4])) if r[4] is not None else None
        entry = {
            'actor_id': _pid(r[0]),
            'actor': (actor or {}).get('name') or r[1],
            'actor_face': actor,
            'action': r[2],
            'count': int(r[3] or 1),
            'subject_id': _pid(r[4]),
            'subject': (subject or {}).get('name') or r[5],
            'detail': r[6],
            'at': r[7],
        }
        entry['text'] = activity_text(entry, viewer)
        out.append(entry)
    return out


# ── profile delete ───────────────────────────────────────────────────────


def hand_over_on_profile_delete(cursor, profile_id: Any) -> int:
    """the deleted owner's shared playlists go to the editor who joined first.
    runs inside delete_profile's transaction, before its sweep. how many moved."""
    pid = _pid(profile_id)
    if pid is None:
        return 0
    tables = {r[0] for r in cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
        "('playlist_members', 'mirrored_playlists')").fetchall()}
    if tables != {'playlist_members', 'mirrored_playlists'}:
        return 0
    moved = 0
    owned = cursor.execute(
        "SELECT p.id FROM mirrored_playlists p WHERE p.profile_id = ? AND EXISTS "
        "(SELECT 1 FROM playlist_members m WHERE m.playlist_id = p.id AND m.role = 'editor')",
        (pid,)).fetchall()
    for (playlist_id,) in owned:
        heir = cursor.execute(
            "SELECT profile_id FROM playlist_members WHERE playlist_id = ? AND role = 'editor' "
            "AND profile_id != ? ORDER BY joined_at, rowid LIMIT 1", (playlist_id, pid)).fetchone()
        if not heir:
            continue
        heir_id = int(heir[0])
        cursor.execute("UPDATE mirrored_playlists SET profile_id = ?, updated_at = CURRENT_TIMESTAMP "
                       "WHERE id = ?", (heir_id, playlist_id))
        cursor.execute("DELETE FROM playlist_members WHERE playlist_id = ? AND profile_id = ?",
                       (playlist_id, heir_id))
        name_row = cursor.execute("SELECT name FROM profiles WHERE id = ?", (heir_id,)).fetchone()
        cursor.execute(
            "INSERT INTO playlist_activity (playlist_id, actor_profile_id, actor_name, action, count, "
            "created_at) VALUES (?, ?, ?, 'took_over', 1, ?)",
            (playlist_id, heir_id, name_row[0] if name_row else None, _stamp()))
        moved += 1
        logger.info("playlist %s: owner %s deleted, now owned by %s", playlist_id, pid, heir_id)
    return moved


# ── what a member may see ────────────────────────────────────────────────


def _extra(track: Dict[str, Any]) -> Dict[str, Any]:
    import json
    raw = track.get('extra_data')
    if isinstance(raw, dict):
        return raw
    try:
        out = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


def _row_is_explicit(conn, track: Dict[str, Any]) -> bool:
    from core.content_filter import is_explicit
    extra = _extra(track)
    matched = extra.get('matched_data') if isinstance(extra.get('matched_data'), dict) else {}
    if is_explicit(matched.get('explicit')) or is_explicit(extra.get('explicit')):
        return True
    link = extra.get('library_track_id')
    if link in (None, '') or extra.get('in_library') is False:
        return False
    from core.library2.explicit import library_track_is_explicit
    if extra.get('library_track_id_kind') == 'lib2':
        return library_track_is_explicit(conn, lib2_track_id=link)
    return library_track_is_explicit(conn, track_id=link)


def mask_explicit(db: Any, tracks: List[Dict[str, Any]]) -> int:
    """someone who hides explicit music opening a playlist shared with them:
    an explicit song keeps its place (edits go by position) but not its name,
    art or link. a song we can't check is hidden too (the kids guard fails
    closed). how many were hidden."""
    hidden = 0
    with db._get_connection() as conn:
        for track in tracks:
            try:
                explicit = _row_is_explicit(conn, track)
            except Exception:  # noqa: BLE001
                logger.exception("explicit check failed on a shared playlist row")
                explicit = True
            if not explicit:
                continue
            hidden += 1
            track.update({'track_name': 'Hidden song', 'artist_name': '', 'album_name': '',
                          'image_url': None, 'extra_data': None, 'source_track_id': None,
                          'hidden': 'explicit'})
    return hidden
