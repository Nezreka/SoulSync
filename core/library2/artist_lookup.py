"""Which library artists go by this name: one lookup for every caller.

The answer is the catalogue's own key (``lib2_artists.name_key``, made by
``core.text.normalize.artist_name_key``), through its index. A row that no
keyed write made (a direct SQL insert, an ad-hoc repair) has no key until the
next start's backfill hands it one; those rows are matched here by the same
key in python, scoped to ``name_key IS NULL`` so a keyed library pays a seek
over nothing.

Before this each caller asked on its own: ``LOWER(name) = LOWER(?)`` folds
A-Z only and none of the #2321 marks, ``COLLATE NOCASE`` had no index, and
three callers carried their own copy of the unkeyed backstop.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterable, List

from core.text.normalize import artist_name_key
from utils.logging_config import get_logger

logger = get_logger("library2.artist_lookup")


def artist_ids_named(conn: Any, name: Any, *, where: str = "",
                     params: Iterable[Any] = ()) -> List[int]:
    """ids of the library artists called ``name``, keyed rows first, each
    group by id. ``where`` narrows both reads (an SQL condition on
    ``lib2_artists``, its ``?`` bound to ``params``)."""
    key = artist_name_key(str(name or ""))
    if not key:
        return []
    extra = f" AND ({where})" if where else ""
    params = tuple(params)
    ids = [int(row[0]) for row in conn.execute(
        f"SELECT id FROM lib2_artists WHERE name_key = ?{extra} ORDER BY id",
        (key, *params)).fetchall()]
    ids += [int(row[0]) for row in conn.execute(
        f"SELECT id, name FROM lib2_artists WHERE name_key IS NULL{extra} ORDER BY id",
        params).fetchall() if artist_name_key(str(row[1] or "")) == key]
    return ids


@contextmanager
def _connection(conn: Any):
    """``conn``, or one of the app's own for this lookup"""
    if conn is not None:
        yield conn
        return
    from database.music_database import get_database
    own = get_database()._get_connection()
    try:
        yield own
    finally:
        try:
            own.close()
        except Exception as exc:  # noqa: BLE001 - cleanup only
            logger.debug("library lookup close failed: %s", exc)


def _named(name: Any, conn: Any, where: str = "") -> bool:
    name = str(name or "").strip()
    if not name:
        return False
    try:
        with _connection(conn) as c:
            return bool(artist_ids_named(c, name, where=where))
    except Exception:  # noqa: BLE001 - naming never fails over a lookup
        return False


def library_has_artist(name: str, conn=None) -> bool:
    """does the library hold an artist by this name: one with a release of
    its own on disk (``owned_sql('release_artist')``, the rule the Artists
    list and the ghost heal use), in any profile's library: who an artist is
    does not depend on who asks. Nothing a fetch or a match can make counts:
    not a row that only exists as a credit, not an id on it (old splits left
    rows like "Penny" and "Sparrow", a match by name gave some ids), not a
    catalogue fetched for it. False on any doubt."""
    try:
        from core.library2.sql_util import ANY_OWNER, owned_sql
        where = owned_sql("release_artist", "lib2_artists", scope=ANY_OWNER)
    except Exception:  # noqa: BLE001 - naming never fails over a lookup
        return False
    return _named(name, conn, where)


def library_has_name(name: str, conn=None) -> bool:
    """does the library hold any artist row by this name (a guest, a credit
    line's part): the kernel's ``is_named``, proof for a part only where
    commas alone bound it ("Eminem, Ed Sheeran" with Ed Sheeran a guest).
    False on any doubt."""
    return _named(name, conn)


def identified_sql(alias: str = "") -> str:
    """the SQL condition "a provider identified this artist row" (a spotify,
    musicbrainz or any other provider id), on ``lib2_artists`` under
    ``alias``: the one definition the lookups and the bulk healers share"""
    a = f"{alias}." if alias else ""
    return (f"(COALESCE({a}spotify_id,'')<>'' OR COALESCE({a}musicbrainz_id,'')<>'' "
            f"OR COALESCE({a}external_ids,'{{}}') NOT IN ('','{{}}'))")


def library_has_identified_artist(name: str, conn=None) -> bool:
    """does the library hold an artist by exactly this name that a provider
    identified, or one the user said is one artist. False on any doubt."""
    name = str(name or "").strip()
    if not name:
        return False
    from core.matching.artist_credit import kept_whole_keys, name_key
    if name_key(name) in kept_whole_keys():
        return True
    return _named(name, conn, identified_sql())


def credit_knowledge(conn: Any = None) -> Dict[str, Callable[[str], bool]]:
    """what the library knows about a name, at the three levels the credit
    kernel takes it (``decide_credit``, ``collab_primary``): ``is_act`` an
    identified artist or a keep-whole name (the whole is one act),
    ``is_artist`` one with a release of its own on disk (proof for a part),
    ``is_named`` any row by the name (proof for a part only commas bound).
    Every caller asks the library through this, so none hands the kernel
    another meaning of "artist" or "act". On ``conn`` when given, else each
    lookup opens its own."""
    return {"is_act": lambda name: library_has_identified_artist(name, conn),
            "is_artist": lambda name: library_has_artist(name, conn),
            "is_named": lambda name: library_has_name(name, conn)}


__all__ = ["artist_ids_named", "credit_knowledge", "identified_sql", "library_has_artist",
           "library_has_identified_artist", "library_has_name"]
