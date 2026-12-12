"""a torrent/usenet track's copy doesn't stay loose in the library root.

the requested track is copied out of the release and handed to the import,
which moves it into place. when the import didn't move it, the copy stayed.
"""

import os

import pytest

from core.downloads import post_processing as pp


def test_a_copy_the_import_left_behind_is_removed(tmp_path):
    release = tmp_path / "release" / "01 - Song.flac"
    release.parent.mkdir()
    release.write_bytes(b"audio")
    library = tmp_path / "music"
    copy = pp._copy_release_audio_to_transfer(str(release), str(library))
    staging = library / ".soulsync_atomic_staging"
    # never loose in the library root: its own folder in the hidden staging
    # folder, which carries every media server's ignore file
    assert copy and os.path.isfile(copy) and os.path.basename(copy) == "01 - Song.flac"
    assert os.path.dirname(os.path.dirname(copy)) == str(staging / ".release-copies")
    assert not (library / "01 - Song.flac").exists()
    assert {".ignore", ".ndignore", ".plexignore"} <= {p.name for p in staging.iterdir()}
    assert (staging / ".ndignore").read_text() == ""

    assert pp._discard_unused_release_copy(copy) is True
    assert not os.path.exists(copy) and not os.path.exists(os.path.dirname(copy))
    assert release.read_bytes() == b"audio"            # the release keeps its original


def test_two_copies_of_one_name_never_collide(tmp_path):
    library = tmp_path / "music"
    copies = []
    for folder in ("a", "b"):
        release = tmp_path / folder / "01 - Song.flac"
        release.parent.mkdir()
        release.write_bytes(folder.encode())
        copies.append(pp._copy_release_audio_to_transfer(str(release), str(library)))
    assert copies[0] != copies[1]
    assert [open(c, "rb").read() for c in copies] == [b"a", b"b"]
    assert all(os.path.basename(c) == "01 - Song.flac" for c in copies)   # no _release_1


def _leftover(tmp_path, library, name="01 - Song.flac", body=b"audio"):
    release = tmp_path / "release" / name
    release.parent.mkdir(exist_ok=True)
    release.write_bytes(body)
    return pp._copy_release_audio_to_transfer(str(release), str(library)), release


@pytest.fixture
def bin_at(tmp_path, monkeypatch):
    """the shared library (its recycle bin) and the import folder"""
    import core.downloads.atomic_album_publish as apub
    from core.settings import config_manager
    shared = tmp_path / "music"
    imports = tmp_path / "import"
    monkeypatch.setattr(apub, "_shared_root", lambda: str(shared))
    real_get = config_manager.get
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: str(imports)
                        if key == "import.staging_path" else real_get(key, default))
    return shared, imports


def _bin(shared):
    from core.library.deleted_quarantine import list_entries
    return [(e["name"], e["source"], e["original_path"]) for e in list_entries(str(shared))["entries"]]


def test_old_leftover_copies_go_to_the_recycle_bin_restorable_to_the_import_folder(tmp_path, bin_at):
    """a restart mid-import leaves copies; one can be the only copy (a private
    album bundle removes its original once claimed), so they are moved to the
    recycle bin, never deleted, and restore puts them in the import folder
    where the Import page finds them (never back into hidden staging)"""
    import time
    from core.downloads.atomic_album_publish import STAGING_DIRNAME, sweep_release_copies
    shared, imports = bin_at
    copy, release = _leftover(tmp_path, shared)
    release.unlink()                                     # the copy is the only one now
    rejected = copy + ".rejected"                       # a rejected file set aside, kept on purpose
    os.replace(copy, rejected)
    batch = shared / STAGING_DIRNAME / "batch-1" / "A" / "B"
    batch.mkdir(parents=True)
    (batch / "01.flac").write_bytes(b"staged album")

    later = time.time() + 7 * 3600
    assert sweep_release_copies(str(shared), now=later) == 1
    assert not os.path.exists(rejected) and not os.path.exists(os.path.dirname(rejected))
    assert _bin(shared) == [(os.path.basename(rejected), "release_copy_leftover",
                             str(imports / os.path.basename(rejected)))]
    assert (batch / "01.flac").exists()                 # an album batch is recovery's, never swept
    assert sweep_release_copies(str(shared), now=later) == 0


def test_without_an_import_folder_restore_goes_where_the_copy_came_from(tmp_path, bin_at, monkeypatch):
    import time
    from core.downloads.atomic_album_publish import sweep_release_copies
    from core.settings import config_manager
    shared, _imports = bin_at
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: "" if key == "import.staging_path" else default)
    _copy, release = _leftover(tmp_path, shared)
    assert sweep_release_copies(str(shared), now=time.time() + 7 * 3600) == 1
    assert _bin(shared)[0][2] == str(release)


def test_another_librarys_leftovers_land_in_the_one_recycle_bin(tmp_path, bin_at):
    """the Recycle Bin lists and purges the shared library's deleted files:
    a leftover from a secondary library, the lidarr imports folder or an
    audiobook folder must show up there too"""
    import time
    from core.downloads.atomic_album_publish import sweep_all_release_copies
    shared, _imports = bin_at
    other = tmp_path / "audiobooks"
    _leftover(tmp_path, other)
    stats = sweep_all_release_copies([str(shared)], min_age_s=-1)  # remembered, not listed
    assert stats == {"moved": 1, "skipped": 0}
    assert [name for name, _s, _o in _bin(shared)] == ["01 - Song.flac"]
    assert not list((other / ".soulsync_atomic_staging" / ".release-copies").iterdir())
    del time


def test_a_fresh_copy_is_never_swept_and_is_counted(tmp_path, bin_at):
    """another process on the same library (a second container, a test
    server) may still be importing it"""
    from core.downloads.atomic_album_publish import sweep_all_release_copies
    shared, _imports = bin_at
    copy, _release = _leftover(tmp_path, shared)
    assert sweep_all_release_copies([str(shared)]) == {"moved": 0, "skipped": 1}
    assert os.path.isfile(copy)


def test_an_unwritable_staging_folder_falls_back_and_says_so_on_the_dashboard(tmp_path, monkeypatch):
    """an old root-owned staging folder after a PUID change must not fail
    every release import: the copy goes where it used to, the dashboard says
    why (once), and an unused fallback copy is still ours to remove"""
    import core.downloads.atomic_album_publish as apub
    import core.runtime_state as runtime_state
    said = []
    monkeypatch.setattr(runtime_state, "add_activity_item", lambda *a, **k: said.append(a))
    monkeypatch.setattr(apub, "_FALLBACK_NOTICED", set())
    library = tmp_path / "music"
    (library / apub.STAGING_DIRNAME).mkdir(parents=True)
    (library / apub.STAGING_DIRNAME / ".release-copies").write_bytes(b"not a folder")
    copy, release = _leftover(tmp_path, library)
    _leftover(tmp_path, library, name="02 - Other.flac")
    assert copy == str(library / "01 - Song.flac")
    assert len(said) == 1 and "staging folder" in said[0][1] and "owned by" in said[0][2]
    assert apub.discard_unused_copy(copy, original=str(release)) is True
    assert not os.path.exists(copy)
    stranger = library / "03 - Mine.flac"
    stranger.write_bytes(b"the user's")
    assert apub.discard_unused_copy(str(stranger)) is False and stranger.exists()


def test_orphan_recovery_never_publishes_a_release_copy(tmp_path):
    from core.downloads.atomic_manifest import orphan_staging_roots
    library = tmp_path / "music"
    release = tmp_path / "release" / "01 - Song.flac"
    release.parent.mkdir()
    release.write_bytes(b"audio")
    pp._copy_release_audio_to_transfer(str(release), str(library))
    assert orphan_staging_roots(str(library)) == []


def test_a_copy_the_import_moved_is_nothing_to_remove(tmp_path):
    assert pp._discard_unused_release_copy(str(tmp_path / "gone.flac")) is False
    assert pp._discard_unused_release_copy(None) is False
