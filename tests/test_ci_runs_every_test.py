"""GitHub runs the python tests in parts, each on its own machine
(.github/workflows/python-tests.yml, scripts/run_tests_chunked.sh). A part no
job runs, or a file in no part, would leave its tests out of a green run."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"

pytestmark = pytest.mark.skipif(
    os.name == "nt" or not shutil.which("bash"), reason="the script needs bash")


def _script(shard: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "scripts/run_tests_chunked.sh", "--list"], cwd=ROOT, timeout=120,
        env={**os.environ, "SHARD": shard}, capture_output=True, text=True)


def _test_files(folder: Path) -> set[Path]:
    return {p for name in ("test_*.py", "*_test.py") for p in folder.rglob(name)}


def _runs(shard: str) -> Counter:
    """the test files this part runs, and how often"""
    listed = _script(shard)
    assert listed.returncode == 0, listed.stderr
    ran: Counter = Counter()
    for line in listed.stdout.splitlines():
        for what in line.split("\t")[1].split():
            path = ROOT / what
            ran.update(_test_files(path) if path.is_dir() else {path})
    return ran


def _parts() -> list[str]:
    """the parts the workflow starts, as it hands them to the script"""
    text = (WORKFLOWS / "python-tests.yml").read_text(encoding="utf-8")
    numbers = re.search(r"part: \[([\d, ]+)\]", text).group(1).split(",")
    of = re.search(r"SHARD: \$\{\{ matrix\.part \}\}/(\d+)", text).group(1)
    return [f"{int(n)}/{of}" for n in numbers]


def test_every_part_of_the_page_tests_runs():
    """vitest cuts its own files into the parts; the workflow has to start all"""
    text = (WORKFLOWS / "build-and-test.yml").read_text(encoding="utf-8")
    job = text.split("\n  webui-tests:\n")[1].split("\n  webui-perf:\n")[0]
    numbers = [int(n) for n in re.search(r"part: \[([\d, ]+)\]", job).group(1).split(",")]
    of = int(re.search(r"npm test -- --shard=\$\{\{ matrix\.part \}\}/(\d+)", job).group(1))
    assert numbers == list(range(1, of + 1))


def test_every_test_file_is_in_exactly_one_part():
    ran = sum((_runs(shard) for shard in _parts()), Counter())
    left_out = {str(p.relative_to(ROOT)) for p in _test_files(ROOT / "tests") - set(ran)}
    assert not left_out, f"no part runs {sorted(left_out)[:20]}"
    twice = sorted(str(p.relative_to(ROOT)) for p, times in ran.items() if times > 1)
    assert not twice, f"more than one part runs {twice[:20]}"


def test_without_parts_everything_runs_once():
    assert set(_runs("").values()) == {1}
    assert _test_files(ROOT / "tests") <= set(_runs(""))


# with 900 parts the last one has no chunk left
@pytest.mark.parametrize("shard", ["5/4", "0/4", "2", "4/", "x/y", "900/900"])
def test_a_part_that_cannot_be_is_an_error_not_an_empty_green_run(shard):
    listed = _script(shard)
    assert listed.returncode == 2
    assert listed.stdout == ""


def test_a_crash_of_python_itself_shows_where(tmp_path):
    """exit 139 and one line of dots was all a red run said (Dec 23)"""
    python = tmp_path / "python"
    python.write_text("""#!/bin/sh
echo '....Fatal Python error: Segmentation fault'
echo '  File "core/somewhere.py", line 5 in close'
echo '....'
exit 139
""", encoding="utf-8")
    python.chmod(0o755)
    ran = subprocess.run(["bash", "scripts/run_tests_chunked.sh"], cwd=ROOT, timeout=120, capture_output=True, text=True,
                         env={**os.environ, "SHARD": "1/900", "PYTHON": str(python)})
    assert ran.returncode == 1
    assert "Fatal Python error" in ran.stdout and "core/somewhere.py" in ran.stdout and "exit 139" in ran.stdout


def test_both_builds_run_the_parts():
    for name in ("build-and-test.yml", "dev-nightly.yml"):
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert "uses: ./.github/workflows/python-tests.yml" in text, name
