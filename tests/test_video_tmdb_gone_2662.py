"""#2662: a TMDB id with no page any more is never 'matched and up to date'."""

import sys
import types

import pytest

from core.video.enrichment.clients import TMDBClient
from core.video.enrichment.engine import VideoEnrichmentEngine
from core.video.enrichment.worker import VideoEnrichmentWorker
from database.video_database import VideoDatabase


class _Resp:
    def __init__(self, code, body=None):
        self.status_code = code
        self._body = body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    def json(self):
        return self._body


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _gone_tmdb(monkeypatch, find_hit=None):
    urls = []

    def get(url, **kw):
        urls.append(url)
        if "/find/" in url:
            return _Resp(200, {"movie_results": [{"id": find_hit}] if find_hit else []})
        return _Resp(404, {"status_message": "The resource you requested could not be found."})
    monkeypatch.setitem(sys.modules, "requests", types.SimpleNamespace(get=get))
    return urls


def test_client_says_the_known_id_is_gone(monkeypatch):
    _gone_tmdb(monkeypatch, find_hit=1590552)
    res = TMDBClient("KEY").match("movie", "Louis C.K. at the Dolby", 2023,
                                  known_id=1123257, imdb_id="tt27430909")
    assert not res.get("id")
    assert res["gone_id"] == 1123257
    assert res["alt_id"] == 1590552


def test_extras_for_a_gone_id_is_empty_not_an_error(monkeypatch):
    _gone_tmdb(monkeypatch)
    assert TMDBClient("KEY").extras("movie", 1123257) == {}


class _GoneClient:
    enabled = True

    def match(self, kind, title, year, known_id=None, **kw):
        return {"id": None, "gone_id": known_id, "alt_id": None}


def test_worker_flags_review_and_keeps_the_id(db):
    db.upsert_movie("plex", {"server_id": "m1", "title": "Louis", "year": 2023, "tmdb_id": 1123257,
                             "poster_url": "/keep.jpg"})
    w = VideoEnrichmentWorker(db, "tmdb", _GoneClient())
    assert w.process_one() is True
    with db.connect() as c:
        row = c.execute("SELECT tmdb_id, tmdb_match_status, poster_url FROM movies").fetchone()
    assert (row["tmdb_id"], row["tmdb_match_status"], row["poster_url"]) == (1123257, "review", "/keep.jpg")
    # a review row is the person's now: the queue never asks about it again
    assert db.enrichment_next("tmdb", 0) is None


def test_page_refresh_reports_it(db):
    db.upsert_movie("plex", {"server_id": "m1", "title": "Louis", "year": 2023, "tmdb_id": 1123257})
    with db.connect() as c:
        mid = c.execute("SELECT id FROM movies").fetchone()["id"]
    eng = VideoEnrichmentEngine(db, {"tmdb": _GoneClient()})
    res = eng.refresh_movie_art(mid, with_ratings=False, fresh=True)
    assert res["ok"] is False and res["gone_id"] == 1123257
    with db.connect() as c:
        assert c.execute("SELECT tmdb_match_status FROM movies").fetchone()[0] == "review"
