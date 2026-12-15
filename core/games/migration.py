"""bring an existing collection's metadata into soulsync: preview, then
import (#2776 #2777 #2778 #2779 #2781).

the flow, the same for a gamelist collection and a RomM server:

1. preview (a background job, cancellable): read the source, reconcile
   every record against the games soulsync owns (core/games/reconcile.py),
   and work out per field what would happen: fill an empty field, replace
   a value a lower-priority source wrote, or keep a locked / hand-edited /
   better-sourced one (a conflict, shown, never silently overwritten).
   media is checked on its own: there, missing, offline, outside the
   configured roots. how many games would still need online requests is
   counted before anything starts.
2. import (another job) with the user's choice: reuse and fill gaps
   (import, then ask online sources only for what's still missing),
   import only, scrape from scratch (skip the import, normal online
   scraping), or defer (save the setup for later). locked values change
   only for the fields the user explicitly overrides.

never: a game created, ownership or DAT verification conferred by a
metadata match, a source file written, renamed or deleted. reruns land on
the same games (game_import_links), the same media references
(game_media_refs keys) and the same copied files (content addressed).
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from core.games import field_state, media_refs, reconcile
from core.games.enrichment import _FALLBACK_KINDS, GAP_FIELDS
from core.games.errors import GamesClientError
from core.games.gamelist import (
    LAYOUT_BATOCERA,
    LAYOUT_ESDE,
    Entry,
    GamelistError,
    discover,
    parse_file,
)
from core.games.platform_folders import guess_system
from utils.logging_config import get_logger

logger = get_logger("games_migration")

MODE_FILL_GAPS = "fill_gaps"
MODE_IMPORT_ONLY = "import_only"
MODE_SCRAPE = "scrape"
MODE_DEFER = "defer"
MODES = (MODE_FILL_GAPS, MODE_IMPORT_ONLY, MODE_SCRAPE, MODE_DEFER)
MEDIA_REFERENCE = "reference"
MEDIA_COPY = "copy"
KEY_DEFERRED = "metadata_migration_deferred"
IMPORT_FIELDS = ("name", "summary", "release_date", "developer", "publisher", "genres",
                 "max_players_offline", "rating")
_KEEP = 6
_SAMPLE = 400


class MigrationError(ValueError):
    pass


@dataclass
class MigrationJob:
    id: str
    kind: str
    source: str
    status: str = "running"  # running | done | cancelled | failed
    phase: str = "Starting"
    processed: int = 0
    total: int | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    result: dict | None = None
    error: str | None = None
    config: dict = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event)
    # the preview's full rows (with the parsed entries) for the import
    rows: list[dict] = field(default_factory=list, repr=False)

    def public(self) -> dict[str, Any]:
        end = self.finished_at or time.time()
        return {
            "job_id": self.id, "kind": self.kind, "source": self.source, "status": self.status,
            "phase": self.phase, "processed": self.processed, "total": self.total,
            "elapsed_s": round(end - self.started_at, 1), "error": self.error,
            "result": self.result,
        }


_jobs: dict[str, MigrationJob] = {}
_lock = threading.Lock()
_write_lock = threading.Lock()


def get_job(job_id: str) -> MigrationJob | None:
    with _lock:
        return _jobs.get(job_id)


def latest_jobs() -> list[dict]:
    with _lock:
        jobs = sorted(_jobs.values(), key=lambda j: j.started_at, reverse=True)
    return [{k: v for k, v in j.public().items() if k != "result"} for j in jobs]


def _register(job: MigrationJob) -> None:
    with _lock:
        _jobs[job.id] = job
        done = sorted((j for j in _jobs.values() if j.status != "running"), key=lambda j: j.started_at)
        while len(_jobs) > _KEEP and done:
            _jobs.pop(done.pop(0).id, None)


def _run(job: MigrationJob, fn) -> None:
    def target():
        try:
            job.result = fn(job)
            job.status = "cancelled" if job.cancel.is_set() else "done"
        except (GamelistError, MigrationError, GamesClientError) as err:
            job.status, job.error = "failed", str(err)
        except Exception as err:  # noqa: BLE001
            logger.exception("metadata migration job %s failed", job.id)
            job.status, job.error = "failed", f"{type(err).__name__}: the migration stopped"
        finally:
            job.finished_at = time.time()
            job.phase = {"done": "Done", "cancelled": "Cancelled"}.get(job.status, "Failed")

    threading.Thread(target=target, daemon=True, name=f"games-migrate-{job.id[:6]}").start()


def cancel_job(job_id: str) -> bool:
    job = get_job(job_id)
    if job is None or job.status != "running":
        return False
    job.cancel.set()
    return True


# ── sources ──────────────────────────────────────────────────────────────
def _gamelist_entries(library, cfg: dict, job: MigrationJob, cache) -> tuple[list[Entry], dict, list[dict]]:
    layout = cfg.get("layout") or LAYOUT_BATOCERA
    if layout not in (LAYOUT_BATOCERA, LAYOUT_ESDE):
        raise MigrationError("layout must be batocera or esde")
    root = str(cfg.get("root") or "").strip()
    if not root:
        raise MigrationError("choose the collection folder")
    remaps = media_refs.parse_remaps(cfg.get("remaps") or [])
    overrides = {**library.settings.platform_folder_map, **(cfg.get("platform_map") or {})}
    sources = discover(layout, root, gamelist_root=cfg.get("gamelist_root"),
                       media_root=cfg.get("media_root"), overrides=overrides)
    if not sources:
        raise MigrationError("no gamelist.xml found there: nothing to bring in (a new collection "
                             "is scraped as usual, no migration needed)")
    roots = {p: p for p in _root_paths(cfg, sources)}
    entries: list[Entry] = []
    systems = []
    for n, src in enumerate(sources, start=1):
        if job.cancel.is_set():
            break
        job.phase = f"Reading {src.folder}/gamelist.xml ({n} of {len(sources)})"
        row = {"folder": src.folder, "system": src.system, "state": src.state,
               "options": src.options, "entries": 0, "error": None}
        try:
            got = parse_file(src, remaps, cache)
            row["entries"] = len(got)
            entries.extend(got)
        except GamelistError as err:
            row["error"] = str(err)
        systems.append(row)
    return entries, roots, systems


def _root_paths(cfg: dict, sources) -> list[str]:
    paths = []
    if cfg.get("layout") == LAYOUT_ESDE:
        if cfg.get("media_root"):
            paths.append(str(cfg["media_root"]))
        paths.extend({os.path.dirname(s.rom_dir) for s in sources})
    else:
        paths.extend({os.path.dirname(s.rom_dir) for s in sources})
    for extra in cfg.get("media_roots") or []:
        if str(extra).strip():
            paths.append(str(extra).strip())
    return [os.path.normpath(p) for p in dict.fromkeys(paths)]


def _romm_entries(library, cfg: dict, job: MigrationJob, http=None) -> tuple[list[Entry], dict, list[dict]]:
    from core.games import romm

    client = romm.client_from_settings(library.db, http=http)
    saved = romm.load_config(library.db)
    library_path = saved["library_path"] or None
    resources = saved["resources_path"] or None
    remaps = media_refs.parse_remaps(cfg.get("remaps") or [])
    chosen = {str(p.get("id")): p for p in cfg.get("platforms") or [] if isinstance(p, dict)}
    if not chosen:
        raise MigrationError("choose at least one RomM platform")
    job.phase = "Reading RomM platforms"
    platforms = {str(p["id"]): p for p in client.platforms()}
    entries: list[Entry] = []
    systems = []
    for n, (pid, pick) in enumerate(chosen.items(), start=1):
        if job.cancel.is_set():
            break
        plat = platforms.get(pid)
        if plat is None:
            systems.append({"folder": pid, "system": None, "entries": 0, "error": "not on the RomM server"})
            continue
        slug = str(plat.get("fs_slug") or plat.get("slug") or "")
        code = pick.get("system") or saved["platform_map"].get(slug) or guess_system(slug)[0]
        job.phase = f"Reading RomM {plat.get('display_name') or plat.get('name') or slug} ({n} of {len(chosen)})"
        row = {"folder": slug, "system": code, "name": plat.get("display_name") or plat.get("name"),
               "entries": 0, "error": None}
        try:
            for rom in client.iter_roms(int(pid), should_stop=job.cancel.is_set):
                full = str(rom.get("full_path") or "")
                rom_path = None
                if library_path and full:
                    rom_path = os.path.normpath(media_refs.remap(os.path.join(library_path, full), remaps))
                entry = Entry(
                    folder=slug, system=code, raw_path=full, rom_path=rom_path, rel_path=full,
                    fields=romm.rom_fields(rom), media=romm.rom_media(rom, client, resources),
                    ids=romm.rom_ids(rom), source="romm",
                )
                entry.ext_key = f"romm:{rom.get('id')}"
                entries.append(entry)
                row["entries"] += 1
                job.processed = len(entries)
        except GamesClientError as err:
            row["error"] = str(err)
        systems.append(row)
    roots = {}
    if resources:
        roots[os.path.normpath(resources)] = os.path.normpath(resources)
    for extra in cfg.get("media_roots") or []:
        if str(extra).strip():
            roots[os.path.normpath(str(extra))] = os.path.normpath(str(extra))
    return entries, roots, systems


def entry_key(entry: Entry) -> str:
    return getattr(entry, "ext_key", None) or f"{entry.folder}:{entry.rel_path.lower()}"


# ── preview ──────────────────────────────────────────────────────────────
def start_preview(library, cfg: dict, *, http=None, sync: bool = False) -> MigrationJob:
    source = cfg.get("source") or "gamelist"
    if source not in ("gamelist", "romm"):
        raise MigrationError("source must be gamelist or romm")
    job = MigrationJob(id=uuid.uuid4().hex, kind="preview", source=source, config=dict(cfg))
    _register(job)

    def work(j: MigrationJob) -> dict:
        cache = media_refs.DirCache()
        if source == "romm":
            entries, roots, systems = _romm_entries(library, cfg, j, http=http)
        else:
            entries, roots, systems = _gamelist_entries(library, cfg, j, cache)
        j.phase = "Matching records to your library"
        j.total, j.processed = len(entries), 0

        def progress(n, total):
            j.processed = n

        rows = reconcile.reconcile(entries, library.db, roots, cache=cache,
                                   should_stop=j.cancel.is_set, progress=progress)
        j.processed = len(rows)
        j.phase = "Comparing fields"
        _plan(library.db, rows, source)
        j.rows = rows
        j.config["roots"] = roots
        return _summary(rows, systems, source)

    if sync:
        job.result = work(job)
        job.status, job.finished_at, job.phase = "done", time.time(), "Done"
    else:
        _run(job, work)
    return job


def _chunks(items, n=500):
    items = list(items)
    for i in range(0, len(items), n):
        yield items[i:i + n]


def _plan(db, rows: list[dict], source: str) -> None:
    """per matched row: what each field and media kind would do"""
    ids = sorted({r["game_id"] for r in rows if r["status"] == reconcile.MATCHED})
    meta: dict[int, dict] = {}
    art: dict[int, dict[str, dict]] = {}
    names: dict[int, str] = {}
    with db.connect() as conn:
        priority = field_state.read_priority(conn)
        states = field_state.states_for_games(conn, ids)
        all_ids = ids + sorted({c for r in rows for c in r.get("candidates") or []})
        for chunk in _chunks(all_ids):
            ph = ",".join("?" * len(chunk))
            for r in conn.execute(f"SELECT id, COALESCE(disc_set, name) AS n FROM games WHERE id IN ({ph})", chunk):
                names[int(r[0])] = r[1]
        for chunk in _chunks(ids):
            ph = ",".join("?" * len(chunk))
            for r in conn.execute(f"SELECT * FROM game_metadata WHERE game_id IN ({ph})", chunk):
                meta[int(r["game_id"])] = dict(r)
            for r in conn.execute(f"SELECT game_id, kind, source FROM game_art WHERE game_id IN ({ph})", chunk):
                art.setdefault(int(r[0]), {})[r[1]] = {"source": r[2]}
    mine = field_state.rank(source, priority)
    for row in rows:
        row["game_name"] = names.get(row["game_id"]) if row["game_id"] else None
        row["candidate_names"] = [names.get(c) for c in row.get("candidates") or []]
        if row["status"] != reconcile.MATCHED:
            continue
        gid = row["game_id"]
        current = meta.get(gid, {})
        st = states.get(gid, {})
        fields = {}
        for f, incoming in row["entry"].fields.items():
            if f not in IMPORT_FIELDS:
                continue
            have = current.get(f)
            state = st.get(f) or {}
            if state.get("locked"):
                action = "keep_locked" if have != incoming else "same"
            elif field_state._empty(have):
                action = "fill"
            elif have == incoming:
                action = "same"
            elif (state.get("source") or "igdb") == field_state.USER:
                action = "keep_curated"
            elif field_state.rank(state.get("source") or "igdb", priority) < mine:
                action = "keep_better"
            else:
                action = "replace"
            fields[f] = {"action": action, "incoming": incoming, "current": have,
                         "current_source": state.get("source") or ("igdb" if not field_state._empty(have) else None)}
        row["fields"] = fields
        media = {}
        have_art = art.get(gid, {})
        for kind, check in row["media"].items():
            if check["status"] != media_refs.STATUS_OK:
                media[kind] = {"action": "unresolved", "status": check["status"]}
                continue
            if (st.get(field_state.ART_PREFIX + kind) or {}).get("locked"):
                media[kind] = {"action": "keep_locked", "status": "ok"}
                continue
            existing = have_art.get(kind)
            if existing is None:
                media[kind] = {"action": "add", "status": "ok"}
            elif field_state.art_rank(existing["source"], priority) <= field_state.art_rank(source, priority):
                media[kind] = {"action": "keep_better", "status": "ok", "current_source": existing["source"]}
            else:
                media[kind] = {"action": "replace", "status": "ok", "current_source": existing["source"]}
        row["media_plan"] = media
        after_fields = {f for f in GAP_FIELDS if not field_state._empty(current.get(f))} | {
            f for f, p in fields.items() if p["action"] in ("fill", "replace", "same")
        }
        after_kinds = set(have_art) | {k for k, p in media.items() if p["action"] in ("add", "replace")}
        missing = [f for f in GAP_FIELDS if f not in after_fields] + [
            k for k in _FALLBACK_KINDS if k not in after_kinds
        ]
        row["needs_online"] = missing


def _summary(rows: list[dict], systems: list[dict], source: str) -> dict:
    counts = {s: 0 for s in reconcile.STATUSES}
    field_counts: dict[str, dict[str, int]] = {}
    media_counts: dict[str, dict[str, int]] = {}
    media_status: dict[str, int] = {}
    needs_online = 0
    complete = 0
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        if row["status"] != reconcile.MATCHED:
            continue
        for f, p in (row.get("fields") or {}).items():
            field_counts.setdefault(f, {}).setdefault(p["action"], 0)
            field_counts[f][p["action"]] += 1
        for k, p in (row.get("media_plan") or {}).items():
            media_counts.setdefault(k, {}).setdefault(p["action"], 0)
            media_counts[k][p["action"]] += 1
            media_status[p["status"]] = media_status.get(p["status"], 0) + 1
        if row.get("needs_online"):
            needs_online += 1
        else:
            complete += 1
    conflicts = sum(
        n for per in field_counts.values() for a, n in per.items() if a in ("keep_locked", "keep_curated")
    ) + sum(n for per in media_counts.values() for a, n in per.items() if a == "keep_locked")
    return {
        "source": source,
        "entries": len(rows),
        "counts": counts,
        "systems": systems,
        "fields": field_counts,
        "media": media_counts,
        "media_status": media_status,
        "unresolved_media": sum(n for s, n in media_status.items() if s != media_refs.STATUS_OK),
        "conflicts": conflicts,
        "needs_online": needs_online,
        "complete": complete,
    }


def preview_rows(job: MigrationJob, status: str | None = None, *, offset: int = 0, limit: int = 100,
                 conflicts_only: bool = False) -> dict:
    """a page of the preview's rows, for review (matched, conflicts,
    duplicates, ambiguous, missing...)"""
    rows = job.rows
    if status:
        rows = [r for r in rows if r["status"] == status]
    if conflicts_only:
        rows = [r for r in rows if any(
            p["action"] in ("keep_locked", "keep_curated") for p in (r.get("fields") or {}).values()
        ) or any(p["action"] == "keep_locked" for p in (r.get("media_plan") or {}).values())]
    limit = max(1, min(int(limit), 500))
    page = rows[int(offset): int(offset) + limit]
    return {"total": len(rows), "offset": int(offset), "limit": limit, "rows": [_public_row(r) for r in page]}


def _public_row(row: dict) -> dict:
    e: Entry = row["entry"]
    return {
        "key": entry_key(e),
        "folder": e.folder,
        "system": e.system,
        "path": e.rel_path,
        "title": e.fields.get("name"),
        "status": row["status"],
        "how": row.get("how") or None,
        "game_id": row.get("game_id"),
        "game_name": row.get("game_name"),
        "duplicate_of": row.get("duplicate_of"),
        "candidates": [
            {"game_id": g, "name": n} for g, n in zip(row.get("candidates") or [], row.get("candidate_names") or [], strict=False)
        ],
        "fields": row.get("fields") or {},
        "media": {
            k: {**(row.get("media_plan") or {}).get(k, {}), "status": v["status"]}
            for k, v in (row.get("media") or {}).items()
        },
        "needs_online": row.get("needs_online") or [],
    }


# ── import ───────────────────────────────────────────────────────────────
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_overrides(raw) -> set[tuple[int, str]]:
    out = set()
    for item in raw or []:
        try:
            gid, f = str(item).split(":", 1)
            if f in field_state.LOCKABLE:
                out.add((int(gid), f))
        except ValueError:
            continue
    return out


def start_apply(library, preview_id: str, options: dict, *, sync: bool = False,
                http=None) -> MigrationJob:
    preview = get_job(preview_id)
    if preview is None or preview.kind != "preview":
        raise MigrationError("that preview is gone (previews are kept for a while); run it again")
    if preview.status != "done":
        raise MigrationError("the preview hasn't finished")
    mode = options.get("mode") or MODE_FILL_GAPS
    if mode not in MODES:
        raise MigrationError(f"mode must be one of {', '.join(MODES)}")
    job = MigrationJob(id=uuid.uuid4().hex, kind="apply", source=preview.source,
                       config={"mode": mode, "preview_id": preview_id})
    if mode == MODE_DEFER:
        library.db.set_setting(KEY_DEFERRED, json.dumps({
            "source": preview.source, "config": {k: v for k, v in preview.config.items() if k != "roots"},
            "options": options, "saved_at": _utc_now(),
        }))
        job.status, job.phase, job.finished_at = "done", "Saved for later", time.time()
        job.result = {"mode": mode, "deferred": True}
        _register(job)
        return job
    _register(job)

    def work(j: MigrationJob) -> dict:
        if not _write_lock.acquire(blocking=False):
            raise MigrationError("another metadata import is running")
        try:
            return _apply(library, preview, j, options, mode, http=http)
        finally:
            _write_lock.release()

    if sync:
        job.result = work(job)
        job.status, job.finished_at, job.phase = "done", time.time(), "Done"
    else:
        _run(job, work)
    return job


def _apply(library, preview: MigrationJob, job: MigrationJob, options: dict, mode: str, *, http=None) -> dict:
    db = library.db
    source = preview.source
    fields_wanted = [f for f in (options.get("fields") or IMPORT_FIELDS) if f in IMPORT_FIELDS]
    kinds_wanted = [k for k in (options.get("media_kinds") or field_state.ART_KINDS) if k in field_state.ART_KINDS]
    media_mode = options.get("media_mode") or MEDIA_REFERENCE
    replace = bool(options.get("replace", True))
    overrides = _parse_overrides(options.get("overrides"))
    matched = [r for r in preview.rows if r["status"] == reconcile.MATCHED]
    job.total, job.processed = len(matched), 0
    out = {"mode": mode, "games": 0, "fields_written": 0, "media_added": 0, "media_skipped": 0,
           "overridden": 0, "errors": [], "online": None}
    root_ids: dict[str, str] = {}
    art_cache = library.enrichment._art_cache
    romm_client = None
    if source == "romm" and any(
        str(p).startswith(("http://", "https://")) for r in matched for p in r["entry"].media.values()
    ):
        from core.games import romm as romm_mod

        romm_client = romm_mod.client_from_settings(db, http=http)
        art_cache = type(art_cache)(art_cache.cache_dir, http=romm_client._http)

    if mode != MODE_SCRAPE:
        job.phase = "Importing metadata"
        # the media roots are saved first: a settings write while the batch
        # holds the write lock would wait on itself
        if media_mode == MEDIA_REFERENCE:
            for row in matched:
                for check in (row.get("media") or {}).values():
                    root_path = check.get("root")
                    if root_path and check.get("status") == media_refs.STATUS_OK and root_path not in root_ids:
                        root_ids[root_path] = media_refs.register_root(db, root_path)
        conn = db.connect()
        try:
            priority = field_state.read_priority(conn)
            in_batch, batch_started = 0, time.monotonic()
            batch: list[tuple[Entry, bool]] = []
            for row in matched:
                if job.cancel.is_set():
                    break
                gid = int(row["game_id"])
                entry: Entry = row["entry"]
                if _needs_io(row, media_mode) and conn.in_transaction:
                    # downloads and copies run outside any write transaction
                    conn.commit()
                    batch, in_batch, batch_started = [], 0, time.monotonic()
                prepared = _prepare_media(conn, db, row, gid, source, kinds_wanted, media_mode, root_ids,
                                          art_cache, priority, out)
                if not conn.in_transaction:
                    conn.execute("BEGIN")
                conn.execute("SAVEPOINT row")
                try:
                    wrote = _apply_row(conn, db, row, entry, gid, source, fields_wanted, kinds_wanted,
                                       replace, overrides, prepared, priority, out)
                    conn.execute("RELEASE SAVEPOINT row")
                    batch.append((entry, wrote))
                except Exception as err:  # noqa: BLE001 - one record never stops the rest
                    logger.warning("metadata import of %s failed: %s", entry_key(entry), type(err).__name__)
                    out["errors"].append(f"{entry.rel_path}: {type(err).__name__}")
                    wrote = False
                    if conn.in_transaction:
                        conn.execute("ROLLBACK TO SAVEPOINT row")
                        conn.execute("RELEASE SAVEPOINT row")
                    else:
                        # sqlite rolled the whole transaction back itself (a
                        # full disk, an I/O error): the batch's earlier records
                        # went with it. say so, and go on with a fresh one
                        for lost, lost_wrote in batch:
                            out["errors"].append(f"{lost.rel_path}: rolled back with the batch")
                            out["games"] -= 1 if lost_wrote else 0
                        batch, in_batch, batch_started = [], 0, time.monotonic()
                out["games"] += 1 if wrote else 0
                job.processed += 1
                in_batch += 1
                # one transaction per 500 records, or sooner when copying is
                # slow: other writers never wait long on the lock
                if in_batch >= 500 or time.monotonic() - batch_started > 2.0:
                    conn.commit()
                    batch, in_batch, batch_started = [], 0, time.monotonic()
            conn.commit()
        finally:
            conn.close()
    if mode in (MODE_FILL_GAPS, MODE_SCRAPE) and not job.cancel.is_set():
        game_ids = sorted({int(r["game_id"]) for r in matched})
        if mode == MODE_FILL_GAPS:
            game_ids = [g for g in game_ids if any(library.enrichment.gaps(g))]
        job.phase = f"Asking online sources for {len(game_ids)} game(s)"
        job.total, job.processed = len(game_ids), 0
        summary = {"attempted": 0}
        for gid in game_ids:
            if job.cancel.is_set():
                break
            try:
                res = library.enrichment.enrich_game(gid, only_missing=(mode == MODE_FILL_GAPS))
                summary[res["state"]] = summary.get(res["state"], 0) + 1
            except Exception:  # noqa: BLE001
                summary["failed"] = summary.get("failed", 0) + 1
            summary["attempted"] += 1
            job.processed += 1
        out["online"] = summary
    out["errors"] = out["errors"][:50]
    return out


def _apply_row(conn, db, row, entry: Entry, gid: int, source: str, fields_wanted, kinds_wanted,
               replace, overrides, prepared, priority, out) -> bool:
    """one matched record, on the batch's connection (the caller commits).
    only database writes happen here: the record's media was fetched or
    copied before the transaction (``_prepare_media``)"""
    from database.games_database import upsert_metadata_in

    fields = {f: v for f, v in entry.fields.items() if f in fields_wanted}
    extra = {k: v for k, v in entry.fields.items() if k == "igdb_id"}
    wrote = False
    if fields or extra:
        written = upsert_metadata_in(conn, gid, {**fields, **extra}, source=source, replace=replace)
        changed = [f for f in fields if f in written]
        out["fields_written"] += len(changed)
        wrote = bool(changed)
    for (o_gid, f) in overrides:
        if o_gid == gid and f in fields:
            field_state.override_field(conn, gid, f, fields[f], source=source)
            out["overridden"] += 1
            wrote = True
    locked = {k for k in kinds_wanted if field_state.art_locked(conn, gid, k)}
    have = {r[0]: r[1] for r in conn.execute("SELECT kind, source FROM game_art WHERE game_id = ?", (gid,))}
    for kind in kinds_wanted:
        check = (row.get("media") or {}).get(kind)
        if not check or check["status"] != media_refs.STATUS_OK:
            continue
        # checked live, not from the preview: it may be a while old
        if kind in locked:
            out["media_skipped"] += 1
            continue
        held = have.get(kind)
        if (
            held is not None
            and held != source
            and field_state.art_rank(held, priority) <= field_state.art_rank(source, priority)
        ):
            out["media_skipped"] += 1
            continue
        local = _record_media(conn, prepared.get(kind))
        if local is None:
            out["media_skipped"] += 1
            continue
        conn.execute(
            "INSERT INTO game_art (game_id, kind, source, source_url, local_path, fetched_at) "
            "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(game_id, kind) DO UPDATE SET source = excluded.source, "
            "source_url = excluded.source_url, local_path = excluded.local_path, "
            "fetched_at = CURRENT_TIMESTAMP",
            (gid, kind, source, check.get("url") or entry.media.get(kind), local),
        )
        out["media_added"] += 1
        wrote = True
    _settle_state(conn, gid)
    conn.execute(
        "INSERT INTO game_import_links (source, source_key, game_id, fields, imported_at) "
        "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) ON CONFLICT(source, source_key) DO UPDATE SET "
        "game_id = excluded.game_id, fields = excluded.fields, imported_at = CURRENT_TIMESTAMP",
        (source, entry_key(entry), gid, json.dumps(sorted(fields))),
    )
    return wrote


def _settle_state(conn, gid: int) -> None:
    """an imported record counts as enriched only when it's actually
    complete (every gap field and art kind there): a name-only import stays
    pending, so normal scraping still fills it"""
    meta = conn.execute(
        f"SELECT {', '.join(GAP_FIELDS)} FROM game_metadata WHERE game_id = ?", (gid,)  # noqa: S608 - fixed names
    ).fetchone()
    if meta is None or any(v in (None, "", "[]") for v in tuple(meta)):
        return
    have = {r[0] for r in conn.execute("SELECT kind FROM game_art WHERE game_id = ?", (gid,))}
    if not set(_FALLBACK_KINDS) <= have:
        return
    conn.execute(
        "UPDATE game_metadata SET enrichment_state = 'enriched', enrichment_error = NULL, "
        "enriched_at = COALESCE(enriched_at, ?) WHERE game_id = ? AND enrichment_state != 'enriched'",
        (_utc_now(), gid),
    )


def _media_to_write(conn, row, gid: int, source: str, kinds_wanted, priority) -> list[str]:
    """the kinds this record would write: found, not locked, not held by a
    better source (reads only)"""
    locked = {k for k in kinds_wanted if field_state.art_locked(conn, gid, k)}
    have = {r[0]: r[1] for r in conn.execute("SELECT kind, source FROM game_art WHERE game_id = ?", (gid,))}
    out = []
    for kind in kinds_wanted:
        check = (row.get("media") or {}).get(kind)
        if not check or check["status"] != media_refs.STATUS_OK or kind in locked:
            continue
        held = have.get(kind)
        if held is not None and held != source and (
            field_state.art_rank(held, priority) <= field_state.art_rank(source, priority)
        ):
            continue
        out.append(kind)
    return out


def _needs_io(row, media_mode: str) -> bool:
    media = row.get("media") or {}
    return media_mode == MEDIA_COPY or any(c.get("url") for c in media.values())


def _prepare_media(conn, db, row, gid: int, source: str, kinds_wanted, media_mode: str, root_ids: dict,
                   art_cache, priority, out) -> dict:
    """fetch (RomM) or copy (copy mode) this record's media with NO write
    transaction open: a slow NAS or a 20 s download never holds the
    database's write lock. returns kind -> what to record"""
    from pathlib import Path

    prepared: dict = {}
    for kind in _media_to_write(conn, row, gid, source, kinds_wanted, priority):
        check = row["media"][kind]
        try:
            if check.get("url"):
                if kind in ("video", "manual"):
                    continue
                path = art_cache.fetch(check["url"], follow_redirects=False)
                if path:
                    prepared[kind] = ("path", str(path))
                continue
            root_path, rel = check.get("root"), check.get("rel")
            if not root_path or not rel:
                continue
            target = media_refs.resolve(root_path, rel)
            if target is None:
                continue
            if media_mode == MEDIA_COPY:
                # every kind into soulsync's own media folder beside the games
                # db (the data volume in Docker), content addressed
                prepared[kind] = ("ref", media_refs.MANAGED,
                                  media_refs.copy_into_managed(Path(target), kind, db), kind)
            elif root_ids.get(root_path):
                prepared[kind] = ("ref", root_ids[root_path], rel, kind)
        except Exception as err:  # noqa: BLE001 - one file never stops the record
            logger.warning("media %s for game %s couldn't be brought in: %s", kind, gid, type(err).__name__)
    return prepared


def _record_media(conn, prepared) -> str | None:
    """the game_art local_path for a prepared media file (database only)"""
    if not prepared:
        return None
    if prepared[0] == "path":
        return prepared[1]
    _tag, root, rel, kind = prepared
    return media_refs.record_ref(conn, root, rel, kind, media_refs.STATUS_OK)


# ── the whole library, outside a migration ──────────────────────────────
def _gaps_query(system: str | None) -> tuple[str, list]:
    """owned games (one row per disc set) still missing something the online
    sources fill, leaving out what they were asked for lately and didn't
    have (field_state.RETRY_DAYS)"""

    def not_tried(field: str) -> str:
        return (
            "NOT EXISTS (SELECT 1 FROM game_field_state s WHERE s.game_id = g.id "
            f"AND s.field = '{field}' AND s.tried_at > datetime('now', '-{field_state.RETRY_DAYS} days'))"
        )

    gap_sql = " OR ".join(
        [f"(COALESCE(m.{f}, '') IN ('', '[]') AND {not_tried(f)})" for f in GAP_FIELDS]
        + [f"(NOT EXISTS (SELECT 1 FROM game_art a WHERE a.game_id = g.id AND a.kind = '{k}') "
           f"AND {not_tried(field_state.ART_PREFIX + k)})" for k in _FALLBACK_KINDS]
    )
    params: list = []
    where = ("g.id IN (SELECT r.game_id FROM game_owned_files o JOIN game_roms r ON r.id = o.rom_id) "
             "AND COALESCE(g.disc_number, 0) <= 1")
    if system:
        where += " AND g.system_id = (SELECT id FROM game_systems WHERE code = ?)"
        params.append(system)
    return (f"FROM games g LEFT JOIN game_metadata m ON m.game_id = g.id WHERE {where} AND ({gap_sql})",
            params)


def count_needing_online(db, system: str | None = None) -> dict:
    """owned games still missing a field or art kind the online sources
    fill: what a gaps-only scrape would ask about, before it starts"""
    body, params = _gaps_query(system)
    where_owned = ("g.id IN (SELECT r.game_id FROM game_owned_files o JOIN game_roms r ON r.id = o.rom_id) "
                   "AND COALESCE(g.disc_number, 0) <= 1")
    with db.connect() as conn:
        total_sql = f"SELECT COUNT(*) FROM games g WHERE {where_owned}"
        total_params: list = []
        if system:
            total_sql += " AND g.system_id = (SELECT id FROM game_systems WHERE code = ?)"
            total_params.append(system)
        total = conn.execute(total_sql, total_params).fetchone()[0]
        need = conn.execute(f"SELECT COUNT(*) {body}", params).fetchone()[0]
    return {"owned": int(total), "needs_online": int(need), "complete": int(total) - int(need)}


def games_needing_online(db, system: str | None = None) -> list[int]:
    body, params = _gaps_query(system)
    with db.connect() as conn:
        rows = conn.execute(f"SELECT g.id {body} ORDER BY g.id", params).fetchall()
    return [int(r[0]) for r in rows]


def start_fill_gaps(library, system: str | None = None, *, sync: bool = False) -> MigrationJob:
    """ask the online sources only for what owned games are missing"""
    job = MigrationJob(id=uuid.uuid4().hex, kind="fill", source="online", config={"system": system})
    _register(job)

    def work(j: MigrationJob) -> dict:
        ids = games_needing_online(library.db, system)
        j.total, j.processed = len(ids), 0
        j.phase = f"Asking online sources for {len(ids)} game(s)"
        summary: dict[str, int] = {"attempted": 0}
        for gid in ids:
            if j.cancel.is_set():
                break
            try:
                res = library.enrichment.enrich_game(gid, only_missing=True)
                summary[res["state"]] = summary.get(res["state"], 0) + 1
            except Exception:  # noqa: BLE001
                summary["failed"] = summary.get("failed", 0) + 1
            summary["attempted"] += 1
            j.processed += 1
        return summary

    if sync:
        job.result = work(job)
        job.status, job.finished_at, job.phase = "done", time.time(), "Done"
    else:
        _run(job, work)
    return job


def deferred(db) -> dict | None:
    raw = db.get_setting(KEY_DEFERRED)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None
