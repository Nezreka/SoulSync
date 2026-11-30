"""Releases filed under a track's lead artist instead of their album artist (#2142).

Up to 3.6.8 a download that didn't start from a Library v2 row filed its
release under the track's first artist, while the import tagged and foldered
it under the album artist. Track 8 of 16BL's dj mix made a one-track
"Anjunadeep Open Air Prague" of Rampa's, a PhaseOne single fetched for 12th
Planet became PhaseOne's, and a 61-track compilation became one album per
performer. Each of them was then a release artist with a card on the Artists
list.

This puts each such release back under the artist its files name as album
artist: onto that artist's release of the same name when there is one, else
the row itself moves. The performer keeps the track credit, so they stay in
search and on the track rows, and the release is under Appears On on their
page.

Only when everything agrees: every file of the album that names an album
artist names the same one (every spelling of Various Artists is one), it is
not the filed artist under another spelling or with company ("A & B" stays
A's), and the filed artist is a lead credit on the album's tracks (the shape
the old filing left). An album the user locked (#2046, any scope: a lock
is "i reviewed this") is left alone, and the lock remembers the attempt, so
the album's page shows what it kept away.

A healer: it reads the catalogue (the album, its credits, its files' stored
tag snapshots), changes only the catalogue, and the start queues the moved
files for a findings-only Re-tag and Reorganize run (the follow-up queue the
repair worker takes when it is idle). The start runs one full pass per
``PASS_VERSION`` and after that only the albums whose files changed since the
last pass: the snapshots it reads keep arriving, and a release the old
filing split after a pass is found the next time, without reading every
file's snapshot on every start. Re-tag and
the tag check never keep a file's value over the catalogue's for it.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.library2.tag_cache import (
    album_artist_value, fetch_tag_snapshot, never_read, stored_album_artist,
)
from utils.logging_config import get_logger

logger = get_logger("library2.release_artist_repair")

#: snapshots one pass may fetch for albums whose files were never read
MAX_FILE_READS = 5000


#: the lock scope a kept release is remembered under: whose album it is
LOCK_SCOPE = "match"

#: a change to what the repair decides: the start runs one full pass per
#: version, and after it only the albums whose files changed (v4: a credit
#: line nobody proves a list gets no artist of its own, #2372's review)
PASS_VERSION = 4


def _locked(conn: Any, album_id: int) -> bool:
    """the user locked the album (#2046), read by the lock kernel. any scope
    keeps it where it is filed, as the repair always did"""
    from core.library2 import locks
    return bool(locks.scopes_for("album", album_id, conn=conn))

def _leads_a_track(conn: Any, album_id: int, group: List[int]) -> bool:
    marks = ",".join("?" for _ in group)
    return conn.execute(
        f"SELECT 1 FROM lib2_tracks t JOIN lib2_track_artists ta ON ta.track_id=t.id"
        f" WHERE t.album_id=? AND ta.artist_id IN ({marks}) AND ta.role='primary' LIMIT 1",
        (album_id, *group)).fetchone() is not None


def _same_named_release(conn: Any, album: Any, group: List[int]) -> Optional[int]:
    """the target artist's one release of this name, or None (none, or two:
    which one is a guess)"""
    from core.library2.importer import release_title_key
    marks = ",".join("?" for _ in group)
    key = release_title_key(album["title"])
    found = [row for row in conn.execute(
        f"SELECT id, title, spotify_id FROM lib2_albums WHERE primary_artist_id IN ({marks})",
        tuple(group)) if release_title_key(row["title"]) == key]
    if len(found) != 1:
        return None
    other = found[0]
    if album["spotify_id"] and other["spotify_id"] and album["spotify_id"] != other["spotify_id"]:
        return None  # same name, another release
    return int(other["id"])


def _rehome(conn: Any, album: Any, old_group: List[int], target_id: int,
            old_name: str) -> str:
    """move one album to ``target_id``; answers 'merged' or 'moved'."""
    from core.library2.artist_aliases import resolve_alias_group
    album_id = int(album["id"])
    target_group = resolve_alias_group(conn, target_id) or [target_id]
    # the performer stays on the tracks they lead, by name where the row
    # had none (the player and the track rows read it)
    marks = ",".join("?" for _ in old_group)
    conn.execute(
        f"UPDATE lib2_tracks SET track_artist=? WHERE album_id=?"
        f" AND COALESCE(track_artist,'')=''"
        f" AND id IN (SELECT track_id FROM lib2_track_artists WHERE artist_id IN ({marks})"
        f"             AND role='primary')", (old_name, album_id, *old_group))
    from core.library2.release_kind import settle_shape_kind
    keep = _same_named_release(conn, album, target_group)
    if keep is not None and keep != album_id:
        from core.library2.album_versions import merge_album_into
        merge_album_into(conn, keep, album_id)
        settle_shape_kind(conn, keep)
        return "merged"
    # the kind its folder took, when no source ever said one (#2240)
    settle_shape_kind(conn, album_id)
    conn.execute("UPDATE lib2_albums SET primary_artist_id=?, updated_at=CURRENT_TIMESTAMP"
                 " WHERE id=?", (target_id, album_id))
    conn.execute(f"UPDATE lib2_album_artists SET role='featured' WHERE album_id=?"
                 f" AND artist_id IN ({marks})", (album_id, *old_group))
    conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id, role) VALUES(?,?,'primary')"
                 " ON CONFLICT(album_id, artist_id) DO UPDATE SET role='primary'",
                 (album_id, target_id))
    return "moved"


def _target_key(name: str) -> str:
    """whose release the files say it is: the name key, every spelling of
    a various-artists credit one key ("VA" and "Various Artists" agree)"""
    from core.imports.compilation import is_various_artists_name
    from core.library2.artist_merges import _name_key
    return "\0various" if is_various_artists_name(name) else _name_key(name)


def _various_artists_target(conn: Any) -> str:
    """one artist for every spelling of a various-artists credit: the one
    the library already holds (the most albums under such a name), else
    "Various Artists". never one row per spelling the files use ("VA")"""
    from core.imports.compilation import VARIOUS_ARTIST_NAMES
    from core.text.normalize import artist_name_key
    keys = sorted({artist_name_key(name) for name in VARIOUS_ARTIST_NAMES})
    row = conn.execute(
        "SELECT ar.name FROM lib2_artists ar"
        " LEFT JOIN lib2_albums al ON al.primary_artist_id = ar.id"
        f" WHERE ar.name_key IN ({','.join('?' for _ in keys)}) AND ar.canonical_artist_id IS NULL"
        " GROUP BY ar.id ORDER BY COUNT(al.id) DESC, ar.id LIMIT 1", keys).fetchone()
    return str(row[0]) if row else "Various Artists"


def _scope_sql(album_ids: Optional[Iterable[int]]) -> tuple:
    if album_ids is None:
        return "", ()
    ids = sorted({int(a) for a in album_ids})
    return f" AND al.id IN ({','.join('?' for _ in ids)})", tuple(ids)


def plan_rehomes(
    conn: Any, *, album_ids: Optional[Iterable[int]] = None,
    fetch_snapshot: Optional[Callable[[Any, int, str], Any]] = None,
    max_file_reads: int = MAX_FILE_READS, stats: Optional[Dict[str, int]] = None,
) -> List[Dict[str, Any]]:
    """every release filed under a track's lead (#2142) or under its whole
    credit line (#2240), with the artist it belongs to. reads the catalogue:
    the album, its credits and its files' stored tag snapshots. a file with no
    snapshot yet is read once through ``fetch_snapshot`` (the tag-snapshot
    fetcher, stored for every later reader) when its folder names someone
    else; without one it waits for its snapshot. writes nothing else.

    each proposal: album (the row), album_id, title, artist_id, artist_name,
    target (the name its files give), reason ('track_lead' or
    'whole_credit') and locked (the user locked whose album it is: never
    moved by the repair)."""
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.artist_merges import _alias_names, _artist_folder, _name_key, _same_name
    from core.library2.autolink import _find_or_create_artist

    stats = stats if stats is not None else {}
    stats.setdefault("file_reads", 0)
    scope, params = _scope_sql(album_ids)
    said: Dict[int, set] = defaultdict(set)
    unread: Dict[int, tuple] = {}
    albums: Dict[int, Any] = {}
    for row in conn.execute(
            f"""SELECT al.id, al.title, al.spotify_id, al.primary_artist_id,
                       ar.name AS artist_name, ar.aliases, f.id AS file_id, f.path,
                       TRIM(COALESCE(f.tags_json, '')) IN ('', '{{}}') AS blank,
                       f.missing_tags_json,
                       CASE WHEN json_valid(f.tags_json)
                            THEN json_extract(f.tags_json, '$.albumartist') END AS tagged
                  FROM lib2_track_files f
                  JOIN lib2_tracks t ON t.id = f.track_id
                  JOIN lib2_albums al ON al.id = t.album_id
                  JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                 WHERE f.path IS NOT NULL AND TRIM(f.path) <> ''
                   AND COALESCE(f.file_state, 'active') = 'active'{scope}""", params):
        album_id = int(row["id"])
        albums.setdefault(album_id, row)
        tagged = album_artist_value(row["tagged"])
        if tagged:
            said[album_id].add(tagged)
        elif (never_read(row["path"], row["blank"], row["missing_tags_json"])
              and _name_key(_artist_folder(row["path"])) not in (
                "", _name_key(row["artist_name"]))):
            # never read, and the folder names someone else: the file may say
            unread.setdefault(album_id, (int(row["file_id"]), row["path"]))

    if fetch_snapshot is not None:
        for album_id, (file_id, path) in unread.items():
            if said.get(album_id) or stats["file_reads"] >= max_file_reads:
                continue
            stats["file_reads"] += 1
            try:
                fetch_snapshot(conn, file_id, path)
            except Exception as exc:  # noqa: BLE001 - an unreadable file says nothing
                logger.debug("#2142: snapshot of %s not read: %s", path, exc)
                continue
            tagged = stored_album_artist(conn, file_id)
            if tagged:
                said[album_id].add(tagged)

    proposals: List[Dict[str, Any]] = []
    for album_id, album in albums.items():
        artist_name = str(album["artist_name"] or "")
        names = said.get(album_id) or set()
        proposal = None
        if names:
            proposal = _track_lead_proposal(conn, album, names, _alias_names(album["aliases"]),
                                            resolve_alias_group, _find_or_create_artist,
                                            _same_name)
        if proposal is None:
            proposal = _whole_credit_proposal(conn, album, names, resolve_alias_group,
                                              _find_or_create_artist, _name_key)
        if proposal is not None:
            proposal.update(album=album, album_id=album_id, title=album["title"],
                            artist_id=int(album["primary_artist_id"]), artist_name=artist_name,
                            locked=_locked(conn, album_id))
            proposals.append(proposal)
    return proposals


def _old_group(conn: Any, album: Any, resolve_alias_group: Callable) -> List[int]:
    return resolve_alias_group(conn, int(album["primary_artist_id"])) or [
        int(album["primary_artist_id"])]


def _canonical_name(conn: Any, name: str, find_artist: Callable) -> str:
    """the name of the artist ``name`` files under: an alias row ("Marc
    Streitenfeld, Ben Frost" folded into Ben Frost) files nothing, its
    canonical artist does (§40). the plan names that artist, so a release
    already under it is no move"""
    from core.library2.artist_aliases import resolve_alias_group
    found = find_artist(conn, name, create=False)
    if found is None:
        return name
    canonical = (resolve_alias_group(conn, int(found)) or [int(found)])[0]
    if canonical == int(found):
        return name
    row = conn.execute("SELECT name FROM lib2_artists WHERE id=?", (canonical,)).fetchone()
    return str(row[0]) if row and row[0] else name


def _not_already_theirs(conn: Any, target: str, old_group: List[int],
                        find_artist: Callable) -> bool:
    existing = find_artist(conn, target, create=False)
    return existing is None or int(existing) not in old_group


def _track_lead_proposal(conn, album, names, aliases, resolve_alias_group, find_artist,
                         same_act) -> Optional[Dict[str, Any]]:
    """#2142: every file names one album artist, not the filed one, and the
    filed artist leads a track (the shape the old filing left). whose the
    album is, the credit kernel decides (``_owner_named``); a credit line
    that merely starts with the filed artist's name proves nothing ("Krept
    & Konan, Abra Cadabra" filed under Krept is the act's)"""
    artist_name = str(album["artist_name"] or "")
    if any(same_act(artist_name, name, aliases) for name in names):
        return None  # the filed artist, as written somewhere
    if len({_target_key(name) for name in names}) != 1:
        return None  # the files don't agree whose release it is
    # #2240: a tag naming the whole credit ('all artists combined') is its
    # first artist's release, never an artist of its own
    target = _owner_named(conn, sorted(names)[0])
    if not target:
        return None  # a credit line that names no one artist: it stays
    target = _canonical_name(conn, target, find_artist)
    if same_act(artist_name, target, aliases):
        return None  # the filed artist leads the credit
    old_group = _old_group(conn, album, resolve_alias_group)
    if not _leads_a_track(conn, int(album["id"]), old_group):
        return None
    if not _not_already_theirs(conn, target, old_group, find_artist):
        return None
    return {"target": target, "reason": "track_lead"}


def _owner_named(conn: Any, tagged: str) -> str:
    """the one artist a release's files name as its album artist, '' when
    they name no one artist. the credit kernel decides from what the library
    holds (``_credit_knowledge``): a credit line proven a list goes to its
    first artist, the folder's first-listed rule (#2240); a name evidence
    calls one artist (no separator, an identified act, the user's
    keep-whole name) is the owner; a line nothing explains ("Marc
    Streitenfeld, Ben Frost") names no one, and the album stays where it is
    filed: an artist made from a credit line is the ghost #2153 stops"""
    from core.imports.compilation import is_various_artists_name
    from core.matching.artist_credit import decide_credit
    if is_various_artists_name(tagged):
        return _various_artists_target(conn)
    lead = _credit_lead(conn, tagged)
    if lead:
        return lead
    decision = decide_credit(tagged, **_credit_knowledge(conn))
    return tagged if not decision.split and decision.via != "whole" else ""


def _whole_credit_proposal(conn, album, tagged, resolve_alias_group, find_artist,
                           name_key) -> Optional[Dict[str, Any]]:
    """#2240: a release filed under an artist named after its whole credit
    ("12th Planet, BARELY ALIVE & PhaseOne") belongs to the credit's first
    artist, the one its folder names under 'first listed'. only when the
    credit is provably a list and the files name that credit or its first
    artist (or nothing)."""
    from core.imports.collab_artist import credit_segments
    artist_name = str(album["artist_name"] or "")
    if len(credit_segments(artist_name)) < 2:
        return None
    lead = _credit_lead(conn, artist_name)
    if not lead or name_key(lead) == name_key(artist_name):
        return None
    if any(name_key(name) not in (name_key(artist_name), name_key(lead)) for name in tagged):
        return None  # the files name someone else: the track-lead rule decides those
    # the row is dissolved into an artist the library holds (one the Library
    # page lists), never into a new one or a leftover row: what the line
    # names first may be a member a list happened to hold ("Angus" of
    # Angus & Julia Stone)
    if not _library_has(conn)(lead):
        return None
    lead = _canonical_name(conn, lead, find_artist)
    old_group = _old_group(conn, album, resolve_alias_group)
    if not _not_already_theirs(conn, lead, old_group, find_artist):
        return None
    return {"target": lead, "reason": "whole_credit"}


def _apply(conn: Any, proposal: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """move one proposed release, alone: a merge that fails half way leaves
    nothing. answers the outcome and the tracks it moved, None when it stayed."""
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.autolink import _find_or_create_artist
    album = proposal["album"]
    old_group = _old_group(conn, album, resolve_alias_group)
    track_ids = [int(r[0]) for r in conn.execute(
        "SELECT id FROM lib2_tracks WHERE album_id=?", (int(album["id"]),))]
    conn.execute("SAVEPOINT rehome_release")
    try:
        target_id = _find_or_create_artist(conn, proposal["target"])
        if target_id is not None:
            # an alias row ("Marc Streitenfeld, Ben Frost" folded into its
            # artist) files nothing: its canonical artist does (§40)
            target_id = (resolve_alias_group(conn, int(target_id)) or [target_id])[0]
        if target_id is None or int(target_id) in old_group:
            conn.execute("ROLLBACK TO rehome_release")
            conn.execute("RELEASE rehome_release")
            return None
        outcome = _rehome(conn, album, old_group, int(target_id), proposal["artist_name"])
    except Exception as exc:  # noqa: BLE001 - this album stays where it is
        conn.execute("ROLLBACK TO rehome_release")
        conn.execute("RELEASE rehome_release")
        logger.warning("%r not moved to %s: %s", proposal["title"], proposal["target"], exc)
        return None
    conn.execute("RELEASE rehome_release")
    logger.info("%r was filed under %s, its files name %s (%s)", proposal["title"],
                proposal["artist_name"], proposal["target"], outcome)
    return {"outcome": outcome, "track_ids": track_ids}


def join_split_release(conn: Any, album_ids: Iterable[int],
                       album_artist: Optional[str] = None) -> Dict[str, Any]:
    """one release the catalogue holds as several albums (a media server
    shows the split: Album Tag Consistency's finding, #2072) joined into one.
    The piece with the most tracks is kept. Pieces of one album artist fold
    into it (``album_versions.merge_album_into``); pieces under several go
    under ``album_artist`` (the artist the files name, else Various Artists)
    the way the release repair moves one (``_rehome``: the performers keep
    their track credits). A locked piece refuses the join. Answers
    ``{'album_id', 'track_ids'}``; nothing changes on a failure. Does not
    commit."""
    from core.library2 import locks
    from core.library2.album_versions import merge_album_into
    from core.library2.artist_aliases import resolve_alias_group
    ids = sorted({int(a) for a in album_ids or ()})
    if len(ids) < 2:
        raise ValueError("A split release needs two albums or more")
    marks = ",".join("?" for _ in ids)
    rows = [dict(r) for r in conn.execute(
        f"SELECT al.*, ar.name AS artist_name, (SELECT COUNT(*) FROM lib2_tracks t"
        f" WHERE t.album_id = al.id) AS track_total FROM lib2_albums al"
        f" JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE al.id IN ({marks})", ids)]
    if len(rows) != len(ids):
        raise LookupError("An album of the split is gone")
    for row in rows:
        if locks.scopes_for("album", row["id"], conn=conn):
            raise PermissionError(f"{row['title']} is locked (reviewed): it stays as it is")
    rows.sort(key=lambda r: (-int(r["track_total"] or 0), int(r["id"])))
    track_ids = sorted(int(r[0]) for r in conn.execute(
        f"SELECT id FROM lib2_tracks WHERE album_id IN ({marks})", ids))
    groups = {frozenset(_old_group(conn, row, resolve_alias_group)) for row in rows}
    conn.execute("SAVEPOINT join_split_release")
    try:
        if len(groups) == 1:
            keep = int(rows[0]["id"])
            for row in rows[1:]:
                merge_album_into(conn, keep, int(row["id"]))
        else:
            from core.library2.autolink import _find_or_create_artist
            target_id = _find_or_create_artist(conn, album_artist or _various_artists_target(conn))
            if target_id is None:
                raise ValueError("No album artist to join the release under")
            keep = None
            for row in rows:
                old_group = _old_group(conn, row, resolve_alias_group)
                if int(target_id) in old_group:
                    keep = keep or int(row["id"])
                    continue
                _rehome(conn, row, old_group, int(target_id), row["artist_name"])
            # the pieces that moved landed on the target's release of this
            # name, or became it: whichever holds them now is the one kept
            survivors = sorted({int(r[0]) for r in conn.execute(
                f"SELECT DISTINCT album_id FROM lib2_tracks WHERE id IN ({','.join('?' for _ in track_ids)})",
                track_ids)})
            keep = keep if keep in survivors else survivors[0]
            for other in survivors:
                if other != keep:
                    merge_album_into(conn, keep, other)
    except Exception:
        conn.execute("ROLLBACK TO join_split_release")
        conn.execute("RELEASE join_split_release")
        raise
    conn.execute("RELEASE join_split_release")
    return {"album_id": keep, "track_ids": track_ids}


def rehome_track_lead_releases(
    conn: Any, *, fetch_snapshot: Optional[Callable[[Any, int, str], Any]] = fetch_tag_snapshot,
    max_file_reads: int = MAX_FILE_READS, album_ids: Optional[Iterable[int]] = None,
) -> Dict[str, Any]:
    """put releases filed under a track's lead (or their whole credit line)
    back under the artist their files name. a locked album stays, and the
    lock remembers the attempt for the album's page (``locks.blocks``). answers the
    counts, the moved tracks (``track_ids``, for the projection jobs) and the
    albums a lock kept (``held``). does not commit."""
    stats: Dict[str, Any] = {"albums_checked": 0, "albums_moved": 0, "albums_merged": 0,
                             "albums_held": 0, "file_reads": 0}
    proposals = plan_rehomes(conn, album_ids=album_ids, fetch_snapshot=fetch_snapshot,
                             max_file_reads=max_file_reads, stats=stats)
    moved: List[int] = []
    held: List[int] = []
    for proposal in proposals:
        stats["albums_checked"] += 1
        if proposal["locked"]:
            from core.library2 import locks
            held_scopes = locks.scopes_for("album", proposal["album_id"], conn=conn)
            locks.blocks("album", proposal["album_id"],
                         LOCK_SCOPE if LOCK_SCOPE in held_scopes else sorted(held_scopes)[0],
                         "Release back under its album artist", conn=conn)
            held.append(proposal["album_id"])
            continue
        done = _apply(conn, proposal)
        if done is None:
            continue
        moved.extend(done["track_ids"])
        stats["albums_merged" if done["outcome"] == "merged" else "albums_moved"] += 1
    stats["albums_held"] = len(held)
    stats["track_ids"] = sorted(set(moved))
    stats["held"] = held
    return stats


def _library_has(conn: Any) -> Callable[[str], bool]:
    """the library's artists (a release of their own on disk), on this connection"""
    from core.imports.collab_artist import library_has_artist
    return lambda name: library_has_artist(name, conn)


def _credit_lead(conn: Any, credit: str) -> str:
    """the first artist of ``credit`` when it is a whole credit line, by the
    folder's first-listed rule (``credit_lead_artist``); '' when it is one
    artist's name (Earth, Wind & Fire). the repair has no context of its
    own and decides whose album it is: it hands the kernel the library's
    artists at their level (``_credit_knowledge``), never as names a context
    vouches for, and no track's contributor list: that names who plays on a
    track ("Angus", "Julia Stone"), not whose album it is"""
    from core.imports.collab_artist import credit_lead_artist
    knowledge = _credit_knowledge(conn)
    return credit_lead_artist(credit, (), knowledge["is_artist"], knowledge["is_act"],
                              library_names=knowledge["is_named"])


def _credit_knowledge(conn: Any) -> Dict[str, Any]:
    """what the library holds about whose album a release is, at the level
    the credit kernel takes it: identified artists as acts, artists with a
    release on disk as artists, any row by a name as the proof of a part
    commas alone bound"""
    from core.imports.collab_artist import library_has_identified_artist, library_has_name
    return {"is_act": lambda name: library_has_identified_artist(name, conn),
            "is_artist": _library_has(conn),
            "is_named": lambda name: library_has_name(name, conn)}


__all__ = ["plan_rehomes", "rehome_track_lead_releases"]
