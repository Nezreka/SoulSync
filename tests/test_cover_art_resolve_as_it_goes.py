"""the findings of albums a run found complete were closed only when the
run ended: a whole pass on a large library takes hours, a restart cut it,
and the pass resumed after the albums it had judged, so their closes never
happened."""

from types import SimpleNamespace

from core.repair_jobs import missing_cover_art as mca


def _subjects(n):
    return [{"album_id": i, "file_id": i, "rep_path": f"/music/{i}/01.mp3",
             "album_image": "https://has/cover", "title": f"A{i}", "artist_name": "X"}
            for i in range(1, n + 1)]


def _context(stop_after):
    seen = {"n": 0}

    def check_stop():
        seen["n"] += 1
        return seen["n"] > stop_after

    return SimpleNamespace(
        db=SimpleNamespace(_get_connection=lambda: None),
        config_manager=SimpleNamespace(get=lambda key, default=None: default),
        check_stop=check_stop, wait_if_paused=lambda: False,
        update_progress=None, create_finding=None)


def _run(monkeypatch, n, stop_after, every):
    closes = []
    monkeypatch.setattr(mca, "_RESOLVE_EVERY", every)
    monkeypatch.setattr(mca, "_resolve_complete", lambda db, job, ids: closes.append(set(ids)) or len(ids))
    monkeypatch.setattr(mca, "_stored_cover_tags", lambda *a, **k: {"has_cover_art": True})
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path", lambda raw, **k: raw)
    finished = mca.MissingCoverArtJob()._scan_album_list(
        _context(stop_after), SimpleNamespace(scanned=0, skipped=0, errors=0), _subjects(n),
        None, None, None, conn=None)
    return finished, closes


def test_a_run_cut_short_has_closed_what_it_judged(monkeypatch):
    finished, closes = _run(monkeypatch, n=10, stop_after=7, every=3)
    assert finished is False
    assert set().union(*closes) == {1, 2, 3, 4, 5, 6}


def test_a_finished_run_closes_every_album_once(monkeypatch):
    finished, closes = _run(monkeypatch, n=10, stop_after=99, every=3)
    assert finished is True
    flat = [a for c in closes for a in c]
    assert sorted(flat) == list(range(1, 11))
