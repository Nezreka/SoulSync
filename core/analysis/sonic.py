"""sonically similar songs and sonic adventures, from the fingerprints the
music analysis job leaves (core/analysis/worker.py).

the fingerprints live in an in-memory index, not read per request:
- every measure is scaled across the whole library first (z-scores), so a
  loud one can't drown the rest
- then projected to a few dozen dimensions (the library's own principal
  directions, or a learned projection when one is kept), so 357k songs fit
  in about 70 MB and a lookup is one matrix product
- rebuilt in the background a few minutes after new songs are analysed

a result list is diverse: at most a few songs per artist and never another
copy of the same song. key (camelot) and tempo compatibility nudge the
score, so suggestions flow into each other.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

from core.analysis.music_analysis import ensure_tables

DIMS = 48
REBUILD_AFTER_S = 300.0
PER_ARTIST = 3


def _parse_camelot(code: Optional[str]) -> Optional[Tuple[int, str]]:
    if not code or len(code) < 2:
        return None
    mode = code[-1].upper()
    if mode not in ("A", "B"):
        return None
    try:
        num = int(code[:-1])
        if 1 <= num <= 12:
            return num, mode
    except ValueError:
        pass
    return None


def camelot_compatible(a: Optional[str], b: Optional[str]) -> float:
    """1.0 for the same, relative or adjacent key, 0.5 two steps away, else 0"""
    pa, pb = _parse_camelot(a), _parse_camelot(b)
    if not pa or not pb:
        return 0.0
    na, ma = pa
    nb, mb = pb
    if na == nb:
        return 1.0
    dist = min((na - nb) % 12, (nb - na) % 12)
    if ma == mb and dist == 1:
        return 1.0
    if ma == mb and dist == 2:
        return 0.5
    return 0.0


class Index:
    def __init__(self, ids: np.ndarray, vecs: np.ndarray, bpm: np.ndarray, camelot: List[Optional[str]],
                 artist: np.ndarray, title: List[str]):
        self.ids = ids
        self.vecs = vecs          # (n, k) float32, unit length
        self.bpm = bpm            # (n,) float32, nan when unknown
        self.camelot = camelot
        self.artist = artist      # (n,) int64, -1 unknown
        self.title = title        # casefolded, for spotting another copy
        self.row = {int(t): i for i, t in enumerate(ids)}
        self.built = time.time()
        # how a raw fingerprint becomes a row (kept so one song analysed on
        # demand joins at once, without rebuilding the whole index)
        self.mu: Optional[np.ndarray] = None
        self.sd: Optional[np.ndarray] = None
        self.P: Optional[np.ndarray] = None

    def project_one(self, features: Any) -> Optional[np.ndarray]:
        """a raw fingerprint as a row of this index, or None when it can't be"""
        if self.mu is None or self.sd is None or self.P is None:
            return None
        x = np.asarray(features, dtype=np.float32)
        if x.shape != self.mu.shape:
            return None
        v = ((x - self.mu) / self.sd) @ self.P
        n = float(np.linalg.norm(v))
        return (v / (n + 1e-9)).astype(np.float32)

    def __len__(self) -> int:
        return int(self.ids.size)


def project(Z: np.ndarray, dims: int = DIMS) -> np.ndarray:
    """the library's own principal directions (from at most 20k songs)"""
    if Z.shape[0] < 3:
        return np.eye(Z.shape[1], dtype=np.float32)
    rng = np.random.default_rng(0)
    pick = Z if Z.shape[0] <= 20000 else Z[rng.choice(Z.shape[0], 20000, replace=False)]
    _, _, vt = np.linalg.svd(pick - pick.mean(0), full_matrices=False)
    return vt[: min(dims, vt.shape[0])].T.astype(np.float32)


def build(db: Any, *, projection: Optional[np.ndarray] = None) -> Index:
    from core.analysis.features import FEATURE_VERSION
    ensure_tables(db)
    with db._get_connection() as conn:
        rows = conn.execute(
            """SELECT e.track_id, e.vector_blob, e.bpm, e.camelot, al.primary_artist_id, t.title
                 FROM sonic_embeddings e
                 LEFT JOIN lib2_tracks t ON t.id = e.track_id
                 LEFT JOIN lib2_albums al ON al.id = t.album_id
                WHERE e.feature_version >= ? AND e.vector_blob IS NOT NULL""",
            (FEATURE_VERSION,)).fetchall()
    if not rows:
        return Index(np.zeros(0, np.int64), np.zeros((0, 1), np.float32), np.zeros(0, np.float32),
                     [], np.zeros(0, np.int64), [])
    X = np.vstack([np.frombuffer(r[1], dtype="<f4") for r in rows]).astype(np.float32)
    mu, sd = X.mean(0), X.std(0) + 1e-6
    Z = (X - mu) / sd
    del X
    P = projection if projection is not None and projection.shape[0] == Z.shape[1] else project(Z)
    V = (Z @ P).astype(np.float32)
    del Z
    V /= np.linalg.norm(V, axis=1, keepdims=True) + 1e-9
    idx = Index(np.array([r[0] for r in rows], np.int64), V,
                np.array([r[2] if r[2] else np.nan for r in rows], np.float32),
                [r[3] for r in rows],
                np.array([r[4] if r[4] is not None else -1 for r in rows], np.int64),
                [str(r[5] or "").casefold().strip() for r in rows])
    idx.mu, idx.sd, idx.P = mu.astype(np.float32), sd.astype(np.float32), P.astype(np.float32)
    return idx


def add_to_index(db: Any, track_id: int, features: Any, *, bpm: Any = None, camelot: Optional[str] = None) -> bool:
    """one song analysed just now joins the live index at once (a sonic
    adventure or a radio started from it can't wait for the rebuild). the
    library's scaling and projection stay as they were; the next rebuild
    folds it in properly. False when there's no index to join yet (the
    first lookup builds one with it in)"""
    with _lock:
        idx = _index if _index_db is db else None
    if idx is None:
        return False
    v = idx.project_one(features)
    if v is None:
        return False
    artist, title = -1, ""
    try:
        with db._get_connection() as conn:
            r = conn.execute("SELECT al.primary_artist_id, t.title FROM lib2_tracks t "
                             "LEFT JOIN lib2_albums al ON al.id = t.album_id WHERE t.id = ?",
                             (int(track_id),)).fetchone()
        if r:
            artist = int(r[0]) if r[0] is not None else -1
            title = str(r[1] or "").casefold().strip()
    except Exception:  # noqa: BLE001 - who it's by only keeps paths varied
        artist, title = -1, ""
    with _lock:
        if _index is not idx or int(track_id) in idx.row:
            return int(track_id) in (_index.row if _index is not None else {})
        idx.ids = np.append(idx.ids, np.int64(track_id))
        idx.vecs = np.vstack([idx.vecs, v[None, :]])
        idx.bpm = np.append(idx.bpm, np.float32(bpm) if bpm else np.float32(np.nan))
        idx.camelot.append(camelot)
        idx.artist = np.append(idx.artist, np.int64(artist))
        idx.title.append(title)
        idx.row[int(track_id)] = len(idx.ids) - 1
    return True


def in_index(db: Any, track_id: int) -> bool:
    """is this song in the sonic index yet (builds it on first use)"""
    try:
        return int(track_id) in get_index(db).row
    except Exception:  # noqa: BLE001
        return False


# ── the shared index ────────────────────────────────────────────────────────

_index: Optional[Index] = None
_index_db: Any = None
_stale_since: Optional[float] = None
_lock = threading.Lock()
_building = threading.Lock()


def mark_stale() -> None:
    """new fingerprints: rebuild a little later (many arrive in a row)"""
    global _stale_since
    with _lock:
        if _stale_since is None:
            _stale_since = time.time()


def reset() -> None:
    """forget the index (tests, a wiped analysis)"""
    global _index, _index_db, _stale_since
    with _lock:
        _index, _index_db, _stale_since = None, None, None


def get_index(db: Any) -> Index:
    global _index, _index_db, _stale_since
    with _lock:
        idx, same = _index, _index_db is db
        due = _stale_since is not None and time.time() - _stale_since >= REBUILD_AFTER_S
    if idx is not None and same and not due:
        return idx
    if idx is not None and same and due:
        # rebuild in the background; answer from the one we have
        if _building.acquire(blocking=False):
            def rebuild():
                global _index, _stale_since
                try:
                    fresh = build(db)
                    with _lock:
                        _index, _stale_since = fresh, None
                finally:
                    _building.release()
            threading.Thread(target=rebuild, name="sonic-index", daemon=True).start()
        return idx
    with _building:
        fresh = build(db)
    with _lock:
        _index, _index_db, _stale_since = fresh, db, None
    return fresh


def _scores(idx: Index, i: int) -> np.ndarray:
    sim = idx.vecs @ idx.vecs[i]
    # tempo within 12 bpm (or double/half) and a compatible key nudge it
    b = idx.bpm[i]
    if np.isfinite(b) and b > 0:
        with np.errstate(invalid="ignore"):
            gap = np.minimum.reduce([np.abs(idx.bpm - b), np.abs(idx.bpm * 2 - b), np.abs(idx.bpm / 2 - b)])
        tempo = np.where(np.isfinite(gap), np.clip(1 - gap / 12.0, 0, 1), 0).astype(np.float32)
    else:
        tempo = np.zeros_like(sim)
    cam = idx.camelot[i]
    harm = (np.array([camelot_compatible(cam, c) for c in idx.camelot], np.float32)
            if cam else np.zeros_like(sim))
    return 0.84 * sim + 0.10 * harm + 0.06 * tempo


def similar_tracks(db: Any, track_id: int, *, limit: int = 20, per_artist: int = PER_ARTIST,
                   other_artists_only: bool = False,
                   allowed_ids: Optional[Set[int]] = None) -> List[Dict[str, Any]]:
    """the songs that sound most like this one, a few per artist at most"""
    if allowed_ids is not None and int(track_id) not in allowed_ids:
        return []
    idx = get_index(db)
    i = idx.row.get(int(track_id))
    if i is None:
        return []
    sc = _scores(idx, i)
    limit = max(1, min(100, int(limit or 20)))
    out: List[Dict[str, Any]] = []
    per: Dict[int, int] = {}
    seen = {(int(idx.artist[i]), idx.title[i])}
    for j in np.argsort(-sc):
        if j == i:
            continue
        tid = int(idx.ids[j])
        if allowed_ids is not None and tid not in allowed_ids:
            continue
        a = int(idx.artist[j])
        if other_artists_only and a == int(idx.artist[i]) and a != -1:
            continue
        if idx.title[j] and (a, idx.title[j]) in seen:
            continue  # another copy of a song already listed
        if a != -1 and per.get(a, 0) >= per_artist:
            continue
        per[a] = per.get(a, 0) + 1
        seen.add((a, idx.title[j]))
        out.append({"track_id": tid, "score": round(float(sc[j]), 4),
                    "bpm": _f(idx.bpm[j]), "camelot": idx.camelot[j]})
        if len(out) >= limit:
            break
    return out


def sonic_adventure(db: Any, start_track_id: int, end_track_id: int, *, steps: int = 8,
                    allowed_ids: Optional[Set[int]] = None) -> List[Dict[str, Any]]:
    """a smooth path from one song to another: each step the song nearest
    the point that far along, never the same artist twice in a row"""
    if allowed_ids is not None and (int(start_track_id) not in allowed_ids or int(end_track_id) not in allowed_ids):
        return []
    idx = get_index(db)
    a, b = idx.row.get(int(start_track_id)), idx.row.get(int(end_track_id))
    if a is None or b is None:
        return []
    total = max(2, min(30, int(steps or 8)))
    used = {a, b}
    path = [{"track_id": int(idx.ids[a]), "step": 0, "bpm": _f(idx.bpm[a]), "camelot": idx.camelot[a]}]
    prev_artist = int(idx.artist[a])
    for s in range(1, total - 1):
        t = s / float(total - 1)
        target = (1 - t) * idx.vecs[a] + t * idx.vecs[b]
        target = target / (np.linalg.norm(target) + 1e-9)
        sims = idx.vecs @ target
        for j in np.argsort(-sims):
            j = int(j)
            tid = int(idx.ids[j])
            if allowed_ids is not None and tid not in allowed_ids:
                continue
            if j in used or (int(idx.artist[j]) == prev_artist and prev_artist != -1):
                continue
            used.add(j)
            prev_artist = int(idx.artist[j])
            path.append({"track_id": tid, "step": s, "score": round(float(sims[j]), 4),
                         "bpm": _f(idx.bpm[j]), "camelot": idx.camelot[j]})
            break
    path.append({"track_id": int(idx.ids[b]), "step": len(path), "bpm": _f(idx.bpm[b]),
                 "camelot": idx.camelot[b]})
    return path


def _f(v: Any) -> Optional[float]:
    return float(v) if v is not None and np.isfinite(v) else None
