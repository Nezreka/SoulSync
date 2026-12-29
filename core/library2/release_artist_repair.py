"""Releases filed under a track's lead artist instead of their own (#2142).

**The rule.** A release is filed under the artist its provider names for it
(``core/library2/release_credit``: whose release it is, and when that answer
is about the album's release). The files' album artist tags decide only where
no provider answers: they may hold a guess SoulSync wrote there itself.

Up to 3.6.8 a download that didn't start from a Library v2 row filed its
release under the track's first artist, while the import tagged and foldered
it under the album artist. Track 8 of 16BL's dj mix made a one-track
"Anjunadeep Open Air Prague" of Rampa's, a PhaseOne single fetched for 12th
Planet became PhaseOne's, and a 61-track compilation became one album per
performer. Each of them was then a release artist with a card on the Artists
list.

This puts each such release back under its artist: onto that artist's row of
the same release when there is one, else the row itself moves. The performer
keeps the track credit, so they stay in search and on the track rows, and the
release is under Appears On on their page. An album filed under one of the
artists its release is credited to stays there, unless its files name another
of them.

Without a provider's answer only when everything agrees: every file of the
album that names an album artist names the same one (every spelling of Various Artists is one), it is
not the filed artist under another spelling or with company ("A & B" stays
A's), and the filed artist is a lead credit on the album's tracks (the shape
the old filing left). An album the user locked (#2046, any scope: a lock
is "i reviewed this") is left alone, and the lock remembers the attempt, so
the album's page shows what it kept away.

A healer: it reads the catalogue (the album, its credits, its stored
tracklist and release credit, its files' stored tag snapshots) and changes
only the catalogue. An album whose provider was not asked yet is answered as
``waiting``; the caller asks the fetcher for those (``release_credit.ensure``)
and runs them again. ``bootstrap._rehome_track_lead_releases`` is that caller:
it runs at the start and between the repair worker's jobs, one full pass per
``PASS_VERSION`` and after that only the albums something changed for, and
queues the moved files for a findings-only Re-tag and Reorganize run.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.library2.artist_lookup import credit_knowledge
from core.library2.tag_cache import (
    album_artist_value, fetch_tag_snapshot, never_read, stored_album_artist,
)
from utils.logging_config import get_logger

logger = get_logger("library2.release_artist_repair")

#: snapshots one pass may fetch for albums whose files were never read
MAX_FILE_READS = 5000


#: the lock scope a kept release is remembered under: whose album it is
LOCK_SCOPE = "match"

#: a change to what the repair decides: one full pass per version, and after
#: it only the albums whose files or provider answers changed (v6: the
#: provider's word on whose release it is)
PASS_VERSION = 6


def _locked(conn: Any, album_id: int) -> bool:
    """the user locked the album (#2046), read by the lock kernel. any scope
    keeps it where it is filed, as the repair always did"""
    from core.library2 import locks
    return bool(locks.scopes_for("album", album_id, conn=conn))


def _leads_a_track(conn: Any, album_id: int, group: List[int],
                   artist_name: str = "") -> bool:
    marks = ",".join("?" for _ in group)
    if conn.execute(
        f"SELECT 1 FROM lib2_tracks t JOIN lib2_track_artists ta ON ta.track_id=t.id"
        f" WHERE t.album_id=? AND ta.artist_id IN ({marks}) AND ta.role='primary' LIMIT 1",
        (album_id, *group)).fetchone() is not None:
        return True
    if not artist_name:
        return False
    # Before Split Artists runs, a multi-artist track's primary credit row or
    # track_artist text can still hold the whole credit ("Lartiste, Naza").
    from core.matching.artist_credit import leads_with
    for row in conn.execute(
        "SELECT t.track_artist, ar.name"
        "  FROM lib2_tracks t"
        "  LEFT JOIN lib2_track_artists ta ON ta.track_id=t.id AND ta.role='primary'"
        "  LEFT JOIN lib2_artists ar ON ar.id=ta.artist_id"
        " WHERE t.album_id=?", (album_id,)):
        for credit in (row[0], row[1]):
            if credit and leads_with(str(credit), artist_name):
                return True
    return False


def _same_release(conn: Any, album_id: int, group: List[int], release: Any = None) -> Optional[int]:
    """the target artist's row of this very release, or None: the one that
    carries the id of the provider's ``release``, else their one album of the
    name no source tells apart (two: which one is a guess). not the track
    numbers: a piece of a split release numbers its songs from 1"""
    from core.library2.dedup_repair import _release_ids
    from core.library2.editions import album_release_ids
    from core.library2.importer import release_title_key
    album = conn.execute("SELECT * FROM lib2_albums WHERE id=?", (album_id,)).fetchone()
    ids, key = _release_ids(album), release_title_key(album["title"])
    marks = ",".join("?" for _ in group)
    named = []
    for row in conn.execute(
            f"SELECT * FROM lib2_albums WHERE primary_artist_id IN ({marks}) AND id<>? ORDER BY id",
            (*group, album_id)):
        if release_title_key(row["title"]) != key:
            continue
        if release and album_release_ids(row).get(release.provider) == release.release_id:
            return int(row["id"])
        theirs = _release_ids(row)
        if not any(ids[source] != theirs[source] for source in ids.keys() & theirs.keys()):
            named.append(int(row["id"]))
    return named[0] if len(named) == 1 else None


def performer_stays(conn: Any, album_id: int, group: List[int], name: str) -> None:
    """before an album leaves the artist it is filed under: they stay on the
    tracks they lead, by name where the row had none (the player and the track
    rows read it), and a guest on the release. a merge copies the guests across
    and drops the primary one"""
    marks = ",".join("?" for _ in group)
    conn.execute(
        f"UPDATE lib2_tracks SET track_artist=? WHERE album_id=?"
        f" AND COALESCE(track_artist,'')=''"
        f" AND id IN (SELECT track_id FROM lib2_track_artists WHERE artist_id IN ({marks})"
        f"             AND role='primary')", (name, album_id, *group))
    conn.execute(f"UPDATE lib2_album_artists SET role='featured' WHERE album_id=?"
                 f" AND artist_id IN ({marks})", (album_id, *group))


def _rehome(conn: Any, album: Any, old_group: List[int], target_id: int,
            old_name: str, release: Any = None) -> str:
    """move one album to ``target_id``; answers 'merged' or 'moved'."""
    from core.library2.artist_aliases import resolve_alias_group
    album_id = int(album["id"])
    target_group = resolve_alias_group(conn, target_id) or [target_id]
    performer_stays(conn, album_id, old_group, old_name)
    from core.library2.release_kind import settle_shape_kind
    keep = _same_release(conn, album_id, target_group, release)
    if keep is not None:
        from core.library2.album_versions import merge_album_into
        merge_album_into(conn, keep, album_id)
        settle_shape_kind(conn, keep)
        return "merged"
    # the kind its folder took, when no source ever said one (#2240)
    settle_shape_kind(conn, album_id)
    conn.execute("UPDATE lib2_albums SET primary_artist_id=?, updated_at=CURRENT_TIMESTAMP"
                 " WHERE id=?", (target_id, album_id))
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


def _shared_release_titles(conn: Any) -> set:
    """Release-title keys filed under more than one canonical artist.

    A compilation, soundtrack, or duo release split across its performers leaves
    the same title on several artists even when the files were also foldered
    under each performer. Cheap catalogue-only scan (no disk I/O).
    """
    from core.library2.importer import release_title_key
    owners: Dict[str, set] = defaultdict(set)
    for row in conn.execute(
            "SELECT al.title, COALESCE(ar.canonical_artist_id, ar.id)"
            " FROM lib2_albums al JOIN lib2_artists ar ON ar.id = al.primary_artist_id"
            " WHERE al.title IS NOT NULL AND TRIM(al.title) <> ''"):
        key = release_title_key(row[0])
        if key:
            owners[key].add(int(row[1]))
    return {key for key, artists in owners.items() if len(artists) > 1}


def _about_the_album_artist(details_json: Any) -> bool:
    """the finding would change the file's album artist. one that doesn't say
    what it would change counts as one that does"""
    try:
        diff = json.loads(details_json).get("diff")
    except (AttributeError, TypeError, ValueError):
        return True
    if not isinstance(diff, list):
        return True
    return any(isinstance(row, dict) and row.get("file_key") == "album_artist"
               and row.get("changed", True) for row in diff)


def _retire_stale_retag_findings(conn: Any, track_ids: Iterable[int]) -> int:
    """Close the pending Library Re-tag findings that would write the old
    album artist into the files of a release that just moved. The follow-up
    Re-tag pass re-evaluates those files against the corrected catalogue.

    A finding about other tags only (a title, a year) stays open for that
    pass to refresh or close: closed here, the same difference would stay
    unreported for a week (the worker's recurrence grace)."""
    ids = sorted({int(t) for t in track_ids})
    if not ids:
        return 0
    if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_findings'"
    ).fetchone():
        return 0
    retired = 0
    for start in range(0, len(ids), 400):
        batch = [f"lib2:{t}" for t in ids[start:start + 400]]
        marks = ",".join("?" for _ in batch)
        stale = [(row[0],) for row in conn.execute(
            # the unary plus keeps the planner on the entity index: with a
            # long IN list the planner statistics of a large library make
            # (finding_type, status) look cheaper, and that walks every
            # pending re-tag finding (900k+, minutes) with the write lock held
            "SELECT id, details_json FROM repair_findings"
            " WHERE +status='pending' AND +finding_type='library_retag'"
            f"  AND entity_type='track' AND entity_id IN ({marks})", batch).fetchall()
            if _about_the_album_artist(row[1])]
        if not stale:
            continue
        cur = conn.executemany(
            "UPDATE repair_findings"
            "   SET status='resolved', user_action='obsolete',"
            "       resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP"
            " WHERE id=? AND status='pending'", stale)
        retired += max(int(cur.rowcount or 0), 0)
    return retired


def plan_rehomes(
    conn: Any, *, album_ids: Optional[Iterable[int]] = None,
    fetch_snapshot: Optional[Callable[[Any, int, str], Any]] = None,
    max_file_reads: int = MAX_FILE_READS, stats: Optional[Dict[str, int]] = None,
    should_stop: Optional[Callable[[], bool]] = None,
) -> List[Dict[str, Any]]:
    """every release filed under someone who only sings on it (#2142) or
    under its whole credit line (#2240), with the artist it belongs to. reads
    the catalogue: the album, its credits, what its provider said of the
    release and its files' stored tag snapshots. a file with no
    snapshot yet is read once through ``fetch_snapshot`` (the tag-snapshot
    fetcher, stored for every later reader) when its folder names someone
    else, its release title is shared across multiple artists, or the album is
    a compilation under a single artist; without one it waits for its
    snapshot. writes nothing else. ``should_stop`` ends it early with no
    proposal and ``stats["stopped"]`` set; the snapshots it fetched stay.

    each proposal: album (the row), album_id, title, artist_id, artist_name,
    target (whose it is), reason ('provider', 'track_lead' or
    'whole_credit') and locked (the user locked whose album it is: never
    moved by the repair). ``stats['waiting']``: the albums whose provider has
    to be asked first. ``stats['to_ask']``: those, and the ones it named nobody
    for, each with its provider and the time before which not to ask ('': now)."""
    from core.imports.compilation import is_various_artists_name
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.artist_merges import _alias_names, _artist_folder, _name_key, _same_name
    from core.library2.autolink import _find_or_create_artist
    from core.library2.importer import release_title_key
    from core.library2.release_credit import (
        ask_again_at, credited_artists, held_release, leads_every_track, said_by_a_person, stored_credit)

    stats = stats if stats is not None else {}
    stats.setdefault("file_reads", 0)
    waiting = stats.setdefault("waiting", [])
    to_ask = stats.setdefault("to_ask", {})

    def stopped(step: int = 0) -> bool:
        # asked now and then in the loops over the whole library
        if should_stop is None or step % 500 or not should_stop():
            return False
        stats["stopped"] = True
        return True

    scope, params = _scope_sql(album_ids)
    said: Dict[int, set] = defaultdict(set)
    unread: Dict[int, tuple] = {}
    folder_matched_unread: Dict[int, tuple] = {}
    albums: Dict[int, Any] = {}
    for step, row in enumerate(conn.execute(
            f"""SELECT al.id, al.title, al.album_type, al.spotify_id, al.primary_artist_id,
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
                   AND COALESCE(f.file_state, 'active') = 'active'{scope}""", params)):
        if stopped(step):
            return []
        album_id = int(row["id"])
        albums.setdefault(album_id, row)
        tagged = album_artist_value(row["tagged"])
        if tagged:
            said[album_id].add(tagged)
        elif never_read(row["path"], row["blank"], row["missing_tags_json"]):
            if _name_key(_artist_folder(row["path"])) not in ("", _name_key(row["artist_name"])):
                # never read, and the folder names someone else: the file may say
                unread.setdefault(album_id, (int(row["file_id"]), row["path"]))
            else:
                folder_matched_unread.setdefault(album_id, (int(row["file_id"]), row["path"]))

    if fetch_snapshot is not None and folder_matched_unread:
        # Even when a split release's folder also carries the track artist's
        # name (e.g. /Transfer/Lartiste/Taxi 5/... or /Transfer/Oli/Karma/...),
        # a title shared across multiple artists or a compilation filed under a
        # non-VA artist still warrants reading its embedded albumartist tag.
        shared_titles = _shared_release_titles(conn)
        for album_id, entry in folder_matched_unread.items():
            if said.get(album_id) or album_id in unread:
                continue
            album = albums[album_id]
            is_comp = (str(album["album_type"] or "").strip().lower() == "compilation"
                       and not is_various_artists_name(album["artist_name"]))
            if is_comp or release_title_key(album["title"]) in shared_titles:
                unread[album_id] = entry

    if fetch_snapshot is not None:
        for album_id, (file_id, path) in unread.items():
            if said.get(album_id) or stats["file_reads"] >= max_file_reads:
                continue
            if stopped():
                return []
            stats["file_reads"] += 1
            try:
                fetch_snapshot(conn, file_id, path)
            except Exception as exc:  # noqa: BLE001 - an unreadable file says nothing
                logger.debug("#2142: snapshot of %s not read: %s", path, exc)
                continue
            tagged = stored_album_artist(conn, file_id)
            if tagged:
                said[album_id].add(tagged)

    # an album of the library with no file yet (a wished song's) is filed by
    # its provider's word alone: the download goes where it is filed
    on_disk = set(albums)
    for row in conn.execute(
            f"""SELECT al.id, al.title, al.primary_artist_id, ar.name AS artist_name, ar.aliases
                  FROM lib2_albums al JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                 WHERE al.origin = 'library'{scope}""", params):
        albums.setdefault(int(row["id"]), row)

    proposals: List[Dict[str, Any]] = []
    for step, (album_id, album) in enumerate(albums.items()):
        if stopped(step):
            return []
        if said_by_a_person(conn, album_id):
            continue
        artist_name = str(album["artist_name"] or "")
        aliases = _alias_names(album["aliases"])
        names = said.get(album_id) or set()
        proposal = _track_lead_proposal(conn, album, names, aliases, resolve_alias_group,
                                        _find_or_create_artist, _same_name) if names else None
        release = held_release(conn, album_id)
        if release and (proposal or not leads_every_track(release, artist_name, aliases)):
            answer = stored_credit(conn, album_id, release)
            if answer is None or not answer["artists"]:
                to_ask[album_id] = (release.provider, ask_again_at(answer) if answer else "")
            if answer is None:
                waiting.append(album_id)
                continue
            credited = credited_artists(conn, album, release, answer, aliases)
            if credited:
                proposal = _provider_proposal(conn, album, release, credited, aliases, proposal,
                                              resolve_alias_group, _find_or_create_artist,
                                              _same_name)
        if proposal is None and album_id in on_disk:
            proposal = _whole_credit_proposal(conn, album, names, resolve_alias_group,
                                              _find_or_create_artist, _name_key)
        if proposal is not None:
            proposal.update(album=album, album_id=album_id, title=album["title"], release=release,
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


def _provider_proposal(conn, album, release, credited, aliases, tagged, resolve_alias_group,
                       find_artist, same_act) -> Optional[Dict[str, Any]]:
    """the provider names whose release it is (``credited``, in order). filed
    under one of them the album stays, unless its files name another of them:
    a single fetched for its second artist is tagged theirs (#2142). filed
    under someone else it is the first one's"""
    from core.imports.compilation import is_various_artists_name
    from core.matching.artist_credit import STORED_SOURCES, leads_with

    def one_of_them(name, spellings=()):
        return any(same_act(name, other["name"], spellings)
                   or is_various_artists_name(name) and is_various_artists_name(other["name"])
                   for other in credited)

    if one_of_them(str(album["artist_name"] or ""), aliases):
        return tagged if tagged and one_of_them(tagged["target"]) else None
    first = credited[0]
    if is_various_artists_name(first["name"]):
        return {"target": _various_artists_target(conn), "reason": "provider"}
    if release.provider not in STORED_SOURCES:
        # a source that only has a string: who it names is the kernel's to read
        target = _owner_named(conn, first["name"])
        return {"target": target, "reason": "provider"} if target and _not_already_theirs(
            conn, target, _old_group(conn, album, resolve_alias_group), find_artist) else None
    identity = {"spotify_id": first["id"], "source": release.provider} if first.get("id") else {}
    existing = find_artist(conn, first["name"], create=False, **identity)
    if existing is not None and int(existing) in _old_group(conn, album, resolve_alias_group):
        return None
    if existing is None and leads_with(first["name"], str(album["artist_name"] or "")):
        return None  # "Soprano/Tenor/Conductor": a credit line makes no new artist
    lead = _credit_lead(conn, first["name"])
    if lead and same_act(str(album["artist_name"] or ""), lead, aliases):
        return None  # "Alec King & Danrell": the library reads a list there, and it is its first artist's (#2240)
    return {"target": first["name"], "identity": identity, "reason": "provider"}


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
    if not _leads_a_track(conn, int(album["id"]), old_group, artist_name):
        return None
    if not _not_already_theirs(conn, target, old_group, find_artist):
        return None
    return {"target": target, "reason": "track_lead"}


def _owner_named(conn: Any, tagged: str) -> str:
    """the one artist a release's files name as its album artist, '' when
    they name no one artist. the credit kernel decides from what the library
    holds (``credit_knowledge``): a credit line proven a list goes to its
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
    decision = decide_credit(tagged, **credit_knowledge(conn))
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
    if not credit_knowledge(conn)["is_artist"](lead):
        return None
    lead = _canonical_name(conn, lead, find_artist)
    old_group = _old_group(conn, album, resolve_alias_group)
    if not _not_already_theirs(conn, lead, old_group, find_artist):
        return None
    return {"target": lead, "reason": "whole_credit"}


def _apply(conn: Any, proposal: Dict[str, Any],
           on_moved: Optional[Callable[[List[int]], Any]] = None) -> Optional[Dict[str, Any]]:
    """move one proposed release, alone: a merge that fails half way leaves
    nothing. answers the outcome and the tracks it moved, None when it stayed.
    ``on_moved`` gets those tracks while the move can still be undone."""
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.autolink import _find_or_create_artist
    album = proposal["album"]
    old_group = _old_group(conn, album, resolve_alias_group)
    track_ids, file_ids = ([int(r[0]) for r in conn.execute(sql, (int(album["id"]),))] for sql in (
        "SELECT id FROM lib2_tracks WHERE album_id=?",
        "SELECT f.id FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id WHERE t.album_id=?"))
    conn.execute("SAVEPOINT rehome_release")
    try:
        target_id = _find_or_create_artist(conn, proposal["target"],
                                           **proposal.get("identity") or {})
        if target_id is not None:
            # an alias row ("Marc Streitenfeld, Ben Frost" folded into its
            # artist) files nothing: its canonical artist does (§40)
            target_id = (resolve_alias_group(conn, int(target_id)) or [target_id])[0]
        if target_id is None or int(target_id) in old_group:
            conn.execute("ROLLBACK TO rehome_release")
            conn.execute("RELEASE rehome_release")
            return None
        outcome = _rehome(conn, album, old_group, int(target_id), proposal["artist_name"],
                          proposal.get("release"))
        if outcome == "merged":
            # a song both rows had: its files hang off the kept row's track now
            track_ids = sorted({*track_ids, *(int(r[0]) for r in conn.execute(
                "SELECT track_id FROM lib2_track_files WHERE id IN (SELECT value FROM json_each(?))",
                (json.dumps(file_ids),)))})
        if on_moved is not None:
            on_moved(track_ids)
    except Exception as exc:  # noqa: BLE001 - this album stays where it is
        conn.execute("ROLLBACK TO rehome_release")
        conn.execute("RELEASE rehome_release")
        logger.warning("%r not moved to %s: %s", proposal["title"], proposal["target"], exc)
        return None
    conn.execute("RELEASE rehome_release")
    logger.info("%r was filed under %s, its %s %s (%s)", proposal["title"], proposal["artist_name"],
                {"provider": "provider names", "approved": "finding said"}.get(proposal["reason"], "files name"),
                proposal["target"], outcome)
    return {"outcome": outcome, "track_ids": track_ids}


def owner_of_pick(conn: Any, album_id: int, provider: str, artists: Iterable[Any]) -> Optional[Dict[str, Any]]:
    """a person picked a release by ``artists`` (``{"name", "id"}``) for this
    album: the artist the album goes to, in :func:`file_under`'s shape. None
    when it stays: it is filed under one of them already, or locked. the
    rules are the repair's own (:func:`_provider_proposal`), without its
    question whether the release is about this album: the person said so"""
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.artist_merges import _alias_names, _same_name
    from core.library2.autolink import _find_or_create_artist
    from core.library2.release_credit import HeldRelease
    credited = [a if isinstance(a, dict) else {"name": a} for a in artists or ()]
    credited = [a for a in credited if str(a.get("name") or "").strip()
                and str(a["name"]).strip().casefold() != "unknown artist"]
    album = conn.execute(
        "SELECT al.id, al.primary_artist_id, ar.name AS artist_name, ar.aliases FROM lib2_albums al"
        " JOIN lib2_artists ar ON ar.id=al.primary_artist_id WHERE al.id=?", (int(album_id),)).fetchone()
    if album is None or not credited or _locked(conn, int(album_id)):
        return None
    goes = _provider_proposal(conn, album, HeldRelease(provider, "", []), credited,
                              _alias_names(album["aliases"]), None, resolve_alias_group,
                              _find_or_create_artist, _same_name)
    if goes is None:
        return None
    return {"name": goes["target"], "id": (goes.get("identity") or {}).get("spotify_id"), "provider": provider}


def file_under(conn: Any, album_ids: Iterable[int], owner: Dict[str, Any]) -> List[int]:
    """the pieces of one release filed under ``owner`` (``release_credit
    .owner_named``'s shape), on a person's word. answers the tracks they hold
    now, for the projection jobs; ValueError when a piece could not be filed.
    does not commit"""
    from core.imports.compilation import is_various_artists_name
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.release_credit import PERSON, held_release, record
    ids = json.dumps(sorted({int(a) for a in album_ids}))
    files = json.dumps([r[0] for r in conn.execute(
        "SELECT f.id FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
        " WHERE t.album_id IN (SELECT value FROM json_each(?))", (ids,))])
    target = _various_artists_target(conn) if is_various_artists_name(owner["name"]) else owner["name"]
    identity = ({"spotify_id": owner["id"], "source": owner.get("provider")}
                if owner.get("id") and target == owner["name"] else {})
    pieces = ("SELECT al.id, al.title, al.primary_artist_id, ar.name AS artist_name FROM lib2_albums al"
              " JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
              " WHERE al.id IN (SELECT value FROM json_each(?)) ORDER BY al.id")
    for album in conn.execute(pieces, (ids,)).fetchall():
        _apply(conn, {"album": album, "title": album["title"], "artist_name": album["artist_name"],
                      "target": target, "identity": identity, "reason": "approved",
                      "release": held_release(conn, int(album["id"]))})
    left = {(resolve_alias_group(conn, int(album["primary_artist_id"])) or [album["primary_artist_id"]])[0]
            for album in conn.execute(pieces, (ids,)).fetchall()}
    if len(left) > 1:
        raise ValueError(f"Not every album could be filed under {target}")
    for album in conn.execute(pieces, (ids,)).fetchall():
        record(conn, int(album["id"]), PERSON, PERSON, title=album["title"], artists=[owner])
    return sorted({int(r[0]) for r in conn.execute(
        "SELECT track_id FROM lib2_track_files WHERE id IN (SELECT value FROM json_each(?))", (files,))})


def rehome_track_lead_releases(
    conn: Any, *, fetch_snapshot: Optional[Callable[[Any, int, str], Any]] = fetch_tag_snapshot,
    max_file_reads: int = MAX_FILE_READS, album_ids: Optional[Iterable[int]] = None,
    on_moved: Optional[Callable[[List[int]], Any]] = None, commit_each: bool = False,
    should_stop: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """put releases filed under a track's lead (or their whole credit line)
    back under their own artist. a locked album stays, and the lock remembers
    the attempt for the album's page (``locks.blocks``). answers the counts,
    the moved tracks (``track_ids``, for the projection jobs), the albums a
    lock kept (``held``) and those whose provider has to be asked first
    (``waiting``; ``to_ask`` says whom and when). ``on_moved`` hears each release's tracks, in the same
    savepoint as its move. does not commit, unless ``commit_each``: then each
    snapshot it fetches and each release is its own transaction, so thousands
    of file reads or hundreds of moves don't hold the write lock from the
    first to the last and a stop keeps what is already done. ``should_stop``
    ends it between two files or two releases, and ``stopped`` in the answer
    says that it did."""
    stats: Dict[str, Any] = {"albums_checked": 0, "albums_moved": 0, "albums_merged": 0,
                             "albums_held": 0, "file_reads": 0}

    def fetch_and_commit(conn: Any, file_id: int, path: str) -> Any:
        try:
            return fetch_snapshot(conn, file_id, path)
        finally:
            conn.commit()

    fetch = fetch_and_commit if commit_each and fetch_snapshot is not None else fetch_snapshot
    proposals = plan_rehomes(conn, album_ids=album_ids, fetch_snapshot=fetch,
                             max_file_reads=max_file_reads, stats=stats, should_stop=should_stop)
    moved: List[int] = []
    held: List[int] = []
    for proposal in proposals:
        if should_stop is not None and should_stop():
            stats["stopped"] = True
            break
        stats["albums_checked"] += 1
        if proposal["locked"]:
            from core.library2 import locks
            held_scopes = locks.scopes_for("album", proposal["album_id"], conn=conn)
            locks.blocks("album", proposal["album_id"],
                         LOCK_SCOPE if LOCK_SCOPE in held_scopes else sorted(held_scopes)[0],
                         "Release back under its album artist", conn=conn)
            held.append(proposal["album_id"])
            if commit_each:
                conn.commit()
            continue
        if commit_each and not conn.in_transaction:
            # the write turn first: a transaction that starts with a read is
            # refused at its first write, without waiting, once anyone else
            # wrote in between ("database is locked")
            conn.execute("BEGIN IMMEDIATE")
        done = _apply(conn, proposal, on_moved)
        if commit_each:
            conn.commit()
        if done is None:
            continue
        moved.extend(done["track_ids"])
        stats["albums_merged" if done["outcome"] == "merged" else "albums_moved"] += 1
    stats["albums_held"] = len(held)
    stats["track_ids"] = sorted(set(moved))
    stats["held"] = held
    if stats["track_ids"]:
        retired = _retire_stale_retag_findings(conn, stats["track_ids"])
        if retired:
            stats["retag_findings_retired"] = retired
    return stats


def _credit_lead(conn: Any, credit: str) -> str:
    """the first artist of ``credit`` when it is a whole credit line, by the
    folder's first-listed rule (``credit_lead_artist``); '' when it is one
    artist's name (Earth, Wind & Fire). the repair has no context of its
    own and decides whose album it is: it hands the kernel the library's
    artists at their level (``credit_knowledge``), never as names a context
    vouches for, and no track's contributor list: that names who plays on a
    track ("Angus", "Julia Stone"), not whose album it is"""
    from core.imports.collab_artist import credit_lead_artist
    return credit_lead_artist(credit, (), **credit_knowledge(conn))


__all__ = ["file_under", "owner_of_pick", "performer_stays", "plan_rehomes", "rehome_track_lead_releases"]
