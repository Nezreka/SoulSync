"""#2644: an episode (or movie) the library already has at its cutoff comes
off the wishlist when the drain sees it. a file the media server found never
went through a download's own clean-up, so it sat on the wishlist reading
Wanted. a profile whose cutoff is higher keeps its row."""

from __future__ import annotations

import pytest

import core.video.quality_profile as qp
from core.automation.handlers import video_process_wishlist as vpw
from core.video.quality_eval import resolution_rank
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _ep(owned="1080p"):
    return {"show_tmdb_id": 45790, "season_number": 6, "episode_number": 3, "owned": 1,
            "owned_resolutions": owned}


def _wish(db, profile_id=1):
    db.add_episodes_to_wishlist(45790, "JoJo's Bizarre Adventure",
                                [{"season_number": 6, "episode_number": 3}], profile_id=profile_id)


def _cutoff(monkeypatch, cut):
    monkeypatch.setattr(qp, "profile_by_id", lambda db, pid, kind=None: {"cutoff_resolution": cut})


def test_annotate_hands_back_the_ones_already_at_cutoff():
    done = []
    out = vpw.annotate_upgrades([_ep("1080p"), _ep("720p")], cutoff_rank=resolution_rank("1080p"),
                                done=done)
    assert [i["owned_resolutions"] for i in out] == ["720p"]       # still chasing a better one
    assert [i["owned_resolutions"] for i in done] == ["1080p"]


def test_an_episode_owned_at_cutoff_leaves_the_wishlist(db, monkeypatch):
    _wish(db)
    _cutoff(monkeypatch, "1080p")
    assert vpw.clear_finished_wishes(db, [_ep("1080p")], "episode") == 1
    assert not db.wishlist_has_episode(45790, 6, 3)


def test_a_profile_with_a_higher_cutoff_keeps_its_row(db, monkeypatch):
    _wish(db)
    _cutoff(monkeypatch, "2160p")
    vpw.clear_finished_wishes(db, [_ep("1080p")], "episode")
    assert db.wishlist_has_episode(45790, 6, 3)


def test_an_unreadable_quality_is_left_alone(db, monkeypatch):
    _wish(db)
    _cutoff(monkeypatch, "1080p")
    assert vpw.clear_finished_wishes(db, [_ep("")], "episode") == 0
    assert db.wishlist_has_episode(45790, 6, 3)
