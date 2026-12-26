"""Music news: stories from music sites' rss and atom feeds, and the ones about
your artists.

feeds: a curated list in groups (major, indie, hip-hop and so on, every url
checked live when it went in) plus whatever an admin adds. each feed keeps its
own etag / last-modified, so an unchanged feed answers 304 and costs nothing,
and its own backoff: a feed that fails waits 3 h, then 6, 12, up to 24, with a
bit of jitter so they don't all come back at once. one broken feed never stops
the rest, and its stories stay ("showing cached stories").

stories: title, link, a short plain-text summary, an image, the date and the
feed's categories. never the article itself, the link goes to the site. kept 30
days, capped at MAX_ARTICLES rows.

matching, per profile: your watchlist, the artists you play most, and the
artists with a release of their own in your library (lib2, with their aliases).
title word n-grams, so "Air" never matches inside "Airbnb". a name that's one
word or only common words ("Yes", "Tool", "The National", "Beach House") only
counts when the feed's categories name it, or the text names it as a proper
noun standing on its own with music words around it ("Tool announce a tour",
not "the best tool for the job", not "The National Guard").

the inbox gets the stories about your watchlist and the artists you play most
(core/discovery/inbox.py, artist_news), with its unread / saved / dismissed
states. library-only matches stay on the News page, a big library would bury
the inbox otherwise.

everything that touches the network runs on the news worker's thread, never a
request: routes read what's stored.
"""

from __future__ import annotations

import hashlib
import html
import json
import random
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from utils.logging_config import get_logger
from core.i18n import tr

logger = get_logger("discovery.news")

KEEP_DAYS = 30
MAX_ARTICLES = 15000
MAX_ITEMS_PER_FEED = 100
MAX_CATEGORIES = 20
SUMMARY_CHARS = 280
MAX_FEED_BYTES = 5 * 1024 * 1024
FETCH_TIMEOUT = 15
CHECK_EVERY_S = 90 * 60          # a feed that answered is asked again in 90 min
BACKOFF_BASE_S = 3 * 3600        # one that failed waits 3 h, doubling
BACKOFF_MAX_S = 24 * 3600        # up to a day
TICK_S = 15 * 60                 # the worker looks for due feeds this often
FULL_MATCH_EVERY_S = 3 * 3600    # a watchlist change is picked up by then
IMAGE_LOOKUPS = 24               # og:image page fetches per run, at most
IMAGE_LOOKUP_DAYS = 3            # only for stories this fresh
IMAGE_LOOKUP_BUDGET_S = 60
IMAGE_PAGE_BYTES = 300 * 1024
TOP_PLAYED = 50
UA = "SoulSync (music news)"

GROUPS: Dict[str, str] = {
    "major": "Major",
    "indie": "Indie",
    "hip-hop": "Hip-hop & R&B",
    "pop": "Pop",
    "electronic": "Electronic",
    "rock": "Rock & punk",
    "metal": "Metal",
    "country": "Country & roots",
    "jazz": "Jazz",
    "classical": "Classical",
    "latin": "Latin",
    "live": "Live",
    "industry": "Industry",
    "custom": "Added by you",
}

# GROUPS is the English source (and stable ids); the labels the API hands the
# page are translated at serialization time, in the request's language.
GROUP_LABEL_KEYS: Dict[str, str] = {
    "major": "news.feeds.groupMajor",
    "indie": "news.feeds.groupIndie",
    "hip-hop": "news.feeds.groupHipHop",
    "pop": "news.feeds.groupPop",
    "electronic": "news.feeds.groupElectronic",
    "rock": "news.feeds.groupRockPunk",
    "metal": "news.feeds.groupMetal",
    "country": "news.feeds.groupCountryRoots",
    "jazz": "news.feeds.groupJazz",
    "classical": "news.feeds.groupClassical",
    "latin": "news.feeds.groupLatin",
    "live": "news.feeds.groupLive",
    "industry": "news.feeds.groupIndustry",
    "custom": "news.feeds.groupCustom",
}


def group_label(group: str) -> str:
    """A group's label in the request's language; an unknown group keeps its id."""
    key = GROUP_LABEL_KEYS.get(group)
    return tr(key) if key else GROUPS.get(group, group)

# every one of these answered valid rss on Dec 2 2026 with stories from the
# last few weeks. the ones that didn't (404, 403, html, a dead feed, broken
# xml) aren't here. urls are where each feed lands after its redirects.
DEFAULT_FEEDS: Tuple[Tuple[str, str, str], ...] = (
    ("major", "Consequence", "https://consequence.net/feed/"),
    ("major", "NME", "https://www.nme.com/feed"),
    ("major", "NPR Music", "https://feeds.npr.org/1039/rss.xml"),
    ("major", "Pitchfork", "https://pitchfork.com/feed/feed-news/rss"),
    ("major", "Rolling Stone", "https://www.rollingstone.com/music/music-news/feed/"),
    ("major", "The Guardian", "https://www.theguardian.com/music/rss"),
    ("major", "Billboard", "https://www.billboard.com/c/music/music-news/feed/"),
    ("major", "SPIN", "https://www.spinmagazine.com/feed/"),
    ("major", "Variety", "https://variety.com/v/music/feed/"),
    ("major", "uDiscover Music", "https://www.udiscovermusic.com/feed/"),
    ("major", "Uproxx", "https://uproxx.com/music/feed/"),
    ("major", "American Songwriter", "https://americansongwriter.com/feed/"),
    ("major", "Clash", "https://www.clashmusic.com/feed/"),
    ("indie", "Stereogum", "https://stereogum.com/feed"),
    ("indie", "BrooklynVegan", "https://www.brooklynvegan.com/feed/"),
    ("indie", "Gorilla vs. Bear", "https://www.gorillavsbear.net/feed/"),
    ("indie", "Atwood Magazine", "https://atwoodmagazine.com/feed/"),
    ("indie", "The Quietus", "https://thequietus.com/feed/"),
    ("indie", "musicOMH", "https://www.musicomh.com/feed"),
    ("indie", "Treble", "https://www.treblezine.com/feed/"),
    ("indie", "Paste", "https://www.pastemagazine.com/music/feed"),
    ("indie", "Stereofox", "https://www.stereofox.com/feed/"),
    ("indie", "The FADER", "https://www.thefader.com/feed.rss"),
    ("indie", "Bandcamp Daily", "https://daily.bandcamp.com/feed"),
    ("hip-hop", "XXL", "https://www.xxlmag.com/feed/"),
    ("hip-hop", "Hip-Hop Wired", "https://hiphopwired.com/feed/"),
    ("hip-hop", "VIBE", "https://www.vibe.com/feed/"),
    ("hip-hop", "The Source", "https://thesource.com/feed/"),
    ("hip-hop", "AllHipHop", "https://allhiphop.com/feed/"),
    ("hip-hop", "Ambrosia for Heads", "https://ambrosiaforheads.com/feed/"),
    ("hip-hop", "Billboard R&B/Hip-Hop", "https://www.billboard.com/c/music/rb-hip-hop/feed/"),
    ("pop", "Billboard Pop", "https://www.billboard.com/c/music/pop/feed/"),
    ("pop", "Headline Planet", "https://headlineplanet.com/home/feed/"),
    ("pop", "That Grape Juice", "https://thatgrapejuice.net/feed/"),
    ("pop", "Soompi", "https://www.soompi.com/feed"),
    ("pop", "Koreaboo", "https://www.koreaboo.com/feed/"),
    ("electronic", "Dancing Astronaut", "https://dancingastronaut.com/feed/"),
    ("electronic", "EDM Sauce", "https://www.edmsauce.com/feed/"),
    ("electronic", "Mixmag", "https://mixmag.net/rss.xml"),
    ("electronic", "DJ Mag", "https://djmag.com/feed"),
    ("electronic", "EDM.com", "https://edm.com/feed/"),
    ("electronic", "Magnetic Magazine", "https://magneticmag.com/feed/"),
    ("electronic", "Electronic Groove", "https://electronicgroove.com/feed/"),
    ("rock", "Louder", "https://www.loudersound.com/feeds.xml"),
    ("rock", "Alternative Press", "https://www.altpress.com/feed/"),
    ("rock", "Ultimate Classic Rock", "https://ultimateclassicrock.com/feed/"),
    ("rock", "Punktastic", "https://www.punktastic.com/feed/"),
    ("rock", "Dying Scene", "https://dyingscene.com/feed/"),
    ("rock", "Glide", "https://glidemagazine.com/feed.xml"),
    ("metal", "Metal Injection", "https://metalinjection.net/feed"),
    ("metal", "MetalSucks", "https://www.metalsucks.net/feed/"),
    ("metal", "Blabbermouth", "https://blabbermouth.net/feed"),
    ("metal", "Decibel", "https://www.decibelmagazine.com/feed/"),
    ("metal", "Angry Metal Guy", "https://www.angrymetalguy.com/feed/"),
    ("metal", "Loudwire", "https://loudwire.com/feed/"),
    ("metal", "Revolver", "https://www.revolvermag.com/feed"),
    ("country", "Saving Country Music", "https://savingcountrymusic.com/feed/"),
    ("country", "The Boot", "https://theboot.com/feed/"),
    ("country", "Taste of Country", "https://tasteofcountry.com/feed/"),
    ("country", "No Depression", "https://nodepression.org/rss/"),
    ("jazz", "Jazz Journal", "https://jazzjournal.co.uk/feed/"),
    ("jazz", "JazzTimes", "https://www.jazztimes.com/feed/"),
    ("jazz", "Jazzfuel", "https://jazzfuel.com/feed/"),
    ("jazz", "Jazz Weekly", "https://jazzweekly.com/feed/"),
    ("classical", "Slipped Disc", "https://slippedisc.com/feed/"),
    ("classical", "I Care If You Listen", "https://icareifyoulisten.com/feed/"),
    ("classical", "OperaWire", "https://operawire.com/feed/"),
    ("latin", "Billboard Latin", "https://www.billboard.com/c/music/latin/feed/"),
    ("latin", "Remezcla", "https://remezcla.com/feed/"),
    ("live", "JamBase", "https://www.jambase.com/feed"),
    ("live", "The AU Review", "https://www.theaureview.com/feed/"),
    ("industry", "Music Business Worldwide", "https://www.musicbusinessworldwide.com/feed/"),
)


# ── storage ─────────────────────────────────────────────────────────────────

_ensured: set = set()
_ensure_lock = threading.Lock()


def ensure_tables(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS news_feeds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        url TEXT NOT NULL UNIQUE, name TEXT NOT NULL, grp TEXT NOT NULL DEFAULT 'custom',
        enabled INTEGER NOT NULL DEFAULT 1, builtin INTEGER NOT NULL DEFAULT 0,
        etag TEXT, last_modified TEXT, fetched_at REAL, ok_at REAL,
        next_try_at REAL NOT NULL DEFAULT 0, fails INTEGER NOT NULL DEFAULT 0,
        last_error TEXT, added_at REAL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS news_articles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        feed_id INTEGER NOT NULL, guid_key TEXT NOT NULL,
        title TEXT NOT NULL, link TEXT NOT NULL, summary TEXT, image TEXT,
        image_checked INTEGER NOT NULL DEFAULT 0, categories TEXT NOT NULL DEFAULT '[]',
        published REAL NOT NULL, dated INTEGER NOT NULL DEFAULT 1, fetched_at REAL NOT NULL,
        UNIQUE (feed_id, guid_key))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_news_articles_published ON news_articles (published)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_news_articles_feed ON news_articles (feed_id, published)")
    conn.execute("""CREATE TABLE IF NOT EXISTS news_matches (
        profile_id INTEGER NOT NULL, article_id INTEGER NOT NULL, artist_key TEXT NOT NULL,
        artist_name TEXT NOT NULL, artist_id INTEGER, reason TEXT NOT NULL,
        ids TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (profile_id, article_id, artist_key))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_news_matches_article ON news_matches (article_id)")
    seed_defaults(conn)


def seed_defaults(conn) -> None:
    """the curated feeds, once each. a built-in someone turned off stays off,
    and one that left the list goes (with its stories)."""
    now = time.time()
    conn.executemany(
        "INSERT OR IGNORE INTO news_feeds (url, name, grp, enabled, builtin, added_at) VALUES (?, ?, ?, 1, 1, ?)",
        [(url, name, grp, now) for grp, name, url in DEFAULT_FEEDS])
    # a built-in whose name or group changed in the list follows it
    conn.executemany("UPDATE news_feeds SET name = ?, grp = ? WHERE url = ? AND builtin = 1",
                     [(name, grp, url) for grp, name, url in DEFAULT_FEEDS])
    keep = [url for _g, _n, url in DEFAULT_FEEDS]
    marks = ",".join("?" for _ in keep)
    gone = [r[0] for r in conn.execute(
        f"SELECT id FROM news_feeds WHERE builtin = 1 AND url NOT IN ({marks})", keep)]
    for feed_id in gone:
        _drop_feed(conn, feed_id)


def _drop_feed(conn, feed_id: int) -> None:
    conn.execute("DELETE FROM news_matches WHERE article_id IN (SELECT id FROM news_articles WHERE feed_id = ?)",
                 (feed_id,))
    conn.execute("DELETE FROM news_articles WHERE feed_id = ?", (feed_id,))
    conn.execute("DELETE FROM news_feeds WHERE id = ?", (feed_id,))


def _connect(database):
    conn = database._get_connection()
    key = str(getattr(database, "database_path", id(database)))
    if key not in _ensured:
        with _ensure_lock:
            if key not in _ensured:
                ensure_tables(conn)
                conn.commit()
                _ensured.add(key)
    return conn


class _conn:
    """a connection that's closed on the way out, not just committed"""

    def __init__(self, database):
        self.database = database

    def __enter__(self):
        self.c = _connect(self.database)
        return self.c

    def __exit__(self, kind, exc, tb):
        try:
            if kind is None:
                self.c.commit()
            else:
                self.c.rollback()
        finally:
            self.c.close()
        return False


# ── text ────────────────────────────────────────────────────────────────────

class _Text(HTMLParser):
    """the words of an html fragment, and its first real image"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.images: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "iframe", "noscript"):
            self._skip += 1
        elif tag == "img" and len(self.images) < 5:
            a = dict(attrs)
            src = a.get("src") or a.get("data-src") or ""
            if src and a.get("width") not in ("1", "0") and a.get("height") not in ("1", "0"):
                self.images.append(src)
        elif tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "iframe", "noscript") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_text(fragment: Any) -> Tuple[str, List[str]]:
    """(plain text, the first few image srcs) of an html fragment"""
    raw = str(fragment or "")
    if "<" not in raw and "&" not in raw:
        return re.sub(r"\s+", " ", raw).strip(), []
    p = _Text()
    try:
        p.feed(raw)
        p.close()
    except Exception:  # noqa: BLE001 - broken html still has words
        return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html.unescape(raw))).strip(), []
    return re.sub(r"\s+", " ", "".join(p.parts)).strip(), p.images


_BOILERPLATE = (
    re.compile(r"\s*The post .{1,300}? appeared first on .{1,120}?\.?\s*$", re.S),
    re.compile(r"\s*(Continue reading|Read more|Read the full story)\b.{0,80}$", re.I),
    re.compile(r"\s*\[(…|\.\.\.|&#8230;)\]\s*$"),
)


def summarize(text: str, limit: int = SUMMARY_CHARS) -> str:
    """a short plain summary: wordpress's "the post appeared first on" and
    "continue reading" go, and it's cut at a word"""
    for pat in _BOILERPLATE:
        text = pat.sub("", text)
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}…"


_BAD_IMAGE = re.compile(
    r"(pixel|tracking|/~r/|feedburner|gravatar\.com/avatar|wp-includes/images/smilies|favicon|"
    r"\.ico(\?|$)|badge|listen-on|stats\.wp\.com|doubleclick|/emoji/)", re.I)


def usable_url(value: Any, base: str = "") -> str:
    """an absolute http(s) url, or ''"""
    raw = html.unescape(str(value or "").strip())
    if not raw:
        return ""
    if base:
        try:
            raw = urljoin(base, raw)
        except ValueError:
            return ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return ""
    return raw


def usable_image(value: Any, base: str = "") -> str:
    url = usable_url(value, base)
    return "" if not url or _BAD_IMAGE.search(url) else url


# ── parsing ─────────────────────────────────────────────────────────────────

class FeedError(ValueError):
    """a feed we can't read. the message is safe to show"""


def parse_xml(body: Any):
    """an ElementTree for untrusted xml. no DOCTYPE (that's where entity bombs
    and external entities live), no entity declarations, no external
    references. namespaces aren't processed, so a feed with an undeclared
    prefix (there are a few) still reads; tags keep their prefix
    ("media:content") and _local() drops it."""
    import xml.etree.ElementTree as ET
    from xml.parsers import expat

    raw = body if isinstance(body, (bytes, bytearray)) else str(body or "").encode("utf-8")
    raw = bytes(raw).lstrip(b"\xef\xbb\xbf \t\r\n")
    if not raw:
        raise FeedError("The feed was empty")

    builder = ET.TreeBuilder()
    p = expat.ParserCreate()

    def refuse(*_a):
        raise FeedError("The feed declares a DOCTYPE or entities, which aren't read")

    p.StartDoctypeDeclHandler = refuse
    p.EntityDeclHandler = refuse
    p.UnparsedEntityDeclHandler = refuse
    p.ExternalEntityRefHandler = refuse
    p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    p.buffer_text = True
    p.ordered_attributes = False
    p.StartElementHandler = lambda name, attrs: builder.start(name, attrs)
    p.EndElementHandler = lambda name: builder.end(name)
    p.CharacterDataHandler = builder.data
    try:
        p.Parse(raw, True)
    except FeedError:
        raise
    except expat.ExpatError as exc:
        raise FeedError(f"That isn't valid xml ({exc})") from None
    try:
        return builder.close()
    except Exception:  # noqa: BLE001
        raise FeedError("That isn't valid xml") from None


def _local(tag: Any) -> str:
    t = str(tag or "")
    return t.rsplit(":", 1)[-1].rsplit("}", 1)[-1].lower()


def _kids(el, name: str) -> List[Any]:
    return [c for c in list(el) if _local(c.tag) == name]


def _first_text(el, *names: str) -> str:
    for name in names:
        for c in _kids(el, name):
            text = "".join(c.itertext()).strip()
            if text:
                return text
    return ""


def parse_date(value: Any) -> Optional[float]:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        d = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _atom_link(entry) -> str:
    links = _kids(entry, "link")
    for rel in ("alternate", ""):
        for link in links:
            if (link.get("rel") or "") == rel and link.get("href"):
                return link.get("href")
    for link in links:
        if link.get("href") and (link.get("rel") or "") not in ("enclosure", "self", "replies", "edit"):
            return link.get("href")
    # rss: <link>text</link>
    return _first_text(entry, "link")


def _item_image(item, base: str, html_images: Iterable[str]) -> str:
    candidates: List[str] = []
    for el in item.iter():
        name = _local(el.tag)
        kind = str(el.get("type") or el.get("medium") or "").lower()
        if name == "thumbnail" and el.get("url"):
            candidates.append(el.get("url"))
        elif name == "content" and el.get("url") and (kind.startswith("image") or not kind):
            candidates.append(el.get("url"))
        elif name == "enclosure" and el.get("url") and kind.startswith("image"):
            candidates.append(el.get("url"))
        elif name == "link" and el.get("rel") == "enclosure" and kind.startswith("image") and el.get("href"):
            candidates.append(el.get("href"))
        elif name == "image" and el is not item:
            # itunes:image href, or <image><url>…</url></image>
            candidates.append(el.get("href") or _first_text(el, "url"))
    candidates.extend(html_images)
    for c in candidates:
        url = usable_image(c, base)
        if url:
            return url
    return ""


def _categories(item) -> List[str]:
    out: List[str] = []
    for el in item:
        name = _local(el.tag)
        if name in ("category", "subject", "keywords"):
            raw = el.get("label") or el.get("term") or "".join(el.itertext())
            for part in (raw.split(",") if name == "keywords" else [raw]):
                text, _ = html_text(part)
                if text and text not in out:
                    out.append(text[:80])
    return out[:MAX_CATEGORIES]


def guid_key(guid: str, link: str, title: str) -> str:
    basis = guid or link or title
    return hashlib.sha1(basis.encode("utf-8", "replace")).hexdigest()[:24]


def parse_feed(body: Any, feed_url: str = "", now: Optional[float] = None) -> Tuple[str, List[Dict[str, Any]]]:
    """(feed title, stories) from rss 2.0, rss 1.0 or atom. raises FeedError
    for anything that isn't a feed."""
    root = parse_xml(body)
    kind = _local(root.tag)
    if kind not in ("rss", "feed", "rdf"):
        raise FeedError("That isn't an rss or atom feed")
    now = now if now is not None else time.time()
    channel = next((c for c in root if _local(c.tag) == "channel"), root)
    feed_title, _ = html_text(_first_text(channel, "title"))
    items = [el for el in root.iter() if _local(el.tag) in ("item", "entry") and el is not root]
    out: List[Dict[str, Any]] = []
    seen = set()
    for item in items[:MAX_ITEMS_PER_FEED]:
        title, _ = html_text(_first_text(item, "title"))
        link = usable_url(_atom_link(item), feed_url)
        if not title or not link:
            continue
        guid = _first_text(item, "guid", "id")
        key = guid_key(guid, link, title)
        if key in seen:
            continue
        seen.add(key)
        body_html = _first_text(item, "description", "summary") or _first_text(item, "encoded", "content")
        full_html = _first_text(item, "encoded", "content")
        text, imgs = html_text(body_html)
        _t, full_imgs = html_text(full_html) if full_html and full_html != body_html else ("", [])
        published = parse_date(_first_text(item, "pubdate", "published", "date", "issued", "updated", "modified"))
        out.append({
            "guid_key": key,
            "title": title[:400],
            "link": link,
            "summary": summarize(text),
            "image": _item_image(item, feed_url, [*imgs, *full_imgs]),
            "categories": _categories(item),
            "published": min(published, now) if published else None,
        })
    return feed_title, out


# ── fetching ────────────────────────────────────────────────────────────────

def _check(url: str) -> Tuple[bool, str]:
    from core.podcast_ingest_guard import check_url
    return check_url(url, allow_private=False)


def _read_capped(resp, limit: int) -> Optional[bytes]:
    chunks, total = [], 0
    for chunk in resp.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def http_get(http, url: str, *, headers: Dict[str, str], timeout: int = FETCH_TIMEOUT,
             limit: Optional[int] = None, check: Callable[[str], Tuple[bool, str]] = _check,
             partial: bool = False):
    """GET with every redirect hop checked (no lan, no loopback, no metadata
    endpoint), the body capped. (status, headers, body, error); body is the
    first ``limit`` bytes when ``partial``."""
    limit = limit or MAX_FEED_BYTES
    current = url
    for _ in range(6):
        ok, reason = check(current)
        if not ok:
            return None, {}, None, reason
        try:
            resp = http.get(current, headers=headers, timeout=timeout, stream=True, allow_redirects=False)
        except Exception as exc:  # noqa: BLE001
            return None, {}, None, f"Couldn't reach it ({type(exc).__name__})"
        try:
            status = int(resp.status_code)
            if status in (301, 302, 303, 307, 308):
                nxt = resp.headers.get("Location") or ""
                if not nxt:
                    return status, {}, None, "It redirected without saying where"
                current = urljoin(current, nxt)
                continue
            if status == 304:
                return 304, dict(resp.headers), b"", None
            if status >= 400:
                return status, dict(resp.headers), None, f"It answered {status}"
            if partial:
                body = b""
                for chunk in resp.iter_content(chunk_size=32 * 1024):
                    body += chunk or b""
                    if len(body) >= limit:
                        break
                body = body[:limit]
            else:
                body = _read_capped(resp, limit)
                if body is None:
                    return status, {}, None, "It's too big to be a feed"
            return status, dict(resp.headers), body, None
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                logger.debug("closing a news response failed", exc_info=True)
    return None, {}, None, "It redirected too many times"


def fetch_feed(feed: Dict[str, Any], http=None, check: Callable[[str], Tuple[bool, str]] = _check,
               now: Optional[float] = None) -> Dict[str, Any]:
    """one feed: {state: ok|not_modified|failed, stories, etag, last_modified, error}"""
    if http is None:
        import requests as http
    headers = {"User-Agent": UA,
               "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.1"}
    if feed.get("etag"):
        headers["If-None-Match"] = feed["etag"]
    if feed.get("last_modified"):
        headers["If-Modified-Since"] = feed["last_modified"]
    status, resp_headers, body, error = http_get(http, feed["url"], headers=headers, check=check)
    lower = {str(k).lower(): v for k, v in (resp_headers or {}).items()}
    if error:
        return {"state": "failed", "error": error}
    if status == 304:
        return {"state": "not_modified", "stories": [],
                "etag": lower.get("etag") or feed.get("etag"),
                "last_modified": lower.get("last-modified") or feed.get("last_modified")}
    try:
        title, stories = parse_feed(body, feed["url"], now=now)
    except FeedError as exc:
        return {"state": "failed", "error": str(exc)}
    return {"state": "ok", "title": title, "stories": stories,
            "etag": lower.get("etag"), "last_modified": lower.get("last-modified")}


def next_try(now: float, fails: int, rand: Callable[[], float] = random.random) -> float:
    """90 min after an answer; after a failure 3 h, doubling to a day, plus up
    to a quarter of that again so failed feeds don't all retry together"""
    if fails <= 0:
        return now + CHECK_EVERY_S * (1 + rand() * 0.1)
    wait = min(BACKOFF_BASE_S * (2 ** (fails - 1)), BACKOFF_MAX_S)
    return now + min(wait * (1 + rand() * 0.25), BACKOFF_MAX_S * 1.25)


def _feeds(conn, where: str = "", args: Tuple = ()) -> List[Dict[str, Any]]:
    cols = ("id", "url", "name", "grp", "enabled", "builtin", "etag", "last_modified", "fetched_at",
            "ok_at", "next_try_at", "fails", "last_error", "added_at")
    rows = conn.execute(f"SELECT {', '.join(cols)} FROM news_feeds {where}", args).fetchall()
    return [dict(zip(cols, tuple(r), strict=True)) for r in rows]


def store_stories(conn, feed_id: int, stories: List[Dict[str, Any]], now: float) -> int:
    """upsert a feed's stories; how many were new. a story with no date keeps
    the day it was first seen."""
    oldest = now - KEEP_DAYS * 86400
    new = 0
    for s in stories:
        published = s.get("published")
        if published is not None and published < oldest:
            continue
        cur = conn.execute(
            "INSERT INTO news_articles (feed_id, guid_key, title, link, summary, image, image_checked, "
            "categories, published, dated, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(feed_id, guid_key) DO NOTHING",
            (feed_id, s["guid_key"], s["title"], s["link"], s.get("summary") or "", s.get("image") or None,
             1 if s.get("image") else 0, json.dumps(s.get("categories") or []),
             published if published is not None else now, 1 if published is not None else 0, now))
        if cur.rowcount:
            new += 1
            continue
        conn.execute(
            "UPDATE news_articles SET title = ?, link = ?, summary = ?, categories = ?, "
            "image = COALESCE(?, image), image_checked = MAX(image_checked, ?), "
            "published = CASE WHEN ? IS NOT NULL THEN ? ELSE published END, "
            "dated = MAX(dated, ?) WHERE feed_id = ? AND guid_key = ?",
            (s["title"], s["link"], s.get("summary") or "", json.dumps(s.get("categories") or []),
             s.get("image") or None, 1 if s.get("image") else 0, published, published,
             1 if published is not None else 0, feed_id, s["guid_key"]))
    return new


def prune(conn, now: float) -> None:
    """drop stories too old or over the cap, and matches left without one.
    what goes is looked up first and deleted by key: the searches walk both
    tables, and on a busy disk they held the write lock for 10 s"""
    gone = [r[0] for r in conn.execute("SELECT id FROM news_articles WHERE published < ?",
                                       (now - KEEP_DAYS * 86400,)).fetchall()]
    gone += [r[0] for r in conn.execute(
        "SELECT id FROM news_articles WHERE published >= ? ORDER BY published DESC, id DESC LIMIT -1 OFFSET ?",
        (now - KEEP_DAYS * 86400, MAX_ARTICLES)).fetchall()]
    orphans = [r[0] for r in conn.execute(
        "SELECT DISTINCT article_id FROM news_matches WHERE NOT EXISTS "
        "(SELECT 1 FROM news_articles a WHERE a.id = news_matches.article_id)").fetchall()]
    if gone:
        conn.executemany("DELETE FROM news_articles WHERE id = ?", [(i,) for i in gone])
    if gone or orphans:
        conn.executemany("DELETE FROM news_matches WHERE article_id = ?", [(i,) for i in {*gone, *orphans}])


def refresh_feeds(database, http=None, *, force: bool = False, now: Optional[float] = None,
                  check: Callable[[str], Tuple[bool, str]] = _check, workers: int = 6) -> Dict[str, Any]:
    """ask every enabled feed that's due (every one with ``force``). each
    keeps its own validators and backoff. {asked, new, failed}"""
    from concurrent.futures import ThreadPoolExecutor

    now = now if now is not None else time.time()
    with _conn(database) as conn:
        due = _feeds(conn, "WHERE enabled = 1" + ("" if force else " AND next_try_at <= ?"),
                     () if force else (now,))
    if not due:
        return {"asked": 0, "new": 0, "failed": 0}

    def one(feed):
        try:
            return feed, fetch_feed(feed, http=http, check=check, now=now)
        except Exception as exc:  # noqa: BLE001 - one feed never stops the rest
            logger.debug("news feed %s failed", feed["url"], exc_info=True)
            return feed, {"state": "failed", "error": f"Couldn't read it ({type(exc).__name__})"}

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(due))),
                            thread_name_prefix="news-fetch") as pool:
        results = list(pool.map(one, due))

    new = failed = 0
    with _conn(database) as conn:
        for feed, res in results:
            if res["state"] == "failed":
                failed += 1
                fails = int(feed.get("fails") or 0) + 1
                conn.execute("UPDATE news_feeds SET fetched_at = ?, fails = ?, last_error = ?, next_try_at = ? "
                             "WHERE id = ?", (now, fails, str(res.get("error") or "")[:200],
                                              next_try(now, fails), feed["id"]))
                continue
            new += store_stories(conn, feed["id"], res.get("stories") or [], now)
            conn.execute("UPDATE news_feeds SET fetched_at = ?, ok_at = ?, fails = 0, last_error = NULL, "
                         "etag = ?, last_modified = ?, next_try_at = ? WHERE id = ?",
                         (now, now, res.get("etag"), res.get("last_modified"), next_try(now, 0), feed["id"]))
            # an added feed with no name takes the one it calls itself
            if not feed.get("builtin") and res.get("title") and feed.get("name") == _host(feed["url"]):
                conn.execute("UPDATE news_feeds SET name = ? WHERE id = ?", (res["title"][:80], feed["id"]))
    # apart from the stories above, so its searches run with no write open
    with _conn(database) as conn:
        prune(conn, now)
    return {"asked": len(due), "new": new, "failed": failed}


_OG = (
    re.compile(r"<meta\b[^>]*?(?:property|name)\s*=\s*[\"'](?:og:image|twitter:image)(?::src)?[\"'][^>]*?"
               r"content\s*=\s*[\"']([^\"']+)", re.I),
    re.compile(r"<meta\b[^>]*?content\s*=\s*[\"']([^\"']+)[\"'][^>]*?(?:property|name)\s*=\s*"
               r"[\"'](?:og:image|twitter:image)(?::src)?[\"']", re.I),
)


def page_image(page: bytes, base: str) -> str:
    text = page.decode("utf-8", "replace")
    for pat in _OG:
        for m in pat.finditer(text):
            url = usable_image(m.group(1), base)
            if url:
                return url
    return ""


def lookup_images(database, http=None, *, now: Optional[float] = None,
                  check: Callable[[str], Tuple[bool, str]] = _check,
                  limit: int = IMAGE_LOOKUPS, budget_s: float = IMAGE_LOOKUP_BUDGET_S) -> int:
    """a fresh story whose feed had no image gets its page's og:image. a few
    per run, the first 300 KB of the page, each story asked once."""
    if http is None:
        import requests as http
    now = now if now is not None else time.time()
    with _conn(database) as conn:
        todo = conn.execute(
            "SELECT id, link FROM news_articles WHERE image IS NULL AND image_checked = 0 "
            "AND published >= ? ORDER BY published DESC LIMIT ?",
            (now - IMAGE_LOOKUP_DAYS * 86400, limit)).fetchall()
    found = 0
    started = time.monotonic()
    answers = []
    for article_id, link in todo:
        if time.monotonic() - started > budget_s:
            break
        image = ""
        try:
            _s, _h, body, error = http_get(http, link, headers={"User-Agent": UA, "Accept": "text/html"},
                                           timeout=8, limit=IMAGE_PAGE_BYTES, check=check, partial=True)
            if body and not error:
                image = page_image(body, link)
        except Exception:  # noqa: BLE001 - no image is fine
            logger.debug("og:image lookup failed for %s", link, exc_info=True)
        answers.append((image or None, article_id))
        found += 1 if image else 0
    if answers:
        with _conn(database) as conn:
            conn.executemany("UPDATE news_articles SET image = COALESCE(?, image), image_checked = 1 WHERE id = ?",
                             answers)
    return found


# ── matching ────────────────────────────────────────────────────────────────

# a name made only of these is a phrase as often as it's a band
COMMON_WORDS = frozenset("""
a about after again against air all alone along also always am among an and angel angels another any
are arms around as at away baby back bad band bang be beach bear beat beautiful because bed been before
being best better between big bird birds black blood blue body bones born both boy boys brain break
bright brother brothers burn but by call came can car case cat cats change child children city clean cold
come common could country cream crew crowd cry cut dance dark day days dead dear death deep did die
do does dog dogs doing done door down dream dreams drive during each earth east easy eat end even ever every
eye eyes face faith fall family far fast father feel fire first five flag fly for forever four free friend
friends from front fun future game garden get girl girls give glass go god gold golden gone good got great
green ground grow guard guns had hair half hand hands happy hard has have he head heart heat heaven heavy
hell her here high hill him his hold holy home honey horse hot hour house how human i ice if in inside
into is it its jack james john joy just keep kid kids kill king kings kiss know lady land last late
law left less let life light like line lion little live lives living long look lord lost love low lucky
made magic make man many may me men middle might mind miss money moon more morning most mother mountain
move much music must my name national natural near need never new news next nice night nine no north
not nothing now number of off oh old on once one only open or orange other our out over own paper paris
park party people pink place plan play please point power pretty pure queen radio rain real red rest
rich ride right ring river road rock rocks room rose run sad said same say sea season second see seven
shadow she shine ship shot show side silver simple sister sisters six sky sleep slow small smoke snow so
some son song soul sound south space spring star stars state still stone stones stop storm story street
strong sugar summer sun sunday super sweet take talk tears tell ten than that the their them then there
these they thing things think this those three through time to today together tomorrow tonight too
top town train tree trees true truth two under up us very voice wait walk wall want war was water wave
waves way we well were west what when where which while white who why wild will wind window winter with
without woman women wonder word words world would year years yellow yes yet you young your youth zero
""".split())

# a nearby word that says the name is an act, not a phrase
CUE_WORDS = frozenset("""
album albums announce announces announced announcing band bands bassist cancel cancels cancelled canceled
collab collaboration concert concerts cover covers debut debuts debuted documentary drop drops dropped
drummer duo ep eps festival frontman frontwoman gig gigs group guitarist headline headlines headlining
hiatus interview lineup live lp lps member members music musician perform performs performed performance
postpone postpones postponed premiere premieres premiered producer rapper record records release releases
released remix remixes return returns reunion reunite reunites reunited sang setlist share shares shared
single singles sing sings singer song songs songwriter stream tour tours touring track tracks trio unveil
unveils unveiled video videos vocalist keyboardist founder cofounder reissue reissues anniversary
frontperson legend legends
""".split())

# library placeholder names, never an act in the news
_NOT_ARTISTS = frozenset({"various artists", "various", "va", "unknown artist", "unknown", "soundtrack",
                          "original soundtrack", "cast", "original cast", "traditional", "anonymous"})

# feed categories that are a genre or a section, never an act: a band called
# Live isn't news because a story was filed under "Live"
GENERIC_TAGS = frozenset({
    "news", "music", "music news", "live", "live music", "reviews", "review", "features", "feature", "video",
    "videos", "pop", "rock", "metal", "jazz", "country", "rap", "hip hop", "indie", "electronic", "dance", "folk",
    "punk", "classical", "soul", "blues", "r and b", "rnb", "latin", "k pop", "kpop", "edm", "tour", "tours",
    "album", "albums", "interview", "interviews", "festival", "festivals", "premiere", "premieres", "new music",
    "lists", "list", "culture", "entertainment", "uncategorized", "featured", "top stories", "trending", "track",
    "tracks", "single", "singles", "song", "songs", "concert", "concerts", "alternative", "world", "house",
    "techno", "trance", "hardcore", "emo", "grunge", "ska", "reggae", "gospel", "opera", "gaming", "film", "tv",
    "movies", "events", "opinion", "industry", "business", "awards", "charts", "chart",
})

CUE_WINDOW = 4
REASONS = ("watchlist", "played", "library")


def norm(text: Any) -> str:
    """accents off, lowercase, & as and, anything not a letter or digit a space"""
    t = unicodedata.normalize("NFKD", str(text or ""))
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).casefold()
    t = t.replace("&", " and ")
    # "Tool's" is Tool; other apostrophes just go ("Guns N' Roses")
    t = re.sub(r"['’]s\b", "", t)
    t = re.sub(r"['’]", "", t)
    return re.sub(r"[^\w]+|_", " ", t).strip()


def _fold(text: Any) -> str:
    """accents off, case kept"""
    t = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in t if not unicodedata.combining(ch)).replace("&", " and ")


_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")


def _tokens(text: str) -> List[str]:
    return _TOKEN.findall(_fold(text))


def ambiguous(name: str) -> bool:
    """one word, a number, very short, or only common words: needs more than
    the title saying it"""
    words = norm(name).split()
    if len(words) <= 1 or len("".join(words)) <= 3:
        return True
    return all(w in COMMON_WORDS or w.isdigit() for w in words)


def _bare(tok: str) -> str:
    return re.sub(r"['’]s$", "", tok)


def _mentions(text: str, name: str) -> Iterable[Tuple[List[str], int, int]]:
    """(tokens, start, end) of every place ``text`` has ``name`` in its own
    casing (or all caps, a shouty headline). a lowercase name ("glaive")
    matches any casing: its casing says nothing."""
    toks = _tokens(text)
    want = _tokens(name)
    if not toks or not want:
        return
    lower_name = all(w == w.lower() for w in want)
    n = len(want)
    for i in range(len(toks) - n + 1):
        window = [_bare(t) for t in toks[i:i + n]]
        if [w.casefold() for w in window] != [w.casefold() for w in want]:
            continue
        if not lower_name and not all(a == b or (a.isupper() and len(a) > 1)
                                      for a, b in zip(window, want, strict=True)):
            continue
        yield toks, i, i + n


def _names(text: str, name: str) -> bool:
    return any(True for _ in _mentions(text, name))


def _proper_mention(text: str, name: str) -> bool:
    """``text`` names ``name`` as an act: in its own casing, not running into
    another capitalised word ("The National Guard", "Air Supply"), with a
    music word within a few words of it ("Tool announce a tour")"""
    lower_name = all(w == w.lower() for w in _tokens(name))
    for toks, i, end in _mentions(text, name):
        after = toks[end] if end < len(toks) else ""
        possessive = toks[end - 1] != _bare(toks[end - 1])
        if (after and not possessive and not lower_name and after[:1].isupper()
                and not after.isupper() and _bare(after).casefold() not in CUE_WORDS):
            continue  # part of a longer name
        near = toks[max(0, i - CUE_WINDOW):i] + toks[end:end + CUE_WINDOW]
        if any(_bare(t).casefold() in CUE_WORDS for t in near):
            return True
    return False


class Matcher:
    """built once per run from a profile's artists; matches any number of stories.

    ``loose`` is for hiding blocked artists: a one-word name only needs a
    music word next to it in the title, the summary doesn't have to agree.
    hiding one story too many is better than showing a blocked artist."""

    def __init__(self, artists: Iterable[Dict[str, Any]], loose: bool = False):
        self.loose = loose
        self.index: Dict[str, List[Tuple[Dict[str, Any], str]]] = {}
        self.max_words = 1
        for artist in artists:
            for display in artist.get("names") or [artist.get("name")]:
                key = norm(display)
                if len(key) < 2 or key in _NOT_ARTISTS:
                    continue
                bucket = self.index.setdefault(key, [])
                if not any(a is artist for a, _d in bucket):
                    bucket.append((artist, display))
                self.max_words = max(self.max_words, len(key.split()))
        self.max_words = min(self.max_words, 8)

    def __bool__(self) -> bool:
        return bool(self.index)

    def match(self, title: str, summary: str = "", categories: Iterable[str] = ()) -> List[Dict[str, Any]]:
        """the artists a story is about"""
        if not self.index:
            return []
        found: Dict[str, set] = {}
        for c in categories or ():
            key = norm(c)
            if key in self.index:
                found.setdefault(key, set()).add("category")
        in_title = []
        words = norm(title).split()
        for start in range(len(words)):
            phrase = ""
            for w in words[start:start + self.max_words]:
                phrase = f"{phrase} {w}" if phrase else w
                if phrase in self.index:
                    in_title.append(phrase)
        # a longer name in the title swallows a shorter one inside it: a
        # story about Air Supply isn't one about Air
        for p in set(in_title):
            if not any(o != p and f" {p} " in f" {o} " for o in in_title):
                found.setdefault(p, set()).add("title")
        out: List[Dict[str, Any]] = []
        for phrase, how in found.items():
            for artist, display in self.index[phrase]:
                ok = False
                if "category" in how:
                    ok = not ambiguous(display) or phrase not in GENERIC_TAGS
                if not ok and "title" in how:
                    ok = (not ambiguous(display) or _proper_mention(summary, display)
                          or (_proper_mention(title, display) and (self.loose or _names(summary, display))))
                if ok and not any(a is artist for a in out):
                    out.append(artist)
        return out


def _alias_list(raw: Any) -> List[str]:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    out = []
    for a in parsed:
        name = a.get("name") if isinstance(a, dict) else a
        if isinstance(name, str) and len(name.strip()) >= 3:
            out.append(name.strip())
    return out


def _library_artists(conn) -> List[Dict[str, Any]]:
    """the artists with a release of their own on disk, in the library this
    scope reads (the canonical row), each under its name, its musicbrainz
    aliases and the names of the rows linked to it as aliases"""
    from core.library2.sql_util import owned_sql
    try:
        owners = {int(r[0]) for r in conn.execute(
            f"SELECT COALESCE(ar.canonical_artist_id, ar.id) FROM lib2_artists ar "
            f"WHERE {owned_sql('release_artist', 'ar')}").fetchall()}
    except Exception as exc:  # noqa: BLE001 - a library from before lib2: no library artists
        logger.debug("news: library artists unreadable: %s", exc)
        return []
    out: List[Dict[str, Any]] = []
    ids = sorted(owners)
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        marks = ",".join("?" for _ in part)
        linked: Dict[int, List[str]] = {}
        for cid, name, aliases in conn.execute(
                f"SELECT canonical_artist_id, name, aliases FROM lib2_artists "
                f"WHERE canonical_artist_id IN ({marks})", part).fetchall():
            linked.setdefault(int(cid), []).extend([name, *_alias_list(aliases)])
        for aid, name, aliases in conn.execute(
                f"SELECT id, name, aliases FROM lib2_artists WHERE id IN ({marks})", part).fetchall():
            if not name:
                continue
            names: List[str] = []
            for n in [name, *_alias_list(aliases), *linked.get(int(aid), [])]:
                if n and n not in names:
                    names.append(n)
            out.append({"artist_id": int(aid), "name": name, "names": names})
    return out


# the owned artists of a library are found by walking it: instant on a small
# one, 45-105 s on 1.2M files, and asked again for every batch of new stories.
# a slow answer is kept for 60 times what it cost, up to two hours.
_LIBRARY_KEEP_FACTOR = 60.0
_LIBRARY_KEEP_MAX_S = 2 * 3600.0
_LIBRARY_SLOW_S = 1.0
# (database, scope) -> (built at, seconds it took, artists)
_library_kept: Dict[Tuple[str, str], Tuple[float, float, List[Dict[str, Any]]]] = {}


def _library_artists_kept(database, scope: Any) -> List[Dict[str, Any]]:
    """_library_artists, not walked again while a slow answer is still good.
    callers only read the rows"""
    key = (str(getattr(database, "database_path", id(database))), str(scope))
    hit = _library_kept.get(key)
    if hit and time.monotonic() - hit[0] < min(_LIBRARY_KEEP_MAX_S, _LIBRARY_KEEP_FACTOR * hit[1]):
        return hit[2]
    conn = database._get_connection()
    try:
        started = time.monotonic()
        library = _library_artists(conn)
        took = time.monotonic() - started
    finally:
        conn.close()
    if library and took >= _LIBRARY_SLOW_S:
        _library_kept[key] = (time.monotonic(), took, library)
    else:
        _library_kept.pop(key, None)
    return library


def profile_artists(database, profile_id: int) -> List[Dict[str, Any]]:
    """a profile's artists for news: watchlist, most played (12 months), and
    the library it reads. one entry per act, the strongest reason kept."""
    from core.library_scope import library_scope, library_scope_for_profile

    out: List[Dict[str, Any]] = []
    by_name: Dict[str, Dict[str, Any]] = {}

    def add(entry: Dict[str, Any], reason: str) -> None:
        names = [n for n in entry.get("names") or [entry["name"]] if n and norm(n)]
        if not names:
            return
        hit = next((by_name[norm(n)] for n in names if norm(n) in by_name), None)
        if hit is None:
            hit = {"key": norm(entry["name"]) or norm(names[0]), "name": entry["name"] or names[0],
                   "names": [], "artist_id": entry.get("artist_id"), "reason": reason, "ids": {}}
            out.append(hit)
        elif REASONS.index(reason) < REASONS.index(hit["reason"]):
            hit["reason"] = reason
        if hit.get("artist_id") is None and entry.get("artist_id") is not None:
            hit["artist_id"] = entry["artist_id"]
        for k, v in (entry.get("ids") or {}).items():
            hit["ids"].setdefault(k, v)
        for n in names:
            if n not in hit["names"]:
                hit["names"].append(n)
            by_name.setdefault(norm(n), hit)

    try:
        scope = library_scope_for_profile(profile_id)
        with library_scope(scope):
            library = _library_artists_kept(database, scope)
    except Exception as exc:  # noqa: BLE001
        logger.debug("news: library read failed: %s", exc)
        library = []
    lib_by_name: Dict[str, Dict[str, Any]] = {}
    for e in library:
        for n in e["names"]:
            lib_by_name.setdefault(norm(n), e)

    def with_library(name: str, ids: Dict[str, str]) -> Dict[str, Any]:
        lib = lib_by_name.get(norm(name))
        if lib:
            return {**lib, "ids": ids}
        return {"name": name, "names": [name], "ids": ids}

    try:
        for a in database.get_watchlist_artists(profile_id=profile_id) or []:
            name = getattr(a, "artist_name", None)
            if name:
                ids = {k: str(v) for k, v in (("spotify_artist_id", getattr(a, "spotify_artist_id", None)),
                                              ("itunes_artist_id", getattr(a, "itunes_artist_id", None)),
                                              ("deezer_artist_id", getattr(a, "deezer_artist_id", None)),
                                              ("musicbrainz_id", getattr(a, "musicbrainz_artist_id", None))) if v}
                add(with_library(name, ids), "watchlist")
    except Exception as exc:  # noqa: BLE001
        logger.debug("news: watchlist read failed: %s", exc)
    try:
        for a in database.get_top_artists("12m", TOP_PLAYED, profile_id=profile_id, taste=True) or []:
            if a.get("name"):
                add(with_library(a["name"], {}), "played")
    except Exception as exc:  # noqa: BLE001
        logger.debug("news: top artists read failed: %s", exc)
    for e in library:
        add(e, "library")
    return out


def _fingerprint(artists: List[Dict[str, Any]]) -> str:
    parts = sorted(f"{a['reason']}|{'|'.join(sorted(norm(n) for n in a['names']))}" for a in artists)
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


_MATCH_STATE = "news_match_state:{}"


def match_profile(database, profile_id: int, *, full: bool = False,
                  artists: Optional[List[Dict[str, Any]]] = None) -> int:
    """store which stories are about this profile's artists. only the stories
    since last time, unless the artists changed (or ``full``). how many
    stories matched this run."""
    artists = artists if artists is not None else profile_artists(database, profile_id)
    fp = _fingerprint(artists)
    try:
        state = json.loads(database.get_metadata(_MATCH_STATE.format(profile_id)) or "{}") or {}
    except (TypeError, ValueError):
        state = {}
    rematch = full or state.get("fp") != fp
    since = 0 if rematch else int(state.get("last_id") or 0)
    matcher = Matcher(artists)
    found = 0
    with _conn(database) as conn:
        top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM news_articles").fetchone()[0]
        rows = conn.execute("SELECT id, title, summary, categories, link, published FROM news_articles WHERE id > ?",
                            (since,)).fetchall() if matcher else []
        batch = []
        tell = []
        for aid, title, summary, cats, link, published in rows:
            try:
                categories = json.loads(cats or "[]")
            except (TypeError, ValueError):
                categories = []
            hit = matcher.match(title, summary or "", categories)
            if hit:
                found += 1
            for a in hit:
                batch.append((profile_id, aid, a["key"], a["name"], a.get("artist_id"), a["reason"],
                              json.dumps(a.get("ids") or {})))
            watched = [a for a in hit if a.get("reason") == "watchlist"]
            if watched and not rematch and (published or 0) >= time.time() - NOTIFY_WITHIN_S:
                tell.append((watched[0]["name"], title, link))
        # the old matches go only now, next to the new ones: deleted first, the
        # write lock was held through the whole matching pass (8 s and more
        # on a big library, every other writer queued behind it)
        if rematch:
            conn.execute("DELETE FROM news_matches WHERE profile_id = ?", (profile_id,))
        conn.executemany("INSERT OR REPLACE INTO news_matches (profile_id, article_id, artist_key, artist_name, "
                         "artist_id, reason, ids) VALUES (?, ?, ?, ?, ?, ?, ?)", batch)
    database.set_metadata(_MATCH_STATE.format(profile_id),
                          json.dumps({"fp": fp, "last_id": int(top), "at": time.time()}))
    if tell and notify_on(database, profile_id):
        _tell(profile_id, tell)
    return found


# ── tell me when a watched artist is in the news ──────────────────────────────

NOTIFY_WITHIN_S = 2 * 86400     # a story older than this isn't news to be told about
NOTIFY_PER_RUN = 3
_NOTIFY_KEY = "news.notify.{}"


def notify_on(database, profile_id: int) -> bool:
    """this profile wants a notification when a watched artist is in the news (off by default)"""
    try:
        return (database.get_metadata(_NOTIFY_KEY.format(int(profile_id))) or "") == "1"
    except Exception:  # noqa: BLE001
        return False


def set_notify(database, profile_id: int, on: bool) -> None:
    database.set_metadata(_NOTIFY_KEY.format(int(profile_id)), "1" if on else "0")


def _tell(profile_id: int, stories: List[Tuple[str, str, str]]) -> None:
    from core.profile_notify import notify_profile
    for artist, title, link in stories[:NOTIFY_PER_RUN]:
        notify_profile(profile_id, f"{artist} is in the news: {title}", kind="news", link=link or None)
    if len(stories) > NOTIFY_PER_RUN:
        notify_profile(profile_id, f"{len(stories) - NOTIFY_PER_RUN} more stories about artists you watch",
                       kind="news", link="/news")


# ── reading ─────────────────────────────────────────────────────────────────

def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or url).removeprefix("www.")
    except ValueError:
        return url


def _iso(ts: Any) -> Optional[str]:
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _story(row, artists: List[Dict[str, Any]]) -> Dict[str, Any]:
    (aid, title, link, summary, image, published, feed_id, feed_name, grp) = tuple(row)
    return {"id": aid, "title": title, "link": link, "summary": summary or "", "image": image or None,
            "published": _iso(published), "source": {"id": feed_id, "name": feed_name, "group": grp},
            "artists": artists}


def _artists_for(conn, profile_id: int, ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    out: Dict[int, List[Dict[str, Any]]] = {}
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        if not part:
            continue
        marks = ",".join("?" for _ in part)
        for aid, name, artist_id, reason, ids_json in conn.execute(
                f"SELECT article_id, artist_name, artist_id, reason, ids FROM news_matches "
                f"WHERE profile_id = ? AND article_id IN ({marks})", (profile_id, *part)).fetchall():
            try:
                extra = json.loads(ids_json or "{}")
            except (TypeError, ValueError):
                extra = {}
            out.setdefault(int(aid), []).append({"name": name, "artist_id": artist_id, "reason": reason,
                                                 **{k: v for k, v in extra.items() if isinstance(v, str)}})
    for lst in out.values():
        lst.sort(key=lambda a: (REASONS.index(a["reason"]) if a["reason"] in REASONS else 9, a["name"]))
    return out


_STORY_COLS = ("a.id, a.title, a.link, a.summary, a.image, a.published, f.id, f.name, f.grp")


def read_stories(database, profile_id: int, *, mode: str = "for-you", group: str = "",
                 limit: int = 30, offset: int = 0, hidden: Optional[Callable[[Dict[str, Any]], bool]] = None
                 ) -> Dict[str, Any]:
    """stories newest first. ``for-you``: about this profile's artists;
    ``top``: everything. ``hidden`` drops a story before the page is cut (a
    blocked artist), so a page is never short for it."""
    limit = max(1, min(int(limit or 30), 100))
    offset = max(0, int(offset or 0))
    where = ["f.enabled = 1"]
    args: List[Any] = []
    if group:
        where.append("f.grp = ?")
        args.append(group)
    with _conn(database) as conn:
        if mode == "top":
            sql = (f"SELECT {_STORY_COLS} FROM news_articles a JOIN news_feeds f ON f.id = a.feed_id "
                   f"WHERE {' AND '.join(where)} ORDER BY a.published DESC, a.id DESC LIMIT ? OFFSET ?")
        else:
            sql = (f"SELECT {_STORY_COLS} FROM news_articles a JOIN news_feeds f ON f.id = a.feed_id "
                   f"WHERE a.id IN (SELECT article_id FROM news_matches WHERE profile_id = ?) "
                   f"AND {' AND '.join(where)} ORDER BY a.published DESC, a.id DESC LIMIT ? OFFSET ?")
            args = [profile_id, *args]
        stories: List[Dict[str, Any]] = []
        skipped = 0
        cursor = 0
        chunk = max(limit * 2, 60)
        more = False
        while True:
            rows = conn.execute(sql, (*args, chunk, cursor)).fetchall()
            cursor += len(rows)
            artists = _artists_for(conn, profile_id, [int(r[0]) for r in rows])
            for r in rows:
                story = _story(r, artists.get(int(r[0]), []))
                if hidden is not None and hidden(story):
                    continue
                if skipped < offset:
                    skipped += 1
                    continue
                if len(stories) == limit:
                    more = True
                    break
                stories.append(story)
            if more or len(rows) < chunk:
                break
    return {"stories": stories, "has_more": more}


ARTIST_PAGE_DAYS = 30
ARTIST_PAGE_SCAN = 3000


def artist_stories(database, name: str, aliases: Iterable[str] = (), *, limit: int = 5,
                   now: Optional[float] = None) -> List[Dict[str, Any]]:
    """the newest stories about one artist (an artist page asks), matched now
    with the same rules as everything else (a one-word or common-word name
    needs the feed's categories or the summary to agree). any artist, not
    just the ones a profile follows"""
    names = [n for n in [name, *aliases] if n and str(n).strip()]
    if not names:
        return []
    matcher = Matcher([{"name": name, "names": names}])
    if not matcher:
        return []
    since = (now or time.time()) - ARTIST_PAGE_DAYS * 86400
    out: List[Dict[str, Any]] = []
    with _conn(database) as conn:
        rows = conn.execute(
            f"SELECT {_STORY_COLS}, a.categories FROM news_articles a JOIN news_feeds f ON f.id = a.feed_id "
            "WHERE f.enabled = 1 AND a.published >= ? ORDER BY a.published DESC LIMIT ?",
            (since, ARTIST_PAGE_SCAN)).fetchall()
    for row in rows:
        row = tuple(row)
        try:
            cats = json.loads(row[-1] or "[]")
        except ValueError:
            cats = []
        if matcher.match(row[1], row[3] or "", cats):
            out.append(_story(row[:-1], [{"name": name}]))
            if len(out) >= limit:
                break
    return out


def story(database, profile_id: int, story_id: int) -> Optional[Dict[str, Any]]:
    with _conn(database) as conn:
        row = conn.execute(f"SELECT {_STORY_COLS} FROM news_articles a JOIN news_feeds f ON f.id = a.feed_id "
                           f"WHERE a.id = ?", (int(story_id),)).fetchone()
        if row is None:
            return None
        return _story(row, _artists_for(conn, profile_id, [int(story_id)]).get(int(story_id), []))


def feed_list(database) -> List[Dict[str, Any]]:
    with _conn(database) as conn:
        feeds = _feeds(conn, "ORDER BY grp, name COLLATE NOCASE")
        counts = dict(conn.execute("SELECT feed_id, COUNT(*) FROM news_articles GROUP BY feed_id").fetchall())
    out = []
    for f in feeds:
        state = ("off" if not f["enabled"] else "failing" if f["fails"] else
                 "ok" if f["ok_at"] else "waiting")
        out.append({"id": f["id"], "url": f["url"], "name": f["name"], "group": f["grp"],
                    "group_label": group_label(f["grp"]), "enabled": bool(f["enabled"]),
                    "builtin": bool(f["builtin"]), "state": state, "fails": f["fails"],
                    "error": f["last_error"] if f["fails"] else None,
                    "checked_at": _iso(f["fetched_at"]) if f["fetched_at"] else None,
                    "ok_at": _iso(f["ok_at"]) if f["ok_at"] else None,
                    "stories": int(counts.get(f["id"], 0))})
    return out


def groups(database) -> List[Dict[str, Any]]:
    """the groups with an enabled feed, in the list's order"""
    with _conn(database) as conn:
        have = {r[0]: r[1] for r in conn.execute(
            "SELECT grp, COUNT(*) FROM news_feeds WHERE enabled = 1 GROUP BY grp").fetchall()}
    return [{"id": g, "label": group_label(g), "feeds": have[g]} for g in GROUPS if g in have]


QUIET_FAILS = 3              # a hiccup or two stays quiet
STALE_AFTER_S = 24 * 3600    # unless its last good answer is a day old


def failing_feeds(database, now: Optional[float] = None) -> List[str]:
    """feeds worth a note on the page: down a few times running, or not
    heard from for a day. one timeout (the cached stories are fresh) says nothing"""
    now = time.time() if now is None else now
    with _conn(database) as conn:
        return [r[0] for r in conn.execute(
            "SELECT name FROM news_feeds WHERE enabled = 1 AND fails > 0 "
            "AND (fails >= ? OR ok_at IS NULL OR ok_at < ?) ORDER BY name COLLATE NOCASE",
            (QUIET_FAILS, now - STALE_AFTER_S))]


def add_feed(database, url: str, name: str = "", group: str = "custom") -> Tuple[Optional[Dict[str, Any]], str]:
    """an admin's feed. checked on the worker's next run, not here"""
    from core.podcast_ingest_guard import has_fetchable_scheme
    url = str(url or "").strip()
    if not has_fetchable_scheme(url):
        return None, "That needs to be an http or https address"
    group = group if group in GROUPS else "custom"
    with _conn(database) as conn:
        if conn.execute("SELECT 1 FROM news_feeds WHERE url = ?", (url,)).fetchone():
            return None, "That feed is already on the list"
        conn.execute("INSERT INTO news_feeds (url, name, grp, enabled, builtin, next_try_at, added_at) "
                     "VALUES (?, ?, ?, 1, 0, 0, ?)",
                     (url, (name or "").strip()[:80] or _host(url), group, time.time()))
        feed_id = conn.execute("SELECT id FROM news_feeds WHERE url = ?", (url,)).fetchone()[0]
    nudge()
    return next((f for f in feed_list(database) if f["id"] == feed_id), None), ""


def set_feed_enabled(database, feed_id: int, enabled: bool) -> bool:
    with _conn(database) as conn:
        # turned back on: asked on the next run, with a clean slate
        cur = conn.execute("UPDATE news_feeds SET enabled = ?, fails = CASE WHEN ? THEN 0 ELSE fails END, "
                           "next_try_at = CASE WHEN ? THEN 0 ELSE next_try_at END WHERE id = ?",
                           (1 if enabled else 0, enabled, enabled, int(feed_id)))
        changed = cur.rowcount > 0
    if changed and enabled:
        nudge()
    return changed


def set_group_enabled(database, group: str, enabled: bool) -> int:
    with _conn(database) as conn:
        cur = conn.execute("UPDATE news_feeds SET enabled = ?, next_try_at = CASE WHEN ? THEN 0 ELSE next_try_at END "
                           "WHERE grp = ?", (1 if enabled else 0, enabled, group))
        n = cur.rowcount
    if n and enabled:
        nudge()
    return n


def remove_feed(database, feed_id: int) -> Tuple[bool, str]:
    """an added feed goes with its stories. a built-in one is turned off instead"""
    with _conn(database) as conn:
        row = conn.execute("SELECT builtin FROM news_feeds WHERE id = ?", (int(feed_id),)).fetchone()
        if not row:
            return False, "No such feed"
        if row[0]:
            return False, "A built-in feed can be turned off, not removed"
        _drop_feed(conn, int(feed_id))
    return True, ""


# ── the inbox ───────────────────────────────────────────────────────────────

INBOX_REASONS = ("watchlist", "played")


def inbox_items(database, profile_id: int) -> Optional[List[Dict[str, Any]]]:
    """stories about this profile's watchlist and most played artists, for
    the inbox (core/discovery/inbox.collect_news). None when news is off"""
    if not enabled():
        return None
    oldest = time.time() - KEEP_DAYS * 86400
    with _conn(database) as conn:
        rows = conn.execute(
            "SELECT a.id, a.title, a.link, a.summary, a.image, a.published, f.name, m.artist_name, m.reason "
            "FROM news_matches m JOIN news_articles a ON a.id = m.article_id "
            "JOIN news_feeds f ON f.id = a.feed_id "
            "WHERE m.profile_id = ? AND m.reason IN ('watchlist', 'played') AND f.enabled = 1 "
            "AND a.published >= ?", (profile_id, oldest)).fetchall()
    return [{"key": f"news:{aid}", "title": title, "url": link, "summary": summary or "",
             "image_url": image or "", "published_at": (_iso(published) or "")[:10],
             "artist_name": artist, "source": feed, "reason": reason}
            for aid, title, link, summary, image, published, feed, artist, reason in rows]


def _inbox_provider(artist_name: str, context: Dict[str, Any]):
    """the per-artist hook isn't how news works here (see for_profile)"""
    return []


_inbox_provider.for_profile = inbox_items  # type: ignore[attr-defined]


def register_inbox_provider() -> None:
    from core.discovery import inbox
    inbox.register_news_provider("music-news", _inbox_provider)


# ── the worker ──────────────────────────────────────────────────────────────

_wake = threading.Event()
_running = threading.Lock()
_force = {"on": False}
_state: Dict[str, Any] = {"last_run": None, "last_result": None, "last_full": 0.0}


def enabled() -> bool:
    try:
        from core.settings import config_manager
        return config_manager.get("news.enabled", True) is not False
    except Exception:  # noqa: BLE001
        return True


def set_enabled(on: bool) -> None:
    from core.settings import config_manager
    config_manager.set("news.enabled", bool(on))
    if on:
        nudge()


def is_running() -> bool:
    return _running.locked()


def nudge(force: bool = False) -> None:
    """wake the worker now (refresh now, a new feed)"""
    if force:
        _force["on"] = True
    _wake.set()


def status() -> Dict[str, Any]:
    return {"last_run": _state["last_run"], "running": is_running()}


def run_once(database, http=None, *, force: bool = False, now: Optional[float] = None,
             check: Callable[[str], Tuple[bool, str]] = _check) -> Dict[str, Any]:
    """one pass: due feeds, a few images, then each profile's matches and inbox"""
    if not _running.acquire(blocking=False):
        return {"skipped": "running"}
    try:
        now = now if now is not None else time.time()
        result = refresh_feeds(database, http=http, force=force, now=now, check=check)
        try:
            result["images"] = lookup_images(database, http=http, now=now, check=check)
        except Exception:  # noqa: BLE001
            logger.debug("news image lookups failed", exc_info=True)
        full = now - float(_state.get("last_full") or 0) >= FULL_MATCH_EVERY_S
        if result.get("new") or full or force:
            from core.discovery import inbox
            for profile in database.get_all_profiles() or []:
                pid = int(profile.get("id") or 0)
                if not pid:
                    continue
                try:
                    match_profile(database, pid)
                    inbox.collect_news(database, pid)
                except Exception as exc:  # noqa: BLE001 - one profile never stops the rest
                    logger.warning("news matching failed for profile %s: %s", pid, exc)
            if full:
                _state["last_full"] = now
        _state["last_run"] = _iso(now)
        _state["last_result"] = result
        return result
    finally:
        _running.release()


_started = {"on": False}


def start_worker(get_database: Callable[[], Any]) -> None:
    """the news worker: a pass every 15 min (feeds have their own clocks), or
    at once when nudged. waits out a library upgrade; never on a request."""
    if _started["on"]:
        return
    _started["on"] = True
    register_inbox_provider()

    def loop():
        time.sleep(90)  # let boot finish
        while True:
            try:
                from core.library2.migration_gate import local_migration_active
                from core import music_side
                if enabled() and not local_migration_active() and not music_side.is_off():
                    force, _force["on"] = _force["on"], False
                    run_once(get_database(), force=force)
            except Exception as exc:  # noqa: BLE001 - the loop outlives a bad pass
                logger.warning("news pass failed: %s", exc)
            _wake.wait(TICK_S)
            _wake.clear()

    threading.Thread(target=loop, name="music-news", daemon=True).start()


__all__ = ["DEFAULT_FEEDS", "GROUPS", "GROUP_LABEL_KEYS", "Matcher", "add_feed", "ambiguous", "feed_list",
           "fetch_feed", "group_label", "groups", "inbox_items", "match_profile", "parse_feed",
           "profile_artists", "read_stories", "refresh_feeds", "remove_feed", "run_once",
           "set_feed_enabled", "set_group_enabled", "start_worker"]
