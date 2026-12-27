"""everything the library knows about one artist, album or song, in one answer.

for whoever looks for why something is the way it is, without the database at
hand: the values and what each source said, every provider id with where it came
from, who changed what, what the maintenance jobs found then and now, the files
with their tags as the catalogue knows them, and what happened to them. each
part comes from the reader that owns the question, nothing is fetched or
written. the lists are the newest of each, the tool for the rest is named
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from core.library2 import field_history

CHANGES, FINDINGS, EVENTS, CHILDREN = 40, 40, 30, 200
FILES_MOST = 40_000     # characters: a file with its tags is long, and an answer over mcp is cut at 100,000
TEXT_MOST = 300

# given in parts of their own, or nothing anybody asks for
_ELSEWHERE = {"id", "spotify_id", "musicbrainz_id", "external_ids", "enrichment", "tracklist_json"}
_INTERNAL = ("legacy_", "soul_id", "album_soul_id")

_CHILDREN = {
    "artist": ("albums", """SELECT al.id, al.title, al.album_type, al.release_date,
                   (SELECT COUNT(*) FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id
                     WHERE t.album_id=al.id AND COALESCE(f.file_state,'active')='active') AS files
              FROM lib2_albums al WHERE al.primary_artist_id=? ORDER BY files=0, al.release_date, al.id"""),
    "album": ("tracks", """SELECT t.id, t.disc_number, t.track_number, t.title, t.track_artist, t.duration,
                   (SELECT COUNT(*) FROM lib2_track_files f
                     WHERE f.track_id=t.id AND COALESCE(f.file_state,'active')='active') AS files
              FROM lib2_tracks t WHERE t.album_id=? ORDER BY t.disc_number, t.track_number, t.id"""),
}
_CREDITS = {
    "album": "SELECT ar.id, ar.name, c.role FROM lib2_album_artists c JOIN lib2_artists ar ON ar.id=c.artist_id"
             " WHERE c.album_id=? ORDER BY c.role<>'primary', ar.id",
    "track": "SELECT ar.id, ar.name, c.role FROM lib2_track_artists c JOIN lib2_artists ar ON ar.id=c.artist_id"
             " WHERE c.track_id=? ORDER BY c.position, ar.id",
}


def short(value: Any, most: int = TEXT_MOST) -> Any:
    """a value without the empty and the endless"""
    if isinstance(value, dict):
        return {key: short(v, most) for key, v in value.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [short(v, most) for v in value[:50]]
    return value[:most] + "…" if isinstance(value, str) and len(value) > most else value


def _parsed(raw: Any) -> Any:
    try:
        return json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return raw


def _rows(conn, sql: str, *params: Any) -> List[Dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql, params)]


def _fitting(rows, most: int) -> List[Any]:
    """the first of them that fit, at least one"""
    out: List[Any] = []
    for row in rows:
        most -= len(json.dumps(row, ensure_ascii=False, default=str))
        if out and most < 0:
            break
        out.append(row)
    return out


def _file(row: Dict[str, Any]) -> Dict[str, Any]:
    """a file with its tags as they were last read from it"""
    from core.library2.status import _coerce_tags
    tags = _coerce_tags(row.pop("tags_json"))
    checks = (tags.pop("_validation", None) or {}).get("checks") or {}
    parsed = {key[:-5]: _parsed(row.pop(key)) for key in [key for key in row if key.endswith("_json")]}
    return short({"file_id": row.pop("id"),
                  **{key: value for key, value in row.items() if not key.startswith(_INTERNAL)}, **parsed,
                  "tags": tags, "wrong_tags": {key: said for key, said in checks.items() if said != "correct"}})


def inspect(worker, conn, kind: str, entity_id: int, *, native, change_row, finding_row) -> Dict[str, Any]:
    """the answer for one catalogue row. ``native`` names an id the way the
    api does, ``change_row`` and ``finding_row`` shorten one of theirs"""
    from core.library2 import locks
    from core.library2.catalogue_identity import merged_entity_ids
    from core.library2.history_feed import scoped_history
    from core.library2.match_status import id_provenance
    from core.library2.metadata_overrides import get_field_overrides
    from core.metadata.tag_history import list_tag_changes

    row = dict(conn.execute(f"SELECT * FROM {field_history.TABLES[kind]} WHERE id=?", (entity_id,)).fetchone())
    album_id = {"album": entity_id, "track": row.get("album_id")}.get(kind)
    merged = merged_entity_ids(conn, kind, [entity_id])
    row.update({key: native(row[key]) for key in field_history.RELATIONS & row.keys() if row[key]})
    out: Dict[str, Any] = {
        "entity_type": kind, "entity_id": native(entity_id), "name": row.get("title") or row.get("name"),
        "values": short({key: value for key, value in row.items()
                         if key not in _ELSEWHERE and not key.startswith(_INTERNAL) and value not in ("[]", "{}")}),
        "said_by_source": short(_parsed(row.get("enrichment")) or {}),
        "set_by_hand": {name: short({"value": o.value, "reason": o.reason, "at": o.updated_at})
                        for name, o in get_field_overrides(
                            conn, entity_type="release_group" if kind == "album" else kind,
                            entity_id=entity_id).items()},
        "ids": [short({**entry, "also_on": entry.get("also_on") and native(entry["also_on"])})
                for entry in id_provenance(conn, kind, entity_id)],
        "merged_into_it": [native(i) for i in merged if i != entity_id],
        "asked_from_sources": _rows(
            conn, "SELECT provider, scope, provider_entity_id, fetched_at, is_complete FROM library_provider_snapshots"
                  " WHERE entity_type=? AND entity_id=? ORDER BY fetched_at DESC", kind, entity_id),
    }
    out["lock"] = locks.get_lock(conn, "album", album_id) if album_id else locks.get_lock(conn, "artist", entity_id)

    # what hangs on it
    if kind in _CREDITS:
        out["artists"] = [{**artist, "id": native(artist["id"])} for artist in _rows(conn, _CREDITS[kind], entity_id)]
        out["credits_by_source"] = _rows(
            conn, "SELECT source, position, name, source_artist_id FROM lib2_provider_credits"
                  " WHERE entity_type=? AND entity_id=? ORDER BY source, position", kind, entity_id)
    if kind == "track":
        out["album"] = {**_rows(conn, "SELECT id, title FROM lib2_albums WHERE id=?", album_id)[0], "id": native(album_id)}
    else:
        what, sql = _CHILDREN[kind]
        below = _rows(conn, sql, entity_id)
        out[what] = [short({**child, "id": native(child["id"])}) for child in below[:CHILDREN]]
        out[f"{what}_total"] = len(below)

    # who changed it
    for key, history in (("changes", "values"), ("id_changes", "ids")):
        found = field_history.changes(conn, history=history, entity_type=kind, entity_ids=merged, limit=CHANGES + 1)
        out[key] = [change_row(change) for change in found[:CHANGES]]
        out[f"more_{key}"] = len(found) > CHANGES

    # what the jobs found about it, and what happened to it
    found = worker.get_findings(about=(kind, entity_id), limit=FINDINGS)
    out["findings"] = {"total": found["total"], "open": [finding_row(f) for f in found["items"] if f["status"] == "pending"],
                       "past": [finding_row(f) for f in found["items"] if f["status"] != "pending"]}
    out["events"] = [
        short({key: event.get(key) for key in ("date", "title", "detail", "source", "status", "track_title")})
        for event in scoped_history(conn, scope=kind, entity_id=entity_id, limit=EVENTS * 3, artist_name=row.get("name"))
        if event["event_type"] != "metadata_changed"][:EVENTS]

    # its files. an artist's are asked for by album
    if kind != "artist":
        of = "tf.track_id=?" if kind == "track" else "t.album_id=?"
        files = _rows(conn, "SELECT tf.*, t.title AS track_title FROM lib2_track_files tf"
                            f" JOIN lib2_tracks t ON t.id=tf.track_id WHERE {of}"
                            " ORDER BY COALESCE(tf.file_state,'active')<>'active', t.disc_number, t.track_number, tf.id",
                      entity_id)
        out["files"] = _fitting((_file({**file, "track_id": native(file["track_id"])}) for file in files), FILES_MOST)
        out["files_total"] = len(files)
        if len(out["files"]) < len(files):
            out["files_note"] = "Not all of them fit. Ask for one song to see its files."
        out["tag_writes"] = [short({**write, "track_id": native(write["track_id"])}) for write in list_tag_changes(
            conn, track_ids=[file["track_id"] for file in files] or [entity_id] * (kind == "track"), limit=CHANGES)]
    return {key: value for key, value in out.items() if value not in (None, [], {})}
