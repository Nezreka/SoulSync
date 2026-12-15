"""Games events for the automation engine and notifications.

The games side declares six triggers (core/automation/blocks.py: Game Verified
& Filed, Game Download Failed, ROM Folder Imported, Games Wishlist Processed,
Games Watchlist Scan Done, Game Saves Backed Up); nothing fired them, so an
automation built on one never ran. They publish through core.app_events, the
bus web_server already relays to the engine: core/games never imports the
engine. Best-effort and cheap: with no forwarder (tests, early startup) it's a
no-op, and a failing subscriber never breaks the seam that published.
"""

from __future__ import annotations

from typing import Any

from utils.logging_config import get_logger

logger = get_logger("games_events")


def publish(event_type: str, data: dict[str, Any] | None = None) -> None:
    try:
        from core.app_events import publish as _publish

        _publish(event_type, data or {})
    except Exception:
        logger.debug("games event %s not published", event_type, exc_info=True)
