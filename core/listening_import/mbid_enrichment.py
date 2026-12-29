"""Background recording-MBID enrichment for keyless listening plays.

MetaSync DESIGN-LISTEN-TRACK-SIGNALS.md §4, supply fix 3: plays that
are still keyless after import retention (an attested id stored on the
play) and the library join (an id borrowed from ``lib2_tracks``) are
resolved by SoulSync's existing playlist-track matcher — the waterfall
in ``core.exports.export_sources.build_resolve_fn`` (persistent cache
→ library DB → file tags → live MusicBrainz), the same machinery that
auto-matches playlist tracks, with the same conservatism: it floors at
``match_recording``'s confidence threshold and refuses repair-flagged
ids, so a doubtful track stays unmatched rather than polluting a
privacy-sensitive signal.

Answers are cached per unique track in ``listening_mbid_matches`` —
matches AND no-matches — so the (possibly network) matcher runs at
most once per track per freshness window instead of once per play.
Permanence has one exception, on purpose: the waterfall's first rung
is its persistent export cache, which is deliberately NOT repair-gated
(see build_resolve_fn's own note — a cache row written before the gate
existed can be poisoned). A hit whose source is that cache rung is
therefore only SOFT in the ledger: it stamps plays and serves for the
freshness window, then the track is resolved again, so purging or
correcting the cache actually dislodges it. A hit from a gated rung —
library DB, file tags, ISRC, or MusicBrainz itself — is permanent;
any other source label fails soft like the cache's. A stamped play
keeps its id (first attested id wins, the same rule the import dedup
keeps); a corrected ledger answer applies to plays that are still
keyless and to future plays.

A miss is retried after the freshness window (30 days): MusicBrainz
grows. The window matches the matcher's own negative-cache discipline
(mbid_resolver.NO_MATCH_TTL_DAYS). A "miss" while MusicBrainz is down
isn't one, it's never written down and the song is asked again.

Only the SHARED pile is enriched: it is the only pile the track
endpoint reads, and spending matcher calls on plays that can never be
reported would be waste pointed at someone else's history. A play
whose library track already lends an id is not a candidate at all —
the endpoint's join covers it, and the library's word outranks the
matcher's.

Candidate selection pre-filters the dominant cost in SQL: a track
with a FRESH MISS in the ledger (the never-matching backlog, the
steady state of any large history) never reaches Python — the ledger
stores the raw artist/title/album it last answered for so the join
can see it. Hits still pass through: a hit has stamp duty (a new play
of a known track is stamped from the ledger, free), and the
normalized-key ledger check in Python remains the authority for the
case-variant triples the raw join cannot see.

This runs as background enrichment on the listening stats worker's
cadence (core/listening_stats_worker.py). It is NEVER called from the
endpoint's request path: the endpoint only reads what is already
stored.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# One resolution attempt per unique keyless track per pass batch.
DEFAULT_BATCH = 40
# A cached miss — and a cached SOFT hit (see the module docstring) —
# is retried after this long. Matches mbid_resolver.NO_MATCH_TTL_DAYS.
MISS_RETRY_DAYS = 30
# this many songs without an answer and musicbrainz is down, not picky
GIVE_UP_AFTER = 3
# set once a node has read the endpoint: from then on the ids are of use
ASKED_KEY = "listening_track_activity_asked"
# The rungs whose hits ARE permanent: each is repair-gated or is
# MusicBrainz itself (labels from core.exports.mbid_resolver). Any
# other label — the cache, none, something a future rung invents —
# fails soft and is treated as soft until it proves gated.
GATED_SOURCES = frozenset({"db", "file", "isrc", "musicbrainz"})

_KEY_SEP = "\x1f"

# The keyless predicate, shared by the candidate query and the stamp
# re-check: no stored id, and no library id to borrow. A play that
# fails either half is not the matcher's business.
_KEYLESS_WHERE = """
    (h.musicbrainz_recording_id IS NULL OR h.musicbrainz_recording_id = '')
    AND (t.musicbrainz_id IS NULL OR t.musicbrainz_id = '')
"""


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def track_key(artist: Any, title: Any, album: Any) -> str:
    """The ledger key for one unique track: normalized (artist, title,
    album). Album is part of the key so a live cut never inherits the
    studio recording's answer; normalization merges the casing and
    spacing variants imports arrive with."""
    return _KEY_SEP.join((_norm(artist), _norm(title), _norm(album)))


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _ensure_ledger(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS listening_mbid_matches (
            track_key TEXT PRIMARY KEY,
            recording_mbid TEXT,
            source TEXT,
            raw_artist TEXT,
            raw_title TEXT,
            raw_album TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(listening_mbid_matches)")}
    for col in ("raw_artist", "raw_title", "raw_album"):
        if col not in cols:
            conn.execute(f"ALTER TABLE listening_mbid_matches ADD COLUMN {col} TEXT")
    conn.commit()


def _ledger_state(
    conn: sqlite3.Connection, key: str, now: datetime,
) -> Tuple[str, Optional[str]]:
    """(state, mbid) for one track key. States: ``hit`` (permanent
    answer), ``soft_hit`` (cache-rung answer, still fresh), ``miss``
    (cached no-match, still fresh), ``stale`` (an answer exists but its
    freshness window has closed — resolve again), ``absent``."""
    row = conn.execute(
        "SELECT recording_mbid, source, updated_at FROM listening_mbid_matches "
        "WHERE track_key = ?",
        (key,),
    ).fetchone()
    if row is None:
        return "absent", None
    mbid, source, updated_at = row
    fresh = False
    try:
        stamp = datetime.strptime(updated_at, "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc)
        fresh = now - stamp < timedelta(days=MISS_RETRY_DAYS)
    except (TypeError, ValueError):
        fresh = False
    if mbid:
        if source in GATED_SOURCES:
            return "hit", mbid
        return ("soft_hit", mbid) if fresh else ("stale", mbid)
    return ("miss", None) if fresh else ("stale", None)


def _ledger_write(
    conn: sqlite3.Connection, key: str, group: Dict[str, Any],
    mbid: Optional[str], source: Optional[str],
) -> None:
    # The raw triple is stored AS IT CAME from the history rows (NULLs
    # included), not the coerced group values: the candidate query's
    # pre-filter joins on it with IS, and '' IS NULL is false — a
    # coerced empty string would quietly exempt NULL-album tracks
    # from ever being pre-filtered.
    raw_artist, raw_title, raw_album = group["triples"][0]
    conn.execute(
        "INSERT INTO listening_mbid_matches (track_key, recording_mbid, source, "
        "raw_artist, raw_title, raw_album, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(track_key) DO UPDATE SET recording_mbid = excluded.recording_mbid, "
        "source = excluded.source, raw_artist = excluded.raw_artist, "
        "raw_title = excluded.raw_title, raw_album = excluded.raw_album, "
        "updated_at = excluded.updated_at",
        (key, mbid, source, raw_artist, raw_title, raw_album, _now()),
    )
    conn.commit()


def _keyless_groups(
    conn: sqlite3.Connection, owner: int, now: datetime,
) -> List[Dict[str, Any]]:
    """Keyless shared-pile plays grouped by raw (artist, title, album),
    most-played first. A group whose raw triple has a FRESH MISS in
    the ledger is pre-filtered in SQL (nothing to stamp, nothing to
    resolve — the pass skips it for free); everything else reaches
    Python, where the ledger check by normalized key is the authority
    (it also catches case variants of a settled triple)."""
    cutoff = (now - timedelta(days=MISS_RETRY_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    rows = conn.execute(
        f"""
        SELECT h.artist, h.title, h.album, COUNT(*) AS plays
        FROM listening_history h
        LEFT JOIN lib2_tracks t ON t.id = h.lib2_track_id
        LEFT JOIN listening_mbid_matches m
               ON m.raw_artist IS h.artist AND m.raw_title IS h.title
              AND m.raw_album IS h.album
        WHERE h.profile_id = ? AND {_KEYLESS_WHERE}
          AND NOT (
                m.track_key IS NOT NULL
                AND (m.recording_mbid IS NULL OR m.recording_mbid = '')
                AND m.updated_at >= ?
              )
        GROUP BY h.artist, h.title, h.album
        ORDER BY plays DESC, h.artist, h.title
        """,
        (owner, cutoff),
    ).fetchall()
    groups: Dict[str, Dict[str, Any]] = {}
    for artist, title, album, plays in rows:
        key = track_key(artist, title, album)
        group = groups.get(key)
        if group is None:
            groups[key] = {
                "key": key, "artist": artist or "", "title": title or "",
                "album": album or "", "plays": plays,
                "triples": [(artist, title, album)],
            }
        else:
            group["plays"] += plays
            group["triples"].append((artist, title, album))
    return sorted(groups.values(), key=lambda g: -g["plays"])


def _play_ids(
    conn: sqlite3.Connection, group: Dict[str, Any], owner: int,
) -> List[int]:
    """Ids of the group's still-keyless shared-pile plays, per raw
    triple, with the keyless predicate re-applied: a play resolved
    since the group query (its own import carried an id, a repair
    linked it) is left alone."""
    ids: List[int] = []
    for artist, title, album in group["triples"]:
        rows = conn.execute(
            f"""
            SELECT h.id FROM listening_history h
            LEFT JOIN lib2_tracks t ON t.id = h.lib2_track_id
            WHERE h.profile_id = ? AND {_KEYLESS_WHERE}
              AND h.artist IS ? AND h.title IS ? AND h.album IS ?
            """,
            (owner, artist, title, album),
        ).fetchall()
        ids.extend(r[0] for r in rows)
    return ids


def _stamp(
    conn: sqlite3.Connection, play_ids: List[int], mbid: str, owner: int,
) -> int:
    """Write the resolved id onto the given plays. The UPDATE re-checks
    the FULL keyless predicate (not just the stored half): a play that
    gained a library id between the candidate query and now keeps the
    library's word — the endpoint prefers a stored id, so stamping over
    a fresh library link would bury it."""
    if not play_ids:
        return 0
    placeholders = ",".join("?" for _ in play_ids)
    cur = conn.execute(
        f"""
        UPDATE listening_history SET musicbrainz_recording_id = ?
        WHERE id IN ({placeholders}) AND profile_id = ?
          AND (musicbrainz_recording_id IS NULL OR musicbrainz_recording_id = '')
          AND NOT EXISTS (
              SELECT 1 FROM lib2_tracks t
              WHERE t.id = listening_history.lib2_track_id
                AND t.musicbrainz_id IS NOT NULL AND t.musicbrainz_id != ''
          )
        """,
        (mbid, *play_ids, owner),
    )
    conn.commit()
    return cur.rowcount or 0


def _default_resolve_fn() -> Callable[[str, str], Tuple[Optional[str], Optional[str]]]:
    from core.exports.export_sources import build_resolve_fn

    # the import already took the id out of the file. opening files here would
    # only wake sleeping drives, all day long on a big history
    return build_resolve_fn(file_fn=lambda artist, title: None)


def _musicbrainz_answered(artist: str, title: str) -> bool:
    """was that "not found" musicbrainz talking, or was it down?

    the matcher gives None for both, but only a real answer lands in its cache.
    without this an evening of outage silenced hundreds of songs for a month."""
    from core.exports.export_sources import _get_mb_service

    if not title:
        return True
    try:
        return _get_mb_service()._check_cache("recording", title, artist) is not None
    except Exception as exc:  # noqa: BLE001 - then nobody knows, so ask again later
        logger.debug("no word on the musicbrainz answer for %r: %s", title, exc)
        return False


def _resolve(
    resolve_fn: Callable[[str, str], Tuple[Optional[str], Optional[str]]],
    artist: str, title: str,
) -> Tuple[Optional[str], Optional[str]]:
    """One matcher call, normalized: a raised matcher is a miss (the
    pass moves on; the ledger's freshness window is the retry), and a
    returned id is lowercased — MBIDs are case-insensitive, and the
    endpoint groups by the stored string, so mixed case would split
    one recording into two rows."""
    try:
        mbid, source = resolve_fn(artist, title)
    except Exception as exc:  # noqa: BLE001 — one bad track never stops a pass
        logger.debug("MBID enrichment: matcher failed for %r - %r: %s", artist, title, exc)
        return None, None
    if not mbid:
        return None, None
    from core.exports.mbid_resolver import _valid

    valid = _valid(str(mbid).lower())
    return (valid, source) if valid else (None, None)


def enrich_once(
    db: Any,
    *,
    limit: int = DEFAULT_BATCH,
    resolve_fn: Optional[Callable[[str, str], Tuple[Optional[str], Optional[str]]]] = None,
    owner: Optional[int] = None,
    answered_fn: Optional[Callable[[str, str], bool]] = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> Dict[str, int]:
    """One enrichment pass. Resolves up to ``limit`` fresh keyless
    tracks (plus any number of already-cached ones, which are free),
    stamps their plays, and returns counters for the caller's log:
    considered / resolved / missed / cached / stamped / unanswered.

    ``answered_fn`` says whether a miss is a real one, a miss that isn't is
    asked again next time. ``should_stop`` ends the pass between two songs."""
    from core.listening_scope import SHARED_OWNER

    if owner is None:
        owner = SHARED_OWNER
    if resolve_fn is None:
        resolve_fn = _default_resolve_fn()
        answered_fn = answered_fn or _musicbrainz_answered
    with closing(db._get_connection()) as conn:
        return _enrich(conn, limit, resolve_fn, owner, answered_fn, should_stop)


def _enrich(conn, limit, resolve_fn, owner, answered_fn, should_stop) -> Dict[str, int]:
    _ensure_ledger(conn)
    now = datetime.now(timezone.utc)
    stats = {"considered": 0, "resolved": 0, "missed": 0, "cached": 0, "stamped": 0, "unanswered": 0}
    for group in _keyless_groups(conn, owner, now):
        if should_stop():
            break
        state, ledger_mbid = _ledger_state(conn, group["key"], now)
        if state in ("hit", "soft_hit"):
            # Already answered: stamp any plays that arrived since
            # (a fresh import of a known track) without re-resolving.
            stats["cached"] += 1
            stats["stamped"] += _stamp(
                conn, _play_ids(conn, group, owner), ledger_mbid or "", owner)
            continue
        if state == "miss":
            stats["cached"] += 1
            continue
        if stats["considered"] >= limit:
            break
        stats["considered"] += 1
        mbid, source = _resolve(resolve_fn, group["artist"], group["title"])
        if not mbid and answered_fn and not answered_fn(group["artist"], group["title"]):
            stats["unanswered"] += 1
            if stats["unanswered"] >= GIVE_UP_AFTER:
                break  # it's down, the next pass tries again
            continue
        _ledger_write(conn, group["key"], group, mbid, source if mbid else "none")
        if mbid:
            stats["resolved"] += 1
            stats["stamped"] += _stamp(
                conn, _play_ids(conn, group, owner), mbid, owner)
        else:
            # A stale soft hit that no longer resolves becomes a plain
            # miss: the cache's word is gone, and nothing replaces it.
            stats["missed"] += 1
    return stats


def enrichment_stats(db: Any, owner: Optional[int] = None) -> Dict[str, int]:
    """SoulSync-side diagnostics for the enrichment: how many shared
    plays are still keyless, and how the ledger's answers split. (The
    counter exists for diagnostics surfaces to read; the stats worker
    logs each pass's own counters as it goes.)"""
    from core.listening_scope import SHARED_OWNER

    if owner is None:
        owner = SHARED_OWNER
    with closing(db._get_connection()) as conn:
        return _enrichment_stats(conn, owner)


def _enrichment_stats(conn, owner: int) -> Dict[str, int]:
    _ensure_ledger(conn)
    keyless = conn.execute(
        f"""
        SELECT COUNT(*) FROM listening_history h
        LEFT JOIN lib2_tracks t ON t.id = h.lib2_track_id
        WHERE h.profile_id = ? AND {_KEYLESS_WHERE}
        """,
        (owner,),
    ).fetchone()[0]
    hits, misses = conn.execute(
        "SELECT SUM(recording_mbid IS NOT NULL AND recording_mbid != ''), "
        "SUM(recording_mbid IS NULL OR recording_mbid = '') "
        "FROM listening_mbid_matches"
    ).fetchone()
    return {
        "keyless_plays": int(keyless or 0),
        "ledger_hits": int(hits or 0),
        "ledger_misses": int(misses or 0),
    }
