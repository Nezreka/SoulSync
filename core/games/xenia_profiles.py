"""Prepare offline Xenia Edge sign-ins before LaunchPath.

Xenia's libretro port connects controllers at runtime but signs in accounts at
boot. Keep a private, per-host roster. A named seat never becomes another
player's fallback, even after the original controller disconnects.
"""
from __future__ import annotations

import hmac
import json
import logging
import re
import secrets
import tomllib
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


def gamertag(name: str, fallback: str, used: set[str]) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = " ".join(re.sub("[^a-zA-Z0-9 ]", "", ascii_name).split()) or fallback
    if base[0].isdigit():
        base = "P" + base
    tag = base[:15].rstrip()
    n = 1
    while tag.lower() in used:
        n += 1
        tag = base[:15 - len(str(n))].rstrip() + str(n)
    used.add(tag.lower())
    return tag


def _account(tag: str) -> bytes:
    # Xenia Edge, ProfileManager::EncryptAccountFile and X_XAMACCOUNTINFO.
    # Offline-only account, with no Live credentials. The legacy cipher is
    # required by Xenia's file format and is not a security boundary.
    from cryptography.hazmat.decrepit.ciphers.algorithms import ARC4
    from cryptography.hazmat.primitives.ciphers import Cipher

    def digest(data: bytes) -> bytes:
        key = bytes.fromhex("e1bc159c73b1eae9ab3170f3ad47ebf3")
        return hmac.digest(key, data, "sha1")[:16]

    body = secrets.token_bytes(8) + bytes(8) + tag.encode("utf-16-be").ljust(372, b"\0")
    signature = digest(body)
    cipher = Cipher(ARC4(digest(signature)), None).encryptor()
    return signature + cipher.update(body) + cipher.finalize()


def _file(root: Path, xuid: str) -> Path:
    if not re.fullmatch("[A-F0-9]{16}", xuid):
        raise ValueError("Invalid offline profile ID")
    return root / "content" / xuid / "FFFE07D1" / "00010000" / xuid / "Account"


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


@dataclass
class Roster:
    directory: Path
    owners: dict[int, int]  # controller -> SoulSync profile, 0 for guest
    recent: Path

    def choose(self, pid: int, occupied: dict, requested: int | None, limit: int) -> int:
        for owner in (pid, 0):
            for seat, assigned in self.owners.items():
                if (assigned == owner and seat <= limit and str(seat) not in occupied
                        and requested in (None, seat)):
                    return seat
        if pid and requested is None and any(str(seat) not in occupied for seat in self.owners):
            self.remember(pid)
            raise ValueError("The remaining Xbox seats are reserved. You have priority on the next game launch.")
        raise ValueError("No matching Xbox controller is available. Named seats are reserved for their players.")

    def remember(self, pid: int) -> None:
        try:
            order = [pid] + [p for p in _recent(self.recent) if p != pid]
            _write(self.recent, json.dumps(order[:3]).encode())
        except OSError:
            logger.warning("Could not remember Xbox co-op seating", exc_info=True)


def _recent(path: Path) -> list[int]:
    try:
        ids = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(ids, list):
            return [p for p in ids if type(p) is int and p > 0]
    except (OSError, ValueError):
        pass
    return []


def _config(text: str, ids: list[str]) -> str:
    # Overlay only sign-ins. Keep the operator's original TOML untouched.
    table = re.search(r"(?m)^[ \t]*\[Profiles\][ \t]*(?:#.*)?$", text)
    if not table:
        text += "\n[Profiles]\n"
        start = len(text)
    else:
        start = table.end()
    section = text[start:]
    end = re.search(r"(?m)^[ \t]*\[", section)
    split = end.start() if end else len(section)
    body = re.sub(r"(?m)^[ \t]*logged_profile_slot_[0-3]_xuid\s*=.*$", "", section[:split])
    lines = [f'logged_profile_slot_{i}_xuid = "{uid}"' for i, uid in enumerate(ids)]
    result = text[:start] + "\n" + "\n".join(lines) + "\n" + body + section[split:]
    tomllib.loads(result)
    return result


def prepare(
    system: Path, title: str, host_name: str, candidates: dict[int, str], limit: int,
    *, previous: tuple[int, ...] = (),
) -> Roster:
    if not re.fullmatch("[0-9A-F]{8}", title) or not 2 <= limit <= 4:
        raise ValueError("Invalid Xbox title or player count")
    root = system / "Xenia-Edge"
    directory = system / "soulsync-coop"
    recent = directory / f"{title}.json"
    config = Path("config") / f"{title}.config.toml"
    source = (root / config).read_text(encoding="utf-8-sig") if (root / config).exists() else ""
    manual = tomllib.loads(source).get("Profiles", {})
    primary = str(manual.get("logged_profile_slot_0_xuid") or "").upper()
    if not primary:
        # Match the stock core's first-account choice. Keep existing saves.
        primary = next((p.name for p in sorted((root / "content").glob("*"))
                        if re.fullmatch("[0-9A-F]{16}", p.name) and _file(root, p.name).is_file()), "")
    used = set()
    host_tag = gamertag(host_name, "Player", used)

    def provision(uid: str, tag: str) -> str:
        path = _file(root, uid)
        if not path.exists():
            _write(path, _account(tag))
        return uid

    if not primary:
        primary = provision("E030000000000001", host_tag)
    if not _file(root, primary).is_file():
        raise ValueError("Configured host account is missing")
    ids = [primary]
    # Give returning players priority. On shared servers pre-sign only
    # previous participants, leaving any remaining controllers as guests.
    known = [*_recent(recent), *previous]
    order = list(dict.fromkeys(p for p in known if p in candidates))
    if len(candidates) <= limit - 1:
        order.extend(p for p in sorted(candidates) if p not in order)
    else:
        order = order[:limit - 1]
    # Tie collision suffixes to stable IDs, independent of join order.
    tags = {pid: gamertag(candidates[pid], f"Player {pid}", used) for pid in sorted(order)}
    owners = {}
    for seat in range(2, limit + 1):
        pid = order[seat - 2] if seat - 2 < len(order) else 0
        if pid:
            tag = tags[pid]
            uid = f"E0300001{pid:08X}"
        else:
            tag = gamertag(f"Guest {seat}", "Guest", used)
            uid = f"E0300002{seat:08X}"
        if uid in ids:
            raise ValueError("Duplicate Xbox profile")
        ids.append(provision(uid, tag))
        owners[seat] = pid
    _write(directory / config, _config(source, ids).encode())
    return Roster(directory, owners, recent)


def _previous(db, game_id: int, host_id: int) -> tuple[int, ...]:
    """Seed from remote co-op only, never spectators, local controllers or handoffs."""
    with closing(db.connect()) as conn:
        rows = conn.execute(
            "SELECT slots_json FROM game_sessions WHERE host_profile_id=? AND system_code='xbox360' "
            "ORDER BY (game_id=?) DESC, started_at DESC, rowid DESC LIMIT 32",
            (host_id, game_id),
        ).fetchall()
    ids = []
    for row in rows:
        for seat, info in json.loads(row[0] or "{}").items():
            if seat in ("2", "3", "4") and not info.get("local"):
                ids.append(int(info["profile_id"]))
    return tuple(dict.fromkeys(ids))


def for_launch(sessions, system: Path, game_id: int, host_id: int) -> Roster | None:
    from core.content_filter import cap_age, restrictions_for, title_allowed
    from database.music_database import get_database

    limit = sessions.max_coop_slots(game_id)
    if limit < 2:
        return None
    game = sessions.db.get_game(game_id) or {}
    title = str(game.get("title_id") or "").upper()
    if not re.fullmatch("[0-9A-F]{8}", title):
        return None
    rating = (sessions.db.get_metadata(game_id) or {}).get("age_rating")
    profiles = get_database().get_all_profiles()
    previous = _previous(sessions.db, game_id, host_id)
    known = set(previous) | set(_recent(system / "soulsync-coop" / f"{title}.json"))
    active = [p for p in profiles if not p.get("disabled") and not p.get("is_guest")]
    candidates = {}
    host_name = ""
    for profile in active:
        pid = int(profile["id"])
        if pid == host_id:
            host_name = profile["name"]
            continue
        if pid <= 0 or (len(active) > limit and pid not in known):
            continue
        ctx = sessions._central_permission_context(pid)
        if not ctx or not sessions.get_permissions(pid)["can_join_coop"]:
            continue
        if not ctx.get("is_admin"):
            perms = ctx.get("perms") or {}
            cap = restrictions_for(profile)["cap"]
            if "games.max_rating" in perms:
                value = perms["games.max_rating"]
                if value == "follow":
                    value = perms.get("movies.max_rating")
                cap = cap_age(value) if value not in (None, "", "any") else None
            if cap is not None and not title_allowed(rating, cap):
                continue
        candidates[pid] = profile["name"]
    return prepare(system, title, host_name, candidates, limit, previous=previous)
