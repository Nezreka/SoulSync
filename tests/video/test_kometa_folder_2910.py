"""the server-folder way into the Kometa review (#2910): YAML only, no keys"""

import os

import pytest
from flask import Flask

from core.video.collections import kometa_folder as kf

CONFIG = """libraries:
  Movies:
    collection_files:
      - file: config/films.yml
    plex:
      url: http://192.168.1.9:32400
      token: libtoken
    operations:
      mass_genre_update: tmdb
plex:
  url: http://192.168.1.9:32400
  token: s3cret
tmdb:
  apikey: abc123
playlist_files:
  - file: lists.yml
"""


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "config.yml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "films.yml").write_text("collections: {}", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deep.yaml").write_text("templates: {}", encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "poster.yml").write_text("x: 1", encoding="utf-8")
    (tmp_path / "art.jpg").write_bytes(b"\xff\xd8")
    return tmp_path


def test_reads_the_yaml_and_leaves_the_artwork(folder):
    got = kf.read_folder(str(folder))["files"]
    assert sorted(f["path"] for f in got) == ["config.yml", "films.yml", "sub/deep.yaml"]


def test_no_key_leaves_the_server_and_every_line_stays_where_it_was(folder):
    text = next(f["text"] for f in kf.read_folder(str(folder))["files"] if f["path"] == "config.yml")
    for secret in ("s3cret", "libtoken", "abc123", "192.168.1.9"):
        assert secret not in text
    before, after = CONFIG.splitlines(), text.split("\n")
    assert len(after) == len(before)
    for line in ("      - file: config/films.yml", "      mass_genre_update: tmdb", "  - file: lists.yml"):
        assert after.index(line) == before.index(line)


@pytest.mark.parametrize("make", [
    lambda p: "", lambda p: "relative/config", lambda p: str(p / "nope"), lambda p: str(p / "sub")])
def test_refuses_what_is_not_a_kometa_folder(folder, make):
    with pytest.raises(kf.FolderError):
        kf.read_folder(make(folder))


def test_never_follows_a_link_out(folder, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "private.yml"
    outside.write_text("private: 1", encoding="utf-8")
    try:
        os.symlink(outside, folder / "link.yml")
    except OSError:
        pytest.skip("this machine doesn't allow links")
    assert "link.yml" not in [f["path"] for f in kf.read_folder(str(folder))["files"]]


def test_limits(folder, monkeypatch):
    monkeypatch.setattr(kf, "MAX_FILES", 2)
    with pytest.raises(kf.FolderError, match="512"):
        kf.read_folder(str(folder))


def test_the_route_answers_in_words_and_only_admins_reach_it(folder):
    from flask import Blueprint

    from api.video import access, collections
    bp = Blueprint("t", __name__)
    collections.register_routes(bp)
    app = Flask(__name__)
    app.register_blueprint(bp, url_prefix="/api/video")
    c = app.test_client()
    ok = c.post("/api/video/collections/kometa/folder", json={"path": str(folder)})
    assert ok.status_code == 200 and len(ok.get_json()["files"]) == 3
    assert ok.headers["Cache-Control"] == "no-store"
    bad = c.post("/api/video/collections/kometa/folder", json={"path": "nope"})
    assert bad.status_code == 400 and "full path" in bad.get_json()["error"]
    assert access.route_access("/api/video/collections/kometa/folder", "POST") == ("admin", None)
