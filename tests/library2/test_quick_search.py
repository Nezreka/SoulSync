"""The search box's music answer (core/library2/quick_search.py).

the player searched through the library's page readers: 11s for artists, 5s
for albums, 2s for songs on the live library, before any load. the quick read
answers the same question (what you own that matches) from the names alone.
"""

import pytest

from core.library2.quick_search import quick_search, recent_albums
from core.library2.schema import ensure_library_v2_schema
from core.library2.song_search import rebuild
from tests import lib2_seed


class _Db:
    """rebuild() opens and closes its own connection to the fixture's file"""

    def __init__(self, conn):
        self.path = conn.execute("PRAGMA database_list").fetchone()["file"]

    def _get_connection(self):
        return lib2_seed.row_conn(self.path)


@pytest.fixture()
def conn(tmp_path):
    c = lib2_seed.row_conn(str(tmp_path / "quick.db"))
    ensure_library_v2_schema(c)
    for artist, album, title, owned in (
        ("Radiohead", "OK Computer", "Paranoid Android", True),
        ("Radiohead", "Kid A", "Idioteque", True),
        ("Radiohead Tribute Band", "Covers", "Creep", True),
        ("The Radiohead Collective", "Live", "Airbag", True),
        ("Björk", "Post", "Army of Me", True),
        ("Nobody Owns Me", "Wishlist Only", "Radiohead Mentioned", False),
    ):
        lib2_seed.track(c, artist, album, title, owned=owned)
    c.commit()
    yield c
    c.close()


def test_an_exact_name_leads_then_prefix_then_the_rest(conn):
    names = [a["name"] for a in quick_search(conn, "radiohead")["artists"]]
    assert names == ["Radiohead", "Radiohead Tribute Band", "The Radiohead Collective"]


def test_an_artists_albums_come_up_by_its_name(conn):
    titles = {a["title"] for a in quick_search(conn, "radiohead")["albums"]}
    assert {"OK Computer", "Kid A"} <= titles


def test_only_what_you_own(conn):
    out = quick_search(conn, "nobody")
    assert out["artists"] == [] and out["albums"] == []
    songs = [s["title"] for s in quick_search(conn, "radiohead")["songs"]]
    assert "Radiohead Mentioned" not in songs


def test_counts_are_what_you_own(conn):
    top = quick_search(conn, "radiohead")["artists"][0]
    assert (top["album_count"], top["track_count"]) == (2, 2)
    album = next(a for a in quick_search(conn, "kid a")["albums"] if a["title"] == "Kid A")
    assert album["tracks_present"] == 1 and album["artist_name"] == "Radiohead"


def test_accents_fold_both_ways(conn):
    assert [a["name"] for a in quick_search(conn, "bjork")["artists"]] == ["Björk"]
    assert [s["title"] for s in quick_search(conn, "army")["songs"]] == ["Army of Me"]


def _folds_in_sql(conn, monkeypatch):
    """how often sqlite calls back into python while a search runs: each call
    waits for python's lock, up to 5 ms when another thread is busy"""
    from core.library2 import quick_search as module
    calls = []

    def counting(c):
        c.create_function("norm_text", 1, lambda x: calls.append(x) or (x or "").lower(), deterministic=True)
    monkeypatch.setattr(module, "register_fold", counting)
    return calls


@pytest.mark.parametrize("query", ["bjork", "army", "bj", "ö", "100%", "bjork army"])
def test_a_search_never_calls_python_per_name(conn, monkeypatch, query):
    """dec 24 2026: "labyrinth" took 41 s during a library update. 7,500 names
    with an accent and 27,000 waiting songs were each folded in a call of
    their own"""
    for n in range(40):
        lib2_seed.track(conn, f"Björk {n}", f"Ágætis {n}", f"Ármý {n}")
    conn.commit()
    assert rebuild(_Db(conn))
    lib2_seed.track(conn, "Sigur Rós", "Takk", "Björk Army 100% ö")      # waits for the index
    conn.commit()
    calls = _folds_in_sql(conn, monkeypatch)
    out = quick_search(conn, query)
    assert out["songs"] and calls == []


def test_one_or_two_letters_answer_the_same_before_and_after_the_index(conn):
    before = {q: [s["id"] for s in quick_search(conn, q)["songs"]] for q in ("ar", "cr", "%", "_")}
    assert rebuild(_Db(conn))
    after = {q: [s["id"] for s in quick_search(conn, q)["songs"]] for q in before}
    assert before == after and before["cr"] and not before["%"]


def test_names_with_an_accent_rank_like_the_others(conn):
    for artist, album in (("Beyoncé", "Lemonade"), ("Beyoncé Tribute", "Beyoncé"), ("The Beyoncé Band", "Café Beyoncé")):
        lib2_seed.track(conn, artist, album, f"Song by {artist}")
    lib2_seed.track(conn, "Zed", "Zed", "Beyoncé")
    lib2_seed.track(conn, "Zed", "Zed", "Beyoncé Forever")
    conn.commit()
    out = quick_search(conn, "beyonce")
    assert [a["name"] for a in out["artists"]] == ["Beyoncé", "Beyoncé Tribute", "The Beyoncé Band"]
    assert [a["title"] for a in out["albums"]] == ["Beyoncé", "Café Beyoncé", "Lemonade"]
    assert [s["title"] for s in out["songs"]][:2] == ["Beyoncé", "Beyoncé Forever"]
    # named inside a longer query
    assert rebuild(_Db(conn))
    assert quick_search(conn, "zed beyonce")["songs"][0]["title"] == "Beyoncé"


def test_an_artist_and_a_title_together_find_both(conn):
    """the artist holds one word of it and the title the others"""
    assert [a["title"] for a in quick_search(conn, "radiohead ok computer")["albums"]] == ["OK Computer"]
    assert [a["title"] for a in quick_search(conn, "kid a radiohead")["albums"]] == ["Kid A"]
    # every word has to be there: a name that holds only one of them is no answer
    assert quick_search(conn, "radiohead nevermind")["albums"] == []


def test_the_song_named_in_the_query_leads_the_artists_other_songs(conn):
    for title, plays in (("Creep", 0), ("Radiohead Creep Cover", 50), ("Creep Live", 9)):
        tid = lib2_seed.track(conn, "Radiohead", "Pablo Honey", title)
        conn.execute("UPDATE lib2_tracks SET play_count = ? WHERE id = ?", (plays, tid))
    conn.commit()
    assert rebuild(_Db(conn))
    songs = [s["title"] for s in quick_search(conn, "creep radiohead")["songs"]]
    assert songs[0] == "Creep"
    assert set(songs) == {"Creep", "Radiohead Creep Cover", "Creep Live"}


def test_an_artists_songs_come_most_played_first(conn):
    conn.execute("UPDATE lib2_tracks SET play_count = 7 WHERE title = 'Idioteque'")
    conn.commit()
    assert rebuild(_Db(conn))
    songs = [s["title"] for s in quick_search(conn, "radiohead")["songs"]]
    assert songs[0] == "Idioteque" and "Paranoid Android" in songs


def test_an_empty_query_reads_nothing(conn):
    assert quick_search(conn, "   ") == {"artists": [], "albums": [], "songs": []}


def test_recent_albums_are_owned_ones_newest_first(conn):
    conn.execute("UPDATE lib2_albums SET added_at = '2026-01-01'")
    conn.execute("UPDATE lib2_albums SET added_at = '2026-11-30' WHERE title = 'Kid A'")
    conn.execute("UPDATE lib2_albums SET added_at = '2026-12-01' WHERE title = 'Wishlist Only'")
    titles = [a["title"] for a in recent_albums(conn, 10)]
    assert titles[0] == "Kid A"
    assert "Wishlist Only" not in titles
    assert len(recent_albums(conn, 2)) == 2
    kid_a = recent_albums(conn, 1)[0]
    assert kid_a["artist_name"] == "Radiohead" and kid_a["tracks_present"] == 1
