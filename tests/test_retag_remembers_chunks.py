"""Library Re-tag remembers each finished chunk's albums as judged, so a whole
pass cut short (a restart, a stop) goes on from the next chunk: a first pass of
a 1.2M-file library takes days and recorded nothing until its very end."""

from types import SimpleNamespace

from core.repair_jobs import library_retag as lr


class _Changes:
    def __init__(self):
        self.checked_ids = []

    def checked(self, album_ids, judged_files=None):
        self.checked_ids.append(sorted(album_ids))
        self.judged = getattr(self, 'judged', []) + [judged_files]


def _context(changes):
    return SimpleNamespace(
        config_manager=SimpleNamespace(get=lambda key, default=None: default),
        album_changes=changes, db=None,
        check_stop=lambda: False, wait_if_paused=lambda: False)


def _run(monkeypatch, stop_on_chunk=None):
    job = lr.LibraryRetagJob()
    chunks = [[{'album_id': 1, 'file_id': 11}, {'album_id': 2, 'file_id': 21}],
              [{'album_id': 3, 'file_id': 31}], [{'album_id': 4, 'file_id': 41}]]

    def fake_chunks(context, on_plan=None):
        for chunk in chunks:
            job._chunk_albums = {s['album_id'] for s in chunk}
            job._chunk_files = lr.judged_files(chunk)
            yield chunk
    calls = []

    def fake_scan_chunk(context, subjects, result, *a, **k):
        calls.append(subjects)
        return stop_on_chunk is not None and len(calls) == stop_on_chunk

    monkeypatch.setattr(job, '_subject_chunks', fake_chunks)
    monkeypatch.setattr(job, '_scan_chunk', fake_scan_chunk)
    monkeypatch.setattr(lr, 'stop_or_pause', lambda context: False)
    monkeypatch.setattr('core.library2.retag.retag_options', lambda settings: {'depth': 'full'})
    monkeypatch.setattr('core.library2.tag_fill.fill_mode', lambda cm: 'off')
    monkeypatch.setattr('core.library2.tag_fill.now_batch', lambda kind: 'b')
    monkeypatch.setattr(lr, 'scope_findings_only', lambda context: False)
    changes = _Changes()
    job.scan(_context(changes))
    _run.judged = getattr(changes, 'judged', [])
    return changes.checked_ids


def test_every_finished_chunk_is_remembered(monkeypatch):
    assert _run(monkeypatch) == [[1, 2], [3], [4]]


def test_a_chunk_cut_short_is_not_remembered(monkeypatch):
    assert _run(monkeypatch, stop_on_chunk=2) == [[1, 2]]


def test_the_files_each_chunk_judged_are_passed_on(monkeypatch):
    _run(monkeypatch)
    assert _run.judged == [{1: {11}, 2: {21}}, {3: {31}}, {4: {41}}]


def test_judged_files_skips_subjects_without_ids():
    assert lr.judged_files([{'album_id': 1, 'file_id': 11}, {'album_id': 1, 'file_id': 12},
                            {'album_id': None, 'file_id': 5}, {'album_id': 2}]) == {1: {11, 12}}
