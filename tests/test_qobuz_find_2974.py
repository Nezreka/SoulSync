"""#2974: Qobuz' first hit was somebody else's album or song one time in four.
The callers get ten and choose (core.library2.ours)."""

from __future__ import annotations

import pytest
import requests

# the module itself: two older tests throw it out of sys.modules and load it
# again, and a patch by name then lands on another copy
from core import qobuz_client


def _client(answer):
    client = qobuz_client.QobuzClient.__new__(qobuz_client.QobuzClient)
    client.asked = []
    client._api_request = lambda endpoint, params=None: client.asked.append((endpoint, params)) or answer
    return client


@pytest.mark.parametrize("find, kind", [("find_albums", "album"), ("find_tracks", "track")])
def test_every_hit_comes_back(find, kind):
    hits = [{"id": 1, "title": "1998"}, {"id": 2, "title": "1998"}, None]
    client = _client({f"{kind}s": {"items": hits}})
    assert getattr(client, find)("iamalex", "1998") == hits[:2]
    assert client.asked == [(f"{kind}/search", {"query": "iamalex 1998", "limit": 10})]
    assert getattr(client, find)("", "1998") and client.asked[1][1]["query"] == "1998"


def test_nothing_found_is_an_answer():
    assert _client({"albums": {"items": []}}).find_albums("iamalex", "1998") == _client({}).find_tracks("a", "b") == []


def test_no_answer_is_not_nothing_found(monkeypatch):
    """"nothing found" is remembered for a month, and the worker waits on a limit"""
    with pytest.raises(requests.RequestException):
        _client(None).find_tracks("iamalex", "1998")
    monkeypatch.setattr(qobuz_client, "_qobuz_is_rate_limited", lambda: True)
    with pytest.raises(requests.RequestException, match="rate limit"):
        _client(None).find_albums("iamalex", "1998")
