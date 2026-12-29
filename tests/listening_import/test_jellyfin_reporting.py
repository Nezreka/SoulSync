"""plays out of jellyfin's playback reporting plugin. the plugin here is a real
sqlite table like the one it makes, answering the sql we send it."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import requests

from core import jellyfin_client as jf
from core.listening_import import jellyfin_reporting as R
from core.listening_import.dedup import insert_import_events
from core.listening_stats_worker import ListeningStatsWorker
from database.music_database import MusicDatabase

APP, KID = "a" * 32, "b" * 32
LONG_AGO = 1_600_000_000


class Plugin:
    """jellyfin with the plugin: what it wrote down, and the songs it has"""

    def __init__(self, user_id=APP, base=None):
        self.user_id = user_id
        if base:
            self.db, self.songs, self.asked, self.lookups = base.db, base.songs, base.asked, base.lookups
            return
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE PlaybackActivity (DateCreated DATETIME NOT NULL, UserId TEXT, ItemId TEXT, "
                        "ItemType TEXT, ItemName TEXT, PlaybackMethod TEXT, ClientName TEXT, DeviceName TEXT, "
                        "PlayDuration INT)")
        self.songs, self.asked, self.lookups, self.history = {}, [], [], []

    def wrote(self, title, began, heard=200, *, user=APP, artist="Moderat", album="II", kind="Audio", gone=False):
        """a play that began then: written down 20 seconds in, on the server's clock"""
        item = f"{abs(hash((title, artist))):032x}"[-32:]
        at = self.db.execute("SELECT datetime(?, 'unixepoch', 'localtime')", (began + 20,)).fetchone()[0]
        self.db.execute("INSERT INTO PlaybackActivity VALUES (?,?,?,?,?,?,?,?,?)", (
            at + ".1234567", user, item, kind, f"{artist} - {title} ({album})", "DirectPlay", "Finamp", "Phone", heard))
        if not gone:
            self.songs[item] = {"track_title": title, "artist": artist, "album": album, "duration_ms": 240000}

    def playback_reporting(self, sql):
        assert sql.startswith("SELECT ")
        self.asked.append(sql)
        return [["" if v is None else str(v) for v in row] for row in self.db.execute(sql)]

    def songs_played(self, ids):
        self.lookups.append(list(ids))
        return {i: self.songs[i] for i in ids if i in self.songs}

    # what the poll asks a server besides
    def as_user(self, user):
        return Plugin(user, self)

    def get_play_history(self, limit=500):
        return list(getattr(self, "history", []))

    def get_track_play_counts(self):
        return {}


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


def plays(db, columns="title"):
    with db._get_connection() as conn:
        return [tuple(r) if "," in columns else r[0] for r in conn.execute(
            f"SELECT {columns} FROM listening_history ORDER BY played_at, id")]


def read(db, plugin, user=APP, pile=1, **kw):
    return R.read_user(db, plugin, user, pile, **kw)


def test_every_play_comes_in_once_at_the_time_it_began(db):
    plugin = Plugin()
    plugin.wrote("Bad Kingdom", LONG_AGO)
    plugin.wrote("Bad Kingdom", LONG_AGO + 600, heard=90)
    plugin.wrote("Milk", LONG_AGO + 1200, heard=900)
    assert read(db, plugin) == 3
    began = [datetime.fromtimestamp(LONG_AGO + s, timezone.utc).strftime("%Y-%m-%d %H:%M:%S") for s in (0, 600, 1200)]
    assert plays(db, "title, artist, album, played_at, duration_ms, server_source, scrobble_eligible") == [
        ("Bad Kingdom", "Moderat", "II", began[0], 200000, R.SOURCE, 0),
        ("Bad Kingdom", "Moderat", "II", began[1], 90000, R.SOURCE, 0),
        ("Milk", "Moderat", "II", began[2], 240000, R.SOURCE, 0),   # never longer than the song
    ]
    # the next look starts behind them, and only brings what's new
    plugin.wrote("Gita", LONG_AGO + 5000)
    assert read(db, plugin) == 1
    assert "rowid > 3 " in plugin.asked[-1]
    assert read(db, plugin) == 0


def test_skips_films_and_other_people_stay_out(db):
    plugin = Plugin()
    plugin.wrote("Skipped", LONG_AGO, heard=25)
    plugin.wrote("A Film", LONG_AGO + 100, kind="Movie")
    plugin.wrote("Not Mine", LONG_AGO + 200, user=KID)
    plugin.wrote("No Length", LONG_AGO + 300, heard=0)
    assert read(db, plugin) == 1
    assert plays(db, "title, duration_ms") == [("No Length", 240000)]


def test_a_play_soulsync_knows_isnt_told_twice(db):
    plugin = Plugin()
    when = lambda s: datetime.fromtimestamp(LONG_AGO + s, timezone.utc).isoformat()   # noqa: E731
    song = {"artist": "Moderat", "album": "II", "track_id": "x"}
    insert_import_events(db, [{**song, "title": "Bad Kingdom", "played_at": when(1)}], "jellyfin")
    # this one noted when the song ended
    insert_import_events(db, [{**song, "title": "Milk", "played_at": when(700)}], "lastfm")
    plugin.wrote("Bad Kingdom", LONG_AGO)
    plugin.wrote("Milk", LONG_AGO + 460)
    plugin.wrote("Bad Kingdom", LONG_AGO + 900)
    assert read(db, plugin) == 1
    assert plays(db, "title, server_source") == [
        ("Bad Kingdom", "jellyfin"), ("Milk", "lastfm"), ("Bad Kingdom", R.SOURCE)]


def test_a_play_that_may_still_run_waits(db):
    plugin, now = Plugin(), int(time.time())
    plugin.wrote("Old", LONG_AGO)
    plugin.wrote("On Now", now - 60, heard=40)
    assert read(db, plugin) == 1
    plugin.db.execute("UPDATE PlaybackActivity SET DateCreated = datetime('now', 'localtime', '-2 hours') "
                      "WHERE rowid = 2")
    assert read(db, plugin) == 1
    assert plays(db) == ["Old", "On Now"]


def test_only_plays_since_the_first_look_are_news(db, monkeypatch):
    plugin, now = Plugin(), int(time.time())
    plugin.wrote("Before", now - 90000)
    read(db, plugin)
    plugin.wrote("After", now + 60)
    monkeypatch.setattr(R.time, "time", lambda: now + 9000)
    read(db, plugin)
    assert plays(db, "title, scrobble_eligible") == [("Before", 0), ("After", 1)]


def test_an_emptied_plugin_is_read_from_the_start(db):
    plugin = Plugin()
    for n in range(3):
        plugin.wrote(f"Song {n}", LONG_AGO + n * 1000)
    read(db, plugin)
    plugin.db.execute("DELETE FROM PlaybackActivity")
    assert read(db, plugin) == 0
    plugin.wrote("Song 2", LONG_AGO + 2000)
    plugin.wrote("Fresh", LONG_AGO + 9000)
    assert read(db, plugin) == 1
    assert plays(db)[-1] == "Fresh"


def test_long_histories_come_page_by_page_and_go_on_where_they_were(db, monkeypatch):
    monkeypatch.setattr(R, "_PAGE", 4)
    plugin = Plugin()
    for n in range(10):
        plugin.wrote(f"Song {n % 3}", LONG_AGO + n * 1000)
    looks = iter([False, True])
    assert read(db, plugin, should_stop=lambda: next(looks)) == 4
    assert read(db, plugin) == 6
    # a song is only looked up once per run
    assert [len(ids) for ids in plugin.lookups] == [3, 3]


def test_no_answer_about_the_songs_leaves_the_plays_for_next_time(db):
    plugin = Plugin()
    plugin.wrote("Bad Kingdom", LONG_AGO)
    songs, plugin.songs_played = plugin.songs_played, lambda ids: None
    assert read(db, plugin) == 0
    plugin.songs_played = songs
    assert read(db, plugin) == 1


def test_a_user_id_that_isnt_one_never_gets_into_the_sql(db):
    plugin = Plugin()
    assert R.read_user(db, plugin, "x' OR '1'='1", 1) == 0
    assert plugin.asked == []


@pytest.mark.parametrize("name, song", [
    ("Moderat - Bad Kingdom (II)", ("Moderat", "Bad Kingdom", "II")),
    ("Moderat - Milk (Live) (II (Deluxe))", ("Moderat", "Milk (Live)", "II (Deluxe)")),
    ("Moderat - Milk (Not Known)", ("Moderat", "Milk", "")),
    ("Not Known - Milk (II)", None),
    ("Moderat - Milk - Live (II)", None),    # artist, title: which is which
    ("Milk (II)", None),
    ("Moderat - Milk", None),
    ("Milk)", None),
    ("", None),
])
def test_a_song_thats_gone_goes_by_the_plugins_words(name, song):
    found = R.song_from_name(name)
    assert (found and (found["artist"], found["track_title"], found["album"])) == song


def test_a_song_thats_gone_still_counts(db):
    plugin = Plugin()
    plugin.wrote("Deleted", LONG_AGO, gone=True)
    assert read(db, plugin) == 1
    assert plays(db, "title, artist, album, duration_ms") == [("Deleted", "Moderat", "II", 200000)]


# ── the poll ──

class Config:
    def get(self, key, default=None):
        return default

    def get_active_media_server(self):
        return "jellyfin"


@pytest.fixture()
def poll(db, monkeypatch):
    import core.library.curation_sync as cs
    monkeypatch.setattr(cs, "curation_sweep_due", lambda *a, **k: False)
    monkeypatch.setattr(ListeningStatsWorker, "_build_stats_cache", lambda self, owners=None: None)

    def one(client):
        worker = ListeningStatsWorker(db, Config(), SimpleNamespace(client=lambda server: client))
        worker._poll()
        return worker
    return one


def test_the_poll_files_each_users_plays_with_their_profile(db, poll):
    with db._get_connection() as conn:
        kid = conn.execute("INSERT INTO profiles (name, jellyfin_user_id) VALUES ('Kid', ?)", (KID,)).lastrowid
    plugin = Plugin()
    plugin.wrote("Mine", LONG_AGO)
    plugin.wrote("Theirs", LONG_AGO + 500, user=KID)
    poll(plugin)
    assert plays(db, "title, profile_id, server_account_id") == [("Mine", 1, APP), ("Theirs", kid, KID)]
    # not linked any more: not that profile's plays any more
    with db._get_connection() as conn:
        conn.execute("UPDATE profiles SET jellyfin_user_id = NULL WHERE id = ?", (kid,))
    poll(plugin)
    assert dict(plays(db, "title, profile_id"))["Theirs"] != kid


def test_a_server_without_the_plugin_is_left_alone_for_a_day(db, poll, monkeypatch):
    plugin = Plugin()
    asked = []

    def missing(sql):
        asked.append(sql)
        raise R.NotInstalled("HTTP 404")
    plugin.playback_reporting = missing
    worker = poll(plugin)
    worker._poll()
    assert len(asked) == 1
    assert worker.stats["errors"] == 0


# ── the client ──

class Answer:
    def __init__(self, status=200, body=None):
        self.status_code, self.body = status, body

    def json(self):
        if self.body is None:
            raise ValueError("not json")
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(str(self.status_code))


@pytest.fixture()
def client(monkeypatch):
    c = jf.JellyfinClient()
    c.base_url, c.api_key, c.user_id = "http://jelly", "key", APP
    monkeypatch.setattr(c, "ensure_connection", lambda: True)
    return c


def test_the_plugin_is_asked_with_the_servers_key(client, monkeypatch):
    sent = {}
    monkeypatch.setattr(jf.requests, "post", lambda url, **kw: sent.update(kw, url=url) or Answer(
        body={"colums": ["rowid"], "results": [["1"]], "message": ""}))
    assert client.as_user(KID).playback_reporting("SELECT 1") == [["1"]]
    assert sent["url"] == "http://jelly/user_usage_stats/submit_custom_query"
    assert sent["json"] == {"CustomQueryString": "SELECT 1", "ReplaceUserId": False}
    assert sent["headers"]["X-Emby-Token"] == "key"


@pytest.mark.parametrize("answer", [
    Answer(500), Answer(200), Answer(body=[]), Answer(body={"message": "x"}),
    Answer(body={"results": [], "message": "Error Running Query</br>no such table"}),
])
def test_no_real_answer_is_none(client, monkeypatch, answer):
    monkeypatch.setattr(jf.requests, "post", lambda *a, **kw: answer)
    assert client.playback_reporting("SELECT 1") is None


@pytest.mark.parametrize("status", [401, 403, 404])
def test_no_plugin_says_so(client, monkeypatch, status):
    monkeypatch.setattr(jf.requests, "post", lambda *a, **kw: Answer(status))
    with pytest.raises(R.NotInstalled):
        client.playback_reporting("SELECT 1")


def test_songs_are_looked_up_a_hundred_at_a_time_as_that_user(client, monkeypatch):
    asked = []

    def items(self, path, params=None):
        ids = params["Ids"].split(",")
        asked.append((path, params["UserId"], len(ids)))
        return {"Items": [{"Id": i.upper(), "Name": f"n{i}", "Artists": ["A"], "Album": "B",
                           "RunTimeTicks": 2_000_000_000} for i in ids]}
    monkeypatch.setattr(jf.JellyfinClient, "_make_request", items)
    songs = client.as_user(KID).songs_played([f"a{n}" for n in range(150)])
    assert asked == [("/Items", KID, 100), ("/Items", KID, 50)]
    assert songs["a7"] == {"track_title": "na7", "artist": "A", "album": "B", "duration_ms": 200000, "track_id": "A7"}
    monkeypatch.setattr(jf.JellyfinClient, "_make_request", lambda *a, **k: None)
    assert client.songs_played(["a"]) is None
