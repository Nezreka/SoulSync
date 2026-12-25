"""Plex incremental delta — the episode-level fallback that catches newly-imported episodes
even when Plex doesn't bump the parent show's updatedAt. Pure: the Plex section is mocked."""

from __future__ import annotations

import datetime

import pytest

from core.video.sources import (
    JellyfinVideoSource, _union_episode_delta_shows, _union_jf_episode_delta_series,
)


class _Ep:
    def __init__(self, gk):
        self.grandparentRatingKey = gk


class _Show:
    def __init__(self, rk):
        self.ratingKey = rk


class _Section:
    def __init__(self, eps_by_filter, shows_by_key):
        self._eps = eps_by_filter            # {'addedAt': [...], 'updatedAt': [...]}
        self._shows = shows_by_key           # {ratingKey:int -> _Show}
        self.searched, self.fetched = [], []

    def search(self, libtype=None, filters=None, sort=None, maxresults=None):
        assert libtype == "episode"
        key = ("addedAt" if "addedAt>>" in filters
               else "lastViewedAt" if "lastViewedAt>>" in filters
               else "updatedAt")
        self.searched.append(key)
        return self._eps.get(key, [])

    def fetchItem(self, rk):
        self.fetched.append(rk)
        return self._shows[int(rk)]


def test_union_adds_parent_shows_of_new_episodes():
    existing = [_Show(100)]                   # show-level delta already found show 100
    sec = _Section(
        eps_by_filter={"addedAt": [_Ep("200"), _Ep("100")]},   # new ep of show 200 + a dup of 100
        shows_by_key={200: _Show(200)})
    out = _union_episode_delta_shows(sec, "since", existing)
    assert sorted(str(s.ratingKey) for s in out) == ["100", "200"]          # 100 kept, 200 added
    # addedAt + lastViewedAt (the watch delta) — NEVER updatedAt, which Plex's
    # nightly refresh bumps on ~everything and would drag in the whole library.
    assert sec.searched == ["addedAt", "lastViewedAt"]
    assert sec.fetched == [200]                # only the NEW show fetched


def test_union_adds_parent_shows_of_watched_episodes():
    # Continue Watching: a play only bumps the EPISODE's lastViewedAt — the watch
    # delta must pull in its parent show so play_count/viewOffset get rescanned.
    sec = _Section(
        eps_by_filter={"lastViewedAt": [_Ep("300")]},
        shows_by_key={300: _Show(300)})
    out = _union_episode_delta_shows(sec, "since", [])
    assert [str(s.ratingKey) for s in out] == ["300"]
    assert sec.searched == ["addedAt", "lastViewedAt"]


def test_union_is_best_effort_when_search_explodes():
    class _Boom:
        def search(self, **kw):
            raise RuntimeError("plex down")

        def fetchItem(self, rk):
            raise AssertionError("must not fetch")

    out = _union_episode_delta_shows(_Boom(), "since", [_Show(1)])
    assert [s.ratingKey for s in out] == [1]                                # unchanged, no crash


def test_union_skips_a_show_it_cannot_refetch():
    class _Sec2:
        def search(self, libtype=None, filters=None, sort=None, maxresults=None):
            return [_Ep("999")] if "addedAt>>" in filters else []

        def fetchItem(self, rk):
            raise RuntimeError("gone")

    out = _union_episode_delta_shows(_Sec2(), "since", [_Show(5)])
    assert [s.ratingKey for s in out] == [5]                                # 999 unfetchable → dropped


# ── Jellyfin twin ─────────────────────────────────────────────────────────────
_SINCE = datetime.datetime(2026, 7, 1, 12, 0, 0)


def test_jf_union_adds_parent_series_of_new_episodes():
    calls = []

    def req(path, params):
        calls.append(params)
        if params.get("IncludeItemTypes") == "Episode":
            # episodes saved since the baseline → series 200 (new) + 100 (already in delta)
            return {"Items": [{"SeriesId": "200"}, {"SeriesId": "100"}]}
        if params.get("Ids"):
            return {"Items": [{"Id": sid, "Name": "S" + sid} for sid in params["Ids"].split(",")]}
        return {}

    existing = [{"Id": "100", "Name": "Already"}]
    out = _union_jf_episode_delta_series(req, "u1", "view1", _SINCE, existing, "Fields")
    assert sorted(s["Id"] for s in out) == ["100", "200"]        # 100 kept, 200 added, no dup
    ep_call = next(c for c in calls if c.get("IncludeItemTypes") == "Episode")
    # not MinDateLastSaved: jellyfin up to 10.10 answers that with nothing or a 500
    assert ep_call["MinDateLastSavedForUser"] == _SINCE.isoformat() and ep_call["Recursive"] == "true"
    assert not any("MinDateLastSaved" in c for c in calls)
    calls.clear()
    _union_jf_episode_delta_series(req, "1", "77", _SINCE, [], "Fields")      # emby counts its items
    assert calls[0]["MinDateLastSaved"] == _SINCE.isoformat()


@pytest.mark.parametrize("kind", ["iter_movies", "iter_shows"])
def test_an_edit_on_a_jellyfin_up_to_10_10_is_seen(kind):
    source = JellyfinVideoSource.__new__(JellyfinVideoSource)
    source.uid, source._movies_lib, source._tv_lib = "u1", None, None
    source._scan_views = lambda *_a: [{"Id": "a" * 32, "Name": "Films"}]
    asked = []

    def req(path, params):
        asked.append(params)
        if "MinDateLastSaved" in params:
            return None                      # the 500
        return {"Items": [{"Id": "9", "Name": "Edited"}]} if params["IncludeItemTypes"] != "Episode" else {}
    source._req = req
    source._movie = source._show = lambda item: {"title": item["Name"]}
    assert [i["title"] for i in getattr(source, kind)(incremental=True, since=_SINCE)] == ["Edited"]
    assert not any("MinDateLastSaved" in params for params in asked)


def test_jf_union_no_new_episodes_makes_no_fetch():
    def req(path, params):
        return {"Items": []} if params.get("IncludeItemTypes") == "Episode" else \
            (_ for _ in ()).throw(AssertionError("must not fetch series"))

    out = _union_jf_episode_delta_series(req, "u1", "v", _SINCE, [{"Id": "1"}], "F")
    assert [s["Id"] for s in out] == ["1"]


def test_jf_union_best_effort_on_error():
    def req(path, params):
        raise RuntimeError("jellyfin down")

    out = _union_jf_episode_delta_series(req, "u1", "v", _SINCE, [{"Id": "9"}], "F")
    assert [s["Id"] for s in out] == ["9"]                       # unchanged, no crash
