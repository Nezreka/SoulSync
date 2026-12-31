"""a small made-up world of music for the map's tests: three scenes of
artists, a library that has some of them, and a taste map that knows them all"""

from __future__ import annotations

import json

import numpy as np

from core.discovery.taste_map import TasteMap
from tests import lib2_seed as seed

METAL = [f"Iron {n}" for n in ("Anvil", "Bell", "Crown", "Dawn", "Ember", "Forge", "Gate", "Hammer", "Isle", "Jaw")]
JAZZ = [f"Blue {n}" for n in ("Alto", "Brass", "Cymbal", "Drum", "Echo", "Flute", "Groove", "Horn", "Ivory", "Key")]
LOFI = [f"Soft {n}" for n in ("Attic", "Blanket", "Candle", "Desk", "Evening", "Fern", "Garden", "Haze", "Ink", "Jar")]
SCENES = {"metal": METAL, "jazz": JAZZ, "lo-fi": LOFI}


def mbid(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-{n:012x}"


def chart() -> TasteMap:
    """everybody of one scene close together, the scenes far apart"""
    names = [n for group in zip(*SCENES.values(), strict=True) for n in group]
    rng = np.random.default_rng(3)
    vectors = np.zeros((len(names), 16), dtype=np.int8)
    for i, name in enumerate(names):
        axis = next(a for a, group in enumerate(SCENES.values()) if name in group)
        vectors[i, axis] = 110
        vectors[i, 4:] = rng.integers(-14, 14, 12)
    return TasteMap(vectors, np.array([list(bytes.fromhex(mbid(i + 1).replace("-", ""))) for i in range(len(names))],
                                      dtype=np.uint8),
                    np.arange(len(names) * 10, 0, -10, dtype=np.int32), names)


def own(conn, name: str, *tags: str, **cols) -> int:
    seed.track(conn, name, f"{name} LP", "Song")
    return seed.artist(conn, name, genres=json.dumps(list(tags)), **cols)


def similar(conn, source: str, *names: str, profile: int = 1, **cols) -> None:
    for rank, name in enumerate(names, 1):
        row = {"source_artist_id": source, "similar_artist_name": name, "similarity_rank": rank, "profile_id": profile,
               **cols}
        conn.execute(f"INSERT INTO similar_artists ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                     list(row.values()))


def watch(conn, name: str, *, profile: int = 1, **cols) -> int:
    row = {"artist_name": name, "profile_id": profile, **cols}
    return int(conn.execute(f"INSERT INTO watchlist_artists ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                            list(row.values())).lastrowid)


def cached(conn, name: str, *tags: str, source: str = "deezer", entity: str = "", image: str = "") -> None:
    conn.execute("INSERT INTO metadata_cache_entities (entity_type, entity_id, source, name, image_url, genres, raw_json) "
                 "VALUES ('artist', ?, ?, ?, ?, ?, '{}')",
                 (entity or name.casefold().replace(" ", "-"), source, name, image, json.dumps(list(tags))))


def library(conn, have: int = 7) -> dict[str, int]:
    """the first seven of each scene, tagged"""
    return {name: own(conn, name, tag, spotify_id=f"sp-{name}")
            for tag, group in SCENES.items() for name in group[:have]}
