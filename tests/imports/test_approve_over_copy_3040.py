"""#3040 (PfannkuchenWolf): a FLAC waited in quarantine, the retry brought an
M4A, the FLAC was approved later and the song had two files. the approve asks
what becomes of the library's copy, and without anybody to ask the better one
of the two stays."""

from __future__ import annotations

import json
import os
import shutil
import types

import pytest
from flask import Flask

import api.quarantine as routes
from core import library_scope
from core.imports.approve_over_copy import apply_choice, library_copy
from core.imports.upgrade_intent import get_upgrade_intent
from tests.library2.test_two_libraries import lib  # noqa: F401 - the fixture
from tests.library2.test_two_libraries_upgrade import _tone
from tests.support.catalogue_seed import seed_album, seed_artist, seed_track

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture
def home(lib, tmp_path, monkeypatch):  # noqa: F811
    """a library with "One" on "B" by "A", and an empty quarantine"""
    import core.imports.pipeline as pipeline
    monkeypatch.setattr(pipeline, "get_database", lambda: lib.db)
    with lib.db._get_connection() as conn:
        artist = seed_artist(conn, server_id="ar", name="A", server_source="soulsync")
        album = seed_album(conn, server_id="al", title="B", artist_id=artist, server_source="soulsync")
        track = seed_track(conn, server_id="t", title="One", album_id=album, artist_id=artist,
                           server_source="soulsync")
        conn.execute("UPDATE lib2_tracks SET quality_profile_id=2, quality_profile_explicit=1 WHERE id=?", (track,))
        conn.commit()
    downloads = tmp_path / "downloads"
    (downloads / "ss_quarantine").mkdir(parents=True)
    config = types.SimpleNamespace(
        get=lambda key, default=None: {"soulseek.download_path": str(downloads)}.get(key, default),
        get_active_media_server=lambda: "soulsync")
    imported = []
    monkeypatch.setattr(routes, "config_manager", config)
    monkeypatch.setattr(routes, "docker_resolve_path", lambda p: p)
    monkeypatch.setattr(routes, "get_database", lambda: lib.db)
    monkeypatch.setattr(routes, "_after_approved_import", lambda *_a: None)
    monkeypatch.setattr(routes, "_post_process_matched_download",
                        lambda _key, context, path: imported.append((context, path)))
    monkeypatch.setattr(routes.threading, "Thread", lambda target, daemon=None: types.SimpleNamespace(start=target))
    app = Flask(__name__)

    def approve(**body):
        with app.test_request_context(json=body):
            answer = routes.approve_quarantine_item.__wrapped__("q1")
        answer, status = answer if isinstance(answer, tuple) else (answer, 200)
        return status, answer.get_json()
    return types.SimpleNamespace(lib=lib, db=lib.db, config=config, track=track, tmp=tmp_path,
                                 quarantine=downloads / "ss_quarantine", approve=approve, imported=imported)


def _in_library(home, name="01 - One.m4a", *args, verified=None):
    path = os.path.join(home.lib.shared, "A", "B", name)
    _tone(path, *(args or (("-c:a", "aac", "-b:a", "128k") if name.endswith(".m4a") else ())))
    with home.db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_track_files(track_id, path, format, is_primary, file_state, import_status,"
                     " verification_status) VALUES(?,?,?,1,'active','imported',?)",
                     (home.track, path, name.rsplit(".", 1)[1], verified))
        conn.commit()
    return path


def _context(**over):
    return {"track_info": {"name": "One", "artists": [{"name": "A"}]}, "artist": {"name": "A"},
            "album": {"name": "B"}, "original_search_result": {"title": "One", "clean_title": "One"},
            "has_clean_metadata": True, "profile_id": 1, **over}


def _held(home, name="01 - One.flac", *args, context=None):
    real = str(home.tmp / "made" / name)
    _tone(real, *args)
    os.replace(real, home.quarantine / "q1.quarantined")
    (home.quarantine / "q1.json").write_text(json.dumps({
        "original_filename": name, "trigger": "integrity", "expected_track": "One", "expected_artist": "A",
        "context": context or _context()}))


def _still_held(home):
    return (home.quarantine / "q1.quarantined").exists()


def test_the_review_is_asked_and_told_what_the_two_are(home):
    _in_library(home)
    _held(home)
    status, said = home.approve(ask=True, remove_siblings=True)
    assert status == 200 and said["success"] is False and said["needs_choice"] is True
    assert said["library_copy"]["filename"] == "01 - One.m4a"
    assert said["library_copy"]["quality"].startswith("AAC") and said["this_copy"]["quality"].startswith("FLAC")
    assert abs(said["this_copy"]["duration_ms"] - 4000) < 200 and said["better"] is True
    assert _still_held(home) and home.imported == []


@pytest.mark.parametrize("ask", [True, False])
def test_a_song_without_a_file_is_approved_like_always(home, ask):
    _held(home)
    status, said = home.approve(ask=ask)
    assert status == 200 and said["success"] is True and not _still_held(home)
    (context, _path), = home.imported
    assert get_upgrade_intent(context) is None and "_approved_replaces_library_copy" not in context


def test_the_same_song_on_another_album_is_not_in_the_way(home):
    _in_library(home)
    _held(home, context=_context(album={"name": "Greatest Hits"}))
    assert home.approve(ask=True)[1]["success"] is True


def test_with_nobody_to_ask_the_better_copy_replaces_the_other(home):
    _in_library(home)
    _held(home)
    assert home.approve()[1]["success"] is True
    (context, _path), = home.imported
    assert get_upgrade_intent(context).track_id == home.track


def test_with_nobody_to_ask_a_copy_that_is_no_better_stays_where_it_is(home):
    _in_library(home, "01 - One.flac")
    _held(home, "01 - One.mp3", "-b:a", "128k")
    status, said = home.approve(remove_siblings=True)
    assert status == 200 and said["kept_library_copy"] is True and said["success"] is False
    assert _still_held(home) and home.imported == []


def test_a_copy_acoustid_doubts_never_takes_a_verified_ones_place_by_itself(home):
    _in_library(home, verified="verified")
    _held(home, context=_context(_acoustid_result="fail"))
    assert home.approve()[1]["kept_library_copy"] is True
    assert home.approve(library_copy="replace")[1]["success"] is True     # but somebody may say so


def test_a_marker_from_an_earlier_approve_is_not_believed(home):
    context = _context(_approved_replaces_library_copy=True, _approved_beside_library_copy=True)
    apply_choice(context, None, "replace")
    assert not [key for key in context if key.startswith("_approved")]


def test_the_library_asked_is_the_one_the_import_goes_into(home):
    _in_library(home)
    lookup = lambda **over: library_copy(home.db, home.config, _context(**over))  # noqa: E731
    assert lookup()["track_id"] == home.track
    assert lookup(library_owner_id=home.lib.kim, profile_id=home.lib.kim) is None


# ── and the import itself ───────────────────────────────────────────────────

def _run(home, monkeypatch, choice, existing, target_name="01 - One.flac", incoming_args=()):
    import core.imports.pipeline as import_pipeline
    from tests.imports.test_import_pipeline import _wire_post_process_common
    target = os.path.join(home.lib.shared, "A", "B", target_name)
    incoming = str(home.tmp / "downloads" / target_name)
    _tone(incoming, *incoming_args)
    _wire_post_process_common(monkeypatch, home.tmp, target, track_number=1, is_album_download=False)
    monkeypatch.setattr(import_pipeline.time, "sleep", lambda _s: None)

    def move(src, dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
    monkeypatch.setattr(import_pipeline, "safe_move_file", move)
    retired = []

    def retire(path, reason, _context):
        retired.append((path, reason))
        os.remove(path)
    monkeypatch.setattr(import_pipeline, "_retire_replaced_library_file", retire)
    context = _context(is_album_download=False, _skip_quarantine_check="all",
                       _approved_quarantine_trigger="integrity")
    with library_scope.library_scope("shared"):
        copy = library_copy(home.db, home.config, context)
        assert copy["path"] == existing
        apply_choice(context, copy, choice)
        runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                        web_scan_manager=None, repair_worker=None)
        import_pipeline.post_process_matched_download("approved", context, incoming, runtime)
    return context, target, retired


def test_replace_takes_the_other_formats_file_out(home, monkeypatch):
    old = _in_library(home)
    context, target, retired = _run(home, monkeypatch, "replace", old)
    assert os.path.exists(target), context.get("_context_failure_msg")
    assert retired == [(old, "upgrade")] and context["_replaced_file_paths"] == [old]


def test_replace_goes_in_even_when_it_is_the_lesser_and_shorter_file(home, monkeypatch):
    old = _in_library(home, "01 - One.flac")
    context, target, retired = _run(home, monkeypatch, "replace", old, "01 - One.mp3", ("-b:a", "128k", "-t", "2"))
    assert os.path.exists(target), context.get("_context_failure_msg") or context.get("_upgrade_failure_msg")
    assert [path for path, _ in retired] == [old]


def test_replace_at_the_same_path_keeps_the_old_file_restorable(home, monkeypatch):
    old = _in_library(home, "01 - One.flac")
    before = os.path.getsize(old)
    _context_, target, retired = _run(home, monkeypatch, "replace", old, incoming_args=("-ar", "96000"))
    assert target == old and [path for path, _ in retired] == [old]
    assert os.path.getsize(target) != before


@pytest.mark.parametrize("name", ["01 - One.m4a", "01 - One.flac"])
def test_keep_both_leaves_the_old_file_and_brings_the_new_one(home, monkeypatch, name):
    old = _in_library(home, name)
    before = open(old, "rb").read()
    context, target, retired = _run(home, monkeypatch, "keep_both", old)
    landed = context["_final_processed_path"]
    assert retired == [] and open(old, "rb").read() == before
    assert os.path.exists(landed) and landed != old
    assert os.path.basename(landed) == ("01 - One.flac" if name.endswith("m4a") else "01 - One (2).flac")
