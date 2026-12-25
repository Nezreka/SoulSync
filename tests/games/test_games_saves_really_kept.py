"""An in-game save and a save state are there when a player comes back.

The game host writes the battery save itself, and nothing told the database:
the save manager found no saves, and the scheduled backup copied nothing. A
state taken from a host that had died was a line of JSON over the last real
one, and "loaded" was said whatever the core answered. Now the record follows
the file, a write is whole or not at all, and an answer is the host's own.
"""

from __future__ import annotations

import os
import time

import pytest

from core.games import saves as saves_mod
from core.games.saves import INSURANCE_RING_SIZE, SaveInUseError, write_whole
from core.games.sessions import SessionNotRunningError
from tests.games.test_games_session_liveness import _LiveProc, _state, two_games  # noqa: F401


def _host_writes(saves, game_id: int, data: bytes, *, pid: int = 1, age: float = 0.0) -> None:
    path = saves.sram_file(pid, game_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if age:
        os.utime(path, (time.time() - age, time.time() - age))


def test_a_battery_save_the_host_wrote_is_found(two_games):  # noqa: F811
    library, alpha, beta = two_games
    saves = library.saves
    assert saves.get_sram_record(1, alpha) is None
    _host_writes(saves, alpha, b"one", age=60)
    first = saves.get_sram_record(1, alpha)
    assert first["size"] == 3 and saves.read_sram(1, alpha) == b"one"
    # the same length again, a minute later: still seen as a new save
    _host_writes(saves, alpha, b"two")
    second = saves.get_sram_record(1, alpha)
    assert second["sha256"] != first["sha256"] and second["updated_at"] > first["updated_at"]
    # and one from before any of this was recorded is on the Continue shelf
    _host_writes(saves, beta, b"old")
    saves._noted_all = False
    shelf = {g["game_id"]: g for g in saves.continue_playing_games(1)}
    assert shelf[beta]["has_sram"] is True


def test_a_save_of_a_game_that_was_removed_breaks_nothing(two_games):  # noqa: F811
    library, alpha, _ = two_games
    _host_writes(library.saves, 987654, b"gone")
    _host_writes(library.saves, alpha, b"here")
    assert library.saves.note_all_srams() == 2
    assert library.saves.get_sram_record(1, alpha)["size"] == 4


def test_the_scheduled_backup_copies_what_changed_and_only_that(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    _host_writes(saves, alpha, b"day one", age=600)
    assert saves.backup_all_saves()["backed_up"] == 1
    assert saves.backup_all_saves()["backed_up"] == 0  # nobody played
    _host_writes(saves, alpha, b"day two")
    assert saves.backup_all_saves()["backed_up"] == 1
    assert len(saves.list_backups(1, alpha)) == 2
    # one asked for by hand is always made
    assert saves.backup_save(1, alpha, reason="manual")


def test_old_scheduled_backups_go_and_the_players_own_stay(two_games, monkeypatch):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    monkeypatch.setattr(saves_mod, "SCHEDULED_BACKUPS_KEPT", 2)
    _host_writes(saves, alpha, b"mine")
    mine = saves.backup_save(1, alpha, reason="manual")
    for i in range(4):
        _host_writes(saves, alpha, b"day %d" % i)
        assert saves.backup_save(1, alpha, reason="scheduled")
    left = saves.list_backups(1, alpha)
    assert [b["reason"] for b in left].count("scheduled") == 2
    assert mine["id"] in {b["id"] for b in left}
    on_disk = {p.name for p in (saves.saves_dir / "backups").rglob("*.srm")}
    assert len(on_disk) == 3


def test_a_restore_can_be_undone_and_brings_the_clock(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    _host_writes(saves, alpha, b"old save", age=600)
    clock = saves.sram_file(1, alpha).with_name(f"game_{alpha}.srm.rtc")
    clock.write_bytes(b"then")
    backup = saves.backup_save(1, alpha)
    _host_writes(saves, alpha, b"new save")
    clock.write_bytes(b"now")
    saves.restore_backup(backup["id"])
    assert saves.read_sram(1, alpha) == b"old save" and clock.read_bytes() == b"then"
    undo = next(b for b in saves.list_backups(1, alpha) if b["reason"] == "before restore")
    saves.restore_backup(undo["id"])
    assert saves.read_sram(1, alpha) == b"new save" and clock.read_bytes() == b"now"


def test_a_restored_save_is_the_one_the_next_start_plays(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    _host_writes(saves, alpha, b"old save", age=600)
    backup = saves.backup_save(1, alpha)
    # played on, and left: Instant Resume has the newer battery in it
    sid = library.sessions.start_session(alpha)["session"]["id"]
    library.sessions.get_host(sid).save_file.write_bytes(b"new save")
    library.sessions.end_session(sid)
    again = library.sessions.start_session(alpha)
    assert again["resumed_from"] == "instant_resume"
    library.sessions.end_session(again["session"]["id"])

    saves.restore_backup(backup["id"])
    after = library.sessions.start_session(alpha)
    assert after["resumed_from"] == "sram" and saves.read_sram(1, alpha) == b"old save"
    # where the player was is still there to load
    kept = [s for s in saves.list_states(1, alpha) if s["label"] == "Before the restore"]
    assert [s["kind"] for s in kept] == ["manual"] and kept[0]["slot"] >= saves_mod.FIRST_KEPT_SLOT
    # a second restore keeps both
    library.sessions.end_session(after["session"]["id"])
    saves.restore_backup(backup["id"])
    kept = [s["slot"] for s in saves.list_states(1, alpha) if s["label"] == "Before the restore"]
    assert len(set(kept)) == 2


def test_a_running_game_keeps_its_save(two_games):  # noqa: F811
    library, alpha, _ = two_games
    _host_writes(library.saves, alpha, b"backup")
    backup = library.saves.backup_save(1, alpha)
    sid = library.sessions.start_session(alpha)["session"]["id"]
    with pytest.raises(SaveInUseError):
        library.saves.restore_backup(backup["id"])
    library.sessions.end_session(sid)
    assert library.saves.restore_backup(backup["id"])["size"] == 6


def test_a_write_that_fails_leaves_the_last_save(tmp_path, monkeypatch):
    target = tmp_path / "game.srm"
    target.write_bytes(b"good")

    def full_disk(_fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(saves_mod.os, "fsync", full_disk)
    with pytest.raises(OSError):
        write_whole(target, b"half")
    assert target.read_bytes() == b"good" and list(tmp_path.iterdir()) == [target]


def _state(library, game_id, data, kind="manual", slot=0):  # noqa: F811
    return library.saves.save_state(profile_id=1, game_id=game_id, core_id="bsnes", core_version_hash="v1",
                                    payload=data, kind=kind, slot=slot, session_id="s")


def test_a_state_that_cant_be_written_leaves_the_old_one(two_games, monkeypatch):  # noqa: F811
    library, alpha, _ = two_games
    old = _state(library, alpha, b"old")
    monkeypatch.setattr(saves_mod, "write_whole", lambda *_a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        _state(library, alpha, b"new")
    got = library.saves.load_state_checked(old["id"], current_core_id="bsnes", current_core_version_hash="v1")
    assert got["payload"] == b"old"
    with pytest.raises(ValueError):
        _state(library, alpha, b"")


def test_checkpoints_stay_few_and_leave_memory(two_games):  # noqa: F811
    library, alpha, _ = two_games
    saves = library.saves
    for i in range(5):
        saves.snapshot_insurance_ram(session_id="s", profile_id=1, game_id=alpha, core_id="bsnes",
                                     core_version_hash="v1", payload=b"state %d" % i, async_flush=False)
    files = list((saves.saves_dir / "states").rglob("insurance_*.state"))
    assert len(files) == INSURANCE_RING_SIZE
    ring = list(saves._insurance_rings["s"])
    assert [e.payload for e in ring] == [b"", b"", b""] and len({e.slot for e in ring}) == 3
    for index, want in enumerate((b"state 4", b"state 3", b"state 2")):
        got = saves.restore_insurance("s", index=index, current_core_id="bsnes", current_core_version_hash="v1")
        assert got["payload"] == want
    assert saves.list_insurance("s")[0]["size"] == 7
    saves.drop_insurance("s")
    assert saves.list_insurance("s") == []


# ── sessions ─────────────────────────────────────────────────────────────


def test_a_paused_game_goes_on_instead_of_starting_twice(two_games):  # noqa: F811
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    assert sessions.pause_or_park(sid)["state"] == "paused"
    assert sessions.get_host(sid).paused
    assert sessions.resume_session(sid)["state"] == "playing"
    assert not sessions.get_host(sid).paused
    # and Play on a paused game is the same game, running again
    sessions.pause_or_park(sid)
    again = sessions.start_session(alpha)
    assert again["session"]["id"] == sid and again["session"]["state"] == "playing"
    assert not sessions.get_host(sid).paused


def test_an_ended_game_cannot_be_resumed(two_games):  # noqa: F811
    library, alpha, _ = two_games
    sid = library.sessions.start_session(alpha)["session"]["id"]
    library.sessions.end_session(sid)
    with pytest.raises(SessionNotRunningError):
        library.sessions.resume_session(sid)


def test_a_dead_host_never_replaces_the_resume_state(two_games):  # noqa: F811
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    sessions.pause_or_park(sid)
    before = library.saves.list_states(1, alpha)
    sessions.get_host(sid).native_proc = _LiveProc(code=1)
    ended = sessions.end_session(sid)
    assert "without a resume state" in ended["toast"]
    assert library.saves.list_states(1, alpha) == before


def test_a_state_the_core_refuses_isnt_loaded(two_games, monkeypatch):  # noqa: F811
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    good = {"loaded": True, "payload": b"x", "state": {}}
    assert sessions.load_into_host(sid, dict(good)) == {"loaded": True}
    monkeypatch.setattr(sessions.get_host(sid), "load_state_bytes", lambda _p: False)
    refused = sessions.load_into_host(sid, dict(good))
    assert refused["loaded"] is False and refused["error"]
    sessions.end_session(sid)
    assert sessions.load_into_host(sid, dict(good))["loaded"] is False


def test_the_game_stops_before_its_state_is_taken(two_games, monkeypatch):  # noqa: F811
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    host = sessions.get_host(sid)
    seen = []
    take = host.capture_state_bytes
    monkeypatch.setattr(host, "capture_state_bytes", lambda: (seen.append(host.paused), take())[1])
    sessions.pause_or_park(sid)
    host.resume()
    sessions.end_session(sid)
    assert seen == [True, True]


def test_a_disc_the_core_refused_isnt_shown_as_in(two_games, monkeypatch):  # noqa: F811
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    with library.db.connect() as conn:
        conn.execute("UPDATE game_sessions SET disc_count = 2 WHERE id = ?", (sid,))
        conn.commit()
    monkeypatch.setattr(sessions.get_host(sid), "swap_disc", lambda _i: False)
    with pytest.raises(ValueError, match="disc 2"):
        sessions.swap_disc(sid, 1)
    assert sessions.get_session(sid)["active_disc_index"] == 0


def test_a_viewer_who_vanished_stops_counting_and_can_come_back(two_games):  # noqa: F811
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    host = sessions.get_host(sid)
    sessions.join_watcher(sid, profile_id=1, client_kind="roku")
    assert host.watchers == 1
    sessions.reap_idle()
    assert host.watchers == 1  # just joined
    at, there = sessions._watch_seen[(sid, 1, None)]
    sessions._watch_seen[(sid, 1, None)] = (at - 600, there)
    sessions.reap_idle()
    assert host.watchers == 0 and sessions.get_session(sid)["viewer_count"] == 0
    # a request still on its way doesn't count; one a while later does
    sessions.watcher_seen(sid, 1, hls=True)
    assert host.watchers == 0
    at, there = sessions._watch_seen[(sid, 1, None)]
    sessions._watch_seen[(sid, 1, None)] = (at - 600, there)
    sessions.watcher_seen(sid, 1, hls=True)
    assert host.watchers == 1


def test_nothing_of_an_ended_session_stays_in_memory(two_games):  # noqa: F811
    library, alpha, _ = two_games
    sessions = library.sessions
    sid = sessions.start_session(alpha)["session"]["id"]
    sessions.join_watcher(sid, profile_id=1)
    sessions._stats_samples[sid] = (0.0, 0, 0)
    sessions._last_host_stats[sid] = (0.0, {})
    sessions.end_session(sid)
    assert sid not in sessions._hosts and sid not in sessions._stats_samples
    assert sid not in sessions._last_host_stats and not sessions._watch_seen
