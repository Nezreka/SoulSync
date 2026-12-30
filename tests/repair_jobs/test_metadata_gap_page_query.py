"""A library-wide gap run reads the albums of its own page, not every file."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.repair_jobs import metadata_gap_filler as mgf
from core.repair_jobs.base import JobContext
from database.music_database import MusicDatabase
from tests.lib2_seed import track

PAGE = 5


@pytest.fixture
def library(tmp_path, monkeypatch):
    """20 albums of 3 tracks, ids given out across the albums: one track with
    both ids, one with a gap, one whose MusicBrainz id is only in the map"""
    db = MusicDatabase(str(tmp_path / "music.db"))
    with db._get_connection() as conn:
        for kind, cols in (
                ("full", {"isrc": "X", "musicbrainz_id": "m"}),
                ("gap", {"isrc": "X"}),
                ("mapped", {"isrc": "X", "external_ids": '{"musicbrainz": "m"}'})):
            for n in range(20):
                track(conn, "Artist", f"Album {n}", f"{kind} {n}", path=f"/m/{n}/{kind}.flac", **cols)
        conn.commit()
    monkeypatch.setattr(mgf, "_METADATA_GAP_BATCH", PAGE)
    return db


def _context(db, asked=None, progress=None, scope=None):
    def search_recording(title, artist_name=None, limit=1, **_):
        if asked is not None:
            asked.append(title)
        return []
    return JobContext(
        db=db, transfer_folder="", scope=scope,
        config_manager=SimpleNamespace(get=lambda _key, default=None: default),
        mb_client=SimpleNamespace(search_recording=search_recording, search_artist=lambda *_a, **_k: [],
                                  lookup_recordings_by_isrc=lambda *_a, **_k: []),
        update_progress=(lambda done, total: progress.append((done, total))) if progress is not None else None)


def _count_reads(monkeypatch):
    read, real = [], mgf.active_file_subjects

    def counted(*args, **kwargs):
        out = real(*args, **kwargs)
        read.append(len(out))
        return out
    monkeypatch.setattr(mgf, "active_file_subjects", counted)
    return read


def test_a_page_reads_only_its_albums(library, monkeypatch):
    read = _count_reads(monkeypatch)
    asked = []
    result = mgf.MetadataGapFillerJob().scan(_context(library, asked))
    assert asked == [f"gap {n}" for n in range(PAGE)] and result.scanned == PAGE
    assert sum(read) <= PAGE * 2 * 3 < 60


def test_the_pages_are_those_of_the_full_read_and_wrap(library):
    context = _context(library)
    for cursor in (0, 22, 27, 33, 60):
        page = mgf._next_gap_page(context, cursor, True, True)
        full = mgf.MetadataGapFillerJob._page_from_every_file(context, cursor, True, True)
        if page:
            assert [s["track_id"] for s in page] == [s["track_id"] for s in full]
        else:   # past the last gap: the full read had wrapped already
            assert [s["title"] for s in full] == [f"gap {n}" for n in range(PAGE)]
    asked = []
    for _ in range(5):
        result = mgf.MetadataGapFillerJob().scan(_context(library, asked))
    # the fifth run is back at the first page, and "not there" was remembered
    assert result.scanned == PAGE and asked == [f"gap {n}" for n in range(20)]


def test_a_short_page_asks_for_more_candidates(library, monkeypatch):
    """hand-tagged albums fill the first candidates: the page goes on"""
    monkeypatch.setattr(mgf, "drop_hand_tagged_albums",
                        lambda _c, subjects, _all: [s for s in subjects if int(s["album_title"].split()[1]) >= 12])
    asked = []
    mgf.MetadataGapFillerJob().scan(_context(library, asked))
    assert asked == [f"gap {n}" for n in range(12, 12 + PAGE)]


def test_the_run_says_how_far_it_is(library, monkeypatch):
    monkeypatch.setattr(mgf, "_METADATA_GAP_BATCH", 15)
    progress = []
    mgf.MetadataGapFillerJob().scan(_context(library, progress=progress))
    assert progress == [(0, 15), (10, 15), (15, 15)]
