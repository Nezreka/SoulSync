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
import re
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from core.player import playlist_catalog as CAT
from utils.logging_config import get_logger

logger = get_logger("social.metasync")

# node error codes a person would not understand, said in words instead
ERROR_WORDS = {
    **CAT.ERROR_WORDS,
    "no_social": "Social takes a newer MetaSync than this one",
    "invalid_social_profile": "MetaSync didn't accept part of it",
    "handle_taken": "that @handle is taken",
    "handle_held": "that @handle was used recently and is being held for its owner",
    "reserved_handle": "that @handle is reserved",
    "profile_not_found": "that profile wasn't found",
    "not_found": "that profile wasn't found",
    "blocked": "this request can't be sent",
    "bad_code": "that doesn't look like a friend code",
    "cannot_friend_self": "that's you",
    "friend_cap_reached": "one of you has as many friends as fit",
    "pending_cap_reached": "you have as many open requests as fit. Take one back first",
    "not_pending": "that request isn't open any more",
    "rate_limited": "that was a bit much at once. Try again in a minute",
    "shared_key_cannot_publish": "this server's MetaSync key can only read. An admin needs one of its own",
    "no_pool_configured": "MetaSync isn't connected to anybody yet",
    "owner_key_unreadable": "this profile's key can't be read on this server",
    "not_friends": "You are no longer friends.",
    "profile_removed": "MetaSync took this profile down after a report, so nobody else can see it",
    "cannot_block_self": "that's you",
    "cannot_report_self": "that's you",
    "queue_full": "They haven't picked up your last messages yet. Try again when they've been online",
    "timestamp_out_of_window": "this server's clock is wrong, so MetaSync won't take it",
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
HANDLE_RE = re.compile(r"[a-z0-9][a-z0-9._-]{2,23}")
_CODE_RE = re.compile(r"[A-Za-z0-9-]{4,40}")


def clean_handle(raw: Any) -> str:
    """a handle as the node knows it, '' for anything else: it becomes part
    of an address, so nothing else may get that far"""
    handle = str(raw or "").strip().lstrip("@").lower()
    return handle if HANDLE_RE.fullmatch(handle) else ""


_RECLAIM_CODES = {"not_found", "profile_not_found", "owner_key_mismatch",
                  "owner_key_in_use", "owner_proof_required"}


def _what_exactly(answer: Dict[str, Any]) -> str:
    """the field metasync named, '' when it named none. it comes along as
    text, cut short, in the line about the pool that refused"""
    for pool in answer.get("pools") or []:
        said = re.search(r"'details': \[['\"](.+?)(?:['\"](?:, |\])|$)", str((pool or {}).get("error") or ""))
        if said:
            return said.group(1)
    return ""


def _words(answer: Dict[str, Any]) -> str:
    code = str(answer.get("error") or "node_unreachable")
    if code == "invalid_social_profile" and _what_exactly(answer):
        return f"{ERROR_WORDS[code]} ({_what_exactly(answer)})"
    if code.startswith("http_"):
        return f"the node refused it ({code[5:]})"
    return ERROR_WORDS.get(code, code[:200])


def _fail(answer: Dict[str, Any]) -> Dict[str, Any]:
    return {"ok": False, "error": _words(answer), "code": str(answer.get("error") or "node_unreachable")}


def _call(config: Any, method: str, path: str, **kw: Any) -> Tuple[bool, Dict[str, Any]]:
    """one ask of the node, through the catalog's client (same node,
    same key, same answer shapes)"""
    ok, answer = CAT._call(config, method, path, **kw)
    if not ok and answer.get("error") == CAT.NO_CATALOG:
        return False, {**answer, "error": "no_social"}      # a node from before this
    # what metasync said to a change comes wrapped, beside a line per pool
    inner = answer.get("result")
    if ok and isinstance(inner, dict):
        return True, inner
    return ok, answer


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
        # a new profile can be written to from the start. one from before messages
        # is asked first (messages.turn)
        from core.social import messages
        row = messages.make_ready(player_db, config, row)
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
    private keys AND the profile_key (the bearer token that names this
    profile to the node — handing it to the browser would let any
    script act as the profile; the friend_code stays, it's the public
    share-by-design identifier), plus the sync state said plainly"""
    if row is None:
        return None
    out = {k: v for k, v in row.items()
           if k not in ("owner_private_key_enc", "profile_key", "enc_private_key_enc", "enc_key_history", "enc_key_out")}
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
    from core.social import looks, snapshots

    # what isn't shared doesn't leave the house, whatever the node does with it
    if not row.get("show_top_plays"):
        snapshot = None
    elif snapshot is None:
        snapshot = snapshots.snapshot_for(music_db, int(row["profile_id"]), fresh=True)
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
        "stats_snapshot": snapshot or {},
        "playlist_entry_keys": (_published_entry_keys(music_db, int(row["profile_id"]))
                                if row.get("show_playlists") else []),
        **looks.to_send(row),
    }
    # the key friends seal their messages to. nothing is said by a profile that
    # never had one, null takes it back
    if row.get("enc_public_key"):
        payload[_KEY] = row["enc_public_key"] if row.get("messages_on") else None
    return payload


_LOOK = ("template_id", "accent")
_KEY = "enc_public_key"


def _too_new(payload: Dict[str, Any], answer: Dict[str, Any]) -> Tuple[str, ...]:
    """what of this profile metasync is too old for. it turns the whole profile
    down over one field it doesn't know, and over a template newer than itself"""
    if answer.get("error") != "invalid_social_profile":
        return ()
    said = str(answer)
    out: Tuple[str, ...] = ()
    if re.search(r"unknown field: (template_id|accent)|\b(template_id|accent) must be one of", said):
        out += _LOOK
    if re.search(r"unknown field: " + _KEY, said):
        out += (_KEY,)
    return tuple(k for k in out if k in payload)


def _persist_sync(player_db, profile_id: int, answer: Dict[str, Any], key_out: Optional[str]) -> Dict[str, Any]:
    fixes: Dict[str, Any] = {"last_synced_at": time.time(), "last_error": None, "hidden_at": None,
                             "enc_key_out": key_out}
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
    ok, answer, reclaimed = _publish(player_db, config, row, payload)
    waits: Tuple[str, ...] = ()
    while not ok and (over := _too_new(payload, answer)):       # everything but that, which goes out again every day
        waits += over
        row = player_db.get_social_profile(profile_id) or row
        payload = {**{k: v for k, v in payload.items() if k not in over}, "profile_key": row["profile_key"]}
        ok, answer, back = _publish(player_db, config, row, payload)
        reclaimed = reclaimed or back
    if ok:
        saved = _persist_sync(player_db, profile_id, answer, payload.get(_KEY))
        return {"ok": True, "profile": local_view(saved), **({"reclaimed": True} if reclaimed else {}),
                **({"look_waits": True} if waits and waits != (_KEY,) else {}),
                **({"messages_wait": True} if _KEY in waits else {})}
    logger.warning("metasync didn't take profile %s: %s", profile_id, _words(answer))
    player_db.update_social_profile(profile_id, last_error=_words(answer))
    if _taken_down(answer):
        _start_over(player_db, profile_id)
    return _fail(answer)


def _publish(player_db, config: Any, row: Dict[str, Any],
             payload: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], bool]:
    """hand the profile over: (ok, answer, reclaimed). after a portal key
    rotation it's taken back with the owner key first, and sent once more"""
    ok, answer = _call(config, "POST", "/local/social/profile", json=payload, timeout=CAT.WRITE_TIMEOUT)
    if ok or not row.get("sin_profile_id") or not _is_reclaim_trigger(answer):
        return ok, answer, False
    back = _reclaim(player_db, config, row)
    if not back.get("ok"):
        return False, {"error": back["code"]} if _is_gone({"error": back.get("code")}) else answer, False
    row = player_db.get_social_profile(int(row["profile_id"])) or row
    ok, answer = _call(config, "POST", "/local/social/profile",
                       json={**payload, "profile_key": row["profile_key"]}, timeout=CAT.WRITE_TIMEOUT)
    return ok, answer, True


def _taken_down(answer: Dict[str, Any]) -> bool:
    return str(answer.get("error") or "") == "profile_removed"


def _start_over(player_db, profile_id: int) -> None:
    """there's nothing of it on metasync any more. the daily send knocks like a
    new profile from now on, and gets in once it's allowed again"""
    player_db.update_social_profile(profile_id, sin_profile_id=None, last_synced_at=None, friend_code=None,
                                    hidden_at=None, accepted_friend_count=0)


def still_out(row: Dict[str, Any]) -> bool:
    """is there a profile on metasync that this server hasn't hidden?"""
    return bool(row.get("sin_profile_id") and not row.get("hidden_at"))


def hide_profile(player_db, config: Any, profile_id: int) -> Dict[str, Any]:
    """switched off here, so off there: nobody finds it, and friends see a name
    and nothing else. the friends and the @handle are there when it's
    switched on again. what fails is done again by the daily pass"""
    row = player_db.get_social_profile(profile_id)
    if row is None or not still_out(row):
        return {"ok": True}
    quiet = {**row, "visibility": "friends_only", "show_now_playing": False,
             "show_top_plays": False, "show_playlists": False, "bio": "", "avatar_data_url": "",
             "template_id": None, "accent": None, "messages_on": False}
    payload = build_payload(player_db, None, config, quiet)
    ok, answer, _ = _publish(player_db, config, row, payload)
    if not ok and _KEY in _too_new(payload, answer):
        payload.pop(_KEY)
        row = player_db.get_social_profile(profile_id) or row
        ok, answer, _ = _publish(player_db, config, row, {**payload, "profile_key": row["profile_key"]})
    if _taken_down(answer):
        _start_over(player_db, profile_id)
        return {"ok": True}
    if ok or _is_gone(answer):
        player_db.update_social_profile(profile_id, hidden_at=time.time(), last_error=None, enc_key_out=None)
        return {"ok": True}
    player_db.update_social_profile(profile_id, last_error=_words(answer))
    return _fail(answer)


def finish_removals(player_db, config: Any) -> None:
    """profiles deleted here whose page is still on metasync"""
    for row in player_db.removed_social_profiles():
        if _delete_there(player_db, config, row)[0]:
            player_db.delete_social_profile(int(row["profile_id"]))


def _delete_there(player_db, config: Any, row: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    """(it's gone, the answer). the node calls a page it can't find deleted, and
    after a new portal key it can't find ours. so the owner key asks for it
    back: "not found" is the proof, anything it gets is deleted for real"""
    def ask(key: Any) -> Tuple[bool, Dict[str, Any]]:
        return _call(config, "DELETE", "/local/social/profile", json={"profile_key": key},
                     timeout=CAT.WRITE_TIMEOUT)

    ok, answer = ask(row["profile_key"])
    if not ok and not _is_gone(answer):
        return False, answer
    back = _reclaim(player_db, config, row)
    if back.get("ok"):
        again = player_db.get_social_profile(int(row["profile_id"])) or row
        return ask(again["profile_key"])
    code = str(back.get("code") or "node_unreachable")
    # a key that can't be read can't be asked again either
    return code == "owner_key_unreadable" or _is_gone({"error": code}), {"error": code}


def profile_removed(player_db, config: Any, profile_id: int) -> None:
    """a whole profile is deleted from this server. its row holds the only key
    to the page on metasync, so it stays, out of the way, until that's gone"""
    row = player_db.get_social_profile(profile_id)
    if row is None or not row.get("sin_profile_id"):
        return
    player_db.set_aside_social_profile(profile_id)
    threading.Thread(target=finish_removals, args=(player_db, config), daemon=True).start()


def _is_gone(answer: Dict[str, Any]) -> bool:
    return (str(answer.get("error") or "") in ("not_found", "profile_not_found", "http_404")
            or answer.get("status") == 404)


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
        return {"ok": False, "error": "the profile's owner key can't be read, so it can't be reclaimed",
                "code": "owner_key_unreadable"}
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
        _delete_here(player_db, profile_id)
        return {"ok": True}
    if not CAT.configured(config):
        return {"ok": False,
                "error": "this profile is published to MetaSync, but no node is "
                         "configured to unpublish it — the local copy is kept "
                         "so the published one isn't orphaned"}
    gone, answer = _delete_there(player_db, config, row)
    if gone:
        _delete_here(player_db, profile_id)
        return {"ok": True}
    return _fail(answer)


def _delete_here(player_db, profile_id: int) -> None:
    from core.social.message_store import Store

    Store(player_db).forget(profile_id)
    player_db.delete_social_profile(profile_id)


def search(config: Any, q: str, limit: int = 20, offset: int = 0) -> Dict[str, Any]:
    ok, answer = _call(config, "GET", "/local/social/search",
                       params={"q": q or "", "limit": int(limit), "offset": int(offset)})
    return answer if ok else _fail(answer)


def get_by_handle(config: Any, handle: str, viewer_row: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    handle = clean_handle(handle)
    if not handle:
        return _fail({"error": "profile_not_found"})
    params = {}
    if viewer_row and viewer_row.get("sin_profile_id"):
        params["as_profile_key"] = viewer_row["profile_key"]
    ok, answer = _call(config, "GET", f"/local/social/profile/{handle}", params=params)
    return answer if ok else _fail(answer)


def friends(player_db, config: Any, profile_id: int) -> Dict[str, Any]:
    """the node's friend lists for this profile; a successful fetch also
    refreshes the cached accepted_friend_count the presence gate reads"""
    row = player_db.get_social_profile(profile_id)
    if not row or not row.get("sin_profile_id"):
        return {"friends": [], "incoming": [], "outgoing": []}      # never sent: nobody can know it
    ok, answer = _call(config, "GET", "/local/social/friends",
                       params={"profile_key": row["profile_key"]})
    if not ok:
        return _fail(answer)
    accepted = answer.get("friends")
    if isinstance(accepted, list) and len(accepted) != int(row.get("accepted_friend_count") or 0):
        player_db.update_social_profile(profile_id, accepted_friend_count=len(accepted))
    if isinstance(accepted, list) and row.get("enc_public_key"):
        from core.social.message_store import Store
        Store(player_db).note_friends(profile_id, [f for f in accepted if isinstance(f, dict)])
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
        if not _CODE_RE.fullmatch(str(target_code).strip()):
            return _fail({"error": "bad_code"})
        body["target_code"] = str(target_code).strip()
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


def unfriend(player_db, config: Any, profile_id: int, handle: str) -> Dict[str, Any]:
    """the friends list has no friendship ids. asking somebody who is a friend
    already changes nothing and says which one it is; if they had left
    meanwhile, the request that made is taken back with it"""
    asked = friend_request(player_db, config, profile_id, target_handle=handle)
    if asked.get("ok") is False:
        return asked
    if not asked.get("friendship_id"):
        return _fail({"error": "not_found"})
    return friend_remove(player_db, config, profile_id, str(asked["friendship_id"]))


def too_old(answer: Dict[str, Any]) -> Dict[str, Any]:
    """a refusal, with "this metasync can't do that yet" said about the part that's
    missing: the rest of social works there"""
    failed = _fail(answer)
    if failed["code"] in ("no_social", "not_supported"):
        failed["error"] = "blocking and reporting take a newer MetaSync than this one"
    return failed


def block(player_db, config: Any, profile_id: int, handle: str) -> Dict[str, Any]:
    """nobody by that name gets to ask, write or look any more, friend or not.
    friend_remove with the friendship_id lifts it"""
    row = ensure_local_profile(player_db, config, profile_id)
    ok, answer = _call(config, "POST", "/local/social/friends/block",
                       json={"profile_key": row["profile_key"], "target_handle": handle}, timeout=CAT.WRITE_TIMEOUT)
    if not ok:
        failed = too_old(answer)
        # metasync has always known how to block somebody there's a tie to
        if failed["code"] not in ("no_social", "not_supported") or not _tied(player_db, config, profile_id, handle):
            return failed
        asked = friend_request(player_db, config, profile_id, target_handle=handle)
        if not asked.get("friendship_id"):
            return failed
        return friend_respond(player_db, config, profile_id, str(asked["friendship_id"]), "block")
    _after_friend_mutation(player_db, config, profile_id)
    return answer


def _tied(player_db, config: Any, profile_id: int, handle: str) -> bool:
    """a friend already, or somebody who asked or was asked"""
    lists = friends(player_db, config, profile_id)
    for entry in (e for key in ("friends", "incoming", "outgoing") for e in lists.get(key) or []):
        # a friend comes as they are, a request holds the profile
        inner = entry.get("profile") if isinstance(entry, dict) else None
        who = inner if isinstance(inner, dict) else entry
        if isinstance(who, dict) and str(who.get("handle") or "").lower() == handle:
            return True
    return False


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


__all__ = ["baselines", "build_payload", "clean_handle", "clear_presence", "delete_profile",
           "ensure_local_profile", "finish_removals", "friend_remove", "friend_request", "friend_respond",
           "friends", "generate_owner_keypair", "generate_profile_key", "get_by_handle", "hide_profile",
           "local_view", "profile_removed", "push_presence", "rotate_code", "search", "still_out",
           "sync_profile", "unfriend"]
