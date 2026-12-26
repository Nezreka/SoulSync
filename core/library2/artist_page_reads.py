"""Was an artist's page at a source ever read? (#3062)

An artist can come with an id, from a playlist or a file's tags. The worker of
that source reads the page behind it, and when the source is down just then the
artist counts as matched all the same: their albums wait for them. So the page
was never read again, and neither were the pages of artists from before #3027,
when an id meant nobody had to look at all.

One row per artist and source keeps what came of it. Metadata Check sends an
artist back to a source's worker (``integrity.ask_for_artists``) when

- the page couldn't be read: after a day, a week, and then a month at a time.
  after ``WAIT_DAYS`` is used up the page is taken for gone,
- nobody knows whether it was read and nothing of that source is there, or
- the person's picture order puts the source before the one the picture is
  from, and the page wasn't read since that order was set.

A read is by the id, so it changes only what the picture order and the rules
for filling in allow.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional, Sequence

from core.library2.album_facts import cover_source
from core.library2.provider_ids import parse_external_ids

#: the ones whose page has something on it. musicbrainz' has nothing but the id
WITH_A_PAGE = ("spotify", "deezer", "itunes", "discogs", "genius", "audiodb", "tidal", "qobuz", "jiosaavn")
#: how long to wait after each time in a row that it couldn't be read
WAIT_DAYS = (1, 7, 30, 30, 30)

LIB2_ARTIST_PAGE_READS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_artist_page_reads (
    artist_id INTEGER NOT NULL,
    service TEXT NOT NULL,
    page_id TEXT NOT NULL,                            -- the artist's id there
    failed INTEGER NOT NULL DEFAULT 0,                -- times in a row it couldn't be read, 0: it was
    picture_order TEXT NOT NULL DEFAULT '',           -- the person's order when it was read
    read_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (artist_id, service)
) WITHOUT ROWID
"""


def ensure_artist_page_reads_schema(cursor: Any) -> None:
    cursor.execute(LIB2_ARTIST_PAGE_READS_DDL)
    cursor.execute("CREATE TRIGGER IF NOT EXISTS trg_lib2_artist_page_reads_gone AFTER DELETE ON lib2_artists"
                   " BEGIN DELETE FROM lib2_artist_page_reads WHERE artist_id = OLD.id; END")


def _order(order: Optional[Sequence[str]]) -> Sequence[str]:
    from core.library2.artist_pictures import picture_order
    return picture_order() if order is None else order


def note(conn: Any, artist_id: Any, service: str, page_id: Any, read: bool) -> None:
    """a worker asked for the page. does not commit"""
    conn.execute(
        "INSERT INTO lib2_artist_page_reads(artist_id, service, page_id, failed, picture_order) VALUES(?,?,?,?,?)"
        " ON CONFLICT(artist_id, service) DO UPDATE SET page_id=excluded.page_id, picture_order=excluded.picture_order,"
        "  failed=CASE WHEN excluded.failed=0 THEN 0 WHEN page_id=excluded.page_id THEN failed+1 ELSE 1 END,"
        "  read_at=CURRENT_TIMESTAMP",
        (int(artist_id), service, str(page_id), 0 if read else 1, ",".join(_order(None))))


def _would_replace(row: Any, service: str, order: Sequence[str]) -> bool:
    """does the person want this source's picture rather than the one there is"""
    has = cover_source(row["image_url"])
    return (service in order and has != service and not row["art_locked"]
            and bool(str(row["image_url"] or "").strip())
            and (has not in order or order.index(service) < order.index(has)))


def _left_something(row: Any, service: str) -> bool:
    try:
        said = json.loads(row["enrichment"] or "{}")
    except (TypeError, ValueError):
        said = {}
    return (bool(isinstance(said, dict) and said.get(service)) or cover_source(row["image_url"]) == service
            or row["genres_source"] == service)


def unread(conn: Any, artist_id: Any, order: Optional[Sequence[str]] = None) -> Dict[str, bool]:
    """the sources whose page of an artist is due for a read -> would its
    picture take the place of the one there is? one the worker has yet to get to
    is among them, one it will ask again by itself isn't"""
    row = conn.execute(
        "SELECT image_url, art_locked, genres_source, enrichment, external_ids, spotify_id"
        "  FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()
    if row is None:
        return {}
    ids = {**parse_external_ids(row["external_ids"]), **({"spotify": row["spotify_id"]} if row["spotify_id"] else {})}
    if not any(ids.get(service) for service in WITH_A_PAGE):
        return {}
    order = _order(order)
    asked = dict(conn.execute("SELECT service, status FROM lib2_provider_attempts WHERE entity_type='artist'"
                              " AND entity_id=?", (artist_id,)).fetchall())
    reads = {read[0]: read for read in conn.execute(
        "SELECT service, page_id, failed, picture_order, julianday('now') - julianday(read_at)"
        "  FROM lib2_artist_page_reads WHERE artist_id=?", (artist_id,))}
    due = {}
    for service in WITH_A_PAGE:
        page = str(ids.get(service) or "").strip()
        if not page or asked.get(service, "matched") != "matched":
            continue
        replaces, read = _would_replace(row, service, order), reads.get(service)
        if read is None or read[1] != page:
            wanted = replaces or not _left_something(row, service)
        elif read[2]:
            wanted = read[2] <= len(WAIT_DAYS) and read[4] >= WAIT_DAYS[read[2] - 1]
        else:
            wanted = replaces and read[3] != ",".join(order)
        if wanted:
            due[service] = replaces
    return due


__all__ = ["WAIT_DAYS", "WITH_A_PAGE", "ensure_artist_page_reads_schema", "note", "unread"]
