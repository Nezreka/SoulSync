"""folders a killed server left in the temp folder: an old one goes, one that
is in use, young, or not ours stays"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from core import temp_leftovers as T

ROOT = Path(__file__).resolve().parent.parent
LEFT = ["ss_cast_hls_2y34zjin", "soulsync_hls_0f3a9c1b2d4e_ab12cd_8", "soulsync_7z_file_abcdefgh",
        "soulsync_hls_vod/hls_0123456789ab"]


def _folder(root, name, *, hours=24.0):
    """a folder with a file in it, both last changed ``hours`` ago"""
    folder = root / name
    folder.mkdir(parents=True)
    at = time.time() - hours * 3600
    (folder / "seg_0.ts").write_bytes(b"x")
    for p in (folder / "seg_0.ts", folder):
        os.utime(p, (at, at))
    return folder


def test_what_a_killed_server_left_is_removed(tmp_path):
    for name in LEFT:
        _folder(tmp_path, name)
    assert T.sweep(str(tmp_path)) == len(LEFT)
    assert [p.name for p in tmp_path.iterdir()] == ["soulsync_hls_vod"]
    assert T.sweep(str(tmp_path)) == 0


@pytest.mark.parametrize("name", [
    "soulsync-hls-segments", "soulsync-trailers", "soulsync-numba-cache", "soulsync-numba-abcdefgh",
    "soulsync-live", "soulsync_manual_covers", "ss_cast_hls_", "my ss_cast_hls_2y34zjin", "abcdefgh"])
def test_the_caches_and_everybody_elses_folders_stay(tmp_path, name):
    folder = _folder(tmp_path, name, hours=9000)
    assert T.sweep(str(tmp_path)) == 0 and folder.is_dir()


def test_one_that_changed_lately_stays(tmp_path):
    young = _folder(tmp_path, LEFT[0], hours=11)
    busy = _folder(tmp_path, LEFT[1])
    (busy / "deep").mkdir()
    (busy / "deep" / "seg_9.ts").write_bytes(b"x")          # written now, further down
    at = time.time() - 24 * 3600
    for p in (busy / "deep", busy):
        os.utime(p, (at, at))
    assert T.sweep(str(tmp_path)) == 0 and young.is_dir() and busy.is_dir()


def test_one_a_running_program_was_started_with_stays(tmp_path):
    held, left = (_folder(tmp_path, n) for n in LEFT[:2])
    program = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(held / "seg_%d.ts")])
    try:
        assert T.sweep(str(tmp_path)) == 1
        assert held.is_dir() and not left.exists()
    finally:
        program.kill()
        program.wait(10)
    assert T.sweep(str(tmp_path)) == 1 and not held.exists()


def test_all_stay_when_the_running_programs_cannot_be_seen(tmp_path, monkeypatch):
    import psutil

    def denied(*a, **kw):
        raise psutil.AccessDenied()
    monkeypatch.setattr(psutil, "process_iter", denied)
    folder = _folder(tmp_path, LEFT[0])
    assert T.sweep(str(tmp_path)) == 0 and folder.is_dir()


def test_a_link_is_not_followed(tmp_path):
    real = _folder(tmp_path / "elsewhere", "music")
    try:
        os.symlink(real, tmp_path / LEFT[0], target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    assert T._folders(tmp_path, T._OURS) == []
    assert T.sweep(str(tmp_path)) == 0 and (real / "seg_0.ts").is_file()


def test_every_temp_folder_the_server_makes_is_known():
    """a new mkdtemp or TemporaryDirectory is either swept or a known exception"""
    stay = {
        "listen-": "a few seconds of sound, and a name another program could use too",
        "newpipe_": "a small backup file, and a name another program could use too",
        "soulsync-numba-": "in use for as long as the server runs, without a write",
    }
    made = {}
    for top in ("core", "api"):
        for path in (ROOT / top).rglob("*.py"):
            for args in re.findall(r"(?:mkdtemp|TemporaryDirectory)\(([^()]*)\)", path.read_text(encoding="utf-8")):
                prefix = re.search(r"""prefix=f?["']([^"']+)["']""", args)
                if prefix and "dir=" not in args:  # with a dir it's next to what it works on
                    made[prefix[1]] = path.name
    assert len(made) > 10
    for prefix, where in made.items():
        if prefix not in stay:
            assert T._OURS.fullmatch(re.sub(r"\{.*?\}", "0f3a9c1b2d4e", prefix) + "ab_12cd8"), (prefix, where)


def test_the_server_starts_looking():
    source = (ROOT / "web_server.py").read_text(encoding="utf-8")
    body = source[source.index("def start_runtime_services"):]
    assert "temp_leftovers.start()" in body[:body.index("\ndef ")]
