"""Games Watchlist — collect full studio/series catalogs + track retro scene & DAT updates (§4).

Supports fine-tuned GLOBAL defaults (stored in ``game_settings``) and PER-ITEM
overrides (stored in ``game_watchlist.config_json``), mirroring SoulSync's
Music and Video Watchlist settings:
  - Release types: retail, translations, hacks, homebrew, prototypes, demos,
    revisions, unlicensed (at least one must be enabled).
  - Edition preference: ``one_1g1r`` (one copy per game in region preference
    order) vs ``all_regions``.
  - Systems scope: all consoles or a chosen subset (e.g. ``["snes", "psx"]``).
  - Minimum IGDB rating, keyword exclusions (``exclude_terms``), region
    preference, upgrade policy, ``auto_wishlist``, and optional IGDB studio
    catalog discovery (``scan_igdb_catalog``).
  - Global override switch (``global_override_enabled``) + bulk reset of custom
    per-item overrides back to global defaults.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from core.games.acquisition import GamesAcquisition
from core.games.settings import parse_region_list
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_watchlist")

VALID_WATCH_KINDS = ("series", "developer", "publisher", "scene", "dat_watch")
VALID_EDITION_PREFS = ("one_1g1r", "all_regions")
VALID_UPGRADE_POLICIES = ("verified_and_chd", "verified_only", "none")

RELEASE_TYPE_KEYS = (
    "include_retail",
    "include_translations",
    "include_hacks",
    "include_homebrew",
    "include_prototypes",
    "include_demos",
    "include_revisions",
    "include_unlicensed",
)

GLOBAL_CONFIG_SETTING_KEY = "watchlist_global_config_json"

DEFAULT_RULE_CONFIG: dict[str, Any] = {
    "include_retail": True,
    "include_translations": False,
    "include_hacks": False,
    "include_homebrew": False,
    "include_prototypes": False,
    "include_demos": False,
    "include_revisions": False,
    "include_unlicensed": False,
    "edition_preference": "one_1g1r",
    "systems": [],
    "region_preference": "",
    "min_rating": 0,
    "exclude_terms": "",
    "scan_igdb_catalog": True,
    "auto_wishlist": True,
    "upgrade_policy": "verified_and_chd",
}

DEFAULT_GLOBAL_CONFIG: dict[str, Any] = {
    "global_override_enabled": False,
    **DEFAULT_RULE_CONFIG,
}

_TRANSLATION_RE = re.compile(r"\[t[+\-]|translat|\(en\)|\(english", re.IGNORECASE)
_HACK_RE = re.compile(r"\[h\d*\]|\(hack\b|\bpatched\b|\bmsu-?1\b|\brandomizer\b", re.IGNORECASE)
_HOMEBREW_RE = re.compile(r"\(homebrew\b|\(aftermarket\b|\(pd\)", re.IGNORECASE)
_PROTO_RE = re.compile(r"\(proto\b|\(prototype\b|\(beta\b|\(alpha\b|\(debug\b", re.IGNORECASE)
_DEMO_RE = re.compile(r"\(demo\b|\(kiosk\b|\(sample\b|\(promo\b|\(taikenban\b", re.IGNORECASE)
_UNLICENSED_RE = re.compile(r"\(unl\b|\(unlicensed\b|\(pirate\b", re.IGNORECASE)
_REV_RE = re.compile(r"\(rev\s*[a-z0-9]+\)|\(v\d+\.\d+\)", re.IGNORECASE)
_PAREN_TAG_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _word_matcher(target: str):
    """a test for the target as whole words in a lowercased text ("ea" is in
    "ea sports" and "electronic arts / ea", not in "team17")"""
    t = target.strip().lower()
    if not t:
        return lambda _text: False
    pat = re.compile(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])")
    return lambda text: bool(pat.search(text))


def _base_title(name: str) -> str:
    cleaned = _PAREN_TAG_RE.sub("", name or "").strip()
    return re.sub(r"\s+", " ", cleaned).casefold()


def _classify_release_flags(name: str, revision: str | None = None) -> set[str]:
    """Classify a ROM/game title into Watchlist release-type buckets."""
    text = name or ""
    flags: set[str] = set()
    if _TRANSLATION_RE.search(text):
        flags.add("translations")
    if _HACK_RE.search(text):
        flags.add("hacks")
    if _HOMEBREW_RE.search(text):
        flags.add("homebrew")
    if _PROTO_RE.search(text):
        flags.add("prototypes")
    if _DEMO_RE.search(text):
        flags.add("demos")
    if _UNLICENSED_RE.search(text):
        flags.add("unlicensed")
    if revision or _REV_RE.search(text):
        flags.add("revisions")
    # A title with none of the non-retail tags is an official retail release.
    non_retail = flags - {"revisions"}
    if not non_retail:
        flags.add("retail")
    return flags


def normalize_rule_config(raw: dict[str, Any] | None, *, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize a Games Watchlist rule config dict."""
    seed = dict(base or DEFAULT_RULE_CONFIG)
    if not isinstance(raw, dict):
        return seed

    for key in RELEASE_TYPE_KEYS:
        if key in raw:
            seed[key] = bool(raw[key])

    if "edition_preference" in raw:
        ep = str(raw.get("edition_preference") or "").strip().lower()
        if ep in VALID_EDITION_PREFS:
            seed["edition_preference"] = ep

    if "systems" in raw:
        val = raw.get("systems")
        if isinstance(val, list):
            seed["systems"] = sorted({str(s).strip().lower() for s in val if str(s or "").strip()})
        elif isinstance(val, str):
            seed["systems"] = sorted({s.strip().lower() for s in val.split(",") if s.strip()})

    if "region_preference" in raw:
        seed["region_preference"] = str(raw.get("region_preference") or "").strip()

    if "min_rating" in raw:
        try:
            seed["min_rating"] = max(0, min(99, int(raw.get("min_rating") or 0)))
        except (TypeError, ValueError):
            seed["min_rating"] = 0

    if "exclude_terms" in raw:
        seed["exclude_terms"] = str(raw.get("exclude_terms") or "").strip()

    if "scan_igdb_catalog" in raw:
        seed["scan_igdb_catalog"] = bool(raw["scan_igdb_catalog"])

    if "auto_wishlist" in raw:
        seed["auto_wishlist"] = bool(raw["auto_wishlist"])

    if "upgrade_policy" in raw:
        up = str(raw.get("upgrade_policy") or "").strip().lower()
        if up in VALID_UPGRADE_POLICIES:
            seed["upgrade_policy"] = up

    return seed


def normalize_global_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    cfg = normalize_rule_config(raw, base=DEFAULT_RULE_CONFIG)
    override = bool((raw or {}).get("global_override_enabled", False)) if isinstance(raw, dict) else False
    return {"global_override_enabled": override, **cfg}


def _passes_release_types(flags: set[str], cfg: dict[str, Any]) -> bool:
    """True when a title's release-type flags are permitted by ``cfg``."""
    non_retail_checks = (
        ("translations", "include_translations"),
        ("hacks", "include_hacks"),
        ("homebrew", "include_homebrew"),
        ("prototypes", "include_prototypes"),
        ("demos", "include_demos"),
        ("unlicensed", "include_unlicensed"),
    )
    is_special = False
    for flag, key in non_retail_checks:
        if flag in flags:
            is_special = True
            if not cfg.get(key):
                return False
    if not is_special and not cfg.get("include_retail", True):
        return False
    if "revisions" in flags and not cfg.get("include_revisions", False):
        # Under 1G1R mode we still consider revisions during dedupe; when all_regions
        # is on and include_revisions is off, skip explicit revision dumps.
        if cfg.get("edition_preference") == "all_regions":
            return False
    return True


def _passes_filters(row: dict[str, Any], cfg: dict[str, Any]) -> bool:
    """Apply systems, rating, release-type, and exclude-term filters to one candidate."""
    allowed_systems = set(cfg.get("systems") or [])
    row_sys = str(row.get("system") or "").strip().lower()
    if allowed_systems and row_sys and row_sys not in allowed_systems:
        return False

    min_rating = int(cfg.get("min_rating") or 0)
    if min_rating > 0:
        rating = row.get("rating")
        if rating is None or float(rating) < min_rating:
            return False

    name = str(row.get("name") or "")
    name_low = name.casefold()
    raw_excludes = str(cfg.get("exclude_terms") or "")
    if raw_excludes:
        terms = [t.strip().casefold() for t in raw_excludes.split(",") if t.strip()]
        if any(t in name_low for t in terms):
            return False

    flags = _classify_release_flags(name, row.get("revision"))
    return _passes_release_types(flags, cfg)


def _dedupe_1g1r(rows: list[dict[str, Any]], region_order: list[str]) -> list[dict[str, Any]]:
    """Collapse regional/revision duplicates to one preferred entry per (system, base_title)."""
    order_low = [r.casefold() for r in region_order]

    def rank(row: dict[str, Any]) -> tuple[int, int, str]:
        reg = str(row.get("region") or "").casefold()
        reg_rank = len(order_low)
        for idx, pref in enumerate(order_low):
            if pref and pref in reg:
                reg_rank = idx
                break
        # Prefer newer revision over base if same region, non-proto over proto
        rev = str(row.get("revision") or "")
        return (reg_rank, 0 if rev else 1, str(row.get("name") or "").casefold())

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        key = (str(row.get("system") or "").lower(), _base_title(str(row.get("name") or "")))
        grouped.setdefault(key, []).append(row)

    winners: list[dict[str, Any]] = []
    for candidates in grouped.values():
        candidates.sort(key=rank)
        winners.append(candidates[0])
    return winners


class GamesWatchlist:
    """CRUD, global/per-item configuration, and matching engine for Games Watchlist."""

    def __init__(self, db: GamesDatabase, acquisition: GamesAcquisition):
        self.db = db
        self.acquisition = acquisition

    # ── Global Watchlist Settings ───────────────────────────────────────
    def get_global_config(self) -> dict[str, Any]:
        raw_str = self.db.get_setting(GLOBAL_CONFIG_SETTING_KEY)
        parsed = None
        if raw_str:
            try:
                parsed = json.loads(raw_str)
            except ValueError:
                parsed = None
        cfg = normalize_global_config(parsed)
        with self.db.connect() as conn:
            custom_count = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM game_watchlist WHERE config_json IS NOT NULL AND config_json != ''"
                ).fetchone()["n"]
            )
        return {**cfg, "custom_watch_count": custom_count}

    def save_global_config(self, body: dict[str, Any]) -> dict[str, Any]:
        cfg = normalize_global_config(body)
        if not any(cfg[k] for k in RELEASE_TYPE_KEYS):
            raise ValueError("Select at least one release type (e.g. Retail Releases)")
        self.db.set_setting(GLOBAL_CONFIG_SETTING_KEY, json.dumps(cfg))
        return self.get_global_config()

    def reset_custom_watches(self) -> int:
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE game_watchlist SET config_json = NULL WHERE config_json IS NOT NULL AND config_json != ''"
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def effective_config_for(self, watch: dict[str, Any], global_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        """Resolve the active rule config for one watch (respecting global override)."""
        gcfg = global_cfg or self.get_global_config()
        if gcfg.get("global_override_enabled") or not watch.get("has_custom_config"):
            resolved = normalize_rule_config(gcfg)
        else:
            resolved = normalize_rule_config(watch.get("config"), base=gcfg)

        # Item-level system_code / region_preference / auto_wishlist columns still apply when unset in config
        if watch.get("system_code") and not resolved.get("systems"):
            resolved["systems"] = [str(watch["system_code"]).strip().lower()]
        if watch.get("region_preference") and not resolved.get("region_preference"):
            resolved["region_preference"] = str(watch["region_preference"]).strip()
        if not gcfg.get("global_override_enabled"):
            resolved["auto_wishlist"] = bool(watch.get("auto_wishlist", resolved["auto_wishlist"]))
        return resolved

    # ── Watch CRUD ──────────────────────────────────────────────────────
    def add_watch(
        self,
        *,
        kind: str,
        target: str,
        system_code: str | None = None,
        game_id: int | None = None,
        region_preference: str | None = None,
        auto_wishlist: bool = True,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_kind = str(kind or "").strip().lower()
        if clean_kind not in VALID_WATCH_KINDS:
            raise ValueError(f"unsupported watch kind: {kind!r}")
        clean_target = str(target or "").strip()
        if not clean_target:
            raise ValueError("a watch target is required")
        sys_code = str(system_code or "").strip().lower()
        if game_id is not None and self.db.get_game(int(game_id)) is None:
            raise ValueError(f"game {game_id} not found")

        cfg_json = None
        if isinstance(config, dict):
            norm = normalize_rule_config(config, base=self.get_global_config())
            if not any(norm[k] for k in RELEASE_TYPE_KEYS):
                raise ValueError("Select at least one release type")
            cfg_json = json.dumps(norm)

        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_watchlist "
                "(kind, target, system_code, game_id, region_preference, auto_wishlist, config_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(kind, target, system_code) DO UPDATE SET "
                "game_id = COALESCE(excluded.game_id, game_watchlist.game_id), "
                "region_preference = COALESCE(excluded.region_preference, game_watchlist.region_preference), "
                "auto_wishlist = excluded.auto_wishlist, "
                "config_json = COALESCE(excluded.config_json, game_watchlist.config_json)",
                (
                    clean_kind,
                    clean_target,
                    sys_code,
                    int(game_id) if game_id is not None else None,
                    region_preference.strip() if region_preference else None,
                    1 if auto_wishlist else 0,
                    cfg_json,
                ),
            )
            row = conn.execute(
                "SELECT * FROM game_watchlist WHERE kind = ? AND target = ? AND system_code = ?",
                (clean_kind, clean_target, sys_code),
            ).fetchone()
            conn.commit()
        return _format_watch_row(dict(row))

    def get_watch(self, watch_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM game_watchlist WHERE id = ?", (int(watch_id),)).fetchone()
        return _format_watch_row(dict(row)) if row else None

    def update_watch(self, watch_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_watch(watch_id)
        if existing is None:
            return None

        updates: list[str] = []
        params: list[Any] = []

        if "auto_wishlist" in patch:
            updates.append("auto_wishlist = ?")
            params.append(1 if patch["auto_wishlist"] else 0)

        if "region_preference" in patch:
            rp = str(patch.get("region_preference") or "").strip() or None
            updates.append("region_preference = ?")
            params.append(rp)

        if "system_code" in patch or "system" in patch:
            sc = str(patch.get("system_code") or patch.get("system") or "").strip().lower()
            updates.append("system_code = ?")
            params.append(sc)

        if patch.get("use_global_defaults") is True or patch.get("config") is None and "config" in patch:
            updates.append("config_json = NULL")
        elif isinstance(patch.get("config"), dict):
            norm = normalize_rule_config(patch["config"], base=self.get_global_config())
            if not any(norm[k] for k in RELEASE_TYPE_KEYS):
                raise ValueError("Select at least one release type")
            updates.append("config_json = ?")
            params.append(json.dumps(norm))
            # Sync top-level auto_wishlist/region_preference for easy display
            if "auto_wishlist" not in patch:
                updates.append("auto_wishlist = ?")
                params.append(1 if norm["auto_wishlist"] else 0)
            if "region_preference" not in patch:
                updates.append("region_preference = ?")
                params.append(norm["region_preference"] or None)

        if not updates:
            return existing

        params.append(int(watch_id))
        with self.db.connect() as conn:
            conn.execute(f"UPDATE game_watchlist SET {', '.join(updates)} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM game_watchlist WHERE id = ?", (int(watch_id),)).fetchone()
            conn.commit()
        return _format_watch_row(dict(row)) if row else None

    def list_watches(self, *, kind: str | None = None, system_code: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM game_watchlist WHERE 1=1"
        params: list[Any] = []
        if kind:
            sql += " AND kind = ?"
            params.append(str(kind).strip().lower())
        if system_code:
            sql += " AND (system_code = ? OR system_code = '')"
            params.append(str(system_code).strip().lower())
        sql += " ORDER BY created_at DESC, id DESC"
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_format_watch_row(dict(r)) for r in rows]

    def remove_watch(self, watch_id: int) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM game_watchlist WHERE id = ?", (int(watch_id),))
            conn.commit()
            return cur.rowcount > 0

    # ── Matching & Scanning ─────────────────────────────────────────────
    def match_watch(
        self,
        watch: dict[str, Any],
        *,
        effective_cfg: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Find local catalog games matching one watch rule after applying fine-tuned filters."""
        cfg = effective_cfg or self.effective_config_for(watch)
        kind = watch["kind"]
        target = watch["target"].lower()
        sys_code = watch.get("system_code") or None
        sys_id = self.db.system_id_for_code(sys_code) if sys_code else None
        if sys_code and sys_id is None:
            return []

        with self.db.connect() as conn:
            sql = (
                "SELECT g.id, g.name, g.region, g.revision, s.code AS system, "
                "m.developer, m.publisher, m.rating "
                "FROM games g "
                "JOIN game_systems s ON s.id = g.system_id "
                "LEFT JOIN game_metadata m ON m.game_id = g.id "
                "WHERE 1=1"
            )
            params: list[Any] = []
            if sys_id is not None:
                sql += " AND g.system_id = ?"
                params.append(sys_id)
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

        # whole words: a substring took publisher "EA" for "Team17" and series
        # "Mario" for anything with "Marion" in it, and auto-wishlisted them
        has = _word_matcher(target)
        matches: list[dict[str, Any]] = []
        for row in rows:
            name_low = (row["name"] or "").lower()
            dev_low = (row.get("developer") or "").lower()
            pub_low = (row.get("publisher") or "").lower()
            matched = False
            if kind == "series" and has(name_low):
                matched = True
            elif kind == "developer" and has(dev_low):
                matched = True
            elif kind == "publisher" and has(pub_low):
                matched = True
            elif kind == "dat_watch" and has(name_low):
                matched = True
            elif kind == "scene":
                if watch.get("game_id") is not None and int(row["id"]) == int(watch["game_id"]):
                    matched = True
                elif has(name_low):
                    matched = True
            if matched and _passes_filters(row, cfg):
                matches.append(row)

        if cfg.get("edition_preference", "one_1g1r") == "one_1g1r" and len(matches) > 1:
            region_str = cfg.get("region_preference") or self.acquisition.settings.region_preference_order
            matches = _dedupe_1g1r(matches, parse_region_list(region_str))

        return matches

    def _discover_igdb_company_games(
        self,
        watch: dict[str, Any],
        cfg: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Optionally pull matching retro titles directly from IGDB for developer/publisher watches."""
        if not cfg.get("scan_igdb_catalog", True):
            return []
        if watch.get("kind") not in ("developer", "publisher"):
            return []
        if not cfg.get("include_retail", True):
            return []
        settings = self.acquisition.settings
        if not (settings.igdb_client_id and settings.igdb_client_secret):
            return []
        try:
            from core.games.igdb import IGDBClient, PLATFORM_ID_TO_SYSTEM

            data = IGDBClient(settings.igdb_client_id, settings.igdb_client_secret).get_company(
                watch["target"], limit=60
            )
        except Exception as exc:
            logger.debug("IGDB watchlist discovery skipped for %r: %s", watch.get("target"), exc)
            return []
        if not data:
            return []

        wanted_role = watch["kind"]
        allowed_systems = set(cfg.get("systems") or [])
        if watch.get("system_code"):
            allowed_systems.add(str(watch["system_code"]).strip().lower())

        out: list[dict[str, Any]] = []
        for g in data.get("games") or []:
            roles = g.get("company_roles") or []
            if wanted_role not in roles:
                continue
            retro_codes = [
                PLATFORM_ID_TO_SYSTEM[int(pid)]
                for pid in (g.get("platforms") or [])
                if int(pid) in PLATFORM_ID_TO_SYSTEM
            ]
            if not retro_codes:
                continue
            if allowed_systems:
                retro_codes = [c for c in retro_codes if c in allowed_systems]
                if not retro_codes:
                    continue
            candidate = {
                "igdb_id": g.get("igdb_id"),
                "name": g.get("name") or "",
                "system": retro_codes[0],
                "rating": g.get("rating"),
                "cover_url": g.get("cover_url"),
                "developer": g.get("developer"),
                "publisher": g.get("publisher"),
                "release_date": g.get("release_date"),
                "revision": None,
            }
            if _passes_filters(candidate, cfg):
                out.append(candidate)
        return out

    def scan_and_wishlist(
        self,
        *,
        system_code: str | None = None,
        watch_id: int | None = None,
    ) -> dict[str, Any]:
        """Evaluate all (or one) watch rules and auto-wishlist missing matching games."""
        if watch_id is not None:
            one = self.get_watch(watch_id)
            watches = [one] if one is not None else []
        else:
            watches = self.list_watches(system_code=system_code)

        global_cfg = self.get_global_config()
        now = _utc_now()
        wishlisted_new = 0
        total_matches = 0

        for watch in watches:
            eff = self.effective_config_for(watch, global_cfg=global_cfg)
            matches = self.match_watch(watch, effective_cfg=eff)
            igdb_extra = self._discover_igdb_company_games(watch, eff)

            seen_local_keys = {
                (str(m.get("system") or "").lower(), _base_title(str(m.get("name") or "")))
                for m in matches
            }
            new_igdb = [
                g
                for g in igdb_extra
                if (g["system"], _base_title(g["name"])) not in seen_local_keys
            ]

            watch_match_total = len(matches) + len(new_igdb)
            total_matches += watch_match_total
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE game_watchlist SET last_matched_at = ?, last_match_count = ? WHERE id = ?",
                    (now, watch_match_total, int(watch["id"])),
                )
                conn.commit()
            if not eff.get("auto_wishlist", True):
                continue

            region_pref = eff.get("region_preference") or None
            upgrade_policy = eff.get("upgrade_policy") or "verified_and_chd"

            for game in matches:
                if self.db.game_is_owned(game["id"]):
                    continue
                if self.db.get_wishlist_for_game(game["id"]) is not None:
                    continue
                try:
                    self.acquisition.add_wishlist_item(
                        game["id"],
                        region_preference=region_pref,
                        monitored=True,
                        upgrade_policy=upgrade_policy,
                    )
                    wishlisted_new += 1
                except ValueError as exc:
                    logger.debug("Skipping watchlist auto-wishlist for %s: %s", game["name"], exc)

            # Auto-wishlist IGDB-discovered studio games not yet in local DATs
            for ig in new_igdb:
                try:
                    from core.games.catalog_match import canonical_system, resolve_catalog_game
                    from core.games.igdb import PLATFORM_LABELS
                    from core.games.systems import dat_source_for, get_system_spec

                    sys_code = canonical_system(ig["system"])
                    # the catalog game it is, when the catalog has it: a stub
                    # never verifies and its wish is never fulfilled
                    found = resolve_catalog_game(self.db, ig["name"], sys_code,
                                                 region_prefs=self.acquisition.settings.region_preference_list)
                    if found is not None:
                        if not self.db.game_is_owned(found) and self.db.get_wishlist_for_game(found) is None:
                            self.acquisition.add_wishlist_item(
                                int(found),
                                region_preference=region_pref,
                                monitored=True,
                                upgrade_policy=upgrade_policy,
                            )
                            wishlisted_new += 1
                        continue

                    spec_alias = {"gamecube": "gc", "dreamcast": "dc"}.get(sys_code, sys_code)
                    spec = get_system_spec(spec_alias) or get_system_spec(sys_code)
                    sys_name = spec.name if spec else PLATFORM_LABELS.get(sys_code, sys_code.upper())
                    system_id = self.db.upsert_system(
                        sys_code, sys_name, dat_source=dat_source_for(spec.code if spec else sys_code)
                    )
                    clean_name = ig["name"].strip()
                    with self.db.connect() as conn:
                        existing = conn.execute(
                            "SELECT id FROM games WHERE system_id = ? AND name = ?",
                            (system_id, clean_name),
                        ).fetchone()
                        if existing is not None:
                            gid = int(existing["id"])
                        else:
                            cur = conn.execute(
                                "INSERT INTO games (system_id, name, catalog_source) VALUES (?, ?, 'wishlist')",
                                (system_id, clean_name),
                            )
                            gid = int(cur.lastrowid)
                        if ig.get("igdb_id") is not None or ig.get("cover_url"):
                            conn.execute(
                                "INSERT INTO game_metadata "
                                "(game_id, igdb_id, name, cover_url, developer, publisher, release_date, rating, enrichment_state) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending') "
                                "ON CONFLICT(game_id) DO UPDATE SET "
                                "cover_url = COALESCE(game_metadata.cover_url, excluded.cover_url), "
                                "developer = COALESCE(game_metadata.developer, excluded.developer), "
                                "publisher = COALESCE(game_metadata.publisher, excluded.publisher), "
                                "release_date = COALESCE(game_metadata.release_date, excluded.release_date), "
                                "rating = COALESCE(game_metadata.rating, excluded.rating)",
                                (
                                    gid,
                                    int(ig["igdb_id"]) if ig.get("igdb_id") is not None else None,
                                    clean_name,
                                    ig.get("cover_url"),
                                    ig.get("developer"),
                                    ig.get("publisher"),
                                    ig.get("release_date"),
                                    ig.get("rating"),
                                ),
                            )
                        conn.commit()
                    if self.db.game_is_owned(gid) or self.db.get_wishlist_for_game(gid) is not None:
                        continue
                    self.acquisition.add_wishlist_item(
                        gid,
                        region_preference=region_pref,
                        monitored=True,
                        upgrade_policy=upgrade_policy,
                    )
                    wishlisted_new += 1
                except Exception as exc:
                    logger.debug("Skipping IGDB watchlist add for %s: %s", ig.get("name"), exc)

        return {
            "watches_checked": len(watches),
            "matches_found": total_matches,
            "wishlisted_new": wishlisted_new,
        }


def _format_watch_row(row: dict[str, Any]) -> dict[str, Any]:
    raw_cfg = row.pop("config_json", None)
    parsed_cfg = None
    if isinstance(raw_cfg, str) and raw_cfg.strip():
        try:
            loaded = json.loads(raw_cfg)
            if isinstance(loaded, dict):
                parsed_cfg = normalize_rule_config(loaded)
        except ValueError:
            parsed_cfg = None
    row["auto_wishlist"] = bool(row.get("auto_wishlist"))
    row["system_code"] = row.get("system_code") or None
    row["config"] = parsed_cfg
    row["has_custom_config"] = parsed_cfg is not None
    return row
