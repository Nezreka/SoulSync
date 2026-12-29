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
    "actions": ("action", "Add entries to the menus of songs, albums, artists and playlists"),
    "playlists": ("playlist", "Turn links into playlists"),
    "downloads": ("find", "Be a source that songs are downloaded from"),
    "radio": ("radio", "Suggest songs for a radio"),
    "events": ("event", "Hear what happens on this server, like a finished download"),
    "schedule": ("tick", "Do something by itself, on a schedule"),
}

# what a plugin may ask this server while it answers (core/plugins/asks.py)
ASKS: Dict[str, str] = {
    "library": "Read the library: songs, albums and artists",
    "plays": "Read what the person has played",
    "playlists": "Read and make playlists of the person",
    "wishlist": "Ask for songs, the way the person can",
}

PLACES = ("home", "artist", "album", "playlist", "explore")
ABOUT = ("song", "album", "artist", "playlist")
EVENTS = ("track_downloaded", "download_failed", "import_completed", "batch_complete", "watchlist_new_release",
          "wishlist_item_added", "mirrored_playlist_created", "playlist_synced", "playlist_changed",
          "library_scan_completed")
EVERY = {"15m": 15 * 60, "1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600}
FIELDS = ("text", "number", "switch", "secret", "choice")


class ManifestError(ValueError):
    """plugin.json isn't right. the text is for the person who installs or writes it"""


def _text(raw: Any, most: int) -> str:
    """one line, without anything that isn't a character"""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()[:most]


def _some(raw: Any, allowed, what: str) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ManifestError(f"'{what}' has to be a list")
    out: List[str] = []
    for one in raw:
        if one not in allowed:
            raise ManifestError(f"'{what}' has {str(one)[:40]!r}. Possible: {', '.join(allowed)}")
        if one not in out:
            out.append(one)
    return out


def _fields(raw: Any, what: str) -> List[Dict[str, Any]]:
    """the fields of a form: a plugin's settings, or what an action asks for"""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 30:
        raise ManifestError(f"'{what}' has to be a list of up to 30 fields")
    out: List[Dict[str, Any]] = []
    for one in raw:
        if not isinstance(one, Mapping):
            raise ManifestError(f"'{what}' has a field that isn't an object")
        key, kind = str(one.get("key") or ""), str(one.get("type") or "text")
        if not _KEY.fullmatch(key):
            raise ManifestError(f"'{what}' has a field with the key {key[:40]!r}: letters, digits and _")
        if key in {f["key"] for f in out}:
            raise ManifestError(f"'{what}' has the key {key!r} twice")
        if kind not in FIELDS:
            raise ManifestError(f"{what}.{key} is of the type {kind[:20]!r}. Possible: {', '.join(FIELDS)}")
        field: Dict[str, Any] = {"key": key, "type": kind, "label": _text(one.get("label"), 80) or key,
                                 "help": _text(one.get("help"), 200)}
        if kind == "choice":
            choices = one.get("choices")
            if not isinstance(choices, list) or not 1 <= len(choices) <= 50:
                raise ManifestError(f"{what}.{key} needs 1 to 50 'choices'")
            field["choices"] = [_text(c, 80) for c in choices]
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
        return int(value) if value.is_integer() else value
    if kind == "choice":
        return raw if raw in field["choices"] else field.get("default") or field["choices"][0]
    return str(raw if raw is not None else "")[:4000]


def _actions(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= 10:
        raise ManifestError("'actions' has to list 1 to 10 of them")
    out = []
    for one in raw:
        if not isinstance(one, Mapping) or not _NAME.fullmatch(str(one.get("name") or "")):
            raise ManifestError("every action needs a 'name' of small letters, digits and _")
        about = _some(one.get("on"), ABOUT, "actions.on")
        if not about:
            raise ManifestError(f"the action {one['name']!r} says nowhere it's for: 'on' takes {', '.join(ABOUT)}")
        label = _text(one.get("label"), 40)
        if not label:
            raise ManifestError(f"the action {one['name']!r} needs a 'label'")
        out.append({"name": one["name"], "label": label, "on": about, "confirm": _text(one.get("confirm"), 200),
                    "form": _fields(one.get("form"), "form")})
    if len({a["name"] for a in out}) != len(out):
        raise ManifestError("two actions have the same name")
    return out


def _links(raw: Any) -> List[str]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= 10:
        raise ManifestError("'links' has to list 1 to 10 web addresses like example.com")
    out = []
    for one in raw:
        host = str(one or "").strip().lower()
        if not _HOST.fullmatch(host):
            raise ManifestError(f"{host[:60]!r} in 'links' isn't a web address like example.com")
        out.append(host)
    return out


def _web(raw: Any) -> str:
    url = _text(raw, 300)
    return url if url.startswith("https://") else ""


def read(raw: Any) -> Dict[str, Any]:
    """a clean manifest out of whatever plugin.json held"""
    if not isinstance(raw, Mapping):
        raise ManifestError("plugin.json has to be an object")
    ident = str(raw.get("id") or "")
    if not _ID.fullmatch(ident):
        raise ManifestError("'id' has to be 2 to 40 small letters, digits, - or _")
    name = _text(raw.get("name"), 60)
    if not name:
        raise ManifestError("'name' is missing")
    version = str(raw.get("version") or "")
    if not _VERSION.fullmatch(version):
        raise ManifestError("'version' has to look like 1.0.0")
    try:
        api = int(raw.get("api") or 1)
    except (TypeError, ValueError):
        raise ManifestError("'api' has to be a number") from None
    if api > API:
        raise ManifestError(f"{name} needs a newer SoulSync")
    can = _some(raw.get("can"), tuple(CAPABILITIES), "can")
    if not can:
        raise ManifestError("'can' is empty: it says what the plugin does")
    out: Dict[str, Any] = {
        "id": ident, "name": name, "version": version, "api": api,
        "description": _text(raw.get("description"), 300), "author": _text(raw.get("author"), 60),
        "homepage": _web(raw.get("homepage")), "can": can, "asks": _some(raw.get("asks"), tuple(ASKS), "asks"),
        "settings": _fields(raw.get("settings"), "settings"),
        "personal_settings": _fields(raw.get("personal_settings"), "personal_settings"),
    }
    if "sections" in can:
        out["places"] = _some(raw.get("places"), PLACES, "places")
        if not out["places"]:
            raise ManifestError(f"'places' says where its rows go: {', '.join(PLACES)}")
    if "actions" in can:
        out["actions"] = _actions(raw.get("actions"))
    if "playlists" in can:
        out["links"] = _links(raw.get("links"))
    if "events" in can:
        out["events"] = _some(raw.get("events"), EVENTS, "events")
        if not out["events"]:
            raise ManifestError(f"'events' says which ones it wants: {', '.join(EVENTS)}")
    if "schedule" in can:
        if raw.get("every") not in EVERY:
            raise ManifestError(f"'every' says how often: {', '.join(EVERY)}")
        out["every"] = raw["every"]
    return out


def read_bytes(raw: bytes) -> Dict[str, Any]:
    if len(raw) > MAX_MANIFEST:
        raise ManifestError("plugin.json is too big")
    try:
        return read(json.loads(raw.decode("utf-8-sig")))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ManifestError(f"plugin.json can't be read: {exc}") from None


def read_folder(folder: Path) -> Dict[str, Any]:
    try:
        return read_bytes((Path(folder) / "plugin.json").read_bytes())
    except OSError:
        raise ManifestError("there is no plugin.json") from None
