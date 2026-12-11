"""music news: feeds read safely and politely, stories matched to each
profile's artists, and the inbox and the news page showing them."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from core.discovery import inbox
from core.discovery import news as N
from database.music_database import MusicDatabase
from tests import lib2_seed

NOW = 1_796_083_200.0  # 2026-12-01 00:00 utc
OPEN = lambda url: (True, "")  # noqa: E731 - every address allowed, nothing resolved


def _ago(days: float) -> str:
    """a date this many days before the real now: stories stay inside the 30
    day window whenever the suite runs"""
    return format_datetime(datetime.now(timezone.utc) - timedelta(days=days))


def _rss(items: str, extra_ns: str = "") -> bytes:
    return (f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"
     xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/" {extra_ns}>
<channel><title>Test Wire</title>{items}</channel></rss>""").encode("utf-8")


def _item(title, link="https://site.test/a", date=None, desc="", cats=(), extra="", guid=None):
    date = _ago(1) if date is None else date
    cats_xml = "".join(f"<category><![CDATA[{c}]]></category>" for c in cats)
    guid_xml = f"<guid>{guid}</guid>" if guid else ""
    return (f"<item><title>{title}</title><link>{link}</link>{guid_xml}<pubDate>{date}</pubDate>"
            f"<description><![CDATA[{desc}]]></description>{cats_xml}{extra}</item>")


# ── parsing ─────────────────────────────────────────────────────────────────

def test_rss_items_come_out_plain_with_their_image_and_categories():
    body = _rss(_item(
        "Tool &amp; friends: &#8216;Fear&#8217; tour", date="Mon, 30 Nov 2026 10:00:00 +0000", desc="<p>The band <em>announced</em> dates.</p>",
        cats=("Tool", "News"), extra='<media:content url="https://img.test/t.jpg" medium="image"/>'))
    title, items = N.parse_feed(body, "https://site.test/feed", now=NOW)
    assert title == "Test Wire"
    [s] = items
    assert s["title"] == "Tool & friends: ‘Fear’ tour"
    assert s["summary"] == "The band announced dates."
    assert s["image"] == "https://img.test/t.jpg"
    assert s["categories"] == ["Tool", "News"]
    assert s["link"] == "https://site.test/a"
    assert s["published"] == pytest.approx(1796032800.0)


def test_the_image_falls_back_to_enclosure_thumbnail_then_the_first_real_img():
    def img(extra, desc=""):
        _t, [s] = N.parse_feed(_rss(_item("x", desc=desc, extra=extra)), "https://s.test/", now=NOW)
        return s["image"]
    assert img('<enclosure url="https://i.test/e.png" type="image/png"/>') == "https://i.test/e.png"
    assert img('<enclosure url="https://i.test/a.mp3" type="audio/mpeg"/>') == ""
    assert img('<media:thumbnail url="https://i.test/th.jpg"/>') == "https://i.test/th.jpg"
    # a tracking pixel and a 1x1 image are skipped for the real picture
    assert img("", desc='<img src="https://feeds.feedburner.com/~r/x/pixel.gif"/>'
                        '<img src="https://i.test/1.gif" width="1" height="1"/><img src="/pic.jpg"/>') \
        == "https://s.test/pic.jpg"


def test_content_encoded_feeds_the_image_when_the_description_has_none():
    extra = '<content:encoded><![CDATA[<p>words</p><img src="https://i.test/c.jpg">]]></content:encoded>'
    _t, [s] = N.parse_feed(_rss(_item("x", desc="short", extra=extra)), "https://s.test/", now=NOW)
    assert s["image"] == "https://i.test/c.jpg" and s["summary"] == "short"


def test_atom_entries_read_too():
    body = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/">
  <title type="text">Atom Wire</title>
  <entry>
    <title type="html">Low &lt;i&gt;announce&lt;/i&gt; a farewell tour</title>
    <link rel="self" href="https://a.test/self"/>
    <link rel="alternate" type="text/html" href="https://a.test/low"/>
    <id>tag:a.test,2026:1</id>
    <published>2026-11-30T09:00:00Z</published>
    <summary type="html">&lt;p&gt;Low will play their last shows.&lt;/p&gt;</summary>
    <category term="Low"/>
    <media:thumbnail url="https://a.test/low.jpg"/>
  </entry>
</feed>"""
    title, [s] = N.parse_feed(body, "https://a.test/feed", now=NOW)
    assert title == "Atom Wire"
    assert s["title"] == "Low announce a farewell tour"
    assert s["link"] == "https://a.test/low"
    assert s["categories"] == ["Low"]
    assert s["image"] == "https://a.test/low.jpg"
    assert s["summary"] == "Low will play their last shows."


def test_rss_one_rdf_feeds_read_too():
    body = """<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
         xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel rdf:about="https://r.test/"><title>RDF Wire</title></channel>
  <item rdf:about="https://r.test/1"><title>Björk shares a video</title><link>https://r.test/1</link>
    <dc:date>2026-11-29T12:00:00+00:00</dc:date><dc:subject>Björk</dc:subject></item>
</rdf:RDF>""".encode("utf-8")
    title, [s] = N.parse_feed(body, "https://r.test/rss", now=NOW)
    assert (title, s["title"], s["categories"]) == ("RDF Wire", "Björk shares a video", ["Björk"])
    assert s["published"] == pytest.approx(1795953600.0)


def test_entity_bombs_and_external_entities_are_refused_not_expanded():
    bomb = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">]>
<rss><channel><item><title>&lol3;</title><link>https://x.test/</link></item></channel></rss>"""
    with pytest.raises(N.FeedError, match="DOCTYPE"):
        N.parse_feed(bomb)
    xxe = b"""<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>
<rss><channel><item><title>&x;</title><link>https://x.test/</link></item></channel></rss>"""
    with pytest.raises(N.FeedError):
        N.parse_feed(xxe)
    # a DOCTYPE after a long comment is still the prolog, still refused
    late = b"<?xml version='1.0'?><!--" + b"x" * 10000 + b"--><!DOCTYPE rss><rss><channel/></rss>"
    with pytest.raises(N.FeedError, match="DOCTYPE"):
        N.parse_feed(late)


def test_bad_xml_and_web_pages_are_errors_not_stories():
    with pytest.raises(N.FeedError, match="valid xml"):
        N.parse_feed(b"<rss><channel><item><title>open")
    with pytest.raises(N.FeedError, match="rss or atom"):
        N.parse_feed(b"<html><body><p>hello</p></body></html>")
    with pytest.raises(N.FeedError, match="empty"):
        N.parse_feed(b"   ")


def test_real_world_sloppiness_still_reads():
    # whitespace before the declaration, and a prefix nobody declared
    body = b"\n\n  " + _rss(_item("Fine", extra="<atom10:link href='https://x.test/'/>"))
    _t, [s] = N.parse_feed(body, "https://s.test/", now=NOW)
    assert s["title"] == "Fine"


def test_links_and_dates_are_checked():
    body = _rss(
        _item("script link", link="javascript:alert(1)") +
        _item("relative", link="/news/2", guid="g2") +
        _item("from the future", link="https://s.test/f", date="Fri, 01 Jan 2100 00:00:00 +0000") +
        _item("no date", link="https://s.test/n", date=""))
    _t, items = N.parse_feed(body, "https://s.test/feed", now=NOW)
    by = {s["title"]: s for s in items}
    assert "script link" not in by
    assert by["relative"]["link"] == "https://s.test/news/2"
    assert by["from the future"]["published"] == NOW
    assert by["no date"]["published"] is None


def test_summaries_lose_wordpress_boilerplate_and_are_cut_at_a_word():
    text = "Big news here. The post Big news appeared first on Some Site."
    assert N.summarize(text) == "Big news here."
    long = "word " * 200
    out = N.summarize(long)
    assert len(out) <= N.SUMMARY_CHARS + 1 and out.endswith("…") and not out.endswith(" …")


# ── fetching: conditional gets, backoff ─────────────────────────────────────

class Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def close(self):
        pass


class FakeHttp:
    """answers by url; records the headers of every request"""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def get(self, url, headers=None, timeout=None, stream=None, allow_redirects=None):
        assert allow_redirects is False, "redirects are followed by hand, each hop checked"
        self.calls.append((url, dict(headers or {})))
        answer = self.answers.get(url)
        if answer is None:
            raise ConnectionError("no route")
        return answer() if callable(answer) else answer


@pytest.fixture()
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / "m.db"))
    # only the feeds a test adds: the curated list stays out of the way
    with N._conn(d) as conn:
        conn.execute("DELETE FROM news_feeds")
    return d


def _feed(db, url="https://wire.test/feed", name="Wire", group="major"):
    with N._conn(db) as conn:
        conn.execute("INSERT INTO news_feeds (url, name, grp, enabled, builtin, next_try_at) "
                     "VALUES (?, ?, ?, 1, 1, 0)", (url, name, group))
        return conn.execute("SELECT id FROM news_feeds WHERE url = ?", (url,)).fetchone()[0]


def _row(db, feed_id):
    with N._conn(db) as conn:
        return {f["id"]: f for f in N._feeds(conn)}[feed_id]


def test_the_curated_list_seeds_once_and_a_turned_off_one_stays_off(tmp_path):
    d = MusicDatabase(str(tmp_path / "s.db"))
    feeds = N.feed_list(d)
    assert len(feeds) == len(N.DEFAULT_FEEDS) and all(f["builtin"] and f["enabled"] for f in feeds)
    assert {f["group"] for f in feeds} <= set(N.GROUPS)
    assert len({url for _g, _n, url in N.DEFAULT_FEEDS}) == len(N.DEFAULT_FEEDS)
    first = feeds[0]
    assert N.set_feed_enabled(d, first["id"], False)
    with N._conn(d) as conn:
        N.seed_defaults(conn)
    assert not next(f for f in N.feed_list(d) if f["id"] == first["id"])["enabled"]


def test_a_built_in_feed_that_left_the_list_goes(tmp_path, monkeypatch):
    d = MusicDatabase(str(tmp_path / "s.db"))
    N.feed_list(d)
    monkeypatch.setattr(N, "DEFAULT_FEEDS", N.DEFAULT_FEEDS[1:])
    with N._conn(d) as conn:
        N.seed_defaults(conn)
    assert len(N.feed_list(d)) == len(N.DEFAULT_FEEDS)


def test_a_conditional_get_sends_the_validators_and_a_304_keeps_the_stories(db):
    fid = _feed(db)
    http = FakeHttp({"https://wire.test/feed": Resp(200, _rss(_item("Story one")),
                                                    {"ETag": '"v1"', "Last-Modified": "Mon, 30 Nov 2026"})})
    assert N.refresh_feeds(db, http, now=NOW, check=OPEN)["new"] == 1
    feed = _row(db, fid)
    assert (feed["etag"], feed["last_modified"], feed["fails"]) == ('"v1"', "Mon, 30 Nov 2026", 0)
    assert NOW + N.CHECK_EVERY_S <= feed["next_try_at"] <= NOW + N.CHECK_EVERY_S * 1.1

    # not due yet: not asked at all
    assert N.refresh_feeds(db, http, now=NOW + 60, check=OPEN)["asked"] == 0
    http.answers["https://wire.test/feed"] = Resp(304)
    later = feed["next_try_at"] + 1
    assert N.refresh_feeds(db, http, now=later, check=OPEN) == {"asked": 1, "new": 0, "failed": 0}
    sent = http.calls[-1][1]
    assert sent["If-None-Match"] == '"v1"' and sent["If-Modified-Since"] == "Mon, 30 Nov 2026"
    assert _row(db, fid)["etag"] == '"v1"'
    assert [s["title"] for s in N.read_stories(db, 1, mode="top")["stories"]] == ["Story one"]


def test_a_failing_feed_backs_off_3h_doubling_to_a_day_and_keeps_its_stories(db):
    fid = _feed(db)
    http = FakeHttp({"https://wire.test/feed": Resp(200, _rss(_item("Kept story")))})
    N.refresh_feeds(db, http, now=NOW, check=OPEN)
    http.answers["https://wire.test/feed"] = Resp(500)
    now = NOW
    waits = []
    for _ in range(6):
        now = _row(db, fid)["next_try_at"] + 1
        assert N.refresh_feeds(db, http, now=now, check=OPEN)["failed"] == 1
        waits.append(_row(db, fid)["next_try_at"] - now)
    hours = [w / 3600 for w in waits]
    assert 3 <= hours[0] <= 3.75 and 6 <= hours[1] <= 7.5 and 12 <= hours[2] <= 15
    assert all(24 <= h <= 30 for h in hours[3:]), hours
    feed = _row(db, fid)
    assert feed["fails"] == 6 and feed["last_error"] == "It answered 500"
    # showing cached stories: the failing feed's stories are still there
    assert [s["title"] for s in N.read_stories(db, 1, mode="top")["stories"]] == ["Kept story"]
    assert N.failing_feeds(db) == ["Wire"]
    # one good answer and it's back to normal
    http.answers["https://wire.test/feed"] = Resp(200, _rss(_item("Kept story")))
    N.refresh_feeds(db, http, now=now + 10 ** 6, check=OPEN)
    assert _row(db, fid)["fails"] == 0 and N.failing_feeds(db) == []


def test_one_hiccup_stays_quiet_but_a_real_outage_shows(db):
    t = 1_000_000.0
    with N._conn(db) as conn:
        conn.execute("UPDATE news_feeds SET enabled = 0")
        conn.execute("INSERT INTO news_feeds (url, name, grp, enabled, builtin, fails, ok_at, added_at) "
                     "VALUES ('https://a.test', 'Hiccup', 'major', 1, 0, 1, ?, ?)", (t - 600, t))
        conn.execute("INSERT INTO news_feeds (url, name, grp, enabled, builtin, fails, ok_at, added_at) "
                     "VALUES ('https://b.test', 'Down', 'major', 1, 0, 3, ?, ?)", (t - 600, t))
        conn.execute("INSERT INTO news_feeds (url, name, grp, enabled, builtin, fails, ok_at, added_at) "
                     "VALUES ('https://c.test', 'Stale', 'major', 1, 0, 1, ?, ?)", (t - 2 * 86400, t))
        conn.execute("INSERT INTO news_feeds (url, name, grp, enabled, builtin, fails, ok_at, added_at) "
                     "VALUES ('https://d.test', 'Never', 'major', 1, 0, 1, NULL, ?)", (t,))
    assert N.failing_feeds(db, now=t) == ["Down", "Never", "Stale"]


def test_the_jitter_is_bounded():
    assert N.next_try(0, 0, rand=lambda: 0.0) == N.CHECK_EVERY_S
    assert N.next_try(0, 1, rand=lambda: 1.0) == pytest.approx(3 * 3600 * 1.25)
    assert N.next_try(0, 30, rand=lambda: 1.0) == pytest.approx(24 * 3600 * 1.25)
    assert N.next_try(0, 30, rand=lambda: 0.0) == 24 * 3600


def test_one_broken_feed_never_stops_the_rest(db):
    _feed(db, "https://good.test/feed", "Good")
    _feed(db, "https://bad.test/feed", "Bad")
    _feed(db, "https://html.test/", "Html")
    http = FakeHttp({"https://good.test/feed": Resp(200, _rss(_item("Good story"))),
                     "https://html.test/": Resp(200, b"<html><body>hi</body></html>")})
    out = N.refresh_feeds(db, http, now=NOW, check=OPEN)
    assert out == {"asked": 3, "new": 1, "failed": 2}
    errors = {f["name"]: f["error"] for f in N.feed_list(db)}
    assert errors["Html"] == "That isn't an rss or atom feed"
    assert errors["Bad"].startswith("Couldn't reach it")


def test_every_redirect_hop_is_checked(db):
    _feed(db, "https://wire.test/feed")
    http = FakeHttp({"https://wire.test/feed": Resp(302, headers={"Location": "http://169.254.169.254/latest"})})
    blocked = []

    def check(url):
        if "169.254" in url:
            blocked.append(url)
            return False, "That address is on a private or local network"
        return True, ""

    assert N.refresh_feeds(db, http, now=NOW, check=check)["failed"] == 1
    assert blocked == ["http://169.254.169.254/latest"]
    assert [u for u, _h in http.calls] == ["https://wire.test/feed"], "the private hop was never asked"


def test_the_real_address_check_refuses_lan_feeds():
    # a literal address, so nothing is resolved
    ok, reason = N._check("http://192.168.1.10/feed")
    assert not ok and "private" in reason


def test_a_huge_feed_is_refused_not_read(db, monkeypatch):
    _feed(db)
    monkeypatch.setattr(N, "MAX_FEED_BYTES", 1000)
    http = FakeHttp({"https://wire.test/feed": Resp(200, b"<rss>" + b" " * 5000 + b"</rss>")})
    assert N.refresh_feeds(db, http, now=NOW, check=OPEN)["failed"] == 1
    assert N.feed_list(db)[0]["error"] == "It's too big to be a feed"


def test_stories_older_than_30_days_go_and_the_table_is_capped(db, monkeypatch):
    fid = _feed(db)
    old = "Mon, 01 Sep 2026 10:00:00 +0000"
    body = _rss(_item("Old", link="https://s.test/o", date=old) +
                "".join(_item(f"S{i}", link=f"https://s.test/{i}",
                              date=f"Sun, {20 + i} Nov 2026 10:00:00 +0000") for i in range(5)))
    monkeypatch.setattr(N, "MAX_ARTICLES", 3)
    N.refresh_feeds(db, FakeHttp({"https://wire.test/feed": Resp(200, body)}), now=NOW, check=OPEN)
    titles = [s["title"] for s in N.read_stories(db, 1, mode="top")["stories"]]
    assert titles == ["S4", "S3", "S2"]
    assert fid


def test_a_story_seen_again_keeps_its_id_and_its_first_seen_day(db):
    _feed(db)
    body = _rss(_item("Undated", link="https://s.test/u", date=""))
    http = FakeHttp({"https://wire.test/feed": Resp(200, body)})
    N.refresh_feeds(db, http, now=NOW, check=OPEN)
    [first] = N.read_stories(db, 1, mode="top")["stories"]
    N.refresh_feeds(db, http, now=NOW + 86400, force=True, check=OPEN)
    [again] = N.read_stories(db, 1, mode="top")["stories"]
    assert again["id"] == first["id"] and again["published"] == first["published"]


def test_og_images_are_looked_up_for_a_few_fresh_stories_only(db):
    _feed(db)
    body = _rss(_item("Fresh", link="https://s.test/fresh") +
                _item("Old", link="https://s.test/old", date="Mon, 16 Nov 2026 10:00:00 +0000"))
    page = b'<html><head><meta property="og:image" content="https://cdn.test/og.jpg"></head></html>'
    http = FakeHttp({"https://wire.test/feed": Resp(200, body), "https://s.test/fresh": Resp(200, page),
                     "https://s.test/old": Resp(200, page)})
    N.refresh_feeds(db, http, now=NOW, check=OPEN)
    assert N.lookup_images(db, http, now=NOW, check=OPEN) == 1
    assert [u for u, _ in http.calls if "s.test" in u] == ["https://s.test/fresh"]
    images = {s["title"]: s["image"] for s in N.read_stories(db, 1, mode="top")["stories"]}
    assert images == {"Fresh": "https://cdn.test/og.jpg", "Old": None}
    # asked once: a story with no image isn't asked again every run
    assert N.lookup_images(db, http, now=NOW, check=OPEN) == 0


# ── matching ────────────────────────────────────────────────────────────────

def _m(*names):
    return N.Matcher([{"key": N.norm(n), "name": n, "names": [n], "reason": "watchlist"} for n in names])


def _hit(matcher, title, summary="", cats=()):
    return [a["name"] for a in matcher.match(title, summary, cats)]


def test_a_full_name_in_the_title_matches_and_never_inside_another_word():
    m = _m("Arctic Monkeys", "Air", "Sigur Rós")
    assert _hit(m, "Arctic Monkeys announce a new album") == ["Arctic Monkeys"]
    assert _hit(m, "Airbnb launches a music series", "Air travel is up") == []
    assert _hit(m, "SIGUR ROS share a video") == ["Sigur Rós"]  # accents and case don't matter for full names


def test_a_one_word_name_needs_categories_or_context_in_the_summary():
    m = _m("Tool", "Yes", "Low")
    assert _hit(m, "The best tool for home recording", "This tool is great.") == []
    assert _hit(m, "Tool announce 2027 tour", "") == []  # no summary, no categories: not enough
    assert _hit(m, "Tool announce 2027 tour", "Tool will tour North America with a new album.") == ["Tool"]
    assert _hit(m, "Watch the new video", cats=["Tool"]) == ["Tool"]
    assert _hit(m, "Yes, it's real: vinyl is back", "Yes, sales are up again.") == []
    assert _hit(m, "Low Announce Farewell Tour", "The band Low will play their final shows.") == ["Low"]
    assert _hit(m, "Low prices on turntables", "Low prices everywhere this week.") == []


def test_a_name_of_common_words_isnt_a_part_of_a_longer_name():
    m = _m("The National", "Beach House")
    assert _hit(m, "The National Guard is deployed", "The National Guard arrived on Monday.") == []
    assert _hit(m, "The National share a new single",
                "The National have shared a new single from their next album.") == ["The National"]
    assert _hit(m, "Beach house prices soar", "A beach house costs more.") == []
    # music words all around it, still a different name
    assert _hit(m, "The National Guard band plays a concert",
                "The National Guard band played a concert at the base.") == []


def test_a_longer_name_swallows_the_short_one_inside_it():
    m = _m("Air", "Air Supply")
    assert _hit(m, "Air Supply announce a tour", "Air Supply will tour.") == ["Air Supply"]
    only_air = _m("Air")
    assert _hit(only_air, "Air Supply announce a tour", "Air Supply will tour in spring.") == []
    # two full names, one inside the other
    ratm = _m("Rage Against the Machine", "The Machine")
    assert _hit(ratm, "Rage Against the Machine reunite for one show") == ["Rage Against the Machine"]


def test_a_genre_category_is_not_the_band_with_that_name():
    m = _m("Live", "Mary J. Blige")
    assert _hit(m, "Concert review", cats=["Live", "Music"]) == []
    assert _hit(m, "Watch her on Fallon", cats=["Mary J. Blige"]) == ["Mary J. Blige"]


def test_a_lowercase_name_and_a_possessive():
    m = _m("glaive", "Tool")
    assert _hit(m, "glaive shares new single", "glaive's new single is out.") == ["glaive"]
    assert _hit(m, "Tool's Maynard talks the new album", "Tool's next album is done, he says.") == ["Tool"]


def test_ambiguous_rules():
    assert N.ambiguous("Tool") and N.ambiguous("311") and N.ambiguous("The National")
    assert N.ambiguous("Beach House") and N.ambiguous("MGMT") is True
    assert not N.ambiguous("Arctic Monkeys") and not N.ambiguous("Taylor Swift")


def _profile_db(tmp_path):
    d = MusicDatabase(str(tmp_path / "m.db"))
    with N._conn(d) as conn:
        conn.execute("DELETE FROM news_feeds")
    return d


def _seed_library(d):
    conn = d._get_connection()
    lib2_seed.track(conn, "Taylor Swift", "folklore", "cardigan")
    lib2_seed.artist(conn, "Taylor Swift", aliases=json.dumps(["Tay Tay Swift"]))
    lib2_seed.track(conn, "Wizkid", "Made in Lagos", "Ginger")
    # a second row for the same act, linked as an alias of the first
    tid = lib2_seed.artist(conn, "Wizkid")
    lib2_seed.artist(conn, "Starboy Wizkid", canonical_artist_id=tid)
    # a guest on a track you own isn't one of your artists
    lib2_seed.track(conn, "Wizkid", "Made in Lagos", "Essence", credit="Tems")
    # a catalogue row with nothing on disk isn't either
    lib2_seed.track(conn, "Unowned Act", "Nope", "x", owned=False)
    conn.commit()
    conn.close()


def test_a_profiles_artists_are_its_watchlist_plays_and_library(tmp_path):
    d = _profile_db(tmp_path)
    _seed_library(d)
    d.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    d.add_artist_to_watchlist("sp-boy", "boygenius", profile_id=1, source="spotify")
    artists = {a["name"]: a for a in N.profile_artists(d, 1)}
    assert set(artists) == {"Taylor Swift", "boygenius", "Wizkid"}
    assert artists["Taylor Swift"]["reason"] == "watchlist"
    assert artists["Taylor Swift"]["artist_id"] is not None
    assert "Tay Tay Swift" in artists["Taylor Swift"]["names"]
    assert artists["Taylor Swift"]["ids"]["spotify_artist_id"] == "sp-ts"
    assert artists["Wizkid"]["reason"] == "library"
    assert "Starboy Wizkid" in artists["Wizkid"]["names"]
    assert artists["boygenius"]["artist_id"] is None


def test_the_library_lookup_stays_on_indexes(tmp_path):
    d = _profile_db(tmp_path)
    _seed_library(d)
    from core.library2.sql_util import owned_sql
    conn = d._get_connection()
    plan = " ".join(str(tuple(r)) for r in conn.execute(
        f"EXPLAIN QUERY PLAN SELECT COALESCE(ar.canonical_artist_id, ar.id) FROM lib2_artists ar "
        f"WHERE {owned_sql('release_artist', 'ar')}").fetchall())
    for table in ("lib2_albums", "lib2_tracks", "lib2_track_files", "lib2_track_artists"):
        assert f"SCAN {table}" not in plan and f"SCAN owned" not in plan, plan
    plan = " ".join(str(tuple(r)) for r in conn.execute(
        "EXPLAIN QUERY PLAN SELECT canonical_artist_id, name, aliases FROM lib2_artists "
        "WHERE canonical_artist_id IN (1, 2)").fetchall())
    assert "SCAN lib2_artists" not in plan, plan
    conn.close()


def _stories(d, *items):
    fid = _feed(d)
    body = _rss("".join(items))
    N.refresh_feeds(d, FakeHttp({"https://wire.test/feed": Resp(200, body)}), now=time.time(), check=OPEN)
    return fid


def test_matches_are_per_profile(tmp_path):
    d = _profile_db(tmp_path)
    other = d.create_profile(name="sam")
    d.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    d.add_artist_to_watchlist("sp-md", "Mdou Moctar", profile_id=other, source="spotify")
    _stories(d, _item("Taylor Swift breaks a record", link="https://s.test/1"),
             _item("Mdou Moctar announce a tour", link="https://s.test/2"),
             _item("Nothing about anyone", link="https://s.test/4"))
    N.match_profile(d, 1)
    N.match_profile(d, other)
    assert [s["title"] for s in N.read_stories(d, 1)["stories"]] == ["Taylor Swift breaks a record"]
    assert [s["title"] for s in N.read_stories(d, other)["stories"]] == ["Mdou Moctar announce a tour"]
    # top stories are everyone's, but the artist chips are still yours
    top = {s["title"]: s["artists"] for s in N.read_stories(d, other, mode="top")["stories"]}
    assert len(top) == 3 and top["Taylor Swift breaks a record"] == []


def test_aliases_and_alias_rows_count(tmp_path):
    d = _profile_db(tmp_path)
    _seed_library(d)
    d.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _stories(d, _item("Tay Tay Swift breaks a record", link="https://s.test/1"),
             _item("Starboy Wizkid on his new album", link="https://s.test/3"),
             _item("Tems shares a new single", link="https://s.test/5"))
    N.match_profile(d, 1)
    mine = {s["title"]: s["artists"] for s in N.read_stories(d, 1)["stories"]}
    assert set(mine) == {"Starboy Wizkid on his new album", "Tay Tay Swift breaks a record"}
    [tay] = mine["Tay Tay Swift breaks a record"]
    assert (tay["name"], tay["reason"], tay["spotify_artist_id"]) == ("Taylor Swift", "watchlist", "sp-ts")
    assert tay["artist_id"] is not None
    [wiz] = mine["Starboy Wizkid on his new album"]
    assert (wiz["name"], wiz["reason"]) == ("Wizkid", "library")


def test_matching_only_reads_new_stories_until_the_artists_change(tmp_path, monkeypatch):
    d = _profile_db(tmp_path)
    d.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _stories(d, _item("Taylor Swift news", link="https://s.test/1"),
             _item("Phoebe Bridgers news", link="https://s.test/2"))
    assert N.match_profile(d, 1) == 1
    seen = []
    real = N.Matcher.match
    monkeypatch.setattr(N.Matcher, "match", lambda self, t, s="", c=(): seen.append(t) or real(self, t, s, c))
    assert N.match_profile(d, 1) == 0 and seen == []  # nothing new, nothing read
    d.add_artist_to_watchlist("sp-pb", "Phoebe Bridgers", profile_id=1, source="spotify")
    assert N.match_profile(d, 1) == 2 and len(seen) == 2  # the artists changed: everything again
    assert len(N.read_stories(d, 1)["stories"]) == 2


def test_a_disabled_feed_and_a_group_filter(tmp_path):
    d = _profile_db(tmp_path)
    a = _feed(d, "https://a.test/feed", "A", "metal")
    _feed(d, "https://b.test/feed", "B", "jazz")
    http = FakeHttp({"https://a.test/feed": Resp(200, _rss(_item("Metal story", link="https://a.test/1"))),
                     "https://b.test/feed": Resp(200, _rss(_item("Jazz story", link="https://b.test/1")))})
    N.refresh_feeds(d, http, now=time.time(), check=OPEN)
    assert [s["title"] for s in N.read_stories(d, 1, mode="top", group="jazz")["stories"]] == ["Jazz story"]
    N.set_feed_enabled(d, a, False)
    assert [s["title"] for s in N.read_stories(d, 1, mode="top")["stories"]] == ["Jazz story"]
    assert [g["id"] for g in N.groups(d)] == ["jazz"]


def test_hidden_stories_never_leave_a_page_short(tmp_path):
    d = _profile_db(tmp_path)
    _stories(d, *[_item(f"Story {i}", link=f"https://s.test/{i}", date=_ago(20 - i)) for i in range(10)])
    out = N.read_stories(d, 1, mode="top", limit=3, hidden=lambda s: s["title"] in ("Story 9", "Story 7"))
    assert [s["title"] for s in out["stories"]] == ["Story 8", "Story 6", "Story 5"] and out["has_more"]
    page2 = N.read_stories(d, 1, mode="top", limit=3, offset=3, hidden=lambda s: s["title"] in ("Story 9",))
    assert [s["title"] for s in page2["stories"]] == ["Story 5", "Story 4", "Story 3"]


# ── the inbox ───────────────────────────────────────────────────────────────

@pytest.fixture()
def _no_providers():
    for name in inbox.list_news_providers():
        inbox.unregister_news_provider(name)
    yield
    for name in inbox.list_news_providers():
        inbox.unregister_news_provider(name)


def test_watchlist_and_played_stories_land_in_the_inbox_library_ones_dont(tmp_path, _no_providers):
    d = _profile_db(tmp_path)
    _seed_library(d)
    d.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _stories(d, _item("Taylor Swift breaks a record", link="https://s.test/1", desc="all of them"),
             _item("Wizkid on his new album", link="https://s.test/2",
                   desc="Wizkid shares a new single from the album."))
    # the library story did match, for the news page
    N.match_profile(d, 1)
    assert len(N.read_stories(d, 1)["stories"]) == 2
    N.register_inbox_provider()
    assert inbox.collect_news(d, 1) == 1
    [item] = inbox.list_items(d, 1)
    assert (item["kind"], item["title"], item["artist_name"]) == (
        "artist_news", "Taylor Swift breaks a record", "Taylor Swift")
    assert item["payload"]["site"] == "Wire" and item["payload"]["url"] == "https://s.test/1"
    assert item["payload"]["summary"] == "all of them"
    # a refresh never resets a state someone chose
    inbox.set_state(d, 1, item["id"], "dismissed")
    inbox.collect_news(d, 1)
    assert inbox.unread_count(d, 1) == 0


def test_news_off_is_off_in_the_inbox_not_failed(tmp_path, _no_providers, monkeypatch):
    d = _profile_db(tmp_path)
    N.register_inbox_provider()
    monkeypatch.setattr(N, "enabled", lambda: False)
    assert inbox.collect_news(d, 1) is None


def test_a_pass_fetches_matches_and_fills_the_inbox(tmp_path, _no_providers):
    d = _profile_db(tmp_path)
    d.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _feed(d)
    N.register_inbox_provider()
    http = FakeHttp({"https://wire.test/feed": Resp(200, _rss(_item("Taylor Swift tour", link="https://s.test/1"))),
                     "https://s.test/1": Resp(200, b"<html></html>")})
    out = N.run_once(d, http, now=time.time(), check=OPEN)
    assert out["new"] == 1
    assert [i["title"] for i in inbox.list_items(d, 1)] == ["Taylor Swift tour"]


# ── the routes ──────────────────────────────────────────────────────────────

pytest.importorskip("flask")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import api.discover_routes as routes
    import web_server
    mdb = _profile_db(tmp_path)
    state = {"pid": 1, "admin": True}
    monkeypatch.setattr('database.music_database.get_database', lambda *a, **k: mdb)
    monkeypatch.setattr(routes, 'get_database', lambda *a, **k: mdb)
    monkeypatch.setattr('core.profile_context.get_current_profile_id', lambda: state["pid"])
    monkeypatch.setattr(routes, 'get_current_profile_id', lambda: state["pid"])
    monkeypatch.setattr('core.profile_context.is_admin_request', lambda: state["admin"])
    monkeypatch.setattr('core.image_cache.cached_image_url', lambda u: f"/api/image-cache/{len(u or '')}")
    nudged = []
    monkeypatch.setattr(N, "nudge", lambda force=False: nudged.append(force))
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client(), mdb, state, nudged


def test_the_news_route_for_you_and_top(client):
    http, mdb, _state, _n = client
    mdb.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _stories(mdb, _item("Taylor Swift tour", link="https://s.test/1",
                        extra='<media:content url="https://i.test/x.jpg" medium="image"/>'),
             _item("Someone else", link="https://s.test/2"))
    N.match_profile(mdb, 1)
    body = http.get('/api/discover/news').get_json()
    assert body["success"] and body["mode"] == "for-you"
    [story] = body["stories"]
    assert story["title"] == "Taylor Swift tour" and story["image"] == "/api/image-cache/20"
    assert story["source"]["name"] == "Wire" and story["saved"] is False
    assert body["groups"] == [{"id": "major", "label": "Major", "feeds": 1}] and body["failing"] == []
    top = http.get('/api/discover/news?mode=top').get_json()
    assert sorted(s["title"] for s in top["stories"]) == ["Someone else", "Taylor Swift tour"]
    assert http.get('/api/discover/news?group=polka').status_code == 400
    assert http.get('/api/discover/news?limit=lots').status_code == 400


def test_blocked_artists_never_show_in_news(client):
    http, mdb, _state, _n = client
    mdb.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _stories(mdb, _item("Taylor Swift tour", link="https://s.test/1"),
             _item("Nickelback announce a new album", link="https://s.test/2"),
             _item("Fine story", link="https://s.test/3"))
    N.match_profile(mdb, 1)
    mdb.add_blocklist_entry(1, 'artist', 'Taylor Swift')
    mdb.add_blocklist_entry(1, 'artist', 'Nickelback')
    assert http.get('/api/discover/news').get_json()["stories"] == []
    top = http.get('/api/discover/news?mode=top').get_json()
    assert [s["title"] for s in top["stories"]] == ["Fine story"]


def test_saving_a_story_keeps_it_in_the_inbox(client):
    http, mdb, _state, _n = client
    mdb.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _stories(mdb, _item("Taylor Swift tour", link="https://s.test/1"))
    N.match_profile(mdb, 1)
    sid = http.get('/api/discover/news').get_json()["stories"][0]["id"]
    assert http.post(f'/api/discover/news/{sid}/save').get_json()["success"]
    assert http.get('/api/discover/news').get_json()["stories"][0]["saved"] is True
    [saved] = inbox.list_items(mdb, 1, "saved")
    assert saved["title"] == "Taylor Swift tour" and saved["artist_name"] == "Taylor Swift"
    # the same story landing from the matcher later is the same inbox item
    N.register_inbox_provider()
    try:
        inbox.collect_news(mdb, 1)
    finally:
        inbox.unregister_news_provider("music-news")
    assert len(inbox._rows(mdb, 1, ("unread", "saved"))) == 1
    assert http.post('/api/discover/news/99999/save').status_code == 404


def test_feed_management_is_admin_only(client):
    http, mdb, state, nudged = client
    state["admin"] = False
    assert http.get('/api/discover/news/feeds').status_code == 403
    assert http.post('/api/discover/news/feeds', json={"url": "https://x.test/feed"}).status_code == 403
    assert http.put('/api/discover/news/feeds/1', json={"enabled": False}).status_code == 403
    assert http.delete('/api/discover/news/feeds/1').status_code == 403
    assert http.put('/api/discover/news/groups/metal', json={"enabled": False}).status_code == 403
    assert http.put('/api/discover/news/settings', json={"enabled": False}).status_code == 403
    assert http.post('/api/discover/news/refresh').status_code == 403
    assert nudged == []
    # a member still reads the news
    assert http.get('/api/discover/news').status_code == 200


def test_an_admin_manages_feeds(client):
    http, mdb, _state, nudged = client
    builtin = _feed(mdb, "https://wire.test/feed", "Wire", "metal")
    added = http.post('/api/discover/news/feeds', json={"url": "https://mine.test/rss", "group": "jazz"}).get_json()
    assert added["success"] and added["feed"]["name"] == "mine.test" and added["feed"]["group"] == "jazz"
    assert http.post('/api/discover/news/feeds', json={"url": "https://mine.test/rss"}).status_code == 400
    assert http.post('/api/discover/news/feeds', json={"url": "file:///etc/passwd"}).status_code == 400
    listed = http.get('/api/discover/news/feeds').get_json()
    assert {f["url"] for f in listed["feeds"]} == {"https://wire.test/feed", "https://mine.test/rss"}
    assert {g["id"] for g in listed["groups"]} == {"metal", "jazz"}
    assert http.put(f'/api/discover/news/feeds/{builtin}', json={"enabled": False}).get_json()["success"]
    assert http.put(f'/api/discover/news/feeds/{builtin}', json={"enabled": "no"}).status_code == 400
    assert http.delete(f'/api/discover/news/feeds/{builtin}').status_code == 400  # built in: turn it off
    assert http.delete(f'/api/discover/news/feeds/{added["feed"]["id"]}').get_json()["success"]
    assert http.delete('/api/discover/news/feeds/99999').status_code == 404
    assert http.put('/api/discover/news/groups/metal', json={"enabled": True}).get_json()["changed"] == 1
    assert http.put('/api/discover/news/groups/polka', json={"enabled": True}).status_code == 400
    assert http.post('/api/discover/news/refresh').get_json()["started"] and nudged[-1] is True


def test_the_news_switch(client, monkeypatch):
    http, _mdb, _state, nudged = client
    seen = {}
    from core.settings import config_manager
    real_get = config_manager.get
    monkeypatch.setattr(config_manager, 'set', lambda k, v: seen.update({k: v}))
    monkeypatch.setattr(config_manager, 'get', lambda k, d=None: seen[k] if k in seen else real_get(k, d))
    assert http.put('/api/discover/news/settings', json={"enabled": False}).get_json()["enabled"] is False
    assert seen == {"news.enabled": False}
    assert http.post('/api/discover/news/refresh').status_code == 400
    assert http.get('/api/discover/news').get_json()["enabled"] is False


def test_the_routes_never_fetch(client, monkeypatch):
    http, mdb, _state, _n = client
    monkeypatch.setattr(N, "refresh_feeds", lambda *a, **k: pytest.fail("a request fetched feeds"))
    monkeypatch.setattr(N, "lookup_images", lambda *a, **k: pytest.fail("a request fetched pages"))
    import requests
    monkeypatch.setattr(requests.Session, "request", lambda *a, **k: pytest.fail("a request reached the network"))
    _feed(mdb)
    for url in ('/api/discover/news', '/api/discover/news?mode=top', '/api/discover/news/feeds'):
        assert http.get(url).status_code == 200


def test_the_worker_starts_at_runtime_and_waits_out_an_upgrade():
    """the call site: start_runtime_services starts the worker through the
    migration gate (a refactor that drops it leaves news silently empty)"""
    import inspect

    import web_server
    src = inspect.getsource(web_server.start_runtime_services)
    assert "_news.start_worker(get_database)" in src
    assert "_defer_news(" in src
    loop = inspect.getsource(N.start_worker)
    assert "local_migration_active()" in loop and "register_inbox_provider()" in loop


# ── an artist's page, and telling you about artists you watch ───────────────

def test_an_artist_page_gets_its_stories_with_the_same_rules(tmp_path):
    d = _profile_db(tmp_path)
    _stories(d, _item("Mdou Moctar announce a tour", link="https://s.test/1"),
             _item("Air conditioning tips for summer", link="https://s.test/2"),
             _item("Air return with a new album", link="https://s.test/3", desc="The French duo Air share a single."),
             _item("Starboy Wizkid shares a new video", link="https://s.test/4"))
    assert [s["title"] for s in N.artist_stories(d, "Mdou Moctar")] == ["Mdou Moctar announce a tour"]
    assert [s["title"] for s in N.artist_stories(d, "Air")] == ["Air return with a new album"], \
        "a one-word name still needs the summary to agree"
    assert [s["title"] for s in N.artist_stories(d, "Wizkid", ["Starboy Wizkid"])] == \
        ["Starboy Wizkid shares a new video"], "its other names count too"
    assert N.artist_stories(d, "") == []


def test_watched_artists_in_the_news_notify_only_when_asked_and_only_new(tmp_path, monkeypatch):
    import core.profile_notify as PN
    sent = []
    monkeypatch.setattr(PN, "notify_profile", lambda pid, msg, kind="info", link=None: sent.append((pid, msg, link)))
    d = _profile_db(tmp_path)
    d.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _stories(d, _item("Taylor Swift breaks a record", link="https://s.test/1", date=_ago(0.2)))
    N.match_profile(d, 1)
    assert sent == [], "off by default"
    N.set_notify(d, 1, True)
    assert N.notify_on(d, 1)
    # the next new story about a watched artist is told; an old one isn't
    _feed(d, url="https://late.test/feed", name="Late")
    body = _rss(_item("Taylor Swift adds tour dates", link="https://s.test/2", date=_ago(0.05))
                + _item("Taylor Swift looks back", link="https://s.test/3", date=_ago(5)))
    N.refresh_feeds(d, FakeHttp({"https://late.test/feed": Resp(200, body)}), now=time.time(), check=OPEN)
    N.match_profile(d, 1)
    assert [m for _p, m, _l in sent] == ["Taylor Swift is in the news: Taylor Swift adds tour dates"]
    # a full re-match (the artists changed) never tells again
    sent.clear()
    N.match_profile(d, 1, full=True)
    assert sent == []


def test_a_full_rematch_matches_before_it_writes(tmp_path, monkeypatch):
    """the old matches are deleted next to the new ones: deleted first, the
    write lock was held through the whole matching pass"""
    d = _profile_db(tmp_path)
    d.add_artist_to_watchlist("sp-ts", "Taylor Swift", profile_id=1, source="spotify")
    _stories(d, _item("Taylor Swift breaks a record", link="https://s.test/1"),
             _item("Nothing about anyone", link="https://s.test/4"))
    N.match_profile(d, 1)
    open_while_matching = []
    real = N.Matcher.match
    seen_conns = []
    real_connect = N._connect

    def connect(database):
        conn = real_connect(database)
        seen_conns.append(conn)
        return conn

    monkeypatch.setattr(N, "_connect", connect)

    def spy2(self, *args, **kwargs):
        open_while_matching.append(any(c.in_transaction for c in seen_conns))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(N.Matcher, "match", spy2)
    N.match_profile(d, 1, full=True)
    assert open_while_matching and not any(open_while_matching)
    assert [s["title"] for s in N.read_stories(d, 1)["stories"]] == ["Taylor Swift breaks a record"]
