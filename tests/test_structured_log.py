"""the structured log (app.jsonl): one json line per record, redacted like
app.log, with request and job ids, a fingerprint per problem, stacks cut to
15 frames, a size cap, and the worker loops tagging their lines."""

from __future__ import annotations

import json
import logging
import threading
import uuid
import pytest

from utils import log_context, structured_log
from utils.logging_config import LOGGER_NAMESPACE, SafeFormatter, setup_logging

# every one of these must be gone from both files
SECRETS = (
    "GET http://jellyfin:8096/Items?api_key=SECRETAPIKEY0123456789 failed",
    "headers {'Authorization': 'Bearer abcdefghijklmnopqrstuvwxyz0123456789'}",
    "login http://slskd:5030/api?password=hunter2password&user=me",
    "settings {'password': 'hunter2dictpw'}",
    "connect http://boulder:sup3rs3cretpw@navidrome:4533/ ok",
    "GET http://plex:32400/library?X-Plex-Token=plextokenvalue99",
    "GET http://nd:4533/rest/ping?u=me&p=navpassword77&t=subsonictoken55&s=saltysalt",
    'Authorization: MediaBrowser Client="SoulSync", Token="jellyfintoken4242"',
    "Cookie: session=cookievalue98765; theme=dark",
    "{'Set-Cookie': 'sid=setcookievalue4321; HttpOnly'}",
    "GET http://soulsync:8008/api/help/problems?help_token=hl_helplinktoken123456",
)
NEEDLES = ("SECRETAPIKEY0123456789", "abcdefghijklmnopqrstuvwxyz0123456789", "hunter2password",
           "hunter2dictpw", "sup3rs3cretpw", "plextokenvalue99", "navpassword77", "subsonictoken55",
           "jellyfintoken4242", "cookievalue98765", "setcookievalue4321", "hl_helplinktoken123456")


@pytest.fixture
def pair(tmp_path):
    """a private logger with the same two file handlers setup_logging adds"""
    name = f"sstest.{uuid.uuid4().hex[:8]}"
    log = logging.getLogger(name)
    log.propagate = False
    log.setLevel(logging.DEBUG)
    text = logging.FileHandler(tmp_path / "app.log", encoding="utf-8")
    text.setFormatter(SafeFormatter(fmt="%(asctime)s - %(name)s - %(levelname)s - %(message)s"))
    side = structured_log.make_handler(tmp_path / "app.log", logging.DEBUG)
    side.delay = False
    log.addHandler(text)
    log.addHandler(side)
    yield log, tmp_path / "app.log", tmp_path / "app.jsonl"
    for hd in (text, side):
        log.removeHandler(hd)
        hd.close()


def _entries(path):
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


# ---------------------------------------------------------------- redaction
def test_no_secret_reaches_either_log(pair):
    log, text, side = pair
    for s in SECRETS:
        log.error(s)                       # in the message
        log.warning("failed: %s", s)       # in the args
    try:
        raise RuntimeError(SECRETS[0] + " " + SECRETS[2])
    except RuntimeError:
        log.exception("boom")              # in the traceback
    # a browser stack rides on the record
    log.error("Page error on /x: y", extra={"soulsync_src": "browser", "soulsync_err": SECRETS[1],
                                            "soulsync_extra": {"page": SECRETS[5]}})
    for path in (text, side):
        body = path.read_text(encoding="utf-8")
        assert body, path
        for needle in NEEDLES:
            assert needle not in body, (path.name, needle)
    assert "***" in side.read_text(encoding="utf-8")


def test_one_json_object_a_line_with_the_fields(pair):
    log, _text, side = pair
    log.info("hello %s", "there")
    e = _entries(side)[-1]
    assert set(e) >= {"ts", "level", "logger", "msg", "req", "job", "fp"}
    assert e["msg"] == "hello there" and e["level"] == "INFO"
    assert e["ts"].endswith("Z") and e["req"] is None and e["job"] is None
    assert len(e["fp"]) == 12 and "err" not in e


def test_a_stack_is_cut_to_15_frames(pair):
    log, _text, side = pair

    def down(n):
        if n == 0:
            raise ValueError("deep")
        down(n - 1)

    try:
        down(40)
    except ValueError:
        log.exception("deep failure")
    err = _entries(side)[-1]["err"]
    # this test's frame and 41 of down(): 42, the last 15 kept
    assert "  ... 27 earlier frames left out" in err
    assert err.count('  File "') <= structured_log.FRAMES
    assert err.rstrip().endswith("ValueError: deep")


def test_a_browser_stack_is_cut_too():
    stack = "TypeError: x\n" + "\n".join(f"    at f{i} (app.js:{i}:1)" for i in range(40))
    out = structured_log.cut_stack_text(stack)
    assert out.count("    at f") == 15 and "25 more frames left out" in out


def test_the_console_colour_never_reaches_the_files(tmp_path):
    """ColoredFormatter dressed record.levelname in escape codes and left it
    that way, so app.log (and the 24h errors in a report) got "\\x1b[91mERROR"."""
    root = logging.getLogger(LOGGER_NAMESPACE)
    saved_handlers, saved_level = list(root.handlers), root.level
    try:
        setup_logging("INFO", str(tmp_path / "app.log"))
        assert any(getattr(hd, "soulsync_structured", False) for hd in root.handlers)
        logging.getLogger(f"{LOGGER_NAMESPACE}.sstest").error("coloured?")
        for hd in root.handlers:
            hd.flush()
        text = (tmp_path / "app.log").read_text(encoding="utf-8")
        assert " - ERROR - " in text and "\x1b[" not in text
        # by its logger: another test's thread may log a line after it
        mine = [(e["level"], e["msg"]) for e in _entries(tmp_path / "app.jsonl")
                if e["logger"] == f"{LOGGER_NAMESPACE}.sstest"]
        assert mine == [("ERROR", "coloured?")]
    finally:
        for hd in list(root.handlers):
            root.removeHandler(hd)
            hd.close()
        for hd in saved_handlers:
            root.addHandler(hd)
        root.setLevel(saved_level)


def test_the_files_stop_growing(tmp_path, monkeypatch):
    monkeypatch.setattr(structured_log, "MAX_BYTES", 4000)
    log = logging.getLogger(f"sstest.rot.{uuid.uuid4().hex[:6]}")
    log.propagate = False
    hd = structured_log.make_handler(tmp_path / "app.log")
    log.addHandler(hd)
    try:
        for i in range(600):
            log.warning("line %d %s", i, "x" * 80)
    finally:
        log.removeHandler(hd)
        hd.close()
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["app.jsonl", "app.jsonl.1", "app.jsonl.2"]
    assert sum(p.stat().st_size for p in tmp_path.iterdir()) < 3 * 4000 + 1000


def test_sidecar_path():
    assert structured_log.sidecar_path("/x/app.log").name == "app.jsonl"
    assert structured_log.sidecar_path("/x/soulsync.txt").name == "soulsync.txt.jsonl"


# ---------------------------------------------------------------- fingerprints
@pytest.mark.parametrize("a,b", [
    ("Download 123 failed after 3 tries", "Download 98 failed after 12 tries"),
    ("Couldn't open '/music/A/b.flac'", "Couldn't open '/music/Zed/other one.flac'"),
    ("no file at /music/A/b.flac", "no file at C:\\Music\\x.mp3"),
    ("album 3fa85f64-5717-4562-b3fc-2c963f66afa6 missing", "album 9b2e0c1d-1111-4562-b3fc-2c963f66afa6 missing"),
    ("track deadbeef12 gone", "track 0a1b2c3d4e gone"),
    ('Artist "Daft Punk" not found', 'Artist "Bonobo" not found'),
    ("GET http://plex:32400/library/7 timed out", "GET https://other/x?y=1 timed out"),
])
def test_same_problem_same_fingerprint(a, b):
    assert structured_log.normalize(a) == structured_log.normalize(b)
    assert structured_log.fingerprint(a, "soulsync.x") == structured_log.fingerprint(b, "soulsync.x")


def test_different_problems_differ():
    fp = structured_log.fingerprint
    assert fp("Download failed", "soulsync.a") != fp("Download finished", "soulsync.a")
    # same words from two places are two problems
    assert fp("Download failed", "soulsync.a") != fp("Download failed", "soulsync.b")
    assert len(fp("x")) == 12


def test_a_redacted_secret_doesnt_split_a_problem(pair):
    log, _text, side = pair
    log.error("GET http://j/Items?api_key=AAAAAAAAAAAAAAAAAAAA failed")
    log.error("GET http://j/Items?api_key=BBBBBBBBBBBBBBBBBBBB failed")
    a, b = _entries(side)[-2:]
    assert a["fp"] == b["fp"]


# ---------------------------------------------------------------- context ids
def test_job_and_request_ids_ride_on_lines(pair):
    log, _text, side = pair
    token = log_context.set_request_id("req123abc")
    try:
        with log_context.job("dl", "task-9") as jid:
            log.warning("inside")
        log.warning("after the job")
    finally:
        log_context.reset_request_id(token)
    log.warning("after the request")
    inside, after_job, after_req = _entries(side)[-3:]
    assert inside["req"] == "req123abc" and inside["job"] == jid and jid.startswith("dl-task-9-")
    assert after_job["req"] == "req123abc" and after_job["job"] is None
    assert after_req["req"] is None


def test_ids_dont_leak_between_threads():
    seen = {}

    def other():
        seen["job"] = log_context.job_id()
        seen["req"] = log_context.request_id()

    token = log_context.set_request_id("mine")
    try:
        with log_context.job("auto", 1):
            t = threading.Thread(target=other)
            t.start()
            t.join()
    finally:
        log_context.reset_request_id(token)
    assert seen == {"job": None, "req": None}


def test_nested_jobs_restore_the_outer_one():
    with log_context.job("auto", 1) as outer:
        with log_context.job("dl", "t") as inner:
            assert log_context.job_id() == inner
        assert log_context.job_id() == outer
    assert log_context.job_id() is None


def test_with_job_keeps_the_function_as_it_was():
    @log_context.with_job("x", lambda a, b=0: a)
    def add(a, b=0):
        """doc"""
        return a + b, log_context.job_id()

    total, jid = add(2, b=3)
    assert total == 5 and jid.startswith("x-2-")
    assert add.__name__ == "add" and add.__doc__ == "doc"

    @log_context.with_job("y", lambda *_: 1 / 0)
    def boom():
        raise KeyError("still raised")

    with pytest.raises(KeyError):
        boom()                              # a broken ident never changes the call
    assert log_context.job_id() is None


def test_request_id_header_is_checked():
    assert log_context.clean_request_id("abc-123_x.y:z") == "abc-123_x.y:z"
    for bad in ("", "a b", "x" * 65, "<script>", "a\nb"):
        assert log_context.clean_request_id(bad) is None


# ---------------------------------------------------------------- the loops
class _Stop(BaseException):
    """raised the first time the loop touches its object: by then the job id is set"""


class _Probe:
    service = "tmdb"   # the video worker's job id names its service

    def __init__(self, seen):
        object.__setattr__(self, "_seen", seen)

    def __getattr__(self, name):
        self._seen.append(log_context.job_id())
        raise _Stop()


def _loops():
    from core import (amazon_worker, audiodb_worker, automation_engine, bandcamp_worker, deezer_worker,
                      discogs_worker, genius_worker, hydrabase_worker, itunes_worker, jiosaavn_worker,
                      lastfm_worker, musicbrainz_worker, qobuz_worker, repair_worker, spotify_worker,
                      tidal_worker)
    from core.downloads import task_worker
    from core.video.enrichment import worker as video_worker
    out = [
        ("auto-7-", lambda p, mp: automation_engine.AutomationEngine.run_automation(p, 7)),
        ("repair-dead_files-", lambda p, mp: repair_worker.RepairWorker._run_job(p, "dead_files")),
        ("dl-task-1", lambda p, mp: (
            # the body reads the shared task table; it only has to touch deps
            mp.setattr(task_worker, "_download_track_worker", lambda t, b, deps: deps.go),
            task_worker.download_track_worker("task-1", None, p))),
        ("video-enrich-tmdb-", lambda p, mp: video_worker.VideoEnrichmentWorker.process_one(p)),
    ]
    for mod in (amazon_worker, audiodb_worker, bandcamp_worker, deezer_worker, discogs_worker,
                genius_worker, hydrabase_worker, itunes_worker, jiosaavn_worker, lastfm_worker,
                musicbrainz_worker, qobuz_worker, spotify_worker, tidal_worker):
        cls = next(v for k, v in vars(mod).items()
                   if isinstance(v, type) and k.endswith("Worker") and "_process_item" in vars(v))
        kind = mod.__name__.rsplit(".", 1)[1].replace("_worker", "")
        out.append((f"{kind}-", lambda p, mp, cls=cls: _each_type(cls, p)))
    return out


def _each_type(cls, probe):
    """the first item type this worker does something with (each handles its own)"""
    for kind in ("album", "artist", "track"):
        try:
            cls._process_item(probe, {"type": kind, "id": 42, "name": "x", "artist": "y"})
        except _Stop:
            assert probe._seen[-1].split("-")[1] == f"{kind}.42", probe._seen
            raise


@pytest.mark.parametrize("prefix,call", _loops(), ids=lambda v: v if isinstance(v, str) else "")
def test_every_worker_loop_sets_a_job_id(prefix, call, monkeypatch):
    seen = []
    with pytest.raises(_Stop):
        call(_Probe(seen), monkeypatch)
    assert seen and seen[0] and seen[0].startswith(prefix), seen
    assert log_context.job_id() is None


def test_item_ident():
    assert log_context.item_ident(None, {"type": "album", "id": 5}) == "album.5"
    assert log_context.item_ident(None, {"name": "x"}) == "x"
    assert log_context.item_ident(None, "nope") is None
