"""shared playlists: roles, who added what, the activity line, and the guards.

every route a member can reach is driven as owner, editor, viewer and a
stranger. a stranger gets a 404 (a playlist they can't see looks missing), a
member without the role a 403. a mirror, Liked Songs and a request list can't
be shared at all.
"""

from __future__ import annotations

import sqlite3

import pytest
from flask import Flask, g

from core.playlists import collab
from core.playlists import user_playlists as up
from database import music_database as mdb_mod
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "music.db"))


def _profile(db, name):
    return db.create_profile(name=name)


@pytest.fixture()
def people(db):
    """owner kim, editor sam, viewer ann, stranger bob, and kim's shared playlist."""
    kim, sam, ann, bob = (_profile(db, n) for n in ("kim", "sam", "ann", "bob"))
    pid = up.create_playlist(db, kim, "Road trip")
    pl = db.get_mirrored_playlist(pid)
    up.add_tracks(db, pl, [_song("One"), _song("Two"), _song("Three")], actor=kim)
    collab.add_member(db, pl, kim, sam, "editor")
    collab.add_member(db, pl, kim, ann, "viewer")
    return {"kim": kim, "sam": sam, "ann": ann, "bob": bob, "pid": pid}


def _song(title, artist="Artist", **extra):
    return {"track_name": title, "artist_name": artist, **extra}


def _titles(db, pid):
    return [t["track_name"] for t in db.get_mirrored_playlist_tracks(pid)]


def _client(db, monkeypatch, profile_id, *, is_admin=False, blueprints=("user",), login_mode=False):
    import api.mirrored_playlists as mpl
    import api.user_playlists as upl
    monkeypatch.setattr(upl, "get_database", lambda: db)
    monkeypatch.setattr(upl, "get_current_profile_id", lambda: profile_id)
    monkeypatch.setattr(upl, "_identify_soon", lambda _pid: None)

    class _Cfg:
        base_dir = None

        def get(self, key, default=None):
            return login_mode if key == "security.require_login" else default

    monkeypatch.setattr(upl, "config_manager", _Cfg())
    monkeypatch.setattr(mpl, "get_database", lambda: db)
    monkeypatch.setattr(mpl, "get_current_profile_id", lambda: profile_id)
    # the list route reads the profile through api.helpers
    monkeypatch.setattr("core.profile_context.get_current_profile_id", lambda: profile_id)
    app = Flask(__name__)

    @app.before_request
    def _stamp():
        g.is_admin = is_admin

    if "user" in blueprints:
        app.register_blueprint(upl.create_blueprint())
    if "mirrored" in blueprints:
        app.register_blueprint(mpl.create_blueprint())
    return app.test_client()


# ── the schema ───────────────────────────────────────────────────────────


def test_an_existing_install_upgrades_and_keeps_its_playlists(tmp_path):
    """a db from before sharing: no member or activity table, no added-by or
    plays column. opening it adds them and every playlist and track stays."""
    path = str(tmp_path / "old.db")
    db = MusicDatabase(database_path=path)
    pid = up.create_playlist(db, 1, "Kept")
    up.add_tracks(db, db.get_mirrored_playlist(pid), [_song("One"), _song("Two")])
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE playlist_members")
    conn.execute("DROP TABLE playlist_activity")
    conn.execute("ALTER TABLE mirrored_playlist_tracks DROP COLUMN added_by_profile_id")
    conn.execute("ALTER TABLE mirrored_playlists DROP COLUMN private_plays")
    conn.commit()
    conn.close()
    # migrations run once per path per process: forget this one so it upgrades again
    mdb_mod._database_initialized_paths.clear()

    again = MusicDatabase(database_path=path)
    conn = sqlite3.connect(path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    track_cols = {r[1] for r in conn.execute("PRAGMA table_info(mirrored_playlist_tracks)")}
    playlist_cols = {r[1] for r in conn.execute("PRAGMA table_info(mirrored_playlists)")}
    conn.close()
    assert {"playlist_members", "playlist_activity"} <= tables
    assert {"idx_playlist_members_profile", "idx_playlist_activity_playlist"} <= indexes
    assert "added_by_profile_id" in track_cols and "private_plays" in playlist_cols
    assert _titles(again, pid) == ["One", "Two"]
    assert again.get_mirrored_playlist(pid)["private_plays"] is False


def test_the_lookups_use_their_indexes(db, people):
    conn = db._get_connection()
    try:
        by_profile = " ".join(str(r[-1]) for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT m.playlist_id, m.role FROM playlist_members m "
            "JOIN mirrored_playlists p ON p.id = m.playlist_id "
            "WHERE m.profile_id = ? AND m.role IN ('editor','viewer') AND p.profile_id != ?", (2, 2)))
        activity = " ".join(str(r[-1]) for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM playlist_activity WHERE playlist_id = ? "
            "ORDER BY id DESC LIMIT 5", (1,)))
    finally:
        conn.close()
    assert "idx_playlist_members_profile" in by_profile
    assert "idx_playlist_activity_playlist" in activity


# ── roles ────────────────────────────────────────────────────────────────


def test_roles(db, people):
    pl = db.get_mirrored_playlist(people["pid"])
    assert collab.role_of(db, pl, people["kim"]) == "owner"
    assert collab.role_of(db, pl, people["sam"]) == "editor"
    assert collab.role_of(db, pl, people["ann"]) == "viewer"
    assert collab.role_of(db, pl, people["bob"]) is None


@pytest.mark.parametrize("make", ["mirror", "liked", "request"])
def test_only_your_own_playlists_can_be_shared(db, people, make):
    kim, sam = people["kim"], people["sam"]
    if make == "mirror":
        pid = db.mirror_playlist(source="spotify", source_playlist_id="sp", name="Radar",
                                 tracks=[_song("One")], profile_id=kim)
    elif make == "liked":
        pid = up.like(db, kim, [_song("One")])["id"]
    else:
        pid = up.create_playlist(db, kim, "Get these", is_request_list=True)
    pl = db.get_mirrored_playlist(pid)
    with pytest.raises(collab.CollabError):
        collab.add_member(db, pl, kim, sam, "editor")
    # and a member row that got in anyway gives no access
    conn = db._get_connection()
    conn.execute("INSERT INTO playlist_members (playlist_id, profile_id, role, joined_at) "
                 "VALUES (?, ?, 'editor', '2026-01-01 00:00:00')", (pid, sam))
    conn.commit()
    conn.close()
    assert collab.role_of(db, pl, sam) is None


def test_only_the_owner_manages_members(db, people):
    pl = db.get_mirrored_playlist(people["pid"])
    with pytest.raises(collab.NotAllowed):
        collab.add_member(db, pl, people["sam"], people["bob"], "viewer")
    with pytest.raises(collab.NotAllowed):
        collab.set_role(db, pl, people["sam"], people["ann"], "editor")
    with pytest.raises(collab.NotAllowed):
        collab.remove_member(db, pl, people["sam"], people["ann"])
    # leaving is your own call
    assert collab.remove_member(db, pl, people["ann"], people["ann"]) is True
    assert collab.role_of(db, pl, people["ann"]) is None
    with pytest.raises(collab.CollabError):
        collab.remove_member(db, pl, people["kim"], people["kim"])


def test_the_guest_and_a_profile_without_music_cant_join(db, people, monkeypatch):
    pl = db.get_mirrored_playlist(people["pid"])
    monkeypatch.setattr("core.guest.is_guest", lambda pid, _db=None: pid == people["bob"])
    with pytest.raises(collab.CollabError, match="Guest"):
        collab.add_member(db, pl, people["kim"], people["bob"], "viewer")
    monkeypatch.setattr("core.guest.is_guest", lambda pid, _db=None: False)
    monkeypatch.setattr("core.permissions.can", lambda ctx, perm, context=None: False)
    with pytest.raises(collab.CollabError, match="music"):
        collab.add_member(db, pl, people["kim"], people["bob"], "viewer")
    assert people["bob"] not in {c["id"] for c in collab.candidates(db, pl)}


# ── the routes, by role ──────────────────────────────────────────────────

_EDITS = [
    ("post", "/tracks", {"tracks": [_song("Four")]}),
    ("post", "/tracks/remove", {"tracks": [_song("One")]}),
    ("delete", "/tracks/1", None),
    ("put", "/order", {"order": [3, 2, 1]}),
]


@pytest.mark.parametrize("method,path,body", _EDITS)
def test_an_editor_edits_the_songs(db, people, monkeypatch, method, path, body):
    c = _client(db, monkeypatch, people["sam"])
    r = getattr(c, method)(f"/api/user-playlists/{people['pid']}{path}", json=body)
    assert r.status_code == 200, r.get_json()


@pytest.mark.parametrize("method,path,body", _EDITS)
def test_a_viewer_cant_edit_the_songs(db, people, monkeypatch, method, path, body):
    before = _titles(db, people["pid"])
    c = _client(db, monkeypatch, people["ann"])
    r = getattr(c, method)(f"/api/user-playlists/{people['pid']}{path}", json=body)
    assert r.status_code == 403
    assert _titles(db, people["pid"]) == before


@pytest.mark.parametrize("method,path,body", _EDITS + [
    ("get", "/members", None),
    ("patch", "", {"description": "mine now"}),
    ("post", "/duplicate", {}),
    ("post", "/members", {"profile_id": 99, "role": "viewer"}),
])
def test_a_stranger_cant_tell_it_exists(db, people, monkeypatch, method, path, body):
    before = _titles(db, people["pid"])
    c = _client(db, monkeypatch, people["bob"])
    r = getattr(c, method)(f"/api/user-playlists/{people['pid']}{path}", json=body)
    assert r.status_code == 404
    assert _titles(db, people["pid"]) == before


@pytest.mark.parametrize("who", ["sam", "ann"])
def test_members_cant_change_the_playlist_itself(db, people, monkeypatch, who):
    c = _client(db, monkeypatch, people[who])
    base = f"/api/user-playlists/{people['pid']}"
    assert c.patch(base, json={"description": "x"}).status_code == 403
    assert c.post(f"{base}/members", json={"profile_id": people["bob"], "role": "viewer"}).status_code == 403
    assert c.patch(f"{base}/members/{people['kim']}", json={"role": "viewer"}).status_code == 403
    other = people["ann"] if who == "sam" else people["sam"]
    assert c.delete(f"{base}/members/{other}").status_code == 403
    assert db.get_mirrored_playlist(people["pid"])["description"] in (None, "")


def test_the_owner_shares_changes_roles_and_takes_people_off(db, people, monkeypatch):
    c = _client(db, monkeypatch, people["kim"])
    base = f"/api/user-playlists/{people['pid']}"
    got = c.get(f"{base}/members").get_json()
    assert got["role"] == "owner" and got["lists_profiles"] is True
    assert {m["name"]: m["role"] for m in got["members"]} == {"sam": "editor", "ann": "viewer"}
    assert [x["name"] for x in got["candidates"]] == ["Admin", "bob"]
    r = c.post(f"{base}/members", json={"profile_id": people["bob"], "role": "viewer"})
    assert r.status_code == 200 and "bob" in {m["name"] for m in r.get_json()["members"]}
    r = c.patch(f"{base}/members/{people['ann']}", json={"role": "editor"})
    assert {m["name"]: m["role"] for m in r.get_json()["members"]}["ann"] == "editor"
    r = c.delete(f"{base}/members/{people['bob']}")
    assert "bob" not in {m["name"] for m in r.get_json()["members"]}
    assert c.patch(f"{base}/members/{people['ann']}", json={"role": "boss"}).status_code == 400


def test_in_login_mode_a_member_adds_by_name_and_sees_no_list(db, people, monkeypatch):
    c = _client(db, monkeypatch, people["kim"], login_mode=True)
    base = f"/api/user-playlists/{people['pid']}"
    got = c.get(f"{base}/members").get_json()
    assert got["lists_profiles"] is False and got["candidates"] == []
    # an id would let a member walk them to see who's here
    r = c.post(f"{base}/members", json={"profile_id": people["bob"], "role": "viewer"})
    assert r.status_code == 400
    assert c.post(f"{base}/members", json={"name": "nobody", "role": "viewer"}).status_code == 400
    r = c.post(f"{base}/members", json={"name": "bob", "role": "viewer"})
    assert r.status_code == 200 and "bob" in {m["name"] for m in r.get_json()["members"]}


def test_a_member_leaves(db, people, monkeypatch):
    c = _client(db, monkeypatch, people["ann"])
    r = c.delete(f"/api/user-playlists/{people['pid']}/members/{people['ann']}")
    assert r.status_code == 200 and r.get_json()["left"] is True
    assert c.get(f"/api/user-playlists/{people['pid']}/members").status_code == 404
    owner = _client(db, monkeypatch, people["kim"])
    assert owner.delete(f"/api/user-playlists/{people['pid']}/members/{people['kim']}").status_code == 400


def test_a_viewer_copies_it_and_the_copy_is_theirs(db, people, monkeypatch):
    c = _client(db, monkeypatch, people["ann"])
    r = c.post(f"/api/user-playlists/{people['pid']}/duplicate", json={})
    assert r.status_code == 200
    copy = db.get_mirrored_playlist(r.get_json()["id"])
    assert int(copy["profile_id"]) == people["ann"]
    assert _titles(db, copy["id"]) == ["One", "Two", "Three"]


def test_covers_stay_with_the_owner(db, people, monkeypatch):
    c = _client(db, monkeypatch, people["sam"])
    r = c.put(f"/api/user-playlists/{people['pid']}/cover", json={"image_url": "https://x/y.jpg"})
    assert r.status_code == 404


# ── the mirrored routes ──────────────────────────────────────────────────


def test_a_member_opens_it_through_the_mirrored_detail(db, people, monkeypatch):
    for who, role in (("sam", "editor"), ("ann", "viewer")):
        c = _client(db, monkeypatch, people[who], blueprints=("mirrored",))
        r = c.get(f"/api/mirrored-playlists/{people['pid']}")
        assert r.status_code == 200
        body = r.get_json()
        assert body["my_role"] == role
        assert body["sharing"]["owner"]["name"] == "kim"
        assert body["sharing"]["me"] == people[who]
        assert {m["name"] for m in body["sharing"]["members"]} == {"sam", "ann"}
        assert [t["track_name"] for t in body["tracks"]] == ["One", "Two", "Three"]
    stranger = _client(db, monkeypatch, people["bob"], blueprints=("mirrored",))
    assert stranger.get(f"/api/mirrored-playlists/{people['pid']}").status_code == 404
    owner = _client(db, monkeypatch, people["kim"], blueprints=("mirrored",))
    assert owner.get(f"/api/mirrored-playlists/{people['pid']}").get_json()["my_role"] == "owner"


@pytest.mark.parametrize("who", ["sam", "ann", "bob"])
def test_the_playlists_own_routes_stay_the_owners(db, people, monkeypatch, who):
    c = _client(db, monkeypatch, people[who], blueprints=("mirrored",))
    base = f"/api/mirrored-playlists/{people['pid']}"
    assert c.patch(f"{base}/custom-name", json={"custom_name": "mine"}).status_code == 404
    assert c.patch(f"{base}/preferences", json={"private_plays": True}).status_code == 404
    assert c.delete(base).status_code == 404
    pl = db.get_mirrored_playlist(people["pid"])
    assert pl["private_plays"] is False and not pl.get("custom_name")


def test_my_playlists_lists_the_shared_ones_when_asked(db, people, monkeypatch):
    c = _client(db, monkeypatch, people["ann"], blueprints=("mirrored",))
    plain = c.get("/api/mirrored-playlists").get_json()
    assert people["pid"] not in {p["id"] for p in plain}
    rows = c.get("/api/mirrored-playlists?include_shared=1").get_json()
    shared = next(p for p in rows if p["id"] == people["pid"])
    assert shared["my_role"] == "viewer" and shared["owner_profile"]["name"] == "kim"
    assert shared["my_profile_id"] == people["ann"]
    owner_rows = _client(db, monkeypatch, people["kim"], blueprints=("mirrored",)).get(
        "/api/mirrored-playlists").get_json()
    assert next(p for p in owner_rows if p["id"] == people["pid"])["member_count"] == 2


def test_the_picker_offers_the_ones_you_can_edit(db, people):
    sam_names = {p["name"] for p in up.list_playlists(db, people["sam"])}
    ann_names = {p["name"] for p in up.list_playlists(db, people["ann"])}
    assert "Road trip" in sam_names and "Road trip" not in ann_names
    row = next(p for p in up.list_playlists(db, people["sam"]) if p["name"] == "Road trip")
    assert row["shared"] is True and row["owner_name"] == "kim"
    assert up.membership(db, people["sam"], [_song("One")])["playlists"] == {people["pid"]: 1}
    assert up.membership(db, people["ann"], [_song("One")])["playlists"] == {}


# ── who added what, and the activity line ────────────────────────────────


def test_each_song_remembers_who_added_it_through_every_edit(db, people, monkeypatch):
    c = _client(db, monkeypatch, people["sam"])
    c.post(f"/api/user-playlists/{people['pid']}/tracks", json={"tracks": [_song("Four")]})
    by = lambda: {t["track_name"]: t["added_by_profile_id"] for t in db.get_mirrored_playlist_tracks(people["pid"])}  # noqa: E731
    assert by() == {"One": people["kim"], "Two": people["kim"], "Three": people["kim"], "Four": people["sam"]}
    c.put(f"/api/user-playlists/{people['pid']}/order", json={"order": [4, 3, 2, 1]})
    c.delete(f"/api/user-playlists/{people['pid']}/tracks/2")
    assert by() == {"Four": people["sam"], "Two": people["kim"], "One": people["kim"]}


def test_the_activity_says_who_did_what(db, people, monkeypatch):
    c = _client(db, monkeypatch, people["sam"])
    base = f"/api/user-playlists/{people['pid']}"
    c.post(f"{base}/tracks", json={"tracks": [_song("Four")]})
    c.post(f"{base}/tracks", json={"tracks": [_song("Five"), _song("Six")]})
    got = c.get(f"{base}/members").get_json()
    texts = [a["text"] for a in got["activity"]]
    # a burst of adds is one line
    assert texts[0] == "You added 3 songs"
    owner_view = _client(db, monkeypatch, people["kim"]).get(f"{base}/members").get_json()
    assert owner_view["activity"][0]["text"] == "sam added 3 songs"
    assert "You added ann as a viewer" in [a["text"] for a in owner_view["activity"]]


def test_a_deleted_profiles_lines_keep_their_name(db, people):
    pl = db.get_mirrored_playlist(people["pid"])
    up.add_tracks(db, pl, [_song("Four")], actor=people["sam"])
    collab.remove_member(db, pl, people["kim"], people["sam"])
    assert db.delete_profile(people["sam"])
    assert collab.recent_activity(db, pl)[1]["text"] == "sam added 1 song"


def test_the_log_stays_short(db, people, monkeypatch):
    pl = db.get_mirrored_playlist(people["pid"])
    monkeypatch.setattr(collab, "ACTIVITY_MERGE_MINUTES", -1)
    for n in range(collab.ACTIVITY_KEEP + 10):
        collab.log(db, pl, people["kim"], "reordered")
    conn = db._get_connection()
    try:
        count = conn.execute("SELECT COUNT(*) FROM playlist_activity WHERE playlist_id = ?",
                             (people["pid"],)).fetchone()[0]
    finally:
        conn.close()
    assert count == collab.ACTIVITY_KEEP


# ── the owner's profile goes ─────────────────────────────────────────────


def test_the_longest_standing_editor_takes_it_over(db, people):
    pl = db.get_mirrored_playlist(people["pid"])
    late = _profile(db, "late")
    collab.add_member(db, pl, people["kim"], late, "editor")
    assert db.delete_profile(people["kim"])
    after = db.get_mirrored_playlist(people["pid"])
    assert after is not None and int(after["profile_id"]) == people["sam"]
    assert collab.role_of(db, after, people["sam"]) == "owner"
    assert collab.role_of(db, after, late) == "editor"
    assert collab.role_of(db, after, people["ann"]) == "viewer"
    assert _titles(db, people["pid"]) == ["One", "Two", "Three"]
    assert collab.recent_activity(db, after)[0]["text"] == "sam took over the playlist"


def test_with_only_viewers_it_goes_with_the_owner(db, people):
    pl = db.get_mirrored_playlist(people["pid"])
    collab.remove_member(db, pl, people["kim"], people["sam"])
    assert db.delete_profile(people["kim"])
    assert db.get_mirrored_playlist(people["pid"]) is None
    conn = db._get_connection()
    try:
        left = conn.execute("SELECT COUNT(*) FROM playlist_members WHERE playlist_id = ?",
                            (people["pid"],)).fetchone()[0]
    finally:
        conn.close()
    assert left == 0


def test_a_deleted_member_is_off_every_playlist(db, people):
    assert db.delete_profile(people["ann"])
    pl = db.get_mirrored_playlist(people["pid"])
    assert [m["name"] for m in collab.members(db, pl)["members"]] == ["sam"]


# ── what a member may see ────────────────────────────────────────────────


def test_a_kids_member_doesnt_see_the_owners_explicit_songs(db, people, monkeypatch):
    pl = db.get_mirrored_playlist(people["pid"])
    up.add_tracks(db, pl, [{"track_name": "Rude", "artist_name": "Artist"}], actor=people["kim"])
    rows = db.get_mirrored_playlist_tracks(people["pid"])
    rude = next(r for r in rows if r["track_name"] == "Rude")
    conn = db._get_connection()
    conn.execute("UPDATE mirrored_playlist_tracks SET extra_data = ? WHERE id = ?",
                 ('{"matched_data": {"explicit": true}}', rude["id"]))
    conn.commit()
    conn.close()
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    c = _client(db, monkeypatch, people["ann"], blueprints=("mirrored",))
    body = c.get(f"/api/mirrored-playlists/{people['pid']}").get_json()
    names = [t["track_name"] for t in body["tracks"]]
    assert names == ["One", "Two", "Three", "Hidden song"]
    assert body["hidden_count"] == 1 and body["tracks"][3]["position"] == 4
    # the owner sees their own playlist as it is
    owner = _client(db, monkeypatch, people["kim"], blueprints=("mirrored",))
    assert "Rude" in [t["track_name"] for t in owner.get(f"/api/mirrored-playlists/{people['pid']}").get_json()["tracks"]]


def test_the_player_lists_and_opens_a_shared_playlist(db, people):
    from core.player import playlists as P
    shelf = P.list_for(db, people["ann"])
    row = next(p for p in shelf["yours"] if p["id"] == people["pid"])
    assert row["role"] == "viewer" and row["shared_by"] == "kim"
    out = P.detail(db, people["ann"], people["pid"], scope="shared", hide_explicit=False)
    assert out is not None and out["role"] == "viewer"
    assert [s["title"] for s in out["songs"]] == ["One", "Two", "Three"]
    assert P.detail(db, people["bob"], people["pid"], scope="shared", hide_explicit=False) is None


def test_a_member_never_plays_the_owners_own_library_file(db, monkeypatch):
    """kim keeps her own library (#1199) and her playlist's rows name her
    tracks. a member on the shared library resolves only their own copies."""
    from core.discovery.playable import resolve_playable_tracks
    from core.library_scope import library_scope
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (1, 'Daft Punk', 'daft punk')")
    conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id) VALUES (10, 'Discovery', 1)")
    conn.execute("INSERT INTO lib2_tracks (id, title, album_id) VALUES (100, 'One More Time', 10)")
    conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary, file_state, owner_profile_id) "
                 "VALUES (100, '/kim/omt.flac', 1, 'active', 7)")
    conn.commit()
    conn.close()
    monkeypatch.setattr("core.library_scope.any_own_library_exists", lambda: True)
    wanted = [{"title": "One More Time", "artist": "Daft Punk", "library_track_id": "100"}]
    with library_scope("shared"):
        assert resolve_playable_tracks(db, wanted)["matched"] == 0
    with library_scope(7):
        out = resolve_playable_tracks(db, wanted)
    assert out["matched"] == 1 and out["tracks"][0]["file_path"] == "/kim/omt.flac"
