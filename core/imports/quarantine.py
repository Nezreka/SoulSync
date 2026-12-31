"""Quarantine entry management — pure helpers for list/delete/approve/recover.

Quarantined files live in `<download_path>/ss_quarantine/` as
`<timestamp>_<original>.<ext>.quarantined` paired with a JSON sidecar
`<timestamp>_<original>.json` written by `core.imports.guards.move_to_quarantine`.

This module provides the read/write/restore primitives. Web routes are
thin glue around these. Pipeline re-run on approval is the caller's
job (we hand back `(file_path, context, bypass_check)`).
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("imports.quarantine")


_QUARANTINE_SUFFIX = ".quarantined"


# JSON-serializable scalar predicate. dict / list values get walked
# recursively; anything else is dropped during sidecar serialization.
_SAFE_SCALARS = (str, int, float, bool, type(None))


def _seconds(value: Any):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 1) if number > 0 else None


def serialize_quarantine_context(context: Any) -> Dict[str, Any]:
    """Walk a context dict and emit a JSON-safe copy.

    Drops non-serializable values (sets, custom objects, callables,
    open file handles, etc) silently — sidecar must round-trip through
    `json.dump` / `json.load` without raising. Lists are walked element
    by element; dicts are walked recursively. Anything that isn't a
    scalar / dict / list is converted to a string fallback so caller
    still sees *something* (rather than a silent drop) but won't break
    the JSON write.
    """
    if not isinstance(context, dict):
        return {}
    return _coerce_dict(context)


def _coerce_value(value: Any) -> Any:
    if isinstance(value, _SAFE_SCALARS):
        return value
    if isinstance(value, dict):
        return _coerce_dict(value)
    if isinstance(value, (list, tuple)):
        return [_coerce_value(v) for v in value]
    if isinstance(value, set):
        return [_coerce_value(v) for v in value]
    # Fallback — preserve via str() so caller sees the value's shape
    # without breaking JSON serialization.
    try:
        return str(value)
    except Exception:
        return None


def _coerce_dict(d: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in d.items():
        if not isinstance(key, str):
            try:
                key = str(key)
            except Exception:
                continue
        out[key] = _coerce_value(value)
    return out


def _entry_id_from_filename(quarantined_filename: str) -> str:
    """Derive a stable entry id from the quarantined filename.

    Strip the `.quarantined` suffix; strip the original file extension;
    return the bare `<timestamp>_<original>` stem. Sidecar uses the
    same stem with a `.json` extension, so the id pairs both sides.
    """
    base = quarantined_filename
    if base.endswith(_QUARANTINE_SUFFIX):
        base = base[: -len(_QUARANTINE_SUFFIX)]
    return Path(base).stem


def entry_id_from_quarantined_filename(quarantined_filename: str) -> str:
    """Derive a quarantine entry id from a quarantined filename or path."""
    return _entry_id_from_filename(os.path.basename(quarantined_filename))


# what get_quarantined_source_keys last read, and what it read it from. It
# runs on every search's result filter (several per album while the wishlist
# downloads), and each time it read every blocked row and parsed every sidecar
# in the quarantine folder: 6,684 rows and ~270 JSON files on one install, a
# good part of the album worker's time. A new block changes the table's count
# or newest row and a new sidecar the folder's mtime, so either reads again
# at once; the window only covers a sidecar edited in place.
_SOURCE_KEYS_WINDOW = 300.0
_source_keys_cache: Dict[str, Tuple[Any, float, frozenset]] = {}


def _source_keys_fingerprint(quarantine_dir: str) -> Tuple[Any, ...]:
    blocks: Any = None
    try:
        from database.music_database import MusicDatabase
        with MusicDatabase()._get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*), MAX(rowid) FROM quarantine_source_blocks").fetchone()
            blocks = (row[0], row[1]) if row is not None else None
    except Exception:  # noqa: BLE001 - unknown: the read below decides
        blocks = ("unknown", time.monotonic())
    try:
        st = os.stat(quarantine_dir) if quarantine_dir else None
        folder = (st.st_mtime_ns, st.st_ino) if st is not None else None
    except OSError:
        folder = None
    return (blocks, folder)


def get_quarantined_source_keys(quarantine_dir: str) -> set:
    """:func:`_read_quarantined_source_keys`, read again only when the blocks
    table or the quarantine folder changed (or after ``_SOURCE_KEYS_WINDOW``).
    Returns a fresh set the caller may change. Never raises."""
    key = str(quarantine_dir or "")
    try:
        fingerprint = _source_keys_fingerprint(quarantine_dir)
    except Exception:  # noqa: BLE001
        return _read_quarantined_source_keys(quarantine_dir)
    hit = _source_keys_cache.get(key)
    now = time.monotonic()
    if hit is not None and hit[0] == fingerprint and now - hit[1] < _SOURCE_KEYS_WINDOW:
        return set(hit[2])
    keys = _read_quarantined_source_keys(quarantine_dir)
    _source_keys_cache[key] = (fingerprint, now, frozenset(keys))
    return keys


def _read_quarantined_source_keys(quarantine_dir: str) -> set:
    """Return a set of ``(username, filename)`` tuples for every Soulseek
    source that has been quarantined.

    Used to gate the Soulseek candidate filter against re-picking the
    exact same upload that already failed post-download verification.
    Issue #652 — without this gate, the auto-wishlist processor's
    candidate ranking is deterministic, so the same `(uploader, file)`
    keeps winning the quality picker, downloading, quarantining, and
    re-queueing in an infinite loop. Users wake up to hundreds of
    duplicate `.quarantined` files for the same source URL.

    Two sources, unioned:

    - the ``quarantine_source_blocks`` table, written by
      `move_to_quarantine`. this is the durable one and the only one
      that survives the review queue being emptied.
    - the sidecar JSONs still sitting in the folder, read from
      ``context.original_search_result``. kept so installs that
      quarantined things before the table existed still gate on them,
      and so an approve/delete that half-failed can't open a hole.

    sidecars missing either field (legacy thin ones written pre-Feb
    2026, or orphaned files) are skipped, they can't gate anything.

    never raises. db, filesystem and JSON errors are all swallowed at
    debug level so nothing here can block the download pipeline. an
    empty set means "don't filter anything", which is how it behaved
    before any of this existed.
    """
    keys: set = set()

    # the durable half. sidecars only live as long as the review queue does, and
    # approve/delete/clear all delete them, so on their own they forget every
    # bad upload the moment someone tidies up. these rows don't.
    try:
        from database.music_database import MusicDatabase
        keys |= MusicDatabase().get_quarantine_source_blocks()
    except Exception as exc:
        logger.debug("get_quarantined_source_keys: db blocks unavailable: %s", exc)

    if not quarantine_dir or not os.path.isdir(quarantine_dir):
        return keys

    try:
        names = os.listdir(quarantine_dir)
    except OSError as exc:
        logger.debug("get_quarantined_source_keys: listdir failed: %s", exc)
        return keys

    for name in names:
        if not name.endswith('.json'):
            continue
        sidecar_path = os.path.join(quarantine_dir, name)
        try:
            with open(sidecar_path, encoding='utf-8') as f:
                sidecar = json.load(f)
        except Exception as exc:
            logger.debug("get_quarantined_source_keys: sidecar read failed for %s: %s", name, exc)
            continue
        if not isinstance(sidecar, dict):
            continue
        ctx = sidecar.get('context')
        if not isinstance(ctx, dict):
            continue
        osr = ctx.get('original_search_result')
        if not isinstance(osr, dict):
            continue
        username = osr.get('username') or ''
        filename = osr.get('filename') or ''
        if username and filename:
            keys.add((str(username), str(filename)))

    return keys


def quarantine_group_key(
    expected_artist: Any, expected_track: Any, context: Any = None
) -> Optional[str]:
    """Grouping key for "the same intended download target".

    #876: when several sources are downloaded for one wishlist/queue
    track they each fail verification and land in quarantine as separate
    entries. They are *alternatives for the same song*, so they should
    group together — and once the user accepts one, the rest are
    redundant failed attempts at a song they now own.

    The key identifies the *intended* target — what SoulSync was trying to
    fetch — NOT the downloaded file's own tags. That matters: the file's
    metadata is frequently *wrong* (that's why it failed acoustid /
    integrity), whereas the target is fixed and identical across every
    alternative for one song.

    Uses ISRC when available (truly universal across sources and batches).
    Falls back to normalized artist|track name, which is stable across
    different batches and sources.

    Source-specific IDs (Spotify track id, Qobuz id, uri) are intentionally
    NOT used: the same song imported from different playlists or sources gets
    different source IDs, so id-based keys break cross-batch sibling matching.

    Returns ``None`` when nothing identifies the target (no usable id and
    both name fields empty). Callers treat a ``None`` key as "its own
    singleton group" — ungroupable entries must never collapse together.
    """
    ti = {}
    if isinstance(context, dict):
        maybe_ti = context.get("track_info")
        if isinstance(maybe_ti, dict):
            ti = maybe_ti
    isrc = str(ti.get("isrc") or "").strip().lower()
    if isrc:
        return f"isrc:{isrc}"
    artist = " ".join(str(expected_artist or "").split()).lower()
    track = " ".join(str(expected_track or "").split()).lower()
    if not artist and not track:
        return None
    return f"nm:{artist}|{track}"


# {folder: {entry id: (the sidecar's mtime and size, its group key)}}
_group_keys: Dict[str, Dict[str, Tuple[Tuple[int, int], Optional[str]]]] = {}


def _sidecar_stamp(quarantine_dir: str, entry_id: str) -> Optional[Tuple[int, int]]:
    """changes when the sidecar does, None without one"""
    try:
        st = os.stat(os.path.join(quarantine_dir, f"{entry_id}.json"))
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _all_group_keys(quarantine_dir: str) -> Dict[str, Optional[str]]:
    """{entry id: group key} of everything held. a sidecar is read once, and
    again only when it changed: approving one of 500 files read all 500 (#3182)"""
    kept = _group_keys.get(quarantine_dir, {})
    fresh: Dict[str, Tuple[Tuple[int, int], Optional[str]]] = {}
    keys: Dict[str, Optional[str]] = {}
    for entry_id, name in _entry_names(quarantine_dir).items():
        stamp = _sidecar_stamp(quarantine_dir, entry_id)
        hit = kept.get(entry_id)
        if stamp is not None and hit is not None and hit[0] == stamp:
            keys[entry_id] = hit[1]
        else:
            keys[entry_id] = _build_quarantine_entry(quarantine_dir, name)["group_key"]
            # nothing is kept of a sidecar that couldn't be read
            hit = _group_keys.get(quarantine_dir, {}).get(entry_id)
        if hit is not None:
            fresh[entry_id] = hit
    # what left the folder goes from here too
    _group_keys[quarantine_dir] = fresh
    return keys


def find_quarantine_siblings(quarantine_dir: str, entry_id: str) -> List[str]:
    """Other entry ids that share ``entry_id``'s intended-target group key.

    Returns the ids of every *other* quarantine entry whose
    `expected_artist`/`expected_track` normalize to the same key as
    ``entry_id`` (see :func:`quarantine_group_key`). Excludes ``entry_id``
    itself. Returns ``[]`` when the entry is missing, has an ungroupable
    (``None``) key, or has no siblings. Never raises.
    """
    if not entry_id:
        return []
    keys = _all_group_keys(quarantine_dir)
    target_key = keys.get(entry_id)
    if target_key is None:
        return []
    return [other for other in sorted(keys, reverse=True)
            if other != entry_id and keys[other] == target_key]


def count_quarantine_entries(quarantine_dir: str) -> int:
    """how many quarantined files there are, without reading any sidecars.

    same thing list_quarantine_entries counts, one per .quarantined file, but
    it's a listdir and nothing else. the badge polls this, so it can't be doing
    N json reads every few seconds.
    """
    if not quarantine_dir or not os.path.isdir(quarantine_dir):
        return 0
    try:
        return sum(
            1 for name in os.listdir(quarantine_dir)
            if name.endswith(_QUARANTINE_SUFFIX)
            and os.path.isfile(os.path.join(quarantine_dir, name))
        )
    except OSError as exc:
        logger.debug("count_quarantine_entries: listdir failed: %s", exc)
        return 0


def _entry_names(quarantine_dir: str) -> Dict[str, str]:
    """{entry id: file name} of what is held right now, from one look at the folder"""
    if not quarantine_dir or not os.path.isdir(quarantine_dir):
        return {}
    return {_entry_id_from_filename(name): name for name in os.listdir(quarantine_dir)
            if name.endswith(_QUARANTINE_SUFFIX) and os.path.isfile(os.path.join(quarantine_dir, name))}


def quarantine_entry_ids(quarantine_dir: str, *, trigger: str = "", approvable: bool = False) -> List[str]:
    """The ids of everything held, newest first: all of it, what one check
    stopped, or what can be approved with one click.

    For "delete all <kind>" and "approve all", which have to know the whole
    list. All of it is a listdir and reads no sidecar."""
    names = _entry_names(quarantine_dir)
    ids = sorted(names, reverse=True)
    if not trigger and not approvable:
        return ids
    held = (_build_quarantine_entry(quarantine_dir, names[entry_id]) for entry_id in ids)
    return [entry["id"] for entry in held
            if (not trigger or entry["trigger"] == trigger) and (not approvable or entry["has_full_context"])]


def quarantine_entries_by_id(quarantine_dir: str, entry_ids: List[str]) -> List[Dict[str, Any]]:
    """These entries, in this order. One that is gone by now is left out."""
    names = _entry_names(quarantine_dir)
    return [_build_quarantine_entry(quarantine_dir, names[entry_id]) for entry_id in entry_ids if entry_id in names]


def quarantine_entry(quarantine_dir: str, entry_id: str) -> Optional[Dict[str, Any]]:
    """One entry, or None when it's gone. Reads its own sidecar and no other."""
    file_path, _ = _resolve_entry_paths(quarantine_dir, entry_id)
    if not file_path or not os.path.isfile(file_path):
        return None
    return _build_quarantine_entry(quarantine_dir, os.path.basename(file_path))


def _build_quarantine_entry(quarantine_dir: str, name: str) -> Dict[str, Any]:
    """Build one entry dict for a `.quarantined` file name."""
    full_path = os.path.join(quarantine_dir, name)
    entry_id = _entry_id_from_filename(name)
    sidecar_path = os.path.join(quarantine_dir, f"{entry_id}.json")
    sidecar: Dict[str, Any] = {}
    # before the read: a sidecar rewritten meanwhile is read again next time
    stamp = _sidecar_stamp(quarantine_dir, entry_id)
    if stamp is not None:
        try:
            with open(sidecar_path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                sidecar = loaded
        except Exception as exc:
            logger.debug("sidecar read failed for %s: %s", entry_id, exc)
            stamp = None

    try:
        size_bytes = os.path.getsize(full_path)
    except OSError:
        size_bytes = 0

    # Issue #608 follow-up (AfonsoG6): surface the source username
    # + filename that was originally downloaded, so the user can see
    # at a glance which uploader the bad file came from. Lives
    # under `context.original_search_result` when full context is
    # persisted; absent on legacy thin sidecars.
    ctx = sidecar.get("context") if isinstance(sidecar.get("context"), dict) else {}
    osr = ctx.get("original_search_result") if isinstance(ctx.get("original_search_result"), dict) else {}
    source_username = osr.get("username", "") if isinstance(osr, dict) else ""
    source_filename = osr.get("filename", "") if isinstance(osr, dict) else ""

    group_key = quarantine_group_key(
        sidecar.get("expected_artist", ""),
        sidecar.get("expected_track", ""),
        ctx,
    )
    if stamp is not None:
        # opening the list already knows the keys an approve asks for
        _group_keys.setdefault(quarantine_dir, {})[entry_id] = (stamp, group_key)

    return {
        "id": entry_id,
        "filename": name,
        "original_filename": sidecar.get("original_filename", name),
        "reason": sidecar.get("quarantine_reason", "Unknown reason"),
        "expected_track": sidecar.get("expected_track", ""),
        "expected_artist": sidecar.get("expected_artist", ""),
        "group_key": group_key,
        "timestamp": sidecar.get("timestamp", ""),
        "size_bytes": size_bytes,
        "has_full_context": isinstance(sidecar.get("context"), dict),
        "trigger": sidecar.get("trigger", "unknown"),
        "source_username": source_username,
        "source_filename": source_filename,
        "thumb_url": _extract_context_thumb(ctx),
        # Real probed audio quality (recorded on the context before the
        # quality/AcoustID gates) so the review UI shows what the file
        # actually is when deciding to approve/delete.
        "quality": ctx.get("_audio_quality", "") if isinstance(ctx, dict) else "",
        # how long the release said it was and how long the file is, so a
        # different cut reads at a glance (#2001). None when either is unknown
        "expected_length_s": _seconds(ctx.get("_expected_length_s")),
        "actual_length_s": _seconds((ctx.get("_integrity_checks") or {}).get("actual_length_s")
                                    if isinstance(ctx.get("_integrity_checks"), dict) else None),
        "album_extra": (
            {key: str(ctx["_album_import_extra"].get(key) or "")
             for key in ("album", "download_source")}
            if isinstance(ctx.get("_album_import_extra"), dict) else None
        ),
    }


def list_quarantine_entries(
    quarantine_dir: str, *, limit: Optional[int] = None, offset: int = 0
) -> List[Dict[str, Any]]:
    """Enumerate quarantined files paired with their sidecars.

    Returns one dict per `.quarantined` file with: id, filename,
    original_filename (from sidecar), reason, expected_track,
    expected_artist, timestamp, size_bytes, has_full_context (True
    when the sidecar carries a `context` field — required for one-click
    Approve), trigger (which check fired: integrity / acoustid /
    bit_depth / unknown).

    Orphaned `.quarantined` files (no sidecar) still surface — caller
    can delete them. Orphaned sidecars (no file) are skipped silently.
    Sorted newest-first by timestamp prefix.

    With ``limit``/``offset`` the window is selected from the sorted
    entry ids BEFORE any sidecar is read, so a paged caller only pays
    for the entries it returns.
    """
    entries: List[Dict[str, Any]] = []
    if not os.path.isdir(quarantine_dir):
        return entries

    if limit is not None or offset > 0:
        candidates = []
        for name in os.listdir(quarantine_dir):
            if not name.endswith(_QUARANTINE_SUFFIX):
                continue
            full_path = os.path.join(quarantine_dir, name)
            if not os.path.isfile(full_path):
                continue
            candidates.append((_entry_id_from_filename(name), name))
        candidates.sort(key=lambda item: item[0], reverse=True)
        window = (
            candidates[offset:offset + limit] if limit is not None
            else candidates[offset:]
        )
        return [_build_quarantine_entry(quarantine_dir, name) for _, name in window]

    for name in os.listdir(quarantine_dir):
        if not name.endswith(_QUARANTINE_SUFFIX):
            continue
        full_path = os.path.join(quarantine_dir, name)
        if not os.path.isfile(full_path):
            continue
        entries.append(_build_quarantine_entry(quarantine_dir, name))

    entries.sort(key=lambda e: e["id"], reverse=True)
    return entries


def get_quarantine_entry_context(quarantine_dir: str, entry_id: str) -> Dict[str, Any]:
    """The sidecar's embedded pipeline ``context`` dict for one entry.
    Returns {} for thin/legacy sidecars, missing entries or read errors."""
    # an id is a file name in the folder, never a path (it comes from a url)
    if not entry_id or os.path.basename(entry_id) != entry_id or entry_id in ('.', '..'):
        return {}
    # the sidecar's name is the id. looking the audio file up as well lists
    # the whole folder, and the usenet monitor asks for every entry in it:
    # 750 entries were 750 listings of 1,500 names per cycle
    sidecar_path = os.path.join(quarantine_dir, f"{entry_id}.json")
    if not os.path.isfile(sidecar_path):
        return {}
    try:
        with open(sidecar_path, encoding="utf-8") as f:
            loaded = json.load(f)
        ctx = loaded.get("context") if isinstance(loaded, dict) else None
        return ctx if isinstance(ctx, dict) else {}
    except Exception as exc:
        logger.debug("quarantine context read failed for %s: %s", entry_id, exc)
        return {}


# reduced contexts per folder: {folder: {entry id: ((mtime_ns, size), reduced)}}
_reduced_contexts: Dict[str, Dict[str, Tuple[Tuple[int, int], Any]]] = {}


def list_reduced_contexts(quarantine_dir: str,
                          reduce: Callable[[Dict[str, Any]], Any]) -> List[Dict[str, Any]]:
    """``[{"id", "context": reduce(context)}]`` for every quarantined file,
    newest first like :func:`list_quarantine_entries`.

    For a caller that asks again and again and needs a little of each context:
    a sidecar is parsed once and again only when its mtime or size changes.
    Pass the same ``reduce`` for a folder each time; what it returned is kept."""
    if not quarantine_dir or not os.path.isdir(quarantine_dir):
        _reduced_contexts.pop(str(quarantine_dir), None)
        return []
    kept = _reduced_contexts.get(str(quarantine_dir), {})
    fresh: Dict[str, Tuple[Tuple[int, int], Any]] = {}
    entries: List[Dict[str, Any]] = []
    for name in os.listdir(quarantine_dir):
        if not name.endswith(_QUARANTINE_SUFFIX):
            continue
        entry_id = _entry_id_from_filename(name)
        try:
            st = os.stat(os.path.join(quarantine_dir, f"{entry_id}.json"))
            stamp: Optional[Tuple[int, int]] = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        hit = kept.get(entry_id)
        if stamp is not None and hit is not None and hit[0] == stamp:
            reduced = hit[1]
        else:
            reduced = reduce(get_quarantine_entry_context(quarantine_dir, entry_id))
        if stamp is not None:
            fresh[entry_id] = (stamp, reduced)
        entries.append({"id": entry_id, "context": reduced})
    _reduced_contexts[str(quarantine_dir)] = fresh
    entries.sort(key=lambda e: e["id"], reverse=True)
    return entries


def _extract_context_thumb(ctx: Dict[str, Any]) -> str:
    """Album-art URL from a sidecar's pipeline context — same lookup chain the
    library-history recorder uses (album/spotify_album image, then album_info,
    then the track_info's embedded album images). Empty string when absent."""
    def _first_image(album: Any) -> str:
        if not isinstance(album, dict):
            return ""
        url = album.get("image_url") or ""
        if url:
            return url
        images = album.get("images") or []
        if images and isinstance(images[0], dict):
            return images[0].get("url", "") or ""
        return ""

    thumb = _first_image(ctx.get("album")) or _first_image(ctx.get("spotify_album"))
    if not thumb:
        album_info = ctx.get("album_info")
        if isinstance(album_info, dict):
            thumb = album_info.get("album_image_url", "") or ""
    if not thumb:
        ti = ctx.get("track_info")
        if isinstance(ti, dict):
            thumb = _first_image(ti.get("album"))
            if not thumb:
                thumb = ti.get("image_url", "") or ""
    return thumb


def _resolve_entry_paths(quarantine_dir: str, entry_id: str) -> Tuple[Optional[str], Optional[str]]:
    """Locate the `.quarantined` file + JSON sidecar for an entry id.

    Returns (file_path, sidecar_path), either may be None if missing.
    """
    if not os.path.isdir(quarantine_dir) or not entry_id:
        return None, None
    file_path: Optional[str] = None
    for name in os.listdir(quarantine_dir):
        if not name.endswith(_QUARANTINE_SUFFIX):
            continue
        if _entry_id_from_filename(name) == entry_id:
            file_path = os.path.join(quarantine_dir, name)
            break
    sidecar_path = os.path.join(quarantine_dir, f"{entry_id}.json")
    if not os.path.isfile(sidecar_path):
        sidecar_path = None
    return file_path, sidecar_path


def entry_context(quarantine_dir: str, entry_id: str) -> Optional[Dict[str, Any]]:
    """the import context saved with a quarantined file (None for a thin
    sidecar). read by name, no folder listing (#1208)."""
    if not entry_id or os.path.basename(entry_id) != entry_id or entry_id in ('.', '..'):
        return None
    sidecar_path = os.path.join(quarantine_dir, f"{entry_id}.json")
    if not os.path.isfile(sidecar_path):
        return None
    try:
        with open(sidecar_path, encoding="utf-8") as f:
            sidecar = json.load(f)
    except Exception:  # noqa: BLE001
        return None
    ctx = sidecar.get("context") if isinstance(sidecar, dict) else None
    return ctx if isinstance(ctx, dict) else None


def entry_track_info(quarantine_dir: str, entry_id: str) -> Optional[Dict[str, Any]]:
    """the track a quarantined file was downloaded for (its sidecar's
    ``context.track_info``), or None for a thin sidecar. read it before the
    entry is deleted: the delete takes the sidecar with it."""
    # the sidecar's name is the id: no folder listing (a delete of thousands
    # would read the whole folder once per entry, #1208)
    if not entry_id or os.path.basename(entry_id) != entry_id or entry_id in ('.', '..'):
        return None
    sidecar_path = os.path.join(quarantine_dir, f"{entry_id}.json")
    if not os.path.isfile(sidecar_path):
        return None
    try:
        with open(sidecar_path, encoding="utf-8") as f:
            sidecar = json.load(f)
    except Exception:  # noqa: BLE001 - an unreadable sidecar has no track to settle
        return None
    ctx = sidecar.get("context") if isinstance(sidecar, dict) else None
    ti = ctx.get("track_info") if isinstance(ctx, dict) else None
    return dict(ti) if isinstance(ti, dict) and ti.get("name") else None


def delete_quarantine_entry(quarantine_dir: str, entry_id: str) -> bool:
    """Delete the quarantined file + sidecar for the given entry id.

    Returns True if at least one of the two was removed. False when
    neither existed (entry already gone).
    """
    file_path, sidecar_path = _resolve_entry_paths(quarantine_dir, entry_id)
    removed = False
    if file_path and os.path.isfile(file_path):
        try:
            os.remove(file_path)
            removed = True
        except OSError as exc:
            logger.error("Failed to delete quarantine file %s: %s", file_path, exc)
    if sidecar_path and os.path.isfile(sidecar_path):
        try:
            os.remove(sidecar_path)
            removed = True
        except OSError as exc:
            logger.error("Failed to delete quarantine sidecar %s: %s", sidecar_path, exc)
    return removed


def delete_quarantine_entries(quarantine_dir: str, entry_ids: List[str]) -> Tuple[int, int]:
    """delete many entries with one folder listing: (deleted, missing).

    one ``delete_quarantine_entry`` per id lists the whole folder each time,
    so a few thousand ids read the folder a few thousand times."""
    wanted = {str(e) for e in entry_ids if e}
    files: Dict[str, str] = {}
    if wanted and os.path.isdir(quarantine_dir):
        for name in os.listdir(quarantine_dir):
            if name.endswith(_QUARANTINE_SUFFIX):
                entry_id = _entry_id_from_filename(name)
                if entry_id in wanted:
                    files.setdefault(entry_id, os.path.join(quarantine_dir, name))
    deleted = missing = 0
    for entry_id in entry_ids:
        removed = False
        for path in (files.pop(str(entry_id), None) if entry_id else None,
                     os.path.join(quarantine_dir, f"{entry_id}.json") if entry_id else None):
            if path and os.path.isfile(path):
                try:
                    os.remove(path)
                    removed = True
                except OSError as exc:
                    logger.error("Failed to delete quarantine entry %s: %s", path, exc)
        if removed:
            deleted += 1
        else:
            missing += 1
    return deleted, missing


def _restore_filename(quarantined_filename: str, sidecar_original: Optional[str] = None) -> str:
    """Resolve the filename to restore.

    Sidecar's `original_filename` wins when provided — it's the
    canonical record of what the file was named before quarantine.
    Otherwise parse the `<YYYYMMDD_HHMMSS>_<original>.<ext>.quarantined`
    convention written by `move_to_quarantine`, dropping the timestamp
    prefix and `.quarantined` suffix. Final fallback returns the
    quarantined filename minus the suffix unchanged.
    """
    if sidecar_original:
        return sidecar_original
    base = quarantined_filename
    if base.endswith(_QUARANTINE_SUFFIX):
        base = base[: -len(_QUARANTINE_SUFFIX)]
    parts = base.split("_", 2)
    if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
        return parts[2]
    return base


def get_quarantine_entry_stream_info(
    quarantine_dir: str, entry_id: str
) -> Optional[Tuple[str, str]]:
    """Resolve a quarantined entry to ``(file_path, original_extension)`` for
    in-app playback.

    The on-disk file carries a ``.quarantined`` suffix, so its own extension is
    useless for picking an audio MIME type. Recover the real extension from the
    sidecar's ``original_filename`` when present, else from the quarantine
    filename convention. Returns None when the entry's file can't be found.
    """
    file_path, sidecar_path = _resolve_entry_paths(quarantine_dir, entry_id)
    if not file_path or not os.path.isfile(file_path):
        return None

    sidecar_original: Optional[str] = None
    if sidecar_path:
        try:
            with open(sidecar_path, encoding="utf-8") as f:
                sidecar_original = json.load(f).get("original_filename")
        except Exception as exc:
            logger.debug("stream-info: sidecar read failed for %s: %s", entry_id, exc)

    original_name = _restore_filename(os.path.basename(file_path), sidecar_original)
    extension = os.path.splitext(original_name)[1].lower()
    return file_path, extension


def _move_with_retry(
    src: str,
    dst: str,
    attempts: int = 4,
    delay: float = 0.4,
    *,
    error_out: Optional[List[str]] = None,
) -> bool:
    """Move a file, retrying briefly on transient OS locks.

    On Windows a still-open read handle (e.g. the in-app quarantine preview
    player that just streamed the file) makes shutil.move raise
    PermissionError / WinError 32 "file in use". The handle is released a beat
    after playback stops, so a few short retries clear the common case without
    failing the whole Approve/Recover. Returns True on success.
    """
    last_exc: Optional[BaseException] = None
    for i in range(attempts):
        try:
            shutil.move(src, dst)
            return True
        except OSError as exc:
            last_exc = exc
            if i < attempts - 1:
                time.sleep(delay)
    logger.error("move failed after %d attempts: %s -> %s: %s", attempts, src, dst, last_exc)
    if error_out is not None and last_exc is not None:
        error_out.append(str(last_exc))
    return False


def approve_quarantine_entry_detailed(
    quarantine_dir: str,
    entry_id: str,
    restore_dir: str,
) -> Tuple[Optional[Tuple[str, Dict[str, Any], str]], Optional[str], int]:
    """Like :func:`approve_quarantine_entry`, plus the failure reason and HTTP status.

    Returns ``(result, error_message, status_code)`` where ``result`` is
    ``(restored_file_path, context, trigger)`` on success (``error_message`` is
    ``None``, ``status_code`` is ``200``), or ``result is None`` with the
    specific cause so the API does not report a missing file or failed move as
    a legacy thin sidecar.
    """
    file_path, sidecar_path = _resolve_entry_paths(quarantine_dir, entry_id)
    if not file_path or not sidecar_path:
        logger.warning("approve: entry %s missing file or sidecar", entry_id)
        return (
            None,
            "Quarantined file or metadata sidecar not found (it may have already been processed or deleted).",
            404,
        )

    try:
        with open(sidecar_path, encoding="utf-8") as f:
            sidecar = json.load(f)
    except Exception as exc:
        logger.error("approve: sidecar read failed for %s: %s", entry_id, exc)
        return None, f"Could not read quarantine metadata sidecar: {exc}", 500

    context = sidecar.get("context")
    if not isinstance(context, dict):
        logger.info("approve: entry %s has thin sidecar (no context) — caller should recover-to-staging", entry_id)
        return (
            None,
            "Cannot one-click approve — entry has thin sidecar (no embedded context). Use 'Recover to Staging' instead.",
            400,
        )

    trigger = str(sidecar.get("trigger", "unknown"))

    original_name = sidecar.get("original_filename") or _restore_filename(os.path.basename(file_path))
    os.makedirs(restore_dir, exist_ok=True)
    restored_path = os.path.join(restore_dir, original_name)
    restored_path = _ensure_unique_path(restored_path)

    move_errors: List[str] = []
    if not _move_with_retry(file_path, restored_path, error_out=move_errors):
        logger.error("approve: failed to restore %s -> %s (file may still be in use)",
                     file_path, restored_path)
        detail = move_errors[-1] if move_errors else "file may still be in use"
        return None, f"Could not restore quarantined file to {restore_dir} ({detail}).", 500

    try:
        os.remove(sidecar_path)
    except OSError as exc:
        logger.warning("approve: failed to remove sidecar %s: %s", sidecar_path, exc)

    # NOTE approve does NOT unblock the source, on purpose.
    #
    # it's tempting: the user looked at the file and said import it, so calling
    # it bad afterwards feels wrong. but work through both outcomes. if the
    # re-import lands, the track is in the library and nobody searches for it
    # again, so the block never costs anything. if it doesn't land, the track is
    # still wanted, and the block is the only thing making the next search pick
    # a DIFFERENT source instead of the same broken file.
    #
    # that second case is the bug TheHomeGuy reported, he approved the same
    # songs about five times. unblocking here would leave it exactly as it was.
    # the block is one specific (uploader, file), not the uploader, so nothing
    # else that person shares is affected.
    return (restored_path, context, trigger), None, 200


def approve_quarantine_entry(
    quarantine_dir: str,
    entry_id: str,
    restore_dir: str,
) -> Optional[Tuple[str, Dict[str, Any], str]]:
    """Restore a quarantined file for re-import via the post-process pipeline.

    Reads the sidecar's `context` + `trigger`, moves the file out of
    quarantine to `restore_dir` (with the original filename + extension),
    deletes the sidecar.

    Returns `(restored_file_path, context, trigger)` so the caller can
    set the appropriate `_skip_quarantine_check` bypass flag and
    dispatch the post-process pipeline.

    Returns None when:
        - the entry doesn't exist
        - the sidecar lacks a serialized `context` (legacy thin sidecar
          — caller should fall back to `recover_to_staging` instead)
        - the file move fails
    """
    result, _error, _status = approve_quarantine_entry_detailed(
        quarantine_dir, entry_id, restore_dir
    )
    return result


def recover_to_staging(
    quarantine_dir: str,
    staging_dir: str,
    entry_id: str,
) -> Optional[str]:
    """Move a quarantined file into Staging for manual import.

    Strips the timestamp prefix + `.quarantined` suffix, drops the file
    into `staging_dir` so the user can finish via the existing Import
    flow. Sidecar is removed. Used as the fallback path for legacy thin
    sidecars (no embedded `context`) where one-click Approve is
    impossible.
    """
    file_path, sidecar_path = _resolve_entry_paths(quarantine_dir, entry_id)
    if not file_path:
        return None

    sidecar_original = None
    if sidecar_path:
        try:
            with open(sidecar_path, encoding="utf-8") as f:
                sidecar_original = json.load(f).get("original_filename")
        except Exception as exc:
            logger.debug("recover: sidecar read failed for %s: %s", entry_id, exc)

    restored_name = _restore_filename(os.path.basename(file_path), sidecar_original)
    os.makedirs(staging_dir, exist_ok=True)
    target = _ensure_unique_path(os.path.join(staging_dir, restored_name))

    if not _move_with_retry(file_path, target):
        logger.error("recover: failed to move %s -> %s (file may still be in use)", file_path, target)
        return None

    if sidecar_path and os.path.isfile(sidecar_path):
        try:
            os.remove(sidecar_path)
        except OSError as exc:
            logger.warning("recover: failed to remove sidecar %s: %s", sidecar_path, exc)

    return target


@dataclass(frozen=True)
class StagingRecoveryPlan:
    """Resolved filesystem half of a journaled quarantine recovery."""

    entry_id: str
    source_path: str
    sidecar_path: Optional[str]
    target_path: str
    context: Dict[str, Any]


def plan_recover_to_staging(
    quarantine_dir: str,
    staging_dir: str,
    entry_id: str,
) -> Optional[StagingRecoveryPlan]:
    """Resolve source, target and correlation context without moving a file."""
    file_path, sidecar_path = _resolve_entry_paths(quarantine_dir, entry_id)
    if not file_path:
        return None
    sidecar: Dict[str, Any] = {}
    if sidecar_path:
        try:
            with open(sidecar_path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                sidecar = loaded
        except Exception as exc:
            logger.debug("recover plan: sidecar read failed for %s: %s", entry_id, exc)
    original = sidecar.get("original_filename")
    restored_name = _restore_filename(os.path.basename(file_path), original)
    os.makedirs(staging_dir, exist_ok=True)
    target = _ensure_unique_path(os.path.join(staging_dir, restored_name))
    context = sidecar.get("context")
    return StagingRecoveryPlan(
        entry_id=str(entry_id),
        source_path=str(file_path),
        sidecar_path=str(sidecar_path) if sidecar_path else None,
        target_path=str(target),
        context=dict(context) if isinstance(context, dict) else {},
    )


def execute_staging_recovery(plan: StagingRecoveryPlan) -> bool:
    """Move the planned file while deliberately retaining its sidecar."""
    if os.path.isfile(plan.target_path) and not os.path.exists(plan.source_path):
        return True
    if not os.path.isfile(plan.source_path):
        return False
    return _move_with_retry(plan.source_path, plan.target_path)


def finalize_staging_recovery_sidecar(plan: StagingRecoveryPlan) -> None:
    """Remove the sidecar only after the durable lifecycle commit succeeds."""
    if plan.sidecar_path and os.path.isfile(plan.sidecar_path):
        try:
            os.remove(plan.sidecar_path)
        except OSError as exc:
            logger.warning(
                "recover: failed to remove committed sidecar %s: %s",
                plan.sidecar_path,
                exc,
            )


def _ensure_unique_path(target: str) -> str:
    """Append `_(2)`, `_(3)`, ... before the extension when target exists."""
    if not os.path.exists(target):
        return target
    base, ext = os.path.splitext(target)
    counter = 2
    while True:
        candidate = f"{base}_({counter}){ext}"
        if not os.path.exists(candidate):
            return candidate
        counter += 1
