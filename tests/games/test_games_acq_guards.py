"""What stops a games wish from grabbing forever (core/games/acq_guard.py).

Dec 17: one NES Zelda wish ("Legend of Zelda, The (Europe) (Rev 1) (Virtual
Console)") made 4,263 downloads in seven hours: 103 distinct files, the same
Soulseek file grabbed up to 376 times, every other Zelda variant filed
hundreds of times, peers that rejected instantly asked again a second later,
and the wish never closed. test_the_zelda_loop_stops_within_the_budget plays
that loop against a fake slskd and proves it stops."""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import core.games.acquisition as acq_mod
from core.games import acq_guard as guard
from core.games.acquisition import GamesAcquisition, _due_for_search
from core.games.search import GameSearchCandidate as Cand
from core.games.search import evaluate_and_rank_candidates
from core.games.service import GamesLibrary

ZELDA = [
    "Legend of Zelda, The (Europe)",
    "Legend of Zelda, The (Europe) (Rev 1)",
    "Legend of Zelda, The (Europe) (Rev 1) (Virtual Console)",
    "Legend of Zelda, The (USA)",
    "Legend of Zelda, The (USA) (Rev 1)",
    "Legend of Zelda, The (USA) (Rev 1) (Animal Crossing)",
    "Legend of Zelda, The (USA) (Rev 1) (Virtual Console)",
    "Legend of Zelda, The (USA) (Zelda Collection)",
]
WANTED = "Legend of Zelda, The (Europe) (Rev 1) (Virtual Console)"


def _bytes(name: str) -> bytes:
    return (f"ROM:{name}:" * 64).encode()


def _rom(name: str) -> dict:
    data = _bytes(name)
    return {"name": name + ".nes", "size": len(data), "sha1": hashlib.sha1(data).hexdigest(),
            "md5": hashlib.md5(data).hexdigest()}


@pytest.fixture()
def nes(tmp_path):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    sid = lib.db.upsert_system("nes", "Nintendo Entertainment System", dat_source="no-intro")
    lib.db.replace_system_catalog(sid, [
        {"name": n, "region": n.split("(")[1].split(")")[0], "roms": [_rom(n)]} for n in ZELDA])
    lib.settings.update({"library_folder": str(tmp_path / "library")})
    return lib


def _gid(lib, name):
    with lib.db.connect() as conn:
        return int(conn.execute("SELECT id FROM games WHERE name = ?", (name,)).fetchone()[0])


class FakeSlskd:
    """a Soulseek that answers every search with the same files, delivers
    each grab on the next look (writing the file where slskd would), and
    whose peers in ``reject`` refuse at once, leaving "Completed, Rejected"
    in the transfer list for good"""

    def __init__(self, root: Path, files: dict[tuple[str, str], bytes | None]):
        self.dir = root / "slskd"
        self.dir.mkdir()
        self.files = files          # (user, remote path) -> bytes, or None: the peer rejects
        self.grabs: list[str] = []
        self.cancelled: list[tuple[str, str]] = []
        self.transfers: dict[tuple[str, str], dict] = {}

    def search(self, queries, system):
        return [Cand(source="soulseek", release_title=path.rsplit("\\", 1)[-1].rsplit(".", 1)[0],
                     ref_key=f"soulseek:{user}:{path}", username=user, filename=path,
                     size_bytes=4096, peer_score=5.0)
                for (user, path) in self.files], []

    def grab(self, cand):
        self.grabs.append(cand.ref_key)
        self.transfers[(cand.username, cand.filename)] = {
            "username": cand.username, "filename": cand.filename, "state": "Queued, Remotely",
            "size": 4096, "transferred": 0, "speed": 0, "requested_at": ""}
        return {"ok": True, "client_ref": f"{cand.username}:{cand.filename}", "client_id": "slskd"}

    def listing(self):
        for key, t in self.transfers.items():
            if t["state"] != "Queued, Remotely":
                continue
            data = self.files.get(key)
            if data is None:
                t["state"] = "Completed, Rejected"
                continue
            parent, name = key[1].replace("\\", "/").rsplit("/", 2)[-2:]
            dest = self.dir / parent / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            t["state"] = "Completed, Succeeded"
        return [dict(t) for t in self.transfers.values()]

    def cancel(self, user, filename):
        self.cancelled.append((user, filename))
        return True

    def leftover_files(self):
        return sorted(p.name for p in self.dir.rglob("*") if p.is_file())


def _acq(lib, slskd: FakeSlskd) -> GamesAcquisition:
    return GamesAcquisition(
        lib.db, lib.settings,
        prowlarr_searcher=lambda q, s, sources=None: ([], []),
        soulseek_searcher=slskd.search,
        soulseek_grabber=slskd.grab,
        soulseek_list_fn=slskd.listing,
        soulseek_canceller=slskd.cancel,
        slskd_download_dir=slskd.dir,
    )


@pytest.fixture()
def bell(monkeypatch):
    rung: list[tuple[str, dict]] = []
    monkeypatch.setattr(acq_mod.game_events, "publish", lambda kind, data=None: rung.append((kind, data or {})))
    return rung


def _cycle(acq, n):
    """one scheduled wishlist run, a day later each time (past any wait),
    then the monitor's polls"""
    acq.process_wishlist(now=datetime.now(timezone.utc) + timedelta(days=30 * (n + 1)))
    for _ in range(3):
        acq.poll_active_downloads()


def _loop_world(tmp_path):
    """the live loop's shape: files named their own way (so the search lets
    them through) that verify as every other edition of Zelda, peers that
    reject at once, and a Zelda II and a hack that aren't in the catalog"""
    others = [n for n in ZELDA if not guard.same_edition(n, WANTED)]
    files: dict[tuple[str, str], bytes | None] = {}
    for i, name in enumerate(others):
        files[(f"peer{i}", f"Roms\\NES\\Zelda {i}\\The Legend of Zelda.nes")] = _bytes(name)
    for i in range(3):
        files[("gtdave", f"Roms\\NES\\Revisions {i}\\The Legend of Zelda.nes")] = None
    files[("Tazzlyn", "Extra\\fds\\The Legend of Zelda Disk.nes")] = b"not in any catalog" * 40
    files[("slaglags", "Complete\\nes\\Zelda.nes")] = None
    return FakeSlskd(tmp_path, files)


def test_the_zelda_loop_stops_within_the_budget(nes, tmp_path, bell):
    slskd = _loop_world(tmp_path)
    acq = _acq(nes, slskd)
    wanted = _gid(nes, WANTED)
    wish = acq.add_wishlist_item(wanted)

    for n in range(40):
        _cycle(acq, n)

    with nes.db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT ref_key, status, game_id FROM game_downloads WHERE wishlist_id = ?", (wish["id"],))]
    # the hard budget: never more downloads than it allows, however many runs
    assert 0 < len(rows) <= guard.WISH_ATTEMPT_BUDGET
    # a file is never grabbed twice for the wish
    assert len(slskd.grabs) == len(set(slskd.grabs)) == len(rows)
    after = nes.db.get_wishlist_item(wish["id"])
    assert after["stopped_reason"] and "Stopped after" in after["stopped_reason"]
    assert after["status"] == "not_found"
    # no other variant was filed for it, and nothing was written to the library
    assert all(r["status"] in ("failed", "hash_failed") for r in rows)
    assert not any(nes.db.game_is_owned(_gid(nes, n)) for n in ZELDA)
    assert not (tmp_path / "library").exists() or not any((tmp_path / "library").rglob("*.nes"))
    # every file it downloaded and refused left slskd's folder
    assert slskd.leftover_files() == []
    # the bell rang once for the stop
    assert [k for k, _ in bell if k == "games_wish_stopped"] == ["games_wish_stopped"]
    # and the next runs leave it alone
    before = len(slskd.grabs)
    for n in range(40, 45):
        _cycle(acq, n)
    assert len(slskd.grabs) == before


def test_the_same_release_in_a_region_you_take_closes_the_wish_once(nes, tmp_path, bell):
    """Chrono Cross's rule, kept: the same edition in a region you rank is
    the game. it's filed once, the wish follows it once and closes"""
    usa_vc = "Legend of Zelda, The (USA) (Rev 1) (Virtual Console)"
    files = {(f"p{i}", f"R\\{i}\\The Legend of Zelda.nes"): _bytes(usa_vc) for i in range(4)}
    slskd = FakeSlskd(tmp_path, files)
    acq = _acq(nes, slskd)
    wish = acq.add_wishlist_item(_gid(nes, WANTED))
    for n in range(6):
        _cycle(acq, n)
    after = nes.db.get_wishlist_item(wish["id"])
    assert after["status"] == "fulfilled" and after["game_id"] == _gid(nes, usa_vc)
    assert len(slskd.grabs) == 1
    assert len(list((tmp_path / "library").rglob("*.nes"))) == 1


def test_a_rejecting_peer_is_asked_at_most_its_limit_and_never_twice_per_file(nes, tmp_path, bell):
    files = {("gtdave", f"Roms\\NES\\Set {i}\\The Legend of Zelda.nes"): None for i in range(6)}
    slskd = FakeSlskd(tmp_path, files)
    acq = _acq(nes, slskd)
    wish = acq.add_wishlist_item(_gid(nes, WANTED))
    for n in range(10):
        _cycle(acq, n)
    assert len(slskd.grabs) == len(set(slskd.grabs)) == guard.PEER_FAIL_LIMIT
    entries = nes.db.wish_blocked_entries(wish["id"])
    assert guard.peer_entry("gtdave") in entries


def test_the_wished_variant_closes_the_wish_once_and_stops_the_rest(nes, tmp_path, bell):
    files = {("good", "Roms\\NES\\Good\\The Legend of Zelda.nes"): _bytes(WANTED)}
    slskd = FakeSlskd(tmp_path, files)
    acq = _acq(nes, slskd)
    wanted = _gid(nes, WANTED)
    wish = acq.add_wishlist_item(wanted)
    # a leftover chain of the loop, still queued under another variant
    stray = nes.db.create_download({
        "wishlist_id": wish["id"], "game_id": _gid(nes, ZELDA[3]), "system_code": "nes",
        "source": "soulseek", "release_title": "stray", "ref_key": "soulseek:old:x.nes",
        "username": "old", "filename": "x.nes", "status": "queued"})
    grabbed = acq.search_and_grab(wish["id"], force=True)
    # one download per wish at a time: the stray one counts
    assert grabbed["outcome"] == "skipped" and grabbed["reason"] == "already_downloading"
    nes.db.update_download(stray["id"], {"status": "failed"})
    assert acq.search_and_grab(wish["id"], force=True)["outcome"] == "grabbed"
    stray2 = nes.db.create_download({
        "wishlist_id": wish["id"], "game_id": _gid(nes, ZELDA[3]), "system_code": "nes",
        "source": "soulseek", "release_title": "stray 2", "ref_key": "soulseek:old:y.nes",
        "username": "old", "filename": "y.nes", "status": "queued"})
    acq.poll_active_downloads()
    after = nes.db.get_wishlist_item(wish["id"])
    assert after["status"] == "fulfilled" and nes.db.game_is_owned(wanted)
    # the wish's other download was stopped, its transfer cancelled
    assert nes.db.get_download(stray2["id"])["status"] == "cancelled"
    assert ("old", "y.nes") in slskd.cancelled
    # the filed copy left slskd's folder
    assert slskd.leftover_files() == []
    # settled: nothing more is grabbed for it
    for n in range(5):
        _cycle(acq, n)
    assert len(slskd.grabs) == 1


def test_the_same_file_twice_is_never_written_again(nes, tmp_path, bell):
    files = {("a", "R\\A\\The Legend of Zelda.nes"): _bytes(WANTED)}
    slskd = FakeSlskd(tmp_path, files)
    acq = _acq(nes, slskd)
    wanted = _gid(nes, WANTED)
    wish = acq.add_wishlist_item(wanted, upgrade_policy="none")
    acq.search_and_grab(wish["id"])
    acq.poll_active_downloads()
    owned = nes.db.owned_files_for_game(wanted)
    path = Path(owned[0]["path"])
    stamp = path.stat().st_mtime_ns
    # the same bytes again under another name (a second wish's download)
    dl = nes.db.create_download({"game_id": wanted, "system_code": "nes", "source": "soulseek",
                                 "release_title": "again", "status": "downloading"})
    again = tmp_path / "again" / "zelda copy.nes"
    again.parent.mkdir()
    again.write_bytes(_bytes(WANTED))
    time.sleep(0.02)
    out = acq.verify_and_file_download(dl["id"], again)
    assert out["outcome"] == "verified_and_filed"
    assert out["filed"][0]["already_present"] is True
    assert path.stat().st_mtime_ns == stamp
    assert len(list((tmp_path / "library").rglob("*.nes"))) == 1


def test_another_edition_is_filed_only_for_its_own_wish_and_is_a_miss_here(nes, tmp_path, bell):
    usa = ZELDA[3]
    files = {("p", "R\\P\\The Legend of Zelda.nes"): _bytes(usa)}
    slskd = FakeSlskd(tmp_path, files)
    acq = _acq(nes, slskd)
    mine = acq.add_wishlist_item(_gid(nes, WANTED))
    theirs = acq.add_wishlist_item(_gid(nes, usa), monitored=False)
    acq.search_and_grab(mine["id"])
    acq.poll_active_downloads()
    # not wanted for itself (paused): never filed, a miss with its file blocked
    assert not nes.db.game_is_owned(_gid(nes, usa))
    entries = nes.db.wish_blocked_entries(mine["id"])
    assert guard.ref_entry("soulseek:p:R\\P\\The Legend of Zelda.nes") in entries
    assert guard.sha1_entry(hashlib.sha1(_bytes(usa)).hexdigest()) in entries
    assert nes.db.get_wishlist_item(mine["id"])["game_id"] == _gid(nes, WANTED)   # never wanders

    # wanted for itself: filed there, and still a miss for this wish
    nes.db.update_wishlist_item(theirs["id"], {"monitored": 1, "status": "wanted"})
    files[("q", "R\\Q\\The Legend of Zelda.nes")] = _bytes(usa)
    acq.search_and_grab(mine["id"])
    acq.poll_active_downloads()
    assert nes.db.game_is_owned(_gid(nes, usa))
    assert nes.db.get_wishlist_item(theirs["id"])["status"] == "fulfilled"
    mine_after = nes.db.get_wishlist_item(mine["id"])
    assert mine_after["status"] != "fulfilled" and mine_after["game_id"] == _gid(nes, WANTED)
    assert guard.ref_entry("soulseek:q:R\\Q\\The Legend of Zelda.nes") in nes.db.wish_blocked_entries(mine["id"])


def test_the_breaker_pauses_everything_and_rings_the_bell(nes, tmp_path, bell, monkeypatch):
    monkeypatch.setattr(guard, "BREAKER_MAX_GRABS", 3)
    files = {(f"u{i}", f"R\\{i}\\The Legend of Zelda.nes"): None for i in range(8)}
    slskd = FakeSlskd(tmp_path, files)
    acq = _acq(nes, slskd)
    wishes = [acq.add_wishlist_item(_gid(nes, n)) for n in ZELDA[:5]]
    acq.process_wishlist()
    for _ in range(3):
        acq.poll_active_downloads()
    assert len(slskd.grabs) == 3
    assert guard.breaker_state(nes.db) is not None
    assert [k for k, _ in bell if k == "games_downloads_paused"] == ["games_downloads_paused"]
    # paused: no run, no retry, no search grabs anything
    summary = acq.process_wishlist(now=datetime.now(timezone.utc) + timedelta(days=9))
    assert summary.get("paused")
    assert acq.search_and_grab(wishes[4]["id"], force=True)["outcome"] == "skipped"
    assert len(slskd.grabs) == 3
    acq.resume_downloads()
    assert guard.breaker_state(nes.db) is None


def test_a_stale_rejected_transfer_does_not_fail_a_new_download(nes, tmp_path, bell):
    slskd = FakeSlskd(tmp_path, {})
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new = (datetime.now(timezone.utc) + timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%S.1234567Z")
    acq = GamesAcquisition(
        nes.db, nes.settings, slskd_download_dir=slskd.dir,
        soulseek_list_fn=lambda: [
            {"username": "u", "filename": "R\\Z.nes", "state": "Completed, Rejected", "size": 1,
             "transferred": 0, "speed": 0, "requested_at": old},
            {"username": "u", "filename": "R\\Z.nes", "state": "Queued, Remotely", "size": 1,
             "transferred": 0, "speed": 0, "requested_at": new},
        ])
    dl = nes.db.create_download({"game_id": _gid(nes, WANTED), "system_code": "nes", "source": "soulseek",
                                 "release_title": "Z", "username": "u", "filename": "R\\Z.nes",
                                 "ref_key": "soulseek:u:R\\Z.nes", "status": "queued"})
    acq.poll_active_downloads()
    assert nes.db.get_download(dl["id"])["status"] == "queued"
    # only the old one there: not this download's either, so it waits
    acq._soulseek_list_fn = lambda: [
        {"username": "u", "filename": "R\\Z.nes", "state": "Completed, Rejected", "size": 1,
         "transferred": 0, "speed": 0, "requested_at": old}]
    acq.poll_active_downloads()
    assert nes.db.get_download(dl["id"])["status"] == "queued"


def test_cleanup_only_removes_the_downloads_own_file(nes, tmp_path):
    slskd = FakeSlskd(tmp_path, {})
    acq = _acq(nes, slskd)
    mine = slskd.dir / "Zelda" / "z.nes"
    mine.parent.mkdir()
    mine.write_bytes(b"x")
    older = slskd.dir / "Music" / "song.flac"
    older.parent.mkdir()
    older.write_bytes(b"y")
    ancient = time.time() - 3 * 86400
    os.utime(older, (ancient, ancient))
    outside = tmp_path / "outside.nes"
    outside.write_bytes(b"z")
    dl = nes.db.create_download({"game_id": _gid(nes, WANTED), "system_code": "nes", "source": "soulseek",
                                 "release_title": "z", "username": "u", "filename": "Zelda\\z.nes",
                                 "status": "failed"})
    assert acq._cleanup_client_file(dl, outside) is False and outside.exists()
    assert acq._cleanup_client_file(dl, older) is False and older.exists()   # older than the download
    assert acq._cleanup_client_file({**dl, "source": "torrent"}, mine) is False and mine.exists()
    assert acq._cleanup_client_file(dl, mine) is True and not mine.exists()
    assert not (slskd.dir / "Zelda").exists()   # its emptied folder went too
    assert (slskd.dir / "Music").exists()


def test_a_wish_nothing_turns_up_for_waits_longer_each_time(nes, tmp_path):
    now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)

    def item(misses, hours_ago, age_days=30):
        return {"search_misses": misses,
                "last_searched_at": (now - timedelta(hours=hours_ago)).isoformat(),
                "added_at": (now - timedelta(days=age_days)).isoformat()}

    assert _due_for_search(item(0, 25), now)
    assert _due_for_search(item(2, 25), now)
    assert guard.miss_delay_hours(6) == 16
    assert _due_for_search(item(6, 25), now)        # 16h is inside the daily floor
    assert not _due_for_search(item(7, 30), now)    # 32h
    assert _due_for_search(item(7, 33), now)
    assert not _due_for_search(item(10, 150), now)  # a week
    assert guard.miss_delay_hours(40) == guard.MAX_DELAY_HOURS

    # a not-found upgrade waits too (an ISO-to-CHD upgrade was searched hourly, twice)
    slskd = FakeSlskd(tmp_path, {})
    acq = _acq(nes, slskd)
    wish = acq.add_wishlist_item(_gid(nes, WANTED))
    calls = []
    acq._soulseek_searcher = lambda q, s: calls.append(1) or ([], [])
    acq.process_wishlist()
    assert len(calls) == 1
    w = nes.db.get_wishlist_item(wish["id"])
    assert w["status"] == "not_found" and w["search_misses"] == 1
    monkey_upgrade = acq.upgrade_reason_for_game
    acq.upgrade_reason_for_game = lambda gid, upgrade_policy="": "iso_to_chd"
    try:
        acq.process_wishlist()
    finally:
        acq.upgrade_reason_for_game = monkey_upgrade
    assert len(calls) == 1


def test_overlapping_wishlist_runs_do_not_search_twice(nes, tmp_path):
    slskd = FakeSlskd(tmp_path, {})
    acq = _acq(nes, slskd)
    acq.add_wishlist_item(_gid(nes, WANTED))
    assert acq_mod._WISHLIST_RUN_LOCK.acquire(blocking=False)
    try:
        assert acq.process_wishlist().get("busy") is True
    finally:
        acq_mod._WISHLIST_RUN_LOCK.release()


def test_reset_gives_a_stopped_wish_a_fresh_budget(nes, tmp_path, bell):
    slskd = _loop_world(tmp_path)
    acq = _acq(nes, slskd)
    wish = acq.add_wishlist_item(_gid(nes, WANTED))
    for n in range(20):
        _cycle(acq, n)
    assert nes.db.get_wishlist_item(wish["id"])["stopped_reason"]
    assert nes.db.wish_blocklist(wish["id"])
    acq.reset_wish(wish["id"])
    w = nes.db.get_wishlist_item(wish["id"])
    assert (w["stopped_reason"], w["grab_count"], w["status"]) == (None, 0, "wanted")
    assert nes.db.wish_blocklist(wish["id"])          # the blocklist stays unless asked
    acq.reset_wish(wish["id"], clear_blocklist=True)
    assert nes.db.wish_blocklist(wish["id"]) == []


# ── search: the variant and the platform ────────────────────────────────
def _names(names, game=WANTED, system="nes", prefs=("USA", "World", "Europe", "Japan")):
    cands = [Cand(source="soulseek", ref_key=str(i), release_title=n.rsplit("\\", 1)[-1].rsplit(".", 1)[0],
                  filename=n, username="u", size_bytes=131088) for i, n in enumerate(names)]
    out = evaluate_and_rank_candidates(cands, game_name=game, system_code=system, game_region="Europe",
                                       region_preferences=list(prefs))
    return {c.filename.rsplit("\\", 1)[-1]: (c.accepted, c.reject_reason) for c in out}, out


def test_a_wish_for_one_variant_refuses_the_other_editions():
    verdicts, ranked = _names([
        "roms\\nes\\Legend of Zelda, The (USA) (GameCube Edition).nes",
        "roms\\nes\\Legend of Zelda, The (USA) (Rev A).zip",
        "share\\roms\\nes\\Legend of Zelda, The (USA) (Rev 1).nes",
        "Revisions\\Europe\\Legend of Zelda, The (Europe).nes",
        "fds\\Link no Bouken - The Legend of Zelda 2 (Japan) (Rev 1).zip",
        "NES North America ROMs\\The Legend of Zelda [Relocalized] (North America).nes",
        "x\\Legend of Zelda, The (USA) (Rev 1) (Virtual Console).nes",
        "x\\Legend of Zelda, The (Europe) (Rev 1) (Virtual Console).nes",
    ])
    for refused in ("Legend of Zelda, The (USA) (GameCube Edition).nes", "Legend of Zelda, The (USA) (Rev A).zip",
                    "Legend of Zelda, The (USA) (Rev 1).nes", "Legend of Zelda, The (Europe).nes"):
        ok, why = verdicts[refused]
        assert not ok and why.startswith("another edition of the game"), refused
    assert not verdicts["Link no Bouken - The Legend of Zelda 2 (Japan) (Rev 1).zip"][0]
    assert not verdicts["The Legend of Zelda [Relocalized] (North America).nes"][0]
    # the same release in a region you take stays: your region order ranks them
    accepted = [c.filename.rsplit("\\", 1)[-1] for c in ranked if c.accepted]
    assert accepted[:2] == ["Legend of Zelda, The (USA) (Rev 1) (Virtual Console).nes",
                            "Legend of Zelda, The (Europe) (Rev 1) (Virtual Console).nes"]
    # a region you don't take is refused
    verdicts, _ = _names(["x\\Legend of Zelda, The (USA) (Rev 1) (Virtual Console).nes"], prefs=("Europe",))
    assert verdicts["Legend of Zelda, The (USA) (Rev 1) (Virtual Console).nes"][1].startswith("another region")


@pytest.mark.parametrize("title", [
    "Final Fantasy X HD Remaster PC game with JAP voice ^^nosTEAM^^",
    "Grand Theft Auto IV Complete Edition v.1.0.7.0/1.1.2.0 NEW!!!",
    "Grand Theft Auto IV Complete Edition v1 2 0 59-Razor1911",
    "Grand Theft Auto IV Complete Edition [FitGirl Repack]",
    "Grand Theft Auto IV Complete Edition-CODEX",
    "Grand Theft Auto IV Complete Edition GOG",
    "Final Fantasy X HD Remaster PC",
    "Final Fantasy X HD Remaster Setup.exe",
])
def test_pc_releases_are_never_taken_for_a_ps3_wish(title):
    game = "Final Fantasy X HD Remaster" if "Fantasy" in title else "Grand Theft Auto IV: Complete Edition"
    out = evaluate_and_rank_candidates([Cand(source="torrent", ref_key="r", release_title=title,
                                             size_bytes=8_000_000_000)], game_name=game, system_code="ps3")
    assert not out[0].accepted


def test_a_ps3_wish_needs_a_ps3_marker_or_the_redump_name():
    def verdict(title, game="Final Fantasy X HD Remaster"):
        return evaluate_and_rank_candidates([Cand(source="torrent", ref_key="r", release_title=title,
                                                  size_bytes=8_000_000_000)], game_name=game,
                                            system_code="ps3")[0]
    assert verdict("Final.Fantasy.X.X-2.HD.Remaster.PS3-DUPLEX").accepted
    assert verdict("Final Fantasy X HD Remaster [BLUS31211]").accepted
    assert verdict("Final Fantasy X HD Remaster (USA)").accepted              # the Redump name
    no_tag = verdict("Final Fantasy X HD Remaster")
    assert not no_tag.accepted and "doesn't say it's PS3" in no_tag.reject_reason
    # a PC Engine game is still a PC Engine game
    pce = evaluate_and_rank_candidates([Cand(source="soulseek", ref_key="p", release_title="Bonk's Adventure (USA)",
                                             filename="PC Engine\\Bonk's Adventure (USA).pce", size_bytes=262144)],
                                       game_name="Bonk's Adventure (USA)", system_code="pce")[0]
    assert pce.accepted, pce.reject_reason


def test_variant_tags():
    assert guard.same_edition("Chrono Cross (Japan, Asia) (Disc 1)", "Chrono Cross (USA, Canada) (Disc 1)")
    assert not guard.same_edition(WANTED, "Legend of Zelda, The (USA) (Rev A)")
    assert guard.same_edition(WANTED, "Legend of Zelda, The (USA) (Rev 1) (Virtual Console)")
    assert guard.name_tags("Portal 2 (USA, Asia) (En,Ja,Fr,De)") == (frozenset({"usa", "asia"}), frozenset())


def test_retry_stops_for_a_settled_wish(nes, tmp_path, bell):
    """the Zelda chains ran on for hours after the wish's own game was filed"""
    slskd = FakeSlskd(tmp_path, {})
    acq = _acq(nes, slskd)
    wish = acq.add_wishlist_item(_gid(nes, WANTED))
    nxt = Cand(source="soulseek", release_title="next", ref_key="soulseek:n:R\\N\\z.nes",
               username="n", filename="R\\N\\z.nes").to_dict()
    dl = nes.db.create_download({"wishlist_id": wish["id"], "game_id": _gid(nes, WANTED), "system_code": "nes",
                                 "source": "soulseek", "release_title": "bad", "ref_key": "soulseek:b:x.nes",
                                 "username": "b", "filename": "x.nes", "status": "downloading",
                                 "candidate_pool_json": __import__("json").dumps([nxt])})
    nes.db.update_wishlist_item(wish["id"], {"status": "fulfilled"})
    out = acq._fail_and_retry(dl["id"], "Soulseek transfer Completed, Rejected", hash_failed=False)
    assert out["retry"]["outcome"] == "settled"
    assert slskd.grabs == []


def test_loop_cleanup_stops_the_wish_and_reports_without_touching_files(nes, tmp_path, bell):
    slskd = FakeSlskd(tmp_path, {})
    acq = _acq(nes, slskd)
    nes._acquisition = acq
    wanted = _gid(nes, WANTED)
    wish = acq.add_wishlist_item(wanted)
    lib_file = tmp_path / "library" / "nes" / "Legend of Zelda, The (Europe).nes"
    lib_file.parent.mkdir(parents=True)
    lib_file.write_bytes(b"z")
    for i in range(3):
        nes.db.create_download({"wishlist_id": wish["id"], "game_id": wanted, "system_code": "nes",
                                "source": "soulseek", "release_title": "z", "status": "completed",
                                "username": "g", "filename": "R\\Z\\Legend of Zelda, The (Europe).nes",
                                "ref_key": f"soulseek:g:{i}", "dest_path": str(lib_file)})
    active = nes.db.create_download({"wishlist_id": wish["id"], "game_id": wanted, "system_code": "nes",
                                     "source": "soulseek", "release_title": "q", "status": "queued",
                                     "username": "g", "filename": "R\\Q\\q.nes", "ref_key": "soulseek:g:q"})
    copies = [slskd.dir / "Z" / "Legend of Zelda, The (Europe).nes",
              slskd.dir / "Z" / "Legend of Zelda, The (Europe)_639012345678901234.nes"]
    copies[0].parent.mkdir()
    for c in copies:
        c.write_bytes(b"z")
    (slskd.dir / "Z" / "Some Song.flac").write_bytes(b"m")

    dry = nes.wish_loop_cleanup(wish["id"], cancel=False)
    assert dry["cancelled"] == 0 and nes.db.get_download(active["id"])["status"] == "queued"
    report = nes.wish_loop_cleanup(wish["id"])
    assert report["cancelled"] == 1
    assert nes.db.get_download(active["id"])["status"] == "cancelled"
    assert report["rewritten"] == [{"file": "nes/Legend of Zelda, The (Europe).nes", "times": 3}]
    assert sorted(x["file"] for x in report["slskd_leftovers"]) == [
        "Z/Legend of Zelda, The (Europe).nes", "Z/Legend of Zelda, The (Europe)_639012345678901234.nes"]
    # a report: every file is still there
    assert all(c.exists() for c in copies) and lib_file.exists()


def test_the_downloads_routes_show_and_reset_the_guards(nes, tmp_path, bell):
    from flask import Flask

    import api.games as gamesapi

    slskd = _loop_world(tmp_path)
    acq = _acq(nes, slskd)
    nes._acquisition = acq
    wish = acq.add_wishlist_item(_gid(nes, WANTED))
    for n in range(20):
        _cycle(acq, n)
    guard.trip_breaker(nes.db, 31)
    gamesapi._games_library = nes
    app = Flask(__name__)
    app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
    c = app.test_client()
    try:
        nes.settings.update({"igdb_client_id": "i", "igdb_client_secret": "s",
                             "screenscraper_user": "u", "screenscraper_password": "p"})
        body = c.get("/api/games/downloads").get_json()
        assert body["guard"]["paused"] is True and "31 game downloads" in body["guard"]["reason"]
        row = next(w for w in body["wishes"] if w["wishlist_id"] == wish["id"])
        assert row["attempts"] == guard.WISH_ATTEMPT_BUDGET and row["stopped_reason"]
        assert row["blocked_count"] > 0
        entries = c.get(f"/api/games/downloads/wishes/{wish['id']}/blocklist").get_json()["entries"]
        assert {e["kind"] for e in entries} == {"ref", "sha1"}
        assert not any("\\" in e["label"] for e in entries if e["kind"] == "ref")
        assert c.post("/api/games/downloads/resume").get_json() == {"paused": False}
        assert c.get("/api/games/downloads").get_json()["guard"]["paused"] is False
        res = c.post(f"/api/games/downloads/wishes/{wish['id']}/reset", json={"clear_blocklist": True})
        assert res.get_json()["status"] == "wanted"
        assert c.get(f"/api/games/downloads/wishes/{wish['id']}/blocklist").get_json()["entries"] == []
        assert c.post("/api/games/downloads/wishes/99999/reset").status_code == 404
    finally:
        gamesapi._games_library = None


def test_an_owned_copy_under_another_name_is_not_written_twice(nes, tmp_path, bell):
    """the library's copy may sit under an older name: the same bytes again
    are recorded against it, never written a second time"""
    slskd = FakeSlskd(tmp_path, {("a", "R\\A\\The Legend of Zelda.nes"): _bytes(WANTED)})
    acq = _acq(nes, slskd)
    wanted = _gid(nes, WANTED)
    acq.search_and_grab(acq.add_wishlist_item(wanted, upgrade_policy="none")["id"])
    acq.poll_active_downloads()
    path = Path(nes.db.owned_files_for_game(wanted)[0]["path"])
    older = path.with_name("zelda (old name).nes")
    path.rename(older)
    with nes.db.connect() as conn:
        conn.execute("UPDATE game_owned_files SET path = ? WHERE path = ?", (str(older), str(path)))
    dl = nes.db.create_download({"game_id": wanted, "system_code": "nes", "source": "soulseek",
                                 "release_title": "again", "status": "downloading"})
    again = tmp_path / "again" / "zelda copy.nes"
    again.parent.mkdir()
    again.write_bytes(_bytes(WANTED))
    assert acq.verify_and_file_download(dl["id"], again)["outcome"] == "verified_and_filed"
    assert [p.name for p in (tmp_path / "library").rglob("*.nes")] == [older.name]


def test_a_slskd_file_is_found_in_its_own_peers_folder(nes, tmp_path):
    """every Zelda peer's file is "The Legend of Zelda.nes": slskd keeps
    them apart by remote folder, and so must the lookup"""
    slskd = FakeSlskd(tmp_path, {})
    acq = _acq(nes, slskd)
    for folder in ("Zelda 0", "Zelda 1"):
        (slskd.dir / folder).mkdir()
        (slskd.dir / folder / "The Legend of Zelda.nes").write_bytes(folder.encode())
    for folder in ("Zelda 0", "Zelda 1"):
        found = acq._find_slskd_file(f"Roms\\NES\\{folder}\\The Legend of Zelda.nes")
        assert found == slskd.dir / folder / "The Legend of Zelda.nes"


@pytest.mark.parametrize("title", [
    "Grand Theft Auto San Andreas v1.0.7.0-Razor1911",
    "Grand Theft Auto San Andreas PC game",
    "Grand Theft Auto San Andreas [FitGirl Repack]",
])
def test_pc_releases_are_never_taken_for_a_ps2_wish(title):
    """the PS2 needs no platform marker, so only the PC rule stands between
    a PS2 wish and a PC release"""
    out = evaluate_and_rank_candidates([Cand(source="torrent", ref_key="r", release_title=title,
                                             size_bytes=4_000_000_000)],
                                       game_name="Grand Theft Auto - San Andreas (USA)", system_code="ps2")
    assert not out[0].accepted and "PC release" in out[0].reject_reason


def test_a_moved_article_still_sees_the_sequel():
    verdicts, _ = _names(["x\\The Legend of Zelda 2 - Adventure of Link (USA).nes"],
                         game="Legend of Zelda, The (USA)")
    assert not verdicts["The Legend of Zelda 2 - Adventure of Link (USA).nes"][0]


def test_a_rejected_file_is_never_grabbed_again_for_the_wish(nes, tmp_path, bell):
    """a plain failure (the peer refused) used to block nothing: the next
    hourly run grabbed the same file again. Restarts don't change it: the
    blocklist is a table"""
    slskd = FakeSlskd(tmp_path, {("gtdave", "Roms\\NES\\Revisions\\The Legend of Zelda.nes"): None})
    acq = _acq(nes, slskd)
    acq.add_wishlist_item(_gid(nes, WANTED))
    for n in range(4):
        _cycle(acq, n)
        acq = _acq(nes, slskd)      # a restart between runs
    assert slskd.grabs == ["soulseek:gtdave:Roms\\NES\\Revisions\\The Legend of Zelda.nes"]
