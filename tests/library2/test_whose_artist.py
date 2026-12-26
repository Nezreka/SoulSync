"""Which page of a source is the library's artist? (docs/library-v2-data-flow.md,
"Is this really it?")

A name finds the famous one, or an empty second page. The library's own songs
and releases say which one it is.
"""

from __future__ import annotations

import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.enrichment.match_provenance import record_manual_match
from core.library2 import artist_page_search, integrity
from core.library2.artist_page_search import settle
from core.library2.musicbrainz_identity import CLOSE, LISTED, NAME
from core.library2.provider_attempts import record_attempt
from core.library2.provider_writes import write_provider_enrichment
from core.library2.whose_artist import (HeldArtist, Page, clearly, close_call, held_artist, of_a_name, rivals, unsure,
                                        which_page)
from core.library2.worker_support import match_artist, stored_provider_id
from database.music_database import MusicDatabase
from tests import lib2_seed as seed


def _held(stored="", named=None, own=(), listed=(), guest=(), **rest):
    own, theirs = frozenset(own), frozenset(own) | frozenset(listed)
    named = {page: frozenset(releases) for page, releases in (named or {}).items()}
    return HeldArtist(1, "Kestrel", rest.pop("service", "deezer"), stored, rest.pop("by_hand", False), named,
                      own, theirs, theirs | frozenset(guest), rest.pop("weighed", {}), {})


def _page(page_id, *titles, called=NAME, whole=True):
    return Page(page_id, called, frozenset(titles), whole)


OWN = ("Glasshouse", "Night Ferry", "Low Tide")


# ── the rule ─────────────────────────────────────────────────────────────────

def test_the_page_with_our_releases_is_theirs_not_the_famous_one():
    famous, ours = _page("1", "World Tour", "Arena", "Hits"), _page("2", "Glasshouse", "Low Tide")
    assert which_page(_held(own=OWN), [famous, ours]) == "2"


def test_our_songs_say_it_where_a_source_lists_nothing():
    pages = [Page("1", NAME), Page("2", NAME)]
    assert which_page(_held(own=OWN, named={"2": ["glasshouse"]}), pages) == "2"


def test_an_empty_second_page_of_the_name_is_no_rival():
    """a source makes one for a song on a compilation, and that song names it"""
    held = _held("1", named={"9": ["glasshouse"]}, own=OWN[:1])
    assert which_page(held, [_page("1", "Harbour"), _page("9")]) == "1"
    # two releases of ours on it are more than a leftover
    held = _held("1", named={"9": ["glasshouse", "low tide"]}, own=OWN)
    assert which_page(held, [_page("1", "Harbour"), _page("9")]) == "9"


def test_a_tie_is_no_answer():
    pages = [_page("1", "Glasshouse"), _page("2", "Glasshouse")]
    assert which_page(_held(own=OWN), pages) is None
    assert which_page(_held("3", own=OWN, named={"1": ["a"], "2": ["b"]}), [Page("1", NAME), Page("2", NAME)]) is None


def test_a_tie_with_the_stored_page_changes_nothing():
    assert which_page(_held("2", own=OWN), [_page("1", "Glasshouse"), _page("2", "Glasshouse")]) == "2"


def test_one_title_in_common_takes_nobodys_place():
    assert which_page(_held("1", own=OWN[:1]), [_page("1", "Harbour"), _page("2", "Glasshouse")]) == "1"
    assert which_page(_held("1", own=OWN[:2]), [_page("1", "Harbour"), _page("2", "Glasshouse", "Night Ferry")]) == "2"


def test_a_stored_page_with_none_of_our_releases_is_somebody_elses():
    stranger = _page("1", "World Tour", "Arena")
    assert which_page(_held("1", own=OWN), [stranger]) is None
    assert which_page(_held("1", own=OWN[:2]), [stranger]) == "1"          # too little to say no
    assert which_page(_held("1", own=OWN), [stranger._replace(whole=False)]) == "1"   # there may be more on it
    assert which_page(_held("1", own=OWN), [_page("1")]) == "1"            # an empty list can be a failure


def test_two_sources_can_list_quite_different_things():
    """one has the remixes, the other the album. it takes a long list with
    nothing in common before that says anything"""
    few, many = [f"Remix {n}" for n in range(7)], [f"Song {n}" for n in range(12)]
    page = _page("1", "Harbour", "Pier")
    assert which_page(_held("1", own=OWN[:1], listed=few), [page]) == "1"
    assert which_page(_held("1", own=OWN[:1], listed=many), [page]) is None


def test_what_a_person_chose_stays():
    held = _held("1", own=OWN, named={"2": OWN}, by_hand=True)
    assert which_page(held, [_page("1", "Arena"), _page("2", *OWN)]) == "1"
    assert not rivals(held) and not unsure(held)


def test_the_only_one_of_the_name_will_do():
    assert which_page(_held(own=OWN[:1]), [_page("1", "Arena")]) == "1"
    assert which_page(_held(own=OWN), [_page("1", "Arena")]) is None       # but not with nothing of ours
    assert which_page(_held(own=OWN[:1]), [_page("1", "Arena"), _page("2", "Pier")]) is None


def test_a_near_miss_of_the_name_needs_a_release_of_ours():
    near = _page("1", "Arena", called=CLOSE)
    assert which_page(_held(own=OWN[:1]), [near]) is None
    assert which_page(_held(own=OWN[:1]), [_page("1", "Glasshouse", called=CLOSE)]) == "1"
    # and never while there is one of the name
    assert which_page(_held(own=OWN[:1]), [_page("1", "Glasshouse", called=CLOSE), _page("2", "Pier")]) == "2"


def test_its_name_goes_before_one_of_its_other_names():
    assert which_page(_held(), [_page("1", called=LISTED), _page("2", called=NAME)]) == "2"


@pytest.mark.parametrize("title", ["Greatest Hits", "Kestrel", "Live"])
def test_a_title_everybody_has_proves_nothing(title):
    held = of_a_name("Kestrel", "deezer", [title])
    assert which_page(held, [_page("1", title), _page("2", "Pier")]) is None


def test_two_pages_apart_by_nothing_are_a_close_call():
    held = _held(own=OWN)
    assert close_call(held, [_page("1", "Glasshouse"), _page("2", "Glasshouse")])
    assert close_call(held, [_page("1", "Glasshouse"), _page("2", "Pier")])
    assert not close_call(held, [_page("1", "Glasshouse", "Low Tide"), _page("2", "Pier")])


def test_half_of_what_we_have_is_clear_enough():
    held = _held("1", own=OWN)
    assert clearly(held, _page("1", "Glasshouse", "Low Tide")) and not clearly(held, _page("1", "Glasshouse"))
    assert not clearly(held._replace(named={"2": frozenset(["x"])}), _page("1", *OWN))


# ── a library ────────────────────────────────────────────────────────────────

@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "music.db")
    MusicDatabase(path)
    return seed.RowDb(path)


def _library(conn, *albums, name="Kestrel", **ids):
    artist = seed.artist(conn, name, external_ids=json.dumps(ids))
    tracks = [seed.track(conn, name, album, f"{album} Song", credit=name, duration=200_000) for album in albums]
    conn.commit()
    return artist, tracks


def _matched(conn, track_id, page, name="Kestrel", *, length=200_000, title=None, service="deezer"):
    """a source's match for a song, as a worker stores it"""
    title = title or conn.execute("SELECT title FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()[0]
    write_provider_enrichment(
        conn, entity_type="track", entity_id=track_id, service=service, provider_id=f"t{track_id}",
        payload={"provider_entity_id": f"t{track_id}", "title": title, "duration_ms": length, "isrc": None,
                 "artists": [{"id": page, "name": name}]})
    conn.commit()


class Deezer:
    def __init__(self, **pages):
        self.pages, self.asked = {page.lstrip("p"): titles for page, titles in pages.items()}, []

    def search(self, name):
        self.asked.append(name)
        return [{"id": page, "name": "Kestrel"} for page in self.pages]

    def get_artist_albums_list(self, page):
        self.asked.append(page)
        return [{"title": title} for title in self.pages.get(page, ())]


def _settle(conn, artist, client, service="deezer"):
    return settle(conn, artist, service, client, client.search)


def _asked_again(conn, artist, service="deezer"):
    return conn.execute("SELECT 1 FROM lib2_provider_attempts WHERE entity_type='artist' AND entity_id=?"
                        " AND service=?", (artist, service)).fetchone() is None


def test_the_search_finds_the_one_with_our_releases(db):
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, "Glasshouse", "Low Tide")
        found = _settle(conn, artist, Deezer(p1=["Arena"], p2=["Glasshouse (Deluxe Edition)", "Low Tide"]))
        assert found.id == "2" and found.hit["id"] == "2" and not found.known and found.releases == 2


def test_a_page_nothing_speaks_against_is_asked_for_once(db):
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, "Glasshouse", deezer="1")
        client = Deezer(p1=["Harbour"])
        assert _settle(conn, artist, client).known and client.asked
        client.asked.clear()
        assert _settle(conn, artist, client).known and not client.asked


def test_the_song_matched_last_no_longer_takes_the_artist_with_it(db):
    """each match used to write its artist's id over the one there was"""
    with closing(db._get_connection()) as conn:
        artist, (one, two, three) = _library(conn, "Glasshouse", "Night Ferry", "Low Tide", deezer="1")
        record_attempt(conn, entity_type="artist", entity_id=artist, service="deezer", status="matched")
        for track in (one, two):
            _matched(conn, track, "1")
        _matched(conn, three, "77")
        assert stored_provider_id(conn, "artist", artist, "deezer") == "1"
        assert not _asked_again(conn, artist) and not rivals(held_artist(conn, artist, "deezer"))


def test_songs_that_name_another_page_have_the_artist_looked_at(db):
    with closing(db._get_connection()) as conn:
        artist, tracks = _library(conn, *OWN, deezer="1")
        record_attempt(conn, entity_type="artist", entity_id=artist, service="deezer", status="matched")
        for track in tracks:
            _matched(conn, track, "2")
        assert stored_provider_id(conn, "artist", artist, "deezer") == "1"     # nobody but settle changes it
        assert _asked_again(conn, artist)
        found = _settle(conn, artist, Deezer(p1=["Arena"], p2=list(OWN)))
        assert found.id == "2" and stored_provider_id(conn, "artist", artist, "deezer") is None


def test_a_song_that_is_another_recording_has_no_vote(db):
    with closing(db._get_connection()) as conn:
        artist, (track,) = _library(conn, "Glasshouse", deezer="1")
        _matched(conn, track, "2", title="Glasshouse Song (Night Remix)", length=260_000)
        assert not held_artist(conn, artist, "deezer").named


def test_a_guest_on_our_song_is_not_the_artist(db):
    with closing(db._get_connection()) as conn:
        artist, (track,) = _library(conn, "Glasshouse", deezer="1")
        _matched(conn, track, "5", name="Merlin Shaw")
        assert not held_artist(conn, artist, "deezer").named


def test_another_source_tells_two_namesakes_apart(db, monkeypatch):
    """one release of ours is on both pages. MusicBrainz, whose page our songs
    prove, lists what else is theirs"""
    with closing(db._get_connection()) as conn:
        artist, (track,) = _library(conn, "Glasshouse", musicbrainz="mb-1")
        _matched(conn, track, "mb-1", service="musicbrainz")
        service = SimpleNamespace(releases_of=lambda page, known: (
            [{"title": title} for title in ("Glasshouse", "Pier", "Harbour")], True))
        monkeypatch.setattr(artist_page_search, "_client", lambda name: service if name == "musicbrainz" else None)
        client = Deezer(p1=["Glasshouse", "Arena"], p2=["Glasshouse", "Harbour", "Pier"])
        assert _settle(conn, artist, client).id == "2"


def test_an_unproven_page_proves_nothing_about_another(db, monkeypatch):
    """two wrong ones would agree with each other"""
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, "Glasshouse", musicbrainz="mb-wrong")
        assert not held_artist(conn, artist, "deezer").proven
        monkeypatch.setattr(artist_page_search, "_client", lambda name: pytest.fail("nobody vouches for that page"))
        assert _settle(conn, artist, Deezer(p1=["Arena"], p2=["Pier"])).id is None


def test_a_page_goes_to_the_artist_more_speaks_for(db):
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, "Glasshouse", "Low Tide")
        other, _ = _library(conn, "Fado", name="Amalia Reis", deezer="2")
        found = _settle(conn, artist, Deezer(p1=["Arena"], p2=["Glasshouse", "Low Tide"]))
        assert found.id == "2" and stored_provider_id(conn, "artist", other, "deezer") is None
        assert _asked_again(conn, other)


def test_a_page_stays_with_the_artist_it_is(db):
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, "Glasshouse")
        other, _ = _library(conn, "Fado", "Saudade", name="Amalia Reis", deezer="2")
        found = _settle(conn, artist, Deezer(p2=["Glasshouse", "Fado", "Saudade"]))
        assert found.id is None and stored_provider_id(conn, "artist", other, "deezer") == "2"


def test_a_source_that_fails_changes_nothing(db):
    class Down(Deezer):
        def get_artist_albums_list(self, page):
            raise OSError("no route")
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, *OWN, deezer="1")
        assert _settle(conn, artist, Down(p1=[])).known
        assert stored_provider_id(conn, "artist", artist, "deezer") == "1"
        assert unsure(held_artist(conn, artist, "deezer"))   # it is looked at another time


def test_what_the_namesake_brought_goes_with_him(db):
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, *OWN, deezer="1")
        conn.execute("UPDATE lib2_artists SET image_url='https://e-cdns-images.dzcdn.net/images/artist/x/500.jpg',"
                     " genres='[\"Polka\"]', genres_source='deezer', enrichment=? WHERE id=?",
                     (json.dumps({"deezer": {"image_url": "https://e-cdns-images.dzcdn.net/images/artist/x/500.jpg"}}),
                      artist))
        his = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title,origin,external_ids,monitored)"
                           " VALUES(?,'Arena','discography','{\"deezer\":\"9\"}',0)", (artist,)).lastrowid
        wanted = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title,origin,external_ids,monitored)"
                              " VALUES(?,'World Tour','discography','{\"deezer\":\"7\"}',0)", (artist,)).lastrowid
        conn.execute("INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id, monitored, provenance)"
                     " VALUES('album',?,2,1,'explicit')", (wanted,))
        both = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title,origin,external_ids,spotify_id,monitored)"
                            " VALUES(?,'Pier','discography','{\"deezer\":\"8\"}','sp8',0)", (artist,)).lastrowid
        conn.commit()
        assert _settle(conn, artist, Deezer(p1=["Arena", "World Tour"])).id is None
        row = conn.execute("SELECT * FROM lib2_artists WHERE id=?", (artist,)).fetchone()
        assert (row["image_url"], json.loads(row["genres"]), row["genres_source"]) == (None, [], None)
        left = {album for (album,) in conn.execute("SELECT id FROM lib2_albums WHERE origin='discography'")}
        assert his not in left and {both, wanted} <= left      # another source has it, another profile wants it


def test_a_page_chosen_by_hand_is_not_even_asked_about(db):
    with closing(db._get_connection()) as conn:
        artist, tracks = _library(conn, *OWN, deezer="1")
        record_manual_match(conn, entity_type="lib2_artist", entity_id=artist, service="deezer", external_id="1",
                            actor="admin")
        for track in tracks:
            _matched(conn, track, "2")
        client = Deezer(p1=["Arena"], p2=list(OWN))
        assert _settle(conn, artist, client).id == "1" and not client.asked


def test_the_metadata_check_sends_the_doubtful_ones_back(db):
    """it reads, and asks the worker that owns the question"""
    with closing(db._get_connection()) as conn:
        doubtful, _ = _library(conn, "Glasshouse", deezer="1")
        sure, (track,) = _library(conn, "Fado", name="Amalia Reis", deezer="2")
        _matched(conn, track, "2", name="Amalia Reis")
        for artist in (doubtful, sure):
            record_attempt(conn, entity_type="artist", entity_id=artist, service="deezer", status="matched")
            conn.execute("UPDATE lib2_artists SET enrichment='{\"deezer\": {\"fans\": 3}}' WHERE id=?", (artist,))
        assert integrity.ask_for_artists(conn, [doubtful, sure]) == 1
        assert _asked_again(conn, doubtful) and not _asked_again(conn, sure)
        assert stored_provider_id(conn, "artist", doubtful, "deezer") == "1"
        _settle(conn, doubtful, Deezer(p1=["Harbour"]))
        assert integrity.ask_for_artists(conn, [doubtful, sure]) == 0       # looked at once is enough


def test_a_big_library_doesnt_send_all_its_artists_at_once(db, monkeypatch):
    """a worker takes the artists first. all of them at once, and nothing new
    is looked up for days"""
    monkeypatch.setattr(integrity, "AT_ONCE", 2)
    monkeypatch.setattr(integrity, "AT_ONCE_SPOTIFY", 1)
    with closing(db._get_connection()) as conn:
        many = [_library(conn, "Glasshouse", name=f"Kestrel {n}", deezer=str(n), spotify=f"s{n}")[0] for n in range(5)]
        against, songs = _library(conn, "Harbour", "Pier", name="Amalia Reis", deezer="50")
        for number, artist in enumerate((*many, against)):
            for service in ("deezer", "spotify"):
                record_attempt(conn, entity_type="artist", entity_id=artist, service=service, status="matched")
            conn.execute("UPDATE lib2_provider_attempts SET last_attempted_at=? WHERE entity_type='artist' AND entity_id=?",
                         (f"2026-01-0{9 - number} 00:00:00", artist))
        for track in songs:
            _matched(conn, track, "77", name="Amalia Reis")
        record_attempt(conn, entity_type="artist", entity_id=against, service="deezer", status="matched")
        everybody = [*many, against]

        def waiting(service):
            return [artist for artist in everybody if _asked_again(conn, artist, service)]
        integrity.ask_for_artists(conn, everybody)
        # something speaks against the one, the other wasn't looked at for the longest
        assert waiting("deezer") == [many[4], against] and waiting("spotify") == [many[4]]
        # nobody looked yet: they keep their places, and nobody else is sent
        assert integrity.ask_for_artists(conn, everybody) == 0
        assert waiting("deezer") == [many[4], against]


def test_a_stopped_check_sends_nobody(db):
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, "Glasshouse", deezer="1")
        record_attempt(conn, entity_type="artist", entity_id=artist, service="deezer", status="matched")
        assert integrity.ask_for_artists(conn, [artist], stop=lambda: True) == 0 and not _asked_again(conn, artist)


def test_an_artist_with_very_many_songs_is_not_weighed_while_a_worker_writes(db, monkeypatch):
    from core.library2 import worker_support
    monkeypatch.setattr(worker_support, "WEIGHED_AT_ONCE", 1)
    with closing(db._get_connection()) as conn:
        artist, songs = _library(conn, "Glasshouse", "Low Tide", deezer="1")
        record_attempt(conn, entity_type="artist", entity_id=artist, service="deezer", status="matched")
        for track in songs:
            _matched(conn, track, "77")
        assert rivals(held_artist(conn, artist, "deezer")) and not _asked_again(conn, artist)
        assert integrity.ask_for_artists(conn, [artist]) == 1       # the check finds them


def test_what_a_source_lists_is_looked_up_by_source_and_name(db):
    """by the name alone it walked every cached album: 0.7 s an artist"""
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, *OWN, deezer="1", spotify="sp1")
        for service, title, page in (("deezer", "Glasshouse", "1"), ("deezer", "Arena", "2"), ("spotify", "Pier", "sp1"),
                                     ("itunes", "Harbour", "1")):
            conn.execute("INSERT INTO metadata_cache_entities(source, entity_type, entity_id, name, artist_name,"
                         " artist_id, raw_json) VALUES(?,'album',?,?,'KESTREL',?,'{}')",
                         (service, f"{service}{title}", title, page))
        asked = []
        conn.set_trace_callback(asked.append)
        from core.library2.whose_artist import _listed
        listed = _listed(conn, artist, "Kestrel", {"deezer": "1", "spotify": "sp1"})
        conn.set_trace_callback(None)
        assert listed == {"deezer": {"Glasshouse"}, "spotify": {"Pier"}}
        question = next(sql for sql in asked if "metadata_cache_entities" in sql)
        plan = " ".join(str(row[3]) for row in conn.execute("EXPLAIN QUERY PLAN " + question))
        assert "entity_type=? AND source=? AND" in plan, plan
        assert _listed(conn, artist, "Kestrel", {}) == {}


def test_the_artist_step_of_a_worker(db):
    with closing(db._get_connection()) as conn:
        artist, _ = _library(conn, *OWN, deezer="1")
    stored, marked = [], []
    worker = SimpleNamespace(db=db, stats={"matched": 0, "not_found": 0, "errors": 0},
                             _update_artist=lambda artist_id, data: stored.append((artist_id, data["id"])),
                             _mark_status=lambda *status: marked.append(status))
    client = Deezer(p1=["Arena"], p2=list(OWN))
    match_artist(worker, "deezer", artist, "Kestrel", client=client, search=client.search,
                 read=lambda page: {"id": page, "name": "Kestrel"})
    assert stored == [(artist, "2")] and worker.stats["matched"] == 1
    client.pages = {"1": ["Arena"], "3": ["Pier"]}
    match_artist(worker, "deezer", artist, "Kestrel", client=client, search=client.search, read=lambda page: None)
    assert marked == [("artist", artist, "not_found")] and worker.stats["not_found"] == 1
