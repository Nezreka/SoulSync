"""Regression tests for gating video background jobs when video is disabled (#2523)."""

from __future__ import annotations

from core.video.preview_thumbs_job import ThumbsJob


class _FakeVideoDB:
    def __init__(self, settings=None):
        self._settings = dict(settings or {})

    def get_setting(self, key, default=None):
        return self._settings.get(key, default)


def test_thumbs_job_disabled_when_video_master_off():
    db = _FakeVideoDB()
    state = {"video_on": False}
    job = ThumbsJob(db, video_enabled_check=lambda: state["video_on"])
    assert job.enabled() is False

    state["video_on"] = True
    assert job.enabled() is True


def test_thumbs_job_set_video_enabled_check_fail_closed():
    db = _FakeVideoDB()
    job = ThumbsJob(db)
    assert job.enabled() is True

    job.set_video_enabled_check(lambda: False)
    assert job.enabled() is False

    def _boom():
        raise RuntimeError("db unavailable")

    job.set_video_enabled_check(_boom)
    assert job.enabled() is False


def test_marker_job_disabled_when_video_master_off():
    from core.video.markers.job import MarkerJob

    db = _FakeVideoDB({"video_markers_enabled": "1"})
    state = {"video_on": False}
    job = MarkerJob(db, video_enabled_check=lambda: state["video_on"])
    assert job.enabled() is False

    state["video_on"] = True
    assert job.enabled() is True

    job.set_video_enabled_check(lambda: False)
    assert job.enabled() is False
