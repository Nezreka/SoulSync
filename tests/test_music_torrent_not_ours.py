"""a music grab only ever cleans up a torrent it added itself.

two ways the clean-up used to destroy somebody's data:

- the client already held the torrent (the user added it). the add answers with
  the existing hash, music kept no note of that, and a stall, an error, a
  timeout or a cancel removed the user's torrent and its files. a finished one
  was put on the seeding sweep, which removes torrents too.
- the torrent is from a private tracker and stalled part way. removing it with
  its data is a hit and run there.
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from unittest.mock import patch

import pytest

from core.download_plugins import torrent as torrent_mod
from core.download_plugins.torrent import TorrentDownloadPlugin
from core.torrent_clients.base import AdoptedRef, TorrentStatus
from core.torrent_clients.qbittorrent import QBittorrentAdapter
from core.torrent_clients.transmission import TransmissionAdapter


def _bencode(value):
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, str):
        return _bencode(value.encode())
    if isinstance(value, list):
        return b"l" + b"".join(_bencode(v) for v in value) + b"e"
    return b"d" + b"".join(_bencode(k) + _bencode(value[k]) for k in sorted(value)) + b"e"


def _torrent(private=False):
    info = {"name": "Artist - Album", "piece length": 16384, "pieces": b"x" * 20,
            "files": [{"length": 5, "path": ["01 Song.flac"]}]}
    if private:
        info["private"] = 1
    return (_bencode({"announce": "https://tracker.invalid/a", "info": info}),
            hashlib.sha1(_bencode(info)).hexdigest())


class _Client:
    """a torrent client holding ``held`` (hash -> status fields). an add makes a
    new torrent the way the real clients do, or hands back the one it has."""

    def __init__(self, held=None, *, status=None):
        self.held = dict(held or {})
        self.status = dict(status or {})
        self.removed, self.paused, self.added = [], [], []

    def is_configured(self):
        return True

    def _status(self, ref):
        fields = {"name": "Artist - Album", "state": "stalled", "progress": 0.9, "size": 100,
                  "downloaded": 90, "download_speed": 0, "upload_speed": 0, "save_path": "/dl"}
        return TorrentStatus(id=str(ref), **{**fields, **self.held.get(str(ref), {})})

    async def get_all(self):
        return [self._status(ref) for ref in self.held]

    async def get_status(self, ref):
        return self._status(ref) if str(ref) in self.held else None

    async def add_torrent_file(self, payload, category=None, save_path=None):
        self.added.append("file")
        self.held.setdefault(self.new_hash, self.status)
        return self.new_hash

    async def add_torrent(self, magnet, category=None, save_path=None):
        self.added.append(magnet)
        self.held.setdefault(self.new_hash, self.status)
        return self.new_hash

    async def remove(self, ref, delete_files=False):
        self.removed.append((str(ref), delete_files))
        self.held.pop(str(ref), None)
        return True

    async def pause(self, ref):
        self.paused.append(str(ref))
        return True


@pytest.fixture
def plugin():
    with patch("core.download_plugins.torrent.IndexerClient"):
        yield TorrentDownloadPlugin()


@pytest.fixture
def grab(plugin, monkeypatch):
    """run one per-song grab of ``payload`` against ``client`` to its end."""
    seeds = []
    monkeypatch.setattr(torrent_mod, "_POLL_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(torrent_mod, "get_stall_timeout", lambda: 0.000001)
    monkeypatch.setattr(plugin, "_record_seed_grab", lambda ref, title: seeds.append(str(ref)))

    def run(client, payload, *, action="abandon", url="https://indexer.invalid/t.torrent",
            timeout=30):
        monkeypatch.setattr(torrent_mod, "_POLL_TIMEOUT_SECONDS", timeout)
        monkeypatch.setattr(torrent_mod, "get_stall_action", lambda: action)
        monkeypatch.setattr(torrent_mod, "get_active_torrent_adapter", lambda: client)

        async def fetch(_url):
            return payload, None

        monkeypatch.setattr("core.torrent_clients.base._fetch_torrent_payload_async", fetch)
        plugin.active_downloads["dl"] = row = {
            "id": "dl", "filename": "x||Album", "username": "torrent", "state": "Initializing",
            "progress": 0.0, "size": 0, "transferred": 0, "speed": 0, "file_path": None,
            "audio_files": [], "torrent_hash": None, "error": None}
        plugin._download_thread("dl", url, "Artist - Album")
        return row

    run.seeds = seeds
    return run


# ── a torrent the user already had ───────────────────────────────────────────

@pytest.mark.parametrize("held", [
    {"state": "stalled"},                               # slow: the stall timer
    {"state": "error", "error": "files missing"},       # missingFiles in qbittorrent
])
@pytest.mark.parametrize("action", ["abandon", "pause"])
def test_a_torrent_the_user_had_survives_a_failed_grab(grab, held, action):
    payload, info_hash = _torrent()
    client = _Client({info_hash: held})

    row = grab(client, payload, action=action)

    assert row["state"] == "Completed, Errored"
    assert client.removed == [] and client.paused == []
    assert client.added == []                           # tracked, never added again


def test_a_torrent_the_user_had_survives_a_timeout(grab):
    payload, info_hash = _torrent()
    client = _Client({info_hash: {"state": "paused"}})  # paused never counts as a stall

    row = grab(client, payload, timeout=0)

    assert row["error"] == "Torrent download timed out"
    assert client.removed == []


def test_cancelling_leaves_the_users_torrent_alone(plugin, monkeypatch):
    _payload, info_hash = _torrent()
    client = _Client({info_hash: {}})
    monkeypatch.setattr(torrent_mod, "get_active_torrent_adapter", lambda: client)
    plugin.active_downloads["dl"] = {"id": "dl", "state": "InProgress, Downloading",
                                     "torrent_hash": AdoptedRef(info_hash)}
    assert asyncio.run(plugin.cancel_download("dl", remove=True)) is True
    assert client.removed == []
    assert "dl" not in plugin.active_downloads


def test_a_cancel_during_the_add_leaves_the_users_torrent_alone(plugin, grab, monkeypatch):
    payload, info_hash = _torrent()
    client = _Client({info_hash: {}})
    listing = client.get_all

    async def cancelled_meanwhile():
        plugin.active_downloads["dl"].update(cancel_requested=True, cancel_remove_files=True)
        return await listing()

    client.get_all = cancelled_meanwhile
    grab(client, payload)
    assert client.removed == []


def test_a_finished_torrent_the_user_had_is_never_swept(grab, tmp_path):
    song = tmp_path / "Artist - Album" / "01 Song.flac"
    song.parent.mkdir()
    song.write_bytes(b"audio")
    payload, info_hash = _torrent()
    client = _Client({info_hash: {"state": "seeding", "progress": 1.0, "save_path": str(tmp_path)}})

    row = grab(client, payload)

    assert row["state"] == "Completed, Succeeded"       # its files are still used
    assert [Path(p).name for p in row["audio_files"]] == ["01 Song.flac"]
    assert grab.seeds == []


def test_the_client_mode_seed_limit_is_not_put_on_the_users_torrent(plugin, monkeypatch):
    pushed = []
    monkeypatch.setattr("core.settings.config_manager.get",
                        lambda key, default=None: {"torrent_client.seed_mode": "client",
                                                   "torrent_client.seed_ratio_goal": 1}.get(key, default))
    monkeypatch.setattr("core.torrent_clients.share_limits.push_seed_goal",
                        lambda *a: pushed.append(a) or True)
    monkeypatch.setattr(torrent_mod, "get_active_torrent_adapter", lambda: object())
    plugin._apply_seed_policy(AdoptedRef("a" * 40), "Album")
    assert pushed == []
    plugin._apply_seed_policy("b" * 40, "Album")
    assert len(pushed) == 1


# ── one soulsync added itself: unchanged ─────────────────────────────────────

def test_our_own_public_torrent_is_still_cleaned_up(grab):
    payload, info_hash = _torrent()
    client = _Client()
    client.new_hash = info_hash
    row = grab(client, payload)
    assert client.removed == [(info_hash, True)]
    assert "removed" in row["error"]


def test_our_own_torrent_is_still_paused_when_asked(grab):
    payload, info_hash = _torrent()
    client = _Client()
    client.new_hash = info_hash
    grab(client, payload, action="pause")
    assert client.paused == [info_hash] and client.removed == []


def test_our_own_finished_torrent_is_still_swept(grab, tmp_path):
    (tmp_path / "Artist - Album").mkdir()
    (tmp_path / "Artist - Album" / "01 Song.flac").write_bytes(b"audio")
    payload, info_hash = _torrent()
    client = _Client(status={"state": "seeding", "progress": 1.0, "save_path": str(tmp_path)})
    client.new_hash = info_hash
    grab(client, payload)
    assert grab.seeds == [info_hash]


# ── a private torrent that stalls or errors ──────────────────────────────────

@pytest.mark.parametrize("status", [{}, {"state": "error", "error": "tracker down"}])
def test_a_private_torrent_with_data_stays_in_the_client(grab, status):
    payload, info_hash = _torrent(private=True)
    client = _Client(status=status)
    client.new_hash = info_hash

    row = grab(client, payload)

    assert client.removed == [] and client.paused == []
    assert row["state"] == "Completed, Errored"         # the worker still frees up


def test_a_private_torrent_with_data_survives_the_timeout(grab):
    payload, info_hash = _torrent(private=True)
    client = _Client(status={"state": "queued"})
    client.new_hash = info_hash
    grab(client, payload, timeout=0)
    assert client.removed == []


def test_a_private_torrent_that_never_got_a_byte_is_still_removed(grab):
    payload, info_hash = _torrent(private=True)
    client = _Client(status={"downloaded": 0, "progress": 0.0})
    client.new_hash = info_hash
    grab(client, payload)
    assert client.removed == [(info_hash, True)]


def test_pause_still_pauses_a_private_torrent(grab):
    """nothing is deleted then, and it's what the user picked"""
    payload, info_hash = _torrent(private=True)
    client = _Client()
    client.new_hash = info_hash
    grab(client, payload, action="pause")
    assert client.paused == [info_hash] and client.removed == []


def test_the_clients_own_private_flag_counts_when_the_torrent_file_was_never_read(grab):
    """a magnet, or a link only the client could fetch"""
    client = _Client(status={"private": True})
    client.new_hash = "c" * 40
    grab(client, None, url="magnet:?xt=urn:btih:" + "c" * 40)
    assert client.removed == []


# ── the album flow ───────────────────────────────────────────────────────────

def _album_grab(plugin, monkeypatch, client, payload, tmp_path):
    from core.prowlarr_client import ProwlarrSearchResult
    release = ProwlarrSearchResult(
        guid="g", title="Artist - Album [FLAC]", indexer_id=1, indexer_name="idx", size=300_000_000,
        download_url="https://indexer.invalid/t.torrent", protocol="torrent", seeders=9)

    async def search(*_a, **_k):
        return [release]

    async def fetch(_url):
        return payload, None

    monkeypatch.setattr(torrent_mod, "prowlarr_search_with_variants", search)
    monkeypatch.setattr(torrent_mod, "pick_best_album_release", lambda found, *a, **k: found[0])
    monkeypatch.setattr("core.torrent_clients.base._fetch_torrent_payload_async", fetch)
    monkeypatch.setattr(torrent_mod, "get_active_torrent_adapter", lambda: client)
    monkeypatch.setattr(torrent_mod, "get_stall_timeout", lambda: 0.000001)
    monkeypatch.setattr(torrent_mod, "get_stall_action", lambda: "abandon")
    monkeypatch.setattr("core.download_plugins.album_bundle.get_poll_interval", lambda: 0.001)
    return plugin.download_album_to_staging("Album", "Artist", str(tmp_path / "staging"))


@pytest.mark.parametrize("state", ["stalled", "error"])
def test_the_album_flow_leaves_the_users_torrent_alone(plugin, monkeypatch, tmp_path, state):
    payload, info_hash = _torrent()
    client = _Client({info_hash: {"state": state}})
    result = _album_grab(plugin, monkeypatch, client, payload, tmp_path)
    assert result["success"] is False and result["fallback"] is True
    assert client.removed == []


@pytest.mark.parametrize("state", ["stalled", "error"])
@pytest.mark.parametrize("private", [True, False])
def test_the_album_flow_keeps_a_private_torrent_and_drops_a_public_one(
        plugin, monkeypatch, tmp_path, private, state):
    payload, info_hash = _torrent(private=private)
    client = _Client(status={"state": state})
    client.new_hash = info_hash
    _album_grab(plugin, monkeypatch, client, payload, tmp_path)
    assert client.removed == ([] if private else [(info_hash, True)])


# ── the client says "already have it" when we couldn't ask by hash ───────────

def test_transmission_marks_a_duplicate_as_not_ours():
    adapter = TransmissionAdapter.__new__(TransmissionAdapter)
    adapter._rpc = lambda method, args: {"torrent-duplicate": {"hashString": "a" * 40}}
    ref = adapter._add_torrent_finish({})
    assert ref == "a" * 40 and isinstance(ref, AdoptedRef)
    adapter._rpc = lambda method, args: {"torrent-added": {"hashString": "b" * 40}}
    ref = adapter._add_torrent_finish({})
    assert ref == "b" * 40 and not isinstance(ref, AdoptedRef)


def test_qbittorrent_marks_a_duplicate_as_not_ours():
    class _Resp:
        ok, status_code = True, 200

        def __init__(self, text="Ok.", payload=None):
            self.text, self._payload = text, payload

        def json(self):
            return self._payload

    payload, info_hash = _torrent()

    def adapter(held, answer):
        made = QBittorrentAdapter()
        made._call = lambda method, path, **kw: (
            _Resp(payload=[{"hash": h} for h in held]) if path.endswith("/info") else _Resp(answer))
        return made

    magnet = "magnet:?xt=urn:btih:" + info_hash
    for answer in ("Fails.", "Ok."):
        assert isinstance(adapter([info_hash], answer)._add_torrent_sync(magnet, "s", None), AdoptedRef)
    assert isinstance(adapter([info_hash], "Fails.")._add_torrent_file_sync(payload, "s", None), AdoptedRef)
    fresh = adapter(["0" * 40], "Ok.")._add_torrent_sync(magnet, "s", None)
    assert fresh == info_hash and not isinstance(fresh, AdoptedRef)


def test_the_clients_report_a_private_torrent():
    from core.torrent_clients.deluge import DelugeAdapter

    qbit = QBittorrentAdapter.__new__(QBittorrentAdapter)
    assert qbit._parse_status({"hash": "a", "private": True}).private is True
    assert qbit._parse_status({"hash": "a"}).private is None       # before 5.0
    trans = TransmissionAdapter.__new__(TransmissionAdapter)
    assert trans._parse_status({"hashString": "a", "isPrivate": True}).private is True
    assert "isPrivate" in TransmissionAdapter._STATUS_FIELDS
    deluge = DelugeAdapter.__new__(DelugeAdapter)
    assert deluge._parse_status({"hash": "a", "private": True}).private is True
    assert "private" in DelugeAdapter._STATUS_FIELDS
