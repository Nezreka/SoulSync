"""Audiobooks API Blueprint — discovery, detail and preview streaming for audiobooks.

Endpoints:
  - GET /api/audiobooks/search:        multi-mode search (keywords/title/author/narrator).
  - GET /api/audiobooks/book/<asin>:   full detail for one title.
  - GET /api/audiobooks/similar/<asin>: Audible's "listeners also enjoyed" list.
  - GET /api/audiobooks/series:        every book in a series, in reading order.
  - GET /api/audiobooks/author:        an author's bibliography.
  - GET /api/audiobooks/narrator:      everything a narrator has performed.
  - GET /api/audiobooks/person:        an author's or narrator's grouped bibliography.
  - GET /api/audiobooks/browse:        one shelf, sorted, optionally by genre.
  - GET /api/audiobooks/bestsellers:   browse pinned to the bestseller sort.
  - GET /api/audiobooks/new-releases:  browse pinned to the newest sort.
  - GET /api/audiobooks/categories:    the genre tree.
  - GET /api/audiobooks/home:          the whole browse page in one round trip.
  - GET /api/audiobooks/sample-proxy:  CORS-safe streaming proxy for audio previews.

Acquisition (all scoped to the audiobook subsystem):
  - GET    /api/audiobooks/wishlist:          what is wanted, with counts and worker state.
  - POST   /api/audiobooks/wishlist:          want a book by ASIN.
  - DELETE /api/audiobooks/wishlist:          clear the entire wishlist.
  - PATCH  /api/audiobooks/wishlist/<asin>:   change its narrator strictness.
  - DELETE /api/audiobooks/wishlist/<asin>:   stop wanting it.
  - POST   /api/audiobooks/wishlist/search:   run a wishlist pass now.
  - POST   /api/audiobooks/wishlist/<asin>/search: search and grab one book now.
  - GET    /api/audiobooks/releases/<asin>:   what the indexers actually have.
  - POST   /api/audiobooks/grab:              send one release to the download client.
  - POST   /api/audiobooks/adopt:             follow a download already in the client (clients tab).
  - GET    /api/audiobooks/downloads:         what is downloading or has finished.
  - GET    /api/audiobooks/watchlist:         authors being followed.
  - POST   /api/audiobooks/watchlist:         follow an author.
  - DELETE /api/audiobooks/watchlist/<name>:  stop following them.
  - POST   /api/audiobooks/watchlist/scan:    check followed authors now.

Who may (#2198 #2201, held by tests/test_member_audiobook_routes.py): browsing,
the wishlist and follows are books.access. anything that searches indexers, grabs
or reads the download list is books.get on download. the library's files,
matching, delete and the recycle bin are the admin's, and a member's library
read comes back without paths, provenance or match details.

Purely additive. Every route lives under /api/audiobooks, every write goes to the
audiobook subsystem's OWN database file, and nothing here touches the music worker pool,
the music wishlist, the music download batches, or any music table.

Two different budgets are in play and the difference matters. The catalogue endpoints talk
to Audible, which is a metadata service, and are paced by the audiobook client's own
private gap. The release search and the wishlist pass talk to Prowlarr, which forwards to
real indexers, and those deliberately DO spend the shared throttle the music and video
sides spend — it is one Prowlarr in front of one set of indexers, and an indexer cannot
tell which half of the app asked.
"""

from __future__ import annotations

from core.connect.device_access import device_playback

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from flask import Blueprint, Response, current_app, jsonify, request, send_file, url_for

from core.audiobook_client import (
    SEARCH_TYPES,
    SORT_ORDERS,
    AudiobookItem,
    dedupe_across_shelves,
    get_audiobook_client,
    marketplace_language,
    marketplaces_for_language,
)
from core.audiobook_language import language_facets, language_key, language_matches
from core.audiobook_database import get_audiobook_db
from core.i18n import tr
from utils.logging_config import get_logger
from core.permissions import requires
from core.profile_context import admin_only, is_admin_request

logger = get_logger("audiobooks.api")

# ---------------------------------------------------------------------------
# Request parsing
# ---------------------------------------------------------------------------

_MAX_LIMIT = 50   # Audible 400s above this; clamped rather than forwarded
_DEFAULT_LIMIT = 25


def _library_cover(row):
    """Only serve known image names inside a configured, indexed book folder."""
    from pathlib import Path
    from core.audiobook_organizer import root_for
    try:
        root = root_for(row.get("path"))
        if root is None:
            return None
        path = Path(row.get("path") or "").resolve()
        candidates = [path / name for name in ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp", "folder.jpg")]
        if path.is_file():
            candidates = [path.with_suffix(ext) for ext in (".jpg", ".png", ".webp")]
        for candidate in candidates:
            if candidate.is_file() and candidate.resolve().is_relative_to(root):
                return candidate.resolve()
    except OSError:
        pass
    return None


def _limit(default: int = _DEFAULT_LIMIT) -> int:
    """Clamp the ``limit`` query parameter into what the catalog accepts.

    A junk value falls back to the default instead of 400ing — a browse page
    with a stale query string should still render.
    """
    try:
        return max(1, min(int(request.args.get("limit", default)), _MAX_LIMIT))
    except (TypeError, ValueError):
        return default


def _page() -> int:
    """The 1-based ``page`` query parameter. The client converts to Audible's 0-based one."""
    try:
        return max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        return 1


def _marketplace() -> str:
    """Storefront code: request param, then the audiobooks.marketplace
    setting, then US. Unknown codes fall back to US inside the client."""
    code = (request.args.get("marketplace") or "").strip().lower()
    if not code:
        try:
            code = (current_app.soulsync["config_manager"]
                    .get("audiobooks.marketplace", "us") or "us").strip().lower()
        except Exception:            # noqa: BLE001 — config unreadable: serve US
            code = "us"
    return code or "us"


def _sort(default: str = "relevance") -> str:
    """Sort key, validated against the whitelist the client verified against the live API."""
    value = (request.args.get("sort") or "").strip().lower()
    return value if value in SORT_ORDERS else default


# "Everything already published": an ISO date earlier than any audiobook.
_BACKFILL_SINCE = "1900-01-01"
_WATCH_ROLES = ("author", "narrator", "series")


def _watch_role(raw: Any) -> Optional[str]:
    """The follow role a request names, or None when it names something else.

    Absent means ``author``, which is what every client sent before roles were
    exposed here. An unknown value is refused rather than guessed, because the
    role is part of the follow's key: guessing would unfollow the wrong row.
    """
    role = str(raw or "author").strip().lower()
    return role if role in _WATCH_ROLES else None


def _profile() -> int:
    """Whose audiobooks these are.

    Wishlists, followed authors and the blocklist are per profile — two people
    on one install do not share a reading list. The LIBRARY and the download
    queue deliberately are not: there is one filesystem and one download
    client, so a book on disk is on disk for everybody.

    Every call used to take the default of 1, which meant every profile shared
    profile 1's wishlist and watchlist.
    """
    from .helpers import acting_profile_id

    return acting_profile_id(request)


def _profile_names() -> Dict[int, str]:
    """{profile id: name}, for the admin's everyone view"""
    try:
        from core.media_accounts import profile_names
        return profile_names()[0]
    except Exception:  # noqa: BLE001 - the books show without names then
        logger.debug("profile names for the audiobook wishlist failed", exc_info=True)
        return {}


# what someone else's interest in a book is, in the order one wins over another
_HOUSEHOLD_RANK = {"awaiting_selection": 0, "pending": 1, "grabbed": 2, "searching": 3, "wanted": 4,
                   "failed": 5}


def _household(db, me: int) -> Dict[str, Dict[str, Any]]:
    """for an admin (#2636): the books another profile already asked for or
    wants, so a book page says so instead of offering a second acquisition.
    {asin: {state, profile_id, name}}. a book in the library is the library's"""
    found: list = []
    try:
        from core.requests.media import open_book_requests
        found += open_book_requests()
    except Exception:  # noqa: BLE001 - the wishlists still say
        logger.debug("open book requests unreadable", exc_info=True)
    try:
        found += [{"asin": r["asin"], "profile_id": int(r.get("profile_id") or 0), "status": r.get("status")}
                  for r in db.get_wishlist(None) if r.get("status") in _HOUSEHOLD_RANK]
    except Exception:  # noqa: BLE001
        logger.debug("household wishlists unreadable", exc_info=True)
    names = _profile_names()
    out: Dict[str, Dict[str, Any]] = {}
    for f in found:
        if not f["asin"] or f["profile_id"] == int(me):
            continue
        rank = _HOUSEHOLD_RANK.get(str(f["status"]), 9)
        have = out.get(f["asin"])
        if have is None or rank < _HOUSEHOLD_RANK.get(have["state"], 9):
            out[f["asin"]] = {"state": f["status"], "profile_id": f["profile_id"],
                              "name": names.get(f["profile_id"], "")}
    return out


def _download_denied():
    """A 403 when this profile may not download, otherwise ``None``.

    The library and the download client are shared, so the answer does not
    depend on whose wishlist a book came from — only on whether the person
    pressing the button is allowed to spend the download client at all.

    Deliberately NOT _profile(): that reads a header the caller controls, which
    is right for picking whose wishlist to read and wrong for deciding what
    they may do. The permission comes from the session.
    """
    from .helpers import media_download_error

    return media_download_error("books.get")


def _asks_first() -> bool:
    """this profile asks before getting books (#2188): a wish becomes a
    request for an admin instead of a download."""
    from .helpers import media_asks_first

    return media_asks_first("books.get")


def _requested_asins(profile_id: int) -> List[str]:
    """the books this profile asked for and is still waiting on, so their
    buttons say Requested. best effort: an unreadable list costs the label."""
    try:
        from core.requests.media import requested_books

        return requested_books(profile_id)
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Could not read the requested audiobooks: %s", exc)
        return []


def _stored_book(book: Dict[str, Any]) -> Dict[str, Any]:
    """A book payload for storage: the catalog facts, without the runtime string.

    ``runtime_formatted`` is built in the language of whoever asked
    (``core.audiobook_client.format_runtime``), so storing it would freeze one
    language into the record; a reader formats ``runtime_minutes`` itself.
    """
    return {k: v for k, v in book.items() if k != "runtime_formatted"}


def _request_book(book: Dict[str, Any], narrator_mode: str):
    """file an Ask first profile's wish as a book request (#2188)."""
    from core.profile_context import get_current_profile_id
    from core.requests.media import file_book_request

    pid = get_current_profile_id()
    asin = str(book.get("asin") or "")
    if get_audiobook_db().is_owned(asin):
        return jsonify({"success": False, "in_library": True,
                        "error": "That book is already in the library."}), 409
    rid, why = file_book_request(pid, _stored_book(book), narrator_mode)
    if not rid:
        if why == "already":
            return jsonify({"success": True, "requested": True, "already": True, "wishlisted": False})
        return jsonify({"success": False, "error": "Couldn't save the request"}), 500
    logger.info("audiobook request %s filed by profile %s: %s", rid, pid, asin)
    return jsonify({"success": True, "requested": True, "id": rid, "wishlisted": False})


def _owned_asins() -> set:
    """Every asin already on disk, in one read.

    Best effort: an unreadable database costs the badge, not the page. Returns
    a set rather than asking per book because a page of results asks about
    twenty at once.
    """
    try:
        return get_audiobook_db().owned_asins()
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Could not read the owned audiobooks: %s", exc)
        return set()


def _mark_owned(payloads: List[Dict[str, Any]], owned: Optional[set] = None) -> List[Dict[str, Any]]:
    """Stamp ``owned`` on book payloads, in place.

    Every list route funnels through here, so the badge cannot be right on
    search and missing on a shelf.
    """
    if owned is None:
        owned = _owned_asins()
    for payload in payloads:
        payload["owned"] = str(payload.get("asin") or "") in owned
    return payloads


_MEMBER_LIBRARY_FIELDS = ("asin", "title", "author", "narrator", "series_title",
                          "series_sequence", "runtime_minutes", "imported_at")
_SETTLED_MATCHES = ("identifier", "automatic", "confirmed")


def _member_library_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """one library book as a member sees it (#2201): an allowlist, so a column
    added later stays the admin's until someone decides otherwise. the
    catalogue asin only rides along once the match is settled, as the link
    to the book's page."""
    out = {key: row.get(key) for key in _MEMBER_LIBRARY_FIELDS}
    settled = row.get("match_status") in _SETTLED_MATCHES
    out["catalog_asin"] = str(row.get("catalog_asin") or "") if settled else ""
    out["cover_url"] = (row.get("cover_url") or (row.get("catalog_book") or {}).get("cover_url")
                        or url_for("audiobooks_api.library_cover", asin=row["asin"]))
    return out


def _items(items: List[AudiobookItem]) -> List[Dict[str, Any]]:
    """Serialise a result list. The client's to_dict is the only payload shape."""
    return _mark_owned([item.to_dict() for item in items])


# ---------------------------------------------------------------------------
# Sample proxy safety
# ---------------------------------------------------------------------------

# Audio previews are served from these hosts. The proxy exists so the browser can
# play a sample without a CORS or mixed-content failure; it is NOT a general
# fetcher, so the host is checked against this list and anything else is refused.
# Without the check the endpoint is an open relay that will fetch internal
# addresses on behalf of whoever can reach the web UI.
_SAMPLE_HOST_SUFFIXES: Tuple[str, ...] = (
    "audible.com",
    "audible.co.uk",
    "audible.de",
    "audible.fr",
    "audible.ca",
    "audible.com.au",
    "audible.it",
    "audible.es",
    "audible.in",
    "audible.co.jp",
    "apple.com",
    "mzstatic.com",
)

_PROXY_TIMEOUT = 15
_PROXY_CHUNK = 64 * 1024


def is_allowed_sample_url(url: str) -> bool:
    """True when url is an https audio URL on a known preview host.

    Matching is on the registrable suffix with a dot boundary, so
    ``samples.audible.com`` passes and ``audible.com.evil.net`` and
    ``notaudible.com`` do not. http is refused outright — every one of these
    hosts serves https, so a plain-http URL is either a downgrade attempt or a
    redirect target we should not be following.
    """
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower().rstrip(".")
    return any(host == suffix or host.endswith("." + suffix) for suffix in _SAMPLE_HOST_SUFFIXES)


# ---------------------------------------------------------------------------
# Home shelves
# ---------------------------------------------------------------------------

# The browse page's opening rows, keyed by genre NAME rather than id. Audible's
# category ids are per-storefront — of the 23 genre names the US and UK stores
# share, not one has the same id — so a hardcoded id silently returns an empty
# shelf on any store but the one it came from, including when a shed US request
# falls back to the UK.
_HOME_SHELVES: Tuple[Dict[str, str], ...] = (
    {"key": "bestsellers",  "title": "Top Sellers",                  "title_key": "audiobooks.server.topSellers",   "category": "",   "sort": "bestsellers"},
    {"key": "new",          "title": "New Releases",                 "title_key": "audiobooks.server.newReleases",  "category": "",   "sort": "newest"},
    {"key": "scifi",        "title": "Science Fiction & Fantasy",    "category": "Science Fiction & Fantasy",    "sort": "bestsellers"},
    {"key": "mystery",      "title": "Mystery, Thriller & Suspense", "category": "Mystery, Thriller & Suspense", "sort": "bestsellers"},
    {"key": "biographies",  "title": "Biographies & Memoirs",        "category": "Biographies & Memoirs",        "sort": "bestsellers"},
    {"key": "fiction",      "title": "Literature & Fiction",         "category": "Literature & Fiction",         "sort": "bestsellers"},
)


def _shelf_title(shelf: Dict[str, str]) -> str:
    """A home shelf's heading in the reader's language.

    Two rows are UI words and carry a catalog key; the rest are named after the
    Audible genre they show, which stays as the storefront names it.
    """
    key = shelf.get("title_key")
    return tr(key) if key else shelf["title"]


# One worker per shelf, capped. The client paces its own outbound calls, so this
# bounds concurrency at the request layer and nothing more.
_HOME_WORKERS = 4

# Each shelf is fetched deeper than it is shown, because de-duplication happens
# after the fetch: the same bestseller appears in several genres, and trimming
# repeats out of an exactly-sized shelf leaves a visibly short row.
_HOME_OVERFETCH = 3


# A language-filtered search reads this many full catalogue pages per page of
# results. A storefront returns its own language first and translations after,
# so the books in another language sit deep in the list: one page of 50 can
# hold none of them while the next three hold a dozen. Three is 150 results,
# cached like every catalogue call, and no deeper than a person page reads.
_LANGUAGE_SCAN_PAGES = 3


def create_audiobooks_blueprint() -> Blueprint:
    bp = Blueprint("audiobooks_api", __name__, url_prefix="/api/audiobooks")

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    @bp.route("/search", methods=["GET"])
    @requires("books.access")
    def search():
        """Search audiobooks, Audible first with an Apple fallback.

        ``type`` picks the field: keywords, title, author or narrator. The
        response reports which source answered so the UI can avoid promising
        narrator data that an Apple-sourced result does not carry.

        ``language`` (optional) keeps only books in that language, by each
        book's own catalogue language. Any spelling works: "de", "deu",
        "german", "Deutsch". A storefront mixes translations into its results,
        so a filtered search reads a window of three full catalogue pages to
        find enough of them. ``facets=1`` reads the same window without a
        language, so the ``languages`` counts are the same whichever language
        is chosen; the results are then the first ``limit`` of it.
        """
        query = (request.args.get("q") or "").strip()
        language = language_key(request.args.get("language"))
        if not query:
            return jsonify({"success": True, "query": "", "results": [], "source": "audible",
                            "language": language, "languages": [],
                            "complete": True, "has_more": False})

        search_type = (request.args.get("type") or "keywords").strip().lower()
        if search_type not in SEARCH_TYPES:
            search_type = "keywords"

        client = get_audiobook_client()
        marketplace = _marketplace()
        windowed = bool(language) or (request.args.get("facets") or "").strip().lower() in ("1", "true")
        complete, has_more = True, None
        if windowed:
            window = client.search_window(
                query,
                search_type=search_type,
                marketplace=marketplace,
                first_page=(_page() - 1) * _LANGUAGE_SCAN_PAGES + 1,
                pages=_LANGUAGE_SCAN_PAGES,
                sort=_sort(),
            )
            pool, source = window.items, window.source
            complete, has_more = window.complete, window.has_more
        else:
            pool, source = client.search_with_fallback(
                query,
                search_type=search_type,
                limit=_limit(20),
                marketplace=marketplace,
                page=_page(),
                sort=_sort(),
            )
        # Apple reports no language, so a filter there could only empty the
        # page. Its results come back whole and the response says the filter
        # did not apply.
        applies = source == "audible"
        if language and applies:
            items = [item for item in pool if language_matches(item.language, language)]
        elif windowed and not language:
            items = pool[:_limit(20)]
        else:
            items = pool
        results = _items(items)
        for payload in results:
            payload["language_key"] = language_key(payload.get("language"))
        return jsonify({
            "success": True,
            "query": query,
            "type": search_type,
            "page": _page(),
            "source": source,
            "results": results,
            "language": language,
            "language_applies": applies,
            "languages": language_facets(
                (item.language for item in pool) if applies else (), selected=language or None,
            ),
            # False when a catalogue page the window needed did not answer:
            # an empty filtered page then means "could not read it all", not
            # "nothing in this language"
            "complete": complete,
            "has_more": has_more,
            "storefront": marketplace,
            "storefront_language": language_key(marketplace_language(marketplace)),
            "language_storefronts": marketplaces_for_language(language) if language else [],
        })

    # ------------------------------------------------------------------
    # Single title
    # ------------------------------------------------------------------

    @bp.route("/book/<asin>", methods=["GET"])
    @requires("books.access")
    def book_detail(asin: str):
        """Full metadata for one ASIN."""
        item = get_audiobook_client().get_book(asin, marketplace=_marketplace())
        if item is None:
            return jsonify({"success": False, "error": f"No audiobook found for {asin}"}), 404
        return jsonify({"success": True, "book": _mark_owned([item.to_dict()])[0]})

    @bp.route("/similar/<asin>", methods=["GET"])
    @requires("books.access")
    def similar(asin: str):
        """Audible's own recommendations for an ASIN."""
        items = get_audiobook_client().get_similar(
            asin, limit=_limit(12), marketplace=_marketplace(),
        )
        return jsonify({"success": True, "asin": asin, "results": _items(items)})

    # ------------------------------------------------------------------
    # Series and people
    # ------------------------------------------------------------------

    @bp.route("/series", methods=["GET"])
    @requires("books.access")
    def series():
        """Every book in a series, in reading order.

        ``asin`` is the series ASIN off a product and makes the match exact;
        without it the series is matched on its name, which is looser.
        """
        name = (request.args.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "error": "name parameter is required"}), 400
        items = get_audiobook_client().get_series(
            name,
            series_asin=(request.args.get("asin") or "").strip() or None,
            limit=_limit(50),
            marketplace=_marketplace(),
        )
        return jsonify({"success": True, "series": name, "results": _items(items)})

    @bp.route("/author", methods=["GET"])
    @requires("books.access")
    def author():
        """An author's bibliography."""
        name = (request.args.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "error": "name parameter is required"}), 400
        items = get_audiobook_client().get_by_author(
            name, limit=_limit(30), marketplace=_marketplace(), sort=_sort("bestsellers"),
        )
        return jsonify({"success": True, "author": name, "results": _items(items)})

    @bp.route("/narrator", methods=["GET"])
    @requires("books.access")
    def narrator():
        """Everything a narrator has performed."""
        name = (request.args.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "error": "name parameter is required"}), 400
        items = get_audiobook_client().get_by_narrator(
            name, limit=_limit(30), marketplace=_marketplace(), sort=_sort("bestsellers"),
        )
        return jsonify({"success": True, "narrator": name, "results": _items(items)})

    @bp.route("/person", methods=["GET"])
    @requires("books.access")
    def person():
        """The grouped bibliography behind an author or narrator page.

        One request rather than the page assembling this itself: building it
        means paging the catalog three times and grouping the result, and that
        belongs on the side of the wire that already caches.
        """
        name = (request.args.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "error": "name parameter is required"}), 400

        role = (request.args.get("role") or "author").strip().lower()
        if role not in ("author", "narrator"):
            role = "author"

        profile = get_audiobook_client().get_person_profile(
            name, role=role, marketplace=_marketplace(),
        )
        # Only authors can be followed: a narrator has no "new release" of their
        # own, they appear on someone else's.
        #
        # Best effort on purpose. This is a catalogue page and the follow state
        # is a garnish on it, so an unreadable database costs the button its
        # highlight rather than costing the reader the whole page.
        watching = False
        if role == "author":
            try:
                watching = bool(get_audiobook_db().is_following(name, _profile()))
            except Exception as exc:                        # noqa: BLE001
                logger.debug("Could not read the follow state for %s: %s", name, exc)
        profile["watching"] = watching

        owned = _owned_asins()
        _mark_owned(profile.get("standalone") or [], owned)
        _mark_owned(profile.get("highlights") or [], owned)
        for entry in profile.get("series") or []:
            _mark_owned(entry.get("books") or [], owned)

        return jsonify({"success": True, "profile": profile})

    # ------------------------------------------------------------------
    # Shelves
    # ------------------------------------------------------------------

    @bp.route("/browse", methods=["GET"])
    @requires("books.access")
    def browse():
        """One shelf: the catalog sorted, optionally narrowed to a genre.

        ``category`` is a genre NAME. ``category_id`` is still accepted so an
        older bookmark keeps working, but ids do not survive a storefront
        change, which is why the UI sends names.
        """
        category = (request.args.get("category")
                    or request.args.get("category_id") or "").strip()
        items = get_audiobook_client().browse(
            category=category or None,
            sort=_sort("bestsellers"),
            limit=_limit(),
            marketplace=_marketplace(),
            page=_page(),
        )
        return jsonify({
            "success": True,
            "category": category,
            "sort": _sort("bestsellers"),
            "page": _page(),
            "results": _items(items),
        })

    @bp.route("/bestsellers", methods=["GET"])
    @requires("books.access")
    def bestsellers():
        """Top sellers, overall or within one genre."""
        items = get_audiobook_client().get_bestsellers(
            category=(request.args.get("category")
                      or request.args.get("category_id") or "").strip() or None,
            limit=_limit(),
            marketplace=_marketplace(),
        )
        return jsonify({"success": True, "results": _items(items)})

    @bp.route("/new-releases", methods=["GET"])
    @requires("books.access")
    def new_releases():
        """Newest first, overall or within one genre."""
        items = get_audiobook_client().get_new_releases(
            category=(request.args.get("category")
                      or request.args.get("category_id") or "").strip() or None,
            limit=_limit(),
            marketplace=_marketplace(),
        )
        return jsonify({"success": True, "results": _items(items)})

    @bp.route("/categories", methods=["GET"])
    @requires("books.access")
    def categories():
        """The genre tree, for real navigation rather than hardcoded search terms."""
        return jsonify({
            "success": True,
            "categories": get_audiobook_client().get_categories(marketplace=_marketplace()),
        })

    @bp.route("/home", methods=["GET"])
    @requires("books.access")
    def home():
        """The whole browse page in one round trip.

        Six shelves fetched concurrently instead of six sequential requests from
        the browser. The first item of the bestseller shelf is handed back
        separately as the hero so the page has something to paint immediately.

        A shelf that fails comes back empty rather than failing the request —
        five shelves and a hero is a page, a 500 is not.
        """
        client = get_audiobook_client()
        marketplace = _marketplace()
        per_shelf = _limit(20)

        def fetch(shelf: Dict[str, str]) -> Dict[str, Any]:
            try:
                items = client.browse(
                    category=shelf["category"] or None,
                    sort=shelf["sort"],
                    limit=min(50, per_shelf * _HOME_OVERFETCH),
                    marketplace=marketplace,
                )
            except Exception as exc:                       # noqa: BLE001
                logger.warning("home shelf %s failed: %s", shelf["key"], exc)
                items = []
            return {
                "key": shelf["key"],
                "title": shelf["title"],
                "title_key": shelf.get("title_key", ""),
                "category": shelf["category"],
                "sort": shelf["sort"],
                "items": items,
            }

        with ThreadPoolExecutor(max_workers=_HOME_WORKERS) as pool:
            fetched = list(pool.map(fetch, _HOME_SHELVES))

        # Trimmed here rather than in each fetch: a title can only be de-duplicated
        # against the shelves that were filled before it.
        trimmed = dedupe_across_shelves(
            [shelf["items"] for shelf in fetched], per_shelf,
        )
        shelves: List[Dict[str, Any]] = [
            {
                "key": shelf["key"],
                # named here, not in the worker: tr() reads the request language,
                # and a ThreadPoolExecutor thread starts with an empty contextvars
                # context, so a title resolved there would always come out English
                "title": _shelf_title(shelf),
                "category": shelf["category"],
                "sort": shelf["sort"],
                "results": _items(picked),
            }
            for shelf, picked in zip(fetched, trimmed, strict=True)
        ]

        hero: Optional[Dict[str, Any]] = None
        for shelf in shelves:
            if shelf["results"]:
                hero = shelf["results"][0]
                break
        return jsonify({"success": True, "hero": hero, "shelves": shelves})

    # ------------------------------------------------------------------
    # Wishlist
    # ------------------------------------------------------------------

    @bp.route("/wishlist", methods=["GET"])
    @requires("books.access")
    def wishlist():
        """Everything wanted, with counts and the state of the search worker.

        One request rather than a per-card lookup: a browse page renders well
        over a hundred covers, and asking "is this wishlisted" per card would be
        a hundred round trips to answer what one already answers.
        """
        db = get_audiobook_db()
        # an admin's view of every profile's books (#2640): who wants each, and
        # the same actions on their behalf (?profile_id= on each call)
        from .helpers import may_name_profile
        can_all = bool(may_name_profile(request))
        everyone = can_all and request.args.get("everyone") in ("1", "true", "yes")
        whose = None if everyone else _profile()
        items = db.get_wishlist(whose)
        if everyone:
            names = _profile_names()
            for item in items:
                item["profile_name"] = names.get(int(item.get("profile_id") or 0), "")
        payload = {
            "success": True,
            "items": items,
            "counts": db.wishlist_counts(whose),
            "everyone": everyone,
            "can_see_everyone": can_all,
        }
        if can_all:
            payload["household"] = _household(db, _profile())
        # books this profile asked an admin for (#2188), so they read Requested
        if _asks_first():
            from core.profile_context import get_current_profile_id
            payload["requested"] = _requested_asins(get_current_profile_id())
        try:
            from core.audiobook_wishlist_worker import schedule_status
            payload["worker"] = schedule_status()
        except Exception as exc:                            # noqa: BLE001
            logger.debug("Could not read the wishlist automation status: %s", exc)
            payload["worker"] = None
        return jsonify(payload)

    @bp.route("/wishlist", methods=["POST"])
    @requires("books.access")
    def wishlist_add():
        """Want a book.

        Takes only an ASIN and resolves the metadata server-side, so a row can
        never be stored from a payload the browser assembled — the wishlist is
        searched from what is in it, and a half-filled row would search for the
        wrong thing forever.

        ``narrator_mode`` is the one real choice: "exact" holds the download to
        the reading this ASIN is, "any" accepts another narrator's edition. It
        is never a list — a book is always exactly one narrator.
        """
        # a wanted book is grabbed by the wishlist pass, so wanting one is a
        # download. a profile that asks first files a request instead
        # (#2188); one that can't request books can't add one
        asks = _asks_first()
        denied = None if asks else _download_denied()
        if denied is not None:
            return denied

        body = request.get_json(silent=True) or {}
        asin = str(body.get("asin") or "").strip()
        if not asin:
            return jsonify({"success": False, "error": "asin is required"}), 400

        narrator_mode = str(body.get("narrator_mode") or "exact").strip().lower()
        if narrator_mode not in ("exact", "any"):
            narrator_mode = "exact"

        book = get_audiobook_client().get_book(asin, marketplace=_marketplace())
        if book is None:
            return jsonify({"success": False, "error": f"No audiobook found for {asin}"}), 404
        if asks:
            return _request_book(book.to_dict(), narrator_mode)

        added = get_audiobook_db().add_to_wishlist(
            book.to_dict(), narrator_mode=narrator_mode, profile_id=_profile(),
        )
        # Already on the list is a success from the caller's point of view: the
        # book is wanted either way, and a 409 would make the button look broken.
        return jsonify({
            "success": True, "added": added, "wishlisted": True,
            "narrator_mode": narrator_mode,
        })

    @bp.route("/wishlist/<asin>", methods=["PATCH"])
    @requires("books.access")
    def wishlist_update(asin: str):
        """Change how strictly a wanted book must match its narrator.

        Lives here rather than on the add route because adding is idempotent —
        re-adding must not rewrite a choice already made, and changing the
        choice must not reset the book's retry backoff.
        """
        body = request.get_json(silent=True) or {}

        # "look again": the way back from cancelled (never retried on its
        # own) and past the backoff on failed, keeping the narrator choice.
        if str(body.get("status") or "").strip().lower() == "wanted":
            changed = get_audiobook_db().retry_wishlist_entry(asin, _profile())
            if not changed:
                return jsonify({
                    "success": False,
                    "error": f"{asin} is not on the wishlist, or is not in a state that can be retried",
                }), 404
            return jsonify({"success": True, "status": "wanted"})

        narrator_mode = str(body.get("narrator_mode") or "").strip().lower()
        if narrator_mode not in ("exact", "any"):
            return jsonify({
                "success": False, "error": "narrator_mode must be 'exact' or 'any'",
            }), 400

        changed = get_audiobook_db().set_narrator_mode(asin, narrator_mode, _profile())
        if not changed:
            return jsonify({"success": False, "error": f"{asin} is not on the wishlist"}), 404
        return jsonify({"success": True, "narrator_mode": narrator_mode})

    @bp.route("/wishlist", methods=["DELETE"])
    @requires("books.access")
    def wishlist_clear():
        """Clear all books from the wishlist for this profile."""
        cleared = get_audiobook_db().clear_wishlist(_profile())
        return jsonify({"success": True, "cleared": cleared, "wishlisted": False})

    @bp.route("/wishlist/<asin>", methods=["DELETE"])
    @requires("books.access")
    def wishlist_remove(asin: str):
        """Stop wanting a book."""
        removed = get_audiobook_db().remove_from_wishlist(asin, _profile())
        return jsonify({"success": True, "removed": removed, "wishlisted": False})

    @bp.route("/wishlist/search", methods=["POST"])
    @requires("books.get", "download")
    def wishlist_search():
        """Run a wishlist pass right now.

        The same code path the background worker runs, so the manual button and
        the timer cannot drift apart. By default, manual searches pass force=True
        (due_only=False) to ensure items are checked even if within the 6-hour
        retry backoff.
        """
        from core.audiobook_wishlist_worker import run_pass

        # A pass grabs what it finds, so it is a download action.
        denied = _download_denied()
        if denied is not None:
            return denied

        body = request.get_json(silent=True) or {}
        # If "force" is explicitly specified as False, honour backoff; otherwise default manual search to force=True
        force = bool(body.get("force", True))

        try:
            summary = run_pass(due_only=not force)
        except Exception as exc:                            # noqa: BLE001
            logger.warning("Manual audiobook wishlist pass failed: %s", exc, exc_info=True)
            return jsonify({"success": False, "error": str(exc)}), 500
        return jsonify({"success": True, "summary": summary})

    @bp.route("/wishlist/<asin>/search", methods=["POST"])
    @requires("books.get", "download")
    def wishlist_search_book(asin: str):
        """Search and attempt to grab one specific wishlisted book immediately."""
        from core.audiobook_wishlist_worker import search_single_book

        denied = _download_denied()
        if denied is not None:
            return denied

        try:
            res = search_single_book(asin, profile_id=_profile())
            if not res.get("ok"):
                return jsonify({"success": False, "error": res.get("error", "Search failed")}), 404
            return jsonify({"success": True, "outcome": res.get("outcome")})
        except Exception as exc:                            # noqa: BLE001
            logger.warning("Targeted search for %s failed: %s", asin, exc, exc_info=True)
            return jsonify({"success": False, "error": str(exc)}), 500

    # ------------------------------------------------------------------
    # Watchlist — followed authors
    # ------------------------------------------------------------------

    @bp.route("/watchlist", methods=["GET"])
    @requires("books.access")
    def watchlist():
        """Authors, narrators and series being followed, newest release counts included."""
        return jsonify({"success": True,
                        "authors": get_audiobook_db().get_watchlist(_profile())})

    @bp.route("/watchlist", methods=["POST"])
    @requires("books.access")
    def watchlist_follow():
        """Follow an author, narrator or series so new releases get wishlisted.

        ``role`` is ``author`` (default), ``narrator`` or ``series``. ``since``
        is the cutoff and defaults to today: following an author means "tell me
        about the next one", not "queue the 88 they already wrote". Pass an
        earlier date deliberately to backfill, or ``backfill: true`` to take
        everything already out. A series followed with ``backfill`` is scanned
        right away, so the missing volumes are on the wishlist when this returns
        rather than after the next daily pass.
        """
        # following wishlists new releases, which the wishlist pass grabs
        denied = _download_denied()
        if denied is not None:
            return denied

        body = request.get_json(silent=True) or {}
        name = str(body.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "error": "name is required"}), 400
        role = _watch_role(body.get("role"))
        if role is None:
            return jsonify({"success": False, "error": "role must be author, narrator or series"}), 400

        since = str(body.get("since") or "")
        if body.get("backfill") and not since:
            since = _BACKFILL_SINCE

        db = get_audiobook_db()
        profile = _profile()
        followed = db.follow_author(
            name,
            profile_id=profile,
            cover_url=str(body.get("cover_url") or ""),
            since_date=since,
            role=role,
            series_asin=str(body.get("series_asin") or "") if role == "series" else "",
        )
        payload: Dict[str, Any] = {"success": True, "followed": followed, "watching": True}

        if followed and role == "series" and body.get("backfill"):
            from core.audiobook_watchlist import scan_author

            row = next((r for r in db.get_watchlist(profile)
                        if r["name"] == name and r["role"] == "series"), None)
            if row:
                result = scan_author(row, db=db, marketplace=_marketplace())
                payload["wishlisted"] = result["wishlisted"]
                payload["found"] = result["found"]
                if result["error"]:
                    payload["scan_error"] = result["error"]
        return jsonify(payload)

    @bp.route("/watchlist/<path:name>", methods=["PATCH"])
    @requires("books.access")
    def watchlist_update(name: str):
        """Change one follow's settings from its card."""
        body = request.get_json(silent=True) or {}
        role = _watch_role(body.get("role") or request.args.get("role"))
        if role is None:
            return jsonify({"success": False, "error": "role must be author, narrator or series"}), 400
        fields = {k: v for k, v in body.items()
                  if k in ("auto_wishlist", "narrator_mode", "since_date")}
        if not fields:
            return jsonify({"success": False, "error": "nothing to change"}), 400

        changed = get_audiobook_db().update_watchlist_author(
            name, profile_id=_profile(), role=role, **fields)
        return jsonify({"success": True, "changed": changed})

    @bp.route("/watchlist/<path:name>", methods=["DELETE"])
    @requires("books.access")
    def watchlist_unfollow(name: str):
        role = _watch_role(request.args.get("role"))
        if role is None:
            return jsonify({"success": False, "error": "role must be author, narrator or series"}), 400
        removed = get_audiobook_db().unfollow_author(name, _profile(), role=role)
        return jsonify({"success": True, "removed": removed, "watching": False})

    @bp.route("/watchlist/scan", methods=["POST"])
    @requires("books.get", "download")
    def watchlist_scan():
        """Check followed authors right now.

        The same code path the daily automation runs, so the button and the
        schedule cannot drift apart. Each author's own daily spacing still
        applies, so pressing it repeatedly does not re-check anyone.
        """
        from core.audiobook_watchlist import run_scan

        try:
            summary = run_scan(marketplace=_marketplace())
        except Exception as exc:                            # noqa: BLE001
            logger.warning("Manual audiobook author scan failed: %s", exc, exc_info=True)
            return jsonify({"success": False, "error": str(exc)}), 500
        return jsonify({"success": True, "summary": summary})

    # ------------------------------------------------------------------
    # Releases
    # ------------------------------------------------------------------

    @bp.route("/releases/<asin>", methods=["GET"])
    @requires("books.get", "download")
    def releases(asin: str):
        """What the configured indexers actually have for this book.

        Slow by nature — a real search fanning out to every indexer, paced by
        the shared throttle — so callers must treat it as a long request rather
        than a lookup.
        """
        from core.audiobook_release_search import search_all_sources

        book = get_audiobook_client().get_book(asin, marketplace=_marketplace())
        if book is None:
            return jsonify({"success": False, "error": f"No audiobook found for {asin}"}), 404

        narrator_mode = _narrator_mode_for(asin)

        try:
            found = search_all_sources(
                book.to_dict(), limit=_limit(25), narrator_mode=narrator_mode,
            )
        except Exception as exc:                            # noqa: BLE001
            logger.warning("Audiobook release search failed for %s: %s", asin, exc)
            return jsonify({"success": False, "error": str(exc)}), 502
        return jsonify({
            "success": True,
            "asin": asin,
            "narrator_mode": narrator_mode,
            "narrators": book.narrator_names,
            "releases": [release.to_dict() for release in found],
        })

    def _narrator_mode_for(asin: str) -> str:
        """The listener's narrator choice for a book, honoured everywhere.

        A book already on the wishlist carries the choice made when they wished
        for it; asking again from the detail page must not quietly widen it.
        """
        requested = str(request.args.get("narrator_mode") or "").strip().lower()
        if requested in ("exact", "any"):
            return requested
        stored = next(
            (row for row in get_audiobook_db().get_wishlist(_profile())
             if row["asin"] == asin),
            None,
        )
        return (stored or {}).get("narrator_mode") or "exact"

    @bp.route("/releases/<asin>/start", methods=["POST"])
    @requires("books.get", "download")
    def releases_start(asin: str):
        """Begin a search and hand back an id to poll.

        Same contract as the video side's /downloads/search/start: the modal
        renders what has arrived and polls for the rest, instead of sitting
        blank through three sequential fan-outs to every indexer.
        """
        from core.audiobook_search_job import start

        book = get_audiobook_client().get_book(asin, marketplace=_marketplace())
        if book is None:
            return jsonify({"success": False, "error": f"No audiobook found for {asin}"}), 404

        from core.audiobook_release_search import build_queries

        narrator_mode = _narrator_mode_for(asin)
        body = request.get_json(silent=True) or {}
        query = str(body.get("query") or "").strip() if isinstance(body, dict) else ""
        job_id = start(book.to_dict(), narrator_mode=narrator_mode, limit=_limit(25),
                       query=query)
        return jsonify({
            "success": True,
            "id": job_id,
            "asin": asin,
            "narrator_mode": narrator_mode,
            "narrators": book.narrator_names,
            # what the search box starts with: the query the automatic search
            # leads with, so editing it starts from what was actually sent
            "default_query": next(iter(build_queries(book.to_dict())), ""),
            # What the client should wait between polls. Matches video's cadence.
            "poll_ms": 1200,
        })

    @bp.route("/releases/poll", methods=["GET"])
    @requires("books.get", "download")
    def releases_poll():
        """The ranked pool so far for an in-flight search.

        Always the WHOLE list, never a delta: ranking is global, so a peer with
        the right narrator has to be able to land above a torrent found two
        queries earlier.
        """
        from core.audiobook_search_job import poll

        state = poll(request.args.get("id") or "")
        if state is None:
            # Expired or unknown. Not an error the user can act on — the client
            # just stops polling and keeps whatever it already rendered.
            return jsonify({"success": False, "expired": True}), 404
        return jsonify({"success": True, **state})

    @bp.route("/releases/poll", methods=["DELETE"])
    @requires("books.get", "download")
    def releases_cancel():
        """Stop caring about a search the user walked away from."""
        from core.audiobook_search_job import forget

        return jsonify({"success": True, "dropped": forget(request.args.get("id") or "")})

    @bp.route("/releases/contents", methods=["POST"])
    @requires("books.get", "download")
    def release_contents():
        """What is inside one release, before committing to it.

        A name and a size cannot tell an m4b apart from 87 mp3s plus somebody's
        discography. Takes the release payload the search already handed the
        client, so nothing has to be looked up again.

        Reads only. It fetches the .torrent or NZB the indexer already offers
        and decodes it in memory; nothing is enqueued and nothing is stored.
        """
        from core.audiobook_release_contents import contents_for

        body = request.get_json(silent=True) or {}
        release = body.get("release")
        if not isinstance(release, dict):
            return jsonify({"success": False, "error": "release is required"}), 400

        try:
            found = contents_for(release)
        except Exception as exc:                            # noqa: BLE001
            # A preview must never be the reason somebody cannot grab a book.
            logger.warning("Could not read release contents: %s", exc)
            return jsonify({"success": True, "files": [], "summary": {},
                            "note": "Could not read this release."})
        return jsonify({"success": True, **found})

    # ------------------------------------------------------------------
    # Library
    # ------------------------------------------------------------------

    @bp.route("/library", methods=["GET"])
    @device_playback
    @requires("books.access")
    def library():
        """Indexed local books and the most recent folder scan.

        a member gets the shelf, not the plumbing (#2201): title, people,
        series, cover and runtime. paths, files, where a book came from, how
        it was matched and the scan are the admin's, stripped here so the
        page can't leak what it doesn't draw."""
        from core.audiobook_library_scan import scan_status
        from core.audiobook_organizer import library_root

        db = get_audiobook_db()
        rows = db.get_library()
        if not is_admin_request():
            return jsonify({"success": True, "books": [_member_library_row(r) for r in rows]})
        history = db.library_download_history()
        for row in rows:
            row["download"] = history.get(row.get("download_id"))
            matched_cover = (row.get("catalog_book") or {}).get("cover_url")
            if matched_cover and not row.get("cover_url"):
                row["cover_url"] = matched_cover
            if not row.get("cover_url"):
                row["cover_url"] = url_for("audiobooks_api.library_cover", asin=row["asin"])
        return jsonify({
            "success": True, "books": rows,
            "total_bytes": sum(int(r.get("size_bytes") or 0) for r in rows),
            "root": library_root(), "scan": scan_status(db),
        })

    @bp.route("/library/<asin>/about", methods=["GET"])
    @device_playback
    @requires("books.access")
    def library_about(asin: str):
        """one library book's page for the players: the book, its blurb and
        rating when it's matched to the catalogue, the rest of its series in
        reading order and more by its author, all from your library. a slow
        or missing catalogue costs only the blurb."""
        from core.audiobook_about import build_about

        db = get_audiobook_db()
        row = db.get_library_entry(asin)
        if row is None:
            return jsonify({"success": False, "error": "Book not found"}), 404
        catalog = row.get("catalog_book") or None
        catalog_asin = str(row.get("catalog_asin") or "")
        if (not catalog and row.get("match_status") in _SETTLED_MATCHES
                and catalog_asin and not catalog_asin.startswith("local:")):
            try:
                found = get_audiobook_client().get_book(catalog_asin, marketplace=_marketplace())
                catalog = found.to_dict() if found else None
            except Exception as e:  # noqa: BLE001 - the page still has the shelf
                logger.debug("book about: catalogue lookup failed for %s: %s", catalog_asin, e)
                catalog = None
        return jsonify({"success": True, **build_about(row, db.get_library(), catalog, _member_library_row)})

    @bp.route("/library/<asin>/matches", methods=["GET"])
    @admin_only
    def library_matches(asin: str):
        from core.audiobook_library_matching import candidates_for, score_candidate
        from core.audiobook_library_metadata import ASIN_RE
        row = get_audiobook_db().get_library_entry(asin)
        if row is None:
            return jsonify({"success": False, "error": "Book not found"}), 404
        query = str(request.args.get("q") or "").strip()[:300]
        try:
            client = get_audiobook_client()
            if ASIN_RE.fullmatch(query):
                book = client.get_book(query.upper(), marketplace=_marketplace())
                candidates = [score_candidate(row.get("metadata_json") or row, book)] if book else []
            else:
                candidates = candidates_for(row, client, query=query or None,
                                            marketplace=_marketplace())
            return jsonify({"success": True, "candidates": candidates,
                            "scan_signature": row.get("scan_signature", ""),
                            "match_revision": row.get("match_revision", 0)})
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc)}), 503

    @bp.route("/library/<asin>/match", methods=["PATCH"])
    @admin_only
    def library_match(asin: str):
        from core.audiobook_library_matching import compact
        from core.audiobook_library_metadata import ASIN_RE
        db = get_audiobook_db()
        row = db.get_library_entry(asin)
        if row is None:
            return jsonify({"success": False, "error": "Book not found"}), 404
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({"success": False, "error": "Invalid match request"}), 400
        action = data.get("action")
        if action not in ("confirm", "ignore", "retry"):
            return jsonify({"success": False, "error": "Choose confirm, ignore or retry"}), 400
        if data.get("scan_signature") != row.get("scan_signature") or data.get("match_revision") != row.get("match_revision"):
            return jsonify({"success": False, "error": "This book changed. Refresh its matches before saving."}), 409
        selected = str(data.get("catalog_asin") or "").strip().upper()
        book = {}
        if action == "confirm":
            if not ASIN_RE.fullmatch(selected):
                return jsonify({"success": False, "error": "A valid Audible ASIN is required"}), 400
            try:
                result = get_audiobook_client().get_book(selected, marketplace=_marketplace())
            except Exception:
                result = None
            if result is None:
                return jsonify({"success": False, "error": "Could not verify that catalogue edition. Try again later."}), 503
            book = compact(result)
            if book.get("asin") != selected or book.get("source") not in (None, "audible"):
                return jsonify({"success": False, "error": "The catalogue returned a different edition"}), 400
        ok = db.apply_library_match(asin, signature=data["scan_signature"], revision=data["match_revision"],
            status="confirmed" if action == "confirm" else "ignored" if action == "ignore" else "unmatched",
            catalog_asin=selected if action == "confirm" else "", book=book, manual=True,
            evidence=["Edition confirmed by you" if action == "confirm" else "Kept unmatched by you" if action == "ignore" else "Automatic matching requested"])
        if not ok:
            return jsonify({"success": False, "error": "The book changed while saving. Refresh and try again."}), 409
        if action == "retry":
            db.update_library_entry(asin, match_checked_at=0)
        if action == "confirm":
            # The confirmed edition may be one the wishlist is still hunting.
            db.mark_owned_wishlist_done()
        return jsonify({"success": True, "book": db.get_library_entry(asin)})

    @bp.route("/library/<asin>/cover", methods=["GET"])
    @device_playback
    @requires("books.access")
    def library_cover(asin: str):
        row = get_audiobook_db().get_library_entry(asin)
        cover = _library_cover(row) if row else None
        if cover is not None:
            return send_file(cover, conditional=True, max_age=3600)
        if row:
            from io import BytesIO
            from pathlib import Path
            from core.audiobook_organizer import root_for
            from core.audiobook_library_metadata import embedded_cover
            path = Path(row.get("path") or "").resolve()
            if root_for(path) is not None:
                art = embedded_cover(path)
                if art:
                    return send_file(BytesIO(art[0]), mimetype=art[1], max_age=3600)
        return jsonify({"success": False, "error": "No local cover"}), 404

    @bp.route("/library/<asin>", methods=["DELETE"])
    @admin_only
    def library_delete(asin: str):
        """Remove one book from disk and from the record.

        The folder goes to the recycle bin rather than being unlinked, so a
        mistake is recoverable for as long as the keep window allows. Ownership
        is removed only after the disk operation succeeds.
        """
        db = get_audiobook_db()
        row = db.get_library_entry(asin)
        if row is None:
            return jsonify({"success": False, "error": "Not in your library"}), 404

        from core.audiobook_recycle import discard

        from pathlib import Path
        from core.audiobook_organizer import root_for
        path = Path(str(row.get("path") or "")).resolve()
        root = root_for(path)
        if root is None:
            return jsonify({"success": False, "error": "This book is outside your audiobook folders."}), 400
        targets = [path]
        if row.get("file_scope") == "files":
            targets = [Path(p).resolve() for p in row.get("file_paths") or [str(path)]]
            if any(p == root or not p.is_relative_to(root) or p.is_dir() for p in targets):
                return jsonify({"success": False, "error": "The selected audio files are outside this library."}), 400
        outcomes = []
        for target in targets:
            outcome = discard(str(target), reason="deleted from the library")
            outcomes.append(outcome)
            if not outcome.get("ok"):
                return jsonify({"success": False, "error": (outcome.get("error") or "Could not delete this book.") + " Some files may already be in the recycle bin; scan to refresh."}), 400
        outcome = {"ok": True, "permanent": any(o.get("permanent") for o in outcomes)}
        db.remove_from_library(asin)
        return jsonify({
            "success": True,
            "recycled": bool(outcome.get("ok") and not outcome.get("permanent")),
            "permanent": bool(outcome.get("permanent")),
            "error": outcome.get("error", ""),
        })

    @bp.route("/library/recycle", methods=["GET"])
    @admin_only
    def library_recycle():
        """What is still recoverable, and for how long."""
        from core.audiobook_recycle import keep_days, list_bin

        return jsonify({"success": True, "entries": list_bin(), "keep_days": keep_days()})

    @bp.route("/library/recycle/<path:name>", methods=["POST"])
    @admin_only
    def library_restore(name: str):
        from core.audiobook_recycle import restore

        outcome = restore(name)
        status = 200 if outcome.get("ok") else 400
        return jsonify({"success": bool(outcome.get("ok")),
                        "restored_to": outcome.get("restored_to", ""),
                        "error": outcome.get("error", "")}), status

    @bp.route("/library/recycle/<path:name>", methods=["DELETE"])
    @admin_only
    def library_purge_one(name: str):
        """Erase one recycled book now, without waiting for the keep window."""
        from core.audiobook_recycle import purge_entry

        outcome = purge_entry(name)
        status = 200 if outcome.get("ok") else 400
        return jsonify({"success": bool(outcome.get("ok")),
                        "error": outcome.get("error", "")}), status

    @bp.route("/library/recycle", methods=["DELETE"])
    @admin_only
    def library_empty_bin():
        """Erase everything in the bin now."""
        from core.audiobook_recycle import empty_bin

        summary = empty_bin()
        return jsonify({"success": True, **summary})

    # ------------------------------------------------------------------
    # Blocklist
    # ------------------------------------------------------------------

    @bp.route("/blocklist", methods=["GET"])
    @requires("books.access")
    def blocklist():
        """Releases that will never be offered or grabbed again."""
        return jsonify({"success": True,
                        "blocked": get_audiobook_db().get_blocklist(_profile())})

    @bp.route("/blocklist", methods=["POST"])
    @requires("books.get", "download")
    def blocklist_add():
        """Block one release.

        The RELEASE, never the book: the book stays wanted, this says only
        that one posting of it is no good.
        """
        body = request.get_json(silent=True) or {}
        release = body.get("release")
        if not isinstance(release, dict):
            return jsonify({"success": False, "error": "release is required"}), 400

        blocked = get_audiobook_db().block_release(
            release,
            asin=str(body.get("asin") or ""),
            book_title=str(body.get("book_title") or ""),
            reason=str(body.get("reason") or "Blocked by hand"),
            profile_id=_profile(),
        )
        return jsonify({"success": True, "blocked": blocked})

    @bp.route("/blocklist/<path:key>", methods=["DELETE"])
    @requires("books.access")
    def blocklist_remove(key: str):
        return jsonify({"success": True,
                        "removed": get_audiobook_db().unblock_release(key, _profile())})

    @bp.route("/blocklist", methods=["DELETE"])
    @requires("books.access")
    def blocklist_clear():
        return jsonify({"success": True,
                        "removed": get_audiobook_db().clear_blocklist(_profile())})

    @bp.route("/grab", methods=["POST"])
    @requires("books.get", "download")
    def grab():
        """Send one chosen release to the download client.

        The release is passed back as the client received it rather than being
        re-searched: re-running the search to find "the same" release would race
        against the indexer and could grab something else entirely.
        """
        from core.audiobook_grab import grab_release

        # Same switch music and video answer to. A profile with downloads off
        # could reach this route and spend the download client, because nothing
        # here had ever asked.
        denied = _download_denied()
        if denied is not None:
            return denied

        body = request.get_json(silent=True) or {}
        release = body.get("release")
        if not isinstance(release, dict):
            return jsonify({"success": False, "error": "release is required"}), 400

        # Resolved NOW, while the catalogue is answering, and stored with the
        # download. The import needs the series and narrator to shelve the book
        # and the runtime to check it is whole, and by then Audible may be
        # shedding load or the title may be gone.
        asin_for_book = str(body.get("asin") or "").strip()
        book_payload = None
        if asin_for_book:
            found = get_audiobook_client().get_book(asin_for_book, marketplace=_marketplace())
            if found is not None:
                book_payload = found.to_dict()

        # Already on disk. The library table is written on every import and was
        # never read back, so nothing stopped a book being fetched twice.
        if asin_for_book and get_audiobook_db().is_owned(asin_for_book):
            if not body.get("force"):
                return jsonify({
                    "success": False,
                    "owned": True,
                    "error": "That book is already in your library. Send force to grab it anyway.",
                }), 409

        result = grab_release(release)
        if not result.get("ok"):
            return jsonify({"success": False, "error": result.get("error") or "Grab failed"}), 502

        from core.audiobook_grab import record_grab

        ref = str(result.get("ref") or "")
        record_grab(
            get_audiobook_db(),
            asin=str(body.get("asin") or "").strip(),
            ref=ref,
            # Torrents and NZBs are one job, so the handle IS the ref. A Soulseek
            # folder is many transfers and carries its own.
            client_ref=str(result.get("client_ref") or ref),
            client_instance=str(result.get("client_instance") or ""),
            release=release,
            title=str(body.get("title") or ""),
            author=str(body.get("author") or ""),
            cover_url=str(body.get("cover_url") or ""),
            book=_stored_book(book_payload) if book_payload else None,
            profile_id=_profile(),
        )
        return jsonify({"success": True, "ref": ref, "adopted": bool(result.get("adopted"))})

    def _adopt_has_no_audio(source, client_ref, files):
        """a FINISHED download whose files on disk hold no audio. anything we
        can't see yet (still downloading, path not mapped) is let through and
        the monitor judges it once it lands."""
        from core.audiobook_completeness import _AUDIO_EXTENSIONS, has_files_but_no_audio
        if source == "soulseek":
            names = [str(f) for f in (files or []) if f]
            return bool(names) and not any(
                os.path.splitext(n.replace("\\", "/"))[1].lower() in _AUDIO_EXTENSIONS for n in names)
        try:
            from core.audiobook_download_monitor import _get_status, _resolve_path, normalize_state
            status = _get_status(source, client_ref)
            if status is None or normalize_state(status) != "completed":
                return False
            reported = (getattr(status, "content_path", None) or getattr(status, "save_path", None)
                        or getattr(status, "path", None))
            resolved = _resolve_path(reported) if reported else None
            return bool(resolved) and has_files_but_no_audio(resolved)
        except Exception as exc:                            # noqa: BLE001
            logger.debug("Could not look inside %s %s before adopting: %s", source, client_ref, exc)
            return False

    @bp.route("/adopt", methods=["POST"])
    @requires("books.get", "download")
    def adopt():
        """Match & import from the clients tab: follow a torrent or NZB that is
        already in the download client, as if it had been grabbed here.

        Body: {source: torrent|usenet, client_ref, asin, release_title,
        size_bytes}, or for a soulseek folder {source: soulseek, username,
        files: [remote filename, ...], asin, ...}. Writes the same records a
        grab writes, so the monitor imports it once the client says it is
        complete.
        """
        denied = _download_denied()
        if denied is not None:
            return denied

        from core.audiobook_grab import record_grab

        body = request.get_json(silent=True) or {}
        source = str(body.get("source") or "").lower()
        client_ref = str(body.get("client_ref") or "").strip()
        if source == "soulseek":
            # the transfers are already in slskd: pack them the way a soulseek
            # grab does, so the same status / landing-path code follows them
            from core.client_match import soulseek_job
            files = [str(f) for f in (body.get("files") or []) if f]
            username = str(body.get("username") or "").strip()
            client_ref = soulseek_job(username, files) if username and files else ""
        asin = str(body.get("asin") or "").strip()
        if source not in ("torrent", "usenet", "soulseek") or not client_ref:
            return jsonify({"success": False, "error": "Missing the download to match."}), 400
        if not asin:
            return jsonify({"success": False, "error": "Pick the book this download is."}), 400

        book = get_audiobook_client().get_book(asin, marketplace=_marketplace())
        if book is None:
            return jsonify({"success": False, "error": f"No audiobook found for {asin}"}), 404

        # an ebook in the audiobook category matched fine, showed as claimed,
        # and then sat "importing" forever because there was nothing to play
        if _adopt_has_no_audio(source, client_ref, body.get("files")):
            return jsonify({
                "success": False,
                "no_audio": True,
                "error": "There's no audio in this download (it looks like an ebook), "
                         "so it can't be imported as an audiobook.",
            }), 409

        db = get_audiobook_db()
        if db.is_owned(asin) and not body.get("force"):
            return jsonify({
                "success": False,
                "owned": True,
                "error": "That book is already in your library. Send force to import it anyway.",
            }), 409
        # torrent refs are info-hashes, which clients report in either case.
        # a soulseek folder gets a short stable id; its transfers ride in
        # client_ref, the same split a soulseek grab makes
        import hashlib
        ref = (f"slsk:{hashlib.sha1(client_ref.encode()).hexdigest()[:16]}" if source == "soulseek"
               else client_ref.lower() if source == "torrent" else client_ref)
        stored = client_ref if source == "soulseek" else ref
        if any(str(row.get("client_id") or "").lower() == stored.lower()
               for row in db.get_downloads(active_only=True)):
            return jsonify({"success": False,
                            "error": "SoulSync is already following this download."}), 409

        book_payload = book.to_dict()
        record_grab(
            db,
            asin=asin,
            ref=ref,
            client_ref=stored,
            release={"protocol": source,
                     "title": str(body.get("release_title") or ""),
                     "size_bytes": int(body.get("size_bytes") or 0)},
            title=str(book_payload.get("title") or ""),
            author=str((book_payload.get("author_names") or [""])[0]),
            cover_url=str(book_payload.get("cover_url") or ""),
            book=_stored_book(book_payload),
            profile_id=_profile(),
        )
        return jsonify({"success": True, "ref": ref})

    @bp.route("/downloads", methods=["GET"])
    @requires("books.get", "download")
    def downloads():
        """Everything grabbed, in flight or finished.

        Its own list, not the music Downloads page: an audiobook is one release
        that becomes a folder of chapters, which the music page's per-track view
        has nowhere sensible to put.
        """
        db = get_audiobook_db()
        payload = {
            "success": True,
            "downloads": db.get_downloads(
                active_only=request.args.get("active") in ("1", "true", "yes"),
            ),
        }
        try:
            from core.audiobook_download_monitor import get_monitor
            payload["monitor"] = get_monitor().status()
        except Exception as exc:                            # noqa: BLE001
            logger.debug("Could not read the download monitor status: %s", exc)
            payload["monitor"] = None
        return jsonify(payload)

    # ------------------------------------------------------------------
    # Sample proxy
    # ------------------------------------------------------------------

    @bp.route("/sample-proxy", methods=["GET"])
    @requires("books.access")
    def sample_proxy():
        """Stream an audio preview through the server, with range support.

        Samples are hosted on Audible and Apple CDNs that do not send CORS
        headers, so an <audio> element pointed straight at one can fail in the
        browser. This forwards the Range header so seeking within a preview
        still works.

        The target host is checked against the preview allowlist. Anything else
        is a 400 — this endpoint must never become a general-purpose fetcher
        reachable from the web UI.
        """
        target = (request.args.get("url") or "").strip()
        if not target:
            return jsonify({"success": False, "error": "url parameter is required"}), 400
        if not is_allowed_sample_url(target):
            logger.warning("sample-proxy refused a disallowed URL: %s", target[:120])
            return jsonify({"success": False, "error": "URL host is not an allowed preview host"}), 400

        headers = {"User-Agent": "SoulSync/1.0"}
        if "Range" in request.headers:
            headers["Range"] = request.headers["Range"]

        try:
            upstream = requests.get(
                target, headers=headers, stream=True,
                timeout=_PROXY_TIMEOUT, allow_redirects=False,
            )
        except Exception as exc:                            # noqa: BLE001
            logger.warning("sample-proxy fetch failed for %s: %s", target[:120], exc)
            return jsonify({"success": False, "error": "Failed to fetch sample"}), 502

        # Redirects are not followed: the allowlist checked the URL we were
        # given, and a 302 could point anywhere. The CDNs serve samples directly.
        if upstream.status_code in (301, 302, 303, 307, 308):
            upstream.close()
            return jsonify({"success": False, "error": "Sample host redirected"}), 502
        if upstream.status_code >= 400:
            status = upstream.status_code
            upstream.close()
            return jsonify({"success": False, "error": f"Sample host returned {status}"}), 502

        def stream():
            try:
                for chunk in upstream.iter_content(chunk_size=_PROXY_CHUNK):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()

        passthrough = {}
        for header in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
            if header in upstream.headers:
                passthrough[header] = upstream.headers[header]
        passthrough.setdefault("Content-Type", "audio/mpeg")
        passthrough.setdefault("Accept-Ranges", "bytes")
        passthrough["Cache-Control"] = "public, max-age=86400"

        return Response(stream(), status=upstream.status_code, headers=passthrough)

    return bp
