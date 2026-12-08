"""nothing half done is ever visible in a library folder (storm, discord).

a media server scanning the library (navidrome kept "missing file" ghosts)
must only ever find finished files at their final names: work files are
dot-prefixed and renamed into place, staged files live in the hidden staging
folder, and nothing that walks the library picks them up.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

from core.imports import file_ops


def test_a_work_file_is_dot_prefixed_and_keeps_its_extension():
    path = os.path.join("music", "A", "B", "01 - Song.flac")
    temp = file_ops.dot_temp_path(path)
    assert os.path.dirname(temp) == os.path.dirname(path)
    assert os.path.basename(temp) == ".01 - Song.ssync-tmp.flac"


def _lossy(tmp_path, monkeypatch, *, ok):
    flac = tmp_path / "A" / "B" / "01 - Song.flac"
    flac.parent.mkdir(parents=True)
    flac.write_bytes(b"lossless")
    written = []

    def fake_run(cmd, **_kwargs):
        written.append(cmd[-1])
        if ok:
            with open(cmd[-1], "wb") as handle:
                handle.write(b"lossy")
        return SimpleNamespace(returncode=0 if ok else 1, stderr="boom", stdout="")

    monkeypatch.setattr(file_ops.shutil, "which", lambda _name: "ffmpeg")
    monkeypatch.setattr(file_ops.subprocess, "run", fake_run)
    import core.metadata.lossy_tags as lossy_tags
    tagged = []
    monkeypatch.setattr(lossy_tags, "carry_tags_to_lossy_copy",
                        lambda src, dst, label: tagged.append(dst))
    return flac, written, tagged


def test_the_lossy_copy_appears_under_its_name_finished_and_tagged(tmp_path, monkeypatch):
    flac, written, tagged = _lossy(tmp_path, monkeypatch, ok=True)
    out = file_ops.create_lossy_copy(str(flac), settings={"enabled": True, "codec": "mp3", "bitrate": "320"})
    assert out and os.path.basename(written[0]).startswith(".")      # ffmpeg wrote a work file
    assert tagged == written                                          # tagged before it took its name
    assert open(out, "rb").read() == b"lossy"
    assert not os.path.exists(written[0])
    assert sorted(os.listdir(flac.parent)) == sorted([flac.name, os.path.basename(out)])


def test_a_failed_conversion_never_takes_away_an_earlier_copy(tmp_path, monkeypatch):
    flac, written, _tagged = _lossy(tmp_path, monkeypatch, ok=False)
    earlier = flac.parent / "01 - Song.mp3"
    earlier.write_bytes(b"last week's copy")
    assert file_ops.create_lossy_copy(str(flac), settings={"enabled": True, "codec": "mp3", "bitrate": "320"}) is None
    assert earlier.read_bytes() == b"last week's copy"
    assert not os.path.exists(written[0])


def test_lidarr_is_never_offered_a_file_in_a_hidden_folder(tmp_path):
    from core.downloads.lidarr_handoff import waiting_files
    root = tmp_path / "lidarr"
    loose = root / "A" / "B" / "01.flac"
    staged = root / ".soulsync_atomic_staging" / ".release-copies" / "copy-1" / "01.flac"
    for path in (loose, staged):
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x")
    assert waiting_files(str(root), min_age_seconds=0) == [str(loose)]


def test_plex_is_told_to_skip_every_depth_staging_uses():
    from core.downloads.atomic_album_publish import STAGING_IGNORE_FILES
    lines = STAGING_IGNORE_FILES[".plexignore"].split()
    # <batch>/<artist>/<album>/<disc>/<file> and deeper still
    assert lines[0] == "*" and "*/*/*/*/*/*" in lines and len(lines) >= 10
