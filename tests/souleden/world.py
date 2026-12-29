"""SoulEden deterministic synthetic world and strict-offline stub HTTP proxy (Phase 8.2)."""

from __future__ import annotations

import json
import random
import sqlite3
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple


@dataclass(frozen=True)
class SyntheticTrack:
    track_id: int
    artist: str
    album: str
    title: str
    track_number: int
    duration_ms: int
    file_path: Path


class SoulEdenWorld:
    """Deterministic seeded CC0 synthetic music library (SQLite + filesystem)."""

    def __init__(self, root: Path, *, seed: int = 1337) -> None:
        self.root = Path(root).resolve()
        self.seed = int(seed)
        self.rng = random.Random(self.seed)
        self.library_dir = self.root / "library"
        self.staging_dir = self.root / "staging"
        self.db_path = self.root / "souleden.db"
        self.library_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lib2_artists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lib2_albums (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    artist_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    year INTEGER
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lib2_tracks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    artist_id INTEGER NOT NULL,
                    album_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    track_number INTEGER NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    file_path TEXT NOT NULL UNIQUE
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_album ON lib2_tracks(album_id, track_number)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_artist ON lib2_tracks(artist_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_lib2_albums_artist ON lib2_albums(artist_id)")
            conn.commit()
        finally:
            conn.close()

    def seed_catalog(self, *, artist_count: int = 4, albums_per_artist: int = 2, tracks_per_album: int = 5) -> List[SyntheticTrack]:
        created: List[SyntheticTrack] = []
        conn = sqlite3.connect(str(self.db_path))
        try:
            for a_idx in range(1, artist_count + 1):
                artist_name = f"Eden Artist {a_idx:02d}"
                cur = conn.execute("INSERT INTO lib2_artists (name) VALUES (?)", (artist_name,))
                artist_id = int(cur.lastrowid)
                for al_idx in range(1, albums_per_artist + 1):
                    album_title = f"Eden Album {a_idx:02d}-{al_idx:02d}"
                    year = 1990 + ((a_idx * 7 + al_idx) % 35)
                    al_cur = conn.execute(
                        "INSERT INTO lib2_albums (artist_id, title, year) VALUES (?, ?, ?)",
                        (artist_id, album_title, year),
                    )
                    album_id = int(al_cur.lastrowid)
                    album_dir = self.library_dir / artist_name / album_title
                    album_dir.mkdir(parents=True, exist_ok=True)
                    for t_idx in range(1, tracks_per_album + 1):
                        title = f"Track {t_idx:02d}"
                        dur = 120_000 + self.rng.randint(0, 180_000)
                        fpath = album_dir / f"{t_idx:02d} - {title}.flac"
                        fpath.write_bytes(f"fLaC-EDEN-{a_idx}-{al_idx}-{t_idx}".encode("ascii"))
                        t_cur = conn.execute(
                            """
                            INSERT INTO lib2_tracks (artist_id, album_id, title, track_number, duration_ms, file_path)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (artist_id, album_id, title, t_idx, dur, str(fpath)),
                        )
                        created.append(
                            SyntheticTrack(
                                track_id=int(t_cur.lastrowid),
                                artist=artist_name,
                                album=album_title,
                                title=title,
                                track_number=t_idx,
                                duration_ms=dur,
                                file_path=fpath,
                            )
                        )
            conn.commit()
        finally:
            conn.close()
        return created

    def audit_consistency(self) -> Dict[str, Any]:
        """Assert 1:1 correspondence between DB rows in lib2_tracks and audio files on disk."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            db_paths = {Path(r[0]).resolve() for r in conn.execute("SELECT file_path FROM lib2_tracks").fetchall()}
        finally:
            conn.close()
        disk_paths = {p.resolve() for p in self.library_dir.rglob("*.flac") if p.is_file()}
        orphans_on_disk = sorted(str(p) for p in (disk_paths - db_paths))
        missing_on_disk = sorted(str(p) for p in (db_paths - disk_paths))
        return {
            "consistent": not orphans_on_disk and not missing_on_disk,
            "db_count": len(db_paths),
            "disk_count": len(disk_paths),
            "orphans_on_disk": orphans_on_disk,
            "missing_on_disk": missing_on_disk,
        }


class StrictStubHTTPServer:
    """Local deterministic HTTP fixture server that hard-502s any unexpected route/host."""

    def __init__(self, fixtures: Mapping[str, Tuple[int, Dict[str, Any]]]) -> None:
        self.fixtures = dict(fixtures)
        self.unexpected_requests: List[str] = []
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def start(self) -> str:
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                hit = parent.fixtures.get(self.path)
                if hit is None:
                    parent.unexpected_requests.append(self.path)
                    body = json.dumps({"error": "unexpected_live_internet_call", "path": self.path}).encode("utf-8")
                    self.send_response(502)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                code, payload = hit
                body = json.dumps(payload).encode("utf-8")
                self.send_response(int(code))
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self._server = HTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.base_url

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
