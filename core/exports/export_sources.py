"""Wire the real cheapest-first sources for the export MBID waterfall (#903).

``mbid_resolver`` is the pure waterfall; this module supplies the real I/O behind each
source and assembles the ``resolve_fn`` the export job uses:

1. **cache** — ``recording_mbid_cache`` (persistent (artist,title)->mbid).
2. **DB** — a text-matched library track's ``tracks.musicbrainz_recording_id``.
3. **file** — ``MUSICBRAINZ_RECORDING_ID`` tag of that track's file (when the DB row had
   no recording id but the file was tagged on import).
4. **ISRC** — discovery already pinned this row to a Deezer track id (``extra_data``);
   fetch that track's ISRC and resolve it to a recording MBID via MusicBrainz's exact
   ``/isrc/`` lookup. Script/language independent, so it catches dual-title and
   romanised-name tracks the live text search below misses.
5. **MusicBrainz** — live ``match_recording(track, artist)`` (rate-limited tail).

Every source is wrapped so any failure (missing table, unreadable file, MB timeout) returns
None — the waterfall just falls through, the export never breaks. ``build_resolve_fn`` also
writes a fresh non-cache hit back to the cache so the next export of the same song is free.

The DB and file rungs are gated: ``tracks.musicbrainz_recording_id`` is populated verbatim
from file tags at import (``core/imports/side_effects.py``), so a mis-tagged file poisons
both rungs identically. Before accepting either rung's MBID, ``build_resolve_fn`` rejects
it when the ``mbid_mismatch_detector`` repair job already has a pending finding against
that track/file — that job has already checked the MBID against MusicBrainz and found it
names a different recording. A rejected rung is a miss, so the waterfall falls through
instead of exporting the wrong recording. No network call is added to the cheap rungs.
"""

from __future__ import annotations

import json
import threading
from core.acceleration import ratio as sequence_ratio
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

from core.exports.mbid_resolver import (
    SRC_CACHE,
    SRC_DB,
    SRC_FILE,
    SRC_ISRC,
    SRC_MUSICBRAINZ,
    normalize_key,
    resolve_recording_mbid,
)
logger = get_logger("exports.export_sources")


# The library half of the waterfall reads Library v2 (docs §50.4.4.15). The
# artist side of the text match goes through the indexed ``name_key`` — SQLite's
# ``LOWER()`` is ASCII-only, so the old comparison silently skipped the DB step
# for every non-Latin artist and sent those rows on to the rate-limited
# MusicBrainz tail. The title keeps ``LOWER()``: lib2 has no folded title key,
# and inventing one here would only move the same limitation.
_MATCHED_TRACK_SQL = """
    SELECT t.musicbrainz_id, t.spotify_id, t.external_ids, t.id,
           (SELECT f.path FROM lib2_track_files f
             WHERE f.track_id = t.id
               AND COALESCE(f.file_state, 'active') = 'active'
               AND f.path IS NOT NULL AND f.path != ''
             ORDER BY f.is_primary DESC, f.id LIMIT 1) AS file_path
      FROM lib2_tracks t
      JOIN lib2_albums al ON al.id = t.album_id
      JOIN lib2_artists ar ON ar.id = al.primary_artist_id
     WHERE LOWER(t.title) = LOWER(?) AND ar.name_key = ?
     ORDER BY (t.musicbrainz_id IS NULL), t.id
     LIMIT 1
"""


def _name_key(name: str) -> str:
    from core.library2.importer import normalize_name

    return normalize_name(str(name or ""))


def _matched_track(artist: str, title: str) -> Optional[Dict[str, Any]]:
    """The library track a (artist, title) pair names, or ``None``.

    Fail-safe by contract: every caller is one rung of a waterfall, so a missing
    table or an unreadable database means "this source has no answer", never an
    export that stops.
    """
    if not title:
        return None
    try:
        from database.music_database import get_database
        db = get_database()
        conn = db._get_connection()
        try:
            cur = conn.cursor()
            cur.execute(_MATCHED_TRACK_SQL, (title, _name_key(artist)))
            row = cur.fetchone()
            if not row:
                return None
            return {
                "musicbrainz_id": row[0],
                "spotify_id": row[1],
                "external_ids": row[2],
                "track_id": row[3],
                "file_path": row[4],
            }
        finally:
            try:
                conn.close()
            except Exception:  # noqa: S110
                pass
    except Exception as exc:
        logger.debug(f"export db_match failed for '{artist} - {title}': {exc}")
        return None


def _db_match(artist: str, title: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Text-match a library track by (artist, title); return (recording_mbid, file_path,
    track_id). Any may be None. Fail-safe — any DB error returns (None, None, None).
    ``track_id`` is the lib2 track the repair jobs key their findings on, used to
    cross-check the finding the mbid_mismatch job may already have on file for it."""
    row = _matched_track(artist, title)
    if not row:
        return (None, None, None)
    track_id = row.get("track_id")
    return ((row["musicbrainz_id"] or None), (row["file_path"] or None),
            (str(track_id) if track_id is not None else None))


def db_recording_mbid(artist: str, title: str) -> Optional[str]:
    """Recording MBID stored on a matched library track (``musicbrainz_recording_id``)."""
    return _db_match(artist, title)[0]


# Services this export can address a track by. lib2 stores the two most indexed
# ids in their own columns and every other provider in ``external_ids``, so
# Spotify is read from the column and Deezer from the JSON — the same split the
# rest of lib2 makes, not a special case for exports.
_SERVICES = ("spotify", "deezer")


def db_service_track_id(artist: str, title: str, service: str) -> Optional[str]:
    """The service track ID stored on a matched library track — what lets a mirrored
    playlist be exported BACK to Spotify/Deezer without re-searching, since enrichment
    already pinned it (#945). Text-matches by (artist, title), same as the MBID
    resolver. Fail-safe: any miss/error returns None."""
    name = (service or "").lower()
    if name not in _SERVICES or not title:
        return None
    row = _matched_track(artist, title)
    if not row:
        return None
    if name == "spotify" and row["spotify_id"]:
        return row["spotify_id"]
    try:
        from core.library2.provider_ids import parse_external_ids

        return parse_external_ids(row["external_ids"]).get(name) or None
    except Exception as exc:
        logger.debug(f"export service-id lookup failed for '{artist} - {title}' ({service}): {exc}")
        return None


def build_service_resolve_fn(service: str) -> Callable[..., Tuple[Optional[str], Optional[str]]]:
    """resolve_fn for service-playlist export: ``(artist, title, track=None) ->
    (service_track_id, 'library')``. Plugs into ``resolve_playlist_tracks(...,
    id_key='service_track_id')`` exactly like the MBID resolver plugs in for ListenBrainz;
    the row itself is not needed here."""
    def resolve_fn(artist: str, title: str, track: Optional[Dict[str, Any]] = None) -> Tuple[Optional[str], Optional[str]]:
        tid = db_service_track_id(artist, title, service)
        return (tid, "library" if tid else None)
    return resolve_fn


def service_id_from_extra_data(track: Any, service: str) -> Optional[str]:
    """The target-service track ID the DISCOVERY step already resolved for this mirrored
    track, read from its ``extra_data`` blob (#945 — Boulder: "all 50 are discovered to
    Deezer already, it's not using any of that"). This is free (no API call) and reliable
    (it's the same id used to mirror the track).

    Only trusted when the track was discovered ON the export's target service — a
    Deezer-discovered track carries a Deezer id under ``matched_data['id']``, and its
    ``provider`` is the service name. A ``wing_it_fallback`` provider (the low-confidence
    guess path) deliberately does NOT match here, so those fall through to the library/
    none path rather than risk a wrong track in the exported playlist."""
    raw = track.get("extra_data") if isinstance(track, dict) else None
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return None
    if not isinstance(data, dict) or not data.get("discovered"):
        return None
    if str(data.get("provider") or "").lower() != str(service or "").lower():
        return None
    matched = data.get("matched_data")
    tid = matched.get("id") if isinstance(matched, dict) else None
    return str(tid) if tid else None


def _track_field(track: Dict[str, Any], *names: str) -> str:
    for n in names:
        v = track.get(n)
        if v:
            return str(v)
    return ""


def resolve_service_track_ids(
    tracks: List[Dict[str, Any]],
    service: str,
    *,
    db_fn: Optional[Callable[[str, str, str], Optional[str]]] = None,
    search_id_fn: Optional[Callable[[str, str], Optional[str]]] = None,
    on_progress: Optional[Callable[[int, int, Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Resolve a mirrored playlist's tracks to target-service track IDs for export.

    Waterfall per track: the discovery cache (``extra_data`` — free + already confidently
    matched) → the library track's stored service id → (only when ``search_id_fn`` is
    given, i.e. the opt-in backfill toggle) a confident live-search match. A track that
    clears none of these is reported unmatched (caller skips it — never a guessed/wrong
    id). Returns ``{"resolved": [{artist, title, album, service_track_id}], "stats":
    {...}}`` with ``from_cache`` / ``from_library`` / ``from_search`` / ``unmatched``
    tallies for the status display.
    """
    db_fn = db_fn or db_service_track_id
    total = len(tracks or [])
    resolved: List[Dict[str, Any]] = []
    stats: Dict[str, Any] = {
        "total": total, "resolved": 0, "unmatched": 0,
        "from_cache": 0, "from_library": 0, "from_search": 0,
    }
    for i, t in enumerate(tracks or []):
        if not isinstance(t, dict):
            t = {}
        artist = _track_field(t, "artist", "artist_name", "creator")
        title = _track_field(t, "title", "track_name", "name")
        album = _track_field(t, "album", "album_name", "release_name")

        tid = service_id_from_extra_data(t, service)
        if tid:
            stats["from_cache"] += 1
        else:
            tid = db_fn(artist, title, service)
            if tid:
                stats["from_library"] += 1
            elif search_id_fn is not None:
                tid = search_id_fn(artist, title)
                if tid:
                    stats["from_search"] += 1

        resolved.append({"artist": artist, "title": title, "album": album,
                         "service_track_id": tid or None})
        stats["resolved" if tid else "unmatched"] += 1
        if on_progress is not None:
            try:
                on_progress(i + 1, total, stats)
            except Exception:  # noqa: S110 — a progress error must never fail the export
                pass

    return {"resolved": resolved, "stats": stats}


# Confidence floor for backfill, on the score_track scale (~1.5 = exact title + exact
# artist, thanks to the 1.5x artist boost). A cover/karaoke (x0.05) or a wrong-artist hit
# (no boost, caps ~1.0) can't clear this — so backfill never adds a guessed/wrong version.
BACKFILL_MIN_SCORE = 1.2


def search_service_track_id(
    artist: str,
    title: str,
    *,
    search_fn: Callable[[str], List[Any]],
    min_score: float = BACKFILL_MIN_SCORE,
) -> Optional[str]:
    """Confident live-search match for export backfill (#945): search the target service
    for (artist, title), rerank by relevance, and return the top match's id ONLY if it
    clears the confidence floor. Below the floor → None: the track is left out of the
    export rather than risk a wrong/cover/karaoke version (the whole point of backfill is
    coverage WITHOUT the wrong-track risk). ``search_fn(query) -> List[Track]`` is injected
    so this is unit-testable without a live service."""
    if not title:
        return None
    from core.metadata.relevance import build_combined_search_query, filter_and_rerank
    query = build_combined_search_query(title, artist)
    try:
        candidates = list(search_fn(query) or [])
    except Exception as exc:
        logger.debug(f"export backfill search failed for '{artist} - {title}': {exc}")
        return None
    if not candidates:
        return None
    ranked = filter_and_rerank(
        candidates, expected_title=title, expected_artist=artist, min_score=min_score,
    )
    if not ranked:
        return None
    tid = getattr(ranked[0], "id", None)
    return str(tid) if tid else None


def file_recording_mbid(artist: str, title: str) -> Optional[str]:
    """Recording MBID read from the matched track's file tag (set on import post-processing)."""
    _mbid, fpath, _track_id = _db_match(artist, title)
    if not fpath:
        return None
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(fpath)
        if audio is None or not getattr(audio, "tags", None):
            return None
        tags = audio.tags
        # ID3 UFID (MusicBrainz), Vorbis/MP4 musicbrainz_trackid, etc.
        for key in ("UFID:http://musicbrainz.org", "musicbrainz_trackid",
                    "MUSICBRAINZ_TRACKID", "----:com.apple.iTunes:MusicBrainz Track Id"):
            try:
                val = tags.get(key)
            except Exception:
                val = None
            if not val:
                continue
            if hasattr(val, "data"):       # ID3 UFID frame
                val = val.data.decode("utf-8", "ignore")
            if isinstance(val, (list, tuple)):
                val = val[0] if val else ""
            if isinstance(val, bytes):
                val = val.decode("utf-8", "ignore")
            val = str(val).strip()
            if val:
                return val
    except Exception as exc:
        logger.debug(f"export file_recording_mbid failed for {fpath}: {exc}")
    return None


def _deezer_extra_data(track: Any) -> Optional[Dict[str, Any]]:
    """Parsed ``extra_data`` for a track discovery pinned to a Deezer match, or ``None``
    if the track wasn't discovered, wasn't discovered on Deezer, or is a Wing It stub
    (``provider == 'wing_it_fallback'`` never equals ``'deezer'``, so it's excluded by
    the same provider check ``service_id_from_extra_data`` uses — no separate
    ``wing_it_`` prefix check needed here beyond that)."""
    raw = track.get("extra_data") if isinstance(track, dict) else None
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return None
    if not isinstance(data, dict) or not data.get("discovered"):
        return None
    if str(data.get("provider") or "").lower() != "deezer":
        return None
    return data


def _pick_recording_mbid(recordings: List[Dict[str, Any]], title: str) -> Optional[str]:
    """Among recordings sharing one ISRC (usually 1, occasionally a handful of
    remasters/duplicate masters), pick the one whose title is closest to ours; falls
    back to the first recording that has an id at all."""
    best_id: Optional[str] = None
    best_score = -1.0
    for rec in recordings or []:
        if not isinstance(rec, dict):
            continue
        rid = rec.get("id")
        if not rid:
            continue
        if best_id is None:
            best_id = rid  # first-with-id fallback
        if not title:
            continue
        score = sequence_ratio(title.lower(), str(rec.get("title") or "").lower())
        if score > best_score:
            best_score = score
            best_id = rid
    return best_id


_deezer_client = None
_deezer_client_lock = threading.Lock()


def _get_deezer_client():
    """Shared DeezerClient, created lazily (same pattern as ``_get_mb_service``)."""
    global _deezer_client
    if _deezer_client is None:
        with _deezer_client_lock:
            if _deezer_client is None:
                from core.deezer_client import DeezerClient
                _deezer_client = DeezerClient()
    return _deezer_client


def isrc_recording_mbid(
    track: Any,
    *,
    deezer_track_fn: Optional[Callable[[Any], Optional[Dict[str, Any]]]] = None,
    isrc_lookup_fn: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
) -> Optional[str]:
    """The ISRC rung: an exact, script-independent recording MBID for a track discovery
    already pinned to a Deezer id (#903 review — the export ignored discovery's own
    matched id entirely).

    An ISRC identifies one specific recording regardless of what script/language its
    title is stored in, so this catches the cases a live text search misses — dual
    '原題 - Romanization' titles, romanised Japanese artist names, etc. Deezer-only,
    same guard as ``service_id_from_extra_data``/``resolve_service_track_ids``: a
    non-Deezer provider (including the ``wing_it_fallback`` stub) is skipped rather
    than risk calling Deezer with an id that isn't one of theirs.

    Uses ``matched_data['isrc']`` directly when discovery already stored it; otherwise
    fetches it via ``deezer_track_fn`` (defaults to the shared ``DeezerClient``). Every
    step is wrapped so a bad/missing field, a Deezer error, or a MusicBrainz miss all
    fall through to ``None`` — the waterfall just tries the next (more expensive) rung.
    """
    try:
        data = _deezer_extra_data(track)
        if not data:
            return None
        matched = data.get("matched_data")
        if not isinstance(matched, dict):
            return None
        deezer_id = matched.get("id")
        if not deezer_id or str(deezer_id).startswith("wing_it_"):
            return None

        isrc = matched.get("isrc")
        if not isrc:
            fetch = deezer_track_fn or (lambda tid: _get_deezer_client().get_track_raw(tid))
            payload = fetch(deezer_id)
            isrc = payload.get("isrc") if isinstance(payload, dict) else None
        if not isrc or not isinstance(isrc, str):
            return None

        lookup = isrc_lookup_fn or (lambda code: _get_mb_service().mb_client.lookup_recordings_by_isrc(code))
        recordings = lookup(isrc) or []
        if not recordings:
            return None

        title = _track_field(track, "title", "track_name", "name")
        return _pick_recording_mbid(recordings, title)
    except Exception as exc:
        logger.debug(f"export isrc_recording_mbid failed: {exc}")
        return None


_mb_service = None
_mb_service_lock = threading.Lock()


def _get_mb_service():
    """Shared MusicBrainzService (client + cache + DB), created lazily so importing this
    module never triggers a DB/network connection on paths that don't export."""
    global _mb_service
    if _mb_service is None:
        with _mb_service_lock:
            if _mb_service is None:
                from core.musicbrainz_service import MusicBrainzService
                from database.music_database import get_database
                _mb_service = MusicBrainzService(get_database())
    return _mb_service


def musicbrainz_recording_mbid(artist: str, title: str) -> Optional[str]:
    """Live MusicBrainz ``match_recording`` — the rate-limited tail."""
    if not title:
        return None
    try:
        svc = _get_mb_service()
        if not svc:
            return None
        result = svc.match_recording(title, artist)
        if result and result.get("mbid"):
            return result["mbid"]
    except Exception as exc:
        logger.debug(f"export musicbrainz_recording_mbid failed for '{artist} - {title}': {exc}")
    return None


def mbid_flagged_by_repair_finding(track_id: Optional[str], file_path: Optional[str]) -> bool:
    """Default ``mbid_flagged_fn`` for ``build_resolve_fn``: True when the
    ``mbid_mismatch_detector`` repair job (``core/repair_jobs/mbid_mismatch_detector.py``)
    already has a PENDING ``mbid_mismatch`` finding against this track — by its DB row id,
    or by its file path. That job already proved (via a live MusicBrainz lookup + title
    comparison) that the file's/DB's embedded MBID points at the wrong recording, so the DB
    and file rungs here must not trust it either.

    Takes the already-resolved ``track_id``/``file_path`` rather than an (artist, title)
    pair and re-querying the library itself — ``build_resolve_fn`` resolves that once per
    (artist, title) via ``track_lookup_fn`` and passes it in here.

    Fail-safe: any DB error is treated as "not flagged" — this is a defensive extra check,
    never the reason an export breaks."""
    if track_id is None and not file_path:
        return False
    try:
        from database.music_database import get_database
        db = get_database()
        conn = db._get_connection()
        try:
            cur = conn.cursor()
            # the detector files the track as 'lib2:<id>'; the export knows the
            # bare id, so the id half never matched and a flagged second copy
            # of the track slipped through (review 5 R5-D-2)
            bare = str(track_id) if track_id is not None else None
            prefixed = f"lib2:{bare}" if bare is not None and not bare.startswith("lib2:") else bare
            if file_path:
                cur.execute(
                    "SELECT 1 FROM repair_findings WHERE finding_type = 'mbid_mismatch' "
                    "AND status = 'pending' AND "
                    "((entity_type = 'track' AND entity_id IN (?, ?)) OR file_path = ?) LIMIT 1",
                    (bare, prefixed, file_path),
                )
            else:
                cur.execute(
                    "SELECT 1 FROM repair_findings WHERE finding_type = 'mbid_mismatch' "
                    "AND status = 'pending' AND entity_type = 'track' AND entity_id IN (?, ?) LIMIT 1",
                    (bare, prefixed),
                )
            return cur.fetchone() is not None
        finally:
            try:
                conn.close()
            except Exception:  # noqa: S110
                pass
    except Exception as exc:
        logger.debug(f"export mbid_flagged lookup failed for track {track_id}: {exc}")
        return False


def _default_track_lookup(artist: str, title: str) -> Tuple[Optional[str], Optional[str]]:
    """Default ``track_lookup_fn`` for ``build_resolve_fn``: the (track_id, file_path) of
    the library track (artist, title) text-matches, via the same ``_db_match`` the DB/file
    rungs already use."""
    _mbid, file_path, track_id = _db_match(artist, title)
    return (track_id, file_path)


def build_resolve_fn(
    *,
    db_fn: Callable[[str, str], Optional[str]] = db_recording_mbid,
    file_fn: Callable[[str, str], Optional[str]] = file_recording_mbid,
    isrc_fn: Callable[[Any], Optional[str]] = isrc_recording_mbid,
    mb_fn: Callable[[str, str], Optional[str]] = musicbrainz_recording_mbid,
    cache_lookup: Optional[Callable[[str], Optional[str]]] = None,
    cache_record: Optional[Callable[[str, str], bool]] = None,
    mbid_flagged_fn: Optional[Callable[[Optional[str], Optional[str]], bool]] = None,
    track_lookup_fn: Optional[Callable[[str, str], Tuple[Optional[str], Optional[str]]]] = None,
) -> Callable[..., Tuple[Optional[str], Optional[str]]]:
    """Assemble the export ``resolve_fn(artist, title, track=None) -> (mbid, source_label)``.

    Runs cache -> DB -> file -> ISRC -> MusicBrainz, and writes a fresh (non-cache) hit
    back to the persistent cache. All sources are injectable so the wiring is
    unit-testable; defaults use the real cache module. The cache rung (rung 1,
    ``recording_mbid_cache``) is deliberately NOT gated below — see the note at the bottom
    of this docstring.

    ``track`` is the full mirrored-playlist row ``resolve_playlist_tracks`` passes, so the
    ISRC rung can read its ``extra_data`` (discovery's own matched id). It is optional so
    the 2-arg call (``resolve_fn(artist, title)``) still works; without a ``track`` the
    ISRC rung has nothing to key off and is skipped, same as any other miss.

    Before a DB or file MBID is accepted, one extra gate runs (a mis-tagged file poisons
    both the DB column and the file tag it was copied from at import, and the export
    waterfall used to trust either blindly): ``mbid_flagged_fn(track_id, file_path) ->
    bool`` — True when the repair job already flagged this track as wrong (a pending
    ``mbid_mismatch`` finding). Defaults to ``mbid_flagged_by_repair_finding`` (a DB read,
    no network). ``track_id``/``file_path`` come from ``track_lookup_fn(artist, title)``
    (default ``_default_track_lookup``), resolved once per (artist, title) and memoized —
    not re-queried per rung.

    A flagged MBID turns the rung into a miss, so the waterfall falls through (to file,
    then ISRC, then live MusicBrainz search) exactly as if that rung had returned nothing.
    The gate and the track lookup are memoized per ``resolve_fn`` (i.e. per export run).

    NOTE — the cache rung (``recording_mbid_cache``, populated by a fresh non-cache hit
    below) is NOT gated: it's a plain (artist,title)->mbid store with no track_id/file_path
    to flag-check. A row written by an EARLIER export, before this fix shipped, could still
    be poisoned — a one-off cache purge is a follow-up, not done here.
    """
    if cache_lookup is None or cache_record is None:
        from core.exports import recording_mbid_cache as _cache
        cache_lookup = cache_lookup or _cache.lookup
        cache_record = cache_record or _cache.record
    mbid_flagged_fn = mbid_flagged_fn or mbid_flagged_by_repair_finding
    track_lookup_fn = track_lookup_fn or _default_track_lookup

    _track_memo: Dict[Tuple[str, str], Tuple[Optional[str], Optional[str]]] = {}
    _flagged_memo: Dict[Tuple[str, str], bool] = {}

    def _track_ids(artist: str, title: str) -> Tuple[Optional[str], Optional[str]]:
        key = (artist, title)
        if key not in _track_memo:
            try:
                _track_memo[key] = track_lookup_fn(artist, title)
            except Exception as exc:
                logger.debug(f"export track_lookup_fn raised for '{artist} - {title}': {exc}")
                _track_memo[key] = (None, None)
        return _track_memo[key]

    def _flagged(artist: str, title: str) -> bool:
        key = (artist, title)
        if key not in _flagged_memo:
            track_id, file_path = _track_ids(artist, title)
            try:
                _flagged_memo[key] = bool(mbid_flagged_fn(track_id, file_path))
            except Exception as exc:  # a flagged-check error must never block the rung
                logger.debug(f"export mbid_flagged_fn raised for '{artist} - {title}': {exc}")
                _flagged_memo[key] = False
        return _flagged_memo[key]

    def _gated(fn: Callable[[str, str], Optional[str]]) -> Callable[[str, str], Optional[str]]:
        """Wrap a DB/file rung so a repair-flagged MBID is a miss."""
        def gated(a: str, t: str) -> Optional[str]:
            mbid = fn(a, t)
            if not mbid or _flagged(a, t):
                return None
            return mbid
        return gated

    db_fn_gated = _gated(db_fn)
    file_fn_gated = _gated(file_fn)

    def resolve_fn(artist: str, title: str, track: Optional[Dict[str, Any]] = None) -> Tuple[Optional[str], Optional[str]]:
        sources = [
            (SRC_CACHE, lambda a, t: cache_lookup(normalize_key(a, t))),
            (SRC_DB, db_fn_gated),
            (SRC_FILE, file_fn_gated),
            # ISRC needs the full track row (extra_data), not just artist/title — closes
            # over `track` from the outer call instead of using the (a, t) it's handed,
            # so the `Source = Callable[[str, str], Optional[str]]` contract still holds.
            (SRC_ISRC, lambda a, t: isrc_fn(track) if track is not None else None),
            (SRC_MUSICBRAINZ, mb_fn),
        ]
        mbid, label = resolve_recording_mbid(artist, title, sources)
        if mbid and label and label != SRC_CACHE:
            try:
                cache_record(normalize_key(artist, title), mbid)
            except Exception:  # noqa: S110 — cache write is best-effort
                pass
        return (mbid, label)

    return resolve_fn


__all__ = [
    "build_resolve_fn",
    "db_recording_mbid",
    "file_recording_mbid",
    "isrc_recording_mbid",
    "musicbrainz_recording_mbid",
    "mbid_flagged_by_repair_finding",
]
