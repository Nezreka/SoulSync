"""which audio track and which subtitle a video starts with.

the players each took the file's first track, so a film with an italian dub
in front of the english one started in italian. the choice is made here, once,
and every player follows it: the web, the app and the roku get the same
answer from /api/player/tracks and /api/player/playable (``pick``).

in this order:
  1. what this profile picked by hand before, for this film or this show
  2. the profile's languages (Settings: audio_language, subtitle_language,
     subtitles)
  3. what the file says is its default

a language is matched the way the rest of soulsync does it
(core/video/subtitles/languages): "eng", "en" and "en-US" are english.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Sequence

from core.video.subtitles.languages import NAME_TO_CODE, to_code
from utils.logging_config import get_logger

logger = get_logger("player.track_choice")

TABLE = "player_track_picks"
FILE = "file"            # audio_language: whatever the file starts with
SUBTITLE_MODES = ("auto", "always", "off")

#: what the settings offer, by name. any other code still works
LANGUAGES = ("en", "es", "fr", "de", "it", "pt", "nl", "sv", "no", "da", "fi", "is", "pl", "cs", "sk", "hu",
             "ro", "bg", "el", "tr", "ru", "uk", "sr", "hr", "sl", "et", "lv", "lt", "ar", "he", "fa", "hi",
             "ta", "te", "ml", "bn", "ur", "th", "vi", "id", "ms", "tl", "zh", "ja", "ko", "ca", "eu", "gl")

# a track that isn't the film: somebody talking over it, or describing it
_NOT_THE_FILM = re.compile(r"comment|descri(?:pt|bed)|visually|\bAD\b|isolated|karaoke|kommentar|audiodescr", re.I)

_NAMES = {code: name.title() for name, code in reversed(list(NAME_TO_CODE.items())) if name.isascii()}
_NAMES.update({"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
               "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "fi": "Finnish", "hu": "Hungarian",
               "sv": "Swedish", "no": "Norwegian", "da": "Danish", "fa": "Persian", "tl": "Filipino"})


def base(code: Any) -> Optional[str]:
    """'eng', 'en-US' and 'English' as 'en'; None for no language at all"""
    found = to_code(code)
    if not found:
        return None
    found = found.split("-")[0]
    return "no" if found in ("nb", "nn") else found


def same(a: Any, b: Any) -> bool:
    x, y = base(a), base(b)
    return bool(x) and x == y


def name(code: Any) -> str:
    c = base(code)
    return _NAMES.get(c, str(code or "").upper()) if c else ""


def offered() -> List[Dict[str, str]]:
    """the languages a settings page lists, in order of their names"""
    return sorted(({"code": c, "name": name(c)} for c in LANGUAGES), key=lambda x: x["name"])


def yours_first(languages: Any, language: Any) -> Any:
    """a file's 'it,en' as 'en,it' for someone who hears it in english"""
    codes = [x.strip() for x in str(languages or "").split(",") if x.strip()]
    mine = next((x for x in codes if same(x, language)), None)
    return ",".join([mine, *(x for x in codes if x != mine)]) if mine else languages


def server_language(video_db: Any = None) -> str:
    """what a profile that never chose gets: english, unless this server
    downloads its films in another language, which says who lives here"""
    try:
        if video_db is None:
            from api.video import get_video_db
            video_db = get_video_db()
        from core.video import organization, quality_profile
        wanted = quality_profile.load(video_db)
        if wanted.get("audio_language_mode") in ("prefer", "require") and wanted.get("audio_languages"):
            return base(wanted["audio_languages"][0]) or "en"
        from core.video.subtitles.helpers import parse_langs
        return base(parse_langs(organization.load(video_db).get("subtitle_langs"))[0]) or "en"
    except Exception:  # noqa: BLE001 - no video side here: english
        logger.debug("no server language", exc_info=True)
        return "en"


def settled(prefs: Dict[str, Any]) -> Dict[str, Any]:
    """a profile's settings with the languages it never chose filled in: the
    server's for what's spoken, and that same one for what's read"""
    out = dict(prefs)
    if not out.get("audio_language"):
        out["audio_language"] = server_language()
    if not out.get("subtitle_language"):
        spoken = out["audio_language"]
        out["subtitle_language"] = server_language() if spoken == FILE else spoken
    return out


# ── the choice ───────────────────────────────────────────────────────────

def _is_the_film(track: Dict[str, Any]) -> bool:
    return not _NOT_THE_FILM.search(str(track.get("title") or ""))


def pick_audio(tracks: Sequence[Dict[str, Any]], language: str, kept: Optional[Dict[str, Any]] = None) -> int:
    """the number of the audio track to start with (0 for a file without any)"""
    if not tracks:
        return 0
    if kept and kept.get("audio"):
        mine = [t for t in tracks if same(t.get("language"), kept["audio"])]
        named = [t for t in mine if (t.get("title") or "") == (kept.get("audio_title") or "")]
        if named or mine:
            return int((named or mine)[0]["index"])
    film = [t for t in tracks if _is_the_film(t)] or list(tracks)
    first = next((t for t in film if t.get("default")), film[0])
    if language == FILE:
        return int(first["index"])
    mine = [t for t in film if same(t.get("language"), language)]
    if not mine or same(first.get("language"), language):
        return int(first["index"])
    return int(next((t for t in mine if t.get("default")), mine[0])["index"])


def _best(subs: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """words over pictures (a picture has to be drawn into the film), a
    person's over a machine's, plain over the one for the hard of hearing"""
    full = [s for s in subs if not s.get("forced") and _is_the_film(s)]
    return min(full, key=lambda s: (s.get("kind") != "text", bool(s.get("ai")), bool(s.get("sdh"))), default=None)


def pick_subtitle(subs: Sequence[Dict[str, Any]], heard: Any, language: str, mode: str,
                  kept: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """the id of the subtitle to start with, or None. ``heard``: the
    language of the audio that was picked"""
    usable = [s for s in subs if s.get("kind") != "unknown"]
    said = (kept or {}).get("subtitle")
    if said == "off":
        return None
    if said:
        mine = [s for s in usable if same(s.get("language"), said)]
        if kept.get("subtitle_forced"):
            mine = [s for s in mine if s.get("forced")] or mine
        found = (_best(mine) if not kept.get("subtitle_forced") else None) or (mine[0] if mine else None)
        if found:
            return found["id"]
    if mode == "off":
        return None
    foreign = bool(base(heard)) and not same(heard, language)
    if mode == "always" or foreign:
        found = _best([s for s in usable if same(s.get("language"), language)])
        if found:
            return found["id"]
    # signs and the lines nobody is meant to understand without them, in a
    # language the viewer reads
    own = [s for s in usable if s.get("forced") and (
        same(s.get("language"), language) or (not base(s.get("language")) and not foreign))]
    return own[0]["id"] if own else None


def choose(found: Dict[str, Any], prefs: Dict[str, Any], kept: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """{audio, subtitle, burn ...} for a file's tracks. ``burn``: the subtitle's
    number in the file when it's a picture the converter has to draw in"""
    audio, subs = found.get("audio") or [], found.get("subtitles") or []
    at = pick_audio(audio, prefs.get("audio_language") or "en", kept)
    heard = next((t.get("language") for t in audio if t.get("index") == at), None)
    sub = pick_subtitle(subs, heard, prefs.get("subtitle_language") or "en", prefs.get("subtitles") or "auto", kept)
    row = next((s for s in subs if s["id"] == sub), None)
    burn = int(sub[1:]) if row and row.get("kind") == "image" and not row.get("external") else None
    return {"audio": at, "subtitle": sub, "burn": burn,
            "audio_language": base(heard), "subtitle_language": base((row or {}).get("language")),
            # somebody said so for this film or show (off counts), not the settings
            "by_hand": bool((kept or {}).get("subtitle")),
            "audio_by_hand": bool((kept or {}).get("audio")),
            "forced": bool((row or {}).get("forced")),
            # what a device that asks nobody plays first
            "file_audio": pick_audio(audio, FILE), "audio_count": len(audio)}


# ── what was picked by hand ──────────────────────────────────────────────

_ready: set = set()


def _ensure(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                profile_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                audio TEXT,
                audio_title TEXT,
                subtitle TEXT,
                subtitle_forced INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL,
                PRIMARY KEY (profile_id, title)
            )""")
        conn.commit()
    _ready.add(key)


def title_of(item_type: str, item_id: Any, source: Any) -> str:
    """what a pick is kept for: the whole show for an episode, in every
    library it's in, else the item"""
    return (getattr(source, "private", None) or {}).get("track_title") or f"{item_type}:{item_id}"


def kept_for(db: Any, profile_id: Any, title: str) -> Optional[Dict[str, Any]]:
    if not profile_id:
        return None
    _ensure(db)
    with db._get_connection() as conn:
        r = conn.execute(f"SELECT audio, audio_title, subtitle, subtitle_forced FROM {TABLE} "
                         "WHERE profile_id = ? AND title = ?", (int(profile_id), title)).fetchone()
    return {"audio": r[0], "audio_title": r[1], "subtitle": r[2], "subtitle_forced": bool(r[3])} if r else None


def keep(db: Any, profile_id: int, title: str, found: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    """remember a hand's pick: ``audio`` a track's number, ``subtitle`` an id
    or None for off. a track without a language can't be found again in the
    next episode, so it isn't kept"""
    now = kept_for(db, profile_id, title) or {}
    if "audio" in changes:
        t = next((t for t in found.get("audio") or [] if t.get("index") == changes["audio"]), None)
        if t is None:
            raise ValueError("There's no such audio track.")
        now["audio"], now["audio_title"] = base(t.get("language")), t.get("title") or None
    if "subtitle" in changes:
        if changes["subtitle"] is None:
            now["subtitle"], now["subtitle_forced"] = "off", False
        else:
            s = next((s for s in found.get("subtitles") or [] if s["id"] == changes["subtitle"]), None)
            if s is None:
                raise ValueError("There's no such subtitle.")
            now["subtitle"], now["subtitle_forced"] = base(s.get("language")), bool(s.get("forced"))
    _ensure(db)
    with db._get_connection() as conn:
        conn.execute(
            f"INSERT INTO {TABLE} (profile_id, title, audio, audio_title, subtitle, subtitle_forced, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(profile_id, title) DO UPDATE SET audio = excluded.audio, "
            "audio_title = excluded.audio_title, subtitle = excluded.subtitle, "
            "subtitle_forced = excluded.subtitle_forced, updated_at = excluded.updated_at",
            (int(profile_id), title, now.get("audio"), now.get("audio_title"), now.get("subtitle"),
             int(bool(now.get("subtitle_forced"))), time.time()))
        conn.commit()
    return now
