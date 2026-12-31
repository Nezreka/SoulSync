"""#3029 (PfannkuchenWolf): one damaged frame at the end of a flac. fpcalc
printed the whole fingerprint and left with 3, pyacoustid threw it away, and the
file stayed unverified for good. the Corrupt File Detector wanted it downloaded
again, and the next copy had the same flaw."""

from __future__ import annotations

import subprocess
import sys
import types
from types import SimpleNamespace

import pytest

import core.acoustid_client as acc
import core.repair_jobs.audio_corruption_detector as detector
from core.acoustid_client import AcoustIDClient

SAID = b"DURATION=90\nFINGERPRINT=AQACyaKYSBmJ\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """pyacoustid as it is about such a file"""
    fake, looked_up = types.ModuleType("acoustid"), []
    for name in ("WebServiceError", "FingerprintGenerationError"):
        setattr(fake, name, type(name, (Exception,), {}))
    fake.NoBackendError = type("NoBackendError", (fake.FingerprintGenerationError,), {})

    def refuse(*_a, **_k):
        raise fake.FingerprintGenerationError("fpcalc exited with status 3")

    def lookup(key, fingerprint, duration, *_a, **_k):
        looked_up.append((fingerprint, duration))
        return {"status": "ok", "results": [{"id": "r", "score": 0.98, "recordings": [
            {"id": "mbid-1", "title": "Chitty", "duration": 90, "artists": [{"name": "QUEENDOM"}]}]}]}

    fake.match = fake.fingerprint_file = refuse
    fake.lookup = lookup
    fake.parse_lookup_result = lambda _answer: []
    monkeypatch.setitem(sys.modules, "acoustid", fake)
    monkeypatch.setattr(acc, "ACOUSTID_AVAILABLE", True)
    monkeypatch.setattr(acc, "FPCALC_PATH", "/usr/bin/fpcalc")
    path = tmp_path / "a.flac"
    path.write_bytes(b"not audio")
    made = AcoustIDClient()
    made._api_key = "testkey123"
    return SimpleNamespace(ask=lambda: made.lookup_with_status(str(path)), looked_up=looked_up, fake=fake)


def fpcalc(monkeypatch, answers):
    """``answers``: with -ignore-errors, and without"""
    ran = []

    def run(command, **_k):
        ran.append(command)
        code, out = answers["-ignore-errors" in command]
        return SimpleNamespace(returncode=code, stdout=out, stderr=b"ERROR: Error decoding the audio source")

    monkeypatch.setattr(acc.subprocess, "run", run)
    return ran


def test_what_fpcalc_printed_is_looked_up(client, monkeypatch):
    fpcalc(monkeypatch, {True: (0, SAID), False: (3, SAID)})
    found = client.ask()
    assert found["status"] == "ok" and found["recording_mbids"] == ["mbid-1"]
    assert client.looked_up == [(b"AQACyaKYSBmJ", 90.0)]


def test_an_older_fpcalc_without_the_option_works_too(client, monkeypatch):
    ran = fpcalc(monkeypatch, {True: (2, b"ERROR: unknown option"), False: (3, SAID)})
    assert client.ask()["status"] == "ok" and len(ran) == 2


def test_the_persons_own_key_too(client, monkeypatch):
    fpcalc(monkeypatch, {True: (0, SAID), False: (3, SAID)})
    monkeypatch.setattr(AcoustIDClient, "user_key", property(lambda self: "user-key"))
    asked = []
    monkeypatch.setattr(acc.acoustid_account, "lookup",
                        lambda fp, seconds, *_a: asked.append((fp, seconds)) or {"status": "ok", "results": []})
    assert client.ask()["status"] == "no_match" and asked == [(b"AQACyaKYSBmJ", 90.0)]


@pytest.mark.parametrize("out", [b"", b"DURATION=90\n", b"FINGERPRINT=AQAC\n", b"DURATION=0\nFINGERPRINT=AQAC\n"])
def test_half_an_answer_is_none(client, monkeypatch, out):
    fpcalc(monkeypatch, {True: (3, out), False: (3, out)})
    assert client.ask()["status"] == "fingerprint_error" and not client.looked_up


def test_an_fpcalc_that_hangs_is_none(client, monkeypatch):
    def run(command, **_k):
        raise subprocess.TimeoutExpired(command, 300)
    monkeypatch.setattr(acc.subprocess, "run", run)
    assert client.ask()["status"] == "fingerprint_error"


# ── the Corrupt File Detector ───────────────────────────────────────────────

def says(monkeypatch, stderr, total=4010344):
    monkeypatch.setattr(detector.shutil, "which", lambda name: "/usr/bin/flac" if name == "flac" else None)
    monkeypatch.setattr(detector.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=1, stderr=stderr, stdout=""))
    import mutagen.flac
    monkeypatch.setattr(mutagen.flac, "FLAC", lambda _path: SimpleNamespace(
        info=SimpleNamespace(total_samples=total, sample_rate=44100)))
    return detector.check_flac_integrity("/x.flac")


def lost(samples):
    return ("x.flac: *** Got error code 0:FLAC__STREAM_DECODER_ERROR_STATUS_LOST_SYNC "
            f"after processing {samples} samples")


@pytest.mark.parametrize("samples", [4010344, 4010344 - 4096])
def test_a_song_that_plays_to_its_end_is_left_alone(monkeypatch, samples):
    assert says(monkeypatch, lost(samples)) == (True, "")


def test_damage_in_the_middle_says_where(monkeypatch):
    ok, reason = says(monkeypatch, lost(2005172))
    assert not ok and "LOST_SYNC" in reason and reason.endswith("(at 0:45 of 1:30)")


def test_half_a_second_gone_is_damage(monkeypatch):
    assert says(monkeypatch, lost(4010344 - 22050))[0] is False


@pytest.mark.parametrize("stderr, total", [("x.flac: ERROR, MD5 signature mismatch", 4010344), (lost(4010344), 0)])
def test_without_a_place_or_a_length_it_stays_damaged(monkeypatch, stderr, total):
    assert says(monkeypatch, stderr, total) == (False, stderr)
