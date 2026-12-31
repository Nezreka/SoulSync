"""kids profiles on the video side: the route-level helpers.

the rules live in core/content_filter.py. this is the glue that looks up a
title's rating (library row first, the tmdb detail for anything we don't
own) and answers "may this profile see / play it".

every helper takes the cap up front and does nothing when it is None, so an
admin or unrestricted profile never pays for an extra query.
"""

from __future__ import annotations

from flask import jsonify

from core.content_filter import current_restrictions, strictest, title_allowed
from utils.logging_config import get_logger

logger = get_logger("video_api.kids")


_SAME = object()


class VideoCap:
    """what a profile may see on the video side, per kind (#2166): a rating
    cap age for movies, one for shows and one for anime (None = no cap), and
    the kinds it can't see at all (movies.access / tv.access /
    anime.access off). anime left out follows shows, age and block alike.
    every helper here takes one of these or the old plain int cap (one age
    for every kind).

    ``hidden``: the libraries an admin hid from this profile in the player
    (core/player/libraries.py). a title in one of them is not this
    profile's to see or play, whatever its rating."""

    __slots__ = ("movie", "show", "anime", "blocked", "hidden")

    def __init__(self, movie=None, show=None, blocked=(), hidden=(), anime=_SAME):
        blocked = frozenset(blocked)
        if anime is _SAME:
            anime = show
            if "show" in blocked:
                blocked = blocked | {"anime"}
        self.movie, self.show, self.anime, self.blocked = movie, show, anime, blocked
        self.hidden = frozenset(int(x) for x in hidden)

    def __repr__(self):  # pragma: no cover - debugging
        return "VideoCap(movie=%r, show=%r, anime=%r, blocked=%r, hidden=%r)" % (
            self.movie, self.show, self.anime, sorted(self.blocked), sorted(self.hidden))

    def __eq__(self, other):
        return isinstance(other, VideoCap) and (self.movie, self.show, self.anime, self.blocked, self.hidden) == (
            other.movie, other.show, other.anime, other.blocked, other.hidden)

    __hash__ = None

    def age(self, kind):
        """the cap age for a kind ('movie' | 'show' | 'anime')"""
        k = _cap_kind(kind)
        return self.movie if k == "movie" else self.anime if k == "anime" else self.show

    def sees(self, kind) -> bool:
        k = _cap_kind(kind)
        return k is not None and k not in self.blocked

    def allows(self, kind, rating) -> bool:
        k = _cap_kind(kind)
        if k is None or k in self.blocked:
            return False
        return title_allowed(rating, self.age(k))


def kind_allows(cap, kind, rating) -> bool:
    """may a title of this kind and rating be shown under ``cap`` (a VideoCap,
    an int age, or None)."""
    if cap is None:
        return True
    if isinstance(cap, VideoCap):
        return cap.allows(kind, rating)
    return title_allowed(rating, cap)


def hidden_libraries(cap) -> frozenset:
    """the library ids hidden under ``cap`` (empty for none)"""
    return cap.hidden if isinstance(cap, VideoCap) else frozenset()


def _in_hidden_library(db, cap, k, ids) -> set:
    """the library title ids of kind ``k`` that sit in a library hidden
    under ``cap``. empty when nothing is hidden (no query). a lookup that
    fails hides them all: can't vouch, so no."""
    hidden = hidden_libraries(cap)
    ids = [i for i in ids if i is not None]
    if not hidden or not ids:
        return set()
    try:
        from core.player.libraries import library_ids_for
        from database.player_database import get_player_database
        where = library_ids_for(db, get_player_database(), k, ids)
    except Exception:  # noqa: BLE001
        logger.exception("hidden libraries: lookup failed for %s", k)
        return {int(i) for i in ids}
    return {int(i) for i in ids if where.get(int(i)) in hidden}


def kind_visible(cap, kind) -> bool:
    """is this kind of title visible at all under ``cap`` (ratings aside)?"""
    return not isinstance(cap, VideoCap) or cap.sees(kind)


def splits_anime(cap) -> bool:
    """does ``cap`` hold anime apart from shows (its own switch or its own
    age)? only then is a show worth asking the anime rule about."""
    return isinstance(cap, VideoCap) and (
        cap.anime != cap.show or ("anime" in cap.blocked) != ("show" in cap.blocked))


def anime_refs(db, cap, *, show_ids=(), tmdb_ids=()) -> dict:
    """which of these shows are on the anime side, {'ids', 'tmdb_ids'}, by
    the anime rule (db.anime_side_refs), asked only when ``cap`` tells anime
    apart. a show the rule can't place stays a show, held to tv's rows; a
    lookup that fails places none."""
    out = {"ids": set(), "tmdb_ids": set()}
    show_ids = [i for i in show_ids if i is not None]
    tmdb_ids = [t for t in tmdb_ids if t is not None]
    if not splits_anime(cap) or not (show_ids or tmdb_ids):
        return out
    try:
        refs = db.anime_side_refs(show_ids=show_ids, tmdb_ids=tmdb_ids)
    except Exception:  # noqa: BLE001 - tv's rows, the closed answer
        logger.exception("kids: anime lookup failed")
        return out
    return {"ids": set(refs.get("ids") or ()), "tmdb_ids": set(refs.get("tmdb_ids") or ())}


def title_cap_kind(db, cap, kind, *, library_id=None, tmdb_id=None):
    """the kind ``cap`` holds one title to: a show on the anime side is
    'anime' (asked by its library id or its tmdb id), anything else as named.
    no lookup unless the cap tells anime apart."""
    ck = _cap_kind(kind)
    if ck != "show" or not splits_anime(cap):
        return ck
    refs = anime_refs(db, cap, show_ids=() if library_id is None else [library_id],
                      tmdb_ids=() if tmdb_id is None else [tmdb_id])
    try:
        anime = ((library_id is not None and int(library_id) in refs["ids"])
                 or (tmdb_id is not None and int(tmdb_id) in refs["tmdb_ids"]))
    except (TypeError, ValueError):
        anime = False
    return "anime" if anime else "show"


def counts_seen(counts, cap, in_total):
    """a list's counts for a profile that can't see anime: no ``anime`` /
    ``anime_episode`` (so no Anime tab and no anime badge) and a ``total``
    without the anime part (``in_total``: the key that part is counted
    under). anything else is returned as it is."""
    if not isinstance(counts, dict) or "anime" not in counts or kind_visible(cap, "anime"):
        return counts
    out = dict(counts)
    part = out.get(in_total) or 0
    out.pop("anime", None)
    out.pop("anime_episode", None)
    if isinstance(out.get("total"), int):
        out["total"] = max(0, out["total"] - int(part))
    return out


def counts_on_sides(counts, cap, sides, in_total=()):
    """a list's counts for a profile that can't see a whole side: each key
    whose side (``sides``: key -> 'movie' | 'show') is off reads 0, and the
    keys in ``in_total`` leave the total with it, so the main badges follow
    movies and tv access the way the anime badge follows anime's. anime has
    its own keys (counts_seen)."""
    if not isinstance(counts, dict) or not isinstance(cap, VideoCap):
        return counts
    off = [k for k, side in sides.items() if k in counts and not kind_visible(cap, side)]
    if not off:
        return counts
    out = dict(counts)
    for k in off:
        if k in in_total and isinstance(out.get("total"), int):
            out["total"] = max(0, out["total"] - int(out.get(k) or 0))
        out[k] = 0
    return out


def cap_from_perms(perms, *, is_admin=False):
    """a VideoCap for an effective permissions map, None when nothing is
    restricted. a map that couldn't be built sees nothing."""
    from core.content_filter import cap_age
    from core.permissions import FOLLOW
    if is_admin:
        return None
    if not isinstance(perms, dict):
        return VideoCap(0, 0, ("movie", "show", "anime"))

    def _age(v):
        return None if v in (None, "any") else cap_age(v)

    def _rating(row):
        v = perms.get(row, FOLLOW)
        return movie_rating if v == FOLLOW else v

    movie_rating = perms.get("movies.max_rating", "any")
    # a map from before the anime rows reads anime as shows
    anime_row = "anime" if "anime.access" in perms else "tv"
    blocked = tuple(k for k, row in (("movie", "movies"), ("show", "tv"), ("anime", anime_row))
                    if not perms.get("%s.access" % row))
    movie, show, anime = _age(movie_rating), _age(_rating("tv.max_rating")), _age(_rating("%s.max_rating" % anime_row))
    if movie is None and show is None and anime is None and not blocked:
        return None
    return VideoCap(movie, show, blocked, anime=anime)


def video_cap():
    """the current profile's video cap (a VideoCap), None when it has none.

    read from the effective permissions (g.perms) when web_server put them
    there: per-kind access and a rating per kind (tv follows the movie one
    unless it has its own). a request without them (tests, edge callers)
    reads the old profile column through content_filter, one age for both."""
    from flask import g, has_request_context
    if not has_request_context():
        return None
    if hasattr(g, "_video_cap"):
        return g._video_cap
    from .access import ctx, stamped
    if stamped():
        c = ctx()
        cap = cap_from_perms(c.get("perms"), is_admin=bool(c.get("is_admin")))
    else:
        age = current_restrictions().get("cap")
        c = ctx()
        perms = c.get("perms") if isinstance(c.get("perms"), dict) else {}
        blocked = tuple(k for k, row in (("movie", "movies"), ("show", "tv"))
                        if not c.get("is_admin") and not perms.get("%s.access" % row))
        cap = None if (age is None and not blocked) else VideoCap(age, age, blocked)
    cap = _with_hidden_libraries(cap, c)
    g._video_cap = cap
    return cap


def _with_hidden_libraries(cap, c):
    """``cap`` with the libraries hidden from this profile in the player.
    an admin sees every library. a read that fails is said out loud and
    hides nothing: a broken player.db must not lock a household out of its
    video library (the rating cap, which is the safety gate, is untouched)."""
    if c.get("is_admin") or c.get("profile_id") is None:
        return cap
    try:
        from core.player.libraries import hidden_for
        from database.player_database import get_player_database
        hidden = hidden_for(get_player_database(), c.get("profile_id"))
    except Exception:  # noqa: BLE001
        logger.exception("hidden libraries: couldn't read them for profile %s", c.get("profile_id"))
        return cap
    if not hidden:
        return cap
    if isinstance(cap, VideoCap):
        return VideoCap(cap.movie, cap.show, cap.blocked, hidden, anime=cap.anime)
    # an old plain int cap is one age for every kind
    return VideoCap(cap, cap, (), hidden)


def feed_cap(profile):
    """(cap, sees the video side) for a profile row off-request (the tokened
    calendar feed). its effective permissions, under the policy; a map that
    can't be built sees nothing."""
    from core.permissions import is_admin_row
    if is_admin_row(profile):
        return None, True
    try:
        from core.video.quality_access import effective_for_row
        perms = effective_for_row(profile)
    except Exception:  # noqa: BLE001 - can't vouch for the profile: nothing
        logger.warning("calendar feed: no permissions for profile %s", (profile or {}).get("id"))
        return VideoCap(0, 0, ("movie", "show", "anime")), False
    cap = cap_from_perms(perms)
    sees = bool(perms.get("movies.access")) or bool(perms.get("tv.access")) or bool(perms.get("anime.access"))
    return cap, sees


def restricted_response(kind=None):
    """403 for a title this profile can't have: the calm "not part of your
    profile" when its whole kind is off, else the kids "restricted"."""
    cap = video_cap()
    if kind is not None and isinstance(cap, VideoCap) and not cap.sees(kind):
        from .access import kind_refusal
        return kind_refusal(kind)
    return jsonify({"success": False, "error": "restricted", "restricted": True}), 403


def _kind(k):
    """the kind a title is stored as: 'movie' | 'show' (an anime show is a
    show in the database), else None. what the rating lookups take."""
    k = str(k or "").lower()
    if k in ("movie", "movies", "m"):
        return "movie"
    if k in ("anime", "show", "shows", "tv", "t", "episode"):
        return "show"
    return None


def _cap_kind(k):
    """the kind a cap holds a title to: 'movie' | 'show' | 'anime', else None.
    an anime title has its own access and age; its lookups stay 'show'."""
    if str(k or "").lower() == "anime":
        return "anime"
    return _kind(k)


def library_title_allowed(db, kind, library_id, cap) -> bool:
    if cap is None:
        return True
    k = _kind(kind)
    if not k:
        return False
    ck = title_cap_kind(db, cap, kind, library_id=library_id)
    if not kind_visible(cap, ck):
        return False
    if _in_hidden_library(db, cap, k, [library_id]):
        return False
    try:
        rating = db.content_ratings_by_id(k, [library_id]).get(int(library_id))
    except Exception:  # noqa: BLE001 - can't vouch, so no
        logger.exception("kids: rating lookup failed for %s %s", kind, library_id)
        return False
    return kind_allows(cap, ck, rating)


def tmdb_title_rating(db, kind, tmdb_id):
    """the rating for a tmdb title: the library's (strictest across servers),
    else the certification on the tmdb detail. None when neither knows."""
    k = _kind(kind)
    if not k:
        return None
    try:
        rows = db.content_ratings_by_tmdb(k, [tmdb_id]).get(int(tmdb_id)) or []
    except Exception:  # noqa: BLE001
        logger.exception("kids: library rating lookup failed for %s %s", kind, tmdb_id)
        rows = []
    known = strictest(rows)
    if known is not None:
        return known
    try:
        from core.video.enrichment.engine import get_video_enrichment_engine
        d = get_video_enrichment_engine().tmdb_detail(k, int(tmdb_id)) or {}
    except Exception:  # noqa: BLE001 - no detail, no rating, blocked under a cap
        logger.debug("kids: tmdb detail lookup failed for %s %s", kind, tmdb_id, exc_info=True)
        return None
    return d.get("content_rating")


def tmdb_title_allowed(db, kind, tmdb_id, cap) -> bool:
    if cap is None:
        return True
    if _kind(kind) is None:
        return False
    ck = title_cap_kind(db, cap, kind, tmdb_id=tmdb_id)
    if not kind_visible(cap, ck):
        return False
    if isinstance(cap, VideoCap) and cap.age(ck) is None:
        return True        # this kind has no rating cap: no lookup needed
    return kind_allows(cap, ck, tmdb_title_rating(db, kind, tmdb_id))


def _needs_rating(cap, k) -> bool:
    """does a title of kind k need its rating looked up under this cap?"""
    if isinstance(cap, VideoCap):
        return k not in cap.blocked and cap.age(k) is not None
    return cap is not None


def rating_capped(cap, kind) -> bool:
    """is this kind held to a rating cap (its titles need a rating lookup)?"""
    k = _cap_kind(kind)
    return k is not None and _needs_rating(cap, k)


def rating_allowed(cap, kind, rating) -> bool:
    """a title whose rating the caller already has (a detail payload)."""
    return kind_allows(cap, kind, rating)


def filter_tmdb_items(db, items, cap, kind_key="kind", id_key="tmdb_id"):
    """drop tmdb-keyed cards over the cap. library ratings only (one query per
    kind), no tmdb round trip per card: a card we can't rate is dropped.
    non-title cards (people, studios) pass. a show card is held to the anime
    rows when it is anime: by its own ``anime`` mark when the engine stamped
    one (the Search group's and Discover row's rule), else by the anime rule
    on its tmdb id, one query for the page."""
    if cap is None or not items:
        return items
    split = splits_anime(cap)
    loose = [it.get(id_key) for it in items
             if split and isinstance(it, dict) and _cap_kind(it.get(kind_key)) == "show"
             and not isinstance(it.get("anime"), bool) and it.get(id_key) is not None]
    anime = anime_refs(db, cap, tmdb_ids=loose)["tmdb_ids"]

    def _item_kind(it):
        ck = _cap_kind(it.get(kind_key))
        if ck != "show" or not split:
            return ck
        if isinstance(it.get("anime"), bool):
            return "anime" if it["anime"] else "show"
        try:
            return "anime" if int(it.get(id_key)) in anime else "show"
        except (TypeError, ValueError):
            return "show"

    kinds = [_item_kind(it) if isinstance(it, dict) else None for it in items]
    want: dict = {"movie": set(), "show": set()}
    for it, ck in zip(items, kinds, strict=True):
        if ck and it.get(id_key) is not None and _needs_rating(cap, ck):
            want[_kind(ck)].add(it.get(id_key))
    ratings = {}
    for k, ids in want.items():
        if ids:
            try:
                ratings[k] = db.content_ratings_by_tmdb(k, ids)
            except Exception:  # noqa: BLE001
                logger.exception("kids: rating lookup failed")
                ratings[k] = {}
    out = []
    for it, ck in zip(items, kinds, strict=True):
        if not isinstance(it, dict):
            continue
        raw_kind = str(it.get(kind_key) or "").lower()
        k = _kind(raw_kind)
        if k is None and raw_kind in ("person", "studio", "collection", "company", "channel"):
            out.append(it)
            continue
        if k is None:
            # not a movie or a show (a youtube video): no rating to hold it
            # to, so only a rating cap leaves it out (kids fail closed)
            if isinstance(cap, VideoCap) and cap.movie is None and cap.show is None:
                out.append(it)
            continue
        if not kind_visible(cap, ck):
            continue
        if not _needs_rating(cap, ck):
            out.append(it)
            continue
        try:
            rows = ratings.get(k, {}).get(int(it.get(id_key))) or []
        except (TypeError, ValueError):
            rows = []
        if kind_allows(cap, ck, strictest(rows)):
            out.append(it)
    return out


def filter_library_items(db, items, cap, kind, id_key="id"):
    """drop library-keyed rows (one kind) over the cap, one query. show rows
    on the anime side are held to the anime rows (the anime rule on their
    show ids, one more query, only when the cap tells anime apart)."""
    if cap is None or not items:
        return items
    k, ck = _kind(kind), _cap_kind(kind)
    if k is None:
        return []
    ids = [it.get(id_key) for it in items if isinstance(it, dict) and it.get(id_key) is not None]
    anime = anime_refs(db, cap, show_ids=ids)["ids"] if ck == "show" else set()
    kinds = (ck, "anime") if anime else (ck,)
    if not any(kind_visible(cap, x) for x in kinds):
        return []
    rated = any(_needs_rating(cap, x) for x in kinds)
    if not rated and not hidden_libraries(cap) and all(kind_visible(cap, x) for x in kinds):
        return items
    gone = _in_hidden_library(db, cap, k, ids)
    ratings = {}
    if rated:
        try:
            ratings = db.content_ratings_by_id(k, ids) if k else {}
        except Exception:  # noqa: BLE001
            logger.exception("kids: rating lookup failed")
    out = []
    for it in items:
        try:
            rid = int(it.get(id_key))
        except (TypeError, ValueError):
            continue
        if rid in gone:
            continue
        x = "anime" if rid in anime else ck
        if not kind_visible(cap, x):
            continue
        if not _needs_rating(cap, x) or kind_allows(cap, x, ratings.get(rid)):
            out.append(it)
    return out


def filter_mixed_library_items(db, items, cap, kind_key="kind", id_key="id", show_id_key=None):
    """drop rows that mix movies and shows by library id (dashboard rails).
    ``show_id_key`` reads a show row's show id from another key (continue
    watching puts the episode id in ``id``). a show on the anime side is held
    to the anime rows."""
    if cap is None or not items:
        return items
    ids: dict = {"movie": [], "show": []}

    def _ref(it):
        k = _kind(it.get(kind_key))
        key = show_id_key if (k == "show" and show_id_key) else id_key
        return k, it.get(key)

    every: dict = {"movie": [], "show": []}
    for it in items:
        k, rid = _ref(it)
        if k and rid is not None:
            every[k].append(rid)
    # a show row on the anime side is held to the anime rows
    anime = anime_refs(db, cap, show_ids=every["show"])["ids"]

    def _cap_of(k, rid):
        try:
            return "anime" if k == "show" and int(rid) in anime else k
        except (TypeError, ValueError):
            return k

    for it in items:
        k, rid = _ref(it)
        if k and rid is not None and _needs_rating(cap, _cap_of(k, rid)):
            ids[k].append(rid)
    ratings = {}
    for k, v in ids.items():
        try:
            ratings[k] = db.content_ratings_by_id(k, v) if v else {}
        except Exception:  # noqa: BLE001
            logger.exception("kids: rating lookup failed")
            ratings[k] = {}
    gone = {k: _in_hidden_library(db, cap, k, v) for k, v in every.items()}
    out = []
    for it in items:
        k, rid = _ref(it)
        if not k or rid is None:
            continue
        x = _cap_of(k, rid)
        if not kind_visible(cap, x):
            continue
        try:
            if int(rid) in gone[k]:
                continue
        except (TypeError, ValueError):
            continue
        if not _needs_rating(cap, x) or kind_allows(cap, x, ratings.get(k, {}).get(int(rid))):
            out.append(it)
    return out
