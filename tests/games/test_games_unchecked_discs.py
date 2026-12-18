"""A disc without a decoder is different from one that failed verification."""

import hashlib
from pathlib import Path

import pytest

from core.games.acquisition import GamesAcquisition
from core.games.hashing import hash_download_candidate
from core.games.settings import GamesSettings
from core.games.systems import SYSTEM_SPECS
from database.games_database import GamesDatabase
from tests.games.test_games_chd_and_downloads_meta import _make_fake_chd_v5


@pytest.fixture
def no_tools(monkeypatch):
    monkeypatch.setattr("core.games.hashing.find_chdman", lambda: None)
    monkeypatch.setattr("core.games.hashing.find_dolphin_tool", lambda explicit=None: None)


def _download(tmp_path, system, path, **extra):
    db = GamesDatabase(str(tmp_path / "games.db"))
    db.set_setting("library_folder", str(tmp_path / "library"))
    sid = db.upsert_system(system, system, dat_source="redump")
    name = "Example (USA)"
    db.sync_system_catalog(sid, [{"name": name, "region": "USA", "roms": [{
        "name": name + ".iso", "size": 4096, "sha1": hashlib.sha1(b"original").hexdigest(),
    }]}])
    gid = db.list_games(sid)[0]["id"]
    dl = db.create_download({"game_id": gid, "system_code": system, "source": "soulseek",
                             "release_title": path.name, "status": "downloading", **extra})
    acq = GamesAcquisition(db, GamesSettings(db))
    result = acq.verify_and_file_download(dl["id"], path)
    return result, db.owned_files_for_game(gid)


@pytest.mark.parametrize("system,ext,prefix", [
    ("gc", "rvz", b"RVZ\x01"),
    ("gc", "wia", b"WIA\x01"),
    ("gc", "gcz", b"\x01\xc0\x0b\xb1"),
    ("gc", "ciso", b"CISO" + (2097152).to_bytes(4, "little")),
    ("psp", "cso", b"CISO" + bytes(12) + (2048).to_bytes(4, "little")),
    ("psx", "ecm", b"ECM\0"),
    ("psx", "pbp", b"\0PBP" + bytes(32) + (40).to_bytes(4, "little") + b"PSISOIMG"),
    pytest.param("xbox", "xiso", bytes(65536) + b"MICROSOFT*XBOX*MEDIA", id="xbox-xiso"),
    ("ps2", "chd", None),
])
def test_unchecked_disc_keeps_format_bytes_and_honest_status(tmp_path, no_tools, system, ext, prefix):
    path = tmp_path / f"Example (USA).{ext}"
    if prefix is None:
        _make_fake_chd_v5(path, raw_sha1_hex=hashlib.sha1(b"original").hexdigest())
        prefix = path.read_bytes()
    payload = prefix + bytes(4096)
    path.write_bytes(payload)
    result, owned = _download(tmp_path, system, path)
    assert result["outcome"] == "unchecked_and_filed", result
    assert owned and owned[0]["unchecked"], result
    assert result["download"]["verification_status"] == "unchecked"
    dest = Path(owned[0]["path"])
    assert dest.suffix == path.suffix and dest.read_bytes() == payload


@pytest.mark.parametrize("name,system,extra", [
    ("Other (USA).cso", "psp", {}),
    ("Example (Japan).cso", "psp", {}),
    ("Example (USA) (Rev 1).cso", "psp", {}),
    ("Example (USA) (Disc 2).cso", "psp", {}),
    ("Example (USA).cso", "ps2", {}),
    ("Example (USA).cso", "psp", {"is_upgrade": 1}),
    ("Example (USA).iso", "psp", {}),
    ("Example (USA).nes", "nes", {}),
    ("Example (USA).chd", "ps2", {}),
])
def test_no_filename_override(tmp_path, no_tools, name, system, extra):
    path = tmp_path / name
    path.write_bytes(b"CISO" + bytes(12) + (2048).to_bytes(4, "little") + bytes(4096))
    if name.endswith(".chd"):
        _make_fake_chd_v5(path, raw_sha1_hex=hashlib.sha1(b"different").hexdigest())
        with path.open("ab") as fh:
            fh.write(bytes(4096))
    result, owned = _download(tmp_path, system, path, **extra)
    assert not owned, result


def test_invalid_header_is_never_unchecked(tmp_path, no_tools):
    path = tmp_path / "Example (USA).rvz"
    path.write_bytes(b"not a disc" * 200)
    candidates, errors = hash_download_candidate(path, "gc")
    assert errors and not candidates


@pytest.mark.parametrize("system,ext", [
    (spec.code, ext) for spec in SYSTEM_SPECS for ext in spec.extensions
    if ext not in {".chd", ".rvz", ".wia", ".gcz", ".cso", ".ciso", ".ecm", ".pbp", ".xiso"}
])
def test_native_formats_still_use_content_hashes(tmp_path, system, ext):
    path = tmp_path / ("Example" + ext)
    data = bytes(32768)
    path.write_bytes(data)
    candidates, errors = hash_download_candidate(path, system)
    assert not errors and len(candidates) == 1
    assert not candidates[0].unchecked
    assert candidates[0].hashes.sha1 == hashlib.sha1(data).hexdigest()
