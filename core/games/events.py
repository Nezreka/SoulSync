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


#: the events a person would want to hear about, as the bell says them (music
#: and video put their downloads in the same activity feed; games didn't)
_BELL = {
    "games_download_unchecked": ("Game downloaded", "{title}{system}: filed without DAT verification"),
    "games_download_verified": ("Game downloaded", "{title}{system}: verified and filed"),
    "games_download_failed": ("Game download failed", "{title}{system}: {reason}"),
    # the guards (core/games/acq_guard.py): a wish out of attempts, and the
    # breaker pausing every games download
    "games_wish_stopped": ("Game wish stopped", "{title}{system}: {reason}"),
    "games_downloads_paused": ("Game downloads paused", "{reason}"),
}


def _ring_bell(event_type: str, data: dict[str, Any]) -> None:
    said = _BELL.get(event_type)
    if said is None:
        return
    title = str(data.get("title") or "A game")
    system = str(data.get("system") or "").upper()
    subtitle = said[1].format(
        title=title,
        system=f" ({system})" if system else "",
        reason=str(data.get("reason") or "every source was tried"),
    )
    try:
        from core.runtime_state import add_activity_item

        add_activity_item("", said[0], subtitle, "Now")
    except Exception:
        logger.debug("games event %s not put in the activity feed", event_type, exc_info=True)


def publish(event_type: str, data: dict[str, Any] | None = None) -> None:
    _ring_bell(event_type, data or {})
    try:
        from core.app_events import publish as _publish

        _publish(event_type, data or {})
    except Exception:
        logger.debug("games event %s not published", event_type, exc_info=True)
