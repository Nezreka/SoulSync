"""#2755: a pack that landed in Needs a hand ('The pack held 12 episodes but
none could be imported') could only be placed one file at a time, forcing a
season and an episode. it can now be placed whole: every file in the pack's
folder is matched to its episode by its name, under the show you picked."""

from __future__ import annotations

import json

import pytest
from flask import Flask

import api.video as videoapi
from core.video import organization
from database.video_database import VideoDatabase

VOX = "The.Legend.of.Vox.Machina.S01E%02d.MULTi.VF2.1080p.WEB.H265-FW.mkv"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    tv = tmp_path / "TV"
    tv.mkdir()
    db.set_setting("tv_path", str(tv))
    organization.save(db, {"verify_with_ffprobe": False})
    pack = tmp_path / "dl" / "The.Legend.of.Vox.Machina.S01.MULTi.1080p.WEB.H265-FW"
    pack.mkdir(parents=True)
    for n in (1, 2, 3):
        (pack / (VOX % n)).write_bytes(b"x" * 4096)
    (pack / "sample.mkv").write_bytes(b"x" * 10)
    # the files are small: the episode floor is for real downloads
    import core.video.season_pack as sp
    monkeypatch.setattr(sp, "MIN_EPISODE_BYTES", 1024)
    import core.video.client_download as cdl
    monkeypatch.setattr(cdl, "current_job_dir", lambda row: str(pack))
    # the placement's background work runs inline, or is held (double post)
    import api.video.manual_import as mi
    held: list = []
    monkeypatch.setattr(mi, "_RUNNER", lambda work: work())
    dl_id = db.add_video_download({
        "kind": "show", "title": "The Legend of Vox Machina", "release_title": pack.name,
        "source": "torrent", "username": "idx", "filename": pack.name, "client_ref": "abc",
        "size_bytes": 3 * 4096, "target_dir": str(tv), "status": "import_failed",
        "search_ctx": json.dumps({"scope": "season", "season": 1,
                                  "title": "The Legend of Vox Machina",
                                  "titles": ["The Legend of Vox Machina"]}),
    })
    db.update_video_download(dl_id, dest_path=str(pack / (VOX % 2)),
                             error="The pack held 3 episodes but none could be imported")
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    try:
        yield {"client": app.test_client(), "db": db, "dl_id": dl_id, "tv": tv,
               "mi": mi, "held": held, "monkeypatch": monkeypatch}
    finally:
        videoapi._video_db = None


def test_a_failed_pack_says_it_is_one(env):
    items = env["client"].get("/api/video/import/failed").get_json()["items"]
    assert items[0]["is_pack"] is True


def test_placing_the_whole_pack_imports_every_episode(env):
    r = env["client"].post("/api/video/import/%d/place" % env["dl_id"], json={
        "scope": "pack", "media_id": 74081, "title": "La Légende de Vox Machina",
        "year": 2022, "season": None})
    assert r.status_code == 202 and r.get_json()["started"]
    st = env["client"].get("/api/video/import/%d/place-pack" % env["dl_id"]).get_json()
    assert st["state"] == "done" and st["success"] and st["imported"] == 3
    files = sorted(p.name for p in env["tv"].rglob("*.mkv"))
    assert len(files) == 3 and all("S01E0" in f for f in files)
    # each episode has its own completed row, the pack row is done
    rows = env["db"].list_video_downloads(limit=50)
    eps = sorted(json.loads(d["search_ctx"]).get("episode") or 0 for d in rows
                 if d["id"] != env["dl_id"])
    assert eps == [1, 2, 3]
    row = env["db"].get_video_download(env["dl_id"])
    assert row["status"] == "completed" and row["title"] == "La Légende de Vox Machina"
    assert env["client"].get("/api/video/import/failed").get_json()["items"] == []


def test_a_season_keeps_to_that_season_and_a_failure_keeps_the_row_as_it_was(env):
    env["client"].post("/api/video/import/%d/place" % env["dl_id"], json={
        "scope": "pack", "media_id": 74081, "title": "Something Else",
        "year": 2022, "season": 2})
    st = env["client"].get("/api/video/import/%d/place-pack" % env["dl_id"]).get_json()
    assert st["state"] == "done" and not st["success"]
    assert list(env["tv"].rglob("*.mkv")) == []
    # back in Needs a hand under its own name, not the one picked
    row = env["db"].get_video_download(env["dl_id"])
    assert row["status"] == "import_failed" and row["title"] == "The Legend of Vox Machina"
    assert json.loads(row["search_ctx"])["scope"] == "season" and row["import_phase"] is None


def test_a_second_post_while_placing_is_refused(env):
    # a reload or a second tab must never import the same files twice
    env["monkeypatch"].setattr(env["mi"], "_RUNNER", env["held"].append)
    body = {"scope": "pack", "media_id": 74081, "title": "The Legend of Vox Machina", "year": 2022}
    url = "/api/video/import/%d/place" % env["dl_id"]
    assert env["client"].post(url, json=body).status_code == 202
    second = env["client"].post(url, json=body)
    assert second.status_code == 409
    assert env["db"].get_video_download(env["dl_id"])["status"] == "importing"
    # the monitor leaves a row being placed alone
    from core.video import download_monitor as mon
    assert env["dl_id"] in mon.hand_placing
    env["held"][0]()
    assert env["db"].get_video_download(env["dl_id"])["status"] == "completed"
    assert len(list(env["tv"].rglob("*.mkv"))) == 3


def test_a_placement_cut_off_by_a_restart_goes_back_to_needs_a_hand(env):
    from core.video import download_monitor as mon
    assert env["db"].claim_import_failed_for_placing(env["dl_id"])
    assert not env["db"].claim_import_failed_for_placing(env["dl_id"])
    mon._release_stranded_placements(env["db"], [env["db"].get_video_download(env["dl_id"])])
    row = env["db"].get_video_download(env["dl_id"])
    assert row["status"] == "import_failed" and "interrupted" in row["error"]


def test_a_single_episode_row_is_not_a_pack(env):
    env["db"].update_video_download(env["dl_id"], search_ctx=json.dumps(
        {"scope": "episode", "season": 1, "episode": 2}))
    r = env["client"].post("/api/video/import/%d/place" % env["dl_id"], json={
        "scope": "pack", "media_id": 74081, "title": "The Legend of Vox Machina"})
    assert r.status_code == 400
