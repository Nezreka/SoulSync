"""Tests for per-profile theme persistence and boot injection."""

from __future__ import annotations

from core.security.session_profile import boot_profile
from database.music_database import MusicDatabase


def test_profile_theme_defaults_to_system_and_persists(tmp_path):
    db = MusicDatabase(str(tmp_path / "theme_test.db"))
    admin = db.get_profile(1)
    assert admin is not None
    assert admin["theme"] == "system"

    for valid in ("light", "dim", "dark", "oled", "system"):
        assert db.update_profile(1, theme=valid) is True
        assert db.get_profile(1)["theme"] == valid

    # Invalid values fall back safely to 'system'
    assert db.update_profile(1, theme="neon-rainbow") is True
    assert db.get_profile(1)["theme"] == "system"

    # Second profile has its own independent theme
    pid2 = db.create_profile("Alex")
    assert pid2 is not None
    assert db.update_profile(1, theme="oled") is True
    assert db.update_profile(pid2, theme="light") is True
    assert db.get_profile(1)["theme"] == "oled"
    assert db.get_profile(pid2)["theme"] == "light"

    # boot_profile carries each profile's theme for zero-FOWT injection
    b1 = boot_profile(1, db.get_profile)
    b2 = boot_profile(pid2, db.get_profile)
    assert b1 is not None and b1["theme"] == "oled"
    assert b2 is not None and b2["theme"] == "light"
