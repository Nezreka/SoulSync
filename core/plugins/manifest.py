"""plugin.json: who a plugin is and what it wants to do.

everything a plugin gets to do is in here, and an admin says yes to it by name.
nothing in it is trusted: every text is cut to a length, every list has an end,
and what isn't known is an error, so a typo is found at the install and not
weeks later.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple

from core.plugins_i18n import _t

API = 1                          # what this server speaks. a plugin made for a newer one says so
MAX_MANIFEST = 64 * 1024

_ID = re.compile(r"[a-z0-9][a-z0-9_-]{1,39}")
_VERSION = re.compile(r"\d{1,6}\.\d{1,6}\.\d{1,6}(?:[-+][A-Za-z0-9.-]{1,40})?")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_KEY = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,39}")
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\.)+[a-z]{2,24}")

# what a plugin can do -> (the function its main.py needs, what an admin is told)
CAPABILITIES: Dict[str, Tuple[str, str]] = {
    "sections": ("section", "Show its own rows on pages of the player"),
    "page": ("page", "Have a page of its own in the player"),
    "search": ("search", "Answer searches in the player: it sees what is typed"),
    "actions": ("action", "Add entries to the menus of songs, albums, artists, playlists, movies and shows"),
    "playlists": ("playlist", "Turn links into playlists"),
    "downloads": ("find", "Be a source that songs are downloaded from"),
    "albums": ("album", "Fetch whole albums"),
    "radio": ("radio", "Suggest songs for a radio"),
    "groups": ("groups", "Put headings between the songs of an album"),
    "events": ("event", "Hear what happens on this server, like a finished download"),
    "schedule": ("tick", "Do something by itself, on a schedule"),
}

# what a plugin may ask this server while it answers (core/plugins/asks.py)
ASKS: Dict[str, str] = {
    "library": "Read the library: songs, albums and artists",
    "plays": "Read what the person has played",
    "playlists": "Read and make playlists of the person",
    "wishlist": "Ask for songs, the way the person can",
    "videos": "Read the library of movies and TV shows",
    "playing": "See what the person is playing, and hear when it starts, pauses and ends",
    "players": "Control what's playing: pause, skip, volume, put something on",
}

# movies and shows are the two pages that list them, movie and show one of them
PLACES = ("home", "artist", "album", "playlist", "explore", "movies", "movie", "shows", "show")
# songs: the ones somebody ticked in a list
ABOUT = ("song", "songs", "album", "artist", "playlist", "movie", "show", "episode")
# somebody at a player. a plugin only hears these when it was allowed "playing"
PLAYBACK = ("playback_changed", "played")
EVENTS = (*PLAYBACK, "track_downloaded", "download_failed", "import_completed", "batch_complete", "watchlist_new_release",
          "watchlist_artist_added", "watchlist_artist_removed", "wishlist_item_added", "mirrored_playlist_created",
          "playlist_synced", "playlist_changed", "playlist_removed", "library_scan_completed", "notification")
EVERY = {"15m": 15 * 60, "1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600}
FIELDS = ("text", "number", "switch", "secret", "choice", "tags")
TAGS = 100                       # words in one field of the type tags


class ManifestError(ValueError):
    """plugin.json isn't right. the text is for the person who installs or writes it"""


def _text(raw: Any, most: int) -> str:
    """one line, without anything that isn't a character"""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()[:most]


def _some(raw: Any, allowed, what: str) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ManifestError(_t("errors.manifest.notList", f"'{what}' has to be a list", what=what))
    out: List[str] = []
    for one in raw:
        if one not in allowed:
            raise ManifestError(_t("errors.manifest.badValue",
                                   f"'{what}' has {str(one)[:40]!r}. Possible: {', '.join(allowed)}",
                                   what=what, value=repr(str(one)[:40]), allowed=", ".join(allowed)))
        if one not in out:
            out.append(one)
    return out


def _fields(raw: Any, what: str) -> List[Dict[str, Any]]:
    """the fields of a form: a plugin's settings, or what an action asks for"""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 30:
        raise ManifestError(_t("errors.manifest.fieldsNotList",
                               f"'{what}' has to be a list of up to 30 fields", what=what))
    out: List[Dict[str, Any]] = []
    for one in raw:
        if not isinstance(one, Mapping):
            raise ManifestError(_t("errors.manifest.fieldNotObject",
                                   f"'{what}' has a field that isn't an object", what=what))
        key, kind = str(one.get("key") or ""), str(one.get("type") or "text")
        if not _KEY.fullmatch(key):
            raise ManifestError(_t("errors.manifest.badFieldKey",
                                   f"'{what}' has a field with the key {key[:40]!r}: letters, digits and _",
                                   what=what, field=repr(key[:40])))
        if key in {f["key"] for f in out}:
            raise ManifestError(_t("errors.manifest.duplicateFieldKey", f"'{what}' has the key {key!r} twice",
                                   what=what, field=repr(key)))
        if kind not in FIELDS:
            raise ManifestError(_t("errors.manifest.badFieldType",
                                   f"{what}.{key} is of the type {kind[:20]!r}. Possible: {', '.join(FIELDS)}",
                                   what=what, field=key, kind=repr(kind[:20]), allowed=", ".join(FIELDS)))
        field: Dict[str, Any] = {"key": key, "type": kind, "label": _text(one.get("label"), 80) or key,
                                 "help": _text(one.get("help"), 200)}
        if hint := _text(one.get("placeholder"), 60):
            field["placeholder"] = hint
        # what is typed is sent on, so main.py has a suggest(ctx, action, field, words)
        if one.get("suggest") is True and kind == "text" and what == "form":
            field["suggest"] = True
        if kind == "choice":
            choices = one.get("choices")
            if not isinstance(choices, list) or not 1 <= len(choices) <= 50:
                raise ManifestError(_t("errors.manifest.badChoices", f"{what}.{key} needs 1 to 50 'choices'",
                                       what=what, field=key))
            field["choices"] = [_text(c, 80) for c in choices]
        if kind == "number":
            field.update({end: clean_value({"type": "number"}, one.get(end)) for end in ("min", "max")
                          if one.get(end) is not None})
        if one.get("required") is True:
            field["required"] = True
        if kind != "secret":
            field["default"] = clean_value(field, one.get("default"))
        out.append(field)
    return out


def clean_value(field: Mapping[str, Any], raw: Any) -> Any:
    """what somebody typed into a field, as the plugin gets it"""
    kind = field["type"]
    if kind == "switch":
        return raw is True or str(raw).lower() in ("1", "true", "yes", "on")
    if kind == "number":
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        if value != value or value in (float("inf"), float("-inf")):
            return None
        low, high = field.get("min"), field.get("max")
        value = max(value, low) if low is not None else value
        value = min(value, high) if high is not None else value
        return int(value) if float(value).is_integer() else value
    if kind == "tags":
        many = raw if isinstance(raw, list) else str(raw or "").split(",")
        return list(dict.fromkeys(t for t in (_text(one, 200) for one in many[:TAGS]) if t))
    if kind == "choice":
        return raw if raw in field["choices"] else field.get("default") or field["choices"][0]
    return str(raw if raw is not None else "")[:4000]


def _actions(raw: Any, can: List[str]) -> List[Dict[str, Any]]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= 10:
        raise ManifestError(_t("errors.manifest.actionsNotList", "'actions' has to list 1 to 10 of them"))
    out = []
    for one in raw:
        if not isinstance(one, Mapping) or not _NAME.fullmatch(str(one.get("name") or "")):
            raise ManifestError(_t("errors.manifest.actionNeedsName",
                                   "every action needs a 'name' of small letters, digits and _"))
        about = _some(one.get("on"), ABOUT, "actions.on")
        # without one it's only a button in its own rows or on its page
        if not about and not {"sections", "page", "search"} & set(can):
            raise ManifestError(_t("errors.manifest.actionNoOn",
                                   f"the action {one['name']!r} says nowhere it's for: 'on' takes {', '.join(ABOUT)}",
                                   name=repr(one["name"]), allowed=", ".join(ABOUT)))
        label = _text(one.get("label"), 40)
        if not label:
            raise ManifestError(_t("errors.manifest.actionNeedsLabel",
                                   f"the action {one['name']!r} needs a 'label'", name=repr(one["name"])))
        out.append({"name": one["name"], "label": label, "on": about, "confirm": _text(one.get("confirm"), 200),
                    "form": _fields(one.get("form"), "form")})
    if len({a["name"] for a in out}) != len(out):
        raise ManifestError(_t("errors.manifest.duplicateAction", "two actions have the same name"))
    return out


def _links(raw: Any) -> List[str]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= 10:
        raise ManifestError(_t("errors.manifest.linksNotList",
                               "'links' has to list 1 to 10 web addresses like example.com"))
    out = []
    for one in raw:
        host = str(one or "").strip().lower()
        if not _HOST.fullmatch(host):
            raise ManifestError(_t("errors.manifest.badLink",
                                   f"{host[:60]!r} in 'links' isn't a web address like example.com",
                                   host=repr(host[:60])))
        out.append(host)
    return out


def _web(raw: Any) -> str:
    url = _text(raw, 300)
    return url if url.startswith("https://") else ""


def read(raw: Any) -> Dict[str, Any]:
    """a clean manifest out of whatever plugin.json held"""
    if not isinstance(raw, Mapping):
        raise ManifestError(_t("errors.manifest.notObject", "plugin.json has to be an object"))
    ident = str(raw.get("id") or "")
    if not _ID.fullmatch(ident):
        raise ManifestError(_t("errors.manifest.badId",
                               "'id' has to be 2 to 40 small letters, digits, - or _"))
    name = _text(raw.get("name"), 60)
    if not name:
        raise ManifestError(_t("errors.manifest.nameMissing", "'name' is missing"))
    version = str(raw.get("version") or "")
    if not _VERSION.fullmatch(version):
        raise ManifestError(_t("errors.manifest.badVersion", "'version' has to look like 1.0.0"))
    try:
        api = int(raw.get("api") or 1)
    except (TypeError, ValueError):
        raise ManifestError(_t("errors.manifest.apiNotNumber", "'api' has to be a number")) from None
    if api > API:
        raise ManifestError(_t("errors.manifest.needsNewer", f"{name} needs a newer SoulSync", name=name))
    can = _some(raw.get("can"), tuple(CAPABILITIES), "can")
    if not can:
        raise ManifestError(_t("errors.manifest.canEmpty", "'can' is empty: it says what the plugin does"))
    out: Dict[str, Any] = {
        "id": ident, "name": name, "version": version, "api": api,
        "description": _text(raw.get("description"), 300), "author": _text(raw.get("author"), 60),
        "homepage": _web(raw.get("homepage")), "can": can, "asks": _some(raw.get("asks"), tuple(ASKS), "asks"),
        "settings": _fields(raw.get("settings"), "settings"),
        "personal_settings": _fields(raw.get("personal_settings"), "personal_settings"),
        # main.py has a test(ctx): the settings get a button for it
        "test": raw.get("test") is True,
    }
    if "sections" in can:
        out["places"] = _some(raw.get("places"), PLACES, "places")
        if not out["places"]:
            raise ManifestError(_t("errors.manifest.placesEmpty",
                                   f"'places' says where its rows go: {', '.join(PLACES)}", allowed=", ".join(PLACES)))
    if "actions" in can:
        out["actions"] = _actions(raw.get("actions"), can)
    if "playlists" in can:
        out["links"] = _links(raw.get("links"))
    if "events" in can:
        out["events"] = _some(raw.get("events"), EVENTS, "events")
        if not out["events"]:
            raise ManifestError(_t("errors.manifest.eventsEmpty",
                                   f"'events' says which ones it wants: {', '.join(EVENTS)}", allowed=", ".join(EVENTS)))
        if set(PLAYBACK) & set(out["events"]) and "playing" not in out["asks"]:
            raise ManifestError(_t("errors.manifest.playAsksNeeded",
                                   f"{' and '.join(PLAYBACK)} are about people: 'asks' needs 'playing' for them",
                                   names=" and ".join(PLAYBACK)))
    if "schedule" in can:
        if raw.get("every") not in EVERY:
            raise ManifestError(_t("errors.manifest.everyNeeded",
                                   f"'every' says how often: {', '.join(EVERY)}", allowed=", ".join(EVERY)))
        out["every"] = raw["every"]
    return out


def read_bytes(raw: bytes) -> Dict[str, Any]:
    if len(raw) > MAX_MANIFEST:
        raise ManifestError(_t("errors.manifest.tooBig", "plugin.json is too big"))
    try:
        return read(json.loads(raw.decode("utf-8-sig")))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ManifestError(_t("errors.manifest.unreadable", f"plugin.json can't be read: {exc}",
                               error=exc)) from None


def read_folder(folder: Path) -> Dict[str, Any]:
    try:
        return read_bytes((Path(folder) / "plugin.json").read_bytes())
    except OSError:
        raise ManifestError(_t("errors.manifest.noPluginJson", "there is no plugin.json")) from None
