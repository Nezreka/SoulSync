"""Soul City's pack for the TV apps (core/screensaver/roku_pack.py and the
/static/screensaver/roku/<file> route). The Docker image has the pack built in;
a source install has none and downloads the one CI built for its own source,
in the background, the first time an app asks, checks every checksum, and
serves it from the same urls. Until then every file answers 503 with what's
happening. All hermetic: the release is a fake getter, the data folder a tmp."""

from __future__ import annotations

import hashlib
import io
import json
import threading
import time
import zipfile
from pathlib import Path

import pytest

from core.screensaver import roku_pack as rp

V1, V2 = "1111111111111111", "2222222222222222"


def _files(tag: str) -> dict[str, bytes]:
    return {
        "city.json": json.dumps({"version": tag, "layers": [], "sprites": {}}).encode(),
        "fhd/tiles/world-night-00.png": b"\x89PNG fhd " + tag.encode(),
        "hd/tiles/world-night-00.png": b"\x89PNG hd " + tag.encode(),
        "audio/city-pad.wav": b"RIFF " + tag.encode(),
    }


def _manifest(version: str, files: dict[str, bytes]) -> dict:
    return {
        "version": version,
        "files": {k: {"sha256": hashlib.sha256(v).hexdigest(), "size": len(v)} for k, v in files.items()},
    }


def _write_pack(folder: Path, version: str) -> None:
    files = _files(version)
    for rel, data in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_bytes(data)
    (folder / rp.MANIFEST).write_text(json.dumps(_manifest(version, files)))


def _release(version: str, *, files=None, extra=None, zip_sha=None) -> dict[str, bytes]:
    """the two release assets, as the workflow publishes them"""
    files = files or _files(version)
    man = _manifest(version, files)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, data in {**files, **(extra or {})}.items():
            zf.writestr(rel, data)
        zf.writestr(rp.MANIFEST, json.dumps(man))
    blob = buf.getvalue()
    release = dict(man, zip={"name": rp.ZIP_ASSET, "sha256": zip_sha or hashlib.sha256(blob).hexdigest()})
    zip_url, man_url = rp.asset_urls(version)
    return {zip_url: blob, man_url: json.dumps(release).encode()}


class Release:
    """a fake getter for the release; ``gate`` holds the zip back until set"""

    def __init__(self, assets: dict[str, bytes], gate: threading.Event | None = None):
        self.assets, self.gate, self.calls = assets, gate, []

    def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        if self.gate is not None and url.endswith(".zip"):
            assert self.gate.wait(10)
        if url not in self.assets:
            raise FileNotFoundError(url)
        return self.assets[url]


@pytest.fixture
def server(tmp_path, monkeypatch):
    """no bundled pack, a tmp data folder, this server's version V1, no network"""
    bundled = tmp_path / "bundled"
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "music_library.db"))
    monkeypatch.setattr(rp, "bundled_dir", lambda root=rp.ROOT: bundled)
    monkeypatch.setattr(rp, "current_version", lambda root=rp.ROOT: V1)

    def no_network(url):
        raise AssertionError(f"no network in tests: {url}")

    monkeypatch.setattr(rp, "_http_get", no_network)
    rp._reset_for_tests()
    yield {"bundled": bundled, "data": tmp_path / "data" / "screensaver-roku"}
    rp._reset_for_tests()


def _wait_idle():
    with rp._lock:
        t = rp._state["thread"]
    if t is not None:
        t.join(timeout=10)
        assert not t.is_alive()


# ── the module ────────────────────────────────────────────────────────────


def test_a_bundled_pack_is_served_as_is(server):
    _write_pack(server["bundled"], "docker")
    folder, state = rp.locate("city.json")
    assert folder == server["bundled"] and state["status"] == "ready"


def test_no_pack_downloads_in_the_background_and_then_serves_it(server, monkeypatch):
    gate = threading.Event()
    fake = Release(_release(V1), gate)
    monkeypatch.setattr(rp, "_http_get", fake)
    started = time.monotonic()
    folder, state = rp.locate("city.json")
    # the request never waits for the download
    assert time.monotonic() - started < 1
    assert folder is None and state["status"] == "downloading"
    # a second request doesn't start a second download
    rp.locate("city.json")
    gate.set()
    _wait_idle()
    assert sum(u.endswith(".zip") for u in fake.calls) == 1
    folder, state = rp.locate("fhd/tiles/world-night-00.png")
    assert folder == server["data"] and state["status"] == "ready"
    assert (folder / "fhd/tiles/world-night-00.png").read_bytes() == _files(V1)["fhd/tiles/world-night-00.png"]
    assert rp.read_manifest(folder)["version"] == V1


def test_a_zip_that_fails_its_checksum_is_not_installed(server, monkeypatch):
    monkeypatch.setattr(rp, "_http_get", Release(_release(V1, zip_sha="0" * 64)))
    rp.locate("city.json")
    _wait_idle()
    folder, state = rp.locate("city.json")
    assert folder is None and state["status"] == "failed"
    assert "checksum" in state["error"]
    assert not server["data"].exists()


def test_a_file_that_fails_its_checksum_is_not_installed(server, monkeypatch):
    files = _files(V1)
    assets = _release(V1, files=files)
    # the zip carries other bytes than the manifest promised for one file
    zip_url, man_url = rp.asset_urls(V1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, data in files.items():
            zf.writestr(rel, data if not rel.startswith("hd/") else b"tampered")
        zf.writestr(rp.MANIFEST, "{}")
    blob = buf.getvalue()
    release = json.loads(assets[man_url])
    release["zip"]["sha256"] = hashlib.sha256(blob).hexdigest()
    monkeypatch.setattr(rp, "_http_get", Release({zip_url: blob, man_url: json.dumps(release).encode()}))
    rp.locate("city.json")
    _wait_idle()
    folder, state = rp.locate("city.json")
    assert folder is None and state["status"] == "failed"
    assert "hd/tiles/world-night-00.png" in state["error"]
    assert not server["data"].exists()


def test_a_zip_with_a_path_outside_the_pack_is_refused(server, monkeypatch):
    # listed in its own manifest too, so only the name check stands in the way
    files = dict(_files(V1), **{"../escape.txt": b"x"})
    assets = _release(V1, files=files)
    monkeypatch.setattr(rp, "_http_get", Release(assets))
    rp.locate("city.json")
    _wait_idle()
    _folder, state = rp.locate("city.json")
    assert state["status"] == "failed"
    assert not (server["data"].parent / "escape.txt").exists()


def test_a_failed_download_waits_before_trying_again(server, monkeypatch):
    fake = Release({})  # no release for this version (yet)
    monkeypatch.setattr(rp, "_http_get", fake)
    rp.locate("city.json")
    _wait_idle()
    rp.locate("city.json")
    _wait_idle()
    assert len(fake.calls) == 1
    monkeypatch.setattr(rp, "RETRY_AFTER_S", 0)
    rp.locate("city.json")
    _wait_idle()
    assert len(fake.calls) == 2


def test_a_new_version_replaces_the_old_while_the_old_keeps_serving(server, monkeypatch):
    _write_pack(server["data"], V2)  # what an older server downloaded
    gate = threading.Event()
    monkeypatch.setattr(rp, "_http_get", Release(_release(V1), gate))
    folder, state = rp.locate("city.json")
    assert folder == server["data"] and state["status"] == "updating"
    assert rp.read_manifest(folder)["version"] == V2
    gate.set()
    _wait_idle()
    folder, state = rp.locate("city.json")
    assert state["status"] == "ready" and rp.read_manifest(folder)["version"] == V1
    assert not server["data"].with_name("screensaver-roku.old").exists()


def test_a_release_for_another_version_is_refused(server, monkeypatch):
    assets = _release(V2)
    zip_url, man_url = rp.asset_urls(V1)
    v2_zip, v2_man = rp.asset_urls(V2)
    monkeypatch.setattr(rp, "_http_get", Release({zip_url: assets[v2_zip], man_url: assets[v2_man]}))
    rp.locate("city.json")
    _wait_idle()
    _folder, state = rp.locate("city.json")
    assert state["status"] == "failed" and "another version" in state["error"]


def test_the_version_follows_the_city_and_ignores_line_endings(tmp_path):
    art = tmp_path / rp.ART
    art.mkdir(parents=True)
    (art / "journey.json").write_text(json.dumps({"art": ["a.png"]}))
    (art / "manifest.json").write_text("{}\n")
    (art / "a.png").write_bytes(b"png")
    for p in rp.PROPS:
        (art / p).write_bytes(b"prop")
    for rel in rp.CODE_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"code\n")
    v = rp.source_fingerprint(tmp_path)
    (tmp_path / rp.CODE_FILES[0]).write_bytes(b"code\r\n")
    assert rp.source_fingerprint(tmp_path) == v
    (art / "a.png").write_bytes(b"png, repainted")
    assert rp.source_fingerprint(tmp_path) != v


def test_the_version_covers_the_real_inputs():
    # every file the bake reads is on the list (a renamed input fails here)
    v = rp.source_fingerprint()
    assert len(v) == 16 and int(v, 16) >= 0
    assert "webui/static/screensaver/towers.png" in rp.art_files()


# ── the route ─────────────────────────────────────────────────────────────

web_server = pytest.importorskip("web_server")

from core.connect import device_tokens as T  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.security.launch_lock import request_is_locked  # noqa: E402
from core.security.login_gate import login_request_is_blocked  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    T._reset_for_tests()
    db = web_server.get_database()
    raw, device_id = T.create(db, name="Roku", kind=T.KIND_MUSIC)
    assert T.pick_profile(db, device_id, 1)
    return raw


def _get(path, token, remote=False):
    c = web_server.app.test_client()
    # the roku sends its token as a bearer (rkArtAgent, ApiTask)
    return c.get(path, headers={"Authorization": f"Bearer {token}"}, environ_overrides=REMOTE if remote else None)


@pytest.mark.parametrize("remote", [False, True])
def test_a_paired_roku_loads_the_pack(server, token, remote):
    _write_pack(server["bundled"], "docker")
    res = _get("/static/screensaver/roku/fhd/tiles/world-night-00.png", token, remote)
    assert res.status_code == 200 and res.data == _files("docker")["fhd/tiles/world-night-00.png"]
    res.close()
    index = _get("/static/screensaver/roku/city.json", token, remote)
    assert index.status_code == 200 and index.get_json()["version"] == "docker"
    # the index changes with the pack: never kept stale
    assert "max-age=0" in index.headers.get("Cache-Control", "") or "no-cache" in index.headers.get("Cache-Control", "")
    index.close()


def test_without_a_pack_the_route_says_so_and_starts_the_download(server, token, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(rp, "_http_get", Release(_release(V1), gate))
    res = _get("/static/screensaver/roku/city.json", token)
    assert res.status_code == 503
    assert res.get_json()["status"] == "downloading"
    assert res.headers["Retry-After"] == "30"
    gate.set()
    _wait_idle()
    res = _get("/static/screensaver/roku/city.json", token)
    assert res.status_code == 200 and res.get_json()["version"] == V1
    res.close()


def test_a_failed_download_is_said_in_words(server, token, monkeypatch):
    monkeypatch.setattr(rp, "_http_get", Release({}))
    _get("/static/screensaver/roku/city.json", token)
    _wait_idle()
    res = _get("/static/screensaver/roku/city.json", token)
    assert res.status_code == 503
    body = res.get_json()
    assert body["status"] == "failed" and "no Soul City pack for this version" in body["error"]


def test_a_file_outside_the_pack_is_not_served(server, token):
    _write_pack(server["bundled"], "docker")
    (server["bundled"].parent / "secret.txt").write_text("no")
    assert _get("/static/screensaver/roku/../secret.txt", token).status_code == 404
    assert _get("/static/screensaver/roku/missing.png", token).status_code == 404


def test_the_pack_is_open_behind_the_launch_pin_and_login():
    path = "/static/screensaver/roku/city.json"
    assert not request_is_locked(path, "GET", require_pin=True, pin_verified=False)
    assert not login_request_is_blocked(path, "GET", require_login=True, authenticated=False)


def test_the_rest_stays_closed_to_a_roku(token):
    assert _get("/static/style.css", token).status_code == 403
    assert _get("/api/profiles", token, remote=True).status_code == 403
