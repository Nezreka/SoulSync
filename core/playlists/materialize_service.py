"""Build a playlist's materialized folder from a FINISHED organize-by-playlist
download batch.

The batch already carries the real on-disk location of every resolved track:

  - **owned** tracks → ``analysis_results[*]['matched_file_path']`` (the library
    matcher's result, captured during analysis), and
  - **downloaded** tracks → ``download_tasks[tid]['final_file_path']`` (where the
    import landed).

So this is pure stitching + filesystem work: **no re-matching, no source-ID
lookup, no mirrored-playlist resolution**. It works for any organize-by-playlist
download, mirrored or not, and for the all-owned case (where nothing downloads).

Each stored path is run through ``resolve_library_file_path`` — the same resolver
playback uses — so a DB path that's host-formatted (Docker) maps to the real file
the container can see; a freshly-downloaded path already exists and passes
through unchanged.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, List, Optional

from core.imports.paths import (
    config_root_path, import_owner_id, library_root_for_profile,
)
from core.playlists.materialize import (
    RebuildSummary,
    normalize_mode,
    rebuild_playlist_folder,
)
from utils.logging_config import get_logger

logger = get_logger("playlists.materialize")


def _profile(context, fallback=1):
    return int(context.get("profile_id") or fallback or 1)


def _source(context):
    # playlist_source is an explicit request field; older batch_source values
    # were guessed from ID prefixes, which misclassifies bare numeric IDs.
    return str(context.get("playlist_source") or context.get("source")
               or context.get("batch_source") or "spotify").strip().lower()


def _batch_ref(batch):
    return (batch.get("source_playlist_ref") or batch.get("source_playlist_id")
            or batch.get("playlist_id"))


def _resolve_batch_playlist(db, batch, profile_id):
    source = _source(batch)
    if batch.get("mirrored_playlist_id") is not None:
        return db.get_mirrored_playlist(int(batch["mirrored_playlist_id"]), profile_id=profile_id)
    ref = _batch_ref(batch)
    if ref:
        return db.resolve_mirrored_playlist(ref, profile_id, default_source=source)
    # Older batches have only the playlist label. A unique owner/source match
    # recovers the canonical identity; ambiguous labels grant no prune authority.
    candidates = [pl for pl in (db.get_mirrored_playlists(profile_id) or [])
                  if _profile(pl, profile_id) == profile_id and _source(pl) == source
                  and pl.get("name") == batch.get("playlist_name")]
    return candidates[0] if len(candidates) == 1 else None


def playlist_output_identity(playlist: dict, *, profile_id: int = 1, batch: bool = False):
    """Return a stable folder key and readable manifest provenance.

    Source IDs, rather than display names or transient download batch IDs, join
    completion and mirror rebuilds. Name-only historical payloads are explicitly
    weak identities and must never authorize pruning.
    """
    owner = _profile(playlist, profile_id)
    source = _source(playlist)
    source_id = playlist.get("source_playlist_id") or (playlist.get("source_playlist_ref") if batch else None)
    if source_id:
        source_id = str(source_id).strip()
        if source_id.startswith(("http://", "https://", "spotify:")):
            from core.playlists.source_refs import normalize_mirrored_source_ref
            source_id = normalize_mirrored_source_ref(source, source_id).source_playlist_id
        kind, ref = "source", source_id
    elif not batch and playlist.get("id") is not None:
        kind, ref = "mirror", str(playlist["id"])
    elif batch and playlist.get("mirrored_playlist_id") is not None:
        kind, ref = "mirror", str(playlist["mirrored_playlist_id"])
    elif batch and playlist.get("playlist_id"):
        from core.playlists.source_refs import extract_mirrored_pk
        raw_ref = str(playlist["playlist_id"])
        mirror_id = extract_mirrored_pk(raw_ref)
        if mirror_id is not None and not raw_ref.isdigit():
            kind, ref = "mirror", str(mirror_id)
        else:
            kind, ref = "source", raw_ref
            source_id = raw_ref
    else:
        kind, ref = "name", str(playlist.get("playlist_name") or playlist.get("name") or "Unnamed Playlist")
    identity = [owner, source, kind, ref]
    digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]
    # the folder is the playlist's name, as in 3.6.1: a media server's folder
    # view shows it, and 3.6.1's folders are found and kept instead of a hashed
    # twin appearing beside them (every song twice on the server). the stable
    # identity lives in the manifest: a rebuild finds its folder by it, so a
    # renamed playlist keeps its folder and two playlists that share a name
    # get one suffixed (core.playlists.materialize._resolve_playlist_dir)
    folder = str(playlist.get("playlist_name") or playlist.get("name") or "Unnamed Playlist")
    metadata = {"profile_id": owner, "source": source, "source_playlist_id": source_id,
                "mirrored_playlist_id": playlist.get("mirrored_playlist_id") if batch else playlist.get("id"),
                "playlist_name": playlist.get("playlist_name") or playlist.get("name") or "Unnamed Playlist",
                "identity_kind": kind, "identity_ref": ref, "identity_digest": digest}
    return folder, metadata


def collect_batch_real_paths(batch: dict, download_tasks: dict, *, config_manager) -> List[str]:
    """Real on-disk paths of every track in a finished batch that resolved —
    owned (from analysis) + downloaded (from completed tasks) — resolved to this
    process's filesystem and de-duplicated, in playlist order then download order."""
    from core.library.path_resolver import resolve_library_file_path

    out: List[str] = []
    seen = set()
    library_root = library_root_for_profile(import_owner_id(batch))

    def _add(stored_path: Any) -> None:
        if not stored_path:
            return
        real = resolve_library_file_path(str(stored_path), config_manager=config_manager, library_root=library_root)
        if real and real not in seen:
            seen.add(real)
            out.append(real)

    for res in (batch.get("analysis_results") or []):
        if res.get("found"):
            _add(res.get("matched_file_path"))

    for tid in (batch.get("queue") or []):
        task = (download_tasks or {}).get(tid) or {}
        if task.get("status") in ("completed", "already_owned"):
            _add(task.get("final_file_path"))

    return out


def materialize_playlist_from_batch(batch: dict, download_tasks: dict, config_manager, *, db=None) -> Optional[RebuildSummary]:
    """(Re)build the playlist folder for a finished organize-by-playlist batch.

    Returns the :class:`RebuildSummary`, or ``None`` when the batch isn't an
    organize-by-playlist batch. Reads ``playlists.materialize_path`` /
    ``playlists.materialize_mode`` from config."""
    if not batch or not batch.get("playlist_folder_mode"):
        return None
    if db is not None:
        playlist = _resolve_batch_playlist(db, batch, _profile(batch))
        if playlist:
            return _rebuild_one_from_db(db, config_manager, playlist, profile_id=_profile(batch))[1]
    name, identity = playlist_output_identity(batch, batch=True)
    real_paths = collect_batch_real_paths(batch, download_tasks, config_manager=config_manager)
    root = config_root_path(config_manager.get("playlists.materialize_path", "./Playlists"),
                            "./Playlists")
    mode = normalize_mode(config_manager.get("playlists.materialize_mode", "symlink"))
    return rebuild_playlist_folder(root, name, real_paths, mode, playlist_identity=identity,
                                   prune_stale=identity["identity_kind"] != "name")


def reconcile_batch_playlists(db, batch: dict, download_tasks: dict, config_manager, *, profile_id: int = 1):
    """One post-batch step: rebuild every organize-by-playlist playlist this batch
    TOUCHED, from CURRENT library ownership.

    Touched playlists = the batch's own organize playlist + any playlist a completed
    track belongs to (via the per-track ``source_info`` provenance — covers a
    wishlist batch fulfilling a track that belongs to an organize playlist). Each is
    rebuilt via ``_rebuild_one_from_db`` (``check_track_exists`` over its membership),
    so it's robust to HOW a track imported — modal worker, slskd monitor, or the
    verification worker, which don't all set the same task fields. It simply asks the
    library what's owned, and prunes tracks that have left the playlist.

    Returns ``[(playlist_name, RebuildSummary)]``. Callers wrap non-fatally."""
    import json as _json

    # Collect the (ref, source) of every organize playlist this batch touched.
    # (ref, source, force). force=True for the batch's OWN playlist: the per-download
    # "organize by playlist" toggle (batch playlist_folder_mode) is the user's
    # intent, so it rebuilds regardless of the saved row preference. Provenance
    # playlists (force=False) require the saved organize_by_playlist flag.
    wanted, seen_ref = [], set()

    def _want(ref, source, force):
        ref = str(ref or "").strip()
        if not ref:
            return
        key = (ref, source or "spotify")
        if key not in seen_ref:
            seen_ref.add(key)
            wanted.append((ref, source or "spotify", force))

    profile_id = _profile(batch, profile_id)
    own_playlist = None
    results, seen_id = [], set()
    if batch.get("playlist_folder_mode"):
        own_playlist = _resolve_batch_playlist(db, batch, profile_id)
        if own_playlist:
            results.append(_rebuild_one_from_db(db, config_manager, own_playlist, profile_id=profile_id))
            seen_id.add(own_playlist.get("id"))
        else:
            summary = materialize_playlist_from_batch(batch, download_tasks, config_manager)
            results.append((batch.get("playlist_name") or "Unknown Playlist", summary))

    for tid in (batch.get("queue") or []):
        task = (download_tasks or {}).get(tid) or {}
        if task.get("status") not in ("completed", "already_owned"):
            continue
        si = (task.get("track_info") or {}).get("source_info") or {}
        if isinstance(si, str):
            try:
                si = _json.loads(si)
            except Exception:
                si = {}
        if isinstance(si, dict) and si.get("playlist_id"):
            _want(si["playlist_id"], si.get("source") or "spotify", False)

    for ref, source, force in wanted:
        try:
            pl = db.resolve_mirrored_playlist(ref, profile_id, default_source=source)
        except Exception as e:
            logger.debug("[Playlist Folder] resolve failed for ref=%s source=%s: %s", ref, source, e)
            pl = None
        if not pl:
            logger.info("[Playlist Folder] no mirrored playlist resolved for ref=%s source=%s "
                        "(force=%s) — folder not built", ref, source, force)
            continue
        if pl.get("id") in seen_id:
            continue
        if not force and not pl.get("organize_by_playlist"):
            continue
        seen_id.add(pl.get("id"))
        try:
            results.append(_rebuild_one_from_db(db, config_manager, pl, profile_id=profile_id))
        except Exception as e:
            logger.error("[Playlist Folder] rebuild failed for '%s': %s", pl.get("name"), e)
            continue
    return results


def _rebuild_one_from_db(db, config_manager, playlist: dict, *, profile_id: int = 1):
    """Rebuild ONE playlist's folder from its CURRENT membership × ownership —
    re-matching each member via the app's own ``check_track_exists`` (by name, not
    source IDs), resolving to disk, and rebuilding WITH prune. Because it's driven
    by current membership, a track that has LEFT the playlist drops out of the set
    and its symlink is pruned. Returns ``(playlist_name, RebuildSummary)``."""
    import os as _os

    from core.library.path_resolver import resolve_library_file_path
    from core.playlists.item_naming import render_playlist_item_name

    root = config_root_path(config_manager.get("playlists.materialize_path", "./Playlists"),
                            "./Playlists")
    mode = normalize_mode(config_manager.get("playlists.materialize_mode", "symlink"))
    item_template = ((config_manager.get("file_organization.templates", {}) or {})
                     .get("playlist_item", "") or "").strip()

    # Resolve owned tracks to real paths IN PLAYLIST ORDER, keeping the metadata
    # so an optional custom filename template ($position/$artist/$title/...) can
    # be applied. $position is the playlist index, which is exactly this order.
    # ownership is the playlist owner's library (#1199): this runs from batch
    # completion threads and automations as well as requests, so the scope
    # comes from the row, not from whoever happens to be calling
    from core.library_scope import library_scope_for_profile, reset_library_scope, set_library_scope
    library_root = library_root_for_profile(import_owner_id(playlist))
    from core.library2.same_cut import find_same_cut
    from core.wishlist.soundcloud_exact import is_exact_id, upload_file
    resolved: List[dict] = []
    seen = set()
    owner_profile = _profile(playlist, profile_id)
    _scope_token = set_library_scope(library_scope_for_profile(owner_profile))
    try:
        for t in (db.get_mirrored_playlist_tracks(playlist["id"]) or []):
            title = (t.get("track_name") or "").strip()
            artist = (t.get("artist_name") or "").strip()
            if not title:
                continue
            source_id = str(t.get("source_track_id") or "")
            if is_exact_id(source_id):
                # an exact soundcloud upload is only ever its own download,
                # never a library track with the same names
                db_track = None
                file_path = upload_file(db, {"id": source_id}, owner_profile)
                if not file_path:
                    continue
            else:
                try:
                    db_track, conf = db.check_track_exists(title, artist, confidence_threshold=0.7)
                except Exception:
                    continue
                if db_track is None or conf < 0.7:
                    # what the sync puts on the server's playlist is in the folder too
                    db_track, conf = find_same_cut(db, title, artist, t.get("duration_ms"))
                if db_track is None or conf < 0.7:
                    continue
                file_path = getattr(db_track, "file_path", None)
            real = resolve_library_file_path(
                file_path, config_manager=config_manager, library_root=library_root)
            if real and real not in seen:
                seen.add(real)
                resolved.append({
                    "real": real,
                    "title": title,
                    "artist": artist,
                    "album": (t.get("album_name") or t.get("album") or "").strip(),
                    "track": getattr(db_track, "track_number", None),
                })
    finally:
        reset_library_scope(_scope_token)

    real_paths: List[str] = [r["real"] for r in resolved]

    dest_names = None
    if item_template:
        width = max(2, len(str(len(resolved))))   # zero-pad $position for correct sorting
        dest_names = [
            render_playlist_item_name(
                item_template,
                title=r["title"], artist=r["artist"], album=r["album"], track=r["track"],
                position=f"{i:0{width}d}",
                ext=_os.path.splitext(r["real"])[1],
                fallback_name=_os.path.basename(r["real"]),
            )
            for i, r in enumerate(resolved, start=1)
        ]

    name = playlist.get("name") or "Unnamed Playlist"
    folder, identity = playlist_output_identity(playlist, profile_id=profile_id)
    return name, rebuild_playlist_folder(root, folder, real_paths, mode, dest_names=dest_names,
                                         playlist_identity=identity)


def rebuild_organized_playlists_from_db(db, config_manager, *, profile_id: int = 1):
    """Rebuild EVERY "organize by playlist" folder from current library ownership —
    for the manual "Rebuild" button. Self-heals after a library reorganize moves
    files or membership changes. Returns a list of ``(playlist_name, summary)``."""
    return [
        _rebuild_one_from_db(db, config_manager, pl, profile_id=profile_id)
        for pl in (db.get_mirrored_playlists(profile_id) or [])
        if pl.get("organize_by_playlist")
    ]


def rebuild_mirrored_playlist_if_organized(db, config_manager, playlist_id, *, profile_id: int = 1):
    """Mirror-update hook: after a playlist's membership is re-synced, rebuild its
    folder (with prune) IF it's organize-by-playlist — so a track that just LEFT
    the playlist has its symlink cleaned up the instant membership changes (the
    mirror image of the post-download reconcile that handles additions). Returns
    the summary, or ``None`` when the playlist isn't organized / can't be found."""
    if playlist_id is None:
        return None
    pl = db.get_mirrored_playlist(playlist_id)
    if not pl or not pl.get("organize_by_playlist"):
        return None
    _name, summary = _rebuild_one_from_db(db, config_manager, pl, profile_id=profile_id)
    return summary


def rebuild_after_refill(db, playlist) -> None:
    """a playlist that fills itself (rules, a mix) has other songs now: the same
    for its folder, when it has one. never raises, the songs are saved"""
    try:
        from core.settings import config_manager
        rebuild_mirrored_playlist_if_organized(
            db, config_manager, playlist["id"], profile_id=int(playlist.get("profile_id") or 1))
    except Exception as exc:  # noqa: BLE001
        logger.warning("the folder of playlist %s wasn't rebuilt: %s", playlist.get("id"), exc)


__all__ = [
    "rebuild_after_refill",
    "collect_batch_real_paths",
    "playlist_output_identity",
    "materialize_playlist_from_batch",
    "reconcile_batch_playlists",
    "rebuild_organized_playlists_from_db",
    "rebuild_mirrored_playlist_if_organized",
]
