"""#2497: an on-the-fly song promoted to the wishlist kept the joined display
name as its one artist ('BABYMETAL, Electric Callboy'), dropped its cover,
and handed on 'otf-album:<n>', which was saved as the album's spotify id."""
from __future__ import annotations

import json
from types import SimpleNamespace

from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase


def _promote(monkeypatch, row):
    from api import subsonic as API
    seen = {}
    db = SimpleNamespace(get_profile=lambda pid: {"id": pid},
                         add_to_wishlist_detailed=lambda **kw: seen.update(kw) or {"status": "created"})
    monkeypatch.setattr(OTF, "mark_promoted", lambda *a, **k: True)
    monkeypatch.setattr(OTF, "promote_wishlist", lambda cfg: True)
    import core.permission_store as PS
    monkeypatch.setattr(PS, "music_rights", lambda db, p: {"mode": "download"})
    API._promote_otf(SimpleNamespace(db=db, profile_id=1, device={"name": "phone"}), row, "test")
    return seen["spotify_track_data"]


def test_a_collab_keeps_each_artist_and_its_cover(tmp_path, monkeypatch):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    row = OTF.register_track(mdb, title="RATATATA", artist="BABYMETAL, Electric Callboy",
                             spotify_id="14WYmNQWvR2TTWoRp8t9Ml", album="RATATATA",
                             cover_url="https://i.scdn.co/image/abc",
                             artists=[{"name": "BABYMETAL"}, {"name": "Electric Callboy"}])
    data = _promote(monkeypatch, row)
    assert [a["name"] for a in data["artists"]] == ["BABYMETAL", "Electric Callboy"]
    assert data["album"]["artists"] == [{"name": "BABYMETAL"}]
    assert data["album"]["images"] == [{"url": "https://i.scdn.co/image/abc"}]
    assert "id" not in data["album"], "no placeholder album id to be saved as a spotify id"


def test_a_listed_again_row_keeps_its_artist_list(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    first = OTF.register_track(mdb, title="Song", artist="A, B", artists=["A", "B"])
    again = OTF.register_track(mdb, title="Song", artist="A, B")      # a list without artists
    assert again["id"] == first["id"]
    assert json.loads(again["artists"]) == ["A", "B"]


def test_an_older_row_keeps_a_name_with_a_comma_whole(monkeypatch):
    row = {"id": 3, "title": "September", "artist": "Earth, Wind & Fire", "spotify_id": "x" * 22}
    data = _promote(monkeypatch, row)
    assert [a["name"] for a in data["artists"]] == ["Earth, Wind & Fire"]
    assert data["album"]["images"] == []


def test_playlist_and_pool_rows_hand_on_their_stored_artists():
    """a mirrored playlist row keeps its source data in extra_data, a pool row
    in track_data_json: both carry the song's artist list"""
    # the shapes core/playlists/sources/base.py and api/mirrored_playlists.py write
    discovered = {"artist_name": "A, B", "extra_data": json.dumps({
        "discovered": True, "provider": "spotify", "confidence": 1.0,
        "matched_data": {"id": "x", "name": "Song", "artists": [{"name": "A"}, {"name": "B"}],
                         "album": {"name": "Al"}, "source": "spotify"}})}
    hinted = {"artist_name": "A, B", "extra_data": json.dumps({
        "discovered": False, "spotify_hint": {"id": "x", "name": "Song", "artists": ["A", "B"]}})}
    # a discovery pool row keeps the source's track as it came
    pool_row = {"artist_name": "A, B", "track_data_json": json.dumps({
        "id": "x", "name": "Song", "artists": [{"name": "A", "id": "1"}, {"name": "B", "id": "2"}],
        "album": {"name": "Al", "artists": [{"name": "A"}]}})}
    assert OTF.stored_source_artists(discovered) == ["A", "B"]
    assert OTF.stored_source_artists(hinted) == ["A", "B"]
    assert OTF.stored_source_artists(pool_row) == ["A", "B"]
    assert OTF.stored_source_artists({"artist_name": "Solo", "extra_data": "not json"}) == []


def test_the_catalogue_search_hands_on_the_list():
    assert OTF.artist_names([{"name": "A"}, "B", {"name": " "}, "A"]) == ["A", "B"]
