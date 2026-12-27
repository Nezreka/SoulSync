"""looks for Now Playing that people here made and share with everyone here.

a skin is a small file of names and colours, nothing that runs: the app reads
it (android: core/player/.../skins/Skin.kt) and says no to one it doesn't
know. here it's only kept, with who it's from. what a phone wears is that
phone's own business, taking one makes a copy there.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Dict, List

TABLE = "player_shared_skins"
MAX_SKINS = 30
MAX_NAME = 40
MAX_PARTS = 24
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_WORD = re.compile(r"[a-z][a-z0-9_-]{0,23}")
# "#1A2B3C", "$main*0.7", "#0B0320@0.75"
_COLOUR = re.compile(r"[#$][A-Za-z0-9.@*+-]{1,31}")

_ready: set = set()


class SkinError(ValueError):
    """what was wrong with it, in words for a person"""


def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                profile_id INTEGER NOT NULL,
                id TEXT NOT NULL,
                name TEXT NOT NULL,
                skin_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (profile_id, id)
            )""")
        conn.commit()
    _ready.add(key)


def _word(v: Any, what: str) -> str:
    if not isinstance(v, str) or not _WORD.fullmatch(v):
        raise SkinError(f"{what} isn't one a skin can have")
    return v


def _colour(v: Any) -> str:
    if not isinstance(v, str) or not _COLOUR.fullmatch(v):
        raise SkinError("one of its colours isn't a colour")
    return v


def _number(v: Any, lo: float, hi: float, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise SkinError(f"{what} goes from {lo:g} to {hi:g}")
    return v


def clean(skin_id: Any, raw: Any) -> Dict[str, Any]:
    """only what a skin has, or why not"""
    if not isinstance(skin_id, str) or not _ID.fullmatch(skin_id):
        raise SkinError("a skin's id is up to 40 small letters, numbers and dashes")
    if not isinstance(raw, dict):
        raise SkinError("that isn't a skin")
    name = " ".join(raw["name"].split()) if isinstance(raw.get("name"), str) else ""
    if not 0 < len(name) <= MAX_NAME:
        raise SkinError(f"a skin's name is 1 to {MAX_NAME} letters")
    back = raw.get("back") if isinstance(raw.get("back"), dict) else {}
    colours = back.get("colors")
    if not isinstance(colours, list) or not 0 < len(colours) <= 4:
        raise SkinError("a background has 1 to 4 colours")
    parts = raw.get("parts") if isinstance(raw.get("parts"), dict) else {}
    if len(parts) > MAX_PARTS:
        raise SkinError(f"a skin has at most {MAX_PARTS} parts")
    return {
        "id": skin_id,
        "name": name,
        "v": int(_number(raw.get("v", 1), 1, 99, "the version")),
        "stage": _word(raw.get("stage", "cover"), "its stage"),
        "back": {"kind": _word(back.get("kind", "blur"), "its background"), "colors": [_colour(c) for c in colours],
                 "dim": _number(back.get("dim", 0.62), 0, 1, "dim"), "grain": back.get("grain") is True},
        "ink": _colour(raw.get("ink", "#FFFFFF")),
        "accent": _colour(raw.get("accent", "$main+0.25")),
        "seek": _word(raw.get("seek", "wave"), "its seek bar"),
        "font": _word(raw.get("font", "sans"), "its font"),
        "corner": int(_number(raw.get("corner", 22), 0, 200, "corners")),
        "parts": {_word(k, "one of its parts"): _colour(v) for k, v in parts.items()},
    }


def shared(db: Any) -> List[Dict[str, Any]]:
    """everyone's, the newest first: {profile_id, skin}"""
    ensure_schema(db)
    out = []
    with db._get_connection() as conn:
        for pid, sid, raw in conn.execute(
                f"SELECT profile_id, id, skin_json FROM {TABLE} ORDER BY updated_at DESC, profile_id, id"):
            try:
                out.append({"profile_id": int(pid), "skin": clean(sid, json.loads(raw))})
            except ValueError:
                continue  # an older version's: not shown rather than half read
    return out


def share(db: Any, profile_id: int, skin_id: Any, raw: Any) -> Dict[str, Any]:
    """one for everyone here, or a change to it"""
    skin = clean(skin_id, raw)
    ensure_schema(db)
    with db._get_connection() as conn:
        have = {r[0] for r in conn.execute(f"SELECT id FROM {TABLE} WHERE profile_id = ?", (int(profile_id),))}
        if skin["id"] not in have and len(have) >= MAX_SKINS:
            raise SkinError(f"you share {MAX_SKINS} skins already: stop sharing one first")
        conn.execute(
            f"INSERT INTO {TABLE} (profile_id, id, name, skin_json, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id, id) DO UPDATE SET name = excluded.name, "
            "skin_json = excluded.skin_json, updated_at = excluded.updated_at",
            (int(profile_id), skin["id"], skin["name"], json.dumps(skin), time.time()))
        conn.commit()
    return skin


def unshare(db: Any, profile_id: int, skin_id: str) -> bool:
    """who took it keeps their copy"""
    ensure_schema(db)
    with db._get_connection() as conn:
        gone = conn.execute(f"DELETE FROM {TABLE} WHERE profile_id = ? AND id = ?",
                            (int(profile_id), str(skin_id))).rowcount
        conn.commit()
    return bool(gone)
