"""/api/video/banner/show/<id>: the show's logo on a backdrop with no words
in it, the pick saved on the show; no clean backdrop: the show's own
backdrop with no logo, so the title never shows twice."""

from __future__ import annotations

import io
from contextlib import closing

import pytest
from flask import Flask
from PIL import Image


def _img(w, h, color, fmt, mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, (w, h), color).save(out, fmt)
    return out.getvalue()


CLEAN = _img(1280, 720, (0, 160, 0), "JPEG")          # green: the clean backdrop
OWN = _img(1280, 720, (0, 0, 160), "JPEG")            # blue: the show's own backdrop
LOGO = _img(400, 120, (255, 255, 255, 255), "PNG", "RGBA")


class _Resp:
    def __init__(self, body, status=200):
        self.content = body
        self.status_code = status
        self.headers = {"Content-Type": "image/jpeg"}

    def iter_content(self, _n):
        yield self.content

    def close(self):
        pass


class _Engine:
    def __init__(self, answer):
        self.answer = answer
        self.asked = 0

    def clean_backdrop(self, kind, tmdb_id):
        self.asked += 1
        return self.answer


@pytest.fixture
def setup(tmp_path, monkeypatch):
    import requests

    import api.video as videoapi
    import api.video.poster as poster
    import core.video.enrichment.engine as engine_mod
    from core.player import banner
    from database.video_database import VideoDatabase

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    with closing(db._get_connection()) as conn:
        conn.execute("INSERT INTO shows (id, server_source, server_id, title, tmdb_id, tvdb_id, backdrop_url, logo_url) "
                     "VALUES (5, 'tmdb', 's5', 'Show', 77, NULL, 'https://image.tmdb.org/t/p/original/own.jpg', "
                     "'https://image.tmdb.org/t/p/w500/logo.png')")
        conn.commit()
    monkeypatch.setattr(videoapi, "_video_db", db)
    monkeypatch.setattr(poster, "_cached_file", lambda url: None)

    def fake_get(url, *a, **k):
        if "clean.jpg" in url:
            return _Resp(CLEAN)
        if "own.jpg" in url:
            return _Resp(OWN)
        if "logo.png" in url:
            return _Resp(LOGO)
        return _Resp(b"", 404)
    monkeypatch.setattr(requests, "get", fake_get)
    eng = _Engine("https://image.tmdb.org/t/p/original/clean.jpg")
    monkeypatch.setattr(engine_mod, "get_video_enrichment_engine", lambda: eng)
    banner._cache.clear()
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client(), db, eng


def _saved(db):
    with closing(db._get_connection()) as conn:
        return conn.execute("SELECT banner_backdrop_url FROM shows WHERE id=5").fetchone()[0]


def _pixel(body, xy):
    return Image.open(io.BytesIO(body)).convert("RGB").getpixel(xy)


def test_the_logo_goes_on_the_clean_backdrop_and_the_pick_is_saved(setup):
    client, db, eng = setup
    r = client.get("/api/video/banner/show/5?w=780")
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert min(_pixel(r.data, (80, 380))) > 220            # the white logo
    assert _pixel(r.data, (760, 15))[1] > 120              # on the green backdrop
    assert _saved(db) == "https://image.tmdb.org/t/p/original/clean.jpg"
    # the same banner again: a 304 for the browser, tmdb not asked twice
    again = client.get("/api/video/banner/show/5?w=780", headers={"If-None-Match": r.headers["ETag"]})
    assert again.status_code == 304
    client.get("/api/video/banner/show/5?w=500")
    assert eng.asked == 1


def test_no_clean_backdrop_is_the_shows_own_with_no_logo(setup):
    client, db, eng = setup
    eng.answer = ""
    r = client.get("/api/video/banner/show/5?w=780")
    assert r.status_code == 200
    r_, g, b = _pixel(r.data, (80, 380))
    assert b > 120 and r_ < 60                              # blue, no logo, no shade
    assert _saved(db).startswith("none:")


def test_a_backdrop_the_user_locked_gets_no_logo(setup):
    client, db, eng = setup
    with closing(db._get_connection()) as conn:
        conn.execute("""UPDATE shows SET locked_fields='["backdrop_url"]' WHERE id=5""")
        conn.commit()
    r = client.get("/api/video/banner/show/5?w=780")
    assert _pixel(r.data, (80, 380))[2] > 120
    assert eng.asked == 0


def test_an_unknown_show_is_a_404(setup):
    client, _db, _eng = setup
    assert client.get("/api/video/banner/show/999").status_code == 404
