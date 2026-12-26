"""the Library draws only the tabs a profile can use (PR 3): movies and shows
by its access, anime with an anime side and anime access, channels while a
YouTube library folder is set and YouTube channels are part of the profile.
/api/video/library/video-libraries, which every profile reads, says which."""

from __future__ import annotations

from tests.video.test_anime_permissions_reach import env  # noqa: F401 - the fixture


def _sides(client):
    return client.get("/api/video/library/video-libraries").get_json()["sides"]


def test_movies_shows_and_anime_follow_access(env):  # noqa: F811
    client, db, as_member, _ids = env
    db.set_setting("youtube_path", "/media/youtube")
    as_member()
    assert _sides(client) == {"movies": True, "shows": True, "anime": True, "channels": True}
    as_member(**{"movies.access": False, "tv.access": False})
    assert _sides(client) == {"movies": False, "shows": False, "anime": True, "channels": True}
    as_member(**{"anime.access": False})
    assert _sides(client)["anime"] is False


def test_channels_need_the_youtube_folder_and_channels_on(env):  # noqa: F811
    client, db, as_member, _ids = env
    db.set_setting("youtube_path", "/media/youtube")
    as_member(**{"video.youtube": False})
    assert _sides(client)["channels"] is False
    db.set_setting("youtube_path", "")
    as_member()
    assert _sides(client)["channels"] is False


def test_an_admin_skips_permissions_but_not_the_folder(env):  # noqa: F811
    client, db, _as_member, _ids = env          # the fixture starts as the admin
    assert _sides(client) == {"movies": True, "shows": True, "anime": True, "channels": False}
    db.set_setting("youtube_path", "/media/youtube")
    assert _sides(client)["channels"] is True
