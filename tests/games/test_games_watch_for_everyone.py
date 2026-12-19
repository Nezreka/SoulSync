"""Anyone can spectate a live game from Watching now, on any device: watching
doesn't need Games access (playing, handoff and co-op still do)."""

from __future__ import annotations

from core.permissions import CATALOGUE


def _perm(pid):
    return CATALOGUE[pid]


def test_watching_stands_on_its_own():
    assert "games.access" not in (_perm("games.watch").needs or ())
    for pid in ("games.play", "games.handoff", "games.coop"):
        assert "games.access" in _perm(pid).needs


def test_a_profile_without_games_can_still_watch(library, monkeypatch):
    sessions = library.sessions
    ctx = {"is_admin": False, "perms": {"games.access": False}}
    monkeypatch.setattr(sessions, "_central_permission_context", lambda pid: ctx)
    import core.permissions as permissions

    monkeypatch.setattr(permissions, "can", lambda c, pid: c["perms"].get(pid, True))
    perms = sessions.get_permissions(7)
    assert perms["can_watch"] is True
    assert perms["can_play"] is False and perms["can_join_coop"] is False
