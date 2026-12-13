"""a whole-library retag resolved each stored path with the resolver's walk
over every suffix and root (~17% of the run on 1.2M files); within the job
the stored root's disk root is remembered and tried first."""

import os

from core.library2 import paths


def _resolver(calls, stored_root, disk_root):
    def resolve(path, config_manager=None):
        calls.append(path)
        candidate = path.replace(stored_root, disk_root, 1)
        return candidate if os.path.exists(candidate) else None
    return resolve


def _file(root, *parts):
    path = os.path.join(root, *parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").close()
    return path


def test_within_the_block_a_known_root_skips_the_resolver(tmp_path, monkeypatch):
    disk = str(tmp_path / "music")
    a = _file(disk, "Artist", "Album", "01.flac")
    b = _file(disk, "Artist", "Other", "02.flac")
    calls = []
    monkeypatch.setattr("core.library.path_resolver.resolve_library_file_path",
                        _resolver(calls, "/server/music", disk))
    with paths.remembered_roots():
        assert paths.resolve_lib2_path("/server/music/Artist/Album/01.flac") == a
        assert paths.resolve_lib2_path("/server/music/Artist/Other/02.flac") == b
    assert calls == ["/server/music/Artist/Album/01.flac"]


def test_a_remembered_root_without_the_file_asks_the_resolver(tmp_path, monkeypatch):
    disk = str(tmp_path / "music")
    _file(disk, "Artist", "Album", "01.flac")
    calls = []
    monkeypatch.setattr("core.library.path_resolver.resolve_library_file_path",
                        _resolver(calls, "/server/music", disk))
    with paths.remembered_roots():
        paths.resolve_lib2_path("/server/music/Artist/Album/01.flac")
        assert paths.resolve_lib2_path("/server/music/Artist/Album/missing.flac") is None
    assert len(calls) == 2


def test_outside_the_block_nothing_is_remembered(tmp_path, monkeypatch):
    disk = str(tmp_path / "music")
    _file(disk, "Artist", "Album", "01.flac")
    _file(disk, "Artist", "Album", "02.flac")
    calls = []
    monkeypatch.setattr("core.library.path_resolver.resolve_library_file_path",
                        _resolver(calls, "/server/music", disk))
    paths.resolve_lib2_path("/server/music/Artist/Album/01.flac")
    paths.resolve_lib2_path("/server/music/Artist/Album/02.flac")
    assert len(calls) == 2


def test_a_filename_only_match_is_not_a_root(tmp_path, monkeypatch):
    disk = str(tmp_path / "music")
    found = _file(disk, "Elsewhere", "Somewhere", "01.flac")
    calls = []
    monkeypatch.setattr("core.library.path_resolver.resolve_library_file_path",
                        lambda path, config_manager=None: calls.append(path) or found)
    with paths.remembered_roots():
        paths.resolve_lib2_path("/server/music/Artist/Album/01.flac")
        paths.resolve_lib2_path("/server/music/Artist/Album2/01.flac")
    assert len(calls) == 2


def test_the_retag_job_runs_inside_the_block(monkeypatch):
    from core.repair_jobs.library_retag import LibraryRetagJob
    seen = []
    monkeypatch.setattr(LibraryRetagJob, "_scan",
                        lambda self, context: seen.append(getattr(paths._prefixes, "map", None)) or "r")
    assert LibraryRetagJob().scan(object()) == "r"
    assert seen == [{}]
