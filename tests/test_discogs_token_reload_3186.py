"""#3186: a Discogs token saved in Settings is used without a restart.

The settings save handler re-reads the Last.fm and Genius keys through
``_init_client()``; the Discogs worker read its token once, at startup.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from core.discogs_worker import DiscogsWorker


def test_init_client_reads_a_newly_saved_token():
    tokens = {'discogs.token': ''}
    with patch('core.settings.config_manager.get', side_effect=lambda key, default=None: tokens.get(key, default)):
        worker = DiscogsWorker(database=MagicMock())
        assert not worker.client.is_authenticated()

        tokens['discogs.token'] = 'new-token'
        worker._init_client()

    assert worker.client.is_authenticated()
    assert worker.client.session.headers['Authorization'] == 'Discogs token=new-token'
