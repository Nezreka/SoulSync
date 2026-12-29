"""a blank genre list or label is filled from MetaSync's answers, on the page only (#3120)"""

import pytest

from core import metasync_depot as depot
from core.library2.from_network import fill
from database.music_database import MusicDatabase
from tests.test_metasync_depot import _field, _record, _value

ALBUM, ARTIST = "soul_album_x", "soul_artist_x"


class Config(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


@pytest.fixture
def db(tmp_path, monkeypatch):
    found = MusicDatabase(str(tmp_path / "m.db"))
    with found._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, sort_name, soul_id) VALUES (1, 'A', 'a', 'A', ?)", (ARTIST,))
        conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title, soul_id) VALUES (2, 1, 'B', ?)", (ALBUM,))
        conn.commit()
    asked = []
    monkeypatch.setattr(depot, "ask_network_soon", lambda d, get, subjects: asked.append(subjects))
    found.asked = asked
    return found


def _known(db, now=None):
    now = now or depot._utcnow()
    depot.store_record(db, _record(ALBUM, "album", {
        "genres": _field([_value("Shoegaze", support="3+"), _value("Rumour", support="none"),
                          _value("Dream Pop", tier="strong-verified", support="none", verified_at=now.timestamp())]),
        "label": _field([_value("4AD", support="1-2")])}), now=now)


def test_only_what_is_blank_is_filled(db):
    _known(db)
    blank = {"genres": [], "label": None}
    fill(db, Config(), "album", 2, blank)
    assert set(blank["from_network"]["genres"]) == {"Shoegaze", "Dream Pop"}
    assert blank["from_network"]["label"] == "4AD"
    assert blank["genres"] == [] and db.asked == []

    half = {"genres": ["Rock"], "label": ""}
    fill(db, Config(), "album", 2, half)
    assert half["from_network"] == {"label": "4AD"}
    full = {"genres": ["Rock"], "label": "Sub Pop"}
    fill(db, Config(), "album", 2, full)
    assert "from_network" not in full
    with db._get_connection() as conn:
        assert tuple(conn.execute("SELECT genres, label FROM lib2_albums WHERE id = 2").fetchone()) in (
            (None, None), ("[]", None), ("", None))


def test_nothing_known_yet_is_asked_for_behind_the_page(db):
    node = Config({"metasync.enabled": True, "metasync.url": "http://node", "metasync.local_key": "k"})
    data = {"genres": []}
    depot.store_record(db, _record("soul_other", "artist", {}), now=depot._utcnow())
    fill(db, node, "artist", 1, data)
    assert "from_network" not in data and db.asked == [{"artist": [ARTIST]}]


def test_genres_emptied_by_hand_stay_empty(db):
    _known(db)
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET genres_locked = 1 WHERE id = 2")
        conn.commit()
    data = {"genres": [], "label": "Mine"}
    fill(db, Config(), "album", 2, data)
    assert "from_network" not in data


def test_switched_off_or_never_set_up_changes_nothing(db):
    data = {"genres": []}
    fill(db, Config(), "artist", 1, data)               # no node, an empty depot
    _known(db)
    off = {"genres": [], "label": None}
    fill(db, Config({"metasync.depot_enabled": False}), "album", 2, off)
    assert "from_network" not in data and "from_network" not in off and db.asked == []
