"""Metadata that contradicts what is on disk: find it, and put it right.

Three questions about what is there, each asked of the kernel that also guards
the writers, so nothing is reported that a refresh of today would still write:

* ``look_at_song``: is what a source is matched to the recording on disk
  (``whose.its_recording``)? does the song still carry that stranger's title
  or length?
* ``look_at_album``: did its title become another release's, or its year a
  later one (``version_words.renames``, ``album_facts.takes_date``)? the
  history says what was there before.
* ``mass_changes``: did one run replace a great many titles, lengths and dates
  at once? whatever each of them says by itself, that is worth a look.

And one about whom to ask: ``ask_for_artists`` sends the artists whose page at a
source nothing speaks for, or something speaks against, back to that source's
worker, and the ones whose page was never read (``artist_page_reads``). Which
page is theirs is decided there (``artist_page_search``).

It reads the catalogue, the stored file tags, what each source said
(``whose.answers``) and the history. It asks no source and opens no file. What is
put right is put right in the catalogue, the files are Re-tag's and
Reorganize's. A value that comes back is a rollback in the history, so the next
refresh does not write the same thing again.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional

from core.library2 import field_history
from core.library2.whose import HeldSong, answers, held_song, its_recording, number, vouches
from core.matching.recording_length import same_length
from utils.logging_config import get_logger

logger = get_logger("library2.integrity")

#: what a song or release is, not what is said about it. a run that replaces
#: hundreds of these did not enrich the library, it rewrote it
WHAT_IT_IS = ("title", "duration", "track_number", "disc_number", "year", "release_date", "album_type")

#: fewer than this in one run is a day's work
MASS = 100


# ── an artist ────────────────────────────────────────────────────────────────

#: so many artists wait at a source at once because of this. a worker takes the
#: artists first, and Spotify's has 500 questions a day: a big library that sent
#: all of its artists would get nothing else from it for two weeks
AT_ONCE, AT_ONCE_SPOTIFY = 500, 100


def ask_for_artists(conn: Any, artist_ids: Iterable[int], stop: Callable[[], bool] = lambda: False) -> int:
    """have the pages looked at that may be a namesake's, and the ones nobody
    has read: first the ones a song speaks against, then the ones with the
    picture the person would rather have, then the ones not asked for the
    longest. the rest is for the next runs. does not commit"""
    from core.library2.artist_credit_gate import worker_credit_ready_sql
    from core.library2.artist_page_reads import unread
    from core.library2.artist_pictures import picture_order
    from core.library2.locks import unlocked_sql
    from core.library2.whose_artist import doubts
    from core.library2.worker_support import ask_again
    found: Dict[str, List[Any]] = {}
    order = picture_order()
    # one no worker ever gets would hold a place for good
    theirs = (f"SELECT 1 FROM lib2_artists e WHERE e.id=? AND {worker_credit_ready_sql('artist')}"
              f" AND {unlocked_sql('artist', 'e', 'metadata')}")
    for artist_id in artist_ids:
        if stop():
            return 0
        if not conn.execute(theirs, (artist_id,)).fetchone():
            continue
        # 0: a song is against it, 1: a better picture, 2: whenever it's their turn
        why = {service: 0 if against else 2 for service, against in doubts(conn, artist_id).items()}
        for service, better in unread(conn, artist_id, order).items():
            why[service] = min(why.get(service, 2), 1 if better else 2)
        for service, first in why.items():
            asked = conn.execute("SELECT last_attempted_at FROM lib2_provider_attempts WHERE entity_type='artist'"
                                 " AND entity_id=? AND service=?", (artist_id, service)).fetchone()
            found.setdefault(service, []).append((asked is not None, first, asked and str(asked[0]), artist_id))
    sent = set()
    for service, artists in found.items():
        # the ones that wait already come first, and take their place
        for asked, _first, _when, artist_id in sorted(artists, key=lambda one: (one[0], one[1], one[2] or "", one[3]))[
                :AT_ONCE_SPOTIFY if service == "spotify" else AT_ONCE]:
            if asked:
                ask_again(conn, "artist", artist_id, service)
                sent.add(artist_id)
    return len(sent)


# ── a song ───────────────────────────────────────────────────────────────────

def _strangers(conn: Any, held: HeldSong, track_id: int, claims: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """the sources whose match is another recording, with ``stored``: the match
    is still there, and nobody chose it by hand"""
    from core.library2.hand_back import chosen_by_hand
    from core.library2.tag_cache import plausible_isrc
    from core.library2.worker_support import stored_provider_ids
    found, stored = [], stored_provider_ids(conn, "track", track_id)
    for service, claim in claims.items():
        if not isinstance(claim, dict) or not (claim.get("title") or claim.get("duration_ms")):
            continue
        if its_recording(held, claim.get("title"), plausible_isrc(claim.get("isrc")),
                         claim.get("duration_ms")) is not False:
            continue
        its_id = str(claim.get("provider_entity_id") or "")
        found.append({"service": service, "id": its_id, "title": claim.get("title"),
                      "duration_ms": number(claim.get("duration_ms")) or None,
                      "stored": bool(its_id) and stored(service) == its_id
                      and not chosen_by_hand(conn, "track", track_id, service)})
    return found


def _title_before(conn: Any, track_id: int, now: str, length: int, claims: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """the change that gave the song another name. one the scan made from the
    file (``title_heals``) is on record and meant, unless that name had been
    taken back before. a match made by hand names the song, and one stays that
    a source with the file's length calls it by, while none with it has the old
    name"""
    from core.library2.hand_back import chosen_by_hand
    from core.library2.version_words import drops_version_qualifier, renames
    if (conn.execute("SELECT 1 FROM lib2_title_heals WHERE track_id=?", (track_id,)).fetchone()
            and not field_history.refused(conn, "track", track_id, "title", now)):
        return None
    back = field_history.revert(conn, entity=("track", track_id), fields=["title"], dry_run=True,
                                only=lambda change: renames(change["before"], change["after"]))
    change = next((change for change in back["reverted"] if change["after"] == now), None)
    if change and any(not renames(now, claim["title"]) and chosen_by_hand(conn, "track", track_id, service)
                      for service, claim in claims.items() if isinstance(claim, dict) and claim.get("title")):
        return None
    if change is None or drops_version_qualifier(change["before"], now):
        return change
    fits = [claim["title"] for claim in claims.values() if isinstance(claim, dict) and claim.get("title")
            and same_length(claim.get("duration_ms"), length)]
    is_now, was = (any(not renames(name, title) for title in fits) for name in (now, change["before"]))
    return None if is_now and not was else change


def look_at_song(conn: Any, track_id: int) -> Optional[Dict[str, Any]]:
    """what of this song is another recording's, None when nothing is.

    ``strangers`` are the matches to take off. ``title`` and ``duration`` are
    ``{"now", "was", "from"}``, there only when they need putting right."""
    from core.library2.version_words import names_another_version
    held = held_song(conn, track_id)
    if held is None or not held.title:
        return None
    now, length = conn.execute("SELECT title, duration FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()
    now, length = str(now or ""), number(length)
    claims = answers(conn, track_id)
    before = _title_before(conn, track_id, now, held.length, claims)
    if before and held.title == now:
        # a re-tag wrote the wrong name into the file, and the isrc that came
        # with it: neither vouches for anybody
        held = held._replace(title=before["before"], codes=frozenset())
        held = held._replace(vouched=any(vouches(held, claim) for claim in claims.values()))
    strangers = _strangers(conn, held, track_id, claims)
    found: Dict[str, Any] = {"track_id": int(track_id), "strangers": [s for s in strangers if s.pop("stored")]}

    if before:
        found["title"] = {"now": now, "was": before["before"], "from": "history", "change_id": before["id"]}
    elif its_recording(held, now, None, held.length) is False or (
            any(s["title"] == now for s in strangers) and names_another_version(held.title, now)):
        found["title"] = {"now": now, "was": held.title, "from": "file"}

    if held.vouched and same_length(length, held.length) is False:
        found["duration"] = {"now": length, "was": held.length, "from": "file"}
    for field in ("title", "duration"):
        # somebody took this very heal back again
        if field in found and field_history.refused(conn, "track", track_id, field, found[field]["was"]):
            del found[field]
    return found if found["strangers"] or "title" in found or "duration" in found else None


def songs(conn: Any, track_ids: Optional[List[int]] = None) -> List[int]:
    """the songs that can be looked at: those with a file"""
    rows = conn.execute("SELECT DISTINCT track_id FROM lib2_track_files"
                        " WHERE COALESCE(file_state,'active')='active' AND track_id IS NOT NULL ORDER BY track_id")
    wanted = None if track_ids is None else {int(i) for i in track_ids}
    return [int(row[0]) for row in rows if wanted is None or int(row[0]) in wanted]


def put_song_right(conn: Any, track_id: int, seen: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """take the strangers' matches off and give the song its own title and
    length back. does not commit. None when there is nothing to do any more.
    ``seen``: what somebody approved; a title that would become another one
    than they saw raises ``ValueError``"""
    from core.library2.hand_back import hand_back_song
    found = look_at_song(conn, track_id)
    if found is None:
        return None
    title, duration = found.get("title"), found.get("duration")
    if seen is not None and title and (seen.get("title") or {}).get("was") != title["was"]:
        raise ValueError("The song has changed since this was found. Run the check again")
    said = answers(conn, track_id)
    for stranger in found["strangers"]:
        hand_back_song(conn, track_id, stranger["service"], said.get(stranger["service"]))
    if title:
        _back_to(conn, "track", track_id, "title", title)
    if duration:
        _back_to(conn, "track", track_id, "duration", duration)
    return found


def _back_to(conn: Any, kind: str, entity_id: int, field: str, change: Mapping[str, Any]) -> None:
    """what the history has, or the file's own value"""
    if change.get("change_id"):
        field_history.revert(conn, entity=(kind, entity_id), fields=[field])
    else:
        field_history.put_right(conn, kind, entity_id, field, change["was"])


# ── an album ─────────────────────────────────────────────────────────────────

def _broke_a_rule(change: Mapping[str, Any]) -> bool:
    """a change no refresh of today would make"""
    from core.library2.album_facts import takes_date
    from core.library2.version_words import renames
    before, after = str(change["before"] or ""), str(change["after"] or "")
    if change["field"] == "title":
        return renames(before, after)
    return bool(after) and after[:4] > before[:4] and not takes_date(before, None, None, after)


def _its_name_now(conn: Any, album_id: int, change: Mapping[str, Any]) -> bool:
    """somebody picked the release, or the new title is a song's on disk and the
    old one was none's"""
    from core.library2.hand_back import chosen_by_hand
    from core.library2.version_words import renames
    from core.library2.whose import json_object
    ids = conn.execute("SELECT external_ids FROM lib2_albums WHERE id=?", (album_id,)).fetchone()[0]
    if any(chosen_by_hand(conn, "album", album_id, service) for service in {*json_object(ids), "spotify", "musicbrainz"}):
        return True
    songs = [str(title or "") for (title,) in conn.execute(
        "SELECT DISTINCT t.title FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id"
        " WHERE t.album_id=? AND COALESCE(f.file_state,'active')='active'", (album_id,)) if title]
    is_now, was = (any(not renames(change[side], song) for song in songs) for side in ("after", "before"))
    return is_now and not was


def look_at_album(conn: Any, album_id: int) -> Optional[Dict[str, Any]]:
    """the album's title or date became another release's: ``changes``, each
    ``{"field", "now", "was"}``, from the history. one somebody pinned to a
    release is that release"""
    row = conn.execute("SELECT canonical_locked FROM lib2_albums WHERE id=?", (album_id,)).fetchone()
    if row is None or row[0]:
        return None
    back = field_history.revert(conn, entity=("album", album_id), fields=["title", "year", "release_date"],
                                dry_run=True)
    changes = [{"field": c["field"], "now": c["after"], "was": c["before"], "source": c["source"]}
               for c in back["reverted"] if c["field"] != "date_source" and _broke_a_rule(c)
               and not (c["field"] == "title" and _its_name_now(conn, album_id, c))]
    return {"album_id": int(album_id), "changes": changes} if changes else None


def albums(conn: Any) -> List[int]:
    """the albums with a song on disk whose title or date has ever changed"""
    return [int(row[0]) for row in conn.execute(
        "SELECT DISTINCT h.entity_id FROM lib2_field_history h WHERE h.entity_type='album'"
        "   AND h.field IN ('title','year','release_date') AND COALESCE(h.old_value,'')<>''"
        "   AND EXISTS(SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id"
        "               WHERE t.album_id=h.entity_id AND COALESCE(f.file_state,'active')='active')"
        " ORDER BY h.entity_id")]


def put_album_right(conn: Any, album_id: int, seen: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """does not commit. ``seen`` as for ``put_song_right``"""
    found = look_at_album(conn, album_id)
    if found is None:
        return None
    if seen is not None and {c["field"]: c["was"] for c in seen.get("changes") or []} != \
            {c["field"]: c["was"] for c in found["changes"]}:
        raise ValueError("The album has changed since this was found. Run the check again")
    done = field_history.revert(conn, entity=("album", album_id), fields=[c["field"] for c in found["changes"]])
    return {**found, "tracks": done["tracks"]}


# ── a run ────────────────────────────────────────────────────────────────────

def _replaced(change: Mapping[str, Any]) -> bool:
    return change["field"] in WHAT_IT_IS and change["before"] not in (None, "")


def mass_changes(conn: Any, *, least: int = MASS) -> Iterator[Dict[str, Any]]:
    """the runs that still stand and replaced at least ``least`` values that
    say what a song or release is. one that somebody started to put things
    right is no such run, nor is the time before the history"""
    for run in field_history.runs(conn, least=least):
        if str(run["run_id"]).startswith(("backup:", "bulk-fix:", "finding:", "rollback:")):
            continue
        if sum(f["changes"] for f in run["fields"] if f["field"] in WHAT_IT_IS) < least:
            continue
        back = field_history.revert(conn, run_id=run["run_id"], fields=WHAT_IT_IS, only=_replaced, dry_run=True)
        count: Dict[str, int] = {}
        for change in back["reverted"]:
            name = f"{change['entity_type']} {change['field']}"
            count[name] = count.get(name, 0) + 1
        if sum(count.values()) >= least:
            yield {"run_id": run["run_id"], "writer": run["writer"], "started_at": run["started_at"],
                   "ended_at": run["ended_at"], "replaced": count, "examples": [
                       {key: c[key] for key in ("entity_type", "entity_id", "field", "before", "after", "source")}
                       for c in back["reverted"][:25]]}


def take_run_back(conn: Any, run_id: str) -> Dict[str, Any]:
    """what the run replaced of ``WHAT_IT_IS``. what it filled in stays. does
    not commit"""
    return field_history.revert(conn, run_id=run_id, fields=WHAT_IT_IS, only=_replaced)


__all__ = ["MASS", "WHAT_IT_IS", "albums", "ask_for_artists", "look_at_album", "look_at_song", "mass_changes", "put_album_right",
           "put_song_right", "songs", "take_run_back"]
