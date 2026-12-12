"""Tests for Phase 6 provenance wiring and Phase 9 classical wiring in
core/metadata/enrichment.py (download tagger) and core/metadata/make_perfect.py."""

from __future__ import annotations

import sqlite3

import mutagen

from core import tag_writer as TW
from core.metadata import consensus as CS
from core.metadata import enrichment as ENR
from core.metadata import field_locks as FL
from core.metadata import make_perfect as MP
from core.metadata import tagfields as TF
from core.metadata.common import get_mutagen_symbols
from tests.tagging._harness import make_audio


def test_enrichment_wires_phase9_classical_safely_and_records_phase6_provenance(
    tmp_path, monkeypatch
):
    """Download tagger applies classical grouping + safe composer sort ONLY on
    genuine classical tracks, never touches pop, and records Phase 6 provenance
    into lib2_tag_provenance when track_id is provided."""
    db_path = tmp_path / "enr_p6_p9.db"
    conn = sqlite3.connect(str(db_path))
    conn.close()

    FL.invalidate()
    monkeypatch.setattr(FL, "_open_conn", lambda: sqlite3.connect(str(db_path)))

    class _Cfg:
        def __init__(self, vals):
            self.vals = vals

        def get(self, key, default=None):
            return self.vals.get(key, default)

    cfg = _Cfg({
        "metadata_enhancement.enabled": True,
        "metadata_enhancement.embed_album_art": False,
        "metadata_enhancement.cover_art_download": False,
        "metadata_enhancement.classical_composer_first_sort": True,
    })
    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: cfg)
    monkeypatch.setattr(ENR, "get_config_manager", lambda: cfg)
    monkeypatch.setattr(
        ENR,
        "embed_source_ids",
        lambda audio, metadata, context, runtime=None, on_resolved=None: on_resolved() if on_resolved else None,
    )

    sym = get_mutagen_symbols()

    # 1. Classical track where artist == composer: gets grouping + composer-first sort + provenance.
    d1 = tmp_path / "classical_comp"
    d1.mkdir()
    f1 = make_audio(d1, "flac")
    assert TW.write_tag_fields(
        str(f1),
        {"composer": "Ludwig van Beethoven", "work": "Symphony No. 5"},
    )["success"]
    meta1 = {
        "title": "Symphony No. 5: I. Allegro con brio",
        "artist": "Ludwig van Beethoven",
        "album_artist": "Ludwig van Beethoven",
        "album": "Symphonies Nos. 5 & 7",
        "date": "1963-01-01",
        "genre": "Classical",
        "composer": "Ludwig van Beethoven",
        "work": "Symphony No. 5",
    }
    monkeypatch.setattr(ENR, "extract_source_metadata", lambda *a, **kw: dict(meta1))
    ok1 = ENR.enhance_file_metadata(
        str(f1),
        context={"track_id": 101, "source": "musicbrainz"},
        artist={"name": "Ludwig van Beethoven"},
        album_info={},
    )
    assert ok1 is True

    a1 = mutagen.File(str(f1))
    assert TF.read(a1, sym, "grouping") == ["Symphony No. 5"]
    assert TF.read(a1, sym, "artistsort") == ["Beethoven, Ludwig van"]
    assert TF.read(a1, sym, "albumartistsort") == ["Beethoven, Ludwig van"]

    pconn = sqlite3.connect(str(db_path))
    prov = CS.get_track_provenance(pconn, 101)
    assert "title" in prov
    assert prov["title"]["sources"] == ["musicbrainz"]
    assert prov["artist"]["value"] == "Ludwig van Beethoven"
    pconn.close()

    # 2. Classical track where artist is an orchestra: grouping is set, artistsort is NOT composer!
    d2 = tmp_path / "classical_orch"
    d2.mkdir()
    f2 = make_audio(d2, "flac")
    assert TW.write_tag_fields(
        str(f2),
        {"composer": "Ludwig van Beethoven", "work": "Symphony No. 9"},
    )["success"]
    meta2 = {
        "title": "Symphony No. 9: IV. Presto",
        "artist": "Berlin Philharmonic",
        "album_artist": "Berlin Philharmonic",
        "album": "Beethoven: Symphony No. 9",
        "date": "1977-01-01",
        "genre": "Classical",
        "composer": "Ludwig van Beethoven",
        "work": "Symphony No. 9",
    }
    monkeypatch.setattr(ENR, "extract_source_metadata", lambda *a, **kw: dict(meta2))
    ok2 = ENR.enhance_file_metadata(
        str(f2),
        context={},
        artist={"name": "Berlin Philharmonic"},
        album_info={},
    )
    assert ok2 is True
    a2 = mutagen.File(str(f2))
    assert TF.read(a2, sym, "grouping") == ["Symphony No. 9"]
    assert TF.read(a2, sym, "artistsort") == []
    assert TF.read(a2, sym, "albumartistsort") == []

    # 3. Pop track with work + composer: NOT classical -> no grouping, no songwriter sort!
    d3 = tmp_path / "pop"
    d3.mkdir()
    f3 = make_audio(d3, "flac")
    assert TW.write_tag_fields(str(f3), {"composer": "Sia Furler", "work": "Diamonds"})["success"]
    meta3 = {
        "title": "Diamonds",
        "artist": "Rihanna",
        "album_artist": "Rihanna",
        "album": "Unapologetic",
        "date": "2012-11-19",
        "genre": "Pop",
        "composer": "Sia Furler",
        "work": "Diamonds",
    }
    monkeypatch.setattr(ENR, "extract_source_metadata", lambda *a, **kw: dict(meta3))
    ok3 = ENR.enhance_file_metadata(
        str(f3),
        context={},
        artist={"name": "Rihanna"},
        album_info={},
    )
    assert ok3 is True
    a3 = mutagen.File(str(f3))
    assert TF.read(a3, sym, "grouping") == []
    assert TF.read(a3, sym, "artistsort") == []
    FL.invalidate()


def test_make_it_perfect_applies_phase9_classical_tags(tmp_path, monkeypatch):
    """Make it perfect applies apply_classical_tags to genuine classical tracks."""
    db_path = tmp_path / "mp_classical.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, primary_artist_id INTEGER, title TEXT,
            release_date TEXT, year INTEGER, label TEXT, musicbrainz_id TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, title TEXT,
            isrc TEXT, bpm REAL, mood TEXT, copyright TEXT, musicbrainz_id TEXT, explicit INTEGER);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT);
        """
    )
    f = make_audio(tmp_path, "flac")
    conn.execute("INSERT INTO lib2_artists VALUES (1, 'Johann Sebastian Bach', NULL)")
    conn.execute("INSERT INTO lib2_albums VALUES (1, 1, 'Goldberg Variations', '1981', 1981, 'CBS', NULL)")
    conn.execute("INSERT INTO lib2_tracks VALUES (1, 1, 'Aria', NULL, NULL, NULL, NULL, NULL, 0)")
    conn.execute("INSERT INTO lib2_track_files VALUES (1, 1, ?)", (str(f),))
    CS.record_field_provenance(conn, 1, "genre", "Baroque", ["musicbrainz"], 0.95)
    CS.record_field_provenance(conn, 1, "work", "Goldberg Variations, BWV 988", ["musicbrainz"], 0.95)
    CS.record_field_provenance(conn, 1, "composer", "Johann Sebastian Bach", ["musicbrainz"], 0.95)
    conn.commit()

    class _Cfg:
        def get(self, key, default=None):
            if key == "metadata_enhancement.classical_composer_first_sort":
                return True
            return default

    monkeypatch.setattr("core.metadata.common.get_config_manager", lambda: _Cfg())
    res = MP.run_make_it_perfect(conn, "track", 1, dry_run=False)
    conn.commit()
    assert res["success"] is True
    assert res["updated_files"] == 1

    sym = get_mutagen_symbols()
    audio = mutagen.File(str(f))
    assert TF.read(audio, sym, "grouping") == ["Goldberg Variations, BWV 988"]
    assert TF.read(audio, sym, "artistsort") == ["Bach, Johann Sebastian"]
    conn.close()
