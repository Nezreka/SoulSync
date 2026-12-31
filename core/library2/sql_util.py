"""Shared SQL helpers for Library v2.

A single, chunk-safe home for the ``IN (?, ?, …)`` id-set queries that were
otherwise re-derived inline all over ``core/library2/`` — each copy risking
SQLite's per-statement variable limit (999 before 3.32, 32766 after) once an
id list scales with a large library (review Teil B, reuse). Chunking here once
means that limit is handled in one place instead of being re-fixed at every
call site.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from typing import Optional, Any, Dict, Iterable, Iterator, Set

# Well under SQLite's oldest documented SQLITE_MAX_VARIABLE_NUMBER (999), so a
# single chunk's placeholder count is safe on every SQLite build we run on.
_CHUNK = 900

# table/column are meant to be trusted internal literals, never user input —
# but they're interpolated directly into the query text (can't be bound as
# parameters), so a plain identifier check is cheap insurance: today's one
# caller always passes hardcoded strings, but nothing stopped a future caller
# from deriving either from a variable and turning this into an injection
# point. A valid identifier can't break out of the query, whatever it means.
_VALID_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def pick(row: Any, *keys: str) -> Dict[str, Any]:
    """``{key: row[key]}`` for each key, in order (sqlite3.Row or dict)."""
    return {key: row[key] for key in keys}


@contextmanager
def one_change(conn: Any) -> Iterator[None]:
    """What runs inside is written whole or not at all.

    Inside the caller's transaction it is a savepoint. With none open it takes
    the write turn first and commits at the end: a transaction that starts with
    a read is refused at its first write, without waiting, once anyone else
    wrote in between ("database is locked")."""
    own = not conn.in_transaction
    conn.execute("BEGIN IMMEDIATE" if own else "SAVEPOINT one_change")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK" if own else "ROLLBACK TO one_change")
        if not own:
            conn.execute("RELEASE one_change")
        raise
    conn.execute("COMMIT" if own else "RELEASE one_change")


def is_lock_error(exc: BaseException) -> bool:
    """somebody else was writing: nothing is wrong with the row, ask again"""
    return isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc).lower()


def select_existing_ids(
    conn: Any, table: str, ids: Iterable[Any], *, column: str = "id",
    chunk: int = _CHUNK,
) -> Set[int]:
    """Return the subset of ``ids`` that exist in ``table``.``column``.

    Chunk-safe: an ``IN`` list larger than SQLite's variable limit would
    otherwise raise. ``table``/``column`` are trusted internal literals (never
    user input), same as every inline query this replaces — validated as
    plain identifiers regardless, since they're interpolated into the SQL text.
    """
    if not _VALID_IDENTIFIER.match(table) or not _VALID_IDENTIFIER.match(column):
        raise ValueError(f"Invalid table/column identifier: {table!r}.{column!r}")
    unique = list({int(i) for i in ids})
    found: Set[int] = set()
    for start in range(0, len(unique), max(1, chunk)):
        part = unique[start:start + max(1, chunk)]
        marks = ",".join("?" for _ in part)
        found.update(
            int(r[0]) for r in conn.execute(
                f"SELECT {column} FROM {table} WHERE {column} IN ({marks})", part
            )
        )
    return found


# Ownership is live file evidence, never `origin` — that column records where a
# row came from, not whether the user has it. The legacy `artists`/`albums`/
# `tracks` tables *were* the owned library by construction; v2 keeps discography,
# wishlist and provider-only rows beside it, so every query that used to mean
# "the library" has to say so now. Four places had re-derived this; they read the
# same rule from here.
_LIVE_FILE = ("owned_f.path IS NOT NULL AND TRIM(owned_f.path) <> '' "
              "AND COALESCE(owned_f.file_state,'active') = 'active'{owner}")

# "whose library" is a second question on top of "is there a live file", and the
# two have to be asked together or a caller gets rows it does not own. The
# answer is one of:
#
#   ANY_OWNER   every library. What the enrichment workers want: metadata is
#               shared, so a row is worth enriching whoever has the file.
#   'shared'    the shared library only (owner IS NULL).
#   <int>       that profile's own library.
#
# Callers that leave `scope` alone get the AMBIENT scope: whoever is asking
# right now. While core.library_scope.SCOPE_PARKED is true that resolves to
# ANY_OWNER -- the feature is off, so nothing filters and every query is byte
# for byte what it was. Flipping the switch turns scoping on everywhere at
# once, which is the point of routing it through here.
ANY_OWNER = object()
_AMBIENT = object()


def _resolve_scope(scope):
    if scope is not _AMBIENT:
        return scope
    try:
        from core.library_scope import (
            SCOPE_PARKED, any_own_library_exists, current_library_scope,
        )
        # Two gates, and the second is the one that matters in practice.
        # SCOPE_PARKED is the kill switch; `any_own_library_exists()` is every
        # install where nobody keeps a second directory -- there is nothing to
        # separate, so the predicate must be ABSENT and not merely true.
        if SCOPE_PARKED:
            return ANY_OWNER
        scope = current_library_scope()
        # a personal view of the shared pool (#2652) filters even where
        # nobody keeps a library of their own
        from core.library.personal_library import PersonalScope
        if isinstance(scope, PersonalScope):
            return scope
        if not any_own_library_exists():
            return ANY_OWNER
        return scope
    except Exception:  # noqa: BLE001 - unreadable scope means do not filter
        return ANY_OWNER


def ambient_scope():
    """The scope whoever is asking reads through: ANY_OWNER when nothing
    separates libraries, else 'shared', a profile id, or None (all)."""
    return _resolve_scope(_AMBIENT)


def owner_clause(scope=_AMBIENT, column: str = "owned_f.owner_profile_id") -> str:
    """The owner half of the ownership predicate, ready to append.

    The leading ``+`` keeps SQLite off the owner index: the scope filters the
    rows a query's real predicates found, it is never the index to walk.
    Upstream measured 2 ms becoming 18 s on a 300k-track library without it.
    The profile id is an int we validate and inline, because `owned_sql`
    returns a plain string and threading parameters through every call site
    would be the only reason it could not.
    """
    resolved = _resolve_scope(scope)
    if resolved is ANY_OWNER or resolved is None:
        return ""
    if resolved == "shared":
        personal = getattr(resolved, "profile_id", None)
        if personal is not None:
            # the shared pool, only the tracks that are this profile's (#2652)
            from core.library.personal_library import membership_sql
            track = column.rsplit(".", 1)[0] + ".track_id" if "." in column else "track_id"
            return f" AND +{column} IS NULL" + membership_sql(personal, track)
        return f" AND +{column} IS NULL"
    return f" AND +{column} = {int(resolved)}"


# For correlated album and artist checks, visit tracks before files.
# Otherwise SQLite can scan the entire live-file index for each outer row,
# especially on newly initialized libraries without representative stats.
# CROSS JOIN with ON keeps the same inner-join predicate and pins this order.
_OWNED = {
    "track": ("EXISTS (SELECT 1 FROM lib2_track_files owned_f"
              "         WHERE owned_f.track_id = {alias}.id AND " + _LIVE_FILE + "{one_by_one})"),
    "album": ("EXISTS (SELECT 1 FROM lib2_tracks owned_t"
              "         CROSS JOIN lib2_track_files owned_f ON owned_f.track_id = owned_t.id"
              "        WHERE owned_t.album_id = {alias}.id AND " + _LIVE_FILE + ")"),
    # a release of their own on disk, by the artist page's rule
    # (queries._own_release_ids): filed under them (the album's primary
    # artist), or the co-artist of a joint album (co_lead_sql). Not a
    # guest, and not the lead of a track on a release filed under someone
    # else: #2142's first fix let that in, and a one-track row of 16BL's dj
    # mix or of 12th Planet's PhaseOne single made Rampa and PhaseOne
    # release artists.
    #
    # Two EXISTS, never one with an OR inside: "primary_artist_id = x OR a
    # credit row names x" can't use either index, so SQLite walked every album
    # for every artist (30k x 71k on a big library, minutes per cold Library
    # page load, Nov 4 2026). Each branch here starts from its own index, and
    # the counts only run for a track the artist leads on an album on disk.
    "release_artist": ("(EXISTS (SELECT 1 FROM lib2_albums owned_al"
                       "          JOIN lib2_tracks owned_t ON owned_t.album_id = owned_al.id"
                       "          CROSS JOIN lib2_track_files owned_f ON owned_f.track_id = owned_t.id"
                       "         WHERE owned_al.primary_artist_id = {alias}.id"
                       "           AND " + _LIVE_FILE + ")"
                       " OR EXISTS (SELECT 1 FROM lib2_track_artists owned_ta"
                       "              JOIN lib2_tracks owned_lt ON owned_lt.id = owned_ta.track_id"
                       "              JOIN lib2_albums owned_la ON owned_la.id = owned_lt.album_id"
                       "             WHERE owned_ta.artist_id = {alias}.id"
                       "               AND owned_ta.role = 'primary'"
                       "               AND owned_la.primary_artist_id <> {alias}.id"
                       "               AND EXISTS (SELECT 1 FROM lib2_tracks owned_t"
                       "                   CROSS JOIN lib2_track_files owned_f ON owned_f.track_id = owned_t.id"
                       "                  WHERE owned_t.album_id = owned_la.id"
                       "                    AND " + _LIVE_FILE + ")"
                       "               AND {co_lead}))"),
    # Either credit counts: the album's primary artist and a featured credit on
    # the track are both in the library.
    "artist": ("(EXISTS (SELECT 1 FROM lib2_tracks owned_t"
               "           JOIN lib2_albums owned_al ON owned_al.id = owned_t.album_id"
               "           CROSS JOIN lib2_track_files owned_f ON owned_f.track_id = owned_t.id"
               "          WHERE owned_al.primary_artist_id = {alias}.id AND " + _LIVE_FILE + ")"
               " OR EXISTS (SELECT 1 FROM lib2_tracks owned_t"
               "              JOIN lib2_track_artists owned_ta ON owned_ta.track_id = owned_t.id"
               "              CROSS JOIN lib2_track_files owned_f ON owned_f.track_id = owned_t.id"
               "             WHERE owned_ta.artist_id = {alias}.id AND " + _LIVE_FILE + "))"),
}


def scope_visibility_sql(entity_type: str, alias: str, *, scope=_AMBIENT) -> str:
    """Which rows of ``alias`` this scope may see at all, or "" for no filter.

    Two halves, and both are needed (E-03). A row is visible when a file IN
    SCOPE hangs off it -- otherwise a profile sees the whole house's catalogue
    -- OR when this profile has monitoring intent on it, because a wanted album
    with nothing downloaded yet has no file to be found by and hiding it would
    remove exactly the rows the user is waiting for.

    Empty string when the scope is every library, which is also what a parked
    build gets: the page then filters nothing and shows what it always showed.
    """
    resolved = _resolve_scope(scope)
    if resolved is ANY_OWNER or resolved is None:
        return ""
    entity = str(entity_type or "").strip().lower().rstrip("s")
    if entity not in _OWNED:
        raise ValueError(f"Unknown entity type: {entity_type!r}")
    if not _VALID_IDENTIFIER.match(alias):
        raise ValueError(f"Invalid alias: {alias!r}")
    # the caller's intent: a household member's own wishes are visible to them
    intent = intent_profile_id(scope)
    # Intent at ANY level below the row, from either table. An artist whose
    # only claim is a monitored ALBUM, or a wanted TRACK, is exactly the row a
    # user is waiting for -- checking the artist level alone hid it and made
    # the album unreachable from the page.
    if entity == "artist":
        owns_track = ("SELECT it.id FROM lib2_tracks it"
                      "  JOIN lib2_albums ial ON ial.id = it.album_id"
                      f" WHERE ial.primary_artist_id = {alias}.id")
        intent_sql = (
            f"EXISTS (SELECT 1 FROM lib2_monitor_rules mr"
            f"         WHERE mr.profile_id={intent} AND mr.monitored=1"
            f"           AND ((mr.entity_type='artist' AND mr.entity_id={alias}.id)"
            f"             OR (mr.entity_type='album' AND mr.entity_id IN ("
            f"                   SELECT id FROM lib2_albums WHERE primary_artist_id={alias}.id))"
            f"             OR (mr.entity_type='track' AND mr.entity_id IN ({owns_track}))))"
            f" OR EXISTS (SELECT 1 FROM lib2_wanted_tracks wt"
            f"             WHERE wt.profile_id={intent} AND wt.wanted=1"
            f"               AND wt.track_id IN ({owns_track}))"
        )
    elif entity == "album":
        owns_track = f"SELECT id FROM lib2_tracks WHERE album_id = {alias}.id"
        intent_sql = (
            f"EXISTS (SELECT 1 FROM lib2_monitor_rules mr"
            f"         WHERE mr.profile_id={intent} AND mr.monitored=1"
            f"           AND ((mr.entity_type='album' AND mr.entity_id={alias}.id)"
            f"             OR (mr.entity_type='track' AND mr.entity_id IN ({owns_track}))))"
            f" OR EXISTS (SELECT 1 FROM lib2_wanted_tracks wt"
            f"             WHERE wt.profile_id={intent} AND wt.wanted=1"
            f"               AND wt.track_id IN ({owns_track}))"
        )
    else:
        intent_sql = (
            f"EXISTS (SELECT 1 FROM lib2_monitor_rules mr"
            f"         WHERE mr.entity_type='track' AND mr.entity_id={alias}.id"
            f"           AND mr.profile_id={intent} AND mr.monitored=1)"
            f" OR EXISTS (SELECT 1 FROM lib2_wanted_tracks wt"
            f"             WHERE wt.track_id={alias}.id"
            f"               AND wt.profile_id={intent} AND wt.wanted=1)"
        )
    has_intent = f"({intent_sql})"
    mine = owned_sql(entity, alias, scope=resolved)
    if resolved != "shared":
        # An own library is an exception carved out of the house: it holds what
        # its owner fetched, plus what they asked for and have not got yet.
        return f"({mine} OR {has_intent})"
    # The shared library is the default home, so it is defined by what it is
    # NOT: only a row whose files all belong to someone else drops out. A row
    # with no file at all -- a discography entry, a wishlist artist, anything
    # the catalogue knows and nobody has fetched -- stays, which is the whole
    # page on an install where nobody keeps a library of their own.
    anyones = owned_sql(entity, alias, scope=ANY_OWNER)
    return f"(NOT {anyones} OR {mine} OR {has_intent})"


def entity_visible(conn: Any, entity_type: str, entity_id: int, *, scope=_AMBIENT) -> bool:
    """Does this scope see the row at all? (E-06, one row at a time.)

    An artist is judged across its alias group, like the artist list is; a
    release or track also shows when its artist is in the library -- the rest
    of the discography is there to be wished for.
    """
    entity = str(entity_type or "").strip().lower().rstrip("s")
    table = {"artist": "lib2_artists", "album": "lib2_albums", "track": "lib2_tracks"}[entity]
    visible = scope_visibility_sql(entity, "e", scope=scope)
    if not visible:
        return True
    artist_of = {"artist": "e.id", "album": "e.primary_artist_id",
                 "track": "(SELECT al.primary_artist_id FROM lib2_albums al"
                          " WHERE al.id = e.album_id)"}[entity]
    artist_visible = (f"EXISTS (SELECT 1 FROM lib2_artists pa, lib2_artists va"
                      f" WHERE pa.id = {artist_of}"
                      f"   AND COALESCE(va.canonical_artist_id, va.id)"
                      f"       = COALESCE(pa.canonical_artist_id, pa.id)"
                      f"   AND {scope_visibility_sql('artist', 'va', scope=scope)})")
    if entity != "artist":
        visible = f"({visible}) OR {artist_visible}"
    else:
        visible = artist_visible
    return conn.execute(f"SELECT 1 FROM {table} e WHERE e.id = ? AND ({visible})",
                        (int(entity_id),)).fetchone() is not None


def library_artist_sql(alias: str) -> str:
    """Library membership: live files or monitoring intent, across alias groups and credits.

    The wanted arms are correlated EXISTS, asked only of an artist the owned
    and monitored arms didn't already admit. They used to be one IN list of
    every wanted track; once the upgrade marks every imported file wanted
    that list is the whole library (310k rows), built on every page load, and
    the artist index took 11-17 s on a busy server for the same answer.
    """
    if not _VALID_IDENTIFIER.match(alias):
        raise ValueError(f'Invalid alias: {alias!r}')
    return f"{alias}.id IN ({library_artist_ids_sql()})"


def library_artist_ids_sql() -> str:
    """The canonical ids of every library artist, as a SELECT: the body of
    library_artist_sql's IN list, for a caller that evaluates it once and
    reads the result twice (the artist list's count and its page).

    A credit counts like the album artist: Akon featured on a monitored
    Michael Jackson album is in the library before the file is. A row with
    none of it (a guest on a track nobody wants, a looked-up discography) is
    only a catalogue row."""
    return (f"SELECT COALESCE(va.canonical_artist_id,va.id) FROM lib2_artists va "
            f"WHERE {_member_row_sql('va')}")


def library_index_artist_ids_sql() -> str:
    """The artists the Library page lists (and Watch All counts): the ones with
    a release of their own on disk, a watch, or a wanted release of their own.

    Narrower than library_artist_ids_sql on purpose: that one also takes every
    artist credited on a track you own or want, which is right for "is this
    artist in my library" (their page, search) but turned the index into every
    featured guest -- 23k artists on a library with 6k album artists, and on a
    728-folder library 2,600. 3.6.1's list was the media server's artists,
    album artists. Credit-only artists keep their pages (Featured in your
    library) and stay searchable."""
    intent = intent_profile_id()
    wanted = f"COALESCE(w.wanted, {monitored_sql('track', 't')})=1"
    wanted_join = f"LEFT JOIN lib2_wanted_tracks w ON w.track_id=t.id AND w.profile_id={intent}"
    row = (f"({owned_sql('release_artist', 'va')} OR {monitored_sql('artist', 'va')}=1 "
           f"OR EXISTS (SELECT 1 FROM lib2_albums al JOIN lib2_tracks t ON t.album_id=al.id "
           f"{wanted_join} WHERE al.primary_artist_id=va.id AND {wanted}) "
           f"OR EXISTS (SELECT 1 FROM lib2_albums al JOIN lib2_monitor_rules r ON r.entity_type='album' "
           f"AND r.entity_id=al.id AND r.profile_id={intent} AND r.monitored=1 "
           f"WHERE al.primary_artist_id=va.id))")
    return f"SELECT COALESCE(va.canonical_artist_id,va.id) FROM lib2_artists va WHERE {row}"


def library_member_sql(alias: str) -> str:
    """``alias`` (a canonical artist) is in the library, by the same rule as
    library_artist_ids_sql: asked of one row and its alias members, for a
    caller that checks a handful of artists rather than listing all of them."""
    if not _VALID_IDENTIFIER.match(alias):
        raise ValueError(f'Invalid alias: {alias!r}')
    return (f"({_member_row_sql(alias)} OR EXISTS (SELECT 1 FROM lib2_artists am "
            f"WHERE am.canonical_artist_id={alias}.id AND {_member_row_sql('am')}))")


def _member_row_sql(alias: str) -> str:
    intent = intent_profile_id()
    wanted = f"COALESCE(w.wanted, {monitored_sql('track', 't')})=1"
    wanted_join = f"LEFT JOIN lib2_wanted_tracks w ON w.track_id=t.id AND w.profile_id={intent}"
    return (f"({owned_sql('artist', alias)} OR {monitored_sql('artist', alias)}=1 "
            f"OR EXISTS (SELECT 1 FROM lib2_albums al JOIN lib2_tracks t ON t.album_id=al.id "
            f"{wanted_join} WHERE al.primary_artist_id={alias}.id AND {wanted}) "
            f"OR EXISTS (SELECT 1 FROM lib2_track_artists ta JOIN lib2_tracks t ON t.id=ta.track_id "
            f"{wanted_join} WHERE ta.artist_id={alias}.id AND {wanted}) "
            f"OR EXISTS (SELECT 1 FROM lib2_albums al JOIN lib2_monitor_rules r ON r.entity_type='album' "
            f"AND r.entity_id=al.id AND r.profile_id={intent} AND r.monitored=1 "
            f"WHERE al.primary_artist_id={alias}.id))")


def intent_profile_id(scope=_AMBIENT) -> int:
    """Whose monitoring/wanted state a query in this scope should read.

    Ownership lives on the file, but INTENT -- monitored, wanted -- is already
    keyed per profile in lib2_monitor_rules and lib2_wanted_tracks. The two
    have to agree, or a scoped page shows one profile's files beside another
    profile's "I want this".

    'shared' is the admin profile, an own library is its own profile, and while
    the feature is parked this is 1 whatever the scope says: every caller
    joined `w.profile_id = 1` literally before, and a parked build must read
    exactly the rows it read yesterday.
    """
    resolved = _resolve_scope(scope)
    if resolved is ANY_OWNER or resolved is None or resolved == "shared":
        # a household member reading the shared library keeps their own
        # watchlist and wishlist, as 3.6.1 did and plex/jellyfin do: their
        # rows, not the admin's. only for the caller of a request; a job or
        # an explicitly passed scope speaks for the shared library
        if scope is _AMBIENT:
            member = shared_library_member()
            if member is not None:
                return member
        return 1
    return int(resolved)


def shared_library_member() -> Optional[int]:
    """The calling profile when it is a non-admin reading the shared library
    in a request, else None (an admin, a background job, its own library)."""
    try:
        from flask import has_request_context
        if not has_request_context():
            return None
        from core.profile_context import get_current_profile_id, is_admin_request
        pid = get_current_profile_id()
        if not pid or int(pid) == 1 or is_admin_request():
            return None
        from core.library_scope import library_scope_for_profile
        return int(pid) if library_scope_for_profile(int(pid)) == "shared" else None
    except Exception:  # noqa: BLE001 - unknown caller: the shared library's intent
        return None


def monitored_sql(entity_type: str, alias: str, *, scope=_AMBIENT) -> str:
    """The monitored flag of ``alias`` as this scope sees it.

    The ``monitored`` column on the catalogue row is the SHARED library's
    intent (Guide §2.6: the admin's), and it is what the shared library reads.
    An own library reads its profile's rule instead -- and nothing, when that
    profile never set one: another library's monitoring is not its own.
    """
    if not _VALID_IDENTIFIER.match(alias):
        raise ValueError(f"Invalid alias: {alias!r}")
    entity = str(entity_type or "").strip().lower().rstrip("s")
    if entity not in _OWNED:
        raise ValueError(f"Unknown entity type: {entity_type!r}")
    intent = intent_profile_id(scope)
    if intent == 1:
        return f"{alias}.monitored"
    return (f"COALESCE((SELECT mr.monitored FROM lib2_monitor_rules mr"
            f" WHERE mr.entity_type='{entity}' AND mr.entity_id={alias}.id"
            f" AND mr.profile_id={int(intent)}), 0)")


def scoped_monitored(conn: Any, entity_type: str, ids: Iterable[Any], *,
                     scope=_AMBIENT):
    """``{id: bool}`` for rows read with ``SELECT *``, where ``monitored_sql``
    cannot be spliced in -- or None when the scope reads the global column
    unchanged (the shared library, and every install without own libraries)."""
    intent = intent_profile_id(scope)
    if intent == 1:
        return None
    entity = str(entity_type or "").strip().lower().rstrip("s")
    wanted = {int(i) for i in ids if i is not None}
    out = {i: False for i in wanted}
    unique = list(wanted)
    for start in range(0, len(unique), _CHUNK):
        part = unique[start:start + _CHUNK]
        marks = ",".join("?" for _ in part)
        for eid, mon in conn.execute(
                f"SELECT entity_id, monitored FROM lib2_monitor_rules"
                f" WHERE entity_type=? AND profile_id=? AND entity_id IN ({marks})",
                (entity, int(intent), *part)):
            out[int(eid)] = bool(mon)
    return out


def owned_sql(entity_type: str, alias: str, *, scope=_AMBIENT, one_by_one: bool = False) -> str:
    """SQL predicate: ``alias`` is a row the caller actually owns.

    ``alias`` is an internal literal like ``t`` or ``e``; validated as an
    identifier because it is interpolated, same reasoning as above. ``scope``
    says whose library counts -- see ANY_OWNER above; pass it explicitly from
    anything that must see every library regardless of who is asking.

    ``one_by_one`` is for a query that walks tracks in an index's order and
    stops at a LIMIT: each one is looked up as the walk gets to it. From 3.51
    (docker has 3.54) sqlite turns a one-table EXISTS into a join and reads
    every file first to filter it, 1.5 s for the newest 50 of 300k songs. A
    LIMIT inside keeps it an EXISTS. Everywhere else the join is the faster one.
    """
    if not _VALID_IDENTIFIER.match(alias):
        raise ValueError(f"Invalid alias: {alias!r}")
    key = str(entity_type or "").strip().lower().rstrip("s")
    if key not in _OWNED:
        raise ValueError(f"Unknown entity type: {entity_type!r}")
    return _OWNED[key].format(alias=alias, owner=owner_clause(scope),
                              one_by_one=" LIMIT 1" if one_by_one else "",
                              co_lead=co_lead_sql(f"{alias}.id", "owned_la", "owned"))


def co_lead_sql(artist: str, album: str, prefix: str) -> str:
    """``artist`` (an id expression, used several times) co-leads ``album``:
    the lead credit on more than half its tracks, each one either shared
    with the album's own artist (both credited primary, "A & B") or backed
    by an album credit marked primary. The album's size is the larger of the
    rows we hold and what the provider says, so one track held of a
    17-track mix is not most of it.

    A joint album is theirs too; a guest's tracks are not (#2142). Leading a
    track alone is a guest: Rampa leads track 8 of 16BL's mix, PhaseOne
    leads the single 12th Planet's album artist tag files under 12th Planet.
    An album credit marked primary alone is a guest too: plex-era rows carry
    it (Nate Dogg on a 2Pac album). ``prefix`` keeps the inner aliases apart
    from the caller's."""
    for name in (album, prefix):
        if not _VALID_IDENTIFIER.match(name):
            raise ValueError(f"Invalid alias: {name!r}")
    p = prefix
    return (f"2 * (SELECT COUNT(*) FROM lib2_tracks {p}_ct"
            f"       JOIN lib2_track_artists {p}_ca"
            f"         ON {p}_ca.track_id = {p}_ct.id"
            f"        AND {p}_ca.artist_id = {artist}"
            f"        AND {p}_ca.role = 'primary'"
            f"      WHERE {p}_ct.album_id = {album}.id"
            f"        AND (EXISTS (SELECT 1 FROM lib2_track_artists {p}_cp"
            f"                      WHERE {p}_cp.track_id = {p}_ct.id"
            f"                        AND {p}_cp.artist_id = {album}.primary_artist_id"
            f"                        AND {p}_cp.role = 'primary')"
            f"             OR EXISTS (SELECT 1 FROM lib2_album_artists {p}_cb"
            f"                         WHERE {p}_cb.album_id = {album}.id"
            f"                           AND {p}_cb.artist_id = {artist}"
            f"                           AND {p}_cb.role = 'primary')))"
            f" > MAX((SELECT COUNT(*) FROM lib2_tracks {p}_nt"
            f"         WHERE {p}_nt.album_id = {album}.id),"
            f"       COALESCE({album}.expected_track_count, 0))")


def separated(scope):
    """``scope`` as given -- or ANY_OWNER when nobody keeps a library of their
    own, which an explicit scope does not check by itself: an explicit
    'shared' on a single-library install must add no clause at all."""
    if scope is _AMBIENT:
        return scope
    try:
        from core.library_scope import SCOPE_PARKED, any_own_library_exists
        if SCOPE_PARKED or not any_own_library_exists():
            return ANY_OWNER
    except Exception:  # noqa: BLE001 - unreadable: do not filter
        return ANY_OWNER
    return scope


def in_library_sql(entity_type: str, alias: str, *, scope=_AMBIENT) -> str:
    """`` AND <alias has a live file in this library>`` for the "do we already
    have this" matchers, or "" when nothing separates libraries or the caller
    asks for all of them -- then the matcher reads exactly as before (#1199).
    The catalogue row is shared; having it means having a file of it here."""
    scope = separated(scope)
    if not owner_clause(scope):
        return ""
    return f" AND {owned_sql(entity_type, alias, scope=scope)}"


def owned_in_library_sql(entity_type: str, alias: str, *, scope=_AMBIENT) -> str:
    """`` AND <alias has a live file in this library>`` for the "do we already
    have this" matchers, ALWAYS, single library or not.

    in_library_sql adds nothing on a single-library install, which was right
    while every catalogue row had a file. It doesn't anymore: completeness
    fills an album's missing slots, discography and wanted rows land too, and
    a matcher that counted those as owned skipped the download for good."""
    return f" AND {owned_sql(entity_type, alias, scope=separated(scope))}"


def server_path_sql(column: str) -> str:
    """the path a media server reported, NULL when it is no place on a disk.
    navidrome makes one up from the tags unless Report Real Path is on:
    Artist/Album/01-02 - Title.flac, a file that isn't there (#3187)."""
    if not re.match(r"^[A-Za-z_]+\.[A-Za-z_]+$", column):
        raise ValueError(f"Invalid column: {column!r}")
    return (f"(CASE WHEN SUBSTR({column}, 1, 1) IN ('/', '\\') OR {column} GLOB '[A-Za-z]:*'"
            f" THEN {column} END)")


def scoped_primary_file_join(track_alias: str, file_alias: str, *, scope=_AMBIENT) -> str:
    """The ON condition joining a track to the file a matcher reports: the
    primary flag, or -- when libraries are separated -- the best file of THIS
    library, since the flag is one per track across all of them."""
    for alias in (track_alias, file_alias):
        if not _VALID_IDENTIFIER.match(alias):
            raise ValueError(f"Invalid alias: {alias!r}")
    owner = owner_clause(scope, column="pf.owner_profile_id")
    if not owner:
        return (f"{file_alias}.track_id = {track_alias}.id AND {file_alias}.is_primary = 1"
                f" AND COALESCE({file_alias}.file_state, 'active') <> 'deleted'")
    from core.library2.track_files import primary_order
    return (f"{file_alias}.id = (SELECT pf.id FROM lib2_track_files pf"
            f" WHERE pf.track_id = {track_alias}.id"
            f" AND COALESCE(pf.file_state, 'active') <> 'deleted'{owner}"
            f" ORDER BY {primary_order('pf')} LIMIT 1)")


#: the active-server name of standalone mode, where SoulSync's own files are the library
STANDALONE_SERVER = "soulsync"


def on_server_sql(entity_type: str, alias: str, server_source: Optional[str], *, bulk_artists=False) -> tuple:
    """``(sql, params)``: ``alias`` is on ``server_source``, by a mapping or
    by the row's own stamp.

    standalone has no server to recognise anything, so a row nobody stamped
    (full refresh, an import made under another mode) counts as its own.
    the callers still ask for a live file, so a fileless catalogue row never
    passes (#2111)."""
    if not _VALID_IDENTIFIER.match(alias) or entity_type not in ("artist", "album", "track"):
        raise ValueError(f"Invalid on_server_sql args: {entity_type!r} {alias!r}")
    params: list = [server_source, server_source]
    if entity_type == "artist" and bulk_artists:
        # Whole-server counts otherwise walk every artist by name, then
        # probe mappings and fetch each artist row to check its stamp.
        unstamped = " OR server_source IS NULL" if server_source == STANDALONE_SERVER else ""
        return (f"{alias}.id IN (SELECT id FROM lib2_artists WHERE server_source=?{unstamped} "
                "UNION ALL SELECT entity_id FROM lib2_media_server_mappings "
                "WHERE entity_type='artist' AND server_source=?)", params)

    # A scan stamps most rows directly. SQLite can stop at the cheap
    # comparison and skip the correlated mapping lookup for those rows.
    sql = f"({alias}.server_source=?"
    if server_source == STANDALONE_SERVER:
        sql += f" OR {alias}.server_source IS NULL"
    sql += (" OR EXISTS (SELECT 1 FROM lib2_media_server_mappings m "
            f"WHERE m.entity_type='{entity_type}' AND m.entity_id={alias}.id AND m.server_source=?)")
    # #2332: the secondary library folder (holiday music) is SoulSync's own
    # library too. a server account that can't see it (navidrome with the
    # library hidden off season) would otherwise make every album in it look
    # missing, and the wishlist would download it all again into the main folder
    # the same for every other library folder a rule files albums in
    prefixes = _secondary_prefixes()
    if prefixes and entity_type in ("album", "track"):
        track_match = (f"f2.track_id = {alias}.id" if entity_type == "track" else
                       f"f2.track_id IN (SELECT t2.id FROM lib2_tracks t2 WHERE t2.album_id = {alias}.id)")
        in_folder = " OR ".join("substr(f2.path, 1, ?) = ?" for _ in prefixes)
        sql += (f" OR EXISTS (SELECT 1 FROM lib2_track_files f2 WHERE {track_match}"
                " AND COALESCE(f2.file_state, 'active') = 'active'"
                f" AND ({in_folder}))")
        for prefix in prefixes:
            params += [len(prefix), prefix]
    return sql + ")", params


def _secondary_prefixes() -> list:
    """every library folder a rule files albums in, as path prefixes. empty
    when none is on"""
    try:
        from core.library_rules import secondary_roots
        from core.library2.library_roots import normalize_prefix
        return [p for p in (normalize_prefix(root) for root in secondary_roots()) if p]
    except Exception:  # noqa: BLE001 - no rules, no extra folder
        return []


__all__ = ["ANY_OWNER", "in_library_sql", "is_lock_error", "library_index_artist_ids_sql", "one_change", "owned_in_library_sql", "intent_profile_id", "library_artist_sql", "library_member_sql", "monitored_sql", "on_server_sql", "owned_sql",
           "owner_clause", "STANDALONE_SERVER", "scoped_primary_file_join",
           "scope_visibility_sql", "scoped_monitored", "select_existing_ids"]
