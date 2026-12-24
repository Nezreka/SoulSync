"""The one-click game host install for a Windows server (core/games/host_install.py)."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from core.games import host_install
from core.games.host_install import HostInstallError, install, source_fingerprint


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _server(blob: bytes, *, checksum: str | None = None, missing: bool = False):
    digest = checksum or hashlib.sha256(blob).hexdigest()

    def get(url: str) -> bytes:
        if missing:
            raise FileNotFoundError(url)
        return f"{digest}  {host_install.ASSET}\n".encode() if url.endswith(".sha256") else blob

    return get


GOOD = {"soulsync-emu-host.exe": b"MZ host", "avcodec-61.dll": b"MZ dll"}


def test_the_fingerprint_ignores_line_endings(tmp_path):
    for crlf in (False, True):
        d = tmp_path / ("crlf" if crlf else "lf")
        (d / "src").mkdir(parents=True)
        (d / "include").mkdir()
        for rel in host_install.SOURCE_FILES:
            text = "line one\nline two\n"
            (d / rel).write_bytes((text.replace("\n", "\r\n") if crlf else text).encode())
    assert source_fingerprint(tmp_path / "lf") == source_fingerprint(tmp_path / "crlf")
    (tmp_path / "lf" / "src" / "main.cpp").write_text("changed\n")
    assert source_fingerprint(tmp_path / "lf") != source_fingerprint(tmp_path / "crlf")


def test_the_real_source_has_a_fingerprint():
    fp = source_fingerprint()
    assert len(fp) == 16 and int(fp, 16) >= 0
    assert host_install.release_tag(fp) == f"emu-host-{fp}"


def test_it_installs_a_checked_build(tmp_path):
    dest = tmp_path / "bin" / "windows-x86_64"
    out = install(get=_server(_zip(GOOD)), dest=dest, fingerprint="abc123")
    assert (dest / "soulsync-emu-host.exe").read_bytes() == b"MZ host"
    assert (dest / "avcodec-61.dll").is_file()
    assert (dest / "FINGERPRINT").read_text() == "abc123"
    assert out["installed_now"] is True


def test_an_update_replaces_the_old_host(tmp_path):
    dest = tmp_path / "bin" / "windows-x86_64"
    install(get=_server(_zip(GOOD)), dest=dest, fingerprint="old")
    (dest / "stale.dll").write_bytes(b"x")
    install(get=_server(_zip({"soulsync-emu-host.exe": b"MZ new"})), dest=dest, fingerprint="new")
    assert (dest / "soulsync-emu-host.exe").read_bytes() == b"MZ new"
    assert not (dest / "stale.dll").exists()
    assert not dest.with_name(dest.name + ".old").exists()


def test_a_bad_checksum_installs_nothing_and_keeps_the_old_host(tmp_path):
    dest = tmp_path / "bin" / "windows-x86_64"
    install(get=_server(_zip(GOOD)), dest=dest, fingerprint="old")
    with pytest.raises(HostInstallError, match="checksum"):
        install(get=_server(_zip({"soulsync-emu-host.exe": b"MZ evil"}), checksum="0" * 64), dest=dest)
    assert (dest / "soulsync-emu-host.exe").read_bytes() == b"MZ host"


def test_no_build_yet_says_so(tmp_path):
    with pytest.raises(HostInstallError, match="no game host build for this version"):
        install(get=_server(b"", missing=True), dest=tmp_path / "x")


@pytest.mark.parametrize("bad", ["../escape.exe", "sub/dir.dll", "C:evil.dll"])
def test_a_zip_with_paths_is_refused(tmp_path, bad):
    blob = _zip({**GOOD, bad: b"x"})
    with pytest.raises(HostInstallError, match="unexpected file"):
        install(get=_server(blob), dest=tmp_path / "bin" / "w")
    assert not (tmp_path / "escape.exe").exists()
    assert not (tmp_path / "bin" / "w").exists()


def test_a_zip_without_the_host_is_refused(tmp_path):
    with pytest.raises(HostInstallError, match="no soulsync-emu-host.exe"):
        install(get=_server(_zip({"readme.txt": b"hi"})), dest=tmp_path / "bin" / "w")


def test_the_status_reports_an_outdated_host(tmp_path, monkeypatch):
    dest = tmp_path / "bin" / "windows-x86_64"
    dest.mkdir(parents=True)
    (dest / "FINGERPRINT").write_text("not-this-source")
    monkeypatch.setattr(host_install, "INSTALL_DIR", dest)
    monkeypatch.setattr("core.games.emu_host.resolve_emu_host_binary", lambda: dest / "soulsync-emu-host.exe")
    st = host_install.status()
    assert st["outdated"] is True and st["fingerprint"] != "not-this-source"
    assert st["download_url"].endswith(f"emu-host-{st['fingerprint']}/{host_install.ASSET}")


def test_a_host_of_unknown_version_is_offered_the_update(tmp_path, monkeypatch):
    """a host built by hand has no FINGERPRINT: the card said Ready over a
    host without 3D, and offered nothing to replace it"""
    dest = tmp_path / "bin" / "windows-x86_64"
    dest.mkdir(parents=True)
    monkeypatch.setattr(host_install, "INSTALL_DIR", dest)
    monkeypatch.setattr(host_install, "supported", lambda: True)
    monkeypatch.setattr("core.games.emu_host.resolve_emu_host_binary", lambda: dest / "soulsync-emu-host.exe")
    st = host_install.status()
    assert st["installed"] is True and st["installed_fingerprint"] is None
    assert st["outdated"] is True
    # the matching build is Ready
    (dest / "FINGERPRINT").write_text(host_install.source_fingerprint())
    assert host_install.status()["outdated"] is False


def test_no_host_is_not_outdated_but_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(host_install, "INSTALL_DIR", tmp_path / "none")
    monkeypatch.setattr("core.games.emu_host.resolve_emu_host_binary", lambda: None)
    st = host_install.status()
    assert st["installed"] is False and st["outdated"] is False


def test_the_two_hosts_share_one_sound_helper():
    """each is built from its own folder alone, so it's in both"""
    from core.games import bridge_install

    ours = (host_install.HOST_DIR / "src/opus_red.hpp").read_bytes().replace(b"\r\n", b"\n")
    theirs = (bridge_install.BRIDGE_DIR / "src/opus_red.hpp").read_bytes().replace(b"\r\n", b"\n")
    assert ours == theirs
    assert "src/opus_red.hpp" in host_install.SOURCE_FILES and "src/opus_red.hpp" in bridge_install.SOURCE_FILES
    # a source file that isn't counted would change the bridge and publish nothing
    every = {f"src/{p.name}" for p in (bridge_install.BRIDGE_DIR / "src").iterdir()}
    assert every <= set(bridge_install.SOURCE_FILES)
    assert {"build-windows.ps1", "build-linux.sh", "Makefile"} <= set(bridge_install.SOURCE_FILES)
