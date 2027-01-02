"""An automatic AcoustID re-download that is heard the same way keeps the
original.

"Auto Redownload Clear" re-downloads a file AcoustID hears as another song by
the same artist: the file goes to the deleted-files folder and the track is
wanted again. When AcoustID's own data for the song is off (a live album filed
a track over, a recording linked to the wrong fingerprint), every copy of the
song is heard as that other song: the re-download is quarantined the same way,
the wishlist tries source after source, and the file that was right stays in
the deleted-files folder until retention purges it.

So each automatic re-download is written down here, and when a download of
that song is then quarantined because AcoustID hears the same other song, and
the track still has no file, the original comes back: restored from the
deleted-files folder, its library row active again, and the finding dismissed
so the scan stays quiet about that file. A download heard as yet another song
proves nothing and changes nothing; a re-download that passes is simply kept.
"""

from __future__ import annotations

import os
import time
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("repair_job.acoustid_redownload_watch")

TABLE = "acoustid_redownload_watch"
# the deleted-files folder keeps a file for library.deleted_keep_days (30 by
# default); a watch outliving that has nothing left to restore
KEEP_S = 30 * 86400
DISMISS_ACTION = "acoustid_redownload_heard_same"
# the wishlist dropped the re-download, the song being owned under another
# row: no download will ever be judged, so the re-download is undone. The
# finding is set aside, not reopened: reopened, the next turn would re-download
# it again and the wishlist drop it again
NOT_TRIED_ACTION = "acoustid_redownload_not_tried"


def _ensure(conn) -> None:
    conn.execute(
        f"""CREATE TABLE IF NOT EXISTS {TABLE} (
                finding_id INTEGER PRIMARY KEY,
                track_id INTEGER,
                expected_title TEXT,
                expected_artist TEXT,
                heard_title TEXT,
                original_path TEXT,
                transfer_folder TEXT,
                created_at REAL
            )""")


def record(conn, *, finding_id: int, track_id: Optional[int], expected_title: str,
           expected_artist: str, heard_title: str, original_path: str,
           transfer_folder: str, now: Optional[float] = None) -> None:
    """Write down one automatic re-download. Commits."""
    now = time.time() if now is None else now
    _ensure(conn)
    conn.execute(f"DELETE FROM {TABLE} WHERE created_at < ?", (now - KEEP_S,))
    conn.execute(
        f"INSERT OR REPLACE INTO {TABLE} (finding_id, track_id, expected_title, expected_artist,"
        f" heard_title, original_path, transfer_folder, created_at)"
        f" VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (int(finding_id), int(track_id) if track_id is not None else None,
         str(expected_title or ''), str(expected_artist or ''), str(heard_title or ''),
         str(original_path or ''), str(transfer_folder or ''), float(now)))
    conn.commit()


def _same_song(watch_title, watch_artist, title, artist) -> bool:
    from core.matching.audio_verification import _detect_title_version, normalize, similarity
    from core.repair_jobs.acoustid_scanner import _same_artist
    if not normalize(watch_title or '') or not normalize(title or ''):
        return False
    # without its brackets "Song (Live)" reads like "Song"
    if _detect_title_version(watch_title) != _detect_title_version(title):
        return False
    if normalize(watch_title) != normalize(title) and similarity(watch_title, title) < 0.9:
        return False
    return _same_artist(watch_artist or '', artist or '')


def _heard_the_same(heard_title, message) -> bool:
    """the verifier's message quotes the recording it heard, whatever its
    wording ("file identified as 'X'", "AcoustID hears 'X'", "matched 'X'").
    The quoted title itself, never a substring of the message: the message
    quotes the expected title too, which may contain the heard one"""
    import re
    from core.matching.audio_verification import normalize
    heard_raw = str(heard_title or '').strip()
    heard = normalize(heard_raw)
    if not heard:
        return False
    text = str(message or '')
    if f"'{heard_raw.lower()}'" in text.lower():
        return True
    return any(normalize(quoted) == heard for quoted in re.findall(r"'([^']+)'", text))


def _track_has_a_file(conn, track_id) -> bool:
    if track_id is None:
        return False
    return conn.execute(
        "SELECT 1 FROM lib2_track_files WHERE track_id=?"
        " AND COALESCE(file_state,'active')='active' LIMIT 1", (int(track_id),)).fetchone() is not None


def _entry_for(transfer_folder, original_path) -> Optional[str]:
    from core.library import deleted_quarantine
    want = os.path.normpath(original_path)
    for entry in deleted_quarantine.list_entries(transfer_folder).get("entries", []):
        if os.path.normpath(str(entry.get("original_path") or '')) == want:
            return entry.get("id")
    return None


def keep_original_if_heard_same(conn, *, title: str, artist: str, message: str,
                                track_id: Optional[int] = None,
                                now: Optional[float] = None) -> list:
    """A download of ``title`` by ``artist`` was quarantined because AcoustID
    heard another recording (``message``). For each automatic re-download of
    that song heard as the same recording, whose track still has no file,
    bring the original back and dismiss its finding. Returns the paths that
    came back and are what this download was for: the song can be on two
    albums, and ``track_id`` is the library track it was wanted for, when the
    download knows it. Commits. Never raises."""
    try:
        now = time.time() if now is None else now
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone()
        if not exists:
            return []
        rows = conn.execute(
            f"SELECT finding_id, track_id, expected_title, expected_artist, heard_title,"
            f" original_path, transfer_folder FROM {TABLE} WHERE created_at >= ?",
            (now - KEEP_S,)).fetchall()
        back = []
        for (finding_id, w_track, w_title, w_artist, heard, original,
             transfer) in (tuple(r) for r in rows):
            if not _same_song(w_title, w_artist, title, artist):
                continue
            if not _heard_the_same(heard, message):
                continue      # heard as yet another song: proves nothing
            if _track_has_a_file(conn, w_track):
                # a download already passed (or a person acted): nothing to undo
                conn.execute(f"DELETE FROM {TABLE} WHERE finding_id=?", (finding_id,))
                conn.commit()
                continue
            restored = _restore(conn, finding_id, original, transfer)
            if restored:
                if track_id is None or w_track is None or int(track_id) == int(w_track):
                    back.append(restored)
                logger.info(
                    'AcoustID re-download of "%s" by %s was heard as "%s" again: AcoustID\'s '
                    'data for this song looks off, the original file is back (finding %s)',
                    w_title, w_artist, heard, finding_id)
        return back
    except Exception as exc:  # noqa: BLE001 - the original stays restorable by hand
        logger.warning("AcoustID re-download check skipped: %s", exc, exc_info=True)
        return []


def _restore(conn, finding_id, original, transfer, action: str = DISMISS_ACTION) -> str:
    """the original's path once it is back, '' when it could not come back"""
    from core.library import deleted_quarantine
    entry_id = _entry_for(transfer, original) if transfer and original else None
    if not entry_id:
        logger.info("AcoustID re-download check: the original of finding %s is no longer in "
                    "the deleted-files folder", finding_id)
        conn.execute(f"DELETE FROM {TABLE} WHERE finding_id=?", (finding_id,))
        conn.commit()
        return ''
    result = deleted_quarantine.restore_entries(transfer, [entry_id])
    targets = result.get("targets") or {}
    if not result.get("restored") or not targets:
        logger.warning("AcoustID re-download check: finding %s not restored: %s",
                       finding_id, result.get("errors"))
        return ''
    deleted_quarantine.bring_back_library_rows(conn, targets)
    conn.execute(
        "UPDATE repair_findings SET status='dismissed', user_action=?,"
        " resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (action, int(finding_id)))
    conn.execute(f"DELETE FROM {TABLE} WHERE finding_id=?", (finding_id,))
    conn.commit()
    return str(next(iter(targets.values())))


def keep_original_if_owned_elsewhere(conn, *, title: str, artist: str,
                                     track_id: Optional[int] = None,
                                     now: Optional[float] = None) -> list:
    """The wishlist took ``title`` by ``artist`` out as already owned: another
    row of the library has the song (the same album filed twice, a single
    and its album). An automatic re-download of it never reaches a download,
    so AcoustID never judges a new copy and the original would wait in the
    deleted-files folder until retention purges it. Each such re-download
    whose track still has no file is undone: the original comes back and its
    finding is set aside. ``track_id`` is the library track the wishlist row
    was for, and it must be the watched track itself: a title alone could
    name another profile's copy of the song, so a row that doesn't say which
    track it is for changes nothing. Returns the paths that came back.
    Commits. Never raises."""
    try:
        if track_id is None:
            return []
        now = time.time() if now is None else now
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone()
        if not exists:
            return []
        rows = conn.execute(
            f"SELECT finding_id, track_id, expected_title, expected_artist, heard_title,"
            f" original_path, transfer_folder FROM {TABLE} WHERE created_at >= ?",
            (now - KEEP_S,)).fetchall()
        back = []
        for (finding_id, w_track, w_title, w_artist, _heard, original,
             transfer) in (tuple(r) for r in rows):
            if w_track is None or int(track_id) != int(w_track):
                continue
            if _track_has_a_file(conn, w_track):
                conn.execute(f"DELETE FROM {TABLE} WHERE finding_id=?", (finding_id,))
                conn.commit()
                continue
            restored = _restore(conn, finding_id, original, transfer, action=NOT_TRIED_ACTION)
            if restored:
                back.append(restored)
                logger.info(
                    'AcoustID re-download of "%s" by %s was dropped by the wishlist, the song '
                    'being in the library under another row: nothing was downloaded to judge, '
                    'the original file is back (finding %s)', w_title, w_artist, finding_id)
        return back
    except Exception as exc:  # noqa: BLE001 - the original stays restorable by hand
        logger.warning("AcoustID re-download check skipped: %s", exc, exc_info=True)
        return []


def note_wishlist_owned_elsewhere(music_database: Any, track: Any) -> list:
    """The wishlist sweep's hook, for a row it took out as already owned.
    Never raises."""
    try:
        wanted = _wanted_track(track)
        if wanted is None:
            return []
        artists = track.get('artists') or []
        first = artists[0] if artists else ''
        artist = first.get('name', '') if isinstance(first, dict) else str(first or '')
        from contextlib import closing
        with closing(music_database._get_connection()) as conn:
            return keep_original_if_owned_elsewhere(
                conn, title=str(track.get('name') or ''), artist=artist,
                track_id=wanted)
    except Exception as exc:  # noqa: BLE001
        logger.warning("AcoustID re-download check skipped: %s", exc)
        return []


def _wanted_track(track_info: Any) -> Optional[int]:
    """the library track a download was wanted for, None when it doesn't say"""
    from core.downloads.origin import _parse_source_info
    if not isinstance(track_info, dict):
        return None
    source = _parse_source_info(track_info.get('source_info'))
    try:
        return int(source.get('lib2_track_id') or track_info.get('lib2_track_id') or 0) or None
    except (TypeError, ValueError):
        return None


def note_quarantined_download(title: Any, artist: Any, message: Any, track_info: Any = None) -> list:
    """The import pipeline's hook: its own connection, never raises. Returns
    the paths of the originals that came back and are what it was for."""
    try:
        from contextlib import closing
        from database.music_database import get_database
        with closing(get_database()._get_connection()) as conn:
            return keep_original_if_heard_same(
                conn, title=str(title or ''), artist=str(artist or ''), message=str(message or ''),
                track_id=_wanted_track(track_info))
    except Exception as exc:  # noqa: BLE001
        logger.warning("AcoustID re-download check skipped: %s", exc)
        return []
