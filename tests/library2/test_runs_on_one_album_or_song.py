"""A maintenance job asked for one album or one song looks at that alone, and
one that judges a whole album or compares albums still reads what it needs."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest

from core.repair_jobs import get_all_jobs
from core.repair_jobs.base import (
    JobContext, build_artist_file_scope, build_release_file_scope, get_scope_entities)
from database.music_database import MusicDatabase


class _Config:
    def __init__(self, root):
        self.values = {"genre_whitelist.enabled": True, "genre_whitelist.genres": ["Folk"],
                       "library.music_paths": [str(root)]}

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def lib(tmp_path):
    """Lanterns with two songs and Harbour with one by Oda Finch, Tides with one by Wren Vale"""
    root = tmp_path / "music"
    root.mkdir()
    db = MusicDatabase(str(tmp_path / "music.db"))
    with closing(db._get_connection()) as conn:
        for artist, name in ((1, "Oda Finch"), (2, "Wren Vale")):
            conn.execute("INSERT INTO lib2_artists(id, name, name_key, genres) VALUES(?, ?, ?, ?)",
                         (artist, name, name.lower(), json.dumps(["seen live"])))
        for album, artist, title in ((1, 1, "Lanterns"), (2, 1, "Harbour"), (3, 2, "Tides")):
            conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title, album_type, genres, musicbrainz_id,"
                         " expected_track_count) VALUES(?, ?, ?, 'album', ?, ?, 9)",
                         (album, artist, title, json.dumps(["seen live"]), f"mb-{album}"))
            conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?, ?)", (album, artist))
        for song, album in ((1, 1), (2, 1), (3, 2), (4, 3)):
            path = root / f"{song}.flac"
            path.write_bytes(b"fLaC")
            conn.execute("INSERT INTO lib2_tracks(id, album_id, title, track_number) VALUES(?, ?, ?, ?)",
                         (song, album, f"Song {song}", song))
            conn.execute("INSERT INTO lib2_track_files(id, track_id, path, format, is_primary)"
                         " VALUES(?, ?, ?, 'flac', 1)", (song, song, str(path)))
        conn.commit()
    (root / "loose.flac").write_bytes(b"fLaC")
    lib = type("Lib", (), {"db": db, "root": root, "config": _Config(root)})()

    def scope(about):
        kind, entity_id = about
        if kind == "artist":
            return build_artist_file_scope(db, entity_id)
        return build_release_file_scope(db, kind, entity_id)[1]

    def run(job_id, about=None, **kw):
        found = []
        result = get_all_jobs()[job_id]().scan(JobContext(
            db=db, config_manager=lib.config, transfer_folder=str(root), scope=scope(about) if about else None,
            create_finding=lambda **finding: found.append(finding) or True, **kw))
        assert not result.errors, result
        return sorted({f["entity_id"].replace("lib2", f["entity_type"]) for f in found})

    lib.scope, lib.run = scope, run
    return lib


ALBUM, SONG, ARTIST = ("album", 1), ("track", 1), ("artist", 1)


def test_the_scope_of_an_album_or_a_song_is_its_files(lib):
    title, scope = build_release_file_scope(lib.db, "album", 1)
    assert title == "Lanterns" and scope["file_paths"] == [str(lib.root / "1.flac"), str(lib.root / "2.flac")]
    assert build_release_file_scope(lib.db, "track", 2)[1]["file_paths"] == [str(lib.root / "2.flac")]
    with pytest.raises(ValueError, match="not found"):
        build_release_file_scope(lib.db, "album", 99)
    with closing(lib.db._get_connection()) as conn:
        assert get_scope_entities(JobContext(lib.db, "", None), conn) is None
        assert get_scope_entities(JobContext(lib.db, "", None, scope=lib.scope(SONG)), conn) == {
            ("track", 1), ("album", 1)}
        assert ("artist", 1) in get_scope_entities(JobContext(lib.db, "", None, scope=lib.scope(ARTIST)), conn)
        conn.execute("UPDATE lib2_track_files SET file_state='deleted' WHERE track_id=1")
        conn.commit()
    # "nothing found" on it would read as "nothing wrong with it"
    with pytest.raises(ValueError, match="no file"):
        build_release_file_scope(lib.db, "track", 1)


def test_genre_cleanup(lib):
    assert lib.run("genre_cleanup") == ["album:1", "album:2", "album:3", "artist:1", "artist:2"]
    assert lib.run("genre_cleanup", ALBUM) == lib.run("genre_cleanup", SONG) == ["album:1"]
    assert lib.run("genre_cleanup", ARTIST) == ["album:1", "album:2", "artist:1"]


def test_genre_enrichment(lib, monkeypatch):
    nothing = dict.fromkeys(("translations", "rejected_genres", "ambiguous_genres"), [])
    monkeypatch.setattr("core.repair_jobs.genre_enrichment.propose_genres", lambda *_a, **_k: {
        **nothing, "added_genres": ["Folk"], "omitted_due_to_cap": False})
    seen = []
    assert lib.run("genre_enrichment", ALBUM, update_progress=lambda *at: seen.append(at)) == ["album:1"]
    assert seen[-1] == (1, 1)
    assert lib.run("genre_enrichment", ARTIST) == ["album:1", "album:2", "artist:1"]


def test_suspect_album_tags(lib):
    assert lib.run("suspect_album_tag_detector") == ["track:3", "track:4"]
    assert lib.run("suspect_album_tag_detector", ("album", 2)) == ["track:3"]
    assert lib.run("suspect_album_tag_detector", ALBUM) == []


def test_fake_lossless_measures_only_the_asked_files(lib, monkeypatch):
    from core.repair_jobs import fake_lossless_detector as job
    measured, retired = [], []
    monkeypatch.setattr(job, "_is_ffprobe_available", lambda: True)
    monkeypatch.setattr(job, "_analyze_file", lambda path: measured.append(Path(path).name))
    monkeypatch.setattr(job, "retire_unmeasured_findings", lambda _db: retired.append(1))
    lib.run("fake_lossless_detector", SONG)
    assert measured == ["1.flac"] and not retired
    lib.run("fake_lossless_detector")
    assert sorted(measured[1:]) == ["1.flac", "2.flac", "3.flac", "4.flac", "loose.flac"] and retired


def test_a_scoped_run_walks_only_the_folders_of_its_files(lib, monkeypatch):
    from core.repair_jobs import filesystem_subjects
    from types import SimpleNamespace
    for folder in ("a/one", "b/two"):
        (lib.root / folder).mkdir(parents=True)
        (lib.root / folder / "new.flac").write_bytes(b"fLaC")
    walked, real = [], filesystem_subjects.walk_library

    def walk(root):
        for folder, dirs, files in real(root):
            walked.append(Path(folder).relative_to(lib.root).as_posix())
            yield folder, dirs, files

    monkeypatch.setattr(filesystem_subjects, "walk_library", walk)
    wanted = lib.root / "a/one/new.flac"
    context = SimpleNamespace(db=lib.db, config_manager=lib.config, transfer_folder=str(lib.root),
                              scope={"file_paths": [str(wanted)]}, check_stop=lambda: False)
    assert [Path(p) for p in filesystem_subjects.filesystem_audio_files(context)] == [wanted]
    assert walked == [".", "a", "a/one"]


def test_quality_info_is_read_for_the_asked_files(lib, monkeypatch):
    read = []
    monkeypatch.setattr("core.library2.scan.rescan_files", lambda _db, file_ids: read.append(sorted(file_ids)) or {})
    monkeypatch.setattr("core.repair_jobs.quality_info_backfill._record_misses", lambda *_a: None)
    for about in (ALBUM, SONG, None):
        lib.run("quality_info_backfill", about)
    assert read == [[1, 2], [1], [1, 2, 3, 4]]


def test_covers_are_looked_up_for_the_asked_album(lib, monkeypatch):
    from core.repair_jobs import missing_cover_art as job
    albums, artists = [], []
    monkeypatch.setattr("core.metadata.artist_artwork.candidates", lambda name, **_k: artists.append(name) or {})
    monkeypatch.setattr(job, "active_album_subject_chunks", lambda *_a, only=None, **_k: albums.append(only) or iter(()))
    for about in (ALBUM, SONG, ARTIST, None):
        lib.run("missing_cover_art", about)
    assert albums == [{1}, {1}, {1, 2}, None]
    assert sorted(artists) == ["Oda Finch", "Oda Finch", "Wren Vale"], "an album run asks for no artist's photo"


def test_release_years_weigh_the_album_and_write_the_song(lib, monkeypatch):
    from core.repair_jobs import album_release_year_repair as job
    weighed, compared = [], []
    monkeypatch.setattr(job, "ensure_original_dates", lambda _conn, _album, tracks, *_a, **_k: weighed.append(len(tracks)))
    monkeypatch.setattr(job, "files_behind", lambda _conn, tracks, _reads: compared.append(
        sorted(t["file_id"] for t in tracks)) or [])
    monkeypatch.setattr(job.AlbumReleaseYearRepairJob, "_client", staticmethod(lambda: object()))
    for about in (SONG, ALBUM, None):
        lib.run("album_release_year_repair", about)
    assert weighed[:2] == [2, 2] and compared[:2] == [[1], [1, 2]]
    assert sorted(compared[2:]) == [[1, 2], [3], [4]]


@pytest.mark.parametrize("about", [ALBUM, SONG])
def test_what_judges_an_album_reads_all_its_songs(lib, monkeypatch, about):
    """one song of an album is no edition, no compilation and no file tag plan"""
    read = []
    monkeypatch.setattr("core.library2.edition_review.propose_album_edition",
                        lambda _db, _c, _album, file_subjects, **_k: read.append(sorted(
                            f["track_id"] for f in file_subjects)))
    monkeypatch.setattr("core.repair_jobs.compilation_origins.stored_plan",
                        lambda _conn, _album, _mb, tracks, *_a: read.append([t["file_id"] for t in tracks]) or {})
    monkeypatch.setattr("core.library2.tags_to_library.plan",
                        lambda _db, tracks, **_k: read.append(tracks) or {"counts": {"unreadable": 1}})
    monkeypatch.setattr("core.repair_jobs.use_file_tags.describe_plan", lambda _plan: [])
    for job_id in ("album_edition_review", "compilation_origins", "use_file_tags"):
        lib.run(job_id, about, mb_client=object())
    assert read == [[1, 2]] * 3


def test_the_metadata_check_looks_at_the_asked_songs(lib, monkeypatch):
    songs = []
    monkeypatch.setattr("core.library2.integrity.look_at_song", lambda _conn, song: songs.append(song))
    for about in (SONG, ALBUM, None):
        lib.run("metadata_integrity", about)
    assert songs == [1, 1, 2, 1, 2, 3, 4]


def test_every_job_that_takes_files_says_it_does():
    """the ones left out look at the whole library or at no album at all"""
    whole = {job_id for job_id, job in get_all_jobs().items() if not job.supports_file_scope}
    assert whole == {
        "album_catalogue_backfill", "artist_merge_review", "artist_nfo_backfill", "cache_evictor",
        "empty_folder_cleaner", "expired_download_cleaner", "monitored_discography_refresh",
        "monitoring_list_reconcile", "native_enrichment_sweep", "orphan_file_detector", "provider_id_check",
        "skip_audit_cleanup", "untagged_downloads"}
