"""#2388 (PfannkuchenWolf): the library reference cut a download to its
primary artist.

a download tied to a library track takes that track's row as a reference.
at import time the row only credits the primary artist (the guests are added
to the library later), so "MAN WITH A MISSION; TAKUMA" went into the file as
"MAN WITH A MISSION". and a full reference still wrote its joined credit as
one entry of the per-artist list.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import core.imports.library_names as names_mod
from core.metadata import source as src_module
from database.music_database import MusicDatabase
from tests.credit_knowledge_fakes import knowledge


@pytest.fixture()
def db(tmp_path, monkeypatch):
    db = MusicDatabase(database_path=str(tmp_path / "m.db"))
    monkeypatch.setattr(names_mod, "_get_db", lambda: db)
    names_mod.clear_cache()
    yield db
    names_mod.clear_cache()


def _context(reference):
    artists = [{"name": "MAN WITH A MISSION", "id": "dz-mwam"}, {"name": "TAKUMA", "id": "dz-tk"}]
    return {
        "artist": artists[0],
        "album": {"name": "database", "id": "alb", "release_date": "2013-06-26", "total_tracks": 1,
                  "total_discs": 1, "total_discs_declared": True, "album_type": "single",
                  "artists": [artists[0]]},
        "track_info": {"name": "database", "id": "t", "track_number": 1, "disc_number": 1,
                       "artists": artists},
        "original_search_result": {"title": "database", "clean_title": "database",
                                   "clean_album": "database", "clean_artist": "MAN WITH A MISSION",
                                   "artists": artists},
        "source": "deezer", "is_album_download": True,
        "_metadata_reference": reference,
    }


def _tags(context, **settings):
    import core.metadata as metadata_pkg
    values = {"metadata_enhancement.embed_album_art": False,
              "metadata_enhancement.tags.artist_separator": "; ", **settings}
    cfg = MagicMock()
    cfg.get.side_effect = lambda key, default=None: values.get(key, default)
    with patch.object(src_module, "get_config_manager", return_value=cfg), \
            patch.object(src_module, "credit_knowledge",
                         knowledge(is_artist=lambda n: False, is_act=lambda n: False)), \
            patch.object(metadata_pkg, "get_deezer_client", lambda: None):
        return src_module.extract_source_metadata(
            context, context["artist"], {"is_album": True, "album_name": "database",
                                         "track_number": 1, "disc_number": 1})


PRIMARY_ONLY = {"title": "database", "track_artist": "MAN WITH A MISSION",
                "artist_name": "MAN WITH A MISSION", "album_title": "database",
                "track_number": 1, "disc_number": 1, "track_count": 1}


def test_an_import_keeps_its_guests_when_the_library_row_names_only_the_primary(db):
    meta = _tags(_context(dict(PRIMARY_ONLY)))
    assert meta["artist"] == "MAN WITH A MISSION; TAKUMA"
    assert meta["_artists_list"] == ["MAN WITH A MISSION", "TAKUMA"]
    assert meta["album_artist"] == "MAN WITH A MISSION"


def test_feat_in_title_is_not_undone_by_the_reference(db):
    meta = _tags(_context(dict(PRIMARY_ONLY)), **{"metadata_enhancement.tags.feat_in_title": True})
    assert meta["artist"] == "MAN WITH A MISSION"
    assert meta["title"] == "database (feat. TAKUMA)"


def test_a_reference_naming_someone_else_still_wins():
    meta = {"title": "t", "artist": "A; B", "_artists_list": ["A", "B"],
            "track_number": 1, "disc_number": 1}
    src_module._apply_metadata_reference(meta, {"track_artist": "C", "artists_list": None})
    assert meta["artist"] == "C" and meta["_artists_list"] == ["C"]
    # one of the import's names plus a new one is not a subset either
    meta = {"title": "t", "artist": "A; B", "_artists_list": ["A", "B"],
            "track_number": 1, "disc_number": 1}
    src_module._apply_metadata_reference(
        meta, {"track_artist": "A; C", "artists_list": ["A", "C"]})
    assert meta["artist"] == "A; C" and meta["_artists_list"] == ["A", "C"]


def test_a_full_reference_writes_one_entry_per_artist():
    meta = {"title": "t", "artist": "A", "track_number": 1, "disc_number": 1}
    src_module._apply_metadata_reference(
        meta, {"track_artist": "A; B", "artists_list": ["A", "B"]})
    assert meta["artist"] == "A; B"
    assert meta["_artists_list"] == ["A", "B"]


def test_a_hand_set_artist_does_not_get_its_guest_back():
    # the user took TAKUMA off by hand: a re-download keeps their edit
    meta = {"title": "t", "artist": "A; B", "_artists_list": ["A", "B"],
            "track_number": 1, "disc_number": 1}
    src_module._apply_metadata_reference(
        meta, {"track_artist": "A", "artists_list": ["A"],
               "_manual_fields": {"track_artist": "A; B"}})
    assert meta["artist"] == "A" and meta["_artists_list"] == ["A"]
