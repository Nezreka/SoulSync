"""GET /api/attention: what waits on a person, for the dashboard's list."""

import sqlite3

import pytest
from flask import Flask, g

import api.attention as attention
from core.imports.inbox import count_stuck_imports


class _Threads:
    def unread_count(self, _pid):
        return 2


class _DB:
    def __init__(self, path):
        self.path = path
        self.issue_threads = _Threads()
        self.asked = []

    def _get_connection(self):
        return sqlite3.connect(self.path)

    def count_library_history_unverified(self, exclude_download_sources=()):
        assert exclude_download_sources == ("acoustid_scan",)
        return 4

    def get_issue_counts(self, is_admin=False, profile_id=None):
        self.asked.append((is_admin, profile_id))
        return {"open": 3, "resolved": 9}


@pytest.fixture
def db(tmp_path):
    database = _DB(str(tmp_path / "t.db"))
    conn = database._get_connection()
    conn.execute("CREATE TABLE auto_import_history "
                 "(id INTEGER PRIMARY KEY, folder_path TEXT, status TEXT)")
    conn.commit()
    conn.close()
    return database


def _history(db, *rows):
    conn = db._get_connection()
    conn.executemany("INSERT INTO auto_import_history (folder_path, status) VALUES (?, ?)",
                     [(str(p), s) for p, s in rows])
    conn.commit()
    conn.close()


def _folder(tmp_path, name, files=1):
    d = tmp_path / name
    d.mkdir()
    for i in range(files):
        (d / f"{i}.flac").write_bytes(b"x")
    return d


def test_stuck_imports_go_by_the_newest_row_and_the_files(db, tmp_path):
    review = _folder(tmp_path, "review")
    unknown = _folder(tmp_path, "unknown")
    later_done = _folder(tmp_path, "done")
    emptied = _folder(tmp_path, "emptied", files=0)
    _history(db,
             (review, "failed"), (review, "pending_review"),  # one folder, once
             (unknown, "needs_identification"),
             (later_done, "failed"), (later_done, "completed"),
             (emptied, "pending_review"),
             (tmp_path / "moved away", "failed"))
    assert count_stuck_imports(db) == 2


@pytest.fixture
def ask(db, monkeypatch):
    monkeypatch.setattr(attention, "get_database", lambda: db)
    monkeypatch.setattr("api.quarantine._get_quarantine_dir", lambda: "/nowhere")
    monkeypatch.setattr("core.imports.quarantine.count_quarantine_entries", lambda _d: 7)

    def run(*, admin, pid=5, perms=None):
        monkeypatch.setattr(attention, "is_admin_request", lambda: admin)
        monkeypatch.setattr(attention, "get_current_profile_id", lambda: pid)
        app = Flask(__name__)
        app.register_blueprint(attention.create_blueprint())

        @app.before_request
        def _who():
            g.profile_id = pid
            g.is_admin = admin
            if perms is not None:
                g.perms = perms

        return app.test_client().get("/api/attention")

    return run


def test_an_admin_gets_every_part(ask, db):
    assert ask(admin=True, pid=1).get_json() == {
        "success": True, "review": {"quarantine": 7, "unverified": 4},
        "imports": 0, "issues": 3,
    }
    assert db.asked == [(True, 1)]


def test_a_member_gets_only_what_is_theirs(ask, db):
    body = ask(admin=False, perms={"music.import": False}).get_json()
    assert body == {"success": True, "replies": 2}
    assert db.asked == []


def test_a_part_that_cannot_be_read_is_left_out(ask, db, monkeypatch):
    monkeypatch.setattr(db, "count_library_history_unverified",
                        lambda **_k: (_ for _ in ()).throw(RuntimeError("locked")))
    body = ask(admin=True, pid=1).get_json()
    assert "review" not in body
    assert body["issues"] == 3


def test_no_profile_is_refused(ask):
    assert ask(admin=False, pid=None).status_code == 401
