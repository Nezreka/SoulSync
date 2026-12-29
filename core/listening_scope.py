"""whose listening history a profile reads and writes (#1293).

one table, a few piles. every play lands in the shared pile (owner 1, the
admin's) unless the profile has its own listenbrainz or last.fm connected. then
that history and its web-player plays are its own pile, and its stats,
recently played and discovery read only that.

a profile without either keeps reading and writing the shared pile, same as
before this existed. nobody's page goes empty on update.

the admin always reads the shared pile. the media-server poll, the global
last.fm/listenbrainz imports and the scrobbler all live there, and a navidrome
admin can't see anyone else's plays anyway, which is the whole reason for this.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Dict, FrozenSet, Iterator, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("listening_scope")

SHARED_OWNER = 1
# plays by a media-server account no profile is linked to: kept, in nobody's
# pile, until a profile links that account and claims them
UNCLAIMED = 0

# the accounts that make a pile a profile's own. listenbrainz is a token,
# last.fm is just a username (its scrobbles are public, the app's key reads them)
ACCOUNT_COLUMNS = {
    'listenbrainz': 'listenbrainz_token',
    'lastfm': 'lastfm_username',
}
_HAS_ACCOUNT = " OR ".join(
    f"({col} IS NOT NULL AND {col} != '')" for col in ACCOUNT_COLUMNS.values()
)

# a profile linked to its own media-server account owns a pile too: the
# server's history says who played what, so its plays are its own (a kid's
# katy perry stays out of the admin's stats and mixes)
MEDIA_ACCOUNT_COLUMNS = ('plex_account_id', 'plex_home_user_id')

# jellyfin: the poll reads each linked profile's jellyfin user as well as the
# app's own, and records the app's user here. a profile linked to that same
# user shares the pile instead of owning an empty one, and with jellyfin not
# the server being read (no key) a jellyfin link owns nothing
JELLYFIN_OWNER_KEY = 'jellyfin_owner_user_id'
_JELLYFIN_OWNS_PILE = (
    "(jellyfin_user_id IS NOT NULL AND jellyfin_user_id != '' AND EXISTS ("
    f"SELECT 1 FROM metadata WHERE key = '{JELLYFIN_OWNER_KEY}' "
    "AND value != '' AND value != jellyfin_user_id))"
)


# a profile that imported its own history from a file (a spotify privacy
# export) owns a pile too: those plays are that person's, never the admin's
HISTORY_IMPORT_COLUMN = 'history_import_pile'


def _owns_pile_sql(conn) -> str:
    """the "this profile has its own pile" condition, for the columns this
    schema has (an old one may not have the plex ones yet)"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()}
    parts = [_HAS_ACCOUNT]
    parts += [f"({c} IS NOT NULL AND {c} != '')" for c in MEDIA_ACCOUNT_COLUMNS if c in cols]
    if HISTORY_IMPORT_COLUMN in cols:
        parts.append(f"COALESCE({HISTORY_IMPORT_COLUMN}, 0) = 1")
    if 'jellyfin_user_id' in cols:
        parts.append(_JELLYFIN_OWNS_PILE)
    return " OR ".join(parts)


def listening_owner(database, profile_id: Optional[int]) -> int:
    """the pile a profile reads and writes. SHARED_OWNER unless it has its own
    listenbrainz or last.fm. no profile (a background job, a test) means the
    shared pile, never everyone's."""
    try:
        pid = int(profile_id) if profile_id is not None else SHARED_OWNER
    except (TypeError, ValueError):
        return SHARED_OWNER
    if pid == SHARED_OWNER:
        return SHARED_OWNER
    conn = None
    try:
        conn = database._get_connection()
        row = conn.execute(
            f"SELECT 1 FROM profiles WHERE id = ? AND ({_owns_pile_sql(conn)})", (pid,),
        ).fetchone()
        return pid if row else SHARED_OWNER
    except Exception as e:
        # can't tell, so read the shared pile. that's what everyone read before.
        logger.debug("listening owner lookup failed for profile %s: %s", pid, e)
        return SHARED_OWNER
    finally:
        if conn is not None:
            conn.close()


def listening_owners(database) -> List[int]:
    """every pile that exists: the shared one plus each profile with its own."""
    owners = [SHARED_OWNER]
    conn = None
    try:
        conn = database._get_connection()
        rows = conn.execute(
            f"SELECT id FROM profiles WHERE ({_owns_pile_sql(conn)}) AND id != ? ORDER BY id",
            (SHARED_OWNER,),
        ).fetchall()
        owners.extend(int(r[0]) for r in rows)
    except Exception as e:
        logger.debug("listening owners lookup failed: %s", e)
    finally:
        if conn is not None:
            conn.close()
    return owners


def profiles_with_account(database, service: str) -> List[int]:
    """the profiles (never the admin) with their own account on one service.
    each importer only runs for these, a last.fm-only pile has no listenbrainz
    to import."""
    col = ACCOUNT_COLUMNS[service]
    conn = None
    try:
        conn = database._get_connection()
        rows = conn.execute(
            f"SELECT id FROM profiles WHERE {col} IS NOT NULL AND {col} != '' AND id != ? ORDER BY id",
            (SHARED_OWNER,),
        ).fetchall()
        return [int(r[0]) for r in rows]
    except Exception as e:
        logger.debug("%s profiles lookup failed: %s", service, e)
        return []
    finally:
        if conn is not None:
            conn.close()


def has_own_account(database, profile_id: Optional[int], service: str) -> bool:
    try:
        pid = int(profile_id)
    except (TypeError, ValueError):
        return False
    return pid != SHARED_OWNER and pid in profiles_with_account(database, service)


def owner_clause(owner: Optional[int], alias: str = "") -> str:
    """sql for "this pile only". the unary + keeps sqlite off any index on the
    column, the owner filter is never selective enough to drive a query and
    letting it pick one is how #1199's searches went 2ms to 18s."""
    try:
        owner_i = int(owner) if owner is not None else SHARED_OWNER
    except (TypeError, ValueError):
        owner_i = SHARED_OWNER
    prefix = f"{alias}." if alias else ""
    return f"+{prefix}profile_id = {owner_i}"


# -- plays kept for taste only ----------------------------------------------

# an imported spotify history can be kept out of stats and your year and only
# feed taste (mixes, recommendations). its plays are ordinary history rows
# under this source; a stats reader leaves them out for the piles that chose
# taste only, every other reader sees them.
TASTE_ONLY_SOURCE = 'spotify_export'
TASTE_ONLY_TABLE = 'spotify_history_imports'
# every history import that can be kept for taste only: its source -> the
# table holding each pile's choice (youtube music takeout works the same way)
TASTE_ONLY_SOURCES = {
    TASTE_ONLY_SOURCE: TASTE_ONLY_TABLE,
    'youtube_music_takeout': 'youtube_history_imports',
}

_STATS_VIEW: contextvars.ContextVar = contextvars.ContextVar('listening_stats_view', default=None)


def taste_only_sources(database) -> Dict[int, FrozenSet[str]]:
    """pile -> the imported sources it keeps out of stats"""
    out: Dict[int, set] = {}
    conn = None
    try:
        conn = database._get_connection()
        for source, table in TASTE_ONLY_SOURCES.items():
            try:
                rows = conn.execute(f"SELECT profile_id FROM {table} WHERE include_in_stats = 0").fetchall()
            except Exception as e:  # noqa: BLE001 - no table yet: nothing is taste only
                logger.debug("taste-only piles lookup failed for %s: %s", source, e)
                continue
            for (owner,) in rows:
                out.setdefault(int(owner), set()).add(source)
    except Exception as e:  # noqa: BLE001
        logger.debug("taste-only piles lookup failed: %s", e)
    finally:
        if conn is not None:
            conn.close()
    return {k: frozenset(v) for k, v in out.items()}


def taste_only_owners(database) -> FrozenSet[int]:
    """the piles that keep some imported history out of stats"""
    return frozenset(taste_only_sources(database))


@contextmanager
def stats_view(database) -> Iterator[None]:
    """history read inside this is drawing stats (the stats page, its cache,
    your year). a pile's taste-only plays stay out of it."""
    token = _STATS_VIEW.set(taste_only_sources(database))
    try:
        yield
    finally:
        _STATS_VIEW.reset(token)


def stats_exclusion_sql(owner: Optional[int], alias: str = "") -> str:
    """" AND ..." that drops taste-only plays when a stats view is drawing
    this pile, else ''. outside stats_view it is always ''."""
    hidden = _STATS_VIEW.get()
    if not hidden:
        return ""
    try:
        owner_i = int(owner) if owner is not None else SHARED_OWNER
    except (TypeError, ValueError):
        owner_i = SHARED_OWNER
    sources = hidden.get(owner_i)
    if not sources:
        return ""
    prefix = f"{alias}." if alias else ""
    if len(sources) == 1:
        return f" AND {prefix}server_source != '{next(iter(sources))}'"
    listed = ", ".join(f"'{src}'" for src in sorted(sources))
    return f" AND {prefix}server_source NOT IN ({listed})"


def stats_owner_clause(owner: Optional[int], alias: str = "") -> str:
    """owner_clause for a stats reader: the pile, less its taste-only plays
    while a stats view is on."""
    return owner_clause(owner, alias) + stats_exclusion_sql(owner, alias)


def play_duration_sql(alias: str = "") -> str:
    """sql for how long one play lasted, in ms.

    only web-player plays carry a duration. plex, last.fm and listenbrainz
    plays come in without one, so 689 plays summed to 45 minutes. those fall
    back to the length of the library track the play is linked to. Ours: that
    link is ``lib2_track_id`` (``db_track_id`` is the media server's id), a
    primary-key lookup on lib2_tracks.
    """
    col = f"{alias}." if alias else "listening_history."
    return (f"(CASE WHEN {col}duration_ms > 0 THEN {col}duration_ms "
            f"ELSE COALESCE((SELECT _pt.duration FROM lib2_tracks _pt "
            f"WHERE _pt.id = {col}lib2_track_id), 0) END)")


def total_play_ms_sql(rows: str) -> str:
    """sql aggregate for the summed length of the plays in `rows`, the same
    number as SUM(play_duration_sql()) over them.

    play_duration_sql looks the track up once per play. over a whole history
    that's 150k lookups for 11k distinct tracks. this counts the fallback
    plays per track first and looks each track up once.

    `rows` names the table or cte the outer SELECT reads (it needs
    duration_ms and lib2_track_id). it's read twice, so make it a MATERIALIZED
    cte of the plays you want or the history gets scanned twice."""
    return (
        "(COALESCE(SUM(CASE WHEN duration_ms > 0 THEN duration_ms END), 0) + "
        "COALESCE((SELECT SUM(_pp.n * COALESCE(_pt.duration, 0)) FROM ("
        f"SELECT lib2_track_id AS tid, COUNT(*) AS n FROM {rows} "
        # the plays play_duration_sql sends to the track, null duration included
        "WHERE NOT COALESCE(duration_ms > 0, 0) AND lib2_track_id IS NOT NULL "
        "GROUP BY lib2_track_id) _pp "
        "JOIN lib2_tracks _pt ON _pt.id = _pp.tid), 0))"
    )


def owner_key(base: str, owner: Optional[int]) -> str:
    """a metadata key per pile. the shared pile keeps the old bare key so every
    cache and import state written before this still reads."""
    try:
        owner_i = int(owner) if owner is not None else SHARED_OWNER
    except (TypeError, ValueError):
        owner_i = SHARED_OWNER
    return base if owner_i == SHARED_OWNER else f"{base}_p{owner_i}"


# every metadata key a pile owns. owner_key() suffixes each for a profile's own
# pile. keep this in step with the stats cache and the listenbrainz importer.
STATS_CACHE_RANGES = ('7d', '30d', '12m', 'all')

# a range is whole days in the user's own time: today and the 6 before it, this
# month and the 11 before it. counted back from this very minute, the oldest bar
# of the chart lost its plays hour by hour (30 at noon, 4 by the evening), and a
# listenbrainz sync that redrew the page looked like it had deleted them (#3065)
_RANGE_BACK = {'7d': ('day', 6, 13, '-7 days'), '30d': ('day', 29, 59, '-30 days'),
               '12m': ('month', 11, 23, '-12 months')}


def range_start_sql(time_range: str) -> Optional[str]:
    """where a range starts, as sql for a utc played_at. None: no start ('all')"""
    if time_range not in _RANGE_BACK:
        return None
    unit, back, _before, _length = _RANGE_BACK[time_range]
    return f"datetime('now', 'localtime', 'start of {unit}', '-{back} {unit}s', 'utc')"


def range_before_sql(time_range: str) -> Optional[Tuple[str, str]]:
    """(from, up to) of the period before a range, for "vs the last one". as long
    as this one is so far: today isn't over, so its last day stops at this hour too"""
    if time_range not in _RANGE_BACK:
        return None
    unit, _back, before, length = _RANGE_BACK[time_range]
    return (f"datetime('now', 'localtime', 'start of {unit}', '-{before} {unit}s', 'utc')",
            f"datetime('now', '{length}')")
PILE_KEY_BASES = (
    *(f'stats_cache_{r}' for r in STATS_CACHE_RANGES),
    'stats_cache_recent',
    'stats_cache_year',
    'listenbrainz_listening_import_state',
    'lastfm_listening_import_state',
)


def pile_cache_keys(owner: Optional[int]) -> List[str]:
    """just the stats caches of a profile's pile, not any importer's state."""
    return [k for k in pile_keys(owner) if not k.startswith(IMPORT_STATE_PREFIXES)]


IMPORT_STATE_PREFIXES = ('listenbrainz_listening_import_state', 'lastfm_listening_import_state')


def pile_keys(owner: Optional[int]) -> List[str]:
    """a profile pile's metadata keys, for wiping it. never the shared pile's."""
    try:
        owner_i = int(owner)
    except (TypeError, ValueError):
        return []
    if owner_i == SHARED_OWNER:
        return []
    return [owner_key(base, owner_i) for base in PILE_KEY_BASES]


# -- plays by media-server account (#plex per-user history) ------------------

# plex reports the server owner's own plays as account 1, everyone else under
# their plex.tv user id (checked against a live server, Oct 2026)
PLEX_OWNER_ACCOUNT = '1'


def media_account_owners(database, server_source: str) -> dict:
    """{server account id: pile} for every profile linked to an account on
    this server (plex and jellyfin); the app's own account is the shared pile"""
    if server_source == 'plex':
        owners = {PLEX_OWNER_ACCOUNT: SHARED_OWNER}
        columns = MEDIA_ACCOUNT_COLUMNS
    elif server_source == 'jellyfin':
        try:
            app_user = database.get_metadata(JELLYFIN_OWNER_KEY)
        except Exception:  # noqa: BLE001 - no owner known: nothing to attribute
            app_user = None
        if not app_user:
            return {}
        owners = {str(app_user): SHARED_OWNER}
        columns = ('jellyfin_user_id',)
    else:
        return {}
    conn = None
    try:
        conn = database._get_connection()
        cols = {r[1] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()}
        # sign-in's own record first, then the home-user link; lowest id wins
        # a tie, so two profiles on one account can't split its plays.
        # review 5 R5-A-2: this read ORDER BY id DESC, and setdefault keeps
        # the first row seen, so the highest id won
        for col in [c for c in columns if c in cols]:
            for pid, account in conn.execute(
                    f"SELECT id, {col} FROM profiles WHERE {col} IS NOT NULL AND {col} != '' "
                    f"AND id != ? ORDER BY id", (SHARED_OWNER,)).fetchall():
                owners.setdefault(str(account), int(pid))
    except Exception as e:
        logger.debug("media account owners lookup failed: %s", e)
    finally:
        if conn is not None:
            conn.close()
    return owners


def media_account_owner(owners: dict, account_id) -> int:
    """the pile a play by this server account belongs to. no account (a
    server that doesn't say, an old row) = the shared pile, as before"""
    if account_id is None or account_id == '':
        return SHARED_OWNER
    return owners.get(str(account_id), UNCLAIMED)


def reattribute_media_plays(database, server_source: str = 'plex', *, written_as: str = '') -> int:
    """re-file every play whose account now belongs to a different pile: a
    profile linked (or unlinked) since, or rows from before accounts were
    kept. returns how many plays moved. the same play already sitting in the
    target pile wins and the stray copy goes. written_as is the source on the
    rows when it isn't the server's own name"""
    owners = media_account_owners(database, server_source)
    if not owners:
        return 0
    server_source = written_as or server_source
    conn = None
    moved = 0
    try:
        conn = database._get_connection()
        accounts = [r[0] for r in conn.execute(
            "SELECT DISTINCT server_account_id FROM listening_history "
            "WHERE server_source = ? AND server_account_id IS NOT NULL", (server_source,)).fetchall()]
        for account in accounts:
            pile = media_account_owner(owners, account)
            # runs on every listening poll: read first, and write (taking
            # the write lock) only when a play is actually in the wrong pile
            if conn.execute(
                    "SELECT 1 FROM listening_history WHERE server_source = ? "
                    "AND server_account_id = ? AND profile_id != ? LIMIT 1",
                    (server_source, account, pile)).fetchone() is None:
                continue
            cur = conn.execute(
                "UPDATE OR IGNORE listening_history SET profile_id = ? "
                "WHERE server_source = ? AND server_account_id = ? AND profile_id != ?",
                (pile, server_source, account, pile))
            moved += cur.rowcount
            # anything left in the wrong pile collided with the same play
            # already filed right: a duplicate
            conn.execute(
                "DELETE FROM listening_history "
                "WHERE server_source = ? AND server_account_id = ? AND profile_id != ?",
                (server_source, account, pile))
        conn.commit()
    except Exception as e:
        logger.error("re-filing %s plays by account failed: %s", server_source, e)
        if conn is not None:
            conn.rollback()
        return 0
    finally:
        if conn is not None:
            conn.close()
    if moved:
        logger.info("re-filed %d %s plays into their accounts' piles", moved, server_source)
        # what each pile keeps out of its taste, for the plays it now has
        from core.personalized.left_out import again
        for pile in {media_account_owner(owners, account) for account in accounts}:
            again(database, pile)
    return moved
