"""note secrets at rest, masked on the way out, kept on save; video
connections on the shared channels; the variable catalogue and the new
download/import variables.

hermetic: a test fernet key, temp sqlite files and fake databases, every
post faked.
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest

import core.notify.channels as channels
from core.notify import vault


@pytest.fixture(autouse=True)
def cipher(monkeypatch):
    from cryptography.fernet import Fernet
    f = Fernet(Fernet.generate_key())
    monkeypatch.setattr(vault, "_cipher", (lambda v: f.encrypt(v.encode()).decode(),
                                           lambda v: f.decrypt(v.encode()).decode()))
    return f


@pytest.fixture()
def posts(monkeypatch):
    calls = []

    def fake_post(url, **kw):
        calls.append({"url": url, **kw})
        return SimpleNamespace(status_code=200, text="ok", json=lambda: {"ok": True})
    monkeypatch.setattr(channels.requests, "post", fake_post)
    return calls


HOOK = "https://discord.com/api/webhooks/123/abcdefSECRET9876"


# ── the vault ────────────────────────────────────────────────────────────────

def test_encrypt_round_trip_and_plain_passes_through():
    token = vault.encrypt("tk_live_123456")
    assert vault.is_encrypted(token) and "tk_live" not in token
    assert vault.decrypt(token) == "tk_live_123456"
    assert vault.decrypt("plain") == "plain"                  # saved before encryption
    assert vault.encrypt(token) == token                      # never twice
    assert vault.encrypt("") == ""


def test_masks_keep_the_host_and_last_four():
    assert vault.mask(HOOK) == "https://discord.com/••••9876"
    assert vault.mask("o.abcdefghijkl1234") == "••••1234"
    assert vault.mask("short") == "••••"   # too short to show any of it
    assert vault.mask_headers("Authorization: Bearer abcdefghijk9999\nX-Id: 7") == \
        "Authorization: ••••9999\nX-Id: ••••"


def test_every_channel_names_its_secrets():
    assert set(vault.SECRET_FIELDS) == set(channels.CHANNELS)
    assert vault.SECRET_FIELDS["webhook"] == ("url", "headers")


def test_restore_swaps_a_mask_back_even_when_steps_moved():
    stored = vault.encrypt_steps([
        {"type": "telegram", "config": {"bot_token": "111:AAAAbbbbCCCC", "chat_id": "1"}},
        {"type": "discord_webhook", "config": {"webhook_url": HOOK}}])
    shown = vault.mask_steps(stored)
    assert shown[1]["config"]["webhook_url"] == vault.mask(HOOK)
    incoming = [shown[1], shown[0]]                           # reordered in the builder
    restored = vault.restore_steps(incoming, stored)
    assert restored[0]["config"]["webhook_url"] == HOOK
    assert restored[1]["config"]["bot_token"] == "111:AAAAbbbbCCCC"


def test_a_mask_with_nothing_behind_it_is_refused():
    with pytest.raises(vault.MaskedSecretLost):
        vault.restore_steps([{"type": "discord_webhook",
                              "config": {"webhook_url": vault.mask(HOOK)}}], [])


def test_masked_headers_keep_their_values_by_name():
    stored = vault.encrypt_steps([{"type": "webhook", "config": {
        "url": "https://h.example/x", "headers": "Authorization: Bearer abcdefghijk9999\nX-Id: 7"}}])
    shown = vault.mask_steps(stored)[0]["config"]
    edited = dict(shown, headers=shown["headers"] + "\nX-New: hello")
    out = vault.restore_steps([{"type": "webhook", "config": edited}], stored)[0]["config"]
    assert out["headers"] == "Authorization: Bearer abcdefghijk9999\nX-Id: 7\nX-New: hello"
    assert out["url"] == "https://h.example/x"


def test_redact_takes_tokens_out_of_a_telegram_error(monkeypatch):
    import requests

    def boom(url, **kw):
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}")
    monkeypatch.setattr(channels.requests, "post", boom)
    with pytest.raises(channels.NoteError) as e:
        channels.send_telegram({"bot_token": "999:SECRETBOTTOKEN", "chat_id": "1"}, {})
    assert "SECRETBOTTOKEN" not in str(e.value) and e.value.retry is True


# ── the automation api: masked out, kept on save, encrypted at rest ─────────

class _AutoDB:
    def __init__(self, row=None):
        self.rows = {}
        if row:
            self.rows[row["id"]] = row

    def get_automation(self, aid):
        r = self.rows.get(int(aid))
        return dict(r) if r else None

    def update_automation(self, aid, **kw):
        self.rows[int(aid)].update(kw)
        return True

    def get_all_automations(self):
        return [dict(r) for r in self.rows.values()]

    def get_automations(self, profile_id=None):
        return self.get_all_automations()

    def create_automation(self, name, trigger_type, trigger_config, action_type, action_config,
                          profile_id, notify_type, notify_config, then_actions, group_name, owned_by=None):
        aid = len(self.rows) + 1
        self.rows[aid] = {"id": aid, "name": name, "trigger_type": trigger_type,
                          "trigger_config": trigger_config, "action_type": action_type,
                          "action_config": action_config, "profile_id": profile_id,
                          "notify_type": notify_type, "notify_config": notify_config,
                          "then_actions": then_actions, "group_name": group_name, "enabled": 1,
                          "last_result": None}
        return aid


def _plain_row():
    steps = [{"type": "discord_webhook", "config": {"webhook_url": HOOK, "message": "hi"}}]
    return {"id": 1, "name": "N", "trigger_type": "schedule", "trigger_config": "{}",
            "action_type": "notify_only", "action_config": "{}", "profile_id": 1,
            "notify_type": "discord_webhook", "notify_config": json.dumps(steps[0]["config"]),
            "then_actions": json.dumps(steps), "last_result": None, "enabled": 1}


def test_create_encrypts_and_get_masks():
    from core.automation import api
    db = _AutoDB()
    body, status = api.create_automation(db, None, 1, {
        "name": "N", "then_actions": [{"type": "discord_webhook", "config": {"webhook_url": HOOK}}]})
    assert status == 200
    raw = db.rows[body["id"]]
    assert HOOK not in raw["then_actions"] and HOOK not in raw["notify_config"]
    shown = api.get_automation(db, body["id"])
    assert shown["then_actions"][0]["config"]["webhook_url"] == vault.mask(HOOK)
    assert shown["notify_config"]["webhook_url"] == vault.mask(HOOK)


def test_saving_the_mask_back_keeps_the_secret():
    from core.automation import api
    db = _AutoDB(_plain_row())
    shown = api.get_automation(db, 1)
    shown["then_actions"][0]["config"]["message"] = "changed"
    body, status = api.update_automation(db, None, 1, {"then_actions": shown["then_actions"]})
    assert status == 200, body
    saved = vault.decrypt_steps(db.rows[1]["then_actions"])[0]["config"]
    assert saved == {"webhook_url": HOOK, "message": "changed"}
    assert vault.is_encrypted(json.loads(db.rows[1]["then_actions"])[0]["config"]["webhook_url"])


def test_saving_a_new_secret_replaces_it():
    from core.automation import api
    db = _AutoDB(_plain_row())
    new = "https://discord.com/api/webhooks/9/NEWNEWNEW"
    api.update_automation(db, None, 1, {"then_actions": [
        {"type": "discord_webhook", "config": {"webhook_url": new}}]})
    assert vault.decrypt_steps(db.rows[1]["then_actions"])[0]["config"]["webhook_url"] == new


def test_saving_an_unmatched_mask_is_a_400_and_saves_nothing():
    from core.automation import api
    db = _AutoDB(_plain_row())
    before = db.rows[1]["then_actions"]
    body, status = api.update_automation(db, None, 1, {"then_actions": [
        {"type": "discord_webhook", "config": {"webhook_url": "https://x.example/••••zzzz"}}]})
    assert status == 400 and "Type it in again" in body["error"]
    assert db.rows[1]["then_actions"] == before


def test_start_encrypts_plain_configs_in_place():
    from core.automation_engine import AutomationEngine
    db = _AutoDB(_plain_row())
    e = AutomationEngine.__new__(AutomationEngine)
    e.db = db
    assert e.encrypt_saved_note_secrets() == 1
    raw = db.rows[1]
    assert HOOK not in raw["then_actions"] and HOOK not in raw["notify_config"]
    assert vault.decrypt_steps(raw["then_actions"])[0]["config"]["webhook_url"] == HOOK
    assert json.loads(raw["then_actions"])[0]["config"]["message"] == "hi"   # the rest untouched
    assert e.encrypt_saved_note_secrets() == 0                                # idempotent


def test_start_runs_the_encryption():
    import inspect
    from core.automation_engine import AutomationEngine
    assert "self.encrypt_saved_note_secrets()" in inspect.getsource(AutomationEngine.start)


# ── the routes ───────────────────────────────────────────────────────────────

@pytest.fixture()
def routes(monkeypatch, tmp_path):
    from flask import Flask
    import api.automations as auto_api
    from core.notify import outbox as ob

    class _DB:
        database_path = str(tmp_path / "o.db")

        def _get_connection(self):
            return sqlite3.connect(self.database_path)
    box = ob.Outbox(lambda: _DB())
    ob.set_outbox(box)
    db = _AutoDB(_plain_row())
    sent = []

    class _Engine:
        def _send_discord_notification(self, config, variables):
            sent.append(config)
        _send_pushbullet_notification = _send_telegram_notification = None
        _send_ntfy_notification = _send_gotify_notification = _send_webhook = None

    monkeypatch.setattr(auto_api, "automation_engine", _Engine())
    monkeypatch.setattr(auto_api, "get_database", lambda: db)
    who = {"admin": True, "pid": 1}
    monkeypatch.setattr(auto_api, "is_admin_request", lambda: who["admin"])
    import core.profile_context as pc
    monkeypatch.setattr(pc, "is_admin_request", lambda: who["admin"])     # admin_only reads this one
    monkeypatch.setattr(auto_api, "get_current_profile_id", lambda: who["pid"])
    app = Flask(__name__)
    app.register_blueprint(auto_api.bp)
    yield SimpleNamespace(client=app.test_client(), sent=sent, box=box, who=who)
    ob.set_outbox(None)


def test_test_notify_uses_the_saved_secret_behind_a_mask(routes):
    r = routes.client.post("/api/automations/test-notify", json={
        "type": "discord_webhook", "automation_id": 1,
        "config": {"webhook_url": vault.mask(HOOK), "message": "x"}})
    assert r.get_json() == {"success": True}
    assert routes.sent[0]["webhook_url"] == HOOK


def test_test_notify_without_the_automation_says_retype(routes):
    r = routes.client.post("/api/automations/test-notify", json={
        "type": "discord_webhook", "config": {"webhook_url": vault.mask(HOOK)}})
    assert r.get_json()["success"] is False and routes.sent == []


def test_outbox_routes_scope_and_replay_is_admin_only(routes, monkeypatch):
    def nope(*a, **k):
        raise channels.NoteError("Webhook returned 404: gone")
    monkeypatch.setattr(routes.box, "_deliver", nope)
    routes.box.send_now("webhook", {"url": "https://h.example/1"}, {}, profile_id=1, source_name="mine")
    routes.box.send_now("webhook", {"url": "https://h.example/2"}, {}, profile_id=5, source_name="ana")
    admin = routes.client.get("/api/automations/outbox").get_json()
    assert admin["dead"] == 2
    routes.who.update(admin=False, pid=5)
    member = routes.client.get("/api/automations/outbox").get_json()
    assert [n["source_name"] for n in member["notes"]] == ["ana"]
    note = member["notes"][0]["id"]
    assert routes.client.post(f"/api/automations/outbox/{note}/replay").status_code == 403
    routes.who.update(admin=True, pid=1)
    assert routes.client.post(f"/api/automations/outbox/{note}/replay").get_json()["success"] is True
    assert routes.client.post("/api/automations/outbox/9999/replay").status_code == 404


# ── video connections on the shared channels ─────────────────────────────────

@pytest.fixture()
def vdb():
    class _VDB:
        def __init__(self):
            self.s = {}

        def get_setting(self, k):
            return self.s.get(k)

        def set_setting(self, k, v):
            self.s[k] = v
    return _VDB()


def test_connections_are_encrypted_at_rest_and_masked_out(vdb):
    import core.video.notifications as nt
    conn = nt.save_connection(vdb, {"type": "discord", "url": HOOK, "name": "d"})
    assert HOOK not in vdb.s["notify_connections"]
    assert nt.load_connections(vdb)[0]["url"] == HOOK
    assert nt.masked(conn)["url"] == vault.mask(HOOK)
    # the editor saves the mask back on every change: the url stays
    again = nt.save_connection(vdb, {**nt.masked(conn), "name": "renamed"})
    assert again["url"] == HOOK and again["name"] == "renamed"
    with pytest.raises(nt.MaskedSecretLost):
        nt.save_connection(vdb, {"type": "discord", "url": "https://x/••••zzzz"})


def test_an_existing_plain_config_is_migrated_in_place(vdb):
    import core.video.notifications as nt
    old = [{"id": 1, "name": "d", "type": "discord", "url": HOOK, "token": "", "chat_id": "",
            "events": ["video_download_completed"], "enabled": True},
           {"id": 2, "name": "t", "type": "telegram", "url": "", "token": "111:BOTTOKEN",
            "chat_id": "42", "events": ["video_download_failed"], "enabled": False}]
    vdb.s["notify_connections"] = json.dumps(old)
    assert nt.migrate_connections(vdb) == 2
    raw = vdb.s["notify_connections"]
    assert HOOK not in raw and "BOTTOKEN" not in raw
    loaded = nt.load_connections(vdb)
    assert [c["url"] or c["token"] for c in loaded] == [HOOK, "111:BOTTOKEN"]
    assert loaded[1]["enabled"] is False and loaded[1]["chat_id"] == "42"
    assert nt.migrate_connections(vdb) == 0


def test_video_gets_ntfy_gotify_and_pushbullet(vdb, posts):
    import core.video.notifications as nt
    assert nt.normalize_connection({"type": "ntfy", "topic": ""}) is None
    assert nt.normalize_connection({"type": "gotify", "server": "https://g.example"}) is None
    assert nt.normalize_connection({"type": "pushbullet"}) is None
    ntfy = nt.save_connection(vdb, {"type": "ntfy", "topic": "films", "server": "https://ntfy.example",
                                    "token": "tk_abcdefghij", "priority": 9})
    assert ntfy["priority"] == 5                     # ntfy runs 1-5
    gotify = nt.save_connection(vdb, {"type": "gotify", "server": "https://g.example", "token": "AppTok12345"})
    push = nt.save_connection(vdb, {"type": "pushbullet", "token": "o.pushpushpush"})
    for c in (ntfy, gotify, push):
        assert nt._send(c, "video_download_completed", {"title": "Heat"}) == (True, "")
    assert posts[0]["url"] == "https://ntfy.example"
    assert posts[0]["json"]["topic"] == "films" and posts[0]["json"]["message"] == "✅ Imported: Heat"
    assert posts[0]["headers"]["Authorization"] == "Bearer tk_abcdefghij"
    assert posts[1]["url"] == "https://g.example/message" and posts[1]["params"] == {"token": "AppTok12345"}
    assert posts[2]["headers"]["Access-Token"] == "o.pushpushpush"
    assert "AppTok12345" not in vdb.s["notify_connections"]


def test_video_events_go_to_the_outbox(vdb, monkeypatch, tmp_path):
    import core.video.notifications as nt
    from core.notify import outbox as ob

    class _DB:
        database_path = str(tmp_path / "v.db")

        def _get_connection(self):
            return sqlite3.connect(self.database_path)
    box = ob.Outbox(lambda: _DB())
    ob.set_outbox(box)
    try:
        conn = nt.save_connection(vdb, {"type": "webhook", "url": "https://h.example/v", "name": "hook"})
        nt._enqueue(conn, "video_download_failed", {"title": "Heat", "error": "no seeds"})
        row = box.claim_due()[0]
        assert row["channel"] == "webhook" and row["side"] == "video" and row["source"] == "video"
        assert json.loads(row["body"]) == {"event": "video_download_failed",
                                           "message": "❌ Download failed: Heat (no seeds)",
                                           "data": {"title": "Heat", "error": "no seeds"}}
        assert "h.example" not in row["config"]
        assert vault.decrypt_config("webhook", json.loads(row["config"]))["url"] == "https://h.example/v"
    finally:
        ob.set_outbox(None)


def test_video_api_masks_and_tests_with_the_saved_secret(vdb, monkeypatch, posts):
    from flask import Flask, g
    import api.video as videoapi
    import core.video.sources as sources
    monkeypatch.setattr(sources, "resolve_video_server", lambda: "plex")
    monkeypatch.setattr(videoapi, "_video_db", vdb)
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")

    @app.before_request
    def _admin():
        g.profile_id, g.is_admin, g.can_download = 1, True, True
    c = app.test_client()
    made = c.post("/api/video/notifications", json={"type": "discord", "url": HOOK, "name": "d"}).get_json()
    assert made["url"] == vault.mask(HOOK)
    listed = c.get("/api/video/notifications").get_json()
    assert listed["connections"][0]["url"] == vault.mask(HOOK)
    assert set(listed["types"]) == {"discord", "webhook", "telegram", "ntfy", "gotify", "pushbullet"}
    assert c.post("/api/video/notifications/test", json=listed["connections"][0]).status_code == 200
    assert posts[-1]["url"] == HOOK
    monkeypatch.setattr(videoapi, "_video_db", None)


# ── variables ────────────────────────────────────────────────────────────────

def test_every_variable_a_block_names_is_in_the_catalogue():
    from core.automation.blocks import ACTIONS, NOTIFICATIONS, TRIGGERS
    from core.notify.variables import BASE_VARIABLES, CATALOGUE
    missing = sorted({v for b in TRIGGERS + ACTIONS + NOTIFICATIONS for v in b.get("variables") or []
                      if not CATALOGUE.get(v)} | {v for v in BASE_VARIABLES if not CATALOGUE.get(v)})
    assert missing == []


def test_both_builders_get_the_same_catalogue():
    from core.automation.blocks import blocks_for_scope
    music, video = blocks_for_scope("music"), blocks_for_scope("video")
    assert music["variable_help"]["path"] == video["variable_help"]["path"]
    assert "lib2_track_id" in music["variable_help"] and "profile" in video["variable_help"]
    td = next(b for b in music["triggers"] if b["type"] == "track_downloaded")
    for v in ("path", "album_path", "lib2_track_id", "lib2_album_id", "musicbrainz_track_id",
              "musicbrainz_album_id", "musicbrainz_artist_id"):
        assert v in td["variables"]
    assert all("profile" in b["variables"] for b in music["notifications"] if b.get("variables"))


def _lib2(tmp_path):
    path = tmp_path / "lib.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, musicbrainz_id TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, primary_artist_id INTEGER, musicbrainz_id TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, musicbrainz_id TEXT, isrc TEXT);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT, file_state TEXT);
        INSERT INTO lib2_artists VALUES (4, 'mb-artist');
        INSERT INTO lib2_albums VALUES (3, 4, 'mb-release');
        INSERT INTO lib2_tracks VALUES (2, 3, 'mb-recording', 'USRC1');
        INSERT INTO lib2_track_files VALUES (9, 2, '/music/A/B/01 x.flac', 'active');
    """)
    conn.commit()
    conn.close()
    return lambda: sqlite3.connect(path)


def test_library_ids_for_a_landed_file(tmp_path):
    from core.notify.variables import library_vars_for_path
    connect = _lib2(tmp_path)
    assert library_vars_for_path("/music/A/B/01 x.flac", connect) == {
        "lib2_file_id": "9", "lib2_track_id": "2", "musicbrainz_track_id": "mb-recording",
        "isrc": "USRC1", "lib2_album_id": "3", "musicbrainz_album_id": "mb-release",
        "lib2_artist_id": "4", "musicbrainz_artist_id": "mb-artist"}
    assert library_vars_for_path("/not/there.flac", connect) == {}
    assert library_vars_for_path("", connect) == {}


def test_track_downloaded_carries_path_and_ids(tmp_path, monkeypatch):
    import core.imports.side_effects as se
    connect = _lib2(tmp_path)
    monkeypatch.setattr(se, "get_database", lambda: SimpleNamespace(_get_connection=connect))
    emitted = []
    engine = SimpleNamespace(emit=lambda t, d: emitted.append((t, d)))
    se.emit_track_downloaded({"track_info": {"name": "x", "artists": [{"name": "A"}], "album": {"name": "B"}},
                              "_final_path": "/music/A/B/01 x.flac", "profile_id": 5}, engine)
    kind, data = emitted[0]
    assert kind == "track_downloaded"
    assert data["path"] == "/music/A/B/01 x.flac" and data["album_path"] == "/music/A/B"
    assert data["lib2_track_id"] == "2" and data["musicbrainz_album_id"] == "mb-release"
    assert data["artist"] == "A" and data["album"] == "B"


def test_import_vars_name_the_album_folder(tmp_path, monkeypatch):
    import core.notify.variables as nv
    connect = _lib2(tmp_path)
    real = nv.library_vars_for_path
    monkeypatch.setattr(nv, "library_vars_for_path", lambda p, c=None: real(p, connect))
    out = nv.import_vars(["/music/A/B/01 x.flac", "/music/A/B/02 y.flac"])
    assert out["album_path"] == "/music/A/B" and out["path"] == "/music/A/B"
    assert out["lib2_album_id"] == "3" and out["musicbrainz_artist_id"] == "mb-artist"
    assert "lib2_track_id" not in out               # an album, not one track
    assert nv.import_vars([]) == {}
    import os
    discs = [os.path.join("music", "A", "B", "CD1", "01.flac"), os.path.join("music", "A", "B", "CD2", "01.flac")]
    assert nv.import_vars(discs)["album_path"] == os.path.join("music", "A", "B")


def test_the_import_emitters_pass_where_it_landed():
    import inspect
    import core.auto_import_worker as aiw
    import core.imports.routes as routes
    src = inspect.getsource(aiw)
    assert "where = import_vars(reid_final_paths)" in src and src.count("**where,") == 2
    rsrc = inspect.getsource(routes._emit_import_completed)
    assert "where = import_vars(final_paths)" in rsrc
    assert "final_paths=landed," in inspect.getsource(routes)


def test_profile_vars():
    from core.notify.variables import profile_vars
    db = SimpleNamespace(get_profile=lambda pid: {"name": "Ana"} if pid == 5 else None)
    assert profile_vars(db, 5) == {"profile": "Ana", "profile_id": "5"}
    assert profile_vars(db, [5]) == {"profile": "Ana", "profile_id": "5"}
    assert profile_vars(db, [5, 6]) == {}            # several people: nobody in particular
    assert profile_vars(db, None) == {}


# ── New Release Found says what was found (#2932) ───────────────────────────

def test_a_new_release_note_names_the_releases_the_tracks_and_a_cover():
    from core.notify.variables import new_release_vars
    found = [{"track": "Drift", "album": "Kintsugi", "image_url": ""},
             {"track": "Glow", "album": "Kintsugi", "image_url": "https://i.example/k.jpg"},
             {"track": "Solo", "album": "Solo", "image_url": "https://i.example/s.jpg"}]
    assert new_release_vars(found) == {"releases": "Kintsugi, Solo", "releases_typed": "Kintsugi, Solo",
                                       "release_type": "", "tracks": "Drift, Glow, Solo",
                                       "image_url": "https://i.example/k.jpg"}
    many = [{"track": f"T{n}", "album": "Box", "image_url": "/local/only.jpg"} for n in range(14)]
    said = new_release_vars(many)
    assert said["tracks"].endswith("T9 and 4 more") and said["releases"] == "Box" and said["image_url"] == ""
    assert new_release_vars(None) == {"releases": "", "releases_typed": "", "release_type": "", "tracks": "",
                                      "image_url": ""}


def test_the_new_release_trigger_offers_what_it_sends():
    from core.automation import blocks
    trigger = next(b for b in blocks.TRIGGERS if b["type"] == "watchlist_new_release")
    assert {"releases", "releases_typed", "release_type", "tracks", "image_url", "new_tracks", "added_to_wishlist"} <= set(trigger["variables"])
