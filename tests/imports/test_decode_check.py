"""Every download is played once from start to end (core/imports/decode_check.py):
damage fails it, junk a decoder grumbles about doesn't."""

from __future__ import annotations

import random
import shutil
import subprocess
import sys
import types

import pytest

from core.imports import decode_check as dc
from core.imports import file_integrity
from core.imports import pipeline as import_pipeline

GRUMBLE = "[mp3float @ 0x1] Header missing\n[dec:mp3float @ 0x1] Error submitting packet to decoder: Invalid data\n"


# ── the verdict, from what real decodes said ─────────────────────────────────

@pytest.mark.parametrize("what,errors,played,counted", [
    ("clean", "", 240.0, 240.0),
    ("an old tag behind the last frame", GRUMBLE, 240.0, 240.0),
    ("encoder padding", GRUMBLE, 239.95, 240.0),
    ("a guessed length, and junk", GRUMBLE * 3, 230.0, 0.0),
    ("a format ffmpeg can't read", "Decoder (codec none) not found for input stream #0:0", 0.0, 240.0),
    ("a kind of aac ffmpeg doesn't know", "Audio object type 42 is not implemented.\n" + GRUMBLE, 0.0, 240.0),
    ("a file ffmpeg can't open", "Error opening input: Invalid data found when processing input", 0.0, 240.0),
    ("a page an ogg skipped behind the end", "[ogg @ 0x1] CRC mismatch!", 240.0, 240.0),
    ("a header two seconds long", "", 238.0, 240.0),
])
def test_a_good_file_passes(what, errors, played, counted):
    assert dc.judge(errors, played, counted, 3.0) is None, what


@pytest.mark.parametrize("what,errors,played,counted,says", [
    ("one damaged frame", GRUMBLE, 239.79, 240.0, "0.2s of the sound is damaged"),
    ("cut short with a full header", "", 144.0, 240.0, "only 2:24 of its 4:00 plays"),
    ("a flipped bit in a flac", "[flac @ 0x1] CRC error at PTS 5", 240.0, 240.0, "a part of the sound is damaged"),
    ("the same in an ape", "[ape @ 0x1] CRC mismatch! Previously decoded frames may have been affected", 240.0,
     240.0, "a part of the sound is damaged"),
    ("nothing plays", GRUMBLE * 9, 0.0, 240.0, "none of it plays"),
    ("many holes and no length", GRUMBLE * 20, 230.0, 0.0, "parts of the sound are damaged"),
])
def test_a_damaged_file_fails(what, errors, played, counted, says):
    assert dc.judge(errors, played, counted, 3.0) == says, what


def test_the_persons_own_length_tolerance_counts_here_too():
    assert dc.judge("", 230.0, 240.0, 3.0) == "only 3:50 of its 4:00 plays"
    assert dc.judge("", 230.0, 240.0, 15.0) is None


# ── when nothing can be said, nothing is said ────────────────────────────────

def test_no_ffmpeg_no_verdict(monkeypatch):
    monkeypatch.setattr(file_integrity, "_find_ffmpeg", lambda: None)
    monkeypatch.setattr(file_integrity, "flac_decode_test", lambda path: (False, "LOST_SYNC"))
    assert dc.decode_fault("/music/a.mp3") is None
    # a flac still has its own tool
    assert dc.decode_fault("/music/a.flac") == "LOST_SYNC"


@pytest.mark.parametrize("trouble", [subprocess.TimeoutExpired("ffmpeg", 1), OSError("no such program")])
def test_a_run_that_fails_is_no_verdict(monkeypatch, trouble):
    limits = []

    def run(*_a, timeout=None, **_k):
        limits.append(timeout)
        raise trouble
    monkeypatch.setattr(file_integrity, "_find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(dc.subprocess, "run", run)
    assert dc.decode_fault("/music/a.mp3") is None
    assert limits == [180]


# ── real files ───────────────────────────────────────────────────────────────

FORMATS = {"flac": ["flac"], "mp3": ["libmp3lame", "-b:a", "320k"], "m4a": ["aac", "-b:a", "192k"],
           "opus": ["libopus", "-b:a", "160k"], "ogg": ["libvorbis"], "alac.m4a": ["alac"],
           "wv": ["wavpack"], "wav": ["pcm_s16le"]}


@pytest.fixture(scope="module")
def songs(tmp_path_factory):
    """20 seconds of noise in every format this ffmpeg can write"""
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    folder = tmp_path_factory.mktemp("songs")
    made = {}
    for ext, codec in FORMATS.items():
        path = folder / f"song.{ext}"
        done = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=20:c=pink:r=44100:a=0.3:seed=1",
             "-ac", "2", "-c:a", *codec, str(path)], capture_output=True)
        if done.returncode == 0:
            made[ext] = path.read_bytes()
    assert {"flac", "wav"} <= set(made)
    return made


def _fault(tmp_path, ext, data):
    path = tmp_path / f"it.{ext}"
    path.write_bytes(data)
    return dc.decode_fault(str(path))


@pytest.mark.parametrize("ext", FORMATS)
def test_a_real_good_file_passes_with_junk_behind_it_too(songs, tmp_path, ext):
    if ext not in songs:
        pytest.skip(f"this ffmpeg can't write {ext}")
    data = songs[ext]
    noise = random.Random(1).randbytes(3000)
    for tail in (b"", b"TAG" + b"a title".ljust(125, b"\0"), noise, bytes(20000)):
        assert _fault(tmp_path, ext, data + tail) is None, len(tail)


@pytest.mark.parametrize("ext", [e for e in FORMATS if e != "wav"])
def test_a_real_hole_in_the_middle_fails(songs, tmp_path, ext):
    if ext not in songs:
        pytest.skip(f"this ffmpeg can't write {ext}")
    data = bytearray(songs[ext])
    middle = len(data) // 2
    data[middle:middle + 16384] = bytes(16384)
    assert _fault(tmp_path, ext, bytes(data)), ext


@pytest.mark.parametrize("ext", ["flac", "mp3", "wav"])
def test_a_real_file_cut_short_fails_though_its_header_says_otherwise(songs, tmp_path, ext):
    if ext not in songs:
        pytest.skip(f"this ffmpeg can't write {ext}")
    assert _fault(tmp_path, ext, songs[ext][:len(songs[ext]) * 6 // 10])


@pytest.mark.parametrize("ext", ["flac", "wv"])
def test_a_flipped_bit_fails_where_frames_have_a_checksum(songs, tmp_path, ext):
    if ext not in songs:
        pytest.skip(f"this ffmpeg can't write {ext}")
    data = bytearray(songs[ext])
    data[len(data) // 2] ^= 0x55
    assert _fault(tmp_path, ext, bytes(data))


# ── the import ───────────────────────────────────────────────────────────────

def _import(tmp_path, monkeypatch, *, settings=None, **context_extra):
    """post_process_matched_download with a file that passes tier 1 and has a
    hole in it. returns (quarantine reasons, files decoded)"""
    source = tmp_path / "song.mp3"
    source.write_bytes(b"ID3")
    monkeypatch.setattr(file_integrity, "_check_audio_integrity_tier1",
                        lambda *_a, **_k: file_integrity.IntegrityResult(ok=True, checks={}))
    decoded, reasons = [], []
    monkeypatch.setattr(dc, "decode_fault",
                        lambda path, **_k: decoded.append(path) or "0.4s of the sound is damaged")
    monkeypatch.setattr(import_pipeline.config_manager, "get",
                        lambda key, default=None: (settings or {}).get(key, default))
    monkeypatch.setattr(import_pipeline, "_resolve_context_quality_profile", lambda ctx: {})
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda path, **_k: "MP3 320")
    monkeypatch.setattr(import_pipeline, "check_quality_target", lambda path, ctx: "stop here")
    monkeypatch.setattr(import_pipeline, "move_to_quarantine",
                        lambda path, ctx, reason, engine, trigger=None:
                        reasons.append((trigger, reason)) or "/q/x.quarantined")
    monkeypatch.setattr(import_pipeline, "_mark_task_quarantined", lambda *a, **k: None)
    monkeypatch.setattr(import_pipeline, "_requeue_quarantined_task_for_retry", lambda *a, **k: False)
    monkeypatch.setattr(import_pipeline, "_journal_pipeline_check", lambda _c, **e: True)
    monkeypatch.setitem(sys.modules, "core.acoustid_verification", types.SimpleNamespace(
        AcoustIDVerification=lambda *a, **k: None, VerificationResult=types.SimpleNamespace(FAIL="fail")))
    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {"track_info": {}, "task_id": None, "batch_id": None, "_download_username": "someone", **context_extra}
    import_pipeline.post_process_matched_download("ctx", context, str(source), runtime)
    return reasons, decoded, context


@pytest.mark.parametrize("saved", [{}, {"post_processing.verify_flac_decode": False}])
def test_a_damaged_download_goes_where_broken_files_go(tmp_path, monkeypatch, saved):
    """on without anyone asking, also where the old switch was saved as off;
    the wrapper takes _integrity_failure_msg to the next candidate"""
    reasons, _decoded, context = _import(tmp_path, monkeypatch, settings=saved)
    assert reasons == [("integrity", "Integrity check failed: The file is damaged: 0.4s of the sound is damaged")]
    assert context["_integrity_failure_msg"] == "The file is damaged: 0.4s of the sound is damaged"


def test_switched_off_it_isnt_decoded(tmp_path, monkeypatch):
    reasons, decoded, _ctx = _import(tmp_path, monkeypatch, settings={"post_processing.verify_decode": False})
    assert decoded == [] and [trigger for trigger, _reason in reasons] == ["quality"]


def test_the_persons_own_file_isnt_turned_away_for_it(tmp_path, monkeypatch):
    _reasons, decoded, _ctx = _import(tmp_path, monkeypatch, is_local_import=True)
    assert decoded == []


def test_a_new_install_has_it_on():
    from core.settings import ConfigManager
    assert ConfigManager.__new__(ConfigManager)._get_default_config()["post_processing"]["verify_decode"] is True
