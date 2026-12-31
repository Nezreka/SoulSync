"""a container's own cpu limit, for the background work (#3140)."""

from __future__ import annotations

import pytest

from core.background_work import container_cpu as cc
from core.background_work import governor as gov


@pytest.fixture
def cgroup(tmp_path, monkeypatch):
    class Files:
        quota, usage = tmp_path / "cpu.max", tmp_path / "cpu.stat"

        def used(self, seconds):
            self.usage.write_text(f"usage_usec {int(seconds * 1e6)}\nuser_usec 1\n")

    files = Files()
    for name in ("QUOTA_V1", "PERIOD_V1", "USAGE_V1"):
        monkeypatch.setattr(cc, name, str(tmp_path / name))
    monkeypatch.setattr(cc, "QUOTA_V2", str(files.quota))
    monkeypatch.setattr(cc, "USAGE_V2", str(files.usage))
    monkeypatch.setattr(cc.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(cc, "_pinned", lambda: 16)
    return files


def _looks(files, *used, step=2.0):
    now = [0.0]
    look = cc.ContainerCpu(lambda: now[0])
    out = []
    for seconds in used:
        files.used(seconds)
        out.append(look.look())
        now[0] += step
    return out


def test_two_of_sixteen_cores_both_full(cgroup):
    cgroup.quota.write_text("200000 100000\n")
    assert _looks(cgroup, 100, 104, 105) == [None, (2.0, 100.0), (2.0, 25.0)]


def test_pinned_to_some_cores(cgroup, monkeypatch):
    cgroup.quota.write_text("max 100000\n")
    monkeypatch.setattr(cc, "_pinned", lambda: 4)
    assert _looks(cgroup, 0, 4) == [None, (4, 50.0)]


def test_the_old_cgroup_files(cgroup, monkeypatch, tmp_path):
    (tmp_path / "QUOTA_V1").write_text("150000")
    (tmp_path / "PERIOD_V1").write_text("100000")
    now = [0.0]
    look = cc.ContainerCpu(lambda: now[0])
    (tmp_path / "USAGE_V1").write_text(str(10 * 10 ** 9))
    assert look.look() is None
    now[0] = 1.0
    (tmp_path / "USAGE_V1").write_text(str(int(10.75 * 10 ** 9)))
    assert look.look() == (1.5, 50.0)


@pytest.mark.parametrize("quota", ["max 100000\n", "", "junk\n", "1600000 100000\n"])
def test_without_a_limit_it_is_the_machine(cgroup, quota):
    cgroup.quota.write_text(quota)
    assert _looks(cgroup, 0, 4) == [None, None]


def test_a_full_container_makes_room_and_our_own_work_does_not_count(monkeypatch):
    """12% of the machine is 100% of the container: heavy work steps aside,
    unless it's the heavy work that fills it"""
    psutil = pytest.importorskip("psutil")
    monkeypatch.setattr(psutil, "cpu_percent", lambda interval=None: 12.0)
    monkeypatch.setattr(psutil, "cpu_count", lambda: 16)
    monkeypatch.setattr(gov._CONTAINER, "look", lambda: (2.0, 95.0))

    seen = gov._default_sample(set(), 0.0)
    assert (seen.cpu, seen.background_cpu) == (95.0, 0.0)
    assert seen.foreground_cpu > gov.PAUSE_AT[gov.HEAVY]

    class Ours:
        def cpu_percent(self, interval=None):
            return 180.0        # of one core

    monkeypatch.setitem(gov._PROCS, 4242, Ours())
    ours = gov._default_sample({4242}, 0.0)
    assert ours.foreground_cpu < gov.RESUME_UNDER[gov.HEAVY]
