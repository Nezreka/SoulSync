"""talking to the local MetaSync node about Social (design §7.2).

SoulSync never calls SIN directly: every social ask goes to the local
node with its local key, exactly the way the playlist catalog does —
this module reuses core/player/playlist_catalog.py's node client and
config (metasync.node_url / metasync.local_api_key) rather than
inventing a second one.

identity: each profile's SIN identity is its own Ed25519 owner keypair,
made here at first enable. the private seed is stored only encrypted
(ConfigManager's Fernet helper, the .encryption_key beside the
database) in social_profiles_local.owner_private_key_enc. the
profile_key is 32 random bytes, hex — it names the profile to the node;
when a portal key rotation strands the profile (409/404 on publish with
a sin_profile_id on file), the reclaim is signed with the owner key and
a fresh profile_key takes over, so the @handle and friend graph survive.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from core.player import playlist_catalog as CAT
from utils.logging_config import get_logger

logger = get_logger("social.metasync")

# node error codes a person would not understand, said in words instead
ERROR_WORDS = {
    **CAT.ERROR_WORDS,
    "no_social": "Social takes a newer MetaSync than this one",
    "handle_taken": "that @handle is taken",
    "handle_held": "that @handle was used recently and is being held for its owner",
    "reserved_handle": "that @handle is reserved",
    "profile_not_found": "that profile wasn't found",
    "not_found": "that profile wasn't found",
    "blocked": "this request can't be sent",
}

# publish refusals that mean "your portal key no longer owns this
# profile" — the reclaim path's ONLY triggers. under a rotated key SIN
# can't see the profile under the new publisher, so the publish lands
# in its create branch and refuses with owner_proof_required (no proof
# rides a re-publish) or owner_key_in_use / owner_key_mismatch (proof
# attached, key already claimed); a plain 404 says the same. a generic
# 409 must NOT trigger it: handle_taken is a 409 too, and reclaiming
# cannot fix a taken handle — it would burn the one-shot reclaim and
# still fail
_RECLAIM_CODES = {"not_found", "profile_not_found", "owner_key_mismatch",
                  "owner_key_in_use", "owner_proof_required"}


def _words(answer: Dict[str, Any]) -> str:
    code = str(answer.get("error") or "node_unreachable")
    if code.startswith("http_"):
        return f"the node refused it ({code[5:]})"
    return ERROR_WORDS.get(code, code[:200])


def _fail(answer: Dict[str, Any]) -> Dict[str, Any]:
    return {"ok": False, "error": _words(answer), "code": str(answer.get("error") or "node_unreachable")}


def _call(config: Any, method: str, path: str, **kw: Any) -> Tuple[bool, Dict[str, Any]]:
    """one ask of the node, through the catalog's client (same node,
    same key, same answer shapes)"""
    return CAT._call(config, method, path, **kw)


# ── identity ─────────────────────────────────────────────────────────────

def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def generate_profile_key() -> str:
    """32 random bytes, hex — the profile's name to the node"""
    return secrets.token_hex(32)


def generate_owner_keypair(config: Any) -> Tuple[str, str]:
    """(owner_private_key_enc, owner_public_key): a fresh Ed25519
    keypair. the seed leaves this function only as a Fernet token made
    by the server's own ConfigManager helper; the public key is
    base64url raw 32 bytes, the form SIN stores"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import (Encoding, NoEncryption,
                                                              PrivateFormat, PublicFormat)

    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return config._encrypt_value(_b64url(seed)), _b64url(public)


def _owner_key(config: Any, row: Dict[str, Any]):
    """the profile's Ed25519 private key, decrypted for one signing.
    None when the row has none (or it no longer decrypts)"""
    enc = row.get("owner_private_key_enc")
    if not enc:
        return None
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        seed_b64 = config._decrypt_value(enc)
        seed = base64.urlsafe_b64decode(str(seed_b64) + "=" * (-len(str(seed_b64)) % 4))
        if len(seed) != 32:
            return None
        return Ed25519PrivateKey.from_private_bytes(seed)
    except Exception:  # noqa: BLE001 - an unreadable key is no key
        logger.warning("social owner key for profile %s could not be read", row.get("profile_id"))
        return None


def _sign(config: Any, row: Dict[str, Any], message: str) -> Optional[str]:
    key = _owner_key(config, row)
    if key is None:
        return None
    return _b64url(key.sign(message.encode("utf-8")))


def ensure_local_profile(player_db, config: Any, profile_id: int) -> Dict[str, Any]:
    """the local row, with its identity made if this is the first touch:
    a profile_key, and an Ed25519 owner keypair whose private half is
    stored only encrypted"""
    row = player_db.get_social_profile(profile_id)
    if row is None:
        enc, pub = generate_owner_keypair(config)
        row = player_db.create_social_profile(profile_id, profile_key=generate_profile_key(),
                                              owner_private_key_enc=enc, owner_public_key=pub)
    else:
        fixes: Dict[str, Any] = {}
        if not row.get("profile_key"):
            fixes["profile_key"] = generate_profile_key()
        if not row.get("owner_public_key"):
            enc, pub = generate_owner_keypair(config)
            fixes["owner_private_key_enc"] = enc
            fixes["owner_public_key"] = pub
        if fixes:
            row = player_db.update_social_profile(profile_id, **fixes)
    return row


def local_view(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """the row as the API hands it out: everything but the encrypted
    private key AND the profile_key (the bearer token that names this
    profile to the node — handing it to the browser would let any
    script act as the profile; the friend_code stays, it's the public
    share-by-design identifier), plus the sync state said plainly"""
    if row is None:
        return None
    out = {k: v for k, v in row.items()
           if k not in ("owner_private_key_enc", "profile_key")}
    out["synced"] = bool(row.get("sin_profile_id") and row.get("last_synced_at")
                         and not row.get("last_error"))
    return out


# ── the profile payload ──────────────────────────────────────────────────

def _published_entry_keys(music_db, profile_id: int) -> List[str]:
    """the profile's catalog entry keys for playlists it has published,
    [] when it has none (or the catalog table isn't there)"""
    try:
        rows = CAT._rows(music_db, "WHERE profile_id = ? AND published = 1", (int(profile_id),))
        return [str(r["entry_key"]) for r in rows if r.get("entry_key")][:25]
    except Exception:  # noqa: BLE001 - playlists are an extra, never a blocker
        logger.debug("published entry keys unavailable for %s", profile_id, exc_info=True)
        return []


def build_payload(player_db, music_db, config: Any, row: Dict[str, Any],
                  snapshot: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from core.social import snapshots

    if snapshot is None:
        snapshot = snapshots.build_snapshot(music_db, int(row["profile_id"]))
    payload: Dict[str, Any] = {
        "profile_key": row["profile_key"],
        "handle": row.get("handle") or "",
        "display_name": row.get("display_name") or "",
        "bio": row.get("bio") or "",
        "avatar_data_url": row.get("avatar_data_url") or "",
        "avatar_color": row.get("avatar_color") or "",
        "visibility": row.get("visibility") or "code_only",
        "show_now_playing": bool(row.get("show_now_playing")),
        "show_top_plays": bool(row.get("show_top_plays")),
        "show_playlists": bool(row.get("show_playlists")),
        "owner_public_key": row.get("owner_public_key") or "",
        "stats_snapshot": snapshot,
        "playlist_entry_keys": _published_entry_keys(music_db, int(row["profile_id"])),
    }
    return payload


def _persist_sync(player_db, profile_id: int, answer: Dict[str, Any]) -> Dict[str, Any]:
    fixes: Dict[str, Any] = {"last_synced_at": time.time(), "last_error": None}
    sin_id = answer.get("id") or answer.get("profile_id")
    if sin_id:
        fixes["sin_profile_id"] = str(sin_id)
    if answer.get("friend_code"):
        fixes["friend_code"] = str(answer["friend_code"])
    return player_db.update_social_profile(profile_id, **fixes)


def sync_profile(player_db, music_db, config: Any, profile_id: int,
                 snapshot: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """push the profile (with a fresh snapshot) to the node. on first
    publish the owner_proof is attached; on a 409/404 with a SIN id on
    file the reclaim runs and the sync retries once, transparently"""
    row = ensure_local_profile(player_db, config, profile_id)
    if not CAT.configured(config):
        return _fail({"error": CAT.NOT_CONFIGURED})
    payload = build_payload(player_db, music_db, config, row, snapshot)
    first_publish = not row.get("sin_profile_id") and not row.get("last_synced_at")
    if first_publish:
        timestamp = int(time.time())
        signature = _sign(config, row, f"create:{row['profile_key']}:{row.get('handle') or ''}:{timestamp}")
        if signature:
            payload["owner_proof"] = {"timestamp": timestamp, "signature": signature}
    ok, answer = _call(config, "POST", "/local/social/profile", json=payload, timeout=CAT.WRITE_TIMEOUT)
    if ok:
        saved = _persist_sync(player_db, profile_id, answer)
        return {"ok": True, "profile": local_view(saved)}
    if row.get("sin_profile_id") and _is_reclaim_trigger(answer):
        reclaimed = _reclaim(player_db, config, row)
        if reclaimed.get("ok"):
            row = player_db.get_social_profile(profile_id) or row
            payload = build_payload(player_db, music_db, config, row, snapshot)
            ok, answer = _call(config, "POST", "/local/social/profile", json=payload,
                               timeout=CAT.WRITE_TIMEOUT)
            if ok:
                saved = _persist_sync(player_db, profile_id, answer)
                return {"ok": True, "profile": local_view(saved), "reclaimed": True}
    player_db.update_social_profile(profile_id, last_error=_words(answer))
    return _fail(answer)


def _is_reclaim_trigger(answer: Dict[str, Any]) -> bool:
    code = str(answer.get("error") or "")
    if code in _RECLAIM_CODES or code == "http_404":
        return True
    return answer.get("status") == 404


def _reclaim(player_db, config: Any, row: Dict[str, Any]) -> Dict[str, Any]:
    """sign reclaim:<profile_id>:<new_profile_key>:<timestamp>:<nonce>
    with the owner key and hand the profile to the caller's current
    portal key. the new profile_key is kept only when SIN accepts"""
    profile_id = int(row["profile_id"])
    new_key = generate_profile_key()
    nonce = secrets.token_hex(8)
    timestamp = int(time.time())
    signature = _sign(config, row,
                      f"reclaim:{row['sin_profile_id']}:{new_key}:{timestamp}:{nonce}")
    if signature is None:
        return {"ok": False, "error": "the profile's owner key can't be read, so it can't be reclaimed"}
    ok, answer = _call(config, "POST", "/local/social/profile/reclaim",
                       json={"profile_id": row["sin_profile_id"], "new_profile_key": new_key,
                             "timestamp": timestamp, "nonce": nonce, "signature": signature,
                             "owner_public_key": row.get("owner_public_key") or ""},
                       timeout=CAT.WRITE_TIMEOUT)
    if not ok:
        return _fail(answer)
    fixes: Dict[str, Any] = {"profile_key": new_key, "last_error": None}
    sin_id = answer.get("id") or answer.get("profile_id")
    if sin_id:
        fixes["sin_profile_id"] = str(sin_id)
    if answer.get("friend_code"):
        fixes["friend_code"] = str(answer["friend_code"])
    player_db.update_social_profile(profile_id, **fixes)
    return {"ok": True}


# ── thin wrappers over the node's /local/social/* routes ─────────────────

def rotate_code(player_db, config: Any, profile_id: int) -> Dict[str, Any]:
    row = ensure_local_profile(player_db, config, profile_id)
    ok, answer = _call(config, "POST", "/local/social/profile/rotate-code",
                       json={"profile_key": row["profile_key"]}, timeout=CAT.WRITE_TIMEOUT)
    if not ok:
        return _fail(answer)
    code = str(answer.get("friend_code") or "")
    if code:
        player_db.update_social_profile(profile_id, friend_code=code)
    return {"ok": True, "friend_code": code}


def delete_profile(player_db, config: Any, profile_id: int) -> Dict[str, Any]:
    """remote-first: the local row carries the ONLY copy of the owner
    key, so deleting it while the SIN profile still exists would
    orphan that identity forever (unreclaimable, handle held). the
    local row goes only when the node deleted the profile, the node
    says it's already gone (404), or the profile never left this
    server (no SIN id on file). any other node failure keeps the row
    and reports ok: False, so the person can retry"""
    row = player_db.get_social_profile(profile_id)
    if row is None:
        return {"ok": True}
    if not row.get("sin_profile_id"):
        player_db.delete_social_profile(profile_id)
        return {"ok": True}
    if not CAT.configured(config):
        return {"ok": False,
                "error": "this profile is published to MetaSync, but no node is "
                         "configured to unpublish it — the local copy is kept "
                         "so the published one isn't orphaned"}
    ok, answer = _call(config, "DELETE", "/local/social/profile",
                       json={"profile_key": row["profile_key"]}, timeout=CAT.WRITE_TIMEOUT)
    if ok:
        player_db.delete_social_profile(profile_id)
        return {"ok": True}
    code = str(answer.get("error") or "")
    if code in ("not_found", "profile_not_found", "http_404") or answer.get("status") == 404:
        player_db.delete_social_profile(profile_id)
        return {"ok": True}
    return _fail(answer)


def search(config: Any, q: str, limit: int = 20, offset: int = 0) -> Dict[str, Any]:
    ok, answer = _call(config, "GET", "/local/social/search",
                       params={"q": q or "", "limit": int(limit), "offset": int(offset)})
    return answer if ok else _fail(answer)


def get_by_handle(config: Any, handle: str, viewer_row: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    params = {}
    if viewer_row and viewer_row.get("profile_key"):
        params["as_profile_key"] = viewer_row["profile_key"]
    ok, answer = _call(config, "GET", f"/local/social/profile/{handle}", params=params)
    return answer if ok else _fail(answer)


def get_by_code(config: Any, code: str) -> Dict[str, Any]:
    ok, answer = _call(config, "GET", f"/local/social/profile/code/{code}")
    return answer if ok else _fail(answer)


def friends(player_db, config: Any, profile_id: int) -> Dict[str, Any]:
    """the node's friend lists for this profile; a successful fetch also
    refreshes the cached accepted_friend_count the presence gate reads"""
    row = ensure_local_profile(player_db, config, profile_id)
    ok, answer = _call(config, "GET", "/local/social/friends",
                       params={"profile_key": row["profile_key"]})
    if not ok:
        return _fail(answer)
    accepted = answer.get("friends")
    if isinstance(accepted, list):
        player_db.update_social_profile(profile_id, accepted_friend_count=len(accepted))
    return answer


def _after_friend_mutation(player_db, config: Any, profile_id: int) -> None:
    """a mutation may have changed the accepted count (an accept, a
    remove): refresh it from the node's own list, best-effort"""
    try:
        friends(player_db, config, profile_id)
    except Exception:  # noqa: BLE001
        logger.debug("friend count refresh failed for %s", profile_id, exc_info=True)


def friend_request(player_db, config: Any, profile_id: int, *,
                   target_handle: Optional[str] = None,
                   target_code: Optional[str] = None) -> Dict[str, Any]:
    row = ensure_local_profile(player_db, config, profile_id)
    body: Dict[str, Any] = {"profile_key": row["profile_key"]}
    if target_handle:
        body["target_handle"] = target_handle
    if target_code:
        body["target_code"] = target_code
    ok, answer = _call(config, "POST", "/local/social/friends/request", json=body,
                       timeout=CAT.WRITE_TIMEOUT)
    if not ok:
        return _fail(answer)
    _after_friend_mutation(player_db, config, profile_id)
    return answer


def friend_respond(player_db, config: Any, profile_id: int, friendship_id: str,
                   action: str) -> Dict[str, Any]:
    row = ensure_local_profile(player_db, config, profile_id)
    ok, answer = _call(config, "POST", "/local/social/friends/respond",
                       json={"profile_key": row["profile_key"], "friendship_id": friendship_id,
                             "action": action}, timeout=CAT.WRITE_TIMEOUT)
    if not ok:
        return _fail(answer)
    _after_friend_mutation(player_db, config, profile_id)
    return answer


def friend_remove(player_db, config: Any, profile_id: int, friendship_id: str) -> Dict[str, Any]:
    row = ensure_local_profile(player_db, config, profile_id)
    ok, answer = _call(config, "POST", "/local/social/friends/remove",
                       json={"profile_key": row["profile_key"], "friendship_id": friendship_id},
                       timeout=CAT.WRITE_TIMEOUT)
    if not ok:
        return _fail(answer)
    _after_friend_mutation(player_db, config, profile_id)
    return answer


def baselines(config: Any) -> Dict[str, Any]:
    ok, answer = _call(config, "GET", "/local/social/baselines")
    return answer if ok else _fail(answer)


# ── presence transport (core/social/presence.py owns the gating) ─────────

def push_presence(config: Any, row: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    body = {"profile_key": row["profile_key"], **payload}
    ok, answer = _call(config, "POST", "/local/social/presence", json=body, timeout=CAT.WRITE_TIMEOUT)
    return {"ok": True} if ok else _fail(answer)


def clear_presence(config: Any, row: Dict[str, Any]) -> Dict[str, Any]:
    ok, answer = _call(config, "DELETE", "/local/social/presence",
                       json={"profile_key": row["profile_key"]}, timeout=CAT.WRITE_TIMEOUT)
    return {"ok": True} if ok else _fail(answer)


def profile_key_digest(profile_key: str) -> str:
    """§7.1 names the column 'profile_key (SHA-256)': the key is a
    random token already, this digest is for logs that must not carry it"""
    return hashlib.sha256(str(profile_key).encode("utf-8")).hexdigest()[:12]


__all__ = ["baselines", "build_payload", "clear_presence", "delete_profile", "ensure_local_profile",
           "friend_remove", "friend_request", "friend_respond", "friends", "generate_owner_keypair",
           "generate_profile_key", "get_by_code", "get_by_handle", "local_view", "push_presence",
           "rotate_code", "search", "sync_profile"]
