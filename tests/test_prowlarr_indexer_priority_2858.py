"""#2858: the indexer order is Prowlarr's, set from SoulSync into Prowlarr."""

from __future__ import annotations

import pytest

import core.prowlarr_client as PC


class _Resp:
    def __init__(self, data=None, ok=True, status=200):
        self._data, self.ok, self.status_code = data, ok, status

    def json(self):
        return self._data

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


@pytest.fixture()
def client(monkeypatch):
    c = PC.ProwlarrClient.__new__(PC.ProwlarrClient)
    c._url, c._api_key = "http://prowlarr", "k"
    monkeypatch.setattr(c, "is_configured", lambda: True)
    return c


def test_setting_a_priority_writes_the_whole_indexer_back(client, monkeypatch):
    sent = {}
    monkeypatch.setattr(client, "_api_get", lambda path, **kw: {"id": 3, "name": "x", "priority": 25,
                                                                 "fields": [1]})
    monkeypatch.setattr(PC.http_requests, "put",
                        lambda url, json=None, **kw: sent.update(url=url, body=json) or _Resp())
    PC._INDEXER_PRIORITY_CACHE = {3: 25}
    assert client.set_indexer_priority(3, "7") == 7
    assert sent["url"].endswith("/api/v1/indexer/3")
    assert sent["body"] == {"id": 3, "name": "x", "priority": 7, "fields": [1]}
    assert PC._INDEXER_PRIORITY_CACHE is None      # the next search reads the new order


@pytest.mark.parametrize("bad", [0, 51, "x", None])
def test_a_priority_off_prowlarrs_scale_is_refused(client, bad):
    with pytest.raises(ValueError):
        client.set_indexer_priority(3, bad)


def test_prowlarr_refusing_says_so(client, monkeypatch):
    monkeypatch.setattr(client, "_api_get", lambda path, **kw: {"id": 3, "priority": 25})
    monkeypatch.setattr(PC.http_requests, "put", lambda *a, **k: _Resp(ok=False, status=400))
    with pytest.raises(PC.ProwlarrSearchError, match="400"):
        client.set_indexer_priority(3, 10)
