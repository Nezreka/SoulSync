"""More under an album (Wave 4b):
- Featured on your playlists (playlists belonging to the active profile that
  include tracks from this album).
- The album's other editions (standard, deluxe, an anniversary reissue).
- You might also like (sonically similar albums via ``core/analysis/sonic``,
  falling back to shared-genre library albums when sonic analysis is pending).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from core.analysis import sonic

logger = logging.getLogger(__name__)


def _album_track_rows(conn: Any, album_id: int) -> List[tuple]:
    return conn.execute(
        "SELECT t.id, t.title, ar.name "
        "FROM lib2_tracks t "
        "LEFT JOIN lib2_albums al ON al.id = t.album_id "
        "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
        "WHERE t.album_id = ? "
        "ORDER BY COALESCE(t.disc_number, 1), COALESCE(t.track_number, 0)",
        (int(album_id),),
    ).fetchall()


def featured_on_playlists(db: Any, album_id: int, profile_id: Optional[int]) -> List[Dict[str, Any]]:
    """Playlists owned by ``profile_id`` that contain at least one track from ``album_id``."""
    with db._get_connection() as conn:
        tracks = _album_track_rows(conn, album_id)
        if not tracks:
            return []
        track_ids = {int(r[0]) for r in tracks}
        title_keys = {
            (str(r[1] or "").casefold().strip(), str(r[2] or "").casefold().strip())
            for r in tracks
            if r[1]
        }

        # one query over every playlist's songs, not one per playlist. request
        # lists stay out (a download tool, not something to listen to; the
        # player's playlist shelf leaves them out too, so tapping one 404'd)
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(mirrored_playlists)").fetchall()}
            where = []
            params: List[Any] = []
            if profile_id is not None:
                where.append("p.profile_id = ?")
                params.append(int(profile_id))
            if "is_request_list" in cols:
                where.append("(p.is_request_list = 0 OR p.is_request_list IS NULL)")
            rows = conn.execute(
                "SELECT p.id, p.name, p.image_url, p.track_count, "
                "       t.track_name, t.artist_name, t.extra_data "
                "FROM mirrored_playlists p JOIN mirrored_playlist_tracks t ON t.playlist_id = p.id"
                + (" WHERE " + " AND ".join(where) if where else ""),
                params,
            ).fetchall()
        except Exception as exc:  # noqa: BLE001
            logger.debug("featured_on_playlists query skipped: %s", exc)
            return []

        by_playlist: Dict[int, Dict[str, Any]] = {}
        for r in rows:
            pid = int(r[0])
            entry = by_playlist.setdefault(pid, {
                "id": pid,
                "name": str(r[1] or "Playlist"),
                "image_url": r[2],
                "_count": int(r[3] or 0),
                "_rows": 0,
                "matched_tracks": 0,
            })
            entry["_rows"] += 1
            ltid = None
            if r[6]:
                try:
                    extra = json.loads(r[6]) if isinstance(r[6], str) else r[6]
                    if isinstance(extra, dict) and extra.get("lib2_track_id") is not None:
                        ltid = int(extra["lib2_track_id"])
                except (TypeError, ValueError):
                    ltid = None
            if ltid is not None and ltid in track_ids:
                entry["matched_tracks"] += 1
                continue
            t_key = (str(r[4] or "").casefold().strip(), str(r[5] or "").casefold().strip())
            if t_key in title_keys:
                entry["matched_tracks"] += 1

        out: List[Dict[str, Any]] = []
        for entry in by_playlist.values():
            if entry["matched_tracks"] > 0:
                out.append({
                    "id": entry["id"],
                    "name": entry["name"],
                    "image_url": entry["image_url"],
                    "track_count": entry["_count"] or entry["_rows"],
                    "matched_tracks": entry["matched_tracks"],
                })

    out.sort(key=lambda item: (-item["matched_tracks"], item["name"].casefold()))
    return out[:12]


def playlists_with_artist(db: Any, artist_id: int, profile_id: int, limit: int = 12) -> List[Dict[str, Any]]:
    """this profile's playlists with songs this artist is on, the ones with
    most of them first. by name: a playlist keeps the names of its songs, also
    of those that aren't here. a guest in the credit counts, another act whose
    name only contains this one doesn't"""
    from core.matching.artist_credit import split_names
    from core.player.playlists import summary
    from core.text.normalize import credit_name_key

    with db._get_connection() as conn:
        wanted = {credit_name_key(r[0]) for r in conn.execute(
            """SELECT name FROM lib2_artists
                WHERE COALESCE(canonical_artist_id, id) =
                      (SELECT COALESCE(canonical_artist_id, id) FROM lib2_artists WHERE id = ?)""",
            (int(artist_id),)) if r[0]} - {""}
        if not wanted:
            return []
        rows = conn.execute(
            """SELECT p.id, t.artist_name, COUNT(*)
                 FROM mirrored_playlists p JOIN mirrored_playlist_tracks t ON t.playlist_id = p.id
                WHERE p.profile_id = ? AND COALESCE(p.is_request_list, 0) = 0
                GROUP BY p.id, t.artist_name""", (int(profile_id),)).fetchall()
    # the same few names are on many playlists: each is read once
    by_them: Dict[str, bool] = {}
    songs: Dict[int, int] = {}
    for playlist_id, credit, count in rows:
        if credit not in by_them:
            key = credit_name_key(credit)
            by_them[credit] = key in wanted or (
                any(name in key for name in wanted)
                and any(credit_name_key(name) in wanted for name in split_names(credit)))
        if by_them[credit]:
            songs[int(playlist_id)] = songs.get(int(playlist_id), 0) + int(count)
    out = []
    for playlist_id, count in sorted(songs.items(), key=lambda x: (-x[1], x[0]))[:max(1, min(int(limit), 50))]:
        p = db.get_mirrored_playlist(playlist_id)
        if p:
            shown = summary(p)
            out.append({**{k: shown[k] for k in ("id", "name", "image_url", "cover_tiles", "track_count")},
                        "matched_tracks": count})
    return out


def _same_genre(conn: Any, album_id: int, genre: str, cap: int) -> List[int]:
    """owned albums of ``genre``. every album begins looking somewhere else in
    the library (always the same place for the same album): from the top it was
    the same dozen under every album of a genre. an artist comes once, and
    again only when there aren't enough others"""
    last = conn.execute("SELECT MAX(id) FROM lib2_albums").fetchone()[0] or 0
    start = int(album_id) * 2654435761 % (int(last) + 1)
    want = cap * 8
    found: List[Any] = []
    for side in ("al.id > ?", "al.id <= ?"):
        if len(found) >= want:
            break
        found += conn.execute(
            "SELECT al.id, al.primary_artist_id FROM lib2_albums al "
            f"WHERE {side} AND al.id != ? AND LOWER(COALESCE(al.genres, '')) LIKE ? "
            "AND EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id = t.id "
            "            WHERE t.album_id = al.id AND COALESCE(f.import_status, 'imported') = 'imported') "
            "ORDER BY al.id LIMIT ?",
            (start, int(album_id), f"%{genre.casefold()}%", want - len(found)),
        ).fetchall()
    seen: set = set()
    first: List[int] = []
    more: List[int] = []
    for r in found:
        (more if r[1] in seen else first).append(int(r[0]))
        seen.add(r[1])
    return (first + more)[:cap]


def similar_albums_for_album(db: Any, album_id: int, limit: int = 12) -> List[Dict[str, Any]]:
    """Return sonically similar owned albums (excluding ``album_id``), falling back to shared genre."""
    cap = max(1, min(int(limit or 12), 24))
    with db._get_connection() as conn:
        tracks = _album_track_rows(conn, album_id)
        if not tracks:
            return []
        seed_ids = [int(r[0]) for r in tracks[:5]]

        # 1. Aggregate sonic similarity scores per album across up to 5 representative tracks.
        score_by_album: Dict[int, float] = {}
        hits_by_album: Dict[int, int] = {}
        track_to_album: Dict[int, int] = {}

        cand_tracks: List[tuple[int, float]] = []
        for tid in seed_ids:
            try:
                sims = sonic.similar_tracks(db, tid, limit=25)
            except Exception as exc:  # noqa: BLE001
                logger.debug("similar_tracks skipped for %s: %s", tid, exc)
                sims = []
            for s in sims:
                cid = int(s["track_id"])
                sc = float(s.get("score") or 0.0)
                if sc > 0:
                    cand_tracks.append((cid, sc))

        if cand_tracks:
            unique_cids = list({cid for cid, _ in cand_tracks})
            placeholders = ",".join("?" for _ in unique_cids)
            t_rows = conn.execute(
                f"SELECT t.id, t.album_id FROM lib2_tracks t "
                f"JOIN lib2_track_files f ON f.track_id = t.id "
                f"WHERE t.id IN ({placeholders}) "
                f"AND COALESCE(f.import_status, 'imported') = 'imported'",
                tuple(unique_cids),
            ).fetchall()
            for r in t_rows:
                if r[1] is not None and int(r[1]) != int(album_id):
                    track_to_album[int(r[0])] = int(r[1])

            for cid, sc in cand_tracks:
                alb = track_to_album.get(cid)
                if alb is None:
                    continue
                score_by_album[alb] = score_by_album.get(alb, 0.0) + sc
                hits_by_album[alb] = hits_by_album.get(alb, 0) + 1

        ranked_ids = sorted(
            score_by_album.keys(),
            key=lambda a: -(score_by_album[a] / max(1, hits_by_album[a]) + 0.08 * min(hits_by_album[a], 4)),
        )[:cap]

        reason = "sonic"
        if not ranked_ids:
            # 2. Genre fallback when sonic embeddings haven't been computed for this album yet.
            reason = "genre"
            try:
                g_row = conn.execute(
                    "SELECT genres FROM lib2_albums WHERE id = ?",
                    (int(album_id),),
                ).fetchone()
                raw_genre = str(g_row[0] or "") if g_row else ""
            except Exception as exc:  # noqa: BLE001
                logger.debug("album genres read skipped: %s", exc)
                raw_genre = ""

            first_genre = ""
            if raw_genre:
                for tok in raw_genre.replace("[", "").replace("]", "").replace('"', "").split(","):
                    cleaned = tok.strip()
                    if cleaned:
                        first_genre = cleaned
                        break
            if first_genre:
                ranked_ids = _same_genre(conn, album_id, first_genre, cap)

        if not ranked_ids:
            return []

        placeholders = ",".join("?" for _ in ranked_ids)
        alb_rows = conn.execute(
            f"SELECT al.id, al.title, ar.name, al.year, al.explicit "
            f"FROM lib2_albums al "
            f"LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            f"WHERE al.id IN ({placeholders})",
            tuple(ranked_ids),
        ).fetchall()
        by_id = {int(r[0]): r for r in alb_rows}

    out: List[Dict[str, Any]] = []
    for aid in ranked_ids:
        r = by_id.get(aid)
        if not r:
            continue
        avg_sc = (
            round(score_by_album[aid] / max(1, hits_by_album[aid]), 3)
            if aid in score_by_album
            else None
        )
        out.append({
            "id": aid,
            "title": str(r[1] or ""),
            "artist_name": str(r[2] or ""),
            "year": r[3],
            # by its id: what's saved with the album is often the media server's
            # own path, and nothing but the media server can open that
            "image_url": f"/api/library/v2/artwork/album/{aid}?size=thumb",
            "remote_image_url": None,
            "score": avg_sc,
            "reason": reason,
            # the kids guard drops explicit cards from this answer (api/content_guard _DEEP)
            "explicit": r[4],
        })
    return out


def _edition_label(title: str, group: str) -> str:
    """what the title says beyond the album's name: "Deluxe Edition", or
    "Standard" when that's nothing"""
    text = " ".join(title.split())
    if not text.lower().startswith(group):
        return text
    rest = re.sub(r"[()\[\]{}]", " ", text[len(group):]).strip(" -\u2013\u2014:,")
    return " ".join(rest.split()) or "Standard"


def editions(db: Any, album_id: int, *, missing: bool = False) -> List[Dict[str, Any]]:
    """the album and its other editions, the standard one first; [] when it's the
    only one. ``missing``: those that aren't in the library too, for a listener
    who plays songs that aren't. grouped the way the watchlist picks one edition
    per album (core/edition_grouping), so a live album or a remix is its own"""
    from core.edition_grouping import edition_group_key
    from core.library2.sql_util import owned_sql
    from core.profile_visibility import explicit_hidden
    with db._get_connection() as conn:
        this = conn.execute("SELECT primary_artist_id, title, album_type FROM lib2_albums WHERE id = ?",
                            (int(album_id),)).fetchone()
        if not this:
            return []
        group = edition_group_key(str(this[1] or ""))
        short = str(this[2] or "album").lower() == "single"
        found = []
        for r in conn.execute(
                f"SELECT al.id, al.title, al.album_type, al.year, al.explicit, "
                f"  COALESCE(al.expected_track_count, al.track_count, 0), "
                f"  (SELECT COUNT(*) FROM lib2_tracks t WHERE t.album_id = al.id), "
                f"  CASE WHEN {owned_sql('album', 'al')} THEN 1 ELSE 0 END "
                f"FROM lib2_albums al WHERE al.primary_artist_id = ?", (this[0],)):
            same = int(r[0]) == int(album_id)
            if not same and (not (r[7] or missing) or (str(r[2] or "album").lower() == "single") != short
                             or edition_group_key(str(r[1] or "")) != group):
                continue
            found.append({"id": int(r[0]), "title": r[1], "label": _edition_label(str(r[1] or ""), group),
                          "year": r[3], "songs": int(r[5] or 0) or int(r[6] or 0), "here": bool(r[7])})
        hidden = explicit_hidden("album", [e["id"] for e in found], music_conn=conn) if len(found) > 1 else set()
    found = [e for e in found if e["id"] not in hidden]
    if len(found) < 2:
        return []
    # two of one label are told apart by their year, else by their size
    labels = [e["label"].lower() for e in found]
    for e in found:
        twins = [x for x in found if x["label"].lower() == e["label"].lower()]
        if labels.count(e["label"].lower()) > 1:
            years = {x["year"] for x in twins}
            e["note"] = str(e["year"]) if len(years) == len(twins) and e["year"] else f"{e['songs']} songs"
    return sorted(found, key=lambda e: (e["label"] != "Standard", e["year"] or 9999, e["songs"], e["id"]))


def album_more(db: Any, album_id: int, profile_id: Optional[int], limit: int = 12, *,
               missing: bool = False) -> Dict[str, Any]:
    """Bundle the editions, 'Featured on your playlists' and 'You might also like' for an album."""
    return {
        "album_id": int(album_id),
        "editions": editions(db, album_id, missing=missing),
        "featured_on": featured_on_playlists(db, album_id, profile_id),
        "similar_albums": similar_albums_for_album(db, album_id, limit=limit),
    }


__all__ = ["editions", "featured_on_playlists", "similar_albums_for_album", "album_more"]
