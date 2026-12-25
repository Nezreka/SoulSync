"""A song the library owns goes on the server playlist, whatever found it.

The sync's matcher and the wishlist step ask the library in different ways.
The wishlist step also reads the download history and the recording's ISRC, so
it finds songs the matcher missed, and it answered "you have it": the song was
not downloaded. It was not on the playlist either, and the page said "in
library" with no word about it.

So the wider question is asked once, before the playlist is written:

* the server knows the song: it goes on the playlist
* it doesn't yet: the song is reported as not on the server
* the user said this is not that song: it isn't, and the right one is wanted

The downloads ask the same two questions (``owned_recording``, ``refused``), or
a song you have under another name comes a second time.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("sync.owned_placement")


@dataclass
class LibraryAnswer:
    """what the library says about one playlist song the matcher missed"""

    owned: bool = False
    row_id: Optional[int] = None  # the library song it is, None when only the download history knows
    confidence: float = 0.0
    by_recording: bool = False  # found by ISRC or MusicBrainz id, the names may differ
    known: Optional[Dict[str, Any]] = None  # recording_presence's answer
    wish: Optional[Dict[str, Any]] = None  # the library's own wish for it


def library_row_id(database: Any, candidate: Any) -> Optional[int]:
    """the library song behind a match. its id can be the server's, the
    library's or a download's, the file is the same for all three"""
    path = getattr(candidate, "file_path", None)
    if path:
        from contextlib import closing

        from core.library2.track_files import track_id_for_path
        with closing(database._get_connection()) as conn:
            found = track_id_for_path(conn, path, scoped=True, basename=False)
        if found is not None:
            return found
    row_id = getattr(candidate, "id", None)
    if getattr(candidate, "id_kind", None) == "lib2" and isinstance(row_id, int):
        return row_id
    return None


def _words(title: Any) -> set:
    from core.text.normalize import normalize_for_comparison
    return set(re.findall(r"\w+", normalize_for_comparison(str(title or ""))))


def _most_words_shared(one: Any, other: Any) -> bool:
    """"Beethoven: Symphony No. 5 - 1. Allegro con brio" and "Symphony No. 5 in
    C Minor, Op. 67: I. Allegro con brio". A bare "Symphony No. 5: II. Andante"
    shares too little."""
    a, b = _words(one), _words(other)
    return len(a & b) >= 3 and len(a & b) > 0.6 * min(len(a), len(b))


def names_fit(database: Any, wanted: Any, row: Any) -> bool:
    """A recording id alone doesn't put a song on a playlist: files carry wrong
    ones. The title or an artist has to agree, or the two are in different
    scripts and can't be compared, and then the length has to be known."""
    from core.sync.identity_match import sync_artist_names
    from core.sync.provider_match import artists_agree, provider_titles_agree
    title = getattr(wanted, "name", None)
    if provider_titles_agree(database, title, row.title) or _most_words_shared(title, row.title):
        return True
    credits = [row.artist_name, getattr(row, "track_artist", None), getattr(row, "album_artist", None)]
    names = sync_artist_names(wanted) or list(getattr(wanted, "artists", None) or [])
    agree = artists_agree(names, credits)
    if agree == "cross_script":
        return bool(getattr(wanted, "duration_ms", None) and row.duration)
    return agree == "close"


def song_for_playlist(database: Any, wanted: Any, answer: LibraryAnswer, server: str) -> Optional[Any]:
    """The owned song as the server write wants it: ``id`` is the server's, or
    the library's with ``server_id_known`` False. None when it can't be told
    which song it is."""
    if not answer.owned or answer.row_id is None:
        return None
    row = database.get_track_by_id(answer.row_id)
    if row is None:
        return None
    if answer.by_recording and not names_fit(database, wanted, row):
        logger.info("'%s' has the recording id of '%s' by '%s' in the library, but neither name fits: "
                    "not put on the playlist", getattr(wanted, "name", "?"), row.title, row.artist_name)
        return None
    server_id = database.server_track_id(answer.row_id, server)
    return SimpleNamespace(
        id=server_id or int(answer.row_id), server_id_known=bool(server_id),
        library_id=int(answer.row_id), title=row.title, artist_name=row.artist_name,
        album_title=row.album_title, file_path=_path_of(database, answer.row_id))


def _track_ids(track: Any) -> List[str]:
    """every id a playlist song or a wish goes by"""
    get = track.get if isinstance(track, dict) else lambda name: getattr(track, name, None)
    ids = [str(get(name) or "").strip() for name in ("id", "spotify_track_id", "source_track_id")]
    return list(dict.fromkeys(i for i in ids if i))


def refused(database: Any, profile_id: Any, track: Any, candidate: Any, server: Optional[str] = None) -> bool:
    """Did the user say this library song is not that one? "Not this one" puts
    the song back to missing, so no check may answer "you have it" with the
    very song that was refused. Never raises: no answer is no refusal."""
    try:
        ids = _track_ids(track)
        if not ids or candidate is None:
            return False
        if server is None:
            from core.settings import config_manager
            server = config_manager.get_active_media_server()
        no = {held for _id, held in database.get_server_match_rejections(int(profile_id or 1), server, ids)}
        if not no:
            return False    # nearly always, and every song of a download asks
        if getattr(candidate, "id_kind", None) == "server":
            held = candidate.id
        else:
            row_id = library_row_id(database, candidate)
            held = (database.server_track_id(row_id, server) or row_id) if row_id is not None else None
        return held is not None and str(held) in no
    except Exception as exc:  # noqa: BLE001
        logger.debug("refusal lookup skipped: %s", exc)
        return False


def owned_recording(database: Any, track: Dict[str, Any]) -> Optional[Any]:
    """The library song that is this very recording (its ISRC or MusicBrainz id
    and its length), when its name says otherwise. None when there is none."""
    from contextlib import closing

    from core.library2.recording_presence import recording_ids, recording_presence
    try:
        ids = recording_ids(None, track)
        if not ids:
            return None
        with closing(database._get_connection()) as conn:
            known = recording_presence(conn, ids, duration_ms=track.get("duration_ms"))
        if not known or known["state"] != "owned":
            return None
        row = database.get_track_by_id(known["track_id"])
        wanted = SimpleNamespace(name=track.get("name"), artists=track.get("artists") or [],
                                 duration_ms=track.get("duration_ms"))
        if row is None or not names_fit(database, wanted, row):
            return None
        return SimpleNamespace(id=row.id, id_kind="lib2", title=row.title, artist_name=row.artist_name,
                               album_title=row.album_title, file_path=_path_of(database, row.id))
    except Exception as exc:  # noqa: BLE001 - no answer: the song is looked for as before
        logger.debug("recording lookup of '%s' skipped: %s", track.get("name"), exc)
        return None


def _path_of(database: Any, row_id: int) -> str:
    from contextlib import closing
    with closing(database._get_connection()) as conn:
        found = conn.execute(
            "SELECT path FROM lib2_track_files WHERE track_id=? AND COALESCE(file_state,'active')<>'deleted'"
            " ORDER BY is_primary DESC, id LIMIT 1", (int(row_id),)).fetchone()
    return str(found[0] or "") if found else ""


def same_file_name(one: Any, other: Any) -> bool:
    """both sides name the same file, wherever each has it mounted"""
    def base(path: Any) -> str:
        return os.path.basename(str(path or "").replace("\\", "/")).casefold()
    return bool(base(one)) and base(one) == base(other)


__all__ = ["LibraryAnswer", "library_row_id", "names_fit", "owned_recording", "refused", "same_file_name",
           "song_for_playlist"]
