"""#2860: Jackett as an indexer manager beside Prowlarr."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import core.jackett_client as J
import core.prowlarr_client as P
from core.indexer_client import IndexerClient
from core.jackett_client import JACKETT_ID_BASE, JackettClient, is_jackett_id, numeric_id
from core.prowlarr_client import ProwlarrSearchError, ProwlarrSearchResult

INDEXERS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<indexers>
  <indexer id="1337x" configured="true"><title>1337x</title><type>public</type>
    <caps><categories><category id="2000" name="Movies"/><category id="5000" name="TV"/></categories></caps>
  </indexer>
  <indexer id="rutracker" configured="true"><title>RuTracker</title><type>semi-private</type>
    <caps><categories><category id="3000" name="Audio"/></categories></caps>
  </indexer>
  <indexer id="notset" configured="false"><title>Not set</title></indexer>
</indexers>"""

RESULTS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">
<channel>
  <item>
    <title>Some Album 2024 FLAC</title>
    <guid>https://tracker/t/1</guid>
    <jackettindexer id="rutracker">RuTracker</jackettindexer>
    <comments>https://tracker/t/1</comments>
    <pubDate>Fri, 18 Dec 2026 10:00:00 +0000</pubDate>
    <size>734003200</size>
    <link>http://jackett:9117/dl/rutracker/?jackett_apikey=k&amp;path=abc</link>
    <category>3040</category>
    <torznab:attr name="category" value="3040"/>
    <torznab:attr name="seeders" value="12"/>
    <torznab:attr name="peers" value="15"/>
    <torznab:attr name="grabs" value="40"/>
    <torznab:attr name="infohash" value="ABCDEF0123456789ABCDEF0123456789ABCDEF01"/>
    <torznab:attr name="magneturl" value="magnet:?xt=urn:btih:ABCDEF"/>
  </item>
  <item>
    <title>Magnet Only</title>
    <guid>magnet-guid</guid>
    <link>magnet:?xt=urn:btih:FFFF</link>
    <enclosure url="magnet:?xt=urn:btih:FFFF" length="1000" type="application/x-bittorrent"/>
    <torznab:attr name="seeders" value="3"/>
  </item>
</channel>
</rss>"""


class _Resp:
    def __init__(self, text, status=200):
        self.text = text
        self.status_code = status
        self.ok = 200 <= status < 300


@pytest.fixture()
def cfg(monkeypatch):
    values = {}
    monkeypatch.setattr(J.config_manager, "get", lambda key, default=None: values.get(key, default))
    monkeypatch.setattr(J.config_manager, "set", lambda key, value: values.__setitem__(key, value))
    monkeypatch.setattr(P.config_manager, "get", lambda key, default=None: values.get(key, default))
    J.clear_cache()
    with P._INDEXER_PRIORITY_LOCK:
        P._INDEXER_PRIORITY_CACHE = None
    yield values
    J.clear_cache()


@pytest.fixture()
def jackett_http(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append((url, list(params or [])))
        t = dict(params or []).get("t")
        if t == "indexers":
            return _Resp(INDEXERS_XML)
        if t == "caps":
            return _Resp("<caps><server title='Jackett'/></caps>")
        return _Resp(RESULTS_XML)

    monkeypatch.setattr(J.http_requests, "get", fake_get)
    return calls


def _jackett_on(cfg):
    cfg["jackett.url"] = "http://jackett:9117/"
    cfg["jackett.api_key"] = "k"


def test_numeric_ids_are_stable_and_far_from_prowlarr():
    a = numeric_id("1337x")
    assert a == numeric_id("1337X") == numeric_id(" 1337x ")
    assert a != numeric_id("rutracker")
    assert JACKETT_ID_BASE <= a < 2**31        # fits a 32-bit int everywhere
    assert is_jackett_id(a) and not is_jackett_id(42) and not is_jackett_id("x")


def test_indexer_list_reads_only_configured(cfg, jackett_http):
    _jackett_on(cfg)
    cfg["jackett.priorities"] = {"rutracker": 3}
    got = {ix.name: ix for ix in JackettClient().get_indexers_sync()}
    assert set(got) == {"1337x", "RuTracker"}
    ru = got["RuTracker"]
    assert ru.id == numeric_id("rutracker") and ru.protocol == "torrent"
    assert ru.priority == 3 and got["1337x"].priority == P.DEFAULT_INDEXER_PRIORITY
    assert ru.categories == [3000] and ru.capabilities["source"] == "jackett"
    assert jackett_http[0][0] == "http://jackett:9117/api/v2.0/indexers/all/results/torznab/api"
    assert ("apikey", "k") in jackett_http[0][1]


def test_results_parse_into_prowlarr_records(cfg, jackett_http):
    _jackett_on(cfg)
    out = JackettClient().search_sync("some album", [3000, 3040], [], 50)
    first, magnet_only = out
    assert isinstance(first, ProwlarrSearchResult)
    assert first.title == "Some Album 2024 FLAC" and first.protocol == "torrent"
    assert first.indexer_id == numeric_id("rutracker") and first.indexer_name == "RuTracker"
    assert first.download_url.startswith("http://jackett:9117/dl/rutracker/")
    assert first.magnet_uri == "magnet:?xt=urn:btih:ABCDEF"
    assert (first.size, first.seeders, first.leechers, first.grabs) == (734003200, 12, 3, 40)
    assert first.categories == [3040]
    assert first.info_hash == "ABCDEF0123456789ABCDEF0123456789ABCDEF01"
    # a magnet link is never handed over as a download url
    assert magnet_only.download_url is None and magnet_only.magnet_uri.startswith("magnet:")
    assert magnet_only.size == 1000
    params = dict(jackett_http[-1][1])
    assert params["q"] == "some album" and params["cat"] == "3000,3040" and params["t"] == "search"


def test_named_indexers_search_by_slug(cfg, jackett_http):
    _jackett_on(cfg)
    client = JackettClient()
    client.search_sync("x", [], client.slugs_for([numeric_id("1337x")]), 10, "tvsearch",
                       [("season", 2), ("ep", 5), ("tvdbid", 99), ("imdbid", "")])
    url, params = jackett_http[-1]
    assert "/indexers/1337x/results/" in url
    p = dict(params)
    assert p["t"] == "tvsearch" and p["season"] == 2 and p["ep"] == 5 and p["tvdbid"] == 99
    assert "imdbid" not in p                     # blanks are left out, as prowlarr's are


def test_torznab_error_and_doctype_raise(cfg, monkeypatch):
    _jackett_on(cfg)
    monkeypatch.setattr(J.http_requests, "get", lambda *a, **k: _Resp(
        '<error code="100" description="Invalid API Key"/>', 401))
    with pytest.raises(ProwlarrSearchError, match="Invalid API Key"):
        JackettClient().search_sync("x", [], [], 10)
    monkeypatch.setattr(J.http_requests, "get", lambda *a, **k: _Resp(
        '<!DOCTYPE x [<!ENTITY a "aaaa">]><rss>&a;</rss>'))
    with pytest.raises(ProwlarrSearchError, match="DOCTYPE"):
        JackettClient().search_sync("x", [], [], 10)


# ── the combined client ──

def _prowlarr_result(title="from prowlarr", indexer_id=4):
    return ProwlarrSearchResult(guid=title, title=title, indexer_id=indexer_id,
                                indexer_name="P", protocol="torrent")


def test_prowlarr_only_is_unchanged(cfg, monkeypatch):
    cfg["prowlarr.url"], cfg["prowlarr.api_key"] = "http://p:9696", "pk"
    seen = {}

    def base(self, query, categories, indexer_ids, limit, *rest):
        seen["ids"], seen["rest"] = indexer_ids, rest
        return [_prowlarr_result()]

    monkeypatch.setattr(P.ProwlarrClient, "_search_sync", base)
    out = IndexerClient()._search_sync("q", [3000], [4, 7], 10, "search", [], 20, None, True)
    assert [r.title for r in out] == ["from prowlarr"]
    # passed straight through, throttle flag included
    assert seen["ids"] == [4, 7] and seen["rest"][-1] is True


def test_ids_route_to_their_manager(cfg, monkeypatch, jackett_http):
    cfg["prowlarr.url"], cfg["prowlarr.api_key"] = "http://p:9696", "pk"
    _jackett_on(cfg)
    monkeypatch.setattr("core.prowlarr_throttle.wait_for_slot", lambda *a, **k: True)
    seen = {}

    def base(self, query, categories, indexer_ids, limit, *rest):
        seen["ids"] = indexer_ids
        return [_prowlarr_result()]

    monkeypatch.setattr(P.ProwlarrClient, "_search_sync", base)
    client = IndexerClient()
    ru = numeric_id("rutracker")

    out = client._search_sync("q", [3000], [4, ru], 10)
    assert seen["ids"] == [4]
    assert "/indexers/rutracker/results/" in jackett_http[-1][0]
    assert {r.title for r in out} >= {"from prowlarr", "Some Album 2024 FLAC"}

    # only a jackett id: prowlarr isn't asked at all
    seen.clear()
    client._search_sync("q", [3000], [ru], 10)
    assert "ids" not in seen

    # only a prowlarr id: jackett isn't asked
    before = len(jackett_http)
    client._search_sync("q", [3000], [4], 10)
    assert seen["ids"] == [4] and len(jackett_http) == before

    # none named: both, jackett on 'all'
    client._search_sync("q", [3000], [], 10)
    assert "/indexers/all/results/" in jackett_http[-1][0]


def test_one_manager_down_keeps_the_other(cfg, monkeypatch, jackett_http):
    cfg["prowlarr.url"], cfg["prowlarr.api_key"] = "http://p:9696", "pk"
    _jackett_on(cfg)
    monkeypatch.setattr("core.prowlarr_throttle.wait_for_slot", lambda *a, **k: True)

    def broken(self, *a, **k):
        raise ProwlarrSearchError("prowlarr is down")

    monkeypatch.setattr(P.ProwlarrClient, "_search_sync", broken)
    out = IndexerClient()._search_sync("q", [], [], 10)
    assert out and all(r.protocol == "torrent" for r in out)

    monkeypatch.setattr(J.http_requests, "get", lambda *a, **k: _Resp("", 500))
    with pytest.raises(ProwlarrSearchError, match="Prowlarr: prowlarr is down; Jackett"):
        IndexerClient()._search_sync("q", [], [], 10)


def test_jackett_only_never_calls_prowlarr(cfg, monkeypatch, jackett_http):
    _jackett_on(cfg)
    monkeypatch.setattr("core.prowlarr_throttle.wait_for_slot", lambda *a, **k: True)
    called = []
    jackett_get = J.http_requests.get

    def spy(url, *a, **k):
        if "/api/v1/" in url:                    # a prowlarr endpoint
            called.append(url)
            return _Resp("[]")
        return jackett_get(url, *a, **k)

    monkeypatch.setattr(J.http_requests, "get", spy)
    client = IndexerClient()
    assert client.is_configured()
    assert [ix.name for ix in client._get_indexers_sync()] == ["1337x", "RuTracker"]
    assert client._backed_off_indexer_ids() == set()
    # an old allowlist of prowlarr ids still searches jackett, never nothing
    out = client._search_sync("q", [], [4], 10)
    assert out and "/indexers/all/results/" in jackett_http[-1][0]
    assert called == []


def test_jackett_priority_is_kept_in_soulsync(cfg, jackett_http):
    _jackett_on(cfg)
    client = IndexerClient()
    assert client.set_indexer_priority(numeric_id("1337x"), 2) == 2
    assert cfg["jackett.priorities"] == {"1337x": 2}
    assert {ix.name: ix.priority for ix in client._get_indexers_sync()}["1337x"] == 2
    with pytest.raises(ValueError):
        client.set_indexer_priority(numeric_id("1337x"), 99)
    with pytest.raises(ProwlarrSearchError):
        client.set_indexer_priority(numeric_id("gone"), 5)


def test_connection_test_counts_indexers(cfg, jackett_http, monkeypatch):
    _jackett_on(cfg)
    from core import connection_test
    monkeypatch.setattr(connection_test, "config_manager", SimpleNamespace(get=cfg.get), raising=False)
    ok, message = connection_test.run_service_test("jackett", {})
    assert ok and message == "Connected to Jackett: 2 indexers"


def test_checklist_counts_jackett_as_an_indexer_manager():
    from core.onboarding import checklist
    values = {"download_source.mode": "hifi", "jackett.url": "http://j:9117"}
    items = {i["id"]: i for i in checklist.build(
        lambda key, default=None: values.get(key, default), profile_count=1)["items"]}
    assert items["torrent"]["done"]


def test_a_jackett_download_link_names_its_indexer():
    from core.prowlarr_throttle import indexer_id_from_url
    url = "http://jackett:9117/dl/rutracker/?jackett_apikey=k&path=abc&file=x"
    assert indexer_id_from_url(url) == numeric_id("rutracker")
    assert indexer_id_from_url("http://prowlarr:9696/12/download?apikey=k") == 12
    # a /dl/ path that isn't jackett's is left alone
    assert indexer_id_from_url("http://example/dl/thing/") is None


def test_a_429_from_one_jackett_indexer_rests_only_it(cfg, monkeypatch):
    _jackett_on(cfg)
    rested, paused = [], []
    monkeypatch.setattr("core.prowlarr_throttle.note_indexer_rate_limited",
                        lambda i, r=None: rested.append((i, r)))
    monkeypatch.setattr("core.prowlarr_throttle.note_rate_limited",
                        lambda r=None: paused.append(r))
    resp = _Resp("", 429)
    resp.headers = {"Retry-After": "30"}
    monkeypatch.setattr(J.http_requests, "get", lambda *a, **k: resp)
    with pytest.raises(ProwlarrSearchError):
        JackettClient().search_sync("x", [], ["1337x"], 10)
    assert rested == [(numeric_id("1337x"), "30")] and paused == []
    with pytest.raises(ProwlarrSearchError):
        JackettClient().search_sync("x", [], [], 10)
    assert paused == ["30"]
