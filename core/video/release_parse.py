"""Parse a scene/p2p release title into structured quality + scope fields.

This is the video equivalent of Sonarr/Radarr's release parser: given a raw name
like ``The Wire S02 1080p BluRay x265 DDP5.1-GROUP`` it pulls out resolution,
source, codec, HDR, audio, group, repack/proper, and the SEASON/EPISODE scope
(single episode vs season pack vs complete-series pack). The download engine and
the search UI both rely on this to validate that a hit actually matches what was
searched (a season search must return the *whole* season, etc.).

Pure + regex-only (no DB, no network) so it's unit-tested in isolation. Isolated —
imports only the shared name comparison; the music side never imports it.
"""

from __future__ import annotations

import os
import re
import unicodedata
from typing import Any

from core.acceleration import ratio as sequence_ratio

# Resolution — first match wins (most specific first).
_RES = [
    (re.compile(r"\b(2160p|4k|uhd)\b", re.I), "2160p"),
    (re.compile(r"\b1080[pi]\b", re.I), "1080p"),
    (re.compile(r"\b720[pi]\b", re.I), "720p"),
    (re.compile(r"\b(480[pi]|576[pi])\b", re.I), "480p"),
]
# Source — order matters (remux before bluray; web-dl before webrip).
_SOURCE = [
    (re.compile(r"\bremux\b", re.I), "remux"),
    (re.compile(r"\b(blu-?ray|bdrip|brrip|bd25|bd50)\b", re.I), "bluray"),
    (re.compile(r"\b(web-?dl|web\.?dl|amzn|nf|dsnp|hmax|atvp)\b", re.I), "web-dl"),
    (re.compile(r"\bweb-?rip\b", re.I), "webrip"),
    (re.compile(r"\bweb\b", re.I), "web-dl"),   # plain "WEB" (very common) — treat as WEB-DL
    (re.compile(r"\bhdtv\b", re.I), "hdtv"),
    # a pre-release DVD rip is cam-grade whatever it is spelled as (PreDVDRip,
    # PRE-DVD, PDVDRip). it sits before the plain DVD rule, which would take
    # the "DVDRip" in "PRE-DVDRip" for a retail disc
    (re.compile(r"\b(pre[-. ]?dvd(rip)?|pdvd(rip)?)\b", re.I), "cam"),
    (re.compile(r"\b(dvdrip|dvd)\b", re.I), "dvd"),
    # CAMRip/HDCAMRip, telesync (TS/HDTS/TSRip) and telecine (HDTC) are cam-grade
    # too, joined or split: HD-CAM, CAM-Rip, HD-TS, HD-TC
    (re.compile(r"\b(cam|hd[-. ]?cam|cam[-. ]?rip|hd[-. ]?cam[-. ]?rip|ts|tsrip|telesync|"
                r"hd[-. ]?ts|hd[-. ]?tsrip|hd[-. ]?tc|telecine)\b", re.I), "cam"),
    (re.compile(r"\b(scr|screener|dvdscr|bdscr)\b", re.I), "screener"),
    (re.compile(r"\bworkprint\b", re.I), "workprint"),
]
_CODEC = [
    (re.compile(r"\b(x265|h\.?265|hevc)\b", re.I), "hevc"),
    (re.compile(r"\b(x264|h\.?264|avc)\b", re.I), "x264"),
    (re.compile(r"\bav1\b", re.I), "av1"),
]
_HDR = [
    (re.compile(r"\b(dolby\s?vision|do?vi|\bdv\b)\b", re.I), "dv"),
    (re.compile(r"\bhdr10\+\b", re.I), "hdr10"),
    (re.compile(r"\bhdr10\b", re.I), "hdr10"),
    (re.compile(r"\bhdr\b", re.I), "hdr"),
]
_AUDIO = [
    (re.compile(r"\batmos\b", re.I), "atmos"),
    (re.compile(r"\b(truehd|true-hd)\b", re.I), "truehd"),
    (re.compile(r"\b(dts-?hd|dts-?x)\b", re.I), "dts-hd"),
    (re.compile(r"\bdts\b", re.I), "dts"),
    (re.compile(r"\b(ddp|eac3|dd\+)\b", re.I), "eac3"),
    (re.compile(r"\b(ac3|dd5\.?1|dd2\.?0)\b", re.I), "ac3"),
    (re.compile(r"\baac\b", re.I), "aac"),
]

# S01-S05, S01-05, and the words between: 'S01 to S05', 'S01 a S05' (french),
# 'S01 bis S05' (german) (#2748)
_RANGE_TO = r"(?:\s*[-–]\s*|[\s._]+(?:to|a|à|au|bis|al)[\s._]+)"
_RANGE = re.compile(r"\bS(\d{1,2})" + _RANGE_TO + r"S?(\d{1,2})\b", re.I)
# 'Spy x Family S2 - 05 (1080p)': fansub naming, one episode of season 2. never a
# resolution ('S2 - 1080p', 'S2 - 720') or more than one ('S2 - 01-12', 'S1 - 03 + OVA')
_SEASON_DASH_EP = re.compile(
    r"\bS(\d{1,2})\s+[-–]\s+(?!(?:480|576|720)\b)(\d{1,3})(?:v\d)?"
    r"(?![\dA-Za-z]|\.\d\b|\s*(?:[-–~&]|to\b)\s*\d{1,3}\b|\s*\+)", re.I)
# a release group's tag, not the site a torrent came from ('[ www.Site.com ]')
_LEADING_TAG = re.compile(r"^\s*\[(?![^\]]*\.[a-z]{2,6}\s*\])", re.I)
_DISC_WORD = re.compile(r"\b(?:bd(?:-?rip|remux)?|blu-?ray|brrip|dvd(?:-?rip)?)\b", re.I)
_PACK_WORD = re.compile(r"\b(?:batch|pack|box[ ._-]?set|seasons)\b", re.I)
# Season allows 3 digits — long-running dailies really do reach S277 (House Hunters).
_SXXEXX = re.compile(r"\bS(\d{1,3})[\s.]?E(\d{1,3})\b", re.I)        # S02E03 / S277E05
# Multi-episode file (Sonarr's S01E01E02 shapes): E01E02[E03…], E01-E02, or E01-02.
# The bare -NN tail must not swallow a resolution ('S01E01-1080p') — the lookahead
# rejects a digit run that continues or ends in 'p'.
_SXXEXX_SPAN = re.compile(
    r"\bS(\d{1,3})[\s.]?E(\d{1,3})((?:[-.\s]?E\d{1,3})+|-\d{1,3}(?![\dp]))\b", re.I)
# Classic NxNN numbering (1x02, 01x02, 1x02-03, 1x02-1x03). Two-plus episode digits
# keep aspect ratios (4x3, 16x9) and resolutions (1920x1080) from ever matching.
_NXNN = re.compile(
    r"\b(\d{1,2})x(\d{2,3})(?:\s*[-–]\s*(?:\d{1,2}x)?(\d{2,3})(?![\dp]))?\b", re.I)
_SXX = re.compile(r"\bS(\d{1,3})\b", re.I)                          # S02 (pack)
# Season 2, and the word in the languages packs are named in: french packs
# are "Saison 1", german "Staffel 1" (#2368)
_SEASON_WORD = re.compile(
    r"\b(?:season|saison|staffel|temporada|stagione)[\s._-]?(\d{1,2})\b", re.I)
# Spelled-out episode wording: 'Episode 1', 'Episodes 1-2', 'Ep 03', 'Ep.04', 'Folge 2'
_EPISODE_WORD = re.compile(
    r"\b(?:episodes?|épisodes?|episodio|folge|ep\.?)[\s._-]*(\d{1,3})"
    r"(?:\s*[-–]\s*(?:(?:episodes?|ep\.?)[\s._-]*)?(\d{1,3})(?![\dp]))?\b", re.I)
# a season range in words (#2750): 'Seasons 1-5', 'Saisons 1 à 5',
# 'Staffeln 1-3', 'Season 1 to 3', 'Saison 1 - Saison 4'. a dash after one
# singular season word needs a second season word, so 'Season 2 - 05' (an
# episode) never reads as a run of seasons
_SW1 = r"(?:season|saison|staffel|temporada|stagione)"
_SWN = r"(?:seasons|saisons|staffeln|temporadas|stagioni)"
_SEASON_WORD_RANGE = re.compile(
    r"\b(?:" + _SWN + r"[\s._-]?(\d{1,2})" + _RANGE_TO + r"(?:(?:" + _SW1 + r"|s)[\s._-]?)?(\d{1,2})"
    r"|" + _SW1 + r"[\s._-]?(\d{1,2})[\s._]+(?:to|a|à|au|bis|al)[\s._]+(?:(?:" + _SW1
    + r"|s)[\s._-]?)?(\d{1,2})"
    r"|" + _SW1 + r"[\s._-]?(\d{1,2})\s*[-–]\s*(?:" + _SW1 + r"|s)[\s._-]?(\d{1,2}))\b", re.I)
# the words a release uses for "the whole thing", in the languages packs are
# named in. matched without case, so 'iNTEGRALE' counts (#2750): english
# COMPLETE, french INTEGRALE / L'Intégrale / Complète, spanish and italian
# Completa, portuguese Completa / Completo, german Komplett(e), dutch Compleet
_COMPLETE_WORDS = (r"compl[eèé]te|completa|completo|komplett(?:e)?|compleet"
                   r"|int[eé]grale|collection|all\s?seasons|toutes[\s._-]+les[\s._-]+saisons")
_COMPLETE = re.compile(r"(?<![a-z0-9])(" + _COMPLETE_WORDS + r")(?![a-z0-9])", re.I)
# A full disc image: the whole Blu-ray / DVD (an .iso, or a BDMV / VIDEO_TS
# folder), not a playable file. Nothing in the importer can take one, so a grab
# downloads 30-90 GB that can only fail. 'COMPLETE' alone is a TV series pack
# (_COMPLETE above), so only COMPLETE sitting right before (UHD) BLURAY counts.
# ISO counts only as the last word or right before the group, so a title that
# contains the word ('The.Iso.Show') isn't caught, and it has to follow a dot or
# space so a group called iSO ('...H.264-iSO') isn't either.
_DISC = re.compile(
    r"\bbdmv\b|\bbd(?:25|50|66|100)\b|\bbr-?disk\b|\bdvd(?:5|9|-?r)\b"
    r"|(?<=[ ._])iso(?=-[A-Za-z0-9]+\s*$|\s*$)", re.I)
# COMPLETE BLURAY is looser: 'Show.S01.Complete.Bluray.1080p.HEVC' is a tv pack
_COMPLETE_BD = re.compile(r"\bcomplete[ ._-]+(?:uhd[ ._-]+)?blu-?ray\b", re.I)
# An encoder name or REMUX means a single playable file, whatever else the name says
_ENCODE = re.compile(r"\b(x26[45]|remux)\b", re.I)
# and for COMPLETE BLURAY, any codec or web/rip source does too
_PLAYABLE = re.compile(
    r"\b(x26[45]|h\.?26[45]|hevc|xvid|divx|remux|web-?dl|webrip|bdrip|brrip|hdtv)\b", re.I)
_GROUP = re.compile(r"-([A-Za-z0-9]{2,})\s*$")
# Daily/date-named releases — 'The.Daily.Show.2026.07.08.Guest.1080p...' (Sonarr's
# daily-series naming). Dots/spaces/dashes between the parts; month/day validated.
_AIR_DATE = re.compile(r"\b((?:19|20)\d{2})[ ._-](0[1-9]|1[0-2])[ ._-](0[1-9]|[12]\d|3[01])\b")


def _first(table, text) -> Any:
    for rx, val in table:
        if rx.search(text):
            return val
    return None


# Release year — a 4-digit 19xx/20xx not embedded in a longer number. The LAST match is the
# release year (a year IN the title, e.g. "Blade Runner 2049", comes before it).
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


# audio language tags, the way the scene writes them. a bare release with no
# tag is the original audio. subs-only tags (VOSTFR, SUBFRENCH, FRENCH.SUBS)
# are not audio and never count.
_LANG_TAGS = (
    ("fr", r"truefrench|french|vff|vfq|vfi|vf2|vof|vf"),
    ("de", r"german|deutsch"),
    ("it", r"italian|ita"),
    ("es", r"spanish|castellano|latino|esp|spa"),
    ("pt", r"portuguese|dublado|nacional|pt-?br"),
    ("ja", r"japanese|jpn"),
    ("ko", r"korean|kor"),
    ("zh", r"chinese|mandarin|cantonese"),
    ("ru", r"russian|rus"),
    ("pl", r"polish|pldub"),
    ("nl", r"dutch|flemish"),
    ("sv", r"swedish"),
    ("da", r"danish"),
    ("no", r"norwegian"),
    ("fi", r"finnish"),
    ("hi", r"hindi"),
    ("tr", r"turkish"),
    ("cs", r"czech"),
    ("hu", r"hungarian"),
    ("ar", r"arabic"),
    ("uk", r"ukrainian"),
    ("en", r"english|eng"),
)
_EDGE_L, _EDGE_R = r"(?<![a-z0-9])", r"(?![a-z0-9])"
_LANG_RX = [(code, re.compile(_EDGE_L + "(?:" + words + ")" + _EDGE_R
                              + r"(?![ ._-]?(?:subs?|subbed|subtitles?)" + _EDGE_R + ")", re.I))
            for code, words in _LANG_TAGS]
# MULTi / DUAL / Dual Audio, and the german 'GERMAN.DL' (dual language)
_MULTI_RX = re.compile(_EDGE_L + r"(?:multi|dual(?:[ ._-]?audio)?"
                       r"|(?<=german[ ._-]|french[ ._-])dl|(?<=italian[ ._-]|deutsch[ ._-])dl)"
                       + _EDGE_R, re.I)


def _tag_tail(title: Any):
    """the part of a release name after the title, where the scene puts its
    tags. None when there is no year or quality token to cut at."""
    t = str(title or "")
    cut = None
    years = list(_YEAR_TOKEN.finditer(t))
    if years and _spaces(t[:years[-1].start()]):
        cut = years[-1].start()
    m = _META_BOUNDARY.search(t)
    if m and _spaces(t[:m.start()]) and (cut is None or m.start() < cut):
        cut = m.start()
    return None if cut is None else t[cut:]


def parse_languages(title: Any) -> tuple:
    """(audio language codes, multi) from a release name's tags. only the part
    after the title counts, so 'The.French.Dispatch.2021...' isn't french."""
    tail = _tag_tail(title)
    if tail is None:
        return [], False
    codes = [code for code, rx in _LANG_RX if rx.search(tail)]
    return codes, bool(_MULTI_RX.search(tail))


# subtitle tags. VOSTFR / VOSTA style (original audio, subs in that language),
# SUBFRENCH, FRENCH.SUBS, ESubs, and the language-less ones (MULTiSUBS, SUBBED).
_SUB_PREFIX = {"fr": "vostfr|vost|subfrench|subfr|stfr", "en": "esubs?|subeng|vosta|engsubs?",
               "de": "subgerman|subger", "it": "subita", "es": "subspa|subesp|vose"}
_SUB_LANG_RX = [
    (code, re.compile(_EDGE_L + "(?:" + "|".join(filter(None, (
        _SUB_PREFIX.get(code),
        "(?:" + words + ")[ ._-]?(?:subs?|subbed|subtitles?)"))) + ")" + _EDGE_R, re.I))
    for code, words in _LANG_TAGS
]
_SUBS_ANY_RX = re.compile(_EDGE_L + r"(?:multi[ ._-]?subs?|subbed|subs|subtitles|hardsubs?)" + _EDGE_R,
                          re.I)


def parse_subtitle_tags(title: Any) -> tuple:
    """(subtitle language codes, subbed) from a release name's tags. ``subbed``
    is true for any subtitle tag, a language-less one (MULTiSUBS) included."""
    tail = _tag_tail(title)
    if tail is None:
        return [], False
    codes = [code for code, rx in _SUB_LANG_RX if rx.search(tail)]
    return codes, bool(codes) or bool(_SUBS_ANY_RX.search(tail))


def release_languages(title: Any) -> dict:
    """what a release name says about its languages: audio codes, multi, and
    the subtitles it carries. empty when the name tags none (#2120)."""
    audio, multi = parse_languages(title)
    subs, subbed = parse_subtitle_tags(title)
    return {"audio": audio, "multi": multi, "subs": subs, "subbed": subbed}


def parse_release(title: Any) -> dict:
    """Parse a release name into quality + scope fields. Never raises."""
    t = str(title or "")
    _years = _YEAR.findall(t)
    out = {
        "title": t,
        "year": int(_years[-1]) if _years else None,
        "resolution": _first(_RES, t),
        "source": _first(_SOURCE, t),
        "codec": _first(_CODEC, t),
        "hdr": _first(_HDR, t),
        "audio": _first(_AUDIO, t),
        "group": None,
        "repack": bool(re.search(r"\brepack\b", t, re.I)),
        "proper": bool(re.search(r"\bproper\b", t, re.I)),
        "three_d": bool(re.search(r"\b3d\b", t, re.I)),
        "disc_image": (bool(_DISC.search(t)) and not _ENCODE.search(t))
                      or (bool(_COMPLETE_BD.search(t)) and not _PLAYABLE.search(t)),
        "season": None,
        "season_end": None,
        "episode": None,
        "episode_end": None,
        "dash_episode": False,
        "air_date": None,
        "is_season_pack": False,
        "is_series_pack": False,
    }
    out["languages"], out["multi"] = parse_languages(t)
    # subtitle tags (VOSTFR, ENG.SUBS, MULTiSUBS): the fallback policy reads them (#2556)
    out["subs"], out["subbed"] = parse_subtitle_tags(t)
    # a DVD remux ('Duckman S01 NTSC DVD REMUX') is a disc at SD, not a
    # resolution-less blu-ray remux: read as remux it had no tier at all
    if (out["source"] == "remux" and not out["resolution"]
            and re.search(r"\b(dvd|ntsc|pal)\b", t, re.I)):
        out["source"] = "dvd"
    g = _GROUP.search(t)
    if g:
        out["group"] = g.group(1)
    ad = _AIR_DATE.search(t)
    if ad:
        out["air_date"] = ad.group(1) + "-" + ad.group(2) + "-" + ad.group(3)

    dash = _dash_episode(t)
    rng = None if dash else _season_range(t)
    span = _SXXEXX_SPAN.search(t)
    m = _SXXEXX.search(t)
    nx = _NXNN.search(t)
    if rng:
        out["season"], out["season_end"] = rng
        out["is_series_pack"] = True
    elif dash:
        out["season"], out["episode"] = dash
        out["dash_episode"] = True
    elif span:
        first, last = int(span.group(2)), int(re.findall(r"\d+", span.group(3))[-1])
        out["season"] = int(span.group(1))
        out["episode"] = first
        if last > first:
            out["episode_end"] = last   # a nonsense span (E05-04) degrades to E05
    elif m:
        out["season"] = int(m.group(1))
        out["episode"] = int(m.group(2))
    elif nx:
        out["season"] = int(nx.group(1))
        first = int(nx.group(2))
        out["episode"] = first
        if nx.group(3):
            last = int(nx.group(3))
            if last > first:
                out["episode_end"] = last
    else:
        sm = _SXX.search(t) or _SEASON_WORD.search(t)
        em = _EPISODE_WORD.search(t)
        if sm and em:
            out["season"] = int(sm.group(1))
            first = int(em.group(1))
            out["episode"] = first
            if em.group(2):
                last = int(em.group(2))
                if last > first:
                    out["episode_end"] = last
        elif sm:
            out["season"] = int(sm.group(1))
            out["is_season_pack"] = True
        elif em:
            first = int(em.group(1))
            out["episode"] = first
            if em.group(2):
                last = int(em.group(2))
                if last > first:
                    out["episode_end"] = last
        # the whole show: COMPLETE, INTEGRALE and the like with no season.
        # with one season ('S02.COMPLETE', 'Saison 2 Intégrale') it is that
        # season, whole: a season pack, the way the arr apps read it (#2750)
        if _COMPLETE.search(t) and out["episode"] is None and out["season"] is None:
            out["is_series_pack"] = True
            out["is_season_pack"] = False
    return out


def _dash_episode(t: str):
    """(season, episode) of 'S2 - 05', or None. 'Show S01 - 05' can also be a pack
    of seasons 1 to 5, so it takes a sign of one episode: a video file's
    extension, a number that can't end the range, or a group's [tag] up front
    (not on a disc rip, those come in packs, nor on a bare 'S1 - 5')."""
    m = _SEASON_DASH_EP.search(t)
    if not m or _COMPLETE.search(t) or _PACK_WORD.search(t):
        return None
    rng = _RANGE.search(t)
    if rng and rng.start() < m.start():      # 'S01-S02 - 05'
        return None
    season, episode = int(m.group(1)), int(m.group(2))
    tagged = _LEADING_TAG.match(t) and len(m.group(2)) > 1 and not _DISC_WORD.search(t)
    if episode and (tagged or _VIDEO_EXT.search(t) or episode <= season):
        return season, episode
    return None


def _season_range(t: str):
    """(first, last) season of a multi-season pack's name, or None.
    'S01-S05', 'S01 to S05', 'Saisons 1 à 5' (#2750)"""
    m = _RANGE.search(t)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _SEASON_WORD_RANGE.search(t)
    if m:
        nums = [int(g) for g in m.groups() if g is not None]
        if len(nums) == 2 and nums[1] > nums[0]:
            return nums[0], nums[1]
    return None


# ── Title extraction + matching (Radarr/Sonarr-parity title gate) ──────────────
# The download engine must confirm a hit's TITLE matches the wanted film/show, not
# just the year — otherwise a text search for "Paradox (2017)" happily accepts
# "The Cloverfield Paradox 2018" (title is a substring, year is one off). We isolate
# the title portion of the release name, normalize it, and require a real match.

_YEAR_TOKEN = re.compile(r"\b(?:19|20)\d{2}\b")
# First "release metadata" token — where the title ends when there's no usable year.
_META_BOUNDARY = re.compile(
    r"\b(?:2160p|1080[pi]|720[pi]|480[pi]|576[pi]|4k|uhd"
    r"|blu-?ray|bdrip|brrip|web-?dl|web-?rip|web|hdtv|dvdrip|dvd|remux|hdcam|cam|telesync|hdts"
    r"|x264|x265|h\.?264|h\.?265|hevc|avc|av1"
    r"|s\d{1,3}(?:e\d{1,3})?|\d{1,2}x\d{2,3}|seasons?"
    r"|(?:saisons?|staffeln?|temporadas?|stagion[ei])[ ._-]?\d{1,2}"
    r"|(?:episodes?|épisodes?|episodio|folge|ep\.?)[ ._-]?\d{1,3}"
    # a complete-series pack's own words end the title too: 'Show.Complete.Series'
    # and 'Show.The.Complete.Series' are Show (#2233). bare COMPLETE only right
    # before a quality or source token, so a title with the word in it stays whole
    r"|(?:the[ ._-]+)?complete[ ._-]+(?:series|seasons?|collection|box[ ._-]?set)"
    r"|all[ ._-]+seasons|toutes[ ._-]+les[ ._-]+saisons"
    # french INTEGRALE (any case: 'iNTEGRALE', #2750) always ends the title,
    # 'Kaamelott Integrale (Livres I a VI + Bonus)' is Kaamelott (#2747);
    # and the other languages' complete-series words
    r"|(?:l['’ ._-]?)?int[eé]grale|s[eé]rie[ ._-]+compl[eèé]te|serie[ ._-]+completa"
    r"|(?:die[ ._-]+)?komplette[ ._-]+serie|compleet"
    r"|complete(?=[ ._-]+(?:2160p|1080[pi]|720[pi]|480[pi]|4k|uhd|blu-?ray|web|hdtv|dvd|remux|multi"
    r"|truefrench|french|vff|vf2|vostfr|german|ita|spanish)\b))\b",
    re.I)
_ARTICLE = re.compile(r"^(?:the|a|an)\s+")
# Trailing words that are an edition of the SAME film, not a different title.
_EDITION_TOKENS = frozenset({
    "extended", "remastered", "remaster", "unrated", "uncut", "directors", "director",
    "cut", "edition", "theatrical", "special", "imax", "final", "ultimate", "definitive",
})
# trailing words that say what language a release is in, not what it's called:
# 'Rocco et ses frères (french)' is Rocco et ses frères (#2234). the long forms
# only, so a short tag can't eat a real word
_LANGUAGE_TOKENS = frozenset({
    "french", "truefrench", "vff", "vfq", "vostfr", "subfrench", "multi", "dual",
    "german", "deutsch", "italian", "spanish", "castellano", "latino", "portuguese",
    "dublado", "japanese", "korean", "chinese", "mandarin", "cantonese", "russian",
    "polish", "dutch", "flemish", "swedish", "danish", "norwegian", "finnish", "hindi",
    "turkish", "czech", "hungarian", "arabic", "ukrainian", "english", "subbed", "dubbed",
})
# words that make a title a different film, never tolerated as extra words:
# 'Kill Bill Vol 2', 'Rocky II', 'Dune Part Two', 'Wicked For Good'
_SEQUEL_TOKENS = frozenset({
    "part", "pt", "chapter", "vol", "volume", "episode", "ii", "iii", "iv", "vi",
    "vii", "viii", "ix", "xi", "xii", "two", "three", "four", "five", "returns",
    "reloaded", "revolutions", "rises", "begins", "origins", "resurrection", "redemption",
    "revenge", "sequel", "prequel", "continues", "forever", "again", "new", "next",
    "legacy", "reborn", "awakens", "strikes", "back", "for", "good", "and", "vs",
    "versus", "meets", "of", "the", "suite", "teil", "parte", "partie",
})
# a word that carries a title on ('Rocco et ses frères de sang', 'Rocco and
# the Sisters'): extra words starting with one are a longer title, not a
# director's name after this one
_CONTINUATION_WORDS = frozenset({
    "de", "du", "des", "la", "le", "les", "l", "d", "au", "aux", "et", "of", "the", "and",
    "a", "an", "in", "on", "at", "to", "from", "with", "without", "der", "die", "das",
    "den", "dem", "und", "im", "am", "vom", "von", "van", "het", "een", "del", "della",
    "di", "da", "dei", "il", "lo", "gli", "el", "los", "las", "y", "e", "en", "con",
    "do", "dos", "na", "no", "och", "og", "i", "pa",
})
# how many extra words a release may add after a title when its year is the
# wanted one (a director's name, 'Luchino Visconti')
_MAX_EXTRA_WORDS = 3


def _spaces(s: Any) -> str:
    """Separators (dots/underscores/dashes) → spaces, whitespace collapsed."""
    return re.sub(r"\s+", " ", re.sub(r"[._\-]+", " ", str(s or ""))).strip()


# a site's name on the front of a title: 'PSArips.com | MobLand.S02E01...',
# '[www.example.org] Show.S01E01', 'www.example.net - Movie 2019'. release
# groups stamp it into the file's own title tag, and the importer read
# "PSArips com MobLand" as the show (#2450). only a domain with a common
# site ending, followed by a separator a release name never uses, so a show
# named like a domain ('This.Is.Us - ...') is never cut
_SITE_TLDS = r"(?:com|org|net|io|to|cc|xyz|info|ru|club|ws|biz|lol|link|site|vip|pw|tk|cx|ch|is)"
_SITE_TAG = re.compile(
    r"^\s*(?:"
    r"[\[(]\s*(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\." + _SITE_TLDS + r"\s*[\])]\s*[|~:\u2013\u2014-]*"
    r"|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\." + _SITE_TLDS + r"\s*(?:[|~]+|\s[\u2013\u2014-]\s)"
    r")\s*",
    re.IGNORECASE,
)


def strip_site_tag(name: Any) -> str:
    """``name`` without a site's name stamped on its front (#2450)"""
    t = str(name or "")
    stripped = _SITE_TAG.sub("", t, count=1)
    return stripped if stripped.strip() else t


# a release group's tag on the front: '[ToonsHub] The Apothecary Diaries S02E06',
# '[SubsPlease] One Piece - 1071'. anime groups put it first and the title
# read 'toonshub the apothecary diaries' (#2823). a film named in brackets
# ('[REC] 2007', '[REC] 2') keeps it: only cut when a title starting with a
# letter follows
_GROUP_TAG = re.compile(r"^\s*(?:\[[^\[\]]*\]\s*[._-]?\s*)+(?=[^\W\d_])")


def strip_group_tag(name: Any) -> str:
    """``name`` without a leading [Group] tag (#2823), see _GROUP_TAG"""
    t = str(name or "")
    return _GROUP_TAG.sub("", t, count=1)


def extract_title(release_name: Any) -> str:
    """The title portion of a release name — everything before the release year (the
    LAST year token, so 'Blade Runner 2049 2017 1080p' keeps '2049') or before the
    first quality/scope token, whichever comes FIRST. The scope token matters for
    date-named daily releases ('Show.S277E05.2026.07.08...'): the date's year sits
    AFTER the SxxExx, and cutting only at the year would leave numbering junk in the
    title. Returns '' when the title can't be isolated (e.g. a numeric-only title
    like '2012' with no release year)."""
    t = strip_group_tag(strip_site_tag(str(release_name or ""))).strip()
    if not t:
        return ""
    cut = None
    years = list(_YEAR_TOKEN.finditer(t))
    if years and _spaces(t[:years[-1].start()]):
        cut = years[-1].start()          # cut at the release year (keeps years IN the title)
    m = _META_BOUNDARY.search(t)         # first quality/scope token wins if it comes earlier
    if m and _spaces(t[:m.start()]) and (cut is None or m.start() < cut):
        cut = m.start()
    run = _episode_run(t)                # '[Group] Frieren - 01-28 [1080p]' is Frieren (#3225)
    if run and _spaces(t[:run.start()]) and (cut is None or run.start() < cut):
        cut = run.start()
    if cut is None:
        cut = len(t)
    return _spaces(t[:cut])


_VIDEO_EXT = re.compile(r"(?i)\.(?:mkv|mp4|avi|m4v|mov|ts|wmv|mpe?g|webm)$")
_DASH_NUMBER_END = re.compile(
    r"(?<!\d)\s+[-\u2013]\s+(?!(?:19|20)\d\d(?!\d))(\d{1,4})(?:v\d+)?(?:\s*\[[^\]]*\])*\s*$")


# 'Hunter x Hunter (2011) (001-148)', 'Show - 01 ~ 64 [1080p]': an anime batch
# names its first and last episode, and no season
_EPISODE_RUN = re.compile(r"(?<!\w)(?<!\d\.)e?0{0,3}1\s?[-–~]\s?e?(\d{2,4})(?:v\d)?(?!\w)", re.I)


def _episode_run(text: str):
    """the match, None without one. 'Apollo 1 - 1967' is a year"""
    m = _EPISODE_RUN.search(text)
    return m if m and int(m.group(1)) > 1 and not 1900 <= int(m.group(1)) <= 2099 else None


def episode_run_end(parsed: dict) -> int | None:
    """the last episode of a batch that runs from episode 1 and names no
    season, or None (#3225)"""
    if parsed.get("season") is not None:
        return None
    if parsed.get("episode") is not None:
        return parsed.get("episode_end") if parsed["episode"] == 1 else None
    m = _episode_run(str(parsed.get("title") or ""))
    return int(m.group(1)) if m else None


def has_absolute_episode(release_name: Any, absolute: Any) -> bool:
    """True when the release carries this ABSOLUTE episode number as a standalone
    token in its title region — anime naming ('[SubsPlease] One Piece - 1071
    (1080p)', 'Show.E1071.1080p', '0523v2'). Only the text BEFORE the first
    quality/scope token is searched, so audio channels ('DDP5.1') and resolution
    digits can't false-match. Consulted only for releases with no SxxExx numbering,
    and only ACCEPTS — a miss means 'not proven', never a rejection by itself."""
    try:
        n = int(absolute)
    except (TypeError, ValueError):
        return False
    if n <= 0:
        return False
    t = str(release_name or "")
    # '[DragonMax] Kids On The Slope - 1080p - 06.mkv': the number after the
    # quality, on its own at the very end (#3010). never a range ('01 - 12')
    # or a year
    tail = _DASH_NUMBER_END.search(_VIDEO_EXT.sub("", t))
    if tail and int(tail.group(1)) == n:
        return True
    m = _META_BOUNDARY.search(t)
    head = _spaces(t[:m.start()] if m else t)
    return bool(re.search(r"(?<!\w)[Ee]?0*%d(?:v\d+)?(?!\w)" % n, head))


def normalize_title(s: Any) -> str:
    """Fold a title to a comparable key: strip accents, lowercase, '&'→'and',
    punctuation → space, drop a single leading article. 'The Dark Knight' and
    'dark.knight' both fold to 'dark knight'."""
    raw = str(s or "")
    s = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not s or _has_non_latin_letters(raw):
        # #1306: a title in a non-latin script folded to nothing, and a
        # wanted title of nothing let ANY release through. keep its letters.
        # a korean or japanese title with a number in it ('100일의 거짓말')
        # used to fold to just '100', the same as 'The 100', so the scene
        # releases of The 100 were taken as that show's. keep its letters too
        from core.text.fold import fold_title
        folded = fold_title(raw.replace("&", " and "), drop_brackets=False)
        return _ARTICLE.sub("", folded, count=1)
    return _ARTICLE.sub("", s, count=1)


def _has_non_latin_letters(raw: str) -> bool:
    """true when a title has a letter outside the latin script (hangul, kana,
    han, cyrillic...), which the ascii fold would drop. a latin letter with an
    accent or a stroke ('ø', 'ß') is not one: it folds as it always has."""
    for ch in raw:
        if ord(ch) < 128 or not ch.isalpha():
            continue
        try:
            if not unicodedata.name(ch).startswith("LATIN"):
                return True
        except ValueError:
            return True
    return False


# a talk show's billing words around the host's name: the scene names the
# show by the host alone ('Jimmy.Kimmel.2026.12.15', 'Seth.Meyers.2026.12.15')
_DAILY_PREFIXES = (
    "the tonight show starring", "the tonight show with", "the late show with",
    "the late late show with", "late late show with", "late night with",
    "last week tonight with", "the daily show with", "real time with",
    "the late show starring", "tonight with", "the show with",
)
_DAILY_SUFFIXES = ("live!", "live")


def daily_short_names(want_title: Any) -> list:
    """The short names the scene uses for a daily (talk) show (#2797):
    'Jimmy Kimmel Live!' is 'Jimmy Kimmel', 'Late Night with Seth Meyers' is
    'Seth Meyers', 'The Tonight Show Starring Jimmy Fallon' is 'Jimmy
    Fallon'. Only a name of two words or more counts, so a short name is a
    host's full name, never one first name another show shares. The titles
    themselves are not in the list."""
    items = [want_title] if isinstance(want_title, str) else list(want_title or [])
    out = []
    for raw in items:
        text = re.sub(r"\s+", " ", str(raw or "")).strip()
        low = text.lower()
        short = text
        for prefix in _DAILY_PREFIXES:
            if low.startswith(prefix + " "):
                short = text[len(prefix) + 1:]
                break
        low = short.lower()
        for suffix in _DAILY_SUFFIXES:
            if low.endswith(" " + suffix):
                short = short[:-(len(suffix) + 1)]
                break
        short = short.strip(" :-,")
        if len(short.split()) >= 2 and normalize_title(short) != normalize_title(text) \
                and short not in out:
            out.append(short)
    return out


def acceptable_titles(want_title: Any) -> set:
    """The set of normalized titles a release may legitimately carry. ``want_title`` is
    a single title OR an iterable of them (the film/show's primary title + its TMDB
    alternative / original-language titles) — this is how we beat Radarr/Sonarr on
    FALSE NEGATIVES: a release named by any known alias ('God Particle' for 'The
    Cloverfield Paradox', a foreign film under its original title) still matches."""
    if want_title is None:
        return set()
    items = [want_title] if isinstance(want_title, str) else list(want_title)
    return {n for n in (normalize_title(x) for x in items) if n}


# a wanted title that ends in its year: "Big Brother (2023)", "Dark Matter 2024"
_WANT_YEAR_SUFFIX = re.compile(r"^(.*?\S)[\s.]*\(?((?:19|20)\d{2})\)?\s*$")


def _year_qualified_wants(want_title: Any) -> list:
    """(normalized base title, year) for every wanted title that ends in a year.
    a title that IS a year ("1917") has no base and isn't one."""
    if want_title is None:
        return []
    items = [want_title] if isinstance(want_title, str) else list(want_title)
    out = []
    for raw in items:
        m = _WANT_YEAR_SUFFIX.match(str(raw or "").strip())
        if not m:
            continue
        base = normalize_title(m.group(1))
        if base:
            out.append((base, int(m.group(2))))
    return out


def title_region_year(cand: Any):
    """public name for the year in a release's title region, see below"""
    return _release_title_year(str(cand or ""))


def _release_title_year(cand: str):
    """the year a release name carries right after its title, or None:
    'Big.Brother.2023.S03E16' -> 2023, 'Blade Runner 2049 2017 1080p' -> 2017"""
    m = _META_BOUNDARY.search(cand)
    head = cand[:m.start()] if m else cand
    years = list(_YEAR_TOKEN.finditer(head))
    return int(years[-1].group()) if years else None


def year_guarded_title(title: Any, year: Any):
    """a name to accept a release under, guarded by the year when it is one
    word: 'Oben' (Up, in german) is a common word and would take any release
    called that, so it is accepted as 'Oben (2009)', which only matches a
    release carrying the year (one either way). a one-word name with no year
    to guard it is None (not accepted). a name already ending in a year, or
    of two words or more, comes back as it is (#2234)."""
    t = str(title or "").strip()
    if not t:
        return None
    m = _WANT_YEAR_SUFFIX.match(t)
    if m and normalize_title(m.group(1)):
        return t
    if len(normalize_title(t).split()) >= 2:
        return t
    try:
        y = int(str(year or "")[:4])
    except (TypeError, ValueError):
        return None
    return "%s (%d)" % (t, y) if 1900 <= y <= 2100 else None


def _extra_words_ok(rest: list, rel_year, want_year) -> bool:
    """the words a release adds after a whole wanted title, as the same film.
    edition and language words always ('Paradox Extended', 'Rocco et ses
    frères (french)'). anything else only when the release carries exactly the
    wanted year, a few words at most, no numbers, no sequel words and not
    starting like the title goes on ('de Sang', 'and the Sisters'): so
    'Rocco.et.ses.Frères.Luchino.Visconti.1960' is the film, and 'Wicked For
    Good 2025' or 'Dune Part Two' never pass for the first one (#2234)."""
    if not rest:
        return False
    if all(tok in _EDITION_TOKENS or tok in _LANGUAGE_TOKENS for tok in rest):
        return True
    try:
        wy = int(str(want_year or "")[:4])
    except (TypeError, ValueError):
        return False
    if not rel_year or rel_year != wy:
        return False
    words = [tok for tok in rest if tok not in _EDITION_TOKENS and tok not in _LANGUAGE_TOKENS]
    return (0 < len(words) <= _MAX_EXTRA_WORDS
            and words[0] not in _CONTINUATION_WORDS
            and all(tok.isalpha() and len(tok) > 1 and tok not in _SEQUEL_TOKENS
                    for tok in words))


# folder names libraries use inside a show or film folder, normalized
_LIBRARY_FOLDER_NAMES = frozenset((
    "extras", "specials", "special", "featurettes", "featurette", "bonus",
    "bonus features", "behind the scenes", "deleted scenes", "interviews",
    "trailers", "shorts", "other", "scenes", "samples", "sample",
))
# a file name that names its show: 'Attack on Titan - S00E15', not 'S01E01 - Pilot'
_NAME_BEFORE_EPISODE = re.compile(r"^\s*(?!s\d{1,3}e\d)[^\W\d_].*?[\s._-]s\d{1,3}e\d{1,4}", re.I)


def titles_match(release_name: Any, want_title: Any, want_year: Any = None) -> bool:
    """True when a release's parsed title matches ANY acceptable title (primary +
    aliases). Exact after normalization, tolerating only trailing edition words
    ('Paradox Extended' for 'Paradox') and squeezed spacing ('90DayFiance').

    Soulseek results are share PATHS, not scene one-liners — the show name often
    lives in a parent folder ('TV/90 Day Fiancé/Season 12/ep.mkv'), so every path
    SEGMENT is tried as a title candidate, not just the whole string. An
    unknown/unisolable title passes (the year gate still applies) so a numeric
    title like '2012' is never falsely rejected — we only ever REJECT on a
    confident mismatch against every acceptable title, never guess a match."""
    wants = acceptable_titles(want_title)
    if not wants:
        return True
    # "Big Brother (2023)" is how a library names a show to tell it from the
    # others, and the scene writes it 'Big.Brother.2023.S03E16', whose title
    # parses as "Big Brother" with the year cut off. that never equals
    # "big brother 2023", so every release for the show was "Wrong title". a
    # year-qualified title matches its bare base when the release carries the
    # same year (one either way). a release WITHOUT a year still doesn't, so
    # "Avatar: The Last Airbender (2024)" never takes the 2005 show's files.
    year_wants = _year_qualified_wants(want_title)
    raw = str(release_name or "")
    cands = [raw]
    segs = [s for s in re.split(r"[\\/]+", raw) if s.strip()]
    if len(segs) > 1:
        cands += segs

    def matches(cand, got):
        anime = _anime_title(cand)
        if anime and anime in wants:
            return True                                  # '[SubsPlease] One Piece - 1071'
        if any(got == w + " " + e for w in wants for e in _absolute_tail(got)):
            return True                                  # 'One.Piece.E1071.1080p'
        if year_wants:
            rel_year = _release_title_year(cand)
            if rel_year and any(got == base and abs(rel_year - year) <= 1
                                for base, year in year_wants):
                return True
        for want in wants:
            if got == want:
                return True
            if got.replace(" ", "") == want.replace(" ", ""):
                return True                              # '90DayFiance' == '90 day fiance'
            if got.startswith(want + " "):
                # past a one-word title only edition and language words:
                # 'Up Something 2009' isn't Up
                multi = len(want.split()) >= 2
                if _extra_words_ok(got[len(want):].split(),
                                   _release_title_year(cand) if multi else None,
                                   want_year if multi else None):
                    return True
        return False

    # a library's bonus folder ('Attack on Titan/Extras/Attack on Titan - S00E15')
    # is not a show called Extras. it may only stand in for the show's name when
    # the file's own name doesn't name a different show
    stem = os.path.splitext(segs[-1])[0] if len(segs) > 1 else ""
    file_got = normalize_title(extract_title(stem)) if _NAME_BEFORE_EPISODE.match(stem) else ""
    file_names_other = bool(file_got) and not matches(segs[-1], file_got)
    saw_any = False
    for i, cand in enumerate(cands):
        got = normalize_title(extract_title(cand))
        if not got:
            continue
        saw_any = True
        is_parent_folder = 0 < i < len(cands) - 1
        if is_parent_folder and file_names_other and got in _LIBRARY_FOLDER_NAMES:
            continue
        if matches(cand, got):
            return True
    return not saw_any


_LEADING_NUMBER = re.compile(r"(?i)^[\s._\-(]*(?:s\d{1,3}[\s.]?e\d{1,3}|\d{1,2}x\d{2,3})(?!\d)")


def starts_with_number(name: Any) -> bool:
    """true for 'S05E01.mkv' or 'S05E01 - Step Mother.mkv': it says which
    episode it is and names no show at all (#3206)"""
    return bool(_LEADING_NUMBER.match(strip_group_tag(strip_site_tag(str(name or "")))))


# where one name ends and the next begins in 'Bell mère… (義母と義姉と遺産と…)'
_NAME_PARTS = re.compile(r"[()\[\]{}|/+~（）「」『』【】]|\s[-–—]\s")


def _telling(name: str) -> bool:
    """a name long enough that no other show has it by accident: 'Pilot' isn't"""
    letters = name.replace(" ", "")
    if letters.isascii():
        return len(letters) >= 12 and len(name.split()) >= 3
    return len(letters) >= 6


def names_episode(text: Any, episode_titles: Any) -> bool:
    """true when what stands before the number (or the year) in ``text`` is the
    episode's own title and not a show's: 'Step Mother, Step Sister, And...
    S05E01' (#3206). ``episode_titles`` are the names the episode goes by. a
    small spelling difference passes on a long one. with several names in a row
    each has to be the episode's, or one of them has to be telling."""
    wants = {w for w in (normalize_title(t) for t in episode_titles or []) if w}
    if not wants:
        return False
    t = strip_group_tag(strip_site_tag(str(text or "")))
    years = list(_YEAR_TOKEN.finditer(t))
    m = _SXXEXX.search(t) or _NXNN.search(t) or (years[-1] if years else None)
    said = t[:m.start()] if m else t

    def same(name: str) -> bool:
        if name in wants or name.replace(" ", "") in {w.replace(" ", "") for w in wants}:
            return True
        return len(name) >= 12 and any(sequence_ratio(name, w) >= 0.9 for w in wants)

    whole = normalize_title(said)
    if whole and same(whole):
        return True
    parts = [p for p in (normalize_title(x) for x in _NAME_PARTS.split(said)) if p]
    return bool(parts) and (all(same(p) for p in parts)
                            or any(p in wants and _telling(p) for p in parts))


# a fansub name: '[SubsPlease] One Piece - 1071 (1080p) [ABCD].mkv'
_FANSUB_NAME = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+(.+?)\s+-\s+\d{1,4}(?:v\d+)?(?:\s|\.|\(|\[|$)")


def _anime_title(cand: str):
    """the show's name in a fansub release (group tag first, absolute
    number after a dash), normalized, or None for any other name"""
    m = _FANSUB_NAME.match(cand)
    return normalize_title(m.group(1)) if m else None


def _absolute_tail(got: str) -> list:
    """the E-prefixed absolute number a scene-style anime name ends its title
    with ('one piece e1071'), as a one-item list, or []"""
    m = re.search(r"\b(e\d{1,4})$", got)
    return [m.group(1)] if m else []


def search_title(release_name: Any) -> str:
    """The title to PREFILL a metadata search with, from a raw release name.

    extract_title plus a trailing-punctuation trim, because a cut that lands right
    after a separator ("Silo S03E08 ..." -> "Silo", but "The.Bear.S03..." -> "The.Bear.")
    leaves a dot/dash the metadata search then treats as part of the name. Falls back
    to the raw name when nothing can be isolated, so the box is never empty.

    Shared by the Fresh Releases and Basic Search identify modals so the same release
    prefills the same way in both.
    """
    value = extract_title(release_name) or str(release_name or "")
    value = re.sub(r"[\s(\[{._-]+$", "", value).strip()
    return value or str(release_name or "")


__all__ = ["parse_release", "extract_title", "normalize_title", "title_region_year",
           "acceptable_titles", "titles_match", "has_absolute_episode", "search_title"]
