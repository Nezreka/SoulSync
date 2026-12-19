"""Tests for the games art cache (P1a): download-once semantics and
the miss/failure split — a 404 is a miss (None), a broken download is
an ArtFetchError, and a non-image body is never filed as art.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.games.artcache import ArtFetchError, GamesArtCache, default_art_cache_dir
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
