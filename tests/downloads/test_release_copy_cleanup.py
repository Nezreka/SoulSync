"""a torrent/usenet track's copy doesn't stay loose in the library root.

the requested track is copied out of the release and handed to the import,
which moves it into place. when the import didn't move it, the copy stayed.
"""

import os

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


def test_startup_moves_old_leftover_copies_to_the_recycle_bin(tmp_path):
    """a restart mid-import leaves copies; one can be the only copy (a private
    album bundle removes its original once claimed), so they are moved to the
    deleted files folder, restorable, never deleted"""
    import time
    from core.downloads.atomic_album_publish import STAGING_DIRNAME, sweep_release_copies
    from core.library.deleted_quarantine import list_entries
    library = tmp_path / "music"
    copy, release = _leftover(tmp_path, library)
    release.unlink()                                     # the copy is the only one now
    rejected = copy + ".rejected"                       # a rejected file set aside, kept on purpose
    os.replace(copy, rejected)
    batch = library / STAGING_DIRNAME / "batch-1" / "A" / "B"
    batch.mkdir(parents=True)
    (batch / "01.flac").write_bytes(b"staged album")

    later = time.time() + 7 * 3600
    assert sweep_release_copies(str(library), now=later) == 1
    assert not os.path.exists(rejected)
    kept = list_entries(str(library))
    assert [(e["name"], e["source"]) for e in kept["entries"]] == [
        (os.path.basename(rejected), "release_copy_leftover")], kept
    assert (batch / "01.flac").exists()                 # an album batch is recovery's, never swept
    assert sweep_release_copies(str(library), now=later) == 0


def test_a_fresh_copy_is_never_swept(tmp_path):
    """another process on the same library (a second container, a test
    server) may still be importing it"""
    from core.downloads.atomic_album_publish import sweep_release_copies
    library = tmp_path / "music"
    copy, _release = _leftover(tmp_path, library)
    assert sweep_release_copies(str(library)) == 0
    assert os.path.isfile(copy)


def test_an_unwritable_staging_folder_falls_back_to_the_old_copy(tmp_path):
    """an old root-owned staging folder after a PUID change must not fail
    every release import: the copy goes where it used to, with a warning"""
    from core.downloads.atomic_album_publish import STAGING_DIRNAME
    library = tmp_path / "music"
    (library / STAGING_DIRNAME).mkdir(parents=True)
    (library / STAGING_DIRNAME / ".release-copies").write_bytes(b"not a folder")
    copy, _release = _leftover(tmp_path, library)
    assert copy == str(library / "01 - Song.flac")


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
