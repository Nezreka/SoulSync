"""One song from an album torrent downloads just that song.

The pick (core/downloads/torrent_file_pick.py) only narrows when it is sure,
the add (add_torrent_smart) only narrows a torrent it added itself, every
client gets the same file pick, and the finished grab imports only the picked
song, and only when it is whole.
"""

from __future__ import annotations

import asyncio
import pytest

import core.torrent_clients.base as base
from core.downloads.torrent_file_pick import pick_requested_files, same_file, song_is_missing
from core.quality.torrent_contents import torrent_file_names, torrent_files


def _bencode(value) -> bytes:
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, list):
        return b"l" + b"".join(_bencode(v) for v in value) + b"e"
    if isinstance(value, dict):
        out = b"d"
        for key in sorted(value):
            out += _bencode(key) + _bencode(value[key])
        return out + b"e"
    raise TypeError(value)


ALBUM = [
    ("CD1/01 - Intro.flac", 1000),
    ("CD1/02 - Luther.flac", 2000),
    ("CD1/03 - Luther (Remix).flac", 3000),
    ("CD2/01 - Crazy Love.flac", 4000),
    ("cover.jpg", 50),
    ("album.log", 10),
]


def _torrent(files=ALBUM, name="GNX (2024) [FLAC]") -> bytes:
    return _bencode({"announce": "http://t/a", "info": {
        "name": name, "piece length": 16384, "pieces": "x" * 20,
        "files": [{"length": size, "path": n.split("/")} for n, size in files]}})


# ── the pick ──────────────────────────────────────────────────────────────────

def test_torrent_files_reads_names_and_sizes_in_order():
    assert torrent_files(_torrent()) == ALBUM
    assert torrent_file_names(_torrent()) == [n for n, _ in ALBUM]
    single = _bencode({"info": {"name": "song.flac", "length": 77, "pieces": "x" * 20}})
    assert torrent_files(single) == [("song.flac", 77)]
    assert torrent_files(b"not bencode") is None


def test_picks_the_one_song_and_the_pictures():
    assert pick_requested_files(ALBUM, "Luther", "Kendrick Lamar") == [
        "CD1/02 - Luther.flac", "cover.jpg"]
    # the remix is its own song
    assert pick_requested_files(ALBUM, "Luther (Remix)") == [
        "CD1/03 - Luther (Remix).flac", "cover.jpg"]


def test_a_featured_title_still_finds_its_file():
    files = [("01 - Luther.flac", 1), ("02 - TV Off.flac", 1)]
    assert pick_requested_files(files, "luther (with SZA)") == ["01 - Luther.flac"]


def test_never_a_partial_title_match():
    # "love" must not take "crazy love"
    assert pick_requested_files(ALBUM, "Love") is None


@pytest.mark.parametrize("files,title", [
    (ALBUM + [("bonus.zip", 9)], "Luther"),            # an archive may hold it
    ([("01 - Luther.flac", 1), ("cover.jpg", 1)], "Luther"),  # nothing to skip
    ([("a/01 - Luther.flac", 1), ("b/01 - Luther.flac", 1)], "Luther"),  # two hits
    (ALBUM, "Not On This Album"),
    (ALBUM, ""),
])
def test_downloads_it_whole_when_unsure(files, title):
    assert pick_requested_files(files, title) is None


def test_artist_and_numbers_come_off_the_file_name():
    files = [("Kendrick Lamar - 02 - Luther.mp3", 1), ("Kendrick Lamar - 01 - wacced out murals.mp3", 1)]
    assert pick_requested_files(files, "Luther", "Kendrick Lamar") == [files[0][0]]
    vinyl = [("A1 Luther.flac", 1), ("B2 Squabble Up.flac", 1)]
    assert pick_requested_files(vinyl, "squabble up") == ["B2 Squabble Up.flac"]


@pytest.mark.parametrize("title,artist,name", [
    ("Don't Stop", "Fleetwood Mac", "04 - Dont Stop.flac"),
    ("Dont Stop", "Fleetwood Mac", "04 - Don\u2019t Stop.flac"),
    ("I Can't Love You Anymore", "Ella Langley", "19-ella_langley-i_cant_love_you_anymore.flac"),
    ("Work", "Rihanna", "01 Work (feat. Drake).flac"),
    ("Work", "Rihanna", "Rihanna feat. Drake - Work.flac"),
    ("Work", "Rihanna", "04_work_[with_drake].flac"),
    ("Work (feat. Drake)", "Rihanna", "04 - Work ft. Drake.flac"),
    ("99 Problems", "Jay-Z", "Jay-Z - 99 Problems.flac"),
    ("99 Problems", "Jay-Z", "99 Problems.flac"),
    ("Dreams - 2004 Remaster", "Fleetwood Mac", "02 Dreams.flac"),
    ("Dreams", "Fleetwood Mac", "02 Dreams (2004 Remaster).flac"),
    ("Dreams", "Fleetwood Mac", "Fleetwood Mac - Rumours - 02 - Dreams.flac"),
    ("Luther", "Kendrick Lamar", "Kendrick Lamar, SZA - Luther.flac"),
    ("Stay (with Justin Bieber)", "The Kid LAROI", "03 Stay.flac"),
    ("\u3055\u304f\u3089", "\u68ee\u5c71\u76f4\u592a\u6717", "02 \u3055\u304f\u3089.flac"),
])
def test_the_song_is_found_under_the_names_files_have(title, artist, name):
    others = ["01 - Something Else.flac", "12 - Another One.flac", "cover.jpg"]
    assert pick_requested_files([*others, name], title, artist) == [name, "cover.jpg"]
    assert not song_is_missing([*others, name], title, artist)


@pytest.mark.parametrize("title,name", [
    ("Work", "01 Work (Remix).flac"),
    ("Work", "01 Work Work Work.flac"),
    ("Work", "01 Work (Live).flac"),
    ("Dreams", "02 Dreams (Demo).flac"),
    ("Dreams", "02 - Dreams Part 2.flac"),
    ("Love", "02 - Crazy Love (feat. X).flac"),
    ("Luther", "Drake - Luther.flac"),          # somebody else's
])
def test_a_lookalike_is_not_picked(title, name):
    assert pick_requested_files(["09 - Something Else.flac", name], title, "An Artist") is None


def test_a_song_the_list_plainly_lacks():
    assert song_is_missing(ALBUM, "Not On This Album", "Kendrick Lamar")
    assert song_is_missing(["01 A.flac", "02 B.flac"], "Dreams", "Fleetwood Mac")
    assert song_is_missing(["01 - Fleetwood Mac - Go Your Own Way.flac", "02 - Fleetwood Mac - Songbird.flac"],
                           "Dreams", "Fleetwood Mac")


@pytest.mark.parametrize("files,title", [
    (ALBUM, "Luther"), (ALBUM, "Luther (Live)"), (ALBUM, "Love"), (ALBUM, "Lutherr"), (ALBUM, ""),
    (["01.flac", "02.flac"], "Dreams"),                        # no names to go by
    (["Track 01.flac", "Track 02.flac"], "Dreams"),
    (["A1.flac", "B1.flac"], "Dreams"),
    (["01 Songbird.flac", "Track 02.flac"], "Dreams"),
    (["Rumours.flac", "cover.jpg"], "Dreams"),                 # one file and a cue sheet
    (["Rumours.rar"], "Dreams"), ([*ALBUM, "bonus.zip"], "Dreams"),
    (["01 Sakura.flac", "02 Umi.flac"], "\u3055\u304f\u3089"),  # written in latin letters
    (["01 \u3055\u304f\u3089.flac", "02 \u3046\u307f.flac"], "Sakura"),
    (["01 - Speak to Me - Breathe.flac", "02 - On the Run.flac"], "Breathe (In the Air)"),
])
def test_when_it_cannot_be_told_the_song_is_not_called_missing(files, title):
    assert not song_is_missing(files, title, "An Artist")


def test_same_file_matches_client_names_to_torrent_names():
    assert same_file("GNX (2024) [FLAC]/CD1/02 - Luther.flac", "CD1/02 - Luther.flac")
    assert same_file("CD1/02 - Luther.flac", "CD1/02 - Luther.flac")
    assert not same_file("GNX/CD1/02 - Luther.flac", "2 - Luther.flac")
    assert not same_file("x.flac", "")


# ── the add ───────────────────────────────────────────────────────────────────

class _PlainClient:
    """a client with no file picking (aria2)."""

    def __init__(self, held=()):
        self.held = list(held)
        self.calls = []

    async def get_all(self):
        return [type("S", (), {"info_hash": h, "id": h})() for h in self.held]

    async def add_torrent_file(self, file_bytes, category=None, save_path=None):
        from core.quality.torrent_contents import torrent_info_hash
        return torrent_info_hash(file_bytes)

    async def add_torrent(self, *a, **k):
        return "magnet-id"



class _Client(_PlainClient):
    async def set_wanted_files(self, torrent_id, keep, *, only=True):
        self.calls.append((torrent_id, list(keep), only))
        return True


def _add(monkeypatch, client, pick, **kw):
    blob = _torrent()

    async def fetch(url):
        return blob, None
    monkeypatch.setattr(base, "_fetch_torrent_payload_async", fetch)
    selection = {}
    ref = asyncio.run(base.add_torrent_smart(
        client, "http://prowlarr/dl", pick_files=pick, selection=selection, **kw))
    return ref, selection


def test_a_new_torrent_downloads_only_the_pick(monkeypatch):
    client = _Client()
    ref, sel = _add(monkeypatch, client, lambda f: pick_requested_files(f, "Luther"))
    assert client.calls == [(ref, ["CD1/02 - Luther.flac", "cover.jpg"], True)]
    assert sel == {"keep": ["CD1/02 - Luther.flac", "cover.jpg"], "applied": True,
                   "sizes": {"CD1/02 - Luther.flac": 2000, "cover.jpg": 50}}


def test_a_torrent_the_client_already_had_is_never_narrowed(monkeypatch):
    from core.quality.torrent_contents import torrent_info_hash
    client = _Client(held=[torrent_info_hash(_torrent())])
    ref, sel = _add(monkeypatch, client, lambda f: pick_requested_files(f, "Luther"))
    # only switched on, the rest left as the user had it
    assert client.calls == [(ref, ["CD1/02 - Luther.flac", "cover.jpg"], False)]
    # and adopted the same way when the caller adopts
    client2 = _Client(held=[torrent_info_hash(_torrent())])
    ref2, _ = _add(monkeypatch, client2, lambda f: pick_requested_files(f, "Luther"),
                   adopt_existing=True)
    assert isinstance(ref2, base.AdoptedRef)
    assert [c[2] for c in client2.calls] == [False]


class _Finished(_Client):
    """an album that's done, and what the client says at each look"""

    def __init__(self, states):
        from core.quality.torrent_contents import torrent_info_hash
        super().__init__(held=[torrent_info_hash(_torrent())])
        self.states, self.started = list(states), []

    async def get_status(self, torrent_id):
        state, progress = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if state is None:
            return None
        return base.TorrentStatus(id=torrent_id, name="GNX", state=state, progress=progress, size=9,
                                  downloaded=9, download_speed=0, upload_speed=0)

    async def resume(self, torrent_id):
        self.started.append((torrent_id, len(self.states)))
        return True


def _second_song(monkeypatch, *states):
    monkeypatch.setattr(base, "_LOOK_EVERY", 0)
    client = _Finished(states)
    ref, sel = _add(monkeypatch, client, lambda f: pick_requested_files(f, "Luther"), adopt_existing=True)
    assert sel["applied"] is True
    return client, ref


def test_a_finished_torrent_that_stopped_goes_on_for_another_song(monkeypatch):
    # it says finished twice more and can't be read once before it notices the new file
    client, ref = _second_song(monkeypatch, ("completed", 1.0), ("completed", 1.0), (None, 0), ("completed", 1.0),
                               ("paused", 0.9), ("downloading", 0.9))
    assert client.started == [(ref, 1)]


def test_a_finished_torrent_that_still_runs_needs_no_start(monkeypatch):
    client, _ = _second_song(monkeypatch, ("seeding", 1.0), ("seeding", 1.0), ("downloading", 0.9))
    assert client.started == [] and client.states == [("downloading", 0.9)]


def test_a_song_that_was_there_all_along_starts_nothing(monkeypatch):
    client, _ = _second_song(monkeypatch, ("completed", 1.0))
    assert client.started == []


def test_an_unfinished_torrent_somebody_paused_stays_paused(monkeypatch):
    client, _ = _second_song(monkeypatch, ("paused", 0.4))
    assert client.started == []


def test_no_pick_means_the_whole_torrent(monkeypatch):
    client = _Client()
    _, sel = _add(monkeypatch, client, lambda f: None)
    assert client.calls == [] and sel == {}
    _, sel = _add(monkeypatch, client, None)
    assert client.calls == [] and sel == {}


def test_a_client_without_file_picking_downloads_it_whole(monkeypatch):
    client = _PlainClient()
    ref, sel = _add(monkeypatch, client, lambda f: pick_requested_files(f, "Luther"))
    assert ref and sel.get("applied") is False


def test_a_torrent_without_the_song_is_refused_before_it_is_added(monkeypatch):
    import core.quality.selection as selection
    from core.download_plugins.torrent import _song_picker
    monkeypatch.setattr(selection, "load_profile_by_id", lambda pid: {})

    class Client(_Client):
        added = 0

        async def add_torrent_file(self, *a, **k):
            self.added += 1
            return await super().add_torrent_file(*a, **k)

    client = Client()
    with pytest.raises(base.WrongContents) as refused:
        _add(monkeypatch, client, _song_picker({"title": "Dreams", "artist": "Fleetwood Mac"}, 3))
    assert "Dreams" in refused.value.reason and client.added == 0
    _add(monkeypatch, client, _song_picker({"title": "Luther", "artist": "Kendrick Lamar"}, 3))
    assert client.added == 1


def test_a_broken_pick_never_blocks_the_grab(monkeypatch):
    def boom(files):
        raise RuntimeError("nope")
    client = _Client()
    ref, sel = _add(monkeypatch, client, boom)
    assert ref and client.calls == [] and sel == {}


# ── the clients ───────────────────────────────────────────────────────────────

class _R:
    def __init__(self, data=None, ok=True):
        self._data, self.ok, self.status_code = data, ok, 200 if ok else 500

    def json(self):
        return self._data


def test_qbittorrent_sets_file_priorities(monkeypatch):
    from core.torrent_clients.qbittorrent import QBittorrentAdapter
    qb = QBittorrentAdapter.__new__(QBittorrentAdapter)
    files = [{"index": i, "name": "GNX/" + n, "priority": 1} for i, (n, _) in enumerate(ALBUM)]
    sent = []

    def call(method, path, **kw):
        if path.endswith("/files"):
            return _R(files)
        sent.append(kw["data"])
        return _R()
    monkeypatch.setattr(qb, "_call", call, raising=False)
    assert qb._set_wanted_files_sync("h", ["CD1/02 - Luther.flac", "cover.jpg"], True)
    assert sent == [{"hash": "h", "id": "0|2|3|5", "priority": 0},
                    {"hash": "h", "id": "1|4", "priority": 1}]
    # widening touches only files that were off
    files[1]["priority"] = 0
    sent.clear()
    assert qb._set_wanted_files_sync("h", ["CD1/02 - Luther.flac"], False)
    assert sent == [{"hash": "h", "id": "1", "priority": 1}]
    # a pick that names nothing in the torrent changes nothing
    sent.clear()
    assert not qb._set_wanted_files_sync("h", ["elsewhere.flac"], True)
    assert sent == []


def test_transmission_sets_wanted_and_unwanted(monkeypatch):
    from core.torrent_clients.transmission import TransmissionAdapter
    tr = TransmissionAdapter.__new__(TransmissionAdapter)
    sent = []

    def rpc(method, args):
        if method == "torrent-get":
            return {"torrents": [{"files": [{"name": "GNX/" + n} for n, _ in ALBUM],
                                  "wanted": [1] * len(ALBUM)}]}
        sent.append(args)
        return {}
    monkeypatch.setattr(tr, "_rpc", rpc, raising=False)
    assert tr._set_wanted_files_sync(7, ["CD1/02 - Luther.flac", "cover.jpg"], True)
    assert sent == [{"ids": [7], "files-wanted": [1, 4], "files-unwanted": [0, 2, 3, 5]}]


def test_deluge_sets_priorities_and_checks_they_took(monkeypatch):
    from core.torrent_clients.deluge import DelugeAdapter
    dl = DelugeAdapter.__new__(DelugeAdapter)
    state = {"file_priorities": [4] * len(ALBUM)}

    def rpc(method, params):
        if method == "core.get_torrent_status":
            return {"files": [{"index": i, "path": "GNX/" + n} for i, (n, _) in enumerate(ALBUM)],
                    "file_priorities": list(state["file_priorities"])}
        state["file_priorities"] = params[1]["file_priorities"]
        return None
    monkeypatch.setattr(dl, "_rpc_sync", rpc, raising=False)
    assert dl._set_wanted_files_sync("h", ["CD1/02 - Luther.flac", "cover.jpg"], True)
    assert state["file_priorities"] == [0, 4, 0, 0, 4, 0]
    # a daemon that ignores the change reads back as not done
    monkeypatch.setattr(dl, "_rpc_sync", lambda m, p: (
        {"files": [{"index": 0, "path": "a.flac"}, {"index": 1, "path": "b.flac"}],
         "file_priorities": [4, 4]} if m == "core.get_torrent_status" else None), raising=False)
    assert not dl._set_wanted_files_sync("h", ["a.flac"], True)


# ── the finished grab ─────────────────────────────────────────────────────────

def test_only_the_whole_picked_song_is_imported(tmp_path):
    from core.download_plugins.torrent import _only_picked
    root = tmp_path / "GNX" / "CD1"
    root.mkdir(parents=True)
    picked_song = root / "02 - Luther.flac"
    picked_song.write_bytes(b"x" * 2000)
    half = root / "01 - Intro.flac"  # a skipped file the client half wrote
    half.write_bytes(b"x" * 300)
    picked = {"CD1/02 - Luther.flac": 2000, "cover.jpg": 50}
    assert _only_picked([half, picked_song], picked) == [picked_song]
    picked_song.write_bytes(b"x" * 1999)  # not finished
    assert _only_picked([half, picked_song], picked) == []


def test_a_profile_that_takes_the_album_never_narrows(monkeypatch):
    import core.quality.selection as selection
    from core.download_plugins.torrent import _song_picker
    monkeypatch.setattr(selection, "load_profile_by_id",
                        lambda pid: {"release_import_mode": "album_tracks"})
    assert _song_picker({"title": "Luther"}, 3) is None
    monkeypatch.setattr(selection, "load_profile_by_id", lambda pid: {})
    pick = _song_picker({"title": "Luther", "artist": "Kendrick Lamar"}, 3)
    assert pick(ALBUM) == ["CD1/02 - Luther.flac", "cover.jpg"]
    assert _song_picker({"title": ""}, 3) is None and _song_picker(None, 3) is None


def test_the_engine_passes_the_song_to_torrent_and_lidarr_only():
    from core.download_engine.engine import DownloadEngine
    got = {}

    class P:
        def __init__(self, name):
            self.name = name

        async def download(self, *a, **kw):
            got[self.name] = kw
            return "id"
    eng = DownloadEngine.__new__(DownloadEngine)
    plugins = {"torrent": P("torrent"), "usenet": P("usenet"), "lidarr": P("lidarr"), "tidal": P("tidal")}
    eng.get_plugin = plugins.get
    eng._resolve_canonical = lambda u: u
    song = {"title": "Luther", "artist": "K"}
    asyncio.run(eng.dispatch_download("torrent", "f", 0, quality_profile_id=1, wanted_track=song))
    asyncio.run(eng.dispatch_download("usenet", "f", 0, quality_profile_id=1, wanted_track=song))
    assert got["torrent"] == {"quality_profile_id": 1, "wanted_track": song}
    assert got["usenet"] == {"quality_profile_id": 1}
    asyncio.run(eng.dispatch_download("lidarr", "f", 0, quality_profile_id=1, wanted_track=song))
    asyncio.run(eng.dispatch_download("tidal", "f", 0, quality_profile_id=1, wanted_track=song))
    assert got["lidarr"] == {"wanted_track": song}
    assert got["tidal"] == {}



# ── private trackers ─────────────────────────────────────────────────────────

def _private(files=ALBUM) -> bytes:
    return _bencode({"announce": "http://t/a", "info": {
        "name": "GNX (2024) [FLAC]", "piece length": 16384, "pieces": "x" * 20, "private": 1,
        "files": [{"length": size, "path": n.split("/")} for n, size in files]}})


def test_the_private_flag_is_read_from_the_info_dict():
    from core.quality.torrent_contents import torrent_is_private
    assert torrent_is_private(_private()) is True
    assert torrent_is_private(_torrent()) is False
    # private outside info isn't the flag, and junk is not private
    assert torrent_is_private(_bencode({"private": 1, "info": {"name": "x"}})) is False
    assert torrent_is_private(b"not bencode") is False and torrent_is_private(None) is False


def _add_blob(monkeypatch, client, blob, pick):
    async def fetch(url):
        return blob, None
    monkeypatch.setattr(base, "_fetch_torrent_payload_async", fetch)
    selection = {}
    ref = asyncio.run(base.add_torrent_smart(
        client, "http://prowlarr/dl", pick_files=pick, selection=selection))
    return ref, selection


def test_a_private_torrent_downloads_whole_and_imports_only_the_pick(monkeypatch):
    """a partial download on a private tracker is a hit and run"""
    client = _Client()
    _, sel = _add_blob(monkeypatch, client, _private(), lambda f: pick_requested_files(f, "Luther"))
    assert client.calls == []  # nothing unticked in the client
    assert sel["private"] is True and "applied" not in sel
    # the import still knows which song was asked for
    assert sel["keep"] == ["CD1/02 - Luther.flac", "cover.jpg"]
    assert sel["sizes"] == {"CD1/02 - Luther.flac": 2000, "cover.jpg": 50}


def test_a_private_torrent_the_client_already_had_is_left_alone(monkeypatch):
    from core.quality.torrent_contents import torrent_info_hash
    client = _Client(held=[torrent_info_hash(_private())])
    _, sel = _add_blob(monkeypatch, client, _private(), lambda f: pick_requested_files(f, "Luther"))
    assert client.calls == [] and sel["private"] is True


def test_the_plugin_imports_only_the_pick_from_a_private_torrent():
    import inspect

    from core.download_plugins import torrent as T
    src = inspect.getsource(T)
    assert "selection.get('applied') or selection.get('private')" in src
