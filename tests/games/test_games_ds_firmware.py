"""#2731: a DS firmware dump is different on every console (owner name,
settings, wi-fi), so it's checked by its header, not a hash list, and it's
optional: melonDS boots games without it."""

from __future__ import annotations

import hashlib
from pathlib import Path

from core.games.bios import _evaluate_system_from_entries, _scan_bios_root, classify_bios_bytes


def _fw(model: bytes = b"MACP", size: int = 262144, seed: bytes = b"a") -> bytes:
    body = bytearray(hashlib.sha256(seed).digest() * (size // 32))
    body[8:12] = model
    return bytes(body)


def _nds(tmp_path: Path, firmware: bytes | None) -> dict:
    d = tmp_path / "NDS"
    d.mkdir(parents=True, exist_ok=True)
    if firmware is not None:
        (d / "firmware.bin").write_bytes(firmware)
    return _evaluate_system_from_entries("nds", tmp_path, _scan_bios_root(tmp_path))[0]


def _fw_row(nds: dict) -> dict:
    return next(f for f in nds["files"] if f["filename"] == "firmware.bin")


def test_any_consoles_firmware_dump_verifies_by_its_header(tmp_path):
    # the two hashes in the report are two consoles' dumps; any real one passes
    for i, model in enumerate((b"MACP", b"MACh", b"XBOO")):
        row = _fw_row(_nds(tmp_path / str(i), _fw(model, seed=bytes([i]))))
        assert row["status"] == "verified" and row["matched_by"] == "firmware_header"


def test_firmware_is_optional_and_an_unknown_file_stays_unverified(tmp_path):
    missing = _fw_row(_nds(tmp_path / "a", None))
    assert missing["status"] == "missing" and missing["required"] is False
    junk = _fw_row(_nds(tmp_path / "b", b"\0" * 262144))
    assert junk["status"] == "present_but_wrong"
    wrong_size = _fw_row(_nds(tmp_path / "c", _fw(size=1000)))
    assert wrong_size["status"] == "present_but_wrong"


def test_an_uploaded_firmware_dump_is_recognised():
    hit = classify_bios_bytes("whatever.bin", _fw(b"MACh"))
    assert hit and hit["system"] == "nds" and hit["canonical_filename"] == "firmware.bin"
    assert classify_bios_bytes("x.bin", b"\0" * 262144) is None
