"""#2645: deleting a title puts it on the not-interested list, and that list
hid it from search too, so a show deleted from the library could never be
found again. a search finds it (marked), browse rails still hide it, and
wishing it takes it off the list."""

from __future__ import annotations

import pytest

import core.video.enrichment.engine as eng_mod
from database.video_database import VideoDatabase


class _Client:
    def search(self, q):
        return [{"kind": "show", "tmdb_id": 95479, "title": "Jujutsu Kaisen"},
                {"kind": "show", "tmdb_id": 1, "title": "Other"}]


class _Worker:
    enabled = True
    client = _Client()


@pytest.fixture()
def engine(tmp_path):
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    eng = eng_mod.VideoEnrichmentEngine(db, {})
    eng.workers = {"tmdb": _Worker()}
    db.add_ignored("show", 95479, title="Jujutsu Kaisen")
    return eng


def test_a_deleted_show_is_still_found_by_search(engine):
    out = engine.search("jujutsu")
    jjk = next(r for r in out if r["tmdb_id"] == 95479)
    assert jjk["not_interested"] is True
    assert "not_interested" not in next(r for r in out if r["tmdb_id"] == 1)


def test_browse_rails_still_hide_it(engine):
    out = engine._stamp_owned([{"kind": "show", "tmdb_id": 95479}, {"kind": "show", "tmdb_id": 1}])
    assert [r["tmdb_id"] for r in out] == [1]


def test_wishing_it_again_takes_it_off_the_list(engine):
    from api.video.wishlist import _wanted_again
    _wanted_again(engine.db, "show", 95479)
    assert "show:95479" not in engine.db.ignored_keys()
