"""#3114: the looks a playlist cover made here can have (core/playlists/cover_designs.py)"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from core.playlists import cover_art as ca
from core.playlists import cover_designs as cd
from tests.playlists.test_local_cover import _albums, _mirror, _no_active_media_server, mdb  # noqa: F401


def _open(data):
    return Image.open(io.BytesIO(data)).convert("RGB")


def _preview(pl, tmp_path):
    with open(ca.preview_path(pl["id"], str(tmp_path)), "rb") as fh:
        return fh.read()


@pytest.mark.parametrize("design", cd.DESIGNS)
def test_every_look_makes_a_cover_from_the_playlist(mdb, tmp_path, design):  # noqa: F811
    pl = _mirror(mdb, _albums(mdb, 5))
    made = ca.make_preview(mdb, pl, base_dir=str(tmp_path), design=design)
    assert (made["design"], made["style"], made["show_name"]) == (design, "local", True)
    first = _preview(pl, tmp_path)
    side = _open(first).size
    assert side[0] == side[1] >= 500
    # the same playlist gives the same picture
    ca.make_preview(mdb, pl, base_dir=str(tmp_path), design=design)
    assert _preview(pl, tmp_path) == first
    # and try another a different one
    ca.make_preview(mdb, pl, base_dir=str(tmp_path), design=design, attempt=1)
    assert _preview(pl, tmp_path) != first


@pytest.mark.parametrize("design", cd.DESIGNS)
def test_a_playlist_with_nothing_in_the_library_still_gets_one(mdb, tmp_path, design):  # noqa: F811
    pl = mdb.get_mirrored_playlist(mdb.mirror_playlist("spotify", "x", "Empty", [
        {"track_name": "S", "artist_name": "B", "source_track_id": "1"}], profile_id=1))
    ca.make_preview(mdb, pl, base_dir=str(tmp_path), design=design)
    assert _open(_preview(pl, tmp_path)).size[0] >= 500


def test_the_name_comes_off_and_back_the_way_the_look_sets_it(mdb, tmp_path):  # noqa: F811
    pl = _mirror(mdb, _albums(mdb, 4))
    ca.make_preview(mdb, pl, base_dir=str(tmp_path), design="poster")
    named = _preview(pl, tmp_path)
    ca.set_preview_name(pl, False, base_dir=str(tmp_path), design="poster")
    assert _preview(pl, tmp_path) != named
    ca.set_preview_name(pl, True, base_dir=str(tmp_path), design="poster")
    assert _preview(pl, tmp_path) == named


def test_a_cover_that_is_only_its_name_keeps_it(mdb, tmp_path):  # noqa: F811
    pl = _mirror(mdb, _albums(mdb, 1))
    made = ca.make_preview(mdb, pl, base_dir=str(tmp_path), design="type", show_name=False)
    assert made["show_name"] is True
    colours = _open(_preview(pl, tmp_path)).getcolors(1 << 20)
    assert len(colours) > 1


def test_a_look_nobody_knows_is_the_collage(mdb, tmp_path):  # noqa: F811
    pl = _mirror(mdb, _albums(mdb, 1))
    for asked in ("nope", None, ["type"], {"a": 1}):
        assert ca.make_preview(mdb, pl, base_dir=str(tmp_path), design=asked)["design"] == "collage"


def test_a_font_without_the_letters_is_stood_in_for():
    assert cd.font_for("NIGHT", "Anton-Regular.ttf").endswith("Anton-Regular.ttf")
    assert cd.font_for("НОЧЬ", "Anton-Regular.ttf").endswith("Inter-ExtraBold.ttf")


def test_letters_no_font_has_leave_the_name_off(monkeypatch):
    """a row of empty boxes isn't a name"""
    monkeypatch.setattr(cd, "_SYSTEM", ())
    assert cd.font_for("夜のドライブ", "Anton-Regular.ttf") is None
    plain = cd._encoded(cd.background("haze", [], "夜"))
    assert _open(cd.set_name("haze", plain, "夜のドライブ", "Playlist")).size == (cd.SIDE, cd.SIDE)
    assert ca.add_name(plain, "夜のドライブ", "Playlist") == plain


@pytest.mark.parametrize("name", ["a", "x" * 200, "word " * 60, "Llanfairpwllgwyngyllgogerychwyrndrobwll mix", "&%$ 🙂"])
@pytest.mark.parametrize("design", cd.DESIGNS[1:])
def test_any_name_fits(design, name):
    plain = cd._encoded(cd.background(design, [], name))
    assert _open(cd.set_name(design, plain, name, "Playlist")).size == (cd.SIDE, cd.SIDE)
