"""Music news on a large library: pruning searches before it writes, and the
owned artists are not walked again for every batch of new stories."""

from __future__ import annotations

import time

import pytest

from core.discovery import news as N
from database.music_database import MusicDatabase

NOW = 1_796_083_200.0


@pytest.fixture
def db(tmp_path):
    N._library_kept.clear()
    database = MusicDatabase(str(tmp_path / "news.db"))
    with N._conn(database) as conn:
        conn.execute("DELETE FROM news_articles")
    yield database
    N._library_kept.clear()


def _story(conn, key, published):
    return conn.execute("INSERT INTO news_articles (feed_id, guid_key, title, link, published, fetched_at) "
                        "VALUES (1, ?, ?, 'https://site.test/a', ?, ?)", (key, key, published, NOW)).lastrowid


def _match(conn, article_id):
    conn.execute("INSERT INTO news_matches (profile_id, article_id, artist_key, artist_name, reason) "
                 "VALUES (1, ?, 'a', 'A', 'library')", (article_id,))


def test_prune_drops_the_old_the_surplus_and_their_matches(db, monkeypatch):
    monkeypatch.setattr(N, "MAX_ARTICLES", 2)
    with N._conn(db) as conn:
        old = _story(conn, "old", NOW - (N.KEEP_DAYS + 1) * 86400)
        kept = [_story(conn, f"s{i}", NOW - i * 3600) for i in range(3)]
        for article in (old, *kept, 999_999):
            _match(conn, article)
    with N._conn(db) as conn:
        N.prune(conn, NOW)
    with N._conn(db) as conn:
        assert {r[0] for r in conn.execute("SELECT id FROM news_articles")} == set(kept[:2])
        assert {r[0] for r in conn.execute("SELECT article_id FROM news_matches")} == set(kept[:2])


def test_prune_with_nothing_to_drop_never_opens_a_write(db):
    with N._conn(db) as conn:
        _match(conn, _story(conn, "fresh", NOW))
    with N._conn(db) as conn:
        N.prune(conn, NOW)
        assert not conn.in_transaction


def test_prune_runs_after_the_stories_are_committed(db, monkeypatch):
    with N._conn(db) as conn:
        conn.execute("UPDATE news_feeds SET enabled = 0")
        conn.execute("INSERT INTO news_feeds (url, name, enabled, added_at) VALUES ('https://w.test/f', 'W', 1, 0)")
    seen = []
    monkeypatch.setattr(N, "fetch_feed", lambda feed, **kw: {"state": "ok", "stories": []})
    monkeypatch.setattr(N, "prune", lambda conn, now: seen.append(conn.in_transaction))
    assert N.refresh_feeds(db, force=True)["asked"] == 1
    assert seen == [False]


def _walks(monkeypatch, seconds):
    calls = []

    def walk(conn):
        calls.append(1)
        time.sleep(seconds)
        return [{"artist_id": 1, "name": "Tool", "names": ["Tool"]}]

    monkeypatch.setattr(N, "_library_artists", walk)
    return calls


def test_a_slow_walk_is_kept_and_expires(db, monkeypatch):
    monkeypatch.setattr(N, "_LIBRARY_SLOW_S", 0.02)
    calls = _walks(monkeypatch, 0.05)
    for _ in range(3):
        assert [a["name"] for a in N.profile_artists(db, 1)] == ["Tool"]
    assert calls == [1]
    [(key, (at, took, rows))] = N._library_kept.items()
    N._library_kept[key] = (at - 60 * took - 1, took, rows)
    N.profile_artists(db, 1)
    assert calls == [1, 1]


def test_a_quick_walk_is_never_kept(db, monkeypatch):
    calls = _walks(monkeypatch, 0)
    N.profile_artists(db, 1)
    N.profile_artists(db, 1)
    assert calls == [1, 1]
