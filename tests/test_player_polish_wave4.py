"""Tests for Wave 4 (+ 4b): audio quality metadata on playable tracks and
'More under an album' (featured on your playlists + sonically similar albums)."""

from __future__ import annotations

import json

from flask import Flask

from api import player as player_api
from core.analysis import music_analysis, sonic
from core.player import album_more
from core.player.sources import music as music_source
from database.music_database import MusicDatabase


def test_audio_info_formats_hires_lossless_and_lossy():
    hires = music_source._audio_info("flac", 2800_000, 96000, 24, 52_000_000, "lossless")
    assert hires["format"] == "FLAC"
    assert hires["bit_depth"] == 24
    assert hires["sample_rate"] == 96000
    assert hires["bitrate_kbps"] == 2800
    assert hires["lossless"] is True

    mp3 = music_source._audio_info(".mp3", 320_000, 44100, None, 8_000_000, "lossy_high")
    assert mp3["format"] == "MP3"
    assert mp3["bitrate_kbps"] == 320
    assert mp3["lossless"] is False

    # All-empty metadata degrades cleanly to nulls / lossless=False
    empty = music_source._audio_info(None, None, None, None, None, None)
    assert empty == {
        "format": None,
        "bitrate_kbps": None,
        "sample_rate": None,
        "bit_depth": None,
        "size_bytes": None,
        "quality_tier": None,
        "lossless": False,
    }


def test_music_locate_track_with_no_file_row_and_with_file_row(tmp_path, monkeypatch):
    import pytest
    from core.player.playable import Refused

    db = MusicDatabase(str(tmp_path / "wave4_locate.db"))
    audio_file = tmp_path / "song.flac"
    audio_file.write_bytes(b"fLaC" + b"\x00" * 64)

    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (1, 'Artist', 'Artist')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Album', 1)")
        conn.execute("INSERT INTO lib2_tracks (id, album_id, title, duration) VALUES (501, 10, 'No File Track', 180000)")
        conn.execute("INSERT INTO lib2_tracks (id, album_id, title, duration) VALUES (502, 10, 'FLAC Track', 240000)")
        conn.execute(
            "INSERT INTO lib2_track_files "
            "(track_id, path, format, bitrate, sample_rate, bit_depth, size, quality_tier, import_status) "
            "VALUES (502, ?, 'flac', 2800000, 96000, 24, 52000000, 'lossless', 'imported')",
            (str(audio_file),),
        )
        conn.commit()

    monkeypatch.setattr("database.music_database.get_database", lambda: db)
    monkeypatch.setattr(music_source, "_scope", lambda: None)
    monkeypatch.setattr(music_source, "hides_explicit", lambda: False)
    monkeypatch.setattr("core.connect.may_play.may_play_track", lambda *a, **kw: True)
    monkeypatch.setattr(music_source, "_on_disk", lambda p: p if p == str(audio_file) else None)

    # Track with NO file row raises Refused(404, "no_file") cleanly (no crash)
    with pytest.raises(Refused) as exc_info:
        music_source.locate("501")
    assert exc_info.value.status == 404
    assert exc_info.value.code == "no_file"

    # Track WITH file row surfaces audio dict in source.public()
    src = music_source.locate("502")
    pub = src.public()
    assert pub["audio"]["format"] == "FLAC"
    assert pub["audio"]["bit_depth"] == 24
    assert pub["audio"]["sample_rate"] == 96000
    assert pub["audio"]["lossless"] is True


def test_album_more_playlists_profile_scoped_and_sonic_similar(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "wave4_more.db"))
    music_analysis.ensure_tables(db)
    sonic.ensure_tables(db)
    monkeypatch.setattr(sonic, "_index", None)
    monkeypatch.setattr(sonic, "_index_db", None)

    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (1, 'Daft Punk', 'Daft Punk')")
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (2, 'Justice', 'Justice')")
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (3, 'Miles Davis', 'Miles Davis')")

        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, genres) VALUES (10, 'Discovery', 1, 2001, 'Electronic')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, genres) VALUES (20, 'Cross', 2, 2007, 'Electronic')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, genres) VALUES (30, 'Kind of Blue', 3, 1959, 'Jazz')")

        for tid, aid, title in [
            (101, 10, "One More Time"),
            (201, 20, "Genesis"),
            (301, 30, "So What"),
        ]:
            conn.execute(
                "INSERT INTO lib2_tracks (id, album_id, title, disc_number, track_number, duration) "
                "VALUES (?, ?, ?, 1, 1, 220000)",
                (tid, aid, title),
            )
            conn.execute(
                "INSERT INTO lib2_track_files (track_id, path, format, quality_tier, import_status) "
                "VALUES (?, ?, 'flac', 'lossless', 'imported')",
                (tid, f"/music/{tid}.flac"),
            )

        # Profile 1 playlist includes track 101; Profile 2 playlist ALSO includes track 101 (must NOT leak!)
        conn.execute(
            "INSERT INTO mirrored_playlists (id, source, source_playlist_id, name, profile_id, image_url, track_count) "
            "VALUES (50, 'user', 'u50', 'French Touch', 1, NULL, 12)"
        )
        conn.execute(
            "INSERT INTO mirrored_playlists (id, source, source_playlist_id, name, profile_id, image_url, track_count) "
            "VALUES (51, 'user', 'u51', 'Other User Mix', 2, NULL, 8)"
        )
        conn.execute(
            "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, album_name, extra_data) "
            "VALUES (50, 0, 'One More Time', 'Daft Punk', 'Discovery', ?)",
            (json.dumps({"lib2_track_id": 101}),),
        )
        conn.execute(
            "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, album_name, extra_data) "
            "VALUES (51, 0, 'One More Time', 'Daft Punk', 'Discovery', ?)",
            (json.dumps({"lib2_track_id": 101}),),
        )
        conn.commit()

    # 1. With sonic.similar_tracks returning track 201 (Cross) high and 301 (Kind of Blue) low
    monkeypatch.setattr(
        sonic,
        "similar_tracks",
        lambda _db, tid, limit=25: (
            [{"track_id": 201, "score": 0.92}, {"track_id": 301, "score": 0.20}] if tid == 101 else []
        ),
    )

    out = album_more.album_more(db, 10, profile_id=1, limit=12)
    # Profile scoping: ONLY profile 1's playlist 'French Touch', never profile 2's!
    assert [p["id"] for p in out["featured_on"]] == [50]
    assert out["featured_on"][0]["matched_tracks"] == 1
    # Sonic similar albums: excludes album 10 itself, ranks Cross (20) above Kind of Blue (30)
    assert [a["id"] for a in out["similar_albums"]] == [20, 30]
    assert out["similar_albums"][0]["reason"] == "sonic"

    # 2. Genre fallback when sonic returns nothing yet
    monkeypatch.setattr(sonic, "similar_tracks", lambda _db, tid, limit=25: [])
    out_genre = album_more.album_more(db, 10, profile_id=1, limit=12)
    assert [a["id"] for a in out_genre["similar_albums"]] == [20]
    assert out_genre["similar_albums"][0]["reason"] == "genre"

    # 3. Flask API route /api/player/music/album/10/more
    app = Flask(__name__)
    app.secret_key = "test-w4"
    app.register_blueprint(player_api.bp)
    monkeypatch.setattr(player_api, "get_database", lambda: db)
    monkeypatch.setattr("core.profile_context.get_current_profile_id", lambda: 1)
    monkeypatch.setattr("core.profile_context.is_admin_request", lambda: True)

    c = app.test_client()
    resp = c.get("/api/player/music/album/10/more")
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert body["success"] is True
    assert body["featured_on"][0]["name"] == "French Touch"
    assert body["similar_albums"][0]["title"] == "Cross"


def test_under_an_album_come_other_albums_of_its_genre_with_covers_that_open(tmp_path, monkeypatch):
    """until its songs are analyzed, an album gets others of its genre. each one
    got the first twelve of the library, and their covers were the media
    server's own paths, which only the media server can open"""
    db = MusicDatabase(str(tmp_path / "wave4_genre.db"))
    monkeypatch.setattr(sonic, "similar_tracks", lambda _db, tid, limit=25: [])
    with db._get_connection() as conn:
        for artist in range(1, 41):
            conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (?, ?, ?)",
                         (artist, f"Artist {artist}", f"Artist {artist}"))
            for n in range(3):
                album = artist * 10 + n
                conn.execute(
                    "INSERT INTO lib2_albums (id, title, primary_artist_id, year, genres, image_url) "
                    "VALUES (?, ?, ?, 2001, '[\"Electronic\"]', ?)",
                    (album, f"Album {album}", artist, f"/library/metadata/{album}/thumb/1"))
                conn.execute("INSERT INTO lib2_tracks (id, album_id, title, disc_number, track_number, duration) "
                             "VALUES (?, ?, 'Song', 1, 1, 220000)", (album, album))
                # the third one of each is only wished for
                if n < 2:
                    conn.execute("INSERT INTO lib2_track_files (track_id, path, format, import_status) "
                                 "VALUES (?, ?, 'flac', 'imported')", (album, f"/music/{album}.flac"))
        conn.commit()

    def under(album):
        return album_more.similar_albums_for_album(db, album, limit=12)

    picks = {album: [a["id"] for a in under(album)] for album in (10, 120, 251, 400)}
    for album, ids in picks.items():
        assert len(ids) == 12 and album not in ids
        assert all(i % 10 < 2 for i in ids), "an album without a single file"
        assert len({i // 10 for i in ids}) == 12, "an artist twice, with 40 to choose from"
        assert ids == [a["id"] for a in under(album)], "another choice at every look"
    assert len({tuple(ids) for ids in picks.values()}) == 4
    assert all(a["image_url"] == f"/api/library/v2/artwork/album/{a['id']}?size=thumb" for a in under(10))


def test_a_small_genre_gives_all_it_has(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "wave4_small.db"))
    monkeypatch.setattr(sonic, "similar_tracks", lambda _db, tid, limit=25: [])
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (1, 'Solo', 'Solo')")
        for album, genre in ((1, "Polka"), (2, "Polka"), (3, "Polka"), (900, "Polka"), (5, "Jazz")):
            conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, genres) VALUES (?, ?, 1, 2001, ?)",
                         (album, f"Album {album}", genre))
            conn.execute("INSERT INTO lib2_tracks (id, album_id, title, disc_number, track_number, duration) "
                         "VALUES (?, ?, 'Song', 1, 1, 220000)", (album, album))
            conn.execute("INSERT INTO lib2_track_files (track_id, path, format, import_status) "
                         "VALUES (?, ?, 'flac', 'imported')", (album, f"/music/{album}.flac"))
        conn.commit()
    for album in (1, 2, 3, 900):
        got = {a["id"] for a in album_more.similar_albums_for_album(db, album)}
        assert got == {1, 2, 3, 900} - {album}


def test_album_more_leaves_out_request_lists_and_reads_playlists_in_one_query(tmp_path):
    """a request list is a download tool, not a playlist to open (the player's
    shelf leaves them out, so tapping one 404'd); and every playlist's songs
    come in one query, not one per playlist"""
    db = MusicDatabase(str(tmp_path / "wave4_req.db"))
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (1, 'Daft Punk', 'Daft Punk')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Discovery', 1)")
        conn.execute("INSERT INTO lib2_tracks (id, album_id, title, disc_number, track_number) "
                     "VALUES (101, 10, 'One More Time', 1, 1)")
        for pid, name, req in [(60, "Party", 0), (61, "Requests", 1), (62, "Drive", 0)]:
            conn.execute(
                "INSERT INTO mirrored_playlists (id, source, source_playlist_id, name, profile_id, track_count,"
                " is_request_list) VALUES (?, 'user', ?, ?, 1, 1, ?)", (pid, f"u{pid}", name, req))
            conn.execute(
                "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, extra_data) "
                "VALUES (?, 0, 'One More Time', 'Daft Punk', ?)", (pid, json.dumps({"lib2_track_id": 101})))
        conn.commit()

    real = db._get_connection
    seen = []

    def counting():
        conn = real()
        conn.set_trace_callback(lambda sql: seen.append(sql))
        return conn

    db._get_connection = counting
    out = album_more.featured_on_playlists(db, 10, 1)
    assert sorted(p["name"] for p in out) == ["Drive", "Party"]
    assert sum("mirrored_playlist_tracks" in s for s in seen) == 1


def test_an_artists_playlists_know_guests_and_other_spellings(tmp_path):
    """the artist's page lists the playlists they're on: as a guest and under
    another spelling too, not an act whose name only contains theirs, not a
    request list, and nobody else's"""
    db = MusicDatabase(str(tmp_path / "onlists.db"))
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name) VALUES (1, 'Beyoncé', 'Beyoncé')")
        conn.execute("INSERT INTO lib2_artists (id, name, sort_name, canonical_artist_id)"
                     " VALUES (2, 'Queen Bey', 'Queen Bey', 1)")
        conn.commit()

    def playlist(name, artists, profile=1, **more):
        pk = db.mirror_playlist(source="file", source_playlist_id=name, name=name, profile_id=profile, tracks=[
            {"track_name": f"{name} {n}", "artist_name": a, "source_track_id": f"{name}{n}"}
            for n, a in enumerate(artists)])
        if more:
            with db._get_connection() as conn:
                conn.execute("UPDATE mirrored_playlists SET is_request_list = 1 WHERE id = ?", (pk,))
                conn.commit()
        return pk

    party = playlist("Party", ["Beyonce", "JAY-Z feat. Beyoncé", "Somebody"])
    drive = playlist("Drive", ["Queen Bey"])
    playlist("Tribute", ["Beyoncé Tribute Band"])
    playlist("Asked", ["Beyoncé"], asked=True)
    kids = playlist("Theirs", ["Beyoncé"], profile=2)

    for artist in (1, 2):
        got = album_more.playlists_with_artist(db, artist, 1)
        assert [(p["id"], p["name"], p["matched_tracks"]) for p in got] == [(party, "Party", 2), (drive, "Drive", 1)]
    assert [p["id"] for p in album_more.playlists_with_artist(db, 1, 2)] == [kids]
    assert album_more.playlists_with_artist(db, 77, 1) == []
