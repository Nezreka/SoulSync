"""Tests for the games art cache (P1a): download-once semantics and
the miss/failure split — a 404 is a miss (None), a broken download is
an ArtFetchError, and a non-image body is never filed as art.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core import data_dir
from core.games import enrichment as enrichment_mod
from core.games.artcache import ArtFetchError, GamesArtCache, default_art_cache_dir
from core.games.enrichment import GamesEnrichment
from tests.games.fake_http import PNG_BYTES, FakeHTTP, FakeResponse

_URL = "https://img.example/box.png"


def _cache(tmp_path: Path, http: FakeHTTP, **kwargs) -> GamesArtCache:
    return GamesArtCache(tmp_path / "art", http=http, **kwargs)


def _png_response() -> FakeResponse:
    return FakeResponse(200, content=PNG_BYTES, headers={"Content-Type": "image/png"})


def test_fetch_downloads_once_then_serves_from_disk(tmp_path: Path) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example", _png_response())
    cache = _cache(tmp_path, http)
    first = cache.fetch(_URL)
    second = cache.fetch(_URL)
    assert first is not None and first == second
    assert first.read_bytes() == PNG_BYTES
    assert len(http.calls) == 1  # the second fetch never hit the network


def test_fetch_404_is_a_miss(tmp_path: Path) -> None:
    http = FakeHTTP()  # unrouted → 404
    assert _cache(tmp_path, http).fetch(_URL) is None


def test_fetch_non_image_body_is_a_miss_and_leaves_no_file(tmp_path: Path) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example", FakeResponse(
        200, content=b"<html>not an image</html>",
        headers={"Content-Type": "text/html"}))
    cache = _cache(tmp_path, http)
    assert cache.fetch(_URL) is None
    assert list((tmp_path / "art").rglob("*.*")) == []


def test_fetch_http_500_is_a_failure_not_a_miss(tmp_path: Path) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example", FakeResponse(500))
    with pytest.raises(ArtFetchError):
        _cache(tmp_path, http).fetch(_URL)


def test_fetch_oversize_download_is_a_failure(tmp_path: Path) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example", _png_response())
    with pytest.raises(ArtFetchError):
        _cache(tmp_path, http, max_bytes=8).fetch(_URL)


def test_default_dir_honours_the_env_override(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GAMES_ART_CACHE_DIR", str(tmp_path / "elsewhere"))
    assert default_art_cache_dir() == tmp_path / "elsewhere"


def test_covers_live_in_the_data_folder(tmp_path: Path, monkeypatch) -> None:
    """the app folder's storage/ isn't on a docker volume: every update lost them"""
    monkeypatch.delenv("GAMES_ART_CACHE_DIR", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "music_library.db"))
    monkeypatch.setenv(data_dir.LEGACY_APP_ENV, str(tmp_path / "app"))
    assert default_art_cache_dir() == tmp_path / "data" / "games_art"
    # an install that has them in the app folder goes on with those
    old = tmp_path / "app" / "storage" / "games_art"
    (old / "ab").mkdir(parents=True)
    assert default_art_cache_dir() == old


# ── a picture that's gone from the disk ─────────────────────────────────────

def _with_covers(library, tmp_path: Path, http: FakeHTTP, *urls: str, source: str = "libretro"):
    """the enrichment service of a library whose covers' files are gone"""
    service = GamesEnrichment(library.db, art_cache_dir=tmp_path / "art", http=http)
    keys = []
    for url, game in zip(urls, library.search_catalog(""), strict=False):
        key = GamesArtCache.key_for_url(url)
        library.db.record_art(game["id"], "boxart", source, url, f"storage\\games_art\\{key[:2]}\\{key[2:4]}\\{key}.png")
        keys.append(key)
    assert len(keys) == len(urls)
    return service, keys


def test_a_lost_cover_is_fetched_again_once(library, tmp_path: Path) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example", _png_response())
    service, [key] = _with_covers(library, tmp_path, http, _URL)
    assert service.art_file(key).read_bytes() == PNG_BYTES
    assert service.art_file(key).is_file() and len(http.calls) == 1
    # a key no game has a picture under is nobody's to ask
    assert service.art_file("0" * 64) is None and len(http.calls) == 1


def test_a_lost_cover_its_source_no_longer_has_is_not_asked_for_all_day(library, tmp_path: Path) -> None:
    http = FakeHTTP()  # 404
    service, [key] = _with_covers(library, tmp_path, http, _URL)
    assert service.art_file(key) is None and service.art_file(key) is None
    assert len(http.calls) == 1


def test_a_source_that_is_down_is_left_alone_for_a_minute(library, tmp_path: Path, monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(enrichment_mod.time, "monotonic", lambda: now[0])
    http, up = FakeHTTP(), []
    http.add("GET", "img.example", lambda _call: _png_response() if up else FakeResponse(503))
    http.add("GET", "other.example", _png_response())
    other = "https://other.example/box.png"
    service, [a, b, c] = _with_covers(library, tmp_path, http, _URL, _URL + "?2", other)
    assert service.art_file(a) is None
    assert service.art_file(b) is None and len(http.calls) == 1, "a page of covers doesn't wait for it sixty times"
    assert service.art_file(c) is not None, "the others are asked"
    up.append(True)
    now[0] += 61
    assert service.art_file(b) is not None
    assert service.art_file(a) is None, "the one that failed can wait a little longer"
    now[0] += 600
    assert service.art_file(a) is not None


def test_a_romm_server_is_only_ever_asked_itself(library, tmp_path: Path) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example", _png_response())
    service, [key] = _with_covers(library, tmp_path, http, _URL, source="romm")
    assert service.art_file(key) is not None and http.calls[0]["allow_redirects"] is False


def test_a_collections_own_picture_is_nobodys_to_download(library, tmp_path: Path) -> None:
    http = FakeHTTP()
    service, _ = _with_covers(library, tmp_path, http)
    game = library.search_catalog("")[0]["id"]
    key = "ab" * 32  # the picture's own content, not where it came from
    for where in ("/roms/snes/media/alpha.png", "https://img.example/alpha.png", None):
        library.db.record_art(game, "boxart", "gamelist", where, f"/data/games_art/ab/ab/{key}.png")
        service._no_art_until.clear()
        assert service.art_file(key) is None
    assert not http.calls
