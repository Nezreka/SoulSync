"""Preferred script / language resolution for artist, album, and track names (Phase 10).

Supports three modes configured via ``metadata_enhancement.preferred_script``
(global or per-library override):
- ``"original"`` (default): keep the native script as released.
- ``"english"``: prefer English (``locale="en*"``, primary first) MusicBrainz
  aliases and English Pseudo-Release tracklists.
- ``"romanised"``: prefer Latin-script / romanised MusicBrainz aliases and
  Latin Pseudo-Release tracklists.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence

VALID_SCRIPT_PREFERENCES = ("original", "english", "romanised")

_ALIASES = {
    "original": "original",
    "native": "original",
    "default": "original",
    "english": "english",
    "en": "english",
    "romanised": "romanised",
    "romanized": "romanised",
    "latin": "romanised",
    "latn": "romanised",
}


def normalize_script_preference(value: Any) -> str:
    key = str(value or "").strip().lower()
    return _ALIASES.get(key, "original")


def get_preferred_script(library_override: Optional[str] = None) -> str:
    """Return the active script preference ('original' | 'english' | 'romanised')."""
    if library_override is not None and str(library_override).strip():
        return normalize_script_preference(library_override)
    try:
        from core.metadata.common import get_config_manager
        raw = get_config_manager().get("metadata_enhancement.preferred_script", "original")
        return normalize_script_preference(raw)
    except Exception:  # noqa: BLE001
        return "original"


def is_latin_script(text: str) -> bool:
    """True when at least one letter is present and all letters are Latin script."""
    if not text:
        return False
    saw_letter = False
    for ch in text:
        if ch.isalpha():
            saw_letter = True
            uname = unicodedata.name(ch, "")
            if "LATIN" not in uname:
                return False
    return saw_letter


def _normalize_alias_entries(aliases: Iterable[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for item in aliases or ():
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            out.append({
                "name": name,
                "locale": str(item.get("locale") or "").strip().lower() or None,
                "primary": bool(item.get("primary")),
                "type": str(item.get("type") or "").strip().lower() or None,
                "sort_name": str(item.get("sort-name") or item.get("sort_name") or "").strip() or None,
            })
        elif isinstance(item, str) and item.strip():
            out.append({
                "name": item.strip(),
                "locale": None,
                "primary": False,
                "type": None,
                "sort_name": None,
            })
    return out


def select_preferred_name(
    canonical_name: str,
    aliases: Sequence[Any] = (),
    *,
    preference: Optional[str] = None,
) -> str:
    """Pick the best display spelling for an artist/release/work given MusicBrainz aliases."""
    canon = str(canonical_name or "").strip()
    pref = normalize_script_preference(preference) if preference is not None else get_preferred_script()
    if not canon or pref == "original":
        return canon

    entries = _normalize_alias_entries(aliases)
    if not entries:
        return canon

    if pref == "english":
        # 1. Primary English locale alias (e.g. locale='en', primary=True)
        for e in entries:
            if e["locale"] and e["locale"].startswith("en") and e["primary"]:
                return e["name"]
        # 2. Any English locale alias
        for e in entries:
            if e["locale"] and e["locale"].startswith("en"):
                return e["name"]
        # 3. If canonical name is already Latin, keep it; else fall back to Latin alias
        if is_latin_script(canon):
            return canon
        for e in entries:
            if e["primary"] and is_latin_script(e["name"]):
                return e["name"]
        for e in entries:
            if is_latin_script(e["name"]):
                return e["name"]
        return canon

    # pref == "romanised"
    if is_latin_script(canon):
        return canon
    # 1. Primary Latin-script alias (any locale)
    for e in entries:
        if e["primary"] and is_latin_script(e["name"]):
            return e["name"]
    # 2. English or romanisation alias in Latin script
    for e in entries:
        if (e["locale"] and e["locale"].startswith("en")) and is_latin_script(e["name"]):
            return e["name"]
    # 3. Any Latin-script alias
    for e in entries:
        if is_latin_script(e["name"]):
            return e["name"]
    return canon


def release_matches_preferred_script(release: Dict[str, Any], preference: Optional[str] = None) -> bool:
    """True if a MusicBrainz release's text-representation matches an English/romanised preference."""
    pref = normalize_script_preference(preference) if preference is not None else get_preferred_script()
    if pref == "original" or not isinstance(release, dict):
        return False
    tr = release.get("text-representation") or {}
    script = str(tr.get("script") or release.get("script") or "").strip().lower()
    lang = str(tr.get("language") or release.get("language") or "").strip().lower()
    title = str(release.get("title") or "").strip()
    if pref == "english":
        return lang in ("eng", "en") or (script == "latn" and is_latin_script(title))
    if pref == "romanised":
        return script == "latn" or is_latin_script(title)
    return False


def preferred_ytmusic_language(preference: Optional[str] = None) -> Optional[str]:
    """Return the YTMusic ``language`` parameter for the active script preference."""
    pref = normalize_script_preference(preference) if preference is not None else get_preferred_script()
    if pref in ("english", "romanised"):
        return "en"
    return None


__all__ = [
    "VALID_SCRIPT_PREFERENCES",
    "normalize_script_preference",
    "get_preferred_script",
    "is_latin_script",
    "select_preferred_name",
    "release_matches_preferred_script",
    "preferred_ytmusic_language",
]
