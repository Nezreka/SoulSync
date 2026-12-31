"""#3062 (PfannkuchenWolf): an artist whose page couldn't be read, or who came
from before #3027, was matched for good with nothing from the source"""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core.library2 import artist_page_reads as reads
from core.library2 import artist_pictures, integrity, locks
from core.library2.provider_attempts import record_attempt
from core.library2.schema import ensure_library_v2_schema
from core.library2.worker_support import match_artist
from tests.lib2_seed import RowDb, artist

ID = "5yD73qOOW6Eb5bc8OZ5vZn"
SPOTIFY, DEEZER = "https://i.scdn.co/image/ab67", "https://cdn-images.dzcdn.net/images/artist/a1b2/1000x1000.jpg"


@pytest.fixture
def order(monkeypatch):
    def put(*names):
        monkeypatch.setattr(artist_pictures, "picture_order", lambda _config=None: list(names))
    put()
    return put


@pytest.fixture
def conn_db(tmp_path, order):
    db = RowDb(str(tmp_path / "library.db"))
    with closing(db._get_connection()) as made:
        ensure_library_v2_schema(made)
        made.commit()
        yield made, db


def add(conn, name="Scott Buckley", service="spotify", its_id=ID, **cols):
    """an artist with an id, called matched the way it was before"""
    who = artist(conn, name, external_ids=json.dumps({service: its_id}), **cols)
    record_attempt(conn, entity_type="artist", entity_id=who, service=service, status="matched")
    conn.commit()
    return who


class Worker:
    def __init__(self, db, answer):
        self.db, self.answer, self.stats = db, answer, {"matched": 0, "not_found": 0, "errors": 0}

    def look(self, who, service="spotify"):
        def read(_id):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        match_artist(self, service, who, "Scott Buckley", read=read, search=lambda _name: [])

    def _update_artist(self, _who, _data):
        self._mark_status("artist", _who, "matched")

    def _mark_status(self, kind, who, status):
        with closing(self.db._get_connection()) as conn, conn:
            record_attempt(conn, entity_type=kind, entity_id=who, service="spotify", status=status)


def status(conn, who, service="spotify"):
    row = conn.execute("SELECT status FROM lib2_provider_attempts WHERE entity_id=? AND service=?",
                       (who, service)).fetchone()
    return row and row[0]


def later(conn, days):
    conn.execute("UPDATE lib2_artist_page_reads SET read_at=datetime(read_at, ?)", (f"-{days} days",))
    conn.commit()


def sent(conn, *who):
    asked = integrity.ask_for_artists(conn, who)
    conn.commit()
    return asked


@pytest.mark.parametrize("answer", [RuntimeError("429 Too Many Requests"), None])
def test_a_page_that_couldnt_be_read_is_asked_for_again_a_day_later(conn_db, answer):
    conn, db = conn_db
    who = add(conn)
    worker = Worker(db, answer)
    worker.look(who)
    assert status(conn, who) == "matched"        # their albums don't wait
    assert sent(conn, who) == 0
    later(conn, 1)
    assert sent(conn, who) == 1 and status(conn, who) is None
    worker.answer = {"name": "Scott Buckley"}
    worker.look(who)
    later(conn, 400)
    assert status(conn, who) == "matched" and sent(conn, who) == 0       # read, so that's that


def test_one_thats_gone_isnt_asked_for_forever(conn_db):
    conn, db = conn_db
    who, worker, asked = add(conn), Worker(db, None), []
    worker.look(who)
    for wait in (*reads.WAIT_DAYS, 30, 365):
        later(conn, wait - 0.5)
        assert sent(conn, who) == 0
        later(conn, 0.5)
        if sent(conn, who):
            asked.append(wait)
            worker.look(who)
    assert asked == list(reads.WAIT_DAYS)
    # another id starts over
    conn.execute("UPDATE lib2_artists SET external_ids=?", (json.dumps({"spotify": "another"}),))
    assert sent(conn, who) == 1


def test_an_artist_from_before_is_read_once(conn_db):
    conn, db = conn_db
    who = add(conn, image_url=DEEZER)
    assert sent(conn, who) == 1
    assert sent(conn, who) == 0                   # they wait for the worker, that is one place taken
    # it brings nothing the library can use. still once
    Worker(db, {"name": "Scott Buckley"}).look(who)
    later(conn, 400)
    assert sent(conn, who) == 0


@pytest.mark.parametrize("has", [{"image_url": SPOTIFY}, {"genres_source": "spotify"},
                                 {"enrichment": json.dumps({"spotify": {"followers": 3}})}])
def test_one_that_was_read_before_isnt_read_again(conn_db, has):
    conn, _db = conn_db
    assert sent(conn, add(conn, **has)) == 0


def test_a_new_picture_order_reaches_the_artists_there_are(conn_db, order):
    conn, db = conn_db
    who = add(conn, image_url=DEEZER, enrichment=json.dumps({"spotify": {"followers": 3}}))
    assert sent(conn, who) == 0
    order("spotify", "deezer")
    assert sent(conn, who) == 1
    Worker(db, {"name": "Scott Buckley"}).look(who)          # spotify has no picture of them
    assert sent(conn, who) == 0
    order("deezer", "spotify")
    assert sent(conn, who) == 0
    order("audiodb", "spotify", "deezer")
    assert sent(conn, who) == 1
    conn.execute("DELETE FROM lib2_artist_page_reads")
    record_attempt(conn, entity_type="artist", entity_id=who, service="spotify", status="matched")
    conn.execute("UPDATE lib2_artists SET art_locked=1")     # one they picked themselves
    assert sent(conn, who) == 0


def test_the_ones_with_a_better_picture_go_first_and_a_day_has_its_limit(conn_db, order, monkeypatch):
    conn, _db = conn_db
    monkeypatch.setattr(integrity, "AT_ONCE_SPOTIFY", 2)
    order("spotify")
    plain = [add(conn, f"Kestrel {n}", its_id=f"p{n}") for n in range(3)]
    better = add(conn, "Amalia Reis", its_id="b", image_url=DEEZER)
    everybody = [*plain, better]
    assert sent(conn, *everybody) == 2
    assert [who for who in everybody if status(conn, who) is None] == [plain[0], better]
    assert sent(conn, *everybody) == 0            # nobody got to them yet


def test_a_locked_artist_and_a_stand_in_dont_hold_a_place(conn_db, monkeypatch):
    """no worker is ever given one of them"""
    conn, _db = conn_db
    monkeypatch.setattr(integrity, "AT_ONCE_SPOTIFY", 1)
    unknown = add(conn, "Unknown Artist", its_id="u")
    locked = add(conn, "Kestrel", its_id="k")
    locks.set_lock(conn, "artist", locked, ["metadata"])
    conn.commit()
    who = add(conn)
    assert sent(conn, unknown, locked, who) == 1 and status(conn, who) is None
    assert status(conn, locked) == status(conn, unknown) == "matched"


def test_a_failed_or_hand_tagged_match_is_left_to_its_own_rules(conn_db):
    conn, _db = conn_db
    for state in ("error", "not_found", "manual"):
        who = add(conn, f"Kestrel {state}", its_id=state)
        record_attempt(conn, entity_type="artist", entity_id=who, service="spotify", status=state)
        assert sent(conn, who) == 0


def test_musicbrainz_has_nothing_to_read(conn_db):
    conn, _db = conn_db
    assert sent(conn, add(conn, service="musicbrainz", its_id="mbid")) == 0
    assert "musicbrainz" not in reads.WITH_A_PAGE


def test_the_rows_go_with_the_artist(conn_db):
    conn, db = conn_db
    who = add(conn)
    Worker(db, None).look(who)
    conn.execute("DELETE FROM lib2_artists WHERE id=?", (who,))
    assert conn.execute("SELECT COUNT(*) FROM lib2_artist_page_reads").fetchone()[0] == 0
