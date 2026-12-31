"""Video requests API — the in-app Overseerr (arr-parity P4).

Members (profiles without download rights — or anyone who'd rather ask) file a
request for a movie, a whole show, a single episode, or a YouTube video;
admins approve or deny. Approval IS acquisition: movies land on the wishlist,
shows join the watchlist with the request's monitor policy expanded (P2),
single episodes are wished directly, and YouTube videos join the YouTube
wishlist — the drain/RSS take it from there.

Permissions (#2166, #2168) come from the effective map through access.py:
filing needs that kind's access and a mode above "can't request" (a show or
episode of an anime show is held to the anime rows, access.ask_kind, and is
still filed as a show or an episode); the
quality goes through resolve_request_quality (only what the person may pick
for that kind, the default when they don't, a refusal for anything else);
"download right away" members may ask for a straight get (``get: true``),
which lands like an approval unless the quality needs an OK first.
members see their own asks (everyone's with requests.see_all); moderators
(requests.moderate) approve and decline anyone's but their own; a member can
withdraw their own pending request.
"""

from __future__ import annotations

from flask import g, jsonify, request

from core.connect.device_access import device_playback
from utils.logging_config import get_logger

logger = get_logger("video_api.requests")

_KINDS = ("movie", "show", "episode", "youtube")


def _me():
    return int(getattr(g, "profile_id", 1) or 1)


def _is_admin():
    return bool(getattr(g, "is_admin", _me() == 1))


def _actor_name() -> str | None:
    name = getattr(g, "profile_name", None)
    if name:
        return str(name).strip()[:120] or None
    return "Admin" if _is_admin() else None


def _profiles_by_id() -> dict:
    """{profile_id: {id, name, avatar_url, avatar_color}} for request avatars & names (#2416)."""
    try:
        from core.profile_context import all_profiles
        profiles = all_profiles()
        return {
            int(p["id"]): {
                "id": int(p["id"]),
                "name": p.get("name"),
                "avatar_url": p.get("avatar_url"),
                "avatar_color": p.get("avatar_color") or "#6366f1",
            }
            for p in profiles or [] if p.get("id") is not None
        }
    except Exception:  # noqa: BLE001 - requests still load cleanly without music DB
        return {}


def _kind_ok(kind, anime: bool = False) -> bool:
    """may this profile see requests of this kind (a tv-only profile never
    sees a movie ask, even with see-everyone's on)? ``anime``: the show or
    episode ask is of an anime show, held to anime's access."""
    from . import access
    if kind == "youtube":
        return access.any_side()
    if anime and kind in ("show", "episode"):
        return access.has_kind("anime")
    return access.has_kind(kind)


def _req_kind(db, req) -> str:
    """the kind whose rows hold a filed request (access.ask_kind)."""
    from . import access
    return access.ask_kind(db, req.get("kind"), req.get("tmdb_id"))


def _req_ok(db, req) -> bool:
    return _kind_ok(req.get("kind"), _req_kind(db, req) == "anime")


def _server():
    """Active video server_source (stored on rows, informational). None on error."""
    try:
        from core.video.sources import resolve_video_server
        return resolve_video_server()
    except Exception:
        return None


def _quota(kind):
    """{limit, days} for this profile's limit on ``kind`` (movies, or tv for
    a show, episode or youtube video), None when it isn't limited. a member
    whose limit can't be read raises, and the caller refuses the ask rather
    than wave it through uncounted."""
    from . import access
    return access.quota_row(_me(), kind)


def _used(db, quota, kind) -> int:
    """asks spent toward ``kind``'s limit in the quota's window (each kind
    counts on its own, core/requests/asks.py). a count that can't be read is
    a full quota: refuse the ask rather than let it through uncounted."""
    from core.requests.asks import asks_used

    from . import access
    perms = access.ctx().get("perms")
    used = asks_used(_me(), quota["days"], access.limit_kind(kind),
                     perms=perms if isinstance(perms, dict) else None, video_db=db)
    return quota["limit"] if used is None else int(used)


def _quota_states(db) -> dict:
    """{"movies": state, "tv": state, "anime": state} for the kinds this
    profile can ask for that are limited (state: {kind, limit, days, used,
    remaining}); anime only while its rows are live."""
    from core.requests.quota import quota_state

    from . import access
    out = {}
    kinds = (("movies", "movie"), ("tv", "show")) + ((("anime", "anime"),) if access.anime_live() else ())
    for kind, probe in kinds:
        if not access.has_kind(probe):
            continue
        quota = _quota(probe)
        if quota:
            out[kind] = dict(quota_state(quota, _used(db, quota, probe)), kind=kind)
    return out


def _tightest(states: dict):
    """the one quota line an older caller reads: the kind with the fewest
    asks left."""
    return min(states.values(), key=lambda q: q["remaining"]) if states else None


def _already_pending(db, kind, tmdb_id, season, episode, youtube_id) -> bool:
    """Has this profile already a pending request for this exact title?
    (quota bypass for re-asks — the add is idempotent anyway)."""
    rows = db.list_video_requests(profile_id=_me(), status="pending")
    for r in rows:
        if r.get("kind") != kind:
            continue
        if kind == "episode":
            if (int(r.get("tmdb_id") or 0) == tmdb_id
                    and int(r.get("season_number") or 0) == season
                    and int(r.get("episode_number") or 0) == episode):
                return True
        elif kind == "youtube":
            if str(r.get("youtube_id") or "") == str(youtube_id):
                return True
        elif int(r.get("tmdb_id") or 0) == tmdb_id:
            return True
    return False


def _title_taken(db, kind, tmdb_id) -> tuple:
    """(on the way, someone else already asked) for a movie or show, from the
    same status the posters show (core/video/title_status.py)."""
    from datetime import date

    from core.video import title_status as ts
    try:
        store = ts.TitleStatusStore(lambda: db._get_connection())
        got = ts.batch(db, store, kind, [tmdb_id], server=_server(),
                       today=date.today().isoformat()).get(int(tmdb_id)) or {}
        rows = store.title_requests(kind, [tmdb_id]).get(int(tmdb_id)) or []
    except Exception:  # noqa: BLE001 - a status hiccup never blocks an ask
        logger.debug("title status check failed for %s %s", kind, tmdb_id, exc_info=True)
        return False, False
    if ts.blocks_request(kind, got.get("status"), got.get("state")):
        return True, False
    others = any(r.get("status") == "pending" and r.get("kind") == kind
                 and int(r.get("profile_id") or 0) != _me() for r in rows)
    return False, others


def _claim_key(req) -> tuple:
    """The title identity a claim scopes to (approve-all dedups on it)."""
    if req.get("kind") == "episode":
        return ("episode", req.get("tmdb_id"), req.get("season_number"),
                req.get("episode_number"))
    if req.get("kind") == "youtube":
        return ("youtube", req.get("youtube_id"))
    return (req.get("kind"), req.get("tmdb_id"))


def _claim_scope(req) -> dict:
    """Extra claim_video_requests kwargs for the request's kind."""
    if req.get("kind") == "episode":
        return {"season_number": req.get("season_number"),
                "episode_number": req.get("episode_number")}
    if req.get("kind") == "youtube":
        return {"youtube_id": req.get("youtube_id")}
    return {}


def _quality_profile(value):
    """a named quality profile id that exists, else None (the default)."""
    from . import get_video_db
    try:
        qp = int(value or 0)
    except (TypeError, ValueError):
        return None
    return qp if qp > 0 and get_video_db().get_named_quality_profile(qp) else None


def _requester_context(pid):
    """a claimant's own permissions (a moderator's pick is held to them)."""
    from core.video.quality_access import context_for_profile
    return context_for_profile(pid)


def _approve_quality(db, req, claim_pids, picked):
    """(quality id or None, refusal or None) for an approval. no pick: what
    the request was filed with (already resolved for the requester). an
    admin's pick is theirs to make; a moderator's must sit inside every
    claimant's allowed set (the approval decides, so their "needs my OK"
    is what's being given)."""
    from . import access
    if picked in (None, "", 0, "0"):
        return req.get("quality_profile_id"), None
    if _is_admin():
        return _quality_profile(picked), None
    chosen = None
    kind = _req_kind(db, req)
    for pid in claim_pids:
        d = access.resolve(db, kind, picked, context=_requester_context(pid), tmdb_id=req.get("tmdb_id"))
        if d.refused:
            return None, access.quality_refusal(d)
        chosen = d.profile_id
    return chosen, None


def _own_claim(db, req) -> bool:
    """is the caller one of the people waiting on this title?"""
    me = _me()
    for r in db.list_video_requests(status="pending", limit=1000):
        if _claim_key(r) == _claim_key(req) and int(r.get("profile_id") or 0) == me:
            return True
    return False


def _moderation_refusal(db, req):
    """None when the caller may decide this request, else the response."""
    from . import access
    if _is_admin():
        return None
    if not access.is_moderator():
        return jsonify({"success": False, "error": "Admin only."}), 403
    if not _req_ok(db, req):
        return access.kind_refusal(_req_kind(db, req))
    if _own_claim(db, req):
        return jsonify({"success": False, "error": "own_request",
                        "message": "You asked for this one, so someone else decides it."}), 403
    return None


def _search_now(req, pids):
    """#2468: an approval is searched now, not at the next wishlist tick
    (best-effort: what isn't found stays wished for the tick)"""
    try:
        from core.video.wishlist_search import search_approved
        return search_approved(req.get("kind"), req.get("tmdb_id"), pids,
                               season_number=req.get("season_number"),
                               episode_number=req.get("episode_number"))
    except Exception:  # noqa: BLE001 - the approval already landed
        logger.exception("approved search failed to start for %s %s",
                         req.get("kind"), req.get("tmdb_id"))
        return False


def _follow_of(body):
    """the ask's own word on new episodes (#3082), None when it has none"""
    follow = (body or {}).get("follow")
    return bool(follow) if isinstance(follow, (bool, int)) else None


def _watch(db, req, pids, follow=None) -> bool:
    """an approved show joins its askers' watchlists, or stays off them for
    those who asked for just these seasons (#3082). ``follow``: {profile:
    bool}; one that isn't in it goes by the request itself."""
    ok, only = True, []
    for pid in pids:
        wants = (follow or {}).get(pid, req.get("follow"))
        if wants is None or wants:
            ok = db.add_to_watchlist("show", req["tmdb_id"], req["title"],
                                     poster_url=req.get("poster_url"), profile_id=pid) and ok
        else:
            only.append(pid)
    if only:
        db.only_picked_episodes(req["tmdb_id"], only)
    return ok


def _land(db, req, claim_pids, body, held=False, follow=None):
    """put an approved (or straight-got) title into acquisition for every
    claimant: movie → wishlist, episode → that episode wished, youtube → the
    youtube wishlist, show → watchlist + the monitor policy expanded.
    ``held`` (#2199): the wishlist rows wait for a release pick, and a show
    doesn't join the watchlist (its later episodes would download on their
    own). returns (ok, wished). raises on a db failure."""
    from core.requests.video import monitor_for_new_request
    wished = 0
    hold = {"awaiting_selection": True} if held else {}
    if req["kind"] == "movie":
        ok = True
        for pid in claim_pids:
            ok = db.add_movie_to_wishlist(req["tmdb_id"], req["title"],
                                          year=req.get("year"),
                                          poster_url=req.get("poster_url"),
                                          profile_id=pid, **hold) and ok
    elif req["kind"] == "episode":
        # the row title is "Show S02E07" (built by episode_request_title);
        # the wishlist wants the bare show title
        import re as _re
        show_title = _re.sub(r" S\d+E\d+$", "", req["title"] or "")
        # the card's title, still and art, like any other wished episode: a
        # request carries only the numbers, and the app sends no poster
        from core.video.episode_context import fill_episode_context, show_poster
        ep = fill_episode_context(int(req["tmdb_id"]), [
            {"season_number": int(req["season_number"]),
             "episode_number": int(req["episode_number"])}])[0]
        poster = req.get("poster_url") or show_poster(req["tmdb_id"])
        ok = True
        for pid in claim_pids:
            w = db.add_episodes_to_wishlist(
                int(req["tmdb_id"]), show_title or req["title"], [ep],
                poster_url=poster,
                profile_id=pid, **hold)
            wished += w
            # idempotent: 0 new rows means already wished — the wish exists,
            # so the approval still lands (a DB failure leaves no row).
            ok = (w > 0 or db.wishlist_has_episode(
                int(req["tmdb_id"]), int(req["season_number"]),
                int(req["episode_number"]),
                profile_id=pid)) and ok
    elif req["kind"] == "youtube":
        # landed on disk between filing and approval: nothing to wish,
        # the arrival sweep marks it available
        if str(req.get("youtube_id") or "") in (db.owned_youtube_video_ids() or []):
            ok = True
        else:
            # the wishlist groups by channel; a request filed without
            # channel context still resolves — the video stands in as its
            # own channel row rather than failing the approval
            channel = {"youtube_id": req.get("channel_youtube_id") or req.get("youtube_id"),
                       "title": req.get("channel_title") or req["title"]}
            ok = True
            for pid in claim_pids:
                ok = db.add_videos_to_wishlist(
                    channel, [{"youtube_id": req.get("youtube_id"),
                               "title": req["title"],
                               "thumbnail_url": req.get("poster_url")}],
                    server_source=_server(), allow_downloaded=True,
                    profile_id=pid) > 0 and ok
    else:
        ok = True
        if not held:
            ok = _watch(db, req, claim_pids, follow)
        monitor = (monitor_for_new_request("show", body.get("monitor")) if body.get("monitor")
                   else str(req.get("monitor") or "all").lower())
        if ok and monitor != "future":
            try:
                from datetime import date

                from core.video.enrichment.engine import get_video_enrichment_engine
                from core.video.monitor_policy import episodes_for_policy
                eps = episodes_for_policy(get_video_enrichment_engine(),
                                          int(req["tmdb_id"]), monitor,
                                          date.today().isoformat())
                if eps:
                    from core.video.episode_context import fill_episode_context, show_poster
                    eps = fill_episode_context(int(req["tmdb_id"]), eps)
                    poster = req.get("poster_url") or show_poster(req["tmdb_id"])
                    for pid in claim_pids:
                        wished += db.add_episodes_to_wishlist(
                            int(req["tmdb_id"]), req["title"], eps,
                            poster_url=poster,
                            profile_id=pid, **hold)
            except Exception:   # noqa: BLE001 - expansion is best-effort, approval still lands
                logger.exception("request approve: policy expansion failed for %s", req["tmdb_id"])
    return ok, wished


def _stamp_quality(db, req, claim_pids, qp, *, series=False) -> None:
    """the quality the request asked for (or the approver's pick); youtube
    has no quality profiles; an episode request stamps only its own row. a
    show's pick is also kept on the series (video_title_profiles) so the
    episodes that air later keep it."""
    if not qp or req["kind"] == "youtube":
        return
    keep_on_series = False
    if req["kind"] == "show":
        try:
            keep_on_series = series or not db.quality_profile_id_for("show", tmdb_id=int(req["tmdb_id"]))
        except Exception:  # noqa: BLE001
            keep_on_series = series
    for pid in claim_pids:
        if req["kind"] == "episode":
            db.set_wishlist_quality_for_tmdb(req["tmdb_id"], qp,
                                             season_number=req.get("season_number"),
                                             episode_number=req.get("episode_number"),
                                             profile_id=pid)
        else:
            db.set_wishlist_quality_for_tmdb(req["tmdb_id"], qp,
                                             profile_id=pid)
    if keep_on_series:
        # an approver's own pick is kept on the series; the requester's only
        # where the household hadn't picked one for it yet
        try:
            db.set_title_profile_choice("show", int(req["tmdb_id"]), qp)
        except Exception:  # noqa: BLE001 - the wishlist rows already carry it
            logger.warning("show %s: couldn't keep the quality on the series", req["tmdb_id"],
                           exc_info=True)


def _admin_name():
    """who a member's ask goes to, for the dialog's line ("Sam gets asked
    first"). the first admin's name, else None (the dialog says "an admin")."""
    from core.video.quality_access import first_admin_name
    return first_admin_name()


def _notify(profile_id, message, kind="info"):
    try:
        from core.profile_notify import notify_profile
        notify_profile(profile_id, message, kind, link="video-requests")
    except Exception:  # noqa: BLE001 - a note never fails the action
        logger.debug("request note failed", exc_info=True)


def _tmdb_lookup(kind, tmdb_id):
    from core.video.enrichment.engine import get_video_enrichment_engine
    return get_video_enrichment_engine().tmdb_detail(kind, tmdb_id)


def sweep_arrivals():
    """approved titles that reached the library: stamp + tell the requester."""
    from core.requests.video import sweep_arrivals as _sweep

    from . import get_video_db
    # #2517 first: a held request whose row dropped off gets it back, still
    # held, before the settle below would read "no held rows" as "picked"
    try:
        from core.requests.video import keep_monitored
        keep_monitored(get_video_db())
    except Exception:  # noqa: BLE001 - the page still loads without it
        logger.exception("approved video request re-wish failed")
    try:
        settle_manual(get_video_db())
    except Exception:  # noqa: BLE001 - the page still loads without it
        logger.exception("held video request settle failed")
    try:
        return _sweep(get_video_db(), _notify)
    except Exception:  # noqa: BLE001 - the page still loads without the sweep
        logger.exception("video request arrival sweep failed")
        return 0


def file_request(body):
    """File a request (the POST /requests body), or with ``get: true`` and a
    "download right away" profile, get it now. Shared with the wishlist add,
    whose ask-first qualities become requests (#2168)."""
    from core.requests.video import (episode_request_title,
                                     monitor_for_new_request, parse_season_episode,
                                     parse_tmdb_id, parse_youtube_id,
                                     request_metadata, youtube_poster_url)

    from . import access, get_video_db
    body = body if isinstance(body, dict) else {}
    kind = body.get("kind")
    db = get_video_db()
    if kind == "anime":
        # a way of asking (W-D9 R7): an anime show is filed as the show, or
        # as its episode when one is named; naming a tv show anime is refused
        from .anime_kind import refuse_unless_anime
        refused = refuse_unless_anime(db, [body.get("tmdb_id")], ask_tmdb=True)
        if refused:
            return refused
        kind = "episode" if body.get("season") is not None or body.get("episode") is not None else "show"
        body = dict(body, kind=kind)
    if kind not in _KINDS:
        return jsonify({"success": False, "error": "kind, tmdb_id and title are required"}), 400
    # the rows that hold this ask: an anime show's (or its episode's) are
    # anime's, its access, get mode, rating, limit and quality alike
    rk = access.ask_kind(db, kind, body.get("tmdb_id")) if kind in ("show", "episode") else kind
    # what this profile may ask for at all (#2166): the kind's own access
    # and a mode above "can't request"; youtube rides on its own row
    if kind == "youtube":
        if not access.can("video.youtube"):
            return access.refusal("video.youtube")
    elif not access.has_kind(rk):
        return access.kind_refusal(rk)
    mode = access.mode(None if kind == "youtube" else rk)
    if mode == "none":
        return access.get_refusal(None if kind == "youtube" else rk)

    season = episode = follow = None
    youtube_id = None
    channel = {}
    if kind == "episode":
        tmdb_id = parse_tmdb_id(body.get("tmdb_id"))
        season = parse_season_episode(body.get("season"))
        episode = parse_season_episode(body.get("episode"))
        if tmdb_id is None or season is None or episode is None:
            return jsonify({"success": False,
                            "error": "episode requests need tmdb_id, season and episode"}), 400
        # the show's title/poster from tmdb, like movies/shows
        meta = request_metadata("show", tmdb_id, body, _tmdb_lookup)
        if not meta["title"]:
            return jsonify({"success": False, "error": "kind, tmdb_id and title are required"}), 400
        title = episode_request_title(meta["title"], season, episode)
        year, poster_url = meta["year"], meta["poster_url"]
        if db.episode_in_library(tmdb_id, season, episode):
            return jsonify({"success": False, "error": "That's already in the library.",
                            "in_library": True}), 409
        monitor = "future"
    elif kind == "youtube":
        tmdb_id = 0
        youtube_id = parse_youtube_id(body.get("youtube_id"))
        title = str(body.get("title") or "").strip()[:300]
        if not youtube_id or not title:
            return jsonify({"success": False, "error": "youtube requests need youtube_id and title"}), 400
        channel = body.get("channel") or {}
        year, poster_url = None, youtube_poster_url(youtube_id)
        monitor = "future"
        if str(youtube_id) in (db.owned_youtube_video_ids() or []):
            return jsonify({"success": False, "error": "That's already in the library.",
                            "in_library": True}), 409
    else:
        tmdb_id = parse_tmdb_id(body.get("tmdb_id"))
        if tmdb_id is None:
            return jsonify({"success": False, "error": "kind, tmdb_id and title are required"}), 400
        # title/year/poster come from tmdb, not from what the member typed:
        # the admin approves on them and the indexer searches with them
        meta = request_metadata(kind, tmdb_id, body, _tmdb_lookup)
        if not meta["title"]:
            return jsonify({"success": False, "error": "kind, tmdb_id and title are required"}), 400
        if meta["owned"] and kind == "movie":
            return jsonify({"success": False, "error": "That's already in the library.",
                            "in_library": True}), 409
        # shows stay requestable when owned: the show may be missing
        # episodes, which is a legitimate ask (the list annotates
        # in_library so the admin sees it)
        monitor = monitor_for_new_request(kind, body.get("monitor"))
        # "only new episodes" without them would be nothing at all
        follow = _follow_of(body) if kind == "show" and monitor != "future" else None
        title = meta["title"]
        year, poster_url = meta["year"], meta["poster_url"]
    # a kids profile asks only for what its rating cap allows (the title
    # pages already hide the rest; this is the deep link and the api)
    if kind in ("movie", "show", "episode"):
        from .kids import restricted_response, tmdb_title_allowed, video_cap
        cap = video_cap()
        if cap is not None and not tmdb_title_allowed(
                db, "movie" if kind == "movie" else "show", tmdb_id, cap):
            return restricted_response("movie" if kind == "movie" else "show")
    # the quality (#2168): only what this profile may pick for this kind,
    # its default when it picks none, refused for anything else. an
    # admin's pick is theirs. youtube has no quality profiles.
    quality = None
    needs_ok = mode != "download"
    if kind != "youtube":
        decision = access.resolve(db, rk, body.get("quality_profile_id"), tmdb_id=tmdb_id)
        if decision.refused:
            return access.quality_refusal(decision)
        quality, needs_ok = decision.profile_id, decision.needs_approval
    # a "download right away" profile asking to get it: it lands now,
    # like an approval, unless the quality needs an OK first (then it is
    # a request like any other, same row, same Requests page)
    # a youtube video gets the same: it goes on the youtube wishlist now
    straight = bool(body.get("get")) and not needs_ok and kind in ("movie", "show", "episode", "youtube")
    # already on its way (wishlisted, approved, downloading): a second ask
    # would only be a duplicate in the admin's queue (#2160). someone
    # else's ask still waiting is fine: this one joins it (the queue shows
    # one row, everyone who asked hears the answer) and costs no quota.
    joining = False
    if kind in ("movie", "show"):
        on_way, joining = _title_taken(db, kind, tmdb_id)
        if on_way:
            return jsonify({"success": False, "on_the_way": True,
                            "error": "That's already on the way."}), 409
    if straight:
        req = {"kind": kind, "tmdb_id": tmdb_id, "title": title, "year": year,
               "poster_url": poster_url, "monitor": monitor, "follow": follow, "season_number": season,
               "episode_number": episode, "youtube_id": youtube_id,
               "channel_youtube_id": str(channel.get("youtube_id") or "").strip() or None,
               "channel_title": str(channel.get("title") or "").strip()[:300] or None}
        if kind == "show":
            from core.video.anime_hint import note_show_wanted
            note_show_wanted(get_video_db, tmdb_id)
        try:
            ok, wished = _land(db, req, [_me()], {})
        except Exception:  # noqa: BLE001 - nothing was claimed, so nothing to put back
            logger.exception("straight get failed for %s %s", kind, tmdb_id)
            ok, wished = False, 0
        if not ok:
            return jsonify({"success": False, "error": "Couldn't add it. Try again in a moment."}), 500
        _stamp_quality(db, req, [_me()], quality)
        _search_now(req, [_me()])
        return jsonify({"success": True, "got": True, "wished": wished, "quality_profile_id": quality})
    # a limited profile's quota (asks per window, any outcome counts)
    # each kind has its own: a movie spends the movie limit, a show, an
    # episode or a youtube video the TV one, an anime show or episode anime's
    from core.requests.quota import over_quota, quota_message, quota_state
    try:
        quota = _quota(rk)
    except Exception:  # noqa: BLE001 - can't read the limit, so no ask goes through uncounted
        logger.warning("request limit lookup failed for profile %s", _me(), exc_info=True)
        return jsonify({"success": False,
                        "error": "Couldn't check your request limit. Try again in a moment."}), 503
    if quota:
        used = _used(db, quota, rk)
        if over_quota(quota, used) and not joining and not _already_pending(
                db, kind, tmdb_id, season, episode, youtube_id):
            limit_kind = access.limit_kind(rk)
            return jsonify({"success": False, "error": quota_message(quota, limit_kind),
                            "quota": dict(quota_state(quota, used), kind=limit_kind)}), 429
    qp = quality
    req_seasons = None
    if kind == "show" and isinstance(body.get("requested_seasons"), list):
        req_seasons = body.get("requested_seasons")
    elif kind == "show" and isinstance(body.get("seasons"), list):
        req_seasons = body.get("seasons")
    req_source = str(body.get("source") or "soulsync").strip().lower() or "soulsync"
    rid, created = db.add_video_request(
        profile_id=_me(), requester_name=getattr(g, "profile_name", None),
        kind=kind, tmdb_id=tmdb_id, title=title, year=year,
        poster_url=poster_url, note=(body.get("note") or "")[:500] or None,
        monitor=monitor, quality_profile_id=qp, season_number=season,
        episode_number=episode, youtube_id=youtube_id,
        channel_youtube_id=(str(channel.get("youtube_id") or "").strip() or None),
        channel_title=(str(channel.get("title") or "").strip()[:300] or None),
        source=req_source, requested_seasons=req_seasons, follow=follow)
    if rid is None:
        return jsonify({"success": False, "error": "Could not file the request."}), 500
    if created:
        try:      # 'Request Filed' automation trigger
            from core.video.download_events import owned, publish
            publish("video_request_created", owned({
                "kind": kind, "title": title,
                "requester": getattr(g, "profile_name", None) or ""}, _me()))
        except Exception:   # noqa: BLE001 - events never disturb the request
            logger.exception("request-created event publish failed")
    return jsonify({"success": True, "id": rid, "already": not created,
                    "joined": bool(created and joining), "quality_profile_id": qp,
                    "asked": True})


# ── approved requests held for a release pick (#2199) ─────────────────

def _active_titles(db) -> set:
    """{(movie|show, tmdb id)} with a download in flight."""
    import json as _json
    out = set()
    try:
        active = db.get_active_video_downloads() or []
    except Exception:  # noqa: BLE001 - nothing known in flight
        return out
    for d in active:
        ctx = d.get("search_ctx")
        if isinstance(ctx, str):
            try:
                ctx = _json.loads(ctx)
            except (ValueError, TypeError):
                ctx = {}
        ctx = ctx if isinstance(ctx, dict) else {}
        tmdb = ctx.get("tmdb_id")
        if not tmdb and str(d.get("media_source") or "").lower() == "tmdb":
            tmdb = d.get("media_id")
        try:
            tmdb = int(tmdb)
        except (TypeError, ValueError):
            continue
        out.add(("movie" if str(d.get("kind") or "") == "movie" else "show", tmdb))
    return out


def _title_of(req) -> tuple:
    return ("movie" if req.get("kind") == "movie" else "show", int(req.get("tmdb_id") or 0))


def _held_rows_for(db, req):
    """this request's own held wishlist rows (an episode request: just it)."""
    scope = {}
    if req.get("kind") == "episode":
        scope = {"season_number": req.get("season_number"), "episode_number": req.get("episode_number")}
    return db.held_wishlist_rows(req.get("kind"), req.get("tmdb_id"),
                                 profile_ids=[int(req.get("profile_id") or 1)], **scope)


def _anything_held(db, req, pids) -> bool:
    """does this title have a held wishlist row for any of these askers?"""
    scope = {}
    if req.get("kind") == "episode":
        scope = {"season_number": req.get("season_number"), "episode_number": req.get("episode_number")}
    return bool(db.held_wishlist_rows(req.get("kind"), req.get("tmdb_id"), profile_ids=list(pids), **scope))


def _drop_withdrawn_wish(db, req) -> int:
    """#2517: the wish a withdrawn approved request put on its asker's
    wishlist, unless another approved request of theirs still wants it.
    other people's wishes are their own rows and stay."""
    kind, tid = req.get("kind"), req.get("tmdb_id")
    if kind not in ("movie", "episode", "show") or not tid:
        return 0
    pid = int(req.get("profile_id") or 1)
    sn, en = req.get("season_number"), req.get("episode_number")
    for other in db.approved_requests_awaiting_arrival():
        if int(other.get("profile_id") or 0) != pid or other.get("id") == req.get("id"):
            continue
        if int(other.get("tmdb_id") or 0) != int(tid):
            continue
        if kind == "movie" and other.get("kind") == "movie":
            return 0
        if kind in ("episode", "show") and other.get("kind") == "show":
            return 0
        if kind == "show" and other.get("kind") == "episode":
            return 0
        if kind == "episode" and other.get("kind") == "episode" and \
                (other.get("season_number"), other.get("episode_number")) == (sn, en):
            return 0
    scope = {"movie": "movie", "show": "show", "episode": "episode"}[kind]
    return db.remove_from_wishlist(scope, tmdb_id=int(tid), season_number=sn, episode_number=en,
                                   profile_id=pid) or 0


def settle_manual(db) -> int:
    """a held request with no held rows left has nothing more to pick: the
    picks landed (the import takes each row off the wishlist) or the rows
    were removed. it becomes an ordinary approved request, and a show joins
    the asker's watchlist the way an automatic approval would have, so its
    later episodes arrive. returns how many settled."""
    settled = 0
    for r in db.manual_video_requests():
        if _held_rows_for(db, r):
            continue
        if r.get("kind") == "show":
            _watch(db, r, [int(r.get("profile_id") or 1)])
        settled += db.set_video_requests_acquisition([r["id"]], "auto")
    return settled


def _annotate_held(db, rows) -> None:
    """an approved request held for a pick says where the pick stands:
    ``awaiting_selection`` (nothing picked yet) or ``picking`` (a picked
    release is downloading). the requester's row reads from these."""
    # a title already here (or partly here) reads from its progress instead
    held = [r for r in rows if r.get("status") == "approved" and r.get("acquisition") == "manual"
            and r.get("state") not in ("available", "partial")]
    if not held:
        return
    active = _active_titles(db)
    for r in held:
        try:
            waiting = bool(_held_rows_for(db, r))
        except Exception:  # noqa: BLE001 - annotation is best-effort
            waiting = False
        busy = _title_of(r) in active
        r["picking"] = bool(waiting and busy)
        r["awaiting_selection"] = bool(waiting and not busy)


def _may_pick(req) -> bool:
    """admins any; a moderator anyone's but their own, in a kind they see."""
    from . import access, get_video_db
    if _is_admin():
        return True
    if not access.is_moderator() or not _req_ok(get_video_db(), req):
        return False
    return int(req.get("profile_id") or 0) != _me()


def awaiting_queue(db) -> list:
    """the pick queue: one entry per title, everyone who asked for it, its
    held rows (a show's grouped by season)."""
    active = _active_titles(db)
    titles: dict = {}
    for r in db.manual_video_requests():
        if not _may_pick(r):
            continue
        key = _claim_key(r)
        t = titles.get(key)
        if t is None:
            t = titles[key] = {"id": r["id"], "kind": r.get("kind"), "tmdb_id": r.get("tmdb_id"),
                               "title": r.get("title"), "year": r.get("year"),
                               "poster_url": r.get("poster_url"),
                               "season_number": r.get("season_number"),
                               "episode_number": r.get("episode_number"),
                               "approved_at": r.get("resolved_at"), "requesters": [],
                               "request_ids": [], "held": []}
        t["request_ids"].append(r["id"])
        if r.get("requester_name") and r["requester_name"] not in t["requesters"]:
            t["requesters"].append(r["requester_name"])
        for h in _held_rows_for(db, r):
            k = (h.get("season_number"), h.get("episode_number"))
            if k not in {(x.get("season_number"), x.get("episode_number")) for x in t["held"]}:
                t["held"].append({"season_number": h.get("season_number"),
                                  "episode_number": h.get("episode_number"),
                                  "episode_title": h.get("episode_title")})
    # an anime show's titles say so (one lookup for the queue)
    from . import access
    anime_ids = access.anime_tmdb_ids(db, {t["tmdb_id"] for t in titles.values()
                                           if t["kind"] in ("show", "episode")})
    out = []
    for t in titles.values():
        if not t["held"]:
            continue      # every held row landed or was taken off: nothing left to pick
        t["anime"] = t["kind"] in ("show", "episode") and int(t["tmdb_id"] or 0) in anime_ids
        seasons: dict = {}
        for h in t["held"]:
            if h.get("season_number") is not None:
                seasons.setdefault(int(h["season_number"]), []).append(h.get("episode_number"))
        t["seasons"] = [{"season_number": sn, "episodes": sorted(e for e in eps if e is not None)}
                        for sn, eps in sorted(seasons.items())]
        t["downloading"] = (("movie" if t["kind"] == "movie" else "show"), int(t["tmdb_id"] or 0)) in active
        out.append(t)
    return out


def register_routes(bp):
    @bp.route("/requests", methods=["POST"])
    @device_playback
    def video_request_create():
        """File a request. Bodies per kind:
        - movie/show: {kind, tmdb_id, title, year?, poster_url?, note?, monitor?}
        - episode: {kind: 'episode', tmdb_id (the show), season, episode, note?}
        - youtube: {kind: 'youtube', youtube_id, title, channel?, note?}
        - anime: {kind: 'anime', tmdb_id, season?, episode?, ...}, filed as
          the show (or the episode); a show that isn't anime is refused
        Idempotent per identity while pending (episode scopes to the episode,
        youtube to the video id)."""
        return file_request(request.get_json(silent=True) or {})

    @bp.route("/requests/options", methods=["GET"])
    @device_playback
    def video_request_options():
        """What the request dialog may offer this profile (#2168), from the
        same rules the server holds every path to. Without ?kind: the mode
        for each kind (the buttons). With ?kind=movie|show: that kind's
        qualities (only the ones this profile may pick, its default first
        picked, "asks" on the ones that need an OK), the quota line, and
        who gets asked. No quality blobs, ever. While the anime rows are
        live, ``modes`` has ``anime`` too, and ?kind=anime (or ?kind=show
        with the show's ?tmdb_id= when it is anime) answers from the anime
        rows, with ``kind`` still 'show'."""
        from . import access, get_video_db
        db = get_video_db()
        kinds = ("movie", "show") + (("anime",) if access.anime_live() else ())
        modes = {k: (access.mode(k) if access.has_kind(k) else "none") for k in kinds}
        youtube = "none"
        if access.can("video.youtube"):
            youtube = access.mode(None)
        # follow: an ask can leave new episodes out here (#3082), so the apps
        # know to offer it
        out = {"success": True, "modes": dict(modes, youtube=youtube), "follow": True,
               "admin": _is_admin(), "moderator": access.is_moderator()}
        raw = request.args.get("kind")
        kind = "anime" if raw == "anime" and "anime" in modes else access.title_kind(raw)
        if kind == "show" and request.args.get("tmdb_id"):
            kind = access.ask_kind(db, "show", request.args.get("tmdb_id"))
            kind = kind if kind in modes else "show"
        if kind:
            out["kind"] = "show" if kind == "anime" else kind
            # the server placed the show: the dialog words itself from this
            out["anime"] = kind == "anime"
            out["mode"] = modes[kind]
            out["qualities"] = (access.allowed_qualities(db, kind, tmdb_id=request.args.get("tmdb_id"))
                                if modes[kind] != "none" else [])
            from core.requests.quota import quota_state
            try:
                quota = _quota(kind) if not _is_admin() else None
                out["quota"] = (dict(quota_state(quota, _used(db, quota, kind)), kind=access.limit_kind(kind))
                                if quota else None)
            except Exception:  # noqa: BLE001 - the dialog still opens without the quota line
                logger.debug("request limit lookup failed for profile %s", _me(), exc_info=True)
                out["quota"] = None
            out["asks_who"] = _admin_name()
        return jsonify(out)

    @bp.route("/requests", methods=["GET"])
    def video_request_list():
        """Admins see everyone's; members see their own. ?status= filters.
        Rows carry ``in_library`` (the title now exists in the video library)
        so an approved request visibly progresses to 'In library' instead of
        sitting ambiguously forever; ``counts`` feeds the page tabs."""
        from . import access, get_video_db
        sweep_arrivals()
        db = get_video_db()
        status = request.args.get("status") or None
        # everyone's for admins, moderators and requests.see_all; own otherwise
        scope = None if access.may_see_all_requests() else _me()
        rows = db.list_video_requests(profile_id=scope, status=status)
        counts = db.video_requests_status_counts(scope)
        if not _is_admin() and not all(access.has_kind(k) for k in ("movie", "show", "anime")):
            # a kind this profile can't see stays out, counts included. an
            # anime show's asks are anime's (one lookup for the page)
            seen = db.list_video_requests(profile_id=scope, limit=1000)
            anime = access.anime_tmdb_ids(db, {r.get("tmdb_id") for r in list(rows) + list(seen)
                                               if r.get("kind") in ("show", "episode")})

            def _ok(r):
                return _kind_ok(r.get("kind"), int(r.get("tmdb_id") or 0) in anime)
            rows = [r for r in rows if _ok(r)]
            seen = [r for r in seen if _ok(r)]
            counts = {k: sum(1 for r in seen if r.get("status") == k)
                      for k in ("pending", "approved", "denied")}
        # an anime show's asks say so (stored as show / episode, placed by
        # the anime rule; one lookup for the page)
        anime_ids = access.anime_tmdb_ids(db, {r.get("tmdb_id") for r in rows
                                               if r.get("kind") in ("show", "episode")})
        for r in rows:
            r["anime"] = r.get("kind") in ("show", "episode") and int(r.get("tmdb_id") or 0) in anime_ids
        db.annotate_requests_in_library(rows)
        db.annotate_request_progress(rows)
        _annotate_held(db, rows)
        # #2467: what an approved request is actually doing
        from core.requests.video_progress import annotate as annotate_search
        annotate_search(db, rows)
        if hasattr(db, "annotate_request_enrichment"):
            db.annotate_request_enrichment(rows, profiles_by_id=_profiles_by_id())
        moderator = access.is_moderator()
        me = _me()
        for r in rows:
            # who may decide this row: admins any; a moderator anyone's but
            # their own (the page shows Approve / Decline from this)
            r["can_decide"] = bool(r.get("status") == "pending" and (
                _is_admin() or (moderator and int(r.get("profile_id") or 0) != me)))
        try:
            quotas = _quota_states(db) if not _is_admin() else {}
        except Exception:  # noqa: BLE001 - the list still loads without the quota line
            logger.warning("request limit lookup failed for profile %s", _me(), exc_info=True)
            quotas = {}
        from core.requests import acquisition
        return jsonify({"success": True, "requests": rows,
                        "acquisition": acquisition.modes(),
                        "counts": counts, "pending": counts.get("pending", 0),
                        "moderator": moderator, "see_all": scope is None,
                        "quotas": quotas, "quota": _tightest(quotas)})

    @bp.route("/requests/counts", methods=["GET"])
    def video_request_counts():
        """The nav badge: pending requests (all for admins, own for members).
        active is the ones on the way: the button stays while there are any
        (#2593), the badge counts only what waits for an answer. while there
        is an anime side, ``anime``: how many of the pending are anime asks
        (the anime badge; the requests badge shows the rest)."""
        from . import access, get_video_db
        sweep_arrivals()
        scope = None if access.may_see_all_requests() else _me()
        db = get_video_db()
        # moderator: these are asks waiting on this profile, the badge goes
        # amber (#2821). see_all alone only watches
        out = {"success": True, "pending": db.video_requests_pending_count(scope),
               "active": db.video_requests_active_count(scope),
               "moderator": access.is_moderator()}
        if access.anime_live():
            rows = [r for r in db.list_video_requests(profile_id=scope, status="pending", limit=1000)
                    if r.get("kind") in ("show", "episode")]
            anime_ids = access.anime_tmdb_ids(db, {r.get("tmdb_id") for r in rows})
            out["anime"] = sum(1 for r in rows if int(r.get("tmdb_id") or 0) in anime_ids)
        return jsonify(out)

    @bp.route("/requests/awaiting", methods=["GET"])
    def video_request_awaiting():
        """The pick queue (#2199): approved movies, shows and episodes held
        for a release pick, the ones this caller may pick. Each title lists
        who asked, when it was approved, and what is still waiting (a show
        by season)."""
        from . import access, get_video_db
        if not _is_admin() and not access.is_moderator():
            return jsonify({"success": False, "error": "Admin only."}), 403
        sweep_arrivals()
        return jsonify({"success": True, "titles": awaiting_queue(get_video_db())})

    @bp.route("/requests/<int:request_id>/auto", methods=["POST"])
    def video_request_release_auto(request_id):
        """Stop waiting for a pick (#2199): the title's held rows go back to
        the wishlist drain for everyone who asked, and a show joins their
        watchlist, as an automatic approval would have done."""
        from . import get_video_db
        db = get_video_db()
        req = db.get_video_request(request_id)
        if not req or req.get("status") != "approved" or req.get("acquisition") != "manual":
            return jsonify({"success": False, "error": "That request isn't waiting for a pick."}), 404
        if not _may_pick(req):
            return jsonify({"success": False, "error": "Admin only."}), 403
        same = [r for r in db.manual_video_requests() if _claim_key(r) == _claim_key(req)]
        pids = sorted({int(r.get("profile_id") or 1) for r in same})
        scope = {}
        if req.get("kind") == "episode":
            scope = {"season_number": req.get("season_number"), "episode_number": req.get("episode_number")}
        released = db.release_held_wishlist(req["kind"], req["tmdb_id"], profile_ids=pids, **scope)
        if req.get("kind") == "show":
            _watch(db, req, pids, {int(r.get("profile_id") or 1): r.get("follow") for r in same})
        db.set_video_requests_acquisition([r["id"] for r in same], "auto")
        if hasattr(db, "record_video_request_event"):
            db.record_video_request_event(
                [r["id"] for r in same], "modified",
                actor_id=_me(), actor_name=_actor_name(),
                source="soulsync", details="Switched to automatic download",
                touch_modified=True)
        for r in same:
            _notify(r["profile_id"], f"{req['title']} is on the way", "success")
        return jsonify({"success": True, "released": released})

    @bp.route("/requests/<int:request_id>/approve", methods=["POST"])
    def video_request_approve(request_id):
        """Admin approves → the title enters acquisition: movie → wishlist,
        show → watchlist + the monitor policy expanded (the admin may override
        the requester's pick with ``{"monitor": ...}``), episode → that one
        episode wished, youtube → the video joins the YouTube wishlist.
        Every pending request for the same title is approved together, and
        everyone who asked hears about it. The rows are claimed FIRST
        (pending → approved in one statement); if the wishlist/watchlist
        write fails they go back."""
        from . import access, get_video_db
        db = get_video_db()
        if not _is_admin() and not access.is_moderator():
            return jsonify({"success": False, "error": "Admin only."}), 403
        req = db.get_video_request(request_id)
        if not req:
            return jsonify({"success": False, "error": "Unknown request."}), 404
        if req["status"] != "pending":
            return jsonify({"success": False, "error": "Already resolved."}), 409
        refused = _moderation_refusal(db, req)
        if refused:
            return refused

        body = request.get_json(silent=True) or {}
        # the approver's quality pick, checked before anything is claimed
        if body.get("quality_profile_id") not in (None, "", 0, "0") and not _is_admin():
            pending = [int(r.get("profile_id") or 1) for r in db.list_video_requests(status="pending", limit=1000)
                       if _claim_key(r) == _claim_key(req)]
            _q, bad = _approve_quality(db, req, sorted(set(pending)) or [int(req.get("profile_id") or 1)],
                                       body.get("quality_profile_id"))
            if bad:
                return bad
        claimed = db.claim_video_requests(
            req["kind"], req["tmdb_id"], resolved_by=_me(),
            resolved_by_name=_actor_name(),
            admin_response=(body.get("response") or "")[:500] or None,
            **_claim_scope(req))
        if not claimed:
            return jsonify({"success": False, "error": "Already resolved."}), 409

        wished = 0
        if req["kind"] in ("show", "episode") and req.get("tmdb_id"):
            # the approve sheet may carry the show's type (``series_type``);
            # without one, a show in no library gets TMDB's suggestion. Either
            # way it is stored before the wishes, so the drain files right.
            from core.video.anime_hint import note_show_wanted
            note_show_wanted(get_video_db, req["tmdb_id"],
                             (request.get_json(silent=True) or {}).get("series_type"))
        # per-profile wishlists: every claimant gets the wish on their own
        # list. duplicates across profiles are fine — the download drain
        # dedupes to a single download.
        claim_pids = sorted({int(r.get("profile_id") or 1) for r in claimed})
        # automatic, or held for a release pick (#2199): the approver's
        # choice, else the kind's setting (anime's for a show the anime rule
        # places, read after its type is stored above). youtube has nothing
        # to pick
        from core.requests import acquisition
        vkind = acquisition.video_kind(req["kind"], anime=_req_kind(db, req) == "anime")
        held = vkind is not None and acquisition.resolve(
            vkind, acquisition.override_from(body)) == acquisition.MANUAL
        # new episodes too, or not (#3082): the approver's word, else each asker's
        over_follow = _follow_of(body) if req["kind"] == "show" else None
        if over_follow is not None and body.get("monitor") == "future":
            over_follow = True      # nothing but new episodes, so with them
        follow = {int(r.get("profile_id") or 1): r.get("follow") if over_follow is None else over_follow
                  for r in claimed}
        try:
            ok, wished = _land(db, req, claim_pids, body, held=held, follow=follow)
            if ok and held and not _anything_held(db, req, claim_pids):
                # nothing landed to pick between (a show followed for its
                # future episodes, every wanted one unaired or filtered
                # out): a hold nobody can see would sit forever, so this
                # approval is an automatic one
                held = False
                if req["kind"] == "show":
                    ok = _watch(db, req, claim_pids, follow) and ok
        except Exception:  # noqa: BLE001 - the claim already landed; put it back
            logger.exception("request approve: acquisition failed for request %s", request_id)
            try:
                db.unclaim_video_requests([r["id"] for r in claimed])
            except Exception:  # noqa: BLE001 - unclaim is best-effort; the failure is already logged
                logger.exception("request approve: unclaim failed for request %s", request_id)
            return jsonify({"success": False, "error": "Could not add the title — request left pending."}), 500
        if not ok:
            db.unclaim_video_requests([r["id"] for r in claimed])
            return jsonify({"success": False, "error": "Could not add the title — request left pending."}), 500
        # the quality the request was filed with (resolved for the requester),
        # or the approver's pick: an admin's as given, a moderator's held to
        # each claimant's allowed set (checked above, before the claim)
        picked = body.get("quality_profile_id") not in (None, "", 0, "0")
        qp, _bad = _approve_quality(db, req, claim_pids, body.get("quality_profile_id"))
        _stamp_quality(db, req, claim_pids, qp, series=picked)
        if hasattr(db, "update_video_requests_metadata"):
            over_mon = body.get("monitor") if req["kind"] == "show" and body.get("monitor") else None
            if picked or over_mon or over_follow is not None:
                db.update_video_requests_metadata(
                    [r["id"] for r in claimed],
                    quality_profile_id=qp if picked else None,
                    monitor=over_mon, follow=over_follow)
        if held:
            db.set_video_requests_acquisition([r["id"] for r in claimed], "manual")
        else:
            _search_now(req, claim_pids)
        for r in claimed:
            _notify(r["profile_id"], f"{req['title']} was approved, " +
                    ("a release gets picked for it next" if held else "it's on the way"), "success")
        try:      # 'Request Approved' automation trigger
            from core.video.download_events import owned, publish
            # everyone who asked, not the one who approved
            publish("video_request_approved", owned({
                "kind": req["kind"], "title": req["title"],
                "requester": ", ".join(sorted({r.get("requester_name") or "" for r in claimed} - {""}))},
                [r.get("profile_id") for r in claimed]))
        except Exception:   # noqa: BLE001 - events never disturb the approval
            logger.exception("request-approved event publish failed")
        return jsonify({"success": True, "wished": wished, "kind": req["kind"],
                        "following": any(f is None or f for f in follow.values()),
                        "approved": len(claimed), "acquisition": "manual" if held else "auto"})

    @bp.route("/requests/<int:request_id>/search", methods=["POST"])
    def video_request_search(request_id):
        """#2467: Search now on an approved request, from the Requests page.
        the rows live on the requesters' wishlists, not the admin's, so every
        claimant's rows are cleared of their backoff and searched on every
        source (a title wished by two people is still one search)."""
        from . import access, get_video_db
        if not _is_admin() and not access.is_moderator():
            return jsonify({"success": False, "error": "Admin only."}), 403
        db = get_video_db()
        req = db.get_video_request(request_id)
        if not req:
            return jsonify({"success": False, "error": "Unknown request."}), 404
        if req.get("status") != "approved" or req.get("kind") not in ("movie", "show", "episode"):
            return jsonify({"success": False, "error": "Only an approved movie or show is searched."}), 409
        refused = _moderation_refusal(db, req)
        if refused:
            return refused
        pids = sorted({int(r.get("profile_id") or 1) for r in db.list_video_requests(status="approved", limit=1000)
                       if _claim_key(r) == _claim_key(req)} | {int(req.get("profile_id") or 1)})
        kind = "movie" if req["kind"] == "movie" else "episode"
        scope = req["kind"]
        sn = req.get("season_number") if scope == "episode" else None
        en = req.get("episode_number") if scope == "episode" else None
        try:
            from core.automation.handlers.video_process_wishlist import reset_source_cooldowns
            from core.video.wishlist_search import manual_search
            reset_source_cooldowns()
            out = {"queued": 0, "skipped": 0, "total": 0}
            for pid in pids:
                db.reset_wishlist_search_state(kind, req["tmdb_id"], season_number=sn,
                                               episode_number=en, profile_id=pid)
                res = manual_search(scope, req["tmdb_id"], season_number=sn, episode_number=en,
                                    all_sources=True, profile_id=pid)
                for k in ("queued", "skipped", "total"):
                    out[k] += int(res.get(k) or 0)
                if res.get("missing_target"):
                    out["missing_target"] = res["missing_target"]
        except Exception:  # noqa: BLE001
            logger.exception("request search failed for %s", request_id)
            return jsonify({"success": False, "error": "Search failed to start"}), 500
        return jsonify({"success": True, **out})

    @bp.route("/requests/approve-all", methods=["POST"])
    def video_request_approve_all():
        """Approve every pending title (each with its own requested seasons)."""
        from . import access, get_video_db
        if not _is_admin() and not access.is_moderator():
            return jsonify({"success": False, "error": "Admin only."}), 403
        db = get_video_db()
        seen, approved, failed, skipped = set(), 0, 0, 0
        for r in db.list_video_requests(status="pending"):
            key = _claim_key(r)
            if key in seen:
                continue
            seen.add(key)
            if _moderation_refusal(db, r) is not None:
                skipped += 1      # a moderator's own ask, or a kind they can't see
                continue
            # the single-approve route does the claim + acquisition + notes;
            # the body here is empty, so each title keeps its requested seasons
            resp = video_request_approve(r["id"])
            code = resp[1] if isinstance(resp, tuple) else 200
            if code == 200:
                approved += 1
            else:
                failed += 1
        return jsonify({"success": True, "approved": approved, "failed": failed, "skipped": skipped})

    @bp.route("/requests/<int:request_id>/deny", methods=["POST"])
    def video_request_deny(request_id):
        """Declines the title for everyone who asked for it, with the note."""
        from . import access, get_video_db
        if not _is_admin() and not access.is_moderator():
            return jsonify({"success": False, "error": "Admin only."}), 403
        db = get_video_db()
        req = db.get_video_request(request_id)
        if not req or req["status"] != "pending":
            return jsonify({"success": False, "error": "Unknown or already-resolved request."}), 404
        refused = _moderation_refusal(db, req)
        if refused:
            return refused
        body = request.get_json(silent=True) or {}
        note = (body.get("response") or "")[:500] or None
        claimed = db.claim_video_requests(req["kind"], req["tmdb_id"], resolved_by=_me(),
                                          resolved_by_name=_actor_name(),
                                          admin_response=note, status="denied",
                                          **_claim_scope(req))
        if not claimed:
            return jsonify({"success": False, "error": "Unknown or already-resolved request."}), 404
        for r in claimed:
            _notify(r["profile_id"], f"{req['title']} was declined" + (f": {note}" if note else ""),
                    "warning")
        try:      # 'Request Declined' automation trigger
            from core.video.download_events import owned, publish
            publish("video_request_denied", owned({
                "kind": req["kind"], "title": req["title"], "reason": note or "",
                "requester": ", ".join(sorted({r.get("requester_name") or "" for r in claimed} - {""}))},
                [r.get("profile_id") for r in claimed]))
        except Exception:   # noqa: BLE001 - events never disturb the decision
            logger.exception("request-denied event publish failed")
        return jsonify({"success": True, "denied": len(claimed)})

    @bp.route("/requests/resolved", methods=["DELETE"])
    def video_request_clear_resolved():
        """Clear request history: removes approved/denied rows (admin: all;
        member: their own). Pending requests are never touched, and approval
        side effects (wishlist/watchlist) stay."""
        from . import get_video_db
        removed = get_video_db().clear_resolved_video_requests(
            None if _is_admin() else _me())
        return jsonify({"success": True, "removed": removed})

    @bp.route("/requests/<int:request_id>", methods=["DELETE"])
    def video_request_withdraw(request_id):
        """Pending: a member withdraws their OWN request (admins any).
        Approved/denied: remove the row from history (same ownership rules).
        #2517: withdrawing an approved request that hasn't arrived stops it:
        its asker's wish goes too, unless another of their requests still
        wants the title. a request that arrived leaves the wishlist alone."""
        from . import get_video_db
        db = get_video_db()
        req = db.get_video_request(request_id)
        ok = db.delete_video_request(
            request_id,
            profile_id=None if _is_admin() else _me(),
            include_resolved=True)
        if not ok:
            return jsonify({"success": False, "error": "Not yours, or already gone."}), 404
        if req and req.get("status") == "approved" and not req.get("available_at"):
            try:
                _drop_withdrawn_wish(db, req)
            except Exception:  # noqa: BLE001 - the request is gone either way
                logger.exception("withdrawn request %s: its wish wasn't removed", request_id)
        return jsonify({"success": True})
