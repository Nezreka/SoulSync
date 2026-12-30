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
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.make_perfect")

_ACTIVE_RUNS: Dict[str, Tuple[str, Optional[int]]] = {}
_RUN_STOP_EVENTS: Dict[str, threading.Event] = {}
_ACTIVE_RUNS_LOCK = threading.Lock()
_SHUTDOWN_EVENT = threading.Event()


def get_run_stop_event(run_id: str) -> threading.Event:
    """Return (creating if needed) the per-run user stop event for ``run_id``."""
    with _ACTIVE_RUNS_LOCK:
        ev = _RUN_STOP_EVENTS.get(run_id)
        if ev is None:
            ev = threading.Event()
            _RUN_STOP_EVENTS[run_id] = ev
        return ev


def get_shutdown_event() -> threading.Event:
    """Process-wide shutdown event checked by background Make it perfect runs."""
    return _SHUTDOWN_EVENT


def shutdown_perfect_runs() -> None:
    """Signal active Make it perfect runs to checkpoint 'paused' and exit cleanly."""
    _SHUTDOWN_EVENT.set()


def reset_shutdown_event() -> None:
    """Clear the shutdown event (used by tests)."""
    _SHUTDOWN_EVENT.clear()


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
        _RUN_STOP_EVENTS.setdefault(run_id, threading.Event())
        return None


def release_perfect_run_slot(run_id: str) -> None:
    with _ACTIVE_RUNS_LOCK:
        _ACTIVE_RUNS.pop(run_id, None)
        _RUN_STOP_EVENTS.pop(run_id, None)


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


def _scope_filter_sql(
    conn: Any,
    scope: str,
    entity_id: Optional[int],
    *,
    after_track_id: int,
    t_cols: set,
    a_cols: set,
    tf_cols: set,
) -> Tuple[str, List[Any]]:
    """Build WHERE clause and params matching both the production lib2 schema
    (``lib2_albums.primary_artist_id`` + ``lib2_track_artists``) and simplified
    schemas with ``artist_id``."""
    where_clauses = ["t.id > ?", "tf.path IS NOT NULL", "tf.path <> ''"]
    params: List[Any] = [int(after_track_id)]
    if "file_state" in tf_cols:
        where_clauses.append(
            "COALESCE(tf.file_state, 'active') NOT IN ('missing_confirmed', 'deleted')"
        )
    if "is_primary" in tf_cols:
        where_clauses.append(
            "(tf.is_primary = 1 OR NOT EXISTS ("
            "SELECT 1 FROM lib2_track_files tfp "
            "WHERE tfp.track_id = t.id AND tfp.is_primary = 1 "
            "AND tfp.path IS NOT NULL AND tfp.path <> ''"
            "))"
        )
    if scope == "track":
        where_clauses.append("t.id = ?")
        params.append(int(entity_id))
    elif scope == "album":
        where_clauses.append("t.album_id = ?")
        params.append(int(entity_id))
    elif scope == "artist":
        eid = int(entity_id)
        artist_checks: List[str] = []
        if "artist_id" in t_cols:
            artist_checks.append("t.artist_id = ?")
            params.append(eid)
        album_artist_col = (
            "primary_artist_id"
            if "primary_artist_id" in a_cols
            else ("artist_id" if "artist_id" in a_cols else None)
        )
        if album_artist_col:
            artist_checks.append(f"a.{album_artist_col} = ?")
            params.append(eid)
        if _table_columns(conn, "lib2_track_artists"):
            artist_checks.append(
                "EXISTS (SELECT 1 FROM lib2_track_artists lta "
                "WHERE lta.track_id = t.id AND lta.artist_id = ?)"
            )
            params.append(eid)
        if _table_columns(conn, "lib2_album_artists"):
            artist_checks.append(
                "EXISTS (SELECT 1 FROM lib2_album_artists laa "
                "WHERE laa.album_id = t.album_id AND laa.artist_id = ?)"
            )
            params.append(eid)
        if artist_checks:
            where_clauses.append("(" + " OR ".join(artist_checks) + ")")
        else:
            where_clauses.append("1 = 0")
    return " AND ".join(where_clauses), params


def _count_target_tracks(
    conn: Any,
    scope: str,
    entity_id: Optional[int],
    *,
    after_track_id: int = 0,
) -> int:
    t_cols = _table_columns(conn, "lib2_tracks")
    a_cols = _table_columns(conn, "lib2_albums")
    tf_cols = _table_columns(conn, "lib2_track_files")
    where_sql, params = _scope_filter_sql(
        conn, scope, entity_id,
        after_track_id=after_track_id,
        t_cols=t_cols, a_cols=a_cols, tf_cols=tf_cols,
    )
    album_join = "LEFT JOIN lib2_albums a ON a.id = t.album_id" if scope == "artist" and a_cols else ""
    row = conn.execute(
        f"SELECT COUNT(*) FROM lib2_tracks t "
        f"JOIN lib2_track_files tf ON tf.track_id = t.id "
        f"{album_join} WHERE {where_sql}",
        params,
    ).fetchone()
    return int(row[0] or 0) if row else 0


def _select_target_tracks(
    conn: Any,
    scope: str,
    entity_id: Optional[int],
    *,
    after_track_id: int = 0,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Fetch target tracks and their file paths + analysis BPM/key, ordered by track id
    for deterministic resumability. Pass ``limit`` to avoid loading the whole library."""
    t_cols = _table_columns(conn, "lib2_tracks")
    a_cols = _table_columns(conn, "lib2_albums")
    ar_cols = _table_columns(conn, "lib2_artists")
    tf_cols = _table_columns(conn, "lib2_track_files")
    ta_cols = _table_columns(conn, "lib2_track_analysis")
    has_analysis = bool(ta_cols)
    has_track_artists = bool(_table_columns(conn, "lib2_track_artists"))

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

    album_artist_col = (
        "primary_artist_id"
        if "primary_artist_id" in a_cols
        else ("artist_id" if "artist_id" in a_cols else None)
    )
    if "artist_id" in t_cols and album_artist_col:
        artist_id_expr = f"COALESCE(t.artist_id, a.{album_artist_col})"
    elif has_track_artists and album_artist_col:
        artist_id_expr = (
            "(SELECT lta.artist_id FROM lib2_track_artists lta "
            "WHERE lta.track_id = t.id ORDER BY lta.position ASC LIMIT 1)"
        )
        artist_id_expr = f"COALESCE({artist_id_expr}, a.{album_artist_col})"
    elif album_artist_col:
        artist_id_expr = f"a.{album_artist_col}"
    elif "artist_id" in t_cols:
        artist_id_expr = "t.artist_id"
    else:
        artist_id_expr = "NULL"

    artist_name_expr = (
        f"COALESCE(NULLIF(t.track_artist, ''), {col('ar', ar_cols, 'name')})"
        if "track_artist" in t_cols
        else col("ar", ar_cols, "name")
    )

    where_sql, params = _scope_filter_sql(
        conn, scope, entity_id,
        after_track_id=after_track_id,
        t_cols=t_cols, a_cols=a_cols, tf_cols=tf_cols,
    )
    limit_sql = ""
    if limit is not None and int(limit) > 0:
        limit_sql = "LIMIT ?"
        params.append(int(limit))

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
            {artist_name_expr},
            {col('ar', ar_cols, 'musicbrainz_id')},
            tf.path,
            {analysis_bpm},
            {analysis_key},
            {col('t', t_cols, 'album_id')},
            {col('ar', ar_cols, 'id')},
            tf.id,
            {col('tf', tf_cols, 'tags_json')},
            {col('a', a_cols, 'musicbrainz_release_group_id')}
        FROM lib2_tracks t
        JOIN lib2_track_files tf ON tf.track_id = t.id
        LEFT JOIN lib2_albums a ON a.id = t.album_id
        LEFT JOIN lib2_artists ar ON ar.id = {artist_id_expr}
        {analysis_join}
        WHERE {where_sql}
        ORDER BY t.id ASC
        {limit_sql}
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
            "album_id": int(r[18]) if r[18] is not None else None,
            "artist_id": int(r[19]) if r[19] is not None else None,
            "file_id": int(r[20]) if r[20] is not None else None,
            "tags_json": r[21],
            "musicbrainz_release_group_id": r[22],
        })
    return out


def _overlay_metadata_overrides(conn: Any, row: Dict[str, Any], fields: Dict[str, Any]) -> None:
    """Apply user metadata overrides (including 'Use file tags' values) from
    ``lib2_metadata_overrides`` so Make it perfect never reverts deliberate edits."""
    has_ov = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_metadata_overrides'"
    ).fetchone()
    if not has_ov:
        return
    import json

    def _load(etype: str, eid: Optional[int]) -> Dict[str, Any]:
        if not eid:
            return {}
        out: Dict[str, Any] = {}
        for fname, vjson in conn.execute(
            "SELECT field_name, value_json FROM lib2_metadata_overrides "
            "WHERE entity_type = ? AND entity_id = ?",
            (etype, int(eid)),
        ).fetchall():
            try:
                out[str(fname).lower()] = json.loads(vjson)
            except Exception:  # noqa: BLE001
                continue
        return out

    ar_ov = _load("artist", row.get("artist_id"))
    if ar_ov.get("name"):
        fields["artist"] = ar_ov["name"]
    if ar_ov.get("sort_name"):
        fields["artistsort"] = ar_ov["sort_name"]

    alb_ov = _load("release_group", row.get("album_id"))
    if alb_ov.get("title"):
        fields["album"] = alb_ov["title"]
    if alb_ov.get("release_date"):
        fields["date"] = str(alb_ov["release_date"])
    elif alb_ov.get("year") not in (None, ""):
        fields["date"] = str(alb_ov["year"])
    for ov_k, tag_k in (("label", "label"), ("genres", "genre"), ("mood", "mood"), ("explicit", "explicit")):
        if alb_ov.get(ov_k) not in (None, "", []):
            fields[tag_k] = alb_ov[ov_k]

    trk_ov = _load("track", row.get("track_id"))
    for ov_k, tag_k in (
        ("title", "title"),
        ("bpm", "bpm"),
        ("mood", "mood"),
        ("explicit", "explicit"),
        ("isrc", "isrc"),
        ("copyright", "copyright"),
    ):
        if trk_ov.get(ov_k) not in (None, "", []):
            fields[tag_k] = trk_ov[ov_k]


def _title_hand_set(conn: Any, track_id: Any) -> bool:
    """the track's title is in the override table (an edit or 'Use file tags')"""
    try:
        return bool(track_id) and conn.execute(
            "SELECT 1 FROM lib2_metadata_overrides WHERE entity_type='track' "
            "AND entity_id=? AND LOWER(field_name)='title'", (int(track_id),)).fetchone() is not None
    except Exception:  # noqa: BLE001 - no override table: nothing hand-set
        return False


def _keep_file_version_title(conn: Any, row: Dict[str, Any], fields: Dict[str, Any],
                             file_path: Optional[str]) -> None:
    """re-tag's #2549 rule: a file titled "Song (Instrumental)" under a library
    "Song" keeps its title, unless the user set the title by hand."""
    if not fields.get("title") or not row.get("file_id") or _title_hand_set(conn, row.get("track_id")):
        return
    try:
        # the scan's stored snapshot, the way a healer reads a file's word;
        # read once only when the file was never read
        from core.library2.tag_cache import stored_snapshot
        from core.tag_writer import keeps_version_title
        current = stored_snapshot(conn, row["file_id"], file_path, row.get("tags_json")).get("title")
    except Exception:  # noqa: BLE001 - unreadable: the write decides as before
        return
    if keeps_version_title(current, fields["title"]):
        fields.pop("title", None)


def _settle_release_group(conn: Any, row: Dict[str, Any], fields: Dict[str, Any],
                          file_path: Optional[str]) -> None:
    """re-tag's #2979 rule: the album's release group goes into a file without
    one, or in with the release that replaces the file's own."""
    if not row.get("musicbrainz_release_group_id") or not row.get("file_id"):
        return
    from core.library2.tag_cache import stored_snapshot
    from core.metadata.musicbrainz_tags import RELEASE_GROUP_TAG, group_goes_in
    from core.metadata.source import known_source_id_tags
    fields.pop(RELEASE_GROUP_TAG.lower(), None)
    held = stored_snapshot(conn, row["file_id"], file_path, row.get("tags_json"), need="source_ids")
    wanted = known_source_id_tags({key: row.get(key) for key in (
        "musicbrainz_release_id", "musicbrainz_release_group_id")})
    if group_goes_in(held.get("source_ids") or {}, wanted, row.get("musicbrainz_release_id")):
        fields[RELEASE_GROUP_TAG.lower()] = wanted[RELEASE_GROUP_TAG]


def _build_track_desired_fields(conn: Any, row: Dict[str, Any],
                                file_path: Optional[str] = None) -> Dict[str, Any]:
    """Assemble the complete desired tag dict for one track from catalogue + analysis
    + consensus provenance + user metadata overrides. ``file_path``: the file
    the fields go to, so its version qualifier can stay (#2549)."""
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

    # an album's id is no artist's, whoever stored it (#3172)
    if fields.get("musicbrainz_artist_id"):
        from core.library2.identity_history import is_a_releases_id
        if is_a_releases_id(conn, fields["musicbrainz_artist_id"]):
            fields.pop("musicbrainz_artist_id")

    # User overrides (Edit dialogs and 'Use file tags') always outrank raw provider columns.
    _overlay_metadata_overrides(conn, row, fields)
    _keep_file_version_title(conn, row, fields, file_path)
    _settle_release_group(conn, row, fields, file_path)

    # Phase 9: enrich genuine classical tracks with grouping and safe composer sort.
    from core.metadata.classical import apply_classical_tags
    return apply_classical_tags(fields)


def _keep_rule(conn: Any, row: Dict[str, Any]) -> Callable[[str, List[str], List[str]], Optional[str]]:
    """which of its tags a file keeps (``tag_history.KeepRule``): the artist's
    MusicBrainz id, when the file names another artist than the library"""
    def picked() -> bool:
        try:
            return conn.execute(
                "SELECT 1 FROM lib2_provider_attempts WHERE entity_type = 'artist' AND entity_id = ? AND service = "
                "'musicbrainz' AND (status = 'manual' OR detail = 'manual match')", (row.get("artist_id"),)).fetchone() is not None
        except Exception:  # noqa: BLE001 - a database without the table
            return False

    def wrong(mbid: str) -> bool:
        from core.library2.identity_history import is_a_releases_id, was_taken_off
        return is_a_releases_id(conn, mbid) or bool(
            row.get("artist_id") and was_taken_off(conn, "artist", row["artist_id"], "musicbrainz", mbid))

    def keep(field: str, held: List[str], wanted: List[str]) -> Optional[str]:
        if field != "musicbrainz_artist_id" or not held or held == wanted:
            return None
        from core.metadata.musicbrainz_tags import artist_id_goes_in
        said = artist_id_goes_in(held, wanted[0] if wanted else "", picked=picked(), wrong=wrong)
        return None if said == "goes" else said

    return keep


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
    wait_on_yield: bool = False,
    yield_poll_seconds: float = 2.0,
    chunk_size: int = 50,
    cancel_event: Optional[threading.Event] = None,
    stop_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Run (or resume) 'Make it perfect' for a track, album, artist, or the whole library.

    - ``dry_run=True`` returns paged side-by-side diffs without writing any files.
    - ``run_id`` resumes a previously paused run from its saved ``last_track_id``.
    - ``should_yield()`` is checked between tracks so background runs pause cleanly
      when the governor yields to playback. When ``wait_on_yield=True``, the run
      commits its checkpoint as ``paused``, waits for the governor to clear, marks
      itself ``running`` again, and finishes all remaining tracks under one batch.
    """
    from core.metadata import tag_health as THL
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

    if dry_run:
        total_remaining = _count_target_tracks(
            conn, scope, entity_id, after_track_id=cursor_track_id
        )
        fetch_limit = (int(preview_limit) + 1) if (preview_limit is not None and preview_limit > 0) else None
        rows = _select_target_tracks(
            conn, scope, entity_id, after_track_id=cursor_track_id, limit=fetch_limit
        )
        has_more = False
        page_targets = rows
        if preview_limit is not None and preview_limit > 0 and len(rows) > preview_limit:
            page_targets = rows[:preview_limit]
            has_more = True
        specs = []
        last_seen_id = cursor_track_id
        for row in page_targets:
            last_seen_id = int(row["track_id"])
            fp = resolve_path(row["file_path"]) if resolve_path else row["file_path"]
            if not fp or not os.path.isfile(fp):
                continue
            fields = _build_track_desired_fields(conn, row, fp)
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
                "keep": _keep_rule(conn, row),
            })
        previews = TH.preview_batch_tag_changes(specs, conn=conn)
        return {
            "success": True,
            "dry_run": True,
            "scope": scope,
            "entity_id": entity_id,
            "total_tracks": total_remaining,
            "returned_tracks": len(specs),
            "has_more": has_more,
            "next_after_track_id": last_seen_id if has_more else None,
            "previews": previews,
            # songs that keep their own MusicBrainz artist id beside another one here
            "kept_ids": sum(change["action"] == "kept" for one in previews for change in one["changes"]),
        }

    total_tracks = prior_processed + _count_target_tracks(
        conn, scope, entity_id, after_track_id=cursor_track_id
    )
    registered_local_stop = False
    if stop_event is not None:
        user_stop_ev = stop_event
    else:
        with _ACTIVE_RUNS_LOCK:
            existing_ev = _RUN_STOP_EVENTS.get(run_id)
            if existing_ev is None:
                existing_ev = threading.Event()
                _RUN_STOP_EVENTS[run_id] = existing_ev
                registered_local_stop = True
            user_stop_ev = existing_ev

    try:
        initial_status = "stopped" if user_stop_ev.is_set() else "running"
        cur.execute(
            """
            INSERT INTO lib2_perfect_runs
                (run_id, scope, entity_id, status, total_tracks, processed_tracks,
                 updated_files, skipped_locked, last_track_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                status = excluded.status,
                total_tracks = excluded.total_tracks,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                run_id,
                scope,
                entity_id,
                initial_status,
                total_tracks,
                prior_processed,
                prior_updated,
                prior_skipped,
                cursor_track_id,
            ),
        )
        conn.commit()

        processed = prior_processed
        updated_files = prior_updated
        skipped_locked = prior_skipped
        last_tid = cursor_track_id
        active_batch_id = prior_batch_id
        all_errors: List[str] = []
        paused = False
        stopped = user_stop_ev.is_set()
        step_limit = max(1, int(chunk_size or 50))
        poll_s = max(0.005, float(yield_poll_seconds))

        def _checkpoint(status_val: str) -> None:
            effective_status = (
                "stopped"
                if (status_val in ("running", "paused") and user_stop_ev.is_set())
                else status_val
            )
            err_text = "; ".join(all_errors) or None
            cur.execute(
                """
                UPDATE lib2_perfect_runs
                SET status = ?, processed_tracks = ?, updated_files = ?, skipped_locked = ?,
                    last_track_id = ?, batch_id = COALESCE(?, batch_id), error = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE run_id = ?
                """,
                (
                    effective_status,
                    processed,
                    updated_files,
                    skipped_locked,
                    last_tid,
                    active_batch_id,
                    err_text,
                    run_id,
                ),
            )
            conn.commit()

        def _flush(specs: List[Dict[str, Any]]) -> None:
            nonlocal updated_files, skipped_locked, active_batch_id
            if not specs:
                return
            apply_res = TH.apply_batch_tag_changes(
                conn,
                specs,
                label=f"Make it perfect ({scope})",
                batch_id=active_batch_id,
            )
            updated_files += int(apply_res.get("applied_files") or 0)
            skipped_locked += len(apply_res.get("skipped_locked") or [])
            if apply_res.get("kept_files"):
                logger.info("Make it perfect: %d file(s) keep their own MusicBrainz artist id, the library has another",
                            apply_res["kept_files"])
            if apply_res.get("batch_id"):
                active_batch_id = apply_res["batch_id"]
            if apply_res.get("errors"):
                all_errors.extend(apply_res["errors"])

        while not stopped:
            chunk = _select_target_tracks(
                conn, scope, entity_id, after_track_id=last_tid, limit=step_limit
            )
            if not chunk:
                break
            specs_to_apply: List[Dict[str, Any]] = []
            for row in chunk:
                if user_stop_ev.is_set():
                    stopped = True
                    break
                if cancel_event is not None and cancel_event.is_set():
                    paused = True
                    break
                if should_yield is not None and should_yield():
                    _flush(specs_to_apply)
                    specs_to_apply = []
                    if user_stop_ev.is_set():
                        stopped = True
                        break
                    _checkpoint("paused")
                    if not wait_on_yield:
                        paused = True
                        break
                    while should_yield():
                        deadline = time.monotonic() + poll_s
                        while True:
                            if user_stop_ev.is_set():
                                stopped = True
                                break
                            if cancel_event is not None and cancel_event.is_set():
                                paused = True
                                break
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                break
                            if user_stop_ev.wait(min(remaining, 0.05)):
                                stopped = True
                                break
                        if stopped or paused:
                            break
                    if stopped or paused:
                        break
                    _checkpoint("running")

                fp = resolve_path(row["file_path"]) if resolve_path else row["file_path"]
                last_tid = int(row["track_id"])
                processed += 1
                if not fp or not os.path.isfile(fp):
                    continue
                fields = _build_track_desired_fields(conn, row, fp)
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
                    "keep": _keep_rule(conn, row),
                })

            _flush(specs_to_apply)
            if user_stop_ev.is_set():
                stopped = True
            if stopped:
                _checkpoint("stopped")
                break
            if paused:
                _checkpoint("paused")
                break
            _checkpoint("running")

        if user_stop_ev.is_set():
            stopped = True
        final_status = (
            "stopped"
            if stopped
            else ("paused" if paused else ("completed" if not all_errors else "failed"))
        )
        _checkpoint(final_status)
        if updated_files > prior_updated:
            THL.invalidate_tag_health_cache()

        return {
            "success": len(all_errors) == 0,
            "run_id": run_id,
            "scope": scope,
            "entity_id": entity_id,
            "status": final_status,
            "total_tracks": total_tracks,
            "processed_tracks": processed,
            "updated_files": updated_files,
            "skipped_locked": skipped_locked,
            "last_track_id": last_tid,
            "batch_id": active_batch_id,
            "errors": all_errors,
        }
    finally:
        if registered_local_stop:
            with _ACTIVE_RUNS_LOCK:
                if run_id not in _ACTIVE_RUNS:
                    _RUN_STOP_EVENTS.pop(run_id, None)


def stop_perfect_run(conn: Any, run_id: str) -> Dict[str, Any]:
    """Stop a Make it perfect run permanently (status='stopped', not resumed on restart)."""
    rid = str(run_id or "").strip()
    if not rid:
        return {"success": False, "error": "Run not found", "not_found": True}

    with _ACTIVE_RUNS_LOCK:
        active_slot = _ACTIVE_RUNS.get(rid)
        ev = _RUN_STOP_EVENTS.get(rid)
        if ev is not None:
            ev.set()
        elif active_slot is not None:
            ev = threading.Event()
            ev.set()
            _RUN_STOP_EVENTS[rid] = ev

    cur = conn.cursor()
    row = None
    if _schema_present(cur):
        row = cur.execute(
            "SELECT run_id, scope, entity_id, status, total_tracks, processed_tracks, "
            "updated_files, skipped_locked, last_track_id, batch_id, error, created_at, updated_at "
            "FROM lib2_perfect_runs WHERE run_id = ?",
            (rid,),
        ).fetchone()

    if row is None:
        if active_slot is not None:
            slot_scope, slot_eid = active_slot
            return {
                "success": True,
                "run": {
                    "run_id": rid,
                    "scope": slot_scope,
                    "entity_id": slot_eid,
                    "status": "stopped",
                    "total_tracks": 0,
                    "processed_tracks": 0,
                    "updated_files": 0,
                    "skipped_locked": 0,
                    "last_track_id": 0,
                    "batch_id": None,
                    "error": None,
                    "created_at": None,
                    "updated_at": None,
                },
            }
        return {"success": False, "error": "Run not found", "not_found": True}

    if str(row[3] or "") in ("queued", "running", "paused"):
        cur.execute(
            "UPDATE lib2_perfect_runs "
            "SET status = 'stopped', updated_at = CURRENT_TIMESTAMP "
            "WHERE run_id = ? AND status IN ('queued', 'running', 'paused')",
            (rid,),
        )
        conn.commit()
        row = cur.execute(
            "SELECT run_id, scope, entity_id, status, total_tracks, processed_tracks, "
            "updated_files, skipped_locked, last_track_id, batch_id, error, created_at, updated_at "
            "FROM lib2_perfect_runs WHERE run_id = ?",
            (rid,),
        ).fetchone()

    return {
        "success": True,
        "run": {
            "run_id": str(row[0]),
            "scope": str(row[1]),
            "entity_id": row[2],
            "status": str(row[3]),
            "total_tracks": int(row[4] or 0),
            "processed_tracks": int(row[5] or 0),
            "updated_files": int(row[6] or 0),
            "skipped_locked": int(row[7] or 0),
            "last_track_id": int(row[8] or 0),
            "batch_id": row[9],
            "error": row[10],
            "created_at": row[11],
            "updated_at": row[12],
        },
    }


def list_interrupted_perfect_runs(conn: Any) -> List[Dict[str, Any]]:
    """Return Make it perfect runs left in 'running' or 'paused' in the DB."""
    if not _schema_present(conn.cursor()):
        return []
    rows = conn.execute(
        "SELECT run_id, scope, entity_id, status, total_tracks, processed_tracks, "
        "updated_files, skipped_locked, last_track_id, batch_id, error, created_at, updated_at "
        "FROM lib2_perfect_runs "
        "WHERE status IN ('running', 'paused') "
        "ORDER BY created_at ASC, rowid ASC"
    ).fetchall()
    return [
        {
            "run_id": str(r[0]),
            "scope": str(r[1]),
            "entity_id": r[2],
            "status": str(r[3]),
            "total_tracks": int(r[4] or 0),
            "processed_tracks": int(r[5] or 0),
            "updated_files": int(r[6] or 0),
            "skipped_locked": int(r[7] or 0),
            "last_track_id": int(r[8] or 0),
            "batch_id": r[9],
            "error": r[10],
            "created_at": r[11],
            "updated_at": r[12],
        }
        for r in rows
    ]


def get_active_library_run(conn: Any) -> Optional[Dict[str, Any]]:
    """Return the latest active ('running' or 'paused') library-wide run, if any."""
    if not _schema_present(conn.cursor()):
        return None
    row = conn.execute(
        "SELECT run_id, scope, entity_id, status, total_tracks, processed_tracks, "
        "updated_files, skipped_locked, last_track_id, batch_id, error, created_at, updated_at "
        "FROM lib2_perfect_runs "
        "WHERE scope = 'library' AND status IN ('running', 'paused') "
        "ORDER BY updated_at DESC, rowid DESC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    return {
        "run_id": str(row[0]),
        "scope": str(row[1]),
        "entity_id": row[2],
        "status": str(row[3]),
        "total_tracks": int(row[4] or 0),
        "processed_tracks": int(row[5] or 0),
        "updated_files": int(row[6] or 0),
        "skipped_locked": int(row[7] or 0),
        "last_track_id": int(row[8] or 0),
        "batch_id": row[9],
        "error": row[10],
        "created_at": row[11],
        "updated_at": row[12],
    }


def resume_interrupted_perfect_runs(
    open_conn: Callable[[], Any],
    *,
    resolve_path: Optional[Callable[[str], Optional[str]]] = None,
    should_yield: Optional[Callable[[], bool]] = None,
    yield_poll_seconds: float = 2.0,
    cancel_event: Optional[threading.Event] = None,
    background: bool = True,
) -> List[str]:
    """Resume any Make it perfect runs left 'running' or 'paused' after a restart.

    Runs are resumed sequentially through the background governor so they never
    overlap each other or fight active playback. Runs already active in this
    process are skipped. Returns the list of ``run_id``s scheduled to resume.
    """
    from contextlib import closing

    with closing(open_conn()) as conn:
        candidates = list_interrupted_perfect_runs(conn)

    with _ACTIVE_RUNS_LOCK:
        active_ids = set(_ACTIVE_RUNS.keys())
    pending = [r for r in candidates if r["run_id"] not in active_ids]
    if not pending:
        return []

    if resolve_path is None:
        try:
            from core.library2.paths import resolve_lib2_path
            resolve_path = resolve_lib2_path
        except Exception:  # noqa: BLE001
            resolve_path = None

    yield_fn = should_yield if should_yield is not None else governor_should_yield
    stop_ev = cancel_event if cancel_event is not None else _SHUTDOWN_EVENT
    scheduled_ids = [r["run_id"] for r in pending]

    def _worker() -> None:
        for item in pending:
            if stop_ev.is_set():
                break
            rid = item["run_id"]
            scope = item["scope"]
            eid = item["entity_id"]
            conflict = acquire_perfect_run_slot(rid, scope, eid)
            if conflict is not None:
                logger.info(
                    "Skipping startup resume of Make it perfect run %s (conflicts with active %s)",
                    rid, conflict,
                )
                continue
            try:
                with closing(open_conn()) as bg_conn:
                    current_row = bg_conn.execute(
                        "SELECT status FROM lib2_perfect_runs WHERE run_id = ?",
                        (rid,),
                    ).fetchone()
                    if not current_row or str(current_row[0]) not in ("running", "paused"):
                        continue
                    logger.info(
                        "Resuming interrupted Make it perfect run %s (scope=%s, last_track_id=%s)",
                        rid, scope, item["last_track_id"],
                    )
                    run_make_it_perfect(
                        bg_conn,
                        scope,
                        eid,
                        run_id=rid,
                        dry_run=False,
                        resolve_path=resolve_path,
                        should_yield=yield_fn,
                        wait_on_yield=True,
                        yield_poll_seconds=yield_poll_seconds,
                        cancel_event=stop_ev,
                    )
                    bg_conn.commit()
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed resuming Make it perfect run %s: %s", rid, exc)
            finally:
                release_perfect_run_slot(rid)

    if background:
        threading.Thread(
            target=_worker,
            name="make-perfect-recovery",
            daemon=True,
        ).start()
    else:
        _worker()
    return scheduled_ids


__all__ = [
    "VALID_SCOPES",
    "scopes_overlap",
    "acquire_perfect_run_slot",
    "release_perfect_run_slot",
    "get_shutdown_event",
    "get_run_stop_event",
    "shutdown_perfect_runs",
    "reset_shutdown_event",
    "governor_should_yield",
    "ensure_perfect_runs_schema",
    "list_interrupted_perfect_runs",
    "get_active_library_run",
    "resume_interrupted_perfect_runs",
    "stop_perfect_run",
    "run_make_it_perfect",
]
