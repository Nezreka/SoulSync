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

from typing import Any, Iterable, List

from core.text.normalize import artist_name_key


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


__all__ = ["artist_ids_named"]
