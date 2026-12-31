"""telling the people who run MetaSync that something isn't right: a person, a
shared playlist, or messages. the one who's reported never hears of it.

a report about messages holds the ones the reader ticked and nothing else.
MetaSync can't open a message itself, and its texts are in no log here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.player import playlist_catalog as CAT
from core.social import metasync_social as MS
from core.social.message_store import Store

REASONS = {
    "spam": "Spam or a scam",
    "harassment": "Harassment or threats",
    "hate": "Hate",
    "sexual": "Sexual content",
    "violence": "Violence",
    "child_safety": "Harms a child",
    "impersonation": "Pretends to be somebody else",
    "copyright": "It isn't theirs to share",
    "other": "Something else",
}
NOTE_MAX = 500
MESSAGES_MAX = 10


class Bad(ValueError):
    """the report isn't one yet. str() is the sentence for the page"""


def reasons() -> List[Dict[str, str]]:
    return [{"id": k, "words": v} for k, v in REASONS.items()]


def _told(reason: Any, note: Any) -> Dict[str, Any]:
    if reason not in REASONS:
        raise Bad("Pick what's wrong first.")
    note = str(note or "").replace("\r\n", "\n").strip() if isinstance(note, (str, type(None))) else ""
    # metasync counts like a browser: an emoji is two
    if len(note.encode("utf-16-le")) // 2 > NOTE_MAX:
        raise Bad(f"The note has room for {NOTE_MAX} characters.")
    said: Dict[str, Any] = {"reason": reason}
    if note:
        said["note"] = note
    return said


def _send(player_db: Any, config: Any, profile_id: int, body: Dict[str, Any]) -> Dict[str, Any]:
    row = player_db.get_social_profile(int(profile_id)) or {}
    if row.get("sin_profile_id"):
        body["profile_key"] = row["profile_key"]
    ok, answer = MS._call(config, "POST", "/local/social/reports", json=body, timeout=CAT.TIMEOUT)
    return {"ok": True} if ok else MS.too_old(answer)


def person(player_db: Any, config: Any, profile_id: int, handle: str, reason: Any, note: Any) -> Dict[str, Any]:
    return _send(player_db, config, profile_id, {"kind": "profile", "handle": handle, **_told(reason, note)})


def playlist(player_db: Any, config: Any, profile_id: int, catalog_id: str, reason: Any, note: Any) -> Dict[str, Any]:
    return _send(player_db, config, profile_id, {"kind": "playlist", "playlist_id": catalog_id, **_told(reason, note)})


def messages(player_db: Any, config: Any, profile_id: int, peer: Dict[str, Any], ids: Any,
             reason: Any, note: Any) -> Dict[str, Any]:
    """the ticked ones, out of this server's own copy: what a page sends as a
    message's text is nobody's word for it"""
    said = _told(reason, note)
    wanted: List[str] = list(dict.fromkeys(str(i) for i in ids)) if isinstance(ids, list) else []
    if not wanted:
        raise Bad("Tick the messages it's about.")
    if len(wanted) > MESSAGES_MAX:
        raise Bad(f"Up to {MESSAGES_MAX} messages go along with a report.")
    store = Store(player_db)
    found: List[Optional[Dict[str, Any]]] = [store.message(profile_id, i) for i in wanted]
    picked = [m for m in found if m and m["peer_id"] == peer["peer_id"] and m["kind"] == "text"]
    if len(picked) != len(wanted):
        raise Bad("One of those messages isn't here any more.")
    picked.sort(key=lambda m: m["n"])
    return _send(player_db, config, profile_id, {
        "kind": "messages", "handle": peer["handle"], **said,
        "messages": [{"mine": m["direction"] == "out", "text": m["body"],
                      "sent_at": datetime.fromtimestamp(m["sent_at"], timezone.utc).isoformat()} for m in picked]})


__all__ = ["Bad", "MESSAGES_MAX", "NOTE_MAX", "REASONS", "messages", "person", "playlist", "reasons"]
