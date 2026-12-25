"""ratings and reviews (/api/player/ratings*, /api/player/reviews*,
/api/player/review/<id>*).

your rating is half stars on anything the player plays; songs and albums
keep theirs in the music apps' table so there's one rating whichever app
set it (core/player/ratings.py). a review is your rating plus what you
thought (core/player/reviews.py); replies and emoji reactions on it are the
comments' own.

every route is the caller's own (@self_only), and only for titles the
caller may see: the same rules as comments (api/player.py _may_see_title:
media access, the rating cap and hidden libraries, explicit music). the
guest reads, never writes. a kid (a profile with a rating cap) rates and
reviews with stars only, unless the admin allows words. an admin can take
down any shared review.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterable, List, Optional, Set

from flask import Blueprint, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import self_only
from core.player import notes, ratings, reviews, social
from utils.logging_config import get_logger

logger = get_logger("player_reviews")

bp = Blueprint("player_reviews", __name__)

# what finishing asks to rate. a song is too short to ask about; its album is.
# a youtube video has no Rate button anywhere, so finishing one never asks
PROMPT_KINDS = ("movie", "episode", "album", "audiobook", "podcast_episode")
# what the player's own end screen asks about (at the credits or the end)
END_SCREEN_KINDS = ("movie", "episode")
PROMPTS = "player_rate_prompts"
HOME_DAYS = 30

_prompt_ready: set = set()


def create_blueprint():
    return bp


# ── who and what ─────────────────────────────────────────────────────────

def _db():
    from api.player import player_db
    return player_db()


def _mdb():
    from database.music_database import get_database
    return get_database()


def _me() -> Optional[int]:
    from api.player import _profile
    return _profile()


def _guest(pid: Optional[int]) -> bool:
    from api.player_social import _guest as g
    return g(pid)


def _guest_ids() -> Set[int]:
    try:
        from core.guest import guest_ids
        return set(guest_ids())
    except Exception:  # noqa: BLE001
        return set()


def _capped() -> bool:
    from api.player_social import _capped as c
    return c()


def _is_admin() -> bool:
    from api.player import _is_player_admin
    return _is_player_admin()


def _may_see(item_type: str, item_id: str) -> bool:
    from api.player import _may_see_title
    return _may_see_title(str(item_type), str(item_id))


def _who(pid: Any) -> Dict[str, Any]:
    from api.player import _profiles_by_id
    try:
        return _profiles_by_id().get(int(pid), {"name": "Someone"})
    except (TypeError, ValueError):
        return {"name": "Someone"}


def _notify(profile_id: int, kind: str, title: str, body: str = "", *, image=None, link=None,
            group_key=None, replace=False) -> None:
    from api.player_social import _notify as n
    n(profile_id, kind, title, body, image=image, link=link, group_key=group_key, replace=replace)


def _signed_out():
    return jsonify({"success": False, "error": "signed_out"}), 401


def _bad(e):
    return jsonify({"success": False, "error": "bad_request", "message": str(e)}), 400


def _gone():
    return jsonify({"success": False, "error": "not_found", "message": "Nothing here."}), 404


def _no_guest():
    return jsonify({"success": False, "error": "guest_plays_only",
                    "message": "Guests can watch and listen. Ask for your own profile to do more."}), 403


def _words_allowed() -> bool:
    """a kid's reviews are stars only, unless the admin says otherwise"""
    if not _capped():
        return True
    try:
        return bool(reviews.get_settings(_db())["kids_text"])
    except Exception:  # noqa: BLE001 - can't tell: stars only
        return False


def _can(pid: Optional[int]) -> Dict[str, bool]:
    guest = pid is None or _guest(pid)
    return {"rate": not guest, "review": not guest, "words": (not guest) and _words_allowed(),
            "moderate": (not guest) and _is_admin()}


# ── what a title is called, for lists and Home ───────────────────────────

def _clip(v: Any, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def clean_meta(v: Any) -> Optional[Dict[str, Any]]:
    """what the app knows of a title when it rates it: its name, a line
    under it, its picture and its page. only this server's pages and
    pictures (or a plain https one)"""
    if not isinstance(v, dict):
        return None
    out: Dict[str, Any] = {}
    title = _clip(v.get("title"), 200)
    if title:
        out["title"] = title
    sub = _clip(v.get("subtitle"), 200)
    if sub:
        out["subtitle"] = sub
    art = social._artwork(v.get("artwork"))
    if art:
        out["artwork"] = art
    href = str(v.get("href") or "").strip()
    if href.startswith("/player/") and len(href) <= 300 and "//" not in href:
        out["href"] = href
    return out or None


def describe(item_type: str, item_id: str, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """{title, subtitle, artwork, href} from the library, else from what the
    app sent when it rated it (audiobooks, podcasts and youtube)"""
    out: Dict[str, Any] = {"title": None, "subtitle": None, "artwork": None, "href": None}
    try:
        if item_type in ("movie", "show", "season", "episode"):
            from api.video import get_video_db
            with get_video_db()._get_connection() as conn:
                if item_type == "movie":
                    r = conn.execute("SELECT title, year FROM movies WHERE id = ?", (int(item_id),)).fetchone()
                    if r:
                        out.update(title=r[0], subtitle=str(r[1]) if r[1] else None,
                                   artwork=f"/api/video/poster/movie/{int(item_id)}",
                                   href=f"/player/movies/{int(item_id)}")
                elif item_type == "show":
                    r = conn.execute("SELECT title, year FROM shows WHERE id = ?", (int(item_id),)).fetchone()
                    if r:
                        out.update(title=r[0], subtitle=str(r[1]) if r[1] else None,
                                   artwork=f"/api/video/poster/show/{int(item_id)}",
                                   href=f"/player/tv/{int(item_id)}")
                elif item_type == "season":
                    r = conn.execute("SELECT s.season_number, s.title, sh.id, sh.title FROM seasons s "
                                     "JOIN shows sh ON sh.id = s.show_id WHERE s.id = ?", (int(item_id),)).fetchone()
                    if r:
                        name = r[1] or ("Specials" if r[0] == 0 else f"Season {r[0]}")
                        out.update(title=name, subtitle=r[3], artwork=f"/api/video/poster/show/{int(r[2])}",
                                   href=f"/player/tv/{int(r[2])}?season={int(r[0])}")
                else:
                    r = conn.execute("SELECT e.title, e.season_number, e.episode_number, sh.id, sh.title "
                                     "FROM episodes e JOIN shows sh ON sh.id = e.show_id WHERE e.id = ?",
                                     (int(item_id),)).fetchone()
                    if r:
                        code = f"S{int(r[1])}E{int(r[2])}"
                        out.update(title=r[0] or code, subtitle=f"{r[4]} · {code}",
                                   artwork=f"/api/video/poster/show/{int(r[3])}",
                                   href=f"/player/tv/{int(r[3])}/episode/{int(item_id)}")
        elif item_type in ("album", "track"):
            with _mdb()._get_connection() as conn:
                if item_type == "album":
                    r = conn.execute("SELECT al.title, ar.name FROM lib2_albums al "
                                     "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE al.id = ?",
                                     (int(item_id),)).fetchone()
                    if r:
                        out.update(title=r[0], subtitle=r[1],
                                   artwork=f"/api/library/v2/artwork/album/{int(item_id)}?size=thumb",
                                   href=f"/player/music/album/{int(item_id)}")
                else:
                    r = conn.execute("SELECT t.title, al.title, ar.name, al.id FROM lib2_tracks t "
                                     "JOIN lib2_albums al ON al.id = t.album_id "
                                     "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE t.id = ?",
                                     (int(item_id),)).fetchone()
                    if r:
                        out.update(title=r[0], subtitle=" · ".join(x for x in (r[2], r[1]) if x) or None,
                                   artwork=f"/api/library/v2/artwork/album/{int(r[3])}?size=thumb",
                                   href=f"/player/music/album/{int(r[3])}?track={int(item_id)}")
    except Exception as e:  # noqa: BLE001 - the name only dresses the row
        logger.debug("reviews: couldn't name %s %s: %s", item_type, item_id, e)
    for k, v in (meta or {}).items():
        if not out.get(k) and v:
            out[k] = v
    if item_type == "audiobook" and not out.get("href"):
        out["href"] = f"/player/audiobooks/{item_id}"
    if not out.get("title"):
        out["title"] = "Something you played"
    return out


# what the app called a title it rated (podcasts, youtube, audiobooks)
def _meta_for(kind: str, ident: str) -> Optional[Dict[str, Any]]:
    db = _db()
    _ensure_meta(db)
    with db._get_connection() as conn:
        sql = "SELECT meta_json FROM player_title_meta WHERE item_type = ? AND item_id = ?"
        r = conn.execute(sql, (kind, ident)).fetchone()
    if not r or not r[0]:
        return None
    try:
        got = json.loads(r[0])
        return got if isinstance(got, dict) else None
    except ValueError:
        return None


_meta_ready: set = set()


def _ensure_meta(db) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _meta_ready:
        return
    with db._get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS player_title_meta (
                item_type TEXT NOT NULL,
                item_id TEXT NOT NULL,
                meta_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (item_type, item_id)
            )""")
        conn.commit()
    _meta_ready.add(key)


def _remember_meta(kind: str, ident: str, meta: Optional[Dict[str, Any]]) -> None:
    """a podcast episode or a youtube video isn't in a table this server can
    name it from: keep what the app called it (one row per title)"""
    if not meta or kind in ("movie", "show", "season", "episode", "album", "track"):
        return
    db = _db()
    _ensure_meta(db)
    with db._get_connection() as conn:
        conn.execute("INSERT INTO player_title_meta (item_type, item_id, meta_json, updated_at) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(item_type, item_id) DO UPDATE SET meta_json = excluded.meta_json, "
                     "updated_at = excluded.updated_at", (kind, ident, json.dumps(meta), time.time()))
        conn.commit()


def _dress_title(kind: str, ident: str) -> Dict[str, Any]:
    try:
        meta = _meta_for(kind, ident)
    except Exception:  # noqa: BLE001
        meta = None
    return describe(kind, ident, meta)


# ── friends: people you've sent things to, or watched with ──────────────

def friends_of(pid: int) -> Set[int]:
    out: Set[int] = set()
    db = _db()
    try:
        social.ensure_schema(db)
        with db._get_connection() as conn:
            for (p,) in conn.execute(f"SELECT to_profile FROM {social.SHARES} WHERE from_profile = ? "
                                     f"UNION SELECT from_profile FROM {social.SHARES} WHERE to_profile = ?",
                                     (pid, pid)).fetchall():
                out.add(int(p))
            has_parties = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                                       "AND name = 'player_watch_party_members'").fetchone()
            if has_parties:
                for (p,) in conn.execute(
                        "SELECT DISTINCT b.profile_id FROM player_watch_party_members a "
                        "JOIN player_watch_party_members b ON b.party_id = a.party_id "
                        "WHERE a.profile_id = ? AND b.profile_id != ?", (pid, pid)).fetchall():
                    out.add(int(p))
    except Exception as e:  # noqa: BLE001 - no friends known: newest order
        logger.debug("reviews: friends unreadable for %s: %s", pid, e)
    out.discard(pid)
    return out


# ── ratings ──────────────────────────────────────────────────────────────

def _server(kind: str, ident: str) -> Dict[str, Any]:
    return ratings.summary(_db(), _mdb(), kind, ident, skip=_guest_ids())


@bp.route("/api/player/ratings/<item_type>/<path:item_id>", methods=["GET"])
@device_playback
@self_only
def rating_get(item_type, item_id):
    """your rating of a title, the server's score (average, count, how many
    gave each half star), how many reviews you can read, what you may do"""
    pid = _me()
    if pid is None:
        return _signed_out()
    try:
        kind, ident = ratings.kind_of(item_type, item_id)
    except ratings.RatingError as e:
        return _bad(e)
    if not _may_see(kind, ident):
        return _gone()
    mine = None if _guest(pid) else ratings.get_rating(_db(), _mdb(), pid, kind, ident)
    return jsonify({"success": True, "item_type": kind, "item_id": ident, "rating": mine,
                    "server": _server(kind, ident), "reviews": reviews.counts(_db(), kind, ident, pid),
                    "can": _can(pid)})


@bp.route("/api/player/ratings/<item_type>/<path:item_id>", methods=["PUT"])
@device_playback
@self_only
def rating_put(item_type, item_id):
    """{rating: 0.5-5 in half stars (0 or null clears), meta?: {title,
    subtitle, artwork, href}}: set or change your rating"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    body = request.get_json(silent=True) or {}
    try:
        kind, ident = ratings.kind_of(item_type, item_id)
    except ratings.RatingError as e:
        return _bad(e)
    if not _may_see(kind, ident):
        return _gone()
    if "rating" not in body:
        return _bad("send a rating, 0.5 to 5 (0 clears it)")
    try:
        stars = ratings.set_rating(_db(), _mdb(), pid, kind, ident, body.get("rating"))
    except ratings.RatingError as e:
        return _bad(e)
    _remember_meta(kind, ident, clean_meta(body.get("meta")))
    _after_rating(pid)
    return jsonify({"success": True, "item_type": kind, "item_id": ident, "rating": stars,
                    "server": _server(kind, ident)})


@bp.route("/api/player/ratings/<item_type>/<path:item_id>", methods=["DELETE"])
@device_playback
@self_only
def rating_clear(item_type, item_id):
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    try:
        kind, ident = ratings.kind_of(item_type, item_id)
        if not _may_see(kind, ident):
            return _gone()
        ratings.set_rating(_db(), _mdb(), pid, kind, ident, 0)
    except ratings.RatingError as e:
        return _bad(e)
    _after_rating(pid)
    return jsonify({"success": True, "item_type": kind, "item_id": ident, "rating": None,
                    "server": _server(kind, ident)})


def _after_rating(pid: int) -> None:
    """music taste reads ratings; a fresh one counts today, not in ten minutes"""
    try:
        from core.discovery import favorite_seeds
        favorite_seeds.clear_cache()
    except Exception:  # noqa: BLE001
        logger.debug("reviews: taste cache not cleared", exc_info=True)


@bp.route("/api/player/ratings/lookup", methods=["POST"])
@device_playback
@self_only
def rating_lookup():
    """{item_type, item_ids: [...]}: your ratings and the server's average
    for many titles of one kind (a library's cards, its sort)"""
    pid = _me()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    kind = str(body.get("item_type") or "")
    ids = body.get("item_ids")
    if kind not in ratings.KINDS or not isinstance(ids, list):
        return _bad("send item_type and item_ids")
    ids = [str(i) for i in ids[:5000]]
    try:
        mine = {} if _guest(pid) else ratings.mine(_db(), _mdb(), pid, kind, ids)
        server = ratings.averages(_db(), _mdb(), kind, ids, skip=_guest_ids())
    except ratings.RatingError as e:
        return _bad(e)
    return jsonify({"success": True, "item_type": kind, "mine": mine, "server": server})


@bp.route("/api/player/ratings", methods=["GET"])
@device_playback
@self_only
def ratings_mine():
    """?kind=&sort=recent|rating|lowest&limit=&offset=: everything you've
    rated, each with its name, picture and page, and your review if any"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return jsonify({"success": True, "total": 0, "counts": {}, "ratings": []})
    try:
        limit = int(request.args.get("limit") or 200)
        offset = int(request.args.get("offset") or 0)
    except ValueError:
        return _bad("limit and offset are whole numbers")
    try:
        got = ratings.list_mine(_db(), _mdb(), pid, kind=request.args.get("kind") or None,
                                sort=request.args.get("sort") or "recent", limit=5000)
    except ratings.RatingError as e:
        return _bad(e)
    # only what this profile may still see (a cap added later, a hidden library)
    visible = [r for r in got["ratings"] if _may_see(r["item_type"], r["item_id"])]
    counts: Dict[str, int] = {}
    for r in visible:
        counts[r["item_type"]] = counts.get(r["item_type"], 0) + 1
    page = visible[max(0, offset):max(0, offset) + max(1, min(limit, 500))]
    db = _db()
    for r in page:
        r.update(_dress_title(r["item_type"], r["item_id"]))
        rv = reviews.mine_for(db, pid, r["item_type"], r["item_id"])
        r["review"] = {"id": rv["id"], "body": rv["body"], "spoiler": rv["spoiler"],
                       "shared": rv["shared"]} if rv else None
    return jsonify({"success": True, "total": len(visible), "counts": counts, "ratings": page})


# ── "rate it?" after finishing ───────────────────────────────────────────

def _ensure_prompts(db) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _prompt_ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {PROMPTS} (
                profile_id INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                item_id TEXT NOT NULL,
                asked_at REAL NOT NULL,
                PRIMARY KEY (profile_id, item_type, item_id)
            )""")
        conn.commit()
    _prompt_ready.add(key)


def _finished(pid: int, kind: str, ident: str, at_end: bool = False) -> bool:
    """played through, by the server's own record (an album has none: the
    app says so when its last song ends). at_end: the player's end screen is
    up (the credits or the end) for a movie or episode. the credits' saves
    put finished back to 0 until the very end, so most of it played here is
    enough (a jump straight to the credits isn't)"""
    if kind == "album":
        return True
    try:
        from core.player import progress
        row = progress.get(_db(), pid, kind, ident)
        if not row:
            return False
        if row.get("finished"):
            return True
        if at_end and kind in END_SCREEN_KINDS:
            pos, dur = row.get("position_seconds") or 0, row.get("duration_seconds") or 0
            return bool(dur) and pos >= dur * 0.5
        return False
    except Exception:  # noqa: BLE001 - can't tell: don't ask
        return False


@bp.route("/api/player/ratings/prompt", methods=["POST"])
@device_playback
@self_only
def rating_prompt():
    """{item_type, item_id, meta?, at_end?}: something just finished; should
    the app ask "rate it?" (once per title, only when it was played through,
    never when it's rated already or the person turned the question off).
    at_end: the player's end screen asks, at the credits or the end"""
    pid = _me()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    kind, ident = str(body.get("item_type") or ""), str(body.get("item_id") or "").strip()
    no = jsonify({"success": True, "ask": False})
    if _guest(pid) or kind not in PROMPT_KINDS or not ident:
        return no
    if not social.get_prefs(_db(), pid).get("rate_prompt", True):
        return no
    if not _may_see(kind, ident):
        return no
    try:
        if ratings.get_rating(_db(), _mdb(), pid, kind, ident):
            return no
    except ratings.RatingError:
        return no
    if not _finished(pid, kind, ident, bool(body.get("at_end"))):
        return no
    db = _db()
    _ensure_prompts(db)
    with db._get_connection() as conn:
        cur = conn.execute(f"INSERT OR IGNORE INTO {PROMPTS} (profile_id, item_type, item_id, asked_at) "
                           "VALUES (?, ?, ?, ?)", (pid, kind, ident, time.time()))
        conn.commit()
        if cur.rowcount == 0:
            return no
    meta = clean_meta(body.get("meta"))
    _remember_meta(kind, ident, meta)
    title = describe(kind, ident, meta)
    return jsonify({"success": True, "ask": True, "item_type": kind, "item_id": ident, **title})


# ── reviews ──────────────────────────────────────────────────────────────

def _dress_reviews(rows: Iterable[Optional[Dict[str, Any]]], kind: str, ident: str) -> None:
    """each review: who wrote it, their stars now, reactions on it and its replies"""
    rows = [r for r in rows if r]
    if not rows:
        return
    who_ids = {int(r["profile_id"]) for r in rows}
    stars: Dict[int, Optional[float]] = {}
    for p in who_ids:
        try:
            stars[p] = ratings.get_rating(_db(), _mdb(), p, kind, ident)
        except ratings.RatingError:
            stars[p] = None
    viewer = _me()
    note_rows = [{"id": r["note_id"], "at": None} for r in rows]
    for r in rows:
        note_rows += r["replies"] if "replies" in r else []
    social.with_reactions(_db(), viewer or 0, note_rows)
    by_note = {n["id"]: n for n in note_rows}
    for r in rows:
        r["profile"] = _who(r["profile_id"])
        r["rating"] = stars.get(int(r["profile_id"]))
        n = by_note.get(r["note_id"], {})
        r["reactions"], r["my_reactions"] = n.get("reactions", {}), n.get("my_reactions", [])
        for rep in r.get("replies", []):
            rep["profile"] = _who(rep["profile_id"])


@bp.route("/api/player/reviews/<item_type>/<path:item_id>", methods=["GET"])
@device_playback
@self_only
def reviews_list(item_type, item_id):
    """?sort=newest|helpful|friends: a title's reviews you may read. yours
    comes apart as ``mine``; the server's score and what you may do come along"""
    pid = _me()
    if pid is None:
        return _signed_out()
    try:
        kind, ident = ratings.kind_of(item_type, item_id)
    except ratings.RatingError as e:
        return _bad(e)
    if not _may_see(kind, ident):
        return _gone()
    sort = request.args.get("sort") or "newest"
    viewer = -1 if _guest(pid) else pid
    try:
        got = reviews.list_for(_db(), viewer, kind, ident, sort=sort,
                               friends=friends_of(pid) if sort == "friends" and viewer > 0 else ())
    except (reviews.ReviewError, notes.NoteError) as e:
        return _bad(e)
    _dress_reviews([got["mine"], *got["reviews"]], kind, ident)
    mine = None if viewer < 0 else ratings.get_rating(_db(), _mdb(), pid, kind, ident)
    return jsonify({"success": True, **got, "rating": mine, "server": _server(kind, ident),
                    "can": _can(pid), "sort": sort})


@bp.route("/api/player/reviews/<item_type>/<path:item_id>", methods=["PUT"])
@device_playback
@self_only
def review_put(item_type, item_id):
    """{rating?, body?, spoiler?, shared?, meta?}: write your review of a
    title, or change it. a new one needs a rating (send one, or have one)"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    body = request.get_json(silent=True) or {}
    try:
        kind, ident = ratings.kind_of(item_type, item_id)
    except ratings.RatingError as e:
        return _bad(e)
    if not _may_see(kind, ident):
        return _gone()
    db, mdb = _db(), _mdb()
    try:
        if "rating" in body:
            half = ratings.to_half(body.get("rating"))
            if half == 0:
                return _bad("a review needs a rating")
        elif not ratings.get_rating(db, mdb, pid, kind, ident) and not reviews.mine_for(db, pid, kind, ident):
            return _bad("a review needs a rating")
        words = _words_allowed()
        text = body.get("body")
        if not words and isinstance(text, str) and text.strip():
            return jsonify({"success": False, "error": "stars_only",
                            "message": "Reviews on this profile are stars only."}), 403
        if "rating" in body:
            ratings.set_rating(db, mdb, pid, kind, ident, body.get("rating"))
        review = reviews.write(db, pid, kind, ident, body=text, spoiler=body.get("spoiler"),
                               shared=body.get("shared"), words_allowed=words)
    except (ratings.RatingError, reviews.ReviewError, notes.NoteError) as e:
        return _bad(e)
    meta = clean_meta(body.get("meta"))
    _remember_meta(kind, ident, meta)
    _after_rating(pid)
    review["replies"] = []
    _dress_reviews([review], kind, ident)
    if review.get("created") and review["shared"]:
        _tell_senders(pid, kind, ident, review, meta)
    return jsonify({"success": True, "review": review, "rating": review["rating"],
                    "server": _server(kind, ident)})


def _tell_senders(pid: int, kind: str, ident: str, review: Dict[str, Any],
                  meta: Optional[Dict[str, Any]]) -> None:
    """whoever sent this person the title hears they reviewed it"""
    try:
        db = _db()
        social.ensure_schema(db)
        with db._get_connection() as conn:
            senders = [int(r[0]) for r in conn.execute(
                f"SELECT DISTINCT from_profile FROM {social.SHARES} WHERE to_profile = ? AND item_type = ? "
                "AND item_id = ? AND hidden = 0", (pid, kind, ident)).fetchall()]
        if not senders:
            return
        title = describe(kind, ident, meta)
        me = _who(pid).get("name") or "Someone"
        stars = review.get("rating")
        line = f"{_stars_text(stars)} " if stars else ""
        for s in senders:
            if s == pid:
                continue
            _notify(s, "review_of_share", f"{me} reviewed {title['title']}",
                    (line + _short(review.get("body"), 160)).strip() if not review.get("spoiler")
                    else (line + "Has spoilers.").strip(),
                    image=title.get("artwork"), link=_link(kind, ident, title, review["id"]),
                    group_key=f"review-share:{review['id']}:{s}")
    except Exception:  # noqa: BLE001 - the review stands without the notification
        logger.exception("reviews: couldn't tell the senders of %s %s", kind, ident)


def _stars_text(stars: Optional[float]) -> str:
    if not stars:
        return ""
    full = int(stars)
    return "★" * full + ("½" if stars - full >= 0.5 else "")


def _short(v: Any, n: int) -> str:
    s = " ".join(str(v or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _link(kind: str, ident: str, title: Optional[Dict[str, Any]] = None, review_id: Any = None) -> str:
    href = (title or {}).get("href") or describe(kind, ident).get("href") or "/player"
    if review_id is not None:
        href += ("&" if "?" in href else "?") + f"review={int(review_id)}"
    return href


def _review_for_me(review_id) -> Optional[Dict[str, Any]]:
    """a review the caller may read: theirs, or a shared one on a title they may see"""
    pid = _me()
    r = reviews.get(_db(), review_id, pid)
    if not r or pid is None:
        return None
    if not r["mine"] and not r["shared"]:
        return None
    if not _may_see(r["item_type"], r["item_id"]):
        return None
    return r


@bp.route("/api/player/review/<int:review_id>", methods=["GET"])
@device_playback
@self_only
def review_get(review_id):
    """one review, with its replies (a notification opens this)"""
    pid = _me()
    if pid is None:
        return _signed_out()
    r = _review_for_me(review_id)
    if r is None:
        return _gone()
    got = reviews.list_for(_db(), pid, r["item_type"], r["item_id"])
    one = got["mine"] if got["mine"] and got["mine"]["id"] == r["id"] else next(
        (x for x in got["reviews"] if x["id"] == r["id"]), None)
    if one is None:
        return _gone()
    _dress_reviews([one], r["item_type"], r["item_id"])
    one.update({"title": _dress_title(r["item_type"], r["item_id"])})
    return jsonify({"success": True, "review": one, "can": _can(pid)})


@bp.route("/api/player/review/<int:review_id>", methods=["DELETE"])
@device_playback
@self_only
def review_delete(review_id):
    """your own review; an admin can take down anyone's shared one. your
    rating stays"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    admin = _is_admin()
    r = reviews.get(_db(), review_id, pid)
    if r is None or (not r["mine"] and not (admin and r["shared"])):
        return _gone()
    gone = reviews.remove(_db(), pid, review_id, moderator=admin)
    if not gone:
        return _gone()
    if int(gone["profile_id"]) != pid:
        logger.info("reviews: admin profile %s took down review %s by profile %s on %s %s",
                    pid, gone["id"], gone["profile_id"], gone["item_type"], gone["item_id"])
    return jsonify({"success": True})


@bp.route("/api/player/review/<int:review_id>/helpful", methods=["POST"])
@device_playback
@self_only
def review_helpful(review_id):
    """found it helpful, or take that back. not your own"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    if _review_for_me(review_id) is None:
        return _gone()
    try:
        got = reviews.toggle_helpful(_db(), pid, review_id)
    except reviews.ReviewError as e:
        return _bad(e)
    if got is None:
        return _gone()
    r = got["review"]
    if got["added"]:
        title = _dress_title(r["item_type"], r["item_id"])
        me = _who(pid).get("name") or "Someone"
        _notify(int(r["profile_id"]), "review_reply", f"{me} found your review of {title['title']} helpful",
                _short(r["body"], 120) if not r["spoiler"] else "",
                image=title.get("artwork"), link=_link(r["item_type"], r["item_id"], title, r["id"]),
                group_key=f"review-helpful:{r['id']}:{pid}", replace=True)
    return jsonify({"success": True, "helpful": got["helpful"], "my_helpful": got["mine"]})


@bp.route("/api/player/review/<int:review_id>/replies", methods=["POST"])
@device_playback
@self_only
def review_reply(review_id):
    """{body}: reply to a review (one level). delete one with DELETE
    /api/player/note/<id>, react to one with POST /api/player/note/<id>/react"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    r = _review_for_me(review_id)
    if r is None:
        return _gone()
    if not _words_allowed():
        return jsonify({"success": False, "error": "stars_only",
                        "message": "Replies are off on this profile."}), 403
    if reviews.replies_today(_db(), pid) >= reviews.REPLIES_PER_DAY:
        return _bad("that's a lot of replies for one day. try again tomorrow")
    text = (request.get_json(silent=True) or {}).get("body")
    try:
        note = notes.add(_db(), pid, r["item_type"], r["item_id"], text, parent_id=r["note_id"])
    except notes.NoteError as e:
        return _bad(e)
    notify_review_reply(r, note, pid)
    note.update({"reactions": {}, "my_reactions": [], "profile": _who(pid)})
    return jsonify({"success": True, "reply": note})


@bp.route("/api/player/review/<int:review_id>/react", methods=["POST"])
@device_playback
@self_only
def review_react(review_id):
    """{emoji}: add or take back a reaction on a review (the set from
    GET /api/player/social)"""
    pid = _me()
    if pid is None:
        return _signed_out()
    if _guest(pid):
        return _no_guest()
    r = _review_for_me(review_id)
    if r is None:
        return _gone()
    try:
        got = social.toggle_note_reaction(_db(), pid, r["note_id"], (request.get_json(silent=True) or {}).get("emoji"))
    except social.SocialError as e:
        return _bad(e)
    if got is None:
        return _gone()
    if got["added"] and int(r["profile_id"]) != pid:
        notify_review_reaction(r, pid, got["emoji"])
    return jsonify({"success": True, "reactions": got["counts"], "my_reactions": got["mine"]})


def notify_review_reply(r: Dict[str, Any], note: Dict[str, Any], pid: int) -> None:
    """the review's author hears of a reply (not their own)"""
    if int(r["profile_id"]) == int(pid):
        return
    title = _dress_title(r["item_type"], r["item_id"])
    me = _who(pid).get("name") or "Someone"
    _notify(int(r["profile_id"]), "review_reply", f"{me} replied to your review of {title['title']}",
            _short(note.get("body"), 200), image=title.get("artwork"),
            link=_link(r["item_type"], r["item_id"], title, r["id"]), group_key=f"review-reply:{note['id']}")


def notify_review_reaction(r: Dict[str, Any], pid: int, emoji: str) -> None:
    title = _dress_title(r["item_type"], r["item_id"])
    me = _who(pid).get("name") or "Someone"
    char = dict((x[0], x[2]) for x in social.REACTIONS).get(emoji, "")
    _notify(int(r["profile_id"]), "review_reply", f"{me} reacted {char} to your review of {title['title']}",
            "", image=title.get("artwork"), link=_link(r["item_type"], r["item_id"], title, r["id"]),
            group_key=f"review-react:{r['id']}:{pid}", replace=True)


def review_by_note(note_id: Any) -> Optional[Dict[str, Any]]:
    """the review whose words are this note, if it is one"""
    db = _db()
    reviews.ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(f"SELECT id FROM {reviews.TABLE} WHERE note_id = ?", (int(note_id),)).fetchone()
    return reviews.get(db, row[0]) if row else None


# ── Home: reviewed on your server ────────────────────────────────────────

@bp.route("/api/player/reviews/recent", methods=["GET"])
@device_playback
@self_only
def reviews_recent():
    """the newest shared reviews by other people, one per title, of titles
    you may see, the last month. Home's quiet "Reviewed on your server" row
    (empty: the row isn't drawn)"""
    pid = _me()
    if pid is None:
        return _signed_out()
    try:
        limit = max(1, min(int(request.args.get("limit") or 20), 40))
    except ValueError:
        return _bad("limit is a whole number")
    rows = reviews.recent_shared(_db(), limit=200, exclude_profile=pid,
                                 since=time.time() - HOME_DAYS * 86400)
    guests = _guest_ids()
    out: List[Dict[str, Any]] = []
    seen: Set[tuple] = set()
    for r in rows:
        key = (r["item_type"], r["item_id"])
        if key in seen or int(r["profile_id"]) in guests:
            continue
        if not _may_see(r["item_type"], r["item_id"]):
            continue
        seen.add(key)
        r["profile"] = _who(r["profile_id"])
        try:
            r["rating"] = ratings.get_rating(_db(), _mdb(), r["profile_id"], r["item_type"], r["item_id"])
        except ratings.RatingError:
            r["rating"] = None
        r["title"] = _dress_title(r["item_type"], r["item_id"])
        r["body"] = "" if r["spoiler"] else _short(r["body"], 240)
        out.append(r)
        if len(out) >= limit:
            break
    return jsonify({"success": True, "reviews": out})


# ── the admin's switch ───────────────────────────────────────────────────

@bp.route("/api/player/reviews/settings", methods=["GET"])
@device_playback
@self_only
def review_settings_get():
    return jsonify({"success": True, "settings": reviews.get_settings(_db()), "admin": _is_admin()})


@bp.route("/api/player/reviews/settings", methods=["PUT"])
@device_playback
@self_only
def review_settings_put():
    """{kids_text: bool}: whether profiles with a rating cap write words in
    their reviews and replies (off: stars only). admins only"""
    if _me() is None:
        return _signed_out()
    if not _is_admin():
        return jsonify({"success": False, "error": "admin_only", "message": "Only an admin can change this."}), 403
    try:
        got = reviews.put_settings(_db(), request.get_json(silent=True))
    except reviews.ReviewError as e:
        return _bad(e)
    return jsonify({"success": True, "settings": got})
