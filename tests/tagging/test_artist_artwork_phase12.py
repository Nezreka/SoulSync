"""Phase 12 tests: non-MBID artist artwork with verification, missing_cover_art
artist scan, and sensible free default album_art_order."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

from core.metadata import art_sources as AS
from core.metadata import artist_artwork as AA
from core.repair_jobs.missing_cover_art import MissingCoverArtJob
from core.settings import ConfigManager


class _FakeResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def test_default_free_album_art_order():
    assert AS.DEFAULT_FREE_ART_ORDER == ("itunes", "deezer", "caa", "audiodb")
    assert all(s in AS.ART_CAPABLE_SOURCES for s in AS.DEFAULT_FREE_ART_ORDER)
    # Fresh-install settings default uses free high-res sources instead of [].
    cfg = ConfigManager.__new__(ConfigManager)
    defaults = cfg._get_default_config()
    assert defaults["metadata_enhancement"]["album_art_order"] == ["itunes", "deezer", "caa", "audiodb"]


def test_deezer_photo_by_name_verifies_namesake_via_albums(monkeypatch):
    def _fake_get(url, params=None, timeout=15):
        if "search/artist" in url:
            return _FakeResp({
                "data": [
                    {"id": 101, "name": "Bush", "picture_xl": "https://cdn.example/bush_wrong.jpg"},
                    {"id": 202, "name": "Bush", "picture_xl": "https://cdn.example/bush_right.jpg"},
                ]
            })
        if "/artist/101/albums" in url:
            return _FakeResp({"data": [{"title": "Unrelated Album"}]})
        if "/artist/202/albums" in url:
            return _FakeResp({"data": [{"title": "Sixteen Stone"}]})
        return _FakeResp({})

    monkeypatch.setattr(AA.requests, "get", _fake_get)

    # Without expected_albums, ambiguous namesake (2 exact hits) must NOT guess!
    assert AA.deezer_photo_by_name("Bush") == []
    # With expected_albums, album overlap picks the verified artist (id=202).
    assert AA.deezer_photo_by_name("Bush", expected_albums=["Sixteen Stone"]) == [
        "https://cdn.example/bush_right.jpg"
    ]

    # Integrated into candidates() for non-MBID artists when allow_name_lookup=True.
    monkeypatch.setattr(AA, "fanart_images", lambda *a, **k: {"photos": [], "backgrounds": []})
    monkeypatch.setattr(AA, "audiodb_images", lambda *a, **k: {"photos": [], "backgrounds": []})
    cand = AA.candidates("Bush", allow_name_lookup=True, expected_albums=["Sixteen Stone"])
    assert cand["photos"] == [("https://cdn.example/bush_right.jpg", "Deezer")]


def test_missing_cover_art_job_scans_artists_without_mbid(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, image_url TEXT,
            musicbrainz_id TEXT, deezer_id TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT);
        """
    )
    conn.execute("INSERT INTO lib2_artists VALUES (1, 'Indie Band', NULL, NULL, NULL)")
    conn.execute("INSERT INTO lib2_artists VALUES (2, 'Already Has Photo', 'https://cdn.example/ok.jpg', NULL, NULL)")
    conn.execute("INSERT INTO lib2_albums VALUES (10, 1, 'Debut LP')")
    conn.commit()

    class _FakeDB:
        def _get_connection(self):
            # Return a non-closing proxy over the in-memory connection.
            return SimpleNamespace(
                execute=conn.execute,
                close=lambda: None,
            )

    monkeypatch.setattr(
        AA, "candidates",
        lambda name, **kw: {"photos": [("https://cdn.example/indie.jpg", "Deezer")], "backgrounds": []}
        if name == "Indie Band" and kw.get("allow_name_lookup") and "Debut LP" in (kw.get("expected_albums") or ())
        else {"photos": [], "backgrounds": []},
    )

    findings = []
    ctx = SimpleNamespace(
        db=_FakeDB(),
        check_stop=lambda: False,
        create_finding=lambda **kw: (findings.append(kw) or True),
    )
    result = SimpleNamespace(findings_created=0, findings_skipped_dedup=0)
    MissingCoverArtJob()._scan_artists(ctx, result)

    assert result.findings_created == 1
    assert len(findings) == 1
    assert findings[0]["finding_type"] == "missing_artist_art"
    assert findings[0]["entity_type"] == "artist"
    assert findings[0]["details"]["found_artist_url"] == "https://cdn.example/indie.jpg"
    conn.close()
