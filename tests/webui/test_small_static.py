"""the build's copies of the hand-written scripts and stylesheets, without
their comments: sent in the file's place while they fit it, never after an edit"""

from __future__ import annotations

import gzip
import hashlib
import json
import os

import pytest
from flask import Flask

from core import http_compression as hc

SOURCE = "/* why */\n" + "function openThing() { return 1; }\n" * 80
SMALL = "function openThing(){return 1}" * 80


@pytest.fixture()
def static(tmp_path):
    root = tmp_path / "static"
    (root / "dist" / "small" / "video").mkdir(parents=True)
    (root / "video").mkdir()
    for name in ("page.js", "video/side.js"):
        (root / name).write_bytes(SOURCE.encode())
        (root / "dist" / "small" / name).write_text(SMALL, encoding="utf-8")
    fits = hashlib.sha256((root / "page.js").read_bytes()).hexdigest()
    (root / "dist" / "small" / "small.json").write_text(
        json.dumps({"page.js": fits, "video/side.js": fits}), encoding="utf-8")
    return root


@pytest.fixture()
def client(static):
    app = Flask(__name__, static_folder=str(static))
    hc.install(app)
    return app.test_client()


def read(client, name):
    res = client.get(f"/static/{name}", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    return gzip.decompress(res.data).decode(), res.headers["ETag"]


@pytest.mark.parametrize("name", ["page.js", "video/side.js"])
def test_the_copy_is_sent_at_the_files_own_address(client, name):
    assert read(client, name)[0] == SMALL


def test_an_edited_file_is_sent_as_it_is(client, static):
    _, before = read(client, "page.js")
    (static / "page.js").write_bytes((SOURCE + "// more\n").encode())
    body, after = read(client, "page.js")
    assert body == SOURCE + "// more\n" and after != before
    # and the next build's copy counts again
    fits = hashlib.sha256((static / "page.js").read_bytes()).hexdigest()
    listed = static / "dist" / "small" / "small.json"
    listed.write_text(json.dumps({"page.js": fits}), encoding="utf-8")
    os.utime(listed, ns=(1, listed.stat().st_mtime_ns + 10**9))
    assert read(client, "page.js")[0] == SMALL


@pytest.mark.parametrize("damage", ["gone", "broken", "no copy"])
def test_without_a_whole_build_the_files_are_sent(client, static, damage):
    small = static / "dist" / "small"
    if damage == "gone":
        (small / "small.json").unlink()
    elif damage == "broken":
        (small / "small.json").write_text("[", encoding="utf-8")
    else:
        (small / "page.js").unlink()
    assert read(client, "page.js")[0] == SOURCE


def test_a_path_that_leaves_the_folder_finds_nothing(client):
    for name in ("video/../page.js", "../page.js", "dist/small/../../page.js"):
        res = client.get(f"/static/{name}", headers={"Accept-Encoding": "gzip"})
        assert res.status_code in (200, 404)
        if res.status_code == 200:
            assert b"why" in gzip.decompress(res.data)
