"""ScreenScraper client — the catalog's primary art source (P1a).

Docs/design-games.md §3 layer 2: boxart by region, 3D boxes, wheels,
screenshots, fanart, manuals. Its decisive feature for this design is
lookup *by ROM hash*: the layer-1 hash that identified a dump fetches
its art directly, no name matching involved. Accounts are the user's
own (the plan's ES-DE/Skraper model, §12) — ssid/sspassword are the
required credentials; the developer-program keys (devid/devpassword)
are a separate registration and are sent when the user has them.

Same client shape as core/games/igdb.py and the video enrichment
clients: ``enabled``, timeouts, transient retries, typed errors raised
(never a silent None); None means the source answered "no such game".
"""

from __future__ import annotations

import time

from core.games.errors import (
    AuthError,
    GamesClientError,
    HttpError,
    NetworkError,
    NotConfiguredError,
    redact,
)
from utils.logging_config import get_logger

logger = get_logger("games_screenscraper")

API_URL = "https://www.screenscraper.fr/api2/jeuInfos.php"
SOFTNAME = "SoulSync"

# ScreenScraper's numeric system ids for the systems the catalog knows.
# Only ids verified against the API's system list belong here; an
# unmapped system raises rather than guessing an id.
SYSTEM_IDS = {
    "snes": 4,
    "nes": 3,
    "gb": 9,
    "gba": 12,
}

# DAT region text → ScreenScraper region code (media/noms carry these).
_REGION_CODES = {
    "usa": "us",
    "us": "us",
    "europe": "eu",
    "eu": "eu",
    "japan": "jp",
    "jp": "jp",
    "world": "wor",
}

# ScreenScraper media types → the catalog's art kinds.
_MEDIA_KINDS = {
    "box-2D": "boxart",
    "box-3D": "boxart_3d",
    "wheel": "wheel",
    "screen": "screenshot",
    "fanart": "fanart",
    "title": "title_screen",
    "manuel": "manual",
}

DEFAULT_MIN_INTERVAL = 0.60  # per-user quotas are modest; be polite
_TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
_MAX_RETRIES = 2


def _region_code(region: str | None) -> str | None:
    if not region:
        return None
    return _REGION_CODES.get(region.strip().lower())


def _pick_media(medias: list, wanted_region: str | None) -> dict:
    """{kind: url} from a jeu's media list, preferring one region's art."""
    by_kind: dict[str, list[dict]] = {}
    for media in medias:
        if not isinstance(media, dict):
            continue
        kind = _MEDIA_KINDS.get(str(media.get("type") or ""))
        if kind and media.get("url"):
            by_kind.setdefault(kind, []).append(media)
    preference = [r for r in (wanted_region, "wor", "us", "eu", "jp") if r]
    art: dict[str, str] = {}
    for kind, entries in by_kind.items():
        chosen = None
        for region in preference:
            chosen = next((e for e in entries if e.get("region") == region), None)
            if chosen is not None:
                break
        art[kind] = str((chosen or entries[0])["url"])
    return art


def _parse_jeu(jeu: dict, region: str | None) -> dict:
    """One ScreenScraper jeu object → {id, name, art: {kind: url}}."""
    name = None
    noms = [n for n in (jeu.get("noms") or []) if isinstance(n, dict)]
    wanted = _region_code(region)
    for nom in noms:
        if wanted and nom.get("region") == wanted and nom.get("text"):
            name = str(nom["text"])
            break
    if name is None and noms:
        name = str(noms[0].get("text") or "") or None
    return {
        "screenscraper_id": jeu.get("id"),
        "name": name,
        "art": _pick_media(jeu.get("medias") or [], region),
    }


class ScreenScraperClient:
    """ScreenScraper lookups over the user's own account."""

    def __init__(
        self,
        user: str | None,
        password: str | None,
        *,
        dev_id: str | None = None,
        dev_password: str | None = None,
        http=None,
        sleeper=time.sleep,
        min_interval: float = DEFAULT_MIN_INTERVAL,
    ):
        self.user = user or None
        self.password = password or None
        self.dev_id = dev_id or None
        self.dev_password = dev_password or None
        if http is None:
            import requests

            http = requests
        self._http = http
        self._sleeper = sleeper
        self._min_interval = float(min_interval)
        self._last_call_at = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.user and self.password)

    def check(self) -> None:
        """one lookup with the saved account ("no such game" is an answer too).
        raises what's wrong with it"""
        self._jeu_infos("snes", {"romnom": "Super Mario World (USA).sfc"})

    @staticmethod
    def supports_system(system: str) -> bool:
        """Whether ScreenScraper lookups exist for a catalog system.

        An unmapped system is a capability gap, not a source failure:
        callers check this first and skip the source quietly instead
        of recording an error against the game.
        """
        return system in SYSTEM_IDS

    def _throttle(self) -> None:
        wait = self._min_interval - (time.monotonic() - self._last_call_at)
        if wait > 0:
            self._sleeper(wait)
        self._last_call_at = time.monotonic()

    def _jeu_infos(self, system: str, extra: dict) -> dict | None:
        """One jeuInfos call → the parsed jeu, or None when not found."""
        if not self.enabled:
            raise NotConfiguredError("ScreenScraper account is not configured")
        system_id = SYSTEM_IDS.get(system)
        if system_id is None:
            raise GamesClientError(f"no ScreenScraper system id for {system!r}")
        params = {
            "softname": SOFTNAME,
            "output": "json",
            "ssid": self.user,
            "sspassword": self.password,
            "systemeid": system_id,
            "romtype": "rom",
            **extra,
        }
        if self.dev_id and self.dev_password:
            params["devid"] = self.dev_id
            params["devpassword"] = self.dev_password
        response = None
        last_error: Exception | None = None
        for attempt in range(_MAX_RETRIES + 1):
            self._throttle()
            try:
                response = self._http.request("GET", API_URL, params=params, timeout=20)
            except Exception as error:
                # The transport's message embeds the request URL —
                # credentials ride in its query string, so the wrapped
                # error is scrubbed before it can be logged or stored.
                last_error = NetworkError(
                    redact(f"ScreenScraper request failed: {error}")
                )
                response = None
            else:
                if response.status_code not in _TRANSIENT_STATUSES:
                    break
                last_error = HttpError(
                    f"ScreenScraper answered HTTP {response.status_code}",
                    response.status_code,
                )
                response = None
            if attempt < _MAX_RETRIES:
                self._sleeper(0.5 * (attempt + 1))
        if response is None:
            assert last_error is not None
            raise last_error
        if response.status_code == 404:
            return None
        if response.status_code in (401, 403):
            raise AuthError(
                f"ScreenScraper rejected the account (HTTP {response.status_code})"
            )
        if response.status_code == 430:
            # 430 is ScreenScraper's quota/rate-limit answer, not an
            # auth rejection: the account is fine, it is out of calls.
            raise HttpError(
                "ScreenScraper quota reached for this account (HTTP 430)",
                response.status_code,
            )
        if response.status_code != 200:
            raise HttpError(
                f"ScreenScraper answered HTTP {response.status_code}",
                response.status_code,
            )
        try:
            payload = response.json() or {}
        except ValueError:
            raise HttpError("ScreenScraper answered a non-JSON body", 200) from None
        jeu = ((payload.get("response") or {}).get("jeu") or None)
        if not isinstance(jeu, dict) or not jeu:
            return None
        return jeu

    def lookup_by_hash(
        self,
        system: str,
        *,
        md5: str | None = None,
        sha1: str | None = None,
        crc32: str | None = None,
        rom_name: str | None = None,
        rom_size: int | None = None,
        region: str | None = None,
    ) -> dict | None:
        """Art for one dump, found by its layer-1 hashes.

        Returns ``{"screenscraper_id", "name", "art": {kind: url}}`` or
        None when ScreenScraper knows no game for those hashes.
        """
        if not (md5 or sha1 or crc32):
            raise GamesClientError("hash lookup needs at least one hash")
        extra: dict = {}
        if md5:
            extra["md5"] = md5
        if sha1:
            extra["sha1"] = sha1
        if crc32:
            extra["crc"] = crc32
        if rom_name:
            extra["romnom"] = rom_name
        if rom_size is not None:
            extra["romtaille"] = rom_size
        jeu = self._jeu_infos(system, extra)
        if jeu is None:
            logger.debug("ScreenScraper: no game for the given hashes (%s)", system)
            return None
        return _parse_jeu(jeu, region)

    def lookup_by_name(
        self, system: str, rom_name: str, *, region: str | None = None
    ) -> dict | None:
        """Art for one dump, found by its canonical rom name (fallback)."""
        jeu = self._jeu_infos(system, {"romnom": rom_name})
        if jeu is None:
            return None
        return _parse_jeu(jeu, region)
