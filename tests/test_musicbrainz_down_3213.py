"""a source that is down is not a source that knows nothing (#3213).

musicbrainz answered 503 on and off for a night. every song and album its
worker reached was marked "not found" and left alone for 30 days, and so was
what had failed with an error."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
import requests

import core.musicbrainz_worker as mbw
from core.library2 import worker_queue as wq
from core.library2.provider_attempts import due_entities, record_attempt
from core.lookup_failures import watch_lookup_failures, watched
from database.music_database import MusicDatabase
from tests.lib2_seed import track

DOWN = requests.HTTPError("503 Server Error: Service Temporarily Unavailable")


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "down.db"))


@pytest.fixture
def worker(db):
    made = mbw.MusicBrainzWorker(db)
    made.mb_service.mb_client = MagicMock()
    return made


def _client(worker, answer):
    """every way the service asks gives ``answer``, or raises it"""
    how = {"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}
    for name in ("search_artist", "search_release", "search_recording", "get_recordings_by_isrc",
                 "get_release", "get_artist", "browse_releases"):
        setattr(worker.mb_service.mb_client, name, MagicMock(**how))


def _song(db, title="Tulou Tagaloa", **more):
    with db._get_connection() as conn:
        track_id = track(conn, "Olivia Foa'i", "Moana", title, **more)
        conn.commit()
        album_id, artist_id = conn.execute(
            "SELECT al.id, al.primary_artist_id FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id"
            " WHERE t.id = ?", (track_id,)).fetchone()
    return {"track": track_id, "album": album_id, "artist": artist_id}


def _kept(db, kind, entity_id):
    with db._get_connection() as conn:
        row = conn.execute("SELECT status, attempts FROM lib2_provider_attempts WHERE entity_type = ?"
                           " AND entity_id = ? AND service = 'musicbrainz'", (kind, entity_id)).fetchone()
    return tuple(row) if row else None


def _asked(db, hours, **where):
    """as if the last ask had been that long ago"""
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_provider_attempts SET last_attempted_at = datetime('now', ?)",
                     (f"-{hours * 60:.0f} minutes",))
        conn.commit()


def _next(db, **how):
    with db._get_connection() as conn:
        item = wq.next_pending(conn, "musicbrainz", **how)
    return (item["type"], item["id"]) if item else None


# ── the worker ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["track", "album", "artist"])
def test_nobody_there_to_ask_is_no_miss(db, worker, kind):
    ids = _song(db)
    _client(worker, DOWN)
    worker._process_item({"type": kind, "id": ids[kind], "name": "Tulou Tagaloa", "artist": "Olivia Foa'i"})
    assert _kept(db, kind, ids[kind]) == ("error", 1)
    assert worker.stats["not_found"] == 0 and worker.stats["errors"] == 1


@pytest.mark.parametrize("kind", ["track", "album", "artist"])
def test_a_real_miss_is_still_one(db, worker, kind):
    ids = _song(db)
    _client(worker, [])
    worker._process_item({"type": kind, "id": ids[kind], "name": "Tulou Tagaloa", "artist": "Olivia Foa'i"})
    assert _kept(db, kind, ids[kind]) == ("not_found", 1)
    assert worker.stats["not_found"] == 1 and worker.stats["errors"] == 0


def test_the_song_is_asked_for_again_the_same_night(db, worker):
    ids = _song(db)
    with db._get_connection() as conn:
        for kind in ("artist", "album"):
            record_attempt(conn, entity_type=kind, entity_id=ids[kind], service="musicbrainz", status="matched")
        conn.commit()
    _client(worker, DOWN)
    worker._process_item(worker._get_next_item())
    assert worker._get_next_item() is None
    _asked(db, 3)
    assert worker._get_next_item()["id"] == ids["track"]


def test_a_year_of_misses_does_not_make_the_first_outage_a_long_one(db, worker):
    ids = _song(db)
    with db._get_connection() as conn:
        for kind in ("artist", "album"):
            record_attempt(conn, entity_type=kind, entity_id=ids[kind], service="musicbrainz", status="matched")
        for _ in range(12):
            record_attempt(conn, entity_type="track", entity_id=ids["track"], service="musicbrainz",
                           status="not_found")
        conn.commit()
    _asked(db, 24 * 40)
    _client(worker, DOWN)
    worker._process_item(worker._get_next_item())
    assert _kept(db, "track", ids["track"]) == ("error", 1)
    _asked(db, 3)
    worker._process_item(worker._get_next_item())
    assert _kept(db, "track", ids["track"]) == ("error", 2)
    _asked(db, 3)
    assert worker._get_next_item() is None
    _asked(db, 5)
    assert worker._get_next_item()["id"] == ids["track"]


def test_a_group_lookup_nobody_answered_is_due_the_same_day(db, worker):
    ids = _song(db)
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET musicbrainz_id = '11111111-1111-4111-8111-111111111111'")
        conn.commit()
    due = lambda: [row[0] for row in db._get_connection().execute(  # noqa: E731
        "SELECT musicbrainz_release_group_attempted FROM lib2_albums WHERE id = ?", (ids["album"],))][0]
    item = {"type": "album_group", "id": ids["album"], "name": "Moana",
            "release_id": "11111111-1111-4111-8111-111111111111"}
    _client(worker, DOWN)
    worker._process_item(item)
    again = datetime.fromisoformat(due()) + timedelta(days=worker.retry_days) - datetime.now()
    assert timedelta(hours=5) < again < timedelta(hours=7)
    _client(worker, {"id": "x"})
    worker._process_item(item)
    again = datetime.fromisoformat(due()) + timedelta(days=worker.retry_days) - datetime.now()
    assert again > timedelta(days=29)


def _wish(db, number):
    import json
    with db._get_connection() as conn:
        conn.execute("INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, profile_id) VALUES (?, ?, 1)",
                     (f"w{number}", json.dumps({"name": f"Song {number}", "artists": [{"name": "The Testers"}],
                                                "album": {"name": "Album W", "artists": [{"name": "The Testers"}]}})))
        conn.commit()
        return conn.execute("SELECT MAX(id) FROM wishlist_tracks").fetchone()[0]


def test_a_wishlist_album_waits_hours_and_its_siblings_are_not_told_no(db, worker):
    first, second = _wish(db, 1), _wish(db, 2)
    state = lambda: [row[0] for row in db._get_connection().execute(  # noqa: E731
        "SELECT musicbrainz_match_status FROM wishlist_tracks ORDER BY id")]
    _client(worker, DOWN)
    worker._process_item(worker._get_next_item())
    assert state() == ["error", None]
    _client(worker, [])
    worker._process_item(worker._get_next_item())  # the other one asks for itself
    assert state() == ["error", "not_found"]

    with db._get_connection() as conn:
        conn.execute("UPDATE wishlist_tracks SET musicbrainz_last_attempted = ?",
                     (datetime.now() - timedelta(hours=7),))
        conn.commit()
    item = worker._get_next_item()
    assert (item["type"], item["id"]) == ("wishlist", first) and second


def test_three_without_an_answer_and_the_queue_waits(db, worker, monkeypatch):
    slept = []
    monkeypatch.setattr(mbw, "interruptible_sleep", lambda _event, seconds: slept.append(seconds))
    ids = _song(db)
    item = {"type": "track", "id": ids["track"], "name": "Tulou Tagaloa", "artist": "Olivia Foa'i"}

    def go(answer, times=1):
        _client(worker, answer)
        for _ in range(times):
            worker._process_item(item)
            worker._wait_while_down()

    go(DOWN, 2)
    assert slept == []
    go(DOWN, 7)
    assert slept == [30, 60, 120, 240, 480, 900, 900]
    go([], 1)
    go(DOWN, 2)
    assert len(slept) == 7  # an answer starts the count again


# ── what the worker before this left behind ─────────────────────────────────

def test_old_misses_nobody_answered_are_released_once(db, worker):
    asked, unasked, late = (_song(db, title) for title in ("Asked", "Unasked", "Long Ago"))
    with db._get_connection() as conn:
        for ids in (asked, unasked, late):
            record_attempt(conn, entity_type="track", entity_id=ids["track"], service="musicbrainz",
                           status="not_found")
        record_attempt(conn, entity_type="track", entity_id=unasked["track"], service="deezer", status="not_found")
        record_attempt(conn, entity_type="album", entity_id=asked["album"], service="musicbrainz", status="not_found")
        conn.execute("UPDATE lib2_provider_attempts SET last_attempted_at = datetime('now', '-40 days')"
                     " WHERE entity_type = 'track' AND entity_id = ?", (late["track"],))
        conn.commit()
    worker.mb_service._save_to_cache("recording", "Asked", "Olivia Foa'i", None, None, 0)

    assert mbw.forget_unasked(db) == 2
    assert _kept(db, "track", asked["track"]) == ("not_found", 1)
    assert _kept(db, "track", unasked["track"]) is None
    assert _kept(db, "album", asked["album"]) is None  # its title was never looked up
    assert _kept(db, "track", late["track"]) == ("not_found", 1)
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_provider_attempts WHERE service = 'deezer'").fetchone()[0] == 1
        record_attempt(conn, entity_type="track", entity_id=unasked["track"], service="musicbrainz",
                       status="not_found")
        conn.commit()
    assert mbw.forget_unasked(db) == 0
    assert _kept(db, "track", unasked["track"]) == ("not_found", 1)


# ── every source ────────────────────────────────────────────────────────────

def _answers(monkeypatch, *statuses):
    """what the next requests of any client get, None: no connection"""
    import core.lookup_failures as lf
    lf._install()
    left = list(statuses)

    def send(_self, request, *_args, **_kwargs):
        status = left.pop(0)
        if status is None:
            raise requests.ConnectionError("no route")
        response = requests.Response()
        response.status_code, response._content, response.url, response.request = status, b"{}", request.url, request
        return response

    monkeypatch.setattr(lf, "_send", send)


def _recorded(db, service, track_id, urls):
    @watched
    def look():
        for url in urls:
            try:
                requests.get(url, timeout=1)
            except requests.RequestException:
                pass
        with db._get_connection() as conn:
            record_attempt(conn, entity_type="track", entity_id=track_id, service=service, status="not_found")
            conn.commit()
            return conn.execute("SELECT status FROM lib2_provider_attempts WHERE service = ?", (service,)).fetchone()[0]
    return look()


@pytest.mark.parametrize("service, statuses, urls, kept", [
    ("deezer", (503,), "a", "error"),
    ("deezer", (429,), "a", "error"),
    ("deezer", (None,), "a", "error"),
    ("deezer", (200, 500), "ab", "error"),      # one of two questions went unanswered
    ("deezer", (503, 200), "aa", "not_found"),  # the same one, answered at the second try
    ("deezer", (404,), "a", "not_found"),
    ("deezer", (400,), "a", "not_found"),       # a no to this request, not "come back later"
    ("deezer", (200,), "a", "not_found"),
    ("deezer", (403,), "a", "error"),           # nothing would ever ask for it again
    ("genius", (403,), "a", "skipped"),         # asked again with a new token (#3185)
])
def test_what_an_empty_answer_is_kept_as(db, monkeypatch, service, statuses, urls, kept):
    ids = _song(db)
    _answers(monkeypatch, *statuses)
    assert _recorded(db, service, ids["track"], [f"http://api.test/{one}" for one in urls]) == kept


def test_a_match_stays_one_whatever_else_failed(db):
    ids = _song(db)
    with watch_lookup_failures() as asked, db._get_connection() as conn:
        asked.failed("cover art")
        record_attempt(conn, entity_type="track", entity_id=ids["track"], service="deezer", status="matched")
        conn.commit()
        assert conn.execute("SELECT status FROM lib2_provider_attempts").fetchone()[0] == "matched"


@pytest.mark.parametrize("name", ["amazon", "audiodb", "bandcamp", "deezer", "discogs", "genius", "hydrabase",
                                  "itunes", "jiosaavn", "lastfm", "musicbrainz", "qobuz", "spotify", "tidal"])
def test_every_worker_listens(name, monkeypatch):
    import importlib

    import core.lookup_failures as lf
    module = importlib.import_module(f"core.{name}_worker")
    made = next(one for key, one in vars(module).items()
                if key.endswith("Worker") and getattr(one, "__module__", "") == module.__name__)
    seen = []

    class Item(dict):
        def __getitem__(self, key):
            seen.append(getattr(lf._active, "watcher", None) is not None)
            return super().__getitem__(key)

        get = lambda self, key, default=None: self[key] if key in self else default  # noqa: E731

    it = made.__new__(made)
    it.stats = {"errors": 0, "not_found": 0, "matched": 0, "pending": 0}
    it.get_ws_and_lock = lambda: (None, None)
    try:
        it._process_item(Item(type="nothing", id=1, name="x"))
    except Exception:  # noqa: BLE001, S110 - only who was listening matters
        pass
    if name == "hydrabase":  # asks over a websocket, its item is a plain query
        assert hasattr(made._process_item, "__wrapped__")
    else:
        assert seen and seen[-1]  # the first looks are the log's
    assert getattr(lf._active, "watcher", None) is None


# ── how long an error waits ─────────────────────────────────────────────────

def _errors(db, ids, times):
    with db._get_connection() as conn:
        for kind in ("artist", "album"):
            record_attempt(conn, entity_type=kind, entity_id=ids[kind], service="musicbrainz", status="matched")
        for _ in range(times):
            record_attempt(conn, entity_type="track", entity_id=ids["track"], service="musicbrainz", status="error")
        conn.commit()


@pytest.mark.parametrize("times, hours", [(1, 2), (2, 4), (3, 8), (6, 64), (9, 512), (10, 720), (40, 720)])
def test_an_error_waits_twice_as_long_each_time_and_never_longer_than_a_miss(db, times, hours):
    ids = _song(db)
    _errors(db, ids, times)
    _asked(db, hours - 0.5)
    assert _next(db) is None
    with db._get_connection() as conn:
        assert due_entities(conn, entity_type="track", service="musicbrainz") == []
    _asked(db, hours + 0.5)
    assert _next(db) == ("track", ids["track"])
    with db._get_connection() as conn:
        assert due_entities(conn, entity_type="track", service="musicbrainz") == [ids["track"]]


def test_a_shorter_window_is_the_longest_an_error_waits(db):
    ids = _song(db)
    _errors(db, ids, 8)
    _asked(db, 25)
    assert _next(db) is None
    assert _next(db, retry_after_days=1) == ("track", ids["track"])
    _asked(db, 0.1)
    assert _next(db, retry_after_days=0) == ("track", ids["track"])


def test_a_miss_still_waits_its_month(db):
    ids = _song(db)
    _errors(db, ids, 0)
    with db._get_connection() as conn:
        record_attempt(conn, entity_type="track", entity_id=ids["track"], service="musicbrainz", status="not_found")
        conn.commit()
    _asked(db, 29 * 24)
    assert _next(db) is None
    _asked(db, 31 * 24)
    assert _next(db) == ("track", ids["track"])


def test_the_walk_for_errors_seeks_on_the_due_index(db):
    def plan(status):
        with db._get_connection() as conn:
            return " ".join(str(row[3]) for row in conn.execute(
                "EXPLAIN QUERY PLAN " + wq._pending_sql("track", (status,), False, "musicbrainz", "retry")
                + " LIMIT 1", wq._params("track", "musicbrainz", 30)))
    assert "idx_lib2_provider_attempts_due (entity_type=? AND service=? AND status=? AND last_attempted_at<?)" \
        in plan("error")
    assert plan("error") == plan("not_found")


def test_the_shared_count_knows_the_errors_wait(db, monkeypatch):
    """the numbers on the page, from the one pass for every service and moved on
    by each attempt, are what the queue would hand out"""
    songs = [_song(db, f"Song {n}") for n in range(8)]
    with db._get_connection() as conn:
        for n, ids in enumerate(songs):
            for _ in range(n % 4 + 1):
                record_attempt(conn, entity_type="track", entity_id=ids["track"], service="musicbrainz",
                               status="error" if n < 6 else "not_found")
            conn.execute("UPDATE lib2_provider_attempts SET last_attempted_at = datetime('now', ?) WHERE entity_id = ?"
                         " AND entity_type = 'track'", (f"-{n * 2 + 3} hours", ids["track"]))
        conn.commit()
        monkeypatch.setattr(wq, "PROGRESS_SNAPSHOT_TTL", 120.0)
        monkeypatch.setattr(wq, "PENDING_COUNT_TTL", 30.0)
        wq._reset_progress_snapshots()
        try:
            exact = lambda: wq._pending_count(  # noqa: E731
                conn, "musicbrainz", retry_after_days=30, entity_types=("track",),
                retry_statuses=("not_found", "error"), require_provider_id=False)
            shared = lambda: wq.pending_count(conn, "musicbrainz", entity_types=("track",))  # noqa: E731
            assert shared() == exact() and 0 < exact() < 6
            before = exact()
            due = wq.next_pending(conn, "musicbrainz", entity_types=("track",))
            record_attempt(conn, entity_type="track", entity_id=due["id"], service="musicbrainz", status="error")
            conn.commit()
            assert shared() == exact() == before - 1
        finally:
            wq._reset_progress_snapshots()
