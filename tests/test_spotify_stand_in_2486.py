"""#2486: while spotify is unavailable (a rate-limit ban, a lost sign-in) the
primary source fell back to the first of a fixed list, deezer, without a
word. the stand-in is a setting now, and the switch is logged once."""
from __future__ import annotations

import logging

import core.metadata.registry as registry


class _Down:
    def is_spotify_metadata_available(self):
        return False


class _Up:
    def is_spotify_metadata_available(self):
        return True


def _patch(monkeypatch, cfg, client):
    monkeypatch.setattr(registry, "_get_config_value", lambda k, d=None: cfg.get(k, d))
    monkeypatch.setattr(registry, "get_spotify_client", lambda client_factory=None: client)
    monkeypatch.setattr("core.boot_phase.is_boot_phase", lambda: False)
    monkeypatch.setattr(registry, "_stand_in_noted", None)


def test_the_stand_in_is_a_setting(monkeypatch):
    _patch(monkeypatch, {"metadata.fallback_source": "spotify",
                         "metadata.spotify_unavailable_source": "musicbrainz"}, _Down())
    assert registry.get_primary_source() == "musicbrainz"


def test_no_spotify_client_at_all_uses_the_stand_in_too(monkeypatch):
    _patch(monkeypatch, {"metadata.fallback_source": "spotify",
                         "metadata.spotify_unavailable_source": "musicbrainz"}, None)
    assert registry.get_primary_source() == "musicbrainz"


def test_no_setting_keeps_the_old_default(monkeypatch):
    _patch(monkeypatch, {"metadata.fallback_source": "spotify"}, _Down())
    assert registry.get_primary_source() == registry.METADATA_SOURCE_PRIORITY[0]


def test_a_bad_value_falls_back_to_the_default(monkeypatch):
    _patch(monkeypatch, {"metadata.fallback_source": "spotify",
                         "metadata.spotify_unavailable_source": "spotify"}, _Down())
    assert registry.get_primary_source() == registry.METADATA_SOURCE_PRIORITY[0]


def test_the_switch_is_logged_once_and_spotify_comes_back(monkeypatch):
    cfg = {"metadata.fallback_source": "spotify", "metadata.spotify_unavailable_source": "itunes"}
    _patch(monkeypatch, cfg, _Down())
    seen = []
    monkeypatch.setattr(registry.logger, "warning", lambda msg, *a: seen.append(msg % a))
    for _ in range(3):
        assert registry.get_primary_source() == "itunes"
    assert len(seen) == 1 and "itunes" in seen[0]
    monkeypatch.setattr(registry, "get_spotify_client", lambda client_factory=None: _Up())
    assert registry.get_primary_source() == "spotify"
    monkeypatch.setattr(registry, "get_spotify_client", lambda client_factory=None: _Down())
    registry.get_primary_source()
    assert len(seen) == 2, "a new stretch is noted again"
