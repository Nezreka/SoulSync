"""IGDB client — the catalog's primary structured metadata (P1a).

Docs/design-games.md §3 layer 2: summary, genres, release dates,
companies, ratings, and the player counts / multiplayer flags that gate
co-op offers in §8. Access is via the user's own Twitch app credentials
(provide-nothing posture, §12): OAuth client-credentials against
id.twitch.tv, then Apicalypse queries against api.igdb.com.

Shape mirrors the video enrichment clients (core/video/enrichment/
clients.py): a thin adapter with an ``enabled`` property and timeouts on
every call, whose failures RAISE typed errors (core/games/errors.py) so
the enrichment service records them — a rate-limit or an outage must
never be mistaken for "IGDB has no such game". A None return means
exactly that: IGDB answered and has no match.

The HTTP layer is injectable (the ``requests`` module by default) so
tests run fully offline against a fake.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone

from core.games.errors import (
    AuthError,
    HttpError,
    NetworkError,
    NotConfiguredError,
    redact,
)
from utils.logging_config import get_logger

logger = get_logger("games_igdb")

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
API_URL = "https://api.igdb.com/v4/games"
COMPANIES_URL = "https://api.igdb.com/v4/companies"

# IGDB's published ceiling is 4 requests/second; stay politely under it.
DEFAULT_MIN_INTERVAL = 0.30
_TOKEN_REFRESH_MARGIN = 60.0  # re-auth this many seconds before expiry
_TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
_MAX_RETRIES = 2

# Catalog system code → IGDB platform id (IGDB's platform list). Same
# discipline as the ScreenScraper system map: only ids verified against
# the source's own list belong here; an unmapped system falls back to
# name-only matching rather than guessing an id.
PLATFORM_IDS = {
    "snes": 19,       # Super Nintendo Entertainment System
    "nes": 18,        # Nintendo Entertainment System
    "gb": 33,         # Game Boy
    "gbc": 22,        # Game Boy Color
    "gba": 24,        # Game Boy Advance
    "n64": 4,         # Nintendo 64
    "nds": 20,        # Nintendo DS
    "gamecube": 21,   # Nintendo GameCube
    "genesis": 29,    # Sega Mega Drive / Genesis
    "sms": 64,        # Sega Master System
    "gg": 35,         # Sega Game Gear
    "segacd": 78,     # Sega CD
    "saturn": 32,     # Sega Saturn
    "dreamcast": 23,  # Sega Dreamcast
    "psx": 7,         # PlayStation
    "ps3": 9,
    "xbox": 11,
    "xbox360": 12,
    "ps2": 8,         # PlayStation 2
    "psp": 38,        # PlayStation Portable
    "pce": 86,        # TurboGrafx-16 / PC Engine
    "atari2600": 59,  # Atari 2600
    "neogeo": 80,     # Neo Geo AES
}

PLATFORM_ID_TO_SYSTEM: dict[int, str] = {pid: code for code, pid in PLATFORM_IDS.items()}

PLATFORM_LABELS: dict[str, str] = {
    "snes": "SNES",
    "nes": "NES",
    "gb": "Game Boy",
    "gbc": "GBC",
    "gba": "GBA",
    "n64": "N64",
    "nds": "DS",
    "gamecube": "GameCube",
    "genesis": "Genesis",
    "sms": "Master System",
    "gg": "Game Gear",
    "segacd": "Sega CD",
    "saturn": "Saturn",
    "dreamcast": "Dreamcast",
    "psx": "PS1",
    "ps3": "PS3",
    "xbox": "Xbox",
    "xbox360": "Xbox 360",
    "ps2": "PS2",
    "psp": "PSP",
    "pce": "PC Engine",
    "atari2600": "Atari 2600",
    "neogeo": "Neo Geo",
}

_FIELDS = (
    "name, slug, summary, rating, first_release_date, genres.name, "
    "age_ratings.category, age_ratings.rating, "
    "alternative_names.name, cover.url, platforms, "
    "involved_companies.company.name, involved_companies.developer, "
    "involved_companies.publisher, "
    "multiplayer_modes.platform, "
    "multiplayer_modes.offlinemax, multiplayer_modes.onlinemax, "
    "multiplayer_modes.offlinecoop, multiplayer_modes.onlinecoop, "
    "multiplayer_modes.campaigncoop, multiplayer_modes.splitscreen, "
    "multiplayer_modes.splitscreenonline"
)

_DETAIL_FIELDS = (
    f"{_FIELDS}, storyline, total_rating, total_rating_count, aggregated_rating, "
    "aggregated_rating_count, rating_count, "
    "screenshots.url, artworks.url, videos.video_id, videos.name, "
    "themes.name, game_modes.name, player_perspectives.name, keywords.name, "
    "game_engines.name, franchises.name, "
    "collection.name, collection.games.id, collection.games.name, "
    "collection.games.cover.url, collection.games.platforms, "
    "collection.games.first_release_date, collection.games.rating, "
    "release_dates.human, release_dates.region, release_dates.platform, "
    "websites.category, websites.url, "
    "similar_games.id, similar_games.name, similar_games.cover.url, "
    "similar_games.platforms, similar_games.first_release_date, similar_games.rating"
)

_WEBSITE_LABELS = {
    1: "Official",
    2: "Wikia",
    3: "Wikipedia",
    6: "Twitch",
    9: "YouTube",
    13: "Steam",
    14: "Reddit",
    15: "Itch.io",
    17: "GOG",
    18: "Discord",
}

_RELEASE_REGIONS = {
    1: "Europe",
    2: "North America",
    3: "Australia",
    4: "New Zealand",
    5: "Japan",
    6: "China",
    7: "Asia",
    8: "Worldwide",
    9: "Korea",
    10: "Brazil",
}

_ISO_COUNTRIES = {
    36: "Australia",
    40: "Austria",
    56: "Belgium",
    76: "Brazil",
    124: "Canada",
    156: "China",
    158: "Taiwan",
    203: "Czech Republic",
    208: "Denmark",
    246: "Finland",
    250: "France",
    276: "Germany",
    344: "Hong Kong",
    372: "Ireland",
    376: "Israel",
    380: "Italy",
    392: "Japan",
    410: "South Korea",
    484: "Mexico",
    528: "Netherlands",
    554: "New Zealand",
    578: "Norway",
    616: "Poland",
    620: "Portugal",
    643: "Russia",
    702: "Singapore",
    724: "Spain",
    752: "Sweden",
    756: "Switzerland",
    804: "Ukraine",
    826: "United Kingdom",
    840: "United States",
}


def _igdb_img(url: str | None, size: str) -> str | None:
    raw = (url or "").strip()
    if not raw:
        return None
    if raw.startswith("//"):
        raw = "https:" + raw
    return raw.replace("t_thumb", size)


_ESRB_CODES = {6: "RP", 7: "EC", 8: "E", 9: "E10+", 10: "T", 11: "M", 12: "AO"}
_PEGI_CODES = {1: "PEGI 3", 2: "PEGI 7", 3: "PEGI 12", 4: "PEGI 16", 5: "PEGI 18"}


def _parse_age_rating(raw: dict) -> str | None:
    """Extract normalized ESRB (preferred) or PEGI age rating from IGDB payload."""
    direct = raw.get("age_rating")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    entries = raw.get("age_ratings") or []
    esrb = None
    pegi = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        cat = entry.get("category")
        code = entry.get("rating")
        if cat == 1 and code in _ESRB_CODES and esrb is None:
            esrb = _ESRB_CODES[code]
        elif cat == 2 and code in _PEGI_CODES and pegi is None:
            pegi = _PEGI_CODES[code]
    return esrb or pegi


def _words(title: str) -> tuple[str, ...]:
    """A title's words with its punctuation gone: the catalog files
    ``Final Fantasy X + X-2 - HD Remaster`` where IGDB has
    ``Final Fantasy X/X-2 HD Remaster``, the same words in the same order."""
    return tuple(re.findall(r"[a-z0-9]+", title.casefold().replace("&", " and ")))


def _without_a_middle_part(title: str) -> set[tuple[str, ...]]:
    """The title's words with one inner `` - `` part left out, first and last
    kept: ``Final Fantasy XI - Online - Ultimate Collection`` is IGDB's
    ``Final Fantasy XI: Ultimate Collection``. Only ever trusted on the
    game's own platform."""
    parts = [p for p in title.split(" - ") if p.strip()]
    return {_words(" ".join(parts[:i] + parts[i + 1:])) for i in range(1, len(parts) - 1)}


def _slugify(title: str) -> str:
    """IGDB's slug shape for a title: lowercase, runs of non-alnum → '-'."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def _aggregate_modes(modes: list[dict]) -> dict:
    """Player counts / co-op flags over a set of multiplayer modes.

    The stored fields tell the LOCAL story for the platform the user
    owns: ``coop`` is local co-op (offlinecoop or campaigncoop) — an
    online-only co-op mode does NOT set it — and ``splitscreen`` is
    the local splitscreen flag. Online play surfaces only through
    ``max_players_online``.
    """
    return {
        "max_players_offline": max(
            (int(m["offlinemax"]) for m in modes if m.get("offlinemax")), default=None
        ),
        "max_players_online": max(
            (int(m["onlinemax"]) for m in modes if m.get("onlinemax")), default=None
        ),
        "coop": any(m["offlinecoop"] or m["campaigncoop"] for m in modes),
        "splitscreen": any(m["splitscreen"] for m in modes),
    }


def _parse_game(raw: dict) -> dict:
    """One raw IGDB game object → the catalog metadata shape.

    The multiplayer aggregates here span ALL of the game's platforms
    (the parse has no catalog system to scope to); match_game re-scopes
    them to the catalog platform before a record is stored.
    """
    companies = raw.get("involved_companies") or []
    developer = publisher = None
    for entry in companies:
        if not isinstance(entry, dict):
            continue
        name = ((entry.get("company") or {}).get("name") or "").strip() or None
        if name and entry.get("developer") and developer is None:
            developer = name
        if name and entry.get("publisher") and publisher is None:
            publisher = name
    modes = []
    for mode in raw.get("multiplayer_modes") or []:
        if not isinstance(mode, dict):
            continue
        modes.append({
            "platform": mode.get("platform"),
            "offlinemax": mode.get("offlinemax"),
            "onlinemax": mode.get("onlinemax"),
            "offlinecoop": bool(mode.get("offlinecoop")),
            "onlinecoop": bool(mode.get("onlinecoop")),
            "campaigncoop": bool(mode.get("campaigncoop")),
            "splitscreen": bool(mode.get("splitscreen")),
            "splitscreenonline": bool(mode.get("splitscreenonline")),
        })
    platforms = []
    for platform in raw.get("platforms") or []:
        platform_id = platform.get("id") if isinstance(platform, dict) else platform
        if isinstance(platform_id, int):
            platforms.append(platform_id)
    release_date = None
    if raw.get("first_release_date"):
        release_date = datetime.fromtimestamp(
            int(raw["first_release_date"]), tz=timezone.utc
        ).strftime("%Y-%m-%d")
    cover_url = ((raw.get("cover") or {}).get("url") or "").strip() or None
    if cover_url:
        if cover_url.startswith("//"):
            cover_url = "https:" + cover_url
        cover_url = cover_url.replace("t_thumb", "t_cover_big")
    return {
        "igdb_id": raw.get("id"),
        "name": (raw.get("name") or "").strip() or None,
        "slug": raw.get("slug"),
        "summary": (raw.get("summary") or "").strip() or None,
        "genres": [
            g["name"] for g in (raw.get("genres") or [])
            if isinstance(g, dict) and g.get("name")
        ],
        "release_date": release_date,
        "developer": developer,
        "publisher": publisher,
        "rating": raw.get("rating"),
        "age_rating": _parse_age_rating(raw),
        **_aggregate_modes(modes),
        "platforms": platforms,
        "cover_url": cover_url,
        "_alternative_names": [
            a["name"] for a in (raw.get("alternative_names") or [])
            if isinstance(a, dict) and a.get("name")
        ],
        "_modes": modes,
    }


def _parse_detail(raw: dict) -> dict:
    """One raw IGDB detail object → rich title page payload."""
    base = _parse_game(raw)
    alt_names = [str(a).strip() for a in (base.pop("_alternative_names", None) or []) if str(a).strip()]
    base.pop("_modes", None)

    screenshots = []
    for shot in raw.get("screenshots") or []:
        if isinstance(shot, dict) and shot.get("url"):
            screenshots.append({
                "url": _igdb_img(shot["url"], "t_screenshot_big"),
                "thumb_url": _igdb_img(shot["url"], "t_screenshot_med"),
            })
    artworks = [
        url
        for art in (raw.get("artworks") or [])
        if isinstance(art, dict) and (url := _igdb_img(art.get("url"), "t_1080p"))
    ]
    backdrop_url = (
        artworks[0]
        if artworks
        else (_igdb_img((raw.get("screenshots") or [{}])[0].get("url"), "t_1080p") if screenshots else None)
    )
    videos = [
        {"name": (v.get("name") or "Trailer").strip(), "youtube_id": str(v["video_id"]).strip()}
        for v in (raw.get("videos") or [])
        if isinstance(v, dict) and v.get("video_id")
    ][:6]

    systems = []
    seen_sys: set[str] = set()
    for pid in base.get("platforms") or []:
        code = PLATFORM_ID_TO_SYSTEM.get(pid)
        if code and code not in seen_sys:
            seen_sys.add(code)
            systems.append({"code": code, "label": PLATFORM_LABELS.get(code, code.upper())})

    def _parse_related_list(entries: list, max_items: int) -> list[dict]:
        items = []
        for sim in entries:
            if not isinstance(sim, dict) or not sim.get("id") or not sim.get("name"):
                continue
            sim_sys = None
            for pid in sim.get("platforms") or []:
                pid_int = pid.get("id") if isinstance(pid, dict) else pid
                if isinstance(pid_int, int) and pid_int in PLATFORM_ID_TO_SYSTEM:
                    sim_sys = PLATFORM_ID_TO_SYSTEM[pid_int]
                    break
            if sim_sys is None:
                continue
            sim_date = None
            if sim.get("first_release_date"):
                sim_date = datetime.fromtimestamp(
                    int(sim["first_release_date"]), tz=timezone.utc
                ).strftime("%Y-%m-%d")
            items.append({
                "igdb_id": int(sim["id"]),
                "name": str(sim["name"]).strip(),
                "system": sim_sys,
                "system_label": PLATFORM_LABELS.get(sim_sys, sim_sys.upper()),
                "cover_url": _igdb_img((sim.get("cover") or {}).get("url"), "t_cover_big"),
                "release_date": sim_date,
                "rating": round(float(sim["rating"]), 1) if sim.get("rating") is not None else None,
            })
            if len(items) >= max_items:
                break
        return items

    similar_games = _parse_related_list(raw.get("similar_games") or [], 12)

    franchises = [
        f["name"]
        for f in (raw.get("franchises") or [])
        if isinstance(f, dict) and f.get("name")
    ]
    collection = raw.get("collection")
    collection_name = None
    collection_games: list[dict] = []
    if isinstance(collection, dict):
        if collection.get("name"):
            collection_name = str(collection["name"]).strip()
            if collection_name not in franchises:
                franchises.append(collection_name)
        raw_col_games = collection.get("games") or []
        collection_games = _parse_related_list(raw_col_games, 16)
        collection_games.sort(key=lambda g: g.get("release_date") or "9999")

    regional_releases: list[dict] = []
    seen_reg: set[tuple[str, str]] = set()
    for rd in raw.get("release_dates") or []:
        if not isinstance(rd, dict) or not rd.get("human"):
            continue
        reg_label = _RELEASE_REGIONS.get(rd.get("region"))
        if not reg_label:
            continue
        human = str(rd["human"]).strip()
        key = (reg_label, human)
        if key in seen_reg:
            continue
        seen_reg.add(key)
        plat_id = rd.get("platform")
        plat_code = PLATFORM_ID_TO_SYSTEM.get(plat_id) if isinstance(plat_id, int) else None
        regional_releases.append({
            "region": reg_label,
            "date": human,
            "platform": PLATFORM_LABELS.get(plat_code) if plat_code else None,
        })
        if len(regional_releases) >= 6:
            break

    websites: list[dict] = []
    seen_web: set[str] = set()
    for w in raw.get("websites") or []:
        if not isinstance(w, dict) or not w.get("url"):
            continue
        url = str(w["url"]).strip()
        if not url.startswith(("http://", "https://")) or url in seen_web:
            continue
        label = _WEBSITE_LABELS.get(w.get("category"))
        if not label:
            continue
        seen_web.add(url)
        websites.append({"label": label, "url": url})
        if len(websites) >= 6:
            break

    base.update({
        "storyline": (raw.get("storyline") or "").strip() or None,
        "alternative_names": alt_names[:5],
        "critic_rating": (
            round(float(raw["aggregated_rating"]), 1)
            if raw.get("aggregated_rating") is not None
            else None
        ),
        "critic_rating_count": (
            int(raw["aggregated_rating_count"]) if raw.get("aggregated_rating_count") else None
        ),
        "user_rating_count": int(raw["rating_count"]) if raw.get("rating_count") else None,
        "total_rating": (
            round(float(raw["total_rating"]), 1)
            if raw.get("total_rating") is not None
            else None
        ),
        "rating_count": int(raw["total_rating_count"]) if raw.get("total_rating_count") else None,
        "rating": round(float(base["rating"]), 1) if base.get("rating") is not None else None,
        "backdrop_url": backdrop_url,
        "screenshots": screenshots[:12],
        "artworks": artworks[:8],
        "videos": videos,
        "themes": [
            t["name"] for t in (raw.get("themes") or []) if isinstance(t, dict) and t.get("name")
        ],
        "game_modes": [
            m["name"] for m in (raw.get("game_modes") or []) if isinstance(m, dict) and m.get("name")
        ],
        "perspectives": [
            p["name"]
            for p in (raw.get("player_perspectives") or [])
            if isinstance(p, dict) and p.get("name")
        ],
        "keywords": [
            k["name"] for k in (raw.get("keywords") or []) if isinstance(k, dict) and k.get("name")
        ][:14],
        "engines": [
            e["name"]
            for e in (raw.get("game_engines") or [])
            if isinstance(e, dict) and e.get("name")
        ],
        "franchises": franchises,
        "collection_name": collection_name,
        "collection_games": collection_games,
        "regional_releases": regional_releases,
        "websites": websites,
        "systems": systems,
        "similar_games": similar_games,
    })
    return base


def _scope_to_platform(candidate: dict, platform_id: int | None) -> dict:
    """Recompute a match's multiplayer fields for one platform.

    Only modes IGDB attributes to that platform count. When IGDB
    returns modes with NO platform attribution at all, there is
    nothing to scope by and the parse's all-platform aggregates stand
    (the fallback is deliberate, not an oversight).
    """
    if platform_id is None:
        return candidate
    modes = candidate.get("_modes") or []
    attributed = [m for m in modes if m.get("platform") is not None]
    if not attributed:
        return candidate
    scoped = [m for m in attributed if m["platform"] == platform_id]
    candidate.update(_aggregate_modes(scoped))
    return candidate


def plain_error(error: Exception) -> str:
    """Why IGDB gave nothing, for a page: a person's words, never a request's address and traceback."""
    if isinstance(error, AuthError):
        return "IGDB refused the client ID or secret"
    if isinstance(error, NetworkError):
        return "IGDB couldn't be reached"
    if isinstance(error, HttpError):
        status = getattr(error, "status", None)
        return f"IGDB answered with an error ({status})" if status else "IGDB answered with an error"
    if isinstance(error, NotConfiguredError):
        return "IGDB isn't set up"
    return "IGDB didn't answer"


class IGDBClient:
    """IGDB lookups over the user's Twitch app credentials."""

    def __init__(
        self,
        client_id: str | None,
        client_secret: str | None,
        *,
        http=None,
        clock=time.time,
        sleeper=time.sleep,
        min_interval: float = DEFAULT_MIN_INTERVAL,
    ):
        self.client_id = client_id or None
        self.client_secret = client_secret or None
        if http is None:
            import requests

            http = requests
        self._http = http
        self._clock = clock
        self._sleeper = sleeper
        self._min_interval = float(min_interval)
        self._last_call_at = 0.0
        self._token: str | None = None
        self._token_expires_at = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def check(self) -> None:
        """one small request with the saved keys. raises what's wrong with them"""
        if not self.enabled:
            raise NotConfiguredError("IGDB credentials are not configured")
        self._igdb_post(API_URL, "fields id; limit 1;")

    # ── transport ───────────────────────────────────────────────────────
    def _throttle(self) -> None:
        wait = self._min_interval - (self._clock() - self._last_call_at)
        if wait > 0:
            self._sleeper(wait)
        self._last_call_at = self._clock()

    def _request(self, method: str, url: str, **kwargs):
        """One HTTP call with transient retries; typed errors on failure."""
        last_error: Exception | None = None
        for attempt in range(_MAX_RETRIES + 1):
            self._throttle()
            try:
                response = self._http.request(method, url, timeout=15, **kwargs)
            except Exception as error:  # requests' own exception family
                last_error = NetworkError(redact(f"IGDB request failed: {error}"))
            else:
                if response.status_code not in _TRANSIENT_STATUSES:
                    return response
                last_error = HttpError(
                    f"IGDB answered HTTP {response.status_code}", response.status_code
                )
            if attempt < _MAX_RETRIES:
                self._sleeper(0.5 * (attempt + 1))
        assert last_error is not None
        raise last_error

    # ── auth ────────────────────────────────────────────────────────────
    def _access_token(self) -> str:
        """The cached OAuth token, re-authing when absent or near expiry."""
        if self._token and self._clock() < self._token_expires_at - _TOKEN_REFRESH_MARGIN:
            return self._token
        response = self._request(
            "POST",
            TOKEN_URL,
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "client_credentials",
            },
        )
        if response.status_code != 200:
            raise AuthError(
                f"Twitch OAuth rejected the IGDB credentials (HTTP {response.status_code})"
            )
        payload = response.json() or {}
        token = payload.get("access_token")
        if not token:
            raise AuthError("Twitch OAuth answered without an access token")
        self._token = str(token)
        self._token_expires_at = self._clock() + float(payload.get("expires_in") or 0)
        logger.debug("IGDB access token acquired (expires in %ss)", payload.get("expires_in"))
        return self._token

    def _api_search(
        self,
        title: str,
        *,
        platform_id: int | None = None,
        platform_ids: tuple[int, ...] | None = None,
        limit: int = 25,
    ) -> list[dict]:
        """Raw candidate list for a title search (one re-auth on a 401)."""
        query = title.replace("\\", "\\\\").replace('"', '\\"')
        clamped = max(1, min(50, int(limit)))
        if platform_id is not None:
            where = f" where platforms = ({int(platform_id)});"
        elif platform_ids:
            ids_csv = ",".join(str(int(pid)) for pid in platform_ids)
            where = f" where platforms = ({ids_csv}) & version_parent = null;"
        else:
            where = ""
        body = f'search "{query}"; fields {_FIELDS};{where} limit {clamped};'
        for attempt in range(2):
            response = self._request(
                "POST",
                API_URL,
                data=body.encode("utf-8"),
                headers={
                    "Client-ID": self.client_id or "",
                    "Authorization": f"Bearer {self._access_token()}",
                    "Accept": "application/json",
                },
            )
            if response.status_code == 401 and attempt == 0:
                # A revoked/expired token: drop it and re-auth once.
                self._token = None
                self._token_expires_at = 0.0
                continue
            if response.status_code != 200:
                raise HttpError(
                    f"IGDB search answered HTTP {response.status_code}",
                    response.status_code,
                )
            return [row for row in (response.json() or []) if isinstance(row, dict)]
        raise AuthError("IGDB rejected a freshly issued token")  # pragma: no cover

    # ── public surface ──────────────────────────────────────────────────
    def search_games(
        self,
        title: str,
        *,
        platform_id: int | None = None,
        platform_ids: tuple[int, ...] | None = None,
        limit: int = 25,
    ) -> list[dict]:
        """Parsed candidates for a title, best-effort order as IGDB ranks."""
        if not self.enabled:
            raise NotConfiguredError("IGDB credentials are not configured")
        return [
            _parse_game(row)
            for row in self._api_search(
                title,
                platform_id=platform_id,
                platform_ids=platform_ids,
                limit=limit,
            )
        ]

    def browse_platform(self, platform_id: int, *, limit: int = 24) -> list[dict]:
        """Top-rated classic titles for one IGDB platform id."""
        if not self.enabled:
            raise NotConfiguredError("IGDB credentials are not configured")
        clamped = max(1, min(48, int(limit)))
        pid = int(platform_id)
        for min_votes in (15, 0):
            votes_clause = f" & total_rating_count >= {min_votes}" if min_votes > 0 else ""
            body = (
                f"fields {_FIELDS}; "
                f"where platforms = ({pid}){votes_clause} & version_parent = null & cover != null; "
                f"sort total_rating desc; limit {clamped};"
            )
            rows: list[dict] = []
            for attempt in range(2):
                response = self._request(
                    "POST",
                    API_URL,
                    data=body.encode("utf-8"),
                    headers={
                        "Client-ID": self.client_id or "",
                        "Authorization": f"Bearer {self._access_token()}",
                        "Accept": "application/json",
                    },
                )
                if response.status_code == 401 and attempt == 0:
                    self._token = None
                    self._token_expires_at = 0.0
                    continue
                if response.status_code != 200:
                    raise HttpError(
                        f"IGDB browse answered HTTP {response.status_code}",
                        response.status_code,
                    )
                rows = [row for row in (response.json() or []) if isinstance(row, dict)]
                break
            if len(rows) >= 6 or min_votes == 0:
                return [_parse_game(row) for row in rows]
        return []

    def get_game(self, igdb_id: int) -> dict | None:
        """Full IGDB detail record for one IGDB game id, or None if missing."""
        if not self.enabled:
            raise NotConfiguredError("IGDB credentials are not configured")
        body = f"fields {_DETAIL_FIELDS}; where id = {int(igdb_id)}; limit 1;"
        for attempt in range(2):
            response = self._request(
                "POST",
                API_URL,
                data=body.encode("utf-8"),
                headers={
                    "Client-ID": self.client_id or "",
                    "Authorization": f"Bearer {self._access_token()}",
                    "Accept": "application/json",
                },
            )
            if response.status_code == 401 and attempt == 0:
                self._token = None
                self._token_expires_at = 0.0
                continue
            if response.status_code != 200:
                raise HttpError(
                    f"IGDB detail answered HTTP {response.status_code}",
                    response.status_code,
                )
            rows = [row for row in (response.json() or []) if isinstance(row, dict)]
            return _parse_detail(rows[0]) if rows else None
        raise AuthError("IGDB rejected a freshly issued token")  # pragma: no cover

    def match_game(self, title: str, system: str | None = None) -> dict | None:
        """The one IGDB game a catalog title means, or None.

        Preference is strict — an exact name (or alternative name) match
        first, then an exact slug match. A fuzzy first hit is never
        taken: the video side learned this the hard way ("The Super" is
        not The Super Mario Galaxy Movie). No exact/slug match = IGDB
        has no confident answer, and the caller records a no-match.

        When the catalog ``system`` maps to an IGDB platform, matches
        ON that platform win over same-name games for other platforms
        (the SNES and Genesis Aladdins are different games): exact-name
        among platform matches beats exact-name global, and the
        winner's multiplayer fields are scoped to that platform. An
        unmapped system falls back to name-only matching.
        """
        candidates = self.search_games(title)
        platform_id = PLATFORM_IDS.get(system) if system else None
        pools = [candidates]
        if platform_id is not None:
            on_platform = [c for c in candidates if platform_id in c["platforms"]]
            if on_platform:
                pools.insert(0, on_platform)
        wanted = title.strip().casefold()

        def exact(candidate: dict) -> bool:
            names = [candidate["name"] or "", *candidate["_alternative_names"]]
            return any(name.strip().casefold() == wanted for name in names)

        for pool in pools:
            for candidate in pool:
                if exact(candidate):
                    return _scope_to_platform(candidate, platform_id)
        wanted_slug = _slugify(title)
        for pool in pools:
            for candidate in pool:
                if candidate["slug"] and candidate["slug"] == wanted_slug:
                    return _scope_to_platform(candidate, platform_id)
        # the same words with other punctuation, any platform
        wanted_words = _words(title)
        for pool in pools:
            for candidate in pool:
                if any(_words(name) == wanted_words for name in
                       [candidate["name"] or "", *candidate["_alternative_names"]]):
                    return _scope_to_platform(candidate, platform_id)
        # an inner part the catalog adds (`` - Online - ``): on the platform
        # only, and searched by the head when the whole name finds nothing
        shorter = _without_a_middle_part(title)
        if shorter and platform_id is not None:
            pool = [c for c in candidates if platform_id in c["platforms"]]
            if not pool:
                head = title.split(" - ", 1)[0]
                pool = [c for c in self.search_games(head) if platform_id in c["platforms"]]
            for candidate in pool:
                if any(_words(name) in shorter for name in
                       [candidate["name"] or "", *candidate["_alternative_names"]]):
                    return _scope_to_platform(candidate, platform_id)
        logger.debug("IGDB: no exact/slug match for %r among %d candidates",
                     title, len(candidates))
        return None

    def _igdb_post(self, url: str, body: str) -> list[dict]:
        """Execute one Apicalypse POST with automatic 401 token refresh."""
        for attempt in range(2):
            response = self._request(
                "POST",
                url,
                data=body.encode("utf-8"),
                headers={
                    "Client-ID": self.client_id or "",
                    "Authorization": f"Bearer {self._access_token()}",
                    "Accept": "application/json",
                },
            )
            if response.status_code == 401 and attempt == 0:
                self._token = None
                self._token_expires_at = 0.0
                continue
            if response.status_code != 200:
                raise HttpError(
                    f"IGDB answered HTTP {response.status_code}",
                    response.status_code,
                )
            return [row for row in (response.json() or []) if isinstance(row, dict)]
        raise AuthError("IGDB rejected a freshly issued token")  # pragma: no cover

    def get_company(self, company_ref: str | int, *, limit: int = 48) -> dict | None:
        """Fetch an IGDB company/studio profile with parent, subsidiaries, and retro games."""
        if not self.enabled:
            raise NotConfiguredError("IGDB credentials are not configured")

        raw_ref = str(company_ref or "").strip()
        if not raw_ref:
            return None

        comp_fields = (
            "id, name, slug, description, country, start_date, logo.url, "
            "parent.id, parent.name, parent.slug, parent.logo.url, "
            "websites.category, websites.url, developed, published"
        )
        rows: list[dict] = []
        if raw_ref.isdigit():
            rows = self._igdb_post(
                COMPANIES_URL,
                f"fields {comp_fields}; where id = {int(raw_ref)}; limit 1;",
            )
        else:
            escaped = raw_ref.replace("\\", "\\\\").replace('"', '\\"')
            slug = _slugify(raw_ref)
            rows = self._igdb_post(
                COMPANIES_URL,
                f'fields {comp_fields}; where name ~ "{escaped}" | slug = "{slug}"; limit 10;',
            )
            if not rows:
                rows = self._igdb_post(
                    COMPANIES_URL,
                    f'fields {comp_fields}; where name ~ *"{escaped}"*; limit 15;',
                )

        if not rows:
            return None

        wanted_low = raw_ref.casefold()
        wanted_slug = _slugify(raw_ref)
        company = rows[0]
        if not raw_ref.isdigit() and len(rows) > 1:
            exact = [
                r
                for r in rows
                if str(r.get("name") or "").strip().casefold() == wanted_low
                or str(r.get("slug") or "").strip().casefold() == wanted_slug
            ]
            if exact:
                # Prefer the entry with logo/description or more developed/published games
                exact.sort(
                    key=lambda r: (
                        bool(r.get("logo")),
                        bool(r.get("description")),
                        len(r.get("developed") or []) + len(r.get("published") or []),
                    ),
                    reverse=True,
                )
                company = exact[0]
            else:
                rows.sort(
                    key=lambda r: (
                        len(r.get("developed") or []) + len(r.get("published") or []),
                        bool(r.get("logo")),
                    ),
                    reverse=True,
                )
                company = rows[0]

        cid = int(company["id"])
        logo_url = None
        if isinstance(company.get("logo"), dict) and company["logo"].get("url"):
            logo_url = _igdb_img(company["logo"]["url"], "t_logo_med")

        parent_obj = None
        raw_parent = company.get("parent")
        if isinstance(raw_parent, dict) and raw_parent.get("id"):
            p_logo = None
            if isinstance(raw_parent.get("logo"), dict) and raw_parent["logo"].get("url"):
                p_logo = _igdb_img(raw_parent["logo"]["url"], "t_logo_med")
            parent_obj = {
                "igdb_id": int(raw_parent["id"]),
                "name": str(raw_parent.get("name") or "").strip(),
                "slug": raw_parent.get("slug"),
                "logo_url": p_logo,
            }

        subsidiaries: list[dict] = []
        try:
            sub_rows = self._igdb_post(
                COMPANIES_URL,
                (
                    "fields id, name, slug, logo.url, start_date, country, developed, published; "
                    f"where parent = {cid}; limit 40;"
                ),
            )
            for s in sub_rows:
                s_logo = None
                if isinstance(s.get("logo"), dict) and s["logo"].get("url"):
                    s_logo = _igdb_img(s["logo"]["url"], "t_logo_med")
                s_year = None
                if isinstance(s.get("start_date"), (int, float)):
                    try:
                        s_year = datetime.fromtimestamp(int(s["start_date"]), tz=timezone.utc).year
                    except (OverflowError, OSError, ValueError):
                        s_year = None
                s_country = _ISO_COUNTRIES.get(int(s["country"])) if isinstance(s.get("country"), int) else None
                s_games = len(s.get("developed") or []) + len(s.get("published") or [])
                if s.get("name"):
                    subsidiaries.append({
                        "igdb_id": int(s["id"]),
                        "name": str(s["name"]).strip(),
                        "slug": s.get("slug"),
                        "logo_url": s_logo,
                        "founded_year": s_year,
                        "country": s_country,
                        "game_count": s_games,
                    })
            subsidiaries.sort(
                key=lambda x: (bool(x["logo_url"]), x["game_count"], -(x["founded_year"] or 9999)),
                reverse=True,
            )
        except Exception:
            logger.debug("IGDB subsidiary lookup failed for company %s", cid)

        developed_ids = {int(x) for x in (company.get("developed") or []) if isinstance(x, int)}
        published_ids = {int(x) for x in (company.get("published") or []) if isinstance(x, int)}
        all_game_ids = sorted(developed_ids | published_ids)

        clamped = max(1, min(100, int(limit)))
        retro_pids = ",".join(str(pid) for pid in sorted(PLATFORM_IDS.values()))
        games: list[dict] = []
        backdrop_url: str | None = None
        if all_game_ids:
            # Query up to 250 candidate game IDs filtered strictly to supported retro platforms
            chunk = all_game_ids[:250]
            ids_str = ",".join(str(gid) for gid in chunk)
            try:
                game_rows = self._igdb_post(
                    API_URL,
                    (
                        f"fields {_FIELDS}, artworks.url, screenshots.url, franchises.name, collection.name; "
                        f"where id = ({ids_str}) & platforms = ({retro_pids}) & version_parent = null; "
                        f"sort total_rating desc; limit {clamped};"
                    ),
                )
                for grow in game_rows:
                    parsed = _parse_game(grow)
                    gid = int(parsed["igdb_id"])
                    roles: list[str] = []
                    if gid in developed_ids:
                        roles.append("developer")
                    if gid in published_ids:
                        roles.append("publisher")
                    parsed["company_roles"] = roles
                    franchises: list[str] = []
                    if isinstance(grow.get("collection"), dict) and grow["collection"].get("name"):
                        franchises.append(str(grow["collection"]["name"]).strip())
                    for fr in grow.get("franchises") or []:
                        if isinstance(fr, dict) and fr.get("name"):
                            fn = str(fr["name"]).strip()
                            if fn and fn not in franchises:
                                franchises.append(fn)
                    parsed["franchises"] = franchises

                    art_url = None
                    for a in grow.get("artworks") or []:
                        if isinstance(a, dict) and a.get("url"):
                            art_url = _igdb_img(a["url"], "t_1080p")
                            if art_url:
                                break
                    if not art_url:
                        for sc in grow.get("screenshots") or []:
                            if isinstance(sc, dict) and sc.get("url"):
                                art_url = _igdb_img(sc["url"], "t_720p")
                                if art_url:
                                    break
                    parsed["backdrop_url"] = art_url
                    if backdrop_url is None and art_url:
                        backdrop_url = art_url
                    games.append(parsed)
            except Exception:
                logger.debug("IGDB company games lookup failed for company %s", cid)

        websites: list[dict] = []
        for w in company.get("websites") or []:
            if isinstance(w, dict) and w.get("url"):
                cat = w.get("category")
                websites.append({
                    "label": _WEBSITE_LABELS.get(cat, "Website"),
                    "url": str(w["url"]),
                })

        start_year = None
        if isinstance(company.get("start_date"), (int, float)):
            try:
                start_year = datetime.fromtimestamp(
                    int(company["start_date"]), tz=timezone.utc
                ).year
            except (OverflowError, OSError, ValueError):
                start_year = None

        country_name = (
            _ISO_COUNTRIES.get(int(company["country"]))
            if isinstance(company.get("country"), int)
            else None
        )

        return {
            "igdb_id": cid,
            "name": str(company.get("name") or raw_ref).strip(),
            "slug": company.get("slug"),
            "description": (company.get("description") or "").strip() or None,
            "country": country_name,
            "founded_year": start_year,
            "logo_url": logo_url,
            "backdrop_url": backdrop_url,
            "parent": parent_obj,
            "subsidiaries": subsidiaries,
            "websites": websites,
            "games": games,
        }

    def search_companies(self, query: str, *, limit: int = 8) -> list[dict]:
        """Search IGDB companies (developers & publishers) matching a query string."""
        if not self.enabled:
            raise NotConfiguredError("IGDB credentials are not configured")
        clean = (query or "").strip()
        if len(clean) < 2:
            return []
        escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
        rows = self._igdb_post(
            COMPANIES_URL,
            (
                "fields id, name, slug, logo.url, start_date, parent.name, developed, published; "
                f'where name ~ *"{escaped}"*; limit 24;'
            ),
        )
        low = clean.casefold()
        out: list[dict] = []
        for r in rows:
            name = str(r.get("name") or "").strip()
            if not name:
                continue
            dev_n = len(r.get("developed") or [])
            pub_n = len(r.get("published") or [])
            total_n = dev_n + pub_n
            if total_n == 0 and name.casefold() != low:
                continue
            logo_url = None
            if isinstance(r.get("logo"), dict) and r["logo"].get("url"):
                logo_url = _igdb_img(r["logo"]["url"], "t_logo_med")
            parent_name = None
            if isinstance(r.get("parent"), dict) and r["parent"].get("name"):
                parent_name = str(r["parent"]["name"]).strip()
            founded = None
            if isinstance(r.get("start_date"), (int, float)):
                try:
                    founded = datetime.fromtimestamp(int(r["start_date"]), tz=timezone.utc).year
                except (OverflowError, OSError, ValueError):
                    founded = None
            out.append({
                "igdb_id": int(r["id"]),
                "name": name,
                "slug": r.get("slug"),
                "logo_url": logo_url,
                "parent_name": parent_name,
                "founded_year": founded,
                "game_count": total_n,
                "_rank": (
                    2 if name.casefold() == low else 1 if name.casefold().startswith(low) else 0,
                    bool(logo_url),
                    total_n,
                ),
            })
        out.sort(key=lambda x: x["_rank"], reverse=True)
        for item in out:
            item.pop("_rank", None)
        return out[: max(1, min(12, int(limit)))]
