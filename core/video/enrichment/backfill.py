"""Video BACKFILL workers — enrich an already-identified item BY id.

The matcher workers (worker.py) find an external id for a title. These workers
take items we can already address (a tmdb/imdb/tvdb id, or a YouTube video id)
and fetch SUPPLEMENTARY data for them: artwork (fanart.tv), subtitle
availability (OpenSubtitles), and the no-key YouTube extras — Return YouTube
Dislike (like/dislike estimates) and SponsorBlock (crowd segments).

Each worker presents the EXACT same lifecycle + get_stats() shape as
VideoEnrichmentWorker, so the engine registry, the /api/video/enrichment routes,
and the Manage-Workers modal (cards / animations / pause-resume) drive them
identically — a new worker is just another entry in engine.workers.

Isolated: imports only video.db helpers + requests; no music code.
"""

from __future__ import annotations

import json
import threading
import time

from utils.logging_config import get_logger
from core.item_clock import ItemClock

logger = get_logger("video_enrichment.backfill")

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


# ── tiny HTTP helper with the status semantics the workers rely on ────────────
class _RateLimited(Exception):
    def __init__(self, retry_after=60):
        self.retry_after = retry_after


class _Unauthorized(Exception):
    pass


def _http_get_json(url, params=None, headers=None, timeout=12):
    """GET → parsed JSON (list or dict), or None for a 404 / unparseable body.
    Raises _Unauthorized (401/403), _RateLimited (429), or the underlying error
    so the worker can record 'error' vs back off vs mark 'not_found'."""
    import requests
    h = {"User-Agent": _UA}
    if headers:
        h.update(headers)
    r = requests.get(url, params=params, headers=h, timeout=timeout)
    if r.status_code == 404:
        return None
    if r.status_code in (401, 403):
        raise _Unauthorized()
    if r.status_code == 429:
        try:
            ra = int(r.headers.get("Retry-After") or 60)
        except (TypeError, ValueError):
            ra = 60
        raise _RateLimited(ra)
    r.raise_for_status()
    try:
        return r.json()
    except Exception:
        return None


def _http_post_json(url, json_body, headers=None, timeout=12):
    """POST JSON → parsed JSON, with the same status semantics as _http_get_json
    (for GraphQL services like AniList). 404 → None; 401/403 → _Unauthorized;
    429 → _RateLimited; other non-2xx → raises."""
    import requests
    h = {"User-Agent": _UA, "Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        h.update(headers)
    r = requests.post(url, json=json_body, headers=h, timeout=timeout)
    if r.status_code == 404:
        return None
    if r.status_code in (401, 403):
        raise _Unauthorized()
    if r.status_code == 429:
        try:
            ra = int(r.headers.get("Retry-After") or 60)
        except (TypeError, ValueError):
            ra = 60
        raise _RateLimited(ra)
    r.raise_for_status()
    try:
        return r.json()
    except Exception:
        return None


# ── base worker (lifecycle + loop + status; mirrors VideoEnrichmentWorker) ────
class VideoBackfillWorker:
    is_ratings = False
    requires_key = False   # True for workers gated on an API key (vs a keyless toggle)

    # timed, for the tasks view (core/item_clock.py)
    current_item = ItemClock()

    def __init__(self, db, service, display_name, interval=1.0):
        self.db = db
        self.service = service
        self.display_name = display_name
        self.interval = interval
        self.running = False
        self.paused = False
        self.should_stop = False
        self._thread = None
        self._stop = threading.Event()
        self.current_item = None
        self.stats = {"matched": 0, "not_found": 0, "errors": 0}
        self.note = None
        self._cooldown_until = 0.0
        self._limit_delay = 0
        self._enabled_cache = None

    # ── lifecycle ─────────────────────────────────────────────────────────────
    def start(self):
        if self.running:
            return
        self.should_stop = False
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self.should_stop = True
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        self.running = False

    def pause(self, persist=True):
        self.paused = True
        if persist:
            self._persist_paused()

    def resume(self, persist=True):
        self.paused = False
        if persist:
            self._persist_paused()

    def _persist_paused(self):
        try:
            self.db.set_setting(self.service + "_paused", "1" if self.paused else "0")
        except Exception:
            logger.exception("video backfill: could not persist pause for %s", self.service)

    def restore_paused(self):
        try:
            self.paused = str(self.db.get_setting(self.service + "_paused") or "") == "1"
        except Exception:
            logger.exception("video backfill: could not restore pause for %s", self.service)

    # the enabled flag is a settings read (a fresh sqlite connection), and a
    # dozen idle workers asking every second kept the cpu awake (#1922)
    ENABLED_TTL = 5.0

    @property
    def enabled(self):
        now = time.monotonic()
        cached = self._enabled_cache
        if cached is not None and now - cached[0] < self.ENABLED_TTL:
            return cached[1]
        try:
            value = bool(self._enabled())
        except Exception:
            value = False
        self._enabled_cache = (now, value)
        return value

    def forget_enabled(self):
        """Drop the cached enabled flag so a settings change shows at once."""
        self._enabled_cache = None

    # ── subclass hooks ────────────────────────────────────────────────────────
    def _enabled(self) -> bool:
        return True

    def test(self):
        return (True, self.display_name + " OK")

    def next_item(self):
        raise NotImplementedError

    def fetch(self, item):
        """Return data (truthy) on a hit, falsy for a genuine 'no data', or raise
        on a call failure (network/rate-limit/auth)."""
        raise NotImplementedError

    def record_ok(self, item, data):
        raise NotImplementedError

    def record_empty(self, item):
        raise NotImplementedError

    def record_error(self, item):
        raise NotImplementedError

    def breakdown(self) -> dict:
        raise NotImplementedError

    # ── loop ──────────────────────────────────────────────────────────────────
    def _run(self):
        from core.video import background_gate
        while not self.should_stop:
            if self.paused:
                self._stop.wait(1.0)
                continue
            if background_gate.paused():
                # nobody uses video and an admin paused it (#2523)
                self._stop.wait(30.0)
                continue
            if not self.enabled:
                self._stop.wait(self.ENABLED_TTL)
                continue
            if self._cooldown_until > time.monotonic():
                self.current_item = None
                self._stop.wait(15.0)
                continue
            try:
                did = self.process_one()
            except Exception:
                logger.exception("video backfill %s loop error", self.service)
                self.stats["errors"] += 1
                self._stop.wait(5.0)
                continue
            if did:
                self._stop.wait(self.interval)
            else:
                self.current_item = None
                self._stop.wait(10.0)

    def process_one(self) -> bool:
        item = self.next_item()
        if not item:
            return False
        if item.get("id") is None:
            # A malformed queue row must never crash-loop: record_* needs the id
            # to mark the item, so an exception here re-served the SAME item
            # every 5s forever (seen live as endless
            # "video backfill <service> loop error: KeyError 'id'").
            logger.warning("video backfill %s got an item without an id (%r) — idling",
                           self.service, item.get("title"))
            return False
        self.current_item = {"type": item.get("kind"), "name": item.get("title")}
        try:
            data = self.fetch(item)
        except _RateLimited as e:
            # Repeated refusals should space out even when a service
            # keeps returning the same short Retry-After. Never shorten it.
            self._limit_delay = max(15, e.retry_after, min(900, 2 * self._limit_delay))
            self._cooldown_until = time.monotonic() + self._limit_delay
            self.note = self.display_name + " rate-limited — backing off"
            logger.warning("%s rate-limited; idling %ss", self.display_name, self._limit_delay)
            return False
        except _Unauthorized:
            self.note = self.display_name + " rejected the API key"
            self.pause(persist=False)        # transient: fixing the key rebuilds the engine
            logger.warning("%s rejected the API key — pausing until fixed", self.display_name)
            return False
        except Exception:
            logger.exception("video backfill %s fetch failed for %s", self.service, item.get("title"))
            self.stats["errors"] += 1
            self.record_error(item)
            return True
        self._limit_delay = 0
        self.note = None
        if data:
            self.record_ok(item, data)
            self.stats["matched"] += 1
            # per-VIDEO extras (RYD/SponsorBlock/DeArrow) drain a whole channel
            # catalog at one line every second or two — that's log flood, not
            # signal. Movie/show enrichments stay INFO (rare + meaningful).
            _log = logger.debug if item.get("kind") == "video" else logger.info
            _log("Enriched %s '%s' via %s", item.get("kind"), item.get("title"), self.display_name)
        else:
            self.record_empty(item)
            self.stats["not_found"] += 1
        return True

    # ── status (same shape the music/video enrichment API returns) ────────────
    def get_stats(self) -> dict:
        breakdown = self.breakdown()
        pending = sum(b["pending"] + b.get("errors", 0)
                      for b in breakdown.values() if not b.get("coverage_only"))
        cooling = self._cooldown_until > time.monotonic()
        running = self.running and not self.paused and self.enabled and not cooling
        idle = running and pending == 0 and self.current_item is None
        progress = {}
        for kind, b in breakdown.items():
            total = b["matched"] + b["not_found"] + b.get("errors", 0) + b["pending"]
            done = b["matched"] + b["not_found"]
            progress[kind] = {"matched": b["matched"], "total": total,
                              "percent": round(done / total * 100) if total else 0}
        return {
            "enabled": self.enabled,
            "needs_key": self.requires_key,   # key-gated → "Not configured"; keyless → "Disabled"
            "running": running,
            "paused": self.paused or cooling,
            "idle": idle,
            "current_item": self.current_item,
            "note": self.note,
            "cooldown": cooling,
            "stats": {**self.stats, "pending": pending},
            "progress": progress,
            "breakdown": breakdown,
        }


# ── Return YouTube Dislike (no key) ───────────────────────────────────────────
class RydWorker(VideoBackfillWorker):
    URL = "https://returnyoutubedislikeapi.com/votes"

    def __init__(self, db):
        super().__init__(db, "ryd", "Return YouTube Dislike", interval=0.6)

    def _enabled(self):
        return str(self.db.get_setting("ryd_enabled") or "1") != "0"

    def test(self):
        try:
            j = _http_get_json(self.URL, {"videoId": "dQw4w9WgXcQ"})
            return (j is not None, "Return YouTube Dislike reachable" if j else "No response")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.youtube_enrich_next("ryd_status")

    def fetch(self, item):
        j = _http_get_json(self.URL, {"videoId": item["youtube_id"]})
        if not isinstance(j, dict) or j.get("dislikes") is None:
            return None
        return {"likes": j.get("likes"), "dislikes": j.get("dislikes")}

    def record_ok(self, item, data):
        self.db.apply_youtube_votes(item["youtube_id"], data.get("likes"), data.get("dislikes"), "ok")

    def record_empty(self, item):
        self.db.apply_youtube_votes(item["youtube_id"], None, None, "not_found")

    def record_error(self, item):
        self.db.apply_youtube_votes(item["youtube_id"], None, None, "error")

    def breakdown(self):
        return self.db.youtube_enrich_breakdown("ryd_status")


# ── SponsorBlock (no key) ─────────────────────────────────────────────────────
_SB_CATS = ["sponsor", "selfpromo", "interaction", "intro", "outro",
            "preview", "music_offtopic", "filler", "poi_highlight"]


class SponsorBlockWorker(VideoBackfillWorker):
    URL = "https://sponsor.ajay.app/api/skipSegments"

    def __init__(self, db):
        super().__init__(db, "sponsorblock", "SponsorBlock", interval=0.6)

    def _enabled(self):
        return str(self.db.get_setting("sponsorblock_enabled") or "1") != "0"

    def test(self):
        try:
            _http_get_json(self.URL, {"videoID": "dQw4w9WgXcQ", "categories": json.dumps(_SB_CATS)})
            return (True, "SponsorBlock reachable")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.youtube_enrich_next("sb_status")

    def fetch(self, item):
        data = _http_get_json(self.URL, {"videoID": item["youtube_id"],
                                         "categories": json.dumps(_SB_CATS)})
        if not isinstance(data, list) or not data:
            return None
        segs = []
        for s in data:
            seg = s.get("segment") or []
            if len(seg) != 2 or not s.get("UUID") or not s.get("category"):
                continue
            segs.append({"category": s.get("category"), "start_sec": seg[0], "end_sec": seg[1],
                         "votes": s.get("votes"), "uuid": s.get("UUID")})
        return segs or None

    def record_ok(self, item, data):
        self.db.apply_youtube_segments(item["youtube_id"], data, "ok")

    def record_empty(self, item):
        self.db.apply_youtube_segments(item["youtube_id"], None, "not_found")

    def record_error(self, item):
        self.db.apply_youtube_segments(item["youtube_id"], None, "error")

    def breakdown(self):
        return self.db.youtube_enrich_breakdown("sb_status")


# ── fanart.tv (free key) ──────────────────────────────────────────────────────
def _fa_first(j, *keys):
    """First artwork URL from the first present key, preferring English / textless
    (lang '') and most-liked."""
    for k in keys:
        arr = j.get(k) or []
        if not isinstance(arr, list) or not arr:
            continue
        best = sorted(arr, key=lambda a: (a.get("lang") not in ("en", ""),
                                          -int(a.get("likes") or 0)))
        url = best[0].get("url") if best else None
        if url:
            return url
    return None


class FanartWorker(VideoBackfillWorker):
    BASE = "https://webservice.fanart.tv/v3"
    requires_key = True

    def __init__(self, db):
        super().__init__(db, "fanart", "fanart.tv", interval=1.0)

    def _key(self):
        return (self.db.get_setting("fanart_api_key") or "").strip()

    def _enabled(self):
        return bool(self._key())

    def test(self):
        key = self._key()
        if not key:
            return (False, "No fanart.tv API key")
        try:
            j = _http_get_json(self.BASE + "/movies/550", {"api_key": key})
            return (j is not None, "fanart.tv key OK" if j else "No artwork returned")
        except _Unauthorized:
            return (False, "fanart.tv rejected the API key")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.backfill_next("fanart")

    def fetch(self, item):
        key = self._key()
        if not key:
            return None
        if item["kind"] == "movie":
            ident = item.get("tmdb_id") or item.get("imdb_id")
            if not ident:
                return None
            j = _http_get_json(self.BASE + "/movies/" + str(ident), {"api_key": key})
            if not isinstance(j, dict):
                return None
            out = {"logo_url": _fa_first(j, "hdmovielogo", "clearlogo"),
                   "clearart_url": _fa_first(j, "hdmovieclearart", "movieart"),
                   "banner_url": _fa_first(j, "moviebanner"),
                   "backdrop_url": _fa_first(j, "moviebackground"),
                   "poster_url": _fa_first(j, "movieposter")}
        else:
            ident = item.get("tvdb_id")
            if not ident:
                return None
            j = _http_get_json(self.BASE + "/tv/" + str(ident), {"api_key": key})
            if not isinstance(j, dict):
                return None
            out = {"logo_url": _fa_first(j, "hdtvlogo", "clearlogo"),
                   "clearart_url": _fa_first(j, "hdclearart", "clearart"),
                   "banner_url": _fa_first(j, "tvbanner"),
                   "backdrop_url": _fa_first(j, "showbackground"),
                   "poster_url": _fa_first(j, "tvposter")}
        out = {k: v for k, v in out.items() if v}
        return out or None

    def record_ok(self, item, data):
        self.db.backfill_mark("fanart", item["kind"], item["id"], "ok", columns=data)

    def record_empty(self, item):
        self.db.backfill_mark("fanart", item["kind"], item["id"], "not_found")

    def record_error(self, item):
        self.db.backfill_mark("fanart", item["kind"], item["id"], "error")

    def breakdown(self):
        return self.db.backfill_breakdown("fanart")


# ── OpenSubtitles (free key) — subtitle-language availability ─────────────────
class OpenSubtitlesWorker(VideoBackfillWorker):
    BASE = "https://api.opensubtitles.com/api/v1"
    requires_key = True

    def __init__(self, db):
        super().__init__(db, "opensubtitles", "OpenSubtitles", interval=1.5)

    def _key(self):
        return (self.db.get_setting("opensubtitles_api_key") or "").strip()

    def _enabled(self):
        return bool(self._key())

    def _headers(self):
        return {"Api-Key": self._key(), "Accept": "application/json",
                "User-Agent": "SoulSync v1.0"}

    def test(self):
        if not self._key():
            return (False, "No OpenSubtitles API key")
        try:
            j = _http_get_json(self.BASE + "/subtitles", {"tmdb_id": 550, "languages": "en"},
                               headers=self._headers())
            return (j is not None, "OpenSubtitles key OK" if j else "No response")
        except _Unauthorized:
            return (False, "OpenSubtitles rejected the API key")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.backfill_next("opensubtitles")

    def fetch(self, item):
        if not self._key():
            return None
        params = {}
        imdb = str(item.get("imdb_id") or "").lower()
        if imdb.startswith("tt"):
            imdb = imdb[2:]
        if imdb:
            params["imdb_id"] = imdb
        elif item.get("tmdb_id"):
            params["tmdb_id"] = item["tmdb_id"]
        else:
            return None
        j = _http_get_json(self.BASE + "/subtitles", params, headers=self._headers())
        if not isinstance(j, dict):
            return None
        langs = set()
        for row in (j.get("data") or []):
            lng = ((row.get("attributes") or {}).get("language") or "").lower()
            if lng:
                langs.add(lng)
        if not langs:
            return None
        return {"subtitle_langs": json.dumps(sorted(langs))}

    def record_ok(self, item, data):
        self.db.backfill_mark("opensubtitles", item["kind"], item["id"], "ok", columns=data)

    def record_empty(self, item):
        self.db.backfill_mark("opensubtitles", item["kind"], item["id"], "not_found")

    def record_error(self, item):
        self.db.backfill_mark("opensubtitles", item["kind"], item["id"], "error")

    def breakdown(self):
        return self.db.backfill_breakdown("opensubtitles")


# ── Trakt (free API key) — community audience rating, vote count, list count ──
class TraktWorker(VideoBackfillWorker):
    BASE = "https://api.trakt.tv"
    requires_key = True

    def __init__(self, db):
        super().__init__(db, "trakt", "Trakt", interval=1.0)

    def _key(self):
        return (self.db.get_setting("trakt_api_key") or "").strip()

    def _enabled(self):
        return bool(self._key())

    def _headers(self):
        return {"trakt-api-key": self._key(), "trakt-api-version": "2",
                "Content-Type": "application/json"}

    def test(self):
        if not self._key():
            return (False, "No Trakt API key")
        try:
            j = _http_get_json(self.BASE + "/shows/trending", {"limit": 1}, headers=self._headers())
            return (j is not None, "Trakt key OK" if j is not None else "No response")
        except _Unauthorized:
            return (False, "Trakt rejected the API key (check the Client ID)")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.backfill_next("trakt")

    def fetch(self, item):
        # Trakt accepts an IMDb id directly as the {id} slug; ?extended=full carries
        # the community rating + vote count on the summary.
        if not self._key():
            return None
        imdb = str(item.get("imdb_id") or "").strip()
        if not imdb.lower().startswith("tt"):
            return None
        typ = "movies" if item["kind"] == "movie" else "shows"
        j = _http_get_json(self.BASE + "/" + typ + "/" + imdb, {"extended": "full"},
                           headers=self._headers())
        if not isinstance(j, dict):
            return None
        out = {}
        rating = j.get("rating")
        if isinstance(rating, (int, float)) and rating > 0:
            out["trakt_rating"] = round(float(rating), 1)
        votes = j.get("votes")
        if isinstance(votes, int) and votes > 0:
            out["trakt_votes"] = votes
        if out:
            lists = self._lists(typ, j, imdb)
            if lists is not None:
                out["trakt_lists"] = lists
        return out or None

    def _lists(self, typ, summary, imdb):
        """how many Trakt user lists hold the title, from its stats. a second
        call only once the summary found it; a failure here keeps the rating
        (a rate limit or a rejected key still backs the worker off)."""
        ids = summary.get("ids") if isinstance(summary.get("ids"), dict) else {}
        slug = ids.get("trakt") or imdb
        try:
            j = _http_get_json(self.BASE + "/" + typ + "/" + str(slug) + "/stats",
                               headers=self._headers())
        except (_RateLimited, _Unauthorized):
            raise
        except Exception:
            logger.debug("Trakt stats failed for %s", imdb, exc_info=True)
            return None
        lists = j.get("lists") if isinstance(j, dict) else None
        return lists if isinstance(lists, int) and lists >= 0 else None

    def record_ok(self, item, data):
        self.db.backfill_mark("trakt", item["kind"], item["id"], "ok", columns=data)

    def record_empty(self, item):
        self.db.backfill_mark("trakt", item["kind"], item["id"], "not_found")

    def record_error(self, item):
        self.db.backfill_mark("trakt", item["kind"], item["id"], "error")

    def breakdown(self):
        return self.db.backfill_breakdown("trakt")


# ── TVmaze (no key) — TV community rating ─────────────────────────────────────
class TVmazeWorker(VideoBackfillWorker):
    BASE = "https://api.tvmaze.com"

    def __init__(self, db):
        super().__init__(db, "tvmaze", "TVmaze", interval=0.8)

    def _enabled(self):
        # Free, keyless — on by default; user can switch it off in settings.
        return str(self.db.get_setting("tvmaze_enabled") or "1") != "0"

    def test(self):
        try:
            j = _http_get_json(self.BASE + "/lookup/shows", {"imdb": "tt0903747"})  # Breaking Bad
            return (j is not None, "TVmaze reachable" if j is not None else "No response")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.backfill_next("tvmaze")

    def fetch(self, item):
        imdb = str(item.get("imdb_id") or "").strip()
        tvdb = item.get("tvdb_id")
        if imdb.lower().startswith("tt"):
            params = {"imdb": imdb}
        elif tvdb:
            params = {"thetvdb": tvdb}
        else:
            return None
        j = _http_get_json(self.BASE + "/lookup/shows", params)
        if not isinstance(j, dict):
            return None
        rating = (j.get("rating") or {}).get("average")
        if isinstance(rating, (int, float)) and rating > 0:
            return {"tvmaze_rating": round(float(rating), 1)}
        return None

    def record_ok(self, item, data):
        self.db.backfill_mark("tvmaze", item["kind"], item["id"], "ok", columns=data)

    def record_empty(self, item):
        self.db.backfill_mark("tvmaze", item["kind"], item["id"], "not_found")

    def record_error(self, item):
        self.db.backfill_mark("tvmaze", item["kind"], item["id"], "error")

    def breakdown(self):
        return self.db.backfill_breakdown("tvmaze")


# ── AniList (no key, GraphQL) — the anime layer ───────────────────────────────
class AniListWorker(VideoBackfillWorker):
    """Links every anime in the library to AniList and keeps what TMDB/TVDB
    don't have: romaji/english titles and synonyms (release search), score,
    studio, airing countdown, per-season entries (core/video/anime_map,
    core/video/anilist).

    By id first: the anime id map says which shows and movies are anime and
    which AniList entry each season is, so nothing that isn't anime is ever
    touched. A show the map doesn't know that's tagged Animation still gets
    the strict exact-title search. AniList allows 30 requests a minute right
    now: one batched request per title, one every 2.5s.
    """
    BASE = "https://graphql.anilist.co"
    # releasing shows come back for the next episode's countdown
    AIRING_REFRESH_DAYS = 3

    def __init__(self, db):
        super().__init__(db, "anilist", "AniList", interval=2.5)
        self._map_checked = 0.0

    def _enabled(self):
        return str(self.db.get_setting("anilist_enabled") or "0") == "1"

    def test(self):
        from core.video import anilist
        try:
            ok = bool(anilist.by_ids(_http_post_json, [1]))
            return (ok, "AniList reachable" if ok else "No response")
        except Exception as e:
            return (False, str(e))

    def _ensure_map(self):
        # the id map, at most once a day checked (it refreshes itself weekly)
        now = time.monotonic()
        if now - self._map_checked < 86400 and self._map_checked:
            return
        self._map_checked = now
        from core.video import anime_map
        anime_map.refresh(self.db)

    def next_item(self):
        self._ensure_map()
        return self.db.backfill_next("anilist") or self.db.anime_airing_due(self.AIRING_REFRESH_DAYS)

    def fetch(self, item):
        from core.video import anilist
        entries = self.db.anime_map_entries(item["kind"], tmdb_id=item.get("tmdb_id"),
                                            tvdb_id=item.get("tvdb_id"), imdb_id=item.get("imdb_id"))
        if entries:
            facts = anilist.by_ids(_http_post_json, [e["anilist_id"] for e in entries])
            rows = []
            for e in entries:
                f = facts.get(e["anilist_id"])
                if f:
                    rows.append({**e, **f})
            return {"rows": rows, "by": "id"} if rows else None
        # the map doesn't know it: the queue only serves an unmapped show
        # when it's animated, for the strict title search. movies are by id only
        if item["kind"] != "show":
            return None
        row = anilist.by_title(_http_post_json, item.get("title"), item.get("year"))
        if not row:
            return None
        return {"rows": [{**row, "tvdb_season": None, "tvdb_offset": 0,
                          "tmdb_season": None, "tmdb_offset": 0}], "by": "title"}

    def record_ok(self, item, data):
        self.db.save_anime_entries(item["kind"], item["id"], data["rows"])
        main = self.db.anime_main_entry(item["kind"], item["id"])
        cols = {"anilist_score": (main or {}).get("score")}
        self.db.backfill_mark("anilist", item["kind"], item["id"], "ok", columns=cols)
        if item["kind"] == "show":
            # a season TMDB lumped gets split by these entries on the next sync
            self.db.requeue_lumped_anime(item["id"])

    def record_empty(self, item):
        self.db.backfill_mark("anilist", item["kind"], item["id"], "not_found")
        self.db.anime_touch_synced(item["kind"], item["id"])

    def record_error(self, item):
        self.db.backfill_mark("anilist", item["kind"], item["id"], "error")
        self.db.anime_touch_synced(item["kind"], item["id"])

    def breakdown(self):
        return self.db.backfill_breakdown("anilist")


# ── DeArrow (no key) — crowd-sourced better titles for YouTube videos ─────────
class DeArrowWorker(VideoBackfillWorker):
    URL = "https://sponsor.ajay.app/api/branding"

    def __init__(self, db):
        super().__init__(db, "dearrow", "DeArrow", interval=0.6)

    def _enabled(self):
        return str(self.db.get_setting("dearrow_enabled") or "1") != "0"

    def test(self):
        try:
            j = _http_get_json(self.URL, {"videoID": "dQw4w9WgXcQ"})
            return (j is not None, "DeArrow reachable" if j is not None else "No response")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.youtube_enrich_next("dearrow_status")

    def fetch(self, item):
        j = _http_get_json(self.URL, {"videoID": item["youtube_id"]})
        if not isinstance(j, dict):
            return None
        # DeArrow returns crowd titles in preference order; take the first that
        # isn't the YouTube original.
        for t in (j.get("titles") or []):
            if isinstance(t, dict) and not t.get("original"):
                title = (t.get("title") or "").strip()
                if title:
                    return {"title": title}
        return None

    def record_ok(self, item, data):
        self.db.apply_youtube_dearrow(item["youtube_id"], data.get("title"), "ok")

    def record_empty(self, item):
        self.db.apply_youtube_dearrow(item["youtube_id"], None, "not_found")

    def record_error(self, item):
        self.db.apply_youtube_dearrow(item["youtube_id"], None, "error")

    def breakdown(self):
        return self.db.youtube_enrich_breakdown("dearrow_status")


# ── Wikidata (no key) — the title's official website ──────────────────────────
class WikidataWorker(VideoBackfillWorker):
    API = "https://www.wikidata.org/w/api.php"

    def __init__(self, db):
        super().__init__(db, "wikidata", "Wikidata", interval=1.0)
        self._pending_entity = None

    def _enabled(self):
        return str(self.db.get_setting("wikidata_enabled") or "1") != "0"

    def _entity_for_imdb(self, imdb):
        s = _http_get_json(self.API, {"action": "query", "list": "search",
                                      "srsearch": "haswbstatement:P345=" + imdb,
                                      "srlimit": 1, "format": "json"})
        hits = (((s or {}).get("query") or {}).get("search") or [])
        return hits[0].get("title") if hits else None

    def test(self):
        try:
            ok = self._entity_for_imdb("tt0137523") is not None  # Fight Club
            return (ok, "Wikidata reachable" if ok else "No response")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.backfill_next("wikidata")

    def fetch(self, item):
        imdb = str(item.get("imdb_id") or "").strip()
        if not imdb.lower().startswith("tt"):
            return None
        pending, self._pending_entity = self._pending_entity, None
        qid = pending[1] if pending and pending[0] == imdb else self._entity_for_imdb(imdb)
        if not qid:
            return None
        try:
            e = _http_get_json(self.API, {"action": "wbgetentities", "ids": qid,
                                          "props": "claims", "format": "json"})
        except _RateLimited:
            # Retry step two directly. A fresh search can use up the
            # first available request after every cooldown.
            self._pending_entity = (imdb, qid)
            raise
        claims = (((e or {}).get("entities") or {}).get(qid) or {}).get("claims") or {}
        for c in (claims.get("P856") or []):   # P856 = official website
            url = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(url, str) and url.startswith("http"):
                return {"wikidata_url": url}
        return None

    def record_ok(self, item, data):
        self.db.backfill_mark("wikidata", item["kind"], item["id"], "ok", columns=data)

    def record_empty(self, item):
        self.db.backfill_mark("wikidata", item["kind"], item["id"], "not_found")

    def record_error(self, item):
        self.db.backfill_mark("wikidata", item["kind"], item["id"], "error")

    def breakdown(self):
        return self.db.backfill_breakdown("wikidata")


class TmdbStreamingWorker(VideoBackfillWorker):
    """TMDB 'watch providers' → the primary streaming service a title is on, for
    the Streaming overlay badge (and its logo pack via the resolver), plus how
    many services carry it in the region (``streaming_count``): one service and
    six are not the same answer to 'can we get this back if it goes'."""
    BASE = "https://api.themoviedb.org/3"
    requires_key = True

    def __init__(self, db):
        super().__init__(db, "streaming", "Streaming", interval=1.0)

    def _key(self):
        return (self.db.get_setting("tmdb_api_key") or "").strip()

    def _region(self):
        return ((self.db.get_setting("streaming_region") or "US").strip().upper() or "US")

    def _enabled(self):
        return bool(self._key())

    def test(self):
        if not self._key():
            return (False, "No TMDB API key")
        try:
            j = _http_get_json(self.BASE + "/movie/550/watch/providers", {"api_key": self._key()})
            return (j is not None, "TMDB key OK" if j is not None else "No response")
        except _Unauthorized:
            return (False, "TMDB rejected the API key")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.backfill_next("streaming")

    def fetch(self, item):
        key = self._key()
        tmdb = item.get("tmdb_id")
        if not key or not tmdb:
            return None
        path = "/movie/" if item["kind"] == "movie" else "/tv/"
        j = _http_get_json(self.BASE + path + str(tmdb) + "/watch/providers", {"api_key": key})
        if not isinstance(j, dict):
            return None
        region = (j.get("results") or {}).get(self._region()) or {}
        flat = region.get("flatrate") or []
        if not flat:
            return None
        # the primary provider for the region, by TMDB's display priority
        best = sorted(flat, key=lambda p: p.get("display_priority", 999))[0]
        name = (best or {}).get("provider_name")
        if not name:
            return None
        # distinct services, not rows: TMDB can list a provider more than once
        count = len({p.get("provider_id") or p.get("provider_name") for p in flat if isinstance(p, dict)})
        return {"streaming": name, "streaming_count": count}

    def record_ok(self, item, data):
        self.db.backfill_mark("streaming", item["kind"], item["id"], "ok", columns=data)

    def record_empty(self, item):
        self.db.backfill_mark("streaming", item["kind"], item["id"], "not_found")

    def record_error(self, item):
        self.db.backfill_mark("streaming", item["kind"], item["id"], "error")

    def breakdown(self):
        return self.db.backfill_breakdown("streaming")


class TmdbStingerWorker(VideoBackfillWorker):
    """TMDB keywords → whether a title has an after/during-credits scene, for the
    Mediastinger overlay badge. Records 1 when present; absent → not_found (NULL)."""
    BASE = "https://api.themoviedb.org/3"
    requires_key = True

    def __init__(self, db):
        super().__init__(db, "mediastinger", "Mediastinger", interval=1.0)

    def _key(self):
        return (self.db.get_setting("tmdb_api_key") or "").strip()

    def _enabled(self):
        return bool(self._key())

    def test(self):
        if not self._key():
            return (False, "No TMDB API key")
        try:
            j = _http_get_json(self.BASE + "/movie/550/keywords", {"api_key": self._key()})
            return (j is not None, "TMDB key OK" if j is not None else "No response")
        except _Unauthorized:
            return (False, "TMDB rejected the API key")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.backfill_next("mediastinger")

    def fetch(self, item):
        key = self._key()
        tmdb = item.get("tmdb_id")
        if not key or not tmdb:
            return None
        path = "/movie/" if item["kind"] == "movie" else "/tv/"
        j = _http_get_json(self.BASE + path + str(tmdb) + "/keywords", {"api_key": key})
        if not isinstance(j, dict):
            return None
        # movies -> 'keywords', TV -> 'results'
        kws = j.get("keywords") or j.get("results") or []
        has = any("stinger" in str((k or {}).get("name") or "").lower() for k in kws)
        return {"mediastinger": 1} if has else None   # None → not_found (no stinger)

    def record_ok(self, item, data):
        self.db.backfill_mark("mediastinger", item["kind"], item["id"], "ok", columns=data)

    def record_empty(self, item):
        self.db.backfill_mark("mediastinger", item["kind"], item["id"], "not_found")

    def record_error(self, item):
        self.db.backfill_mark("mediastinger", item["kind"], item["id"], "error")

    def breakdown(self):
        return self.db.backfill_breakdown("mediastinger")


class OmdbAwardsWorker(VideoBackfillWorker):
    """OMDb 'Awards' string → an award flag ('oscar' for an Oscar win, else
    'winner' for any win) for the Awards overlay badge. Keyed by imdb id."""
    BASE = "https://www.omdbapi.com/"
    requires_key = True

    def __init__(self, db):
        super().__init__(db, "awards", "Awards", interval=1.0)

    def _key(self):
        return (self.db.get_setting("omdb_api_key") or "").strip()

    def _enabled(self):
        return bool(self._key())

    def test(self):
        if not self._key():
            return (False, "No OMDb API key")
        try:
            j = _http_get_json(self.BASE, {"i": "tt0111161", "apikey": self._key()})
            ok = isinstance(j, dict) and j.get("Response") == "True"
            return (ok, "OMDb key OK" if ok else (str((j or {}).get("Error")) or "No response"))
        except _Unauthorized:
            return (False, "OMDb rejected the API key")
        except Exception as e:
            return (False, str(e))

    def next_item(self):
        return self.db.backfill_next("awards")

    def fetch(self, item):
        key = self._key()
        imdb = str(item.get("imdb_id") or "").strip()
        if not key or not imdb.lower().startswith("tt"):
            return None
        j = _http_get_json(self.BASE, {"i": imdb, "apikey": key})
        if not isinstance(j, dict) or j.get("Response") != "True":
            return None
        aw = str(j.get("Awards") or "").strip().lower()
        if not aw or aw == "n/a":
            return None
        import re
        if re.search(r"won\s+\d+\s+oscar", aw):
            return {"awards": "oscar"}
        if "won" in aw or "wins" in aw:
            return {"awards": "winner"}
        return None   # only nominations → not a "winner" badge

    def record_ok(self, item, data):
        self.db.backfill_mark("awards", item["kind"], item["id"], "ok", columns=data)

    def record_empty(self, item):
        self.db.backfill_mark("awards", item["kind"], item["id"], "not_found")

    def record_error(self, item):
        self.db.backfill_mark("awards", item["kind"], item["id"], "error")

    def breakdown(self):
        return self.db.backfill_breakdown("awards")


def build_backfill_workers(db) -> dict:
    """All backfill workers, keyed by service id, for the engine registry."""
    return {w.service: w for w in (
        RydWorker(db), SponsorBlockWorker(db), FanartWorker(db), OpenSubtitlesWorker(db),
        TraktWorker(db), TVmazeWorker(db), AniListWorker(db), DeArrowWorker(db),
        WikidataWorker(db), TmdbStreamingWorker(db), TmdbStingerWorker(db), OmdbAwardsWorker(db),
    )}
