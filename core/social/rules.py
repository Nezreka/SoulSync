"""the few rules for what other people get to see: a profile, a shared
playlist, a message. everybody says yes once, before the first of them goes
out. SoulSync keeps who did; MetaSync never hears about it.

raise VERSION when a rule changes: everybody is asked once more.
"""

from __future__ import annotations

import time
from typing import Any, Dict

from core.settings_i18n import text

VERSION = 1
TERMS_URL = "https://ssync.net/terms/"

_WORDS = {
    "title": "Before you share",
    "intro": "Your profile, your playlists and your messages reach people on other servers. "
             "Going on means you agree to these rules.",
    "kind": "Be kind. No harassment, no threats, no hate.",
    "safe": "Nothing sexual, nothing violent, and nothing that harms a child.",
    "honest": "Be yourself. Don't pretend to be somebody else, and no spam or scams.",
    "yours": "Only share what's yours to share.",
    "outro": "You can report or block anybody. The people who run MetaSync read every report, and "
             "breaking the rules can cost you your profile or your playlist.",
}
_RULES = ("kind", "safe", "honest", "yours")

# for an app or a page that knows nothing of rules yet: it shows this sentence
FIRST = ("Sharing has a few rules to agree to first. Open Social in SoulSync's web player to read them, "
         "or update this app.")


def _say(key: str) -> str:
    return text(f"settings.server.socialRules.{key}", _WORDS[key])


def _tables(conn: Any) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS social_rules_accepted "
                 "(profile_id INTEGER PRIMARY KEY, version INTEGER NOT NULL, accepted_at REAL NOT NULL)")


def accepted(player_db: Any, profile_id: int) -> bool:
    with player_db._get_connection() as conn:
        _tables(conn)
        row = conn.execute("SELECT version FROM social_rules_accepted WHERE profile_id = ?",
                           (int(profile_id),)).fetchone()
    return bool(row) and int(row[0]) >= VERSION


def accept(player_db: Any, profile_id: int) -> None:
    with player_db._get_connection() as conn:
        _tables(conn)
        conn.execute("INSERT INTO social_rules_accepted (profile_id, version, accepted_at) VALUES (?, ?, ?) "
                     "ON CONFLICT(profile_id) DO UPDATE SET version = excluded.version, "
                     "accepted_at = excluded.accepted_at", (int(profile_id), VERSION, time.time()))
        conn.commit()


def shown(player_db: Any, profile_id: int) -> Dict[str, Any]:
    """what the pages put in front of somebody"""
    return {"accepted": accepted(player_db, profile_id), "version": VERSION, "title": _say("title"),
            "intro": _say("intro"), "rules": [_say(r) for r in _RULES], "outro": _say("outro"),
            "terms_url": TERMS_URL}


__all__ = ["FIRST", "TERMS_URL", "VERSION", "accept", "accepted", "shown"]
