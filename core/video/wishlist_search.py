"""User-initiated wishlist searches — the manual 'Search now' the drain never had.

Two entry points, both non-blocking (a Soulseek search is ~20s; the endpoint
returns immediately and the download monitor + badge polling surface progress):

  · manual_search(scope, tmdb_id, ...) — ONE wished movie / episode / season /
    show, straight through the drain's own search → pick → enqueue seams, but
    WITHOUT the release-window gate (the click is the override, like Sonarr's
    manual search). A user-triggered row carries an import policy: equal-or-better
    valid files replace the current copy; lower-quality files are allowed to land
    beside it as an intentional recovery/alternate copy.

  · search_all() — the whole eligible wishlist NOW (movies + episodes), gates
    intact: this is "don't wait for the hourly tick", not "hunt unreleased
    films". Takes the drain's own overlap guard so a manual run and the hourly
    tick can never double-search.

  · search_approved(kind, tmdb_id, profile_ids) — an approved request (#2468):
    the drain itself, run now over just that title's rows. every gate stays
    (released only, library search switches, packs, the cutoff) and the
    outcome lands on the row like a drain search, so what didn't grab stays
    wished for the next tick.

Everything acquisition-shaped is reused from the drain handler — this module
adds only dispatch, de-dupe and the in-flight bookkeeping.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional

from core.automation.handlers import video_process_wishlist as vpw
from utils.logging_config import get_logger

logger = get_logger("video.wishlist_search")

_lock = threading.Lock()
_inflight: set = set()          # item keys a manual search is currently working


def _scene(items, db):
    from core.video.numbering import annotate
    return annotate(items, db=db)


def _cutoff_rank() -> int:
    try:
        return vpw._default_cutoff_rank()
    except Exception:   # noqa: BLE001 - no profile → no cutoff
        return 0


def _prepare(items: List[Dict[str, Any]], media_type: str, *, user_initiated: bool = False) -> List[Dict[str, Any]]:
    """The drain's pre-flight over raw wishlist rows: upgrade-until-cutoff
    judging for owned rows, then de-dupe against active downloads AND other
    in-flight manual searches. Marks survivors in-flight (caller must _finish).

    A direct user click means "go get this", so it bypasses the owned/cutoff skip
    that protects the background drain from pointless equal-quality churn."""
    if any(it.get("owned") for it in items) and not user_initiated:
        per_item = vpw._cutoff_rank_for_item if any(
            it.get("quality_profile_id") for it in items) else None
        from api.video import get_video_db as _held_db
        items = vpw.annotate_upgrades(items, _cutoff_rank(), cutoff_for=per_item,
                                      held=vpw.held_titles(_held_db()))
    active = set(vpw._default_active_keys(media_type) or set())
    todo = []
    with _lock:
        for it in items:
            k = vpw.item_key(it, media_type)
            if vpw.in_flight(it, media_type, active) or k in _inflight:
                continue
            _inflight.add(k)
            todo.append(it)
    return todo


def _finish(items: List[Dict[str, Any]], media_type: str) -> None:
    with _lock:
        for it in items:
            _inflight.discard(vpw.item_key(it, media_type))


def _all_source_search(item: Dict[str, Any], media_type: str):
    """Search every video source for a user retry, not just the configured first winner."""
    chain = ["torrent", "usenet", "soulseek"]
    snapshot: Dict[str, Any] = {"chain": chain, "sources": {}}
    item["_source_snapshot"] = snapshot
    out: List[Dict[str, Any]] = []
    skips: List[str] = []
    for src in chain:
        cands, err = vpw._search_one_source(src, item, media_type)
        snapshot["sources"][src] = vpw.source_outcome(cands, err)
        if cands is None:
            skips.append("%s skipped — %s" % (src, err or "search didn't run"))
            continue
        out.extend(cands or [])
    # the same rank every picker uses (#2033). this sort read the flat score
    # and an _avail that _evaluate_hits had already dropped. a pack search
    # keeps the pack ahead of single episodes across sources (#2748)
    from core.video.release_rank import sort_by_scope
    out = sort_by_scope(out)
    if out:
        return out, "; ".join(skips) or None
    if len(skips) == len(chain):
        return None, "; ".join(skips) or None
    return [], "; ".join(skips) or None


class _Budget:
    """One batch's grab budget + stop check. cap=None is uncapped (a click on one
    title or season); search-all passes the drain's 'Max downloads per run'."""

    def __init__(self, cap=None):
        self.cap = cap
        self.gen = vpw.stop_generation()
        self.used = 0
        self.stopped = 0
        self.deferred = 0
        self._lock = threading.Lock()

    def _closed(self) -> bool:
        if vpw.stop_requested(self.gen):
            self.stopped += 1
            return True
        if self.cap is not None and self.used >= self.cap:
            self.deferred += 1
            return True
        return False

    def open(self) -> bool:
        """Worth searching at all? (cheap pre-check, so a spent budget skips the search)."""
        with self._lock:
            return not self._closed()

    def claim(self) -> bool:
        with self._lock:
            if self._closed():
                return False
            self.used += 1
            return True

    def give_back(self) -> None:
        """A refused grab isn't a download, hand the slot to a later item."""
        with self._lock:
            self.used -= 1


def _one(item: Dict[str, Any], media_type: str, target: str, *, all_sources: bool = False,
         budget: "_Budget | None" = None, user_initiated: bool = True,
         automatic: bool = False) -> bool:
    budget = budget or _Budget()
    try:
        if not budget.open():
            return False
        if user_initiated:
            item = {**item, "_user_initiated": True}
        # who asked, for the grab guards (core/video/acq_guard.py, #2838): a
        # person's search skips the waits and the breaker; the monitor's
        # next-release retry is held to them like the wishlist run
        item = {**item, "_auto_retry": True} if automatic else {**item, "_manual": True}
        found = _all_source_search(item, media_type) if all_sources else vpw._default_search(item, media_type)
        cands = found[0] if isinstance(found, tuple) else found
        best = vpw.pick_best(cands or [], int(item.get("_min_rank") or 0))
        if not best:
            logger.info("manual search: no acceptable release for %s",
                        item.get("title") or item.get("show_title"))
            return False
        folder = vpw.grab_target_dir(item, media_type, target)   # before the slot is held
        if not budget.claim():
            return False
        # the seam answers {ok, error}: a dict is always truthy, so a refused
        # grab used to count as grabbed
        ok = vpw.enqueue_outcome(vpw._default_enqueue(item, best, cands or [], media_type, folder))["ok"]
        if not ok:
            budget.give_back()
        return ok
    except Exception:   # noqa: BLE001 - one item failing must not kill the batch
        logger.exception("manual wishlist search failed for %r",
                         item.get("title") or item.get("show_title"))
        return False


def _run_batch(todo: List[Dict[str, Any]], media_type: str, *, all_sources: bool = False,
               cap=None, user_initiated: bool = True, automatic: bool = False) -> int:
    """Search and grab each item; the number grabbed."""
    grabbed = 0
    try:
        target = vpw._default_target_dir(media_type)
        if not target:
            logger.warning("manual search: no %s library folder set — dropping %d item(s)",
                           media_type, len(todo))
            return 0
        budget = _Budget(cap)
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="wl-manual") as ex:
            grabbed = sum(1 for ok in ex.map(
                lambda it: _one(it, media_type, target, all_sources=all_sources,
                                budget=budget, user_initiated=user_initiated,
                                automatic=automatic), todo) if ok)
        logger.info("manual wishlist search: %d/%d %s item(s) grabbed%s%s", grabbed, len(todo), media_type,
                    (", %d left for later (cap %d)" % (budget.deferred, cap)) if budget.deferred else "",
                    (", %d skipped (stopped by cancel all)" % budget.stopped) if budget.stopped else "")
    finally:
        _finish(todo, media_type)
    return grabbed


def manual_search(scope: str, tmdb_id, season_number=None, episode_number=None,
                  *, all_sources: bool = False, profile_id: int = 1,
                  wait: bool = False, quality_profile_id=None,
                  video_library_id=None, automatic: bool = False) -> Dict[str, Any]:
    """Kick a background search for one wished item (or a season/show of
    episodes). Returns immediately: {queued, skipped, total}. 'skipped' =
    already downloading / already being searched.

    ``wait`` runs the search on the calling thread instead and adds
    'grabbed', for a caller that has to know whether anything was taken (the
    monitor's next-release retry, which says so when nothing was).

    ``quality_profile_id`` ranks under that quality profile whatever the
    wishlist row says: the next-release retry keeps the profile the failed
    grab was ranked by (SeadogsBooty's retry fell back to Default)."""
    from api.video import get_video_db
    from database.video_database import ANY_LIBRARY
    media_type = "movie" if scope == "movie" else "episode"
    # ``video_library_id``: one copy's row (#2029; 0 = the title's own one).
    # None searches every library's row of the title
    items = get_video_db().wishlist_manual_search_items(
        scope, tmdb_id, season_number=season_number, episode_number=episode_number,
        profile_id=profile_id,
        video_library_id=ANY_LIBRARY if video_library_id is None else video_library_id)
    if media_type == "episode":
        from core.video.numbering import annotate
        items = annotate(items)
    if quality_profile_id:
        items = [dict(it, quality_profile_id=int(quality_profile_id)) for it in items]
    if not items:
        return {"queued": 0, "skipped": 0, "total": 0}
    # only an explicit single-item click (one movie or one episode) allows
    # equal-quality replacement. bulk show/season searches must keep the normal
    # upgrade-until-cutoff guard so already-owned episodes are never overwritten
    # by equal-quality releases.
    # ``automatic``: the monitor's next-release retry, not a person (#2838)
    single_item = scope in ("movie", "episode") and not automatic
    todo = _prepare(items, media_type, user_initiated=single_item)
    if todo and not vpw._default_target_dir(media_type):
        _finish(todo, media_type)
        return {"queued": 0, "skipped": len(items) - len(todo), "total": len(items),
                "missing_target": media_type}
    if todo and wait:
        grabbed = _run_batch(todo, media_type, all_sources=all_sources, user_initiated=single_item,
                             automatic=automatic)
        return {"queued": len(todo), "skipped": len(items) - len(todo), "total": len(items),
                "grabbed": grabbed}
    if todo:
        threading.Thread(
            target=_run_batch,
            args=(todo, media_type),
            kwargs={"all_sources": all_sources, "user_initiated": single_item,
                    "automatic": automatic},
            daemon=True,
            name="wishlist-manual-search",
        ).start()
    return {"queued": len(todo), "skipped": len(items) - len(todo), "total": len(items)}


def search_all() -> Dict[str, str]:
    """Run the full (gated) wishlist drain NOW for both kinds, in the background.
    Grabs stop at the drain's 'Max downloads per run' (a click once handed the
    clients the whole wishlist); "cancel all" on the downloads page stops it.
    Per kind: 'started', 'busy' (a drain tick is already running), or 'empty'.
    Scoped to the requesting profile's wishlist — a user clicking "search all"
    searches their own list, not everyone's."""
    from api.video import get_video_db
    from core.profile_context import get_current_profile_id
    db = get_video_db()
    try:
        pid = int(get_current_profile_id() or 1)
    except Exception:
        pid = 1
    out: Dict[str, str] = {}
    # due_only=False: the user asked for everything NOW. Backoff paces the
    # machine's own hourly tick, it does not overrule a person clicking search.
    for media_type, fetch in (("movie", lambda: db.movie_wishlist_to_download(due_only=False, profile_id=pid)),
                              ("episode", lambda: _scene(db.episode_wishlist_to_download(due_only=False, profile_id=pid), db))):
        if vpw.is_running(media_type):
            out[media_type] = "busy"
            continue
        if not vpw._default_target_dir(media_type):
            out[media_type] = "unconfigured"
            continue
        if media_type == "movie":
            # same pre-flight as the drain: resolve availability dates so the
            # release-window gate can skip cinema-only films
            vpw._backfill_movie_available_dates()
        items = fetch() or []
        # search_all is a bulk sweep ("search all missing"): never treat owned
        # items as equal-quality replacements; run the normal upgrade-until-cutoff
        # guard so only missing or strictly-better upgrades are grabbed.
        todo = _prepare(items, media_type, user_initiated=False)
        if not todo:
            out[media_type] = "empty"
            continue

        def _guarded(todo=todo, media_type=media_type):
            # claim the drain's own guard atomically (S10): the old
            # check-then-act on vpw._running raced both the hourly tick and a
            # second search click — two bodies drained at once. H14's
            # _try_claim is the shared atomic backstop.
            if not vpw._try_claim(media_type):
                _finish(todo, media_type)
                return
            try:
                _run_batch(todo, media_type, cap=vpw._default_max_downloads(media_type), user_initiated=False)
            finally:
                vpw._release(media_type)

        threading.Thread(target=_guarded, daemon=True, name="wishlist-search-all").start()
        out[media_type] = "started"
    return out


def stop_all() -> None:
    """Cancel all: halt every running search-all, manual search and drain tick.
    Items already searched-but-not-grabbed simply stay on the wishlist."""
    vpw.request_stop()


# an approval that lands while the drain is running waits for it, this long
_APPROVED_WAIT_SECONDS = 600
_APPROVED_POLL_SECONDS = 15

def _drain_config(media_type: str) -> Optional[Dict[str, Any]]:
    """the wishlist automation's settings, or None when it's off: with
    automatic searching off, an approval waits like it always did"""
    return vpw.drain_settings(media_type)


def _approved_items(media_type: str, tmdb_id: int, profile_ids: List[int],
                    season_number=None, episode_number=None) -> List[Dict[str, Any]]:
    """the drain's own rows (released, not held) for this one title, from the
    claimants' wishlists, one per item"""
    from api.video import get_video_db
    db = get_video_db()
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for pid in profile_ids:
        if media_type == "movie":
            rows = db.movie_wishlist_to_download(due_only=False, profile_id=pid) or []
        else:
            rows = _scene(db.episode_wishlist_to_download(due_only=False, profile_id=pid) or [], db)
        for it in rows:
            if str(it.get("tmdb_id") or it.get("show_tmdb_id") or "") != str(tmdb_id):
                continue
            if season_number is not None and str(it.get("season_number")) != str(season_number):
                continue
            if episode_number is not None and str(it.get("episode_number")) != str(episode_number):
                continue
            key = vpw.item_key(it, media_type)
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
    return out


def _run_approved(media_type: str, cfg: Dict[str, Any], tmdb_id: int, profile_ids: List[int],
                  season_number, episode_number) -> Dict[str, Any]:
    def fetch(mt):
        return _approved_items(mt, tmdb_id, profile_ids, season_number, episode_number)

    deps = SimpleNamespace(update_progress=lambda *a, **k: None)
    deadline = time.monotonic() + _APPROVED_WAIT_SECONDS
    while True:
        try:
            res = vpw.auto_video_process_wishlist(
                dict(cfg), deps, media_type=media_type, fetch_items=fetch,
                still_wanted=vpw._default_still_wanted) or {}
        except Exception:   # noqa: BLE001 - the wishlist keeps it for the next tick
            logger.exception("approved search failed for %s %s", media_type, tmdb_id)
            return {}
        if res.get("reason") != "already_running" or time.monotonic() >= deadline:
            break
        # the drain is busy: it fetched its rows before this approval, so wait
        # for it rather than search the same title twice at once
        time.sleep(_APPROVED_POLL_SECONDS)
    logger.info("approved search for %s %s: %s searched, %s grabbed", media_type, tmdb_id,
                res.get("searched", 0), res.get("grabbed", 0))
    return res


def search_approved(kind: str, tmdb_id, profile_ids: Iterable[Any], *, season_number=None,
                    episode_number=None, wait: bool = False) -> bool:
    """#2468: an approved movie, show or episode is searched now, not at the
    next wishlist tick. only while that wishlist automation is on; a request
    held for a release pick has no rows here to search. returns whether a
    search was started (``wait`` runs it on this thread, for tests)."""
    media_type = {"movie": "movie", "show": "episode", "episode": "episode"}.get(str(kind or ""))
    pids = sorted({int(p) for p in profile_ids or () if p})
    if media_type is None or not tmdb_id or not pids:
        return False
    cfg = _drain_config(media_type)
    if cfg is None:
        return False
    try:
        if not vpw._default_target_dir(media_type):
            return False        # no library folder: the drain would skip it too
    except Exception:   # noqa: BLE001
        return False
    args = (media_type, cfg, int(tmdb_id), pids,
            season_number if kind == "episode" else None,
            episode_number if kind == "episode" else None)
    if wait:
        _run_approved(*args)
    else:
        threading.Thread(target=_run_approved, args=args, daemon=True,
                         name="request-approved-search").start()
    return True
