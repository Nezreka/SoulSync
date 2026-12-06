"""Write-through for UI metadata edits (``lib2_metadata_overrides`` -> audio files, Phase 11).

When a user edits metadata in the Library UI (track, album/release_group, or artist),
this module:
1. Maps the override field names to their canonical audio tag fields.
2. Supports Phase 7 side-by-side preview (``preview_override_write_through``).
3. Applies the changes atomically via Phase 7 ``apply_batch_tag_changes`` so the
   edit is one-click undoable via ``undo_tag_batch``.
4. Auto-locks each edited field on each affected file via Phase 6 ``field_locks``
   so no background enrichment, repair job, or re-tag overwrites the user's edit.
"""

from __future__ import annotations

import os
import re
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.override_write_through")

MAX_WRITE_JOBS = 100
_WRITE_JOBS: Dict[str, Dict[str, Any]] = {}
_WRITE_JOBS_ORDER: List[str] = []
_WRITE_JOBS_LOCK = threading.Lock()


# Separator boundaries checked around a whole-name match so artist names that
# themselves contain separators ("Simon & Garfunkel", "Earth, Wind & Fire",
# "Lil Nas X", "AC/DC", "Tyler, the Creator") are never split apart, while
# partial prefixes ("Drake" inside "Drake Bell") never match.
_LEFT_BOUNDARY_RE = re.compile(
    r"(?:^|(?:,|;|&|\+|/|\bfeat\.?|\bft\.?|\bwith|\bx)\s*)$",
    re.IGNORECASE,
)
_RIGHT_BOUNDARY_RE = re.compile(
    r"^(?:$|\s*(?:,|;|&|\+|/|\bfeat\.?\b|\bft\.?\b|\bwith\b|\bx\b))",
    re.IGNORECASE,
)


def _replace_artist_in_text(current: str, old_name: str, new_name: str) -> str:
    """Swap ``old_name`` for ``new_name`` only when the whole ``old_name`` sits
    between start/separator and end/separator."""
    cur = str(current or "").strip()
    old = str(old_name or "").strip()
    new = str(new_name or "").strip()
    if not cur or not old or cur.casefold() == old.casefold():
        return new
    out_parts: List[str] = []
    pos = 0
    changed = False
    for m in re.finditer(re.escape(old), cur, re.IGNORECASE):
        if m.start() < pos:
            continue
        left = cur[:m.start()]
        right = cur[m.end():]
        if _LEFT_BOUNDARY_RE.search(left) and _RIGHT_BOUNDARY_RE.search(right):
            out_parts.append(cur[pos:m.start()])
            out_parts.append(new)
            pos = m.end()
            changed = True
    if not changed:
        return cur
    out_parts.append(cur[pos:])
    return "".join(out_parts)


def _replace_artist_in_list(values: List[str], old_name: str, new_name: str) -> Optional[List[str]]:
    """Replace matching entries inside a multi-value ARTISTS / ALBUM_ARTISTS tag."""
    if not values or not old_name:
        return None
    old_cf = old_name.strip().casefold()
    changed = False
    out: List[str] = []
    for item in values:
        if str(item).strip().casefold() == old_cf:
            out.append(new_name)
            changed = True
        else:
            out.append(str(item))
    return out if changed else None


def _prune_write_jobs_locked() -> None:
    """Keep _WRITE_JOBS bounded to MAX_WRITE_JOBS, evicting finished jobs oldest-first."""
    while len(_WRITE_JOBS) >= MAX_WRITE_JOBS and _WRITE_JOBS_ORDER:
        # Prefer evicting a completed/failed job first.
        evict_idx = None
        for idx, jid in enumerate(_WRITE_JOBS_ORDER):
            st = (_WRITE_JOBS.get(jid) or {}).get("status")
            if st in ("completed", "failed"):
                evict_idx = idx
                break
        if evict_idx is None:
            evict_idx = 0
        old_id = _WRITE_JOBS_ORDER.pop(evict_idx)
        _WRITE_JOBS.pop(old_id, None)

# Map (entity_type, override_field_name) -> audio tag field name.
_TRACK_FIELD_MAP: Dict[str, str] = {
    "title": "title",
    "artist": "artist",
    "artist_name": "artist",
    "album": "album",
    "album_title": "album",
    "album_artist": "album_artist",
    "date": "date",
    "release_date": "date",
    "year": "date",
    "genre": "genre",
    "genres": "genre",
    "track_number": "track_number",
    "disc_number": "disc_number",
    "bpm": "bpm",
    "key": "key",
    "mood": "mood",
    "lyrics": "lyrics",
    "synced_lyrics": "synced_lyrics",
    "isrc": "isrc",
    "copyright": "copyright",
    "composer": "composer",
    "conductor": "conductor",
    "lyricist": "lyricist",
    "remixer": "remixer",
    "producer": "producer",
    "engineer": "engineer",
    "mixer": "mixer",
    "arranger": "arranger",
    "label": "label",
    "explicit": "explicit",
    "work": "work",
    "movement": "movement",
    "grouping": "grouping",
    "language": "language",
    "original_date": "originaldate",
    "originaldate": "originaldate",
}

_ALBUM_FIELD_MAP: Dict[str, str] = {
    "title": "album",
    "album_title": "album",
    "artist_name": "album_artist",
    "album_artist": "album_artist",
    "release_date": "date",
    "date": "date",
    "year": "date",
    "release_year": "date",
    "label": "label",
    "genre": "genre",
    "genres": "genre",
    "album_type": "releasetype",
    "releasetype": "releasetype",
    "catalognumber": "catalognumber",
    "barcode": "barcode",
    "releasecountry": "releasecountry",
    "original_date": "originaldate",
    "originaldate": "originaldate",
    "originalalbum": "originalalbum",
    "compilation": "compilation",
}

_ARTIST_FIELD_MAP: Dict[str, str] = {
    "name": "album_artist",
    "sort_name": "albumartistsort",
}


def map_override_fields(entity_type: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Translate UI override field names into audio tag field names."""
    etype = str(entity_type or "").strip().lower()
    if etype == "track":
        fmap = _TRACK_FIELD_MAP
    elif etype in ("album", "release_group"):
        fmap = _ALBUM_FIELD_MAP
    elif etype == "artist":
        fmap = _ARTIST_FIELD_MAP
    else:
        return {}

    mapped: Dict[str, Any] = {}
    for k, v in (values or {}).items():
        tag_key = fmap.get(str(k or "").strip().lower())
        if tag_key and v is not None:
            mapped[tag_key] = v
    return mapped


def _table_exists(conn: Any, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _table_columns(conn: Any, name: str) -> set:
    try:
        return {str(r[1]).lower() for r in conn.execute(f"PRAGMA table_info({name})").fetchall()}
    except Exception:  # noqa: BLE001
        return set()


def _artist_membership_exprs(conn: Any) -> Tuple[str, List[int], str, List[int], bool]:
    """Return SQL boolean expressions for (is_track_artist, is_album_artist) that work
    on both the production ``core/library2/schema.py`` layout (``lib2_albums.primary_artist_id``
    + ``lib2_track_artists`` / ``lib2_album_artists``) and simplified ``artist_id`` schemas."""
    t_cols = _table_columns(conn, "lib2_tracks")
    a_cols = _table_columns(conn, "lib2_albums")
    has_albums = bool(a_cols)
    has_lta = _table_exists(conn, "lib2_track_artists")
    has_laa = _table_exists(conn, "lib2_album_artists")
    album_artist_col = (
        "primary_artist_id"
        if "primary_artist_id" in a_cols
        else ("artist_id" if "artist_id" in a_cols else None)
    )

    album_parts: List[str] = []
    if album_artist_col:
        album_parts.append(f"a.{album_artist_col} = ?")
    if has_laa:
        album_parts.append(
            "EXISTS (SELECT 1 FROM lib2_album_artists laa "
            "WHERE laa.album_id = t.album_id AND laa.artist_id = ?)"
        )
    album_expr = "(" + " OR ".join(album_parts) + ")" if album_parts else "0"
    album_param_count = len(album_parts)

    track_parts: List[str] = []
    if "artist_id" in t_cols:
        track_parts.append("t.artist_id = ?")
    if has_lta:
        track_parts.append(
            "EXISTS (SELECT 1 FROM lib2_track_artists lta "
            "WHERE lta.track_id = t.id AND lta.artist_id = ?)"
        )
    if "artist_id" not in t_cols and album_artist_col:
        # In the production lib2 schema tracks inherit their album's primary artist
        # unless lib2_track_artists explicitly credits different artist(s).
        if has_lta:
            track_parts.append(
                f"(a.{album_artist_col} = ? AND NOT EXISTS ("
                "SELECT 1 FROM lib2_track_artists lta2 WHERE lta2.track_id = t.id))"
            )
        else:
            track_parts.append(f"a.{album_artist_col} = ?")
    track_expr = "(" + " OR ".join(track_parts) + ")" if track_parts else "0"
    track_param_count = len(track_parts)

    return track_expr, [0] * track_param_count, album_expr, [0] * album_param_count, has_albums


def _artist_candidates(conn: Any) -> Tuple[str, str, int]:
    """(cte, from, params) narrowing an artist's write-through to that artist's
    tracks through the indexes, on the real lib2 schema; ("", "", 0) elsewhere.
    without it the membership check ran over every file in the library: 2-8 s
    for one artist on a 358k-track library, about 5 ms with it. the rows are
    the same (the cte is exactly the union the membership check can match)."""
    a_cols = _table_columns(conn, "lib2_albums")
    if not (
        _table_exists(conn, "lib2_track_artists")
        and _table_exists(conn, "lib2_album_artists")
        and "primary_artist_id" in a_cols
    ):
        return "", "lib2_track_files tf JOIN lib2_tracks t ON t.id = tf.track_id", 0
    cte = (
        "WITH cand(id) AS ("
        "SELECT track_id FROM lib2_track_artists WHERE artist_id = ? "
        "UNION SELECT t2.id FROM lib2_albums a2 JOIN lib2_tracks t2 ON t2.album_id = a2.id "
        "WHERE a2.primary_artist_id = ? "
        "UNION SELECT t3.id FROM lib2_album_artists laa3 JOIN lib2_tracks t3 "
        "ON t3.album_id = laa3.album_id WHERE laa3.artist_id = ?) "
    )
    # cross join fixes the order (sqlite never reorders one): the artist's
    # candidates first, then their tracks and files, so it can't pick a scan
    return cte, (
        "cand CROSS JOIN lib2_tracks t ON t.id = cand.id "
        "JOIN lib2_track_files tf ON tf.track_id = t.id"
    ), 3


def _resolve_entity_files(
    conn: Any,
    entity_type: str,
    entity_id: int,
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> List[Tuple[int, str]]:
    """Return ``[(track_id, absolute_file_path), ...]`` for existing files on disk."""
    if not _table_exists(conn, "lib2_track_files") or not _table_exists(conn, "lib2_tracks"):
        return []
    etype = str(entity_type or "").strip().lower()
    rows = []
    if etype == "track":
        rows = conn.execute(
            "SELECT track_id, path FROM lib2_track_files WHERE track_id = ? AND path IS NOT NULL",
            (int(entity_id),),
        ).fetchall()
    elif etype in ("album", "release_group"):
        rows = conn.execute(
            """
            SELECT tf.track_id, tf.path
            FROM lib2_track_files tf
            JOIN lib2_tracks t ON t.id = tf.track_id
            WHERE t.album_id = ? AND tf.path IS NOT NULL
            ORDER BY t.id ASC
            """,
            (int(entity_id),),
        ).fetchall()
    elif etype == "artist":
        aid = int(entity_id)
        track_expr, t_slots, album_expr, a_slots, has_albums = _artist_membership_exprs(conn)
        album_join = "LEFT JOIN lib2_albums a ON a.id = t.album_id" if has_albums else ""
        params = [aid] * (len(t_slots) + len(a_slots))
        if params:
            cte, from_sql, cand_n = _artist_candidates(conn)
            rows = conn.execute(
                f"""
                {cte}SELECT tf.track_id, tf.path
                FROM {from_sql}
                {album_join}
                WHERE ({track_expr} OR {album_expr}) AND tf.path IS NOT NULL
                ORDER BY t.id ASC
                """,
                [aid] * cand_n + params,
            ).fetchall()

    resolved: List[Tuple[int, str]] = []
    for tid, raw_path in rows:
        fp = resolve_path(raw_path) if resolve_path else raw_path
        if fp and os.path.isfile(fp):
            resolved.append((int(tid), fp))
    return resolved


def _resolve_artist_file_specs(
    conn: Any,
    artist_id: int,
    values: Dict[str, Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> List[Dict[str, Any]]:
    """Build per-file tag specs for an artist rename/sort edit.

    Writes ``artist`` / ``artistsort`` ONLY on tracks where ``t.artist_id == artist_id``,
    and ``album_artist`` / ``albumartistsort`` ONLY on tracks whose album has
    ``a.artist_id == artist_id``. Guest tracks on compilations or other artists' albums
    keep their album's ``album_artist`` intact.
    """
    if not _table_exists(conn, "lib2_track_files") or not _table_exists(conn, "lib2_tracks"):
        return []
    new_name = values.get("name")
    new_sort = values.get("sort_name")
    if new_name is None and new_sort is None:
        return []

    aid = int(artist_id)
    old_name = str(values.get("_old_name") or "").strip()
    if not old_name and _table_exists(conn, "lib2_metadata_overrides"):
        # Prefer the current override value if the artist was already renamed before,
        # since lib2_artists.name keeps the original provider name.
        orow = conn.execute(
            "SELECT value_json FROM lib2_metadata_overrides "
            "WHERE entity_type = 'artist' AND entity_id = ? AND field_name = 'name' LIMIT 1",
            (aid,),
        ).fetchone()
        if orow and orow[0]:
            try:
                import json
                parsed = json.loads(orow[0])
                if isinstance(parsed, str) and parsed.strip():
                    old_name = parsed.strip()
            except Exception as exc:  # noqa: BLE001
                logger.debug("override old_name decode skipped: %s", exc)
    if not old_name and _table_exists(conn, "lib2_artists"):
        arow = conn.execute("SELECT name FROM lib2_artists WHERE id = ?", (aid,)).fetchone()
        if arow and arow[0]:
            old_name = str(arow[0]).strip()

    track_expr, t_slots, album_expr, a_slots, has_albums = _artist_membership_exprs(conn)
    album_join = "LEFT JOIN lib2_albums a ON a.id = t.album_id" if has_albums else ""
    if not t_slots and not a_slots:
        return []
    # SELECT computes (is_track_artist, is_album_artist) cleanly for both schemas.
    select_params = [aid] * len(t_slots) + [aid] * len(a_slots)
    where_params = [aid] * len(t_slots) + [aid] * len(a_slots)
    cte, from_sql, cand_n = _artist_candidates(conn)
    rows = conn.execute(
        f"""
        {cte}SELECT tf.track_id, tf.path,
               CASE WHEN {track_expr} THEN 1 ELSE 0 END AS is_track_artist,
               CASE WHEN {album_expr} THEN 1 ELSE 0 END AS is_album_artist
        FROM {from_sql}
        {album_join}
        WHERE ({track_expr} OR {album_expr}) AND tf.path IS NOT NULL
        ORDER BY t.id ASC
        """,
        [aid] * cand_n + select_params + where_params,
    ).fetchall()

    from core.metadata import tagfields as TF
    from core.metadata.common import get_mutagen_symbols
    symbols = get_mutagen_symbols()

    specs: List[Dict[str, Any]] = []
    for tid, raw_path, is_track_artist, is_album_artist in rows:
        fp = resolve_path(raw_path) if resolve_path else raw_path
        if not fp or not os.path.isfile(fp):
            continue
        audio = symbols.File(fp) if symbols else None
        fields: Dict[str, Any] = {}
        if is_track_artist:
            if new_name is not None:
                cur_artist = (TF.read(audio, symbols, "artist") or [""])[0] if audio is not None else ""
                fields["artist"] = _replace_artist_in_text(cur_artist, old_name, str(new_name))
                if audio is not None and old_name:
                    cur_artists = TF.read(audio, symbols, "artists")
                    updated_artists = _replace_artist_in_list(cur_artists, old_name, str(new_name))
                    if updated_artists is not None:
                        fields["artists"] = updated_artists
            if new_sort is not None:
                fields["artistsort"] = new_sort
        if is_album_artist:
            if new_name is not None:
                cur_aa = (TF.read(audio, symbols, "album_artist") or [""])[0] if audio is not None else ""
                fields["album_artist"] = _replace_artist_in_text(cur_aa, old_name, str(new_name))
                if audio is not None and old_name:
                    cur_aas = TF.read(audio, symbols, "album_artists")
                    updated_aas = _replace_artist_in_list(cur_aas, old_name, str(new_name))
                    if updated_aas is not None:
                        fields["album_artists"] = updated_aas
            if new_sort is not None:
                fields["albumartistsort"] = new_sort
        if fields:
            specs.append({"track_id": int(tid), "file_path": fp, "fields": fields})
    return specs


def build_override_file_specs(
    conn: Any,
    entity_type: str,
    entity_id: int,
    values: Dict[str, Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> List[Dict[str, Any]]:
    etype = str(entity_type or "").strip().lower()
    if etype == "artist":
        return _resolve_artist_file_specs(conn, entity_id, values, resolve_path=resolve_path)
    tag_fields = map_override_fields(etype, values)
    if not tag_fields:
        return []
    files = _resolve_entity_files(conn, etype, entity_id, resolve_path=resolve_path)
    return [
        {"track_id": tid, "file_path": fp, "fields": dict(tag_fields)}
        for tid, fp in files
    ]


def preview_override_write_through(
    conn: Any,
    entity_type: str,
    entity_id: int,
    values: Dict[str, Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> List[Dict[str, Any]]:
    """Return Phase 7 side-by-side tag diffs for a UI metadata edit without writing."""
    from core.metadata.tag_history import preview_batch_tag_changes
    specs = build_override_file_specs(conn, entity_type, entity_id, values, resolve_path=resolve_path)
    if not specs:
        return []
    return preview_batch_tag_changes(specs, conn=conn)


def apply_override_write_through(
    conn: Any,
    entity_type: str,
    entity_id: int,
    values: Dict[str, Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
    auto_lock: bool = False,
) -> Dict[str, Any]:
    """Write UI metadata edits through to audio files via Phase 7 (undoable batch)
    and optionally auto-lock every edited field via Phase 6."""
    from core.metadata import field_locks as FL
    from core.metadata.tag_history import apply_batch_tag_changes

    specs = build_override_file_specs(conn, entity_type, entity_id, values, resolve_path=resolve_path)
    if not specs:
        return {
            "applied_files": 0,
            "changed_fields": 0,
            "batch_id": None,
            "locked_fields": [],
            "errors": [],
        }

    res = apply_batch_tag_changes(
        conn,
        specs,
        label=f"UI edit ({entity_type} #{entity_id})",
        force_locked=True,  # deliberate user UI edit updates the file and re-locks
    )

    locked: List[str] = []
    if auto_lock and res.get("success"):
        for spec in specs:
            fp = spec["file_path"]
            tid = spec.get("track_id")
            for fname in spec["fields"].keys():
                canon = FL.canonical_field_name(fname)
                if FL.lock_field(conn, fp, canon, track_id=tid, reason="ui_edit"):
                    if canon not in locked:
                        locked.append(canon)

    return {
        "applied_files": int(res.get("applied_files") or 0),
        "changed_fields": int(res.get("changed_fields") or 0),
        "batch_id": res.get("batch_id"),
        "locked_fields": sorted(locked),
        "errors": list(res.get("errors") or []),
    }


def get_write_through_job(job_id: str) -> Optional[Dict[str, Any]]:
    with _WRITE_JOBS_LOCK:
        job = _WRITE_JOBS.get(job_id)
        return dict(job) if job is not None else None


def start_override_write_through_job(
    get_conn: Callable[[], Any],
    entity_type: str,
    entity_id: int,
    values: Dict[str, Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
    auto_lock: bool = False,
) -> Dict[str, Any]:
    """Run UI metadata write-through in a background thread so HTTP requests never
    block on file I/O and no SQLite write transaction is held open across disk writes."""
    job_id = uuid.uuid4().hex
    state: Dict[str, Any] = {
        "job_id": job_id,
        "entity_type": entity_type,
        "entity_id": int(entity_id),
        "status": "queued",
        "result": None,
        "error": None,
    }
    with _WRITE_JOBS_LOCK:
        _prune_write_jobs_locked()
        _WRITE_JOBS[job_id] = state
        _WRITE_JOBS_ORDER.append(job_id)

    def _run() -> None:
        from core.metadata import field_locks as FL
        from core.metadata.tag_history import apply_batch_tag_changes

        with _WRITE_JOBS_LOCK:
            _WRITE_JOBS[job_id]["status"] = "running"
        try:
            # 1. Short read-only lookup of affected files; close conn before file I/O.
            read_conn = get_conn()
            try:
                specs = build_override_file_specs(
                    read_conn, entity_type, entity_id, values, resolve_path=resolve_path
                )
            finally:
                read_conn.close()

            if not specs:
                res = {
                    "applied_files": 0,
                    "changed_fields": 0,
                    "batch_id": None,
                    "locked_fields": [],
                    "errors": [],
                }
            else:
                # 2. File I/O runs outside any open write transaction; tag_history only
                #    writes SQLite rows after disk saves finish.
                write_conn = get_conn()
                try:
                    batch_res = apply_batch_tag_changes(
                        write_conn,
                        specs,
                        label=f"UI edit ({entity_type} #{entity_id})",
                        force_locked=True,
                    )
                    locked: List[str] = []
                    if auto_lock and batch_res.get("success"):
                        for spec in specs:
                            fp = spec["file_path"]
                            tid = spec.get("track_id")
                            for fname in spec["fields"].keys():
                                canon = FL.canonical_field_name(fname)
                                if FL.lock_field(write_conn, fp, canon, track_id=tid, reason="ui_edit"):
                                    if canon not in locked:
                                        locked.append(canon)
                    write_conn.commit()
                finally:
                    write_conn.close()
                res = {
                    "applied_files": int(batch_res.get("applied_files") or 0),
                    "changed_fields": int(batch_res.get("changed_fields") or 0),
                    "batch_id": batch_res.get("batch_id"),
                    "locked_fields": sorted(locked),
                    "errors": list(batch_res.get("errors") or []),
                }

            with _WRITE_JOBS_LOCK:
                _WRITE_JOBS[job_id]["status"] = "completed"
                _WRITE_JOBS[job_id]["result"] = res
        except Exception as exc:  # noqa: BLE001
            logger.error("override write-through job %s failed: %s", job_id, exc)
            with _WRITE_JOBS_LOCK:
                _WRITE_JOBS[job_id]["status"] = "failed"
                _WRITE_JOBS[job_id]["error"] = str(exc)

    thread = threading.Thread(target=_run, name=f"override-write-{job_id[:8]}", daemon=True)
    thread.start()
    return {"job_id": job_id, "status": "queued", "thread": thread}


def unlock_cleared_override(
    conn: Any,
    entity_type: str,
    entity_id: int,
    field_name: str,
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
) -> int:
    """Release Phase 6 field locks when a user clears a UI metadata override."""
    from core.metadata import field_locks as FL

    etype = str(entity_type or "").strip().lower()
    if etype == "artist":
        specs = _resolve_artist_file_specs(conn, entity_id, {field_name: "x"}, resolve_path=resolve_path)
        unlocked = 0
        for spec in specs:
            for fname in spec["fields"].keys():
                if FL.unlock_field(conn, spec["file_path"], fname, track_id=spec.get("track_id")):
                    unlocked += 1
        return unlocked

    mapped = map_override_fields(etype, {field_name: "x"})
    if not mapped:
        return 0
    tag_field = next(iter(mapped.keys()))
    files = _resolve_entity_files(conn, etype, entity_id, resolve_path=resolve_path)
    unlocked = 0
    for tid, fp in files:
        if FL.unlock_field(conn, fp, tag_field, track_id=tid):
            unlocked += 1
    return unlocked


__all__ = [
    "map_override_fields",
    "build_override_file_specs",
    "preview_override_write_through",
    "apply_override_write_through",
    "start_override_write_through_job",
    "get_write_through_job",
    "unlock_cleared_override",
]
