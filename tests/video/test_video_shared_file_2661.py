"""#2661: soulsync's own row for a file the server's movie already lists (the
1080p of a title whose 4K sits in another library) is folded by the scan."""

from __future__ import annotations

from database.video_database import VideoDatabase


def test_the_imported_row_is_folded_into_the_servers(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "v.db"))
    size = 5_000_000_000
    db.upsert_movie("plex", {"server_id": "123", "title": "Wicked: For Good", "year": 2025, "tmdb_id": 967941,
                             "files": [
        {"relative_path": r"D:\Media\Movies 4K\Wicked For Good (2025)\Wicked For Good (2025) Remux-2160p.mkv",
         "size_bytes": 60_000_000_000},
        {"relative_path": r"D:\Media\Movies\Wicked For Good (2025) [1080p]\Wicked For Good (2025) WEBDL-1080p.mp4",
         "size_bytes": size}]})
    with db.connect() as c:
        c.execute("UPDATE movies SET video_library_id=2")
        c.commit()
    # the 4K is the server's row in Movies 4K: the 1080p import lands in
    # Movies, a library the title isn't in yet, so it gets its own row
    ours = db.own_landed_movie(
        "plex", owned_id="ss:movie:abc", tmdb_id=967941, title="Wicked: For Good", year=2025, library_id=1,
        file={"relative_path": "/media/Movies/Wicked For Good (2025) [1080p]/Wicked For Good (2025) WEBDL-1080p.mp4",
              "size_bytes": size})
    assert db.movies_sharing_a_file("plex") == [ours]


def test_a_different_file_of_the_same_title_is_kept(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "v.db"))
    db.upsert_movie("plex", {"server_id": "123", "title": "Wicked", "year": 2025, "tmdb_id": 967941,
                             "files": [{"relative_path": r"D:\Movies 4K\Wicked\Wicked Remux-2160p.mkv",
                                        "size_bytes": 60_000_000_000}]})
    with db.connect() as c:
        c.execute("UPDATE movies SET video_library_id=2")
        c.commit()
    db.own_landed_movie("plex", owned_id="ss:movie:abc", tmdb_id=967941, title="Wicked", year=2025, library_id=1,
                        file={"relative_path": "/media/Movies/Wicked/Wicked WEBDL-1080p.mp4",
                              "size_bytes": 5_000_000_000})
    assert db.movies_sharing_a_file("plex") == []


def test_a_file_plex_has_not_sized_yet_is_still_the_same_file(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "v.db"))
    db.upsert_movie("plex", {"server_id": "123", "title": "Wicked", "year": 2025, "tmdb_id": 967941, "files": [
        {"relative_path": r"D:\Movies 4K\Wicked\Wicked Remux-2160p.mkv", "size_bytes": 60_000_000_000},
        # plex lists the new file before it has read its size
        {"relative_path": r"D:\Media\Movies\Wicked For Good (2025) [1080p]\Wicked WEBDL-1080p.mp4",
         "size_bytes": None}]})
    with db.connect() as c:
        c.execute("UPDATE movies SET video_library_id=2")
        c.commit()
    ours = db.own_landed_movie(
        "plex", owned_id="ss:movie:abc", tmdb_id=967941, title="Wicked", year=2025, library_id=1,
        file={"relative_path": "/media/Movies/Wicked For Good (2025) [1080p]/Wicked WEBDL-1080p.mp4",
              "size_bytes": 5_000_000_000})
    assert db.movies_sharing_a_file("plex") == [ours]


def test_a_sizeless_file_of_another_movie_with_the_same_name_is_not_taken(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "v.db"))
    db.upsert_movie("plex", {"server_id": "7", "title": "Other", "year": 2001, "tmdb_id": 1, "files": [
        {"relative_path": r"D:\Movies\Other (2001)\movie.mp4", "size_bytes": None}]})
    db.own_landed_movie("plex", owned_id="ss:movie:x", tmdb_id=2, title="Mine", year=2020, library_id=1,
                        file={"relative_path": "/media/Movies/Mine (2020)/movie.mp4", "size_bytes": 5_000_000_000})
    assert db.movies_sharing_a_file("plex") == []


def test_a_scan_takes_over_our_row_by_a_sizeless_file(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "v.db"))
    ours = db.own_landed_movie("plex", owned_id="ss:movie:abc", tmdb_id=None, title="Wicked", year=2025,
                               file={"relative_path": "/media/Movies/Wicked (2025)/Wicked WEBDL-1080p.mp4",
                                     "size_bytes": 5_000_000_000})
    mid = db.upsert_movie("plex", {"server_id": "555", "title": "Wicked", "year": 2025, "files": [
        {"relative_path": r"D:\Media\Movies\Wicked (2025)\Wicked WEBDL-1080p.mp4", "size_bytes": None}]})
    assert mid == ours
