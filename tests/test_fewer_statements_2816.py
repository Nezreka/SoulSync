"""#2816, #2649: with other threads busy every statement waits for its turn
again, so what a page costs is how many it asks. These hold the count for the
reads that asked once per profile, per edition or per artist."""

from __future__ import annotations

import pytest

from core.security import oidc_only
from database.music_database import MusicDatabase


class _Settings:
    def get(self, _key, default=None):
        return default


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "m.db"))


def _opens(db, call):
    seen = []
    real = db._get_connection
    db._get_connection = lambda *a, **k: seen.append(1) or real(*a, **k)
    try:
        return call(), len(seen)
    finally:
        del db._get_connection


def test_the_sign_in_status_does_not_ask_per_profile(db):
    ids = [db.create_profile(name=f"p{n}") for n in range(12)]
    with db._get_connection() as conn:
        conn.execute("UPDATE profiles SET oidc_identity='me' WHERE id=?", (ids[0],))
        conn.execute("UPDATE profiles SET password_hash='x' WHERE id=?", (ids[1],))
        conn.commit()
    out, opens = _opens(db, lambda: oidc_only.status(_Settings(), db=db))
    assert opens <= 3
    unlinked = {p["id"] for p in out["unlinked"]}
    assert ids[0] not in unlinked and set(ids[1:]) <= unlinked and 1 in unlinked
    every = db.all_profile_sign_in_methods()
    assert every == {pid: db.profile_sign_in_methods(pid) for pid in every}
    assert every[ids[0]]["oidc"] and every[ids[1]] == {"password": True, "plex": False, "oidc": False}


def test_an_unreadable_profile_table_reads_as_nobody_linked(db, monkeypatch):
    db.create_profile(name="p")
    monkeypatch.setattr(db, "all_profile_sign_in_methods", lambda: {})
    assert len(oidc_only.status(_Settings(), db=db)["unlinked"]) == 2


def test_nothing_waiting_asks_no_profile_about_requests(db, monkeypatch):
    from api import music_requests
    for n in range(12):
        db.create_profile(name=f"p{n}", can_download=False)
    (pending, held), opens = _opens(
        db, lambda: (music_requests._pending_groups(db), music_requests._awaiting_groups(db)))
    assert pending == [] and held == []
    assert opens <= 3


def test_the_inbox_badge_counts_what_the_list_shows(db):
    from core.discovery import inbox
    assert inbox.unread_count(db, 1) == 0
    for n in range(4):
        inbox.upsert(db, 1, "new_release", f"k{n}", title=f"T{n}", artist_name=f"A{n}", payload={"x": "y" * 50})
    items = inbox.list_items(db, 1)
    inbox.set_state(db, 1, items[0]["id"], "saved")
    assert inbox.unread_count(db, 1) == len(inbox.list_items(db, 1)) == 3
    db.add_blocklist_entry(1, "artist", items[1]["artist_name"])
    assert inbox.unread_count(db, 1) == len(inbox.list_items(db, 1)) == 2


def test_a_connection_is_handed_back_with_one_question(db):
    asked = []
    conn = db._get_connection()
    conn.execute("SELECT 1").fetchone()
    raw = conn._slot.raw

    class Counting:
        def __getattr__(self, name):
            return getattr(raw, name)

        def execute(self, sql, *args):
            asked.append(sql)
            return raw.execute(sql, *args)

    from database import connection_pool as pool
    slot = conn._slot
    slot.raw = Counting()
    try:
        pool._return_slot(slot, conn._path)
    finally:
        slot.raw = raw
    assert len(asked) == 1


def test_the_watchlist_opens_without_a_write_or_a_walk_of_every_artist(db):
    db.add_artist_to_watchlist("dz1", "Nobody Here", profile_id=1, source="deezer")
    seen = []
    with db._get_connection() as conn:
        conn.executemany("INSERT INTO lib2_artists(name, musicbrainz_id) VALUES(?, ?)",
                         [(f"Artist {n}", f"mb{n}") for n in range(50)])
        conn.commit()
    real = db._get_connection

    def traced(*a, **k):
        conn = real(*a, **k)
        conn.set_trace_callback(seen.append)
        return conn
    db._get_connection = traced
    try:
        assert db.backfill_watchlist_musicbrainz_ids_from_library(profile_id=1) == 0
    finally:
        del db._get_connection
    asked = [s for s in seen if "lib2_artists" in s]
    assert len(asked) == 1 and not any("UPDATE" in s.upper().split("WHERE")[0] for s in seen)
    with db._get_connection() as conn:
        plan = [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + asked[0])]
    assert not any(p.startswith("SCAN a") for p in plan), plan


def test_the_hourly_edition_pass_asks_per_page_not_per_edition(db):
    from core.library2.editions import backfill_editions, sync_edition_facts
    with db._get_connection() as conn:
        artist = conn.execute("INSERT INTO lib2_artists(name) VALUES('A')").lastrowid
        for n in range(40):
            album = conn.execute("INSERT INTO lib2_albums(primary_artist_id, title, expected_track_count) "
                                 "VALUES(?, ?, 1)", (artist, f"Album {n}")).lastrowid
            track = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, disc_number) "
                                 "VALUES(?, 'T', 1, 1)", (album,)).lastrowid
            conn.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(?, ?)", (track, f"/m/{n}.flac"))
        backfill_editions(conn.cursor())
        sync_edition_facts(conn.cursor())
        conn.commit()
        seen = []
        conn.set_trace_callback(seen.append)
        assert sync_edition_facts(conn.cursor(), batch=20) == 0
        conn.set_trace_callback(None)
    assert len(seen) <= 4 * 3


def test_the_shared_artist_pass_reads_every_page(db, monkeypatch):
    from core.library2 import native_enrich
    with db._get_connection() as conn:
        for n in range(23):
            conn.execute("INSERT INTO lib2_artists(name, spotify_id) VALUES(?, ?)", (f"A{n}", f"sp{n}"))
        conn.commit()
        every = [r["id"] for r in native_enrich._artist_identity_rows(conn, page=5)]
        assert len(every) == len(set(every)) == conn.execute("SELECT COUNT(*) FROM lib2_artists").fetchone()[0]


def _steps(db, call):
    """how many rows python was handed one at a time"""
    from database import connection_pool as pool
    real_all, real_one = pool._TimedCursor.fetchall, pool._TimedCursor.fetchone
    seen = []

    def all_(self):
        rows = real_all(self)
        seen.append(len(rows))
        return rows

    def one(self):
        seen.append(1)
        return real_one(self)
    pool._TimedCursor.fetchall, pool._TimedCursor.fetchone = all_, one
    try:
        return call(), sum(seen)
    finally:
        pool._TimedCursor.fetchall, pool._TimedCursor.fetchone = real_all, real_one


@pytest.mark.parametrize("read", ["wishlist", "slim", "count", "tiles", "watchlist", "profiles", "pending"])
def test_big_reads_come_back_in_a_few_steps(db, tmp_path, read):
    import json as j

    from core import dashboard_tiles
    from core.wishlist.service import WishlistService
    with db._get_connection() as conn:
        db._ensure_music_request_schema_now(conn.cursor())
        for n in range(300):
            conn.execute("INSERT INTO wishlist_tracks(spotify_track_id, spotify_data, source_type, profile_id) "
                         "VALUES(?, ?, 'album', 1)", (f"t{n}", j.dumps({"id": f"t{n}", "name": "n", "album": {"id": "a"}})))
            conn.execute("INSERT INTO watchlist_artists(spotify_artist_id, artist_name, profile_id) VALUES(?, ?, 1)",
                         (f"sp{n}", f"A{n}"))
            conn.execute("INSERT INTO profiles(name) VALUES(?)", (f"p{n}",))
        conn.commit()
    service = WishlistService(str(tmp_path / "m.db"))
    service._database = db
    call, want = {
        "wishlist": (lambda: len(db.get_wishlist_tracks(profile_id=1)), 300),
        "slim": (lambda: len(db.get_wishlist_tracks(profile_id=1, slim=True)), 300),
        "count": (lambda: service.count_wishlist_by_category(profile_id=1)["total"], 300),
        "tiles": (lambda: len(dashboard_tiles.read_wishes(db, 1)[0]), 300),
        "watchlist": (lambda: len(db.get_watchlist_artists(profile_id=1)), 300),
        "profiles": (lambda: len(db.get_all_profiles()) - 1, 300),
        "pending": (lambda: len(db.get_pending_request_rows(1)), 300),
    }[read]
    call()                                              # the first call reads the schema too
    got, steps = _steps(db, call)
    assert got == want
    assert steps < 60, steps


def test_rows_json_cannot_hold_are_still_read(db):
    from database.packed_rows import packed_by_id, packed_dicts, packed_rows
    with db._get_connection() as conn:
        conn.execute("CREATE TABLE odd(id INTEGER PRIMARY KEY, b)")
        conn.executemany("INSERT INTO odd(b) VALUES(?)", [(b"\x00\xff",), ("x",), (None,)])
        assert packed_rows(conn, "SELECT b FROM odd ORDER BY id") == [[b"\x00\xff"], ["x"], [None]]
        assert packed_dicts(conn, "SELECT id, b FROM odd WHERE id > ?", (1,)) == [
            {"id": 2, "b": "x"}, {"id": 3, "b": None}]
        assert [r["id"] for r in packed_by_id(conn, "id, b", "odd", [3, 99, 2], page=1)] == [3, 2]
