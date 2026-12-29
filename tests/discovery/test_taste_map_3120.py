"""the taste map (#3120): drawn from listeners, downloaded, and asked on this
server only"""

import hashlib
import io
import json
import tarfile
import time

import pytest

np = pytest.importorskip("numpy")

from core.discovery import taste_map as T

ROCK = ["Iron Maiden", "Judas Priest", "Saxon", "Megadeth", "Slayer", "Anthrax"]
JAZZ = ["Miles Davis", "John Coltrane", "Bill Evans", "Hank Mobley", "Lee Morgan", "Grant Green"]


def _mbid(n):
    return f"{n:08x}-0000-4000-8000-{n:012x}"


def chart(*groups):
    """a small map: the artists of one group lie together, the groups at right angles"""
    names = [n for g in groups for n in g]
    vectors = np.zeros((len(names), 8), dtype=np.int8)
    at = 0
    for axis, group in enumerate(groups):
        for i in range(len(group)):
            vectors[at] = np.eye(8)[axis] * 120 + np.eye(8)[7] * (i * 4)
            at += 1
    mbids = np.array([list(bytes.fromhex(_mbid(i + 1).replace("-", ""))) for i in range(len(names))], dtype=np.uint8)
    return {"vectors": vectors, "mbids": mbids, "listeners": np.arange(len(names), 0, -1, dtype=np.int32),
            "names": np.frombuffer("\n".join(names).encode(), dtype=np.uint8)}


def packed(parts):
    out = io.BytesIO()
    np.savez_compressed(out, **parts)
    return out.getvalue()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "folder", lambda: tmp_path / "discovery")
    T._loaded.clear()
    yield tmp_path / "discovery"
    T._loaded.clear()


def published(data, name="taste-map-v1-20261215.npz", **more):
    about = {"version": 1, "file": name, "sha256": hashlib.sha256(data).hexdigest(), "artists": 12, **more}
    files = {T.RELEASE + T.ABOUT: json.dumps(about).encode(), T.RELEASE + name: data}
    asked = []

    def get(url):
        asked.append(url)
        return files[url]
    return get, asked


def test_who_is_like_whom(home):
    get, asked = published(packed(chart(ROCK, JAZZ)))
    assert T.current() is None and T.like("Saxon") == []
    assert T.update(get) is True
    assert set(T.like("saxon", 5)) == set(ROCK) - {"Saxon"}
    assert T.like("Nobody At All") == []
    assert T.like("written differently", 3, mbid=_mbid(7).upper())[0] in JAZZ
    # the same map isn't fetched twice
    assert T.update(get) is False
    assert asked.count(T.RELEASE + "taste-map-v1-20261215.npz") == 1


def test_every_taste_gets_its_turn_and_says_why(home):
    c = T.TasteMap(*(lambda p: (p["vectors"], p["mbids"], p["listeners"], ROCK + JAZZ))(chart(ROCK, JAZZ)))
    weights = T.weigh(c, [("Miles Davis", 40, 0), ("Iron Maiden", 40, 0), ("Never heard of", 9, 9)])
    picks = c.around(weights, 6)
    assert {p.because for p in picks} == {"Miles Davis", "Iron Maiden"}
    assert all((p.name in JAZZ) == (p.because == "Miles Davis") for p in picks)
    assert "Miles Davis" not in [p.name for p in c.around(weights, 50)]
    # lately counts for more than long ago
    assert T.weigh(c, [("Saxon", 30, 0), ("Slayer", 3, 3)]) and \
        list(T.weigh(c, [("Saxon", 30, 0), ("Slayer", 3, 3)]))[0] == c.find("Slayer")


def test_only_and_leave_out(home):
    p = chart(ROCK, JAZZ)
    c = T.TasteMap(p["vectors"], p["mbids"], p["listeners"], ROCK + JAZZ)
    me = {c.find("Miles Davis"): 1.0}
    assert "Bill Evans" not in [x.name for x in c.around(me, 9, leave_out=[c.find("Bill Evans")])]
    assert [x.name for x in c.around(me, 9, only=[c.find("Lee Morgan"), c.find("Saxon")])][0] == "Lee Morgan"
    assert c.fit(me, [c.find(n) for n in JAZZ[1:]]) > 0.9 > 0.2 > c.fit(me, [c.find(n) for n in ROCK])


def test_a_damaged_or_strange_file_never_replaces_the_map(home):
    good = packed(chart(ROCK, JAZZ))
    T.update(published(good)[0])
    get, _asked = published(good, "taste-map-v1-20270115.npz", sha256="0" * 64)
    with pytest.raises(ValueError):
        T.update(get)
    for bad in (_named(good, "taste-map-v2-20270115.npz", version=2), _named(good, "../../evil.npz"),
                _named(good, "evil.exe")):
        with pytest.raises(ValueError):
            T.update(bad)
    with pytest.raises(Exception):
        T.update(published(b"not a map", "taste-map-v1-20270115.npz")[0])
    assert T.current() is not None and T.like("Saxon")


def _named(data, name, version=1):
    about = {"version": version, "file": name, "sha256": hashlib.sha256(data).hexdigest()}
    return lambda url: json.dumps(about).encode() if url.endswith(".json") else data


def test_a_newer_map_takes_over_and_the_old_file_goes(home):
    T.update(published(packed(chart(ROCK)))[0])
    assert T.like("Miles Davis") == []
    T.update(published(packed(chart(ROCK, JAZZ)), "taste-map-v1-20270115.npz")[0])
    assert T.like("Miles Davis")
    assert [f.name for f in home.glob("*.npz")] == ["taste-map-v1-20270115.npz"]


def test_it_looks_once_a_week_and_sooner_when_nothing_answered(home, monkeypatch):
    monkeypatch.setattr(T, "ONLINE", True)
    calls = []

    def update():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("offline")
    monkeypatch.setattr(T, "update", update)

    def look():
        started = T.keep_fresh()
        end = time.monotonic() + 5
        while T._checking[0] and time.monotonic() < end:
            time.sleep(0.01)
        return started
    assert look() is True and look() is False
    after = float((home / "taste-map.checked").read_text()) - time.time()
    assert after < T.AGAIN_AFTER_S + 5
    (home / "taste-map.checked").write_text("0")
    assert look() is True
    assert float((home / "taste-map.checked").read_text()) - time.time() > T.CHECK_EVERY_S - 5
    assert len(calls) == 2


def test_a_mix_and_the_similar_artists_ask_the_map_first(home, monkeypatch):
    from core.metadata import similar_artists as S
    T.update(published(packed(chart(ROCK + [f"Metal band {n}" for n in range(30)], JAZZ)))[0])

    def boom(*a, **k):
        raise AssertionError("a service was asked")
    monkeypatch.setattr("core.lastfm_client.LastFMClient", boom)
    monkeypatch.setattr(S.metadata_registry, "get_client_for_source", boom)
    found = S._fallback_similar_artist_names("Saxon", {})
    assert len(found) >= 20 and "Saxon" not in found


# ── drawing it ───────────────────────────────────────────────────────────

def _dump(tmp_path, listeners):
    zstandard = pytest.importorskip("zstandard")
    lines = b"".join(json.dumps(row).encode() + b"\n" for row in listeners)
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for name, body in (("dump/TIMESTAMP", b"2026"), ("dump/lbdump/statistics/artists_all_time.jsonl", lines)):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    file = tmp_path / "listenbrainz-statistics-dump-20261215-000003.tar.zst"
    file.write_bytes(zstandard.ZstdCompressor().compress(raw.getvalue()))
    return file


def test_the_map_is_drawn_from_who_plays_whom(tmp_path, home):
    pytest.importorskip("scipy")
    import random

    from scripts import build_taste_map as B
    rng = random.Random(3)
    metal, jazz = [f"Metal {n}" for n in range(60)], [f"Jazz {n}" for n in range(60)]
    ids = {n: _mbid(i + 1) for i, n in enumerate(metal + jazz + ["Hardly known"])}
    people = [{"user_id": i, "data": [{"listen_count": rng.randint(1, 90), "artist_name": n, "artist_mbid": ids[n]}
                                      for n in rng.sample(metal if i % 2 else jazz, 25)]} for i in range(200)]
    people[0]["data"].append({"listen_count": 5, "artist_name": "Hardly known", "artist_mbid": ids["Hardly known"]})
    people[1]["data"].append({"listen_count": 5, "artist_name": "No id", "artist_mbid": None})
    B.main(["--out", str(tmp_path / "out"), "--dump", str(_dump(tmp_path, people)), "--fewest", "10"])
    about = json.loads((tmp_path / "out" / "taste-map.json").read_text())
    assert about["artists"] == 120 and about["listeners"] == 200 and about["licence"] == "CC0-1.0"
    c = T.TasteMap.load(tmp_path / "out" / about["file"])
    assert c.find("Hardly known") is None and c.mbid(c.find("Jazz 3")) == ids["Jazz 3"]
    near = [p.name for p in c.around({c.find("Jazz 3"): 1.0}, 10)]
    assert all(n.startswith("Jazz") for n in near)
    # nothing about a listener is in it
    with np.load(tmp_path / "out" / about["file"]) as parts:
        assert set(parts.files) == {"vectors", "mbids", "listeners", "names"}


def test_a_shared_name_is_never_suggested_for_the_wrong_one(home):
    """there's a metal band called Voyager and a synthwave one. a suggestion goes
    on by name, so the lesser known one would play the other one's songs"""
    p = chart(ROCK, JAZZ)
    names = ["Saxon" if n == "Lee Morgan" else n for n in ROCK + JAZZ]
    c = T.TasteMap(p["vectors"], p["mbids"], p["listeners"], names)
    got = [x.name for x in c.around({c.find("Miles Davis"): 1.0}, 10)]
    assert "Bill Evans" in got and "Saxon" not in got
    assert c.find("Saxon") == ROCK.index("Saxon")


def test_a_guest_on_one_song_is_no_neighbour(home):
    """everybody who heard the guest heard the star, so they lie closest of all"""
    vectors = np.array([[100, 0, 0], [100, 4, 0], [100, 30, 0], [0, 0, 100]], dtype=np.int8)
    mbids = np.arange(64, dtype=np.uint8).reshape(4, 16)
    c = T.TasteMap(vectors, mbids, np.array([20000, 300, 15000, 9000][:4]), ["Star", "Guest", "Peer", "Other"])
    assert [x.name for x in c.around({0: 1.0}, 2)] == ["Peer", "Guest"]
