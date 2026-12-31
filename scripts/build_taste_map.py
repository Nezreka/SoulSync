#!/usr/bin/env python3
"""builds the taste map: which artists are played by the same people.

read from ListenBrainz's own monthly statistics dump, which is public domain
(CC0, its licence text is in the archive). one line there is one listener's
most played artists. what comes out holds artists only: 64 small numbers each,
their MusicBrainz id, name and how many people play them. nobody's listening is
in it, and artists fewer than --fewest people play are left out.

    python scripts/build_taste_map.py --out dist            # downloads the newest dump
    python scripts/build_taste_map.py --out dist --dump some-statistics-dump.tar.zst

the dump is 18 GB but the part this needs is at its start, so it's read as it
comes in and the download stops there. nothing but the result is written.
the server side is core/discovery/taste_map.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tarfile
import time
from array import array
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, Dict, Iterable, Iterator, List, Optional, Tuple

FULL_DUMPS = "https://data.metabrainz.org/pub/musicbrainz/listenbrainz/fullexport/"
MEMBER = "artists_all_time.jsonl"
DIMENSIONS = 64
FEWEST = 50
VERSION = 1
HEADERS = {"User-Agent": "taste-map-builder/1.0"}


def newest_dump(get) -> str:
    """the statistics archive of the newest full dump"""
    index = get(FULL_DUMPS)
    folders = re.findall(r'href="(listenbrainz-dump-(\d+)-\d{8}-\d{6}-full/)"', index)
    if not folders:
        raise SystemExit("no full dump is listed")
    for folder, _n in sorted(folders, key=lambda f: -int(f[1])):
        found = re.search(r'href="(listenbrainz-statistics-dump-[\d-]+\.tar\.zst)"', get(FULL_DUMPS + folder))
        if found:
            return FULL_DUMPS + folder + found.group(1)
    raise SystemExit("no statistics dump is listed")


def lines_of(packed: IO[bytes]) -> Iterator[bytes]:
    """the listeners' lines, straight out of the packed archive"""
    import zstandard
    with zstandard.ZstdDecompressor().stream_reader(packed) as plain, \
            tarfile.open(fileobj=plain, mode="r|") as tar:
        for member in tar:
            if member.name.endswith("/" + MEMBER):
                yield from tar.extractfile(member)
                return
    raise SystemExit(f"{MEMBER} isn't in the dump")


class Listeners:
    """who plays whom: one row a listener, kept small enough for 100,000 of them"""

    def __init__(self) -> None:
        self.ids: Dict[str, int] = {}
        self.names: List[str] = []
        self.heard: array = array("q")       # listeners per artist
        self.artist: array = array("i")
        self.plays: array = array("f")
        self.starts: array = array("q", [0])

    def add(self, line: bytes) -> None:
        try:
            rows = json.loads(line).get("data")
        except (ValueError, AttributeError):
            return
        seen = set()
        for row in rows if isinstance(rows, list) else ():
            mbid, name, plays = row.get("artist_mbid"), row.get("artist_name"), row.get("listen_count")
            if not mbid or not name or not plays or mbid in seen:
                continue
            seen.add(mbid)
            at = self.ids.get(mbid)
            if at is None:
                at = self.ids[mbid] = len(self.names)
                self.names.append(name)
                self.heard.append(0)
            self.heard[at] += 1
            self.artist.append(at)
            self.plays.append(plays)
        if seen:
            self.starts.append(len(self.artist))

    @property
    def count(self) -> int:
        return len(self.starts) - 1


def draw(who: Listeners, *, fewest: int = FEWEST, dimensions: int = DIMENSIONS) -> Dict[str, Any]:
    """the map: artists the same people play lie close together"""
    import numpy as np
    import scipy.sparse as sp
    from scipy.sparse.linalg import svds

    heard = np.frombuffer(who.heard, dtype=np.int64)
    kept = np.flatnonzero(heard >= fewest)
    kept = kept[np.argsort(-heard[kept], kind="stable")]     # best known first
    if len(kept) <= dimensions or who.count <= dimensions:
        raise SystemExit(f"too little to draw a map from: {len(kept)} artists, {who.count} listeners")
    grid = sp.csr_matrix((np.log1p(np.frombuffer(who.plays, dtype=np.float32)),
                          np.frombuffer(who.artist, dtype=np.int32), np.frombuffer(who.starts, dtype=np.int64)),
                         shape=(who.count, len(who.names)), dtype=np.float32)[:, kept]
    # an artist everybody plays says little about anybody's taste
    grid = grid @ sp.diags(np.log(who.count / heard[kept]).astype(np.float32))
    length = np.sqrt(np.asarray(grid.multiply(grid).sum(axis=1)).ravel())
    length[length == 0] = 1
    grid = (sp.diags((1 / length).astype(np.float32)) @ grid).tocsr()
    _people, strength, artists = svds(grid, k=dimensions, random_state=7)
    vectors = artists.T * np.sqrt(strength)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-12
    ids = list(who.ids)
    mbids = np.frombuffer(b"".join(bytes.fromhex(ids[i].replace("-", "")) for i in kept), dtype=np.uint8)
    return {"vectors": np.round(vectors * 127).astype(np.int8), "mbids": mbids.reshape(-1, 16),
            "listeners": heard[kept].astype(np.int32),
            "names": np.frombuffer("\n".join(" ".join(who.names[i].split()) for i in kept).encode("utf-8"),
                                   dtype=np.uint8)}


def write(out: Path, parts: Dict[str, Any], *, dump: str, people: int) -> Dict[str, Any]:
    """the map and the small file that says which map is the newest"""
    import numpy as np
    out.mkdir(parents=True, exist_ok=True)
    day = (re.search(r"-(\d{8})-", dump) or [None, datetime.now(timezone.utc).strftime("%Y%m%d")])[1]
    file = out / f"taste-map-v{VERSION}-{day}.npz"
    np.savez_compressed(file, **parts)
    about = {"version": VERSION, "file": file.name, "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
             "size": file.stat().st_size, "artists": int(len(parts["listeners"])), "listeners": people,
             "from": dump.rsplit("/", 1)[-1], "licence": "CC0-1.0",
             "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (out / "taste-map.json").write_text(json.dumps(about, indent=2) + "\n", encoding="utf-8")
    return about


def _opened(source: str) -> Tuple[IO[bytes], Any]:
    if not source.startswith("http"):
        return open(source, "rb"), None
    import requests
    answer = requests.get(source, stream=True, timeout=120, headers=HEADERS)
    answer.raise_for_status()
    return answer.raw, answer


def read(lines: Iterable[bytes], *, say=print) -> Listeners:
    who, began = Listeners(), time.monotonic()
    for n, line in enumerate(lines, 1):
        who.add(line)
        if n % 10_000 == 0:
            say(f"{n:,} listeners, {len(who.names):,} artists, {time.monotonic() - began:.0f}s", flush=True)
    return who


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--dump", help="a statistics dump, a file or an address (the newest one when left out)")
    ap.add_argument("--fewest", type=int, default=FEWEST, help="listeners an artist needs to be on the map")
    ap.add_argument("--newest", action="store_true", help="only say which dump is the newest")
    args = ap.parse_args(argv)
    dump = args.dump
    if not dump:
        import requests
        dump = newest_dump(lambda url: requests.get(url, timeout=60, headers=HEADERS).text)
    if args.newest:
        print(dump)
        return 0
    print("reading", dump, flush=True)
    packed, answer = _opened(dump)
    try:
        who = read(lines_of(packed))
    finally:
        if answer is not None:
            answer.close()       # 17 GB of it aren't needed
        packed.close()
    about = write(args.out, draw(who, fewest=args.fewest), dump=dump, people=who.count)
    print(json.dumps(about, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
