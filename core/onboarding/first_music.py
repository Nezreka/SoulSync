"""the dashboard's "Get your first music" card: is it this install's first day?

shown only when it is sure. one song anywhere, a library being scanned or a
media server nobody scanned yet means no card, and so does an error: a card
for beginners over 900 artists is worse than none.
"""

from __future__ import annotations

from typing import Callable

from core.library.scan_history import history_for
from core.library2.migration_gate import migration_required

# servers soulsync doesn't have to read first: it keeps the library itself
_NO_SCAN_FIRST = ("", "none", "soulsync")


def has_music(db) -> bool:
    """any song at all, whoever's it is"""
    with db._get_connection() as conn:
        return bool(conn.execute("SELECT 1 FROM lib2_track_files LIMIT 1").fetchone())


def state(get: Callable, db, *, server: str, scanning: bool, profile_id: int) -> dict:
    """{"show", "wait"}. wait: no song yet, but a scan is running or due, or an
    older library is still being moved over, so ask again when it's through"""
    no = {"show": False, "wait": False}
    purposes = get("setup.purposes", None)
    if isinstance(purposes, list) and "music" not in purposes:
        return no
    hidden = get("setup.first_music_hidden", None)
    if isinstance(hidden, list) and profile_id in hidden:
        return no
    if has_music(db):
        return no
    server = str(server or "").strip().lower()
    due = server not in _NO_SCAN_FIRST and not any(
        kind["last_success"] for kind in history_for(db, server).values())
    if scanning or due or migration_required(db):
        return {"show": False, "wait": True}
    return {"show": True, "wait": False}


def hide(get: Callable, set_: Callable, profile_id: int) -> None:
    """this profile doesn't want the card"""
    hidden = get("setup.first_music_hidden", None)
    hidden = list(hidden) if isinstance(hidden, list) else []
    if profile_id not in hidden:
        set_("setup.first_music_hidden", [*hidden, profile_id])
