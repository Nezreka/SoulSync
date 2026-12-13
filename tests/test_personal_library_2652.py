"""#2652: a profile on the shared library that sees only its own music, the
files staying one pool."""

from __future__ import annotations

import copy
import pickle
from datetime import datetime, timedelta

import pytest

from core.library import personal_library as pl
from core.library2.sql_util import owned_sql, owner_clause
from database.music_database import MusicDatabase
from tests import lib2_seed as seed

NOW = datetime(2026, 12, 13, 12, 0, 0)


@pytest.fixture()
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / "m.db"))
    with d._get_connection() as conn:
        t = {name: seed.track(conn, "Rhett", "Mythical Album", name) for name in
             ("Played", "Starred", "In Liked", "Downloaded", "Someone Else's")}
        conn.execute("INSERT INTO listening_history (title, artist, played_at, lib2_track_id, profile_id) "
                     "VALUES ('Played', 'Rhett', ?, ?, 3)", ((NOW - timedelta(days=2)).isoformat(" "), t["Played"]))
        conn.execute("CREATE TABLE IF NOT EXISTS subsonic_stars (profile_id INTEGER, kind TEXT, item_id INTEGER, "
                     "starred_at TIMESTAMP, PRIMARY KEY (profile_id, kind, item_id))")
        conn.execute("INSERT INTO subsonic_stars (profile_id, kind, item_id) VALUES (3, 'tr', ?)", (t["Starred"],))
        pid = conn.execute("INSERT INTO mirrored_playlists (source, source_playlist_id, name, profile_id) "
                           "VALUES ('soulsync', 'liked', 'Liked Songs', 3)").lastrowid
        conn.execute("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, "
                     "album_name) VALUES (?, 0, 'In Liked', 'Rhett', 'Mythical Album')", (pid,))
        conn.execute("INSERT INTO track_downloads (track_id, track_id_kind, source_service, profile_id) "
                     "VALUES (?, 'lib2', 'soulseek', 3)", (str(t["Downloaded"]),))
        conn.execute("INSERT INTO track_downloads (track_id, track_id_kind, source_service, profile_id) "
                     "VALUES (?, 'lib2', 'soulseek', 4)", (str(t["Someone Else's"]),))
        conn.commit()
    d.tracks = t
    return d


def test_the_set_is_what_the_profile_got_liked_listed_and_played(db):
    found = pl.gather(db, 3, now=NOW)
    t = db.tracks
    assert found == {t["Played"]: {"played"}, t["Starred"]: {"liked"}, t["In Liked"]: {"playlist"},
                     t["Downloaded"]: {"acquired"}}


def test_reads_keep_to_the_set_through_the_ownership_predicate(db):
    pl.save(db, {"profiles": {"3": "personal"}})
    pl.rebuild(db, 3, now=NOW)
    t = db.tracks
    with db._get_connection() as conn:
        seen = {r[0] for r in conn.execute(
            f"SELECT id FROM lib2_tracks t WHERE {owned_sql('track', 't', scope=pl.PersonalScope(3))}")}
        everyone = {r[0] for r in conn.execute(
            f"SELECT id FROM lib2_tracks t WHERE {owned_sql('track', 't', scope='shared')}")}
    assert seen == set(t.values()) - {t["Someone Else's"]}
    assert everyone == set(t.values())


def test_a_track_that_stops_qualifying_leaves_after_the_grace_days(db):
    pl.save(db, {"profiles": {"3": "personal"}, "grace_days": 14})
    pl.rebuild(db, 3, now=NOW)
    with db._get_connection() as conn:
        conn.execute("DELETE FROM listening_history")
        conn.commit()
    pl.rebuild(db, 3, now=NOW + timedelta(days=5))
    assert db.tracks["Played"] in pl.track_ids(db, 3)
    pl.rebuild(db, 3, now=NOW + timedelta(days=20))
    assert db.tracks["Played"] not in pl.track_ids(db, 3)


def test_the_personal_scope_is_the_shared_library_to_everything_else():
    s = pl.PersonalScope(3)
    assert s == "shared" and str(s) == "personal:3" and s.profile_id == 3
    assert pickle.loads(pickle.dumps(s)).profile_id == 3
    assert copy.deepcopy(s).profile_id == 3
    assert "personal_library_tracks WHERE profile_id = 3" in owner_clause(s)
    assert owner_clause("shared") == " AND +owned_f.owner_profile_id IS NULL"


def test_a_profile_set_personal_reads_through_the_personal_scope(monkeypatch):
    import core.library_scope as ls
    monkeypatch.setattr(pl, "is_personal", lambda pid: int(pid) == 3)
    monkeypatch.setattr(pl, "rebuild_soon", lambda pid, force=False: False)
    ls.invalidate_library_scope_cache()
    scope = ls.library_scope_for_profile(3)
    assert isinstance(scope, pl.PersonalScope) and scope == "shared"
    assert not isinstance(ls.library_scope_for_profile(4), pl.PersonalScope)
    assert ls.library_scope_for_profile(1) == "shared"
    ls.invalidate_library_scope_cache()


def test_the_admin_is_never_personal(db):
    conf = pl.save(db, {"profiles": {"1": "personal", "3": "personal"}})
    assert conf["profiles"] == {"3": "personal"}
