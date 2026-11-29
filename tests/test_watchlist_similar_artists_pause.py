"""The watchlist scan asks MusicMap for similar artists only while the
Similar Artists enrichment is running: pausing it stops both callers."""

from __future__ import annotations

from types import SimpleNamespace

from core.watchlist_scanner import WatchlistScanner


def _scanner(monkeypatch, paused):
    from core.settings import config_manager
    real = config_manager.get
    monkeypatch.setattr(config_manager, "get",
                        lambda key, default=None: paused if key == "similar_artists_enrichment_paused"
                        else real(key, default))
    sc = WatchlistScanner.__new__(WatchlistScanner)
    calls = []
    sc._fetch_similar_artists_from_musicmap = lambda name, limit=20: calls.append(name) or []
    return sc, calls


def test_a_paused_similar_artists_source_asks_musicmap_nothing(monkeypatch):
    sc, calls = _scanner(monkeypatch, True)
    assert sc.update_similar_artists(SimpleNamespace(artist_name="Radiohead")) is True
    assert calls == []


def test_it_asks_musicmap_when_not_paused(monkeypatch):
    sc, calls = _scanner(monkeypatch, False)
    sc.update_similar_artists(SimpleNamespace(artist_name="Radiohead"))
    assert calls == ["Radiohead"]
