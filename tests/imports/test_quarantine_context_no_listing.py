"""the usenet monitor reads the context of every quarantined file each cycle.
each read listed the whole folder to find the audio file it had no use for:
20% of the process's python time with 750 entries."""

from __future__ import annotations

import json
import os

from core.imports import quarantine


def _folder(tmp_path, count):
    for i in range(count):
        (tmp_path / f"2026_{i}.flac.quarantined").write_bytes(b"x")
        (tmp_path / f"2026_{i}.json").write_text(json.dumps({"context": {"n": i}}))
    return str(tmp_path)


def test_a_context_is_read_without_listing_the_folder(tmp_path, monkeypatch):
    folder = _folder(tmp_path, 5)
    listed = []
    real = os.listdir
    monkeypatch.setattr(quarantine.os, "listdir", lambda path: listed.append(path) or real(path))
    got = [quarantine.get_quarantine_entry_context(folder, f"2026_{i}") for i in range(5)]
    assert got == [{"n": i} for i in range(5)] and listed == []


def test_missing_thin_and_broken_sidecars_still_answer_empty(tmp_path):
    folder = _folder(tmp_path, 1)
    (tmp_path / "thin.json").write_text("{}")
    (tmp_path / "broken.json").write_text("{")
    for entry in ("", "gone", "thin", "broken"):
        assert quarantine.get_quarantine_entry_context(folder, entry) == {}
    assert quarantine.get_quarantine_entry_context(str(tmp_path / "nowhere"), "2026_0") == {}


def test_the_monitor_parses_a_sidecar_again_only_when_it_changes(tmp_path, monkeypatch):
    from core.acquisition.manual_grab import GRAB_MARKER
    from core.acquisition.reconciler import _quarantine_markers, marker_context

    folder = _folder(tmp_path, 3)
    (tmp_path / "2026_0.json").write_text(json.dumps({"context": {GRAB_MARKER: "top"}}))
    (tmp_path / "2026_1.json").write_text(
        json.dumps({"context": {"track_info": {GRAB_MARKER: "nested", "x": 1}}}))
    parsed = []
    real = quarantine.get_quarantine_entry_context
    monkeypatch.setattr(quarantine, "get_quarantine_entry_context",
                        lambda d, e: parsed.append(e) or real(d, e))

    def entries():
        return quarantine.list_reduced_contexts(folder, marker_context)

    first = entries()
    # the same verdict as from the full entries, newest id first
    full = [{**e, "context": real(folder, e["id"])} for e in quarantine.list_quarantine_entries(folder)]
    assert [e["id"] for e in first] == [e["id"] for e in full]
    assert _quarantine_markers(first) == _quarantine_markers(full) == {"top": "2026_0", "nested": "2026_1"}
    assert len(parsed) == 3

    parsed.clear()
    assert entries() == first and parsed == []

    (tmp_path / "2026_2.json").write_text(json.dumps({"context": {GRAB_MARKER: "added"}}))
    assert _quarantine_markers(entries())["added"] == "2026_2" and parsed == ["2026_2"]

    (tmp_path / "2026_0.flac.quarantined").unlink()
    assert "top" not in _quarantine_markers(entries())
    assert "2026_0" not in quarantine._reduced_contexts[folder]


def test_a_missing_folder_has_no_reduced_contexts(tmp_path):
    assert quarantine.list_reduced_contexts(str(tmp_path / "nowhere"), dict) == []


def test_an_id_with_a_path_in_it_reads_nothing(tmp_path):
    """the id comes from a url: it names a file in the folder, never a path"""
    folder = tmp_path / "quarantine"
    folder.mkdir()
    (tmp_path / "secret.json").write_text(json.dumps({"context": {"token": "x"}}))
    for entry in ("../secret", "..", ".", str(tmp_path / "secret")):
        assert quarantine.get_quarantine_entry_context(str(folder), entry) == {}
