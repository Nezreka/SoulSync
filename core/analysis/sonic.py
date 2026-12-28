"""sonically similar songs and sonic adventures, from the fingerprints the
music analysis job leaves (core/analysis/worker.py).

the fingerprints live in an in-memory index, not read per request:
- every measure is scaled across the whole library first (z-scores), so a
  loud one can't drown the rest
- then projected to a few dozen dimensions, so 357k songs fit in about 70 MB
  and a lookup is one matrix product. the directions are learned from the
  library's own records (``learn``): the ones that tell two records apart
  count, the ones that change from song to song on the same record don't. on
  55k real songs, artists it never saw, the ten nearest songs held the same
  artist 63% more often than plain principal directions, and songs by
  different artists agreed on genre more. a library too small to learn from
  uses its principal directions
- rebuilt in the background a few minutes after new songs are analysed

a result list is diverse: at most a few songs per artist and never another
copy of the same song. key (camelot) and tempo compatibility nudge the
score, so suggestions flow into each other.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple

import numpy as np

from core.analysis.features import FEEL
from core.analysis.music_analysis import ensure_tables

DIMS = 48
CLIP = 4.0                # one wild measure can't own a song's fingerprint
REBUILD_AFTER_S = 300.0
PER_ARTIST = 3
LEARN_MIN_RECORDS = 60    # fewer records than this can't teach the projection
LEARN_MAX_SONGS = 60000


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


def song_title(title: Any) -> str:
    """the song a title names, whatever the version: a live cut or a remix of
    a song is that song again, not the next one"""
    from core.personalized.daily_mixes import song_key
    return song_key("", title)[1:]


class Index:
    def __init__(self, ids: np.ndarray, vecs: np.ndarray, bpm: np.ndarray, camelot: List[Optional[str]],
                 artist: np.ndarray, title: List[str], feel: Optional[np.ndarray] = None):
        self.ids = ids
        self.vecs = vecs          # (n, k) float32, unit length
        self.bpm = bpm            # (n,) float32, nan when unknown
        self.camelot = camelot
        self.artist = artist      # (n,) int64, -1 unknown
        self.title = title        # song_title(), for spotting another copy
        # how each song feels, against the library (features.FEEL's columns, z-scores)
        self.feel = feel if feel is not None else np.zeros((len(ids), len(FEEL)), np.float32)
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
        v = np.clip((x - self.mu) / self.sd, -CLIP, CLIP) @ self.P
        n = float(np.linalg.norm(v))
        return (v / (n + 1e-9)).astype(np.float32)

    def feel_one(self, features: Any) -> np.ndarray:
        """a raw fingerprint's feel columns, scaled like the rest"""
        x = np.asarray(features, dtype=np.float32)
        if self.mu is None or self.sd is None or x.shape != self.mu.shape or x.size <= max(FEEL.values()):
            return np.zeros(len(FEEL), np.float32)
        cols = list(FEEL.values())
        return np.clip((x[cols] - self.mu[cols]) / self.sd[cols], -CLIP, CLIP).astype(np.float32)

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


def learn(Z: np.ndarray, record: np.ndarray, dims: int = DIMS) -> Optional[np.ndarray]:
    """the directions that tell records apart (linear discriminants over the
    library's own albums), strongest first and weighted by how well they do.
    None when there aren't enough records with three songs or more"""
    known = np.flatnonzero(record >= 0)
    if known.size > LEARN_MAX_SONGS:
        # whole records, not loose songs: a record needs its songs together
        rng = np.random.default_rng(0)
        names = rng.permutation(np.unique(record[known]))
        size = dict(zip(*np.unique(record[known], return_counts=True), strict=True))
        keep, have = [], 0
        for r in names:
            keep.append(r)
            have += int(size[r])
            if have >= LEARN_MAX_SONGS:
                break
        known = known[np.isin(record[known], np.array(keep))]
    order = known[np.argsort(record[known], kind="stable")]
    rec = record[order]
    if not order.size:
        return None
    first = np.flatnonzero(np.r_[True, rec[1:] != rec[:-1]])
    count = np.diff(np.r_[first, rec.size])
    big = np.repeat(count >= 3, count)
    order, rec = order[big], rec[big]
    count = count[count >= 3]
    if count.size < LEARN_MIN_RECORDS:
        return None
    first = np.r_[0, np.cumsum(count)[:-1]]
    X = Z[order].astype(np.float64)
    means = np.add.reduceat(X, first, axis=0) / count[:, None]
    # every record counts once, however many songs it has
    D = (X - np.repeat(means, count, axis=0)) / np.sqrt(np.repeat(count - 1.0, count))[:, None]
    within = D.T @ D / count.size
    between = np.cov(means.T)
    d = Z.shape[1]
    within = 0.9 * within + 0.1 * np.eye(d) * (np.trace(within) / d)
    try:
        W = np.linalg.cholesky(np.linalg.inv(within))
        ev, U = np.linalg.eigh(W.T @ between @ W)
    except np.linalg.LinAlgError:
        return None
    top = np.argsort(-ev)[: min(dims, d)]
    gain = np.maximum(ev[top], 0.0)
    P = (W @ U[:, top]) * np.sqrt(gain / (1.0 + gain))
    return P.astype(np.float32) if np.isfinite(P).all() else None


def build(db: Any, *, projection: Optional[np.ndarray] = None) -> Index:
    from core.analysis.features import FEATURE_VERSION
    ensure_tables(db)
    # Avoid retaining every SQLite row, a NumPy view per blob, and the
    # copies made by vstack. One read snapshot keeps IDs and vectors aligned.
    raw = bytearray()
    width = None
    ids, bpms, keys, artists, titles, records = [], [], [], [], [], []
    with db._get_connection() as conn:
        rows = conn.execute(
            """SELECT e.track_id, e.vector_blob, e.bpm, e.camelot, al.primary_artist_id, t.title, t.album_id
                 FROM sonic_embeddings e
                 LEFT JOIN lib2_tracks t ON t.id = e.track_id
                 LEFT JOIN lib2_albums al ON al.id = t.album_id
                WHERE e.feature_version >= ? AND e.vector_blob IS NOT NULL
                ORDER BY e.track_id""", (FEATURE_VERSION,))
        for tid, blob, bpm, key, artist, title, album in rows:
            if width is None:
                width = len(blob)
            if not width or width % 4 or len(blob) != width:
                raise ValueError("Inconsistent sonic fingerprint size")
            raw.extend(blob)
            ids.append(tid)
            bpms.append(bpm or np.nan)
            keys.append(key)
            artists.append(artist if artist is not None else -1)
            titles.append(title)
            records.append(album if album is not None else -1)
    if not ids:
        return Index(np.zeros(0, np.int64), np.zeros((0, 1), np.float32), np.zeros(0, np.float32),
                     [], np.zeros(0, np.int64), [])
    Z = np.frombuffer(raw, dtype="<f4").reshape(len(ids), -1)
    del raw
    mu, sd = Z.mean(0), Z.std(0) + 1e-6
    Z -= mu
    Z /= sd
    np.clip(Z, -CLIP, CLIP, out=Z)
    P = projection if projection is not None and projection.shape[0] == Z.shape[1] else None
    if P is None:
        P = learn(Z, np.array(records, np.int64))
    del records
    if P is None:
        P = project(Z)
    cols = list(FEEL.values())
    feel = Z[:, cols].astype(np.float32) if Z.shape[1] > max(cols) else None
    V = (Z @ P).astype(np.float32)
    del Z
    V /= np.linalg.norm(V, axis=1, keepdims=True) + 1e-9
    idx = Index(np.array(ids, np.int64), V, np.array(bpms, np.float32), keys,
                np.array(artists, np.int64), [song_title(title) for title in titles], feel)
    idx.mu, idx.sd, idx.P = mu.astype(np.float32), sd.astype(np.float32), P.astype(np.float32)
    return idx


def add_to_index(db: Any, track_id: int, features: Any, *, bpm: Any = None, camelot: Optional[str] = None) -> bool:
    """one song analysed just now joins the live index at once (a sonic
    adventure or a radio started from it can't wait for the rebuild). the
    library's scaling and projection stay as they were; the next rebuild
    folds it in properly. False when there's no index to join yet (the
    first lookup builds one with it in)"""
    with _lock:
        idx = _index if _index_db == _library_of(db) else None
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
            title = song_title(r[1])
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
        idx.feel = np.vstack([idx.feel, idx.feel_one(features)[None, :]])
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
_index_db: Any = None         # which library it holds (_library_of)
_stale_since: Optional[float] = None
_lock = threading.Lock()
_building = threading.Lock()


def _library_of(db: Any) -> Any:
    """the library file a handle reads. get_database() gives every thread its
    own handle, so comparing handles threw the index away and read every
    fingerprint again whenever another request thread asked"""
    path = getattr(db, "database_path", None)
    return str(path) if path else db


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
        idx, same = _index, _index is not None and _index_db == _library_of(db)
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
        # another thread may have built it while this one waited its turn
        with _lock:
            if _index is not None and _index_db == _library_of(db):
                return _index
        fresh = build(db)
        with _lock:
            _index, _index_db, _stale_since = fresh, _library_of(db), None
    return fresh


def _scores(idx: Index, i: int) -> np.ndarray:
    sim = idx.vecs @ idx.vecs[i]
    return 0.84 * sim + _flow_nudge(idx, i)


def _flow_nudge(idx: Index, i: int) -> np.ndarray:
    """tempo within 12 bpm (or double/half) and a compatible key: up to 0.16"""
    sim = idx.bpm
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
    return 0.10 * harm + 0.06 * tempo


Allow = Callable[[List[int]], Set[int]]
WALK = 400


def _walk(idx: Index, order: np.ndarray, allow: Optional[Allow], known: Dict[int, bool]) -> Iterator[int]:
    """rows in this order, only songs ``allow`` lets through. it's asked for a
    few hundred at a time as they're needed, never about the whole library"""
    if allow is None:
        yield from (int(j) for j in order)
        return
    for i in range(0, len(order), WALK):
        part = [(int(j), int(idx.ids[j])) for j in order[i:i + WALK]]
        new = [t for _j, t in part if t not in known]
        if new:
            ok = allow(new)
            known.update((t, t in ok) for t in new)
        yield from (j for j, t in part if known[t])


def similar_tracks(db: Any, track_id: int, *, limit: int = 20, per_artist: int = PER_ARTIST,
                   other_artists_only: bool = False,
                   allowed_ids: Optional[Set[int]] = None,
                   skip_artists: Iterable[int] = ()) -> List[Dict[str, Any]]:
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
    skip = {int(a) for a in skip_artists}
    seen = {(int(idx.artist[i]), idx.title[i])}
    for j in np.argsort(-sc):
        if j == i:
            continue
        tid = int(idx.ids[j])
        if allowed_ids is not None and tid not in allowed_ids:
            continue
        a = int(idx.artist[j])
        if a in skip:
            continue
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


def closeness(sims: np.ndarray, w: np.ndarray, *, blend: bool) -> np.ndarray:
    """how near each row (songs by seeds) is to the seeds as a set: their
    weighted mix, or a few of them (``match`` says when which)"""
    if blend:
        return sims @ (w / w.sum())
    pull = sims * (0.75 + 0.25 * w / w.max())
    near = min(3, pull.shape[1])
    best = -np.sort(-np.partition(pull, -near, axis=1)[:, -near:], axis=1)
    # the closest seed counts most: with a plain average, a song halfway
    # between two styles beat the ones that belong to a style of two songs
    share = np.array([0.6, 0.25, 0.15], np.float32)[:near]
    return best @ (share / share.sum())


# songs held against the seeds in one go. all of a big library against a
# 200 song playlist was a table of close to a gigabyte
ROWS_AT_ONCE = 8192


def _near(idx: Index, seeds: np.ndarray, w: np.ndarray, *, blend: bool) -> np.ndarray:
    """``closeness`` of every song to the seed vectors"""
    parts = [closeness(idx.vecs[i:i + ROWS_AT_ONCE] @ seeds.T, w, blend=blend)
             for i in range(0, len(idx), ROWS_AT_ONCE)]
    return np.concatenate(parts) if parts else np.zeros(0, np.float32)


def match(db: Any, seeds: Dict[int, float], *, limit: int = 50, per_artist: int = 2,
          exclude: Iterable[int] = (), allowed_ids: Optional[Set[int]] = None,
          skip_artists: Iterable[int] = (), blend: bool = False,
          allow: Optional[Allow] = None) -> List[Dict[str, Any]]:
    """songs that sound like a set of songs, best first: {track_id, score,
    because} where ``because`` is the seed it sits closest to.

    ``blend`` off (a playlist): a song has to sit close to a few of the seeds,
    not to their average. a playlist with ballads and house in it wants more
    ballads and more house, and its average is neither. ``blend`` on (a
    radio): the weighted mix of the seeds, so the last song played leads.
    ``allow`` answers which of a list of songs may be used (a profile's own
    rules), asked in batches. seeds the analysis hasn't reached are left out; [] when that's all of them"""
    idx = get_index(db)
    rows, weights = [], []
    for tid, w in seeds.items():
        i = idx.row.get(int(tid))
        if i is not None and w > 0:
            rows.append(i)
            weights.append(float(w))
    if not rows:
        return []
    w = np.array(weights, np.float32)
    theirs = idx.vecs[rows]
    sc = _near(idx, theirs, w, blend=blend)
    skip = {int(a) for a in skip_artists}
    out_ids = {int(t) for t in exclude} | {int(t) for t in seeds}
    seen = {(int(idx.artist[i]), idx.title[i]) for i in rows}
    out: List[Dict[str, Any]] = []
    per: Dict[int, int] = {}
    for j in _walk(idx, np.argsort(-sc), allow, {}):
        tid, a = int(idx.ids[j]), int(idx.artist[j])
        if tid in out_ids or a in skip or (allowed_ids is not None and tid not in allowed_ids):
            continue
        if idx.title[j] and (a, idx.title[j]) in seen:
            continue
        if a != -1 and per.get(a, 0) >= per_artist:
            continue
        per[a] = per.get(a, 0) + 1
        seen.add((a, idx.title[j]))
        out.append({"track_id": tid, "score": round(float(sc[j]), 4),
                    "because": int(idx.ids[rows[int(np.argmax(theirs @ idx.vecs[j]))]])})
        if len(out) >= limit:
            break
    return out


# the bridge: how many songs each step looks at, and how many paths stay open
BRIDGE_LOOK = 80
BRIDGE_BEAM = 16


def sonic_adventure(db: Any, start_track_id: int, end_track_id: int, *, steps: int = 8,
                    allowed_ids: Optional[Set[int]] = None, avoid: Iterable[int] = (),
                    skip_artists: Iterable[int] = (), allow: Optional[Allow] = None) -> List[Dict[str, Any]]:
    """a smooth path from one song to another.

    a step is judged by three things: how near it sits to the point that far
    along, how well it follows the song before it (sound, key and tempo), and
    whether its artist already had a turn. the best whole path wins, not the
    best next song: the greedy walk took a perfect third song that left the
    fourth nowhere to go. ``avoid`` holds songs from an earlier try, so
    "another way" is really another way; they come back only when the library
    has nothing else near."""
    if allowed_ids is not None and (int(start_track_id) not in allowed_ids or int(end_track_id) not in allowed_ids):
        return []
    idx = get_index(db)
    a, b = idx.row.get(int(start_track_id)), idx.row.get(int(end_track_id))
    if a is None or b is None:
        return []
    total = max(2, min(30, int(steps or 8)))
    skip = {int(x) for x in skip_artists}
    avoided = {int(x) for x in avoid}
    ends = {(int(idx.artist[i]), idx.title[i]) for i in (a, b)}
    ends_artists = {int(idx.artist[a]), int(idx.artist[b])} - {-1}

    def usable(j: int) -> bool:
        if j in (a, b) or int(idx.artist[j]) in skip:
            return False
        if allowed_ids is not None and int(idx.ids[j]) not in allowed_ids:
            return False
        return not (idx.title[j] and (int(idx.artist[j]), idx.title[j]) in ends)

    known: Dict[int, bool] = {}
    # each path: (cost, rows so far, artists used)
    paths: List[Tuple[float, List[int], Set[int]]] = [(0.0, [a], set(ends_artists))]
    for s in range(1, total - 1):
        t = s / float(total - 1)
        target = (1 - t) * idx.vecs[a] + t * idx.vecs[b]
        near = idx.vecs @ (target / (np.linalg.norm(target) + 1e-9))
        look: List[int] = []
        # an artist fills at most two of a step's places, so a big discography
        # in the middle doesn't hide everyone else
        per: Dict[int, int] = {}
        for j in _walk(idx, np.argsort(-near), allow, known):
            art = int(idx.artist[j])
            if not usable(j) or (art != -1 and per.get(art, 0) >= 2):
                continue
            per[art] = per.get(art, 0) + 1
            look.append(j)
            if len(look) >= BRIDGE_LOOK:
                break
        if not look:
            break
        rows = np.array(look)
        base = 1.0 - near[rows]
        base += np.array([0.35 if int(idx.ids[j]) in avoided else 0.0 for j in look], np.float32)
        grown: List[Tuple[float, List[int], Set[int]]] = []
        for cost, path, used in paths:
            last = path[-1]
            step = base + 0.4 * (1.0 - idx.vecs[rows] @ idx.vecs[last]) - _nudge_between(idx, last, rows)
            if s == total - 2:
                step = step + 0.4 * (1.0 - idx.vecs[rows] @ idx.vecs[b]) - _nudge_between(idx, b, rows)
            titles = {(int(idx.artist[p]), idx.title[p]) for p in path}
            for k in np.argsort(step)[: BRIDGE_BEAM * 2]:
                j = int(rows[k])
                art = int(idx.artist[j])
                if j in path or (idx.title[j] and (art, idx.title[j]) in titles):
                    continue
                extra = 0.0
                if art != -1 and art in used:
                    # back to back is out unless nothing else is left
                    extra = 1.0 if art == int(idx.artist[last]) else 0.2
                grown.append((cost + float(step[k]) + extra, path + [j], used | {art}))
        if not grown:
            break
        grown.sort(key=lambda p: p[0])
        paths = grown[:BRIDGE_BEAM]
    path = paths[0][1] + [b]
    return [{"track_id": int(idx.ids[j]), "step": n, "bpm": _f(idx.bpm[j]), "camelot": idx.camelot[j],
             **({} if j in (a, b) else {"score": round(float(idx.vecs[j] @ idx.vecs[path[n - 1]]), 4)})}
            for n, j in enumerate(path)]


def _nudge_between(idx: Index, i: int, rows: np.ndarray) -> np.ndarray:
    """``_flow_nudge`` for a handful of rows"""
    b = idx.bpm[i]
    tempo = np.zeros(len(rows), np.float32)
    if np.isfinite(b) and b > 0:
        t = idx.bpm[rows]
        with np.errstate(invalid="ignore"):
            gap = np.minimum.reduce([np.abs(t - b), np.abs(t * 2 - b), np.abs(t / 2 - b)])
        tempo = np.where(np.isfinite(gap), np.clip(1 - gap / 12.0, 0, 1), 0).astype(np.float32)
    cam = idx.camelot[i]
    harm = np.array([camelot_compatible(cam, idx.camelot[int(j)]) if cam else 0.0 for j in rows], np.float32)
    return 0.10 * harm + 0.06 * tempo


def _f(v: Any) -> Optional[float]:
    return float(v) if v is not None and np.isfinite(v) else None
