"""#2443: an album that is whole on tidal came out half mp3. tidal search
only asked for tracks, once per song, and a miss fell through to soulseek.
now an album download finds the album once and takes each song by its exact
tidal id, only a song that doesn't line up is searched, the search keeps
trying wordings whose results don't hold the song, and a result says the
quality the track is really offered in."""
import asyncio
from types import SimpleNamespace as NS

import pytest

import core.tidal_download_client as TDC
from core.downloads.track_hint import hint_from_track, track_hint_context
from core.tidal_album_match import (advertised_tier, album_key, effective_tier, pick_album,
                                    pick_track, song_key)
from core.tidal_download_client import TidalDownloadClient


def _artist(name, aid=1):
    return NS(name=name, id=aid)


def _album(name, artist="Ransom", n=36, aid=577772138, tracks=()):
    return NS(name=name, artist=_artist(artist), artists=[_artist(artist)], num_tracks=n, id=aid,
              tracks=lambda: list(tracks))


def _track(name, num, secs, tid, *, version=None, isrc=None, quality="HI_RES_LOSSLESS", artist="Ransom",
           album=None):
    return NS(name=name, track_num=num, duration=secs, id=tid, version=version, isrc=isrc,
              audio_quality=quality, media_metadata_tags=[], artist=_artist(artist), bpm=0,
              copyright=None, album=album)


# ── which album ─────────────────────────────────────────────────────────────

def test_the_exact_title_by_the_artist_wins():
    want = _album("Ranthology")
    got = pick_album([_album("Ranthology", artist="Someone Else"), _album("Ranthology (Deluxe)", n=40), want],
                     "Ransom", "Ranthology")
    assert got is want


def test_an_edition_note_still_finds_the_album():
    deluxe = _album("Ranthology (Deluxe Edition)", n=40)
    assert pick_album([deluxe], "Ransom", "Ranthology") is deluxe
    assert album_key("Ranthology (Deluxe Edition)") == album_key("Ranthology")


def test_the_track_count_breaks_a_tie():
    short, full = _album("Ranthology", n=12, aid=1), _album("Ranthology", n=36, aid=2)
    assert pick_album([short, full], "Ransom", "Ranthology", expected_tracks=36) is full


def test_no_album_by_the_artist_is_no_album():
    assert pick_album([_album("Ranthology", artist="Ransom Note")], "Ransom", "Ranthology") is None
    assert pick_album([_album("Other")], "Ransom", "Ranthology") is None


# ── which track ─────────────────────────────────────────────────────────────

TRACKS = [
    _track("A New Day", 1, 205, 11, isrc="USAAA2600001"),
    _track("Mirror", 2, 190, 12),
    _track("Mirror", 3, 190, 13, version="Remix"),
    _track("Temple Run", 4, 180, 14),
    _track("Temple Run", 5, 180, 15),
]


def test_the_isrc_names_the_recording():
    assert pick_track(TRACKS, "anything", isrc="usaaa2600001").id == 11


def test_a_title_with_a_feature_and_its_length():
    assert pick_track(TRACKS, "Mirror (feat. Lil Wayne)", duration_ms=191_000).id == 12


def test_a_remix_is_not_the_plain_song_and_the_other_way_round():
    assert pick_track(TRACKS, "Mirror (Remix)").id == 13
    assert pick_track(TRACKS, "Mirror").id == 12


def test_a_length_far_off_is_not_the_song():
    assert pick_track(TRACKS, "A New Day", duration_ms=300_000) is None


def test_two_cuts_are_told_apart_by_number():
    assert pick_track(TRACKS, "Temple Run", track_number=5).id == 15


def test_a_title_with_with_in_it_is_whole():
    assert song_key("Dancing with Myself") != song_key("Dancing with the Devil")


# ── the quality it really has ───────────────────────────────────────────────

@pytest.mark.parametrize("configured,offered,result", [
    ("hires", "LOSSLESS", "lossless"), ("hires", "HI_RES_LOSSLESS", "hires"),
    ("lossless", "HI_RES_LOSSLESS", "lossless"), ("hires", None, "hires"), ("lossless", "HIGH", "high"),
])
def test_the_tier_is_what_the_track_is_offered_in(configured, offered, result):
    assert effective_tier(configured, NS(audio_quality=offered, media_metadata_tags=[])) == result


def test_the_hires_tag_counts():
    assert advertised_tier(NS(audio_quality="LOSSLESS", media_metadata_tags=["HIRES_LOSSLESS"])) == "hires"


# ── the client ──────────────────────────────────────────────────────────────

class _Session:
    def __init__(self, albums=(), tracks_by_query=None):
        self.albums = list(albums)
        self.tracks_by_query = tracks_by_query or {}
        self.calls = []

    def search(self, q, models=None, limit=50):
        kind = models[0].__name__ if models else "?"
        self.calls.append((kind, q))
        if kind == "Album":
            return {"albums": self.albums}
        return {"tracks": self.tracks_by_query.get(q, [])}


def _client(monkeypatch, session):
    monkeypatch.setattr(TDC, "quality_tier_for_source", lambda *a, **k: "hires")
    c = object.__new__(TidalDownloadClient)
    c.is_available = lambda: True
    c.session = session
    c._fetch_track_result_by_id = lambda *a, **k: None
    return c


ALBUM_TRACKS = [_track("A New Day", 1, 205, 11, quality="LOSSLESS"), _track("Mirror", 2, 190, 12)]
for _t in ALBUM_TRACKS:
    _t.album = NS(name="Ranthology")


def _hint(title, **kw):
    return dict({"title": title, "artist": "Ransom", "album": "Ranthology", "album_download": True,
                 "album_artist": "Ransom", "album_tracks": 36, "duration_ms": 0}, **kw)


def test_an_album_download_takes_each_song_from_the_album_by_id(monkeypatch):
    session = _Session(albums=[_album("Ranthology", tracks=ALBUM_TRACKS)])
    c = _client(monkeypatch, session)
    got = []
    for title in ("A New Day", "Mirror"):
        with track_hint_context(_hint(title)):
            tracks, _albums = asyncio.run(c.search(f"Ransom {title}"))
        got.append(tracks[0])
    assert [t._source_metadata["track_id"] for t in got] == [11, 12]
    # one album lookup served both songs; no track text search at all
    assert [k for k, _q in session.calls] == ["Album"]
    # the 16-bit song says 16-bit, not the configured 24/96
    assert got[0].bit_depth in (16, None) and got[1].bit_depth == 24


def test_a_single_song_from_a_playlist_spends_no_album_lookup(monkeypatch):
    track = _track("Mirror", 2, 190, 12, album=NS(name="Ranthology"))
    session = _Session(albums=[_album("Ranthology", tracks=ALBUM_TRACKS)],
                       tracks_by_query={"Ransom Mirror": [track]})
    c = _client(monkeypatch, session)
    with track_hint_context(_hint("Mirror", album_download=False)):
        tracks, _ = asyncio.run(c.search("Ransom Mirror"))
    assert tracks and all(k == "Track" for k, _q in session.calls)


def test_a_song_not_on_the_album_is_searched_as_before(monkeypatch):
    other = _track("Bonus Cut", 9, 100, 99, album=NS(name="Something"))
    session = _Session(albums=[_album("Ranthology", tracks=ALBUM_TRACKS)],
                       tracks_by_query={"Ransom Bonus Cut": [other]})
    c = _client(monkeypatch, session)
    with track_hint_context(_hint("Bonus Cut")):
        tracks, _ = asyncio.run(c.search("Ransom Bonus Cut"))
    assert tracks[0]._source_metadata["track_id"] == 99
    assert ("Track", "Ransom Bonus Cut") in session.calls


def test_an_album_missing_on_tidal_is_looked_up_once_then_searched(monkeypatch):
    t1 = _track("A New Day", 1, 205, 11, album=NS(name="X"))
    t2 = _track("Mirror", 2, 190, 12, album=NS(name="X"))
    session = _Session(albums=[], tracks_by_query={"Ransom A New Day": [t1], "Ransom Mirror": [t2]})
    c = _client(monkeypatch, session)
    for title in ("A New Day", "Mirror"):
        with track_hint_context(_hint(title)):
            asyncio.run(c.search(f"Ransom {title}"))
    assert [k for k, _q in session.calls].count("Album") == 1


def test_the_search_moves_past_wordings_without_the_song(monkeypatch):
    """'2 Chainz Mirror' filled the page with other songs; a shorter wording
    found it. the first page stays the answer only if nothing better turns up"""
    noise = [_track("Mirror Mirror", 1, 200, 1, artist="X"), _track("Look In The Mirrors", 1, 200, 2)]
    noise = [_track("Reflection", 1, 200, 1, artist="X")]
    real = [_track("Mirror", 3, 190, 42, artist="2 Chainz", album=NS(name="Playaz"))]
    c = _client(monkeypatch, None)
    queries = ["2 Chainz Mirror (Explicit)"] + c._generate_shortened_queries("2 Chainz Mirror (Explicit)")
    session = _Session(tracks_by_query={queries[0]: noise, queries[1]: real})
    c.session = session
    with track_hint_context(_hint("Mirror", album_download=False, artist="2 Chainz")):
        tracks, _ = asyncio.run(c.search(queries[0]))
    assert [t._source_metadata["track_id"] for t in tracks] == [42]


def test_the_hint_knows_an_album_download_and_its_artist():
    hint = hint_from_track({
        "name": "Mirror", "artists": [{"name": "2 Chainz"}, {"name": "Lil Wayne"}],
        "album": {"name": "Playaz Only Live Once", "total_tracks": 18}, "track_number": 7,
        "external_ids": {"isrc": "usaaa2600007"},
        "_is_explicit_album_download": True,
        "_explicit_album_context": {"name": "Playaz Only Live Once", "total_tracks": 18},
        "_explicit_artist_context": {"name": "2 Chainz"},
    })
    assert hint["album_download"] is True and hint["album_artist"] == "2 Chainz"
    assert hint["album_tracks"] == 18 and hint["track_number"] == 7 and hint["isrc"] == "USAAA2600007"
    single = hint_from_track({"name": "Mirror", "artists": [{"name": "2 Chainz"}], "album": {"name": "P"}})
    assert single["album_download"] is False
