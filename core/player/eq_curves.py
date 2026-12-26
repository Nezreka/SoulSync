"""a profile's own equalizer curves: a name, a preamp and up to 32 bands, each
a kind, a frequency, a gain and a width (#3059). kept here so a headphone's
file loaded at the desk is in the list on the phone too.

which curve is on is each device's own: another device has other headphones.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Dict, List

TABLE = "player_eq_curves"
KINDS = ("peak", "lowshelf", "highshelf", "lowpass", "highpass", "notch")
MAX_CURVES = 60
MAX_FILTERS = 32
MAX_NAME = 80
_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

_ready: set = set()


class CurveError(ValueError):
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
                curve_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (profile_id, id)
            )""")
        conn.commit()
    _ready.add(key)


def _number(v: Any, lo: float, hi: float, digits: int, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise CurveError(f"{what} must be a number")
    if not lo <= v <= hi:
        raise CurveError(f"{what} must be from {lo:g} to {hi:g}")
    return round(float(v), digits)


def _band(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise CurveError("a band is {on, kind, freq, gain, q}")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise CurveError(f"a band's kind is one of {', '.join(KINDS)}")
    return {
        "on": raw.get("on") is not False,
        "kind": kind,
        "freq": _number(raw.get("freq"), 10, 22000, 1, "a band's freq"),
        "gain": _number(raw.get("gain", 0), -30, 30, 2, "a band's gain"),
        "q": _number(raw.get("q"), 0.1, 20, 3, "a band's q"),
    }


def clean(curve_id: Any, raw: Any) -> Dict[str, Any]:
    if not isinstance(curve_id, str) or not _ID.match(curve_id):
        raise CurveError("a curve's id is up to 40 letters, numbers, - and _")
    if not isinstance(raw, dict):
        raise CurveError("expected {name, preampDb, filters}")
    name = raw.get("name")
    name = " ".join(name.split())[:MAX_NAME] if isinstance(name, str) else ""
    if not name:
        raise CurveError("give the curve a name")
    bands = raw.get("filters")
    if not isinstance(bands, list) or len(bands) > MAX_FILTERS:
        raise CurveError(f"a curve has at most {MAX_FILTERS} bands")
    return {
        "id": curve_id,
        "name": name,
        "preampDb": _number(raw.get("preampDb", 0), -40, 12, 2, "the preamp"),
        "filters": [_band(b) for b in bands],
    }


def curves(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    """the profile's curves by name"""
    ensure_schema(db)
    out = []
    with db._get_connection() as conn:
        for cid, raw in conn.execute(
                f"SELECT id, curve_json FROM {TABLE} WHERE profile_id = ? ORDER BY name COLLATE NOCASE, id",
                (int(profile_id),)):
            try:
                out.append(clean(cid, json.loads(raw)))
            except ValueError:
                continue  # an older version's: not shown rather than half read
    return out


def save(db: Any, profile_id: int, curve_id: Any, raw: Any) -> Dict[str, Any]:
    """a new curve, or a change to one"""
    curve = clean(curve_id, raw)
    ensure_schema(db)
    with db._get_connection() as conn:
        have = {r[0] for r in conn.execute(f"SELECT id FROM {TABLE} WHERE profile_id = ?", (int(profile_id),))}
        if curve["id"] not in have and len(have) >= MAX_CURVES:
            raise CurveError(f"{MAX_CURVES} curves are saved already: delete one first")
        conn.execute(
            f"INSERT INTO {TABLE} (profile_id, id, name, curve_json, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id, id) DO UPDATE SET name = excluded.name, "
            "curve_json = excluded.curve_json, updated_at = excluded.updated_at",
            (int(profile_id), curve["id"], curve["name"], json.dumps(curve), time.time()))
        conn.commit()
    return curve


def delete(db: Any, profile_id: int, curve_id: str) -> bool:
    ensure_schema(db)
    with db._get_connection() as conn:
        gone = conn.execute(f"DELETE FROM {TABLE} WHERE profile_id = ? AND id = ?",
                            (int(profile_id), str(curve_id))).rowcount
        conn.commit()
    return bool(gone)
