"""the taste map: artists the same people play lie close together.

scripts/build_taste_map.py draws it once a month from ListenBrainz's public
domain statistics, and every server downloads the same few megabytes from
SoulSync's releases. asking it is a sum done here, in a few milliseconds:
nothing about what you play or own leaves the server, and there is no quota.

it knows about artists only (their MusicBrainz id, name and how many people
play them). it's used wherever SoulSync asks who somebody is like, before a
service is asked, and it's what Explore is ranked by. without it (not
downloaded yet, no internet) everything works as it did before.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.text.normalize import artist_name_key
from utils.logging_config import get_logger

logger = get_logger("discovery.taste_map")

RELEASE = "https://github.com/Nezreka/SoulSync/releases/download/discovery-data/"
ABOUT = "taste-map.json"
VERSION = 1
LARGEST = 80_000_000            # a file bigger than this isn't a taste map
CHECK_EVERY_S = 7 * 86400
AGAIN_AFTER_S = 6 * 3600        # nothing answered: asked again after this
PLAYED_MOST = 80                # how many of your artists a suggestion is measured against
KNOWN_COUNTS = 0.8              # less the dial. scripts/measure_picks.py says how good that is
#: the test suite turns this off
ONLINE = True


class Pick(NamedTuple):
    name: str
    mbid: str
    score: float
    because: str        # the artist of yours it's closest to
    rare: float         # 0 = everybody knows them, 1 = hardly anybody


class TasteMap:
    def __init__(self, vectors: Any, mbids: Any, listeners: Any, names: Sequence[str]) -> None:
        import numpy as np
        if vectors.ndim != 2 or not (len(vectors) == len(mbids) == len(listeners) == len(names)):
            raise ValueError("the taste map's parts don't fit together")
        self.vectors = vectors.astype(np.float32)
        self.vectors /= np.linalg.norm(self.vectors, axis=1, keepdims=True) + 1e-9
        self.listeners, self.names = listeners, list(names)
        self._known = np.maximum(np.asarray(listeners, dtype=np.float32), 1)
        self._size = self._known ** 0.3
        self._mbids = mbids
        # one with the name of somebody better known. what comes after a
        # suggestion goes by name, and would play the other one's songs
        self._doubles = np.zeros(len(self.names), dtype=bool)
        self._by_mbid = {bytes(m).hex(): i for i, m in enumerate(mbids)}
        self._by_name: Dict[str, int] = {}
        for i, name in enumerate(self.names):       # best known first, so a shared name is theirs
            key = artist_name_key(name)
            if key:
                self._doubles[i] = self._by_name.setdefault(key, i) != i

    def __len__(self) -> int:
        return len(self.names)

    @classmethod
    def load(cls, path: Any) -> "TasteMap":
        import numpy as np
        with np.load(path, allow_pickle=False) as parts:
            return cls(parts["vectors"], parts["mbids"], parts["listeners"],
                       parts["names"].tobytes().decode("utf-8").split("\n"))

    def find(self, name: Any = None, mbid: Any = None) -> Optional[int]:
        at = self._by_mbid.get(str(mbid).replace("-", "").lower()) if mbid else None
        return at if at is not None else self._by_name.get(artist_name_key(str(name or "")))

    def mbid(self, at: int) -> str:
        h = bytes(self._mbids[at]).hex()
        return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"

    def rare(self, at: int) -> float:
        return at / max(1, len(self.names) - 1)

    def _near(self, mine: List[int], weight: Any) -> Any:
        """how close everybody is to each of yours (scripts/measure_picks.py
        says how good that is)"""
        import numpy as np
        near = self.vectors @ self.vectors[mine].T          # everybody x yours
        near = np.maximum(near, 0) ** 4 * weight            # a close one counts, a far one hardly
        # everybody who heard a guest heard the star: closer than anybody, and
        # known for one song. how much smaller they are than yours counts
        near *= np.minimum(1, self._size[:, None] / self._size[mine])
        return near

    def around(self, weights: Mapping[int, float], limit: int, *, leave_out: Iterable[int] = (),
               only: Optional[Sequence[int]] = None, adventurous: Optional[float] = None) -> List[Pick]:
        """the artists closest to these. each one is measured against every
        artist of yours by itself: the middle between metal and jazz is
        nobody's taste. and they take turns, or the one corner where everybody
        is close to everybody fills the list. ``adventurous`` (0 to 1) says how
        much it counts that many people know somebody: they're who listeners go
        on to play, until the dial asks for the ones few know. left out, only
        how close they are counts"""
        import numpy as np
        mine = [i for i, w in weights.items() if w > 0]
        if not mine or limit <= 0:
            return []
        weight = np.array([weights[i] for i in mine], dtype=np.float32)
        near = self._near(mine, weight / weight.max())
        score = near.sum(axis=1)
        if adventurous is not None:
            score *= self._known ** (KNOWN_COUNTS - float(adventurous))
        skip = self._doubles.copy()
        skip[mine] = True
        skip[[i for i in leave_out if 0 <= i < len(score)]] = True
        if only is not None:
            wanted = np.zeros(len(score), dtype=bool)
            wanted[[i for i in only if 0 <= i < len(score)]] = True
            skip |= ~wanted
        score[skip] = 0
        best = [i for i in np.argsort(-score, kind="stable")[:limit * 20].tolist() if score[i] > 0]
        why = {i: mine[int(near[i].argmax())] for i in best}
        most = limit if len(mine) < 4 else max(2, limit // 5)
        given: Dict[int, int] = {}
        first, rest = [], []
        for i in best:
            given[why[i]] = given.get(why[i], 0) + 1
            (first if given[why[i]] <= most else rest).append(i)
        return [Pick(self.names[i], self.mbid(i), round(float(score[i]), 4), self.names[why[i]],
                     round(self.rare(i), 3)) for i in (first + rest)[:limit]]

    def fit(self, weights: Mapping[int, float], these: Sequence[int]) -> float:
        """how close a handful of artists is to what you play, 0 to 1"""
        import numpy as np
        mine = [i for i, w in weights.items() if w > 0]
        if not mine or not these:
            return 0.0
        weight = np.array([weights[i] for i in mine], dtype=np.float32)
        weight = np.sqrt(weight / weight.max())
        near = np.maximum(self.vectors[list(these)] @ self.vectors[mine].T, 0) * weight
        return float(near.max(axis=1).mean())


# ── the file ─────────────────────────────────────────────────────────────

def folder() -> Path:
    from core.data_dir import data_path
    return Path(data_path("discovery"))


def _about(where: Path) -> Dict[str, Any]:
    try:
        found = json.loads((where / ABOUT).read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


_loaded: Dict[str, Tuple[str, Optional[TasteMap]]] = {}
_lock = threading.Lock()
_checking = [False]


def current() -> Optional[TasteMap]:
    """the map this server has, read once. None: it has none (yet)"""
    where = folder()
    name = str(_about(where).get("file") or "")
    if not name:
        return None
    with _lock:
        had = _loaded.get(str(where))
        if had and had[0] == name:
            return had[1]
        try:
            found: Optional[TasteMap] = TasteMap.load(where / name)
        except Exception as exc:  # noqa: BLE001 - half a file or no numpy: as if there were none
            logger.warning("the taste map couldn't be read: %s", exc)
            found = None
        _loaded[str(where)] = (name, found)
        return found


def _put(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    half = target.with_name(target.name + ".part")
    half.write_bytes(data)
    os.replace(half, target)


def _http(url: str) -> bytes:
    import requests
    with requests.get(url, timeout=(10, 60), stream=True) as answer:
        answer.raise_for_status()
        out = bytearray()
        for piece in answer.iter_content(1 << 18):
            out += piece
            if len(out) > LARGEST:
                raise ValueError("too big for a taste map")
        return bytes(out)


def update(get: Callable[[str], bytes] = _http) -> bool:
    """the newest map, when it isn't the one here. True when a new one is in"""
    where = folder()
    told = json.loads(get(RELEASE + ABOUT))
    name, want = str(told.get("file") or ""), str(told.get("sha256") or "").lower()
    if told.get("version") != VERSION or not name.endswith(".npz") or Path(name).name != name or not want:
        raise ValueError("this isn't a taste map SoulSync knows")
    had = _about(where)
    if had.get("sha256") == want and (where / name).exists():
        return False
    data = get(RELEASE + name)
    if hashlib.sha256(data).hexdigest() != want:
        raise ValueError("the taste map came damaged")
    _put(where / name, data)
    TasteMap.load(where / name)         # one that can't be read never takes the old one's place
    _put(where / ABOUT, json.dumps(told, indent=2).encode("utf-8"))
    for old in where.glob("taste-map-*.npz"):
        if old.name != name:
            try:
                old.unlink()
            except OSError:
                pass
    logger.info("a new taste map: %s artists", told.get("artists"))
    return True


def keep_fresh() -> bool:
    """look for a newer map in the background, once a week. True when it looks now"""
    if not ONLINE:
        return False
    stamp = folder() / "taste-map.checked"
    try:
        if time.time() < float(stamp.read_text()):
            return False
    except (OSError, ValueError):
        pass
    with _lock:
        if _checking[0]:
            return False
        _checking[0] = True

    def run() -> None:
        wait = CHECK_EVERY_S
        try:
            update()
        except Exception as exc:  # noqa: BLE001 - offline, or no map published: later again
            logger.info("no new taste map: %s", exc)
            wait = AGAIN_AFTER_S
        finally:
            try:
                _put(stamp, str(time.time() + wait).encode())
            except OSError as exc:
                logger.debug("couldn't note the taste map check: %s", exc)
            _checking[0] = False
    threading.Thread(target=run, name="taste-map", daemon=True).start()
    return True


# ── asking it ────────────────────────────────────────────────────────────

def like(name: str, limit: int = 40, *, mbid: Any = None) -> List[str]:
    """who one artist is like, closest first. [] when the map doesn't know them"""
    keep_fresh()
    chart = current()
    at = chart.find(name, mbid) if chart else None
    return [p.name for p in chart.around({at: 1.0}, limit)] if at is not None else []


def plays_of(conn: Any, owner: int, *, days: int = 60) -> List[Tuple[str, int, int]]:
    """(artist, plays, plays in the last ``days``) of one listener. what they
    chose to leave out of their taste stays out"""
    from core.personalized.left_out import plays_from
    return [(r[0], int(r[1]), int(r[2] or 0)) for r in conn.execute(
        "SELECT MIN(artist), COUNT(*), SUM(played_at >= datetime('now', ?)) "
        f"FROM {plays_from(conn)} WHERE profile_id = ? AND artist IS NOT NULL AND artist != '' "
        "GROUP BY LOWER(artist)", (f"-{int(days)} days", int(owner))).fetchall()]


def counts_for(total: float, lately: float) -> float:
    from math import log1p
    return log1p(total) + 6 * log1p(lately)


def weigh(chart: TasteMap, plays: Iterable[Tuple[str, int, int]]) -> Dict[int, float]:
    """how much each of your artists counts: every play a little, a recent one
    a lot, and the hundredth hardly more than the ninetieth"""
    out: Dict[int, float] = {}
    for name, total, lately in plays:
        at = chart.find(name)
        if at is not None:
            out[at] = max(out.get(at, 0.0), counts_for(total, lately))
    return dict(sorted(out.items(), key=lambda kv: -kv[1])[:PLAYED_MOST])


__all__ = ["Pick", "TasteMap", "current", "keep_fresh", "like", "plays_of", "update", "weigh"]
