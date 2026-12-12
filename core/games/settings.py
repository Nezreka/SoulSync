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

# Folder settings (not secrets — the setup/settings surfaces show these
# values back; credentials above never leave the store).
KEY_LIBRARY_FOLDER = "library_folder"
KEY_BIOS_FOLDER = "bios_root_folder"
KEY_DAT_FOLDER = "dat_folder"

# The credential fields: values are stored EXACTLY as typed — leading
# or trailing whitespace can be part of a password, so a save never
# trims them. (Folder fields below are paths, not secrets, and keep
# the usual trim.)
_CREDENTIAL_FIELDS = frozenset({
    "igdb_client_id",
    "igdb_client_secret",
    "screenscraper_user",
    "screenscraper_password",
    "screenscraper_dev_id",
    "screenscraper_dev_password",
})

# API field name → game_settings key, for every field the settings
# surface may write. The API names are the friendly ones the setup flow
# shows; the stored keys keep the services' own names (ssid/sspassword
# are ScreenScraper's parameter names).
_API_FIELDS = {
    "igdb_client_id": KEY_IGDB_CLIENT_ID,
    "igdb_client_secret": KEY_IGDB_CLIENT_SECRET,
    "screenscraper_user": KEY_SS_USER,
    "screenscraper_password": KEY_SS_PASSWORD,
    "screenscraper_dev_id": KEY_SS_DEV_ID,
    "screenscraper_dev_password": KEY_SS_DEV_PASSWORD,
    "library_folder": KEY_LIBRARY_FOLDER,
    "bios_folder": KEY_BIOS_FOLDER,
    "dat_folder": KEY_DAT_FOLDER,
}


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
        value = str(value)
        # Blank and whitespace-only values count as unset; anything
        # with real content comes back VERBATIM — a credential's
        # surrounding whitespace may be significant, and the services
        # must receive the value exactly as the user typed it.
        return value if value.strip() else None

    def update(self, values: dict) -> list[str]:
        """Write the settings fields present in ``values`` (API names).

        A present field is written as given — an empty string clears
        it; an absent field is left alone (the video config save's
        put_key rule). Unknown fields are ignored. Returns the API
        names actually written. Values are never logged.

        Credential values are stored exactly as typed (never trimmed:
        whitespace can be part of a password). Folder values are paths
        and are trimmed as usual.
        """
        written = []
        for field, key in _API_FIELDS.items():
            if field in values:
                raw = values.get(field)
                value = "" if raw is None else str(raw)
                if field not in _CREDENTIAL_FIELDS:
                    value = value.strip()
                self.db.set_setting(key, value)
                written.append(field)
        return written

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

    # ── folders (user-mapped locations, §4 settings / §9 BIOS) ─────────
    @property
    def library_folder(self) -> str | None:
        """Where verified dumps are filed (the import destination)."""
        return self._get(KEY_LIBRARY_FOLDER)

    @property
    def bios_folder(self) -> str | None:
        """The user's BIOS root folder (one subfolder per system, §9)."""
        return self._get(KEY_BIOS_FOLDER)

    @property
    def dat_folder(self) -> str | None:
        """Where the user's DAT files live, when they keep their own."""
        return self._get(KEY_DAT_FOLDER)

    def folders(self) -> dict:
        """The folder settings as one dict (values, never credentials)."""
        return {
            "library_folder": self.library_folder,
            "bios_folder": self.bios_folder,
            "dat_folder": self.dat_folder,
        }

    def credential_flags(self) -> dict:
        """Which credential fields hold a value — booleans only.

        The settings API reports configuration this way: a credential
        value is write-only over the API and is never read back out.
        """
        return {
            "igdb_client_id": bool(self.igdb_client_id),
            "igdb_client_secret": bool(self.igdb_client_secret),
            "screenscraper_user": bool(self.screenscraper_user),
            "screenscraper_password": bool(self.screenscraper_password),
            "screenscraper_dev_id": bool(self.screenscraper_dev_id),
            "screenscraper_dev_password": bool(self.screenscraper_dev_password),
        }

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
