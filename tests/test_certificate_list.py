"""the certificate list is handed over from memory: the same certificates, the
same refusals, a tenth of the time."""

import datetime
import http.server
import ssl
import threading
from pathlib import Path

import certifi
import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from utils import certificate_list as C

THEIRS = C._theirs


@pytest.fixture(autouse=True)
def installed(monkeypatch):
    monkeypatch.setattr(C, "_read", {})
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", C._load_verify_locations)


@pytest.fixture
def asked(monkeypatch):
    """how openssl was asked: "file" or "memory\""""
    ways = []

    def theirs(self, cafile=None, capath=None, cadata=None):
        ways.append("memory" if cadata is not None else "file")
        return THEIRS(self, cafile, capath, cadata)

    monkeypatch.setattr(C, "_theirs", theirs)
    return ways


def _context():
    return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _certificate(name):
    key = ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256()))
    return key, cert.public_bytes(serialization.Encoding.PEM)


@pytest.fixture(scope="module")
def many():
    return [_certificate(f"ca {n}")[1] for n in range(C._MANY)]


def test_the_same_certificates_as_from_the_file(asked):
    one, other = _context(), _context()
    one.load_verify_locations(certifi.where())
    THEIRS(other, certifi.where())
    assert asked == ["memory"]
    assert sorted(one.get_ca_certs(True)) == sorted(other.get_ca_certs(True)) and len(one.get_ca_certs()) > 100
    # requests makes its contexts of this class
    from urllib3.util.ssl_ import create_urllib3_context
    create_urllib3_context().load_verify_locations(cafile=certifi.where())
    assert asked == ["memory"] * 2


def test_the_file_is_read_once_and_again_when_it_changed(tmp_path, many, asked, monkeypatch):
    bundle = tmp_path / "list.pem"
    bundle.write_bytes(b"# a comment\n".join(many))
    reads = []
    real = open
    monkeypatch.setattr(C, "open", lambda *a: (reads.append(a[0]), real(*a))[1], raising=False)
    for _ in range(3):
        ctx = _context()
        ctx.load_verify_locations(str(bundle))
        assert len(ctx.get_ca_certs()) == len(many)
    assert len(reads) == 1
    bundle.write_bytes(b"\n".join([*many, _certificate("one more")[1]]))
    ctx = _context()
    ctx.load_verify_locations(bundle)
    assert len(ctx.get_ca_certs()) == len(many) + 1 and len(reads) == 2
    assert asked == ["memory"] * 4


@pytest.mark.parametrize("what", ["a short list", "something else in it"])
def test_anything_unusual_goes_the_usual_way(tmp_path, many, asked, what):
    bundle = tmp_path / "list.pem"
    key = _certificate("x")[0].private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption())
    bundle.write_bytes(many[0] if what == "a short list" else b"\n".join([*many, key]))
    ctx = _context()
    ctx.load_verify_locations(str(bundle))
    assert asked == ["file"] and ctx.get_ca_certs()


def test_what_was_an_error_still_is(tmp_path, many):
    with pytest.raises(FileNotFoundError):
        _context().load_verify_locations(str(tmp_path / "nowhere.pem"))
    (tmp_path / "empty.pem").write_bytes(b"")
    with pytest.raises(ssl.SSLError):
        _context().load_verify_locations(str(tmp_path / "empty.pem"))
    with pytest.raises(TypeError):
        _context().load_verify_locations()
    broken = tmp_path / "broken.pem"
    broken.write_bytes(b"\n".join(many).replace(b"\nMII", b"\nAAA"))
    with pytest.raises(ssl.SSLError):
        _context().load_verify_locations(str(broken))


def test_a_folder_or_text_is_handed_on_as_it_is(tmp_path, many, asked):
    _context().load_verify_locations(capath=str(tmp_path))
    _context().load_verify_locations(cadata=many[0].decode())
    assert asked == ["file", "memory"]


def test_a_stranger_is_still_refused(tmp_path, many, asked):
    """a real server, a real call: known by the list, or not"""
    key, pem = _certificate("ours")
    own = tmp_path / "server.pem"
    own.write_bytes(pem + key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))

    class Hello(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"hi")

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hello)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(own)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"https://localhost:{server.server_address[1]}/"
    try:
        known, unknown = tmp_path / "known.pem", tmp_path / "unknown.pem"
        known.write_bytes(b"\n".join([*many, pem]))
        unknown.write_bytes(b"\n".join([*many, _certificate("ours")[1]]))
        assert requests.get(url, verify=str(known), timeout=10).text == "hi"
        for wrong in (str(unknown), True):
            with pytest.raises(requests.exceptions.SSLError):
                requests.get(url, verify=wrong, timeout=10)
        assert set(asked) == {"memory"}
    finally:
        server.shutdown()
        server.server_close()


def test_the_server_starts_with_it():
    text = (Path(__file__).resolve().parents[1] / "web_server.py").read_text(encoding="utf-8")
    assert text.index("_keep_certificate_list()") < text.index("from flask import")
