"""An announced release somebody asked for: filed from the calendar, put on
the wishlist on its day, waiting on when it's put off (#3114)."""

from __future__ import annotations

from datetime import date

import pytest

from core.library2 import announced
from core.library2.release_calendar import coming_for, read_window
from core.library2.release_sweep import ensure_table

TODAY = date(2026, 12, 1)
DRAKE = "9fff2f8a-21e6-47de-a2b8-7f449929d43f"
SOON = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def conn(imported_conn):
    c = imported_conn
    ensure_table(c)
    c.execute("UPDATE lib2_artists SET musicbrainz_id = ? WHERE id = 1", (DRAKE,))
    c.execute("INSERT INTO music_release_calendar VALUES (?, ?, 'Iceman', 'album', NULL, '2026-12-15', 'x')", (SOON, DRAKE))
    c.commit()
    return c


class Db:
    """the test's one connection, which nobody closes on it"""
    def __init__(self, conn):
        self.conn = conn

    def _get_connection(self):
        conn = self.conn

        class Kept:
            def __getattr__(self, name):
                return getattr(conn, name)

            def close(self):
                pass
        return Kept()


def _want(conn, album_id, profile=None):
    if profile is None:
        conn.execute("UPDATE lib2_albums SET monitored = 1 WHERE id = ?", (album_id,))
    else:
        conn.execute("INSERT INTO lib2_monitor_rules (entity_type, entity_id, profile_id, monitored, provenance) "
                     "VALUES ('album', ?, ?, 1, 'user_explicit')", (album_id, profile))
    conn.commit()


def test_a_release_only_musicbrainz_has_is_filed_once(conn):
    first = announced.file_release(conn, SOON.upper())
    assert announced.file_release(conn, SOON) == first
    row = conn.execute("SELECT title, album_type, release_date, year, origin, monitored, musicbrainz_release_group_id "
                       "FROM lib2_albums WHERE id = ?", (first,)).fetchone()
    assert tuple(row) == ("Iceman", "album", "2026-12-15", 2026, "discography", 0, SOON)
    assert conn.execute("SELECT role FROM lib2_album_artists WHERE album_id = ? AND artist_id = 1",
                        (first,)).fetchone()[0] == "primary"
    # the calendar shows it once, from the catalogue now
    shown = [r for r in read_window(conn, start="2026-12-10", days=10, today=TODAY)["releases"] if r["title"] == "Iceman"]
    assert [(r["id"], r["state"]) for r in shown] == [(first, "upcoming")]


def test_an_old_album_of_the_same_name_is_not_the_new_one(conn):
    conn.execute("UPDATE lib2_albums SET release_date = '2016-04-29', year = 2016 WHERE title = 'Views'")
    old = conn.execute("SELECT id FROM lib2_albums WHERE title = 'Views'").fetchone()[0]
    conn.execute("UPDATE music_release_calendar SET title = 'Views'")
    assert announced.file_release(conn, SOON) != old


def test_what_the_calendar_no_longer_has_is_not_filed(conn):
    assert announced.file_release(conn, "22222222-2222-4222-8222-222222222222") is None
    conn.execute("UPDATE lib2_artists SET musicbrainz_id = NULL WHERE id = 1")
    assert announced.file_release(conn, SOON) is None


def test_the_artist_page_has_what_is_coming(conn):
    conn.execute("INSERT INTO lib2_albums (primary_artist_id, title, album_type, release_date, origin, monitored) "
                 "VALUES (1, 'First', 'single', '2026-12-04', 'discography', 1), "
                 "       (1, 'Out Today', 'album', '2026-12-01', 'discography', 0), "
                 "       (2, 'Not Theirs', 'album', '2026-12-09', 'discography', 0)")
    got = coming_for(conn, 1, today=TODAY)
    assert [(r["title"], r["date"], r["state"]) for r in got] == [
        ("First", "2026-12-04", "wanted"), ("Iceman", "2026-12-15", "upcoming")]
    assert got[1]["id"] == f"mb-{SOON}"
    assert got[1]["image_url"].startswith("https://coverartarchive.org/")


def test_it_is_asked_for_on_its_day_for_everyone_who_wanted_it(conn):
    album = announced.file_release(conn, SOON)
    _want(conn, album)
    _want(conn, album, profile=3)
    assert announced.due(conn, date(2026, 12, 14)) == []
    asked = []

    def approve(db, config, album_id, *, profile_id, requested):
        assert requested
        asked.append((album_id, profile_id))
        conn.execute("INSERT INTO lib2_tracks (album_id, title, track_number) VALUES (?, 'One', ?)", (album_id, len(asked)))
        return 1

    got = announced.release_day(Db(conn), None, today=date(2026, 12, 15), approve=approve)
    assert asked == [(album, 1), (album, 3)] and got == {"out": 1, "wished": 2, "put_off": 0}
    # it has its songs: it's an album like any other now
    assert announced.due(conn, date(2026, 12, 16)) == []


def test_nobody_wanting_it_means_nobody_asks(conn):
    announced.file_release(conn, SOON)
    assert announced.due(conn, date(2026, 12, 15)) == []


def test_providers_without_its_songs_are_asked_once_not_per_profile(conn):
    album = announced.file_release(conn, SOON)
    _want(conn, album)
    _want(conn, album, profile=3)
    asked = []
    announced.release_day(Db(conn), None, today=date(2026, 12, 15),
                          approve=lambda *a, **k: asked.append(k["profile_id"]) or 0)
    assert asked == [1]
    conn.execute("UPDATE lib2_albums SET tracklist_retry_at = '2099-01-01 00:00:00' WHERE id = ?", (album,))
    assert announced.due(conn, date(2026, 12, 15)) == []


def test_a_release_that_is_put_off_waits_for_its_new_day(conn):
    album = announced.file_release(conn, SOON)
    _want(conn, album)

    class Client:
        def get_release_group(self, mbid):
            assert mbid == SOON
            return {"first-release-date": "2027-02-05"}

    got = announced.release_day(Db(conn), None, client=Client, today=date(2026, 12, 15),
                                approve=lambda *a, **k: pytest.fail("not out"))
    assert got == {"out": 0, "wished": 0, "put_off": 1}
    assert tuple(conn.execute("SELECT release_date, year FROM lib2_albums WHERE id = ?", (album,)).fetchone()) \
        == ("2027-02-05", 2027)


def test_musicbrainz_being_down_does_not_hold_it_up(conn):
    album = announced.file_release(conn, SOON)
    _want(conn, album)

    def down():
        raise ConnectionError("no")

    asked = []
    announced.release_day(Db(conn), None, client=down, today=date(2026, 12, 15),
                          approve=lambda *a, **k: asked.append(a[2]) or 0)
    assert asked == [album]


def test_it_looks_once_an_hour(monkeypatch):
    ran = []

    class Thread:
        def __init__(self, target, **_):
            self.target = target

        def start(self):
            ran.append(self.target)

    monkeypatch.setattr(announced.threading, "Thread", Thread)
    monkeypatch.setattr(announced, "_state", {"last": None, "running": False})
    monkeypatch.setattr(announced, "release_day", lambda *a, **k: {})
    assert announced.start_if_due(lambda: None, None) is True
    assert announced.start_if_due(lambda: None, None) is False   # running
    ran[0]()
    assert announced.start_if_due(lambda: None, None) is False   # looked just now
    announced._state["last"] -= announced.EVERY_SECONDS + 1
    assert announced.start_if_due(lambda: None, None) is True
