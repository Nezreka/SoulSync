"""#2870: a live take of an album track passed the length check on the
longer-file allowance (#937) and AcoustID didn't know it, so it went in as
the album track. the two together now try the next candidate; each alone
still lets the file in."""

import sys
import types

import pytest

from core.imports import pipeline as import_pipeline
from core.imports.file_integrity import IntegrityResult, ran_longer_than_tolerance


def checks(actual, expected=257.0, tolerance=3.0):
    return {"actual_length_s": actual, "expected_length_s": expected, "length_tolerance_s": tolerance}


@pytest.mark.parametrize("c,want", [
    (checks(264.3), True),            # 7.3 s longer: only the allowance let it in
    (checks(259.0), False),           # inside the normal tolerance
    (checks(250.0), False),           # shorter is never "longer"
    ({}, False),                      # nothing measured
    ({"actual_length_s": 264.3}, False),
    (None, False),
])
def test_ran_longer_than_tolerance(c, want):
    assert ran_longer_than_tolerance(c) is want


class StopHere(Exception):
    pass


def _run(tmp_path, monkeypatch, *, actual, acoustid="skip", profile=None):
    """post_process_matched_download through AcoustID. returns the
    quarantine triggers; a file let through stops at the move as StopHere"""
    src = tmp_path / "13 - Monster.flac"
    src.write_bytes(b"fLaC")
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_kw: IntegrityResult(ok=True, checks=checks(actual)))
    monkeypatch.setattr(import_pipeline, "detect_broken_audio", lambda *_a, **_kw: None)
    # the profile always says: with no key the pipeline reads the global
    # config, which an earlier test may have left set
    prof = {"acoustid_required": False, **(profile or {})}
    monkeypatch.setattr(import_pipeline, "_resolve_context_quality_profile", lambda ctx: dict(prof))
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda fp, **_k: "FLAC 24bit/48kHz")
    monkeypatch.setattr(import_pipeline, "check_quality_target", lambda fp, ctx: None)
    triggers = []
    monkeypatch.setattr(import_pipeline, "move_to_quarantine",
                        lambda fp, ctx, reason, eng, trigger=None: triggers.append(trigger) or "/q/x.quarantined")
    monkeypatch.setattr(import_pipeline, "_mark_task_quarantined", lambda *a, **k: None)
    monkeypatch.setattr(import_pipeline, "_requeue_quarantined_task_for_retry", lambda *a, **k: False)
    monkeypatch.setattr(import_pipeline, "_journal_pipeline_check", lambda _c, **e: True)

    def stop(*_a, **_k):
        triggers.append("imported")      # past every gate: on to the move
        raise StopHere()
    monkeypatch.setattr(import_pipeline, "build_simple_download_destination", stop)

    class Verifier:
        def quick_check_available(self):
            return True, ""

        def verify_audio_file(self, *_a, **_k):
            return types.SimpleNamespace(value=acoustid), "Track not found in AcoustID database"
    monkeypatch.setitem(sys.modules, "core.acoustid_verification", types.SimpleNamespace(
        AcoustIDVerification=Verifier, VerificationResult=types.SimpleNamespace(FAIL="fail")))
    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {"track_info": {"name": "Monster", "artists": [{"name": "STARSET"}], "duration_ms": 257000},
               "original_search_result": {"title": "Monster"},
               "search_result": {"is_simple_download": True},
               "task_id": None, "batch_id": None, "_download_username": "someuser"}
    try:
        import_pipeline.post_process_matched_download("ctx", context, str(src), runtime)
    except StopHere:
        pass
    return triggers, context


def test_a_longer_file_acoustid_cant_confirm_tries_the_next_candidate(tmp_path, monkeypatch):
    triggers, context = _run(tmp_path, monkeypatch, actual=264.3)
    assert triggers == ["acoustid_unverified"]          # a doubt: approving it lets its siblings back
    assert "runs longer than expected" in context["_acoustid_message"]


def test_a_longer_file_acoustid_confirms_goes_in(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, actual=264.3, acoustid="pass")[0] == ["imported"]


def test_an_unconfirmed_file_of_the_right_length_goes_in(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, actual=256.3)[0] == ["imported"]


def test_the_profile_switch_off_lets_it_in(tmp_path, monkeypatch):
    triggers, _ = _run(tmp_path, monkeypatch, actual=264.3, profile={"reject_unconfirmed_longer": False})
    assert triggers == ["imported"]


def test_require_verified_keeps_its_own_message(tmp_path, monkeypatch):
    triggers, context = _run(tmp_path, monkeypatch, actual=264.3, profile={"acoustid_required": True})
    assert triggers == ["acoustid_unverified"]
    assert "require verified" in context["_acoustid_message"]


# ── AcoustID could not be asked: a rate limit, an outage ────────────────────

def test_only_verified_means_one_nobody_could_ask_about_is_held(tmp_path, monkeypatch):
    """the switch says only verified files come in, and 39 of 40 unchecked ones
    in one library had come in through a lookup that failed"""
    triggers, context = _run(tmp_path, monkeypatch, actual=256.3, acoustid="error",
                             profile={"acoustid_required": True})
    assert triggers == ["acoustid_unverified"]
    assert context["_acoustid_not_asked"] is True
    assert "could not be asked" in context["_acoustid_message"]


def test_without_the_switch_it_goes_in_for_review(tmp_path, monkeypatch):
    from core.matching.verification_status import UNVERIFIED, status_for_import
    triggers, context = _run(tmp_path, monkeypatch, actual=256.3, acoustid="error")
    assert triggers == ["imported"]
    assert status_for_import(context) == UNVERIFIED


def test_a_check_that_breaks_is_held_too(tmp_path, monkeypatch):
    def breaks(_context, **_k):
        raise RuntimeError("no such column")
    monkeypatch.setattr(import_pipeline, "get_import_clean_title", breaks)
    triggers, _ = _run(tmp_path, monkeypatch, actual=256.3, profile={"acoustid_required": True})
    assert triggers == ["acoustid_unverified"]


def test_the_profile_switch_is_on_until_turned_off(tmp_path):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "m.db"))
    pid = db.create_quality_profile("Mine", {"ranked_targets": []})
    listed = {p["id"]: p for p in db.list_quality_profiles()}
    assert listed[pid]["reject_unconfirmed_longer"] is True
    assert db.update_quality_profile(pid, {"ranked_targets": [], "reject_unconfirmed_longer": False})
    listed = {p["id"]: p for p in db.list_quality_profiles()}
    assert listed[pid]["reject_unconfirmed_longer"] is False
    with db._get_connection() as conn:   # what the pipeline reads (load_profile_by_id)
        row = conn.execute("SELECT * FROM quality_profiles WHERE id=?", (pid,)).fetchone()
    assert db._quality_profile_row_to_dict(row)["reject_unconfirmed_longer"] is False
    # absent is on, as lossless_verify (#2444): a page that never sends it can't turn it off
    assert db.update_quality_profile(pid, {"ranked_targets": []})
    assert {p["id"]: p for p in db.list_quality_profiles()}[pid]["reject_unconfirmed_longer"] is True
