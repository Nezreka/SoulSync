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

import hashlib
import os
import re
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.games.settings import GamesSettings
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_saves")

#: where saves go when the games settings name no folder. a module value so
#: the tests point it at a temp folder (they wrote into the repo's config/)
DEFAULT_SAVES_DIR = "config/games_saves"

INSURANCE_RING_SIZE = 3
CORE_MISMATCH_TOAST = "Core updated — resumed from last in-game save"
#: scheduled backups kept per game and profile, the newest first (one made by
#: hand, or before a restore, is never taken away)
SCHEDULED_BACKUPS_KEPT = 30

#: where a state the player didn't put anywhere goes, past the quick-save slots
FIRST_KEPT_SLOT = 100
#: a cartridge's clock, in a file beside its battery save (services/emu_host)
CLOCK_SUFFIX = ".rtc"
_SRAM_NAME_RE = re.compile(r"^game_(\d+)\.srm$")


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

    # ── Durable SRAM ────────────────────────────────────────────────────
    def sram_file(self, profile_id: int, game_id: int) -> Path:
        """where a game's battery save lives: the game host reads and writes
        this file itself"""
        return (self.saves_dir / "sram" / f"profile_{int(profile_id)}" / f"game_{int(game_id)}.srm").resolve()

    def write_sram(self, profile_id: int, game_id: int, data: bytes) -> dict[str, Any]:
        path = self.sram_file(profile_id, game_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_whole(path, data)
        return self._record_sram(profile_id, game_id, path, data)

    def note_sram(self, profile_id: int, game_id: int) -> dict[str, Any] | None:
        """the record of a game's battery save, brought up to date with the
        file the game host wrote. nothing told the database about that file:
        backups found no saves, and the save manager said there were none"""
        path = self.sram_file(profile_id, game_id)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_saves WHERE profile_id = ? AND game_id = ?",
                (int(profile_id), int(game_id)),
            ).fetchone()
        known = dict(row) if row else None
        try:
            st = path.stat()
        except OSError:
            return known
        written = datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        if not st.st_size or (known and known["size"] == st.st_size and str(known["updated_at"]) >= written):
            return known
        try:
            return self._record_sram(profile_id, game_id, path, path.read_bytes(), updated_at=written)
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
                    self.note_sram(int(pid), int(m.group(1)))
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
                "error": "state file missing on disk",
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
        out = []
        for r in rows:
            d = dict(r)
            if current_core_id and current_core_version_hash:
                d["compatible"] = (d["core_id"], d["core_version_hash"]) == (
                    current_core_id,
                    current_core_version_hash,
                )
            else:
                d["compatible"] = True
            out.append(d)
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
        rec = self.get_sram_record(profile_id, game_id)
        source = self._on_disk(rec["sram_path"]) if rec and rec["sram_path"] else None
        if source is None or not source.is_file():
            return None
        data = source.read_bytes()
        digest = _sha256_bytes(data)
        if reason == "scheduled" and (last := self.list_backups(profile_id, game_id)):
            # nobody saved since the last one: another copy tells nothing new
            if last[0]["sha256"] == digest and self._on_disk(last[0]["backup_path"]).is_file():
                return None
        bdir = self.saves_dir / "backups" / f"profile_{int(profile_id)}" / f"game_{int(game_id)}"
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        dest = (bdir / f"sram_{stamp}.srm").resolve()
        write_whole(dest, data)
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
        return [dict(r) for r in rows]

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
        data = path.read_bytes()
        now = self.read_sram(pid, gid)
        if now is not None and now != data:
            # the save being replaced is kept too: a restore can be undone
            self.backup_save(pid, gid, reason="before restore")
        clock = _clock_of(path)
        if clock.is_file():
            target = _clock_of(self.sram_file(pid, gid))
            target.parent.mkdir(parents=True, exist_ok=True)
            write_whole(target, clock.read_bytes())
        restored = self.write_sram(pid, gid, data)
        self._set_resume_aside(pid, gid)
        return restored

    def _set_resume_aside(self, profile_id: int, game_id: int) -> None:
        """Instant Resume brings the battery it was made with: the next start
        would load it, and the save just restored was overwritten a moment
        later. it's kept as a save state of its own, and the game starts from
        the restored save"""
        with self.db.connect() as conn:
            free = conn.execute(
                "SELECT MAX(slot) + 1 FROM game_save_states WHERE profile_id = ? AND game_id = ? AND kind = 'manual'",
                (profile_id, game_id),
            ).fetchone()[0]
            conn.execute(
                "UPDATE game_save_states SET kind = 'manual', slot = ?, label = 'Before the restore' "
                "WHERE profile_id = ? AND game_id = ? AND kind = 'instant_resume'",
                (max(int(free or 0), FIRST_KEPT_SLOT), profile_id, game_id),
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
                "LEFT JOIN game_save_states st ON st.game_id = g.id AND st.profile_id = ? "
                "WHERE sv.id IS NOT NULL OR st.id IS NOT NULL "
                "GROUP BY g.id "
                "ORDER BY last_played_at DESC LIMIT ?",
                (int(profile_id), int(profile_id), int(limit)),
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
