"""Route tests for P2 Games wishlist and downloads endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
from flask import Flask

import api.games as gamesapi
from core.games.acquisition import GamesAcquisition
from core.games.search import GameSearchCandidate
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for


def _complete_setup(c, tmp_path: Path) -> None:
    resp = c.post("/api/games/settings", json={
        "igdb_client_id": "twitch-id",
        "igdb_client_secret": "twitch-secret",
        "screenscraper_user": "ss-user",
        "screenscraper_password": "ss-pass",
        "library_folder": str(tmp_path / "library"),
    })
    assert resp.status_code == 200
    assert resp.get_json()["ready"] is True


@pytest.fixture()
def client(tmp_path: Path, library: GamesLibrary):
    lib = GamesLibrary(str(library.db.database_path), art_cache_dir=tmp_path / "art")
    lib._acquisition = GamesAcquisition(
        lib.db,
        lib.settings,
        prowlarr_searcher=lambda q, s, sources=None: (
            [
                GameSearchCandidate(
                    source="torrent",
                    release_title="Alpha Quest (USA) SNES",
                    ref_key="torrent:alpha",
                    download_url="https://prowlarr.local/download?apikey=SECRET_KEY_123",
                    seeders=10,
                )
            ],
            [],
        ),
        soulseek_searcher=lambda q, s: ([], []),
        torrent_grabber=lambda c: {"ok": True, "client_ref": "ref-alpha", "client_id": "default"},
        torrent_remover=lambda ref, *, delete_files, client_id=None: True,
    )
    gamesapi._games_library = lib
    app = Flask(__name__)
    app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
    yield app.test_client(), lib
    gamesapi._games_library = None


def test_p2_routes_enforce_setup_gate(client) -> None:
    c, _lib = client
    assert c.get("/api/games/wishlist").status_code == 409
    assert c.get("/api/games/downloads").status_code == 409
    assert c.post("/api/games/wishlist", json={"game_id": 1}).status_code == 409


def test_wishlist_crud_and_search_routes_never_leak_paths_or_indexer_urls(
    client, tmp_path: Path
) -> None:
    c, lib = client
    _complete_setup(c, tmp_path)
    alpha = next(g for g in lib.db.list_games() if g["name"] == "Alpha Quest (USA)")

    # Add to wishlist with search_now=True.
    added = c.post("/api/games/wishlist", json={
        "game_id": alpha["id"],
        "region_preference": "USA,World",
        "search_now": True,
    })
    assert added.status_code == 201
    raw_text = added.get_data(as_text=True)
    assert "SECRET_KEY_123" not in raw_text
    assert str(tmp_path) not in raw_text

    body = added.get_json()
    wish_id = body["item"]["id"]
    assert body["search"]["outcome"] == "grabbed"
    dl_id = body["search"]["download"]["id"]

    # Verify and file the download, then inspect /api/games/downloads projection.
    dl_file = tmp_path / "dl" / "Alpha Quest (USA).sfc"
    dl_file.parent.mkdir(parents=True)
    dl_file.write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    lib.acquisition.verify_and_file_download(dl_id, dl_file)

    dls_resp = c.get("/api/games/downloads")
    assert dls_resp.status_code == 200
    dls_text = dls_resp.get_data(as_text=True)
    # Zero server paths and zero raw download URLs leaked!
    assert str(tmp_path) not in dls_text
    assert "SECRET_KEY_123" not in dls_text
    dls = dls_resp.get_json()
    assert len(dls["downloads"]) == 1
    assert dls["downloads"][0]["filed_filename"] == "Alpha Quest (USA).sfc"
    assert dls["downloads"][0]["status"] == "completed"
    assert dls["counts"]["verifications_passed"] == 1
    assert any(j["job_type"] == "hash_verification" and j["status"] == "passed" for j in dls["jobs"])

    # Patch monitored / region_preference.
    patched = c.patch(f"/api/games/wishlist/{wish_id}", json={
        "monitored": False,
        "region_preference": "Europe",
    })
    assert patched.status_code == 200
    assert patched.get_json()["item"]["monitored"] is False
    assert patched.get_json()["item"]["region_preference"] == "Europe"

    # Delete wishlist entry.
    deleted = c.delete(f"/api/games/wishlist/{wish_id}")
    assert deleted.status_code == 200
    assert c.get("/api/games/wishlist").get_json()["items"] == []


def test_acquisition_settings_round_trip(client, tmp_path: Path) -> None:
    c, _lib = client
    _complete_setup(c, tmp_path)
    resp = c.post("/api/games/settings", json={
        "region_preference_order": "Europe,USA",
        "organization_template": "$system/$region/$rom",
        "disc_format_preference": "iso",
        "seed_ratio_goal": 1.5,
        "seed_time_goal_hours": 48,
        "seed_remove_data": False,
        "auto_clear_extracted_sets": False,
    })
    assert resp.status_code == 200
    acq_cfg = resp.get_json()["acquisition"]
    assert acq_cfg["region_preference_order"] == "Europe,USA"
    assert acq_cfg["organization_template"] == "$system/$region/$rom"
    assert acq_cfg["disc_format_preference"] == "iso"
    assert acq_cfg["seed_ratio_goal"] == 1.5
    assert acq_cfg["seed_time_goal_hours"] == 48
    assert acq_cfg["seed_remove_data"] is False
    assert acq_cfg["auto_clear_extracted_sets"] is False


def test_downloads_list_pages_with_totals_from_the_server(client, tmp_path: Path, monkeypatch) -> None:
    """hundreds of rows: the page asks for a slice and reads the totals, so a
    section's count is the real one, never the rows that came back"""
    import core.games.download_monitor as monitor

    # the seeded active rows are fakes: no monitor may poll them
    monkeypatch.setattr(monitor, "ensure_started", lambda **_k: None)
    c, lib = client
    _complete_setup(c, tmp_path)
    gid = lib.db.list_games()[0]["id"]
    for i in range(30):
        lib.db.create_download({
            "game_id": gid,
            "system_code": "snes",
            "source": "torrent",
            "release_title": f"Done {i}",
            "status": "completed",
        })
    for status in ("queued", "downloading", "cancelled", "failed"):
        lib.db.create_download({
            "game_id": gid, "system_code": "snes", "source": "torrent",
            "release_title": status, "status": status,
        })
    for i in range(7):
        lib.db.record_download_job(
            job_type="hash_verification", system_code="snes", title=f"h{i}",
            status="passed" if i else "failed",
        )
    lib.db.record_download_job(
        job_type="set_extraction", system_code="snes", title="set", status="running",
    )

    page1 = c.get("/api/games/downloads?limit=10").get_json()
    assert len(page1["downloads"]) == 10
    # the active rows lead page one though they were created after the rest
    # only by id: what's moving is never buried under history
    assert {d["status"] for d in page1["downloads"][:2]} == {"queued", "downloading"}
    assert page1["totals"]["downloads"] == 34
    page4 = c.get("/api/games/downloads?limit=10&offset=30").get_json()
    assert len(page4["downloads"]) == 4
    ids = {d["id"] for d in page1["downloads"]} | {d["id"] for d in page4["downloads"]}
    assert len(ids) == 14  # no overlap between pages

    # a chip's group means every status in it
    active = c.get("/api/games/downloads?status=active&limit=1").get_json()
    assert active["totals"]["downloads"] == 2
    assert len(active["downloads"]) == 1
    failed = c.get("/api/games/downloads?status=failed").get_json()
    assert {d["status"] for d in failed["downloads"]} == {"failed", "cancelled"}
    assert failed["totals"]["downloads"] == 2
    assert c.get("/api/games/downloads?status=completed").get_json()["totals"]["downloads"] == 30

    jobs = c.get(
        "/api/games/downloads?limit=1&job_type=hash_verification&job_limit=3&job_offset=3"
    ).get_json()
    assert len(jobs["jobs"]) == 3
    assert {j["job_type"] for j in jobs["jobs"]} == {"hash_verification"}
    assert jobs["totals"]["jobs"]["hash_verification"] == {"passed": 6, "failed": 1}
    assert jobs["totals"]["jobs"]["set_extraction"] == {"running": 1}
    only_failed = c.get(
        "/api/games/downloads?job_type=hash_verification&job_status=failed"
    ).get_json()
    assert [j["status"] for j in only_failed["jobs"]] == ["failed"]
    # the breaker and the wish attempts still ride along
    assert "guard" in page1 and "wishes" in page1
