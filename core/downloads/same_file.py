"""The same file from somebody else (#3210).

A popular file is shared by many people. Refused for a song, it was fetched again
from the next uploader, checked and refused again: 17 downloads for one song, six
of them byte for byte the same as one already turned down.

A refused upload is remembered with its size, and a candidate of that size is left
out of the same song's walk. Only when the file itself was the problem, its length
or what it sounds like, and only when it arrived whole: one that is damaged or cut
short says nothing about the others. What it was refused for is kept as well and
asked again every time, so another expected length, a wider tolerance or a looser
profile lets the copies back in.
"""

from __future__ import annotations

import os
import unicodedata
from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional

from core.downloads.failed_blocklist import service_for_username
from utils.logging_config import get_logger

logger = get_logger("downloads.same_file")

KEEP_DAYS = 90
#: two lengths a source or a tag gives for one file
SAME_LENGTH_MS = 1000
#: here the size only says how long a file is, the karaoke version's is the
#: same. what one sounds like counts for another of the same name only
SIZE_IS_LENGTH = frozenset({"mp3", "wav", "aif", "aiff", "wma", "dsf", "dff"})


class Refused(NamedTuple):
    filename: str
    size: int
    duration_ms: int
    reason: str


def _number(value: Any) -> int:
    try:
        return max(0, int(float(value or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def song_key(artist: Any, title: Any) -> tuple:
    """one song, as its own source spells it. sql's LOWER only knows a to z"""
    def plain(text: Any) -> str:
        return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())
    return plain(artist), plain(title)


def _name(path: Any) -> str:
    return str(path or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()


def _tolerance() -> str:
    from core.imports.file_integrity import resolve_duration_tolerance
    from core.settings import config_manager
    return str(resolve_duration_tolerance(config_manager.get("post_processing.duration_tolerance_seconds", 0)) or "auto")


def _profile(track_info: Any) -> Dict[str, Any]:
    from core.imports.pipeline import _resolve_context_quality_profile
    return _resolve_context_quality_profile({"track_info": track_info})


def _only_confirmed(profile: Mapping[str, Any]) -> bool:
    from core.settings import config_manager
    return bool(profile.get("acoustid_required", config_manager.get("acoustid.require_verified", False)))


def reason_of(context: Mapping[str, Any], trigger: str) -> str:
    """what the file was refused for, '' when another copy may be fine"""
    if trigger == "acoustid":
        return "sound"
    if trigger == "integrity":
        checks = context.get("_integrity_checks") or {}
        # a file that doesn't play, or a header that lies, is this copy's fault
        if "length_drift_s" not in checks or checks.get("length_check"):
            return ""
        return f"length|{round(checks['expected_length_s'] * 1000)}|{_tolerance()}"
    if trigger == "acoustid_unverified" and not context.get("_acoustid_not_asked"):
        from core.imports.pipeline import _resolve_context_quality_profile
        track = context.get("track_info")
        if _only_confirmed(_resolve_context_quality_profile(dict(context))):
            return "unconfirmed"
        return f"another length|{_number(track.get('duration_ms') if isinstance(track, dict) else 0)}"
    return ""


def _still_refused(reason: str, expected_ms: int, track_info: Any) -> bool:
    """would the import turn the file down for that today?"""
    kind, _, rest = reason.partition("|")
    if kind == "sound":
        return True
    if kind == "unconfirmed":
        return _only_confirmed(_profile(track_info))
    was, _, tolerance = rest.partition("|")
    if not expected_ms or abs(_number(was) - expected_ms) > SAME_LENGTH_MS:
        return False
    if kind == "length":
        return tolerance == _tolerance()
    return kind == "another length" and _profile(track_info).get("reject_unconfirmed_longer", True) is not False


def evidence(path: Any, upload: Mapping[str, Any], context: Mapping[str, Any], trigger: str) -> Dict[str, Any]:
    """what to keep with a refused upload, {} when it says nothing about its
    copies. ``upload``: the search result it came from. never raises"""
    try:
        size = _number(upload.get("size"))
        if not size or service_for_username(upload.get("username")) != "soulseek" or os.path.getsize(path) != size:
            return {}
        reason = reason_of(context, trigger)
        return {"size_bytes": size, "duration_ms": _number(upload.get("duration")), "reason": reason} if reason else {}
    except Exception as exc:  # noqa: BLE001 - only a note for the next pick
        logger.debug("nothing kept about a refused file's copies: %s", exc)
        return {}


class Copies:
    """the refused files of one song, asked about its next candidates"""

    def __init__(self, get_database: Any, track: Any, track_info: Any, candidates: Iterable[Any]):
        self._info, self._refused = track_info, {}  # type: Any, Dict[int, List[Refused]]
        try:
            def of(name: str, default: Any = "") -> Any:
                return track.get(name, default) if isinstance(track, dict) else getattr(track, name, default)
            by: Any = (of("artists") or [""])[0]
            self._expected_ms = _number(of("duration_ms", 0))
            sizes = {_number(getattr(c, "size", 0)) for c in candidates
                     if service_for_username(getattr(c, "username", "")) == "soulseek"} - {0}
            song = song_key(by.get("name") if isinstance(by, dict) else by, of("name"))
            for row in get_database().refused_uploads_of_size(sizes, KEEP_DAYS) if sizes and song[1] else ():
                if song_key(row["expected_artist"], row["expected_track"]) == song:
                    self._refused.setdefault(row["size_bytes"], []).append(Refused(
                        row["filename"], row["size_bytes"], _number(row["duration_ms"]), row["reason"]))
        except Exception as exc:  # noqa: BLE001 - not knowing is no reason to refuse
            logger.debug("refused copies not looked up: %s", exc)

    def refuse(self, candidate: Any) -> Optional[Refused]:
        """the refused file this candidate is another copy of"""
        try:
            size, name = _number(getattr(candidate, "size", 0)), getattr(candidate, "filename", "")
            if size not in self._refused or service_for_username(getattr(candidate, "username", "")) != "soulseek":
                return None
            length = _number(getattr(candidate, "duration", 0))
            for one in self._refused[size]:
                if length and one.duration_ms and abs(length - one.duration_ms) > SAME_LENGTH_MS:
                    continue
                if (not one.reason.startswith("length|") and _name(name) != _name(one.filename)
                        and _name(name).rpartition(".")[2] in SIZE_IS_LENGTH):
                    continue
                if _still_refused(one.reason, self._expected_ms, self._info):
                    return one
        except Exception as exc:  # noqa: BLE001 - not knowing is no reason to refuse
            logger.debug("refused copies not compared: %s", exc)
        return None


__all__ = ["KEEP_DAYS", "SAME_LENGTH_MS", "SIZE_IS_LENGTH", "Copies", "Refused", "evidence", "reason_of", "song_key"]
