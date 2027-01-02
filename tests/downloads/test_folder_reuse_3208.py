"""the batch's last uploader folder is tried before a search. it takes what the
search would take, and never goes back to a folder this song just failed from."""

import asyncio

import pytest

from core.downloads import folder_reuse
from core.matching_engine import MusicMatchingEngine, SpotifyTrack
from core.soulseek_client import TrackResult


def _file(folder, name, secs=180):
    return TrackResult(username="peer", filename=folder + "\\" + name, size=30_000_000, bitrate=None,
                       duration=secs * 1000, quality="flac", free_upload_slots=1, upload_speed=1000,
                       queue_length=0)


def _track(name, artists, album, secs=180):
    return SpotifyTrack(id="x", name=name, artists=artists, album=album, duration_ms=secs * 1000, popularity=0)


def _names(files):
    return [f.filename.rsplit("\\", 1)[-1] for f in files]


REMIX = r"music\Phonk\Made Up\Kilo, Vanta - Nightdrive (REMIX)"
SINGLE = r"Music\Game\[2026.04.21] Yi"


def test_another_version_in_the_folder_is_not_the_song():
    files = [_file(REMIX, "01 Kilo, Vanta - Nightdrive (REMIX).flac"),
             _file(REMIX, "02 Kilo, Vanta - Nightdrive (REMIX) (Slowed + Reverb).flac"),
             _file(REMIX, "03 Kilo, Vanta - Nightdrive (REMIX) (Speed Up).flac")]
    track = _track("Nightdrive (REMIX)", ["Kilo", "Vanta"], "Nightdrive (REMIX)")
    engine = MusicMatchingEngine()
    # the plain score alone takes all three
    assert all(engine.calculate_slskd_match_confidence(track, f) >= folder_reuse.FOLDER_BAR for f in files)
    assert _names(folder_reuse.files_for(engine, track, files)) == ["01 Kilo, Vanta - Nightdrive (REMIX).flac"]


def test_nor_is_the_instrumental():
    files = [_file(SINGLE, "01. Metal Radio & Hana - Yi.flac"),
             _file(SINGLE, "02. Metal Radio & Hana - Yi (Instrumental Version).flac"),
             _file(SINGLE, "03. Metal Radio - The World Is Waking.flac")]
    got = folder_reuse.files_for(MusicMatchingEngine(), _track("Yi", ["Metal Radio", "Hana"], "Yi"), files)
    assert _names(got) == ["01. Metal Radio & Hana - Yi.flac"]


def test_the_version_that_was_asked_for_is_taken():
    files = [_file(SINGLE, "01. Metal Radio & Hana - Yi.flac"),
             _file(SINGLE, "02. Metal Radio & Hana - Yi (Instrumental).flac")]
    got = folder_reuse.files_for(MusicMatchingEngine(),
                                 _track("Yi (Instrumental)", ["Metal Radio", "Hana"], "Yi"), files)
    assert _names(got)[0] == "02. Metal Radio & Hana - Yi (Instrumental).flac"


@pytest.mark.parametrize("title, right, other", [
    ("Yi (Instrumental)", "Yi (Instrumental)", "Yi"),
    ("Up (Live)", "Up (Live)", "Up"),
    ("恋（Instrumental）", "恋（Instrumental）", "恋"),
    ("夜行列車（Instrumental）", "夜行列車（Instrumental）", "夜行列車"),
    ("夜行列車（Live）", "夜行列車（Live）", "夜行列車"),
    ("夜行列車（Kilo Remix）", "夜行列車（Kilo Remix）", "夜行列車"),
    ("夜行列車（Acoustic）", "夜行列車（Acoustic）", "夜行列車"),
])
def test_a_short_title_keeps_the_version_it_asks_for(title, right, other):
    """the search itself: the right file was taken for the original and halved"""
    engine, want = MusicMatchingEngine(), _track(title, ["Metal Radio"], "Somewhere Else")
    score = engine.calculate_slskd_match_confidence_enhanced
    folder = r"Music\Metal Radio\Singles"
    good, version = score(want, _file(folder, f"02 Metal Radio - {right}.flac"))
    plain, _ = score(want, _file(folder, f"01 Metal Radio - {other}.flac"))
    assert good > folder_reuse.SEARCH_BAR and version != "original", (good, version)
    assert plain <= folder_reuse.SEARCH_BAR, plain


def test_a_title_that_starts_in_brackets_is_still_taken_out():
    engine = MusicMatchingEngine()
    want = _track("(Live) Forever Young", ["The Band"], "Somewhere Else")
    assert engine._version_scan_text("x/01 (live) forever young.flac", want).strip() == "x/01  .flac" or \
        "live" not in engine._version_scan_text("x/01 (live) forever young.flac", want)


def test_an_album_still_comes_from_one_folder():
    folder = r"Music\The Band\First Light (2001)"
    titles = ["Opening", "Harbor Lights", "Slow Train", "Paper Moon (Live)"]
    files = [_file(folder, f"{i:02d} - {t}.flac") for i, t in enumerate(titles, 1)]
    engine = MusicMatchingEngine()
    for i, title in enumerate(titles):
        got = folder_reuse.files_for(engine, _track(title, ["The Band"], "First Light"), files)
        assert _names(got) == [f"{i + 1:02d} - {title}.flac"], title


def test_each_file_is_explained():
    said = []
    folder_reuse.files_for(MusicMatchingEngine(), _track("Yi", ["Metal Radio"], "Yi"),
                           [_file(SINGLE, "02. Metal Radio - Yi (Instrumental Version).flac")], said.append)
    assert "rejected_version_mismatch" in said[0]


@pytest.mark.parametrize("used, tried", [
    (None, False), (set(), False),
    ({"peer_" + SINGLE + "\\01. Metal Radio & Hana - Yi.flac"}, True),
    ({"somebody_" + SINGLE + "\\01. Metal Radio & Hana - Yi.flac"}, False),
    ({"peer_elsewhere\\Yi.flac"}, False),
])
def test_a_folder_this_song_failed_from_is_known(used, tried):
    assert folder_reuse.already_tried(used, "peer", [_file(SINGLE, "01. Metal Radio & Hana - Yi.flac")]) is tried


@pytest.fixture
def batch(monkeypatch):
    import web_server
    from core.runtime_state import download_batches, download_tasks
    handed = []
    monkeypatch.setattr(web_server, "_attempt_download_with_candidates",
                        lambda task, files, track, batch_id: handed.extend(files) or True)
    files = [_file(SINGLE, "01. Metal Radio & Hana - Yi.flac"),
             _file(SINGLE, "02. Metal Radio & Hana - Yi (Instrumental Version).flac")]
    download_batches["b3208"] = {"playlist_id": "wishlist", "is_album_download": False,
                                 "last_good_source": {"username": "peer", "folder_path": SINGLE},
                                 "source_folder_tracks": files}
    download_tasks["t3208"] = {"status": "searching"}
    yield web_server, download_batches["b3208"], download_tasks["t3208"], handed, files
    download_batches.pop("b3208", None)
    download_tasks.pop("t3208", None)


YI = _track("Yi", ["Metal Radio", "Hana"], "Yi")


def test_the_first_try_takes_the_song_from_the_folder(batch):
    web_server, kept, _task, handed, files = batch
    assert web_server._try_source_reuse("t3208", "b3208", YI) is True
    assert handed == files[:1]
    assert kept["last_good_source"]


def test_a_retry_searches_instead_of_asking_the_same_uploader(batch):
    web_server, kept, task, handed, files = batch
    # what the monitor leaves behind: the file is used, and who it was from is cleared
    task["used_sources"] = {"peer_" + files[0].filename}
    assert web_server._try_source_reuse("t3208", "b3208", YI) is False
    assert web_server._try_source_reuse("t3208", "b3208", YI) is False
    assert handed == []
    # one refused file is that song's matter: the others still use the folder (#3228)
    assert kept["last_good_source"] and not kept.get("failed_sources")


WAKING = _track("The World Is Waking", ["Metal Radio"], "Yi")
SHORE = _track("Shore", ["Metal Radio"], "Yi")


@pytest.fixture
def album(batch):
    """the folder has two more songs, and the batch two more tasks"""
    from core.runtime_state import download_tasks
    web_server, kept, task, handed, files = batch
    more = [_file(SINGLE, "03. Metal Radio - The World Is Waking.flac"), _file(SINGLE, "04. Metal Radio - Shore.flac")]
    kept["source_folder_tracks"] = files + more
    task["used_sources"] = {"peer_" + files[0].filename}
    for name in ("t2", "t3"):
        download_tasks[name] = {"status": "searching"}
    yield web_server, kept, download_tasks, handed, more
    for name in ("t2", "t3"):
        download_tasks.pop(name, None)


def test_the_next_song_still_comes_from_the_folder(album):
    web_server, _kept, _tasks, handed, more = album
    assert web_server._try_source_reuse("t3208", "b3208", YI) is False
    assert web_server._try_source_reuse("t2", "b3208", WAKING) is True
    assert handed == more[:1]


def test_a_second_song_that_failed_there_gives_the_folder_up(album):
    web_server, kept, tasks, handed, more = album
    tasks["t2"]["used_sources"] = {"peer_" + more[0].filename}
    assert web_server._try_source_reuse("t3208", "b3208", YI) is False
    assert web_server._try_source_reuse("t2", "b3208", WAKING) is False
    assert kept["failed_sources"] == {f"peer:{SINGLE}"} and kept["last_good_source"] is None
    assert web_server._try_source_reuse("t3", "b3208", SHORE) is False
    assert handed == []


def test_a_folder_that_starts_nothing_counts_the_same(album, monkeypatch):
    web_server, kept, _tasks, _handed, _more = album
    monkeypatch.setattr(web_server, "_attempt_download_with_candidates", lambda *a: False)
    assert web_server._try_source_reuse("t2", "b3208", WAKING) is False
    assert kept["last_good_source"] and not kept.get("failed_sources")
    assert web_server._try_source_reuse("t3", "b3208", SHORE) is False
    assert kept["failed_sources"] == {f"peer:{SINGLE}"}


class _Peer:
    """every folder of everybody holds one song"""

    async def browse_user_directory(self, username, folder):
        return [folder]

    def parse_browse_results_to_tracks(self, username, files, directory):
        return [_file(directory, "01. Somebody - Yi.flac")]


def test_the_song_that_failed_does_not_take_the_others_along(album, monkeypatch):
    """it searches and finds its file at somebody else's. that folder used to
    become the batch's, and the album came from two rips all the same"""
    web_server, kept, tasks, _handed, _more = album
    monkeypatch.setattr(web_server, "download_orchestrator", _Peer())
    monkeypatch.setattr(web_server, "run_async", asyncio.run)
    assert web_server._try_source_reuse("t3208", "b3208", YI) is False
    other = "theirs\\Yi\\01. Yi.flac"
    tasks["t3208"].update(username="other", filename=other)
    web_server._store_batch_source("b3208", "other", other)
    assert kept["last_good_source"]["username"] == "peer"
    # a song the folder just doesn't have moves the batch on, as before
    tasks["t2"].update(username="third", filename=other)
    web_server._store_batch_source("b3208", "third", other)
    assert kept["last_good_source"]["username"] == "third"
