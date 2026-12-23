"""A music video is not a song: a torrent or usenet search leaves videos out,
and a torrent whose file list has no audio is refused before it is added."""

from __future__ import annotations

import asyncio

import pytest

import core.torrent_clients.base as base
from core.download_plugins import torrent as torrent_mod
from core.download_plugins.torrent import prowlarr_search_with_variants
from core.prowlarr_client import ProwlarrSearchResult
from core.quality.release_format import is_video_release
from tests.test_torrent_file_pick import _bencode


@pytest.mark.parametrize("title,categories", [
    ("Dua Lipa - Training Season 1080p WEB-DL x264-GRP", [3000]),
    ("Bonnie Tyler - Total Eclipse of the Heart 2160p AV1", []),
    ("Example_Artist-Signal_Fire-DE-WEB-2160p-AV1-2025-GROUP", None),
    ("Artist-Song-x264-2012-GRP", [3000]),
    ("Artist - Song 1080p WEBRip AAC H.264", [3000]),
    ("Artist - Song (Official Video)", [3020]),
    ("Artist - Song", [3000, 3020]),            # the leaf, and its parent
    ("Artist - Live in London", [2000, 2040]),
])
def test_a_video_is_told_from_its_title_or_its_category(title, categories):
    assert is_video_release(title, categories)


@pytest.mark.parametrize("title,categories", [
    ("Artist - Album (2020) [FLAC]", [3000, 3040]),
    ("Artist - Album", [3000]),                 # an indexer that only knows the parent
    ("Artist - Album", []),
    ("Artist-Album-WEB-2016-GRP", [3010]),
    ("Artist - Album", [3020, 3040]),           # filed as both
    ("Artist - Album [FLAC]", [3020]),          # filed wrong, the title says what it is
    ("Artist - Live 1080p BluRay x264 + FLAC", [3000]),
    ("Artist - 1080p", [3000]),                 # a name, not a resolution of anything
    ("Artist - X&Y [Blu-ray Audio]", [3000]),
    ("Artist - AV1 [MP3 320]", [3000]),
    ("Artist - Album", [100023]),               # a tracker's own number says nothing
])
def test_music_is_not_taken_for_a_video(title, categories):
    assert not is_video_release(title, categories)


class _Prowlarr:
    def __init__(self, answers):
        self.answers = answers
        self.asked = []

    def indexer_ids_for_protocol(self, ids, protocol):
        return list(ids)

    async def resolve_search_indexers(self, ids, protocol):
        return []

    async def search(self, query, categories=None, indexer_ids=None, timeout=None):
        self.asked.append((query, list(categories)))
        return self.answers.get(query, [])


def _row(title, categories, protocol="torrent"):
    return ProwlarrSearchResult(guid=title, title=title, indexer_id=1, indexer_name="ix", protocol=protocol,
                                download_url="http://t/" + title, categories=categories)


@pytest.mark.parametrize("protocol", ["torrent", "usenet"])
def test_the_music_search_leaves_videos_out(protocol):
    rows = [_row("Dua Lipa - Houdini 1080p WEB-DL x264", [3000], protocol),
            _row("Dua Lipa - Houdini", [3020], protocol),
            _row("Dua Lipa - Radical Optimism", [3000], protocol)]
    client = _Prowlarr({"Dua Lipa Houdini": rows})
    got = asyncio.run(prowlarr_search_with_variants(client, "Dua Lipa Houdini", protocol))
    assert [r.title for r in got] == ["Dua Lipa - Radical Optimism"]
    # the parent category is still asked for, the video one never by itself
    assert 3000 in client.asked[0][1] and 3020 not in client.asked[0][1]


def test_an_answer_of_only_videos_still_gets_the_relaxed_query():
    client = _Prowlarr({
        "Dua Lipa Houdini (Extended)": [_row("Dua Lipa - Houdini Extended 1080p x264", [3000])],
        "Dua Lipa Houdini": [_row("Dua Lipa - Houdini [FLAC]", [3000])]})
    got = asyncio.run(prowlarr_search_with_variants(client, "Dua Lipa Houdini (Extended)", "torrent"))
    assert [r.title for r in got] == ["Dua Lipa - Houdini [FLAC]"]


# ── the file list ─────────────────────────────────────────────────────────────

class _Client:
    def __init__(self):
        self.added = []

    def is_configured(self):
        return True

    async def get_all(self):
        return []

    async def add_torrent_file(self, file_bytes, category=None, save_path=None):
        self.added.append(file_bytes)
        return None   # far enough: the grab ends as "client refused"


def _torrent(*names) -> bytes:
    return _bencode({"info": {"name": "Release", "piece length": 16384, "pieces": "x" * 20,
                              "files": [{"length": 9, "path": n.split("/")} for n in names]}})


@pytest.fixture()
def grab(monkeypatch):
    client = _Client()
    monkeypatch.setattr(torrent_mod, "get_active_torrent_adapter", lambda: client)
    monkeypatch.setattr(torrent_mod, "_music_torrent_overrides", lambda: (None, None))
    plugin = torrent_mod.TorrentDownloadPlugin.__new__(torrent_mod.TorrentDownloadPlugin)
    import threading
    plugin._lock = threading.Lock()
    plugin.shutdown_check = None

    def run(*names):
        async def fetch(url):
            return _torrent(*names), None
        monkeypatch.setattr(base, "_fetch_torrent_payload_async", fetch)
        plugin.active_downloads = {"d": {"state": "Initializing"}}
        plugin._download_thread("d", "http://t/x", "Release")
        return client.added, plugin.active_downloads["d"].get("error") or ""
    return run


def test_a_torrent_without_audio_is_refused_before_it_is_added(grab):
    added, error = grab("Song.mkv", "info.nfo")
    assert added == []
    assert error == "The torrent has no audio files"


@pytest.mark.parametrize("names", [
    ("01 - Song.flac", "video.mkv"), ("Album.rar",), ("Album.tar.bz2",),
])
def test_one_that_holds_music_or_may_hold_it_is_added(grab, names):
    added, _error = grab(*names)
    assert len(added) == 1
