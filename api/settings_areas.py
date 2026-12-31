"""every setting on /api/v1, by its words: /settings/areas.

for an ai with an admin key that is asked "turn that off" or "why does it do
this". an area is a part of the settings one web route saves. the settings
page's own keys are in one area per config section, the rest is the table
below. a change goes through the web's route (api/relay.py), so its checks and
what has to happen after a save are the page's.

- api keys, passwords and sign-ins aren't read or set here, only whether there
  is one. those are typed in on the settings page
- a name that isn't there, a wrong type or a choice the page doesn't offer is
  refused with what would work, instead of being saved where nothing reads it
- what can lock somebody out, let somebody in or point soulsync at another
  folder only says what it would change until ``confirmed``. so does removing
- the answer is what changed, before and after, read back after the save
- the switch that lets an ai delete files is only on the settings page, and
  while it is off nothing here makes soulsync delete them by itself either
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from urllib.parse import quote

from flask import request

from core.settings_directory import SECTIONS, directory, is_secret, leaves
from utils.logging_config import get_logger

from .auth import require_api_key
from .helpers import api_error, api_success
from .mcp import files_must_stay
from .relay import relay, said

logger = get_logger("api.settings")

Settings = Dict[str, Any]
Saves = List[Tuple[str, Any]]       # ("PUT /api/...", body), in order

FIND_MOST = 40
STORED, NOT_STORED = "stored", "not stored"


class Refused(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Area:
    id: str
    about: str
    # the web route that says how it stands, and where in its answer
    read: str
    at: Union[str, Callable[[Any], Settings]] = ""
    # the route that saves, or a function (item, how it stands, the changes)
    # -> Saves. "" = only to look at
    save: Union[str, Callable[[str, Settings, Settings], Saves]] = ""
    names: Tuple[str, ...] = ()     # the settings among what the route answers, () = all of it
    whole: bool = False             # the route takes the object whole, not a part of it
    # say what it would change until confirmed: always, or when a function
    # (item, how it stands, the changes) says so
    careful: Union[bool, Callable[[str, Settings, Settings], bool]] = False
    says: Optional[Callable[[Settings], Dict[str, Settings]]] = None     # what an item's settings take
    # an area with items: where the list is, what tells them apart, the route
    # that has one item in full, and how one is added or removed
    rows: Union[str, Callable[[Any], List[Settings]]] = ""
    key: str = "id"
    row: str = ""
    add: str = ""
    remove: str = ""


# ── what some routes need said their own way ─────────────────────────────────

def _job_values(job: Settings) -> Settings:
    return {"enabled": job["enabled"], "interval_hours": job["interval_hours"],
            **(job.get("default_settings") or {}), **(job.get("settings") or {})}


def _job_says(job: Settings) -> Dict[str, Settings]:
    return {"interval_hours": {"type": "number", "min": 1},
            **{name: {"options": list(options)} for name, options in (job.get("setting_options") or {}).items()
               if isinstance(options, (list, tuple))}}


# the settings that let a job act instead of filing findings
_ACTS = {"dry_run": False, "auto_apply": True, "save_directly": True, "auto_merge_catalogue": True}


def _job_acts(item, now, changes) -> bool:
    if any(changes.get(name) is acts for name, acts in _ACTS.items()):
        return True
    from .repair import _repair_worker
    return changes.get("enabled") is True and bool(_repair_worker().changes_without_asking(item))


def _save_job(prefix: str):
    def save(item, now, changes):
        own = {k: v for k, v in changes.items() if k not in ("enabled", "interval_hours")}
        hours = changes.get("interval_hours")
        # the job's system automation holds its schedule, the job's own one
        # only counts until there is one. the tools page saves it like this too
        schedule = next((job.get("automation_id") for job in _ask(f"GET {prefix}")["jobs"]
                         if job["job_id"] == item), None) if hours is not None else None
        out: Saves = []
        if schedule:
            out.append((f"PUT /api/automations/{schedule}",
                        {"trigger_type": "schedule", "trigger_config": {"interval": hours, "unit": "hours"}}))
        if own or (hours is not None and not schedule):
            out.append((f"PUT {prefix}/{item}/settings",
                        {"interval_hours": None if schedule else hours, "settings": own or None}))
        if "enabled" in changes:
            out.append((f"POST {prefix}/{item}/toggle", {"enabled": changes["enabled"]}))
        return out
    return save


def _save_quality_profile(item, now, changes):
    base = f"/api/quality-profile/custom/{item}"
    rest = {k: v for k, v in changes.items() if k not in ("name", "is_default")}
    if changes.get("is_default") is False:
        raise Refused("Make another profile the default instead.")
    out: Saves = [(f"PUT {base}", {"name": changes["name"]})] if "name" in changes else []
    if rest:
        out.append((f"POST {base}/update", {**now, **rest}))
    return out + ([(f"POST {base}/apply", {})] if changes.get("is_default") else [])


def _video_profile_values(row: Settings) -> Settings:
    return {"name": row["name"], "media_type": row.get("media_type"), **(row.get("profile") or {})}


def _save_video_profile(item, now, changes):
    rest = {k: v for k, v in changes.items() if k != "media_type"}
    out: Saves = []
    if rest:
        merged = {k: v for k, v in {**now, **rest}.items() if k != "media_type"}
        out.append(("POST /api/video/downloads/quality/profiles",
                    {"id": int(item), "name": merged.pop("name"), "profile": merged}))
    if "media_type" in changes:
        out.append((f"PUT /api/video/downloads/quality/profiles/{item}/media-type",
                    {"media_type": changes["media_type"]}))
    return out


def _save_automation(item, now, changes):
    rest = {k: v for k, v in changes.items() if k != "enabled"}
    return ([(f"PUT /api/automations/{item}", rest)] if rest else []) + (
        [(f"POST /api/automations/{item}/toggle", {"enabled": changes["enabled"]})] if "enabled" in changes else [])


def _blocks(answer: Settings) -> List[Settings]:
    return [{"id": f"{part}:{block['type']}", **block}
            for part in ("triggers", "actions", "notifications") for block in answer.get(part) or []]


def _each(route: str, name: str, field: str):
    """a route that takes one thing at a time: {name: ..., field: ...}"""
    return lambda item, now, changes: [(route, {name: which, field: value}) for which, value in changes.items()]


def _one(route: str, field: str):
    """an item's one setting, for a route that has the item in the body"""
    return lambda item, now, changes: [(route, {field: item, **changes})]


def _save_retry(item, now, changes):
    """a named profile brings its own waits, only custom takes them"""
    name = changes.get("profile", "custom")
    return [("PUT /api/wishlist/retry-profile",
             {**now, **changes, "profile": name} if name == "custom" else {"profile": name})]


def _weather(answer: Settings) -> Settings:
    return {"enabled": answer["enabled"], "holidays": answer["holidays"],
            "location": (answer.get("location") or {}).get("name") or "",
            "use_celsius": answer.get("units") == "celsius"}


def _save_weather(item, now, changes):
    # the location brings its own units, so a choice of units goes last
    routes = {"enabled": ("PUT /api/weather/display", "enabled"), "holidays": ("PUT /api/weather/holidays", "enabled"),
              "location": ("PUT /api/weather/location", "location"),
              "use_celsius": ("PUT /api/weather/units", "use_celsius")}
    return [(routes[name][0], {routes[name][1]: changes[name]}) for name in routes if name in changes]


def _music_apps(answer: Settings) -> Settings:
    names = ("transcode_format", "transcode_slots", "on_the_fly_enabled", "on_the_fly_ttl_days",
             "on_the_fly_promote_wishlist", "show_daily_mixes", "show_unowned_catalogue", "show_missing_album_tracks")
    return {"bridge": {server["id"]: server["on"] for server in answer["bridge"]}, **{n: answer[n] for n in names}}


def _background(answer: Settings) -> Settings:
    thumbs, music = answer["thumbs"], answer["music"]
    return {"mode": answer["mode"], "location": thumbs["location"], "folder": thumbs["folder"],
            "music_enabled": music["enabled"], "music_write_tags": music["write_tags"]}


def _picked(answer: Settings) -> Settings:
    return {"library_name": answer.get("selected") or answer.get("current") or ""}


AREAS: Tuple[Area, ...] = (
    # looking after the library
    Area("maintenance_jobs", "The music maintenance jobs: switched on or not, how often, and each job's own settings.",
         "/api/repair/jobs", rows="jobs", key="job_id", at=_job_values, says=_job_says,
         save=_save_job("/api/repair/jobs"), careful=_job_acts),
    Area("maintenance_auto_fix", "Which kinds of findings are fixed automatically when a job files them. Only those "
         "with auto_fix_switch can be switched, the others always wait for a person.",
         "/api/repair/finding-types", rows="types", key="type", names=("auto_fix",),
         careful=lambda item, now, changes: changes["auto_fix"],
         save=lambda item, now, changes: [("POST /api/repair/auto-fix", {"finding_type": item, **changes})]),
    Area("video_maintenance_jobs", "The same for the video library's jobs.",
         "/api/video/repair/jobs", rows="jobs", key="job_id", at=_job_values, says=_job_says,
         save=_save_job("/api/video/repair/jobs"),
         careful=lambda item, now, changes: changes.get("enabled") is True or any(
             changes.get(name) is acts for name, acts in _ACTS.items())),
    Area("background_work", "When thumbnails, markers and music analysis run, and where they are kept.",
         "/api/background-work/settings", at=_background, save="PUT /api/background-work/settings"),
    Area("log_level", "How much the log says: DEBUG, INFO, WARNING or ERROR.",
         "/api/settings/log-level", names=("level",), save="POST /api/settings/log-level"),

    # automations
    Area("automations", "What runs by itself: a trigger, an action and what is told afterwards.",
         "/api/automations", row="/api/automations/{item}", at=lambda a: {**a, "enabled": bool(a["enabled"])},
         names=("name", "enabled", "trigger_type", "trigger_config", "action_type", "action_config", "then_actions",
                "group_name"),
         save=_save_automation, add="POST /api/automations", remove="DELETE /api/automations/{item}"),
    Area("automation_blocks", "The triggers, actions and notifications an automation can be made of, with their "
         "fields. Only to look at.", "/api/automations/blocks", rows=_blocks),
    Area("automations_on", "Automations on or off as a whole, per side.",
         "/api/automations/master", save=_each("POST /api/automations/master", "side", "enabled")),

    # music: quality, watchlist, wishlist, discovery
    Area("quality_profiles", "The music quality profiles: which formats, in which order, when to upgrade. is_default "
         "makes one the profile everything uses.", "/api/quality-profile/custom", rows="profiles",
         row="/api/quality-profile/custom/{item}", at="profile", save=_save_quality_profile,
         add="POST /api/quality-profile/custom", remove="DELETE /api/quality-profile/custom/{item}"),
    Area("best_copy", "Whether the best copy of a recording plays when several albums have it.",
         "/api/library/best-copy", names=("enabled",), save="PUT /api/library/best-copy"),
    Area("watchlist_defaults", "What a watched artist gets unless they have their own settings: albums, eps, singles, "
         "live, remixes.", "/api/watchlist/global-config", whole=True,
         # the old override switch is retired, it is always read as off
         at=lambda answer: {k: v for k, v in answer["config"].items()
                            if k not in ("global_override_enabled", "custom_artist_count")},
         save="POST /api/watchlist/global-config"),
    Area("wishlist_retry", "How soon a download that failed is tried again: standard, aggressive, patient or custom "
         "(with ladder and max_cooldown).", "/api/wishlist/retry-profile",
         at=lambda a: {"profile": a["profile"]["name"], "ladder": a["profile"]["ladder"],
                       "max_cooldown": a["profile"]["max_cooldown"]}, save=_save_retry),
    Area("auto_import", "The folder that is imported by itself: on or off, how often, how sure a match has to be.",
         "/api/auto-import/settings", names=("enabled", "scan_interval", "confidence_threshold", "auto_process",
                                             "quality_profile_id", "clear_finished"),
         save="POST /api/auto-import/settings"),
    Area("discovery_period", "How far back new releases are looked for: 7, 30, 90, 180 or all.",
         "/api/discovery/lookback-period", names=("period",), save="POST /api/discovery/lookback-period"),
    Area("discovery_hemisphere", "northern or southern, for the seasonal picks.",
         "/api/discovery/hemisphere", names=("hemisphere",), save="POST /api/discovery/hemisphere"),
    Area("music_news", "Music news on or off for everybody.", "/api/discover/news/feeds", names=("enabled",),
         save="PUT /api/discover/news/settings"),
    Area("music_news_feeds", "The feeds the music news comes from.", "/api/discover/news/feeds", rows="feeds",
         names=("enabled",), save="PUT /api/discover/news/feeds/{item}", add="POST /api/discover/news/feeds",
         remove="DELETE /api/discover/news/feeds/{item}"),

    # download sources and what they talk to
    Area("hifi_instances", "The HiFi servers asked for music, each on or off.", "/api/hifi/instances/list",
         rows="instances", key="url", at=lambda row: {"enabled": bool(row["enabled"])}, save=_one("POST /api/hifi/instances/toggle", "url"),
         add="POST /api/hifi/instances", remove="DELETE /api/hifi/instances"),
    Area("indexers", "The Prowlarr or Jackett indexers and their priority, 1 first.", "/api/prowlarr/indexers",
         rows="indexers", names=("priority",), save="POST /api/prowlarr/indexers/{item}/priority"),
    Area("soulseek_chat", "The Soulseek chat: room, who may send, how long it is kept.", "/api/chat/settings",
         names=("room", "auto_join", "auto_prove", "member_send", "avatar", "badge", "filepost_expiry",
                "history_retention_days"), save="POST /api/chat/settings"),
    Area("metasync", "The addresses MetaSync talks to.", "/api/metasync", names=("node_url", "pool_url"),
         save="PUT /api/metasync/settings"),
    Area("metasync_hear", "Hear, which song is playing: fingerprint the library (about 200 KB a song on MetaSync's "
         "computer), ask other servers, answer them.",
         "/api/metasync/hear", names=("compute_enabled", "network_ask_enabled", "answering_enabled"),
         save="PUT /api/metasync/hear", careful=True),
    Area("giveback", "What is sent to public databases for others: fingerprints, isrcs, releases.", "/api/giveback",
         at="switches", save="PUT /api/giveback/settings", careful=True),

    # media servers
    Area("plex_music_library", "Which Plex library is the music.", "/api/plex/music-libraries", at=_picked,
         save="POST /api/plex/select-music-library", careful=True),
    Area("jellyfin_music_library", "Which Jellyfin library is the music.", "/api/jellyfin/music-libraries", at=_picked,
         save="POST /api/jellyfin/select-music-library", careful=True),
    Area("jellyfin_user", "Which Jellyfin user SoulSync reads as.", "/api/jellyfin/users",
         at=lambda a: {"username": a.get("selected") or a.get("current") or ""}, save="POST /api/jellyfin/select-user",
         careful=True),
    Area("navidrome_music_folder", "Which Navidrome folder is the music.", "/api/navidrome/music-folders",
         at=lambda a: {"folder_name": a.get("selected") or a.get("current") or ""},
         save="POST /api/navidrome/select-music-folder", careful=True),
    Area("music_assistant_source", "Which Music Assistant source has the files.", "/api/music-assistant/sources",
         at=lambda a: {"instance_id": a.get("selected") or ""}, save="POST /api/music-assistant/select-source",
         careful=True),

    # apps, player, live tv
    Area("music_apps", "Apps that play the music (Subsonic): converting, what they get to see, which media servers "
         "they are passed on to.", "/api/devices/music-apps", at=_music_apps, save="PUT /api/devices/music-apps/settings"),
    Area("server_addresses", "The addresses apps are told to find this server at.", "/api/devices/server",
         names=("remote_url", "custom_urls"), whole=True, save="PUT /api/devices/addresses", careful=True),
    Area("play_activity", "Who is playing what: upload speed, location lookup, how long it is kept.",
         "/api/server-activity/settings", at="settings", save="POST /api/server-activity/settings"),
    Area("player", "The key owner's own player: autoplay, loudness, what the pages show.", "/api/player/settings",
         at="settings", save="PUT /api/player/settings"),
    Area("player_notifications", "The key owner's own notifications: which ones, quiet hours.",
         "/api/player/notifications/prefs", at="prefs", save="PUT /api/player/notifications/prefs"),
    Area("player_converting", "Converting video for playback: graphics card, how many at once, speed, caches.",
         "/api/player/converting/settings",
         names=("slots", "gpu", "device", "four_k", "speed", "segment_cache_gb", "remote_bitrate_mbps", "browser_remux",
                "hls_throttle", "cast_declarations", "wake_drives"), save="PUT /api/player/converting/settings"),
    Area("player_song_cache", "Space for converted songs, in GB.", "/api/player/converting/settings",
         at=lambda a: {"song_cache_gb": a["song_cache"]["gb"]}, save="PUT /api/player/converting/settings"),
    Area("player_offline", "Downloads for offline playback: converting and the space they get.",
         "/api/player/offline/settings", at="settings", save="PUT /api/player/offline/settings"),
    Area("player_reviews", "Whether profiles with an age cap write words in reviews.", "/api/player/reviews/settings",
         at="settings", save="PUT /api/player/reviews/settings"),
    Area("live_guide_commercials", "Old commercials between programs in the guide.", "/api/player/commercials/config",
         names=("enabled", "mode", "era"), save="PUT /api/player/commercials/config"),
    Area("live_guide_seasons", "Holiday channels in the guide: season, always or off.",
         "/api/player/guide/seasons/config", names=("mode",), save="PUT /api/player/guide/seasons/config"),
    Area("live_tv_refresh", "How often live tv lists are fetched again, in hours.", "/api/live/settings",
         names=("refresh_hours",), save="PUT /api/live/settings"),
    Area("live_tv_playback", "Playing live tv: pausing, converting, how many at once.", "/api/live/settings",
         at="playback", save=lambda item, now, changes: [("PUT /api/live/settings", {"playback": changes})]),
    Area("weather", "The weather in the sidebar.", "/api/weather", at=_weather,
         save=_save_weather),

    # movies and shows
    Area("video_downloads", "Video downloads: sources and their order, folders, seeding, failed and slow downloads.",
         "/api/video/downloads/config", save="POST /api/video/downloads/config"),
    Area("video_quality_profiles", "The video quality profiles: resolution, size, languages, codecs. 0 is the default.",
         "/api/video/downloads/quality/profiles", rows="profiles", at=_video_profile_values, save=_save_video_profile,
         remove="DELETE /api/video/downloads/quality/profiles/{item}"),
    Area("video_quality_defaults", "Which quality profile movies and shows get.",
         "/api/video/downloads/quality/defaults",
         save=_each("POST /api/video/downloads/quality/defaults", "kind", "profile_id")),
    Area("video_custom_formats", "Words in a release's name that count for or against it.",
         "/api/video/downloads/quality/formats", rows="formats", whole=True,
         save="POST /api/video/downloads/quality/formats", add="POST /api/video/downloads/quality/formats",
         remove="DELETE /api/video/downloads/quality/formats/{item}"),
    Area("youtube_quality", "Quality of YouTube videos.", "/api/video/downloads/youtube-quality", whole=True,
         at=lambda answer: {k: v for k, v in answer.items() if k != "version"},
         save="POST /api/video/downloads/youtube-quality"),
    Area("video_import_lists", "Lists (Trakt, IMDb and others) whose titles are watched or added.",
         "/api/video/downloads/config/import-lists", rows="lists", whole=True,
         save="POST /api/video/downloads/config/import-lists", add="POST /api/video/downloads/config/import-lists",
         remove="DELETE /api/video/downloads/config/import-lists/{item}"),
    Area("video_metadata", "Where movie and show data comes from, and extras such as skipped sponsors.",
         "/api/video/enrichment/config", save="POST /api/video/enrichment/config"),
    Area("video_import_folder", "The folder videos are imported from.", "/api/video/import/folder/settings",
         names=("path", "auto", "adopt"), save="POST /api/video/import/folder/settings"),
    Area("video_organization", "How video files are named and filed, subtitles, artwork, the recycle folder.",
         "/api/video/organization", whole=True, save="POST /api/video/organization"),
    Area("video_libraries", "The video libraries: folder, naming, quality, sources. options holds the rest.",
         "/api/video/libraries/folders", rows="libraries", names=("name", "path", "enabled", "options"),
         save="PUT /api/video/libraries/folders/{item}", add="POST /api/video/libraries/folders",
         remove="DELETE /api/video/libraries/folders/{item}", careful=True),
    Area("video_server", "Which media server the video side uses: plex, jellyfin or none.", "/api/video/server",
         names=("server",), save="POST /api/video/server", careful=True),
    Area("video_server_libraries", "Which of the media server's libraries are movies, shows and anime.",
         "/api/video/libraries", at="selected", whole=True, save="POST /api/video/libraries", careful=True),
    Area("video_server_connections", "The video side's own Plex and Jellyfin addresses. Empty uses the music side's.",
         "/api/video/server-config",
         at=lambda a: {name: {"base_url": a[name]["base_url"]} for name in ("plex", "jellyfin")},
         save="POST /api/video/server-config", careful=True),
    Area("video_stream_folders", "Folders with .strm files.", "/api/video/stream-folders", names=("paths",),
         save="PUT /api/video/stream-folders", careful=True),
    Area("video_markers", "Finding intros and credits: on or off, and when (idle, night or always).",
         "/api/video/markers/status", names=("enabled", "when"), save="POST /api/video/markers/settings"),
    Area("video_notifications", "Who is told about video downloads, and about what.", "/api/video/notifications",
         rows="connections", whole=True, save="POST /api/video/notifications",
         remove="DELETE /api/video/notifications/{item}"),

    # games
    Area("game_watchlist_defaults", "What a watched game or system gets.", "/api/games/watchlist/config", whole=True,
         save="PUT /api/games/watchlist/config"),
    Area("game_emulators", "Each emulator's own settings, for every game on it.", "/api/games/cores", rows="cores",
         key="core_id", row="/api/games/cores/{item}/settings",
         at=lambda a: {s["key"]: (a.get("saved") or {}).get(s["key"], s.get("default")) for s in a["settings"]},
         save=lambda item, now, changes: [(f"PUT /api/games/cores/{item}/settings", {"settings": {**now, **changes}})]),

    # who may do what
    Area("feature_defaults", "Which parts of SoulSync a profile shows until it chooses (off lists the hidden ones), "
         "and whether that is locked.", "/api/profiles/feature-defaults", names=("off", "locked"),
         save="POST /api/profiles/feature-defaults"),
    Area("permission_policy", "What members may do at all, whatever their own permissions say.",
         "/api/permissions/policy", at="policy", careful=True,
         save=lambda item, now, changes: [("PUT /api/permissions/policy", {"set": changes})]),
    Area("permission_templates", "Sets of permissions members follow. perms holds them.", "/api/permissions/templates",
         rows="templates", names=("name", "description", "perms"), save="PUT /api/permissions/templates/{item}",
         add="POST /api/permissions/templates", remove="DELETE /api/permissions/templates/{item}", careful=True),
    Area("member_permissions", "What one profile may do.", "/api/profiles", rows="profiles", at="effective",
         row="/api/profiles/{item}/permissions", careful=True,
         save=lambda item, now, changes: [(f"PUT /api/profiles/{item}/permissions", {"set": changes})]),
)
_BY_ID = {area.id: area for area in AREAS}
# what a list says of an item, next to its key
_BRIEF = ("name", "title", "label", "display_name", "enabled", "auto_fix", "auto_fix_switch", "is_default",
          "interval_hours", "kind", "type", "trigger_type", "action_type", "priority", "status")


# ── how it stands ────────────────────────────────────────────────────────────

def _ask(route: str, body: Any = None) -> Any:
    method, _, path = route.partition(" ")
    answer, status = relay(method, path, body=body)
    why = said(answer if isinstance(answer, dict) else None, status)
    if why:
        raise Refused(why, status if 400 <= status < 500 else 502)
    return answer


def _at(answer: Any, where: Union[str, Callable]) -> Any:
    if callable(where):
        return where(answer)
    for part in filter(None, where.split(".")):
        answer = (answer or {}).get(part)
    return answer


def _rows(area: Area) -> List[Settings]:
    return _at(_ask(f"GET {area.read}"), area.rows) or []


def _path(route: str, item: Any) -> str:
    return route.replace("{item}", quote(str(item), safe=""))


def _item(area: Area, item: Any) -> Settings:
    if not item and item != 0:
        raise Refused(f"{area.id} has items: say which one.")
    row = next((r for r in _rows(area) if str(r.get(area.key)) == str(item)), None)
    if row is None:
        raise Refused(f"No {item} in {area.id}.", 404)
    return row


def _now(area: Area, item: Any) -> Tuple[Settings, Settings, Dict[str, Settings]]:
    """(the settings, all of what the route says there is, what they take)"""
    says = {}
    if _has_items(area):
        row = _item(area, item)
        says = area.says(row) if area.says else {}
        raw = _at(_ask(f"GET {_path(area.row, item)}"), area.at) if area.row else _at(row, area.at)
    else:
        raw = _at(_ask(f"GET {area.read}"), area.at)
    raw = {k: v for k, v in (raw or {}).items() if k not in ("success", "ok")}
    return ({name: raw.get(name) for name in area.names} if area.names else dict(raw)), raw, says


def _has_items(area: Area) -> bool:
    return bool(area.rows or area.row)


def _config() -> Settings:
    """every key the settings page saves, and how it stands"""
    answer = _ask("GET /api/settings")
    stored = dict(leaves({k: v for k, v in answer.items() if k in SECTIONS or k == "active_media_server"}))
    return {key: stored.get(key) for key in sorted({*stored, *directory()})}


# ── what isn't shown, and what isn't taken ───────────────────────────────────

_SIGN_IN = re.compile(r"(://)[^/@\s]+@")        # http://name:password@host
# "token": "abc" in the body a webhook sends: its address and headers come
# hidden from the route, the body doesn't. "{name}" is only a variable
_KEY_IN_BODY = re.compile(r'"[^"]*(token|key|user|secret|password|auth)[^"]*"\s*:\s*"[^"{]', re.IGNORECASE)


def _secret(name: str, value: Any) -> bool:
    if name == "payload_template":
        return isinstance(value, str) and bool(_KEY_IN_BODY.search(value))
    return is_secret(name) and not isinstance(value, bool)


def _shown(name: str, value: Any) -> Any:
    """a value without the secrets in it"""
    if _secret(name, value):
        return STORED if value else NOT_STORED
    if isinstance(value, dict):
        return {k: _shown(k, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shown("", v) for v in value]
    return _SIGN_IN.sub(r"\1•••@", value) if isinstance(value, str) else value


def _taken(name: str, value: Any, now: Any) -> Any:
    """a value somebody sent, with the secrets it only says "stored" for put
    back from how it stands. any other secret is refused"""
    if isinstance(value, str) and value == _shown(name, now):
        return now
    if _secret(name, value):
        raise Refused(f"{name} is a key, a password or a sign-in. Those aren't set here: open the settings page and "
                      "type it in there.")
    if isinstance(value, dict):
        was = now if isinstance(now, dict) else {}
        return {k: _taken(k, v, was.get(k)) for k, v in value.items()}
    if isinstance(value, list):
        was = now if isinstance(now, list) else []
        seen = [_shown("", entry) for entry in was]
        # an entry that is still there keeps its secrets, wherever it is now
        return [was[seen.index(entry)] if entry in seen
                else _taken("", entry, was[i] if len(was) == len(value) else None) for i, entry in enumerate(value)]
    if isinstance(value, str) and _SIGN_IN.search(value):
        raise Refused(f"{name} has a password in the address. Type it in on the settings page.")
    return value


_KINDS = {"boolean": (bool, "true or false"), "string": (str, "text"), "number": ((int, float), "a number"),
          "list": (list, "a list"), "object": (dict, "an object")}


def _kind(value: Any) -> Optional[str]:
    return next((name for name, (of, _) in _KINDS.items()
                 if isinstance(value, of) and (name == "boolean" or not isinstance(value, bool))), None)


def _wrong(name: str, value: Any, now: Any, says: Settings) -> Optional[str]:
    """why a value doesn't fit, or None. ``says`` is the page's word on it"""
    want = says.get("type") or _kind(now)
    if value is None:
        return f"{name} needs a value." if says.get("type") else None
    if want in _KINDS and _kind(value) != want:
        return f"{name} takes {_KINDS[want][1]}."
    if says.get("options") and str(value) not in map(str, says["options"]):
        return f"{name} is one of: {', '.join(str(o) or '(empty)' for o in says['options'])}."
    if want == "number" and not says.get("min", value) <= value <= says.get("max", value):
        return f"{name} goes from {says.get('min', '-')} to {says.get('max', '-')}."
    return None


# folders the files are in, how people get in, and what an ai gets in by
_CAREFUL = re.compile(r"^(security|mcp)\.|^active_media_server$|(path|paths|folder|folders|libraries)$")


def _careful(key: str, value: Any) -> bool:
    return bool(_CAREFUL.search(key)) and ".templates." not in key and (
        key.startswith(("security.", "mcp.")) or not isinstance(value, bool))


# ── what would remove files ──────────────────────────────────────────────────

_CLEANING = ("run_duplicate_cleaner", "clear_quarantine", "library_cleanup", "full_cleanup",
             "video_full_cleanup", "video_purge_recycle_bin", "video_clean_youtube_episodes")
# the video jobs that take files away instead of filing findings
_VIDEO_CLEANERS = ("orphaned_downloads", "leaving_soon")
# after converting, and what empties the deleted files
_CLEANS = re.compile(r"(delete_original|deleted_keep_days|recycle_keep_days)$")


def _cleans(name: str, value: Any, was: Any) -> bool:
    if name.endswith("recycle_deletes"):
        return value is False and was is not False      # what is deleted is gone at once
    if not value or value == was or not _CLEANS.search(name):
        return False
    return value is True or not (was and value > was)   # kept longer is fine


def _removes_files(area_id: str, item: Any, now: Settings, changes: Settings) -> bool:
    """whether a change lets soulsync remove files without a person"""
    from core.repair_fix_kinds import takes_a_file

    from .repair import _repair_worker
    if area_id == "maintenance_jobs":
        job = next((j for j in _repair_worker().get_all_job_info() if j["job_id"] == item), {})
        return "delete" in job.get("library_v2_effects", ()) and _job_acts(item, now, changes)
    if area_id == "maintenance_auto_fix":
        return changes.get("auto_fix") is True and takes_a_file(str(item))
    if area_id == "video_maintenance_jobs":
        return item in _VIDEO_CLEANERS and (changes.get("enabled") is True or "older_than_days" in changes)
    if area_id == "automations":
        does = {**now, **changes}
        if changes.get("enabled") is False or not {"enabled", "action_type", "action_config"} & changes.keys():
            return False
        one = (does.get("action_config") or {}).get("job_id")
        if does.get("action_type") == "video_run_repair_job":
            return one in _VIDEO_CLEANERS       # "all" runs the ones that are on anyway
        if does.get("action_type") != "run_repair_job":
            return does.get("action_type") in _CLEANING
        worker = _repair_worker()
        return any("delete" in worker.changes_without_asking(job)
                   for job in ([one] if one else [j["job_id"] for j in worker.get_all_job_info()]))
    return any(_cleans(name, value, now.get(name)) for name, value in changes.items())


def _files_stay(area_id: str, item: Any, now: Settings, changes: Settings) -> None:
    off = files_must_stay()
    if off and _removes_files(area_id, item, now, changes):
        raise Refused(f"That would let SoulSync remove files by itself. {off}", 403)


# ── a change ─────────────────────────────────────────────────────────────────

def _checked(changes: Any, now: Settings, says: Dict[str, Settings], prefix: str = "") -> Settings:
    if not isinstance(changes, dict) or not changes:
        raise Refused("changes is an object: {setting: value}.")
    out = {}
    for name, value in changes.items():
        full = name if name in now else f"{prefix}{name}"
        if full not in now:
            near = difflib.get_close_matches(name, list(now), n=5, cutoff=0.5)
            raise Refused(f"There is no setting {name} here." + (f" Did you mean {', '.join(near)}?" if near else ""))
        if full == "mcp.allow_delete":
            raise Refused("Only the settings page can change mcp.allow_delete.", 403)
        value = _taken(full, value, now[full])
        why = _wrong(full, value, now[full], says.get(full) or {})
        if why:
            raise Refused(why)
        out[full] = value
    return out


def _routes(area: Area, item: Any, raw: Settings, changes: Settings) -> Saves:
    if callable(area.save):
        return area.save(item, raw, changes)
    if not area.save:
        raise Refused(f"{area.id} is only to look at.")
    return [(_path(area.save, item), {**raw, **changes} if area.whole else changes)]


def _config_routes(changes: Settings) -> Saves:
    body: Settings = {}
    for key, value in changes.items():
        section, _, rest = key.partition(".")
        if rest:
            body.setdefault(section, {})[rest] = value
        else:
            body[section] = value
    return [("POST /api/settings", body)]


def _steps(before: Settings, after: Settings, names) -> List[Settings]:
    return [{"setting": name, "before": _shown(name, before.get(name)), "after": _shown(name, after.get(name))}
            for name in names if before.get(name) != after.get(name)]


def _changed(area_id: str, item: Optional[str], before: Settings, after: Settings, asked: Settings) -> Settings:
    """what a save did, also written to the log: nobody saw a page do it"""
    steps = _steps(before, after, sorted({*before, *after}))
    if steps:
        logger.info("Settings changed over the api in %s: %s", f"{area_id} {item}" if item else area_id,
                    "; ".join(f"{s['setting']}: {s['before']!r} -> {s['after']!r}"[:200] for s in steps))
    out: Settings = {"changed": steps}
    same = [name for name, value in asked.items() if after.get(name) == before.get(name)]
    if same:
        out["as_before"] = {name: _shown(name, after.get(name)) for name in same}
    return out


def _body() -> Settings:
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _area(area_id: str) -> Optional[Area]:
    """the area, or None for a section of the config"""
    if area_id in _BY_ID:
        return _BY_ID[area_id]
    if area_id in SECTIONS or area_id == "active_media_server":
        return None
    near = difflib.get_close_matches(area_id, [*_BY_ID, *SECTIONS], n=5, cutoff=0.4)
    raise Refused(f"No settings called {area_id}." + (f" Did you mean {', '.join(near)}?" if near else ""), 404)


def _row_of_key(key: str, value: Any) -> Settings:
    says = directory().get(key) or {}
    out = {"setting": key, "value": _shown(key, value)}
    out.update({k: says[k] for k in ("label", "help", "options", "min", "max") if says.get(k) not in (None, [])})
    if value is None:
        out["note"] = "never set, SoulSync's own default counts"
    if key == "mcp.allow_delete":
        out["note"] = "only on the settings page"
    if is_secret(key) and says.get("type") != "boolean":
        out.update(value=STORED if value else NOT_STORED, note="only on the settings page")
    return out


def _find(words: List[str]) -> Settings:
    """the settings and areas all the words fit"""
    config, hits = _config(), []
    for key, value in config.items():
        says = directory().get(key) or {}
        name = f"{key} {says.get('label', '')}".lower()
        text = f"{name} {says.get('help', '')} {' '.join(says.get('options') or [])}".lower()
        if all(word in text for word in words):
            hits.append((not all(word in name for word in words), key, value))
    hits.sort(key=lambda hit: hit[:2])
    return {"settings": [_row_of_key(key, value) for _, key, value in hits[:FIND_MOST]], "found": len(hits),
            "areas": [_area_row(a) for a in AREAS
                      if all(w in f"{a.id} {a.about} {' '.join(a.names)}".lower() for w in words)]}


def _area_row(area: Area) -> Settings:
    row: Settings = {"id": area.id, "about": area.about}
    if _has_items(area):
        row["items"] = True
    return row


def _answer(work: Callable[[], Any]):
    try:
        return api_success(work())
    except Refused as why:
        return api_error("SETTINGS_REFUSED", str(why), why.status)
    except Exception:  # noqa: BLE001 - a route answered in a shape this table doesn't know
        logger.exception("settings area failed")
        return api_error("SETTINGS_ERROR", "Those settings couldn't be read just now.", 500)


def register_routes(bp):

    @bp.route("/settings/areas", methods=["GET"])
    @require_api_key
    def settings_areas():
        """the sections and areas there are, or with ?q= what the words fit"""
        words = (request.args.get("q") or "").lower().split()
        if words:
            return _answer(lambda: _find(words))
        return api_success({"sections": ["active_media_server", *SECTIONS], "areas": [_area_row(a) for a in AREAS]})

    @bp.route("/settings/areas/<area_id>", methods=["GET"])
    @require_api_key
    def settings_area(area_id):
        """how an area stands: its settings, or its items (?item= for one)"""
        item = request.args.get("item")

        def work():
            area = _area(area_id)
            if area is None:
                return {"settings": [_row_of_key(k, v) for k, v in _config().items() if k.split(".")[0] == area_id]}
            if _has_items(area) and not item:
                return {"about": area.about, "items": [
                    {"item": row.get(area.key), **{k: row[k] for k in _BRIEF if row.get(k) is not None and k != area.key}}
                    for row in _rows(area)]}
            if not area.save:
                return _shown("", _item(area, item))
            now, _, says = _now(area, item)
            choices = {name: take["options"] for name, take in says.items() if take.get("options")}
            return {"about": area.about, "settings": _shown("", now), **({"choices": choices} if choices else {})}
        return _answer(work)

    @bp.route("/settings/areas/<area_id>", methods=["PATCH"])
    @require_api_key
    def change_settings_area(area_id):
        """{changes: {setting: value}, item?, confirmed?}"""
        body = _body()
        item, asked = body.get("item"), body.get("changes")

        def work():
            area = _area(area_id)
            if area is None:
                before = raw = _config()
                changes = _checked(asked, before, directory(), f"{area_id}.")
                ask_first = False
            else:
                before, raw, says = _now(area, item)
                changes = _checked(asked, before, says)
                ask_first = area.careful(item, before, changes) if callable(area.careful) else area.careful
            _files_stay(area_id, item, before, changes)
            ask_first = ask_first or any(_careful(k, v) for k, v in changes.items()) \
                or _removes_files(area_id, item, before, changes)
            if ask_first and body.get("confirmed") is not True:
                return {"changed": [], "would_change": _steps(before, {**before, **changes}, sorted(changes)),
                        "note": "Nothing was changed. This is about who gets in, where SoulSync finds its files and "
                                "servers, or what it does without asking: show it to the person and send it again with "
                                "confirmed once they agreed."}
            answers = [_ask(route, payload)
                       for route, payload in (_config_routes(changes) if area is None
                                              else _routes(area, item, raw, changes))]
            after = _config() if area is None else _now(area, item)[0]
            out = _changed(area_id, item, before, after, changes)
            warnings = [w for a in answers if isinstance(a, dict) for w in a.get("warnings") or []]
            return {**out, "warnings": warnings} if warnings else out
        return _answer(work)

    @bp.route("/settings/areas/<area_id>", methods=["POST"])
    @require_api_key
    def add_settings_item(area_id):
        """{values: {...}, confirmed?}: a new item for an area that has items"""
        body = _body()
        values = body.get("values")

        def work():
            area = _area(area_id)
            if area is None or not area.add:
                raise Refused(f"Nothing can be added to {area_id} here.")
            if not isinstance(values, dict) or not values:
                raise Refused("values is an object: {setting: value}. An item that is there shows which it can have.")
            _files_stay(area_id, None, {}, values)
            if body.get("confirmed") is not True and _removes_files(area_id, None, {}, values):
                return {"added": [], "would_add": _shown("", values),
                        "note": "Nothing was added. This removes files by itself: show it to the person and send it "
                                "again with confirmed once they agreed."}
            had = {str(row.get(area.key)) for row in _rows(area)}
            _ask(area.add, _taken("", values, None))
            new = [row for row in _rows(area) if str(row.get(area.key)) not in had]
            logger.info("Settings changed over the api in %s: added %s", area_id, [r.get(area.key) for r in new])
            return {"added": [_shown("", row) for row in new]}
        return _answer(work)

    @bp.route("/settings/areas/<area_id>", methods=["DELETE"])
    @require_api_key
    def remove_settings_item(area_id):
        """{item, confirmed?}: take an item out of an area that has items"""
        body = _body()
        item = body.get("item")

        def work():
            area = _area(area_id)
            if area is None or not area.remove:
                raise Refused(f"Nothing can be removed from {area_id} here.")
            row = _item(area, item)
            if body.get("confirmed") is not True:
                return {"removed": False, "would_remove": _shown("", row),
                        "note": "Nothing was removed, and it can't be brought back from here: show it to the person and "
                                "send it again with confirmed once they agreed."}
            _ask(_path(area.remove, item), None if "{item}" in area.remove else {area.key: item})
            logger.info("Settings changed over the api in %s: removed %s", area_id, item)
            return {"removed": True, "item": item}
        return _answer(work)
