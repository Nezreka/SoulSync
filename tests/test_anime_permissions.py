"""the anime permission set: the tv rows again for anime shows, shown only
while there is an anime library."""

from __future__ import annotations

import pytest

from core import guest
from core import permission_store as store
from core import permissions as P
from core.requests import asks

ANIME_ROWS = ("anime.access", "anime.get", "anime.max_rating", "anime.request_limit", "anime.quality",
              "anime.quality_default", "anime.quality_ask")


def _template(**changes):
    return dict(P.TEMPLATE_DEFAULTS, **changes)


def test_the_anime_rows_mirror_the_tv_rows():
    for anime_id in ANIME_ROWS:
        tv_id = anime_id.replace("anime.", "tv.")
        anime, tv = P.CATALOGUE[anime_id], P.CATALOGUE[tv_id]
        assert (anime.kind, anime.category, anime.default, anime.values, anime.legacy) == \
            (tv.kind, "anime", tv.default, tv.values, tv.legacy), anime_id
    assert P.CATALOGUE["anime.quality"].media == "anime"
    assert P.CATALOGUE["anime.quality_default"].set_row == "anime.quality"
    assert [c for c in P.CATEGORY_IDS[:4]] == ["general", "movies", "tv", "anime"]


def test_the_catalogue_leaves_anime_out_with_no_anime_library():
    without = P.catalogue_payload(anime=False)
    assert "anime" not in [c["id"] for c in without["categories"]]
    assert not [r for r in without["rows"] if r["category"] == "anime"]
    with_anime = P.catalogue_payload(anime=True)
    rows = {r["id"]: r for r in with_anime["rows"]}
    assert set(ANIME_ROWS) <= set(rows)
    assert rows["anime.max_rating"]["value_labels"]["PG-13"] == "TV-14"


def test_the_anime_rating_follows_movies_like_tv():
    assert P.coerce("anime.max_rating", P.FOLLOW) == P.FOLLOW
    eff = P.effective(None, _template(**{"movies.max_rating": "PG"}))
    assert eff["anime.max_rating"] == eff["tv.max_rating"] == "PG"
    own = P.effective(None, _template(**{"movies.max_rating": "PG", "anime.max_rating": "R"}))
    assert own["anime.max_rating"] == "R" and own["tv.max_rating"] == "PG"
    # a following ceiling holds anime to the movie ceiling
    capped = P.effective({"movies.max_rating": "PG-13", "anime.max_rating": P.FOLLOW},
                         _template(**{"anime.max_rating": "R"}))
    assert capped["anime.max_rating"] == "PG-13"
    assert P.admin_map()["anime.max_rating"] == "any"
    rows = {r["id"]: r for r in P.explain(None, _template(**{"movies.max_rating": "PG"}))}
    assert rows["anime.max_rating"]["value"] == "PG" and not rows["anime.max_rating"]["capped"]


def test_the_old_columns_read_anime_as_they_read_tv():
    for dl in (True, False):
        perms, reasons = P.perms_from_legacy({"allowed_sides": "both", "can_download": dl,
                                              "request_limit": 3, "request_limit_days": 7})
        assert reasons == []
        for anime_id in ("anime.access", "anime.get", "anime.max_rating", "anime.request_limit"):
            assert perms[anime_id] == perms[anime_id.replace("anime.", "tv.")]
    perms, _ = P.perms_from_legacy({"allowed_sides": "music"})
    assert perms["anime.access"] is False
    assert "anime.get" in P.LEGACY_GROUPS["can_download"]
    assert "anime.max_rating" in P.LEGACY_GROUPS["max_rating"]
    assert "anime.request_limit" in P.LEGACY_GROUPS["request_limit"]


def test_the_migration_check_holds_anime_to_the_old_switch():
    prof = {"id": 5, "allowed_sides": "both", "can_download": True, "allowed_pages": None}
    eff = P.effective(None, P.template_from_legacy(prof))
    assert P.cache_matches(prof, eff, strict=True) == []
    eff["anime.get"] = "ask"
    assert P.cache_matches(prof, eff, strict=True) == ["anime.get"]


def test_anime_has_its_own_ask_limit():
    assert "anime" in P.LIMIT_KINDS and P.LIMIT_ROWS["anime"] == "anime.request_limit"
    assert P.ask_limit_kind("anime") == "anime"
    assert P.ask_limit_kind("show") == "tv"          # a show is tv until the caller tells anime apart
    assert P.limit_words({"n": 2, "days": 7}, "anime") == "2 anime asks a week"
    assert asks.kinds_shown(False) == ("music", "movies", "tv")
    assert asks.kinds_shown(True) == ("music", "movies", "tv", "anime")


def test_anime_asks_never_start_free():
    # until anime asks are told apart, every show ask counts toward anime too
    assert asks.video_kinds("anime") == asks.video_kinds("tv")[:3] == ("show", "season", "episode")


def test_anime_quality_uses_the_anime_rows_and_the_show_profiles():
    opts = [{"id": 0, "media_type": None}, {"id": 4, "media_type": "movie"}, {"id": 7, "media_type": "tv"}]
    ctx = P.make_context(9, perms=_template(**{"anime.quality": [7], "tv.quality": [0]}))
    assert P.resolve_request_quality(None, "anime", None, perms=ctx, options=opts).profile_id == 7
    assert P.resolve_request_quality(None, "anime", 4, perms=ctx, options=opts).error == P.QUALITY_NOT_ALLOWED
    off = P.make_context(9, perms=_template(**{"anime.get": "none"}))
    assert P.resolve_request_quality(None, "anime", None, perms=off, options=opts).error == P.NOT_ALLOWED
    ask = P.make_context(9, perms=_template(**{"anime.get": "ask"}))
    assert P.resolve_request_quality(None, "anime", None, perms=ask, options=opts).needs_approval


def test_the_summary_names_anime_only_with_an_anime_library():
    eff = P.effective(None, _template(**{"movies.max_rating": "PG-13", "anime.get": "ask",
                                         "anime.request_limit": {"n": 2, "days": 7}}))
    plain = P.summarize(eff, name="Maya")
    assert "anime" not in [line["category"] for line in plain["lines"]]
    assert "anime" not in plain["sentence"]
    shown = P.summarize(eff, name="Maya", anime=True)
    assert {"category": "anime", "text": "Anime: asks first, up to TV-14, 2 anime asks a week."} in shown["lines"]
    assert shown["sentence"] == "Maya uses music, movies, TV shows and anime."
    off = P.effective(None, _template(**{"anime.access": False}))
    assert "Anime" not in P.summarize(off)["never"]
    assert "Anime" in P.summarize(off, anime=True)["never"]


def test_a_guest_cant_get_anime():
    assert guest.GUEST_OFF["anime.get"] == "none"


def test_the_old_signup_download_switch_reaches_anime(monkeypatch):
    settings = {"security.plex_signin": True, "security.plex_signin_default_can_download": True}
    guest_perms = P.clean_layer(dict(P.BUILTIN_TEMPLATES[3]["perms"]), fill=P.TEMPLATE_DEFAULTS)
    perms = store.signup_settings_perms(lambda key, default=None: settings.get(key, default), guest_perms)
    assert perms["anime.get"] == perms["tv.get"] == "download"


web_server = pytest.importorskip("web_server")


def _as(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        s["profile_id"] = pid
    return c


def test_the_catalogue_route_shows_anime_with_an_anime_library(monkeypatch):
    monkeypatch.setattr(store, "anime_side_on", lambda: True)
    body = _as(1).get("/api/permissions/catalogue").get_json()
    assert "anime" in [c["id"] for c in body["categories"]]
    assert set(ANIME_ROWS) <= {r["id"] for r in body["rows"]}
    monkeypatch.setattr(store, "anime_side_on", lambda: False)
    body = _as(1).get("/api/permissions/catalogue").get_json()
    assert "anime" not in [c["id"] for c in body["categories"]]


def test_anime_picks_from_the_show_quality_profiles():
    body = _as(1).get("/api/permissions/quality-options").get_json()
    assert body["anime"] == body["tv"]
