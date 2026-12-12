"""#2502: each torrent client's inventory for the orphaned downloads cleanup.
Every folder the client itself uses (default, temp or incomplete, category or
label folders), each torrent's save folder and the top-level names it owns
there, and None when any part of it can't be read: the cleanup judges
nothing without a full answer."""

from __future__ import annotations

import json

from unittest.mock import MagicMock

from core.torrent_clients.aria2 import Aria2Adapter
from core.torrent_clients.deluge import DelugeAdapter
from core.torrent_clients.qbittorrent import QBittorrentAdapter
from core.torrent_clients.transmission import TransmissionAdapter


def _resp(body, ok=True):
    r = MagicMock()
    r.ok = ok
    r.json.return_value = body
    return r


def _qbit(answers):
    a = QBittorrentAdapter.__new__(QBittorrentAdapter)
    a._call = lambda method, path, **kw: answers.get(path)
    return a


QB = {
    "/api/v2/torrents/info": _resp([
        {"name": "Renamed In Client", "save_path": "/dl", "content_path": "/dl/Real.Folder.2020",
         "download_path": "/dl/incomplete"},
        {"name": "single.mkv", "save_path": "/dl/movies", "content_path": "/dl/movies/single.mkv"}]),
    "/api/v2/app/preferences": _resp({"save_path": "/dl", "temp_path": "/dl/temp"}),
    "/api/v2/torrents/categories": _resp({"movies": {"savePath": "movies"}, "tv": {"savePath": "/tv-dl"}}),
}


def test_qbittorrent_says_every_folder_and_the_real_content_name():
    inv = _qbit(QB).inventory()
    assert set(inv["paths"]) >= {"/dl", "/dl/temp", "/tv-dl"}
    assert any(p.replace("\\", "/") == "/dl/movies" for p in inv["paths"])
    first = inv["torrents"][0]
    assert "Real.Folder.2020" in first["names"] and first["paths"] == ["/dl/incomplete"]


def test_qbittorrent_answers_none_when_any_part_fails():
    for broken in QB:
        assert _qbit({**QB, broken: _resp(None, ok=False)}).inventory() is None


def test_transmission_reads_names_from_the_file_list():
    a = TransmissionAdapter.__new__(TransmissionAdapter)
    a._rpc = lambda method, args: {
        "torrent-get": {"torrents": [{"name": "Shown Name", "downloadDir": "/dl",
                                      "files": [{"name": "Folder.On.Disk/a.mkv"}]}]},
        "session-get": {"download-dir": "/dl", "incomplete-dir": "/dl/inc"}}[method]
    inv = a.inventory()
    assert inv["paths"] == ["/dl", "/dl/inc"] and "Folder.On.Disk" in inv["torrents"][0]["names"]
    a._rpc = lambda method, args: None
    assert a.inventory() is None


def test_deluge_reads_names_and_label_folders():
    a = DelugeAdapter.__new__(DelugeAdapter)

    def rpc(method, params):
        return {"core.get_torrents_status": {"h": {"name": "n", "save_path": "/dl",
                                                   "files": [{"path": "Disk.Name/x.mkv"}],
                                                   "move_completed_path": "/done"}},
                "core.get_config_values": {"download_location": "/dl", "move_completed_path": "/done",
                                           "torrentfiles_location": ""},
                "label.get_labels": ["movies"],
                "label.get_options": {"move_completed_path": "/dl/movies"}}.get(method)
    a._rpc_sync = rpc
    inv = a.inventory()
    assert set(inv["paths"]) == {"/dl", "/done", "/dl/movies"}
    assert "Disk.Name" in inv["torrents"][0]["names"] and inv["torrents"][0]["paths"] == ["/done"]
    a._rpc_sync = lambda method, params: None
    assert a.inventory() is None


def test_aria2_reads_names_relative_to_its_folder():
    a = Aria2Adapter.__new__(Aria2Adapter)
    item = {"dir": "/dl", "files": [{"path": "/dl/Pack.Name/e1.mkv"}], "bittorrent": {"info": {"name": "Pack.Name"}}}
    a._rpc = lambda method, *p: {"aria2.tellActive": [item], "aria2.tellWaiting": [],
                                 "aria2.tellStopped": [], "aria2.getGlobalOption": {"dir": "/dl"}}[method]
    inv = a.inventory()
    assert inv["paths"] == ["/dl"] and inv["torrents"][0]["names"] == ["Pack.Name"]
    a._rpc = lambda method, *p: None
    assert a.inventory() is None


# ── review 4 ─────────────────────────────────────────────────────────────────

def _qbit_calls(answers):
    a = QBittorrentAdapter.__new__(QBittorrentAdapter)
    a._call = lambda method, path, **kw: answers.get((path, (kw.get("params") or {}).get("hash")), answers.get(path))
    return a


def test_qbittorrent_no_subfolder_torrent_claims_each_file():
    answers = {
        **QB,
        "/api/v2/torrents/info": _resp([{"name": "Pack", "hash": "h1", "save_path": "/dl",
                                         "content_path": "/dl", "progress": 1}]),
        ("/api/v2/torrents/files", "h1"): _resp([{"name": "Pack.E01.mkv"}, {"name": "Pack.E02.mkv"}]),
    }
    t = _qbit_calls(answers).inventory()["torrents"][0]
    assert {"Pack.E01.mkv", "Pack.E02.mkv"} <= set(t["names"]) and t["complete"] is True
    answers[("/api/v2/torrents/files", "h1")] = _resp(None, ok=False)
    assert _qbit_calls(answers).inventory() is None


def test_wrong_shaped_answers_are_no_answer():
    assert _qbit({**QB, "/api/v2/torrents/info": _resp({"not": "a list"})}).inventory() is None
    t = TransmissionAdapter.__new__(TransmissionAdapter)
    t._rpc = lambda method, args: {"torrent-get": {}, "session-get": {"download-dir": "/dl"}}[method]
    assert t.inventory() is None
    a = Aria2Adapter.__new__(Aria2Adapter)
    full = [{"dir": "/dl", "files": []}] * 1000
    a._rpc = lambda method, *p: {"aria2.tellActive": [], "aria2.tellWaiting": [],
                                 "aria2.tellStopped": full, "aria2.getGlobalOption": {"dir": "/dl"}}[method]
    assert a.inventory() is None


def test_transmission_tracker_trouble_is_not_a_torrent_in_error():
    a = TransmissionAdapter.__new__(TransmissionAdapter)
    torrents = [{"name": "T%d" % e, "downloadDir": "/dl", "files": [], "percentDone": 1, "error": e}
                for e in (0, 1, 2, 3)]
    a._rpc = lambda method, args: {"torrent-get": {"torrents": torrents},
                                   "session-get": {"download-dir": "/dl"}}[method]
    assert [t["missing"] for t in a.inventory()["torrents"]] == [False, False, False, True]
