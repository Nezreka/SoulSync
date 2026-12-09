"""#2520: navidrome covers in Year in Listening and Stats.

the cover url went through normalize_image_url twice (cache build, then
read) and the second pass sent SoulSync's own /api/navidrome/cover/<id> to
Navidrome, which 404s. and the cover route never connected the client, so
right after a restart every cover 404'd until something else connected it.

normalization fix from PR #2521 by SHANNWD."""

from types import SimpleNamespace


def _navidrome_config():
    return SimpleNamespace(
        get_active_media_server=lambda: 'navidrome',
        get_navidrome_config=lambda: {
            'base_url': 'http://navidrome:4533', 'username': 'u', 'password': 'p'},
    )


def test_a_navidrome_cover_survives_a_second_normalization(monkeypatch):
    from core.metadata import artwork
    import core.image_cache as image_cache

    monkeypatch.setattr(artwork, 'get_config_manager', _navidrome_config)
    monkeypatch.setattr(artwork, '_active_client_image_url', lambda _: None)
    monkeypatch.setattr(image_cache, 'cached_image_url', lambda u: '/api/image-cache/' + 'b' * 64)

    once = artwork.normalize_image_url('/rest/getCoverArt?id=al-123')
    assert once == '/api/navidrome/cover/al-123'
    assert artwork.normalize_image_url(once) == once
    assert artwork.normalize_image_url(artwork.normalize_image_url(once)) == once


def test_the_cover_route_connects_the_client_first(monkeypatch, tmp_path):
    import web_server

    calls = []
    image = tmp_path / 'cover.jpg'
    image.write_bytes(b'\xff\xd8\xff')

    class Client:
        base_url = None

        def ensure_connection(self):
            calls.append('connect')
            self.base_url = 'http://navidrome:4533'
            return True

        def build_cover_art_url(self, cover_id):
            calls.append('build')
            return f'{self.base_url}/rest/getCoverArt?id={cover_id}' if self.base_url else None

    monkeypatch.setattr(web_server.media_server_engine, 'client', lambda kind: Client())
    import core.image_cache as image_cache
    monkeypatch.setattr(image_cache, 'get_image_cache', lambda: SimpleNamespace(
        get_url=lambda url: SimpleNamespace(path=str(image), mime_type='image/jpeg')))

    with web_server.app.test_request_context('/api/navidrome/cover/al-1'):
        # the route body itself (requires("music.access") is checked elsewhere)
        resp = web_server.navidrome_cover.__wrapped__('al-1')
    status = resp[1] if isinstance(resp, tuple) else resp.status_code
    assert status == 200
    assert calls[:2] == ['connect', 'build']
