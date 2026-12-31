"""how a profile page is dressed: one of six templates, and maybe an accent.

only names travel. the pictures, colours and fonts behind them ship with the
app (webui/src/routes/player/social/-looks.ts), so nobody's page can bring a
picture or a style of its own along. metasync keeps the same two lists
(src/sin/logic.ts), and a name it or we don't know is the default look.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

DEFAULT = "midnight"
TEMPLATES = (DEFAULT, "sunset_vinyl", "clean_light", "neon_nights", "paper", "mono")
ACCENTS = ("green", "purple", "blue", "cyan", "orange", "pink", "red", "yellow", "white")


def template(raw: Any) -> str:
    return raw if isinstance(raw, str) and raw in TEMPLATES else DEFAULT


def accent(raw: Any) -> Optional[str]:
    """None: the template's own"""
    return raw if isinstance(raw, str) and raw in ACCENTS else None


def of(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"template_id": template(raw.get("template_id")), "accent": accent(raw.get("accent"))}


def to_send(row: Dict[str, Any]) -> Dict[str, str]:
    """what a published profile says about it: nothing for the default, which
    is also what a metasync from before the templates takes"""
    look = of(row)
    out = {} if look["template_id"] == DEFAULT else {"template_id": look["template_id"]}
    return {**out, "accent": look["accent"]} if look["accent"] else out


__all__ = ["ACCENTS", "DEFAULT", "TEMPLATES", "accent", "of", "template", "to_send"]
