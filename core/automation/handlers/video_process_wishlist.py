"""Automation handlers: ``video_process_movie_wishlist`` / ``video_process_episode_wishlist``.

The Soulseek counterpart of the YouTube wishlist drain — the piece that finally makes the
people/airing scans pay off. For wished, RELEASED movies (and aired episodes) it searches
Soulseek, picks the best release per the quality profile, and enqueues the download; the
existing ``download_monitor`` finishes + organises + archives it, exactly like a manual grab.

Shape mirrors the YouTube drain (Boulder: "same standard"): the slow part — each item
needs a ~20s blocking Soulseek search — runs only a FEW at a time (``max_concurrent``,
"Max simultaneous searches"), and each run hands at most ``max_simultaneous_downloads``
items ("Max downloads per run", default 3) to the download clients. The rest stay
on the wishlist and are picked up on the next tick — no starvation, no loss. A ``guard``
keeps the next hourly tick from overlapping a run that's still working, so it can't
pile up.

Movies are gated on ``status='wanted'`` (released; skips 'monitored'/unreleased). Episodes
are all-wished (the airing scan only adds aired ones). Items already downloading are skipped
so re-runs never double-grab. The pick is the top ACCEPTED release — the ranker already
encodes the quality profile's accept/reject/score, so no extra rules here.

Shared automation side (may import ``core.video`` / ``api.video``); owns its own progress.
The search + enqueue are injected seams, so selection/pick/record are pure + unit-tested.
"""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.automation.deps import AutomationDeps
from utils.logging_config import get_logger

logger = get_logger("automation.video_process_wishlist")

# when the drain last warned that putting approved requests back failed (#2517)
_REFILE_WARNED_AT = -1e9


# ── pure helpers ──────────────────────────────────────────────────────────────
def acceptable_candidates(candidates: List[Dict[str, Any]],
                          min_rank: int = 0) -> List[Dict[str, Any]]:
    """Every release worth trying, best first. ``_evaluate_hits`` already sorts
    best-first (core/video/release_rank), so this just filters.

    ``min_rank`` > 0 = an UPGRADE pick for an owned item: only releases with a
    resolution STRICTLY better than the current copy qualify (a same-quality
    re-grab would just import_fail as 'not an upgrade' — the old re-download
    loop). Unknown-resolution releases can't prove they're better, so they
    don't qualify either."""
    from core.video.quality_eval import resolution_rank
    out = []
    for c in candidates or []:
        if not c.get("accepted"):
            continue
        if min_rank and resolution_rank(c.get("resolution")) <= min_rank:
            continue
        out.append(c)
    return out


def pick_best(candidates: List[Dict[str, Any]], min_rank: int = 0) -> Optional[Dict[str, Any]]:
    """The single best acceptable release, or None. Kept as the one-shot form of
    :func:`acceptable_candidates` for callers that only ever grab once."""
    top = acceptable_candidates(candidates, min_rank)
    return top[0] if top else None


# How many releases one drain pass will offer the download client for a single
# item before giving up on this run. The top pick being refused (already in the
# client, a magnet it won't parse, a dead tracker) used to abandon the item
# entirely and re-offer the SAME release an hour later, forever — a live row hit
# 133 identical refusals that way. Walking a few keeps one bad release from
# blocking an item without turning a stuck item into an indexer hammer.
MAX_GRAB_ATTEMPTS = 3
MIN_SEASON_PACK_EPISODES = 3
# a season that had an episode this recently is still airing: no pack exists
# yet, so its episodes are searched one by one (Sonarr only reaches for a
# season pack once the season has aired)
SEASON_PACK_QUIET_DAYS = 10
SOURCE_REFUSAL_LIMIT = 2
SOURCE_COOLDOWN_SECONDS = 6 * 60 * 60
_SOURCE_REFUSALS: Dict[tuple, int] = {}
_SOURCE_COOLDOWNS: Dict[tuple, float] = {}
_SOURCE_COOLDOWN_LOCK = threading.Lock()


def display_name(item: Dict[str, Any], media_type: str) -> str:
    """The human name for an item in logs and progress lines. Movie rows carry
    ``title``; episode rows carry ``show_title`` — reading only ``title`` is why
    every episode grab-refusal in the log said "refused for None"."""
    name = item.get("title") or item.get("show_title") or "?"
    if media_type == "episode":
        season = int(item.get("season_number") or 0)
        episode = item.get("episode_number")
        if episode is None:
            return "%s S%02d" % (name, season)
        return "%s S%02dE%02d" % (name, season, int(episode or 0))
    return str(name)


def enqueue_outcome(result: Any) -> Dict[str, Any]:
    """Normalise whatever the enqueue seam returned to ``{ok, error}``.

    The seam used to answer a bare bool and several callers/tests still do, so
    both shapes are accepted — but a bool cannot say WHY, and 'why' is the whole
    point: a client refusing a release is not the same event as the quality
    profile rejecting one, and conflating them is what made a stuck item report
    "none met your quality profile" about releases it had actually accepted."""
    if isinstance(result, dict):
        # unsafe: the release itself was refused for a program or shortcut in
        # it (#2502), not the client refusing a good one
        out = {"ok": bool(result.get("ok")), "error": result.get("error")}
        if result.get("unsafe"):
            out["unsafe"] = True
        # held by a grab guard (#2838): not the client refusing anything
        for flag in ("held", "skip", "stop", "paused"):
            if result.get(flag):
                out[flag] = True
        return out
    return {"ok": bool(result), "error": None}


def _candidate_source(cand: Dict[str, Any]) -> str:
    src = str((cand or {}).get("source") or "soulseek").strip().lower()
    return "torrent" if src == "extto" else (src or "soulseek")


def source_refusal_key(item: Dict[str, Any], media_type: str, cand: Dict[str, Any]) -> tuple:
    """The temporary cooldown identity: this wanted item on this transport."""
    return item_key(item, media_type), _candidate_source(cand)


def source_cooldown_remaining(item: Dict[str, Any], media_type: str, cand: Dict[str, Any],
                              *, now: Optional[float] = None) -> int:
    now = time.time() if now is None else float(now)
    key = source_refusal_key(item, media_type, cand)
    with _SOURCE_COOLDOWN_LOCK:
        until = float(_SOURCE_COOLDOWNS.get(key) or 0)
        if until <= now:
            _SOURCE_COOLDOWNS.pop(key, None)
            return 0
        return int(round(until - now))


def note_source_refusal(item: Dict[str, Any], media_type: str, cand: Dict[str, Any],
                        *, now: Optional[float] = None,
                        limit: int = SOURCE_REFUSAL_LIMIT,
                        cooldown_seconds: int = SOURCE_COOLDOWN_SECONDS) -> None:
    """After repeated client refusals, pause this item/source briefly.

    This is intentionally about the download client refusing an accepted release,
    not the quality profile rejecting a result. It keeps a bad torrent client/indexer
    handoff from being offered the same item every drain while other sources can
    still be tried on later passes.
    """
    now = time.time() if now is None else float(now)
    key = source_refusal_key(item, media_type, cand)
    with _SOURCE_COOLDOWN_LOCK:
        strikes = int(_SOURCE_REFUSALS.get(key) or 0) + 1
        _SOURCE_REFUSALS[key] = strikes
        if strikes >= max(1, int(limit or 1)):
            _SOURCE_COOLDOWNS[key] = now + max(1, int(cooldown_seconds or SOURCE_COOLDOWN_SECONDS))


def clear_source_refusal(item: Dict[str, Any], media_type: str, cand: Dict[str, Any]) -> None:
    key = source_refusal_key(item, media_type, cand)
    with _SOURCE_COOLDOWN_LOCK:
        _SOURCE_REFUSALS.pop(key, None)
        _SOURCE_COOLDOWNS.pop(key, None)


def reset_source_cooldowns() -> None:
    """Test/support hook: clear temporary in-process refusal memory."""
    with _SOURCE_COOLDOWN_LOCK:
        _SOURCE_REFUSALS.clear()
        _SOURCE_COOLDOWNS.clear()


def held_titles(db) -> Optional[Callable[[Dict[str, Any]], bool]]:
    """says whether a wishlist row's title is padlocked (reviewed and locked in
    the library manager), or None when nothing is. a padlocked title keeps the
    copy it has: no automatic upgrade replaces it."""
    try:
        ids = db.hands_off_tmdb_ids()
    except Exception:   # noqa: BLE001 - no answer means nothing is held
        return None
    if not ids.get("movie") and not ids.get("show"):
        return None

    def held(item: Dict[str, Any]) -> bool:
        show = "show_tmdb_id" in item
        try:
            tmdb = int(item.get("show_tmdb_id" if show else "tmdb_id"))
        except (TypeError, ValueError):
            return False
        return tmdb in ids["show" if show else "movie"]
    return held


def annotate_upgrades(items: List[Dict[str, Any]], cutoff_rank: int,
                      cutoff_for: Optional[Callable[[Dict[str, Any]], int]] = None,
                      held: Optional[Callable[[Dict[str, Any]], bool]] = None,
                      done: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Upgrade-until-cutoff eligibility over the wishlist rows (pure).

    Unowned items pass through untouched. Owned items (the queries annotate
    ``owned`` + ``owned_resolutions``) are judged against the cutoff:
      · already meet it       → skipped (their row should be gone; the Wishlist
                                Audit job sweeps stragglers)
      · below it              → kept, carrying ``_min_rank`` = the current
                                copy's rank so only strictly-better wins
      · resolution unreadable → skipped (can't prove an upgrade; the audit job
                                surfaces these)
    An empty cutoff ('always chase the best') means owned items are never
    'done' — they stay upgrade-eligible forever.

    ``cutoff_for`` (P2, per-title profiles): when given, each owned item is
    judged against ITS OWN profile's cutoff instead of the global
    ``cutoff_rank``. Still pure — the callable is injected.

    ``held``: says an owned item's title is padlocked. it is skipped, the
    copy it has stays.

    ``done``: when given, the owned items that already meet their cutoff are
    put in it, so the drain can take their rows off (#2644)."""
    from core.video.quality_eval import resolution_rank
    out = []
    for it in items or []:
        if not it.get("owned"):
            out.append(it)
            continue
        if held is not None and held(it):
            continue
        rks = [resolution_rank(r) for r in str(it.get("owned_resolutions") or "").split(",")
               if r.strip()]
        cur = max(rks, default=0)
        if cur == 0:
            continue
        eff_cutoff = cutoff_for(it) if cutoff_for is not None else cutoff_rank
        if eff_cutoff and cur >= eff_cutoff:
            if done is not None:
                done.append(it)
            continue
        it = dict(it)
        it["_min_rank"] = cur
        out.append(it)
    return out


def clear_finished_wishes(db, items: List[Dict[str, Any]], media_type: str) -> int:
    """wishlist rows for titles already owned at their cutoff come off (#2644).
    a file the media server found (not a download soulsync finished) never
    went through the download's own clean-up, so its row stayed on the
    wishlist reading Wanted, owned and never searched. each profile is
    judged by its own quality profile, as a landed download is; a profile
    whose cutoff is higher keeps its row. returns rows looked at."""
    if not items:
        return 0
    from core.video.download_monitor import _remove_satisfied_episode_wishes, _remove_satisfied_movie_wishes
    from core.video.quality_eval import resolution_rank
    n = 0
    for it in items:
        labels = [r.strip() for r in str(it.get("owned_resolutions") or "").split(",") if r.strip()]
        label = max(labels, key=resolution_rank, default="")
        if not resolution_rank(label):
            continue
        try:
            if media_type == "movie" and it.get("tmdb_id"):
                scope = ({"video_library_id": int(it["video_library_id"])}
                         if it.get("video_library_id") else {})
                _remove_satisfied_movie_wishes(db, int(it["tmdb_id"]), label, False, scope=scope)
                n += 1
            elif (media_type == "episode" and it.get("show_tmdb_id")
                  and it.get("season_number") is not None and it.get("episode_number") is not None):
                _remove_satisfied_episode_wishes(db, int(it["show_tmdb_id"]), int(it["season_number"]),
                                                 int(it["episode_number"]), label, False)
                n += 1
        except Exception:   # noqa: BLE001 - the next pass tries again
            logger.debug("clearing a finished wish failed", exc_info=True)
    if n:
        logger.info("video wishlist: %d %s row(s) already owned at their cutoff taken off", n, media_type)
    return n


def _cutoff_rank_for_item(item: Dict[str, Any]) -> int:
    """The cutoff rank under the item's OWN profile (per-title, P2)."""
    from api.video import get_video_db
    from core.video.quality_eval import resolution_rank
    from core.video.quality_profile import load_for_item
    return resolution_rank((load_for_item(get_video_db(), item) or {}).get("cutoff_resolution"))


def _default_cutoff_rank() -> int:
    """The profile cutoff as a resolution rank (0 = no cutoff set)."""
    from api.video import get_video_db
    from core.video.quality_eval import resolution_rank
    from core.video.quality_profile import load as load_profile
    return resolution_rank((load_profile(get_video_db()) or {}).get("cutoff_resolution"))


def per_item_cutoff(items: List[Dict[str, Any]], media_type: str) -> Optional[Callable[[Dict[str, Any]], int]]:
    """How the owned rows of one pass are judged: each by its own profile's
    cutoff (the profile it is searched under) when any row has a profile of
    its own, any library of the kind has a default profile or the kind has a
    default (new movies use / new shows use), else None, the one global read.
    the drain, search now and rss sync all ask this.

    it used to open only when some row in the pass had a profile, so an
    owned title whose library has a default profile was judged by Default's
    cutoff, or by its own, depending on what else was wanted that hour."""
    if any(it.get("quality_profile_id") for it in items or []):
        return _cutoff_rank_for_item
    try:
        from api.video import get_video_db
        from core.video.libraries import list_libraries
        from core.video.quality_profile import kind_default_id
        db = get_video_db()
        kind = "movie" if media_type == "movie" else "show"
        if kind_default_id(db, kind) or any(lib["quality_profile_id"] for lib in list_libraries(db, kind)):
            return _cutoff_rank_for_item
    except Exception:   # noqa: BLE001 - libraries unreadable: the global read, as before
        logger.debug("library profiles unreadable for the cutoff", exc_info=True)
    return None


# Scene names end in the release group: "Show.S01E01.1080p.WEB-DL-NTb". Take the
# tail after the last '-', minus any container extension. Deliberately blunt —
# a name we cannot read the group from must never be treated as "group ''",
# because an allow-list would then reject every unparsable release.
_GROUP_RE = re.compile(r"-([A-Za-z0-9_.]{2,})$")


def release_group(name: str) -> str:
    text = re.sub(r"\.(mkv|mp4|avi|ts|m2ts|wmv|mov)$", "", str(name or "").strip(), flags=re.I)
    m = _GROUP_RE.search(text)
    return m.group(1).strip() if m else ""


def title_overrides_for_item(item: Dict[str, Any], media_type: str) -> Dict[str, Any]:
    """This title's per-title acquisition overrides, read once per item.

    Cached on the item the way _source_snapshot is: the drain hands the same
    dict to search() and record_outcome(), so one db read covers the run.
    """
    cached = item.get("_overrides")
    if cached is not None:
        return cached
    blank = {"preferred_sources": [], "release_group_allow": [],
             "release_group_block": [], "pack_preference": "auto"}
    try:
        from api.video import get_video_db
        kind = "movie" if media_type == "movie" else "show"
        tmdb = item.get("tmdb_id") if media_type == "movie" else item.get("show_tmdb_id")
        out = get_video_db().title_overrides_for(
            kind, tmdb_id=tmdb, library_id=item.get("library_id")) or blank
    except Exception:   # noqa: BLE001 - an override lookup must never stop a grab
        logger.exception("title_overrides_for_item failed")
        out = blank
    item["_overrides"] = out
    return out


def with_friends(chain: List[str]) -> List[str]:
    """friends' servers after every source of your own, while one is searched
    for the wishlist and the order doesn't already place them"""
    if "friend" in chain:
        return chain
    try:
        from core.friends import copies_in, shelf
        return [*chain, "friend"] if shelf.searched(copies_in._db()) else chain
    except Exception:   # noqa: BLE001 - no friends: the chain as it is
        logger.debug("friends unreadable for the source chain", exc_info=True)
        return chain


def chain_for(chain: List[str], overrides: Dict[str, Any]) -> List[str]:
    """The download chain narrowed to this title's preferred sources, in the
    USER's order. An empty preference, or one naming nothing the global config
    offers, follows the global chain — never an empty chain, which would search
    nothing at all and look like 'no releases exist'."""
    want = [str(s).strip().lower() for s in (overrides or {}).get("preferred_sources") or []]
    if not want:
        return list(chain)
    picked = [s for s in want if s in chain]
    return picked or list(chain)


def apply_group_overrides(candidates: List[Dict[str, Any]],
                          overrides: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Mark releases this title refuses as rejected, with the reason.

    NOT a silent drop: the drain reports 'hits, none accepted' with each
    release's rejection note, and "you blocked that group" is exactly the sort
    of thing a user needs told. Dropping them instead reads as 'no releases
    exist', which is the lie the refusal work already fixed once.
    """
    allow = [str(g).strip().lower() for g in (overrides or {}).get("release_group_allow") or []]
    block = [str(g).strip().lower() for g in (overrides or {}).get("release_group_block") or []]
    if not allow and not block:
        return candidates or []
    for c in candidates or []:
        group = release_group(c.get("filename") or c.get("title") or "")
        low = group.lower()
        if block and low and low in block:
            c["accepted"] = False
            c["rejected"] = "release group %s is blocked for this title" % group
        elif allow and low not in allow:
            c["accepted"] = False
            c["rejected"] = ("release group %s is not on this title's allow list" % group
                             if group else "release group unknown; this title allows only %s"
                             % ", ".join(sorted(allow)))
    return candidates or []


def apply_refused_releases(candidates: List[Dict[str, Any]], refused: set) -> List[Dict[str, Any]]:
    """Mark releases this title already downloaded and refused at import as
    rejected. ``refused`` = {(username, filename)} from the download history."""
    if not refused:
        return candidates or []
    for c in candidates or []:
        if c.get("accepted") and (c.get("username"), c.get("filename")) in refused:
            c["accepted"] = False
            c["rejected"] = "already downloaded for this title and refused at import"
    return candidates or []


def apply_grabbed_releases(candidates: List[Dict[str, Any]], blocked: set) -> List[Dict[str, Any]]:
    """Mark releases already grabbed for this wished item as rejected
    (#2838). ``blocked`` = its wish blocklist entries
    (core/video/acq_guard.py): a release that was grabbed and the item is
    still wanted didn't land, so it is never grabbed for it again."""
    if not blocked:
        return candidates or []
    from core.video.acq_guard import ref_blocked
    for c in candidates or []:
        if c.get("accepted") and ref_blocked(blocked, c):
            c["accepted"] = False
            c["rejected"] = "already grabbed for this once and it didn't land"
    return candidates or []


def wish_keys(item: Dict[str, Any], media_type: str) -> List[str]:
    """The wish keys (core/video/acq_guard.py) one item's grab counts
    against: a season pack's member episodes, else the item itself."""
    from core.video.acq_guard import key_str
    members = item.get("_pack_members")
    if members and media_type != "movie":
        show = str(item.get("show_tmdb_id"))
        return [key_str(("episode", show, int(s), int(e))) for s, e in members]
    return [key_str(item_key(item, media_type))]


def _guard_db():
    from api.video import get_video_db
    return get_video_db()


def _item_blocklist(item: Dict[str, Any], media_type: str, db=None) -> set:
    try:
        from core.video.acq_guard import blocked_entries
        return blocked_entries(db or _guard_db(), wish_keys(item, media_type))
    except Exception:   # noqa: BLE001 - a read failure is no filter
        logger.debug("wish blocklist lookup failed", exc_info=True)
        return set()


def guard_grab(db, item: Dict[str, Any], best: Dict[str, Any], media_type: str) -> Optional[Dict[str, Any]]:
    """May this release be grabbed for this item now (#2838)? None = yes,
    else the enqueue answer: ``{ok: False, error, held: True}`` plus
    ``skip`` (not this release: already grabbed for the item), ``stop``
    (nothing for this item now: its budget or its wait) or ``paused`` (the
    breaker holds automatic grabs).

    A person's search (``_manual`` / ``_user_initiated``) skips the waits
    and the breaker; one they started for a single item gives it a fresh
    budget. The monitor's next-release retry (``_auto_retry``) skips only
    the wait: it replaces a release that just failed."""
    from core.video import acq_guard as g
    keys = wish_keys(item, media_type)
    label = display_name(item, media_type)
    manual = bool(item.get("_user_initiated") or item.get("_manual"))
    try:
        if item.get("_user_initiated"):
            g.reset(db, keys)
        if g.ref_blocked(g.blocked_entries(db, keys), best):
            return {"ok": False, "held": True, "skip": True,
                    "error": "already grabbed for %s once and it didn't land" % label}
        if not manual:
            why = g.breaker_check(db)
            if why:
                return {"ok": False, "held": True, "paused": True, "error": why}
        held = g.gate(db, keys, backoff=not manual and not item.get("_auto_retry"), label=label)
        if held:
            return {"ok": False, "held": True, "stop": True, "error": held["why"]}
    except Exception:   # noqa: BLE001 - an unreadable guard never wedges a grab
        logger.warning("grab guard unreadable for %s", label, exc_info=True)
    return None


def note_grab(db, item: Dict[str, Any], best: Dict[str, Any], media_type: str) -> None:
    """count a grab that started against its item, and block its release
    for it (#2838). best effort"""
    try:
        from core.video.acq_guard import record_grab
        record_grab(db, wish_keys(item, media_type), best,
                    auto=not (item.get("_user_initiated") or item.get("_manual")))
    except Exception:   # noqa: BLE001 - bookkeeping never fails a grab
        logger.warning("grab guard bookkeeping failed for %s", display_name(item, media_type),
                       exc_info=True)


def in_flight(item: Dict[str, Any], media_type: str, active) -> bool:
    """Is this item already being handled: its own download, a season pack
    of its season (an episode used to be searched while its season pack
    downloaded), or a parked import (``_default_active_keys``)?"""
    key = item_key(item, media_type)
    if key in active:
        return True
    return key[0] == "episode" and ("season", key[1], key[2]) in active


def _refused_for_item(item: Dict[str, Any], media_type: str) -> set:
    """The refused pairs for this wished item. Best-effort: a read failure is no filter."""
    try:
        from api.video import get_video_db
        if media_type == "movie":
            return get_video_db().refused_release_pairs(item.get("tmdb_id"))
        return get_video_db().refused_release_pairs(
            item.get("show_tmdb_id"), item.get("season_number"), item.get("episode_number"))
    except Exception:   # noqa: BLE001 - an assist, never blocks a search
        logger.debug("refused-release lookup failed", exc_info=True)
        return set()


def item_key(item: Dict[str, Any], media_type: str) -> tuple:
    """Stable identity for de-duping a wished item against active downloads."""
    if media_type == "movie":
        # a copy wanted in another library (#2029) is its own item
        if item.get("video_library_id"):
            return ("movie", str(item.get("tmdb_id")), int(item["video_library_id"]))
        return ("movie", str(item.get("tmdb_id")))
    if item.get("episode_number") is None and item.get("season_number") is not None:
        return ("season", str(item.get("show_tmdb_id")), int(item.get("season_number") or 0))
    return ("episode", str(item.get("show_tmdb_id")),
            int(item.get("season_number") or 0), int(item.get("episode_number") or 0))


def active_download_keys(active: Iterable[Dict[str, Any]]) -> set:
    """Identity keys for the movie/episode downloads already in flight, so we don't
    re-grab them. Episodes read season/episode out of the row's ``search_ctx``."""
    keys = set()
    for d in active or []:
        kind = str(d.get("kind") or "").lower()
        if kind == "movie":
            if d.get("video_library_id"):
                keys.add(("movie", str(d.get("media_id")), int(d["video_library_id"])))
            else:
                keys.add(("movie", str(d.get("media_id"))))
        elif kind in ("episode", "show", "season"):
            ctx = d.get("search_ctx")
            if isinstance(ctx, str):
                try:
                    ctx = json.loads(ctx)
                except (ValueError, TypeError):
                    ctx = {}
            ctx = ctx if isinstance(ctx, dict) else {}
            season = int(ctx.get("season") or 0)
            episode = ctx.get("episode")
            if episode is None:
                keys.add(("season", str(d.get("media_id")), season))
            else:
                keys.add(("episode", str(d.get("media_id")), season, int(episode or 0)))
    return keys


def _packable_episode(item: Dict[str, Any]) -> bool:
    """Whether an episode row is safe to fold into an automatic season-pack try."""
    if item.get("owned") or item.get("_min_rank"):
        return False
    if item.get("episode_number") is None or item.get("season_number") is None:
        return False
    if item.get("alt_exclusive"):
        # its show is kept in another order (#3224): a pack of its season
        # here is a pack of another one
        return False
    if str(item.get("series_type") or "").strip().lower() in ("daily", "anime"):
        return False
    return bool(item.get("show_tmdb_id") and item.get("show_title"))


def season_still_airing(rows: List[Dict[str, Any]], today: Optional[str] = None,
                        quiet_days: int = SEASON_PACK_QUIET_DAYS) -> bool:
    """Whether a show season is still airing, from its newest known air date
    (the library's last episode for the season, or the wished episodes' own
    dates). nothing known at all counts as aired, the pack try still falls back
    to the episodes."""
    import datetime as _dt
    dates = []
    for r in rows or []:
        for value in (r.get("season_last_air"), r.get("air_date")):
            text = str(value or "")[:10]
            if len(text) == 10:
                dates.append(text)
    if not dates:
        return False
    today_d = _dt.date.fromisoformat(today) if today else _dt.date.today()
    try:
        newest = _dt.date.fromisoformat(max(dates))
    except ValueError:
        return False
    return newest > today_d - _dt.timedelta(days=quiet_days)


def season_pack_requests(items: List[Dict[str, Any]], active: Iterable,
                         min_missing: int = MIN_SEASON_PACK_EPISODES,
                         today: Optional[str] = None) -> List[Dict[str, Any]]:
    """Synthetic season-search rows for shows with many missing episodes.

    The ordinary drain receives one wishlist row per episode. When several rows
    belong to the same show season, searching each SxxExx first burns indexer
    budget and misses the release shape Sonarr prefers: one season pack. This
    groups only straightforward missing standard episodes; upgrades, daily/anime
    numbering, seasons with an in-flight member, and seasons still airing (no
    pack can exist yet) stay on the per-episode path. Each pack carries its
    member rows, so a pack search that finds nothing falls back to them.
    """
    try:
        floor = max(2, int(min_missing or MIN_SEASON_PACK_EPISODES))
    except (TypeError, ValueError):
        floor = MIN_SEASON_PACK_EPISODES
    active_set = set(active or set())
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for it in items or []:
        if not _packable_episode(it):
            continue
        key = (str(it.get("show_tmdb_id")), int(it.get("season_number") or 0))
        groups.setdefault(key, []).append(it)

    out: List[Dict[str, Any]] = []
    for (show_id, season), rows in groups.items():
        if len(rows) < floor:
            continue
        if ("season", show_id, season) in active_set:
            continue
        if any(("episode", show_id, season, int(r.get("episode_number") or 0)) in active_set
               for r in rows):
            continue
        if season_still_airing(rows, today=today):
            continue
        first = rows[0]
        pack = dict(first)
        pack["episode_number"] = None
        pack["episode_title"] = None
        pack["_pack_members"] = [
            (int(r.get("season_number") or 0), int(r.get("episode_number") or 0)) for r in rows]
        pack["_pack_rows"] = list(rows)
        out.append(pack)
    return out


def _acceptable_titles(primary: Any, kind: str, tmdb_id: Any, season: Any = None) -> List[str]:
    """[primary title, *TMDB aliases, *your own] — deduped, primary first. The alias
    set the release-title gate matches against (so a release named by a known aka still
    matches). Best-effort: just the primary when TMDB is unavailable.

    Manual aliases are the arr answer to the case TMDB does not cover. Its list
    carries "Big Brother US" for "Big Brother (US)" and nothing at all for
    "Password (2022)" — a DATA gap, not a matching-logic one. Radarr and Sonarr
    both let you add the missing name by hand rather than inferring it, and the
    reason is exactly what inference costs here: stripping a title's bracket
    collides "Avatar: The Last Airbender (2024)" with the 2005 series.
    """
    aliases: List[str] = []
    if tmdb_id:
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            aliases = get_video_enrichment_engine().alt_titles_for(kind, tmdb_id) or []
        except Exception:   # noqa: BLE001 - a matching assist must never break a grab
            aliases = []
    try:
        from api.video import get_video_db
        aliases = list(aliases) + list(
            get_video_db().title_overrides_for(kind, tmdb_id=tmdb_id).get("manual_aliases") or [])
    except Exception:   # noqa: BLE001 - same: an assist never blocks a grab
        logger.debug("manual aliases unavailable for %s %s", kind, tmdb_id, exc_info=True)
    # an anime's AniList names (romaji, english, that season's synonyms): the
    # scene names anime releases those ways ("Shingeki no Kyojin"). per season,
    # so season 2's "JJK2" never accepts a release for season 1
    try:
        from api.video import get_video_db
        aliases = list(aliases) + list(get_video_db().anime_titles_for(kind, tmdb_id, season))
    except Exception:   # noqa: BLE001 - same: an assist never blocks a grab
        logger.debug("anime titles unavailable for %s %s", kind, tmdb_id, exc_info=True)
    out, seen = [], set()
    for t in [primary, *aliases]:
        t = str(t or "").strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def tmdb_identity(kind: str, tmdb_id: Any) -> Dict[str, Any]:
    """TMDB's {name, original_name, year, aliases} for a title, cached by the
    enrichment engine. {} when TMDB can't say; never raises."""
    if not tmdb_id:
        return {}
    try:
        from core.video.enrichment.engine import get_video_enrichment_engine
        fn = getattr(get_video_enrichment_engine(), "title_identity", None)
        return (fn(kind, tmdb_id) or {}) if fn else {}
    except Exception:   # noqa: BLE001 - a matching assist must never break a grab
        logger.debug("tmdb identity unavailable for %s %s", kind, tmdb_id, exc_info=True)
        return {}


# how many names one search asks the indexers under: the library's title,
# TMDB's own (english) name and the original-language one. each extra name
# is one more text query per search, so this stays small
MAX_SEARCH_TITLES = 3
# and at most this many more, the names the countries you picked know the
# title by (#2367)
MAX_REGIONAL_TITLES = 2


def _alt_title_countries() -> List[str]:
    """the countries whose titles a search asks under too (Downloads
    settings, #2367). [] when unset or unreadable"""
    try:
        from api.video import get_video_db
        from core.video.download_config import normalize_countries
        return normalize_countries(get_video_db().get_setting("alt_title_countries"))
    except Exception:   # noqa: BLE001 - an extra name is an assist, never a blocker
        return []


def search_titles(primary: Any, kind: str, tmdb_id: Any) -> List[str]:
    """The names to SEARCH a title under, primary first, at most
    MAX_SEARCH_TITLES, two names that fold to the same text counted once.

    one name was all a search ever sent, and it was the library's, so a show
    whose server is in french was only searched as "L'amour sous couverture"
    and the releases named "Love in Disguise" were never found (#2021).
    Sonarr searches a series under its scene titles the same way."""
    from core.video.release_parse import normalize_title
    ident = tmdb_identity(kind, tmdb_id)
    out, seen = [], set()
    for t in (primary, ident.get("name"), ident.get("original_name")):
        t = str(t or "").strip()
        key = normalize_title(t) if t else ""
        if t and key and key not in seen:
            seen.add(key)
            out.append(t)
        if len(out) >= MAX_SEARCH_TITLES:
            break
    # the names the countries you picked know it by (#2367): private
    # trackers index "Dragons", not "How to Train Your Dragon". asked
    # right after the library's own name, so they're never the ones cut
    regional = ident.get("regional") if isinstance(ident.get("regional"), dict) else {}
    extra = []
    for country in _alt_title_countries():
        for t in regional.get(country) or []:
            t = str(t or "").strip()
            key = normalize_title(t) if t else ""
            if t and key and key not in seen and len(extra) < MAX_REGIONAL_TITLES:
                seen.add(key)
                extra.append(t)
    return out[:1] + extra + out[1:]


_TITLE_YEAR = re.compile(r"\((\d{4})\)\s*$")


def show_year_for(item: Dict[str, Any]) -> Optional[str]:
    """The SHOW's year (its first-air year) for an episode row, or None.

    never the episode's own air year. that was what this used, so a release
    named the way the scene names a year-disambiguated show,
    'Dark.Matter.2024.S02E08', was rejected as "Wrong year (2024, wanted 2026)"
    by the drain and again by the importer, and the right episode sat on the
    wishlist forever. the library's show year first, then a "(2024)" in the
    title, then TMDB's first-air year, else no year at all (no year means no
    year judgement).

    the TMDB step is #2027: a show that isn't in the library has no library
    year, so 'The.Office.2024.S01E01' passed for The Office (2005) and was
    sent to the download client."""
    year = item.get("show_year")
    try:
        if year:
            return str(int(str(year)[:4]))
    except (TypeError, ValueError):
        pass
    m = _TITLE_YEAR.search(str(item.get("show_title") or "").strip())
    if m:
        return m.group(1)
    ty = tmdb_identity("show", item.get("show_tmdb_id")).get("year")
    return str(ty) if ty else None


def search_context(item: Dict[str, Any], media_type: str) -> Dict[str, Any]:
    """The ``search_ctx`` the download row carries (drives the monitor's requery).
    Carries ``titles`` — the primary title plus TMDB aliases — so both the initial pick
    and every retry gate releases against the full alias set."""
    if media_type == "movie":
        # a movie row without a year (#2027): TMDB's, so the year gate runs
        ctx = {"scope": "movie", "title": item.get("title"),
               "year": item.get("year") or tmdb_identity("movie", item.get("tmdb_id")).get("year")}
        tmdb_id, kind = item.get("tmdb_id"), "movie"
    else:
        scope = "season" if item.get("episode_number") is None and item.get("season_number") is not None else "episode"
        ctx = {"scope": scope, "title": item.get("show_title"),
               "season": item.get("season_number"),
               "episode": item.get("episode_number"),
               "year": show_year_for(item),
               # full air date — daily series (Daily Show / Kimmel / soaps) release by
               # DATE, not SxxExx; the ranker + retry queries key off this.
               "air_date": (str(item.get("air_date") or "")[:10] or None)}
        if scope == "episode" and item.get("episode_title"):
            # the naming template's $episodetitle (the import also looks it up)
            from database.video_database import real_episode_title
            if real_episode_title(item["episode_title"]):
                ctx["episode_title"] = str(item["episode_title"]).strip()
        if scope == "season":
            ctx.pop("episode", None)
            ctx.pop("air_date", None)
        elif item.get("alt_season") is not None and item.get("alt_episode") is not None:
            # the scene (TVDB) numbering, when it differs from TMDB's: queried
            # and accepted alongside it (core/video/numbering.py)
            ctx["alt_season"] = int(item["alt_season"])
            ctx["alt_episode"] = int(item["alt_episode"])
            if item.get("alt_exclusive"):
                ctx["alt_exclusive"] = True
        # Series type (P8): daily/anime shows QUERY differently. Anime also carries
        # the wanted ABSOLUTE episode number (scene anime is numbered 'Show - 1071',
        # no season) — derived from the library's episode list, best-effort.
        stype = str(item.get("series_type") or "").strip().lower()
        if stype in ("daily", "anime"):
            ctx["series_type"] = stype
        if stype == "anime":
            try:
                from api.video import get_video_db
                ctx["absolute"] = get_video_db().episode_absolute_number(
                    item.get("show_tmdb_id"), item.get("season_number"),
                    item.get("episode_number"))
            except Exception:   # noqa: BLE001 - a numbering assist must never break a grab
                ctx["absolute"] = None
        tmdb_id, kind = item.get("show_tmdb_id"), "show"
    # the anime id map numbers seasons the scene (TVDB) way: alt_season when
    # TMDB's numbering differs
    anime_season = ctx.get("alt_season", ctx.get("season")) if kind == "show" else None
    titles = _acceptable_titles(ctx["title"], kind, tmdb_id, anime_season)
    if len(titles) > 1:
        ctx["titles"] = titles
    # the names the indexers are asked under (#2021). only when there is more
    # than the one, so a ctx keeps its old shape otherwise
    names = search_titles(ctx["title"], kind, tmdb_id)
    if len(names) > 1:
        ctx["search_titles"] = names
    # External ids for the indexer search. Prowlarr's structured tvsearch/movie
    # queries take tvdbid/imdbid/tmdbid and route each to the indexers that can
    # resolve it — the id-aware path Sonarr/Radarr rely on so they never depend on
    # a title matching scene spelling. The plumbing accepted these from day one;
    # nothing ever filled them, so every automated search was free text.
    ids = {"tmdb_id": tmdb_id, "imdb_id": item.get("imdb_id")}
    if media_type != "movie":
        ids["tvdb_id"] = item.get("tvdb_id")
    # a row with no imdb/tvdb id of its own takes TMDB's, the same ids the
    # Get and Manual search modals search by (#2224)
    if tmdb_id and any(not v for v in ids.values()):
        tident = tmdb_identity(kind, tmdb_id)
        for key in ids:
            if not ids[key] and tident.get(key):
                ids[key] = tident[key]
    ctx.update({k: v for k, v in ids.items() if v})
    return ctx


def _library_profile(item: Dict[str, Any]) -> Optional[int]:
    """The default profile of the item's video library (#2029), or None.
    Best-effort: never stops a grab."""
    try:
        from api.video import get_video_db
        from core.video.quality_profile import library_profile_for_item
        return library_profile_for_item(get_video_db(), item)
    except Exception:   # noqa: BLE001
        return None


def build_download_record(item: Dict[str, Any], best: Dict[str, Any], candidates: List[Dict[str, Any]],
                          *, media_type: str, target_dir: str, query: Any) -> Dict[str, Any]:
    """The ``add_video_download`` row for a chosen release — identical shape to a manual
    grab, so the monitor finishes it the same way (other accepted hits become the retry
    pool)."""
    ctx = search_context(item, media_type)
    # stash the chosen source's peer stats so the drawer can show its availability snapshot
    # (free slot / queue depth / speed at grab time). Retry ignores the extra key.
    peer = {k: best.get(k) for k in ("slots", "queue", "speed", "availability") if best.get(k) is not None}
    if peer:
        ctx = {**ctx, "peer": peer}
    if item.get("_user_initiated"):
        ctx = {**ctx, "user_initiated": True, "import_policy": "user_replace"}
    media_id = str(item.get("tmdb_id") if media_type == "movie" else item.get("show_tmdb_id"))
    source = str(best.get("source") or "soulseek").lower()
    transport_source = "torrent" if source == "extto" else source
    row_kind = "show" if media_type == "episode" and ctx.get("scope") == "season" else media_type
    common = {
        "kind": row_kind, "title": ctx["title"],
        "release_title": best.get("title") or best.get("filename"),
        "size_bytes": int(best.get("size_bytes") or 0), "quality_label": best.get("quality_label"),
        "target_dir": target_dir, "status": "downloading",
        "media_id": media_id, "media_source": "tmdb", "year": ctx.get("year"),
        "poster_url": item.get("poster_url"), "search_ctx": json.dumps(ctx), "attempts": 0,
        # the profile this grab was judged under — the monitor's cutoff/requery
        # decisions stay consistent even if the title is reassigned mid-flight
        # (no profile of its own: its library's default, #2029)
        "quality_profile_id": item.get("quality_profile_id") or _library_profile(item),
        # a second copy's library (#2029): the import files it there and
        # judges only the copy already in that library
        "video_library_id": item.get("video_library_id"),        # whose wish it is: a member sees the grab of their own request on
        # Downloads (it showed only to the admin, #2438)
        "profile_id": item.get("profile_id"),
    }
    if transport_source == "soulseek":
        rest = [c for c in (candidates or []) if c.get("filename") != best.get("filename")]
        return {**common, "source": "soulseek", "username": best.get("username"),
                "filename": best.get("filename"), "candidates": json.dumps(rest),
                "tried_queries": json.dumps([query] if query else []),
                "tried_files": json.dumps([best.get("filename")])}
    # torrent / usenet — tracked by the client ref the grab returned; no Soulseek requery pool.
    return {**common, "source": transport_source, "username": best.get("username"),   # indexer (display)
            # keep the indexer ID too, not just its name. the seeding sweep needs a
            # stable key to look up that tracker's own seed goal.
            "indexer_id": best.get("indexer_id"),
            "filename": best.get("title") or best.get("filename"), "client_ref": best.get("_client_ref"),
            "client_id": best.get("_client_id"), "routing_key": best.get("_routing_key"),
            "candidates": json.dumps([]), "tried_queries": json.dumps([]), "tried_files": json.dumps([])}


# ── production seams ──────────────────────────────────────────────────────────
def _default_fetch_items(media_type: str) -> List[Dict[str, Any]]:
    from api.video import get_video_db
    db = get_video_db()
    if media_type == "movie":
        return db.movie_wishlist_to_download()
    from core.video.numbering import annotate
    return annotate(db.episode_wishlist_to_download(), db=db)


def _default_still_wanted(item: Dict[str, Any], media_type: str) -> bool:
    """Is this item still on anyone's wishlist? Fails open: a DB hiccup must
    not stop the drain from grabbing what it was asked to."""
    try:
        from api.video import get_video_db
        db = get_video_db()
        if media_type == "movie":
            return db.wishlist_has("movie", tmdb_id=item.get("tmdb_id"))
        return db.wishlist_has("episode", tmdb_id=item.get("show_tmdb_id"),
                               season_number=item.get("season_number"),
                               episode_number=item.get("episode_number"))
    except Exception:   # noqa: BLE001 - visibility check, never a blocker
        logger.debug("still_wanted check failed", exc_info=True)
        return True


def _backfill_movie_available_dates(limit: int = 25) -> None:
    """Resolve the DOWNLOADABLE (home/digital) date for wished movies that don't have one yet —
    TMDB digital/physical, or theatrical + a home-release window (Radarr's 'minimum availability
    = released'). This is what lets the drain SKIP a film that's still only in cinemas instead of
    grabbing a wrong/fake copy. Bounded per run + engine-cached; best-effort. A past-date sentinel
    is stored when TMDB knows nothing, so it isn't re-queried forever (the year check still guards)."""
    try:
        from api.video import get_video_db
        from core.video.enrichment.engine import get_video_enrichment_engine
        db = get_video_db()
        # One-time reset: an earlier version anchored the estimate on TMDB PREMIERE dates
        # (festival screenings months before release), so previously-derived dates are wrong.
        # Wipe them once and re-derive with the wide-theatrical logic.
        if db.get_setting("avail_dates_logic") != "v2":
            db.clear_wishlist_movie_release_dates()
            db.set_setting("avail_dates_logic", "v2")
        need = db.wishlist_movies_missing_release_date(limit)
        if not need:
            return
        eng = get_video_enrichment_engine()
        for tmdb_id in need:
            try:
                db.set_wishlist_release_date(tmdb_id, eng.movie_available_date(tmdb_id) or "1970-01-01")
            except Exception:   # noqa: BLE001 - one lookup failing shouldn't stall the rest
                logger.debug("available-date backfill failed for %s", tmdb_id, exc_info=True)
    except Exception:   # noqa: BLE001 - the backfill is an assist; never block the drain
        logger.debug("movie available-date backfill failed", exc_info=True)


def _default_active_keys(media_type: str) -> set:
    """what's in flight: the active downloads, and the finished ones parked
    waiting for their import (#2838), which nothing searches again"""
    from api.video import get_video_db
    db = get_video_db()
    keys = active_download_keys(db.get_active_video_downloads())
    try:
        from core.video.acq_guard import parked_keys
        keys |= parked_keys(db)
    except Exception:   # noqa: BLE001 - unreadable: the active rows alone, as before
        logger.debug("parked import lookup failed", exc_info=True)
    return keys


def _default_target_dir(media_type: str) -> str:
    from api.video import get_video_db
    db = get_video_db()
    if media_type == "movie":
        main = db.get_setting("movies_path") or db.get_setting("transfer_path") or ""
    else:
        main = db.get_setting("tv_path") or ""
    if main:
        return main
    # no main folder: a custom default library (#2029) still has somewhere to
    # file new titles
    try:
        from core.video.libraries import list_libraries
        lib = next((x for x in list_libraries(db, "movie" if media_type == "movie" else "show")
                    if x["is_default"] and x["usable"]), None)
        return lib["path"] if lib else ""
    except Exception:   # noqa: BLE001 - no libraries: no folder, as before
        return ""


def _default_route_type(item: Dict[str, Any]) -> Optional[str]:
    """Which folder-routing type a wished episode's show has. The wishlist query
    already carries it (``route_series_type``); for a show in no library with no
    stored type yet, TMDB is asked once (core.video.anime_hint). Best-effort."""
    st = item.get("route_series_type")
    if st:
        return st
    tmdb = item.get("show_tmdb_id")
    if not tmdb:
        return None
    try:
        from api.video import get_video_db
        from core.video.anime_hint import ensure_show_type_hint
        return ensure_show_type_hint(get_video_db(), tmdb)
    except Exception:   # noqa: BLE001 - routing falls back to the TV folder
        return None


def _default_four_k_dir(media_type: str) -> str:
    """The 4K library for this kind ('' while it's switched off). Best-effort:
    an unreadable setting reads as off, never stalls the drain."""
    try:
        from api.video import get_video_db
        from core.video.library_roots import four_k_path
        return four_k_path(get_video_db(), "movie" if media_type == "movie" else "episode")
    except Exception:   # noqa: BLE001 - routing falls back to the main folder
        return ""


def _default_anime_4k_dir(media_type: str) -> str:
    """The Anime 4K library ('' while it's switched off, and for movies).
    Best-effort: an unreadable setting reads as off, never stalls the drain."""
    if media_type == "movie":
        return ""
    try:
        from api.video import get_video_db
        from core.video.library_roots import four_k_path
        return four_k_path(get_video_db(), "anime")
    except Exception:   # noqa: BLE001 - routing falls back to the anime folder
        return ""


def _default_profile_library(item: Dict[str, Any]) -> str:
    """Which library the item's quality profile files it in ('main' / '4k')."""
    try:
        from api.video import get_video_db
        from core.video.quality_profile import load_for_item
        return str(load_for_item(get_video_db(), item).get("library") or "main")
    except Exception:   # noqa: BLE001 - routing falls back to the main folder
        return "main"


def _default_pick_library(item: Dict[str, Any], media_type: str,
                          profile_library: Callable[[], str]) -> Optional[Dict[str, Any]]:
    """The video library (#2029) a wished item files into: picked for its
    row, picked for the title, the anime one by its show's type, the 4K one
    by its profile, the rules, the default (core.video.libraries.choose).
    None when it can't be read, which routes the way it did before libraries
    existed."""
    try:
        from api.video import get_video_db
        from core.video.libraries import choose
        db = get_video_db()
        kind = "movie" if media_type == "movie" else "show"
        tmdb = item.get("tmdb_id") if media_type == "movie" else item.get("show_tmdb_id")
        title = item.get("title") if media_type == "movie" else (item.get("show_title") or item.get("title"))
        # an episode's show type, the way its folder is decided (only read
        # while the anime library is in use)
        series_type = (lambda: _routing_type_for(item)) if media_type == "episode" else None
        lib = choose(db, kind, tmdb_id=tmdb, explicit_id=item.get("video_library_id"),
                     profile_library=profile_library, title=title, series_type=series_type)
        if lib and tmdb and not item.get("video_library_id"):
            # where the title's own wish files into, for the wanted list's
            # library filter (a no-op write when nothing moved)
            db.stamp_filed_library(kind, tmdb, lib["id"])
        return lib
    except Exception:   # noqa: BLE001 - routing falls back to the main folder
        logger.debug("library pick failed", exc_info=True)
        return None


def _library_dir(lib: Dict[str, Any], root: str, four_k_root: str,
                 anime_root: str = "", anime_4k_root: str = "") -> str:
    """The folder of a chosen library: the main one is the caller's root, the
    4K one its 4K root and the anime ones its anime roots (so a caller's own
    folders win), a custom one its own folder."""
    if lib.get("builtin") == "main":
        return root
    if lib.get("builtin") == "4k":
        return four_k_root or root
    if lib.get("builtin") == "anime":
        return anime_root or root
    if lib.get("builtin") == "anime4k":
        return anime_4k_root or anime_root or root
    return str(lib.get("path") or "") or root


def item_target_dir(item: Dict[str, Any], media_type: str, root: str, anime_root: str,
                    four_k_root: str, route_type: Callable[[Dict[str, Any]], Optional[str]],
                    profile_library: Callable[[Dict[str, Any]], str],
                    pick_library: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
                    anime_4k_root: str = "") -> str:
    """The folder ONE wished item is filed in. A library picked for the item
    or its title by hand; else the anime library by the show's routing type
    (never the genre tag; Anime 4K when its quality profile says 4K and that
    library is on); else its library (#2029: the 4K one when its quality
    profile says 4K and that library is on, a library whose rules match, the
    default one); else the main folder. The profile is only read while a 4K
    folder is set. Shared by the drain and RSS sync so both route the same
    way. Without ``pick_library`` it routes the way it did before libraries
    existed: the anime folder (``anime_4k_root`` by the profile), else the 4K
    folder, else the main one."""
    from core.video.libraries import ANIME_BUILTINS

    def profile():
        return profile_library(item) if four_k_root or anime_4k_root else "main"

    lib = pick_library(item, media_type, profile) if pick_library else None
    if lib and (lib.get("why") in ("picked", "assigned") or lib.get("builtin") in ANIME_BUILTINS):
        return _library_dir(lib, root, four_k_root, anime_root, anime_4k_root)
    if media_type == "episode" and anime_root:
        from core.video.download_pipeline import tv_root_for
        anime = tv_root_for(route_type(item), "", anime_root)
        # the library decides while an anime library is in use; this is the
        # way it routed before (no library could be read, or no anime folder)
        if anime and not (lib and _anime_library_in_use()):
            if anime_4k_root and profile_library(item) == "4k":
                return anime_4k_root
            return anime
    if lib:
        return _library_dir(lib, root, four_k_root)
    if four_k_root and profile_library(item) == "4k":
        return four_k_root
    return root


def _anime_library_in_use() -> bool:
    """an anime library has a folder: then the library choice files anime,
    and the anime folder check above stays out of it. Best-effort: False
    when it can't be read (routes as before)."""
    try:
        from api.video import get_video_db
        from core.video.libraries import list_libraries
        return any(x["builtin"] == "anime" and x["usable"] for x in list_libraries(get_video_db(), "show"))
    except Exception:   # noqa: BLE001 - routes the way it did before libraries
        return False


def _default_anime_dir() -> str:
    """The optional anime library folder ('' = off: anime shows use the TV folder).
    Best-effort: an unreadable setting reads as off, never stalls the drain."""
    try:
        from api.video import get_video_db
        return get_video_db().get_setting("anime_path") or ""
    except Exception:   # noqa: BLE001 - routing falls back to the TV folder
        return ""


def _routing_type_for(item: Dict[str, Any]) -> Optional[str]:
    """``_default_route_type`` for an item that may not come from a wishlist
    query (a repair grab carries only ``show_tmdb_id``): the library's rule
    first -- set by hand, an anime-marked library, or a stored hint, never the
    genre -- and TMDB only for a show in no library with no stored type."""
    st = item.get("route_series_type")
    if st:
        return st
    tmdb = item.get("show_tmdb_id")
    if not tmdb:
        return None
    try:
        from api.video import get_video_db
        st = get_video_db().routing_series_type(tmdb_id=tmdb)
    except Exception:   # noqa: BLE001 - routing falls back to the TV folder
        st = None
    if st and st != "standard":
        return st
    return _default_route_type(item)


def grab_target_dir(item: Dict[str, Any], media_type: str, root: str) -> str:
    """``item_target_dir`` for the grab paths that are not the drain or RSS
    sync (wishlist search now, repair grabs): reads the anime and 4K folders
    itself, so an anime show's episode goes to the anime folder and a title
    whose profile says 4K goes to the 4K folder from these paths too."""
    if not root:
        return root
    anime_root = _default_anime_dir() if media_type == "episode" else ""
    return item_target_dir(item, media_type, root, anime_root,
                           _default_four_k_dir(media_type),
                           _routing_type_for, _default_profile_library,
                           _default_pick_library, anime_4k_root=_default_anime_4k_dir(media_type))


def _extto_hits_for_context(ctx: Dict[str, Any]) -> tuple:
    from core.video.extto_search import extto_search
    from core.video.slskd_search import build_query
    query = build_query(ctx["scope"], ctx["title"], year=ctx.get("year"),
                        season=ctx.get("alt_season", ctx.get("season")),
                        episode=ctx.get("alt_episode", ctx.get("episode")),
                        air_date=ctx.get("air_date"), absolute=ctx.get("absolute"),
                        series_type=ctx.get("series_type"))
    eres = extto_search(query, limit=30, timeout=35, max_candidates=2,
                        resolve_magnets=False)
    if not eres.get("configured"):
        return None, "EXT.to requires FlareSolverr"
    if eres.get("error"):
        return None, eres["error"]
    return eres.get("hits") or [], None


def _search_one_source(source: str, item: Dict[str, Any], media_type: str):
    """Search ONE configured source → (ranked candidates tagged with source, error).

    ``torrent`` is the torrent discovery lane: Prowlarr torrent indexers plus EXT.to
    when FlareSolverr is configured. EXT.to can still be listed explicitly in a
    hybrid chain, but normal torrent users should get it automatically."""
    from api.video import get_video_db
    from api.video.downloads import _evaluate_hits
    from core.video.numbering import ctx_alt
    from core.video.quality_profile import load_for_item
    ctx = search_context(item, media_type)
    profile = load_for_item(get_video_db(), item)   # per-title profile (P2)
    source_notes: List[str] = []
    if source == "soulseek":
        from core.video.download_monitor import _search_for_retry
        from core.video.slskd_search import build_query
        # one query: the scene's own numbering when it differs (what files
        # and share folders are named by)
        query = build_query(ctx["scope"], ctx["title"], year=ctx.get("year"),
                            season=ctx.get("alt_season", ctx.get("season")),
                            episode=ctx.get("alt_episode", ctx.get("episode")),
                            air_date=ctx.get("air_date"), absolute=ctx.get("absolute"),
                            series_type=ctx.get("series_type"))
        res = _search_for_retry(query) or {}
        if res.get("started") is False:
            return None, res.get("error")
        hits = res.get("hits") or []
    elif source in ("torrent", "usenet"):
        from core.video.prowlarr_search import prowlarr_search
        pres = prowlarr_search(ctx["scope"], ctx["title"], year=ctx.get("year"),
                               season=ctx.get("season"), episode=ctx.get("episode"), source=source,
                               air_date=ctx.get("air_date"), absolute=ctx.get("absolute"),
                               series_type=ctx.get("series_type"),
                               imdb_id=ctx.get("imdb_id"), tmdb_id=ctx.get("tmdb_id"),
                               tvdb_id=ctx.get("tvdb_id"), alt=ctx_alt(ctx),
                               alt_titles=(ctx.get("search_titles") or [])[1:],
                               indexer_ids=item_indexer_ids(item, media_type))
        prowlarr_err = None
        if not pres.get("configured"):
            prowlarr_err = "Prowlarr not configured"
        elif pres.get("error"):
            prowlarr_err = pres["error"]
        hits = [] if prowlarr_err else list(pres.get("hits") or [])
        if source != "torrent":
            # usenet is Prowlarr-only; EXT.to is torrents.
            if prowlarr_err:
                return None, prowlarr_err
        else:
            # EXT.to is the OTHER HALF of the torrent lane, so a Prowlarr that
            # can't run must not take it down with it. Returning early on
            # "not configured" meant a user running FlareSolverr without Prowlarr
            # got nothing from the torrent lane while EXT.to sat there able to
            # answer — the opposite of "normal torrent users get it
            # automatically". The lane has only genuinely failed to search when
            # NEITHER half could run.
            ehits, eerr = _extto_hits_for_context(ctx)
            if ehits is None:
                if prowlarr_err:
                    return None, "; ".join(
                        x for x in (prowlarr_err, eerr or "EXT.to search didn't run") if x)
                source_notes.append("EXT.to skipped — %s" % (eerr or "search didn't run"))
            else:
                if prowlarr_err:
                    # It ran on one leg — say so, same as any other degradation.
                    source_notes.append("Prowlarr skipped — %s" % prowlarr_err)
                hits = hits + list(ehits or [])
    elif source == "extto":
        hits, err = _extto_hits_for_context(ctx)
        if hits is None:
            return None, err
    elif source == "friend":
        from core.friends.copies_filing import video_hits
        hits = video_hits(ctx, media_type)
        if hits is None:
            return None, "no friend's server is searched for the wishlist"
    else:
        return None, "unsupported source %r" % source
    alt = ctx_alt(ctx)
    pack_ep_cnt = len(item.get("_pack_members") or []) or None
    cands = _evaluate_hits(hits, profile, ctx["scope"], ctx.get("season"), ctx.get("episode"),
                           want_year=ctx.get("year"),
                           want_title=ctx.get("titles") or ctx.get("title"),
                           want_date=ctx.get("air_date"), want_absolute=ctx.get("absolute"),
                           want_alt=alt, pack_episode_count=pack_ep_cnt)
    for c in cands:
        if source == "torrent" and str(c.get("indexer_id") or "").lower() == "extto":
            c["source"] = "extto"
        else:
            c["source"] = source
    return cands, "; ".join(source_notes) or None


# How many individual releases a snapshot keeps per source. Enough to answer
# "why didn't this download" without unbounded growth: a busy search returns 180
# hits and storing them all, per wishlist row, per hour, would be a database of
# torrent names. Ten is enough to see a pattern.
AUDIT_SAMPLE_LIMIT = 10


def audit_samples(cands, limit: int = AUDIT_SAMPLE_LIMIT) -> List[Dict[str, Any]]:
    """The individual releases behind a source's verdict, best-first, bounded.

    The summary line ("15 results, none were this release") could not answer WHY
    any single release lost - twice in one day that meant searching Boulder's
    live Prowlarr by hand to find out. These are the receipts that make the
    stored evidence enough on its own. Pure.
    """
    out: List[Dict[str, Any]] = []
    for c in (cands or [])[:max(0, int(limit))]:
        if not isinstance(c, dict):
            continue
        out.append({
            "title": str(c.get("title") or c.get("filename") or "")[:200],
            "accepted": bool(c.get("accepted")),
            # The rule that turned it down, verbatim, so the drawer can group by it.
            "rejected": (str(c.get("rejected"))[:200] if c.get("rejected") else None),
            "quality": str(c.get("quality_label") or "")[:60] or None,
            "source": str(c.get("source") or "")[:20] or None,
            # WHICH indexer produced it. The transport ("torrent") cannot tell a
            # tracker pulling its weight from one that has returned nothing for a
            # month; Prowlarr puts the indexer's name in `username`.
            "indexer": str(c.get("indexer") or c.get("username") or "")[:60] or None,
            "seeders": c.get("seeders"),
        })
    return out


def source_outcome(cands, err=None) -> Dict[str, Any]:
    """One source's result for the last search, as a storable fact.

    ``cands is None`` means the source could not SEARCH (slskd down, Prowlarr
    unconfigured) — which is not evidence about the release and must never read
    as "found nothing". Everything else is a real answer: how many releases came
    back, how many the profile accepted, and the rule that turned down the best
    of the rest. Pure."""
    if cands is None:
        return {"ran": False, "results": 0, "accepted": 0, "rejected": 0,
                "reason": err or "search didn't run", "samples": []}
    accepted = sum(1 for c in cands if c.get("accepted"))
    rejected = [c for c in cands if not c.get("accepted")]
    reason = None
    if rejected:
        try:
            from core.video.wishlist_evidence import refusal_line, summarize_search
            reason = refusal_line(summarize_search(rejected))
        except Exception:   # noqa: BLE001 - a snapshot must never break a search
            reason = None
    return {"ran": True, "results": len(cands), "accepted": accepted,
            "rejected": len(rejected), "reason": reason,
            "samples": audit_samples(cands)}


def _default_search(item: Dict[str, Any], media_type: str):
    """Ranked candidates for a wished item, honoring the download mode/order. In hybrid mode the
    sources are tried IN ORDER — the first that yields an ACCEPTED release wins (mirrors the
    music per-item quality-fallback). Returns [] for a real empty result across all sources, or
    **None** (with the error) if no source's search could even run.

    When SOME source in the chain couldn't run (e.g. torrent is first but Prowlarr
    isn't configured), that skip rides back in the error slot alongside the surviving
    results — silent degradation to a weaker source misled a whole run once ('why
    can't it find what's plainly on TPB?'), so the run log must say it every time."""
    from core.video import download_config
    from api.video import get_video_db
    cfg = download_config.load(get_video_db())
    mode = str(cfg.get("download_mode") or "soulseek")
    chain = (cfg.get("hybrid_order") or ["soulseek"]) if mode == "hybrid" else [mode]
    # the item's library may order its own sources (#2029); the title's
    # preferred sources narrow that the way they narrow the global order
    chain = with_friends(item_source_chain(item, media_type, chain))
    chain = chain_for(chain, title_overrides_for_item(item, media_type))
    skips: List[str] = []
    fallback = None      # hits that didn't pass the profile — kept so the caller can say 'rejected'
    # Per-source receipt for this search, read back by the recorder. Attached to
    # the item the way annotate_upgrades attaches _min_rank: the drain hands the
    # same dict to search() and record_outcome(), and each item is its own.
    snapshot: Dict[str, Any] = {"chain": list(chain), "sources": {}}
    item["_source_snapshot"] = snapshot
    overrides = title_overrides_for_item(item, media_type)
    refused = _refused_for_item(item, media_type)
    grabbed = _item_blocklist(item, media_type)
    for src in chain:
        cands, err = _search_one_source(src, item, media_type)
        cands = apply_group_overrides(cands, overrides) if cands is not None else None
        cands = apply_refused_releases(cands, refused) if cands is not None else None
        cands = apply_grabbed_releases(cands, grabbed) if cands is not None else None
        snapshot["sources"][src] = source_outcome(cands, err)
        if cands is None:
            skips.append("%s skipped — %s" % (src, err or "search didn't run"))
            continue
        if any(c.get("accepted") for c in cands):
            return cands, None                       # first source with a usable release wins
        if cands:
            fallback = cands
    note = "; ".join(skips) or None
    if fallback is not None:
        return fallback, note                        # → 'rejected' (hits, none accepted)
    if len(skips) == len(chain):
        return None, note                            # → 'search didn't run' (nothing ran at all)
    return [], note                                  # → 'source empty' (+ any skip note)


def library_allows(item: Dict[str, Any], media_type: str, pick_library: Callable[..., Any],
                   profile_library: Callable[[Dict[str, Any]], str]) -> bool:
    """May the drain / RSS hunt this item, by its library's automatic search
    and upgrade switches (#2029)? Reads (and caches) the item's library."""
    from core.video.libraries import allows_automatic
    if "_library" not in item:
        item["_library"] = pick_library(item, media_type, lambda: profile_library(item))
    return allows_automatic(item["_library"], bool(item.get("owned")))


def item_library(item: Dict[str, Any], media_type: str) -> Optional[Dict[str, Any]]:
    """The video library a wished item files into (#2029), read once per
    item (cached on it like _overrides). None when it can't be read."""
    if "_library" not in item:
        item["_library"] = _default_pick_library(
            item, media_type, lambda: _default_profile_library(item))
    return item["_library"]


def item_indexer_ids(item: Dict[str, Any], media_type: str) -> Optional[List[int]]:
    """The Prowlarr indexers the item's library searches (#2029), or None
    for every one."""
    from core.video.libraries import indexer_ids_for
    return indexer_ids_for(item_library(item, media_type))


def item_source_chain(item: Dict[str, Any], media_type: str, chain: List[str]) -> List[str]:
    """The download sources an item's automatic search tries: its library's
    own order, else ``chain`` (#2029)."""
    from core.video.libraries import source_chain
    return source_chain(item_library(item, media_type), chain)


def _pack_preference_for(item: Dict[str, Any]) -> str:
    """This show's season-pack preference: auto | prefer | prefer_packs | prefer_episodes | packs_only | episodes_only | never."""
    return str(title_overrides_for_item(item, "episode").get("pack_preference") or "auto")


def _effective_pack_mode(item: Dict[str, Any], config: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> str:
    """Resolve effective season pack mode (#2345):
    prefer_packs | prefer_episodes | packs_only | episodes_only."""
    aliases = {"prefer": "prefer_packs", "never": "episodes_only"}
    show_pref = aliases.get(_pack_preference_for(item), _pack_preference_for(item))
    if show_pref in ("prefer_packs", "prefer_episodes", "packs_only", "episodes_only"):
        return show_pref
    if isinstance(profile, dict):
        prof_pref = aliases.get(str(profile.get("season_pack_preference") or ""),
                                str(profile.get("season_pack_preference") or ""))
        if prof_pref in ("prefer_packs", "prefer_episodes", "packs_only", "episodes_only"):
            return prof_pref
    return "prefer_packs" if config.get("season_pack_first", True) is not False else "episodes_only"


def _effective_pack_min_missing(config: Dict[str, Any], profile: Optional[Dict[str, Any]] = None) -> int:
    if isinstance(profile, dict) and profile.get("season_pack_min_missing"):
        try:
            return max(1, int(profile["season_pack_min_missing"]))
        except (TypeError, ValueError):
            pass
    try:
        return max(1, int(config.get("season_pack_min_missing", MIN_SEASON_PACK_EPISODES)))
    except (TypeError, ValueError):
        return MIN_SEASON_PACK_EPISODES


def _ignored(best: Dict[str, Any], route: Dict[str, Any]) -> bool:
    """a release on the download ignore list (#2502): the unsafe-file check
    leaves it alone"""
    try:
        from api.video import get_video_db
        from core.video import download_ignore
        return bool(download_ignore.matches(
            download_ignore.load(get_video_db()),
            names=(best.get("title"), best.get("filename")),
            trackers=(best.get("username"), best.get("indexer")),
            category=route.get("category"), info_hash=best.get("info_hash")))
    except Exception:   # noqa: BLE001 - unreadable: nothing ignored
        return False


def _blocklist_unsafe(item: Dict[str, Any], best: Dict[str, Any], media_type: str, reason) -> None:
    """put a release refused for unsafe files (#2502) on the blocklist, keyed
    the way its download row would have been (indexer, release title)"""
    try:
        from api.video import get_video_db
        get_video_db().add_video_blocklist({
            "kind": media_type, "title": item.get("title") or item.get("show_title"),
            "media_id": item.get("tmdb_id") or item.get("show_tmdb_id"), "media_source": "tmdb",
            "season_number": item.get("season_number"), "episode_number": item.get("episode_number"),
            "username": best.get("username"), "filename": best.get("title") or best.get("filename"),
            "release_title": best.get("title") or best.get("filename"),
            "reason": reason or "Unsafe files"})
    except Exception:   # noqa: BLE001 - the blocklist is an assist, never a blocker
        logger.debug("unsafe release blocklist write failed", exc_info=True)


def _default_enqueue(item: Dict[str, Any], best: Dict[str, Any], candidates: List[Dict[str, Any]],
                     media_type: str, target_dir: str) -> Dict[str, Any]:
    """Start the slskd transfer + write the download row (exactly like the manual flow),
    then ensure the monitor is running.

    Returns ``{ok, error}``. The error matters: the caller uses it to tell the
    user (and the wishlist row) apart a client that refused this release from a
    search that found nothing — they used to read identically."""
    from api.video import get_video_db
    from core.video import disk_guard, organization
    from core.video.download_monitor import ensure_started
    from core.video.slskd_search import build_query
    name = display_name(item, media_type)
    db = get_video_db()
    held = guard_grab(db, item, best, media_type)
    if held:
        logger.info("video grab held for %s: %s", name, held["error"])
        return held
    # the drive has to hold what's still downloading too, not only this one (#2838)
    try:
        coming = disk_guard.in_flight_gb(db.get_active_video_downloads())
    except Exception:   # noqa: BLE001 - unreadable: free space alone, as before
        coming = 0.0
    room = disk_guard.check_room(target_dir, organization.load(db),
                                 needed_gb=disk_guard.release_gb(best), in_flight_gb=coming)
    if not room["ok"]:
        msg = disk_guard.shortfall_message(room, target_dir)
        logger.warning("disk guard: %s — skipping grab of %s", msg, name)
        return {"ok": False, "error": msg}
    source = str(best.get("source") or "soulseek").lower()
    transport_source = "torrent" if source == "extto" else source
    if transport_source == "soulseek":
        from core.video.slskd_download import start_download
        started = start_download(best.get("username"), best.get("filename"), best.get("size_bytes") or 0)
        if not started.get("ok"):
            return {"ok": False, "error": started.get("error") or "Soulseek refused the transfer"}
    elif transport_source == "friend":
        from core.friends.copies_filing import grab as copy_from_friend
        got = copy_from_friend(item, best, media_type, target_dir)
        if not got.get("ok"):
            return got
        best = {**best, "_client_ref": got["ref"]}
    else:
        # torrent / usenet — hand off to the shared client; carry the returned ref into the row.
        if source == "extto" and not best.get("download_url") and best.get("info_url"):
            from core.video.extto_search import resolve_magnet
            resolved = resolve_magnet(best.get("info_url"), magnet_id=best.get("magnet_id"))
            if not resolved.get("ok"):
                return {"ok": False, "error": resolved.get("error")
                        or "EXT.to would not hand over a magnet for this release."}
            best = {**best, "download_url": resolved["magnet"], "magnet_uri": resolved["magnet"]}
        from core.video.client_grab import grab
        from core.video.libraries import client_routing
        # the client instance, save path and category of the library it files
        # into (#2029, #2336)
        route = client_routing(get_video_db(), target_dir, media_type, transport_source)
        res = grab(transport_source, best.get("download_url"), fallback_magnet=best.get("magnet_uri"),
                   # on the ignore list: the unsafe-file check leaves it alone
                   **({"refuse_unsafe": False} if _ignored(best, route) else {}),
                   **{k: route[k] for k in ("category", "save_path", "client_id") if route.get(k)})
        if not res.get("ok"):
            logger.warning("video hybrid: %s grab refused for %s: %s", source, name, res.get("error"))
            if res.get("unsafe"):
                # a program or shortcut in the .torrent (#2502): never pick it again
                _blocklist_unsafe(item, best, media_type, res.get("error"))
            return {"ok": False, "error": res.get("error") or "the download client refused it",
                    "unsafe": bool(res.get("unsafe"))}
        best = {**best, "_client_ref": res["ref"], "_client_id": route.get("client_id"),
                "_routing_key": route.get("routing_key")}
    ctx = search_context(item, media_type)
    query = build_query(ctx["scope"], ctx["title"], year=ctx.get("year"),
                        season=ctx.get("season"), episode=ctx.get("episode"))
    get_video_db().add_video_download(
        build_download_record(item, best, candidates, media_type=media_type,
                              target_dir=target_dir, query=query))
    note_grab(db, item, best, media_type)
    ensure_started(get_video_db)
    return {"ok": True, "error": None}


# ── guard: keep an in-progress drain from overlapping the next tick ───────────
_running: Dict[str, bool] = {"movie": False, "episode": False}
_running_lock = threading.Lock()


def _try_claim(media_type: str) -> bool:
    """Atomically check-and-set the per-kind running flag (H14).

    The engine's overlap guard reads is_running() and the handler sets the
    flag afterwards — a check-then-act race: two triggers landing in the
    window both entered, and the first finisher cleared the flag while the
    second still ran. The claim closes it: only the thread that flips
    False→True under the lock owns the run (same pattern as rss_sync).
    """
    with _running_lock:
        if _running.get(media_type):
            return False
        _running[media_type] = True
        return True


def _release(media_type: str) -> None:
    """Clear the per-kind running flag (lock-protected, for visibility)."""
    with _running_lock:
        _running[media_type] = False


# ── stop: "cancel all" on the downloads page halts in-flight wishlist searches ──
# a run snapshots the generation when it starts; a bump means stop. cancelling the
# download rows alone left a 700-item search-all grinding on and grabbing more.
_stop_gen = [0]


def request_stop() -> None:
    """Tell every running drain / search-all to stop searching and grabbing."""
    with _running_lock:
        _stop_gen[0] += 1


def stop_generation() -> int:
    with _running_lock:
        return _stop_gen[0]


def stop_requested(gen: int) -> bool:
    return stop_generation() != gen


def _drain_row(media_type: str) -> Dict[str, Any]:
    """this kind's wishlist automation row while it's on, else {}. the row
    lives in the music database, which core/video can't read"""
    action = 'video_process_movie_wishlist' if media_type == 'movie' else 'video_process_episode_wishlist'
    try:
        from database.music_database import get_database
        row = get_database().get_system_automation_by_action(action) or {}
    except Exception:   # noqa: BLE001 - can't tell, so nothing runs on its own
        logger.debug("drain settings lookup failed", exc_info=True)
        return {}
    return row if row and row.get('enabled') else {}


def drain_next_run(media_type: str) -> Optional[str]:
    """when this kind's wishlist automation runs next (naive utc, as stored),
    or None while it's off: the Requests page's "next search" (#2467)"""
    return _drain_row(media_type).get('next_run') or None


def drain_settings(media_type: str) -> Optional[Dict[str, Any]]:
    """this kind's wishlist automation settings, or None while it's off (or
    missing). an approved request searches only while it's on (#2468)"""
    row = _drain_row(media_type)
    if not row:
        return None
    try:
        cfg = json.loads(row.get('action_config') or '{}')
    except (TypeError, ValueError):
        cfg = {}
    return cfg if isinstance(cfg, dict) else {}


def _default_max_downloads(media_type: str) -> int:
    """The drain automation's 'Max downloads per run' for this kind (default 3).
    search-all honours it too, so one click can't hand the clients the whole wishlist."""
    action = 'video_process_movie_wishlist' if media_type == 'movie' else 'video_process_episode_wishlist'
    try:
        from database.music_database import get_database
        row = get_database().get_system_automation_by_action(action) or {}
        cfg = json.loads(row.get('action_config') or '{}')
        return max(1, int(cfg.get('max_simultaneous_downloads', 3) or 3))
    except Exception:   # noqa: BLE001 - unreadable config fails open to the default
        return 3


def _wishlist_db_key(item: Dict[str, Any], media_type: str) -> tuple:
    tmdb = item.get('tmdb_id') or item.get('show_tmdb_id')
    kind = 'movie' if media_type == 'movie' else 'episode'
    return kind, tmdb, item.get('season_number'), item.get('episode_number')


def _row_library(item: Dict[str, Any], media_type: str) -> Dict[str, Any]:
    """The wishlist writers' library scope for a movie item (#2029): its own
    row only, a copy's or the title's. {} for episodes (every row)."""
    if media_type != "movie":
        return {}
    return {"video_library_id": item.get("video_library_id")}


def _default_record_outcome(item: Dict[str, Any], media_type: str, grabbed: bool,
                            refusal: Optional[Dict[str, Any]] = None) -> None:
    """Persist the drain search outcome on the wishlist row (#liveleak-failing-hub):
    a grab resets search_attempts, a fruitless search increments it. Callers skip
    this entirely when the search never ran (slskd down) — that's not evidence
    the release doesn't exist. Best-effort: a db hiccup never breaks the drain.

    ``refusal`` is the receipt from :func:`core.video.wishlist_evidence.
    summarize_refusals` — the best release that WAS found and the rule that turned
    it down. Without it a row on its fortieth fruitless search is indistinguishable
    from one waiting for next week's episode."""
    try:
        from api.video import get_video_db
        from core.video.wishlist_evidence import refusal_line
        kind, tmdb, season, episode = _wishlist_db_key(item, media_type)
        if not tmdb:
            return
        get_video_db().record_wishlist_search_outcome(
            kind, tmdb, grabbed,
            season_number=season,
            episode_number=episode,
            refusal=refusal_line(refusal),
            refusal_quality=(refusal or {}).get('quality_label'),
            snapshot=item.get("_source_snapshot"), **_row_library(item, media_type))
    except Exception:   # noqa: BLE001 - visibility must never break acquisition
        logger.debug("record_wishlist_search_outcome failed", exc_info=True)


def _default_record_note(item: Dict[str, Any], media_type: str, note: str,
                         refusal_quality: Optional[str] = None) -> None:
    """Persist a non-fruitless reason on the wishlist row. Used when a release
    passed matching/profile gates but the download/import side could not land it."""
    try:
        from api.video import get_video_db
        kind, tmdb, season, episode = _wishlist_db_key(item, media_type)
        if not tmdb:
            return
        get_video_db().record_wishlist_search_note(
            kind, tmdb, note, season_number=season, episode_number=episode,
            refusal_quality=refusal_quality, **_row_library(item, media_type))
    except Exception:   # noqa: BLE001 - visibility must never break acquisition
        logger.debug("record_wishlist_search_note failed", exc_info=True)


def is_running(media_type: str) -> bool:
    return bool(_running.get(media_type))


class WishGuard:
    """the drain's view of the grab guards (core/video/acq_guard.py, #2838):
    may an item be searched at all this run, and which releases are already
    spent on it. ``_default_enqueue`` checks again at the grab itself"""

    def __init__(self, db_provider: Callable[[], Any]):
        self._db = db_provider

    def hold(self, item: Dict[str, Any], media_type: str) -> Optional[Dict[str, Any]]:
        """{why, paused?} when the item isn't searched this run, else None"""
        from core.video import acq_guard as g
        db = self._db()
        state = g.breaker_state(db)
        if state:
            return {"why": "automatic video downloads are paused: " + str(state.get("reason") or ""),
                    "paused": True}
        return g.gate(db, wish_keys(item, media_type), label=display_name(item, media_type))

    def blocked(self, item: Dict[str, Any], media_type: str) -> set:
        return _item_blocklist(item, media_type, self._db())

    def retry_imports(self) -> int:
        from core.video.acq_guard import retry_parked_imports
        return retry_parked_imports(self._db())


class _NoGuard:
    """a caller's own seams (a test, a manual retry): no guard rows"""

    def hold(self, item, media_type):
        return None

    def blocked(self, item, media_type):
        return set()

    def retry_imports(self):
        return 0


def auto_video_process_wishlist(
    config: Dict[str, Any],
    deps: AutomationDeps,
    *,
    media_type: str = "movie",
    fetch_items: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
    active_keys: Optional[Callable[[str], Iterable]] = None,
    target_dir: Optional[Callable[[str], str]] = None,
    anime_dir: Optional[Callable[[], str]] = None,
    four_k_dir: Optional[Callable[[str], str]] = None,
    anime_4k_dir: Optional[Callable[[str], str]] = None,
    route_type: Optional[Callable[[Dict[str, Any]], Optional[str]]] = None,
    profile_library: Optional[Callable[[Dict[str, Any]], str]] = None,
    pick_library: Optional[Callable[..., Optional[Dict[str, Any]]]] = None,
    search: Optional[Callable[[Dict[str, Any], str], List[Dict[str, Any]]]] = None,
    enqueue: Optional[Callable[..., bool]] = None,
    record_outcome: Optional[Callable[[Dict[str, Any], str, bool], None]] = None,
    record_note: Optional[Callable[[Dict[str, Any], str, str, Optional[str]], None]] = None,
    still_wanted: Optional[Callable[[Dict[str, Any], str], bool]] = None,
    guard: Optional[Any] = None,
) -> Dict[str, Any]:
    """Auto-grab the wished movies (or episodes): search Soulseek, pick the best release,
    enqueue — at most ``max_simultaneous_downloads`` grabs per run (default 3); the rest
    stay on the wishlist for the next tick. Searches run a few at a time
    (``max_concurrent``).

    Returns ``{'status': 'completed', 'searched': int, 'grabbed': int, ...}``."""
    # Re-check against the same source the items came from: a caller that
    # hands in its own items (a manual retry, a test) has no wishlist rows
    # for the DB check to find.
    if still_wanted is None:
        still_wanted = _default_still_wanted if fetch_items is None else (lambda _it, _mt: True)
    fetch_items = fetch_items or _default_fetch_items
    active_keys = active_keys or _default_active_keys
    # a test that hands in its own folders routes by them alone unless it
    # hands in a library pick too
    if pick_library is None and target_dir is None:
        pick_library = _default_pick_library
    target_dir = target_dir or _default_target_dir
    anime_dir = anime_dir or _default_anime_dir
    four_k_dir = four_k_dir or _default_four_k_dir
    anime_4k_dir = anime_4k_dir or _default_anime_4k_dir
    route_type = route_type or _default_route_type
    profile_library = profile_library or _default_profile_library
    search = search or _default_search
    if guard is None:
        # the grab guards (#2838) read the server database: on when the real
        # grab seam is, off for a caller's own seams unless it hands one in
        guard = WishGuard(_guard_db) if enqueue is None else _NoGuard()
    enqueue = enqueue or _default_enqueue
    record_outcome = record_outcome or _default_record_outcome
    record_note = record_note or _default_record_note
    automation_id = config.get('_automation_id')
    concurrency = max(1, int(config.get('max_concurrent', 3) or 3))
    # Grab budget ("Max downloads per run", default 3): how many items one
    # drain run may hand to slskd / the torrent / usenet client. The rest stay
    # on the wishlist for the next tick — no starvation, no loss. Distinct from
    # `concurrency` above, which only sizes the search thread pool. A garbage
    # value fails open to the default — the drain never strands itself on a
    # mis-typed config.
    try:
        max_downloads = max(1, int(config.get('max_simultaneous_downloads', 3) or 3))
    except (ValueError, TypeError):
        max_downloads = 3
    label = 'movie' if media_type == 'movie' else 'episode'

    if not _try_claim(media_type):
        # Lost the race with another trigger that already owns this drain —
        # the engine guard is check-then-act, the claim is the atomic backstop.
        return {'status': 'skipped', 'reason': 'already_running',
                '_manages_own_progress': True}
    if fetch_items is _default_fetch_items:
        # #2517: approved requests whose wish dropped off are back before the
        # run reads the wishlist, with nobody needing to open Requests
        try:
            from api.video import get_video_db
            from core.requests.video import keep_monitored
            keep_monitored(get_video_db())
        except Exception:  # noqa: BLE001 - the drain runs without it
            global _REFILE_WARNED_AT
            now = time.monotonic()
            if now - _REFILE_WARNED_AT > 3600:
                _REFILE_WARNED_AT = now
                logger.warning("wishlist drain: putting approved requests back failed", exc_info=True)
    try:
        gen = stop_generation()   # "cancel all" bumps it: stop searching + grabbing
        root = target_dir(media_type)
        # episodes of anime-type shows go to the anime folder when one is set;
        # each wished episode carries its show's routing type (route_series_type)
        anime_root = anime_dir() if media_type == 'episode' else ''
        four_k_root = four_k_dir(media_type)
        anime_4k_root = anime_4k_dir(media_type)
        if not root:
            where = 'Movie' if media_type == 'movie' else 'TV'
            deps.update_progress(automation_id, status='finished', progress=100, phase='Complete',
                                 log_line='%s library folder not set — skipping (Settings → Downloads)' % where,
                                 log_type='info')
            return {'status': 'completed', 'searched': 0, 'grabbed': 0,
                    'skipped': 'no_folder', '_manages_own_progress': True}

        deps.update_progress(automation_id, phase='Checking the wishlist…', progress=5,
                             log_line='Looking for wished %ss to grab' % label, log_type='info')
        # a finished download whose import failed is tried again before its
        # items could be grabbed again (#2838)
        try:
            retried = guard.retry_imports()
        except Exception:   # noqa: BLE001 - the drain runs without it
            logger.warning("parked import retry failed", exc_info=True)
            retried = 0
        if retried:
            deps.update_progress(automation_id, log_type='info',
                                 log_line='Trying the import of %d finished download(s) again' % retried)
            try:
                from api.video import get_video_db
                from core.video.download_monitor import ensure_started
                ensure_started(get_video_db)
            except Exception:   # noqa: BLE001
                logger.debug("monitor start failed", exc_info=True)
        if media_type == 'movie':
            _backfill_movie_available_dates()   # resolve downloadable dates so the gate can skip cinema-only films
        items = fetch_items(media_type) or []
        if pick_library is not None:
            # a library with automatic search off (or upgrades off, for what
            # it already has) is only searched when you ask (#2029)
            items = [it for it in items if library_allows(it, media_type, pick_library, profile_library)]
        # Upgrade-until-cutoff: owned rows are judged against the profile cutoff
        # (skip when met; strictly-better-only when below). Only loaded when an
        # owned row is actually present — the common all-new case stays DB-free.
        if any(it.get("owned") for it in items):
            try:
                cutoff_rank = _default_cutoff_rank()
            except Exception:   # noqa: BLE001 - no profile → treat as no cutoff
                cutoff_rank = 0
            # per-title profiles: judge each owned item against ITS profile's
            # cutoff when any row has one or a library has a default profile
            # (the common nothing-set case stays on the single global read)
            per_item = per_item_cutoff(items, media_type)
            from api.video import get_video_db as _held_db
            finished: List[Dict[str, Any]] = []
            items = annotate_upgrades(items, cutoff_rank, cutoff_for=per_item,
                                      held=held_titles(_held_db()), done=finished)
            clear_finished_wishes(_held_db(), finished, media_type)
        active = set(active_keys(media_type) or set())
        todo = [it for it in items if not in_flight(it, media_type, active)]
        if media_type == "episode":
            # Resolve per-show override → quality profile preference → global config (#2345).
            _profile_for_pack = None
            try:
                from api.video import get_video_db as _pack_db
                from core.video.quality_profile import load_for_item as _pack_profile
                _pdb = _pack_db()
                _profile_for_pack = lambda row: _pack_profile(_pdb, row)  # noqa: E731
            except Exception:  # noqa: BLE001
                _profile_for_pack = lambda row: None  # noqa: E731
            packable_by_min: Dict[tuple, List[Dict[str, Any]]] = {}
            for it in todo:
                prof = _profile_for_pack(it)
                mode = _effective_pack_mode(it, config, prof)
                if mode in ("prefer_packs", "packs_only"):
                    min_m = _effective_pack_min_missing(config, prof)
                    packable_by_min.setdefault((min_m, mode == "packs_only"), []).append(it)
            packs = []
            for (min_m, is_only), group in packable_by_min.items():
                built = season_pack_requests(group, active, min_m)
                if is_only:
                    for p in built:
                        p["_pack_only"] = True
                packs.extend(built)
        else:
            packs = []
        if packs:
            covered = {("episode", str(p.get("show_tmdb_id")), int(s), int(e))
                       for p in packs for s, e in (p.get("_pack_members") or [])}
            todo = packs + [it for it in todo if item_key(it, media_type) not in covered]
        if not todo:
            deps.update_progress(automation_id, status='finished', progress=100, phase='Complete',
                                 log_line='Nothing new to grab (%d already in flight)' % len(active),
                                 log_type='info')
            return {'status': 'completed', 'searched': 0, 'grabbed': 0, '_manages_own_progress': True}

        grabbed = [0]
        searched = [0]
        noresults = [0]    # search came back empty (the source had nothing)
        rejected = [0]     # source had hits, but none passed the quality profile
        notrun = [0]       # the search never ran (slskd didn't accept it)
        refused = [0]      # releases passed the profile; the download client said no
        deferred = [0]      # budget spent: left on the wishlist for the next run
        stopped = [0]       # cancel all hit mid-run: left on the wishlist untouched
        gone = [0]          # taken off the wishlist while its search ran: not grabbed
        held = [0]          # a grab guard holds it: budget used, its wait, the breaker (#2838)
        slots_claimed = [0]  # atomic grab-budget claims this run (never > max_downloads)
        total = [len(todo)]
        lock = threading.Lock()

        def _one(it):
            # Grab budget: once this run has claimed `max_downloads` slots, the
            # rest wait for the next tick — no search wasted, no outcome
            # recorded (this is not a fruitless search), no row lost.
            with lock:
                if stop_requested(gen):
                    stopped[0] += 1
                    return
                if slots_claimed[0] >= max_downloads:
                    deferred[0] += 1
                    return
            # the grab guards (#2838): an item out of attempts, in its wait
            # after a grab, or every automatic grab paused, isn't searched
            try:
                hold = guard.hold(it, media_type)
            except Exception:   # noqa: BLE001 - unreadable: search as before
                logger.warning("grab guard unreadable", exc_info=True)
                hold = None
            if hold and it.get("_pack_rows") and not hold.get("paused"):
                # one of the season's episodes is held: no pack, the rest
                # go one by one (each held or not on its own)
                rows = list(it["_pack_rows"])
                with lock:
                    total[0] += len(rows)
                for row in rows:
                    _one(row)
                return
            if hold:
                with lock:
                    held[0] += 1
                    deps.update_progress(automation_id, log_type='info',
                                         log_line="'%s' not searched: %s"
                                                  % (display_name(it, media_type), hold.get("why")))
                return
            found = search(it, media_type)
            # the seam returns (candidates, error); tolerate a bare list/None too (test fakes)
            cands, err = found if isinstance(found, tuple) else (found, None)
            didnt_run = cands is None       # slskd not configured / errored / rate-limited
            cands = cands or []
            # a release already grabbed for this item never is again (#2838)
            try:
                spent = guard.blocked(it, media_type)
            except Exception:   # noqa: BLE001 - a read failure is no filter
                spent = set()
            cands = apply_grabbed_releases(cands, spent)
            # Offer the client more than one release. Abandoning the item the
            # moment its top pick is refused is what let a single bad release
            # block an item indefinitely — the next-best one is usually fine.
            usable_all = acceptable_candidates(cands, it.get("_min_rank") or 0)
            if it.get("_pack_members"):
                usable_all = [c for c in usable_all if str(c.get("source") or "").lower() not in ("", "soulseek")]
            cooled = [(c, source_cooldown_remaining(it, media_type, c)) for c in usable_all]
            usable = [c for c, remaining in cooled if remaining <= 0]
            cooldown_wait = max([remaining for _c, remaining in cooled], default=0)
            ok, refusal = False, None
            budget_deferred = False
            held_why = None
            if usable and not still_wanted(it, media_type):
                # The item list was read before this search, and a search can
                # take minutes. If the title was deleted or un-wished in the
                # meantime, grabbing it now brings it straight back -- and a
                # failed grab re-wishes it outright. Drop it, record nothing.
                with lock:
                    gone[0] += 1
                    deps.update_progress(
                        automation_id, log_type='info',
                        log_line="'%s' was removed from the wishlist while searching -- not grabbed"
                                 % display_name(it, media_type))
                return
            if usable:
                # Atomic claim (YouTube's slots_free() pattern): threads race
                # here, so the check + increment must be one locked step — at
                # most `max_downloads` items are ever handed to the clients.
                with lock:
                    if stop_requested(gen):
                        # the search finished after cancel all — grab nothing
                        stopped[0] += 1
                        return
                    slot = slots_claimed[0] < max_downloads
                    if slot:
                        slots_claimed[0] += 1
                if slot:
                    tries = 0
                    for cand in usable:
                        if tries >= MAX_GRAB_ATTEMPTS:
                            break
                        # the FOLDER: anime by route_type (set by hand, an
                        # anime-marked library, or a not-yet-owned show's
                        # hint -- never the genre tag), else 4K by the item's
                        # quality profile, else the main folder
                        out = enqueue_outcome(enqueue(
                            it, cand, cands, media_type,
                            item_target_dir(it, media_type, root, anime_root, four_k_root,
                                            route_type, profile_library, pick_library,
                                            anime_4k_root=anime_4k_root)))
                        if out["ok"]:
                            clear_source_refusal(it, media_type, cand)
                            ok = True
                            break
                        if out.get("held"):
                            # a grab guard, not the client (#2838)
                            if out.get("skip"):
                                continue
                            held_why = out["error"]
                            break
                        refusal = out["error"] or refusal
                        if out.get("unsafe"):
                            # a fake release (#2502) is blocklisted and skipped:
                            # it is no strike against the source, nor one of
                            # the attempts, so the next real release is tried
                            continue
                        tries += 1
                        note_source_refusal(it, media_type, cand)
                    if not ok:
                        # A refused grab is not a download — hand the slot back
                        # so a later item can still use it this run.
                        with lock:
                            slots_claimed[0] -= 1
                else:
                    # Found releases, but racing threads spent the budget first.
                    # The item stays on the wishlist for the next tick.
                    budget_deferred = True
                    with lock:
                        deferred[0] += 1
            name = display_name(it, media_type)
            # tell apart: grabbed / search-didn't-run / source-empty / hits-but-all-rejected.
            # `err` alongside RESULTS is a non-fatal note (a chain source was skipped,
            # e.g. 'torrent skipped — Prowlarr not configured') — always show it, or a
            # mis-configured first source silently degrades every search.
            if held_why and not ok:
                msg, lt = "Found release(s) for '%s' but not grabbed: %s" % (name, held_why), 'info'
            elif budget_deferred:
                msg = ("Found release(s) for '%s' but this run already grabbed %d "
                       "(Max downloads per run) — deferred to the next run"
                       % (name, max_downloads))
                lt = 'info'
            elif ok:
                msg, lt = "Grabbed '%s'" % name, 'success'
            elif didnt_run:
                msg = ("Search didn't run for '%s' — %s" % (name, err)) if err \
                    else ("Search didn't run for '%s' — slskd not responding?" % name)
                lt = 'warning'
            elif usable_all and not usable:
                hours = max(1, int((cooldown_wait + 3599) // 3600))
                msg = ("Found release(s) for '%s', but that source is cooling down "
                       "after repeated client refusals — retrying in about %dh" % (name, hours))
                record_note(it, media_type, "Source cooldown after repeated client refusals")
                lt = 'warning'
            elif usable:
                # Releases PASSED the profile and the download client turned them
                # down. Saying "none met your quality profile" here (which is what
                # this branch used to fall through to) points the user at the one
                # setting that is not the problem, and leaves the real reason —
                # sitting right there in the client's own error — unsaid.
                reason = refusal or "no reason given"
                msg = ("Found %d release(s) for '%s' but the download client "
                       "refused %s — %s" % (len(usable), name,
                                            "them" if len(usable) > 1 else "it",
                                            reason))
                record_note(it, media_type, "Download client refused: " + str(reason),
                            usable[0].get("quality_label"))
                lt = 'warning'
            elif not cands:
                msg, lt = "No search results for '%s'" % name, 'info'
                if err:
                    msg, lt = msg + " · " + str(err), 'warning'
            elif it.get('_min_rank'):
                msg = ("%d result(s) for '%s', none better than your current copy — "
                       "still watching for an upgrade" % (len(cands), name))
                lt = 'info'
            else:
                why = (cands[0].get('rejected') or 'none met your quality profile')
                msg, lt = "%d result(s) for '%s', none accepted — %s" % (len(cands), name, why), 'info'
                if err:
                    msg, lt = msg + " · " + str(err), 'warning'
            # Failing visibility (#liveleak-failing-hub): record the outcome on
            # the wishlist row — but only when the search actually RAN, and only
            # when its verdict says something about whether the release EXISTS.
            # A search that never ran (slskd down / rate-limited) says nothing;
            # neither does a client refusing a release we did find, and counting
            # that as a fruitless search is how a row reached 133 "attempts"
            # while its release was available the whole time. A budget-deferred
            # item is skipped for the same reason: the release exists, it just
            # waits for the next tick.
            # A pack try that falls back to its episodes records nothing itself:
            # each episode's own search is the verdict about that episode.
            pack_falls_back = bool(it.get("_pack_rows")) and not ok
            if not didnt_run and not (usable and not ok) and not budget_deferred and not pack_falls_back \
                    and not held_why:
                # Keep the receipt. Every candidate was just judged and is about to
                # be discarded; the best one refused for a reason about
                # AVAILABILITY (not "wrong season", which is only search noise) is
                # what turns "why is this stuck" into a decision the user can make.
                from core.video.wishlist_evidence import summarize_search
                record_outcome(it, media_type, ok, summarize_search(
                    cands, noun="movie" if media_type == "movie" else "episode"))
            with lock:
                searched[0] += 1
                if ok:
                    grabbed[0] += 1
                elif held_why:
                    held[0] += 1
                elif budget_deferred:
                    pass   # already tallied in deferred[]; not a client refusal
                elif didnt_run:
                    notrun[0] += 1
                elif usable_all:
                    refused[0] += 1
                elif not cands:
                    noresults[0] += 1
                else:
                    rejected[0] += 1
                deps.update_progress(
                    automation_id, phase='Searching + grabbing…',
                    progress=10 + int(85 * min(searched[0], total[0]) / max(total[0], 1)),
                    log_line=msg, log_type=lt)
            # A season pack that didn't land: search its episodes one by one,
            # this run. Before, the pack's "Not a full-season pack" verdict was
            # stamped on every member and they were never searched on their own,
            # so a season with plenty of single-episode releases sat untouched.
            fall_back = (it.get("_pack_rows") and not it.get("_pack_only") and not ok and not didnt_run
                         and not budget_deferred and not held_why and not stop_requested(gen))
            if fall_back:
                rows = list(it["_pack_rows"])
                with lock:
                    total[0] += len(rows)
                deps.update_progress(automation_id, log_type='info',
                                     log_line="No season pack for '%s' — searching its %d episode(s) one by one"
                                              % (name, len(rows)))
                for row in rows:
                    _one(row)

        with ThreadPoolExecutor(max_workers=concurrency) as ex:
            list(ex.map(_one, todo))

        # Headline with the WHY breakdown: it's the difference between "the source has
        # nothing" (noresults) and "it has stuff but your quality profile rejects it" (rejected).
        tail = []
        if notrun[0]:
            tail.append("%d search(es) didn't run (slskd?)" % notrun[0])
        if noresults[0]:
            tail.append('%d had no results' % noresults[0])
        if rejected[0]:
            tail.append('%d rejected on quality' % rejected[0])
        if refused[0]:
            tail.append('%d refused by the download client' % refused[0])
        if gone[0]:
            tail.append('%d removed from the wishlist mid-search' % gone[0])
        if held[0]:
            tail.append('%d held (attempts used, waiting after a grab, or paused)' % held[0])
        if deferred[0]:
            tail.append('%d deferred to the next run (download cap %d)'
                        % (deferred[0], max_downloads))
        if stopped[0]:
            tail.append('%d skipped (stopped by cancel all)' % stopped[0])
        breakdown = (' · ' + ', '.join(tail)) if tail else ''
        done = ('Grabbed %d %s(s) of %d searched%s' % (grabbed[0], label, searched[0], breakdown)) if grabbed[0] \
            else ('Searched %d %s(s), grabbed 0%s' % (searched[0], label, breakdown))
        deps.update_progress(automation_id, status='finished', progress=100, phase='Complete',
                             log_line=done, log_type='success' if grabbed[0] else 'info')
        return {'status': 'completed', 'searched': searched[0], 'grabbed': grabbed[0],
                'noresults': noresults[0], 'rejected': rejected[0], 'notrun': notrun[0],
                'refused': refused[0], 'deferred': deferred[0], 'held': held[0],
                '_manages_own_progress': True}
    except Exception as e:  # noqa: BLE001
        deps.update_progress(automation_id, status='error', phase='Error', log_line=str(e), log_type='error')
        return {'status': 'error', 'error': str(e), '_manages_own_progress': True}
    finally:
        _release(media_type)  # H14: under the lock, so a concurrent trigger
        # cannot read a stale False while the second body still runs.
