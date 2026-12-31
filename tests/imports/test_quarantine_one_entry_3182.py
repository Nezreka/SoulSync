"""#3182: with 500 files held, playing or approving one read all 500 sidecars.

on a raspberry pi that took 5 to 10 seconds, and the page gave up at 10."""

from __future__ import annotations

import json
import os

import pytest
from flask import Flask

import api.quarantine as q_api
from core.imports import quarantine


def _held(folder, entry_id, artist="Aphex Twin", track="Xtal"):
    with open(os.path.join(folder, f"{entry_id}.flac.quarantined"), "wb") as f:
        f.write(b"audio")
    with open(os.path.join(folder, f"{entry_id}.json"), "w", encoding="utf-8") as f:
        json.dump({"original_filename": f"{entry_id}.flac", "expected_artist": artist,
                   "expected_track": track, "trigger": "integrity", "context": {}}, f)


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "ss_quarantine"
    path.mkdir()
    quarantine._group_keys.pop(str(path), None)
    for i in range(6):
        _held(str(path), f"2026_{i}", track="Xtal" if i < 3 else f"Song {i}")
    return str(path)


@pytest.fixture
def read(monkeypatch):
    """the entries whose sidecar was read, in order"""
    seen = []
    real = quarantine._build_quarantine_entry
    monkeypatch.setattr(quarantine, "_build_quarantine_entry",
                        lambda d, name: seen.append(name.split(".")[0]) or real(d, name))
    return seen


def test_one_entry_reads_one_sidecar_and_says_what_the_list_says(folder, read):
    listed = {e["id"]: e for e in quarantine.list_quarantine_entries(folder)}
    read.clear()
    assert quarantine.quarantine_entry(folder, "2026_4") == listed["2026_4"]
    assert read == ["2026_4"]
    for gone in ("2026_9", "", "../ss_quarantine/2026_4"):
        assert quarantine.quarantine_entry(folder, gone) is None
    assert quarantine.quarantine_entry(os.path.join(folder, "nowhere"), "2026_4") is None


def test_siblings_read_a_sidecar_once_and_again_when_it_changed(folder, read):
    assert quarantine.find_quarantine_siblings(folder, "2026_0") == ["2026_2", "2026_1"]
    assert sorted(read) == [f"2026_{i}" for i in range(6)]

    read.clear()
    assert quarantine.find_quarantine_siblings(folder, "2026_1") == ["2026_2", "2026_0"]
    assert read == []

    # one is another song now, one is new, one is gone
    _held(folder, "2026_2", track="Something else entirely")
    _held(folder, "2026_7")
    os.remove(os.path.join(folder, "2026_1.flac.quarantined"))
    assert quarantine.find_quarantine_siblings(folder, "2026_0") == ["2026_7"]
    assert sorted(read) == ["2026_2", "2026_7"]
    assert "2026_1" not in quarantine._group_keys[folder]


def test_the_list_already_knows_the_keys_an_approve_asks_for(folder, read):
    quarantine.list_quarantine_entries(folder, limit=4)
    read.clear()
    assert quarantine.find_quarantine_siblings(folder, "2026_0") == ["2026_2", "2026_1"]
    assert sorted(read) == ["2026_0", "2026_1"]


def test_a_sidecar_that_could_not_be_read_is_tried_again(folder, monkeypatch):
    real = quarantine.json.load

    def busy(f):
        if f.name.endswith("2026_1.json"):
            raise OSError("busy")
        return real(f)

    monkeypatch.setattr(quarantine.json, "load", busy)
    assert quarantine.find_quarantine_siblings(folder, "2026_0") == ["2026_2"]
    monkeypatch.setattr(quarantine.json, "load", real)
    assert quarantine.find_quarantine_siblings(folder, "2026_0") == ["2026_2", "2026_1"]


def test_play_reads_only_its_own_sidecar(folder, read, monkeypatch):
    played = []
    monkeypatch.setattr(q_api, "_get_quarantine_dir", lambda: folder)
    monkeypatch.setattr(q_api, "_AUDIO_MIME_TYPES", {}, raising=False)
    monkeypatch.setattr(q_api, "_set_review_play_session",
                        lambda path, title, artist, album, mimetype=None: played.append((path, artist)))
    app = Flask(__name__)
    app.register_blueprint(q_api.bp)
    answer = app.test_client().post("/api/quarantine/2026_5/play").get_json()
    assert answer["success"] and answer["track_info"]["artist"] == "Aphex Twin"
    assert "Song 5" in answer["track_info"]["title"]
    assert played == [(os.path.join(folder, "2026_5.flac.quarantined"), "Aphex Twin")]
    assert read == ["2026_5"]
