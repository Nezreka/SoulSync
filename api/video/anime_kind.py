"""``kind=anime`` on the per-title wishlist and watchlist endpoints.

While an anime library is usable the lists split shows from anime, so a
caller may name a show by its side: ``kind=anime`` on a watchlist add, remove
or check, the ``anime`` key on a wishlist add, scope ``anime`` on a wishlist
remove. It is only a way of asking. A followed or wished anime show is still
stored as a show, and the anime rule (anime_tmdb_sql) is the only thing that
puts a show on a side: naming a show anime that isn't is refused, never
stored as anime.
"""

from __future__ import annotations

from flask import jsonify

from utils.logging_config import get_logger

logger = get_logger("video_api.anime_kind")

NO_ANIME = ("There's no anime library: set the anime folder first, "
            "or ask for this show as a show.")


def refuse_unless_anime(db, tmdb_ids, *, ask_tmdb=False):
    """None when every one of these shows is on the anime side, else the 400
    to send. ``ask_tmdb`` first stores TMDB's type for a show that is in no
    library and has none yet (what a follow or a wish does anyway, a moment
    later), so a show nobody has seen before can be added as anime."""
    try:
        ids = sorted({int(t) for t in tmdb_ids})
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "tmdb_id must be a number"}), 400
    if not ids:
        return jsonify({"success": False, "error": "tmdb_id is required"}), 400
    if not db.anime_side_on():
        return jsonify({"success": False, "error": NO_ANIME}), 400
    if ask_tmdb:
        from core.video.anime_hint import ensure_show_type_hint
        for tmdb in ids:
            ensure_show_type_hint(db, tmdb)
    anime = db.anime_side_refs(tmdb_ids=ids)["tmdb_ids"]
    not_anime = [t for t in ids if t not in anime]
    if not_anime:
        if len(ids) == 1:
            message = "That show is on TV, not anime. Ask for it as a show."
        else:
            message = "%d of those shows are on TV, not anime. Ask for them as shows." % len(not_anime)
        return jsonify({"success": False, "error": message, "not_anime": not_anime}), 400
    return None
