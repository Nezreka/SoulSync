"""#2580: a watchlist scan's wishlist add that met a locked database was
dropped, and a later scan may not look at that album again. it waits and
tries again; any other failure is still False, as before."""

from __future__ import annotations

import pytest

from core import watchlist_scanner as ws


class _DB:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def add_to_wishlist(self, raise_on_error=False, **kw):
        self.calls.append(kw)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


@pytest.fixture
def scanner(monkeypatch):
    waits = []
    monkeypatch.setattr(ws.time, "sleep", lambda s: waits.append(s))
    sc = ws.WatchlistScanner.__new__(ws.WatchlistScanner)
    sc.waits = waits
    return sc


def test_a_locked_add_waits_and_lands(scanner):
    scanner._database = _DB([RuntimeError("database is locked"), RuntimeError("database is locked"), True])
    assert scanner._add_to_wishlist_waiting_out_locks(profile_id=1) is True
    assert len(scanner._database.calls) == 3 and scanner.waits == [2.0, 5.0]


def test_it_gives_up_after_three_tries(scanner):
    scanner._database = _DB([RuntimeError("database is locked")] * 3)
    assert scanner._add_to_wishlist_waiting_out_locks(profile_id=1) is False
    assert len(scanner._database.calls) == 3


def test_other_failures_and_answers_are_as_before(scanner):
    scanner._database = _DB([RuntimeError("no such column"), False])
    assert scanner._add_to_wishlist_waiting_out_locks(profile_id=1) is False
    assert scanner._add_to_wishlist_waiting_out_locks(profile_id=1) is False   # already there
    assert scanner.waits == []
