"""Play the best copy of a recording you already own (#2679).

The same studio recording often sits on two releases: a 128 kbps MP3 on a
compilation and a FLAC from the album. Both stay where they are; with this
on, playback (and a playlist sent to the media server) uses the better one.

Safety comes first: two tracks count as one recording only when every one
of these holds, and anything that fails one is left alone, so it may miss
an upgrade but never plays the wrong song:

- they share a MusicBrainz recording id, or an ISRC that no MusicBrainz id
  in its group contradicts (providers reuse ISRCs: on one real library a
  third of the ISRC groups spanning albums had lengths >5 s apart);
- the same primary artist and the same title once version words are put
  aside, and the same version words (live, remix, edit, remaster, mono,
  clean...: the strict list, so a remaster is never swapped for the
  original or a clean cut for the explicit one);
- the same explicit flag;
- both lengths known, within two seconds of every other member.

The groups live in their own table (``lib2_recording_twins``), not in
``canonical_track_id``: album completeness counts read that column, and
this must change nothing but which file plays.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.best_copy")

SETTINGS_KEY = "best_copy"
BUILT_KEY = "best_copy_built_at"
LENGTH_SLACK_MS = 2000
STALE_SECONDS = 6 * 3600

_cache: Dict[str, Any] = {"at": 0.0, "conf": None}
_building = threading.Lock()


# ── settings ────────────────────────────────────────────────────────────────

def normalize(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    return {"enabled": raw.get("enabled") is True}


def load(db) -> Dict[str, Any]:
    try:
        return normalize(json.loads(db.get_metadata(SETTINGS_KEY) or "{}"))
    except (TypeError, ValueError):
        return normalize({})


def save(db, changes: Dict[str, Any]) -> Dict[str, Any]:
    conf = load(db)
    if "enabled" in changes:
        conf["enabled"] = changes.get("enabled") is True
    conf = normalize(conf)
    db.set_metadata(SETTINGS_KEY, json.dumps(conf))
    _cache["at"] = 0.0
    if conf["enabled"]:
        rebuild_soon(db, force=True)
    return conf


def enabled(db) -> bool:
    now = time.monotonic()
    if _cache["conf"] is None or now - _cache["at"] > 30:
        _cache["conf"], _cache["at"] = load(db), now
    return bool(_cache["conf"]["enabled"])


# ── the groups ──────────────────────────────────────────────────────────────

def ensure_table(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS lib2_recording_twins ("
        " track_id INTEGER PRIMARY KEY, group_key TEXT NOT NULL)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_recording_twins_group"
        " ON lib2_recording_twins(group_key)")


_NON_WORD = re.compile(r"[^\w]+")


def _base_title(title: str) -> str:
    from core.library2.version_words import DEDUP_3_6_1, without_version_qualifier
    plain = without_version_qualifier(title or "", DEDUP_3_6_1)
    return _NON_WORD.sub(" ", plain.casefold()).strip()


def _versions(title: str) -> frozenset:
    from core.library2.version_words import DEDUP_3_6_1, version_words
    return version_words(title or "", DEDUP_3_6_1)


def _same_recording(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    if not a["artist"] or a["artist"] != b["artist"]:
        return False
    if a["explicit"] != b["explicit"]:
        return False
    if not a["duration"] or not b["duration"] or abs(a["duration"] - b["duration"]) > LENGTH_SLACK_MS:
        return False
    if not a["base"] or a["base"] != b["base"]:
        return False
    return a["versions"] == b["versions"]


def _candidate_rows(conn) -> List[Dict[str, Any]]:
    rows = conn.execute("""
        SELECT t.id, t.album_id, t.title, t.duration, t.explicit,
               NULLIF(LOWER(TRIM(t.musicbrainz_id)), ''),
               NULLIF(UPPER(TRIM(t.isrc)), ''),
               COALESCE((SELECT MIN(ta.artist_id) FROM lib2_track_artists ta
                          WHERE ta.track_id = t.id AND ta.role = 'primary'),
                        (SELECT al.primary_artist_id FROM lib2_albums al WHERE al.id = t.album_id))
          FROM lib2_tracks t
         WHERE (NULLIF(TRIM(t.musicbrainz_id), '') IS NOT NULL OR NULLIF(TRIM(t.isrc), '') IS NOT NULL)
           AND EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id = t.id
                        AND f.file_state = 'active' AND TRIM(COALESCE(f.path, '')) <> '')
    """).fetchall()
    return [{"id": int(r[0]), "album": r[1], "title": r[2] or "", "duration": int(r[3] or 0),
             "explicit": None if r[4] is None else int(r[4]), "mb": r[5], "isrc": r[6],
             "artist": r[7]} for r in rows]


def find_groups(rows: Iterable[Dict[str, Any]]) -> List[List[int]]:
    """the recordings that sit on two or more releases, as lists of track ids"""
    rows = list(rows)
    parent = {r["id"]: r["id"] for r in rows}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(ids):
        ids = list(ids)
        for other in ids[1:]:
            ra, rb = find(ids[0]), find(other)
            if ra != rb:
                parent[rb] = ra

    by_mb: Dict[str, List[int]] = {}
    by_isrc: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        if r["mb"]:
            by_mb.setdefault(r["mb"], []).append(r["id"])
        if r["isrc"]:
            by_isrc.setdefault(r["isrc"], []).append(r)
    for ids in by_mb.values():
        union(ids)
    for members in by_isrc.values():
        # an isrc whose tracks name two musicbrainz recordings is a reused code
        if len({m["mb"] for m in members if m["mb"]}) <= 1:
            union(m["id"] for m in members)

    components: Dict[int, List[Dict[str, Any]]] = {}
    for r in rows:
        components.setdefault(find(r["id"]), []).append(r)

    groups: List[List[int]] = []
    for members in components.values():
        if len(members) < 2:
            continue
        for r in members:
            r.setdefault("base", _base_title(r["title"]))
            r.setdefault("versions", _versions(r["title"]))
        clusters: List[List[Dict[str, Any]]] = []
        for r in sorted(members, key=lambda m: m["id"]):
            for cluster in clusters:
                # every member, not one anchor: lengths never drift apart
                if all(_same_recording(r, c) for c in cluster):
                    cluster.append(r)
                    break
            else:
                clusters.append([r])
        for cluster in clusters:
            if len({c["album"] for c in cluster}) >= 2:
                groups.append(sorted(c["id"] for c in cluster))
    return groups


def rebuild(db) -> Dict[str, int]:
    if not _building.acquire(blocking=False):
        return {"groups": -1, "tracks": -1}
    try:
        with db._get_connection() as conn:
            ensure_table(conn)
            groups = find_groups(_candidate_rows(conn))
            conn.execute("DELETE FROM lib2_recording_twins")
            conn.executemany(
                "INSERT INTO lib2_recording_twins(track_id, group_key) VALUES(?, ?)",
                [(tid, f"g{group[0]}") for group in groups for tid in group])
            conn.commit()
        db.set_metadata(BUILT_KEY, str(int(time.time())))
        tracks = sum(len(g) for g in groups)
        logger.info("best copy: %d recordings on more than one release (%d tracks)", len(groups), tracks)
        return {"groups": len(groups), "tracks": tracks}
    finally:
        _building.release()


def rebuild_soon(db, *, force: bool = False) -> None:
    """rebuild in the background when the groups are older than six hours"""
    try:
        built = int(db.get_metadata(BUILT_KEY) or 0)
    except (TypeError, ValueError):
        built = 0
    if not force and time.time() - built < STALE_SECONDS:
        return
    if _building.locked():
        return
    threading.Thread(target=lambda: _safe_rebuild(db), name="best-copy-rebuild", daemon=True).start()


def _safe_rebuild(db) -> None:
    try:
        rebuild(db)
    except Exception:  # noqa: BLE001 - a background job says why it failed
        logger.exception("best copy: rebuilding the recording groups failed")


# ── the pick ────────────────────────────────────────────────────────────────

_LOSSLESS = frozenset({"flac", "alac", "wav", "aiff", "aif", "ape", "wv", "dsf", "dff", "pcm"})


def _rank(conn, track_id: int) -> Tuple[Optional[tuple], bool]:
    """(the best active file's quality, whether a file is a person's pick)"""
    rows = conn.execute("""
        SELECT LOWER(COALESCE(format, '')), quality_tier, bit_depth, sample_rate, bitrate, primary_manual
          FROM lib2_track_files
         WHERE track_id = ? AND file_state = 'active' AND TRIM(COALESCE(path, '')) <> ''
           AND COALESCE(import_status, 'imported') = 'imported'
    """, (int(track_id),)).fetchall()
    best, manual = None, False
    for fmt, tier, depth, rate, bitrate, picked in rows:
        manual = manual or bool(picked)
        lossless = tier == "lossless" or fmt.lstrip(".") in _LOSSLESS
        kbps = int(bitrate or 0)
        kbps = kbps // 1000 if kbps > 10_000 else kbps
        rank = (1 if lossless else 0, int(depth or 0), int(rate or 0), kbps)
        if best is None or rank > best:
            best = rank
    return best, manual


def better_twin(conn, db, track_id: int, may_play: Callable[[int], bool]) -> Optional[int]:
    """the track to play instead of ``track_id``: a twin the profile may play
    whose best file is strictly better, or None. a track whose file a person
    picked by hand keeps it"""
    if not enabled(db):
        return None
    rebuild_soon(db)
    try:
        row = conn.execute("SELECT group_key FROM lib2_recording_twins WHERE track_id = ?",
                           (int(track_id),)).fetchone()
    except Exception:  # noqa: BLE001 - no table yet: nothing to pick from
        return None
    if not row:
        return None
    mine, manual = _rank(conn, track_id)
    if manual:
        return None
    best_id, best = None, mine
    for (other,) in conn.execute(
            "SELECT track_id FROM lib2_recording_twins WHERE group_key = ? AND track_id <> ?",
            (row[0], int(track_id))).fetchall():
        rank, _ = _rank(conn, other)
        if rank is None or (best is not None and rank <= best):
            continue
        if not may_play(int(other)):
            continue
        best_id, best = int(other), rank
    return best_id


def twin_server_id(db, server_source: str, server_id: Any) -> Optional[str]:
    """for a playlist sent to a media server: the server's id of a better copy
    of the recording ``server_id`` names, when that copy is already in the
    same server library, else None (the playlist keeps what works)"""
    if not server_source or server_id in (None, "") or not enabled(db):
        return None
    source = str(server_source).strip().lower()
    with db._get_connection() as conn:
        try:
            rows = conn.execute(
                "SELECT entity_id, server_library_id FROM lib2_media_server_mappings"
                " WHERE entity_type = 'track' AND server_source = ? AND server_id = ?",
                (source, str(server_id))).fetchall()
        except Exception:  # noqa: BLE001 - no mappings table: nothing to swap
            return None
        if len({int(r[0]) for r in rows}) != 1:
            return None
        track_id, library = int(rows[0][0]), str(rows[0][1] or "")

        def mapped(other: int) -> Optional[str]:
            row = conn.execute(
                "SELECT server_id FROM lib2_media_server_mappings WHERE entity_type = 'track'"
                " AND entity_id = ? AND server_source = ? AND server_library_id = ?",
                (int(other), source, library)).fetchone()
            return str(row[0]) if row and row[0] else None

        twin = better_twin(conn, db, track_id, lambda other: mapped(other) is not None)
        return mapped(twin) if twin is not None else None


__all__ = ["better_twin", "twin_server_id", "enabled", "find_groups", "load", "rebuild", "rebuild_soon", "save"]
