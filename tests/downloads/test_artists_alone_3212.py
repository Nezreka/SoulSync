"""nobody on soulseek answers "BABYMETAL RATATATA", and the file is there, found
by its two artists (#3212)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.downloads import task_worker as tw
from core.downloads.search_queries import ARTISTS_ALONE_RESPONSES, artists_alone_query
from core.runtime_state import download_tasks
from tests.downloads.test_downloads_task_worker import (  # noqa: F401 - reset_state is a fixture
    _build_deps, _FakeClient, _FakeMatchEngine, _Recorder, _seed_task, reset_state)

TOGETHER = "BABYMETAL Electric Callboy"
SONG = {"id": "sp-1", "name": "RATATATA", "artists": ["BABYMETAL", "Electric Callboy"],
        "album": "RATATATA", "duration_ms": 220000}


def _file(name="Electric Callboy/RATATATA.flac", who="peer"):
    return SimpleNamespace(username=who, filename=name, title="RATATATA", artist="")


class _Soulseek(_FakeClient):
    """answers by what it is asked"""

    def __init__(self, answers=None, **how):
        super().__init__(**how)
        self.answers, self.limits = answers or {}, []

    async def search(self, query, timeout=30, response_limit=None, **_more):
        self.search_calls.append((query, timeout))
        self.limits.append(response_limit)
        found = self.answers.get(query, [])
        if isinstance(found, Exception):
            raise found
        return found, []

    @property
    def asked(self):
        return [query for query, _ in self.search_calls]


def _run(answers, *, song=SONG, seed=None, fits=lambda found: found, **orchestrator):
    """(the queries that went through the worker, soulseek itself, how it ended)"""
    _seed_task(track_info=dict(song), **(seed or {}))
    itself = _Soulseek(answers)
    mode = orchestrator.pop("mode", "soulseek")
    worker = _Soulseek(answers, mode=mode, subclients={"soulseek": itself, **orchestrator})
    started = []

    def attempt(task_id, candidates, *_a, **_k):
        started.append(candidates[0].filename)
        download_tasks[task_id].update(filename=candidates[0].filename, username=candidates[0].username)
        return True
    rec = _Recorder()
    deps, _ = _build_deps(
        soulseek=worker, matching=_FakeMatchEngine(queries=["BABYMETAL RATATATA"]),
        get_valid_candidates=lambda found, *_a, **_k: fits(found),
        attempt_download_with_candidates=attempt, store_batch_source=rec("store"))
    tw.download_track_worker("t1", "b1", deps)
    return worker, itself, started, rec


def test_the_song_is_found_by_its_artists():
    worker, itself, started, rec = _run({TOGETHER: [_file()]})
    assert itself.asked == [TOGETHER] and itself.limits == [ARTISTS_ALONE_RESPONSES]
    assert TOGETHER not in worker.asked
    assert started == ["Electric Callboy/RATATATA.flac"]
    assert download_tasks["t1"]["current_query"] == TOGETHER
    assert download_tasks["t1"]["status"] != "not_found"
    assert ("store", ("b1", "peer", "Electric Callboy/RATATATA.flac"), {}) in rec.calls


def test_it_is_not_asked_when_somebody_answered():
    """a wrong answer is an answer: the title reaches people"""
    worker, itself, started, _ = _run({"BABYMETAL RATATATA": [_file("other.flac")], TOGETHER: [_file()]},
                                      fits=lambda found: [f for f in found if "RATATATA" in f.filename])
    assert worker.asked and itself.asked == [] and started == []


def test_a_song_of_one_artist_isnt_asked_by_name():
    _worker, itself, started, _ = _run({}, song={**SONG, "artists": ["BABYMETAL"]})
    assert itself.asked == [] and started == []


def test_what_came_of_it_is_told():
    _run({TOGETHER: [_file("Hypa Hypa.flac"), _file("Tekkno Train.flac")]}, fits=lambda found: [])
    assert download_tasks["t1"]["status"] == "not_found"
    assert f'"{TOGETHER}" (the artists alone): 2 results but none is the song' in download_tasks["t1"]["error_message"]
    download_tasks.clear()
    _run({})
    assert f'"{TOGETHER}" (the artists alone): no results found' in download_tasks["t1"]["error_message"]


def test_a_search_that_fails_is_only_a_miss():
    _worker, itself, _, _ = _run({TOGETHER: RuntimeError("slskd is gone")})
    assert itself.asked == [TOGETHER] and download_tasks["t1"]["status"] == "not_found"


@pytest.mark.parametrize("mode", ["youtube", "torrent"])
def test_only_soulseek_is_asked_that_way(mode):
    _worker, itself, _, _ = _run({TOGETHER: [_file()]}, mode=mode)
    assert itself.asked == []


def test_soulseek_first_then_the_next_source():
    """before youtube gets its turn, soulseek is asked for the two artists"""
    youtube = _FakeClient(results=["yt"])
    _worker, itself, started, _ = _run({TOGETHER: [_file()]}, mode="hybrid",
                                       hybrid_order=["soulseek", "youtube"], youtube=youtube)
    assert itself.asked == [TOGETHER] and started and not youtube.search_calls


def test_soulseek_as_the_second_source():
    youtube = _FakeClient(results=[])
    worker, itself, started, _ = _run({TOGETHER: [_file()]}, mode="hybrid",
                                      hybrid_order=["youtube", "soulseek"], youtube=youtube)
    assert worker.asked and itself.asked[-1] == TOGETHER and itself.asked.count(TOGETHER) == 1
    assert "BABYMETAL RATATATA" in itself.asked and started


def test_a_retry_that_searched_before_isnt_silence():
    """a file that went to quarantine: the titles were answered the first time"""
    _worker, itself, _, _ = _run({TOGETHER: [_file()]}, seed={
        "_quarantine_retry": True, "searched_queries": {"BABYMETAL RATATATA"}, "cached_candidates": []})
    assert itself.asked == []


def test_a_song_taken_off_the_list_meanwhile():
    _seed_task(track_info=dict(SONG))
    itself = _Soulseek({TOGETHER: [_file()]})

    class _Gone(_Soulseek):
        async def search(self, query, **more):
            return [], []
    started = []
    worker = _Gone(mode="soulseek", subclients={"soulseek": itself})

    def judged(found, *_a, **_k):
        download_tasks["t1"]["status"] = "cancelled"
        return found
    deps, _ = _build_deps(soulseek=worker, matching=_FakeMatchEngine(queries=["q"]), get_valid_candidates=judged,
                          attempt_download_with_candidates=lambda *a, **k: started.append(1))
    tw.download_track_worker("t1", "b1", deps)
    assert itself.asked == [TOGETHER] and started == [] and download_tasks["t1"]["status"] == "cancelled"


@pytest.mark.parametrize("artists, asked", [
    (["BABYMETAL", "Electric Callboy"], TOGETHER),
    (["BABYMETAL", "babymetal"], ""),
    (["A", "B", "C"], "A B"),
    (["BABYMETAL", ""], ""),
    ([], ""),
])
def test_the_question(artists, asked):
    assert artists_alone_query(SimpleNamespace(artists=artists)) == asked


def test_slskd_is_told_how_many_may_answer(monkeypatch):
    """it stops at 250 people by itself, and only this search asks for more"""
    import asyncio

    from core.soulseek_client import SoulseekClient
    client, sent = SoulseekClient.__new__(SoulseekClient), []

    async def create(data):
        sent.append(data)
    monkeypatch.setattr(client, "base_url", "http://slskd", raising=False)
    monkeypatch.setattr(client, "_create_search", create, raising=False)
    asyncio.run(client._run_search("a b", 20, response_limit=1000))
    asyncio.run(client._run_search("a song", 20))
    assert sent[0]["responseLimit"] == 1000 and "responseLimit" not in sent[1]
