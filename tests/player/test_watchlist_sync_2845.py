"""#2845: the player watchlist kept in step with each profile's own plex
watchlist or jellyfin / emby favorites.

the store and the sync run on throwaway sqlite files; the services are
fakes (the adapters get canned http answers), so nothing reaches plex.tv or
a media server, and nothing on the video side is asked for or downloaded.
"""

from __future__ import annotations

import sqlite3

import pytest
from flask import Flask

import api.player as player_api
from core.player import watchlist
from core.player import watchlist_remotes as R
from core.player import watchlist_sync as S
from core.player.watchlist_sync import Title


@pytest.fixture
def db(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


class VideoDB:
    def __init__(self, path):
        self.path = str(path)
        conn = self._get_connection()
        conn.executescript("""
            CREATE TABLE movies (id INTEGER PRIMARY KEY, title TEXT, year INTEGER, tmdb_id INTEGER);
            CREATE TABLE shows (id INTEGER PRIMARY KEY, title TEXT, year INTEGER, tmdb_id INTEGER);
        """)
        conn.commit()
        conn.close()

    def _get_connection(self):
        return sqlite3.connect(self.path)

    def add(self, table, lib_id, title, tmdb, year=None):
        conn = self._get_connection()
        conn.execute(f"INSERT INTO {table} (id, title, year, tmdb_id) VALUES (?, ?, ?, ?)",
                     (lib_id, title, year, tmdb))
        conn.commit()
        conn.close()


@pytest.fixture
def vdb(tmp_path):
    return VideoDB(tmp_path / "video.db")


@pytest.fixture
def lib(vdb):
    return S.Library(lambda: vdb)


class FakeRemote:
    """a service list: holds titles by (kind, tmdb); knows only `catalog`"""

    def __init__(self, titles=(), catalog=None, can_remove=True, fail=False):
        self.titles = {t.ident: t for t in titles}
        self.catalog = catalog          # None: knows every title
        self.can_remove = can_remove
        self.fail = fail
        self.added, self.removed = [], []

    def fetch(self):
        if self.fail:
            raise RuntimeError("plex is down")
        return list(self.titles.values())

    def add(self, t):
        if self.catalog is not None and t.ident not in self.catalog:
            return None
        key = f"k{t.tmdb}"
        self.titles[t.ident] = Title(t.kind, t.tmdb, t.title, t.year, "", key)
        self.added.append(t.ident)
        return key

    def remove(self, t):
        self.titles.pop(t.ident, None)
        self.removed.append(t.ident)


def _link(db, pid=1, service="plex", direction="import"):
    S.connect(db, pid, service, account_name="me", token_source="server")
    S.update(db, pid, service, direction=direction)


def _sync(db, remote, lib, pid=1, service="plex", **kw):
    return S.run(db, pid, service, remote_for=lambda link: remote, library=lib, **kw)


def _ids(db, pid=1):
    return {(i["item_type"], i["item_id"]) for i in watchlist.list_items(db, pid)}


def T(kind, tmdb, title="", year=None, key=""):
    return Title(kind, tmdb, title or f"t{tmdb}", year, "", key or f"k{tmdb}")


# ── the store: titles you don't own, by tmdb id ──────────────────────────

def test_a_title_you_dont_own_is_saved_by_its_tmdb_id(db):
    row = watchlist.add(db, 1, "movie", "tmdb:603", {"title": "The Matrix", "subtitle": "1999"})
    assert row["item_id"] == "tmdb:603"
    assert watchlist.tmdb_of("tmdb:603") == 603
    assert watchlist.tmdb_of("42") is None


@pytest.mark.parametrize("kind,ident", [("youtube", "tmdb:603"), ("movie", "tmdb:abc"), ("movie", "tmdb:0")])
def test_a_bad_tmdb_item_is_refused(db, kind, ident):
    with pytest.raises(watchlist.WatchlistError):
        watchlist.add(db, 1, kind, ident)


def test_once_owned_it_goes_out_under_its_library_id(db, vdb, lib):
    watchlist.add(db, 1, "movie", "tmdb:603", {"title": "The Matrix"})
    watchlist.add(db, 1, "movie", "tmdb:680")
    vdb.add("movies", 7, "The Matrix", 603)
    items = watchlist.resolve_owned(watchlist.list_items(db, 1), lib.library_for)
    got = {(i["item_id"], i.get("tmdb_id")) for i in items}
    assert got == {("7", 603), ("tmdb:680", 680)}


def test_on_the_list_twice_the_library_row_stands(db, vdb, lib):
    watchlist.add(db, 1, "movie", "7")
    watchlist.add(db, 1, "movie", "tmdb:603")
    vdb.add("movies", 7, "The Matrix", 603)
    items = watchlist.resolve_owned(watchlist.list_items(db, 1), lib.library_for)
    assert [i["item_id"] for i in items].count("7") == 1
    assert len(items) == 1


def test_remove_title_takes_every_form(db):
    watchlist.add(db, 1, "movie", "7")
    watchlist.add(db, 1, "movie", "tmdb:603")
    assert watchlist.remove_title(db, 1, "movie", 603, [7]) == 2
    assert _ids(db) == set()


# ── the decision ─────────────────────────────────────────────────────────

def test_a_first_sync_is_the_union_and_never_removes():
    local = {("movie", 1): T("movie", 1)}
    remote = {("movie", 2): T("movie", 2)}
    p = S.plan("both", local, remote, set(), {})
    assert [t.tmdb for t in p.local_add] == [2]
    assert [t.tmdb for t in p.remote_add] == [1]
    assert not p.local_remove and not p.remote_remove


def test_import_only_never_writes_to_the_service():
    p = S.plan("import", {("movie", 1): T("movie", 1)}, {}, set(), {})
    assert not p.remote_add and not p.remote_remove


def test_export_only_never_writes_here():
    p = S.plan("export", {}, {("movie", 2): T("movie", 2)}, set(), {})
    assert not p.local_add and not p.local_remove


def test_a_removal_there_comes_here_and_one_here_goes_there():
    both = {("movie", 1): T("movie", 1), ("movie", 2): T("movie", 2)}
    base_l, base_r = set(both), {k: "k" for k in both}
    p = S.plan("both", {("movie", 1): both[("movie", 1)]}, {("movie", 2): both[("movie", 2)]}, base_l, base_r)
    # 2 left here (goes off the service), 1 left the service (goes off here)
    assert [t.tmdb for t in p.remote_remove] == [2]
    assert [t.tmdb for t in p.local_remove] == [1]
    assert not p.local_add and not p.remote_add


def test_a_title_removed_here_doesnt_come_back_from_the_service():
    t = T("movie", 5)
    # removed here; still on the service, which hasn't changed
    p = S.plan("import", {}, {t.ident: t}, {t.ident}, {t.ident: "k5"})
    assert not p.local_add


def test_a_whole_list_emptying_holds_its_removals():
    titles = {("movie", i): T("movie", i) for i in range(1, 6)}
    p = S.plan("import", dict(titles), {}, set(titles), {k: "k" for k in titles})
    assert not p.local_remove
    assert p.held_local_removals == 5
    assert p.warnings
    forced = S.plan("import", dict(titles), {}, set(titles), {k: "k" for k in titles}, force=True)
    assert len(forced.local_remove) == 5


def test_a_few_removals_are_not_held():
    titles = {("movie", i): T("movie", i) for i in range(1, 6)}
    remote = {k: v for k, v in titles.items() if k[1] != 3}
    p = S.plan("import", dict(titles), remote, set(titles), {k: "k" for k in titles})
    assert [t.tmdb for t in p.local_remove] == [3]


# ── a run ────────────────────────────────────────────────────────────────

def test_import_brings_unowned_titles_by_tmdb_and_owned_by_library_id(db, vdb, lib):
    vdb.add("movies", 7, "Heat", 949, 1995)
    _link(db)
    remote = FakeRemote([T("movie", 949, "Heat", 1995), T("show", 1399, "Game of Thrones", 2011)])
    res = _sync(db, remote, lib)
    assert res["status"] == "ok"
    assert _ids(db) == {("movie", "7"), ("show", "tmdb:1399")}
    meta = next(i["meta"] for i in watchlist.list_items(db, 1) if i["item_id"] == "tmdb:1399")
    assert meta["title"] == "Game of Thrones"
    assert meta["href"] == "/player/title/show/1399"
    assert remote.added == [] and remote.removed == []


def test_a_second_run_with_nothing_changed_moves_nothing(db, lib):
    _link(db, direction="both")
    watchlist.add(db, 1, "movie", "tmdb:1", {"title": "a"})
    remote = FakeRemote([T("movie", 2)])
    _sync(db, remote, lib)
    before = (_ids(db), set(remote.titles))
    res = _sync(db, remote, lib)
    assert (_ids(db), set(remote.titles)) == before
    assert res["counts"]["added_here"] == res["counts"]["added_there"] == 0


def test_removed_on_plex_leaves_here_on_the_next_run(db, lib):
    _link(db)
    remote = FakeRemote([T("movie", 1), T("movie", 2)])
    _sync(db, remote, lib)
    remote.titles.pop(("movie", 1))
    _sync(db, remote, lib)
    assert _ids(db) == {("movie", "tmdb:2")}


def test_removed_here_leaves_plex_when_exporting(db, lib):
    _link(db, direction="both")
    remote = FakeRemote([T("movie", 1), T("movie", 2)])
    _sync(db, remote, lib)
    watchlist.remove(db, 1, "movie", "tmdb:1")
    _sync(db, remote, lib)
    assert remote.removed == [("movie", 1)]
    assert set(remote.titles) == {("movie", 2)}


def test_export_only_doesnt_undo_a_removal_on_the_service(db, lib):
    _link(db, direction="export")
    watchlist.add(db, 1, "movie", "tmdb:1", {"title": "a"})
    remote = FakeRemote()
    _sync(db, remote, lib)
    assert set(remote.titles) == {("movie", 1)}
    remote.titles.clear()             # removed on plex
    _sync(db, remote, lib)
    _sync(db, remote, lib)
    assert remote.titles == {}        # not pushed back
    assert _ids(db) == {("movie", "tmdb:1")}   # and not removed here


def test_a_service_that_cant_be_read_changes_nothing(db, lib):
    _link(db)
    watchlist.add(db, 1, "movie", "tmdb:1", {"title": "a"})
    res = _sync(db, FakeRemote(fail=True), lib)
    assert res["status"] == "error"
    assert _ids(db) == {("movie", "tmdb:1")}
    link = S.get_link(db, 1, "plex")
    assert "plex is down" in link["last_error"]
    assert link["last_ok"] is None


def test_an_emptied_plex_list_waits_for_sync_anyway(db, lib):
    _link(db)
    remote = FakeRemote([T("movie", i) for i in range(1, 6)])
    _sync(db, remote, lib)
    remote.titles.clear()
    res = _sync(db, remote, lib)
    assert len(_ids(db)) == 5
    assert res["counts"]["held"] == 5
    # still held next time: the old snapshot was kept
    assert _sync(db, remote, lib)["counts"]["held"] == 5
    _sync(db, remote, lib, force=True)
    assert _ids(db) == set()


def test_preview_moves_nothing(db, lib):
    _link(db, direction="both")
    watchlist.add(db, 1, "movie", "tmdb:1", {"title": "a"})
    remote = FakeRemote([T("movie", 2, "b")])
    res = _sync(db, remote, lib, dry_run=True)
    assert res["status"] == "preview" and res["first_sync"] is True
    assert [x["tmdb_id"] for x in res["to_watchlist"]] == [2]
    assert [x["tmdb_id"] for x in res["to_service"]] == [1]
    assert _ids(db) == {("movie", "tmdb:1")} and set(remote.titles) == {("movie", 2)}
    assert S.load_state(db, 1, "plex") == (set(), {}, set())


def test_a_title_the_server_doesnt_have_waits_and_goes_over_later(db, lib):
    _link(db, service="jellyfin", direction="export")
    watchlist.add(db, 1, "movie", "tmdb:1", {"title": "a"})
    remote = FakeRemote(catalog=set())
    res = _sync(db, remote, lib, service="jellyfin")
    assert res["counts"]["not_on_service"] == 1 and res["counts"]["waiting"] == 1
    remote.catalog = {("movie", 1)}       # the server got it
    res = _sync(db, remote, lib, service="jellyfin")
    assert set(remote.titles) == {("movie", 1)}
    assert res["counts"]["waiting"] == 0


def test_each_profile_syncs_only_its_own_list(db, lib):
    _link(db, pid=1)
    _link(db, pid=2)
    watchlist.add(db, 2, "movie", "tmdb:9", {"title": "theirs"})
    _sync(db, FakeRemote([T("movie", 1)]), lib, pid=1)
    assert _ids(db, 1) == {("movie", "tmdb:1")}
    assert _ids(db, 2) == {("movie", "tmdb:9")}


def test_relinking_another_account_starts_over(db, lib):
    _link(db)
    _sync(db, FakeRemote([T("movie", 1)]), lib)
    assert S.load_state(db, 1, "plex")[1]
    S.connect(db, 1, "plex", account_name="someone else", token_source="account")
    assert S.load_state(db, 1, "plex") == (set(), {}, set())
    assert S.get_link(db, 1, "plex")["direction"] == "import"


def test_disconnect_keeps_the_watchlist(db, lib):
    _link(db)
    _sync(db, FakeRemote([T("movie", 1)]), lib)
    assert S.disconnect(db, 1, "plex")
    assert _ids(db) == {("movie", "tmdb:1")}
    assert S.get_link(db, 1, "plex") is None


def test_a_deleted_profile_takes_its_links_and_token(db):
    S.connect(db, 4, "plex", account_name="x", token_enc="secret", token_source="account")
    db.delete_profile_data(4)
    assert S.get_link(db, 4, "plex") is None


# ── the worker ───────────────────────────────────────────────────────────

def test_the_worker_runs_due_links_and_nudged_exports(db, lib, monkeypatch):
    _link(db, pid=1, direction="export")
    remote = FakeRemote()
    calls = []
    monkeypatch.setattr(S, "run", lambda d, pid, svc, **kw: calls.append((pid, svc)))
    w = S.Worker(lambda: db, lambda link: remote, lambda: True)
    assert w.tick(now=10_000_000) == 0            # never synced: the first is the person's
    S._record(db, 1, "plex", ok=True, error=None, counts=None, synced=True)
    S._record(db, 1, "plex", ok=True, error=None, counts=None)
    assert w.tick(now=10**12) == 1                # confirmed and due
    S._record(db, 1, "plex", ok=True, error=None, counts=None)
    calls.clear()
    assert w.tick() == 0                           # just ran, nothing changed
    w.nudge(1)
    assert w.tick(now=10**12) == 1                 # an edit here goes over
    assert calls == [(1, "plex")]


def test_a_new_direction_waits_for_the_person_to_sync(db, lib):
    _link(db, direction="import")
    _sync(db, FakeRemote(), lib)
    assert S.get_link(db, 1, "plex")["synced_once"]
    S.update(db, 1, "plex", direction="both")
    assert not S.get_link(db, 1, "plex")["synced_once"]
    S.update(db, 1, "plex", auto=False)
    S.update(db, 1, "plex", direction="both")     # the same direction again: no reset needed
    w = S.Worker(lambda: db, lambda link: FakeRemote(), lambda: True)
    assert w.tick(now=10**12) == 0


def test_the_admin_switch_stops_the_worker(db):
    _link(db)
    w = S.Worker(lambda: db, lambda link: FakeRemote(), lambda: False)
    assert w.tick(now=10**12) == 0


# ── the services ─────────────────────────────────────────────────────────

class Resp:
    def __init__(self, data=None, status=200):
        self._data, self.status_code = data, status
        self.content = b"x" if data is not None else b""
        self.ok = status < 400

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class PlexSession:
    def __init__(self):
        self.puts = []

    def get(self, url, headers=None, params=None, timeout=None):
        assert headers["X-Plex-Token"] == "acct"
        if url.endswith("/library/sections/watchlist/all"):
            return Resp({"MediaContainer": {"totalSize": 3, "Metadata": [
                {"type": "movie", "title": "Heat", "year": 1995, "ratingKey": "abc",
                 "thumb": "https://metadata-static.plex.tv/p.jpg", "Guid": [{"id": "imdb://tt1"}, {"id": "tmdb://949"}]},
                {"type": "show", "title": "No Guids", "ratingKey": "def"},
                {"type": "movie", "title": "No Tmdb", "ratingKey": "ghi", "Guid": [{"id": "imdb://tt2"}]},
            ]}})
        if url.endswith("/library/metadata/def"):
            return Resp({"MediaContainer": {"Metadata": [{"Guid": [{"id": "tmdb://1399"}]}]}})
        if url.endswith("/library/search"):
            return Resp({"MediaContainer": {"SearchResults": [{"id": "external", "SearchResult": [
                {"Metadata": {"type": "movie", "title": "Heat", "year": 1986, "ratingKey": "wrong",
                              "Guid": [{"id": "tmdb://1"}]}},
                {"Metadata": {"type": "movie", "title": "Heat", "year": 1995, "ratingKey": "right",
                              "Guid": [{"id": "tmdb://949"}]}},
            ]}]}})
        raise AssertionError(url)

    def put(self, url, headers=None, params=None, timeout=None):
        self.puts.append((url.rsplit("/", 1)[-1], params["ratingKey"]))
        return Resp()


def test_plex_reads_the_watchlist_by_tmdb_id():
    titles = R.PlexWatchlist("acct", "cid", session=PlexSession()).fetch()
    got = {(t.kind, t.tmdb, t.key) for t in titles}
    # a title without guids in the list is looked up; one with no tmdb id is skipped
    assert got == {("movie", 949, "abc"), ("show", 1399, "def")}
    heat = next(t for t in titles if t.tmdb == 949)
    assert heat.poster.startswith("https://") and heat.year == 1995


def test_plex_add_finds_the_title_by_its_tmdb_id_not_its_name():
    s = PlexSession()
    key = R.PlexWatchlist("acct", "cid", session=s).add(Title("movie", 949, "Heat", 1995))
    assert key == "right"
    assert s.puts == [("addToWatchlist", "right")]


def test_plex_add_of_a_title_it_cant_confirm_writes_nothing():
    s = PlexSession()
    assert R.PlexWatchlist("acct", "cid", session=s).add(Title("movie", 77777, "Heat")) is None
    assert s.puts == []


def test_plex_turning_the_token_down_says_connect_again():
    class Denied(PlexSession):
        def get(self, *a, **k):
            return Resp({}, 401)
    with pytest.raises(S.SyncError, match="Connect Plex again"):
        R.PlexWatchlist("acct", "cid", session=Denied()).fetch()


class JellySession:
    def __init__(self, ignores_filter=False):
        self.calls = []
        self.ignores_filter = ignores_filter

    def request(self, method, url, headers=None, params=None, timeout=None):
        self.calls.append((method, url.split("/emby", 1)[-1]))
        assert headers["X-Emby-Token"] == "key"
        if method == "GET" and (params or {}).get("Filters") == "IsFavorite":
            return Resp({"TotalRecordCount": 2, "Items": [
                {"Type": "Movie", "Name": "Heat", "Id": "m1", "ProductionYear": 1995, "ProviderIds": {"Tmdb": "949"}},
                {"Type": "Episode", "Name": "skip", "Id": "e1", "ProviderIds": {"Tmdb": "5"}},
            ]})
        if method == "GET":
            items = [{"Type": "Movie", "Name": "Other", "Id": "m9", "ProviderIds": {"Tmdb": "1"}}]
            if not self.ignores_filter:
                items = [{"Type": "Movie", "Name": "Heat", "Id": "m1", "ProviderIds": {"tmdb": "949"}}]
            return Resp({"Items": items})
        return Resp()


def test_jellyfin_reads_favorites_movies_and_shows_only():
    titles = R.JellyfinFavorites("http://jf/emby", "key", "u1", session=JellySession()).fetch()
    assert [(t.kind, t.tmdb, t.key) for t in titles] == [("movie", 949, "m1")]


def test_jellyfin_add_favorites_the_matching_item():
    s = JellySession()
    assert R.JellyfinFavorites("http://jf/emby", "key", "u1", session=s).add(Title("movie", 949)) == "m1"
    assert ("POST", "/Users/u1/FavoriteItems/m1") in s.calls


def test_a_server_that_ignores_the_filter_never_favorites_the_wrong_title():
    s = JellySession(ignores_filter=True)
    assert R.JellyfinFavorites("http://jf/emby", "key", "u1", session=s).add(Title("movie", 949)) is None
    assert not any(m == "POST" for m, _ in s.calls)


def test_jellyfin_needs_the_profiles_user():
    with pytest.raises(S.SyncError, match="isn't set to a jellyfin"):
        R.JellyfinFavorites("http://jf", "key", "")


# ── the routes ───────────────────────────────────────────────────────────

@pytest.fixture
def client(db, vdb, monkeypatch):
    monkeypatch.setattr(player_api, "player_db", lambda: db)
    monkeypatch.setattr(player_api, "get_video_db", lambda: vdb)
    monkeypatch.setattr(R, "sync_allowed", lambda: True)
    monkeypatch.setattr(player_api, "_is_guest", lambda pid: False)
    monkeypatch.setattr(player_api, "_wl_view", lambda pid: [])
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    return app.test_client()


def _as(client, profile_id):
    with client.session_transaction() as sess:
        sess["profile_id"] = profile_id


def test_a_plex_pin_only_answers_the_profile_that_asked(client, monkeypatch):
    from core.security import plex_signin
    monkeypatch.setattr(R, "plex_client_id", lambda: "cid")
    monkeypatch.setattr(plex_signin, "start_pin", lambda cid, forward_url="": {"id": 555, "url": "https://plex"})
    monkeypatch.setattr(plex_signin, "check_pin", lambda cid, pin: "account-token")
    _as(client, 1)
    assert client.post("/api/player/watchlist/sync/plex/pin").get_json()["pin_id"] == 555
    _as(client, 2)
    r = client.post("/api/player/watchlist/sync/plex/pin/555")
    assert r.status_code == 404           # someone else's pin: no token for them


def test_a_profile_saves_an_unowned_title_and_deletes_it_by_library_id_later(client, db, vdb):
    _as(client, 1)
    r = client.put("/api/player/watchlist", json={"item_type": "movie", "item_id": "tmdb:603",
                                                  "meta": {"title": "The Matrix"}})
    assert r.status_code == 200
    vdb.add("movies", 7, "The Matrix", 603)
    items = client.get("/api/player/watchlist").get_json()["items"]
    assert [(i["item_id"], i["tmdb_id"]) for i in items] == [("7", 603)]
    # the client only knows it as 7 now: taking 7 off takes the tmdb row
    assert client.delete("/api/player/watchlist?item_type=movie&item_id=7").get_json()["removed"] is True
    assert watchlist.list_items(db, 1) == []


def test_only_an_admin_turns_the_feature_off(client, monkeypatch):
    monkeypatch.setattr(player_api, "_is_player_admin", lambda: False)
    _as(client, 1)
    assert client.put("/api/player/watchlist/sync/enabled", json={"enabled": False}).status_code == 403


def test_jellyfin_connect_without_a_user_says_who_sets_it(client, monkeypatch):
    monkeypatch.setattr(R, "jellyfin_user_for", lambda pid: "")
    _as(client, 1)
    r = client.post("/api/player/watchlist/sync/jellyfin/connect")
    assert r.status_code == 400 and "Profiles" in r.get_json()["error"]


def test_only_an_admin_can_use_the_servers_plex_account(client, monkeypatch):
    monkeypatch.setattr(player_api, "_is_player_admin", lambda: False)
    _as(client, 1)
    assert client.post("/api/player/watchlist/sync/plex/connect").status_code == 403


def test_sync_off_refuses_the_sync_routes(client, monkeypatch):
    monkeypatch.setattr(R, "sync_allowed", lambda: False)
    _as(client, 1)
    r = client.post("/api/player/watchlist/sync/plex/run", json={})
    assert r.status_code == 403 and r.get_json()["code"] == "watchlist_sync_off"


# ── a title saved before the library had it ──────────────────────────────

def test_a_title_saved_by_tmdb_id_counts_as_watchlisted_when_it_arrives(db, vdb):
    from core.player import notify_gen as G
    watchlist.add(db, 3, "movie", "tmdb:949", {"title": "Heat"})
    watchlist.add(db, 4, "movie", "8")
    vdb.add("movies", 7, "Heat", 949)
    vdb.add("movies", 8, "Ronin", 8195)
    got = G._watchlisted(G.Ctx(db, vdb, profiles=[]), "movie", [7, 8])
    assert got == {3: {7}, 4: {8}}
