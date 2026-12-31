"""#3058: slskd ran as another user, so its files could be read and not
changed: about 500 songs went into a library with no tags and no cover."""
import os
import types

import pytest

import core.imports.pipeline as pipeline
from core.downloads.atomic_album_publish import contains_staging_segment
from tests.imports.test_output_transforms_before_move import _run


@pytest.fixture
def download(tmp_path):
    source = tmp_path / "downloads" / "Album" / "01 Track.flac"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"audio")
    (tmp_path / "music").mkdir()
    return source


def _import(tmp_path, monkeypatch, source, *, locked=True):
    monkeypatch.setattr(pipeline, "_locked_against_us",
                        lambda p: locked and str(tmp_path / "downloads") in str(p))
    tagged = []
    run = pipeline.enhance_file_metadata

    def tag(path, *a, **k):
        tagged.append(path)
        with open(path, "ab") as fh:
            fh.write(b"+tags")
        return True

    real_run = _run.__globals__["import_pipeline"]
    assert real_run is pipeline and run
    # _run puts its own stand-in there: ours goes in through the config it sets last
    original = monkeypatch.setattr

    def setattr_(target, name, value=None, **k):
        if target is pipeline and name == "enhance_file_metadata":
            value = tag
        return original(target, name, value, **k)

    proxy = types.SimpleNamespace(setattr=setattr_)
    library, moves, _seen, context = _run(
        tmp_path, proxy, source, lossy=False,
        config={"soulseek.transfer_path": str(tmp_path / "music")})
    return library, tagged, context


def test_a_locked_download_is_tagged_as_a_copy(tmp_path, monkeypatch, download):
    library, tagged, context = _import(tmp_path, monkeypatch, download)
    assert len(tagged) == 1 and contains_staging_segment(tagged[0])
    assert (library / "01 - Track.flac").read_bytes() == b"audio+tags"
    assert download.read_bytes() == b"audio"               # not ours to touch
    assert context.get("_metadata_enhanced") is True
    left = [f for _r, _d, fs in os.walk(tmp_path / "music" / ".soulsync_atomic_staging" / ".release-copies") for f in fs]
    assert left == []                                      # nothing of the copy stays behind


def test_a_normal_download_is_tagged_where_it_is(tmp_path, monkeypatch, download):
    library, tagged, _context = _import(tmp_path, monkeypatch, download, locked=False)
    assert tagged == [str(download)]
    assert (library / "01 - Track.flac").read_bytes() == b"audio+tags"
    assert not (tmp_path / "music" / ".soulsync_atomic_staging").exists()


def test_no_room_for_a_copy_imports_it_as_it_is(tmp_path, monkeypatch, download):
    monkeypatch.setattr(pipeline, "_locked_against_us", lambda _p: True)

    def full(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pipeline.shutil, "copyfile", full)
    cfg = types.SimpleNamespace(get=lambda key, default=None: str(tmp_path / "music"))
    assert pipeline._copy_we_may_tag(str(download), cfg) == str(download)
    copies = tmp_path / "music" / ".soulsync_atomic_staging" / ".release-copies"
    assert list(copies.iterdir()) == []


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="needs a user the write bit applies to")
def test_what_locked_means(tmp_path):
    folder = tmp_path / "Album"
    folder.mkdir()
    song = folder / "a.flac"
    song.write_bytes(b"x")
    try:
        song.chmod(0o444)
        assert not pipeline._locked_against_us(str(song))    # its folder is ours: a new file replaces it
        folder.chmod(0o555)
        assert pipeline._locked_against_us(str(song))
        song.chmod(0o644)
        assert not pipeline._locked_against_us(str(song))    # written in place
    finally:
        folder.chmod(0o755)
