"""what music magazines write about the artists somebody plays"""

import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path

HOUR = 3600
KEPT = 14 * 24 * HOUR           # older news are none


def tick(ctx):
    return f"{len(_news(ctx, fresh=True))} articles"


def section(ctx, place, about):
    if place == "artist":
        found = _about(_news(ctx), [about["name"]])
        return {"title": "In the news", "items": [_card(a) for a in found[:12]], "keep_s": HOUR}
    found = _about(_news(ctx), _names(ctx))
    return {"title": "News about your artists", "items": [_card(a) for a in found[:20]], "keep_s": HOUR}


def page(ctx, path):
    news = _news(ctx)
    return {"title": "Artist news", "sections": [
        {"title": "About your artists", "items": [_card(a) for a in _about(news, _names(ctx))[:40]]},
        {"title": "Latest", "style": "list", "items": [_card(a) for a in news[:50]]}]}


def _names(ctx):
    played = ctx.ask("plays.top", of="artists", since="12m", limit=100)
    return [*(ctx.mine.get("names") or []), *(a["name"] for a in played)]


def _about(news, names):
    """the ones about one of these. a name in quotes is the title of something"""
    names = [n for n in names if len(n) > 1]
    if not names:
        return []
    these = {n.lower() for n in names}
    any_of = re.compile(r"(?<![\w“\"‘])(?:" + "|".join(re.escape(n) for n in names) + r")(?![\w”\"])")
    return [a for a in news if these & {x.lower() for x in a["about"]} or any_of.search(a["title"]) or any_of.search(a["text"])]


def _card(a):
    return {"title": a["title"], "subtitle": f"{a['from']} · {_ago(a['at'])}", "image": a["image"], "url": a["url"]}


def _ago(at):
    hours = max(0, int((time.time() - at) / HOUR))
    return "just now" if hours < 1 else f"{hours} h ago" if hours < 24 else f"{hours // 24} d ago"


def _news(ctx, fresh=False):
    """from its own file. asked again when that is over two hours old"""
    kept = Path(ctx.folder) / "news.json"
    feeds = ctx.settings.get("feeds") or []
    try:
        old = json.loads(kept.read_text("utf-8"))
    except (OSError, ValueError):
        old = {}
    if not fresh and old.get("feeds") == feeds and time.time() - old.get("at", 0) < 2 * HOUR:
        return old["news"]
    with ThreadPoolExecutor(8) as several:
        read = list(several.map(lambda f: _read(ctx, f), feeds))
    known = {a["url"]: a for one in read for a in one}
    # a magazine that doesn't answer right now keeps what it had
    for a in old.get("news", []):
        if time.time() - a["at"] < KEPT:
            known.setdefault(a["url"], a)
    news = sorted(known.values(), key=lambda a: -a["at"])[:600]
    kept.write_text(json.dumps({"feeds": feeds, "at": time.time(), "news": news}), "utf-8")
    return news


def _read(ctx, feed):
    try:
        asked = urllib.request.Request(feed, headers={"User-Agent": "SoulSync artist news/1.0"})
        with urllib.request.urlopen(asked, timeout=6) as r:
            tree = ET.fromstring(r.read(3_000_000))
    except Exception as exc:
        ctx.log(f"{feed}: {exc}")
        return []
    for one in tree.iter():     # media:thumbnail is thumbnail, and atom reads like rss
        one.tag = str(one.tag).split("}")[-1]
    whose = _name(tree.findtext("channel/title") or tree.findtext("title") or "", feed)
    return [a for a in (_article(i, whose) for i in tree.iter() if i.tag in ("item", "entry")) if a]


def _name(title, feed):
    """"Music News | First For Music News | NME" is NME, and "RSS: News" nobody's name"""
    parts = [p.strip() for p in re.split(r"\s[-–|]\s|:\s", title)]
    named = [p for p in parts if p and not re.search(r"\b(?:news|rss|feed|magazine|articles)\b", p, re.I)]
    where = re.sub(r"^www\.", "", feed.split("/")[2]).split(".")[0]
    return named[0] if named else {"rollingstone": "Rolling Stone"}.get(where, where.title())


def _article(item, whose):
    title, at = _plain(item.findtext("title")), _when(item)
    links = [(x.get("href") or x.text or "").strip() for x in item.findall("link") if x.get("rel") in (None, "alternate")]
    if not title or not at or time.time() - at > KEPT or not links or not links[0].startswith("https://"):
        return None
    inside = item.findtext("description") or item.findtext("summary") or item.findtext("content") or ""
    picture = next((e.get("url") for tag in ("thumbnail", "content") for e in item.iter(tag) if e.get("url")), "")
    if not picture:
        shown = re.search(r'<img[^>]+src="(https://[^"]+)"', inside)
        enclosed = item.find("enclosure")
        picture = shown[1] if shown else enclosed.get("url", "") if enclosed is not None else ""
    # magazines say who an article is about
    about = [c.text or c.get("term") or "" for c in item.findall("category")] + (item.findtext("keywords") or "").split(",")
    return {"title": title, "url": links[0], "at": min(at, time.time()), "from": whose, "text": _plain(inside)[:400],
            "about": [_plain(x) for x in about if x.strip()][:40], "image": picture if picture.startswith("https://") else ""}


def _when(item):
    said = next((x for x in map(item.findtext, ("pubDate", "published", "updated", "date")) if x), "").strip()
    for read in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            return read(said).timestamp()
        except (TypeError, ValueError):
            pass
    return None


def _plain(text):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", text or "")).split())
