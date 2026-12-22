"""Soul City's pack for the TV apps (core/screensaver/roku_pack.py and the
/static/screensaver/roku/<file> route). The Docker image has the pack built in;
a source install has none and downloads the one CI built for its own source,
in the background at startup or on demand, checks every checksum, and
serves it from the same urls. Until then every file answers 503 with what's
happening. All hermetic: the release is a fake getter, the data folder a tmp."""

from __future__ import annotations

import hashlib
import io
import json
import os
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
    """a fake getter for the release; ``gate`` holds the zip back until set.
    like the real one it streams into ``to`` when given a file"""

    def __init__(self, assets: dict[str, bytes], gate: threading.Event | None = None):
        self.assets, self.gate, self.calls, self.streamed = assets, gate, [], []

    def __call__(self, url: str, to: Path | None = None) -> bytes | None:
        self.calls.append(url)
        if self.gate is not None and url.endswith(".zip"):
            assert self.gate.wait(10)
        if url not in self.assets:
            raise FileNotFoundError(url)
        if to is not None:
            self.streamed.append((url, Path(to)))
            Path(to).write_bytes(self.assets[url])
            return None
        return self.assets[url]


@pytest.fixture
def server(tmp_path, monkeypatch):
    """no bundled pack, a tmp data folder, this server's version V1, no network"""
    bundled = tmp_path / "bundled"
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "music_library.db"))
    monkeypatch.setattr(rp, "bundled_dir", lambda root=rp.ROOT: bundled)
    monkeypatch.setattr(rp, "current_version", lambda root=rp.ROOT: V1)

    def no_network(url, to=None):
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


def test_a_bundled_pack_of_this_version_is_served_as_is(server):
    _write_pack(server["bundled"], V1)
    folder, state = rp.locate("city.json")
    assert folder == server["bundled"] and state["status"] == "ready"


def test_a_bundled_pack_of_another_version_gives_way_to_the_download(server, monkeypatch):
    # a pack baked by hand on a source install, then the city changed
    _write_pack(server["bundled"], V2)
    gate = threading.Event()
    fake = Release(_release(V1), gate)
    monkeypatch.setattr(rp, "_http_get", fake)
    folder, state = rp.locate("city.json")
    # the old one keeps the tv busy meanwhile
    assert folder == server["bundled"] and state["status"] == "updating"
    gate.set()
    _wait_idle()
    folder, state = rp.locate("city.json")
    assert folder == server["data"] and state == {"status": "ready", "source": "downloaded"}
    assert rp.read_manifest(folder)["version"] == V1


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
    # the zip went to a file in the data folder, never memory, and is gone
    assert [u for u, _ in fake.streamed] == [rp.asset_urls(V1)[0]]
    assert all(to.parent == server["data"].parent for _, to in fake.streamed)
    assert not list(server["data"].parent.glob(".roku-pack-*"))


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


def test_a_pack_whose_own_manifest_disagrees_is_refused_and_not_fetched_again(server, monkeypatch):
    # every checksum holds, but the zip's pack.json names another version:
    # installed, the route would see a stale pack and download again forever
    files = _files(V1)
    zip_url, man_url = rp.asset_urls(V1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, data in files.items():
            zf.writestr(rel, data)
        zf.writestr(rp.MANIFEST, json.dumps(_manifest(V2, files)))
    blob = buf.getvalue()
    release = dict(_manifest(V1, files), zip={"name": rp.ZIP_ASSET, "sha256": hashlib.sha256(blob).hexdigest()})
    fake = Release({zip_url: blob, man_url: json.dumps(release).encode()})
    monkeypatch.setattr(rp, "_http_get", fake)
    rp.locate("city.json")
    _wait_idle()
    folder, state = rp.locate("city.json")
    assert folder is None and state["status"] == "failed" and "disagrees" in state["error"]
    assert not server["data"].exists()
    _wait_idle()
    assert sum(u.endswith(".zip") for u in fake.calls) == 1


def test_leftovers_of_a_cut_off_install_are_swept(server, monkeypatch):
    parent = server["data"].parent
    parent.mkdir(parents=True)
    stale_dir, stale_zip = parent / ".roku-pack-abc", parent / ".roku-pack-abc.zip"
    old = server["data"].with_name("screensaver-roku.old")
    fresh = parent / ".roku-pack-new"
    for d in (stale_dir, old, fresh):
        d.mkdir()
        (d / "city.json").write_text("{}")
    stale_zip.write_bytes(b"zip")
    hours_ago = time.time() - 2 * rp.STALE_AFTER_S
    for path in (stale_dir, stale_zip, old):
        os.utime(path, (hours_ago, hours_ago))
    monkeypatch.setattr(rp, "_http_get", Release(_release(V1)))
    rp.locate("city.json")
    _wait_idle()
    assert not stale_dir.exists() and not stale_zip.exists() and not old.exists()
    # one that may still be in use stays
    assert fresh.exists()


def test_a_failed_swap_puts_the_old_pack_back(server, monkeypatch):
    _write_pack(server["data"], V2)
    monkeypatch.setattr(rp, "_http_get", Release(_release(V1)))
    real = Path.rename

    def rename(self, target):
        if Path(target) == server["data"] and self.name.startswith(".roku-pack-"):
            raise OSError("disk full")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    rp.locate("city.json")
    _wait_idle()
    folder, state = rp.locate("city.json")
    # the old pack is back where it was, and still served
    assert folder == server["data"] and rp.read_manifest(folder)["version"] == V2
    assert not server["data"].with_name("screensaver-roku.old").exists()
    with rp._lock:
        assert rp._state["status"] == "failed" and "disk full" in rp._state["error"]


def test_the_version_is_hashed_once_and_again_when_the_city_changes(tmp_path, monkeypatch):
    _inputs(tmp_path)
    rp._reset_for_tests()
    calls = []
    real = rp.source_fingerprint

    def counted(root=rp.ROOT):
        calls.append(root)
        time.sleep(0.05)  # long enough for the threads to pile up
        return real(root)

    monkeypatch.setattr(rp, "source_fingerprint", counted)
    out = []
    threads = [threading.Thread(target=lambda: out.append(rp.current_version(tmp_path))) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(out)) == 1 and len(calls) == 1
    assert rp.current_version(tmp_path) == out[0] and len(calls) == 1
    art = tmp_path / rp.ART / "a.png"
    art.write_bytes(b"png, repainted and longer")
    assert rp.current_version(tmp_path) != out[0] and len(calls) == 2
    rp._reset_for_tests()


def test_the_manifest_is_read_again_only_when_it_changes(tmp_path, monkeypatch):
    rp._reset_for_tests()
    _write_pack(tmp_path, V1)
    reads = []
    real = Path.read_text

    def counted(self, *a, **k):
        if self.name == rp.MANIFEST:
            reads.append(self)
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", counted)
    assert rp.read_manifest(tmp_path)["version"] == V1
    assert rp.read_manifest(tmp_path)["version"] == V1
    assert len(reads) == 1
    _write_pack(tmp_path, V2 + "-longer")
    assert rp.read_manifest(tmp_path)["version"] == V2 + "-longer"
    assert len(reads) == 2
    rp._reset_for_tests()


def test_city_json_says_its_format():
    # the apps compare it with the format they read and say which side to update
    assert isinstance(rp.PACK_FORMAT, int) and rp.PACK_FORMAT >= 1
    src = (rp.ROOT / "scripts/screensaver_pack/pack.py").read_text(encoding="utf-8")
    assert "'format': rp.PACK_FORMAT" in src


def test_a_release_for_another_version_is_refused(server, monkeypatch):
    assets = _release(V2)
    zip_url, man_url = rp.asset_urls(V1)
    v2_zip, v2_man = rp.asset_urls(V2)
    monkeypatch.setattr(rp, "_http_get", Release({zip_url: assets[v2_zip], man_url: assets[v2_man]}))
    rp.locate("city.json")
    _wait_idle()
    _folder, state = rp.locate("city.json")
    assert state["status"] == "failed" and "another version" in state["error"]


def _inputs(root: Path) -> Path:
    art = root / rp.ART
    art.mkdir(parents=True)
    (art / "journey.json").write_text(json.dumps({"art": ["a.png"]}))
    (art / "manifest.json").write_text("{}\n")
    (art / "a.png").write_bytes(b"png")
    for p in rp.PROPS:
        (art / p).write_bytes(b"prop")
    for rel in rp.CODE_FILES:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"code\n")
    return art


def test_the_version_follows_the_city_and_ignores_line_endings(tmp_path):
    art = _inputs(tmp_path)
    v = rp.source_fingerprint(tmp_path)
    (tmp_path / rp.CODE_FILES[0]).write_bytes(b"code\r\n")
    assert rp.source_fingerprint(tmp_path) == v
    (art / "a.png").write_bytes(b"png, repainted")
    assert rp.source_fingerprint(tmp_path) != v


def test_seasonal_repaints_refresh_the_pack(tmp_path):
    art = _inputs(tmp_path)
    old = rp.source_fingerprint(tmp_path)
    (art / "fest-winter.png").write_bytes(b"winter")
    winter = rp.source_fingerprint(tmp_path)
    assert winter != old
    (art / "fest-winter.png").write_bytes(b"new winter")
    assert rp.source_fingerprint(tmp_path) != winter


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
    _write_pack(server["bundled"], V1)
    res = _get("/static/screensaver/roku/fhd/tiles/world-night-00.png", token, remote)
    assert res.status_code == 200 and res.data == _files(V1)["fhd/tiles/world-night-00.png"]
    res.close()
    index = _get("/static/screensaver/roku/city.json", token, remote)
    assert index.status_code == 200 and index.get_json()["version"] == V1
    # the index changes with the pack: always revalidated
    assert index.headers.get("Cache-Control") == "no-cache"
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
    _write_pack(server["bundled"], V1)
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


# ── ?v=: art of one pack never lands in another pack's index ──────────────

TILE = "/static/screensaver/roku/fhd/tiles/world-night-00.png"


def test_art_asked_for_this_packs_version_is_served(server, token):
    _write_pack(server["bundled"], V1)
    res = _get(f"{TILE}?v={V1}", token)
    assert res.status_code == 200 and res.data == _files(V1)["fhd/tiles/world-night-00.png"]
    res.close()


@pytest.mark.parametrize("rel", ["fhd/tiles/world-night-00.png", "hd/tiles/world-night-00.png", "audio/city-pad.wav"])
def test_art_asked_for_another_packs_version_is_refused_with_the_current_one(server, token, rel):
    # the app kept the old city.json while the server's pack changed: drawing
    # this pack's tile in the old index's box is the bug (stretched, 78 px off)
    _write_pack(server["bundled"], V1)
    res = _get(f"/static/screensaver/roku/{rel}?v={V2}", token)
    assert res.status_code == 409
    assert res.get_json() == {"status": "stale", "version": V1}
    assert res.headers["Cache-Control"] == "no-store"


def test_a_pack_being_replaced_answers_with_the_version_it_serves(server, token, monkeypatch):
    # the download of V1 is held back: the old V2 pack keeps being served,
    # so V2 art is still right and V1 art isn't here yet
    _write_pack(server["data"], V2)
    gate = threading.Event()
    monkeypatch.setattr(rp, "_http_get", Release(_release(V1), gate))
    res = _get(f"{TILE}?v={V2}", token)
    assert res.status_code == 200 and res.data == _files(V2)["fhd/tiles/world-night-00.png"]
    res.close()
    res = _get(f"{TILE}?v={V1}", token)
    assert res.status_code == 409 and res.get_json()["version"] == V2
    # and once the new pack is in, the old version is the stale one
    gate.set()
    _wait_idle()
    res = _get(f"{TILE}?v={V2}", token)
    assert res.status_code == 409 and res.get_json()["version"] == V1
    res = _get(f"{TILE}?v={V1}", token)
    assert res.status_code == 200 and res.data == _files(V1)["fhd/tiles/world-night-00.png"]
    res.close()


def test_art_asked_without_a_version_is_served_as_before(server, token):
    # older apps send no v
    _write_pack(server["bundled"], V1)
    res = _get(TILE, token)
    assert res.status_code == 200 and res.data == _files(V1)["fhd/tiles/world-night-00.png"]
    res.close()


def test_the_index_is_never_refused_for_a_version(server, token):
    _write_pack(server["bundled"], V1)
    res = _get(f"/static/screensaver/roku/city.json?v={V2}", token)
    assert res.status_code == 200 and res.get_json()["version"] == V1
    res.close()


def test_startup_retries_after_ci_publishes_without_another_request(server, monkeypatch, caplog):
    _write_pack(server["data"], V2)
    fake = Release({})
    monkeypatch.setattr(rp, "_http_get", fake)
    pauses = []

    def publish(delay):
        assert not pauses, "expected just one retry"
        pauses.append(delay)
        assert rp.read_manifest(server["data"])["version"] == V2
        rp._state["failed_at"] -= delay
        fake.assets.update(_release(V1))

    with caplog.at_level("INFO", logger="soulsync"):
        rp.refresh_until_ready(pause=publish)
    assert pauses == [rp.RETRY_AFTER_S]
    assert rp.read_manifest(server["data"])["version"] == V1
    assert f"requested={V1} serving={V2}" in caplog.text
    assert "unavailable" in caplog.text
    assert f"{V1} ready" in caplog.text


def test_missing_release_does_not_block_a_different_version(server, monkeypatch):
    fake = Release(_release(V2))
    monkeypatch.setattr(rp, "_http_get", fake)
    rp.locate("city.json", version=V1)
    _wait_idle()
    rp.locate("city.json", version=V2)
    _wait_idle()
    assert rp.read_manifest(server["data"])["version"] == V2


def test_a_scripts_volume_from_an_older_image_doesnt_hide_the_pack_scripts_2890(tmp_path):
    """#2890: /app/scripts is a docker volume; one made by an older image
    had no screensaver_pack, and every pack check failed. the image's own
    copy is read instead, and the version is the same"""
    import shutil
    _inputs(tmp_path)
    v = rp.source_fingerprint(tmp_path)
    shipped = tmp_path / rp.IMAGE_PACK_SCRIPTS
    shutil.copytree(tmp_path / rp.PACK_SCRIPTS, shipped)
    shutil.rmtree(tmp_path / rp.PACK_SCRIPTS)
    assert rp.source_fingerprint(tmp_path) == v
    assert rp._inputs_stamp(tmp_path)


def test_the_image_copies_the_pack_scripts_outside_the_scripts_volume_2890():
    dockerfile = (rp.ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert f"scripts/screensaver_pack/ /app/{rp.IMAGE_PACK_SCRIPTS}" in dockerfile
    assert '"/app/scripts"' in dockerfile  # the user scripts volume stays


# ── the light masks ───────────────────────────────────────────────────


def _pack_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("city_pack_script", rp.ROOT / "scripts" / "screensaver_pack" / "pack.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _mask(size, lights):
    from PIL import Image

    img = Image.new("RGBA", size, (0, 0, 0, 0))
    for box in lights:
        img.paste((255, 220, 150, 200), box)
    return img


def test_a_light_mask_gets_its_lit_part_and_where_it_sits(tmp_path):
    from PIL import Image

    pack = _pack_script()
    mask = _mask((360, 360), [(100, 200, 131, 214), (220, 240, 221, 241)])
    (tmp_path / "bake" / "raw").mkdir(parents=True)
    mask.save(tmp_path / "bake" / "raw" / "emit-world-night-3-0.png")
    out = pack.pack_actors(tmp_path / "bake", tmp_path / "out", {"emit-world-night-3-0": {"ax": 0, "ay": 0}})
    sprite = out["emit-world-night-3-0"]
    # an app that doesn't know the lit part still finds the whole mask where it was
    assert (sprite["file"], sprite["w"], sprite["h"]) == ("sprites/emit-world-night-3-0.png", 360, 360)
    assert Image.open(tmp_path / "out" / "fhd" / sprite["file"]).size == (360, 360)

    lit = sprite["lit"]
    assert lit["w"] * lit["h"] < 0.06, "it covers little more than the light"
    # put back where it says, it is the mask again
    whole = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    whole.paste(Image.open(tmp_path / "out" / "fhd" / lit["file"]), (round(lit["x"] * 360), round(lit["y"] * 360)))
    assert whole.tobytes() == mask.tobytes()
    # and the 2/3 copy is the same place in whole pixels
    small = Image.open(tmp_path / "out" / "hd" / lit["file"])
    assert small.size == (round(lit["w"] * 240), round(lit["h"] * 240))
    assert abs(lit["x"] * 240 - round(lit["x"] * 240)) < 0.01


def test_light_at_the_edge_of_a_mask_stays_inside_it(tmp_path):
    pack = _pack_script()
    lit = pack.lit_part(_mask((425, 142), [(0, 0, 9, 9), (416, 133, 425, 142)]), "emit-towers-0", tmp_path)
    assert (lit["x"], lit["y"], lit["w"], lit["h"]) == (0, 0, 1, 1)


def test_a_mask_with_no_light_says_there_is_nothing_to_draw(tmp_path):
    pack = _pack_script()
    assert pack.lit_part(_mask((360, 360), []), "emit-world-night-4-1", tmp_path) == {"w": 0, "h": 0}
    assert not (tmp_path / "fhd").exists()


def test_the_moving_lights_keep_their_one_file(tmp_path):
    pack = _pack_script()
    (tmp_path / "raw").mkdir()
    _mask((24, 24), [(8, 8, 16, 16)]).save(tmp_path / "raw" / "emit-motion-gold.png")
    out = pack.pack_actors(tmp_path, tmp_path / "out", {"emit-motion-gold": {"ax": 0, "ay": 0}})
    assert "lit" not in out["emit-motion-gold"]
