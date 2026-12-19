"""client_download.current_job_dir (#2755): the folder a pack placed by hand
imports everything from. it must be the job's own folder, never the shared
download folder, and None for a single file or a job the client forgot."""

from __future__ import annotations

from types import SimpleNamespace

from core.video.client_download import current_job_dir


def _row(source="torrent", ref="abc"):
    return {"id": 1, "source": source, "client_ref": ref}


def _status(**kw):
    return lambda _src, _ref: SimpleNamespace(moving=False, **kw)


def _same(p):
    return p


def _shared(tmp_path):
    shared = tmp_path / "downloads"
    pack = shared / "Show.S01.1080p.WEB-GRP"
    pack.mkdir(parents=True)
    (pack / "Show.S01E01.mkv").write_bytes(b"x")
    (shared / "Movie.2020.1080p.mkv").write_bytes(b"x")
    return shared, pack


def test_the_jobs_own_folder(tmp_path):
    shared, pack = _shared(tmp_path)
    assert current_job_dir(_row(), get_status=_status(content_path=str(pack)),
                           resolve_path=_same) == str(pack)
    # no content path: the save path scoped by the job's name
    assert current_job_dir(_row(), get_status=_status(save_path=str(shared), name=pack.name),
                           resolve_path=_same) == str(pack)


def test_a_single_file_job_is_none(tmp_path):
    shared, _ = _shared(tmp_path)
    one = str(shared / "Movie.2020.1080p.mkv")
    assert current_job_dir(_row(), get_status=_status(content_path=one), resolve_path=_same) is None
    assert current_job_dir(_row(), get_status=_status(save_path=str(shared), name="Movie.2020.1080p.mkv"),
                           resolve_path=_same) is None


def test_a_job_the_client_forgot_is_none(tmp_path):
    assert current_job_dir(_row(), get_status=lambda _s, _r: None, resolve_path=_same) is None
    assert current_job_dir(_row(ref=""), get_status=_status(content_path=str(tmp_path)),
                           resolve_path=_same) is None
    assert current_job_dir(_row(source="soulseek"), get_status=_status(content_path=str(tmp_path)),
                           resolve_path=_same) is None


def test_never_the_shared_download_folder(tmp_path):
    shared, _ = _shared(tmp_path)
    # the client names no content path and no job: the save path is everyone's
    assert current_job_dir(_row(), get_status=_status(save_path=str(shared), name=None),
                           resolve_path=_same) is None
    # a job name that isn't there doesn't widen to the folder either
    assert current_job_dir(_row(), get_status=_status(save_path=str(shared), name="Gone.Pack"),
                           resolve_path=_same) is None
    # still moving out of the client's temp folder: not yet
    moving = lambda _s, _r: SimpleNamespace(moving=True, content_path=str(shared))  # noqa: E731
    assert current_job_dir(_row(), get_status=moving, resolve_path=_same) is None
