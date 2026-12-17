"""#2823 [Group] tags, #2824 torrent folder named unlike the torrent,
#2825 a cleared torrent still released at its seed goal, #2826 a film named
by its full tmdb title conforms to the naming template."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from core.video import client_download, display_titles, file_ops, organization
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path, monkeypatch):
    import api.video as videoapi
    d = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    monkeypatch.setattr(videoapi, "_video_db", d)
    # the naming checks start a names backfill (network) for films with none kept
    monkeypatch.setattr(display_titles, "maybe_backfill", lambda force=False: False)
    return d


# ── #2823 ───────────────────────────────────────────────────────────────────

def test_a_leading_group_tag_is_not_part_of_the_title():
    from core.video.release_parse import extract_title, titles_match
    name = "[ToonsHub] The Apothecary Diaries S02E06 1080p CR WEB-DL AAC2.0 H.264"
    assert extract_title(name) == "The Apothecary Diaries"
    assert titles_match(name, ["The Apothecary Diaries"])
    assert extract_title("[A] [B] Show.S01E01.1080p") == "Show"
    # a different show behind the tag still doesn't pass
    assert not titles_match("[ToonsHub] Frieren S02E06 1080p", ["The Apothecary Diaries"])


def test_a_film_named_in_brackets_keeps_them():
    from core.video.release_parse import extract_title, titles_match
    assert extract_title("[REC] 2007 1080p BluRay") == "[REC]"
    assert extract_title("[REC] 2 2009 1080p BluRay") == "[REC] 2"
    assert titles_match("[REC] 2 2009 1080p BluRay", ["[REC] 2"], 2009)


def test_the_import_gate_takes_a_group_tagged_episode():
    from core.video.importer import _names_other_title
    dl = {"release_title": "[ToonsHub] The Apothecary Diaries S02E06 1080p WEB-DL",
          "search_ctx": json.dumps({"title": "The Apothecary Diaries", "season": 2, "episode": 6})}
    assert _names_other_title(dl, "[ToonsHub] The Apothecary Diaries S02E06.mkv", None,
                              ["The Apothecary Diaries"]) is None


# ── #2824 ───────────────────────────────────────────────────────────────────

def _finished(save, name, content=None):
    return SimpleNamespace(state="seeding", progress=1.0, save_path=save, name=name,
                           content_path=content, moving=False)


def _layout(tmp_path):
    downloads = tmp_path / "Downloads"
    folder = downloads / "www.UIndex.org    -    The.Amazing.Digital.Circus.S01E01.1080p.WEB.h264-BETTY"
    folder.mkdir(parents=True)
    video = folder / "The.Amazing.Digital.Circus.S01E01.1080p.WEB.h264-BETTY.mkv"
    video.write_bytes(b"v" * 4096)
    # a bigger neighbour in the shared folder must never be picked
    (downloads / "Other.Show.S01E01.mkv").write_bytes(b"n" * 9000)
    return downloads, folder, video


def _dl():
    return {"id": 7, "source": "torrent", "client_ref": "abc", "kind": "show"}


def test_a_folder_named_unlike_the_torrent_is_found_from_the_file_list(tmp_path):
    downloads, folder, video = _layout(tmp_path)
    name = "The.Amazing.Digital.Circus.S01E01.1080p.WEB.h264-BETTY"
    status = _finished("D:\\Downloads", name)   # a client with no content path
    asked = []

    def list_files(source, ref):
        asked.append(ref)
        return [folder.name + "/" + video.name, folder.name + "/sample.mkv"]

    out = client_download.process_client_download(
        _dl(), get_status=lambda s, r: status,
        resolve_path=lambda p: str(downloads) if p == "D:\\Downloads" else p,
        find_video=client_download.find_video_file, list_files=list_files)
    assert out == {"status": "completed", "progress": 100.0, "dest_path": str(video)}
    assert asked == ["abc"]

    # without the file list it waits, as before (the negative check)
    out = client_download.process_client_download(
        _dl(), get_status=lambda s, r: status,
        resolve_path=lambda p: str(downloads) if p == "D:\\Downloads" else p,
        find_video=client_download.find_video_file)
    assert out == {"progress": 100.0}


def test_a_content_path_that_does_not_map_is_found_under_the_save_folder(tmp_path):
    downloads, folder, video = _layout(tmp_path)
    content = "D:\\Downloads\\" + folder.name
    status = _finished("D:\\Downloads", "The.Amazing.Digital.Circus.S01E01", content)

    def resolve(p):   # maps the save folder, not the job's own folder
        return str(downloads) if p == "D:\\Downloads" else p

    out = client_download.process_client_download(
        _dl(), get_status=lambda s, r: status, resolve_path=resolve,
        find_video=client_download.find_video_file)
    assert out["dest_path"] == str(video)


def test_a_content_path_that_fell_back_to_the_shared_folder_never_takes_a_neighbour(tmp_path):
    downloads, folder, video = _layout(tmp_path)
    content = "D:\\Downloads\\" + folder.name
    status = _finished("D:\\Downloads", "x", content)

    def resolve(p):   # a resolver that falls back to the whole download folder
        return str(downloads)

    out = client_download.process_client_download(
        _dl(), get_status=lambda s, r: status, resolve_path=resolve,
        find_video=client_download.find_video_file)
    assert out["dest_path"] == str(video)
    assert "Other.Show" not in out["dest_path"]


def test_qbittorrent_lists_a_torrents_files():
    from core.torrent_clients.qbittorrent import QBittorrentAdapter
    a = QBittorrentAdapter.__new__(QBittorrentAdapter)
    resp = SimpleNamespace(ok=True, json=lambda: [{"name": "Folder/a.mkv"}, {"name": "Folder/b.nfo"}])
    a._call = lambda method, path, **kw: resp if path == "/api/v2/torrents/files" else None
    assert a._list_files_sync("h") == ["Folder/a.mkv", "Folder/b.nfo"]
    a._call = lambda method, path, **kw: None
    assert a._list_files_sync("h") is None


def test_transmission_and_deluge_list_a_torrents_files():
    from core.torrent_clients.deluge import DelugeAdapter
    from core.torrent_clients.transmission import TransmissionAdapter
    t = TransmissionAdapter.__new__(TransmissionAdapter)
    t._rpc = lambda method, args: {"torrents": [{"files": [{"name": "F/a.mkv"}]}]}
    assert t._list_files_sync("h") == ["F/a.mkv"]
    d = DelugeAdapter.__new__(DelugeAdapter)
    d._rpc_sync = lambda method, args: {"files": [{"path": "F/a.mkv"}]}
    assert d._list_files_sync("h") == ["F/a.mkv"]


# ── #2825 ───────────────────────────────────────────────────────────────────

@pytest.fixture()
def sweep_guard(monkeypatch):
    import core.video.seeding as seeding
    monkeypatch.setattr(seeding, "_running", False)
    monkeypatch.setattr(seeding, "_lock", threading.Lock())
    return seeding


def _seeding_row(db, ref):
    did = db.add_video_download({"kind": "show", "source": "torrent", "title": "Show",
                                 "status": "downloading", "target_dir": "/tv", "client_ref": ref})
    db.update_video_download(did, status="completed",
                             completed_at=datetime.now(timezone.utc).isoformat())
    return did


def test_clear_hides_a_seeding_torrent_and_the_sweep_still_removes_it(db, sweep_guard, monkeypatch):
    from core.video.download_config import save
    seeding = sweep_guard
    save(db, {"seed_time_goal_hours": 1})
    did = _seeding_row(db, "h1")
    usenet = db.add_video_download({"kind": "movie", "source": "usenet", "title": "M",
                                    "status": "downloading", "target_dir": "/m", "client_ref": "n1"})
    db.update_video_download(usenet, status="completed")

    assert db.clear_finished_video_downloads(keep_seeding=True) == 2
    assert db.list_video_downloads() == []                    # off the queue
    assert [r["client_ref"] for r in db.torrents_awaiting_seed_release()] == ["h1"]
    assert db.get_video_download(usenet) is None              # nothing to seed: deleted

    removed = []
    status = SimpleNamespace(ratio=0.0, seeding_time=2 * 3600)
    monkeypatch.setattr(seeding, "_status", lambda ref, client_id=None: (status, True))
    monkeypatch.setattr(seeding, "_remove",
                        lambda ref, delete_files, client_id=None: removed.append(ref) or True)
    out = seeding.sweep()
    assert out["released"] == 1 and removed == ["h1"]
    assert db.get_video_download(did) is None                 # done with it: gone for good


def test_clear_without_seed_goals_deletes_as_before(db):
    _seeding_row(db, "h1")
    assert db.clear_finished_video_downloads(keep_seeding=False) == 1
    assert db.torrents_awaiting_seed_release() == []
    _seeding_row(db, "h2")
    assert db.clear_everything_video_downloads(keep_seeding=True) == 1
    assert [r["client_ref"] for r in db.torrents_awaiting_seed_release()] == ["h2"]
    # still followed, so the client adopt / match paths don't take it twice
    assert [r["client_ref"] for r in db.list_video_downloads(include_cleared=True)] == ["h2"]


def test_the_clear_endpoint_keeps_seeding_torrents_only_with_goals_on(db):
    from flask import Flask

    import api.video as videoapi
    from core.video.download_config import save
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    _seeding_row(db, "h1")
    client = app.test_client()
    client.post("/api/video/downloads/clear", json={})
    assert db.torrents_awaiting_seed_release() == []
    save(db, {"seed_time_goal_hours": 1})
    _seeding_row(db, "h2")
    client.post("/api/video/downloads/clear", json={})
    assert [r["client_ref"] for r in db.torrents_awaiting_seed_release()] == ["h2"]


@pytest.mark.parametrize("how", ["hardlink", "copy"])
def test_the_library_copy_survives_the_client_deleting_its_own(tmp_path, how):
    """removing a torrent with its data deletes the client's copy only: a
    hardlinked or copied library file stays"""
    import shutil
    src = tmp_path / "dl" / "Show.S01E01.mkv"
    src.parent.mkdir()
    src.write_bytes(b"x" * 1000)
    lib = tmp_path / "lib" / "Show - S01E01.mkv"
    lib.parent.mkdir()
    if how == "hardlink":
        try:
            os.link(src, lib)
        except OSError:
            pytest.skip("no hardlinks here")
    else:
        shutil.copy2(src, lib)
    shutil.rmtree(src.parent)          # what deleteFiles does to the client's folder
    assert lib.read_bytes() == b"x" * 1000


# ── #2826 ───────────────────────────────────────────────────────────────────

TEMPLATE = "$title ($year)/$title ($year) $quality"


def _thirteen_hours(db, movies, name):
    folder = movies / "13 Hours - The Secret Soldiers of Benghazi (2016)"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"x" * 2048)
    db.upsert_movie("plex", {"server_id": "p13", "title": "13 Hours", "year": 2016, "tmdb_id": 300671,
                             "file": {"relative_path": str(path), "size_bytes": 2048,
                                      "resolution": "2160p", "quality": "Bluray-2160p"}})
    return path


def _keep_names(db):
    conn = db._get_connection()
    display_titles.store(conn, "movie", 300671, {
        "original_name": "13 Hours: The Secret Soldiers of Benghazi",
        "regional": {"US": ["13 Hours: The Secret Soldiers of Benghazi"]}})
    conn.commit()
    conn.close()


@pytest.fixture()
def movies(db, tmp_path):
    m = tmp_path / "Movies"
    m.mkdir()
    db.set_setting("movies_path", str(m))
    organization.save(db, {**organization.default_settings(), "movie_template": TEMPLATE,
                           "colon_replacement": "space_dash_space"})
    return m


def test_a_film_named_by_its_full_tmdb_title_conforms(db, movies):
    path = _thirteen_hours(db, movies, "13 Hours - The Secret Soldiers of Benghazi (2016) Bluray-2160p.mkv")
    settings = organization.load(db)
    # no names kept yet: flagged, as before (the negative check)
    row = db.repair_library_files()[0]
    assert not file_ops.same_path(file_ops.name_check(row, str(path), [str(movies)], settings)["path"],
                                  str(path))
    _keep_names(db)
    row = db.repair_library_files()[0]
    assert row["title"] == "13 Hours"
    check = file_ops.name_check(row, str(path), [str(movies)], settings)
    assert check["why"] is None and file_ops.same_path(check["path"], str(path))
    # the title page reads the same rows
    trow = db.library_title_files("movie", row["item_id"])[0]
    assert file_ops.same_path(file_ops.name_check(trow, str(path), [str(movies)], settings)["path"],
                              str(path))


def test_a_file_named_after_neither_title_is_still_flagged(db, movies):
    path = _thirteen_hours(db, movies, "Some Other Film (2016) Bluray-2160p.mkv")
    _keep_names(db)
    settings = organization.load(db)
    row = db.repair_library_files()[0]
    want = file_ops.name_check(row, str(path), [str(movies)], settings)["path"]
    assert os.path.basename(want) == "13 Hours (2016) Bluray-2160p.mkv"


def test_mass_rename_leaves_a_film_named_by_its_tmdb_title(db, movies, monkeypatch):
    from core.video import mass_rename
    path = _thirteen_hours(db, movies, "13 Hours - The Secret Soldiers of Benghazi (2016) Bluray-2160p.mkv")
    _keep_names(db)
    entries = mass_rename.preview()["entries"]
    assert [e for e in entries if file_ops.same_path(e["current"], str(path))] == []
    # the negative check: a film named after neither title is proposed a rename
    other = _thirteen_hours(db, movies, "Wrong Name (2016) Bluray-2160p.mkv")
    db.upsert_movie("plex", {"server_id": "p13", "title": "13 Hours", "year": 2016, "tmdb_id": 300671,
                             "file": {"relative_path": str(other), "size_bytes": 2048,
                                      "resolution": "2160p", "quality": "Bluray-2160p"}})
    entries = mass_rename.preview()["entries"]
    assert any(file_ops.same_path(e["current"], str(other)) for e in entries)


def test_naming_rows_with_no_names_start_a_backfill(monkeypatch):
    started = []
    monkeypatch.setattr(display_titles, "maybe_backfill", lambda force=False: started.append(1) or True)
    assert display_titles.backfill_for_naming([{"scope": "episode", "tmdb_id": 1}]) is False
    assert display_titles.backfill_for_naming([{"scope": "movie", "tmdb_id": 1,
                                                "title_original": "x", "title_regional": None}]) is False
    assert display_titles.backfill_for_naming([{"scope": "movie", "tmdb_id": 1,
                                                "title_original": None, "title_regional": None}]) is True
    assert started == [1]
