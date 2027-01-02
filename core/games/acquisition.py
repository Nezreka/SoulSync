"""Games P2 acquisition pipeline — wishlist, grab, verify, retry, seeding.

Implements docs/design-games.md §5 + §11 P2:

1. Wishlist entry (game + system + region preference + monitored + upgrade
   policy) triggers Prowlarr (torrent/usenet) and Soulseek (slskd) searches.
2. Cartridge systems support full-set grabs with selective extraction of only
   wanted titles (``core/games/set_extract.py``) and seeding-rule cleanup.
   Disc systems (PS1/PS2/GameCube/...) use single-title search only.
3. **Every acquired file is hash-verified against the DAT before filing.**
   A failed hash is a failed download: never filed as verified, automatically
   retried from the next candidate/source, and truthfully marked ``not_found``
   when all candidates are exhausted.
4. Verified files are organized via ``$``-templates into per-system library
   folders (``core/games/organization.py``).
5. Upgrades: verified dump over a loose/unverified one, and CHD over ISO
   when preferred.
"""

from __future__ import annotations

import asyncio
import errno
import glob
import json
import re
import threading
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests

from core.downloads import seed_rules
from core.games import acq_guard as guard
from core.games.cue_sheets import STATUS_SHEET, place
from core.games.cue_sheets import attach as attach_sheets
from core.games.hashing import KEPT_CONTAINERS, hash_download_candidate, keep_7z_open, read_chd_header
from core.games.importer import ImportReport, file_sheet
from core.games import events as game_events
from core.games import stall
from core.games.organization import file_verified_rom
from core.games.scanner import STATUS_VERIFIED, ScanResult, _identify_candidate
from core.games.search import GameSearchCandidate, search_all_sources
from core.games.set_extract import clear_downloaded_set_path, extract_wanted_from_set
from core.games.settings import GamesSettings, parse_region_list
from core.games.systems import (
    UPGRADEABLE_DISC_EXTS,
    allows_set_extraction,
    canonical_system_code,
    is_disc_system,
    is_system_excluded,
    valid_extensions_for,
)
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_acquisition")

VALID_UPGRADE_POLICIES = ("verified_and_chd", "verified_only", "none")
MAX_GRAB_ATTEMPTS_PER_SEARCH = 3

_CLIENT_FAILED_STATES = frozenset({"error", "failed"})
_CLIENT_COMPLETE_STATES = frozenset({"seeding", "completed", "complete", "succeeded", "finished"})


# downloads this process is verifying right now: one in that state that
# isn't here was cut off by a restart
_VERIFYING_HERE: set[int] = set()
_VERIFYING_LOCK = threading.Lock()
# finished downloads are checked and filed here, one at a time
_VERIFY_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="games-verify")
# one wishlist run at a time: the hourly automation and "Search all" ran
# side by side and searched every wish twice
_WISHLIST_RUN_LOCK = threading.Lock()
# a wish's fail-and-retry is one step at a time: two failures of one wish
# landing together each started the next download (two chains, then more)
_WISH_LOCKS: dict[int, threading.Lock] = {}
_WISH_LOCKS_GUARD = threading.Lock()


def _wish_lock(wishlist_id: int | None) -> threading.Lock:
    if wishlist_id is None:
        return threading.Lock()
    with _WISH_LOCKS_GUARD:
        return _WISH_LOCKS.setdefault(int(wishlist_id), threading.Lock())


def _interrupted(dl: dict, grace_s: float = 120.0) -> bool:
    """an extracting / verifying download nothing here is working on, left
    long enough that a verify that just began in another thread is excluded"""
    stamp = dl.get("updated_at") or dl.get("created_at")
    if not stamp:
        return True
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - when).total_seconds() > grace_s


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_async(coro):
    return asyncio.run(coro)


def _load_json_list(raw: str | None) -> list:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def _ext_lower(path_str: str | None) -> str:
    if not path_str:
        return ""
    return Path(str(path_str)).suffix.lower()


# ── Default client dispatchers (reusing SoulSync shared clients) ─────────────
def default_torrent_grabber(candidate: GameSearchCandidate) -> dict[str, Any]:
    from core.settings import config_manager
    from core.torrent_clients import get_active_adapter
    from core.torrent_clients.base import AdoptedRef, ReleaseRejected, add_torrent_smart

    adapter = get_active_adapter()
    if adapter is None or not adapter.is_configured():
        return {"ok": False, "error": "No torrent client configured"}
    category = str(config_manager.get("torrent_client.category", "") or "soulsync")
    url = candidate.download_url or candidate.magnet_url
    if not url:
        return {"ok": False, "error": "Torrent candidate has no URL or magnet"}
    try:
        ref = _run_async(
            add_torrent_smart(
                adapter,
                url,
                category=category,
                fallback_magnet=candidate.magnet_url,
                # a torrent the client already has (added by hand, or by the
                # music or video side) is tracked, never added again: it's
                # marked adopted, so a give-up never deletes its files
                adopt_existing=True,
            )
        )
    except ReleaseRejected as exc:
        return {"ok": False, "error": exc.reason}
    except Exception as exc:
        return {"ok": False, "error": f"Torrent client error: {exc}"}
    if not ref:
        return {"ok": False, "error": "Torrent client did not accept release"}
    return {
        "ok": True,
        "client_ref": str(ref),
        "client_id": "default",
        "adopted": isinstance(ref, AdoptedRef),
    }


def default_shared_ref_check(ref: str) -> bool:
    """is this torrent also a video download, or a music grab: then its data
    is never deleted from the games side. an error counts as yes: keeping
    files is always the safe side"""
    key = str(ref or "").strip().lower()
    if not key:
        return False
    try:
        from database.video_database import VideoDatabase

        conn = VideoDatabase().connect()
        try:
            if conn.execute("SELECT 1 FROM video_downloads WHERE lower(client_ref) = ? LIMIT 1",
                            (key,)).fetchone():
                return True
        finally:
            conn.close()
        from database.music_database import get_database

        mconn = get_database()._get_connection()
        try:
            return mconn.execute("SELECT 1 FROM torrent_seed_grabs WHERE lower(torrent_hash) = ? LIMIT 1",
                                 (key,)).fetchone() is not None
        finally:
            mconn.close()
    except Exception:  # noqa: BLE001
        logger.debug("shared torrent check failed for %s", key, exc_info=True)
        return True


def default_usenet_grabber(candidate: GameSearchCandidate) -> dict[str, Any]:
    from core.settings import config_manager
    from core.usenet_clients import get_active_adapter

    adapter = get_active_adapter()
    if adapter is None or not adapter.is_configured():
        return {"ok": False, "error": "No usenet client configured"}
    category = str(config_manager.get("usenet_client.category", "") or "soulsync")
    if not candidate.download_url:
        return {"ok": False, "error": "Usenet candidate has no NZB URL"}
    try:
        ref = _run_async(adapter.add_nzb(candidate.download_url, category=category))
    except Exception as exc:
        return {"ok": False, "error": f"Usenet client error: {exc}"}
    if not ref:
        return {"ok": False, "error": "Usenet client did not accept NZB"}
    return {"ok": True, "client_ref": str(ref), "client_id": "default"}


def default_soulseek_grabber(candidate: GameSearchCandidate) -> dict[str, Any]:
    from core.settings import config_manager
    from core.slskd_transfer import acknowledged_transfer_id

    base = str(config_manager.get("soulseek.slskd_url", "") or "").rstrip("/")
    key = config_manager.get("soulseek.api_key", "") or ""
    if not base:
        return {"ok": False, "error": "Soulseek (slskd) is not configured"}
    if not candidate.username or not candidate.filename:
        return {"ok": False, "error": "Soulseek candidate missing username or filename"}
    headers = {"X-API-Key": key} if key else {}
    try:
        resp = requests.post(
            f"{base}/api/v0/transfers/downloads/{quote(candidate.username, safe='')}",
            json=[{"filename": candidate.filename, "size": int(candidate.size_bytes or 0)}],
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json() if (resp.text or "").strip() else {}
        if not acknowledged_transfer_id(body, candidate.username, candidate.filename):
            return {"ok": False, "error": "slskd did not confirm the download enqueue"}
    except Exception as exc:
        return {"ok": False, "error": f"Soulseek error: {exc}"}
    return {
        "ok": True,
        "client_ref": f"{candidate.username}:{candidate.filename}",
        "client_id": "slskd",
    }


def default_torrent_status(ref: str, client_id: str | None = None):
    from core.torrent_clients import get_adapter_for_client

    adapter = get_adapter_for_client(client_id)
    if adapter is None or not adapter.is_configured():
        return None
    try:
        return _run_async(adapter.get_status(ref))
    except Exception as exc:
        logger.debug("Torrent status lookup failed for %s: %s", ref, exc)
        return None


def default_torrent_remover(ref: str, *, delete_files: bool, client_id: str | None = None) -> bool:
    from core.torrent_clients import get_adapter_for_client

    adapter = get_adapter_for_client(client_id)
    if adapter is None or not adapter.is_configured():
        return False
    try:
        return bool(_run_async(adapter.remove(ref, delete_files=delete_files)))
    except Exception as exc:
        logger.warning("Torrent remove failed for %s: %s", ref, exc)
        return False


def default_usenet_status(ref: str, client_id: str | None = None):
    from core.usenet_clients import get_adapter_for_client

    adapter = get_adapter_for_client(client_id)
    if adapter is None or not adapter.is_configured():
        return None
    try:
        return _run_async(adapter.get_status(ref))
    except Exception as exc:
        logger.debug("Usenet status lookup failed for %s: %s", ref, exc)
        return None


def default_soulseek_list() -> list[dict[str, Any]] | None:
    from core.settings import config_manager

    base = str(config_manager.get("soulseek.slskd_url", "") or "").rstrip("/")
    key = config_manager.get("soulseek.api_key", "") or ""
    if not base:
        return []
    headers = {"X-API-Key": key} if key else {}
    try:
        resp = requests.get(f"{base}/api/v0/transfers/downloads", headers=headers, timeout=20)
        if not resp.ok:
            return None
        data = resp.json()
    except Exception as exc:
        logger.debug("slskd transfer list failed: %s", exc)
        return None
    out: list[dict[str, Any]] = []
    for user in data if isinstance(data, list) else []:
        if not isinstance(user, dict):
            continue
        uname = str(user.get("username") or "")
        for directory in user.get("directories") or []:
            for f in directory.get("files") or []:
                out.append({
                    "id": str(f.get("id") or ""),
                    "username": uname,
                    "filename": str(f.get("filename") or ""),
                    "state": str(f.get("state") or ""),
                    "size": int(f.get("size", 0) or 0),
                    "transferred": int(f.get("bytesTransferred", 0) or 0),
                    "speed": int(f.get("averageSpeed", 0) or 0),
                    # when it was asked for: an old transfer of the same file
                    # (rejected an hour ago) isn't this download's
                    "requested_at": str(f.get("requestedAt") or f.get("enqueuedAt") or ""),
                })
    return out


def default_soulseek_canceller(username: str, filename: str) -> bool:
    """stop one slskd transfer (and drop it from slskd's list); True when slskd
    took it. a cancelled or stalled games download must not keep pulling"""
    from core.settings import config_manager

    base = str(config_manager.get("soulseek.slskd_url", "") or "").rstrip("/")
    key = config_manager.get("soulseek.api_key", "") or ""
    if not base:
        return False
    for t in default_soulseek_list() or []:
        if t["username"].lower() == str(username or "").lower() and t["filename"] == filename and t.get("id"):
            headers = {"X-API-Key": key} if key else {}
            try:
                resp = requests.delete(
                    f"{base}/api/v0/transfers/downloads/{t['username']}/{t['id']}",
                    params={"remove": "true"}, headers=headers, timeout=20,
                )
                return resp.ok
            except Exception as exc:
                logger.debug("slskd cancel failed: %s", exc)
                return False
    return False


def default_path_resolver(reported_path: str | None, source: str, client_id: str | None = None) -> Path | None:
    if not reported_path:
        return None
    if source in ("torrent", "usenet"):
        try:
            from core.downloads.routing import resolve_completed_path_for_client

            resolved = resolve_completed_path_for_client(reported_path, source, client_id)
            if resolved:
                return Path(resolved)
        except Exception as exc:
            logger.debug("Client path resolver fallback for %s: %s", reported_path, exc)
    return Path(reported_path)


def _parse_ts(raw: str | None) -> datetime | None:
    """an ISO stamp or SQLite's CURRENT_TIMESTAMP, as UTC"""
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _due_for_search(item: dict, now: datetime) -> bool:
    """a not-found wish is searched again once its wait is over: an hour in its
    first day, 6 hours in its first week, a day after that. searches in a row
    that found nothing double it past that (acq_guard.miss_delay_hours: 2h,
    4h ... a week), like video's wishlist backoff"""
    last = _parse_ts(item.get("last_searched_at"))
    if last is None:
        return True
    added = _parse_ts(item.get("added_at")) or last
    age = now - added
    if age < timedelta(days=1):
        wait = timedelta(hours=1)
    elif age < timedelta(days=7):
        wait = timedelta(hours=6)
    else:
        wait = timedelta(hours=24)
    wait = max(wait, timedelta(hours=guard.miss_delay_hours(item.get("search_misses"))))
    # a few minutes' slack: the hourly run shouldn't miss by seconds
    return now - last >= wait - timedelta(minutes=5)


# how long a download may make no progress before the next candidate is
# tried: core/games/stall.py (torrents by the games settings, Soulseek and
# usenet by its fixed rules), on a clock stored with the row
STALL_SOULSEEK_QUEUED_MIN = stall.SOULSEEK_QUEUED_MIN
STALL_SOULSEEK_MIN = stall.SOULSEEK_MIN
STALL_CLIENT_MIN = stall.USENET_MIN


_MOVED_ARTICLE_RE = re.compile(r"^(.*?), (the|a|an)\b(.*)$", re.IGNORECASE)


def _base_title_key(name: str | None) -> str:
    """Normalize a game title for IGDB-stub -> DAT-entry matching (strip region/rev tags).
    a DAT's moved article reads as the title: "Legend of Zelda, The" is
    "The Legend of Zelda" (NES Zelda was refused 9 times over it)"""
    raw = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(name or "")).strip()
    m = _MOVED_ARTICLE_RE.match(raw)
    if m:
        raw = f"{m.group(2)} {m.group(1)}{m.group(3)}"
    raw = re.sub(r"[\W_]+", " ", raw.casefold()).strip()
    return raw


def _same_title(found_name: str | None, target_key: str) -> bool:
    """is a verified dump the wanted title: the same base title, or the
    title after a compilation's " - " ("Final Fantasy Chronicles - Chrono
    Trigger" is how the US PS1 Chrono Trigger is catalogued)"""
    if not target_key:
        return False
    if _base_title_key(found_name) == target_key:
        return True
    bare = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(found_name or ""))
    if " - " in bare:
        return _base_title_key(bare.rsplit(" - ", 1)[1]) == target_key
    return False


# ── Acquisition orchestrator ────────────────────────────────────────────────
class GamesAcquisition:
    """Drives wishlist → search → grab → set extraction → DAT verify → file."""

    def __init__(
        self,
        db: GamesDatabase,
        settings: GamesSettings,
        *,
        prowlarr_searcher: Callable | None = None,
        soulseek_searcher: Callable | None = None,
        torrent_grabber: Callable[[GameSearchCandidate], dict[str, Any]] | None = None,
        usenet_grabber: Callable[[GameSearchCandidate], dict[str, Any]] | None = None,
        soulseek_grabber: Callable[[GameSearchCandidate], dict[str, Any]] | None = None,
        torrent_status_fn: Callable | None = None,
        torrent_remover: Callable | None = None,
        usenet_status_fn: Callable | None = None,
        soulseek_list_fn: Callable | None = None,
        soulseek_canceller: Callable[[str, str], bool] | None = None,
        path_resolver: Callable | None = None,
        slskd_download_dir: str | Path | None = None,
        ensure_dat_fn: Callable[[str], dict] | None = None,
        shared_ref_fn: Callable[[str], bool] | None = None,
    ):
        self.db = db
        self.settings = settings
        self._prowlarr_searcher = prowlarr_searcher
        self._soulseek_searcher = soulseek_searcher
        self._torrent_grabber = torrent_grabber or default_torrent_grabber
        self._usenet_grabber = usenet_grabber or default_usenet_grabber
        self._soulseek_grabber = soulseek_grabber or default_soulseek_grabber
        self._torrent_status_fn = torrent_status_fn or default_torrent_status
        self._torrent_remover = torrent_remover or default_torrent_remover
        self._usenet_status_fn = usenet_status_fn or default_usenet_status
        self._soulseek_list_fn = soulseek_list_fn or default_soulseek_list
        self._soulseek_cancel_fn = soulseek_canceller or default_soulseek_canceller
        # wall-clock epoch seconds: the stall clock is stored on the row
        # (core/games/stall.py), so a restart no longer starts it again
        self._clock: Callable[[], float] = time.time
        self._first_poll_at: float | None = None
        self._upgrade_grace_until: float | None = None
        self._give_up_times: list[float] = []   # when the last give-ups happened
        self._shared_ref_fn = shared_ref_fn
        self._swept_interrupted_jobs = False
        self._asked_again: dict[int, str] = {}   # held downloads you had checked again, and what held them
        self._verify_apart = False
        self._path_resolver = path_resolver or default_path_resolver
        self._slskd_download_dir = Path(slskd_download_dir) if slskd_download_dir else None
        self._ensure_dat_fn = ensure_dat_fn

    # ── Upgrade & region helpers ────────────────────────────────────────
    def upgrade_reason_for_game(
        self, game_id: int, *, upgrade_policy: str = "verified_and_chd"
    ) -> str | None:
        """Return why a game qualifies for an upgrade, or None.

        - ``loose_to_verified``: the game is not yet verified-owned and has
          one or more tracked loose/unverified copies.
        - ``iso_to_chd``: a verified-owned disc game currently filed as ISO /
          BIN+CUE while the user's format preference is CHD and the wishlist
          policy allows CHD upgrades.
        """
        if upgrade_policy == "none":
            return None
        game = self.db.get_game(game_id)
        if game is None:
            return None
        owned = self.db.game_is_owned(game_id)
        if not owned:
            if self.db.list_unverified_files(game_id):
                return "loose_to_verified"
            return None
        if (
            upgrade_policy == "verified_and_chd"
            and is_disc_system(game.get("system"))
            and self.settings.disc_format_preference == "chd"
        ):
            for row in self.db.owned_files_for_game(game_id):
                # a read-only collection's copy is left as it is (#2738)
                if _ext_lower(row.get("path")) in UPGRADEABLE_DISC_EXTS and not row.get("external"):
                    return "iso_to_chd"
        return None

    def _accept_unchecked_disc(
        self, scan_results: list[ScanResult], game_id: int, system_id: int
    ) -> list[ScanResult]:
        """Keep one unambiguous disc whose original bytes cannot be read."""
        discs = [r for r in scan_results if r.unchecked and r.container_hashes]
        if len(discs) != 1 or any(r.status != "unknown" for r in scan_results):
            return []
        res = discs[0]
        target = self.db.get_game(game_id) or {}
        key = _base_title_key(target.get("name"))
        if not key or target.get("system_id") != system_id:
            return []
        if res.path.suffix.lower() not in valid_extensions_for(target["system"], include_archives=False):
            return []
        stem = Path(res.path).stem
        if _base_title_key(stem) != key or "[" in stem or "{" in stem:
            return []

        def disc_of(name: str | None) -> int:
            m = re.search(r"\(disc\s*(\d+)", str(name or ""), re.IGNORECASE)
            return int(m.group(1)) if m else 0

        want_disc = int(target.get("disc_number") or 0) or disc_of(target.get("name"))
        if disc_of(stem) != want_disc and not (want_disc <= 1 and disc_of(stem) <= 1):
            return []
        # the DAT entry it's filed as: the wanted one when it has roms, else
        # (an IGDB stub) the catalog entry of the same title the name points at
        options = [target] if self.db.roms_for_game(game_id) else [
            g for g in self.db.search_games(target.get("name") or "", system_id=system_id, limit=50)
            if _base_title_key(g.get("name")) == key
            and max(disc_of(g.get("name")), 1) == max(want_disc, 1)
        ]
        if len(options) > 1:
            low = stem.casefold()
            named = [g for g in options if g.get("region") and str(g["region"]).split(",")[0].strip().casefold() in low]
            options = named
        if len(options) != 1:
            return []
        game = options[0]
        roms = self.db.roms_for_game(int(game["id"]))
        if not roms:
            return []
        # A catalog listing the container itself has a comparable hash.
        # The scanner already tried that hash, so a miss is definitive.
        if any(Path(r["name"]).suffix.lower() == res.path.suffix.lower() for r in roms):
            return []
        named_regions, named_tags = guard.name_tags(stem)
        regions, tags = guard.name_tags(game["name"])
        if named_regions and regions and not named_regions.intersection(regions):
            return []

        def edition(tags):
            return {t for t in tags if not re.fullmatch(r"disc\s*\d+", t)}

        if edition(named_tags) != edition(tags):
            return []
        if res.container_format == "chd":
            header = read_chd_header(res.path)
            if not header:
                return []
            # A DVD header exposes its raw ISO SHA1 even without chdman.
            # A conflicting digest rules out this game, agreement alone
            # doesn't verify the integrity of the compressed payload.
            expected = {r["sha1"].lower() for r in roms if r.get("sha1")}
            if not header.is_cd and header.raw_sha1 and expected and header.raw_sha1 not in expected:
                return []
        if self.db.owned_files_for_game(int(game["id"])):
            return []
        logger.info("download: %s kept unchecked as %r", res.path.name, game.get("name"))
        return [ScanResult(
            path=res.path,
            entry_name=res.entry_name,
            status=STATUS_VERIFIED,
            reason=res.reason,
            game_name=game.get("name"),
            rom_name=roms[0]["name"],
            game_id=int(game["id"]),
            rom_id=int(roms[0]["id"]),
            region=game.get("region"),
            revision=game.get("revision"),
            hashes=res.hashes,
            container_format=res.container_format,
            container_hashes=res.container_hashes,
            unchecked=True,
        )]

    def effective_region_preferences(self, wishlist_item: dict) -> list[str]:
        override = parse_region_list(wishlist_item.get("region_preference"))
        if override:
            return override
        return self.settings.region_preference_list

    # ── Wishlist CRUD ───────────────────────────────────────────────────
    def add_wishlist_item(
        self,
        game_id: int,
        *,
        region_preference: str | None = None,
        monitored: bool = True,
        upgrade_policy: str = "verified_and_chd",
    ) -> dict:
        game = self.db.get_game(game_id)
        if game is None:
            raise ValueError(f"no catalog game with id {game_id}")
        if is_system_excluded(game.get("system")):
            raise ValueError(f"system {game['system']!r} is excluded from Games acquisition")
        policy = upgrade_policy if upgrade_policy in VALID_UPGRADE_POLICIES else "verified_and_chd"
        owned = self.db.game_is_owned(game_id)
        upgrade = self.upgrade_reason_for_game(game_id, upgrade_policy=policy)
        if not monitored:
            initial_status = "paused"
        elif owned and not upgrade:
            initial_status = "fulfilled"
        else:
            initial_status = "wanted"
        item = self.db.add_wishlist_item(
            game_id,
            region_preference=(region_preference.strip() if region_preference else None),
            monitored=monitored,
            upgrade_policy=policy,
            status=initial_status,
        )
        return self._decorate_wishlist_item(item)

    def update_wishlist_item(self, wishlist_id: int, fields: dict) -> dict | None:
        existing = self.db.get_wishlist_item(wishlist_id)
        if existing is None:
            return None
        patch: dict[str, Any] = {}
        if "monitored" in fields:
            monitored = bool(fields["monitored"])
            patch["monitored"] = monitored
            if not monitored and existing["status"] in ("wanted", "not_found"):
                patch["status"] = "paused"
            elif monitored and existing["status"] == "paused":
                owned = self.db.game_is_owned(existing["game_id"])
                policy = fields.get("upgrade_policy", existing["upgrade_policy"])
                upgrade = self.upgrade_reason_for_game(existing["game_id"], upgrade_policy=policy)
                patch["status"] = "fulfilled" if (owned and not upgrade) else "wanted"
        if "region_preference" in fields:
            raw = fields["region_preference"]
            patch["region_preference"] = str(raw).strip() if raw else None
        if "upgrade_policy" in fields:
            val = str(fields["upgrade_policy"] or "").strip()
            if val in VALID_UPGRADE_POLICIES:
                patch["upgrade_policy"] = val
        updated = self.db.update_wishlist_item(wishlist_id, patch)
        return self._decorate_wishlist_item(updated) if updated else None

    def list_wishlist(
        self,
        *,
        system: str | None = None,
        status: str | None = None,
        monitored: bool | None = None,
    ) -> list[dict]:
        system_id = None
        if system:
            system_id = self.db.system_id_for_code(system)
            if system_id is None:
                return []
        rows = self.db.list_wishlist(system_id=system_id, status=status, monitored=monitored)
        facts = self.db.wishlist_facts()
        facts["regions"] = self.settings.region_preference_list
        return [self._decorate_wishlist_item(row, facts) for row in rows]

    def _decorate_wishlist_item(self, item: dict, facts: dict | None = None) -> dict:
        """``facts`` (GamesDatabase.wishlist_facts) when it's a whole list: one
        row's own questions, asked 300 times over, took the page seconds"""
        item = dict(item)
        gid = int(item["game_id"])
        if facts is None:
            facts = {**self.db.wishlist_facts(), "regions": self.settings.region_preference_list}
        # nothing filed and nothing loose: there's nothing to upgrade
        item["upgrade_reason"] = self.upgrade_reason_for_game(
            gid, upgrade_policy=item.get("upgrade_policy", "verified_and_chd")
        ) if item.get("owned") or gid in facts["loose"] else None
        item["effective_regions"] = parse_region_list(item.get("region_preference")) or list(facts["regions"])
        item["active_download"] = bool(facts["active"]) and any(
            int(d["id"]) in facts["active"] for d in self.db.disc_set_games(gid))
        item["boxart_path"] = facts["boxart"].get(gid)
        return item

    # ── Search & Grab ───────────────────────────────────────────────────
    def _dispatch_candidate(self, candidate: GameSearchCandidate) -> dict[str, Any]:
        if candidate.source == "torrent":
            return self._torrent_grabber(candidate)
        if candidate.source == "usenet":
            return self._usenet_grabber(candidate)
        if candidate.source == "soulseek":
            return self._soulseek_grabber(candidate)
        return {"ok": False, "error": f"unsupported source: {candidate.source}"}

    def search_and_grab(self, wishlist_id: int, *, force: bool = False) -> dict[str, Any]:
        """Search configured sources for one wishlisted game and grab best candidate."""
        item = self.db.get_wishlist_item(wishlist_id)
        if item is None:
            raise ValueError(f"wishlist entry {wishlist_id} not found")

        if not item["monitored"] and not force:
            return {"outcome": "skipped", "reason": "unmonitored", "wishlist": self._decorate_wishlist_item(item)}

        paused = self._paused_reason()
        if paused:
            return {"outcome": "skipped", "reason": paused, "wishlist": self._decorate_wishlist_item(item)}
        if force and (item.get("stopped_reason") or int(item.get("grab_count") or 0) or int(item.get("search_misses") or 0)):
            # you asked for it: a fresh budget and no wait
            item = self.db.reset_wish_attempts(wishlist_id) or item
        elif item.get("stopped_reason"):
            return {"outcome": "skipped", "reason": item["stopped_reason"],
                    "wishlist": self._decorate_wishlist_item(item)}

        game_id = int(item["game_id"])
        system_code = str(item["system"])
        if is_system_excluded(system_code):
            return {"outcome": "skipped", "reason": f"system {system_code} excluded"}
        # one that's downloaded and only couldn't be filed: that again, before
        # the same gigabytes once more
        held = [self._check_again(self.db.get_download(i)) for i in self.db.held_downloads_for_wish(wishlist_id)]
        if any(held):
            return {"outcome": "skipped", "reason": "checking_again",
                    "wishlist": self._decorate_wishlist_item(self.db.get_wishlist_item(wishlist_id))}

        upgrade = self.upgrade_reason_for_game(
            game_id, upgrade_policy=item.get("upgrade_policy", "verified_and_chd")
        )
        if item["owned"] and not upgrade:
            updated = self.db.update_wishlist_item(
                wishlist_id,
                {"status": "fulfilled", "last_result": "Already fully owned"},
            )
            return {
                "outcome": "fulfilled",
                "reason": "already_owned",
                "wishlist": self._decorate_wishlist_item(updated),
            }

        # a multi-disc game is wanted whole: every disc not filed or on its
        # way is searched, each verified and filed as its own disc
        discs = self.db.disc_set_games(game_id)
        wish_active = {int(r["game_id"]) for r in self.db.active_downloads_for_wish(wishlist_id)}
        if len(discs) > 1 and not upgrade:
            targets = [d for d in discs
                       if not self.db.disc_is_owned(d["id"]) and not self.db.has_active_download_for_game(d["id"])
                       and int(d["id"]) not in wish_active]
        else:
            # one download per wish at a time: one filed under another
            # catalog entry still counts (Zelda's ran under the USA entry, so
            # every hourly run started another chain beside it)
            targets = [] if (wish_active or self.db.has_active_download_for_game(game_id)) else [
                {"id": game_id, "name": item["game_name"], "disc_number": 0}]
        if not targets:
            return {
                "outcome": "skipped",
                "reason": "already_downloading",
                "wishlist": self._decorate_wishlist_item(item),
            }

        now = _utc_now_iso()
        self.db.update_wishlist_item(wishlist_id, {"status": "searching", "last_searched_at": now})

        grabbed: list[dict] = []
        misses: list[dict] = []
        for target in targets:
            res = self._grab_one(item, wishlist_id, int(target["id"]), str(target["name"]),
                                 system_code, upgrade)
            (grabbed if res.get("download") else misses).append({**res, "disc": target.get("disc_number", 0)})

        if grabbed:
            self.db.update_wishlist_item(wishlist_id, {"search_misses": 0})
            if len(discs) > 1 and not upgrade:
                total = len(discs)
                have = sum(1 for d in discs if self.db.disc_is_owned(d["id"]))
                result = (f"Grabbed disc {', '.join(str(g['disc']) for g in grabbed)} "
                          f"({have} of {total} discs filed)")
            else:
                result = f"Grabbed via {grabbed[0]['source']}: {grabbed[0]['release_title']}"
            updated = self.db.update_wishlist_item(
                wishlist_id, {"status": "downloading", "last_searched_at": now, "last_result": result})
            return {
                "outcome": "grabbed",
                "download": grabbed[0]["download"],
                "downloads": [g["download"] for g in grabbed],
                "wishlist": self._decorate_wishlist_item(updated),
            }

        detail = misses[0]["detail"] if misses else "Not found"
        if len(targets) > 1:
            detail = f"{detail} (disc {', '.join(str(m['disc']) for m in misses)})"
        fresh = self.db.get_wishlist_item(wishlist_id) or item
        if fresh.get("stopped_reason"):
            # stopped by its budget or the breaker on the way: that's the news
            detail = fresh["stopped_reason"]
        elif any(m.get("paused") for m in misses):
            detail = next(m["detail"] for m in misses if m.get("paused"))
        updated = self.db.update_wishlist_item(
            wishlist_id,
            {"status": "not_found", "last_searched_at": now, "last_result": detail,
             "search_misses": int(fresh.get("search_misses") or 0) + 1},
        )
        return {
            "outcome": "not_found",
            "reason": detail,
            "errors": [e for m in misses for e in m.get("errors", [])],
            "rejected_count": sum(int(m.get("rejected_count") or 0) for m in misses),
            "wishlist": self._decorate_wishlist_item(updated),
        }

    def _grab_one(self, item: dict, wishlist_id: int, game_id: int, game_name: str,
                  system_code: str, upgrade: str | None) -> dict[str, Any]:
        """search every source for one game (or one disc) and grab the best:
        {download, source, release_title} or {detail, errors, rejected_count}"""
        region_prefs = self.effective_region_preferences(item)
        search_res = search_all_sources(
            game_name=game_name,
            system_code=system_code,
            system_name=item.get("system_name"),
            game_region=item.get("region"),
            region_preferences=region_prefs,
            disc_format_preference=self.settings.disc_format_preference,
            upgrade_reason=upgrade,
            sources=self.settings.acquisition_sources,
            prowlarr_searcher=self._prowlarr_searcher,
            soulseek_searcher=self._soulseek_searcher,
            # files that already failed verification for this game, or failed
            # for this wish in any way: skipping them ends the loop of the
            # same bad file every scheduled search
            tried_refs=self._blocked_refs(game_id, wishlist_id),
        )

        accepted: list[GameSearchCandidate] = search_res["accepted"]
        if not accepted:
            detail = "Not found"
            if search_res["rejected"]:
                detail = f"Not found ({len(search_res['rejected'])} candidate(s) rejected)"
            elif search_res["errors"]:
                detail = f"Not found ({'; '.join(search_res['errors'][:2])})"
            return {"detail": detail, "errors": search_res["errors"],
                    "rejected_count": len(search_res["rejected"])}

        # Try up to MAX_GRAB_ATTEMPTS_PER_SEARCH candidates until a client accepts.
        tried: list[str] = []
        grab_errors: list[str] = []
        sent = 0
        wish = self.db.get_wishlist_item(wishlist_id)
        for idx, cand in enumerate(accepted):
            if sent >= MAX_GRAB_ATTEMPTS_PER_SEARCH:
                break
            tried.append(cand.ref_key)
            remaining = [c.to_dict() for c in accepted[idx + 1 :]]
            res = self._start_download(cand, wish, {
                "wishlist_id": wishlist_id,
                "game_id": game_id,
                "system_code": system_code,
                "source": cand.source,
                "release_title": cand.release_title,
                "indexer_id": cand.indexer_id,
                "indexer_name": cand.indexer_name,
                "download_url": cand.download_url,
                "username": cand.username,
                "filename": cand.filename,
                "size_bytes": cand.size_bytes,
                "is_set_pack": 1 if (cand.is_set_pack and allows_set_extraction(system_code)) else 0,
                "is_upgrade": 1 if upgrade else 0,
                "upgrade_reason": upgrade,
                "status": "queued",
                "progress": 0.0,
                "candidate_pool_json": json.dumps(remaining),
                "tried_refs_json": json.dumps(tried),
                "ref_key": cand.ref_key,
                "verification_status": "pending",
                "seeding_status": "none",
                # the stall clock starts at the grab
                "progress_at": self._clock(),
                "progress_mark": 0,
                "last_checked_at": self._clock(),
                "clock_unit": stall.UNIT_BYTES if cand.source == "torrent" else stall.UNIT_PCT,
            })
            if res.get("download"):
                return {"download": res["download"], "source": cand.source, "release_title": cand.release_title}
            if res.get("stop"):
                return {"detail": res["stop"], "errors": grab_errors, "rejected_count": 0,
                        "paused": bool(res.get("paused"))}
            if res.get("skip"):
                continue
            sent += 1
            grab_errors.append(f"{cand.source}: {res.get('error') or 'refused'}")
        if not grab_errors:
            return {"detail": f"Not found ({len(accepted)} candidate(s) already tried for this wish)",
                    "errors": [], "rejected_count": len(search_res["rejected"])}
        return {"detail": f"Not found — all grab attempts failed ({'; '.join(grab_errors)})",
                "errors": grab_errors, "rejected_count": 0}

    # ── Guards: what stops a wish grabbing forever (core/games/acq_guard.py) ──
    def _paused_reason(self) -> str | None:
        state = guard.breaker_state(self.db)
        if not state:
            return None
        return "Game downloads are paused: " + str(state.get("reason") or "the breaker tripped")

    def _blocked_refs(self, game_id: int, wishlist_id: int | None) -> set[str]:
        """refs never to grab for this game / wish: a failed check or a
        stall for the game, anything that failed for the wish, and what's
        downloading right now"""
        refs = set(self.db.failed_refs_for_game(game_id))
        if wishlist_id is not None:
            refs |= {e[4:] for e in self.db.wish_blocked_entries(wishlist_id) if e.startswith("ref:")}
        return refs

    def _start_download(self, cand: GameSearchCandidate, wish: dict | None,
                        fields: dict[str, Any]) -> dict[str, Any]:
        """send one candidate to its client, through every guard. one of
        {download}, {stop: why} (nothing more for this wish: the breaker, its
        budget, it's gone or stopped), {skip: why} (not this candidate) or
        {error: the client's answer}"""
        paused = self._paused_reason()
        if paused:
            return {"stop": paused, "paused": True}
        if wish is not None:
            fresh = self.db.get_wishlist_item(int(wish["id"]))
            if fresh is None:
                return {"stop": "The wish was removed"}
            if fresh.get("stopped_reason"):
                return {"stop": str(fresh["stopped_reason"])}
            used = int(fresh.get("grab_count") or 0)
            if used >= guard.WISH_ATTEMPT_BUDGET:
                reason = (f"Stopped after {used} downloads: none verified as this game. "
                          "Reset its attempts on the Downloads page to try again.")
                self._stop_wish(fresh, reason)
                return {"stop": reason}
            blocked = self.db.wish_blocked_entries(int(fresh["id"]))
            if guard.ref_entry(cand.ref_key) in blocked:
                return {"skip": "already failed for this wish"}
            if cand.source == "soulseek" and cand.username and guard.peer_entry(cand.username) in blocked:
                return {"skip": f"files from {cand.username} kept failing for this wish"}
        if self.db.ref_in_flight(cand.ref_key):
            # one transfer, one row: two rows on one Soulseek file each
            # verified it, and each failed it
            return {"skip": "already downloading"}
        recent = self.db.grabs_since(guard.BREAKER_WINDOW_MIN * 60)
        if recent >= guard.BREAKER_MAX_GRABS:
            state = guard.trip_breaker(self.db, recent)
            game_events.publish("games_downloads_paused", {"reason": state["reason"]})
            return {"stop": "Game downloads are paused: " + state["reason"], "paused": True}
        res = self._dispatch_candidate(cand)
        if not res.get("ok"):
            return {"error": res.get("error") or "refused"}
        row = self.db.create_download({
            **fields,
            "client_ref": res.get("client_ref"),
            "client_id": res.get("client_id"),
            "adopted": 1 if res.get("adopted") else 0,
        })
        if wish is not None:
            self.db.count_wish_grab(int(wish["id"]))
        return {"download": row}

    def _stop_wish(self, wish: dict, reason: str) -> None:
        """the wish used its budget: it stops (searched by hand or after
        Reset only) and the bell says so, once"""
        if wish.get("stopped_reason"):
            return
        self.db.update_wishlist_item(int(wish["id"]), {
            "status": "not_found", "stopped_reason": reason, "stopped_at": _utc_now_iso(),
            "last_result": reason,
        })
        logger.warning("games wish %s (%s) stopped: %s", wish["id"], wish.get("game_name"), reason)
        game_events.publish("games_wish_stopped", {
            "title": wish.get("game_name") or "", "system": wish.get("system") or "", "reason": reason,
        })

    def _note_failure(self, dl: dict, reason: str, *, sha1: str | None = None,
                      peer: bool = False) -> None:
        """a download failed for its wish: its file (and its checksum) is
        never tried for that wish again, and a peer whose files keep failing
        isn't asked again"""
        wid = dl.get("wishlist_id")
        if wid is None or self.db.get_wishlist_item(int(wid)) is None:
            return
        ref = dl.get("ref_key") or (
            f"soulseek:{dl['username']}:{dl['filename']}" if dl.get("username") and dl.get("filename") else None)
        title = dl.get("release_title")
        if ref:
            self.db.wish_block(int(wid), guard.ref_entry(ref), "ref", reason=reason,
                               release_title=title, download_id=dl.get("id"))
        if sha1:
            self.db.wish_block(int(wid), guard.sha1_entry(sha1), "sha1", reason=reason,
                               release_title=title, download_id=dl.get("id"))
        user = dl.get("username")
        if peer and dl.get("source") == "soulseek" and user:
            n = self.db.wish_peer_failures(int(wid), str(user))
            if n >= guard.PEER_FAIL_LIMIT:
                self.db.wish_block(int(wid), guard.peer_entry(str(user)), "peer",
                                   reason=f"{n} files from {user} failed for this wish",
                                   release_title=None, download_id=dl.get("id"))

    def _slskd_dir(self) -> Path | None:
        if self._slskd_download_dir is not None:
            return self._slskd_download_dir
        try:
            from core.settings import config_manager

            raw = str(config_manager.get("soulseek.download_path", "") or "").strip()
        except Exception:  # noqa: BLE001
            return None
        return Path(raw) if raw else None

    def _cleanup_client_file(self, dl: dict, path: str | Path | None) -> bool:
        """delete the file a Soulseek download left in slskd's folder, once
        it's filed or failed. only that file: inside the slskd folder, written
        after this download began, and no other games download using it. the
        folder is shared with music, so nothing else there is ever touched"""
        if path is None or dl.get("adopted") or dl.get("source") != "soulseek":
            return False
        base = self._slskd_dir()
        try:
            target = Path(path)
            if base is None or not target.is_file():
                return False
            root = base.resolve()
            resolved = target.resolve()
            if root not in resolved.parents:
                return False
            started = _parse_ts(dl.get("created_at"))
            if started is not None:
                mtime = datetime.fromtimestamp(resolved.stat().st_mtime, timezone.utc)
                if mtime < started - timedelta(minutes=5):
                    return False   # older than the download: not its file
            if self.db.ref_in_flight(str(dl.get("ref_key") or "")):
                return False   # another download is on the same file (call this once it's settled)
            resolved.unlink()
            logger.info("games download %s: removed its file %s from the slskd folder", dl.get("id"), resolved.name)
            parent = resolved.parent
            while parent != root and root in parent.parents:
                try:
                    parent.rmdir()   # only when empty
                except OSError:
                    break
                parent = parent.parent
            return True
        except OSError as exc:
            logger.warning("games download %s: couldn't remove its file: %s", dl.get("id"), exc)
            return False

    def _cancel_wish_downloads(self, wishlist_id: int, reason: str, *, keep_id: int | None = None) -> int:
        """stop every active download of a wish (but keep_id): it's settled,
        or you asked"""
        n = 0
        for row in self.db.active_downloads_for_wish(int(wishlist_id)):
            if keep_id is not None and int(row["id"]) == int(keep_id):
                continue
            if row["status"] in ("extracting", "verifying"):
                continue   # a verify in flight finishes on its own
            full = self.db.get_download(int(row["id"]))
            if full is None:
                continue
            if self.db.claim_failed(int(row["id"]), {"error": reason}):
                self.db.update_download(int(row["id"]), {"status": "cancelled"})
                self._stop_transfer(full)
                n += 1
        return n

    def resume_downloads(self) -> None:
        guard.resume(self.db)

    def reset_wish(self, wishlist_id: int, *, clear_blocklist: bool = False) -> dict | None:
        """a fresh budget for a wish (and, asked for, an empty blocklist):
        searched again on the next run"""
        wish = self.db.get_wishlist_item(wishlist_id)
        if wish is None:
            return None
        if clear_blocklist:
            self.db.clear_wish_blocklist(wishlist_id)
        self.db.reset_wish_attempts(wishlist_id)
        if wish["status"] == "not_found" and wish.get("monitored"):
            self.db.update_wishlist_item(wishlist_id, {"status": "wanted", "last_result": "Attempts reset"})
        return self._decorate_wishlist_item(self.db.get_wishlist_item(wishlist_id))

    def process_wishlist(self, *, system: str | None = None, now: datetime | None = None) -> dict[str, Any]:
        """Run acquisition across all monitored wanted/upgrade wishlist entries.

        A game not found yet backs off (searched hourly its first day, every 6
        hours its first week, then daily): every source searched for every
        missing game each hour only strains indexers and Soulseek. Search now
        always searches."""
        # wishes on stubs (no ROMs: wished before the catalog had the game,
        # or under IGDB's name for it) move onto the catalog game first: a
        # stub never verifies and its wish is never fulfilled
        try:
            from core.games.catalog_match import repair_stub_wishes

            repaired = repair_stub_wishes(self.db, region_prefs=self.settings.region_preference_list)
            if repaired["moved"] or repaired["systems_merged"]:
                logger.info("games wishlist: %s wish(es) moved onto their catalog games, %s stub(s) "
                            "into their catalog's system", repaired["moved"], repaired["systems_merged"])
        except Exception as e:  # noqa: BLE001 - the wishlist runs as it did
            logger.warning("games wishlist: stub repair failed: %s", e)
        try:
            reopened = self._reopen_unowned_fulfilled()
            if reopened:
                logger.info("games wishlist: %s wish(es) marked fulfilled with nothing filed are wanted again",
                            reopened)
        except Exception as e:  # noqa: BLE001
            logger.warning("games wishlist: fulfilled check failed: %s", e)
        summary = {"checked": 0, "grabbed": 0, "not_found": 0, "fulfilled": 0, "skipped": 0,
                   "waiting": 0, "stopped": 0, "results": []}
        paused = self._paused_reason()
        if paused:
            summary["paused"] = paused
            return summary
        if not _WISHLIST_RUN_LOCK.acquire(blocking=False):
            summary["busy"] = True
            return summary
        try:
            return self._process_wishlist_items(system, now, summary)
        finally:
            _WISHLIST_RUN_LOCK.release()

    def start_wishlist_run(self, *, system: str | None = None) -> dict[str, Any]:
        """process_wishlist on its own thread: {started, busy, paused}"""
        paused = self._paused_reason()
        if paused or _WISHLIST_RUN_LOCK.locked():
            return {"started": False, "busy": not paused, "paused": paused or None}

        def run() -> None:
            try:
                if self.process_wishlist(system=system).get("grabbed"):
                    from core.games.download_monitor import ensure_started

                    ensure_started(wake=True)
            except Exception:
                logger.exception("games wishlist run failed")

        threading.Thread(target=run, daemon=True, name="games-wishlist-run").start()
        return {"started": True, "busy": False, "paused": None}

    def _process_wishlist_items(self, system: str | None, now: datetime | None,
                                summary: dict[str, Any]) -> dict[str, Any]:
        items = self.list_wishlist(system=system, monitored=True)
        clock = now or datetime.now(timezone.utc)
        for item in items:
            if item["status"] in ("downloading", "paused"):
                summary["skipped"] += 1
                continue
            if item.get("stopped_reason"):
                summary["stopped"] += 1
                continue
            # an upgrade waits like any other wish: an ISO-to-CHD upgrade no
            # copy exists for was searched every hour, twice (Dec 17)
            if item["status"] == "not_found" and not _due_for_search(item, clock):
                summary["waiting"] += 1
                continue
            if item["owned"] and not item["upgrade_reason"]:
                if item["status"] != "fulfilled":
                    self.db.update_wishlist_item(item["id"], {"status": "fulfilled"})
                summary["fulfilled"] += 1
                continue
            summary["checked"] += 1
            res = self.search_and_grab(item["id"])
            outcome = res.get("outcome", "skipped")
            if outcome in summary:
                summary[outcome] += 1
            summary["results"].append({"wishlist_id": item["id"], "game_id": item["game_id"], "outcome": outcome})
        return summary

    def cleanup_wishlist(
        self,
        *,
        system: str | None = None,
        remove_not_found: bool = False,
        max_not_found_days: int = 30,
    ) -> dict[str, Any]:
        """Remove fulfilled/owned entries (and optionally stale not-found items) from the games wishlist."""
        items = self.list_wishlist(system=system)
        now = datetime.now(timezone.utc)
        removed_owned = 0
        removed_stale = 0
        kept = 0

        for item in items:
            if item["owned"] and not item.get("upgrade_reason"):
                if self.db.remove_wishlist_item(item["id"]):
                    removed_owned += 1
                continue
            if item.get("status") == "fulfilled":
                if self.db.remove_wishlist_item(item["id"]):
                    removed_owned += 1
                continue
            if remove_not_found and item.get("status") == "not_found":
                ts = item.get("last_searched_at") or item.get("updated_at") or item.get("added_at")
                stale = False
                if ts:
                    try:
                        parsed = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                        if parsed.tzinfo is None:
                            parsed = parsed.replace(tzinfo=timezone.utc)
                        stale = (now - parsed).days >= max(1, int(max_not_found_days))
                    except ValueError:
                        stale = False
                if stale and self.db.remove_wishlist_item(item["id"]):
                    removed_stale += 1
                    continue
            kept += 1

        return {
            "checked": len(items),
            "removed_owned": removed_owned,
            "removed_stale": removed_stale,
            "removed": removed_owned + removed_stale,
            "kept": kept,
        }

    # ── DAT Hash-Verification Gate & Filing ─────────────────────────────
    def verify_and_file_download(
        self, download_id: int, downloaded_path: str | Path
    ) -> dict[str, Any]:
        """verify and file one download, marked as being verified by this
        process: a verify cut off by a restart is found and run again
        (poll_active_downloads)"""
        with _VERIFYING_LOCK:
            _VERIFYING_HERE.add(int(download_id))
        try:
            with keep_7z_open():
                return self._verify_and_file_download(download_id, downloaded_path)
        except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
            # the download itself is broken. this came back every 3 seconds:
            # the poll ran into the same bad zip for good
            logger.warning("games download %s can't be unpacked: %s", download_id, exc)
            return self._fail_and_retry(download_id, f"The download is damaged: {exc}", hash_failed=True,
                                        local_path=downloaded_path)
        except Exception as exc:  # noqa: BLE001 - says nothing about the file: kept, and checked again
            if self.db.get_download(int(download_id)) is None:
                raise
            logger.exception("games download %s couldn't be checked", download_id)
            return self._hold(download_id, _not_filed(exc, verified=False))
        finally:
            with _VERIFYING_LOCK:
                _VERIFYING_HERE.discard(int(download_id))

    def _verify_and_file_download(
        self, download_id: int, downloaded_path: str | Path
    ) -> dict[str, Any]:
        """Verify every acquired file against the DAT and file ONLY verified copies.

        A failed hash is a failed download: never filed as verified, logged as
        a failed ``hash_verification`` job, and automatically retried from the
        next candidate/source.
        """
        dl = self.db.get_download(download_id)
        if dl is None:
            raise ValueError(f"download {download_id} not found")

        library_root = self.settings.library_folder
        if not library_root:
            self.db.update_download(download_id, {
                "status": "failed",
                "error": "No games library folder is configured",
            })
            return {"outcome": "failed", "reason": "no games library folder configured"}

        src = Path(downloaded_path)
        if not src.exists():
            self.db.update_download(download_id, {
                "status": "failed",
                "error": f"Downloaded content not found on disk: {src.name}",
            })
            return self._fail_and_retry(download_id, f"Downloaded content missing: {src.name}", hash_failed=False)

        system_code = canonical_system_code(dl["system_code"])
        game_id = int(dl["game_id"])

        if dl.get("upgrade_reason") == "addon":
            from core.games.addons import file_download

            return file_download(self.db, dl, src, library_root)

        # Auto-sync the system's DAT catalog if it has not been ingested yet.
        if self._ensure_dat_fn is not None:
            sid_check = self.db.system_id_for_code(system_code)
            if sid_check is None or self.db.catalog_counts(sid_check)["roms"] == 0:
                try:
                    self._ensure_dat_fn(system_code)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Auto-DAT sync before download verification failed for %s: %s", system_code, exc)

        # ── Path A: Cartridge Full-Set Extraction ───────────────────────
        if dl.get("is_set_pack"):
            if not allows_set_extraction(system_code):
                return self._fail_and_retry(
                    download_id,
                    f"Set extraction is disallowed for disc system {system_code}",
                    hash_failed=True,
                )
            self.db.update_download(download_id, {"status": "extracting", "progress": 100.0})
            wanted_ids = self._wanted_game_ids_for_system(system_code)
            wanted_ids.add(game_id)
            report = extract_wanted_from_set(
                self.db,
                source_path=src,
                library_root=library_root,
                system_code=system_code,
                wanted_game_ids=wanted_ids,
                template=self.settings.organization_template,
                colon_replacement=self.settings.colon_replacement,
                download_id=download_id,
                primary_game_id=game_id,
                source_name=dl["source"],
                release_title=dl["release_title"],
            )

            primary_filed = [
                e for e in (*report.wanted_extracted, *report.already_present)
                if e.get("game_id") == game_id
            ]
            if not primary_filed:
                reason = (
                    "No DAT-verified ROM for wanted title found in cartridge set "
                    f"({report.inspected} entries checked)"
                )
                # Record an explicit failed hash verification for the primary target
                # if set_extract didn't already record one for a named bad dump.
                if not report.verification_failed:
                    self.db.record_download_job(
                        download_id=download_id,
                        game_id=game_id,
                        system_code=system_code,
                        job_type="hash_verification",
                        source=dl["source"],
                        title=dl["release_title"],
                        status="failed",
                        detail=reason,
                        stats_json=json.dumps({"inspected": report.inspected}),
                    )
                not_filed = next((e for e in report.verification_failed
                                  if e.get("game_id") == game_id and e.get("filing")), None)
                if not_filed is not None:
                    return self._hold(download_id, _not_filed(not_filed["reason"]))
                return self._fail_and_retry(download_id, reason, hash_failed=True)

            # Handle seeding rules / set clearing.
            seeding_status = self._apply_post_extract_seeding(dl, src)
            if report.job_id is not None:
                self.db.update_download_job(
                    report.job_id,
                    stats_json=json.dumps({
                        "inspected": report.inspected,
                        "wanted_extracted": len(report.wanted_extracted),
                        "already_present": len(report.already_present),
                        "unwanted_skipped": report.unwanted_skipped,
                        "verification_failed": len(report.verification_failed),
                        "seeding_action": seeding_status,
                    }),
                )

            filed_game_ids = {
                int(e["game_id"])
                for e in (*report.wanted_extracted, *report.already_present)
                if e.get("game_id") is not None
            }
            for gid in filed_game_ids:
                self.db.clear_unverified_files(gid)
                self._refresh_wishlist_after_filing(gid)
            self._schedule_post_import_enrichment(list(filed_game_ids))

            self.db.update_download(download_id, {
                "status": "completed",
                "progress": 100.0,
                "verification_status": "passed",
                "verification_detail": (
                    f"Verified and extracted {len(primary_filed)} ROM(s) from cartridge set"
                ),
                "dest_path": primary_filed[0]["dest_path"],
                "seeding_status": seeding_status,
                "completed_at": _utc_now_iso(),
            })
            return {
                "outcome": "verified_and_filed",
                "filed": primary_filed,
                "all_extracted": report.wanted_extracted,
                "unwanted_skipped": report.unwanted_skipped,
                "seeding_status": seeding_status,
                "download": self.db.get_download(download_id),
            }

        # ── Path B: Single-Title Verification & Filing ──────────────────
        self.db.update_download(download_id, {"status": "verifying", "progress": 100.0})
        system_id = self.db.system_id_for_code(system_code)
        if system_id is None:
            return self._no_catalog(download_id, system_code)

        from core.games.scan_filter import iter_rom_files

        files = list(iter_rom_files(src, self.settings.scan_exclusions))
        scan_results: list[ScanResult] = []
        for path in files:
            candidates, failures = hash_download_candidate(path, system_code)
            for cand in candidates:
                scan_results.append(_identify_candidate(self.db, system_id, path, cand))
            for entry_name, err_reason in failures:
                scan_results.append(
                    ScanResult(
                        path=path,
                        entry_name=entry_name,
                        status="unknown",
                        reason=f"could not hash: {err_reason}",
                    )
                )

        attach_sheets(scan_results, STATUS_VERIFIED)  # a .cue or .gdi goes with its tracks
        matched = [
            r for r in scan_results
            if r.status == STATUS_VERIFIED and r.game_id == game_id
        ]
        # The same game under another catalog entry: a 0-ROM IGDB wishlist/Get
        # stub ("Chrono Trigger") or another region of the same release of the
        # wanted entry ("Super Mario 64 (Europe)" wanted, "Super Mario 64
        # (USA)" downloaded, a region you take). That DAT-verified ROM is filed
        # under the entry it verified as, and the wish is fulfilled. Another
        # edition ("Legend of Zelda, The (USA) (Rev A)" for "(Europe) (Rev 1)
        # (Virtual Console)") isn't the wanted game: it's filed only when it's
        # wished for itself, and it's a miss for this wish either way (Dec 17:
        # every Zelda variant was filed hundreds of times and the wish never
        # closed). a different game is still refused.
        other_wish_filing: dict | None = None
        if not matched:
            target_game = self.db.get_game(game_id)
            target_name = (target_game or {}).get("name")
            target_key = _base_title_key(target_name)
            if target_key:
                same = [
                    r for r in scan_results
                    if r.status == STATUS_VERIFIED and _same_title(r.game_name, target_key)
                    and r.game_id is not None
                ]
                if same and not self._takes_sibling(dl, game_id, target_name, same[0]):
                    sib_id = int(same[0].game_id)
                    other = self.db.get_wishlist_for_game(sib_id)
                    if (other is not None and other["id"] != dl.get("wishlist_id") and other["monitored"]
                            and other["status"] not in ("fulfilled", "paused") and not other.get("stopped_reason")
                            and not self.db.game_is_owned(sib_id)):
                        # wanted for itself: filed for that wish
                        other_wish_filing = {"wish": other, "from_wish": dl.get("wishlist_id"),
                                             "name": same[0].game_name}
                        same = [r for r in same if int(r.game_id) == sib_id]
                        game_id = sib_id
                        self.db.update_download(download_id, {"game_id": sib_id, "wishlist_id": other["id"]})
                        matched = same
                elif same:
                    matched = same
                if matched and other_wish_filing is None and matched[0].game_id is not None:
                    stub_game_id = game_id
                    game_id = int(matched[0].game_id)
                    logger.info(
                        "download %s: verified as %r, the same game as the wanted %r; filing it there",
                        download_id, matched[0].game_name, (target_game or {}).get("name"),
                    )
                    stub_meta = self.db.get_metadata(stub_game_id)
                    if stub_meta:
                        carry = {
                            k: stub_meta[k]
                            for k in (
                                "igdb_id",
                                "cover_url",
                                "summary",
                                "genres",
                                "release_date",
                                "developer",
                                "publisher",
                                "rating",
                                "age_rating",
                            )
                            if stub_meta.get(k) not in (None, "")
                        }
                        if carry:
                            self.db.upsert_metadata(game_id, carry)
                    self.db.update_download(download_id, {"game_id": game_id})
                    # the wish follows the copy that verified (Chrono Cross
                    # wished as Japan, the USA release filed): it's settled by
                    # the filing below, never marked fulfilled before the file
                    # is in. a multi-disc set then wants the rest of that set
                    stub_wish = self.db.get_wishlist_for_game(stub_game_id)
                    if stub_wish is not None and self.db.get_wishlist_for_game(game_id) is None:
                        self.db.move_wishlist_item(stub_wish["id"], game_id)

        if not matched and not dl.get("is_upgrade") and not dl.get("upgrade_reason"):
            matched = self._accept_unchecked_disc(scan_results, game_id, system_id)
            if matched and matched[0].game_id is not None and matched[0].game_id != game_id:
                game_id = int(matched[0].game_id)
                self.db.update_download(download_id, {"game_id": game_id})

        if not matched:
            if scan_results:
                # Prefer an informative failure (wrong game, bad dump, or tool/CHD error)
                # over an unrelated sidecar file like README.txt.
                def _result_priority(r: ScanResult) -> int:
                    if r.status == STATUS_VERIFIED and r.game_id != game_id:
                        return 0
                    if "chdman" in (r.reason or "").lower() or "chd" in (r.reason or "").lower():
                        return 1
                    if r.status != "unknown":
                        return 2
                    if "could not hash:" in (r.reason or "").lower():
                        return 3
                    return 4

                first = min(scan_results, key=_result_priority)
                wanted_name = (self.db.get_game(game_id) or {}).get("name") or "the wanted game"
                if (first.status == STATUS_VERIFIED and first.game_id != game_id
                        and _same_title(first.game_name, _base_title_key(wanted_name))):
                    reason = (
                        f"Verified as {first.game_name}, another edition of the game, "
                        f"not the wanted {wanted_name}"
                    )
                    classification = "other_edition"
                elif first.status == STATUS_VERIFIED and first.game_id != game_id:
                    reason = (
                        f"Hash verified for a different game ({first.game_name!r}), "
                        f"not the wanted title"
                    )
                    classification = "wrong_game"
                elif first.status == "unknown" and first.reason.startswith("could not hash: "):
                    reason = first.reason.removeprefix("could not hash: ")
                    classification = "tool_or_container_error"
                elif first.status == "unknown":
                    reason = (
                        f"Not {wanted_name}: this file's checksum isn't in the "
                        f"{system_code.upper()} catalog (another game, another system's ROM, "
                        f"or a bad dump)"
                    )
                    classification = "unknown"
                else:
                    reason = f"{first.status}: {first.reason}"
                    classification = first.status
                actual_sha1 = first.hashes.sha1 if first.hashes else None
                entry_name = first.entry_name
            else:
                reason = "No hashable ROM files found in download"
                classification = "empty"
                actual_sha1 = None
                entry_name = src.name

            self.db.record_download_job(
                download_id=download_id,
                game_id=game_id,
                system_code=system_code,
                job_type="hash_verification",
                source=dl["source"],
                title=dl["release_title"],
                status="failed",
                detail=reason,
                stats_json=json.dumps({
                    "entry_name": entry_name,
                    "classification": classification,
                    "actual_sha1": actual_sha1,
                }),
            )
            return self._fail_and_retry(download_id, reason, hash_failed=True,
                                        local_path=src, sha1=actual_sha1)

        # Record previous owned paths in case this is an ISO -> CHD upgrade.
        old_upgradeable_paths = []
        if dl.get("upgrade_reason") == "iso_to_chd":
            old_upgradeable_paths = [
                Path(row["path"])
                for row in self.db.owned_files_for_game(game_id)
                if row.get("path") and _ext_lower(row["path"]) in UPGRADEABLE_DISC_EXTS
                and not row.get("external")  # a read-only collection is never touched
            ]

        filed_entries: list[dict[str, Any]] = []
        unchecked = any(r.unchecked for r in matched)
        filed_chds: dict[tuple[int | None, Path], tuple[Path, bool]] = {}
        filed_at: dict[tuple, Path] = {}
        for res in matched:
            chd_key = (res.game_id, res.path) if res.container_format in KEPT_CONTAINERS else None
            same_copy = None if dl.get("is_upgrade") else self._owned_identical(res)
            if chd_key is not None and chd_key in filed_chds:
                dest, already = filed_chds[chd_key]
            elif same_copy is not None:
                # this exact file is in the library already: never written
                # again (Zelda's was rewritten 290 times over a share)
                dest, already = same_copy, True
            else:
                try:
                    dest, already = file_verified_rom(
                        self.db,
                        res,
                        library_root,
                        system_code,
                        template=self.settings.organization_template,
                        colon_replacement=self.settings.colon_replacement,
                        replace_existing=bool(dl.get("is_upgrade")),
                    )
                except Exception as exc:
                    self.db.record_download_job(
                        download_id=download_id,
                        game_id=game_id,
                        system_code=system_code,
                        job_type="hash_verification",
                        source=dl["source"],
                        title=res.rom_name or res.entry_name,
                        status="failed",
                        detail=f"Verified, but not filed: {exc}",
                    )
                    return self._hold(download_id, _not_filed(exc))
                if chd_key is not None:
                    filed_chds[chd_key] = (dest, already)

            filed_at[place(res)] = Path(dest)
            filed_entries.append({
                "game_id": res.game_id,
                "rom_id": res.rom_id,
                "rom_name": res.rom_name,
                "dest_path": str(dest),
                "sha1": res.hashes.sha1 if res.hashes else None,
                "already_present": already,
            })
            self.db.record_download_job(
                download_id=download_id,
                game_id=game_id,
                system_code=system_code,
                job_type="hash_verification",
                source=dl["source"],
                title=res.rom_name or res.entry_name,
                status="unchecked" if unchecked else "passed",
                detail=res.reason,
                stats_json=json.dumps({
                    "entry_name": res.entry_name,
                    "rom_name": res.rom_name,
                    "sha1": res.hashes.sha1 if res.hashes else None,
                    "already_present": already,
                }),
            )

        # the sheet that says how the tracks make a disc: without it only track 1 loads
        sheets = ImportReport()
        for sheet in scan_results:
            if sheet.status == STATUS_SHEET and sheet.game_id == game_id:
                file_sheet(sheet, filed_at, sheets, set())
        for line in (*sheets.warnings, *(why for _, why in sheets.failed)):
            logger.warning("games download %s: %s", download_id, line)

        # Clean up superseded ISO files ONLY after verified CHD is safely filed.
        new_paths = {Path(e["dest_path"]).resolve() for e in filed_entries}
        for old_path in old_upgradeable_paths:
            try:
                if old_path.exists() and old_path.resolve() not in new_paths:
                    old_path.unlink()
            except OSError as exc:
                logger.warning("Could not remove superseded ISO %s: %s", old_path, exc)

        self.db.clear_unverified_files(game_id)
        seeding_status = self._apply_post_single_seeding(dl)

        self.db.update_download(download_id, {
            "status": "completed",
            "progress": 100.0,
            "verification_status": "unchecked" if unchecked else "passed",
            "verification_detail": matched[0].reason if unchecked else f"DAT hash verified ({len(filed_entries)} ROM(s) filed)",
            "dest_path": filed_entries[0]["dest_path"],
            "seeding_status": seeding_status,
            "completed_at": _utc_now_iso(),
        })
        # the copy in slskd's folder is spent: filed (copied) or already in
        self._cleanup_client_file(self.db.get_download(download_id) or dl, src)
        if other_wish_filing is not None:
            self._missed_for_other_wish(dl, other_wish_filing)
        self._refresh_wishlist_after_filing(game_id, download_id=download_id)
        self._schedule_post_import_enrichment([game_id])
        game_events.publish("games_download_unchecked" if unchecked else "games_download_verified", {
            "title": (self.db.get_game(game_id) or {}).get("name") or dl.get("release_title") or "",
            "system": system_code,
            "source": dl.get("source") or "",
            "filename": Path(filed_entries[0]["dest_path"]).name if filed_entries else "",
        })
        return {
            "outcome": "unchecked_and_filed" if unchecked else "verified_and_filed",
            "filed": filed_entries,
            "seeding_status": seeding_status,
            "download": self.db.get_download(download_id),
        }

    def _takes_sibling(self, dl: dict, game_id: int, target_name: str | None, res: ScanResult) -> bool:
        """may a verified copy of another catalog entry of the title stand in
        for the wanted one: any entry for an IGDB stub (it has no roms of its
        own), else the same edition in a region you take"""
        if not self.db.roms_for_game(game_id):
            return True
        if not guard.same_edition(target_name, res.game_name):
            return False
        regions = guard.name_tags(res.game_name)[0]
        wish = self.db.get_wishlist_item(int(dl["wishlist_id"])) if dl.get("wishlist_id") is not None else None
        prefs = {r.strip().lower() for r in (self.effective_region_preferences(wish) if wish
                                             else self.settings.region_preference_list)}
        return not prefs or not regions or bool(regions & prefs)

    def _owned_identical(self, res: ScanResult) -> Path | None:
        """the library's copy of this rom when it's byte for byte this file"""
        if res.rom_id is None:
            return None
        row = self.db.owned_file_for_rom(int(res.rom_id))
        if not row or not row.get("sha1") or not row.get("path"):
            return None
        mine = {h.sha1.lower() for h in (res.hashes, res.container_hashes) if h is not None and h.sha1}
        if str(row["sha1"]).lower() not in mine:
            return None
        if res.container_format in KEPT_CONTAINERS and res.container_hashes is None:
            return None
        path = Path(str(row["path"]))
        try:
            return path if path.is_file() else None
        except OSError:
            return None

    def _missed_for_other_wish(self, dl: dict, filing: dict) -> None:
        """the copy was another edition, filed for its own wish: for the wish
        that grabbed it, it's a miss, and that file is never grabbed for it again"""
        wid = filing.get("from_wish")
        if wid is None:
            return
        wish = self.db.get_wishlist_item(int(wid))
        if wish is None:
            return
        self._note_failure({**dl, "wishlist_id": wid}, f"Was {filing['name']}, filed for its own wish")
        if wish["status"] != "fulfilled":
            self.db.update_wishlist_item(int(wid), {
                "status": "wanted",
                "last_result": f"Got {filing['name']} instead (filed for its own wish); still looking",
            })

    def _schedule_post_import_enrichment(self, game_ids: list[int]) -> None:
        """Fire a non-blocking enrichment pass (IGDB + ScreenScraper) for newly filed games."""
        if not game_ids:
            return
        try:
            from core.games.enrichment import GamesEnrichment

            enricher = GamesEnrichment(self.db, self.settings)
            if not (enricher.igdb_client.enabled or enricher.screenscraper_client.enabled):
                return
        except Exception:  # noqa: BLE001
            return

        import threading

        def _run(ids: list[int]) -> None:
            for gid in ids:
                try:
                    enricher.enrich_game(gid)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Post-import enrichment skipped for game %s: %s", gid, exc)

        threading.Thread(
            target=_run,
            args=(list(dict.fromkeys(int(x) for x in game_ids))[:12],),
            name="games-post-import-enrich",
            daemon=True,
        ).start()

    # ── Auto-Retry from Another Source ──────────────────────────────────
    def _stop_transfer(self, dl: dict) -> None:
        """stop the client's transfer of a download we're done with (cancelled
        or stalled): a torrent is removed (its data too unless adopted), a
        Soulseek transfer cancelled. best-effort"""
        try:
            if dl["source"] == "torrent" and dl.get("client_ref"):
                self._torrent_remover(
                    str(dl["client_ref"]),
                    delete_files=self._may_delete_files(dl),
                    client_id=dl.get("client_id"),
                )
            elif dl["source"] == "soulseek" and dl.get("username") and dl.get("filename"):
                self._soulseek_cancel_fn(str(dl["username"]), str(dl["filename"]))
        except Exception:
            logger.warning("couldn't stop the transfer of games download %s", dl.get("id"), exc_info=True)

    def _stall_rules(self) -> stall.StallRules:
        try:
            return self.settings.stall_rules()
        except Exception:  # noqa: BLE001 - a bad setting never stops the poll
            logger.debug("games stall settings unreadable, using defaults", exc_info=True)
            return stall.StallRules()

    def _may_give_up(self) -> bool:
        """may this poll give up on one more stuck download: never in the
        first minutes after a start (the client is still finding its peers),
        never in the hour after the upgrade that added the clock, and at most
        a few a minute (a brake: when a grace ends, a long list of stuck
        downloads is worked through slowly, not cleared in seconds)"""
        now = self._clock()
        if self._first_poll_at is None:
            self._first_poll_at = now
        if now - self._first_poll_at < stall.STARTUP_GRACE_SECONDS:
            return False
        if self._upgrade_grace_until is None:
            try:
                self._upgrade_grace_until = float(self.db.get_setting("stall_grace_until") or 0)
            except (TypeError, ValueError):
                self._upgrade_grace_until = 0.0
        if now < self._upgrade_grace_until:
            return False
        self._give_up_times = [t for t in self._give_up_times if now - t < 60]
        if len(self._give_up_times) >= stall.MAX_GIVE_UPS_PER_MINUTE:
            return False
        self._give_up_times.append(now)
        return True

    def _judge_progress(
        self, dl: dict, pct: float, state: str, limit_min: float, *, held: str | None = None
    ) -> str | None:
        """soulseek / usenet / a lost download: why it's given up on, or None.
        the clock is stored on the row"""
        verdict = stall.judge_progress(dl, pct, state, limit_min, self._clock(), held=held)
        if verdict.give_up and self._may_give_up():
            return verdict.reason
        if verdict.patch:
            self.db.update_active_download(dl["id"], verdict.patch)
        return None

    def _stall_attempts(self, dl: dict) -> int:
        """releases given up on as stalled for this wish since it last waited
        for a new one (a download with no wish: its search's own count)"""
        if dl.get("wishlist_id") is not None:
            return max(1, self.db.stalled_attempts_for_wish(int(dl["wishlist_id"])))
        return int(dl.get("attempt") or 1)

    def _give_up_stalled(
        self, dl: dict, reason: str, *, keep_files: bool = False, by_user: bool = False
    ) -> dict[str, Any]:
        """a stuck download: out of the client (its data too, unless it's kept:
        adopted, shared, slow but real, or you chose to keep it), that release
        blocklisted for the game, and the next one tried. past the attempt cap
        the wish waits for a new release"""
        if not self.db.claim_failed(dl["id"], {"error": reason, "blocklisted": 1,
                                               "skipped_by_user": 1 if by_user else 0}):
            # already handled (Try another release and the monitor at once)
            return {"outcome": "active", "download": self.db.get_download(dl["id"])}
        if dl["source"] != "torrent":
            self._stop_transfer(dl)   # a torrent leaves in _drop_failed_torrent
        self._note_failure(dl, reason, peer=not by_user)
        self._drop_failed_torrent(dl["id"], keep_files=keep_files)
        rules = self._stall_rules()
        if not by_user:
            tried = self._stall_attempts(dl)
            if rules.max_attempts and tried >= int(rules.max_attempts):
                self._wait_for_new_release(dl, tried, reason)
                return {"outcome": "failed", "reason": reason, "retry": {"outcome": "capped"},
                        "download": self.db.get_download(dl["id"])}
        logger.info("games download %s (%s) stalled: %s; trying the next release",
                    dl["id"], dl.get("release_title"), reason)
        retry = self.retry_from_next_source(dl["id"], stalled_reason=reason, by_user=by_user)
        return {
            "outcome": "retrying" if retry.get("outcome") == "grabbed" else "failed",
            "reason": reason,
            "retry": retry,
            "download": self.db.get_download(dl["id"]),
        }

    def _wait_for_new_release(self, dl: dict, tried: int, reason: str, *, by_user: bool = False) -> None:
        """every release tried stalled (or you skipped the last one): the wish
        goes back to the wishlist, saying why, and the next scheduled search
        looks again (the given-up ones are blocklisted, so only a new release
        is grabbed). the failed trigger fires once for it"""
        if by_user:
            text = ("Waiting for a new release: you skipped the last one and "
                    "there's nothing else to try")
            if tried:
                text += f" ({tried} stalled before it)"
        else:
            text = (f"Waiting for a new release: tried {tried} release{'s' if tried != 1 else ''}, "
                    f"each stalled (last: {reason})")
        if dl.get("wishlist_id") is not None:
            self.db.update_wishlist_item(dl["wishlist_id"], {
                "status": "not_found", "last_searched_at": _utc_now_iso(), "last_result": text,
            })
            self.db.reset_wish_stall_count(int(dl["wishlist_id"]))
        game_events.publish("games_download_failed", {
            "title": (self.db.get_game(int(dl.get("game_id") or 0)) or {}).get("name")
            or dl.get("release_title") or "",
            "system": dl.get("system_code") or "",
            "reason": text,
        })

    def try_another_release(self, download_id: int, *, delete_files: bool = False) -> dict[str, Any]:
        """"Try another release now": an active download is stopped and its
        release blocklisted, then the next one is grabbed (no attempt cap: you
        asked). its data is kept unless you chose to delete it. a failed one
        is retried from the next source as before; one that only couldn't be
        filed is checked again first, and left for the next release when the
        same thing is still in its way"""
        dl = self.db.get_download(download_id)
        if dl is None:
            raise ValueError(f"download {download_id} not found")
        if dl.get("status") in ("queued", "downloading"):
            return self._give_up_stalled(dl, "Skipped: you chose to try another release",
                                         keep_files=not delete_files, by_user=True)
        why = str(dl.get("verification_detail") or "")
        if self._asked_again.get(int(download_id)) != why:
            again = self._check_again(dl)
            if again is not None:
                self._asked_again[int(download_id)] = why
                return {"outcome": "checking_again", "download": again}
        retry = self.retry_from_next_source(download_id)
        if retry.get("outcome") == "grabbed" and self._asked_again.pop(int(download_id), None) is not None:
            # it isn't waiting to be filed any more: the wish's next search leaves it be
            self.db.update_download(download_id, {"verification_status": "failed"})
        return retry

    def keep_waiting(self, download_id: int, hours: float = stall.DEFAULT_SNOOZE_HOURS) -> dict | None:
        """"Keep waiting": this download isn't given up on as stalled for the
        next ``hours``; after that its clock starts again"""
        dl = self.db.get_download(download_id)
        if dl is None:
            return None
        try:
            hours = max(0.25, min(24 * 7, float(hours)))
        except (TypeError, ValueError):
            hours = float(stall.DEFAULT_SNOOZE_HOURS)
        return self.db.update_download(download_id, {
            "stall_snoozed_until": self._clock() + hours * 3600,
        })

    def allow_release_again(self, download_id: int) -> bool:
        return self.db.unblock_download(download_id)

    def clear_game_blocklist(self, game_id: int) -> int:
        return self.db.clear_game_blocklist(game_id)

    def _may_delete_files(self, dl: dict) -> bool:
        """a torrent's data may go with it only when the games side alone owns
        it: not one someone added by hand (adopted), not one another games
        download still uses, and not one a music or video download has"""
        ref = str(dl.get("client_ref") or "")
        if not ref or dl.get("adopted"):
            return False
        try:
            if self.db.client_ref_in_use(ref, int(dl["id"])):
                return False
            return not (self._shared_ref_fn or default_shared_ref_check)(ref)
        except Exception:  # noqa: BLE001 - unknown: keep the files
            logger.debug("couldn't tell who else uses torrent %s; keeping its files", ref, exc_info=True)
            return False

    def _drop_failed_torrent(self, download_id: int, *, keep_files: bool = False) -> None:
        """a failed copy is never filed, so no seeding goal would ever release
        it: it seeded in the client for good. it leaves the client, with its
        data when nothing else needs it (see _may_delete_files)"""
        dl = self.db.get_download(download_id) or {}
        ref = str(dl.get("client_ref") or "")
        if dl.get("source") != "torrent" or not ref:
            return
        delete = not keep_files and self._may_delete_files(dl)
        try:
            removed = self._torrent_remover(ref, delete_files=delete, client_id=dl.get("client_id"))
        except Exception as exc:  # noqa: BLE001 - cleanup never stops the retry
            logger.warning("failed game torrent %s not removed from the client: %s", ref, exc)
            return
        if removed:
            self.db.update_download(download_id, {"seeding_status": "released"})
            logger.info("removed failed game torrent %s (%s) from the client%s", ref,
                        dl.get("release_title"), "" if delete else ", its files kept")

    def _no_catalog(self, download_id: int, system_code: str) -> dict[str, Any]:
        """no DAT catalog for the console, and it couldn't be fetched: the
        file can't be checked, which says nothing about the file. it isn't a
        failed copy, so no other source is tried (every good copy failed the
        same way and the retries walked down to a PC remake). the download
        waits with the reason; Retry checks it again once the catalog is in"""
        return self._hold(download_id, f"No catalog for {system_code.upper()} yet, so this copy can't be checked. "
                                       "Sync the catalog (Games > Tools), then Retry.")

    def _hold(self, download_id: int, reason: str) -> dict[str, Any]:
        """something on this side is in the way (a full disk, a library folder
        that's away, no catalog): the download is kept as it is and says why.
        it isn't a failed copy, so nothing is blocked and nothing else grabbed.
        Retry and the wish's next search check the same file again"""
        self.db.update_download(download_id, {
            "status": "failed",
            "error": reason,
            "verification_status": "pending",
            "verification_detail": reason,
        })
        dl = self.db.get_download(download_id) or {}
        if dl.get("wishlist_id") is not None:
            self.db.update_wishlist_item(dl["wishlist_id"], {"status": "wanted", "last_result": reason})
        return {"outcome": "failed", "reason": reason, "download": self.db.get_download(download_id)}

    def _check_again(self, dl: dict | None) -> dict | None:
        """a held download goes back to the poll, which finds its file and
        checks and files it once more. None when it isn't one"""
        if not dl or dl.get("status") != "failed" or dl.get("verification_status") != "pending" \
                or not dl.get("verification_detail"):
            return None
        now = self._clock()
        self.db.update_download(int(dl["id"]), {
            "status": "downloading", "error": None, "verification_detail": None,
            "progress_at": now, "last_checked_at": now,
        })
        if dl.get("wishlist_id") is not None:
            self.db.update_wishlist_item(int(dl["wishlist_id"]), {
                "status": "downloading", "last_result": "Checking the finished download again"})
        return self.db.get_download(int(dl["id"]))

    def _fail_and_retry(
        self, download_id: int, reason: str, *, hash_failed: bool,
        local_path: str | Path | None = None, sha1: str | None = None, peer: bool = False,
    ) -> dict[str, Any]:
        """a failed download: never tried for its wish again (nor its
        checksum; a peer that keeps failing stops being asked), its file out
        of slskd's folder and a torrent out of the client, then the next
        candidate, through every guard"""
        status = "hash_failed" if hash_failed else "failed"
        patch: dict[str, Any] = {
            "status": status,
            "error": reason,
        }
        if hash_failed:
            patch["verification_status"] = "failed"
            patch["verification_detail"] = reason
        self.db.update_download(download_id, patch)
        failed_dl = self.db.get_download(download_id) or {}
        self._note_failure(failed_dl, reason, sha1=sha1, peer=peer or not hash_failed)
        if local_path is not None:
            self._cleanup_client_file(failed_dl, local_path)
        self._drop_failed_torrent(download_id)
        retry = self.retry_from_next_source(download_id)
        if retry.get("outcome") == "exhausted":
            # every source tried: that's the failure the trigger is for
            dl = self.db.get_download(download_id) or {}
            game_events.publish("games_download_failed", {
                "title": (self.db.get_game(int(dl.get("game_id") or 0)) or {}).get("name")
                or dl.get("release_title") or "",
                "system": dl.get("system_code") or "",
                "reason": reason,
            })
        return {
            "outcome": "retrying" if retry.get("outcome") == "grabbed" else status,
            "reason": reason,
            "retry": retry,
            "download": self.db.get_download(download_id),
        }

    def retry_from_next_source(
        self, download_id: int, *, stalled_reason: str | None = None, by_user: bool = False
    ) -> dict[str, Any]:
        """Retry a failed or hash-failed download from the next untried candidate."""
        dl = self.db.get_download(download_id)
        if dl is None:
            raise ValueError(f"download {download_id} not found")

        wishlist_id = dl.get("wishlist_id")
        with _wish_lock(wishlist_id):
            return self._retry_next(dl, stalled_reason=stalled_reason, by_user=by_user)

    def _retry_next(self, dl: dict, *, stalled_reason: str | None, by_user: bool) -> dict[str, Any]:
        wishlist_id = dl.get("wishlist_id")
        game_id = int(dl["game_id"])
        system_code = canonical_system_code(dl["system_code"])
        wish = self.db.get_wishlist_item(int(wishlist_id)) if wishlist_id is not None else None
        if wishlist_id is not None:
            # a settled wish grabs nothing more: the Zelda chains ran on for
            # hours after the wish's own game was filed
            if wish is None:
                return {"outcome": "settled", "reason": "The wish was removed"}
            if wish["status"] in ("fulfilled", "paused") or not wish["monitored"]:
                return {"outcome": "settled", "reason": f"The wish is {wish['status']}"}
            if wish.get("owned") and not dl.get("is_upgrade"):
                return {"outcome": "settled", "reason": "The game is in the library"}
            others = [r for r in self.db.active_downloads_for_wish(int(wishlist_id))
                      if int(r["id"]) != int(dl["id"])]
            discs = self.db.disc_set_games(int(wish["game_id"]))
            if others and (len(discs) <= 1 or any(int(r["game_id"]) == game_id for r in others)):
                # another download of the wish is on its way: one chain only
                return {"outcome": "already_downloading", "reason": "Another download of this wish is on its way"}

        tried = set(_load_json_list(dl.get("tried_refs_json")))
        # releases given up on for this game anywhere (a failed check, a
        # stall), and anything that failed for this wish
        blocked = self._blocked_refs(game_id, wishlist_id)
        pool_raw = _load_json_list(dl.get("candidate_pool_json"))
        pool = [GameSearchCandidate.from_dict(c) for c in pool_raw if isinstance(c, dict)]

        stop_reason: str | None = None
        for idx, cand in enumerate(pool):
            if cand.ref_key in tried or cand.ref_key in blocked:
                continue
            tried.add(cand.ref_key)
            remaining = [c.to_dict() for c in pool[idx + 1 :]]
            res = self._start_download(cand, wish, {
                "wishlist_id": wishlist_id,
                "game_id": game_id,
                "system_code": system_code,
                "source": cand.source,
                "release_title": cand.release_title,
                "indexer_id": cand.indexer_id,
                "indexer_name": cand.indexer_name,
                "download_url": cand.download_url,
                "username": cand.username,
                "filename": cand.filename,
                "size_bytes": cand.size_bytes,
                "is_set_pack": 1 if (cand.is_set_pack and allows_set_extraction(system_code)) else 0,
                "is_upgrade": 1 if dl.get("is_upgrade") else 0,
                "upgrade_reason": dl.get("upgrade_reason"),
                "status": "queued",
                "progress": 0.0,
                "candidate_pool_json": json.dumps(remaining),
                "tried_refs_json": json.dumps(sorted(tried)),
                "ref_key": cand.ref_key,
                "verification_status": "pending",
                "seeding_status": "none",
                "attempt": int(dl.get("attempt") or 1) + 1,
                "progress_at": self._clock(),
                "progress_mark": 0,
                "last_checked_at": self._clock(),
                "clock_unit": stall.UNIT_BYTES if cand.source == "torrent" else stall.UNIT_PCT,
            })
            if res.get("stop"):
                stop_reason = str(res["stop"])
                break
            new_dl = res.get("download")
            if new_dl is not None:
                if wishlist_id is not None:
                    self.db.update_wishlist_item(
                        wishlist_id,
                        {
                            "status": "downloading",
                            "last_result": f"Retrying via {cand.source}: {cand.release_title}",
                        },
                    )
                return {"outcome": "grabbed", "download": new_dl}

        if stop_reason is not None:
            # the breaker or the wish's budget: nothing more until you act
            if wishlist_id is not None and wish is not None:
                fresh = self.db.get_wishlist_item(int(wishlist_id)) or wish
                if not fresh.get("stopped_reason"):
                    self.db.update_wishlist_item(int(wishlist_id), {"status": "wanted", "last_result": stop_reason})
            return {"outcome": "stopped", "reason": stop_reason}

        if stalled_reason is not None:
            # every release left stalled: back to the wishlist until a new one
            if not by_user:
                n = self._stall_attempts(dl)
            elif dl.get("wishlist_id") is not None:
                n = self.db.stalled_attempts_for_wish(int(dl["wishlist_id"]))
            else:
                n = 0
            self._wait_for_new_release(dl, n, stalled_reason, by_user=by_user)
            return {"outcome": "exhausted", "reason": f"Waiting for a new release ({stalled_reason})"}
        # No remaining candidates — truthfully mark wishlist not_found.
        truth = (
            f"Not found — {len(tried)} candidate(s) failed "
            f"({dl.get('error') or 'no verified copy'})"
        )
        if wishlist_id is not None:
            self.db.update_wishlist_item(
                wishlist_id,
                {"status": "not_found", "last_result": truth},
            )
        return {"outcome": "exhausted", "reason": truth}

    # ── Wishlist Status Sync & Seeding Rules ────────────────────────────
    def _wanted_game_ids_for_system(self, system_code: str) -> set[int]:
        system_id = self.db.system_id_for_code(system_code)
        if system_id is None:
            return set()
        rows = self.db.list_wishlist(system_id=system_id, monitored=True)
        return {
            int(row["game_id"])
            for row in rows
            if row["status"] in ("wanted", "downloading", "not_found", "searching")
        }

    def _title_siblings(self, game_id: int) -> list[int]:
        """the other catalog entries of one title in its system: its regions,
        revisions and discs ("Chrono Cross (Japan, Asia) (Disc 1)" and
        "(USA, Canada) (Disc 2)")"""
        game = self.db.get_game(game_id)
        key = _base_title_key((game or {}).get("name"))
        if not game or not key:
            return []
        first = key.split()[0]
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT g.id, g.name FROM games g JOIN games me ON me.id = ? "
                "WHERE g.system_id = me.system_id AND g.id != me.id AND g.name LIKE ?",
                (int(game_id), f"%{first}%"),
            ).fetchall()
        return [int(r["id"]) for r in rows if _base_title_key(r["name"]) == key]

    def _reopen_unowned_fulfilled(self) -> int:
        """a wish marked fulfilled whose game isn't in the library (a wish
        settled before its file was filed, and the filing never finished) is
        wanted again, unless a download of the title is already on its way"""
        n = 0
        for wish in self.db.list_wishlist(status="fulfilled"):
            gid = int(wish["game_id"])
            if self.db.game_is_owned(gid):
                continue
            related = [gid, *self._title_siblings(gid)]
            if any(self.db.has_active_download_for_game(g) for g in related):
                continue
            self.db.update_wishlist_item(wish["id"], {
                "status": "wanted", "last_result": "Not in the library: wanted again"})
            n += 1
        return n

    def _refresh_wishlist_after_filing(self, game_id: int, *, download_id: int | None = None) -> None:
        """Apply Boulder's owned rule (full rom set) to update wishlist status.
        A disc of a multi-disc game updates the game's wish, on whichever
        disc it was made: the game is owned when every disc is. A wish closes
        once: its other downloads are stopped then."""
        wish = self.db.get_wishlist_for_game(game_id)
        discs = self.db.disc_set_games(game_id)
        if wish is None:
            for disc in discs:
                wish = self.db.get_wishlist_for_game(disc["id"])
                if wish is not None:
                    break
        if wish is None:
            # the title wished under another region (Chrono Cross wished as
            # Japan, the USA release filed): the wish moves to what was filed,
            # unless the one it's on is in the library itself. only the same
            # edition, or a stub: the Zelda wish wandered across every variant
            filed_name = (self.db.get_game(game_id) or {}).get("name")
            for sib in self._title_siblings(game_id):
                other = self.db.get_wishlist_for_game(sib)
                sib_name = (self.db.get_game(sib) or {}).get("name")
                if (other is not None and not self.db.game_is_owned(sib)
                        and (guard.same_edition(sib_name, filed_name) or not self.db.roms_for_game(sib))):
                    wish = self.db.move_wishlist_item(other["id"], game_id)
                    logger.info("games: the wish for %r follows the copy filed, game %s",
                                (self.db.get_game(sib) or {}).get("name"), game_id)
                    break
        if wish is None:
            return
        game_id = int(wish["game_id"])
        owned = self.db.game_is_owned(game_id)
        upgrade = self.upgrade_reason_for_game(
            game_id, upgrade_policy=wish.get("upgrade_policy", "verified_and_chd")
        )
        if owned and not upgrade:
            if wish["status"] != "fulfilled":
                self.db.update_wishlist_item(
                    wish["id"],
                    {"status": "fulfilled", "last_result": "Verified full ROM set filed",
                     "search_misses": 0},
                )
            stopped = self._cancel_wish_downloads(int(wish["id"]), "The wish was fulfilled", keep_id=download_id)
            if stopped:
                logger.info("games wish %s fulfilled: stopped its %s other download(s)", wish["id"], stopped)
        elif len(discs) > 1:
            have = sum(1 for d in discs if self.db.disc_is_owned(d["id"]))
            detail = f"Partial progress: {have} of {len(discs)} discs verified"
            self.db.update_wishlist_item(wish["id"], {"status": "wanted", "last_result": detail})
        else:
            roms = self.db.roms_for_game(game_id)
            owned_files = self.db.owned_files_for_game(game_id)
            detail = f"Partial progress: {len(owned_files)} of {len(roms)} ROM(s) verified"
            if wish.get("last_result") == detail:
                # a second filing that brought nothing new: grabbing again
                # brings the same part, hourly, forever. it stops and says so
                self._stop_wish(wish, f"Downloads keep filing {len(owned_files)} of {len(roms)} ROM(s): "
                                      "it needs a release with the rest")
                return
            self.db.update_wishlist_item(
                wish["id"],
                {"status": "wanted", "last_result": detail},
            )

    def _apply_post_extract_seeding(self, dl: dict, source_path: Path) -> str:
        """Apply seeding rules to a cartridge full set after selective extraction."""
        if dl["source"] == "torrent":
            cfg = self.settings.seeding_config()
            ratio_goal, time_goal_h = seed_rules.effective_goal(
                cfg, dl.get("indexer_id"), is_pack=True
            )
            if ratio_goal > 0 or time_goal_h > 0:
                return "seeding"
            if self.settings.auto_clear_extracted_sets and dl.get("client_ref"):
                delete_data = bool(self.settings.seed_remove_data and not dl.get("adopted"))
                self._torrent_remover(
                    str(dl["client_ref"]),
                    delete_files=delete_data,
                    client_id=dl.get("client_id"),
                )
                return "released"
            return "seeding" if dl.get("client_ref") else "none"

        # Usenet / non-seeding set: clear the downloaded set once extracted if enabled.
        if self.settings.auto_clear_extracted_sets:
            clear_downloaded_set_path(source_path)
            return "cleared"
        return "none"

    def _apply_post_single_seeding(self, dl: dict) -> str:
        if dl["source"] != "torrent":
            return "none"
        cfg = self.settings.seeding_config()
        ratio_goal, time_goal_h = seed_rules.effective_goal(
            cfg, dl.get("indexer_id"), is_pack=False
        )
        if ratio_goal > 0 or time_goal_h > 0:
            return "seeding"
        return "none"

    def sweep_seeding(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Release completed game torrents whose ratio or time seeding goals are met."""
        cfg = self.settings.seeding_config()
        if not seed_rules.any_goal_set(cfg):
            return {"checked": 0, "released": 0, "seeding": 0}
        now = now or datetime.now(timezone.utc)
        rows = self.db.list_seeding_downloads()
        checked = released = seeding = 0

        for dl in rows:
            checked += 1
            ref = str(dl.get("client_ref") or "")
            status = self._torrent_status_fn(ref, dl.get("client_id"))
            if status is None:
                self.db.update_download(dl["id"], {"seeding_status": "released"})
                released += 1
                continue
            reason = _seeding_goal_met(status, dl, cfg, now=now)
            if reason is None:
                seeding += 1
                continue
            delete_data = bool(self.settings.seed_remove_data and not dl.get("adopted"))
            removed = self._torrent_remover(ref, delete_files=delete_data, client_id=dl.get("client_id"))
            if removed:
                self.db.update_download(dl["id"], {"seeding_status": "released"})
                released += 1
            else:
                seeding += 1
        return {"checked": checked, "released": released, "seeding": seeding}

    # ── Active Download Polling ─────────────────────────────────────────
    def poll_active_downloads(self, *, verify_apart: bool = False) -> dict[str, Any]:
        """Poll torrent, usenet, and Soulseek transfers and drive completed ones
        into the DAT hash-verification gate (``verify_apart``: on another thread)."""
        self._verify_apart = bool(verify_apart)
        if not self._swept_interrupted_jobs:
            # once a run: rows a restart left 'running' forever
            self._swept_interrupted_jobs = True
            try:
                self.db.close_interrupted_jobs()
            except Exception:  # noqa: BLE001
                logger.exception("could not close interrupted download jobs")
        if self._first_poll_at is None:
            self._first_poll_at = self._clock()
        active = self.db.list_active_downloads()
        if not active:
            return {"polled": 0, "completed": 0, "failed": 0, "active": 0}

        slskd_transfers: list[dict[str, Any]] | None = None
        if any(dl["source"] == "soulseek" for dl in active):
            slskd_transfers = self._soulseek_list_fn()

        completed = failed = still_active = 0
        for dl in active:
            with _VERIFYING_LOCK:
                here = int(dl["id"]) in _VERIFYING_HERE
            if here:
                still_active += 1
                continue
            if dl["status"] in ("extracting", "verifying"):
                if not _interrupted(dl):
                    still_active += 1
                    continue
                # nothing in this process is verifying it: a restart cut the
                # verify off (Chrono Cross sat at "verifying" for good). the
                # client still has the file, so poll it again and verify it
                logger.info("download %s: its verify was cut off by a restart, running it again", dl["id"])
                self.db.update_download(dl["id"], {"status": "downloading"})
                dl = {**dl, "status": "downloading"}
            source = dl["source"]
            if source in ("torrent", "usenet"):
                res = self._poll_client_download(dl)
            elif source == "soulseek":
                res = self._poll_soulseek_download(dl, slskd_transfers)
            else:
                still_active += 1
                continue

            outcome = res.get("outcome")
            if outcome in {"verified_and_filed", "unchecked_and_filed"}:
                completed += 1
            elif outcome in ("failed", "hash_failed", "retrying"):
                failed += 1
            else:
                still_active += 1

        return {
            "polled": len(active),
            "completed": completed,
            "failed": failed,
            "active": still_active,
        }

    def _poll_client_download(self, dl: dict) -> dict[str, Any]:
        ref = str(dl.get("client_ref") or "")
        if not ref:
            return self._fail_and_retry(dl["id"], "Missing download client reference", hash_failed=False)
        status_fn = self._torrent_status_fn if dl["source"] == "torrent" else self._usenet_status_fn
        status = status_fn(ref, dl.get("client_id"))
        if status is None:
            return self._client_lost(dl, "The download client no longer has this download")

        state = str(getattr(status, "state", "") or "").lower()
        if state in _CLIENT_FAILED_STATES:
            err = getattr(status, "error", None) or "Download client reported an error"
            return self._fail_and_retry(dl["id"], str(err), hash_failed=False)

        raw_progress = float(getattr(status, "progress", 0.0) or 0.0)
        pct = raw_progress * 100.0 if raw_progress <= 1.0 else raw_progress
        pct = max(0.0, min(100.0, pct))
        if state not in _CLIENT_COMPLETE_STATES and pct < 100.0:
            patch: dict[str, Any] = {}
            if dl["source"] == "torrent":
                verdict = stall.judge_torrent(dl, _torrent_reading(status, pct), self._stall_rules(),
                                              self._clock())
                if verdict.give_up and self._may_give_up():
                    return self._give_up_stalled(dl, verdict.reason or "Stalled",
                                                 keep_files=verdict.keep_files)
                patch = verdict.patch
            else:
                # a job waiting in SAB's queue, or paused there, is held back by
                # the client, not stuck: a long queue never burns releases
                held = ("paused" if state == "paused"
                        else "queued" if (getattr(status, "waiting_in_queue", False) is True
                                          or getattr(status, "held_back", False) is True)
                        else None)
                why = self._judge_progress(dl, pct, "downloading", stall.USENET_MIN, held=held)
                if why:
                    return self._give_up_stalled(dl, why)
            # only while it's still active: a route may have just failed it
            self.db.update_active_download(dl["id"], {
                **patch,
                "status": "downloading",
                "progress": pct,
                "speed_bps": int(getattr(status, "download_speed", 0) or 0),
                "eta_seconds": getattr(status, "eta", None),
            })
            return {"outcome": "active"}

        if getattr(status, "moving", False) is True:
            self.db.update_download(dl["id"], {"progress": 100.0})
            return {"outcome": "active"}

        reported = getattr(status, "content_path", None) or getattr(status, "save_path", None)
        resolved = self._path_resolver(reported, dl["source"], dl.get("client_id"))
        if resolved is None or not resolved.exists():
            # Try save_path / job name if content_path wasn't set.
            job_name = getattr(status, "name", None)
            if resolved is not None and job_name and (resolved / job_name).exists():
                resolved = resolved / job_name
            else:
                self.db.update_download(dl["id"], {"progress": 100.0})
                return self._client_lost(dl, "The finished download's files are gone")
        return self._verify(dl["id"], resolved)

    def _verify(self, download_id: int, path: Path) -> dict[str, Any]:
        """check and file a finished download. the monitor hands it to a thread
        of its own (one at a time): a disc on its way to a NAS takes minutes,
        and every other download stood still meanwhile"""
        if not self._verify_apart:
            return self.verify_and_file_download(download_id, path)
        with _VERIFYING_LOCK:
            _VERIFYING_HERE.add(int(download_id))
        try:
            _VERIFY_POOL.submit(self._verify_in_turn, int(download_id), path)
        except RuntimeError:  # the server is stopping
            with _VERIFYING_LOCK:
                _VERIFYING_HERE.discard(int(download_id))
        return {"outcome": "active"}

    def _verify_in_turn(self, download_id: int, path: Path) -> None:
        try:
            dl = self.db.get_download(download_id)
            if dl and dl["status"] in ("queued", "downloading"):  # not cancelled while it waited
                self.verify_and_file_download(download_id, path)
        except Exception:
            logger.exception("games download %s: check failed", download_id)
        finally:
            with _VERIFYING_LOCK:
                _VERIFYING_HERE.discard(download_id)

    def _client_lost(self, dl: dict, why: str) -> dict[str, Any]:
        """the client no longer has the download, or its files are gone (a
        shared set cleared after another wish was filed from it). already in
        the library: it's done. otherwise it fails after the usual wait and is
        tried again, never 'downloading' forever (Mario Kart 64 sat for hours)"""
        game_id = dl.get("game_id")
        if game_id is not None and not dl.get("is_upgrade") and self.db.game_is_owned(int(game_id)):
            self.db.close_interrupted_jobs(int(dl["id"]))
            self.db.update_download(dl["id"], {
                "status": "completed",
                "progress": 100.0,
                "error": None,
                "completed_at": _utc_now_iso(),
            })
            return {"outcome": "already_owned"}
        if self._judge_progress(dl, -1.0, "gone", stall.GONE_MIN):
            return self._fail_and_retry(dl["id"], why, hash_failed=False)
        return {"outcome": "active"}

    def _poll_soulseek_download(
        self, dl: dict, transfers: list[dict[str, Any]] | None
    ) -> dict[str, Any]:
        if transfers is None:
            return {"outcome": "active"}
        uname = str(dl.get("username") or "").lower()
        fname = str(dl.get("filename") or "")
        matches = [
            t for t in transfers
            if str(t.get("username") or "").lower() == uname
            and str(t.get("filename") or "") == fname
        ]
        # the newest transfer of the file is this download's. one asked for
        # before this download began is an old one (a "Completed, Rejected"
        # left in slskd's list failed every later grab of the file at once)
        matches.sort(key=lambda t: str(t.get("requested_at") or ""), reverse=True)
        match = matches[0] if matches else None
        if match is not None and not dl.get("adopted") and _stale_transfer(match, dl):
            match = None
        if match is None:
            local = self._find_slskd_file(fname)
            if local is not None:
                return self._verify(dl["id"], local)
            return self._client_lost(dl, "Soulseek no longer has this transfer")

        state_low = str(match.get("state") or "").lower()
        bad_end = any(bad in state_low for bad in ("errored", "failed", "rejected", "timedout", "aborted", "cancelled"))
        if "succeeded" in state_low or ("completed" in state_low and not bad_end):
            local = self._find_slskd_file(fname)
            if local is not None:
                return self._verify(dl["id"], local)
            self.db.update_active_download(dl["id"], {"progress": 100.0})
            folder = self._slskd_dir()
            if folder is None or not folder.is_dir():
                # nobody's copy could be found there: another wouldn't be either
                if self._judge_progress(dl, -1.0, "gone", stall.GONE_MIN):
                    return self._hold(dl["id"], "It finished on Soulseek, but SoulSync can't open the Soulseek "
                                                "download folder. Check it in Settings, then Retry.")
                return {"outcome": "active"}
            return self._client_lost(dl, "It finished on Soulseek, but the file isn't in the download folder")
        if any(bad in state_low for bad in ("errored", "failed", "rejected", "timedout", "aborted")):
            # the peer said no: that file (and, past a few, that peer) is
            # never asked for this wish again, and no instant re-grab
            return self._fail_and_retry(dl["id"], f"Soulseek transfer {match.get('state')}",
                                        hash_failed=False, peer=True)
        if "cancelled" in state_low:
            self.db.update_download(dl["id"], {"status": "cancelled", "error": "Cancelled on Soulseek"})
            # back in the wishlist's hands: left "downloading", it was never searched again
            if dl.get("wishlist_id") is not None:
                self.db.update_wishlist_item(
                    dl["wishlist_id"], {"status": "wanted", "last_result": "Download cancelled on Soulseek"}
                )
            return {"outcome": "failed"}

        size = int(match.get("size") or 0)
        done = int(match.get("transferred") or 0)
        pct = round((done / size) * 100.0, 1) if size > 0 else 0.0
        status = "queued" if "queued" in state_low else "downloading"
        limit = stall.SOULSEEK_QUEUED_MIN if status == "queued" else stall.SOULSEEK_MIN
        stalled = self._judge_progress(dl, pct, status, limit)
        if stalled:
            return self._give_up_stalled(dl, stalled)
        self.db.update_active_download(dl["id"], {
            "status": status,
            "progress": pct,
            "speed_bps": int(match.get("speed") or 0),
        })
        return {"outcome": "active"}

    def _find_slskd_file(self, filename: str) -> Path | None:
        base_dir = self._slskd_dir()
        if base_dir is None or not base_dir.is_dir():
            return None
        parts = filename.replace("\\", "/").rsplit("/", 2)
        target_name = parts[-1]
        if not target_name:
            return None
        # slskd files a download under its remote folder's name: two peers'
        # "The Legend of Zelda.nes" are told apart there, not by name
        if len(parts) >= 2 and parts[-2]:
            in_folder = base_dir / parts[-2] / target_name
            if in_folder.is_file():
                return in_folder
        direct = base_dir / target_name
        if direct.is_file():
            return direct
        # "Game (USA) [!].nes" is a name, not a pattern
        for candidate in base_dir.rglob(glob.escape(target_name)):
            if candidate.is_file() and "incomplete" not in {p.lower() for p in candidate.parts}:
                return candidate
        return None

    def cancel_download(self, download_id: int) -> dict | None:
        dl = self.db.get_download(download_id)
        if dl is None:
            return None
        self._stop_transfer(dl)
        updated = self.db.update_download(
            download_id, {"status": "cancelled", "error": "Cancelled by user"}
        )
        if dl.get("wishlist_id") is not None:
            self.db.update_wishlist_item(
                dl["wishlist_id"], {"status": "wanted", "last_result": "Download cancelled"}
            )
        return updated


def _not_filed(exc: Any, *, verified: bool = True) -> str:
    """what a person can do something about, for a copy nothing is wrong with"""
    code = getattr(exc, "errno", None)
    text = str(exc)
    if code == errno.ENOSPC or getattr(exc, "winerror", None) == 112 or "No space left" in text:
        why = "the disk is full"
    elif isinstance(exc, PermissionError) or code in (errno.EACCES, errno.EPERM, errno.EROFS):
        why = "SoulSync isn't allowed to write to the games folder"
    else:
        why = text or type(exc).__name__
    start = "The copy is good, but it couldn't be filed" if verified else "This copy couldn't be checked"
    return f"{start}: {why}. It's kept, and tried again with the next search or with Retry."


def _stale_transfer(transfer: dict, dl: dict) -> bool:
    """an slskd transfer asked for well before this download began. only a
    stamp that says its zone counts: a local time read as UTC would call a
    fresh transfer old"""
    raw = str(transfer.get("requested_at") or "")
    if not re.search(r"(?:Z|[+-]\d{2}:?\d{2})$", raw):
        return False
    asked = _parse_ts(re.sub(r"(\.\d{6})\d+", r"\1", raw))
    began = _parse_ts(dl.get("created_at"))
    if asked is None or began is None:
        return False
    return asked < began - timedelta(minutes=2)


def _torrent_reading(status: Any, pct: float) -> stall.Reading:
    """what the stall rules need from a client's TorrentStatus"""
    size = int(getattr(status, "size", 0) or 0)
    done = getattr(status, "downloaded", None)
    if not isinstance(done, (int, float)) or done < 0:
        done = int(size * pct / 100.0) if size > 0 else 0
    if size > 0:
        done = min(int(done), size)
    state = str(getattr(status, "state", "") or "").lower()
    return stall.Reading(
        bytes_done=int(done),
        size=size,
        seeders=int(getattr(status, "seeders", 0) or 0),
        peers=int(getattr(status, "peers", 0) or 0),
        state=state,
        paused=getattr(status, "paused", False) is True or state == "paused",
        added_on=getattr(status, "added_on", None) if isinstance(getattr(status, "added_on", None),
                                                                  (int, float)) else None,
    )


def _seeding_goal_met(
    status: Any, dl: dict[str, Any], cfg: dict[str, Any], *, now: datetime
) -> str | None:
    """Pure seeding-goal evaluation mirroring ``core/video/seeding.py``."""
    ratio_goal, time_goal_h = seed_rules.effective_goal(
        cfg, dl.get("indexer_id"), is_pack=bool(dl.get("is_set_pack"))
    )
    ratio = getattr(status, "ratio", None)
    if ratio_goal and ratio is not None and float(ratio) >= ratio_goal:
        return f"ratio {float(ratio):.2f} reached {ratio_goal:.2f}"
    if time_goal_h:
        seed_sec = getattr(status, "seeding_time", None)
        if seed_sec is not None and float(seed_sec) >= time_goal_h * 3600:
            return f"seeded {int(float(seed_sec) // 3600)}h (goal {time_goal_h}h)"
        if seed_sec is None:
            raw = dl.get("completed_at") or dl.get("updated_at")
            if raw:
                try:
                    ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    age_h = max(0.0, (now - ts).total_seconds() / 3600.0)
                    if age_h >= time_goal_h:
                        return f"completed {int(age_h)}h ago (goal {time_goal_h}h)"
                except ValueError:
                    return None
    return None
