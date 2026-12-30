"""a profile's player settings, kept in player.db so every screen of the
profile has them. only settings the player really acts on live here; a
screen's own taste (subtitle size, brightness, quality) stays in that
browser.

each setting has a default and a cleaner. an unknown key is refused, a
bad value is refused, a missing one reads as its default.
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Dict, Tuple

TABLE = "player_settings"

_ready: set = set()
_cache: Dict[Tuple[str, int], Dict[str, Any]] = {}
_lock = threading.Lock()


class SettingsError(ValueError):
    pass


def _bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    raise SettingsError("expected true or false")


def _int(lo: int, hi: int) -> Callable[[Any], int]:
    def clean(v: Any) -> int:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise SettingsError(f"expected a number from {lo} to {hi}")
        n = int(v)
        if not lo <= n <= hi:
            raise SettingsError(f"expected a number from {lo} to {hi}")
        return n
    return clean


ACCENT_COLORS = ("emerald", "violet", "ocean", "amber", "rose", "crimson")
COMMERCIAL_ERAS = ("auto", "70s", "80s", "90s", "2000s", "kids", "mix")
COMMERCIAL_MODES = ("short", "cable")


def _accent(v: Any) -> str:
    if isinstance(v, str) and v.strip().lower() in ACCENT_COLORS:
        return v.strip().lower()
    raise SettingsError(f"expected one of {', '.join(ACCENT_COLORS)}")


# the player's canvas, the manager's dark themes (webui/src/platform/theme.ts).
# no light ones: the player is a dark room by design, every word on it is light
CANVAS_THEMES = ("dark", "dim", "oled", "nord", "catppuccin", "forest")


def _canvas(v: Any) -> str:
    if isinstance(v, str) and v.strip().lower() in CANVAS_THEMES:
        return v.strip().lower()
    raise SettingsError(f"expected one of {', '.join(CANVAS_THEMES)}")


def _commercial_era(v: Any) -> str:
    if isinstance(v, str) and v.strip().lower() in COMMERCIAL_ERAS:
        return v.strip().lower()
    raise SettingsError(f"expected one of {', '.join(COMMERCIAL_ERAS)}")


def _commercial_mode(v: Any) -> str:
    if isinstance(v, str) and v.strip().lower() in COMMERCIAL_MODES:
        return v.strip().lower()
    raise SettingsError(f"expected one of {', '.join(COMMERCIAL_MODES)}")


SKIP_MODES = ("ask", "auto", "never")


def _seasonal_mode(v: Any) -> str:
    s = str(v or "").strip().lower()
    if s not in ("season", "always", "off"):
        raise SettingsError("expected season, always or off")
    return s


def _skip_mode(v: Any) -> str:
    if isinstance(v, str) and v.strip().lower() in SKIP_MODES:
        return v.strip().lower()
    raise SettingsError(f"expected one of {', '.join(SKIP_MODES)}")


LOUDNESS_MODES = ("off", "track", "album", "smart")


def _loudness_mode(v: Any) -> str:
    if isinstance(v, str) and v.strip().lower() in LOUDNESS_MODES:
        return v.strip().lower()
    raise SettingsError(f"expected one of {', '.join(LOUDNESS_MODES)}")


def _db(lo: float, hi: float) -> Callable[[Any], float]:
    """a level in dB, to the half dB"""
    def clean(v: Any) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
            raise SettingsError(f"expected a number from {lo:g} to {hi:g}")
        n = round(float(v) * 2) / 2
        if not lo <= n <= hi:
            raise SettingsError(f"expected a number from {lo:g} to {hi:g}")
        return n
    return clean


def _language(v: Any) -> Any:
    """a language code, or None for the one that goes without saying"""
    from core.player.track_choice import base
    if v in (None, ""):
        return None
    code = base(v) if isinstance(v, str) else None
    if not code:
        raise SettingsError("expected a language code like en")
    return code


def _audio_language(v: Any) -> Any:
    from core.player.track_choice import FILE
    return FILE if v == FILE else _language(v)


def _subtitles(v: Any) -> str:
    from core.player.track_choice import SUBTITLE_MODES
    if isinstance(v, str) and v.strip().lower() in SUBTITLE_MODES:
        return v.strip().lower()
    raise SettingsError(f"expected one of {', '.join(SUBTITLE_MODES)}")


# a place in the player's sidebar: one of its pages ("/player/movies") or a
# library with a page of its own ("lib:5"), or a plugin's page ("plug:artist-news")
_PLUGIN = r"[a-z0-9][a-z0-9_-]{1,39}"
_NAV_ID = re.compile(rf"^(?:/player(?:/[a-z][a-z-]{{0,30}}){{0,3}}|lib:\d{{1,9}}|plug:{_PLUGIN})$")
MAX_NAV_IDS = 80


def _nav_ids(v: Any) -> list:
    """a list of sidebar places, each once. the player knows its places and
    skips one it doesn't have (a library that was removed), so only the
    shape is checked here."""
    if not isinstance(v, list) or len(v) > MAX_NAV_IDS:
        raise SettingsError(f"expected a list of at most {MAX_NAV_IDS} sidebar places")
    out, seen = [], set()
    for item in v:
        if not isinstance(item, str) or not _NAV_ID.match(item):
            raise SettingsError("expected sidebar places like /player/movies, lib:5 or plug:artist-news")
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _nav_hidden(v: Any) -> list:
    out = _nav_ids(v)
    if "/player" in out:
        raise SettingsError("Home can't be hidden")
    return out


def _plugin_ids(v: Any) -> list:
    if not isinstance(v, list) or len(v) > 20 or not all(isinstance(x, str) and re.fullmatch(_PLUGIN, x) for x in v):
        raise SettingsError("expected a list of at most 20 plugins")
    return list(dict.fromkeys(v))


# key: (default, cleaner, what it does)
SETTINGS: Dict[str, Tuple[Any, Callable[[Any], Any], str]] = {
    "share_activity": (True, _bool,
                       "others on this server see what you're watching or listening to, and can join"),
    "autoplay_next": (True, _bool, "the next episode plays on its own"),
    "keep_music_going": (True, _bool,
                         "music goes on with songs like the last ones when the queue runs out"),
    "play_missing_songs": (True, _bool,
                           "songs of an album, artist, playlist or mix that aren't in the library are found online and played"),
    "still_watching_after": (3, _int(0, 20),
                             "episodes in a row nobody touched before asking (0: never ask)"),
    # core/player/track_choice.py picks with these three. None: never chosen,
    # and its settled() says what that means here
    "audio_language": (None, _audio_language,
                       "the language films and shows start in when the file has it (en, de ...), "
                       "or file: whatever the file starts with"),
    "subtitle_language": (None, _language,
                          "the language of the subtitles; the audio's until you pick another"),
    "subtitles": ("auto", _subtitles,
                  "auto: on when it's spoken in another language; always; or off"),
    "skip_intro": ("ask", _skip_mode,
                   "an intro: a Skip intro button (ask), skipped on its own (auto), or nothing (never)"),
    "skip_credits": ("ask", _skip_mode,
                     "credits: a Skip credits button (ask), skipped on its own (auto), or nothing (never)"),
    "skip_recap": ("ask", _skip_mode,
                   "a recap: a Skip recap button (ask), skipped on its own (auto), or nothing (never)"),
    "next_at_credits": (True, _bool,
                        "the next episode counts down from where the credits start, not the last seconds"),
    "ask_resume": (False, _bool,
                   "starting something you're partway through asks resume or start over, "
                   "instead of resuming"),
    "show_movie_ratings": (False, _bool,
                           "show the star rating badge in the corner of movie poster cards"),
    "show_tv_episode_count": (True, _bool,
                              "show the episode count badge on TV show poster cards"),
    "show_year_on_cards": (True, _bool,
                           "show the release year beneath movie and TV poster cards"),
    "show_episode_badges": (False, _bool,
                            "show resolution, runtime and rating badges on episode cards"),
    "show_youtube_titles": (True, _bool,
                            "show the channel and video title over youtube cards"),
    "accent_color": ("emerald", _accent,
                     "profile accent color for the player across all devices"),
    "canvas_theme": ("dark", _canvas,
                     "the player's background: dark, dim, oled, nord, catppuccin or forest"),
    "commercials_enabled": (False, _bool,
                            "play optional retro commercial breaks between Live Guide programs"),
    "commercials_era": ("auto", _commercial_era,
                        "decade or vibe for retro commercials (auto matches each channel)"),
    "seasonal_channels": ("season", _seasonal_mode,
                          "the guide's holiday channels, for everyone: season (around the day), always, off"),
    "commercials_mode": ("cable", _commercial_mode,
                         "classic cable continuous breaks or short 1-2 spot breaks"),
    "loudness_mode": ("smart", _loudness_mode,
                      "volume levelling for music: off, track, album, or smart (album gain while an "
                      "album plays in order, track gain otherwise)"),
    "loudness_target": (-18.0, _db(-24, -10),
                        "the loudness levelled music plays at, in LUFS (-18 is the ReplayGain standard)"),
    "loudness_preamp": (0.0, _db(-12, 12),
                        "extra gain on top of levelling, in dB"),
    "loudness_prevent_clipping": (True, _bool,
                                  "never turn a song up past where its loudest moment would distort"),
    "video_loudness": (False, _bool,
                       "level very quiet or very loud videos to the same loudness"),
    "sidebar_order": ([], _nav_ids,
                      "the order of the places in the sidebar; any not listed keep their usual place"),
    "sidebar_hidden": ([], _nav_hidden,
                       "places left out of the sidebar (they still open from a link or search)"),
    "sidebar_plugins": ([], _plugin_ids, "plugins whose page has a place of its own in the sidebar"),
}


def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                profile_id INTEGER NOT NULL,
                key TEXT NOT NULL,
                value_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (profile_id, key)
            )""")
        conn.commit()
    _ready.add(key)


def _own(value: Any) -> Any:
    """a setting's value the caller may change: a list setting is copied, so
    one profile's (or the default's) list is never another's"""
    return list(value) if isinstance(value, list) else value


def defaults() -> Dict[str, Any]:
    return {k: _own(v[0]) for k, v in SETTINGS.items()}


def get(db: Any, profile_id: int) -> Dict[str, Any]:
    """every setting for the profile: what it saved, else the default"""
    ck = (str(getattr(db, "database_path", id(db))), int(profile_id))
    with _lock:
        hit = _cache.get(ck)
    if hit is not None:
        return {k: _own(v) for k, v in hit.items()}
    ensure_schema(db)
    out = defaults()
    with db._get_connection() as conn:
        for k, raw in conn.execute(f"SELECT key, value_json FROM {TABLE} WHERE profile_id = ?",
                                   (int(profile_id),)):
            if k not in SETTINGS:
                continue
            try:
                out[k] = SETTINGS[k][1](json.loads(raw))
            except (ValueError, TypeError):
                continue  # a value an older version wrote: the default stands
    with _lock:
        _cache[ck] = {k: _own(v) for k, v in out.items()}
    return out


def put(db: Any, profile_id: int, changes: Any) -> Dict[str, Any]:
    """save some settings (all or nothing); returns them all"""
    if not isinstance(changes, dict) or not changes:
        raise SettingsError("nothing to change")
    clean: Dict[str, Any] = {}
    for k, v in changes.items():
        if k not in SETTINGS:
            raise SettingsError(f"no setting called {k}")
        try:
            clean[k] = SETTINGS[k][1](v)
        except SettingsError as e:
            raise SettingsError(f"{k}: {e}") from None
    ensure_schema(db)
    now = time.time()
    with db._get_connection() as conn:
        for k, v in clean.items():
            conn.execute(
                f"INSERT INTO {TABLE} (profile_id, key, value_json, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(profile_id, key) DO UPDATE SET value_json = excluded.value_json, "
                "updated_at = excluded.updated_at",
                (int(profile_id), k, json.dumps(v), now))
        conn.commit()
    with _lock:
        _cache.pop((str(getattr(db, "database_path", id(db))), int(profile_id)), None)
    return get(db, profile_id)


def forget(profile_id: int) -> None:
    """a deleted profile: drop what's cached for it"""
    with _lock:
        for k in [k for k in _cache if k[1] == int(profile_id)]:
            _cache.pop(k, None)
