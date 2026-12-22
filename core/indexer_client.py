"""Every indexer manager behind one client: Prowlarr, Jackett, or both (#2860).

The searches (music torrents and usenet, video, audiobooks, games) were all
written against ``ProwlarrClient``. ``IndexerClient`` IS one, with Jackett's
indexers folded in when Jackett is set up:

- the indexer list is Prowlarr's plus Jackett's (Jackett's ids are numbers at
  or above ``JACKETT_ID_BASE``, see core/jackett_client.py);
- a search naming ids sends each to the manager that owns it; a search naming
  none asks both;
- one manager failing doesn't sink the other's results. both failing raises,
  as a Prowlarr failure always did.

With Jackett not set up every method is exactly ProwlarrClient's, so a
Prowlarr-only install behaves byte for byte as before. Everything built on
the indexer list and ``_search_sync`` in the base class (per-indexer fan-out,
backoff, names, priorities, the protocol allowlist) picks Jackett up for free.

The Prowlarr settings card (its connection test, the indexer priority it
writes INTO Prowlarr) still talks to Prowlarr itself through ProwlarrClient.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, List, Optional, Sequence

from core.jackett_client import JackettClient, is_jackett_id
from core.prowlarr_client import (
    ProwlarrClient,
    ProwlarrIndexer,
    ProwlarrSearchError,
    ProwlarrSearchResult,
)
from utils.logging_config import get_logger

logger = get_logger("indexer_client")


class IndexerClient(ProwlarrClient):

    def _load_config(self) -> None:
        super()._load_config()
        self._jackett = JackettClient()

    def reload_settings(self) -> None:
        super().reload_settings()
        self._jackett.reload_settings()

    def _prowlarr_configured(self) -> bool:
        return ProwlarrClient.is_configured(self)

    def _jackett_configured(self) -> bool:
        return self._jackett.is_configured()

    def is_configured(self) -> bool:
        return self._prowlarr_configured() or self._jackett_configured()

    def _api_get(self, path: str, params=None, timeout: Optional[int] = None,
                 raise_on_error: bool = False) -> Optional[Any]:
        # the base checks is_configured(), which here is true with only jackett
        # set up: prowlarr calls would then go to an empty url
        if not self._prowlarr_configured():
            if raise_on_error:
                raise ProwlarrSearchError("Prowlarr is not configured")
            return None
        return super()._api_get(path, params=params, timeout=timeout,
                                raise_on_error=raise_on_error)

    def _check_connection_sync(self) -> bool:
        ok = self._prowlarr_configured() and super()._check_connection_sync()
        return bool(ok or (self._jackett_configured() and self._jackett.check_connection_sync()))

    def _get_indexers_sync(self) -> List[ProwlarrIndexer]:
        out: List[ProwlarrIndexer] = []
        if self._prowlarr_configured():
            out.extend(super()._get_indexers_sync())
        if self._jackett_configured():
            try:
                out.extend(self._jackett.get_indexers_sync())
            except ProwlarrSearchError as exc:
                logger.info("Jackett indexer list unavailable: %s", exc)
        return out

    def set_indexer_priority(self, indexer_id: int, priority: Any) -> int:
        if is_jackett_id(indexer_id):
            value = self._jackett.set_priority(indexer_id, priority)
            import core.prowlarr_client as P
            with P._INDEXER_PRIORITY_LOCK:
                P._INDEXER_PRIORITY_CACHE = None   # the next search reads the new order
            return value
        return super().set_indexer_priority(indexer_id, priority)

    def _search_sync(
        self,
        query: str,
        categories: List[int],
        indexer_ids: List[int],
        limit: int,
        search_type: str = "search",
        extra_params: Optional[Sequence[tuple]] = None,
        timeout: Optional[int] = None,
        max_wait_seconds: Optional[float] = None,
        throttle: bool = True,
    ) -> List[ProwlarrSearchResult]:
        if not self._jackett_configured():
            return super()._search_sync(query, categories, indexer_ids, limit, search_type,
                                        extra_params, timeout, max_wait_seconds, throttle)
        ids = [int(i) for i in indexer_ids or []]
        jackett_ids = [i for i in ids if is_jackett_id(i)]
        prowlarr_ids = [i for i in ids if not is_jackett_id(i)]
        ask_prowlarr = self._prowlarr_configured() and (not ids or bool(prowlarr_ids))
        # an allowlist naming only prowlarr ids with prowlarr not set up any
        # more would ask nobody: jackett's every indexer, never a silent nothing
        ask_jackett = not ids or bool(jackett_ids) or not ask_prowlarr

        # one slot from the shared indexer budget for the whole search, the
        # rule search_each_indexer follows: both halves then go unthrottled
        if throttle:
            from core.prowlarr_throttle import wait_for_slot
            if not wait_for_slot(max_wait_seconds=max_wait_seconds):
                raise ProwlarrSearchError(
                    "Prowlarr searches are rate limited right now — try again shortly")

        def _prowlarr() -> List[ProwlarrSearchResult]:
            return ProwlarrClient._search_sync(self, query, categories, prowlarr_ids, limit,
                                               search_type, extra_params, timeout,
                                               max_wait_seconds, False)

        def _jackett() -> List[ProwlarrSearchResult]:
            slugs = self._jackett.slugs_for(jackett_ids) if jackett_ids else []
            if jackett_ids and not slugs:
                return []   # numbers jackett no longer lists: nothing to ask, not 'all'
            return self._jackett.search_sync(query, categories, slugs, limit, search_type,
                                             extra_params, timeout)

        jobs = ([("Prowlarr", _prowlarr)] if ask_prowlarr else []) + \
               ([("Jackett", _jackett)] if ask_jackett else [])
        if len(jobs) == 1:
            return jobs[0][1]()
        results: List[ProwlarrSearchResult] = []
        errors: List[str] = []
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="indexer-search") as pool:
            futures = [(name, pool.submit(fn)) for name, fn in jobs]
            for name, fut in futures:
                try:
                    results.extend(fut.result())
                except Exception as exc:  # noqa: BLE001 - one manager down keeps the other
                    errors.append(f"{name}: {exc}")
                    logger.warning("%s search failed, keeping the other's results: %s", name, exc)
        if errors and len(errors) == len(jobs):
            raise ProwlarrSearchError("; ".join(errors))
        return results


def get_indexer_client() -> IndexerClient:
    return IndexerClient()
