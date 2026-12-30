#!/usr/bin/env python3
"""how good are SoulSync's suggestions? asked of people who went on listening.

ListenBrainz's public domain statistics say what each listener played in all
time, and in the last weeks. the last weeks are hidden: the map is drawn without
the listeners it's tried on, core/discovery/taste_map.py gets what they had
played until then, and what counts is how many of its picks they went on to play
that they had never played before.

    python scripts/measure_picks.py collect --out picks-data      # 18 GB pass by, once
    python scripts/measure_picks.py measure --data picks-data

run it before and after a change to the ranking. nothing but sums is printed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tarfile
import time
from array import array
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import build_taste_map as B  # noqa: E402

#: all_time holds the hidden weeks too: they're taken off again
RANGES = ("all_time", "quarter", "month", "this_month")
HIDDEN = ("month", "this_month")
FIRST = (10, 30, 100, 300)
FEWEST_KNOWN = 15           # artists somebody has played before the weeks that are hidden
ONE_IN = 8                  # so many listeners are kept out of the map
LONGEST = 1000              # ListenBrainz lists no more artists than this, so a full list is a cut one


class People(B.Listeners):
    """one range of everybody. the ids of artists are the same in all of them"""

    def __init__(self, ids: Dict[str, int], names: List[str]) -> None:
        super().__init__()
        self.ids, self.names = ids, names
        self.heard = array("q", [0] * len(names))
        self.users = array("q")

    def add(self, line: bytes) -> None:
        before = self.count
        self.heard.extend([0] * (len(self.names) - len(self.heard)))
        super().add(line)
        if self.count > before:
            self.users.append(int(re.search(rb'"user_id":\s*(\d+)', line)[1]))


def collect(out: Path, dump: Optional[str]) -> None:
    import numpy as np
    import requests
    import zstandard
    dump = dump or B.newest_dump(lambda url: requests.get(url, timeout=60, headers=B.HEADERS).text)
    out.mkdir(parents=True, exist_ok=True)
    ids: Dict[str, int] = {}
    names: List[str] = []
    missing, began = {f"artists_{r}.jsonl": r for r in RANGES}, time.monotonic()
    packed, answer = B._opened(dump)
    try:
        with zstandard.ZstdDecompressor().stream_reader(packed) as plain, tarfile.open(fileobj=plain, mode="r|") as tar:
            for member in tar:
                print(f"{time.monotonic() - began:6.0f}s {member.size / 1e6:9.0f} MB {member.name}", flush=True)
                which = missing.pop(member.name.rsplit("/", 1)[-1], None)
                if which:
                    who = People(ids, names)
                    for line in tar.extractfile(member):
                        who.add(line)
                    np.savez(out / f"{which}.npz", users=np.array(who.users), starts=np.array(who.starts),
                             artist=np.array(who.artist), plays=np.array(who.plays))
                    print(f"       {which}: {who.count:,} listeners, {len(names):,} artists so far", flush=True)
                if not missing:
                    break
    finally:
        if answer is not None:
            answer.close()
    (out / "artists.json").write_text(json.dumps({"dump": dump, "ids": list(ids), "names": names}), encoding="utf-8")


def load(data: Path) -> Dict[str, Any]:
    import numpy as np
    known = json.loads((data / "artists.json").read_text(encoding="utf-8"))
    ranges = {r: dict(np.load(data / f"{r}.npz")) for r in RANGES if (data / f"{r}.npz").exists()}
    return {"ids": known["ids"], "names": known["names"], "dump": known["dump"], **ranges}


def _rows(of: Dict[str, Any]) -> Dict[int, Dict[int, float]]:
    s, a, p = of["starts"], of["artist"], of["plays"]
    return {int(u): dict(zip(a[s[i]:s[i + 1]].tolist(), p[s[i]:s[i + 1]].tolist(), strict=True)) for i, u in enumerate(of["users"])}


def map_without(data: Dict[str, Any], fewest: int) -> Dict[str, Any]:
    """the map of everybody the picks aren't tried on"""
    import numpy as np
    every = data["all_time"]
    keep = np.flatnonzero(every["users"] % ONE_IN != 0)
    who = B.Listeners()
    who.ids, who.names = {m: i for i, m in enumerate(data["ids"])}, data["names"]
    sizes = np.diff(every["starts"])[keep]
    rows = np.repeat(np.isin(np.arange(len(every["users"])), keep), np.diff(every["starts"]))
    who.artist = array("i", every["artist"][rows].astype(np.int32).tobytes())
    who.plays = array("f", every["plays"][rows].astype(np.float32).tobytes())
    who.starts = array("q", np.concatenate([[0], np.cumsum(sizes)]).astype(np.int64).tobytes())
    who.heard = array("q", np.bincount(every["artist"][rows], minlength=len(who.names)).astype(np.int64).tobytes())
    return B.draw(who, fewest=fewest)


def tests(data: Dict[str, Any], chart: Any, *, most: int, half: int) -> List[Dict[str, Any]]:
    """listeners the map hasn't seen: what they had played, and what they found after"""
    place = [chart.find(None, m) for m in data["ids"]]
    recent = [_rows(_only(data[r])) for r in HIDDEN]
    lately = _rows(_only(data["quarter"])) if "quarter" in data else {}
    every = _rows(_only(data["all_time"]))
    out = []
    for user in sorted(every):
        if user // ONE_IN % 2 != half or len(every[user]) >= LONGEST:
            continue
        after: Dict[int, float] = {}
        for r in recent:
            for a, n in r.get(user, {}).items():
                after[a] = after.get(a, 0) + n
        had = {a: n - after.get(a, 0) for a, n in every[user].items() if n - after.get(a, 0) > 0.5}
        found = [a for a in after if a not in had]
        if len(had) < FEWEST_KNOWN or not found:
            continue
        out.append({"plays": [(place[a], n, min(n, lately.get(user, {}).get(a, 0))) for a, n in had.items()
                              if place[a] is not None],
                    "found": {place[a] for a in found if place[a] is not None}, "all_found": len(found)})
        if len(out) >= most:
            break
    return out


def _only(of: Dict[str, Any]) -> Dict[str, Any]:
    """the listeners who were kept out"""
    import numpy as np
    kept, sizes = of["users"] % ONE_IN == 0, np.diff(of["starts"])
    rows = np.repeat(kept, sizes)
    return {"users": of["users"][kept], "starts": np.concatenate([[0], np.cumsum(sizes[kept])]).astype(np.int64),
            "artist": of["artist"][rows], "plays": of["plays"][rows]}


def picks_now(chart: Any, one: Dict[str, Any], limit: int) -> List[int]:
    """what SoulSync answers today, with the dial where it starts"""
    from core.discovery import taste_map as T
    from core.discovery.adventurousness import DEFAULT_LEVEL
    weights = {at: T.counts_for(total, lately) for at, total, lately in one["plays"]}
    weights = dict(sorted(weights.items(), key=lambda kv: -kv[1])[:T.PLAYED_MOST])
    return [chart.find(None, p.mbid) for p in chart.around(weights, limit, leave_out=[p[0] for p in one["plays"]],
                                                           adventurous=DEFAULT_LEVEL)]


def picks_known(chart: Any, one: Dict[str, Any], limit: int) -> List[int]:
    """to compare with: what most people play"""
    had = {p[0] for p in one["plays"]}
    return [i for i in range(limit + len(had)) if i not in had][:limit]


_CHART: Any = None


def _one(job) -> List[int]:
    way, one = job
    return [len(one["found"].intersection(way(_CHART, one, n))) for n in FIRST]


def score(chart: Any, them: List[Dict[str, Any]], way: Callable) -> List[float]:
    """picks each listener went on to play, in the first 10, 30 …"""
    from multiprocessing import get_context
    global _CHART
    _CHART = chart
    jobs = [(way, one) for one in them]
    if sys.platform == "win32":         # no fork there, and the map is too big to hand around
        hits = list(map(_one, jobs))
    else:
        with get_context("fork").Pool() as pool:
            hits = pool.map(_one, jobs, chunksize=8)
    return [sum(h[i] for h in hits) / len(them) for i in range(len(FIRST))]


def show(name: str, hits: List[float]) -> None:
    print(f"| {name} | " + " | ".join(f"{h:.2f}" for h in hits) + " |", flush=True)


def head(them: List[Dict[str, Any]]) -> None:
    n = len(them)
    print(f"\n{n:,} listeners, {sum(o['all_found'] for o in them) / n:.0f} new artists each in the weeks after, "
          f"{sum(len(o['found']) for o in them) / n:.0f} of them on the map\n")
    print("| picks they went on to play | " + " | ".join(f"first {n}" for n in FIRST) + " |")
    print("|---" * (len(FIRST) + 1) + "|")


def chart_of(data: Dict[str, Any], keep: Path, fewest: int = B.FEWEST) -> Any:
    import numpy as np
    from core.discovery.taste_map import TasteMap
    if not keep.exists():
        np.savez_compressed(keep, **map_without(data, fewest))
    return TasteMap.load(keep)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("do", choices=("collect", "measure"))
    ap.add_argument("--out", type=Path, default=Path("picks-data"))
    ap.add_argument("--data", type=Path, default=Path("picks-data"))
    ap.add_argument("--dump", help="a statistics dump, a file or an address (the newest one when left out)")
    ap.add_argument("--listeners", type=int, default=2000)
    args = ap.parse_args(argv)
    if args.do == "collect":
        collect(args.out, args.dump)
        return 0
    data = load(args.data)
    chart = chart_of(data, args.data / "map-without.npz")
    them = tests(data, chart, most=args.listeners, half=1)
    head(them)
    show("what most people play", score(chart, them, picks_known))
    show("SoulSync", score(chart, them, picks_now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
