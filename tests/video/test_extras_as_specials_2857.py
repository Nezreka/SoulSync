"""#2857: a pack's bonus files that are the show's specials.

an extra whose name is a special's title goes in as that special on import,
and the show page can file any extra as a special by hand.
"""

from __future__ import annotations

import pytest

from core.video import extras
from core.video import release_rank as R

SPECIALS = [{"episode_number": 1, "title": "Gold Fever"},
            {"episode_number": 2, "title": "The Dirt"},
            {"episode_number": 3, "title": "Special 3"},
            {"episode_number": 4, "title": "Pilot"}]


@pytest.mark.parametrize("name,want", [
    ("Gold Fever.mkv", 1),
    ("Gold Rush - Gold Fever.1080p.WEB-DL.x264.mkv", 1),
    ("Gold Rush - The Dirt - Gold Fever.mkv", 1),
    ("[Group] The Dirt (2012).mkv", 2),
    ("Behind the Gold Fever Scenes.mkv", None),   # the title in the middle is not the title
    ("Special 3.mkv", None),                       # a numbered placeholder title is no title
    ("Pilot.mkv", None),
    ("Trailer.mkv", None),
])
def test_an_extra_is_the_special_its_name_is(name, want):
    assert extras.special_for(name, SPECIALS, "Gold Rush") == want


def test_two_specials_that_fit_is_a_guess():
    twins = [{"episode_number": 1, "title": "Gold Fever"}, {"episode_number": 9, "title": "Gold Fever"}]
    assert extras.special_for("Gold Fever.mkv", twins) is None


def test_the_page_gets_the_guess_and_no_paths():
    found = [{"key": "k", "kind": "Other", "name": "Gold Fever", "filename": "Gold Fever.mkv",
              "path": "/tv/Gold Rush/Extras/Gold Fever.mkv", "size_bytes": 1}]
    out = extras.public(extras.with_special_guesses(found, SPECIALS, "Gold Rush"))
    assert out == [{"key": "k", "kind": "Other", "name": "Gold Fever", "filename": "Gold Fever.mkv",
                    "size_bytes": 1, "special": 1}]


class _DB:
    def __init__(self, tmp_path, has_file=0, tmdb=34634):
        import sqlite3
        self.path = str(tmp_path / "v.db")
        c = sqlite3.connect(self.path)
        c.execute("CREATE TABLE episodes (show_id, season_number, episode_number, has_file, title)")
        c.execute("INSERT INTO episodes VALUES (7, 0, 1, ?, 'Gold Fever')", (has_file,))
        c.commit()
        c.close()
        self.tmdb = tmdb

    def _get_connection(self):
        import sqlite3
        return sqlite3.connect(self.path)

    def title_identity(self, kind, item_id):
        return {"id": item_id, "title": "Gold Rush", "year": 2010, "tmdb_id": self.tmdb}


def _filing(monkeypatch, tmp_path, db, extra_path):
    monkeypatch.setattr(extras, "find", lambda _db, kind, sid, key: (
        {"path": str(extra_path), "size_bytes": 5} if key == "k" else None))
    import core.video.locate_file as lf
    monkeypatch.setattr(lf, "_target_dir", lambda _db, ident, lib: str(tmp_path / "tv"))
    ran = []
    out = extras.file_as_special(db, 7, "k", 1, spawn=lambda fn: fn(),
                                 run=lambda _db, entry, ident: ran.append((entry, ident)) or {"status": "ok"})
    return out, ran


def test_filing_an_extra_runs_it_through_the_importer_as_the_special(monkeypatch, tmp_path):
    f = tmp_path / "Gold Fever.mkv"
    f.write_bytes(b"x")
    out, ran = _filing(monkeypatch, tmp_path, _DB(tmp_path), f)
    assert out["status"] == "importing" and out["episode"] == 1
    entry, ident = ran[0]
    assert entry["path"] == str(f)
    assert (ident["season"], ident["episode"], ident["transfer"], ident["tmdb_id"]) == (0, 1, "move", 34634)


@pytest.mark.parametrize("db_kw,key,episode,why", [
    ({"has_file": 1}, "k", 1, "already have"),
    ({"tmdb": None}, "k", 1, "no TMDB match"),
    ({}, "k", 5, "isn't in the show's list"),
    ({}, "gone", 1, "isn't in the show's folder"),
    ({}, "k", "x", "Pick the special"),
])
def test_filing_refuses_what_it_cannot_do(monkeypatch, tmp_path, db_kw, key, episode, why):
    db = _DB(tmp_path, **db_kw)
    monkeypatch.setattr(extras, "find", lambda *_a: None if key == "gone" else {"path": "/x.mkv"})
    with pytest.raises(extras.SpecialError, match=why):
        extras.file_as_special(db, 7, key, episode, spawn=lambda fn: None)


def test_the_route_is_the_admins():
    from api.video.access import ADMIN_WRITE_SUFFIXES
    assert any("/api/video/detail/show/1/extras/k/special".endswith(s) for s in ADMIN_WRITE_SUFFIXES)


# ── #2858: Prowlarr's indexer priority ranks equal releases ─────────────────

def test_the_preferred_indexer_wins_a_tie_and_nothing_above_it():
    verdict = {"accepted": True, "parts": {"quality": 10, "formats": 0, "tiebreak": 0}}
    better = {"accepted": True, "parts": {"quality": 11, "formats": 0, "tiebreak": 0}}
    first = {"rank": R.rank_values(verdict, avail=5, indexer_priority=1)}
    later = {"rank": R.rank_values(verdict, avail=500, indexer_priority=40)}
    quality = {"rank": R.rank_values(better, avail=0, indexer_priority=50)}
    assert R.sort_ranked([later, first, quality]) == [quality, first, later]


def test_no_indexer_sits_on_the_default():
    assert R.indexer_points(None) == R.indexer_points(25) == R.indexer_points("junk")
    assert R.indexer_line(25) is None and R.indexer_line(None) is None
    # an order, not points: the score and the tie-break total don't move
    assert R.indexer_line(5) == {"group": "indexer", "label": "Prowlarr priority 5", "points": 0}
    assert R.indexer_points(5) > R.indexer_points(25) > R.indexer_points(45)
