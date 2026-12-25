"""#2978: a song keeps its plays on Navidrome when its tags and its place both change.

The stand-in Navidrome here follows the real one's rule (scanner/phase_1_folders.go and
phase_2_missing_tracks.go): a file at a known path keeps its entry whatever its tags say, and a
missing entry is the same song as a new file only when their tags give the same id. A "song" in
these tests is a small file whose text is that id.
"""

import os
import threading
import time
from datetime import datetime, timezone

import pytest

from core.library import server_look
from core.library_reorganize import reorganize_album_rename_only


class Navidrome:
    SCAN = 30.0

    def __init__(self, root):
        self.root = root
        self.now = 1000.0
        self.entries = {}
        self.over_at = None
        self.asked = 0
        self.last_scan = "2026-12-23T09:00:00.123456789Z"
        self.connected = True
        self.admin = True
        self.readable = True
        self.on_sleep = None

    # time only passes while somebody waits
    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()

    def _begin(self):
        # the worst case: every file is read right at the start
        self.over_at = self.now + self.SCAN
        self.read = {os.path.join(base, name): open(os.path.join(base, name), encoding="utf-8").read()
                     for base, _dirs, names in os.walk(self.root) for name in names}

    def _settle(self):
        if self.over_at is None or self.now < self.over_at:
            return
        missing = {path: entry for path, entry in self.entries.items() if path not in self.read}
        for path, song in self.read.items():
            if path in self.entries:
                self.entries[path]["song"] = song
                continue
            was = next((p for p, entry in missing.items() if entry["song"] == song), None)
            self.entries[path] = (self.entries.pop(was) if was and missing.pop(was)
                                  else {"song": song, "plays": 0})
        self.over_at = None
        self.last_scan = f"2026-12-23T10:00:00.{int(self.now * 1000):09d}Z"

    def scan(self):
        """a scan nobody from SoulSync asked for, start to end"""
        self._begin()
        self.now += self.SCAN
        self._settle()

    # what SoulSync's client offers
    def is_connected(self):
        return self.connected

    def get_scan_state(self):
        if not self.readable:
            return None
        self._settle()
        return {"scanning": self.over_at is not None, "last_scan": self.last_scan}

    def trigger_library_scan(self):
        self.asked += 1
        if not self.admin:
            return False
        self._settle()
        if self.over_at is None:        # one that runs already swallows the request
            self._begin()
        return True

    def plays(self, path):
        return self.entries.get(str(path), {}).get("plays")


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "music"
    root.mkdir()
    return root


@pytest.fixture
def navidrome(library):
    server = Navidrome(str(library))
    server_look.reset_for_tests(server=lambda: server, clock=server.clock, sleep=server.sleep)
    yield server
    server_look.reset_for_tests()


def _song(folder, name="01 - Song.flac", song="song", plays=7, server=None):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(song, encoding="utf-8")
    if server is not None:
        server.scan()
        server.entries[str(path)]["plays"] = plays
    return path


def _tag(path, song):
    path.write_text(song, encoding="utf-8")
    server_look.tagged(path)


def _move(path, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.rename(path, dst)
    server_look.moved(dst)


def _seen(server):
    """the start is long over: Navidrome looked once since"""
    server_look._look._saw(server.now)


# ── what it is for ───────────────────────────────────────────────────


def test_new_tags_and_a_new_place_at_once_cost_the_plays(library, navidrome):
    """the report: without a look in between Navidrome takes it for a new song"""
    path = _song(library / "old", server=navidrome)
    _tag(path, "song with an id")
    _move(path, library / "new" / "01 - Song.flac")
    navidrome.scan()
    assert navidrome.plays(library / "new" / "01 - Song.flac") == 0


def test_a_look_before_the_move_keeps_them(library, navidrome):
    path = _song(library / "old", server=navidrome)
    _seen(navidrome)
    said = []
    _tag(path, "song with an id")
    assert server_look.before_move([path], say=said.append) is True
    _move(path, library / "new" / "01 - Song.flac")
    navidrome.scan()
    assert navidrome.plays(library / "new" / "01 - Song.flac") == 7
    assert said == [server_look.NEW_TAGS]


def test_a_look_before_new_tags_keeps_them_too(library, navidrome):
    path = _song(library / "old", server=navidrome)
    _seen(navidrome)
    dst = library / "new" / "01 - Song.flac"
    _move(path, dst)
    said = []
    assert server_look.before_tags([dst], say=said.append) is True
    _tag(dst, "song with an id")
    navidrome.scan()
    assert navidrome.plays(dst) == 7
    assert said == [server_look.NEW_PLACE]


# ── when it asks, and when it doesn't ────────────────────────────────


def test_nothing_changed_nothing_is_asked(library, navidrome):
    path = _song(library / "old", server=navidrome)
    _seen(navidrome)
    assert server_look.before_move([path]) is None
    assert server_look.before_tags([path]) is None
    assert navidrome.asked == 0


def test_one_look_covers_every_album_tagged_before_it(library, navidrome):
    paths = [_song(library / f"album {n}") for n in range(5)]
    for path in paths:
        _tag(path, "tagged")
    assert server_look.before_move([paths[0]]) is True
    assert [server_look.before_move([p]) for p in paths[1:]] == [None] * 4
    assert navidrome.asked == 1


def test_tags_written_after_the_look_began_need_another(library, navidrome):
    first, second = _song(library / "a"), _song(library / "b")
    _tag(first, "tagged")
    navidrome.on_sleep = lambda: (_tag(second, "tagged while it scans"),
                                  setattr(navidrome, "on_sleep", None))
    assert server_look.before_move([first]) is True
    assert server_look.before_move([second]) is True
    assert navidrome.asked == 2


def test_tags_written_into_the_album_while_it_waits_are_waited_for_too(library, navidrome):
    path = _song(library / "old", server=navidrome)
    _tag(path, "one")
    navidrome.on_sleep = lambda: (_tag(path, "two"), setattr(navidrome, "on_sleep", None))
    assert server_look.before_move([path]) is True
    assert navidrome.entries[str(path)]["song"] == "two"
    assert navidrome.asked == 2


def test_a_scan_that_already_runs_does_not_count(library, navidrome):
    """it may be past the folder: it has to be one that began after the tags"""
    path = _song(library / "old", server=navidrome)
    navidrome._begin()
    navidrome.now += 5
    _tag(path, "tagged behind its back")
    assert server_look.before_move([path]) is True
    assert navidrome.entries[str(path)]["song"] == "tagged behind its back"
    assert navidrome.asked == 1


def test_a_scan_quicker_than_one_question(library, navidrome):
    navidrome.SCAN = 0.5
    path = _song(library / "old")
    _tag(path, "tagged")
    began = navidrome.now
    assert server_look.before_move([path]) is True
    assert navidrome.now - began <= 2 * server_look.POLL


def test_only_the_folder_that_changed_waits(library, navidrome):
    _seen(navidrome)
    changed, other = _song(library / "a"), _song(library / "b")
    navidrome.now += 1
    _tag(changed, "tagged")
    assert server_look.before_move([other]) is None
    assert server_look.before_move([other, changed]) is True


# ── after a start nobody knows what was tagged before it ─────────────


def _ended(server, seconds_ago):
    server.last_scan = datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc).isoformat()


def _written(path, seconds_ago):
    os.utime(path, (time.time() - seconds_ago,) * 2)


@pytest.mark.parametrize("written, scanned, asks", [
    (26 * 3600, 3600, False),     # yesterday's file, scanned an hour ago
    (3 * 3600 - 60, 3600, True),  # two hours apart at most: clocks and long scans
    (60, 3600, True),             # written after the last scan
    (26 * 3600, 30 * 3600, True),
])
def test_the_first_move_goes_by_the_files_date(library, navidrome, written, scanned, asks):
    path = _song(library / "old")
    _written(path, written)
    _ended(navidrome, scanned)
    assert server_look.before_move([path]) is (True if asks else None)
    assert navidrome.asked == int(asks)


def test_one_new_file_among_old_ones_is_enough(library, navidrome):
    old, new = _song(library / "a", "1.flac"), _song(library / "a", "2.flac")
    _written(old, 26 * 3600)
    _ended(navidrome, 3600)
    assert server_look.before_move([old, new]) is True


@pytest.mark.parametrize("last_scan", [None, "", "yesterday", "0001-01-01T00:00:00Z"])
def test_a_server_that_never_says_when_it_scanned_is_not_waited_for(library, navidrome, last_scan):
    """another server that speaks Subsonic, or a Navidrome before its first scan"""
    path = _song(library / "old")
    _tag(path, "tagged")
    navidrome.last_scan = last_scan
    assert server_look.before_move([path]) is None
    assert navidrome.asked == 0


def test_a_scan_long_after_the_tags_counts_whoever_asked_for_it(library, navidrome):
    path = _song(library / "old")
    _tag(path, "tagged")
    navidrome.now += 5 * 3600
    _ended(navidrome, 3600)
    assert server_look.before_move([path]) is None
    _ended(navidrome, 4 * 3600)
    assert server_look.before_move([path]) is True


# ── when it can't be had, the work goes on ───────────────────────────


def test_no_navidrome_nothing_is_kept_and_nothing_asked(library):
    look = server_look.reset_for_tests(server=lambda: None)
    path = _song(library / "old")
    server_look.tagged(path)
    server_look.moved(path)
    assert server_look.before_move([path]) is None
    assert server_look.before_tags([path]) is None
    assert not look._tagged and not look._moved
    server_look.reset_for_tests()


@pytest.mark.parametrize("server, asked", [("navidrome", True), ("plex", False), ("jellyfin", False),
                                           ("soulsync", False), (None, False)])
def test_only_the_active_navidrome_is_asked(monkeypatch, server, asked):
    client = object()
    monkeypatch.setattr("core.library.playlist_membership._active_server_and_client",
                        lambda: (server, client))
    assert (server_look._navidrome() is client) is asked


def test_an_engine_that_breaks_is_no_server(monkeypatch):
    def broken():
        raise RuntimeError("no config")
    monkeypatch.setattr("core.library.playlist_membership._active_server_and_client", broken)
    assert server_look._navidrome() is None


def test_offline_it_moves_at_once(library, navidrome):
    path = _song(library / "old")
    _tag(path, "tagged")
    navidrome.connected = False
    assert server_look.before_move([path]) is None
    assert navidrome.asked == 0


@pytest.mark.parametrize("trouble", ["admin", "readable"])
def test_a_server_that_does_not_scan_is_left_alone_for_a_while(library, navidrome, trouble):
    path = _song(library / "old")
    _tag(path, "tagged")
    setattr(navidrome, trouble, False)
    began = navidrome.now
    assert server_look.before_move([path]) is False
    assert navidrome.now - began <= server_look.UNREADABLE * server_look.POLL
    asked = navidrome.asked
    assert server_look.before_move([path]) is None          # not again for every album
    assert navidrome.asked == asked
    setattr(navidrome, trouble, True)
    navidrome.now += server_look.REST + 1
    assert server_look.before_move([path]) is True


def test_one_answer_that_got_lost_is_no_trouble(library, navidrome):
    path = _song(library / "old")
    _tag(path, "tagged")
    answers = [False, True, False, False, True] + [True] * 100

    def next_answer():
        navidrome.readable = answers.pop(0)
    navidrome.on_sleep = next_answer
    assert server_look.before_move([path]) is True


def test_a_scan_that_never_ends(library, navidrome):
    navidrome.SCAN = 10 * 3600
    path = _song(library / "old")
    _tag(path, "tagged")
    began = navidrome.now
    assert server_look.before_move([path]) is False
    assert server_look.PATIENCE <= navidrome.now - began <= server_look.PATIENCE + server_look.POLL
    assert server_look.before_move([path]) is None


def test_stopped_while_it_waits(library, navidrome):
    path = _song(library / "old")
    _tag(path, "tagged")
    began = navidrome.now
    assert server_look.before_move([path], stop=lambda: navidrome.now > began + 4) is False
    assert navidrome.now - began < 10
    # the stop was about that run, not about Navidrome: the next one waits for the same scan
    assert server_look.before_move([path]) is True
    assert navidrome.asked == 1


def test_a_look_that_breaks_never_breaks_the_move(library, navidrome, monkeypatch):
    path = _song(library / "old")
    _tag(path, "tagged")
    navidrome.is_connected = lambda: 1 / 0
    assert server_look.before_move([path]) is None
    server_look._look._tagged = None
    server_look.tagged(path)


def test_somebody_in_the_browser_waits_less(library, navidrome):
    from flask import Flask
    navidrome.SCAN = 60.0
    path = _song(library / "old")
    _tag(path, "tagged")
    began = navidrome.now
    with Flask(__name__).test_request_context("/"):
        assert server_look.in_a_request()
        assert server_look.before_move([path]) is False
        assert navidrome.now - began <= server_look.PATIENCE_IN_A_REQUEST + server_look.POLL
        # one patience for the whole request: the next hundred files don't wait again
        began = navidrome.now
        said = []
        assert server_look.before_move([path], say=said.append) is False
        assert navidrome.now == began and said == []
    # the scan went on, and a second try only waits for the rest of it
    with Flask(__name__).test_request_context("/"):
        assert server_look.before_move([path]) is True
    assert navidrome.asked == 1
    assert not server_look.in_a_request()


# ── many at once ─────────────────────────────────────────────────────


def test_two_jobs_wait_for_the_same_look(library, navidrome):
    paths = [_song(library / f"album {n}") for n in range(4)]
    for path in paths:
        _tag(path, "tagged")
    ready, answers = threading.Barrier(4), []

    def job(path):
        ready.wait()
        answers.append(server_look.before_move([path]))
    jobs = [threading.Thread(target=job, args=(p,)) for p in paths]
    [j.start() for j in jobs]
    [j.join(20) for j in jobs]
    assert len(answers) == 4 and True in answers and False not in answers
    assert navidrome.asked == 1


def test_more_folders_than_it_remembers(library, navidrome, monkeypatch):
    monkeypatch.setattr(server_look, "MAX_FOLDERS", 8)
    look = server_look._look
    _seen(navidrome)
    navidrome.now += 1
    path = _song(library / "old")
    server_look.tagged(path)
    for n in range(8):
        server_look.tagged(library / f"album {n}" / "x.flac")
        server_look.moved(library / f"album {n}" / "x.flac")
    server_look.moved(library / "one more" / "x.flac")
    assert len(look._tagged) <= 8 and len(look._moved) <= 8
    # it can't say any more which ones were tagged, so the file's date decides
    assert server_look.before_move([path]) is True


# ── the mover asks, and plans again after a wait ─────────────────────


def _organize(library, tracks, **more):
    plans = []

    def plan(**_kwargs):
        plans.append(1)
        return {"success": True, "source": "library", "tracks": tracks(len(plans))}
    done = reorganize_album_rename_only(
        album_id="1", db=None, transfer_dir=str(library), resolve_file_path_fn=lambda p: p,
        build_final_path_fn=lambda *a, **k: None, preview_fn=plan, **more)
    return done, plans


def _track(src, dst, **more):
    return {"track_id": 1, "title": "Song", "matched": True, "unchanged": False,
            "current_path_abs": str(src), "new_path_abs": str(dst), "file_exists": True, **more}


def test_organize_right_after_a_retag_keeps_the_plays(library, navidrome):
    path = _song(library / "Old Name", server=navidrome)
    dst = library / "New Name" / "01 - Song.flac"
    _tag(path, "song with an id")
    shown = []
    done, plans = _organize(library, lambda _n: [_track(path, dst)], before_moves=lambda p, say:
                            server_look.before_move(p, say=say), on_progress=shown.append)
    navidrome.scan()
    assert done["moved"] == 1 and dst.is_file()
    assert navidrome.plays(dst) == 7
    assert len(plans) == 2                                  # planned again after the wait
    assert {"current_track": server_look.NEW_TAGS} in shown


def test_the_plan_after_the_wait_is_the_one_that_counts(library, navidrome):
    path = _song(library / "old", server=navidrome)
    first, second = library / "first" / "1.flac", library / "second" / "1.flac"
    _tag(path, "tagged")
    done, _plans = _organize(library, lambda n: [_track(path, first if n == 1 else second)],
                             before_moves=lambda p, say: server_look.before_move(p, say=say))
    assert done["moved"] == 1 and second.is_file() and not first.exists()


def test_an_album_with_nothing_to_move_asks_nobody(library):
    path = _song(library / "old")
    asked = []
    for more in ({"unchanged": True}, {"matched": False}, {"collision": True}, {"new_path_abs": ""},
                 {"current_path_abs": ""}):
        done, plans = _organize(library, lambda _n, more=more: [{**_track(path, library / "n" / "1.flac"), **more}],
                                before_moves=lambda p, say: asked.append(p))
        assert done["moved"] == 0 and len(plans) == 1
    assert asked == []


def test_a_copy_beside_the_song_is_named_too(library):
    path, copy = _song(library / "old"), _song(library / "copies", "01 - Song.mp3")
    asked = []
    _organize(library, lambda _n: [_track(path, library / "new" / "01 - Song.flac",
                                          sibling_files=[{"current_path_abs": str(copy)}])],
              before_moves=lambda p, say: asked.extend(p))
    assert asked == [str(path), str(copy)]


def test_the_server_goes_down_while_it_waits(library, navidrome):
    path = _song(library / "old", server=navidrome)
    _tag(path, "tagged")
    down = []
    navidrome.on_sleep = lambda: down.append(1)
    done, _plans = _organize(
        library, lambda _n: [_track(path, library / "new" / "1.flac")], stop_check=lambda: bool(down),
        before_moves=lambda p, say: server_look.before_move(p, say=say, stop=lambda: bool(down)))
    assert done["status"] == "stopped" and done["moved"] == 0 and path.is_file()


def test_the_queue_keeps_an_album_the_server_went_down_on(monkeypatch):
    from core import reorganize_queue
    from core.reorganize_queue import ReorganizeQueue
    monkeypatch.setattr(reorganize_queue, "_album_locked", lambda album_id, record=False: False)
    rows = {}

    class Store:
        def save(self, snapshot):
            rows[snapshot["queue_id"]] = snapshot["status"]

        def delete(self, queue_id):
            rows.pop(queue_id, None)

        def load_pending(self):
            return []
    ran = []

    def runner(item):
        ran.append(item.album_id)
        return {"status": "stopped" if item.album_id == "2" else "completed", "moved": 0}
    queue = ReorganizeQueue(store=Store())
    for album in ("1", "2", "3"):
        queue.enqueue(album_id=album, album_title=album, artist_id="1", artist_name="A")
    queue.set_runner(runner)
    queue._worker.join(10)
    assert not queue._worker.is_alive()
    assert ran == ["1", "2"]                                # it stops there
    assert sorted(rows.values()) == ["queued", "running"]   # 2 and 3 come back at the next start
    queue.stop()


def test_the_queue_asks_before_it_moves(monkeypatch, library):
    """the real runner hands the look over, with its own way to stop"""
    from core import reorganize_runner
    handed = {}
    monkeypatch.setattr("core.library_reorganize.reorganize_album_rename_only",
                        lambda **kwargs: handed.update(kwargs) or {"status": "completed"})
    monkeypatch.setattr(reorganize_runner, "_libraries_for", lambda db, item: None)
    down = []
    runner = reorganize_runner.build_runner(
        get_database=lambda: None, resolve_file_path_fn=lambda p: p,
        cleanup_empty_directories_fn=lambda a, b: None, is_shutting_down_fn=lambda: bool(down),
        get_transfer_path=lambda: str(library), build_final_path_fn=lambda *a: None)

    class Item:
        album_id, queue_id, track_ids = "1", "q", None
    runner(Item())
    calls = []
    monkeypatch.setattr(server_look, "before_move", lambda paths, **how: calls.append((paths, how)))
    handed["before_moves"](["a.flac"], print)
    paths, how = calls[0]
    assert paths == ["a.flac"] and how["say"] is print and how["stop"]() is False
    down.append(1)
    assert how["stop"]() is True


# ── every mover and every writer says what it did ────────────────────


def test_a_moved_file_and_its_copy_are_noted(library, navidrome):
    from core.library_reorganize import _rename_track_in_place
    _seen(navidrome)
    navidrome.now += 1
    path = _song(library / "old")
    dst = library / "new" / "01 - Song.flac"
    assert _rename_track_in_place(str(path), str(dst)) == (True, None)
    assert server_look.before_tags([dst]) is True


def test_a_move_that_failed_is_not_noted(library, navidrome):
    from core.library_reorganize import _rename_track_in_place
    path, taken = _song(library / "old"), _song(library / "new")
    ok, _why = _rename_track_in_place(str(path), str(taken))
    assert not ok
    assert not server_look._look._moved


def test_a_file_put_back_is_noted(library, navidrome):
    from core.library.path_moves import _move_file
    path = _song(library / "new")
    _move_file(str(path), str(library / "old" / "01 - Song.flac"))
    assert server_look.before_tags([library / "old" / "01 - Song.flac"]) is True


def test_saved_tags_are_noted(navidrome, tmp_path):
    from mutagen.flac import FLAC
    from core.metadata.common import get_mutagen_symbols, save_audio_file
    from tests.library.test_release_identity import _make_flac
    path = _make_flac(tmp_path / "song.flac")
    _seen(navidrome)
    navidrome.now += 1
    audio = FLAC(str(path))
    audio["title"] = "New"
    assert save_audio_file(audio, get_mutagen_symbols()) is True
    assert list(server_look._look._tagged) == [server_look._folder(path)]


# ── the fix that moves one file from a finding ───────────────────────


@pytest.fixture
def worker(monkeypatch, library, navidrome):
    """a repair worker whose plan always says old -> new"""
    from core.library import path_moves
    from core.repair_worker import RepairWorker
    fix = RepairWorker.__new__(RepairWorker)
    fix.db = None
    fix.transfer_folder = str(library)
    fix._bulk_fix_thread = None
    fix._bulk_fix_stop_event = threading.Event()
    fix._bulk_fix_state = {}
    fix.should_stop = False
    fix.plans = []
    monkeypatch.setattr(fix, "_path_mismatch_check", lambda *a: fix.plans.append(1) or {
        "src_root": None, "dst_root": None}, raising=False)
    monkeypatch.setattr(path_moves, "forget_plans", lambda: fix.plans.append("again"))
    monkeypatch.setattr(path_moves, "record_move", lambda *a, **k: None)
    return fix


def _fix(worker, src, dst):
    return worker._fix_path_mismatch("track", "lib2:1", str(src), {
        "from": str(src), "to": str(dst), "from_abs": str(src), "to_abs": str(dst)})


def test_the_fix_of_a_finding_waits_too(worker, library, navidrome):
    path, dst = _song(library / "old", server=navidrome), library / "new" / "01 - Song.flac"
    _tag(path, "song with an id")
    _fix(worker, path, dst)
    navidrome.scan()
    assert dst.is_file() and navidrome.plays(dst) == 7
    assert worker.plans == [1, "again", 1]                  # checked again after the wait
    assert server_look._look._server() is navidrome


def test_the_fix_notes_the_move(worker, library, navidrome, monkeypatch):
    told = []
    monkeypatch.setattr("core.library.after_moves.moved", lambda *pair: told.append(pair))
    path, dst = _song(library / "old", server=navidrome), library / "new" / "01 - Song.flac"
    _seen(navidrome)
    navidrome.now += 1
    _fix(worker, path, dst)
    assert worker.plans == [1]                              # nothing to wait for
    assert server_look.before_tags([dst]) is True
    assert told == [(str(path), str(dst))]                  # any server scans for it


def test_a_plan_that_changed_during_the_wait_moves_nothing(worker, library, navidrome, monkeypatch):
    path, dst = _song(library / "old", server=navidrome), library / "new" / "01 - Song.flac"
    _tag(path, "song with an id")
    answers = [{"src_root": None, "dst_root": None}, {"result": {"success": False, "stale": True}}]
    monkeypatch.setattr(worker, "_path_mismatch_check", lambda *a: answers.pop(0))
    assert _fix(worker, path, dst) == {"success": False, "stale": True}
    assert path.is_file() and not dst.exists()


def test_a_click_in_the_browser_says_try_again(worker, library, navidrome):
    from flask import Flask
    navidrome.SCAN = 60.0
    path, dst = _song(library / "old", server=navidrome), library / "new" / "01 - Song.flac"
    _tag(path, "song with an id")
    with Flask(__name__).test_request_context("/"):
        said = _fix(worker, path, dst)
        assert said["success"] is False and said["skipped_by_design"] is True
        assert "Try again in a minute" in said["error"] and path.is_file()
    with Flask(__name__).test_request_context("/"):
        _fix(worker, path, dst)
    assert dst.is_file()


def test_a_background_run_moves_on_when_it_takes_too_long(worker, library, navidrome):
    navidrome.SCAN = 10 * 3600
    path, dst = _song(library / "old", server=navidrome), library / "new" / "01 - Song.flac"
    _tag(path, "song with an id")
    _fix(worker, path, dst)
    assert dst.is_file()


def test_stopping_a_run_stops_the_wait(worker, library, navidrome):
    path, dst = _song(library / "old", server=navidrome), library / "new" / "01 - Song.flac"
    _tag(path, "song with an id")
    # left over from a run stopped earlier: a fix on its own doesn't care
    worker._bulk_fix_stop_event.set()
    assert worker._fix_run_stops() is False
    worker._bulk_fix_thread = threading.current_thread()
    assert worker._fix_run_stops() is True
    said = _fix(worker, path, dst)
    assert said["skipped_by_design"] is True and path.is_file()
    worker._bulk_fix_stop_event.clear()
    worker.should_stop = True
    assert worker._fix_run_stops() is True


def test_a_run_writes_tags_first_and_moves_files_last(worker, monkeypatch):
    types = {1: "path_mismatch", 2: "library_retag", 3: "path_mismatch", 4: "missing_cover_art"}
    monkeypatch.setattr(worker, "_types_for_findings", lambda ids: types)
    assert worker._files_move_last([1, 2, 3, 4, 5]) == [2, 4, 5, 1, 3]
    fixed = []
    monkeypatch.setattr(worker, "_pending_fixable_ids", lambda **k: [1, 2, 3, 4])
    monkeypatch.setattr(worker, "fix_finding", lambda fid, **k: fixed.append(fid) or {"success": True})
    assert worker.bulk_fix_findings()["fixed"] == 4
    assert fixed == [2, 4, 1, 3]
    fixed.clear()
    worker._bulk_fix_state = {"done": 0, "total": 4, "fixed": 0, "failed": 0, "stopped": False,
                              "per_type": {}, "errors": [], "error": None, "note": None}
    worker._run_bulk_fix([1, 2, 3, 4])
    assert fixed == [2, 4, 1, 3]


# ── undo, restore, another library folder ────────────────────────────


@pytest.fixture
def asked(monkeypatch):
    """what was asked for, and that it came before the work"""
    calls = []
    for name in ("before_move", "before_tags"):
        monkeypatch.setattr(server_look, name,
                            lambda paths, name=name, **how: calls.append((name, [str(p) for p in paths])))
    return calls


def test_an_undo_asks_for_the_files_where_they_are_now(tmp_path, monkeypatch, asked):
    from core.library import path_moves
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "library.db"))
    monkeypatch.setattr(path_moves, "library_roots", lambda config: [])
    put_back = []
    monkeypatch.setattr(path_moves, "put_back", lambda db, src, dst, **k: (
        put_back.append((dst, list(asked))) or (False, "test")))
    batch = path_moves.begin_batch()
    try:
        for n in (1, 2):
            path_moves.record_move(db, src=f"/m/old/{n}.flac", dst=f"/m/new/{n}.flac")
    finally:
        path_moves.end_batch()
    path_moves.undo_batch(db, batch)
    want = [("before_move", ["/m/new/2.flac", "/m/new/1.flac"])]
    assert asked == want
    assert put_back[0][1] == want                           # before the first one goes back


def test_restoring_old_moves_asks_for_all_of_them_first(tmp_path, monkeypatch, asked):
    import json

    from core.library import path_moves
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "library.db"))
    with db._get_connection() as conn:
        path_moves.ensure_schema(conn)
        for n in (1, 2):
            conn.execute(
                "INSERT INTO repair_findings(job_id, finding_type, severity, status, user_action, title, details_json)"
                " VALUES('path_drift_reconcile', 'path_mismatch', 'info', 'resolved', 'moved_file', 'x', ?)",
                (json.dumps({"from_abs": f"/m/old/{n}.flac", "to_abs": f"/m/new/{n}.flac"}),))
        conn.commit()
    monkeypatch.setattr(path_moves, "library_roots", lambda config: [])
    monkeypatch.setattr(path_moves, "classify", lambda src, dst, roots: (object(), object(), "other"))
    put_back = []
    monkeypatch.setattr(path_moves, "put_back", lambda db, src, dst, **k: (
        put_back.append((dst, list(asked))) or (False, "test")))
    path_moves.restore_past_moves(db)
    want = [("before_move", ["/m/new/2.flac", "/m/new/1.flac"])]
    assert asked == want
    assert len(put_back) == 2 and put_back[0][1] == want


def test_albums_that_go_to_another_library_folder(tmp_path, monkeypatch, asked):
    from core import library_rules
    src, dst = tmp_path / "main" / "Album", tmp_path / "second" / "Album"
    _song(src / "Disc 1", "1.flac")
    _song(src, "2.flac")
    noted = []
    monkeypatch.setattr(server_look, "moved", lambda path: noted.append(str(path)))
    monkeypatch.setattr(library_rules, "plan_move", lambda database, library: {
        "active": True, "folder": str(tmp_path / "second"), "name": "Second",
        "items": [{"action": "move", "album_id": 1, "src": str(src), "dst": str(dst)}]})
    before = []

    def move(a, b, **_more):
        before.append(list(asked))
        os.makedirs(os.path.dirname(b), exist_ok=True)
        os.rename(a, b)
        return [], []
    monkeypatch.setattr(library_rules, "_move_folder", move)
    monkeypatch.setattr(library_rules, "_db", lambda database: None)
    monkeypatch.setattr(library_rules, "_main_root", lambda: str(tmp_path / "main"))
    monkeypatch.setattr(library_rules, "request_media_scan", lambda reason: False)
    assert library_rules.move_owned(apply=False)["moved"] == 0 and asked == []
    assert library_rules.move_owned(apply=True, album_ids=[1])["moved"] == 1
    assert sorted(before[0][0][1]) == sorted([str(src / "Disc 1" / "1.flac"), str(src / "2.flac")])
    assert sorted(noted) == sorted([str(dst / "Disc 1" / "1.flac"), str(dst / "2.flac")])


# ── what a running job says while it waits ───────────────────────────


def test_a_running_bulk_fix_says_what_it_waits_for(worker, library, navidrome):
    path, dst = _song(library / "old", server=navidrome), library / "new" / "01 - Song.flac"
    _tag(path, "song with an id")
    worker._bulk_fix_state = {"waiting": None}
    seen = []
    navidrome.on_sleep = lambda: seen.append(worker._bulk_fix_state["waiting"])
    worker._bulk_fix_thread = threading.current_thread()
    _fix(worker, path, dst)
    assert dst.is_file()
    assert set(seen) == {server_look.NEW_TAGS} and worker._bulk_fix_state["waiting"] is None


def test_a_fix_on_its_own_leaves_the_last_runs_state_alone(worker, library, navidrome):
    path, dst = _song(library / "old", server=navidrome), library / "new" / "01 - Song.flac"
    _tag(path, "song with an id")
    worker._bulk_fix_state = {"waiting": "a run on another thread"}
    _fix(worker, path, dst)
    assert worker._bulk_fix_state == {"waiting": "a run on another thread"}


def test_moving_files_back_says_so_until_the_first_one_moved():
    from flask import Flask
    from api import repair
    heard = []
    done = threading.Event()

    def work(progress, _stop, say):
        say("Waiting")
        heard.append(repair._moves_public()["waiting"])
        progress(1, 2)
        heard.append(repair._moves_public()["waiting"])
        say("Waiting")
        done.set()
        return {}
    before = dict(repair._moves_state)
    try:
        with Flask(__name__).app_context():
            assert repair._moves_start("undo", work).get_json()["success"]
            assert done.wait(5)
            assert heard == ["Waiting", None]
            again = threading.Event()
            for _ in range(100):
                if repair._moves_public()["status"] == "done":
                    break
                time.sleep(0.02)
            repair._moves_start("undo", lambda *a: again.set() or {})
            assert again.wait(5) and repair._moves_public()["waiting"] is None
    finally:
        repair._moves_state.update(before)


def test_moving_albums_to_another_library_says_so_too(monkeypatch):
    from core import library_rules
    monkeypatch.setattr(library_rules, "recover_moves", lambda database: None)
    monkeypatch.setattr(library_rules, "plan_move", lambda database, library: {
        "active": True, "id": "x", "name": "Second", "items": [{"action": "move", "album_id": 1}]})
    heard = []

    def move(progress, say, **_more):
        say("Waiting")
        heard.append(library_rules.move_job()["waiting"])
        progress(1, 1)
        heard.append(library_rules.move_job()["waiting"])
        return {}
    monkeypatch.setattr(library_rules, "move_owned", move)
    try:
        library_rules.start_move_job([1], run_inline=True)
        assert heard == ["Waiting", None]
    finally:
        library_rules._job.clear()
