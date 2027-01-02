"""Video enrichment worker — one per source (TMDB, TVDB).

Mirrors the music worker: a daemon loop that pulls the next item needing
enrichment from video.db, asks its CLIENT to match it, and records the result.
The client is injected (a thin TMDB/TVDB adapter), so the worker's loop/queue/
status logic is fully testable with a fake client. Isolated: imports only
video.db helpers; no music code.
"""

from __future__ import annotations

import threading
import time

from utils.logging_config import get_logger
from core.item_clock import ItemClock
from utils.log_context import with_job
from core.video.enrichment.match_guard import match_args
from core.video.numbering import gap_fill

logger = get_logger("video_enrichment.worker")


class VideoEnrichmentWorker:
    # timed, for the tasks view (core/item_clock.py)
    current_item = ItemClock()

    def __init__(self, db, service, client, display_name=None, interval=2.0, retry_days=30):
        self.db = db
        self.service = service
        self.client = client
        self.display_name = display_name or service.upper()
        self.interval = interval
        self.retry_days = retry_days

        # OMDb is a ratings filler, not a matcher — it fetches scores by imdb_id
        # instead of running a match queue.
        self.is_ratings = hasattr(client, "ratings") and not hasattr(client, "match")

        self.running = False
        self.paused = False
        self.should_stop = False
        self._thread = None
        self._stop = threading.Event()
        self.current_item = None
        self.stats = {"matched": 0, "not_found": 0, "errors": 0}
        self.note = None                 # a human reason when auto-paused (e.g. bad key)
        self._rating_errors = 0          # consecutive ratings failures (transient backoff)
        self._cooldown_until = 0.0       # monotonic time to idle until (daily-limit backoff)

    # ── lifecycle ─────────────────────────────────────────────────────────────
    def start(self):
        if self.running:
            return
        self.should_stop = False
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self.should_stop = True
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        self.running = False

    def pause(self, persist=True):
        self.paused = True
        if persist:
            self._persist_paused()

    def resume(self, persist=True):
        self.paused = False
        if persist:
            self._persist_paused()

    def _persist_paused(self):
        # Survives restart, like music's <service>_enrichment_paused config flag.
        try:
            self.db.set_setting(self.service + "_paused", "1" if self.paused else "0")
        except Exception:
            logger.exception("video enrichment: could not persist pause for %s", self.service)

    def restore_paused(self):
        try:
            self.paused = str(self.db.get_setting(self.service + "_paused") or "") == "1"
        except Exception:
            logger.exception("video enrichment: could not restore pause for %s", self.service)

    @property
    def enabled(self):
        return bool(getattr(self.client, "enabled", False))

    # ── loop ──────────────────────────────────────────────────────────────────
    def _run(self):
        from core.video import background_gate
        while not self.should_stop:
            if self.paused or not self.enabled or background_gate.paused():
                # background_gate: nobody uses video and an admin paused it (#2523)
                self._stop.wait(1.0 if not background_gate.paused() else 30.0)
                continue
            # Daily-limit cooldown: idle until the quota resets, then auto-resume
            # (re-checks periodically so we pick back up shortly after midnight UTC).
            if self._cooldown_until > time.monotonic():
                self.current_item = None
                self._stop.wait(15.0)
                continue
            try:
                did = self.process_one()
            except Exception:
                logger.exception("video enrichment %s loop error", self.service)
                self.stats["errors"] += 1
                self._stop.wait(5.0)
                continue
            if did:
                self._stop.wait(self.interval)       # rate-limit between items
            else:
                self.current_item = None
                self._stop.wait(10.0)                # nothing to do — back off

    @with_job("video-enrich", lambda self, *a, **k: getattr(self, "service", ""))
    def process_one(self) -> bool:
        """Process a single item. Returns True if one was processed."""
        if self.is_ratings:
            return self._process_ratings_one()
        priority = None
        try:
            priority = self.db.get_setting("enrichment_priority") or None
        except Exception:
            logger.debug("enrichment priority lookup failed", exc_info=True)
        item = self.db.enrichment_next(self.service, self.retry_days, priority=priority)
        if not item:
            # No pending matches → use idle time for the full episode-list sync
            # (which also fills details for shows it touches), then the details
            # backfill for everything already episode-synced but missing `status`.
            return self._sync_episodes_once() or self._detail_backfill_one()
        self.current_item = {"type": item["kind"], "name": item["title"]}
        try:
            # Prefer the provider id the server already gave us (enrich BY ID, no
            # re-search); the client falls back to a title/year search if it's None.
            # the row's own imdb/tvdb id and its file names' year go along, so
            # a name search can't take the most popular title with that name
            year, hints = match_args(item["kind"], item)
            result = self.client.match(item["kind"], item["title"], year,
                                       known_id=item.get("known_id"), **hints)
        except Exception:
            logger.exception("video enrichment %s match failed for %s", self.service, item["title"])
            self.stats["errors"] += 1
            # The CALL failed (network/rate-limit/timeout) — record 'error', NOT
            # 'not_found', so a transient blip isn't permanently logged as "no
            # match". enrichment_next retries 'error' items after retry_days.
            self.db.enrichment_apply(self.service, item["kind"], item["id"], matched=False, error=True)
            return True
        if result and result.get("id"):
            self.db.enrichment_apply(self.service, item["kind"], item["id"], matched=True,
                                     external_id=result["id"], metadata=result.get("metadata"))
            self.stats["matched"] += 1
            # Visible progress in app.log, mirroring the music workers' style.
            logger.info("Matched %s '%s' -> %s ID: %s%s", item["kind"], item["title"],
                        self.display_name, result["id"],
                        " (by server id)" if item.get("known_id") else "")
            # Cascade: a matched show backfills its episodes' art/overview/rating
            # from the same provider (one call per season), so episodes ride along
            # with their show instead of being a separate (huge) queue.
            if item["kind"] == "show" and hasattr(self.client, "season_episodes"):
                nums = [s["season_number"] for s in (result.get("metadata") or {}).get("seasons") or []]
                self._cascade_episodes(item["id"], result["id"], nums)
        elif result and result.get("gone_id"):
            # the id it carries is gone from the provider: flagged for the
            # person, not stamped matched and not re-asked (#2662)
            self.db.enrichment_apply(self.service, item["kind"], item["id"], matched=False, review=True)
            self.stats["not_found"] += 1
            logger.info("%s has no %s %s any more: '%s' waits for Fix match", self.display_name,
                        item["kind"], result["gone_id"], item["title"])
        else:
            self.db.enrichment_apply(self.service, item["kind"], item["id"], matched=False)
            self.stats["not_found"] += 1
            logger.info("No %s match for %s '%s'", self.display_name, item["kind"], item["title"])
        return True

    def _process_ratings_one(self) -> bool:
        """OMDb worker: fetch IMDb/RT/Metacritic for the next library item that has
        an imdb_id but no ratings yet."""
        from .clients import OMDbAuthError
        item = self.db.ratings_next()
        if not item:
            self._rating_errors = 0
            return False
        self.current_item = {"type": item["kind"], "name": item["title"]}
        try:
            r = self.client.ratings(item["imdb_id"])
        except OMDbAuthError as e:
            msg = str(e)
            if "limit" in msg.lower():
                # Free-tier daily quota (1,000/req) — resets at midnight UTC. Cool
                # down and AUTO-RESUME (so a big library just spreads across days)
                # rather than pausing for good. Item not marked synced → retried.
                if self._cooldown_until <= time.monotonic():
                    logger.warning("OMDb daily request limit reached — idling ratings ~30 min; "
                                   "auto-resumes after the daily reset")
                self._cooldown_until = time.monotonic() + 1800
                self.note = "OMDb daily limit reached — resumes after reset"
                return False
            # Bad/expired/unactivated key affects EVERY item — pause instead of
            # churning the whole library + flooding the log. Transient pause (not
            # persisted) so fixing the key (which rebuilds the engine) resumes
            # automatically. The item is NOT marked synced, so it retries once
            # the key works.
            if not self.paused:
                logger.warning("OMDb rejected the API key — pausing ratings until it's fixed (%s)", msg)
            self.note = "OMDb API key rejected"
            self.pause(persist=False)
            return False
        except Exception as e:
            # Transient (network / rate-limit / 5xx) — don't burn the item to
            # 'synced'; back off, and pause after a few in a row so we don't spin.
            self.stats["errors"] += 1
            self._rating_errors = getattr(self, "_rating_errors", 0) + 1
            logger.warning("OMDb ratings fetch failed for '%s': %s", item["title"], e)
            if self._rating_errors >= 3:
                logger.warning("OMDb: pausing ratings after repeated errors")
                self.note = "OMDb temporarily unavailable"
                self.pause(persist=False)
                self._rating_errors = 0
            return False
        self._rating_errors = 0
        self._cooldown_until = 0.0
        self.note = None
        if r:
            self.db.apply_ratings(item["kind"], item["id"], r)       # marks synced
            self.stats["matched"] += 1
            logger.info("Rated %s '%s' -> IMDb %s", item["kind"], item["title"], item["imdb_id"])
        else:
            self.db.mark_ratings_synced(item["kind"], item["id"])    # genuine no-data
            self.stats["not_found"] += 1
        return True

    def _sync_episodes_once(self) -> bool:
        """Background episode-sync: pull the FULL season/episode list for one
        already-matched show that hasn't been synced, so library cards show real
        owned/total. TMDB-only (it owns season_episodes). Returns True if it did
        work (so the loop rate-limits between shows)."""
        # tmdb's queue only. the tvdb client grew season_episodes for gap-fill,
        # so a hasattr check let the tvdb worker take shows off this queue,
        # choke on its list-shaped answer, and mark them synced with nothing
        # pulled.
        if self.service != "tmdb" or not hasattr(self.client, "season_episodes"):
            return False
        show = self.db.episode_sync_next()
        if not show:
            return False
        self.current_item = {"type": "episodes", "name": show["title"]}
        try:
            result = self.client.match("show", show["title"], show.get("year"),
                                       known_id=show.get("tmdb_id"))
            if result and result.get("id"):
                self.db.enrichment_apply("tmdb", "show", show["id"], matched=True,
                                         external_id=result["id"], metadata=result.get("metadata"))
                nums = [s["season_number"] for s in (result.get("metadata") or {}).get("seasons") or []]
                self._cascade_episodes(show["id"], result["id"], nums)   # marks synced
                logger.info("Synced full episode list for show '%s'", show["title"])
            else:
                self.db.mark_episodes_synced(show["id"])     # no match → don't re-pick
        except Exception:
            logger.exception("episode sync failed for show '%s'", show["title"])
            self.db.mark_episodes_synced(show["id"])         # move on (never loop on one show)
        return True

    def _detail_backfill_one(self) -> bool:
        """Background TMDB details backfill: re-fetch ONE already-matched show/movie
        that's missing details-only fields (status, network, tagline, rating…) and
        gap-fill them. The matcher skips server-pre-matched items, so without this
        their `status` stays blank — and the watchlist's airing-default can't see
        them. Returns True if it did work (so the loop rate-limits).

        TMDB-ONLY: `status` (+ network/tagline/…) come from TMDB and the queue is
        keyed on tmdb_id. Running it on the TVDB worker would feed a TMDB id to
        TVDB (→ 404 on every show) and double-process the queue."""
        if self.service != "tmdb" or not hasattr(self.client, "match"):
            return False
        item = self.db.detail_backfill_next("show") or self.db.detail_backfill_next("movie")
        if not item:
            return False
        self.current_item = {"type": item["kind"], "name": item["title"]}
        try:
            result = self.client.match(item["kind"], item["title"], item.get("year"),
                                       known_id=item.get("tmdb_id"))
            if result and result.get("id"):
                # Gap-fill only (never clobbers server data); fills status et al.
                self.db.enrichment_apply("tmdb", item["kind"], item["id"], matched=True,
                                         external_id=result["id"], metadata=result.get("metadata"))
                logger.info("Backfilled details for %s '%s'", item["kind"], item["title"])
            elif result and result.get("gone_id"):
                self.db.enrichment_apply("tmdb", item["kind"], item["id"], matched=False, review=True)
            self.db.mark_details_synced(item["kind"], item["id"])   # attempted once → don't re-pick
        except Exception:
            # Transient call failure — leave details_synced=0 so it retries later.
            logger.exception("detail backfill failed for %s '%s'", item["kind"], item["title"])
            self.stats["errors"] += 1
        return True

    def _season_plans(self, show_id, tvdb_id, fetched, tmdb_seasons) -> dict:
        """{season: (groups, moved, kept)} for the seasons that are not simply
        filed as TMDB has them. groups are its episodes by season, moved the
        numbers they left, kept the split numbers of a season the server has
        in one piece."""
        from core.video.numbering import (align, anilist_regroup, cut_differently, regroup_season,
                                          renumbered, server_follows_tvdb, tvdb_regular, tvdb_season)
        plans, clash = {}, False
        for snum, data in fetched.items():
            eps = (data or {}).get("episodes")
            if not eps:
                continue
            groups, moved = {snum: eps}, {}
            if tvdb_id:
                # TMDB lumps some anime into one season (Jujutsu Kaisen
                # S01E01-59); TVDB and everything that names files split
                # it. file those under TVDB's numbers, unless the server
                # already numbers them TMDB's way.
                groups, moved = regroup_season(self.db, tvdb_id, snum, eps)
                if moved and cut_differently(snum, eps, moved, tmdb_seasons,
                                             tvdb_season(self.db, None, tvdb_id, snum)):
                    clash = True
                    break
            if not moved:
                # no TVDB key, or TVDB didn't split it: the anime id map
                # and AniList's episode counts know the same split
                groups, moved = anilist_regroup(snum, eps, self.db.anime_entries("show", show_id))
                if moved and cut_differently(snum, eps, moved, tmdb_seasons):
                    groups, moved = {snum: eps}, {}
            kept = {}
            if moved and self.db.server_has_episodes(show_id, snum, list(moved)):
                # the season stays as the server has it, and the split
                # numbers are written down: nothing is released or
                # subtitled as S01E48, so search and subtitles ask for
                # S03E01 (Thibs)
                kept, groups, moved = moved, {snum: eps}, {}
            plans[snum] = (groups, moved, kept)
        if not clash:
            return plans
        # both cut it into seasons, at other places (#3036). it stays as TMDB
        # has it, unless the server's own episodes are numbered TVDB's way:
        # then all of it goes by TVDB, never half and half
        server = self.db.server_episode_titles(show_id)
        if not server:
            return {}
        theirs = tvdb_regular(self.db, tvdb_id)
        regular = {n: (d or {}).get("episodes") or [] for n, d in fetched.items() if n > 0}
        onto = align([((n, e["episode_number"]), e.get("air_date")) for n, eps in regular.items()
                      for e in eps if e.get("episode_number") is not None], theirs)
        if not server_follows_tvdb(server, regular, tmdb_seasons, theirs, onto):
            return {}
        return {n: (renumbered(eps, n, onto), {}, {}) for n, eps in regular.items()}

    def _cascade_episodes(self, show_id, tv_id, season_numbers=None, mark_synced=True,
                          tmdb_seasons=None) -> None:
        """Backfill a show's episode list from the provider (one call per season) —
        owned + missing. Best-effort: a season failure never aborts the show's
        enrichment. Falls back to the known seasons if none are passed.

        ``mark_synced=False`` skips flagging the show episodes-synced — for a scoped
        refresh (e.g. the nightly airing job pulling only the current season), which
        must not claim the FULL history was pulled. ``tmdb_seasons`` is then
        every season TMDB has, so a split still knows what is taken.

        Air dates are OVERWRITTEN (not gap-filled) when this worker is the TMDB
        one: TMDB is the schedule source of truth, and a rescheduled premiere
        must move."""
        from core.video import season_order
        order = season_order.of_show(self.db, show_id)
        if not season_order.still(self.db, show_id, order):
            return      # its numbers are changing right now, it's synced after that
        seasons = season_numbers
        if order and (not seasons or self.service != "tmdb"):
            # the library's season numbers are the order's: ask for the ones
            # this provider has the show in
            seasons = sorted({(r.tmdb if self.service == "tmdb" else r.release)[0] for r in order.rows})
        if not seasons:
            try:
                seasons = self.db.show_season_numbers(show_id)
            except Exception:
                logger.exception("episode backfill: season list failed for show %s", show_id)
                return
        tvdb_id = None
        if self.service == "tmdb":
            try:
                tvdb_id = (self.db.show_match_info(show_id) or {}).get("tvdb_id")
            except Exception:
                logger.debug("episode backfill: no tvdb id for show %s", show_id, exc_info=True)
        fetched, whole = {}, bool(season_numbers)
        for snum in seasons:
            try:
                got = self.client.season_episodes(tv_id, snum)
                if not season_order.still(self.db, show_id, order):
                    return
                if isinstance(got, list) and order:
                    for gnum, eps in season_order.file_under(order, snum, got, by="release").items():
                        self.db.backfill_episodes(show_id, gnum, eps)
                    continue
                if isinstance(got, list):
                    # TVDB answers with the bare list, which stopped here at
                    # every season. it fills TMDB's gaps, and only them: it may
                    # cut the show at other places (#3036)
                    got = {"episodes": gap_fill(snum, got, self.db.episode_days(show_id))}
                fetched[snum] = got
            except Exception:
                whole = False
                logger.exception("episode backfill failed: show %s season %s", show_id, snum)
        plans, listed = {}, {}
        if order and self.service == "tmdb":
            # a show kept in another season order (#3224)
            try:
                listed = season_order.sync_episodes(self.db, show_id, order, fetched, tvdb_id)
                if listed is None:
                    return
            except Exception:
                whole = False
                logger.exception("episode backfill failed: show %s in its season order", show_id)
            fetched = {}
        elif self.service == "tmdb":
            if tmdb_seasons is None:
                # a season TMDB only announced has nothing in it to clash with
                tmdb_seasons = [n for n in seasons if (fetched.get(n) or {}).get("episodes")
                                or (season_numbers and n not in fetched)]
            plans = self._season_plans(show_id, tvdb_id, fetched, tmdb_seasons)
        for snum, data in fetched.items():
            try:
                if data and data.get("episodes"):
                    groups, moved, kept = plans.get(snum) or ({snum: data["episodes"]}, {}, {})
                    if self.service == "tmdb":
                        self.db.set_scene_numbers(show_id, snum, kept)
                    for gnum, eps in groups.items():
                        if not eps:
                            continue
                        own = gnum == snum
                        self.db.backfill_episodes(
                            show_id, gnum, eps,
                            data.get("overview") if own else None,
                            data.get("poster_url") if own else None,
                            # TMDB is the schedule source of truth: a rescheduled
                            # premiere must move. Other providers (TVDB) stay
                            # gap-fill so they never clobber TMDB's data.
                            overwrite_air_date=(self.service == "tmdb"))
                        listed.update({(int(gnum), int(e["episode_number"])): e for e in eps
                                       if e.get("episode_number") is not None})
                    if moved:
                        self.db.retire_renumbered_episodes(show_id, snum, moved)
            except Exception:
                whole = False
                logger.exception("episode backfill failed: show %s season %s", show_id, snum)
        if whole and mark_synced and self.service == "tmdb":
            try:
                gone = self.db.settle_episodes(show_id, listed)
                if gone:
                    logger.info("episode sync: show %s had %d episodes listed twice", show_id, gone)
            except Exception:
                logger.exception("episode backfill: could not settle show %s", show_id)
        if mark_synced:
            try:
                self.db.mark_episodes_synced(show_id)
            except Exception:
                logger.exception("episode backfill: could not mark synced for show %s", show_id)

    # ── status (same shape the music enrichment API returns) ──────────────────
    def get_stats(self) -> dict:
        breakdown = self.db.enrichment_breakdown(self.service)
        # Errored items are outstanding (retried later), so they count as pending
        # work — the worker isn't "Complete" while any remain. Episode art is a
        # coverage-only cascade (no queue), so it's excluded from idle/pending.
        pending = sum(b["pending"] + b.get("errors", 0)
                      for b in breakdown.values() if not b.get("coverage_only"))
        # Shows still needing their full episode list pulled count as outstanding
        # work for the TMDB worker (so it isn't "Complete" while syncing).
        if self.service == "tmdb" and hasattr(self.client, "season_episodes"):
            try:
                pending += self.db.episode_sync_pending_count()
            except Exception:
                logger.debug("episode_sync_pending_count failed", exc_info=True)
        # NB: the TMDB details backfill (status/network/…) is a background gap-fill on
        # ALREADY-matched items — like episode coverage, it doesn't block "Complete".
        # It still runs in the idle loop; it's just not counted as blocking pending.
        cooling = self._cooldown_until > time.monotonic()
        running = self.running and not self.paused and self.enabled and not cooling
        idle = running and pending == 0 and self.current_item is None
        progress = {}
        for kind, b in breakdown.items():
            total = b["matched"] + b["not_found"] + b.get("errors", 0) + b["pending"]
            done = b["matched"] + b["not_found"]
            progress[kind] = {"matched": b["matched"], "total": total,
                              "percent": round(done / total * 100) if total else 0}
        return {
            "enabled": self.enabled,
            "needs_key": True,   # matchers (TMDB/TVDB/OMDb) always require an API key
            "running": running,
            "paused": self.paused or cooling,    # cooldown reads as paused in the UI
            "idle": idle,
            "current_item": self.current_item,
            "note": self.note,
            "cooldown": cooling,
            "stats": {**self.stats, "pending": pending},
            "progress": progress,
            "breakdown": breakdown,
        }
