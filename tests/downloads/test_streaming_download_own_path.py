"""one song wanted for several albums is several downloads of one name. each
keeps its own file: the second wrote over the first while that waited for its
import, so an album could get another version's audio and the rest failed with
"Source file vanished before move"."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import core.deezer_download_client as deezer
from core.downloads import own_path
from core.downloads.own_path import own_download_path


@pytest.fixture(autouse=True)
def _nothing_held():
    own_path._held.clear()
    yield
    own_path._held.clear()


def test_a_second_download_of_the_same_name_gets_its_own_file(tmp_path):
    wanted = tmp_path / "Artist - Song.mp3"
    assert own_download_path(wanted, "a") == wanted
    # nothing written yet, and the name is taken all the same
    assert own_download_path(wanted, "b") == tmp_path / "Artist - Song (1).mp3"
    assert own_download_path(wanted, "c") == tmp_path / "Artist - Song (2).mp3"


def test_the_same_download_keeps_its_name(tmp_path):
    wanted = tmp_path / "Artist - Song.mp3"
    own_download_path(wanted, "a").write_bytes(b"first tier")
    assert own_download_path(wanted, "a") == wanted


def test_a_file_already_there_is_left_alone(tmp_path):
    wanted = tmp_path / "Artist - Song.mp3"
    wanted.write_bytes(b"waiting for its import")
    assert own_download_path(wanted, "a") == tmp_path / "Artist - Song (1).mp3"


def test_a_flac_and_the_m4a_it_is_made_from_do_not_meet(tmp_path):
    assert own_download_path(tmp_path / "Artist - Song.flac", "a").suffix == ".flac"
    assert own_download_path(tmp_path / "Artist - Song.m4a", "b").name == "Artist - Song (1).m4a"


def test_dots_in_a_title_stay(tmp_path):
    own_download_path(tmp_path / "A - Op. 9 No. 1.mp3", "a")
    assert own_download_path(tmp_path / "A - Op. 9 No. 1.mp3", "b").name == "A - Op. 9 No. 1 (1).mp3"


def test_a_name_is_free_again_later(tmp_path, monkeypatch):
    wanted = tmp_path / "Artist - Song.mp3"
    own_download_path(wanted, "a")
    real = own_path.time.monotonic()
    monkeypatch.setattr(own_path, "time",
                        SimpleNamespace(monotonic=lambda: real + own_path._HELD_SECONDS + 1))
    assert own_download_path(wanted, "b") == wanted


def test_downloads_starting_together_never_share(tmp_path):
    start, got = threading.Barrier(8), []

    def ask(n):
        start.wait()
        got.append(own_download_path(tmp_path / "Artist - Song.mp3", n))

    threads = [threading.Thread(target=ask, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(got) == len(set(got)) == 8


def test_deezer_keeps_both_versions_of_a_song(tmp_path, monkeypatch):
    audio = {"1": b"\x01" * 300_000, "2": b"\x02" * 300_000}
    monkeypatch.setattr(deezer, "_get_blowfish_key", lambda _id: b"k")
    monkeypatch.setattr(deezer, "_decrypt_chunk", lambda chunk, _key: chunk)
    monkeypatch.setattr(deezer, "quality_tier_for_source", lambda *_a, **_k: "mp3_128")

    class _Session:
        def get(self, url, **_kw):
            body = audio[url]
            return SimpleNamespace(
                headers={"content-length": str(len(body))}, raise_for_status=lambda: None,
                iter_content=lambda chunk_size: (body[i:i + chunk_size]
                                                 for i in range(0, len(body), chunk_size)))

    client = object.__new__(deezer.DeezerDownloadClient)
    client.shutdown_check = None
    client._engine = None
    client._quality = "mp3_128"
    client._config = SimpleNamespace(get=lambda _key, default=None: default)
    client._session = _Session()
    client.download_path = tmp_path
    client._get_track_data = lambda track_id: {"TRACK_TOKEN": track_id}
    client._get_media_url = lambda token, _quality: token

    first = client._download_sync("dl-a", "1", "Artist - Song")
    second = client._download_sync("dl-b", "2", "Artist - Song")
    assert first != second
    assert Path(first).read_bytes() == audio["1"]
    assert Path(second).read_bytes() == audio["2"]


@pytest.mark.parametrize("module", ["deezer_download_client", "qobuz_client",
                                    "hifi_client", "tidal_download_client"])
def test_every_client_that_names_by_track_asks_for_its_own(module):
    source = (Path(__file__).resolve().parents[2] / "core" / f"{module}.py").read_text()
    named = re.findall(r"out_path = .*self\.download_path / .*", source)
    assert named and all("own_download_path(" in line for line in named)
