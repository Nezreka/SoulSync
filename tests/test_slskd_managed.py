"""the slskd SoulSync runs for the person ("Let SoulSync run it",
core/slskd_managed). network and processes are faked: nothing here talks to
github or starts a program.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import stat
import sys
import threading
import time
import zipfile

import pytest

from core.slskd_managed import conf, release, runner, setup

VERSION_A = "0.26.1"
VERSION_B = "0.26.2"


# ── fakes ──

class FakeConfig:
    REDACTED_SENTINEL = "__redacted_unchanged__"

    def __init__(self, data=None):
        self.data = {}
        self.saves = 0
        for k, v in (data or {}).items():
            self.set(k, v)

    def get(self, key, default=None):
        node = self.data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, key, value):
        parts = key.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
        self.saves += 1

    def clear_secret(self, key):
        if self.get(key) not in (None, ""):
            self.set(key, "")

    @contextlib.contextmanager
    def batch(self):
        yield self


def make_zip(version=VERSION_A, exe="slskd", extra=None, content=b"#!fake slskd\n"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo(exe)
        info.external_attr = (stat.S_IFREG | 0o644) << 16
        zf.writestr(info, content + version.encode())
        zf.writestr("wwwroot/index.html", "<html></html>")
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def release_json(version, suffix, blob, *, digest=True, url=None):
    name = f"slskd-{version}-{suffix}.zip"
    asset = {"name": name, "size": len(blob),
             "browser_download_url": url or f"https://github.com/slskd/slskd/releases/download/{version}/{name}"}
    if digest:
        asset["digest"] = "sha256:" + hashlib.sha256(blob).hexdigest()
    return {"tag_name": version, "prerelease": False, "draft": False, "assets": [asset],
            "html_url": f"https://github.com/slskd/slskd/releases/tag/{version}"}


class Resp:
    def __init__(self, status=200, body=None, blob=b""):
        self.status_code = status
        self._body = body
        self._blob = blob

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self._blob), 7):
            yield self._blob[i:i + 7]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class World:
    """github and the child's api"""

    def __init__(self, suffix):
        self.suffix = suffix
        self.releases = {}
        self.latest = None
        self.server = {"isConnected": True, "isLoggedIn": True, "state": "Connected, LoggedIn"}
        self.healthy = True
        self.healthy_versions = None   # None = every version answers
        self.running_version = None
        self.downloads = []
        self.uploads = []
        self.calls = []
        self.tamper = None
        self.child = None
        self.web_password = None
        self.obeys_shutdown = True

    def publish(self, version, blob=None):
        blob = blob or make_zip(version, exe=release.exe_name())
        self.releases[version] = blob
        self.latest = version
        return blob

    def session(self):
        world = self

        class S:
            def get(self, url, timeout=None, headers=None, stream=False):
                world.calls.append(("GET", url))
                if url == release.LATEST_URL:
                    blob = world.releases[world.latest]
                    return Resp(200, release_json(world.latest, world.suffix, blob))
                for v, blob in world.releases.items():
                    if url.endswith(f"slskd-{v}-{world.suffix}.zip"):
                        return Resp(200, blob=world.tamper(blob) if world.tamper else blob)
                return Resp(404)

            def request(self, method, url, headers=None, timeout=None, json=None):
                world.calls.append((method, url, (headers or {}).get("X-API-Key")))
                if method == "POST" and url.endswith("/api/v0/session"):
                    ok = json == {"username": "slskd", "password": world.web_password}
                    return Resp(200, {"token": "JWT"}) if ok else Resp(401, {})
                ok = world.healthy and (world.healthy_versions is None
                                        or world.running_version in world.healthy_versions)
                if url.endswith("/api/v0/server"):
                    return Resp(200, world.server) if ok else Resp(0)
                if url.endswith("/transfers/downloads"):
                    return Resp(200, world.downloads)
                if url.endswith("/transfers/uploads"):
                    return Resp(200, world.uploads)
                if method == "DELETE" and url.endswith("/api/v0/application"):
                    if (headers or {}).get("Authorization") != "Bearer JWT":
                        return Resp(401)
                    if world.child and world.obeys_shutdown:
                        world.child.exit(0)
                    return Resp(204)
                return Resp(404)

        return S()


class FakeChild:
    _next_pid = 4000

    def __init__(self, args, env):
        FakeChild._next_pid += 1
        self.pid = FakeChild._next_pid
        self.args = args
        self.env = env
        self.rc = None
        self.stdout = io.BytesIO(b"")
        self.terminated = self.killed = False

    def poll(self):
        return self.rc

    def wait(self, timeout=None):
        if self.rc is None:
            raise TimeoutError
        return self.rc

    def exit(self, rc):
        self.rc = rc

    def terminate(self):
        self.terminated = True
        self.rc = -15

    def kill(self):
        self.killed = True
        self.rc = -9


@pytest.fixture
def world():
    return World(release.asset_suffix())


@pytest.fixture
def env(tmp_path, world, monkeypatch):
    """a managed slskd with fake github, fake children and a clock that moves
    one second per wait"""
    clock = {"t": 1_000_000.0}
    children = []

    def popen(args, **kw):
        child = FakeChild(args, kw.get("env"))
        world.running_version = os.path.basename(os.path.dirname(args[0]))
        world.child = child
        children.append(child)
        return child

    world.child = None
    downloads = tmp_path / "downloads"
    cfg = FakeConfig({"soulseek.slskd_url": "http://192.168.1.5:5030",
                      "soulseek.api_key": "MY-OWN-SLSKD-KEY",
                      "soulseek.download_path": str(downloads)})
    reloads = []
    inst = runner.ManagedSlskd(cfg, root=str(tmp_path / "data" / "slskd"),
                               session_factory=world.session, popen=popen,
                               now=lambda: clock["t"],
                               on_connection_change=lambda: reloads.append(1),
                               download_path=lambda: str(downloads))

    def fake_wait(self, seconds):
        clock["t"] += max(1.0, seconds)
    monkeypatch.setattr(runner.ManagedSlskd, "_wait", fake_wait)
    monkeypatch.setattr(runner, "_wait_exit", lambda child, s: child.poll() is not None)
    monkeypatch.setattr(conf, "port_free", lambda port, host=conf.LOOPBACK: True)
    ns = type("Env", (), {})()
    ns.inst, ns.cfg, ns.clock, ns.children, ns.reloads, ns.downloads = inst, cfg, clock, children, reloads, downloads
    return ns


def turn_on(env, world, username="me", password="hunter2-secret"):
    """setup.enable without the thread: the loop's steps are driven by hand"""
    world.publish(VERSION_A)
    env.inst.start = lambda: setattr(env.inst, "_want", True)
    setup.enable(env.cfg, env.inst, username, password)
    env.inst._launch_current()


# ── what gets downloaded ──

@pytest.mark.parametrize("system,machine,musl,want", [
    ("Windows", "AMD64", None, "win-x64"),
    ("Windows", "ARM64", None, "win-arm64"),
    ("Linux", "x86_64", False, "linux-x64"),
    ("Linux", "x86_64", True, "linux-musl-x64"),
    ("Linux", "aarch64", False, "linux-arm64"),
    ("Linux", "armv7l", False, "linux-arm"),
    ("Darwin", "arm64", None, "osx-arm64"),
    ("Darwin", "x86_64", None, "osx-x64"),
])
def test_the_asset_is_the_one_for_this_os_and_cpu(system, machine, musl, want):
    assert release.asset_suffix(system, machine, musl) == want


@pytest.mark.parametrize("system,machine", [("Linux", "ppc64le"), ("Windows", "armv7l"), ("FreeBSD", "x86_64")])
def test_no_build_says_so(system, machine):
    with pytest.raises(release.Unsupported):
        release.asset_suffix(system, machine, False)


def test_an_asset_without_githubs_sha256_is_refused():
    blob = make_zip()
    with pytest.raises(release.VerifyError, match="no sha256"):
        release.pick_asset(release_json(VERSION_A, "linux-x64", blob, digest=False), "linux-x64")


def test_an_asset_served_from_anywhere_else_is_refused():
    blob = make_zip()
    data = release_json(VERSION_A, "linux-x64", blob, url="https://evil.example/slskd.zip")
    with pytest.raises(release.VerifyError, match="isn't served"):
        release.pick_asset(data, "linux-x64")


def test_a_test_build_and_an_odd_version_are_refused():
    blob = make_zip()
    data = release_json(VERSION_A, "linux-x64", blob)
    data["prerelease"] = True
    with pytest.raises(release.ReleaseError):
        release.pick_asset(data, "linux-x64")
    data = release_json("latest-nightly", "linux-x64", blob)
    with pytest.raises(release.ReleaseError, match="odd version"):
        release.pick_asset(data, "linux-x64")


def test_a_release_without_this_build_is_unsupported():
    blob = make_zip()
    with pytest.raises(release.Unsupported):
        release.pick_asset(release_json(VERSION_A, "linux-x64", blob), "win-x64")


def test_a_download_that_doesnt_match_githubs_sha256_is_thrown_away(tmp_path, world):
    blob = world.publish(VERSION_A)
    world.tamper = lambda b: b[:-1] + bytes([b[-1] ^ 1])
    rel = release.latest_release(world.session(), world.suffix)
    dest = tmp_path / "v" / rel["asset"]
    with pytest.raises(release.VerifyError, match="sha256"):
        release.download(world.session(), rel, str(dest))
    assert not dest.exists() and not (tmp_path / "v" / (rel["asset"] + ".part")).exists()
    world.tamper = None
    assert release.download(world.session(), rel, str(dest)) == hashlib.sha256(blob).hexdigest()


def test_a_download_bigger_or_shorter_than_github_says_is_thrown_away(tmp_path, world):
    world.publish(VERSION_A)
    rel = release.latest_release(world.session(), world.suffix)
    world.tamper = lambda b: b + b"x"
    with pytest.raises(release.VerifyError, match="bigger"):
        release.download(world.session(), rel, str(tmp_path / "a.zip"))
    world.tamper = lambda b: b[:-5]
    with pytest.raises(release.VerifyError, match="short"):
        release.download(world.session(), rel, str(tmp_path / "a.zip"))
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("bad", ["../evil", "/etc/evil", "C:/evil", "a/../../evil"])
def test_unpacking_refuses_paths_that_leave_the_folder(tmp_path, bad):
    z = tmp_path / "s.zip"
    z.write_bytes(make_zip(exe=release.exe_name(), extra={bad: "x"}))
    with pytest.raises(release.VerifyError, match="unsafe"):
        release.unpack(str(z), str(tmp_path / "out"))
    assert not (tmp_path / "out").exists() and not (tmp_path / "out.partial").exists()


def test_unpacking_refuses_links_and_a_zip_with_no_program(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
        zf.writestr(release.exe_name(), "x")
    (tmp_path / "l.zip").write_bytes(buf.getvalue())
    with pytest.raises(release.VerifyError, match="link"):
        release.unpack(str(tmp_path / "l.zip"), str(tmp_path / "out"))
    (tmp_path / "n.zip").write_bytes(make_zip(exe="not-slskd"))
    with pytest.raises(release.VerifyError, match="no slskd"):
        release.unpack(str(tmp_path / "n.zip"), str(tmp_path / "out"))
    assert not (tmp_path / "out").exists()


def test_install_records_what_was_checked_and_catches_a_changed_program(tmp_path, world):
    blob = world.publish(VERSION_A)
    rel = release.latest_release(world.session(), world.suffix)
    rec = release.install(world.session(), rel, str(tmp_path / "versions"))
    folder = tmp_path / "versions" / VERSION_A
    assert rec["zip_sha256"] == hashlib.sha256(blob).hexdigest()
    assert "github publishes" in rec["verified"]
    assert not any(n.endswith(".zip") for n in os.listdir(tmp_path / "versions"))
    exe = release.check_installed(str(folder), rec)
    if os.name != "nt":
        assert os.stat(exe).st_mode & stat.S_IXUSR
    with open(exe, "ab") as fh:
        fh.write(b"changed")
    with pytest.raises(release.VerifyError, match="changed on disk"):
        release.check_installed(str(folder), rec)


# ── its settings ──

def test_the_yml_listens_on_this_machine_only_and_holds_no_secret(tmp_path):
    yml = conf.render_yml(downloads=str(tmp_path / "d"), incomplete=str(tmp_path / "i"),
                          http_port=5999, listen_port=50300)
    assert 'ip_address: "127.0.0.1"' in yml
    assert "https:\n    disabled: true" in yml
    assert "directories: []" in yml          # nothing shared by default
    assert "remote_configuration: false" in yml
    assert "password" not in yml and "api_key" not in yml and "username" not in yml
    assert json.dumps(str(tmp_path / "d")) in yml


def test_the_page_is_opened_up_only_when_asked(tmp_path):
    yml = conf.render_yml(downloads="d", incomplete="i", http_port=1, listen_port=2, expose_web=True,
                          shares=[str(tmp_path)])
    assert 'ip_address: "0.0.0.0"' in yml
    assert json.dumps(str(tmp_path)) in yml


def test_the_secrets_go_in_the_childs_environment_only(tmp_path):
    env = conf.child_env(app_dir=str(tmp_path), username="me", password="pw-123456", api_key="K" * 43,
                         web_password="webpw-1234", http_port=5999, expose_web=False,
                         base={"PATH": "/bin", "SLSKD_NO_AUTH": "true", "SLSKD_SHARED_DIR": "/"})
    assert env["SLSKD_SLSK_PASSWORD"] == "pw-123456"
    assert env["SLSKD_API_KEY"].endswith("K" * 43)
    assert "cidr=127.0.0.1/32,::1/128" in env["SLSKD_API_KEY"]
    assert env["SLSKD_HTTP_IP_ADDRESS"] == "127.0.0.1"
    # whatever slskd setting the server itself was started with never reaches it
    assert "SLSKD_NO_AUTH" not in env and "SLSKD_SHARED_DIR" not in env
    assert env["TEMP"].startswith(str(tmp_path)) and env["DOTNET_BUNDLE_EXTRACT_BASE_DIR"].startswith(str(tmp_path))


# ── running it ──

def test_switching_on_installs_starts_and_points_soulsync_at_it(env, world):
    turn_on(env, world)
    inst, cfg = env.inst, env.cfg
    assert cfg.get("soulseek.run_mode") == "managed"
    assert inst.state == "running" and inst.version == VERSION_A
    port = cfg.get("soulseek.managed.http_port")
    assert cfg.get("soulseek.slskd_url") == f"http://127.0.0.1:{port}"
    key = cfg.get("soulseek.managed.api_key")
    assert len(key) >= 16 and cfg.get("soulseek.api_key") == key
    assert env.reloads, "the soulseek client reads the new address"
    # installed under the data folder, the console under it too
    assert os.path.isdir(os.path.join(inst.root, "versions", VERSION_A))
    child = env.children[0]
    assert child.args[0].startswith(os.path.join(inst.root, "versions"))
    assert child.env["SLSKD_SLSK_USERNAME"] == "me"
    assert child.env["SLSKD_SLSK_PASSWORD"] == "hunter2-secret"
    yml = open(os.path.join(inst.app_dir, "slskd.yml"), encoding="utf-8").read()
    assert "hunter2" not in yml and key not in yml
    assert json.dumps(str(env.downloads)) in yml
    assert inst.network["logged_in"] is True
    st = inst.status()
    assert st["version"] == VERSION_A and st["installed"] and st["sha256"]
    assert "hunter2" not in json.dumps(st) and key not in json.dumps(st)


def test_switching_off_gives_the_persons_own_slskd_back_exactly(env, world):
    turn_on(env, world)
    env.inst.stop = lambda final_state="stopped": None
    setup.disable(env.cfg, env.inst)
    assert env.cfg.get("soulseek.run_mode") == "self"
    assert env.cfg.get("soulseek.slskd_url") == "http://192.168.1.5:5030"
    assert env.cfg.get("soulseek.api_key") == "MY-OWN-SLSKD-KEY"
    assert not env.cfg.get("soulseek.managed.prev_api_key")


def test_switching_off_with_no_own_slskd_leaves_the_connection_empty(env, world):
    env.cfg.set("soulseek.slskd_url", "")
    env.cfg.set("soulseek.api_key", "")
    turn_on(env, world)
    env.inst.stop = lambda final_state="stopped": None
    setup.disable(env.cfg, env.inst)
    assert env.cfg.get("soulseek.slskd_url") == "" and env.cfg.get("soulseek.api_key") == ""


def test_a_login_is_needed_and_checked(env):
    with pytest.raises(setup.SetupError, match="username"):
        setup.enable(env.cfg, env.inst, "", "pw")
    with pytest.raises(setup.SetupError, match="password"):
        setup.enable(env.cfg, env.inst, "me", "")
    with pytest.raises(setup.SetupError):
        setup.enable(env.cfg, env.inst, "x" * 31, "pw")
    assert env.cfg.get("soulseek.run_mode") is None
    assert env.cfg.get("soulseek.slskd_url") == "http://192.168.1.5:5030"


def test_the_masked_password_round_tripped_keeps_the_saved_one(env, world):
    turn_on(env, world)
    env.inst.restart = lambda: None
    setup.set_account(env.cfg, env.inst, "me2", env.cfg.REDACTED_SENTINEL)
    assert env.cfg.get("soulseek.managed.password") == "hunter2-secret"
    assert env.cfg.get("soulseek.managed.username") == "me2"


def test_nothing_runs_when_the_person_runs_their_own(tmp_path, world):
    started = []
    cfg = FakeConfig({"soulseek.slskd_url": "http://localhost:5030"})
    inst = runner.ManagedSlskd(cfg, root=str(tmp_path), session_factory=world.session,
                               popen=lambda *a, **k: started.append(a))
    inst.start = lambda: started.append("start")
    runner.install_instance(inst)
    try:
        runner.boot(cfg)
        assert started == [] and inst.state == "off"
        assert cfg.get("soulseek.slskd_url") == "http://localhost:5030"
        assert not os.path.exists(os.path.join(str(tmp_path), "versions"))
    finally:
        runner.install_instance(None)


def test_stopped_by_hand_stays_stopped_over_a_server_restart(tmp_path, world):
    started = []
    cfg = FakeConfig({"soulseek.run_mode": "managed", "soulseek.managed.paused": True})
    inst = runner.ManagedSlskd(cfg, root=str(tmp_path), session_factory=world.session)
    inst.start = lambda: started.append("start")
    runner.install_instance(inst)
    try:
        runner.boot(cfg)
        assert started == [] and inst.state == "stopped"
        cfg.set("soulseek.managed.paused", False)
        runner.boot(cfg)
        assert started == ["start"]
    finally:
        runner.install_instance(None)


def test_the_console_is_kept_with_every_secret_blanked(env, world):
    turn_on(env, world)
    key = env.cfg.get("soulseek.managed.api_key")
    env.inst.take_line(f"\x1b[32m[INF]\x1b[0m logging in as me with hunter2-secret and {key}")
    tail = env.inst.log_tail(5)
    assert tail[-1] == "[INF] logging in as me with [hidden] and [hidden]"
    on_disk = open(env.inst.log_path, encoding="utf-8").read()
    assert "hunter2" not in on_disk and key not in on_disk


@pytest.mark.parametrize("line,code", [
    ("Login failed: The server rejected login attempt: INVALIDPASS", "bad_login"),
    ("Disconnected from the Soulseek server: you are banned", "banned"),
    ("Kicked from server: another client logged in", "kicked"),
    ("Failed to start listener: Address already in use", "port"),
    ("Failed to connect to server vps.slsknet.org:2271: Connection refused", "unreachable"),
])
def test_why_it_isnt_on_the_network(env, world, line, code):
    turn_on(env, world)
    env.inst.take_line(line)
    assert env.inst.network["why_code"] == code and env.inst.network["why"]


def test_another_slskd_on_this_machine_is_said_plainly_and_not_retried(env, world):
    """slskd runs one copy per login session (a named mutex): a slskd the
    person already runs keeps this one from starting (seen for real on
    windows). no restart loop, the reason in words."""
    world.healthy = False
    world.publish(VERSION_A)
    env.inst.start = lambda: setattr(env.inst, "_want", True)
    setup.enable(env.cfg, env.inst, "me", "pw")
    real_popen = env.inst._popen

    def popen(args, **kw):
        child = real_popen(args, **kw)
        child.stdout = io.BytesIO(b"[FTL] An instance of slskd is already running\n")
        child.exit(1)
        return child
    env.inst._popen = popen
    with pytest.raises(runner._Fatal, match="already running"):
        env.inst._launch_current()
    assert env.inst.network["why_code"] == "another_slskd"
    assert len(env.children) == 1 and env.inst.child is None


def test_another_slskd_found_after_a_crash_is_not_retried_either(env, world):
    turn_on(env, world)
    env.inst.take_line("[FTL] An instance of slskd is already running")
    with pytest.raises(runner._Fatal, match="already running"):
        env.inst._child_died(1)
    assert env.inst.retry_at is None


def test_a_crash_restarts_with_longer_and_longer_waits(env, world):
    turn_on(env, world)
    inst = env.inst
    waits = []
    for _ in range(4):
        inst.child.exit(1)
        inst._child_died(1)
        waits.append(round(inst.retry_at - env.clock["t"]))
        assert inst.state == "error" and "trying again" in inst.detail
        inst._launch_current()
        assert inst.state == "running"
    assert waits == [2, 5, 15, 30]
    assert inst.restarts == 4


def test_staying_up_ten_minutes_starts_the_waits_again(env, world):
    turn_on(env, world)
    inst = env.inst
    for _ in range(3):
        inst._child_died(1)
        inst._launch_current()
    assert inst.failures == 3
    env.clock["t"] += runner.STABLE_AFTER + 1
    inst._child_died(1)
    assert inst.failures == 1 and round(inst.retry_at - env.clock["t"]) == 2


def test_a_start_that_never_answers_stops_the_child_and_retries(env, world):
    world.healthy = False
    with pytest.raises(RuntimeError, match="didn't answer"):
        turn_on(env, world)
    assert env.children[0].poll() is not None
    assert env.inst.child is None


def test_a_bad_download_stops_trying_until_the_person_acts(env, world):
    world.publish(VERSION_A)
    world.tamper = lambda b: b[:-1] + bytes([b[-1] ^ 1])
    env.inst.start = lambda: setattr(env.inst, "_want", True)
    setup.enable(env.cfg, env.inst, "me", "pw")
    with pytest.raises(runner._Fatal, match="sha256"):
        env.inst._launch_current()
    assert env.children == []
    assert not os.path.exists(os.path.join(env.inst.root, "versions", VERSION_A))


def test_stopping_asks_slskd_first_then_terminates(env, world):
    turn_on(env, world)
    world.web_password = env.cfg.get("soulseek.managed.web_password")
    child = env.children[0]
    env.inst._stop_child()
    assert any(c[0] == "DELETE" and c[1].endswith("/api/v0/application") for c in world.calls)
    assert child.rc == 0 and not child.terminated
    # one that ignores the request is terminated
    env.inst._launch_current()
    child = env.children[-1]
    world.obeys_shutdown = False
    env.inst._stop_child()
    assert child.terminated and env.inst.child is None
    # and one that won't sign in is terminated as well
    env.inst._launch_current()
    child = env.children[-1]
    world.web_password = "something else"
    world.obeys_shutdown = True
    env.inst._stop_child()
    assert child.terminated


def test_the_server_stopping_stops_it_and_the_thread(tmp_path, world, monkeypatch):
    """the real thread, end to end with fakes"""
    world.publish(VERSION_A)
    children = []

    def popen(args, **kw):
        child = FakeChild(args, kw.get("env"))
        world.running_version = VERSION_A
        world.child = child
        children.append(child)
        return child

    monkeypatch.setattr(conf, "port_free", lambda port, host=conf.LOOPBACK: True)
    cfg = FakeConfig({"soulseek.download_path": str(tmp_path / "dl")})
    inst = runner.ManagedSlskd(cfg, root=str(tmp_path / "slskd"), session_factory=world.session,
                               popen=popen, download_path=lambda: str(tmp_path / "dl"))
    setup.enable(cfg, inst, "me", "pw")
    deadline = time.time() + 10
    while inst.state != "running" and time.time() < deadline:
        time.sleep(0.05)
    assert inst.state == "running"
    thread = inst._thread
    inst.shutdown(timeout=5)
    assert not thread.is_alive()
    assert children and all(c.poll() is not None for c in children)
    assert inst.child is None


def test_an_update_waits_for_downloads_then_switches(env, world):
    turn_on(env, world)
    world.publish(VERSION_B)
    world.downloads = [{"username": "u", "directories": [{"files": [{"state": "InProgress"}]}]}]
    env.inst.check_update()
    env.inst._maybe_update()
    assert env.inst.version == VERSION_A
    assert env.inst.update_info["waiting"] and "waiting for downloads" in env.inst.update_info["result"]
    world.downloads = [{"username": "u", "directories": [{"files": [{"state": "Completed, Succeeded"}]}]}]
    world.uploads = [{"username": "p", "directories": [{"files": [{"state": "InProgress"}]}]}]
    env.inst.check_update()
    env.inst._maybe_update()
    assert env.inst.version == VERSION_A, "an upload in flight waits too"
    world.uploads = []
    env.inst.check_update()
    env.inst._maybe_update()
    assert env.inst.version == VERSION_B and env.inst.state == "running"
    state = env.inst._read_state()
    assert state["current"] == VERSION_B and state["previous"] == VERSION_A
    assert "updated from" in env.inst.update_info["result"]
    assert env.children[0].poll() is not None


def test_a_new_version_that_wont_start_goes_back_and_is_skipped(env, world):
    turn_on(env, world)
    world.publish(VERSION_B)
    world.healthy_versions = {VERSION_A}
    env.inst.check_update()
    env.inst._maybe_update()
    assert env.inst.version == VERSION_A and env.inst.state == "running"
    assert world.running_version == VERSION_A
    state = env.inst._read_state()
    assert state["current"] == VERSION_A and VERSION_B in state["bad"]
    assert "went back" in env.inst.update_info["result"]
    # not tried again
    n = len(env.children)
    env.inst.check_update()
    env.inst._maybe_update()
    assert len(env.children) == n and "didn't start here before" in env.inst.update_info["result"]


def test_the_first_update_check_waits_a_few_minutes(env, world):
    """a server start with slskd already installed (a fresh install looks
    again a day later)"""
    turn_on(env, world)
    assert env.inst._next_check >= env.clock["t"] + runner.UPDATE_EVERY - 300
    env.inst._next_check = 0
    env.inst.healthy_since = None
    env.inst._health(force=True)
    world.publish(VERSION_B)
    env.inst._maybe_update()
    assert env.inst.version == VERSION_A
    env.clock["t"] += runner.FIRST_UPDATE_CHECK + 1
    env.inst._maybe_update()
    assert env.inst.version == VERSION_B


def test_no_auto_update_when_switched_off(env, world):
    turn_on(env, world)
    env.cfg.set("soulseek.managed.auto_update", False)
    world.publish(VERSION_B)
    env.inst._next_check = 0
    env.inst._maybe_update()
    assert env.inst.version == VERSION_A


def test_a_leftover_slskd_is_stopped_only_when_it_is_ours(env, world, monkeypatch):
    killed = []

    class P:
        def __init__(self, pid, exe):
            self._exe = exe

        def exe(self):
            return self._exe

        def terminate(self):
            killed.append(self._exe)

        def wait(self, t):
            return 0

    os.makedirs(env.inst.root, exist_ok=True)
    fake_psutil = type(sys)("psutil")
    theirs = os.path.abspath("/somewhere/else/slskd")
    fake_psutil.Process = lambda pid: P(pid, theirs)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    with open(env.inst._pid_path, "w") as fh:
        json.dump({"pid": 999}, fh)
    env.inst._kill_orphan()
    assert killed == []
    ours = os.path.join(env.inst.versions_dir, VERSION_A, "slskd")
    fake_psutil.Process = lambda pid: P(pid, ours)
    with open(env.inst._pid_path, "w") as fh:
        json.dump({"pid": 999}, fh)
    env.inst._kill_orphan()
    assert killed == [os.path.abspath(ours)]


# ── sharing ──

def test_nothing_is_shared_until_the_person_picks_folders(env, world):
    turn_on(env, world)
    assert env.cfg.get("soulseek.managed.shares") == []
    assert setup.shares_with_sizes(env.cfg, env.inst) == []


def test_soulsyncs_own_folders_and_whole_drives_cant_be_shared(env, world, tmp_path):
    turn_on(env, world)
    for bad in [env.inst.root, os.path.join(env.inst.root, "app"), os.path.abspath(os.sep)]:
        os.makedirs(bad, exist_ok=True)
        with pytest.raises(setup.SetupError):
            setup.check_share(env.inst, bad)
    # a folder that holds the slskd folder holds the data too
    with pytest.raises(setup.SetupError, match="own data"):
        setup.check_share(env.inst, str(tmp_path / "data"))
    with pytest.raises(setup.SetupError, match="isn't a folder"):
        setup.check_share(env.inst, str(tmp_path / "nope"))


def test_shared_folders_are_saved_with_their_size(env, world, tmp_path):
    turn_on(env, world)
    music = tmp_path / "music" / "Artist"
    music.mkdir(parents=True)
    (music / "a.flac").write_bytes(b"x" * 1000)
    (music / "b.flac").write_bytes(b"x" * 500)
    env.inst.restart = lambda: None
    setup.set_shares(env.cfg, env.inst, [str(tmp_path / "music"), str(tmp_path / "music")])
    assert env.cfg.get("soulseek.managed.shares") == [str(tmp_path / "music")]
    rows = setup.shares_with_sizes(env.cfg, env.inst)
    assert rows[0]["bytes"] == 1500 and rows[0]["files"] == 2 and rows[0]["complete"]


def test_a_huge_folder_is_counted_within_a_budget(tmp_path):
    for i in range(30):
        (tmp_path / f"{i}.mp3").write_bytes(b"x")
    out = setup.folder_size(str(tmp_path), max_entries=10)
    assert out["complete"] is False and out["files"] <= 10


# ── the secrets ──

def test_the_secrets_are_encrypted_masked_and_kept_on_an_empty_save():
    from core.settings import ConfigManager
    for path in ("soulseek.managed.password", "soulseek.managed.api_key",
                 "soulseek.managed.web_password", "soulseek.managed.prev_api_key"):
        assert path in ConfigManager._SENSITIVE_PATHS
    cm = ConfigManager.__new__(ConfigManager)
    cm.config_data = {"soulseek": {"managed": {"password": "REAL", "username": "me", "api_key": "K"}}}
    cm._save_config = lambda: None
    red = cm.redacted_config()["soulseek"]["managed"]
    assert red["password"] == ConfigManager.REDACTED_SENTINEL and red["username"] == "me"
    cm.set("soulseek.managed.password", ConfigManager.REDACTED_SENTINEL)
    cm.set("soulseek.managed.password", "")
    assert cm.config_data["soulseek"]["managed"]["password"] == "REAL"


def test_the_secrets_are_encrypted_at_rest(tmp_path):
    from core.settings import ConfigManager
    cm = ConfigManager.__new__(ConfigManager)
    cm._fernet = None
    cm.database_path = tmp_path / "music_library.db"
    cm.config_path = tmp_path / "config.json"
    out = cm._encrypt_sensitive({"soulseek": {"managed": {"password": "hunter2", "username": "me"}}})
    assert out["soulseek"]["managed"]["password"].startswith("gAAAAA")
    assert out["soulseek"]["managed"]["username"] == "me"


def test_the_public_api_never_sends_them():
    from api.settings import _redact_sensitive
    out = _redact_sensitive({"soulseek": {"slskd_url": "u", "managed": {"password": "REAL", "web_password": "W",
                                                                      "username": "me"}}})
    m = out["soulseek"]["managed"]
    assert m["password"] == m["web_password"] == "***REDACTED***" and m["username"] == "me"
    assert out["soulseek"]["slskd_url"] == "u"


# ── the routes ──

@pytest.fixture
def app(env, monkeypatch):
    from flask import Flask

    from api import slskd_managed
    slskd_managed.configure(config=env.cfg)
    runner.install_instance(env.inst)
    app = Flask(__name__)
    app.register_blueprint(slskd_managed.create_blueprint())
    yield app
    runner.install_instance(None)
    slskd_managed.configure(config=None)


ROUTES = [("GET", "/api/soulseek/managed"), ("POST", "/api/soulseek/managed/setup"),
          ("POST", "/api/soulseek/managed/disable"), ("POST", "/api/soulseek/managed/account"),
          ("POST", "/api/soulseek/managed/options"), ("POST", "/api/soulseek/managed/start"),
          ("POST", "/api/soulseek/managed/stop"), ("POST", "/api/soulseek/managed/restart"),
          ("POST", "/api/soulseek/managed/update"), ("GET", "/api/soulseek/managed/log"),
          ("GET", "/api/soulseek/managed/shares"), ("POST", "/api/soulseek/managed/shares"),
          ("POST", "/api/soulseek/managed/folder-size")]


def test_every_route_is_admin_only(app, monkeypatch):
    import core.profile_context as pc
    monkeypatch.setattr(pc, "is_admin_request", lambda: False)
    client = app.test_client()
    for method, url in ROUTES:
        resp = client.open(url, method=method, json={})
        assert resp.status_code == 403, url
    assert {r.rule for r in app.url_map.iter_rules() if r.endpoint.startswith("slskd_managed.")} == {
        u for _, u in ROUTES}


def test_every_route_declares_admin(app):
    from core.permissions import declared_access
    for rule in app.url_map.iter_rules():
        if rule.endpoint.startswith("slskd_managed."):
            assert declared_access(app.view_functions[rule.endpoint])[0] == "admin", rule.rule


def test_the_status_route_never_carries_a_secret(app, env, world, monkeypatch):
    import core.profile_context as pc
    monkeypatch.setattr(pc, "is_admin_request", lambda: True)
    turn_on(env, world)
    body = app.test_client().get("/api/soulseek/managed").get_data(as_text=True)
    assert "hunter2" not in body and env.cfg.get("soulseek.managed.api_key") not in body
    assert env.cfg.get("soulseek.managed.web_password") not in body
    assert json.loads(body)["status"]["has_password"] is True


def test_the_controls_refuse_when_soulsync_isnt_running_it(app, monkeypatch):
    import core.profile_context as pc
    monkeypatch.setattr(pc, "is_admin_request", lambda: True)
    client = app.test_client()
    for url in ("/api/soulseek/managed/start", "/api/soulseek/managed/stop",
                "/api/soulseek/managed/restart", "/api/soulseek/managed/update"):
        resp = client.post(url)
        assert resp.status_code == 400 and "isn't running" in resp.get_json()["error"]


def test_setup_says_whats_missing(app, monkeypatch):
    import core.profile_context as pc
    monkeypatch.setattr(pc, "is_admin_request", lambda: True)
    resp = app.test_client().post("/api/soulseek/managed/setup", json={"username": "me"})
    assert resp.status_code == 400 and "password" in resp.get_json()["error"]


# ── the tasks view ──

def test_the_tasks_view_lists_it_only_when_soulsync_runs_it(env, world):
    from core import tasks
    runner.install_instance(env.inst)
    try:
        assert tasks._managed_slskd(0) == []
        turn_on(env, world)
        row = tasks._managed_slskd(0)[0]
        assert row["group"] == "Processes" and row["state"] == "running"
        assert "on the Soulseek network as me" in row["detail"]
        assert [c["label"] for c in row["controls"]] == ["Restart", "Stop"]
        env.inst._stop_child()
        env.inst._set("stopped", "stopped")
        row = tasks._managed_slskd(0)[0]
        assert row["state"] == "paused" and row["controls"][0]["url"] == "/api/soulseek/managed/start"
        env.inst._set("error", "slskd stopped on its own", error="x")
        assert tasks._managed_slskd(0)[0]["state"] == "failed"
    finally:
        runner.install_instance(None)
