"""#3210: a file refused for a song came again from the next uploader.

The block of #652 goes by uploader and path, and popular files are shared by many.
One song took 17 downloads, six of them byte for byte a file already turned down.

The walk, the integrity check, the quarantine and the block table here are the
real ones; only slskd and the audio are made up."""

from __future__ import annotations

import os
import wave
from types import SimpleNamespace

import pytest

import database.music_database as mod
from core.downloads import same_file as S
from core.imports import guards
from core.imports.file_integrity import check_audio_integrity
from core.runtime_state import download_tasks, matched_downloads_context
from tests.downloads.test_downloads_candidates import _build_deps, _FakeSoulseek, _seed_task, dc

SONG, BY = "千本桜 (feat. 初音ミク)", "KuroUsa(WhiteFlame)"


@pytest.fixture(autouse=True)
def config(monkeypatch, tmp_path):
    from core.settings import config_manager
    own = {"soulseek.download_path": str(tmp_path / "dl"), "post_processing.duration_tolerance_seconds": 0,
           "acoustid.require_verified": False}
    real = config_manager.get
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: own[key] if key in own else real(key, default))
    profile = {"acoustid_required": False}
    monkeypatch.setattr("core.quality.selection.load_profile_by_id", lambda _id=None: dict(profile))
    download_tasks.clear(), matched_downloads_context.clear()
    yield SimpleNamespace(set=own.update, profile=profile)
    download_tasks.clear(), matched_downloads_context.clear()


@pytest.fixture
def db(tmp_path, monkeypatch):
    base = mod.MusicDatabase(database_path=str(tmp_path / "music.db"))
    monkeypatch.setattr(mod, "MusicDatabase", lambda *a, **k: base)
    return base


def copy_of(who, size, name="千本桜.wav", seconds=10, **more):
    return SimpleNamespace(**{"username": who, "filename": f"@@{who}\\Vocaloid\\{name}", "size": size, "confidence": 0.9,
                              "title": SONG, "artist": BY, "album": "", "duration": seconds * 1000, "quality": "mp3",
                              "quality_score": 1.0, "upload_speed": 0, "queue_length": 0, "free_upload_slots": 1, **more})


def track(ms=20000, title=SONG, by=BY):
    return SimpleNamespace(name=title, artists=[by], album="", id="s1", duration_ms=ms)


def walk(db, files, wanted=None, task="t1", **flags):
    """the file the walk fetched, None when it found none"""
    wanted = wanted or track()
    slskd = _FakeSoulseek()
    if task not in download_tasks:
        _seed_task(task, track_info={"name": wanted.name, "artists": [{"name": wanted.artists[0]}],
                                     "duration_ms": wanted.duration_ms})
    # as the retry after a refusal leaves it
    download_tasks[task].update(status="searching", download_id=None, username=None, filename=None, **flags)
    dc.attempt_download_with_candidates(task, list(files), wanted, None, _build_deps(soulseek=slskd, db=db))
    return slskd.download_calls[0][0] if slskd.download_calls else None


def sound(path, seconds=10):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(8000)
        out.writeframes(b"\x10\x20" * 8000 * seconds)
    return os.path.getsize(path)


def arrives(tmp_path, trigger="integrity", seconds=10, expected=20000, cut=0, **context):
    """the download that runs comes in and is refused, as the import does it"""
    path = tmp_path / "in.wav"
    sound(path, seconds)
    if cut:
        with open(path, "ab") as out:
            out.truncate(os.path.getsize(path) - cut)
    ctx = {**next(iter(matched_downloads_context.values())), **context}
    if trigger == "integrity":
        found = check_audio_integrity(str(path), expected)
        assert not found.ok
        ctx["_integrity_checks"] = found.checks
    guards.move_to_quarantine(str(path), ctx, "refused", trigger=trigger)
    matched_downloads_context.clear()


@pytest.fixture
def size(tmp_path):
    return sound(tmp_path / "size.wav")


def test_the_next_uploader_of_the_same_file_is_passed_over(db, tmp_path, size):
    files = [copy_of("ann", size), copy_of("bob", size), copy_of("cat", size, name="01 Senbonzakura.wav", seconds=0),
             copy_of("dan", size + 1044)]
    assert walk(db, files) == "ann"
    arrives(tmp_path)
    # the same walk goes on, and so does a search of another day
    assert walk(db, files) == "dan"
    assert "the same file from somebody else was already refused" in download_tasks["t1"]["start_failures"]
    assert walk(db, files[1:3], task="t2") is None


def test_it_is_this_songs_answer_only(db, tmp_path, size):
    assert walk(db, [copy_of("ann", size)]) == "ann"
    arrives(tmp_path)
    assert walk(db, [copy_of("bob", size)], track(title="Another Song"), task="t2") == "bob"
    assert walk(db, [copy_of("bob", size)], track(by="Somebody Else"), task="t3") == "bob"


@pytest.mark.parametrize("change, comes", [
    ({}, None),
    # as big, and the search says it runs longer: another file
    ({"seconds": 14}, "bob"),
    ({"size": 158000}, "bob"),
])
def test_what_counts_as_the_same_file(db, tmp_path, size, change, comes):
    walk(db, [copy_of("ann", size)])
    arrives(tmp_path)
    assert walk(db, [copy_of("bob", change.get("size", size), seconds=change.get("seconds", 10))], task="t2") == comes


def test_a_copy_cut_short_on_the_way_says_nothing(db, tmp_path, size):
    walk(db, [copy_of("ann", size)])
    arrives(tmp_path, cut=4000)
    assert walk(db, [copy_of("bob", size)], task="t2") == "bob"


@pytest.mark.parametrize("trigger, checks", [
    ("integrity", {"mutagen_parse": "exception"}),                                       # damaged
    ("integrity", {"length_drift_s": 1.0, "length_check": "passed", "decode": "failed"}),      # doesn't play
    ("silence", {}), ("quality", {}), ("unknown", {}),
])
def test_one_bad_copy_is_no_reason_against_the_others(trigger, checks):
    assert S.reason_of({"_integrity_checks": checks, "track_info": {"duration_ms": 20000}}, trigger) == ""


def test_acoustid_that_was_never_asked_says_nothing():
    assert S.reason_of({"_acoustid_not_asked": True}, "acoustid_unverified") == ""


def test_the_length_is_asked_again(db, tmp_path, size, config):
    """the song's length was wrong, or the person allows more now"""
    walk(db, [copy_of("ann", size)])
    arrives(tmp_path)
    assert walk(db, [copy_of("bob", size)], track(ms=10500), task="t2") == "bob"
    config.set({"post_processing.duration_tolerance_seconds": 15})
    assert walk(db, [copy_of("bob", size)], task="t3") == "bob"


@pytest.mark.parametrize("name, other, comes", [
    # a flac's size is as good as a fingerprint
    ("a.flac", "b.flac", None),
    # an mp3's only says how long it is: the karaoke version's is the same
    ("Song.mp3", "Song (Vocal).mp3", "bob"), ("Song.mp3", "Song.mp3", None),
])
def test_the_wrong_song_under_another_name(db, tmp_path, size, name, other, comes):
    walk(db, [copy_of("ann", size, name=name)])
    arrives(tmp_path, "acoustid")
    assert walk(db, [copy_of("bob", size, name=other)], task="t2") == comes


def test_unconfirmed_counts_while_only_confirmed_is_asked_for(db, tmp_path, size, config):
    config.profile["acoustid_required"] = True
    walk(db, [copy_of("ann", size, name="a.flac")])
    arrives(tmp_path, "acoustid_unverified")
    assert walk(db, [copy_of("bob", size, name="a.flac")], task="t2") is None
    config.profile["acoustid_required"] = False
    assert walk(db, [copy_of("bob", size, name="a.flac")], task="t3") == "bob"


def test_another_length_nobody_confirms(db, tmp_path, size, config):
    """the 243 s copies of a 252 s song"""
    walk(db, [copy_of("ann", size, name="a.flac")])
    arrives(tmp_path, "acoustid_unverified")
    assert walk(db, [copy_of("bob", size, name="a.flac")], task="t2") is None
    assert walk(db, [copy_of("bob", size, name="a.flac")], track(ms=10000), task="t3") == "bob"
    config.profile["reject_unconfirmed_longer"] = False
    assert walk(db, [copy_of("bob", size, name="a.flac")], task="t4") == "bob"


def test_a_copy_picked_by_hand_is_fetched(db, tmp_path, size):
    walk(db, [copy_of("ann", size)])
    arrives(tmp_path)
    assert walk(db, [copy_of("bob", size)], task="t2", _user_manual_pick=True) == "bob"


@pytest.mark.parametrize("trigger, name", [("integrity", "a.flac"), ("acoustid", "a.flac")])
def test_approving_one_lets_the_others_in(db, tmp_path, size, trigger, name, monkeypatch):
    from api import quarantine
    walk(db, [copy_of("ann", size, name=name)])
    context = dict(next(iter(matched_downloads_context.values())))
    arrives(tmp_path, trigger)
    monkeypatch.setattr(quarantine, "get_database", lambda: db)
    quarantine._lift_doubted_copies(context)
    assert walk(db, [copy_of("bob", size, name=name)], task="t2") == "bob"
    # the wrong song's own upload stays on the list, as before
    assert (("ann", f"@@ann\\Vocaloid\\{name}") in db.get_quarantine_source_blocks()) is (trigger == "acoustid")


def test_approving_another_file_doesnt(db, tmp_path, size):
    walk(db, [copy_of("ann", size, name="a.flac")])
    arrives(tmp_path, "acoustid")
    db.lift_soft_quarantine_blocks(BY, SONG, size + 5)
    db.lift_soft_quarantine_blocks(BY, SONG)
    db.lift_soft_quarantine_blocks(BY, "Another Song", size)
    assert walk(db, [copy_of("bob", size, name="a.flac")], task="t2") is None


def test_names_outside_a_to_z_are_lifted_too(db):
    """sql's LOWER leaves these as they are, so nothing was ever let back in"""
    db.add_quarantine_source_block("ann", "x.flac", "integrity", "ДДТ", "Что такое осень")
    assert db.lift_soft_quarantine_blocks("ддт", " Что такое осень ") == 1


def test_an_answer_gets_old(db, tmp_path, size):
    walk(db, [copy_of("ann", size)])
    arrives(tmp_path)
    with db._get_connection() as conn:
        conn.execute("UPDATE quarantine_source_blocks SET created_at=datetime('now', '-91 days')")
        conn.commit()
    assert walk(db, [copy_of("bob", size)], task="t2") == "bob"


def test_a_stores_file_is_nobody_elses(db, tmp_path, size):
    assert S.evidence(tmp_path / "size.wav", {"username": "tidal", "size": size}, {}, "acoustid") == {}
    assert S.evidence(tmp_path / "size.wav", {"username": "ann", "size": size}, {}, "acoustid")["size_bytes"] == size
    walk(db, [copy_of("ann", size, name="a.flac")])
    arrives(tmp_path, "acoustid")
    assert walk(db, [copy_of("tidal", size, name="a.flac")], task="t2") == "tidal"


def test_a_database_that_doesnt_answer_refuses_nothing(size):
    def broken():
        raise RuntimeError("locked")
    assert S.Copies(broken, track(), {}, [copy_of("bob", size)]).refuse(copy_of("bob", size)) is None


def test_an_older_table_gets_its_columns(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE quarantine_source_blocks (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL, "
                     "filename TEXT NOT NULL, trigger TEXT, expected_artist TEXT, expected_track TEXT, created_at "
                     "TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(username, filename))")
        conn.execute("INSERT INTO quarantine_source_blocks(username, filename) VALUES('old', 'x.flac')")
    conn.close()
    base = mod.MusicDatabase(database_path=str(path))
    assert base.get_quarantine_source_blocks() == {("old", "x.flac")}
    assert base.add_quarantine_source_block("ann", "y.flac", "acoustid", BY, SONG, size_bytes=5, reason="sound")
    assert [row["filename"] for row in base.refused_uploads_of_size([5], 90)] == ["y.flac"]
