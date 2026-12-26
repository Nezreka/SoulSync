"""#3028 (PfannkuchenWolf): the stream of a song ended on 9.9 s of silence, the
CD rip on 4.3 s. the rip was 6.6 s shorter, so the only lossless copy went to
quarantine as cut off. a cut-off file stops in the middle of the music."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from core.imports import silence
from core.imports.file_integrity import check_audio_integrity, ran_shorter_than_tolerance

ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


@pytest.fixture(scope="module")
def song(tmp_path_factory):
    """(seconds of music, of silence behind it) -> a flac of that"""
    folder = tmp_path_factory.mktemp("ends")

    def make(music, quiet, name="a"):
        path = folder / f"{name}-{music}-{quiet}.flac"
        if not path.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            f"aevalsrc=0.3*sin(2*PI*440*t)+0.05*random(0):s=8000:d={music}",
                            "-af", f"apad=pad_dur={quiet}", "-c:a", "flac", str(path)], check=True)
        return str(path)
    return make


@ffmpeg
def test_a_file_that_ends_on_silence_is_not_cut_off(song):
    result = check_audio_integrity(song(20, 4), 30600)
    assert result.ok, result.reason
    assert 3.5 <= result.checks["silence_at_the_end_s"] <= 4.5 and ran_shorter_than_tolerance(result.checks)


@ffmpeg
def test_one_that_stops_in_the_music_still_is(song):
    result = check_audio_integrity(song(24, 0), 30600)
    assert not result.ok and "likely truncated" in result.reason


@ffmpeg
def test_too_short_is_too_short_whatever_it_ends_on(song):
    assert not check_audio_integrity(song(20, 4), 44000).ok


@ffmpeg
def test_the_persons_own_tolerance_is_kept_as_it_is(song):
    assert not check_audio_integrity(song(20, 4), 30600, length_tolerance_s=3.0).ok


@ffmpeg
def test_a_pause_in_the_middle_is_not_the_end(song, tmp_path):
    whole = tmp_path / "pause.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "aevalsrc='if(between(t,8,14),0,0.3*sin(2*PI*440*t))':s=8000:d=24", "-c:a", "flac", str(whole)],
                   check=True)
    assert silence.silence_at_the_end(str(whole)) == 0.0


@ffmpeg
def test_the_normal_check_does_not_decode_for_this(song, monkeypatch):
    monkeypatch.setattr(silence, "silence_at_the_end", lambda *_a, **_k: pytest.fail("not needed"))
    result = check_audio_integrity(song(20, 4), 25000)
    assert result.ok and not ran_shorter_than_tolerance(result.checks)


def test_no_ffmpeg_changes_nothing(monkeypatch):
    monkeypatch.setattr(silence, "_probe_duration_s", lambda _path: 24.0)

    def gone(*_a, **_k):
        raise FileNotFoundError("ffmpeg")
    monkeypatch.setattr(silence.subprocess, "run", gone)
    assert silence.silence_at_the_end("/x.flac") == 0.0


@pytest.mark.parametrize("said, seconds", [
    ("silence_start: 20\n[x] silence_end: 24 | silence_duration: 4", 4.0),
    ("silence_start: 20", 4.0),                                       # not closed at the end
    ("silence_start: 3\nsilence_end: 5 | silence_duration: 2", 0.0),  # a pause
    ("silence_start: 3\nsilence_end: 5\nsilence_start: 22.5\nsilence_end: 24.01", 1.5),
    ("", 0.0),
])
def test_what_ffmpeg_says_about_the_end(monkeypatch, said, seconds):
    from types import SimpleNamespace
    monkeypatch.setattr(silence, "_probe_duration_s", lambda _path: 24.0)
    monkeypatch.setattr(silence.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stderr=said.encode()))
    assert silence.silence_at_the_end("/x.flac") == pytest.approx(seconds)
