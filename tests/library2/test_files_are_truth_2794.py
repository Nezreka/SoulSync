"""#2794: the files on disk can be the truth, per action, and nothing here
writes a file. A Library Re-tag finding can be answered with "Use file tags"
(the Library takes the file's values), and an orphan in a library folder can be
added where it is from its own tags."""

from __future__ import annotations

import os

import pytest

from core.repair_worker import RepairWorker
from tests.library2.test_tags_to_library_2070 import _best_of, lib  # noqa: F401


def _worker(lib):  # noqa: F811
    worker = object.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = lib["db"], None, "/m"
    return worker


def _wire(monkeypatch, tags):
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", lambda p, **_k: p)
    monkeypatch.setattr(
        "core.tag_writer.read_file_tags",
        lambda path: tags.get(path.rsplit("/", 1)[-1].removesuffix(".flac"), {}))

    def no_write(*_a, **_k):
        raise AssertionError("Use file tags must never write a file")
    for name in ("write_tags_to_file", "write_tag_fields", "restore_tag_fields"):
        monkeypatch.setattr(f"core.tag_writer.{name}", no_write)


def test_use_file_tags_on_a_retag_finding_takes_the_files_title(lib, monkeypatch):  # noqa: F811
    _wire(monkeypatch, {"Pink": _best_of(title="Pink (Picard)", track_number="1")})
    track = lib["tracks"]["Pink"]
    out = _worker(lib)._fix_library_retag(
        "track", f"lib2:{track}", "/m/Pink.flac", {"_fix_action": "use_file_tags"})
    assert out["success"], out
    assert out["action"] == "used_file_tags"
    # a second look finds nothing left to take: the Library says what the file says
    from core.library2 import tags_to_library
    left = [t for t in tags_to_library.plan(lib["db"], [track])["tracks"] if t.get("changes")]
    assert left == []


def test_use_file_tags_with_nothing_it_can_take_says_so(lib, monkeypatch):  # noqa: F811
    _wire(monkeypatch, {"Pink": _best_of(title="Pink", track_number="1")})
    out = _worker(lib)._fix_library_retag(
        "track", f"lib2:{lib['tracks']['Pink']}", "/m/Pink.flac", {"_fix_action": "use_file_tags"})
    assert out["success"] is False
    assert "dismiss" in out["error"].lower()


def test_without_the_action_use_file_tags_is_not_taken(lib, monkeypatch):  # noqa: F811
    """negative: the plain Apply Tags path must not route to the reader"""
    called = []
    monkeypatch.setattr("core.library2.tags_to_library.apply",
                        lambda *a, **k: called.append(a) or {})
    try:
        _worker(lib)._fix_library_retag("track", f"lib2:{lib['tracks']['Pink']}", None, {})
    except Exception:  # noqa: BLE001 - the write path needs more wiring; only the route matters
        pass
    assert called == []


# ── Orphan Files: add to library where it is ──────────────────────────────────

class _Cfg:
    def __init__(self, values):
        self._values = values

    def get(self, key, default=None):
        return self._values.get(key, default)


@pytest.fixture()
def orphan_worker(tmp_path, monkeypatch):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "music.db"))
    w = RepairWorker(database=db)
    library = tmp_path / "Library"
    w._config_manager = _Cfg({"soulseek.download_path": str(tmp_path / "Downloads"),
                              "import.staging_path": str(tmp_path / "Staging"),
                              "library.music_paths": [str(library)]})
    w.transfer_folder = str(tmp_path / "Transfer")
    os.makedirs(w.transfer_folder, exist_ok=True)
    monkeypatch.setattr(w, "_trigger_auto_import_scan", lambda: None)
    return w, tmp_path


def _audio(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00" * 16)
    return path


def test_an_orphan_in_a_library_folder_is_added_where_it_is(orphan_worker, monkeypatch):
    w, tmp = orphan_worker
    src = _audio(tmp / "Library" / "Artist" / "Album" / "01 - Song.flac")
    seen = []
    monkeypatch.setattr("core.library2.media_server_sync.adopt_scanned_file",
                        lambda cur, path, server_path, source, *a, **k: seen.append(path) or True)
    out = w._fix_orphan_file("file", "1", str(src), {"_fix_action": "index"})
    assert out["success"], out
    assert out["action"] == "indexed_in_place"
    assert seen == [str(src)]
    assert src.exists()                                  # not moved
    assert not (tmp / "Staging").exists()


def test_an_orphan_outside_the_library_folders_is_not_adopted(orphan_worker, monkeypatch):
    w, tmp = orphan_worker
    src = _audio(tmp / "Downloads" / "x" / "01 - Song.flac")
    monkeypatch.setattr("core.library2.media_server_sync.adopt_scanned_file",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("adopted a download")))
    out = w._fix_orphan_file("file", "1", str(src), {"_fix_action": "index"})
    assert out["success"] is False and "staging" in out["error"].lower()
    assert src.exists()


def test_an_orphan_its_tags_cannot_name_stays_an_orphan(orphan_worker, monkeypatch):
    w, tmp = orphan_worker
    src = _audio(tmp / "Library" / "loose.flac")
    monkeypatch.setattr("core.library2.media_server_sync.adopt_scanned_file", lambda *a, **k: False)
    out = w._fix_orphan_file("file", "1", str(src), {"_fix_action": "index"})
    assert out["success"] is False and "tags" in out["error"]
