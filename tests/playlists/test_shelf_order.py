"""pinned playlists and each person's own order: two lists of places that don't
disturb each other, only for playlists the person has, gone with the playlist
or the profile, and both lists the clients read say it."""

from __future__ import annotations

import pytest
from flask import Flask, g

from core.player import playlists as shelf
from core.playlists import collab
from core.playlists import shelf_order as O
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "music.db"))


def _make(db, who, *names):
    return [up.create_playlist(db, who, n) for n in names]


def _mirror(db, who, name):
    db.mirror_playlist(source="spotify", source_playlist_id=f"sp-{name}", name=name, tracks=[], profile_id=who)
    return next(p["id"] for p in db.get_mirrored_playlists(profile_id=who) if p["name"] == name)


def _seen(db, who, ids):
    """(pinned, position) of each, as the lists say it"""
    rows = {r["id"]: r for r in O.stamp(db, who, [{"id": i} for i in ids])}
    return [(rows[i]["pinned"], rows[i]["position"]) for i in ids]


def _rows(db, who):
    with db._get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM playlist_order WHERE profile_id = ?", (who,)).fetchone()[0]


def test_nothing_is_pinned_or_placed_to_begin_with(db):
    ids = _make(db, 1, "A", "B")
    assert _seen(db, 1, ids) == [(False, None), (False, None)]


def test_pins_keep_the_order_they_were_pinned_in(db):
    a, b, c = _make(db, 1, "A", "B", "C")
    assert O.set_pinned(db, 1, b, True) == {"pinned": True, "position": 0}
    assert O.set_pinned(db, 1, a, True) == {"pinned": True, "position": 1}
    # pinning it again doesn't move it
    assert O.set_pinned(db, 1, b, True) == {"pinned": True, "position": 0}
    assert _seen(db, 1, [b, a, c]) == [(True, 0), (True, 1), (False, None)]


def test_unpinning_leaves_nothing_behind_when_it_never_had_a_place(db):
    a, = _make(db, 1, "A")
    O.set_pinned(db, 1, a, True)
    assert O.set_pinned(db, 1, a, False) == {"pinned": False, "position": None}
    assert _seen(db, 1, [a]) == [(False, None)] and _rows(db, 1) == 0


def test_an_unpinned_playlist_goes_back_to_its_own_place(db):
    a, b, c = _make(db, 1, "A", "B", "C")
    O.save_order(db, 1, [c, a, b])
    O.set_pinned(db, 1, a, True)
    assert _seen(db, 1, [a]) == [(True, 0)]
    assert O.set_pinned(db, 1, a, False) == {"pinned": False, "position": 1}
    assert _seen(db, 1, [c, a, b]) == [(False, 0), (False, 1), (False, 2)]


def test_dragging_pins_leaves_the_rest_alone_and_the_other_way_round(db):
    a, b, c, d = _make(db, 1, "A", "B", "C", "D")
    O.set_pinned(db, 1, a, True)
    O.set_pinned(db, 1, b, True)
    assert O.save_order(db, 1, [b, a]) == 2
    assert _seen(db, 1, [b, a, c, d]) == [(True, 0), (True, 1), (False, None), (False, None)]
    assert O.save_order(db, 1, [d, c]) == 2
    assert _seen(db, 1, [b, a, d, c]) == [(True, 0), (True, 1), (False, 0), (False, 1)]


def test_ordering_one_kind_keeps_the_places_of_the_others(db):
    a, b, c, d = _make(db, 1, "A", "B", "C", "D")
    O.save_order(db, 1, [a, b, c, d])
    # a list that shows only b and d swaps them
    O.save_order(db, 1, [d, b])
    assert _seen(db, 1, [a, d, c, b]) == [(False, 0), (False, 1), (False, 2), (False, 3)]


def test_new_ones_dragged_into_place_go_where_they_were_put(db):
    a, b = _make(db, 1, "A", "B")
    O.save_order(db, 1, [a, b])
    new, = _make(db, 1, "New")
    assert _seen(db, 1, [new]) == [(False, None)]
    O.save_order(db, 1, [a, new, b])
    assert _seen(db, 1, [a, new, b]) == [(False, 0), (False, 1), (False, 2)]


def test_a_new_one_shown_in_front_trades_places_from_there(db):
    a, b, c = _make(db, 1, "A", "B", "C")
    O.save_order(db, 1, [a, b, c])
    new, = _make(db, 1, "New")
    # a list with only c and the new one on it, c dragged in front of it
    O.save_order(db, 1, [c, new])
    assert _seen(db, 1, [c, a, b, new]) == [(False, 0), (False, 1), (False, 2), (False, 3)]


def test_going_back_to_the_usual_order_keeps_the_pins(db):
    a, b, c = _make(db, 1, "A", "B", "C")
    O.set_pinned(db, 1, c, True)
    O.save_order(db, 1, [b, a])
    O.clear_order(db, 1)
    assert _seen(db, 1, [a, b, c]) == [(False, None), (False, None), (True, 0)]
    assert _rows(db, 1) == 1


def test_one_list_goes_back_and_the_other_keeps_its_order(db):
    a, b, c, d = _make(db, 1, "A", "B", "C", "D")
    O.save_order(db, 1, [b, a, d, c])
    O.clear_order(db, 1, [a, b])
    assert _seen(db, 1, [a, b, d, c]) == [(False, None), (False, None), (False, 2), (False, 3)]


def test_each_person_has_their_own_order_of_a_shared_playlist(db):
    kim, sam = db.create_profile(name="kim"), db.create_profile(name="sam")
    pid, first = _make(db, kim, "Road trip", "First")
    O.set_pinned(db, kim, first, True)
    # not shared yet: sam can't pin what sam doesn't have
    assert O.set_pinned(db, sam, pid, True) is None and O.save_order(db, sam, [pid]) == 0
    collab.add_member(db, db.get_mirrored_playlist(pid), kim, sam, "viewer")
    assert O.set_pinned(db, sam, pid, True) == {"pinned": True, "position": 0}
    assert _seen(db, sam, [pid]) == [(True, 0)] and _seen(db, kim, [pid]) == [(False, None)]


def test_liked_songs_leads_already_and_takes_no_place(db):
    liked = up.liked_playlist(db, 1, create=True)["id"]
    a, = _make(db, 1, "A")
    assert O.set_pinned(db, 1, liked, True) is None
    assert O.save_order(db, 1, [a, liked]) == 1
    assert _seen(db, 1, [liked, a]) == [(False, None), (False, 0)]


def test_a_deleted_playlist_or_profile_takes_its_places_along(db):
    sam = db.create_profile(name="sam")
    a, b = _make(db, sam, "A", "B")
    O.save_order(db, sam, [a, b])
    assert db.delete_mirrored_playlist(a, profile_id=sam)
    assert _rows(db, sam) == 1
    # the other one is ordered on, the gone one is left out
    assert O.save_order(db, sam, [a, b]) == 1
    assert db.delete_profile(sam) and _rows(db, sam) == 0


def test_the_players_lists_say_it_and_keep_their_order(db):
    a, b = _make(db, 1, "A", "B")
    m = _mirror(db, 1, "Discover")
    before = shelf.list_for(db, 1)
    O.set_pinned(db, 1, m, True)
    O.save_order(db, 1, [b, a])
    after = shelf.list_for(db, 1)
    assert [p["id"] for p in after["yours"]] == [p["id"] for p in before["yours"]]
    said = {p["id"]: (p["pinned"], p["position"]) for p in after["yours"] + after["mirrored"]}
    assert said == {b: (False, 0), a: (False, 1), m: (True, 0)}
    one = shelf.detail(db, 1, m, scope="shared", hide_explicit=False)
    assert (one["pinned"], one["position"]) == (True, 0)


def test_the_lists_still_come_when_the_order_cannot_be_read(db, monkeypatch):
    a, = _make(db, 1, "A")
    monkeypatch.setattr(O, "_saved", lambda *_a: 1 / 0)
    assert _seen(db, 1, [a]) == [(False, None)]


# ── the routes ───────────────────────────────────────────────────────────


@pytest.fixture()
def client(db, monkeypatch):
    import api.mirrored_playlists as mpl
    import api.player as player
    who = {"pid": 1}
    monkeypatch.setattr(player, "get_database", lambda: db)
    monkeypatch.setattr(player, "get_current_profile_id", lambda: who["pid"])
    monkeypatch.setattr(mpl, "get_database", lambda: db)
    monkeypatch.setattr(mpl, "get_current_profile_id", lambda: who["pid"])
    monkeypatch.setattr("core.profile_context.get_current_profile_id", lambda: who["pid"])
    app = Flask(__name__)

    @app.before_request
    def _stamp():
        g.is_admin = False

    app.register_blueprint(player.bp)
    app.register_blueprint(mpl.create_blueprint())
    c = app.test_client()
    c.who = who
    return c


def test_pin_and_order_over_the_wire(db, client):
    a, b, c = _make(db, 1, "A", "B", "C")
    r = client.post(f"/api/player/playlists/{c}/pin", json={"pinned": True})
    assert (r.status_code, r.get_json()) == (200, {"success": True, "pinned": True, "position": 0})
    r = client.put("/api/player/playlists/order", json={"ids": [b, a]})
    assert (r.status_code, r.get_json()) == (200, {"success": True, "placed": 2})
    rows = client.get("/api/mirrored-playlists?include_shared=1").get_json()
    assert {p["id"]: (p["pinned"], p["position"]) for p in rows} == {
        b: (False, 0), a: (False, 1), c: (True, 0)}
    assert client.delete("/api/player/playlists/order", json={"ids": [a]}).get_json() == {"success": True}
    assert _seen(db, 1, [b, a, c]) == [(False, 0), (False, None), (True, 0)]
    assert client.delete("/api/player/playlists/order", json={"ids": "all"}).status_code == 400
    assert client.delete("/api/player/playlists/order").get_json() == {"success": True}
    r = client.post(f"/api/player/playlists/{c}/pin", json={"pinned": False})
    assert r.get_json() == {"success": True, "pinned": False, "position": None}
    assert _rows(db, 1) == 0


@pytest.mark.parametrize("body", [{}, {"pinned": 1}, {"pinned": "yes"}, None])
def test_a_pin_has_to_say_which_way(db, client, body):
    a, = _make(db, 1, "A")
    assert client.post(f"/api/player/playlists/{a}/pin", json=body).status_code == 400
    assert _rows(db, 1) == 0


@pytest.mark.parametrize("ids", [None, [], "12", [1, "2"], [True], [1.5]])
def test_an_order_is_a_list_of_ids(db, client, ids):
    _make(db, 1, "A", "B")
    assert client.put("/api/player/playlists/order", json={"ids": ids}).status_code == 400
    assert _rows(db, 1) == 0


def test_someone_elses_playlist_looks_missing(db, client):
    a, = _make(db, 1, "A")
    client.who["pid"] = db.create_profile(name="sam")
    assert client.post(f"/api/player/playlists/{a}/pin", json={"pinned": True}).status_code == 404
    assert client.put("/api/player/playlists/order", json={"ids": [a]}).status_code == 404
    assert _rows(db, client.who["pid"]) == 0


def test_signed_out_changes_nothing(db, client):
    a, = _make(db, 1, "A")
    client.who["pid"] = None
    assert client.post(f"/api/player/playlists/{a}/pin", json={"pinned": True}).status_code == 401
    assert client.put("/api/player/playlists/order", json={"ids": [a]}).status_code == 401
