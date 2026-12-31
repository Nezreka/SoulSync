"""folders for playlists: they belong to the profile, hold playlists and other
folders, and never take a playlist with them."""

from __future__ import annotations

import sqlite3

import pytest

from core.player import playlists as shelf
from core.playlists import folders as F
from core.playlists import shelf_order as O
from core.playlists import user_playlists as up
from tests.playlists.test_shelf_order import _make, _mirror, _rows, client, db  # noqa: F401 - fixtures


def _in(db, who, *ids):  # noqa: F811
    rows = {r["id"]: r["folder_id"] for r in O.stamp(db, who, [{"id": i} for i in ids])}
    return [rows[i] for i in ids]


def test_folders_come_with_the_lists_by_name(db):  # noqa: F811
    a, b = _make(db, 1, "A", "B")
    m = _mirror(db, 1, "Discover")
    work = F.create(db, 1, "  work   songs ")
    gym = F.create(db, 1, "Gym", work["id"])
    F.put(db, 1, a, work["id"])
    F.put(db, 1, m, gym["id"])
    said = shelf.list_for(db, 1)
    assert said["folders"] == [{"id": gym["id"], "name": "Gym", "parent_id": work["id"]},
                               {"id": work["id"], "name": "work songs", "parent_id": None}]
    assert {p["id"]: p["folder_id"] for p in said["yours"] + said["mirrored"]} == {
        a: work["id"], b: None, m: gym["id"]}


def test_a_folder_keeps_the_pin_and_the_place(db):  # noqa: F811
    a, b = _make(db, 1, "A", "B")
    O.set_pinned(db, 1, a, True)
    O.save_order(db, 1, [b])
    f = F.create(db, 1, "F")["id"]
    F.put(db, 1, a, f)
    F.put(db, 1, b, f)
    O.set_pinned(db, 1, a, False)
    O.clear_order(db, 1)
    assert _in(db, 1, a, b) == [f, f]
    F.put(db, 1, a, None)
    F.put(db, 1, b, None)
    assert _rows(db, 1) == 0


def test_taking_a_folder_away_moves_whats_in_it_up(db):  # noqa: F811
    a, = _make(db, 1, "A")
    top = F.create(db, 1, "Top")["id"]
    mid = F.create(db, 1, "Mid", top)["id"]
    low = F.create(db, 1, "Low", mid)["id"]
    F.put(db, 1, a, mid)
    assert F.remove(db, 1, mid)
    assert _in(db, 1, a) == [top]
    assert {f["id"]: f["parent_id"] for f in F.listed(db, 1)} == {top: None, low: top}
    assert F.remove(db, 1, top)
    assert _in(db, 1, a) == [None] and _rows(db, 1) == 0
    assert not F.remove(db, 1, top)


def test_a_folder_cant_hold_itself(db):  # noqa: F811
    a = F.create(db, 1, "A")["id"]
    b = F.create(db, 1, "B", a)["id"]
    for parent in (a, b, 999, True, "1"):
        with pytest.raises(F.FolderError):
            F.change(db, 1, a, parent_id=parent)
    assert F.change(db, 1, b, parent_id=None, name="C") == {"id": b, "name": "C", "parent_id": None}


@pytest.mark.parametrize("name", [None, "", "   "])
def test_a_folder_needs_a_name(db, name):  # noqa: F811
    with pytest.raises(F.FolderError):
        F.create(db, 1, name)
    assert F.listed(db, 1) == []


def test_everyone_has_their_own_and_they_go_with_the_profile(db):  # noqa: F811
    a, = _make(db, 1, "A")
    mine = F.create(db, 1, "Mine")["id"]
    sam = db.create_profile(name="sam")
    theirs = F.create(db, sam, "Theirs")["id"]
    assert F.change(db, sam, mine, name="x") is None and not F.remove(db, sam, mine)
    assert F.put(db, sam, a, theirs) is None                    # not on their lists
    with pytest.raises(F.FolderError):
        F.put(db, 1, a, theirs)
    assert db.delete_profile(sam)
    assert F.listed(db, sam) == [] and len(F.listed(db, 1)) == 1


def test_liked_songs_stays_out_and_a_deleted_playlist_leaves_nothing(db):  # noqa: F811
    a, = _make(db, 1, "A")
    f = F.create(db, 1, "F")["id"]
    assert F.put(db, 1, up.liked_playlist(db, 1, create=True)["id"], f) is None
    F.put(db, 1, a, f)
    db.delete_mirrored_playlist(a)
    assert _rows(db, 1) == 0


def test_an_older_library_gets_the_column():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE playlist_order (profile_id INTEGER, playlist_id INTEGER, pin INTEGER, place INTEGER, "
                 "PRIMARY KEY (profile_id, playlist_id))")
    conn.execute("INSERT INTO playlist_order VALUES (1, 7, 0, NULL)")
    O.ensure_schema(conn.cursor())
    O.ensure_schema(conn.cursor())
    assert O._saved(conn, 1) == {7: (0, None, None)}


def test_over_the_wire(db, client):  # noqa: F811
    a, = _make(db, 1, "A")
    url = "/api/player/playlists/folders"
    made = client.post(url, json={"name": "Gym"}).get_json()["folder"]
    inner = client.post(url, json={"name": "Legs", "parent_id": made["id"]}).get_json()["folder"]
    assert client.get(url).get_json() == {"success": True, "folders": [made, inner]}
    assert client.put(f"/api/player/playlists/{a}/folder", json={"folder_id": inner["id"]}).get_json() == {
        "success": True, "folder_id": inner["id"]}
    assert client.patch(f"{url}/{inner['id']}", json={"name": "Arms"}).get_json()["folder"] == {
        "id": inner["id"], "name": "Arms", "parent_id": made["id"]}
    bad = client.patch(f"{url}/{made['id']}", json={"parent_id": inner["id"]})
    assert (bad.status_code, bad.get_json()["error"]) == (400, "A folder can't go inside itself.")
    assert client.post(url, json=["x"]).status_code == 400
    assert client.put(f"/api/player/playlists/{a}/folder", json={}).status_code == 400
    assert client.put("/api/player/playlists/999/folder", json={"folder_id": None}).status_code == 404
    assert client.delete(f"{url}/{made['id']}").status_code == 200
    assert client.delete(f"{url}/{made['id']}").status_code == 404
    client.who["pid"] = None
    assert client.post(url, json={"name": "x"}).status_code == 401
    assert client.get(url).status_code == 401
