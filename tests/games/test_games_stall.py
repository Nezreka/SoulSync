"""stuck game downloads: a clock on the row that survives a restart, torrents
judged on metadata, peers and their average speed, the stalled release
blocklisted, the next one tried, an attempt cap per wish, back to the wishlist,
keep waiting, and never giving up on a healthy download: downtime isn't stuck
time, an upgrade doesn't judge a download on its whole life, a slow torrent
with peers keeps going, and shared or adopted data is never deleted (Boulder:
"many torrent downloads are stuck but it seems to wait forever and not try
another option")."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from core.games import stall
from core.games.acquisition import GamesAcquisition
# the real check, taken before tests/games/conftest.py stubs it for every test
from core.games.acquisition import default_shared_ref_check as REAL_SHARED_CHECK
from core.games.search import GameSearchCandidate
from core.games.service import GamesLibrary

MB = 1024 * 1024
GB = 1024 * MB
BETA = "Beta Saga (Europe) (Rev 1)"
STEP_MIN = 2          # the monitor looks every 3 s; 2 min is well inside the gap rule


def _cand(n: int) -> GameSearchCandidate:
    return GameSearchCandidate(
        source="torrent",
        release_title=f"{BETA} SNES r{n}",
        ref_key=f"torrent:r{n}",
        download_url=f"magnet:?xt=urn:btih:r{n}",
        seeders=100 - n,
    )


def _status(**kw):
    base = dict(state="downloading", progress=0.0, size=100 * MB, downloaded=0, download_speed=0,
                seeders=3, peers=2, eta=None, paused=False, added_on=None, moving=False,
                content_path=None, save_path=None, name="x", error=None)
    base.update(kw)
    return SimpleNamespace(**base)


class Rig:
    """a games library with a fake torrent client and a hand-moved clock"""

    def __init__(self, library: GamesLibrary, tmp_path: Path, n_cands: int = 4, shared=None):
        library.settings.update({"library_folder": str(tmp_path / "library")})
        self.library = library
        self.db = library.db
        self.statuses: dict[str, SimpleNamespace] = {}
        self.removed: list[tuple[str, bool]] = []
        self.grabbed: list[str] = []
        self.events: list[tuple[str, dict]] = []
        self.shared = shared
        self.now = time.time()
        self.cands = [_cand(i) for i in range(1, n_cands + 1)]
        self.acq = self._make()
        beta = next(g for g in self.db.list_games() if g["name"] == BETA)
        self.game_id = beta["id"]

    def _make(self):
        cands = self.cands
        acq = GamesAcquisition(
            self.db, self.library.settings,
            prowlarr_searcher=lambda q, s, sources=None: (list(cands), []),
            soulseek_searcher=lambda q, s: ([], []),
            torrent_grabber=self._grab,
            torrent_status_fn=lambda ref, cid=None: self.statuses.get(ref),
            torrent_remover=lambda ref, delete_files, client_id=None: (
                self.removed.append((ref, delete_files)) or True),
            shared_ref_fn=self.shared,
        )
        acq._clock = lambda: self.now
        return acq

    def _grab(self, cand):
        self.grabbed.append(cand.ref_key)
        self.statuses[cand.ref_key] = _status()
        return {"ok": True, "client_ref": cand.ref_key, "client_id": "qb"}

    def restart(self):
        """a new process: nothing in memory carries over"""
        self.acq = self._make()

    def down(self, minutes: float):
        """SoulSync isn't running: time passes, nobody looks"""
        self.now += minutes * 60
        self.restart()

    def wish(self):
        w = self.acq.add_wishlist_item(self.game_id)
        res = self.acq.search_and_grab(w["id"])
        assert res["outcome"] == "grabbed"
        return w, res["download"]

    def tick(self, minutes: float = 0, each=None):
        """the monitor polling for ``minutes``, a look every couple of minutes"""
        if minutes <= 0:
            return self.acq.poll_active_downloads()
        left = minutes
        while left > 0:
            step = min(STEP_MIN, left)
            self.now += step * 60
            left -= step
            if each:
                each(step)
            self.acq.poll_active_downloads()

    def row(self, ref: str) -> dict:
        return next(d for d in self.db.list_downloads() if d["ref_key"] == ref)

    def active(self) -> dict:
        return next(d for d in self.db.list_downloads() if d["status"] in ("queued", "downloading"))


def _dead(rig, ref="torrent:r1", **kw):
    rig.statuses[ref] = _status(seeders=0, peers=0, **kw)


# ── the pure rules: the reviewer's probes ─────────────────────────────────────
NOW = 1_800_000_000.0
R = stall.StallRules()


def test_probe_backfill_of_a_healthy_old_torrent_is_not_given_up():
    """added 14 days ago, 10% of 40 GB, 5 MB/s now: judged on its whole life
    it read as 'would take months' and its data was deleted on the upgrade"""
    row = {"created_at": "2026-01-01 00:00:00", "progress_at": None, "progress_mark": None}
    rd = stall.Reading(bytes_done=4 * 10**9, size=40 * 10**9, seeders=50, peers=20,
                       added_on=NOW - 14 * 86400)
    v = stall.judge_torrent(row, rd, stall.StallRules(max_eta_days=3), NOW)
    assert not v.give_up and v.kind is None
    assert v.patch["progress_at"] == NOW and v.patch["progress_mark"] == 4 * 10**9


def test_probe_usenet_and_soulseek_backfill_is_a_move():
    usenet = {"created_at": NOW - 3 * 3600, "progress_at": None, "progress_mark": None}
    assert not stall.judge_progress(usenet, 80.0, "downloading", 120, NOW).give_up
    slsk = {"created_at": NOW - 2400, "progress_at": None, "progress_mark": None}
    assert not stall.judge_progress(slsk, 60.0, "downloading", 15, NOW).give_up


def test_probe_a_big_slow_torrent_with_peers_keeps_going():
    """40 GB at a steady 100 KB/s: hours, but working"""
    row = {"progress_at": NOW - 3000, "progress_mark": 0, "clock_unit": "bytes",
           "last_checked_at": NOW - 3}
    rd = stall.Reading(bytes_done=100 * 1024 * 3000, size=40 * 10**9, seeders=5, peers=5)
    for rules in (R, stall.StallRules(max_eta_days=3)):
        v = stall.judge_torrent(row, rd, rules, NOW)
        assert not v.give_up and v.kind is None


def test_probe_lost_then_back_does_not_mix_percent_and_bytes():
    row = {"progress_at": NOW - 3600, "progress_mark": 50.0, "stuck_kind": "downloading",
           "clock_unit": "pct", "last_checked_at": NOW - 3060}
    for t in range(0, 3000 + 1, 60):
        v = stall.judge_progress(row, -1.0, "gone", 120, NOW - 3000 + t)
        row.update(v.patch)
    rd = stall.Reading(bytes_done=10**9, size=4 * 10**9, seeders=0, peers=0, state="stalled")
    v = stall.judge_torrent(row, rd, R, NOW + 60)
    assert not v.give_up
    assert v.patch["clock_unit"] == "bytes" and v.patch["progress_mark"] == 10**9
    assert v.patch["progress_at"] == NOW + 60


def test_probe_the_clients_stalled_state_with_peers_is_not_stuck():
    """qbittorrent's unknown states read as 'stalled': with peers and bytes in,
    the clock must not start"""
    row = {"progress_at": NOW - 120, "progress_mark": 0, "clock_unit": "bytes",
           "last_checked_at": NOW - 120, "stuck_since": None, "stuck_kind": None}
    rd = stall.Reading(bytes_done=240 * MB, size=8 * 10**9, seeders=4, peers=2,
                       state="stalled")
    v = stall.judge_torrent(row, rd, R, NOW)
    assert v.kind is None and not v.patch.get("stuck_since")


def test_probe_downtime_is_not_stuck_time():
    """the last good stretch 5 min before the box went down, down 2 h, back"""
    row = {"progress_at": NOW - 7200 - 300, "progress_mark": 1e9, "clock_unit": "bytes",
           "last_checked_at": NOW - 7200, "stuck_since": None, "stuck_kind": None}
    rd = stall.Reading(bytes_done=int(1e9) + 6 * MB, size=8 * 10**9, seeders=0, peers=0,
                       state="stalled")
    v = stall.judge_torrent(row, rd, R, NOW)
    assert not v.give_up
    assert v.patch["progress_at"] == NOW - 300      # moved on by the 2 h gap
    rd = stall.Reading(bytes_done=int(1e9) + 6 * MB, size=8 * 10**9, seeders=10, peers=3)
    assert not stall.judge_torrent(row, rd, R, NOW).give_up


def test_probe_a_dead_torrent_that_got_part_of_the_way_keeps_its_files():
    row = {"progress_at": NOW - 3000, "progress_mark": 90 * MB, "clock_unit": "bytes",
           "last_checked_at": NOW - 60, "stuck_since": NOW - 3000, "stuck_kind": "no_peers"}
    gone = stall.Reading(bytes_done=90 * MB, size=100 * MB, seeders=0, peers=0)
    v = stall.judge_torrent(row, gone, R, NOW)
    assert v.give_up and v.kind == "no_peers" and v.keep_files
    stalled = stall.Reading(bytes_done=90 * MB, size=100 * MB, seeders=0, peers=0, state="stalled")
    assert stall.judge_torrent(row, stalled, R, NOW).keep_files
    nothing = stall.Reading(bytes_done=0, size=100 * MB, seeders=0, peers=0)
    v = stall.judge_torrent({**row, "progress_mark": 0}, nothing, R, NOW)
    assert v.give_up and not v.keep_files


def test_a_rare_release_at_90_percent_keeps_its_files(tmp_path, library):
    """its only seeder went offline: given up on and the next tried, but 90%
    of a rare release isn't thrown away"""
    rig = Rig(library, tmp_path)
    rig.wish()
    rig.statuses["torrent:r1"] = _status(downloaded=90 * MB, progress=0.9, seeders=0, peers=0)
    rig.tick()
    rig.tick(56)                      # the 90% reads as a good stretch, then 45 min dead
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    assert ("torrent:r1", False) in rig.removed
    rig.statuses["torrent:r2"] = _status(downloaded=40 * MB, progress=0.4, seeders=0, peers=0,
                                         state="stalled")
    rig.tick(56)
    assert ("torrent:r2", False) in rig.removed


def _usenet_rig(rig, library, job):
    acq = GamesAcquisition(
        rig.db, library.settings,
        usenet_status_fn=lambda ref, cid=None: SimpleNamespace(**job),
        prowlarr_searcher=lambda q, s, sources=None: ([], []),
        soulseek_searcher=lambda q, s: ([], []),
    )
    acq._clock = lambda: rig.now
    dl = rig.db.create_download({"game_id": rig.game_id, "system_code": "snes", "source": "usenet",
                                 "release_title": "u", "client_ref": "nzb1", "ref_key": "usenet:u",
                                 "status": "downloading"})
    return acq, dl["id"]


def test_a_usenet_job_waiting_in_sabs_queue_is_held(tmp_path, library):
    """a long SAB queue never burns releases into the blocklist"""
    rig = Rig(library, tmp_path)
    job = {"state": "queued", "progress": 0.0, "waiting_in_queue": True}
    acq, dl_id = _usenet_rig(rig, library, job)

    def hours(h):
        for _ in range(int(h * 30)):
            rig.now += 120
            acq.poll_active_downloads()
    hours(5)
    row = rig.db.get_download(dl_id)
    assert row["status"] == "downloading" and row["stuck_kind"] == "queued"
    job.update(state="paused", waiting_in_queue=False)
    hours(5)
    row = rig.db.get_download(dl_id)
    assert row["status"] == "downloading" and row["stuck_kind"] == "paused"
    # all of SAB is paused: it goes on calling the job Downloading (#3236)
    job.update(state="downloading", held_back=True)
    hours(5)
    assert rig.db.get_download(dl_id)["status"] == "downloading"
    # its turn comes and nothing moves: now the 2 h rule runs, from then
    job.update(held_back=False)
    hours(1.9)
    assert rig.db.get_download(dl_id)["status"] == "downloading"
    hours(0.2)
    assert rig.db.get_download(dl_id)["status"] == "failed"


def test_your_own_skips_are_not_stalls(tmp_path, library):
    rig = Rig(library, tmp_path)
    library.settings.update({"stall_max_attempts": 2})
    w, dl = rig.wish()
    rig.acq.try_another_release(dl["id"])          # you skip r1
    assert rig.db.stalled_attempts_for_wish(w["id"]) == 0
    _dead(rig, "torrent:r2")
    rig.tick()
    rig.tick(46)                                   # r2 stalls: the first stall, not the cap
    assert rig.db.stalled_attempts_for_wish(w["id"]) == 1
    assert rig.active()["ref_key"] == "torrent:r3"
    assert rig.row("torrent:r1")["skipped_by_user"] == 1


def test_a_skip_that_leaves_nothing_says_so(tmp_path, library):
    rig = Rig(library, tmp_path, n_cands=1)
    w, dl = rig.wish()
    res = rig.acq.try_another_release(dl["id"])
    assert res["retry"]["outcome"] == "exhausted"
    text = rig.db.get_wishlist_item(w["id"])["last_result"]
    assert text == "Waiting for a new release: you skipped the last one and there's nothing else to try"
    assert "stalled" not in text


def test_blocked_releases_outlive_clear_failed(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    rig.acq.try_another_release(dl["id"])
    _dead(rig, "torrent:r2")
    rig.tick()
    rig.tick(46)
    rig.db.clear_failed_downloads()
    listed = rig.library.blocked_releases(rig.game_id)
    assert [r["release_title"] for r in listed] == [f"{BETA} SNES r2", f"{BETA} SNES r1"]
    assert [bool(r["skipped_by_user"]) for r in listed] == [False, True]
    assert rig.library.blocked_releases(rig.game_id + 999) == []
    assert rig.library.allow_release_again(listed[0]["id"]) is True
    assert len(rig.library.blocked_releases()) == 1


# ── the real shared-torrent check (conftest stubs it everywhere else) ────────
def _fake_dbs(monkeypatch, tmp_path, *, video=(), music=(), music_error=False):
    import sqlite3
    import sys

    vpath, mpath = tmp_path / "video.db", tmp_path / "music.db"
    with sqlite3.connect(vpath) as c:
        c.execute("CREATE TABLE video_downloads (client_ref TEXT)")
        c.executemany("INSERT INTO video_downloads VALUES (?)", [(r,) for r in video])
    with sqlite3.connect(mpath) as c:
        c.execute("CREATE TABLE torrent_seed_grabs (torrent_hash TEXT)")
        c.executemany("INSERT INTO torrent_seed_grabs VALUES (?)", [(r,) for r in music])

    class VideoDatabase:
        def connect(self):
            return sqlite3.connect(vpath)

    def get_database():
        if music_error:
            raise RuntimeError("music db is locked")
        return SimpleNamespace(_get_connection=lambda: sqlite3.connect(mpath))

    monkeypatch.setitem(sys.modules, "database.video_database",
                        SimpleNamespace(VideoDatabase=VideoDatabase))
    monkeypatch.setitem(sys.modules, "database.music_database",
                        SimpleNamespace(get_database=get_database))


def test_the_shared_check_finds_a_music_grab(tmp_path, monkeypatch):
    _fake_dbs(monkeypatch, tmp_path, music=["ABCDEF"])
    assert REAL_SHARED_CHECK("abcdef") is True
    assert REAL_SHARED_CHECK("123456") is False


def test_the_shared_check_finds_a_video_download(tmp_path, monkeypatch):
    _fake_dbs(monkeypatch, tmp_path, video=["Cafe01"])
    assert REAL_SHARED_CHECK("CAFE01") is True
    assert REAL_SHARED_CHECK("") is False


def test_the_shared_check_keeps_the_files_when_it_cant_tell(tmp_path, monkeypatch):
    _fake_dbs(monkeypatch, tmp_path, music_error=True)
    assert REAL_SHARED_CHECK("abcdef") is True


# ── through the monitor ──────────────────────────────────────────────────────
def test_the_clock_survives_a_restart(tmp_path, library):
    """the old clock was in memory: every restart gave a dead torrent 2 more hours"""
    rig = Rig(library, tmp_path)
    rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(30)
    rig.restart()                     # a quick restart, no real downtime
    rig.tick(10)                      # 40 min: still inside the 45
    assert rig.grabbed == ["torrent:r1"]
    rig.tick(6)                       # 46 min across the restart: given up
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    dead = rig.row("torrent:r1")
    assert dead["status"] == "failed" and "No seeds or peers" in dead["error"]


def test_downtime_never_counts_as_stuck(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(30)
    rig.down(120)                     # a power cut: two hours with nobody looking
    rig.tick(14)                      # back: about 42 min watched in all, past the start's grace
    assert rig.grabbed == ["torrent:r1"]
    rig.tick(4)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]


def test_back_from_downtime_with_peers_is_fine(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    st = rig.statuses["torrent:r1"]
    st.size = 8 * GB

    def flow(step):
        st.downloaded += int(2 * MB * 60 * step)
    rig.tick(20, flow)
    rig.down(120)
    st.seeders, st.peers = 0, 0       # the first look: the client still finding peers
    rig.tick(2)
    st.seeders, st.peers = 10, 3
    rig.tick(60, flow)
    assert rig.grabbed == ["torrent:r1"]


def test_nothing_is_given_up_in_the_first_minutes_after_a_start(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(44)
    rig.restart()
    rig.tick(8)                       # 52 min stuck, but the process just started
    assert rig.grabbed == ["torrent:r1"]
    rig.tick(4)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]


def test_a_magnet_without_metadata_is_stuck(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    _dead(rig, size=0, downloaded=4096)
    rig.tick()
    rig.tick(15)
    assert rig.grabbed == ["torrent:r1"]
    # protocol noise ticks the byte counter: it's not progress
    rig.statuses["torrent:r1"].downloaded = 9000
    rig.tick(5)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    assert "No metadata after 20 min" in rig.row("torrent:r1")["error"]


def test_a_trickle_does_not_reset_the_clock_and_keeps_its_files(tmp_path, library):
    """any 0.1% move used to reset the clock: a nearly dead torrent never stalled"""
    rig = Rig(library, tmp_path)
    rig.wish()
    st = rig.statuses["torrent:r1"]

    def trickle(step):                # ~0.7 KB/s, always moving
        st.downloaded += int(40 * 1024 * step)
        st.progress = st.downloaded / st.size
    rig.tick(44, trickle)
    assert rig.grabbed == ["torrent:r1"]
    rig.tick(2, trickle)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    assert "Under 1 KB/s on average" in rig.row("torrent:r1")["error"]
    # slow isn't broken: the partial data stays
    assert ("torrent:r1", False) in rig.removed


def test_a_moving_torrent_is_never_stuck(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    st = rig.statuses["torrent:r1"]
    st.seeders = st.peers = 0         # aria2-like: no peer counts at all

    def flow(step):                   # ~17 KB/s
        st.downloaded += int(1 * MB * step)
        st.progress = st.downloaded / st.size
    rig.tick(90, flow)
    assert rig.grabbed == ["torrent:r1"]


def test_a_big_slow_torrent_with_peers_is_never_given_up(tmp_path, library):
    """40 GB at 100 KB/s, and a 300 GB set pack at 1 MB/s, even with an ETA cap"""
    library.settings.update({"stall_max_eta_days": 3})
    rig = Rig(library, tmp_path)
    rig.wish()
    st = rig.statuses["torrent:r1"]
    st.size = 40 * GB

    def flow(step):
        st.downloaded += int(100 * 1024 * 60 * step)
    rig.tick(180, flow)
    assert rig.grabbed == ["torrent:r1"]


def test_the_eta_cap_is_off_by_default_and_never_for_a_set_pack(tmp_path, library):
    assert library.settings.stall_rules().max_eta_days == 0
    row = {"progress_at": NOW - 3000, "progress_mark": 0, "clock_unit": "bytes",
           "last_checked_at": NOW - 3, "is_set_pack": 1}
    rd = stall.Reading(bytes_done=2 * 1024 * 3000, size=300 * 10**9, seeders=0, peers=0)
    assert stall.judge_torrent(row, rd, stall.StallRules(max_eta_days=3), NOW).kind is None
    row["is_set_pack"] = 0
    v = stall.judge_torrent(row, rd, stall.StallRules(max_eta_days=3), NOW)
    assert v.kind == "too_long" and v.give_up and v.keep_files


def test_the_clients_stalled_state_alone_is_not_stuck(tmp_path, library):
    """an unknown qBittorrent state reads as 'stalled': with peers and bytes
    coming in it's a working download"""
    rig = Rig(library, tmp_path)
    rig.wish()
    st = rig.statuses["torrent:r1"]
    st.state = "stalled"

    def flow(step):
        st.downloaded += int(2 * MB * step)
    rig.tick(90, flow)
    assert rig.grabbed == ["torrent:r1"]
    st.seeders = st.peers = 0
    rig.tick(46)
    assert "Stalled in the download client with no seeds or peers" in rig.row("torrent:r1")["error"]


def test_queued_and_paused_hold_the_clock(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    _dead(rig, state="queued")
    rig.tick()
    rig.tick(60)
    rig.statuses["torrent:r1"] = _status(paused=True, seeders=0, peers=0)
    rig.tick(60)
    assert rig.grabbed == ["torrent:r1"]
    assert rig.active()["stuck_kind"] == "paused"


def test_a_stalled_release_is_removed_blocklisted_and_never_grabbed_again(tmp_path, library):
    rig = Rig(library, tmp_path)
    w, _ = rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(46)
    # out of the client with its data (only SoulSync's games side had it)
    assert ("torrent:r1", True) in rig.removed
    assert rig.row("torrent:r1")["blocklisted"] == 1
    assert "torrent:r1" in rig.db.failed_refs_for_game(rig.game_id)
    # a fresh search (cleared list, new wish run) skips it
    rig.db.clear_failed_downloads()
    for d in rig.db.list_downloads():
        rig.db.update_download(d["id"], {"status": "cancelled"})
    rig.db.update_wishlist_item(w["id"], {"status": "wanted"})
    rig.grabbed.clear()
    again = rig.acq.search_and_grab(w["id"])
    assert again["download"]["ref_key"] != "torrent:r1"
    assert "torrent:r1" not in rig.grabbed
    # clearing the list keeps the blocklist (the row is only hidden)
    assert "torrent:r1" in rig.db.failed_refs_for_game(rig.game_id)


def test_allow_a_release_again(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(46)
    dead = rig.row("torrent:r1")
    assert rig.library.allow_release_again(dead["id"]) is True
    assert "torrent:r1" not in rig.db.failed_refs_for_game(rig.game_id)
    _dead(rig, "torrent:r2")
    rig.tick(46)
    assert rig.library.clear_game_blocklist(rig.game_id) == 1
    assert not {"torrent:r1", "torrent:r2"} & rig.db.failed_refs_for_game(rig.game_id)


def test_an_adopted_torrent_keeps_its_files(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    rig.db.update_download(dl["id"], {"adopted": 1})
    _dead(rig)
    rig.tick()
    rig.tick(46)
    assert ("torrent:r1", False) in rig.removed


def test_a_torrent_another_download_uses_keeps_its_files(tmp_path, library):
    """a shared set, or the same release for two wishes: its data is theirs too"""
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    other = next(g for g in rig.db.list_games() if g["name"] != BETA)
    rig.db.create_download({"game_id": other["id"], "system_code": "snes", "source": "torrent",
                            "release_title": "set", "client_ref": "TORRENT:R1",
                            "status": "completed", "seeding_status": "seeding"})
    _dead(rig)
    rig.tick()
    rig.tick(46)
    assert ("torrent:r1", False) in rig.removed


def test_a_torrent_music_or_video_has_keeps_its_files(tmp_path, library):
    asked: list[str] = []
    rig = Rig(library, tmp_path, shared=lambda ref: asked.append(ref) or True)
    rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(46)
    assert asked == ["torrent:r1"] and ("torrent:r1", False) in rig.removed


def test_the_default_grabber_adopts_a_torrent_the_client_already_has(monkeypatch):
    import core.games.acquisition as acq_mod
    import core.torrent_clients as tc
    import core.torrent_clients.base as base

    seen: dict = {}
    adapter = SimpleNamespace(is_configured=lambda: True)
    monkeypatch.setattr(tc, "get_active_adapter", lambda: adapter)

    async def smart(adapter, url, **kw):
        seen.update(kw)
        return base.AdoptedRef("abc")
    monkeypatch.setattr(base, "add_torrent_smart", smart)
    import core.settings as settings_mod
    monkeypatch.setattr(settings_mod.config_manager, "get", lambda key, default=None: default)
    res = acq_mod.default_torrent_grabber(_cand(1))
    assert seen.get("adopt_existing") is True
    assert res["adopted"] is True


def test_the_attempt_cap_counts_per_wish(tmp_path, library):
    import core.games.acquisition as acq_mod

    rig = Rig(library, tmp_path, n_cands=8)
    library.settings.update({"stall_max_attempts": 3})
    fired: list = []
    orig = acq_mod.game_events.publish
    acq_mod.game_events.publish = lambda name, payload: fired.append(name)
    try:
        w, _ = rig.wish()
        _dead(rig)
        rig.tick()
        rig.tick(46)                  # r1 stalls, r2 grabbed
        _dead(rig, "torrent:r2")
        rig.tick(46)                  # r2 stalls, r3 grabbed
        # a new search starts a new chain: the wish's count carries on
        rig.acq.cancel_download(rig.active()["id"])
        rig.db.update_wishlist_item(w["id"], {"status": "wanted"})
        again = rig.acq.search_and_grab(w["id"])
        ref = again["download"]["ref_key"]
        _dead(rig, ref)
        rig.tick(46)                  # the third stuck release for the wish
        assert not any(d["status"] in ("queued", "downloading") for d in rig.db.list_downloads())
        wish = rig.db.get_wishlist_item(w["id"])
        assert wish["status"] == "not_found"
        assert wish["last_result"].startswith("Waiting for a new release: tried 3 releases")
        assert fired.count("games_download_failed") == 1
        # the next search starts the count again and only grabs untried releases
        rig.db.update_wishlist_item(w["id"], {"status": "wanted"})
        nxt = rig.acq.search_and_grab(w["id"])["download"]["ref_key"]
        assert nxt not in {"torrent:r1", "torrent:r2", ref}
        _dead(rig, nxt)
        rig.tick(46)
        assert rig.active()["ref_key"] not in {"torrent:r1", "torrent:r2", ref, nxt}
    finally:
        acq_mod.game_events.publish = orig


def test_nothing_left_sends_the_wish_back(tmp_path, library):
    rig = Rig(library, tmp_path, n_cands=1)
    w, _ = rig.wish()
    _dead(rig, size=0)
    rig.tick()
    rig.tick(21)
    wish = rig.db.get_wishlist_item(w["id"])
    assert wish["status"] == "not_found"
    assert "Waiting for a new release: tried 1 release," in wish["last_result"]
    assert "No metadata" in wish["last_result"]


def test_at_most_three_are_given_up_a_minute(tmp_path, library):
    """the poll runs every 3 s: a per-poll cap let the end of a grace clear
    the whole list within seconds"""
    rig = Rig(library, tmp_path)
    rig.restart()
    ids = []
    for n in range(5):
        ref = f"torrent:x{n}"
        _dead(rig, ref)
        ids.append(rig.db.create_download({
            "game_id": rig.game_id, "system_code": "snes", "source": "torrent",
            "release_title": f"x{n}", "client_ref": ref, "ref_key": ref, "status": "downloading",
        })["id"])
    rig.tick()
    rig.tick(44)
    assert all(rig.db.get_download(i)["status"] == "downloading" for i in ids)
    rig.now += 60
    rig.acq.poll_active_downloads()
    assert sum(rig.db.get_download(i)["status"] == "failed" for i in ids) == 3
    for _ in range(19):               # the next minute of 3 s polls: nothing more
        rig.now += 3
        rig.acq.poll_active_downloads()
    assert sum(rig.db.get_download(i)["status"] == "failed" for i in ids) == 3
    rig.now += 3
    rig.acq.poll_active_downloads()
    assert sum(rig.db.get_download(i)["status"] == "failed" for i in ids) == 5


def test_the_hour_after_the_upgrade_gives_nothing_up(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.db.set_setting("stall_grace_until", str(rig.now + 3600))
    rig.restart()
    rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(58)
    assert rig.grabbed == ["torrent:r1"]
    rig.tick(4)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]


def test_the_upgrade_adds_the_columns_and_the_grace(tmp_path):
    import sqlite3

    from database.games_database import GamesDatabase

    path = tmp_path / "old.db"
    GamesDatabase(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    new = ("progress_at", "progress_mark", "stuck_since", "stuck_kind", "stall_snoozed_until",
           "blocklisted", "attempt", "last_checked_at", "clock_unit")
    # back to a v15 database: game_downloads without the new columns
    keep = [r[1] for r in conn.execute("PRAGMA table_info(game_downloads)") if r[1] not in new]
    conn.execute(f"CREATE TABLE gd_old AS SELECT {', '.join(keep)} FROM game_downloads")
    conn.execute("DROP TABLE game_downloads")
    conn.execute("ALTER TABLE gd_old RENAME TO game_downloads")
    conn.execute("ALTER TABLE game_wishlist DROP COLUMN stall_floor_id")
    conn.execute("DELETE FROM game_settings WHERE key = 'stall_grace_until'")
    before = time.time()
    GamesDatabase._run_data_migrations(conn, 15)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(game_downloads)")}
    assert set(new) <= cols
    assert "stall_floor_id" in {r[1] for r in conn.execute("PRAGMA table_info(game_wishlist)")}
    grace = float(conn.execute("SELECT value FROM game_settings WHERE key = 'stall_grace_until'")
                  .fetchone()[0])
    assert before + 3500 < grace < time.time() + 3700
    # run again (every start): no new grace
    conn.execute("UPDATE game_settings SET value = '1' WHERE key = 'stall_grace_until'")
    GamesDatabase._run_data_migrations(conn, 16)
    assert conn.execute("SELECT value FROM game_settings WHERE key = 'stall_grace_until'").fetchone()[0] == "1"
    conn.close()


def test_usenet_and_soulseek_backfill_moving_fast(tmp_path, library):
    """rows from before the clock, older than their limit: never all given up at once"""
    rig = Rig(library, tmp_path)
    usenet = {"progress": 10.0}
    transfers = [{"id": "t1", "username": "peer", "filename": "Beta.sfc", "state": "InProgress",
                  "size": 1000, "transferred": 100, "speed": 50}]
    acq = GamesAcquisition(
        rig.db, library.settings,
        usenet_status_fn=lambda ref, cid=None: SimpleNamespace(state="downloading",
                                                              progress=usenet["progress"]),
        soulseek_list_fn=lambda: transfers,
        soulseek_canceller=lambda u, f: True,
    )
    acq._clock = lambda: rig.now
    old = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(rig.now - 4 * 3600))
    u = rig.db.create_download({"game_id": rig.game_id, "system_code": "snes", "source": "usenet",
                                "release_title": "u", "client_ref": "nzb1", "status": "downloading"})
    s = rig.db.create_download({"game_id": rig.game_id, "system_code": "snes", "source": "soulseek",
                                "release_title": "s", "username": "peer", "filename": "Beta.sfc",
                                "status": "downloading"})
    with rig.db.connect() as conn:
        conn.execute("UPDATE game_downloads SET created_at = ?", (old,))
        conn.commit()
    for _ in range(40):
        rig.now += 60
        usenet["progress"] += 1
        transfers[0]["transferred"] += 10
        acq.poll_active_downloads()
    assert rig.db.get_download(u["id"])["status"] == "downloading"
    assert rig.db.get_download(s["id"])["status"] == "downloading"


def test_a_dead_magnet_from_before_is_judged_from_when_it_was_added(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    with rig.db.connect() as conn:
        conn.execute("UPDATE game_downloads SET progress_at = NULL, clock_unit = NULL WHERE id = ?",
                     (dl["id"],))
        conn.commit()
    rig.restart()
    _dead(rig, size=0, added_on=rig.now - 3 * 3600)
    rig.tick()
    rig.tick(8)
    assert rig.grabbed == ["torrent:r1"]     # the start's grace
    rig.tick(4)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    assert "No metadata after 19" in rig.row("torrent:r1")["error"]


def test_a_healthy_old_download_survives_the_upgrade(tmp_path, library):
    # a 10 KB/s floor: averaged over its 14 days it reads as 3 KB/s
    library.settings.update({"stall_min_kbps": 10})
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    with rig.db.connect() as conn:
        conn.execute("UPDATE game_downloads SET progress_at = NULL, clock_unit = NULL, "
                     "created_at = '2026-01-01 00:00:00' WHERE id = ?", (dl["id"],))
        conn.commit()
    rig.restart()
    st = rig.statuses["torrent:r1"]
    st.size, st.downloaded, st.seeders, st.peers = 40 * GB, 4 * GB, 50, 20
    st.added_on = rig.now - 14 * 86400

    def flow(step):
        st.downloaded += int(5 * MB * 60 * step)
    rig.tick(90, flow)
    assert rig.grabbed == ["torrent:r1"] and rig.removed == []


def test_keep_waiting_snoozes_the_clock(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(40)
    rig.acq.keep_waiting(dl["id"], 2)
    rig.tick(60)                      # 100 min stuck, inside the snooze
    assert rig.grabbed == ["torrent:r1"]
    note = stall.describe(rig.active(), stall.StallRules(), rig.now)
    assert note["snoozed"] and "keeping it another" in note["text"]
    rig.tick(62)                      # snooze over: a fresh 45 starts at its end
    assert rig.grabbed == ["torrent:r1"]
    rig.tick(44)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]


def test_try_another_release_now_keeps_the_files_unless_asked(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    res = rig.acq.try_another_release(dl["id"])
    assert res["retry"]["outcome"] == "grabbed"
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    old = rig.row("torrent:r1")
    assert old["status"] == "failed" and old["blocklisted"] == 1
    assert ("torrent:r1", False) in rig.removed
    assert rig.active()["attempt"] == 2
    rig.acq.try_another_release(rig.active()["id"], delete_files=True)
    assert ("torrent:r2", True) in rig.removed


def test_the_monitor_never_brings_back_a_download_a_route_just_failed(tmp_path, library):
    """the poll read the client, the route failed the row, then the poll's
    write flipped it back to downloading: a zombie grabbed twice"""
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    real = rig.statuses.get

    def status(ref, cid=None):
        st = real(ref)
        if ref == "torrent:r1":
            rig.acq.try_another_release(dl["id"])   # the route, mid-poll
        return st
    rig.acq._torrent_status_fn = status
    rig.tick()
    assert rig.db.get_download(dl["id"])["status"] == "failed"
    rig.acq._torrent_status_fn = lambda ref, cid=None: real(ref)
    rig.tick(4)
    assert rig.db.get_download(dl["id"])["status"] == "failed"
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    # and a second give-up of the same row does nothing
    assert rig.acq._give_up_stalled(rig.db.get_download(dl["id"]), "again")["outcome"] == "active"
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]


def test_a_fresh_download_reads_plainly(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    _dead(rig, size=0, added_on=rig.now - 60)
    rig.tick()
    rig.tick(5)
    assert rig.grabbed == ["torrent:r1"]
    note = stall.describe(rig.active(), stall.StallRules(), rig.now)
    assert note["text"] == "No metadata for 5 min, trying another release in 15 min"


def test_the_stall_settings_round_trip(tmp_path, library):
    s = library.settings
    assert s.stall_settings() == {"stall_metadata_minutes": 20, "stall_dead_minutes": 45,
                                  "stall_min_kbps": 1.0, "stall_max_eta_days": 0.0,
                                  "stall_max_attempts": 5}
    s.update({"stall_dead_minutes": "90", "stall_max_attempts": -3, "stall_min_kbps": "junk"})
    rules = s.stall_rules()
    assert rules.dead_min == 90 and rules.max_attempts == 0 and rules.min_kbps == 1.0
    assert s.acquisition_settings()["stall_dead_minutes"] == 90


def test_a_zero_limit_turns_a_rule_off(tmp_path, library):
    rig = Rig(library, tmp_path)
    library.settings.update({"stall_dead_minutes": 0})
    rig.wish()
    _dead(rig)
    rig.tick()
    rig.tick(120)
    assert rig.grabbed == ["torrent:r1"]


def test_the_routes(tmp_path, library, monkeypatch):
    from flask import Flask

    import api.games as gamesapi
    import core.games.download_monitor as monitor
    from api.games.downloads import public_download
    from tests.games.test_games_p2_routes import _complete_setup

    # no background monitor thread in a test
    monkeypatch.setattr(monitor, "ensure_started", lambda **kw: None)
    rig = Rig(library, tmp_path)
    lib = GamesLibrary(str(library.db.database_path), art_cache_dir=tmp_path / "art")
    lib._acquisition = rig.acq
    gamesapi._games_library = lib
    try:
        app = Flask(__name__)
        app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
        c = app.test_client()
        _complete_setup(c, tmp_path)
        assert c.post("/api/games/settings", json={"stall_dead_minutes": 30}).status_code == 200
        assert c.get("/api/games/setup").get_json()["acquisition"]["stall_dead_minutes"] == 30
        _, dl = rig.wish()
        _dead(rig)
        rig.tick()
        rig.tick(20)
        out = public_download(rig.active(), lib.settings.stall_rules(), now=rig.now)
        assert out["stall"]["text"] == "No peers for 20 min, trying another release in 10 min"
        listed = c.get("/api/games/downloads").get_json()["downloads"]
        assert next(d for d in listed if d["id"] == dl["id"])["stall"]["kind"] == "no_peers"
        kept = c.post(f"/api/games/downloads/{dl['id']}/keep-waiting", json={"hours": 1}).get_json()
        assert kept["download"]["stall"]["snoozed"] is True
        assert c.post("/api/games/downloads/999999/keep-waiting", json={}).status_code == 404
        res = c.post(f"/api/games/downloads/{dl['id']}/retry", json={}).get_json()
        assert res["outcome"] == "retrying"
        assert rig.grabbed == ["torrent:r1", "torrent:r2"]
        assert ("torrent:r1", False) in rig.removed       # kept unless asked
        row = rig.db.get_download(dl["id"])
        assert row["blocklisted"] == 1
        assert public_download(row, now=rig.now)["stall"]["text"] == "Stalled, tried 1 release"
        nxt = rig.active()
        c.post(f"/api/games/downloads/{nxt['id']}/retry", json={"delete_files": True})
        assert ("torrent:r2", True) in rig.removed
        c.post("/api/games/downloads/clear-failed", json={})
        blocked = c.get(f"/api/games/downloads/blocklist?game_id={rig.game_id}").get_json()
        assert {r["id"] for r in blocked["releases"]} == {dl["id"], nxt["id"]}
        assert all(r["skipped_by_user"] for r in blocked["releases"])
        assert c.get("/api/games/downloads/blocklist?game_id=x").status_code == 400
        assert c.post(f"/api/games/downloads/{dl['id']}/allow-again").get_json()["allowed"] is True
        assert "torrent:r1" not in rig.db.failed_refs_for_game(rig.game_id)
        cleared = c.post("/api/games/downloads/blocklist/clear", json={"game_id": rig.game_id})
        assert cleared.get_json()["cleared"] == 1
        assert c.post("/api/games/downloads/blocklist/clear", json={}).status_code == 400
    finally:
        gamesapi._games_library = None
