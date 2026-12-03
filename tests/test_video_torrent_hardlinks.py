"""A seeding torrent's video goes into the library as a hardlink.

Copying meant every seeding film took the disk twice (radarr hardlinks). The
link is tried only for torrents, only with the setting on, and a link that
can't be made (another drive, a share without links) is a copy like before.
"""

from __future__ import annotations

import os

import pytest

from core.video import importer, organization
from tests.test_video_importer import FakeFS, _movie_dl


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


def test_a_torrent_is_hardlinked_and_keeps_seeding():
    fs = LinkFS()
    patch = importer.run_import(_torrent(), "/dl/x/matrix.mkv", fs=fs)
    assert patch["status"] == "completed"
    assert [s for s, _ in fs.linked] == ["/dl/x/matrix.mkv"] and not fs.copied
    assert fs.linked[0][1] == patch["dest_path"]
    assert "_cleanup_source" not in patch and "/dl/x/matrix.mkv" not in fs.removed


def test_a_link_that_cant_be_made_is_a_copy():
    fs = LinkFS(fail=OSError(18, "Invalid cross-device link"))
    patch = importer.run_import(_torrent(), "/dl/x/matrix.mkv", fs=fs)
    assert patch["status"] == "completed"
    assert not fs.linked and [s for s, _ in fs.copied] == ["/dl/x/matrix.mkv"]


def test_setting_off_copies():
    fs = LinkFS()
    importer.run_import(_torrent(), "/dl/x/matrix.mkv", fs=fs, settings={"torrent_hardlinks": False})
    assert not fs.linked and fs.copied


@pytest.mark.parametrize("settings", [None, {"transfer_mode": "move"}])
def test_only_torrents_are_linked(settings):
    # usenet / soulseek downloads are done with: copied (then removed) or moved
    fs = LinkFS()
    importer.run_import(_movie_dl("The Matrix 1999 1080p BluRay"), "/dl/x/matrix.mkv",
                        fs=fs, settings=settings)
    assert not fs.linked and (fs.copied or fs.moved)


def test_the_setting_is_on_by_default_and_saves():
    assert organization.normalize({})["torrent_hardlinks"] is True
    assert organization.normalize({"torrent_hardlinks": False})["torrent_hardlinks"] is False


def test_atomic_hardlink_shares_the_file(tmp_path):
    src = tmp_path / "dl" / "matrix.mkv"
    src.parent.mkdir()
    src.write_bytes(b"film" * 100)
    dst = tmp_path / "lib" / "The Matrix (1999)" / "The Matrix (1999).mkv"
    importer.atomic_hardlink(str(src), str(dst))
    assert os.path.samefile(src, dst)
    assert os.stat(src).st_nlink == 2
    # an existing copy at the destination (an upgrade in place) is replaced
    other = tmp_path / "dl" / "better.mkv"
    other.write_bytes(b"better")
    importer.atomic_hardlink(str(other), str(dst))
    assert dst.read_bytes() == b"better" and os.path.samefile(other, dst)
    # nothing half done is left beside it
    assert sorted(p.name for p in dst.parent.iterdir()) == ["The Matrix (1999).mkv"]


def test_atomic_hardlink_raises_when_it_cant_link(tmp_path, monkeypatch):
    src = tmp_path / "a.mkv"
    src.write_bytes(b"x")

    def no_links(a, b):
        raise OSError(18, "Invalid cross-device link")
    monkeypatch.setattr(importer.os, "link", no_links)
    with pytest.raises(OSError):
        importer.atomic_hardlink(str(src), str(tmp_path / "lib" / "a.mkv"))
    assert not (tmp_path / "lib" / "a.mkv").exists()
