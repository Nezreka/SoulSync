"""what each profile chose to see (#1909).

soulsync does a lot. most people use a slice of it, and the rest is noise in
the sidebar, the dashboard and the tabs. this is the one list of the parts a
profile can switch off, and the two presets. it's a preference, not access:
a hidden page still opens from a link, and what a profile may open is still
allowed_pages (core.permissions). this layer never grants anything.

an admin can set it for someone else and lock it (#2157), and set what a new
profile starts with. a profile that never chose follows that default, so
changing it reaches everyone who didn't pick their own. admins themselves are
never locked and never follow the default.

two layers per profile (#2164): what the admin set for it, and the member's
own pick. unlocked, the member's pick wins (it's their sidebar). locked, only
the admin's set counts (or the default when the admin never set this
profile), the member's pick never does. an admin saving this profile's set
or lock drops the member's old pick, so unlocking later keeps what the admin
set instead of bringing back something hidden from before.

the core never hides: dashboard, search, library, watchlist, wishlist,
downloads, settings, help, on both sides. without those soulsync isn't
soulsync.

stored per profile in the metadata table as a json list of the features that
are OFF, so a feature added later shows up for everyone by default.
ui_features_off:<id> is the member's own pick, ui_features_admin:<id> what an
admin set for them.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Iterable, List, Optional

from core import music_side
from core.sides import music_only_env

logger = logging.getLogger(__name__)

# id, label, one line, which side it's on, the pages it owns.
# pages are shell page ids (route-manifest.ts / data-page / data-video-page).
FEATURES: List[Dict[str, Any]] = [
    {"id": "discover", "label": "Discover",
     "desc": "Picks, mixes and new music made from what you play.",
     "group": "music", "pages": ["discover"]},
    # the pages up top of discover, one switch each. they live under discover
    # (its switcher, its permission), so with discover off they go too
    {"id": "charts", "label": "Charts",
     "desc": "The most played songs and albums in your country.",
     "group": "music", "pages": ["charts"], "parent": "discover"},
    {"id": "news", "label": "News",
     "desc": "Music news and the stories about your artists.",
     "group": "music", "pages": ["news"], "parent": "discover"},
    {"id": "playlists", "label": "Playlist sync",
     "desc": "Mirror playlists from Spotify, Tidal, YouTube and more onto your server.",
     "group": "music", "pages": ["sync"]},
    {"id": "explorer", "label": "Playlist Explorer",
     "desc": "Every playlist from every source in one visual tree.",
     "group": "music", "pages": ["playlist-explorer"]},
    {"id": "import", "label": "Import",
     "desc": "Bring in music you already have on disk.",
     "group": "music", "pages": ["import"]},
    {"id": "stats", "label": "Listening stats",
     "desc": "Charts of what you play, plus the weekly card on the dashboard.",
     "group": "music", "pages": ["stats"]},
    {"id": "music_videos", "label": "Music videos",
     "desc": "The Videos tab in search and music videos on artist pages.",
     "group": "music", "pages": []},
    {"id": "sample_studio", "label": "Sample Studio",
     "desc": "Split songs into stems and chop samples.",
     "group": "music", "pages": ["sample-studio"]},
    {"id": "podcasts", "label": "Podcasts",
     "desc": "Subscribe to shows and get new episodes on their own.",
     "group": "more", "pages": ["podcasts"]},
    {"id": "audiobooks", "label": "Audiobooks",
     "desc": "Browse Audible, follow authors and fetch new books.",
     "group": "more", "pages": ["audiobooks"]},
    {"id": "video", "label": "Movies & TV",
     "desc": "The whole video side: shows, films and YouTube channels.",
     "group": "more", "pages": [
         "video-dashboard", "video-search", "video-discover", "video-calendar",
         "video-library", "video-watchlist", "video-wishlist", "video-requests",
         "video-downloads", "video-automations", "video-chat", "video-tools",
         "video-settings", "video-issues", "video-help"]},
    # inside the video side. only offered while the video side is on; the
    # video dashboard keeps its "what's airing next" either way, that's its job
    {"id": "video_discover", "label": "Video Discover",
     "desc": "Trending, upcoming and recommended movies and shows.",
     "group": "video", "pages": ["video-discover"]},
    {"id": "video_calendar", "label": "Calendar",
     "desc": "Episode air dates and movie releases, plus the iCal feed.",
     "group": "video", "pages": ["video-calendar"]},
    {"id": "chat", "label": "Chat & Arcade",
     "desc": "Talk with other SoulSync users and play games.",
     "group": "more", "pages": ["chat", "video-chat"]},
    {"id": "social", "label": "Social",
     "desc": "Friends on other servers, the public playlist catalog and your shared links.",
     "group": "more", "pages": ["social", "video-social", "games-social"]},
    {"id": "games", "label": "Games",
     "desc": "The whole games side: retro library, wishlist, downloads and server-hosted play.",
     "group": "more", "pages": [
         "games-dashboard", "games-search", "games-library", "games-wishlist",
         "games-watchlist", "games-downloads", "games-import", "games-automations",
         "games-tools", "games-settings"]},
    {"id": "automations", "label": "Automations",
     "desc": "Build your own schedules and triggers. The built-in jobs keep running either way.",
     "group": "advanced", "pages": ["automations", "video-automations", "games-automations"]},
    {"id": "tools", "label": "Tools",
     "desc": "Library maintenance, repair jobs, backups and database tools.",
     "group": "advanced", "pages": ["tools", "video-tools", "games-tools"]},
]

FEATURE_IDS = tuple(f["id"] for f in FEATURES)
_PARENT = {f["id"]: f["parent"] for f in FEATURES if f.get("parent")}

GROUPS = [
    {"id": "music", "label": "Music"},
    {"id": "more", "label": "More than music"},
    {"id": "video", "label": "Movies & TV"},
    {"id": "advanced", "label": "For tinkerers"},
]

# simple = the music core plus discover, playlist sync and import. that's the
# list people asked for in #1909 (download, library, follow artists,
# discover, playlists for plexamp). import stays because it's the inbox:
# downloads the auto-import can't identify wait there, hiding it strands them.
SIMPLE_KEEPS = ("discover", "charts", "news", "playlists", "import")
PRESETS: Dict[str, List[str]] = {
    "full": [],
    "simple": [fid for fid in FEATURE_IDS if fid not in SIMPLE_KEEPS],
}

PRESET_LABELS = {
    "simple": {"label": "Simple", "desc": "Music, Discover, playlists and import. Everything else tucked away."},
    "full": {"label": "Everything", "desc": "Every part of SoulSync, the way it ships."},
}


def normalize_off(value: Any) -> List[str]:
    """a clean off list: known ids only, no dupes, catalog order. anything
    unreadable is 'nothing off', the way soulsync ships."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    if not isinstance(value, (list, tuple, set)):
        return []
    wanted = {str(v) for v in value}
    return [fid for fid in FEATURE_IDS if fid in wanted]


def preset_for(off: Iterable[str]) -> str:
    """which preset this off list is, or 'custom'."""
    off_set = set(normalize_off(list(off)))
    for name, preset_off in PRESETS.items():
        if off_set == set(preset_off):
            return name
    return "custom"


def hidden_pages(off: Iterable[str]) -> List[str]:
    """every page id the off features own. a page under a parent goes with it."""
    off_set = set(normalize_off(list(off)))
    pages: List[str] = []
    for f in FEATURES:
        if f["id"] in off_set or f.get("parent") in off_set:
            pages.extend(p for p in f["pages"] if p not in pages)
    return pages


def off_from_purposes(purposes: Iterable[str]) -> List[str]:
    """setup asks what soulsync is for. turn the answer into what's off, so a
    music-only install doesn't open on podcasts, audiobooks and a video side.
    only the 'more than music' parts follow the answer; the music extras stay
    as they ship and the profile can trim them later."""
    picked = {str(p) for p in purposes or []}
    off = []
    if "podcasts" not in picked:
        off.append("podcasts")
    if "audiobooks" not in picked:
        off.append("audiobooks")
    if "video" not in picked and "youtube" not in picked:
        off.append("video")
    if "games" not in picked:
        off.append("games")
    if "music" not in picked:
        off.extend(["discover", "charts", "news", "playlists", "explorer",
                    "import", "stats", "music_videos", "sample_studio"])
    return normalize_off(off)


def _key(profile_id: int) -> str:
    return f"ui_features_off:{int(profile_id)}"


def _lock_key(profile_id: int) -> str:
    return f"ui_features_locked:{int(profile_id)}"


def _admin_key(profile_id: int) -> str:
    return f"ui_features_admin:{int(profile_id)}"


_DEFAULT_KEY = "ui_features_default"
_CARRIED_KEY = "ui_features_admin_carried_2164"


def carry_over_2157(db) -> bool:
    """once: #2157 kept the admin's set in the member key. a profile locked by
    hand couldn't write that key itself, so for one with lock "1", a stored
    member key and no admin key yet, that list is what the admin last saved
    and what they see today. move it to the admin key so nothing changes for
    them and the editor shows it as the admin's. unlocked profiles keep theirs.
    a failure logs and tries again on the next read. True once it has run."""
    try:
        if db.get_metadata(_CARRIED_KEY) == "1":
            return True
        getter = getattr(db, "get_all_profiles", None)
        if getter is None:
            return False
        for profile in getter() or []:
            if not admin_sets(profile):
                continue
            pid = int(profile["id"])
            if db.get_metadata(_lock_key(pid)) != "1" or db.get_metadata(_admin_key(pid)) is not None:
                continue
            raw = db.get_metadata(_key(pid))
            if raw is None:
                continue
            clean = json.dumps(normalize_off(raw))
            db.set_metadata(_admin_key(pid), clean)
            if db.get_metadata(_admin_key(pid)) != clean:
                raise RuntimeError(f"couldn't carry over profile {pid}")
            db.delete_metadata(_key(pid))
            logger.info("features: carried profile %s's locked set over to the admin layer (#2164)", pid)
        db.set_metadata(_CARRIED_KEY, "1")
        return True
    except Exception as e:  # noqa: BLE001 - nothing lost, try again next read
        logger.warning("features: carrying #2157 locked sets over failed, will retry: %s", e)
        return False


def _profile(db, profile_id: Optional[int]) -> Optional[Dict[str, Any]]:
    if profile_id is None:
        return None
    getter = getattr(db, "get_profile", None)
    if getter is None:
        return None
    try:
        return getter(int(profile_id))
    except Exception as e:  # noqa: BLE001 - no profile means no admin rules
        logger.debug("features: profile %s unreadable: %s", profile_id, e)
        return None


def admin_sets(profile: Optional[Dict[str, Any]]) -> bool:
    """does the admin's default and lock reach this profile? everyone but
    admins (and the owner)."""
    if not profile or profile.get("is_admin"):
        return False
    try:
        return int(profile.get("id") or 0) != 1
    except (TypeError, ValueError):
        return False


def _sides(profile: Optional[Dict[str, Any]]) -> str:
    if not admin_sets(profile):
        return "both"
    s = profile.get("allowed_sides")
    return s if s in ("music", "video", "both") else "music"


def fixed_on(profile: Optional[Dict[str, Any]]) -> List[str]:
    """parts this profile can't hide. a video-only profile hiding the video
    side was left on a music side it can't open, with no way back (#2157)."""
    return ["video"] if _sides(profile) == "video" else []


def offered(profile: Optional[Dict[str, Any]]) -> List[str]:
    """the switches worth showing this profile: parts it can open, minus the
    ones it can't hide. no profile (the new-profile default) gets them all."""
    if profile is None:
        return list(FEATURE_IDS)
    sides = _sides(profile)
    allowed = profile.get("allowed_pages") if admin_sets(profile) else None
    fixed = set(fixed_on(profile))
    out = []
    for f in FEATURES:
        if f["id"] in fixed:
            continue
        # charts and news ride on discover's permission, not their own
        # page, so they're offered when discover is (checked below)
        if f.get("parent"):
            out.append(f["id"])
            continue
        # only the pages on a side this profile has
        pages = [p for p in f["pages"]
                 if p.startswith("games-") or sides == "both"
                 or ("video" if p.startswith("video-") else "music") == sides]
        if f["pages"] and not pages:
            continue
        # no pages = lives inside music pages (music videos)
        if not f["pages"] and sides == "video":
            continue
        if isinstance(allowed, list) and pages and not any(p in allowed for p in pages):
            continue
        out.append(f["id"])
    return [fid for fid in out
            if not _PARENT.get(fid) or _PARENT[fid] in out]


def load_default(db) -> Dict[str, Any]:
    """what a new profile starts with: {off, locked, set}. nothing saved is
    everything on and unlocked, the way soulsync ships."""
    try:
        raw = db.get_metadata(_DEFAULT_KEY)
        data = json.loads(raw) if raw else None
    except Exception as e:  # noqa: BLE001 - unreadable default is the shipped app
        logger.debug("features: default unreadable: %s", e)
        data = None
    if not isinstance(data, dict):
        return {"off": [], "locked": False, "set": False}
    return {"off": normalize_off(data.get("off")), "locked": bool(data.get("locked")), "set": True}


def template_default(db, profile: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """the Sidebar & look of the template this member follows (#2166):
    {off, locked, set, template_id, template}, or None when it follows none
    (an admin, a member on its own old settings) or the template has no
    sidebar saved. a database without templates (old test doubles) has none."""
    if not admin_sets(profile):
        return None
    inputs = getattr(db, "get_permission_inputs", None)
    getter = getattr(db, "get_permission_template", None)
    if inputs is None or getter is None:
        return None
    try:
        tid = inputs(int(profile["id"])).get("template_id")
        if tid is None:
            return None
        row = getter(int(tid))
        raw = row.get("sidebar") if row else None
        data = json.loads(raw) if raw else None
    except Exception as e:  # noqa: BLE001 - unreadable: the install's default stands
        logger.debug("features: template sidebar for %s unreadable: %s", profile.get("id"), e)
        return None
    if not isinstance(data, dict):
        return None
    return {"off": normalize_off(data.get("off")), "locked": bool(data.get("locked")), "set": True,
            "template_id": int(tid), "template": row.get("name") or ""}


def default_for(db, profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """what this profile shows when nobody set its own: its template's
    Sidebar & look (#2166 follow-ups 2 and 8), else what new profiles see."""
    return template_default(db, profile) or load_default(db)


def save_default(db, off: Iterable[str], locked: bool) -> Dict[str, Any]:
    clean = {"off": normalize_off(list(off)), "locked": bool(locked)}
    db.set_metadata(_DEFAULT_KEY, json.dumps(clean))
    back = load_default(db)
    if not back["set"] or back["off"] != clean["off"] or back["locked"] != clean["locked"]:
        raise RuntimeError("couldn't save what new profiles see")
    return back


def _read_off(db, key: str, profile_id: int) -> Optional[List[str]]:
    try:
        raw = db.get_metadata(key)
    except Exception as e:  # noqa: BLE001 - unreadable pref means show everything
        logger.debug("features: %s for %s unreadable: %s", key, profile_id, e)
        return []
    return None if raw is None else normalize_off(raw)


def _stored_off(db, profile_id: int) -> Optional[List[str]]:
    """the member's own pick, None when they never made one."""
    return _read_off(db, _key(profile_id), profile_id)


def _admin_off(db, profile_id: int) -> Optional[List[str]]:
    """what an admin set for this profile, None when they never did."""
    return _read_off(db, _admin_key(profile_id), profile_id)


def admin_set_off(db, profile_id: Optional[int], profile: Optional[Dict[str, Any]] = None) -> List[str]:
    """what the admin wants this profile to see: the set they saved for it,
    or its template's Sidebar & look (else what new profiles see) when they
    never did. this is what a lock shows."""
    if profile_id is None:
        return []
    profile = profile if profile is not None else _profile(db, profile_id)
    if not admin_sets(profile):
        return []
    mine = _admin_off(db, profile_id)
    return default_for(db, profile)["off"] if mine is None else mine


def load_off(db, profile_id: Optional[int], profile: Optional[Dict[str, Any]] = None) -> List[str]:
    """what's off for this profile. unlocked: its own pick, else what the
    admin set (or the default). locked: only what the admin set, the
    member's own pick never wins (#2164). never a part it can't hide."""
    if profile_id is None:
        return []
    carry_over_2157(db)
    profile = profile if profile is not None else _profile(db, profile_id)
    if not admin_sets(profile):
        stored = _stored_off(db, profile_id) or []
    else:
        own = None if is_locked(db, profile_id, profile) else _stored_off(db, profile_id)
        stored = admin_set_off(db, profile_id, profile) if own is None else own
    fixed = set(fixed_on(profile))
    return [f for f in stored if f not in fixed]


def own_off(db, profile_id: Optional[int], profile: Optional[Dict[str, Any]] = None) -> Optional[List[str]]:
    """the member's own pick, for the admin's editor. None when they never
    made one (or they're an admin, whose pick is just what they see)."""
    if profile_id is None:
        return None
    profile = profile if profile is not None else _profile(db, profile_id)
    return _stored_off(db, profile_id) if admin_sets(profile) else None


def follows_default(db, profile_id: Optional[int], profile: Optional[Dict[str, Any]] = None) -> bool:
    """showing what new profiles see: the admin never set this profile, and
    its own pick doesn't count (it has none, or it's locked)."""
    if profile_id is None:
        return False
    profile = profile if profile is not None else _profile(db, profile_id)
    if not admin_sets(profile) or _admin_off(db, profile_id) is not None:
        return False
    return is_locked(db, profile_id, profile) or _stored_off(db, profile_id) is None


def is_locked(db, profile_id: Optional[int], profile: Optional[Dict[str, Any]] = None) -> bool:
    """can this profile change its own choice? admins always can. a profile
    the admin never locked or unlocked by hand follows the default's lock."""
    if profile_id is None:
        return False
    profile = profile if profile is not None else _profile(db, profile_id)
    if not admin_sets(profile):
        return False
    try:
        raw = db.get_metadata(_lock_key(profile_id))
    except Exception as e:  # noqa: BLE001 - can't tell, keep the admin's word
        logger.debug("features: lock for %s unreadable: %s", profile_id, e)
        raw = None
    if raw is None:
        return default_for(db, profile)["locked"]
    return raw == "1"


def set_locked(db, profile_id: int, locked: bool) -> bool:
    want = "1" if locked else "0"
    db.set_metadata(_lock_key(profile_id), want)
    if db.get_metadata(_lock_key(profile_id)) != want:
        raise RuntimeError("couldn't save the lock")
    return bool(locked)


def _write_off(db, key: str, profile_id: int, off: Iterable[str]) -> List[str]:
    fixed = set(fixed_on(_profile(db, profile_id)))
    clean = [f for f in normalize_off(list(off)) if f not in fixed]
    db.set_metadata(key, json.dumps(clean))
    # set_metadata logs and swallows a failed write. read it back so the
    # page never says saved when it wasn't.
    if normalize_off(db.get_metadata(key)) != clean:
        raise RuntimeError("couldn't save which features are shown")
    return clean


def _drop(db, keys: Iterable[str]) -> None:
    for key in keys:
        db.delete_metadata(key)
        if db.get_metadata(key) is not None:
            raise RuntimeError("couldn't reset what this profile sees")


def save_off(db, profile_id: int, off: Iterable[str]) -> List[str]:
    """the member's own pick."""
    return _write_off(db, _key(profile_id), profile_id, off)


def save_admin_off(db, profile_id: int, off: Iterable[str]) -> List[str]:
    """an admin sets what this profile shows (#2164). the member's old pick
    goes, so what the admin set is what they see now, locked or not. an
    admin target has no admin layer, its pick is just its own."""
    if not admin_sets(_profile(db, profile_id)):
        return save_off(db, profile_id, off)
    clean = _write_off(db, _admin_key(profile_id), profile_id, off)
    _drop(db, [_key(profile_id)])
    return clean


def admin_lock(db, profile_id: int, locked: bool) -> bool:
    """the admin locks or unlocks this profile (#2164). the member's old pick
    goes either way: locked it must never win, and unlocking keeps showing
    what the admin set rather than bringing back what they hid before."""
    set_locked(db, profile_id, locked)
    _drop(db, [_key(profile_id)])
    return bool(locked)


def reset_own(db, profile_id: int) -> None:
    """the member drops their own pick: back to what the admin set for them,
    or the default. the admin's set and lock stay."""
    _drop(db, [_key(profile_id)])


def reset(db, profile_id: int) -> None:
    """back to the default: the profile's own choice, the admin's set and
    the lock all go, so it follows what new profiles get (and any later
    change to that)."""
    _drop(db, [_key(profile_id), _admin_key(profile_id), _lock_key(profile_id)])


def seed_from_purposes(db, profile_id: Optional[int], purposes: Iterable[str]) -> Optional[List[str]]:
    """first-run setup's answer, saved only when this profile never chose.
    running setup again (the dev preview, a reset) must not undo a choice
    someone made by hand afterwards, or one an admin locked."""
    if profile_id is None or db.get_metadata(_key(profile_id)) is not None:
        return None
    if is_locked(db, profile_id) or db.get_metadata(_admin_key(profile_id)) is not None:
        return None
    return save_off(db, profile_id, off_from_purposes(purposes))


def clear(db, profile_id: int) -> None:
    """a deleted profile takes its choice with it, so a new profile that gets
    the same id starts like any new profile."""
    reset(db, profile_id)


def has_chosen(db, profile_id: Optional[int], profile: Optional[Dict[str, Any]] = None) -> bool:
    """did this profile (or an admin, for it) ever choose? the dashboard
    offers the picker once to everyone who hasn't."""
    if profile_id is None:
        return True
    try:
        if db.get_metadata(_key(profile_id)) is not None:
            return True
        profile = profile if profile is not None else _profile(db, profile_id)
        if not admin_sets(profile):
            return False
        if db.get_metadata(_admin_key(profile_id)) is not None:
            return True
        return is_locked(db, profile_id, profile) or default_for(db, profile)["set"]
    except Exception:  # noqa: BLE001 - can't tell, don't nag
        return True


def profile_payload(db, profile_id: Optional[int]) -> Dict[str, Any]:
    """everything the picker needs for one profile."""
    profile = _profile(db, profile_id)
    off = load_off(db, profile_id, profile)
    return payload(
        off,
        has_chosen(db, profile_id, profile),
        locked=is_locked(db, profile_id, profile),
        follows=follows_default(db, profile_id, profile),
        offer=offered(profile) if profile_id is not None else None,
    )


def admin_payload(db, profile_id: int) -> Dict[str, Any]:
    """the profile payload plus what the admin's editor needs (#2164): the
    set the admin controls (what a lock shows) and the member's own pick,
    kept apart so the editor never passes one off as the other."""
    carry_over_2157(db)
    profile = _profile(db, profile_id)
    body = profile_payload(db, profile_id)
    body["set_off"] = admin_set_off(db, profile_id, profile)
    body["admin_set"] = admin_sets(profile) and _admin_off(db, profile_id) is not None
    body["own_off"] = own_off(db, profile_id, profile)
    # locked or unlocked by hand, not just following the default's lock
    try:
        body["lock_set"] = admin_sets(profile) and db.get_metadata(_lock_key(profile_id)) is not None
    except Exception:  # noqa: BLE001 - can't tell, offer the reset
        body["lock_set"] = True
    # what they follow when nobody set theirs: the template's Sidebar & look
    # (default.template names it, "From Teen"), else what new profiles see
    body["default"] = default_for(db, profile)
    return body


def default_payload(db) -> Dict[str, Any]:
    d = load_default(db)
    body = payload(d["off"], True, locked=d["locked"], follows=False, offer=list(FEATURE_IDS))
    body["set"] = d["set"]
    return body


# --- pausing what nobody uses (#1909) ---------------------------------------
#
# hiding is per profile, but background jobs are per install. so a part can
# only stop running once EVERY profile has it hidden, and only when an admin
# says so. the video side already has its own master switch for its jobs
# (and ships paused), so this covers the two spoken-word sides.

# the parts whose install-wide jobs an admin can pause once every profile hid
# them. video too (#2523): a music-only install kept scanning the jellyfin
# video libraries, making preview thumbnails and hunting skip markers because
# the video side inherits the music server's address
# games too (#2783): its download monitor ran on every install
BACKGROUND_FEATURES = ("podcasts", "audiobooks", "video", "games")
_PAUSED_KEY = "ui_features_paused"


def feature_for_automation(auto: Optional[Dict[str, Any]]) -> Optional[str]:
    """the side an automation works for, None for one that looks after the
    whole server (a backup, a script)."""
    auto = auto or {}
    action = str(auto.get("action_type") or "")
    trigger = str(auto.get("trigger_type") or "")
    if action.startswith("audiobook_") or trigger.startswith("audiobook_"):
        return "audiobooks"
    if "podcast" in action or "podcast" in trigger:
        return "podcasts"
    # every video automation (scans, wishlist hunting, rss, collections,
    # overlays, repair) is video_*
    if action.startswith("video_") or trigger.startswith("video_"):
        return "video"
    if action.startswith("games_") or trigger.startswith("games_"):
        return "games"
    if action in music_side.ACTIONS:
        return "music"
    return None


def _profile_hides(db, profile: Dict[str, Any], feature: str) -> bool:
    """this profile doesn't use the feature: hid it, or can't open it."""
    if feature == "music":   # nobody hides it, but some can't open it
        return _sides(profile) == "video"
    pages = next((f["pages"] for f in FEATURES if f["id"] == feature), [])
    allowed = profile.get("allowed_pages")
    if not profile.get("is_admin") and isinstance(allowed, list) and pages:
        if not any(p in allowed for p in pages):
            return True
    return feature in load_off(db, profile.get("id"), profile)


def everyone_hid(db, feature: str) -> bool:
    """True only when every profile has this part hidden (or can't reach it).
    can't read the profiles, or the list came back as the error fallback
    (no allowed_pages key), then it's in use."""
    try:
        profiles = db.get_all_profiles() or []
    except Exception:  # noqa: BLE001 - unknown means someone might use it
        return False
    if not profiles or any("allowed_pages" not in p for p in profiles):
        return False
    # the people who use soulsync. the guest has no choices of its own (made
    # with nothing hidden, it follows what the admins allow), and a disabled
    # profile can't sign in: counting them meant no pause ever took effect on
    # an install that has a guest, podcasts and audiobooks too (#2523)
    people = [p for p in profiles if not p.get("is_guest") and not p.get("disabled")]
    if not people:
        return False
    return all(_profile_hides(db, p, feature) for p in people)


def load_paused(db) -> List[str]:
    try:
        raw = db.get_metadata(_PAUSED_KEY)
        wanted = set(json.loads(raw)) if raw else set()
    except Exception:  # noqa: BLE001 - unreadable means nothing paused
        return []
    return [f for f in BACKGROUND_FEATURES if f in wanted]


def _save_paused(db, features: Iterable[str]) -> List[str]:
    clean = [f for f in BACKGROUND_FEATURES if f in set(features)]
    db.set_metadata(_PAUSED_KEY, json.dumps(clean))
    if load_paused(db) != clean:
        raise RuntimeError("couldn't save the background pause")
    return clean


def _nudge_sides() -> None:
    """the side's workers start or stop now, no restart (#2783)"""
    try:
        from core import sides
        sides.changed()
    except Exception:  # noqa: BLE001 - the reconcile catches it within a minute
        logger.debug("sides not nudged", exc_info=True)


def set_paused(db, feature: str, paused: bool) -> List[str]:
    if feature not in BACKGROUND_FEATURES:
        raise ValueError(f"{feature} can't be paused")
    now = set(load_paused(db))
    if paused:
        now.add(feature)
    else:
        now.discard(feature)
    clean = _save_paused(db, now)
    if not paused:
        # the admin's switch is the one thing that turns a side back on
        _set_latched(db, feature, False)
    _nudge_sides()
    return clean


# music for the whole server (#3051). no profile hides it, so there's nothing
# to latch: it's one switch, an admin's
_MUSIC_OFF_KEY = "music_off_for_server"


def music_off(db) -> bool:
    """an admin turned music off, and something else is on: a server that
    runs nothing at all has no way back in, so then music is on."""
    try:
        if db.get_metadata(_MUSIC_OFF_KEY) != "1":
            return False
    except Exception:  # noqa: BLE001 - can't tell: music runs
        return False
    return not all(background_paused(db, f) for f in BACKGROUND_FEATURES)


def _set_music_off(db, off: bool) -> None:
    want = "1" if off else "0"
    if (db.get_metadata(_MUSIC_OFF_KEY) or "0") == want:
        return
    db.set_metadata(_MUSIC_OFF_KEY, want)
    if db.get_metadata(_MUSIC_OFF_KEY) != want:
        raise RuntimeError("couldn't save which sides are on")


class LastSideError(ValueError):
    """turning this one off would leave a server that runs nothing"""


def _only_one_on(db, side: str) -> bool:
    return all(side_off(db, s) for s in ("music",) + BACKGROUND_FEATURES if s != side)


def set_side(db, side: str, on: bool, asking: Optional[int] = None) -> None:
    """an admin turns one side on or off for the whole server, whoever still
    uses it (#3051). it took hiding it in every profile and then a second
    switch, which nobody found. nothing is deleted and nobody's own choice is
    touched, so on again it's all as it was. ``asking`` is the admin who
    flipped it: on, it shows again for them, or they'd turn it on and not see
    it."""
    if side != "music" and side not in BACKGROUND_FEATURES:
        raise ValueError(f"{side} can't be turned off")
    if not on and _only_one_on(db, side):
        raise LastSideError("One part has to stay on. Turn another one on first.")
    if side == "music":
        _set_music_off(db, not on)
        _nudge_sides()
        return
    now = set(load_paused(db))
    if on:
        now.discard(side)
    else:
        now.add(side)
    _save_paused(db, now)
    _set_latched(db, side, not on)
    if (side in _latched(db)) == on:
        raise RuntimeError("couldn't save which sides are on")
    if on and asking is not None:
        hidden = load_off(db, asking)
        if side in hidden and not is_locked(db, asking):
            save_off(db, asking, [f for f in hidden if f != side])
    _nudge_sides()


def users_of(db, side: str, asking: Optional[int] = None) -> int:
    """how many other people still use this side, for the question before it
    goes. the guest and a disabled profile don't count."""
    try:
        return sum(1 for p in (db.get_all_profiles() or [])
                   if p.get("id") != asking and not p.get("is_guest") and not p.get("disabled")
                   and not _profile_hides(db, p, side))
    except Exception:  # noqa: BLE001 - only what the question says
        logger.debug("who uses %s is unknown", side, exc_info=True)
        return 0


# "Music only" (#2973): one switch for what took hiding four parts in every
# profile and then four more switches. it's the admin's call for the whole
# server, whoever still uses a side. what was off before it is kept, so
# switching it back puts things as they were. one side turned back on by its
# own switch ends it, and the others stay off.
_BEFORE_MUSIC_ONLY_KEY = "ui_features_before_music_only"


def _before_music_only(db) -> Dict[str, List[str]]:
    try:
        raw = db.get_metadata(_BEFORE_MUSIC_ONLY_KEY)
        got = json.loads(raw) if raw else {}
    except Exception:  # noqa: BLE001 - unreadable: everything comes back on
        return {}
    return got if isinstance(got, dict) else {}


def music_only(db) -> bool:
    """does this server run music and nothing else?"""
    return all(side_off(db, side) for side in BACKGROUND_FEATURES)


def set_music_only(db, on: bool) -> None:
    if on == music_only(db):
        return
    if on:
        _set_music_off(db, False)
        before = {"paused": load_paused(db),
                  "off": [f for f in BACKGROUND_FEATURES if background_paused(db, f)]}
        db.set_metadata(_BEFORE_MUSIC_ONLY_KEY, json.dumps(before))
        paused = off = list(BACKGROUND_FEATURES)
    else:
        before = _before_music_only(db)
        paused, off = before.get("paused") or [], before.get("off") or []
    _save_paused(db, paused)
    for feature in BACKGROUND_FEATURES:
        _set_latched(db, feature, feature in off)
    if not on:
        db.set_metadata(_BEFORE_MUSIC_ONLY_KEY, "")
    _nudge_sides()


def music_only_state(db, asking: Optional[int] = None) -> Dict[str, Any]:
    """for the admin's switch: is it on, is it the server's own setting
    (nothing here changes it), and how many other people still use a side
    that would go."""
    others = 0
    running = [f for f in BACKGROUND_FEATURES if not side_off(db, f)]
    try:
        others = sum(
            1 for p in (db.get_all_profiles() or [] if running else [])
            if p.get("id") != asking and not p.get("is_guest") and not p.get("disabled")
            and any(not _profile_hides(db, p, f) for f in running))
    except Exception:  # noqa: BLE001 - only what the question says
        logger.debug("music only: who uses what is unknown", exc_info=True)
    return {"on": not running, "fixed": music_only_env(), "others": others}


# the sides that went off for the server (#2783). a side goes off when an
# admin paused it and every profile hid it; from then on only the admin's
# switch turns it back on. a member showing it again in their own picker
# changes their view, never the server (their links say it's turned off).
_LATCH_KEY = "sides_off_for_server"


def _latched(db) -> List[str]:
    try:
        raw = db.get_metadata(_LATCH_KEY)
        got = set(json.loads(raw)) if raw else set()
    except Exception:  # noqa: BLE001 - unreadable: the pause and the hides decide
        return []
    return [f for f in BACKGROUND_FEATURES if f in got]


def _set_latched(db, feature: str, on: bool) -> None:
    now = set(_latched(db))
    if (feature in now) == on:
        return
    if on:
        now.add(feature)
    else:
        now.discard(feature)
    try:
        db.set_metadata(_LATCH_KEY, json.dumps([f for f in BACKGROUND_FEATURES if f in now]))
    except Exception:  # noqa: BLE001 - the next check tries again
        logger.debug("side latch not saved", exc_info=True)


def background_paused(db, feature: Optional[str]) -> bool:
    """the engine's question: skip this part's jobs right now? the admin asked
    AND nobody uses it. before it went off, a profile switching it back on
    resumes it with no second step; once it's off for the server (#2783) only
    the admin's switch does."""
    if feature not in BACKGROUND_FEATURES:
        return False
    if music_only_env():
        return True
    if feature not in load_paused(db):
        return False
    if feature in _latched(db):
        return True
    if everyone_hid(db, feature):
        _set_latched(db, feature, True)
        return True
    return False


def side_off(db, side: str) -> bool:
    """is this side off for the whole server (#2783)? every profile hid it
    and an admin paused its jobs, or an admin turned it off (#3051): then
    nothing of it starts, not just its automations (core.sides)."""
    return music_off(db) if side == "music" else background_paused(db, side)


_SETUP_PAUSE_KEY = "ui_features_paused_from_setup"


def pause_from_setup(db, purposes: Any, *, video_in_use: bool = False,
                     force: bool = False) -> List[str]:
    """setup said music only: pause the video side's background jobs (#2523,
    "music only" kept scanning the jellyfin video libraries).

    only ever pauses video, never unpauses anything and never touches
    podcasts or audiobooks (an admin's own #1909 pauses stand). it leaves video
    alone when video is in use (``video_in_use``: a video server or folder set
    on purpose, or wishlist / watchlist / request rows) or when any admin still
    shows Movies & TV. the pause itself only bites while every profile hides it.

    without ``force`` it runs once per install (the first boot after the update,
    for installs whose setup came before it): an admin who unpauses later stays
    unpaused. ``force`` is setup itself finishing. returns what it paused."""
    if not isinstance(purposes, (list, tuple)):
        return []
    try:
        if not force and db.get_metadata(_SETUP_PAUSE_KEY):
            return []
    except Exception:  # noqa: BLE001 - unreadable: don't guess
        return []

    def done(paused: List[str]) -> List[str]:
        try:
            db.set_metadata(_SETUP_PAUSE_KEY, "1")
        except Exception:  # noqa: BLE001 - it runs again next boot, which is harmless
            logger.debug("setup pause mark not saved", exc_info=True)
        return paused

    picked = {str(p) for p in purposes}
    if picked & {"video", "youtube"} or video_in_use:
        return done([])
    try:
        admins = [p for p in (db.get_all_profiles() or []) if p.get("is_admin")]
        if any(not _profile_hides(db, p, "video") for p in admins):
            return done([])   # an admin still has Movies & TV on: they use it
    except Exception:  # noqa: BLE001 - unknown: leave video running
        return done([])
    if "video" in load_paused(db):
        return done([])
    try:
        set_paused(db, "video", True)
    except Exception:  # noqa: BLE001 - the picker can still pause it
        logger.warning("couldn't pause video from setup", exc_info=True)
        return done([])
    return done(["video"])


# what setup asks for -> the side that is
_PURPOSE_SIDES = {"video": "video", "youtube": "video", "podcasts": "podcasts",
                  "audiobooks": "audiobooks", "games": "games"}


def turn_on_from_setup(db, profile_id: Optional[int], purposes: Any) -> List[str]:
    """setup run again was told to use a side that's off for the server: it
    comes on, and shows again for whoever ran it (hiding it was half of
    turning it off). it used to save the side's settings and leave it off."""
    if music_only_env() or not isinstance(purposes, (list, tuple)):
        return []
    picked = {_PURPOSE_SIDES.get(str(p)) for p in purposes}
    back = [side for side in BACKGROUND_FEATURES if side in picked and side_off(db, side)]
    for side in back:
        set_paused(db, side, False)
    hidden = load_off(db, profile_id) if back else []
    if set(hidden) & set(back):
        save_off(db, profile_id, [f for f in hidden if f not in back])
    return back


def background_state(db, asking: Optional[int] = None) -> Dict[str, Dict[str, Any]]:
    """per side: paused by an admin, hidden by everyone, off for the server
    (#2783: nothing of it runs), and how many others would lose it (#3051)."""
    paused = set(load_paused(db))
    out = {}
    for f in BACKGROUND_FEATURES:
        hid = everyone_hid(db, f)
        off = side_off(db, f)
        out[f] = {"paused": f in paused, "everyone_hid": hid, "off": off,
                  "others": 0 if off else users_of(db, f, asking)}
    off = music_off(db)
    out["music"] = {"paused": off, "everyone_hid": False, "off": off,
                    "others": 0 if off else users_of(db, "music", asking)}
    return out


# the pages that are music's alone. the rest of its menu stays with podcasts
# or audiobooks: watchlist, wishlist, downloads, requests and the like
MUSIC_PAGES = ("dashboard", "search", "discover", "charts", "news", "shows", "releases", "sync",
               "playlist-explorer", "library", "artist-detail", "label-detail", "import", "stats",
               "sample-studio", "hydrabase", "social", "video-social", "games-social")


def audio_menu(off: Iterable[str], offered: Iterable[str]) -> bool:
    """is there anything left in the audio menu for a profile, given what's
    off for it and what it may open? without music it's there for podcasts
    and audiobooks."""
    off, offered = set(off), set(offered)
    return "music" not in off or any(f in offered and f not in off for f in ("podcasts", "audiobooks"))


def payload(off: Iterable[str], chosen: bool = True, *, locked: bool = False,
            follows: bool = False, offer: Optional[List[str]] = None) -> Dict[str, Any]:
    clean = normalize_off(list(off))
    return {
        "chosen": bool(chosen),
        # an admin set it and locked it: show it, don't offer to change it
        "locked": bool(locked),
        # never chose, so it follows what an admin set for new profiles
        "follows_default": bool(follows),
        "offered": list(FEATURE_IDS) if offer is None else list(offer),
        "features": FEATURES,
        "groups": GROUPS,
        "presets": [{"id": k, **PRESET_LABELS[k], "off": v} for k, v in PRESETS.items()],
        "off": clean,
        "preset": preset_for(clean),
        "hidden_pages": hidden_pages(clean),
    }


__all__ = ["FEATURES", "FEATURE_IDS", "GROUPS", "PRESETS", "normalize_off", "preset_for",
           "hidden_pages", "off_from_purposes", "seed_from_purposes", "load_off", "save_off", "clear", "has_chosen",
           "admin_sets", "fixed_on", "offered", "load_default", "save_default", "follows_default",
           "template_default", "default_for",
           "is_locked", "set_locked", "reset", "profile_payload", "default_payload",
           "admin_set_off", "own_off", "carry_over_2157", "save_admin_off", "admin_lock", "reset_own", "admin_payload",
           "BACKGROUND_FEATURES", "feature_for_automation", "everyone_hid", "load_paused",
           "set_paused", "set_side", "LastSideError", "music_off", "MUSIC_PAGES", "audio_menu", "users_of", "music_only", "set_music_only", "music_only_state", "background_paused", "side_off", "background_state", "pause_from_setup",
           "turn_on_from_setup",
           "payload"]
