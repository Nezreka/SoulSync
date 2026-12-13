"""Games Watchlist — follows things that still move in a retro catalog (§4).

Supports all three watch categories from docs/design-games.md §4:
  (a) ``series`` / ``developer`` / ``publisher``: matches enriched catalog
      games (IGDB developer/publisher or title series prefix) and automatically
      wishlists missing entries.
  (b) ``scene``: follows a game for fan translations, ROM hacks, or homebrew
      (e.g. watching a Japanese exclusive for its English translation).
  (c) ``dat_watch``: watches DAT updates for newly surfaced dumps (prototypes,
      revisions, redumps) matching a keyword/system and wishlists them on DAT
      ingest or scan.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from core.games.acquisition import GamesAcquisition
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_watchlist")

VALID_WATCH_KINDS = ("series", "developer", "publisher", "scene", "dat_watch")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GamesWatchlist:
    """CRUD and catalog-matching engine for the games watchlist."""

    def __init__(self, db: GamesDatabase, acquisition: GamesAcquisition):
        self.db = db
        self.acquisition = acquisition

    def add_watch(
        self,
        *,
        kind: str,
        target: str,
        system_code: str | None = None,
        game_id: int | None = None,
        region_preference: str | None = None,
        auto_wishlist: bool = True,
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

        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_watchlist "
                "(kind, target, system_code, game_id, region_preference, auto_wishlist) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(kind, target, system_code) DO UPDATE SET "
                "game_id = COALESCE(excluded.game_id, game_watchlist.game_id), "
                "region_preference = COALESCE(excluded.region_preference, game_watchlist.region_preference), "
                "auto_wishlist = excluded.auto_wishlist",
                (
                    clean_kind,
                    clean_target,
                    sys_code,
                    int(game_id) if game_id is not None else None,
                    region_preference.strip() if region_preference else None,
                    1 if auto_wishlist else 0,
                ),
            )
            row = conn.execute(
                "SELECT * FROM game_watchlist WHERE kind = ? AND target = ? AND system_code = ?",
                (clean_kind, clean_target, sys_code),
            ).fetchone()
            conn.commit()
        return _format_watch_row(dict(row))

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

    def match_watch(self, watch: dict[str, Any]) -> list[dict[str, Any]]:
        """Find catalog games matching one watch rule."""
        kind = watch["kind"]
        target = watch["target"].lower()
        sys_code = watch.get("system_code") or None
        sys_id = self.db.system_id_for_code(sys_code) if sys_code else None
        if sys_code and sys_id is None:
            return []

        with self.db.connect() as conn:
            sql = (
                "SELECT g.id, g.name, g.region, g.revision, s.code AS system, "
                "m.developer, m.publisher "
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

        matches: list[dict[str, Any]] = []
        for row in rows:
            name_low = (row["name"] or "").lower()
            dev_low = (row.get("developer") or "").lower()
            pub_low = (row.get("publisher") or "").lower()
            if kind == "series" and target in name_low:
                matches.append(row)
            elif kind == "developer" and target in dev_low:
                matches.append(row)
            elif kind == "publisher" and target in pub_low:
                matches.append(row)
            elif kind == "dat_watch" and target in name_low:
                matches.append(row)
            elif kind == "scene":
                if watch.get("game_id") is not None and int(row["id"]) == int(watch["game_id"]):
                    matches.append(row)
                elif target in name_low:
                    matches.append(row)
        return matches

    def scan_and_wishlist(self, *, system_code: str | None = None) -> dict[str, Any]:
        """Evaluate every watch rule and auto-wishlist missing matching games."""
        watches = self.list_watches(system_code=system_code)
        now = _utc_now()
        wishlisted_new = 0
        total_matches = 0

        for watch in watches:
            matches = self.match_watch(watch)
            total_matches += len(matches)
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE game_watchlist SET last_matched_at = ?, last_match_count = ? WHERE id = ?",
                    (now, len(matches), int(watch["id"])),
                )
                conn.commit()
            if not watch["auto_wishlist"]:
                continue
            for game in matches:
                if self.db.game_is_owned(game["id"]):
                    continue
                if self.db.get_wishlist_for_game(game["id"]) is not None:
                    continue
                try:
                    self.acquisition.add_wishlist_item(
                        game["id"],
                        region_preference=watch.get("region_preference"),
                        monitored=True,
                    )
                    wishlisted_new += 1
                except ValueError as exc:
                    logger.debug("Skipping watchlist auto-wishlist for %s: %s", game["name"], exc)

        return {
            "watches_checked": len(watches),
            "matches_found": total_matches,
            "wishlisted_new": wishlisted_new,
        }


def _format_watch_row(row: dict[str, Any]) -> dict[str, Any]:
    row["auto_wishlist"] = bool(row.get("auto_wishlist"))
    row["system_code"] = row.get("system_code") or None
    return row
