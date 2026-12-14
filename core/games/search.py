"""Games acquisition search across Prowlarr (torrent/usenet) and Soulseek (slskd).

Mirrors ``core/video/prowlarr_search.py`` and ``core/video/slskd_search.py``:
reuses SoulSync's shared ``ProwlarrClient``, ``slskd_throttle``, and
``config_manager`` (read-only) without modifying any music or video module.

Cartridge vs disc strategy (docs/design-games.md §5):
- **Cartridge systems** (SNES, NES, GBA, N64, Genesis, ...): runs single-title
  queries AND cartridge full-set queries (No-Intro sets) so the pipeline can
  grab a full set and extract only wanted titles.
- **Disc systems** (PS1/PS2/GameCube/Dreamcast/Saturn/Sega CD/PSP): runs
  single-title queries ONLY. Redump full sets are hundreds of GB to TBs and
  are explicitly rejected.
- **Soulseek (slskd)**: first-class acquisition source alongside Prowlarr
  torrent and usenet; candidates enter the exact same ranker and downstream
  DAT hash-verification gate.
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

import requests

from core.games.organization import clean_game_title
from core.games.systems import (
    allows_set_extraction,
    is_disc_system,
    is_system_excluded,
    newznab_categories_for,
    search_aliases_for,
    valid_extensions_for,
)
from core.slskd_throttle import note_rate_limited, reserve_search_slot
from utils.logging_config import get_logger

logger = get_logger("games_search")

_UNSAFE_EXTS = frozenset({
    ".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".lnk", ".ps1",
    ".vbs", ".js", ".jar", ".sh", ".dll", ".apk", ".dmg", ".pkg",
})

_SET_PACK_RE = re.compile(
    r"(?i)\b(?:no[-.\s_]?intro|redump|rom\s*set|romset|full\s*set|complete\s*set|"
    r"complete\s*rom|goodset|good(?:snes|nes|gba|gbx|n64|gen)|all\s*roms|"
    r"1g1r\s*(?:set|pack|collection)|full\s*collection|mega\s*pack)\b"
)

_BAD_DUMP_TITLE_RE = re.compile(r"\[(?:b\d*|h[^\]]*|t\d*|T[+-][^\]]*)\]", re.IGNORECASE)
_CHD_HINT_RE = re.compile(r"(?i)(?:\.chd\b|\bchd\b)")
_ISO_HINT_RE = re.compile(r"(?i)(?:\.(?:iso|bin|cue|img|gdi|gcm)\b|\b(?:iso|bin/cue|bin\+cue)\b)")
_RVZ_HINT_RE = re.compile(r"(?i)(?:\.rvz\b|\brvz\b)")

_REGION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("USA", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:USA|US|U)(?:\b[^)]*)?\)|\[(?:USA|U)\]|\bNTSC-U\b|\bUSA\b)")),
    ("World", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:World|W)(?:\b[^)]*)?\)|\[W\]|\bWorld\b)")),
    ("Europe", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:Europe|EUR|EU|E)(?:\b[^)]*)?\)|\[(?:EUR|E)\]|\bPAL\b|\bEurope\b)")),
    ("Japan", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:Japan|JPN|JP|J)(?:\b[^)]*)?\)|\[(?:JPN|J)\]|\bNTSC-J\b|\bJapan\b)")),
    ("Australia", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:Australia|AUS)(?:\b[^)]*)?\)|\bAustralia\b)")),
    ("Korea", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:Korea|KOR)(?:\b[^)]*)?\)|\bKorea\b)")),
)

_SEARCH_PUNCT_RE = re.compile(r"[:;/\\|?!*\"<>,()\[\]{}#~^+=@]+")
_SLSKD_MIN_GAP_SECONDS = 2.0
_SLSKD_DEFAULT_WAIT_SECONDS = 12.0


@dataclass
class GameSearchCandidate:
    """One normalized release candidate from Prowlarr (torrent/usenet) or Soulseek."""

    source: str
    release_title: str
    ref_key: str
    size_bytes: int = 0
    download_url: str | None = None
    magnet_url: str | None = None
    indexer_id: int | None = None
    indexer_name: str | None = None
    username: str | None = None
    filename: str | None = None
    seeders: int = 0
    peer_score: float = 0.0
    is_set_pack: bool = False
    region: str | None = None
    format_hint: str | None = None
    score: float = 0.0
    accepted: bool = True
    reject_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> GameSearchCandidate:
        return cls(
            source=str(raw.get("source") or "torrent"),
            release_title=str(raw.get("release_title") or ""),
            ref_key=str(raw.get("ref_key") or ""),
            size_bytes=int(raw.get("size_bytes") or 0),
            download_url=raw.get("download_url"),
            magnet_url=raw.get("magnet_url"),
            indexer_id=int(raw["indexer_id"]) if raw.get("indexer_id") is not None else None,
            indexer_name=raw.get("indexer_name"),
            username=raw.get("username"),
            filename=raw.get("filename"),
            seeders=int(raw.get("seeders") or 0),
            peer_score=float(raw.get("peer_score") or 0.0),
            is_set_pack=bool(raw.get("is_set_pack")),
            region=raw.get("region"),
            format_hint=raw.get("format_hint"),
            score=float(raw.get("score") or 0.0),
            accepted=bool(raw.get("accepted", True)),
            reject_reason=raw.get("reject_reason"),
        )


def search_words(text: str) -> str:
    raw = " ".join(str(text or "").split())
    return " ".join(_SEARCH_PUNCT_RE.sub(" ", raw).split()) or raw


def detect_set_pack(title: str) -> bool:
    """True when a release title describes a multi-game ROM set / pack."""
    return bool(_SET_PACK_RE.search(str(title or "")))


def detect_region(title: str) -> str | None:
    """Best-effort region tag extraction from a release title or filename."""
    text = str(title or "")
    for region_name, pattern in _REGION_PATTERNS:
        if pattern.search(text):
            return region_name
    return None


def detect_format_hint(title: str, filename: str | None = None) -> str | None:
    combined = f"{title or ''} {filename or ''}"
    if _CHD_HINT_RE.search(combined):
        return "chd"
    if _RVZ_HINT_RE.search(combined):
        return "rvz"
    if _ISO_HINT_RE.search(combined):
        return "iso"
    ext = _ext_of(filename or title)
    if ext in (".zip", ".7z", ".rar"):
        return "archive"
    if ext:
        return "rom"
    return None


def _ext_of(name: str | None) -> str:
    text = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    if "." not in text:
        return ""
    return "." + text.rsplit(".", 1)[-1].lower()


def is_unsafe_filename(name: str | None) -> bool:
    return _ext_of(name) in _UNSAFE_EXTS


def _title_tokens(text: str) -> set[str]:
    cleaned = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())
    return {tok for tok in cleaned.split() if len(tok) >= 2}


def _title_matches_game(release_title: str, game_name: str, system_code: str) -> bool:
    """Check whether a single-title release plausibly refers to the wanted game."""
    clean = clean_game_title(game_name)
    wanted = _title_tokens(clean)
    if not wanted:
        return True
    have = _title_tokens(release_title)
    overlap = wanted & have
    # Require strong token overlap (all tokens for short 1-2 word titles, >=75% for longer).
    if len(wanted) <= 2:
        return overlap == wanted
    return (len(overlap) / len(wanted)) >= 0.75


def _set_matches_system(release_title: str, system_code: str, system_name: str | None = None) -> bool:
    """Check whether a cartridge full-set release names the target system."""
    low = str(release_title or "").lower()
    aliases = search_aliases_for(system_code, system_name)
    for alias in aliases:
        token = alias.lower().strip()
        if not token:
            continue
        if len(token) <= 3:
            if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", low):
                return True
        elif token in low:
            return True
    return False


def build_search_queries(
    game_name: str,
    system_code: str,
    *,
    system_name: str | None = None,
    region_preferences: list[str] | None = None,
    prefer_chd: bool = False,
    include_set_queries: bool = True,
) -> list[dict[str, Any]]:
    """Build ordered search queries for one game.

    Each returned item is ``{"query": str, "is_set_query": bool}``.
    Disc systems NEVER emit full-set queries (docs/design-games.md §5).
    """
    clean = search_words(clean_game_title(game_name))
    aliases = search_aliases_for(system_code, system_name)
    primary_alias = aliases[0] if aliases else system_code.upper()
    queries: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(q: str, *, is_set: bool = False) -> None:
        norm = " ".join(q.split()).strip()
        key = norm.lower()
        if norm and key not in seen:
            seen.add(key)
            queries.append({"query": norm, "is_set_query": is_set})

    if is_disc_system(system_code):
        _add(f"{clean} {primary_alias}")
        if prefer_chd:
            _add(f"{clean} {primary_alias} CHD")
        if region_preferences:
            _add(f"{clean} {primary_alias} {region_preferences[0]}")
        _add(clean)
        return queries

    # Cartridge system: single-title queries + full-set queries for set extraction.
    _add(f"{clean} {primary_alias}")
    if region_preferences:
        _add(f"{clean} {primary_alias} {region_preferences[0]}")
    _add(clean)
    if include_set_queries and allows_set_extraction(system_code):
        _add(f"No-Intro {system_name or primary_alias}", is_set=True)
        _add(f"{primary_alias} No-Intro", is_set=True)
        _add(f"{primary_alias} ROM Set", is_set=True)
    return queries


def evaluate_and_rank_candidates(
    candidates: list[GameSearchCandidate],
    *,
    game_name: str,
    system_code: str,
    system_name: str | None = None,
    game_region: str | None = None,
    region_preferences: list[str] | None = None,
    disc_format_preference: str = "chd",
    upgrade_reason: str | None = None,
    tried_refs: set[str] | None = None,
    source_priority: list[str] | None = None,
) -> list[GameSearchCandidate]:
    """Filter and rank candidates across Prowlarr and Soulseek.

    Pure function (no I/O): enforces cartridge-vs-disc set rules, unsafe-file
    rejection, region preference order, CHD-over-ISO preference/upgrades, and
    blocklisted/already-tried candidate skipping.
    """
    tried = tried_refs or set()
    prefs = [r.lower() for r in (region_preferences or [])]
    if game_region and game_region.lower() not in prefs:
        prefs.append(game_region.lower())
    disc = is_disc_system(system_code)
    can_set = allows_set_extraction(system_code)
    excluded = is_system_excluded(system_code)

    deduped: list[GameSearchCandidate] = []
    seen_refs: set[str] = set()

    for raw in candidates:
        cand = GameSearchCandidate.from_dict(raw.to_dict())
        if not cand.ref_key:
            cand.ref_key = f"{cand.source}:{cand.download_url or cand.filename or cand.release_title}"
        if cand.ref_key in seen_refs:
            continue
        seen_refs.add(cand.ref_key)

        cand.is_set_pack = cand.is_set_pack or detect_set_pack(cand.release_title)
        if cand.region is None:
            cand.region = detect_region(cand.release_title) or detect_region(cand.filename or "")
        if cand.format_hint is None:
            cand.format_hint = detect_format_hint(cand.release_title, cand.filename)

        if excluded:
            cand.accepted = False
            cand.reject_reason = f"system {system_code!r} is excluded from SoulSync Games scope"
            deduped.append(cand)
            continue

        if cand.ref_key in tried:
            cand.accepted = False
            cand.reject_reason = "already tried in a previous attempt"
            deduped.append(cand)
            continue

        if is_unsafe_filename(cand.filename) or is_unsafe_filename(cand.release_title):
            cand.accepted = False
            cand.reject_reason = "unsafe executable file extension"
            deduped.append(cand)
            continue

        if _BAD_DUMP_TITLE_RE.search(cand.release_title) or _BAD_DUMP_TITLE_RE.search(cand.filename or ""):
            cand.accepted = False
            cand.reject_reason = "title carries bad-dump, hack, trainer, or translation tag"
            deduped.append(cand)
            continue

        if cand.is_set_pack:
            if disc or not can_set:
                cand.accepted = False
                cand.reject_reason = (
                    "Redump/full-set packs are disabled for disc systems — single-title search only"
                )
                deduped.append(cand)
                continue
            if not _set_matches_system(cand.release_title, system_code, system_name):
                cand.accepted = False
                cand.reject_reason = "ROM set release does not match target system"
                deduped.append(cand)
                continue
        else:
            if not _title_matches_game(cand.release_title, game_name, system_code):
                cand.accepted = False
                cand.reject_reason = "release title does not match wanted game"
                deduped.append(cand)
                continue

        if upgrade_reason == "iso_to_chd" and cand.format_hint != "chd":
            cand.accepted = False
            cand.reject_reason = "upgrade requires CHD format over ISO"
            deduped.append(cand)
            continue

        # ── Scoring ─────────────────────────────────────────────────────
        score = 50.0
        # Region preference scoring.
        if cand.region:
            reg_low = cand.region.lower()
            if reg_low in prefs:
                idx = prefs.index(reg_low)
                score += max(5.0, 35.0 - idx * 8.0)
            elif prefs:
                score -= 10.0
        elif cand.is_set_pack:
            # Full sets typically include all regions; slight base preference when
            # single-title matches exist, but still very viable.
            score += 12.0

        # Disc format scoring (CHD preferred over ISO when configured).
        if disc:
            if disc_format_preference == "chd":
                if cand.format_hint == "chd":
                    score += 25.0
                elif cand.format_hint == "rvz":
                    score += 20.0
                elif cand.format_hint == "iso":
                    score += 5.0
            elif disc_format_preference == "iso" and cand.format_hint == "iso":
                score += 20.0

        # Cartridge single-ROM vs No-Intro full-set balance:
        # Both are valid; direct single-ROM match gets a small speed bonus when
        # available, while a well-seeded No-Intro set ranks strongly too.
        if not cand.is_set_pack:
            score += 10.0
        else:
            if "no-intro" in cand.release_title.lower():
                score += 10.0

        # Source health (seeders for torrent, peer_score for Soulseek, reliable for usenet).
        if cand.source == "torrent":
            score += min(15.0, cand.seeders * 0.5)
        elif cand.source == "usenet":
            score += 10.0
        elif cand.source == "soulseek":
            score += min(15.0, cand.peer_score)

        # User download-source hierarchy priority (Settings -> Downloads -> Sources -> Games).
        if source_priority:
            prio = [s.lower() for s in source_priority]
            if cand.source in prio:
                idx = prio.index(cand.source)
                score += (len(prio) - idx) * 18.0

        cand.accepted = True
        cand.reject_reason = None
        cand.score = round(score, 2)
        deduped.append(cand)

    deduped.sort(key=lambda c: (1 if c.accepted else 0, c.score, c.seeders, c.peer_score), reverse=True)
    return deduped


# ── Live Prowlarr adapter (reuses core.prowlarr_client.ProwlarrClient) ───────
def _prowlarr_indexer_ids() -> list[int]:
    from core.settings import config_manager

    raw = str(config_manager.get("prowlarr.indexer_ids", "") or "").strip()
    return [int(p) for p in (x.strip() for x in raw.split(",")) if p.isdigit()]


def search_prowlarr(
    queries: list[dict[str, Any]],
    system_code: str,
    *,
    sources: list[str] | None = None,
    prowlarr_client=None,
    interactive: bool = False,
) -> tuple[list[GameSearchCandidate], list[str]]:
    """Query Prowlarr for torrent and/or usenet game releases.

    Returns ``(candidates, errors)``. Never raises on network/config errors.
    """
    wanted_protocols = {s for s in (sources or ["torrent", "usenet"]) if s in ("torrent", "usenet")}
    if not wanted_protocols:
        return [], []
    if prowlarr_client is None:
        from core.prowlarr_client import ProwlarrClient

        prowlarr_client = ProwlarrClient()
    if not prowlarr_client.is_configured():
        return [], ["Prowlarr is not configured"]

    cats = newznab_categories_for(system_code)
    indexer_ids = _prowlarr_indexer_ids()
    candidates: list[GameSearchCandidate] = []
    errors: list[str] = []

    # In interactive UI searches (Get Modal), cap queries and stop as soon as we
    # have solid matches so the modal responds in seconds instead of running 4+
    # sequential multi-indexer Prowlarr sweeps.
    single_qs = [q for q in queries if not q.get("is_set_query")]
    set_qs = [q for q in queries if q.get("is_set_query")]
    if interactive:
        run_queries = single_qs[:2] + set_qs[:1]
        per_query_timeout = 18
        max_wait = 8.0
    else:
        run_queries = queries
        per_query_timeout = 25
        max_wait = 15.0

    single_hits = 0
    for q_idx, q_spec in enumerate(run_queries):
        query_text = q_spec["query"]
        is_set_query = bool(q_spec.get("is_set_query"))
        if not is_set_query and single_hits >= (3 if interactive else 8):
            continue
        if is_set_query and interactive and single_hits >= 3:
            continue
        # On the fallback single-title query when the first query returned 0
        # protocol matches, drop strict category filtering so indexers that
        # classify retro ROMs under Other/PC Games still return hits.
        use_cats = [] if (not is_set_query and q_idx > 0 and single_hits == 0) else cats
        try:
            raw_results = prowlarr_client._search_sync(
                query_text,
                use_cats,
                indexer_ids,
                50,
                "search",
                [],
                per_query_timeout,
                max_wait,
                True,
            )
        except Exception as exc:
            logger.warning("Prowlarr games search failed for %r: %s", query_text, exc)
            errors.append(f"Prowlarr search error for {query_text!r}: {exc}")
            continue

        for item in raw_results or []:
            protocol = str(getattr(item, "protocol", "") or "").strip().lower()
            if protocol not in wanted_protocols:
                continue
            title = str(getattr(item, "title", "") or "").strip()
            if not title:
                continue
            dl_url = getattr(item, "download_url", None) or None
            magnet = getattr(item, "magnet_url", None) or None
            if not dl_url and not magnet:
                continue
            guid = str(getattr(item, "guid", "") or dl_url or magnet or title)
            is_pack = is_set_query or detect_set_pack(title)
            if not is_pack:
                single_hits += 1
            candidates.append(
                GameSearchCandidate(
                    source=protocol,
                    release_title=title,
                    ref_key=f"{protocol}:{guid}",
                    size_bytes=int(getattr(item, "size", 0) or 0),
                    download_url=dl_url or magnet,
                    magnet_url=magnet,
                    indexer_id=getattr(item, "indexer_id", None),
                    indexer_name=getattr(item, "indexer", None),
                    seeders=int(getattr(item, "seeders", 0) or 0),
                    is_set_pack=is_pack,
                )
            )
    return candidates, errors


# ── Live Soulseek (slskd) adapter (reuses shared soulseek.* config + throttle)
def _slskd_conn() -> tuple[str, dict[str, str]]:
    from core.settings import config_manager

    base = str(config_manager.get("soulseek.slskd_url", "") or "").rstrip("/")
    key = config_manager.get("soulseek.api_key", "") or ""
    headers = {"Accept": "application/json"}
    if key:
        headers["X-API-Key"] = key
    return base, headers


def _peer_score(free_slots: Any, upload_speed: Any, queue_length: Any) -> float:
    try:
        slots = int(free_slots or 0)
        speed = int(upload_speed or 0)
        queue = int(queue_length or 0)
    except (TypeError, ValueError):
        return 0.0
    score = 5.0 if slots > 0 else 1.0
    if speed >= 1_000_000:
        score += 6.0
    elif speed >= 200_000:
        score += 3.0
    elif speed > 0:
        score += 1.0
    if queue > 50:
        score -= 4.0
    elif queue > 10:
        score -= 1.5
    return max(0.0, score)


def parse_slskd_responses(
    responses: list[dict[str, Any]], system_code: str
) -> list[GameSearchCandidate]:
    """Convert slskd search responses into normalized ``GameSearchCandidate``s. Pure."""
    valid_exts = valid_extensions_for(system_code, include_archives=True)
    out: list[GameSearchCandidate] = []
    for resp in responses or []:
        if not isinstance(resp, dict):
            continue
        username = str(resp.get("username") or "").strip()
        if not username:
            continue
        pscore = _peer_score(
            resp.get("hasFreeUploadSlot"),
            resp.get("uploadSpeed"),
            resp.get("queueLength"),
        )
        for f in resp.get("files") or []:
            if not isinstance(f, dict):
                continue
            filename = str(f.get("filename") or "").strip()
            if not filename or is_unsafe_filename(filename):
                continue
            ext = _ext_of(filename)
            if valid_exts and ext not in valid_exts:
                continue
            base = filename.replace("\\", "/").rsplit("/", 1)[-1]
            stem = base.rsplit(".", 1)[0] if "." in base else base
            out.append(
                GameSearchCandidate(
                    source="soulseek",
                    release_title=stem,
                    ref_key=f"soulseek:{username}:{filename}",
                    size_bytes=int(f.get("size", 0) or 0),
                    username=username,
                    filename=filename,
                    peer_score=pscore,
                    is_set_pack=detect_set_pack(base),
                    format_hint=detect_format_hint(base, filename),
                )
            )
    return out


def search_soulseek(
    queries: list[dict[str, Any]],
    system_code: str,
    *,
    http_session=None,
    poll_seconds: float = 5.0,
    interactive: bool = False,
) -> tuple[list[GameSearchCandidate], list[str]]:
    """Search Soulseek (slskd) for matching game ROM/disc files.

    Reuses the shared ``core.slskd_throttle`` budget so games searches never
    storm slskd alongside music/video searches.
    """
    base, headers = _slskd_conn()
    if not base:
        return [], ["Soulseek (slskd) is not configured"]

    http = http_session or requests
    candidates: list[GameSearchCandidate] = []
    errors: list[str] = []

    # Soulseek works best with single-title queries (not full-set torrent packs).
    single_queries = [q for q in queries if not q.get("is_set_query")][:2]
    max_wait = 6.0 if interactive else _SLSKD_DEFAULT_WAIT_SECONDS
    for q_spec in single_queries:
        if candidates:
            break
        query_text = q_spec["query"]
        slot = reserve_search_slot(_SLSKD_MIN_GAP_SECONDS, max_wait_seconds=max_wait)
        if slot is None:
            errors.append("Soulseek search skipped — shared slskd rate-limit budget busy")
            break
        wait = slot - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            create = http.post(
                f"{base}/api/v0/searches",
                json={"searchText": query_text},
                headers=headers,
                timeout=10,
            )
            if getattr(create, "status_code", 0) == 429:
                note_rate_limited()
                errors.append("Soulseek rate-limited (HTTP 429)")
                break
            create.raise_for_status()
            search_id = (create.json() or {}).get("id")
            if not search_id:
                continue
            deadline = time.monotonic() + max(0.5, float(poll_seconds))
            responses: list[dict[str, Any]] = []
            while time.monotonic() < deadline:
                time.sleep(min(0.8, max(0.1, deadline - time.monotonic())))
                resp = http.get(
                    f"{base}/api/v0/searches/{search_id}/responses",
                    headers=headers,
                    timeout=10,
                )
                if getattr(resp, "ok", False):
                    data = resp.json()
                    if isinstance(data, list) and data:
                        parsed = parse_slskd_responses(data, system_code)
                        if parsed:
                            responses = data
                            break
            candidates.extend(parse_slskd_responses(responses, system_code))
        except Exception as exc:
            logger.warning("Soulseek games search failed for %r: %s", query_text, exc)
            errors.append(f"Soulseek search error for {query_text!r}: {exc}")
    return candidates, errors


def search_all_sources(
    *,
    game_name: str,
    system_code: str,
    system_name: str | None = None,
    game_region: str | None = None,
    region_preferences: list[str] | None = None,
    disc_format_preference: str = "chd",
    upgrade_reason: str | None = None,
    sources: list[str] | None = None,
    tried_refs: set[str] | None = None,
    interactive: bool = False,
    prowlarr_searcher: Callable[..., tuple[list[GameSearchCandidate], list[str]]] | None = None,
    soulseek_searcher: Callable[..., tuple[list[GameSearchCandidate], list[str]]] | None = None,
) -> dict[str, Any]:
    """Run Prowlarr + Soulseek search and return ranked candidates + diagnostics."""
    active_sources = list(sources or ["torrent", "usenet", "soulseek"])
    prefer_chd = disc_format_preference == "chd" or upgrade_reason == "iso_to_chd"
    queries = build_search_queries(
        game_name,
        system_code,
        system_name=system_name,
        region_preferences=region_preferences,
        prefer_chd=prefer_chd,
    )

    raw_candidates: list[GameSearchCandidate] = []
    errors: list[str] = []

    if any(s in ("torrent", "usenet") for s in active_sources):
        if prowlarr_searcher is not None:
            cands, errs = prowlarr_searcher(queries, system_code, sources=active_sources)
        else:
            cands, errs = search_prowlarr(
                queries, system_code, sources=active_sources, interactive=interactive
            )
        raw_candidates.extend(cands)
        errors.extend(errs)

    if "soulseek" in active_sources:
        if soulseek_searcher is not None:
            cands, errs = soulseek_searcher(queries, system_code)
        else:
            cands, errs = search_soulseek(queries, system_code, interactive=interactive)
        raw_candidates.extend(cands)
        errors.extend(errs)

    ranked = evaluate_and_rank_candidates(
        raw_candidates,
        game_name=game_name,
        system_code=system_code,
        system_name=system_name,
        game_region=game_region,
        region_preferences=region_preferences,
        disc_format_preference=disc_format_preference,
        upgrade_reason=upgrade_reason,
        tried_refs=tried_refs,
        source_priority=active_sources,
    )
    accepted = [c for c in ranked if c.accepted]
    rejected = [c for c in ranked if not c.accepted]
    return {
        "queries": queries,
        "candidates": ranked,
        "accepted": accepted,
        "rejected": rejected,
        "errors": errors,
    }
