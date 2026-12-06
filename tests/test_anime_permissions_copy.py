"""the anime rows start as tv's, once, the first time there is an anime
library: the policy, every template and every personal change."""

from __future__ import annotations

import json

import pytest

from core import permission_store as store
from core import permissions as P
from tests.permissions_fixtures import make_db


def _strip_anime(raw):
    return {k: v for k, v in raw.items() if not k.startswith("anime.")}


def _as_before_anime(db):
    """the stored layers as a build without anime rows left them"""
    for t in db.list_permission_templates():
        db.update_permission_template(int(t["id"]), perms=json.dumps(_strip_anime(json.loads(t["perms"]))))
    db.set_permission_policy_raw(json.dumps(_strip_anime(json.loads(db.get_permission_policy_raw() or "{}"))))


def _template(db, slug):
    return next(t for t in db.list_permission_templates() if t["slug"] == slug)


def _perms(db, slug):
    return P.clean_layer(json.loads(_template(db, slug)["perms"]), fill=P.TEMPLATE_DEFAULTS)


@pytest.fixture
def db(tmp_path, monkeypatch):
    store._copied.clear()
    monkeypatch.setattr(store, "anime_side_on", lambda: True)
    d = make_db(tmp_path)
    kids = _template(d, "kids")
    perms = dict(json.loads(kids["perms"]), **{"tv.access": False, "tv.max_rating": "PG",
                                               "tv.request_limit": {"n": 2, "days": 7}})
    d.update_permission_template(int(kids["id"]), perms=json.dumps(perms))
    d.set_permission_policy_raw(json.dumps({"tv.get": "ask"}))
    _as_before_anime(d)
    yield d
    store._copied.clear()


def test_without_the_copy_a_template_would_open_anime(db):
    # the trap the copy closes: a row added later reads its catalogue default
    assert _perms(db, "kids")["tv.access"] is False
    assert _perms(db, "kids")["anime.access"] is True


def test_every_template_starts_with_its_tv_rows(db):
    assert store.copy_tv_into_anime(db)
    for t in db.list_permission_templates():
        perms = P.clean_layer(json.loads(t["perms"]), fill=P.TEMPLATE_DEFAULTS)
        for tv_id, anime_id in store.TV_TO_ANIME:
            assert perms[anime_id] == perms[tv_id], (t["slug"], anime_id)
    kids = _perms(db, "kids")
    assert (kids["anime.access"], kids["anime.max_rating"], kids["anime.request_limit"]) == \
        (False, "PG", {"n": 2, "days": 7})


def test_the_policy_starts_with_its_tv_rows(db):
    db.set_permission_policy_raw(json.dumps({"tv.get": "ask", "anime.quality": [3]}))
    assert store.copy_tv_into_anime(db)
    stored = json.loads(db.get_permission_policy_raw())
    assert stored["anime.get"] == "ask"
    assert "anime.quality" not in stored            # tv's is open, so anime's is too
    assert store.load_policy(db)["anime.get"] == "ask"


def test_personal_changes_carry_over(db):
    teen = _template(db, "teen")
    pid = db.create_profile(name="kid_a")
    db.set_profile_permission_layers(pid, int(teen["id"]), json.dumps({"tv.get": "none", "music.get": "ask"}))
    other = db.create_profile(name="kid_b")
    db.set_profile_permission_layers(other, int(teen["id"]), json.dumps({"music.get": "ask"}))
    assert store.copy_tv_into_anime(db)
    assert json.loads(db.get_permission_inputs(pid)["overrides"]) == \
        {"tv.get": "none", "anime.get": "none", "music.get": "ask"}
    assert json.loads(db.get_permission_inputs(other)["overrides"]) == {"music.get": "ask"}
    eff, _source = store.effective_for(db, db.get_profile(pid))
    assert eff["anime.get"] == eff["tv.get"] == "none"


def test_it_runs_once(db):
    assert store.copy_tv_into_anime(db)
    kids = _template(db, "kids")
    db.update_permission_template(int(kids["id"]), perms=json.dumps(dict(_perms(db, "kids"), **{"tv.access": True})))
    assert store.copy_tv_into_anime(db)
    assert _perms(db, "kids")["anime.access"] is False    # anime is its own now


def test_the_rows_go_live_only_with_an_anime_library(db, monkeypatch):
    monkeypatch.setattr(store, "anime_side_on", lambda: False)
    assert store.anime_rows_live(db) is False
    assert db.get_metadata(store.ANIME_COPIED_KEY) != "1"
    assert _perms(db, "kids")["anime.access"] is True     # nothing copied yet
    monkeypatch.setattr(store, "anime_side_on", lambda: True)
    assert store.anime_rows_live(db) is True
    assert db.get_metadata(store.ANIME_COPIED_KEY) == "1"
    assert _perms(db, "kids")["anime.access"] is False


def test_a_failed_copy_keeps_anime_off_and_tries_again(db, monkeypatch):
    real = db.list_permission_templates

    def broken():
        raise RuntimeError("locked")
    monkeypatch.setattr(db, "list_permission_templates", broken)
    assert store.anime_rows_live(db) is False
    assert db.get_metadata(store.ANIME_COPIED_KEY) != "1"
    monkeypatch.setattr(db, "list_permission_templates", real)
    assert store.anime_rows_live(db) is True
    assert _perms(db, "kids")["anime.access"] is False


def test_the_members_own_answer_says_whether_anime_counts(db, monkeypatch):
    # Profile & account names anime only once the anime rows count (PR 3)
    kids = _template(db, "kids")
    pid = db.create_profile(name="kid_c")
    db.set_profile_permission_layers(pid, int(kids["id"]), "{}")
    member = db.get_profile(pid)
    monkeypatch.setattr(store, "anime_side_on", lambda: False)
    assert store.me_payload(db, member)["anime"] is False
    monkeypatch.setattr(store, "anime_side_on", lambda: True)
    out = store.me_payload(db, member)
    assert out["anime"] is True
    assert out["effective"]["anime.access"] is False      # kids' tv, copied
