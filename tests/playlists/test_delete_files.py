"""deleting a playlist with the files it downloaded: off unless asked, counts
what goes before anything does, keeps whatever something else wants or nobody
can be sure about, and moves the rest where it can be restored from."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask, g

from core.playlists import delete_files as D
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase
from tests.support.catalogue_seed import seed_album, seed_artist, seed_track

NOW = datetime.now(timezone.utc)
AFTER = (NOW + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
BEFORE = (NOW - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")


class _Cfg:
    def __init__(self, root, server="navidrome"):
        self.values = {"soulseek.transfer_path": str(root), "library.music_paths": [str(root)]}
        self.server = server

    def get(self, key, default=None):
        return self.values.get(key, default)

    def get_active_media_server(self):
        return self.server


@pytest.fixture()
def lib(tmp_path):
    root = tmp_path / "Music"
    root.mkdir()
    return root


@pytest.fixture()
def cfg(lib):
    return _Cfg(lib)


@pytest.fixture()
def db(tmp_path):
    D._reset_for_tests()
    out = MusicDatabase(database_path=str(tmp_path / "music.db"))
    _swept(out)
    yield out
    D._reset_for_tests()


def _swept(db, **over):
    db.mark_curation_sync({"complete": True, "expected_servers": ["navidrome"], "servers": ["navidrome"],
                           "failed": [], "users": 1, "rows": 0, **over})


def _tracks(*titles):
    return [{"track_name": t, "artist_name": "Artist", "source_track_id": f"sp-{t}"} for t in titles]


def _mirror(db, name="Mix", titles=("One", "Two"), who=1, sid=None):
    pk = db.mirror_playlist(source="spotify", source_playlist_id=sid or f"pl-{name}-{who}", name=name,
                            tracks=_tracks(*titles), profile_id=who)
    return db.get_mirrored_playlist(pk)


_n = {"n": 0}


def _file(db, lib, title, ctx="Mix", created=AFTER, origin="playlist", size=1000, library=True, path=None):
    """a downloaded song: the file, its library rows, and where it came from"""
    _n["n"] += 1
    n = _n["n"]
    where = path or lib / "Artist" / f"Album {n}" / f"{title}.flac"
    where.parent.mkdir(parents=True, exist_ok=True)
    where.write_bytes(b"x" * size)
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO library_history (event_type, origin, origin_context, file_path, title, artist_name, "
            "created_at, source_track_id) VALUES ('download',?,?,?,?,'Artist',?,?)",
            (origin, ctx, str(where), title, created, f"sp-{title}"))
        if library and path is None:
            artist = seed_artist(conn, server_id="ar1", name="Artist")
            album = seed_album(conn, server_id=f"al{n}", title=f"Album {n}", artist_id=artist)
            seed_track(conn, server_id=f"t{n}", title=title, album_id=album, artist_id=artist,
                       file_path=str(where), file_size=size)
        conn.commit()
    return where


def _track_of(db, path):
    with db._get_connection() as conn:
        return conn.execute("SELECT t.id, t.album_id FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id "
                            "WHERE f.path = ?", (str(path),)).fetchone()


def _look(db, cfg, *playlists, who=1, client_of=None):
    return D.preview(db, cfg, playlists, profile_id=who, client_of=client_of)


def _signal(db, path, **what):
    from core.library.expired_cleanup import path_suffix_key
    db.replace_curation_signals("navidrome", "ann", [{"track_key": path_suffix_key(str(path)), **what}])


# ── over the api ─────────────────────────────────────────────────────────

@pytest.fixture()
def client(db, cfg, monkeypatch):
    from api import mirrored_playlists as api
    who = {"id": 1, "admin": True}
    monkeypatch.setattr(api, "get_database", lambda: db)
    monkeypatch.setattr(api, "config_manager", cfg)
    monkeypatch.setattr(api, "_media_server_engine", None)
    monkeypatch.setattr(api, "get_current_profile_id", lambda: who["id"])
    app = Flask(__name__)

    @app.before_request
    def _who():
        g.profile_id = who["id"]
        g.is_admin = who["admin"]

    app.register_blueprint(api.create_blueprint())
    out = app.test_client()
    out.who = who
    return out


def _preview(client, *ids):
    return client.post("/api/mirrored-playlists/delete-preview", json={"ids": list(ids)}).get_json()


def test_the_files_go_to_the_deleted_folder_with_the_playlist(db, lib, client):
    pl = _mirror(db)
    one, two = _file(db, lib, "One", size=700), _file(db, lib, "Two", size=300)
    lyrics = one.with_suffix(".lrc")
    lyrics.write_text("la")
    seen = _preview(client, pl["id"])
    assert {k: seen[k] for k in ("allowed", "songs", "bytes", "kept", "reasons", "checking")} == {
        "allowed": True, "songs": 2, "bytes": 1000, "kept": 0, "reasons": {}, "checking": False}
    assert one.exists() and db.get_mirrored_playlist(pl["id"])  # only looked

    r = client.delete(f"/api/mirrored-playlists/{pl['id']}?files={seen['token']}")
    assert r.get_json() == {"success": True, "files": {"deleted": 2, "bytes": 1000, "failed": 0, "running": False}}
    assert db.get_mirrored_playlist(pl["id"]) is None
    assert not one.exists() and not two.exists() and not one.parent.exists()
    kept = sorted(p.name for p in (lib / ".deleted").rglob("*") if p.is_file() and p.suffix != ".json")
    assert kept == ["One.flac", "One.lrc", "Two.flac"]
    from core.library.deleted_quarantine import list_entries
    assert {e["source"] for e in list_entries(str(lib))["entries"]} == {"playlist_delete"}
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM library_history").fetchone()[0] == 0
        assert {r[0] for r in conn.execute("SELECT file_state FROM lib2_track_files")} <= {"deleted"}


def test_without_asking_a_delete_never_touches_a_file(db, lib, client):
    pl, other = _mirror(db), _mirror(db, "Other", ("Three",))
    one, three = _file(db, lib, "One"), _file(db, lib, "Three", ctx="Other")
    assert client.delete(f"/api/mirrored-playlists/{pl['id']}").get_json() == {"success": True}
    assert client.post("/api/mirrored-playlists/batch-delete", json={"ids": [other["id"]]}).get_json() == {
        "success": True, "deleted": [other["id"]], "not_deleted": []}
    assert one.exists() and three.exists()


def test_several_playlists_at_once(db, lib, client):
    a, b = _mirror(db, "A", ("One",)), _mirror(db, "B", ("One", "Two"))
    # each is the other's reason to keep it, and both go
    one, two = _file(db, lib, "One", ctx="A"), _file(db, lib, "Two", ctx="B")
    assert _preview(client, a["id"])["reasons"] == {"other_playlist": 1}
    seen = _preview(client, a["id"], b["id"])
    assert seen["songs"] == 2
    r = client.post("/api/mirrored-playlists/batch-delete",
                    json={"ids": [a["id"], b["id"]], "files": seen["token"]}).get_json()
    assert r["deleted"] == [a["id"], b["id"]] and r["files"]["deleted"] == 2
    assert not one.exists() and not two.exists()


def test_only_an_admin_may(db, lib, client):
    pl = _mirror(db, who=2)
    one = _file(db, lib, "One")
    token = _preview(client, pl["id"])["token"]
    client.who.update(id=2, admin=False)
    assert _preview(client, pl["id"]) == {"success": True, "allowed": False}
    for r in (client.delete(f"/api/mirrored-playlists/{pl['id']}?files={token}"),
              client.post("/api/mirrored-playlists/batch-delete", json={"ids": [pl["id"]], "files": token})):
        assert r.status_code == 403
    assert one.exists() and db.get_mirrored_playlist(pl["id"])
    # the playlist alone is still theirs to delete
    assert client.delete(f"/api/mirrored-playlists/{pl['id']}").status_code == 200


def test_an_old_or_wrong_token_deletes_nothing(db, lib, client, monkeypatch):
    pl, other = _mirror(db), _mirror(db, "Other", ("Three",))
    one = _file(db, lib, "One")
    token = _preview(client, pl["id"])["token"]

    def refused(ids, token):
        r = client.post("/api/mirrored-playlists/batch-delete", json={"ids": ids, "files": token})
        return r.status_code == 409 and "out of date" in r.get_json()["error"]

    assert refused([pl["id"]], "made-up")
    assert refused([other["id"]], token)
    assert refused([pl["id"], other["id"]], token)
    client.who["id"] = 3
    assert refused([pl["id"]], token)
    client.who["id"] = 1
    with monkeypatch.context() as m:
        m.setattr(D, "TOKEN_TTL", -1.0)
        assert refused([pl["id"]], token)
    assert one.exists() and db.get_mirrored_playlist(pl["id"]) and db.get_mirrored_playlist(other["id"])
    assert client.delete(f"/api/mirrored-playlists/{pl['id']}?files={token}").status_code == 200
    # and it works once
    with pytest.raises(D.DeleteFilesError):
        D.claim(token, [pl["id"]], profile_id=1)


def test_bad_ids_and_someone_elses(db, client):
    for ids in (None, [], ["x"], list(range(501))):
        assert client.post("/api/mirrored-playlists/delete-preview", json={"ids": ids}).status_code == 400
    assert client.post("/api/mirrored-playlists/delete-preview", json={"ids": [99]}).status_code == 404


# ── what stays ───────────────────────────────────────────────────────────

def test_a_playlist_that_downloaded_nothing(db, cfg):
    asked = []
    _swept(db, complete=False)  # likes would have to be read first
    got = _look(db, cfg, _mirror(db), client_of=lambda s: asked.append(s))
    assert got == {"songs": 0, "bytes": 0, "kept": 0, "reasons": {}, "checking": False, "token": None}
    assert asked == []


def test_another_playlist_wants_it(db, lib, cfg):
    pl = _mirror(db, titles=("One", "Two", "Three", "Four"))
    for t in ("One", "Two", "Three", "Four"):
        _file(db, lib, t)
    _mirror(db, "Hers", ("One",), who=2)
    mine = up.create_playlist(db, 1, "Made here")
    # the same song under a longer name counts, like the playlists themselves
    up.add_tracks(db, db.get_mirrored_playlist(mine), [
        {"track_name": "Two (Remastered 2011)", "artist_name": "Artist, Friend"}])
    up.like(db, 3, [{"track_name": "Three", "artist_name": "Artist"}])
    got = _look(db, cfg, pl)
    assert (got["songs"], got["reasons"]) == (1, {"other_playlist": 3})


def test_somebody_liked_or_rated_it(db, lib, cfg):
    from core.subsonic import store
    pl = _mirror(db, titles=("One", "Two", "Three", "Four"))
    server, rated, low, album = (_file(db, lib, t) for t in ("One", "Two", "Three", "Four"))
    _signal(db, server, favorite=True)
    with db._get_connection() as conn:
        store.ensure_tables(conn.cursor())
        conn.executemany("INSERT INTO subsonic_ratings (profile_id, kind, item_id, rating) VALUES (2,'song',?,?)",
                         [(_track_of(db, rated)[0], 4), (_track_of(db, low)[0], 2)])
        conn.execute("INSERT INTO subsonic_stars (profile_id, kind, item_id) VALUES (2,'al',?)",
                     (_track_of(db, album)[1],))
        conn.commit()
    got = _look(db, cfg, pl)
    assert (got["songs"], got["reasons"]) == (1, {"liked": 3})


def test_the_library_had_it_or_picked_it(db, lib, cfg):
    pl = _mirror(db, titles=("One", "Two", "Three", "Four"))
    one = _file(db, lib, "One")
    _file(db, lib, "Uno", origin=None, ctx=None, path=one)      # downloaded by hand onto the same file
    _file(db, lib, "Two")
    _file(db, lib, "Two", origin=None, ctx=None)                # and once by hand to another
    picked = _file(db, lib, "Three")
    _file(db, lib, "Four")
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_monitor_rules (entity_type, entity_id, profile_id, monitored, provenance) "
                     "VALUES ('album', ?, 1, 1, 'user_explicit')", (_track_of(db, picked)[1],))
        conn.commit()
    got = _look(db, cfg, pl)
    assert (got["songs"], got["reasons"]) == (1, {"library": 3})


def test_something_is_still_getting_it(db, lib, cfg, monkeypatch):
    from core import runtime_state
    pl = _mirror(db, titles=("One", "Two", "Three"))
    for t in ("One", "Two", "Three"):
        _file(db, lib, t)
    monkeypatch.setattr(runtime_state, "download_tasks", {
        "a": {"status": "downloading", "track_info": {"name": "One", "artists": [{"name": "Artist"}]}},
        "b": {"status": "completed", "track_info": {"name": "Three", "artists": ["Artist"]}}})
    monkeypatch.setattr(db, "get_wishlisted_ids", lambda ids, **_k: {"sp-Two"} & set(ids), raising=False)
    got = _look(db, cfg, pl)
    assert (got["songs"], got["reasons"]) == (1, {"busy": 2})


def test_not_certain_this_playlist_brought_it(db, lib, cfg):
    pl = _mirror(db, titles=("One", "Two"))
    _file(db, lib, "One", created=BEFORE)  # there before the playlist was
    two = _file(db, lib, "Two")
    assert _look(db, cfg, pl)["reasons"] == {"unsure": 1}
    # another playlist goes by the same name: whose download was it?
    twin = _mirror(db, "mix", ("Nine",), who=2)
    assert _look(db, cfg, pl)["reasons"] == {"unsure": 2}
    db.delete_mirrored_playlist(twin["id"])
    # the library was rebuilt since: what was played or liked is gone with it
    db.set_preference("library_rebuilt_at", (NOW + timedelta(days=1)).isoformat())
    got = _look(db, cfg, pl)
    assert (got["songs"], got["reasons"], got["token"]) == (0, {"unsure": 2}, None)
    assert two.exists()


def test_a_file_the_server_only_guessed_at_stays(db, lib, cfg, monkeypatch):
    pl = _mirror(db, titles=("One",))
    one = _file(db, lib, "One")
    monkeypatch.setattr(D, "resolve_library_file_path", lambda *_a, **_k: str(one))
    monkeypatch.setattr("core.library2.file_delete.fuzzy_resolved_path_is_deletable", lambda *_a: False)
    assert _look(db, cfg, pl)["reasons"] == {"unsure": 1}


def test_files_that_are_gone_already_are_not_counted(db, lib, cfg):
    pl = _mirror(db)
    _file(db, lib, "One").unlink()
    _file(db, lib, "Two")
    assert _look(db, cfg, pl)["songs"] == 1


def test_another_playlists_downloads_are_left_alone(db, lib, cfg):
    pl = _mirror(db, titles=("One",))
    _file(db, lib, "One")
    _file(db, lib, "Zed", ctx="Somewhere else")
    _file(db, lib, "Watched", ctx="Mix", origin="watchlist")
    got = _look(db, cfg, pl)
    assert (got["songs"], got["kept"]) == (1, 0)


# ── the media server's side ──────────────────────────────────────────────

@pytest.mark.parametrize(("names", "goes"), [
    (["Mix"], True),            # its own copy of this playlist
    ([], True),                 # only playlists that fill themselves
    (["Mix", "Party"], False),  # somebody put it in another one
    (None, False),              # a sweep that didn't say which
])
def test_being_in_the_servers_copy_of_it_is_no_reason(db, lib, cfg, names, goes):
    pl = _mirror(db, titles=("One",))
    one = _file(db, lib, "One")
    _signal(db, one, in_playlist=True, playlists=names)
    got = _look(db, cfg, pl)
    assert (got["songs"], got["reasons"]) == ((1, {}) if goes else (0, {"liked": 1}))


def test_likes_nobody_could_read_keep_everything(db, lib, cfg):
    pl = _mirror(db)
    _file(db, lib, "One")
    _swept(db, complete=False, failed=["navidrome"])

    class Down:
        def get_curation_signals(self, users=None):
            raise RuntimeError("down")

    asked = []

    def client_of(server):
        asked.append(server)
        return Down()

    got = _look(db, cfg, pl, client_of=client_of)
    assert (got["songs"], got["reasons"], got["token"]) == (0, {"likes_unknown": 1}, None)
    # and it isn't asked again on every open
    _look(db, cfg, pl, client_of=client_of)
    assert asked == ["navidrome"]


def test_likes_are_read_when_what_is_stored_is_old(db, lib, cfg):
    pl = _mirror(db)
    one = _file(db, lib, "One")
    _file(db, lib, "Two")
    _swept(db, complete=False)
    go, reading = threading.Event(), threading.Event()

    class Server:
        def get_curation_signals(self, users=None):
            reading.set()
            go.wait(10)
            return {"ann": [{"path": str(one), "favorite": True}]}

    with pytest.MonkeyPatch.context() as m:
        m.setattr(D.likes_state, "__defaults__", (None, 0.01))
        got = _look(db, cfg, pl, client_of=lambda _s: Server())
        assert got["checking"] is True and got["token"] is None and got["songs"] == 0
    assert reading.wait(5)
    go.set()
    got = _look(db, cfg, pl, client_of=lambda _s: Server())
    assert (got["checking"], got["songs"], got["reasons"]) == (False, 1, {"liked": 1})


def test_a_job_told_to_ignore_likes_doesnt_decide_here(db, lib, cfg):
    pl = _mirror(db, titles=("One",))
    _signal(db, _file(db, lib, "One"), favorite=True)
    cfg.values["repair.jobs.expired_download_cleaner.settings"] = {"use_curation_signals": False}
    assert _look(db, cfg, pl)["reasons"] == {"liked": 1}


# ── between the dialog and the delete ────────────────────────────────────

def test_it_looks_again_before_deleting(db, lib, client):
    pl = _mirror(db, titles=("One", "Two", "Three"))
    one, two = _file(db, lib, "One"), _file(db, lib, "Two")
    token = _preview(client, pl["id"])["token"]
    _mirror(db, "Newer", ("One",))      # somebody added it meanwhile
    three = _file(db, lib, "Three")     # and this one was never shown
    r = client.delete(f"/api/mirrored-playlists/{pl['id']}?files={token}").get_json()
    assert r["files"]["deleted"] == 1
    assert one.exists() and three.exists() and not two.exists()


def test_a_file_that_wont_move_stays_and_is_counted(db, lib, client, monkeypatch):
    pl = _mirror(db)
    one, two = _file(db, lib, "One"), _file(db, lib, "Two")
    real = __import__("shutil").move

    def move(src, dest):
        if "One" in src:
            raise PermissionError("in use")
        return real(src, dest)

    monkeypatch.setattr("core.library.deleted_quarantine.shutil.move", move)
    token = _preview(client, pl["id"])["token"]
    r = client.delete(f"/api/mirrored-playlists/{pl['id']}?files={token}").get_json()
    assert r["files"] == {"deleted": 1, "bytes": 1000, "failed": 1, "running": False}
    assert one.exists() and not two.exists()
    assert _track_of(db, one)
    with db._get_connection() as conn:
        assert [r[0] for r in conn.execute("SELECT title FROM library_history")] == ["One"]


def test_two_downloads_of_one_file_are_one_song(db, lib, client):
    pl = _mirror(db, titles=("One",))
    one = _file(db, lib, "One")
    _file(db, lib, "One", path=one)
    seen = _preview(client, pl["id"])
    assert (seen["songs"], seen["bytes"]) == (1, 1000)
    client.delete(f"/api/mirrored-playlists/{pl['id']}?files={seen['token']}")
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM library_history").fetchone()[0] == 0


def test_a_long_one_goes_on_by_itself_and_says_when_its_done(db, lib, cfg, monkeypatch):
    from core import runtime_state
    pl = _mirror(db, titles=("One",))
    one = _file(db, lib, "One")
    names, ids = D.names_of(db, cfg, [pl]), None
    token = _look(db, cfg, pl)["token"]
    ids = D.claim(token, [pl["id"]], profile_id=1)
    go, told = threading.Event(), threading.Event()
    real = D._take
    monkeypatch.setattr(D, "_take", lambda *a: go.wait(10) and real(*a))
    said = []

    def tell(_icon, title, text, show_toast=True):
        said.append((title, text, show_toast))
        told.set()

    monkeypatch.setattr(runtime_state, "add_activity_item", tell)
    db.delete_mirrored_playlist(pl["id"])
    got = D.start(db, cfg, [pl], names, ids, transfer_folder=str(lib), wait=0.05)
    assert got == {"deleted": 0, "bytes": 0, "failed": 0, "running": True}
    go.set()
    assert told.wait(10)
    assert said == [("Playlist files deleted", "Deleted 1 song with Mix", True)]
    assert not one.exists()
