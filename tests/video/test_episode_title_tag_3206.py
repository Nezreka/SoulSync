"""a file's title tag often holds the episode's own title, and a file is often
named by its number alone. both were read as the name of another show: the
right episode was refused and its release blocklisted (#3206)."""

from __future__ import annotations

import json

import pytest

from core.video import download_monitor as mon
from core.video.enrichment.clients import TMDBClient
from core.video.importer import plan_import
from core.video.mediainfo import parse_ffprobe
from core.video.release_parse import names_episode, starts_with_number

SHOW = "Tenchi Muyo! Ryo-Ohki"
TITLE = "Step Mother, Step Sister, Inheritance, And..."
FRENCH = "Belle-mère, demi-sœur et héritage…"
JAPANESE = "義母と義姉と遺産と…"
RELEASE = "Tenchi.Muyo.Ryo-Ohki.S05E01.1080p.BluRay.x265-GRP"
REPORTED = "Bell mère, Demi sœur et Héritage… (義母と義姉と遺産と…), S05E01"
THE_100 = "The.100.S01E01.1080p.BluRay.x265-RARBG"


def _plan(tag=None, file=RELEASE + ".mkv", names=(), release=RELEASE, **ctx):
    ctx = {"scope": "episode", "title": SHOW, "season": 5, "episode": 1,
           "episode_title": TITLE, "titles": [SHOW], **ctx}
    dl = {"id": 7, "kind": "show", "source": "torrent", "title": SHOW, "release_title": release,
          "target_dir": "/tv", "size_bytes": 2_000_000_000, "search_ctx": json.dumps(ctx)}
    probe = parse_ffprobe({"format": {"duration": "1500", "tags": {"title": tag} if tag else {}},
                           "streams": [{"codec_type": "video", "width": 1920, "height": 1080}]})
    return plan_import(dl, "/dl/" + file, list_dir=lambda _p: [], probe=probe, episode_titles=names)


def test_the_reported_tag_imports_with_the_names_tmdb_has():
    assert _plan(REPORTED)["action"] == "reject"                  # the english title alone can't tell
    assert _plan(REPORTED, names=[JAPANESE])["action"] == "import"
    assert _plan(REPORTED, names=[FRENCH, JAPANESE])["action"] == "import"


@pytest.mark.parametrize("tag", [
    TITLE + " S05E01", "S05E01 - " + TITLE, "S05E01", "5x01 " + TITLE,
    "Step.Mother.Step.Sister.Inheritance.And.S05E01.1080p", SHOW + " - " + TITLE + " S05E01",
    TITLE + " (2016)", SHOW + " S05E01 - Step Mother"])
def test_the_episodes_own_title_is_not_another_show(tag):
    plan = _plan(tag)
    assert plan["action"] == "import", plan.get("reason")


@pytest.mark.parametrize("file", ["S05E01.mkv", "S05E01 1080p.mkv", "S05E01 - " + TITLE + ".mkv",
                                  "5x01 - Something else.mkv", TITLE + " S05E01.mkv"])
def test_a_file_named_by_its_number_is_not_another_show(file):
    plan = _plan(file=file)
    assert plan["action"] == "import", plan.get("reason")
    # out of a pack the file's own name is all there is
    row = mon._episode_row({"id": 9, "title": SHOW, "target_dir": "/tv", "search_ctx": json.dumps(
        {"title": SHOW, "titles": [SHOW], "episode_title": TITLE})}, 5, 1, "/dl/pack/" + file, 1_000_000_000)
    plan = plan_import(row, "/dl/pack/" + file, list_dir=lambda _p: [])
    assert plan["action"] == "import", plan.get("reason")


@pytest.mark.parametrize("tag", [
    THE_100, "The 100 S05E01", "The 100 - Pilot S05E01", "Step Mother S05E01",
    TITLE + " S05E02", "S01E01 - " + TITLE, "S05E02"])
def test_another_show_or_another_number_is_still_refused(tag):
    plan = _plan(tag, names=["Pilot", FRENCH, JAPANESE])
    assert plan["action"] == "reject" and plan["bad_release"] is True


def test_a_short_title_beside_another_shows_name_does_not_vouch_for_it():
    assert _plan("Pilot S05E01", episode_title="Pilot")["action"] == "import"
    assert _plan("The 100 (Pilot) S05E01", episode_title="Pilot")["action"] == "reject"


def test_a_file_of_another_show_is_refused_whatever_its_tag_says():
    plan = _plan(TITLE + " S05E01", file="The.100.S05E01.1080p.mkv")
    assert plan["action"] == "reject" and "The 100" in plan["reason"]


def test_the_scene_number_counts_as_this_episode():
    assert _plan("S02E27", alt_season=2, alt_episode=27)["action"] == "import"
    assert _plan("S02E28", alt_season=2, alt_episode=27)["action"] == "reject"


def test_a_film_is_never_waved_through_by_an_episode_rule():
    plan = _plan("S05E01", scope="movie")
    assert plan["action"] == "reject"


def test_tmdb_is_only_asked_when_a_name_disagrees():
    asked = []

    def names():
        asked.append(1)
        return [JAPANESE]
    for tag in (None, "Pilot", SHOW + " S05E01", "S05E01"):
        assert _plan(tag, names=names)["action"] == "import"
    assert asked == []
    assert _plan(REPORTED, names=names)["action"] == "import" and asked == [1]


def test_names_episode_takes_a_small_spelling_difference_on_a_long_title_only():
    assert names_episode("Bell mère, Demi sœur et Héritage… S05E01", [FRENCH])
    assert not names_episode("Pilots S01E01", ["Pilot"])
    assert not names_episode("The 100 S01E01", ["The Hundred", ""])
    assert not names_episode("anything", [])


def test_starts_with_number():
    for name in ("S05E01.mkv", "s5e1 - x", "5x01 x", "[Grp] S05E01.mkv", "S05E01E02"):
        assert starts_with_number(name), name
    for name in ("The.100.S05E01", "Season 5", "S05 pack", "5x01080", "", None):
        assert not starts_with_number(name), name


# ── where the names come from ─────────────────────────────────────────────────
def test_tmdb_gives_the_title_in_every_language(monkeypatch):
    seen = {}

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"id": 1, "name": TITLE, "translations": {"translations": [
                {"iso_639_1": "fr", "data": {"name": FRENCH}}, {"iso_639_1": "ja", "data": {"name": JAPANESE}},
                {"iso_639_1": "de", "data": {"name": ""}}, {"iso_639_1": "en", "data": {"name": TITLE}}, None]}}

    def _get(url, params=None, timeout=None):
        seen.update(url=url, params=params)
        return _Resp()
    monkeypatch.setattr("requests.get", _get)
    assert TMDBClient("k").episode_names(1234, 5, 1) == [TITLE, FRENCH, JAPANESE]
    assert seen["url"].endswith("/tv/1234/season/5/episode/1")
    assert seen["params"]["append_to_response"] == "translations"


def test_the_monitor_hands_the_importer_the_episodes_names(monkeypatch):
    class _Engine:
        def episode_names(self, tmdb, season, episode):
            return [JAPANESE] if (int(tmdb), season, episode) == (1234, 5, 1) else []
    monkeypatch.setattr("core.video.enrichment.engine.get_video_enrichment_engine", lambda: _Engine())
    dl = {"id": 7, "kind": "show", "media_source": "tmdb", "media_id": "1234",
          "search_ctx": json.dumps({"scope": "episode", "title": SHOW, "season": 5, "episode": 1})}
    assert mon._episode_names(object(), dl) == [JAPANESE]
    assert mon._episode_names(object(), {"id": 8, "kind": "movie", "search_ctx": "{}"}) == []


def test_a_server_without_tmdb_answers_nothing(monkeypatch):
    def _boom():
        raise RuntimeError("no engine")
    monkeypatch.setattr("core.video.enrichment.engine.get_video_enrichment_engine", _boom)
    dl = {"id": 7, "kind": "show", "media_source": "tmdb", "media_id": "1234",
          "search_ctx": json.dumps({"scope": "episode", "title": SHOW, "season": 5, "episode": 1})}
    assert mon._episode_names(object(), dl) == []
