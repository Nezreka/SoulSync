"""stuck game downloads: a clock on the row that survives a restart, torrents
judged on metadata, peers, the client's own stalled state and their average
speed, the stalled release blocklisted, the next one tried, an attempt cap,
back to the wishlist, keep waiting, and the backfill of downloads that were
already stuck (Boulder: "many torrent downloads are stuck but it seems to wait
forever and not try another option")."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from core.games import stall
from core.games.acquisition import GamesAcquisition
from core.games.search import GameSearchCandidate
from core.games.service import GamesLibrary

MB = 1024 * 1024
BETA = "Beta Saga (Europe) (Rev 1)"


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

    def __init__(self, library: GamesLibrary, tmp_path: Path, n_cands: int = 4):
        library.settings.update({"library_folder": str(tmp_path / "library")})
        self.library = library
        self.db = library.db
        self.statuses: dict[str, SimpleNamespace] = {}
        self.removed: list[tuple[str, bool]] = []
        self.grabbed: list[str] = []
        self.now = time.time()
        cands = [_cand(i) for i in range(1, n_cands + 1)]
        self.acq = self._make(cands)
        beta = next(g for g in self.db.list_games() if g["name"] == BETA)
        self.game_id = beta["id"]
        self.cands = cands

    def _make(self, cands):
        acq = GamesAcquisition(
            self.db, self.library.settings,
            prowlarr_searcher=lambda q, s, sources=None: (list(cands), []),
            soulseek_searcher=lambda q, s: ([], []),
            torrent_grabber=self._grab,
            torrent_status_fn=lambda ref, cid=None: self.statuses.get(ref),
            torrent_remover=lambda ref, delete_files, client_id=None: (
                self.removed.append((ref, delete_files)) or True),
        )
        acq._clock = lambda: self.now
        return acq

    def _grab(self, cand):
        self.grabbed.append(cand.ref_key)
        self.statuses[cand.ref_key] = _status()
        return {"ok": True, "client_ref": cand.ref_key, "client_id": "qb"}

    def restart(self):
        """a new process: nothing in memory carries over"""
        self.acq = self._make(self.cands)

    def wish(self):
        w = self.acq.add_wishlist_item(self.game_id)
        res = self.acq.search_and_grab(w["id"])
        assert res["outcome"] == "grabbed"
        return w, res["download"]

    def tick(self, minutes: float = 0):
        self.now += minutes * 60
        return self.acq.poll_active_downloads()

    def row(self, ref: str) -> dict:
        return next(d for d in self.db.list_downloads() if d["ref_key"] == ref)

    def active(self) -> dict:
        return next(d for d in self.db.list_downloads() if d["status"] in ("queued", "downloading"))


def test_the_clock_survives_a_restart(tmp_path, library):
    """the old clock was in memory: every restart gave a dead torrent 2 more hours"""
    rig = Rig(library, tmp_path)
    rig.wish()
    rig.statuses["torrent:r1"] = _status(seeders=0, peers=0)
    rig.tick()
    rig.tick(30)
    assert rig.grabbed == ["torrent:r1"]
    rig.restart()
    rig.tick(10)                      # 40 min: still inside the 45
    assert rig.grabbed == ["torrent:r1"]
    rig.restart()
    rig.tick(6)                       # 46 min across two restarts: given up
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    dead = rig.row("torrent:r1")
    assert dead["status"] == "failed" and "No seeds or peers" in dead["error"]


def test_a_magnet_without_metadata_is_stuck(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    rig.statuses["torrent:r1"] = _status(size=0, downloaded=4096, seeders=0, peers=0)
    rig.tick()
    rig.tick(15)
    assert rig.grabbed == ["torrent:r1"]
    # protocol noise ticks the byte counter: it's not progress
    rig.statuses["torrent:r1"].downloaded = 9000
    rig.tick(6)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    assert "No metadata after 21 min" in rig.row("torrent:r1")["error"]


def test_a_trickle_does_not_reset_the_clock(tmp_path, library):
    """any 0.1% move used to reset the clock: a nearly dead torrent never stalled"""
    rig = Rig(library, tmp_path)
    rig.wish()
    st = rig.statuses["torrent:r1"]
    for _ in range(8):                # 5 min ticks, 200 KB each: ~0.7 KB/s, always moving
        st.downloaded += 200 * 1024
        st.progress = st.downloaded / st.size
        rig.tick(5)
    assert rig.grabbed == ["torrent:r1"]
    st.downloaded += 200 * 1024
    rig.tick(5)                       # 45 min of a trickle: given up
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    assert "Under 1 KB/s on average" in rig.row("torrent:r1")["error"]


def test_a_moving_torrent_is_never_stuck(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    st = rig.statuses["torrent:r1"]
    st.seeders = st.peers = 0         # aria2-like: no peer counts at all
    for _ in range(20):               # 100 minutes at ~17 KB/s
        st.downloaded += 5 * MB // 10
        st.progress = st.downloaded / st.size
        rig.tick(5)
    assert rig.grabbed == ["torrent:r1"]
    assert rig.active()["stuck_since"] is None


def test_an_eta_past_the_cap_is_stuck(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    st = rig.statuses["torrent:r1"]
    st.size = 20 * 1024 * MB          # 20 GB at ~2 KB/s: months
    for _ in range(10):
        st.downloaded += 600 * 1024
        rig.tick(5)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    assert "Would take over 3 days" in rig.row("torrent:r1")["error"]


def test_the_clients_stalled_state_counts(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    rig.statuses["torrent:r1"] = _status(state="stalled")
    rig.tick()
    rig.tick(46)
    assert "Stalled in the download client" in rig.row("torrent:r1")["error"]


def test_queued_and_paused_hold_the_clock(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    rig.statuses["torrent:r1"] = _status(state="queued", seeders=0, peers=0)
    rig.tick()
    rig.tick(300)
    rig.statuses["torrent:r1"] = _status(paused=True, seeders=0, peers=0)
    rig.tick(300)
    assert rig.grabbed == ["torrent:r1"]
    assert rig.active()["stuck_kind"] == "paused"


def test_a_stalled_release_is_removed_blocklisted_and_never_grabbed_again(tmp_path, library):
    rig = Rig(library, tmp_path)
    w, _ = rig.wish()
    rig.statuses["torrent:r1"] = _status(seeders=0, peers=0)
    rig.tick()
    rig.tick(46)
    # out of the client with its data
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


def test_an_adopted_torrent_keeps_its_files(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    rig.db.update_download(dl["id"], {"adopted": 1})
    rig.statuses["torrent:r1"] = _status(seeders=0, peers=0)
    rig.tick()
    rig.tick(46)
    assert ("torrent:r1", False) in rig.removed


def test_the_attempt_cap_sends_the_wish_back(tmp_path, library):
    rig = Rig(library, tmp_path, n_cands=6)
    library.settings.update({"stall_max_attempts": 3})
    w, _ = rig.wish()
    for i in range(1, 4):
        rig.statuses[f"torrent:r{i}"] = _status(seeders=0, peers=0)
        rig.tick()
        rig.tick(46)
    assert rig.grabbed == ["torrent:r1", "torrent:r2", "torrent:r3"]
    wish = rig.db.get_wishlist_item(w["id"])
    assert wish["status"] == "not_found"
    assert wish["last_result"].startswith("Waiting for a new release: tried 3 releases")
    assert wish["last_searched_at"]
    assert not any(d["status"] in ("queued", "downloading") for d in rig.db.list_downloads())
    # the next search grabs a release not tried yet
    rig.db.update_wishlist_item(w["id"], {"status": "wanted"})
    again = rig.acq.search_and_grab(w["id"])
    assert again["download"]["ref_key"] == "torrent:r4"


def test_nothing_left_sends_the_wish_back(tmp_path, library):
    rig = Rig(library, tmp_path, n_cands=1)
    w, _ = rig.wish()
    rig.statuses["torrent:r1"] = _status(size=0, seeders=0, peers=0)
    rig.tick()
    rig.tick(21)
    wish = rig.db.get_wishlist_item(w["id"])
    assert wish["status"] == "not_found"
    assert "Waiting for a new release: tried 1 release," in wish["last_result"]
    assert "No metadata" in wish["last_result"]


def test_keep_waiting_snoozes_the_clock(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    rig.statuses["torrent:r1"] = _status(seeders=0, peers=0)
    rig.tick()
    rig.tick(40)
    rig.acq.keep_waiting(dl["id"], 2)
    rig.tick(60)                      # 100 min stuck, inside the snooze
    assert rig.grabbed == ["torrent:r1"]
    note = stall.describe(rig.active(), stall.StallRules(), rig.now)
    assert note["snoozed"] and "keeping it another" in note["text"]
    rig.tick(61)                      # snooze over: a fresh 45 starts at its end
    assert rig.grabbed == ["torrent:r1"]
    rig.tick(45)
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]


def test_try_another_release_now(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    res = rig.acq.try_another_release(dl["id"])
    assert res["retry"]["outcome"] == "grabbed"
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    old = rig.row("torrent:r1")
    assert old["status"] == "failed" and old["blocklisted"] == 1
    assert ("torrent:r1", True) in rig.removed
    assert rig.active()["attempt"] == 2


def test_backfill_judges_an_already_stuck_download_now(tmp_path, library):
    """Boulder's stuck torrents: rows from before the clock, stuck for days.
    they're judged on the next tick from the client's added-on time"""
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    # a row as the old code left it: no clock stored
    with rig.db.connect() as conn:
        conn.execute("UPDATE game_downloads SET progress_at = NULL, progress_mark = NULL, "
                     "created_at = '2026-12-10 08:00:00' WHERE id = ?", (dl["id"],))
        conn.commit()
    rig.statuses["torrent:r1"] = _status(size=500 * MB, downloaded=3 * MB, progress=0.006,
                                         seeders=0, peers=1, added_on=rig.now - 3 * 86400)
    rig.tick()
    assert rig.grabbed == ["torrent:r1", "torrent:r2"]
    assert "Under 1 KB/s on average" in rig.row("torrent:r1")["error"]


def test_backfill_without_added_on_uses_the_grab_time(tmp_path, library):
    rig = Rig(library, tmp_path)
    _, dl = rig.wish()
    with rig.db.connect() as conn:
        conn.execute("UPDATE game_downloads SET progress_at = NULL, created_at = ? WHERE id = ?",
                     (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(rig.now - 7200)), dl["id"]))
        conn.commit()
    rig.statuses["torrent:r1"] = _status(size=0, seeders=0, peers=0)
    rig.tick()
    assert "No metadata after 120 min" in rig.row("torrent:r1")["error"]


def test_a_fresh_download_is_not_backfilled_into_a_failure(tmp_path, library):
    rig = Rig(library, tmp_path)
    rig.wish()
    rig.statuses["torrent:r1"] = _status(size=0, seeders=0, peers=0, added_on=rig.now - 60)
    rig.tick()
    rig.tick(5)
    assert rig.grabbed == ["torrent:r1"]
    note = stall.describe(rig.active(), stall.StallRules(), rig.now)
    assert note["text"] == "No metadata for 5 min, trying another release in 15 min"


def test_the_stall_settings_round_trip(tmp_path, library):
    s = library.settings
    assert s.stall_settings() == {"stall_metadata_minutes": 20, "stall_dead_minutes": 45,
                                  "stall_min_kbps": 1.0, "stall_max_eta_days": 3.0,
                                  "stall_max_attempts": 5}
    s.update({"stall_dead_minutes": "90", "stall_max_attempts": -3, "stall_min_kbps": "junk"})
    rules = s.stall_rules()
    assert rules.dead_min == 90 and rules.max_attempts == 0 and rules.min_kbps == 1.0
    assert s.acquisition_settings()["stall_dead_minutes"] == 90


def test_a_zero_limit_turns_a_rule_off(tmp_path, library):
    rig = Rig(library, tmp_path)
    library.settings.update({"stall_dead_minutes": 0})
    rig.wish()
    rig.statuses["torrent:r1"] = _status(seeders=0, peers=0)
    rig.tick()
    rig.tick(600)
    assert rig.grabbed == ["torrent:r1"]


def test_the_columns_are_added_to_an_old_database(tmp_path):
    import sqlite3

    from database.games_database import GamesDatabase

    path = tmp_path / "old.db"
    GamesDatabase(path)
    conn = sqlite3.connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(game_downloads)")}
    conn.close()
    assert {"progress_at", "progress_mark", "stuck_since", "stuck_kind", "stall_snoozed_until",
            "blocklisted", "attempt"} <= cols


def test_the_api_says_it_plainly(tmp_path, library):
    from api.games.downloads import public_download

    rig = Rig(library, tmp_path)
    rig.wish()
    rig.statuses["torrent:r1"] = _status(seeders=0, peers=0)
    rig.tick()
    rig.tick(32)
    out = public_download(rig.active(), stall.StallRules(), now=rig.now)
    assert out["stall"]["text"] == "No peers for 32 min, trying another release in 13 min"
    rig.tick(14)
    failed = public_download(rig.row("torrent:r1"), stall.StallRules(), now=rig.now)
    assert failed["stall"]["text"] == "Stalled, tried 1 release"


def test_the_routes_try_another_and_keep_waiting(tmp_path, library, monkeypatch):
    from flask import Flask

    import api.games as gamesapi
    import core.games.download_monitor as monitor

    # no background monitor thread in a test
    monkeypatch.setattr(monitor, "ensure_started", lambda **kw: None)
    from tests.games.test_games_p2_routes import _complete_setup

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
        rig.statuses["torrent:r1"] = _status(seeders=0, peers=0)
        rig.tick()
        rig.now = time.time() + 20 * 60      # the route reads the real clock
        rig.tick()
        listed = c.get("/api/games/downloads").get_json()["downloads"]
        mine = next(d for d in listed if d["id"] == dl["id"])
        assert mine["stall"]["kind"] == "no_peers" and "trying another release in" in mine["stall"]["text"]
        kept = c.post(f"/api/games/downloads/{dl['id']}/keep-waiting", json={"hours": 1}).get_json()
        assert kept["download"]["stall"]["snoozed"] is True
        assert c.post("/api/games/downloads/999999/keep-waiting", json={}).status_code == 404
        res = c.post(f"/api/games/downloads/{dl['id']}/retry", json={}).get_json()
        assert res["outcome"] == "retrying"
        assert rig.grabbed == ["torrent:r1", "torrent:r2"]
        assert rig.db.get_download(dl["id"])["blocklisted"] == 1
    finally:
        gamesapi._games_library = None
