"""Collection artwork from the media server: where a card's art comes from
(#2792) and the one-way "refresh artwork from server" job (#2791).

Why this exists (#2790): an adopted Plex collection kept its server poster ON
Plex, but SoulSync never read it, so the studio card had nothing to show, and
the bulk "Refresh artwork" treated every poster-less collection as its own and
rendered member collages for them. Now the server's poster is cached here and
the art source decides what a card shows.

Art sources (``collection_definitions.art_source``; NULL = the default):

  follow     show what the server shows (Plex's chosen poster, custom and
             Kometa art included; Plex's member composite when none is chosen).
             The cached copy refreshes when the server's poster moves.
  auto       a chosen server poster when there is one, else the SoulSync collage.
  generated  the SoulSync collage (or real TMDB art, the Auto artwork button).
  custom     a poster url set by hand. Kept across syncs and refreshes.

The default: adopted collections use the studio default (``follow`` out of the
box, ``collections.art_default`` in video settings); collections SoulSync made
are ``generated``, and a hand-set url is ``custom``, as before.

Nothing here writes to the server. SoulSync pushes art only for collections it
made itself with a generated or custom poster (the old behaviour); an adopted
collection's poster on the server is never touched.

Change detection is cheap: one listing per library section gives every
collection's thumb path (Plex carries the poster's timestamp in it) or image
tag (Jellyfin). Only a key that moved downloads an image, so a second run with
unchanged posters downloads and writes nothing.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.video.collections.job_channel import JobChannel
from core.video.collections.poster_gen import is_generated_ref, posters_root
from utils.logging_config import get_logger

logger = get_logger("video.collections.server_art")

SOURCES = ("follow", "auto", "generated", "custom")
DEFAULTS = ("follow", "auto", "generated")      # what the adopted default may be
DEFAULT_KEY = "collections.art_default"
_ROUTE_PREFIX = "/api/video/collections/"
_BATCH = 25
_WORKERS = 4


# ── the art source ────────────────────────────────────────────────────────────
def get_default(db) -> str:
    try:
        v = (db.get_setting(DEFAULT_KEY) or "").strip()
    except Exception:   # noqa: BLE001 - a settings hiccup means the built-in default
        v = ""
    return v if v in DEFAULTS else "follow"


def set_default(db, value) -> bool:
    if value not in DEFAULTS:
        return False
    db.set_setting(DEFAULT_KEY, value)
    return True


def is_adopted(row: Dict[str, Any]) -> bool:
    """Adopted from the server (keep_server_art): its poster is the user's."""
    return bool(((row or {}).get("definition") or {}).get("keep_server_art"))


_SECRET_PARAM = re.compile(r"(?i)\b(x-plex-token|api_key|apikey|access_token|token)=[^&\s'\"]+")


def scrub(text) -> Optional[str]:
    """An error string with any server token in a url query blanked, so a
    failed download's message is safe to store, return and show."""
    if text is None:
        return None
    return _SECRET_PARAM.sub(lambda m: m.group(1) + "=***", str(text))


def _generated(row) -> Optional[str]:
    """The collection's generated route (poster_url only ever holds ours now;
    a stray hand-set value there is ignored)."""
    pu = (row or {}).get("poster_url")
    return pu if is_generated_ref(pu) else None


def _custom(row) -> Optional[str]:
    v = (row or {}).get("custom_poster_url")
    if v and str(v).strip():
        return str(v).strip()
    pu = (row or {}).get("poster_url")     # a legacy row the split hasn't reached
    return pu if pu and not is_generated_ref(pu) else None


def effective_source(row: Dict[str, Any], default: Optional[str] = None) -> str:
    s = (row or {}).get("art_source")
    if s in SOURCES:
        return s
    if _custom(row):
        return "custom"                  # a url set by hand is the user's choice
    if is_adopted(row):
        return default if default in DEFAULTS else "follow"
    return "generated"


def _server_real(row) -> bool:
    return bool(row.get("server_art_url")) and not row.get("server_art_composite")


def display_poster(row: Dict[str, Any], default: Optional[str] = None) -> Optional[str]:
    """The url a card shows, or None (the card shows its monogram)."""
    src = effective_source(row, default)
    server = row.get("server_art_url") or None
    generated = _generated(row)
    if src == "custom":
        return _custom(row)
    if src == "generated":
        return generated
    if src == "auto":
        return server if _server_real(row) else (generated or server)
    return server or generated            # follow


def display_kind(row: Dict[str, Any], default: Optional[str] = None) -> str:
    """What the card is showing, in words the editor can print:
    server | composite | generated | custom | none."""
    url = display_poster(row, default)
    if not url:
        return "none"
    if url == row.get("server_art_url"):
        return "composite" if row.get("server_art_composite") else "server"
    if is_generated_ref(url):
        return "generated"
    return "custom"


def pushes_art(row: Dict[str, Any]) -> bool:
    """Whether a sync uploads this collection's poster to the server. Only
    collections SoulSync made, with SoulSync's own art; never an adopted one."""
    if is_adopted(row):
        return False
    return effective_source(row) in ("generated", "custom")


def pushed_poster(row: Dict[str, Any]) -> Optional[str]:
    """The poster a sync uploads: the custom url for Custom, the generated
    route for Generated (never a hand url under Generated), else None."""
    if not pushes_art(row):
        return None
    return _custom(row) if effective_source(row) == "custom" else _generated(row)


def needs_generated(row: Dict[str, Any], default: Optional[str] = None) -> bool:
    """Whether default-on art should render a collage for this collection: a
    Generated one without a poster yet, or a follow/auto one whose server was
    checked and had nothing to show. Never before the server was asked (an
    adopted collection's first look must be its own poster, #2790)."""
    if _generated(row):
        return False
    src = effective_source(row, default)
    if src == "generated":
        return True
    if src == "custom" or not row.get("server_art_at"):
        return False
    if src == "auto":
        return not _server_real(row)
    return not row.get("server_art_url")


def enrich(row: Dict[str, Any], default: Optional[str] = None) -> Dict[str, Any]:
    """Add the art fields the studio reads to a definition row."""
    row["art_source_effective"] = effective_source(row, default)
    # what "Default" means for this one (the editor's label)
    row["art_source_default"] = effective_source(dict(row, art_source=None), default)
    row["art_adopted"] = is_adopted(row)
    row["display_poster"] = display_poster(row, default)
    row["display_kind"] = display_kind(row, default)
    row["custom_poster_url"] = _custom(row)
    if row.get("server_art_error"):
        row["server_art_error"] = scrub(row["server_art_error"])
    return row


# ── the on-disk cache ─────────────────────────────────────────────────────────
def server_art_path(definition_id, root: Optional[Path] = None) -> Path:
    return Path(root or posters_root()) / f"{int(definition_id)}.server.img"


def read_server_art(definition_id, root: Optional[Path] = None) -> Optional[bytes]:
    try:
        p = server_art_path(definition_id, root)
        return p.read_bytes() if p.is_file() else None
    except OSError:
        return None


def server_art_route(definition_id, data: bytes) -> str:
    return (f"{_ROUTE_PREFIX}{int(definition_id)}/poster?art=server"
            f"&v={hashlib.sha1(data).hexdigest()[:8]}")


def image_mimetype(data: bytes) -> Optional[str]:
    """jpeg/png/webp by magic bytes, None for anything that isn't an image."""
    if not data:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _store(definition_id, data: bytes, root: Optional[Path]) -> str:
    path = server_art_path(definition_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")   # never shared by two writers
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return server_art_route(definition_id, data)


def forget(definition_id, root: Optional[Path] = None) -> None:
    """A deleted collection's cached server poster goes too."""
    try:
        server_art_path(definition_id, root).unlink(missing_ok=True)
    except OSError:
        logger.debug("removing the server poster of %s failed", definition_id, exc_info=True)


# ── plan: what a refresh would do, from one cheap listing ────────────────────
def _linked(db, source) -> Dict[int, str]:
    out = {}
    for s in db.list_collection_syncs() or []:
        if s.get("server_source") == source.server_name and s.get("server_id"):
            out[int(s["definition_id"])] = str(s["server_id"])
    return out


def _rows(db, ids) -> List[Dict[str, Any]]:
    rows = db.list_collection_definitions(with_definition=True) or []
    if ids is not None:
        want = {int(i) for i in ids}
        rows = [r for r in rows if int(r["id"]) in want]
    return rows


def plan(db, source, *, ids=None, filter: str = "all", media_type: Optional[str] = None,
         include_custom: bool = False, only_following: bool = False,
         root: Optional[Path] = None) -> Dict[str, Any]:
    """Classify every candidate collection without downloading anything.

    Returns {ok, server, items:[{id, name, media_type, server_id, key,
    composite, action, reason, takeover}], counts}. action is update |
    unchanged | skip | fail. ``filter``: all | missing (shows no art) |
    generated (shows a SoulSync collage). ``only_following`` is the sync's
    pass: just follow/auto collections, quietly."""
    default = get_default(db)
    rows = _rows(db, ids)
    if media_type in ("movie", "show"):
        rows = [r for r in rows if (r.get("media_type") or "movie") == media_type]
    if filter == "missing":
        rows = [r for r in rows if not display_poster(r, default)]
    elif filter == "generated":
        rows = [r for r in rows if is_generated_ref(display_poster(r, default))]

    linked = _linked(db, source)
    index, index_error = None, None

    def wanted(r):
        src = effective_source(r, default)
        if only_following and src not in ("follow", "auto"):
            return False
        return (int(r["id"]) in linked and src != "generated"
                and (src != "custom" or include_custom))

    # the listing reads every library section: only when something needs it
    if any(wanted(r) for r in rows):
        try:
            index = source.collection_art_index()
        except Exception as e:   # noqa: BLE001 - unreachable: every item keeps its art
            index_error = scrub(str(e) or e.__class__.__name__)
            logger.warning("collection art: the server listing failed: %s", index_error)

    items = []
    for r in rows:
        did = int(r["id"])
        src = effective_source(r, default)
        it = {"id": did, "name": r.get("name"), "media_type": r.get("media_type") or "movie",
              "server_id": linked.get(did), "key": None, "composite": False,
              "source": src, "action": "skip", "reason": None, "takeover": False,
              "mark_checked": False}
        if only_following and src not in ("follow", "auto"):
            continue
        if did not in linked:
            it["reason"] = "not on the server yet (sync it first)"
        elif src == "generated":
            it["reason"] = "artwork source is Generated"
        elif src == "custom" and not include_custom:
            it["reason"] = "custom poster, protected"
        elif index_error is not None:
            it.update(action="fail", reason=f"server unreachable: {index_error}")
        elif linked[did] not in index:
            it.update(action="fail", reason="not found on the server")
        else:
            entry = index[linked[did]] or {}
            key = entry.get("key")
            it["key"], it["composite"] = key, bool(entry.get("composite"))
            it["takeover"] = src == "custom"
            if not key:
                it["reason"] = "no poster on the server"
                it["mark_checked"] = not r.get("server_art_at")
            elif (key == r.get("server_art_key") and r.get("server_art_url")
                  and server_art_path(did, root).is_file() and not it["takeover"]):
                it.update(action="unchanged", reason="poster unchanged")
            else:
                it.update(action="update",
                          reason="new poster on the server" if r.get("server_art_url")
                          else "poster not cached yet")
        items.append(it)

    counts = {a: sum(1 for i in items if i["action"] == a)
              for a in ("update", "unchanged", "skip", "fail")}
    return {"ok": True, "server": source.server_name, "items": items, "counts": counts,
            "error": index_error}


# ── apply: download what moved, keep the rest ────────────────────────────────
def _fetch(source, it) -> tuple:
    try:
        data = source.fetch_collection_art(it["server_id"], it["key"])
    except Exception as e:   # noqa: BLE001 - one bad download never stops the batch
        return None, scrub(f"download failed: {e}")
    if not data:
        return None, "download failed: the server sent nothing"
    if not image_mimetype(data):
        return None, "download failed: the server didn't send an image"
    return data, None


def apply_plan(db, source, items, *, on_item: Optional[Callable] = None,
               root: Optional[Path] = None, workers: int = _WORKERS) -> Dict[str, int]:
    """Carry out a plan's update items in batches (downloads on a small pool,
    writes after each batch). A failure keeps the cached art and records why.
    Never writes to the server. ``on_item(item)`` fires as each one settles,
    with item['outcome'] set (updated | unchanged | skipped | failed)."""
    counts = {"updated": 0, "unchanged": 0, "skipped": 0, "failed": 0}

    def settle(it, outcome, reason=None):
        it["outcome"] = outcome
        if reason:
            it["reason"] = reason
        counts[outcome] += 1
        if on_item:
            try:
                on_item(it)
            except Exception:   # noqa: BLE001 - a progress hook can't kill the run
                pass

    todo = []
    for it in items:
        if it["action"] == "update":
            todo.append(it)
            continue
        if it.get("mark_checked"):
            try:
                db.set_collection_server_art(it["id"], key=None, url=None, composite=False)
            except Exception:   # noqa: BLE001
                logger.debug("mark checked failed for %s", it["id"], exc_info=True)
        if it["action"] == "fail":
            try:
                db.note_collection_server_art_error(it["id"], it.get("reason"))
            except Exception:   # noqa: BLE001
                pass
        settle(it, {"unchanged": "unchanged", "fail": "failed"}.get(it["action"], "skipped"))

    from concurrent.futures import ThreadPoolExecutor
    for start in range(0, len(todo), _BATCH):
        batch = todo[start:start + _BATCH]
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(batch)))) as ex:
            fetched = list(ex.map(lambda it: _fetch(source, it), batch))
        for it, (data, err) in zip(batch, fetched, strict=True):
            if err:
                db.note_collection_server_art_error(it["id"], err)
                settle(it, "failed", err)
                continue
            try:
                url = _store(it["id"], data, root)
                db.set_collection_server_art(
                    it["id"], key=it["key"], url=url, composite=it["composite"],
                    art_source="follow" if it.get("takeover") else None)
                settle(it, "updated", "cached from the server")
            except Exception as e:   # noqa: BLE001 - a disk error keeps the old art
                logger.exception("storing server art failed for %s", it["id"])
                db.note_collection_server_art_error(it["id"], scrub(f"could not save: {e}"))
                settle(it, "failed", scrub(f"could not save: {e}"))
    return counts


def refresh_following(db, source, *, ids=None, root: Optional[Path] = None) -> Dict[str, int]:
    """The sync's pass: re-cache the poster of every follow/auto collection
    whose server poster moved. One listing, downloads only for what changed.
    Runs as the refresh job (same lock, same live progress, so a first pass
    over hundreds of adopted collections shows up), and is skipped while a
    manual refresh runs. Never raises; an unreachable server keeps every poster."""
    empty = {"updated": 0, "unchanged": 0, "skipped": 0, "failed": 0}
    if source is None or not hasattr(source, "collection_art_index"):
        return empty
    if not _channel.acquire():
        logger.info("collection art: a refresh is running, the sync's pass is skipped")
        return empty
    try:
        _OPTIONS.clear()
        _OPTIONS.update({"only_following": True})
        r = run_refresh(db, source, ids=ids, only_following=True, root=root)
        return {k: r.get(k, 0) for k in empty}
    except Exception as e:   # noqa: BLE001 - art never fails a sync
        logger.exception("collection server-art pass failed")
        _JOB.update(phase="error", error=scrub(str(e)))
        return empty
    finally:
        _channel.release()


# ── the refresh job (#2791) ───────────────────────────────────────────────────
_channel = JobChannel("collections:server-art",
                      {"done": 0, "total": 0, "updated": 0, "unchanged": 0,
                       "skipped": 0, "failed": 0, "name": None, "error": None})
_JOB = _channel.job
_RESULTS: List[Dict[str, Any]] = []
_OPTIONS: Dict[str, Any] = {}


def set_server_art_progress_emitter(fn) -> None:
    _channel.set_emitter(fn)


def status(*, with_results: bool = False) -> dict:
    s = _channel.status()
    s["options"] = dict(_OPTIONS)
    if with_results or s.get("phase") in ("done", "error"):
        s["results"] = [{"id": it.get("id"), "name": it.get("name"),
                         "media_type": it.get("media_type"), "outcome": it.get("outcome"),
                         "reason": scrub(it.get("reason"))} for it in _RESULTS]
    s["error"] = scrub(s.get("error"))
    return s


def _source_or_error(source):
    if source is None:
        from core.video.collections.sync import get_collection_source
        source = get_collection_source()
    if source is None or not hasattr(source, "collection_art_index"):
        return None, "No video server configured (or it can't read collection artwork)"
    return source, None


def preview(db, *, source=None, **opts) -> dict:
    source, err = _source_or_error(source)
    if err:
        return {"ok": False, "error": err}
    return plan(db, source, **opts)


def start_refresh(db, *, source=None, root: Optional[Path] = None, **opts) -> dict:
    """Start the refresh in the background; {ok, total} at once, or {ok: False}
    when one is running or there is no server."""
    source, err = _source_or_error(source)
    if err:
        return {"ok": False, "error": err}
    if not _channel.acquire():
        return {"ok": False, "error": "a server artwork refresh is already running"}
    _RESULTS.clear()
    _OPTIONS.clear()
    _OPTIONS.update({k: v for k, v in opts.items() if k != "ids"})
    threading.Thread(target=_run, args=(db, source, root, opts),
                     name="collection-server-art", daemon=True).start()
    return {"ok": True}


def run_refresh(db, source, *, root: Optional[Path] = None, **opts) -> dict:
    """The job body, synchronous (tests drive it directly)."""
    _RESULTS.clear()
    _JOB.update(phase="planning")
    _channel.emit(force=True)
    p = plan(db, source, root=root, **opts)
    items = p["items"]
    _JOB.update(phase="running", total=len(items))
    _channel.emit(force=True)

    def on_item(it):
        _RESULTS.append(it)
        key = {"updated": "updated", "unchanged": "unchanged",
               "skipped": "skipped", "failed": "failed"}[it["outcome"]]
        _JOB[key] = _JOB.get(key, 0) + 1
        _JOB.update(done=len(_RESULTS), name=it.get("name"))
        _channel.emit()

    counts = apply_plan(db, source, items, on_item=on_item, root=root)
    _JOB.update(phase="done", error=scrub(p.get("error")))
    return {"ok": True, **counts}


def _run(db, source, root, opts) -> None:
    try:
        run_refresh(db, source, root=root, **opts)
    except Exception as e:   # noqa: BLE001 - the thread must never die silently
        logger.exception("collection server-art refresh crashed")
        _JOB.update(phase="error", error=scrub(str(e)))
    finally:
        _channel.release()


__all__ = ["SOURCES", "DEFAULTS", "get_default", "set_default", "effective_source",
           "display_poster", "display_kind", "pushes_art", "needs_generated", "enrich",
           "is_adopted", "read_server_art", "server_art_path", "image_mimetype", "plan",
           "apply_plan", "refresh_following", "scrub", "forget", "pushed_poster", "preview", "start_refresh", "run_refresh",
           "status", "set_server_art_progress_emitter"]
