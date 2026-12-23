"""Tidal answers some tracks with a 30 second sample. it was downloaded, failed
the length check and went to quarantine."""

from types import SimpleNamespace

import pytest

from core import tidal_download_client as module


def _playlist(seconds):
    n = int(seconds // 4)
    return "#EXTM3U\n" + "".join(f"#EXTINF:4.0,\nseg{i}.mp4\n" for i in range(n)) + "#EXT-X-ENDLIST\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    c = module.TidalDownloadClient.__new__(module.TidalDownloadClient)
    c.download_path, c._engine, c.shutdown_check = tmp_path, None, None
    c.asked, c.segments = [], []

    def answer(attrs, seconds, track_seconds):
        def track(_id):
            if track_seconds is None:
                raise RuntimeError("no answer")
            return SimpleNamespace(duration=track_seconds)
        c.session = SimpleNamespace(access_token="t", check_login=lambda: True, track=track)
        body = {"data": {"attributes": {"uri": "https://x/p.m3u8", **attrs}}}
        c._get_with_rate_limit_retry = lambda *a, **k: c.asked.append(1) or SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: body)
        monkeypatch.setattr(module.http_requests, "get", lambda *a, **k: SimpleNamespace(
            raise_for_status=lambda: None, text=_playlist(seconds)))

    def segment(url):
        c.segments.append(url)
        raise RuntimeError("stop here")
    c._download_segment_with_retry = segment
    c.answer = answer
    return c


@pytest.mark.parametrize("attrs, seconds", [({"trackPresentation": "PREVIEW"}, 28), ({}, 28)])
def test_a_preview_is_not_downloaded_in_any_quality(client, attrs, seconds):
    client.answer(attrs, seconds, 240)
    assert client._download_sync("d1", 7, "Artist - Song") is None
    assert not client.segments and len(client.asked) == 1


@pytest.mark.parametrize("seconds, track_seconds", [(240, 240), (28, 29), (28, None)])
def test_whole_tracks_short_tracks_and_unknown_lengths_are_downloaded(client, seconds, track_seconds):
    client.answer({"trackPresentation": "FULL"}, seconds, track_seconds)
    client._download_sync("d1", 7, "Artist - Song")
    assert client.segments
