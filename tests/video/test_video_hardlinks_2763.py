"""#2763: a torrent hardlink that can't be made is never silent.

In Docker the download folder and the library are usually two volume mounts,
and a hardlink between them fails with EXDEV even on one physical disk. The
import copies then (right, but the disk holds the film twice), and it used to
say so only in an info log line. Now the failure is logged once per pair of
mounts, kept for the settings row and the health check, the download row
says how the file went in, and a real link test is one button away.
"""

from __future__ import annotations

import errno
import json
import os

import pytest

from core.video import hardlinks, importer
from tests.test_video_importer import FakeFS, _movie_dl


@pytest.fixture(autouse=True)
def _fresh():
    hardlinks._reset_for_tests()
    yield
    hardlinks._reset_for_tests()


class LinkFS(FakeFS):
    def __init__(self, fail=None):
        super().__init__()
        self.linked = []
        self.fail = fail

    def link(self, src, dst):
        if self.fail:
            raise self.fail
        self.linked.append((src, dst))


def _torrent():
    return _movie_dl("The Matrix 1999 1080p BluRay", source="torrent")


def _exdev():
    return OSError(errno.EXDEV, "Invalid cross-device link")


# ── the import says how the file went in ─────────────────────────────────────

def test_a_failed_link_is_copied_and_the_row_says_why(monkeypatch):
    monkeypatch.setattr(hardlinks, "mount_of", lambda p, mounts=None: "/downloads" if str(p).startswith("/dl") else "/library")
    fs = LinkFS(fail=_exdev())
    patch = importer.run_import(_torrent(), "/dl/x/matrix.mkv", fs=fs)
    assert patch["status"] == "completed" and fs.copied
    note = json.loads(patch["import_note"])
    assert note["transfer"] == "copy"
    assert "different mounts" in note["transfer_note"]
    assert "Mount a common parent folder into the container" in note["transfer_note"]
    assert patch["_hardlink"]["ok"] is False and patch["_hardlink"]["errno"] == errno.EXDEV


def test_a_made_link_says_hardlinked():
    fs = LinkFS()
    patch = importer.run_import(_torrent(), "/dl/x/matrix.mkv", fs=fs)
    note = json.loads(patch["import_note"])
    assert note["transfer"] == "hardlink" and "share one file" in note["transfer_note"]
    assert patch["_hardlink"]["ok"] is True


@pytest.mark.parametrize("settings,how", [(None, "copy"), ({"transfer_mode": "move"}, "move")])
def test_a_usenet_import_says_copied_or_moved(settings, how):
    patch = importer.run_import(_movie_dl("The Matrix 1999 1080p BluRay"), "/dl/x/matrix.mkv",
                                fs=LinkFS(), settings=settings)
    assert json.loads(patch["import_note"])["transfer"] == how
    assert patch["_hardlink"] is None


def test_hardlinks_off_says_so():
    patch = importer.run_import(_torrent(), "/dl/x/matrix.mkv", fs=LinkFS(),
                                settings={"torrent_hardlinks": False})
    note = json.loads(patch["import_note"])
    assert note["transfer"] == "copy" and "hardlinks are off" in note["transfer_note"]


# ── logged once per pair of mounts, kept for the settings row ────────────────

def test_the_failure_is_warned_once_per_mount_pair(monkeypatch):
    warned = []
    monkeypatch.setattr(hardlinks.logger, "warning", lambda *a, **k: warned.append(a))
    monkeypatch.setattr(hardlinks, "mount_of",
                        lambda p, mounts=None: "/downloads" if str(p).startswith("/dl") else "/library")
    for _ in range(3):
        hardlinks.note_result("/dl/a/x.mkv", "/lib/X/x.mkv", False, _exdev())
    assert len(warned) == 1
    monkeypatch.setattr(hardlinks, "mount_of",
                        lambda p, mounts=None: "/other" if str(p).startswith("/dl") else "/library")
    hardlinks.note_result("/dl/a/x.mkv", "/lib/X/x.mkv", False, _exdev())
    assert len(warned) == 2


class _SettingsDB:
    def __init__(self):
        self.s = {}

    def set_setting(self, k, v):
        self.s[k] = v

    def get_setting(self, k):
        return self.s.get(k)


def test_the_outcome_is_kept_and_read_back_after_a_restart():
    db = _SettingsDB()
    info = hardlinks.note_result("/dl/a/x.mkv", "/lib/X/x.mkv", False, _exdev())
    hardlinks.remember(db, info)
    hardlinks._reset_for_tests()          # a restart: only the database remembers
    last = hardlinks.last_result(db)
    assert last["ok"] is False and "Hardlinks aren't possible here" in last["message"]


def test_the_organizer_keeps_the_outcome(monkeypatch):
    """the monitor's organizer hands the import's link outcome to the db"""
    import inspect
    from core.video import download_monitor
    src = inspect.getsource(download_monitor._make_organizer)
    assert 'remember(db, patch.get("_hardlink"))' in src


# ── the mount reading ────────────────────────────────────────────────────────

def test_mount_of_reads_bind_mounts_from_mountinfo(tmp_path):
    info = tmp_path / "mountinfo"
    info.write_text(
        "22 1 8:1 / / rw - ext4 /dev/sda1 rw\n"
        "30 22 8:2 /data/torrents /downloads rw - ext4 /dev/sdb1 rw\n"
        "31 22 8:2 /data/media /library\\040files rw - ext4 /dev/sdb1 rw\n")
    mounts = hardlinks.mount_points(str(info))
    assert mounts == ["/", "/downloads", "/library files"]
    assert hardlinks.mount_of("/downloads/complete/x.mkv", mounts) == "/downloads"
    assert hardlinks.mount_of("/library files/Movies", mounts) == "/library files"
    assert hardlinks.mount_of("/config", mounts) == "/"


def test_the_message_names_both_folders_and_the_fix():
    msg = hardlinks.explain("/downloads/complete/x.mkv", "/library/Movies/X/x.mkv", _exdev(),
                            src_mount="/downloads", dst_mount="/library")
    assert msg.startswith("Hardlinks aren't possible here:")
    assert "/downloads/complete" in msg and "/library/Movies/X" in msg
    assert "Mount a common parent folder into the container." in msg


# ── the Check hardlinks test makes a real link ───────────────────────────────

def test_check_makes_a_real_link_and_cleans_up(tmp_path):
    dl, lib = tmp_path / "dl", tmp_path / "lib"
    dl.mkdir()
    lib.mkdir()
    res = hardlinks.check(str(dl), str(lib))
    assert res["ok"] is True and res["message"].startswith("Hardlinks work")
    assert not list(dl.iterdir()) and not list(lib.iterdir())


def test_check_reports_exdev(tmp_path, monkeypatch):
    dl, lib = tmp_path / "dl", tmp_path / "lib"
    dl.mkdir()
    lib.mkdir()

    def no_link(a, b):
        raise _exdev()
    monkeypatch.setattr(hardlinks.os, "link", no_link)
    monkeypatch.setattr(hardlinks, "mount_of",
                        lambda p, mounts=None: "/downloads" if "dl" in str(p) else "/library")
    res = hardlinks.check(str(dl), str(lib))
    assert res["ok"] is False
    assert "different mounts" in res["message"] and str(dl) in res["message"]
    assert not list(dl.iterdir()) and not list(lib.iterdir())


def test_check_a_missing_folder(tmp_path):
    res = hardlinks.check(str(tmp_path / "nope"), str(tmp_path))
    assert res["ok"] is False and "isn't there" in res["message"]


def test_pairs_one_per_mount_pair(tmp_path, monkeypatch):
    dl, movies, tv = tmp_path / "dl", tmp_path / "movies", tmp_path / "tv"
    for d in (dl, movies, tv):
        d.mkdir()
    pairs = hardlinks.pairs_to_check([str(dl), str(dl), None, str(tmp_path / "gone")],
                                     [str(movies), str(tv)])
    # one disk: movies and tv answer the same
    assert pairs == [(str(dl), str(movies))]


def test_check_never_removes_a_file_it_didnt_make(tmp_path, monkeypatch):
    dl, lib = tmp_path / "dl", tmp_path / "lib"
    dl.mkdir()
    lib.mkdir()
    monkeypatch.setattr(hardlinks.secrets, "token_hex", lambda n: "fixed")
    theirs = lib / (hardlinks.PROBE_PREFIX + "fixed")
    theirs.write_bytes(b"not ours")
    res = hardlinks.check(str(dl), str(lib))
    assert res["ok"] is False                     # the link name was taken
    assert theirs.read_bytes() == b"not ours"     # and the file there is kept
    assert not list(dl.iterdir())                 # ours is gone


def test_a_passing_check_clears_the_warning():
    from core.video.health import _hardlink_check
    db = _SettingsDB()
    hardlinks.remember(db, hardlinks.note_result("/dl/a/x.mkv", "/lib/X/x.mkv", False, _exdev()))
    assert _hardlink_check(db, {"torrent_hardlinks": True})["status"] == "warning"
    hardlinks.remember_check(db, {"ok": False, "message": "no"})
    assert _hardlink_check(db, {"torrent_hardlinks": True})["status"] == "warning"
    hardlinks.remember_check(db, {"ok": True, "message": "Hardlinks work: /dl and /lib"})
    assert _hardlink_check(db, {"torrent_hardlinks": True})["status"] == "ok"


def test_a_failing_status_note_never_copies_over_a_made_link(monkeypatch):
    def boom(*a, **k):
        raise OSError("status store down")
    monkeypatch.setattr(hardlinks, "note_result", boom)
    fs = LinkFS()
    patch = importer.run_import(_torrent(), "/dl/x/matrix.mkv", fs=fs)
    assert patch["status"] == "completed"
    assert fs.linked and not fs.copied
    assert json.loads(patch["import_note"])["transfer"] == "hardlink"


# ── health ───────────────────────────────────────────────────────────────────

def test_health_warns_when_the_last_torrent_was_copied():
    from core.video.health import _hardlink_check
    db = _SettingsDB()
    assert _hardlink_check(db, {"torrent_hardlinks": True}) is None     # no torrent yet
    hardlinks.remember(db, hardlinks.note_result("/dl/a/x.mkv", "/lib/X/x.mkv", False, _exdev()))
    hardlinks._reset_for_tests()
    c = _hardlink_check(db, {"torrent_hardlinks": True})
    assert c["status"] == "warning" and "Hardlinks aren't possible here" in c["detail"]
    assert _hardlink_check(db, {"torrent_hardlinks": False}) is None
    hardlinks.remember(db, hardlinks.note_result("/dl/a/x.mkv", "/lib/X/x.mkv", True))
    assert _hardlink_check(db, {"torrent_hardlinks": True})["status"] == "ok"


def test_help_health_titles_and_links_the_finding():
    from core.help import health
    assert health._video_title({"id": "hardlinks", "label": "Torrent hardlinks",
                                "status": "warning"}) == "Torrents are copied, not hardlinked"
    assert health._video_fix("hardlinks")


# ── the routes ───────────────────────────────────────────────────────────────

def test_the_routes_are_admin_only():
    from api.video.access import route_access
    assert route_access("/api/video/organization/hardlinks", "GET")[0] == "admin"
    assert route_access("/api/video/organization/hardlinks/check", "POST")[0] == "admin"


def _client(monkeypatch, db):
    from flask import Flask
    import api.video as video_api
    from api.video import downloads
    monkeypatch.setattr(video_api, "get_video_db", lambda: db)
    monkeypatch.setattr(downloads, "_hardlink_download_dirs", lambda: [])
    # the fake db has no library tables: only the folders a test sets count
    import core.video.library_roots as roots
    monkeypatch.setattr(roots, "additional_paths", lambda d, key: [])
    monkeypatch.setattr(roots, "four_k_path", lambda d, kind: "")
    if roots.custom_library_paths.__module__ == roots.__name__:    # not set by the test
        monkeypatch.setattr(roots, "custom_library_paths", lambda d, kind=None: [])
    app = Flask(__name__)
    from flask import Blueprint
    bp = Blueprint("vhl", __name__)
    downloads.register_routes(bp)
    app.register_blueprint(bp, url_prefix="/api/video")
    return app.test_client()


def test_check_route_tests_the_typed_folder(tmp_path, monkeypatch):
    dl, movies = tmp_path / "dl", tmp_path / "movies"
    dl.mkdir()
    movies.mkdir()
    db = _SettingsDB()
    db.s["movies_path"] = str(movies)
    c = _client(monkeypatch, db)
    r = c.post("/api/video/organization/hardlinks/check", json={"download_dir": str(dl)})
    body = r.get_json()
    assert body["success"] and body["ok"] and body["results"][0]["download_dir"] == str(dl)
    # the passing check is now the last word
    last = c.get("/api/video/organization/hardlinks").get_json()["last"]
    assert last["ok"] is True and last["checked"] is True


def test_check_route_tests_the_custom_libraries_too(tmp_path, monkeypatch):
    from api.video import downloads
    import core.video.library_roots as roots
    dl, extra = tmp_path / "dl", tmp_path / "kids"
    dl.mkdir()
    extra.mkdir()
    monkeypatch.setattr(roots, "custom_library_paths", lambda db, kind=None: [str(extra)])
    monkeypatch.setattr(roots, "additional_paths", lambda db, key: [])
    monkeypatch.setattr(roots, "four_k_path", lambda db, kind: "")
    assert str(extra) in downloads._hardlink_library_dirs(_SettingsDB())
    db = _SettingsDB()
    c = _client(monkeypatch, db)
    body = c.post("/api/video/organization/hardlinks/check",
                  json={"download_dir": str(dl)}).get_json()
    assert body["ok"] and body["results"][0]["library_dir"] == str(extra)
    # a passing check is kept: the warning clears
    assert json.loads(db.s[hardlinks.SETTING_KEY])["ok"] is True


def test_a_member_is_refused_by_the_real_gate(tmp_path):
    from flask import Flask
    import api.video as videoapi
    from database.video_database import VideoDatabase
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    try:
        app = Flask(__name__)
        app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")

        @app.before_request
        def _fake_profile():
            from flask import g, request
            g.profile_id = int(request.headers.get("X-Test-Profile", 1))
            g.is_admin = g.profile_id == 1
            g.can_download = True
            g.profile_name = "T"
        c = app.test_client()
        member = {"X-Test-Profile": "2"}
        assert c.get("/api/video/organization/hardlinks", headers=member).status_code == 403
        assert c.post("/api/video/organization/hardlinks/check", json={},
                      headers=member).status_code == 403
        assert c.get("/api/video/organization/hardlinks").status_code == 200
    finally:
        videoapi._video_db = None


def test_check_route_with_nothing_to_test(tmp_path, monkeypatch):
    c = _client(monkeypatch, _SettingsDB())
    body = c.post("/api/video/organization/hardlinks/check", json={}).get_json()
    assert body["success"] is False and "No download folder" in body["error"]


def test_import_note_column_exists(tmp_path):
    from database.video_database import _COLUMN_MIGRATIONS
    assert ("video_downloads", "import_note", "TEXT") in _COLUMN_MIGRATIONS


def test_logger_is_quiet_on_success(monkeypatch):
    warned = []
    monkeypatch.setattr(hardlinks.logger, "warning", lambda *a, **k: warned.append(a))
    hardlinks.note_result("/dl/a/x.mkv", "/lib/X/x.mkv", True)
    assert warned == []
