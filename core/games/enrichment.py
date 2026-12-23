"""Catalog enrichment: layer-2 metadata + art for catalog games (P1a).

Ties the P1a pieces together (docs/design-games.md §3, §11 P1): for
one catalog game, match IGDB metadata by its cleaned DAT name, fetch
art ScreenScraper-first by the rom's layer-1 hashes (libretro packs
and the IGDB cover as fallbacks), cache the art files locally, and
record everything in the games DB — including failures, with reasons.
A game ends an attempt in exactly one state:

- ``enriched`` — metadata matched and/or at least one art kind landed;
- ``no_match`` — every configured source answered and had nothing;
- ``failed``   — nothing landed and at least one source errored.

Errors from one source never abort the others, and a failed attempt
never clobbers an earlier good metadata record (the DB write only
touches the fields the attempt actually produced).
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from core.games import libretro
from core.games.artcache import ArtFetchError, GamesArtCache
from core.games.errors import GamesClientError, redact
from core.games.field_state import (
    ART_PREFIX,
    art_locked,
    art_rank,
    mark_tried,
    read_priority,
    tried_recently,
)
from core.games.igdb import IGDBClient
from core.games.screenscraper import ScreenScraperClient
from core.games.settings import GamesSettings
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_enrichment")

STATE_ENRICHED = "enriched"
STATE_NO_MATCH = "no_match"
STATE_FAILED = "failed"

_PAREN_RE = re.compile(r"\s*\([^)]*\)")
_BRACKET_RE = re.compile(r"\s*\[[^\]]*\]")

# Art kinds the fallback chain fills, in the order the plan stacks the
# sources: ScreenScraper primary, libretro packs behind it, IGDB cover
# last (boxart only).
_FALLBACK_KINDS = ("boxart", "screenshot", "title_screen")

# lost pictures fetched again at once; a page of covers asks for sixty
ART_FETCHES = 6

# the metadata fields a gaps-only run asks IGDB for (#2778)
GAP_FIELDS = ("summary", "genres", "release_date", "developer", "publisher")

# Art source priority for re-runs: a later attempt only REPLACES a kind's
# record with a better source, never downgrades it (field_state.art_rank:
# a hand pick, then the saved gamelist / RomM / online order, and inside
# online screenscraper > libretro > igdb cover).


def clean_title(dat_name: str) -> str:
    """The searchable title inside a DAT name.

    DAT names carry their region/revision/flags as parenthesised and
    bracketed groups (``Beta Saga (Europe) (Rev 1)``); IGDB knows the
    game as just ``Beta Saga``. Groups are dropped, whitespace tidied.
    """
    title = _BRACKET_RE.sub("", _PAREN_RE.sub("", dat_name))
    return re.sub(r"\s+", " ", title).strip()


_ARTICLE_RE = re.compile(r"^(?P<head>.+?), (?P<art>The|A|An)(?P<tail>(?: - .*)?)$", re.IGNORECASE)


def title_variants(dat_name: str) -> list[str]:
    """Every title IGDB might know a DAT game by, best first.

    DAT names file articles at the end (``Sims 2, The``, ``Legend of
    Zelda, The - Ocarina of Time``) and use `` - `` where the box has a
    colon. The cleaned title comes first; the article put back in front,
    then the colon form, follow only when they differ.
    """
    title = clean_title(dat_name)
    out = [title]
    m = _ARTICLE_RE.match(title)
    if m:
        out.append(f"{m.group('art')} {m.group('head')}{m.group('tail')}")
    if " - " in out[-1]:
        out.append(out[-1].replace(" - ", ": ", 1))
    return list(dict.fromkeys(out))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class GamesEnrichment:
    """Enrichment over one games DB, with injectable clients for tests."""

    def __init__(
        self,
        db: GamesDatabase,
        settings: GamesSettings | None = None,
        *,
        igdb: IGDBClient | None = None,
        screenscraper: ScreenScraperClient | None = None,
        art_cache: GamesArtCache | None = None,
        art_cache_dir: str | Path | None = None,
        http=None,
    ):
        self.db = db
        self.settings = settings or GamesSettings(db)
        self._http = http
        self._igdb_injected = igdb
        self._screenscraper_injected = screenscraper
        self._igdb: IGDBClient | None = None
        self._screenscraper: ScreenScraperClient | None = None
        self._clients_key: tuple | None = None
        self._art_cache = art_cache or GamesArtCache(art_cache_dir, http=http)
        self._art_fetches = threading.BoundedSemaphore(ART_FETCHES)
        self._no_art_until: dict[str, float] = {}

    # ── clients (credentials read at call time) ─────────────────────
    def _refresh_clients(self) -> None:
        """(Re)build the metadata clients from the CURRENT settings.

        Credentials are read at call time, never snapshotted for the
        process's life: credentials saved into Settings after this
        service was built take effect on the next attempt in the same
        process (the P1b setup flow depends on it — no restart). The
        rebuild happens only when the credential set actually changed,
        so an unchanged run keeps the IGDB client's cached OAuth
        token. Clients injected at construction are always used as-is.
        """
        if self._igdb_injected is not None and self._screenscraper_injected is not None:
            self._igdb = self._igdb_injected
            self._screenscraper = self._screenscraper_injected
            return
        key = (
            self.settings.igdb_client_id,
            self.settings.igdb_client_secret,
            self.settings.screenscraper_user,
            self.settings.screenscraper_password,
            self.settings.screenscraper_dev_id,
            self.settings.screenscraper_dev_password,
        )
        if key != self._clients_key:
            self._clients_key = key
            self._igdb = self._igdb_injected or IGDBClient(key[0], key[1], http=self._http)
            self._screenscraper = self._screenscraper_injected or ScreenScraperClient(
                key[2], key[3], dev_id=key[4], dev_password=key[5], http=self._http
            )

    @property
    def igdb_client(self) -> IGDBClient:
        """Current IGDB client (rebuilt automatically if settings changed)."""
        self._refresh_clients()
        assert self._igdb is not None
        return self._igdb

    # ── a picture ───────────────────────────────────────────────────────
    def art_file(self, key: str) -> Path | None:
        """the picture with this key, off the disk. one that's gone is fetched
        again from where it came from: covers were kept in the app folder,
        which a docker update starts without, and a backup put back on a new
        server names pictures it doesn't hold. they stayed blank for good"""
        found = self._art_cache.existing(key)
        if found is not None or self._not_yet(key):
            return found
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT source, source_url FROM game_art WHERE local_path LIKE ? LIMIT 1", (f"%{key}.%",)
            ).fetchone()
        url = str(row["source_url"] or "") if row else ""
        if not url.startswith(("http://", "https://")) or self._art_cache.key_for_url(url) != key:
            self._ask_again_in(3600, key)
            return None
        host = urlsplit(url).netloc
        with self._art_fetches:
            if self._not_yet(host):
                return None
            try:
                # a RomM server is only ever asked itself, never where it points
                found = self._art_cache.fetch(url, follow_redirects=row["source"] != "romm")
            except ArtFetchError as error:
                logger.warning("a game picture that's gone couldn't be fetched again: %s", redact(str(error)))
                self._ask_again_in(60, host)  # down, or enough for now: sixty covers don't each wait for it
                self._ask_again_in(600, key)
                return None
        if found is None:
            self._ask_again_in(3600, key)
        return found

    def _not_yet(self, what: str) -> bool:
        return self._no_art_until.get(what, 0) > time.monotonic()

    def _ask_again_in(self, seconds: float, what: str) -> None:
        if len(self._no_art_until) > 5000:
            self._no_art_until.clear()
        self._no_art_until[what] = time.monotonic() + seconds

    # ── one game ────────────────────────────────────────────────────────
    def enrich_game(self, game_id: int, *, only_missing: bool = False, retry: bool = False) -> dict:
        """Run one enrichment attempt for a catalog game.

        Returns ``{"game_id", "state", "metadata", "art", "errors",
        "notes"}`` and persists the outcome (see the module docstring
        for the state rules).

        ``only_missing`` (#2778) asks the online sources only for what the
        record lacks: IGDB when a metadata field is empty, the art chain
        for the art kinds that aren't there, and nothing at all for a
        complete record. Values already there are never replaced. A field
        or art kind the sources were asked for and had nothing for is not
        asked again for ``field_state.RETRY_DAYS`` unless ``retry``.
        """
        game = self.db.get_game(game_id)
        if game is None:
            raise ValueError(f"no catalog game with id {game_id}")
        errors: list[str] = []
        notes: list[str] = []
        need_fields, need_kinds = (None, None)
        if only_missing:
            need_fields, need_kinds = self.gaps(game_id, retry=retry)
            if not need_fields and not need_kinds:
                return {
                    "game_id": game_id, "state": "complete", "metadata": False, "art": {},
                    "errors": [], "notes": ["complete: no online request"],
                }
        self._refresh_clients()
        metadata = (
            self._match_metadata(game, errors, notes)
            if need_fields is None or need_fields
            else None
        )
        art = self._resolve_art(game, metadata, errors, notes, kinds=need_kinds)
        if metadata is not None or art:
            state = STATE_ENRICHED
        elif errors:
            state = STATE_FAILED
        else:
            state = STATE_NO_MATCH
        # Belt and braces on top of the clients' own scrubbing: nothing
        # persisted or returned from here may carry a credential, even
        # if a future client builds an error string carelessly.
        safe_errors = [redact(error) for error in errors]
        fields: dict = {
            "enrichment_state": state,
            "enrichment_error": "; ".join(safe_errors) if safe_errors else None,
        }
        if state == STATE_ENRICHED:
            # enriched_at marks when the game last actually gained
            # metadata or art — a failed/no-match attempt must not
            # restamp it.
            fields["enriched_at"] = _utc_now()
        if metadata is not None:
            fields.update(metadata)
        if only_missing and state != STATE_ENRICHED:
            # a gaps-only miss leaves the record as it was: what a collection
            # or an earlier match brought still stands
            prior = (self.db.get_metadata(game_id) or {}).get("enrichment_state")
            if prior == STATE_ENRICHED:
                fields = {}
        if fields:
            self.db.upsert_metadata(game_id, fields, source="igdb", replace=not only_missing)
        if only_missing and not errors:
            # what was asked for and is still empty: the sources had nothing.
            # remember it, so the next gaps run doesn't spend a request (and
            # ScreenScraper's daily quota) on it again
            still_fields, still_kinds = self.gaps(game_id, retry=True)
            asked = []
            if self._igdb is not None and self._igdb.enabled:
                asked += [f for f in still_fields if f in (need_fields or [])]
            asked += [ART_PREFIX + k for k in still_kinds if k in (need_kinds or [])]
            if asked:
                with self.db.connect() as conn:
                    mark_tried(conn, game_id, asked)
                    conn.commit()
        logger.info(
            "Enriched game %s (%s): state=%s art=%s errors=%d",
            game_id, game["name"], state, sorted(art), len(safe_errors),
        )
        return {
            "game_id": game_id,
            "state": state,
            "metadata": metadata is not None,
            "art": art,
            "errors": safe_errors,
            "notes": notes,
        }

    def _match_metadata(self, game: dict, errors: list, notes: list) -> dict | None:
        """The IGDB record for a game, shaped for game_metadata."""
        assert self._igdb is not None  # set by _refresh_clients
        if not self._igdb.enabled:
            notes.append("igdb: credentials not configured")
            return None
        titles = title_variants(game["name"])
        title = titles[0]
        match = None
        try:
            for candidate in titles:
                match = self._igdb.match_game(candidate, system=game["system"])
                if match is not None:
                    break
        except GamesClientError as error:
            errors.append(f"igdb: {error}")
            return None
        if match is None:
            notes.append(f"igdb: no exact/slug match for {title!r}")
            return None
        return {
            "igdb_id": match["igdb_id"],
            "name": match["name"],
            "slug": match["slug"],
            "summary": match["summary"],
            "genres": json.dumps(match["genres"]),
            "release_date": match["release_date"],
            "developer": match["developer"],
            "publisher": match["publisher"],
            "rating": match["rating"],
            "age_rating": match.get("age_rating"),
            "max_players_offline": match["max_players_offline"],
            "max_players_online": match["max_players_online"],
            "coop": int(bool(match["coop"])),
            "splitscreen": int(bool(match["splitscreen"])),
            "cover_url": match["cover_url"],
        }

    def gaps(self, game_id: int, *, retry: bool = False) -> tuple[list[str], list[str]]:
        """(the metadata fields, the art kinds) a game is missing that the
        online sources can fill; without ``retry``, minus the ones they were
        asked for lately and had nothing"""
        meta = self.db.get_metadata(game_id) or {}
        have = {a["kind"] for a in self.db.list_art(game_id)}
        skip: set[str] = set()
        if not retry:
            with self.db.connect() as conn:
                skip = tried_recently(conn, game_id)
        fields = [f for f in GAP_FIELDS if meta.get(f) in (None, "", "[]") and f not in skip]
        kinds = [k for k in _FALLBACK_KINDS if k not in have and ART_PREFIX + k not in skip]
        return fields, kinds

    def _resolve_art(
        self, game: dict, metadata: dict | None, errors: list, notes: list,
        *, kinds: list[str] | None = None,
    ) -> dict:
        """Art kinds landed for a game: {kind: source}.

        ScreenScraper by hash first (name lookup behind it), then the
        libretro packs for the kinds still missing, then the IGDB cover
        as the last boxart resort.
        """
        game_id = game["id"]
        landed: dict[str, str] = {}
        if kinds is not None and not kinds:
            return landed
        wanted = tuple(kinds) if kinds is not None else _FALLBACK_KINDS
        roms = self.db.roms_for_game(game_id)
        rom = roms[0] if roms else None
        assert self._screenscraper is not None  # set by _refresh_clients
        if not self._screenscraper.enabled:
            notes.append("screenscraper: account not configured")
        elif not self._screenscraper.supports_system(game["system"]):
            # A system ScreenScraper has no mapping for is a capability
            # skip, not a source error: it contributes nothing and the
            # game can still end no_match on the other sources.
            notes.append(
                f"screenscraper: no system mapping for {game['system']}"
            )
        elif rom is not None:
            self._screenscraper_art(game, rom, landed, errors, notes, kinds=kinds)
        else:
            notes.append("screenscraper: game has no roms to hash")
        if rom is not None:
            for kind in wanted:
                if kind in landed:
                    continue
                for url in libretro.thumbnail_urls(game["system"], rom["name"], kind):
                    source = self._cache_art(game_id, kind, "libretro", url, errors, notes)
                    if source is not None:
                        landed[kind] = source
                        break
        # the IGDB cover: this attempt's match, else the one already on the
        # record (a request or download that knew the game by its IGDB id
        # carries it even when the DAT name never matches)
        cover_url = (metadata or {}).get("cover_url") or (
            (self.db.get_metadata(game_id) or {}).get("cover_url")
        )
        if "boxart" in wanted and "boxart" not in landed and cover_url:
            source = self._cache_art(
                game_id, "boxart", "igdb", cover_url, errors, notes
            )
            if source is not None:
                landed["boxart"] = source
        return landed

    def _screenscraper_art(
        self, game: dict, rom: dict, landed: dict, errors: list, notes: list,
        *, kinds: list[str] | None = None,
    ) -> None:
        try:
            hit = self._screenscraper.lookup_by_hash(
                game["system"],
                md5=rom["md5"],
                sha1=rom["sha1"],
                crc32=rom["crc32"],
                rom_name=rom["name"],
                rom_size=rom["size"],
                region=game["region"],
            )
            if hit is None:
                hit = self._screenscraper.lookup_by_name(
                    game["system"], rom["name"], region=game["region"]
                )
                if hit is not None:
                    notes.append("screenscraper: matched by name after a hash miss")
            if hit is None:
                notes.append("screenscraper: no game for this rom")
                return
            for kind, url in sorted(hit["art"].items()):
                if kinds is not None and kind not in kinds:
                    continue
                landed_source = self._cache_art(
                    game["id"], kind, "screenscraper", url, errors, notes
                )
                if landed_source is not None:
                    landed[kind] = landed_source
        except GamesClientError as error:
            errors.append(f"screenscraper: {error}")

    def _cache_art(
        self, game_id: int, kind: str, source: str, url: str,
        errors: list, notes: list,
    ) -> str | None:
        """Download one art URL into the cache and record it.

        Returns the source the kind is covered by after this call —
        which may be an EXISTING higher-priority source: a re-run
        never replaces a kind's record with a lower-priority source
        (screenscraper > libretro > igdb cover), it only fills missing
        kinds or upgrades. None means the download missed or failed.
        """
        try:
            path = self._art_cache.fetch(url)
        except ArtFetchError as error:
            errors.append(f"art {kind} from {source}: {error}")
            return None
        if path is None:
            return None
        existing = self.db.art_for(game_id, kind)
        if existing is not None and (
            art_rank(existing["source"], self._priority()) <= art_rank(source, self._priority())
        ):
            # an equal-or-better source already covers the kind: a file a
            # collection brought (gamelist, RomM) ranks above every online
            # scraper by default (#2778)
            notes.append(
                f"art {kind}: kept {existing['source']} over {source}"
            )
            return str(existing["source"])
        with self.db.connect() as conn:
            if art_locked(conn, game_id, kind):
                notes.append(f"art {kind}: locked")
                return str(existing["source"]) if existing else None
        self.db.record_art(game_id, kind, source, url, str(path))
        return source

    def _priority(self) -> tuple[str, ...]:
        with self.db.connect() as conn:
            return read_priority(conn)

    # ── whole catalog ───────────────────────────────────────────────────
    def enrich_catalog(
        self, system: str | None = None, *, force: bool = False,
        only_missing: bool = False, game_ids: list[int] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict:
        """Attempt every catalog game (one system's, or all).

        Games already enriched are skipped unless ``force`` — a bulk
        run is the auto-scrape automation's shape, and it should only
        pay for what is genuinely new.
        """
        system_id = None
        if system is not None:
            system_id = self.db.system_id_for_code(system)
            if system_id is None:
                raise ValueError(f"no catalog ingested for system {system!r}")
        summary = {"attempted": 0, STATE_ENRICHED: 0, STATE_NO_MATCH: 0, STATE_FAILED: 0}
        if only_missing:
            summary["complete"] = 0
        if game_ids is not None:
            games = [{"id": int(g), "enrichment_state": None} for g in game_ids]
        else:
            games = self.db.list_games(system_id)
        for game in games:
            if should_stop is not None and should_stop():
                break
            if not force and not only_missing and game["enrichment_state"] == STATE_ENRICHED:
                continue
            summary["attempted"] += 1
            try:
                result = self.enrich_game(game["id"], only_missing=only_missing)
            except Exception as error:
                # One game's outright failure (a bug, a DB hiccup) is
                # recorded as THAT game's failed state — it never
                # aborts the rest of the run.
                logger.exception("Enrichment of game %s failed outright", game["id"])
                try:
                    self.db.upsert_metadata(game["id"], {
                        "enrichment_state": STATE_FAILED,
                        "enrichment_error": redact(
                            f"enrichment attempt failed: {error}"
                        ),
                    })
                except Exception:
                    logger.exception(
                        "Could not record the failed state for game %s", game["id"]
                    )
                summary[STATE_FAILED] += 1
                continue
            summary[result["state"]] = summary.get(result["state"], 0) + 1
        logger.info("Catalog enrichment run: %s", summary)
        return summary
