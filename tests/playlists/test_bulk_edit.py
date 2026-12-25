"""several songs of a playlist at once: order kept, one transaction over both
playlists, an answer for every song, the roles, and an undo that says no once
the playlist has changed."""

from __future__ import annotations

import json

import pytest
from flask import Flask, g

from core.playlists import bulk_edit as B
from core.playlists import collab
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "music.db"))


@pytest.fixture(autouse=True)
def _fresh_undo():
    B._undo.clear()


def _song(title, artist="Artist", **extra):
    return {"track_name": title, "artist_name": artist, **extra}


def _made(db, name, titles, who=1):
    pid = up.create_playlist(db, who, name)
    if titles:
        up.add_tracks(db, db.get_mirrored_playlist(pid), [_song(t) for t in titles], allow_duplicates=True)
    return db.get_mirrored_playlist(pid)


def _rows(db, pl):
    return db.get_mirrored_playlist_tracks(pl["id"])


def _titles(db, pl):
    return [r["track_name"] for r in _rows(db, pl)]


def _pick(db, pl, *positions):
    rows = _rows(db, pl)
    return [{"position": p, "key": rows[p - 1]["source_track_id"]} for p in positions]


def _gapless(db, pl):
    rows = _rows(db, pl)
    assert [r["position"] for r in rows] == list(range(1, len(rows) + 1))
    assert db.get_mirrored_playlist(pl["id"])["track_count"] == len(rows)


# ── what each action does ────────────────────────────────────────────────


def test_removing_several_closes_the_gaps_and_keeps_the_rest_untouched(db):
    pl = _made(db, "Mix", ["A", "B", "C", "D", "E"])
    ids = {r["track_name"]: r["id"] for r in _rows(db, pl)}
    out = B.edit(db, pl, "remove", _pick(db, pl, 4, 2), actor=1)
    assert out["songs"] == [{"position": 4, "outcome": "removed"}, {"position": 2, "outcome": "removed"}]
    assert out["counts"] == {"removed": 2} and out["track_count"] == 3
    assert _titles(db, pl) == ["A", "C", "E"]
    _gapless(db, pl)
    # the rows left are the same rows, so an identify that is running still lands on them
    assert [r["id"] for r in _rows(db, pl)] == [ids["A"], ids["C"], ids["E"]]


@pytest.mark.parametrize("action,after", [
    ("top", ["B", "D", "A", "C", "E"]),
    ("bottom", ["A", "C", "E", "B", "D"]),
])
def test_top_and_bottom_keep_the_picked_songs_in_order(db, action, after):
    pl = _made(db, "Mix", ["A", "B", "C", "D", "E"])
    out = B.edit(db, pl, action, _pick(db, pl, 4, 2), actor=1)
    assert out["counts"] == {"moved": 2}
    assert _titles(db, pl) == after
    _gapless(db, pl)


def test_moving_songs_already_at_the_top_changes_nothing_to_undo(db):
    pl = _made(db, "Mix", ["A", "B", "C"])
    out = B.edit(db, pl, "top", _pick(db, pl, 1, 2), actor=1)
    assert _titles(db, pl) == ["A", "B", "C"] and out["undo"] is None


def test_a_copy_keeps_the_match_and_the_first_playlist(db):
    a, b = _made(db, "A", ["One", "Two", "Three"]), _made(db, "B", ["Zero"])
    row = _rows(db, a)[1]
    db.update_mirrored_track_extra_data(row["id"], {
        "discovered": True, "in_library": True, "library_track_id": 7, "server_placement": "not_on_server",
        "server_placement_with": "x"})
    out = B.edit(db, a, "copy", _pick(db, a, 3, 2), dest=b, actor=1)
    assert out["counts"] == {"copied": 2}
    assert out["to"] == {"id": b["id"], "name": "B", "track_count": 3}
    assert _titles(db, a) == ["One", "Two", "Three"] and _titles(db, b) == ["Zero", "Two", "Three"]
    _gapless(db, b)
    extra = json.loads(_rows(db, b)[1]["extra_data"])
    # where it stands on the first one's server copy isn't true of this one
    assert extra == {"discovered": True, "in_library": True, "library_track_id": 7}


def test_a_move_leaves_a_song_the_other_already_has(db):
    a, b = _made(db, "A", ["One", "Two", "Three"]), _made(db, "B", ["Two (Remastered 2015)"])
    out = B.edit(db, a, "move", _pick(db, a, 1, 2, 3), dest=b, actor=1)
    assert [s["outcome"] for s in out["songs"]] == ["moved", "already_there", "moved"]
    assert _titles(db, a) == ["Two"]
    assert _titles(db, b) == ["Two (Remastered 2015)", "One", "Three"]
    _gapless(db, a)
    out = B.edit(db, a, "move", _pick(db, a, 1), dest=b, actor=1, allow_duplicates=True)
    assert out["counts"] == {"moved": 1} and _titles(db, a) == []


def test_songs_go_to_the_top_of_liked_songs(db):
    liked = up.liked_playlist(db, 1, create=True)
    up.add_tracks(db, liked, [_song("Old")])
    a = _made(db, "A", ["One", "Two"])
    out = B.edit(db, a, "copy", _pick(db, a, 1, 2), dest=liked, actor=1)
    assert _titles(db, liked) == ["One", "Two", "Old"]
    B.undo(db, out["undo"], 1)
    assert _titles(db, liked) == ["Old"]


# ── a page that's behind ─────────────────────────────────────────────────


def test_a_song_that_moved_is_found_and_one_that_went_is_left_alone(db):
    pl = _made(db, "Mix", ["A", "B", "C", "D"])
    picks = _pick(db, pl, 2, 4)
    # someone else took B out and put D first
    up.remove_track(db, pl, 2)
    up.reorder_tracks(db, pl, [3, 1, 2])
    assert _titles(db, pl) == ["D", "A", "C"]
    out = B.edit(db, pl, "remove", picks, actor=1)
    assert out["songs"] == [{"position": 2, "outcome": "gone"}, {"position": 4, "outcome": "removed"}]
    assert _titles(db, pl) == ["A", "C"]


def test_a_position_alone_is_never_trusted(db):
    pl = _made(db, "Mix", ["A", "B"])
    out = B.edit(db, pl, "remove", [{"position": 1}, {"position": 2, "key": "nope"}], actor=1)
    assert out["counts"] == {"gone": 2} and out["undo"] is None
    assert _titles(db, pl) == ["A", "B"]


def test_copies_that_moved_are_each_found_once_the_nearest_first(db):
    pl = _made(db, "Mix", ["Twin", "B", "C", "D", "Twin"])
    rows = _rows(db, pl)
    key = rows[0]["source_track_id"]
    assert rows[4]["source_track_id"] == key
    # where neither of them is now: two picks are two rows, not one row twice
    out = B.edit(db, pl, "remove", [{"position": 2, "key": key}, {"position": 3, "key": key}], actor=1)
    assert out["counts"] == {"removed": 2} and _titles(db, pl) == ["B", "C", "D"]
    B.undo(db, out["undo"], 1)
    # one pick, off by one from the last: that's the one that goes
    B.edit(db, pl, "remove", [{"position": 4, "key": key}], actor=1)
    assert _titles(db, pl) == ["Twin", "B", "C", "D"]


def test_one_of_two_copies_takes_the_one_picked(db):
    pl = _made(db, "Mix", ["A", "B", "A", "C"])
    B.edit(db, pl, "remove", _pick(db, pl, 3), actor=1)
    assert _titles(db, pl) == ["A", "B", "C"]
    pl2 = _made(db, "Mix 2", ["A", "B", "A"])
    picks = _pick(db, pl2, 1, 3)
    assert B.edit(db, pl2, "remove", picks, actor=1)["counts"] == {"removed": 2}
    assert _titles(db, pl2) == ["B"]


def test_a_failure_leaves_both_playlists_as_they_were(db, monkeypatch):
    a, b = _made(db, "A", ["One", "Two"]), _made(db, "B", ["Zero"])

    def boom(*_a, **_k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(B, "_take_out", boom)
    with pytest.raises(RuntimeError):
        B.edit(db, a, "move", _pick(db, a, 1), dest=b, actor=1)
    assert _titles(db, a) == ["One", "Two"] and _titles(db, b) == ["Zero"]


@pytest.mark.parametrize("bad", [
    dict(action="shuffle"), dict(action="remove", songs=[]), dict(action="copy"),
])
def test_what_makes_no_sense_is_refused(db, bad):
    pl = _made(db, "Mix", ["A"])
    with pytest.raises(up.UserPlaylistError):
        B.edit(db, pl, bad["action"], bad.get("songs", _pick(db, pl, 1)), actor=1)


def test_a_playlist_cant_be_moved_into_itself(db):
    pl = _made(db, "Mix", ["A"])
    with pytest.raises(up.UserPlaylistError):
        B.edit(db, pl, "move", _pick(db, pl, 1), dest=pl, actor=1)
    assert _titles(db, pl) == ["A"]


# ── undo ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("action", ["remove", "top", "bottom", "copy", "move"])
def test_undo_puts_everything_back(db, action):
    a, b = _made(db, "A", ["One", "Two", "Three", "Four"]), _made(db, "B", ["Zero"])
    before = [dict(r) for r in _rows(db, a)]
    out = B.edit(db, a, action, _pick(db, a, 2, 4), dest=b if action in ("copy", "move") else None, actor=1)
    assert B.undo(db, out["undo"], 1)
    assert [dict(r) for r in _rows(db, a)] == before
    assert _titles(db, b) == ["Zero"]
    _gapless(db, a)
    _gapless(db, b)
    # one step: the same undo doesn't run twice
    with pytest.raises(B.Changed):
        B.undo(db, out["undo"], 1)


def test_undo_keeps_a_match_made_since(db):
    pl = _made(db, "Mix", ["A", "B", "C"])
    out = B.edit(db, pl, "remove", _pick(db, pl, 1), actor=1)
    db.update_mirrored_track_extra_data(_rows(db, pl)[0]["id"], {"discovered": True})
    B.undo(db, out["undo"], 1)
    assert _titles(db, pl) == ["A", "B", "C"]
    assert json.loads(_rows(db, pl)[1]["extra_data"]) == {"discovered": True}


def test_undo_says_no_once_either_playlist_changed(db):
    a, b = _made(db, "A", ["One", "Two"]), _made(db, "B", ["Zero"])
    out = B.edit(db, a, "move", _pick(db, a, 1), dest=b, actor=1)
    up.add_tracks(db, b, [_song("New")])
    with pytest.raises(B.Changed, match="B changed since"):
        B.undo(db, out["undo"], 1)
    assert _titles(db, a) == ["Two"] and _titles(db, b) == ["Zero", "One", "New"]


def test_undo_is_the_one_who_did_its(db):
    pl = _made(db, "Mix", ["A", "B"])
    out = B.edit(db, pl, "remove", _pick(db, pl, 1), actor=1)
    with pytest.raises(B.Changed):
        B.undo(db, out["undo"], 2)
    assert _titles(db, pl) == ["B"]
    # someone who may edit it too, still not theirs to undo
    sam = db.create_profile(name="sam")
    collab.add_member(db, pl, 1, sam, "editor")
    with pytest.raises(B.Changed):
        B.undo(db, out["undo"], sam)
    assert _titles(db, pl) == ["B"]
    B.undo(db, out["undo"], 1)
    with pytest.raises(B.Changed, match="any more"):
        B.undo(db, out["undo"], 1)


def test_undo_lets_go_of_the_oldest_when_it_holds_a_lot(db, monkeypatch):
    monkeypatch.setattr(B, "UNDO_ROWS", 3)
    pl = _made(db, "Mix", list("ABCDEFG"))
    first = B.edit(db, pl, "remove", _pick(db, pl, 1, 2), actor=1)["undo"]
    second = B.edit(db, pl, "remove", _pick(db, pl, 1, 2, 3, 4), actor=1)["undo"]
    # the newest stays whatever its size: it's the one the toast offers
    assert list(B._undo) == [second] and first not in B._undo
    B.undo(db, second, 1)
    assert _titles(db, pl) == list("CDEFG")


def test_undo_goes_stale(db, monkeypatch):
    pl = _made(db, "Mix", ["A", "B"])
    out = B.edit(db, pl, "remove", _pick(db, pl, 1), actor=1)
    late = B.time.monotonic() + B.UNDO_FOR_S + 1
    monkeypatch.setattr(B.time, "monotonic", lambda: late)
    with pytest.raises(B.Changed):
        B.undo(db, out["undo"], 1)


# ── a mirror you arrange yourself ────────────────────────────────────────


def _curated(db, titles):
    pid = db.mirror_playlist(source="spotify", source_playlist_id="sp1", name="Radar",
                             tracks=[_song(t, source_track_id=f"id-{t}") for t in titles], profile_id=1)
    db.update_mirrored_playlist_preferences(pid, profile_id=1, curated=True)
    return db.get_mirrored_playlist(pid)


def test_a_source_song_taken_out_stays_out_until_undone(db):
    pl = _curated(db, ["A", "B", "C"])
    fresh = [_song(t, source_track_id=f"id-{t}") for t in ["A", "B", "C"]]

    def refresh():
        db.mirror_playlist(source="spotify", source_playlist_id="sp1", name="Radar", tracks=fresh, profile_id=1)
        return _titles(db, pl)

    out = B.edit(db, pl, "remove", _pick(db, pl, 2), actor=1)
    assert refresh() == ["A", "C"]
    # a refresh that changed nothing is no reason to say no
    B.undo(db, out["undo"], 1)
    assert _titles(db, pl) == ["A", "B", "C"]
    assert refresh() == ["A", "B", "C"]


def test_a_song_put_into_a_curated_mirror_is_yours(db):
    a, pl = _made(db, "A", ["Mine"]), _curated(db, ["A"])
    B.edit(db, a, "copy", _pick(db, a, 1), dest=pl, actor=1)
    db.mirror_playlist(source="spotify", source_playlist_id="sp1", name="Radar",
                       tracks=[_song("A", source_track_id="id-A")], profile_id=1)
    assert _titles(db, pl) == ["A", "Mine"]


# ── dates ────────────────────────────────────────────────────────────────


def test_a_song_from_before_dates_were_kept_never_gets_one_made_up(db):
    pl = _made(db, "Mix", ["A", "B"])
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlist_tracks SET added_at = NULL WHERE playlist_id = ?", (pl["id"],))
        conn.commit()
    up.add_tracks(db, pl, [_song("C")])
    up.reorder_tracks(db, pl, [3, 2, 1])
    B.edit(db, pl, "top", _pick(db, pl, 3), actor=1)
    dates = {r["track_name"]: r["added_at"] for r in _rows(db, pl)}
    assert dates["A"] is None and dates["B"] is None and dates["C"]
    mirror = _curated(db, ["X"])
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlist_tracks SET added_at = NULL WHERE playlist_id = ?", (mirror["id"],))
        conn.commit()
    db.mirror_playlist(source="spotify", source_playlist_id="sp1", name="Radar", profile_id=1,
                       tracks=[_song(t, source_track_id=f"id-{t}") for t in ("X", "Y")])
    dates = {r["track_name"]: r["added_at"] for r in _rows(db, mirror)}
    assert dates["X"] is None and dates["Y"]


def test_a_second_copys_missing_date_stays_missing(db):
    pl = _made(db, "Mix", ["Twin", "B", "Twin"])
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlist_tracks SET added_at = NULL WHERE playlist_id = ? AND position = 1",
                     (pl["id"],))
        conn.commit()
    up.reorder_tracks(db, pl, [2, 1, 3])
    assert [bool(r["added_at"]) for r in _rows(db, pl)] == [True, False, True]


def test_a_copied_song_is_dated_the_day_it_was_copied(db):
    a, b = _made(db, "A", ["One"]), _made(db, "B", [])
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlist_tracks SET added_at = '2020-01-01 00:00:00'")
        conn.commit()
    B.edit(db, a, "copy", _pick(db, a, 1), dest=b, actor=7)
    row = _rows(db, b)[0]
    assert row["added_at"] > "2026" and row["added_by_profile_id"] == 7


# ── the route ────────────────────────────────────────────────────────────


@pytest.fixture()
def people(db):
    kim, sam, ann, bob = (db.create_profile(name=n) for n in ("kim", "sam", "ann", "bob"))
    pl = _made(db, "Road trip", ["One", "Two", "Three"], who=kim)
    collab.add_member(db, pl, kim, sam, "editor")
    collab.add_member(db, pl, kim, ann, "viewer")
    return {"kim": kim, "sam": sam, "ann": ann, "bob": bob, "pl": pl}


def _client(db, monkeypatch, who):
    import api.user_playlists as mod
    monkeypatch.setattr(mod, "get_database", lambda: db)
    monkeypatch.setattr(mod, "get_current_profile_id", lambda: who)
    asked = []
    monkeypatch.setattr(mod, "_identify_soon", asked.append)
    app = Flask(__name__)

    @app.before_request
    def _stamp():
        g.is_admin = False

    app.register_blueprint(mod.create_blueprint())
    client = app.test_client()
    client.asked = asked
    return client


def _post(client, pl, **body):
    return client.post(f"/api/user-playlists/{pl['id']}/tracks/batch", json=body)


@pytest.mark.parametrize("who,code", [("kim", 200), ("sam", 200), ("ann", 403), ("bob", 404)])
def test_only_who_may_edit_edits(db, people, monkeypatch, who, code):
    pl = people["pl"]
    r = _post(_client(db, monkeypatch, people[who]), pl, action="remove", songs=_pick(db, pl, 2))
    assert r.status_code == code
    assert _titles(db, pl) == (["One", "Three"] if code == 200 else ["One", "Two", "Three"])
    if code == 200:
        assert collab.recent_activity(db, pl, limit=1)[0]["text"] == f"{who} removed 1 song"


def test_a_viewer_copies_out_and_never_moves(db, people, monkeypatch):
    pl, mine = people["pl"], _made(db, "Mine", [], who=people["ann"])
    c = _client(db, monkeypatch, people["ann"])
    assert _post(c, pl, action="move", songs=_pick(db, pl, 1), to=mine["id"]).status_code == 403
    r = _post(c, pl, action="copy", songs=_pick(db, pl, 1, 3), to=mine["id"])
    assert r.status_code == 200 and _titles(db, mine) == ["One", "Three"]
    assert _titles(db, pl) == ["One", "Two", "Three"]
    # the songs that went in get identified, like any other add
    assert c.asked == [mine["id"]]


def test_songs_never_go_into_a_playlist_that_isnt_yours_to_edit(db, people, monkeypatch):
    pl, theirs = people["pl"], _made(db, "Theirs", [], who=people["bob"])
    c = _client(db, monkeypatch, people["ann"])
    mine = _made(db, "Mine", ["Song"], who=people["ann"])
    assert _post(c, mine, action="move", songs=_pick(db, mine, 1), to=theirs["id"]).status_code == 404
    assert _post(c, mine, action="copy", songs=_pick(db, mine, 1), to=pl["id"]).status_code == 403
    assert _titles(db, mine) == ["Song"] and _titles(db, theirs) == []


def test_a_mirror_gives_copies_and_takes_no_edits(db, monkeypatch):
    pid = db.mirror_playlist(source="spotify", source_playlist_id="sp1", name="Radar",
                             tracks=[_song("A"), _song("B")], profile_id=1)
    mirror, mine = db.get_mirrored_playlist(pid), _made(db, "Mine", [])
    c = _client(db, monkeypatch, 1)
    assert _post(c, mirror, action="remove", songs=_pick(db, mirror, 1)).status_code == 404
    assert _post(c, mirror, action="copy", songs=_pick(db, mirror, 1), to=mine["id"]).status_code == 200
    assert _titles(db, mine) == ["A"] and _titles(db, mirror) == ["A", "B"]
    # someone else's mirror isn't there at all
    other = _client(db, monkeypatch, 2)
    theirs = _made(db, "Theirs", [], who=2)
    assert _post(other, mirror, action="copy", songs=_pick(db, mirror, 1), to=theirs["id"]).status_code == 404


def test_a_member_who_hides_explicit_songs_cant_copy_them_out(db, people, monkeypatch):
    pl = people["pl"]
    db.update_mirrored_track_extra_data(_rows(db, pl)[1]["id"], {"matched_data": {"explicit": True}})
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    mine = _made(db, "Mine", [], who=people["ann"])
    r = _post(_client(db, monkeypatch, people["ann"]), pl, action="copy", songs=_pick(db, pl, 1, 2, 3), to=mine["id"])
    assert [s["outcome"] for s in r.get_json()["songs"]] == ["copied", "hidden", "copied"]
    assert _titles(db, mine) == ["One", "Three"]


def test_the_undo_route(db, people, monkeypatch):
    pl = people["pl"]
    c = _client(db, monkeypatch, people["sam"])
    token = _post(c, pl, action="remove", songs=_pick(db, pl, 1, 2)).get_json()["undo"]
    r = c.post("/api/user-playlists/undo", json={"undo": token})
    assert r.status_code == 200 and r.get_json()["playlists"] == [pl["id"]]
    assert _titles(db, pl) == ["One", "Two", "Three"]
    token = _post(c, pl, action="remove", songs=_pick(db, pl, 1)).get_json()["undo"]
    # taken off the playlist meanwhile: it isn't theirs to change
    collab.set_role(db, pl, people["kim"], people["sam"], "viewer")
    r = c.post("/api/user-playlists/undo", json={"undo": token})
    assert r.status_code == 409 and "Road trip" in r.get_json()["error"]
    assert _titles(db, pl) == ["Two", "Three"]
    assert c.post("/api/user-playlists/undo", json={"undo": "made up"}).status_code == 409


@pytest.mark.parametrize("body", [
    {"action": "explode", "songs": [{}]}, {"action": "remove", "songs": "all"}, {"action": "remove", "songs": []},
    {"action": "copy", "songs": [{"position": 1, "key": "x"}]},
])
def test_a_bad_request_is_a_400(db, monkeypatch, body):
    pl = _made(db, "Mix", ["A"])
    assert _post(_client(db, monkeypatch, 1), pl, **body).status_code == 400
    assert _titles(db, pl) == ["A"]


def test_the_player_says_which_row_each_song_is(db, people):
    from core.player import playlists as P
    out = P.detail(db, people["kim"], people["pl"]["id"], scope="shared", hide_explicit=False)
    assert [s["key"] for s in out["songs"]] == [r["source_track_id"] for r in _rows(db, people["pl"])]
