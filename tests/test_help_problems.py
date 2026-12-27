"""Problems: the structured log's warnings and errors grouped by fingerprint,
reviewed per group (and back when it happens again), linked to Health or a
docs article; the lines behind a problem; browser errors posted from the
page, limited and cleaned; and both in the report bundle."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask import Flask, g

from core.help import browser_errors, bundle, health, problems
from utils.structured_log import fingerprint

ROOT = Path(__file__).resolve().parents[1]


def _ts(minutes_ago: float) -> str:
    t = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _line(msg, level="ERROR", logger="soulsync.x", ago=1.0, **extra):
    e = {"ts": _ts(ago), "level": level, "logger": logger, "msg": msg, "req": extra.pop("req", None),
         "job": extra.pop("job", None), "fp": fingerprint(msg, logger)}
    e.update(extra)
    # compact, the way utils/structured_log writes it
    return json.dumps(e, separators=(",", ":")) + "\n"


@pytest.fixture
def logs(tmp_path):
    problems.reset_cache()
    d = tmp_path / "logs"
    d.mkdir()
    (d / "app.log").write_text("text log\n", encoding="utf-8")
    return d


def _files(d):
    return problems.structured_files(d / "app.log")


def _write(path, *lines, mode="a"):
    with open(path, mode, encoding="utf-8") as fh:
        fh.writelines(lines)


# ---------------------------------------------------------------- grouping
def test_the_same_problem_groups_with_count_first_last_and_sample(logs):
    _write(logs / "app.jsonl",
           _line("Download 12 failed: timed out", ago=30, job="dl-a"),
           _line("Download 99 failed: timed out", ago=10, job="dl-b", err="Traceback\nTimeoutError"),
           _line("Download 7 failed: timed out", ago=5, job="dl-c"),
           _line("all fine", level="INFO"),
           _line("Library scan slow", level="WARNING", ago=2))
    data = problems.problems(_files(logs), logs)
    assert data["total"] == 2 and data["open"] == 2
    first, second = data["problems"]
    assert first["msg"] == "Library scan slow" and first["level"] == "WARNING"   # newest first
    assert second["count"] == 3 and second["msg"] == "Download 7 failed: timed out"
    assert second["first"] < second["last"] and second["job"] == "dl-c"
    assert second["err"] == "Traceback\nTimeoutError"     # the latest stack, kept
    assert all(p["state"] == "open" for p in data["problems"])


def test_backups_count_too_and_a_rotation_reads_nothing_twice(logs):
    side = logs / "app.jsonl"
    _write(side, _line("boom 1", ago=50), _line("boom 2", ago=40))
    assert problems.problems(_files(logs), logs)["problems"][0]["count"] == 2
    # rotate the way RotatingFileHandler does: rename, then a new file
    os.replace(side, logs / "app.jsonl.1")
    _write(side, _line("boom 3", ago=1))
    p = problems.problems(_files(logs), logs)["problems"][0]
    assert p["count"] == 3 and p["msg"] == "boom 3"
    # appending is read from where it stopped, not from the start
    _write(side, _line("boom 4", ago=0.5))
    assert problems.problems(_files(logs), logs)["problems"][0]["count"] == 4


def test_a_half_written_line_waits(logs):
    side = logs / "app.jsonl"
    full = _line("boom 1")
    _write(side, full, full[:20])
    assert problems.problems(_files(logs), logs)["problems"][0]["count"] == 1
    _write(side, full[20:])
    assert problems.problems(_files(logs), logs)["problems"][0]["count"] == 2


def test_a_file_replaced_under_the_same_inode_is_read_again(logs):
    side = logs / "app.jsonl"
    _write(side, _line("old problem", ago=9))
    problems.problems(_files(logs), logs)
    # truncate and write something else: same inode, different start
    _write(side, _line("new problem 1"), _line("new problem 2"), mode="w")
    data = problems.problems(_files(logs), logs)
    assert [p["msg"] for p in data["problems"]] == ["new problem 2"]


def test_junk_lines_are_skipped(logs):
    _write(logs / "app.jsonl", "not json ERROR\n", '{"level":"ERROR","fp":"nothex"}\n', _line("real"))
    assert [p["msg"] for p in problems.problems(_files(logs), logs)["problems"]] == ["real"]


# ---------------------------------------------------------------- review
def test_mark_reviewed_moves_it_and_it_comes_back_when_it_happens_again(logs):
    _write(logs / "app.jsonl", _line("boom", ago=10))
    fp = problems.problems(_files(logs), logs)["problems"][0]["fp"]
    # reviewed five minutes ago: between the first time (ten ago) and the next (now),
    # so "happened again after the mark" never rides on two clocks in one millisecond
    problems.mark_reviewed(logs, fp, at=_ts(5))
    data = problems.problems(_files(logs), logs)
    assert data["open"] == 0 and data["reviewed"] == 1
    assert data["problems"][0]["state"] == "reviewed"
    # stored in the log folder, not the database or the settings
    assert json.loads((logs / ".problems-reviewed.json").read_text())[fp]
    _write(logs / "app.jsonl", _line("boom", ago=0))
    p = problems.problems(_files(logs), logs)["problems"][0]
    assert p["state"] == "back" and p["count"] == 2
    problems.unmark_reviewed(logs, fp)
    assert problems.problems(_files(logs), logs)["problems"][0]["state"] == "open"


def test_reviewed_marks_are_capped(logs, monkeypatch):
    monkeypatch.setattr(problems, "REVIEWED_CAP", 3)
    for i in range(5):
        problems.mark_reviewed(logs, f"{i:012x}", at=f"2026-12-0{i + 1}T00:00:00Z")
    assert sorted(problems.load_reviewed(logs)) == [f"{i:012x}" for i in (2, 3, 4)]


# ---------------------------------------------------------------- hints
def _docs_ids():
    ids = set()
    for f in (ROOT / "webui" / "static" / "docs-content").glob("*.js"):
        ids.update(re.findall(r"id: '([a-z0-9-]+)'", f.read_text(encoding="utf-8")))
    return ids


def test_every_hint_points_at_a_real_article():
    ids = _docs_ids()
    for h in problems.HINTS:
        assert h["doc"] in ids, h["id"]
        assert "—" not in h["why"] and "–" not in h["why"]


def test_a_hint_links_the_live_health_finding():
    p = {"msg": "Couldn't write /music/x: [Errno 13] Permission denied", "logger": "soulsync.y"}
    findings = [{"id": "paths.download", "severity": "ok", "title": "fine"},
                {"id": "paths.transfer", "severity": "error", "title": "Music folder isn't writable"}]
    hint = problems.hint_for(p, findings)
    assert hint["id"] == "permission" and hint["doc"] == "gs-docker"
    assert hint["health"] == {"id": "paths.transfer", "title": "Music folder isn't writable",
                              "severity": "error"}
    # Health fine: still the article, no finding
    assert "health" not in problems.hint_for(p, findings[:1])
    assert problems.hint_for({"msg": "something new", "logger": "soulsync.y"}) is None
    browser = problems.hint_for({"msg": "Page error on /x: y", "logger": "soulsync.browser", "src": "browser"})
    assert browser["id"] == "browser"


# ---------------------------------------------------------------- lines
def test_lines_filter_by_fp_req_job_level_and_text(logs):
    _write(logs / "app.jsonl",
           _line("a thing broke", ago=5, req="r1"),
           _line("loading", level="INFO", ago=4, req="r1", job="dl-1"),
           _line("a thing broke", ago=3, req="r2", job="dl-1"),
           _line("other warning", level="WARNING", ago=2, err="key ?api_key=SECRETKEY1234567890ABC"))
    files = _files(logs)
    fp = fingerprint("a thing broke", "soulsync.x")
    assert [x["req"] for x in problems.lines(files, fp=fp)] == ["r2", "r1"]   # newest first
    assert [x["msg"] for x in problems.lines(files, req="r1")] == ["loading", "a thing broke"]
    assert len(problems.lines(files, job="dl-1")) == 2
    assert [x["msg"] for x in problems.lines(files, level="WARNING")][0] == "other warning"
    assert len(problems.lines(files, level="ERROR")) == 2
    assert [x["msg"] for x in problems.lines(files, q="OTHER")] == ["other warning"]
    assert len(problems.lines(files, limit=1)) == 1
    # an old line on disk with a secret goes out redacted
    assert "SECRETKEY1234567890ABC" not in json.dumps(problems.lines(files))


def test_lines_of_a_logger_of_every_run_of_a_job_and_of_a_time(logs):
    _write(logs / "app.jsonl",
           _line("one", ago=30, logger="soulsync.repair_worker", job="repair-tag_fill-aaaaaa"),
           _line("two", ago=20, logger="soulsync.spotify", job="repair-tag_fill-bbbbbb"),
           _line("three", ago=10, logger="soulsync.repair_worker", job="repair-tag-cccccc"))

    def told(**asked):
        return [line["msg"] for line in problems.lines(_files(logs), **asked)]
    assert told(logger="Repair_Worker") == ["three", "one"]
    assert told(job_prefix="repair-tag-") == ["three"] and told(job_prefix="repair-tag_fill-") == ["two", "one"]
    assert told(until=_ts(15)) == ["two", "one"] and told(since=_ts(25), until=_ts(15)) == ["two"]


# ---------------------------------------------------------------- the routes
@pytest.fixture
def client(logs, monkeypatch):
    import api.help as help_api
    import core.profile_context as profile_context
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: True)
    help_api.configure(log_path=str(logs / "app.log"), version="3.7.1+abc")
    browser_errors.reset()
    app = Flask(__name__)
    app.register_blueprint(help_api.create_blueprint())

    @app.before_request
    def _who():
        g.profile_id = 3
        g.profile_name = "Kid"

    yield app.test_client()
    health.reset()
    bundle.reset()
    browser_errors.reset()
    help_api._state.update({"log_path": None, "version": None})


def test_problems_route_and_review(client, logs):
    _write(logs / "app.jsonl", _line("boom", ago=3))
    data = client.get("/api/help/problems").get_json()
    assert data["structured"] is True and data["open"] == 1
    fp = data["problems"][0]["fp"]
    r = client.post(f"/api/help/problems/{fp}/review")
    assert r.status_code == 200 and r.get_json()["reviewed_at"]
    assert client.get("/api/help/problems").get_json()["problems"][0]["state"] == "reviewed"
    assert client.delete(f"/api/help/problems/{fp}/review").status_code == 200
    assert client.get("/api/help/problems").get_json()["problems"][0]["state"] == "open"
    for bad in ("../../etc", "ZZZZZZZZZZZZ", "abc"):
        assert client.post(f"/api/help/problems/{bad}/review").status_code in (400, 404)


def test_events_route_checks_its_filters(client, logs):
    _write(logs / "app.jsonl", _line("boom", req="r1"))
    assert client.get("/api/help/events?req=r1").get_json()["count"] == 1
    assert client.get("/api/help/events?fp=nothex").status_code == 400
    assert client.get("/api/help/events?req=a%20b").status_code == 400


def test_no_structured_log_yet(client):
    data = client.get("/api/help/problems").get_json()
    assert data == {"problems": [], "open": 0, "reviewed": 0, "total": 0, "structured": False}


@pytest.mark.parametrize("url,method", [
    ("/api/help/problems", "get"), ("/api/help/events", "get"),
    ("/api/help/problems/0123456789ab/review", "post"), ("/api/help/triage", "post"),
    ("/api/help/triage", "delete"),
])
def test_a_member_is_refused(client, monkeypatch, url, method):
    import core.profile_context as profile_context
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: False)
    assert getattr(client, method)(url).status_code == 403


# ---------------------------------------------------------------- browser errors
def _err(msg="TypeError: x is undefined", **over):
    body = {"kind": "error", "message": msg, "page": "/library?token=abc#frag",
            "stack": "TypeError: x\n    at f (http://h:8008/static/app.js?v=1&api_key=SECRETKEY99887766:1:2)"}
    body.update(over)
    return body


def test_a_browser_error_is_logged_cleaned_with_the_profile_name(client, monkeypatch):
    seen = []
    monkeypatch.setattr(browser_errors.logger, "error",
                        lambda m, *a, **k: seen.append((m % a, k["extra"])))
    r = client.post("/api/help/client-errors", json=_err())
    assert r.status_code == 202 and r.get_json()["logged"] is True
    msg, extra = seen[0]
    assert msg == "Page error on /library: TypeError: x is undefined"
    assert extra["soulsync_src"] == "browser"
    assert extra["soulsync_extra"]["profile"] == "Kid" and extra["soulsync_extra"]["page"] == "/library"
    assert "SECRETKEY99887766" not in extra["soulsync_err"] and "?v=1" not in extra["soulsync_err"]
    assert "abc" not in json.dumps(extra) and "frag" not in json.dumps(extra)
    assert "3" not in json.dumps(extra["soulsync_extra"])        # no profile id


def test_a_repeat_inside_a_minute_is_counted_not_logged(client, monkeypatch):
    seen = []
    monkeypatch.setattr(browser_errors.logger, "error", lambda m, *a, **k: seen.append(k["extra"]))
    for _ in range(5):
        client.post("/api/help/client-errors", json=_err())
    assert len(seen) == 1
    # a minute on, it's logged again with the repeats it held back
    browser_errors._seen[next(iter(browser_errors._seen))][0] -= 61
    client.post("/api/help/client-errors", json=_err())
    assert len(seen) == 2 and seen[1]["soulsync_extra"]["repeats"] == 4


def test_the_rate_limit(client, monkeypatch):
    monkeypatch.setattr(browser_errors.logger, "error", lambda *a, **k: None)
    codes = [client.post("/api/help/client-errors", json=_err(f"Error number {chr(65 + i % 26)}{i}x")).status_code
             for i in range(25)]
    # distinct errors: the 21st from one client is refused
    assert codes[:20] == [202] * 20 and set(codes[20:]) == {429}


def test_the_overall_limit_holds_across_clients(monkeypatch):
    monkeypatch.setattr(browser_errors.logger, "error", lambda *a, **k: None)
    browser_errors.reset()
    codes = [browser_errors.record(_err(f"boom {chr(65 + i // 26)}{chr(65 + i % 26)}"), profile_name="", client_key=f"c{i}",
                                   now=100.0)[0] for i in range(130)]
    assert codes.count(202) == 120 and codes.count(429) == 10
    # five minutes on, room again
    assert browser_errors.record(_err("later one"), profile_name="", client_key="z", now=500.0)[0] == 202
    browser_errors.reset()


@pytest.mark.parametrize("body", [None, [], {"kind": "nope", "message": "x"}, {"kind": "error", "message": ""}])
def test_junk_is_refused(client, body):
    assert client.post("/api/help/client-errors", json=body).status_code == 400


def test_a_member_may_post_a_browser_error(client, monkeypatch):
    import core.profile_context as profile_context
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: False)
    monkeypatch.setattr(browser_errors.logger, "error", lambda *a, **k: None)
    assert client.post("/api/help/client-errors", json=_err()).status_code == 202


def test_strip_queries():
    s = browser_errors.strip_queries
    assert s("at http://h/x.js?token=abc:1:2") == "at http://h/x.js:1:2"
    assert s("(http://h/x.js?v=1&api_key=zz:10:5)") == "(http://h/x.js:10:5)"
    assert s("fetch /api/x?api_key=zz failed") == "fetch /api/x failed"
    assert s("https://h/p#access_token=q") == "https://h/p"


# ---------------------------------------------------------------- the bundle
def test_the_bundle_carries_problems_and_browser_errors(logs):
    _write(logs / "app.jsonl",
           _line("server boom ?api_key=BUNDLESECRET1234567", ago=30),
           _line("Page error on /library: TypeError: y", logger="soulsync.browser", ago=10,
                 src="browser", profile="Kid", err="TypeError: y\n    at f (app.js:1:2)"),
           _line("Page error on /old: TypeError: z", logger="soulsync.browser", ago=60 * 30, src="browser"))
    bundle.reset()
    bundle.configure(debug_info=lambda log_lines=20: {}, health=lambda: None, redacted_config=lambda: {},
                     version=lambda: "3.7.1", default_config=lambda: {},
                     app_log_files=lambda: [logs / "app.log"])
    try:
        data = bundle.build()
    finally:
        bundle.reset()
    parts = {p["id"]: p for p in data["parts"]}
    assert parts["problems"]["included"] and parts["browser"]["included"]
    assert "server boom" in parts["problems"]["text"] and "x1" in parts["problems"]["text"]
    browser = parts["browser"]["text"]
    assert "(Kid) Page error on /library: TypeError: y" in browser and "at f (app.js:1:2)" in browser
    assert "/old" not in browser                                     # over a day old
    assert "BUNDLESECRET1234567" not in data["text"]


def test_the_logs_list_shows_the_structured_log(logs):
    from core.help import logs as help_logs
    _write(logs / "app.jsonl", _line("x"))
    _write(logs / "app.jsonl.1", _line("y"))
    (logs / ".problems-reviewed.json").write_text("{}", encoding="utf-8")
    got = help_logs.list_logs(logs, logs / "app.log")
    names = [g["name"] for g in got]
    assert names == ["app", "structured"]
    assert [f["name"] for f in got[1]["files"]] == ["app.jsonl", "app.jsonl.1"]
