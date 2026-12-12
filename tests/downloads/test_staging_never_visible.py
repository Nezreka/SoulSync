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


def test_a_copy_from_an_earlier_run_never_lets_the_flac_be_deleted(tmp_path, monkeypatch):
    """keep lossy only: ffmpeg "succeeded" but wrote nothing this run, and an
    old copy sits at the mp3's name. that old copy is no proof, the flac stays"""
    flac = tmp_path / "A" / "B" / "01 - Song.flac"
    flac.parent.mkdir(parents=True)
    flac.write_bytes(b"lossless")
    (flac.parent / "01 - Song.mp3").write_bytes(b"last week's copy")
    monkeypatch.setattr(file_ops.shutil, "which", lambda _name: "ffmpeg")
    monkeypatch.setattr(file_ops.subprocess, "run",
                        lambda cmd, **_k: SimpleNamespace(returncode=0, stderr="", stdout=""))
    monkeypatch.setattr(file_ops, "probe_audio_quality", lambda _p: SimpleNamespace())
    import core.metadata.lossy_tags as lossy_tags
    monkeypatch.setattr(lossy_tags, "carry_tags_to_lossy_copy", lambda *a, **k: None)
    file_ops.create_lossy_copy(str(flac), settings={"enabled": True, "codec": "mp3", "bitrate": "320",
                                                    "delete_original": True})
    assert flac.read_bytes() == b"lossless"


def test_a_downsample_that_cant_take_the_name_leaves_no_work_file(tmp_path, monkeypatch):
    """windows refuses to replace a file another program holds open: the
    hi-res file stays and the .ssync-tmp work file is removed"""
    import mutagen.flac as mflac
    flac = tmp_path / "A" / "01 - Song.flac"
    flac.parent.mkdir(parents=True)
    flac.write_bytes(b"hires")

    class _Info:
        def __init__(self, bits):
            self.bits_per_sample = bits
            self.sample_rate = 96000 if bits > 16 else 44100

    class _Flac(dict):
        def __init__(self, path):
            super().__init__()
            self.info = _Info(16 if str(path).endswith(".ssync-tmp.flac") else 24)

        def save(self):
            return None

    monkeypatch.setattr(mflac, "FLAC", _Flac)
    monkeypatch.setattr(file_ops.shutil, "which", lambda _name: "ffmpeg")

    def fake_ffmpeg(cmd, **_k):
        with open(cmd[-1], "wb") as handle:
            handle.write(b"16bit")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(file_ops.subprocess, "run", fake_ffmpeg)
    real_replace = os.replace

    def locked(src, dst):
        if str(dst) == str(flac):
            raise PermissionError("in use")
        return real_replace(src, dst)

    monkeypatch.setattr(file_ops.os, "replace", locked)
    assert file_ops.downsample_hires_flac(str(flac), {}, enabled=True) is None
    assert flac.read_bytes() == b"hires"
    assert os.listdir(flac.parent) == ["01 - Song.flac"]


def test_a_published_acquisition_leaves_no_marker_behind(tmp_path):
    from pathlib import Path
    from core.acquisition import main_pipeline_bridge as bridge
    transfer = tmp_path / "music"
    staged = transfer / ".soulsync_atomic_staging" / ".acquisition" / "imp_1_song.flac"
    staged.parent.mkdir(parents=True)
    marker = bridge._provenance_path(staged)
    marker.write_text("{}", encoding="utf-8")
    old_root_marker = bridge._provenance_path(transfer / "imp_1_song.flac")
    old_root_marker.write_text("{}", encoding="utf-8")
    kept = transfer / ".soulsync_atomic_staging" / ".acquisition" / "imp_2_other.flac"
    kept.write_bytes(b"still here")
    bridge._provenance_path(kept).write_text("{}", encoding="utf-8")

    bridge._clear_published_working_copy(Path(staged), str(transfer))   # moved into the library
    bridge._clear_published_working_copy(Path(kept), str(transfer))     # still here: keeps its marker
    assert not marker.exists() and not old_root_marker.exists()
    assert bridge._provenance_path(kept).exists()
