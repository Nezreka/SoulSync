"""DownloadEngine — central owner of cross-source download operations.

The engine owns the live source catalog (including aliases/unavailable
sources), active-download state, background workers, throttling, aggregate
status/cancel operations, hybrid search and final source dispatch. Individual
plugins retain source-specific protocol/authentication and their atomic
search/download implementations.

``DownloadOrchestrator`` remains the compatibility facade and policy layer; it
delegates source resolution and operational dispatch to this class.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple

from core.download_plugins.types import track_candidates
from utils.logging_config import get_logger

logger = get_logger("download_engine")


# Type alias for the per-download state dict. Today's clients each
# define their own slightly-different shape (see Phase A pinning
# tests); the engine stores them as opaque dicts and the per-plugin
# accessor preserves the source-specific fields.
DownloadRecord = Dict[str, Any]


class DownloadEngine:
    """Central state for every active download across every source.

    State is keyed by ``(source_name, download_id)`` so the same
    UUID could hypothetically appear in two sources without
    collision (in practice each source generates its own UUID4
    so collisions are negligible — the source qualifier exists
    so the engine can answer "which plugin owns this download" in
    O(1) without iterating every plugin).

    Thread safety: per-source lock sharding. Each source gets its own
    RLock — progress callbacks on Deezer don't block Tidal's worker
    and vice versa, matching the pre-refactor behavior where each
    client owned its own download lock. Read-only accessors
    (``get_record``, ``iter_records_for_source``) take the source's
    lock briefly and return a SHALLOW COPY so the caller can iterate
    without holding the lock. Callers that need to mutate a record
    should use ``update_record`` which takes the lock and applies the
    patch atomically.
    """

    def __init__(self) -> None:
        # Nested dict: source_name → {download_id → record}. Replaces
        # the original single-dict composite-key layout so
        # ``iter_records_for_source`` is O(source_records) instead of
        # O(total_records).
        self._records: Dict[str, Dict[str, DownloadRecord]] = {}
        # source -> when its slow listing was last logged (get_all_downloads)
        self._slow_plugin_logged: Dict[str, float] = {}
        # Per-source RLocks. Each source gets its own so progress
        # updates on one source never block writes on another. RLock
        # so a plugin's worker callback can re-enter while holding the
        # lock for its own update. Lazily created via ``_source_lock``;
        # the meta-lock guards creation against the create-race window
        # where two threads could both miss + both create.
        self._source_locks: Dict[str, threading.RLock] = {}
        self._source_locks_lock = threading.Lock()
        # Plugins that have registered with the engine. Source name
        # → plugin instance.
        self._plugins: Dict[str, Any] = {}
        # Alias → canonical-name map. Lets engine resolve legacy
        # source-name strings (e.g. ``'deezer_dl'`` for Deezer) to
        # the canonical key in ``_plugins``. Cin's review caught
        # that engine.cancel_download(source_hint='deezer_dl')
        # silently fell through to Soulseek because alias resolution
        # only existed at the registry, not on the engine.
        self._aliases: Dict[str, str] = {}
        # Background download worker — lives on the engine because
        # it owns the cross-source state the worker mutates. Lazy
        # import keeps the engine module standalone.
        from core.download_engine.worker import BackgroundDownloadWorker
        self.worker = BackgroundDownloadWorker(self)

    # ------------------------------------------------------------------
    # Plugin registration
    # ------------------------------------------------------------------

    def register_plugin(self, source_name: str, plugin: Optional[Any],
                        aliases: Tuple[str, ...] = ()) -> None:
        """Register a plugin under its canonical source name. Called
        once per source by the orchestrator after the registry's
        ``initialize`` builds the client instances.

        ``aliases`` is the list of legacy source-name strings that
        should resolve to this plugin (e.g. ``'deezer_dl'`` for
        Deezer). Without alias resolution the engine couldn't route
        cancel/lookup calls that came in with the legacy name.

        If the plugin exposes ``set_engine(engine)``, the engine
        passes a self-reference so the plugin can dispatch into
        ``engine.worker`` / read state / etc. Plugins that haven't
        been migrated to the engine yet simply don't define
        ``set_engine`` — they keep their pre-engine behavior
        unchanged.

        Also reads the plugin's declared ``RateLimitPolicy`` (via
        the ``rate_limit_policy()`` method or ``RATE_LIMIT_POLICY``
        class attribute) and applies it to the worker. Plugins that
        don't declare a policy get the conservative default
        (concurrency=1, delay=0).
        """
        if source_name in self._plugins:
            logger.warning("Plugin %s already registered with engine — overwriting", source_name)
        self._plugins[source_name] = plugin
        for alias in aliases:
            self._aliases[alias] = source_name

        # Keep failed/unavailable sources in the name+alias catalog. Dispatch
        # can then fail loudly for an explicitly selected source instead of
        # misclassifying its name as a Soulseek peer. Aggregate operations
        # already skip ``None`` plugins.
        if plugin is None:
            return

        # Apply the plugin's rate-limit policy BEFORE set_engine so
        # set_engine callbacks can override per-source if they need
        # config-driven values (e.g. YouTube's user-tunable delay).
        from core.download_engine.rate_limit import resolve_policy
        policy = resolve_policy(plugin)
        self.worker.set_concurrency(source_name, policy.download_concurrency)
        self.worker.set_delay(source_name, policy.download_delay_seconds)

        set_engine = getattr(plugin, 'set_engine', None)
        if callable(set_engine):
            try:
                set_engine(self)
            except Exception as exc:
                logger.warning(
                    "Plugin %s set_engine callback failed: %s", source_name, exc,
                )

    def get_plugin(self, source_name: str) -> Optional[Any]:
        """Return the plugin instance for the given source name.
        Resolves through aliases — e.g. ``get_plugin('deezer_dl')``
        returns the same instance as ``get_plugin('deezer')``."""
        if source_name in self._plugins:
            return self._plugins[source_name]
        canonical = self._aliases.get(source_name)
        if canonical:
            return self._plugins.get(canonical)
        return None

    def _resolve_canonical(self, source_name: str) -> Optional[str]:
        """Return the canonical source name for an input that may be
        an alias. Returns None if the input matches neither a
        canonical name nor an alias."""
        if source_name in self._plugins:
            return source_name
        return self._aliases.get(source_name)

    def registered_sources(self) -> List[str]:
        return list(self._plugins.keys())

    async def dispatch_download(
        self,
        username: str,
        filename: str,
        file_size: int = 0,
        *,
        default_source: str = "soulseek",
        quality_profile_id=None,
        wanted_track=None,
    ) -> Optional[str]:
        """Route one already-selected result to its owning plugin.

        Streaming results encode their source (or a registered legacy alias)
        in ``username``.  An unrecognized value is a real Soulseek peer name,
        so it must fall back to ``default_source`` while remaining unchanged in
        the plugin call.  Keeping this distinction at the registry-owning
        engine boundary makes download dispatch, status and cancellation share
        one source-resolution contract (Library-v2 roadmap P2-23).

        This method deliberately does not perform source fallback: ``filename``
        contains a source-specific target id.  Search/candidate selection has
        already chosen the source, and trying that opaque id on a different
        plugin would not be meaningful.

        ``quality_profile_id`` is the item's profile, exposed for the duration
        of the transfer so source-tier resolution answers for THIS download
        rather than the app default (ported from upstream, which does the same
        around its per-source if/else in the orchestrator). Torrent and usenet
        take it as an explicit argument as well: they pick a release from a file
        list and need the ladder, not just the ambient context.

        ``wanted_track`` (``{title, artist}``) is the one song a request wants.
        Torrent uses it to download only that song from an album torrent,
        Lidarr to hand over that song from the album it imported.
        """
        canonical = self._resolve_canonical(username) if username else None
        source_name = canonical or default_source
        plugin = self.get_plugin(source_name)
        if plugin is None:
            raise RuntimeError(
                f"{source_name} download client not available (failed to initialize)"
            )

        logger.info("Dispatching download through %s: %s", source_name, filename)
        from core.quality.source_map import quality_profile_context

        with quality_profile_context(quality_profile_id):
            if source_name == "torrent" and wanted_track:
                return await plugin.download(
                    username, filename, file_size,
                    quality_profile_id=quality_profile_id,
                    wanted_track=wanted_track,
                )
            if source_name in ("torrent", "usenet"):
                return await plugin.download(
                    username, filename, file_size,
                    quality_profile_id=quality_profile_id,
                )
            if source_name == "lidarr" and wanted_track:
                return await plugin.download(
                    username, filename, file_size, wanted_track=wanted_track)
            return await plugin.download(username, filename, file_size)

    def _source_lock(self, source_name: str) -> threading.RLock:
        """Return the per-source RLock, lazy-creating it on first use.
        The meta-lock around the cache lookup closes the create-race
        window where two threads both miss + both create a fresh lock.
        """
        with self._source_locks_lock:
            lock = self._source_locks.get(source_name)
            if lock is None:
                lock = threading.RLock()
                self._source_locks[source_name] = lock
            return lock

    # ------------------------------------------------------------------
    # Active-downloads state — Phase B core surface
    # ------------------------------------------------------------------

    def add_record(self, source_name: str, download_id: str, record: DownloadRecord) -> None:
        """Insert a fresh download record. Used by clients (today
        directly via their own dicts; Phase B2 routes them through
        here)."""
        with self._source_lock(source_name):
            source_bucket = self._records.setdefault(source_name, {})
            if download_id in source_bucket:
                logger.warning("Replacing existing download record for %s/%s", source_name, download_id)
            source_bucket[download_id] = dict(record)

    def update_record(self, source_name: str, download_id: str, patch: DownloadRecord) -> None:
        """Apply a partial patch to an existing record. No-op if the
        record was already removed (e.g. cancelled mid-update)."""
        with self._source_lock(source_name):
            existing = self._records.get(source_name, {}).get(download_id)
            if existing is None:
                return
            existing.update(patch)
        # a cooled source's claim waits for the first sign its stream started
        # (#2414). an empty dict when no cooldown is on: one lookup, no lock
        if self.worker.claims_pending and download_id in self.worker.claims_pending:
            self.worker.note_stream_progress(download_id, patch)

    def update_record_unless_state(self, source_name: str, download_id: str,
                                   patch: DownloadRecord,
                                   skip_if_state_in: Tuple[str, ...] = ()) -> bool:
        """Atomically check the record's state and apply ``patch`` only
        if the current state is NOT in ``skip_if_state_in``. Returns
        True if the patch was applied, False if it was skipped (or
        the record didn't exist).

        Used by the background download worker's ``_mark_terminal``
        to avoid the read-then-write race Cin flagged: a cancel
        landing between the snapshot and update could be overwritten
        back to Errored / Completed. Holding the source's lock across
        the check + write closes the window.
        """
        with self._source_lock(source_name):
            existing = self._records.get(source_name, {}).get(download_id)
            if existing is None:
                return False
            if existing.get('state') in skip_if_state_in:
                return False
            existing.update(patch)
            return True

    def remove_record(self, source_name: str, download_id: str) -> Optional[DownloadRecord]:
        """Delete a record (cancellation cleanup). Returns the
        removed record or None if not found."""
        with self._source_lock(source_name):
            source_bucket = self._records.get(source_name)
            if not source_bucket:
                return None
            removed = source_bucket.pop(download_id, None)
            # Drop the empty source bucket so iteration / membership
            # checks don't see a stale source key.
            if not source_bucket:
                self._records.pop(source_name, None)
            return removed

    def get_record(self, source_name: str, download_id: str) -> Optional[DownloadRecord]:
        """Return a SHALLOW COPY of the record. Caller mutations
        don't affect engine state — use ``update_record`` for that."""
        with self._source_lock(source_name):
            record = self._records.get(source_name, {}).get(download_id)
            return dict(record) if record is not None else None

    def iter_records_for_source(self, source_name: str) -> Iterator[DownloadRecord]:
        """Yield SHALLOW COPIES of every record owned by a source.
        Holds the source's lock briefly to snapshot, then yields
        outside the lock so callers can spend arbitrary time on each
        record.

        With the nested-dict layout this is O(source_records) — only
        touches the bucket for the requested source, not every record
        across every source.
        """
        with self._source_lock(source_name):
            source_bucket = self._records.get(source_name, {})
            snapshot = [dict(record) for record in source_bucket.values()]
        for record in snapshot:
            yield record

    # ------------------------------------------------------------------
    # Cross-source query dispatch — Phase B2 surface
    # ------------------------------------------------------------------
    #
    # The orchestrator historically iterated every plugin in its own
    # ``get_all_downloads`` / ``get_download_status`` / ``cancel_download``
    # methods (with hand-maintained client lists, before the registry
    # came along). That iteration logic moves into the engine here so
    # the orchestrator becomes a thin pass-through (Phase B3).
    #
    # In Phase B these methods iterate the registered plugins and call
    # their existing ``get_all_downloads`` / ``cancel_download``
    # methods — same behavior as today, just in a new home. Phase C/D
    # will replace plugin-iteration with direct engine-state queries
    # once the thread worker is also lifted.
    #
    # All methods are async to match the per-plugin contract.

    async def get_all_downloads(self, exclude: Tuple[str, ...] = (),
                                plugin_timeout: Optional[float] = None):
        """Aggregated view across every registered plugin's active
        downloads. Per-plugin exceptions are swallowed (one source
        failing shouldn't take down cross-source aggregation) but
        logged at debug level — same defensive shape the legacy
        orchestrator had.

        ``exclude`` skips named sources entirely. The download monitor
        passes ``('soulseek',)`` so it doesn't double-fetch slskd
        transfers (it already pulled them via the slskd transfers
        endpoint earlier in the same loop).
        """
        all_downloads = []

        async def _fetch(source_name, plugin):
            started = time.monotonic()
            try:
                call = plugin.get_all_downloads()
                if plugin_timeout is None:
                    return source_name, await call
                return source_name, await asyncio.wait_for(call, plugin_timeout)
            except asyncio.TimeoutError:
                # ``plugin_timeout`` is for display callers (the downloads
                # page): one slow client held every row for ~97s with nothing
                # in the log to say which (Oct 31 2026). It sits this
                # refresh out and is named, once per window.
                if time.monotonic() - self._slow_plugin_logged.get(source_name, 0.0) > 600:
                    self._slow_plugin_logged[source_name] = time.monotonic()
                    logger.warning(
                        "%s took over %.0fs to list its downloads; its rows are left out "
                        "of this refresh", source_name, time.monotonic() - started)
                return source_name, []
            except Exception as exc:
                logger.debug("%s get_all_downloads failed: %s", source_name, exc)
                return source_name, []

        # Fan out across plugins concurrently: this runs on the monitor's 1s
        # tick, so serial per-plugin awaits delayed every decision by the sum
        # of plugin latencies. gather() preserves registration order, so the
        # flattened result is deterministic; each plugin is still isolated by
        # its own try/except (a failing plugin contributes no rows).
        sources = [(name, plugin) for name, plugin in self._plugins.items()
                   if plugin is not None and name not in exclude]
        for _, rows in await asyncio.gather(
                *(_fetch(name, plugin) for name, plugin in sources)):
            all_downloads.extend(rows)
        return all_downloads

    async def get_download_status(self, download_id: str):
        """Find a download_id across every plugin. Returns the first
        plugin's response or None if no plugin owns it."""
        for source_name, plugin in self._plugins.items():
            if plugin is None:
                continue
            try:
                status = await plugin.get_download_status(download_id)
                if status:
                    return status
            except Exception as exc:
                logger.debug("%s get_download_status failed: %s", source_name, exc)
        return None

    async def cancel_download(self, download_id: str,
                              source_hint: Optional[str] = None,
                              remove: bool = False) -> bool:
        """Cancel a download. ``source_hint`` is the source name (or
        legacy alias like ``'deezer_dl'``, or a real Soulseek peer
        username) — when provided, routes directly to that plugin.
        When omitted, every plugin is asked in turn until one accepts.

        Cin's review caught a bug here: legacy alias strings like
        ``'deezer_dl'`` weren't resolved to the canonical ``'deezer'``
        plugin name, so the cancel silently fell through to Soulseek.
        Resolution now goes through ``_resolve_canonical`` first.
        """
        # Direct routing when the caller knows the source.
        if source_hint:
            canonical = self._resolve_canonical(source_hint)
            # Streaming source names (or aliases) resolve to a
            # registered plugin. Anything else (real Soulseek peer
            # name not in our registry) routes to Soulseek.
            if canonical and canonical != 'soulseek':
                target_plugin = self._plugins.get(canonical)
                if target_plugin is not None:
                    try:
                        return await target_plugin.cancel_download(
                            download_id, source_hint, remove,
                        )
                    except Exception as exc:
                        logger.debug("%s cancel_download failed: %s", canonical, exc)
                        return False
            soulseek = self._plugins.get('soulseek')
            if soulseek is not None:
                try:
                    return await soulseek.cancel_download(download_id, source_hint, remove)
                except Exception as exc:
                    logger.debug("soulseek cancel_download failed: %s", exc)
                    return False

        # No hint → ask every plugin until one cancels successfully.
        for source_name, plugin in self._plugins.items():
            if plugin is None:
                continue
            try:
                if await plugin.cancel_download(download_id, source_hint, remove):
                    return True
            except Exception as exc:
                logger.debug("%s cancel_download failed: %s", source_name, exc)
        return False

    async def clear_all_completed_downloads(self) -> bool:
        """Best-effort cleanup of every plugin's completed-downloads
        list. Skips plugins that report not-configured (saves API
        calls + log noise)."""
        results = []
        for source_name, plugin in self._plugins.items():
            if plugin is None:
                continue
            if hasattr(plugin, 'is_configured') and not plugin.is_configured():
                logger.debug("Skipping %s clear_all_completed_downloads (not configured)", source_name)
                continue
            try:
                results.append(await plugin.clear_all_completed_downloads())
            except Exception as exc:
                logger.warning("%s clear_all_completed_downloads failed: %s", source_name, exc)
                results.append(False)
        return all(results) if results else True

    # ------------------------------------------------------------------
    # Hybrid fallback — Phase F surface
    # ------------------------------------------------------------------

    async def search_with_fallback(self, query: str, source_chain,
                                   timeout=None, progress_callback=None):
        """Try each source in ``source_chain`` until one returns
        tracks. Skips unconfigured / unregistered sources, swallows
        per-source exceptions. Returns the first non-empty
        (tracks, albums) tuple, or ``([], [])`` when every source
        in the chain is exhausted.

        Priority mode is deliberately quality-AGNOSTIC at search time — source
        order is king and the first source that returns any tracks wins, exactly
        matching pre-quality-system behaviour byte-for-byte (#896 review #3).
        Quality-gating the priority path would deprioritise e.g. a soulseek
        mp3 whose bitrate slskd omitted (``bitrate=None`` → "unsatisfied"),
        changing which source wins and adding latency for users who never opted
        in. Cross-source quality pooling is the job of best_quality mode
        (``search_all_sources``); final per-result ranking still happens in the
        orchestrator's match/quality filter. RAW tracks are returned.

        Replaces orchestrator's hand-rolled hybrid search loop. The
        chain is ordered (most-preferred first).
        """
        for i, source_name in enumerate(source_chain):
            plugin = self._plugins.get(source_name)
            if plugin is None:
                logger.info(f"Skipping {source_name} (not available)")
                continue
            if hasattr(plugin, 'is_configured') and not plugin.is_configured():
                logger.info(f"Skipping {source_name} (not configured)")
                continue

            try:
                logger.info(f"Trying {source_name} (priority {i+1}): {query}")
                tracks, albums = await plugin.search(query, timeout, progress_callback)
                # a soulseek search whose every hit sat in a folder group has
                # no loose tracks but still has candidates (#2228)
                if not track_candidates(tracks, albums):
                    continue
                logger.info(f"{source_name} found {len(tracks or [])} tracks, {len(albums or [])} albums")
                return (tracks, albums)
            except Exception as e:
                logger.warning(f"{source_name} search failed: {e}")

        logger.warning(
            "Hybrid search: all sources (%s) found nothing for: %s",
            ', '.join(source_chain), query,
        )
        return ([], [])

    async def search_all_sources(self, query: str, source_chain,
                                 timeout=None, progress_callback=None,
                                 exclude_sources=None):
        """Best-quality mode: pool RAW tracks from EVERY configured source in
        ``source_chain`` instead of stopping at the first satisfying one.

        Unlike :meth:`search_with_fallback`, no source short-circuits the
        search — the caller (orchestrator/worker) ranks the combined pool
        best→worst by actual audio quality. ``exclude_sources`` drops sources
        whose per-source retry budget is already spent (so their candidates
        never re-enter the pool). Unconfigured / unregistered / raising sources
        are skipped exactly like the fallback path. Returns
        ``(combined_tracks, combined_albums)``.
        """
        excluded = {s.lower() for s in (exclude_sources or []) if s}
        pooled_tracks = []
        pooled_albums = []
        # Per-source contribution for an honest pool log — e.g. a release-level
        # source like usenet/torrent that returns nothing for a track-title
        # query should read "usenet=0", not silently hide behind the chain name.
        contributions = []

        # Decide which sources to actually query, recording why the rest were
        # skipped. Searches then run CONCURRENTLY so the pool waits only for the
        # slowest source (e.g. usenet/Prowlarr, which can be slow) rather than
        # the sum of every source's latency.
        to_search = []  # (source_name, plugin)
        for source_name in source_chain:
            if source_name.lower() in excluded:
                contributions.append(f"{source_name}=excluded")
                continue
            plugin = self._plugins.get(source_name)
            if plugin is None:
                logger.info(f"Skipping {source_name} (not available)")
                contributions.append(f"{source_name}=unavailable")
                continue
            if hasattr(plugin, 'is_configured') and not plugin.is_configured():
                logger.info(f"Skipping {source_name} (not configured)")
                contributions.append(f"{source_name}=unconfigured")
                continue
            to_search.append((source_name, plugin))

        async def _one(plugin):
            return await plugin.search(query, timeout, progress_callback)

        results = await asyncio.gather(
            *[_one(plugin) for _, plugin in to_search],
            return_exceptions=True,
        )

        for (source_name, _), result in zip(to_search, results, strict=True):
            if isinstance(result, Exception):
                logger.warning(f"{source_name} search failed: {result}")
                contributions.append(f"{source_name}=error")
                continue
            tracks, albums = result
            n = len(tracks) if tracks else 0
            if tracks:
                pooled_tracks.extend(tracks)
            if albums:
                pooled_albums.extend(albums)
            contributions.append(f"{source_name}={n}")

        logger.info(
            "Best-quality pool: %d candidates [%s] for: %s",
            len(pooled_tracks), ', '.join(contributions), query,
        )
        return (pooled_tracks, pooled_albums)

    async def download_with_fallback(self, username: str, filename: str,
                                     file_size: int, source_chain) -> Optional[str]:
        """Try each source in ``source_chain`` until one accepts the
        download (returns a non-None download_id). Fixes the legacy
        bug where hybrid mode silently routed to a single source via
        the username hint with no retry on failure.

        ``username`` is treated as a hint when it matches a source
        name in the chain — that source is tried FIRST regardless of
        chain order. Anything else (e.g. a real Soulseek peer name)
        routes through the chain in declared order.
        """
        # Promote a matching source-name hint to the head of the chain.
        ordered_chain = list(source_chain)
        if username and username in ordered_chain:
            ordered_chain.remove(username)
            ordered_chain.insert(0, username)

        for source_name in ordered_chain:
            plugin = self._plugins.get(source_name)
            if plugin is None:
                continue
            if hasattr(plugin, 'is_configured') and not plugin.is_configured():
                continue
            try:
                download_id = await plugin.download(username, filename, file_size)
                if download_id is not None:
                    return download_id
                logger.info(f"{source_name} declined download — trying next in chain")
            except Exception as e:
                logger.warning(f"{source_name} download raised — trying next in chain: {e}")

        logger.warning(
            "Hybrid download: every source in chain (%s) refused %r",
            ', '.join(ordered_chain), filename,
        )
        return None
