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
KEY_IMPORT_FOLDER = "import_folder"
KEY_BIOS_FOLDER = "bios_root_folder"
KEY_DAT_FOLDER = "dat_folder"

# P2 acquisition & organization settings (non-secrets, all have defaults).
KEY_REGION_PREFERENCE = "region_preference_order"
KEY_ORGANIZATION_TEMPLATE = "organization_template"
# extra folders / globs / extensions a ROM scan skips (#2741)
KEY_SCAN_EXCLUSIONS = "scan_exclusions"
KEY_COLON_REPLACEMENT = "colon_replacement"
KEY_DISC_FORMAT_PREFERENCE = "disc_format_preference"
KEY_ACQUISITION_SOURCES = "acquisition_sources"
KEY_SEED_RATIO_GOAL = "seed_ratio_goal"
KEY_SEED_TIME_GOAL_HOURS = "seed_time_goal_hours"
KEY_SEED_REMOVE_DATA = "seed_remove_data"
KEY_SEED_OVERRIDES = "seed_overrides"
# a collection's own folder names -> console codes ("" skips a folder) (#2740)
KEY_PLATFORM_FOLDER_MAP = "platform_folder_map"
KEY_AUTO_CLEAR_EXTRACTED_SETS = "auto_clear_extracted_sets"
# a stuck torrent: how long before the next release is tried (core/games/stall.py)
KEY_STALL_METADATA_MINUTES = "stall_metadata_minutes"
KEY_STALL_DEAD_MINUTES = "stall_dead_minutes"
KEY_STALL_MIN_KBPS = "stall_min_kbps"
KEY_STALL_MAX_ETA_DAYS = "stall_max_eta_days"
KEY_STALL_MAX_ATTEMPTS = "stall_max_attempts"

# P3/P4 play, cores, saves, concurrency & optional user-supplied TURN (§6, §12).
KEY_CORES_FOLDER = "cores_folder"
KEY_SAVES_FOLDER = "saves_folder"
KEY_MAX_CONCURRENT_SESSIONS = "max_concurrent_sessions"
KEY_DEFAULT_RUN_AHEAD = "default_run_ahead_tier1"
KEY_TURN_URL = "turn_url"
KEY_TURN_USERNAME = "turn_username"
KEY_TURN_CREDENTIAL = "turn_credential"
KEY_TURN_SECRET = "turn_secret"
# a stream through Docker's bridge network (#2852): the UDP ports the game host
# streams from (published on the container) and the address a device reaches
# them at; blank: the request's own address (core/games/stream_network.py)
KEY_STREAM_UDP_PORTS = "stream_udp_ports"
KEY_STREAM_ADVERTISE_ADDRESS = "stream_advertise_address"
# how a game looks and starts: the stream's height (its bitrate follows),
# 3D cores rendering above their console's resolution, the console's own
# start-up intro (PlayStation logo, PS2 towers) instead of skipping it
KEY_HIGH_QUALITY_STREAM = "high_quality_stream"
KEY_STREAM_RESOLUTION = "stream_resolution"
KEY_REMOTE_PLAY_QUALITY = "remote_play_quality"
KEY_REMOTE_PLAY_FPS = "remote_play_fps"
KEY_REMOTE_PLAY_RESOLUTION = "remote_play_resolution"
KEY_REMOTE_PLAY_HDR = "remote_play_hdr"
KEY_REMOTE_PLAY_SURROUND = "remote_play_surround"
KEY_ENHANCED_GRAPHICS = "enhanced_graphics"
KEY_CONSOLE_INTRO = "console_intro"
KEY_REMOTE_PLAY_DEVICES = "remote_play_devices"

DEFAULT_REGION_PREFERENCE = "USA,World,Europe,Japan"
DEFAULT_ORGANIZATION_TEMPLATE = "$system/$rom"
DEFAULT_COLON_REPLACEMENT = "delete"
DEFAULT_DISC_FORMAT_PREFERENCE = "chd"
DEFAULT_ACQUISITION_SOURCES = "torrent,usenet,soulseek"
DEFAULT_MAX_CONCURRENT_SESSIONS = 2
DEFAULT_STREAM_RESOLUTION = 1080
VALID_STREAM_RESOLUTIONS = (720, 1080, 1440)
DEFAULT_REMOTE_PLAY_QUALITY = "auto"
VALID_REMOTE_PLAY_QUALITIES = ("auto", "standard", "high", "max")
REMOTE_PLAY_QUALITY_KBPS = {
    "standard": 15000,
    "high": 30000,
    "max": 50000,
}
# each is for 1080 lines. a larger picture gets more, though not as much more
# as it has pixels: they're each like the next one
REMOTE_PLAY_LARGER = {1440: 1.5, 2160: 2.4}
MOST_REMOTE_PLAY_KBPS = 150_000
# what a picture with this many lines needs at 60 fps to still look like one.
# with less it comes smaller: a sharp 1440p beats a smeared 4K
REMOTE_PLAY_LEAST_KBPS = {2160: 35_000, 1440: 16_000, 1080: 8_000}
LEAST_REMOTE_PLAY_KBPS = 4_000
DEFAULT_REMOTE_PLAY_WAN_CAP_KBPS = 10000
# the lines a PC (720 and 1080: a PlayStation too) is asked for. 0: as many as
# the screen it's played on has
DEFAULT_REMOTE_PLAY_RESOLUTION = 0
VALID_REMOTE_PLAY_RESOLUTIONS = (0, 720, 1080, 1440, 2160)
# the most frames a second a PC is asked for (a PlayStation gives 60): a
# screen that shows fewer is sent fewer
DEFAULT_REMOTE_PLAY_FPS = 60
VALID_REMOTE_PLAY_FPS = (60, 90, 120)


def remote_play_lines_for(kbps: int, lines: int, fps: int = 60) -> int:
    """the largest picture of up to ``lines`` that ``kbps`` is enough for"""
    worth = (1 + min(fps, 120) / 60) / 2 if fps > 60 else 1.0
    best = lines
    for size, least in REMOTE_PLAY_LEAST_KBPS.items():
        if best < size:
            continue
        if kbps >= least * worth:
            return best
        best = next((s for s in REMOTE_PLAY_LEAST_KBPS if s < size), 720)
    return best


def easier_remote_play(
    lines: int, kbps: int, *, got_kbps: int = 0, sent_kbps: int = 0, fps: int = 60,
) -> tuple[int, int] | None:
    """(lines, kbps) for a PC's stream the network didn't carry, or None when it
    is as small as it gets. where a good part of what was sent never arrived,
    what did is how much fits through. otherwise something disturbs it, and
    with less on the way less gets lost"""
    full = 0 < got_kbps < sent_kbps * 0.85
    if got_kbps <= 0 and sent_kbps <= 0:
        # Delay-only feedback has no capacity estimate. Start gently so a
        # full-resolution picture can survive without a blind 40% cut.
        less = kbps * 0.85
    else:
        less = min(got_kbps * 0.8 if full else kbps * 0.6, kbps * 0.8)
    now = max(LEAST_REMOTE_PLAY_KBPS, int(less))
    if now >= kbps * 0.95:
        return None
    return remote_play_lines_for(now, lines, fps), now


def resolve_remote_play_bitrate_kbps(
    quality: str | None,
    *,
    client_is_lan: bool,
    prefer_hevc: bool,
    remote_cap_kbps: int | None = None,
    base_kbps: int | None = None,
    fps: int = 60,
    height: int = 1080,
    device_max_kbps: int | None = None,
) -> int:
    """Resolve target bitrate (kbps) for PS5/PS4/PC Remote Play.

    - Auto picks High (30 Mbps) on LAN when HEVC is negotiated, else Standard (15 Mbps).
    - Standard / High / Max pick 15 / 30 / 50 Mbps on LAN, more above 1080 lines
      (4K: 36 / 72 / 120).
    - Above 60 fps each is worth more (120 fps: half again): twice the pictures,
      each closer to the last.
    - Never more than the device says it can take (its decoder, its Wi-Fi).
    - Remote (WAN) sessions NEVER exceed the configured remote cap (or 10 Mbps default).
    """
    mode = str(quality or DEFAULT_REMOTE_PLAY_QUALITY).strip().lower()
    if mode not in VALID_REMOTE_PLAY_QUALITIES:
        mode = DEFAULT_REMOTE_PLAY_QUALITY
    larger = max((f for h, f in REMOTE_PLAY_LARGER.items() if height >= h), default=1.0)
    if mode == "auto":
        kbps = REMOTE_PLAY_QUALITY_KBPS["high"] if (client_is_lan and prefer_hevc) else REMOTE_PLAY_QUALITY_KBPS["standard"]
        kbps = int(kbps * larger)
        # auto never goes below what the stream settings already give this
        # resolution (a 1440p pc stream is 25 Mbps, more with high quality on)
        if base_kbps:
            kbps = max(kbps, int(base_kbps))
    else:
        kbps = int(REMOTE_PLAY_QUALITY_KBPS[mode] * larger)
    if fps > 60:
        kbps = int(kbps * (1 + min(fps, 120) / 60) / 2)
    kbps = min(kbps, MOST_REMOTE_PLAY_KBPS)
    if device_max_kbps:
        # what it can't take is lost on the way, and a picture with holes is
        # worse than a softer one
        kbps = min(kbps, max(5000, int(device_max_kbps)))
    if not client_is_lan:
        cap = int(remote_cap_kbps) if (remote_cap_kbps is not None and int(remote_cap_kbps) > 0) else DEFAULT_REMOTE_PLAY_WAN_CAP_KBPS
        kbps = min(kbps, cap)
    return kbps
# Content-aware stream bitrates (kbps):
# - 2D retro games have flat color regions and stay razor-sharp at 8–12 Mbps
#   at 1080p, avoiding extra Wi-Fi serialization delay from 35 Mbps frames.
# - 3D native / enhanced scale up smoothly; HIGH_STREAM_KBPS is the explicit
#   wired-LAN max quality ceiling for 3D games.
SYSTEMS_3D = frozenset({
    "psx", "n64", "saturn", "dc", "ps2", "gc", "wii",
    "psp", "3ds", "ps3", "xbox", "xbox360",
})
RETRO_2D_BITRATE_KBPS = {720: 6000, 1080: 10000, 1440: 14000}
RETRO_2D_HIGH_KBPS = {720: 10000, 1080: 16000, 1440: 22000}
NATIVE_3D_BITRATE_KBPS = {720: 8000, 1080: 14000, 1440: 20000}
ENHANCED_3D_BITRATE_KBPS = {720: 10000, 1080: 18000, 1440: 24000}
HIGH_STREAM_KBPS = {720: 16000, 1080: 35000, 1440: 55000}
STREAM_BITRATE_KBPS = {720: 8000, 1080: 15000, 1440: 25000}
VALID_ACQUISITION_SOURCES = ("torrent", "usenet", "soulseek")
VALID_DISC_FORMATS = ("chd", "iso")

# field -> (default, low, high, integer). 0 turns a minutes rule, the speed
# floor, the ETA cap or the attempt cap off
_STALL_FIELDS = {
    "stall_metadata_minutes": (20, 0, 24 * 60, True),
    "stall_dead_minutes": (45, 0, 7 * 24 * 60, True),
    "stall_min_kbps": (1.0, 0.0, 100_000.0, False),
    "stall_max_eta_days": (0.0, 0.0, 365.0, False),
    "stall_max_attempts": (5, 0, 50, True),
}


def _stall_number(field: str, raw):
    default, low, high, integer = _STALL_FIELDS[field]
    try:
        value = float(raw) if raw is not None and str(raw).strip() != "" else float(default)
    except (TypeError, ValueError):
        value = float(default)
    value = max(float(low), min(float(high), value))
    return int(value) if integer else value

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
    "turn_credential",
    "turn_secret",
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
    "import_folder": KEY_IMPORT_FOLDER,
    "bios_folder": KEY_BIOS_FOLDER,
    "dat_folder": KEY_DAT_FOLDER,
    "region_preference_order": KEY_REGION_PREFERENCE,
    "organization_template": KEY_ORGANIZATION_TEMPLATE,
    "scan_exclusions": KEY_SCAN_EXCLUSIONS,
    "colon_replacement": KEY_COLON_REPLACEMENT,
    "disc_format_preference": KEY_DISC_FORMAT_PREFERENCE,
    "acquisition_sources": KEY_ACQUISITION_SOURCES,
    "seed_ratio_goal": KEY_SEED_RATIO_GOAL,
    "seed_time_goal_hours": KEY_SEED_TIME_GOAL_HOURS,
    "seed_remove_data": KEY_SEED_REMOVE_DATA,
    "seed_overrides": KEY_SEED_OVERRIDES,
    "platform_folder_map": KEY_PLATFORM_FOLDER_MAP,
    "auto_clear_extracted_sets": KEY_AUTO_CLEAR_EXTRACTED_SETS,
    "stall_metadata_minutes": KEY_STALL_METADATA_MINUTES,
    "stall_dead_minutes": KEY_STALL_DEAD_MINUTES,
    "stall_min_kbps": KEY_STALL_MIN_KBPS,
    "stall_max_eta_days": KEY_STALL_MAX_ETA_DAYS,
    "stall_max_attempts": KEY_STALL_MAX_ATTEMPTS,
    "cores_folder": KEY_CORES_FOLDER,
    "saves_folder": KEY_SAVES_FOLDER,
    "max_concurrent_sessions": KEY_MAX_CONCURRENT_SESSIONS,
    "default_run_ahead_tier1": KEY_DEFAULT_RUN_AHEAD,
    "turn_url": KEY_TURN_URL,
    "turn_username": KEY_TURN_USERNAME,
    "turn_credential": KEY_TURN_CREDENTIAL,
    "turn_secret": KEY_TURN_SECRET,
    "stream_udp_ports": KEY_STREAM_UDP_PORTS,
    "stream_advertise_address": KEY_STREAM_ADVERTISE_ADDRESS,
    "stream_resolution": KEY_STREAM_RESOLUTION,
    "remote_play_quality": KEY_REMOTE_PLAY_QUALITY,
    "remote_play_fps": KEY_REMOTE_PLAY_FPS,
    "remote_play_resolution": KEY_REMOTE_PLAY_RESOLUTION,
    "remote_play_hdr": KEY_REMOTE_PLAY_HDR,
    "remote_play_surround": KEY_REMOTE_PLAY_SURROUND,
    "high_quality_stream": KEY_HIGH_QUALITY_STREAM,
    "enhanced_graphics": KEY_ENHANCED_GRAPHICS,
    "console_intro": KEY_CONSOLE_INTRO,
    "remote_play_devices": KEY_REMOTE_PLAY_DEVICES,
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
                value = _normalize_setting_value(field, raw)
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
    def import_folder(self) -> str | None:
        """Where loose ROMs are dropped for verification on the Import page."""
        return self._get(KEY_IMPORT_FOLDER)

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
            "import_folder": self.import_folder,
            "bios_folder": self.bios_folder,
            "dat_folder": self.dat_folder,
        }

    # ── P3/P4 play, cores, saves & optional TURN settings ───────────────
    @property
    def cores_folder(self) -> str | None:
        return self._get(KEY_CORES_FOLDER)

    @property
    def saves_folder(self) -> str | None:
        return self._get(KEY_SAVES_FOLDER)

    @property
    def max_concurrent_sessions(self) -> int:
        raw = self._get(KEY_MAX_CONCURRENT_SESSIONS)
        try:
            return max(1, min(16, int(float(raw or DEFAULT_MAX_CONCURRENT_SESSIONS))))
        except (TypeError, ValueError):
            return DEFAULT_MAX_CONCURRENT_SESSIONS

    @property
    def default_run_ahead_tier1(self) -> bool:
        raw = self._get(KEY_DEFAULT_RUN_AHEAD)
        if raw is None:
            return True
        return raw.strip().lower() not in ("0", "false", "no", "off")

    @property
    def stream_resolution(self) -> int:
        raw = self._get(KEY_STREAM_RESOLUTION)
        try:
            value = int(float(raw)) if raw else DEFAULT_STREAM_RESOLUTION
        except (TypeError, ValueError):
            return DEFAULT_STREAM_RESOLUTION
        return value if value in VALID_STREAM_RESOLUTIONS else DEFAULT_STREAM_RESOLUTION

    @property
    def remote_play_quality(self) -> str:
        raw = (self._get(KEY_REMOTE_PLAY_QUALITY) or DEFAULT_REMOTE_PLAY_QUALITY).strip().lower()
        return raw if raw in VALID_REMOTE_PLAY_QUALITIES else DEFAULT_REMOTE_PLAY_QUALITY

    @property
    def remote_play_fps(self) -> int:
        raw = (self._get(KEY_REMOTE_PLAY_FPS) or "").strip()
        value = int(raw) if raw.isdigit() else DEFAULT_REMOTE_PLAY_FPS
        return value if value in VALID_REMOTE_PLAY_FPS else DEFAULT_REMOTE_PLAY_FPS

    @property
    def remote_play_resolution(self) -> int:
        raw = (self._get(KEY_REMOTE_PLAY_RESOLUTION) or "").strip()
        value = int(raw) if raw.isdigit() else DEFAULT_REMOTE_PLAY_RESOLUTION
        return value if value in VALID_REMOTE_PLAY_RESOLUTIONS else DEFAULT_REMOTE_PLAY_RESOLUTION

    @property
    def remote_play_hdr(self) -> bool:
        """an HDR picture for a screen that shows it"""
        return self._flag(KEY_REMOTE_PLAY_HDR, True)

    @property
    def remote_play_surround(self) -> bool:
        """a PC's surround sound for speakers that play it"""
        return self._flag(KEY_REMOTE_PLAY_SURROUND, True)

    @property
    def stream_bitrate_kbps(self) -> int:
        rates = HIGH_STREAM_KBPS if self.high_quality_stream else STREAM_BITRATE_KBPS
        return rates[self.stream_resolution]

    def stream_bitrate_for(self, system_code: str | None) -> int:
        """Content-aware bitrate ceiling (kbps) for ``system_code``."""
        res = self.stream_resolution
        code = str(system_code or "").strip().lower()
        is_3d = code in SYSTEMS_3D
        if not is_3d:
            rates = RETRO_2D_HIGH_KBPS if self.high_quality_stream else RETRO_2D_BITRATE_KBPS
            return rates[res]
        if self.high_quality_stream:
            return HIGH_STREAM_KBPS[res]
        rates = ENHANCED_3D_BITRATE_KBPS if self.enhanced_graphics else NATIVE_3D_BITRATE_KBPS
        return rates[res]

    @property
    def high_quality_stream(self) -> bool:
        return self._flag(KEY_HIGH_QUALITY_STREAM, False)

    def _flag(self, key: str, default: bool) -> bool:
        raw = self._get(key)
        if raw is None or not raw.strip():
            return default
        return raw.strip().lower() not in ("0", "false", "no", "off")

    @property
    def enhanced_graphics(self) -> bool:
        return self._flag(KEY_ENHANCED_GRAPHICS, True)

    @property
    def console_intro(self) -> bool:
        return self._flag(KEY_CONSOLE_INTRO, True)

    @property
    def remote_play_devices(self) -> bool:
        """may paired tvs and phones play the PS5 and the PC, on the profiles
        that may anyway (admins, and whoever a console is shared with)?"""
        return self._flag(KEY_REMOTE_PLAY_DEVICES, True)

    @property
    def turn_url(self) -> str | None:
        return self._get(KEY_TURN_URL)

    @property
    def turn_username(self) -> str | None:
        return self._get(KEY_TURN_USERNAME)

    @property
    def turn_credential(self) -> str | None:
        return self._get(KEY_TURN_CREDENTIAL)

    @property
    def turn_secret(self) -> str | None:
        """Shared HMAC secret for time-limited TURN credentials (coturn use-auth-secret)."""
        return self._get(KEY_TURN_SECRET)

    @property
    def turn_urls(self) -> list[str]:
        """Parse one or more TURN URLs (comma or newline separated), e.g.
        ``turn:host:3478,turns:host:443?transport=tcp``."""
        raw = self.turn_url or ""
        out: list[str] = []
        for chunk in raw.replace("\n", ",").split(","):
            u = chunk.strip()
            if u and u not in out:
                out.append(u)
        return out

    @property
    def stream_udp_ports(self) -> tuple[int, int] | None:
        """the published UDP range the game host streams from: the setting, else the env var"""
        from core.games.stream_network import env_port_range, parse_port_range

        return parse_port_range(self._get(KEY_STREAM_UDP_PORTS)) or env_port_range()

    @property
    def stream_advertise_address(self) -> str:
        """the address a device reaches those ports at: the setting, else the env var, else ''"""
        from core.games.stream_network import env_address, normalize_address

        return normalize_address(self._get(KEY_STREAM_ADVERTISE_ADDRESS)) or env_address()

    def play_settings(self) -> dict:
        """Non-secret P3/P4 play settings (TURN credential stays write-only)."""
        return {
            "cores_folder": self.cores_folder,
            "saves_folder": self.saves_folder,
            "max_concurrent_sessions": self.max_concurrent_sessions,
            "default_run_ahead_tier1": self.default_run_ahead_tier1,
            "stream_resolution": self.stream_resolution,
            "remote_play_quality": self.remote_play_quality,
            "remote_play_fps": self.remote_play_fps,
            "remote_play_resolution": self.remote_play_resolution,
            "remote_play_hdr": self.remote_play_hdr,
            "remote_play_surround": self.remote_play_surround,
            "high_quality_stream": self.high_quality_stream,
            "enhanced_graphics": self.enhanced_graphics,
            "console_intro": self.console_intro,
            "remote_play_devices": self.remote_play_devices,
            "turn_url": self.turn_url,
            "turn_username": self.turn_username,
            "turn_credential_configured": bool(self.turn_credential),
            "turn_secret_configured": bool(self.turn_secret),
            # what's saved, and what's in force (an env var fills a blank setting)
            "stream_udp_ports": self._get(KEY_STREAM_UDP_PORTS) or "",
            "stream_advertise_address": self._get(KEY_STREAM_ADVERTISE_ADDRESS) or "",
            "stream_udp_ports_effective": "-".join(map(str, self.stream_udp_ports)) if self.stream_udp_ports else "",
            "stream_advertise_address_effective": self.stream_advertise_address,
        }

    def ice_servers(self, *, client_is_lan: bool = False, ttl_seconds: int = 3600) -> list[dict]:
        """WebRTC ICE servers: P2P STUN default + optional user-supplied TURN (§12).

        - Supports multiple TURN URLs (comma/newline separated, e.g. UDP + TLS/443).
        - When ``turn_secret`` is set, mints time-limited HMAC-SHA1 credentials
          (coturn ``use-auth-secret``) instead of returning a static password.
        - Skips external Google STUN when ``client_is_lan=True`` and no TURN is
          configured so offline LAN play never waits on unreachable STUN."""
        urls = self.turn_urls
        servers: list[dict] = []
        if not client_is_lan or urls:
            servers.append({"urls": ["stun:stun.l.google.com:19302"]})
        if urls:
            entry: dict = {"urls": urls}
            if self.turn_secret:
                import base64
                import hashlib
                import hmac
                import time

                expiry = int(time.time()) + max(60, int(ttl_seconds))
                user = f"{expiry}:soulsync"
                mac = hmac.new(
                    self.turn_secret.encode("utf-8"),
                    user.encode("utf-8"),
                    hashlib.sha1,
                ).digest()
                entry["username"] = user
                entry["credential"] = base64.b64encode(mac).decode("ascii")
            else:
                if self.turn_username:
                    entry["username"] = self.turn_username
                if self.turn_credential:
                    entry["credential"] = self.turn_credential
            servers.append(entry)
        return servers

    # ── P2 acquisition & organization settings ─────────────────────────
    @property
    def region_preference_order(self) -> str:
        return self._get(KEY_REGION_PREFERENCE) or DEFAULT_REGION_PREFERENCE

    @property
    def region_preference_list(self) -> list[str]:
        return parse_region_list(self.region_preference_order)

    @property
    def organization_template(self) -> str:
        return self._get(KEY_ORGANIZATION_TEMPLATE) or DEFAULT_ORGANIZATION_TEMPLATE

    @property
    def scan_exclusions(self) -> str:
        """the user's own scan exclusions, comma or line separated: folder
        names (images), relative globs (snes/media/*) and extensions (.lnk)"""
        return str(self._get(KEY_SCAN_EXCLUSIONS) or "")

    @property
    def colon_replacement(self) -> str:
        from core.text.colons import COLON_MODES

        raw = (self._get(KEY_COLON_REPLACEMENT) or DEFAULT_COLON_REPLACEMENT).strip().lower()
        return raw if raw in COLON_MODES else DEFAULT_COLON_REPLACEMENT

    @property
    def disc_format_preference(self) -> str:
        raw = (self._get(KEY_DISC_FORMAT_PREFERENCE) or DEFAULT_DISC_FORMAT_PREFERENCE).strip().lower()
        return raw if raw in VALID_DISC_FORMATS else DEFAULT_DISC_FORMAT_PREFERENCE

    @property
    def acquisition_sources(self) -> list[str]:
        raw = self._get(KEY_ACQUISITION_SOURCES)
        if raw is None:
            return list(VALID_ACQUISITION_SOURCES)
        picked = [
            part.strip().lower()
            for part in raw.split(",")
            if part.strip().lower() in VALID_ACQUISITION_SOURCES
        ]
        # Preserve order while deduplicating.
        seen: set[str] = set()
        out: list[str] = []
        for src in picked:
            if src not in seen:
                seen.add(src)
                out.append(src)
        return out or list(VALID_ACQUISITION_SOURCES)

    @property
    def seed_ratio_goal(self) -> float:
        raw = self._get(KEY_SEED_RATIO_GOAL)
        try:
            return max(0.0, min(100.0, float(raw or 0.0)))
        except (TypeError, ValueError):
            return 0.0

    @property
    def seed_time_goal_hours(self) -> int:
        raw = self._get(KEY_SEED_TIME_GOAL_HOURS)
        try:
            return max(0, min(24 * 365, int(float(raw or 0))))
        except (TypeError, ValueError):
            return 0

    @property
    def seed_remove_data(self) -> bool:
        raw = self._get(KEY_SEED_REMOVE_DATA)
        if raw is None:
            return True
        return raw.strip().lower() not in ("0", "false", "no", "off")

    @property
    def seed_overrides(self) -> dict:
        from core.downloads.seed_rules import normalize_overrides

        return normalize_overrides(self._get(KEY_SEED_OVERRIDES))

    @property
    def platform_folder_map(self) -> dict[str, str]:
        """the user's folder -> console choices; "" means skip that folder"""
        import json

        try:
            raw = json.loads(self._get(KEY_PLATFORM_FOLDER_MAP) or "{}")
        except ValueError:
            return {}
        return {str(k): str(v or "") for k, v in raw.items()} if isinstance(raw, dict) else {}

    @property
    def auto_clear_extracted_sets(self) -> bool:
        raw = self._get(KEY_AUTO_CLEAR_EXTRACTED_SETS)
        if raw is None:
            return True
        return raw.strip().lower() not in ("0", "false", "no", "off")

    def _stall(self, field: str):
        return _stall_number(field, self._get(_API_FIELDS[field]))

    def stall_settings(self) -> dict:
        """the stuck-torrent rules, as the settings page shows them"""
        return {field: self._stall(field) for field in _STALL_FIELDS}

    def stall_rules(self):
        from core.games.stall import StallRules

        v = self.stall_settings()
        return StallRules(
            no_metadata_min=v["stall_metadata_minutes"],
            dead_min=v["stall_dead_minutes"],
            min_kbps=v["stall_min_kbps"],
            max_eta_days=v["stall_max_eta_days"],
            max_attempts=v["stall_max_attempts"],
        )

    def seeding_config(self) -> dict:
        """Shape expected by ``core.downloads.seed_rules``."""
        return {
            "seed_ratio_goal": self.seed_ratio_goal,
            "seed_time_goal_hours": self.seed_time_goal_hours,
            "seed_remove_data": self.seed_remove_data,
            "seed_overrides": self.seed_overrides,
        }

    def acquisition_settings(self) -> dict:
        """Non-secret P2 acquisition/organization preferences for the UI."""
        return {
            "region_preference_order": self.region_preference_order,
            "organization_template": self.organization_template,
            "scan_exclusions": self.scan_exclusions,
            "platform_folder_map": self.platform_folder_map,
            "colon_replacement": self.colon_replacement,
            "disc_format_preference": self.disc_format_preference,
            "acquisition_sources": self.acquisition_sources,
            "seed_ratio_goal": self.seed_ratio_goal,
            "seed_time_goal_hours": self.seed_time_goal_hours,
            "seed_remove_data": self.seed_remove_data,
            "auto_clear_extracted_sets": self.auto_clear_extracted_sets,
            **self.stall_settings(),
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


def parse_region_list(raw: str | None) -> list[str]:
    """Parse a comma-separated region preference string into ordered region names."""
    if not raw:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for part in str(raw).split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


def _normalize_setting_value(field: str, raw) -> str:
    """Normalise one settings field for storage in ``game_settings``."""
    if field in _CREDENTIAL_FIELDS:
        return "" if raw is None else str(raw)
    if field in ("seed_remove_data", "auto_clear_extracted_sets", "default_run_ahead_tier1",
                 "high_quality_stream", "enhanced_graphics", "console_intro",
                 "remote_play_devices", "remote_play_hdr", "remote_play_surround"):
        if isinstance(raw, bool):
            return "true" if raw else "false"
        s = str(raw or "").strip().lower()
        return "false" if s in ("0", "false", "no", "off") else "true"
    if field in _STALL_FIELDS:
        return str(_stall_number(field, raw))
    if field == "stream_udp_ports":
        from core.games.stream_network import normalize_port_range

        return normalize_port_range(raw)
    if field == "stream_advertise_address":
        from core.games.stream_network import normalize_address

        return normalize_address(raw)
    if field == "stream_resolution":
        try:
            value = int(float(raw))
        except (TypeError, ValueError):
            return str(DEFAULT_STREAM_RESOLUTION)
        return str(value if value in VALID_STREAM_RESOLUTIONS else DEFAULT_STREAM_RESOLUTION)
    if field == "remote_play_quality":
        val = str(raw or "").strip().lower()
        return val if val in VALID_REMOTE_PLAY_QUALITIES else DEFAULT_REMOTE_PLAY_QUALITY
    if field == "remote_play_fps":
        val = str(raw or "").strip()
        return val if val in {str(v) for v in VALID_REMOTE_PLAY_FPS} else str(DEFAULT_REMOTE_PLAY_FPS)
    if field == "remote_play_resolution":
        val = str(raw or "").strip()
        return val if val in {str(v) for v in VALID_REMOTE_PLAY_RESOLUTIONS} else str(DEFAULT_REMOTE_PLAY_RESOLUTION)
    if field == "max_concurrent_sessions":
        try:
            return str(max(1, min(16, int(float(raw or DEFAULT_MAX_CONCURRENT_SESSIONS)))))
        except (TypeError, ValueError):
            return str(DEFAULT_MAX_CONCURRENT_SESSIONS)
    if field == "acquisition_sources":
        if isinstance(raw, (list, tuple)):
            parts = [str(x).strip().lower() for x in raw]
        else:
            parts = [p.strip().lower() for p in str(raw or "").split(",")]
        kept = [p for p in parts if p in VALID_ACQUISITION_SOURCES]
        seen: set[str] = set()
        deduped = [p for p in kept if not (p in seen or seen.add(p))]
        return ",".join(deduped) if deduped else DEFAULT_ACQUISITION_SOURCES
    if field == "seed_overrides":
        from core.downloads.seed_rules import dumps

        return dumps(raw)
    if field == "platform_folder_map":
        import json

        from core.games.systems import SYSTEM_SPECS

        codes = {spec.code for spec in SYSTEM_SPECS}
        items = raw.items() if isinstance(raw, dict) else []
        return json.dumps({
            str(k).strip(): (str(v).strip() if str(v or "").strip() in codes else "")
            for k, v in items if str(k).strip()
        })
    if field == "disc_format_preference":
        val = str(raw or "").strip().lower()
        return val if val in VALID_DISC_FORMATS else DEFAULT_DISC_FORMAT_PREFERENCE
    if field == "colon_replacement":
        from core.text.colons import COLON_MODES

        val = str(raw or "").strip().lower()
        return val if val in COLON_MODES else DEFAULT_COLON_REPLACEMENT
    if field == "seed_ratio_goal":
        try:
            return str(max(0.0, min(100.0, float(raw or 0.0))))
        except (TypeError, ValueError):
            return "0"
    if field == "seed_time_goal_hours":
        try:
            return str(max(0, min(24 * 365, int(float(raw or 0)))))
        except (TypeError, ValueError):
            return "0"
    return "" if raw is None else str(raw).strip()
