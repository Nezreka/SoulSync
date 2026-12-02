"""download_source.album_hybrid_order: the same sources, in an album order.

It only rearranges the sources the main order has on, never turns one on,
and singles never read it.
"""

from __future__ import annotations

import pytest

from core.downloads.album_bundle_dispatch import per_track_exclusions
from core.downloads.master import _resolve_album_bundle_sources
from core.downloads.source_policy import album_source_order, source_policy_from_settings
from core.library2.album_upgrade_sources import enabled_sources

MAIN = ['soulseek', 'deezer_dl', 'torrent', 'youtube', 'tidal']


class _Cfg:
    def __init__(self, **values):
        self.values = {k.replace('__', '.'): v for k, v in values.items()}

    def get(self, key, default=None):
        return self.values.get(key, default)


def _order(album):
    return album_source_order(MAIN, _Cfg(download_source__album_hybrid_order=album).get)


@pytest.mark.parametrize("album,expected", [
    ([], MAIN),
    (None, MAIN),
    ('torrent', MAIN),                      # not a list: ignored
    (['soulseek', 'torrent'], ['soulseek', 'torrent', 'deezer_dl', 'youtube', 'tidal']),
    (['torrent'], ['torrent', 'soulseek', 'deezer_dl', 'youtube', 'tidal']),
    (['TORRENT', ' soulseek '], ['torrent', 'soulseek', 'deezer_dl', 'youtube', 'tidal']),
    (['deezer', 'torrent'], ['deezer_dl', 'torrent', 'soulseek', 'youtube', 'tidal']),  # alias
    (['usenet', 'qobuz', 'torrent'], ['torrent', 'soulseek', 'deezer_dl', 'youtube', 'tidal']),
    (['torrent', 'torrent', 'soulseek'], ['torrent', 'soulseek', 'deezer_dl', 'youtube', 'tidal']),
])
def test_album_order_rearranges_only(album, expected):
    assert _order(album) == expected
    assert sorted(_order(album)) == sorted(MAIN)  # same sources, always


def _bundle(album=None, **extra):
    values = {'download_source.mode': 'hybrid', 'download_source.hybrid_order': MAIN}
    if album is not None:
        values['download_source.album_hybrid_order'] = album
    values.update(extra)
    cfg = _Cfg()
    cfg.values = values
    return _resolve_album_bundle_sources(cfg)


def test_whole_album_sources_follow_the_album_order():
    assert _bundle() == ['soulseek']                               # today
    assert _bundle(['soulseek', 'torrent']) == ['soulseek', 'torrent']
    assert _bundle(['torrent', 'soulseek']) == ['torrent', 'soulseek']
    # a per-track source named early still ends the album sources there
    assert _bundle(['soulseek', 'deezer', 'torrent']) == ['soulseek']


def test_with_usenet_on_too():
    main = ['soulseek', 'deezer_dl', 'torrent', 'usenet', 'youtube', 'tidal']
    cfg = _Cfg()
    cfg.values = {'download_source.mode': 'hybrid', 'download_source.hybrid_order': main,
                  'download_source.album_hybrid_order': ['soulseek', 'torrent', 'usenet']}
    assert _resolve_album_bundle_sources(cfg) == ['soulseek', 'torrent', 'usenet']


def test_singles_never_read_the_album_order():
    values = {'download_source.mode': 'hybrid', 'download_source.hybrid_order': MAIN,
              'download_source.album_hybrid_order': ['torrent', 'soulseek']}
    policy = source_policy_from_settings(lambda k, d=None: values.get(k, d))
    assert [s for s in policy.source_chain] == ['soulseek', 'deezer', 'torrent', 'youtube', 'tidal']


def test_an_albums_leftover_tracks_still_skip_torrent_and_usenet():
    batch = {'is_album_download': True}
    out = per_track_exclusions(batch, lambda k, d=None: d, hybrid=True,
                               bundle_sources=_bundle(['soulseek', 'torrent']))
    assert set(out or []) >= {'torrent', 'usenet'}


def test_lidarr_given_the_album_is_skipped_per_track():
    main = ['soulseek', 'deezer_dl', 'lidarr']
    cfg = _Cfg()
    cfg.values = {'download_source.mode': 'hybrid', 'download_source.hybrid_order': main,
                  'download_source.album_hybrid_order': ['lidarr', 'soulseek']}
    bundle = _resolve_album_bundle_sources(cfg)
    assert bundle == ['lidarr', 'soulseek']
    out = per_track_exclusions({'is_album_download': True}, lambda k, d=None: d,
                               hybrid=True, bundle_sources=bundle)
    assert 'lidarr' in out


def test_album_upgrades_follow_the_album_order():
    values = {'download_source.mode': 'hybrid', 'download_source.hybrid_order': MAIN,
              'download_source.album_hybrid_order': ['torrent', 'soulseek']}
    got = enabled_sources(lambda k, d=None: values.get(k, d))
    assert got.index('torrent') < got.index('soulseek')
    del values['download_source.album_hybrid_order']
    got = enabled_sources(lambda k, d=None: values.get(k, d))
    assert got.index('soulseek') < got.index('torrent')
