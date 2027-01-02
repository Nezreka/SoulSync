"""Write one provider's enrichment result straight onto a Library-v2 row.

What an enrichment worker uses once it has left the legacy tables
(docs §32.3.1 stage 2). The shape is deliberately not a new invention: it is what
``core.library2.enrich``'s mirror would have produced from an equivalent legacy
row. The mirror's declaration *is* the contract for what a lib2 row looks like, so
a worker that laid its data out differently would make its own output appear as
divergence in the integrity report.

Backfill semantics match the legacy workers exactly: a provider's image, style or
genre list fills an empty column and never overwrites one. Last.fm's artwork is a
fallback, not an authority, and a worker that started overwriting a picture the
user or a better source chose would be a regression.

The rules are in docs/library-v2-data-flow.md, "What a writer stores".
"""

from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.provider_writes")

_TABLES = {"artist": "lib2_artists", "album": "lib2_albums", "track": "lib2_tracks"}
# lib2 stores these twice: a first-class indexed column the read paths join on,
# and the external_ids JSON. Writing only the JSON leaves the column behind.
_PROMOTED = {"spotify": "spotify_id", "musicbrainz": "musicbrainz_id"}


def _entity(value: Any) -> str:
    text = str(value or "").rstrip("s")
    if text not in _TABLES:
        raise ValueError(f"Unknown entity type: {value!r}")
    return text


def _columns(conn, table: str) -> set:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _lock_guard(column: str, available: set) -> str:
    """Keep a provider write off genres the cleanup locked. a locked row
    emptied to [] looks like a gap to backfill (review 5 W2-WF-1). and off a
    picture somebody chose."""
    if column == "image_url" and "art_locked" in available:
        return " AND COALESCE(art_locked,0)=0"
    if column == "genres" and "genres_locked" in available:
        return " AND COALESCE(genres_locked,0)=0"
    return ""


def _locked(conn, entity: str, entity_id: int, service: str) -> bool:
    """#2046: a reviewed and locked row takes nothing from a provider. the
    queue already leaves it out; this is for a worker that got there another
    way (a batch, a refresh, a stored match)."""
    from core.library2 import locks
    what = f"{service.title()} enrichment"
    if entity == "track":
        return locks.blocks_track(entity_id, "metadata", what, conn=conn)
    return locks.blocks(entity, entity_id, "metadata", what, conn=conn)


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    return str(value).strip() in ("", "[]", "{}")


def _clean(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Drop keys with nothing in them.

    The mirror never stores an empty key, so a native write must not either — the
    same data has to look the same regardless of which side produced it.
    """
    return {
        key: value for key, value in (payload or {}).items()
        if value not in (None, "", [], {})
    }


def _merge_json(conn, table: str, entity_id: int, column: str,
                key: str, value: Any) -> None:
    row = conn.execute(
        f"SELECT {column} FROM {table} WHERE id=?", (entity_id,)).fetchone()
    if row is None:
        return
    try:
        current = json.loads(row[column] or "{}")
        if not isinstance(current, dict):
            current = {}
    except (TypeError, ValueError):
        current = {}
    if isinstance(value, dict):
        bucket = current.get(key)
        bucket = dict(bucket) if isinstance(bucket, dict) else {}
        if value.get("provider_entity_id", bucket.get("provider_entity_id")) != bucket.get("provider_entity_id"):
            bucket = {}  # what was said of another match
        bucket.update(value)
        merged = {**current, key: bucket}
    else:
        merged = {**current, key: value}
    if merged != current:
        conn.execute(
            f"UPDATE {table} SET {column}=? WHERE id=?",
            (json.dumps(merged, sort_keys=True, separators=(",", ":")), entity_id))


def write_provider_enrichment(
    conn, *, entity_type: str, entity_id: int, service: str,
    payload: Optional[Mapping[str, Any]] = None,
    provider_id: Optional[str] = None,
    backfill: Optional[Mapping[str, Any]] = None,
    columns: Optional[Mapping[str, Any]] = None,
) -> None:
    """Apply one provider's answer to one lib2 row.

    ``payload`` is merged under ``enrichment[service]`` — keys absent from this
    answer keep their previous value, so a bio-only refresh does not erase the
    listener count. ``provider_id`` goes to ``external_ids[service]`` (and the
    promoted column, where there is one).

    Two column modes, because the providers genuinely differ. ``backfill`` fills a
    column only while it is empty — for fallbacks like Last.fm artwork (genres also
    replace a source's the set order puts lower, ``genre_source``). ``columns``
    writes outright, for fields where a fresh fetch is the newer truth (Genius
    lyrics); a ``None`` there still leaves the existing value alone, so a failed
    lyrics fetch cannot blank lyrics already stored.
    """
    entity = _entity(entity_type)
    table = _TABLES[entity]
    key = str(service or "").strip().lower()
    if not key:
        raise ValueError("service is required")
    entity_id = int(entity_id)
    if _locked(conn, entity, entity_id, key):
        return
    if entity == "album" and provider_id not in (None, ""):
        # #2110: a name match can't tell weezer 1994 from weezer 2016. when
        # the artist owns several albums of this name, a release of a year
        # this album's files don't carry, or one a sibling already is, is not
        # written at all: unmatched and right beats matched and wrong
        from .release_split import refuses_release
        dated = backfill or {}
        try:
            refused = refuses_release(conn, entity_id, key, provider_id,
                                      dated.get("release_date") or dated.get("year"))
        except Exception as exc:  # noqa: BLE001 - the guard never fails a write
            logger.debug("same-named release check skipped for album %s: %s", entity_id, exc)
            refused = False
        if refused:
            logger.info("Not matching album %s to %s release %s: the artist has another "
                        "album of this name and this is not this one's year",
                        entity_id, key, provider_id)
            return

    cleaned = _clean(payload or {})
    if cleaned:
        _merge_json(conn, table, entity_id, "enrichment", key, cleaned)

    if entity == "album" and payload:
        # a release whose kind nobody knows yet (a media server sent none)
        # takes the source's word, as 3.6.1's workers filled record_type.
        # never reclassifies a known one: completeness and the discography
        # single-card gate read it to tell a 2-track album from a single
        kind = payload.get("album_type") or payload.get("record_type")
        kind = {"compile": "compilation"}.get(str(kind or "").strip().lower(), kind)
        if kind:
            from core.library2.release_kind import confirm_release_kind
            confirm_release_kind(conn, entity_id, kind)

    if provider_id not in (None, ""):
        value = str(provider_id).strip()
        _merge_json(conn, table, entity_id, "external_ids", key, value)
        promoted = _PROMOTED.get(key)
        if promoted and promoted in _columns(conn, table):
            conn.execute(
                f"UPDATE {table} SET {promoted}=? "
                f"WHERE id=? AND COALESCE({promoted},'')<>?",
                (value, entity_id, value))
        if entity == "artist" and key in ("spotify", "deezer"):
            # credits stored before this artist had the id (A04)
            from core.library2.provider_credits import materialize_artist_credits
            materialize_artist_credits(conn, entity_id)

    if entity == "track" and cleaned.get("artists"):
        from core.library2.worker_support import heard_of_artist
        heard_of_artist(conn, entity_id, key, cleaned["artists"])

    from core.library2.field_history import note_source, refused
    if columns:
        available = _columns(conn, table)
        unknown = set(columns) - available
        if unknown:
            raise ValueError(
                f"{table} has no column(s) {sorted(unknown)} to write")
        for column, value in columns.items():
            if value not in (None, "") and not refused(conn, entity, entity_id, column, value):
                conn.execute(
                    f"UPDATE {table} SET {column}=? WHERE id=?{_lock_guard(column, available)}",
                    (value, entity_id))

    if backfill:
        available = _columns(conn, table)
        unknown = set(backfill) - available
        if unknown:
            # A typo'd column would silently never be written, and the field
            # would look like a provider that returns nothing.
            raise ValueError(
                f"{table} has no column(s) {sorted(unknown)} to backfill")
        row = conn.execute(
            f"SELECT {', '.join(backfill)} FROM {table} WHERE id=?",
            (entity_id,)).fetchone()
        if row is not None:
            for column, value in backfill.items():
                # G02-3: a year of 0 is 3.6.1's "unknown"; its workers filled it
                unknown_year = column == "year" and str(row[column]).strip() in ("0", "0.0")
                better = False
                if column == "image_url" and entity == "artist" and value not in (None, ""):
                    from core.library2.artist_pictures import takes_picture
                    better = takes_picture(row[column], key, fills=True)
                elif column == "genres" and entity in ("artist", "album") and value not in (None, ""):
                    from core.library2.genre_source import outranks
                    better = outranks(conn, table, entity_id, key)
                if value not in (None, "") and (_is_empty(row[column]) or unknown_year or better) \
                        and not refused(conn, entity, entity_id, column, value):
                    if column == "genres" and entity in ("artist", "album"):
                        # #2487: one spelling per genre, and who filled them
                        from core.library2.genre_source import genres_for_write, record_source
                        value = genres_for_write(conn, table, entity_id, key, value)
                        if value is None:
                            continue
                        conn.execute(
                            f"UPDATE {table} SET {column}=? WHERE id=?{_lock_guard(column, available)}",
                            (value, entity_id))
                        record_source(conn, table, entity_id, key)
                        continue
                    conn.execute(
                        f"UPDATE {table} SET {column}=? WHERE id=?{_lock_guard(column, available)}",
                        (value, entity_id))

    note_source(conn, key)
    conn.execute(
        f"UPDATE {table} SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (entity_id,))


def claim_provider_id(conn, *, entity_type: str, entity_id: int, service: str,
                      provider_id: Any) -> bool:
    """Write one provider id ONLY while the row still has none. Returns whether
    this call is the one that landed it.

    ``write_provider_enrichment`` writes outright, which is right for a worker
    reporting the answer it just fetched. A gap-fill is a different operation:
    it says "if nobody knows this id, here is one from a file's tags" — and
    read-then-write cannot express that across connections. An enrichment
    worker running concurrently can settle the same entity in the window
    between the read and the write, and the outright write then replaces a
    freshly matched id with a tag that may be years old.

    So the guard lives in the statement, exactly as the legacy tables' guarded
    ``UPDATE ... WHERE id-column IS NULL OR ''`` did. Emptiness is tested the
    way :func:`core.library2.worker_support.stored_provider_id` reads it —
    promoted column first, then the ``external_ids`` key — because a claim that
    used a narrower definition would overwrite an id stored only as JSON.
    """
    from .provider_ids import external_id_sql, normalize_provider_name

    entity = _entity(entity_type)
    table = _TABLES[entity]
    key = normalize_provider_name(service)
    if not key:
        raise ValueError(f"service is required: {service!r}")
    value = str(provider_id or "").strip()
    if not value:
        return False
    entity_id = int(entity_id)
    if _locked(conn, entity, entity_id, key):
        return False

    # json_extract/json_set both raise on a malformed column, and a row whose
    # external_ids somehow is not JSON must be claimable, not fatal.
    valid_json = ("CASE WHEN json_valid(COALESCE(NULLIF(external_ids, ''), '{}')) "
                  "THEN COALESCE(NULLIF(external_ids, ''), '{}') ELSE '{}' END")
    json_guard = f"COALESCE({external_id_sql(valid_json, key)}, '') = ''"
    promoted = _PROMOTED.get(key)
    if promoted and promoted not in _columns(conn, table):
        promoted = None
    promoted_guard = f" AND COALESCE({promoted}, '') = ''" if promoted else ""
    promoted_set = f", {promoted}=?" if promoted else ""
    params = [value]
    if promoted:
        params.append(value)
    params.append(entity_id)

    cursor = conn.execute(
        f"""UPDATE {table}
               SET external_ids=json_set({valid_json}, '$.{key}', ?){promoted_set},
                   updated_at=CURRENT_TIMESTAMP
             WHERE id=? AND {json_guard}{promoted_guard}""",
        params)
    return bool(cursor.rowcount)


__all__ = ["write_provider_enrichment", "claim_provider_id"]
