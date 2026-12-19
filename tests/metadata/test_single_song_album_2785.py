"""#2785: a single song downloaded from a soundtrack is tagged as part of
that soundtrack, the way the album download tags it.

Deezer track 13796242, "A Whole New World (Soundtrack Version)", is on
"Aladdin (Original Motion Picture Soundtrack)", 21 tracks, credited to
Various Artists. Downloaded on its own it was tagged ALBUMARTIST "Lea
Salonga", ARTIST "Lea Salonga" (the duet's second singer missing), GENRE the
singer's "Pop; Contemporary R&B", track 9/1.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from core.metadata import source as S
from tests.credit_knowledge_fakes import knowledge

TRACK = "13796242"
ALBUM_ID = "1197498"
ALBUM = "Aladdin (Original Motion Picture Soundtrack)"


class Cfg:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        if key == "metadata_enhancement.embed_album_art":
            return False
        return self.values.get(key, default)


def _real_album():
    return {"id": ALBUM_ID, "name": ALBUM, "total_tracks": 21, "album_type": "compilation",
            "release_date": "1992-11-10", "genres": ["Soundtrack"],
            "artists": [{"name": "Various Artists", "id": "5080"}]}


def _one_track_album():
    """what the download modal builds from the song: a single by its singer"""
    return {"id": ALBUM_ID, "name": ALBUM, "release_date": "1992-11-10", "total_tracks": 1,
            "album_type": "single", "artists": [{"name": "Lea Salonga"}]}


def _context(album_ctx, *, track_source="deezer", original_search=None):
    return {
        "artist": {"name": "Lea Salonga", "id": "from_sync_modal",
                   "genres": ["Pop", "Contemporary R&B"]},
        "album": album_ctx,
        "track_info": {"name": "A Whole New World (Soundtrack Version)", "id": TRACK,
                       "provider": track_source, "track_number": 9, "disc_number": 1,
                       "artists": [{"name": "Lea Salonga"}], "album": {"id": ALBUM_ID, "name": ALBUM}},
        "original_search_result": original_search or {
            "title": "A Whole New World (Soundtrack Version)", "artist": "Lea Salonga",
            "artists": [{"name": "Lea Salonga"}]},
    }


class _Deezer:
    """deezer's /track/13796242: the duet, both singers credited"""

    def __init__(self, artists=("Lea Salonga", "Brad Kane"),
                 title="A Whole New World (Soundtrack Version)"):
        self.artists = list(artists)
        self.title = title
        self.asked = []

    def get_track_details(self, track_id):
        self.asked.append(track_id)
        return {"artists": self.artists, "name": self.title,
                "raw_data": {"contributors": [{"id": str(i + 1), "name": n}
                                              for i, n in enumerate(self.artists)]}}

    def get_album_metadata(self, *_a, **_k):
        return _real_album()


class _Cache:
    """the metadata cache: what deezer answered before, by track id"""

    def __init__(self, tracks=None):
        self.tracks = dict(tracks or {})

    def get_entity(self, source, kind, entity_id):
        return self.tracks.get(entity_id) if (source, kind) == ("deezer", "track") else None


def _extract(context, deezer=None, cache=None, **cfg):
    import core.metadata as metadata_pkg
    values = {"file_organization.collab_artist_mode": "first", **cfg}
    with patch("core.metadata.cache.get_metadata_cache", lambda: cache or _Cache()), \
            patch.object(S, "get_config_manager", return_value=Cfg(**values)), \
            patch.object(S, "credit_knowledge",
                         knowledge(is_artist=lambda n: False, is_act=lambda n: False)), \
            patch.object(S, "library_names", lambda *a, **k: {}), \
            patch.object(metadata_pkg, "get_deezer_client", lambda: deezer):
        return S.extract_source_metadata(context, context["artist"],
                                         {"is_album": True, "album_name": ALBUM,
                                          "track_number": 9, "disc_number": 1})


def _looked_up():
    from core.downloads.track_metadata_backfill import backfill_album_context_from_source
    album_ctx = _one_track_album()
    assert backfill_album_context_from_source(album_ctx, "deezer", lambda *_a: _real_album(),
                                              album_source="deezer")
    return album_ctx


# --- 1. the contributors upgrade -----------------------------------------------------

def test_a_single_song_from_search_gets_its_full_credit():
    # a search hit says its source under "provider", which the import's own
    # source never read: no upgrade ran
    deezer = _Deezer()
    meta = _extract(_context(_one_track_album()), deezer)
    assert deezer.asked == [TRACK]
    assert meta["_artists_list"] == ["Lea Salonga", "Brad Kane"]


def test_a_song_another_source_matched_asks_the_deezer_track_it_downloaded():
    deezer = _Deezer()
    search = {"title": "A Whole New World", "artist": "Lea Salonga",
              "_source_metadata": {"source": "deezer", "track_id": TRACK, "artist_id": "1"}}
    meta = _extract(_context(_one_track_album(), track_source="spotify", original_search=search), deezer)
    assert meta["_artists_list"] == ["Lea Salonga", "Brad Kane"]


def test_a_downloaded_track_crediting_someone_else_is_not_used():
    deezer = _Deezer(("Peabo Bryson", "Regina Belle"))
    search = {"title": "A Whole New World", "artist": "Peabo Bryson",
              "_source_metadata": {"source": "deezer", "track_id": "999", "artist_id": "2"}}
    meta = _extract(_context(_one_track_album(), track_source="spotify", original_search=search), deezer)
    assert meta["_artists_list"] == ["Lea Salonga"]


# --- 2. the album's genres reach GENRE --------------------------------------------------

def test_the_soundtracks_genre_not_the_singers():
    meta = _extract(_context(_looked_up()), _Deezer())
    assert meta["genre"] == "Soundtrack"
    assert meta["album_artist"] == "Various Artists"
    assert meta["total_tracks"] == 21


def test_an_artists_own_album_keeps_the_artists_genres():
    own = {"id": "2", "name": "Her Album", "release_date": "2000-01-01", "total_tracks": 12,
           "album_type": "album", "genres": ["Broadway"], "artists": [{"name": "Lea Salonga"}]}
    meta = _extract(_context(own), _Deezer(("Lea Salonga",)))
    assert meta["genre"] == "Pop, Contemporary R&B"


def test_the_genre_is_written_to_the_file(tmp_path):
    pytest.importorskip("mutagen")
    import mutagen

    import core.metadata.enrichment as enrichment
    meta = _extract(_context(_looked_up()), _Deezer())
    path = tmp_path / "09.flac"
    shutil.copy(Path(__file__).resolve().parent.parent / "fixtures" / "audio" / "silence.flac", path)
    with patch.object(enrichment, "get_config_manager", return_value=Cfg()), \
            patch.object(enrichment, "extract_source_metadata", side_effect=lambda *a, **k: dict(meta)), \
            patch.object(enrichment, "embed_source_ids", side_effect=lambda *a, **k: None), \
            patch.object(enrichment, "verify_metadata_written", return_value=True), \
            patch.object(enrichment, "embed_album_art_metadata", return_value=False):
        assert enrichment.enhance_file_metadata(str(path), context={}, artist={"name": "Lea Salonga"},
                                                album_info={})
    audio = mutagen.File(str(path))
    assert audio.get("genre") == ["Soundtrack"]
    assert audio.get("albumartist") == ["Various Artists"]


# --- 3. the #2259 release check and a Various Artists release ------------------------------

def test_a_various_artists_release_fixes_a_leaked_album_artist():
    with patch("core.imports.compilation._detect_enabled", lambda: True):
        assert S.release_album_artist("Lea Salonga", "Lea Salonga", "Various Artists",
                                      {"various artists"}) == "Various Artists"
        # the album artist the source chose on purpose stays
        assert S.release_album_artist("Alan Menken", "Lea Salonga", "Various Artists",
                                      {"various artists"}) is None
        # #2259's own case is unchanged
        assert S.release_album_artist("DJ Evol", "DJ Evol", "12th Planet", {"12th planet"}) == "12th Planet"
    with patch("core.imports.compilation._detect_enabled", lambda: False):
        assert S.release_album_artist("Lea Salonga", "Lea Salonga", "Various Artists",
                                      {"various artists"}) is None


# --- review: a picked release wins on an ordinary album ------------------------------

def _reference_meta(artists, album):
    return {"title": "x", "artist": "; ".join(artists), "_artists_list": list(artists),
            "album_artist": artists[0], "album": album, "track_number": 1, "disc_number": 1}


def test_the_librarys_name_for_the_artist_wins_on_an_ordinary_album():
    # library "mgk" (the same artist, another name), import "Machine Gun Kelly"
    meta = _reference_meta(["Machine Gun Kelly"], "Tickets to My Downfall")
    S._apply_metadata_reference(meta, {"track_artist": "mgk", "artist_name": "mgk",
                                       "album_title": "Tickets to My Downfall", "_album_type": "album"})
    assert meta["_artists_list"] == ["mgk"]
    assert meta["artist"] == "mgk"
    assert meta["album_artist"] == "mgk"


def test_a_release_the_person_picked_beats_a_bad_match():
    meta = _reference_meta(["Kidz Bop Kids"], "1989")
    S._apply_metadata_reference(meta, {"track_artist": "Taylor Swift", "artist_name": "Taylor Swift",
                                       "album_title": "1989", "_album_type": "album"})
    assert meta["_artists_list"] == ["Taylor Swift"]
    assert meta["artist"] == "Taylor Swift"


@pytest.mark.parametrize("reference", [
    {"album_title": "The Little Mermaid (Original Motion Picture Soundtrack)"},
    {"album_title": "The Little Mermaid", "_album_type": "soundtrack"},
    {"album_title": "Disney Hits", "_album_type": "compilation"},
])
def test_a_soundtracks_song_keeps_its_own_singer(reference):
    meta = _reference_meta(["Jodi Benson", "Disney"], reference["album_title"])
    S._apply_metadata_reference(meta, {"track_artist": "Alan Menken", "artist_name": "Alan Menken",
                                       **reference})
    assert meta["_artists_list"] == ["Jodi Benson", "Disney"]
    assert meta["album_artist"] == "Alan Menken"


@pytest.mark.parametrize("title", ["Made in Ost", "Ost & Kjex", "Soundtrack to Your Escape",
                                   "Music from The Elder"])
def test_an_ordinary_albums_title_is_no_soundtrack(title):
    meta = _reference_meta(["Kidz Bop Kids"], title)
    S._apply_metadata_reference(meta, {"track_artist": "Some Band", "artist_name": "Some Band",
                                       "album_title": title, "_album_type": "album"})
    assert meta["_artists_list"] == ["Some Band"]


@pytest.mark.parametrize("title", ["Frozen OST", "Akira O.S.T.", "Dune (Soundtrack)",
                                   "Hamilton (Original Broadway Cast Recording)"])
def test_a_soundtracks_title_says_so(title):
    assert S._reference_is_soundtrack({"artist_name": "X", "album_title": title}, {})


# --- review: the deezer lookup ----------------------------------------------------------

def test_a_cached_track_answer_is_used_without_asking_deezer():
    deezer = _Deezer()
    cache = _Cache({TRACK: {"id": int(TRACK), "title": "A Whole New World (Soundtrack Version)",
                            "artist": {"name": "Lea Salonga"},
                            "contributors": [{"id": 1, "name": "Lea Salonga"},
                                             {"id": 2, "name": "Brad Kane"}]}})
    meta = _extract(_context(_one_track_album()), deezer, cache=cache)
    assert deezer.asked == []
    assert meta["_artists_list"] == ["Lea Salonga", "Brad Kane"]


def test_a_cached_answer_without_contributors_still_asks():
    deezer = _Deezer()
    cache = _Cache({TRACK: {"id": int(TRACK), "title": "A Whole New World", "track_position": 9}})
    _extract(_context(_one_track_album()), deezer, cache=cache)
    assert deezer.asked == [TRACK]


def test_the_track_fetch_waits_for_the_shared_deezer_budget():
    from core.deezer_client import DeezerClient
    client = DeezerClient.__new__(DeezerClient)
    order = []
    client._api_get = lambda endpoint, **k: order.append(endpoint) or {"id": 1, "title": "t"}
    with patch("core.deezer_throttle.wait_for_slot", lambda *a, **k: order.append("slot") or True), \
            patch("core.deezer_client.outage_blocked", lambda *_a: False):
        client._fetch_track_raw("13796242")
    assert order == ["slot", "track/13796242"]


def test_the_same_singers_other_song_lends_no_guests():
    # the deezer download the file came from is the singer's other song
    deezer = _Deezer(("Lea Salonga", "Simon Bowman"), title="The Last Night of the World")
    search = {"title": "A Whole New World", "artist": "Lea Salonga",
              "_source_metadata": {"source": "deezer", "track_id": "555", "artist_id": "1"}}
    meta = _extract(_context(_one_track_album(), track_source="spotify", original_search=search), deezer)
    assert meta["_artists_list"] == ["Lea Salonga"]


# --- review: a various artists credit and the compilation setting -------------------------

def test_a_single_song_keeps_its_album_artist_with_compilation_detection_off():
    from core.downloads.track_metadata_backfill import backfill_album_context_from_source
    album_ctx = _one_track_album()
    with patch("core.imports.compilation._detect_enabled", lambda: False):
        backfill_album_context_from_source(album_ctx, "deezer", lambda *_a: _real_album(),
                                           album_source="deezer")
    assert album_ctx["artists"] == [{"name": "Lea Salonga"}]
    assert album_ctx["total_tracks"] == 21
    with patch("core.imports.compilation._detect_enabled", lambda: True):
        album_ctx = _one_track_album()
        backfill_album_context_from_source(album_ctx, "deezer", lambda *_a: _real_album(),
                                           album_source="deezer")
    assert album_ctx["artists"] == [{"name": "Various Artists", "id": "5080"}]
