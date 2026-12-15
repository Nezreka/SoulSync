"""#2766 #2767 #2771-#2775: indexing a collection in place is a durable job.

it lives in the games db (any page finds it again, a restart leaves it
resumable), reports per console what it found, pauses at a file boundary
and resumes without redoing finished work or writing duplicate records,
one job per collection. collections keep their own choices, detection
separates empty and metadata-only folders without hashing, and catalogs
are checked (and synced as a durable job) before indexing."""

from __future__ import annotations

import hashlib
import os
import threading
import time
import zipfile
from pathlib import Path

import pytest
from flask import Flask

import api.games as gamesapi
import core.games.scanner as scanner
from core.games import jobs
from core.games.game_collections import catalog_readiness, detect, get_or_create, merge_folder_map, with_state
from core.games.platform_folders import detect_platforms, inventory_folder
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for


@pytest.fixture(autouse=True)
def _no_live_jobs():
    yield
    # a test's threads end with it: nothing leaks into the next one
    deadline = time.time() + 10
    while jobs._live and time.time() < deadline:
        time.sleep(0.02)
    jobs._live.clear()


@pytest.fixture()
def lib(library: GamesLibrary, monkeypatch: pytest.MonkeyPatch) -> GamesLibrary:
    real = library.ensure_system_dat

    def ensure(code, force=False):
        if code == "snes":
            return real(code, force=force)
        raise ValueError(f"no {code} catalog in the test")  # never the network

    monkeypatch.setattr(library, "ensure_system_dat", ensure)
    return library


def _collection(root: Path, extra: int = 0) -> Path:
    snes = root / "roms" / "snes"
    snes.mkdir(parents=True)
    (snes / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    with zipfile.ZipFile(snes / "Gamma.zip", "w") as z:
        z.writestr("Gamma Kart (Japan).sfc", rom_bytes_for("Gamma Kart (Japan)"))
    (snes / "Hack [h1].sfc").write_bytes(b"\1" * 2048)
    (snes / "Saga.m3u").write_text("Saga (Disc 1).cue\n")
    for i in range(extra):
        (snes / f"zz{i:03d}.sfc").write_bytes(bytes([i % 256]) * 1024)
    (snes / "images").mkdir()
    (snes / "images" / "Alpha.png").write_bytes(b"x")
    (root / "roms" / "megadrive").mkdir()
    (root / "roms" / "megadrive" / "gamelist.xml").write_text("<gameList/>")
    (root / "roms" / "xbox").mkdir()
    (root / "roms" / "mystuff").mkdir()
    (root / "roms" / "mystuff" / "a.sfc").write_bytes(b"\2" * 512)
    (root / "roms" / "@eaDir").mkdir()
    return root


def _snapshot(root: Path) -> dict:
    return {str(p): hashlib.sha1(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def _wait(lib, job_id: str, timeout: float = 30) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        job = jobs.get_job(lib, job_id)
        if job["state"] != "running":
            return job
        time.sleep(0.03)
    raise AssertionError("job never finished")


def _owned_rows(lib) -> int:
    with lib.db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM game_owned_files").fetchone()[0]


# ── detection (#2770 #2771) ─────────────────────────────────────────────
def test_detection_counts_games_and_sets_metadata_and_empty_folders_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _collection(tmp_path / "share")
    (root / "roms" / "snes" / "@eaDir").mkdir()
    (root / "roms" / "snes" / "@eaDir" / "x.sfc@SynoEAStream").write_bytes(b"meta")
    (root / "roms" / "snes" / "._Alpha.sfc").write_bytes(b"apple")
    (root / "roms" / "gba").mkdir()
    (root / "roms" / "gba" / "readme.txt").write_text("docs")
    (root / "roms" / "gba" / "media").mkdir()
    (root / "roms" / "gba" / "media" / "box.bin").write_bytes(b"art in a media folder")

    def never(*_a, **_k):
        raise AssertionError("detection must not hash")

    monkeypatch.setattr(scanner, "hash_candidate", never)
    found = {f["folder"]: f for f in detect_platforms(root, inventory=True)["folders"]}
    assert "@eaDir" not in found
    snes = found["snes"]
    assert snes["content"] == "games" and snes["files"] == 4  # 2 roms, the hack, the playlist
    assert snes["bytes"] == sum(
        (root / "roms" / "snes" / n).stat().st_size
        for n in ("Alpha Quest (USA).sfc", "Gamma.zip", "Hack [h1].sfc", "Saga.m3u")
    )
    assert snes["meta_files"] == 1  # the picture; the NAS / mac metadata isn't counted at all
    assert found["megadrive"]["content"] == "metadata" and found["megadrive"]["files"] == 0
    assert found["gba"]["content"] == "metadata" and found["gba"]["meta_files"] == 2
    assert found["xbox"]["content"] == "empty" and found["xbox"]["state"] == "unsupported"
    assert found["mystuff"]["content"] == "games" and found["mystuff"]["state"] == "unknown"


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs posix permissions")
def test_an_unreadable_folder_is_an_error_not_empty(tmp_path: Path) -> None:
    locked = tmp_path / "psx"
    (locked / "sub").mkdir(parents=True)
    (locked / "a.bin").write_bytes(b"x")
    os.chmod(locked / "sub", 0)
    try:
        part = inventory_folder(locked)
        assert part["content"] == "games" and part["errors"] and "sub" in part["errors"][0]
        os.chmod(locked, 0)
        whole = inventory_folder(locked)
        assert whole["content"] == "error" and whole["files"] == 0
    finally:
        os.chmod(locked, 0o755)
        os.chmod(locked / "sub", 0o755)


# ── the durable job, its progress and report (#2766 #2773) ─────────────
def test_an_index_job_is_durable_reports_per_console_and_never_writes(tmp_path: Path, lib) -> None:
    root = _collection(tmp_path / "share")
    before = _snapshot(root)
    col = get_or_create(lib, str(root))
    started = jobs.start_index(lib, col)
    assert started["kind"] == "index" and started["collection_id"] == col["id"]
    job = _wait(lib, started["job_id"])
    assert job["state"] == "done" and job["finished_at"]
    [snes] = [r for r in job["report"]["systems"] if r["system"] == "snes"]
    assert snes["verified"] == 2 and snes["new"] == 2 and snes["already"] == 0
    assert snes["unverified"] == 1 and snes["reasons"] == {"hack": 1}
    assert snes["playlists"] == 1 and snes["games"] == 2
    assert snes["samples"][0]["file"] == "Hack [h1].sfc"
    [genesis] = [r for r in job["report"]["systems"] if r["system"] == "genesis"]
    assert genesis["state"] == "done" and genesis["files_total"] == 0  # no catalog fetched for it
    reasons = {f["folder"]: f["reason"] for f in job["report"]["skipped_folders"]}
    assert reasons["xbox"] == "console not supported" and "recognised" in reasons["mystuff"]
    assert job["summary"]["unsupported_folders"] == 1 and job["summary"]["new"] == 2
    assert job["progress"]["files_done"] == job["progress"]["files_total"] == 4
    # every page finds it again: the list, by collection, and the collection itself
    assert jobs.list_jobs(lib, collection_id=col["id"])[0]["job_id"] == job["job_id"]
    assert with_state(lib, col)["last_job"]["job_id"] == job["job_id"]
    # the report outlives the process: it's in the database
    jobs._live.clear()
    assert jobs.get_job(lib, job["job_id"])["report"]["summary"]["verified"] == 2
    # again: the same games are already there, nothing doubles
    again = _wait(lib, jobs.start_index(lib, col)["job_id"])
    [snes2] = [r for r in again["report"]["systems"] if r["system"] == "snes"]
    assert snes2["new"] == 0 and snes2["already"] == 2
    assert _owned_rows(lib) == 2
    assert _snapshot(root) == before


def _gate(monkeypatch, *, after: int):
    """hash_candidate blocks once ``after`` files were hashed"""
    gate = threading.Event()
    reached = threading.Event()
    calls: list[str] = []
    real = scanner.hash_candidate

    def slow(path, system):
        calls.append(Path(path).name)
        if len(calls) > after:
            reached.set()
            gate.wait(10)
        return real(path, system)

    monkeypatch.setattr(scanner, "hash_candidate", slow)
    return gate, reached, calls


def test_one_job_per_collection_and_collections_are_independent(
    tmp_path: Path, lib, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate, reached, _calls = _gate(monkeypatch, after=0)
    a = get_or_create(lib, str(_collection(tmp_path / "a")))
    b = get_or_create(lib, str(_collection(tmp_path / "b")))
    first = jobs.start_index(lib, a)
    assert reached.wait(10)
    assert jobs.start_index(lib, a)["job_id"] == first["job_id"]  # joined, not a second walk
    other = jobs.start_index(lib, b)
    assert other["job_id"] != first["job_id"]
    active = jobs.list_jobs(lib, active=True)
    assert {j["job_id"] for j in active} == {first["job_id"], other["job_id"]}
    assert all(j["state"] == "running" and j["can_pause"] for j in active)
    gate.set()
    assert _wait(lib, first["job_id"])["state"] == "done"
    assert _wait(lib, other["job_id"])["state"] == "done"


def test_a_running_job_shows_its_current_file_and_no_eta_too_early(
    tmp_path: Path, lib, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate, reached, _calls = _gate(monkeypatch, after=1)
    col = get_or_create(lib, str(_collection(tmp_path / "share")))
    job = jobs.start_index(lib, col)
    assert reached.wait(10)
    live = jobs.get_job(lib, job["job_id"])
    assert live["progress"]["current"]["system"] == "snes"
    assert live["progress"]["current"]["file"] in {"Gamma.zip", "Hack [h1].sfc"}
    assert live["phase"].startswith("Indexing snes as SNES")
    assert live["progress"]["eta_s"] is None  # not a minute in yet
    gate.set()
    _wait(lib, job["job_id"])


def test_eta_only_when_it_can_be_trusted() -> None:
    live = jobs._Live("x", 0.0, 0)
    progress = {"counted": True, "bytes_total": 1000, "bytes_done": 500}
    live.run_started = time.time() - 30
    assert jobs._eta(live, progress) is None  # half a minute: too early
    live.run_started = time.time() - 100
    assert jobs._eta(live, progress) == pytest.approx(100, abs=2)
    assert jobs._eta(live, {**progress, "bytes_done": 10}) is None  # 1%: too little
    assert jobs._eta(live, {**progress, "counted": False}) is None


def test_pause_stops_at_a_file_boundary_and_resume_reuses_the_work(
    tmp_path: Path, lib, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _collection(tmp_path / "share", extra=6)
    before = _snapshot(root)
    gate, reached, calls = _gate(monkeypatch, after=3)
    col = get_or_create(lib, str(root))
    job = jobs.start_index(lib, col)
    assert reached.wait(10)
    jobs.pause(lib, job["job_id"])
    gate.set()
    paused = _wait(lib, job["job_id"])
    assert paused["state"] == "paused" and paused["can_resume"] and not paused["can_pause"]
    hashed_before = list(calls)
    assert len(hashed_before) == 4  # the file in hand when the pause came was finished
    [snes] = [r for r in paused["progress"]["systems"] if r["system"] == "snes"]
    assert snes["files_done"] == 5 and snes["state"] == "running"  # 4 hashed + the playlist
    # a restart: the paused job is still there, paused
    jobs._live.clear()
    assert jobs.get_job(lib, job["job_id"])["state"] == "paused"
    # a file done before the pause changes while paused: it's checked again
    changed = root / "roms" / "snes" / "Alpha Quest (USA).sfc"
    st = changed.stat()
    os.utime(changed, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    resumed = jobs.resume(lib, job["job_id"])
    assert resumed["state"] == "running"
    done = _wait(lib, job["job_id"])
    assert done["state"] == "done"
    after = calls[len(hashed_before):]
    # nothing finished before the pause is hashed again, except the changed file
    assert "Alpha Quest (USA).sfc" in after
    assert not ({"Gamma.zip", "Hack [h1].sfc"} & set(after))
    [snes] = [r for r in done["report"]["systems"] if r["system"] == "snes"]
    assert snes["files_done"] == snes["files_total"] == 10
    assert snes["verified"] == 2 and snes["new"] == 2 and snes["rechecked"] == 1
    assert snes["unverified"] == 7  # the hack and 6 unknown files, each counted once
    assert _owned_rows(lib) == 2  # no duplicate records
    assert _snapshot(root) == before


def test_a_restart_leaves_a_running_job_interrupted_and_resumable(
    tmp_path: Path, lib, monkeypatch: pytest.MonkeyPatch
) -> None:
    col = get_or_create(lib, str(_collection(tmp_path / "share")))
    # a row a dead process left "running", checkpointed part way
    from core.games.index_in_place import plan_index

    state = plan_index(lib, col["root"], col["folder_map"])
    lib.db.jobs.create_job("deadbeef0001", kind="index", scope=f"collection:{col['id']}",
                           collection_id=col["id"], title="Index share",
                           params={"root": col["root"]}, progress=state)
    job = jobs.get_job(lib, "deadbeef0001")
    assert job["state"] == "interrupted" and job["can_resume"]
    # starting again resumes that job instead of a second one
    again = jobs.start_index(lib, col)
    assert again["job_id"] == "deadbeef0001"
    assert _wait(lib, "deadbeef0001")["state"] == "done"
    assert _owned_rows(lib) == 2


def test_a_finished_console_is_reused_on_resume_while_unchanged(
    tmp_path: Path, lib, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _collection(tmp_path / "share")
    other = root / "roms" / "sfc"  # batocera's other snes folder: indexed before "snes"
    other.mkdir()
    (other / "Beta Saga.sfc").write_bytes(rom_bytes_for("Beta Saga (Europe) (Rev 1)"))
    gate, reached, calls = _gate(monkeypatch, after=1)  # sfc done, then snes blocks
    col = get_or_create(lib, str(root))
    job = jobs.start_index(lib, col)
    assert reached.wait(10)
    jobs.pause(lib, job["job_id"])
    gate.set()
    assert _wait(lib, job["job_id"])["state"] == "paused"
    n = len(calls)
    jobs.resume(lib, job["job_id"])
    done = _wait(lib, job["job_id"])
    rows = {r["folder"]: r for r in done["report"]["systems"]}
    assert rows["sfc"]["reused"] is True and rows["sfc"]["new"] == 1
    assert calls[n:] == ["Gamma.zip", "Hack [h1].sfc"]  # only what was left
    assert rows["snes"]["new"] == 2 and rows["snes"]["reused"] is False
    # a console whose files changed is indexed again on the next resume
    (other / "Beta Saga.sfc").write_bytes(rom_bytes_for("Beta Saga (Europe) (Rev 1)") + b"")
    st = (other / "Beta Saga.sfc").stat()
    os.utime(other / "Beta Saga.sfc", ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000_000))
    from core.games.index_in_place import run_index

    state = lib.db.jobs.get_job(job["job_id"])["progress"]
    run_index(lib, state)
    rows = {r["folder"]: r for r in state["systems"]}
    assert rows["sfc"]["reused"] is False and rows["sfc"]["already"] == 1
    assert rows["snes"]["reused"] is True


def test_cancel_keeps_what_was_indexed_and_the_report(
    tmp_path: Path, lib, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate, reached, _calls = _gate(monkeypatch, after=1)
    col = get_or_create(lib, str(_collection(tmp_path / "share", extra=3)))
    job = jobs.start_index(lib, col)
    assert reached.wait(10)
    jobs.cancel(lib, job["job_id"])
    gate.set()
    out = _wait(lib, job["job_id"])
    assert out["state"] == "cancelled" and out["report"]["summary"]["files"] >= 1
    assert not out["can_cancel"] and not out["can_resume"]
    # a paused job cancels at once (no thread): closed with its report
    gate2, reached2, _ = _gate(monkeypatch, after=0)
    job2 = jobs.start_index(lib, col)
    assert reached2.wait(10)
    jobs.pause(lib, job2["job_id"])
    gate2.set()
    assert _wait(lib, job2["job_id"])["state"] == "paused"
    closed = jobs.cancel(lib, job2["job_id"])
    assert closed["state"] == "cancelled" and jobs.get_job(lib, job2["job_id"])["report"] is not None


def test_resume_waits_while_the_mount_is_away(tmp_path: Path, lib, monkeypatch) -> None:
    root = _collection(tmp_path / "share")
    gate, reached, _calls = _gate(monkeypatch, after=0)
    col = get_or_create(lib, str(root))
    job = jobs.start_index(lib, col)
    assert reached.wait(10)
    jobs.pause(lib, job["job_id"])
    gate.set()
    _wait(lib, job["job_id"])
    root.rename(tmp_path / "unmounted")
    out = jobs.resume(lib, job["job_id"])
    assert out["state"] == "paused" and "mount" in out["error"]


# ── collections (#2774) ─────────────────────────────────────────────────
def test_collections_keep_their_own_choices_and_flag_changes(tmp_path: Path, lib) -> None:
    lib.settings.update({"platform_folder_map": {"mystuff": "snes"}})
    a_root = _collection(tmp_path / "a")
    a = get_or_create(lib, str(a_root))
    b = get_or_create(lib, str(_collection(tmp_path / "b")))
    assert a["folder_map"] == {"mystuff": "snes"}  # seeded from the older global choices
    assert get_or_create(lib, str(a_root) + "/")["id"] == a["id"]  # one per folder
    lib.db.jobs.update_collection(a["id"], folder_map=merge_folder_map(a["folder_map"], {"snes": "", "mystuff": None}))
    assert lib.db.jobs.get_collection(b["id"])["folder_map"] == {"mystuff": "snes"}
    first = detect(lib, lib.db.jobs.get_collection(a["id"]))
    assert first["available"] and all(f["change"] is None for f in first["folders"])
    state = {f["folder"]: f for f in with_state(lib, lib.db.jobs.get_collection(a["id"]))["folders"]}
    assert state["snes"]["state"] == "skipped" and state["mystuff"]["state"] == "unknown"
    assert state["snes"]["options"] == ["snes"]  # a skipped folder still knows what it could be
    (a_root / "roms" / "gba").mkdir()
    (a_root / "roms" / "gba" / "x.gba").write_bytes(b"1")
    (a_root / "roms" / "xbox").rmdir()
    second = {f["folder"]: f for f in detect(lib, lib.db.jobs.get_collection(a["id"]))["folders"]}
    assert second["gba"]["change"] == "new" and second["xbox"]["change"] == "missing"
    # a mount that's away keeps every choice and the folders it had
    a_root.rename(tmp_path / "away")
    away = detect(lib, lib.db.jobs.get_collection(a["id"]))
    assert not away["available"] and "mounted" in away["error"]
    kept = lib.db.jobs.get_collection(a["id"])
    assert kept["folder_map"] == {"snes": ""} and {f["folder"] for f in kept["folders"]} >= {"snes", "gba"}
    assert kept["available"] is False


# ── catalogs (#2767 #2772) ──────────────────────────────────────────────
def test_catalog_readiness_is_per_console_once_and_flags_old_ones(lib) -> None:
    listed = catalog_readiness(lib, ["snes", "snes", "megadrive", "genesis", "xbox"])
    assert [r["system"] for r in listed] == ["snes", "genesis", "xbox"]  # megadrive is genesis: once
    rows = {r["system"]: r for r in listed}
    assert rows["snes"]["state"] == "ready" and rows["snes"]["titles"] == 3
    assert rows["genesis"]["state"] == "missing" and rows["xbox"]["state"] == "unsupported"
    sid = lib.db.system_id_for_code("snes")
    with lib.db.connect() as conn:
        conn.execute("UPDATE game_systems SET dat_synced_at = ? WHERE id = ?", (time.time() - 400 * 86400, sid))
    assert catalog_readiness(lib, ["snes"])[0]["state"] == "outdated"


def test_a_catalog_sync_job_is_durable_and_counts_titles_like_the_header(lib, monkeypatch) -> None:
    stub = lib.ensure_system_dat

    def ensure(code, force=False):
        if code == "snes":  # a DAT counts every disc; the header counts a game once
            return {**stub(code, force=force), "games": 5}
        return stub(code, force=force)

    monkeypatch.setattr(lib, "ensure_system_dat", ensure)
    job = jobs.start_dat_sync(lib, ["snes", "psx", "snes", "gba"])
    assert [s["system"] for s in job["systems"]] == ["snes", "psx", "gba"]
    end = time.time() + 10
    while jobs.get_job(lib, job["job_id"])["status"] == "running" and time.time() < end:
        time.sleep(0.02)
    out = jobs.get_job(lib, job["job_id"])
    states = {r["system"]: r["status"] for r in out["systems"]}
    assert states == {"snes": "done", "psx": "failed", "gba": "failed"}
    snes = next(r for r in out["systems"] if r["system"] == "snes")
    header = next(s for s in lib.dashboard()["systems"] if s["code"] == "snes")
    assert snes["titles"] == header["games"] == 3 and snes["games"] == 5
    assert out["summary"] == {"systems": 3, "done": 1, "failed": 2}
    assert jobs.list_jobs(lib, kind="dat_sync")[0]["job_id"] == job["job_id"]


# ── routes ──────────────────────────────────────────────────────────────
@pytest.fixture()
def client(lib):
    gamesapi._games_library = lib
    app = Flask(__name__)
    app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
    yield app.test_client()
    gamesapi._games_library = None


def test_the_routes_save_a_collection_detect_index_and_reconnect(tmp_path: Path, client, lib) -> None:
    root = _collection(tmp_path / "share")
    col = client.post("/api/games/collections", json={"root": str(root)}).get_json()
    assert col["name"] == "share" and col["active_job"] is None
    det = client.post(f"/api/games/collections/{col['id']}/detect").get_json()
    assert det["available"] and det["access"]["readable"]
    assert {f["folder"]: f["content"] for f in det["folders"]}["megadrive"] == "metadata"
    patched = client.patch(
        f"/api/games/collections/{col['id']}", json={"folder_map": {"mystuff": "snes", "megadrive": ""}}
    ).get_json()
    assert patched["folder_map"] == {"mystuff": "snes", "megadrive": ""}
    states = {f["folder"]: f["state"] for f in patched["folders"]}
    assert states["mystuff"] == "mapped" and states["megadrive"] == "skipped"
    ready = client.post("/api/games/dats/readiness", json={"systems": patched["systems"]}).get_json()
    assert [r["state"] for r in ready["systems"]] == ["ready"]
    res = client.post(f"/api/games/collections/{col['id']}/index", json={})
    assert res.status_code == 202
    job_id = res.get_json()["job_id"]
    _wait(lib, job_id)
    # a page coming back finds the job without starting anything
    listed = client.get("/api/games/jobs?active=0").get_json()["jobs"]
    assert listed[0]["job_id"] == job_id and listed[0]["summary"]["verified"] == 2
    full = client.get(f"/api/games/jobs/{job_id}").get_json()
    assert full["report"]["summary"]["verified"] == 2
    again = client.get("/api/games/collections").get_json()["collections"][0]
    assert again["last_job"]["job_id"] == job_id and again["folder_map"]["mystuff"] == "snes"
    # the legacy follow route still answers for an index job
    assert client.get(f"/api/games/import/scan/{job_id}").get_json()["job_id"] == job_id
    assert client.post(f"/api/games/jobs/{job_id}/explode").status_code == 404
    assert client.get("/api/games/jobs/nope").status_code == 404
    assert client.delete(f"/api/games/collections/{col['id']}").get_json()["deleted"] is True
    assert _owned_rows(lib) == 2  # forgetting a collection forgets no record


def test_index_route_refuses_an_unreachable_collection(tmp_path: Path, client) -> None:
    root = _collection(tmp_path / "share")
    col = client.post("/api/games/collections", json={"root": str(root)}).get_json()
    root.rename(tmp_path / "gone")
    res = client.post(f"/api/games/collections/{col['id']}/index", json={})
    assert res.status_code == 400 and "mounted" in res.get_json()["error"]


def test_the_database_holds_one_active_job_per_collection(lib) -> None:
    """the reservation is atomic in sqlite itself, so two requests (or two
    processes) racing past the first check still can't both start one"""
    from database.games_jobs import ActiveJobExists

    store = lib.db.jobs
    store.create_job("a1", kind="index", scope="collection:1", collection_id=1, title="", params={}, progress={})
    with pytest.raises(ActiveJobExists) as clash:
        store.create_job("a2", kind="index", scope="collection:1", collection_id=1, title="", params={}, progress={})
    assert clash.value.job_id == "a1"
    store.create_job("b1", kind="index", scope="collection:2", collection_id=2, title="", params={}, progress={})
    store.save_job("a1", state="done")
    store.create_job("a3", kind="index", scope="collection:1", collection_id=1, title="", params={}, progress={})
