"""one thread's turn with python's lock (core/gil_turns.py), and long id lists
moved in one step (core/id_lists.py): #2816"""

from __future__ import annotations

import ast
import importlib
import os
import sqlite3
import sys
from pathlib import Path

import pytest

from core import gil_turns, id_lists

USUAL = 0.001 if os.name == "nt" else 0.0005


@pytest.fixture
def restore_interval():
    before = sys.getswitchinterval()
    yield
    sys.setswitchinterval(before)


@pytest.mark.parametrize("value,expected", [(None, USUAL), ("2", 0.002), ("bad", USUAL)])
def test_the_interval_comes_from_the_environment(monkeypatch, restore_interval, value, expected):
    if value is None:
        monkeypatch.delenv("SOULSYNC_GIL_SWITCH_INTERVAL_MS", raising=False)
    else:
        monkeypatch.setenv("SOULSYNC_GIL_SWITCH_INTERVAL_MS", value)
    import wsgi
    importlib.reload(wsgi)
    assert sys.getswitchinterval() == pytest.approx(expected)


def test_zero_keeps_pythons_interval(monkeypatch, restore_interval):
    sys.setswitchinterval(0.005)
    monkeypatch.setenv("SOULSYNC_GIL_SWITCH_INTERVAL_MS", "0")
    gil_turns.take_short_turns()
    assert sys.getswitchinterval() == pytest.approx(0.005)


def test_windows_never_waits_under_a_millisecond(monkeypatch):
    """it doesn't wait at all then, and everyone waiting burns a core"""
    from types import SimpleNamespace
    monkeypatch.setenv("SOULSYNC_GIL_SWITCH_INTERVAL_MS", "0.2")
    for name, expected in (("nt", 0.001), ("posix", 0.0002)):
        monkeypatch.setattr(gil_turns, "os", SimpleNamespace(name=name, environ=os.environ))
        assert gil_turns.wanted_seconds() == pytest.approx(expected)


def test_a_server_started_without_wsgi_takes_short_turns_too():
    """windows and the desktop app run web_server.py itself. it has to come
    before anything starts a thread"""
    source = (Path(__file__).resolve().parents[1] / "web_server.py").read_text(encoding="utf-8")
    body = ast.parse(source).body
    at = next(i for i, node in enumerate(body) if isinstance(node, ast.If)
              and "_take_short_turns()" in ast.unparse(node))
    assert ast.unparse(body[at].test) == "_DIRECT_RUN"
    assert not any(isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                   for node in body[:at])


class _Counted(sqlite3.Connection):
    rows = 0

    def executemany(self, *args):
        raise AssertionError("a row at a time")


def test_an_id_list_goes_in_and_out_in_one_step():
    conn = sqlite3.connect(":memory:", factory=_Counted)
    conn.execute("CREATE TEMP TABLE kept (id INTEGER PRIMARY KEY)")
    id_lists.fill(conn, "temp.kept", (i for i in range(5000, 0, -1)))
    id_lists.fill(conn, "temp.kept", [5000, 5001])
    assert conn.execute("SELECT COUNT(*), MIN(id), MAX(id) FROM kept").fetchone() == (5001, 1, 5001)
    asked = []
    conn.set_trace_callback(asked.append)
    assert sorted(id_lists.read(conn, "SELECT id FROM kept WHERE id <= ? UNION SELECT NULL", (3,))) \
        == [1, 2, 3]
    assert len(asked) == 1 and "json_group_array" in asked[0]
    assert id_lists.read(conn, "SELECT id FROM kept WHERE id < 0") == []
