"""Once, at a start: who is who in a library an older SoulSync filled (#2974).

``take_strangers_off``: the MusicBrainz search by name gave thousands of
artists the id of somebody else ("Lucky White" the one of Barry White), and
his other names with it. The rule for new matches is ``musicbrainz_identity``;
this holds the stored ones to it. No network: the search's own answers are
still in its cache. Only what that search wrote is looked at. An id from a
file's tag or set by hand stays, so does a locked artist.

``put_acts_together``: up to 3.6 a credit was split at every "&" and comma, so
"Tyler, The Creator" became Tyler and The Creator. The act itself was kept as
an alias of its first half, and his 27 albums stood under a "Tyler" nobody
knows.

Both only touch the catalogue. No file is moved or written: the songs whose
artist changed wait for a findings-only Re-tag and Reorganize.
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from core.library2 import musicbrainz_identity as identity
from core.library2.artist_id_names import _fold, names_agree, stored_id_names
from core.library2.sql_util import is_lock_error, one_change
from utils.logging_config import get_logger

logger = get_logger("library2.artist_identity_repair")

#: writes between two commits, so nobody waits for the lock for long
BATCH = 100


def _json(raw: Any, kind: type) -> Any:
    try:
        value = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        value = None
    return value if isinstance(value, kind) else kind()


def _names(raw: Any) -> List[str]:
    return [name for name in _json(raw, list) if isinstance(name, str) and name.strip()]


def _marks(values: Iterable[Any]) -> str:
    return ",".join("?" for _ in values)


def _chunks(values: Iterable[Any], size: int = 400) -> Iterable[List[Any]]:
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _each(conn: Any, what: str, work: Callable[[], Any]) -> Any:
    """one artist, whole or not at all: a failure leaves this one as it was. A
    lock that doesn't open is no failure of this one: it ends the repair, which
    goes on at the next start"""
    try:
        with one_change(conn):
            return work()
    except Exception as exc:  # noqa: BLE001 - the rest go on
        if is_lock_error(exc):
            raise
        logger.warning("%s left as it was: %s", what, exc)
        return None


# --- ids that are somebody else's --------------------------------------------

def _found_by_name(conn: Any, held: Set[str]) -> Dict[str, List[Tuple[str, str, List[str], List[str]]]]:
    """``{id: [(the name searched, the record's own name, its other names, the
    ones they perform under)]}`` for every name search that led to one of these ids"""
    found: Dict[str, List[Tuple[str, str, List[str], List[str]]]] = {}
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'musicbrainz_cache'").fetchone():
        return found
    for kind, searched, mbid, raw in conn.execute(
            "SELECT entity_type, entity_name, musicbrainz_id, metadata_json FROM musicbrainz_cache "
            "WHERE entity_type IN ('artist', 'artist_aliases') AND COALESCE(musicbrainz_id, '') <> ''"):
        if mbid not in held:
            continue
        record = _json(raw, dict)
        performs_as = identity.performing_names(record)
        if kind == "artist":
            own, others = str(record.get("name") or ""), identity.other_names(record)
        elif record.get("resolved"):
            # just the names, the record's own first. a list older than that
            # mark may lack it
            names = [name for name in record.get("aliases") or [] if isinstance(name, str)]
            own, others = (names or [""])[0], names[1:]
        else:
            continue
        if record.get(identity.BY_ALBUM) or record.get(identity.CHECKED):
            performs_as = [*performs_as, str(searched or "")]   # the rule let it through: it answers
        found.setdefault(mbid, []).append((_fold(searched), own, others, performs_as))
    return found


def _proven_by_an_album(conn: Any, doubtful: Dict[int, str]) -> Set[int]:
    """of these artists, the ones with an album here whose MusicBrainz release
    is credited to the very id"""
    releases: Dict[str, Set[int]] = {}
    for chunk in _chunks(doubtful):
        for artist_id, release_id in conn.execute(
                "SELECT primary_artist_id, musicbrainz_id FROM lib2_albums "
                f"WHERE primary_artist_id IN ({_marks(chunk)}) AND COALESCE(musicbrainz_id, '') <> ''", chunk):
            releases.setdefault(str(release_id), set()).add(int(artist_id))
    proven: Set[int] = set()
    if releases:
        for release_id, raw in conn.execute(
                "SELECT musicbrainz_id, metadata_json FROM musicbrainz_cache "
                "WHERE entity_type = 'release' AND COALESCE(musicbrainz_id, '') <> ''"):
            for artist_id in releases.get(release_id, ()):
                credit = _json(raw, dict).get("artist-credit") or []
                if any(isinstance(part, dict) and (part.get("artist") or {}).get("id") == doubtful[artist_id]
                       for part in credit):
                    proven.add(artist_id)
    return proven


def _settled_by_hand(conn: Any) -> Set[int]:
    return {int(row[0]) for row in conn.execute(
        "SELECT entity_id FROM lib2_provider_attempts WHERE entity_type = 'artist' "
        "AND service = 'musicbrainz' AND (status = 'manual' OR detail = 'manual match')")}


def _strangers(conn: Any, stopped: Callable[[], bool] = lambda: False
               ) -> Optional[List[Tuple[int, str, str, str, List[str]]]]:
    """``[(artist id, name, the id, whose it is, their other names)]``, None
    when it was stopped"""
    rows = conn.execute(
        "SELECT id, name, musicbrainz_id, aliases FROM lib2_artists "
        "WHERE COALESCE(musicbrainz_id, '') <> '' AND COALESCE(name, '') <> ''").fetchall()
    found = _found_by_name(conn, {row[2] for row in rows})
    by_hand = _settled_by_hand(conn)
    wrong, doubtful = [], {}
    for step, (artist_id, name, mbid, aliases) in enumerate(rows):
        if step % 500 == 0 and stopped():
            return None
        answers = found.get(mbid) or []
        if artist_id in by_hand or _fold(name) not in {answer[0] for answer in answers}:
            continue
        own = next((answer[1] for answer in answers if answer[1]), "")
        others = list(dict.fromkeys(
            [*_names(aliases), *(n for _s, o, names, _p in answers for n in (o, *names) if n)]))
        performs_as = [n for answer in answers for n in answer[3]]
        if not own or identity.may_be(name, own, others, performs_as):
            continue
        if identity.how_it_answers(name, own, others, performs_as) == identity.CLOSE:
            doubtful[int(artist_id)] = mbid
        wrong.append((int(artist_id), name, mbid, own, others))
    proven = _proven_by_an_album(conn, doubtful)
    return [row for row in wrong if row[0] not in proven]


def _undo_links(conn: Any, artist_id: int, name: str, own: str, others: List[str]) -> List[int]:
    """the artists linked to this one because they bear one of the stranger's
    names. An act linked to a part of itself is ``put_acts_together``'s: without
    the link it can't tell whose songs these are"""
    from core.library2.artist_aliases import unlink_artist_alias
    from core.library2.dedup_repair import _shares_strong_ids
    columns = "id, name, spotify_id, musicbrainz_id, external_ids"
    main = conn.execute(f"SELECT {columns} FROM lib2_artists WHERE id = ?", (artist_id,)).fetchone()
    theirs = {_fold(name) for name in (own, *others)}
    undone = []
    for row in conn.execute(
            f"SELECT {columns} FROM lib2_artists WHERE canonical_artist_id = ? "
            "AND COALESCE(files_under_main, 0) = 0", (artist_id,)).fetchall():
        if _fold(row["name"]) not in theirs or names_agree(row["name"], name) \
                or _shares_strong_ids(main, row, needed=1) or _pieces(row["name"], name):
            continue
        unlink_artist_alias(conn, int(row["id"]))
        undone.append(int(row["id"]))
        logger.info("[Artist Id] %r is no other name of %r any more", row["name"], name)
    return undone


def _ask_the_owners_again(conn: Any, names: Iterable[str]) -> int:
    """the real ones were told their id is taken"""
    asked = 0
    for chunk in _chunks({_fold(name) for name in names if name} - {""}):
        asked += max(conn.execute(
            "DELETE FROM lib2_provider_attempts WHERE entity_type = 'artist' AND service = 'musicbrainz' "
            "AND COALESCE(status, '') NOT IN ('manual', 'matched') AND entity_id IN ("
            f"SELECT id FROM lib2_artists WHERE name_key IN ({_marks(chunk)}) "
            "AND COALESCE(musicbrainz_id, '') = '')", chunk).rowcount or 0, 0)
    return asked


def take_strangers_off(conn: Any, *, should_stop: Optional[Callable[[], bool]] = None,
                       commit: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """Take a MusicBrainz id the name search found back off an artist its
    record doesn't answer to, with the other names that came along and the
    links made by them. The artist goes back to the queue, and so does the one
    the id belongs to. ``albums``: the ones filed under them, to be looked at
    again. A stopped run keeps what it did and says ``stopped``."""
    from core.library2 import locks
    from core.library2.match_status import set_library_v2_match

    stopped = should_stop or (lambda: False)
    stats: Dict[str, Any] = {"ids": 0, "links": 0, "asked_again": 0, "albums": [], "stopped": False}
    healed: List[Tuple[int, str]] = []

    def clear(artist_id: int, name: str, mbid: str, own: str, others: List[str]) -> List[int]:
        set_library_v2_match(conn, "artist", artist_id, "musicbrainz", None,
                             actor="artist identity repair", ask_again=True)
        conn.execute("UPDATE lib2_artists SET aliases = '[]' WHERE id = ?", (artist_id,))
        return _undo_links(conn, artist_id, name, own, others)

    strangers = _strangers(conn, stopped)
    stats["stopped"] = strangers is None
    for done, (artist_id, name, mbid, own, others) in enumerate(strangers or []):
        if stopped():
            stats["stopped"] = True
            break
        if locks.blocks_entity("artist", artist_id, "metadata", "MusicBrainz id check", conn=conn):
            continue
        links = _each(conn, f"artist #{artist_id}", lambda a=(artist_id, name, mbid, own, others): clear(*a))
        if links is None:
            continue
        stats["ids"] += 1
        stats["links"] += len(links)
        healed.append((artist_id, own))
        logger.info("[Artist Id] took musicbrainz id %s off %r (#%s): it is %r", mbid, name, artist_id, own)
        if commit is not None and done % BATCH == BATCH - 1:
            commit()
    stats["asked_again"] = _ask_the_owners_again(conn, (own for _id, own in healed))
    for chunk in _chunks(artist_id for artist_id, _own in healed):
        stats["albums"] += [int(row[0]) for row in conn.execute(
            "SELECT DISTINCT t.album_id FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id "
            f"JOIN lib2_track_files f ON f.track_id = t.id WHERE al.primary_artist_id IN ({_marks(chunk)})",
            chunk)]
    if commit is not None:
        commit()
    if healed:
        from core.imports.library_names import clear_cache
        clear_cache()
    return stats


def take_joined_ids_off(conn: Any, *, should_stop: Optional[Callable[[], bool]] = None,
                        commit: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """Take "id, id" off an artist: the ids of everybody on one song, stored
    as if they were theirs (129 artists on one library). MusicBrainz knows
    nobody by that, and MetaSync turned a whole profile down over it. Which of
    them is theirs isn't written anywhere, so they go back to the queue and
    are asked for by name."""
    from core.library2.match_status import set_library_v2_match
    from core.library2.provider_ids import one_mbid

    stopped = should_stop or (lambda: False)
    stats: Dict[str, Any] = {"ids": 0, "stopped": False, "albums": []}
    rows = [row for row in conn.execute(
        "SELECT id, musicbrainz_id FROM lib2_artists WHERE musicbrainz_id LIKE '%,%' "
        "OR musicbrainz_id LIKE '%;%' OR musicbrainz_id LIKE '%/%'").fetchall()
        if not one_mbid(row[1])]
    for done, (artist_id, _joined) in enumerate(rows):
        if stopped():
            stats["stopped"] = True
            break
        cleared = _each(conn, f"artist #{artist_id}", lambda a=artist_id: set_library_v2_match(
            conn, "artist", a, "musicbrainz", None, actor="artist identity repair", ask_again=True) or True)
        stats["ids"] += bool(cleared)
        if commit is not None and done % BATCH == BATCH - 1:
            commit()
    if not stats["stopped"]:
        # the watchlist keeps a copy, the next sync fills it in again
        with contextlib.suppress(sqlite3.OperationalError):     # a library without one
            conn.execute("UPDATE watchlist_artists SET musicbrainz_artist_id = NULL "
                         "WHERE musicbrainz_artist_id LIKE '%,%'")
    if commit is not None:
        commit()
    if stats["ids"]:
        logger.info("[Artist Id] took several musicbrainz ids in one off %d artists", stats["ids"])
    return stats


# --- an album's id on its artist ---------------------------------------------

#: services where an artist and an album of theirs never have the same id. at
#: Amazon and Last.fm an id is a name, and a debut is often called like the band
_NUMBERED = ("spotify", "musicbrainz", "deezer", "itunes", "tidal", "qobuz", "discogs", "jiosaavn")


def _ids_of(raw: Any, **columns: Any) -> Dict[str, str]:
    ids = {str(key).lower(): str(value).strip().lower() for key, value in _json(raw, dict).items() if value}
    ids.update({key: str(value).strip().lower() for key, value in columns.items() if value})
    return ids


def _album_ids_on_artists(conn: Any) -> Dict[int, Tuple[str, Dict[str, str]]]:
    """``{artist id: (name, {service: the id that is an album's})}``"""
    from core.library2.identity_history import is_a_releases_id
    found: Dict[int, Tuple[str, Dict[str, str]]] = {}
    mine: Tuple[Optional[int], Dict[str, str]] = (None, {})
    for artist_id, name, spotify, mbid, raw, *theirs in conn.execute(
            "SELECT a.id, a.name, a.spotify_id, a.musicbrainz_id, a.external_ids, al.spotify_id, "
            "al.musicbrainz_id, al.musicbrainz_release_group_id, al.external_ids "
            "FROM lib2_artists a JOIN lib2_albums al ON al.primary_artist_id = a.id ORDER BY a.id"):
        if mine[0] != artist_id:
            mine = (artist_id, _ids_of(raw, spotify=spotify, musicbrainz=mbid))
        album = _ids_of(theirs[3], spotify=theirs[0], musicbrainz=theirs[1])
        for service in _NUMBERED:
            held = mine[1].get(service)
            if held and (held == album.get(service)
                         or (service == "musicbrainz" and held == str(theirs[2] or "").strip().lower())):
                found.setdefault(int(artist_id), (str(name or ""), {}))[1][service] = held
    # the album can be gone since, or stand under somebody else: MusicBrainz'
    # ids are nobody else's either way
    for artist_id, name, mbid in conn.execute(
            "SELECT a.id, a.name, a.musicbrainz_id FROM lib2_artists a WHERE COALESCE(a.musicbrainz_id, '') <> '' "
            "AND EXISTS(SELECT 1 FROM lib2_external_id_history h WHERE h.namespace = 'musicbrainz' "
            "AND h.new_value = a.musicbrainz_id AND h.entity_type IN ('release_group', 'release_edition'))").fetchall():
        found.setdefault(int(artist_id), (str(name or ""), {}))[1]["musicbrainz"] = str(mbid)
    for artist_id in list(found):
        held = found[artist_id][1]
        if "musicbrainz" in held and not is_a_releases_id(conn, held["musicbrainz"]):
            held.pop("musicbrainz")     # the album has the artist's, not the other way round
        if not held:
            found.pop(artist_id)
    return found


def take_album_ids_off(conn: Any, *, should_stop: Optional[Callable[[], bool]] = None,
                       commit: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """Take an album's id off its artist (#3172). A MusicBrainz search names
    the artist of a release without an id, and the search page put the
    release's in its place: a media server found nobody by it and showed
    somebody else of that name. They go back to the queue. The files that got
    it are put right by the next "Make it perfect"."""
    from core.library2 import locks
    from core.library2.match_status import SERVICES, set_library_v2_match
    from core.library2.monitor_sync import _WATCHLIST_ID_COLUMNS

    known = {service for service, _label, entities in SERVICES if "artist" in entities}
    copies = {service: column for column, service in _WATCHLIST_ID_COLUMNS.items()}
    stopped = should_stop or (lambda: False)
    stats: Dict[str, Any] = {"ids": 0, "stopped": False, "albums": []}

    def clear(artist_id: int, service: str, value: str) -> bool:
        set_library_v2_match(conn, "artist", artist_id, service, None,
                             actor="artist identity repair", ask_again=True)
        if service in copies:
            # the watchlist keeps a copy, the next sync fills it in again
            with contextlib.suppress(sqlite3.OperationalError):     # a library without one
                conn.execute(f"UPDATE watchlist_artists SET {copies[service]} = NULL "
                             f"WHERE LOWER({copies[service]}) = ?", (value.lower(),))
        return True

    for done, (artist_id, (name, held)) in enumerate(_album_ids_on_artists(conn).items()):
        if stopped():
            stats["stopped"] = True
            break
        if locks.blocks_entity("artist", artist_id, "metadata", "Album id on an artist", conn=conn):
            continue
        for service, value in held.items():
            if service not in known or not _each(conn, f"artist #{artist_id}",
                                                 lambda a=(artist_id, service, value): clear(*a)):
                continue
            stats["ids"] += 1
            logger.info("[Artist Id] took %s id %s off %r (#%s): it is an album's", service, value, name, artist_id)
        if commit is not None and done % BATCH == BATCH - 1:
            commit()
    if commit is not None:
        commit()
    return stats


# --- acts cut at their "&" ---------------------------------------------------

def _plain(text: Any) -> str:
    """the words of a credit, "&" spelled out, for finding one in another"""
    from core.library2.artist_id_names import _AND
    return " ".join(re.sub(r"[^\w\s]", " ", _AND.sub(" and ", _fold(text))).split())


def _bills(credit: Any, act: str) -> bool:
    """the credit names the act whole: "Meghan Trainor, Earth, Wind & Fire" """
    return bool(act) and f" {act} " in f" {_plain(credit)} "


def _is_one_act(conn: Any, row: Any) -> bool:
    """two services know the very id stored here under the whole name. one
    isn't enough: Deezer keeps an artist for "bbno$, So Loki" too"""
    from core.library2.dedup_repair import _stored_ids
    said = 0
    for provider, provider_id in _stored_ids(row).items():
        if provider == "musicbrainz":
            names = _names(row["aliases"])
            known = bool(names) and identity.how_it_answers(
                row["name"], names[0], names[1:]) in (identity.NAME, identity.LISTED)
        else:
            known = any(names_agree(name, row["name"]) for name in stored_id_names(conn, provider, provider_id))
        said += known
    return said >= 2


def _pieces(name: Any, main_name: Any) -> List[str]:
    """the name keys the old split made of ``name``; empty when it made none, or
    ``main_name`` isn't one of them"""
    from core.library2.importer import normalize_name, split_artist_credits
    keys = [normalize_name(piece) for piece in split_artist_credits(name)]
    return keys if len(keys) > 1 and normalize_name(name) not in keys and normalize_name(main_name) in keys else []


def _parts_of(conn: Any, act: Any) -> Dict[int, str]:
    """``{artist id: name key}`` of the artists the cut made, or found; empty
    when the name is no cut one, or the act isn't linked to a part of itself"""
    from core.library2.importer import normalize_name
    keys = _pieces(act["name"], act["main_name"])
    if not keys:
        return {}
    parts = {int(row[0]): str(row[1]) for row in conn.execute(
        f"SELECT id, name_key FROM lib2_artists WHERE name_key IN ({_marks(keys)}) AND id <> ?",
        (*keys, int(act["id"])))}
    parts[int(act["canonical_artist_id"])] = normalize_name(act["main_name"])
    return parts


def _songs_of(conn: Any, act: Any, parts: Dict[int, str]) -> Dict[int, Tuple[str, int, int, Set[int]]]:
    """``{track id: (role, position, album id, the parts it keeps)}``: the
    songs credited to the act's first half that are the act's. their own
    credit says so (the service's, the file's), or a list a service keeps for
    them, or, when nobody kept one, that every part is on them: what the cut
    left behind. a part such a list names beside the act is on the song
    himself"""
    from core.library2.importer import normalize_name
    main_id, whole = int(act["canonical_artist_id"]), _plain(act["name"])
    pieces = set(parts.values())
    songs: Dict[int, Tuple[str, int, int, Set[int]]] = {}
    for track_id, role, position, album_id, credit in conn.execute(
            "SELECT ta.track_id, ta.role, ta.position, t.album_id, t.track_artist "
            "FROM lib2_track_artists ta JOIN lib2_tracks t ON t.id = ta.track_id "
            "WHERE ta.artist_id = ?", (main_id,)).fetchall():
        listed = [str(row[0]) for row in conn.execute(
            "SELECT name FROM lib2_provider_credits WHERE entity_type = 'track' AND entity_id = ?", (track_id,))]
        theirs = _bills(credit, whole) or any(names_agree(name, act["name"]) for name in listed)
        if not theirs:
            theirs = any(_bills(_json(row[0], dict).get("artist"), whole) for row in conn.execute(
                "SELECT tags_json FROM lib2_track_files WHERE track_id = ?", (track_id,)))
        if not theirs and not listed and not credit:
            theirs = len(pieces) > 1 and pieces <= {parts.get(int(row[0])) for row in conn.execute(
                "SELECT artist_id FROM lib2_track_artists WHERE track_id = ?", (track_id,))}
        if theirs:
            named = {normalize_name(name) for name in listed}
            songs[int(track_id)] = (str(role), int(position or 0), int(album_id),
                                    {part for part, key in parts.items() if key in named})
    return songs


def _has(conn: Any, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None


def _hand_over(conn: Any, act_id: int, main_id: int, parts: Iterable[int]) -> None:
    """who followed the first half followed the act: its page had the albums.
    what the cut made up and nothing is left of goes, whatever a name search
    hung on it since. its name is not kept as one of the act's: a singer
    called Nico isn't Nico & Vinz. a "Wine" somebody follows stays"""
    from core.library2.artist_merges import forget_apart
    from core.library2.monitor_rules import merge_rules_into
    merge_rules_into(conn, "artist", main_id, act_id, keep=True)
    conn.execute(
        "UPDATE lib2_artists SET monitored = COALESCE((SELECT r.monitored FROM lib2_monitor_rules r "
        "WHERE r.entity_type = 'artist' AND r.entity_id = lib2_artists.id AND r.profile_id = 1), "
        "MAX(COALESCE(monitored, 0), (SELECT COALESCE(m.monitored, 0) FROM lib2_artists m WHERE m.id = ?))) "
        "WHERE id = ?", (main_id, act_id))
    hearts = [table for table in ("subsonic_stars", "subsonic_ratings") if _has(conn, table)]
    hearted = "".join(f" OR EXISTS(SELECT 1 FROM {table} WHERE kind = 'ar' AND item_id = a.id)" for table in hearts)
    for part in parts:
        if conn.execute(
                "SELECT a.canonical_artist_id IS NOT NULL OR COALESCE(a.art_locked, 0) = 1 "
                "OR EXISTS(SELECT 1 FROM lib2_track_artists WHERE artist_id = a.id) "
                "OR EXISTS(SELECT 1 FROM lib2_album_artists WHERE artist_id = a.id) "
                "OR EXISTS(SELECT 1 FROM lib2_albums WHERE primary_artist_id = a.id) "
                "OR EXISTS(SELECT 1 FROM lib2_artists b WHERE b.canonical_artist_id = a.id) "
                "OR EXISTS(SELECT 1 FROM lib2_metadata_overrides WHERE entity_type = 'artist' AND entity_id = a.id) "
                "OR (a.id <> ? AND (COALESCE(a.monitored, 0) = 1 OR EXISTS(SELECT 1 FROM lib2_monitor_rules "
                f"WHERE entity_type = 'artist' AND entity_id = a.id AND monitored = 1){hearted})) "
                "FROM lib2_artists a WHERE a.id = ?", (main_id, part)).fetchone()[0]:
            continue
        if part == main_id:
            for table in hearts:
                conn.execute(f"UPDATE OR IGNORE {table} SET item_id = ? WHERE kind = 'ar' AND item_id = ?",
                             (act_id, part))
            conn.execute("UPDATE OR IGNORE lib2_media_server_mappings SET entity_id = ? "
                         "WHERE entity_type = 'artist' AND entity_id = ?", (act_id, part))
            if _has(conn, "lib2_release_group_review"):
                conn.execute("UPDATE lib2_release_group_review SET artist_id = ? WHERE artist_id = ?", (act_id, part))
            forget_apart(conn, act_id, part)
        conn.execute("DELETE FROM lib2_monitor_rules WHERE entity_type = 'artist' AND entity_id = ?", (part,))
        conn.execute("DELETE FROM lib2_artists WHERE id = ?", (part,))


def _give_back(conn: Any, act: Any, parts: Dict[int, str]) -> Dict[str, Any]:
    """the act stands on its own again, with its songs and albums"""
    from core.library2.artist_aliases import unlink_artist_alias
    from core.library2.artist_merges import keep_apart
    from core.library2.release_artist_repair import _locked, _rehome
    act_id, main_id = int(act["id"]), int(act["canonical_artist_id"])
    unlink_artist_alias(conn, act_id)
    keep_apart(conn, act_id, main_id, "one act, not a list")
    songs = _songs_of(conn, act, parts)
    part_ids = list(parts)
    for track_id, (role, position, _album_id, kept) in songs.items():
        gone = [part for part in part_ids if part not in kept]
        conn.execute(f"DELETE FROM lib2_track_artists WHERE track_id = ? AND artist_id IN ({_marks(gone)})",
                     (track_id, *gone))
        conn.execute("UPDATE lib2_track_artists SET role = 'featured', position = position + 1 "
                     "WHERE track_id = ? AND artist_id = ?", (track_id, main_id))
        conn.execute(
            "INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(track_id, artist_id) DO UPDATE SET position = MIN(position, excluded.position), "
            "role = CASE WHEN excluded.role = 'primary' THEN 'primary' ELSE role END",
            (track_id, act_id, role, position))
    # a song both of them had is one song after its album moved: its files say
    # where they went
    files = [int(row[0]) for chunk in _chunks(songs) for row in conn.execute(
        f"SELECT id FROM lib2_track_files WHERE track_id IN ({_marks(chunk)})", chunk)]
    albums, shared = 0, []
    for album_id in sorted({song[2] for song in songs.values()}):
        still = {int(row[0]): row[1] for row in conn.execute(
            "SELECT ta.artist_id, MIN(ta.role = 'featured') FROM lib2_track_artists ta "
            "JOIN lib2_tracks t ON t.id = ta.track_id WHERE t.album_id = ? "
            f"AND ta.artist_id IN ({_marks(part_ids)}) GROUP BY ta.artist_id", (album_id, *part_ids))}
        fronted = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id = ?", (album_id,)).fetchone()
        if fronted and int(fronted[0]) in parts:
            if _locked(conn, album_id) or not all(still.values()):
                shared.append(album_id)     # the user's word, or some of its songs are the part's own
                continue
            _rehome(conn, {"id": album_id}, part_ids, act_id, str(act["main_name"]))
            albums += 1
        elif conn.execute(f"SELECT 1 FROM lib2_album_artists WHERE album_id = ? "
                          f"AND artist_id IN ({_marks(part_ids)})", (album_id, *part_ids)).fetchone():
            conn.execute("INSERT OR IGNORE INTO lib2_album_artists(album_id, artist_id, role) "
                         "VALUES(?, ?, 'featured')", (album_id, act_id))
        gone = [part for part in part_ids if part not in still]
        conn.execute(f"DELETE FROM lib2_album_artists WHERE album_id = ? AND artist_id IN ({_marks(gone)})",
                     (album_id, *gone))
    _hand_over(conn, act_id, main_id, part_ids)
    tracks = {int(row[0]) for chunk in _chunks(files) for row in conn.execute(
        f"SELECT track_id FROM lib2_track_files WHERE id IN ({_marks(chunk)})", chunk)}
    return {"songs": len(songs), "tracks": sorted(tracks), "albums": albums, "shared": shared}


def put_acts_together(conn: Any, *, should_stop: Optional[Callable[[], bool]] = None,
                      commit: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """Every act an old split cut and left as an alias of its first half back
    as one artist. Proof that it is one comes from two services
    (``_is_one_act``), proof that a song is theirs from the song's own credit
    (``_songs_of``): Macklemore keeps what he made without Ryan Lewis.
    ``albums``: the ones left with a part, to be looked at again."""
    from core.library2 import locks
    from core.library2.release_artist_repair import _retire_stale_retag_findings
    from core.library2.various_artists_guard import queue_findings_followup

    stats: Dict[str, Any] = {"acts": 0, "songs": 0, "moved": 0, "files": 0, "albums": [], "stopped": False}
    for act in conn.execute(
            "SELECT a.id, a.name, a.spotify_id, a.musicbrainz_id, a.external_ids, a.aliases, "
            "a.canonical_artist_id, m.name AS main_name FROM lib2_artists a "
            "JOIN lib2_artists m ON m.id = a.canonical_artist_id "
            "WHERE COALESCE(a.files_under_main, 0) = 0 ORDER BY a.id").fetchall():
        if should_stop is not None and should_stop():
            stats["stopped"] = True
            break
        parts = _parts_of(conn, act)
        if not parts or not _is_one_act(conn, act) or any(
                locks.blocks_entity("artist", artist, "metadata", "Cut artist name", conn=conn)
                for artist in (int(act["id"]), *parts)):
            continue

        def back(act: Any = act, parts: Dict[int, str] = parts) -> Dict[str, Any]:
            done = _give_back(conn, act, parts)
            _retire_stale_retag_findings(conn, done["tracks"])
            done["files"] = sum(queue_findings_followup(conn, chunk, reason="act_back_together")
                                for chunk in _chunks(done["tracks"]))
            return done

        done = _each(conn, repr(act["name"]), back)
        if done is None:
            continue
        stats["acts"] += 1
        stats["songs"] += done["songs"]
        stats["moved"] += done["albums"]
        stats["files"] += done["files"]
        stats["albums"] += done["shared"]
        logger.info("%r is one artist again, not %r: %d song(s), %d album(s)",
                    act["name"], act["main_name"], done["songs"], done["albums"])
        if commit is not None:
            commit()
    if stats["acts"]:
        from core.imports.library_names import clear_cache
        clear_cache()
    return stats


__all__ = ["put_acts_together", "take_album_ids_off", "take_strangers_off"]
