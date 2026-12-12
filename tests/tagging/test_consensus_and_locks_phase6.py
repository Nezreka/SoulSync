"""Phase 6 tests: multi-source metadata consensus with provenance storage, and
per-field locks enforced across EVERY tag writer (write_tag_fields,
write_tags_to_file, enhance_file_metadata, write_embedded_tag, write_lyrics_to_file)."""
from __future__ import annotations

import sqlite3
from unittest.mock import patch

import mutagen
import pytest

from core import tag_writer as TW
from core.library.file_tags import read_embedded_tags, write_embedded_tag
from core.metadata import consensus as CS
from core.metadata import enrichment as EN
from core.metadata import field_locks as FL
from core.metadata import lyrics_tags as LT
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


@pytest.fixture()
def lock_db(tmp_path, monkeypatch):
    """Isolated SQLite DB wired into field_locks._open_conn so tests never touch live DBs."""
    db_path = tmp_path / "locks.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, title TEXT)")
    conn.execute("INSERT INTO lib2_tracks (id, title) VALUES (1, 'Track One')")
    conn.commit()
    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))
    yield conn
    conn.close()
    FL.invalidate()


# ── Consensus & provenance ──────────────────────────────────────────────────

def test_consensus_multi_source_agreement_and_summary():
    res = CS.resolve_field_consensus("label", [
        ("musicbrainz", "Warp"),
        ("qobuz", "warp"),
    ])
    assert res is not None
    assert res.value == "Warp"
    assert set(res.sources) == {"musicbrainz", "qobuz"}
    assert res.confidence > 0.90
    assert res.summary in ("Warp (Qobuz + MusicBrainz agree)", "Warp (MusicBrainz + Qobuz agree)")


def test_consensus_prefers_more_precise_date_when_year_agrees():
    res = CS.resolve_field_consensus("date", [
        ("musicbrainz", "2021"),
        ("qobuz", "2021-03-14"),
    ])
    assert res is not None
    assert res.value == "2021-03-14"
    assert len(res.sources) == 2


def test_consensus_field_authority_and_manual_override():
    # Credits: MusicBrainz outweighs Spotify.
    credit = CS.resolve_field_consensus("producer", [
        ("spotify", "Wrong Producer"),
        ("musicbrainz", "Nigel Godrich"),
    ])
    assert credit is not None
    assert credit.value == "Nigel Godrich"
    assert credit.dissenting == (("spotify", "Wrong Producer"),)

    # Manual always wins with confidence 1.0.
    manual = CS.resolve_field_consensus("label", [
        ("musicbrainz", "Warp"),
        ("qobuz", "Warp"),
        ("manual", "My Custom Label"),
    ])
    assert manual is not None
    assert manual.value == "My Custom Label"
    assert manual.sources == ("manual",)
    assert manual.confidence == 1.0


def test_provenance_persistence_and_track_delete_cleanup(lock_db):
    cmap = CS.resolve_track_consensus({
        "label": [("musicbrainz", "Warp"), ("qobuz", "Warp")],
        "isrc": [("qobuz", "GBAYE0601498")],
    })
    assert CS.record_track_consensus(lock_db, 1, cmap) == 2
    lock_db.commit()

    got = CS.get_track_provenance(lock_db, 1)
    assert got["label"]["value"] == "Warp"
    assert "agree" in got["label"]["summary"]
    assert got["isrc"]["value"] == "GBAYE0601498"

    # Deleting the track cleans up its provenance rows via trigger.
    lock_db.execute("DELETE FROM lib2_tracks WHERE id = 1")
    lock_db.commit()
    assert CS.get_track_provenance(lock_db, 1) == {}


# ── Per-field locks across EVERY writer ─────────────────────────────────────

@pytest.mark.parametrize("container", ["mp3", "flac", "m4a"])
def test_field_lock_blocks_write_tag_fields_and_clear(tmp_path, lock_db, container):
    path = make_audio(tmp_path, container)
    assert TW.write_tag_fields(str(path), {"label": "Original Label", "title": "Old Title", "date": "2019"})["success"]

    FL.lock_field(lock_db, str(path), "label", track_id=1)
    FL.lock_field(lock_db, str(path), "year", track_id=1)  # alias for 'date'
    lock_db.commit()

    res = TW.write_tag_fields(
        str(path),
        {"label": "Overwritten Label", "title": "New Title", "date": "2025"},
        clear=("label",),
    )
    assert res["success"] is True
    assert "label" in res.get("skipped_locked", [])
    assert "date" in res.get("skipped_locked", [])

    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    assert TF.read(audio, symbols, "label") == ["Original Label"]
    assert TF.read(audio, symbols, "date") == ["2019"]
    assert TF.read(audio, symbols, "title") == ["New Title"]

    # Unlocking allows subsequent writes.
    assert FL.unlock_field(lock_db, str(path), "label") is True
    lock_db.commit()
    assert TW.write_tag_fields(str(path), {"label": "Updated Label"})["success"]
    assert TF.read(mutagen.File(str(path)), symbols, "label") == ["Updated Label"]


@pytest.mark.parametrize("container", ["mp3", "flac", "m4a"])
def test_field_lock_blocks_write_tags_to_file_full_retag(tmp_path, lock_db, container):
    path = make_audio(tmp_path, container)
    assert TW.write_tag_fields(str(path), {"title": "Hand Title", "artist": "Old Artist", "genre": "Ambient"})["success"]

    FL.lock_field(lock_db, str(path), "title", track_id=1)
    FL.lock_field(lock_db, str(path), "genre", track_id=1)
    lock_db.commit()

    res = TW.write_tags_to_file(
        str(path),
        {"title": "DB Title", "artist_name": "DB Artist", "album_title": "DB Album", "genres": ["Pop"]},
        embed_cover=False,
    )
    assert res["success"] is True

    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    assert TF.read(audio, symbols, "title") == ["Hand Title"]
    assert TF.read(audio, symbols, "genre") == ["Ambient"]
    assert TF.read(audio, symbols, "album") == ["DB Album"]


@pytest.mark.parametrize("container", ["mp3", "flac", "m4a"])
def test_field_lock_blocks_download_tagger_enhance_file_metadata(tmp_path, lock_db, container):
    path = make_audio(tmp_path, container)
    assert TW.write_tag_fields(str(path), {"title": "Locked Title", "composer": "Locked Composer", "album": "Old"})["success"]

    FL.lock_field(lock_db, str(path), "title", track_id=1)
    FL.lock_field(lock_db, str(path), "composer", track_id=1)
    lock_db.commit()

    class _Cfg:
        def get(self, key, default=None):
            return default

    meta = {
        "title": "New Download Title",
        "artist": "New Artist",
        "album_artist": "New Artist",
        "album": "New Album",
        "date": "2024",
        "genre": "Electronic",
        "track_number": 1,
        "total_tracks": 10,
        "disc_number": 1,
    }
    with patch.object(EN, "get_config_manager", return_value=_Cfg()), \
         patch.object(EN, "extract_source_metadata", return_value=dict(meta)), \
         patch.object(EN, "embed_source_ids"), \
         patch.object(EN, "verify_metadata_written", return_value=True), \
         patch.object(EN, "embed_album_art_metadata", return_value=True):
        assert EN.enhance_file_metadata(str(path), context={}, artist={"name": "New Artist"}, album_info={}) is True

    symbols = get_mutagen_symbols()
    audio = mutagen.File(str(path))
    assert TF.read(audio, symbols, "title") == ["Locked Title"]
    assert TF.read(audio, symbols, "composer") == ["Locked Composer"]
    assert TF.read(audio, symbols, "album") == ["New Album"]


def test_field_lock_blocks_ui_tag_editor_and_lyrics_writer(tmp_path, lock_db):
    path = make_audio(tmp_path, "flac")
    assert TW.write_tag_fields(str(path), {"composer": "Locked Name", "lyrics": "Locked plain"})["success"]

    FL.lock_field(lock_db, str(path), "composer", track_id=1)
    FL.lock_field(lock_db, str(path), "lyrics", track_id=1)
    lock_db.commit()

    blocked = write_embedded_tag(str(path), "composer", "Someone Else")
    assert blocked["success"] is False
    assert blocked.get("locked") is True
    assert read_embedded_tags(str(path))["tags"]["composer"] == "Locked Name"

    # override_lock=True lets explicit user override proceed.
    forced = write_embedded_tag(str(path), "composer", "Explicit Override", override_lock=True)
    assert forced["success"] is True
    assert read_embedded_tags(str(path))["tags"]["composer"] == "Explicit Override"

    # write_lyrics_to_file respects 'lyrics' lock while still writing unlocked 'synced_lyrics'.
    res = LT.write_lyrics_to_file(
        str(path),
        plain="New plain",
        synced="[00:01.00]New synced",
        write_sidecar=False,
    )
    assert res["success"] is True
    got = LT.read_lyrics_from_file(str(path), include_sidecar=False)
    assert got["plain"] == "Locked plain"
    assert got["synced"] == "[00:01.00]New synced"
