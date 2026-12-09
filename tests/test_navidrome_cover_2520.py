"""Regression tests for Navidrome cover double-normalization and lazy connection (#2520)."""

from types import SimpleNamespace


def _navidrome_config():
    return SimpleNamespace(
        get_active_media_server=lambda: 'navidrome',
        get_navidrome_config=lambda: {
            'base_url': 'http://navidrome:4533',
            'username': 'u',
            'password': 'p',
        },
    )


def test_navidrome_cover_survives_second_normalization(monkeypatch):
    from core.metadata import artwork
    import core.image_cache as image_cache

    monkeypatch.setattr(artwork, 'get_config_manager', _navidrome_config)
    monkeypatch.setattr(artwork, '_active_client_image_url', lambda _: None)
    monkeypatch.setattr(image_cache, 'cached_image_url', lambda u: '/api/image-cache/' + 'b' * 64)

    once = artwork.normalize_image_url('/rest/getCoverArt?id=al-123')
    assert once == '/api/navidrome/cover/al-123'
    assert artwork.normalize_image_url(once) == once
