"""Usenet stall detection and orphan-job cleanup for album-bundle and track flows.

Parallels ``tests/test_torrent_album_stall_1139.py`` and
``tests/test_music_torrent_not_ours.py`` for ``UsenetDownloadPlugin``:
- Stalled ``downloading`` jobs and wedged ``Grabbing``/``Propagating`` jobs are
  detected after ``get_usenet_stall_timeout()``, cleaned out of the client
  (or paused), and allow ``download_album_to_staging`` to try the next release
  (or fall back to the next hybrid source) without permanently poisoning the
  30-day broken-release blocklist.
- Jobs legitimately ``waiting_in_queue`` behind another SABnzbd/NZBGet job,
  user-paused jobs, and post-download PAR2/unpack phases (``verifying``,
  ``repairing``, ``extracting``) never accrue download-stall time.
- Jobs still shared with another live download (#2371), completed jobs with an
  unmapped ``save_path``, and jobs that are still moving when the time is up are
  never deleted. Nor is anything the client holds back itself: a paused client,
  a job behind another one, a post that is still spreading.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import core.download_plugins.album_bundle as album_bundle
import core.download_plugins.usenet as usenet
import core.download_plugins.usenet_failures as failures
from core.download_plugins.usenet import UsenetDownloadPlugin, UsenetStallTracker
from core.prowlarr_client import ProwlarrSearchResult


def _status(**over):
    base = {
        "id": "nzo-1",
        "name": "Band - Record (2023) [FLAC]",
        "state": "downloading",
        "progress": 0.1,
        "size": 300_000_000,
        "downloaded": 30_000_000,
        "download_speed": 0,
        "save_path": None,
        "incomplete_path": None,
        "error": None,
        "waiting_in_queue": False,
        "fetching_nzb": False,
        "removed_by_user": False,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _release(n: int = 1, *, grabs: int = 50):
    return ProwlarrSearchResult(
        guid=f"guid-{n}",
        title=f"Band - Record (2023) [FLAC] v{n}",
        indexer_id=n,
        indexer_name=f"Indexer {n}",
        protocol="usenet",
        download_url=f"http://indexer.test/{n}.nzb",
        magnet_uri=None,
        info_url=None,
        size=300_000_000 + n,
        seeders=None,
        leechers=None,
        grabs=grabs,
        publish_date=None,
        categories=[3040],
    )


class _Clock:
    def __init__(self, start: float = 0.0):
        self.t = start

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += float(seconds)


# ── UsenetStallTracker pure decision tests ────────────────────────────────────

def test_stall_tracker_disabled_when_timeout_zero():
    tracker = UsenetStallTracker(0)
    assert tracker.is_stalled(_status(downloaded=0, progress=0.0), 0.0) is False
    assert tracker.is_stalled(_status(downloaded=0, progress=0.0), 99_999.0) is False


def test_stall_tracker_flags_frozen_download_and_resets_on_progress():
    tracker = UsenetStallTracker(60.0)
    assert tracker.is_stalled(_status(downloaded=1000, progress=0.10), 0.0) is False
    assert tracker.is_stalled(_status(downloaded=1000, progress=0.10), 59.0) is False
    # Byte progress resets the 60s window
    assert tracker.is_stalled(_status(downloaded=2000, progress=0.10), 59.5) is False
    assert tracker.is_stalled(_status(downloaded=2000, progress=0.10), 118.0) is False
    # Percentage progress (SAB rounded MB unchanged) also resets the window
    assert tracker.is_stalled(_status(downloaded=2000, progress=0.11), 118.5) is False
    assert tracker.is_stalled(_status(downloaded=2000, progress=0.11), 177.0) is False
    assert tracker.is_stalled(_status(downloaded=2000, progress=0.11), 179.0) is True


def test_stall_tracker_times_wedged_nzb_fetch_until_nzb_arrives():
    tracker = UsenetStallTracker(60.0)
    grabbing = _status(
        state="queued", size=0, downloaded=0, progress=0.0,
        fetching_nzb=True, waiting_in_queue=False,
    )
    assert tracker.is_stalled(grabbing, 0.0) is False
    assert tracker.is_stalled(grabbing, 59.0) is False
    # NZB arrives right before timeout -> resets clock
    arrived = _status(
        state="downloading", size=300_000_000, downloaded=0, progress=0.0,
        fetching_nzb=False,
    )
    assert tracker.is_stalled(arrived, 59.5) is False
    assert tracker.is_stalled(arrived, 118.0) is False
    assert tracker.is_stalled(arrived, 120.0) is True


def test_stall_tracker_exempts_waiting_in_queue_paused_and_post_download_phases():
    tracker = UsenetStallTracker(60.0)
    assert tracker.is_stalled(_status(downloaded=100, progress=0.1), 0.0) is False

    # Waiting behind another job in SABnzbd/NZBGet for 2 hours is not a stall
    queued_behind = _status(
        state="downloading", downloaded=0, progress=0.0, waiting_in_queue=True,
    )
    assert tracker.is_stalled(queued_behind, 7200.0) is False

    # PAR2 verify/repair, unpack, and user pause do not accrue stall time
    for phase in ("verifying", "repairing", "extracting", "paused"):
        st = _status(state=phase, downloaded=300_000_000, progress=0.95)
        assert tracker.is_stalled(st, 10_800.0) is False

    # Once active downloading resumes without movement, the full timeout starts fresh
    active = _status(state="downloading", downloaded=300_000_000, progress=0.95)
    assert tracker.is_stalled(active, 10_830.0) is False
    assert tracker.is_stalled(active, 10_861.0) is True


# ── Album-bundle stall + timeout cleanup ──────────────────────────────────────

def _wire_album_env(monkeypatch, tmp_path, clock: _Clock, *, stall_timeout=60.0, action="abandon"):
    kept_broken = {}
    monkeypatch.setattr(failures, "_database", lambda: SimpleNamespace(
        record_failed_download=lambda fp, *rest: kept_broken.setdefault(fp, rest) is not None,
        is_download_blocked=lambda fp, now: fp in kept_broken,
    ))
    monkeypatch.setattr(usenet, "run_async", asyncio.run)
    monkeypatch.setattr(usenet, "profile_allowed_formats", lambda _id: None)
    monkeypatch.setattr(usenet, "profile_quality_targets", lambda _id: ([], True))
    monkeypatch.setattr(usenet, "resolve_reported_save_path", lambda path: path)
    monkeypatch.setattr(usenet, "get_usenet_stall_timeout", lambda: stall_timeout)
    monkeypatch.setattr(usenet, "get_usenet_stall_action", lambda: action)
    monkeypatch.setattr(UsenetDownloadPlugin, "is_configured", lambda self: True)
    monkeypatch.setattr(UsenetDownloadPlugin, "_record_grab", lambda *a, **k: None)
    monkeypatch.setattr(UsenetDownloadPlugin, "_update_grab", lambda *a, **k: None)
    monkeypatch.setattr(usenet, "_grabs_conn", lambda: None)

    real_poll = album_bundle.poll_album_download

    def _clocked_poll(**kwargs):
        kwargs.setdefault("poll_interval", 15.0)
        kwargs.setdefault("timeout", 3600.0)
        kwargs.setdefault("sleep", clock.sleep)
        kwargs.setdefault("monotonic", clock)
        return real_poll(**kwargs)

    monkeypatch.setattr(usenet, "poll_album_download", _clocked_poll)
    return kept_broken


def test_stalled_album_release_is_removed_and_moves_on_to_next_candidate(monkeypatch, tmp_path):
    clock = _Clock()
    kept_broken = _wire_album_env(monkeypatch, tmp_path, clock, stall_timeout=60.0)
    good_dir = tmp_path / "good_release"
    good_dir.mkdir()
    (good_dir / "01 - Track.flac").write_bytes(b"fLaC-good")

    class _Adapter:
        def __init__(self):
            self.added = []
            self.removed = []
            self.paused = []

        def is_configured(self):
            return True

        async def get_all(self):
            return []

        async def add_nzb(self, url, category=None):
            self.added.append(url)
            return f"job-{len(self.added)}"

        async def get_status(self, job_id):
            if job_id == "job-1":
                return _status(id="job-1", downloaded=1024, progress=0.01)
            return _status(id="job-2", state="completed", progress=1.0, save_path=str(good_dir))

        async def remove(self, job_id, delete_files=False):
            self.removed.append((job_id, delete_files))
            return True

        async def pause(self, job_id):
            self.paused.append(job_id)
            return True

    adapter = _Adapter()
    monkeypatch.setattr(usenet, "get_active_usenet_adapter", lambda: adapter)

    async def _search(*_a, **_k):
        return [_release(1, grabs=100), _release(2, grabs=10)]

    monkeypatch.setattr(usenet, "prowlarr_search_with_variants", _search)
    plugin = UsenetDownloadPlugin()
    outcome = plugin.download_album_to_staging("Record", "Band", str(tmp_path / "staging"))

    assert outcome["success"] is True
    assert Path(outcome["files"][0]).read_bytes() == b"fLaC-good"
    assert adapter.removed == [("job-1", True)]
    assert outcome["client_job_id"] == "job-2"
    # Transient stall must not permanently poison the 30-day broken-release DB
    assert kept_broken == {}
    assert clock.t < 300.0


def test_stalled_album_pauses_when_action_is_pause_and_falls_back(monkeypatch, tmp_path):
    clock = _Clock()
    _wire_album_env(monkeypatch, tmp_path, clock, stall_timeout=60.0, action="pause")

    class _Adapter:
        def __init__(self):
            self.removed = []
            self.paused = []

        def is_configured(self):
            return True

        async def get_all(self):
            return []

        async def add_nzb(self, url, category=None):
            return "job-1"

        async def get_status(self, job_id):
            return _status(id="job-1", downloaded=0, progress=0.0)

        async def remove(self, job_id, delete_files=False):
            self.removed.append((job_id, delete_files))
            return True

        async def pause(self, job_id):
            self.paused.append(job_id)
            return True

    adapter = _Adapter()
    monkeypatch.setattr(usenet, "get_active_usenet_adapter", lambda: adapter)

    async def _search(*_a, **_k):
        return [_release(1)]

    monkeypatch.setattr(usenet, "prowlarr_search_with_variants", _search)
    plugin = UsenetDownloadPlugin()
    outcome = plugin.download_album_to_staging("Record", "Band", str(tmp_path / "staging"))

    assert outcome["success"] is False
    assert outcome["fallback"] is True
    assert "stalled" in outcome["error"].lower() and "paused" in outcome["error"].lower()
    assert adapter.paused == ["job-1"]
    assert adapter.removed == []


def test_a_dead_job_of_an_earlier_try_is_removed_too(monkeypatch, tmp_path):
    """only jobs SoulSync sent itself are picked up again. left there, every
    later try would pick the dead one up first and wait for it again"""
    clock = _Clock()
    _wire_album_env(monkeypatch, tmp_path, clock, stall_timeout=60.0, action="abandon")
    monkeypatch.setattr(usenet, "_our_client_jobs", set)
    rel = _release(1)

    class _Adapter:
        def __init__(self):
            self.removed = []

        def is_configured(self):
            return True

        async def get_all(self):
            return [_status(id="pre-existing", name=rel.title, size=rel.size, state="downloading")]

        async def add_nzb(self, url, category=None):
            self.added = True
            return None

        async def get_status(self, job_id):
            return _status(id=job_id, name=rel.title, size=rel.size, downloaded=100, progress=0.01)

        async def remove(self, job_id, delete_files=False):
            self.removed.append((job_id, delete_files))
            return True

    adapter = _Adapter()
    monkeypatch.setattr(usenet, "get_active_usenet_adapter", lambda: adapter)

    async def _search(*_a, **_k):
        return [rel]

    monkeypatch.setattr(usenet, "prowlarr_search_with_variants", _search)
    plugin = UsenetDownloadPlugin()
    outcome = plugin.download_album_to_staging("Record", "Band", str(tmp_path / "staging"))

    assert outcome["success"] is False
    assert outcome["fallback"] is True
    assert not hasattr(adapter, "added")
    assert adapter.removed == [("pre-existing", True)]


def test_outer_timeout_cleans_a_dead_job_but_never_a_moving_or_completed_one(monkeypatch, tmp_path):
    clock = _Clock()
    _wire_album_env(monkeypatch, tmp_path, clock, stall_timeout=0.0, action="abandon")

    def _run_with_status(status_fn, timeout=4000.0):
        usenet._shared_jobs.clear()
        removed = []

        class _Adapter:
            def is_configured(self):
                return True

            async def get_all(self):
                return []

            async def add_nzb(self, url, category=None):
                return "job-timeout"

            async def get_status(self, job_id):
                return status_fn()

            async def remove(self, job_id, delete_files=False):
                removed.append((job_id, delete_files))
                return True

        monkeypatch.setattr(usenet, "get_active_usenet_adapter", lambda: _Adapter())

        async def _search(*_a, **_k):
            return [_release(1)]

        monkeypatch.setattr(usenet, "prowlarr_search_with_variants", _search)
        real_poll = album_bundle.poll_album_download
        monkeypatch.setattr(
            usenet,
            "poll_album_download",
            lambda **kw: real_poll(
                poll_interval=20.0, timeout=timeout, completed_no_path_threshold=2,
                sleep=clock.sleep, monotonic=clock, **kw,
            ),
        )
        plugin = UsenetDownloadPlugin()
        out = plugin.download_album_to_staging("Record", "Band", str(tmp_path / "staging"))
        return out, removed

    # nothing moved for half an hour and more -> removed
    clock.t = 0.0
    out_active, removed_active = _run_with_status(
        lambda: _status(id="job-timeout", state="downloading", progress=0.5)
    )
    assert out_active["success"] is False and out_active["fallback"] is True
    assert removed_active == [("job-timeout", True)]

    # a big release on a slow line is still coming in -> stays, the next try
    # finds it there instead of starting from nothing
    clock.t = 0.0
    out_slow, removed_slow = _run_with_status(
        lambda: _status(id="job-timeout", state="downloading", downloaded=int(clock.t) * 1000)
    )
    assert out_slow["success"] is False and out_slow["fallback"] is True
    assert removed_slow == []

    # out of sight for a few polls (SAB restarts, or moves it to its history) -> stays
    clock.t = 0.0
    out_gone, removed_gone = _run_with_status(
        lambda: _status(id="job-timeout", state="downloading") if clock.t < 60 else None
    )
    assert "disappeared" in out_gone["error"].lower()
    assert removed_gone == []

    # Completed job with missing save_path -> kept intact on disk
    clock.t = 0.0
    out_done, removed_done = _run_with_status(
        lambda: _status(id="job-timeout", state="completed", progress=1.0, save_path=None)
    )
    assert out_done["success"] is False
    assert removed_done == []


# ── what the client does on purpose is no stall ──

def test_a_client_that_holds_the_job_back_is_no_stall():
    tracker = UsenetStallTracker(60.0)
    for t in range(0, 7200, 30):
        assert tracker.is_stalled(_status(held_back=True), float(t)) is False
    # it goes on: the whole time is there again
    assert tracker.is_stalled(_status(), 7200.0) is False
    assert tracker.is_stalled(_status(), 7229.0) is False
    assert tracker.is_stalled(_status(), 7231.0) is True


def test_a_pc_that_slept_has_not_watched_a_dead_job():
    tracker = UsenetStallTracker(1800.0)
    assert tracker.is_stalled(_status(), 0.0) is False
    assert tracker.is_stalled(_status(), 9 * 3600.0) is False      # the night
    assert tracker.idle <= 120.0


def _stuck_at(monkeypatch, **adapter_extra):
    """one song whose job never moves, polled until its stall time is up"""
    clock = _Clock()
    monkeypatch.setattr(usenet, "run_async", asyncio.run)
    monkeypatch.setattr(usenet.time, "monotonic", clock)
    monkeypatch.setattr(usenet.time, "sleep", lambda s: clock.sleep(15.0))
    monkeypatch.setattr(usenet, "get_usenet_stall_timeout", lambda: 60.0)
    monkeypatch.setattr(usenet, "get_usenet_stall_action", lambda: "abandon")
    monkeypatch.setattr(usenet, "_grabs_conn", lambda: None)
    monkeypatch.setattr(usenet, "_POLL_TIMEOUT_SECONDS", 600)
    removed = []

    async def _get_status(job_id):
        return _status(id=job_id)

    async def _remove(job_id, delete_files=False):
        removed.append(job_id)
        return True

    adapter = SimpleNamespace(is_configured=lambda: True, get_status=_get_status,
                              **{"remove": _remove, **adapter_extra})
    monkeypatch.setattr(usenet, "get_active_usenet_adapter", lambda: adapter)
    plugin = UsenetDownloadPlugin()
    plugin.active_downloads["t1"] = {"id": "t1", "state": "InProgress, Downloading", "job_id": "nzo"}
    plugin._poll_job("t1", "nzo")
    return removed, plugin.active_downloads["t1"]["error"]


def test_a_job_moved_down_the_queue_half_done_is_no_stall(monkeypatch):
    """SAB goes on calling it Downloading, only the order of its queue tells"""
    async def _behind(_job_id):
        return True
    removed, error = _stuck_at(monkeypatch, waits_behind=_behind)
    assert removed == [] and "timed out" in error


def test_a_queue_that_cannot_be_read_gives_nothing_up(monkeypatch):
    async def _down(_job_id):
        raise OSError("no answer")
    removed, error = _stuck_at(monkeypatch, waits_behind=_down)
    assert removed == [] and "timed out" in error


def test_the_error_says_when_the_client_did_not_remove_it(monkeypatch):
    async def _refuse(_job_id, delete_files=False):
        return False

    async def _alone(_job_id):
        return False
    _removed, error = _stuck_at(monkeypatch, remove=_refuse, waits_behind=_alone)
    assert "stalled (no progress for 1 min)" in error and "could not be removed" in error


def test_a_job_others_may_need_stays_when_the_lookup_fails(monkeypatch):
    class _Busy:
        def execute(self, *_a):
            raise RuntimeError("database is locked")

        def close(self):
            pass
    monkeypatch.setattr(usenet, "_grabs_conn", _Busy)
    plugin = UsenetDownloadPlugin()
    assert "detached" in plugin._cleanup_usenet_job("nzo", "abandon", adapter=None, owner_id="t1")


def test_the_stall_time_is_longer_than_a_news_servers_pause():
    """SAB leaves a server alone for 10 minutes that didn't answer"""
    assert usenet.DEFAULT_USENET_STALL_TIMEOUT_SECONDS > 15 * 60


# ── Per-track _poll_job stall + shared-job cleanup ────────────────────────────

def test_per_track_stall_removes_job_only_when_last_sharer_stalls(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(usenet, "run_async", asyncio.run)
    monkeypatch.setattr(usenet.time, "monotonic", clock)
    monkeypatch.setattr(usenet.time, "sleep", lambda s: clock.sleep(15.0))
    monkeypatch.setattr(usenet, "get_usenet_stall_timeout", lambda: 30.0)
    monkeypatch.setattr(usenet, "get_usenet_stall_action", lambda: "abandon")
    monkeypatch.setattr(usenet, "_grabs_conn", lambda: None)

    removed = []

    class _Adapter:
        def is_configured(self):
            return True

        async def get_status(self, job_id):
            return _status(id=job_id, downloaded=500, progress=0.02)

        async def remove(self, job_id, delete_files=False):
            removed.append((job_id, delete_files))
            return True

    monkeypatch.setattr(usenet, "get_active_usenet_adapter", lambda: _Adapter())
    plugin = UsenetDownloadPlugin()
    plugin.active_downloads["t1"] = {
        "id": "t1", "state": "InProgress, Downloading", "job_id": "nzo-shared",
    }
    plugin.active_downloads["t2"] = {
        "id": "t2", "state": "InProgress, Downloading", "job_id": "nzo-shared",
    }

    # t1 stalls while t2 still follows 'nzo-shared' -> t1 detaches without removing
    plugin._poll_job("t1", "nzo-shared")
    assert plugin.active_downloads["t1"]["state"] == "Completed, Errored"
    assert "detached" in plugin.active_downloads["t1"]["error"]
    assert removed == []

    # t2 now stalls with no other live sharers left -> removes 'nzo-shared'
    plugin._poll_job("t2", "nzo-shared")
    assert plugin.active_downloads["t2"]["state"] == "Completed, Errored"
    assert "removed" in plugin.active_downloads["t2"]["error"]
    assert removed == [("nzo-shared", True)]
