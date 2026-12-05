"""a playlist cover made here from its own album art (core/playlists/local_cover.py)"""

from __future__ import annotations

import io

import pytest

from core.playlists import cover_art as ca
from core.playlists import local_cover as lc
from database.music_database import MusicDatabase


@pytest.fixture()
def mdb(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "music.db"))


@pytest.fixture(autouse=True)
def _no_active_media_server(monkeypatch):
    monkeypatch.setattr(ca, "_active_server_source", lambda: None)


def _art(color):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (300, 300), color).save(buf, "JPEG")
    return buf.getvalue()


def _albums(db, n):
    """n albums with one library track each and cover art in the artwork cache;
    returns the catalogue track ids"""
    from core.library2.artwork import artwork_file
    ids = []
    with db._get_connection() as conn:
        artist = conn.execute("INSERT INTO lib2_artists (name, name_key) VALUES ('Band', 'band')").lastrowid
        for i in range(n):
            album = conn.execute("INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, ?)",
                                 (artist, f"LP {i}")).lastrowid
            ids.append(conn.execute("INSERT INTO lib2_tracks (album_id, title) VALUES (?, ?)",
                                    (album, f"Song {i}")).lastrowid)
            path = artwork_file(db, "album", album)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_art(((60 * i) % 255, 120, 200)))
        conn.commit()
    return ids


def _mirror(db, track_ids):
    tracks = [{"track_name": f"Song {i}", "artist_name": "Band", "source_track_id": f"s{i}",
               "extra_data": {"discovered": True, "library_track_id": str(t)}} for i, t in enumerate(track_ids)]
    pid = db.mirror_playlist("spotify", "spotify-night", "Night Drive", tracks, profile_id=1)
    return db.get_mirrored_playlist(pid)


def _image(data):
    from PIL import Image
    return Image.open(io.BytesIO(data))


def test_four_albums_make_a_square_grid_from_the_playlists_own_art(mdb):
    pl = _mirror(mdb, _albums(mdb, 5))
    img = _image(lc.render(mdb, pl))
    assert img.size == (lc.SIDE, lc.SIDE)
    # the top left and top right quarters are two different covers
    tl = img.getpixel((50, 50))
    tr = img.getpixel((lc.SIDE - 50, 50))
    assert tl != tr


def test_no_art_in_the_library_is_a_gradient_from_the_name(mdb):
    pl = _mirror(mdb, [])
    a = lc.render(mdb, pl)
    assert _image(a).size == (lc.SIDE, lc.SIDE)
    assert lc.render(mdb, pl) == a, "the same name always gives the same gradient"


def test_the_default_cover_is_made_here_and_never_calls_out(mdb, tmp_path):
    pl = _mirror(mdb, _albums(mdb, 2))

    def no_network(*a, **k):
        raise AssertionError("the local cover must not call pollinations")
    out = ca.make_preview(mdb, pl, base_dir=str(tmp_path), http_get=no_network)
    assert out["style"] == "local" and out["prompt"] is None
    import os
    assert os.path.isfile(ca.preview_path(pl["id"], str(tmp_path), mkdir=False))
