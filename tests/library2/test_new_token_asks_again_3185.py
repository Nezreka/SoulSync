"""a search that was refused is no "not found", and a new token asks again what
the old one could not (#3185, #3186)."""

from __future__ import annotations

from contextlib import closing

import pytest

from core.library2 import match_status, provider_attempts as attempts
from core.lookup_failures import REFUSED, report_lookup_failure

from .test_discogs_worker_on_lib2 import worker  # noqa: F401 - the fixture


def _status(instance, service="discogs"):
    with closing(instance.db._get_connection()) as conn:
        found = attempts.attempt_state(conn, entity_type="artist", entity_id=1)
    return (found.get(service) or {}).get("status")


class _Refused:
    token = ""

    def _fetch_and_cache_artist(self, _id):
        return None

    def search_artists(self, *_a, **_k):
        report_lookup_failure(REFUSED)
        return []


class _Empty(_Refused):
    def search_artists(self, *_a, **_k):
        return []


@pytest.mark.parametrize(("client", "status"), [(_Refused, "skipped"), (_Empty, "not_found")])
def test_only_an_answer_makes_it_not_found(worker, client, status):  # noqa: F811
    worker.client = client()
    worker._process_item({"type": "artist", "id": 1, "name": "Rone"})
    assert _status(worker) == status


def _write(worker, status, service="discogs", entity="artist"):  # noqa: F811
    with closing(worker.db._get_connection()) as conn:
        attempts.record_attempt(conn, entity_type=entity, entity_id=1, service=service, status=status)
        conn.commit()


@pytest.mark.parametrize(("not_found", "left"), [(True, {"tidal"}), (False, {"tidal", "discogs"})])
def test_ask_again_leaves_the_rest_alone(worker, not_found, left):  # noqa: F811
    _write(worker, "not_found")
    _write(worker, "not_found", service="tidal")
    _write(worker, "skipped", entity="album")
    with closing(worker.db._get_connection()) as conn:
        assert attempts.ask_again(conn, "discogs", not_found=not_found, batch=1) == (2 if not_found else 1)
        assert set(attempts.attempt_state(conn, entity_type="artist", entity_id=1)) == left
        assert not attempts.attempt_state(conn, entity_type="album", entity_id=1)


def test_a_match_is_never_asked_again(worker):  # noqa: F811
    _write(worker, "matched")
    with closing(worker.db._get_connection()) as conn:
        assert attempts.ask_again(conn, "discogs", not_found=True) == 0


@pytest.mark.parametrize(("before", "after", "wanted"), [
    ("", "new", "all"), ("old", "new", "refused"), ("old", "old", ""), ("old", "", "")])
def test_a_saved_token_decides_what_is_asked_again(worker, monkeypatch, before, after, wanted):  # noqa: F811
    from core import discogs_worker

    class Client:
        def __init__(self, token=None):
            self.token = after if token is None else token

    monkeypatch.setattr(discogs_worker, "DiscogsClient", Client)
    worker.client = kept = Client(before)
    worker._init_client()
    assert worker._ask_again == wanted
    assert worker.client.token == after
    # another setting was saved: the client in use stays
    assert (worker.client is kept) == (before == after)


@pytest.mark.parametrize(("available", "status"), [({"deezer"}, "pending"), ({"discogs"}, "not_found"), (None, "not_found")])
def test_without_a_token_the_chip_is_not_red(worker, available, status):  # noqa: F811
    _write(worker, "not_found")
    with closing(worker.db._get_connection()) as conn:
        chips = match_status.entity_match_status(conn, "artist", 1, available_services=available)
    assert next(chip for chip in chips if chip["service"] == "discogs")["status"] == status
