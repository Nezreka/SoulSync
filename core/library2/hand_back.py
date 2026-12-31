"""Take a match off again, with everything it brought along (#2974).

An album matched to a stranger's release carries more of it than the id: its
date and upc, its tracklist with rows for songs nobody owns, its song ids on
the files, its artists beside its own. ``hand_back_album`` takes off what is
the stranger's, lets the next best source fill the gaps and puts the album back
into the queue, so the right release gets looked for. ``hand_back_song`` does
it for a song: an isrc and a copyright come with a match too.
``hand_back_artist`` does it for the page of a namesake (``whose_artist``),
which brought a picture, genres and a discography.

Neither commits. What somebody chose by hand stays: ask ``chosen_by_hand``.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import closing
from typing import Any, Dict, Iterable, List, Mapping, Set, Tuple

from core.library2.whose import OTHER, SAME, held_album, number, whose_album
from utils.logging_config import get_logger

logger = get_logger("library2.hand_back")

#: who was asked for a song by its title alone, whoever sings it
_BY_TITLE = ("tidal", "qobuz")

#: album column -> what a source's ``enrichment`` calls it
_FACTS = {"release_date": "release_date", "label": "label", "upc": "upc", "image_url": "image_url",
          "duration": "duration_ms", "explicit": "explicit"}


def _json(raw: Any) -> Dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        value = None
    return value if isinstance(value, dict) else {}


def chosen_by_hand(conn: Any, entity_type: str, entity_id: Any, service: str) -> bool:
    """somebody said this is the one: it was matched by hand, or its album was,
    or the album is pinned to this source's release"""
    chosen = [(entity_type, entity_id)]
    if entity_type == "track":
        album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (entity_id,)).fetchone()
        chosen += [("album", album[0])] if album else []
    for kind, row_id in chosen:
        if kind == "album" and conn.execute(
                "SELECT 1 FROM lib2_albums WHERE id=? AND canonical_locked=1 AND LOWER(canonical_source)=?",
                (row_id, service)).fetchone():
            return True
        try:
            by_a_person = conn.execute(
                # every match enrichment made was recorded as "manual" for a while
                "SELECT 1 FROM metadata_match_provenance p WHERE p.service=? AND p.origin='manual'"
                "   AND COALESCE(p.actor,'')<>'native_enrichment'"
                "   AND (p.entity_type=? AND p.entity_id=? OR p.entity_type=? AND p.entity_id="
                f"       (SELECT CAST(legacy_{kind}_id AS TEXT) FROM lib2_{kind}s WHERE id=?))",
                (service, f"lib2_{kind}", str(row_id), kind, row_id)).fetchone()
        except sqlite3.OperationalError:
            by_a_person = None  # an older database keeps no record of it yet
        if by_a_person:
            return True
    return False


def whose_list(conn: Any, album_id: Any, service: str, tracks: Iterable[Mapping[str, Any]]) -> str:
    """whose release a source's list of this album's songs is. one chosen by
    hand is the library's"""
    held = held_album(conn, album_id)
    if held is None or chosen_by_hand(conn, "album", album_id, service):
        return SAME
    return whose_album(held, service, (), tracks, conn)


#: (database, kind, row, service) -> the ids taken off it since the start
_refused: Dict[Tuple[str, str, str, str], Set[str]] = {}


def _refused_key(db: Any, entity_type: str, entity_id: Any, service: str) -> Tuple[str, str, str, str]:
    return str(getattr(db, "database_path", "") or id(db)), entity_type, str(entity_id), service


def refused_ids(db: Any, entity_type: str, entity_id: Any, service: str) -> Set[str]:
    """what was handed back already. a worker that picks by the title alone
    takes the same stranger again, its songs say no again, and it goes round
    every few seconds"""
    return _refused.get(_refused_key(db, entity_type, entity_id, service), set())


def hand_back(db: Any, entity_type: str, entity_id: Any, service: str, record: Any = None) -> None:
    """a stored match turned out to be a stranger's ``record``. commits"""
    from core.library2.worker_support import stored_provider_id
    with closing(db._get_connection()) as conn:
        its = stored_provider_id(conn, entity_type, entity_id, service)
        if its:
            _refused.setdefault(_refused_key(db, entity_type, entity_id, service), set()).add(str(its))
        if entity_type == "album":
            hand_back_album(conn, int(entity_id), [service])
        elif entity_type == "artist":
            hand_back_artist(conn, int(entity_id), service)
        else:
            hand_back_song(conn, int(entity_id), service, record)
        conn.commit()
    logger.info("Took the %s match off %s #%s: it is somebody else's", service, entity_type, entity_id)


def _clear_id(conn: Any, kind: str, entity_id: int, service: str) -> None:
    from core.library2.match_status import SERVICES, set_library_v2_match
    if any(name == service and kind in kinds for name, _label, kinds in SERVICES):
        set_library_v2_match(conn, kind, entity_id, service, None, actor="hand_back", ask_again=True)
        return
    # an id its album's list gave a song, of a source nobody asks for songs
    conn.execute(f"UPDATE lib2_{kind}s SET external_ids=json_remove(external_ids, ?),"
                 " updated_at=CURRENT_TIMESTAMP WHERE id=? AND json_valid(external_ids)",
                 (f'$."{service}"', entity_id))


def _empty(conn: Any, track_id: int, column: str) -> None:
    conn.execute(f"UPDATE lib2_tracks SET {column}=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=?", (track_id,))


def another_songs_isrc(conn: Any, track_id: int) -> int:
    """the isrc a song had isn't its file's: it came with a match made by the
    title alone. those go, with the copyright line they brought. how many"""
    row = conn.execute("SELECT external_ids, copyright FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()
    ids = _json(row[0])
    matched = [service for service in _BY_TITLE
               if ids.get(service) and not chosen_by_hand(conn, "track", track_id, service)]
    for service in matched:
        _clear_id(conn, "track", track_id, service)
    if matched and row[1]:
        _empty(conn, track_id, "copyright")
    return len(matched)


#: columns nobody else fills
_ITS_OWN = {"audiodb": ("style", "mood"), "genius": ("genius_lyrics",)}


def _forget_said(conn: Any, track_id: int, service: str) -> None:
    """what the source said about the song: its text, style and lyrics. only
    what it said the song IS stays. that tells a title or a length it left
    behind (``integrity.look_at_song``)"""
    for column in _ITS_OWN.get(service, ()):
        _empty(conn, track_id, column)
    said = _json(conn.execute("SELECT enrichment FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()[0])
    if isinstance(said.get(service), dict):
        said[service] = {key: value for key, value in said[service].items()
                         if key in ("provider_entity_id", "title", "duration_ms", "isrc", "artists")}
        conn.execute("UPDATE lib2_tracks SET enrichment=? WHERE id=?",
                     (json.dumps(said, ensure_ascii=False, sort_keys=True, separators=(",", ":")), track_id))


def hand_back_song(conn: Any, track_id: int, service: str, record: Any = None) -> None:
    """``record``: what the source says about the song that isn't it. its isrc
    and copyright go too. without one they do when the source went by title"""
    from core.library2.editions import follow_track_isrc
    from core.library2.ours import field, read
    from core.library2.tag_cache import adopt_track_isrc, file_isrc, plausible_isrc
    own = file_isrc(conn, track_id)
    adopt_track_isrc(conn, track_id, own)
    _clear_id(conn, "track", track_id, service)
    _forget_said(conn, track_id, service)
    code, copyright_ = tuple(conn.execute(
        "SELECT isrc, copyright FROM lib2_tracks WHERE id=?", (track_id,)).fetchone())
    said = field(record, "copyright") if record is not None else None
    said = str((field(said, "text", "name") if isinstance(said, Mapping) else said) or "").strip()
    by_title = record is None and service in _BY_TITLE
    if code and not own and (by_title or record is not None and plausible_isrc(code) == read(record).code):
        _empty(conn, track_id, "isrc")
        follow_track_isrc(conn, track_id, code)
    if copyright_ and (by_title or said == copyright_):
        _empty(conn, track_id, "copyright")


def hand_back_album(conn: Any, album_id: int, services: Iterable[str]) -> Dict[str, int]:
    """each of ``services`` holds a stranger's release for this album. returns
    how many songs lost an id, how many rows without a file went, and how many
    artists nothing else names"""
    from core.library2.editions import album_release_ids, sync_default_edition
    done = {"songs": 0, "rows": 0, "artists": 0}
    album = conn.execute("SELECT * FROM lib2_albums WHERE id=?", (album_id,)).fetchone()
    if album is None:
        return done
    services = [str(service).lower() for service in services]
    held, ids = held_album(conn, album_id), album_release_ids(album)
    lists = {service: _tracklist(conn, album_id, service) for service in services}
    # matched to another release since: then only its list is the stranger's
    matched = [service for service in services if str(ids.get(service) or "") == (lists[service][0] or ids.get(service))]
    for service in matched:
        _clear_id(conn, "album", album_id, service)
    _songs_and_artists(conn, album, held, {service: tracks for service, (_id, tracks) in lists.items()}, done)
    _facts(conn, album, matched)
    _forget_list(conn, album_id, services)
    sync_default_edition(conn.cursor(), album_id)
    return done


def _tracklist(conn: Any, album_id: int, service: str) -> Tuple[str, List[dict]]:
    """the release and the songs of the list this source gave the album"""
    row = conn.execute(
        "SELECT provider_entity_id, payload_json FROM library_provider_snapshots"
        " WHERE provider=? AND entity_type='album' AND entity_id=? AND scope='tracklist'",
        (service, album_id)).fetchone()
    if row is None:
        return "", []
    return str(row[0] or ""), [song for song in _json(row[1]).get("tracks") or [] if isinstance(song, dict)]


def _songs_and_artists(conn: Any, album: Any, held: Any, lists: Mapping[str, List[dict]],
                       done: Dict[str, int]) -> None:
    """what the strangers' lists put on the album: rows, song ids, artists"""
    from core.library2.artist_id_names import _fold
    from core.library2.completeness import _delete_track_row
    from core.library2.importer import dedup_title_key
    from core.library2.provider_credits import _still_credited_elsewhere
    from core.library2.provider_ids import provider_only
    album_id, main = int(album["id"]), int(album["primary_artist_id"])
    song_ids = {service: {str((song.get("external_ids") or {}).get(service) or "") for song in songs} - {""}
                for service, songs in lists.items()}
    titles = {dedup_title_key(song.get("title")) for songs in lists.values() for song in songs}
    strangers = {_fold(name) for songs in lists.values() for song in songs for name in song.get("artists") or ()
                 } - {_fold(name) for name in (*held.names, *held.guests)}

    def only_theirs(kind: str, entity_id: int, name: Any, artist_id: int) -> bool:
        return artist_id != main and _fold(name) in strangers and all(
            artist_id not in _still_credited_elsewhere(conn, kind, entity_id, service) for service in lists)

    unnamed: Set[int] = set()
    for row in conn.execute(
            "SELECT t.id, t.title, t.spotify_id, t.musicbrainz_id, t.external_ids, t.legacy_track_id,"
            "  EXISTS(SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id"
            "         AND COALESCE(f.file_state,'active')<>'deleted') AS has_file,"
            "  EXISTS(SELECT 1 FROM lib2_monitor_rules r WHERE r.entity_type='track' AND r.entity_id=t.id"
            "         AND r.monitored=1 AND r.provenance<>'cascade') AS asked_for"
            "  FROM lib2_tracks t WHERE t.album_id=?", (album_id,)).fetchall():
        track_id = int(row["id"])
        ids = provider_only({**_json(row["external_ids"]), "spotify": row["spotify_id"],
                             "musicbrainz": row["musicbrainz_id"]})
        its = [service for service, known in song_ids.items() if ids.get(service) in known]
        artists = [(int(artist_id), name) for artist_id, name in conn.execute(
            "SELECT ta.artist_id, ar.name FROM lib2_track_artists ta JOIN lib2_artists ar ON ar.id=ta.artist_id"
            " WHERE ta.track_id=?", (track_id,)).fetchall()]
        if (not row["has_file"] and not row["asked_for"] and row["legacy_track_id"] is None
                and (its or dedup_title_key(row["title"]) in titles) and not set(ids) - set(its)):
            _delete_track_row(conn, track_id)
            done["rows"] += 1
            unnamed.update(artist_id for artist_id, _name in artists)
            continue
        for service in its:
            hand_back_song(conn, track_id, service)
        done["songs"] += bool(its)
        for artist_id, name in artists:
            if only_theirs("track", track_id, name, artist_id):
                conn.execute("DELETE FROM lib2_track_artists WHERE track_id=? AND artist_id=?", (track_id, artist_id))
                unnamed.add(artist_id)
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) SELECT ?, ?, 'primary', 0"
                     " WHERE NOT EXISTS (SELECT 1 FROM lib2_track_artists WHERE track_id=?)", (track_id, main, track_id))
    for artist_id, name in conn.execute(
            "SELECT aa.artist_id, ar.name FROM lib2_album_artists aa JOIN lib2_artists ar ON ar.id=aa.artist_id"
            " WHERE aa.album_id=?", (album_id,)).fetchall():
        if only_theirs("album", album_id, name, int(artist_id)):
            conn.execute("DELETE FROM lib2_album_artists WHERE album_id=? AND artist_id=?", (album_id, artist_id))
            unnamed.add(int(artist_id))
    done["artists"] += sum(_drop_artist(conn, artist_id) for artist_id in sorted(unnamed - {main}))


def _drop_artist(conn: Any, artist_id: int) -> bool:
    """an artist only the stranger's list brought in goes with it"""
    from core.library2.folder_artists import _drop_if_empty
    return conn.execute(
        "SELECT 1 FROM lib2_artists ar WHERE ar.id=? AND (ar.monitored=1 OR ar.legacy_artist_id IS NOT NULL"
        "  OR COALESCE(ar.server_id,'')<>'' OR EXISTS(SELECT 1 FROM lib2_monitor_rules r"
        "     WHERE r.entity_type='artist' AND r.entity_id=ar.id AND r.monitored=1))",
        (artist_id,)).fetchone() is None and _drop_if_empty(conn, artist_id)


def hand_back_artist(conn: Any, artist_id: int, service: str) -> None:
    """the page of this source is a namesake's. its picture, genres and words
    go, and so do the releases only it lists and nobody has. what the source
    didn't find of the artist on that page is asked for again"""
    from core.library2.album_facts import cover_source
    from core.library2.artist_pictures import SOURCES, picture_order
    artist = conn.execute("SELECT * FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()
    if artist is None:
        return
    everyone = _json(artist["enrichment"])
    its = everyone.pop(service, None)
    its = its if isinstance(its, dict) else {}

    def next_best(key: str, names: Iterable[str]) -> tuple:
        return next(((name, said[key]) for name in names if isinstance(said := everyone.get(name), dict)
                     and said.get(key)), (None, None))

    changes: Dict[str, Any] = {"enrichment": json.dumps(
        everyone, ensure_ascii=False, sort_keys=True, separators=(",", ":"))}
    if artist["image_url"] and not artist["art_locked"] and (
            cover_source(artist["image_url"]) == service or artist["image_url"] == its.get("image_url")):
        changes["image_url"] = next_best("image_url", dict.fromkeys((*picture_order(), *SOURCES)))[1]
    if artist["genres_source"] == service and not artist["genres_locked"]:
        source, genres = next_best("genres", sorted(everyone))
        changes["genres"] = json.dumps(genres if isinstance(genres, list) else [], ensure_ascii=False)
        changes["genres_source"] = source
    changes.update({column: None for column, key in (("banner_url", "banner_url"), ("style", "style"), ("mood", "mood"),
                                                     ("label", "label"), ("summary", "summary"), ("summary", "bio"))
                    if artist[column] and str(artist[column]).strip() == str(its.get(key) or "").strip()})
    if service == "musicbrainz":
        changes["aliases"] = "[]"
    snapshots = conn.execute("DELETE FROM library_provider_snapshots WHERE provider=? AND entity_type='artist'"
                             " AND entity_id=?", (service, artist_id)).rowcount
    only_its = [int(row["id"]) for row in conn.execute(
        "SELECT id, spotify_id, musicbrainz_id, external_ids FROM lib2_albums WHERE primary_artist_id=?"
        " AND origin='discography' AND COALESCE(monitored,0)=0"
        " AND NOT EXISTS(SELECT 1 FROM lib2_monitor_rules r WHERE r.entity_type='album'"
        "      AND r.entity_id=lib2_albums.id AND r.monitored=1)"
        " AND NOT EXISTS(SELECT 1 FROM lib2_tracks t WHERE t.album_id=lib2_albums.id)", (artist_id,))
        if {name for name, value in {**_json(row["external_ids"]), "spotify": row["spotify_id"],
                                     "musicbrainz": row["musicbrainz_id"]}.items() if value} == {service}]
    conn.executemany("DELETE FROM lib2_album_artists WHERE album_id=?", [(album_id,) for album_id in only_its])
    conn.executemany("DELETE FROM lib2_albums WHERE id=?", [(album_id,) for album_id in only_its])
    if snapshots or only_its:
        changes["discography_synced_at"] = None
    conn.execute(f"UPDATE lib2_artists SET {', '.join(f'{column}=?' for column in changes)},"
                 " updated_at=CURRENT_TIMESTAMP WHERE id=?", (*changes.values(), artist_id))
    _clear_id(conn, "artist", artist_id, service)
    conn.execute(
        "DELETE FROM lib2_provider_attempts WHERE service=? AND status IN ('not_found','error') AND ("
        " entity_type='album' AND entity_id IN (SELECT id FROM lib2_albums WHERE primary_artist_id=?)"
        " OR entity_type='track' AND entity_id IN (SELECT t.id FROM lib2_tracks t JOIN lib2_albums al"
        "    ON al.id=t.album_id WHERE al.primary_artist_id=?))", (service, artist_id, artist_id))


def _facts(conn: Any, album: Any, services: List[str]) -> None:
    """the album's date, upc, cover ... where they are the stranger's: from
    the next best source now, or empty when no other knows"""
    if not services:
        return
    from core.library2.album_facts import _ONE_PRESSING, cover_order
    from core.library2.provider_adapters import configured_source_order
    from core.library2.release_split import file_years
    from core.library2.schema import object_text_name

    everyone = {name: {key: object_text_name(value) for key, value in facts.items()}
                for name, facts in _json(album["enrichment"]).items() if isinstance(facts, dict)}
    said = [facts for name, facts in everyone.items() if name in services]
    left = {name: facts for name, facts in everyone.items() if name not in services}
    order = [name for name in dict.fromkeys((*configured_source_order(), *sorted(left))) if name in left]
    columns = set(album.keys())

    def next_best(key: str, names: Iterable[str]) -> tuple:
        return next(((name, left[name][key]) for name in names if left[name].get(key) not in (None, "", [])),
                    (None, None))

    changes: Dict[str, Any] = {"enrichment": json.dumps(
        {name: facts for name, facts in _json(album["enrichment"]).items() if name not in services},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"))}
    for column, key in _FACTS.items():
        value = album[column]
        if value in (None, "") or column == "image_url" and album["art_locked"]:
            continue
        theirs = any(facts.get(key) not in (None, "") and str(value) in (
            str(facts[key]), str(number(facts[key]))) for facts in said)
        if column == "upc" and "tidal" in services:
            # its own upc isn't kept with the rest: it is the one nobody else says
            theirs = theirs or not any(str(facts.get(key) or "") == str(value) for facts in left.values())
        if not theirs:
            continue
        names = order
        if column == "image_url":
            names = [name for name in cover_order() if name in left]
        elif column == "release_date":
            names = sorted(order, key=lambda name: name in _ONE_PRESSING)
        source, better = next_best(key, names)
        changes[column] = int(better) if isinstance(better, bool) else better
        if column == "release_date" and "date_source" in columns:
            changes["date_source"] = source
    if number(album["year"]) and any(str(facts.get("year") or facts.get("release_date") or "")[:4]
                                     == str(album["year"]) for facts in said):
        dated = changes.get("release_date", album["release_date"]) or next_best("year", order)[1]
        files = Counter(file_years(conn, int(album["id"]))).most_common(1)
        changes["year"] = number(str(dated or "")[:4]) or (number(files[0][0]) if files else None)
    if "genres_source" in columns and album["genres_source"] in services and not album["genres_locked"]:
        source, genres = next_best("genres", order)
        changes["genres"] = json.dumps(genres if isinstance(genres, list) else [], ensure_ascii=False)
        changes["genres_source"] = source
    if any(facts.get("album_type") == album["album_type"] for facts in said) and not any(
            facts.get("album_type") == album["album_type"] for facts in left.values()):
        changes["album_type_known"] = 0
    if "musicbrainz" in services:
        changes.update(dict.fromkeys((
            "musicbrainz_release_group_id", "musicbrainz_release_group_attempted", "release_group_types",
            "release_statuses", "original_release_date")))
    if album["canonical_source"] in services and not album["canonical_locked"]:
        changes.update(dict.fromkeys((
            "canonical_source", "canonical_album_id", "canonical_score", "canonical_resolved_at",
            "canonical_track_count")))
    changes.update({column: None for service in services for column in _ITS_OWN.get(service, ())})
    changes = {column: value for column, value in changes.items() if column in columns}
    conn.execute(f"UPDATE lib2_albums SET {', '.join(f'{column}=?' for column in changes)},"
                 " updated_at=CURRENT_TIMESTAMP WHERE id=?", (*changes.values(), int(album["id"])))


def _forget_list(conn: Any, album_id: int, services: List[str]) -> None:
    """the album's list of songs, when it is one of these sources'"""
    try:
        songs = json.loads(conn.execute("SELECT tracklist_json FROM lib2_albums WHERE id=?",
                                        (album_id,)).fetchone()[0] or "[]")
    except (TypeError, ValueError):
        songs = []
    if any(isinstance(song, dict) and song.get("provider") in services for song in songs or ()):
        conn.execute("UPDATE lib2_albums SET tracklist_json=NULL, tracklist_status='idle', tracklist_attempts=0,"
                     " tracklist_error=NULL, tracklist_retry_at=NULL, expected_track_count=NULL WHERE id=?",
                     (album_id,))
    conn.executemany("DELETE FROM library_provider_snapshots WHERE provider=? AND entity_type='album'"
                     " AND entity_id=? AND scope='tracklist'", [(service, album_id) for service in services])


__all__ = ["OTHER", "another_songs_isrc", "chosen_by_hand", "hand_back", "hand_back_album", "hand_back_artist", "hand_back_song",
           "refused_ids", "whose_list"]
