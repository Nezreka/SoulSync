"""#2963: a song AcoustID has no entry for is approved by its MusicBrainz
recording and length, when that's turned on, and only then."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from core.imports import id_approval, pipeline
from core.matching.verification_status import ALL_STATUSES, ID_MATCHED, UNVERIFIED, VERIFIED

MBID = "9d63a27a-1111-4222-8333-444455556666"
OTHER = "93536ce8-1111-4222-8333-444455556666"


def _song(path, seconds=200.0, recording=MBID):
    """a real flac header: its length, and the tag soulsync's import writes"""
    from mutagen.flac import FLAC
    rate = 44100
    packed = (rate << 44) | (1 << 41) | (15 << 36) | int(seconds * rate)
    info = b"\x10\x00\x10\x00" + b"\x00" * 6 + packed.to_bytes(8, "big") + b"\x00" * 16
    path.write_bytes(b"fLaC\x80\x00\x00\x22" + info)
    audio = FLAC(str(path))
    audio["TITLE"] = "奔赴"
    if recording:
        audio["MUSICBRAINZ_TRACKID"] = recording
    audio.save()
    return str(path)


@pytest.fixture
def config(monkeypatch):
    values = {id_approval.SETTING: True}
    monkeypatch.setattr("core.settings.config_manager",
                        SimpleNamespace(get=lambda key, default=None: values.get(key, default)))
    return values


@pytest.fixture
def library(tmp_path, monkeypatch):
    path = str(tmp_path / "library.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, musicbrainz_id TEXT)")
    conn.execute("INSERT INTO lib2_tracks VALUES (1, ?), (2, ?), (3, NULL)", (MBID, OTHER))
    conn.commit()
    conn.close()
    monkeypatch.setattr("database.music_database.get_database",
                        lambda: SimpleNamespace(_get_connection=lambda: sqlite3.connect(path)))


def _context(**extra):
    base = {"_acoustid_result": "skip", "_acoustid_unknown": True,
            "_acoustid_message": "Track not found in AcoustID database",
            "track_info": {"name": "奔赴", "artists": [{"name": "塞壬唱片-MSR"}], "duration_ms": 201200},
            "_embedded_id_tags": {"MUSICBRAINZ_RECORDING_ID": MBID}}
    base.update(extra)
    return base


def _status(context, path):
    from core.library.file_tags import read_embedded_tags
    pipeline._persist_verification_status(context, path)
    from core.tag_writer import read_file_tags
    assert read_file_tags(path)["verification_status"] == context["_verification_status"]
    assert read_embedded_tags(path)["available"]
    return context["_verification_status"]


def test_a_new_song_is_approved_by_the_recording_it_was_matched_to(tmp_path, config, library, monkeypatch):
    told = []
    monkeypatch.setattr(pipeline, "_journal_pipeline_check", lambda _c, **kw: told.append(kw))
    context = _context()
    assert _status(context, _song(tmp_path / "a.flac")) == ID_MATCHED
    # it can be traced: the file's info, and the download's own history
    assert MBID in context["_acoustid_message"] and "1.2 seconds" in context["_acoustid_message"]
    assert told[0]["reason_code"] == "acoustid_unknown_id_matched"
    assert told[0]["message"] == context["_acoustid_message"]


def test_it_is_off_until_it_is_turned_on(tmp_path, config, library):
    from core.settings import ConfigManager
    config.clear()
    context = _context()
    assert _status(context, _song(tmp_path / "a.flac")) == UNVERIFIED
    assert context["_acoustid_message"] == "Track not found in AcoustID database"
    assert ConfigManager._get_default_config(ConfigManager.__new__(ConfigManager))["acoustid"]["approve_unknown"] is False


def test_the_librarys_own_recording_decides(tmp_path, config, library):
    song = _song(tmp_path / "a.flac")
    assert _status(_context(lib2_entity={"track_id": 1}), song) == ID_MATCHED
    # the library says it's another recording: this import's match doesn't outvote it
    assert _status(_context(lib2_entity={"track_id": 2}), song) == UNVERIFIED
    # a wishlist download carries the song in its source info
    wishlist = _context()
    wishlist["track_info"]["source_info"] = '{"lib2_track_id": 2}'
    assert _status(wishlist, song) == UNVERIFIED
    # a library song without a recording yet
    assert _status(_context(lib2_entity={"track_id": 3}), song) == ID_MATCHED


@pytest.mark.parametrize("change,song", [
    ({"_embedded_id_tags": {}}, {}),                                # only the file says so
    ({}, {"recording": None}),                                      # nothing in the file
    ({}, {"recording": OTHER}),                                     # the file is another recording
    ({}, {"seconds": 190.0}),                                       # 11 seconds short
    ({}, {"seconds": 204.5}),                                       # 3.3 seconds long
    ({"_ran_longer_than_tolerance": True}, {}),
    ({"track_info": {"name": "奔赴"}}, {}),                          # nothing to compare the length with
    ({"_acoustid_unknown": False}, {}),                             # ambiguous, or a low score
    ({"_acoustid_result": "error"}, {}),
    ({"_acoustid_result": "fail"}, {}),
])
def test_anything_less_waits_for_a_person(tmp_path, config, library, change, song):
    context = _context(**change)
    pipeline._persist_verification_status(context, _song(tmp_path / "a.flac", **song))
    assert context.get("_verification_status") in (None, UNVERIFIED)


def test_a_person_a_pass_and_a_forced_import_stay_what_they_are(tmp_path, config, library):
    song = _song(tmp_path / "a.flac")
    assert _status(_context(_acoustid_result="pass"), song) == VERIFIED
    assert _status(_context(_approved_quarantine_trigger="acoustid"), song) == "human_verified"
    assert _status(_context(_version_mismatch_fallback="live"), song) == "force_imported"


def test_a_library_that_cannot_be_read_approves_nothing(tmp_path, config, monkeypatch):
    def broken():
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr("database.music_database.get_database", broken)
    context = _context(lib2_entity={"track_id": 1})
    assert _status(context, _song(tmp_path / "a.flac")) == UNVERIFIED


@pytest.mark.parametrize("answer,unknown", [
    ({"status": "no_match", "recordings": [], "error": "Track not found in AcoustID database"}, True),
    ({"status": "error", "recordings": [], "error": "rate limit"}, False),
    ({"status": "unsupported", "recordings": []}, False),
    ({"status": "ok", "best_score": 0.2, "recordings": [{"mbid": OTHER, "title": "x", "artist": "y"}]}, False),
    ({}, False),    # an older client that can't tell a miss from a failure
])
def test_only_acoustid_saying_it_has_no_entry_counts(answer, unknown):
    from core.acoustid_verification import AcoustIDVerification
    check = AcoustIDVerification.__new__(AcoustIDVerification)
    check.acoustid_client = SimpleNamespace(lookup_with_status=lambda _path: answer)
    # a second file in the same download: the first one's answer isn't this one's
    context = {"_acoustid_unknown": True}
    check.verify_audio_file("/x.flac", "奔赴", "塞壬唱片-MSR", context)
    assert bool(context.get("_acoustid_unknown")) is unknown


def test_the_status_survives_a_rescan_and_never_counts_as_verified():
    from core.library2 import title_heals
    from core.library2.scan import _persist_verification_observation
    assert ID_MATCHED in ALL_STATUSES
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, verification_status TEXT, updated_at TEXT)")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, NULL, NULL)")
    assert _persist_verification_observation(conn, 1, {"verification_status": ID_MATCHED})
    assert conn.execute("SELECT verification_status FROM lib2_track_files").fetchone()[0] == ID_MATCHED
    assert ID_MATCHED not in str(title_heals._TRUSTED_FILES)


def test_the_files_history_says_matched_by_id():
    from core.library2.history_feed import _check_verdict
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, is_primary INTEGER, "
                 "verification_status TEXT, acoustid_status TEXT, file_state TEXT, pipeline_result_json TEXT)")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 1, 1, 'id_matched', 'skip', 'active', NULL)")
    label, why = _check_verdict(conn, 1, None)
    assert label == "Matched by ID" and "no entry" in why
    # it's heard later, or turns out to be another song: that's the news then
    for heard, word in (("pass", "Verified"), ("fail", "Mismatch")):
        conn.execute("UPDATE lib2_track_files SET acoustid_status=?", (heard,))
        assert _check_verdict(conn, 1, None)[0] == word
