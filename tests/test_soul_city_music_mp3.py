"""rokus played no sound from the soul city pack's pcm wav (Dec 17, both
rokus, sound on). the pack route makes an mp3 of it once and serves that."""

from __future__ import annotations

import json
import shutil
import struct

import pytest

from core.screensaver import roku_pack


def _pack(tmp_path, version="abc"):
    folder = tmp_path / "pack"
    (folder / "audio").mkdir(parents=True)
    rate, n = 22050, 22050
    data = b"\x00\x00" * n
    hdr = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt " + struct.pack(
        "<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", len(data))
    (folder / "audio" / "city-pad.wav").write_bytes(hdr + data)
    (folder / roku_pack.MANIFEST).write_text(json.dumps({"version": version, "files": {}}))
    return folder


@pytest.fixture
def data_here(tmp_path, monkeypatch):
    monkeypatch.setattr(roku_pack, "data_dir", lambda: tmp_path / "data")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_wav_comes_out_as_an_mp3_once(tmp_path, data_here):
    folder = _pack(tmp_path)
    out = roku_pack.music_mp3(folder, "audio/city-pad.mp3")
    head = out.read_bytes()[:3] if out is not None else b""
    assert head == b"ID3" or head[:1] == b"\xff"   # an id3 tag or an mp3 frame
    calls = []
    again = roku_pack.music_mp3(folder, "audio/city-pad.mp3", run=lambda *a, **k: calls.append(a))
    assert again == out and calls == []          # kept, not made again


def test_only_an_mp3_with_a_wav_beside_it(tmp_path, data_here):
    folder = _pack(tmp_path)
    assert roku_pack.music_mp3(folder, "audio/city-pad.wav") is None
    assert roku_pack.music_mp3(folder, "audio/other.mp3") is None
    assert roku_pack.music_mp3(folder, "../audio/city-pad.mp3") is None


def test_a_failed_convert_leaves_nothing_behind(tmp_path, data_here, monkeypatch):
    folder = _pack(tmp_path)
    monkeypatch.setattr(roku_pack.shutil, "which", lambda _n: "ffmpeg")

    def boom(*_a, **_k):
        raise RuntimeError("ffmpeg fell over")

    assert roku_pack.music_mp3(folder, "audio/city-pad.mp3", run=boom) is None
    assert not list((tmp_path / "data").rglob("*.mp3*"))
