"""where each game field came from, and which ones are locked (#2778 #2780).

every tracked metadata field and art kind of a game can carry a row in
``game_field_state``: the source that wrote the value (user, gamelist,
romm, igdb, screenscraper, libretro) and whether it's locked.

two rules hold on every write path, old ones included:

- a locked field never changes. sqlite triggers (installed by
  ``install_lock_triggers``) put a locked metadata column back and skip an
  update of locked art, so a writer that predates locks can't get past
  them. replacing a locked value is ``override_field``: explicit, one
  field of one game.
- sources have a priority. a hand edit ("user") always wins; after it the
  saved order of gamelist / romm / online (igdb, screenscraper, libretro).
  a write from a lower source only fills an empty field, never replaces a
  value a better source wrote. a field with no state row was written
  before this existed, by the online scrapers.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable

# metadata columns a user sees, can lock, and that get a source
TRACKED_FIELDS: tuple[str, ...] = (
    "name", "summary", "genres", "release_date", "developer", "publisher",
    "rating", "age_rating", "max_players_offline",
)
# art kinds: the ones the scrapers fill, then the ones only an existing
# collection brings (a marquee, fanart, the back of the box, a video, a manual)
ART_KINDS: tuple[str, ...] = (
    "boxart", "screenshot", "title_screen", "marquee", "fanart", "backcover",
    "video", "manual",
)
ART_PREFIX = "art:"
LOCKABLE: frozenset[str] = frozenset(TRACKED_FIELDS) | {ART_PREFIX + k for k in ART_KINDS}

USER = "user"
ONLINE = "online"
ONLINE_SOURCES = frozenset({"igdb", "screenscraper", "libretro", ONLINE})
# the configurable part of the order; "user" always sits above it
PRIORITY_GROUPS = ("gamelist", "romm", ONLINE)
DEFAULT_PRIORITY: tuple[str, ...] = PRIORITY_GROUPS
KEY_PRIORITY = "metadata_source_priority"
# online art sources against each other, a tie-break inside "online"
_ONLINE_ART_ORDER = {"screenscraper": 0, "libretro": 1, "igdb": 2}


def group_of(source: str | None) -> str:
    if not source:
        return ONLINE
    return ONLINE if source in ONLINE_SOURCES else source


def parse_priority(raw) -> tuple[str, ...]:
    """the saved order, cleaned: known groups once each, missing ones appended
    in the default order"""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = [p.strip() for p in raw.split(",")]
    out: list[str] = []
    for item in raw or []:
        item = str(item).strip().lower()
        if item in PRIORITY_GROUPS and item not in out:
            out.append(item)
    for item in DEFAULT_PRIORITY:
        if item not in out:
            out.append(item)
    return tuple(out)


def read_priority(conn: sqlite3.Connection) -> tuple[str, ...]:
    row = conn.execute("SELECT value FROM game_settings WHERE key = ?", (KEY_PRIORITY,)).fetchone()
    return parse_priority(row[0] if row else None)


def rank(source: str | None, priority: Iterable[str] = DEFAULT_PRIORITY) -> int:
    """lower is better. user 0, then the order's groups"""
    if source == USER:
        return 0
    order = list(priority)
    group = group_of(source)
    return (order.index(group) + 1) if group in order else len(order) + 1


def art_rank(source: str | None, priority: Iterable[str] = DEFAULT_PRIORITY) -> tuple[int, int]:
    return (rank(source, priority), _ONLINE_ART_ORDER.get(source or "", 9))


def _empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or value in ("[]",)


# ── reads ────────────────────────────────────────────────────────────────
def states_for(conn: sqlite3.Connection, game_id: int) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT field, source, locked, updated_at FROM game_field_state WHERE game_id = ?",
        (int(game_id),),
    ).fetchall()
    return {r[0]: {"source": r[1], "locked": bool(r[2]), "updated_at": r[3]} for r in rows}


def states_for_games(conn: sqlite3.Connection, game_ids: list[int]) -> dict[int, dict[str, dict]]:
    out: dict[int, dict[str, dict]] = {}
    ids = [int(g) for g in game_ids]
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        ph = ",".join("?" * len(chunk))
        for r in conn.execute(
            f"SELECT game_id, field, source, locked FROM game_field_state WHERE game_id IN ({ph})",
            tuple(chunk),
        ):
            out.setdefault(int(r[0]), {})[r[1]] = {"source": r[2], "locked": bool(r[3])}
    return out


def filter_writable(
    conn: sqlite3.Connection, game_id: int, fields: dict, source: str,
    *, replace: bool = True,
) -> dict:
    """the subset of ``fields`` a write from ``source`` may change: never a
    locked one, never one a better source holds. with ``replace`` off only
    empty fields are filled (import only / fill gaps)"""
    tracked = [f for f in fields if f in TRACKED_FIELDS]
    if not tracked:
        return dict(fields)
    states = states_for(conn, game_id)
    priority = read_priority(conn)
    current = conn.execute("SELECT * FROM game_metadata WHERE game_id = ?", (int(game_id),)).fetchone()
    current = dict(current) if current is not None else {}
    mine = rank(source, priority)
    out = {}
    for key, value in fields.items():
        if key not in TRACKED_FIELDS:
            out[key] = value
            continue
        state = states.get(key) or {}
        if state.get("locked"):
            continue
        if _empty(current.get(key)):
            out[key] = value
            continue
        if not replace:
            continue
        held = state.get("source") or ONLINE
        if rank(held, priority) < mine:
            continue
        out[key] = value
    return out


def record_sources(conn: sqlite3.Connection, game_id: int, fields: dict, source: str) -> None:
    """stamp the source of the tracked fields that now hold a value (a lock
    is kept as it was)"""
    for key, value in fields.items():
        if key not in TRACKED_FIELDS or _empty(value):
            continue
        conn.execute(
            "INSERT INTO game_field_state (game_id, field, source, locked, updated_at) "
            "VALUES (?, ?, ?, 0, CURRENT_TIMESTAMP) "
            "ON CONFLICT(game_id, field) DO UPDATE SET source = excluded.source, "
            "updated_at = CURRENT_TIMESTAMP WHERE game_field_state.locked = 0",
            (int(game_id), key, source),
        )


# ── asked and found nothing (#2778) ─────────────────────────────────────
RETRY_DAYS = 30


def mark_tried(conn: sqlite3.Connection, game_id: int, fields: Iterable[str]) -> None:
    """the online sources were asked for these empty fields / art kinds
    ('art:<kind>') and had nothing"""
    for field in fields:
        conn.execute(
            "INSERT INTO game_field_state (game_id, field, source, locked, updated_at, tried_at) "
            "VALUES (?, ?, NULL, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP) "
            "ON CONFLICT(game_id, field) DO UPDATE SET tried_at = CURRENT_TIMESTAMP",
            (int(game_id), field),
        )


def tried_recently(conn: sqlite3.Connection, game_id: int, days: int = RETRY_DAYS) -> set[str]:
    rows = conn.execute(
        "SELECT field FROM game_field_state WHERE game_id = ? AND tried_at IS NOT NULL "
        "AND tried_at > datetime('now', ?)",
        (int(game_id), f"-{int(days)} days"),
    ).fetchall()
    return {r[0] for r in rows}


# ── locks ────────────────────────────────────────────────────────────────
def set_locks(conn: sqlite3.Connection, game_ids: Iterable[int], fields: Iterable[str], locked: bool) -> int:
    """lock or unlock fields of many games at once (bulk protect). a lock on a
    game with no metadata row makes one, so the lock has a row to guard"""
    fields = [f for f in fields if f in LOCKABLE]
    n = 0
    for gid in {int(g) for g in game_ids}:
        if locked:
            conn.execute("INSERT OR IGNORE INTO game_metadata (game_id) VALUES (?)", (gid,))
        for field in fields:
            conn.execute(
                "INSERT INTO game_field_state (game_id, field, source, locked, updated_at) "
                "VALUES (?, ?, NULL, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(game_id, field) DO UPDATE SET locked = excluded.locked, "
                "updated_at = CURRENT_TIMESTAMP",
                (gid, field, 1 if locked else 0),
            )
            n += 1
    return n


def override_field(conn: sqlite3.Connection, game_id: int, field: str, value, source: str = USER) -> None:
    """replace one field even when it's locked: the explicit override. the
    lock (if any) is lifted for this write only and put back"""
    if field not in TRACKED_FIELDS:
        raise ValueError(f"not an editable field: {field}")
    gid = int(game_id)
    state = states_for(conn, gid).get(field) or {}
    was_locked = bool(state.get("locked"))
    if was_locked:
        conn.execute(
            "UPDATE game_field_state SET locked = 0 WHERE game_id = ? AND field = ?", (gid, field)
        )
    conn.execute("INSERT OR IGNORE INTO game_metadata (game_id) VALUES (?)", (gid,))
    conn.execute(
        f"UPDATE game_metadata SET {field} = ?, updated_at = CURRENT_TIMESTAMP WHERE game_id = ?",  # noqa: S608 - field is whitelisted
        (value, gid),
    )
    conn.execute(
        "INSERT INTO game_field_state (game_id, field, source, locked, updated_at) "
        "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) "
        "ON CONFLICT(game_id, field) DO UPDATE SET source = excluded.source, "
        "locked = excluded.locked, updated_at = CURRENT_TIMESTAMP",
        (gid, field, source, 1 if was_locked else 0),
    )


def art_locked(conn: sqlite3.Connection, game_id: int, kind: str) -> bool:
    row = conn.execute(
        "SELECT locked FROM game_field_state WHERE game_id = ? AND field = ?",
        (int(game_id), ART_PREFIX + kind),
    ).fetchone()
    return bool(row and row[0])


# ── the triggers that make locks hold on every write path ───────────────
def install_lock_triggers(conn: sqlite3.Connection) -> None:
    """idempotent. a locked metadata column is put back after any update; an
    update or delete of locked art is skipped; the IGDB cover url follows the
    boxart lock (it's the cover shown when there's no boxart file)"""
    guarded = [(f, f) for f in TRACKED_FIELDS] + [("cover_url", ART_PREFIX + "boxart")]
    for column, field in guarded:
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS trg_game_meta_lock_{column} "
            f"AFTER UPDATE OF {column} ON game_metadata "
            f"WHEN NEW.{column} IS NOT OLD.{column} AND EXISTS (SELECT 1 FROM game_field_state s "
            f"WHERE s.game_id = NEW.game_id AND s.field = '{field}' AND s.locked = 1) "
            f"BEGIN UPDATE game_metadata SET {column} = OLD.{column} WHERE game_id = NEW.game_id; END"
        )
    locked_art = (
        "EXISTS (SELECT 1 FROM game_field_state s WHERE s.game_id = {row}.game_id "
        f"AND s.field = '{ART_PREFIX}' || {{row}}.kind AND s.locked = 1)"
    )
    # an update (an upsert's DO UPDATE included) of locked art is skipped
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS trg_game_art_lock_update BEFORE UPDATE ON game_art "
        f"WHEN {locked_art.format(row='OLD')} BEGIN SELECT RAISE(IGNORE); END"
    )
    # so is an insert into a locked kind: an empty kind that's locked stays
    # empty, and INSERT OR REPLACE can't swap the locked row out
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS trg_game_art_lock_insert BEFORE INSERT ON game_art "
        f"WHEN {locked_art.format(row='NEW')} BEGIN SELECT RAISE(IGNORE); END"
    )
    # a delete only while the game is still there: when the game itself goes
    # (a catalog replaced), its art goes with it, whatever the cascade order
    conn.execute("DROP TRIGGER IF EXISTS trg_game_art_lock_delete")
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS trg_game_art_lock_delete_v2 BEFORE DELETE ON game_art "
        f"WHEN {locked_art.format(row='OLD')} "
        "AND EXISTS (SELECT 1 FROM games g WHERE g.id = OLD.game_id) "
        "BEGIN SELECT RAISE(IGNORE); END"
    )


def field_view(metadata: dict | None, art: list[dict], states: dict[str, dict]) -> list[dict]:
    """each tracked field and art kind with its value, source and lock, for
    the title page's metadata panel"""
    metadata = metadata or {}
    out = []
    for field in TRACKED_FIELDS:
        value = metadata.get(field)
        state = states.get(field) or {}
        source = state.get("source")
        if source is None and not _empty(value):
            source = "igdb" if metadata.get("igdb_id") else None
        out.append({
            "field": field, "kind": "field", "value": value,
            "source": source if not _empty(value) else None,
            "locked": bool(state.get("locked")),
        })
    by_kind = {a["kind"]: a for a in art}
    for kind in ART_KINDS:
        row = by_kind.get(kind)
        state = states.get(ART_PREFIX + kind) or {}
        out.append({
            "field": ART_PREFIX + kind, "kind": "art", "value": row.get("url") if row else None,
            "source": row.get("source") if row else None,
            "locked": bool(state.get("locked")),
            "status": row.get("status") if row else None,
            "in_place": bool(row.get("in_place")) if row else False,
        })
    return out
