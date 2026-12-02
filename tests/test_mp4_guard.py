"""tags are never written into a fragmented mp4 as it is (core/mp4_guard.py)"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from core import mp4_guard

FFMPEG = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
pytestmark = pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")


def _make(path, fragmented=True):
    flags = ["-movflags", "frag_keyframe+empty_moov"] if fragmented else []
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=3", "-c:a", "aac", "-b:a", "96k", *flags, str(path)],
                   check=True, timeout=60)
    return path


def test_it_knows_a_fragmented_file_from_a_plain_one(tmp_path):
    assert mp4_guard.is_fragmented(_make(tmp_path / "frag.m4a"))
    assert not mp4_guard.is_fragmented(_make(tmp_path / "plain.m4a", fragmented=False))
    assert not mp4_guard.is_fragmented(tmp_path / "missing.m4a")


def test_tagging_a_fragmented_file_makes_it_plain_first_and_keeps_the_tags(tmp_path, monkeypatch):
    from mutagen.mp4 import MP4
    mp4_guard.install()
    monkeypatch.setattr(mp4_guard, "_ffmpeg", lambda: FFMPEG)
    path = _make(tmp_path / "frag.m4a")
    f = MP4(str(path))
    f["\xa9nam"] = ["Schism"]
    f.save()
    assert not mp4_guard.is_fragmented(path)
    again = MP4(str(path))
    assert again["\xa9nam"] == ["Schism"]
    assert again.info.length > 2.5, "it still plays, the full length"


def test_without_ffmpeg_the_write_is_refused_and_the_file_untouched(tmp_path, monkeypatch):
    from mutagen.mp4 import MP4
    mp4_guard.install()
    monkeypatch.setattr(mp4_guard, "_ffmpeg", lambda: None)
    path = _make(tmp_path / "frag.m4a")
    before = path.read_bytes()
    f = MP4(str(path))
    f["\xa9nam"] = ["Schism"]
    with pytest.raises(mp4_guard.FragmentedMP4):
        f.save()
    assert path.read_bytes() == before


def test_a_plain_file_is_written_as_always(tmp_path, monkeypatch):
    from mutagen.mp4 import MP4
    mp4_guard.install()
    calls = []
    monkeypatch.setattr("core.downloads.mp4_remux.remux_to_plain_mp4", lambda *a: calls.append(a) or True)
    path = _make(tmp_path / "plain.m4a", fragmented=False)
    f = MP4(str(path))
    f["\xa9nam"] = ["Lotus"]
    f.save()
    assert MP4(str(path))["\xa9nam"] == ["Lotus"] and calls == []


def test_install_is_once():
    from mutagen.mp4 import MP4
    mp4_guard.install()
    first = MP4.save
    mp4_guard.install()
    assert MP4.save is first
