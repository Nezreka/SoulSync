"""a job that finds its own work again on every run (Quality Info Backfill:
only the files still missing their quality facts) takes turns like the long
album passes, instead of holding the repair queue for the whole first run."""

from core.repair_jobs.base import JobResult, RepairJob
from core.repair_jobs.quality_info_backfill import QualityInfoBackfillJob
from core.repair_worker import RepairWorker
from tests.library2.test_native_duplicate_review import library, copy  # noqa: F401


class _Backfill(RepairJob):
    job_id = "quality_info_backfill"
    display_name = "Backfill"
    default_enabled = True
    resumes_by_itself = True
    left = None
    turns = None

    def scan(self, context):
        result = JobResult()
        type(self).turns.append(context.slice_ends is not None)
        while type(self).left:
            type(self).left.pop()
            if context.slice_ends is not None:
                context.slice_ends = 0.0    # one item per turn
            if type(self).left and context.slice_over():
                result.end_slice()
                return result
        return result


def _worker(library, monkeypatch):
    w = RepairWorker(library[0])
    w._jobs = {"quality_info_backfill": _Backfill()}
    w._jobs_loaded = True
    w.enabled = True
    monkeypatch.setattr(w, "_ensure_jobs_loaded", lambda: None)
    monkeypatch.setattr(w, "retire_vanished_findings", lambda *a, **k: None)
    return w


def test_the_run_gives_way_and_goes_on_by_itself(library, monkeypatch):
    _Backfill.left, _Backfill.turns = [1, 2, 3], []
    worker = _worker(library, monkeypatch)
    worker._run_job("quality_info_backfill", forced=True)
    assert _Backfill.left == [1, 2] and "quality_info_backfill" in worker._unfinished
    while worker._maybe_continue_pass():
        pass
    assert _Backfill.left == [] and not worker._unfinished
    assert _Backfill.turns == [True, True, True]


def test_a_job_that_cannot_go_on_by_itself_gets_no_turn(library, monkeypatch):
    _Backfill.left, _Backfill.turns = [1, 2], []
    monkeypatch.setattr(_Backfill, "resumes_by_itself", False)
    worker = _worker(library, monkeypatch)
    worker._run_job("quality_info_backfill", forced=True)
    assert _Backfill.turns == [False] and not worker._unfinished


def test_the_backfill_stops_between_batches_when_its_turn_is_over(library, monkeypatch):
    for n in range(3):
        copy(library, album=f"A{n}")
    from core.repair_jobs import quality_info_backfill as qib
    monkeypatch.setattr(qib, "_candidate_file_ids", lambda conn: list(range(1, 451)))
    probed = []
    import core.library2.scan as scan
    monkeypatch.setattr(scan, "rescan_files",
                        lambda db, file_ids: probed.append(len(file_ids)) or {"updated": 0, "scanned": len(file_ids)})
    monkeypatch.setattr(qib, "_record_misses", lambda db, ids: 0)

    class _Ctx:
        db = library[0]
        update_progress = report_progress = None
        slice_ends = 0.0

        def check_stop(self):
            return False

        def wait_if_paused(self):
            return False

        def slice_over(self):
            return True

    assert QualityInfoBackfillJob.resumes_by_itself is True
    result = QualityInfoBackfillJob().scan(_Ctx())
    assert probed == [200] and result.unfinished
