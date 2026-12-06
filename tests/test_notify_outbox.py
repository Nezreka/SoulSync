"""the notification outbox (core/notify/outbox.py) and the automation steps
that go through it.

pinned here: a failed note retries with backoff and lands, gives up onto the
dead letter list after its tries (or at once when trying again can't help),
two senders never hold the same row, a crash mid-send is picked up when the
lease runs out, replay puts a dead note back, a member's steps still only
reach public addresses (checked again on every retry), and the run says
honestly whether a note went out or is waiting.

hermetic: every db is a temp sqlite file, every post is a fake, the clock is
ours. nothing here reaches the network.
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest

import core.notify.channels as channels
from core.notify import outbox as ob
from core.notify import vault


class _DB:
    def __init__(self, path):
        self.database_path = str(path)

    def _get_connection(self):
        return sqlite3.connect(self.database_path)


class _Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def cipher(monkeypatch):
    from cryptography.fernet import Fernet
    f = Fernet(Fernet.generate_key())
    monkeypatch.setattr(vault, "_cipher", (lambda v: f.encrypt(v.encode()).decode(),
                                           lambda v: f.decrypt(v.encode()).decode()))
    return f


@pytest.fixture()
def posts(monkeypatch):
    """every requests.post, faked. ``posts.replies`` is a list of status codes
    (or exceptions) handed out in order; empty means 200."""
    calls = []
    replies = []

    def fake_post(url, **kw):
        calls.append({"url": url, **kw})
        reply = replies.pop(0) if replies else 200
        if isinstance(reply, BaseException):
            raise reply
        return SimpleNamespace(status_code=reply, text="nope" if reply >= 400 else "ok",
                               json=lambda: {"ok": reply == 200})
    monkeypatch.setattr(channels.requests, "post", fake_post)
    return SimpleNamespace(calls=calls, replies=replies)


@pytest.fixture()
def box(tmp_path):
    clock = _Clock()
    o = ob.Outbox(lambda: _DB(tmp_path / "music.db"), clock=clock)
    o.clock = clock
    yield o
    o.stop()


def _rows(box):
    conn = sqlite3.connect(box._db_getter().database_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM notification_outbox ORDER BY id")]
    finally:
        conn.close()


DISCORD = {"webhook_url": "https://discord.example/api/webhooks/123/SECRETTOKEN", "message": "{name} done"}


# ── retry and backoff ────────────────────────────────────────────────────────

def test_backoff_doubles_from_a_minute_and_caps_at_an_hour():
    assert [ob.backoff_seconds(n) for n in range(1, 8)] == [60, 120, 240, 480, 960, 1920, 3600]


def test_a_503_waits_then_lands(box, posts):
    posts.replies.append(503)
    out = box.send_now("discord_webhook", DISCORD, {"name": "Nightly"}, source_name="Nightly")
    assert out["state"] == "retrying" and "503" in out["error"]
    row = _rows(box)[0]
    assert row["status"] == "pending" and row["attempts"] == 1
    assert row["next_attempt_at"] == box.clock.t + 60
    # not due yet: nothing is tried
    assert box.run_once() == 0 and len(posts.calls) == 1
    box.clock.t += 61
    assert box.run_once() == 1
    row = _rows(box)[0]
    assert row["status"] == "sent" and row["attempts"] == 2 and len(posts.calls) == 2
    # a sent note keeps no copy of the webhook url
    assert row["config"] is None


def test_a_network_error_retries_and_its_url_is_not_logged(box, posts):
    import requests
    posts.replies.append(requests.ConnectionError(
        "Max retries exceeded with url: /api/webhooks/123/SECRETTOKEN"))
    out = box.send_now("discord_webhook", DISCORD, {"name": "x"})
    assert out["state"] == "retrying"
    assert "SECRETTOKEN" not in out["error"] and "SECRETTOKEN" not in _rows(box)[0]["last_error"]


def test_after_six_tries_it_goes_on_the_dead_letter_list(box, posts):
    posts.replies.extend([500] * 6)
    box.send_now("discord_webhook", DISCORD, {"name": "x"})
    for _ in range(5):
        box.clock.t += 4000
        box.run_once()
    row = _rows(box)[0]
    assert row["status"] == "dead" and row["attempts"] == ob.MAX_ATTEMPTS == 6
    assert "500" in row["last_error"]
    box.clock.t += 99999
    assert box.run_once() == 0 and len(posts.calls) == 6       # dead stays dead


def test_a_404_is_dead_at_once(box, posts):
    posts.replies.append(404)
    out = box.send_now("discord_webhook", DISCORD, {"name": "x"})
    assert out["state"] == "dead" and "404" in out["error"]
    assert _rows(box)[0]["attempts"] == 1


def test_a_rate_limit_retries(box, posts):
    posts.replies.append(429)
    assert box.send_now("discord_webhook", DISCORD, {"name": "x"})["state"] == "retrying"


def test_a_missing_url_is_dead_at_once(box, posts):
    out = box.send_now("discord_webhook", {"message": "x"}, {})
    assert out["state"] == "dead" and "No webhook URL" in out["error"]
    assert posts.calls == []


# ── the lease ────────────────────────────────────────────────────────────────

def test_two_workers_never_hold_the_same_row(box, posts):
    box.enqueue("discord_webhook", DISCORD, {"name": "x"})
    first = box.claim_due()
    assert len(first) == 1
    assert box.claim_due() == []                     # leased: the second worker gets nothing
    # the lease runs out (the first worker died): someone else may take it
    box.clock.t += ob.LEASE_SECONDS + 1
    second = box.claim_due()
    assert [r["id"] for r in second] == [first[0]["id"]]
    # the first worker waking up late can't mark a row it no longer holds
    assert box.finish(first[0]["id"], first[0]["_token"], None)["state"] == "lost"
    assert _rows(box)[0]["status"] == "sending"
    assert box.finish(second[0]["id"], second[0]["_token"], None)["state"] == "sent"


def test_a_crash_mid_send_is_picked_up_when_the_lease_runs_out(box, posts):
    # the inline first try wrote the row and leased it, then the app died
    box.enqueue("discord_webhook", DISCORD, {"name": "x"}, claim=True)
    assert box.run_once() == 0                       # still leased
    box.clock.t += ob.LEASE_SECONDS + 1
    assert box.run_once() == 1
    row = _rows(box)[0]
    assert row["status"] == "sent" and row["attempts"] == 2 and len(posts.calls) == 1


def test_the_worker_thread_sends_what_is_queued(tmp_path, posts):
    import time
    o = ob.Outbox(lambda: _DB(tmp_path / "w.db"))
    o.start()
    try:
        o.enqueue("discord_webhook", DISCORD, {"name": "x"})
        deadline = time.time() + 10
        while time.time() < deadline and not posts.calls:
            time.sleep(0.05)
        assert len(posts.calls) == 1
    finally:
        o.stop()
    assert not o.running


# ── replay and the problem list ──────────────────────────────────────────────

def test_replay_puts_a_dead_note_back_with_fresh_tries(box, posts):
    posts.replies.append(404)
    out = box.send_now("discord_webhook", DISCORD, {"name": "x"}, source="automation",
                       source_id=7, source_name="Nightly", profile_id=5)
    probs = box.problems("music")
    assert probs["dead"] == 1 and probs["notes"][0]["replayable"] is True
    assert probs["notes"][0]["reason"].startswith("Discord webhook returned 404")
    assert box.problems("music", profile_id=5)["dead"] == 1
    assert box.problems("music", profile_id=9)["notes"] == []      # not theirs
    assert box.problems("video")["notes"] == []                    # not that side
    assert box.replay(out["id"]) is True
    row = _rows(box)[0]
    assert row["status"] == "pending" and row["attempts"] == 0
    assert box.run_once() == 1
    assert _rows(box)[0]["status"] == "sent"
    assert box.replay(out["id"]) is False            # sent: config gone, nothing to replay
    assert box.problems("music")["sent_24h"] == 1


def test_prune_drops_old_sent_and_dead_rows(box, posts):
    box.send_now("discord_webhook", DISCORD, {"name": "x"})
    posts.replies.append(404)
    box.send_now("discord_webhook", DISCORD, {"name": "y"})
    box.clock.t += 8 * 86400
    assert box.prune() == 1                          # the sent one; dead keeps 30 days
    box.clock.t += 30 * 86400
    assert box.prune() == 1


# ── secrets at rest in the outbox ────────────────────────────────────────────

def test_the_outbox_keeps_secrets_encrypted(box, posts):
    posts.replies.append(503)
    box.send_now("webhook", {"url": "https://hooks.example/abc", "headers": "Authorization: Bearer SEKRET"},
                 {"name": "x"})
    raw = _rows(box)[0]["config"]
    assert "SEKRET" not in raw and "hooks.example" not in raw
    stored = json.loads(raw)
    assert vault.is_encrypted(stored["url"]) and vault.is_encrypted(stored["headers"])
    box.clock.t += 61
    box.run_once()
    assert posts.calls[-1]["url"] == "https://hooks.example/abc"
    assert posts.calls[-1]["headers"]["Authorization"] == "Bearer SEKRET"


# ── a member's notes: public addresses only, every try ───────────────────────

def test_ssrf_guard_holds_on_the_first_try(box, posts, monkeypatch):
    import core.podcast_ingest_guard as guard
    monkeypatch.setattr(guard, "check_url", lambda url: (False, "private address"))
    out = box.send_now("webhook", {"url": "http://192.168.1.10/hook"}, {"name": "x"}, guard=True)
    assert out["state"] == "dead" and "public addresses only" in out["error"]
    assert posts.calls == []


def test_ssrf_guard_is_checked_again_on_retry(box, posts, monkeypatch):
    """a name that resolved public on the first try can point at the lan by
    the retry: the guard runs every time, not just once"""
    import core.podcast_ingest_guard as guard
    answers = [(True, ""), (False, "private address")]
    monkeypatch.setattr(guard, "check_url", lambda url: answers.pop(0))
    posts.replies.append(503)
    out = box.send_now("webhook", {"url": "https://flips.example/h"}, {"name": "x"}, guard=True)
    assert out["state"] == "retrying"
    assert posts.calls[0]["allow_redirects"] is False
    box.clock.t += 61
    box.run_once()
    row = _rows(box)[0]
    assert row["status"] == "dead" and "public addresses only" in row["last_error"]
    assert len(posts.calls) == 1


def test_an_admins_note_is_not_guarded(box, posts, monkeypatch):
    import core.podcast_ingest_guard as guard
    monkeypatch.setattr(guard, "check_url", lambda url: pytest.fail("admin notes aren't guarded"))
    assert box.send_now("webhook", {"url": "http://192.168.1.10/hook"}, {"name": "x"})["state"] == "sent"
    assert "allow_redirects" not in posts.calls[0]


# ── the engine: steps go through the outbox and the run says how ─────────────

class _EngineDB:
    def __init__(self, profiles):
        self.profiles = profiles

    def get_profile(self, pid):
        return self.profiles.get(int(pid))


@pytest.fixture()
def engine(box):
    from core.automation_engine import AutomationEngine
    e = AutomationEngine.__new__(AutomationEngine)
    e.db = _EngineDB({1: {"name": "Boulder", "is_admin": True}, 5: {"name": "Ana", "is_admin": False}})
    ob.set_outbox(box)
    yield e
    ob.set_outbox(None)


def _auto(steps, **kw):
    return {"id": 3, "name": "Nightly", "run_count": 0, "profile_id": 1, "is_system": 0,
            "then_actions": json.dumps(steps), **kw}


def test_a_step_that_fails_says_queued_will_retry(engine, box, posts):
    posts.replies.append(503)
    result = {"status": "completed"}
    engine._execute_then_actions(_auto([{"type": "discord_webhook", "config": DISCORD}]), result)
    assert result["notify"].startswith("Discord queued, will retry")
    row = _rows(box)[0]
    assert row["status"] == "pending" and row["source"] == "automation" and row["source_id"] == "3"
    assert row["source_name"] == "Nightly" and row["side"] == "music"


def test_a_step_that_lands_adds_nothing_to_the_result(engine, box, posts):
    result = {"status": "completed"}
    engine._execute_then_actions(_auto([{"type": "discord_webhook", "config": DISCORD}]), result)
    assert "notify" not in result
    assert _rows(box)[0]["status"] == "sent"


def test_a_dead_step_says_failed_with_the_reason(engine, box, posts):
    posts.replies.append(401)
    result = {"status": "completed"}
    engine._execute_then_actions(_auto([{"type": "discord_webhook", "config": DISCORD}]), result)
    assert result["notify"].startswith("Discord failed: Discord webhook returned 401")


def test_a_members_step_to_a_private_address_is_refused(engine, box, posts, monkeypatch):
    import core.podcast_ingest_guard as guard
    monkeypatch.setattr(guard, "check_url", lambda url: (url.startswith("https://public."), "private"))
    steps = [{"type": "webhook", "config": {"url": "http://192.168.1.10/hook"}},
             {"type": "discord_webhook", "config": {"webhook_url": "https://public.example/x"}}]
    result = {"status": "ok"}
    engine._execute_then_actions(_auto(steps, profile_id=5), result)
    assert [c["url"] for c in posts.calls] == ["https://public.example/x"]
    assert posts.calls[0]["allow_redirects"] is False
    assert "Webhook failed: Notes from your own automations go to public addresses only" in result["notify"]
    assert [r["status"] for r in _rows(box)] == ["dead", "sent"]


def test_encrypted_steps_are_decrypted_to_send(engine, posts):
    steps = vault.encrypt_steps([{"type": "discord_webhook", "config": DISCORD}])
    assert vault.is_encrypted(steps[0]["config"]["webhook_url"])
    engine._execute_then_actions(_auto(steps), {"status": "completed"})
    assert posts.calls[0]["url"] == DISCORD["webhook_url"]


def test_the_run_variables_carry_profile_and_path(engine, posts):
    step = {"type": "webhook", "config": {"url": "https://h.example/x"}}
    engine._execute_then_actions(
        _auto([step]),
        {"status": "completed", "_event_owner": 5, "dest_path": "/tv/Show/S01E01.mkv"})
    body = posts.calls[0]["json"]
    assert body["profile"] == "Ana" and body["profile_id"] == "5"
    assert body["path"] == "/tv/Show/S01E01.mkv"


def test_a_bare_engine_without_an_outbox_still_sends(posts):
    from core.automation_engine import AutomationEngine
    e = AutomationEngine.__new__(AutomationEngine)
    result = {"status": "completed"}
    e._execute_then_actions(_auto([{"type": "discord_webhook", "config": DISCORD}]), result)
    assert len(posts.calls) == 1 and "notify" not in result


def test_the_dispatch_goes_through_the_outbox():
    """the wiring, not the helper: _execute_then_actions must route every
    note type through _send_note, and _send_note through the outbox"""
    import inspect
    from core.automation_engine import AutomationEngine
    src = inspect.getsource(AutomationEngine._execute_then_actions)
    assert "outcome = self._send_note(t, c, variables, guard, automation)" in src
    send = inspect.getsource(AutomationEngine._send_note)
    assert "outbox.send_now(" in send and "vault.decrypt_config(" in send


def test_the_outbox_starts_with_the_app():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1].joinpath("web_server.py").read_text(encoding="utf-8")
    assert "get_outbox().start()" in src
    assert 'defer_or_call(_start_notify_outbox, get_database(), "notification outbox")' in src
    assert "migrate_connections(get_video_db())" in src


def test_the_music_database_creates_the_table():
    import inspect
    from database import music_database
    assert "_ensure_outbox_schema(cursor)" in inspect.getsource(music_database)
