"""mcp endpoint: the protocol for both client eras, and who can call what.

the protocol tests use core.mcp.protocol on its own. the seam tests go
through the real app, its gates and the replayed /api/v1 calls, with keys
held in memory so nothing reaches the real config.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from flask.testing import FlaskClient

from api import auth
from core.mcp import protocol
from core.mcp.tools import API_TOOLS, build_request, check_args, custom_tools


class Headers(dict):
    def get(self, key, default=None):
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return default


class Echo:
    name = "echo"

    def listing(self):
        return {"name": "echo", "inputSchema": {"type": "object"}}


def _server(result=None):
    return protocol.Server(name="soulsync", version="9", instructions="hi", tools=lambda: [Echo()],
                           call=lambda tool, args: result or protocol.tool_result({"got": args}))


def _send(server, msg, **headers):
    return server.handle(json.dumps(msg).encode(), Headers(headers))


MODERN_META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
               "io.modelcontextprotocol/clientCapabilities": {}}


# ---- protocol: the 2025 era ---------------------------------------------------

def test_initialize_echoes_a_version_we_speak_and_offers_ours_otherwise():
    s = _server()
    status, body = _send(s, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "c", "version": "1"}}})
    assert status == 200
    assert body["result"]["protocolVersion"] == "2025-06-18"
    assert body["result"]["capabilities"]["tools"] == {"listChanged": False}
    assert body["result"]["serverInfo"]["name"] == "soulsync"
    _, body = _send(s, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "1999-01-01"}})
    assert body["result"]["protocolVersion"] == "2025-11-25"


def test_notifications_and_stray_responses_get_202_and_no_body():
    s = _server()
    assert _send(s, {"jsonrpc": "2.0", "method": "notifications/initialized"}) == (202, None)
    assert _send(s, {"jsonrpc": "2.0", "id": 4, "result": {}}) == (202, None)


def test_legacy_list_and_call_have_no_modern_fields():
    s = _server()
    status, body = _send(s, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                         **{"MCP-Protocol-Version": "2025-11-25"})
    assert status == 200 and body["result"] == {"tools": [Echo().listing()]}
    _, body = _send(s, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "echo", "arguments": {"a": 1}}})
    assert body["result"]["structuredContent"] == {"got": {"a": 1}}
    assert "resultType" not in body["result"]


def test_legacy_errors_ride_a_200():
    status, body = _send(_server(), {"jsonrpc": "2.0", "id": 5, "method": "resources/list"})
    assert status == 200 and body["error"]["code"] == protocol.METHOD_NOT_FOUND


# ---- protocol: the 2026-07-28 era ---------------------------------------------

def test_modern_request_without_handshake_gets_result_type_and_server_info():
    status, body = _send(_server(), {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                                     "params": {"_meta": MODERN_META}},
                         **{"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"})
    assert status == 200
    assert body["result"]["resultType"] == "complete"
    assert body["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "soulsync"
    # the 2.x python sdk refuses a modern list without these (found smoking it live)
    assert body["result"]["ttlMs"] > 0 and body["result"]["cacheScope"] == "private"


def test_discover():
    _, body = _send(_server(), {"jsonrpc": "2.0", "id": "d", "method": "server/discover",
                                "params": {"_meta": MODERN_META}}, **{"MCP-Protocol-Version": "2026-07-28"})
    assert "2026-07-28" in body["result"]["supportedVersions"]
    assert "tools" in body["result"]["capabilities"]
    assert body["result"]["ttlMs"] > 0 and body["result"]["cacheScope"] == "private"


def test_header_and_body_versions_must_agree():
    status, body = _send(_server(), {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                                     "params": {"_meta": MODERN_META}}, **{"MCP-Protocol-Version": "2025-11-25"})
    assert status == 400 and body["error"]["code"] == protocol.HEADER_MISMATCH


def test_mcp_method_header_must_match_the_body():
    status, body = _send(_server(), {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                                     "params": {"_meta": MODERN_META}},
                         **{"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call"})
    assert status == 400 and body["error"]["code"] == protocol.HEADER_MISMATCH


def test_unsupported_version_lists_what_we_do_speak():
    meta = dict(MODERN_META, **{"io.modelcontextprotocol/protocolVersion": "2099-01-01"})
    status, body = _send(_server(), {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                                     "params": {"_meta": meta}}, **{"MCP-Protocol-Version": "2099-01-01"})
    assert status == 400 and body["error"]["code"] == protocol.UNSUPPORTED_VERSION
    assert body["error"]["data"]["requested"] == "2099-01-01"
    assert "2026-07-28" in body["error"]["data"]["supported"]


def test_modern_unknown_method_is_a_404():
    status, body = _send(_server(), {"jsonrpc": "2.0", "id": 1, "method": "prompts/list",
                                     "params": {"_meta": MODERN_META}}, **{"MCP-Protocol-Version": "2026-07-28"})
    assert status == 404 and body["error"]["code"] == protocol.METHOD_NOT_FOUND


@pytest.mark.parametrize("raw", [b"not json", b'[{"jsonrpc": "2.0", "id": 1, "method": "ping"}]',
                                 b'{"jsonrpc": "1.0", "id": 1, "method": "ping"}'])
def test_garbage_and_batches_are_refused(raw):
    status, body = _server().handle(raw, Headers())
    assert status == 400 and body["error"]["code"] in (protocol.PARSE_ERROR, protocol.INVALID_REQUEST)


def test_unknown_tool_is_invalid_params():
    _, body = _send(_server(), {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "nope"}})
    assert body["error"]["code"] == protocol.INVALID_PARAMS


def test_huge_results_are_cut_and_lose_structured_content():
    big = protocol.tool_result({"x": "a" * (protocol.MAX_TEXT + 10)})
    assert len(big["content"][0]["text"]) < protocol.MAX_TEXT + 200
    assert "structuredContent" not in big


# ---- tool definitions ----------------------------------------------------------

def _tool(name):
    return next(t for t in API_TOOLS if t.name == name)


def test_path_args_leave_the_body_and_get_quoted():
    method, path, query, body = build_request(_tool("cancel_download"), {"download_id": "a b", "username": "u"})
    assert (method, path, query, body) == ("POST", "/api/v1/downloads/a%20b/cancel", {}, {"username": "u"})
    method, path, query, body = build_request(_tool("search_library_tracks"), {"title": "x", "artist": ""})
    assert (path, query, body) == ("/api/v1/library/tracks", {"title": "x"}, None)


@pytest.mark.parametrize("bad", ["../settings", "a/b", "..", "a\\b"])
def test_an_id_cannot_walk_to_another_route(bad):
    assert check_args(_tool("get_library_artist"), {"artist_id": bad}) == "artist_id is not a valid id"


def test_check_args_catches_the_obvious():
    assert check_args(_tool("request_track"), {}) == "query is required"
    assert check_args(_tool("recently_added"), {"type": "songs"}).startswith("type must be one of")
    assert check_args(_tool("recently_added"), {"limit": "5"}) == "limit must be a whole number"
    assert check_args(_tool("recently_added"), {"bogus": 1}) == "unknown argument bogus"
    assert check_args(_tool("recently_added"), {"type": "albums", "limit": 5}) is None


@pytest.mark.parametrize("page", ["Support/API.md", "webui/static/docs-content/16-api.js"])
def test_the_docs_name_every_tool(page):
    import re
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / page).read_text(encoding="utf-8").replace("\\`", "`")
    text = text.split("claude mcp add", 1)[1].split("# Lidarr compatible API", 1)[0]
    tools = custom_tools(None, None) + API_TOOLS
    assert re.search(r"gets all (\d+) tools", text).group(1) == str(len(tools))
    assert [t.name for t in tools if f"`{t.name}`" not in text] == []


def test_nothing_that_can_wreck_a_library_is_a_tool():
    paths = {(t.method, t.path) for t in API_TOOLS}
    # settings go through the areas, which check them. never the raw write
    assert all(p.startswith("/settings/areas") for _, p in paths if p.startswith("/settings"))
    for method, prefix in [("POST", "/api-keys"), ("DELETE", "/profiles"), ("POST", "/profiles"),
                           ("POST", "/downloads/cancel-all"), ("DELETE", "/downloads/failed-blocklist"),
                           ("DELETE", "/retag/groups")]:
        assert not any(m == method and p.startswith(prefix) for m, p in paths), prefix
    # what can move or delete files says so, and nothing is done "for all"
    tools = {t.name: t for t in API_TOOLS}
    for name in ("fix_findings", "fix_finding", "run_maintenance_job", "revert_metadata", "undo_tag_write",
                 "delete_song_file", "change_settings", "remove_settings_item"):
        assert tools[name].destructive and not tools[name].read_only, name
    assert not tools["run_maintenance_checks"].read_only and "confirmed" not in tools["run_maintenance_checks"].schema["properties"]
    for name in ("fix_findings", "dismiss_findings", "reopen_findings"):
        ids = tools[name].schema["properties"]["ids"]
        assert set(tools[name].schema["properties"]) == {"ids"} and ids["minItems"] == 1 and ids["maxItems"] <= 100
    assert not any(p.endswith(("/bulk-fix", "/bulk", "/clear", "/purge")) for _, p in paths)
    # one file of one song, never a list, an album or an artist
    one = tools["delete_song_file"].schema
    assert one["required"] == ["track_id"] and one["properties"]["file_id"]["type"] == "integer"
    assert [t.name for t in API_TOOLS if "delete" in t.path] == ["delete_song_file", "list_deleted_files",
                                                                 "restore_deleted_files"]


# ---- through the real app ----------------------------------------------------------

web_server = pytest.importorskip('web_server')
import api.mcp as mcp_api  # noqa: E402


def _key(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


ADMIN_RAW, READ_RAW = 'sk_mcp-admin', 'sk_mcp-read'
KEYS = [{'id': 'a', 'key_hash': _key(ADMIN_RAW), 'label': 'claude', 'scope': 'admin'},
        {'id': 'r', 'key_hash': _key(READ_RAW), 'label': 'peek', 'scope': 'read'}]
ADMIN = {'Authorization': f'Bearer {ADMIN_RAW}'}
READ = {'Authorization': f'Bearer {READ_RAW}'}


@pytest.fixture
def app_state(monkeypatch):
    state = {'mcp.enabled': True}
    real_get = web_server.config_manager.get

    def get(name, default=None):
        if name == 'api_keys':
            return KEYS
        if name in state:
            return state[name]
        return real_get(name, default)

    monkeypatch.setattr(web_server.config_manager, 'get', get)
    monkeypatch.setattr(web_server.config_manager, 'set', lambda *a, **k: None)
    monkeypatch.setattr(auth, '_should_persist_usage', lambda *a, **k: False)
    client = web_server.app.test_client()
    with client.session_transaction() as s:
        s.clear()
    return client, state


def _rpc(client, method, params=None, headers=ADMIN, rid=1):
    msg = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        msg["params"] = params
    return client.post('/mcp', json=msg, headers={**headers, 'MCP-Protocol-Version': '2025-11-25'})


def _call(client, name, args=None, headers=ADMIN):
    resp = _rpc(client, "tools/call", {"name": name, "arguments": args or {}}, headers)
    return resp, resp.get_json()


def test_off_by_default_is_a_404(app_state):
    client, state = app_state
    state['mcp.enabled'] = False
    assert client.post('/mcp', json={}, headers=ADMIN).status_code == 404
    assert client.get('/mcp', headers=ADMIN).status_code == 404


def test_needs_a_key(app_state):
    client, _ = app_state
    resp = _rpc(client, "tools/list", headers={})
    assert resp.status_code == 401
    assert resp.headers.get('WWW-Authenticate', '').startswith('Bearer')


def test_get_is_405(app_state):
    client, _ = app_state
    assert client.get('/mcp', headers=ADMIN).status_code == 405


def test_admin_handshake_list_and_a_real_call(app_state):
    client, _ = app_state
    init = _rpc(client, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                       "clientInfo": {"name": "t", "version": "1"}})
    assert init.status_code == 200 and init.get_json()["result"]["serverInfo"]["name"] == "soulsync"
    tools = _rpc(client, "tools/list").get_json()["result"]["tools"]
    assert len(tools) == len(mcp_api.TOOLS)
    resp, body = _call(client, "get_library_stats")
    assert resp.status_code == 200
    assert body["result"]["isError"] is False, body
    assert "data" in body["result"]["structuredContent"]


def test_read_key_gets_in_but_only_sees_read_tools(app_state):
    client, _ = app_state
    resp = _rpc(client, "tools/list", headers=READ)
    assert resp.status_code == 200, resp.data  # the scope gate let the POST through
    names = {t["name"] for t in resp.get_json()["result"]["tools"]}
    assert "get_library_stats" in names and "find_album" in names
    for hidden in ("request_track", "request_album", "interactive_search", "download_result", "remove_from_wishlist", "search_music",
                   "video_calendar"):  # the calendar GET writes, read keys can't call it on v1 either
        assert hidden not in names, hidden
    _, body = _call(client, "get_library_stats", headers=READ)
    assert body["result"]["isError"] is False, body


def test_read_key_cannot_call_a_hidden_tool(app_state):
    client, _ = app_state
    _, body = _call(client, "request_track", {"query": "a - b"}, headers=READ)
    assert body["error"]["code"] == protocol.INVALID_PARAMS


def test_even_if_a_write_tool_leaked_to_a_read_key_the_api_refuses_it(app_state, monkeypatch):
    """the visibility filter is the first wall, the replayed key is the second."""
    client, _ = app_state
    monkeypatch.setattr(mcp_api, 'visible_tools', lambda scope: list(mcp_api.TOOLS))
    _, body = _call(client, "request_track", {"query": "a - b"}, headers=READ)
    result = body["result"]
    assert result["isError"] is True
    assert "read-only" in result["content"][0]["text"] and "403" in result["content"][0]["text"]


def test_a_foreign_origin_is_refused_and_our_own_is_fine(app_state):
    client, _ = app_state
    msg = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    evil = client.post('/mcp', json=msg, headers={**ADMIN, 'Origin': 'https://evil.example'})
    assert evil.status_code == 403
    own = client.post('/mcp', json=msg, headers={**ADMIN, 'Origin': 'http://localhost'})
    assert own.status_code == 200


def test_login_mode_does_not_lock_a_key_out(app_state):
    client, state = app_state
    state['security.require_login'] = True
    _, body = _call(client, "get_library_stats")
    assert body["result"]["isError"] is False, body


def test_api_errors_come_back_as_tool_errors_not_crashes(app_state):
    client, _ = app_state
    _, body = _call(client, "get_request_status", {"request_id": "does-not-exist"})
    assert body["result"]["isError"] is True
    assert "http 404" in body["result"]["content"][0]["text"]


def test_find_and_request_album_use_musicbrainz_and_the_shared_wishlist_add(app_state, monkeypatch):
    client, _ = app_state

    class FoundAlbum:
        id, name, artists, release_date, total_tracks, album_type = "rg-1", "OK Computer", ["Radiohead"], "1997", 12, "album"
        secondary_types, disambiguation = [], ""

    class MB:
        def search_albums(self, query, limit=10):
            assert query == "Radiohead - OK Computer"
            return [FoundAlbum()]

        def get_album(self, album_id, include_tracks=True):
            assert album_id == "rg-1"
            return {"id": "rg-1", "name": "OK Computer", "artists": [{"name": "Radiohead"}],
                    "tracks": [{"id": "t1", "name": "Airbag"}, {"id": "t2", "name": "Paranoid Android"}]}

    import core.metadata.registry as registry
    import core.wishlist.album_request as album_request
    monkeypatch.setattr(registry, 'get_musicbrainz_client', lambda: MB())
    seen = {}

    def fake_queue(album, artist, **kw):
        seen.update(album=album["name"], artist=artist["name"], **kw)
        return 2
    monkeypatch.setattr(album_request, 'queue_album_tracks', fake_queue)

    _, body = _call(client, "find_album", {"query": "Radiohead - OK Computer"})
    found = body["result"]["structuredContent"]["albums"][0]
    assert found["album_id"] == "rg-1" and found["tracks"] == 12

    _, body = _call(client, "request_album", {"album_id": found["album_id"]})
    out = body["result"]["structuredContent"]
    assert out["queued"] == 2 and out["tracks"] == 2
    assert seen["album"] == "OK Computer" and seen["artist"] == "Radiohead"
    assert seen["profile_id"] == 1 and seen["requested_via"] == "mcp"


def test_request_album_with_no_tracklist_says_so(app_state, monkeypatch):
    client, _ = app_state
    import core.metadata.registry as registry

    class MB:
        def get_album(self, album_id, include_tracks=True):
            return None
    monkeypatch.setattr(registry, 'get_musicbrainz_client', lambda: MB())
    _, body = _call(client, "request_album", {"album_id": "nope"})
    assert body["result"]["isError"] is True
    assert "MusicBrainz" in body["result"]["content"][0]["text"]


def test_v1_routes_a_tool_names_all_exist(app_state):
    """a tool pointing at a route that was renamed would fail only when an ai calls it."""
    from werkzeug.exceptions import MethodNotAllowed, NotFound
    adapter = web_server.app.url_map.bind("localhost")
    for tool in API_TOOLS:
        path = tool.sample_path().replace("/search/x", "/search/tracks")
        try:
            endpoint, _ = adapter.match(path, method=tool.method)
        except (NotFound, MethodNotAllowed):
            endpoint = None
        # the spa catch-all matches any path, so it has to be a v1 route
        assert endpoint and endpoint.startswith("api_v1."), f"{tool.name}: no {tool.method} {path}"


# ---- looking after the library -------------------------------------------------

SAFE, DANGEROUS = "genre_cleanup", "dead_file"
ACTING = ("run_maintenance_job", "run_maintenance_checks", "stop_maintenance_job", "fix_findings", "fix_finding", "undo_finding_fix",
          "dismiss_findings", "reopen_findings", "revert_metadata", "undo_tag_write", "adopt_backup", "delete_song_file",
          "restore_deleted_files")
LOOKING = ("list_maintenance_jobs", "get_maintenance_job", "list_maintenance_runs", "list_finding_groups",
           "list_findings", "get_finding", "metadata_history", "list_tag_writes", "list_backups", "read_log",
           "list_deleted_files", "get_maintenance_run", "inspect_library_item", "get_tag_write")


@pytest.fixture
def library(app_state, monkeypatch):
    """an artist with a genre too many, and a few findings about them"""
    import api.repair
    client, state = app_state
    worker = web_server.repair_worker
    db = worker.db
    # another test file may have left its own worker, or moved the database
    monkeypatch.setattr(api.repair, "_worker_getter", lambda: worker)
    monkeypatch.setenv("DATABASE_PATH", str(db.database_path))
    lib = type("Lib", (), {"client": client, "state": state, "worker": worker})()

    def sql(text, *params):
        conn = db._get_connection()
        try:
            rows = conn.execute(text, params)
            out = rows.lastrowid if text.startswith("INSERT") else [tuple(r) for r in rows.fetchall()]
            conn.commit()
            return out
        finally:
            conn.close()

    def finding(kind, title="Oda Finch", **details):
        return sql("INSERT INTO repair_findings(job_id, finding_type, severity, status, entity_type, entity_id, title,"
                   " details_json) VALUES('genre_cleanup', ?, 'info', 'pending', 'artist', ?, ?, ?)",
                   kind, f"lib2:{lib.artist}", title, json.dumps(details))

    def ask(name, headers=ADMIN, **args):
        _, body = _call(client, name, args, headers)
        assert body.get("result"), body
        result = body["result"]
        return result["content"][0]["text"] if result["isError"] else result["structuredContent"]

    lib.sql, lib.finding, lib.ask = sql, finding, ask
    lib.artist = sql("INSERT INTO lib2_artists(name, name_key, genres) VALUES('Oda Finch', 'oda finch', ?)",
                     json.dumps(["folk", "seen live"]))
    lib.genres = lambda: json.loads(sql("SELECT genres FROM lib2_artists WHERE id=?", lib.artist)[0][0])
    lib.status = lambda fid: sql("SELECT status FROM repair_findings WHERE id=?", fid)[0][0]
    yield lib
    sql("DELETE FROM repair_findings")
    sql("DELETE FROM lib2_artists WHERE id=?", lib.artist)


def test_a_read_key_sees_nothing_of_the_maintenance(app_state):
    client, _ = app_state
    shown = {t["name"] for t in _rpc(client, "tools/list", headers=READ).get_json()["result"]["tools"]}
    assert not shown & {*ACTING, *LOOKING}
    everything = {t["name"]: t["annotations"] for t in _rpc(client, "tools/list").get_json()["result"]["tools"]}
    assert all(everything[name]["readOnlyHint"] for name in LOOKING)
    assert not any(everything[name]["readOnlyHint"] for name in ACTING)
    for path in ("/api/v1/maintenance/findings", "/api/v1/metadata-history", "/api/v1/system/logs"):
        assert client.get(path, headers=READ).status_code == 403, path


@pytest.mark.parametrize("login", [False, True])
def test_a_finding_is_found_fixed_seen_in_the_history_and_taken_back(library, login):
    library.state["security.require_login"] = login
    fid = library.finding(SAFE, kept_genres=["folk"], removed_genres=["seen live"])
    group, = library.ask("list_finding_groups")["data"]["groups"]
    assert (group["finding_type"], group["count"], group["fix"]["in_a_group"]) == (SAFE, 1, True)
    assert library.ask("list_findings")["data"]["findings"][0]["id"] == fid
    assert library.ask("get_finding", finding_id=fid)["data"]["details"]["removed_genres"] == ["seen live"]

    done = library.ask("fix_findings", ids=[fid])["data"]
    assert done["results"] == [{"id": fid, "finding_type": SAFE, "title": "Oda Finch", "result": "fixed"}]
    assert library.genres() == ["folk"] and library.status(fid) == "resolved"

    run = done["history_run_id"]
    assert run in [r["run_id"] for r in library.ask("metadata_history")["data"]["runs"]]
    change = next(c for c in library.ask("metadata_history", run_id=run)["data"]["changes"] if c["field"] == "genres")
    assert change["name"] == "Oda Finch" and "seen live" in change["old_value"]
    of_artist = library.ask("metadata_history", entity_type="artist", entity_id=change["entity_id"], fields="genres")
    assert [c["run_id"] for c in of_artist["data"]["changes"]] == [run]

    preview = library.ask("revert_metadata", run_id=run)["data"]
    assert preview["dry_run"] and preview["counts"]["reverted"] and library.genres() == ["folk"]
    assert not library.ask("revert_metadata", run_id=run, dry_run=False)["data"]["dry_run"]
    assert library.genres() == ["folk", "seen live"]


def _write(lib, run_id, *statements, writer="repair:genre_cleanup", source=None):
    from core.library2 import field_history
    conn = lib.worker.db._get_connection()
    try:
        with field_history.written_by(writer, run_id):
            for text, *params in statements:
                conn.execute(text, params)
                field_history.note_source(conn, source)
            conn.commit()
    finally:
        conn.close()


def test_the_whole_history_can_be_paged_and_narrowed(library):
    lib, name, style = library, "UPDATE lib2_artists SET name=? WHERE id=?", "UPDATE lib2_artists SET style=? WHERE id=?"
    for n in range(3):
        _write(lib, f"night:{lib.artist}:{n}", (name, f"Oda {n}", lib.artist), source="deezer")
    _write(lib, f"hand:{lib.artist}", (style, "folk", lib.artist), writer="somebody")
    _write(lib, None, ("UPDATE lib2_artists SET spotify_id='sp1', external_ids='{\"deezer\": \"7\"}' WHERE id=?", lib.artist))
    _write(lib, None, ("UPDATE lib2_artists SET external_ids='{\"deezer\": \"7\", \"qobuz\": \"9\"}' WHERE id=?", lib.artist))
    me = {"entity_type": "artist", "entity_id": f"lib2:{lib.artist}"}

    def pages(what, **asked):
        out, page = [], 1
        while True:
            got = lib.ask("metadata_history", page=page, limit=1, **asked)["data"]
            out += got[what]
            if not got["has_next"]:
                return out
            page += 1
    every = pages("changes", **me)
    assert [c["new_value"] for c in every] == ["folk", "Oda 2", "Oda 1", "Oda 0"]
    assert [c["new_value"] for c in pages("changes", writer="genre_cleanup", **me)] == ["Oda 2", "Oda 1", "Oda 0"]
    assert [c["field"] for c in pages("changes", source="Deezer", fields="name", **me)] == ["name"] * 3
    assert [r["run_id"] for r in pages("runs", list="runs", fields="name", **me)] == [
        f"night:{lib.artist}:{n}" for n in (2, 1, 0)]
    # without naming anything: the runs, or with ``list`` each change
    assert "runs" in lib.ask("metadata_history")["data"]
    assert lib.ask("metadata_history", list="changes", limit=1)["data"]["changes"][0]["id"] == every[0]["id"]
    # by time, in the words somebody uses
    assert len(pages("changes", since="1h", **me)) == 4 and not pages("changes", until="1h", **me)
    assert not pages("changes", until="2020-01-01", **me) and len(pages("changes", since="2020-01-01", **me)) == 4
    for no_time in ("yesterday", "0001-01-01T00:00:00+05:00", "9999-12-31"):
        assert "is no time" in lib.ask("metadata_history", until=no_time)
    # and which ids it had: only the ones that differ of the many in one column
    ids = pages("changes", history="ids", **me)
    assert {(c["field"], json.dumps(c["new_value"])) for c in ids if c["field"] != "legacy_artist"} == {
        ("external_ids_json", '{"qobuz": "9"}'), ("external_ids_json", '{"deezer": "7"}'), ("spotify", '"sp1"')}


@pytest.mark.parametrize("alone", [True, False])
def test_a_fixed_finding_says_what_its_fix_did(library, alone):
    fid = library.finding(SAFE, kept_genres=["folk"], removed_genres=["seen live"],
                          library_v2={"artist_ids": [library.artist]})
    assert "fix_did" not in library.ask("get_finding", finding_id=fid)["data"]
    library.ask("fix_finding", finding_id=fid, confirmed=True) if alone else library.ask("fix_findings", ids=[fid])
    changed = library.ask("get_finding", finding_id=fid)["data"]["fix_did"]["changed"]
    change = next(c for c in changed if c["field"] == "genres")
    assert "seen live" in change["old_value"] and change["run_id"].startswith("finding:" if alone else "api-fix:")


def test_a_job_run_says_what_it_did(library, monkeypatch, tmp_path):
    import api.help
    import core.repair_worker as repair_worker
    from core.repair_jobs.base import JobResult, RepairJob
    lib, log = library, tmp_path / "app.jsonl"
    old, person = lib.finding("old"), lib.finding("other")
    lib.sql("UPDATE repair_findings SET job_id='lantern_check', created_at='2020-01-01 00:00:00' WHERE id=?", old)

    class Lanterns(RepairJob):
        job_id, display_name = "lantern_check", "Lantern check"

        def scan(self, context):
            context.report_progress(log_line="looked at token=abcdefgh12345678")
            context.create_finding(job_id=self.job_id, finding_type="dark", severity="info", entity_type="artist",
                                   entity_id=f"lib2:{lib.artist}", file_path=None, title="It is dark", description="",
                                   details={})
            lib.sql("UPDATE repair_findings SET status='resolved', user_action='obsolete',"
                    " resolved_at=CURRENT_TIMESTAMP WHERE id=?", old)
            conn = context.db._get_connection()
            conn.execute("UPDATE lib2_artists SET mood='dim' WHERE id=?", (lib.artist,))
            conn.commit()
            conn.close()
            return JobResult(scanned=1, findings_created=1)

        def estimate_scope(self, context):
            return 1
    monkeypatch.setitem(lib.worker._jobs, "lantern_check", Lanterns())
    monkeypatch.setattr(repair_worker, "RUN_LOG_KEEP", 1)
    monkeypatch.setattr(api.help, "_structured_files", lambda: [log])
    lib.worker._run_job("lantern_check", forced=True)
    run = lib.ask("list_maintenance_runs", job_id="lantern_check")["data"]["runs"][0]
    stamp = run["started_at"].replace(" ", "T") + ".900Z"
    log.write_text("".join(json.dumps({"ts": ts, "level": "INFO", "logger": "soulsync.x", "msg": msg, "job": job},
                                      separators=(",", ":")) + "\n" for ts, msg, job in (
        ("2020-01-01T00:00:00.000Z", "an older run", "repair-lantern_check-aaaaaa"),
        (stamp, "one lantern is dark", "repair-lantern_check-bbbbbb"), (stamp, "another job", "repair-lantern-cccccc"))))

    did = lib.ask("get_maintenance_run", run_id=str(run["run_id"]))["data"]
    assert did["status"] == "completed" and did["items_scanned"] == 1
    assert did["said"][0] == "looked at token=***"
    assert [f["title"] for f in did["raised"]["findings"]] == ["It is dark"]
    assert [f["id"] for f in did["closed"]["findings"]] == [old] and person not in [f["id"] for f in did["raised"]["findings"]]
    assert did["changed"]["fields"] == {"artist.mood": 1}
    assert [line["msg"] for line in did["server_log"]] == ["one lantern is dark"]
    assert lib.ask("metadata_history", run_id=did["history_run_id"])["data"]["changes"][0]["new_value"] == "dim"
    raised = lib.ask("list_findings", raised_by_run=did["history_run_id"])
    assert raised["pagination"]["total"] == 1 and raised["data"]["findings"][0]["finding_type"] == "dark"
    assert [f["id"] for f in lib.ask("list_findings", closed_in_run=str(run["run_id"]))["data"]["findings"]] == [old]
    # the lines of the newest runs stay, the counts of all
    lib.worker._run_job("lantern_check", forced=True)
    first, second = (lib.ask("list_maintenance_runs", job_id="lantern_check", limit=1, page=page)["data"] for page in (2, 1))
    assert first["runs"][0]["run_id"] == run["run_id"] and second["has_next"] and not first["has_next"]
    assert lib.ask("get_maintenance_run", run_id=str(run["run_id"]))["data"]["said"] == []
    assert lib.ask("get_maintenance_run", run_id=str(second["runs"][0]["run_id"]))["data"]["said"]
    for no_run in ("all", "\u00b2", "9" * 30):
        assert "No such job run" in lib.ask("get_maintenance_run", run_id=no_run)
    lib.sql("DELETE FROM repair_job_runs WHERE job_id='lantern_check'")


def test_what_deletes_or_downloads_is_refused_in_a_group_and_asks_first_alone(library, monkeypatch):
    bad, good = library.finding(DANGEROUS), library.finding(SAFE, kept_genres=["folk"])
    fixed = []
    real = library.worker.fix_finding
    monkeypatch.setattr(library.worker, "fix_finding", lambda fid, **kw: fixed.append((fid, kw)) or real(fid, **kw))
    done = library.ask("fix_findings", ids=[bad, good, 987654])["data"]
    assert [r["result"] for r in done["results"]] == ["refused", "fixed", "refused"]
    assert "removes files" in done["results"][0]["why"]
    assert [(fid, kw["unattended"]) for fid, kw in fixed] == [(good, True)]
    assert library.status(bad) == "pending"

    says = library.ask("fix_finding", finding_id=bad)["data"]
    assert says["needs_confirmation"] and says["fix"]["nature"] == "destructive" and "remove" in says["fix"]["choices"]
    assert len(fixed) == 1 and library.status(bad) == "pending"
    monkeypatch.setattr(library.worker, "fix_finding",
                        lambda fid, **kw: fixed.append((fid, kw)) or {"success": True, "action": "removed"})
    assert library.ask("fix_finding", finding_id=bad, confirmed=True, fix_action="remove")["data"]["fixed"]
    assert fixed[-1] == (bad, {"fix_action": "remove", "explicit": True})


def test_every_type_that_is_not_safe_is_refused_in_a_group(library):
    """by the finding catalogue, so a type added later is held to it too"""
    kinds = {k["type"]: k for k in library.worker.get_finding_type_catalog()}
    unsafe = [k for k, row in kinds.items() if not row["safe"]]
    assert {"orphan_file", "incomplete_album", "path_mismatch", "artist_merge_doubt"} <= set(unsafe)
    ids = [library.finding(kind) for kind in unsafe]
    for i in range(0, len(ids), 20):
        done = library.ask("fix_findings", ids=ids[i:i + 20])["data"]
        assert {r["result"] for r in done["results"]} == {"refused"} and all(r["why"] for r in done["results"])
    assert {library.status(i) for i in ids} == {"pending"}


def test_there_is_no_way_to_fix_or_dismiss_all(library):
    fid = library.finding(SAFE, kept_genres=[])
    for name in ("fix_findings", "dismiss_findings", "reopen_findings"):
        assert "required" in library.ask(name)
        assert "at a time" in library.ask(name, ids=[])
        assert "at a time" in library.ask(name, ids=list(range(1, 200)))
        assert "whole number" in library.ask(name, ids=["all"])
    assert library.client.post("/api/v1/maintenance/findings/fix", json={}, headers=ADMIN).status_code == 400
    assert library.client.post("/api/v1/maintenance/findings/fix", json={"ids": list(range(1, 22))},
                               headers=ADMIN).status_code == 400
    assert library.status(fid) == "pending" and library.genres() == ["folk", "seen live"]


def test_findings_come_in_pages_and_can_be_narrowed(library):
    ids = [library.finding(SAFE, title=f"Song {n}") for n in range(5)] + [library.finding(DANGEROUS, title="Gone")]
    seen = []
    for page in (1, 2, 3):
        got = library.ask("list_findings", page=page, limit=2)
        seen += [f["id"] for f in got["data"]["findings"]]
        assert got["pagination"]["total"] == 6 and got["pagination"]["has_next"] is (page < 3)
    assert sorted(seen) == ids
    assert [f["id"] for f in library.ask("list_findings", finding_type=DANGEROUS)["data"]["findings"]] == [ids[-1]]
    assert [f["id"] for f in library.ask("list_findings", search="Song 3")["data"]["findings"]] == [ids[3]]


def test_findings_are_dismissed_and_opened_again_by_id(library):
    a, b = library.finding(SAFE), library.finding(DANGEROUS)
    assert library.ask("dismiss_findings", ids=[a, b])["data"] == {"dismissed": 2, "not_open": []}
    assert library.ask("dismiss_findings", ids=[a])["data"] == {"dismissed": 0, "not_open": [a]}
    assert library.ask("reopen_findings", ids=[a])["data"]["reopened"] == 1
    assert (library.status(a), library.status(b)) == ("pending", "dismissed")
    assert [f["id"] for f in library.ask("list_findings", status="dismissed")["data"]["findings"]] == [b]


def test_a_job_that_acts_by_itself_says_so_before_it_runs(library, monkeypatch):
    library.state["mcp.allow_delete"] = True
    queued = []
    monkeypatch.setattr(library.worker, "run_job_now", lambda job_id, scope=None: queued.append(job_id) or True)
    assert library.ask("run_maintenance_job", job_id="genre_cleanup")["data"]["started"] and queued == ["genre_cleanup"]
    held = library.ask("run_maintenance_job", job_id="expired_download_cleaner")["data"]
    assert held.get("started") is True, "it only files findings while its dry run is on"
    real = library.worker.get_job_config
    monkeypatch.setattr(library.worker, "get_job_config", lambda job_id: {
        **real(job_id), "settings": {**real(job_id)["settings"], "dry_run": False}})
    held = library.ask("run_maintenance_job", job_id="expired_download_cleaner")["data"]
    assert held["needs_confirmation"] and not held["started"] and "removes files" in held["would_change"]
    assert len(queued) == 2
    assert library.ask("run_maintenance_job", job_id="expired_download_cleaner", confirmed=True)["data"]["started"]
    assert "No such" in library.ask("run_maintenance_job", job_id="nope")


@pytest.fixture
def lanterns(library, monkeypatch):
    """an album of two songs with files, one of a second album, and the runs asked for"""
    lib = library
    lib.album, lib.other = (lib.sql("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, ?)", lib.artist, title)
                            for title in ("Lanterns", "Harbour"))
    lib.songs = []
    for n, album in enumerate((lib.album, lib.album, lib.other)):
        lib.sql("INSERT OR IGNORE INTO lib2_album_artists(album_id, artist_id) VALUES(?, ?)", album, lib.artist)
        lib.songs.append(lib.sql("INSERT INTO lib2_tracks(album_id, title) VALUES(?, ?)", album, f"Song {n}"))
        lib.sql("INSERT INTO lib2_track_files(track_id, path) VALUES(?, ?)", lib.songs[-1], f"/m/{n}.flac")
    lib.runs = []
    monkeypatch.setattr(lib.worker, "run_job_now", lambda job_id, scope=None: lib.runs.append((job_id, scope)) or True)
    yield lib
    for album in (lib.album, lib.other):
        lib.sql("DELETE FROM lib2_track_files WHERE track_id IN (SELECT id FROM lib2_tracks WHERE album_id=?)", album)
        lib.sql("DELETE FROM lib2_tracks WHERE album_id=?", album)
        lib.sql("DELETE FROM lib2_albums WHERE id=?", album)


def test_a_job_runs_on_one_artist_album_or_song(lanterns):
    lib = lanterns
    for about, files, title in (({"artist_id": lib.artist}, 3, "Oda Finch"), ({"album_id": lib.album}, 2, "Lanterns"),
                                ({"track_id": f"lib2:{lib.songs[2]}"}, 1, "Song 2")):
        asked = {key: str(value) for key, value in about.items()}
        done = lib.ask("run_maintenance_job", job_id="genre_cleanup", **asked)["data"]
        assert (done["started"], done["scoped_to"], done["scope_files"]) == (True, title, files)
        assert len(lib.runs[-1][1]["file_paths"]) == files
    jobs = {job["job_id"]: job for job in lib.ask("list_maintenance_jobs")["data"]["jobs"]}
    assert jobs["genre_cleanup"]["can_be_scoped"] and not jobs["orphan_file_detector"]["can_be_scoped"]


def test_a_run_on_one_album_never_becomes_one_of_the_whole_library(lanterns):
    lib = lanterns
    ask = lambda job_id, **about: lib.ask("run_maintenance_job", job_id=job_id, **about)  # noqa: E731
    assert "only on the whole library" in ask("orphan_file_detector", album_id=str(lib.album))
    assert "only one of" in ask("genre_cleanup", album_id=str(lib.album), artist_id=str(lib.artist))
    assert "album" in ask("genre_cleanup", album_id="987654")
    lib.sql("DELETE FROM lib2_track_files WHERE track_id=?", lib.songs[2])
    assert "no file of this album" in ask("genre_cleanup", album_id=str(lib.other))
    assert lib.runs == []


def test_one_album_is_checked_by_every_job_that_only_reports(lanterns, monkeypatch):
    lib = lanterns
    # as if every job were on
    real = lib.worker.get_all_job_info
    monkeypatch.setattr(lib.worker, "get_all_job_info", lambda: [{**job, "enabled": True} for job in real()])
    done = lib.ask("run_maintenance_checks", album_id=str(lib.album))["data"]
    assert (done["scoped_to"], done["scope_files"]) == ("Lanterns", 2) and "switched_off" not in done
    ran = [job_id for job_id, _ in lib.runs]
    assert ran == done["started"] and {"native_duplicate_detector", "acoustid_scanner", "genre_cleanup"} <= set(ran)
    assert all(len(scope["file_paths"]) == 2 for _, scope in lib.runs)
    assert not any(lib.worker.changes_without_asking(job_id) for job_id in ran)
    left_out = {row["job_id"]: row["why"] for row in done["left_out"]}
    assert "changes what is wanted" in left_out["album_completeness"]
    assert "orphan_file_detector" not in {*ran, *left_out}, "it has nothing to do with one album"


def test_only_what_is_switched_on_checks_it_or_what_was_asked_for(lanterns, monkeypatch):
    lib = lanterns
    real = lib.worker.get_all_job_info
    monkeypatch.setattr(lib.worker, "get_all_job_info", lambda: [
        {**job, "enabled": job["job_id"] == "genre_cleanup"} for job in real()])
    song = {"track_id": str(lib.songs[0])}
    done = lib.ask("run_maintenance_checks", **song)["data"]
    assert done["started"] == ["genre_cleanup"] and "acoustid_scanner" in done["switched_off"]
    done = lib.ask("run_maintenance_checks", job_ids=["acoustid_scanner", "orphan_file_detector"], **song)["data"]
    assert done["started"] == ["acoustid_scanner"] and [r["job_id"] for r in done["left_out"]] == ["orphan_file_detector"]
    assert "Send an artist_id" in lib.ask("run_maintenance_checks")
    assert "nope" in lib.ask("run_maintenance_checks", job_ids=["nope"], **song)
    assert len(lib.runs) == 2
    assert lib.client.post("/api/v1/maintenance/check", json=song, headers=READ).status_code == 403


def test_the_findings_about_one_artist_album_or_song(lanterns):
    lib = lanterns

    def finding(kind, entity, **ids):
        return lib.sql("INSERT INTO repair_findings(job_id, finding_type, severity, status, entity_type, entity_id, title,"
                       " details_json) VALUES('x', 'y', 'info', 'pending', ?, ?, 't', ?)",
                       kind, f"lib2:{entity}", json.dumps({"library_v2": ids} if ids else {}))

    of_album, of_song = finding("album", lib.album), finding("track", lib.songs[0])
    names_song = finding("album", 987654, track_ids=[lib.songs[1]], album_ids=[987654, lib.album])
    of_artist, elsewhere = finding("artist", lib.artist), finding("track", lib.songs[2])
    of_other = finding("album", lib.other)

    def about(**kw):
        return {f["id"] for f in lib.ask("list_findings", **{k: str(v) for k, v in kw.items()})["data"]["findings"]}

    assert about(album_id=lib.album) == {of_album, of_song, names_song}
    assert about(album_id=lib.other) == {elsewhere, of_other}
    assert about(track_id=lib.songs[0]) == {of_song} and about(track_id=lib.songs[1]) == {names_song}
    assert {of_artist, of_song, elsewhere, of_album, of_other} <= about(artist_id=lib.artist)
    assert "only one of" in lib.ask("list_findings", album_id=str(lib.album), track_id="1")


def test_everything_about_one_artist_album_or_song_in_one_answer(lanterns):
    from core.enrichment.match_provenance import record_manual_match
    from core.library2.metadata_overrides import set_field_override
    from core.metadata.tag_history import ensure_tag_history_schema
    lib, song = lanterns, lanterns.songs[0]
    lib.sql("UPDATE lib2_track_files SET tags_json=?, format='flac' WHERE track_id=?", json.dumps(
        {"title": "Song Zero", "_validation": {"checks": {"title": "wrong", "album": "correct"}}}), song)
    lib.sql("UPDATE lib2_albums SET spotify_id='sp9', external_ids='{\"deezer\": \"5\"}',"
            " enrichment='{\"deezer\": {\"record_type\": \"ep\"}}' WHERE id=?", lib.album)
    lib.sql("UPDATE lib2_albums SET external_ids='{\"deezer\": \"5\"}' WHERE id=?", lib.other)
    conn = lib.worker.db._get_connection()
    ensure_tag_history_schema(conn.cursor())
    record_manual_match(conn, entity_type="lib2_album", entity_id=lib.album, service="spotify", external_id="other",
                        actor="somebody")
    set_field_override(conn, entity_type="release_group", entity_id=lib.album, field_name="title", value="Lanterns!",
                       profile_id=1)
    conn.commit()
    conn.close()
    _write(lib, f"hand:{lib.album}", ("UPDATE lib2_albums SET primary_artist_id=?, year=1981 WHERE id=?", lib.artist, lib.album))
    for status in ("pending", "resolved"):
        lib.sql("INSERT INTO repair_findings(job_id, finding_type, severity, status, entity_type, entity_id, title)"
                " VALUES('x', 'y', 'info', ?, 'album', ?, ?)", status, f"lib2:{lib.album}", status)
    lib.sql("INSERT INTO lib2_music_tag_batches(batch_id, label, file_count) VALUES('b1', 'Write tags', 1)")
    lib.sql("INSERT INTO lib2_music_tag_changes(batch_id, track_id, file_path, field_name, before_json, after_json)"
            " VALUES('b1', ?, '/m/0.flac', 'title', '[\"Song\"]', '[\"Song Zero\"]')", song)

    album = lib.ask("inspect_library_item", album_id=f"lib2:{lib.album}")["data"]
    assert (album["name"], album["values"]["year"], album["values"]["primary_artist_id"]) == (
        "Lanterns", 1981, f"lib2:{lib.artist}")
    assert album["set_by_hand"]["title"]["value"] == "Lanterns!" and album["said_by_source"]["deezer"]["record_type"] == "ep"
    ids = {row["service"]: row for row in album["ids"]}
    assert ids["deezer"]["also_on"] == f"lib2:{lib.other}" and "also_on" not in ids["spotify"]
    # somebody matched another id than the one that is there now
    assert (ids["spotify"]["external_id"], ids["spotify"]["matched_id"], ids["spotify"]["origin"]) == ("sp9", "other", "manual")
    assert [t["title"] for t in album["tracks"]] == ["Song 0", "Song 1"] and album["artists"][0]["name"] == "Oda Finch"
    assert {c["field"] for c in album["changes"]} >= {"year"} and {c["field"] for c in album["id_changes"]} >= {"spotify"}
    assert ([f["title"] for f in album["findings"]["open"]], [f["title"] for f in album["findings"]["past"]]) == (
        ["pending"], ["resolved"])
    file = album["files"][0]
    assert (file["path"], file["tags"], file["wrong_tags"]) == ("/m/0.flac", {"title": "Song Zero"}, {"title": "wrong"})
    assert album["files_total"] == 2 and album["tag_writes"][0]["after"] == ["Song Zero"]

    one = lib.ask("inspect_library_item", track_id=f"lib2:{song}")["data"]
    assert one["album"] == {"id": f"lib2:{lib.album}", "title": "Lanterns"} and len(one["files"]) == 1
    artist = lib.ask("inspect_library_item", artist_id=f"lib2:{lib.artist}")["data"]
    assert {(a["title"], a["files"]) for a in artist["albums"]} == {("Lanterns", 2), ("Harbour", 1)}
    assert artist["findings"]["total"] == 0 or "files" not in artist
    assert "Send an artist_id" in lib.ask("inspect_library_item")
    written = lib.ask("get_tag_write", batch_id="b1")["data"]
    assert (written["changes"][0]["before"], written["has_next"]) == (["Song"], False)
    assert "No such tag write" in lib.ask("get_tag_write", batch_id="nope")
    lib.sql("DELETE FROM lib2_music_tag_changes")
    lib.sql("DELETE FROM lib2_music_tag_batches")


def test_an_answer_stays_whole_with_many_long_files(lanterns, monkeypatch):
    import api.library_inspect
    monkeypatch.setattr(api.library_inspect, "FILES_MOST", 100)
    album = lanterns.ask("inspect_library_item", album_id=f"lib2:{lanterns.album}")["data"]
    assert (len(album["files"]), album["files_total"]) == (1, 2) and "one song" in album["files_note"]


# ---- deleting a file, and the switch for it ---------------------------------------

@pytest.fixture
def files(lanterns, tmp_path):
    """the songs of ``lanterns`` with real files in a library folder"""
    lib = lanterns
    lib.music, lib.paths = tmp_path / "Music", []
    lib.music.mkdir()
    lib.state.update({"library.music_paths": [str(lib.music)], "soulseek.transfer_path": str(tmp_path / "Transfer"),
                      "library.deleted_keep_days": 0})
    for n, song in enumerate(lib.songs):
        lib.paths.append(lib.music / f"{n}.flac")
        lib.paths[-1].write_bytes(b"fLaC" + bytes(100 + n))
        lib.sql("UPDATE lib2_track_files SET path=? WHERE track_id=?", str(lib.paths[-1]), song)
    lib.track = f"lib2:{lib.songs[0]}"
    return lib


def test_one_wrong_file_is_deleted_after_a_look_and_can_come_back(files):
    lib, path = files, files.paths[0]
    lib.state["mcp.allow_delete"] = True
    seen = lib.ask("delete_song_file", track_id=lib.track)["data"]
    assert seen["needs_confirmation"] and not seen["deleted"] and path.exists()
    assert (seen["file"]["path"], seen["file"]["title"], seen["file"]["album"]) == (str(path), "Song 0", "Lanterns")

    path.write_bytes(b"another file by now")
    assert "stale" in lib.ask("delete_song_file", track_id=lib.track, preview_token=seen["preview_token"])
    assert "stale" in lib.ask("delete_song_file", track_id=lib.track, preview_token="made up") and path.exists()

    token = lib.ask("delete_song_file", track_id=lib.track)["data"]["preview_token"]
    gone = lib.ask("delete_song_file", track_id=lib.track, preview_token=token, download_again=False)["data"]
    assert gone["deleted"] and gone["download_again"] is False and not path.exists()
    assert all(p.exists() for p in lib.paths[1:])
    assert lib.sql("SELECT monitored FROM lib2_tracks WHERE id=?", lib.songs[0]) == [(0,)]
    assert "no file" in lib.ask("delete_song_file", track_id=lib.track)

    kept = lib.ask("list_deleted_files", search="0.FLAC")["data"]
    assert kept["total"] == 1 and kept["files"][0]["original_path"] == str(path)
    assert lib.ask("list_deleted_files", search="nowhere")["data"]["total"] == 0
    back = lib.ask("restore_deleted_files", ids=[kept["files"][0]["id"]])["data"]
    assert back["restored"] and path.read_bytes() == b"another file by now"
    assert "orphan_file_detector" in back["note"], "it is on disk again, not in the library"


def test_a_song_with_several_files_needs_to_be_told_which(files):
    lib = files
    lib.state["mcp.allow_delete"] = True
    worse = lib.music / "0.mp3"
    worse.write_bytes(b"ID3")
    second = lib.sql("INSERT INTO lib2_track_files(track_id, path) VALUES(?, ?)", lib.songs[0], str(worse))
    both = lib.ask("delete_song_file", track_id=lib.track)["data"]
    assert "preview_token" not in both and {f["path"] for f in both["files"]} == {str(lib.paths[0]), str(worse)}
    seen = lib.ask("delete_song_file", track_id=lib.track, file_id=second)["data"]
    assert lib.ask("delete_song_file", track_id=lib.track, file_id=second, preview_token=seen["preview_token"])["data"]["deleted"]
    assert not worse.exists() and lib.paths[0].exists()
    others = lib.sql("SELECT id FROM lib2_track_files WHERE track_id=?", lib.songs[1])[0][0]
    assert "no file with that" in lib.ask("delete_song_file", track_id=lib.track, file_id=others)


def test_a_file_outside_the_library_folders_stays(files, tmp_path):
    lib = files
    lib.state["mcp.allow_delete"] = True
    away = tmp_path / "away.flac"
    away.write_bytes(b"fLaC")
    lib.sql("UPDATE lib2_track_files SET path=? WHERE track_id=?", str(away), lib.songs[0])
    seen = lib.ask("delete_song_file", track_id=lib.track)["data"]
    assert not seen["needs_confirmation"] and "preview_token" not in seen
    assert seen["file"]["why"] == "outside_configured_library_roots" and away.exists()


def test_nothing_is_deleted_over_mcp_until_the_switch_is_on(files, monkeypatch):
    """one switch for every way there is: the file itself, a fix, a job"""
    lib = files
    fixed = []
    monkeypatch.setattr(lib.worker, "fix_finding", lambda fid, **kw: fixed.append(kw["fix_action"]) or {
        "success": True, "action": "done"})
    real = lib.worker.get_job_config
    monkeypatch.setattr(lib.worker, "get_job_config", lambda job_id: {
        **real(job_id), "settings": {**real(job_id)["settings"], "dry_run": False}})
    stray, copies = lib.finding("orphan_file"), lib.finding("corrupt_audio")

    for args in ({}, {"preview_token": "x"}):
        assert "switched off" in lib.ask("delete_song_file", track_id=lib.track, **args)
    says = lib.ask("fix_finding", finding_id=stray)["data"]["fix"]
    assert says["not_allowed"] == ["delete"] and "Settings" in says["not_allowed_because"]
    assert lib.ask("fix_finding", finding_id=copies)["data"]["fix"]["not_allowed"] == ["every answer"]
    assert "switched off" in lib.ask("fix_finding", finding_id=stray, confirmed=True, fix_action="delete")
    assert "switched off" in lib.ask("fix_finding", finding_id=copies, confirmed=True)
    assert "switched off" in lib.ask("run_maintenance_job", job_id="expired_download_cleaner", confirmed=True)
    assert not fixed and not lib.runs and all(p.exists() for p in lib.paths)
    assert lib.ask("fix_finding", finding_id=stray, confirmed=True, fix_action="staging")["data"]["fixed"]

    # the switch is about mcp: a script with the same key is asked to confirm, as before
    said = lib.client.post("/api/v1/maintenance/jobs/expired_download_cleaner/run", json={}, headers=ADMIN).get_json()
    assert said["data"]["needs_confirmation"]

    lib.state["mcp.allow_delete"] = True
    assert "not_allowed" not in lib.ask("fix_finding", finding_id=copies)["data"]["fix"]
    assert lib.ask("fix_finding", finding_id=copies, confirmed=True)["data"]["fixed"]
    assert lib.ask("run_maintenance_job", job_id="expired_download_cleaner")["data"]["needs_confirmation"]
    assert lib.ask("run_maintenance_job", job_id="expired_download_cleaner", confirmed=True)["data"]["started"]
    assert fixed == ["staging", None] and len(lib.runs) == 1


def test_no_key_turns_the_delete_switch(app_state, monkeypatch):
    _, state = app_state
    state['security.require_login'] = True      # else the settings page is anybody's who can reach it
    client, wrote = FlaskClient(web_server.app, web_server.app.response_class), []
    monkeypatch.setattr(web_server.config_manager, 'set', lambda *a, **k: wrote.append(a))
    for body in ({"mcp.allow_delete": True}, {"mcp": {"enabled": True, "allow_delete": True}}):
        assert client.patch("/api/v1/settings", json=body, headers=ADMIN).status_code == 403
        assert client.post("/api/settings", json=body, headers=ADMIN).status_code in (401, 403)
    assert not wrote


# ---- the interactive search -------------------------------------------------------

@pytest.fixture
def source(lanterns, monkeypatch, tmp_path):
    """a soulseek with a song, a live take of it and a copy somebody said no
    to, a second source with nothing, and what is asked of them"""
    from core import acoustid_verification
    from core.download_plugins import candidate_store
    from core.downloads import validation
    from core.matching_engine import MusicMatchingEngine
    from core.runtime_state import download_tasks
    from tests.downloads.test_inspector_routes import _hit
    lib = lanterns
    lib.asked, lib.fetched, lib.pinned, lib.folders, lib.broken = [], [], [], [], False
    lib.song = lib.sql("INSERT INTO lib2_tracks(album_id, title, duration) VALUES(?, 'Paper Boats', 238000)", lib.album)

    class Source:
        def __init__(self, hits):
            self.hits = hits

        async def search(self, query, timeout=20):
            lib.asked.append(query)
            if lib.broken:
                raise RuntimeError("the indexer said no")
            return list(self.hits), list(lib.folders)

        def filter_results_by_quality_preference(self, rows, profile_id=None):
            return list(rows)

    whose = {"artist": "Oda Finch", "title": "Paper Boats"}
    there = {"soulseek": Source([
        _hit(username="alice", filename="Oda Finch\\Lanterns\\04 - Paper Boats.flac", **whose),
        _hit(username="bob", filename="Oda Finch/Live/03 - Paper Boats (Live).flac", artist="Oda Finch", title=None),
        _hit(username="cleo", filename="Oda Finch/Lanterns/Paper Boats.flac", **whose)]),
        "tidal": Source([])}

    class Sources:
        mode = "hybrid"
        registry = type("Names", (), {"display_name": staticmethod(str.title)})

        def _resolve_source_chain(self):
            return ["soulseek"]

        def configured_clients(self):
            return there

        def client(self, name):
            return there.get(name)

        async def download(self, username, filename, size):
            lib.fetched.append((username, filename, size))
            return "transfer-1"

    engine = MusicMatchingEngine()
    for where in (web_server, validation):
        monkeypatch.setattr(where, "download_orchestrator", Sources())
        monkeypatch.setattr(where, "matching_engine", engine)
    monkeypatch.setattr(web_server, "add_activity_item", lambda *a, **k: None)
    monkeypatch.setattr(web_server._pinned_batch, "dispatch_pinned_batch",
                        lambda batch_id, task_ids, deps: lib.pinned.append(download_tasks[task_ids[0]]))
    monkeypatch.setattr(candidate_store, "_store", candidate_store.CandidateStore())
    monkeypatch.setattr(acoustid_verification, "_resolve_expected_artist_aliases", lambda name: [])     # no network
    lib.worker.db.add_to_blacklist("Paper Boats", "Oda Finch", "Oda Finch/Lanterns/Paper Boats.flac", "cleo")
    yield lib
    lib.sql("DELETE FROM download_blacklist WHERE blocked_username='cleo'")
    download_tasks.clear()


def test_the_person_chooses_a_hit_and_exactly_that_one_is_downloaded(source):
    lib = source
    found = lib.ask("interactive_search", track_id=f"lib2:{lib.song}")["data"]
    assert found["searched"] == "soulseek" and found["other_sources"] == ["tidal"]
    assert found["target"]["title"] == "Paper Boats" and len(lib.asked) == len(found["queries"]) > 1
    alice, bob, cleo = sorted(found["results"], key=lambda row: row["from"])
    assert found["results"][0] == alice and found["that_fit"] == 1, "what fits comes first"
    assert alice["fits"] and alice["file"] == "Lanterns/04 - Paper Boats.flac" and alice["seconds"] == 238
    assert not bob["fits"] and "version conflict" in bob["why_not"]

    web_server.matched_downloads_context.clear()
    assert lib.ask("download_result", result_id=alice["result_id"])["data"]["started"]
    assert lib.fetched == [("alice", "Oda Finch\\Lanterns\\04 - Paper Boats.flac", 30_000_000)]
    (context,) = web_server.matched_downloads_context.values()
    assert context["lib2_entity"]["track_id"] == lib.song and not context["_skip_quarantine_check"]

    held = lib.ask("download_result", result_id=bob["result_id"])["data"]
    assert held["needs_confirmation"] and "version conflict" in held["because"][0] and len(lib.fetched) == 1
    assert lib.ask("download_result", result_id=bob["result_id"], confirmed=True)["data"]["started"]
    assert lib.fetched[-1][0] == "bob"
    assert "blacklisted" in lib.ask("download_result", result_id=cleo["result_id"], confirmed=True)
    assert len(lib.fetched) == 2


def test_a_check_is_only_left_out_when_the_person_said_so(source):
    lib = source
    hit = lib.ask("interactive_search", track_id=f"lib2:{lib.song}")["data"]["results"][0]["result_id"]
    held = lib.ask("download_result", result_id=hit, skip_checks=["quality"])["data"]
    assert held["needs_confirmation"] and "quality check" in held["because"][0] and not lib.fetched
    web_server.matched_downloads_context.clear()
    assert lib.ask("download_result", result_id=hit, skip_checks=["quality", "acoustid"], confirmed=True)["data"]["started"]
    (context,) = web_server.matched_downloads_context.values()
    assert set(context["_skip_quarantine_check"]) == {"acoustid", "bit_depth", "quality"}
    assert "one of quality, acoustid" in lib.ask("download_result", result_id=hit, skip_checks=["virus"])


def test_a_failed_download_and_plain_words_can_be_searched_too(source, monkeypatch):
    from core.runtime_state import download_tasks
    lib = source
    tried = []
    monkeypatch.setattr(web_server, "_attempt_download_with_candidates",
                        lambda task_id, candidates, *a, **k: tried.append((task_id, candidates[0].username)) or True)
    download_tasks["t1"] = {"status": "failed", "track_info": {
        "name": "Paper Boats", "artists": [{"name": "Oda Finch"}], "album": {"name": "Lanterns"}, "duration_ms": 238_000}}
    hit = lib.ask("interactive_search", download_id="t1")["data"]["results"][0]
    assert hit["fits"] and lib.ask("download_result", result_id=hit["result_id"])["data"]["started"]
    assert download_tasks["t1"]["status"] == "downloading" and download_tasks["t1"]["_user_manual_pick"]
    assert download_tasks["t1"]["_manual_skip_acoustid"] is False

    lib.asked.clear()
    plain = lib.ask("interactive_search", query="paper boats demo")["data"]
    assert lib.asked == ["paper boats demo"] and "fits" not in plain["results"][0]
    assert lib.ask("download_result", result_id=plain["results"][0]["result_id"])["data"]["started"]
    assert len(lib.pinned) == 1 and not lib.fetched


def test_a_whole_album_and_a_wishlist_song(source):
    from core.download_plugins.types import AlbumResult
    from tests.downloads.test_inspector_routes import _hit
    lib = source
    files = [_hit(username="dora", filename=f"Lanterns/0{n + 1} - Song {n}.flac", artist="Oda Finch", title=f"Song {n}",
                  duration=None) for n in (0, 1)]
    lib.folders = [AlbumResult(username="dora", album_path="Lanterns", album_title="Lanterns", artist="Oda Finch",
                               track_count=2, total_size=60_000_000, tracks=files, dominant_quality="flac")]
    found = lib.ask("interactive_search", album_id=f"lib2:{lib.album}")["data"]["results"]
    folder = next(row for row in found if row["kind"] == "release")
    assert (folder["title"], folder["track_count"], folder["size"], folder["from"]) == ("Lanterns", 2, 60_000_000, "dora")
    web_server.matched_downloads_context.clear()
    assert lib.ask("download_result", result_id=folder["result_id"])["data"]["started"]
    assert [name for _, name, _ in lib.fetched] == [f.filename for f in files]
    assert {c["lib2_entity"]["track_id"] for c in web_server.matched_downloads_context.values()} == set(lib.songs[:2])

    lib.folders = []
    db, wish = lib.worker.db, "wish-paper-boats"
    assert db.add_to_wishlist({"id": wish, "name": "Paper Boats", "artists": [{"name": "Oda Finch"}],
                               "album": {"name": "Lanterns"}, "duration_ms": 238_000}, source_type="manual",
                              profile_id=1, user_initiated=True)
    try:
        hit = lib.ask("interactive_search", wishlist_track_id=wish)["data"]["results"][0]
        assert hit["fits"] and lib.ask("download_result", result_id=hit["result_id"])["data"]["started"]
        assert lib.pinned[-1]["track_info"]["name"] == "Paper Boats" and len(lib.fetched) == 2
        assert "isn't on your wishlist" in lib.ask("interactive_search", wishlist_track_id="nope")
    finally:
        db.remove_from_wishlist(wish, profile_id=1)


def test_what_the_interactive_search_refuses(source):
    lib = source
    assert "Send a query, or one of" in lib.ask("interactive_search")
    assert "only one of" in lib.ask("interactive_search", track_id=f"lib2:{lib.song}", album_id=f"lib2:{lib.album}")
    assert "soulseek, tidal" in lib.ask("interactive_search", query="x", source="napster")
    lib.broken = True
    assert "Other sources: tidal" in lib.ask("interactive_search", query="x")
    lib.broken = False
    assert "404" in lib.ask("interactive_search", track_id="lib2:99999999")
    assert lib.ask("interactive_search", track_id=f"lib2:{lib.song}", source="tidal")["data"]["results"] == []
    assert "Search again" in lib.ask("download_result", result_id="ssc1-made-up")
    # a link of an indexer is no hit, and another profile's hit is not this one's
    from core.download_plugins.candidate_store import candidate_binding, get_candidate_store
    assert "Search again" in lib.ask("download_result", result_id=get_candidate_store().put("https://indexer.example/x"))
    with candidate_binding(7):
        theirs = get_candidate_store().put('hit:{"target": {}, "hit": {}}')
    assert "Search again" in lib.ask("download_result", result_id=theirs)
    assert not lib.fetched


def test_the_log_is_narrowed_by_level_logger_text_and_time_without_secrets(library, monkeypatch, tmp_path):
    import api.help
    log = tmp_path / "app.jsonl"
    monkeypatch.setattr(api.help, "_structured_files", lambda: [log])
    rows = [("08:00", "INFO", "soulsync.repair_worker", "started", None),
            ("09:00", "WARNING", "soulsync.spotify", "GET /x?access_token=abcdefgh12345678 failed", "dl-1"),
            ("10:00", "ERROR", "soulsync.repair_worker", "it broke", "dl-1")]
    log.write_text("".join(json.dumps({"ts": f"2026-05-01T{at}:00.000Z", "level": level, "logger": logger, "msg": msg,
                                       "job": job}, separators=(",", ":")) + "\n" for at, level, logger, msg, job in rows))

    def told(**asked):
        return [line["msg"] for line in library.ask("read_log", **asked)["data"]["lines"]]
    assert told() == ["it broke", "GET /x?access_token=*** failed", "started"], "newest first, no secret"
    assert len(told(level="WARNING")) == 2 and told(level="ERROR") == ["it broke"]
    assert told(logger="Repair") == ["it broke", "started"] and told(search="broke") == ["it broke"]
    assert len(told(job="dl-1")) == 2 and told(lines=1) == ["it broke"]
    assert told(until="2026-05-01T09:00:00.000Z") == ["started"] and told(since="2026-05-01T12:00:00+02:00") == ["it broke"]
    assert told(since="1h") == [] and len(told(until="2026-05-01")) == 3, "a date is that whole day"
    assert "is no time" in library.ask("read_log", since="noon")


def test_jobs_runs_backups_and_logs_can_be_read(library):
    jobs = library.ask("list_maintenance_jobs")["data"]["jobs"]
    assert {"job_id", "enabled", "running", "pending_findings"} <= set(jobs[0])
    job = library.ask("get_maintenance_job", job_id="library_retag")["data"]
    assert job["settings"].keys() >= {"auto_apply"} and "runs" in job and job["changes_without_asking"] == []
    assert isinstance(library.ask("list_maintenance_runs", limit=5)["data"]["runs"], list)
    assert isinstance(library.ask("list_backups")["data"]["backups"], list)
    assert isinstance(library.ask("list_tag_writes")["data"]["batches"], list)
    assert isinstance(library.ask("read_log", lines=20)["data"]["lines"], list)
    assert isinstance(library.ask("download_history", limit=5)["data"]["history"], list)
    assert "no such backup" in library.ask("adopt_backup", filename="nope.db")
