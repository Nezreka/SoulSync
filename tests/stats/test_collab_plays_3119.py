"""a play by several people counts for each of them, and is one song (#3119)."""

from datetime import datetime, timedelta

import pytest

from core.listening_import.listenbrainz import ListenBrainzListeningImportWorker
from core.listening_stats_worker import ListeningStatsWorker
from core.matching.artist_credit import name_key
from core.stats import people
from database.music_database import MusicDatabase

MSR = "塞壬唱片-MSR"
LONG = MSR + ", VANTA萬塔, 祝文越, 白羽"
BATTLE = "Battleplan Obliteration"


@pytest.fixture
def db(tmp_path):
    people.forget()
    yield MusicDatabase(str(tmp_path / "m.db"))
    people.forget()


def _own(db, artist, title=None, *, spotify=None):
    """an artist in the library, with a song on disk when there's a title"""
    with db._get_connection() as conn:
        a = conn.execute("INSERT INTO lib2_artists (name, name_key, spotify_id) VALUES (?, ?, ?)",
                         (artist, name_key(artist), spotify)).lastrowid
        if not title:
            return None
        al = conn.execute("INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, ?)", (a, title)).lastrowid
        t = conn.execute("INSERT INTO lib2_tracks (album_id, title) VALUES (?, ?)", (al, title)).lastrowid
        conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, ?, 1)", (t, f"/m/{t}.flac"))
    people.forget()
    return t


def _play(db, n, title, artist, *, lib2=None, album="", days_ago=1, source="listenbrainz"):
    at = datetime.now() - timedelta(days=days_ago)
    with db._get_connection() as conn:
        first = conn.execute("SELECT COUNT(*) FROM listening_history").fetchone()[0]
        conn.executemany(
            "INSERT INTO listening_history (track_id, title, artist, album, played_at, server_source, lib2_track_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(f"t{first + i}", title, artist, album, (at + timedelta(seconds=i)).isoformat(sep=" ", timespec="seconds"),
              source, lib2) for i in range(n)])
    people.forget()


def _artists(db, limit=20):
    return [(a["name"], a["play_count"]) for a in db.get_top_artists("all", limit)]


def _songs(db):
    return [(t["name"], t["artist"], t["play_count"]) for t in db.get_top_tracks("all", 20)]


def test_everybody_on_a_song_gets_the_play(db):
    song = _own(db, MSR, BATTLE)
    _play(db, 35, BATTLE, LONG)
    _play(db, 1, BATTLE, MSR, lib2=song, source="jellyfin")
    _play(db, 56, "A Necessary Message", MSR + ", Chapters, Ben Hicks, Sofia Silvestri")
    _play(db, 3, "Дом", MSR + ", Robert Wolf")

    assert _artists(db, 4) == [(MSR, 95), ("Ben Hicks", 56), ("Chapters", 56), ("Sofia Silvestri", 56)]
    assert _songs(db) == [("A Necessary Message", MSR + ", Chapters, Ben Hicks, Sofia Silvestri", 56),
                          (BATTLE, LONG, 36), ("Дом", MSR + ", Robert Wolf", 3)]
    assert db.get_listening_stats("all")["unique_artists"] == 8
    assert db.get_listening_stats("all")["total_plays"] == 95


@pytest.mark.parametrize("line, own, alone, names", [
    # nobody known: one name, as before
    ("Earth, Wind & Fire", (), (), ["Earth, Wind & Fire"]),
    ("Simon & Garfunkel", (), (), ["Simon & Garfunkel"]),
    ("Tyler, The Creator", (), (), ["Tyler, The Creator"]),
    # the library knows the whole name, a row called Tyler proves nothing
    ("Tyler, The Creator", ("Tyler, The Creator",), ("Tyler",), ["Tyler, The Creator"]),
    ("Clipse, Tyler, The Creator", ("Tyler, The Creator",), ("Clipse",), ["Clipse", "Tyler, The Creator"]),
    ("Nick Cave & The Bad Seeds", (), ("Nick Cave",), ["Nick Cave & The Bad Seeds"]),
    # a name you play on its own starts a list
    ("bbno$, Lewis Grant", (), ("bbno$",), ["Lewis Grant", "bbno$"]),
    ("DJ Snake & Lil Jon", (), ("DJ Snake", "Lil Jon"), ["DJ Snake", "Lil Jon"]),
    # these always mean a list
    ("BABYMETAL; Electric Callboy", (), (), ["BABYMETAL", "Electric Callboy"]),
    ("Drake feat. Wizkid", (), (), ["Drake", "Wizkid"]),
    ("Tyler, The Creator feat. Kali Uchis", (), (), ["Kali Uchis", "Tyler, The Creator"]),
])
def test_who_a_line_names(db, line, own, alone, names):
    for name in own:
        _own(db, name, spotify="sp-" + name)
    for name in alone:
        _play(db, 1, "Alone", name)
    _play(db, 5, "Song", line)
    assert sorted(n for n, plays in _artists(db) if plays >= 5) == names


def test_an_id_a_match_gave_a_credit_line_does_not_make_it_an_act(db):
    _own(db, "Rosalía, Travis Scott", spotify="sp-1")
    _own(db, "Travis Scott")
    _play(db, 1, "Malamente", "Rosalía")
    _play(db, 4, "TKN", "Rosalía, Travis Scott")
    assert _artists(db) == [("Rosalía", 5), ("Travis Scott", 4)]


def test_a_song_under_two_titles_is_one_when_the_library_says_so(db):
    song = _own(db, "KuroUsa", "千本桜")
    _play(db, 2, "千本桜 (feat. 初音ミク)", "KuroUsa", lib2=song)
    _play(db, 3, "千本桜", "KuroUsa", lib2=song)
    _play(db, 4, "千本桜", "Somebody Else")
    assert _songs(db) == [("千本桜", "KuroUsa", 5), ("千本桜", "Somebody Else", 4)]


def test_an_album_with_a_guest_on_a_song_is_one_album(db):
    _own(db, "STARSET", "Vessels")
    _play(db, 3, "Unbecoming", "STARSET", album="Vessels")
    _play(db, 2, "Monster", "STARSET, HYDE", album="Vessels")
    _play(db, 1, "Song", "Drake, Future", album="What a Time")
    assert [(a["name"], a["artist"], a["play_count"]) for a in db.get_top_albums("all", 5)] == [
        ("Vessels", "STARSET", 5), ("What a Time", "Drake, Future", 1)]


def test_the_year_counts_the_same_way(db):
    song = _own(db, MSR, BATTLE)
    _play(db, 35, BATTLE, LONG, days_ago=3)
    _play(db, 1, BATTLE, MSR, lib2=song, days_ago=2)
    _play(db, 9, "Old", "Robert Wolf", days_ago=800)
    _play(db, 2, "Дом", MSR + ", Robert Wolf", days_ago=2)
    year = db.get_year_in_listening()
    top = year["top_artists"]
    assert (top[0]["name"], top[0]["plays"], top[0]["top_track"]) == (MSR, 38, BATTLE)
    assert year["totals"]["artists"] == 5
    assert [t["plays"] for t in year["top_tracks"]] == [36, 2]
    assert year["peak_day"]["plays"] == 35
    met = {d["name"] for d in year["discoveries"]}
    assert MSR in met and "Robert Wolf" not in met      # first heard years ago
    assert [(t["plays"], t["lib2_track_id"]) for t in db.get_year_top_tracks()] == [(36, song), (2, None)]


def _events(db, *plays):
    events = [{"title": t, "artist": a} for t, a in plays]
    ListenBrainzListeningImportWorker(db, _Cfg())._resolve_db_track_ids(events)
    return [e["lib2_track_id"] for e in events]


class _Cfg:
    def get(self, _key, default=None):
        return default


def test_a_collab_from_listenbrainz_finds_its_song(db):
    song = _own(db, MSR, BATTLE)
    pair = _own(db, "Above & Beyond", "Sun")
    assert _events(db, (BATTLE, LONG), (BATTLE, MSR), (BATTLE, "Somebody, " + MSR), ("Other", LONG),
                   ("Sun", "Above & Beyond, Mat Zo")) == [song, song, None, None, pair]


def test_plays_from_before_the_song_was_there_get_linked_once_a_day(db):
    _play(db, 2, BATTLE, LONG)
    song = _own(db, MSR, BATTLE)
    worker = ListeningStatsWorker(db, _Cfg())

    def linked():
        with db._get_connection() as conn:
            return [r[0] for r in conn.execute("SELECT lib2_track_id FROM listening_history ORDER BY id")]

    worker._link_old_plays()
    assert linked() == [song, song]
    _play(db, 1, BATTLE, LONG)
    worker._link_old_plays()
    assert linked() == [song, song, None]       # tomorrow
    db.set_metadata(worker._RELINKED_KEY, "0")
    worker._link_old_plays()
    assert linked() == [song] * 3
