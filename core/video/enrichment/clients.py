"""TMDB / TVDB match clients for the video enrichment workers.

Thin adapters: ``.enabled`` (an API key is configured) and ``.match(kind, title,
year) -> {"id", "metadata"} | None``. These talk to real TMDB/TVDB APIs and are
validated against the live services; the worker LOGIC is unit-tested with a fake
client. Keys come from video_settings.
"""

from __future__ import annotations

import re

from utils.logging_config import get_logger

logger = get_logger("video_enrichment.clients")


def _int(val):
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


_IMDB_ID = re.compile(r"^tt\d{7,}$")


def imdb_id_or_none(val):
    """an IMDb id ('tt' and 7+ digits) or None: what a provider lists is only
    stored when it looks like one."""
    text = str(val or "").strip()
    return text if _IMDB_ID.match(text) else None


def tmdb_certification(kind, dr, region="US"):
    """the title's certification out of a tmdb detail response, or None.

    movies carry it under release_dates (per country, per release type),
    shows under content_ratings. the viewer's region first, then US, since
    the kids caps are written in us terms.
    """
    order = [c for c in dict.fromkeys([(region or "US").upper(), "US"]) if c]
    if kind == "show":
        rows = {str(x.get("iso_3166_1") or "").upper(): (x.get("rating") or "").strip()
                for x in ((dr.get("content_ratings") or {}).get("results") or [])}
        for c in order:
            if rows.get(c):
                return rows[c]
        return None
    by_country = {}
    for x in ((dr.get("release_dates") or {}).get("results") or []):
        certs = [(d.get("certification") or "").strip() for d in (x.get("release_dates") or [])]
        certs = [c for c in certs if c]
        if certs:
            by_country[str(x.get("iso_3166_1") or "").upper()] = certs[0]
    for c in order:
        if by_country.get(c):
            return by_country[c]
    return None


def _regional_titles(kind, d, alt_rows, tr):
    """{"FR": ["Dragons"], ...}: each country's names for a title, its own
    translation first.

    #2401: a french film has no french alternative title (its original one
    already is) and tmdb leaves the french translation's title empty, so
    "Les Tontons flingueurs" was never france's name and its working title
    "Le terminus des prétentieux" was shown instead. an empty translation in
    the original language is the original title, a country the title comes
    from knows it by the original, and a working title is never a name"""
    original = str(d.get("original_title" if kind == "movie" else "original_name") or "").strip()
    lang = str(d.get("original_language") or "").strip().lower()
    out = {}

    def add(country, title):
        country = str(country or "").strip().upper()
        t = str(title or "").strip()
        if len(country) != 2 or not t:
            return
        names = out.setdefault(country, [])
        if t.lower() not in {n.lower() for n in names} and len(names) < 4:
            names.append(t)

    for row in ((tr or {}).get("translations") or []):
        data = (row or {}).get("data") if isinstance(row, dict) else None
        if not isinstance(data, dict):
            continue
        t = str(data.get("title" if kind == "movie" else "name") or "").strip()
        if not t and lang and str(row.get("iso_639_1") or "").strip().lower() == lang:
            t = original
        add(row.get("iso_3166_1"), t)
    origin = d.get("origin_country") if isinstance(d.get("origin_country"), list) else []
    if not origin:
        origin = [c.get("iso_3166_1") for c in (d.get("production_countries") or [])
                  if isinstance(c, dict)][:1]
    for country in origin:
        add(country, original)
    for a in (alt_rows or []):
        if isinstance(a, dict) and "working" not in str(a.get("type") or "").lower():
            add(a.get("iso_3166_1"), a.get("title"))
    return {c: names for c, names in out.items() if names}


def parse_title_identity(kind, d):
    """{name, original_name, year, aliases, translations} out of a tmdb
    movie/tv detail response fetched with alternative_titles and translations
    appended. {} for an empty one."""
    d = d if isinstance(d, dict) else {}
    if not d.get("id"):
        return {}
    if kind == "movie":
        name, original, date = d.get("title"), d.get("original_title"), d.get("release_date")
        rows = (d.get("alternative_titles") or {}).get("titles")
    else:
        name, original, date = d.get("name"), d.get("original_name"), d.get("first_air_date")
        rows = (d.get("alternative_titles") or {}).get("results")
    seen, aliases = set(), []
    for a in (rows or []):
        t = str((a or {}).get("title") or "").strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            aliases.append(t)
    year = str(date or "")[:4]
    # the title in every language TMDB has (#2234). alternative_titles is
    # TMDB's list of OTHER names; a film's own french or german title lives in
    # its translations, so "Rocco et ses frères" was never an accepted name
    # and every french release of Rocco and His Brothers was a wrong title
    aliases = aliases[:60]
    known = {str(t or "").strip().lower() for t in (name, original, *aliases)}
    translations = []
    tr = d.get("translations") if isinstance(d.get("translations"), dict) else {}
    for row in (tr.get("translations") or []):
        data = (row or {}).get("data") if isinstance(row, dict) else None
        if not isinstance(data, dict):
            continue
        t = str(data.get("title" if kind == "movie" else "name") or "").strip()
        if t and t.lower() not in known:
            known.add(t.lower())
            translations.append(t)
    out = {"name": str(name or "").strip() or None,
           "original_name": str(original or "").strip() or None,
           "year": int(year) if year.isdigit() else None,
           "aliases": aliases}
    # only when there are any, so a response without them reads as before
    if translations:
        out["translations"] = translations[:80]
    # the title each country knows it by (#2367): How to Train Your Dragon is
    # "Dragons" in france. the country's own translation first, then its
    # alternative titles. searches can ask under the ones you pick
    regional = _regional_titles(kind, d, rows, tr)
    if regional:
        out["regional"] = regional
    # genres and keywords, for the library rules (#2029): only when tmdb sent
    # them, so a response without them reads exactly as before
    genres = [str(g.get("name")).strip() for g in (d.get("genres") or [])
              if isinstance(g, dict) and g.get("name")]
    kw = d.get("keywords") if isinstance(d.get("keywords"), dict) else {}
    keywords = [str(k.get("name")).strip() for k in (kw.get("keywords") or kw.get("results") or [])
                if isinstance(k, dict) and k.get("name")]
    # the ids the indexers search by, for a title that isn't in the library
    # (#2224): a movie's imdb id is on its detail, a show's in external_ids
    ext = d.get("external_ids") if isinstance(d.get("external_ids"), dict) else {}
    imdb = imdb_id_or_none(d.get("imdb_id") or ext.get("imdb_id"))
    if imdb:
        out["imdb_id"] = imdb
    if kind != "movie" and ext.get("tvdb_id"):
        out["tvdb_id"] = ext["tvdb_id"]
    if genres:
        out["genres"] = genres
    if keywords:
        out["keywords"] = keywords[:60]
    return out


def pick_clean_backdrop(backdrops):
    """the file_path of the best backdrop with no language (no words in it):
    best rated, then most voted, then widest. None when there's none"""
    clean = [b for b in backdrops or []
             if not b.get("iso_639_1") and b.get("file_path")
             and (b.get("width") or 0) >= 1280 and (b.get("aspect_ratio") or 1.78) >= 1.6]
    if not clean:
        return None
    clean.sort(key=lambda b: (-(b.get("vote_average") or 0), -(b.get("vote_count") or 0),
                              -(b.get("width") or 0)))
    return clean[0]["file_path"]


class TMDBClient:
    BASE = "https://api.themoviedb.org/3"
    IMG = "https://image.tmdb.org/t/p/original"

    def __init__(self, api_key):
        self.api_key = api_key or None

    @property
    def enabled(self):
        return bool(self.api_key)

    def test(self):
        if not self.api_key:
            return False, "No TMDB API key set"
        import requests
        try:
            r = requests.get(self.BASE + "/configuration", params={"api_key": self.api_key}, timeout=12)
            if r.status_code == 200:
                return True, "TMDB connection OK"
            if r.status_code == 401:
                return False, "Invalid TMDB API key"
            return False, "TMDB returned HTTP " + str(r.status_code)
        except Exception:
            logger.exception("TMDB test failed")
            return False, "Could not reach TMDB"

    def match(self, kind, title, year, known_id=None, imdb_id=None, tvdb_id=None, _followed=False):
        """{"id", "metadata"} for a library title, or None when TMDB can't
        say which title it is.

        by the TMDB id the server gave first, then by the imdb/tvdb id the row
        has (/find), and only then by name. a name search only takes the one
        result that is the same name within a year of ``year``: never the
        most popular hit ("The Super" is not The Super Mario Galaxy Movie)."""
        if not self.api_key:
            return None
        import requests
        tmdb_id = _int(known_id)
        meta = {}
        by_name = False
        other_show = None
        if tmdb_id is None:
            tmdb_id = self.find_by_ids(kind, imdb_id, tvdb_id)
        if tmdb_id is None:
            by_name = True
            if not title:
                return None
            tmdb_id, overview = self.search_pick(kind, title, year)
            if tmdb_id is None:
                return None
            meta["overview"] = overview
        # A failed details CALL (429 rate-limit, 5xx, timeout) must PROPAGATE so the
        # backfill records an error and retries — not get swallowed into empty
        # metadata that then gets marked details_synced=1 forever (the bug that left
        # ~29% of shows with no status/network). A 404 = TMDB genuinely has nothing,
        # so keep what we have and let it settle.
        detail_path = "/movie/" if kind == "movie" else "/tv/"
        _resp = requests.get(self.BASE + detail_path + str(tmdb_id),
                             params={"api_key": self.api_key,
                                     "append_to_response": "external_ids,credits,images",
                                     "include_image_language": "en,null"},
                             timeout=15)
        if getattr(_resp, "status_code", 200) == 404 and _int(known_id) == tmdb_id:
            # the id the row carries has no page on TMDB (retired or merged).
            # that is no match: answering it with empty metadata stamped the
            # row matched and up to date with no artwork (#2662). the row's
            # own imdb/tvdb id may name the title TMDB keeps now; it is only
            # offered, the person picks it in Fix match.
            alt = None
            try:
                alt = self.find_by_ids(kind, imdb_id, tvdb_id)
            except Exception:   # noqa: BLE001 - a suggestion, never a blocker
                logger.debug("find for a gone tmdb id %s failed", tmdb_id, exc_info=True)
            return {"id": None, "gone_id": tmdb_id,
                    "alt_id": alt if alt is not None and alt != tmdb_id else None}
        if _resp.status_code != 404:
            _resp.raise_for_status()
        try:
            dr = _resp.json() or {}
            meta["overview"] = dr.get("overview") or meta.get("overview")
            if dr.get("backdrop_path"):
                meta["backdrop_url"] = self.IMG + dr["backdrop_path"]
            ext = dr.get("external_ids") or {}
            meta["imdb_id"] = ext.get("imdb_id") or dr.get("imdb_id")
            # Everything TMDB offers (same call) — the worker backfills only the
            # gaps the server left.
            meta["tagline"] = dr.get("tagline")
            meta["status"] = dr.get("status")
            if dr.get("vote_average"):
                meta["rating"] = dr.get("vote_average")
            gs = [g.get("name") for g in (dr.get("genres") or []) if g.get("name")]
            if gs:
                meta["genres"] = gs
            if kind == "movie":
                meta["release_date"] = dr.get("release_date")
                meta["runtime_minutes"] = dr.get("runtime")
                # ALL production companies → studio collections match every company (link table);
                # keep the scalar `studio` = the first, for display.
                comps = [c.get("name") for c in (dr.get("production_companies") or []) if c.get("name")]
                if comps:
                    meta["studios"] = comps
                    meta["studio"] = comps[0]
                # Franchise/collection (belongs_to_collection is a standard movie-detail
                # field) — persisted so "complete your collections" gaps can diff it (#discover).
                bc = dr.get("belongs_to_collection")
                if bc and bc.get("id"):
                    meta["tmdb_collection_id"] = bc.get("id")
                    meta["tmdb_collection_name"] = bc.get("name")
            else:
                meta["first_air_date"] = dr.get("first_air_date")
                meta["last_air_date"] = dr.get("last_air_date")
                nets = [n.get("name") for n in (dr.get("networks") or []) if n.get("name")]
                if nets:
                    meta["networks"] = nets
                    meta["network"] = nets[0]
                ert = dr.get("episode_run_time") or []
                if ert:
                    meta["runtime_minutes"] = ert[0]
                meta["tvdb_id"] = _int(ext.get("tvdb_id"))
                # a TMDB show that links another TVDB series than the row's is
                # another show of the same name (the 1987 and 2012 TMNT, #2856):
                # its seasons, art and episodes would land on this one. the
                # row's tvdb id names the show unless the year says otherwise
                theirs = meta["tvdb_id"]
                ours = _int(tvdb_id)
                if ours and theirs and ours != theirs:
                    their_year = str(dr.get("first_air_date") or "")[:4]
                    year_says_wrong = _int(year) is not None and not _years_agree(year, their_year)
                    if by_name or year_says_wrong:
                        other_show = (theirs, ours)
                # The FULL season list (poster may be None) — drives both the
                # season-poster backfill and the episode cascade (so missing
                # episodes/seasons get represented, not just what's on the server).
                seasons = []
                for s in (dr.get("seasons") or []):
                    sn = s.get("season_number")
                    if sn is None:
                        continue
                    seasons.append({"season_number": sn,
                                    "episode_count": s.get("episode_count"),
                                    "poster_url": (self.IMG + s["poster_path"]) if s.get("poster_path") else None})
                if seasons:
                    meta["seasons"] = seasons
            self._add_credits(meta, dr.get("credits") or {}, dr.get("created_by") or [])
            logo = self._pick_logo((dr.get("images") or {}).get("logos") or [])
            if logo:
                meta["logo_url"] = self.LOGO + logo
        except Exception:
            logger.exception("TMDB details fetch failed for %s", title or tmdb_id)
        if other_show is not None:
            # outside the try: a failed lookup here must fail the match (the
            # worker retries), never fall through to the other show
            theirs, ours = other_show
            alt = None if _followed else self.find_by_ids(kind, None, ours)
            if alt is not None and alt != tmdb_id:
                logger.info("TMDB %s is TVDB %s, not the show's %s: following TVDB to TMDB %s",
                            tmdb_id, theirs, ours, alt)
                return self.match(kind, title, year, known_id=alt, imdb_id=imdb_id,
                                  tvdb_id=tvdb_id, _followed=True)
            logger.info("TMDB %s is TVDB %s, not the show's %s: no match for %s",
                        tmdb_id, theirs, ours, title)
            return None
        return {"id": tmdb_id, "metadata": {k: v for k, v in meta.items() if v}}

    def find_by_ids(self, kind, imdb_id=None, tvdb_id=None):
        """the TMDB id /find gives for the row's own imdb or tvdb id, or None.
        a failed call raises (the worker records an error and retries)."""
        import requests
        key = "movie_results" if kind == "movie" else "tv_results"
        tries = []
        if imdb_id_or_none(imdb_id):
            tries.append((str(imdb_id).strip(), "imdb_id"))
        if kind != "movie" and _int(tvdb_id) is not None:
            tries.append((str(_int(tvdb_id)), "tvdb_id"))
        for ext_id, source in tries:
            r = requests.get(self.BASE + "/find/" + ext_id,
                             params={"api_key": self.api_key, "external_source": source},
                             timeout=15)
            r.raise_for_status()
            hits = [h for h in ((r.json() or {}).get(key) or []) if _int(h.get("id")) is not None]
            if len(hits) == 1:
                return _int(hits[0]["id"])
        return None

    def search_pick(self, kind, title, year):
        """(tmdb id, overview) of the one search result that is this title, or
        (None, None). searched with the year first, then without it, so a
        film dated a year off still turns up; the pick is match_guard's."""
        import requests
        from core.video.enrichment.match_guard import pick_candidate, split_title_year
        base, title_year = split_title_year(title)
        year = _int(year) or title_year
        path = "/search/movie" if kind == "movie" else "/search/tv"
        year_param = "year" if kind == "movie" else "first_air_date_year"
        rounds = ([{year_param: year}] if year else []) + [{}]
        for extra in rounds:
            resp = requests.get(self.BASE + path,
                                params={"api_key": self.api_key, "query": base, **extra},
                                timeout=15)
            # A non-200 (429 rate-limit, 5xx, timeout-as-error) is a FAILED call,
            # not "no match": raise so the worker records 'error' (retried later)
            # instead of burning the item to 'not_found'.
            resp.raise_for_status()
            results = (resp.json() or {}).get("results") or []
            cands = []
            for it in results:
                date = it.get("release_date") if kind == "movie" else it.get("first_air_date")
                cands.append({"id": _int(it.get("id")),
                              "title": it.get("title") if kind == "movie" else it.get("name"),
                              "original_title": (it.get("original_title") if kind == "movie"
                                                 else it.get("original_name")),
                              "year": str(date or "")[:4] or None,
                              "overview": it.get("overview")})
            pick = pick_candidate(
                base, year, cands,
                alt_titles=(lambda tid: self.alternative_titles(kind, tid)) if year else None)
            if pick is not None:
                hit = next((c for c in cands if c["id"] == pick), {})
                return pick, hit.get("overview")
        return None, None

    PROFILE = "https://image.tmdb.org/t/p/w185"
    LOGO = "https://image.tmdb.org/t/p/w500"

    def search_candidates(self, kind, query, limit=8):
        """Title-search candidates for the Manage panel's match editor —
        id/title/year/overview/poster only, no detail fetch. Raises on a failed
        call (429/5xx) so the route reports an error instead of 'no results'."""
        if not self.api_key or not (query or "").strip():
            return []
        import requests
        path = "/search/movie" if kind == "movie" else "/search/tv"
        r = requests.get(self.BASE + path,
                         params={"api_key": self.api_key, "query": query.strip()}, timeout=15)
        r.raise_for_status()
        out = []
        for it in ((r.json() or {}).get("results") or [])[:limit]:
            if it.get("id") is None:
                continue
            date = it.get("release_date") if kind == "movie" else it.get("first_air_date")
            year = None
            if date and str(date)[:4].isdigit():
                year = int(str(date)[:4])
            out.append({"id": it["id"],
                        "title": it.get("title") or it.get("name") or "",
                        "year": year,
                        "overview": it.get("overview") or "",
                        "poster_url": (self.POSTER_W + it["poster_path"]) if it.get("poster_path") else None})
        return out

    @staticmethod
    def _pick_logo(logos):
        """Prefer an English title logo, then a language-neutral one, then any."""
        if not logos:
            return None
        for lang in ("en", None):
            for lg in logos:
                if lg.get("iso_639_1") == lang and lg.get("file_path"):
                    return lg["file_path"]
        return logos[0].get("file_path")

    def _person(self, c, job=None, character=None):
        return {"name": c["name"], "tmdb_id": c.get("id"), "job": job, "character": character,
                "photo_url": (self.PROFILE + c["profile_path"]) if c.get("profile_path") else None}

    def _add_credits(self, meta, credits, created_by):
        """Parse TMDB cast/crew into meta['cast'] / meta['crew']."""
        cast = [self._person(c, character=c.get("character"))
                for c in (credits.get("cast") or [])[:20] if c.get("name")]
        if cast:
            meta["cast"] = cast
        # Crew: headline jobs only (directors / writers); plus TV creators, which
        # live in the top-level created_by, not the crew list.
        wanted = {"Director", "Writer", "Screenplay"}
        crew = [self._person(c, job=c.get("job")) for c in (credits.get("crew") or [])
                if c.get("name") and c.get("job") in wanted]
        crew += [self._person(c, job="Creator") for c in created_by if c.get("name")]
        if crew:
            meta["crew"] = crew

    POSTER_W = "https://image.tmdb.org/t/p/w300"
    BACKDROP_W = "https://image.tmdb.org/t/p/w780"
    PROVIDER = "https://image.tmdb.org/t/p/original"

    def extras(self, kind, tmdb_id, region="US"):
        """Live detail extras (not cached — providers change): a trailer, the
        'where to watch' providers for a region, and similar titles."""
        if not self.api_key or tmdb_id is None:
            return {}
        import requests
        path = ("/movie/" if kind == "movie" else "/tv/") + str(tmdb_id)
        # TV uses aggregate_credits (it carries per-actor episode counts); movies
        # use credits. One call (append_to_response) fetches everything.
        creds = "aggregate_credits" if kind == "show" else "credits"
        r = requests.get(self.BASE + path, params={
            "api_key": self.api_key, "include_image_language": "en,null",
            "append_to_response": "videos,watch/providers,similar,recommendations,images,keywords,reviews," + creds},
            timeout=15)
        if getattr(r, "status_code", 200) == 404:
            # an id TMDB no longer has: nothing to show, and the empty answer is
            # cached like any other so the page doesn't ask again per view (#2662)
            return {}
        r.raise_for_status()
        out = self._parse_extras(kind, r.json() or {}, region)
        self._fill_collection(out)
        return out

    def show_anime_hint(self, tmdb_id):
        """Does TMDB suggest this TV show is anime? True / False, or None when
        TMDB can't say (no key, not found). One small call: the show plus its
        keywords -- the FULL keyword list, unlike the detail payload, which keeps
        only the first 14. See core.video.anime_hint for the rule."""
        if not self.api_key or tmdb_id is None:
            return None
        import requests
        r = requests.get(self.BASE + "/tv/" + str(int(tmdb_id)), params={
            "api_key": self.api_key, "append_to_response": "keywords"}, timeout=15)
        r.raise_for_status()
        raw = r.json() or {}
        if not raw.get("id"):
            return None
        from core.video.anime_hint import tmdb_suggests_anime
        return tmdb_suggests_anime(raw)

    def movie_release_dates(self, tmdb_id):
        """TMDB /movie/{id}/release_dates 'results' — per-country release dates by type
        (theatrical / digital / physical). Feeds the 'is it downloadable yet' gate."""
        if not self.api_key or tmdb_id is None:
            return []
        import requests
        r = requests.get(self.BASE + "/movie/" + str(tmdb_id) + "/release_dates",
                         params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        return (r.json() or {}).get("results") or []

    def poster_options(self, kind, tmdb_id):
        """Just the poster art for a title (for the poster manager) — a light
        /images call, no detail/credits. Returns [{thumb, full, lang, vote}] with
        English + textless posters first so the grid leads with clean covers."""
        if not self.api_key or tmdb_id is None:
            return []
        import requests
        path = ("/movie/" if kind == "movie" else "/tv/") + str(tmdb_id) + "/images"
        r = requests.get(self.BASE + path, params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        out = []
        for p in (r.json() or {}).get("posters") or []:
            fp = p.get("file_path")
            if not fp:
                continue
            out.append({"thumb": self.POSTER_W + fp, "full": self.IMG + fp,
                        "lang": p.get("iso_639_1") or None, "vote": p.get("vote_average") or 0})
        # en → textless(null) → other language, each by descending vote.
        out.sort(key=lambda x: (0 if x["lang"] == "en" else 1 if not x["lang"] else 2, -x["vote"]))
        return out[:40]

    def title_logo(self, kind, tmdb_id):
        """The best English/textless title-logo URL for a movie/show (the
        Netflix-style billboard wordmark), or None. One light /images call."""
        if not self.api_key or tmdb_id is None:
            return None
        import requests
        path = ("/movie/" if kind == "movie" else "/tv/") + str(tmdb_id) + "/images"
        r = requests.get(self.BASE + path,
                         params={"api_key": self.api_key,
                                 "include_image_language": "en,null"},
                         timeout=15)
        r.raise_for_status()
        logo = self._pick_logo((r.json() or {}).get("logos") or [])
        return (self.LOGO + logo) if logo else None

    def clean_backdrop(self, kind, tmdb_id):
        """the best backdrop with no words in it (TMDB marks those with no
        language) for a movie/show, or None. the episode cards draw the title
        logo on it, so a backdrop with the title printed in already would
        show it twice. one light /images call"""
        if not self.api_key or tmdb_id is None:
            return None
        import requests
        path = ("/movie/" if kind == "movie" else "/tv/") + str(tmdb_id) + "/images"
        r = requests.get(self.BASE + path,
                         params={"api_key": self.api_key, "include_image_language": "null"},
                         timeout=15)
        r.raise_for_status()
        best = pick_clean_backdrop((r.json() or {}).get("backdrops") or [])
        return (self.IMG + best) if best else None

    def _fill_collection(self, out):
        """Second call: pull the films of a movie collection (franchise)."""
        coll = out.get("collection")
        if coll and coll.get("id"):
            try:
                coll["items"] = self.collection(coll["id"])
            except Exception:
                logger.exception("TMDB collection fetch failed for %s", coll.get("id"))

    def _parse_extras(self, kind, d, region="US"):
        """Pull trailer / where-to-watch / similar / recommendations / collection /
        next-episode out of a TMDB detail body. Shared by extras() and full_detail()
        so the search (preview) detail renders them too. (Collection PARTS need a
        second call — see _fill_collection.)"""
        out = {}

        # Trailer — prefer a YouTube "Trailer", fall back to a teaser.
        trailer = None
        for v in (d.get("videos") or {}).get("results") or []:
            if v.get("site") == "YouTube" and v.get("type") in ("Trailer", "Teaser") and v.get("key"):
                trailer = {"key": v["key"], "name": v.get("name")}
                if v.get("type") == "Trailer":
                    break
        if trailer:
            out["trailer"] = trailer

        # Where to watch (one region; JustWatch-powered).
        wp = ((d.get("watch/providers") or {}).get("results") or {}).get(region) or {}
        provs, seen = [], set()
        for grp in ("flatrate", "free", "ads", "rent", "buy"):
            for p in (wp.get(grp) or []):
                name = p.get("provider_name")
                if name and name not in seen:
                    seen.add(name)
                    provs.append({"name": name,
                                  "logo": (self.PROVIDER + p["logo_path"]) if p.get("logo_path") else None})
        if provs:
            out["providers"] = provs[:8]
            out["providers_link"] = wp.get("link")
            out["region"] = region

        # More like this — recommendations (better-curated) with similar as backup.
        out["recommendations"] = self._title_list((d.get("recommendations") or {}).get("results"), kind)
        out["similar"] = self._title_list((d.get("similar") or {}).get("results"), kind)
        if not out["recommendations"]:
            out.pop("recommendations")
        if not out["similar"]:
            out.pop("similar")

        if kind == "movie":
            bc = d.get("belongs_to_collection")
            if bc and bc.get("id"):
                out["collection"] = {
                    "id": bc["id"], "name": bc.get("name"),
                    "poster": (self.POSTER_W + bc["poster_path"]) if bc.get("poster_path") else None,
                    "items": []}            # parts filled by _fill_collection (2nd call)
        else:
            if d.get("next_episode_to_air"):
                out["next_episode"] = self._episode_stub(d["next_episode_to_air"])
            if d.get("last_episode_to_air"):
                out["last_episode"] = self._episode_stub(d["last_episode_to_air"])

        # Photos gallery (backdrops + posters) — thumb for the grid, full for the
        # lightbox.
        imgs = d.get("images") or {}
        gallery = {}
        backs = [{"thumb": self.BACKDROP_W + b["file_path"], "full": self.IMG + b["file_path"]}
                 for b in (imgs.get("backdrops") or [])[:14] if b.get("file_path")]
        posts = [{"thumb": self.POSTER_W + p["file_path"], "full": self.IMG + p["file_path"]}
                 for p in (imgs.get("posters") or [])[:14] if p.get("file_path")]
        if backs:
            gallery["backdrops"] = backs
        if posts:
            gallery["posters"] = posts
        if gallery:
            out["gallery"] = gallery

        # All videos (YouTube) — trailers / teasers / featurettes / clips / BTS.
        vids = []
        for v in (d.get("videos") or {}).get("results") or []:
            if v.get("site") == "YouTube" and v.get("key") and v.get("type"):
                vids.append({"key": v["key"], "name": v.get("name"), "type": v.get("type")})
        if vids:
            out["videos"] = self._order_videos(vids)

        # Keywords / tags.
        kw = d.get("keywords") or {}
        kwlist = kw.get("keywords") or kw.get("results") or []
        keywords = [k.get("name") for k in kwlist if k.get("name")][:14]
        if keywords:
            out["keywords"] = keywords

        # Facts / box office.
        facts = {}
        if kind == "movie":
            if d.get("budget"):
                facts["budget"] = d["budget"]
            if d.get("revenue"):
                facts["revenue"] = d["revenue"]
        if d.get("original_language"):
            facts["original_language"] = d["original_language"]
        countries = [c.get("name") for c in (d.get("production_countries") or []) if c.get("name")]
        if not countries and d.get("origin_country"):
            countries = list(d.get("origin_country") or [])
        if countries:
            facts["countries"] = countries[:3]
        if facts:
            out["facts"] = facts

        # Production studios (id + logo) so the detail page can chip-link each one
        # to its Studio page. Carries the tmdb company id the stored `studios`
        # (names only) can't, without touching that field.
        studios = []
        for c in (d.get("production_companies") or [])[:8]:
            if c.get("id") and c.get("name"):
                studios.append({"tmdb_id": c["id"], "name": c["name"],
                                "logo": (self.LOGO + c["logo_path"]) if c.get("logo_path") else None})
        if studios:
            out["studios"] = studios

        # Full cast (for the "view all" expansion) — tv carries episode counts.
        out["cast_full"] = self._full_cast(d, kind)
        if not out["cast_full"]:
            out.pop("cast_full")

        # reviews: the detail page's Ratings & Reviews row, newest first.
        # "review" (the first one) stays for older clients.
        reviews = []
        for rv in (d.get("reviews") or {}).get("results") or []:
            if not rv.get("content"):
                continue
            ad = rv.get("author_details") or {}
            reviews.append({"author": rv.get("author") or ad.get("username") or "Anonymous",
                            "content": rv["content"], "rating": ad.get("rating"),
                            "created": (rv.get("created_at") or "")[:10] or None,
                            "avatar": self._review_avatar(ad.get("avatar_path"))})
        if reviews:
            out["review"] = reviews[0]
            out["reviews"] = sorted(reviews, key=lambda r: r["created"] or "", reverse=True)[:8]
        return out

    def _review_avatar(self, path):
        """tmdb's avatar_path: an image path, or (old accounts) '/https://...'
        pointing at gravatar. anything else is no avatar."""
        if not path or not isinstance(path, str):
            return None
        if path.startswith("/http"):
            url = path[1:]
            return url if url.startswith("https://") else None
        return self.PROFILE + path

    _VIDEO_ORDER = {"Trailer": 0, "Teaser": 1, "Clip": 2, "Featurette": 3, "Behind the Scenes": 4}

    def _order_videos(self, vids):
        return sorted(vids, key=lambda v: self._VIDEO_ORDER.get(v.get("type"), 9))[:18]

    def _full_cast(self, d, kind):
        if kind == "show":
            src = (d.get("aggregate_credits") or {}).get("cast") \
                or (d.get("credits") or {}).get("cast") or []
        else:
            src = (d.get("credits") or {}).get("cast") or []
        out = []
        for c in src:
            if not c.get("name"):
                continue
            char = c.get("character")
            if not char and c.get("roles"):
                char = (c["roles"][0] or {}).get("character")
            out.append({"name": c["name"], "character": char or None, "tmdb_id": c.get("id"),
                        "photo": (self.PROFILE + c["profile_path"]) if c.get("profile_path") else None,
                        "episode_count": c.get("total_episode_count")})
        return out[:80]

    def _title_list(self, results, kind):
        out = []
        for s in (results or [])[:14]:
            title = s.get("title") or s.get("name")
            if title and s.get("id"):
                mt = s.get("media_type")
                k = "movie" if mt == "movie" else "show" if mt == "tv" else kind
                out.append({"title": title, "tmdb_id": s["id"], "kind": k,
                            "poster": (self.POSTER_W + s["poster_path"]) if s.get("poster_path") else None})
        return out

    @staticmethod
    def _episode_stub(e):
        return {"season_number": e.get("season_number"), "episode_number": e.get("episode_number"),
                "name": e.get("name"), "air_date": e.get("air_date") or None,
                "overview": e.get("overview") or None}

    def collection(self, collection_id):
        """The films of a movie collection (franchise), ordered by release date."""
        if not self.api_key or collection_id is None:
            return []
        import requests
        r = requests.get(self.BASE + "/collection/" + str(collection_id),
                         params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        out = []
        for p in ((r.json() or {}).get("parts") or []):
            if not p.get("id"):
                continue
            out.append({"kind": "movie", "tmdb_id": p["id"], "title": p.get("title"),
                        "year": (p.get("release_date") or "")[:4] or None,
                        "date": p.get("release_date") or "",
                        "poster": (self.POSTER_W + p["poster_path"]) if p.get("poster_path") else None})
        out.sort(key=lambda x: x["date"] or "zzzz")
        return out

    def title_identity(self, kind, tmdb_id):
        """who a movie or show is, for judging releases: TMDB's own (english)
        name, its original-language name, its year, its alternative titles and
        its title in every language (translations, #2234), in one call. {} on
        any error / no key.

        the alias list alone missed the names that matter most. a library
        whose server is in french stores "L'amour sous couverture", and TMDB's
        alternative titles for that show carry neither that nor "Love in
        Disguise", so a release named in english was never searched for and
        was refused as a wrong title (#2021)."""
        if not self.api_key or tmdb_id is None:
            return {}
        import requests
        path = "/movie/" if kind == "movie" else "/tv/"
        try:
            r = requests.get(self.BASE + path + str(int(tmdb_id)),
                             params={"api_key": self.api_key,
                                     "append_to_response": "alternative_titles,translations,keywords"
                                     + ("" if kind == "movie" else ",external_ids")},
                             timeout=12)
            r.raise_for_status()
            d = r.json() or {}
        except Exception:
            logger.debug("title identity fetch failed for %s %s", kind, tmdb_id, exc_info=True)
            return {}
        return parse_title_identity(kind, d)

    def alternative_titles(self, kind, tmdb_id):
        """AKA / alternative-release titles for a movie or show — the alias set the
        downloader matches releases against (Radarr/Sonarr parity: a release named
        'God Particle' still matches 'The Cloverfield Paradox'). Returns a deduped
        list of title strings; best-effort ([] on any error / no key)."""
        if not self.api_key or tmdb_id is None:
            return []
        import requests
        path = "/movie/" if kind == "movie" else "/tv/"
        try:
            r = requests.get(self.BASE + path + str(tmdb_id) + "/alternative_titles",
                             params={"api_key": self.api_key}, timeout=12)
            r.raise_for_status()
            d = r.json() or {}
        except Exception:
            logger.debug("alt-titles fetch failed for %s %s", kind, tmdb_id, exc_info=True)
            return []
        rows = d.get("titles") if kind == "movie" else d.get("results")
        seen, out = set(), []
        for a in (rows or []):
            t = str(a.get("title") or "").strip()
            k = t.lower()
            if t and k not in seen:
                seen.add(k)
                out.append(t)
        return out[:30]

    def season_episodes(self, tv_id, season_number):
        """Episode-level data for one season (still/overview/rating) — the show
        worker cascades over a show's seasons to backfill episodes the media
        server lacked. Returns {'overview', 'episodes': [...]} or None."""
        if not self.api_key or tv_id is None or season_number is None:
            return None
        import requests
        r = requests.get(self.BASE + "/tv/" + str(tv_id) + "/season/" + str(season_number),
                         params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        data = r.json() or {}
        out = []
        for e in (data.get("episodes") or []):
            en = e.get("episode_number")
            if en is None:
                continue
            ep = {"episode_number": en, "title": e.get("name"), "overview": e.get("overview"),
                  "air_date": e.get("air_date") or None, "runtime_minutes": e.get("runtime"),
                  "rating": e.get("vote_average") or None}
            if e.get("still_path"):
                ep["still_url"] = self.IMG + e["still_path"]
            out.append(ep)
        return {"overview": data.get("overview"),
                "poster_url": (self.IMG + data["poster_path"]) if data.get("poster_path") else None,
                "episodes": out}

    def season_numbers(self, tv_id):
        """the seasons a show has episodes in, specials (0) included. raises
        on a TMDB error"""
        if not self.api_key or tv_id is None:
            return []
        import requests
        r = requests.get(self.BASE + "/tv/" + str(tv_id), params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        return sorted(int(s["season_number"]) for s in (r.json() or {}).get("seasons") or []
                      if s.get("season_number") is not None and s.get("episode_count") != 0)

    def episode_groups(self, tv_id):
        """The other orderings TMDB knows for a show (DVD, story arc, a
        country's split...): [{id, name, type, group_count, episode_count,
        description}]. [] without a key; raises on a TMDB error (#2861)."""
        if not self.api_key or tv_id is None:
            return []
        import requests
        r = requests.get(self.BASE + "/tv/" + str(tv_id) + "/episode_groups",
                         params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        return [g for g in ((r.json() or {}).get("results") or []) if isinstance(g, dict) and g.get("id")]

    def episode_group(self, group_id):
        """One ordering with its seasons and the TMDB episode in each slot:
        {id, name, type, groups: [{name, order, episodes: [{season_number,
        episode_number, order}]}]}. Raises on a TMDB error (#2861)."""
        if not self.api_key or not group_id:
            return None
        import requests
        r = requests.get(self.BASE + "/tv/episode_group/" + str(group_id),
                         params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        return r.json() or None

    def episode_names(self, tv_id, season_number, episode_number):
        """One episode's title and its title in every other language TMDB has,
        in one call. a file's title tag can hold any of them (#3206)."""
        if not self.api_key or tv_id is None:
            return []
        import requests
        r = requests.get(self.BASE + "/tv/%s/season/%s/episode/%s" % (tv_id, season_number, episode_number),
                         params={"api_key": self.api_key, "append_to_response": "translations"}, timeout=12)
        r.raise_for_status()
        d = r.json() or {}
        tr = d.get("translations") if isinstance(d.get("translations"), dict) else {}
        names = [d.get("name")] + [((row or {}).get("data") or {}).get("name")
                                   for row in (tr.get("translations") or [])]
        return list(dict.fromkeys(str(n).strip() for n in names if str(n or "").strip()))[:80]

    def episode_detail(self, tv_id, season_number, episode_number):
        """One episode's deeper detail (guest stars + a bigger still) for the
        episode expand. Returns {guest_stars, still_url, rating, overview, ...}."""
        if not self.api_key or tv_id is None:
            return None
        import requests
        r = requests.get(self.BASE + "/tv/%s/season/%s/episode/%s" % (tv_id, season_number, episode_number),
                         params={"api_key": self.api_key, "append_to_response": "credits"}, timeout=15)
        r.raise_for_status()
        d = r.json() or {}
        guests = [{"name": g["name"], "character": g.get("character"), "tmdb_id": g.get("id"),
                   "photo": (self.PROFILE + g["profile_path"]) if g.get("profile_path") else None}
                  for g in (d.get("guest_stars") or [])[:20] if g.get("name")]
        raw_crew = d.get("crew") or (d.get("credits") or {}).get("crew") or []
        key_jobs = ("Director", "Writer", "Teleplay", "Story", "Screenplay")
        crew = []
        seen_crew = set()
        for c in raw_crew:
            job = c.get("job") or ""
            name = c.get("name") or ""
            if not name or job not in key_jobs:
                continue
            key = (c.get("id") or name, job)
            if key in seen_crew:
                continue
            seen_crew.add(key)
            crew.append({
                "name": name,
                "job": job,
                "tmdb_id": c.get("id"),
                "photo": (self.PROFILE + c["profile_path"]) if c.get("profile_path") else None,
            })
        return {"guest_stars": guests, "crew": crew[:10],
                "still_url": (self.IMG + d["still_path"]) if d.get("still_path") else None,
                "rating": d.get("vote_average") or None, "overview": d.get("overview") or None,
                "runtime_minutes": d.get("runtime"), "air_date": d.get("air_date") or None}

    def search(self, query):
        """Multi-search (movies / TV / people) for the in-app search page. Returns
        a flat list of {kind, tmdb_id, title, year, poster, ...} — no external IDs,
        everything resolves back into SoulSync."""
        if not self.api_key or not (query or "").strip():
            return []
        import requests
        r = requests.get(self.BASE + "/search/multi", params={
            "api_key": self.api_key, "query": query, "include_adult": "false"}, timeout=15)
        r.raise_for_status()
        out = []
        for it in ((r.json() or {}).get("results") or [])[:32]:
            mt, tid = it.get("media_type"), it.get("id")
            if not tid:
                continue
            if mt == "movie":
                out.append({"kind": "movie", "tmdb_id": tid, "title": it.get("title"),
                            "year": (it.get("release_date") or "")[:4] or None,
                            "date": it.get("release_date") or None,
                            "backdrop": (self.BACKDROP_W + it["backdrop_path"]) if it.get("backdrop_path") else None,
                            "overview": it.get("overview"), "rating": it.get("vote_average") or None,
                            "poster": (self.POSTER_W + it["poster_path"]) if it.get("poster_path") else None})
            elif mt == "tv":
                from core.video.anime_hint import tmdb_list_item_suggests_anime
                out.append({"kind": "show", "tmdb_id": tid, "title": it.get("name"),
                            "year": (it.get("first_air_date") or "")[:4] or None,
                            "date": it.get("first_air_date") or None,
                            "backdrop": (self.BACKDROP_W + it["backdrop_path"]) if it.get("backdrop_path") else None,
                            "overview": it.get("overview"), "rating": it.get("vote_average") or None,
                            "poster": (self.POSTER_W + it["poster_path"]) if it.get("poster_path") else None,
                            # what TMDB's row says about anime (the engine decides)
                            "tmdb_anime": tmdb_list_item_suggests_anime(it)})
            elif mt == "person":
                known = [k.get("title") or k.get("name") for k in (it.get("known_for") or [])]
                out.append({"kind": "person", "tmdb_id": tid, "title": it.get("name"),
                            "known_for": ", ".join([k for k in known if k][:3]) or None,
                            "department": it.get("known_for_department"),
                            "poster": (self.PROFILE + it["profile_path"]) if it.get("profile_path") else None})
        return out

    def search_companies(self, query):
        """TMDB company (studio) search for the in-app Studios search — [{kind:'studio',
        tmdb_id, title, logo, origin_country}]. Companies aren't in /search/multi."""
        if not self.api_key or not (query or "").strip():
            return []
        import requests
        r = requests.get(self.BASE + "/search/company",
                         params={"api_key": self.api_key, "query": query}, timeout=15)
        r.raise_for_status()
        out = []
        for c in ((r.json() or {}).get("results") or [])[:20]:
            if not c.get("id"):
                continue
            out.append({"kind": "studio", "tmdb_id": c["id"], "title": c.get("name"),
                        "logo": (self.LOGO + c["logo_path"]) if c.get("logo_path") else None,
                        "origin_country": c.get("origin_country") or None})
        return out

    def company(self, company_id):
        """TMDB company detail: {tmdb_id, name, description, logo, headquarters,
        origin_country, homepage}, or None if unknown."""
        if not self.api_key or company_id is None:
            return None
        import requests
        r = requests.get(self.BASE + "/company/" + str(company_id),
                         params={"api_key": self.api_key}, timeout=15)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        d = r.json() or {}
        if not d.get("id"):
            return None
        return {"tmdb_id": d["id"], "name": d.get("name"),
                "description": d.get("description") or None,
                "logo": (self.LOGO + d["logo_path"]) if d.get("logo_path") else None,
                "headquarters": d.get("headquarters") or None,
                "origin_country": d.get("origin_country") or None,
                "homepage": d.get("homepage") or None}

    def company_movies(self, company_id, *, page=1, sort="primary_release_date.desc"):
        """A company's movies via /discover — newest release first by default. Returns
        {results:[{kind:'movie', tmdb_id, title, year, date, rating, popularity, vote_count,
        poster}], page, total_pages, total_results}."""
        empty = {"results": [], "page": 1, "total_pages": 0, "total_results": 0}
        if not self.api_key or company_id is None:
            return empty
        import requests
        r = requests.get(self.BASE + "/discover/movie", params={
            "api_key": self.api_key, "with_companies": str(company_id), "sort_by": sort,
            "page": max(1, min(500, int(page))), "include_adult": "false"}, timeout=15)
        r.raise_for_status()
        d = r.json() or {}
        results = []
        for m in d.get("results") or []:
            if not m.get("id"):
                continue
            date = m.get("release_date") or ""
            results.append({"kind": "movie", "tmdb_id": m["id"], "title": m.get("title"),
                            "year": (date or "")[:4] or None, "date": date or None,
                            "rating": m.get("vote_average") or None,
                            "popularity": m.get("popularity") or 0, "vote_count": m.get("vote_count") or 0,
                            "poster": (self.POSTER_W + m["poster_path"]) if m.get("poster_path") else None})
        return {"results": results, "page": d.get("page") or 1,
                "total_pages": d.get("total_pages") or 0, "total_results": d.get("total_results") or 0}

    def trending(self, window="week", kind=None, page=1):
        """Trending titles. ``kind`` None = mixed movies + shows (/trending/all — the
        search-idle filler + Discover hero slideshow, hence backdrops via _disc_map).
        ``kind`` 'movie' / 'show' hit the dedicated single-type charts (/trending/movie,
        /trending/tv) that power the split 'Top 10 Movies / TV Shows Today' rails.
        Single-type endpoints omit media_type, so the kind is forced into _disc_map."""
        if not self.api_key:
            return []
        import requests
        path = ("/trending/movie/" if kind == "movie"
                else "/trending/tv/" if kind == "show"
                else "/trending/all/") + window
        r = requests.get(self.BASE + path, params={"api_key": self.api_key, "page": page}, timeout=15)
        r.raise_for_status()
        forced = kind if kind in ("movie", "show") else None
        return self._disc_map((r.json() or {}).get("results"), forced)[:20]

    # ── discover (browse TMDB by curated list / genre / year / decade) ────────
    def _disc_map(self, results, kind):
        """Flatten a TMDB movie/tv list into SoulSync items. ``kind`` forces the
        type for single-type endpoints; pass None to auto-detect each row's
        media_type (mixed lists like trending). Carries backdrop + overview so the
        Discover hero can render a rich slide."""
        from core.video.anime_hint import tmdb_list_item_suggests_anime
        out = []
        for it in results or []:
            tid = it.get("id")
            if not tid:
                continue
            k = kind
            if k is None:
                mt = it.get("media_type")
                k = "movie" if mt == "movie" else "show" if mt == "tv" else None
            if k not in ("movie", "show"):
                continue
            is_movie = k == "movie"
            out.append({
                "kind": k, "tmdb_id": tid,
                "title": it.get("title") if is_movie else it.get("name"),
                "year": ((it.get("release_date") if is_movie else it.get("first_air_date")) or "")[:4] or None,
                # the full date too, the seerr compat api hands it to request apps
                "date": (it.get("release_date") if is_movie else it.get("first_air_date")) or None,
                "rating": it.get("vote_average") or None,
                "overview": it.get("overview") or None,
                "original_language": it.get("original_language") or None,   # for the language filter
                "popularity": it.get("popularity") or None,                  # for blended ranking
                "poster": (self.POSTER_W + it["poster_path"]) if it.get("poster_path") else None,
                "backdrop": (self.BACKDROP_W + it["backdrop_path"]) if it.get("backdrop_path") else None,
            })
            if not is_movie:   # what TMDB's row says about anime (the engine decides)
                out[-1]["tmdb_anime"] = tmdb_list_item_suggests_anime(it)
        return out

    # canned TMDB lists → (path, forced kind)
    _CURATED = {
        "popular_movies": ("/movie/popular", "movie"),
        "top_movies": ("/movie/top_rated", "movie"),
        "now_playing": ("/movie/now_playing", "movie"),
        "upcoming_movies": ("/movie/upcoming", "movie"),
        "popular_shows": ("/tv/popular", "show"),
        "top_shows": ("/tv/top_rated", "show"),
        "on_the_air": ("/tv/on_the_air", "show"),
        "airing_today": ("/tv/airing_today", "show"),
    }

    def curated(self, key, page=1):
        """One of the canned TMDB lists (popular / top-rated / now-playing / …)."""
        spec = self._CURATED.get(key)
        if not spec or not self.api_key:
            return []
        import requests
        path, kind = spec
        r = requests.get(self.BASE + path,
                         params={"api_key": self.api_key, "page": page}, timeout=15)
        r.raise_for_status()
        return self._disc_map((r.json() or {}).get("results"), kind)

    def collection_info(self, collection_id):
        """A TMDB collection's own identity art — {name, poster_url} (w780, real
        title art) or None. Powers context posters for franchise collections."""
        if not self.api_key or collection_id is None:
            return None
        import requests
        r = requests.get(self.BASE + "/collection/" + str(collection_id),
                         params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        d = r.json() or {}
        poster = d.get("poster_path")
        return {"name": d.get("name"),
                "poster_url": ("https://image.tmdb.org/t/p/w780" + poster) if poster else None}

    def person_photo(self, name):
        """A person's TMDB profile photo URL (h632 portrait) by name — first
        search hit, or None. Powers context posters for director collections."""
        if not self.api_key or not (name or "").strip():
            return None
        import requests
        r = requests.get(self.BASE + "/search/person",
                         params={"api_key": self.api_key, "query": name,
                                 "include_adult": "false"}, timeout=15)
        r.raise_for_status()
        for it in (r.json() or {}).get("results") or []:
            if it.get("profile_path"):
                return "https://image.tmdb.org/t/p/h632" + it["profile_path"]
        return None

    def company_logo(self, name):
        """A studio's TMDB logo URL (transparent PNG) by name — first search hit
        with a logo, or None. Powers context posters for studio collections."""
        if not self.api_key or not (name or "").strip():
            return None
        import requests
        r = requests.get(self.BASE + "/search/company",
                         params={"api_key": self.api_key, "query": name}, timeout=15)
        r.raise_for_status()
        for it in (r.json() or {}).get("results") or []:
            if it.get("logo_path"):
                return "https://image.tmdb.org/t/p/w500" + it["logo_path"]
        return None

    def find_by_imdb(self, imdb_id):
        """TMDB ids (+ poster art) for an IMDb tt-id via /find —
        {'movie': id|None, 'show': id|None, 'movie_poster', 'show_poster'}.
        Powers the keyless IMDb chart/list sources (tt-ids → TMDB)."""
        if not self.api_key or not (imdb_id or "").startswith("tt"):
            return None
        import requests
        r = requests.get(self.BASE + "/find/" + imdb_id,
                         params={"api_key": self.api_key, "external_source": "imdb_id"},
                         timeout=15)
        r.raise_for_status()
        d = r.json() or {}
        movie = next(iter(d.get("movie_results") or []), None) or {}
        show = next(iter(d.get("tv_results") or []), None) or {}

        def poster(it):
            p = it.get("poster_path")
            return ("https://image.tmdb.org/t/p/w342" + p) if p else None

        return {"movie": movie.get("id"), "show": show.get("id"),
                "movie_poster": poster(movie), "show_poster": poster(show)}

    def keyword_search(self, query):
        """TMDB keyword id for a query ('christmas' → 207317) — first exact-ish
        match wins. Resolved at runtime instead of hardcoding ids so a TMDB-side
        change can't silently break the seasonal collections. None if no hit."""
        if not self.api_key or not (query or "").strip():
            return None
        import requests
        r = requests.get(self.BASE + "/search/keyword",
                         params={"api_key": self.api_key, "query": query}, timeout=15)
        r.raise_for_status()
        results = (r.json() or {}).get("results") or []
        q = query.strip().lower()
        for it in results:                                   # prefer the exact name
            if (it.get("name") or "").lower() == q and it.get("id"):
                return int(it["id"])
        return int(results[0]["id"]) if results and results[0].get("id") else None

    def list_items(self, list_id, page=1):
        """One page of a public TMDB list (/list/{id}) — mixed movie/tv rows.
        Returns (items, total_pages)."""
        if not self.api_key or not list_id:
            return [], 0
        import requests
        r = requests.get(self.BASE + f"/list/{list_id}",
                         params={"api_key": self.api_key, "page": page}, timeout=15)
        r.raise_for_status()
        d = r.json() or {}
        return self._disc_map(d.get("items"), None), int(d.get("total_pages") or 1)

    def discover(self, kind, *, genre=None, year=None, decade=None, providers=None,
                 sort_by="popularity.desc", page=1, region="US", language=None,
                 keywords=None, companies=None, networks=None, cast=None, crew=None,
                 min_runtime=None, max_runtime=None, certification=None,
                 cert_country="US", vote_count_min=None, release_window=None):
        """Browse /discover/{movie,tv}. The original filters (genre / year / decade /
        streaming ``providers`` + ``region`` / original ``language``) plus the
        Netflix-class extensions, all optional + additive:

        - ``keywords``  — TMDB keyword id(s), pipe-joined for OR ('818|9715'). Powers
          mood/theme rails (feel-good, heist, time-travel …).
        - ``companies`` — TMDB company id(s) — studio rails (Pixar, A24, Ghibli …).
        - ``networks``  — TMDB network id(s), TV only — network rails (HBO, AMC …).
        - ``cast`` / ``crew`` — person id(s), movies — "starring …" / "directed by …".
        - ``min_runtime`` / ``max_runtime`` — minutes — quick-watches / epics.
        - ``certification`` (+ ``cert_country``) — e.g. 'PG-13', movies — family-friendly.
        - ``vote_count_min`` — override the default popularity floor (40).
        - ``release_window`` — 'last_30' | 'last_90' | 'last_365' — date-windowed "new"
          rails (computed relative to today). 'next_90' is the coming three months."""
        if not self.api_key:
            return []
        import requests
        is_movie = kind == "movie"
        path = "/discover/movie" if is_movie else "/discover/tv"
        params = {"api_key": self.api_key, "sort_by": sort_by, "page": page,
                  "include_adult": "false",
                  "vote_count.gte": vote_count_min if vote_count_min is not None else 40}
        if language:
            params["with_original_language"] = language
        if genre:
            params["with_genres"] = genre
        if providers:
            params["with_watch_providers"] = providers
            params["watch_region"] = region or "US"
            params["with_watch_monetization_types"] = "flatrate"   # streaming, not rent/buy
        if keywords:
            params["with_keywords"] = keywords
        if companies:
            params["with_companies"] = companies
        if networks and not is_movie:
            params["with_networks"] = networks
        if cast and is_movie:
            params["with_cast"] = cast
        if crew and is_movie:
            params["with_crew"] = crew
        if min_runtime:
            params["with_runtime.gte"] = min_runtime
        if max_runtime:
            params["with_runtime.lte"] = max_runtime
        if certification and is_movie:
            params["certification.lte"] = certification
            params["certification_country"] = cert_country or "US"
        if year:
            params["primary_release_year" if is_movie else "first_air_date_year"] = year
        if decade:
            try:
                d0 = int(decade)
                gte, lte = "%d-01-01" % d0, "%d-12-31" % (d0 + 9)
                if is_movie:
                    params["primary_release_date.gte"], params["primary_release_date.lte"] = gte, lte
                else:
                    params["first_air_date.gte"], params["first_air_date.lte"] = gte, lte
            except (TypeError, ValueError):
                pass
        if release_window:
            days = {"last_30": 30, "last_90": 90, "last_365": 365, "next_90": -90}.get(release_window)
            if days:
                import datetime as _dt
                today = _dt.date.today()
                # a negative window looks ahead: tomorrow up to that many days out
                if days < 0:
                    start = (today + _dt.timedelta(days=1)).isoformat()
                    end = (today + _dt.timedelta(days=-days)).isoformat()
                else:
                    start = (today - _dt.timedelta(days=days)).isoformat()
                    end = today.isoformat()
                if is_movie:
                    params["primary_release_date.gte"], params["primary_release_date.lte"] = start, end
                else:
                    params["first_air_date.gte"], params["first_air_date.lte"] = start, end
        r = requests.get(self.BASE + path, params=params, timeout=15)
        r.raise_for_status()
        return self._disc_map((r.json() or {}).get("results"), kind)

    def genres(self, kind):
        """TMDB genre id→name list for movies or shows."""
        if not self.api_key:
            return []
        import requests
        path = "/genre/movie/list" if kind == "movie" else "/genre/tv/list"
        r = requests.get(self.BASE + path, params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        return [{"id": g["id"], "name": g["name"]}
                for g in (r.json() or {}).get("genres") or [] if g.get("id")]

    def recommendations(self, kind, tmdb_id, page=1):
        """TMDB 'recommended' titles for a movie/show — powers 'More like …' rails."""
        if not self.api_key or tmdb_id is None:
            return []
        import requests
        path = ("/movie/" if kind == "movie" else "/tv/") + str(tmdb_id) + "/recommendations"
        r = requests.get(self.BASE + path,
                         params={"api_key": self.api_key, "page": page}, timeout=15)
        r.raise_for_status()
        return self._disc_map((r.json() or {}).get("results"), kind)

    def video_trailer(self, kind, tmdb_id):
        """The best YouTube trailer key for a title (official Trailer over Teaser).
        Light — just the /videos endpoint, not the whole detail append."""
        if not self.api_key or tmdb_id is None:
            return None
        import requests
        path = ("/movie/" if kind == "movie" else "/tv/") + str(tmdb_id) + "/videos"
        r = requests.get(self.BASE + path, params={"api_key": self.api_key}, timeout=15)
        r.raise_for_status()
        teaser = None
        for v in ((r.json() or {}).get("results") or []):
            if v.get("site") != "YouTube" or not v.get("key"):
                continue
            t = v.get("type") or ""
            if t == "Trailer":
                return {"key": v["key"], "name": v.get("name")}
            if t == "Teaser" and teaser is None:
                teaser = {"key": v["key"], "name": v.get("name")}
        return teaser

    def full_detail(self, kind, tmdb_id, region="US"):
        """Complete detail for a TMDB title NOT in the library — shaped like the
        library detail payload but with direct image URLs (so the same detail UI
        renders it). Seasons carry counts; episodes load lazily per season."""
        if not self.api_key or tmdb_id is None:
            return None
        import requests
        path = ("/movie/" if kind == "movie" else "/tv/") + str(tmdb_id)
        agg = ",aggregate_credits" if kind == "show" else ""
        # the certification rides the same call, kids profiles need it
        cert = ",content_ratings" if kind == "show" else ",release_dates"
        r = requests.get(self.BASE + path, params={
            "api_key": self.api_key,
            "append_to_response": "external_ids,credits,images,videos,watch/providers,similar,"
                                  "recommendations,keywords,reviews" + agg + cert,
            "include_image_language": "en,null"}, timeout=15)
        r.raise_for_status()
        dr = r.json() or {}
        if not dr.get("id"):
            return None
        ext = dr.get("external_ids") or {}
        logo = self._pick_logo((dr.get("images") or {}).get("logos") or [])
        cmeta = {}
        self._add_credits(cmeta, dr.get("credits") or {}, dr.get("created_by") or [])
        out = {
            "kind": kind, "tmdb_id": tmdb_id,
            "title": dr.get("title") or dr.get("name"),
            "overview": dr.get("overview"), "tagline": dr.get("tagline") or None,
            "status": dr.get("status"), "rating": dr.get("vote_average") or None,
            "imdb_id": ext.get("imdb_id") or dr.get("imdb_id"),
            "poster_url": (self.IMG + dr["poster_path"]) if dr.get("poster_path") else None,
            "backdrop_url": (self.IMG + dr["backdrop_path"]) if dr.get("backdrop_path") else None,
            "logo": (self.LOGO + logo) if logo else None,
            "genres": [g.get("name") for g in (dr.get("genres") or []) if g.get("name")],
            "cast": [{"name": p["name"], "character": p.get("character"),
                      "photo": p.get("photo_url"), "tmdb_id": p.get("tmdb_id")}
                     for p in cmeta.get("cast") or []],
            "crew": [{"name": p["name"], "job": p.get("job"), "tmdb_id": p.get("tmdb_id")}
                     for p in cmeta.get("crew") or []],
            "_extras": self._parse_extras(kind, dr, region),
            "content_rating": tmdb_certification(kind, dr, region),
        }
        self._fill_collection(out["_extras"])
        if kind == "movie":
            out["year"] = (dr.get("release_date") or "")[:4] or None
            out["release_date"] = dr.get("release_date") or None
            out["runtime_minutes"] = dr.get("runtime")
            # ALL production companies (studio collections match every company a movie was made
            # by). Keep the scalar `studio` = the first, for display + legacy.
            companies = [c.get("name") for c in (dr.get("production_companies") or []) if c.get("name")]
            out["studios"] = companies
            out["studio"] = companies[0] if companies else None
        else:
            out["year"] = (dr.get("first_air_date") or "")[:4] or None
            out["first_air_date"] = dr.get("first_air_date") or None
            out["last_air_date"] = dr.get("last_air_date") or None
            ert = dr.get("episode_run_time") or []
            out["runtime_minutes"] = ert[0] if ert else None
            nets = [n.get("name") for n in (dr.get("networks") or []) if n.get("name")]
            out["networks"] = nets
            out["network"] = nets[0] if nets else None
            out["tvdb_id"] = _int(ext.get("tvdb_id"))
            seasons = []
            for s in (dr.get("seasons") or []):
                num = s.get("season_number")
                if num is None:
                    continue
                seasons.append({
                    "season_number": num,
                    "title": s.get("name") or ("Specials" if num == 0 else "Season %d" % num),
                    "poster_url": (self.POSTER_W + s["poster_path"]) if s.get("poster_path") else None,
                    "episode_count": s.get("episode_count") or 0})
            out["_seasons"] = sorted(seasons, key=lambda s: s["season_number"])
        return out

    def person(self, tmdb_id):
        """Person detail + their filmography (cast + crew credits) for the in-app
        person page. Everything points back to TMDB ids we resolve in SoulSync."""
        if not self.api_key or tmdb_id is None:
            return None
        import requests
        r = requests.get(self.BASE + "/person/" + str(tmdb_id), params={
            "api_key": self.api_key,
            "append_to_response": "combined_credits,external_ids,images,tagged_images"}, timeout=15)
        r.raise_for_status()
        return self.person_from(r.json() or {})

    # links out, from tmdb's external ids. wikipedia has no id of its own
    # there, wikidata's GoToLinkedPage hops to the english article.
    _PERSON_LINKS = (
        ("imdb_id", "imdb", "IMDb", "https://www.imdb.com/name/{}"),
        ("wikidata_id", "wikipedia", "Wikipedia",
         "https://www.wikidata.org/wiki/Special:GoToLinkedPage/enwiki/{}"),
        ("wikidata_id", "wikidata", "Wikidata", "https://www.wikidata.org/wiki/{}"),
        ("instagram_id", "instagram", "Instagram", "https://www.instagram.com/{}"),
        ("twitter_id", "x", "X", "https://x.com/{}"),
        ("tiktok_id", "tiktok", "TikTok", "https://www.tiktok.com/@{}"),
        ("facebook_id", "facebook", "Facebook", "https://www.facebook.com/{}"),
    )
    PERSON_PHOTOS_MAX = 60
    PERSON_STILLS_MAX = 40

    @classmethod
    def person_links(cls, ext, homepage=None) -> list:
        """[{site, label, url}] for the ids tmdb has. ids only, never a url
        tmdb didn't build from one, so a bad value can't point anywhere odd."""
        ext = ext or {}
        out = []
        for key, site, label, fmt in cls._PERSON_LINKS:
            val = str(ext.get(key) or "").strip().lstrip("@")
            if val and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", val):
                out.append({"site": site, "label": label, "url": fmt.format(val)})
        home = str(homepage or "").strip()
        if home.startswith(("https://", "http://")):
            out.append({"site": "homepage", "label": "Website", "url": home})
        return out

    def person_from(self, d) -> dict | None:
        """tmdb's person record (with combined_credits, external_ids, images,
        tagged_images appended) as the person page reads it."""
        if not d or not d.get("id"):
            return None
        cc = d.get("combined_credits") or {}
        by_key, credits = {}, []

        def add(c, department, role):
            mt, tid = c.get("media_type"), c.get("id")
            if not tid or mt not in ("movie", "tv"):
                return
            kind = "movie" if mt == "movie" else "show"
            key = (kind, tid)
            job = {"department": department, "role": role}
            if key in by_key:             # same title in two roles: keep the first, list both
                prev = by_key[key]
                if job not in prev["jobs"]:
                    prev["jobs"].append(job)
                prev["episodes"] = max(prev["episodes"] or 0, c.get("episode_count") or 0) or None
                return
            date = c.get("release_date") or c.get("first_air_date") or ""
            row = {
                "kind": kind, "tmdb_id": tid, "title": c.get("title") or c.get("name"),
                "year": (date or "")[:4] or None, "date": date or None,
                "department": department, "role": role, "jobs": [job],
                "popularity": c.get("popularity") or 0,
                "rating": round(float(c.get("vote_average") or 0), 1) or None,
                "votes": int(c.get("vote_count") or 0),
                "episodes": c.get("episode_count") or None,
                "poster": (self.POSTER_W + c["poster_path"]) if c.get("poster_path") else None,
                "backdrop": (self.BACKDROP_W + c["backdrop_path"]) if c.get("backdrop_path") else None}
            by_key[key] = row
            credits.append(row)

        # Cast first (so an actor-director title files under Acting), then crew.
        for c in (cc.get("cast") or []):
            add(c, "Acting", c.get("character") or None)
        for c in (cc.get("crew") or []):
            add(c, c.get("department") or "Crew", c.get("job") or None)
        credits.sort(key=lambda x: x["popularity"], reverse=True)
        profiles = (d.get("images") or {}).get("profiles") or []
        photos = [{"thumb": self.PROFILE + p["file_path"], "full": self.IMG + p["file_path"]}
                  for p in profiles[:self.PERSON_PHOTOS_MAX] if p.get("file_path")]
        akas = [a for a in (d.get("also_known_as") or []) if a][:6]
        return {
            "tmdb_id": d.get("id"), "name": d.get("name"),
            "biography": d.get("biography") or None,
            "known_for": d.get("known_for_department") or None,
            "birthday": d.get("birthday") or None, "deathday": d.get("deathday") or None,
            "place_of_birth": d.get("place_of_birth") or None,
            "photo": (self.PROFILE + d["profile_path"]) if d.get("profile_path") else None,
            "photos": photos, "stills": self._tagged_stills(d.get("tagged_images")),
            "links": self.person_links(d.get("external_ids"), d.get("homepage")),
            "also_known_as": akas, "credits": credits}

    def _tagged_stills(self, tagged) -> list:
        """tmdb's tagged images: scenes and stills the person is in, each
        with the title it's from (the kids filter needs that)."""
        out, seen = [], set()
        for t in ((tagged or {}).get("results") or []):
            path, media = t.get("file_path"), t.get("media") or {}
            mt = t.get("media_type")
            if not path or path in seen or mt not in ("movie", "tv") or not media.get("id"):
                continue
            if t.get("image_type") not in ("backdrop", "still"):
                continue                  # posters are on the filmography already
            seen.add(path)
            out.append({"thumb": self.BACKDROP_W + path, "full": self.IMG + path,
                        "kind": "movie" if mt == "movie" else "show", "tmdb_id": media["id"],
                        "title": media.get("title") or media.get("name") or None})
            if len(out) >= self.PERSON_STILLS_MAX:
                break
        return out


def _tvdb_remote_ids(remote_ids) -> dict:
    """imdb_id / tmdb_id from a TVDB series record's remoteIds. A source listed
    with two different values gives neither."""
    found = {"imdb_id": set(), "tmdb_id": set()}
    for r in remote_ids or []:
        if not isinstance(r, dict):
            continue
        name = str(r.get("sourceName") or "").strip().lower()
        val = str(r.get("id") or "").strip()
        if name == "imdb" and imdb_id_or_none(val):
            found["imdb_id"].add(val)
        elif name == "themoviedb.com" and _int(val) is not None:
            found["tmdb_id"].add(_int(val))
    return {k: next(iter(v)) for k, v in found.items() if len(v) == 1}


def _years_agree(ours, theirs) -> bool:
    """True unless both years are known and more than a year apart."""
    a, b = _int(ours), _int(str(theirs or "").strip()[:4] or None)
    return a is None or b is None or abs(a - b) <= 1


class TVDBClient:
    BASE = "https://api4.thetvdb.com/v4"

    def __init__(self, api_key):
        self.api_key = api_key or None
        self._token = None

    @property
    def enabled(self):
        return bool(self.api_key)

    def test(self):
        if not self.api_key:
            return False, "No TVDB API key set"
        try:
            token = self._auth()
            if token:
                return True, "TVDB connection OK"
            return False, "TVDB login failed — check the key"
        except Exception:
            logger.exception("TVDB test failed")
            return False, "Could not reach TVDB"

    def _auth(self, force=False):
        if self._token and not force:
            return self._token
        import requests
        self._token = None
        r = requests.post(self.BASE + "/login", json={"apikey": self.api_key}, timeout=15).json() or {}
        self._token = (r.get("data") or {}).get("token")
        return self._token

    def _authed_get(self, path, params=None):
        """GET with the bearer token, transparently re-authenticating once if the
        cached token has expired (401). Raises on any other non-200 so the worker
        records 'error' rather than a false 'not_found'."""
        import requests
        token = self._auth()
        if not token:
            return None
        r = requests.get(self.BASE + path, headers={"Authorization": "Bearer " + token},
                         params=params, timeout=15)
        if r.status_code == 401 and self._auth(force=True):   # token expired → refresh once
            r = requests.get(self.BASE + path, headers={"Authorization": "Bearer " + self._token},
                             params=params, timeout=15)
        r.raise_for_status()
        return r.json() or {}

    def match(self, kind, title, year, known_id=None, imdb_id=None, tvdb_id=None):
        if kind != "show" or not self.api_key:
            return None
        tvdb_id = _int(known_id)
        meta = {}
        if tvdb_id is None:
            if not title:
                return None
            tvdb_id, overview = self._search_pick(title, year, imdb_id)
            if tvdb_id is None:
                return None
            meta["overview"] = overview
        else:
            # Known id from the server → fetch the extended record (overview +
            # genres + everything TVDB offers).
            try:
                dr = self._authed_get("/series/" + str(tvdb_id) + "/extended")
                sd = (dr or {}).get("data") or {}
                meta["overview"] = sd.get("overview")
                gs = [g.get("name") for g in (sd.get("genres") or []) if g.get("name")]
                if gs:
                    meta["genres"] = gs
                # Show-level air time (network local time, e.g. "21:00") — drives
                # the Calendar's per-day time sort. Streaming shows have none.
                meta["airs_time"] = (sd.get("airsTime") or "").strip() or None
                # the ids TVDB links the series to: a show TMDB has no IMDb id
                # for still gets one, and one the server gave no TMDB id can be
                # matched by id. enrichment only fills empty columns
                # a series years off the show's own is a different show the
                # stored tvdb id points at (a title-search guess): its ids
                # would name the wrong title, so they're left out
                if _years_agree(year, sd.get("year") or str(sd.get("firstAired") or "")[:4]):
                    meta.update(_tvdb_remote_ids(sd.get("remoteIds")))
            except Exception:
                logger.exception("TVDB details fetch failed for %s", title or tvdb_id)
        if tvdb_id is None:
            return None
        return {"id": tvdb_id, "metadata": {k: v for k, v in meta.items() if v}}

    def _search_pick(self, title, year, imdb_id=None):
        """(tvdb id, overview) of the one series result that is this show, or
        (None, None). a result listing the row's own imdb id wins outright;
        one listing another imdb id is another show. the rest is
        match_guard's same name within a year, never the top hit."""
        from core.video.enrichment.match_guard import pick_candidate, split_title_year
        base, title_year = split_title_year(title)
        year = _int(year) or title_year
        r = self._authed_get("/search", {"query": base, "type": "series"})
        ours = imdb_id_or_none(imdb_id)
        cands = []
        for it in ((r or {}).get("data") or []):
            tid = _int(it.get("tvdb_id"))
            if tid is None:
                raw = str(it.get("id") or "")
                tid = _int(raw.rsplit("-", 1)[-1]) if "-" in raw else _int(raw)
            if tid is None:
                continue
            theirs = _tvdb_remote_ids(it.get("remote_ids")).get("imdb_id")
            if ours and theirs == ours:
                return tid, it.get("overview")
            if ours and theirs and theirs != ours:
                continue
            tr = it.get("translations") if isinstance(it.get("translations"), dict) else {}
            cands.append({"id": tid, "title": it.get("name"),
                          "original_title": tr.get("eng"),
                          "aliases": [a for a in (it.get("aliases") or []) if isinstance(a, str)],
                          "year": it.get("year") or str(it.get("first_air_time") or "")[:4] or None,
                          "overview": it.get("overview")})
        pick = pick_candidate(base, year, cands)
        if pick is None:
            return None, None
        return pick, next((c["overview"] for c in cands if c["id"] == pick), None)

    def search_candidates(self, kind, query, limit=8):
        """Series-search candidates for the Manage panel's match editor. TVDB v4
        search ids can be 'series-123' strings — normalized to the bare int."""
        if kind != "show" or not self.api_key or not (query or "").strip():
            return []
        r = self._authed_get("/search", {"query": query.strip(), "type": "series"})
        out = []
        for it in ((r or {}).get("data") or [])[:limit]:
            tid = _int(it.get("tvdb_id") or it.get("id"))
            if tid is None:
                raw = str(it.get("id") or "")
                tid = _int(raw.rsplit("-", 1)[-1]) if "-" in raw else None
            if tid is None:
                continue
            out.append({"id": tid, "title": it.get("name") or "", "year": _int(it.get("year")),
                        "overview": it.get("overview") or "",
                        "poster_url": it.get("image_url") or None})
        return out

    def season_episodes(self, series_id, season_number):
        """A TVDB series+season's episodes (v4) → [{episode_number, title, overview, air_date,
        runtime_minutes, still_url}]. Used to GAP-FILL episode metadata TMDB is missing (TVDB
        often has reality-TV / just-aired synopses + fuller titles first). Filters by season
        defensively in case the API's ``season`` param is loose. Best-effort — [] on any error."""
        if not self.api_key or series_id is None:
            return []
        try:
            sn = int(season_number)
        except (TypeError, ValueError):
            return []
        try:
            d = self._authed_get("/series/" + str(series_id) + "/episodes/default",
                                 {"season": sn, "page": 0}) or {}
        except Exception:
            logger.exception("TVDB season episodes fetch failed for %s S%s", series_id, sn)
            return []
        out = []
        for e in (((d.get("data") or {}).get("episodes")) or []):
            if e.get("seasonNumber") != sn:
                continue
            num = e.get("number")
            if num is None:
                continue
            out.append({"episode_number": num, "title": e.get("name") or None,
                        "overview": e.get("overview") or None, "air_date": e.get("aired") or None,
                        "runtime_minutes": e.get("runtime") or None, "still_url": e.get("image") or None})
        return out


    def season_orders(self, series_id):
        """the orders TVDB keeps for a show (aired, DVD, absolute...), each
        with its number of regular seasons: [{type, name, seasons}]. [] without
        a key; raises on a TVDB error (#3036)."""
        if not self.api_key or series_id is None:
            return []
        d = (self._authed_get("/series/%s/extended" % series_id, {"short": "true"}) or {}).get("data") or {}
        out = {}
        for s in d.get("seasons") or []:
            kind = s.get("type") or {}
            if not kind.get("type") or _int(s.get("number")) is None:
                continue
            row = out.setdefault(kind["type"], {"type": kind["type"], "seasons": 0,
                                                "name": kind.get("name") or kind["type"]})
            row["seasons"] += _int(s["number"]) > 0
        return [o for o in out.values() if o["seasons"]]

    def order_episodes(self, series_id, order):
        """a show's whole episode list as one TVDB order numbers it: [{id,
        season_number, episode_number, air_date, title}]. raises on a TVDB
        error, so half a list is never taken for the whole one."""
        if not self.api_key or series_id is None or not order:
            return []
        out = []
        for page in range(20):          # 500 a page
            got = self._authed_get("/series/%s/episodes/%s" % (series_id, order), {"page": page}) or {}
            eps = (got.get("data") or {}).get("episodes") or []
            out += [{"id": e.get("id"), "season_number": _int(e.get("seasonNumber")),
                     "episode_number": _int(e.get("number")), "air_date": e.get("aired") or None,
                     "title": e.get("name") or None} for e in eps
                    if _int(e.get("seasonNumber")) is not None and _int(e.get("number")) is not None]
            if not eps or not (got.get("links") or {}).get("next"):
                break
        return out


class OMDbAuthError(Exception):
    """OMDb rejected the API key (HTTP 401 / 'Invalid API key!'). Distinct from a
    transient error or a genuine 'no rating' so the worker can pause instead of
    churning the whole library on a bad key."""


class OMDBClient:
    """Ratings provider — IMDb / Rotten Tomatoes / Metacritic by imdb_id. Not a
    matcher (we already have the id), so it's used as a ratings backfill, not a
    worker."""
    BASE = "https://www.omdbapi.com/"

    def __init__(self, api_key):
        self.api_key = api_key or None

    @property
    def enabled(self):
        return bool(self.api_key)

    def test(self):
        if not self.api_key:
            return False, "No OMDb API key set"
        import requests
        try:
            r = requests.get(self.BASE, params={"apikey": self.api_key, "i": "tt0111161"}, timeout=12)
            # OMDb returns a JSON body even on 401 — surface its actual Error so the
            # user sees WHY ("Invalid API key!" = not activated/wrong key;
            # "Request limit reached!" = free-tier daily quota, resets at midnight).
            try:
                d = r.json() or {}
            except Exception:
                d = {}
            if d.get("Response") == "True":
                return True, "OMDb connection OK"
            err = (d.get("Error") or "").strip()
            if "invalid api key" in err.lower():
                return False, "Invalid OMDb API key — did you click the activation link OMDb emailed you?"
            if err:
                return False, "OMDb: " + err
            return False, "OMDb returned HTTP " + str(r.status_code)
        except Exception:
            logger.exception("OMDb test failed")
            return False, "Could not reach OMDb"

    def ratings(self, imdb_id):
        if not self.api_key or not imdb_id:
            return None
        import requests
        r = requests.get(self.BASE, params={"apikey": self.api_key, "i": imdb_id}, timeout=12)
        # A bad/expired key is a 401 (sometimes a 200 with "Invalid API key!") — a
        # config problem that affects EVERY item, so flag it distinctly.
        if r.status_code == 401:
            err = ""
            try:
                err = ((r.json() or {}).get("Error") or "").strip()
            except Exception:  # noqa: S110 - best-effort error-body parse; we raise OMDbAuthError below regardless
                pass
            raise OMDbAuthError(err or "OMDb rejected the API key (HTTP 401)")
        r.raise_for_status()
        d = r.json() or {}
        if d.get("Response") != "True":
            if "invalid api key" in (d.get("Error") or "").lower():
                raise OMDbAuthError(d.get("Error") or "Invalid OMDb API key")
            return None        # genuine "no data for this title"
        out = {}
        ir = d.get("imdbRating")
        if ir and ir != "N/A":
            try:
                out["imdb_rating"] = float(ir)
            except (TypeError, ValueError):
                pass
        for rt in (d.get("Ratings") or []):
            if rt.get("Source") == "Rotten Tomatoes":
                try:
                    out["rt_rating"] = int((rt.get("Value") or "").rstrip("%"))
                except (TypeError, ValueError):
                    pass
        ms = d.get("Metascore")
        if ms and ms != "N/A":
            try:
                out["metacritic"] = int(ms)
            except (TypeError, ValueError):
                pass
        return out


def build_clients(db) -> dict:
    """Construct the source clients from the saved API keys (in video_settings).
    OMDb is included as a worker (a ratings filler) alongside the matchers."""
    return {
        "tmdb": TMDBClient(db.get_setting("tmdb_api_key")),
        "tvdb": TVDBClient(db.get_setting("tvdb_api_key")),
        "omdb": OMDBClient(db.get_setting("omdb_api_key")),
    }
