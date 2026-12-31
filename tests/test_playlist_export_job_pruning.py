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
