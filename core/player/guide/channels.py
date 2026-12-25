"""The guide's channels, made from what is actually in the library: a
line-by-line port of webui/src/routes/player/-lib/channels.ts (and the
catalog decoder in -lib/catalog.ts). Kept in step with the TypeScript by the
parity tests (tests/player/guide). Items are GuideItem dicts; a channel is a
dict: id, name, kind, blurb, pool, and optionally ordered, music, number.
"""

from __future__ import annotations

import datetime as _dt
import math
import re
import unicodedata
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence
from urllib.parse import quote, unquote

MIN_POOL = 3
KID_RATINGS = {"G", "PG", "TV-Y", "TV-Y7", "TV-Y7-FV", "TV-G", "TV-PG"}
LITTLE_RATINGS = ("TV-Y", "TV-Y7", "TV-Y7-FV", "G")
DAY_MS = 86_400_000

CHANNEL_GROUPS = ["season", "network", "pick", "server", "rule", "type", "genre", "studio",
                  "collection", "decade", "kids", "playlist", "vibe", "music"]


# ── JavaScript helpers ─────────────────────────────────────────────────────

def _js_str_num(v: Any) -> str:
    """String(n) for a JSON number"""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _char_class(ch: str) -> int:
    """ICU root order: spaces, then punctuation and symbols, then digits,
    then letters"""
    if ch.isspace():
        return 0
    if ch.isdigit():
        return 2
    if ch.isalpha():
        return 3
    return 1


def locale_key(text: str):
    """String.localeCompare (ICU root collation), close enough for the names a
    library holds: compared letter by letter on base letters (class first),
    then accents, then case with lower case first"""
    text = text or ""
    folded = unicodedata.normalize("NFKD", text)
    base = "".join(c for c in folded if not unicodedata.combining(c))
    primary = tuple((_char_class(c), c.casefold()) for c in base)
    secondary = tuple(unicodedata.combining(c) for c in folded)
    tertiary = tuple(0 if c.islower() or not c.isalpha() else 1 for c in base)
    return (primary, secondary, tertiary, text)


def js_locale_compare(a: str, b: str) -> int:
    ka, kb = locale_key(a), locale_key(b)
    return -1 if ka < kb else (1 if ka > kb else 0)


def js_to_locale(n: int) -> str:
    """Number.toLocaleString() in en-US"""
    return f"{n:,}"


def _parse_added(added: Optional[str]) -> Optional[float]:
    """Date.parse(added includes T ? added : added with T + 'Z'), in ms"""
    if not added:
        return None
    text = added if "T" in added else added.replace(" ", "T", 1) + "Z"
    try:
        t = text.replace("Z", "+00:00")
        parsed = _dt.datetime.fromisoformat(t)
        if parsed.tzinfo is None:
            # a date-time with no zone is local time to Date.parse
            parsed = parsed.astimezone()
        return parsed.timestamp() * 1000
    except ValueError:
        return None


def is_kid_safe(rating: Optional[str]) -> bool:
    return bool(rating) and rating.strip().upper() in KID_RATINGS


def decade_of(year: Any) -> Optional[int]:
    if not year or not isinstance(year, (int, float)) or not math.isfinite(year) or year < 1900:
        return None
    return math.floor(year / 10) * 10


def decade_label(decade: int) -> str:
    return f"{str(decade)[-2:]}s"


_NON_WORD = re.compile(r"[^A-Za-z0-9_]+")


def slug(text: str) -> str:
    """lower case, NFKD, every run of non-[A-Za-z0-9_] to one dash (JS \\w is ASCII)"""
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = _NON_WORD.sub("-", t)
    return t.strip("-")


# ── artwork and links, as the web makes them ───────────────────────────────

def poster_url(kind: str, ident: Any, w: int = 342) -> str:
    return f"/api/video/poster/{kind}/{_js_str_num(ident)}?w={w}"


_YT_ID = re.compile(r"i\.ytimg\.com/vi(?:_webp)?/([\w-]{6,})/")


def _img_proxy(url: str) -> str:
    return f"/api/video/img?u={quote(url, safe='')}"


def youtube_thumb(url: Optional[str], vid: Optional[str] = None) -> Optional[str]:
    """youtubeThumb(url, 'card', id)"""
    found = _YT_ID.search(url) if url else None
    video_id = vid or (found.group(1) if found else None)
    if video_id:
        return _img_proxy(f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg")
    return _img_proxy(url) if url else None


def youtube_href(video_id: str, channel_id: Optional[str]) -> Optional[str]:
    if not channel_id:
        return None
    return f"/player/youtube/{quote(channel_id, safe='')}?video={quote(video_id, safe='')}"


def album_art(album_id: Any) -> Optional[str]:
    return f"/api/library/v2/artwork/album/{_js_str_num(album_id)}?size=thumb" if album_id else None


# ── the catalog (catalog.ts decodeCatalog) ────────────────────────────────

def decode_catalog(wire: Dict[str, Any]) -> Dict[str, Any]:
    genres = wire.get("genres") or {}

    def genre_names(ids):
        if not isinstance(ids, list):
            return []
        return [genres[str(_js_str_num(i))] for i in ids if genres.get(str(_js_str_num(i)))]

    def reader(fields):
        index = {name: i for i, name in enumerate(fields or [])}

        def get(row, name):
            i = index.get(name)
            return row[i] if i is not None and i < len(row) else None
        return get

    def num(v):
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None

    def s(v):
        return v if isinstance(v, str) and v else None

    fields = wire.get("fields") or {}
    m = reader(fields.get("movie"))
    movies = []
    for row in wire.get("movies") or []:
        movies.append({
            "id": int(m(row, "id")), "title": s(m(row, "title")) or "", "year": num(m(row, "year")),
            "runtime_seconds": num(m(row, "runtime_seconds")), "content_rating": s(m(row, "content_rating")),
            "rating": num(m(row, "rating")), "genres": genre_names(m(row, "genre_ids")),
            "added_at": s(m(row, "added_at")), "has_poster": bool(m(row, "has_poster")),
            "has_backdrop": bool(m(row, "has_backdrop")), "studio": s(m(row, "studio")),
            "collection": s(m(row, "collection")),
        })
    sh = reader(fields.get("show"))
    shows = []
    for row in wire.get("shows") or []:
        shows.append({
            "id": int(sh(row, "id")), "title": s(sh(row, "title")) or "", "year": num(sh(row, "year")),
            "network": s(sh(row, "network")), "content_rating": s(sh(row, "content_rating")),
            "rating": num(sh(row, "rating")), "genres": genre_names(sh(row, "genre_ids")),
            "added_at": s(sh(row, "added_at")), "has_poster": bool(sh(row, "has_poster")),
            "has_backdrop": bool(sh(row, "has_backdrop")),
            "episodes": sh(row, "episodes") or [],
        })
    return {"movies": movies, "shows": shows, "youtube": list(wire.get("youtube") or []),
            "home": list(wire.get("home") or []) if isinstance(wire.get("home"), list) else []}


# ── items ─────────────────────────────────────────────────────────────────

def movie_item(movie: Dict[str, Any]) -> Dict[str, Any]:
    return {"key": f"movie:{movie['id']}", "title": movie["title"],
            "subtitle": _js_str_num(movie["year"]) if movie.get("year") else None,
            "seconds": movie["runtime_seconds"] if movie.get("runtime_seconds") is not None else 0,
            "href": f"/player/movies/{movie['id']}",
            "art": poster_url("movie", movie["id"]) if movie.get("has_poster") else None,
            # the wide picture for a wide card (#2819)
            "wide": f"/api/video/backdrop/movie/{_js_str_num(movie['id'])}?w=780"
            if movie.get("has_backdrop") else None,
            "kind": "movie"}


def episode_items(show: Dict[str, Any], cache: Dict[int, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    hit = cache.get(id(show))
    if hit is not None:
        return hit
    href = f"/player/tv/{show['id']}"
    art = poster_url("show", show["id"]) if show.get("has_poster") else None
    backdrop = f"/api/video/backdrop/show/{_js_str_num(show['id'])}?w=780" if show.get("has_backdrop") else None
    items = []
    for ep in show.get("episodes") or []:
        ep = list(ep) + [None] * (6 - len(ep))
        ident, season, episode, seconds, title, still = ep[:6]
        items.append({"key": f"episode:{_js_str_num(ident)}", "title": show["title"],
                      "subtitle": f"S{_js_tpl(season)} E{_js_tpl(episode)}" + (f" · {title}" if title else ""),
                      "seconds": seconds if seconds is not None else 0, "href": href, "art": art,
                      # the episode airing, not its show (#2819)
                      "wide": f"/api/video/poster/episode/{_js_str_num(ident)}?w=500" if still else backdrop,
                      "kind": "episode"})
    cache[id(show)] = items
    return items


def _js_tpl(v: Any) -> str:
    """a value in a template string"""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    return _js_str_num(v)


def home_item(video: Dict[str, Any]) -> Dict[str, Any]:
    thumb = video.get("thumb_url")
    return {"key": f"home:{video.get('id')}", "title": video.get("title"),
            "subtitle": video.get("album") or None,
            "seconds": video.get("duration_s") if video.get("duration_s") is not None else 0,
            "art": thumb or None, "kind": "home", "href": "/player/home-videos"}


def youtube_item(video: Dict[str, Any]) -> Dict[str, Any]:
    vid = video.get("id")
    return {"key": f"youtube:{vid}", "title": video.get("title"),
            "subtitle": video.get("channel_title") if video.get("channel_title") is not None else None,
            "seconds": video.get("duration_seconds") if video.get("duration_seconds") is not None else 0,
            "art": youtube_thumb(video.get("thumbnail_url"), vid), "kind": "youtube",
            "href": youtube_href(vid, video.get("channel_id")) or "/player/youtube"}


def track_item(track: Dict[str, Any]) -> Dict[str, Any]:
    return {"key": f"track:{_js_str_num(track['id'])}", "title": track.get("title"),
            "subtitle": track.get("artist") if track.get("artist") is not None else None,
            "seconds": track.get("seconds") if track.get("seconds") is not None else 0,
            "href": track.get("href"), "art": track.get("art"), "kind": "track"}


# ── channels ──────────────────────────────────────────────────────────────

def _has_enough(pool: Sequence[Dict[str, Any]], need: int = MIN_POOL) -> bool:
    seen = set()
    for item in pool:
        seen.add(item["key"])
        if len(seen) >= need:
            return True
    return False


def _seconds_ok(item: Dict[str, Any]) -> bool:
    s = item.get("seconds")
    return isinstance(s, (int, float)) and not isinstance(s, bool) and s >= 60


def add(out: List[Dict[str, Any]], channel: Dict[str, Any]) -> None:
    if any(c["id"] == channel["id"] for c in out):
        return
    playable = [i for i in channel["pool"] if _seconds_ok(i)]
    if _has_enough(playable):
        out.append({**channel, "pool": playable})


def music_type_channel(tracks: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    add(out, {"id": "type-music", "name": "Music", "kind": "music", "blurb": "songs from your library",
              "pool": [track_item(t) for t in tracks], "music": True})
    return out[0] if out else None


def _group_by(items: Iterable[Any], keys: Callable[[Any], List[str]]) -> Dict[str, List[Any]]:
    out: Dict[str, List[Any]] = {}
    for item in items:
        for key in keys(item):
            out.setdefault(key, []).append(item)
    return out


def _by_size(groups: Dict[str, List[Any]]):
    from functools import cmp_to_key
    entries = list(groups.items())
    return sorted(entries, key=cmp_to_key(
        lambda a, b: (len(b[1]) - len(a[1])) or js_locale_compare(a[0], b[0])))


def auto_channels(catalog: Dict[str, Any], now_ms: float, local_tz=None,
                  tracks: Sequence[Dict[str, Any]] = (), ep_cache=None) -> List[Dict[str, Any]]:
    from functools import cmp_to_key
    ep_cache = {} if ep_cache is None else ep_cache
    out: List[Dict[str, Any]] = []
    movies, shows, youtube = catalog["movies"], catalog["shows"], catalog["youtube"]

    def eps(show):
        return episode_items(show, ep_cache)

    def flat_eps(lst):
        return [e for s in lst for e in eps(s)]

    add(out, {"id": "type-movies", "name": "Movies", "kind": "type", "blurb": "every film you own",
              "pool": [movie_item(m) for m in movies]})
    add(out, {"id": "type-tv", "name": "TV", "kind": "type", "blurb": "episodes from every show",
              "pool": flat_eps(shows)})
    add(out, {"id": "type-youtube", "name": "YouTube", "kind": "type", "blurb": "your downloaded videos",
              "pool": [youtube_item(v) for v in youtube]})
    add(out, {"id": "type-home", "name": "Home videos", "kind": "type", "blurb": "your own clips",
              "pool": [home_item(v) for v in catalog.get("home") or []]})
    music = music_type_channel(tracks)
    if music:
        out.append(music)

    genre_movies = _group_by(movies, lambda m: m["genres"])
    genre_shows = _group_by(shows, lambda s: s["genres"])
    genres: Dict[str, Dict[str, List[Any]]] = {}
    for name, lst in genre_movies.items():
        genres[name] = {"movies": lst, "shows": []}
    for name, lst in genre_shows.items():
        if name in genres:
            genres[name]["shows"] = lst
        else:
            genres[name] = {"movies": [], "shows": lst}
    rows = sorted(genres.items(), key=cmp_to_key(
        lambda a, b: ((len(b[1]["movies"]) + len(b[1]["shows"])) - (len(a[1]["movies"]) + len(a[1]["shows"])))
        or js_locale_compare(a[0], b[0])))
    for name, entry in rows:
        parts = [f"{len(entry['movies'])} films" if entry["movies"] else "",
                 f"{len(entry['shows'])} shows" if entry["shows"] else ""]
        add(out, {"id": f"genre-{slug(name)}", "name": name, "kind": "genre",
                  "blurb": " · ".join(p for p in parts if p),
                  "pool": [movie_item(m) for m in entry["movies"]] + flat_eps(entry["shows"])})

    for name, lst in _by_size(_group_by(shows, lambda s: [s["network"]] if s.get("network") else [])):
        if len(lst) < 2:
            continue
        add(out, {"id": f"network-{slug(name)}", "name": name, "kind": "network",
                  "blurb": f"{len(lst)} shows", "pool": flat_eps(lst)})

    decades = _group_by(movies, lambda m: [] if decade_of(m.get("year")) is None else [str(decade_of(m["year"]))])
    for decade, lst in sorted(decades.items(), key=lambda kv: int(kv[0])):
        add(out, {"id": f"decade-{decade}", "name": f"{decade_label(int(decade))} movies", "kind": "decade",
                  "blurb": f"{len(lst)} films from the {decade}s", "pool": [movie_item(m) for m in lst]})

    def scored(x):
        return (x.get("rating") or 0) >= 8
    add(out, {"id": "pick-top", "name": "Top rated", "kind": "pick",
              "blurb": "films and shows scored 8 or better",
              "pool": [movie_item(m) for m in movies if scored(m)] + flat_eps([s for s in shows if scored(s)])})
    # local midnight on the server (the web uses the device's)
    now_local = _dt.datetime.fromtimestamp(now_ms / 1000, local_tz)
    today_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000
    month_ago = today_start - 30 * DAY_MS

    def fresh(x):
        t = _parse_added(x.get("added_at"))
        return t is not None and t >= month_ago
    add(out, {"id": "pick-new", "name": "New arrivals", "kind": "pick", "blurb": "added in the last month",
              "pool": [movie_item(m) for m in movies if fresh(m)] + flat_eps([s for s in shows if fresh(s)])})
    add(out, {"id": "pick-classics", "name": "Classics", "kind": "pick",
              "blurb": "films before 1980, scored 7 or better",
              "pool": [movie_item(m) for m in movies
                       if (m.get("year") if m.get("year") is not None else 9999) < 1980 and (m.get("rating") or 0) >= 7]})

    def has_genre(x, g):
        return any(y.lower() == g for y in x["genres"])
    add(out, {"id": "pick-comfort", "name": "Comfort TV", "kind": "pick", "blurb": "sitcoms, back to back",
              "pool": flat_eps([s for s in shows if has_genre(s, "comedy")])})
    add(out, {"id": "pick-late", "name": "Late night", "kind": "pick", "blurb": "horror and thrillers",
              "pool": [movie_item(m) for m in movies if has_genre(m, "horror") or has_genre(m, "thriller")]})

    def kid_safe(xs):
        return [x for x in xs if is_kid_safe(x.get("content_rating"))]

    def little(x):
        return (x.get("content_rating") or "").strip().upper() in LITTLE_RATINGS
    add(out, {"id": "kids", "name": "Kids", "kind": "kids", "blurb": "rated G, PG, TV-Y to TV-PG",
              "pool": [movie_item(m) for m in kid_safe(movies)] + flat_eps(kid_safe(shows))})
    add(out, {"id": "kids-little", "name": "Little ones", "kind": "kids", "blurb": "rated TV-Y, TV-Y7 and G",
              "pool": [movie_item(m) for m in movies if little(m)] + flat_eps([s for s in shows if little(s)])})
    add(out, {"id": "kids-cartoons", "name": "Cartoons", "kind": "kids", "blurb": "animation for kids",
              "pool": [movie_item(m) for m in kid_safe(movies) if has_genre(m, "animation")]
              + flat_eps([s for s in kid_safe(shows) if has_genre(s, "animation")])})
    add(out, {"id": "kids-tv", "name": "Kids TV", "kind": "kids", "blurb": "shows for kids, back to back",
              "pool": flat_eps(kid_safe(shows))})
    add(out, {"id": "kids-family", "name": "Family movies", "kind": "kids", "blurb": "G and PG films for everyone",
              "pool": [movie_item(m) for m in kid_safe(movies)]})

    for name, lst in _by_size(_group_by(movies, lambda m: [m["studio"]] if m.get("studio") else [])):
        if len(lst) < 6:
            continue
        add(out, {"id": f"studio-{slug(name)}", "name": name, "kind": "studio", "blurb": f"{len(lst)} films",
                  "pool": [movie_item(m) for m in lst]})
    for name, lst in _by_size(_group_by(movies, lambda m: [m["collection"]] if m.get("collection") else [])):
        if len(lst) < 3:
            continue
        in_order = sorted(lst, key=lambda m: m.get("year") or 0)
        add(out, {"id": f"collection-{slug(name)}", "name": re.sub(r"\s+collection$", "", name, flags=re.I),
                  "kind": "collection", "blurb": f"{len(lst)} films, in order",
                  "pool": [movie_item(m) for m in in_order], "ordered": True})
    return out


def playlist_channel(playlist: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    tracks = playlist["tracks"]
    add(out, {"id": f"playlist-{_js_str_num(playlist['id'])}", "name": playlist["name"], "kind": "playlist",
              "blurb": f"your playlist · {len(tracks)} songs", "pool": [track_item(t) for t in tracks],
              "music": True})
    return out[0] if out else None


def server_music_channel(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    vibe = c.get("kind") == "vibe"
    # a holiday's songs (core/player/season_music.py) are beside its films
    kind = "season" if c.get("kind") == "season" else "vibe" if vibe else "music"
    pool = []
    for row in c.get("tracks") or []:
        ident, title, artist, seconds, album_id = (list(row) + [None] * 5)[:5]
        pool.append(track_item({"id": ident, "title": title, "artist": artist, "seconds": seconds,
                                "href": f"/player/music/album/{_js_tpl(album_id)}",
                                "art": f"/api/library/v2/artwork/album/{_js_tpl(album_id)}?size=thumb"}))
    add(out, {"id": c["id"], "name": c["name"], "kind": kind,
              "blurb": f"{js_to_locale(int(c.get('count') or 0))} songs{' · by mood' if vibe else ''}",
              "music": True, "pool": pool})
    return out[0] if out else None


def season_channel(c: Dict[str, Any], catalog: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """a holiday's channel (core/player/seasons.py): films by id and episodes as
    rows, since the catalog holds only a sample of a show's episodes"""
    movies = {m["id"]: m for m in catalog["movies"]}
    shows = {s["id"]: s for s in catalog["shows"]}
    pool = [movie_item(movies[i]) for i in c.get("movies") or [] if i in movies]
    for row in c.get("episodes") or []:
        *episode, show_id = row
        if show_id in shows:
            pool += episode_items({**shows[show_id], "episodes": [episode]}, {})
    out: List[Dict[str, Any]] = []
    add(out, {"id": c["id"], "name": c["name"], "kind": "season", "blurb": c.get("blurb") or "", "pool": pool})
    return out[0] if out else None


def number_channels(channels: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    order = {k: i for i, k in enumerate(CHANNEL_GROUPS)}
    indexed = sorted(enumerate(channels), key=lambda ic: (order.get(ic[1]["kind"], 99), ic[0]))
    # the seasonal ones sit first with numbers of their own (11, 12, ...), so
    # every other channel keeps its number all year
    out: List[Dict[str, Any]] = []
    seasonal = 0
    for _, c in indexed:
        if c["kind"] == "season":
            out.append({**c, "number": 11 + seasonal})
            seasonal += 1
        else:
            out.append({**c, "number": 101 + len(out) - seasonal})
    return out


# ── channels people make ───────────────────────────────────────────────────

def _added_within(added: Optional[str], days: Optional[float], now: float) -> bool:
    if not days:
        return True
    t = _parse_added(added)
    return t is not None and now - t <= days * DAY_MS


def _same_word(lst: Sequence[str], value: Optional[str]) -> bool:
    if not lst:
        return True
    v = (value or "").lower()
    return bool(v) and any(x.lower() == v for x in lst)


def spec_matches(spec: Dict[str, Any], title: Dict[str, Any], kind: str, now: float, people) -> bool:
    if spec.get("people"):
        if not people:
            return False
        if title["id"] not in (people["movies"] if kind == "movies" else people["shows"]):
            return False
    if spec.get("genres") and not any(_same_word(spec["genres"], g) for g in title["genres"]):
        return False
    if spec.get("decades"):
        d = decade_of(title.get("year"))
        if (d if d is not None else -1) not in spec["decades"]:
            return False
    if spec.get("kids") and not is_kid_safe(title.get("content_rating")):
        return False
    if spec.get("min_score") is not None and (title.get("rating") or 0) < spec["min_score"]:
        return False
    if not _added_within(title.get("added_at"), spec.get("added_days"), now):
        return False
    if kind == "movies":
        if spec.get("networks") and not spec.get("studios"):
            return False
        if not _same_word(spec.get("studios") or [], title.get("studio")):
            return False
        if spec.get("collection") and title.get("collection") != spec["collection"]:
            return False
    else:
        if spec.get("studios") and not spec.get("networks"):
            return False
        if not _same_word(spec.get("networks") or [], title.get("network")):
            return False
        if spec.get("collection"):
            return False
    return True


def spec_blurb(spec: Dict[str, Any], show_title: Optional[str] = None) -> str:
    if spec.get("show"):
        return f"{show_title if show_title is not None else 'one show'}, start to finish"
    picks = spec.get("picks") or []
    if picks:
        counts = {"show": 0, "movie": 0, "youtube": 0}
        for pick in picks:
            if pick.get("type") in counts:
                counts[pick["type"]] += 1
        words = [f"{counts['show']} show{'' if counts['show'] == 1 else 's'}" if counts["show"] else "",
                 f"{counts['movie']} film{'' if counts['movie'] == 1 else 's'}" if counts["movie"] else "",
                 f"{counts['youtube']} YouTube channel{'' if counts['youtube'] == 1 else 's'}"
                 if counts["youtube"] else ""]
        picked = ", ".join(w for w in words if w)
        rules = spec_blurb({**spec, "picks": []}) if spec.get("kinds") else ""
        return " · ".join(b for b in (picked, f"plus {rules}" if rules else "") if b)
    kinds = " + ".join("TV" if k == "tv" else ("YouTube" if k == "youtube" else "movies")
                       for k in spec.get("kinds") or [])
    bits = [
        ", ".join(p.get("name") for p in (spec.get("people") or [])),
        kinds,
        ", ".join((spec.get("genres") or [])[:2]),
        ", ".join(f"{_js_str_num(d)}s" for d in spec.get("decades") or []) if spec.get("decades") else "",
        ", ".join(([*(spec.get("studios") or []), *(spec.get("networks") or []),
                    *(spec.get("youtube_channels") or [])])[:2]),
        spec.get("collection") or "",
        f"★ {_js_str_num(spec['min_score'])}+" if spec.get("min_score") is not None else "",
        f"added in {_js_str_num(spec['added_days'])} days" if spec.get("added_days") else "",
        "kids" if spec.get("kids") else "",
    ]
    return " · ".join(b for b in bits if b)


def _pick_key(kind: str, ident: Any) -> str:
    return f"{kind}:{_js_str_num(ident)}"


def pick_items(spec: Dict[str, Any], catalog: Dict[str, Any], ep_cache,
               full_shows: Optional[Dict[int, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """what the channel's picks put on it, in the order they were picked: a
    show's episodes (only the seasons chosen, if any), a film, a YouTube
    channel's videos. a pick no longer in the library adds nothing"""
    shows = {s["id"]: s for s in catalog["shows"]}
    movies = {m["id"]: m for m in catalog["movies"]}
    out: List[Dict[str, Any]] = []
    for pick in spec.get("picks") or []:
        kind, ident = pick.get("type"), pick.get("id")
        full = (full_shows or {}).get(ident) if kind == "show" else None
        if full:
            seasons = pick.get("seasons") or []
            of = full.get("seasons") or []
            out += ([it for i, it in enumerate(full["episodes"]) if i < len(of) and of[i] in seasons]
                    if seasons else list(full["episodes"]))
        elif kind == "show" and ident in shows:
            show = shows[ident]
            items = episode_items(show, ep_cache)
            seasons = pick.get("seasons") or []
            if seasons:
                eps = show.get("episodes") or []
                items = [it for it, ep in zip(items, eps, strict=False) if len(ep) > 1 and ep[1] in seasons]
            out += items
        elif kind == "movie" and ident in movies:
            out.append(movie_item(movies[ident]))
        elif kind == "youtube":
            out += [youtube_item(y) for y in catalog["youtube"] if y.get("channel_id") == ident]
    return out


def spec_weights(spec: Dict[str, Any]) -> Dict[str, int]:
    """how often each picked group airs, by rotation group (schedule.rotation_group)"""
    out: Dict[str, int] = {}
    for pick in spec.get("picks") or []:
        kind, ident, w = pick.get("type"), pick.get("id"), pick.get("weight") or 2
        if kind == "show":
            key = f"/player/tv/{_js_str_num(ident)}"
        elif kind == "movie":
            key = "__movies__"
            w = max(w, out.get(key, 0))
        elif kind == "youtube":
            key = "yt:/player/youtube/" + quote(str(ident), safe="")
        else:
            continue
        out[key] = w
    return out


def spec_air(spec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """the channel's own broadcast options (how it airs), or None for the
    guide's shared ones: a channel made before picks and air existed airs
    exactly as it did"""
    air = spec.get("air")
    picks = spec.get("picks") or []
    if not air and not picks:
        return None
    air = air or {}
    out: Dict[str, Any] = {
        "daypart": bool(air.get("daypart", not picks)),
        "blocks": int(air.get("blocks") or 1),
        "rotateShows": air.get("rotate", True) is not False,
    }
    if picks and out["rotateShows"]:
        out["weights"] = spec_weights(spec)
    return out


def spec_pool(spec: Dict[str, Any], catalog: Dict[str, Any], now: float, people, ep_cache,
              full_shows: Optional[Dict[int, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    pool = rule_pool(spec, catalog, now, people, ep_cache)
    if spec.get("picks"):
        seen = {i["key"] for i in pool}
        for item in pick_items(spec, catalog, ep_cache, full_shows):
            if item["key"] not in seen:
                seen.add(item["key"])
                pool.append(item)
    if spec.get("exclude"):
        gone = set()
        for x in spec["exclude"]:
            kind, ident = x.get("type"), x.get("id")
            if kind == "youtube":
                gone.add(("yt", ident))
            else:
                gone.add(_pick_key(kind, ident))
        shows_out = {f"/player/tv/{_js_str_num(x.get('id'))}" for x in spec["exclude"] if x.get("type") == "show"}

        def kept(item):
            if item.get("kind") == "episode" and item.get("href") in shows_out:
                return False
            if item.get("kind") == "movie" and item["key"] in gone:
                return False
            if item.get("kind") == "youtube":
                cid = (item.get("href") or "").split("?")[0].rsplit("/", 1)[-1]
                if ("yt", unquote(cid)) in gone:
                    return False
            return True
        pool = [i for i in pool if kept(i)]
    return pool


def rule_pool(spec: Dict[str, Any], catalog: Dict[str, Any], now: float, people, ep_cache) -> List[Dict[str, Any]]:
    """everything the channel's rules (its kinds and filters) match"""
    pool: List[Dict[str, Any]] = []
    kinds = spec.get("kinds") or []
    if "movies" in kinds:
        pool += [movie_item(m) for m in catalog["movies"] if spec_matches(spec, m, "movies", now, people)]
    if "tv" in kinds:
        for s in catalog["shows"]:
            if spec_matches(spec, s, "tv", now, people):
                pool += episode_items(s, ep_cache)
    if "youtube" in kinds:
        yt = spec.get("youtube_channels") or []
        for y in catalog["youtube"]:
            if spec.get("people"):
                continue
            if not _same_word(yt, y.get("channel_title")) and not _same_word(yt, y.get("channel_id")):
                continue
            pool.append(youtube_item(y))
    return pool


def spec_channel(saved: Dict[str, Any], catalog: Dict[str, Any], now: float, marathon, people,
                 ep_cache, full_shows: Optional[Dict[int, Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    spec = saved["spec"]
    pool = (marathon["episodes"] if marathon else []) if spec.get("show") else spec_pool(
        spec, catalog, now, people, ep_cache, full_shows)
    out: List[Dict[str, Any]] = []
    channel = {"id": f"made-{saved['id']}", "name": spec.get("name"),
               "kind": "server" if saved.get("scope") == "server" else "rule",
               "blurb": spec_blurb(spec, marathon["title"] if marathon else None), "pool": pool,
               "ordered": spec.get("order") == "in_order"}
    air = None if spec.get("show") else spec_air(spec)
    if air is not None:
        channel["air"] = air
    add(out, channel)
    return out[0] if out else None


def apply_lineup(channels: Sequence[Dict[str, Any]], entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    at = {e["channel_id"]: i for i, e in enumerate(entries)}
    by_id = {e["channel_id"]: e for e in entries}

    def key(ic):
        i, c = ic
        pos = at.get(c["id"])
        return (0, pos) if pos is not None else (1, i)
    out = []
    for _, c in sorted(enumerate(channels), key=key):
        e = by_id.get(c["id"])
        out.append({**c, "ownName": c["name"], "name": (e.get("name") if e else None) or c["name"],
                    "hidden": bool(e and e.get("hidden"))})
    return out


def marathon_items(show: Dict[str, Any]) -> List[Dict[str, Any]]:
    href = f"/player/tv/{show['id']}"
    art = poster_url("show", show["id"]) if show.get("has_poster") is not False else None
    seasons = sorted(show.get("seasons") or [], key=lambda s: s.get("season_number") or 999)
    out = []
    for season in seasons:
        eps = sorted((e for e in season.get("episodes") or [] if e.get("owned") is not False),
                     key=lambda e: e.get("episode_number"))
        for e in eps:
            out.append({"key": f"episode:{e['id']}", "title": show["title"],
                        "subtitle": f"S{_js_tpl(season.get('season_number'))} E{_js_tpl(e.get('episode_number'))}"
                        + (f" · {e['title']}" if e.get("title") else ""),
                        "seconds": (e.get("runtime_minutes") or 0) * 60, "href": href, "art": art,
                        "kind": "episode"})
    return out


def marathon_seasons(show: Dict[str, Any]) -> List[Any]:
    """the season of each of marathon_items' episodes, in the same order"""
    seasons = sorted(show.get("seasons") or [], key=lambda s: s.get("season_number") or 999)
    return [season.get("season_number") for season in seasons
            for e in season.get("episodes") or [] if e.get("owned") is not False]


def channel_art(channel: Dict[str, Any], n: int = 4) -> List[str]:
    out: List[str] = []
    seen = set()
    for item in channel["pool"]:
        art = item.get("art")
        if not art or art in seen:
            continue
        seen.add(art)
        out.append(art)
        if len(out) >= n:
            break
    return out


def studio_collection_channels(collections: Sequence[Dict[str, Any]], catalog: Dict[str, Any],
                               ep_cache) -> List[Dict[str, Any]]:
    movie_by_id = {m["id"]: m for m in catalog["movies"]}
    show_by_id = {s["id"]: s for s in catalog["shows"]}
    out: List[Dict[str, Any]] = []
    for col in collections:
        # guideCollections: an older server sends no switch, pinned ones only
        shown = bool(col["guide"]) if "guide" in col else bool(col.get("pinned"))
        if not shown:
            continue
        pool: List[Dict[str, Any]] = []
        members = col.get("members") or []
        if col.get("media_type") == "movie":
            for mid in members:
                if mid in movie_by_id:
                    pool.append(movie_item(movie_by_id[mid]))
        else:
            for sid in members:
                if sid in show_by_id:
                    pool += episode_items(show_by_id[sid], ep_cache)
        add(out, {"id": f"studio-col-{_js_str_num(col['id'])}", "name": col["name"], "kind": "collection",
                  "blurb": f"{len(members)} {'films' if col.get('media_type') == 'movie' else 'shows'} · SoulSync Collection",
                  "pool": pool})
    return out
