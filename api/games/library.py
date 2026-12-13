"""Games library, detail, and catalog-search endpoints.

  GET /api/games/library            -> one page of the catalog grid:
                                       ?system=&q=&owned=owned|missing|all
                                       &page=&per_page=
  GET /api/games/library/<game_id>  -> the detail page's full record
  GET /api/games/search?q=          -> catalog search (owned + missing)

Every row carries the owned verdict plus roms_owned / roms_total, so a
partially filed game reads as in progress — not owned, not simply
missing. Art is referenced by cache-key URL (/api/games/art/<key>),
never by filesystem path: responses are projected to whitelisted keys
so no absolute server path reaches a client (a filed rom's row keeps
its filename, size and hashes — never its path).

All three reads sit behind the setup gate: until the required setup
is complete they answer 409 naming the missing pieces.
"""

from __future__ import annotations

from pathlib import Path

from flask import jsonify, request

from core.permissions import signed_in
from utils.logging_config import get_logger

logger = get_logger("games_api.library")


def _int_arg(name: str, default: int) -> int:
    try:
        return int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default


def _owned_arg() -> bool | None:
    raw = (request.args.get("owned") or "all").strip().lower()
    if raw == "owned":
        return True
    if raw == "missing":
        return False
    return None


def _public_owned_file(owned_file: dict | None) -> dict | None:
    """An owned-file row without its absolute path.

    The detail page shows where a rom was filed AS — the filename —
    plus the size and hash that prove the copy; the server's directory
    layout is not the client's business.
    """
    if owned_file is None:
        return None
    return {
        "id": owned_file.get("id"),
        "rom_id": owned_file.get("rom_id"),
        "filename": Path(str(owned_file.get("path") or "")).name or None,
        "size": owned_file.get("size"),
        "sha1": owned_file.get("sha1"),
        "imported_at": owned_file.get("imported_at"),
    }


def register_routes(bp):
    @bp.route("/library", methods=["GET"])
    @signed_in
    def games_library():
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        cap = current_games_rating_cap()
        req_page = max(1, _int_arg("page", 1))
        per_page = max(1, min(200, _int_arg("per_page", 48)))
        if cap is None:
            page = library.library_page(
                query=(request.args.get("q") or "").strip(),
                system=request.args.get("system") or None,
                owned=_owned_arg(),
                page=req_page,
                per_page=per_page,
            )
        else:
            all_page = library.library_page(
                query=(request.args.get("q") or "").strip(),
                system=request.args.get("system") or None,
                owned=_owned_arg(),
                page=1,
                per_page=200,
            )
            allowed_items = [
                it for it in all_page["items"] if game_rating_allowed(it.get("age_rating"), cap)
            ]
            total = len(allowed_items)
            pages = (total + per_page - 1) // per_page if total else 0
            start = (req_page - 1) * per_page
            page = {
                "items": allowed_items[start : start + per_page],
                "total": total,
                "page": req_page,
                "per_page": per_page,
                "pages": pages,
            }
        for item in page["items"]:
            item["boxart_url"] = art_url(item.pop("boxart_path", None))
        return jsonify(page)

    @bp.route("/library/<int:game_id>", methods=["GET"])
    @signed_in
    def games_library_detail(game_id: int):
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        detail = library.game_detail(game_id)
        if detail is None:
            return jsonify({"error": "game not found"}), 404
        cap = current_games_rating_cap()
        if cap is not None:
            age_rating = (detail.get("metadata") or {}).get("age_rating")
            if not game_rating_allowed(age_rating, cap):
                return jsonify({"error": "game not found"}), 404
        for art in detail["art"]:
            art["url"] = art_url(art.pop("local_path", None))
        for rom in detail["roms"]:
            rom["owned_file"] = _public_owned_file(rom.get("owned_file"))
        boxart = next((a for a in detail["art"] if a["kind"] == "boxart"), None)
        detail["boxart_url"] = boxart["url"] if boxart else None
        return jsonify(detail)

    @bp.route("/search", methods=["GET"])
    @signed_in
    def games_search():
        from . import (
            art_url,
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        library = get_games_library()
        gate = setup_gate(library)
        if gate is not None:
            return gate
        q = (request.args.get("q") or "").strip()
        if not q:
            return jsonify({"results": [], "query": ""})
        try:
            results = library.search_catalog(q, request.args.get("system") or None)
        except Exception:
            logger.exception("games catalog search failed for %r", q)
            return jsonify({"error": "catalog search failed"}), 500
        cap = current_games_rating_cap()
        if cap is not None:
            results = [h for h in results if game_rating_allowed(h.get("age_rating"), cap)]
        for hit in results:
            hit["boxart_url"] = art_url(hit.pop("boxart_path", None))
        return jsonify({"results": results, "query": q})
