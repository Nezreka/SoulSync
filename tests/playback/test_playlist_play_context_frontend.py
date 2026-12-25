"""the web player tells the server which playlist a song was started from, so
a playlist set to "don't count plays" can keep it out (core/playback/record_play).

play-playlist.ts puts play_context on every queued row; this pins the old
player carrying it from the queue row onto the playing track and into both
calls that count or announce a play.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "webui/static/media-player.js").read_text(encoding="utf-8")


def _function(name: str) -> str:
    start = SOURCE.index(f"function {name}(")
    nxt = re.search(r"\n(async )?function \w+\(", SOURCE[start + 10:])
    return SOURCE[start:start + 10 + (nxt.start() if nxt else len(SOURCE))]


def test_a_queued_library_row_keeps_its_playlist_when_it_plays():
    body = _function("playQueueItem")
    assert "play_context: track.play_context || null" in body


def test_the_play_log_sends_the_playlist():
    body = _function("npMaybeLogPlay")
    assert "'/api/library/log-play'" in body
    assert "context: currentTrack.play_context || null" in body


def test_now_playing_sends_the_playlist():
    body = _function("npMaybeSendNowPlaying")
    assert "'/api/library/now-playing'" in body
    assert "JSON.stringify(npNowPlayingBody())" in body
    assert "context: currentTrack.play_context || null" in _function("npNowPlayingBody")
