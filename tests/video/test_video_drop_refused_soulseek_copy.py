"""A Soulseek download refused as not an upgrade is deleted, never anything outside
the download folder, and other refusals keep their file for manual import."""

from __future__ import annotations

from core.video import download_monitor


class _Db:
    def __init__(self):
        self.updates = []

    def update_video_download(self, dl_id, **kw):
        self.updates.append((dl_id, kw))


def _use_download_dir(monkeypatch, root):
    from core.settings import config_manager
    real = config_manager.get
    monkeypatch.setattr(config_manager, "get",
                        lambda key, default=None: str(root) if key == "soulseek.download_path"
                        else real(key, default))


def test_a_soulseek_copy_that_is_not_an_upgrade_is_deleted(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    (root / "Movie").mkdir(parents=True)
    f = root / "Movie" / "m.mkv"
    f.write_bytes(b"x")
    _use_download_dir(monkeypatch, root)
    db = _Db()
    dropped = download_monitor._drop_refused_soulseek_copy(
        db, {"id": 7, "source": "soulseek"},
        {"status": "import_failed", "dest_path": str(f),
         "error": "Not an upgrade over the copy already in the library (m.mkv)"})
    assert dropped is True and not f.exists()
    assert db.updates[0][1]["status"] == "failed"


def test_a_soulseek_path_outside_the_download_dir_is_never_deleted(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    root.mkdir()
    lib = tmp_path / "library.mkv"
    lib.write_bytes(b"x")
    _use_download_dir(monkeypatch, root)
    db = _Db()
    dropped = download_monitor._drop_refused_soulseek_copy(
        db, {"id": 7, "source": "soulseek"},
        {"status": "import_failed", "dest_path": str(lib),
         "error": "Not an upgrade over the copy already in the library (m.mkv)"})
    assert dropped is False and lib.exists() and db.updates == []


def test_other_soulseek_refusals_keep_the_file_for_manual_import(tmp_path, monkeypatch):
    root = tmp_path / "downloads"
    root.mkdir()
    f = root / "m.mkv"
    f.write_bytes(b"x")
    _use_download_dir(monkeypatch, root)
    dropped = download_monitor._drop_refused_soulseek_copy(
        _Db(), {"id": 7, "source": "soulseek"},
        {"status": "import_failed", "dest_path": str(f), "error": "Release is from 2023, not Extras (2005)"})
    assert dropped is False and f.exists()


def test_no_soulseek_download_path_deletes_nothing(tmp_path, monkeypatch):
    # realpath("") is the working directory: an unset path must not stand for it
    f = tmp_path / "Movie" / "m.mkv"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"x")
    monkeypatch.chdir(tmp_path)
    _use_download_dir(monkeypatch, "")
    dropped = download_monitor._drop_refused_soulseek_copy(
        _Db(), {"id": 7, "source": "soulseek"},
        {"status": "import_failed", "dest_path": str(f),
         "error": "Not an upgrade over the copy already in the library (m.mkv)"})
    assert dropped is False and f.exists()
