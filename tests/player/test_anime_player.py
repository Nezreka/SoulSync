"""anime in the player (PR 3, A-D10 / A-D16): anime alone opens the player's
video side, and an anime title is held to the anime rows wherever the player
checks one -- playing an episode, its info sheet, a download, the catalog the
home rows and the guide are built from."""

from __future__ import annotations

import pytest

from api.video.kids import VideoCap
from tests.video.test_anime_permissions_reach import env  # noqa: F401 - the shared library fixture

TV_OFF = VideoCap(None, None, ("show",), anime=None)
ANIME_OFF = VideoCap(None, None, ("anime",), anime=None)


def test_the_player_side_opens_with_anime_alone():
    from api.player import NOTE_PERMISSIONS
    from core.connect.pick import _PLAYER_SECTIONS
    from core.player.playable import KINDS
    from core.player.presence import KIND_PERMISSIONS
    assert "anime.access" in KINDS["episode"].permissions and "tv.access" in KINDS["episode"].permissions
    assert all("anime.access" in KINDS[k].permissions for k in ("youtube", "home", "commercial"))
    assert "anime.access" in KIND_PERMISSIONS["episode"] and "anime.access" in KIND_PERMISSIONS["home"]
    assert NOTE_PERMISSIONS["show"] == ("tv.access", "anime.access") == NOTE_PERMISSIONS["season"]
    assert "anime.access" in _PLAYER_SECTIONS


def test_the_play_buttons_and_pasted_links_open_with_anime_alone():
    """routes upstream added after this PR was first built (#2525's play
    buttons, the pasted-link resolver) let an anime-only profile in too"""
    from api.links import VIEWER_SECTIONS
    from api.player import playable_titles
    from core.permissions import ACCESS_ATTR
    assert getattr(playable_titles, ACCESS_ATTR) == ("perm_any", ("movies.access", "tv.access", "anime.access"))
    assert "anime.access" in VIEWER_SECTIONS


def test_the_catalog_holds_each_show_to_its_own_kind():
    from api.player import shape_video_catalog
    raw = {"shows": [[1, "Frieren", 2023, "", "TV-PG", 8, [], "", 1, 1, 1, [], 209867, None],
                     [2, "Severance", 2022, "", "TV-MA", 8, [], "", 1, 1, 1, [], 95396, None]],
           "recent_episodes": [{"id": 10, "show_id": 1, "content_rating": "TV-PG"},
                               {"id": 20, "show_id": 2, "content_rating": "TV-MA"}]}
    out = shape_video_catalog(raw, False, True, False, TV_OFF, frozenset({1}))
    assert [s[1] for s in out["shows"]] == ["Frieren"]
    assert [e["id"] for e in out["recent_episodes"]] == [10]
    out = shape_video_catalog(raw, False, True, False, ANIME_OFF, frozenset({1}))
    assert [s[1] for s in out["shows"]] == ["Severance"]
    young_anime = VideoCap(None, None, (), anime=10)
    out = shape_video_catalog(raw, False, True, False, young_anime, frozenset({1}))
    assert [s[1] for s in out["shows"]] == ["Frieren", "Severance"]


@pytest.fixture
def capped(env, monkeypatch):  # noqa: F811 - the fixture imported above
    import api.video.kids as kids
    _client, db, _as_member, ids = env
    box = {"cap": None}
    monkeypatch.setattr(kids, "video_cap", lambda: box["cap"])
    return db, ids, box


def test_an_episode_plays_by_its_show_kind(capped):
    from core.player.playable import Refused
    from core.player.sources import video
    _db, ids, box = capped

    def refusal(title):
        try:
            video.locate("episode", str(ids[title]["episode"]))
        except Refused as e:
            return e.code
        return None

    box["cap"] = TV_OFF
    assert refusal("Severance") == "not_allowed"
    assert refusal("Frieren") != "not_allowed"            # past the check: the file is what's missing
    box["cap"] = ANIME_OFF
    assert refusal("Frieren") == "not_allowed"
    assert refusal("Severance") != "not_allowed"
    box["cap"] = VideoCap(None, None, (), anime=10)       # an anime age of its own
    assert refusal("Dandadan") == "restricted"


def test_the_info_sheet_and_a_download_hold_anime_to_its_rows(capped):
    from core.player import item_info, offline_catalog
    from core.player.playable import Refused
    db, ids, box = capped
    box["cap"] = TV_OFF
    item_info._video_allowed(db, "show", "TV-PG", ids["Frieren"]["show"])
    with pytest.raises(Refused) as no:
        item_info._video_allowed(db, "show", "TV-MA", ids["Severance"]["show"])
    assert no.value.code == "not_allowed"
    assert offline_catalog._show_header(ids["Frieren"]["show"])["title"] == "Frieren"
    with pytest.raises(Refused):
        offline_catalog._show_header(ids["Severance"]["show"])
    conn = db._get_connection()
    try:
        rows = offline_catalog._episode_rows(conn, "1 = 1", [])
    finally:
        conn.close()
    kept = offline_catalog._episodes_from(rows, TV_OFF)
    assert {e["subtitle"] for e in kept} == {"Frieren", "Dandadan"}
