"""#2891: the AcoustID Scanner's worker grew to the container's 3 GB limit in
a few minutes and was killed every run, taking the app with it. with the
chromaprint library installed next to fpcalc (the docker image has both),
pyacoustid decoded every file inside the app. fingerprinting now runs in an
fpcalc process whenever there is one."""

from __future__ import annotations

import sys
import types

import core.acoustid_client as acc
from core.acoustid_client import AcoustIDClient


def _fake(monkeypatch, seen):
    fake = types.ModuleType("acoustid")
    for name in ("WebServiceError", "NoBackendError", "FingerprintGenerationError"):
        setattr(fake, name, type(name, (Exception,), {}))
    fake.parse_lookup_result = lambda raw: []

    def match(api_key, path, parse=True, **kw):
        seen.append(("match", kw.get("force_fpcalc")))
        return {"status": "ok", "results": []} if not parse else []

    def fingerprint_file(path, **kw):
        seen.append(("fingerprint_file", kw.get("force_fpcalc")))
        return 180.0, "AQAD"

    fake.match, fake.fingerprint_file = match, fingerprint_file
    monkeypatch.setitem(sys.modules, "acoustid", fake)
    monkeypatch.setattr(acc, "ACOUSTID_AVAILABLE", True)
    client = AcoustIDClient()
    client._api_key = "testkey123"
    return client


def test_the_lookup_fingerprints_in_fpcalc_when_there_is_one(tmp_path, monkeypatch):
    f = tmp_path / "a.flac"
    f.write_bytes(b"not audio")
    seen = []
    client = _fake(monkeypatch, seen)
    monkeypatch.setattr(acc, "FPCALC_PATH", "/usr/bin/fpcalc")
    client.lookup_with_status(str(f))
    assert seen and all(force is True for _name, force in seen), seen

    seen.clear()
    monkeypatch.setattr(acc, "FPCALC_PATH", None)  # only the library: pyacoustid's own choice
    client.lookup_with_status(str(f))
    assert seen and all(force is False for _name, force in seen), seen


def test_a_users_own_key_fingerprints_in_fpcalc_too(tmp_path, monkeypatch):
    f = tmp_path / "a.flac"
    f.write_bytes(b"not audio")
    seen = []
    client = _fake(monkeypatch, seen)
    monkeypatch.setattr(acc, "FPCALC_PATH", "/usr/bin/fpcalc")
    monkeypatch.setattr(AcoustIDClient, "user_key", property(lambda self: "user-key"))
    monkeypatch.setattr(acc.acoustid_account, "lookup", lambda *a, **k: {"status": "ok", "results": []})
    client.lookup_with_status(str(f))
    assert ("fingerprint_file", True) in seen


def test_the_giveback_fingerprint_runs_in_fpcalc(tmp_path, monkeypatch):
    from core.giveback import acoustid_submit
    seen = []
    _fake(monkeypatch, seen)
    monkeypatch.setattr(acc, "FPCALC_PATH", "/usr/bin/fpcalc")
    f = tmp_path / "a.flac"
    f.write_bytes(b"not audio")
    acoustid_submit.fingerprint(str(f))
    assert ("fingerprint_file", True) in seen
