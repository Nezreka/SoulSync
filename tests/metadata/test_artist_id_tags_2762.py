"""#2762: a provider artist-id tag names the artist the file names beside it.

The Mulan soundtrack's songs were tagged ARTIST "Lea Salonga, Beth Fowler,
..." with DEEZER_ARTIST_ID 159582732, the track's main artist on Deezer,
"Mulan - Cast". Anything reading the file back paired her with the cast's id.
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from core.metadata import source as S

CAST = "159582732"
LEA = "5476"
DONNY = "1188"
MGK = "1135797"


def _metadata(artist, artists=None, album_artist=None, **extra):
    return {"artist": artist, "_artists_list": list(artists or [artist]),
            "album_artist": album_artist or (artists or [artist])[0], **extra}


def _pp(tags, names=None, choices=None):
    pp = S._blank_post_process_state()
    pp["id_tags"] = dict(tags)
    if names:
        pp["id_tag_names"] = dict(names)
    if choices:
        pp["id_tag_choices"] = dict(choices)
    return pp


MULAN_CREDITS = ["Lea Salonga", "Beth Fowler", "Marnie Nixon", "Chorus - Mulan", "Disney"]


# --- the writer ------------------------------------------------------------------

def test_the_casts_id_is_not_written_beside_the_singers():
    pp = _pp({"DEEZER_TRACK_ID": "145514962", "DEEZER_ARTIST_ID": CAST},
             names={"DEEZER_ARTIST_ID": "Mulan - Cast"})
    meta = _metadata(", ".join(MULAN_CREDITS), MULAN_CREDITS, album_artist="Lea Salonga")
    assert S.drop_misfit_artist_id_tags(pp, meta, {}) == ["DEEZER_ARTIST_ID"]
    assert pp["id_tags"] == {"DEEZER_TRACK_ID": "145514962"}


def test_the_credited_artists_own_id_takes_its_place():
    pp = _pp({"DEEZER_ARTIST_ID": CAST}, names={"DEEZER_ARTIST_ID": "Mulan - Cast"},
             choices={"DEEZER_ARTIST_ID": [(LEA, "Lea Salonga"), ("77", "Beth Fowler"),
                                           (CAST, "Mulan - Cast")]})
    S.drop_misfit_artist_id_tags(pp, _metadata("Lea Salonga, Beth Fowler", MULAN_CREDITS[:2]), {})
    assert pp["id_tags"] == {"DEEZER_ARTIST_ID": LEA}


def test_a_pairing_the_download_carries_is_enough():
    # no name from the source lookup: the deezer result the user picked says
    # whose id it is (the provenance path wrote it from there)
    context = {"original_search_result": {
        "artist": "Mulan - Cast", "title": "I'll Make a Man Out of You",
        "_source_metadata": {"source": "deezer", "track_id": "1", "artist_id": CAST}}}
    pp = _pp({"DEEZER_ARTIST_ID": CAST})
    S.drop_misfit_artist_id_tags(pp, _metadata("Donny Osmond"), context)
    assert "DEEZER_ARTIST_ID" not in pp["id_tags"]


def test_a_single_artists_own_id_is_written():
    pp = _pp({"DEEZER_ARTIST_ID": LEA, "TIDAL_ARTIST_ID": "td-lea"},
             names={"DEEZER_ARTIST_ID": "Lea Salonga", "TIDAL_ARTIST_ID": "Léa Salonga"})
    context = {"original_search_result": {"artist": "Lea Salonga",
                                          "_source_metadata": {"source": "deezer", "artist_id": LEA}}}
    assert S.drop_misfit_artist_id_tags(pp, _metadata("Lea Salonga"), context) == []
    assert pp["id_tags"] == {"DEEZER_ARTIST_ID": LEA, "TIDAL_ARTIST_ID": "td-lea"}


def test_the_librarys_spelling_keeps_the_id():
    # #2165: the tag says "mgk", deezer says "Machine Gun Kelly"
    pp = _pp({"DEEZER_ARTIST_ID": MGK}, names={"DEEZER_ARTIST_ID": "Machine Gun Kelly"})
    meta = _metadata("mgk", _library_names={"machine gun kelly": "mgk"})
    assert S.drop_misfit_artist_id_tags(pp, meta, {}) == []
    assert pp["id_tags"] == {"DEEZER_ARTIST_ID": MGK}


def test_a_duo_listed_as_one_artist_keeps_its_id():
    pp = _pp({"DEEZER_ARTIST_ID": "dz-duo"}, names={"DEEZER_ARTIST_ID": "Simon & Garfunkel"})
    assert S.drop_misfit_artist_id_tags(
        pp, _metadata("Simon, Garfunkel", ["Simon", "Garfunkel"]), {}) == []


class _Deezer:
    """a deezer client: the downloaded track is the cast's on deezer, sung
    by Lea Salonga and others"""

    def get_track_details(self, track_id):
        return {"raw_data": {"artist": {"id": int(CAST), "name": "Mulan - Cast"},
                             "contributors": [{"id": int(LEA), "name": "Lea Salonga"},
                                              {"id": 77, "name": "Beth Fowler"}]},
                "album": {"release_date": "1998-06-02"}}


def test_the_deezer_writer_says_whose_id_it_wrote():
    pp = S._blank_post_process_state()
    cfg = SimpleNamespace(get=lambda key, default=None: default)
    runtime = SimpleNamespace(deezer_worker=SimpleNamespace(client=_Deezer()))
    S._process_deezer_source(pp, _metadata("Lea Salonga"), cfg, runtime, "Honor To Us All",
                             "Lea Salonga", provenance={"source": "deezer", "track_id": "145514962",
                                                        "artist_id": CAST})
    assert pp["id_tags"]["DEEZER_ARTIST_ID"] == CAST
    assert pp["id_tag_names"]["DEEZER_ARTIST_ID"] == "Mulan - Cast"
    S.drop_misfit_artist_id_tags(pp, _metadata("Lea Salonga, Beth Fowler",
                                               ["Lea Salonga", "Beth Fowler"]), {})
    assert pp["id_tags"]["DEEZER_ARTIST_ID"] == LEA


def test_the_import_tagger_checks_before_it_writes(monkeypatch):
    written = {}
    cfg = SimpleNamespace(get=lambda key, default=None: default)
    monkeypatch.setattr(S, "get_config_manager", lambda: cfg)
    monkeypatch.setattr(S, "get_mutagen_symbols", lambda: object())
    monkeypatch.setattr(S, "get_database", lambda: None)
    monkeypatch.setattr(S, "_process_metasync_depot_source", lambda *a, **k: None)
    monkeypatch.setattr("core.metadata.registry.is_jiosaavn_enabled", lambda: False)
    monkeypatch.setattr("core.metadata.registry.is_source_enabled", lambda name: False)

    def enrich(source_name, pp, *a, **k):
        if source_name == "deezer":
            pp["id_tags"]["DEEZER_ARTIST_ID"] = CAST
            pp["id_tag_names"] = {"DEEZER_ARTIST_ID": "Mulan - Cast"}

    monkeypatch.setattr(S, "_process_source_enrichment", enrich)
    monkeypatch.setattr(S, "_has_embedded_metadata_to_write", lambda *a: True)
    monkeypatch.setattr(S, "_write_embedded_metadata",
                        lambda audio, meta, pp, *a: written.update(pp["id_tags"]))
    S.embed_source_ids(object(), _metadata("Lea Salonga", ["Lea Salonga"],
                                           source="deezer", source_track_id="145514962"), {})
    assert written.get("DEEZER_TRACK_ID") == "145514962"
    assert "DEEZER_ARTIST_ID" not in written


# --- the reader --------------------------------------------------------------------

def _library():
    from core.library2.schema import ensure_library_v2_schema
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    ensure_library_v2_schema(conn)
    conn.execute("INSERT INTO lib2_artists(id, name, name_key) VALUES (1, 'Lea Salonga', 'lea salonga')")
    conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title) VALUES (1, 1, 'Songs and Story: Mulan')")
    conn.execute("INSERT INTO lib2_tracks(id, album_id, title) VALUES (1, 1, 'Honor To Us All')")
    conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES (1, 1, 'primary', 0)")
    conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES (1, '/m/honor.mp3', 1)")
    # the library's own record of who 159582732 and 5476 are
    conn.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, name, "
                 "source_artist_id) VALUES ('album', 9, 'deezer', 0, 'Mulan - Cast', ?)", (CAST,))
    conn.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, name, "
                 "source_artist_id) VALUES ('track', 9, 'deezer', 0, 'Lea Salonga', ?)", (LEA,))
    conn.commit()
    return conn


def _deezer_id(conn):
    from core.library2.worker_support import stored_provider_id
    return stored_provider_id(conn, "artist", 1, "deezer")


def test_a_file_tagged_with_the_casts_id_does_not_put_it_back_on_her():
    from core.library.embedded_id_reconcile import reconcile_library
    conn = _library()
    tags = {"/m/honor.mp3": {"artist": "Lea Salonga, Beth Fowler", "deezer_artist_id": CAST,
                             "deezer_track_id": "145514962"}}
    totals = reconcile_library(conn, tags.get)
    assert _deezer_id(conn) is None
    assert totals.conflicts == 1
    from core.library2.worker_support import stored_provider_id
    assert stored_provider_id(conn, "track", 1, "deezer") == "145514962"


def test_a_file_tagged_with_her_own_id_fills_it():
    from core.library.embedded_id_reconcile import reconcile_library
    conn = _library()
    reconcile_library(conn, {"/m/honor.mp3": {"artist": "Lea Salonga", "deezer_artist_id": LEA}}.get)
    assert _deezer_id(conn) == LEA


@pytest.mark.parametrize("unknown", ["999001"])
def test_an_id_the_library_has_no_name_for_still_fills(unknown):
    from core.library.embedded_id_reconcile import reconcile_library
    conn = _library()
    reconcile_library(conn, {"/m/honor.mp3": {"artist": "Lea Salonga", "deezer_artist_id": unknown}}.get)
    assert _deezer_id(conn) == unknown


def test_auto_import_keeps_a_search_results_id_only_for_its_own_artist():
    from core.auto_import_worker import _same_artist
    assert _same_artist("Lea Salonga", "Lea Salonga")
    assert _same_artist("Machine Gun Kelly", "Machine Gun Kelly")
    assert not _same_artist("Mulan - Cast", "Lea Salonga")
    assert not _same_artist("", "Lea Salonga")


def test_a_spelling_difference_keeps_the_id():
    # spotify says "P!nk", the tag deezer's "Pink": no proof it is anyone else
    pp = _pp({"SPOTIFY_ARTIST_ID": "sp-pink"}, names={"SPOTIFY_ARTIST_ID": "P!nk"})
    assert S.drop_misfit_artist_id_tags(pp, _metadata("Pink"), {}) == []
    pp = _pp({"DEEZER_ARTIST_ID": "dz-x"}, names={"DEEZER_ARTIST_ID": "Some Old Name"})
    assert S.drop_misfit_artist_id_tags(pp, _metadata("Their New Name"), {}) == []


def test_another_credited_artists_id_is_left_out():
    # the album artist's id beside a guest's song on their album
    pp = _pp({"DEEZER_ARTIST_ID": "dz-taylor"}, names={"DEEZER_ARTIST_ID": "Taylor Swift"})
    meta = _metadata("Ed Sheeran", album_artist="Taylor Swift")
    assert S.drop_misfit_artist_id_tags(pp, meta, {}) == ["DEEZER_ARTIST_ID"]


def test_mgk_holding_machine_gun_kellys_id_fills_from_a_file():
    from core.library.embedded_id_reconcile import reconcile_library
    conn = _library()
    conn.execute("UPDATE lib2_artists SET name='mgk', name_key='mgk' WHERE id=1")
    conn.execute("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, name, "
                 "source_artist_id) VALUES ('track', 8, 'deezer', 0, 'Machine Gun Kelly', ?)", (MGK,))
    conn.commit()
    reconcile_library(conn, {"/m/honor.mp3": {"artist": "mgk", "deezer_artist_id": MGK}}.get)
    assert _deezer_id(conn) == MGK


@pytest.mark.parametrize("id_name, credit", [
    ("Hank Williams", "Hank Williams Jr."),
    ("Lea Salonga", "Lea Salonga Tribute"),
])
def test_a_namesakes_or_tribute_acts_id_is_left_out(id_name, credit):
    pp = _pp({"DEEZER_ARTIST_ID": "dz-1"}, names={"DEEZER_ARTIST_ID": id_name})
    assert S.drop_misfit_artist_id_tags(pp, _metadata(credit), {}) == ["DEEZER_ARTIST_ID"]
    pp = _pp({"DEEZER_ARTIST_ID": "dz-1"}, names={"DEEZER_ARTIST_ID": credit})
    assert S.drop_misfit_artist_id_tags(pp, _metadata(credit), {}) == []
