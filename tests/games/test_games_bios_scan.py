"""#2744: Synology @eaDir metadata never reaches the BIOS check. #2745: an
unchanged BIOS file isn't read again on the next check."""

from __future__ import annotations

import os
from pathlib import Path

import core.games.bios as bios


def test_synology_and_macos_metadata_are_skipped(tmp_path: Path) -> None:
    (tmp_path / "NDS" / "@eaDir" / "bios7.bin@SynoEAStream").mkdir(parents=True)
    (tmp_path / "NDS" / "bios7.bin").write_bytes(b"\1" * 16384)
    (tmp_path / "NDS" / "@eaDir" / "bios7.bin@SynoEAStream" / "SYNO@.fileindexdb").write_bytes(b"x")
    (tmp_path / "NDS" / "bios9.bin@SynoEAStream").write_bytes(b"x" * 10)
    (tmp_path / "NDS" / "._bios7.bin").write_bytes(b"x" * 10)
    (tmp_path / "#recycle").mkdir()
    (tmp_path / "#recycle" / "old.bin").write_bytes(b"x" * 10)
    names = [e.rel_path for e in bios._scan_bios_root(tmp_path)]
    assert names == ["NDS/bios7.bin"]


def test_an_unchanged_file_is_not_read_again(tmp_path: Path, monkeypatch) -> None:
    f = tmp_path / "scph1001.bin"
    f.write_bytes(b"\2" * 2048)
    reads: list[str] = []
    real = bios._file_md5
    monkeypatch.setattr(bios, "_file_md5", lambda p: (reads.append(p.name), real(p))[1])
    bios._scan_bios_root(tmp_path)
    bios._scan_bios_root(tmp_path)
    assert reads == ["scph1001.bin"]
    f.write_bytes(b"\3" * 4096)
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    bios._scan_bios_root(tmp_path)
    assert reads == ["scph1001.bin", "scph1001.bin"]
