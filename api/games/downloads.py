"""Games downloads & acquisition-job API endpoints (P2).

  GET    /api/games/downloads                     -> downloads + set_extraction &
                                                     hash_verification jobs + counts
  POST   /api/games/downloads/<id>/retry          -> try another release: an active one is
                                                     stopped and blocklisted first, its data
                                                     kept unless {"delete_files": true}; a
                                                     failed one retries from the next source
  GET    /api/games/downloads/blocklist           -> blocked releases (stalled or skipped), cleared
                                                     from the list or not (?game_id= for one game)
  POST   /api/games/downloads/<id>/allow-again    -> a release given up on may be grabbed again
  POST   /api/games/downloads/blocklist/clear     -> {"game_id"}: every stalled release of a game
  POST   /api/games/downloads/<id>/keep-waiting   -> don't give up on it as stalled for a while
                                                     ({"hours": 6} by default)
  POST   /api/games/downloads/<id>/cancel         -> cancel active download
  DELETE /api/games/downloads/<id>                -> remove finished/failed row
  POST   /api/games/downloads/clear-failed        -> clear failed/hash_failed/cancelled rows
  POST   /api/games/downloads/poll                -> poll active downloads now
  POST   /api/games/downloads/seeding/sweep       -> run torrent seeding sweep now
  POST   /api/games/downloads/resume              -> resume games downloads after the breaker
                                                     paused them
  GET    /api/games/downloads/wishes/<id>/blocklist -> what failed for one wish (files, checksums,
                                                     peers), never tried for it again
  POST   /api/games/downloads/wishes/<id>/reset   -> a fresh attempt budget for a wish
                                                     ({"clear_blocklist": true} empties its blocklist)
  POST   /api/games/downloads/wishes/<id>/loop-cleanup -> stop a wish's queued/active downloads and
                                                     report what a download loop left (library files
                                                     written more than once, duplicate copies, its
                                                     files in slskd's folder); touches no file.
                                                     {"cancel": false} only reports

Security/projection contract: server filesystem paths (``dest_path``),
raw indexer URLs (``download_url`` which may carry API keys), and raw
candidate pools are NEVER returned in API responses.
"""

from __future__ import annotations

import json
from pathlib import Path

from flask import jsonify, request

from core.permissions import signed_in
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("games_api.downloads")


def _parse_genres(raw) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except ValueError:
            pass
        return [part.strip() for part in raw.split(",") if part.strip()]
    return []


def _extract_release_year(release_date) -> str | None:
    raw = str(release_date or "").strip()
    if len(raw) >= 4 and raw[:4].isdigit():
        return raw[:4]
    return None


def public_download(dl: dict, rules=None, now: float | None = None) -> dict:
    """Whitelisted public projection of one ``game_downloads`` row."""
    import time

    from core.games import stall

    from . import art_url

    dest = dl.get("dest_path")
    boxart_url = art_url(dl.get("boxart_path")) or dl.get("cover_url") or None
    backdrop_url = art_url(dl.get("backdrop_path")) or None
    release_date = dl.get("release_date") or None
    rating = dl.get("rating")
    return {
        "id": dl.get("id"),
        "wishlist_id": dl.get("wishlist_id"),
        "game_id": dl.get("game_id"),
        "igdb_id": dl.get("igdb_id"),
        "game_name": dl.get("game_name"),
        # a disc of a multi-disc game: "Disc 2 of 4" (None for one disc or a cart)
        "disc_label": (f"Disc {int(dl.get('disc_number') or 0)} of {int(dl.get('disc_count') or 0)}"
                       if int(dl.get("disc_count") or 0) > 1 and int(dl.get("disc_number") or 0) > 0 else None),
        "region": dl.get("region"),
        "revision": dl.get("revision"),
        "system": dl.get("system_code"),
        "system_name": dl.get("system_name"),
        "boxart_url": boxart_url,
        "backdrop_url": backdrop_url,
        "release_date": release_date,
        "release_year": _extract_release_year(release_date),
        "developer": dl.get("developer"),
        "publisher": dl.get("publisher"),
        "rating": round(float(rating), 1) if isinstance(rating, (int, float)) else None,
        "age_rating": dl.get("age_rating"),
        "summary": dl.get("summary"),
        "genres": _parse_genres(dl.get("genres")),
        "source": dl.get("source"),
        "release_title": dl.get("release_title"),
        "indexer_name": dl.get("indexer_name"),
        "username": dl.get("username"),
        "size_bytes": dl.get("size_bytes"),
        "is_set_pack": bool(dl.get("is_set_pack")),
        "is_upgrade": bool(dl.get("is_upgrade")),
        "upgrade_reason": dl.get("upgrade_reason"),
        "status": dl.get("status"),
        "progress": float(dl.get("progress") or 0.0),
        "speed_bps": int(dl.get("speed_bps") or 0),
        "eta_seconds": dl.get("eta_seconds"),
        "error": dl.get("error"),
        "verification_status": dl.get("verification_status"),
        "verification_detail": dl.get("verification_detail"),
        "filed_filename": Path(str(dest)).name if dest else None,
        "seeding_status": dl.get("seeding_status") or "none",
        # stuck or not, in plain words ("No peers for 32 min, trying another
        # release in 13 min"); None when there's nothing to say
        "stall": stall.describe(dl, rules or stall.StallRules(), time.time() if now is None else now),
        "attempt": int(dl.get("attempt") or 1),
        "blocklisted": bool(dl.get("blocklisted")),
        "created_at": dl.get("created_at"),
        "completed_at": dl.get("completed_at"),
        "updated_at": dl.get("updated_at"),
    }


def public_wish_attempts(row: dict, budget: int) -> dict:
    """one wish's attempts on the Downloads page"""
    return {
        "wishlist_id": row.get("wishlist_id"),
        "game_id": row.get("game_id"),
        "game_name": row.get("game_name"),
        "system": row.get("system"),
        "status": row.get("status"),
        "monitored": bool(row.get("monitored")),
        "attempts": int(row.get("grab_count") or 0),
        "budget": int(budget),
        "search_misses": int(row.get("search_misses") or 0),
        "stopped_reason": row.get("stopped_reason"),
        "stopped_at": row.get("stopped_at"),
        "last_result": row.get("last_result"),
        "last_searched_at": row.get("last_searched_at"),
        "blocked_count": int(row.get("blocked_count") or 0),
        "active_count": int(row.get("active_count") or 0),
    }


def public_wish_block(row: dict) -> dict:
    """one entry of a wish's blocklist: a file (by its release name), a
    checksum, or a Soulseek peer"""
    entry = str(row.get("entry") or "")
    kind = str(row.get("kind") or entry.split(":", 1)[0])
    value = entry.split(":", 1)[1] if ":" in entry else entry
    if kind == "ref":
        label = row.get("release_title") or value.replace("\\", "/").rsplit("/", 1)[-1]
    elif kind == "sha1":
        label = f"checksum {value[:12]}"
    else:
        label = value
    return {
        "id": row.get("id"),
        "kind": kind,
        "label": label,
        "reason": row.get("reason") or "",
        "created_at": row.get("created_at"),
    }


def public_job(job: dict) -> dict:
    """Whitelisted public projection of one ``game_download_jobs`` row."""
    stats = None
    if job.get("stats_json"):
        try:
            parsed = json.loads(job["stats_json"])
            if isinstance(parsed, dict):
                # Strip any filesystem paths if ever present in stats.
                stats = {k: v for k, v in parsed.items() if "path" not in k.lower()}
        except (ValueError, TypeError):
            stats = None
    return {
        "id": job.get("id"),
        "download_id": job.get("download_id"),
        "game_id": job.get("game_id"),
        "game_name": job.get("game_name"),
        "system": job.get("system_code"),
        "job_type": job.get("job_type"),
        "source": job.get("source"),
        "title": job.get("title"),
        "status": job.get("status"),
        "detail": job.get("detail"),
        "stats": stats,
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
    }


# status groups the page filters by: one chip can mean several stored statuses
_STATUS_GROUPS = {
    "active": ("queued", "downloading", "extracting", "verifying"),
    "failed": ("failed", "cancelled"),
}


def _status_filter(raw: str | None) -> list[str] | None:
    """``status`` as stored statuses: a comma list, groups expanded"""
    if not raw:
        return None
    out: list[str] = []
    for part in str(raw).split(","):
        part = part.strip()
        if part:
            out.extend(_STATUS_GROUPS.get(part, (part,)))
    return list(dict.fromkeys(out)) or None


def register_routes(bp):
    @bp.route("/downloads/match-systems", methods=["GET"])
    @admin_only
    def games_match_systems():
        from . import get_games_library

        return jsonify(systems=[{"code": s["code"], "name": s["name"]}
                                for s in get_games_library().db.list_systems()])

    @bp.route("/downloads/adopt", methods=["POST"])
    @admin_only
    def games_download_adopt():
        from api.clients import external_transfer
        from core.games.download_monitor import ensure_started
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or type(body.get("game_id")) is not int:
            return jsonify(error="Choose a catalog game."), 400
        game = library.db.get_game(body["game_id"])
        if not game:
            return jsonify(error="Game no longer in the catalog."), 404
        source = body.get("source")
        ref = str(body.get("client_ref") or "").strip()
        username = str(body.get("username") or "")
        filename = str(body.get("filename") or "")
        if source == "soulseek":
            if not username or not filename:
                return jsonify(error="Choose one game file."), 400
        elif source not in ("torrent", "usenet") or not ref:
            return jsonify(error="Select a download."), 400
        try:
            transfer = external_transfer(source, ref, username, filename)
        except Exception:
            logger.exception("Game match could not refresh the client queue")
            return jsonify(error="Could not refresh the download client."), 502
        if not transfer:
            return jsonify(error="Download already tracked or no longer available."), 409
        key = f"{source}:{transfer['client_ref']}"
        wish = library.db.get_wishlist_for_game(game["id"])
        try:
            row = library.db.create_download({
                **transfer, "source": source, "game_id": game["id"], "system_code": game["system"],
                "wishlist_id": wish["id"] if wish else None, "status": "downloading",
                "ref_key": key, "tried_refs_json": json.dumps([key]), "adopted": 1,
            }, require_untracked=True)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        if wish:
            library.db.update_wishlist_item(wish["id"], {"status": "downloading"})
        ensure_started()
        return jsonify(ok=True, download_id=row["id"])

    @bp.route("/downloads", methods=["GET"])
    @signed_in
    def games_downloads_list():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        def _int_arg(name: str, default: int, low: int, high: int) -> int:
            try:
                return max(low, min(high, int(request.args.get(name, default))))
            except (TypeError, ValueError):
                return default

        limit = _int_arg("limit", 200, 1, 500)
        offset = _int_arg("offset", 0, 0, 10**9)
        job_limit = _int_arg("job_limit", limit, 1, 500)
        job_offset = _int_arg("job_offset", 0, 0, 10**9)
        statuses = _status_filter(request.args.get("status"))
        system = request.args.get("system") or None
        job_type = request.args.get("job_type") or None
        job_status = request.args.get("job_status") or None
        db = library.db
        downloads = db.list_downloads(
            statuses=statuses, system_code=system, limit=limit, offset=offset,
            active_first=True,
        )
        backfill = getattr(library, "_backfill_download_metadata", None)
        if callable(backfill):
            backfill(downloads)
        overview = {
            "downloads": downloads,
            "jobs": db.list_download_jobs(
                job_type=job_type, status=job_status, limit=job_limit, offset=job_offset
            ),
            "counts": db.download_counts(),
        }
        # the totals the rows were paged from: section counts and "show
        # more" read these, never how many rows came back
        totals = {
            "downloads": db.count_downloads(statuses=statuses, system_code=system),
            "jobs": db.download_job_counts(),
        }
        if overview["counts"].get("active", 0) > 0:
            from core.games.download_monitor import ensure_started

            ensure_started(wake=False)  # read-only poll: ensure alive without interrupting idle sleep (#1905)
        rules = library.settings.stall_rules()
        guard = library.downloads_guard()
        return jsonify({
            "downloads": [public_download(d, rules) for d in overview["downloads"]],
            "jobs": [public_job(j) for j in overview["jobs"]],
            "counts": overview["counts"],
            "totals": totals,
            "page": {"limit": limit, "offset": offset, "job_limit": job_limit, "job_offset": job_offset},
            # the breaker and every wish's attempts (core/games/acq_guard.py)
            "guard": {
                "paused": guard["paused"],
                "reason": guard["reason"],
                "paused_at": guard["paused_at"],
                "limit": guard["limit"],
                "window_min": guard["window_min"],
                "recent_grabs": guard["recent_grabs"],
            },
            "wishes": [public_wish_attempts(w, guard["wish_budget"]) for w in guard["wishes"]],
        })

    @bp.route("/downloads/<int:download_id>/retry", methods=["POST"])
    @admin_only
    def games_download_retry(download_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body = request.get_json(silent=True) or {}
        delete_files = bool(body.get("delete_files")) if isinstance(body, dict) else False
        try:
            res = library.retry_download(download_id, delete_files=delete_files)
        except ValueError:
            return jsonify({"error": "download not found"}), 404
        except Exception:
            logger.exception("games download retry failed for %s", download_id)
            return jsonify({"error": "retry failed"}), 500
        if res.get("download"):
            from core.games.download_monitor import ensure_started

            ensure_started(wake=True)
        return jsonify({
            "outcome": res.get("outcome"),
            "reason": res.get("reason"),
            "download": public_download(res["download"]) if res.get("download") else None,
        })

    @bp.route("/downloads/<int:download_id>/allow-again", methods=["POST"])
    @admin_only
    def games_download_allow_again(download_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        if library.db.get_download(download_id) is None:
            return jsonify({"error": "download not found"}), 404
        return jsonify({"allowed": library.allow_release_again(download_id)})

    @bp.route("/downloads/blocklist", methods=["GET"])
    @admin_only
    def games_downloads_blocklist():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        raw = request.args.get("game_id")
        try:
            game_id = int(raw) if raw not in (None, "") else None
        except (TypeError, ValueError):
            return jsonify({"error": "game_id must be a number"}), 400
        rows = library.blocked_releases(game_id)
        return jsonify({"releases": [{
            "id": r["id"],
            "game_id": r["game_id"],
            "game_name": r.get("game_name") or "",
            "release_title": r.get("release_title") or "",
            "source": r.get("source") or "",
            "reason": r.get("error") or "",
            "skipped_by_user": bool(r.get("skipped_by_user")),
            "created_at": r.get("created_at"),
        } for r in rows]})

    @bp.route("/downloads/blocklist/clear", methods=["POST"])
    @admin_only
    def games_downloads_blocklist_clear():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body = request.get_json(silent=True) or {}
        try:
            game_id = int(body.get("game_id"))
        except (TypeError, ValueError, AttributeError):
            return jsonify({"error": "game_id required"}), 400
        return jsonify({"cleared": library.clear_game_blocklist(game_id)})

    @bp.route("/downloads/<int:download_id>/keep-waiting", methods=["POST"])
    @admin_only
    def games_download_keep_waiting(download_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body = request.get_json(silent=True) or {}
        hours = body.get("hours") if isinstance(body, dict) else None
        updated = library.keep_waiting(download_id, hours)
        if updated is None:
            return jsonify({"error": "download not found"}), 404
        return jsonify({"download": public_download(updated, library.settings.stall_rules())})

    @bp.route("/downloads/<int:download_id>/cancel", methods=["POST"])
    @admin_only
    def games_download_cancel(download_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        updated = library.cancel_download(download_id)
        if updated is None:
            return jsonify({"error": "download not found"}), 404
        return jsonify({"download": public_download(updated)})

    @bp.route("/downloads/<int:download_id>", methods=["DELETE"])
    @admin_only
    def games_download_delete(download_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        removed = library.db.delete_download(download_id)
        if not removed:
            return jsonify({"error": "download not found"}), 404
        return jsonify({"removed": True, "id": download_id})

    @bp.route("/downloads/clear-failed", methods=["POST"])
    @admin_only
    def games_downloads_clear_failed():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        cleared = library.db.clear_failed_downloads()
        return jsonify({"cleared": cleared})

    @bp.route("/downloads/poll", methods=["POST"])
    @admin_only
    def games_downloads_poll():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        try:
            summary = library.poll_downloads()
        except Exception:
            logger.exception("games downloads poll failed")
            return jsonify({"error": "poll failed"}), 500
        return jsonify(summary)

    @bp.route("/downloads/seeding/sweep", methods=["POST"])
    @admin_only
    def games_downloads_seeding_sweep():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        try:
            summary = library.sweep_seeding()
        except Exception:
            logger.exception("games seeding sweep failed")
            return jsonify({"error": "seeding sweep failed"}), 500
        return jsonify(summary)

    @bp.route("/downloads/resume", methods=["POST"])
    @admin_only
    def games_downloads_resume():
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        library.resume_downloads()
        return jsonify({"paused": False})

    @bp.route("/downloads/wishes/<int:wishlist_id>/blocklist", methods=["GET"])
    @admin_only
    def games_wish_blocklist(wishlist_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        if library.db.get_wishlist_item(wishlist_id) is None:
            return jsonify({"error": "wishlist item not found"}), 404
        return jsonify({"entries": [public_wish_block(r) for r in library.wish_blocklist(wishlist_id)]})

    @bp.route("/downloads/wishes/<int:wishlist_id>/reset", methods=["POST"])
    @admin_only
    def games_wish_reset(wishlist_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body = request.get_json(silent=True) or {}
        clear = bool(body.get("clear_blocklist")) if isinstance(body, dict) else False
        item = library.reset_wish(wishlist_id, clear_blocklist=clear)
        if item is None:
            return jsonify({"error": "wishlist item not found"}), 404
        return jsonify({"wishlist_id": wishlist_id, "status": item.get("status"),
                        "blocklist_cleared": clear})

    @bp.route("/downloads/wishes/<int:wishlist_id>/loop-cleanup", methods=["POST"])
    @admin_only
    def games_wish_loop_cleanup(wishlist_id: int):
        from . import get_games_library, setup_gate

        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        body = request.get_json(silent=True) or {}
        cancel = bool(body.get("cancel", True)) if isinstance(body, dict) else True
        try:
            report = library.wish_loop_cleanup(wishlist_id, cancel=cancel)
        except Exception:
            logger.exception("games loop cleanup failed for wish %s", wishlist_id)
            return jsonify({"error": "cleanup failed"}), 500
        if report is None:
            return jsonify({"error": "wishlist item not found"}), 404
        return jsonify(report)
