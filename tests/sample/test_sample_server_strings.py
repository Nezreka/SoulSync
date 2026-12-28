"""The Sample Studio server-side strings: translated at the boundary, never lost.

`api/sample.py`, `core/sample/worker.py` and the stems payload emit a few
sentences through `tr()`. Those calls have no `t()` call site in the frontend,
so the collector and the parity gate never see them — pin the catalog entries
here.
"""

from __future__ import annotations

from core import i18n
from core.sample import worker

SERVER_KEYS = [
    "sampleStudio.server.analysisNotReachable",
    "sampleStudio.server.bpmNeededForDelay",
    "sampleStudio.server.bpmNeededForStretch",
    "sampleStudio.server.formatNotAllowed",
    "sampleStudio.server.nameRequired",
    "sampleStudio.server.nameTooLong",
    "sampleStudio.server.selectionTooLong",
    "sampleStudio.server.stemsMissing",
    "sampleStudio.server.stemsUnavailable",
    "sampleStudio.server.unreachable",
] + [f"sampleStudio.server.stem.{s}" for s in ("drums", "vocals", "bass", "other")]


def test_every_server_key_exists_in_both_locales():
    for key in SERVER_KEYS:
        assert i18n.translate("en", key) != key, key
        assert i18n.translate("ru", key) != key, key


def test_the_stem_labels_are_translated():
    assert i18n.translate("en", "sampleStudio.server.stem.drums") == "Drums"
    assert i18n.translate("ru", "sampleStudio.server.stem.drums") == "Барабаны"
    assert i18n.translate("ru", "sampleStudio.server.stem.other") == "Прочее"


def test_an_unreachable_file_explains_itself_in_the_request_language():
    stored = "/mnt/navidrome-only/Artist/Album/01.flac"
    en = worker.unreachable_message(stored)  # no request -> the source language
    assert stored in en and "media server" in en and "Settings > Library" in en
    ru = i18n.translate("ru", "sampleStudio.server.unreachable", path=stored)
    assert stored in ru and "медиа-сервера" in ru and "Библиотека" in ru


def test_the_recorded_path_comes_back_out_of_the_message():
    stored = "/mnt/music/Artist/Album/01.flac"
    assert worker.unreachable_path(worker.unreachable_message(stored)) == stored
    assert worker.unreachable_path("some other failure") is None


def test_a_worker_error_status_is_rendered_for_the_reader(monkeypatch):
    import api.sample as sample_api

    stored = "/mnt/music/Artist/Album/01.flac"
    # the background worker recorded the English sentence (no request there)
    status = "error: " + worker.unreachable_message(stored)
    assert status.startswith("error: ")
    assert sample_api.localize_error_status(status) == status

    monkeypatch.setattr(i18n, "request_language", lambda default="en": "ru")
    localized = sample_api.localize_error_status(status)
    assert stored in localized and "медиа-сервера" in localized
    # anything else the worker recorded keeps its own words
    assert sample_api.localize_error_status("error: librosa is missing") == (
        "error: librosa is missing"
    )
    assert sample_api.localize_error_status("pending") == "pending"


def test_a_stems_error_status_is_rendered_for_the_reader(monkeypatch):
    """The stem worker records the same unreachable sentence — and its status
    goes out through `_stems_payload()`, so it is localized at that boundary too."""
    import api.sample as sample_api

    stored = "/mnt/music/Artist/Album/01.flac"
    status = "error: " + worker.unreachable_message(stored)
    english = sample_api._stems_payload("1", status, "demucs")
    assert english["status"] == status

    monkeypatch.setattr(i18n, "request_language", lambda default="en": "ru")
    russian = sample_api._stems_payload("1", status, "demucs")
    assert stored in russian["status"] and "медиа-сервера" in russian["status"]
    # a non-error status is passed through untouched
    assert sample_api._stems_payload("1", "queued", "demucs")["status"] == "queued"
