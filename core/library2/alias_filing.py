"""An alias whose music belongs to its main artist (#2948).

Linking an alias (artist_aliases.py) shows two rows as one artist and leaves
each its own albums: right for a composer released under two names. "Dolphin"
and "Дельфин" are one act somebody's tags spell two ways, and there the albums,
the folder and the tags should be the main artist's, from now on too.

An alias marked ``files_under_main`` keeps its row, so its name and provider
ids still lead somewhere:

* what it has moves to the main artist, written down so unlinking puts it back
* a download, a scan or an import that names the alias is the main artist's
  (``filing_id`` for the row, ``filing_name`` for the folder and the tags)
* a release only its provider lists stays with it until you have a file of it:
  the artist page shows both, and the next update of the main artist doesn't
  take the other catalogue's releases for ones that are gone
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.alias_filing")

DDL = """CREATE TABLE IF NOT EXISTS lib2_alias_moves (
    alias_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    entity_id INTEGER NOT NULL,
    main_had_it INTEGER NOT NULL DEFAULT 0,
    credit TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (alias_id, kind, entity_id)
)"""

_CREDITS = (("album_credit", "lib2_album_artists", "album_id"),
            ("track_credit", "lib2_track_artists", "track_id"))


def _marks(ids: Iterable[Any]) -> str:
    return ",".join("?" for _ in ids)


def filing_id(conn: Any, artist_id: Any) -> Any:
    """the artist new music of ``artist_id`` belongs to: itself, or the main
    artist of an alias that files there"""
    if artist_id is None:
        return None
    try:
        row = conn.execute(
            "SELECT canonical_artist_id FROM lib2_artists WHERE id=? AND files_under_main=1"
            " AND canonical_artist_id IS NOT NULL", (int(artist_id),)).fetchone()
    except Exception:  # noqa: BLE001 - a schema from before the column files nothing elsewhere
        return artist_id
    return int(row[0]) if row else artist_id


def filing_name(conn: Any, artist_ids: Iterable[Any]) -> Optional[str]:
    """the main artist's name when one of ``artist_ids`` is an alias filing
    under it, else None"""
    from core.library2.metadata_overrides import effective_artist_names
    for artist_id in sorted({int(i) for i in artist_ids}):
        main = filing_id(conn, artist_id)
        if main != artist_id:
            return str(effective_artist_names(conn, [main]).get(main) or "").strip() or None
    return None


def family(conn: Any, artist_id: int) -> List[int]:
    """``artist_id``, its main artist and the aliases filing there: whoever may
    hold a release of it"""
    main = int(filing_id(conn, artist_id))
    try:
        filed = [int(r[0]) for r in conn.execute(
            "SELECT id FROM lib2_artists WHERE canonical_artist_id=? AND files_under_main=1 ORDER BY id", (main,))]
    except Exception:  # noqa: BLE001 - as in filing_id
        filed = []
    return [main, *filed] if filed else [int(artist_id)]


def linked_names(conn: Any, name: Any, limit: int = 4) -> List[str]:
    """the other names somebody linked this artist under, its main name first:
    what a search tries once the name itself found nothing"""
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.importer import normalize_name
    key = normalize_name(str(name or ""))
    if not key:
        return []
    names: List[str] = []
    for (artist_id,) in conn.execute("SELECT id FROM lib2_artists WHERE name_key=? LIMIT 5", (key,)).fetchall():
        group = resolve_alias_group(conn, artist_id)
        if len(group) > 1:
            by_id = dict(tuple(r) for r in conn.execute(
                f"SELECT id, name FROM lib2_artists WHERE id IN ({_marks(group)})", group))
            names.extend(str(by_id.get(i) or "").strip() for i in group)
    return [n for n in dict.fromkeys(names) if n and normalize_name(n) != key][:limit]


def _settle_alias(conn: Any, alias_id: int, main_id: int) -> int:
    def note(kind: str, entity_id: int, had: bool, credit: Optional[Dict[str, Any]] = None) -> None:
        conn.execute("INSERT OR IGNORE INTO lib2_alias_moves(alias_id, kind, entity_id, main_had_it, credit)"
                     " VALUES(?,?,?,?,?)", (alias_id, kind, entity_id, int(had), json.dumps(credit or {}, default=str)))

    # a release nobody has a file of is only the provider's word: it stays
    albums = [int(r[0]) for r in conn.execute(
        """SELECT al.id FROM lib2_albums al WHERE al.primary_artist_id=?
              AND (COALESCE(al.origin,'')<>'discography' OR EXISTS (
                   SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id
                    WHERE t.album_id=al.id AND COALESCE(f.file_state,'active')<>'deleted'))""", (alias_id,))]
    for album_id in albums:
        note("album", album_id, False)
        conn.execute("UPDATE lib2_albums SET primary_artist_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (main_id, album_id))
    for kind, table, key in _CREDITS:
        owner = f"SELECT al.primary_artist_id FROM lib2_albums al WHERE al.id={table}.album_id" if kind == "album_credit" \
            else ("SELECT al.primary_artist_id FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id"
                  f" WHERE t.id={table}.track_id")
        cursor = conn.execute(f"SELECT * FROM {table} WHERE artist_id=? AND COALESCE(({owner}),0)<>?",
                              (alias_id, alias_id))
        columns = [c[0] for c in cursor.description]
        for row in cursor.fetchall():
            credit = dict(zip(columns, tuple(row), strict=True))
            entity_id = int(credit[key])
            had = conn.execute(f"SELECT 1 FROM {table} WHERE {key}=? AND artist_id=?",
                               (entity_id, main_id)).fetchone() is not None
            note(kind, entity_id, had, credit)
            if had:
                conn.execute(f"DELETE FROM {table} WHERE {key}=? AND artist_id=?", (entity_id, alias_id))
                if credit.get("role") == "primary":
                    conn.execute(f"UPDATE {table} SET role='primary' WHERE {key}=? AND artist_id=?",
                                 (entity_id, main_id))
            else:
                conn.execute(f"UPDATE {table} SET artist_id=? WHERE {key}=? AND artist_id=?",
                             (main_id, entity_id, alias_id))
    return len(albums)


def settle(conn: Any, artist_id: int) -> int:
    """whatever an alias got since (an update of its catalogue, a file for a
    release only its provider listed) goes to the main artist too"""
    moved = 0
    for member in family(conn, artist_id)[1:]:
        moved += _settle_alias(conn, member, int(filing_id(conn, member)))
    return moved


def file_under_main(conn: Any, alias_id: int) -> Dict[str, Any]:
    """move an alias's music to its main artist, and everything that comes in
    under its name from now on"""
    from core.library2.artist_aliases import AliasLinkError
    row = conn.execute("SELECT canonical_artist_id, files_under_main FROM lib2_artists WHERE id=?",
                       (int(alias_id),)).fetchone()
    if row is None:
        raise AliasLinkError("Artist not found", status=404)
    if row[0] is None:
        raise AliasLinkError("Link the alias first")
    conn.execute(DDL)
    if not row[1]:  # what a deleted artist with this id once moved
        conn.execute("DELETE FROM lib2_alias_moves WHERE alias_id=?", (int(alias_id),))
    conn.execute("UPDATE lib2_artists SET files_under_main=1, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                 (int(alias_id),))
    moved = _settle_alias(conn, int(alias_id), int(row[0]))
    logger.info("artist %s files under %s from now on: %d albums moved", alias_id, row[0], moved)
    return {"albums": moved, "main_id": int(row[0])}


def give_back(conn: Any, alias_id: int) -> int:
    """the alias is its own artist again: what was moved from it returns.
    what came in under the main name since stays there."""
    alias_id = int(alias_id)
    main_id = filing_id(conn, alias_id)
    if main_id == alias_id:
        return 0
    conn.execute(DDL)
    returned = 0
    for album in conn.execute("SELECT entity_id FROM lib2_alias_moves WHERE alias_id=? AND kind='album'",
                              (alias_id,)).fetchall():
        returned += conn.execute(
            "UPDATE lib2_albums SET primary_artist_id=?, updated_at=CURRENT_TIMESTAMP"
            " WHERE id=? AND primary_artist_id=?", (alias_id, album[0], main_id)).rowcount
    for kind, table, key in _CREDITS:
        live = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        parent = "lib2_albums" if kind == "album_credit" else "lib2_tracks"
        for entity_id, had, raw in conn.execute(
                "SELECT entity_id, main_had_it, credit FROM lib2_alias_moves WHERE alias_id=? AND kind=?",
                (alias_id, kind)).fetchall():
            if conn.execute(f"SELECT 1 FROM {parent} WHERE id=?", (entity_id,)).fetchone() is None:
                continue  # gone since
            if not had:
                conn.execute(f"DELETE FROM {table} WHERE {key}=? AND artist_id=?", (entity_id, main_id))
            credit = {k: v for k, v in json.loads(raw or "{}").items() if k in live}
            if credit:
                conn.execute(f"INSERT OR IGNORE INTO {table}({','.join(credit)}) VALUES({_marks(credit)})",
                             list(credit.values()))
    conn.execute("DELETE FROM lib2_alias_moves WHERE alias_id=?", (alias_id,))
    conn.execute("UPDATE lib2_artists SET files_under_main=0, updated_at=CURRENT_TIMESTAMP WHERE id=?", (alias_id,))
    return returned


__all__ = ["DDL", "family", "file_under_main", "filing_id", "filing_name", "give_back", "linked_names", "settle"]
