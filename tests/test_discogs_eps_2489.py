"""#2489: a Discogs discography dropped every EP. every caller asks for
'album,single', Discogs' EPs are typed 'ep', and the filter let none through."""
from __future__ import annotations

import core.discogs_client as discogs
from core.discogs_client import DiscogsClient


def _albums(monkeypatch, releases, album_type="album,single"):
    monkeypatch.setattr(discogs, "get_metadata_cache", lambda: None)
    monkeypatch.setattr(discogs, "get_cached_artist_album_payload", lambda *a, **k: None)
    monkeypatch.setattr(discogs, "store_artist_album_items", lambda *a, **k: None)
    client = DiscogsClient(token="test-token")
    monkeypatch.setattr(client, "_api_get", lambda path, params=None:
                        {"releases": releases} if path.endswith("/releases") else {"name": "Subtronics"})
    return {a.name: a.album_type for a in client.get_artist_albums("5194534", album_type=album_type)}


def _release(rid, title, fmt):
    return {"id": rid, "title": title, "artist": "Subtronics", "type": "release", "role": "Main",
            "format": fmt, "year": 2024}


RELEASES = [_release(1, "Fractals", "File, FLAC, Album"), _release(2, "Spasm", "File, MP3, Single"),
            _release(3, "Wormhole", "File, FLAC, EP")]


def test_a_request_for_singles_keeps_the_eps(monkeypatch):
    assert _albums(monkeypatch, RELEASES) == {"Fractals": "album", "Spasm": "single", "Wormhole": "ep"}


def test_albums_only_still_means_albums(monkeypatch):
    assert _albums(monkeypatch, RELEASES, album_type="album") == {"Fractals": "album"}
