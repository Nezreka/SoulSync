"""messages between friends on two servers.

a message is sealed here for the friend's server (boxes.py), metasync holds
the box until it's picked up, and both sides keep the text in their own
database (message_store.py). nobody in between can read it, and nothing about
its text goes into a log.

"delivered" and "read" come from the friend's server in a sealed box of their
own. metasync is never asked and never told: it doesn't know which box was a
message and which was a receipt.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from core.player import playlist_catalog as CAT
from core.social import boxes as B
from core.social import metasync_social as MS
from core.social.message_store import FAILED, SENT, WAITING, Store
from utils.logging_config import get_logger

logger = get_logger("social.messages")

TEXT_MAX = B.TEXT_MAX
# a message nobody could hand over in this time is given back to its writer
GIVE_UP = 24 * 3600
# how long a box may wait for the key it was sealed with to turn up in the friend
# list (the node keeps that list for a moment), before it's thrown away
UNKNOWN_KEY_WAIT = 120
RETIRED_KEYS = 20
_PAGE = 100
_TEXT, _RECEIPT, _OTHER = "text", "receipt", "other"

# what's worth another try, as opposed to an answer
_LATER = {"node_unreachable", "rate_limited", "replay_detected", "no_pool_configured", "not_found",
          "social_write_failed", "social_read_failed"}

REASONS = {
    "not_friends": "You are no longer friends.",
    "off": "They have not turned on messaging yet.",
    "queue_full": "They haven't picked up your last messages yet. Try again when they've been online.",
    "node_unreachable": "MetaSync couldn't be reached for a day.",
    "shared_key_cannot_publish": "This server's MetaSync key can only read. An admin needs one of its own.",
    "no_social": "Messages take a newer MetaSync than this one.",
    "timestamp_out_of_window": "This server's clock is wrong, so MetaSync won't take it.",
}
_NOT_SENT = "MetaSync didn't take it. Try again."


class Refused(ValueError):
    """what the person did wrong, in words"""


_locks: Dict[Tuple[str, int], threading.RLock] = {}
_locks_guard = threading.Lock()
_unknown_since: Dict[Tuple[str, int, str], float] = {}


def _lock(player_db: Any, profile_id: int) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault((str(player_db.database_path), int(profile_id)), threading.RLock())


# ── the key ──────────────────────────────────────────────────────────────

def _history(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    try:
        said = json.loads(row.get("enc_key_history") or "[]")
    except ValueError:
        return []
    return [k for k in said if isinstance(k, dict) and k.get("private_enc")] if isinstance(said, list) else []


def _readable(config: Any, enc: Any) -> Optional[str]:
    """a private key, decrypted for this one use. None when this server can't"""
    if not enc:
        return None
    try:
        said = str(config._decrypt_value(enc))
        B._private_bytes(said)
        return said
    except Exception:  # noqa: BLE001 - an unreadable key is no key
        return None


def _new_key(player_db: Any, config: Any, row: Dict[str, Any]) -> Dict[str, Any]:
    """a new key, and the one before it kept: a box sealed to it may still be on its way"""
    history = _history(row)
    if row.get("enc_private_key_enc"):
        history.insert(0, {"public": row.get("enc_public_key"), "private_enc": row["enc_private_key_enc"],
                           "retired_at": time.time()})
    private, public = B.new_keypair()
    return player_db.update_social_profile(
        int(row["profile_id"]), enc_private_key_enc=config._encrypt_value(private), enc_public_key=public,
        enc_key_history=json.dumps(history[:RETIRED_KEYS]))


def make_ready(player_db: Any, config: Any, row: Dict[str, Any]) -> Dict[str, Any]:
    """switched on, with a key this server can read"""
    if not B.available():
        return row
    if _readable(config, row.get("enc_private_key_enc")) is None:
        row = _new_key(player_db, config, row)
    return row if row.get("messages_on") else player_db.update_social_profile(int(row["profile_id"]), messages_on=True)


def turn(player_db: Any, config: Any, row: Dict[str, Any], on: bool) -> Dict[str, Any]:
    """the caller tells metasync afterwards (MS.sync_profile)"""
    if not on:
        return player_db.update_social_profile(int(row["profile_id"]), messages_on=False)
    if not B.available():
        raise Refused(LIBRARY_MISSING)
    return make_ready(player_db, config, row)


def renew_key(player_db: Any, config: Any, row: Dict[str, Any]) -> Dict[str, Any]:
    if not row.get("messages_on") or not B.available():
        raise Refused("Turn messages on first.")
    with _lock(player_db, int(row["profile_id"])):
        return _new_key(player_db, config, row)


def set_receipts(player_db: Any, row: Dict[str, Any], on: bool) -> Dict[str, Any]:
    """switched on, it starts with what's read from now on"""
    pid = int(row["profile_id"])
    if on and not row.get("read_receipts"):
        store = Store(player_db)
        for what in store.to_tell(pid, reads=True):
            store.told(pid, {**what, "delivered": []})
    return player_db.update_social_profile(pid, read_receipts=bool(on))


LIBRARY_MISSING = ("This server is missing the part that seals messages. An admin can install it: "
                   "pip install -r requirements.txt")


def state(row: Optional[Dict[str, Any]], config: Any) -> str:
    """how messages stand for this profile. only "on" sends"""
    if not CAT.configured(config):
        return "no_metasync"
    if not row or not row.get("enabled"):
        return "no_profile"
    if not B.available():
        return "no_library"
    if not row.get("messages_on") or not row.get("enc_public_key"):
        return "off"
    # metasync hasn't taken the key: it didn't answer, or it's from before messages
    return "on" if row.get("enc_key_out") == row["enc_public_key"] else "waits"


# ── writing ──────────────────────────────────────────────────────────────

def clean(text: Any) -> str:
    """what a person can have meant to write: lines and tabs stay, other control characters go"""
    if not isinstance(text, str):
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and ord(c) != 127 and not 0xD800 <= ord(c) <= 0xDFFF))
    return text.strip()


def message_id(raw: Any) -> str:
    """the writer's own id, so a send that's repeated is still one message"""
    try:
        return str(uuid.UUID(str(raw)))
    except ValueError:
        return str(uuid.uuid4())


def write(player_db: Any, config: Any, profile_id: int, peer: Dict[str, Any], text: Any, raw_id: Any = None) -> Dict[str, Any]:
    """kept here first, then handed over. it comes back as sent, or still waiting,
    or not sent and why"""
    body = clean(text)
    if not body:
        raise Refused("There's nothing in it yet.")
    if len(body) > TEXT_MAX:
        raise Refused(f"A message has room for {TEXT_MAX:,} characters. This one has {len(body):,}.")
    if not peer.get("friend"):
        raise Refused(REASONS["not_friends"])
    if not peer.get("enc_public_key"):
        raise Refused(REASONS["off"])
    store, new = Store(player_db), message_id(raw_id)
    kept = store.write(profile_id, new, peer["peer_id"], body, time.time())
    if kept.get("peer_id") != peer["peer_id"] or kept.get("direction") != "out":
        raise Refused(_NOT_SENT)
    flush(player_db, config, profile_id, wait=4.0)
    return store.message(profile_id, new) or kept


def flush(player_db: Any, config: Any, profile_id: int, *, wait: float = 30.0) -> Optional[str]:
    """hand over what's waiting, in order. the reason when metasync didn't take one"""
    lock = _lock(player_db, profile_id)
    if not lock.acquire(timeout=wait):
        return None         # somebody is at it already
    try:
        store = Store(player_db)
        while True:
            now = time.time()
            batch = store.waiting(profile_id, now)
            if not batch:
                return None
            row = player_db.get_social_profile(profile_id)
            private = _readable(config, (row or {}).get("enc_private_key_enc"))
            if state(row, config) != "on" or private is None:
                return "off"
            for m in batch:
                trouble = _hand_over(store, config, row, private, m, now)
                if trouble:
                    return trouble
    finally:
        lock.release()


def _hand_over(store: Store, config: Any, row: Dict[str, Any], private: str, m: Dict[str, Any],
               now: float) -> Optional[str]:
    pid, peer = int(row["profile_id"]), store.peer(int(row["profile_id"]), m["peer_id"])
    if not peer or not peer["friend"]:
        store.fail_waiting(pid, m["peer_id"], "not_friends")
        return None
    if not B.public_bytes(peer["enc_public_key"]):
        store.fail_waiting(pid, m["peer_id"], "off")
        return None
    code = _post(config, row, private, peer, m["id"], {"type": _TEXT, "text": m["body"], "at": int(m["sent_at"])})
    if code is None:
        store.set_out(pid, m["id"], state=SENT)
        return None
    if code == "not_friends":
        store.no_friend(pid, peer["peer_id"])
        store.fail_waiting(pid, peer["peer_id"], code)
        return None
    if code in _LATER or code.startswith("http_5"):
        if now - m["received_at"] > GIVE_UP:
            store.set_out(pid, m["id"], state=FAILED, reason="node_unreachable")
        else:
            store.set_out(pid, m["id"], state=WAITING, reason=code, next_try=now + min(15 * 2 ** min(m["tries"], 6), 900))
        return code
    store.set_out(pid, m["id"], state=FAILED, reason=code[:60])
    return None


def _post(config: Any, row: Dict[str, Any], private: str, peer: Dict[str, Any], new: str,
          inside: Dict[str, Any]) -> Optional[str]:
    """one box handed to the node. None: it's there, else why not"""
    sealed = B.seal(private, peer["enc_public_key"], message_id=new, sender=str(row["sin_profile_id"]),
                    recipient=peer["peer_id"], inside=inside)
    ok, answer = MS._call(config, "POST", "/local/social/messages", timeout=CAT.WRITE_TIMEOUT, json={
        "profile_key": row["profile_key"], "recipient_profile_id": peer["peer_id"], "id": new, **sealed,
        "timestamp": int(time.time()), "nonce_token": secrets.token_hex(16)})
    code = None if ok else str(answer.get("error") or "node_unreachable")
    # our own id is there already: the answer to an earlier try got lost. every
    # try is sealed anew, so to metasync it looks like another message
    return None if code == "message_id_conflict" else code


def why(reason: Optional[str]) -> str:
    return REASONS.get(reason or "", _NOT_SENT)


# ── picking up ───────────────────────────────────────────────────────────

def pick_up(player_db: Any, config: Any, profile_id: int) -> Tuple[int, Optional[str]]:
    """fetch, open, keep, and only then say so. (new messages, the trouble there was)

    a box that doesn't open is thrown away without a word: it must neither be
    shown nor stand in the way of the ones after it"""
    with _lock(player_db, profile_id):
        row = player_db.get_social_profile(profile_id)
        if state(row, config) != "on":
            return 0, None
        keys = [k for k in (_readable(config, e) for e in (row["enc_private_key_enc"],
                                                          *(h["private_enc"] for h in _history(row)))) if k]
        if _readable(config, row["enc_private_key_enc"]) is None:
            return 0, "key_unreadable"      # they wait there until this server has its key back
        taking = _Taking(player_db, config, row, keys)
        new, cursor, seen = 0, None, set()
        for _ in range(20):
            ok, answer = MS._call(config, "GET", "/local/social/messages", params={
                "profile_key": row["profile_key"], "limit": _PAGE, **({"cursor": cursor} if cursor else {})})
            if not ok:
                return new, str(answer.get("error") or "node_unreachable")
            boxes = [b for b in answer.get("messages") or [] if isinstance(b, dict)]
            done = []
            for box in boxes:
                came, finished = taking.take(box)
                new += came
                if finished:
                    done.append(box["id"])
            if done:
                ok, answer_2 = MS._call(config, "POST", "/local/social/messages/ack", timeout=CAT.WRITE_TIMEOUT,
                                        json={"profile_key": row["profile_key"], "ids": done})
                if not ok:
                    return new, str(answer_2.get("error") or "node_unreachable")
            cursor = answer.get("next_cursor")
            if not cursor or cursor in seen:
                return new, None
            if done:
                # the page counts what's still waiting, and that just got shorter:
                # going on from there would step over as many
                cursor = None
                continue
            seen.add(cursor)
        return new, None


class _Taking:
    def __init__(self, player_db: Any, config: Any, row: Dict[str, Any], keys: List[str]):
        self.db, self.config, self.row, self.keys = player_db, config, row, keys
        self.pid, self.me = int(row["profile_id"]), str(row["sin_profile_id"])
        self.store = Store(player_db)
        self._asked: Optional[bool] = None

    def take(self, box: Dict[str, Any]) -> Tuple[int, bool]:
        """(is it a new message, are we done with the box)"""
        box_id, sender = box.get("id"), str(box.get("sender_profile_id") or "")
        if not isinstance(box_id, str) or not box_id:
            return 0, False
        try:
            key = B.sender_key(box.get("ciphertext"))
            who = self._whose(sender, key)
            if who is None:
                return 0, self._waited_enough(box_id)
            return self._keep(box_id, sender, self._open(box, box_id, sender)), True
        except B.Unreadable as e:
            logger.info("a message for profile %s didn't open and was left out: %s", self.pid, e)
            return 0, True
        except (ValueError, TypeError, OverflowError) as e:     # a friend's server can put anything in there
            logger.info("a message for profile %s made no sense and was left out: %s", self.pid, type(e).__name__)
            return 0, True
        finally:
            for spot in [s for s, at in _unknown_since.items() if time.monotonic() - at > 3600]:
                _unknown_since.pop(spot, None)

    def _whose(self, sender: str, key: str) -> Optional[Dict[str, Any]]:
        """the friend, if this really is a key of theirs. the friend list is asked
        once more before it's a no: they may have changed it a minute ago. what
        still comes from somebody who isn't a friend any more isn't taken"""
        def look() -> Optional[Dict[str, Any]]:
            peer = self.store.peer(self.pid, sender)
            return peer if peer and peer["friend"] and key in (peer["enc_public_key"], *peer["old_keys"]) else None

        found = look()
        if found is None and self._asked is None:
            self._asked = MS.friends(self.db, self.config, self.pid).get("ok") is not False
            found = look()
        return found

    def _waited_enough(self, box_id: str) -> bool:
        if not self._asked:
            return False            # nobody could be asked, so nothing is decided
        since = _unknown_since.setdefault((str(self.db.database_path), self.pid, box_id), time.monotonic())
        return time.monotonic() - since >= UNKNOWN_KEY_WAIT

    def _open(self, box: Dict[str, Any], box_id: str, sender: str) -> Dict[str, Any]:
        last: Optional[B.Unreadable] = None
        for private in self.keys:
            try:
                return B.open_box(private, box.get("ciphertext"), box.get("nonce"), message_id=box_id,
                                  sender=sender, recipient=self.me)
            except B.Unreadable as e:
                last = e
        raise last or B.Unreadable("no key")

    def _keep(self, box_id: str, sender: str, inside: Dict[str, Any]) -> int:
        now, kind = time.time(), inside.get("type")
        if kind == _RECEIPT:
            delivered = inside.get("delivered")
            read = inside.get("read")
            self.store.heard_back(self.pid, sender, [i for i in delivered if isinstance(i, str)][:_PAGE]
                                  if isinstance(delivered, list) else [], read if isinstance(read, str) else None, now)
            return 0
        body = clean(inside.get("text"))[:TEXT_MAX] if kind == _TEXT else ""
        if kind == _TEXT and not body:
            return 0
        at = inside.get("at")
        sent = float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else now
        sent = sent if now - 32 * 86400 < sent <= now else now
        return int(self.store.receive(self.pid, box_id, sender, _TEXT if kind == _TEXT else _OTHER, body, sent, now))


# ── what the other side should know ──────────────────────────────────────

def tell(player_db: Any, config: Any, profile_id: int) -> Optional[str]:
    """"it's here" and "it's been read", one box per friend for all of it"""
    with _lock(player_db, profile_id):
        row = player_db.get_social_profile(profile_id)
        if state(row, config) != "on":
            return None
        store = Store(player_db)
        private = None
        for what in store.to_tell(profile_id, reads=bool(row.get("read_receipts"))):
            peer = store.peer(profile_id, what["peer_id"])
            if not peer or not B.public_bytes(peer["enc_public_key"]):
                continue
            private = private or _readable(config, row["enc_private_key_enc"])
            if private is None:
                return "key_unreadable"
            code = _post(config, row, private, peer, str(uuid.uuid4()), {
                "type": _RECEIPT, "at": int(time.time()), **({"delivered": what["delivered"]} if what["delivered"] else {}),
                **({"read": what["read"]} if what["read"] else {})})
            if code == "not_friends":
                store.no_friend(profile_id, peer["peer_id"])
            elif code is not None:
                return code
            store.told(profile_id, what)
        return None



__all__ = ["GIVE_UP", "LIBRARY_MISSING", "REASONS", "Refused", "TEXT_MAX", "clean", "flush", "make_ready",
           "pick_up", "renew_key", "set_receipts", "state", "tell", "turn", "why", "write"]
