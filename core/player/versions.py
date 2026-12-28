"""Every copy of a title the player can play: its "Play version" list.

a title can sit in the library more than once: two files of one movie, and
the same film again in the 4K library (its own movies row, the same tmdb
id). play picked the biggest file of the row you opened and never offered
the rest. this lists every file of every row of the same title, each with
the row it plays through (the stream's ``part`` picks the file).

an episode's copies are the same season and episode of every show row with
that show's tmdb id.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional

LibraryOf = Callable[[str, Any], Optional[int]]

_FILE_COLS = ("id, relative_path, size_bytes, resolution, video_codec, audio_codec, "
              "dynamic_range, audio_channels, atmos, edition, runtime_seconds, audio_languages")


def _height(resolution: Any) -> Optional[int]:
    text = str(resolution or "").lower().strip()
    if text in ("4k", "uhd"):
        return 2160
    digits = text.rstrip("pi")
    return int(digits) if digits.isdigit() else None


def _rows_for(conn, kind: str, item_id: int) -> List[tuple]:
    """[(row id, owner column)] of every library row of the same title"""
    if kind == "movie":
        r = conn.execute("SELECT tmdb_id FROM movies WHERE id = ?", (item_id,)).fetchone()
        if not r:
            return []
        if r[0] is None:
            return [(item_id, "movie_id")]
        ids = [x[0] for x in conn.execute("SELECT id FROM movies WHERE tmdb_id = ? ORDER BY id", (r[0],))]
        return [(i, "movie_id") for i in ids]
    e = conn.execute(
        "SELECT e.season_number, e.episode_number, s.tmdb_id FROM episodes e "
        "JOIN shows s ON s.id = e.show_id WHERE e.id = ?", (item_id,)).fetchone()
    if not e:
        return []
    season, number, tmdb = e
    if tmdb is None:
        return [(item_id, "episode_id")]
    ids = [x[0] for x in conn.execute(
        "SELECT e.id FROM episodes e JOIN shows s ON s.id = e.show_id "
        "WHERE s.tmdb_id = ? AND e.season_number = ? AND e.episode_number = ? ORDER BY e.id",
        (tmdb, season, number))]
    return [(i, "episode_id") for i in ids]


def versions(conn, kind: str, item_id: int, *, library_of: Optional[LibraryOf] = None,
             library_names: Optional[Dict[int, str]] = None,
             hidden: Iterable[int] = ()) -> List[Dict[str, Any]]:
    """the copies, best first (tallest picture, then biggest file). each says
    which row it plays through (``item_id``) and which file (``file_id``).
    a copy in a library this profile can't see is left out"""
    if kind not in ("movie", "episode"):
        return []
    hidden = set(hidden or ())
    lib_kind = "movie" if kind == "movie" else "show"
    out: List[Dict[str, Any]] = []
    for row_id, column in _rows_for(conn, kind, int(item_id)):
        for f in conn.execute(f"SELECT {_FILE_COLS} FROM media_files WHERE {column} = ?", (row_id,)):  # noqa: S608
            lib = library_of(lib_kind, f[1]) if library_of else None
            if lib is not None and lib in hidden:
                continue
            out.append({
                "item_id": row_id, "file_id": f[0],
                "height": _height(f[3]), "resolution": f[3],
                "video_codec": f[4], "audio_codec": f[5], "dynamic_range": f[6],
                "audio_channels": f[7], "atmos": bool(f[8]), "edition": f[9],
                "audio_languages": f[11],  # 'it,en'; nothing when nobody looked yet
                "size_bytes": f[2], "runtime_seconds": f[10],
                "library_id": lib, "library": (library_names or {}).get(lib) if lib is not None else None,
                "file_name": str(f[1] or "").replace("\\", "/").rsplit("/", 1)[-1],
            })
    out.sort(key=lambda v: (-(v["height"] or 0), -(v["size_bytes"] or 0)))
    return out
