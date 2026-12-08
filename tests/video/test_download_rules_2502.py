"""#2502 (Cleanuparr parity): unsafe files refused before the client, and the
slow-download rule.

A .torrent whose file list holds a program or a shortcut is refused before it
reaches the client (blocklisted, next release); honest junk like a "visit our
site" .url is not. A torrent / usenet job under the speed floor, or with an ETA
past the limit, for half an hour straight goes to the next release; off by
default, a dip never adds up, and an unknown ETA doesn't count.
"""

from __future__ import annotations

import pytest

from core.video import download_rules as R


# ── unsafe files ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("names,bad", [
    (["Movie.2024.1080p/Movie.2024.1080p.mkv"], None),
    (["Movie.2024.1080p/Movie.2024.1080p.mkv", "Movie.2024.1080p/RARBG.txt",
      "Movie.2024.1080p/www.site.url", "Movie.2024.1080p/Subs/en.srt"], None),
    (["Movie.2024.1080p.mkv.exe"], "Movie.2024.1080p.mkv.exe"),
    (["Movie/Movie.mkv", "Movie/Play Movie.lnk"], "Play Movie.lnk"),
    (["Movie/Movie.zipx"], "Movie.zipx"),
    ([("Movie/codec.MSI", 1200)], "codec.MSI"),
    (["Movie\\setup.bat"], "setup.bat"),
    ([], None),
])
def test_unsafe_name(names, bad):
    assert R.unsafe_name(names) == bad


def test_a_torrent_with_a_program_is_refused_before_the_client(monkeypatch):
    import core.torrent_clients as tc
    import core.torrent_clients.base as base
    from core.video import client_grab

    added = []

    class Adapter:
        def is_configured(self):
            return True

        async def add_torrent_file(self, data, **kw):
            added.append(data)
            return "hash"

        async def add_torrent(self, url, **kw):
            added.append(url)
            return "hash"

    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid=None: Adapter())

    async def payload(url):
        return b"d4:infod5:files...", None
    monkeypatch.setattr(base, "_fetch_torrent_payload_async", payload)
    import core.quality.torrent_contents as tcont
    monkeypatch.setattr(tcont, "torrent_file_names", lambda data: ["Movie/Movie.mkv", "Movie/Movie.exe"])
    monkeypatch.setattr(tcont, "torrent_info_hash", lambda data: None)

    out = client_grab.grab_torrent("https://indexer/x.torrent", refuse_unsafe=True)
    assert out["ok"] is False and out["unsafe"] is True and "Movie.exe" in out["error"]
    assert added == []
    # switched off: it goes to the client as before
    out = client_grab.grab_torrent("https://indexer/x.torrent", refuse_unsafe=False)
    assert out["ok"] is True and len(added) == 1


def test_the_setting_is_on_by_default_and_saves(tmp_path):
    from core.video import download_config
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    cfg = download_config.load(db)
    assert cfg["block_unsafe_files"] is True
    assert cfg["slow_min_kbps"] == 0 and cfg["slow_max_eta_hours"] == 0
    cfg = download_config.save(db, {"block_unsafe_files": False, "slow_min_kbps": "50",
                                    "slow_max_eta_hours": -3})
    assert cfg["block_unsafe_files"] is False
    assert cfg["slow_min_kbps"] == 50 and cfg["slow_max_eta_hours"] == 0


# ── slow downloads ───────────────────────────────────────────────────────────

def test_off_by_default():
    assert R.slow_verdict(10, 10 ** 9, None, 1000.0) == (None, None)


def test_the_clock_starts_then_gives_up_after_the_window():
    rule = {"min_kbps": 100}
    since, why = R.slow_verdict(50 * 1024, None, None, 1000.0, **rule)
    assert since == 1000.0 and why is None
    since, why = R.slow_verdict(50 * 1024, None, since, 1000.0 + 1799, **rule)
    assert since == 1000.0 and why is None
    since, why = R.slow_verdict(50 * 1024, None, since, 1000.0 + 1800, **rule)
    assert why and "100 KB/s" in why


def test_a_dip_never_adds_up():
    rule = {"min_kbps": 100}
    since, _ = R.slow_verdict(10, None, None, 0.0, **rule)
    # fast again: the clock is cleared
    since, why = R.slow_verdict(500 * 1024, None, since, 1000.0, **rule)
    assert since is None and why is None
    since, why = R.slow_verdict(10, None, since, 1900.0, **rule)
    assert since == 1900.0 and why is None


def test_a_long_eta_counts_and_an_unknown_one_does_not():
    rule = {"max_eta_hours": 24}
    assert R.slow_verdict(10 ** 6, None, None, 0.0, **rule) == (None, None)
    since, why = R.slow_verdict(10 ** 6, 48 * 3600, 0.0, 1800.0, **rule)
    assert since == 0.0 and why and "24 hours" in why


def test_the_monitor_gives_a_crawling_torrent_to_the_next_release(monkeypatch, tmp_path):
    import core.video.download_monitor as dm
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("slow_min_kbps", "100")
    dl_id = db.add_video_download({"kind": "movie", "title": "Heat", "status": "downloading",
                                   "source": "torrent", "client_ref": "h", "username": "idx",
                                   "filename": "Heat.1995.1080p", "media_id": "9",
                                   "media_source": "tmdb", "target_dir": str(tmp_path)})
    db.update_video_download(dl_id, slow_since=0.0)
    dm._slow_seen.add(dl_id)            # watched since before this tick
    failed = []
    monkeypatch.setattr(dm, "_fail_or_retry", lambda db, dl, why, **kw: failed.append((dl["id"], why, kw)))
    import core.video.client_download as cd
    monkeypatch.setattr(cd, "process_active_client_download",
                        lambda dl, **kw: {"status": "downloading", "progress": 10.0,
                                          "speed_bps": 1024, "eta_seconds": 999999})
    monkeypatch.setattr(dm, "_make_organizer", lambda db: None)
    monkeypatch.setattr(dm, "_make_pack_importer", lambda db, org: None)
    dm._tick(db)
    assert failed and failed[0][0] == dl_id and "Too slow" in failed[0][1]
    assert failed[0][2].get("client_failure") is True


# ── review fixes ─────────────────────────────────────────────────────────────

def test_a_disc_image_is_a_disc_not_malware():
    names = ["Movie/BDMV/STREAM/00000.m2ts", "Movie/BDMV/JAR/00000/menu.jar",
             "Movie/CERTIFICATE/id.bdmv"]
    assert R.unsafe_name(names) is None
    assert R.judge(names) == R.DISC_REFUSAL
    assert R.judge(["Movie/Movie.mkv", "Movie/Movie.exe"]).startswith("Refused: the release holds Movie.exe")
    assert R.judge(["Movie/Movie.mkv"]) is None


def _monitor(tmp_path, monkeypatch, patch, *, seen=True, slow_since=0.0):
    import core.video.client_download as cd
    import core.video.download_monitor as dm
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("slow_min_kbps", "100")
    dl_id = db.add_video_download({"kind": "movie", "title": "Heat", "status": "downloading",
                                   "source": "usenet", "client_ref": "n", "username": "idx",
                                   "filename": "Heat.1995.1080p", "media_id": "9",
                                   "media_source": "tmdb", "target_dir": str(tmp_path)})
    db.update_video_download(dl_id, slow_since=slow_since)
    dm._slow_seen.discard(dl_id)
    if seen:
        dm._slow_seen.add(dl_id)
    failed = []
    monkeypatch.setattr(dm, "_fail_or_retry", lambda db, dl, why, **kw: failed.append(why))
    monkeypatch.setattr(cd, "process_active_client_download", lambda dl, **kw: dict(patch))
    monkeypatch.setattr(dm, "_make_organizer", lambda db: None)
    monkeypatch.setattr(dm, "_make_pack_importer", lambda db, org: None)
    dm._tick(db)
    row = next(r for r in db.get_active_video_downloads() if r["id"] == dl_id)
    return failed, row


def test_sabnzbd_jobs_are_never_under_a_speed_floor(tmp_path, monkeypatch):
    # SAB reports no per-job speed: 0 is "unknown", not slow
    failed, row = _monitor(tmp_path, monkeypatch, {"status": "downloading", "progress": 10.0,
                                                   "speed_bps": 0, "eta_seconds": 600,
                                                   "_speed_unknown": True})
    assert failed == [] and row["slow_since"] is None


def test_a_paused_job_is_not_slow_and_its_clock_clears(tmp_path, monkeypatch):
    failed, row = _monitor(tmp_path, monkeypatch, {"status": "downloading", "progress": 10.0,
                                                   "speed_bps": 0, "eta_seconds": None,
                                                   "_client_paused": True})
    assert failed == [] and row["slow_since"] is None


def test_downtime_never_counts(tmp_path, monkeypatch):
    # a clock from before a restart starts again instead of failing at once
    failed, row = _monitor(tmp_path, monkeypatch, {"status": "downloading", "progress": 10.0,
                                                   "speed_bps": 10, "eta_seconds": None},
                           seen=False, slow_since=0.0)
    assert failed == [] and row["slow_since"] and row["slow_since"] > 1000


def test_an_unsafe_release_is_no_strike_against_the_source():
    import core.automation.handlers.video_process_wishlist as vpw
    out = vpw.enqueue_outcome({"ok": False, "error": "Refused", "unsafe": True})
    assert out == {"ok": False, "error": "Refused", "unsafe": True}
    assert vpw.enqueue_outcome({"ok": False, "error": "x"}) == {"ok": False, "error": "x"}
