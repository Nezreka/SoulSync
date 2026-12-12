"""#2498: a profile picks how its movie and show pages are laid out.

the cinematic page stays the default (standard is the page as it was); a
compact look gets the backdrop and story out of the way for managing, and
each part can be set on its own. movies and shows apart, per profile."""
import pytest

from core.video import detail_layout as dl
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video.db"))


def test_a_new_profile_gets_the_page_as_it_always_was(db):
    got = dl.load(db, 7)
    assert got["movie"] == got["show"] == dict(dl.PRESETS["standard"], layout="standard")
    assert got["movie"] == {"layout": "standard", "backdrop": "tall", "title": "large",
                            "overview": "clamped", "details": "shown"}


def test_a_look_sets_its_parts_and_a_part_makes_it_your_own(db):
    got = dl.save(db, 7, {"show": {"layout": "compact"}})
    assert got["show"] == dict(dl.PRESETS["compact"], layout="compact")
    assert got["movie"]["layout"] == "standard"          # movies are set apart
    got = dl.save(db, 7, {"show": {"overview": "clamped"}})
    assert got["show"]["layout"] == "custom" and got["show"]["overview"] == "clamped"
    assert got["show"]["backdrop"] == "short"             # the rest of compact stays
    assert dl.load(db, 7)["show"] == got["show"]


def test_each_profile_keeps_its_own(db):
    dl.save(db, 7, {"movie": {"layout": "expanded"}})
    assert dl.load(db, 8)["movie"]["layout"] == "standard"
    assert dl.load(db, 7)["movie"]["backdrop"] == "full"


def test_anything_else_is_ignored(db):
    got = dl.save(db, 7, {"movie": {"backdrop": "giant", "title": "small", "bogus": 1}, "episode": {}})
    assert got["movie"]["backdrop"] == "tall" and got["movie"]["title"] == "small"
    assert set(got) == {"movie", "show"}
    assert dl.normalize("junk") == dl.normalize({})


def test_the_routes_read_and_save_the_profiles_layout(db, monkeypatch):
    from flask import Flask

    from api.video import detail
    app = Flask(__name__)
    from flask import Blueprint
    bp = Blueprint("v", __name__, url_prefix="/api/video")
    detail.register_routes(bp)
    app.register_blueprint(bp)
    monkeypatch.setattr("api.video.get_video_db", lambda: db)
    monkeypatch.setattr("core.profile_context.get_current_profile_id", lambda: 7)
    client = app.test_client()
    assert client.get("/api/video/detail-layout").get_json()["layout"]["movie"]["layout"] == "standard"
    r = client.put("/api/video/detail-layout", json={"movie": {"layout": "compact"}})
    assert r.get_json()["layout"]["movie"]["layout"] == "compact"
    assert dl.load(db, 7)["movie"]["layout"] == "compact"
    assert client.put("/api/video/detail-layout", data="x", content_type="application/json").status_code == 400


def test_the_page_knows_the_same_looks():
    """video-detail.js shows a picked look at once from its own copy"""
    import re
    from pathlib import Path
    js = Path(__file__).resolve().parents[2].joinpath("webui/static/video/video-detail.js").read_text(encoding="utf-8")
    for name, parts in dl.PRESETS.items():
        line = re.search(r"%s: \{([^}]*)\}" % name, js.split("var LAYOUT_PRESET_PARTS")[1]).group(1)
        assert dict(re.findall(r"(\w+): '(\w+)'", line)) == parts


def test_a_mix_that_lands_on_a_look_is_that_look(db):
    dl.save(db, 7, {"movie": {"overview": "full"}})
    assert dl.load(db, 7)["movie"]["layout"] == "custom"
    assert dl.save(db, 7, {"movie": {"overview": "clamped"}})["movie"]["layout"] == "standard"
