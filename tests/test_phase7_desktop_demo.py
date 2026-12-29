"""Phase 7 tests: SoulSync Electron Desktop structure + Zero-Install CC0 Demo
Mode & 1-Click Guest-to-Server Collection Import."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from core.player import guest_import as GI

REPO_ROOT = Path(__file__).resolve().parents[1]


class _TempDB:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            yield conn
        finally:
            conn.close()


def test_guest_import_idempotent_and_matches_lib2(tmp_path):
    db = _TempDB(tmp_path / "guest.db")
    with db._get_connection() as conn:
        conn.execute("CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, artist_id INTEGER, title TEXT)")
        conn.execute("INSERT INTO lib2_artists (id, name) VALUES (10, 'Erik Satie')")
        conn.execute("INSERT INTO lib2_tracks (id, artist_id, title) VALUES (99, 10, 'Gymnopédie No. 1')")
        conn.commit()

    payload = {
        "version": 1,
        "favorites": [
            {"id": "cc0-1", "title": "Gymnopédie No. 1", "artist": "Erik Satie", "album": "Three Gymnopédies"},
            {"id": "cc0-2", "title": "Clair de Lune", "artist": "Claude Debussy"},
        ],
        "playlists": [
            {
                "id": "guest-pl-1",
                "name": "Demo Piano",
                "tracks": [
                    {"id": "cc0-1", "title": "Gymnopédie No. 1", "artist": "Erik Satie"},
                ],
            }
        ],
    }

    res1 = GI.import_guest_collection(db, "profile-1", payload)
    assert res1["favorites_imported"] == 2
    assert res1["playlists_imported"] == 1
    assert res1["tracks_matched_in_library"] == 2  # matched in favorites + playlist

    # Re-importing same guest payload is idempotent (no duplicates)
    GI.import_guest_collection(db, "profile-1", payload)
    saved = GI.list_imported_guest_data(db, "profile-1")
    assert len(saved["favorites"]) == 2
    assert len(saved["playlists"]) == 1
    matched_fav = next(f for f in saved["favorites"] if f["id"] == "cc0-1")
    assert matched_fav["lib2_track_id"] == 99


def test_desktop_electron_scaffold_and_cc0_demo_catalog_integrity():
    pkg = json.loads((REPO_ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
    assert pkg["name"] == "soulsync-desktop"
    assert "electron" in pkg["devDependencies"]
    assert "electron-updater" in pkg["dependencies"]

    builder = json.loads((REPO_ROOT / "desktop" / "electron-builder.json").read_text(encoding="utf-8"))
    assert builder["appId"] == "org.soulsync.desktop"

    for rel in (
        "desktop/src/main.ts",
        "desktop/src/preload.ts",
        "desktop/src/config.ts",
        "desktop/src/remoteConnect.ts",
        "desktop/src/localServer.ts",
        "desktop/src/managedSlskd.ts",
        "desktop/src/trayPlayer.ts",
        "desktop/src/thumbar.ts",
        "desktop/src/discordPresence.ts",
        "desktop/src/updater.ts",
        "packaging/aur/soulsync-bin/PKGBUILD",
    ):
        assert (REPO_ROOT / rel).is_file(), f"Missing {rel}"

    catalog = json.loads((REPO_ROOT / "demo" / "catalog.cc0.json").read_text(encoding="utf-8"))
    assert catalog["license"] == "CC0-1.0"
    assert len(catalog["tracks"]) >= 4
