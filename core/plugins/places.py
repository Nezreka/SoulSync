"""what plugins add to the player: rows on its pages, a page of their own,
entries in menus, answers in search, songs for a radio, and playlists out of links.

whatever a plugin answers is read into our own shape here. a field we don't know
is dropped, an id is only passed on when this profile may see what's behind it,
and whose it is always comes from us, so no plugin can speak for another.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from functools import partial
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple
from urllib.parse import urlsplit

from core.plugins import host, store
from core.plugins import manifest as M
from utils.logging_config import get_logger

logger = get_logger("plugins.places")

RIGHT = "music.plugins"
SECONDS = {"section": 10.0, "page": 15.0, "search": 6.0, "action": 30.0, "playlist": 45.0, "radio": 6.0,
           "groups": 6.0, "suggest": 4.0}
WAIT_S = 4.0                # a page waits this long for all of them together
KEEP_S = 600                # rows are kept this long, unless a plugin says how long
SECTIONS, ITEMS = 12, 60
SET, FACTS = 50, 30         # songs of one entry that plays several, lines of facts
SONGS = 1000                # in a playlist made from a link

STYLES = ("cards", "list")


def allowed(db: Any, profile: Optional[int]) -> bool:
    from core.guest import is_guest
    from core.permission_store import context_for
    from core.permissions import can
    # a guest from before plugins has no word on them
    return bool(profile) and not is_guest(profile, db) and can(context_for(db, profile), RIGHT)


# ── reading an answer ────────────────────────────────────────────────────

def _text(raw: Any, most: int = 200) -> str:
    return M._text(raw, most) if isinstance(raw, (str, int, float)) and not isinstance(raw, bool) else ""


def _web(raw: Any) -> str:
    url = raw.strip() if isinstance(raw, str) else ""
    if len(url) > 2000 or re.search(r"[\s\x00-\x1f\\]", url):
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return url if parts.scheme == "https" and parts.hostname and "@" not in parts.netloc else ""


def _page(raw: Any) -> str:
    """a place on its own page: search/some words"""
    path = _text(raw, 300).strip("/")
    return path if path and "://" not in path and ".." not in path.split("/") else ""


def _ident(raw: Any) -> Optional[int]:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 0 < raw < 2 ** 53 else None


def _small(raw: Any) -> Any:
    """what an entry hands back to its plugin when it's pressed"""
    try:
        return raw if raw is not None and len(json.dumps(raw)) <= 4000 else None
    except (TypeError, ValueError):
        return None


def _button(raw: Any, plugin: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """an entry that runs one of the actions it has in its manifest"""
    if not isinstance(raw, Mapping):
        return None
    known = next((a for a in plugin["manifest"].get("actions", []) if a["name"] == raw.get("action")), None)
    if known is None or "can:actions" not in plugin["allowed"]:
        return None
    return {"action": known["name"], "label": _text(raw.get("label"), 40) or known["label"],
            "confirm": known["confirm"], "form": known["form"], "about": _small(raw.get("about"))}


def _buttons(raw: Any, plugin: Mapping[str, Any]) -> List[Dict[str, Any]]:
    if raw is not None and not isinstance(raw, list):
        raise host.Broken("'buttons' has to be a list")
    return [b for b in (_button(one, plugin) for one in (raw or [])[:6]) if b]


def _form(raw: Any, plugin: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """an action that asks on the page itself. ``values``: what its fields start with"""
    form = _button(raw, plugin)
    if form is None or not form["form"]:
        return None
    given = raw.get("values") if isinstance(raw.get("values"), Mapping) else {}
    return {**form, "form": [{**f, "default": M.clean_value(f, given[f["key"]])}
                             if f["key"] in given and f["type"] != "secret" else f for f in form["form"]]}


def _facts(raw: Any) -> List[Dict[str, str]]:
    """composed: 1808. key: c minor"""
    if raw is not None and not isinstance(raw, list):
        raise host.Broken("'facts' has to be a list")
    said = [{"label": _text(f.get("label"), 60), "value": _text(f.get("value"), 300)}
            for f in (raw or [])[:FACTS] if isinstance(f, Mapping)]
    return [f for f in said if f["value"]]


def _item(raw: Any, plugin: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, Mapping):
        return None
    out: Dict[str, Any] = {"title": _text(raw.get("title")), "subtitle": _text(raw.get("subtitle")),
                           "image": _web(raw.get("image"))}
    if isinstance(raw.get("songs"), list) and out["title"]:
        songs = [i for i in (_item({"song": one}, plugin) for one in raw["songs"][:SET]) if i]
        return {**out, "kind": "set", "songs": songs} if songs else None
    song = raw.get("song")
    if _ident(song):
        return {**out, "kind": "song", "id": song}
    if isinstance(song, Mapping):
        from core.playlists.user_playlists import clean_track
        named = clean_track({k: song.get(k) for k in ("title", "artist", "album", "duration_ms")})
        return named and {**out, "kind": "song", "id": None, "song": {
            "title": named["track_name"], "artist": named["artist_name"], "album": named["album_name"],
            "duration_ms": named["duration_ms"]}}
    for kind in ("album", "artist", "playlist", "movie", "show", "episode"):
        if _ident(raw.get(kind)):
            return {**out, "kind": kind, "id": raw[kind]}
    if not out["title"]:
        return None
    if button := _button(raw, plugin):
        return {**out, "kind": "action", **button}
    if page := _page(raw.get("page")):
        return {**out, "kind": "page", "page": page} if "can:page" in plugin["allowed"] else None
    if (link := _web(raw.get("link"))) and "can:playlists" in plugin["allowed"] and _reads(plugin, link):
        return {**out, "kind": "link", "url": link}
    if url := _web(raw.get("url")):
        return {**out, "kind": "url", "url": url}
    return {**out, "kind": "text"}


def _reads(plugin: Mapping[str, Any], url: str) -> bool:
    """a link this plugin makes a playlist of"""
    name = (urlsplit(url).hostname or "").lower()
    return any(name == h or name.endswith("." + h) for h in plugin["manifest"].get("links", []))


def _section(raw: Any, plugin: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, Mapping):
        raise host.Broken("a section has to be an object")
    items = raw.get("items") or []
    if not isinstance(items, list):
        raise host.Broken("'items' has to be a list")
    out = {"title": _text(raw.get("title"), 80), "subtitle": _text(raw.get("subtitle"), 200),
           "text": str(raw["text"])[:5000] if isinstance(raw.get("text"), str) else "",
           "style": raw["style"] if raw.get("style") in STYLES else STYLES[0],
           "items": [i for i in (_item(one, plugin) for one in items[:ITEMS]) if i],
           "buttons": _buttons(raw.get("buttons"), plugin), "facts": _facts(raw.get("facts")),
           "form": _form(raw.get("form"), plugin)}
    return out if _says_something(out) else None


def _says_something(section: Mapping[str, Any]) -> bool:
    return any(section[part] for part in ("items", "text", "buttons", "facts", "form"))


def _sections(raw: Any, plugin: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """one section, a list of them, or nothing to say"""
    if raw is None:
        return []
    many = raw if isinstance(raw, list) else [raw]
    out, left = [s for s in (_section(one, plugin) for one in many[:SECTIONS]) if s], SONGS
    for section in out:
        # every song is looked for in the library, so there is an end to them
        kept = []
        for item in section["items"]:
            left -= len(item["songs"]) if item["kind"] == "set" else item["kind"] == "song"
            if left >= 0 or item["kind"] not in ("set", "song"):
                kept.append(item)
        section["items"] = kept
    return [s for s in out if _says_something(s)]


# ── what this profile may see of it ──────────────────────────────────────

def _videos(db: Any, profile: int, items: List[Dict[str, Any]]) -> Dict[Tuple[str, int], Dict[str, Any]]:
    from core.plugins import videos
    wanted = {kind: [i["id"] for i in items if i["kind"] == kind] for kind in ("movie", "show", "episode")}
    if not any(wanted.values()):
        return {}
    try:
        eyes = videos.eyes(db, profile)
    except videos.Nothing:
        return {}
    found = {("episode", i): e for i, e in videos.episodes(eyes, wanted["episode"]).items()}
    for kind in ("movie", "show"):
        found.update({(kind, i): t for i, t in videos.titles(eyes, kind, wanted[kind]).items()})
    return found


def _a_video(item: Dict[str, Any], known: Mapping[str, Any]) -> Dict[str, Any]:
    if item["kind"] == "episode":
        return {**item, "title": item["title"] or known["title"], "show_id": known["show_id"], "show": known["show"],
                "subtitle": item["subtitle"] or f"{known['show']} · S{known['season']} E{known['episode']}"}
    return {**item, "title": item["title"] or known["title"], "here": known["here"],
            "subtitle": item["subtitle"] or str(known["year"] or "")}


def _settle(db: Any, profile: int, sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """names, covers and lengths of what's here. a song that isn't stays, without
    an id. an id this profile may not see is gone"""
    items = [i for s in sections for i in s["items"]]
    if films := _videos(db, profile, items):
        for section in sections:
            section["items"] = [_a_video(i, films[(i["kind"], i["id"])]) if (i["kind"], i.get("id")) in films else i
                                for i in section["items"]]
    # what isn't known of these is a title this person doesn't see
    for section in sections:
        section["items"] = [i for i in section["items"]
                            if i["kind"] not in ("movie", "show", "episode") or (i["kind"], i["id"]) in films]
    return _settle_music(db, profile, sections)


def _settle_music(db: Any, profile: int, sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    from core.library_scope import library_scope_for_profile, reset_library_scope, set_library_scope
    from core.permission_store import music_rights
    from core.player.playlists import _facts, playable_ids
    from core.profile_visibility import rules_for, visible_ids
    from core.subsonic.library import Library
    items = [i for s in sections for one in s["items"] for i in (one["songs"] if one["kind"] == "set" else [one])]
    if not any(i["kind"] in ("song", "album", "artist", "playlist") for i in items):
        return [s for s in sections if _says_something(s)]
    scope = library_scope_for_profile(profile)
    clean = bool(music_rights(db, db.get_profile(profile)).get("hide_explicit"))
    token = set_library_scope(scope)
    try:
        with db._get_connection() as conn:
            named = [i for i in items if i["kind"] == "song" and i["id"] is None]
            library = Library(conn, db_key="plugins", scope=scope, hide_explicit=clean)
            for item, found in zip(named, library.find_tracks(
                    [(i["song"]["title"], i["song"]["artist"], i["song"]["album"]) for i in named]), strict=True):
                item["id"] = found
            songs = {i["id"] for i in items if i["kind"] == "song" and i["id"]}
            may = playable_ids(conn, songs, scope=scope, hide_explicit=clean)
            facts = _facts(conn, may)
            rules = rules_for(hide_explicit=clean, music_scope=scope)
            seen = {kind: visible_ids(kind, {i["id"] for i in items if i["kind"] == kind}, rules=rules, music_conn=conn,
                                      require_owned=True) for kind in ("album", "artist")}
            about = {kind: _names(conn, kind, seen[kind]) for kind in seen}
    finally:
        reset_library_scope(token)
    playlists = {}
    if any(i["kind"] == "playlist" for i in items):
        from core.playlists.user_playlists import list_playlists
        playlists = {p["id"]: p for p in list_playlists(db, profile)}

    def settled(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        kind, ident = item["kind"], item.get("id")
        if kind == "set":
            songs = [i for i in (settled(one) for one in item["songs"]) if i]
            return {**item, "songs": songs} if songs else None
        if kind == "song":
            f = facts.get(ident) if ident is not None else None
            if f is None:
                # an explicit one somebody may not hear isn't offered as missing either
                return {**item, "id": None} if item.get("song") and ident is None else None
            return {**item, "song": {"title": f["title"], "artist": f["artist"], "album": f["album"] or "",
                                     "duration_ms": f["duration_ms"]},
                    "album_id": f["album_id"], "artist_id": f["artist_id"]}
        if kind in ("album", "artist"):
            if ident not in seen[kind]:
                return None
            title, subtitle = about[kind].get(ident, ("", ""))
            return {**item, "title": item["title"] or title, "subtitle": item["subtitle"] or subtitle}
        if kind == "playlist":
            mine = playlists.get(ident)
            return mine and {**item, "title": item["title"] or mine["name"]}
        return item

    out = []
    for section in sections:
        section["items"] = [i for i in (settled(one) for one in section["items"]) if i]
        if _says_something(section):
            out.append(section)
    return out


def _names(conn: Any, kind: str, ids: Iterable[int]) -> Dict[int, Tuple[str, str]]:
    marks = json.dumps(sorted(ids))
    if kind == "artist":
        return {int(r[0]): (r[1], "") for r in conn.execute(
            "SELECT id, name FROM lib2_artists WHERE id IN (SELECT value FROM json_each(?))", (marks,))}
    return {int(r[0]): (r[1], r[2] or "") for r in conn.execute(
        "SELECT al.id, al.title, ar.name FROM lib2_albums al LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
        "WHERE al.id IN (SELECT value FROM json_each(?))", (marks,))}


def _signed(plugin: Mapping[str, Any], more: Mapping[str, Any]) -> Dict[str, Any]:
    """whose it is comes last: nothing a plugin answered can say it"""
    return {**more, "plugin": plugin["id"], "plugin_name": plugin["manifest"]["name"]}


# ── what there is ────────────────────────────────────────────────────────

def _hears(plugin: Mapping[str, Any]) -> List[str]:
    """what it's told of this person: their downloads and playlists, what they play"""
    from core.plugins import background
    if "can:events" not in plugin["allowed"]:
        return []
    about_playing = {e in M.PLAYBACK for e in background.hears(plugin)}
    return [*(["events"] if False in about_playing else []), *(["playing"] if True in about_playing else [])]


def spots_of(plugin: Mapping[str, Any]) -> List[str]:
    """where it can turn up for a person, and what it hears of them. each can be
    switched off on its own"""
    m, yes = plugin["manifest"], set(plugin["allowed"])
    return [*(m.get("places", []) if "can:sections" in yes else []), *(["search"] if "can:search" in yes else []),
            *(["actions"] if "can:actions" in yes and any(a.get("on") for a in m.get("actions", [])) else []),
            *(["radio"] if "can:radio" in yes else []), *(["groups"] if "can:groups" in yes else []), *_hears(plugin)]


def mine(db: Any, profile: int) -> List[Dict[str, Any]]:
    """the plugins this profile has something of. the player asks this once, and
    nothing else as long as it's empty"""
    if host.safe_mode() or not allowed(db, profile):
        return []
    out, off, less = [], store.off_for(db, profile), store.less(db, profile)
    for p in store.every(db):
        if not p["is_on"]:
            continue
        m, yes = p["manifest"], set(p["allowed"])
        if p["id"] in off:
            # only named, to switch it on again
            out.append({"id": p["id"], "name": m["name"], "description": m["description"], "off": True, "places": [],
                        "page": False, "search": False, "links": [], "actions": [], "settings": False, "hears": [],
                        "radio": False, "groups": False, "spots": {}})
            continue
        spots = {s: (p["id"], s) not in less for s in spots_of(p)}
        out.append({"id": p["id"], "name": m["name"], "description": m["description"],
                    "places": [s for s in m.get("places", []) if spots.get(s)],
                    "page": "can:page" in yes, "search": spots.get("search", False),
                    "links": m.get("links", []) if "can:playlists" in yes else [],
                    "actions": m.get("actions", []) if spots.get("actions") else [],
                    "settings": bool(m["personal_settings"]), "off": False,
                    "hears": [s for s in ("events", "playing") if spots.get(s)], "radio": spots.get("radio", False),
                    "groups": spots.get("groups", False), "spots": spots})
    return [p for p in out if any(v for k, v in p.items() if k not in ("id", "name", "description"))]


# ── rows on a page ───────────────────────────────────────────────────────

_CACHE: "OrderedDict[Tuple[Any, ...], Tuple[float, List[Dict[str, Any]]]]" = OrderedDict()
_BUSY: Dict[Tuple[Any, ...], threading.Event] = {}
_LOCK = threading.Lock()


def _asked(db: Any, plugin: Mapping[str, Any], profile: int, do: str, args: List[Any], keep: bool,
           ) -> Tuple[Tuple[Any, ...], Optional[List[Dict[str, Any]]], Optional[threading.Event]]:
    """(key, what is known, None or the event that says it's done)"""
    key = (plugin["id"], plugin["changed_at"], profile, do, json.dumps(args, sort_keys=True, default=str))
    with _LOCK:
        got = _CACHE.get(key)
        if got and got[0] > time.monotonic():
            _CACHE.move_to_end(key)
            return key, got[1], None
        if key in _BUSY:
            return key, None, _BUSY[key]
        done = _BUSY[key] = threading.Event()

    def work() -> None:
        keep_s, found = 30.0, []
        try:
            def check(raw: Any) -> Tuple[float, List[Dict[str, Any]]]:
                s = raw.get("keep_s") if isinstance(raw, Mapping) else None
                kept = s if isinstance(s, (int, float)) and not isinstance(s, bool) else KEEP_S
                many = raw["sections"] if isinstance(raw, Mapping) and isinstance(raw.get("sections"), list) else raw
                return max(5.0, min(86400.0, float(kept))), _sections(many, plugin)
            keep_s, found = host.call(db, plugin, do, args, profile=profile, seconds=SECONDS[do], check=check)
            found = _settle(db, profile, found)
        except (host.Stopped, host.Broken) as exc:
            logger.debug("plugin %s has no %s: %s", plugin["id"], do, exc)
        except Exception:  # noqa: BLE001 - its rows are missing, the page isn't
            logger.exception("plugin %s: %s", plugin["id"], do)
        finally:
            with _LOCK:
                _CACHE[key] = (time.monotonic() + (keep_s if keep else 30.0), found)
                while len(_CACHE) > 300:
                    _CACHE.popitem(last=False)
                _BUSY.pop(key, None)
            done.set()
    threading.Thread(target=work, daemon=True, name=f"plugin-{do}").start()
    return key, None, done


def _together(db: Any, plugins: List[Dict[str, Any]], profile: int, do: str, args: List[Any], *, keep: bool = True,
              ) -> Dict[str, Any]:
    """all of them at once, and no longer than WAIT_S. one that needs more goes
    on, and is there when the page asks again (``later``)"""
    asked = [(p, *_asked(db, p, profile, do, args, keep)) for p in plugins]
    until = time.monotonic() + WAIT_S
    sections, later = [], []
    for plugin, key, known, done in asked:
        if done is not None:
            done.wait(max(0.0, until - time.monotonic()))
            with _LOCK:
                known = _CACHE[key][1] if key in _CACHE and key not in _BUSY else None
        if known is None:
            later.append(plugin["id"])
        else:
            sections += [_signed(plugin, s) for s in known]
    return {"sections": sections, "later": later}


def forget(ident: str, profile: Optional[int] = None) -> None:
    with _LOCK:
        for key in [k for k in _CACHE if k[0] == ident and profile in (None, k[2])]:
            _CACHE.pop(key)


def _those(db: Any, profile: int, what: str, spot: str = "") -> List[Dict[str, Any]]:
    """``spot``: left out where this person doesn't want it there"""
    if host.safe_mode() or not allowed(db, profile):
        return []
    off, less = store.off_for(db, profile), store.less(db, profile) if spot else set()
    return [p for p in store.that_can(db, what) if p["id"] not in off and (p["id"], spot) not in less]


@contextmanager
def _eyes(db: Any, profile: int) -> Iterator[Any]:
    """asks about the library as this person sees it"""
    from core.library_scope import library_scope_for_profile, reset_library_scope, set_library_scope
    from core.plugins import asks
    token = set_library_scope(library_scope_for_profile(profile))
    try:
        yield asks._who(db, profile)
    finally:
        reset_library_scope(token)


def about(db: Any, kind: str, ident: Any, profile: int) -> Optional[Dict[str, Any]]:
    """what a page or a menu is about, for the plugin: names and our id. None
    when this profile doesn't see that. ``ident`` of songs is a list"""
    from core.plugins import asks
    if kind in ("home", "explore", "movies", "shows"):
        return {}
    if kind in ("movie", "show", "episode"):
        return _about_video(db, kind, ident, profile)
    try:
        with _eyes(db, profile) as who:
            if kind in ("song", "songs"):
                ids = list(dict.fromkeys(int(i) for i in (ident if kind == "songs" else [ident])))[:asks.SONGS]
                with db._get_connection() as conn:
                    songs = [asks._song(r) for r in asks._library(who, conn).song_rows(ids)]
                return (songs[0] if kind == "song" else {"songs": songs}) if songs else None
            if kind == "album":
                return {k: v for k, v in asks._one_album(who, {"id": ident}).items() if k != "tracks"}
            if kind == "artist":
                out = asks._artist(who, {"id": ident})
                return {"id": out["id"], "name": out["name"]}
            p = asks._mine(who, ident)
            return {"id": p["id"], "name": p.get("custom_name") or p.get("name") or ""}
    except (asks.No, TypeError, ValueError):
        return None


def _about_video(db: Any, kind: str, ident: Any, profile: int) -> Optional[Dict[str, Any]]:
    from core.plugins import videos
    try:
        eyes, ident = videos.eyes(db, profile), int(ident)
    except (videos.Nothing, TypeError, ValueError):
        return None
    found = videos.episodes(eyes, [ident]) if kind == "episode" else videos.titles(eyes, kind, [ident])
    # the text of a whole page is more than an entry in a menu needs
    return {k: v for k, v in found[ident].items() if k not in ("kind", "overview")} if ident in found else None


def rows(db: Any, profile: int, place: str, ident: Any = None) -> Dict[str, Any]:
    them = [p for p in _those(db, profile, "sections", place) if place in p["manifest"].get("places", [])]
    what = about(db, place, ident, profile) if them else None
    return _together(db, them, profile, "section", [place, what]) if what is not None else {"sections": [], "later": []}


def search(db: Any, profile: int, words: str) -> Dict[str, Any]:
    words = " ".join(str(words or "").split())[:200]
    return _together(db, _those(db, profile, "search", "search"), profile, "search", [words], keep=False) if words else {
        "sections": [], "later": []}


# ── its own page, and pressing something ─────────────────────────────────

def _one(db: Any, profile: int, ident: str, what: str) -> Dict[str, Any]:
    found = next((p for p in _those(db, profile, what) if p["id"] == ident), None)
    if found is None:
        raise host.Off("That plugin isn't here, or it's switched off")
    return found


def page(db: Any, profile: int, ident: str, path: str) -> Dict[str, Any]:
    plugin = _one(db, profile, ident, "page")

    def check(raw: Any) -> Dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise host.Broken("a page has to be an object")
        many = raw.get("sections")
        head = {"title": _text(raw.get("title"), 80), "subtitle": _text(raw.get("subtitle"), 200),
                "image": _web(raw.get("image")), "play": raw.get("play") is True}
        if not isinstance(many, list):
            return {**head, "facts": [], "buttons": [], "sections": _sections([raw], plugin)}
        return {**head, "facts": _facts(raw.get("facts")), "buttons": _buttons(raw.get("buttons"), plugin),
                "sections": _sections(many, plugin)}
    out = host.call(db, plugin, "page", [_page(path)], profile=profile, seconds=SECONDS["page"], check=check)
    out["sections"] = [_signed(plugin, s) for s in _settle(db, profile, out["sections"])]
    return _signed(plugin, {**out, "title": out["title"] or plugin["manifest"]["name"]})


def act(db: Any, profile: int, ident: str, name: str, on: Mapping[str, Any], form: Mapping[str, Any]) -> Dict[str, Any]:
    """``on``: {"kind", "id"} of a song, album, artist, playlist, movie, show or
    episode, or {"about"}, what the entry on the plugin's own page or row gave"""
    plugin = _one(db, profile, ident, "actions")
    action = next((a for a in plugin["manifest"].get("actions", []) if a["name"] == name), None)
    if action is None:
        raise host.Stopped("The plugin doesn't have that any more")
    kind = on.get("kind")
    if kind:
        if kind not in action["on"]:
            raise host.Stopped("The plugin doesn't do that here")
        what = about(db, kind, on.get("ids") if kind == "songs" else on.get("id"), profile)
        if what is None:
            raise host.Stopped("That isn't in your library")
        what = {"kind": kind, **what}
    else:
        what = _small(on.get("about"))
    given = {f["key"]: M.clean_value(f, form.get(f["key"])) for f in action["form"]}
    if missing := next((f["label"] for f in action["form"] if f.get("required") and given[f["key"]] in ("", None, [])),
                       None):
        raise host.Stopped(f"{missing} is missing")

    def check(raw: Any) -> Dict[str, Any]:
        said = raw if isinstance(raw, Mapping) else {"message": raw}
        return {"message": _text(said.get("message"), 300), "page": _page(said.get("page")), "url": _web(said.get("url")),
                "playlist": _ident(said.get("playlist")), "refresh": said.get("refresh") is True,
                "play": said.get("play") if isinstance(said.get("play"), Mapping) else None}
    out = host.call(db, plugin, "action", [name, what, given], profile=profile, seconds=SECONDS["action"], check=check)
    if out["refresh"]:
        forget(ident, profile)
    if out["playlist"] and about(db, "playlist", out["playlist"], profile) is None:
        out["playlist"] = None
    out["play"] = _to_play(db, profile, out["play"]) if out["play"] else None
    return _signed(plugin, out)


def _to_play(db: Any, profile: int, raw: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """{"items": [{"song": 12}, {"movie": 3}], "how": "now", "next" or "last"}, for
    the player it was pressed in"""
    from core.plugins import asks, players
    how = raw.get("how") if raw.get("how") in players.HOW else players.HOW[0]
    try:
        return {"how": how, "items": asks.put_on(asks._who(db, profile), raw.get("items"))}
    except asks.No as exc:
        raise host.Stopped(str(exc)) from None


def suggest(db: Any, profile: int, ident: str, action: str, field: str, words: str) -> List[str]:
    """what a field of a form may mean while somebody types in it"""
    plugin = _one(db, profile, ident, "actions")
    form = next((a["form"] for a in plugin["manifest"].get("actions", []) if a["name"] == action), [])
    words = " ".join(str(words or "").split())[:100]
    if not words or not any(f["key"] == field and f.get("suggest") for f in form):
        return []

    def check(raw: Any) -> List[str]:
        if raw is not None and not isinstance(raw, list):
            raise host.Broken("suggestions have to be a list of texts")
        return list(dict.fromkeys(t for t in (_text(one, 100) for one in (raw or [])[:10]) if t))
    return host.call(db, plugin, "suggest", [action, field, words], profile=profile, seconds=SECONDS["suggest"], check=check)


# ── headings in an album ─────────────────────────────────────────────────

def groups(db: Any, profile: int, album: Any) -> List[Dict[str, Any]]:
    """the songs of an album under headings, like the works on a classical one. the
    first plugin that has any"""
    them = _those(db, profile, "groups", "groups")
    if not them or (what := _album_with_songs(db, profile, album)) is None:
        return []
    here = {t["id"] for t in what["tracks"]}
    for plugin in them:
        try:
            if found := host.call(db, plugin, "groups", [what], profile=profile, seconds=SECONDS["groups"],
                                  check=partial(_headings, plugin, here)):
                return [_signed(plugin, g) for g in found]
        except (host.Stopped, host.Broken) as exc:
            logger.debug("plugin %s has no headings: %s", plugin["id"], exc)
    return []


def _headings(plugin: Mapping[str, Any], here: Set[int], raw: Any) -> List[Dict[str, Any]]:
    """``here``: the songs of the album. one stands under a single heading"""
    if raw is not None and not isinstance(raw, list):
        raise host.Broken("headings have to be a list")
    out, left = [], set(here)
    for one in (raw or [])[:60]:
        if not isinstance(one, Mapping) or not isinstance(one.get("songs"), list) or not _text(one.get("title")):
            continue
        songs = [i for i in dict.fromkeys(x for x in one["songs"] if _ident(x)) if i in left]
        left.difference_update(songs)
        if songs:
            out.append({"title": _text(one.get("title")), "subtitle": _text(one.get("subtitle")),
                        "page": _page(one.get("page")) if "can:page" in plugin["allowed"] else "", "songs": songs})
    return out


def _album_with_songs(db: Any, profile: int, ident: Any) -> Optional[Dict[str, Any]]:
    from core.plugins import asks
    try:
        with _eyes(db, profile) as who:
            return asks._one_album(who, {"id": int(ident)})
    except (asks.No, TypeError, ValueError):
        return None


# ── links and radio ──────────────────────────────────────────────────────

def for_link(db: Any, profile: int, url: Any) -> Optional[Dict[str, Any]]:
    """the plugin that takes this link"""
    link = _web(url)
    if not link:
        return None
    return next((p for p in _those(db, profile, "playlists") if _reads(p, link)), None)


def songs_of_link(db: Any, profile: int, plugin: Mapping[str, Any], url: str) -> Dict[str, Any]:
    from core.playlists.user_playlists import clean_track

    def check(raw: Any) -> Dict[str, Any]:
        if not isinstance(raw, Mapping) or not isinstance(raw.get("songs"), list):
            raise host.Broken("a playlist has to be {name, songs}")
        songs = [clean_track({k: one.get(k) for k in ("title", "artist", "album", "duration_ms", "artists")})
                 for one in raw["songs"][:SONGS] if isinstance(one, Mapping)]
        return {"name": _text(raw.get("name"), 120) or plugin["manifest"]["name"],
                "about": _text(raw.get("about"), 300), "songs": [s for s in songs if s]}
    return host.call(db, plugin, "playlist", [url], profile=profile, seconds=SECONDS["playlist"], check=check,
                     lane=host.ASIDE)


def radio(db: Any, profile: int, songs: List[Dict[str, Any]], find: Callable[[List[Tuple[str, str, str]]], List[Any]],
          ) -> List[int]:
    """library songs plugins would play after these, best first, one of each in turn"""
    them = _those(db, profile, "radio", "radio")
    if not them or not songs:
        return []
    found: Dict[str, List[Tuple[str, str, str]]] = {}

    def ask(plugin: Dict[str, Any]) -> None:
        def check(raw: Any) -> List[Tuple[str, str, str]]:
            if raw is not None and not isinstance(raw, list):
                raise host.Broken("a radio has to be a list of songs")
            return [(_text(o.get("title")), _text(o.get("artist")), _text(o.get("album")))
                    for o in (raw or [])[:100] if isinstance(o, Mapping) and o.get("title") and o.get("artist")]
        try:
            found[plugin["id"]] = host.call(db, plugin, "radio", [songs], profile=profile, seconds=SECONDS["radio"],
                                            check=check)
        except (host.Stopped, host.Broken) as exc:
            logger.debug("plugin %s has no radio: %s", plugin["id"], exc)
    threads = [threading.Thread(target=ask, args=(p,), daemon=True, name="plugin-radio") for p in them]
    for t in threads:
        t.start()
    until = time.monotonic() + WAIT_S
    for t in threads:
        t.join(max(0.0, until - time.monotonic()))
    lists = [list(found[p["id"]]) for p in them if found.get(p["id"])]
    turn = [one[n] for n in range(max((len(x) for x in lists), default=0)) for one in lists if n < len(one)]
    return list(dict.fromkeys(i for i in find(turn) if i is not None)) if turn else []


def _reset_for_tests() -> None:
    with _LOCK:
        _CACHE.clear()
        _BUSY.clear()
