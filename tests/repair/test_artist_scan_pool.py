"""Artist-only repair uses a bounded Deezer pool and verifies each namesake."""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import requests

from core import deezer_throttle, outage
from core.api_call_tracker import api_call_tracker
from core.lookup_failures import watch_lookup_failures
from core.metadata import artist_artwork as art
from core.repair_jobs.empty_lookup_memory import EmptyLookupMemory
from core.repair_jobs.missing_cover_art import MissingCoverArtJob


@pytest.fixture
def wire(monkeypatch):
    state = SimpleNamespace(calls=[], closes=[], slots=[], waits=[], payloads=[])
    monkeypatch.setattr(deezer_throttle, "wait_for_slot", lambda: state.slots.append(1))
    monkeypatch.setattr(deezer_throttle, "note_quota_exceeded", lambda retry_after=None: state.waits.append(retry_after))
    monkeypatch.setattr(api_call_tracker, "record_call", lambda *args: None)
    monkeypatch.setattr(outage, "blocked", lambda key: False)
    monkeypatch.setattr(outage, "call", lambda key, fn, *a, **kw: fn(*a, **kw))
    close = requests.Session.close

    def closed(session):
        state.closes.append(session)
        close(session)

    def get(session, url, *, params, timeout):
        assert not session.cookies and session.verify and timeout == art.TIMEOUT
        session.cookies.set("previous", "do-not-keep")
        state.calls.append((session, url, params))
        reply = state.payloads.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            response = requests.Response()
            response.status_code = reply
            response.headers["Retry-After"] = "45"
            return response
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: reply)

    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr(requests.Session, "close", closed)
    return state


def test_scan_reuses_requests_but_checks_album_evidence_each_time(wire):
    wire.payloads.extend([
        {"data": [{"id": i, "name": "Twin", "picture_xl": f"https://example.org/{i}"} for i in (1, 2)]},
        {"data": [{"title": "One"}]}, {"data": [{"title": "Two"}]},
        {"data": []},
    ])
    with art.artist_scan():
        assert art.deezer_photo_by_name("Twin", expected_albums=["One"]) == ["https://example.org/1"]
        assert art.deezer_photo_by_name("Twin", expected_albums=["Two"]) == ["https://example.org/2"]
        assert art.deezer_photo_by_name("Twin") == []
        assert not wire.closes
    first = wire.calls[0][0]
    assert len(wire.calls) == len(wire.slots) == 3
    assert all(call[0] is first for call in wire.calls)
    assert wire.closes == [first]
    with pytest.raises(InterruptedError), art.artist_scan():
        assert not art.deezer_photo_by_name("Twin")
        raise InterruptedError
    assert len(wire.closes) == 2 and wire.closes[1] is not first
    assert len(wire.calls) == 4
    assert art._scan_api.get() is None


@contextmanager
def _pass(memory):
    job = MissingCoverArtJob()
    job._artist_memory = memory
    with watch_lookup_failures() as health, art.artist_scan():
        job._artist_health = health
        yield lambda albums: job._artist_photo_finding(
            SimpleNamespace(create_finding=None), None, art, 42, "Twin", "", "", albums)


@pytest.mark.parametrize("error", [requests.Timeout(), 429, 503, {"error": {"code": 4}}, {},
                                   {"data": [None]}, {"data": [{"name": "Twin"}]}])
def test_failures_do_not_suppress_retries_or_turn_into_misses(wire, error):
    memory = EmptyLookupMemory(None, "artist-test", 1)
    wire.payloads.extend([error, {"data": []}, {"data": []}])
    with _pass(memory) as ask:
        ask(["One"])
        ask(["One"])
        assert len(wire.calls) == 2
    with _pass(memory) as ask:
        ask(["One"])
        assert len(wire.calls) == 2
        ask(["Two"])
        assert len(wire.calls) == 3
    if error == 429:
        assert wire.waits == ["45"]
    if isinstance(error, dict) and "error" in error:
        assert wire.waits == [None]


def test_failed_album_check_is_not_a_negative_artist_result(wire):
    memory = EmptyLookupMemory(None, "artist-test", 1)
    search = {"data": [{"id": 13, "name": "Twin", "picture_xl": "https://example.org/photo"}]}
    wire.payloads.extend([search, requests.ConnectionError(), {"data": [{"title": "One"}]}])
    with _pass(memory) as ask:
        ask(["One"])
        ask(["One"])
    assert len(wire.calls) == 3 and not memory._rows
