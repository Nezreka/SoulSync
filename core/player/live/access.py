"""Which live tv channel groups a profile may watch (#2696).

An admin assigns the lineup's own groups (the playlist's group-title, e.g. a
market's locals, a sports package) to permission templates, and overrides
them per profile. Kept with the live tv settings under ``group_access``:

    {"templates": {"<template id>": {"allow": [groups], "deny": [groups]}},
     "profiles":  {"<profile id>":  {"allow": [groups], "deny": [groups]}}}

A profile's rule is its own override when it has one, else its template's,
else none: no rule, every channel (an install that never sets this works as
before). Under a rule a channel is allowed when none of its groups is denied
and, if the rule allows anything, at least one of its groups is allowed.
Denial wins over an allowed group the channel also sits in. Groups match by
name, any case, so a rule keeps working through lineup refreshes and covers
channels added to its groups later.

Applied on the server to the channel list, the programme window, tuning and
the stream itself: a saved favourite or a shared link can't get round it.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Set

from . import store

KEY = "group_access"
_cache: Dict[Any, Any] = {}
_lock = threading.Lock()
_TTL = 15.0


def _clean(rule: Any) -> Optional[Dict[str, List[str]]]:
    if not isinstance(rule, dict):
        return None
    out = {}
    for k in ("allow", "deny"):
        vals = rule.get(k) or []
        if not isinstance(vals, list):
            vals = []
        seen, kept = set(), []
        for v in vals:
            name = str(v or "").strip()[:120]
            if name and name.casefold() not in seen:
                seen.add(name.casefold())
                kept.append(name)
        out[k] = kept
    return out if (out["allow"] or out["deny"]) else None


def normalize(raw: Any) -> Dict[str, Dict[str, Dict[str, List[str]]]]:
    """the saved rules, cleaned: ids as strings, empty rules dropped"""
    raw = raw if isinstance(raw, dict) else {}
    out: Dict[str, Dict[str, Dict[str, List[str]]]] = {"templates": {}, "profiles": {}}
    for kind in ("templates", "profiles"):
        entries = raw.get(kind) if isinstance(raw.get(kind), dict) else {}
        for key, rule in entries.items():
            try:
                k = str(int(key))
            except (TypeError, ValueError):
                continue
            cleaned = _clean(rule)
            if cleaned:
                out[kind][k] = cleaned
    return out


def load(db: Any) -> Dict[str, Dict[str, Dict[str, List[str]]]]:
    return normalize(store.get_setting(db, KEY, {}) or {})


def save(db: Any, rules: Any) -> Dict[str, Dict[str, Dict[str, List[str]]]]:
    cleaned = normalize(rules)
    store.set_setting(db, KEY, cleaned)
    forget()
    return cleaned


def forget() -> None:
    with _lock:
        _cache.clear()


def _template_of(profile_id: int) -> Optional[int]:
    """the profile's permission template, from the music database"""
    try:
        from database.music_database import MusicDatabase
        row = MusicDatabase().get_profile(int(profile_id)) or {}
        tid = row.get("template_id")
        return int(tid) if tid is not None else None
    except Exception:  # noqa: BLE001 - no profile readable: no template
        return None


def rule_for(db: Any, profile_id: Optional[int], *, template_id: Any = "lookup") -> Optional[Dict[str, Set[str]]]:
    """{allow, deny} (casefolded sets) for a profile, or None (no rule:
    every channel). ``template_id`` given outright skips the lookup"""
    if profile_id is None:
        return None
    key = (str(getattr(db, "database_path", id(db))), int(profile_id), str(template_id))
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _TTL:
            return hit[1]
    rules = load(db)
    rule = rules["profiles"].get(str(int(profile_id)))
    if rule is None and (rules["templates"]):
        tid = _template_of(profile_id) if template_id == "lookup" else template_id
        if tid is not None:
            rule = rules["templates"].get(str(int(tid)))
    out = None
    if rule:
        out = {"allow": {g.casefold() for g in rule.get("allow", [])},
               "deny": {g.casefold() for g in rule.get("deny", [])}}
    with _lock:
        _cache[key] = (now, out)
    return out


def allowed(channel: Dict[str, Any], rule: Optional[Dict[str, Set[str]]]) -> bool:
    """may a profile under ``rule`` see and tune this channel"""
    if not rule:
        return True
    groups = {g.casefold() for g in (channel.get("groups") or store.channel_groups(channel.get("group_title")))}
    if groups & rule["deny"]:
        return False
    if rule["allow"]:
        return bool(groups & rule["allow"])
    return True


def filter_channels(channels: Iterable[Dict[str, Any]], rule: Optional[Dict[str, Set[str]]]) -> List[Dict[str, Any]]:
    return [c for c in channels if allowed(c, rule)]


def lineup_groups(channels: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """every group in the lineup with its channel count, by name; channels
    with no group are counted under ``""``"""
    counts: Dict[str, Dict[str, Any]] = {}
    for c in channels:
        groups = c.get("groups") or store.channel_groups(c.get("group_title")) or [""]
        for g in groups:
            entry = counts.setdefault(g.casefold(), {"name": g, "channels": 0})
            entry["channels"] += 1
    return sorted(counts.values(), key=lambda e: (e["name"] == "", e["name"].casefold()))


__all__ = ["KEY", "allowed", "filter_channels", "forget", "lineup_groups", "load", "normalize",
           "rule_for", "save"]
