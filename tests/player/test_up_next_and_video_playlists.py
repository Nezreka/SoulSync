"""tests for manual Up-Next auto-play (TV episodes & movie collections) and Video Playlists."""

from __future__ import annotations

from core.player import video_playlists as VP
from database.player_database import PlayerDatabase
from database.video_database import VideoDatabase


def test_up_next_tv_episodes_across_seasons_and_movie_collections(tmp_path):
    vdb = VideoDatabase(str(tmp_path / "video.db"))
    with vdb._get_connection() as conn:
        # 1. TV show with S1E09, S1E10, S2E01, plus unowned S2E02 and special S0E01
        cur = conn.execute("INSERT INTO shows (title, tmdb_id) VALUES (?, ?)", ("Severance", 95396))
        sid = cur.lastrowid
        s0 = conn.execute("INSERT INTO seasons (show_id, season_number) VALUES (?, 0)", (sid,)).lastrowid
        s1 = conn.execute("INSERT INTO seasons (show_id, season_number) VALUES (?, 1)", (sid,)).lastrowid
        s2 = conn.execute("INSERT INTO seasons (show_id, season_number) VALUES (?, 2)", (sid,)).lastrowid
        conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, title, has_file, runtime_minutes) VALUES (?, ?, 0, 1, 'Special', 1, 30)", (sid, s0))
        e1 = conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, title, has_file, runtime_minutes) VALUES (?, ?, 1, 9, 'The We We Are', 1, 45)", (sid, s1)).lastrowid
        e2 = conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, title, has_file, runtime_minutes) VALUES (?, ?, 1, 10, 'Finale', 1, 50)", (sid, s1)).lastrowid
        e3 = conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, title, has_file, runtime_minutes) VALUES (?, ?, 2, 1, 'Hello Ms Cobel', 1, 55)", (sid, s2)).lastrowid
        conn.execute("INSERT INTO episodes (show_id, season_id, season_number, episode_number, title, has_file, runtime_minutes) VALUES (?, ?, 2, 2, 'Missing', 0, 50)", (sid, s2))

        # 2. Movie collection (3 owned films in release order + 1 unowned)
        m1 = conn.execute("INSERT INTO movies (title, year, release_date, tmdb_collection_id, tmdb_collection_name, has_file, runtime_minutes) VALUES ('LOTR: Fellowship', 2001, '2001-12-19', 119, 'The Lord of the Rings', 1, 178)").lastrowid
        m2 = conn.execute("INSERT INTO movies (title, year, release_date, tmdb_collection_id, tmdb_collection_name, has_file, runtime_minutes) VALUES ('LOTR: Two Towers', 2002, '2002-12-18', 119, 'The Lord of the Rings', 1, 179)").lastrowid
        m3 = conn.execute("INSERT INTO movies (title, year, release_date, tmdb_collection_id, tmdb_collection_name, has_file, runtime_minutes) VALUES ('LOTR: Return of the King', 2003, '2003-12-17', 119, 'The Lord of the Rings', 1, 201)").lastrowid
        conn.execute("INSERT INTO movies (title, year, release_date, tmdb_collection_id, tmdb_collection_name, has_file, runtime_minutes) VALUES ('LOTR: Unowned', 2004, '2004-01-01', 119, 'The Lord of the Rings', 0, 120)")
        conn.commit()

    # TV up-next from S1E09 returns S1E10 then S2E01 (skips special & unowned S2E02)
    tv_next = VP.resolve_up_next(vdb, "episode", e1)
    assert tv_next["reason"] == "next_episode"
    assert [i["item_id"] for i in tv_next["items"]] == [str(e2), str(e3)]

    # Movie up-next from LOTR 1 returns LOTR 2 then LOTR 3 (skips unowned)
    col_next = VP.resolve_up_next(vdb, "movie", m1)
    assert col_next["reason"] == "collection"
    assert col_next["label"] == "The Lord of the Rings"
    assert [i["item_id"] for i in col_next["items"]] == [str(m2), str(m3)]

    # Last movie in collection has nothing left
    assert VP.resolve_up_next(vdb, "movie", m3)["items"] == []


def test_another_copy_of_the_same_movie_is_not_up_next(tmp_path):
    vdb = VideoDatabase(str(tmp_path / "video.db"))
    add = ("INSERT INTO movies (title, year, release_date, tmdb_collection_id, tmdb_collection_name, has_file, "
           "runtime_minutes, server_id) VALUES (?, ?, ?, 10194, 'Toy Story Collection', 1, 100, ?)")
    with vdb._get_connection() as conn:
        four, four_uhd, five, five_uhd = [conn.execute(add, row).lastrowid for row in (
            ("Toy Story 4", 2019, "2019-06-19", "a"), ("Toy Story 4", 2019, "2019-06-19", "b"),
            ("Toy Story 5", 2026, "2026-06-17", "c"), ("Toy Story 5", 2026, "2026-06-17", "d"))]
        conn.commit()

    def after(movie):
        return [i["item_id"] for i in VP.resolve_up_next(vdb, "movie", movie)["items"]]
    assert after(four) == after(four_uhd) == [str(five)]
    assert after(five) == after(five_uhd) == []


def test_video_playlists_crud_and_profile_isolation(tmp_path):
    pdb = PlayerDatabase(str(tmp_path / "player.db"))
    pl = VP.create_playlist(
        pdb, 1, "Friday Marathon",
        description="Best sci-fi",
        items=[{"item_type": "movie", "item_id": "10", "title": "Dune", "duration_s": 9300}],
    )
    assert pl["item_count"] == 1
    added = VP.add_item(pdb, 1, pl["id"], {"item_type": "episode", "item_id": "22", "title": "Andor S1E10", "duration_s": 3000})
    assert added is not None

    # Profile 2 cannot see Profile 1's video playlist
    assert VP.list_playlists(pdb, 2) == []
    assert VP.get_playlist(pdb, 2, pl["id"]) is None

    # Profile 1 sees both items and total duration
    full = VP.get_playlist(pdb, 1, pl["id"])
    assert full["item_count"] == 2
    assert full["total_duration_s"] == 12300

    # Reorder & remove item
    VP.update_playlist(pdb, 1, pl["id"], name="Weekend Sci-Fi", item_order=[added["id"], full["items"][0]["id"]])
    reordered = VP.get_playlist(pdb, 1, pl["id"])
    assert reordered["name"] == "Weekend Sci-Fi"
    assert reordered["items"][0]["item_id"] == "22"

    assert VP.remove_item(pdb, 1, pl["id"], added["id"]) is True
    assert VP.get_playlist(pdb, 1, pl["id"])["item_count"] == 1
    assert VP.delete_playlist(pdb, 1, pl["id"]) is True
    assert VP.list_playlists(pdb, 1) == []


def test_trailer_stream_resolver_validates_and_caches():
    from core.player import trailer_stream as TS

    TS.clear_cache()
    assert TS.validate_key("bad/key") is None
    assert TS.validate_key("dQw4w9WgXcQ") == "dQw4w9WgXcQ"

    calls = {"n": 0}

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            calls["n"] += 1
            return {
                "title": "Official Trailer",
                "duration": 142,
                "url": "https://cdn.example.com/trailer.mp4",
                "ext": "mp4",
                "http_headers": {"User-Agent": "test-agent"},
            }

    first = TS.resolve_trailer("dQw4w9WgXcQ", ydl_factory=FakeYDL)
    second = TS.resolve_trailer("dQw4w9WgXcQ", ydl_factory=FakeYDL)
    assert first is not None
    assert first.url == "https://cdn.example.com/trailer.mp4"
    assert first.content_type == "video/mp4"
    assert second == first
    assert calls["n"] == 1
    TS.clear_cache()
