"""a found ffmpeg is remembered for a while, a missing one never is.

GET /api/settings asks every download source is_configured(); youtube's
answer runs _check_ffmpeg, and shutil.which walked PATH x PATHEXT on every
call (about 200 stats on windows). that was most of the request.
"""

from __future__ import annotations

import pytest

import core.youtube_client as yc
from core.youtube_client import YouTubeClient


@pytest.fixture
def client():
    # skip __init__: only the check is under test
    return YouTubeClient.__new__(YouTubeClient)


def _count_which(monkeypatch, answer):
    calls = []

    def fake(name):
        calls.append(name)
        return answer

    monkeypatch.setattr('shutil.which', fake)
    return calls


def test_a_found_ffmpeg_is_not_looked_up_again(monkeypatch, client):
    calls = _count_which(monkeypatch, '/usr/bin/ffmpeg')
    assert client._check_ffmpeg() is True
    assert client._check_ffmpeg() is True
    assert client._check_ffmpeg() is True
    assert calls == ['ffmpeg']


def test_the_answer_is_checked_again_after_the_ttl(monkeypatch, client):
    calls = _count_which(monkeypatch, '/usr/bin/ffmpeg')
    now = [1000.0]
    monkeypatch.setattr(yc.time, 'monotonic', lambda: now[0])
    assert client._check_ffmpeg() is True
    now[0] += yc._FFMPEG_FOUND_TTL_S - 1
    assert client._check_ffmpeg() is True
    assert len(calls) == 1
    now[0] += 2
    assert client._check_ffmpeg() is True
    assert len(calls) == 2


def test_a_missing_ffmpeg_is_looked_for_every_time(monkeypatch, tmp_path, client):
    calls = _count_which(monkeypatch, None)
    # an empty tools/ (see test_youtube_ffmpeg_no_eager_download.py), and
    # pytest keeps the auto download off
    (tmp_path / 'iso').mkdir()
    monkeypatch.setattr(yc, 'Path', lambda *a, **k: tmp_path / 'iso' / 'x' / 'marker')
    assert client._check_ffmpeg() is False
    assert client._check_ffmpeg() is False
    assert calls == ['ffmpeg', 'ffmpeg']
    # and the moment it shows up, it's found
    monkeypatch.setattr('shutil.which', lambda name: '/usr/bin/ffmpeg')
    assert client._check_ffmpeg() is True


def test_each_client_keeps_its_own_answer(monkeypatch):
    calls = _count_which(monkeypatch, '/usr/bin/ffmpeg')
    YouTubeClient.__new__(YouTubeClient)._check_ffmpeg()
    YouTubeClient.__new__(YouTubeClient)._check_ffmpeg()
    assert len(calls) == 2
