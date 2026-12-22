"""Event notifications (arr-parity P11): video Connections.

Radarr's "Connections": tell me when something happens. The video event bus
already publishes every moment worth telling (grab imported, upgrade landed,
import needs attention, download failed, wishlist/watchlist adds). This
module is a second bus forwarder that fans those events out to configured
connections.

the channels are the automation ones (core/notify/channels.py), so a
connection can be any of them:

  · discord     a Discord webhook URL
  · webhook     any URL; receives the raw {event, message, data} JSON
  · telegram    bot token + chat id
  · ntfy        topic, optional server and access token
  · gotify      server + application token
  · pushbullet  access token

every note goes through the outbox (core/notify/outbox.py): written down,
sent by the outbox worker, retried with backoff, dead-lettered with the
reason. the Automations Activity view on the video side lists what didn't go
out.

Connections live in video_settings['notify_connections']: {id, name, type,
url | token | chat_id | server | topic | priority, events, enabled}. urls
and tokens are encrypted at rest (core/notify/vault.py), a config saved
before that is encrypted on start by migrate_connections.
"""

from __future__ import annotations

import json
import threading
from typing import Any, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

from core.notify import channels, vault

logger = get_logger("video.notifications")

_KEY = "notify_connections"
TYPES = ("discord", "webhook", "telegram", "ntfy", "gotify", "pushbullet")
EVENTS = (
    "video_download_completed", "video_upgrade_completed",
    "video_import_failed", "video_download_failed",
    "video_wishlist_item_added", "video_watchlist_added",
)
_EVENT_LABEL = {
    "video_download_completed": "✅ Imported",
    "video_upgrade_completed": "⬆️ Upgraded",
    "video_import_failed": "⚠️ Needs manual import",
    "video_download_failed": "❌ Download failed",
    "video_wishlist_item_added": "⭐ Wishlisted",
    "video_watchlist_added": "👁 Following",
}
MAX_CONNECTIONS = 16

# the stored fields that are secrets
SECRET_KEYS = ("url", "token")


class MaskedSecretLost(ValueError):
    """a masked url or token came back for a connection that has none saved"""


# ── config store ──────────────────────────────────────────────────────────────

def _http(value: str) -> bool:
    return value.startswith(("http://", "https://"))


def normalize_connection(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    ctype = str(raw.get("type") or "").strip().lower()
    if ctype not in TYPES:
        return None
    url = str(raw.get("url") or "").strip()
    token = str(raw.get("token") or "").strip()
    chat_id = str(raw.get("chat_id") or "").strip()
    server = str(raw.get("server") or "").strip()
    topic = str(raw.get("topic") or "").strip().lstrip("/")
    if ctype in ("discord", "webhook") and not _http(url):
        return None
    if ctype == "telegram" and (not token or not chat_id):
        return None
    if ctype == "ntfy" and (not topic or (server and not _http(server))):
        return None
    if ctype == "gotify" and (not _http(server) or not token):
        return None
    if ctype == "pushbullet" and not token:
        return None
    priority = raw.get("priority")
    try:
        priority = int(priority) if priority not in (None, "") else None
    except (TypeError, ValueError):
        priority = None
    if priority is not None:
        priority = max(1, min(5, priority)) if ctype == "ntfy" else max(0, min(10, priority))
    events = [e for e in (raw.get("events") or []) if e in EVENTS]
    cid = raw.get("id")
    return {"id": int(cid) if isinstance(cid, (int, float)) and int(cid) >= 1 else None,
            "name": (str(raw.get("name") or "").strip() or ctype)[:80],
            "type": ctype, "url": url[:500], "token": token[:200], "chat_id": chat_id[:64],
            "server": server[:300], "topic": topic[:120], "priority": priority,
            "events": events or list(EVENTS[:4]),   # default: the four download outcomes
            "enabled": raw.get("enabled", True) is not False}


def _read_rows(db) -> List[Dict[str, Any]]:
    try:
        rows = json.loads(db.get_setting(_KEY) or "[]")
    except (ValueError, TypeError):
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _decrypted(row: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(row)
    for k in SECRET_KEYS:
        if out.get(k):
            out[k] = vault.decrypt(out[k])
    return out


def _encrypted(conn: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(conn)
    for k in SECRET_KEYS:
        if out.get(k):
            out[k] = vault.encrypt(out[k])
    return out


def _write_rows(db, rows: List[Dict[str, Any]]) -> None:
    db.set_setting(_KEY, json.dumps([_encrypted(r) for r in rows[:MAX_CONNECTIONS]]))


def load_connections(db) -> List[Dict[str, Any]]:
    """every saved connection, secrets decrypted (for sending, never for the api)"""
    out = []
    for r in _read_rows(db):
        n = normalize_connection(_decrypted(r))
        if n and n["id"]:
            out.append(n)
    return out


def masked(conn: Dict[str, Any]) -> Dict[str, Any]:
    """a connection as the api shows it: url and token masked"""
    out = dict(conn)
    for k in SECRET_KEYS:
        if out.get(k):
            out[k] = vault.mask(out[k])
    return out


def _restore(raw: Dict[str, Any], saved: List[Dict[str, Any]]) -> Dict[str, Any]:
    """a masked url or token back to the saved one it stands for: the same
    connection's first, then any connection's with the same mask"""
    raw = dict(raw)
    cid = raw.get("id")
    own = [c for c in saved if cid is not None and str(c.get("id")) == str(cid)]
    for k in SECRET_KEYS:
        if not vault.is_masked(raw.get(k)):
            continue
        options = [c.get(k) for c in own] + [c.get(k) for c in saved]
        value, ok = vault.restore_field(k, raw.get(k), options)
        if not ok:
            raise MaskedSecretLost(f"The saved {'URL' if k == 'url' else 'token'} couldn't be matched. "
                                   "Type it in again.")
        raw[k] = value
    return raw


def save_connection(db, raw: Any) -> Optional[Dict[str, Any]]:
    """save one connection (new without an id). returns it with secrets in
    plain text, None for an invalid one; raises MaskedSecretLost."""
    if not isinstance(raw, dict):
        return None
    rows = load_connections(db)
    n = normalize_connection(_restore(raw, rows))
    if not n:
        return None
    if n["id"] is None:
        n["id"] = max([0] + [r["id"] for r in rows]) + 1
        rows.append(n)
    else:
        rows = [r for r in rows if r["id"] != n["id"]] + [n]
    _write_rows(db, rows)
    return n


def delete_connection(db, conn_id: Any) -> bool:
    try:
        cid = int(conn_id)
    except (TypeError, ValueError):
        return False
    rows = load_connections(db)
    kept = [r for r in rows if r["id"] != cid]
    if len(kept) == len(rows):
        return False
    _write_rows(db, kept)
    return True


def migrate_connections(db) -> int:
    """encrypt the urls and tokens still saved in plain text. runs on start,
    a no-op once done. returns how many fields changed."""
    raw = _read_rows(db)
    plain = sum(1 for r in raw for k in SECRET_KEYS
                if isinstance(r.get(k), str) and r.get(k) and not vault.is_encrypted(r[k]))
    if not plain:
        return 0
    # rewritten as stored, nothing dropped: a row that no longer validates stays too
    db.set_setting(_KEY, json.dumps([_encrypted(r) for r in raw]))
    logger.info("Encrypted %d video connection secret(s)", plain)
    return plain


# ── message shaping (pure) ────────────────────────────────────────────────────

def format_message(event_type: str, data: Dict[str, Any]) -> str:
    label = _EVENT_LABEL.get(event_type, event_type)
    data = data or {}
    title = str(data.get("title") or "?")
    bits = []
    if data.get("season") not in (None, "") and data.get("episode") not in (None, ""):
        bits.append("S%02dE%02d" % (int(data["season"]), int(data["episode"])))
    if data.get("year"):
        bits.append(str(data["year"]))
    if data.get("quality"):
        bits.append(str(data["quality"]))
    if data.get("source"):
        bits.append(str(data["source"]))
    if data.get("error"):
        bits.append(str(data["error"])[:200])
    return "%s: %s%s" % (label, title, (" (" + " · ".join(bits) + ")") if bits else "")


def channel_note(conn: Dict[str, Any], event_type: str,
                 data: Dict[str, Any]) -> Tuple[str, Dict[str, Any], Dict[str, str], Any]:
    """a connection and an event as one note for the shared channels:
    (channel, config, variables, body). the payloads stay what they always
    were: discord posts as SoulSync, telegram is plain text, the webhook gets
    the raw event."""
    msg = format_message(event_type, data)
    variables = {"message": msg}
    if (data or {}).get("image_url"):
        variables["image_url"] = str(data["image_url"])     # telegram shows the poster
    t = conn["type"]
    prio = conn.get("priority")
    if t == "discord":
        return ("discord_webhook", {"webhook_url": conn["url"], "message": "{message}",
                                    "username": "SoulSync"}, variables, None)
    if t == "telegram":
        return ("telegram", {"bot_token": conn["token"], "chat_id": conn["chat_id"],
                             "message": "{message}", "parse_mode": "", "send_photo": True}, variables, None)
    if t == "ntfy":
        cfg = {"topic": conn["topic"], "server": conn.get("server") or "",
               "token": conn.get("token") or "", "title": "SoulSync", "message": "{message}"}
        if prio is not None:
            cfg["priority"] = prio
        return ("ntfy", cfg, variables, None)
    if t == "gotify":
        cfg = {"server": conn["server"], "token": conn["token"], "title": "SoulSync",
               "message": "{message}"}
        if prio is not None:
            cfg["priority"] = prio
        return ("gotify", cfg, variables, None)
    if t == "pushbullet":
        return ("pushbullet", {"access_token": conn["token"], "title": "SoulSync",
                               "message": "{message}"}, variables, None)
    # generic webhook: the raw event, for people building their own
    return ("webhook", {"url": conn["url"]}, variables,
            {"event": event_type, "message": msg, "data": data})


# ── dispatch ──────────────────────────────────────────────────────────────────

def _send(conn: Dict[str, Any], event_type: str, data: Dict[str, Any]) -> Tuple[bool, str]:
    """one send, right now, no outbox (the Test button). (ok, why not)"""
    channel, config, variables, body = channel_note(conn, event_type, data or {})
    try:
        channels.deliver(channel, config, variables, False, body)
        return True, ""
    except Exception as e:  # noqa: BLE001 - reported to whoever pressed Test
        why = channels.redact(str(e), vault.config_secrets(channel, config))
        logger.warning("notification %r failed: %s", conn.get("name"), why)
        return False, why


def _enqueue(conn: Dict[str, Any], event_type: str, data: Dict[str, Any]) -> None:
    from core.notify.outbox import get_outbox
    channel, config, variables, body = channel_note(conn, event_type, data)
    try:
        get_outbox().enqueue(channel, config, variables, body=body, source="video",
                             source_id=conn.get("id"), source_name=conn.get("name") or "",
                             side="video", profile_id=1)
    except Exception as e:  # noqa: BLE001 - the outbox is busy: send once, no retry
        logger.warning("outbox unavailable for %r, sending once: %s", conn.get("name"), e)
        _send(conn, event_type, data)


def handle_event(event_type: str, data: Dict[str, Any]) -> None:
    """The bus forwarder: hand the event to the outbox for each subscribed
    connection, on a daemon thread (publishers must stay synchronous-cheap)."""
    if event_type not in EVENTS:
        return
    try:
        from api.video import get_video_db
        conns = [c for c in load_connections(get_video_db())
                 if c["enabled"] and event_type in c["events"]]
    except Exception:   # noqa: BLE001 - a notification must never break a publisher
        # ...but it must not vanish silently either. Without this, a failed
        # connection lookup makes every notification for the event disappear
        # with zero trace, which is indistinguishable from "nobody subscribed".
        logger.debug("notify %s: connection lookup failed", event_type, exc_info=True)
        return
    if not conns:
        return

    def _fan_out():
        for c in conns:
            _enqueue(c, event_type, data or {})

    threading.Thread(target=_fan_out, daemon=True, name="video-notify").start()


def test_connection(conn_raw: Any, db=None) -> Tuple[bool, str]:
    """Fire a test message at an (unsaved) connection config. a masked url
    or token is the saved one, so a saved connection tests as saved."""
    if not isinstance(conn_raw, dict):
        return False, "Not a connection."
    try:
        restored = _restore(conn_raw, load_connections(db) if db is not None else [])
    except MaskedSecretLost as e:
        return False, str(e)
    conn = normalize_connection(restored)
    if not conn:
        return False, "A connection needs a valid target."
    return _send(conn, "video_download_completed",
                 {"title": "SoulSync test notification", "quality": "it works"})
