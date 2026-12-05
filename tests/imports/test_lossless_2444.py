"""#2444: the lossless check judged a whole song on one 30 s slice, and
quarantined an official Tidal FLAC so the next candidate (a soulseek MP3)
replaced it. now three slices must all show the cut, a file from an official
store is kept with the doubt logged, and the check has its own switch."""
import sys
import types

import pytest

from core.imports import lossless_check as lc
from core.imports import pipeline as import_pipeline

CUT = (-54.0, -91.0)        # the wall a 128 kbps encoder leaves
BRIGHT = (-52.7, -43.9)     # real top end


# ── the slices ──────────────────────────────────────────────────────────────

def test_every_slice_showing_the_cut_is_a_transcode():
    reason = lc.judge_slices([CUT, CUT, CUT])
    assert reason and "all 3 parts" in reason


def test_one_bright_slice_clears_the_song():
    assert lc.judge_slices([CUT, BRIGHT, CUT]) is None


def test_quiet_slices_say_nothing_and_one_reading_is_not_enough():
    assert lc.judge_slices([CUT, (None, None), (None, None)]) is None


def test_a_song_too_short_for_more_than_one_slice_is_judged_on_it():
    assert lc.judge_slices([CUT])


def _fake_file(monkeypatch, length, levels_by_start):
    """detect_lossy_transcode on a file whose slices measure as given"""
    monkeypatch.setattr("core.imports.silence._ffmpeg_available", lambda: True)
    info = types.SimpleNamespace(length=length, sample_rate=48000)
    monkeypatch.setattr("mutagen.File", lambda *_a, **_k: types.SimpleNamespace(info=info))
    asked = []

    def band(path, start, filters):
        asked.append(start)
        mid, top = levels_by_start(start)
        return top if filters.startswith("highpass=f=19500") else mid

    monkeypatch.setattr(lc, "_band_level", band)
    return asked


def test_the_reported_song_with_a_dark_stretch_now_passes(monkeypatch):
    """A New Day, 205 s: dark where the old single slice sat, bright elsewhere"""
    asked = _fake_file(monkeypatch, 205.0, lambda start: BRIGHT if start > 100 else CUT)
    assert lc.detect_lossy_transcode("/m/A New Day.flac") is None
    assert len(set(asked)) >= 2


def test_a_real_transcode_is_still_caught_across_the_song(monkeypatch):
    asked = _fake_file(monkeypatch, 205.0, lambda start: CUT)
    reason = lc.detect_lossy_transcode("/m/fake.flac")
    assert reason and "lossy source" in reason
    assert sorted(set(asked)) == [41.0, 102.5, 164.0]


@pytest.mark.parametrize("source,official", [
    ("tidal", True), ("Qobuz", True), ("hifi", True), ("deezer_dl", True), ("amazon", True),
    ("someuser123", False), ("torrent", False), ("usenet", False), ("youtube", False), (None, False),
])
def test_official_stores(source, official):
    assert lc.is_official_store(source) is official


# ── the pipeline ────────────────────────────────────────────────────────────

def _run(tmp_path, monkeypatch, *, source, lossless_verify=True):
    """post_process_matched_download up to the quality gate, with deep verify
    on and the lossless check saying 'transcode'. returns the quarantine
    triggers (the quality gate is made to stop the run as 'quality')."""
    src = tmp_path / "song.flac"
    src.write_bytes(b"fLaC")
    from core.imports.file_integrity import IntegrityResult
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_kw: IntegrityResult(ok=True, checks={}))
    monkeypatch.setattr(import_pipeline, "detect_broken_audio", lambda *_a, **_kw: None)
    monkeypatch.setattr(import_pipeline, "_resolve_context_quality_profile",
                        lambda ctx: {"deep_audio_verify": True, "lossless_verify": lossless_verify})
    looked = []
    monkeypatch.setattr(lc, "detect_lossy_transcode",
                        lambda fp: looked.append(fp) or "lossless file made from a lossy source")
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda fp, **_k: "FLAC 24bit/48kHz")
    monkeypatch.setattr(import_pipeline, "check_quality_target", lambda fp, ctx: "stop here")
    triggers = []
    monkeypatch.setattr(import_pipeline, "move_to_quarantine",
                        lambda fp, ctx, reason, eng, trigger=None: triggers.append(trigger) or "/q/x.quarantined")
    monkeypatch.setattr(import_pipeline, "_mark_task_quarantined", lambda *a, **k: None)
    monkeypatch.setattr(import_pipeline, "_requeue_quarantined_task_for_retry", lambda *a, **k: False)
    monkeypatch.setattr(import_pipeline, "_journal_pipeline_check", lambda _c, **e: True)
    monkeypatch.setitem(sys.modules, "core.acoustid_verification", types.SimpleNamespace(
        AcoustIDVerification=lambda *a, **k: None, VerificationResult=types.SimpleNamespace(FAIL="fail")))
    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {"track_info": {}, "task_id": None, "batch_id": None, "_download_username": source}
    import_pipeline.post_process_matched_download("ctx", context, str(src), runtime)
    return triggers, looked, context


def test_a_tidal_flac_is_kept_with_the_doubt_noted(tmp_path, monkeypatch):
    triggers, looked, context = _run(tmp_path, monkeypatch, source="tidal")
    assert looked                                  # it was checked
    assert "silence" not in triggers               # not quarantined by the audio guard
    assert "lossy source" in context["_lossless_doubt"]


def test_a_soulseek_flac_made_from_an_mp3_is_still_turned_away(tmp_path, monkeypatch):
    triggers, looked, _ctx = _run(tmp_path, monkeypatch, source="someuser123")
    assert triggers == ["silence"]


def test_the_lossless_switch_off_skips_only_that_check(tmp_path, monkeypatch):
    triggers, looked, _ctx = _run(tmp_path, monkeypatch, source="someuser123", lossless_verify=False)
    assert looked == []
    assert "silence" not in triggers


# ── the profile column ──────────────────────────────────────────────────────

def test_the_profile_switch_is_on_until_turned_off(tmp_path):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "m.db"))
    pid = db.create_quality_profile("Mine", {"ranked_targets": [], "deep_audio_verify": True})
    assert pid
    listed = {p["id"]: p for p in db.list_quality_profiles()}
    assert listed[pid]["lossless_verify"] is True       # never set: on
    assert db.update_quality_profile(pid, {"ranked_targets": [], "deep_audio_verify": True,
                                           "lossless_verify": False})
    listed = {p["id"]: p for p in db.list_quality_profiles()}
    assert listed[pid]["lossless_verify"] is False
    # an older page that doesn't send the key leaves it on, it never turns it off
    assert db.update_quality_profile(pid, {"ranked_targets": [], "deep_audio_verify": True})
    assert {p["id"]: p for p in db.list_quality_profiles()}[pid]["lossless_verify"] is True
