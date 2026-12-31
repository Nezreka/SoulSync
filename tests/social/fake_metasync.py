"""metasync as the messages see it: the node's local routes and what's behind
them, in memory. two servers can share one."""

from __future__ import annotations

import base64
import time
from typing import Any, Dict, List, Optional, Tuple


class FakeMetaSync:
    QUEUE = 500

    def __init__(self) -> None:
        self.profiles: Dict[str, Dict[str, Any]] = {}       # sin id -> profile
        self.friends: set = set()                           # frozenset of two sin ids
        self.blocked: set = set()
        self.boxes: List[Dict[str, Any]] = []
        self.tokens: set = set()
        self.asks: List[Tuple[str, str, Dict[str, Any]]] = []
        self.down = False
        self.old = False                                    # from before messages
        self.shared_key = False

    def call(self, config: Any, method: str, path: str, *, json: Optional[dict] = None,
             params: Optional[dict] = None, timeout: Any = None) -> Tuple[bool, Dict[str, Any]]:
        said = json if json is not None else (params or {})
        self.asks.append((method, path, said))
        if self.down:
            return False, {"error": "node_unreachable"}
        does = {("POST", "/local/social/profile"): self._publish, ("GET", "/local/social/friends"): self._friends,
                ("POST", "/local/social/messages"): self._send, ("GET", "/local/social/messages"): self._waiting,
                ("POST", "/local/social/messages/ack"): self._ack}.get((method, path))
        if does is None or (self.old and "messages" in path):
            return False, {"error": "no_catalog"}
        ok, answer = does(said)
        return ok, ({"ok": True, "pools": [], "result": answer} if ok and method == "POST" else answer)

    # ── profiles ─────────────────────────────────────────────────────

    def _mine(self, said: dict) -> Optional[Dict[str, Any]]:
        return next((p for p in self.profiles.values() if p["profile_key"] == said.get("profile_key")), None)

    def _publish(self, said: dict) -> Tuple[bool, dict]:
        if self.old and "enc_public_key" in said:
            return False, {"error": "invalid_social_profile", "pools": [
                {"error": "failed: HTTP 400 {'details': ['unknown field: enc_public_key']}"}]}
        mine = self._mine(said)
        if mine is None:
            mine = {"id": f"sp_{said['handle']}", "enc_public_key": None}
            self.profiles[mine["id"]] = mine
        mine.update({k: v for k, v in said.items() if k != "owner_proof"})
        return True, {"id": mine["id"], "friend_code": "SS-AAAA-BBBB"}

    def befriend(self, one: str, other: str) -> None:
        self.friends.add(frozenset((one, other)))

    def unfriend(self, one: str, other: str) -> None:
        self.friends.discard(frozenset((one, other)))
        self.boxes = [b for b in self.boxes if {b["sender_profile_id"], b["to"]} != {one, other}]

    def _friends(self, said: dict) -> Tuple[bool, dict]:
        mine = self._mine(said)
        if mine is None:
            return False, {"error": "not_found"}
        ids = [next(iter(pair - {mine["id"]})) for pair in self.friends if mine["id"] in pair]
        return True, {"friends": [{k: self.profiles[i].get(k) for k in (
            "id", "handle", "display_name", "avatar_data_url", "avatar_color", "enc_public_key")} for i in ids],
            "incoming": [], "outgoing": [], "blocked": []}

    # ── boxes ────────────────────────────────────────────────────────

    def _send(self, said: dict) -> Tuple[bool, dict]:
        assert set(said) == {"profile_key", "recipient_profile_id", "id", "ciphertext", "nonce", "timestamp", "nonce_token"}
        mine = self._mine(said)
        if self.shared_key:
            return False, {"error": "shared_key_cannot_publish"}
        if mine is None:
            return False, {"error": "not_found"}
        if abs(time.time() - said["timestamp"]) > 300:
            return False, {"error": "timestamp_out_of_window"}
        if said["nonce_token"] in self.tokens:
            return False, {"error": "replay_detected"}
        if len(base64.b64decode(said["nonce"], validate=True)) != 24 \
                or len(base64.b64decode(said["ciphertext"], validate=True)) > 16384:
            return False, {"error": "invalid_social_message"}
        self.tokens.add(said["nonce_token"])
        to = said["recipient_profile_id"]
        if frozenset((mine["id"], to)) not in self.friends:
            return False, {"error": "not_friends"}
        there = next((b for b in self.boxes if b["id"] == said["id"]), None)
        if there and any(there[k] != v for k, v in (("sender_profile_id", mine["id"]), ("to", to),
                                                    ("ciphertext", said["ciphertext"]), ("nonce", said["nonce"]))):
            return False, {"error": "message_id_conflict"}
        if there is None:
            if sum(1 for b in self.boxes if b["sender_profile_id"] == mine["id"] and b["to"] == to
                   and not b["delivered"]) >= self.QUEUE:
                return False, {"error": "queue_full"}
            there = {"id": said["id"], "sender_profile_id": mine["id"], "to": to, "ciphertext": said["ciphertext"],
                     "nonce": said["nonce"], "created_at": time.time(), "delivered": False}
            self.boxes.append(there)
        return True, {"id": there["id"], "created_at": there["created_at"]}

    def _waiting(self, said: dict) -> Tuple[bool, dict]:
        mine = self._mine(said)
        if mine is None:
            return False, {"error": "not_found"}
        all_of = [b for b in self.boxes if b["to"] == mine["id"] and not b["delivered"]]
        at = int(said.get("cursor") or 0)
        page = all_of[at:at + min(int(said["limit"]), 100)]
        return True, {"messages": [{k: b[k] for k in ("id", "sender_profile_id", "ciphertext", "nonce", "created_at")}
                                   for b in page],
                      "next_cursor": str(at + len(page)) if at + len(page) < len(all_of) else None}

    def _ack(self, said: dict) -> Tuple[bool, dict]:
        mine = self._mine(said)
        assert len(said["ids"]) <= 100
        hits = [b for b in self.boxes if mine and b["to"] == mine["id"] and b["id"] in said["ids"]]
        for b in hits:
            b["delivered"] = True
        return True, {"acked": len(hits)}
