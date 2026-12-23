"""Regression tests for Nezreka/SoulSync#2808: preserve Plex/Jellyfin movie
``{edition-...}`` across server scan, DB queries, Naming Conformance, Mass Rename,
and bulk move plans (including legacy DB rows where ``media_files.edition`` is NULL).
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.video import bulk_ops, file_ops, libraries, mass_rename, organization
from core.video.repair.base import JobContext
from core.video.repair.naming_conformance import NamingConformanceJob
from core.video.sources import JellyfinVideoSource, PlexVideoSource
from database.video_database import VideoDatabase

EDITION_TEMPLATE = "$title ($year)/$title ($year) {edition-$edition} $quality"
MOVIE_FILENAME = "13 Assassins (2010) {edition-Extended Cut} Bluray-1080p.mkv"


@pytest.fixture()
def env(tmp_path):
    import api.video as videoapi

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    movies = tmp_path / "Movies"
    movies.mkdir()
    db.set_setting("movies_path", str(movies))
    organization.save(db, {**organization.default_settings(), "movie_template": EDITION_TEMPLATE})
    try:
        yield db, movies, tmp_path
    finally:
        videoapi._video_db = None


def _seed_13_assassins(db: VideoDatabase, movies_dir, *, edition="Extended Cut", server_id="p-13"):
    folder = movies_dir / "13 Assassins (2010)"
    folder.mkdir(exist_ok=True)
    path = folder / MOVIE_FILENAME
    path.write_bytes(b"x" * 2048)
    file_entry = {
        "relative_path": str(path),
        "size_bytes": path.stat().st_size,
        "resolution": "1080p",
        "video_codec": "h264",
    }
    if edition is not None:
        file_entry["edition"] = edition
    mid = db.upsert_movie("plex", {
        "server_id": server_id,
        "title": "13 Assassins",
        "year": 2010,
        "tmdb_id": 58857,
        "file": file_entry,
    })
    return mid, path


# ── PlexVideoSource._part_files ───────────────────────────────────────────────

def test_plex_part_files_extracts_edition_from_filename():
    obj = SimpleNamespace(
        title="13 Assassins",
        duration=8460000,
        editionTitle=None,
        media=[SimpleNamespace(
            videoResolution="1080p",
            aspectRatio=2.39,
            videoCodec="h264",
            audioCodec="dts",
            audioChannels=6,
            parts=[SimpleNamespace(
                file="/movies/13 Assassins (2010)/13 Assassins (2010) {edition-Extended Cut} Bluray-1080p.mkv",
                size=10_000_000,
            )],
        )],
    )
    files = PlexVideoSource._part_files(obj)
    assert len(files) == 1
    assert files[0]["edition"] == "Extended Cut"


def test_plex_part_files_preserves_title_guard():
    obj = SimpleNamespace(
        title="Extended Family",
        duration=5400000,
        editionTitle=None,
        media=[SimpleNamespace(
            videoResolution="1080p",
            aspectRatio=1.85,
            videoCodec="h264",
            audioCodec="aac",
            audioChannels=2,
            parts=[SimpleNamespace(
                file="/movies/Extended Family (2023)/Extended Family (2023) Bluray-1080p.mkv",
                size=5_000_000,
            )],
        )],
    )
    files = PlexVideoSource._part_files(obj)
    assert len(files) == 1
    assert "edition" not in files[0]


def test_plex_part_files_falls_back_to_string_edition_title():
    obj = SimpleNamespace(
        title="Alien",
        duration=7000000,
        editionTitle="Director's Cut",
        media=[SimpleNamespace(
            videoResolution="1080p",
            aspectRatio=2.35,
            videoCodec="h264",
            audioCodec="dts",
            audioChannels=6,
            parts=[SimpleNamespace(
                file="/movies/Alien (1979)/Alien (1979) Bluray-1080p.mkv",
                size=8_000_000,
            )],
        )],
    )
    files = PlexVideoSource._part_files(obj)
    assert len(files) == 1
    assert files[0]["edition"] == "Director's Cut"


def test_plex_part_files_ignores_non_str_magicmock_edition_title():
    part = MagicMock()
    part.file = "/movies/Heat (1995)/Heat (1995) Bluray-1080p.mkv"
    part.size = 9_000_000
    media = MagicMock()
    media.parts = [part]
    media.videoResolution = "1080p"
    media.aspectRatio = 2.39
    media.videoCodec = "h264"
    media.audioCodec = "dts"
    media.audioChannels = 6
    obj = MagicMock()
    obj.title = "Heat"
    obj.duration = 10200000
    obj.media = [media]
    # obj.editionTitle is a MagicMock (non-str) and must be ignored
    files = PlexVideoSource._part_files(obj)
    assert len(files) == 1
    assert "edition" not in files[0]


def _plex_movie(edition_attr=""):
    """a real plexapi Movie the way a section listing hands it over: partial"""
    import xml.etree.ElementTree as ET
    from plexapi.video import Movie
    xml = ('<Video type="movie" ratingKey="7" key="/library/metadata/7" title="Heat" '
           'duration="10200000"' + edition_attr + '><Media videoResolution="1080p" '
           'videoCodec="h264" audioCodec="dts" audioChannels="6">'
           '<Part file="/movies/Heat (1995)/Heat (1995) Bluray-1080p.mkv" size="9000000"/>'
           '</Media></Video>')
    return Movie(MagicMock(), ET.fromstring(xml), initpath="/library/sections/1/all")


def test_plex_part_files_never_reloads_a_movie_with_no_edition(monkeypatch):
    # plexapi reloads a partial item for any attr that reads None: one request
    # per movie on a full scan if the edition is read with getattr
    from plexapi.video import Movie
    reloads = []
    monkeypatch.setattr(Movie, "_reload", lambda self, *a, **k: reloads.append(self) or self)
    movie = _plex_movie()
    assert movie.isPartialObject()
    files = PlexVideoSource._part_files(movie)
    assert len(files) == 1 and "edition" not in files[0]
    assert reloads == []


def test_plex_part_files_reads_a_listed_edition_title(monkeypatch):
    from plexapi.video import Movie
    monkeypatch.setattr(Movie, "_reload", lambda self, *a, **k: pytest.fail("reloaded"))
    files = PlexVideoSource._part_files(_plex_movie(' editionTitle="Director\'s Cut"'))
    assert files[0]["edition"] == "Director's Cut"


# ── JellyfinVideoSource._files ────────────────────────────────────────────────

def test_jellyfin_files_extracts_edition_with_media_sources():
    item = {
        "Name": "13 Assassins",
        "RunTimeTicks": 8460_0000_000,
        "MediaSources": [{
            "Path": "/movies/13 Assassins (2010)/13 Assassins (2010) {edition-Extended Cut} Bluray-1080p.mkv",
            "Size": 10_000_000,
            "MediaStreams": [],
        }],
    }
    files = JellyfinVideoSource._files(item)
    assert len(files) == 1
    assert files[0]["edition"] == "Extended Cut"


def test_jellyfin_files_extracts_edition_from_bare_path():
    item = {
        "Name": "13 Assassins",
        "Path": "/movies/13 Assassins (2010)/13 Assassins (2010) {edition-Extended Cut} Bluray-1080p.mkv",
    }
    files = JellyfinVideoSource._files(item)
    assert len(files) == 1
    assert files[0]["edition"] == "Extended Cut"


def test_jellyfin_files_preserves_title_guard():
    item = {
        "Name": "Extended Family",
        "Path": "/movies/Extended Family (2023)/Extended Family (2023) Bluray-1080p.mkv",
    }
    files = JellyfinVideoSource._files(item)
    assert len(files) == 1
    assert "edition" not in files[0]


# ── DB roundtrip ──────────────────────────────────────────────────────────────

def test_db_roundtrip_stores_and_reads_edition(env):
    db, movies, _ = env
    mid, _ = _seed_13_assassins(db, movies, edition="Extended Cut")

    owned = db.repair_owned_movie_files()
    assert len(owned) == 1
    assert owned[0]["edition"] == "Extended Cut"

    lib_files = db.repair_library_files()
    assert len(lib_files) == 1
    assert lib_files[0]["edition"] == "Extended Cut"

    title_files = db.library_title_files("movie", mid)
    assert len(title_files) == 1
    assert title_files[0]["edition"] == "Extended Cut"


# ── Naming conformance, mass rename, and move_plan ───────────────────────────

@pytest.mark.parametrize("legacy_null", [False, True])
def test_naming_and_rename_preserve_edition(env, legacy_null):
    db, movies, tmp_path = env
    mid, movie_path = _seed_13_assassins(
        db,
        movies,
        edition=None if legacy_null else "Extended Cut",
    )
    if legacy_null:
        conn = db._get_connection()
        conn.execute("UPDATE media_files SET edition = NULL WHERE movie_id = ?", (mid,))
        conn.commit()
        conn.close()

    settings = organization.load(db)
    rows = db.repair_library_files()
    assert len(rows) == 1
    if legacy_null:
        assert rows[0]["edition"] is None
    else:
        assert rows[0]["edition"] == "Extended Cut"

    # file_ops.name_check keeps {edition-Extended Cut}
    check = file_ops.name_check(rows[0], str(movie_path), [str(movies)], settings)
    assert check["why"] is None
    assert file_ops.same_path(check["path"], str(movie_path))

    # NamingConformanceJob.scan produces 0 mismatch findings
    findings = []
    ctx = JobContext(
        db=db,
        create_finding=lambda **kw: findings.append(kw) or True,
    )
    res = NamingConformanceJob().scan(ctx)
    assert res.scanned == 1
    assert [f for f in findings if f["finding_type"] == "naming_mismatch"] == []

    # mass_rename._movie_fields carries edition and preview produces 0 entries
    owned = db.repair_owned_movie_files()
    assert len(owned) == 1
    fields = mass_rename._movie_fields(owned[0])
    assert "edition" in fields
    assert fields["edition"] == (None if legacy_null else "Extended Cut")

    preview = mass_rename.preview()
    assert preview["unresolved"] == 0
    assert preview["entries"] == []

    # bulk_ops.move_plan preserves {edition-Extended Cut} in destination path
    dest_root = tmp_path / "MoviesArchive"
    dest_root.mkdir()
    dest_lib = libraries.create_library(db, {
        "kind": "movie",
        "name": "Archive",
        "path": str(dest_root),
    })
    plan = bulk_ops.move_plan(db, "movie", mid, dest_lib["id"])
    assert len(plan["moves"]) == 1
    expected_dest = os.path.join(str(dest_root), "13 Assassins (2010)", MOVIE_FILENAME)
    assert file_ops.same_path(plan["moves"][0]["to"], expected_dest)
