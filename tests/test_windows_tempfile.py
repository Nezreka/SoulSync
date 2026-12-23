"""a write test in a write-protected folder ends (utils/windows_tempfile.py).

on windows it tried 2,147,483,647 names: the setup guide's folder check, a tag
write or a finished download hung there for good.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from utils import windows_tempfile

ROOT = Path(__file__).resolve().parent.parent


def test_the_cap_is_for_windows_only(monkeypatch):
    monkeypatch.setattr(tempfile, "TMP_MAX", 2_147_483_647)
    windows_tempfile.install(windows=False)
    assert tempfile.TMP_MAX == 2_147_483_647
    windows_tempfile.install(windows=True)
    assert tempfile.TMP_MAX == windows_tempfile.NAME_TRIES
    # a smaller one somebody set stays
    monkeypatch.setattr(tempfile, "TMP_MAX", 7)
    windows_tempfile.install(windows=True)
    assert tempfile.TMP_MAX == 7


def test_a_folder_that_refuses_gives_up_as_an_oserror(monkeypatch, tmp_path):
    """what windows answers there, on any system: denied, for every name"""
    from core.onboarding import paths

    monkeypatch.setattr(tempfile, "TMP_MAX", 2_147_483_647)
    windows_tempfile.install(windows=True)
    tries = []

    def denied(name, *_a, **_k):
        tries.append(name)
        if len(tries) > 5000:
            raise RuntimeError("still trying")
        raise FileExistsError(17, "taken", name)       # tempfile's answer to it: the next name

    monkeypatch.setattr(tempfile._os, "open", denied)
    assert paths._probe_writable(str(tmp_path)) is False
    assert len(tries) == windows_tempfile.NAME_TRIES


@pytest.mark.skipif(os.name != "nt", reason="only windows answers like this")
def test_a_really_write_protected_folder(tmp_path):
    """the real thing, in a process of its own: this one may have the cap from
    another test's import of the server"""
    shut = tmp_path / "shut"
    shut.mkdir()
    who = os.environ.get("USERNAME", "")
    if subprocess.run(["icacls", str(shut), "/deny", f"{who}:(W)"], capture_output=True).returncode:
        pytest.skip("can't take the write right away here")
    try:
        code = ("from utils.windows_tempfile import install; install()\n"
                "from core.onboarding.paths import check_path\n"
                f"print(check_path({str(shut)!r}, docker=False)['state'])")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        assert out.stdout.strip().endswith("problem"), out.stderr[-500:]
    finally:
        subprocess.run(["icacls", str(shut), "/remove:d", who], capture_output=True)


def test_the_server_sets_it_before_anything_writes():
    source = (ROOT / "web_server.py").read_text(encoding="utf-8")
    at = source.index("_cap_tempfile_tries()")
    for later in ("_swap_in_ytdlp()", "_run_data_migration()", "_apply_staged_bundle()", "import config_manager"):
        assert at < source.index(later), later
