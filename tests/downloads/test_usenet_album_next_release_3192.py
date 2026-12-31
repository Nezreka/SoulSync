"""#3192: a usenet album whose release is broken ended the whole batch, and
starting it again picked the same release. it's passed over now: the next one
that fits, then the next source."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import core.download_plugins.usenet as usenet
import core.download_plugins.usenet_failures as failures
from core.download_plugins.usenet import UsenetDownloadPlugin
from core.prowlarr_client import ProwlarrSearchResult
from core.usenet_clients.nzbget import NZBGetAdapter


def _release(n, *, grabs, title=None, size=None):
    return ProwlarrSearchResult(
        guid=f"guid-{n}", title=title or f"Paper Lanterns - Low Tide (2021) [FLAC] v{n}", indexer_id=n,
        indexer_name=f"indexer {n}", protocol="usenet", download_url=f"http://indexer.test/{n}",
        magnet_uri=None, info_url=None, size=size or 300_000_000 + n, seeders=None, leechers=None,
        grabs=grabs, publish_date=None, categories=[3040])


class _Client:
    """a client where each nzb ends the way ``ends`` says"""

    def __init__(self, ends, folder):
        self.ends, self.folder, self.added = ends, folder, []

    def is_configured(self):
        return True

    async def add_nzb(self, url, category=None):
        n = int(url.rsplit("/", 1)[1])
        self.added.append(n)
        return None if self.ends[n] == "refused" else f"job-{n}"

    async def get_all(self):
        return []

    async def get_status(self, job_id):
        n = int(job_id.split("-")[1])
        end = self.ends[n]
        there = {"progress": 1.0, "downloaded": 1, "download_speed": 0, "save_path": None}
        if end == "gone":
            return None
        if end in ("good", "no music", "still packed", "empty"):
            folder = self.folder / str(n)
            folder.mkdir(parents=True, exist_ok=True)
            for name in {"good": ["01.flac"], "no music": ["readme.nfo"], "still packed": ["a.rar"]}.get(end, []):
                (folder / name).write_bytes(b"x")
            there["save_path"] = str(folder)
            return SimpleNamespace(state="completed", error=None, **there)
        return SimpleNamespace(state="failed", error=end, removed_by_user=end.startswith("Deleted in"), **there)


@pytest.fixture
def album(tmp_path, monkeypatch):
    """run(releases, ends) fetches the album and says what happened"""
    from core.downloads import failed_blocklist
    kept = {}
    monkeypatch.setattr(failures, "_database", lambda: SimpleNamespace(
        record_failed_download=lambda fp, *rest: kept.setdefault(fp, rest) is not None,
        is_download_blocked=lambda fp, now: fp in kept))
    assert failed_blocklist.EXPIRY_DAYS > 0
    monkeypatch.setattr(usenet, "run_async", asyncio.run)
    monkeypatch.setattr(usenet, "profile_allowed_formats", lambda _id: None)
    monkeypatch.setattr(usenet, "profile_quality_targets", lambda _id: ([], True))
    monkeypatch.setattr(usenet, "resolve_reported_save_path", lambda path: path)
    monkeypatch.setattr("core.download_plugins.album_bundle.time.sleep", lambda _s: None)
    monkeypatch.setattr("core.download_plugins.album_bundle.get_poll_interval", lambda: 0)
    monkeypatch.setattr(UsenetDownloadPlugin, "is_configured", lambda self: True)
    monkeypatch.setattr(UsenetDownloadPlugin, "_record_grab", lambda *a, **k: None)
    monkeypatch.setattr(UsenetDownloadPlugin, "_update_grab", lambda *a, **k: None)

    def run(releases, ends, **more):
        monkeypatch.setattr(usenet, "_shared_jobs", {})  # as after a restart
        client = _Client(ends, tmp_path / "client")
        said = []

        async def search(*_a, **_k):
            return list(releases)
        monkeypatch.setattr(usenet, "get_active_usenet_adapter", lambda: client)
        monkeypatch.setattr(usenet, "prowlarr_search_with_variants", search)
        plugin = UsenetDownloadPlugin()
        plugin.shutdown_check = more.pop("shutdown", None)
        out = plugin.download_album_to_staging(
            "Low Tide", "Paper Lanterns", str(tmp_path / "staging"), said.append, **more)
        return SimpleNamespace(out=out, added=client.added, states=[s["state"] for s in said], kept=kept)
    return run


def test_a_broken_release_is_followed_by_the_next(album):
    got = album([_release(1, grabs=90), _release(2, grabs=5)], {1: "FAILURE/PAR", 2: "good"})
    assert got.added == [1, 2]
    assert got.out["success"] is True and len(got.out["files"]) == 1
    assert "failed" not in got.states, "the page said failed while the next one was on its way"


def test_starting_it_again_passes_the_broken_one_over(album):
    both = [_release(1, grabs=90), _release(2, grabs=5)]
    album(both, {1: "FAILURE/PAR", 2: "good"})
    assert album(both, {1: "good", 2: "good"}).added == [2]


def test_three_at_most_then_the_next_source(album):
    got = album([_release(n, grabs=90 - n) for n in range(1, 6)], dict.fromkeys(range(1, 6), "FAILURE/HEALTH"))
    assert got.added == [1, 2, 3]
    assert got.out["success"] is False and got.out["fallback"] is True
    assert "FAILURE/HEALTH" in got.out["error"]


def test_all_of_them_known_as_broken_goes_straight_to_the_next_source(album):
    one = [_release(1, grabs=90)]
    album(one, {1: "FAILURE/PAR"})
    again = album(one, {1: "good"})
    assert again.added == [] and again.out["fallback"] is True


@pytest.mark.parametrize("end", ["FAILURE/MOVE", "DELETED/MANUAL", "DELETED/DUPE", "Deleted in SABnzbd",
                                 "Unpacking failed, write error or disk is full?", "gone", "empty"])
def test_the_clients_own_trouble_isnt_held_against_the_release(album, end):
    got = album([_release(1, grabs=90), _release(2, grabs=5)], {1: end, 2: "good"})
    assert got.added == [1], "the next release would end the same way"
    assert got.kept == {}
    assert got.out["fallback"] is True


@pytest.mark.parametrize("end", ["FAILURE/UNPACK", "Repair failed, not enough repair blocks (12 short)",
                                 "Aborted, cannot be completed - https://sabnzbd.org/not-complete", "no music"])
def test_what_is_the_releases_fault(album, end):
    got = album([_release(1, grabs=90), _release(2, grabs=5)], {1: end, 2: "good"})
    assert got.added == [1, 2] and len(got.kept) == 1


@pytest.mark.parametrize("end", ["refused", "still packed"])
def test_followed_by_the_next_but_not_held_against_it(album, end):
    got = album([_release(1, grabs=90), _release(2, grabs=5)], {1: end, 2: "good"})
    assert got.added == [1, 2] and got.out["success"] is True and got.kept == {}


def test_the_same_post_on_another_indexer_isnt_the_next_release(album):
    same = {"title": "Low Tide by Paper Lanterns", "size": 300_000_000}
    got = album([_release(1, grabs=90, **same), _release(2, grabs=80, **same), _release(3, grabs=5)],
                {1: "FAILURE/PAR", 2: "FAILURE/PAR", 3: "good"})
    assert got.added == [1, 3]


def test_a_cancelled_album_gets_no_second_release(album):
    got = album([_release(1, grabs=90), _release(2, grabs=5)], {1: "FAILURE/PAR", 2: "good"},
                still_wanted=lambda: False)
    assert got.added == [1] and not got.out.get("fallback")


@pytest.mark.parametrize("title", [None, "Low Tide by Paper Lanterns"])
def test_a_song_passes_the_broken_release_over_as_well(album, title):
    from core.downloads.failed_blocklist import is_candidate_blocked
    broken, fine = _release(1, grabs=90, title=title), _release(2, grabs=5)
    album([broken, fine], {1: "FAILURE/PAR", 2: "good"})
    songs, _albums = UsenetDownloadPlugin()._project_results([broken, fine])
    assert [is_candidate_blocked(failures._database(), song) for song in songs] == [True, False]


def test_master_tells_usenet_when_an_album_was_cancelled():
    import inspect

    from core.downloads import master
    source = inspect.getsource(master)
    at = source.index("kwargs['still_wanted']")
    assert "'usenet'" in source[at - 90:at]


@pytest.mark.parametrize("status,state,error,removed", [
    ("FAILURE/PAR", "failed", "FAILURE/PAR", False),
    ("DELETED/MANUAL", "failed", "DELETED/MANUAL", True),
    ("DELETED/DUPE", "failed", "DELETED/DUPE", True),
    ("WARNING/SPACE", "completed", None, False),
    ("WARNING/HEALTH", "completed", None, False),
    ("SUCCESS/ALL", "completed", None, False),
])
def test_what_nzbget_says_about_a_job(status, state, error, removed):
    job = NZBGetAdapter()._parse_history({"NZBID": 7, "Name": "Low Tide", "Status": status, "DestDir": "/x"})
    assert (job.state, job.error, job.removed_by_user) == (state, error, removed)
