"""Games acquisition search across Prowlarr (torrent/usenet) and Soulseek (slskd).

Mirrors ``core/video/prowlarr_search.py`` and ``core/video/slskd_search.py``:
reuses SoulSync's shared ``ProwlarrClient``, ``slskd_throttle``, and
``config_manager`` (read-only) without modifying any music or video module.

Cartridge vs disc strategy (docs/design-games.md §5):
- **Cartridge systems** (SNES, NES, GBA, N64, Genesis, ...): runs single-title
  queries AND cartridge full-set queries (No-Intro sets) so the pipeline can
  grab a full set and extract only wanted titles.
- **Disc systems** (PS1/PS2/PS3/Xbox/Xbox 360/GameCube/Dreamcast/Saturn/Sega CD/PSP): runs
  single-title queries ONLY. Redump full sets are hundreds of GB to TBs and
  are explicitly rejected.
- **Soulseek (slskd)**: first-class acquisition source alongside Prowlarr
  torrent and usenet; candidates enter the exact same ranker and downstream
  DAT hash-verification gate.
"""

from __future__ import annotations

import re
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any, Callable

import requests

from core.games.organization import clean_game_title
from core.games.systems import (
    ARCHIVE_EXTS,
    SYSTEM_SPECS,
    allows_set_extraction,
    is_disc_system,
    is_system_excluded,
    newznab_categories_for,
    search_aliases_for,
    valid_extensions_for,
)
from core.slskd_throttle import note_rate_limited, reserve_search_slot
from utils.logging_config import get_logger

logger = get_logger("games_search")

_UNSAFE_EXTS = frozenset({
    ".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".lnk", ".ps1",
    ".vbs", ".js", ".jar", ".sh", ".dll", ".apk", ".dmg", ".pkg",
})

_SET_PACK_RE = re.compile(
    r"(?i)(?:\b(?:rom\s*set|romset|full\s*set|complete\s*set|"
    r"complete\s*rom|goodset|good(?:snes|nes|gba|gbx|n64|gen)|all\s*roms|"
    r"1g1r\s*(?:set|pack|collection)|full\s*collection|complete\s*collection|"
    r"mega\s*pack|rom\s*pack|game\s*pack|series\s*pack|franchise\s*pack|"
    r"complete\s*series|all\s*games|anthology|trilogy|quadrilogy|collection\s*pack)\b|"
    # Multi-title numbered bundles like "Twisted Metal 1, 2, 3, 4", "1-4", "1 + 2 + 3", "1 & 2"
    r"\b1\s*,\s*2\b|\b1\s*[-–]\s*[2-9]\b|\b1\s*[+&]\s*2\b|\b[2-9]\s*in\s*1\b|"
    r"\(\s*(?:full|complete)\s+colle)"
)

# Standalone "collection" or "bundle" tag (applied only when the wanted game's own
# title doesn't legitimately include the word, e.g. "Namco Museum Collection").
_SOFT_BUNDLE_RE = re.compile(r"(?i)\b(?:collection|bundle|pack)\b")

_BAD_DUMP_TITLE_RE = re.compile(r"\[(?:b\d*|h[^\]]*|t\d*|T[+-][^\]]*)\]", re.IGNORECASE)
# a fan patch of the game ("The Legend of Zelda [Relocalized] (North America)"):
# never in a DAT, so it can never verify
_FAN_PATCH_RE = re.compile(
    r"[\[(][^\])]*\b(?:relocali[sz]ed|hack(?:ed)?|translat(?:ed|ion)|fan[\s_-]*patch|patched)\b[^\])]*[\])]",
    re.IGNORECASE,
)
_CHD_HINT_RE = re.compile(r"(?i)(?:\.chd\b|\bchd\b)")
_ISO_HINT_RE = re.compile(r"(?i)(?:\.(?:iso|bin|cue|img|gdi|gcm|pbp|ccd|ecm|mdf|mds)\b|\b(?:iso|bin/cue|bin\+cue|pbp)\b)")
_RVZ_HINT_RE = re.compile(r"(?i)(?:\.rvz\b|\brvz\b)")

# Non-game media releases that frequently share titles with classic games (e.g.
# "Twisted Metal" TV series, soundtracks/OSTs, movies, comics/books).
_NON_GAME_MEDIA_RE = re.compile(
    r"(?i)(?:\bS\d{1,2}E\d{1,2}\b|\bS\d{2}\b|\bSeason\s*\d+\b|\bComplete\s+Series\b|"
    r"\b(?:2160p|1080p|720p|480p|WEB-DL|WEBRip|BluRay|BDRip|BRRip|HDRip|HDTV|DVDRip|"
    r"x264|x265|H\.?264|H\.?265|HEVC|REMUX|AMZN|NF|DSNP|HMAX|PCOK|ATVP)\b|"
    r"\b(?:OST|Original\s+Soundtrack|Soundtrack|FLAC|320kbps|V0|MP3|Audiobook|EPUB|PDF|CBR|CBZ)\b|"
    r"\.(?:mkv|mp4|avi|mov|m4v|flac|mp3|ogg|wav|m4a|epub|pdf|cbr|cbz)\b|"
    # game music rips share a game's exact name and console tag: VGMPP / hcs64
    # packs, "[MUSIC RIPS ONLY_NOT ROMS]", "Nintendo Music (Tracks)", "[Nintendo AFC]"
    # (Twilight Princess, Wind Waker, SSX 3 and RE4 were grabbed as games)
    r"\b(?:VGMPP|VGM|hcs64|BGM|music[\s_-]*rips?|not[\s_-]*roms|nintendo[\s_-]*music|"
    r"sound[\s_-]*tracks?|game[\s_-]*music)\b|\(tracks\)|\b(?:nintendo|ea)?[\s_-]*afc\])"
)

# Platform fingerprints used to reject releases explicitly tagged for a DIFFERENT
# platform (e.g. PS2/PS3/PSP/PC repacks when searching for a PS1 game).
_PLATFORM_MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # a disc's product code says its console: PS1's run 0xxxx/1xxxx (and
    # SCUS-94xxx), PS2's 2xxxx/5xxxx (and SCUS-97xxx). "Playstation One" is
    # how a share's folder says it
    ("psx", re.compile(r"(?i)(?<![a-z0-9])(?:ps1|psx|psone|playstation[\s_-]*(?:1|one)|sony\s*-\s*playstation(?![\s0-9]*[2345p])|s[lc](?:us|es|ps|pm)[-_ .]?(?:[01]\d|94)\d\.?\d\d)(?![a-z0-9])")),
    ("ps2", re.compile(r"(?i)(?<![a-z0-9])(?:ps2|playstation[\s_-]*(?:2|two)|pcsx2|s[lc](?:us|es|ps|pm)[-_ .]?(?:[25]\d|97)\d\.?\d\d)(?![a-z0-9])")),
    ("ps3", re.compile(r"(?i)(?<![a-z0-9])(?:ps3|playstation\s*3|rpcs3|b[lc](?:us|es|js|as)[-_ ]?\d{5})(?![a-z0-9])")),
    ("ps4", re.compile(r"(?i)(?<![a-z0-9])(?:ps4|playstation\s*4|cusa[-_ ]?\d{5})(?![a-z0-9])")),
    ("ps5", re.compile(r"(?i)(?<![a-z0-9])(?:ps5|playstation\s*5|ppsa[-_ ]?\d{5})(?![a-z0-9])")),
    ("psp", re.compile(r"(?i)(?<![a-z0-9])(?:psp|playstation\s*portable|ppsspp|u[lc](?:us|es|js)[-_ ]?\d{5})(?![a-z0-9])")),
    ("vita", re.compile(r"(?i)(?<![a-z0-9])(?:ps\s*vita|psvita|vita)(?![a-z0-9])")),
    ("xbox360", re.compile(r"(?i)(?<![a-z0-9])(?:x360|xbox[\s_-]*360)(?![a-z0-9])")),
    ("xbox-one", re.compile(r"(?i)(?<![a-z0-9])(?:xbox[\s_-]*(?:one|series)|xsx)(?![a-z0-9])")),
    ("xbox", re.compile(r"(?i)(?<![a-z0-9])xbox(?![\s_-]*(?:360|one|series)|[a-z0-9])")),
    ("switch", re.compile(r"(?i)(?<![a-z0-9])(?:nintendo\s*switch|nsw|nsp|xci|ryujinx|yuzu)(?![a-z0-9])")),
    ("wiiu", re.compile(r"(?i)(?<![a-z0-9])(?:wii[\s._-]*u|cemu)(?![a-z0-9])")),
    ("wii", re.compile(r"(?i)(?<![a-z0-9])(?:wii(?![\s._-]*u\b)|wbfs)(?![a-z0-9])")),
    ("3ds", re.compile(r"(?i)(?<![a-z0-9])(?:3ds|cia|citra)(?![a-z0-9])")),
    ("gc", re.compile(r"(?i)(?<![a-z0-9])(?:gamecube|gcn|ngc)(?![a-z0-9])")),
    ("dc", re.compile(r"(?i)(?<![a-z0-9])(?:dreamcast)(?![a-z0-9])")),
    ("saturn", re.compile(r"(?i)(?<![a-z0-9])(?:sega\s*saturn|saturn)(?![a-z0-9])")),
    ("snes", re.compile(r"(?i)(?<![a-z0-9])(?:snes|super\s*nintendo|super\s*famicom)(?![a-z0-9])")),
    ("nes", re.compile(r"(?i)(?<![a-z0-9])(?:nes|(?<!super )famicom|(?<!super )nintendo entertainment system)(?![a-z0-9])")),
    ("n64", re.compile(r"(?i)(?<![a-z0-9])(?:n64|nintendo\s*64)(?![a-z0-9])")),
    ("gb", re.compile(r"(?i)(?<![a-z0-9])(?:gb|game\s*boy(?!\s*(?:advance|color)))(?![a-z0-9])")),
    ("sms", re.compile(r"(?i)\b(?:sms|master system)\b")),
    ("gg", re.compile(r"(?i)\b(?:gg|game gear)\b")),
    ("pce", re.compile(r"(?i)\b(?:pc engine|pce|tg16|turbografx-?16)\b")),
    ("atari2600", re.compile(r"(?i)\batari\s*2600\b")),
    ("gba", re.compile(r"(?i)(?<![a-z0-9])(?:gba|game\s*boy\s*advance)(?![a-z0-9])")),
    ("gbc", re.compile(r"(?i)(?<![a-z0-9])(?:gbc|game\s*boy\s*color)(?![a-z0-9])")),
    ("nds", re.compile(r"(?i)(?<![a-z0-9])(?:nds|nintendo\s*ds)(?![a-z0-9])")),
    ("genesis", re.compile(r"(?i)(?<![a-z0-9])(?:sega\s*genesis|genesis|mega\s*drive|megadrive)(?![a-z0-9])")),
    ("pc", re.compile(r"(?i)(?<![a-z0-9])(?:fitgirl|dodi|elamigos|codex|skidrow|tenoke|rune|plaza|flt|gog|steamrip|pc\s*repack|windows\s*pc)(?![a-z0-9])")),
)

# Tokens that are harmless release metadata (not sequel/spin-off words) when checking
# if a release adds a sequel number or subtitle that wasn't in the wanted game title.
_EDITION_NOISE = frozenset({
    "usa", "us", "eur", "eu", "europe", "jpn", "jp", "japan", "world", "aus", "australia",
    "ntsc", "pal", "en", "fr", "de", "es", "it", "pt", "multi", "multi5", "multi3",
    "rev", "v1", "v2", "disc", "disk", "cd", "track", "redump", "nointro", "intro",
    "chd", "iso", "bin", "cue", "img", "pbp", "rvz", "zip", "7z", "rar", "rom", "roms",
    "playstation1", "playstation2", "playstation3", "nintendo64", "wii", "ps1", "psx", "psone", "ps2", "psp", "snes", "nes", "n64", "gba", "gbc", "gb", "nds",
    "gc", "gcn", "gamecube", "dc", "dreamcast", "saturn", "genesis", "megadrive", "mega",
    "ps3", "xbox", "xbox360", "x360", "microsoft", "jtag", "rgh", "xiso",
    # scene release tags: not a subtitle ("Twisted Metal 2 repack" isn't a spin-off)
    "repack", "proper", "rerip", "internal",
    "drive", "sega", "sony", "playstation", "nintendo", "greatest", "hits", "platinum",
    "classics", "edition", "collection", "complete", "retail", "dump", "verified", "slus",
    "scus", "sles", "slps", "sces", "ucus", "ulus", "full", "eng", "english",
    "blus", "bles", "bljs", "bcus", "bces", "bcjs", "bcas", "blas",
})

_REGION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("USA", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:USA|US|U)(?:\b[^)]*)?\)|\[(?:USA|U)\]|\bNTSC-U\b|\bUSA\b)")),
    ("World", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:World|W)(?:\b[^)]*)?\)|\[W\]|\bWorld\b)")),
    ("Europe", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:Europe|EUR|EU|E)(?:\b[^)]*)?\)|\[(?:EUR|E)\]|\bPAL\b|\bEurope\b)")),
    ("Japan", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:Japan|JPN|JP|J)(?:\b[^)]*)?\)|\[(?:JPN|J)\]|\bNTSC-J\b|\bJapan\b)")),
    ("Australia", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:Australia|AUS)(?:\b[^)]*)?\)|\bAustralia\b)")),
    ("Korea", re.compile(r"(?i)(?:\((?:[^)]*\b)?(?:Korea|KOR)(?:\b[^)]*)?\)|\bKorea\b)")),
)

_SEARCH_PUNCT_RE = re.compile(r"[:;/\\|?!*\"<>,()\[\]{}#~^+=@]+")
_SLSKD_MIN_GAP_SECONDS = 2.0
_SLSKD_DEFAULT_WAIT_SECONDS = 12.0


@dataclass
class GameSearchCandidate:
    """One normalized release candidate from Prowlarr (torrent/usenet) or Soulseek."""

    source: str
    release_title: str
    ref_key: str
    size_bytes: int = 0
    download_url: str | None = None
    magnet_url: str | None = None
    indexer_id: int | None = None
    indexer_name: str | None = None
    username: str | None = None
    filename: str | None = None
    seeders: int = 0
    peer_score: float = 0.0
    is_set_pack: bool = False
    region: str | None = None
    format_hint: str | None = None
    score: float = 0.0
    accepted: bool = True
    reject_reason: str | None = None
    ps3_category: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> GameSearchCandidate:
        return cls(
            ps3_category=bool(raw.get("ps3_category")),
            source=str(raw.get("source") or "torrent"),
            release_title=str(raw.get("release_title") or ""),
            ref_key=str(raw.get("ref_key") or ""),
            size_bytes=int(raw.get("size_bytes") or 0),
            download_url=raw.get("download_url"),
            magnet_url=raw.get("magnet_url"),
            indexer_id=int(raw["indexer_id"]) if raw.get("indexer_id") is not None else None,
            indexer_name=raw.get("indexer_name"),
            username=raw.get("username"),
            filename=raw.get("filename"),
            seeders=int(raw.get("seeders") or 0),
            peer_score=float(raw.get("peer_score") or 0.0),
            is_set_pack=bool(raw.get("is_set_pack")),
            region=raw.get("region"),
            format_hint=raw.get("format_hint"),
            score=float(raw.get("score") or 0.0),
            accepted=bool(raw.get("accepted", True)),
            reject_reason=raw.get("reject_reason"),
        )


def search_words(text: str) -> str:
    raw = " ".join(str(text or "").split())
    return " ".join(_SEARCH_PUNCT_RE.sub(" ", raw).split()) or raw


def _without_title(text: str, game_name: str) -> str:
    """``text`` with the wanted game's own title taken out, however its words are
    joined ("Namco.Museum.Collection"): what's left is what the release says"""
    words = [re.findall(r"[^\W_]+", t) for t in (clean_game_title(game_name), _unmoved_title(game_name))]
    for title in words:
        if title:
            text = re.sub(r"(?<![^\W_])" + r"[\W_]+".join(map(re.escape, title)) + r"(?![^\W_])", " ",
                          text, flags=re.I)
    return text


def detect_set_pack(title: str, *, game_name: str | None = None, system_code: str = "") -> bool:
    """True when a release title describes a multi-game ROM set / franchise bundle."""
    text = str(title or "")
    # No-Intro and Redump are also labels on individual dumps. Only infer
    # a set from a bare catalog label plus a system name, never a game title.
    if _NO_INTRO_RE.search(text):
        label = re.sub(r"[\s._-]+", " ", _NO_INTRO_RE.sub("", text)).strip()
        if any(label.casefold() == alias.casefold() for alias in search_aliases_for(system_code)):
            return True
    if game_name:
        # A collection can itself be the requested game.
        text = _without_title(text, game_name)
    if _SET_PACK_RE.search(text):
        return True
    return bool(_SOFT_BUNDLE_RE.search(text))


def detect_region(title: str) -> str | None:
    """Best-effort region tag extraction from a release title or filename."""
    text = str(title or "")
    for region_name, pattern in _REGION_PATTERNS:
        if pattern.search(text):
            return region_name
    return None


def detect_format_hint(title: str, filename: str | None = None) -> str | None:
    combined = f"{title or ''} {filename or ''}"
    if _CHD_HINT_RE.search(combined):
        return "chd"
    if _RVZ_HINT_RE.search(combined):
        return "rvz"
    if _ISO_HINT_RE.search(combined):
        return "iso"
    ext = _ext_of(filename or title)
    if ext in (".zip", ".7z", ".rar"):
        return "archive"
    if ext:
        return "rom"
    return None


def _ext_of(name: str | None) -> str:
    text = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    if "." not in text:
        return ""
    return "." + text.rsplit(".", 1)[-1].lower()


def is_unsafe_filename(name: str | None) -> bool:
    return _ext_of(name) in _UNSAFE_EXTS


def _title_tokens(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    words = re.findall(r"[^\W_]+", folded)
    return [str(_ROMAN.get(word, word)) if i else word for i, word in enumerate(words)]


def _canonical_sys(system_code: str) -> str:
    raw = str(system_code or "").strip().lower()
    return {
        "ps1": "psx",
        "playstation": "psx",
        "gamecube": "gc",
        "gcn": "gc",
        "dreamcast": "dc",
        "megadrive": "genesis",
        "md": "genesis",
        "x360": "xbox360",
        "playstation3": "ps3",
    }.get(raw, raw)


# a catalog's own label about another console: "(GameCube Edition)" is an N64
# rom, and every Game Boy Color game that also runs on the old one says "(GB Compatible)"
_OTHER_CONSOLE_LABEL_RE = re.compile(
    r"(?i)\((?:gamecube edition|(?:s?gb|gbc|gba|nds|dsi|cgb)[\s._-]*(?:compatible|enhanced|only)"
    r"(?:\s*,\s*(?:s?gb|gbc|gba|nds|dsi|cgb)[\s._-]*(?:compatible|enhanced|only))*)\)")


def _detected_platforms(text: str) -> set[str]:
    # DAT edition labels describe the release, not its ROM format.
    text = _OTHER_CONSOLE_LABEL_RE.sub(" ", text)
    normalized = re.sub(r"[\s._-]+", " ", text)
    found: set[str] = set()
    for code, pat in _PLATFORM_MARKERS:
        if pat.search(normalized) or (code.startswith("ps") and pat.search(text)):
            found.add(code)
    return found


def _conflicts_with_platform(release_title: str, filename: str | None, system_code: str,
                             game_name: str = "") -> bool:
    """True when the release/path explicitly names a DIFFERENT console/PC platform."""
    target = _canonical_sys(system_code)
    combined = f"{release_title or ''} {filename or ''}"
    # a console's name in the game's own title says nothing ("Rune", "Saturn Bomberman")
    found = _detected_platforms(_without_title(combined, game_name) if game_name else combined)
    # A parent folder can name the target even when the file says otherwise.
    if found - {target}:
        return True
    ext = _ext_of(filename or release_title)
    return target in _KNOWN_SYSTEMS and ext in _GAME_EXTENSIONS and ext not in valid_extensions_for(target)


_KNOWN_SYSTEMS = frozenset(spec.code for spec in SYSTEM_SPECS)
_GAME_EXTENSIONS = frozenset(ext for spec in SYSTEM_SPECS for ext in spec.extensions)
_FILE_EXTENSIONS = _GAME_EXTENSIONS | ARCHIVE_EXTS


def _confirms_target_platform(release_title: str, filename: str | None, system_code: str) -> bool:
    target = _canonical_sys(system_code)
    combined = f"{release_title or ''} {filename or ''}"
    found = _detected_platforms(combined)
    if target in found:
        return True
    if target == "psx" and re.search(r"(?i)\bplaystation\b(?!\s*[2345p]|\s*portable|\s*vita)", combined):
        return True
    return False


def _strip_brackets_and_ext(text: str) -> str:
    s = str(text or "")
    if _ext_of(s) in _FILE_EXTENSIONS:
        s = s.rsplit(".", 1)[0]
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}", " ", s)
    return s


def _unmoved_title(game_name: str) -> str:
    """the wanted title as a release says it: a DAT's moved article back in
    front ("Legend of Zelda, The" is "The Legend of Zelda"). a wish for NES
    Zelda took "Link no Bouken - The Legend of Zelda 2": the sequel checks
    looked for "legend of zelda the" and never found it"""
    title = _strip_brackets_and_ext(clean_game_title(game_name)).strip()
    m = re.match(r"^(.*?),\s*(the|a|an)$", title, re.IGNORECASE)
    return f"{m.group(2)} {m.group(1)}" if m else title


_ROMAN = {"ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
          "xi": 11, "xii": 12, "xiii": 13}


def _sequel_value(tok: str) -> int | None:
    """a title word as a sequel number: 2..19 or II..XIII"""
    t = tok.lower()
    if t.isdigit() and len(t) <= 2:
        n = int(t)
        return n if 2 <= n <= 19 else None
    return _ROMAN.get(t)


def _alternate_sequel_query(title: str) -> str | None:
    """Try one alternate spelling when a provider requires literal terms."""
    words = title.split()
    for i, word in enumerate(words[1:], start=1):
        number = _sequel_value(word)
        if number is None:
            continue
        if word.isdigit():
            alternate = next((r.upper() for r, value in _ROMAN.items() if value == number), None)
            if not alternate:
                continue
            words[i] = alternate
        else:
            words[i] = str(number)
        return " ".join(words)
    return None


def _extra_sequel(release_title: str, game_name: str) -> bool:
    """the wanted title has no sequel number ("Twisted Metal") and the release
    carries one right after the wanted words ("Twisted Metal III", "Twisted
    Metal 4"): a later game in the series. a wish for the first game kept
    grabbing Twisted Metal III, every word of the wanted title was there"""
    wanted_words = re.findall(r"[a-z0-9]+", _unmoved_title(game_name).lower())
    if not wanted_words or any(_sequel_value(w) is not None for w in wanted_words[1:]):
        return False
    rel_words = re.findall(r"[a-z0-9]+", _strip_brackets_and_ext(release_title).lower())
    n = len(wanted_words)
    for i in range(len(rel_words) - n):
        if rel_words[i:i + n] == wanted_words:
            return _sequel_value(rel_words[i + n]) is not None
    return False


# a disc or cartridge that isn't the game itself: Majora's Mask (Demo) (Kiosk)
# was grabbed for the game
_NOT_THE_GAME_RE = re.compile(
    r"[\(\[][^)\]]*\b(?:demo|kiosk|preview|sample|beta|proto(?:type)?|trial|taikenban|debug|"
    r"press disc|promo|not for resale)\b[^)\]]*[\)\]]",
    re.IGNORECASE,
)
# a PC release or a repack group: SpongeBob (PC) and "Tony Hawk's Pro Skater
# 3 HD [Ru, En] RePack By R.G. Mechanics" were grabbed for GameCube wishes
_PC_RELEASE_RE = re.compile(
    r"[\(\[]\s*(?:pc|win(?:dows)?|win32|win64)\s*[\)\]]|\brepack\b|\br\.\s?g\.|\bfitgirl\b|"
    r"\bdodi\b|\bgog\b|\bsteam(?:rip)?\b|\belamigos\b|[-.](?:codex|skidrow|plaza|cpy|empress)\b|\.exe\b|"
    # a store build's tells: a dated version, its DLCs, a build number
    # ("Resident Evil 4 (v2026.02.03 & All DLCs)" is the PC remake)
    r"\bv\d{4}[.-]\d{1,2}[.-]\d{1,2}\b|\ball\s+dlcs?\b|\+\s*\d*\s*dlcs?\b|\bbuild\s*\d{5,}\b|"
    # a PS3 wish took "Final Fantasy X HD Remaster PC game with JAP voice
    # ^^nosTEAM^^" and "Grand Theft Auto IV Complete Edition v.1.0.7.0/1.1.2.0"
    # (Dec 17): said in words, a scene group, a four-part patch version
    r"\bpc[\s_-]*(?:game|version|edition|release|dvd|port|repack)s?\b|\bfor\s+(?:pc|windows)\b|"
    r"\b(?:razor1911|reloaded|prophet|hoodlum|tinyiso|darksiders|kaos|xatab|nosteam|tenoke|rune|"
    r"flt|cpy|empress|fairlight|deviance|vitality|bat|simplex|chronos|doge|i[_-]?know|gog|codex)\b|"
    r"\bv\.?\s?\d{1,3}\.\d{1,3}\.\d{1,4}\.\d{1,4}\b",
    re.IGNORECASE,
)
# a bare "PC" names the platform ("Halo PC", "Games\\PC\\..."): never a console
# game. PC Engine / PC-FX / PC-98 are consoles of their own, so they're spared
_BARE_PC_RE = re.compile(r"(?<![a-z0-9])pc(?![a-z0-9])(?![\s_-]*(?:engine|fx|-?\d{2}\b|cd))", re.IGNORECASE)
_PC_FAMILY_SYSTEMS = frozenset({"pce", "pcfx", "pc88", "pc98", "pcecd", "dos", "pc", "windows", "scummvm"})
# multiplatform consoles that share every title with the PC version: a release
# for one must say so (a PS3 / BLUS code, "Xbox 360") or carry the Redump name
_MARKER_REQUIRED = frozenset({"ps3", "ps4", "ps5", "xbox360", "xbox-one"})


def _is_pc_release(text: str | None, system_code: str, game_name: str = "") -> bool:
    """a PC game or a PC scene/repack release, for a console wish. a group's
    name in the game's own title isn't one ("Prophet", "Darksiders", "Doge")"""
    raw = _without_title(text or "", game_name) if game_name else text or ""
    if _canonical_sys(system_code) in _PC_FAMILY_SYSTEMS:
        return False
    return bool(_PC_RELEASE_RE.search(raw) or _BARE_PC_RE.search(raw))


_DISC_NO_RE = re.compile(r"\b(?:disc|disk|cd)\s*[-_ ]?(\d{1,2})\b", re.IGNORECASE)


_RVZ_TOOL: dict = {}


def _can_verify_rvz() -> bool:
    """is DolphinTool here to verify an RVZ (looked up once a minute)"""
    import time as _time

    from core.games.hashing import find_dolphin_tool

    now = _time.monotonic()
    if now - _RVZ_TOOL.get("at", -1e9) > 60:
        _RVZ_TOOL.update(at=now, ok=bool(find_dolphin_tool()))
    return bool(_RVZ_TOOL.get("ok"))


def _other_disc(release_title: str, filename: str, game_name: str) -> bool:
    """the wanted game is one disc of a set ("... (Disc 2)") and the release
    says it's another disc. the title check drops bracketed tags, so the
    search for Disc 2 took Disc 1 again. a release that names no disc (the
    whole game in one archive) is not refused: verifying files what's in it"""
    wanted = _DISC_NO_RE.search(game_name or "")
    if not wanted:
        return False
    have = _DISC_NO_RE.search(release_title or "") or _DISC_NO_RE.search(filename or "")
    return bool(have) and int(have.group(1)) != int(wanted.group(1))


def _not_the_game_itself(text: str, game_name: str) -> bool:
    """a demo / kiosk / preview / prototype release, for a wish that isn't one"""
    return bool(_NOT_THE_GAME_RE.search(text or "")) and not _NOT_THE_GAME_RE.search(game_name or "")


def is_nkit(text: str) -> bool:
    """an NKit image: trimmed of the disc's padding, it can never match the
    Redump checksum the catalog verifies against"""
    return bool(re.search(r"\bnkit\b", text or "", re.IGNORECASE))


def _title_matches_game(release_title: str, game_name: str, system_code: str) -> bool:
    """Check whether a single-title release plausibly refers to the wanted game."""
    wanted = _title_tokens(_unmoved_title(game_name))
    if not wanted:
        return False
    # A platform number is not a sequel.
    release = re.sub(r"(?i)\b(playstation|xbox|nintendo)[\s._-]+(360|64|[1-5])\b",
                     r"\1\2", release_title)
    release = _NO_INTRO_RE.sub(" ", release)
    have = _title_tokens(_unmoved_title(release))
    # Paired remasters can spell out the companion installment (X / X-2).
    if "remaster" in wanted and "remaster" in have and have[:len(wanted)] != wanted:
        for i in range(1, len(have) - 1):
            if have[i - 1].isdigit() and have[i:i + 2] == [have[i - 1], "2"]:
                have = have[:i] + have[i + 2:]
                break
    # As in music matching, require the base title before scoring quality.
    # A 75% overlap can lose the one word distinguishing two installments.
    n = len(wanted)
    for i in range(len(have) - n + 1):
        if have[i:i + n] != wanted:
            continue
        prefix = have[:i]
        if any(word not in _EDITION_NOISE and not word.isdigit()
               and not _detected_platforms(word) for word in prefix):
            continue
        tail = have[i + n:]
        if not tail:
            return True
        first = tail[0]
        if first.isdigit():
            return len(first) == 4 and 1975 <= int(first) <= 2035
        if (first in _EDITION_NOISE or _detected_platforms(first)) and len(tail) > 1:
            if first not in {"disc", "disk", "cd", "rev", "track", "playstation", "xbox"} and _sequel_value(tail[1]):
                return False
        return (first in _EDITION_NOISE or bool(_detected_platforms(first))
                or any(tail[:len(words)] == words for alias in search_aliases_for(system_code)
                       if (words := _title_tokens(alias))))
    return False


_CART_EXT_RE = re.compile(
    r"\.(?:gb|gbc|gba|nes|fds|sfc|smc|n64|z64|v64|md|gen|smd|sms|gg|nds|3ds|pce|ngp|ngc|ws|wsc|a26|lnx|32x)$",
    re.IGNORECASE,
)
# No-Intro is the cartridge preservation group; disc dumps are Redump's
_NO_INTRO_RE = re.compile(r"no[\s._-]?intro", re.IGNORECASE)
# a disc game image smaller than this is something else (CHD compresses
# empty space, so the floors are low, but a 1.6 MB "PlayStation game" is a
# handheld ROM). by system; others use the default
_DISC_MIN_BYTES = {
    "psx": 3_000_000, "saturn": 3_000_000, "segacd": 3_000_000,
    "psp": 5_000_000, "gc": 5_000_000, "dc": 10_000_000,
}
_DISC_MIN_DEFAULT = 20_000_000
# the most a whole release of a disc console can be (every disc, uncompressed,
# with room to spare): a 70 GB "Resident Evil 4" is never the GameCube game
_DISC_MAX_BYTES = {
    "psx": 4_500_000_000, "saturn": 4_500_000_000, "segacd": 2_500_000_000,
    "dc": 5_500_000_000, "gc": 6_000_000_000, "psp": 3_000_000_000,
    "ps2": 20_000_000_000, "wii": 20_000_000_000,
    # dual-layer DVD for both xboxes, a 50 GB Blu-ray for the PS3
    "xbox": 10_000_000_000, "xbox360": 10_000_000_000, "ps3": 55_000_000_000,
}


def _canonical_stem(cand: GameSearchCandidate, game_name: str) -> str | None:
    """the file (or release) name when it's named like a DAT entry of this
    game: its title then only (tags) - "Alpha Quest (Europe)", "Twisted Metal
    2 (USA) (Rev 1)". None when it isn't"""
    title = _strip_brackets_and_ext(clean_game_title(game_name)).strip()
    if not title:
        return None
    titles = {title}
    # a DAT's moved article: "Legend of Zelda, The (USA)" is how the file is named
    m = re.match(r"^(the|a|an)\s+(.+)$", title, re.IGNORECASE)
    if m:
        titles.add(f"{m.group(2)}, {m.group(1)}")
    pats = [re.compile(rf"^{re.escape(t)}(?:\s*\([^()]+\))+$", re.IGNORECASE) for t in titles]
    for raw in (cand.filename or "", cand.release_title or ""):
        base = re.split(r"[\\/]", raw)[-1].strip()
        stem = re.sub(r"\.(?:chd|iso|bin|cue|rvz|gdi|cso|pbp|zip|7z|rar|[a-z0-9]{2,4})$", "", base, flags=re.IGNORECASE)
        if any(p.match(stem.strip()) for p in pats):
            return stem.strip()
    return None


def _is_canonical_name(cand: GameSearchCandidate, game_name: str) -> bool:
    """named like a DAT entry of this game. Any region of the game counts (a
    verified copy of another region is filed under that entry); the region
    preference orders them"""
    return _canonical_stem(cand, game_name) is not None


def _variant_verdict(cand: GameSearchCandidate, game_name: str, game_region: str | None,
                     prefs: list[str]) -> str | None:
    """how a DAT-named candidate stands to the wanted catalog entry: "exact"
    (its edition and a region of it), "region" (the same edition, another
    region you'd take), or why it's refused. None when either name says
    nothing (an IGDB wish has no tags; a file named its own way is left to
    the checksum)"""
    from core.games.acq_guard import has_tags, name_tags, variant_label

    if not has_tags(game_name):
        return None
    stem = _canonical_stem(cand, game_name)
    if stem is None or not has_tags(stem):
        return None
    want_regions, want_edition = name_tags(game_name)
    got_regions, got_edition = name_tags(stem)
    if got_edition != want_edition:
        return f"another edition of the game {variant_label(stem)}, not {variant_label(game_name)}"
    if not want_regions or not got_regions or (want_regions & got_regions):
        return "exact"
    if not prefs or any(r in prefs for r in got_regions):
        return "region"
    return f"another region {variant_label(stem)}, not one you take"


def _not_a_disc_image(cand: GameSearchCandidate, system_code: str) -> str | None:
    """why this release can't be a disc system's game, or None"""
    names = [cand.filename or "", cand.release_title or ""]
    if any(_CART_EXT_RE.search(n.strip()) for n in names):
        return "a cartridge ROM file, not a disc image"
    if any(_NO_INTRO_RE.search(n) for n in names):
        return "from a No-Intro (cartridge) set, not a disc dump"
    floor = _DISC_MIN_BYTES.get(_canonical_sys(system_code), _DISC_MIN_DEFAULT)
    if cand.size_bytes and 0 < int(cand.size_bytes) < floor:
        return f"too small for a {system_code.upper()} disc image ({int(cand.size_bytes) / 1_000_000:.1f} MB)"
    ceiling = _DISC_MAX_BYTES.get(_canonical_sys(system_code))
    if ceiling and cand.size_bytes and int(cand.size_bytes) > ceiling:
        return f"too big for a {system_code.upper()} game ({int(cand.size_bytes) / 1_000_000_000:.1f} GB)"
    return None


def _set_matches_system(release_title: str, system_code: str, system_name: str | None = None) -> bool:
    """Check whether a cartridge full-set release names the target system."""
    low = str(release_title or "").lower()
    aliases = search_aliases_for(system_code, system_name)
    for alias in aliases:
        token = alias.lower().strip()
        if not token:
            continue
        if len(token) <= 3:
            if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", low):
                return True
        elif token in low:
            return True
    return False


def build_search_queries(
    game_name: str,
    system_code: str,
    *,
    system_name: str | None = None,
    region_preferences: list[str] | None = None,
    prefer_chd: bool = False,
    include_set_queries: bool = True,
) -> list[dict[str, Any]]:
    """Build ordered search queries for one game.

    Each returned item is ``{"query": str, "is_set_query": bool}``.
    Disc systems NEVER emit full-set queries (docs/design-games.md §5).
    """
    clean = search_words(clean_game_title(game_name))
    aliases = search_aliases_for(system_code, system_name)
    primary_alias = aliases[0] if aliases else system_code.upper()
    queries: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(q: str, *, is_set: bool = False) -> None:
        norm = " ".join(q.split()).strip()
        key = norm.lower()
        if norm and key not in seen:
            seen.add(key)
            queries.append({"query": norm, "is_set_query": is_set})

    if is_disc_system(system_code):
        _add(f"{clean} {primary_alias}")
        # Include the strongest alternate scene tag (e.g. "PSX" for PS1, "GC" for GameCube,
        # "DC" for Dreamcast) right up front so torrent & usenet releases tagged [PSX] aren't missed.
        if len(aliases) > 1 and aliases[1].lower() != primary_alias.lower():
            _add(f"{clean} {aliases[1]}")
        if prefer_chd:
            _add(f"{clean} {primary_alias} CHD")
        if region_preferences:
            _add(f"{clean} {primary_alias} {region_preferences[0]}")
        _add(clean)
        return queries

    # Cartridge system: single-title queries + full-set queries for set extraction.
    _add(f"{clean} {primary_alias}")
    if len(aliases) > 1 and aliases[1].lower() != primary_alias.lower():
        _add(f"{clean} {aliases[1]}")
    if region_preferences:
        _add(f"{clean} {primary_alias} {region_preferences[0]}")
    _add(clean)
    if include_set_queries and allows_set_extraction(system_code):
        _add(f"No-Intro {system_name or primary_alias}", is_set=True)
        _add(f"{primary_alias} No-Intro", is_set=True)
        _add(f"{primary_alias} ROM Set", is_set=True)
    return queries


def evaluate_and_rank_candidates(
    candidates: list[GameSearchCandidate],
    *,
    game_name: str,
    system_code: str,
    system_name: str | None = None,
    game_region: str | None = None,
    region_preferences: list[str] | None = None,
    disc_format_preference: str = "chd",
    upgrade_reason: str | None = None,
    tried_refs: set[str] | None = None,
    source_priority: list[str] | None = None,
    addon_title: str | None = None,
) -> list[GameSearchCandidate]:
    """Filter and rank candidates across Prowlarr and Soulseek.

    Pure function (no I/O): enforces cartridge-vs-disc set rules, unsafe-file
    rejection, region preference order, CHD-over-ISO preference/upgrades, and
    blocklisted/already-tried candidate skipping.
    """
    tried = tried_refs or set()
    prefs = [r.lower() for r in (region_preferences or [])]
    if game_region and game_region.lower() not in prefs:
        prefs.append(game_region.lower())
    disc = is_disc_system(system_code)
    can_set = allows_set_extraction(system_code)
    excluded = is_system_excluded(system_code)

    deduped: list[GameSearchCandidate] = []
    seen_refs: set[str] = set()

    for raw in candidates:
        cand = GameSearchCandidate.from_dict(raw.to_dict())
        if not cand.ref_key:
            cand.ref_key = f"{cand.source}:{cand.download_url or cand.filename or cand.release_title}"
        if cand.ref_key in seen_refs:
            continue
        seen_refs.add(cand.ref_key)

        cand.is_set_pack = cand.is_set_pack or detect_set_pack(
            cand.release_title, game_name=game_name, system_code=system_code
        )
        if cand.region is None:
            cand.region = detect_region(cand.release_title) or detect_region(cand.filename or "")
        if cand.format_hint is None:
            cand.format_hint = detect_format_hint(cand.release_title, cand.filename)

        if excluded:
            cand.accepted = False
            cand.reject_reason = f"system {system_code!r} is excluded from SoulSync Games scope"
            deduped.append(cand)
            continue

        if cand.ref_key in tried:
            cand.accepted = False
            cand.reject_reason = "already tried in a previous attempt"
            deduped.append(cand)
            continue

        # a pkg is only ever a PS3 update or DLC: never in a game search
        allow_pkg = bool(addon_title) and system_code == "ps3" and cand.ps3_category
        if any(is_unsafe_filename(name) and not (allow_pkg and _ext_of(name) == ".pkg")
               for name in (cand.filename, cand.release_title)):
            cand.accepted = False
            cand.reject_reason = "unsafe executable file extension"
            deduped.append(cand)
            continue

        if _NON_GAME_MEDIA_RE.search(cand.release_title) or _NON_GAME_MEDIA_RE.search(cand.filename or ""):
            cand.accepted = False
            cand.reject_reason = "non-game media release (TV, movie, music, or ebook)"
            deduped.append(cand)
            continue

        if (_BAD_DUMP_TITLE_RE.search(cand.release_title) or _BAD_DUMP_TITLE_RE.search(cand.filename or "")
                or ((_FAN_PATCH_RE.search(cand.release_title) or _FAN_PATCH_RE.search(cand.filename or ""))
                    and not _FAN_PATCH_RE.search(game_name or ""))):
            cand.accepted = False
            cand.reject_reason = "title carries bad-dump, hack, trainer, or translation tag"
            deduped.append(cand)
            continue

        if not cand.is_set_pack and (
            _not_the_game_itself(cand.release_title, game_name)
            or _not_the_game_itself(cand.filename or "", game_name)
        ):
            cand.accepted = False
            cand.reject_reason = "a demo, kiosk, preview or prototype release, not the game"
            deduped.append(cand)
            continue

        if not cand.is_set_pack and (
            _is_pc_release(cand.release_title, system_code, game_name)
            or _is_pc_release(cand.filename, system_code, game_name)
        ):
            cand.accepted = False
            cand.reject_reason = f"a PC release, not {system_code.upper()}"
            deduped.append(cand)
            continue

        if _conflicts_with_platform(
            cand.release_title, cand.filename, system_code, game_name
        ):
            cand.accepted = False
            cand.reject_reason = f"release is for a different platform (wanted {system_code.upper()})"
            deduped.append(cand)
            continue

        match_title = cand.release_title
        if addon_title:
            text = f"{cand.release_title} {cand.filename or ''}"
            if (not re.search(rf"(?i)(?<![a-z0-9]){re.escape(addon_title)}(?![a-z0-9])", text) or
                    not re.search(r"(?i)\b(?:dlc|update|patch|tu\d*)\b", text.replace("_", " "))):
                cand.accepted = False
                cand.reject_reason = "missing add-on tag or title ID"
                deduped.append(cand)
                continue
            match_title = re.sub(re.escape(addon_title), " ", match_title, flags=re.I)
            match_title = re.sub(r"(?i)\b(?:v?\d+\.\d+(?:\.\d+)*|tu\d+|dlc|update|patch)\b", " ", match_title)
        if (
            _canonical_sys(system_code) in _MARKER_REQUIRED
            and not cand.is_set_pack
            and not addon_title
            and not _confirms_target_platform(cand.release_title, cand.filename, system_code)
            and not _is_canonical_name(cand, game_name)
        ):
            cand.accepted = False
            cand.reject_reason = (f"doesn't say it's {system_code.upper()} (no console tag or disc code), "
                                  "and the same title ships for PC")
            deduped.append(cand)
            continue

        # another edition of the wanted catalog entry ("Legend of Zelda, The
        # (USA) (Rev A)" for "(Europe) (Rev 1) (Virtual Console)"): it can
        # never verify as the wanted one, so it's never grabbed for it. one
        # named only by region is let through when you'd take that region
        variant = None if (cand.is_set_pack or addon_title) else _variant_verdict(cand, game_name, game_region, prefs)
        if variant is not None and variant != "exact" and variant != "region":
            cand.accepted = False
            cand.reject_reason = variant
            deduped.append(cand)
            continue

        if disc and not cand.is_set_pack and not addon_title:
            why = _not_a_disc_image(cand, system_code)
            if why:
                cand.accepted = False
                cand.reject_reason = why
                deduped.append(cand)
                continue

        if cand.is_set_pack:
            if disc or not can_set:
                cand.accepted = False
                cand.reject_reason = (
                    "Redump/full-set packs are disabled for disc systems — single-title search only"
                )
                deduped.append(cand)
                continue
            if not _set_matches_system(cand.release_title, system_code, system_name):
                cand.accepted = False
                cand.reject_reason = "ROM set release does not match target system"
                deduped.append(cand)
                continue
        else:
            if not _title_matches_game(match_title, game_name, system_code):
                cand.accepted = False
                cand.reject_reason = "release title does not match wanted game"
                deduped.append(cand)
                continue
            if _other_disc(cand.release_title, cand.filename or "", game_name):
                cand.accepted = False
                cand.reject_reason = "another disc of the game"
                deduped.append(cand)
                continue

        if upgrade_reason == "iso_to_chd" and cand.format_hint != "chd":
            cand.accepted = False
            cand.reject_reason = "upgrade requires CHD format over ISO"
            deduped.append(cand)
            continue

        # ── Scoring ─────────────────────────────────────────────────────
        score = 50.0
        # Region preference scoring.
        if cand.region:
            reg_low = cand.region.lower()
            if reg_low in prefs:
                idx = prefs.index(reg_low)
                score += max(5.0, 35.0 - idx * 8.0)
            elif prefs:
                score -= 10.0
        elif cand.is_set_pack:
            # Full sets typically include all regions; slight base preference when
            # single-title matches exist, but still very viable.
            score += 12.0

        # an NKit image can't verify against Redump: last resort only
        if is_nkit(cand.release_title) or is_nkit(cand.filename or ""):
            score -= 45.0

        # Disc format scoring (CHD preferred over ISO when configured).
        if disc:
            if disc_format_preference == "chd":
                if cand.format_hint == "chd":
                    score += 25.0
                elif cand.format_hint == "rvz":
                    # verified through DolphinTool: without it an RVZ can't
                    # be checked (kept, marked not checked), so a plain ISO goes first
                    score += 20.0 if _can_verify_rvz() else 0.0
                elif cand.format_hint == "iso":
                    score += 5.0
            elif disc_format_preference == "iso" and cand.format_hint == "iso":
                score += 20.0

        # Cartridge single-ROM vs No-Intro full-set balance:
        # Both are valid; direct single-ROM match gets a small speed bonus when
        # available, while a well-seeded No-Intro set ranks strongly too.
        if not cand.is_set_pack:
            score += 10.0
        else:
            if "no-intro" in cand.release_title.lower():
                score += 10.0

        # Named exactly like the catalog entry: Redump / No-Intro dumps carry
        # those names, so it's the likeliest to pass the checksum
        if not cand.is_set_pack and _is_canonical_name(cand, game_name):
            score += 30.0

        # Source health (seeders for torrent, peer_score for Soulseek, reliable for usenet).
        if _confirms_target_platform(cand.release_title, cand.filename, system_code):
            score += 22.0

        if cand.source == "torrent":
            score += min(15.0, cand.seeders * 0.5)
        elif cand.source == "usenet":
            score += 10.0
        elif cand.source == "soulseek":
            score += min(15.0, cand.peer_score)

        # User download-source hierarchy priority (Settings -> Downloads -> Sources -> Games).
        if source_priority:
            prio = [s.lower() for s in source_priority]
            if cand.source in prio:
                idx = prio.index(cand.source)
                score += (len(prio) - idx) * 18.0

        cand.accepted = True
        cand.reject_reason = None
        cand.score = round(score, 2)
        deduped.append(cand)

    # A set is a last resort, even when its source has higher priority.
    deduped.sort(key=lambda c: (c.accepted, not c.is_set_pack, c.score, c.seeders, c.peer_score), reverse=True)
    return deduped


# ── Live Prowlarr adapter (reuses core.prowlarr_client.ProwlarrClient) ───────
def _prowlarr_indexer_ids() -> list[int]:
    from core.settings import config_manager

    raw = str(config_manager.get("prowlarr.indexer_ids", "") or "").strip()
    return [int(p) for p in (x.strip() for x in raw.split(",")) if p.isdigit()]


def _protocol_indexer_ids(prowlarr_client, wanted_protocols: set[str]) -> list[int]:
    """Filter Prowlarr indexer IDs down to enabled indexers matching ``wanted_protocols``."""
    configured = _prowlarr_indexer_ids()
    try:
        known = prowlarr_client._get_indexers_sync()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Prowlarr indexer lookup skipped: %s", exc)
        return configured
    if not known:
        return configured
    allowed_set = set(configured) if configured else None
    matched = [
        int(idx.id)
        for idx in known
        if getattr(idx, "enable", False)
        and str(getattr(idx, "protocol", "") or "").strip().lower() in wanted_protocols
        and (allowed_set is None or int(idx.id) in allowed_set)
    ]
    return matched if matched else configured


def search_prowlarr(
    queries: list[dict[str, Any]],
    system_code: str,
    *,
    sources: list[str] | None = None,
    prowlarr_client=None,
    has_match: Callable[[list[GameSearchCandidate]], bool] = bool,
    interactive: bool = False,
) -> tuple[list[GameSearchCandidate], list[str]]:
    """Query Prowlarr for torrent and/or usenet game releases in parallel.

    Returns ``(candidates, errors)``. Never raises on network/config errors.
    """
    wanted_protocols = {s for s in (sources or ["torrent", "usenet"]) if s in ("torrent", "usenet")}
    if not wanted_protocols:
        return [], []
    if prowlarr_client is None:
        from core.indexer_client import IndexerClient

        prowlarr_client = IndexerClient()   # prowlarr and/or jackett (#2860)
    if not prowlarr_client.is_configured():
        return [], ["Neither Prowlarr nor Jackett is set up"]

    cats = newznab_categories_for(system_code)
    indexer_ids = _protocol_indexer_ids(prowlarr_client, wanted_protocols)
    candidates: list[GameSearchCandidate] = []
    errors: list[str] = []

    single_qs = [q for q in queries if not q.get("is_set_query")]
    set_qs = [q for q in queries if q.get("is_set_query")]

    # Build a focused parallel search batch:
    # 1. Primary alias query (e.g. "Twisted Metal PS1") — uncategorized so public retro
    #    trackers that don't tag Console/1090 still return hits.
    # 2. Secondary alias query (e.g. "Twisted Metal PSX") — uncategorized.
    # 3. Clean broad title (e.g. "Twisted Metal") — with Console/Games categories first.
    # Plus 1 cartridge set query when allowed (SNES/NES/GBA/etc.).
    plan: list[tuple[str, list[int]]] = []
    seen_plan: set[tuple[str, tuple[int, ...]]] = set()

    def _add_plan(qtext: str, use_cats: list[int]) -> None:
        key = (qtext.strip().lower(), tuple(use_cats))
        if qtext.strip() and key not in seen_plan:
            seen_plan.add(key)
            plan.append((qtext.strip(), use_cats))

    if single_qs:
        # First alias query (e.g. "Twisted Metal PS1") without restrictive category filter
        _add_plan(single_qs[0]["query"], [])
    if len(single_qs) >= 2:
        # Second alias query (e.g. "Twisted Metal PSX") without restrictive category filter
        _add_plan(single_qs[1]["query"], [])
    if single_qs:
        # Broad clean title (last single query in build_search_queries) with Console/Games cats
        broad_q = single_qs[-1]["query"]
        _add_plan(broad_q, list(cats))
    if set_qs:
        _add_plan(set_qs[0]["query"], [])
        if not interactive and len(set_qs) > 1:
            _add_plan(set_qs[1]["query"], [])

    per_query_timeout = 18 if interactive else 25
    max_wait = 10.0 if interactive else 15.0

    def _run_one(item: tuple[str, list[int]]) -> tuple[list[GameSearchCandidate], str | None]:
        query_text, use_cats = item
        try:
            raw_results = prowlarr_client._search_sync(
                query_text,
                use_cats,
                indexer_ids,
                50,
                "search",
                [],
                per_query_timeout,
                max_wait,
                True,
            )
        except Exception as exc:
            logger.warning("Prowlarr games search failed for %r: %s", query_text, exc)
            return [], f"Prowlarr search error for {query_text!r}: {exc}"

        out_cands: list[GameSearchCandidate] = []
        for res in raw_results or []:
            protocol = str(getattr(res, "protocol", "") or "").strip().lower()
            if protocol not in wanted_protocols:
                continue
            title = str(getattr(res, "title", "") or "").strip()
            if not title:
                continue
            dl_url = getattr(res, "download_url", None) or None
            # ProwlarrSearchResult uses `magnet_uri`; support `magnet_url` too for mocks.
            magnet = getattr(res, "magnet_uri", None) or getattr(res, "magnet_url", None) or None
            if not dl_url and not magnet:
                continue
            guid = str(getattr(res, "guid", "") or dl_url or magnet or title)
            idx_name = getattr(res, "indexer_name", None) or getattr(res, "indexer", None)
            out_cands.append(
                GameSearchCandidate(
                    source=protocol,
                    release_title=title,
                    ref_key=f"{protocol}:{guid}",
                    ps3_category=1080 in (getattr(res, "categories", None) or []),
                    size_bytes=int(getattr(res, "size", 0) or 0),
                    download_url=dl_url or magnet,
                    magnet_url=magnet,
                    indexer_id=getattr(res, "indexer_id", None),
                    indexer_name=idx_name,
                    seeders=int(getattr(res, "seeders", 0) or 0),
                )
            )
        return out_cands, None

    if len(plan) <= 1:
        for item in plan:
            cands, err = _run_one(item)
            candidates.extend(cands)
            if err:
                errors.append(err)
    else:
        with ThreadPoolExecutor(max_workers=min(4, len(plan))) as pool:
            for cands, err in pool.map(_run_one, plan):
                candidates.extend(cands)
                if err:
                    errors.append(err)

    # Retry without categories, then with an alternate numeral if necessary.
    if single_qs and not has_match(candidates):
        broad_q = single_qs[-1]["query"]
        for fallback in (broad_q, _alternate_sequel_query(broad_q)):
            if not fallback or (fallback.strip().lower(), ()) in seen_plan:
                continue
            if fallback != broad_q and has_match(candidates):
                break
            cands, err = _run_one((fallback, []))
            candidates.extend(cands)
            if err:
                errors.append(err)

    return candidates, errors


# ── Live Soulseek (slskd) adapter (reuses shared soulseek.* config + throttle)
def _slskd_conn() -> tuple[str, dict[str, str]]:
    from core.settings import config_manager

    base = str(config_manager.get("soulseek.slskd_url", "") or "").rstrip("/")
    key = config_manager.get("soulseek.api_key", "") or ""
    headers = {"Accept": "application/json"}
    if key:
        headers["X-API-Key"] = key
    return base, headers


def _peer_score(free_slots: Any, upload_speed: Any, queue_length: Any) -> float:
    try:
        slots = int(free_slots or 0)
        speed = int(upload_speed or 0)
        queue = int(queue_length or 0)
    except (TypeError, ValueError):
        return 0.0
    score = 5.0 if slots > 0 else 1.0
    if speed >= 1_000_000:
        score += 6.0
    elif speed >= 200_000:
        score += 3.0
    elif speed > 0:
        score += 1.0
    if queue > 50:
        score -= 4.0
    elif queue > 10:
        score -= 1.5
    return max(0.0, score)


def parse_slskd_responses(
    responses: list[dict[str, Any]], system_code: str
) -> list[GameSearchCandidate]:
    """Convert slskd search responses into normalized ``GameSearchCandidate``s. Pure."""
    valid_exts = valid_extensions_for(system_code, include_archives=True)
    out: list[GameSearchCandidate] = []
    for resp in responses or []:
        if not isinstance(resp, dict):
            continue
        username = str(resp.get("username") or "").strip()
        if not username:
            continue
        pscore = _peer_score(
            resp.get("hasFreeUploadSlot"),
            resp.get("uploadSpeed"),
            resp.get("queueLength"),
        )
        for f in resp.get("files") or []:
            if not isinstance(f, dict):
                continue
            filename = str(f.get("filename") or "").strip()
            if not filename or is_unsafe_filename(filename):
                continue
            ext = _ext_of(filename)
            if valid_exts and ext not in valid_exts:
                continue
            base = filename.replace("\\", "/").rsplit("/", 1)[-1]
            stem = base.rsplit(".", 1)[0] if "." in base else base
            out.append(
                GameSearchCandidate(
                    source="soulseek",
                    release_title=stem,
                    ref_key=f"soulseek:{username}:{filename}",
                    size_bytes=int(f.get("size", 0) or 0),
                    username=username,
                    filename=filename,
                    peer_score=pscore,
                    region=detect_region(base) or detect_region(filename),
                    format_hint=detect_format_hint(base, filename),
                )
            )
    return out


def search_soulseek(
    queries: list[dict[str, Any]],
    system_code: str,
    *,
    http_session=None,
    has_match: Callable[[list[GameSearchCandidate]], bool] = bool,
    poll_seconds: float = 8.0,
    interactive: bool = False,
) -> tuple[list[GameSearchCandidate], list[str]]:
    """Search Soulseek (slskd) for matching game ROM/disc files.

    Soulseek requires EVERY word in ``searchText`` to appear in a peer's full
    file path. Because most ROM shares live in folders named e.g.
    ``Sony - PlayStation\\Twisted Metal (USA).chd`` or ``PSX\\...`` (not
    ``PS1``), we search the clean game title FIRST and filter strictly by valid
    system extensions + platform markers, falling back to an alias-qualified
    query only when the broad search yields no usable match.
    """
    base, headers = _slskd_conn()
    if not base:
        return [], ["Soulseek (slskd) is not configured"]

    http = http_session or requests
    candidates: list[GameSearchCandidate] = []
    errors: list[str] = []

    single_queries = [q for q in queries if not q.get("is_set_query")]
    if not single_queries:
        return [], []

    # Broad clean title first (last single query from build_search_queries), then
    # primary alias fallback if broad returns zero valid files.
    slskd_plan: list[str] = []
    broad_first = single_queries[-1]["query"]
    slskd_plan.append(broad_first)
    for q_spec in single_queries[:2]:
        qt = q_spec["query"]
        if qt.lower() != broad_first.lower():
            slskd_plan.append(qt)
            if len(slskd_plan) >= 2:
                break

    alternate = _alternate_sequel_query(broad_first)
    if alternate and alternate not in slskd_plan:
        slskd_plan.append(alternate)

    max_wait = 8.0 if interactive else _SLSKD_DEFAULT_WAIT_SECONDS
    for query_text in slskd_plan:
        if has_match(candidates):
            break
        slot = reserve_search_slot(_SLSKD_MIN_GAP_SECONDS, max_wait_seconds=max_wait)
        if slot is None:
            errors.append("Soulseek search skipped — shared slskd rate-limit budget busy")
            break
        wait = slot - time.monotonic()
        if wait > 0:
            time.sleep(wait)

        search_id = str(uuid.uuid4())
        created_id: str | None = None
        try:
            payload = {
                "id": search_id,
                "searchText": query_text,
                "timeout": int(max(10, poll_seconds + 6) * 1000),
                "filterResponses": True,
                "minimumResponseFileCount": 1,
            }
            create = http.post(
                f"{base}/api/v0/searches",
                json=payload,
                headers=headers,
                timeout=12,
            )
            if getattr(create, "status_code", 0) == 429:
                retry_after = getattr(create, "headers", {}).get("Retry-After")
                note_rate_limited(retry_after)
                errors.append("Soulseek rate-limited (HTTP 429)")
                break
            create.raise_for_status()
            try:
                body = create.json()
                if isinstance(body, dict) and body.get("id"):
                    created_id = str(body["id"])
                elif isinstance(body, str) and body.strip():
                    created_id = body.strip().strip('"')
            except Exception:  # noqa: BLE001
                created_id = None
            active_id = created_id or search_id

            deadline = time.monotonic() + max(1.0, float(poll_seconds))
            first_hit_at: float | None = None
            best_parsed: list[GameSearchCandidate] = []
            while time.monotonic() < deadline:
                time.sleep(min(0.75, max(0.1, deadline - time.monotonic())))
                resp = http.get(
                    f"{base}/api/v0/searches/{active_id}/responses",
                    headers=headers,
                    timeout=10,
                )
                if getattr(resp, "ok", False):
                    data = resp.json()
                    if isinstance(data, list) and data:
                        parsed = parse_slskd_responses(data, system_code)
                        if parsed:
                            best_parsed = parsed
                        if parsed and (first_hit_at is not None or has_match(parsed)):
                            if first_hit_at is None:
                                first_hit_at = time.monotonic()
                            # Once we have plenty of hits or waited 2.2s after the first hit
                            # so faster peers with free slots could reply, return immediately.
                            if len(best_parsed) >= 15 or (time.monotonic() - first_hit_at) >= 2.2:
                                break
            candidates.extend(best_parsed)
        except Exception as exc:
            logger.warning("Soulseek games search failed for %r: %s", query_text, exc)
            errors.append(f"Soulseek search error for {query_text!r}: {exc}")
        finally:
            try:
                if hasattr(http, "delete"):
                    http.delete(
                        f"{base}/api/v0/searches/{created_id or search_id}",
                        headers=headers,
                        timeout=5,
                    )
            except Exception as exc:  # noqa: BLE001 - slskd ends a search by itself
                logger.debug("Soulseek games search cleanup failed for %r: %s", query_text, exc)
    return candidates, errors


def search_all_sources(
    *,
    game_name: str,
    system_code: str,
    system_name: str | None = None,
    game_region: str | None = None,
    region_preferences: list[str] | None = None,
    disc_format_preference: str = "chd",
    upgrade_reason: str | None = None,
    sources: list[str] | None = None,
    tried_refs: set[str] | None = None,
    interactive: bool = False,
    addon_title: str | None = None,
    prowlarr_searcher: Callable[..., tuple[list[GameSearchCandidate], list[str]]] | None = None,
    soulseek_searcher: Callable[..., tuple[list[GameSearchCandidate], list[str]]] | None = None,
) -> dict[str, Any]:
    """Run Prowlarr + Soulseek search and return ranked candidates + diagnostics."""
    active_sources = list(sources or ["torrent", "usenet", "soulseek"])
    prefer_chd = disc_format_preference == "chd" or upgrade_reason == "iso_to_chd"
    queries = build_search_queries(
        game_name,
        system_code,
        system_name=system_name,
        region_preferences=region_preferences,
        prefer_chd=prefer_chd,
    )

    if addon_title:
        queries = [{"query": f"{search_words(clean_game_title(game_name))} {addon_title} {tag}", "is_set_query": False}
                   for tag in ("update", "DLC")]

    options = dict(
        game_name=game_name,
        system_code=system_code,
        system_name=system_name,
        game_region=game_region,
        region_preferences=region_preferences,
        disc_format_preference=disc_format_preference,
        upgrade_reason=upgrade_reason,
        tried_refs=tried_refs,
        source_priority=active_sources,
        addon_title=addon_title,
    )

    def has_match(batch: list[GameSearchCandidate]) -> bool:
        return any(c.accepted and not c.is_set_pack for c in evaluate_and_rank_candidates(batch, **options))

    raw_candidates: list[GameSearchCandidate] = []
    errors: list[str] = []

    if any(s in ("torrent", "usenet") for s in active_sources):
        if prowlarr_searcher is not None:
            cands, errs = prowlarr_searcher(queries, system_code, sources=active_sources)
        else:
            cands, errs = search_prowlarr(
                queries, system_code, sources=active_sources, interactive=interactive, has_match=has_match
            )
        raw_candidates.extend(cands)
        errors.extend(errs)

    if "soulseek" in active_sources:
        if soulseek_searcher is not None:
            cands, errs = soulseek_searcher(queries, system_code)
        else:
            cands, errs = search_soulseek(queries, system_code, interactive=interactive, has_match=has_match)
        raw_candidates.extend(cands)
        errors.extend(errs)

    ranked = evaluate_and_rank_candidates(raw_candidates, **options)
    accepted = [c for c in ranked if c.accepted]
    rejected = [c for c in ranked if not c.accepted]
    return {
        "queries": queries,
        "candidates": ranked,
        "accepted": accepted,
        "rejected": rejected,
        "errors": errors,
    }
