"""Writes tests/player/guide/fixture.json: synthetic guide inputs shaped like
the real routes' answers, covering every kind of channel and the cases the
port has to get exactly right (accents and emoji in names, ties broken by
locale order, a film series in order, a marathon, people, a hidden and a
renamed lineup entry, commercials by era, premieres, a window across
midnight). Run it, then regenerate expected.json with the TypeScript:

    cd webui && npx vitest run src/routes/player/-lib/guide-parity.test.ts
    (with GUIDE_PARITY_OUT=../tests/player/guide/expected.json)
"""

from __future__ import annotations

import json
import random
from pathlib import Path

HERE = Path(__file__).parent

MOVIE_FIELDS = ["id", "title", "year", "runtime_seconds", "content_rating", "rating", "genre_ids",
                "added_at", "has_poster", "has_backdrop", "studio", "tmdb_id", "collection_id",
                "collection", "library_id"]
SHOW_FIELDS = ["id", "title", "year", "network", "content_rating", "rating", "genre_ids", "added_at",
               "has_poster", "has_backdrop", "episode_count", "episodes", "tmdb_id", "library_id"]
GENRES = {"1": "Comedy", "2": "Horror", "3": "Animation", "4": "Drama", "5": "Thriller",
          "6": "Science Fiction", "7": "Family", "8": "Crime", "9": "Documentary", "10": "Romance"}
RATINGS = ["G", "PG", "PG-13", "R", "TV-Y", "TV-Y7", "TV-G", "TV-PG", "TV-14", "TV-MA", None]
STUDIOS = ["Universal Pictures", "Warner Bros.", "Pixar", "A24", "Studio Ghibli", "Ünïversal Clone"]
NETWORKS = ["Netflix", "HBO", "Disney+", "Disney", "ABC", "BBC One", "Cartoon Network", "AMC 🎬"]
COLLECTIONS = ["[REC] Collection", "28 Days/Weeks/Years Later Collection", "Alien Collection",
               "Toy Story Collection"]
NOW = 1797199200000          # 2026-12-13 15:20 in Los Angeles
FROM = 1797197400000
TO = FROM + 12 * 3600000     # across midnight


def build() -> dict:
    rng = random.Random(2679)
    movies = []
    for i in range(1, 121):
        year = rng.choice([1955, 1968, 1977, 1984, 1989, 1993, 1999, 2004, 2011, 2016, 2022, None])
        coll = COLLECTIONS[i % 4] if i % 7 == 0 else None
        movies.append([i, f"Film {i} {'Ünïcode' if i % 11 == 0 else ''}".strip(), year,
                       rng.choice([0, 45, 3600, 5400, 6300, 7200, 9000, 30000]),
                       rng.choice(RATINGS), rng.choice([None, 5.5, 7.0, 7.4, 8.0, 8.6]),
                       rng.sample(range(1, 11), rng.randint(0, 3)),
                       rng.choice(["2026-12-01 10:00:00", "2026-11-20 08:00:00", "2025-01-01 00:00:00",
                                   "2026-12-10T05:00:00", None]),
                       rng.choice([0, 1]), 1, rng.choice(STUDIOS + [None]), 1000 + i,
                       (i % 4) if coll else None, coll, 1])
    shows = []
    ep_id = 10_000
    for i in range(1, 41):
        eps = []
        for e in range(rng.randint(1, 9)):
            ep_id += 1
            eps.append([ep_id, 1 + e // 5, 1 + e % 5, rng.choice([1320, 1500, 2640, 3000, None]),
                        rng.choice([None, f"Part {e}", "Pilot"])])
        title = f"Show {i}" + (" 🎉" if i == 7 else "")
        shows.append([i, title, rng.choice([1990, 2005, 2019, None]), rng.choice(NETWORKS + [None]),
                      rng.choice(RATINGS), rng.choice([None, 6.0, 8.2, 9.1]),
                      rng.sample(range(1, 11), rng.randint(0, 3)),
                      rng.choice(["2026-12-05 10:00:00", "2024-06-01 00:00:00", None]),
                      1, 1, len(eps), eps, 2000 + i, 2])
    youtube = [{"id": f"yt{i:03d}", "title": f"Clip {i}", "channel_title": rng.choice(["Good Mythical Morning", "Mythical Kitchen", "Other"]),
                "channel_id": f"UC{i % 3}", "duration_seconds": rng.choice([30, 600, 1200, 1959]),
                "thumbnail_url": f"https://i.ytimg.com/vi/yt{i:03d}/hq720.jpg" if i % 2 else None}
               for i in range(1, 25)]
    home = [{"id": i, "title": f"Home {i}", "album": "Home Videos" if i % 2 else "", "duration_s": rng.choice([4.3, 90, 300]),
             "thumb_url": f"/api/player/home/thumb/{i}?v=1" if i % 3 else None} for i in range(1, 8)]
    collections = [
        {"id": 430, "name": "Staff picks", "media_type": "movie", "members": list(range(1, 30, 3)), "guide": True},
        {"id": 431, "name": "Pinned shows", "media_type": "show", "members": [1, 2, 3, 99], "pinned": True},
        {"id": 432, "name": "Not in guide", "media_type": "movie", "members": [1, 2, 3, 4], "guide": False},
        {"id": 433, "name": "Null switch", "media_type": "movie", "members": [5, 6, 7, 8], "guide": None, "pinned": True},
    ]
    music_channels = [
        {"id": "music-genre-electronic", "name": "Electronic", "kind": "genre", "count": 43696,
         "tracks": [[5000 + t, f"Song {t}", f"Artist {t % 5}", rng.choice([0, 168, 240, 31]), 40 + t % 6] for t in range(40)]},
        {"id": "music-vibe-chill", "name": "Chill", "kind": "vibe", "count": 1200,
         "tracks": [[6000 + t, f"Chill {t}", "Calm", 200, 7] for t in range(12)]},
        {"id": "music-genre-thin", "name": "Thin", "kind": "genre", "count": 2,
         "tracks": [[7000, "Only", "One", 200, 1]]},
        # a holiday's songs: with its films, and music all the same
        {"id": "music-season-christmas", "name": "Christmas music", "kind": "season", "count": 2001,
         "tracks": [[8000 + t, f"Noël {t}", f"Choir {t % 4}", 150 + 10 * t, 50 + t % 3] for t in range(30)]},
    ]
    music_pool = [{"id": 9000 + t, "title": f"Pool {t}", "artist_name": f"Band {t % 7}",
                   "duration": rng.choice([None, 180000, 245500, 5000]), "album_id": rng.choice([None, 12, 13])}
                  for t in range(60)]
    playlists = [
        {"id": 101, "name": "Road trip", "songs": [{"track_id": 300 + t if t % 9 else None, "title": f"Track {t}",
                                                    "artist": "Somebody", "duration_ms": 200000 + t * 1000,
                                                    "album_id": 5 if t % 2 else None} for t in range(25)]},
        {"id": 102, "name": "Too short", "songs": [{"track_id": 1, "title": "x", "duration_ms": 30000}]},
    ]
    clips = [{"id": f"arc-{i:04d}", "title": f"{y} Ad {i}", "era": era, "year": y, "duration_seconds": d}
             for i, (y, era, d) in enumerate([(1977, "70s", 30), (1985, "80s", 60), (1987, "80s", 10),
                                              (1994, "90s", 30), (1999, "90s", 45), (2003, "2000s", 15),
                                              (2009, "2000s", 120), (1972, "70s", 0)])]
    made = [
        {"id": "c-yt", "scope": "server", "spec": {"name": "Mythical Forever", "kinds": ["youtube"], "genres": [],
                                                     "decades": [], "studios": [], "networks": [],
                                                     "youtube_channels": ["Good Mythical Morning", "Mythical Kitchen"],
                                                     "collection": None, "min_score": None, "kids": False,
                                                     "added_days": None, "show": None, "people": [], "order": "shuffle"}},
        {"id": "c-mine", "scope": "mine", "spec": {"name": "My 80s comedy", "kinds": ["movies", "tv"], "genres": ["comedy"],
                                                    "decades": [1980], "studios": [], "networks": [], "collection": None,
                                                    "min_score": 5, "kids": False, "added_days": None, "show": None,
                                                    "people": [], "order": "in_order"}},
        {"id": "c-marathon", "scope": "mine", "spec": {"name": "Marathon", "kinds": ["tv"], "genres": [], "decades": [],
                                                        "studios": [], "networks": [], "collection": None,
                                                        "min_score": None, "kids": False, "added_days": None, "show": 3,
                                                        "people": [], "order": "in_order"}},
        {"id": "c-people", "scope": "mine", "spec": {"name": "Their work", "kinds": ["movies", "tv"], "genres": [],
                                                      "decades": [], "studios": [], "networks": [], "collection": None,
                                                      "min_score": None, "kids": False, "added_days": 30, "show": None,
                                                      "people": [{"id": 77, "name": "Someone"}], "order": "shuffle"}},
        # hand-picked: a full show (one season, more often), a sampled show
        # (less), two films and a YouTube channel, episodes in blocks of two
        {"id": "c-picks", "scope": "mine", "spec": {"name": "Picked", "kinds": [], "genres": [], "decades": [],
                                                     "studios": [], "networks": [], "collection": None,
                                                     "min_score": None, "kids": False, "added_days": None,
                                                     "show": None, "people": [], "order": "shuffle",
                                                     "picks": [{"type": "show", "id": 3, "seasons": [1], "weight": 3},
                                                               {"type": "show", "id": 5, "weight": 1},
                                                               {"type": "movie", "id": 10, "weight": 2},
                                                               {"type": "movie", "id": 11, "weight": 1},
                                                               {"type": "youtube", "id": "UC1", "weight": 2}],
                                                     "air": {"blocks": 2, "daypart": False, "rotate": True}}},
        # rules plus picks, with excludes, films kept for the evening
        {"id": "c-mix", "scope": "server", "spec": {"name": "Comedy plus", "kinds": ["movies", "tv"],
                                                     "genres": ["comedy"], "decades": [], "studios": [],
                                                     "networks": [], "collection": None, "min_score": None,
                                                     "kids": False, "added_days": None, "show": None, "people": [],
                                                     "order": "shuffle",
                                                     "picks": [{"type": "youtube", "id": "UC2", "weight": 3}],
                                                     "exclude": [{"type": "movie", "id": 12}, {"type": "show", "id": 1},
                                                                 {"type": "youtube", "id": "UC0"}],
                                                     "air": {"daypart": True}}},
        # how it airs, no picks: plain shuffle, three back to back
        {"id": "c-air", "scope": "mine", "spec": {"name": "Blocks", "kinds": ["tv"], "genres": [], "decades": [],
                                                   "studios": [], "networks": [], "collection": None,
                                                   "min_score": None, "kids": False, "added_days": None,
                                                   "show": None, "people": [], "order": "shuffle",
                                                   "air": {"blocks": 3, "daypart": False, "rotate": False}}},
    ]
    shows_detail = {"3": {"id": 3, "title": "Show 3", "display_title": "Show Three", "has_poster": True,
                          "seasons": [{"season_number": 0, "episodes": [{"id": 90001, "episode_number": 1, "title": "Special",
                                                                         "runtime_minutes": 40}]},
                                      {"season_number": 1, "episodes": [
                                          {"id": 90003, "episode_number": 2, "title": None, "runtime_minutes": 30},
                                          {"id": 90002, "episode_number": 1, "title": "Pilot", "runtime_minutes": 45},
                                          {"id": 90004, "episode_number": 3, "runtime_minutes": 22, "owned": False},
                                          {"id": 90005, "episode_number": 4, "runtime_minutes": 50}]}]}}
    people = {"77": {"name": "Someone", "movies": list(range(1, 60, 2)), "shows": [1, 4, 9]}}
    premieres = [
        {"key": "episode:10003", "kind": "episode", "id": 10003, "show_id": 2, "title": "Show 2", "subtitle": "S1 E2",
         "seconds": 1500, "at": NOW + 3600000, "homes": ["nowhere", "type-tv"], "has_poster": True},
        {"key": "movie:5", "kind": "movie", "id": 5, "show_id": None, "title": "Film 5", "subtitle": None,
         "seconds": 5400, "at": NOW + 5 * 3600000, "homes": ["type-movies"], "has_poster": False},
        {"key": "movie:6", "kind": "movie", "id": 6, "show_id": None, "title": "Film 6", "subtitle": None,
         "seconds": 5400, "at": NOW + 5 * 3600000, "homes": ["type-movies"], "has_poster": True},
        {"key": "movie:7", "kind": "movie", "id": 7, "show_id": None, "title": "Short", "subtitle": None,
         "seconds": 0, "at": NOW, "homes": ["type-movies"], "has_poster": True},
    ]
    # a holiday's channels: films and episodes the sample hasn't got, one of a
    # show and one film this view can't see, and one too thin to be a channel
    seasons = [
        {"id": "season-christmas-movies", "name": "Christmas movies", "holiday": "christmas", "blurb": "9 films",
         "movies": [2, 5, 8, 11, 14, 17, 20, 23, 999], "episodes": []},
        {"id": "season-christmas-tv", "name": "Christmas episodes", "holiday": "christmas",
         "blurb": "13 episodes from 5 shows", "movies": [],
         "episodes": [[70000 + e, 1 + e % 4, 9, 1500 + 60 * e, f"Noël {e}" if e % 3 else "", e % 2, 1 + e % 5]
                      for e in range(12)] + [[70099, 1, 1, 1500, "Hidden", 1, 888]]},
        {"id": "season-christmas-kids", "name": "Christmas for kids", "holiday": "christmas", "blurb": "1 film",
         "movies": [2], "episodes": []},
    ]
    lineup = [{"channel_id": "type-tv", "hidden": False, "name": "Television"},
              {"channel_id": "pick-late", "hidden": True, "name": None},
              {"channel_id": "kids", "hidden": False, "name": None}]
    return {"now": NOW, "from": FROM, "to": TO, "inputs": {
        "catalog_wire": {"fields": {"movie": MOVIE_FIELDS, "show": SHOW_FIELDS}, "genres": GENRES,
                         "movies": movies, "shows": shows, "youtube": youtube, "home": home},
        "clock": {"tz": "America/Los_Angeles", "offset_minutes": -480, "day": "2026-12-13"},
        "collections": collections,
        "commercials": {"enabled": True, "era": "auto", "mode": "classic", "clips": clips},
        "premieres": premieres, "lineup": lineup, "seasons": seasons,
        "made_list": made, "shows": shows_detail, "people": people,
        "playlists": playlists, "music_channels": music_channels, "music_pool": music_pool,
    }}


if __name__ == "__main__":
    (HERE / "fixture.json").write_text(json.dumps(build(), indent=None, ensure_ascii=False), encoding="utf-8")
    print("wrote", HERE / "fixture.json")
