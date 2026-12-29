"""SoulEden deterministic world, strict-offline proxy & crash-consistency sweep tests."""

from __future__ import annotations

import urllib.error
import urllib.request

import pytest

from tests.souleden.crash_sweep import (
    CRASH_POINTS,
    SimulatedCrashError,
    atomic_import_with_crash_point,
    recover_after_crash,
)
from tests.souleden.world import SoulEdenWorld, StrictStubHTTPServer


def test_souleden_strict_stub_proxy_hard_502s_unexpected_routes():
    stub = StrictStubHTTPServer({
        "/musicbrainz/release/rg-1": (200, {"id": "rg-1", "title": "Deterministic Album"}),
    })
    base = stub.start()
    try:
        with urllib.request.urlopen(f"{base}/musicbrainz/release/rg-1", timeout=5) as resp:
            assert resp.status == 200
            assert b"Deterministic Album" in resp.read()

        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{base}/unexpected/live-internet-leak", timeout=5)
        assert exc_info.value.code == 502
        assert "/unexpected/live-internet-leak" in stub.unexpected_requests
    finally:
        stub.stop()


@pytest.mark.parametrize("crash_point", CRASH_POINTS)
def test_souleden_crash_point_sweep_maintains_zero_orphans(tmp_path, crash_point):
    world = SoulEdenWorld(tmp_path / f"world_{crash_point}", seed=42)
    seeded = world.seed_catalog(artist_count=2, albums_per_artist=1, tracks_per_album=3)
    assert len(seeded) == 6
    assert world.audit_consistency()["consistent"] is True

    src = tmp_path / f"incoming_{crash_point}.flac"
    src.write_bytes(b"fLaC-NEW-IMPORT")

    with pytest.raises(SimulatedCrashError):
        atomic_import_with_crash_point(
            world,
            source_file=src,
            artist_id=1,
            album_id=1,
            title="Crash Test Track",
            track_number=99,
            crash_at=crash_point,
        )

    recover_after_crash(world)
    audit = world.audit_consistency()
    assert audit["consistent"] is True, f"Inconsistency after {crash_point}: {audit}"
    assert audit["orphans_on_disk"] == []
    assert audit["missing_on_disk"] == []
    expected_count = 7 if crash_point == "after_db_commit" else 6
    assert audit["db_count"] == expected_count
    assert audit["disk_count"] == expected_count
