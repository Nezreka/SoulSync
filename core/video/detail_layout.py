"""How a profile likes its movie and show pages laid out (#2498).

The cinematic page (a tall backdrop, the big title or logo, the whole story
and every detail) stays the default. A profile that manages its library more
than it browses can pick a compact page instead, or set each part on its own:
the backdrop's height, the title's size, the story shown, folded to a few
lines or hidden, and the extra details (ratings, awards, crew, links) shown
or hidden. Movies and shows are set apart. Kept per profile in the video
settings table, so it follows the profile from device to device.
"""

from __future__ import annotations

import json
from typing import Any, Dict

KINDS = ("movie", "show")

CHOICES: Dict[str, tuple] = {
    "backdrop": ("full", "tall", "medium", "short"),
    "title": ("large", "medium", "small"),
    "overview": ("full", "clamped", "hidden"),
    "details": ("shown", "hidden"),
}

# the three looks, each a set of the choices above. standard is the page as
# it always was
PRESETS: Dict[str, Dict[str, str]] = {
    "expanded": {"backdrop": "full", "title": "large", "overview": "full", "details": "shown"},
    "standard": {"backdrop": "tall", "title": "large", "overview": "clamped", "details": "shown"},
    "compact": {"backdrop": "short", "title": "small", "overview": "hidden", "details": "hidden"},
}

DEFAULT_KIND = dict(PRESETS["standard"], layout="standard")


def _kind(raw: Any) -> Dict[str, str]:
    raw = raw if isinstance(raw, dict) else {}
    layout = raw.get("layout") if raw.get("layout") in PRESETS or raw.get("layout") == "custom" else "standard"
    out = dict(PRESETS.get(layout) or PRESETS["standard"])
    for key, allowed in CHOICES.items():
        if raw.get(key) in allowed:
            out[key] = raw[key]
    # a preset whose parts were changed is the profile's own mix, and a mix
    # that lands on a preset is that preset
    out["layout"] = next((name for name, parts in PRESETS.items()
                          if all(out[k] == parts[k] for k in CHOICES)), "custom")
    return out


def normalize(raw: Any) -> Dict[str, Dict[str, str]]:
    raw = raw if isinstance(raw, dict) else {}
    return {kind: _kind(raw.get(kind)) for kind in KINDS}


def _key(profile_id: Any) -> str:
    try:
        pid = int(profile_id or 1)
    except (TypeError, ValueError):
        pid = 1
    return "detail_layout:%d" % pid


def load(db, profile_id: Any) -> Dict[str, Dict[str, str]]:
    try:
        stored = json.loads(db.get_setting(_key(profile_id)) or "{}")
    except (TypeError, ValueError):
        stored = {}
    return normalize(stored)


def save(db, profile_id: Any, patch: Any) -> Dict[str, Dict[str, str]]:
    """merge one kind's (or both kinds') choices into the profile's layout.
    picking a preset sets its parts; a part changed on its own makes it custom"""
    current = load(db, profile_id)
    patch = patch if isinstance(patch, dict) else {}
    for kind in KINDS:
        change = patch.get(kind)
        if not isinstance(change, dict):
            continue
        if change.get("layout") in PRESETS:
            current[kind] = dict(PRESETS[change["layout"]], layout=change["layout"])
        merged = dict(current[kind])
        merged.update({k: v for k, v in change.items() if k in CHOICES})
        merged["layout"] = change.get("layout") if change.get("layout") in PRESETS else "custom"
        current[kind] = _kind(merged)
    db.set_setting(_key(profile_id), json.dumps(current))
    return current
