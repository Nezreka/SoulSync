"""#2732 #2735 #2736 #2737: an import preview is a background job with
progress and cancel, one scan per folder + system, and an unchanged file's
hashes are reused on the next scan."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

import core.games.scanner as scanner
from core.games import scan_jobs
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for


def _roms(root: Path, n: int = 3) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    for i in range(n - 1):
        (root / f"other{i}.sfc").write_bytes(bytes([i]) * 1024)
    return root


def _wait(job, timeout=30):
    end = time.time() + timeout
    while job.status == "running" and time.time() < end:
        time.sleep(0.05)
    return job


def test_a_preview_job_reports_progress_and_its_result(tmp_path: Path, library: GamesLibrary) -> None:
    root = _roms(tmp_path / "roms")
    job = _wait(scan_jobs.start_preview(library, str(root), "snes"))
    assert job.status == "done" and job.processed == job.total == 3
    pub = job.public()
    assert pub["preview"]["counts"]["verified"] == 1 and pub["elapsed_s"] >= 0


def test_the_same_folder_joins_the_running_scan_and_cancel_stops_it(
    tmp_path: Path, library: GamesLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _roms(tmp_path / "roms", 4)
    gate = threading.Event()
    real = scanner.hash_candidate

    def slow(path, system):
        gate.wait(5)
        return real(path, system)

    monkeypatch.setattr(scanner, "hash_candidate", slow)
    a = scan_jobs.start_preview(library, str(root), "snes")
    b = scan_jobs.start_preview(library, str(root) + "/", "snes")
    assert a.id == b.id  # one traversal
    other = _roms(tmp_path / "roms2", 1)
    assert scan_jobs.start_preview(library, str(other), "snes").id != a.id
    scan_jobs.cancel_job(a.id)
    gate.set()
    assert _wait(a).status == "cancelled" and a.result is None
    # after a cancel, asking again starts fresh
    assert scan_jobs.start_preview(library, str(root), "snes").id != a.id


def test_an_unchanged_file_is_not_hashed_again(
    tmp_path: Path, library: GamesLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _roms(tmp_path / "roms", 3)
    hashed: list[str] = []
    real = scanner.hash_candidate
    monkeypatch.setattr(scanner, "hash_candidate", lambda p, s: (hashed.append(Path(p).name), real(p, s))[1])
    first = scanner.scan_folder(library.db, root, "snes")
    second = scanner.scan_folder(library.db, root, "snes")
    assert len(hashed) == 3
    assert [(r.status, r.game_id) for r in first] == [(r.status, r.game_id) for r in second]
    f = root / "other0.sfc"
    f.write_bytes(rb"\9" * 2048)
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    scanner.scan_folder(library.db, root, "snes")
    assert hashed[3:] == ["other0.sfc"]
