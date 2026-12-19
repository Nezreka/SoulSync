"""Tests for CHD Redump DAT verification/filing and Games download card metadata."""

from __future__ import annotations

import hashlib
import io
import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from api.games.downloads import public_download
from core.games.acquisition import GamesAcquisition
from core.games.hashing import (
    RomHashes,
    hash_chd_candidate,
    hash_stream,
    read_chd_header,
)
from core.games.organization import file_verified_rom
from core.games.scanner import STATUS_VERIFIED, _identify_candidate
from core.games.search import GameSearchCandidate
from core.games.service import GamesLibrary
from core.games.settings import GamesSettings
from database.games_database import GamesDatabase


def _make_fake_chd_v5(
    path: Path,
    *,
    raw_sha1_hex: str,
    logical_bytes: int = 4096,
    cd_tracks: int = 0,
    compressors: tuple[bytes, ...] = (b"cdlz", b"cdzl", b"cdfl", b"\x00\x00\x00\x00"),
) -> Path:
    """Write a syntactically valid CHD v5 header (+ optional CHT2 metadata chain)."""
    hdr = bytearray(124)
    hdr[0:8] = b"MComprHD"
    struct.pack_into(">II", hdr, 8, 124, 5)
    for idx, comp in enumerate(compressors[:4]):
        hdr[16 + idx * 4 : 20 + idx * 4] = comp.ljust(4, b"\x00")[:4]

    meta_offset = 124 if cd_tracks > 0 else 0
    struct.pack_into(">QQQ", hdr, 32, logical_bytes, 0, meta_offset)
    struct.pack_into(">II", hdr, 56, 19584 if cd_tracks else 2048, 2448 if cd_tracks else 2048)
    hdr[64:84] = bytes.fromhex(raw_sha1_hex)
    hdr[84:104] = hashlib.sha1(b"chd-meta-" + path.name.encode()).digest()

    payload = bytearray(hdr)
    for t in range(cd_tracks):
        text = f"TRACK:{t + 1} TYPE:MODE2_RAW SUBTYPE:NONE FRAMES:100".encode("ascii")
        next_off = len(payload) + 16 + len(text) if (t + 1) < cd_tracks else 0
        mhdr = bytearray(16)
        mhdr[0:4] = b"CHT2"
        mhdr[4] = 0x01
        mhdr[5] = (len(text) >> 16) & 0xFF
        struct.pack_into(">H", mhdr, 6, len(text) & 0xFFFF)
        struct.pack_into(">Q", mhdr, 8, next_off)
        payload.extend(mhdr)
        payload.extend(text)

    path.write_bytes(bytes(payload))
    return path


def _hashes_for_bytes(data: bytes) -> RomHashes:
    return hash_stream(io.BytesIO(data))


def test_read_chd_v5_header_dvd_and_cd(tmp_path: Path):
    iso_sha1 = hashlib.sha1(b"ps2-iso-bytes").hexdigest()
    dvd_chd = _make_fake_chd_v5(
        tmp_path / "Game (USA).chd",
        raw_sha1_hex=iso_sha1,
        logical_bytes=20480,
        cd_tracks=0,
        compressors=(b"lzma", b"zlib", b"huff", b"flac"),
    )
    hdr = read_chd_header(dvd_chd)
    assert hdr is not None
    assert hdr.version == 5
    assert hdr.is_cd is False
    assert hdr.track_count == 0
    assert hdr.raw_sha1 == iso_sha1
    assert hdr.logical_bytes == 20480

    cd_chd = _make_fake_chd_v5(
        tmp_path / "Twisted Metal (USA).chd",
        raw_sha1_hex=hashlib.sha1(b"whole-cd").hexdigest(),
        logical_bytes=19584 * 4,
        cd_tracks=2,
    )
    cd_hdr = read_chd_header(cd_chd)
    assert cd_hdr is not None
    assert cd_hdr.is_cd is True
    assert cd_hdr.track_count == 2


def test_chd_without_chdman_reports_clear_tool_error_not_bad_dump(tmp_path: Path, monkeypatch):
    chd_path = _make_fake_chd_v5(
        tmp_path / "Twisted Metal (USA).chd",
        raw_sha1_hex=hashlib.sha1(b"whole-cd").hexdigest(),
        cd_tracks=2,
    )
    monkeypatch.setattr("core.games.hashing.find_chdman", lambda explicit=None: None)
    cands, failures = hash_chd_candidate(chd_path, "psx")
    assert cands == []
    assert len(failures) == 1
    assert "chdman is required" in failures[0][1]


def test_chd_verify_failure_is_rejected(tmp_path: Path):
    chd_path = _make_fake_chd_v5(
        tmp_path / "Corrupt (USA).chd",
        raw_sha1_hex=hashlib.sha1(b"corrupt").hexdigest(),
        cd_tracks=0,
    )
    fake_bin = tmp_path / "chdman"
    fake_bin.write_text("", encoding="utf-8")

    def fake_runner(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="Error verifying hunk 42")

    cands, failures = hash_chd_candidate(
        chd_path, "ps2", chdman_bin=str(fake_bin), runner=fake_runner
    )
    assert cands == []
    assert len(failures) == 1
    assert "integrity check failed" in failures[0][1].lower()


def test_dvd_chd_verifies_via_raw_sha1_and_files_as_chd(tmp_path: Path):
    db = GamesDatabase(str(tmp_path / "games.db"))
    sys_id = db.upsert_system("ps2", "Sony PlayStation 2", dat_source="redump")
    iso_bytes = b"A" * 4096
    iso_h = _hashes_for_bytes(iso_bytes)
    db.sync_system_catalog(
        sys_id,
        [
            {
                "name": "Shadow of the Colossus (USA)",
                "region": "USA",
                "roms": [
                    {
                        "name": "Shadow of the Colossus (USA).iso",
                        "size": iso_h.size,
                        "crc32": iso_h.crc32,
                        "md5": iso_h.md5,
                        "sha1": iso_h.sha1,
                    }
                ],
            }
        ],
    )

    chd_path = _make_fake_chd_v5(
        tmp_path / "download.chd",
        raw_sha1_hex=iso_h.sha1,
        logical_bytes=iso_h.size + 2048,  # simulated hunk padding
        cd_tracks=0,
    )
    fake_bin = tmp_path / "chdman"
    fake_bin.write_text("", encoding="utf-8")

    def fake_runner(cmd, **kwargs):
        assert cmd[1] == "verify"
        return SimpleNamespace(returncode=0, stdout="Raw SHA1 verification successful!", stderr="")

    cands, failures = hash_chd_candidate(
        chd_path, "ps2", chdman_bin=str(fake_bin), runner=fake_runner
    )
    assert failures == []
    assert len(cands) == 1
    scan = _identify_candidate(db, sys_id, chd_path, cands[0])
    assert scan.status == STATUS_VERIFIED
    assert scan.game_name == "Shadow of the Colossus (USA)"
    assert scan.container_format == "chd"

    lib_root = tmp_path / "library"
    dest, already = file_verified_rom(db, scan, lib_root, "ps2")
    assert already is False
    assert dest.name == "Shadow of the Colossus (USA).chd"
    assert dest.is_file()
    assert db.game_is_owned(scan.game_id) is True


def test_multitrack_ps1_chd_verifies_and_marks_all_tracks_owned(tmp_path: Path, monkeypatch):
    db = GamesDatabase(str(tmp_path / "games.db"))
    settings = GamesSettings(db)
    lib_root = tmp_path / "library"
    db.set_setting("library_folder", str(lib_root))

    sys_id = db.upsert_system("psx", "Sony PlayStation", dat_source="redump")
    track1 = b"DATA-TRACK-1-" * 200
    track2 = b"AUDIO-TRACK-2-" * 200
    t1_h = _hashes_for_bytes(track1)
    t2_h = _hashes_for_bytes(track2)
    cue_h = _hashes_for_bytes(b"FILE \"Twisted Metal (USA) (Track 1).bin\" BINARY\n")

    db.sync_system_catalog(
        sys_id,
        [
            {
                "name": "Twisted Metal (USA)",
                "region": "USA",
                "roms": [
                    {
                        "name": "Twisted Metal (USA).cue",
                        "size": cue_h.size,
                        "crc32": cue_h.crc32,
                        "md5": cue_h.md5,
                        "sha1": cue_h.sha1,
                    },
                    {
                        "name": "Twisted Metal (USA) (Track 1).bin",
                        "size": t1_h.size,
                        "crc32": t1_h.crc32,
                        "md5": t1_h.md5,
                        "sha1": t1_h.sha1,
                    },
                    {
                        "name": "Twisted Metal (USA) (Track 2).bin",
                        "size": t2_h.size,
                        "crc32": t2_h.crc32,
                        "md5": t2_h.md5,
                        "sha1": t2_h.sha1,
                    },
                ],
            }
        ],
    )

    # Create a 0-ROM IGDB stub row (just like Get-modal direct grab does) with metadata!
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO games (system_id, name, catalog_source) VALUES (?, ?, 'wishlist')",
            (sys_id, "Twisted Metal"),
        )
        stub_game_id = int(cur.lastrowid)
        conn.commit()
    db.upsert_metadata(
        stub_game_id,
        {
            "igdb_id": 7711,
            "cover_url": "https://images.igdb.com/igdb/image/upload/t_cover_big/co_tm.jpg",
            "release_date": "1995-11-05",
            "developer": "SingleTrac",
            "publisher": "Sony Computer Entertainment",
            "rating": 75.4,
            "summary": "Vehicular combat classic.",
            "genres": json.dumps(["Fighting", "Racing"]),
        },
    )

    chd_path = tmp_path / "dl" / "Twisted Metal (USA).chd"
    chd_path.parent.mkdir(parents=True, exist_ok=True)
    _make_fake_chd_v5(
        chd_path,
        raw_sha1_hex=hashlib.sha1(track1 + track2).hexdigest(),
        cd_tracks=2,
    )

    fake_bin = tmp_path / "chdman"
    fake_bin.write_text("", encoding="utf-8")

    def fake_runner(cmd, **kwargs):
        if cmd[1] == "verify":
            return SimpleNamespace(returncode=0, stdout="OK", stderr="")
        if cmd[1] == "extractcd":
            out_cue = Path(cmd[cmd.index("-o") + 1])
            (out_cue.parent / "disc (Track 1).bin").write_bytes(track1)
            (out_cue.parent / "disc (Track 2).bin").write_bytes(track2)
            out_cue.write_text("FILE \"disc (Track 1).bin\" BINARY\n", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="Extraction complete", stderr="")
        raise AssertionError(f"unexpected chdman invocation: {cmd}")

    monkeypatch.setattr("core.games.hashing.find_chdman", lambda explicit=None: str(fake_bin))
    monkeypatch.setattr("core.games.hashing.subprocess.run", fake_runner)

    dl = db.create_download(
        {
            "game_id": stub_game_id,
            "system_code": "psx",
            "source": "soulseek",
            "release_title": "Twisted Metal (USA).chd",
            "username": "retro_peer",
            "size_bytes": chd_path.stat().st_size,
            "status": "downloading",
        }
    )

    acq = GamesAcquisition(db, settings)
    res = acq.verify_and_file_download(dl["id"], chd_path)
    assert res["outcome"] == "verified_and_filed"

    filed_dl = res["download"]
    real_game_id = filed_dl["game_id"]
    assert real_game_id != stub_game_id
    assert db.game_is_owned(real_game_id) is True

    # All 3 Redump ROMs (.cue, Track 1, Track 2) point to the single filed .chd.
    owned_rows = db.owned_files_for_game(real_game_id)
    assert len(owned_rows) == 3
    dest_paths = {Path(r["path"]) for r in owned_rows}
    assert len(dest_paths) == 1
    dest = next(iter(dest_paths))
    assert dest.name == "Twisted Metal (USA).chd"
    assert dest.is_file()
    # Must NOT write a bogus single-disc .m3u referencing the same .chd 3 times.
    assert not list(dest.parent.glob("*.m3u"))

    # Stub IGDB metadata must have carried over to the real DAT game_id!
    proj = public_download(filed_dl)
    assert proj["boxart_url"] == "https://images.igdb.com/igdb/image/upload/t_cover_big/co_tm.jpg"
    assert proj["release_year"] == "1995"
    assert proj["developer"] == "SingleTrac"
    assert proj["publisher"] == "Sony Computer Entertainment"
    assert proj["rating"] == 75.4
    assert proj["genres"] == ["Fighting", "Racing"]
    assert proj["username"] == "retro_peer"
    assert "dest_path" not in proj
    assert "boxart_path" not in proj


def test_multitrack_chd_fallback_cue_slicing_without_splitbin(tmp_path: Path):
    """When older chdman rejects -sb and outputs one merged .bin + .cue, CUE slicing verifies."""
    track1 = b"\x11" * (2352 * 2)  # 2 sectors
    track2 = b"\x22" * (2352 * 3)  # 3 sectors
    t1_h = _hashes_for_bytes(track1)
    t2_h = _hashes_for_bytes(track2)

    chd_path = _make_fake_chd_v5(
        tmp_path / "Game (USA).chd",
        raw_sha1_hex=hashlib.sha1(track1 + track2).hexdigest(),
        cd_tracks=2,
    )
    fake_bin = tmp_path / "chdman"
    fake_bin.write_text("", encoding="utf-8")

    def fake_runner(cmd, **kwargs):
        if cmd[1] == "verify":
            return SimpleNamespace(returncode=0, stdout="OK", stderr="")
        if cmd[1] == "extractcd" and "-sb" in cmd:
            return SimpleNamespace(returncode=1, stdout="", stderr="Error: unknown option -sb")
        if cmd[1] == "extractcd":
            out_cue = Path(cmd[cmd.index("-o") + 1])
            (out_cue.parent / "disc.bin").write_bytes(track1 + track2)
            out_cue.write_text(
                'FILE "disc.bin" BINARY\n'
                "  TRACK 01 MODE2/2352\n"
                "    INDEX 01 00:00:00\n"
                "  TRACK 02 AUDIO\n"
                "    INDEX 01 00:00:02\n",
                encoding="utf-8",
            )
            return SimpleNamespace(returncode=0, stdout="OK", stderr="")
        raise AssertionError(cmd)

    cands, failures = hash_chd_candidate(
        chd_path, "psx", chdman_bin=str(fake_bin), runner=fake_runner
    )
    assert failures == []
    assert [c.hashes.sha1 for c in cands] == [t1_h.sha1, t2_h.sha1]


def test_grab_file_candidate_persists_metadata_and_overview_backfills_sibling(
    tmp_path: Path, monkeypatch
):
    lib = GamesLibrary(str(tmp_path / "games.db"))
    cand = GameSearchCandidate(
        source="soulseek",
        release_title="Twisted Metal (USA).chd",
        ref_key="slsk:test1",
        size_bytes=170_000_000,
        username="collector99",
        filename="Twisted Metal (USA).chd",
        accepted=True,
    )
    lib._file_candidate_cache[cand.ref_key] = cand.to_dict()
    monkeypatch.setattr(
        "core.games.acquisition.default_soulseek_grabber",
        lambda c: {"ok": True, "client_ref": "slsk:123", "client_id": "slskd"},
    )

    res = lib.grab_file_candidate(
        cand.ref_key,
        system="psx",
        title="Twisted Metal",
        metadata={
            "igdb_id": 7711,
            "cover_url": "https://images.igdb.com/cover/tm.jpg",
            "release_date": "1995",
            "developer": "SingleTrac",
            "rating": 75,
            "genres": ["Fighting", "Racing"],
            "summary": "Classic car combat.",
        },
    )
    assert res["outcome"] == "grabbed"
    proj = public_download(res["download"])
    assert proj["boxart_url"] == "https://images.igdb.com/cover/tm.jpg"
    assert proj["release_year"] == "1995"
    assert proj["developer"] == "SingleTrac"
    assert proj["rating"] == 75.0
    assert proj["genres"] == ["Fighting", "Racing"]
    assert proj["username"] == "collector99"

    # Now simulate an older download row for a sibling DAT row with zero metadata:
    # games_downloads_overview() must automatically borrow/backfill from the sibling!
    sys_id = lib.db.system_id_for_code("psx")
    assert sys_id is not None
    lib.db.sync_system_catalog(
        sys_id,
        [
            {
                "name": "Twisted Metal (USA)",
                "region": "USA",
                "roms": [
                    {
                        "name": "Twisted Metal (USA) (Track 1).bin",
                        "size": 100,
                        "crc32": "11111111",
                        "md5": "22" * 16,
                        "sha1": "33" * 20,
                    }
                ],
            }
        ],
    )
    dat_game = lib.db.find_game_by_name(sys_id, "Twisted Metal (USA)")
    assert dat_game is not None
    older_dl = lib.db.create_download(
        {
            "game_id": dat_game["id"],
            "system_code": "psx",
            "source": "soulseek",
            "release_title": "Twisted Metal (USA).chd",
            "status": "downloading",
        }
    )
    assert older_dl["cover_url"] is None

    overview = lib.games_downloads_overview()
    by_id = {d["id"]: public_download(d) for d in overview["downloads"]}
    assert by_id[older_dl["id"]]["boxart_url"] == "https://images.igdb.com/cover/tm.jpg"
    assert by_id[older_dl["id"]]["developer"] == "SingleTrac"
    assert by_id[older_dl["id"]]["release_year"] == "1995"


def test_chdman_status_and_install_from_mame_sfx(tmp_path: Path, monkeypatch):
    from core.games.tools import _pick_mame_windows_asset, chdman_status, install_chdman

    # Asset picker selects official x64 .exe and rejects source .s.exe
    assets = [
        {"name": "mame0289s.exe", "browser_download_url": "https://example/src.exe"},
        {"name": "mame0289b_x64.exe", "browser_download_url": "https://example/mame0289b_x64.exe"},
        {"name": "mame0289b_arm64.exe", "browser_download_url": "https://example/mame0289b_arm64.exe"},
    ]
    picked = _pick_mame_windows_asset(assets, "amd64")
    assert picked is not None and picked["name"] == "mame0289b_x64.exe"
    picked_arm = _pick_mame_windows_asset(assets, "arm64")
    assert picked_arm is not None and picked_arm["name"] == "mame0289b_arm64.exe"

    # Missing status reports installed=False and never exposes raw paths
    monkeypatch.setattr("core.games.tools.find_chdman", lambda explicit=None: None)
    monkeypatch.setattr("core.games.tools.platform.system", lambda: "Windows")
    monkeypatch.setattr("core.games.tools.platform.machine", lambda: "AMD64")
    st = chdman_status()
    assert st["installed"] is False
    assert st["can_install"] is True
    assert "path" not in st

    # Mocked MAME GitHub release + 7z SFX extraction installs chdman.exe into dest_dir
    class _FakeResp:
        def __init__(self, json_data=None, chunks=None):
            self._json = json_data
            self._chunks = chunks or []

        def raise_for_status(self):
            return None

        def json(self):
            return self._json

        def iter_content(self, chunk_size=1024):
            yield from self._chunks

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _FakeHttp:
        def get(self, url, **kwargs):
            if "releases/latest" in url:
                return _FakeResp(json_data={"assets": assets})
            return _FakeResp(chunks=[b"MZ-stub" + b"7z\xbc\xaf\x27\x1c" + b"payload"])

    monkeypatch.setattr("core.games.tools.find_7z_extractor", lambda: ("7z", "7z"))

    def fake_runner(cmd, **kwargs):
        if cmd[0] == "7z":
            out_arg = next(a for a in cmd if a.startswith("-o"))
            out_dir = Path(out_arg[2:])
            (out_dir / "chdman.exe").write_bytes(b"MZ" + b"\x00" * 2048)
            return SimpleNamespace(returncode=0, stdout="Everything is Ok", stderr="")
        return SimpleNamespace(
            returncode=0,
            stdout="chdman - MAME Compressed Hunks of Data (CHD) manager 0.289 (mame0289)\n",
            stderr="",
        )

    dest_dir = tmp_path / "config" / "tools"
    monkeypatch.setattr(
        "core.games.tools.find_chdman",
        lambda explicit=None: explicit if explicit and Path(explicit).is_file() else None,
    )
    res = install_chdman(dest_dir=dest_dir, http=_FakeHttp(), runner=fake_runner)
    assert res["ok"] is True
    assert res["installed"] is True
    assert res["version"] == "0.289"
    assert (dest_dir / "chdman.exe").is_file()

