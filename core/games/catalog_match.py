"""A title from anywhere (IGDB, the watchlist, the Get dialog) to the catalog
game it is: the DAT entry the wishlist, the search and the verification all
work from.

Before this a wish from search landed on a "wishlist stub": a game row with
no ROMs, made whenever the catalog lookup missed. It missed often: IGDB says
"The Legend of Zelda: The Wind Waker", the Redump DAT says "Legend of Zelda,
The - The Wind Waker (USA)", and the lookup asked for a name that STARTS with
the IGDB title. IGDB also says ``gamecube`` where the catalog says ``gc``, so
the stub went into a second, empty GameCube system, every GameCube download
was checked against that empty catalog and failed. A stub never becomes
owned, so a stub wish was never fulfilled: Twisted Metal downloaded, verified
and filed fourteen times.

``resolve_catalog_game`` matches on the title's words (a leading or trailing
"The" ignored, ":" and " - " alike, punctuation and case ignored), skips
demos, kiosk and preview discs, prototypes and betas unless the title asks
for one, picks Disc 1 of a disc set, and takes the region by preference.
``repair_stub_wishes`` moves a stub's wish (and its downloads in flight) onto
the catalog game it is, once the catalog has it.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from core.games.organization import clean_game_title
from core.games.systems import get_system_spec
from utils.logging_config import get_logger

logger = get_logger("games_catalog_match")

_NOT_THE_GAME = re.compile(
    r"\((?:[^)]*\b)?(?:demo|kiosk|preview|sample|beta|proto(?:type)?|trial|taikenban|lodgenet|"
    r"debug|press disc|promo)\b[^)]*\)",
    re.IGNORECASE,
)
_DISC = re.compile(r"\(Disc\s*(\d+)\)", re.IGNORECASE)


def canonical_system(code: Any) -> str:
    """the catalog's code for a system name from anywhere (gamecube -> gc)"""
    raw = str(code or "").strip().lower()
    spec = get_system_spec(raw)
    return spec.code if spec is not None else raw


def title_key(name: Any) -> tuple:
    """the words that say which game a name is: DAT tags in brackets dropped,
    "X, The - Y" and "The X: Y" alike, punctuation, "the" and case ignored"""
    base = clean_game_title(str(name or ""))
    base = base.replace("&", " and ")
    words = re.findall(r"[a-z0-9]+", re.sub(r"['’]", "", base.lower()))
    # "the" and "and"/"&" move around between sources ("Ocarina of Time &
    # Master Quest", "... - Master Quest"): they never tell two games apart
    return tuple(w for w in words if w not in ("the", "and"))


def _wants_special(name: str) -> bool:
    return bool(_NOT_THE_GAME.search(str(name or "")))


def _disc_number(name: str) -> int:
    m = _DISC.search(str(name or ""))
    return int(m.group(1)) if m else 0


def resolve_catalog_game(db, name: str, system_code: str, *,
                         region_prefs: Optional[Iterable[str]] = None) -> Optional[int]:
    """the catalog game (with ROMs) a title is, in its system, or None"""
    from core.games.service import _catalog_pick_rank

    key = title_key(name)
    if not key:
        return None
    code = canonical_system(system_code)
    prefs = [str(r).strip().lower() for r in (region_prefs or []) if str(r).strip()]
    if not prefs:
        # no order given: the default one. with none, "Chrono Cross (Japan,
        # Asia)" and "(USA, Canada)" tied on every rank and the lower id won
        from core.games.settings import DEFAULT_REGION_PREFERENCE, parse_region_list

        prefs = [r.lower() for r in parse_region_list(DEFAULT_REGION_PREFERENCE)]
    with db.connect() as conn:
        system = conn.execute("SELECT id FROM game_systems WHERE code = ?", (code,)).fetchone()
        if system is None:
            return None
        # the title's first word narrows the read; the key decides
        rows = conn.execute(
            "SELECT g.id, g.name, g.region, g.revision FROM games g "
            "WHERE g.system_id = ? AND g.name LIKE ? "
            "AND EXISTS (SELECT 1 FROM game_roms r WHERE r.game_id = g.id)",
            (int(system[0]), f"%{key[0]}%"),
        ).fetchall()
    wants_special = _wants_special(name)
    exact, prefixed = [], []
    for row in rows:
        if _wants_special(row[1]) and not wants_special:
            continue
        have = title_key(row[1])
        hit = {"game_id": int(row[0]), "name": row[1], "region": row[2],
               "revision": row[3], "system": code}
        if have == key:
            exact.append(hit)
        elif len(have) == len(key) + 1 and have[1:] == key:
            # one word in front: the publisher Redump names ("Nickelodeon
            # SpongeBob SquarePants - ...") and IGDB leaves off
            prefixed.append(hit)
    matches = exact or prefixed
    if not matches:
        return None
    # a disc set is wished by its first disc
    first_disc = [m for m in matches if _disc_number(m["name"]) in (0, 1)]
    pool = first_disc or matches
    pool.sort(key=lambda m: _catalog_pick_rank(m, code, prefs))
    return int(pool[0]["game_id"])


def _merge_alias_systems(conn) -> int:
    """stub games filed under an alias code (gamecube) move into the
    catalog's system (gc); the empty alias system goes"""
    moved = 0
    for alias_id, alias_code in conn.execute("SELECT id, code FROM game_systems").fetchall():
        code = canonical_system(alias_code)
        if code == alias_code:
            continue
        target = conn.execute("SELECT id FROM game_systems WHERE code = ?", (code,)).fetchone()
        if target is None:
            continue
        cur = conn.execute(
            "UPDATE games SET system_id = ? WHERE system_id = ? "
            "AND name NOT IN (SELECT name FROM games WHERE system_id = ?)",
            (int(target[0]), int(alias_id), int(target[0])))
        moved += cur.rowcount or 0
        left = conn.execute("SELECT COUNT(*) FROM games WHERE system_id = ?", (int(alias_id),)).fetchone()[0]
        if not left:
            conn.execute("DELETE FROM game_systems WHERE id = ?", (int(alias_id),))
    return moved


def repair_stub_wishes(db, *, region_prefs: Optional[Iterable[str]] = None) -> dict:
    """wishes on a stub (a game with no ROMs) move to the catalog game they
    are, when the catalog has it now. Returns {"moved", "systems_merged"}."""
    with db.connect() as conn:
        merged = _merge_alias_systems(conn)
        stubs = conn.execute(
            "SELECT w.id AS wish_id, g.id AS game_id, g.name, s.code FROM game_wishlist w "
            "JOIN games g ON g.id = w.game_id JOIN game_systems s ON s.id = g.system_id "
            "WHERE NOT EXISTS (SELECT 1 FROM game_roms r WHERE r.game_id = g.id)"
        ).fetchall()
        conn.commit()
    moved = 0
    for wish_id, stub_id, name, code in stubs:
        target = resolve_catalog_game(db, name, code, region_prefs=region_prefs)
        if target is None or int(target) == int(stub_id):
            continue
        with db.connect() as conn:
            taken = conn.execute("SELECT id FROM game_wishlist WHERE game_id = ?", (int(target),)).fetchone()
            if taken is not None:
                # the catalog game is already wished: the stub's wish is the same wish
                conn.execute("DELETE FROM game_wishlist WHERE id = ?", (int(wish_id),))
            else:
                conn.execute("UPDATE game_wishlist SET game_id = ? WHERE id = ?", (int(target), int(wish_id)))
            # downloads still on their way verify against the right catalog
            conn.execute(
                "UPDATE game_downloads SET game_id = ? WHERE game_id = ? "
                "AND status NOT IN ('completed', 'hash_failed', 'failed', 'cancelled')",
                (int(target), int(stub_id)))
            # the stub's IGDB metadata (cover, summary) fills what the catalog game lacks
            meta = conn.execute("SELECT * FROM game_metadata WHERE game_id = ?", (int(stub_id),)).fetchone()
            if meta is not None and conn.execute(
                    "SELECT 1 FROM game_metadata WHERE game_id = ?", (int(target),)).fetchone() is None:
                cols = [k for k in meta.keys() if k != "game_id"]
                conn.execute(
                    f"INSERT INTO game_metadata (game_id, {', '.join(cols)}) "
                    f"SELECT ?, {', '.join(cols)} FROM game_metadata WHERE game_id = ?",
                    (int(target), int(stub_id)))
            conn.commit()
        moved += 1
        logger.info("games: the wish for %r is on the catalog game now (stub %s -> %s)", name, stub_id, target)
    return {"moved": moved, "systems_merged": merged}


__all__ = ["canonical_system", "repair_stub_wishes", "resolve_catalog_game", "title_key"]
