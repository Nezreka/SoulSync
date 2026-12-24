"""Whose release is it? The answer of the provider that lists it, stored.

A release belongs to the artist its provider names for it. A track's lead says
who sings the song and a file's album artist tag says what somebody once wrote
there, SoulSync's own guesses included; neither is asked while the provider
has an answer.

The answer counts for an album row only when it is about that row's release:

- the row carries the release's id, and its tracklist came from that id,
- both titles name the same release (a search by title can put a stranger's
  id on a row),
- the release is one of the artist the row is filed under: the answer names
  them, or the release's own tracklist credits a song the row holds to them
  ("Memories" by a cover act proves nothing about Maroon 5's). Under Various
  Artists, who are no artist, the song's own artist takes that place.

Stored as the ``release_credit`` snapshot of the album next to its
``tracklist`` one: the release's title and its credited artists, in order. An
answer without artists is stored too, and so is a person's word (``PERSON``).
:func:`ensure` is the only function here that asks a provider; everything else
reads.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from contextlib import closing
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.release_credit")

SCOPE = "release_credit"
#: the "provider" of what a person said: it outranks every other
PERSON = "user"
PARSER_VERSION = "release_credit_v1"
#: providers one pass may ask; the rest waits for the next one
MAX_LOOKUPS = 40


class HeldRelease(NamedTuple):
    """the provider's release an album row holds"""
    provider: str
    release_id: str
    tracks: List[Dict[str, Any]]


def held_release(conn: Any, album_id: int) -> Optional[HeldRelease]:
    """the release the album's tracklist came from, when the row still
    carries its id. a list found by a name search is no release of the row's"""
    from core.library2.completeness import _album_tracklist_context, _from_a_known_release_id
    from core.library2.provider_snapshots import get_latest_provider_snapshot
    snapshot = get_latest_provider_snapshot(
        conn, entity_type="album", entity_id=int(album_id), scope="tracklist")
    if snapshot is None or not isinstance(snapshot.payload, dict):
        return None
    tracks = [t for t in snapshot.payload.get("tracks") or [] if isinstance(t, dict)]
    context = _album_tracklist_context(conn, int(album_id))
    if not tracks or context is None or not _from_a_known_release_id(
            context[2], snapshot.provider, snapshot.provider_entity_id):
        return None
    return HeldRelease(snapshot.provider, str(snapshot.provider_entity_id), tracks)


def record(conn: Any, album_id: int, provider: str, release_id: Any, *, title: Any,
           artists: Iterable[Any] = (), asked: bool = True) -> None:
    """store what is known of the release: its title and credited artists
    (``{"name", "id"}``). ``asked=False``: a payload named the release by id
    without saying whose it is, so the provider still has to be asked. does
    not commit"""
    from core.library2.provider_snapshots import record_provider_snapshot
    credited = []
    for entry in artists or ():
        name = str((entry.get("name") if isinstance(entry, dict) else entry) or "").strip()
        if name and name.casefold() != "unknown artist":
            credited.append({"name": name, "id": str(
                (entry.get("id") if isinstance(entry, dict) else "") or "") or None})
    record_provider_snapshot(
        conn, provider=provider, entity_type="album", entity_id=int(album_id), scope=SCOPE,
        provider_entity_id=str(release_id), parser_version=PARSER_VERSION,
        payload={"title": str(title or ""), "artists": credited, "asked": bool(asked)},
        is_complete=bool(credited))


def _stored(conn: Any, album_id: int, provider: str, release_id: str) -> Optional[Dict[str, Any]]:
    from core.library2.provider_snapshots import get_provider_snapshot
    snapshot = get_provider_snapshot(
        conn, provider=provider, entity_type="album", entity_id=int(album_id), scope=SCOPE)
    if snapshot is None or str(snapshot.provider_entity_id) != str(release_id):
        return None
    return {**snapshot.payload, "fetched_at": snapshot.fetched_at}


def stored_credit(conn: Any, album_id: int, release: HeldRelease) -> Optional[Dict[str, Any]]:
    """the stored answer for the release the album holds, None when the
    provider has to be asked (again: an empty answer may have been an outage)"""
    from core.library2.provider_credits import EMPTY_RETRY_DAYS
    answer = _stored(conn, album_id, release.provider, release.release_id)
    if answer is None or not (answer.get("artists") or answer.get("asked")):
        return None
    if not answer["artists"]:
        asked_at = datetime.fromisoformat(answer["fetched_at"])
        if asked_at < datetime.now(timezone.utc) - timedelta(days=EMPTY_RETRY_DAYS):
            return None
    return answer


def said_by_a_person(conn: Any, album_id: int) -> bool:
    """somebody approved whose release it is: no healer files it elsewhere"""
    return _stored(conn, int(album_id), PERSON, PERSON) is not None


def vouched(conn: Any, album_id: int, name: Any) -> bool:
    """the album's artist ``name`` is a source's word: a person's, or the
    provider's for the release the row carries. Re-tag writes such an album
    artist over whatever the file says"""
    from core.imports.compilation import is_various_artists_name
    from core.library2.artist_merges import _same_name
    from core.library2.editions import album_release_ids

    def names(answer):
        return any(_same_name(str(name or ""), a["name"], ())
                   or is_various_artists_name(name) and is_various_artists_name(a["name"])
                   for a in answer.get("artists") or ())

    said = _stored(conn, int(album_id), PERSON, PERSON)
    if said is not None:
        return names(said)
    answers = conn.execute(
        "SELECT provider, provider_entity_id FROM library_provider_snapshots"
        " WHERE entity_type='album' AND entity_id=? AND scope=? AND is_complete=1",
        (int(album_id), SCOPE)).fetchall()
    if not answers:
        return False
    album = conn.execute("SELECT * FROM lib2_albums WHERE id=?", (int(album_id),)).fetchone()
    ids = album_release_ids(album)
    return any(ids.get(provider) == str(release_id) and _same_title(album["title"], answer.get("title"))
               and names(answer) for provider, release_id in answers
               if (answer := _stored(conn, int(album_id), provider, str(release_id))))


def _same_title(a: Any, b: Any) -> bool:
    from core.library2.importer import release_title_key
    return bool(release_title_key(a)) and release_title_key(a) == release_title_key(b)


def credited_to(name: str, aliases: Iterable[str], artists: Iterable[str]) -> bool:
    """is ``name`` one of the credited ``artists``, a guest inside a credit
    line included"""
    from core.library2.artist_merges import _same_name
    from core.matching.artist_credit import split_names
    return any(_same_name(name, other, aliases)
               for credit in artists for other in (credit, *split_names(credit)))


def leads_every_track(release: HeldRelease, name: str, aliases: Iterable[str] = ()) -> bool:
    """the release's own tracklist gives the artist every track: there is
    nothing to ask the provider"""
    from core.library2.artist_merges import _same_name
    return all(_same_name(name, (t.get("artists") or [name])[0], aliases) for t in release.tracks)


def _holds_their_song(conn: Any, album_id: int, release: HeldRelease, name: str,
                      aliases: Iterable[str]) -> bool:
    """the release credits a song the album holds (on disk, else at all) to
    the artist it is filed under. Various Artists sing nothing: there it is
    the song's own artist that has to agree"""
    from core.imports.compilation import is_various_artists_name
    from core.library2.artist_merges import _alias_names
    from core.library2.importer import dedup_title_key
    songs = [(dedup_title_key(r["title"]), r["on_disk"], (r["singer"] or r["track_artist"] or "",
                                                          _alias_names(r["aliases"])))
             for r in conn.execute(
        "SELECT t.title, t.track_artist, ar.name AS singer, ar.aliases,"
        " EXISTS(SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id"
        "  AND COALESCE(f.file_state,'active')='active') AS on_disk FROM lib2_tracks t"
        " LEFT JOIN lib2_track_artists ta ON ta.track_id=t.id AND ta.role='primary'"
        " LEFT JOIN lib2_artists ar ON ar.id=ta.artist_id WHERE t.album_id=?", (int(album_id),))]
    held = [song for song in songs if song[1]] or songs
    if not is_various_artists_name(name):
        held = [(title, on_disk, (name, aliases)) for title, on_disk, _singer in held]
    listed: Dict[str, List[str]] = {}
    for track in release.tracks:
        listed.setdefault(dedup_title_key(track.get("title")), []).extend(track.get("artists") or ())
    return any(who and credited_to(who, known_as, listed.get(title, ())) for title, _d, (who, known_as) in held)


def credited_artists(conn: Any, album: Any, release: HeldRelease, answer: Dict[str, Any],
                     aliases: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """the artists the provider names for the album's release, in order, or
    [] when it names none or the answer is about another release (see the
    module docstring). ``album``: id, title and artist_name (whose it is filed
    as now)"""
    if not answer.get("artists") or not _same_title(album["title"], answer.get("title")):
        return []
    name = str(album["artist_name"] or "")
    # named by the answer: a composer who sings none of the songs held
    theirs = credited_to(name, aliases, [a["name"] for a in answer["artists"]]) \
        or _holds_their_song(conn, album["id"], release, name, aliases)
    return list(answer["artists"]) if theirs else []


def owner_named(conn: Any, album_ids: Iterable[int]) -> tuple:
    """``(owner, waiting)`` for albums taken for pieces of one release: the
    artist the providers name first for it (``{"name", "id", "provider"}``),
    None when none does or they differ, and the albums whose provider has to
    be asked first (:func:`ensure`)"""
    from core.library2.artist_merges import _alias_names
    from core.text.normalize import credit_name_key
    named: Dict[str, Dict[str, Any]] = {}
    waiting = []
    for album_id in album_ids:
        album = conn.execute(
            "SELECT al.id, al.title, ar.name AS artist_name, ar.aliases FROM lib2_albums al"
            " JOIN lib2_artists ar ON ar.id=al.primary_artist_id WHERE al.id=?", (int(album_id),)).fetchone()
        release = held_release(conn, album_id) if album is not None else None
        if release is None:
            continue
        answer = stored_credit(conn, album_id, release)
        if answer is None:
            waiting.append(int(album_id))
            continue
        for first in credited_artists(conn, album, release, answer, _alias_names(album["aliases"]))[:1]:
            named.setdefault(credit_name_key(first["name"]) or first["name"],
                             {"name": first["name"], "id": first.get("id"), "provider": release.provider})
    return (next(iter(named.values())) if len(named) == 1 else None), waiting


def album_of_release(conn: Any, provider: Optional[str], release_id: Any, title: Any) -> Optional[int]:
    """the library's album for the provider's release, whoever it is filed
    under: a release is one album however many artists sing on it. only a row
    a payload named this release for, or whose tracklist came from it and
    credits its artist: an id a search by title left on a row proves nothing"""
    from core.library2.artist_merges import _alias_names
    from core.library2.provider_ids import indexed_provider_id_sql
    column = indexed_provider_id_sql(provider, alias="al") if provider and release_id else None
    if not column:
        return None
    for row in conn.execute(
            "SELECT al.id, al.title, ar.name AS artist_name, ar.aliases FROM lib2_albums al"
            f" JOIN lib2_artists ar ON ar.id=al.primary_artist_id WHERE {column}=? ORDER BY al.id",
            (str(release_id),)).fetchall():
        if not _same_title(row["title"], title):
            continue
        named = _stored(conn, row["id"], provider, str(release_id))
        if named and _same_title(named.get("title"), title):
            return int(row["id"])
        release = held_release(conn, row["id"])
        if release and (release.provider, release.release_id) == (provider, str(release_id)) \
                and _holds_their_song(conn, row["id"], release, row["artist_name"],
                                      _alias_names(row["aliases"])):
            return int(row["id"])
    return None


def _album_listing(conn: Any, title: Any, song: Any, singer: Any) -> Optional[int]:
    """the library's one album of that title with this song by this singer on
    its list: a release it knows from another provider"""
    from core.library2.importer import dedup_title_key
    found = {int(row["id"]) for row in conn.execute(
        "SELECT al.id, t.title, t.track_artist, ar.name FROM lib2_albums al JOIN lib2_tracks t ON t.album_id=al.id"
        " LEFT JOIN lib2_track_artists ta ON ta.track_id=t.id LEFT JOIN lib2_artists ar ON ar.id=ta.artist_id"
        " WHERE LOWER(al.title)=LOWER(?)", (str(title or ""),))
        if dedup_title_key(row["title"]) == dedup_title_key(song)
        and credited_to(str(singer or ""), (), filter(None, (row["name"], row["track_artist"])))}
    return found.pop() if len(found) == 1 else None


def known_release(conn: Any, provider: Optional[str], release_id: Any, title: Any,
                  song: Any = None, singer: Any = None) -> Optional[Dict[str, Any]]:
    """what the library knows of a release it holds, in a download's words:
    ``artists`` (a person's word, else the provider's stored one, else those
    the last download filed it under, else whose the album is), ``release_date``,
    ``total_tracks`` and ``album_type``. for the times the provider doesn't
    answer: an album that just came in has the rest only from that download.
    ``song`` and ``singer``: the song it is asked for. None when the release
    isn't here"""
    from core.library2.artist_merges import _same_name
    album_id = album_of_release(conn, provider, release_id, title)
    if album_id is None and song and singer:
        album_id = _album_listing(conn, title, song, singer)
    if album_id is None:
        return None
    album = conn.execute(
        "SELECT al.title, al.release_date, al.year, al.expected_track_count, al.album_type, al.album_type_known,"
        " CASE WHEN json_valid(al.filed_release) THEN al.filed_release END AS filed,"
        " ar.name AS artist_name FROM lib2_albums al JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE al.id=?", (album_id,)).fetchone()
    said = _stored(conn, album_id, PERSON, PERSON)
    if said is None:
        said = _stored(conn, album_id, str(provider), str(release_id))
        if said and not _same_title(said.get("title"), album["title"]):
            said = None
    artists = [{"name": a["name"], **({"id": a["id"]} if a.get("id") else {})}
               for a in (said or {}).get("artists") or ()]
    filed = json.loads(album["filed"] or "{}")
    if not artists and any(_same_name(name, album["artist_name"], ()) for name in filed.get("artists") or ()):
        artists = [{"name": name} for name in filed["artists"]]
    return {
        "artists": artists or [{"name": album["artist_name"]}],
        "release_date": str(album["release_date"] or album["year"] or filed.get("release_date") or ""),
        "total_tracks": int(album["expected_track_count"] or filed.get("total_tracks") or 0),
        "album_type": album["album_type"] if album["album_type_known"] else None,
    }


def album_with_song(conn: Any, provider: Optional[str], release_id: Any, track_id: Any,
                    artist_id: Any = None) -> Optional[int]:
    """the library's album that holds this very song: it carries the provider's
    id of the release and a track of it the provider's id of the song. two ids
    that agree need no title and no name, so a song asked for from another of
    its artists is the one already here. the album with the file first, then
    ``artist_id``'s own"""
    from core.library2.provider_ids import indexed_provider_id_sql
    if not (provider and release_id and track_id):
        return None
    album, track = (indexed_provider_id_sql(provider, alias=alias) for alias in ("al", "t"))
    if not album or not track:
        return None
    row = conn.execute(
        "SELECT al.id FROM lib2_albums al JOIN lib2_tracks t ON t.album_id=al.id"
        f" WHERE {album}=? AND {track}=? ORDER BY EXISTS(SELECT 1 FROM lib2_track_files f"
        "  WHERE f.track_id=t.id AND COALESCE(f.file_state,'active')='active') DESC,"
        " al.primary_artist_id IS ? DESC, al.id LIMIT 1",
        (str(release_id), str(track_id), artist_id)).fetchone()
    return int(row[0]) if row else None


def ask_again_at(answer: Dict[str, Any]) -> str:
    """when an answer that names nobody is asked for once more"""
    from core.library2.provider_credits import EMPTY_RETRY_DAYS
    return (datetime.fromisoformat(answer["fetched_at"])
            + timedelta(days=EMPTY_RETRY_DAYS)).isoformat(timespec="microseconds")


def refuses(provider: str) -> bool:
    """the provider takes no call now: paused after an outage
    (``core/outage``), or Spotify's ban for asking too much"""
    from core import outage
    if outage.blocked(provider):
        return True
    if provider != "spotify":
        return False
    from core.spotify_client import _is_globally_rate_limited
    return _is_globally_rate_limited()


def _unheard(provider: str) -> bool:
    """the call that brought nothing failed: that says nothing of the release"""
    from core import outage
    return bool(outage.get(provider).snapshot()["failures_in_a_row"]) or refuses(provider)


def ensure(database: Any, album_ids: Iterable[int], *, limit: int = MAX_LOOKUPS,
           lookup: Optional[Callable[[str, str], Optional[Dict[str, Any]]]] = None,
           should_stop: Optional[Callable[[], bool]] = None) -> int:
    """ask each album's provider whose release it holds and store the answer,
    at most ``limit`` of them. no transaction is open while a provider is
    asked. one that is down is not asked again in this pass, and its silence
    is not stored: "names nobody" hands the release to the files' tags.
    answers how many were stored"""
    from core.library2 import provider_credits
    if lookup is None:
        if not provider_credits.ONLINE_REFRESH:
            return 0
        from core.library2.album_versions import fetch_release_facts as lookup
    stored, down = 0, set()
    for album_id in list(album_ids)[:limit]:
        if should_stop is not None and should_stop():
            break
        try:
            with closing(database._get_connection()) as conn:
                release = held_release(conn, album_id)
                if release is None or stored_credit(conn, album_id, release) is not None:
                    continue
            if release.provider in down or refuses(release.provider):
                continue
            facts = lookup(release.provider, release.release_id) or {}
            if not facts and _unheard(release.provider):
                down.add(release.provider)
                continue
            with closing(database._get_connection()) as conn:
                record(conn, album_id, release.provider, release.release_id,
                       title=facts.get("title"), artists=facts.get("artists") or ())
                conn.commit()
            stored += 1
        except Exception as exc:  # noqa: BLE001 - one album's lookup never stops the rest
            logger.debug("release credit of album %s not stored: %s", album_id, exc)
    return stored


__all__ = ["HeldRelease", "MAX_LOOKUPS", "PERSON", "album_of_release", "album_with_song", "ask_again_at",
           "credited_artists", "credited_to", "ensure", "held_release", "leads_every_track", "owner_named",
           "record", "refuses", "said_by_a_person", "stored_credit", "vouched"]
