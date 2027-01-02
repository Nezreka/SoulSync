"""MetaSync Social, the HTTP side (core/social/ does the work).

the contract the /player/social pages are built against:

* GET  /api/social/overview?profile_id=
* GET  /api/social/view/<handle>?profile_id=
* POST /api/social/profile/save | /rotate-code | /delete
* POST /api/social/friends/request | /respond | /remove (a friendship_id, or a friend's target_handle)
* GET  /api/social/search?q=&profile_id=
* POST /api/social/blend

household cards are made entirely locally (snapshots + telemetry over
the other profiles on this server), so the overview is useful with no
MetaSync node configured at all; the node-backed lists simply come
back empty then.
"""

from __future__ import annotations

import base64
import re
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, g, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import requires, requires_any
from core.player.share_links import PERMISSION as SHARING
from core.social import boxes as MB
from core.social import metasync_social as MS
from core.social import looks, page, reports, rules, snapshots, telemetry
from core.social.access import PERMISSION
from utils.logging_config import get_logger

logger = get_logger("api.social")

bp = Blueprint("social", __name__)

get_database = None
config_manager = None
get_player_database = None


def configure(*, get_database, config_manager, get_player_database=None):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    if get_player_database is not None:
        globals()["get_player_database"] = get_player_database
    else:
        from database.player_database import get_player_database as _gpd
        globals()["get_player_database"] = _gpd


def create_blueprint():
    return bp


# ── small helpers ────────────────────────────────────────────────────────

def _no(words: str, status: int):
    return jsonify({"ok": False, "success": False, "error": words, "message": words}), status


def rules_first(profile_id: int):
    """None once this profile agreed to the rules, else what the page gets: it
    shows them and asks again. every route that puts something in front of
    other people asks here"""
    if rules.accepted(get_player_database(), profile_id):
        return None
    return jsonify({"ok": False, "success": False, "code": "rules", "error": rules.FIRST,
                    "message": rules.FIRST}), 409


def _said(result: Dict[str, Any]):
    """what the node made of it. only what the page needs: the rest of its
    answer names keys"""
    if result.get("ok") is False or result.get("error"):
        return _no(str(result.get("error") or "MetaSync didn't answer"), 502)
    return jsonify({"ok": True, **{k: result[k] for k in ("friend_code", "status") if k in result}})


# somebody else's picture and colour. a picture is one that came along, never
# an address: loading one would tell its server who is looking
_PICTURE = re.compile(r"data:image/webp;base64,[A-Za-z0-9+/=]{1,32768}")
_COLOR = re.compile(r"#[0-9a-fA-F]{3,8}")


def _picture(raw: Any) -> str:
    return raw if isinstance(raw, str) and _PICTURE.fullmatch(raw) else ""


def _color(raw: Any) -> str:
    return raw if isinstance(raw, str) and _COLOR.fullmatch(raw) else ""


def _actor(raw: Any):
    """whose profile this call acts on, by the repo's own convention
    (api/helpers.py target_profile_or_error): a plain member ALWAYS
    acts as their own session profile — a profile_id in the body or
    query from them is ignored, never honored, so nobody can read,
    edit or delete another profile's social identity by naming it.
    admins and key callers may name one and get a real 400/404 for a
    bad or missing id. returns (profile_id, None) or
    (None, (response, status)) with the social error shape"""
    from api.helpers import target_profile_or_error

    if getattr(g, "device_auth", False):
        # an admin's phone too: whoever picks it up is that one profile
        from core.profile_context import get_current_profile_id
        return int(get_current_profile_id()), None
    pid, err = target_profile_or_error(request, raw)
    if err is not None:
        response, status = err
        detail = ""
        try:
            detail = str(response.get_json().get("error") or "")
        except Exception:  # noqa: BLE001
            detail = ""
        return None, _no(detail or "bad profile_id", status)
    if pid is None:
        return None, _no("profile_id is required", 400)
    return int(pid), None


def _body() -> Dict[str, Any]:
    return request.get_json(silent=True) or {}


def _text(value: Any, cap: int = 500) -> str:
    return str(value)[:cap] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def _profile_name(music_db, profile_id: int) -> str:
    try:
        profile = music_db.get_profile(int(profile_id)) or {}
        return str(profile.get("name") or "")
    except Exception:  # noqa: BLE001
        return ""


def _profile_color(music_db, profile_id: int) -> str:
    try:
        profile = music_db.get_profile(int(profile_id)) or {}
        return str(profile.get("avatar_color") or "")
    except Exception:  # noqa: BLE001
        return ""


def _public_card(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"profile_id": str(raw.get("profile_id") or raw.get("id") or ""),
            "handle": _text(raw.get("handle"), 64),
            "display_name": _text(raw.get("display_name"), 64),
            "bio": _text(raw.get("bio"), 280),
            "avatar_data_url": _picture(raw.get("avatar_data_url")),
            "avatar_color": _color(raw.get("avatar_color")),
            **looks.of(raw)}


def _count(value: Any) -> int:
    return max(0, int(value)) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _presence_view(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not raw.get("track_title"):
        return None
    return {"track_title": _text(raw.get("track_title"), 200),
            "artist_name": _text(raw.get("artist_name"), 200),
            "album_name": _text(raw.get("album_name"), 200),
            "paused": bool(raw.get("paused")),
            "duration_ms": _count(raw.get("duration_ms")),
            "position_ms": _count(raw.get("position_ms")),
            "release_group_mbid": _text(raw.get("release_group_mbid"), 64),
            "updated_at": raw.get("updated_at")}


def _playlists_view(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for entry in raw or []:
        if isinstance(entry, dict) and entry.get("entry_key"):
            out.append({"entry_key": str(entry["entry_key"]),
                        "name": _text(entry.get("name"), 200)})
    return out


def _friend_card(raw: Dict[str, Any], *, source: str,
                 my_snapshot: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else raw
    card = _public_card(profile)
    card["source"] = source
    card["presence"] = _presence_view(raw.get("presence") or profile.get("presence"))
    snap = raw.get("stats_snapshot") or profile.get("stats_snapshot")
    card["stats_snapshot"] = snap if isinstance(snap, dict) else None
    card["playlists"] = _playlists_view(raw.get("playlists") or profile.get("playlists"))
    card["enc_public_key"] = MB.b64url(MB.public_bytes(profile.get("enc_public_key")) or b"") or None
    if my_snapshot is not None and card["stats_snapshot"]:
        card["taste_match"] = telemetry.taste_match(my_snapshot, card["stats_snapshot"])
    else:
        card["taste_match"] = None
    return card


def _pending_card(raw: Dict[str, Any]) -> Dict[str, Any]:
    profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else raw
    return {"friendship_id": str(raw.get("friendship_id") or raw.get("id") or ""),
            "profile": _public_card(profile),
            "created_at": raw.get("created_at")}


def _my_snapshot(music_db, profile_id: int) -> Optional[Dict[str, Any]]:
    try:
        return snapshots.snapshot_for(music_db, profile_id)
    except Exception:  # noqa: BLE001 - a snapshot failure empties cards, never the page
        logger.debug("snapshot failed for %s", profile_id, exc_info=True)
        return None


def _local_presence(profile_id: int) -> Optional[Dict[str, Any]]:
    """a household profile's current track, from the player's own
    presence store (core/player/presence.py). a session the player
    marked not-shared is invisible to everyone else in the house too —
    everyone() hands back every session, the shared flag is the
    viewer's filter (the same one presence.visible_to applies)"""
    try:
        from core.player import presence as player_presence

        for session in player_presence.everyone():
            if int(session.profile_id) == int(profile_id) and session.item_type == "track":
                if not getattr(session, "shared", True):
                    continue
                meta = session.meta or {}
                return {"track_title": str(meta.get("title") or ""),
                        "artist_name": str(meta.get("subtitle") or ""),
                        "album_name": str(meta.get("parent_title") or ""),
                        "paused": not session.playing,
                        "duration_ms": _count((session.duration or 0) * 1000),
                        "position_ms": _count((session.position or 0) * 1000),
                        "updated_at": session.seen}
    except Exception:  # noqa: BLE001
        logger.debug("local presence failed for %s", profile_id, exc_info=True)
    return None


def _household_content(row: Dict[str, Any]) -> Tuple[bool, bool, bool]:
    """what of a housemate's social content this server may show
    locally: (snapshot, presence, playlists), each bound by the
    profile's OWN switches — show_top_plays gates the snapshot,
    show_now_playing the presence, show_playlists the playlists — and
    a friends_only profile shows its card and nothing else at home
    either ('only my friends see my stuff' can't mean 'except anyone
    on my server'). code_only/public follow their toggles: visibility
    is a discovery control for the wider network, the toggles are the
    content controls"""
    if str(row.get("visibility") or "code_only") == "friends_only":
        return False, False, False
    return (bool(row.get("show_top_plays")), bool(row.get("show_now_playing")),
            bool(row.get("show_playlists")))


def _published_playlists(music_db, profile_id: int) -> List[Dict[str, Any]]:
    try:
        from core.player import playlist_catalog as CAT

        rows = CAT._rows(music_db, "WHERE profile_id = ? AND published = 1", (int(profile_id),))
        out = []
        with music_db._get_connection() as conn:
            for row in rows:
                name = conn.execute("SELECT name FROM mirrored_playlists WHERE id = ?",
                                    (int(row["playlist_id"]),)).fetchone()
                out.append({"entry_key": str(row["entry_key"]),
                            "name": str(name[0]) if name else ""})
        return out
    except Exception:  # noqa: BLE001
        return []


def _household_cards(player_db, music_db, viewer_id: int,
                     my_snapshot: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cards: List[Dict[str, Any]] = []
    for row in player_db.list_enabled_social_profiles():
        pid = int(row["profile_id"])
        if pid == int(viewer_id):
            continue
        show_snap, show_presence, show_playlists = _household_content(row)
        snap = _my_snapshot(music_db, pid) if show_snap else None
        card = _public_card({
            "profile_id": pid,
            "handle": row.get("handle") or "",
            "display_name": row.get("display_name") or _profile_name(music_db, pid),
            "bio": row.get("bio") or "",
            "avatar_data_url": row.get("avatar_data_url") or "",
            "avatar_color": row.get("avatar_color") or _profile_color(music_db, pid),
            "template_id": row.get("template_id"),
            "accent": row.get("accent"),
        })
        card["profile_id"] = pid
        card["source"] = "household"
        card["presence"] = _local_presence(pid) if show_presence else None
        card["stats_snapshot"] = snap
        card["playlists"] = _published_playlists(music_db, pid) if show_playlists else []
        card["taste_match"] = (telemetry.taste_match(my_snapshot, snap)
                               if my_snapshot and snap else None)
        cards.append(card)
    return cards


def _listening(music_db, profile_id: int) -> str:
    """whose plays a profile would send: "own", "shared" (the household's, so
    nothing is sent), or "household" (its own, and those of everybody without
    an account of theirs)"""
    if not snapshots.keeps_own(music_db, profile_id):
        return "shared"
    return "household" if snapshots.counts_others(music_db, profile_id) else "own"


def _owned_artist_keys(music_db, names: List[str]) -> List[str]:
    """those of these artists you have music by"""
    from core.player.explore import in_library

    return [f"name:{telemetry.normalize_name(a.name)}" for a in in_library(music_db, names).values() if a.owned]


def _names(snapshot: Optional[Dict[str, Any]]) -> List[str]:
    return [str(entry["name"]) for period in telemetry.PERIODS
            for entry in ((snapshot or {}).get(period) or {}).get("top_artists") or []
            if isinstance(entry, dict) and entry.get("name")]


def _linked(music_db, snapshot: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """their top artists with a way in (your page of them, or the music around
    them), and their albums and songs with your copies"""
    from core.player import explore

    if not snapshot:
        return snapshot
    who = {p["name"]: p for p in explore.people(music_db, list(dict.fromkeys(_names(snapshot))))}
    out = {**snapshot, "top_albums": page.albums(music_db, snapshot.get("top_albums"))}
    for period in telemetry.PERIODS:
        if isinstance(out.get(period), dict):
            out[period] = {**out[period], "top_artists": [
                {**a, **{k: (who.get(str(a["name"])) or {}).get(k) for k in ("artist_id", "image_url", "key")}}
                for a in out[period].get("top_artists") or [] if isinstance(a, dict) and a.get("name")]}
            out[period]["top_tracks"] = page.songs(music_db, out[period].get("top_tracks"), **_rights())
    return out


def _rights() -> Dict[str, Any]:
    """whose library, and whether explicit songs are hidden: whoever is looking"""
    from core.player.sources.music import _scope, hides_explicit

    return {"scope": _scope(), "hide_explicit": hides_explicit()}


def _played_artist_keys(snapshot: Optional[Dict[str, Any]]) -> List[str]:
    keys: List[str] = []
    for period in ("period_30d", "period_6m"):
        for entry in (snapshot or {}).get(period, {}).get("top_artists") or []:
            if isinstance(entry, dict):
                keys.append(telemetry.artist_key(entry))
                keys.append(f"name:{telemetry.normalize_name(entry.get('name'))}")
    return keys


# ── overview & view ──────────────────────────────────────────────────────

@bp.route("/api/social/overview", methods=["GET"])
@requires(PERMISSION)
@device_playback
def overview():
    pid, err = _actor(request.args.get("profile_id"))
    if err is not None:
        return err
    player_db, music_db = get_player_database(), get_database()
    row = player_db.get_social_profile(pid)
    my_snapshot = _my_snapshot(music_db, pid) if row and row.get("enabled") else None

    friends_list: List[Dict[str, Any]] = []
    incoming: List[Dict[str, Any]] = []
    outgoing: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []
    trouble = None
    if row and row.get("enabled") and MS.CAT.configured(config_manager):
        answer = MS.friends(player_db, config_manager, pid)
        if answer.get("ok") is not False and "error" not in answer:
            friends_list = [_friend_card(f, source="metasync", my_snapshot=my_snapshot)
                            for f in answer.get("friends") or [] if isinstance(f, dict)]
            incoming = [_pending_card(f) for f in answer.get("incoming") or [] if isinstance(f, dict)]
            outgoing = [_pending_card(f) for f in answer.get("outgoing") or [] if isinstance(f, dict)]
            blocked = [_pending_card(f) for f in answer.get("blocked") or [] if isinstance(f, dict)]
        else:
            trouble = str(answer.get("error") or "MetaSync didn't answer")

    baselines_telemetry = None
    if my_snapshot and trouble is None and MS.CAT.configured(config_manager):
        base = MS.baselines(config_manager)
        if isinstance(base, dict) and base.get("genre_shares"):
            baselines_telemetry = {
                "genre_lift": telemetry.genre_lift(my_snapshot, base),
                "obscurity_percentile": telemetry.obscurity_percentile(my_snapshot, base),
            }
    return jsonify({
        "profile": MS.local_view(row),
        "household": _household_cards(player_db, music_db, pid, my_snapshot),
        "friends": friends_list,
        "incoming": incoming,
        "outgoing": outgoing,
        "blocked": blocked,
        "baselines_telemetry": baselines_telemetry,
        "listening": _listening(music_db, pid),
        "configured": MS.CAT.configured(config_manager),
        "trouble": trouble,
    })


@bp.route("/api/social/view/<handle>", methods=["GET"])
@requires(PERMISSION)
@device_playback
def view(handle: str):
    pid, err = _actor(request.args.get("profile_id"))
    if err is not None:
        return err
    player_db, music_db = get_player_database(), get_database()
    handle = MS.clean_handle(handle)
    if not handle:
        return _no("that profile wasn't found", 404)
    mine = player_db.get_social_profile(pid)
    if mine and mine.get("enabled") and str(mine.get("handle") or "").lower() == handle:
        return jsonify(_own_view(mine, music_db))
    my_snapshot = _my_snapshot(music_db, pid)

    # a housemate's handle answers locally, node or no node — under
    # the same content gates as the household cards
    for row in player_db.list_enabled_social_profiles():
        if int(row["profile_id"]) != pid and str(row.get("handle") or "").lower() == handle:
            show_snap, show_presence, show_playlists = _household_content(row)
            their_snapshot = _my_snapshot(music_db, int(row["profile_id"])) if show_snap else None
            card = _friend_card({"profile_id": int(row["profile_id"]), "handle": row.get("handle"),
                                 "display_name": row.get("display_name") or _profile_name(music_db, int(row["profile_id"])),
                                 "bio": row.get("bio") or "",
                                 "avatar_data_url": row.get("avatar_data_url") or "",
                                 "avatar_color": (row.get("avatar_color")
                                                  or _profile_color(music_db, int(row["profile_id"]))),
                                 "template_id": row.get("template_id"), "accent": row.get("accent"),
                                 "stats_snapshot": their_snapshot,
                                 "presence": _local_presence(int(row["profile_id"])) if show_presence else None,
                                 "playlists": _published_playlists(music_db, int(row["profile_id"])) if show_playlists else []},
                                source="household", my_snapshot=my_snapshot)
            card["profile_id"] = int(row["profile_id"])  # household ids stay local ints
            return jsonify(_view_body(card, my_snapshot, music_db, pid))

    viewer_row = player_db.get_social_profile(pid)
    answer = MS.get_by_handle(config_manager, handle, viewer_row)
    if answer.get("ok") is False or "error" in answer:
        return _no(answer.get("error") or "that profile wasn't found", 404)
    card = _friend_card(answer, source="metasync", my_snapshot=my_snapshot)
    return jsonify({**_view_body(card, my_snapshot, music_db, pid), "since": _since(answer),
                    "playlists": _to_follow(music_db, pid, answer.get("playlists"))})


def _to_follow(music_db, profile_id: int, raw: Any) -> List[Dict[str, Any]]:
    """their published playlists the way the catalog hands them out: checked,
    and with what following one takes"""
    from api.playlist_catalog import _artists_here, _clean_entry, _keep_entry

    out: List[Dict[str, Any]] = []
    for entry in (raw if isinstance(raw, list) else [])[:25]:
        try:
            cleaned = _clean_entry(music_db, profile_id, entry)
        except Exception:  # noqa: BLE001 - another server's say-so: one bad one is left out
            cleaned = None
        if cleaned:
            out.append(cleaned)
    if out:
        _artists_here(music_db, out)
    for entry in out:
        _keep_entry(entry)
    return [{**e, "tracks": e["tracks"][:500]} for e in out]


def _own_view(row: Dict[str, Any], music_db) -> Dict[str, Any]:
    """your own page, with what your switches let others see. MetaSync says how
    it stands there; without it your server says what it would send"""
    pid = int(row["profile_id"])
    answer: Dict[str, Any] = {}
    if MS.CAT.configured(config_manager):
        answer = MS.get_by_handle(config_manager, str(row["handle"]), row)
    there = bool(answer) and answer.get("ok") is not False and "error" not in answer
    if there:
        card = _friend_card(answer, source="metasync")
    else:
        card = _friend_card({**{k: row.get(k) or "" for k in ("handle", "bio", "avatar_data_url", "avatar_color")},
                             "display_name": row.get("display_name") or _profile_name(music_db, pid),
                             "stats_snapshot": _my_snapshot(music_db, pid) if row.get("show_top_plays") else None},
                            source="metasync")
    # you see the look you picked. metasync may not know about looks yet
    mine, there_look = looks.of(row), looks.of(answer)
    card = {**card, **mine}
    card["presence"] = page.playing(music_db, _local_presence(pid) if row.get("show_now_playing") else None,
                                    **_rights())
    playlists = _to_follow(music_db, pid, answer.get("playlists")) if there else []
    return {"profile": {**card, "stats_snapshot": _linked(music_db, card.get("stats_snapshot"))},
            "taste_match": None, "taste_breakdown": None, "in_their_rotation": [],
            "shared": [], "shared_genres": [], "since": _since(answer),
            "playlists": playlists,
            "own": {"on_metasync": there, "look_waits": there and mine != there_look, "visibility": row.get("visibility") or "code_only",
                    "show_top_plays": bool(row.get("show_top_plays")),
                    "show_playlists": bool(row.get("show_playlists"))}}


def _since(answer: Dict[str, Any]) -> Optional[str]:
    """the month they joined, "2026-12", when metasync says"""
    said = re.match(r"\d{4}-(0[1-9]|1[0-2])", str(answer.get("joined") or answer.get("created_at") or ""))
    return said.group(0) if said else None


def _view_body(card: Dict[str, Any], my_snapshot: Optional[Dict[str, Any]], music_db,
               profile_id: int) -> Dict[str, Any]:
    from core.player import explore

    their_snapshot = card.get("stats_snapshot")
    breakdown = None
    rotation: List[Dict[str, Any]] = []
    if my_snapshot and their_snapshot:
        breakdown = telemetry.taste_breakdown(my_snapshot, their_snapshot)
    if their_snapshot:
        rotation = telemetry.in_their_rotation(their_snapshot, _owned_artist_keys(music_db, _names(their_snapshot)),
                                               _played_artist_keys(my_snapshot))
        ways = {p["name"]: p for p in explore.for_profile(music_db, profile_id, [r["name"] for r in rotation])}
        rotation = [{**r, "image_url": ways[r["name"]]["image_url"], "key": ways[r["name"]]["key"]}
                    for r in rotation if r["name"] in ways]
    return {"profile": {**card, "stats_snapshot": _linked(music_db, their_snapshot),
                        "presence": page.playing(music_db, card.get("presence"), **_rights())},
            "taste_match": card.get("taste_match"),
            "taste_breakdown": breakdown,
            "shared": page.shared_artists(music_db, breakdown["shared_artists"], my_snapshot,
                                          their_snapshot) if breakdown else [],
            "shared_genres": page.shared_genres(my_snapshot, their_snapshot) if breakdown else [],
            "in_their_rotation": rotation,
            "since": None,
            "playlists": []}


# ── my profile ───────────────────────────────────────────────────────────

_SAVE_FIELDS = ("enabled", "handle", "display_name", "bio", "avatar_data_url", "avatar_color",
                "visibility", "show_now_playing", "show_top_plays", "show_playlists",
                "template_id", "accent")

_RESERVED_HANDLES = {"admin", "administrator", "soulsync", "metasync", "sin", "ssync",
                     "support", "help", "official", "staff", "mod", "moderator", "system",
                     "root", "api", "connect", "discover", "social", "friends", "explore",
                     "about", "privacy", "terms"}
_VISIBILITIES = ("public", "code_only", "friends_only")


def _validate_save_fields(player_db, pid: int, fields: Dict[str, Any]) -> Optional[str]:
    """the §3.1 rules, enforced locally at save time — the same rules
    SIN validates on publish, so a bad profile fails here in words
    instead of at the next sync, and a handle two profiles on THIS
    server both claim is refused before it confuses the household
    views. returns an error message, or None when the fields are fine"""
    if "handle" in fields:
        handle = fields["handle"]
        if not isinstance(handle, str) or not MS.HANDLE_RE.fullmatch(handle):
            return "handles are 3-24 characters: lowercase letters, numbers, . _ -, starting with a letter or number"
        if ".." in handle or "--" in handle:
            return "that handle has consecutive separators in it"
        if handle[-1] in "._-":
            return "a handle can't end in . _ or -"
        if handle in _RESERVED_HANDLES:
            return "that handle is reserved"
        for other in player_db.list_social_profiles():
            if int(other["profile_id"]) != int(pid) \
                    and str(other.get("handle") or "").lower() == handle:
                return "that @handle is already used by another profile on this server"
    if "display_name" in fields:
        name = fields["display_name"]
        if not isinstance(name, str) or not name.strip() or len(name) > 64:
            return "a display name is required, up to 64 characters"
    if "bio" in fields:
        if not isinstance(fields["bio"], str) or len(fields["bio"]) > 280:
            return "a bio is up to 280 characters"
    if "avatar_data_url" in fields and fields["avatar_data_url"]:
        url = fields["avatar_data_url"]
        if not isinstance(url, str) or not url.startswith("data:image/webp;base64,"):
            return "an avatar must be a WebP data URL"
        try:
            raw = base64.b64decode(url.split(",", 1)[1], validate=True)
        except Exception:  # noqa: BLE001
            return "that avatar data isn't valid base64"
        if len(raw) > 24 * 1024:
            return "an avatar must decode to at most 24 KB"
    if "avatar_color" in fields:
        if fields["avatar_color"] and not _color(fields["avatar_color"]):
            return "an avatar colour is written like #0090ff"
    if "visibility" in fields and fields["visibility"] not in _VISIBILITIES:
        return "visibility must be public, code_only or friends_only"
    if fields.get("template_id") and looks.template(fields["template_id"]) != fields["template_id"]:
        return "there's no such template"
    if fields.get("accent") and not looks.accent(fields["accent"]):
        return "there's no such accent colour"
    for flag in ("enabled", "show_now_playing", "show_top_plays", "show_playlists"):
        if flag in fields and not isinstance(fields[flag], bool):
            return f"{flag} must be true or false"
    return None


@bp.route("/api/social/profile/save", methods=["POST"])
@requires(PERMISSION)
@device_playback
def profile_save():
    body = _body()
    pid, err = _actor(body.get("profile_id"))
    if err is not None:
        return err
    player_db, music_db = get_player_database(), get_database()
    row = MS.ensure_local_profile(player_db, config_manager, pid)
    fields = {k: body[k] for k in _SAVE_FIELDS if k in body}
    if "handle" in fields:
        fields["handle"] = str(fields["handle"] or "").lstrip("@").lower()
    for key in ("template_id", "accent"):
        if key in fields:
            fields[key] = fields[key] or None       # the default is nothing said
    problem = _validate_save_fields(player_db, pid, fields)
    if problem:
        return _no(problem, 400)
    # switched off, nobody sees it: nothing to agree to
    if fields.get("enabled", row.get("enabled")) and (first := rules_first(pid)) is not None:
        return first
    if fields:
        row = player_db.update_social_profile(pid, **fields)
    # saved here either way. "sent" says whether metasync heard it too, on or off
    result = (MS.sync_profile(player_db, music_db, config_manager, pid) if row.get("enabled")
              else MS.hide_profile(player_db, config_manager, pid))
    out = {"ok": True, "sent": bool(result.get("ok")), "look_waits": bool(result.get("look_waits")),
           "profile": MS.local_view(player_db.get_social_profile(pid))}
    if not result.get("ok"):
        out["message"] = str(result.get("error") or "MetaSync didn't answer")
        out["code"] = str(result.get("code") or "")
    return jsonify(out)


@bp.route("/api/social/profile/rotate-code", methods=["POST"])
@requires(PERMISSION)
@device_playback
def profile_rotate_code():
    pid, err = _actor(_body().get("profile_id"))
    if err is not None:
        return err
    result = MS.rotate_code(get_player_database(), config_manager, pid)
    return _said(result)


@bp.route("/api/social/profile/delete", methods=["POST"])
@requires(PERMISSION)
@device_playback
def profile_delete():
    pid, err = _actor(_body().get("profile_id"))
    if err is not None:
        return err
    result = MS.delete_profile(get_player_database(), config_manager, pid)
    return _said(result)


# ── friends ──────────────────────────────────────────────────────────────

@bp.route("/api/social/friends/request", methods=["POST"])
@requires(PERMISSION)
@device_playback
def friends_request():
    body = _body()
    pid, err = _actor(body.get("profile_id"))
    if err is not None:
        return err
    handle = MS.clean_handle(body.get("target_handle"))
    if not handle and not body.get("target_code"):
        return _no("that profile wasn't found", 404)
    me = get_player_database().get_social_profile(pid) or {}
    code = str(body.get("target_code") or "").strip().upper()
    if (handle and handle == str(me.get("handle") or "").lower()) or \
            (code and code == str(me.get("friend_code") or "").upper()):
        return _no("that's you", 400)
    if (first := rules_first(pid)) is not None:
        return first
    result = MS.friend_request(get_player_database(), config_manager, pid, target_handle=handle or None,
                               target_code=code or None)
    return _said(result)


@bp.route("/api/social/friends/respond", methods=["POST"])
@requires(PERMISSION)
@device_playback
def friends_respond():
    body = _body()
    pid, err = _actor(body.get("profile_id"))
    if err is not None:
        return err
    result = MS.friend_respond(get_player_database(), config_manager, pid,
                               str(body.get("friendship_id") or ""), str(body.get("action") or ""))
    return _said(result)


@bp.route("/api/social/friends/remove", methods=["POST"])
@requires(PERMISSION)
@device_playback
def friends_remove():
    body = _body()
    pid, err = _actor(body.get("profile_id"))
    if err is not None:
        return err
    handle = MS.clean_handle(body.get("target_handle"))
    result = (MS.unfriend(get_player_database(), config_manager, pid, handle) if handle
              else MS.friend_remove(get_player_database(), config_manager, pid, str(body.get("friendship_id") or "")))
    return _said(result)


@bp.route("/api/social/friends/block", methods=["POST"])
@requires(PERMISSION)
@device_playback
def friends_block():
    body = _body()
    pid, err = _actor(body.get("profile_id"))
    if err is not None:
        return err
    player_db = get_player_database()
    handle = MS.clean_handle(body.get("target_handle"))
    if not handle:
        return _no("that profile wasn't found", 404)
    if handle == str((player_db.get_social_profile(pid) or {}).get("handle") or "").lower():
        return _no("that's you", 400)
    return _said(MS.block(player_db, config_manager, pid, handle))


# ── rules and reports ────────────────────────────────────────────────────

@bp.route("/api/social/rules", methods=["GET"])
@requires_any(PERMISSION, SHARING)
@device_playback
def rules_shown():
    pid, err = _actor(request.args.get("profile_id"))
    if err is not None:
        return err
    return jsonify({"ok": True, **rules.shown(get_player_database(), pid),
                    "reasons": reports.reasons(), "note_max": reports.NOTE_MAX,
                    "messages_max": reports.MESSAGES_MAX})


@bp.route("/api/social/rules/accept", methods=["POST"])
@requires_any(PERMISSION, SHARING)
@device_playback
def rules_accept():
    body = _body()
    pid, err = _actor(body.get("profile_id"))
    if err is not None:
        return err
    if body.get("version") != rules.VERSION:
        return _no("The rules have changed. Read them once more", 409)
    rules.accept(get_player_database(), pid)
    return jsonify({"ok": True})


@bp.route("/api/social/report", methods=["POST"])
@requires(PERMISSION)
@device_playback
def report():
    body = _body()
    pid, err = _actor(body.get("profile_id"))
    if err is not None:
        return err
    handle = MS.clean_handle(body.get("target_handle"))
    if not handle:
        return _no("that profile wasn't found", 404)
    try:
        return _said(reports.person(get_player_database(), config_manager, pid, handle,
                                    body.get("reason"), body.get("note")))
    except reports.Bad as e:
        return _no(str(e), 400)


@bp.route("/api/social/search", methods=["GET"])
@requires(PERMISSION)
@device_playback
def search():
    pid, err = _actor(request.args.get("profile_id"))
    if err is not None:
        return err
    answer = MS.search(config_manager, request.args.get("q") or "")
    if answer.get("ok") is False or "error" in answer:
        return _no(str(answer.get("error") or "MetaSync didn't answer"), 502)
    raw = answer.get("results") or answer.get("profiles") or []
    me = str((get_player_database().get_social_profile(pid) or {}).get("handle") or "").lower()
    cards = [_public_card(r) for r in raw if isinstance(r, dict)]
    return jsonify({"results": [{**c, "you": bool(me) and c["handle"].lower() == me} for c in cards]})


# ── blend ────────────────────────────────────────────────────────────────

def _library_lookup(conn):
    """a song of a snapshot -> yours, when you have the file: by recording id,
    else by title and artist, the same album first (a live cut isn't the studio one)"""
    from core.library2.sql_util import owned_sql

    owned = f"({owned_sql('track', 't')})"

    def lookup(track: Dict[str, Any]) -> Optional[int]:
        mbid = str(track.get("recording_mbid") or "")
        row = conn.execute(f"SELECT t.id FROM lib2_tracks t WHERE t.musicbrainz_id = ? AND {owned} LIMIT 1",
                           (mbid,)).fetchone() if mbid else None
        if row is None:
            row = conn.execute(
                f"""SELECT t.id FROM lib2_tracks t
                    JOIN lib2_albums al ON al.id = t.album_id
                    JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                    WHERE LOWER(t.title) = LOWER(?) AND LOWER(ar.name) = LOWER(?) AND {owned}
                    ORDER BY LOWER(al.title) = LOWER(?) DESC, t.id LIMIT 1""",
                (str(track.get("title") or ""), str(track.get("artist") or ""),
                 str(track.get("album") or ""))).fetchone()
        return int(row[0]) if row else None

    return lookup


def _save_blend(music_db, profile_id: int, name: str, items: List[Dict[str, Any]]) -> int:
    """a playlist of your own. blending with the same person again makes that one new"""
    from core.playlists import user_playlists as UP
    from core.playlists.auto_identify import request_if_unmatched

    had = next((p for p in UP.list_playlists(music_db, profile_id)
                if p["name"] == name and not p["shared"] and not p["liked"]), None)
    playlist_id = int(had["id"]) if had else UP.create_playlist(music_db, profile_id, name)
    playlist = music_db.get_mirrored_playlist(playlist_id, profile_id=profile_id)
    UP.replace_tracks(music_db, playlist, [
        {"track_name": i["title"], "artist_name": i["artist"], "album_name": i["album"],
         "duration_ms": i["duration_ms"], "lib2_track_id": i["local_track_id"]} for i in items])
    # what you don't have still plays: it's looked up like any song of a playlist
    request_if_unmatched(playlist_id, music_db.get_mirrored_playlist_tracks(playlist_id, profile_id=profile_id))
    return playlist_id


@bp.route("/api/social/blend", methods=["POST"])
@requires(PERMISSION)
@device_playback
def blend():
    body = _body()
    pid, err = _actor(body.get("profile_id"))
    if err is not None:
        return err
    handle = MS.clean_handle(body.get("target_handle"))
    if not handle:
        return _no("that profile wasn't found", 400)
    player_db, music_db = get_player_database(), get_database()
    my_snapshot = _my_snapshot(music_db, pid)
    if not my_snapshot:
        return _no("a blend starts from your own plays, and yours are counted with the household's. "
                   "Connect your Last.fm or ListenBrainz to keep them apart", 400)

    their_snapshot: Optional[Dict[str, Any]] = None
    for row in player_db.list_enabled_social_profiles():
        if int(row["profile_id"]) != pid and str(row.get("handle") or "").lower() == handle:
            # a blend reads their snapshot wholesale: same gate as the
            # household cards (their toggles, their visibility)
            if _household_content(row)[0]:
                their_snapshot = _my_snapshot(music_db, int(row["profile_id"]))
            break
    if their_snapshot is None:
        viewer_row = player_db.get_social_profile(pid)
        answer = MS.get_by_handle(config_manager, handle, viewer_row)
        if isinstance(answer, dict):
            snap = answer.get("stats_snapshot")
            their_snapshot = snap if isinstance(snap, dict) else None
    if not their_snapshot:
        return _no("that profile's snapshot isn't available", 404)

    with closing(music_db._get_connection()) as conn:
        items = telemetry.build_blend(my_snapshot, their_snapshot, _library_lookup(conn))
    if not items:
        return _no("nothing to blend yet", 400)
    name = f"Blend with @{handle}"
    try:
        playlist_id = _save_blend(music_db, pid, name, items)
    except Exception:  # noqa: BLE001
        logger.exception("couldn't save a blend")
        return _no("the blend couldn't be saved", 500)
    owned = sum(1 for item in items if item["owned"])
    return jsonify({"ok": True, "playlist_id": playlist_id, "name": name,
                    "track_count": len(items), "owned_count": owned,
                    "missing_count": len(items) - owned})


__all__ = ["bp", "configure", "create_blueprint"]
