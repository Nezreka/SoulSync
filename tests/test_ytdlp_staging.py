"""yt-dlp keeps itself current: a newer build is made ready beside the one in
use and takes its place at the next start (core/ytdlp_update.py). No network,
no pip: the runner and PyPI's answer are handed in."""

from __future__ import annotations

import json
import sys

import pytest

from core import ytdlp_update as yu

PYPI = json.dumps({"info": {"version": "2026.11.1"}, "releases": {"2026.11.1": [], "2026.12.20.1.dev0": []}})


def _put(folder, version, text="the package"):
    """what pip --target leaves behind"""
    (folder / "yt_dlp").mkdir(parents=True)
    (folder / "yt_dlp" / "__init__.py").write_text(text)
    info = folder / f"yt_dlp-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: yt-dlp\nVersion: {version}\n")


class Pip:
    """installs ``version`` into the --target asked for, and starts what it is
    asked to start unless ``starts`` is off"""

    def __init__(self, version="2026.12.20.1.dev0"):
        self.version, self.starts, self.installs, self.calls = version, True, True, []

    def __call__(self, cmd, timeout):
        self.calls.append(cmd)
        if cmd[1] == "-c":
            return (0, "", "") if self.starts else (1, "", "ImportError: no")
        if not self.installs:
            return 1, "", "Permission denied"
        from pathlib import Path
        _put(Path(cmd[cmd.index("--target") + 1]), self.version)
        return 0, "Successfully installed yt-dlp", ""


@pytest.fixture
def place(tmp_path, monkeypatch):
    overlay = tmp_path / "py_packages"
    monkeypatch.setenv("SOULSYNC_PY_PACKAGES", str(overlay))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(yu, "installed_version", lambda importer=None: "2026.12.01")
    monkeypatch.setattr(yu, "version_on_disk", lambda reader=None: "2026.12.1")
    return overlay


def _folders(overlay):
    return sorted(p.name for p in overlay.parent.iterdir())


# ── getting it ready ─────────────────────────────────────────────────────────

def test_a_newer_build_waits_beside_the_one_in_use(place):
    _put(place, "2026.12.1", "in use")
    pip = Pip()
    res = yu.stage_update("nightly", python="py", runner=pip, fetch=lambda: PYPI)
    assert (res["ok"], res["changed"], res["version"]) == (True, True, "2026.12.20.1.dev0")
    assert yu.staged_version() == "2026.12.20.1.dev0"
    assert (place / "yt_dlp" / "__init__.py").read_text() == "in use"
    assert _folders(place) == ["py_packages", "py_packages.next"]
    # nothing of it is on this process's path
    assert str(yu.staging_dir()) not in sys.path and str(place) + ".part" not in sys.path
    assert "--pre" in pip.calls[0] and pip.calls[1][:2] == ["py", "-c"]


def test_a_build_already_here_is_not_fetched_again(place):
    pip = Pip()
    yu.stage_update("nightly", python="py", runner=pip, fetch=lambda: PYPI)
    asked = len(pip.calls)
    again = yu.stage_update("nightly", python="py", runner=pip, fetch=lambda: PYPI)
    assert (again["ok"], again["changed"], len(pip.calls)) == (True, False, asked)


def test_stable_never_takes_a_nightly_install_back(place):
    pip = Pip()
    assert yu.stage_update("stable", python="py", runner=pip, fetch=lambda: PYPI)["changed"] is False
    assert pip.calls == []


@pytest.mark.parametrize("trouble", ["installs", "starts"])
def test_a_build_that_fails_never_waits(place, trouble):
    pip = Pip()
    setattr(pip, trouble, False)
    res = yu.stage_update("nightly", python="py", runner=pip, fetch=lambda: PYPI)
    assert (res["ok"], res["changed"]) == (False, False) and res["message"]
    assert yu.staged_version() is None and _folders(place) == []


def test_offline_is_tomorrows_problem(place):
    def fetch():
        raise OSError("no route")
    res = yu.stage_update("nightly", runner=Pip(), fetch=fetch)
    assert (res["ok"], res["changed"]) == (False, False)


# ── the next start ───────────────────────────────────────────────────────────

def _waiting(place, old="2026.12.1"):
    if old:
        _put(place, old, "old")
    _put(yu.staging_dir(), "2026.12.20.1.dev0", "new")


@pytest.mark.parametrize("old", ["2026.12.1", None])
def test_the_next_start_puts_it_in_place(place, old):
    _waiting(place, old)
    assert yu.swap_in_staged(python="py", runner=Pip()) == "2026.12.20.1.dev0"
    assert (place / "yt_dlp" / "__init__.py").read_text() == "new"
    assert _folders(place) == ["py_packages"]
    assert yu.activate_overlay_dir() == str(place)


def test_one_that_doesnt_start_gives_way_to_the_old_one(place):
    _waiting(place)
    pip = Pip()
    pip.starts = False
    assert yu.swap_in_staged(python="py", runner=pip) is None
    assert (place / "yt_dlp" / "__init__.py").read_text() == "old"
    assert _folders(place) == ["py_packages"]


def test_the_old_one_is_there_while_the_new_one_is_tried(place):
    _waiting(place)
    seen = []

    def runner(cmd, timeout):
        seen.append((_folders(place), timeout))
        raise TimeoutError("it hangs")
    assert yu.swap_in_staged(python="py", runner=runner) is None
    assert seen == [(["py_packages", "py_packages.old"], 60)]
    assert (place / "yt_dlp" / "__init__.py").read_text() == "old"


def test_a_start_that_died_half_way_is_finished(place):
    # between the two renames
    _put(yu._beside_overlay(".old"), "2026.12.1", "old")
    _put(yu.staging_dir(), "2026.12.20.1.dev0", "new")
    assert yu.swap_in_staged(python="py", runner=Pip()) == "2026.12.20.1.dev0"
    assert _folders(place) == ["py_packages"]
    # before the new one was known to start, and it doesn't
    _put(yu._beside_overlay(".old"), "2026.12.1", "old")
    pip = Pip()
    pip.starts = False
    assert yu.swap_in_staged(python="py", runner=pip) is None
    assert (place / "yt_dlp" / "__init__.py").read_text() == "old"


def test_nothing_waiting_costs_nothing(place):
    _put(place, "2026.12.1")
    pip = Pip()
    assert yu.swap_in_staged(python="py", runner=pip) is None
    assert pip.calls == []


def test_a_start_where_nothing_can_be_moved_still_starts(place, monkeypatch):
    from pathlib import Path
    _put(place.with_name("py_packages.old"), "2026.12.1")
    monkeypatch.setattr(Path, "rename", lambda self, target: (_ for _ in ()).throw(PermissionError("in use")))
    assert yu.swap_in_staged(python="py", runner=Pip()) is None


def test_a_folder_that_cant_be_moved_leaves_everything_working(place, monkeypatch):
    _waiting(place)
    from pathlib import Path
    real = Path.rename

    def rename(self, target):
        if self.name.endswith(".next"):
            raise PermissionError("in use")
        return real(self, target)
    monkeypatch.setattr(Path, "rename", rename)
    assert yu.swap_in_staged(python="py", runner=Pip()) is None
    assert (place / "yt_dlp" / "__init__.py").read_text() == "old"
    assert yu.staged_version() == "2026.12.20.1.dev0"


def test_a_real_start_check_runs_the_folder_it_is_given(place):
    """the real interpreter: a package in the folder passes, one that raises
    doesn't, and neither does an empty folder that falls back to our own"""
    good, bad, empty = place.parent / "good", place.parent / "bad", place.parent / "empty"
    _put(good, "1", "class YoutubeDL:\n    def __init__(self, options): pass\n")
    _put(bad, "1", "raise ImportError('no')\n")
    empty.mkdir()
    assert [yu._imports(d, sys.executable, yu._run) for d in (good, bad, empty)] == [True, False, False]


# ── which copy wins ──────────────────────────────────────────────────────────

def test_an_image_with_a_newer_one_wins_over_an_old_overlay(place):
    _put(place, "2026.10.1")
    assert yu.activate_overlay_dir() is None
    assert str(place) not in sys.path


def test_the_button_updates_the_overlay_once_that_is_in_use(place, monkeypatch):
    """a writable environment: the update went into it, under the overlay"""
    monkeypatch.setattr(yu, "_env_is_writable", lambda: True)
    _put(place, "2026.12.1")
    yu.activate_overlay_dir()
    calls = []
    yu.run_update("nightly", python="py", runner=lambda cmd, timeout: calls.append(cmd) or (0, "installed", ""))
    assert calls[0][calls[0].index("--target") + 1] == str(place)


def test_the_button_wins_over_what_was_waiting(place, monkeypatch):
    monkeypatch.setattr(yu, "_env_is_writable", lambda: True)
    _put(yu.staging_dir(), "2026.12.20.1.dev0")
    yu.run_update("stable", python="py", runner=lambda cmd, timeout: (1, "", "no network"))
    assert yu.staged_version()
    yu.run_update("stable", python="py", runner=lambda cmd, timeout: (0, "installed", ""))
    assert yu.staged_version() is None


# ── once a day, when asked to ────────────────────────────────────────────────

def _checks(settings, last, now):
    asked = []
    out = yu.daily_check(lambda key, default=None: settings.get(key, default), last, now=now,
                         stage=lambda channel: asked.append(channel) or {"ok": True})
    return out, asked


def test_it_looks_once_a_day_and_only_when_switched_on():
    on = {"youtube.ytdlp_auto_update": True, "youtube.ytdlp_channel": "stable"}
    assert _checks({}, 0, 1_000_000) == (0, [])
    assert _checks(on, 0, 1_000_000) == (1_000_000, ["stable"])
    assert _checks(on, 1_000_000, 1_000_000 + 86_000) == (1_000_000, [])
    assert _checks(on, 1_000_000, 1_000_000 + 86_400) == (1_086_400, ["stable"])


def test_it_is_off_until_someone_wants_it():
    from core.settings import ConfigManager
    defaults = ConfigManager.__new__(ConfigManager)._get_default_config()["youtube"]
    assert (defaults["ytdlp_auto_update"], defaults["ytdlp_channel"]) == (False, "nightly")


def test_the_swap_comes_before_anything_imports_yt_dlp():
    from pathlib import Path
    lines = Path(__file__).resolve().parents[1].joinpath("web_server.py").read_text(encoding="utf-8").splitlines()
    swap, activate = lines.index("_swap_in_ytdlp()"), lines.index("_activate_ytdlp_overlay()")
    first = next(i for i, line in enumerate(lines) if line.startswith("import yt_dlp"))
    assert swap < activate < first


def test_the_panel_is_told_what_waits():
    from pathlib import Path
    source = Path(__file__).resolve().parents[1].joinpath("web_server.py").read_text(encoding="utf-8")
    route = source.split("def ytdlp_status(", 1)[1].split("@app.route", 1)[0]
    assert "'staged': staged_version()," in route
    assert "start_daily_check(config_manager.get)" in source
