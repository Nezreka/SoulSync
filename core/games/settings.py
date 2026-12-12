"""Games service credentials + setup state (P1a).

Where the credentials live: the games DB's own ``game_settings`` store,
read through :class:`GamesDatabase` get/set_setting — the video side's
idiom (its TMDB/TVDB keys live in ``video_settings`` and its clients are
built from that store; see core/video/enrichment/clients.py
``build_clients``). The games pillar mirrors its template side rather
than reaching into the global config.

Required setup (docs/design-games.md §3): the IGDB (Twitch) client
credentials and the ScreenScraper account are REQUIRED — until both are
present the Games side reports a finish-setup state instead of a bare
library. :meth:`GamesSettings.setup_state` is the single source of that
verdict. Credential VALUES are never logged anywhere in this package;
only configured/missing booleans are.
"""

from __future__ import annotations

from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_settings")

# game_settings keys.
KEY_IGDB_CLIENT_ID = "igdb_client_id"
KEY_IGDB_CLIENT_SECRET = "igdb_client_secret"
KEY_SS_USER = "screenscraper_ssid"
KEY_SS_PASSWORD = "screenscraper_sspassword"
KEY_SS_DEV_ID = "screenscraper_devid"
KEY_SS_DEV_PASSWORD = "screenscraper_devpassword"

# (settings key, human label) for each REQUIRED credential, in the order
# the setup flow walks them. The ScreenScraper dev credentials are NOT
# required: they are ScreenScraper's developer-program keys (a separate
# registration), sent when present; the user's own account is the
# required piece, per the plan's ES-DE/Skraper model.
_REQUIRED = (
    (KEY_IGDB_CLIENT_ID, "IGDB client id"),
    (KEY_IGDB_CLIENT_SECRET, "IGDB client secret"),
    (KEY_SS_USER, "ScreenScraper username"),
    (KEY_SS_PASSWORD, "ScreenScraper password"),
)


class GamesSettings:
    """Credential access for the games metadata services."""

    def __init__(self, db: GamesDatabase):
        self.db = db

    def _get(self, key: str) -> str | None:
        value = self.db.get_setting(key)
        if value is None:
            return None
        value = str(value).strip()
        return value or None

    # ── IGDB (Twitch app credentials, user-supplied) ────────────────────
    @property
    def igdb_client_id(self) -> str | None:
        return self._get(KEY_IGDB_CLIENT_ID)

    @property
    def igdb_client_secret(self) -> str | None:
        return self._get(KEY_IGDB_CLIENT_SECRET)

    @property
    def igdb_configured(self) -> bool:
        return bool(self.igdb_client_id and self.igdb_client_secret)

    # ── ScreenScraper (the user's own account + optional dev keys) ──────
    @property
    def screenscraper_user(self) -> str | None:
        return self._get(KEY_SS_USER)

    @property
    def screenscraper_password(self) -> str | None:
        return self._get(KEY_SS_PASSWORD)

    @property
    def screenscraper_dev_id(self) -> str | None:
        return self._get(KEY_SS_DEV_ID)

    @property
    def screenscraper_dev_password(self) -> str | None:
        return self._get(KEY_SS_DEV_PASSWORD)

    @property
    def screenscraper_configured(self) -> bool:
        return bool(self.screenscraper_user and self.screenscraper_password)

    # ── setup state ─────────────────────────────────────────────────────
    def setup_state(self) -> dict:
        """The finish-setup verdict: what is still missing, if anything.

        Returns ``{"ready": bool, "missing": [labels], "configured":
        {service: bool}}`` — labels are human names for the setup UI,
        never values.
        """
        missing = [label for key, label in _REQUIRED if not self._get(key)]
        state = {
            "ready": not missing,
            "missing": missing,
            "configured": {
                "igdb": self.igdb_configured,
                "screenscraper": self.screenscraper_configured,
            },
        }
        logger.debug(
            "Games setup state: ready=%s missing=%s", state["ready"], state["missing"],
        )
        return state
