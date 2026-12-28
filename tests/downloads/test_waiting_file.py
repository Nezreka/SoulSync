"""A file held because AcoustID couldn't be asked is the song for all anybody
knows. The wishlist fetched it again on every run of an outage."""

import json

import pytest

import core.runtime_state as state
from core.downloads import waiting_file
from core.imports import guards

SONG = {"name": "Paper Lanterns", "artists": [{"name": "Nova Vale"}], "album": {"name": "Glass Harbour"}}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    quarantine = tmp_path / "ss_quarantine"
    quarantine.mkdir()
    monkeypatch.setattr(waiting_file, "_read", {})
    monkeypatch.setattr(waiting_file, "_rests_until", 0.0)
    monkeypatch.setitem(state.download_tasks, "t1", {"track_info": dict(SONG), "status": "searching"})
    return quarantine


def _held(folder, name="20260101_010101_song", track=SONG, not_asked=True, **more):
    (folder / f"{name}.flac.quarantined").write_bytes(b"audio")
    (folder / f"{name}.json").write_text(json.dumps({
        "original_filename": "song.flac", "trigger": "acoustid_unverified",
        "context": {"track_info": track, "_acoustid_not_asked": not_asked,
                    "original_search_result": {"username": "peer", "filename": "a/song.flac"}, **more}}))


def _try(folder, monkeypatch, says, task="t1", on=True, only_verified=True):
    asked, imported, over = [], [], []
    monkeypatch.setattr("core.imports.pipeline._acoustid_required", lambda _context: only_verified)

    class Client:
        def is_available(self):
            return on, ""

        def lookup_with_status(self, path):
            asked.append(path)
            return says
    monkeypatch.setattr("core.acoustid_client.AcoustIDClient", Client)

    class Track:
        name = "Paper Lanterns"
    took = waiting_file.try_waiting_file(
        task, "b1", Track(), quarantine_dir=str(folder), restore_dir=str(folder.parent / "Transfer"),
        post_process=lambda *a: imported.append(a), on_download_completed=lambda *a: over.append(a))
    return took, asked, imported, over


def test_it_goes_to_the_import_once_acoustid_answers(folder, monkeypatch):
    """whatever the answer is: the pipeline judges the file like any other"""
    _held(folder)
    took, asked, imported, over = _try(folder, monkeypatch, {"status": "no_match"})
    assert took and len(asked) == 1 and over == []
    (_key, context, path, task_id, batch_id), = imported
    assert path.endswith("song.flac") and (task_id, batch_id) == ("t1", "b1")
    assert "_acoustid_not_asked" not in context and not list(folder.iterdir())
    # refused after all: the next one is another file
    assert state.download_tasks["t1"]["used_sources"] == {"peer_a/song.flac"}


def test_it_keeps_waiting_while_acoustid_is_down(folder, monkeypatch):
    _held(folder)
    took, _, imported, over = _try(folder, monkeypatch, {"status": "error", "error": "rate limited"})
    assert took and imported == [] and over == [("b1", "t1", False)]
    task = state.download_tasks["t1"]
    assert task["status"] == "failed" and "rate limited" in task["error_message"]
    assert len(list(folder.iterdir())) == 2
    # five hundred songs don't ask one after another
    monkeypatch.setitem(state.download_tasks, "t2", {"track_info": dict(SONG)})
    took, asked, *_ = _try(folder, monkeypatch, {"status": "ok"}, task="t2")
    assert took and asked == []


@pytest.mark.parametrize("held", [
    {"not_asked": False},                                                       # AcoustID did speak against it
    {"track": {**SONG, "name": "Glass Harbour"}},
    {"track": {**SONG, "album": {"name": "Best Of"}}},                          # wished for twice, two files
    {"profile_id": 2},                                                          # somebody else's library
])
def test_only_the_songs_own_waiting_file(folder, monkeypatch, held):
    _held(folder, **held)
    assert _try(folder, monkeypatch, {"status": "ok"}) == (False, [], [], [])


@pytest.mark.parametrize("since", [{"on": False}, {"only_verified": False}])
def test_it_is_let_in_once_nobody_asks_for_the_check(folder, monkeypatch, since):
    """turned off after the outage it would have waited forever, and kept its song away"""
    _held(folder)
    took, asked, imported, _ = _try(folder, monkeypatch, {"status": "error"}, **since)
    assert took and asked == [] and len(imported) == 1


def test_one_that_can_never_be_asked_about_blocks_nothing(folder, monkeypatch):
    _held(folder)
    took, asked, imported, over = _try(folder, monkeypatch, {"status": "fingerprint_error", "error": "no audio"})
    assert (took, imported, over) == (False, [], []) and len(asked) == 1
    # it stays for the person, and the search takes another file
    assert len(list(folder.iterdir())) == 2 and state.download_tasks["t1"]["used_sources"] == {"peer_a/song.flac"}


def test_a_file_picked_by_hand_is_fetched(folder, monkeypatch):
    _held(folder)
    state.download_tasks["t1"]["_user_manual_pick"] = True
    assert _try(folder, monkeypatch, {"status": "ok"})[0] is False


@pytest.mark.parametrize("not_asked, blocked", [(True, 0), (False, 1)])
def test_holding_it_is_no_mark_against_its_source(tmp_path, monkeypatch, not_asked, blocked):
    """deleted from quarantine it may be fetched again, nothing was wrong with it"""
    rows = []

    class Database:
        def add_quarantine_source_block(self, *a, **k):
            rows.append(a)
    monkeypatch.setattr("database.music_database.MusicDatabase", Database)
    monkeypatch.setattr(guards, "_get_config_manager",
                        lambda: type("C", (), {"get": staticmethod(lambda _k, d=None: str(tmp_path))})())
    song = tmp_path / "song.flac"
    song.write_bytes(b"audio")
    context = {"track_info": SONG, "original_search_result": {"username": "peer", "filename": "a/song.flac"}}
    if not_asked:
        context["_acoustid_not_asked"] = True
    guards.move_to_quarantine(str(song), context, "held", trigger="acoustid_unverified")
    assert len(rows) == blocked
    # and what the guard wrote is what the next try reads
    assert [entry["source"] for entry in waiting_file.waiting_for(str(tmp_path / "ss_quarantine"), SONG)] == (
        ["peer_a/song.flac"] if not_asked else [])
