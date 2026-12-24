"""Server-side SRAM, version-tagged save states, Instant Resume & insurance ring buffer (§7, §8).

Settled invariants (docs/design-games.md §7 + §8):
- **SRAM is durable truth**; save states are core- and core-version-specific.
- **Every save state, Instant Resume snapshot, and insurance snapshot carries
  ``{core_id, core_version_hash}``.** On load, a version mismatch skips the
  state cleanly and returns a structured fallback to SRAM with a user-facing
  toast (``"Core updated — resumed from last in-game save"``); foreign-version
  bytes are NEVER handed to a core.
- **Insurance states are RAM-buffered** on handoff tick and flushed to disk
  asynchronously so Tier 2 emulation threads never stall 50–300 ms.
- **Insurance ring buffer** keeps the last 3 snapshots per session so
  back-to-back handoffs never overwrite the host's pre-handoff checkpoint.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import zlib
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.games import console_memory
from core.games.ps2_card import blank_card
from core.games.settings import GamesSettings
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_saves")

#: where saves go when the games settings name no folder. a module value so
#: the tests point it at a temp folder (they wrote into the repo's config/)
DEFAULT_SAVES_DIR = "config/games_saves"

INSURANCE_RING_SIZE = 3
CORE_MISMATCH_TOAST = "Core updated — resumed from last in-game save"
GONE_TOAST = "The file with where you left off is gone, so the game started from its own save."
#: scheduled backups kept per game and profile, the newest first (one made by
#: hand, or before a restore, is never taken away)
SCHEDULED_BACKUPS_KEPT = 30

#: where a state the player didn't put anywhere goes, past the quick-save slots
FIRST_KEPT_SLOT = 100
#: a cartridge's clock, in a file beside its battery save (services/emu_host)
CLOCK_SUFFIX = ".rtc"
_SRAM_NAME_RE = re.compile(r"^game_(\d+)\.srm$")
#: the cores that write a game's save themselves instead of handing it to the
#: game host, in a file named after the game's own: that file's ending
OWN_SAVE_ENDINGS = {"bsnes": ".srm", "lrps2": ".ps2", "melonds": ".sav", "flycast": ".A1.bin"}
#: a save this large is zipped in its backups: a PS2 card is 8 MB, most of it empty
ZIP_BACKUPS_FROM = 1024 * 1024

_SAVES_NOTE = "In-game saves work on every version of the emulator, save states only on the one that made them."
#: the consoles that keep all their games' saves in one place, as the real ones
#: do: there's no file of one game to show or to back up by itself
_CONSOLE_SAVES_NOTE = {
    "gc": "Kept on the console's memory card, with its other games'. The app's backup has it.",
    "psp": "Kept on the console's memory stick, with its other games'. The app's backup has it.",
    **dict.fromkeys(("ps3", "xbox360"), "Kept on the console's own disk, with its other games'. The app's backup has them."),
    "xbox": "Kept on the console's own disk, with its other games'. The app's backup doesn't have that disk.",
}


def save_kind(system: str) -> tuple[str, str]:
    """what a game's own save is on this console, and a word about it: a
    "battery" save, a memory "card" of the game's own, or kept by the "console"
    with all its games' ones"""
    if system in _CONSOLE_SAVES_NOTE:
        return "console", _CONSOLE_SAVES_NOTE[system]
    return "card" if system in ("psx", "ps2", "dc") else "battery", _SAVES_NOTE


def _own_ending(system: str, core_id: str) -> str | None:
    """the ending of the file this core writes by itself, None when it hands
    the save over (the Genesis core does a cartridge's, not a disc's)"""
    return ".brm" if system == "segacd" else OWN_SAVE_ENDINGS.get(core_id)


@dataclass
class InsuranceEntry:
    slot: int
    core_id: str
    core_version_hash: str
    payload: bytes
    label: str
    created_at: str
    state_id: int | None = None
    #: the payload's size, kept once the payload itself is on disk only
    size: int = 0


class SaveInUseError(RuntimeError):
    """the game is running: its host would write over a save put in now"""


def write_whole(path: Path, data: bytes) -> None:
    """a save written whole or not at all: a full disk or a stop halfway
    leaves the last good one where it was"""
    part = path.with_name(f"{path.name}.{time.time_ns()}.part")
    try:
        with open(part, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _contents(file: Path | None) -> str | None:
    """what's in a save file, in short: "" for no file, None when nobody can
    tell"""
    try:
        return _sha256_bytes(file.read_bytes()) if file is not None else None
    except FileNotFoundError:
        return ""
    except OSError:
        return None


def _clock_of(sram: Path) -> Path:
    return sram.with_name(sram.name + CLOCK_SUFFIX)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GamesSaveManager:
    """Owns server-side SRAM, save states, Instant Resume, insurance ring buffer, and backups."""

    def __init__(
        self,
        db: GamesDatabase,
        settings: GamesSettings,
        *,
        saves_dir: str | Path | None = None,
    ):
        self.db = db
        self.settings = settings
        self._saves_dir = Path(saves_dir) if saves_dir else None
        self._insurance_lock = threading.Lock()
        self._insurance_rings: dict[str, deque[InsuranceEntry]] = {}
        self._flush_threads: list[threading.Thread] = []
        self._noted_all = False

    @property
    def saves_dir(self) -> Path:
        if self._saves_dir is not None:
            return self._saves_dir
        configured = self.settings.saves_folder
        if configured:
            return Path(configured)
        # the data folder's games_saves (core/data_dir.py); DEFAULT_SAVES_DIR
        # (config/games_saves) is where they were, and they're copied over at start
        from core.data_dir import games_saves_dir
        return Path(games_saves_dir())

    def _on_disk(self, stored) -> Path:
        """a path the db stored, found again after the saves folder moved"""
        from core.data_dir import remap_saved_path
        return remap_saved_path(stored, self.saves_dir)

    def _here(self, rows, column: str) -> list[dict[str, Any]]:
        """the ones whose file is on this disk: a backup put back on a new
        server names save states and copies it doesn't hold"""
        return [dict(r) for r in rows if self._on_disk(r[column]).is_file()]

    def states_here(self, profile_id: int) -> str:
        """the ids of a profile's save states that can be loaded, as json"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, state_path FROM game_save_states WHERE profile_id = ?", (int(profile_id),)
            ).fetchall()
        return json.dumps([r["id"] for r in self._here(rows, "state_path")])

    # ── Durable SRAM ────────────────────────────────────────────────────
    def sram_file(self, profile_id: int, game_id: int) -> Path:
        """where a game's battery save lives: the game host reads and writes
        this file itself"""
        return (self.saves_dir / "sram" / f"profile_{int(profile_id)}" / f"game_{int(game_id)}.srm").resolve()

    def _recorded_file(self, rec: dict[str, Any] | sqlite3.Row | None) -> Path | None:
        """the file a game's save was last seen in, when it's still there"""
        path = self._on_disk(rec["sram_path"]) if rec is not None and rec["sram_path"] else None
        return path if path is not None and path.is_file() else None

    def _save_row(self, profile_id: int, game_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_saves WHERE profile_id = ? AND game_id = ?",
                (int(profile_id), int(game_id)),
            ).fetchone()
        return dict(row) if row else None

    def ready_save(
        self,
        profile_id: int,
        game_id: int,
        *,
        system: str,
        core_id: str,
        launch_path: str | Path,
        system_dir: Path | None = None,
    ) -> Path:
        """the file this core keeps the game's save in, with its newest save in it.

        most cores hand their save to the game host, which keeps game_<id>.srm.
        some (OWN_SAVE_ENDINGS) write a file of their own, named after the
        game's: a game renamed since, or last played on the other Super
        Nintendo core, started without its save. an older save that's in the
        way is kept as a backup first. of two games whose files have the same
        name, the second gets a folder of its own to keep it in.

        a PS2, Dreamcast or Sega CD game gets a memory of its own. one played
        while all of the console's games shared a single one (it's in
        ``system_dir``, the console's folder) starts with a copy of that, so
        nobody's save is missing"""
        ending = _own_ending(system, core_id)
        ours = self.sram_file(profile_id, game_id)
        ours.parent.mkdir(parents=True, exist_ok=True)
        named = ours.with_name(Path(launch_path).stem + (ending or ".srm"))
        folder = ours.with_suffix("")
        if folder.is_dir() or self._is_anothers(named, profile_id, game_id):
            named = folder / named.name
        target = named if ending else ours
        target.parent.mkdir(exist_ok=True)
        places = [target]
        if system == "snes":
            places += [ours, named]
        last = self._recorded_file(self._save_row(profile_id, game_id))
        if last is not None and last.suffix == target.suffix:
            places.append(last)
        written = {p: p.stat() for p in dict.fromkeys(places) if p.is_file()}
        newest = max((p for p, st in written.items() if st.st_size), key=lambda p: written[p].st_mtime, default=None)
        if newest is None and system_dir is not None:
            newest = self._shared_before(profile_id, game_id, system, core_id, system_dir)
        if newest is not None and newest != target:
            data = newest.read_bytes()
            if target in written and written[target].st_size and target.read_bytes() != data:
                self._copy_to_backups(profile_id, game_id, target, reason="older save")
            write_whole(target, data)
            for unit, was in zip(console_memory.other_units(target), console_memory.other_units(newest), strict=False):
                if was.is_file() and not unit.exists():
                    write_whole(unit, was.read_bytes())
            logger.info("game %s: its save was in %s, now also in %s", game_id, newest.name, target.name)
        elif newest is None and ending == ".ps2":
            write_whole(target, blank_card())  # the other cores make theirs, ready to save on
        return target

    def _is_anothers(self, file: Path, profile_id: int, game_id: int) -> bool:
        """whether another of this profile's games keeps its save in this file"""
        if not file.is_file():
            return False
        with self.db.connect() as conn:
            others = conn.execute(
                "SELECT sram_path FROM game_saves WHERE profile_id = ? AND game_id != ?",
                (int(profile_id), int(game_id)),
            ).fetchall()
        same_name = (self._recorded_file(o) for o in others if str(o["sram_path"]).endswith(file.name))
        return any(other is not None and other.samefile(file) for other in same_name)

    def _shared_before(
        self, profile_id: int, game_id: int, system: str, core_id: str, system_dir: Path
    ) -> Path | None:
        """the memory all games of the console shared, when this profile played
        the game on it and somebody saved there"""
        region = str((self.db.get_game(int(game_id)) or {}).get("region") or "")
        shared = console_memory.shared_by_all(
            core_id, system, system_dir, self.sram_file(profile_id, game_id).parent, region)
        if shared is None or not self._played_before(profile_id, game_id):
            return None
        return shared if console_memory.has_saves(shared, shared.read_bytes()) else None

    def _played_before(self, profile_id: int, game_id: int) -> bool:
        discs = [d["id"] for d in self.db.disc_set_games(int(game_id))] or [int(game_id)]
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM game_sessions WHERE host_profile_id = ? "
                f"AND game_id IN ({','.join('?' * len(discs))}) LIMIT 1",
                (int(profile_id), *discs),
            ).fetchone()
        return row is not None

    def write_sram(
        self, profile_id: int, game_id: int, data: bytes, path: Path | None = None
    ) -> dict[str, Any]:
        path = path or self.sram_file(profile_id, game_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_whole(path, data)
        return self._record_sram(profile_id, game_id, path, data)

    def note_sram(self, profile_id: int, game_id: int, path: Path | None = None) -> dict[str, Any] | None:
        """the record of a game's save, brought up to date with the file it's
        in: ``path`` (what the running core writes, from ready_save), else the
        one it was last seen in. nothing told the database about that file:
        backups found no saves, and the save manager said there were none"""
        known = self._save_row(profile_id, game_id)
        last = self._recorded_file(known)
        path = path or last or self.sram_file(profile_id, game_id)
        try:
            st = path.stat()
        except OSError:
            return known
        written = datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        if not st.st_size:
            return known
        if known and str(known["updated_at"]) >= written and (known["size"] == st.st_size or path != last):
            return known
        try:
            data = path.read_bytes()
            if not console_memory.has_saves(path, data):
                return known  # a card nothing was saved on
            return self._record_sram(profile_id, game_id, path, data, updated_at=written)
        except (OSError, sqlite3.IntegrityError) as exc:  # unreadable now, or of a game since removed
            logger.debug("battery save %s not recorded: %s", path, exc)
            return known

    def note_all_srams(self) -> int:
        """every battery save on disk recorded; how many files there are"""
        found = 0
        for folder in sorted((self.saves_dir / "sram").glob("profile_*")):
            pid = folder.name[len("profile_"):]
            if not pid.isdigit():
                continue
            for file in folder.iterdir():
                m = _SRAM_NAME_RE.match(file.name)
                if m:
                    found += 1
                    self.note_sram(int(pid), int(m.group(1)), file)
        self._noted_all = True
        return found

    def _note_all_once(self) -> None:
        """the saves from before they were recorded, found once per start"""
        if self._noted_all:
            return
        try:
            self.note_all_srams()
        except OSError as exc:
            logger.warning("couldn't look through the battery saves: %s", exc)

    def _record_sram(
        self, profile_id: int, game_id: int, path: Path, data: bytes, *, updated_at: str | None = None
    ) -> dict[str, Any]:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_saves (profile_id, game_id, sram_path, size, sha256, updated_at) "
                "VALUES (?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP)) "
                "ON CONFLICT(profile_id, game_id) DO UPDATE SET "
                "sram_path = excluded.sram_path, size = excluded.size, "
                "sha256 = excluded.sha256, updated_at = excluded.updated_at",
                (int(profile_id), int(game_id), str(path), len(data), _sha256_bytes(data), updated_at),
            )
            row = conn.execute(
                "SELECT * FROM game_saves WHERE profile_id = ? AND game_id = ?",
                (int(profile_id), int(game_id)),
            ).fetchone()
            conn.commit()
        return dict(row)

    def read_sram(self, profile_id: int, game_id: int) -> bytes | None:
        row = self.note_sram(profile_id, game_id)
        if not row or not row["sram_path"]:
            return None
        path = self._on_disk(row["sram_path"])
        return path.read_bytes() if path.is_file() else None

    def get_sram_record(self, profile_id: int, game_id: int) -> dict[str, Any] | None:
        return self.note_sram(profile_id, game_id)

    # ── Version-tagged save states & Instant Resume ─────────────────────
    def save_state(
        self,
        *,
        profile_id: int,
        game_id: int,
        core_id: str,
        core_version_hash: str,
        payload: bytes,
        kind: str = "manual",
        slot: int = 0,
        session_id: str | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        if not core_id or not core_version_hash:
            raise ValueError("save states MUST be tagged with core_id and core_version_hash")
        if not payload:
            raise ValueError("an empty save state is no save state")
        state_dir = self.saves_dir / "states" / f"profile_{int(profile_id)}" / f"game_{int(game_id)}"
        state_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{kind}_slot{int(slot)}_{time.time_ns()}.state"
        path = (state_dir / fname).resolve()
        write_whole(path, payload)

        with self.db.connect() as conn:
            if kind in ("manual", "instant_resume"):
                # Replace prior state in the same manual/instant_resume slot cleanly.
                old_rows = conn.execute(
                    "SELECT id, state_path FROM game_save_states "
                    "WHERE profile_id = ? AND game_id = ? AND kind = ? AND slot = ?",
                    (int(profile_id), int(game_id), kind, int(slot)),
                ).fetchall()
            else:
                # the newest few checkpoints of a game: a GameCube one is
                # 160 MB, and every handoff ever made kept its own
                old_rows = conn.execute(
                    "SELECT id, state_path FROM game_save_states "
                    "WHERE profile_id = ? AND game_id = ? AND kind = ? ORDER BY id DESC LIMIT -1 OFFSET ?",
                    (int(profile_id), int(game_id), kind, INSURANCE_RING_SIZE - 1),
                ).fetchall()
            conn.executemany("DELETE FROM game_save_states WHERE id = ?", [(old["id"],) for old in old_rows])
            cur = conn.execute(
                "INSERT INTO game_save_states "
                "(profile_id, game_id, session_id, kind, slot, core_id, core_version_hash, "
                "state_path, size, label) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(profile_id),
                    int(game_id),
                    session_id,
                    kind,
                    int(slot),
                    core_id,
                    core_version_hash,
                    str(path),
                    len(payload),
                    label,
                ),
            )
            state_id = int(cur.lastrowid)
            row = conn.execute(
                "SELECT * FROM game_save_states WHERE id = ?", (state_id,)
            ).fetchone()
            conn.commit()
        # the old files go last: until the new state is committed they're the
        # only ones there are
        for old in old_rows:
            try:
                self._on_disk(old["state_path"]).unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("couldn't remove the replaced state %s: %s", old["state_path"], exc)
        return dict(row)

    def load_state_checked(
        self,
        state_id: int,
        *,
        current_core_id: str,
        current_core_version_hash: str,
        profile_id: int | None = None,
        game_id: int | None = None,
    ) -> dict[str, Any]:
        """Load one save state ONLY if ``{core_id, core_version_hash}`` matches exactly.

        On mismatch, returns a clean SRAM fallback with the user-facing toast —
        never returning incompatible bytes to the emulator core.
        """
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_save_states WHERE id = ?", (int(state_id),)
            ).fetchone()
        if row is None:
            return {"loaded": False, "error": "save state not found", "payload": None}
        rec = dict(row)
        # only this session's own player and game: another profile's state, or
        # another game's on the same core, never goes into the running emulator
        if (profile_id is not None and int(rec.get("profile_id") or 0) != int(profile_id)) or (
            game_id is not None and int(rec.get("game_id") or 0) != int(game_id)
        ):
            return {"loaded": False, "error": "save state not found", "payload": None}
        if (rec["core_id"], rec["core_version_hash"]) != (current_core_id, current_core_version_hash):
            logger.info(
                "Skipping state %s: core version mismatch (%s@%s != %s@%s)",
                state_id,
                rec["core_id"],
                rec["core_version_hash"][:10],
                current_core_id,
                current_core_version_hash[:10],
            )
            return {
                "loaded": False,
                "skipped_version_mismatch": True,
                "fallback": "sram",
                "toast": CORE_MISMATCH_TOAST,
                "payload": None,
                "state": rec,
            }
        path = self._on_disk(rec["state_path"])
        if not path.is_file():
            return {
                "loaded": False,
                "fallback": "sram",
                "error": "This save state's file is gone.",
                "toast": GONE_TOAST,
                "payload": None,
            }
        return {
            "loaded": True,
            "skipped_version_mismatch": False,
            "payload": path.read_bytes(),
            "state": rec,
        }

    def latest_instant_resume(
        self,
        profile_id: int,
        game_id: int,
        *,
        current_core_id: str,
        current_core_version_hash: str,
    ) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM game_save_states "
                "WHERE profile_id = ? AND game_id = ? AND kind = 'instant_resume' "
                "ORDER BY id DESC LIMIT 1",
                (int(profile_id), int(game_id)),
            ).fetchone()
        if row is None:
            return {"loaded": False, "skipped_version_mismatch": False, "fallback": "sram", "payload": None}
        return self.load_state_checked(
            int(row["id"]),
            current_core_id=current_core_id,
            current_core_version_hash=current_core_version_hash,
        )

    def note_left_with(self, state_id: int, save_file: Path | None) -> None:
        """what the game's own save holds as this Instant Resume is made"""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE game_save_states SET save_sha256 = ? WHERE id = ?", (_contents(save_file), int(state_id)))
            conn.commit()

    def saved_since_left(self, profile_id: int, game_id: int, save_file: Path) -> bool:
        """whether the game's own save was written after its Instant Resume was
        made: the game crashed, or the server stopped, before it could keep its
        place again. most states bring their battery, so going on from this one
        put the older save back over the newer one"""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT save_sha256 FROM game_save_states WHERE profile_id = ? AND game_id = ? "
                "AND kind = 'instant_resume' ORDER BY id DESC LIMIT 1",
                (int(profile_id), int(game_id)),
            ).fetchone()
        if row is None or row["save_sha256"] is None:
            return False
        if not row["save_sha256"] and console_memory.is_one(save_file):
            return False  # left while all games shared one: this copy of it is new, what's on it isn't
        return _contents(save_file) not in ("", None, row["save_sha256"])

    def state_in_slot(self, profile_id: int, game_id: int, slot: int) -> int | None:
        """the id of the quick save a slot holds, None when it's empty"""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM game_save_states WHERE profile_id = ? AND game_id = ? AND kind = 'manual' "
                "AND slot = ? ORDER BY id DESC LIMIT 1",
                (int(profile_id), int(game_id), int(slot)),
            ).fetchone()
        return int(row["id"]) if row else None

    def list_states(
        self,
        profile_id: int,
        game_id: int,
        *,
        current_core_id: str | None = None,
        current_core_version_hash: str | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM game_save_states WHERE profile_id = ? AND game_id = ? "
                "ORDER BY created_at DESC, id DESC",
                (int(profile_id), int(game_id)),
            ).fetchall()
        out = self._here(rows, "state_path")
        for d in out:
            if current_core_id and current_core_version_hash:
                d["compatible"] = (d["core_id"], d["core_version_hash"]) == (
                    current_core_id,
                    current_core_version_hash,
                )
            else:
                d["compatible"] = True
        return out

    def delete_state(self, state_id: int, profile_id: int | None = None) -> bool:
        """delete a save state; with profile_id, only that profile's own"""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT state_path, profile_id FROM game_save_states WHERE id = ?", (int(state_id),)
            ).fetchone()
            if row is None:
                return False
            if profile_id is not None and int(row["profile_id"] or 0) != int(profile_id):
                return False
            self._on_disk(row["state_path"]).unlink(missing_ok=True)
            conn.execute("DELETE FROM game_save_states WHERE id = ?", (int(state_id),))
            conn.commit()
        return True

    # ── RAM-buffered Insurance Ring Buffer (§8 Invariants #4 + #5) ──────
    def snapshot_insurance_ram(
        self,
        *,
        session_id: str,
        profile_id: int,
        game_id: int,
        core_id: str,
        core_version_hash: str,
        payload: bytes,
        label: str = "Pre-handoff checkpoint",
        async_flush: bool = True,
    ) -> InsuranceEntry:
        """Capture an insurance snapshot in RAM immediately and flush to disk async.

        Maintains a 3-slot ring buffer per session so back-to-back handoffs to
        different guests never overwrite earlier checkpoints.
        """
        if not payload:
            raise ValueError("an empty save state is no checkpoint")
        with self._insurance_lock:
            ring = self._insurance_rings.setdefault(
                session_id, deque(maxlen=INSURANCE_RING_SIZE)
            )
            next_slot = (ring[0].slot + 1) % INSURANCE_RING_SIZE if ring else 0
            entry = InsuranceEntry(
                slot=next_slot,
                core_id=core_id,
                core_version_hash=core_version_hash,
                payload=bytes(payload),
                label=label,
                created_at=_utc_now(),
                size=len(payload),
            )
            ring.appendleft(entry)

        def _flush() -> None:
            try:
                saved = self.save_state(
                    profile_id=profile_id,
                    game_id=game_id,
                    core_id=core_id,
                    core_version_hash=core_version_hash,
                    payload=entry.payload,
                    kind="insurance",
                    slot=entry.slot,
                    session_id=session_id,
                    label=label,
                )
                # on disk now: three GameCube checkpoints held half a GB of memory
                with self._insurance_lock:
                    entry.state_id = int(saved["id"])
                    entry.payload = b""
            except Exception:
                logger.exception("Async insurance flush failed for session %s", session_id)

        if async_flush:
            t = threading.Thread(target=_flush, name=f"games-ins-{session_id[:8]}", daemon=True)
            t.start()
            self._flush_threads = [th for th in self._flush_threads if th.is_alive()]
            self._flush_threads.append(t)
        else:
            _flush()
        return entry

    def drop_insurance(self, session_id: str) -> None:
        """an ended session's checkpoints out of memory (their files stay in
        the save manager)"""
        with self._insurance_lock:
            self._insurance_rings.pop(session_id, None)

    def list_insurance(self, session_id: str) -> list[dict[str, Any]]:
        with self._insurance_lock:
            ring = list(self._insurance_rings.get(session_id, ()))
        return [
            {
                "index": idx,
                "slot": e.slot,
                "core_id": e.core_id,
                "core_version_hash": e.core_version_hash,
                "size": e.size or len(e.payload),
                "label": e.label,
                "created_at": e.created_at,
                "state_id": e.state_id,
            }
            for idx, e in enumerate(ring)
        ]

    def restore_insurance(
        self,
        session_id: str,
        *,
        index: int = 0,
        current_core_id: str,
        current_core_version_hash: str,
    ) -> dict[str, Any]:
        with self._insurance_lock:
            ring = list(self._insurance_rings.get(session_id, ()))
            if index < 0 or index >= len(ring):
                return {"loaded": False, "error": "no insurance checkpoint at that index", "payload": None}
            entry = ring[index]
            payload, state_id = entry.payload, entry.state_id
        if (entry.core_id, entry.core_version_hash) != (current_core_id, current_core_version_hash):
            return {
                "loaded": False,
                "skipped_version_mismatch": True,
                "fallback": "sram",
                "toast": CORE_MISMATCH_TOAST,
                "payload": None,
            }
        if not payload and state_id is not None:
            res = self.load_state_checked(
                state_id, current_core_id=current_core_id, current_core_version_hash=current_core_version_hash,
            )
            payload = res.get("payload") or b""
        if not payload:
            return {"loaded": False, "error": "The checkpoint's file is gone.", "payload": None}
        return {
            "loaded": True,
            "skipped_version_mismatch": False,
            "payload": payload,
            "label": entry.label,
            "created_at": entry.created_at,
        }

    # ── Scheduled Save Backups & Save Manager ───────────────────────────
    def backup_save(self, profile_id: int, game_id: int, *, reason: str = "manual") -> dict[str, Any] | None:
        source = self._recorded_file(self.get_sram_record(profile_id, game_id))
        return self._copy_to_backups(profile_id, game_id, source, reason=reason) if source else None

    def _copy_to_backups(
        self, profile_id: int, game_id: int, source: Path, *, reason: str
    ) -> dict[str, Any] | None:
        data = source.read_bytes()
        digest = _sha256_bytes(data)
        if reason == "scheduled" and (last := self.list_backups(profile_id, game_id)):
            # nobody saved since the last one: another copy tells nothing new
            if last[0]["sha256"] == digest:
                return None
        bdir = self.saves_dir / "backups" / f"profile_{int(profile_id)}" / f"game_{int(game_id)}"
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        zipped = len(data) >= ZIP_BACKUPS_FROM
        dest = (bdir / f"sram_{stamp}{source.suffix}{'.gz' if zipped else ''}").resolve()
        write_whole(dest, gzip.compress(data, 6) if zipped else data)
        clock = _clock_of(source)
        if clock.is_file():
            write_whole(_clock_of(dest), clock.read_bytes())
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO game_save_backups (profile_id, game_id, backup_path, size, sha256, reason) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (int(profile_id), int(game_id), str(dest), len(data), digest, reason),
            )
            bid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM game_save_backups WHERE id = ?", (bid,)).fetchone()
            old = conn.execute(
                "SELECT id, backup_path FROM game_save_backups WHERE profile_id = ? AND game_id = ? "
                "AND reason = 'scheduled' ORDER BY id DESC LIMIT -1 OFFSET ?",
                (int(profile_id), int(game_id), SCHEDULED_BACKUPS_KEPT),
            ).fetchall()
            conn.executemany("DELETE FROM game_save_backups WHERE id = ?", [(o["id"],) for o in old])
            conn.commit()
        for o in old:
            gone = self._on_disk(o["backup_path"])
            for file in (gone, _clock_of(gone)):
                try:
                    file.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("couldn't remove the old backup %s: %s", file, exc)
        return dict(row)

    def backup_all_saves(self, *, reason: str = "scheduled") -> dict[str, Any]:
        """a copy of every battery save that changed since its last one"""
        try:
            self.note_all_srams()
        except OSError as exc:
            logger.warning("couldn't look through the battery saves: %s", exc)
        with self.db.connect() as conn:
            rows = conn.execute("SELECT profile_id, game_id FROM game_saves").fetchall()
        backed = 0
        for row in rows:
            try:
                if self.backup_save(int(row["profile_id"]), int(row["game_id"]), reason=reason):
                    backed += 1
            except OSError as exc:  # one unreadable save never costs the others their copy
                logger.warning("game %s of profile %s not backed up: %s", row["game_id"], row["profile_id"], exc)
        return {"backed_up": backed}

    def list_backups(self, profile_id: int, game_id: int) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM game_save_backups WHERE profile_id = ? AND game_id = ? "
                "ORDER BY created_at DESC, id DESC",
                (int(profile_id), int(game_id)),
            ).fetchall()
        return self._here(rows, "backup_path")

    def restore_backup(self, backup_id: int, profile_id: int | None = None) -> dict[str, Any]:
        """restore a battery-save backup; with profile_id, only that profile's own"""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_save_backups WHERE id = ?", (int(backup_id),)
            ).fetchone()
        if row is None or (profile_id is not None and int(row["profile_id"] or 0) != int(profile_id)):
            raise ValueError(f"backup {backup_id} not found")
        path = self._on_disk(row["backup_path"])
        if not path.is_file():
            raise ValueError("backup file missing on disk")
        pid, gid = int(row["profile_id"]), int(row["game_id"])
        with self.db.connect() as conn:
            playing = conn.execute(
                "SELECT 1 FROM game_sessions WHERE host_profile_id = ? AND game_id = ? "
                "AND state IN ('playing', 'paused')", (pid, gid),
            ).fetchone()
        if playing:
            raise SaveInUseError("This game is running. End it first, then restore the backup.")
        try:
            data = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
        except (OSError, EOFError, zlib.error) as exc:
            raise ValueError("That backup can't be read any more. Nothing was changed.") from exc
        ending = Path(path.name.removesuffix(".gz")).suffix
        target = self._recorded_file(self._save_row(pid, gid))
        if target is None or target.suffix != ending:
            target = self.sram_file(pid, gid).with_suffix(ending)
        now = self.read_sram(pid, gid)
        if now is not None and now != data:
            # the save being replaced is kept too: a restore can be undone
            self.backup_save(pid, gid, reason="before restore")
        clock = _clock_of(path)
        if clock.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            write_whole(_clock_of(target), clock.read_bytes())
        restored = self.write_sram(pid, gid, data, target)
        # Instant Resume brings the battery it was made with: the next start
        # would load it, and the save just restored was overwritten a moment later
        self.set_resume_aside(pid, gid, "Before the restore")
        return restored

    def set_resume_aside(self, profile_id: int, game_id: int, label: str) -> None:
        """Instant Resume kept as a save state of its own: the game starts from
        its own save"""
        with self.db.connect() as conn:
            free = conn.execute(
                "SELECT MAX(slot) + 1 FROM game_save_states WHERE profile_id = ? AND game_id = ? AND kind = 'manual'",
                (profile_id, game_id),
            ).fetchone()[0]
            conn.execute(
                "UPDATE game_save_states SET kind = 'manual', slot = ?, label = ? "
                "WHERE profile_id = ? AND game_id = ? AND kind = 'instant_resume'",
                (max(int(free or 0), FIRST_KEPT_SLOT), label, profile_id, game_id),
            )
            conn.commit()

    def last_played_at(self, profile_id: int) -> str | None:
        """the newest save or save state of this profile (the player home
        moves Continue playing up when it's recent), None when it has none"""
        self._note_all_once()
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT MAX(t) FROM ("
                "SELECT MAX(updated_at) AS t FROM game_saves WHERE profile_id = ? "
                "UNION ALL SELECT MAX(created_at) FROM game_save_states WHERE profile_id = ?)",
                (int(profile_id), int(profile_id)),
            ).fetchone()
        return row[0] if row and row[0] else None

    def continue_playing_games(self, profile_id: int, *, limit: int = 12) -> list[dict[str, Any]]:
        """Games with server-side saves or parked/resume states for Continue Playing shelf."""
        self._note_all_once()
        states = self.states_here(profile_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT g.id AS game_id, COALESCE(g.disc_set, g.name) AS game_name, s.code AS system, "
                "MAX(COALESCE(st.created_at, sv.updated_at)) AS last_played_at, "
                "MAX(CASE WHEN st.kind = 'instant_resume' THEN 1 ELSE 0 END) AS has_instant_resume, "
                "MAX(CASE WHEN sv.id IS NOT NULL THEN 1 ELSE 0 END) AS has_sram, "
                "MAX(m.cover_url) AS cover_url "
                "FROM games g "
                "JOIN game_systems s ON s.id = g.system_id "
                "LEFT JOIN game_metadata m ON m.game_id = g.id "
                "LEFT JOIN game_saves sv ON sv.game_id = g.id AND sv.profile_id = ? "
                "LEFT JOIN game_save_states st ON st.game_id = g.id AND st.id IN (SELECT value FROM json_each(?)) "
                "WHERE sv.id IS NOT NULL OR st.id IS NOT NULL "
                "GROUP BY g.id "
                "ORDER BY last_played_at DESC LIMIT ?",
                (int(profile_id), states, int(limit)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["has_instant_resume"] = bool(d["has_instant_resume"])
            d["has_sram"] = bool(d["has_sram"])
            boxart = self.db.art_for(d["game_id"], "boxart")
            d["boxart_path"] = boxart["local_path"] if boxart else None
            # what the card shows when there's no cached boxart: the remote
            # cover, then a title screen or snap (continue_art_url picks)
            snap = None
            if boxart is None:
                snap = self.db.art_for(d["game_id"], "title_screen") or self.db.art_for(
                    d["game_id"], "screenshot"
                )
            d["snap_path"] = snap["local_path"] if snap else None
            out.append(d)
        return out
