"""Atomic event ingestion with durable, one-to-one source provenance."""
import re
from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional

from core.listening_scope import SHARED_OWNER
from core.matching.artist_credit import split_names

CROSS_SOURCE_TOLERANCE_SECONDS = 10

# the same song twice within this is one play that was told twice. nobody
# starts a song over that fast, and these two services don't take one that was
# only heard for seconds. with plex scrobbling on its own and us too, last.fm
# holds every play twice, a second or two apart
ONE_PLAY_SECONDS = 10
SCROBBLE_SOURCES = ("lastfm", "listenbrainz")

# profile_id is in the key because two profiles can scrobble the same song at
# the same second (same household, same listenbrainz). without it the second
# profile's play aliased onto the first one's row and never reached its own pile.
IMPORT_EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS listening_import_events (
        source TEXT NOT NULL,
        title TEXT NOT NULL,
        artist TEXT NOT NULL,
        listened_at INTEGER NOT NULL,
        history_id INTEGER NOT NULL REFERENCES listening_history(id) ON DELETE CASCADE,
        profile_id INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (profile_id, source, title, artist, listened_at)
    )
"""


def ensure_import_events_table(conn):
    """create the alias table, or rebuild an older one.

    a pre-#1293 one has no pile: every alias points at a shared-pile row,
    because that was the only pile, so they all come across as owner 1. one
    after that let a play hold a single link per service, and last.fm can hold
    one play twice: the second link was lost and looked like a missed listen."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(listening_import_events)").fetchall()]
    ddl = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='listening_import_events'").fetchone()
    if cols and ("profile_id" not in cols or "UNIQUE" in str(ddl[0]).upper()):
        owner = "profile_id" if "profile_id" in cols else str(SHARED_OWNER)
        conn.execute("ALTER TABLE listening_import_events RENAME TO listening_import_events_old")
        conn.execute(IMPORT_EVENTS_DDL)
        conn.execute(f"""
            INSERT OR IGNORE INTO listening_import_events
                (source, title, artist, listened_at, history_id, profile_id)
            SELECT source, title, artist, listened_at, history_id, {owner}
            FROM listening_import_events_old
        """)
        conn.execute("DROP TABLE listening_import_events_old")
    else:
        conn.execute(IMPORT_EVENTS_DDL)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_listening_import_source_time ON listening_import_events(source, listened_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_listening_import_play ON listening_import_events(history_id, source)")


def _text(value):
    return str(value or "").strip().casefold()


_RECORDING_MBID_SHAPE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)


def _recording_mbid(event):
    """The event's attested MusicBrainz recording id, or None.

    Only a well-formed UUID is kept: the id keys a privacy-sensitive
    signal downstream, and a source's free-text "mbid" field is not
    trusted to be one (Last.fm has shipped junk there). A malformed
    value is dropped, never stored — the play stays keyless until the
    library join or the background matcher resolves it."""
    value = str(event.get("musicbrainz_recording_id") or "").strip()
    # lowercased: MBIDs are case-insensitive, and the track endpoint
    # groups by the stored string, so mixed case would split one
    # recording into two rows.
    return value.lower() if _RECORDING_MBID_SHAPE.match(value) else None


# a stored play time: utc, "YYYY-MM-DD HH:MM:SS". one clock and one shape, so
# a play and its last.fm / listenbrainz copy line up, and text range queries
# on played_at mean what they say
CANONICAL = "%Y-%m-%d %H:%M:%S"


def canonical_played_at(value, *, naive_is_local: bool = False) -> Optional[str]:
    """a play time as stored: utc, "YYYY-MM-DD HH:MM:SS". a time with no zone
    is utc by the history's rule, or local when the writer is known to have
    used local time. None when it can't be read"""
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        if naive_is_local:
            dt = dt.astimezone()  # the app's local zone, dst included
        else:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime(CANONICAL)


def _timestamp(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


class _Heard:
    """the plays of this pile around an import, to find the one an event is"""

    def __init__(self, source):
        self.source = source
        self.by_title = {}

    def add(self, history_id, title, artist, timestamp, source, account=None):
        self.by_title.setdefault(_text(title), []).append(
            (timestamp, history_id, _names(artist), source, str(account or "")))

    def same_play(self, key, account=None):
        """the play this event is a second word of, or None. the artist may be
        written another way ("HitKidd" and "HitKidd, GloRilla"), so one shared
        name is enough; the album isn't asked, services file it differently"""
        title, artist, timestamp = key
        names = _names(artist)
        best = None
        for at, history_id, others, source, who in self.by_title.get(title, ()):
            delta = abs(at - timestamp)
            if delta > ONE_PLAY_SECONDS or not (names & others):
                continue
            if source == self.source and source not in SCROBBLE_SOURCES:
                continue  # a server or an export says exactly what it played
            if who and account and who != str(account):
                continue  # two people, the same song at once
            if best is None or (delta, history_id) < best:
                best = (delta, history_id)
        return best[1] if best else None


@lru_cache(maxsize=4096)
def _names(artist):
    return frozenset(_text(name) for name in split_names(str(artist or ""), conjunctions=False)) - {""}


def insert_import_events(database, events, source, profile_id=SHARED_OWNER,
                         tolerance_seconds=CROSS_SOURCE_TOLERANCE_SECONDS):
    """Keep repeats; link events that are the same play.

    the exact pairs first (the song as written, its album, the closest time),
    then whatever is within ONE_PLAY_SECONDS of a play of that song.

    tolerance_seconds is how far apart a play and its copy from another
    service may sit. a source that only knows the minute (a spotify account
    export) needs more than one that knows the second.

    An alias records each source's original timestamp even when no new history
    row is needed. UNIQUE(history_id, source) prevents a canonical play from
    consuming more than one event from that source, including on later runs.

    profile_id is the pile these events belong to. matching never looks outside
    it, so one profile's scrobble can't get linked onto someone else's play.
    """
    owner = int(profile_id) if profile_id is not None else SHARED_OWNER
    incoming = {}
    for event in events:
        if not event.get("title") or not event.get("played_at"):
            continue
        played_at = canonical_played_at(event["played_at"])
        if played_at is None:
            continue
        event = {**event, "played_at": played_at}
        key = (_text(event["title"]), _text(event.get("artist")), _timestamp(event["played_at"]))
        incoming.setdefault(key, event)
    if not incoming:
        return 0
    conn = database._get_connection()
    try:
        # Serialize lookup + matching + writes across both importer workers.
        conn.execute("BEGIN IMMEDIATE")
        ensure_import_events_table(conn)
        history_columns = {
            r[1] for r in conn.execute("PRAGMA table_info(listening_history)").fetchall()}
        has_lib2_link = "lib2_track_id" in history_columns
        # the account column comes with a migration; a table without it just
        # doesn't record who played
        has_account = "server_account_id" in history_columns
        # same story for the play's own recording id: a table from before
        # the column just doesn't record it
        has_recording_mbid = "musicbrainz_recording_id" in history_columns
        tolerance = max(0, int(tolerance_seconds))
        around = max(tolerance, ONE_PLAY_SECONDS)
        low = min(key[2] for key in incoming) - around
        high = max(key[2] for key in incoming) + around
        # Clean only this window on connections without foreign-key enforcement.
        conn.execute("""
            DELETE FROM listening_import_events
            WHERE source = ? AND listened_at BETWEEN ? AND ?
              AND NOT EXISTS (SELECT 1 FROM listening_history WHERE id = history_id)
        """, (source, low, high))
        aliases = conn.execute("""
            SELECT title, artist, listened_at, history_id FROM listening_import_events
            WHERE profile_id = ? AND source = ? AND listened_at BETWEEN ? AND ?
        """, (owner, source, low, high)).fetchall()
        known = {(title, artist, ts): history_id for title, artist, ts, history_id in aliases}
        pending = {key: ev for key, ev in incoming.items() if key not in known}
        account = "h.server_account_id" if has_account else "NULL"
        rows = conn.execute(f"""
            SELECT h.id, h.title, h.artist, h.album, h.played_at, h.server_source,
                   a.listened_at, {account}
            FROM listening_history h
            LEFT JOIN listening_import_events a ON a.history_id = h.id AND a.source = ?
            WHERE h.played_at >= datetime(?, 'unixepoch')
              AND h.played_at <= datetime(?, 'unixepoch')
              AND +h.profile_id = ?
        """, (source, low, high, owner)).fetchall()
        candidates = []
        heard = _Heard(source)
        by_track = {}
        for key, event in pending.items():
            by_track.setdefault(key[:2], []).append((key, event))
        for history_id, title, artist, album, played_at, existing_source, alias_ts, who in rows:
            heard.add(history_id, title, artist, _timestamp(played_at), existing_source, who)
            if alias_ts is not None:
                continue  # This row already represents a play from this source.
            name = (_text(title), _text(artist))
            timestamp = _timestamp(played_at)
            for key, event in by_track.get(name, []):
                delta = abs(key[2] - timestamp)
                if existing_source == source:
                    if delta != 0:
                        continue
                elif delta > tolerance:
                    continue
                elif not name[1]:
                    continue  # No artist: insufficient evidence across services.
                if existing_source != source and _text(album) and _text(event.get("album")):
                    if _text(album) != _text(event["album"]):
                        continue
                candidates.append((delta, key, history_id))
        # Reserve exact/closest pairs first, independently of input ordering.
        matches = {}
        used = set()
        for _, key, history_id in sorted(candidates):
            if key not in matches and history_id not in used:
                matches[key] = history_id
                used.add(history_id)
        inserted = 0
        placed = []
        # in the order they were heard: the second of a pair meets the first
        for key, event in sorted(pending.items(), key=lambda item: item[0][2]):
            history_id = matches.get(key) or heard.same_play(key, event.get("server_account_id"))
            if history_id is None:
                values = [event.get("track_id"), event["title"], event.get("artist", ""),
                          event.get("album", ""), event["played_at"], event.get("duration_ms", 0),
                          source, event.get("db_track_id"), owner,
                          1 if event.get("scrobble_eligible") else 0]
                cols = ("track_id, title, artist, album, played_at, duration_ms, "
                        "server_source, db_track_id, profile_id, scrobble_eligible")
                if has_account:
                    cols += ", server_account_id"
                    values.append(event.get("server_account_id"))
                if has_recording_mbid:
                    cols += ", musicbrainz_recording_id"
                    values.append(_recording_mbid(event))
                cursor = conn.execute(
                    f"INSERT OR IGNORE INTO listening_history ({cols}) VALUES ({', '.join('?' * len(values))})",
                    values)
                if cursor.rowcount:
                    inserted += 1
                    history_id = cursor.lastrowid
                    heard.add(history_id, event["title"], event.get("artist"), key[2], source,
                              event.get("server_account_id"))
                else:
                    row = conn.execute("""
                        SELECT id FROM listening_history
                        WHERE track_id = ? AND played_at = ? AND server_source = ? AND profile_id = ?
                    """, (event.get("track_id"), event["played_at"], source, owner)).fetchone()
                    if row is None:
                        raise RuntimeError("Could not resolve existing listening event")
                    history_id = row[0]
            # who played it, when a server says (a play matched onto an older
            # row learns its account here too)
            if has_account and event.get("server_account_id"):
                conn.execute("UPDATE listening_history SET server_account_id = COALESCE(server_account_id, ?) "
                             "WHERE id = ?", (str(event["server_account_id"]), history_id))
            # where the player says it was started from
            if event.get("context") and "context" in history_columns:
                conn.execute("UPDATE listening_history SET context = COALESCE(context, ?) WHERE id = ?",
                             (event["context"], history_id))
            placed.append((history_id, event.get("artist"), event["title"], event.get("context")))
            # A later server event can supply the library link missing from an import.
            if event.get("db_track_id") is not None:
                conn.execute("UPDATE listening_history SET db_track_id = COALESCE(db_track_id, ?) WHERE id = ?",
                             (event["db_track_id"], history_id))
            # Library v2: the catalogue link is its own column (db_track_id is
            # the media server's id), and it fills the same way.
            if has_lib2_link and event.get("lib2_track_id") is not None:
                conn.execute("UPDATE listening_history SET lib2_track_id = COALESCE(lib2_track_id, ?) WHERE id = ?",
                             (event["lib2_track_id"], history_id))
            # The play's own recording id fills the same way: a ListenBrainz
            # copy of a play first heard from a media server attests the id
            # the server never knew. First attested id wins (COALESCE) — a
            # later source does not rewrite a play's identity.
            if has_recording_mbid and _recording_mbid(event) is not None:
                conn.execute("UPDATE listening_history SET musicbrainz_recording_id = "
                             "COALESCE(musicbrainz_recording_id, ?) WHERE id = ?",
                             (_recording_mbid(event), history_id))
            # An attested play (server/import) matched onto a row that isn't
            # scrobble-eligible yet (e.g. a web-player 10s log the user's own
            # Last.fm client also scrobbled): the attestation upgrades it.
            # Only ever flips 0 -> 1, never downgrades.
            if event.get("scrobble_eligible"):
                conn.execute("UPDATE listening_history SET scrobble_eligible = 1 "
                             "WHERE id = ? AND scrobble_eligible = 0", (history_id,))
            conn.execute("""
                INSERT OR IGNORE INTO listening_import_events
                    (source, title, artist, listened_at, history_id, profile_id) VALUES (?, ?, ?, ?, ?, ?)
            """, (source, *key, history_id, owner))
            # A history read must not scrobble the same event back to its origin.
            if source in ("lastfm", "listenbrainz"):
                conn.execute(f"UPDATE listening_history SET scrobbled_{source} = 1 WHERE id = ?", (history_id,))
        # what this pile keeps out of its taste goes on the list with the play
        from core.personalized.left_out import mark
        mark(conn, owner, placed)
        conn.commit()
        return inserted
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
