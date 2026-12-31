"""What the album and track batches of the Spotify and iTunes workers share: an
artist's releases against the library's albums, a release's songs against its
songs.

The id a row came with stays. A playlist import knows the very release, and the
batch looked it up by name again: when that release wasn't among the fifty it
was given, the album went to the closest name, and its songs, year and artists
after it (#3026). So a row with an id is refreshed by it, and only one without
an id is looked for by name.
"""

from __future__ import annotations

from contextlib import closing
from typing import Any, Dict, Iterable, List, Mapping, Optional

from core.library2.hand_back import refused_ids
from core.library2.ours import Ours, field
from core.library2.worker_support import MATCHED, honor_stored_match, stored_provider_id
from core.text.title_match import another_version
from core.worker_utils import album_current_id, bare_name, interruptible_sleep, pick_album_match
from utils.logging_config import get_logger

logger = get_logger("library2.batch_match")


def _by_id(records: Iterable[Any], its_id: Any) -> Any:
    return next((record for record in records if str(field(record, "id") or "") == str(its_id)), None)


def _refresh(worker: Any, service: str, kind: str, row_id: Any, ours: Ours) -> str:
    """ask for the release or song by the id the row has. a request of its own,
    so it takes the pause between two of them"""
    fetch = getattr(worker, f"_{kind}_by_id", None) or getattr(
        worker.client, "get_album" if kind == "album" else "get_track_details")
    state = honor_stored_match(
        worker.db, entity_type=kind, entity_id=row_id, service=service, fetch=fetch,
        on_match=getattr(worker, f"_refresh_{kind}_via_stored_id"), log_prefix=service, ours=ours)
    interruptible_sleep(worker._stop_event, getattr(worker, "inter_item_sleep", 0))
    return state


def _stopped(worker: Any) -> bool:
    """what is left stays due, and the batch is offered again"""
    if worker._stop_event is not None and worker._stop_event.is_set():
        return True
    limited = getattr(worker.client, "is_rate_limited", None)
    return bool(callable(limited) and limited() is True)


def match_albums(worker: Any, service: str, db_albums: List[Mapping[str, Any]], releases: List[Any]) -> int:
    """find each library album among the artist's ``releases``. how many it did"""
    matched = 0
    db = getattr(worker, "db", None)
    for row in db_albums:
        album_id, title = row["id"], row["title"]
        release, ours = None, None
        carried = album_current_id(db, album_id, service)
        if carried and str(carried) not in refused_ids(db, "album", album_id, service):
            release = _by_id(releases, carried)
            if release is None:
                if _stopped(worker):
                    break
                ours = Ours.album(db, album_id, service, songs=worker._tracklist)
                state = _refresh(worker, service, "album", album_id, ours)
                if state:
                    worker.stats["matched" if state == MATCHED else "errors"] += 1
                    matched += state == MATCHED
                    continue
        if release is None:
            refused = refused_ids(db, "album", album_id, service)

            def holds_the_songs(candidate: Any, album_id: Any = album_id, ours: Optional[Ours] = ours) -> bool:
                ours = ours or Ours.album(db, album_id, service, songs=worker._tracklist)
                return ours.holds_our_songs(candidate)

            release = pick_album_match(
                title, [one for one in releases if str(one.id) not in refused],
                worker._name_similarity, worker.name_similarity_threshold,
                holds_the_songs=holds_the_songs if db is not None else None)
        if release is not None:
            worker._update_album(album_id, release)
            worker.stats["matched"] += 1
            matched += 1
            logger.info("%s: matched album '%s' -> %s", service, title, release.id)
        else:
            worker._mark_status("album", album_id, "not_found")
            worker.stats["not_found"] += 1
        interruptible_sleep(worker._stop_event, worker.batch_inter_item_sleep)
    return matched


def _song_for(worker: Any, title: str, songs: List[Dict[str, Any]], ours: Ours) -> Optional[Dict[str, Any]]:
    """the library's song on its album's release"""
    song = ours.on_its_album(title, lambda name: worker._name_matches(title, name))
    if song is not None:
        return song
    # the very name at the same place, and no telling whether it's as long
    disc, number = ours.its_place()
    return next((song for song in songs if number and song.get("track_number") == number
                 and (song.get("disc_number") or 1) == disc
                 and bare_name(song.get("name") or "") == bare_name(title)
                 and worker._name_matches(title, song.get("name") or "")
                 and not another_version(title, song.get("name") or "")
                 and not ours.refuses(song)), None)


def match_tracks(worker: Any, service: str, db_tracks: List[Mapping[str, Any]],
                 songs: List[Dict[str, Any]]) -> int:
    """find each library song among the ``songs`` of its album's release. how
    many it did"""
    matched = 0
    for row in db_tracks:
        track_id, title = row["id"], row["title"]
        with closing(worker.db._get_connection()) as conn:
            carried = stored_provider_id(conn, "track", track_id, service)
        ours = Ours.song(worker.db, track_id, service, songs=lambda _release: songs)
        song = _by_id(songs, carried) if carried else None
        if carried and song is None:
            if _stopped(worker):
                break
            state = _refresh(worker, service, "track", track_id, ours)
            if state:
                worker.stats["matched" if state == MATCHED else "errors"] += 1
                matched += state == MATCHED
                continue
        song = song or _song_for(worker, title, songs, ours)
        if song is not None:
            worker._update_track(track_id, song)
            worker.stats["matched"] += 1
            matched += 1
            logger.info("%s: matched track '%s' -> %s", service, title, song.get("id"))
        else:
            worker._mark_status("track", track_id, "not_found")
            worker.stats["not_found"] += 1
        interruptible_sleep(worker._stop_event, worker.batch_inter_item_sleep)
    return matched


__all__ = ["match_albums", "match_tracks"]
