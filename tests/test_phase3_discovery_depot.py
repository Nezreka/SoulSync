"""Phase 3 tests: MetaSync Depot Jump-Start, CC0 Taste-Map & Fresh-Releases Pack,
and Multi-Archetype Editorial Explore."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import metasync_depot as depot
from core.discovery import editorial_explore, fresh_releases_pack, taste_map
from scripts.build_cc0_taste_map import build_packs, quantize_vector_int8


class _TempDB:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            yield conn
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 3.2 MetaSync Depot Jump-Start & Local Search
# ---------------------------------------------------------------------------

def test_depot_lookup_and_local_search(tmp_path):
    db = _TempDB(tmp_path / "depot.db")
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    record = {
        "subject": "soul_art_boards",
        "kind": "artist",
        "found": True,
        "name": "Boards of Canada",
        "version": 1,
        "fields": {
            "genres": {
                "values": [
                    {
                        "value": ["idm", "ambient", "downtempo"],
                        "tier": depot.TIER_STRONG,
                        "support": depot.BUCKET_FLOOR,
                        "verified_at": now.isoformat(),
                    }
                ]
            },
            "artist_mbid": {
                "values": [
                    {
                        "value": "69158f97-4c07-4c4e-baf8-4e4ab1ed666e",
                        "tier": depot.TIER_PLAUSIBLE,
                        "support": depot.BUCKET_NONE,
                    }
                ]
            },
        },
    }
    assert depot.store_record(db, record, now=now)

    # Non-blocking entity lookup preserves provenance & strong flags
    entity = depot.lookup_depot_entity(db, "soul_art_boards", now=now)
    assert entity["found"] is True
    assert entity["source"] == "metasync_depot"
    assert entity["labelled_candidate"] is True
    assert entity["name"] == "Boards of Canada"
    assert entity["strong_field_count"] == 1
    assert entity["fields"]["genres"][0]["promotable_strong"] is True
    assert entity["fields"]["artist_mbid"][0]["network_reflected"] is True

    # Missing subject returns found=False and does not crash or block
    miss = depot.lookup_depot_entity(db, "soul_art_unknown", queue_on_miss=False, now=now)
    assert miss["found"] is False
    assert miss["labelled_candidate"] is True

    # Local search matches by name and by genre candidate value
    by_name = depot.search_depot_local(db, "Boards", kind="artist", now=now)
    assert len(by_name) == 1
    assert by_name[0]["subject"] == "soul_art_boards"
    assert by_name[0]["source"] == "metasync_depot"

    by_genre = depot.search_depot_local(db, "downtempo", now=now)
    assert len(by_genre) == 1
    assert by_genre[0]["subject"] == "soul_art_boards"

    # Invalidated entries are excluded from search & lookup
    depot.apply_invalidation(db, {"kind": "subjects", "subjects": ["soul_art_boards"]}, now=now)
    assert depot.search_depot_local(db, "Boards", now=now) == []
    assert depot.lookup_depot_entity(db, "soul_art_boards", queue_on_miss=False, now=now)["found"] is False


# ---------------------------------------------------------------------------
# 3.3 CC0 Static Pack Builder, Taste-Map Recommender & Fresh Releases Pack
# ---------------------------------------------------------------------------

def test_cc0_pack_builder_and_offline_taste_map(tmp_path):
    artists = [
        {"mbid": "a1", "name": "Aphex Twin", "genres": ["idm", "ambient", "electronic"], "listeners": 500000, "vector": [1.0, 0.2, 0.0, 0.0]},
        {"mbid": "a2", "name": "Autechre", "genres": ["idm", "electronic"], "listeners": 200000, "vector": [0.95, 0.3, 0.0, 0.0]},
        {"mbid": "a3", "name": "Boards of Canada", "genres": ["idm", "downtempo", "ambient"], "listeners": 350000, "vector": [0.9, 0.4, 0.1, 0.0]},
        {"mbid": "a4", "name": "Sleep", "genres": ["doom metal", "metal"], "listeners": 120000, "vector": [0.0, 0.0, 1.0, 0.2]},
        {"mbid": "a5", "name": "Unknown Underground", "genres": ["idm", "ambient"], "listeners": 1500, "vector": [0.92, 0.35, 0.0, 0.0]},
    ]
    releases = [
        {"release_group_mbid": "rg1", "title": "Syro II", "artist_name": "Aphex Twin", "artist_mbid": "a1", "release_date": "2026-06-10", "primary_type": "Album", "genres": ["idm"]},
        {"release_group_mbid": "rg2", "title": "Old Archive", "artist_name": "Sleep", "artist_mbid": "a4", "release_date": "2025-01-01", "primary_type": "Album", "genres": ["metal"]},
    ]
    manifest = build_packs(tmp_path, artists_input=artists, releases_input=releases, dimensions=4)
    assert manifest["license"] == "CC0-1.0"
    assert (tmp_path / "taste-map-v1.json.gz").exists()
    assert (tmp_path / "fresh-releases-v1.json.gz").exists()

    idx = taste_map.TasteMapIndex.load_file(tmp_path / "taste-map-v1.json.gz")
    assert idx.license_name == "CC0-1.0"
    assert idx.dimensions == 4

    recs = idx.recommend_artists([{"mbid": "a1", "plays": 40, "recent_plays": 8}], limit=3)
    assert len(recs) == 3
    rec_ids = [r["mbid"] for r in recs]
    assert "a1" not in rec_ids
    assert "a4" not in rec_ids  # orthogonal doom metal should not rank above IDM peers
    assert idx.obscurity_percentile("a5") > idx.obscurity_percentile("a1")

    lifts = idx.genre_lift({"idm": 0.6, "metal": 0.05})
    assert lifts[0]["genre"] == "idm"
    assert lifts[0]["lift"] > 0

    # Fresh releases pack ±90d window query
    fpack = fresh_releases_pack.FreshReleasesPack.load_file(tmp_path / "fresh-releases-v1.json.gz")
    hits = fpack.query_releases(today=date(2026, 6, 1), days_back=90, days_ahead=90, artist_mbids=["a1"])
    assert len(hits) == 1
    assert hits[0]["title"] == "Syro II"
    assert hits[0]["upcoming"] is True


def test_sync_cc0_pack_verifies_sha256_and_etag(tmp_path):
    raw_bytes = b'{"version":1,"license":"CC0-1.0","dimensions":2,"artists":{}}'
    sha = hashlib.sha256(raw_bytes).hexdigest()
    manifest_payload = {
        "packs": {
            "taste_map": {
                "url": "https://example.invalid/taste-map-v1.json.gz",
                "sha256": sha,
                "license": "CC0-1.0",
            }
        }
    }

    def fake_get(url, headers=None, timeout=None):
        if url.endswith("manifest.json"):
            if headers and headers.get("If-None-Match") == '"etag-1"':
                return SimpleNamespace(status_code=304, headers={})
            return SimpleNamespace(
                status_code=200,
                headers={"ETag": '"etag-1"'},
                json=lambda: manifest_payload,
            )
        return SimpleNamespace(status_code=200, content=raw_bytes, headers={})

    res1 = taste_map.sync_cc0_pack(tmp_path, "https://example.invalid/manifest.json", http_get=fake_get)
    assert res1["status"] == "updated"
    assert res1["sha256"] == sha

    # Force=False within interval returns fresh without hitting HTTP
    res2 = taste_map.sync_cc0_pack(tmp_path, "https://example.invalid/manifest.json", http_get=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not fetch")))
    assert res2["status"] == "fresh"

    # Bad SHA-256 fails closed
    bad_manifest = {"packs": {"taste_map": {"url": "https://example.invalid/pack", "sha256": "0" * 64}}}
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        taste_map.sync_cc0_pack(
            tmp_path / "bad",
            "https://example.invalid/manifest.json",
            force=True,
            http_get=lambda url, **kw: (
                SimpleNamespace(status_code=200, headers={}, json=lambda: bad_manifest)
                if "manifest" in url
                else SimpleNamespace(status_code=200, content=raw_bytes, headers={})
            ),
        )


def test_quantize_vector_int8_bounds():
    q = quantize_vector_int8([3.0, -4.0, 0.0])
    assert all(-127 <= v <= 127 for v in q)
    assert q[0] > 0 and q[1] < 0 and q[2] == 0


# ---------------------------------------------------------------------------
# 3.4 Multi-Archetype Editorial Explore
# ---------------------------------------------------------------------------

def test_editorial_explore_channels_rings_clock_and_cooldown(tmp_path):
    db = _TempDB(tmp_path / "explore.db")
    assert len(editorial_explore.GENRE_CHANNELS) == 20
    assert set(editorial_explore.ARCHETYPES) == {
        "scene", "city", "label", "producer", "movement", "voices", "craft", "deep-cuts", "era",
    }

    profile_genres = {"idm": 50.0, "electronic": 40.0, "ambient": 30.0, "dub techno": 15.0}
    night_sat = datetime(2026, 6, 6, 23, 30, tzinfo=timezone.utc)  # Saturday night

    feed1 = editorial_explore.get_explore_feed(
        db,
        profile_id="p1",
        profile_genre_weights=profile_genres,
        now=night_sat,
        limit=10,
    )
    assert feed1["clock_bucket"] == "night"
    assert feed1["is_weekend"] is True
    assert len(feed1["channels"]) == 20
    assert len(feed1["cards"]) == 10
    rings_seen = {c["taste_ring"] for c in feed1["cards"]}
    assert "core" in rings_seen
    assert "stretch" in rings_seen  # ring balancing injects a stretch card

    # Second visit 1 hour later: previously shown cards are now in 7-day cooldown
    # so previously unseen cards rise to the top.
    feed2 = editorial_explore.get_explore_feed(
        db,
        profile_id="p1",
        profile_genre_weights=profile_genres,
        now=night_sat + timedelta(hours=1),
        limit=10,
    )
    first_ids = {c["id"] for c in feed1["cards"][:5]}
    second_ids = {c["id"] for c in feed2["cards"][:5]}
    assert first_ids != second_ids

    # Explicit dismissal removes the card from future feeds inside cooldown
    victim = feed2["cards"][0]["id"]
    editorial_explore.record_impressions(db, "p1", [victim], dismissed=True, now=night_sat + timedelta(hours=2))
    feed3 = editorial_explore.get_explore_feed(
        db,
        profile_id="p1",
        profile_genre_weights=profile_genres,
        now=night_sat + timedelta(hours=3),
        record_shown=False,
        limit=27,
    )
    assert all(c["id"] != victim for c in feed3["cards"])
