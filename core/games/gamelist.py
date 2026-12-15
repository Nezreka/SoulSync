"""read an existing collection's metadata: Batocera / EmulationStation /
ES-DE gamelist.xml files (#2776).

two layouts:

- ``batocera`` (also RetroPie and classic EmulationStation when gamelists
  sit in the rom folders): ``<root>/roms/<system>/gamelist.xml``, media
  named in the XML (``./images/x.png``) relative to that folder.
- ``esde``: gamelists in their own tree (``<gamelists>/<system>/gamelist.xml``),
  roms under ``<roms>/<system>/``, and media found by file name under
  ``<media>/<system>/<covers|screenshots|...>/`` (ES-DE names each file
  after the rom, without writing it in the XML). an ES-DE gamelist that
  does name media is used as written.

a gamelist is only read: nothing here writes, renames or touches a file.
paths the XML writes as another machine saw them (``/userdata/roms/...``)
go through the user's path remaps first.
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from core.games.media_refs import DirCache, exts_for, remap
from core.games.platform_folders import detect_platforms, guess_system

LAYOUT_BATOCERA = "batocera"
LAYOUT_ESDE = "esde"

# XML media tag -> soulsync art kind, in the order a tag wins a kind
_TAG_KINDS: tuple[tuple[str, str], ...] = (
    ("thumbnail", "boxart"),
    ("cover", "boxart"),
    ("boxart", "boxart"),
    ("titleshot", "title_screen"),
    ("titlescreen", "title_screen"),
    ("screenshot", "screenshot"),
    ("marquee", "marquee"),
    ("wheel", "marquee"),
    ("fanart", "fanart"),
    ("boxback", "backcover"),
    ("video", "video"),
    ("manual", "manual"),
)
# ES-DE's downloaded_media folder per kind
ESDE_MEDIA_DIRS: dict[str, tuple[str, ...]] = {
    "boxart": ("covers",),
    "screenshot": ("screenshots",),
    "title_screen": ("titlescreens",),
    "marquee": ("marquees",),
    "fanart": ("fanart",),
    "backcover": ("backcovers",),
    "video": ("videos",),
    "manual": ("manuals",),
}
FIELD_LABELS = {
    "name": "Title", "summary": "Description", "release_date": "Release date",
    "developer": "Developer", "publisher": "Publisher", "genres": "Genre",
    "max_players_offline": "Players", "rating": "Rating",
}
_MAX_XML_BYTES = 256 * 1024 * 1024
_DATE_RE = re.compile(r"^(\d{4})(\d{2})?(\d{2})?")


class GamelistError(ValueError):
    pass


@dataclass
class SystemSource:
    folder: str
    system: str | None
    gamelist: str | None
    rom_dir: str
    media_dir: str | None = None  # ES-DE downloaded_media/<system>
    options: list[str] = field(default_factory=list)
    state: str = "mapped"


@dataclass
class Entry:
    folder: str
    system: str | None
    raw_path: str
    rom_path: str | None
    rel_path: str
    fields: dict
    media: dict[str, str]
    ids: dict
    hidden: bool = False
    is_folder: bool = False
    source: str = "gamelist"
    # a source's own id for the record (a RomM rom id); else folder + path
    ext_key: str | None = None

    def key(self) -> str:
        return f"{self.folder}:{self.rel_path.lower()}"


# ── discovery ────────────────────────────────────────────────────────────
def discover(
    layout: str, root: str, *, gamelist_root: str | None = None,
    media_root: str | None = None, overrides: dict[str, str] | None = None,
) -> list[SystemSource]:
    """the systems a collection has gamelists for, each with its console"""
    if layout == LAYOUT_ESDE:
        gl_root = Path(gamelist_root or "")
        if not gl_root.is_dir():
            raise GamelistError(f"not a folder: {gamelist_root}")
        rom_root = Path(root)
        if (rom_root / "roms").is_dir() and not any((rom_root / c.name).is_dir() for c in gl_root.iterdir()):
            rom_root = rom_root / "roms"
        out = []
        for child in sorted(gl_root.iterdir(), key=lambda p: p.name.lower()):
            xml = child / "gamelist.xml"
            if not child.is_dir() or not xml.is_file():
                continue
            code, options = guess_system(child.name, overrides)
            out.append(SystemSource(
                folder=child.name, system=code, gamelist=str(xml), rom_dir=str(rom_root / child.name),
                media_dir=str(Path(media_root) / child.name) if media_root else None,
                options=options, state="mapped" if code else ("ambiguous" if len(options) > 1 else "unknown"),
            ))
        return out
    detected = detect_platforms(root, overrides)
    out = []
    for f in detected["folders"]:
        xml = Path(f["path"]) / "gamelist.xml"
        out.append(SystemSource(
            folder=f["folder"], system=f["system"], gamelist=str(xml) if xml.is_file() else None,
            rom_dir=f["path"], options=f["options"], state=f["state"],
        ))
    return [s for s in out if s.gamelist]


# ── parsing ──────────────────────────────────────────────────────────────
def _text(el: ET.Element, tag: str) -> str | None:
    child = el.find(tag)
    if child is None or child.text is None:
        return None
    text = child.text.strip()
    return text or None


def parse_date(raw: str | None) -> str | None:
    """gamelist dates are 19901121T000000; a bare year or year+month is kept
    as far as it goes"""
    if not raw:
        return None
    text = raw.strip()
    m = _DATE_RE.match(text)
    # 0000 and the unix epoch are what scrapers write for "unknown"
    if not m or m.group(1) == "0000" or text.startswith("19700101"):
        return None
    y, mo, d = m.group(1), m.group(2), m.group(3)
    if mo and d:
        return f"{y}-{mo}-{d}"
    return f"{y}-{mo}" if mo else y


def parse_players(raw: str | None) -> int | None:
    """'1-2' -> 2, '4' -> 4, '1+' -> 1"""
    if not raw:
        return None
    nums = [int(n) for n in re.findall(r"\d+", raw)]
    return max(nums) if nums else None


def parse_genres(raw: str | None) -> str | None:
    if not raw:
        return None
    parts = [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]
    return json.dumps(parts) if parts else None


def parse_rating(raw: str | None) -> float | None:
    """gamelists rate 0..1; soulsync (like IGDB) 0..100"""
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if value <= 0:
        return None
    return round(value * 100, 1) if value <= 1 else round(min(value, 100.0), 1)


def _check_xml(path: Path) -> None:
    try:
        size = path.stat().st_size
    except OSError as err:
        raise GamelistError(f"can't read {path.name}: {err.strerror or err}") from err
    if size > _MAX_XML_BYTES:
        raise GamelistError(f"{path.name} is too big to be a gamelist")


def iter_game_elements(path: Path):
    """the <game> and <folder> elements of a gamelist, streamed.

    read with expat directly so any entity declaration (internal ones that
    expand, the billion laughs, external ones that read other files) stops
    the read wherever it sits in the file and whatever its encoding: a
    gamelist never declares entities"""
    from xml.parsers import expat

    parser = expat.ParserCreate()
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)

    def refuse(*_args):
        raise GamelistError(f"{path.name} declares XML entities; not reading it")

    parser.EntityDeclHandler = refuse
    parser.UnparsedEntityDeclHandler = refuse
    parser.ExternalEntityRefHandler = refuse
    stack: list[ET.Element] = []
    done: list[ET.Element] = []

    def start(tag, attrs):
        el = ET.Element(tag, attrs)
        if len(stack) >= 2:
            stack[-1].append(el)
        stack.append(el)

    def end(tag):
        el = stack.pop()
        if len(stack) == 1 and el.tag in ("game", "folder"):
            done.append(el)

    def text(data):
        if len(stack) >= 2:
            el = stack[-1]
            el.text = (el.text or "") + data

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    parser.buffer_text = True
    try:
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(1 << 20)
                parser.Parse(chunk, not chunk)
                yield from done
                done.clear()
                if not chunk:
                    break
    except expat.ExpatError as err:
        raise GamelistError(f"{path.parent.name}/{path.name} isn't valid XML: {err}") from err
    except OSError as err:
        raise GamelistError(f"can't read {path.name}: {err.strerror or err}") from err


def _resolve_in(base: str, raw: str, remaps) -> str:
    """a path from the XML as this container sees it"""
    text = raw.strip()
    if text.startswith(("./", ".\\")) or not (text.startswith(("/", "\\", "~")) or re.match(r"^[A-Za-z]:", text)):
        return os.path.normpath(os.path.join(base, text))
    return os.path.normpath(remap(text, remaps))


def parse_file(src: SystemSource, remaps, dircache: DirCache | None = None) -> list[Entry]:
    """every game entry in one system's gamelist"""
    if not src.gamelist:
        return []
    path = Path(src.gamelist)
    _check_xml(path)
    cache = dircache or DirCache()
    xml_dir = str(path.parent)
    entries: list[Entry] = []
    for el in iter_game_elements(path):
        raw = _text(el, "path")
        if raw:
            entries.append(_entry(src, el, raw, xml_dir, remaps, cache))
    return entries


def _entry(src: SystemSource, el: ET.Element, raw: str, xml_dir: str, remaps, cache: DirCache) -> Entry:
    rom_path = _resolve_in(src.rom_dir, raw, remaps)
    try:
        rel = os.path.relpath(rom_path, src.rom_dir)
    except ValueError:
        rel = raw
    if rel.startswith(".."):
        rel = raw.lstrip("./\\")
    rel = rel.replace("\\", "/")
    fields = {
        "name": _text(el, "name"),
        "summary": _text(el, "desc"),
        "release_date": parse_date(_text(el, "releasedate")),
        "developer": _text(el, "developer"),
        "publisher": _text(el, "publisher"),
        "genres": parse_genres(_text(el, "genre")),
        "max_players_offline": parse_players(_text(el, "players")),
        "rating": parse_rating(_text(el, "rating")),
    }
    fields = {k: v for k, v in fields.items() if v not in (None, "")}
    media: dict[str, str] = {}
    # media is relative to the gamelist's own folder (batocera keeps both
    # in the rom folder; legacy ES can keep gamelists elsewhere)
    media_base = xml_dir if src.media_dir is None else src.rom_dir
    for tag, kind in _TAG_KINDS:
        value = _text(el, tag)
        if value and kind not in media:
            media[kind] = _resolve_in(media_base, value, remaps)
    image = _text(el, "image")
    if image:
        target = _resolve_in(media_base, image, remaps)
        # batocera's <image> is the box when there's no <thumbnail>, else
        # the screenshot (or a mix) shown beside it
        media.setdefault("boxart" if "boxart" not in media else "screenshot", target)
    if src.media_dir:
        stem = rel[: -len(Path(rel).suffix)] if Path(rel).suffix else rel
        for kind, dirs in ESDE_MEDIA_DIRS.items():
            if kind in media:
                continue
            for d in dirs:
                folder = os.path.join(src.media_dir, d, *Path(stem).parent.parts)
                hit = cache.find_stem(folder, Path(stem).name, exts_for(kind))
                if hit:
                    media[kind] = hit
                    break
    ids = {}
    if el.get("id") and "screenscraper" in (el.get("source") or "").lower():
        ids["screenscraper"] = el.get("id")
    for tag in ("md5", "crc32", "sha1"):
        value = _text(el, tag)
        if value and re.fullmatch(r"[0-9a-fA-F]{8,40}", value):
            ids[tag] = value.lower()
    hidden = (_text(el, "hidden") or "").lower() == "true"
    return Entry(
        folder=src.folder, system=src.system, raw_path=raw, rom_path=rom_path, rel_path=rel,
        fields=fields, media=media, ids=ids, hidden=hidden, is_folder=el.tag == "folder",
    )
