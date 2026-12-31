"""the player's own database (player.db): what each profile has watched and
how far, its watchlist, its favorite guide channels, its home page layout. kept apart from
the library databases because playback writes often (a position every few
seconds per screen) and none of it should wait on, or hold, the music
library's write lock.

the path: PLAYER_DATABASE_PATH when set (docker sets it on the persisted
volume), else beside the music database, so a setup that moved that one
moves this one with it.

no foreign keys reach the profiles table (it lives in another file), so a
deleted profile is swept here by delete_profile_data.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from core.db_columns import add_columns

TABLES_WITH_PROFILES = ("watch_progress", "player_continue_dismissals", "player_favorite_channels", "player_home_layout",
                        "player_watchlist", "player_settings", "player_track_picks", "player_eq_curves", "player_shared_skins", "player_notes",
                        "player_lineup", "player_reminders",
                        "player_downloads", "player_download_permissions",
                        "player_offline_devices", "player_offline_items", "player_offline_wishes",
                        "player_offline_rules", "player_offline_plays",
                        "player_notifications", "player_notification_pending",
                        "player_notification_prefs", "player_video_playlists",
                        "player_ratings", "player_reviews", "player_review_helpful",
                        "player_rate_prompts", "player_watchlist_links", "player_watchlist_sync_state",
                        "player_discord", "player_explore", "social_profiles_local",
                        "social_messages_local", "social_message_peers", "social_rules_accepted")

# MetaSync Social (design-metasync-social.md §7.1): one row per SoulSync
# profile that has touched Social. the row is created lazily by
# core/social; a profile that never enables Social keeps only this
# inert row at most, and its SIN identity (profile_key, the Ed25519
# owner keypair) lives here and nowhere else. owner_private_key_enc is
# the Ed25519 seed encrypted with the server's Fernet key
# (core/settings.py ConfigManager._encrypt_value), so a full-server
# backup carries the identity with it. enc_private_key_enc is the key for
# messages with friends (core/social/messages.py), kept the same way.
SOCIAL_PROFILE_COLUMNS = (
    "profile_id", "enabled", "profile_key", "sin_profile_id",
    "owner_private_key_enc", "owner_public_key", "handle", "display_name",
    "bio", "avatar_data_url", "avatar_color", "visibility", "show_now_playing",
    "show_top_plays", "show_playlists", "friend_code",
    "accepted_friend_count", "last_synced_at", "last_error", "hidden_at",
    "template_id", "accent",
    "enc_private_key_enc", "enc_public_key", "enc_key_history", "enc_key_out", "messages_on", "read_receipts",
)

_SOCIAL_UPDATABLE = frozenset(SOCIAL_PROFILE_COLUMNS) - {"profile_id"}


def ensure_social_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS social_profiles_local (
            profile_id INTEGER PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0,
            profile_key TEXT,
            sin_profile_id TEXT,
            owner_private_key_enc TEXT,
            owner_public_key TEXT,
            handle TEXT,
            display_name TEXT,
            bio TEXT,
            avatar_data_url TEXT,
            avatar_color TEXT,
            visibility TEXT NOT NULL DEFAULT 'code_only',
            show_now_playing INTEGER NOT NULL DEFAULT 0,
            show_top_plays INTEGER NOT NULL DEFAULT 1,
            show_playlists INTEGER NOT NULL DEFAULT 1,
            friend_code TEXT,
            accepted_friend_count INTEGER NOT NULL DEFAULT 0,
            last_synced_at REAL,
            last_error TEXT,
            hidden_at REAL,
            template_id TEXT,
            accent TEXT,
            enc_private_key_enc TEXT,
            enc_public_key TEXT,
            enc_key_history TEXT,
            enc_key_out TEXT,
            messages_on INTEGER NOT NULL DEFAULT 0,
            read_receipts INTEGER NOT NULL DEFAULT 1
        )""")
    # a profile from before the page templates, or from before messages
    add_columns(conn, "social_profiles_local", (
        ("template_id", "TEXT"), ("accent", "TEXT"),
        ("enc_private_key_enc", "TEXT"), ("enc_public_key", "TEXT"), ("enc_key_history", "TEXT"),
        ("enc_key_out", "TEXT"), ("messages_on", "INTEGER NOT NULL DEFAULT 0"),
        ("read_receipts", "INTEGER NOT NULL DEFAULT 1")))


def _social_row(row: Optional[sqlite3.Row]) -> Optional[dict]:
    if row is None:
        return None
    out = dict(row)
    for flag in ("enabled", "show_now_playing", "show_top_plays", "show_playlists", "messages_on", "read_receipts"):
        out[flag] = bool(out.get(flag))
    return out


def default_path() -> str:
    from core.data_dir import player_db_path

    return player_db_path()


class PlayerDatabase:
    def __init__(self, database_path: Optional[str] = None):
        if not database_path:
            from core.data_dir import refuse_fresh_db
            database_path = default_path()
            refuse_fresh_db("player", database_path)
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._get_connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")

    @contextmanager
    def _get_connection(self) -> Iterator[sqlite3.Connection]:
        """a fresh connection, closed on the way out (callers commit)"""
        conn = sqlite3.connect(str(self.database_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            yield conn
        finally:
            conn.close()

    # ── MetaSync Social local rows (§7.1) ─────────────────────────────

    def get_social_profile(self, profile_id: int) -> Optional[dict]:
        with self._get_connection() as conn:
            ensure_social_tables(conn)
            row = conn.execute("SELECT * FROM social_profiles_local WHERE profile_id = ?",
                               (int(profile_id),)).fetchone()
        return _social_row(row)

    def list_social_profiles(self) -> list:
        with self._get_connection() as conn:
            ensure_social_tables(conn)
            rows = conn.execute("SELECT * FROM social_profiles_local WHERE profile_id > 0 "
                                "ORDER BY profile_id").fetchall()
        return [_social_row(r) for r in rows]

    # a deleted profile's row waits under -id until metasync has let go of it:
    # it holds the only key that can take the page down there
    def set_aside_social_profile(self, profile_id: int) -> None:
        with self._get_connection() as conn:
            ensure_social_tables(conn)
            conn.execute("UPDATE OR REPLACE social_profiles_local SET profile_id = -profile_id, enabled = 0 "
                         "WHERE profile_id = ?", (int(profile_id),))
            conn.commit()

    def removed_social_profiles(self) -> list:
        with self._get_connection() as conn:
            ensure_social_tables(conn)
            rows = conn.execute("SELECT * FROM social_profiles_local WHERE profile_id < 0").fetchall()
        return [_social_row(r) for r in rows]

    def list_enabled_social_profiles(self) -> list:
        return [r for r in self.list_social_profiles() if r and r["enabled"]]

    def create_social_profile(self, profile_id: int, *, profile_key: str,
                              owner_private_key_enc: Optional[str] = None,
                              owner_public_key: Optional[str] = None) -> dict:
        """the row, made if missing. an existing row keeps its identity:
        profile_key and the owner keypair are only ever set at creation
        (or by the reclaim path in core/social/metasync_social.py)."""
        with self._get_connection() as conn:
            ensure_social_tables(conn)
            conn.execute(
                "INSERT INTO social_profiles_local (profile_id, profile_key, "
                "owner_private_key_enc, owner_public_key) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(profile_id) DO NOTHING",
                (int(profile_id), profile_key, owner_private_key_enc, owner_public_key))
            conn.commit()
        return self.get_social_profile(profile_id)

    def update_social_profile(self, profile_id: int, **fields) -> Optional[dict]:
        """set the named columns (validated against the §7.1 column list).
        boolean flags are stored as 0/1."""
        bad = set(fields) - _SOCIAL_UPDATABLE
        if bad:
            raise ValueError(f"unknown social profile columns: {sorted(bad)}")
        if not fields:
            return self.get_social_profile(profile_id)
        values = {}
        for key, value in fields.items():
            values[key] = int(value) if isinstance(value, bool) else value
        assignments = ", ".join(f"{key} = ?" for key in values)  # noqa: S608 - keys validated above
        with self._get_connection() as conn:
            ensure_social_tables(conn)
            conn.execute(f"UPDATE social_profiles_local SET {assignments} WHERE profile_id = ?",  # noqa: S608
                         (*values.values(), int(profile_id)))
            conn.commit()
        return self.get_social_profile(profile_id)

    def delete_social_profile(self, profile_id: int) -> bool:
        with self._get_connection() as conn:
            ensure_social_tables(conn)
            removed = conn.execute("DELETE FROM social_profiles_local WHERE profile_id = ?",
                                   (int(profile_id),)).rowcount
            conn.commit()
        return removed > 0

    def delete_profile_data(self, profile_id: int) -> int:
        """everything a deleted profile left here. tables not made yet are skipped."""
        removed = 0
        with self._get_connection() as conn:
            present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in TABLES_WITH_PROFILES:
                if table in present:
                    removed += conn.execute(
                        f"DELETE FROM {table} WHERE profile_id = ?", (int(profile_id),)).rowcount  # noqa: S608
            conn.commit()
        return removed


_instance: Optional[PlayerDatabase] = None
_lock = threading.Lock()


def get_player_database() -> PlayerDatabase:
    global _instance
    with _lock:
        if _instance is None or str(_instance.database_path) != str(Path(default_path())):
            _instance = PlayerDatabase()
        return _instance
