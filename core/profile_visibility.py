"""One place for profile content-visibility rules across music and video.

Every list, search, detail, mix, and analysis route answers the same question:
"may this profile see this item?" Instead of each route re-implementing
hide_explicit, own-library scope, allowed sides, and video rating caps (or
forgetting one), routes call this module.

Kinds handled:
  music: "track" / "song", "album", "artist"
  video: "movie", "show", "episode"

Admins (and unrestricted profiles) pay zero extra queries: fast-path returns
immediately when no rule restricts the side being queried.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("profile_visibility")

BATCH = 400

_MUSIC_KINDS = frozenset({"track", "song", "album", "artist"})
_VIDEO_KINDS = frozenset({"movie", "movies", "show", "shows", "tv", "episode", "episodes"})


def _norm_kind(kind: str) -> str:
    k = str(kind or "").strip().lower()
    if k in ("track", "tracks", "song", "songs"):
        return "track"
    if k in ("album", "albums"):
        return "album"
    if k in ("artist", "artists"):
        return "artist"
    if k in ("movie", "movies", "m"):
        return "movie"
    if k in ("show", "shows", "tv", "series", "t"):
        return "show"
    if k in ("episode", "episodes", "ep"):
        return "episode"
    return k


@dataclass(frozen=True)
class ProfileRules:
    """Resolved visibility limits for one profile/request."""

    profile_id: Optional[int] = None
    is_admin: bool = False
    music_allowed: bool = True
    hide_explicit: bool = False
    music_scope: Any = None
    video_cap: Any = None

    @property
    def is_music_restricted(self) -> bool:
        return (not self.music_allowed) or self.hide_explicit or (self.music_scope is not None)

    @property
    def is_video_restricted(self) -> bool:
        return self.video_cap is not None


def rules_for(
    *,
    profile_id: Optional[int] = None,
    is_admin: bool = False,
    music_allowed: bool = True,
    hide_explicit: bool = False,
    music_scope: Any = None,
    video_cap: Any = None,
) -> ProfileRules:
    """Build an explicit ProfileRules (for tests and off-request callers)."""
    if is_admin:
        return ProfileRules(profile_id=profile_id, is_admin=True, music_allowed=True,
                            hide_explicit=False, music_scope=None, video_cap=None)
    return ProfileRules(
        profile_id=profile_id,
        is_admin=False,
        music_allowed=bool(music_allowed),
        hide_explicit=bool(hide_explicit),
        music_scope=music_scope,
        video_cap=video_cap,
    )


def current_rules() -> ProfileRules:
    """The current Flask request's visibility rules, cached once on flask.g.

    Outside a request (CLI, background worker): unrestricted.
    Inside a request: fails closed for non-admin profiles if permission or
    restriction reads raise.
    """
    from flask import g, has_request_context

    if not has_request_context():
        return ProfileRules(is_admin=True)

    cached = getattr(g, "_profile_visibility_rules", None)
    if cached is not None:
        return cached

    from core.profile_context import get_current_profile_id, is_admin_request

    admin = getattr(g, "is_admin", None)
    if admin is None:
        try:
            admin = bool(is_admin_request())
        except Exception:  # noqa: BLE001
            admin = False
    pid = getattr(g, "profile_id", None) if hasattr(g, "profile_id") else get_current_profile_id()

    if admin or pid == 1:
        # an admin sees every library and rating, but hiding explicit music
        # is a choice any profile makes for itself (the old shown_rows read it
        # for everyone)
        try:
            from core.player.sources.music import hides_explicit
            admin_hides = bool(hides_explicit())
        except Exception:  # noqa: BLE001 - an admin is never locked out
            admin_hides = False
        rules = ProfileRules(profile_id=pid, is_admin=True, hide_explicit=admin_hides)
        g._profile_visibility_rules = rules
        return rules

    # Music access & explicit flag
    music_allowed = True
    try:
        if "perms" in g and isinstance(g.perms, dict):
            music_allowed = bool(g.perms.get("music.access", True))
    except Exception:  # noqa: BLE001 - fail closed
        logger.exception("profile_visibility: could not read music.access")
        music_allowed = False

    try:
        from core.player.sources.music import hides_explicit
        hide_explicit = bool(hides_explicit())
    except Exception:  # noqa: BLE001 - fail closed
        logger.exception("profile_visibility: could not read hide_explicit")
        hide_explicit = True

    try:
        from core.library_scope import library_scope_for_profile
        scope = library_scope_for_profile(pid)
    except Exception:  # noqa: BLE001
        logger.exception("profile_visibility: could not read library scope")
        scope = None

    # Video rating cap + hidden player libraries
    try:
        from api.video.kids import video_cap
        vcap = video_cap()
    except Exception:  # noqa: BLE001 - fail closed
        logger.exception("profile_visibility: could not read video cap")
        from api.video.kids import VideoCap
        vcap = VideoCap(0, 0, ("movie", "show"))

    rules = ProfileRules(
        profile_id=int(pid) if pid is not None else None,
        is_admin=False,
        music_allowed=music_allowed,
        hide_explicit=hide_explicit,
        music_scope=scope,
        video_cap=vcap,
    )
    g._profile_visibility_rules = rules
    return rules


def rules_of(profile_id: int, db: Any = None) -> ProfileRules:
    """a profile's music rules with no request to read them from: a list made
    for it in the background holds what it may see, and nothing else. a
    profile that can't be read gets nothing"""
    from core import permissions as P
    from core.library_scope import library_scope_for_profile
    from core.permission_store import context_for
    if db is None:
        from database.music_database import get_database
        db = get_database()
    pid = int(profile_id)
    try:
        ctx = context_for(db, pid)
        if ctx.get("is_admin"):
            return ProfileRules(profile_id=pid, is_admin=True)
        return ProfileRules(profile_id=pid, music_allowed=P.can(ctx, "music.access"),
                            hide_explicit=P.can(ctx, "music.hide_explicit"),
                            music_scope=library_scope_for_profile(pid))
    except Exception:  # noqa: BLE001 - fail closed
        logger.exception("profile_visibility: could not read the rules of profile %s", pid)
        return ProfileRules(profile_id=pid, music_allowed=False, hide_explicit=True)


def checker_for(conn: Any, profile_id: int, db: Any):
    """for a list made in the background: which of these songs may the profile
    see? None when that's all of them"""
    from core.library2.sql_util import ANY_OWNER, separated
    rules = rules_of(profile_id, db)
    if not rules.music_allowed:
        return lambda ids: set()
    if not rules.hide_explicit and (rules.music_scope is None or separated(rules.music_scope) is ANY_OWNER):
        return None
    return lambda ids: visible_ids("track", ids, rules=rules, music_conn=conn)


def _as_ints(ids: Iterable[Any]) -> List[int]:
    out: List[int] = []
    seen: Set[int] = set()
    for raw in ids or ():
        if raw is None or isinstance(raw, bool):
            continue
        try:
            n = int(raw)
        except (TypeError, ValueError):
            continue
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _visible_music_ids(
    conn: Any,
    kind: str,
    wanted: List[int],
    rules: ProfileRules,
    *,
    require_owned: bool,
) -> Set[int]:
    if not rules.music_allowed:
        return set()
    if not wanted:
        return set()

    use_scope = require_owned or (rules.music_scope is not None)
    if not rules.hide_explicit and not use_scope:
        return set(wanted)

    from core.library2.sql_util import owned_sql
    from core.library_scope import library_scope
    from core.subsonic.library import _has_overrides, album_explicit_sql, track_explicit_sql

    overrides = _has_overrides(conn)
    out: Set[int] = set()

    with library_scope(rules.music_scope):
        for i in range(0, len(wanted), BATCH):
            chunk = wanted[i:i + BATCH]
            marks = ",".join("?" * len(chunk))
            if kind == "track":
                clauses = [f"t.id IN ({marks})"]
                if use_scope:
                    clauses.append(owned_sql("track", "t"))
                if rules.hide_explicit:
                    clauses.append(f"NOT {track_explicit_sql('t', 'al', overrides)}")
                sql = (
                    "SELECT t.id FROM lib2_tracks t "
                    "JOIN lib2_albums al ON al.id = t.album_id "
                    f"WHERE {' AND '.join(clauses)}"
                )
            elif kind == "album":
                clauses = [f"al.id IN ({marks})"]
                if use_scope:
                    clauses.append(owned_sql("album", "al"))
                if rules.hide_explicit:
                    clauses.append(f"NOT {album_explicit_sql('al', overrides)}")
                sql = f"SELECT al.id FROM lib2_albums al WHERE {' AND '.join(clauses)}"
            elif kind == "artist":
                clauses = [f"ar.id IN ({marks})"]
                if use_scope:
                    clauses.append(owned_sql("artist", "ar"))
                if rules.hide_explicit:
                    # Keep artists with no albums yet, or at least one non-explicit
                    # album that has either no tracks yet or a non-explicit track.
                    # Hide artists whose entire catalog in the library is explicit.
                    clean_album = f"NOT {album_explicit_sql('al', overrides)}"
                    clean_track = f"NOT {track_explicit_sql('t', 'al', overrides)}"
                    clauses.append(
                        "("
                        "NOT EXISTS (SELECT 1 FROM lib2_albums al0 WHERE al0.primary_artist_id = ar.id) "
                        "OR EXISTS ("
                        "  SELECT 1 FROM lib2_albums al "
                        f"  WHERE al.primary_artist_id = ar.id AND {clean_album} "
                        "  AND ("
                        "    NOT EXISTS (SELECT 1 FROM lib2_tracks t0 WHERE t0.album_id = al.id) "
                        f"    OR EXISTS (SELECT 1 FROM lib2_tracks t WHERE t.album_id = al.id AND {clean_track})"
                        "  )"
                        ")"
                        ")"
                    )
                sql = f"SELECT ar.id FROM lib2_artists ar WHERE {' AND '.join(clauses)}"
            else:
                return set(wanted)
            out.update(int(r[0]) for r in conn.execute(sql, chunk).fetchall())
    return out


def _visible_video_ids(video_db: Any, kind: str, wanted: List[int], rules: ProfileRules) -> Set[int]:
    if not wanted:
        return set()
    cap = rules.video_cap
    if cap is None:
        return set(wanted)

    from api.video.kids import _in_hidden_library, kind_allows, kind_visible

    if kind in ("movie", "show"):
        if not kind_visible(cap, kind):
            return set()
        hidden = _in_hidden_library(video_db, cap, kind, wanted)
        try:
            ratings = video_db.content_ratings_by_id(kind, wanted)
        except Exception:  # noqa: BLE001 - fail closed under a cap
            logger.exception("profile_visibility: rating lookup failed for %s", kind)
            return set()
        return {
            i for i in wanted
            if i not in hidden and kind_allows(cap, kind, ratings.get(i))
        }

    if kind == "episode":
        if not kind_visible(cap, "show"):
            return set()
        ep_to_show: Dict[int, int] = {}
        try:
            from contextlib import closing
            with closing(video_db._get_connection()) as conn:
                for i in range(0, len(wanted), BATCH):
                    chunk = wanted[i:i + BATCH]
                    marks = ",".join("?" * len(chunk))
                    rows = conn.execute(
                        f"SELECT id, show_id FROM episodes WHERE id IN ({marks})",
                        chunk,
                    ).fetchall()
                    for r in rows:
                        if r[1] is not None:
                            ep_to_show[int(r[0])] = int(r[1])
        except Exception:  # noqa: BLE001 - fail closed
            logger.exception("profile_visibility: episode show lookup failed")
            return set()
        allowed_shows = _visible_video_ids(video_db, "show", list(set(ep_to_show.values())), rules)
        return {ep_id for ep_id, show_id in ep_to_show.items() if show_id in allowed_shows}

    return set(wanted)


def visible_ids(
    kind: str,
    ids: Iterable[Any],
    *,
    rules: Optional[ProfileRules] = None,
    music_conn: Any = None,
    video_db: Any = None,
    require_owned: bool = False,
) -> Set[int]:
    """Return the subset of ``ids`` this profile is allowed to see."""
    k = _norm_kind(kind)
    wanted = _as_ints(ids)
    if not wanted:
        return set()
    r = current_rules() if rules is None else rules

    if k in ("track", "album", "artist"):
        if not r.is_music_restricted and not require_owned:
            return set(wanted)
        if not r.music_allowed:
            return set()
        if music_conn is not None:
            return _visible_music_ids(music_conn, k, wanted, r, require_owned=require_owned)
        from contextlib import closing

        from database.music_database import get_database
        # closing, not `with conn`: that only ends a transaction and the
        # connection stayed open, one a call
        with closing(get_database()._get_connection()) as conn:
            return _visible_music_ids(conn, k, wanted, r, require_owned=require_owned)

    if k in ("movie", "show", "episode"):
        if not r.is_video_restricted:
            return set(wanted)
        vdb = video_db
        if vdb is None:
            from api.video import get_video_db
            vdb = get_video_db()
        return _visible_video_ids(vdb, k, wanted, r)

    return set(wanted)


def can_see_item(
    kind: str,
    item_id: Any,
    *,
    rules: Optional[ProfileRules] = None,
    music_conn: Any = None,
    video_db: Any = None,
    require_owned: bool = False,
) -> bool:
    """Single-item check: may this profile see ``item_id`` of ``kind``?"""
    try:
        nid = int(item_id)
    except (TypeError, ValueError):
        return False
    return nid in visible_ids(
        kind, [nid], rules=rules, music_conn=music_conn,
        video_db=video_db, require_owned=require_owned,
    )


_LIB2_TABLES = {"artist": "lib2_artists", "album": "lib2_albums", "track": "lib2_tracks"}


def explicit_hidden(kind: str, ids: Iterable[Any], *, music_conn: Any,
                    rules: Optional[ProfileRules] = None) -> Set[int]:
    """hardening #1: the ids among ``ids`` that the profile's explicit rule
    hides, for routes that name rows by id. only rows that are really there
    (a missing id or a source id like an MBID is the route's own not found),
    and only the explicit rule: the library scope has its own checks, and a
    member may open catalogue rows it doesn't own"""
    import dataclasses
    rules = rules or current_rules()
    table = _LIB2_TABLES.get(kind)
    if not rules.hide_explicit or table is None:
        return set()
    wanted = _as_ints(ids)
    existing: Set[int] = set()
    for i in range(0, len(wanted), 900):
        chunk = wanted[i:i + 900]
        marks = ",".join("?" * len(chunk))
        existing.update(int(r[0]) for r in music_conn.execute(
            f"SELECT id FROM {table} WHERE id IN ({marks})", chunk).fetchall())
    if not existing:
        return set()
    keep = visible_ids(kind, sorted(existing), rules=dataclasses.replace(rules, music_scope=None),
                       music_conn=music_conn)
    return existing - set(keep)


def filter_ids(
    kind: str,
    ids: Iterable[Any],
    *,
    rules: Optional[ProfileRules] = None,
    music_conn: Any = None,
    video_db: Any = None,
    require_owned: bool = False,
) -> List[int]:
    """Preserve order while dropping IDs hidden from this profile."""
    ordered = _as_ints(ids)
    if not ordered:
        return []
    keep = visible_ids(
        kind, ordered, rules=rules, music_conn=music_conn,
        video_db=video_db, require_owned=require_owned,
    )
    return [i for i in ordered if i in keep]


def filter_rows(
    kind: str,
    rows: List[Dict[str, Any]],
    *,
    id_key: str = "id",
    rules: Optional[ProfileRules] = None,
    music_conn: Any = None,
    video_db: Any = None,
    require_owned: bool = False,
) -> List[Dict[str, Any]]:
    """Filter a list of item dicts for the current (or given) profile.

    Rows carrying an integer ID under ``id_key`` are checked in one batched
    query through ``visible_ids``. Rows without a library ID fall back to
    inline ``explicit`` (music) or ``content_rating`` (video) flags.
    """
    if not rows:
        return rows
    k = _norm_kind(kind)
    r = current_rules() if rules is None else rules

    if k in ("track", "album", "artist"):
        if not r.is_music_restricted and not require_owned:
            return rows
        if not r.music_allowed:
            return []
        from core.content_filter import is_explicit

        ids: List[int] = []
        for row in rows:
            if isinstance(row, dict) and row.get(id_key) is not None:
                try:
                    ids.append(int(row[id_key]))
                except (TypeError, ValueError):
                    pass
        keep = visible_ids(
            k, ids, rules=r, music_conn=music_conn, require_owned=require_owned,
        )
        out: List[Dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_id = row.get(id_key)
            if raw_id is not None:
                try:
                    nid = int(raw_id)
                except (TypeError, ValueError):
                    nid = None
                if nid is not None:
                    if nid in keep and not (r.hide_explicit and is_explicit(row.get("explicit"))):
                        out.append(row)
                    continue
            if r.hide_explicit and is_explicit(row.get("explicit")):
                continue
            out.append(row)
        return out

    if k in ("movie", "show", "episode"):
        if not r.is_video_restricted:
            return rows
        from api.video.kids import kind_allows, kind_visible
        cap = r.video_cap
        vkind = "show" if k == "episode" else k
        if not kind_visible(cap, vkind):
            return []
        ids = []
        for row in rows:
            if isinstance(row, dict) and row.get(id_key) is not None:
                try:
                    ids.append(int(row[id_key]))
                except (TypeError, ValueError):
                    pass
        keep = visible_ids(k, ids, rules=r, video_db=video_db)
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_id = row.get(id_key)
            if raw_id is not None:
                try:
                    nid = int(raw_id)
                except (TypeError, ValueError):
                    nid = None
                if nid is not None:
                    if nid in keep:
                        out.append(row)
                    continue
            if kind_allows(cap, vkind, row.get("content_rating")):
                out.append(row)
        return out

    return rows
