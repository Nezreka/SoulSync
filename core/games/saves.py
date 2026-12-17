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
import shutil
import threading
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


@dataclass
class InsuranceEntry:
    slot: int
    core_id: str
    core_version_hash: str
    payload: bytes
    label: str
    created_at: str
    state_id: int | None = None


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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
    def write_sram(self, profile_id: int, game_id: int, data: bytes) -> dict[str, Any]:
        sram_dir = self.saves_dir / "sram" / f"profile_{int(profile_id)}"
        sram_dir.mkdir(parents=True, exist_ok=True)
        path = (sram_dir / f"game_{int(game_id)}.srm").resolve()
        path.write_bytes(data)
        digest = _sha256_bytes(data)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_saves (profile_id, game_id, sram_path, size, sha256, updated_at) "
                "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(profile_id, game_id) DO UPDATE SET "
                "sram_path = excluded.sram_path, size = excluded.size, "
                "sha256 = excluded.sha256, updated_at = CURRENT_TIMESTAMP",
                (int(profile_id), int(game_id), str(path), len(data), digest),
            )
            row = conn.execute(
                "SELECT * FROM game_saves WHERE profile_id = ? AND game_id = ?",
                (int(profile_id), int(game_id)),
            ).fetchone()
            conn.commit()
        return dict(row)

    def read_sram(self, profile_id: int, game_id: int) -> bytes | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT sram_path FROM game_saves WHERE profile_id = ? AND game_id = ?",
                (int(profile_id), int(game_id)),
            ).fetchone()
        if not row or not row["sram_path"]:
            return None
        path = self._on_disk(row["sram_path"])
        return path.read_bytes() if path.is_file() else None

    def get_sram_record(self, profile_id: int, game_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_saves WHERE profile_id = ? AND game_id = ?",
                (int(profile_id), int(game_id)),
            ).fetchone()
        return dict(row) if row else None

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
        state_dir = self.saves_dir / "states" / f"profile_{int(profile_id)}" / f"game_{int(game_id)}"
        state_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{kind}_slot{int(slot)}_{int(datetime.now(timezone.utc).timestamp() * 1000)}.state"
        path = (state_dir / fname).resolve()
        path.write_bytes(payload)

        with self.db.connect() as conn:
            if kind in ("manual", "instant_resume"):
                # Replace prior state in the same manual/instant_resume slot cleanly.
                old_rows = conn.execute(
                    "SELECT id, state_path FROM game_save_states "
                    "WHERE profile_id = ? AND game_id = ? AND kind = ? AND slot = ?",
                    (int(profile_id), int(game_id), kind, int(slot)),
                ).fetchall()
                for old in old_rows:
                    self._on_disk(old["state_path"]).unlink(missing_ok=True)
                conn.execute(
                    "DELETE FROM game_save_states "
                    "WHERE profile_id = ? AND game_id = ? AND kind = ? AND slot = ?",
                    (int(profile_id), int(game_id), kind, int(slot)),
                )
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
        with self._insurance_lock:
            ring = self._insurance_rings.setdefault(
                session_id, deque(maxlen=INSURANCE_RING_SIZE)
            )
            next_slot = len(ring) % INSURANCE_RING_SIZE
            entry = InsuranceEntry(
                slot=next_slot,
                core_id=core_id,
                core_version_hash=core_version_hash,
                payload=bytes(payload),
                label=label,
                created_at=_utc_now(),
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
                entry.state_id = int(saved["id"])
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

    def list_insurance(self, session_id: str) -> list[dict[str, Any]]:
        with self._insurance_lock:
            ring = list(self._insurance_rings.get(session_id, ()))
        return [
            {
                "index": idx,
                "slot": e.slot,
                "core_id": e.core_id,
                "core_version_hash": e.core_version_hash,
                "size": len(e.payload),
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
        if (entry.core_id, entry.core_version_hash) != (current_core_id, current_core_version_hash):
            return {
                "loaded": False,
                "skipped_version_mismatch": True,
                "fallback": "sram",
                "toast": CORE_MISMATCH_TOAST,
                "payload": None,
            }
        return {
            "loaded": True,
            "skipped_version_mismatch": False,
            "payload": entry.payload,
            "label": entry.label,
            "created_at": entry.created_at,
        }

    # ── Scheduled Save Backups & Save Manager ───────────────────────────
    def backup_save(self, profile_id: int, game_id: int, *, reason: str = "manual") -> dict[str, Any] | None:
        rec = self.get_sram_record(profile_id, game_id)
        if not rec or not self._on_disk(rec["sram_path"]).is_file():
            return None
        bdir = self.saves_dir / "backups" / f"profile_{int(profile_id)}" / f"game_{int(game_id)}"
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        dest = (bdir / f"sram_{stamp}.srm").resolve()
        shutil.copy2(self._on_disk(rec["sram_path"]), dest)
        data = dest.read_bytes()
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO game_save_backups (profile_id, game_id, backup_path, size, sha256, reason) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (int(profile_id), int(game_id), str(dest), len(data), _sha256_bytes(data), reason),
            )
            bid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM game_save_backups WHERE id = ?", (bid,)).fetchone()
            conn.commit()
        return dict(row)

    def backup_all_saves(self, *, reason: str = "scheduled") -> dict[str, Any]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT profile_id, game_id FROM game_saves").fetchall()
        backed = 0
        for row in rows:
            if self.backup_save(int(row["profile_id"]), int(row["game_id"]), reason=reason):
                backed += 1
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
        return self.write_sram(int(row["profile_id"]), int(row["game_id"]), path.read_bytes())

    def last_played_at(self, profile_id: int) -> str | None:
        """the newest save or save state of this profile (the player home
        moves Continue playing up when it's recent), None when it has none"""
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
