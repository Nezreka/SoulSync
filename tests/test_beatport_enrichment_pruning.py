"""Finished Beatport enrichment tasks that were never polled must expire."""
import api.beatport as bp_api


def test_prune_enrichment_tasks_drops_stale_finished_only(monkeypatch):
    clock = [10_000.0]
    monkeypatch.setattr(bp_api.time, "monotonic", lambda: clock[0])
    with bp_api._enrichment_tasks_lock:
        bp_api._enrichment_tasks.clear()
        bp_api._enrichment_tasks["abandoned_done"] = {
            "done": True,
            "tracks": [{"title": "Track 1"}],
            "updated_at": clock[0] - bp_api._ENRICHMENT_TASK_TTL_SECONDS - 10,
        }
        bp_api._enrichment_tasks["fresh_done"] = {
            "done": True,
            "tracks": [{"title": "Track 2"}],
            "updated_at": clock[0] - 30,
        }
        bp_api._enrichment_tasks["running"] = {
            "done": False,
            "tracks": None,
            "updated_at": clock[0] - bp_api._ENRICHMENT_TASK_TTL_SECONDS - 100,
        }

    try:
        bp_api._prune_enrichment_tasks()
        assert set(bp_api._enrichment_tasks) == {"fresh_done", "running"}
    finally:
        with bp_api._enrichment_tasks_lock:
            bp_api._enrichment_tasks.clear()
