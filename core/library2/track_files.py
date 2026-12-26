"""Multi-file model for Library v2 track files (audit P1-07 / ADR-03).

``lib2_track_files`` has always allowed several files per track (FLAC + MP3 of
the same recording, or old + new file mid-upgrade), but until ADR-03 every
reading path picked ``ORDER BY id LIMIT 1`` — the OLDEST row, regardless of
quality or state. This module gives the multi-file schema an actual model:

- ``is_primary``: exactly one file per track is the one the app acts on
  (wishlist mirror, quality eval, retag, artwork, duplicate view, move).
- ``primary_manual``: a deliberate user selection survives later imports;
  without it the best active file is elected again whenever quality changes.
- ``file_role``: ``master`` / ``derivative`` / ``alternate`` distinguishes a
  retained acquisition from a generated output and an independent version.
- ``file_state``: ``active`` / ``missing_suspected`` / ``missing_confirmed`` /
  ``quarantined`` / ``deleted`` — the lifecycle from ADR-03/P2-02. Non-active
  files stay visible but never win primary selection over an active one.

Primary selection strategy (the ADR requires ONE documented strategy, not
implicit code):

1. ``active`` files before any other state;
2. lossless formats (flac/alac/wav/dsf, plus the aiff/aif/aifc/dff raw-
   extension spellings of wav/dsf — see ``_LOSSLESS_FORMATS`` below) before
   lossy;
3. higher bit depth, then higher sample rate, then higher bitrate;
4. the NEWER row wins ties (highest id) — the exact opposite of the old
   accidental "oldest row" behaviour, because a newer import of equal quality
   is the fresher, more trustworthy copy.

Maintenance is automatic: triggers keep the invariant on insert, re-home
(track_id update) and delete, so every write path — importer, scan, autolink,
manual import — participates without changes. ``backfill_primary_flags`` runs
from the schema-ensure step and repairs installs that predate the columns.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.quality.lossless import LOSSLESS_FORMATS as _CANONICAL_LOSSLESS
from core.quality.lossless import (
    LOSSLESS_CANDIDATE_EXTENSIONS as _CANONICAL_LOSSLESS_EXTS,
)
from utils.logging_config import get_logger

logger = get_logger("library2.track_files")

FILE_STATES = ("active", "missing_suspected", "missing_confirmed",
               "quarantined", "deleted")
FILE_ROLES = ("master", "derivative", "alternate")

# SQL IN-list of lossless formats, derived from the one canonical set the
# quality engine ranks (flac/alac/wav/dsf) so file election here and the UI
# badge (core.library2.status) can't disagree about what counts as lossless
# (review Teil B, reuse). The DB's ``format`` column sometimes holds the raw
# file extension verbatim (importer seed path) rather than the unified format
# name a probe produces — aiff/aif/aifc and dff are unambiguously lossless
# (they normalize to wav/dsf) but aren't spelled that way when unprobed, so
# their raw extensions are included too. Ambiguous containers (m4a/mp4 —
# ALAC-or-AAC) are deliberately excluded: without a codec probe they must not
# be assumed lossless, exactly like ``core.quality.lossless`` itself.
_LOSSLESS_TOKENS = set(_CANONICAL_LOSSLESS) | {
    ext.lstrip('.') for ext in _CANONICAL_LOSSLESS_EXTS
    if ext.lstrip('.') not in ('m4a', 'mp4')
}
_LOSSLESS_FORMATS = "(" + ",".join(
    f"'{fmt}'" for fmt in sorted(_LOSSLESS_TOKENS)) + ")"


def quality_order(alias: str = "") -> str:
    """The documented "best file" ordering WITHOUT the primary flag.

    Used to elect a primary (backfill, promotion after delete). Legacy rows
    with NULL ``file_state`` count as active. The file the track's quality
    profile ranks best wins (``profile_rank``, see :func:`rank_files_by_profile`);
    unranked files fall back to lossless first.
    """
    p = f"{alias}." if alias else ""
    return ", ".join(
        f"{expr} DESC" if desc else expr for expr, desc in _quality_columns(alias)
    ) + f", {p}id DESC"


def _quality_columns(alias: str = "") -> List[Tuple[str, bool]]:
    """``quality_order``'s sort keys before the id tie-break, as (expr, desc)."""
    p = f"{alias}." if alias else ""
    return [
        (f"CASE WHEN COALESCE({p}file_state,'active')='active' THEN 0 ELSE 1 END", False),
        (f"COALESCE({p}profile_rank, 2147483647)", False),
        (f"CASE WHEN lower(COALESCE({p}format,'')) IN {_LOSSLESS_FORMATS} THEN 0 ELSE 1 END", False),
        (f"COALESCE({p}bit_depth,0)", True),
        (f"COALESCE({p}sample_rate,0)", True),
        (f"COALESCE({p}bitrate,0)", True),
    ]


def quality_tier_columns(alias: str = "") -> str:
    """The columns two files of the same quality share under ``quality_order``
    (everything but the id), for telling a tie from a better file."""
    return ", ".join(expr for expr, _desc in _quality_columns(alias))


def primary_order(alias: str = "") -> str:
    """Read-path ordering: the primary flag first, quality as the defensive
    fallback for rows written before the flag existed (pre-backfill)."""
    p = f"{alias}." if alias else ""
    return f"{p}is_primary DESC, {quality_order(alias)}"


def primary_file_row(conn, track_id: int, *, scoped: bool = False) -> Optional[Dict[str, Any]]:
    """The track's primary file row (dict), or None when it has no file.

    ``scoped``: the primary among the files of the library the caller works
    in (#1199) -- what an upgrade, a tag read or a tag edit must act on. The
    flag is one per track across every library, so unscoped it can name
    another library's copy.
    """
    owner = ""
    if scoped:
        from core.library2.sql_util import owner_clause
        owner = owner_clause(column="owner_profile_id")
    row = conn.execute(
        f"SELECT * FROM lib2_track_files WHERE track_id=? "
        f"AND COALESCE(file_state,'active')<>'deleted'{owner} "
        f"ORDER BY {primary_order()} LIMIT 1",
        (int(track_id),),
    ).fetchone()
    return dict(row) if row else None


def track_file_row(conn, track_id: int, file_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """One file of a track: ``file_id`` when a version row names one, the
    scoped primary otherwise. Another track's or library's file is None."""
    if file_id is None:
        return primary_file_row(conn, track_id, scoped=True)
    from core.library2.sql_util import owner_clause
    row = conn.execute(
        f"SELECT * FROM lib2_track_files WHERE id=? AND track_id=? "
        f"AND COALESCE(file_state,'active')<>'deleted'{owner_clause(column='owner_profile_id')}",
        (int(file_id), int(track_id)),
    ).fetchone()
    return dict(row) if row else None


#: Ids per `IN (...)` list. SQLite's default SQLITE_MAX_VARIABLE_NUMBER has been
#: 32,766 since 3.32, and a stock `python:3.x` Docker image ships that default --
#: so one bind variable per track hard-errored (`too many SQL variables`, HTTP
#: 500, permanent) above roughly 33,000 rows. The same 500-row chunking is
#: already applied in core/library2/scan.py.
_IN_CHUNK = 500


def primary_file_rows(conn, track_ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    """Load each track's ADR-03 primary file, chunked so it cannot exceed the
    SQLite bind-variable ceiling (perf-audit PERF-02).

    Scoped: this row supplies the path, the quality and whether the track reads
    as present. Unscoped it hands one library another's absolute path while the
    file count beside it -- which IS scoped -- says zero.
    """
    from core.library2.sql_util import owner_clause
    owner = owner_clause(column="tf.owner_profile_id")
    ids = sorted({int(track_id) for track_id in track_ids})
    if not ids:
        return {}
    out: Dict[int, Dict[str, Any]] = {}
    for start in range(0, len(ids), _IN_CHUNK):
        chunk = ids[start:start + _IN_CHUNK]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"""SELECT * FROM (
                    SELECT tf.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY tf.track_id
                               ORDER BY {primary_order('tf')}
                           ) AS lib2_primary_rank
                      FROM lib2_track_files tf
                     WHERE tf.track_id IN ({marks})
                       AND COALESCE(tf.file_state,'active')<>'deleted'{owner}
                ) ranked
                WHERE lib2_primary_rank=1""",
            chunk,
        ):
            out[int(row["track_id"])] = dict(row)
    return out


def writable_file_rows(conn, track_id: int) -> list:
    """Every file of a track a content write should reach, primary first.

    dd28-38: tags, ReplayGain and lyrics were written only into the primary
    file (``primary_order(...) LIMIT 1``) while the operation reported plain
    success — so a deliberate FLAC+MP3 pair silently diverged, and "Write Tags"
    was not true of the library.  ADR-03 allows several files per track; a
    metadata write is about the *recording*, so it belongs on all of them.

    Excludes states whose file must not be touched (``deleted``,
    ``missing_confirmed``, ``quarantined``), and another library's copies: a
    write started in one library stays in it (#1199, E-14).
    """
    from core.library2.sql_util import owner_clause
    return conn.execute(
        f"""SELECT id, path, file_state, is_primary, format
              FROM lib2_track_files
             WHERE track_id=? AND path IS NOT NULL AND path <> ''
               AND COALESCE(file_state,'active')
                   NOT IN ('missing_confirmed','deleted','quarantined')
               {owner_clause(column="owner_profile_id")}
             ORDER BY {primary_order()}""",
        (int(track_id),),
    ).fetchall()


def set_primary_file(conn, track_id: int, file_id: int) -> bool:
    """Explicitly make ``file_id`` the track's primary file.

    Returns False when the file doesn't belong to the track. Does not commit.
    """
    owner = conn.execute(
        """SELECT track_id FROM lib2_track_files
            WHERE id=? AND COALESCE(file_state,'active')='active'""",
        (int(file_id),)
    ).fetchone()
    if not owner or owner[0] != int(track_id):
        return False
    conn.execute(
        """UPDATE lib2_track_files
              SET is_primary=0, primary_manual=0,
                  updated_at=CURRENT_TIMESTAMP
            WHERE track_id=? AND id<>?""",
        (int(track_id), int(file_id)))
    conn.execute(
        """UPDATE lib2_track_files
              SET is_primary=1, primary_manual=1,
                  updated_at=CURRENT_TIMESTAMP
            WHERE id=?""", (int(file_id),))
    return True


def elect_primary_file(conn, track_id: int, *, force: bool = False) -> Optional[int]:
    """Elect and return one primary file for ``track_id``.

    A live manual selection wins unless ``force`` is requested.  Automatic
    election otherwise follows :func:`quality_order`.  Does not commit.
    """
    manual = "" if force else (
        "CASE WHEN COALESCE(primary_manual,0)=1 "
        "AND COALESCE(file_state,'active')='active' THEN 0 ELSE 1 END, "
    )
    row = conn.execute(
        f"""SELECT id FROM lib2_track_files
             WHERE track_id=?
             ORDER BY {manual}{quality_order()} LIMIT 1""",
        (int(track_id),),
    ).fetchone()
    conn.execute(
        "UPDATE lib2_track_files SET is_primary=0 WHERE track_id=?",
        (int(track_id),),
    )
    if not row:
        return None
    file_id = int(row[0])
    if force:
        conn.execute(
            "UPDATE lib2_track_files SET primary_manual=0 WHERE track_id=?",
            (int(track_id),),
        )
    conn.execute(
        "UPDATE lib2_track_files SET is_primary=1 WHERE id=?", (file_id,)
    )
    return file_id


def set_file_state(conn, file_id: int, state: str) -> bool:
    """Move a file through its ADR-03 lifecycle state.

    A primary file leaving ``active`` hands the flag to the best remaining
    active sibling (if any) so read paths keep acting on a live file.
    Returns False for unknown files/states. Does not commit.
    """
    if state not in FILE_STATES:
        return False
    row = conn.execute(
        "SELECT track_id, is_primary FROM lib2_track_files WHERE id=?",
        (int(file_id),)).fetchone()
    if not row:
        return False
    conn.execute(
        "UPDATE lib2_track_files SET file_state=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?", (state, int(file_id)))
    track_id = row[0]
    if track_id is not None and row[1] and state != "active":
        conn.execute(
            "UPDATE lib2_track_files SET primary_manual=0 WHERE id=?",
            (int(file_id),),
        )
        elect_primary_file(conn, int(track_id))
    return True


# One file, one path -- however it was written.
#
# A Windows path names the same file with either slash. The catalogue holds
# both: the upgrade and the import wrote "H:/Music/a.flac", the media-server
# scan resolves the server's path through os.path.abspath and gets
# "H:\\Music\\a.flac". Every lookup compared the text, so the scan did not
# find the file it was looking at and adopted it a second time: a second file
# row on the track ("2 copies"), or a second track row, and the song listed
# twice in Songs (Nov 13 2026: 286 files on one library, 89 of them as twin
# tracks). Lookups ask for every spelling, and writers keep the one stored.
_WINDOWS_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|//)")


def path_spellings(path: Any) -> Tuple[str, ...]:
    """Every way this file's path may be stored, the given one first.

    Only a Windows path (a drive letter or a UNC share) has more than one: on
    Linux a backslash is a character in a file name, not a separator."""
    text = str(path or "")
    if not text:
        return ()
    if not _WINDOWS_PATH.match(text):
        return (text,)
    return tuple(dict.fromkeys((text, text.replace("\\", "/"), text.replace("/", "\\"))))


def path_identity(path: Any) -> str:
    """One key for all of a path's spellings (grouping, not storing)."""
    text = str(path or "")
    return text.replace("\\", "/") if _WINDOWS_PATH.match(text) else text


def stored_spelling(conn, path: Any) -> str:
    """``path`` as the catalogue already writes this file, else as given.

    A live row wins over a deleted one, the oldest row over a newer copy.
    One read through the path index."""
    forms = path_spellings(path)
    if len(forms) < 2:
        return forms[0] if forms else ""
    row = conn.execute(
        f"SELECT path FROM lib2_track_files WHERE path IN ({','.join('?' * len(forms))})"
        " ORDER BY (COALESCE(file_state,'active')='deleted'), id LIMIT 1", forms).fetchone()
    return str(row[0]) if row else forms[0]


def track_id_for_path(conn, file_path: Any, *, scoped: bool = False,
                      basename: bool = True) -> Optional[int]:
    """The catalogue track that owns a file path, or ``None``.

    Exact path first, then the basename — a media server and SoulSync often
    disagree about the prefix of the same file (server mount vs. container
    mount), and the filename is what survives that. The basename step is a
    guess by nature, so it only accepts an unambiguous one: two files sharing
    a filename in different albums return ``None`` rather than a coin flip.

    Live files win over deleted ones: a deleted row is history (ADR-03) and
    must not out-vote the file that actually sits at that path today.

    ``scoped`` keeps it to the asking profile's library, the way 3.6.1's
    lookup was: a basename guess must never land in someone else's files.

    ``basename=False`` stops after the exact path. the basename step is a
    leading-wildcard LIKE, a walk of every file row (2-3 s at 300k), so a
    caller that links the file itself afterwards skips it (review 5 R5-G-1).
    """
    file_path = str(file_path or "")
    if not file_path:
        return None
    owner = ""
    if scoped:
        from core.library2.sql_util import owner_clause
        owner = owner_clause(column="owner_profile_id")
    forms = path_spellings(file_path)
    row = conn.execute(
        f"SELECT track_id FROM lib2_track_files"
        f" WHERE path IN ({','.join('?' * len(forms))}) AND track_id IS NOT NULL"
        f" AND COALESCE(file_state,'active') <> 'deleted'{owner}"
        f" ORDER BY {primary_order()} LIMIT 1", forms).fetchone()
    if row:
        return int(row[0])
    if not basename:
        return None
    name = os.path.basename(file_path.replace('\\', '/'))
    if not name:
        return None
    escaped = name.replace('^', '^^').replace('%', '^%').replace('_', '^_')
    rows = conn.execute(
        "SELECT DISTINCT track_id FROM lib2_track_files"
        " WHERE track_id IS NOT NULL"
        "   AND COALESCE(file_state,'active') <> 'deleted'"
        "   AND (path LIKE ? ESCAPE '^' OR path LIKE ? ESCAPE '^')"
        f"{owner} LIMIT 2", (f"%/{escaped}", f"%\\{escaped}")).fetchall()
    return int(rows[0][0]) if len(rows) == 1 else None


def link_unlinked_downloads(cursor) -> int:
    """Give provenance rows written with track_id NULL the track their file has now.

    every import recorded provenance before its file had a catalogue row, so
    those rows never linked and the upgrade carry skips them (review 5
    R5-G-1). exact path only, through idx_track_downloads_file_path and the
    path index. reads first, writes only the rows that match. Does not commit.
    """
    if not cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                          " AND name='track_downloads'").fetchone():
        return 0
    rows = cursor.execute(f"""
        SELECT d.id, (SELECT f.track_id FROM lib2_track_files f
                       WHERE f.path = d.file_path AND f.track_id IS NOT NULL
                         AND COALESCE(f.file_state,'active') <> 'deleted'
                       ORDER BY {primary_order('f')} LIMIT 1)
          FROM track_downloads d
         WHERE d.track_id IS NULL AND d.file_path IS NOT NULL AND d.file_path <> ''
    """).fetchall()
    pairs = [(str(int(r[1])), int(r[0])) for r in rows if r[1] is not None]
    if pairs:
        cursor.executemany(
            "UPDATE track_downloads SET track_id=?, track_id_kind='lib2'"
            " WHERE id=? AND track_id IS NULL", pairs)
    return len(pairs)


def notify_file_moved(
    conn,
    old_path: Optional[str],
    new_path: str,
    *,
    track_id: Optional[int] = None,
) -> int:
    """Shared hook for every path mover (Reorganize, album upgrade, path repoint,
    lossy replacement, repair moves) so per-field locks, tag undo history and a
    Review entry follow the moved file."""
    from core.downloads.review_rows import follow_moved_file
    from core.metadata.field_locks import move_file_locks
    follow_moved_file(conn, old_path, new_path)
    return move_file_locks(conn, old_path, new_path, track_id=track_id)


def repoint_file_path(conn, old_path: str, new_path: str,
                      track_id: Optional[int] = None) -> int:
    """Follow a file that moved on disk, matched by the path we stored for it.

    The by-path handle is the only one some callers have: the atomic album
    publish knows the pair it just moved, not a track. Returns the number of
    rows repointed, so a caller can tell "the catalogue did not know this file"
    from "done" — the two used to be indistinguishable, and the first is how a
    row ends up naming a path inside a staging tree that is about to be deleted.
    Does not commit.

    ``deleted`` rows are excluded and ``track_id`` narrows further when the
    caller has one. Without either, a path that was deleted (row retired to
    ``file_state='deleted'`` with the path kept as the audit record) and then
    re-imported had BOTH rows rewritten: the tombstone ended up naming a file it
    never pointed at, and the returned rowcount of 2 lied to the caller whose
    only reason for reading it is to distinguish those two cases.
    """
    old_path = str(old_path or "")
    new_path = str(new_path or "")
    if not old_path or not new_path or old_path == new_path:
        return 0
    params: tuple = (new_path, old_path)
    scope = ""
    if track_id is not None:
        scope = " AND track_id=?"
        params = (*params, int(track_id))
    cursor = conn.execute(
        "UPDATE lib2_track_files SET path=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE path=? AND COALESCE(file_state,'active')<>'deleted'" + scope,
        params)
    updated = int(cursor.rowcount or 0)
    if updated > 0:
        # the file has moved and its row with it: the locks and tag history
        # following it are bookkeeping, and a failure there must not fail the
        # move (an album publish reported "not published" for a file it had
        # already put in place)
        try:
            notify_file_moved(conn, old_path, new_path, track_id=track_id)
        except Exception:  # noqa: BLE001
            logger.warning("tag locks didn't follow %s -> %s", old_path, new_path, exc_info=True)
    return updated


def _absence_is_credible(stored: str, keep_path: str, config_manager: Any) -> bool:
    """Whether a stored path being absent really means the file is gone.

    Deliberately narrow.  ``resolve_lib2_path`` returns ``None`` both for "this
    path cannot be mapped into this container" and for "mapped fine, but the
    file is not there" — so absence alone proves nothing, and a media-server
    path on a correctly configured install would otherwise look exactly like a
    deleted file (the same trap as dd28-19).

    Two conditions must hold:

    1. the row lives in the SAME directory as the file we are keeping — which
       is the entire shape of the replacement this function exists for
       (``<same stem>.<new extension>``); and
    2. that directory genuinely resolves and exists, so its contents are
       observable right now.

    Anything else is left alone for the scanners, which have the whole-library
    context needed to judge it.
    """
    from core.library2.paths import resolve_lib2_directory, resolve_lib2_path

    stored_text = str(stored or "").strip()
    keep_text = str(keep_path or "").strip()
    if not stored_text or not keep_text:
        return False
    stored_dir = os.path.dirname(stored_text.replace("\\", "/"))
    keep_dir = os.path.dirname(keep_text.replace("\\", "/"))
    if not stored_dir or os.path.normcase(stored_dir) != os.path.normcase(keep_dir):
        return False
    try:
        resolved_dir = resolve_lib2_directory(stored_text, config_manager)
        if not resolved_dir:
            return False
        resolved = resolve_lib2_path(stored_text, config_manager=config_manager)
    except Exception:  # noqa: BLE001
        return False
    if resolved and os.path.exists(resolved):
        return False
    return not os.path.exists(
        os.path.join(resolved_dir, os.path.basename(stored_text))
    )


def retire_replaced_files(
    conn,
    track_id: int,
    *,
    keep_path: str,
    removed_paths: Iterable[str] = (),
    config_manager: Any = None,
) -> int:
    """Retire this track's file rows whose file the pipeline just replaced.

    dd28-08: a quality upgrade / enhance writes to ``<same stem>.<new ext>``
    and deletes the original.  Autolink keys on ``(track_id, path)`` and simply
    INSERTs the new row; the insert trigger only promotes it when the track has
    no active primary, so the *stale* row kept ``is_primary=1``/``active`` while
    pointing at a file that no longer exists.  Every lib2 read path — retag,
    ReplayGain, lyrics, the wishlist mirror, quality evaluation, queue status —
    then acted on a deleted file, and the track showed two files, until the
    user happened to run "Refresh & Scan".

    ``removed_paths`` are the paths the pipeline knows it deleted — those are
    retired unconditionally, because the caller just deleted them.  A row whose
    file is merely *absent* is retired only under the narrow conditions in
    :func:`_absence_is_credible` below; guide §5 forbids concluding a miss from
    an unhealthy root.  Returns the number of rows retired.  Does not commit.
    """

    def _norm(value: Any) -> str:
        text = str(value or "").strip()
        return os.path.normcase(os.path.normpath(text)) if text else ""

    keep = _norm(keep_path)
    removed = {_norm(p) for p in removed_paths if str(p or "").strip()}
    removed.discard(keep)

    rows = conn.execute(
        """SELECT id, path FROM lib2_track_files
            WHERE track_id=? AND COALESCE(file_state,'active')<>'deleted'""",
        (int(track_id),),
    ).fetchall()

    retired = 0
    for row in rows:
        stored = row["path"] if isinstance(row, dict) or hasattr(row, "keys") else row[1]
        file_id = row["id"] if isinstance(row, dict) or hasattr(row, "keys") else row[0]
        normalized = _norm(stored)
        if not normalized or normalized == keep:
            continue
        if normalized not in removed and not _absence_is_credible(
            stored, keep_path, config_manager,
        ):
            continue
        if set_file_state(conn, file_id, "deleted"):
            retired += 1
            logger.info(
                "Library: retired replaced file row %s (%s) for track %s",
                file_id, stored, track_id,
            )
    return retired


def _update_files(cursor, set_sql: str, select_ids_sql: str) -> int:
    """Run an every-start repair as a read, then write only the rows it found.
    A set-based UPDATE holds the write lock for its whole scan even when it
    changes nothing (1.3s on a 300k-file library, every start)."""
    ids = [row[0] for row in cursor.execute(select_ids_sql).fetchall() if row[0] is not None]
    changed = 0
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        cursor.execute(f"UPDATE lib2_track_files SET {set_sql} "
                       f"WHERE id IN ({','.join('?' * len(chunk))})", chunk)
        changed += cursor.rowcount
    return changed


def backfill_primary_flags(cursor) -> int:
    """Repair/seed the one-primary-per-track invariant. Idempotent.

    Promotes the best file of every track that has files but no primary and
    demotes accidental extra primaries (keeping the best). Orphaned rows
    (``track_id IS NULL``) never carry the flag. Returns rows changed.
    """
    changed = 0
    changed += _update_files(
        cursor, "is_primary=0, primary_manual=0",
        "SELECT id FROM lib2_track_files "
        "WHERE track_id IS NULL AND (is_primary=1 OR primary_manual=1)")
    # A manual choice is meaningful only while that file is usable.  Keep at
    # most one historical manual flag per track (the newest explicit row wins
    # if an older buggy version managed to create several).
    changed += _update_files(cursor, "primary_manual=0", """
        SELECT id FROM lib2_track_files
         WHERE primary_manual=1
           AND (COALESCE(file_state,'active')<>'active'
                OR id NOT IN (
                    SELECT MAX(m.id) FROM lib2_track_files m
                     WHERE m.primary_manual=1
                       AND COALESCE(m.file_state,'active')='active'
                     GROUP BY m.track_id))
    """)
    # Older triggers could leave a deleted/missing row primary after a fresh
    # active import arrived.  Active files always own the operative flag.
    changed += _update_files(cursor, "is_primary=0", """
        SELECT stale.id FROM lib2_track_files AS stale
         WHERE stale.is_primary=1
           AND COALESCE(stale.file_state,'active')<>'active'
           AND EXISTS (
               SELECT 1 FROM lib2_track_files active
                WHERE active.track_id=stale.track_id
                  AND COALESCE(active.file_state,'active')='active'
           )
    """)
    # Keep only the desired primary: a valid manual selection first, otherwise
    # the documented quality ordering.  This also replaces stale but singular
    # automatic primaries when a better retained file arrived later.
    changed += _update_files(cursor, "is_primary=0", f"""
        SELECT id FROM lib2_track_files
         WHERE is_primary=1 AND track_id IS NOT NULL
           AND id <> (SELECT f.id FROM lib2_track_files f
                       WHERE f.track_id=lib2_track_files.track_id
                       ORDER BY CASE
                           WHEN COALESCE(f.primary_manual,0)=1
                            AND COALESCE(f.file_state,'active')='active'
                           THEN 0 ELSE 1 END,
                           {quality_order('f')} LIMIT 1)
    """)
    # Elect a primary where none exists.
    changed += _update_files(cursor, "is_primary=1", f"""
               SELECT (SELECT f.id FROM lib2_track_files f
                        WHERE f.track_id = t.track_id
                        ORDER BY CASE
                            WHEN COALESCE(f.primary_manual,0)=1
                             AND COALESCE(f.file_state,'active')='active'
                            THEN 0 ELSE 1 END,
                            {quality_order('f')} LIMIT 1)
                 FROM (SELECT DISTINCT track_id FROM lib2_track_files
                        WHERE track_id IS NOT NULL) t
                WHERE NOT EXISTS (
                      SELECT 1 FROM lib2_track_files p
                       WHERE p.track_id = t.track_id AND p.is_primary=1)
    """)
    return changed


def backfill_file_roles(cursor) -> int:
    """Classify companions created before role/provenance columns existed.

    runs every start: read first, write only the rows found. the set-based
    UPDATEs held the write lock for a 2-3 s scan of every file row while
    changing nothing (review 5 R5-X2-1)."""
    # partial indexes hold just the rows this pass would change (none,
    # normally), so each read is a walk of those, not of every file row.
    # INDEXED BY: derived_from_file_id IS NULL also matches the plain
    # derived_from index, which is nearly every row
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_companion_role "
        "ON lib2_track_files(id) WHERE source='companion' "
        "AND COALESCE(file_role,'master')<>'derivative'")
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_derivative_unlinked "
        "ON lib2_track_files(id) WHERE file_role='derivative' "
        "AND derived_from_file_id IS NULL")
    changed = _update_files(
        cursor, "file_role='derivative'",
        "SELECT id FROM lib2_track_files"
        " INDEXED BY idx_lib2_track_files_companion_role"
        " WHERE source='companion' AND COALESCE(file_role,'master')<>'derivative'")
    changed += _update_files(cursor, """
        derived_from_file_id=(
            SELECT parent.id FROM lib2_track_files parent
             WHERE parent.track_id=lib2_track_files.track_id
               AND parent.id<>lib2_track_files.id AND parent.is_primary=1
             LIMIT 1)""", """
        SELECT child.id FROM lib2_track_files child
               INDEXED BY idx_lib2_track_files_derivative_unlinked
         WHERE child.file_role='derivative'
           AND child.derived_from_file_id IS NULL
           AND EXISTS (
               SELECT 1 FROM lib2_track_files parent
                WHERE parent.track_id=child.track_id
                  AND parent.id<>child.id AND parent.is_primary=1)""")
    return changed


#: tracks ranked between two commits of a whole-library pass
_RANK_CHUNK = 200


def rank_files_by_profile(conn, track_ids=None, *, commit: bool = False) -> int:
    """Rank each file of a multi-file track under the track's quality profile;
    the primary trigger then elects the best-ranked one (a manual choice still
    wins). Only tracks with more than one live file are ranked -- one file is
    its own primary. Returns how many file ranks changed.

    Does not commit, unless ``commit``: then each chunk of tracks is read
    first, written and committed, so a whole-library pass holds the write
    lock only for its own UPDATEs. The caller must have nothing pending."""
    from core.library2.quality_eval import (
        audio_quality_from_file, effective_track_profile, profile_targets,
    )
    from core.quality.model import rank_candidate
    live = "COALESCE(file_state,'active')<>'deleted'"
    if track_ids is None:
        ids = [r[0] for r in conn.execute(
            f"SELECT track_id FROM lib2_track_files WHERE {live} AND track_id IS NOT NULL "
            "GROUP BY track_id HAVING COUNT(*) > 1")]
    else:
        ids = [int(t) for t in track_ids]
    targets_by_profile, changed = {}, 0
    for start in range(0, len(ids), _RANK_CHUNK):
        updates = []
        for track_id in ids[start:start + _RANK_CHUNK]:
            files = conn.execute(f"SELECT * FROM lib2_track_files WHERE track_id=? AND {live}",
                                 (track_id,)).fetchall()
            if len(files) < 2:
                continue
            try:
                profile = effective_track_profile(conn, track_id)
            except (LookupError, ValueError):
                continue
            key = profile.get("id")
            if key not in targets_by_profile:
                targets_by_profile[key] = profile_targets(profile)[0]
            for f in files:
                quality = audio_quality_from_file(dict(f))
                rank = rank_candidate(quality, targets_by_profile[key])[0] if quality else None
                if rank != f["profile_rank"]:
                    updates.append((rank, f["id"]))
        for update in updates:
            conn.execute("UPDATE lib2_track_files SET profile_rank=? WHERE id=?", update)
        changed += len(updates)
        if commit and updates:
            conn.commit()
    return changed


def install_primary_triggers(cursor) -> None:
    """(Re)install the invariant-keeping triggers. Idempotent.

    Every mutation that can change the winner re-elects it.  A live
    ``primary_manual`` row wins; otherwise the documented quality order does.
    """
    for name in ("insert", "move", "delete", "quality_state"):
        cursor.execute(
            f"DROP TRIGGER IF EXISTS trg_lib2_track_files_primary_{name}")
    cursor.execute(f"""
        CREATE TRIGGER trg_lib2_track_files_primary_insert
        AFTER INSERT ON lib2_track_files
        FOR EACH ROW
        WHEN NEW.track_id IS NOT NULL
        BEGIN
            UPDATE lib2_track_files SET primary_manual=0
             WHERE track_id=NEW.track_id AND id<>NEW.id
               AND NEW.primary_manual=1;
            UPDATE lib2_track_files SET is_primary=0
             WHERE track_id=NEW.track_id;
            UPDATE lib2_track_files SET is_primary=1
             WHERE id=COALESCE(
                 (SELECT id FROM lib2_track_files
                   WHERE track_id=NEW.track_id AND primary_manual=1
                     AND COALESCE(file_state,'active')='active'
                   ORDER BY id DESC LIMIT 1),
                 (SELECT f.id FROM lib2_track_files f
                   WHERE f.track_id=NEW.track_id
                   ORDER BY {quality_order('f')} LIMIT 1));
        END
    """)
    cursor.execute(f"""
        CREATE TRIGGER trg_lib2_track_files_primary_move
        AFTER UPDATE OF track_id ON lib2_track_files
        FOR EACH ROW
        WHEN OLD.track_id IS NOT NEW.track_id
        BEGIN
            UPDATE lib2_track_files SET primary_manual=0 WHERE id=NEW.id;
            UPDATE lib2_track_files SET is_primary=0
             WHERE track_id=OLD.track_id OR track_id=NEW.track_id;
            UPDATE lib2_track_files SET is_primary=1
             WHERE id=COALESCE(
                 (SELECT id FROM lib2_track_files
                   WHERE track_id=OLD.track_id AND primary_manual=1
                     AND COALESCE(file_state,'active')='active'
                   ORDER BY id DESC LIMIT 1),
                 (SELECT f.id FROM lib2_track_files f
                   WHERE f.track_id=OLD.track_id
                   ORDER BY {quality_order('f')} LIMIT 1));
            UPDATE lib2_track_files SET is_primary=1
             WHERE id=COALESCE(
                 (SELECT id FROM lib2_track_files
                   WHERE track_id=NEW.track_id AND primary_manual=1
                     AND COALESCE(file_state,'active')='active'
                   ORDER BY id DESC LIMIT 1),
                 (SELECT f.id FROM lib2_track_files f
                   WHERE f.track_id=NEW.track_id
                   ORDER BY {quality_order('f')} LIMIT 1));
        END
    """)
    cursor.execute(f"""
        CREATE TRIGGER trg_lib2_track_files_primary_delete
        AFTER DELETE ON lib2_track_files
        FOR EACH ROW
        WHEN OLD.is_primary=1 AND OLD.track_id IS NOT NULL
        BEGIN
            UPDATE lib2_track_files SET is_primary=1
             WHERE id=COALESCE(
                 (SELECT id FROM lib2_track_files
                   WHERE track_id=OLD.track_id AND primary_manual=1
                     AND COALESCE(file_state,'active')='active'
                   ORDER BY id DESC LIMIT 1),
                 (SELECT f.id FROM lib2_track_files f
                   WHERE f.track_id=OLD.track_id
                   ORDER BY {quality_order('f')} LIMIT 1));
        END
    """)
    cursor.execute(f"""
        CREATE TRIGGER trg_lib2_track_files_primary_quality_state
        AFTER UPDATE OF file_state, format, bit_depth, sample_rate, bitrate, profile_rank
        ON lib2_track_files
        FOR EACH ROW
        WHEN NEW.track_id IS NOT NULL
        BEGIN
            UPDATE lib2_track_files SET primary_manual=0
             WHERE id=NEW.id AND COALESCE(NEW.file_state,'active')<>'active';
            UPDATE lib2_track_files SET is_primary=0
             WHERE track_id=NEW.track_id;
            UPDATE lib2_track_files SET is_primary=1
             WHERE id=COALESCE(
                 (SELECT id FROM lib2_track_files
                   WHERE track_id=NEW.track_id AND primary_manual=1
                     AND COALESCE(file_state,'active')='active'
                   ORDER BY id DESC LIMIT 1),
                 (SELECT f.id FROM lib2_track_files f
                   WHERE f.track_id=NEW.track_id
                   ORDER BY {quality_order('f')} LIMIT 1));
        END
    """)


__all__ = [
    "FILE_STATES",
    "FILE_ROLES",
    "backfill_file_roles",
    "backfill_primary_flags",
    "elect_primary_file",
    "install_primary_triggers",
    "primary_file_row",
    "primary_order",
    "quality_order",
    "rank_files_by_profile",
    "repoint_file_path",
    "set_file_state",
    "set_primary_file",
]
