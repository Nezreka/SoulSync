"""which artist answers to a name, kept between two looks at the quarantine."""

import re
import sqlite3

import pytest

from core.imports import name_tables as N
from core.text.normalize import normalize_key


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, title TEXT, track_artist TEXT)")
    conn.executemany("INSERT INTO lib2_artists VALUES (?,?)", [(1, "The Beatles"), (2, "Beatles"), (3, "A & B")])
    conn.executemany("INSERT INTO lib2_tracks VALUES (?,?,?)", [(1, "x", "A feat. C"), (2, "y", None)])
    return conn


def _old_keys(credit):
    """how it was worked out before, three times for a plain name"""
    parts = re.split(r'\s*(?:[,;&]|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\bvs\.?\b)\s*', credit or '', flags=re.I)
    names = [credit or '', *parts, *(name for part in parts for name in re.split(r'\s+x\s+', part, flags=re.I))]
    return {key for name in names if (key := normalize_key(re.sub(r'^the\s+', '', name.strip(), flags=re.I)))}


@pytest.mark.parametrize("credit", [
    "", None, "Aphex Twin", "The Beatles", "the  the", "A feat. B & C", "Chloe x Halle", "A, B; C vs. D ft E",
    "Simon & Garfunkel", "AC/DC", "Beyoncé featuring JAY-Z", "Malcolm X", "x", "&", "Featherstone"])
def test_a_credit_names_who_it_did(credit):
    assert N.credit_keys(credit) == _old_keys(credit)


def test_everybody_answers_to_their_name(db):
    tables = N.name_tables({}, "db", db, 60)
    assert tables.artists["beatles"] == {1, 2} and tables.artists["a"] == {3} and tables.artists["ab"] == {3}
    assert tables.credits == {"afeatc": {1}, "a": {1}, "c": {1}}


def test_whats_new_is_added_and_nothing_read_again(db):
    kept = {}
    first = N.name_tables(kept, "db", db, 60)
    before = first.artists["beatles"]
    db.execute("INSERT INTO lib2_artists VALUES (9, 'The Beatles')")
    db.execute("INSERT INTO lib2_tracks VALUES (7, 'z', 'D')")
    asked = []
    db.set_trace_callback(asked.append)
    assert N.name_tables(kept, "db", db, 60) is first
    assert first.artists["beatles"] == {1, 2, 9} and first.credits["d"] == {7}
    # somebody in the middle of reading keeps what they had
    assert before == {1, 2}
    assert len(asked) == 2 and all("id >=" in sql for sql in asked)
    # and nothing new is nothing to do
    N.name_tables(kept, "db", db, 60)
    assert first.artists["beatles"] == {1, 2, 9}


def test_an_id_given_twice_reads_them_all_again(db):
    kept = {}
    first = N.name_tables(kept, "db", db, 60)
    db.execute("DELETE FROM lib2_artists WHERE id = 3")
    db.execute("INSERT INTO lib2_artists (name) VALUES ('Somebody else')")
    second = N.name_tables(kept, "db", db, 60)
    assert second is not first and second.artists["somebodyelse"] == {3} and "ab" not in second.artists


def test_an_empty_library_fills_up(db):
    db.execute("DELETE FROM lib2_artists")
    db.execute("DELETE FROM lib2_tracks")
    kept = {}
    first = N.name_tables(kept, "db", db, 60)
    db.execute("INSERT INTO lib2_artists VALUES (1, 'First')")
    assert N.name_tables(kept, "db", db, 60) is first and first.artists == {"first": {1}}


def test_a_changed_name_comes_with_the_next_full_read(db, monkeypatch):
    kept = {}
    N.name_tables(kept, "db", db, 60)
    db.execute("UPDATE lib2_artists SET name = 'New name' WHERE id = 1")
    kept["db"].made_at -= 61
    assert N.name_tables(kept, "db", db, 60).artists["newname"] == {1}
    # 0: never kept
    kept.clear()
    N.name_tables(kept, "db", db, 0)
    assert not kept
