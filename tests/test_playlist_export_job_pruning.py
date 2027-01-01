"""Finished playlist export jobs (and their JSPF payloads) must expire."""
import api.artist_watchlist as aw


def test_prune_playlist_export_jobs_drops_stale_finished_only(monkeypatch):
    clock = [10_000.0]
    monkeypatch.setattr(aw.time, "monotonic", lambda: clock[0])
    with aw._playlist_export_jobs_lock:
        aw._playlist_export_jobs.clear()
        aw._playlist_export_jobs["old_done"] = {
            "phase": "done",
            "jspf": {"playlist": {"track": [{"title": "x"}]}},
            "updated_at": clock[0] - aw._PLAYLIST_EXPORT_JOB_TTL_SECONDS - 10,
        }
        aw._playlist_export_jobs["old_error"] = {
            "phase": "error",
            "updated_at": clock[0] - aw._PLAYLIST_EXPORT_JOB_TTL_SECONDS - 10,
        }
        aw._playlist_export_jobs["fresh_done"] = {
            "phase": "done",
            "jspf": {"playlist": {"track": []}},
            "updated_at": clock[0] - 60,
        }
        aw._playlist_export_jobs["still_running"] = {
            "phase": "resolving",
            "updated_at": clock[0] - aw._PLAYLIST_EXPORT_JOB_TTL_SECONDS - 100,
        }

    try:
        aw._prune_playlist_export_jobs()
        assert set(aw._playlist_export_jobs) == {"fresh_done", "still_running"}
    finally:
        with aw._playlist_export_jobs_lock:
            aw._playlist_export_jobs.clear()


def test_a_finished_export_keeps_its_name_in_any_script():
    from flask import Flask
    from werkzeug.http import parse_options_header

    app = Flask(__name__)
    # the view itself, without the permission wrapper
    view = aw.playlist_export_download
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    for title, file_name in (("My Mix", "My_Mix.jspf"), ("夜の散歩", "夜の散歩.jspf"), ("Мои песни", "Мои_песни.jspf")):
        with aw._playlist_export_jobs_lock:
            aw._playlist_export_jobs["named"] = {"phase": "done", "title": title, "jspf": {"playlist": {"track": []}}}
        try:
            with app.test_request_context():
                resp = view("named")
        finally:
            with aw._playlist_export_jobs_lock:
                aw._playlist_export_jobs.pop("named", None)
        said = resp.headers["Content-Disposition"]
        said.encode("latin-1")  # gunicorn does this to every header and hangs up when it can't
        assert parse_options_header(said) == ("attachment", {"filename": file_name})
