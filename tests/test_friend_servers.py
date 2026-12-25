"""friend servers (DESIGN-CONNECT 12): two whole servers in one process, each
with its own database and key, and a connect service that follows the doc.
only the tls hop between them is a function call here."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import threading
from types import SimpleNamespace

import pytest

from core.connect import answer, invite_codes, lookup, rendezvous
from core.connect.identity import ServerIdentity, b64url_decode
from core.connect.presence import PresenceClient
from core.friends import links as F
from core.friends import store as S
from core.friends import wire as W
from database.music_database import MusicDatabase


class Service:
    """section 12's half: link table apart from the codes, one generic 404."""

    def __init__(self):
        self.links, self.codes, self.online, self.lookups, self.features = {}, {}, {}, [], ["server_links"]

    def said(self, server, msg):
        kind = msg["type"]
        if kind == "register":
            self.codes[msg["code_hash"]] = server
        elif kind == "redeemed":
            self.codes.pop(msg["code_hash"], None)
        elif kind == "register_link":
            held = self.links.get(msg["link_hash"])
            if held not in (None, server):
                return {"type": "error", "error": {"code": "link_conflict", "message": "held"}}
            self.links[msg["link_hash"]] = server
            return {"type": "link_registered", "request_id": msg["request_id"], "link_hash": msg["link_hash"]}
        elif kind == "unregister_link" and self.links.get(msg["link_hash"]) is server:
            del self.links[msg["link_hash"]]
        return None

    def post(self, url, json=None, timeout=None):  # noqa: A002 - requests' name
        assert url.endswith("/v1/lookup")
        self.lookups.append(json["code_hash"])
        server = self.codes.get(json["code_hash"]) or self.links.get(json["code_hash"])
        if server is None or not server.connected:
            return Resp(404, {"error": {"code": "unknown_or_expired_code", "message": "no"}})
        with server.here():
            out = server.client.handle_lookup({"request_id": "r", **json})
        if out["type"] != "answer":
            return Resp(404, {"error": {"code": "unknown_or_expired_code", "message": "no"}})
        return Resp(200, {"sealed": out["sealed"]})


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class Server:
    def __init__(self, world, n, tmp_path):
        self.world, self.name = world, f"Server {n}"
        self.db = MusicDatabase(str(tmp_path / f"s{n}.db"))
        self.identity = ServerIdentity(key=bytes([n] * 32).hex())
        self.ip, self.cert, self.open, self.connected = f"203.0.113.{n}", f"{n:02x}" * 32, True, True
        self.client = PresenceClient(
            "https://connect.ssync.net", self.identity, registrations_provider=lambda: [],
            is_live=lambda h: rendezvous._is_live(self.db, h), address_provider=lambda _o: self.addresses(),
            cert_fingerprint_provider=lambda: self.cert, links_provider=F.live_hashes, is_link=F.is_ours,
            on_link_registered=F.registered)
        self.client._ws = self
        # the service here answers on the sending thread, inside the send
        self.client._send_lock = threading.RLock()
        self.welcome()

    def send(self, text):       # the websocket
        reply = self.world.service.said(self, json.loads(text)) if self.connected else None
        if reply:
            self.client._dispatch(reply)

    def welcome(self):
        with self.here():
            self.client._dispatch({"type": "welcome", "observed_ip": self.ip, "features": self.world.service.features})

    def addresses(self):
        return rendezvous.build_address_list(self.identity, observed_public_ip=self.ip, lan_ips=[], port=8443)

    @contextlib.contextmanager
    def here(self):
        before, self.world.on = self.world.on, self
        try:
            yield self
        finally:
            self.world.on = before

    def code(self):
        with self.here():
            code, row = invite_codes.create(self.db, self.identity.key, created_by=1, purpose=F.PURPOSE)
            rendezvous.register_created(row["code_hash"], 600)
        return code

    def friend(self):
        rows = S.every(self.db)
        return rows[0] if rows else None

    def step(self, now):
        self.world.now = now
        with self.here():
            F.step()


class Now:
    """a thread that runs where it's started."""

    def __init__(self, target, args=(), **_kw):
        self.start = lambda: target(*args)


class World:
    def __init__(self):
        self.on, self.now, self.service, self.servers, self.dials = None, 1_800_000_000.0, Service(), [], []


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World()
    monkeypatch.setattr(F, "_db", lambda: w.on.db)
    monkeypatch.setattr(F, "_identity", lambda: w.on.identity)
    monkeypatch.setattr(F, "_me", lambda: {
        "v": 1, "name": w.on.name, "public_key": w.on.identity.public_key, "addresses": w.on.addresses(),
        "cert_fingerprint": w.on.cert})
    # only this module's clock and threads: the database underneath needs the real ones
    monkeypatch.setattr(F, "time", SimpleNamespace(time=lambda: w.now))
    monkeypatch.setattr(F, "threading", SimpleNamespace(Thread=Now))
    monkeypatch.setattr(rendezvous, "register_created", lambda h, ttl: w.on.client.register_code(h, ttl))
    monkeypatch.setattr(rendezvous, "report_redeemed", lambda h: w.on.client.report_redeemed(h))
    monkeypatch.setattr(rendezvous, "register_link", lambda h: w.on.client.register_link(h))
    monkeypatch.setattr(rendezvous, "unregister_link", lambda h: w.on.client.unregister_link(h))
    monkeypatch.setattr(rendezvous, "server_links_available", lambda: w.on.client.server_links_available())
    real_find = lookup.find
    monkeypatch.setattr(lookup, "find", lambda url, h: real_find(url, h, post=w.service.post))
    monkeypatch.setattr("core.profile_notify.notify_profile", lambda *a, **k: True)

    def tls(ip, port, host, pin, path, body, headers, timeout):
        w.dials.append((ip, path))
        there = next((s for s in w.servers if s.ip == ip and s.open), None)
        if there is None or there.cert != pin:
            raise OSError("refused")
        route = {W.LINK_PATH: F.accept, W.CONTACT_PATH: F.hello_from,
                 W.UNLINK_PATH: lambda h, b, d: F.unlinked_by(h, b)}[path]
        with there.here():
            try:
                return 200, json.dumps(route(headers, body, json.loads(body)) or {"ok": True}).encode()
            except F.LinkError as exc:
                return exc.status, json.dumps({"ok": False, "error": exc.code}).encode()

    monkeypatch.setattr(W, "_post", tls)
    w.servers = [Server(w, 1, tmp_path), Server(w, 2, tmp_path)]
    F._reset_for_tests()
    return w


def _linked(world):
    a, b = world.servers
    code = a.code()
    with b.here():
        found = F.look_for(invite_codes.display(code).lower())
        assert found["fingerprint"] == a.identity.fingerprint and not found["already"]
        F.link(found["find_id"])
    return a, b


def _hash(server, field="own_secret"):
    secret = S.secret_of(server.friend(), field)
    return S.link_hash(secret) if secret else None


# ── the doc's own vectors (12.9) ─────────────────────────────────────────

LINK_SECRET = "a0a1a2a3a4a5a6a7a8a9aaabacadaeafb0b1b2b3b4b5b6b7b8b9babbbcbdbebf"
LINK_HASH = "00e988677eecf94c0bb9233371c7c0d6f4db8ebdcdecb7c5ebaa666f17249227"
SEALED = (
    "79a631eede1bf9c98f12032cdeadd0e7a079398fc786b88cc846ec89af85a51abd7f257e5c281010c106658c12427061cea6e19f44eec488"
    "363ee5e8da53a7d22e5d223f0ea7167a771ca48d59481044ceef6206c41832ba56f457f0b022ba54ae9de30d8bbb83338f0f409b3597617b"
    "00b2593c0693205ab8b915c39a8d8cfd459b7b4c6a7de04ff21425efd9b719b5a823c087dc3cc52da3da2d99f5057726ada8f26e64d9e0b6"
    "c197cc470bf34a5167454e9205110587f4e9c756e575927c1d42ff1f7928e5612bb7df22f1f8d42b82829258550b7bf3303667d5703af897"
    "34926e6f8c2483b7b9de68b079f8105c38da7cfdb3b1e4c6a8599c6f523ab11aa739deb579b98e447603cbd0b7b8c9ee41b8b5a90442ee0d"
    "95c5c09fc579c32b1b085d975923a99b928a3e35739491f1da2b9608b90d88ff981eb0fbc75920ff86ceab9190353880fac9e5ad1c28e1fa"
    "c84d95b918f45851042a41874c9cb9f61828132fe3a45f7fdf199dd8dc73d62e7b0dcde594576a48ae228681c712f86031ddf8ec930d3fa4"
    "e3e02c24d8d0ac4e889e54d62bde469bf4b35e2a2525011868d8eb00094d02b5a50577ba9a699053ec1ce4ae0a05d4fab3b29f6e3b515085"
    "47fbaaa014a7eaca2bcf2c8d827261585d52c8d921fecf762faba0bb2f7ef64a31afd77d0166b0dc0ebbec24f01b3c90e891413132b3a4e6"
    "24706dd10ea4f30eb84f9bd9a99556edf5e86bafd5776e268e0f819adfd1f949e8656d759787f072e20997ac5135f0f902deedd144afb5c9"
    "62b6407628645b3167119ff24d382e6e288c5db74301dfdbeb35444bf7aff4d167301f0c9ae658e4df60fd326d60f199a9a42fdd9f70eefb"
    "a006808eb79d44ef8e6225ffc326c4a34db7c5cd82372c60da481dca2c25ec55ef6aab5c785e09e70808e7997af10e31abfc4acfe135bb15"
    "1b59f13b6dfaec581c5698c3068a2aacedfee4ccf9342f63264ecfed5a95a40e0a7058771d1f8eef91e09c638406b066929856d9b7418c94"
    "b342bd7febd17a28d804c929b0f28e3fca2f3906299b92eaf9d537")


def test_the_link_hash_and_sealed_answer_vectors():
    assert S.link_hash(LINK_SECRET) == LINK_HASH
    key = hmac.new(b"conformance-test-service-secret", LINK_HASH.encode(), hashlib.sha256).hexdigest()
    assert key == "5ac945463ab8b9a58924875b4fa0ef4bd53db1b32edbc1e68c72cda870fe8a11"
    app_key = bytes(range(0x10, 0x30))
    payload = answer.open_answer(app_key, LINK_HASH, bytes.fromhex(SEALED))
    ident = ServerIdentity(key=bytes(range(32)).hex())
    assert payload["lookup_id"] == ident.lookup_id and payload["code_hash"] == LINK_HASH and "grant" not in payload
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    public = X25519PrivateKey.from_private_bytes(app_key).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    ours = answer.build_sealed_answer(
        ident, LINK_HASH, payload["addresses"], payload["cert_fingerprint"], public,
        _ephemeral_private=X25519PrivateKey.from_private_bytes(bytes(range(0x40, 0x60))))
    assert ours.hex() == SEALED
    # the vector's addresses are the pre-amendment form (the 64 character id, too
    # long for a dns label) and one is plain http: real ones carry the 32 (5)
    assert W.clean_addresses(payload["addresses"], ident.lookup_id) == []


# ── linking ──────────────────────────────────────────────────────────────

def test_a_code_links_both_sides_with_a_secret_each(world):
    a, b = _linked(world)
    assert (a.friend()["name"], b.friend()["name"]) == ("Server 2", "Server 1")
    assert _hash(a) != _hash(b)
    assert _hash(a) == _hash(b, "their_secret") and _hash(b) == _hash(a, "their_secret")
    assert world.service.links == {_hash(a): a, _hash(b): b}
    assert world.service.codes == {}            # used up, and the service told
    raw = json.dumps([dict(r) for r in a.db._get_connection().execute("SELECT * FROM friend_servers")])
    assert S.secret_of(a.friend(), "own_secret") not in raw
    seen = F.view(a.friend(), now=world.now)
    assert seen["online"] and seen["fingerprint"] == b.identity.fingerprint
    assert b.identity.lookup_id not in json.dumps(seen) and b.ip not in json.dumps(seen)


def test_a_code_works_once_and_only_for_what_it_was_made(world):
    a, b = world.servers
    code = a.code()
    assert invite_codes.redeem(a.db, a.identity.key, code) == (invite_codes.INVALID, None)   # no device
    device, _ = invite_codes.create(a.db, a.identity.key)
    world.service.codes[invite_codes.code_hash(device)] = a
    with b.here():
        found = F.look_for(device)
        with pytest.raises(F.LinkError):
            F.link(found["find_id"])
        assert b.friend() is None and a.friend() is None
        first, second = F.look_for(code), F.look_for(code)
        F.link(first["find_id"])
        with pytest.raises(F.LinkError):
            F.link(second["find_id"])
    # and the device code still pairs a device
    assert invite_codes.redeem(a.db, a.identity.key, device)[0] == invite_codes.REDEEMED


def test_looking_uses_nothing_up_and_says_what_went_wrong(world):
    a, b = world.servers
    code = a.code()
    with a.here(), pytest.raises(F.LinkError) as own:
        F.look_for(code)
    assert own.value.code == "own_code"
    with b.here():
        for bad, why in (("nope", "bad_code"), (invite_codes.new_code(), lookup.UNKNOWN)):
            with pytest.raises(F.LinkError) as exc:
                F.look_for(bad)
            assert exc.value.code == why
        found = F.look_for(code)
        a.open = False
        with pytest.raises(F.LinkError) as exc:
            F.link(found["find_id"])
        assert exc.value.code == "unreachable" and b.friend() is None
        a.open = True
        F.link(F.look_for(code)["find_id"])     # the code was never spent
    assert b.friend()


def test_a_forged_request_is_refused(world):
    a, b = _linked(world)
    mallory = ServerIdentity(key=bytes([9] * 32).hex())
    body = json.dumps({"holds": None}).encode()
    good = W.sign(b.identity, a.identity.lookup_id, W.CONTACT_PATH, body)
    with a.here():
        assert F.hello_from(good, body, {})["ok"]
        for headers, sent in (
            ({**W.sign(mallory, a.identity.lookup_id, W.CONTACT_PATH, body), "X-Server-Id": b.identity.lookup_id}, body),
            (good, body + b" "),
            (W.sign(b.identity, mallory.lookup_id, W.CONTACT_PATH, body), body),     # signed for someone else
            (W.sign(b.identity, a.identity.lookup_id, W.UNLINK_PATH, body), body),   # signed for another route
            (W.sign(mallory, a.identity.lookup_id, W.CONTACT_PATH, body), body),
        ):
            with pytest.raises(F.LinkError) as exc:
                F.hello_from(headers, sent, {})
            assert exc.value.code == "not_linked"


# ── staying in touch ─────────────────────────────────────────────────────

def test_one_open_side_is_enough_to_be_online(world):
    a, b = _linked(world)
    b.open = False              # b can't be reached from outside, a can
    for _ in range(5):
        world.now += 130
        a.step(world.now)
        b.step(world.now)
    va, vb = F.view(a.friend(), now=world.now), F.view(b.friend(), now=world.now)
    assert va["online"] and vb["online"]
    assert (va["we_reach"], va["they_reach"]) == (False, True) and vb["we_reach"]
    assert not world.service.lookups[1:]        # it still says hello: never looked up


def test_secrets_roll_when_they_talk_and_the_old_hash_goes_last(world):
    a, b = _linked(world)
    old_a, old_b = _hash(a), _hash(b)
    b.open = False                              # both directions roll over one side's dials
    world.now += F.ROLL_AFTER + 1
    b.step(world.now)
    assert _hash(a) == old_a and set(world.service.links) == {old_a, old_b}   # not confirmed yet
    for _ in range(3):
        world.now += 130
        b.step(world.now)
    assert _hash(a) != old_a and _hash(b) != old_b
    assert _hash(a) == _hash(b, "their_secret") and _hash(b) == _hash(a, "their_secret")
    assert set(world.service.links) == {_hash(a), _hash(b)}
    assert a.friend()["own_prev"] is None and _hash(b, "their_prev") == old_a


def test_a_roll_the_service_never_heard_of_keeps_both_hashes(world):
    a, b = _linked(world)
    old = _hash(a)
    a.connected = False
    a.client.features = []
    world.now += F.ROLL_AFTER + 1
    for _ in range(4):
        b.step(world.now)
        world.now += 130
    assert _hash(a) != old and set(S.own_hashes(a.friend())) == {_hash(a), old}
    a.connected = True
    a.welcome()
    assert _hash(a) in world.service.links and old not in world.service.links


# ── finding again ────────────────────────────────────────────────────────

def _moved(server):
    server.ip, server.cert = "198.51.100.7", "aa" * 32


def test_a_friend_that_moved_is_found_again(world):
    a, b = _linked(world)
    b.open = False
    _moved(a)
    world.now += 1000
    b.step(world.now)
    assert F.view(b.friend(), now=world.now)["we_reach"] and b.friend()["cert_fingerprint"] == "aa" * 32
    assert world.service.lookups[-1] == _hash(a)
    # the hash was used, so it's replaced as soon as they talk
    for _ in range(3):
        world.now += 130
        b.step(world.now)
    assert _hash(a) != world.service.lookups[-1]


def test_the_waits_between_lookups(world):
    a, b = _linked(world)
    a.open = b.open = a.connected = False
    start = len(world.service.lookups)
    times = []
    world.now += 1000
    for _ in range(900):
        n = len(world.service.lookups)
        b.step(world.now)
        if len(world.service.lookups) > n:
            times.append(world.now)
        world.now += 30
    gaps = [y - x for x, y in zip(times, times[1:], strict=False)]
    assert len(world.service.lookups) - start == len(times)
    assert 60 <= gaps[0] <= 90 and 300 <= gaps[1] <= 330 and 900 <= gaps[2] <= 930
    assert all(3600 <= g <= 4350 for g in gaps[3:]) and len(gaps) > 5
    a.open = a.connected = True                 # still linked after all that
    world.now += 5000
    b.step(world.now)
    assert F.view(b.friend(), now=world.now)["online"] and b.friend()["lookup_tries"] == 0


def test_the_hash_before_still_finds_it_and_goes_once_the_new_one_works(world):
    a, b = _linked(world)
    old = S.secret_of(b.friend(), "their_secret")
    S.update(b.db, b.friend()["id"], their_secret=S.new_secret(), their_prev=old)
    _moved(a)
    with b.here():
        assert F.find_again(b.friend()["id"])
    assert S.secret_of(b.friend(), "their_prev") == old         # the newest didn't work, so it stays
    S.update(b.db, b.friend()["id"], their_secret=old, their_prev=S.new_secret())
    with b.here():
        assert F.find_again(b.friend()["id"])
    assert b.friend()["their_prev"] is None


def test_an_answer_from_another_server_is_a_failed_lookup(world, tmp_path):
    a, b = _linked(world)
    stranger = Server(world, 3, tmp_path)
    stranger.client._is_link = lambda _h: True
    world.service.links[_hash(a)] = stranger
    before = dict(b.friend())
    with b.here():
        assert F.find_again(b.friend()["id"]) is False
    after = b.friend()
    assert (after["addresses"], after["cert_fingerprint"]) == (before["addresses"], before["cert_fingerprint"])


# ── ending it ────────────────────────────────────────────────────────────

def test_unlinking_is_at_once_and_the_friend_is_told(world):
    a, b = _linked(world)
    with a.here():
        assert F.unlink(a.friend()["id"])
    assert a.friend() is None and b.friend()["state"] == S.ENDED
    assert world.service.links == {}
    assert not any(b.friend()[f] for f in S.SECRET_FIELDS)
    n = len(world.dials)
    b.step(world.now + 5000)
    assert len(world.dials) == n                # an ended link is never dialled


def test_a_friend_that_was_away_learns_it_at_its_next_hello(world):
    a, b = _linked(world)
    b.open = False
    with a.here():
        F.unlink(a.friend()["id"])
    assert b.friend()["state"] == S.LINKED
    b.step(world.now + 5000)
    assert b.friend()["state"] == S.ENDED and world.service.links == {}


def test_linking_again_replaces_the_old_link(world):
    a, b = _linked(world)
    old = {_hash(a), _hash(b)}
    with b.here():
        found = F.look_for(a.code())
        assert found["already"] and found["name"] == "Server 1"
        F.link(found["find_id"])
    assert len(S.every(a.db)) == len(S.every(b.db)) == 1
    assert set(world.service.links) == {_hash(a), _hash(b)} and not old & set(world.service.links)


# ── the wire ─────────────────────────────────────────────────────────────

def test_only_the_friends_own_names_are_dialled():
    me = "ab" * 32
    zone = f"{me[:32]}.connect.ssync.net"
    good = [f"https://192-168-1-5.{zone}:8443", f"https://{'20010db8' + '0' * 23 + '1'}.{zone}"]
    bad = [f"http://192-168-1-5.{zone}", f"https://127-0-0-1.{zone}", f"https://169-254-169-254.{zone}",
           f"https://0-0-0-0.{zone}", f"https://192-168-1-5.{'cd' * 16}.connect.ssync.net", "https://example.com",
           f"https://u:p@192-168-1-5.{zone}", f"https://192-168-1-5.{zone}/api", f"https://192-168-1-5.{zone}:x",
           f"https://192-168-1-5.{zone}.evil.com", None, 5]
    assert W.clean_addresses(bad + good, me) == good
    assert W.clean_addresses("x", me) == []


def test_nothing_is_registered_until_the_service_does_links(world):
    a, _b = _linked(world)
    world.service.links.clear()
    world.service.features = ["device_codes"]
    a.welcome()
    assert world.service.links == {} and not a.client.server_links_available()


def test_the_certificate_is_checked_before_anything_is_sent(tmp_path):
    """a real https server: the right fingerprint gets the request through, a
    wrong one fails and the server never sees it."""
    import ssl
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from core.connect.acme import CertificateStore
    certs = CertificateStore(tmp_path)
    certs.ensure_local_certificate("ab" * 16)
    _, chain = certs.serving()
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(chain), str(certs.key_path))
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    srv.handle_error = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        args = ("127.0.0.1", srv.server_port, "127-0-0-1.x.connect.ssync.net")
        assert W._post(*args, certs.serving_fingerprint(), "/p", b"hi", {}, 5) == (200, b'{"ok": true}')
        with pytest.raises(Exception):  # noqa: B017 - urllib3's class is not the point
            W._post(*args, "00" * 32, "/p", b"secret", {}, 5)
        assert seen == [b"hi"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_sealed_reply_key_is_one_time():
    sent = []

    def post(url, json=None, timeout=None):  # noqa: A002
        sent.append(json)
        return Resp(429, {"error": {"code": "rate_limited", "retry_after_seconds": 7}})
    for _ in range(2):
        with pytest.raises(lookup.LookupFailed) as exc:
            lookup.find("https://x", "ab" * 32, post=post)
        assert (exc.value.code, exc.value.retry_after) == (lookup.RATE_LIMITED, 7)
    assert sent[0]["reply_key"] != sent[1]["reply_key"] and set(sent[0]) == {"code_hash", "reply_key"}
    assert len(b64url_decode(sent[0]["reply_key"])) == 32
