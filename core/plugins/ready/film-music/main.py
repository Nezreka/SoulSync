"""the music of a movie or show, and the other way round"""

import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

MONTH = 30 * 24 * 3600
API = "https://musicbrainz.org/ws/2/"
# what the title of a soundtrack has beside the title of the movie
WORDS = r"soundtrack|score|ost|motion picture|music from|songs from|music inspired|original music"
EXTRA = re.compile(rf"\b(?:{WORDS})\b", re.I)


def section(ctx, place, about):
    if place == "album":
        return _its_movie(ctx, about["title"])
    here = _albums(ctx, about["title"])
    if here:
        return {"title": "Its music", "items": [{"album": a["id"]} for a in here], "keep_s": 3600}
    found = _elsewhere(ctx, about["title"], about.get("year"), place)
    return {"title": "Its music", "subtitle": "Not in your library yet", "keep_s": 24 * 3600, "items": [
        {"title": f["title"], "subtitle": f["artist"], "action": "get", "about": f,
         "image": f"https://coverartarchive.org/release-group/{f['id']}/front-250"} for f in found]}


def action(ctx, name, what, form):
    if name == "play":
        here = _albums(ctx, what["title"])
        if not here:
            raise ctx.Stop("There is no music from it in your library")
        songs = ctx.ask("library.album", id=here[0]["id"])["tracks"]
        return {"play": {"items": [{"song": s["id"]} for s in songs]}}
    got = _ask("release", {"release-group": what["id"], "inc": "recordings+artist-credits", "limit": 5})
    releases = sorted(got.get("releases") or [], key=lambda r: r.get("status") != "Official")
    songs = [{"title": t["title"], "artist": _credit(t) or what["artist"], "album": what["title"],
              "duration_ms": t.get("length") or None}
             for r in releases[:1] for m in r.get("media") or [] for t in m.get("tracks") or []]
    if not songs:
        raise ctx.Stop("MusicBrainz doesn't know its songs")
    did = ctx.ask("wishlist.add", songs=songs[:500])
    waits = f", {did['waiting']} wait for an admin" if did["waiting"] else ""
    return {"message": f"{did['added'] + did['waiting']} songs asked for{waits}", "refresh": True}


def _its_movie(ctx, title):
    if not EXTRA.search(title):
        return None
    name = re.split(rf"\s*[\(\[:–-]\s*(?=.*\b(?:{WORDS})\b)", title, maxsplit=1, flags=re.I)[0]
    name = re.sub(rf"^(?:{WORDS})\W+(?:the\W+)?", "", name, flags=re.I).strip() or title
    found = ctx.ask("videos.search", words=name, limit=20)
    items = [{kind: v["id"]} for kind, many in (("movie", found["movies"]), ("show", found["shows"]))
             for v in many if _key(v["title"]) == _key(name)]
    return {"title": "Where it's from", "items": items, "keep_s": 3600}


def _albums(ctx, title):
    found = ctx.ask("library.search", words=title, limit=40)["albums"]
    return [a for a in found if _fits(a["title"], title) or (a["type"] == "soundtrack" and _key(a["title"]) == _key(title))]


def _fits(album, title):
    """"Up (Original Motion Picture Soundtrack)" for Up, and nothing for "Upstairs" """
    album_key, key = _key(album), _key(title)
    if not key or not EXTRA.search(album):
        return False
    left = re.sub(rf"\b(?:{WORDS}|original|from|the|and|by|deluxe|edition|expanded|complete|volume|vol|television|tv|series|"
                  r"film|movie|picture|various artists|remastered|\d+)\b", " ", album_key.replace(key, " ", 1))
    return bool(re.search(rf"\b{re.escape(key)}\b", album_key)) and not left.strip()


def _key(text):
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


def _elsewhere(ctx, title, year, place):
    kept = Path(ctx.folder) / "found.json"
    try:
        known = json.loads(kept.read_text("utf-8"))
    except (OSError, ValueError):
        known = {}
    key = f"{place}|{_key(title)}|{year}"
    if key in known and time.time() - known[key]["at"] < MONTH:
        return known[key]["found"]
    words = title.replace("\\", " ").replace('"', " ")
    got = _ask("release-group", {"query": f'releasegroup:"{words}" AND secondarytype:soundtrack', "limit": 25})
    found = []
    for g in got.get("release-groups") or []:
        when = (g.get("first-release-date") or "")[:4]
        near = not year or not when.isdigit() or (abs(int(when) - year) <= 1 if place == "movie" else int(when) >= year)
        if near and (_key(g["title"]) == _key(title) or _fits(g["title"], title)):
            found.append({"id": g["id"], "title": g["title"], "artist": _credit(g)})
    known = {k: v for k, v in known.items() if time.time() - v["at"] < MONTH}
    known[key] = {"at": time.time(), "found": found[:8]}
    kept.write_text(json.dumps(known), "utf-8")
    return found[:8]


def _credit(thing):
    return "".join(c["name"] + (c.get("joinphrase") or "") for c in thing.get("artist-credit") or [] if c.get("name"))


def _ask(what, args):
    url = f"{API}{what}?{urllib.parse.urlencode({**args, 'fmt': 'json'})}"
    asked = urllib.request.Request(url, headers={"User-Agent": "SoulSync film music/1.0 (https://github.com/Nezreka/SoulSync)"})
    with urllib.request.urlopen(asked, timeout=8) as r:
        return json.loads(r.read(4_000_000))
