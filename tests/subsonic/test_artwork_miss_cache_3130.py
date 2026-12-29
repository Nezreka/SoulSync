"""#3130: an artist with no picture must not walk every provider on each cover request."""
from __future__ import annotations

import types

import pytest

from core.subsonic import media


class _DB:
    def __init__(self, path):
        self.database_path = str(path)


@pytest.fixture(autouse=True)
def _clear_misses(monkeypatch):
    monkeypatch.setattr(media, "_no_art", {}, raising=False)


def _patch_artwork(monkeypatch, tmp_path, *, found=None, error=None):
    from core.library2 import artwork as A

    calls = []
    cache_dir = tmp_path / "lib2_artwork"

    def artwork_file(database, kind, entity_id):
        return cache_dir / f"{kind}_{entity_id}.jpg"

    def build_artwork(database, conn, config_manager, kind, entity_id, **kwargs):
        calls.append((kind, entity_id))
        if error is not None:
            raise error
        return found

    monkeypatch.setattr(A, "artwork_file", artwork_file)
    monkeypatch.setattr(A, "build_artwork", build_artwork)
    return calls, cache_dir


def test_artist_miss_is_remembered(tmp_path, monkeypatch):
    db = _DB(tmp_path / "library.db")
    calls, _cache_dir = _patch_artwork(monkeypatch, tmp_path)

    assert media.artwork_path(db, None, None, "artist", 134) is None
    assert media.artwork_path(db, None, None, "artist", 134) is None
    assert calls == [("artist", 134)]


def test_album_miss_is_not_remembered(tmp_path, monkeypatch):
    db = _DB(tmp_path / "library.db")
    calls, _cache_dir = _patch_artwork(monkeypatch, tmp_path)

    assert media.artwork_path(db, None, None, "album", 7) is None
    assert media.artwork_path(db, None, None, "album", 7) is None
    assert calls == [("album", 7), ("album", 7)]


def test_cached_file_built_after_miss_is_served_at_once(tmp_path, monkeypatch):
    db = _DB(tmp_path / "library.db")
    calls, cache_dir = _patch_artwork(monkeypatch, tmp_path)

    assert media.artwork_path(db, None, None, "artist", 9) is None
    cached = cache_dir / "artist_9.jpg"
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(b"jpeg")
    assert media.artwork_path(db, None, None, "artist", 9) == str(cached)
    assert calls == [("artist", 9)]


def test_artist_build_error_is_remembered(tmp_path, monkeypatch):
    db = _DB(tmp_path / "library.db")
    calls, _cache_dir = _patch_artwork(monkeypatch, tmp_path, error=RuntimeError("provider failed"))

    assert media.artwork_path(db, None, None, "artist", 21) is None
    assert media.artwork_path(db, None, None, "artist", 21) is None
    assert calls == [("artist", 21)]


def test_miss_is_scoped_to_database_and_artist(tmp_path, monkeypatch):
    first = _DB(tmp_path / "one.db")
    second = _DB(tmp_path / "two.db")
    calls, _cache_dir = _patch_artwork(monkeypatch, tmp_path)

    assert media.artwork_path(first, None, None, "artist", 1) is None
    assert media.artwork_path(first, None, None, "artist", 2) is None
    assert media.artwork_path(second, None, None, "artist", 1) is None
    assert calls == [("artist", 1), ("artist", 2), ("artist", 1)]


def test_artist_miss_expires_after_ttl(tmp_path, monkeypatch):
    db = _DB(tmp_path / "library.db")
    calls, _cache_dir = _patch_artwork(monkeypatch, tmp_path)
    now = [1000.0]
    monkeypatch.setattr(media, "time", types.SimpleNamespace(monotonic=lambda: now[0]))

    assert media.artwork_path(db, None, None, "artist", 5) is None
    now[0] += media.NO_ART_TTL_S - 1
    assert media.artwork_path(db, None, None, "artist", 5) is None
    assert calls == [("artist", 5)]
    now[0] += 2
    assert media.artwork_path(db, None, None, "artist", 5) is None
    assert calls == [("artist", 5), ("artist", 5)]


def test_artist_miss_cache_is_capped(tmp_path, monkeypatch):
    db = _DB(tmp_path / "library.db")
    calls, _cache_dir = _patch_artwork(monkeypatch, tmp_path)
    media._no_art.update({("old", "artist", str(i)): 10**12 for i in range(20001)})

    assert media.artwork_path(db, None, None, "artist", 3) is None
    assert len(media._no_art) < 20001
    assert calls == [("artist", 3)]
