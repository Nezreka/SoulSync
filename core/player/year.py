"""your year in listening for the apps: the story the stats page tells, with
covers a device can load and nothing about where files are (core/stats)."""

from __future__ import annotations

from typing import Any, Dict, List

from core.player.music_listening import _art

# what of a soundtrack song a player needs to start it
_SONG = ("title", "artist", "album", "duration_ms", "start_ms", "bpm", "plays")


def _covers(conn, story: Dict[str, Any]) -> None:
    """the library's own pictures by its own ids: the stored addresses can be
    a media server's, which only the server itself reaches"""
    for key, kind in (("top_artists", "artist"), ("discoveries", "artist"), ("top_albums", "album")):
        for row in story.get(key) or []:
            row["image_url"] = _art(kind, row.get("id"))
    songs = [t for t in story.get("top_tracks") or [] if t.get("id")]
    albums = dict(conn.execute(
        f"SELECT id, album_id FROM lib2_tracks WHERE id IN ({','.join('?' * len(songs))})",
        [int(t["id"]) for t in songs]).fetchall()) if songs else {}
    for t in story.get("top_tracks") or []:
        t["album_id"] = albums.get(int(t["id"])) if t.get("id") else None
        t["image_url"] = _art("album", t["album_id"])


def _allowed(story: Dict[str, Any]) -> None:
    """what the profile's rules hide isn't in its year either"""
    from core.profile_visibility import current_rules, filter_rows
    if not current_rules().is_music_restricted:
        return
    for key, kind in (("top_artists", "artist"), ("discoveries", "artist"),
                      ("top_albums", "album"), ("top_tracks", "track")):
        story[key] = filter_rows(kind, story.get(key) or [], id_key="id")


def _soundtrack(database, profile_id: int) -> List[Dict[str, Any]]:
    from core.stats import year_extras
    rows = year_extras.soundtrack_rows(
        database, database.get_year_top_tracks(limit=25, profile_id=profile_id), lambda url: None)
    out = [{"track_id": r["lib2_track_id"], "id": r["lib2_track_id"], "album_id": r["lib2_album_id"],
            "image_url": _art("album", r["lib2_album_id"]), **{k: r.get(k) for k in _SONG}} for r in rows]
    from core.profile_visibility import current_rules, filter_rows
    return filter_rows("track", out, id_key="id") if current_rules().is_music_restricted else out


def ready(database, profile_id: int) -> Dict[str, Any]:
    """is there a year to show, without working it out: ``{ready, year, season}``.
    season: the weeks around new year, when an app says so on its front page"""
    from core.stats import year_extras
    today = year_extras.today_local()
    return {"ready": bool(database.get_year_top_tracks(limit=1, profile_id=profile_id)),
            "year": year_extras.story_year(today.isoformat()),
            "season": year_extras.season_year(today) is not None}


def read(database, profile_id: int) -> Dict[str, Any]:
    """``{year, story, soundtrack}``. ``story.has_data`` is false when nothing was played"""
    from core.stats import queries, year_extras
    story = queries.get_year_in_listening(database, lambda url: url, profile_id=profile_id)
    conn = database._get_connection()
    try:
        _covers(conn, story)
    finally:
        conn.close()
    _allowed(story)
    return {"year": year_extras.story_year((story.get("period") or {}).get("end")),
            "story": story, "soundtrack": _soundtrack(database, profile_id) if story.get("has_data") else []}


def save_playlist(database, profile_id: int, size: Any) -> Dict[str, Any]:
    """the year's top songs as this profile's playlist, the same one each time"""
    from core.stats import year_extras
    tracks = database.get_year_top_tracks(limit=year_extras.clamp_size(size), profile_id=profile_id)
    year = year_extras.story_year(year_extras.today_local().isoformat())
    return year_extras.save_year_playlist(database, profile_id, year, tracks)
