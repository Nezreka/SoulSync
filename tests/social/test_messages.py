"""messages between two servers, with a made-up metasync in between
(fake_metasync.py): what arrives, what doesn't, and what nobody else sees"""

from __future__ import annotations

import base64
import json
import logging
import shutil
import sqlite3
import time
import uuid

import pytest

from core.player import playlist_catalog as CAT
from core.settings import ConfigManager
from core.social import boxes as B
from core.social import messages as M
from core.social import metasync_social as MS
from core.social.message_store import Store
from core.social.message_worker import ACTIVE_FOR, SLOWEST, Worker
from database.player_database import PlayerDatabase
from tests.social.fake_metasync import FakeMetaSync


class Server:
    """one soulsync, with one person on it"""

    def __init__(self, folder, name: str, metasync: FakeMetaSync, monkeypatch, pid: int = 1):
        folder.mkdir(exist_ok=True)
        monkeypatch.setenv("DATABASE_PATH", str(folder / "music.db"))
        monkeypatch.setenv("SOULSYNC_CONFIG_PATH", str(folder / "config.json"))
        self.folder, self.name, self.metasync, self.pid = folder, name, metasync, pid
        self.config = ConfigManager(str(folder / "config.json"))
        self.config.set("metasync.node_url", "http://node.test")
        self.config.set("metasync.local_api_key", "k")
        self.db = PlayerDatabase(str(folder / "player.db"))
        MS.ensure_local_profile(self.db, self.config, pid)
        self.db.update_social_profile(pid, enabled=True, handle=name, display_name=name.title(), show_top_plays=False)
        self.sync()
        self.sin = f"sp_{name}"
        self.store = Store(self.db)

    @property
    def row(self):
        return self.db.get_social_profile(self.pid)

    def sync(self):
        return MS.sync_profile(self.db, None, self.config, self.pid)

    def look(self):
        """what the worker does when it's due"""
        M.pick_up(self.db, self.config, self.pid)
        M.flush(self.db, self.config, self.pid)
        return M.tell(self.db, self.config, self.pid)

    def peer(self, other: "Server"):
        MS.friends(self.db, self.config, self.pid)
        return self.store.peer(self.pid, other.sin)

    def say(self, other: "Server", text: str, new=None):
        return M.write(self.db, self.config, self.pid, self.peer(other), text, new)

    def talk(self, other: "Server"):
        return [("me" if m["direction"] == "out" else "them", m["body"]) for m in self.store.page(self.pid, other.sin)]

    def last(self, other: "Server"):
        return self.store.page(self.pid, other.sin)[-1]


@pytest.fixture
def metasync(monkeypatch):
    fake = FakeMetaSync()
    monkeypatch.setattr(CAT, "_call", fake.call)
    monkeypatch.setattr(MS, "_published_entry_keys", lambda *a: [])
    M._unknown_since.clear()
    return fake


@pytest.fixture
def two(tmp_path, metasync, monkeypatch):
    alice = Server(tmp_path / "a", "alice", metasync, monkeypatch)
    bob = Server(tmp_path / "b", "bob", metasync, monkeypatch, pid=4)
    metasync.befriend(alice.sin, bob.sin)
    return alice, bob


def test_there_and_back_and_both_know_it_arrived(two, metasync):
    alice, bob = two
    assert alice.say(bob, "heard the new one?")["state"] == "sent"
    assert bob.talk(alice) == []
    bob.look()
    assert bob.talk(alice) == [("them", "heard the new one?")] and bob.store.unread(4) == {alice.sin: 1}
    alice.look()
    assert alice.last(bob)["delivered_at"] and not alice.last(bob)["read_at"]
    bob.say(alice, "twice already")
    bob.store.mark_read(4, alice.sin, 1 << 40, time.time())
    bob.look()
    alice.look()
    assert alice.talk(bob) == [("me", "heard the new one?"), ("them", "twice already")]
    assert alice.store.page(1, bob.sin)[0]["read_at"]
    bob.look()      # the last thing under way is alice's "it's here", and nobody answers that
    asked = len(metasync.boxes)
    alice.look()
    assert all(b["delivered"] for b in metasync.boxes) and len(metasync.boxes) == asked


def test_metasync_and_the_logs_never_see_a_word(two, metasync, caplog):
    alice, bob = two
    secret = "the surprise party is on friday"
    with caplog.at_level(logging.DEBUG):
        alice.say(bob, secret)
        bob.look()
        alice.look()
    everything = json.dumps([[*a] for a in metasync.asks]) + json.dumps(metasync.boxes) + caplog.text
    everything += "".join(base64.b64decode(b["ciphertext"]).decode("latin-1") for b in metasync.boxes)
    for word in ("surprise", "party", "friday", base64.b64encode(secret.encode()).decode()[:20]):
        assert word not in everything
    private = alice.config._decrypt_value(alice.row["enc_private_key_enc"])
    assert private not in everything and alice.row["enc_private_key_enc"] not in everything
    # nor does the page get them
    assert not {"enc_private_key_enc", "enc_key_history", "enc_key_out"} & set(MS.local_view(alice.row))


def test_a_bent_box_is_dropped_and_the_next_one_still_comes(two, metasync, caplog):
    alice, bob = two
    alice.say(bob, "one")
    alice.say(bob, "two")
    raw = bytearray(base64.b64decode(metasync.boxes[0]["ciphertext"]))
    raw[60] ^= 1
    metasync.boxes[0]["ciphertext"] = base64.b64encode(bytes(raw)).decode()
    bob.look()
    assert bob.talk(alice) == [("them", "two")]
    assert all(b["delivered"] for b in metasync.boxes if b["to"] == bob.sin)
    alice.look()        # and alice isn't told that it arrived
    assert [bool(m["delivered_at"]) for m in alice.store.page(1, bob.sin)] == [False, True]


@pytest.mark.parametrize("inside", [
    {"type": "text"}, {"type": "text", "text": 7}, {"type": "text", "text": "\u0000\u0007"},
    {"type": "text", "text": "  "}, {"type": "receipt", "delivered": "all", "read": 3},
    {"type": "receipt", "delivered": [None, {}, "x" * 9]}])
def test_nonsense_from_a_friend_stops_nothing(two, metasync, inside):
    alice, bob = two
    alice.say(bob, "before")
    peer = alice.store.peer(1, bob.sin)
    private = alice.config._decrypt_value(alice.row["enc_private_key_enc"])
    assert M._post(alice.config, alice.row, private, peer, str(uuid.uuid4()), inside) is None
    alice.say(bob, "after")
    bob.look()
    assert bob.talk(alice) == [("them", "before"), ("them", "after")]
    assert all(b["delivered"] for b in metasync.boxes if b["to"] == bob.sin)


def test_nonsense_that_only_a_made_up_client_sends(two, metasync):
    """json can say things python won't write: half a letter, a number without an end"""
    _alice, bob = two
    taking = M._Taking(bob.db, bob.config, bob.row, [])
    for inside in ({"type": "text", "text": "ok", "at": 10 ** 400}, {"type": "receipt", "read": "\ud800"},
                   {"type": "receipt", "delivered": ["\ud800"]}):
        taking._whose = lambda *a: {"friend": True}
        taking._open = lambda *a, inside=inside: inside
        box = {"id": str(uuid.uuid4()), "sender_profile_id": "sp_alice",
               "ciphertext": base64.b64encode(b"\1" + b"k" * 80).decode(), "nonce": ""}
        assert taking.take(box)[1] is True


def test_what_a_newer_soulsync_sends_is_kept_as_something(two):
    alice, bob = two
    alice.say(bob, "hi")
    private = alice.config._decrypt_value(alice.row["enc_private_key_enc"])
    M._post(alice.config, alice.row, private, alice.store.peer(1, bob.sin), str(uuid.uuid4()), {"type": "song", "id_of": 7})
    bob.look()
    assert bob.last(alice)["kind"] == "other" and bob.last(alice)["body"] == ""


def test_only_friends_and_the_same_words_when_blocked(two, metasync):
    alice, bob = two
    alice.say(bob, "still friends")
    alice.say(bob, "not picked up yet")
    metasync.unfriend(alice.sin, bob.sin)
    # alice's server hasn't heard of it yet: metasync says no
    peer = {**alice.store.peer(1, bob.sin)}
    kept = M.write(alice.db, alice.config, 1, peer, "hello?")
    assert kept["state"] == "failed" and M.why(kept["reason"]) == "You are no longer friends."
    with pytest.raises(M.Refused, match="no longer friends"):
        alice.say(bob, "hello??")
    bob.look()
    assert bob.talk(alice) == []
    assert [t for _, t in alice.talk(bob)] == ["still friends", "not picked up yet", "hello?"]     # what was written stays
    metasync.befriend(alice.sin, bob.sin)
    assert alice.say(bob, "back again")["state"] == "sent"


def test_a_friend_without_messages(two, metasync):
    alice, bob = two
    M.turn(bob.db, bob.config, bob.row, False)
    bob.sync()
    assert metasync.profiles[bob.sin]["enc_public_key"] is None
    with pytest.raises(M.Refused, match="They have not turned on messaging yet."):
        alice.say(bob, "hi")
    public = bob.row["enc_public_key"]
    M.turn(bob.db, bob.config, bob.row, True)
    bob.sync()
    assert bob.row["enc_public_key"] == public      # the same key as before
    assert alice.say(bob, "hi")["state"] == "sent"


def test_sent_twice_is_one_message(two, metasync):
    alice, bob = two
    new = str(uuid.uuid4())
    alice.say(bob, "once", new)
    alice.say(bob, "once", new)
    assert len(metasync.boxes) == 1 and len(alice.talk(bob)) == 1
    bob.look()
    metasync.boxes[0]["delivered"] = False      # the ack got lost
    bob.look()
    assert bob.talk(alice) == [("them", "once")]
    captured = next(s for m, p, s in metasync.asks if (m, p) == ("POST", "/local/social/messages"))
    assert metasync.call(None, "POST", "/local/social/messages", json=captured) == (False, {"error": "replay_detected"})


def test_a_lost_answer_is_not_a_lost_message(two, metasync, monkeypatch):
    """metasync took it and the answer never came back. the next try is sealed
    anew, so metasync sees its id with other content"""
    alice, bob = two

    def lost(config, method, path, **said):
        answer = metasync.call(config, method, path, **said)
        return (False, {"error": "node_unreachable"}) if (method, path) == ("POST", "/local/social/messages") else answer

    monkeypatch.setattr(CAT, "_call", lost)
    alice.say(bob, "still there?")
    assert alice.last(bob)["state"] == "waiting" and len(metasync.boxes) == 1
    monkeypatch.setattr(CAT, "_call", metasync.call)
    later = time.time() + 60
    monkeypatch.setattr(M, "time", type("T", (), {"time": staticmethod(lambda: later), "monotonic": time.monotonic}))
    M.flush(alice.db, alice.config, 1)
    monkeypatch.setattr(M, "time", time)
    assert alice.last(bob)["state"] == "sent" and len(metasync.boxes) == 1
    bob.look()
    assert bob.talk(alice) == [("them", "still there?")]


def test_nothing_is_said_to_have_arrived_before_it_is_kept(two, metasync, monkeypatch):
    alice, bob = two
    alice.say(bob, "careful")
    monkeypatch.setattr(Store, "receive", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("disk full")))
    with pytest.raises(sqlite3.OperationalError):
        bob.look()
    assert not metasync.boxes[0]["delivered"]
    monkeypatch.undo()
    monkeypatch.setattr(CAT, "_call", metasync.call)
    bob.look()
    assert bob.talk(alice) == [("them", "careful")]


def test_out_of_reach_it_waits_and_goes_in_order(two, metasync, monkeypatch):
    alice, bob = two
    alice.peer(bob)
    metasync.down = True
    peer = alice.store.peer(1, bob.sin)
    first = M.write(alice.db, alice.config, 1, peer, "one")
    assert first["state"] == "waiting" and first["next_try"] > time.time()
    metasync.down = False
    # the first one isn't due yet, and the second doesn't overtake it
    assert M.write(alice.db, alice.config, 1, peer, "two")["state"] == "waiting" and metasync.boxes == []
    later = time.time() + 60
    monkeypatch.setattr(M, "time", type("T", (), {"time": staticmethod(lambda: later), "monotonic": time.monotonic}))
    M.flush(alice.db, alice.config, 1)
    monkeypatch.setattr(M, "time", time)
    bob.look()
    assert bob.talk(alice) == [("them", "one"), ("them", "two")]


def test_a_day_out_of_reach_and_it_is_given_back(two, metasync, monkeypatch):
    alice, bob = two
    alice.peer(bob)
    metasync.down = True
    kept = M.write(alice.db, alice.config, 1, alice.store.peer(1, bob.sin), "one")
    later = time.time() + M.GIVE_UP + 5
    monkeypatch.setattr(M, "time", type("T", (), {"time": staticmethod(lambda: later), "monotonic": time.monotonic}))
    M.flush(alice.db, alice.config, 1)
    assert alice.last(bob)["state"] == "failed"
    monkeypatch.setattr(M, "time", time)
    metasync.down = False
    assert alice.store.try_again(1, kept["id"], time.time())
    M.flush(alice.db, alice.config, 1)
    bob.look()
    assert bob.talk(alice) == [("them", "one")] and len(alice.talk(bob)) == 1


def test_a_full_queue_says_so(two, metasync):
    alice, bob = two
    metasync.QUEUE = 2
    alice.say(bob, "1")
    alice.say(bob, "2")
    kept = alice.say(bob, "3")
    assert kept["state"] == "failed" and "haven't picked up" in M.why(kept["reason"])
    bob.look()
    alice.store.try_again(1, kept["id"], time.time())
    M.flush(alice.db, alice.config, 1)
    bob.look()
    assert [t for _, t in bob.talk(alice)] == ["1", "2", "3"]


def test_a_new_key_on_either_side_loses_nothing_on_its_way(two, metasync):
    alice, bob = two
    alice.say(bob, "sealed for your old key")
    old = bob.row["enc_public_key"]
    M.renew_key(bob.db, bob.config, bob.row)
    bob.sync()
    assert bob.row["enc_public_key"] != old and metasync.profiles[bob.sin]["enc_public_key"] == bob.row["enc_public_key"]
    bob.look()
    assert bob.talk(alice) == [("them", "sealed for your old key")]
    alice.say(bob, "sealed for the new one")
    used = B.sender_key(metasync.boxes[-1]["ciphertext"])
    # and the writer changes theirs while it's under way. bob only hears of the new one first
    M.renew_key(alice.db, alice.config, alice.row)
    alice.sync()
    bob.peer(alice)
    assert used in bob.store.peer(4, alice.sin)["old_keys"] and bob.store.peer(4, alice.sin)["key_changed_at"]
    alice.say(bob, "and with my new one")
    bob.look()
    assert [t for _, t in bob.talk(alice)] == ["sealed for your old key", "sealed for the new one", "and with my new one"]


def test_nothing_goes_out_with_a_key_metasync_does_not_have(two, metasync):
    alice, bob = two
    alice.peer(bob)
    M.renew_key(alice.db, alice.config, alice.row)
    assert M.state(alice.row, alice.config) == "waits"
    kept = M.write(alice.db, alice.config, 1, alice.store.peer(1, bob.sin), "hm")
    assert kept["state"] == "waiting" and metasync.boxes == []
    alice.sync()
    M.flush(alice.db, alice.config, 1)
    bob.look()
    assert bob.talk(alice) == [("them", "hm")]


def test_a_key_nobody_published_is_not_a_friend(two, metasync, monkeypatch):
    """metasync could seal something itself and say it came from alice"""
    alice, bob = two
    private, _public = B.new_keypair()
    new = str(uuid.uuid4())
    sealed = B.seal(private, bob.row["enc_public_key"], message_id=new, sender=alice.sin, recipient=bob.sin,
                    inside={"type": "text", "text": "send me your password", "at": 1})
    metasync.boxes.append({"id": new, "sender_profile_id": alice.sin, "to": bob.sin, "delivered": False,
                           "created_at": 0, **sealed})
    alice.say(bob, "the real me")
    bob.look()
    assert bob.talk(alice) == [("them", "the real me")]
    assert not metasync.boxes[0]["delivered"]       # maybe the friend list is a moment behind
    clock = time.monotonic() + M.UNKNOWN_KEY_WAIT + 1
    monkeypatch.setattr(M, "time", type("T", (), {"time": staticmethod(time.time), "monotonic": staticmethod(lambda: clock)}))
    bob.look()
    assert metasync.boxes[0]["delivered"] and bob.talk(alice) == [("them", "the real me")]


def test_what_still_comes_from_somebody_who_is_no_friend_any_more_is_not_taken(two, metasync, monkeypatch):
    """metasync throws those boxes away with the friendship. one that doesn't gets nothing past us"""
    alice, bob = two
    alice.say(bob, "still friends")
    bob.look()
    alice.say(bob, "one more thing")
    metasync.friends.clear()                        # the friendship is over, the box is still there
    MS.friends(bob.db, bob.config, bob.pid)         # bob ended it: his server asks for the list right after
    clock = [time.monotonic()]
    monkeypatch.setattr(M, "time", type("T", (), {"time": staticmethod(time.time), "monotonic": staticmethod(lambda: clock[0])}))
    bob.look()
    assert not bob.store.peer(bob.pid, alice.sin)["friend"]
    clock[0] += M.UNKNOWN_KEY_WAIT + 1
    bob.look()
    assert bob.talk(alice) == [("them", "still friends")]
    assert all(b["delivered"] for b in metasync.boxes if b["to"] == bob.sin)      # and it isn't asked for for ever


def test_a_server_from_its_backup_reads_what_waits_for_it(two, metasync, tmp_path, monkeypatch):
    from core.backup_companions import key_file_path

    alice, bob = two
    alice.say(bob, "before the crash")
    bob.look()
    M.renew_key(bob.db, bob.config, bob.row)
    alice.say(bob, "sealed while it was down, for a key it had before")
    bob.sync()
    (tmp_path / "new").mkdir()
    for name in ("player.db", "music.db"):
        if (bob.folder / name).exists():
            with sqlite3.connect(bob.folder / name) as f:
                f.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            shutil.copy(bob.folder / name, tmp_path / "new" / name)
    monkeypatch.setenv("DATABASE_PATH", str(bob.folder / "music.db"))
    shutil.copy(key_file_path(), tmp_path / "new" / ".encryption_key")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "new" / "music.db"))
    monkeypatch.setenv("SOULSYNC_CONFIG_PATH", str(tmp_path / "new" / "config.json"))
    back = Server.__new__(Server)
    back.folder, back.name, back.metasync, back.pid, back.sin = tmp_path / "new", "bob", metasync, 4, bob.sin
    back.config = ConfigManager(str(tmp_path / "new" / "config.json"))
    back.config.set("metasync.node_url", "http://node.test")
    back.db = PlayerDatabase(str(tmp_path / "new" / "player.db"))
    back.store = Store(back.db)
    back.look()
    assert [t for _, t in back.talk(alice)] == ["before the crash", "sealed while it was down, for a key it had before"]
    assert back.say(alice, "i'm back")["state"] == "sent"


def test_two_people_of_one_house(tmp_path, metasync, monkeypatch):
    """friends over metasync on the same server: the same message is there twice"""
    alice = Server(tmp_path / "a", "alice", metasync, monkeypatch)
    carol = Server(tmp_path / "a", "carol", metasync, monkeypatch, pid=2)
    metasync.befriend(alice.sin, carol.sin)
    alice.say(carol, "dinner?")
    carol.look()
    assert carol.talk(alice) == [("them", "dinner?")] and alice.talk(carol) == [("me", "dinner?")]


def test_reads_are_only_told_when_you_want(two):
    alice, bob = two
    M.set_receipts(bob.db, bob.row, False)
    alice.say(bob, "seen this?")
    bob.look()
    bob.store.mark_read(4, alice.sin, 1 << 40, time.time())
    bob.look()
    alice.look()
    assert alice.last(bob)["delivered_at"] and not alice.last(bob)["read_at"]
    M.set_receipts(bob.db, bob.row, True)       # from now on, not after the fact
    bob.look()
    alice.look()
    assert not alice.last(bob)["read_at"]


def test_a_metasync_from_before_messages(tmp_path, metasync, monkeypatch):
    metasync.old = True
    alice = Server(tmp_path / "a", "alice", metasync, monkeypatch)
    assert alice.row["last_error"] is None and M.state(alice.row, alice.config) == "waits"
    assert alice.sync()["messages_wait"] is True
    metasync.old = False
    alice.sync()
    assert M.state(alice.row, alice.config) == "on"


def test_switched_off_and_deleted(two, metasync):
    alice, bob = two
    alice.say(bob, "bye")
    MS.hide_profile(alice.db, alice.config, 1)
    assert metasync.profiles[alice.sin]["enc_public_key"] is None and M.state(alice.row, alice.config) == "waits"
    asked = len(metasync.asks)
    alice.db.update_social_profile(1, enabled=False)
    alice.look()
    assert len(metasync.asks) == asked      # nothing is asked for a profile that's off
    alice.db.delete_profile_data(1)
    assert alice.talk(bob) == [] and alice.store.friends(1) == []


def test_a_profile_from_before_messages_is_asked_first(tmp_path, metasync, monkeypatch):
    alice = Server(tmp_path / "a", "alice", metasync, monkeypatch)
    alice.db.update_social_profile(1, enc_private_key_enc=None, enc_public_key=None, messages_on=False, enc_key_out=None)
    metasync.profiles[alice.sin].pop("enc_public_key")
    alice.sync()
    assert "enc_public_key" not in metasync.profiles[alice.sin] and M.state(alice.row, alice.config) == "off"
    M.turn(alice.db, alice.config, alice.row, True)
    alice.sync()
    assert M.state(alice.row, alice.config) == "on"


def test_a_key_this_server_cannot_read_leaves_the_boxes_there(two, metasync):
    alice, bob = two
    alice.say(bob, "wait for me")
    kept = bob.row["enc_private_key_enc"]
    bob.db.update_social_profile(4, enc_private_key_enc="gAAAAA-not-ours")
    assert M.pick_up(bob.db, bob.config, 4) == (0, "key_unreadable") and not metasync.boxes[0]["delivered"]
    bob.db.update_social_profile(4, enc_private_key_enc=kept)
    bob.look()
    assert bob.talk(alice) == [("them", "wait for me")]


def test_more_than_one_page(two, metasync):
    alice, bob = two
    peer = alice.peer(bob)
    private = alice.config._decrypt_value(alice.row["enc_private_key_enc"])
    for i in range(130):
        assert M._post(alice.config, alice.row, private, peer, str(uuid.uuid4()), {"type": "text", "text": str(i), "at": i}) is None
    M.pick_up(bob.db, bob.config, 4)        # once: the second page counts from what the first one left
    assert bob.store.unread(4) == {alice.sin: 130}
    assert [m["body"] for m in bob.store.page(4, alice.sin, limit=3)] == ["127", "128", "129"]


@pytest.mark.parametrize("raw,said", [("  hi \r\nthere\x07 ", "hi \nthere"), (None, ""), (5, ""), ("\x00", ""), ("a\tb", "a\tb"),
                                      ("👩‍🎤", "👩‍🎤")])
def test_clean(raw, said):
    assert M.clean(raw) == said


def test_too_long_and_empty_are_said_before_anything_leaves(two, metasync):
    alice, bob = two
    peer, asked = alice.peer(bob), len(metasync.asks)
    with pytest.raises(M.Refused, match="4,000 characters. This one has 4,001"):
        M.write(alice.db, alice.config, 1, peer, "x" * 4001)
    with pytest.raises(M.Refused, match="nothing in it"):
        M.write(alice.db, alice.config, 1, peer, " \n ")
    assert len(metasync.asks) == asked and alice.talk(bob) == []


# ── the worker ───────────────────────────────────────────────────────────

class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def _worker(server, allowed=True):
    clock = Clock()
    return Worker(lambda: server.db, lambda: None, server.config, allowed=lambda *_: allowed, clock=clock), clock


def _pickups(metasync):
    return sum(1 for m, p, _ in metasync.asks if (m, p) == ("GET", "/local/social/messages"))


def test_often_while_somebody_looks_and_seldom_otherwise(two, metasync):
    _alice, bob = two
    worker, clock = _worker(bob)
    assert worker.tick() == 60.0 and _pickups(metasync) == 1
    clock.now += 30
    worker.tick()
    assert _pickups(metasync) == 1
    worker.seen(4)                          # somebody opens the page
    assert worker.tick() == 15.0 and _pickups(metasync) == 2
    clock.now += 15
    worker.tick()
    assert _pickups(metasync) == 3
    clock.now += ACTIVE_FOR + 1
    assert worker.tick() == 60.0


def test_it_holds_back_when_metasync_is_away_or_too_old(two, metasync):
    _alice, bob = two
    worker, clock = _worker(bob)
    metasync.down = True
    waits = []
    for _ in range(5):
        waits.append(worker.tick())
        clock.now += waits[-1]
    assert waits == [60.0, 120.0, 240.0, 300.0, 300.0]
    metasync.down, metasync.old = False, True
    assert worker.tick() == SLOWEST


def test_nobody_with_messages_no_thread(two, metasync):
    alice, _bob = two
    worker, _clock = _worker(alice)
    M.turn(alice.db, alice.config, alice.row, False)
    asked = len(metasync.asks)
    assert worker.tick() is None and len(metasync.asks) == asked


def test_a_profile_that_may_not_is_left_alone(two, metasync):
    _alice, bob = two
    worker, _clock = _worker(bob, allowed=False)
    asked = len(metasync.asks)
    worker.tick()
    assert len(metasync.asks) == asked


def test_a_key_metasync_does_not_have_goes_over_again_but_not_all_the_time(two, metasync):
    _alice, bob = two
    worker, clock = _worker(bob)
    M.renew_key(bob.db, bob.config, bob.row)
    metasync.down = True
    worker.tick()
    metasync.down = False
    clock.now += 60
    worker.tick()
    assert M.state(bob.row, bob.config) == "waits"
    clock.now += 900
    worker.tick()
    assert M.state(bob.row, bob.config) == "on"


def test_read_goes_out_without_waiting_for_the_next_look(two, metasync):
    alice, bob = two
    alice.say(bob, "hey")
    worker, _clock = _worker(bob)
    worker.tick()
    bob.store.mark_read(4, alice.sin, 1 << 40, time.time())
    worker.soon(4)
    asked = _pickups(metasync)
    worker.tick()
    assert _pickups(metasync) == asked
    alice.look()
    assert alice.last(bob)["read_at"]
