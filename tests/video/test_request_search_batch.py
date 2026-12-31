"""The Requests page should read search state once for the whole page."""
from contextlib import closing

from core.requests import video_progress
from database.video_database import VideoDatabase


def test_batched_request_searches(tmp_path, monkeypatch):
    db = VideoDatabase(str(tmp_path / "video.db"))
    with closing(db._get_connection()) as c, c:
        c.executemany("""
            INSERT INTO video_wishlist
             (title,kind,tmdb_id,profile_id,season_number,episode_number,status,
              search_attempts,last_search_at,last_refusal,awaiting_selection,air_date)
            VALUES ('title',?,8,?,1,?,?,?,?,?,?,?)
        """, [
            ("movie", 1, None, "wanted", 2, "2026-01-01", "movie", 0, None),
            ("episode", 1, 1, "wanted", 1, "2026-01-02", "older", 0, "2999-01-01"),
            ("episode", 1, 2, "monitored", 4, "2026-01-03", "newer", 0, None),
            ("episode", 1, 3, "wanted", 3, "2026-01-04", "", 0, None),
            ("episode", 1, 4, "wanted", 99, "2026-01-05", "held", 1, None),
            ("episode", 1, 5, "failed", 99, "2026-01-06", "failed", 0, None),
            ("episode", 1, 6, "downloaded", 99, "2026-01-07", "done", 0, None),
            ("episode", 2, 1, "wanted", 6, "2026-01-08", "private", 0, None),
        ])

    def request(kind, pid=1, ep=1):
        return dict(kind=kind, profile_id=pid, tmdb_id=8, season_number=1, episode_number=ep,
                    status="approved", state="on_the_way")

    rows = [request("show"), request("episode"), request("movie"), request("episode", 2),
            request("episode", ep=9), request("movie", 2)]
    states = db.request_search_states(rows)
    assert states[0] == dict(wanted=3, unreleased=2, searches=4, last_search_at="2026-01-04", refusal="newer")
    assert states[1] == dict(wanted=1, unreleased=1, searches=1, last_search_at="2026-01-02", refusal="older")
    assert states[2]["refusal"] == "movie"
    assert states[3]["refusal"] == "private"
    assert states[4] == states[5] == dict(wanted=0, unreleased=0, searches=0, last_search_at=None, refusal=None)
    assert states[0] == db.request_search_state("show", 8, profile_id=1)

    progress = [request("show"), request("show", 2), request("show", 3)]
    db.annotate_request_progress(progress)
    assert progress[0]["progress"] == dict(wanted=4, failed=1, owned=0, total=5, upgrading=0)
    assert progress[1]["progress"]["wanted"] == 1
    assert progress[2]["progress"]["total"] == 0

    opened, statements = [], []
    connect = db._get_connection

    def counted():
        opened.append(1)
        conn = connect()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(db, "_get_connection", counted)
    monkeypatch.setattr("core.automation.handlers.video_process_wishlist.drain_next_run", lambda media: None)
    page = rows + [request("movie") for _ in range(140)]
    video_progress.annotate(db, page, active=[])
    assert len(opened) == 1
    assert len([s for s in statements if "FROM video_wishlist" in s]) == 4
    assert page[-1]["search"] == page[2]["search"]
    assert page[-1]["search"]["refusal"] == "movie"
    assert page[3]["search"]["refusal"] == "private"
