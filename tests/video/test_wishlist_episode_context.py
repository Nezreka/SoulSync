"""an episode wished through a request (the app's "get it" on a profile that
downloads straight away) landed with only its numbers: no show poster, no
title, no air date. every wish now carries the same context, and the
wishlist's art backfill repairs the rows that already landed bare."""
import pytest

from core.video import episode_context as EC

SEASON = {"poster_url": "/s3.jpg", "episodes": [
    {"episode_number": 21, "title": "Snow Job", "overview": "o21", "air_date": "2003-01-03", "still_url": "/e21.jpg"},
    {"episode_number": 22, "title": "Stevens Manor", "overview": "o22", "air_date": "2003-01-10", "still_url": "/e22.jpg"},
]}


class _Eng:
    def __init__(self, fail=False):
        self.season_calls = []
        self.fail = fail

    def tmdb_season(self, tmdb_id, sn):
        self.season_calls.append(sn)
        if self.fail:
            raise RuntimeError("tmdb down")
        return SEASON

    def tmdb_detail(self, kind, tmdb_id):
        if self.fail:
            raise RuntimeError("tmdb down")
        return {"poster_url": "/show.jpg"}


def test_an_episode_gets_its_title_still_and_season_art():
    eng = _Eng()
    out = EC.fill_episode_context(1, [{"season_number": 3, "episode_number": 21},
                                      {"season_number": 3, "episode_number": 22}], engine=lambda: eng)
    assert out[0]["title"] == "Snow Job" and out[0]["air_date"] == "2003-01-03"
    assert out[0]["still_url"] == "/e21.jpg" and out[0]["season_poster_url"] == "/s3.jpg"
    assert out[1]["title"] == "Stevens Manor"
    assert eng.season_calls == [3]                    # one fetch per season


def test_what_a_caller_already_knows_is_kept():
    out = EC.fill_episode_context(1, [{"season_number": 3, "episode_number": 21, "title": "Mine"}],
                                  engine=lambda: _Eng())
    assert out[0]["title"] == "Mine" and out[0]["still_url"] == "/e21.jpg"


def test_tmdb_down_is_less_on_the_card_not_a_failure():
    eps = [{"season_number": 3, "episode_number": 21}]
    assert EC.fill_episode_context(1, eps, engine=lambda: _Eng(fail=True)) == eps
    assert EC.show_poster(1, engine=lambda: _Eng(fail=True)) is None
    assert EC.show_poster(1, engine=lambda: _Eng()) == "/show.jpg"


def test_a_straight_get_from_the_app_lands_with_context(monkeypatch):
    """the request route's straight get (no poster from the app) wishes a full card"""
    import api.video.requests as R
    monkeypatch.setattr(EC, "_engine", lambda: _Eng())
    seen = {}

    class _DB:
        def add_episodes_to_wishlist(self, tmdb_id, title, eps, poster_url=None, profile_id=1, **kw):
            seen.update(title=title, eps=eps, poster=poster_url)
            return 1

        def wishlist_has_episode(self, *a, **k):
            return True

    req = {"kind": "episode", "tmdb_id": 4545, "title": "Even Stevens S03E22", "poster_url": None,
           "season_number": 3, "episode_number": 22}
    ok, wished = R._land(_DB(), req, [1], {})
    assert ok and wished == 1
    assert seen["title"] == "Even Stevens"
    assert seen["poster"] == "/show.jpg"
    assert seen["eps"][0]["title"] == "Stevens Manor" and seen["eps"][0]["still_url"] == "/e22.jpg"


@pytest.fixture
def vdb(tmp_path):
    from database.video_database import VideoDatabase
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def test_rows_that_landed_bare_are_repaired(vdb):
    vdb.add_episodes_to_wishlist(4545, "Even Stevens", [{"season_number": 3, "episode_number": 22}])
    assert {"tmdb_id": 4545, "season_number": 3} in vdb.wishlist_art_backfill_targets()
    assert vdb.wishlist_shows_missing_poster() == [4545]
    assert vdb.set_wishlist_show_poster(4545, "/show.jpg") == 1
    assert vdb.set_wishlist_episode_details(4545, 3, 22, title="Stevens Manor", air_date="2003-01-10")
    assert vdb.wishlist_shows_missing_poster() == []
    # filled only where blank: a second pass changes nothing
    assert not vdb.set_wishlist_episode_details(4545, 3, 22, title="Other", air_date="1999-01-01")
    assert vdb.set_wishlist_show_poster(4545, "/other.jpg") == 0


class _OwnedEng(_Eng):
    """a show in the library: TMDB detail answers with a redirect to it"""

    def __init__(self, redirect):
        super().__init__()
        self.redirect = redirect

    def tmdb_detail(self, kind, tmdb_id):
        return {"redirect": self.redirect}


def test_a_show_you_own_part_of_gets_its_library_poster():
    """Dec 5: missing episodes of Adam Ruins Everything (library show 52),
    wished from the player, all landed with an initials circle: the redirect
    to the library title read as 'no poster'. the manager stores this url"""
    eng = _OwnedEng({"source": "library", "kind": "show", "id": 52})
    assert EC.show_poster(64537, engine=lambda: eng) == "/api/video/poster/show/52"


def test_a_redirect_that_names_no_library_title_is_still_no_poster():
    assert EC.show_poster(1, engine=lambda: _OwnedEng({"source": "elsewhere", "id": 9})) is None
    assert EC.show_poster(1, engine=lambda: _OwnedEng({"source": "library"})) is None


def test_the_player_get_for_an_owned_show_lands_with_the_library_poster(monkeypatch):
    import api.video.requests as R

    class _Both(_OwnedEng):
        def tmdb_season(self, tmdb_id, sn):
            return SEASON

    monkeypatch.setattr(EC, "_engine", lambda: _Both({"source": "library", "kind": "show", "id": 52}))
    seen = {}

    class _DB:
        def add_episodes_to_wishlist(self, tmdb_id, title, eps, poster_url=None, profile_id=1, **kw):
            seen.update(poster=poster_url, eps=eps)
            return 1

        def wishlist_has_episode(self, *a, **k):
            return True

    req = {"kind": "episode", "tmdb_id": 64537, "title": "Adam Ruins Everything S03E22",
           "poster_url": None, "season_number": 3, "episode_number": 22}
    ok, _w = R._land(_DB(), req, [1], {})
    assert ok and seen["poster"] == "/api/video/poster/show/52"
    assert seen["eps"][0]["still_url"] == "/e22.jpg"
