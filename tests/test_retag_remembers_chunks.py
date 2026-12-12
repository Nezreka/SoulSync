"""Library Re-tag remembers each finished chunk's albums as judged, so a whole
pass cut short (a restart, a stop) goes on from the next chunk: a first pass of
a 1.2M-file library takes days and recorded nothing until its very end."""

from types import SimpleNamespace

from core.repair_jobs import library_retag as lr


class _Changes:
    def __init__(self):
        self.checked_ids = []

    def checked(self, album_ids):
        self.checked_ids.append(sorted(album_ids))


def _context(changes):
    return SimpleNamespace(
        config_manager=SimpleNamespace(get=lambda key, default=None: default),
        album_changes=changes, db=None,
        check_stop=lambda: False, wait_if_paused=lambda: False)


def _run(monkeypatch, stop_on_chunk=None):
    job = lr.LibraryRetagJob()
    chunks = [[{'album_id': 1}, {'album_id': 2}], [{'album_id': 3}], [{'album_id': 4}]]

    def fake_chunks(context, on_plan=None):
        for chunk in chunks:
            job._chunk_albums = {s['album_id'] for s in chunk}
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
    return changes.checked_ids


def test_every_finished_chunk_is_remembered(monkeypatch):
    assert _run(monkeypatch) == [[1, 2], [3], [4]]


def test_a_chunk_cut_short_is_not_remembered(monkeypatch):
    assert _run(monkeypatch, stop_on_chunk=2) == [[1, 2]]
