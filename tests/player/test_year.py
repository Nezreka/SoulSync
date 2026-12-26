"""your year in listening for the apps: the stats page's story, for a device"""
from datetime import datetime, timedelta

import pytest
from flask import Flask

from database.music_database import MusicDatabase
from tests import lib2_seed


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "year.db"))


def _play(db, title, artist, album, track_id=None, times=1, pid=1):
    conn = db._get_connection()
    for i in range(times):
        when = datetime.now() - timedelta(days=i + 1)
        conn.execute(
            "INSERT INTO listening_history (track_id, title, artist, album, played_at, duration_ms,"
            " lib2_track_id, profile_id) VALUES (?,?,?,?,?,?,?,?)",
            (f"{title}-{artist}-{i}-{pid}", title, artist, album, when.isoformat(sep=" "), 200_000, track_id, pid))
    conn.commit()
    conn.close()


@pytest.fixture()
def client(db, monkeypatch):
    import api.player as api
    from core import profile_visibility as pv

    who = {"pid": 1, "rules": None}
    monkeypatch.setattr(api, "get_database", lambda: db)
    monkeypatch.setattr(api, "_profile", lambda: who["pid"])
    real = pv.current_rules
    monkeypatch.setattr(pv, "current_rules", lambda: who["rules"] or real())
    flask = Flask(__name__)
    flask.register_blueprint(api.create_blueprint())
    return flask.test_client(), who


@pytest.fixture()
def songs(db):
    conn = db._get_connection()
    queen = lib2_seed.track(conn, "Queen", "Greatest Hits", "Bohemian Rhapsody", duration=240_000,
                            album_cols={"image_url": "http://plex.local/queen.jpg"})
    abba = lib2_seed.track(conn, "ABBA", "Greatest Hits", "SOS", duration=200_000,
                           album_cols={"image_url": "http://plex.local/abba.jpg"})
    ids = {t: conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (t,)).fetchone()[0] for t in (queen, abba)}
    conn.commit()
    conn.close()
    _play(db, "SOS", "ABBA", "Greatest Hits", abba, times=5)
    _play(db, "Bohemian Rhapsody", "Queen", "Greatest Hits", queen, times=3)
    _play(db, "Never Bought", "Somebody", "Else", None, times=2)
    return {"queen": queen, "abba": abba, "albums": ids}


def test_the_story_has_covers_a_device_can_load_and_no_paths(client, songs):
    c, _who = client
    resp = c.get("/api/player/year")
    got = resp.get_json()
    assert got["success"] and got["story"]["has_data"] and got["story"]["totals"]["plays"] == 10
    assert got["year"] in (datetime.now().year, datetime.now().year - 1)
    text = resp.get_data(as_text=True)
    assert "plex.local" not in text and ".flac" not in text and "file_path" not in text
    top = {a["name"]: a["image_url"] for a in got["story"]["top_artists"]}
    assert top["ABBA"].startswith("/api/library/v2/artwork/artist/")
    assert top["Somebody"] is None
    # two albums of one name keep their own cover
    albums = {a["artist"]: a.get("id") for a in got["story"]["top_albums"]}
    assert albums["ABBA"] == songs["albums"][songs["abba"]] and albums["Queen"] == songs["albums"][songs["queen"]]
    track = got["story"]["top_tracks"][0]
    assert (track["name"], track["image_url"]) == ("SOS", f"/api/library/v2/artwork/album/{albums['ABBA']}")
    assert [(s["track_id"], s["start_ms"], s["plays"]) for s in got["soundtrack"]] == [
        (songs["abba"], 60_000, 5), (songs["queen"], 72_000, 3)]


def test_nothing_played_is_a_year_without_a_story(client):
    c, who = client
    got = c.get("/api/player/year").get_json()
    assert got["success"] and got["story"]["has_data"] is False and got["soundtrack"] == []
    assert c.get("/api/player/year?ready=1").get_json()["ready"] is False
    assert c.post("/api/player/year/playlist", json={}).status_code == 400
    who["pid"] = None
    assert c.get("/api/player/year").status_code == 401
    assert c.post("/api/player/year/playlist").status_code == 401


def test_an_app_can_ask_whether_there_is_one(client, songs, monkeypatch):
    from datetime import date

    from core.stats import year_extras

    c, who = client
    monkeypatch.setattr(year_extras, "today_local", lambda: date(2026, 12, 26))
    assert c.get("/api/player/year?ready=1").get_json() == {"success": True, "ready": True, "year": 2026, "season": True}
    monkeypatch.setattr(year_extras, "today_local", lambda: date(2027, 3, 1))
    assert c.get("/api/player/year?ready=1").get_json()["season"] is False


def test_what_a_profiles_rules_hide_is_not_in_its_year(client, songs, monkeypatch):
    from core import profile_visibility as pv

    c, who = client
    who["rules"] = type("Rules", (), {"is_music_restricted": True})()
    hidden = {songs["abba"], songs["albums"][songs["abba"]]}
    monkeypatch.setattr(pv, "filter_rows", lambda kind, rows, *, id_key: [
        r for r in rows if r.get(id_key) not in hidden and r.get("name") != "ABBA"])
    got = c.get("/api/player/year").get_json()
    assert [t["name"] for t in got["story"]["top_tracks"]] == ["Bohemian Rhapsody", "Never Bought"]
    assert "ABBA" not in [a["name"] for a in got["story"]["top_artists"]]
    assert [s["track_id"] for s in got["soundtrack"]] == [songs["queen"]]


def test_it_is_saved_as_one_playlist(client, songs):
    c, _who = client
    first = c.post("/api/player/year/playlist", json={"size": 50}).get_json()
    again = c.post("/api/player/year/playlist", json={"size": 50}).get_json()
    assert first["success"] and first["created"] and first["track_count"] == 3
    assert again["id"] == first["id"] and not again["created"]


def test_a_device_may_ask_for_both():
    import api.player as api
    from core.connect.device_access import PLAYBACK, device_access

    flask = Flask(__name__)
    flask.register_blueprint(api.create_blueprint())
    got = [device_access(flask.view_functions[r.endpoint]) for r in flask.url_map.iter_rules() if "/player/year" in r.rule]
    assert got == [PLAYBACK, PLAYBACK]
