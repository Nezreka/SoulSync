"""#2951: every provider an album refresh asked wrote its date and cover over the
last one's, and Discogs (one pressing, often a photo of the sleeve) is last."""

import json

import pytest

from core.library2 import album_facts as F
from core.library2 import native_enrich as NE
from core.library2 import provider_adapters

IMG = {"spotify": "https://i.scdn.co/sp.jpg", "deezer": "https://cdn-images.dzcdn.net/1000x1000.jpg",
       "itunes": "https://is1-ssl.mzstatic.com/600x600.jpg", "discogs": "https://i.discogs.com/photo.jpeg"}
ORDER = ("spotify", "deezer", "itunes", "discogs", "musicbrainz")


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(provider_adapters, "configured_source_order", lambda: ORDER)
    monkeypatch.setattr(F, "cover_order", lambda: ["itunes", "deezer", "caa", "audiodb"])


def _walk(conn, monkeypatch, dates, services=("spotify", "deezer", "itunes", "discogs"), **album):
    def fetch(entity_type, source_ids, *, source_order=None):
        (prov, pid), = dict(source_ids).items()
        date = dates.get(prov)
        return provider_adapters.DescriptiveMetadataProviderResult(
            provider=prov, provider_entity_id=pid, image_url=IMG[prov], release_date=date,
            year=int(date[:4]) if date else None)
    monkeypatch.setattr(provider_adapters, "fetch_descriptive_metadata", fetch)
    aid = conn.execute("INSERT INTO lib2_artists(name, sort_name) VALUES('Ghost','Ghost')").lastrowid
    row = {"primary_artist_id": aid, "title": "Seven Inches", "spotify_id": "SP7",
           "external_ids": json.dumps({"deezer": "639663221", "itunes": "1478409018", "discogs": "r25969378"}),
           **album}
    al = conn.execute(f"INSERT INTO lib2_albums({','.join(row)}) VALUES({','.join('?' * len(row))})",
                      tuple(row.values())).lastrowid
    for _ in range(2):  # the job comes back every hour
        NE.enrich_native_entity_all_services(conn, "album", al, services=set(services))
    return dict(conn.execute("SELECT image_url, year, release_date, date_source FROM lib2_albums WHERE id=?",
                             (al,)).fetchone())


def test_discogs_takes_neither(imported_conn, monkeypatch):
    got = _walk(imported_conn, monkeypatch, {"spotify": "2019-09-13", "deezer": "2024-09-13",
                                             "itunes": "2019-09-13", "discogs": "2023-02-03"})
    assert got == {"image_url": IMG["itunes"], "year": 2019, "release_date": "2019-09-13", "date_source": "spotify"}


def test_discogs_fills_what_nobody_else_has(imported_conn, monkeypatch):
    got = _walk(imported_conn, monkeypatch, {"discogs": "2023-02-03"}, services=("discogs",))
    assert got == {"image_url": IMG["discogs"], "year": 2023, "release_date": "2023-02-03", "date_source": "discogs"}


def test_what_discogs_wrote_before_is_put_right(imported_conn, monkeypatch):
    got = _walk(imported_conn, monkeypatch, {"deezer": "2019-09-13", "discogs": "2023-02-03"},
                services=("deezer", "discogs"), image_url=IMG["discogs"], year=2023, release_date="2023-02-03")
    assert got == {"image_url": IMG["deezer"], "year": 2019, "release_date": "2019-09-13", "date_source": "deezer"}


def test_the_imports_own_date_is_not_made_a_reissues(imported_conn, monkeypatch):
    got = _walk(imported_conn, monkeypatch, {"deezer": "2024-09-13"}, services=("deezer",),
                year=2019, release_date="2019-09-13")
    assert (got["year"], got["release_date"], got["date_source"]) == (2019, "2019-09-13", None)


def test_locked_art_stays(imported_conn, monkeypatch):
    got = _walk(imported_conn, monkeypatch, {}, image_url="https://mine.jpg", art_locked=1)
    assert got["image_url"] == "https://mine.jpg"


@pytest.mark.parametrize("current, written_by, provider, incoming, takes", [
    ("", None, "discogs", "2023", True),
    ("2019", None, "deezer", "2019-09-13", True),
    ("2019-09-13", None, "deezer", "2019", False),
    ("2019-09-13", "spotify", "itunes", "2018-01-01", False),
    ("2019-09-13", "itunes", "deezer", "2018-01-01", True),
    # an album came out once: a later year is an upload's, whoever says it
    ("2023-02-03", "discogs", "itunes", "2024-01-01", False),
    ("2019-09-13", "itunes", "deezer", "2020-01-01", False),
    ("2019-09-13", "deezer", "deezer", "2020-01-01", False),
    ("1977", None, "deezer", "2026-01-28", False),
    # the same year, or no real date yet
    ("2019-09-13", "deezer", "deezer", "2019-10-04", True),
    ("0", "deezer", "deezer", "2019-10-04", True),
    ("1900-01-01", "deezer", "deezer", "2019-10-04", True),
    # not out yet, so it can be put off
    ("2999-10-01", "deezer", "deezer", "3000-01-15", True),
    ("2019-09-13", "deezer", "musicbrainz", "2018-01-01", False),
])
def test_who_may_write_a_date(current, written_by, provider, incoming, takes):
    assert F.takes_date(current, written_by, provider, incoming, ORDER) is takes


def test_a_pressing_source_somebody_chose_as_the_main_one_counts():
    assert F.takes_date("2019-09-13", "deezer", "discogs", "2018-02-03", ("discogs", *ORDER[:3]))


@pytest.mark.parametrize("url, source", [
    (IMG["discogs"], "discogs"), (IMG["itunes"], "itunes"), (IMG["deezer"], "deezer"), (IMG["spotify"], "spotify"),
    ("https://coverartarchive.org/release/x/front", "caa"), ("/library/metadata/1/thumb", None),
    ("https://notdiscogs.com/x.jpg", None), (None, None),
])
def test_a_cover_says_where_it_came_from(url, source):
    assert F.cover_source(url) == source


def test_a_media_servers_cover_gives_way_as_before():
    assert F.takes_cover("/library/metadata/1/thumb", "deezer", ["itunes", "deezer"])
    assert not F.takes_cover("/library/metadata/1/thumb", "discogs", ["itunes", "deezer"])
