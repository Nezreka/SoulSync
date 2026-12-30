"""linking two servers, staying in touch, and finding each other again
(DESIGN-CONNECT 12).

* link: the admin of A makes a pairing code, the admin of B types it. B looks
  A up like an app, connects, and hands A the code. the code is what
  authorises the link; both sides trade a secret there and it exists at once.
  a link by itself shares nothing.
* contact: every couple of minutes each side says hello to the other. either
  direction is enough to know the friend is online. addresses, the
  certificate and a rolled secret travel with it.
* finding again: when the friend's addresses stop working, its link hash is
  looked up at the service, with the waits of 12.7.
* unlink: at once on the side that does it. the friend is told, or finds out
  the next time it says hello.

a code made here is for linking only and an "Add a device" code is for
devices only: neither works in place of the other (invite_codes ``purpose``).
"""

from __future__ import annotations

import os
import random
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.connect import lookup as L
from core.devices_i18n import _t
from core.friends import store as S
from core.friends import wire as W
from utils.logging_config import get_logger

logger = get_logger("friend_servers")

PURPOSE = "friend"
CONTACT_EVERY = 120.0
SLOWEST_CONTACT = 900.0
ONLINE_FOR = 5 * 60.0
ROLL_AFTER = 24 * 3600.0
LOOKUP_WAITS = (60.0, 300.0, 900.0)     # then hourly (12.7)
LOOKUP_HOURLY = 3600.0
FOUND_FOR = 10 * 60.0
MAX_NAME = 60

# one link changes at a time: a hello going out and one coming in both
# read and write the same row
_lock = threading.RLock()
_found: Dict[str, Dict[str, Any]] = {}
_keeper: Optional[threading.Thread] = None
_wake = threading.Event()


class LinkError(Exception):
    def __init__(self, code: str, words: str, status: int = 400):
        super().__init__(code)
        self.code, self.words, self.status = code, words, status


# ── this server ──────────────────────────────────────────────────────────

def _db():
    from database.music_database import get_database
    return get_database()


def _config():
    from core.settings import config_manager
    return config_manager


def _identity():
    from core.connect.server_key import server_identity
    return server_identity(_db(), _config())


def clean_name(raw: Any, lookup_id: str) -> str:
    text = " ".join("".join(c if c.isprintable() else " " for c in str(raw or "")).split())
    return text[:MAX_NAME] or f"SoulSync {str(lookup_id)[:6]}"


def _me() -> Dict[str, Any]:
    """what a friend is told about this server: its name, where it is, and
    the certificate to expect there."""
    from core.connect import rendezvous as RV
    from core.player.setup import get as setup_of
    ident = _identity()
    return {"v": 1, "name": clean_name(setup_of(_db()).get("server_name"), ident.lookup_id),
            "public_key": ident.public_key,
            "addresses": RV.current_addresses(_db, _config()),
            "cert_fingerprint": RV.serving_certificate(_db, _config()) or ""}


# ── the first link ───────────────────────────────────────────────────────

_LOOKUP_WORDS = {
    L.UNKNOWN: ("friends.lookupUnknown",
                "That code didn't work. It may have run out, or their server isn't connected right now. "
                "Ask for a new one.", 404),
    L.NO_SERVICE: ("friends.lookupNoService",
                   "Couldn't reach connect.ssync.net. Check this server's internet and try again.", 503),
    L.BAD_ANSWER: ("friends.lookupBadAnswer",
                   "Their server's answer couldn't be verified, so nothing was linked.", 502),
    L.RATE_LIMITED: ("friends.lookupRateLimited", "Too many tries. Wait a minute and try again.", 429),
}


def look_for(code: Any) -> Dict[str, Any]:
    """step 1 on the joining side: find the server this code belongs to. it
    is only looked up here, never used, so the admin can compare the
    fingerprint first."""
    from core.connect import invite_codes as C
    from core.connect import rendezvous as RV
    canonical = C.normalize(code)
    if canonical is None:
        raise LinkError("bad_code", _t("friends.badCode",
                                        "That isn't a friend code. It has 16 letters and numbers."))
    try:
        payload = L.find(RV.service_url(_config()), C.code_hash(canonical))
    except L.LookupFailed as exc:
        key, fallback, status = _LOOKUP_WORDS[exc.code]
        raise LinkError(exc.code, _t(key, fallback), status) from exc
    their_id = payload["lookup_id"]
    if their_id == _identity().lookup_id:
        raise LinkError("own_code", _t("friends.ownCode",
                                        "That code is from this server. Give it to your friend instead."))
    now = time.time()
    find_id = secrets.token_urlsafe(18)
    with _lock:
        for k in [k for k, v in _found.items() if now - v["at"] > FOUND_FOR]:
            _found.pop(k, None)
        _found[find_id] = {"at": now, "code": canonical, "payload": payload}
    known = S.by_lookup_id(_db(), their_id)
    return {"find_id": find_id, "fingerprint": payload["fingerprint"],
            "already": bool(known and known["state"] == S.LINKED), "name": (known or {}).get("name")}


def link(find_id: Any) -> Dict[str, Any]:
    """step 2 on the joining side: hand them the code and trade secrets."""
    with _lock:
        found = _found.pop(str(find_id or ""), None)
    if found is None or time.time() - found["at"] > FOUND_FOR:
        raise LinkError("gone", _t("friends.findExpired", "That took too long. Type the code again."), 404)
    payload, db = found["payload"], _db()
    their_id = payload["lookup_id"]
    own = S.new_secret()
    try:
        status, answer = W.send(
            _identity(), to_id=their_id, addresses=payload.get("addresses") or [],
            pin=str(payload.get("cert_fingerprint") or ""), path=W.LINK_PATH,
            payload={**_me(), "code": found["code"], "find_secret": own})
    except W.Unreachable as exc:
        logger.info("friend link: %s did not answer (%s)", their_id[:12], exc)
        raise LinkError("unreachable", _t(
            "friends.unreachable",
            "Found their server, but couldn't connect to it. It may not be reachable "
            "from outside their home. Try it the other way: make a code here and have them "
            "type it."), 502) from exc
    theirs = answer.get("find_secret")
    if status != 200 or not S.valid_hex64(theirs):
        raise LinkError(str(answer.get("error") or "refused"),
                        _t("friends.refused",
                           "Their server said no. The code may have just run out. Ask for a new one."), 409)
    with _lock:
        _forget_old(their_id)
        row = S.save_link(
            db, lookup_id=their_id, public_key=payload["server_pubkey"], name=clean_name(answer.get("name"), their_id),
            addresses=W.clean_addresses(answer.get("addresses"), their_id)
            or W.clean_addresses(payload.get("addresses"), their_id),
            cert_fingerprint=str(payload["cert_fingerprint"]), own_secret=own, their_secret=theirs, now=time.time())
        S.update(db, row["id"], last_out=time.time(), last_dial=time.time())
    _announce(row)
    logger.info("linked with friend server %s", their_id[:12])
    return S.get(db, row["id"]) or row


def accept(headers, body: bytes, data: Dict[str, Any]) -> Dict[str, Any]:
    """the other side: a friend's server is here with a code this admin made.
    the code is used up and the link exists."""
    from core.connect import invite_codes as C
    from core.connect import rendezvous as RV
    ident, db = _identity(), _db()
    their_id, key = str(headers.get("X-Server-Id") or ""), str(data.get("public_key") or "")
    if their_id == ident.lookup_id or not W.signed_by(headers, key, ident.lookup_id, W.LINK_PATH, body):
        raise LinkError("bad_signature", "", 403)
    theirs, pin = data.get("find_secret"), data.get("cert_fingerprint")
    if not S.valid_hex64(theirs):
        raise LinkError("bad_request", "", 400)
    outcome, code_id = C.redeem(db, ident.key, data.get("code"), purpose=PURPOSE)
    if outcome != C.REDEEMED:
        raise LinkError("unknown_or_expired_code", "", 404)
    own = S.new_secret()
    with _lock:
        _forget_old(their_id)
        row = S.save_link(
            db, lookup_id=their_id, public_key=key, name=clean_name(data.get("name"), their_id),
            addresses=W.clean_addresses(data.get("addresses"), their_id),
            cert_fingerprint=pin if S.valid_hex64(pin) else "", own_secret=own, their_secret=theirs, now=time.time())
        S.update(db, row["id"], last_in=time.time())
    RV.report_redeemed(C.code_hash(C.normalize(data.get("code"))))
    _announce(row)
    logger.info("friend server %s linked with a code", their_id[:12])
    try:
        from core.profile_notify import notify_profile
        maker = C.maker_of(db, code_id)
        if maker is not None:
            notify_profile(maker, f"{row['name']} is now linked with your server. Nothing is shared yet.", "success")
    except Exception:  # noqa: BLE001 - a note never fails the link
        logger.debug("friend link note failed", exc_info=True)
    return {"ok": True, **_me(), "find_secret": own}


def _forget_old(lookup_id: str) -> None:
    """linking the same friend again: its old hash leaves the service."""
    from core.connect import rendezvous as RV
    old = S.by_lookup_id(_db(), lookup_id)
    for h in S.own_hashes(old) if old else []:
        RV.unregister_link(h)


def _announce(row: Dict[str, Any]) -> None:
    """our side of the link is findable from now on (12.1 step 5)."""
    from core.connect import rendezvous as RV
    for h in S.own_hashes(row):
        RV.register_link(h)
    start_keeper()
    _wake.set()


# ── hello ────────────────────────────────────────────────────────────────

def _hello(row: Dict[str, Any]) -> Dict[str, Any]:
    """what each side sends the other: itself, the hash it holds for the
    friend, and its own new secret while the friend doesn't have it yet."""
    theirs = S.secret_of(row, "their_secret")
    out = {**_me(), "holds": S.link_hash(theirs) if theirs else None}
    pending = S.secret_of(row, "own_next")
    if pending:
        out["find_secret"] = pending
    return out


def _heard(row: Dict[str, Any], data: Dict[str, Any], *, now: float, incoming: bool) -> Dict[str, Any]:
    """take in the friend's hello and return the row as it is now (12.6)."""
    from core.connect import rendezvous as RV
    db, their_id = _db(), row["lookup_id"]
    changes: Dict[str, Any] = {"name": clean_name(data.get("name"), their_id), "last_error": None}
    if incoming:
        changes["last_in"] = now
    else:
        changes.update(last_out=now, dial_fails=0, lookup_tries=0, next_lookup=0)
    addresses = W.clean_addresses(data.get("addresses"), their_id)
    if addresses:
        changes["addresses"] = addresses
    if S.valid_hex64(data.get("cert_fingerprint")):
        changes["cert_fingerprint"] = data["cert_fingerprint"]

    # they rolled theirs: keep the one before until a lookup with the new works
    fresh, held = data.get("find_secret"), S.secret_of(row, "their_secret")
    if S.valid_hex64(fresh) and fresh != held:
        changes.update(their_secret=fresh, their_prev=held)

    own, pending = S.secret_of(row, "own_secret"), S.secret_of(row, "own_next")
    holds = data.get("holds")
    promoted = None
    if pending and holds == S.link_hash(pending):
        # they have our new one: it's ours now. the old hash goes when the
        # service has the new (link_registered)
        changes.update(own_secret=pending, own_prev=own, own_next=None, own_since=now)
        promoted = S.link_hash(pending)
    elif not pending and (not own or holds != S.link_hash(own) or now - float(row["own_since"]) > ROLL_AFTER):
        # time for a new one, or what they hold is stale (a restored backup)
        changes["own_next"] = S.new_secret()
    S.update(db, row["id"], **changes)
    if promoted:
        RV.register_link(promoted)
    return S.get(db, row["id"]) or row


def hello_from(headers, body: bytes, data: Dict[str, Any]) -> Dict[str, Any]:
    """a friend's hello came in. the answer is ours."""
    row = signed_friend(headers, W.CONTACT_PATH, body)
    with _lock:
        row = S.get(_db(), row["id"])
        if row is None or row["state"] != S.LINKED:
            raise LinkError("not_linked", "", 403)
        return {"ok": True, **_hello(_heard(row, data, now=time.time(), incoming=True))}


def unlinked_by(headers, body: bytes) -> None:
    """a friend ended the link."""
    row = signed_friend(headers, W.UNLINK_PATH, body)
    _end(row)


def signed_friend(headers, path: str, body: bytes) -> Dict[str, Any]:
    """the linked friend who signed this. a stranger and a removed friend
    get the same answer."""
    row = S.by_lookup_id(_db(), str(headers.get("X-Server-Id") or ""))
    if (row is None or row["state"] != S.LINKED
            or not W.signed_by(headers, row["public_key"], _identity().lookup_id, path, body)):
        raise LinkError("not_linked", "", 403)
    return row


def contact(friend_id: int) -> bool:
    """say hello to one friend now. False when none of its addresses answer."""
    db, now = _db(), time.time()
    row = S.get(db, friend_id)
    if row is None or row["state"] != S.LINKED:
        return False
    S.update(db, friend_id, last_dial=now)
    try:
        status, answer = W.send(_identity(), to_id=row["lookup_id"], addresses=row["addresses"],
                                pin=row["cert_fingerprint"], path=W.CONTACT_PATH, payload=_hello(row))
    except W.Unreachable as exc:
        S.update(db, friend_id, last_error=str(exc)[:120], dial_fails=int(row["dial_fails"]) + 1)
        return False
    if status == 403 and answer.get("error") == "not_linked":
        _end(row)       # the certificate is theirs, so this is really them
        return False
    if status != 200 or answer.get("ok") is not True:
        S.update(db, friend_id, last_error=f"answered {status}", dial_fails=int(row["dial_fails"]) + 1)
        return False
    with _lock:
        row = S.get(db, friend_id)
        if row is None or row["state"] != S.LINKED:
            return False
        _heard(row, answer, now=time.time(), incoming=False)
    return True


# ── finding a friend again ───────────────────────────────────────────────

def find_again(friend_id: int, *, now: Optional[float] = None, jitter: Callable[[], float] = random.random) -> bool:
    """look the friend up by its link hash: the newest, then the one before
    (12.6). True when it answered with where it is now."""
    from core.connect import rendezvous as RV
    db, now = _db(), time.time() if now is None else now
    row = S.get(db, friend_id)
    if row is None or row["state"] != S.LINKED or not RV.server_links_available():
        return False
    tries = int(row["lookup_tries"])
    wait = LOOKUP_WAITS[tries] if tries < len(LOOKUP_WAITS) else LOOKUP_HOURLY * (1 + 0.2 * jitter())
    S.update(db, friend_id, lookup_tries=tries + 1, next_lookup=now + wait)
    newest = True
    for field in ("their_secret", "their_prev"):
        secret = S.secret_of(row, field)
        if not secret:
            newest = False
            continue
        try:
            payload = L.find(RV.service_url(_config()), S.link_hash(secret))
        except L.LookupFailed as exc:
            if exc.code == L.RATE_LIMITED:
                S.update(db, friend_id, next_lookup=now + max(wait, float(exc.retry_after)))
                return False
            newest = False
            continue
        # 12.5, a must: a genuine answer from another server is a failed lookup
        if payload.get("lookup_id") != row["lookup_id"]:
            logger.warning("friend %s: the lookup answered as another server; ignored", row["lookup_id"][:12])
            newest = False
            continue
        changes: Dict[str, Any] = {"cert_fingerprint": str(payload["cert_fingerprint"])}
        addresses = W.clean_addresses(payload.get("addresses"), row["lookup_id"])
        if addresses:
            changes["addresses"] = addresses
        if newest:
            changes["their_prev"] = None    # the new hash works: the old one is done
        S.update(db, friend_id, **changes)
        return True
    return False


# ── ending it ────────────────────────────────────────────────────────────

def _end(row: Dict[str, Any]) -> None:
    from core.connect import rendezvous as RV
    with _lock:
        now_row = S.get(_db(), row["id"])
        if now_row is None:
            return
        for h in S.own_hashes(now_row):
            RV.unregister_link(h)
        S.update(_db(), row["id"], state=S.ENDED, addresses=[], cert_fingerprint="",
                 **dict.fromkeys(S.SECRET_FIELDS))
        from core.friends.sharing import forget
        forget(_db(), row["lookup_id"])
        from core.friends.copies_in import forget as no_copies
        no_copies(_db(), row["id"])
    logger.info("friend server %s ended the link", row["lookup_id"][:12])


def unlink(friend_id: int) -> bool:
    """our admin ends it, or clears a link the friend ended. nothing of the
    friend's stays; telling them is best effort, on a thread."""
    from core.connect import rendezvous as RV
    db = _db()
    with _lock:
        row = S.get(db, friend_id)
        if row is None:
            return False
        for h in S.own_hashes(row):
            RV.unregister_link(h)
        S.remove(db, friend_id)
        # unpaired: where you were in their titles goes too (your history stays)
        from core.friends.place import forget_titles
        from database.player_database import get_player_database
        try:
            forget_titles(get_player_database(), friend_id)
        except Exception:  # noqa: BLE001 - the unlink stands
            logger.exception("places kept for friend %s not cleared", friend_id)
        from core.friends.place import forget as no_visitors
        from core.friends.sharing import forget
        forget(db, row["lookup_id"])
        no_visitors(db, friend_id)
        from core.friends.copies_in import forget as no_copies
        no_copies(db, friend_id)
    if row["state"] == S.LINKED:
        threading.Thread(target=_tell_unlinked, args=(row,), daemon=True, name="FriendUnlink").start()
    return True


def _tell_unlinked(row: Dict[str, Any]) -> None:
    try:
        W.send(_identity(), to_id=row["lookup_id"], addresses=row["addresses"], pin=row["cert_fingerprint"],
               path=W.UNLINK_PATH, payload={"v": 1})
    except Exception as exc:  # noqa: BLE001 - they find out at their next hello
        logger.debug("friend %s not told about the unlink: %s", row["lookup_id"][:12], exc)


# ── the connect service's side (core/connect/presence.py) ─────────────────

def live_hashes() -> List[str]:
    """every hash to register, on each (re)connect."""
    return [h for row in S.every(_db()) for h in S.own_hashes(row)]


def is_ours(hash_hex: str) -> bool:
    """a lookup came in for this hash. someone used it, so it rolls at the
    next hello instead of tomorrow."""
    row = S.find_by_own_hash(_db(), hash_hex)
    if row is None:
        return False
    S.update(_db(), row["id"], own_since=0)
    return True


def registered(hash_hex: str) -> None:
    """the service has our new hash: only now does the one before go (12.6)."""
    from core.connect import rendezvous as RV
    with _lock:
        row = S.find_by_own_hash(_db(), hash_hex)
        own = S.secret_of(row, "own_secret") if row else None
        prev = S.secret_of(row, "own_prev") if row else None
        if not own or not prev or S.link_hash(own) != hash_hex:
            return
        RV.unregister_link(S.link_hash(prev))
        S.update(_db(), row["id"], own_prev=None)


# ── staying in touch ─────────────────────────────────────────────────────

def dial_wait(fails: int) -> float:
    return min(CONTACT_EVERY * (2 ** min(int(fails), 6)), SLOWEST_CONTACT)


def step(*, now: Optional[float] = None) -> None:
    """one round: say hello where it's due, and look up who has gone quiet."""
    now = time.time() if now is None else now
    for row in S.every(_db()):
        if row["state"] != S.LINKED:
            continue
        try:
            due = now - float(row["last_dial"]) >= dial_wait(row["dial_fails"])
            if due and contact(row["id"]):
                continue
            row = S.get(_db(), row["id"]) or row
            if row["state"] != S.LINKED or not int(row["dial_fails"]):
                continue
            # they still say hello to us, with their addresses in it: nothing
            # to look up, they just can't be dialled
            if now - float(row["last_in"]) < ONLINE_FOR or now < float(row["next_lookup"]):
                continue
            if find_again(row["id"], now=now):
                contact(row["id"])
        except Exception:  # noqa: BLE001 - one friend's trouble never stops the others
            logger.exception("friend server %s: hello failed", row["lookup_id"][:12])


def start_keeper() -> None:
    """the thread that says hello. only runs on a server that has friends."""
    global _keeper
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("SOULSYNC_CONNECT_DISABLE") == "1":
        return
    with _lock:
        if _keeper is not None or not any(r["state"] == S.LINKED for r in S.every(_db())):
            return
        _keeper = threading.Thread(target=_keep, daemon=True, name="FriendServers")
        _keeper.start()


def _keep() -> None:
    while True:
        try:
            step()
        except Exception:  # noqa: BLE001
            logger.exception("friend servers: round failed")
        _wake.wait(30)
        _wake.clear()


# ── for the admin ────────────────────────────────────────────────────────

def view(row: Dict[str, Any], *, now: Optional[float] = None) -> Dict[str, Any]:
    """one friend as Settings shows it. no lookup id, address or secret."""
    now = time.time() if now is None else now
    seen = max(float(row["last_in"]), float(row["last_out"]))
    linked = row["state"] == S.LINKED
    return {"id": row["id"], "name": row["name"], "fingerprint": row["lookup_id"][:12], "state": row["state"],
            "online": bool(linked and seen and now - seen < ONLINE_FOR), "last_seen": seen or None,
            "linked_at": row["linked_at"],
            # which way the two can open a connection right now
            "we_reach": bool(linked and now - float(row["last_out"]) < ONLINE_FOR),
            "they_reach": bool(linked and now - float(row["last_in"]) < ONLINE_FOR)}


def _reset_for_tests() -> None:
    _found.clear()


__all__ = ["PURPOSE", "LinkError", "look_for", "link", "accept", "hello_from", "unlinked_by", "signed_friend", "contact",
           "find_again", "unlink", "live_hashes", "is_ours", "registered", "step", "start_keeper", "view"]
