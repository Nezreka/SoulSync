"""#3027 (PfannkuchenWolf): an artist from a playlist import has their id, so the
worker of that very source called them done without asking, and Deezer's picture
(a game cover, a stand-in) stayed for good. now the id is looked up, and an
order of the sources can be set."""

from __future__ import annotations

import importlib
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2 import artist_pictures as pictures
from core.library2.provider_writes import write_provider_enrichment
from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import RowDb, artist

SPOTIFY, DEEZER = "https://i.scdn.co/image/ab6761610000e5eb", "https://cdn-images.dzcdn.net/images/artist/a1b2/1000x1000.jpg"
APPLE, PLEX = "https://is1-ssl.mzstatic.com/image/thumb/Music/x/600x600bb.jpg", "/library/metadata/7/thumb/1"
ID = "5yD73qOOW6Eb5bc8OZ5vZn"


@pytest.fixture
def order(monkeypatch):
    """the setting"""
    def put(*names):
        monkeypatch.setattr(pictures, "picture_order", lambda _config=None: list(names))
    return put


@pytest.fixture
def db(tmp_path):
    made = RowDb(str(tmp_path / "library.db"))
    with closing(made._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
    return made


def add(db, picture=None, **cols):
    with closing(db._get_connection()) as conn, conn:
        return artist(conn, "Scott Buckley", image_url=picture, **cols)


def row(db):
    with closing(db._get_connection()) as conn:
        return conn.execute("SELECT * FROM lib2_artists").fetchone()


# ── the id is looked up ─────────────────────────────────────────────────────

ANSWERS = {
    "spotify": ("SpotifyWorker", "get_artist", {"id": ID, "name": "Scott Buckley", "genres": ["ambient"],
                                                "images": [{"url": SPOTIFY}]}, SPOTIFY),
    "deezer": ("DeezerWorker", "get_artist_info", {"id": 1, "name": "Scott Buckley", "images": [{"url": DEEZER}]},
               DEEZER),
    "tidal": ("TidalWorker", "get_artist", {"id": "1", "imageLinks": [{"href": "https://resources.tidal.com/a.jpg"}]},
              "https://resources.tidal.com/a.jpg"),
    "qobuz": ("QobuzWorker", "get_artist", {"id": 1, "image": {"large": "https://static.qobuz.com/a.jpg"}},
              "https://static.qobuz.com/a.jpg"),
    "jiosaavn": ("JioSaavnWorker", "get_artist", {"id": "1", "image_url": "https://c.saavncdn.com/a.jpg"},
                 "https://c.saavncdn.com/a.jpg"),
    # apple's is an album cover, so only the genres
    "itunes": ("iTunesWorker", "get_artist", {"id": "1", "genres": ["New Age"], "images": [{"url": APPLE}]}, None),
}


def worker(db, service, answer):
    module = importlib.import_module(f"core.{service}_worker")
    name = next(n for n in vars(module) if n.lower() == ANSWERS[service][0].lower())
    # one of them has its client as a property
    made = object.__new__(type(name, (getattr(module, name),), {"client": None}))
    made.db, made.stats, made.asked = db, {"matched": 0, "not_found": 0, "errors": 0}, []

    def ask(its_id, **_k):
        made.asked.append(str(its_id))
        if isinstance(answer, Exception):
            raise answer
        return answer

    def search(*_a, **_k):
        raise AssertionError("there is an id, nobody has to search")
    made.client = SimpleNamespace(**{ANSWERS[service][1]: ask, "search_artists": search, "search_artist": search})
    return made


def look_up(made, service, artist_id):
    if service in ("spotify", "itunes"):
        made._process_artist({"id": artist_id, "name": "Scott Buckley"})
    else:
        made._process_artist(artist_id, "Scott Buckley")


def status(db, service):
    with closing(db._get_connection()) as conn:
        found = conn.execute("SELECT status FROM lib2_provider_attempts WHERE service=?", (service,)).fetchone()
    return found and found[0]


def page(db):
    with closing(db._get_connection()) as conn:
        return tuple(conn.execute("SELECT service, page_id, failed FROM lib2_artist_page_reads").fetchone())


@pytest.mark.parametrize("service", sorted(ANSWERS))
def test_an_artist_with_an_id_gets_what_the_source_has(db, service):
    its_id = ID if service == "spotify" else "42"
    who = add(db, external_ids=json.dumps({service: its_id}))
    made = worker(db, service, ANSWERS[service][2])
    look_up(made, service, who)
    kept = row(db)
    assert made.asked == [its_id] and status(db, service) == "matched"
    assert kept["image_url"] == ANSWERS[service][3]
    assert json.loads(kept["external_ids"])[service] == its_id       # whatever id it answers with
    assert page(db) == (service, its_id, 0)                          # it was read (#3062)
    if service in ("spotify", "itunes"):
        assert json.loads(kept["genres"])


@pytest.mark.parametrize("service", sorted(ANSWERS))
@pytest.mark.parametrize("answer", [None, RuntimeError("down")])
def test_no_answer_leaves_the_artist_matched(db, service, answer):
    """their albums wait for them"""
    who = add(db, external_ids=json.dumps({service: "42"}))
    look_up(worker(db, service, answer), service, who)
    assert status(db, service) == "matched" and row(db)["image_url"] is None
    assert page(db) == (service, "42", 1)       # and asked for again later (#3062)


# ── the order ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("current, provider, order, fills, takes", [
    (None, "deezer", [], True, True),
    (DEEZER, "spotify", [], True, False),            # as it always was
    (DEEZER, "spotify", [], False, True),            # somebody pressed enrich
    (DEEZER, "spotify", ["spotify", "deezer"], True, True),
    (SPOTIFY, "deezer", ["spotify", "deezer"], True, False),
    (SPOTIFY, "deezer", ["spotify", "deezer"], False, False),
    (APPLE, "deezer", ["spotify", "deezer"], True, True),     # not listed
    (PLEX, "spotify", ["spotify"], True, True),
    (DEEZER, "discogs", ["spotify"], True, False),            # neither is
    (SPOTIFY, "plex", ["spotify"], False, False),
    (DEEZER, "plex", ["spotify"], False, True),
    (None, "discogs", ["spotify"], True, True),
])
def test_which_picture_wins(current, provider, order, fills, takes):
    assert pictures.takes_picture(current, provider, fills=fills, order=order) is takes


def write(db, service, picture):
    with closing(db._get_connection()) as conn, conn:
        write_provider_enrichment(conn, entity_type="artist", entity_id=1, service=service,
                                  backfill={"image_url": picture})
    return row(db)["image_url"]


def test_a_better_source_replaces_the_picture_a_worse_one_does_not(db, order):
    add(db, DEEZER)
    assert write(db, "spotify", SPOTIFY) == DEEZER            # no order set
    order("spotify", "deezer")
    assert write(db, "spotify", None) == DEEZER
    assert write(db, "spotify", SPOTIFY) == SPOTIFY
    assert write(db, "deezer", DEEZER) == SPOTIFY


def test_a_chosen_picture_stays(db, order):
    add(db, DEEZER, art_locked=1)
    order("spotify")
    assert write(db, "spotify", SPOTIFY) == DEEZER


def test_the_media_server_does_not_take_it_back(db, order):
    from core.library2.media_server_sync import upsert_artist

    def scan():
        with closing(db._get_connection()) as conn, conn:
            upsert_artist(conn.cursor(), server_source="plex", server_id="7", name="Scott Buckley",
                          image_url=PLEX, allow_create=True)
        return row(db)["image_url"]
    add(db, SPOTIFY, server_source="plex", server_id="7")
    order("spotify")
    assert scan() == SPOTIFY
    order()
    assert scan() == PLEX


def test_a_refresh_follows_it_too(db, order):
    from core.library2.native_enrich import _apply_descriptive_metadata
    add(db, SPOTIFY)

    def refresh():
        with closing(db._get_connection()) as conn, conn:
            _apply_descriptive_metadata(conn, "artist", 1, SimpleNamespace(image_url=DEEZER, summary="about"),
                                        provider="deezer")
        return row(db)
    order("spotify", "deezer")
    assert refresh()["image_url"] == SPOTIFY and refresh()["summary"] == "about"
    order()
    assert refresh()["image_url"] == DEEZER


def test_what_the_setting_may_say():
    config = SimpleNamespace(get=lambda _key, default=None: ["Spotify", "itunes", 7, None, "deezer", "spotify"])
    assert pictures.picture_order(config) == ["spotify", "deezer"]
    assert pictures.picture_order(SimpleNamespace(get=lambda *_a: "spotify")) == []


def test_the_page_offers_what_can_be_asked(monkeypatch):
    clients = {"spotify": SimpleNamespace(is_authenticated=lambda: False), "deezer": object(),
               "discogs": SimpleNamespace(is_authenticated=lambda: False),
               "tidal": SimpleNamespace(is_authenticated=lambda: True)}
    monkeypatch.setattr("core.metadata.registry.get_client_for_source", clients.get)
    monkeypatch.setattr(pictures, "_has_genius", lambda: False)
    # spotify is only handed out when it answers, with an account or without
    assert pictures.available_sources() == ["spotify", "deezer", "audiodb", "tidal"]
