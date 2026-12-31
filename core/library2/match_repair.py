"""Once, at a start: matches that are somebody else's, in a library an older
SoulSync filled (#2974).

Albums and songs were looked up by their title and took what came first. New
matches are held to ``ours``; this holds the stored ones to what the library
knows already. No network, no file is touched. What goes is looked for again.

``hand_back_releases``: albums whose stored list of songs is another artist's
release. ``take_isrcs_from_files``: songs whose isrc isn't the one in their
file.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from core.library2.artist_identity_repair import BATCH, _each
from core.library2.whose import OTHER, held_album, whose_album
from utils.logging_config import get_logger

logger = get_logger("library2.match_repair")

#: songs read at a time
PAGE = 2000


def _strangers_lists(conn: Any) -> Iterator[Optional[Tuple[int, str]]]:
    """(album, service) for every stored tracklist that is somebody else's,
    None for the others: the reader can stop in between"""
    from core.library2.artist_id_names import _fold
    from core.library2.hand_back import _json
    for album_id, service, release_id, raw, artist in conn.execute(
            "SELECT s.entity_id, s.provider, s.provider_entity_id, s.payload_json, ar.name"
            "  FROM library_provider_snapshots s JOIN lib2_albums al ON al.id=s.entity_id"
            "  LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
            " WHERE s.entity_type='album' AND s.scope='tracklist'"):
        tracks = [track for track in _json(raw).get("tracks") or [] if isinstance(track, dict)]
        # its artist is on it, as with most of them: nothing more to ask
        if not tracks or _fold(artist) in {_fold(name) for track in tracks for name in track.get("artists") or ()}:
            yield None
            continue
        held = held_album(conn, album_id)
        credit = conn.execute(
            "SELECT payload_json FROM library_provider_snapshots WHERE provider=? AND entity_type='album'"
            " AND entity_id=? AND scope='release_credit' AND provider_entity_id=?",
            (service, album_id, release_id)).fetchone()
        artists = _json(credit[0]).get("artists") if credit else ()
        theirs = held is not None and whose_album(held, service, artists or (), tracks, conn) == OTHER
        yield (int(album_id), str(service)) if theirs else None


def hand_back_releases(conn: Any, *, should_stop: Optional[Callable[[], bool]] = None,
                       commit: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """Take a release off an album when its stored songs say it is another
    artist's, with all it brought along. One chosen by hand stays, so does a
    locked album. ``albums``: whose they are is looked at again."""
    from core.library2 import locks
    from core.library2.hand_back import chosen_by_hand, hand_back_album
    stopped = should_stop or (lambda: False)
    stats: Dict[str, Any] = {"releases": 0, "songs": 0, "rows": 0, "artists": 0, "albums": [], "stopped": False}
    found: Dict[int, List[str]] = {}
    for seen, theirs in enumerate(_strangers_lists(conn)):
        if theirs:
            found.setdefault(theirs[0], []).append(theirs[1])
        if seen % BATCH == 0 and stopped():
            return {**stats, "stopped": True}
    for done, (album_id, services) in enumerate(sorted(found.items())):
        if stopped():
            stats["stopped"] = True
            break
        services = [service for service in services if not chosen_by_hand(conn, "album", album_id, service)]
        if not services or any(locks.blocks_entity("album", album_id, scope, "Release check", conn=conn)
                               for scope in ("match", "metadata")):
            continue
        title = conn.execute("SELECT title FROM lib2_albums WHERE id=?", (album_id,)).fetchone()[0]
        took = _each(conn, f"album #{album_id}", lambda a=album_id, s=services: hand_back_album(conn, a, s))
        if took is None:
            continue
        stats["releases"] += len(services)
        stats["albums"].append(album_id)
        for what, count in took.items():
            stats[what] += count
        logger.info("[Matches] %r (#%s) was on somebody else's release at %s", title, album_id, ", ".join(services))
        if commit is not None and done % BATCH == BATCH - 1:
            commit()
    if commit is not None:
        commit()
    return stats


def take_isrcs_from_files(conn: Any, *, should_stop: Optional[Callable[[], bool]] = None,
                          commit: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """Every song on disk takes the isrc of its file, as a scan does since. The
    match another one came with goes, so the right song gets looked for."""
    from core.library2.tag_cache import adopt_track_isrc, plausible_isrc
    stopped = should_stop or (lambda: False)
    stats: Dict[str, Any] = {"isrcs": 0, "albums": [], "stopped": False}
    last = done = 0
    while True:
        page = conn.execute(
            "SELECT t.id, t.isrc, (SELECT CASE WHEN json_valid(f.tags_json) THEN json_extract(f.tags_json,'$.isrc') END"
            "                        FROM lib2_track_files f"  # the one tag_cache.file_isrc reads
            "                       WHERE f.track_id=t.id AND COALESCE(f.file_state,'active')='active'"
            "                       ORDER BY COALESCE(f.is_primary,0) DESC, f.id LIMIT 1)"
            "  FROM lib2_tracks t WHERE t.id>? AND t.isrc<>'' ORDER BY t.id LIMIT ?", (last, PAGE)).fetchall()
        if not page or stopped():
            stats["stopped"] = bool(page)
            break
        last = int(page[-1][0])
        for track_id, code, own in page:
            own = plausible_isrc(own)
            if not own or plausible_isrc(code) == own:
                continue
            stats["isrcs"] += bool(_each(conn, f"song #{track_id}",
                                         lambda t=track_id, o=own: adopt_track_isrc(conn, t, o)))
            done += 1
            if commit is not None and done % BATCH == 0:
                commit()
    if commit is not None:
        commit()
    if stats["isrcs"]:
        logger.info("[Matches] %d songs had the isrc of another song, they have their file's now", stats["isrcs"])
    return stats


__all__ = ["hand_back_releases", "take_isrcs_from_files"]
