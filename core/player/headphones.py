"""an equalizer curve for a pair of headphones, by its name (#3059).

autoeq (github.com/jaakkopasanen/AutoEq, mit) turns the measurements of
oratory1990, crinacle, rtings and others into parametric eq files: one per
model and who measured it, near nine thousand. its list is one page of links,
kept on disk for two weeks and read when somebody searches, so it costs no
memory in between. a file is fetched when it's picked. nothing but its
address is ever sent.
"""

from __future__ import annotations

import os
import re
import threading
import time
import unicodedata
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

import requests

from utils.logging_config import get_logger

logger = get_logger("player.headphones")

BASE = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results"
KEEP_S = 14 * 86400
RETRY_S = 600
MOST = 30
# whose measurement comes first when a model has several: autoeq's own order
FIRST = ("oratory1990", "crinacle", "Rtings", "Innerfidelity")

_LINE = re.compile(r"^- \[(?P<name>.+)\]\(\./(?P<path>[^\s]+)\) by (?P<by>.+)$")
_lock = threading.Lock()
_tried = 0.0


class HeadphonesError(RuntimeError):
    """what went wrong, in words for a person"""


def _file() -> str:
    from core.data_dir import data_path
    return data_path("autoeq_index.md")


def _get(url: str, most: int) -> str:
    r = requests.get(url, timeout=(6, 20), stream=True)
    try:
        r.raise_for_status()
        body = r.raw.read(most + 1, decode_content=True)
    finally:
        r.close()
    if len(body) > most:
        raise ValueError("too big to be one")
    return body.decode("utf-8", "replace")


def _index() -> str:
    """the list's text. an old one is better than none"""
    global _tried
    path = _file()
    with _lock:
        try:
            age = time.time() - os.path.getmtime(path)
        except OSError:
            age = None
        if (age is None or age > KEEP_S) and time.time() - _tried > RETRY_S:
            _tried = time.time()
            try:
                text = _get(f"{BASE}/INDEX.md", 8_000_000)
                if not any(_LINE.match(x) for x in text.splitlines()):
                    raise ValueError("it isn't the list")
                with open(path + ".new", "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(path + ".new", path)
                return text
            except Exception as e:  # noqa: BLE001
                logger.info("couldn't get autoeq's list: %s", e)
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            raise HeadphonesError("The list of headphones can't be reached right now.") from None


def _plain(s: str) -> str:
    """as it's searched: no accents, no case, no dashes ("WH-1000XM5" is "wh1000xm5")"""
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s.lower() if c.isalnum() or c == " ")


def _rank(name: str, by: str, wanted: str) -> tuple:
    plain = _plain(name)
    whose = next((i for i, f in enumerate(FIRST) if by.startswith(f)), len(FIRST))
    return (plain != wanted, not plain.startswith(wanted), len(plain), plain, whose, by)


def search(query: Any) -> List[Dict[str, str]]:
    """``[{id, name, by}]``: the models with every word of it in their name, the closest first"""
    wanted = " ".join(_plain(str(query or "")).split())
    if len(wanted) < 2:
        return []
    words = wanted.split()
    found = []
    for line in _index().splitlines():
        m = _LINE.match(line)
        if not m:
            continue
        plain = _plain(m["name"])
        packed = plain.replace(" ", "")
        if all(w in plain or w in packed for w in words) or wanted.replace(" ", "") in packed:
            found.append(m)
    found.sort(key=lambda m: _rank(m["name"], m["by"], wanted))
    return [{"id": unquote(m["path"]), "name": m["name"], "by": m["by"]} for m in found[:MOST]]


def curve(headphones_id: Any) -> Optional[Dict[str, str]]:
    """``{id, name, by, text}``, its parametric eq file as it is. None: not in the list"""
    for line in _index().splitlines():
        m = _LINE.match(line)
        if m and unquote(m["path"]) == headphones_id:
            break
    else:
        return None
    path = m["path"]
    try:
        text = _get(f"{BASE}/{path}/{path.rsplit('/', 1)[-1]}%20ParametricEQ.txt", 64_000)
    except Exception as e:  # noqa: BLE001
        logger.info("couldn't get autoeq's file for %s: %s", headphones_id, e)
        raise HeadphonesError("That one's file can't be reached right now.") from None
    return {"id": headphones_id, "name": m["name"], "by": m["by"], "text": text}
