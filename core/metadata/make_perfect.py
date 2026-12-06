"""'Make it perfect': one resumable, governor-aware action for a track, album,
artist, or the whole library (Phase 8).

Combines Phases 3 through 7:
- Gathers complete metadata for every target track (catalogue fields, MusicBrainz
  IDs, ISRC, BPM/key from song analysis, consensus provenance values, optional
  synced lyrics and best-available cover art).
- Respects per-field locks (Phase 6) so hand-locked fields are never overwritten.
- Supports ``dry_run=True`` for a side-by-side preview (Phase 7) before touching
  a single file.
- Applies writes through ``tag_history.apply_batch_tag_changes`` so the whole
  run gets a single ``batch_id`` with one-click undo (Phase 7).
- Persists resumable cursor state in ``lib2_perfect_runs`` and checks a
  background-governor ``should_yield`` predicate between tracks so library-wide
  runs step aside immediately when playback or interactive load starts.
"""

from __future__ import annotations

import os
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.make_perfect")

_ACTIVE_RUNS: Dict[str, Tuple[str, Optional[int]]] = {}
_ACTIVE_RUNS_LOCK = threading.Lock()


def scopes_overlap(
    scope_a: str,
    entity_a: Optional[int],
    scope_b: str,
    entity_b: Optional[int],
) -> bool:
    """True when two Make it perfect scopes could touch the same files."""
    if scope_a == "library" or scope_b == "library":
        return True
    if scope_a == scope_b:
        return entity_a == entity_b
    return True


def acquire_perfect_run_slot(
    run_id: str, scope: str, entity_id: Optional[int]
) -> Optional[str]:
    """Register an active run if no overlapping run is active.
    Returns the conflicting ``run_id`` if blocked, or ``None`` on success."""
    with _ACTIVE_RUNS_LOCK:
        for other_id, (other_scope, other_eid) in _ACTIVE_RUNS.items():
            if other_id != run_id and scopes_overlap(scope, entity_id, other_scope, other_eid):
                return other_id
        _ACTIVE_RUNS[run_id] = (scope, entity_id)
        return None


def release_perfect_run_slot(run_id: str) -> None:
    with _ACTIVE_RUNS_LOCK:
        _ACTIVE_RUNS.pop(run_id, None)


def governor_should_yield() -> bool:
    """Check SoulSync's background work governor so Make it perfect pauses during playback/load."""
    try:
        from core.background_work.governor import MEDIUM, get_governor
        return get_governor().gate("make_it_perfect", MEDIUM) is not None
    except Exception:  # noqa: BLE001
        return False

LIB2_PERFECT_RUNS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_perfect_runs (
    run_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    entity_id INTEGER,
    status TEXT NOT NULL DEFAULT 'running',
    total_tracks INTEGER NOT NULL DEFAULT 0,
    processed_tracks INTEGER NOT NULL DEFAULT 0,
    updated_files INTEGER NOT NULL DEFAULT 0,
    skipped_locked INTEGER NOT NULL DEFAULT 0,
    last_track_id INTEGER NOT NULL DEFAULT 0,
    batch_id TEXT,
    error TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

VALID_SCOPES = frozenset({"track", "album", "artist", "library"})


def _schema_present(cursor: Any) -> bool:
    row = cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_perfect_runs'"
    ).fetchone()
    return row is not None


def ensure_perfect_runs_schema(cursor: Any) -> None:
    if not _schema_present(cursor):
        cursor.execute(LIB2_PERFECT_RUNS_DDL)


def _table_columns(conn: Any, table: str) -> set:
    try:
        return {str(r[1]).lower() for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:  # noqa: BLE001
        return set()


def _select_target_tracks(
    conn: Any,
    scope: str,
    entity_id: Optional[int],
    *,
    after_track_id: int = 0,
) -> List[Dict[str, Any]]:
    """Fetch target tracks and their file paths + analysis BPM/key, ordered by track id
    for deterministic resumability."""
    t_cols = _table_columns(conn, "lib2_tracks")
    a_cols = _table_columns(conn, "lib2_albums")
    ar_cols = _table_columns(conn, "lib2_artists")
    ta_cols = _table_columns(conn, "lib2_track_analysis")
    has_analysis = bool(ta_cols)

    def col(alias: str, cols: set, name: str, default: str = "NULL") -> str:
        return f"{alias}.{name}" if name in cols else default

    analysis_join = (
        "LEFT JOIN lib2_track_analysis ta ON ta.track_id = t.id" if has_analysis else ""
    )
    analysis_bpm = "ta.bpm" if "bpm" in ta_cols else "NULL"
    if "camelot_key" in ta_cols:
        analysis_key = "ta.camelot_key"
    elif "key" in ta_cols:
        analysis_key = "ta.key"
    else:
        analysis_key = "NULL"

    where_clauses = ["t.id > ?"]
    params: List[Any] = [int(after_track_id)]
    if scope == "track":
        where_clauses.append("t.id = ?")
        params.append(int(entity_id))
    elif scope == "album":
        where_clauses.append("t.album_id = ?")
        params.append(int(entity_id))
    elif scope == "artist":
        where_clauses.append("(t.artist_id = ? OR a.artist_id = ?)")
        params.extend([int(entity_id), int(entity_id)])

    sql = f"""
        SELECT
            t.id,
            {col('t', t_cols, 'title')},
            {col('t', t_cols, 'isrc')},
            {col('t', t_cols, 'bpm')},
            {col('t', t_cols, 'mood')},
            {col('t', t_cols, 'copyright')},
            {col('t', t_cols, 'musicbrainz_id')},
            {col('t', t_cols, 'explicit')},
            {col('a', a_cols, 'title')},
            {col('a', a_cols, 'release_date')},
            {col('a', a_cols, 'year')},
            {col('a', a_cols, 'label')},
            {col('a', a_cols, 'musicbrainz_id')},
            {col('ar', ar_cols, 'name')},
            {col('ar', ar_cols, 'musicbrainz_id')},
            tf.path,
            {analysis_bpm},
            {analysis_key}
        FROM lib2_tracks t
        JOIN lib2_track_files tf ON tf.track_id = t.id
        LEFT JOIN lib2_albums a ON a.id = t.album_id
        LEFT JOIN lib2_artists ar ON ar.id = COALESCE(t.artist_id, a.artist_id)
        {analysis_join}
        WHERE {' AND '.join(where_clauses)}
        ORDER BY t.id ASC
    """
    rows = conn.execute(sql, params).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        out.append({
            "track_id": int(r[0]),
            "title": r[1],
            "isrc": r[2],
            "bpm": r[3] or r[16],
            "mood": r[4],
            "copyright": r[5],
            "musicbrainz_recording_id": r[6],
            "explicit": r[7],
            "album": r[8],
            "date": r[9] or (str(r[10]) if r[10] else None),
            "label": r[11],
            "musicbrainz_release_id": r[12],
            "artist": r[13],
            "musicbrainz_artist_id": r[14],
            "file_path": r[15],
            "key": r[17],
        })
    return out


def _build_track_desired_fields(conn: Any, row: Dict[str, Any]) -> Dict[str, Any]:
    """Assemble the complete desired tag dict for one track from catalogue + analysis
    + consensus provenance."""
    from core.metadata.consensus import get_track_provenance

    fields: Dict[str, Any] = {}
    for key in (
        "title", "artist", "album", "date", "label", "isrc", "copyright",
        "mood", "bpm", "key", "explicit",
        "musicbrainz_recording_id", "musicbrainz_release_id", "musicbrainz_artist_id",
    ):
        val = row.get(key)
        if val not in (None, ""):
            fields[key] = val

    # Consensus provenance fills any extra rich fields (credits, barcode, catalognumber, etc.)
    prov = get_track_provenance(conn, row["track_id"])
    for fname, info in prov.items():
        if fname not in fields and info.get("value") not in (None, ""):
            fields[fname] = info["value"]

    return fields


def run_make_it_perfect(
    conn: Any,
    scope: str,
    entity_id: Optional[int] = None,
    *,
    run_id: Optional[str] = None,
    dry_run: bool = False,
    preview_limit: Optional[int] = None,
    after_track_id: int = 0,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
    cover_provider: Optional[Callable[[Dict[str, Any]], Optional[Tuple[bytes, str]]]] = None,
    lyrics_provider: Optional[Callable[[Dict[str, Any]], Optional[str]]] = None,
    should_yield: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """Run (or resume) 'Make it perfect' for a track, album, artist, or the whole library.

    - ``dry_run=True`` returns side-by-side diffs without writing any files.
    - ``run_id`` resumes a previously paused run from its saved ``last_track_id``.
    - ``should_yield()`` is checked between tracks so background runs pause cleanly
      when the governor yields to playback.
    """
    from core.metadata import tag_history as TH

    scope = str(scope or "").strip().lower()
    if scope not in VALID_SCOPES:
        return {"success": False, "error": f"Invalid scope: {scope!r}"}
    if scope != "library" and entity_id is None:
        return {"success": False, "error": f"entity_id is required for scope={scope!r}"}

    cur = conn.cursor()
    ensure_perfect_runs_schema(cur)

    cursor_track_id = int(after_track_id or 0)
    prior_processed = 0
    prior_updated = 0
    prior_skipped = 0
    prior_batch_id: Optional[str] = None
    if run_id:
        existing = cur.execute(
            "SELECT scope, entity_id, last_track_id, processed_tracks, updated_files, "
            "skipped_locked, batch_id "
            "FROM lib2_perfect_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if existing:
            scope = str(existing[0])
            entity_id = existing[1]
            cursor_track_id = int(existing[2] or 0)
            prior_processed = int(existing[3] or 0)
            prior_updated = int(existing[4] or 0)
            prior_skipped = int(existing[5] or 0)
            prior_batch_id = existing[6]
    else:
        run_id = uuid.uuid4().hex

    targets = _select_target_tracks(conn, scope, entity_id, after_track_id=cursor_track_id)
    total_tracks = prior_processed + len(targets)

    if dry_run:
        has_more = False
        page_targets = targets
        if preview_limit is not None and preview_limit > 0 and len(targets) > preview_limit:
            page_targets = targets[:preview_limit]
            has_more = True
        specs = []
        last_seen_id = cursor_track_id
        for row in page_targets:
            last_seen_id = int(row["track_id"])
            fp = resolve_path(row["file_path"]) if resolve_path else row["file_path"]
            if not fp or not os.path.isfile(fp):
                continue
            fields = _build_track_desired_fields(conn, row)
            if lyrics_provider:
                lrc = lyrics_provider(row)
                if lrc:
                    fields["synced_lyrics"] = lrc
            cov = cover_provider(row) if cover_provider else None
            specs.append({
                "file_path": fp,
                "track_id": row["track_id"],
                "fields": fields,
                "cover_data": cov,
            })
        previews = TH.preview_batch_tag_changes(specs, conn=conn)
        return {
            "success": True,
            "dry_run": True,
            "scope": scope,
            "entity_id": entity_id,
            "total_tracks": len(targets),
            "returned_tracks": len(specs),
            "has_more": has_more,
            "next_after_track_id": last_seen_id if has_more else None,
            "previews": previews,
        }

    cur.execute(
        """
        INSERT INTO lib2_perfect_runs
            (run_id, scope, entity_id, status, total_tracks, processed_tracks,
             updated_files, skipped_locked, last_track_id)
        VALUES (?, ?, ?, 'running', ?, ?, ?, ?, ?)
        ON CONFLICT(run_id) DO UPDATE SET
            status = 'running',
            total_tracks = excluded.total_tracks,
            updated_at = CURRENT_TIMESTAMP
        """,
        (run_id, scope, entity_id, total_tracks, prior_processed, prior_updated, prior_skipped, cursor_track_id),
    )

    specs_to_apply: List[Dict[str, Any]] = []
    processed = prior_processed
    last_tid = cursor_track_id
    paused = False

    for row in targets:
        if should_yield is not None and should_yield():
            paused = True
            break
        fp = resolve_path(row["file_path"]) if resolve_path else row["file_path"]
        last_tid = row["track_id"]
        processed += 1
        if not fp or not os.path.isfile(fp):
            continue
        fields = _build_track_desired_fields(conn, row)
        if lyrics_provider:
            lrc = lyrics_provider(row)
            if lrc:
                fields["synced_lyrics"] = lrc
        cov = cover_provider(row) if cover_provider else None
        specs_to_apply.append({
            "file_path": fp,
            "track_id": row["track_id"],
            "fields": fields,
            "cover_data": cov,
        })

    apply_res = TH.apply_batch_tag_changes(
        conn,
        specs_to_apply,
        label=f"Make it perfect ({scope})",
        batch_id=prior_batch_id,
    )
    updated_files = prior_updated + int(apply_res.get("applied_files") or 0)
    skipped_locked = prior_skipped + len(apply_res.get("skipped_locked") or [])
    final_status = "paused" if paused else ("completed" if apply_res.get("success") else "failed")
    err_text = "; ".join(apply_res.get("errors") or []) or None

    cur.execute(
        """
        UPDATE lib2_perfect_runs
        SET status = ?, processed_tracks = ?, updated_files = ?, skipped_locked = ?,
            last_track_id = ?, batch_id = COALESCE(?, batch_id), error = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE run_id = ?
        """,
        (
            final_status,
            processed,
            updated_files,
            skipped_locked,
            last_tid,
            apply_res.get("batch_id"),
            err_text,
            run_id,
        ),
    )

    return {
        "success": apply_res.get("success", False),
        "run_id": run_id,
        "scope": scope,
        "entity_id": entity_id,
        "status": final_status,
        "total_tracks": total_tracks,
        "processed_tracks": processed,
        "updated_files": updated_files,
        "skipped_locked": skipped_locked,
        "last_track_id": last_tid,
        "batch_id": apply_res.get("batch_id"),
        "errors": apply_res.get("errors") or [],
    }


__all__ = [
    "VALID_SCOPES",
    "scopes_overlap",
    "acquire_perfect_run_slot",
    "release_perfect_run_slot",
    "governor_should_yield",
    "ensure_perfect_runs_schema",
    "run_make_it_perfect",
]
