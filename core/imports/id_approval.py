"""keep a song AcoustID has no entry for without asking (#2963). opt-in.

AcoustID is filled by its users, so a new or a small release often isn't in it
and an import of one waits in Review until somebody presses Approve. with
``acoustid.approve_unknown`` on it is kept when the evidence is the one the
give back sends fingerprints on (core.giveback.confidence): the MusicBrainz
recording in the file's own tags is the library's, and the length is within
three seconds. a new song's recording is the one this import matched it to. a
tag the file brought along is a stranger's word, and alone it's never enough.

that is evidence about the metadata. only the length says anything about the
sound, and a cover or a live take can be as long as the song. so it is off
unless turned on, it only ever answers "AcoustID doesn't know this song" (never
a mismatch, an unclear answer or a lookup that failed), a file that ran longer
than it should is left for a person, and the file gets a status of its own
(``id_matched``): it doesn't count as verified, and the AcoustID scanner goes on
looking at it.
"""

from __future__ import annotations

from contextlib import closing
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("imports.id_approval")

SETTING = "acoustid.approve_unknown"


def enabled(config: Any = None) -> bool:
    try:
        if config is None:
            from core.settings import config_manager as config
        return config.get(SETTING, False) is True
    except Exception:  # noqa: BLE001 - no settings: off, like the default
        return False


def _expected_ms(context: Dict[str, Any]) -> Optional[float]:
    """the length the source gave for the song that was asked for. never the
    library's: for a new song that one comes from this very file"""
    from core.imports.context import get_import_track_info
    try:
        value = float((get_import_track_info(context) or {}).get("duration_ms") or 0)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _known_recording(context: Dict[str, Any]) -> str:
    """the recording this song is supposed to be: the library's when it has
    one, else the one this import matched it to. never read from the file"""
    from core.imports.side_effects import _recording_identity
    from core.library2.autolink import context_track_id
    from database.music_database import get_database
    try:
        track_id = context_track_id(context)
        if track_id:
            with closing(get_database()._get_connection()) as conn:
                row = conn.execute("SELECT musicbrainz_id FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()
            if row and row[0]:
                return str(row[0])
        return _recording_identity(context)[0] or ""
    except Exception as e:  # noqa: BLE001 - can't tell: the file waits in Review
        logger.debug("the song's recording couldn't be read: %s", e)
        return ""


def judge_unknown(context: Dict[str, Any], path: str) -> Dict[str, Any]:
    """``{ok, reason}`` for a finished, tagged file AcoustID doesn't know, with
    the ``recording`` and the ``gap`` in seconds when it's ok"""
    from core.giveback import confidence
    from core.library.file_tags import read_embedded_tags

    if context.get("_acoustid_result") != "skip" or context.get("_acoustid_unknown") is not True:
        return {"ok": False, "reason": "AcoustID has an entry, or never answered"}
    if context.get("_ran_longer_than_tolerance") is True:
        return {"ok": False, "reason": "the file runs longer than the song"}
    if context.get("_ran_shorter_than_tolerance") is True:
        return {"ok": False, "reason": "the file is shorter than the song"}
    read = read_embedded_tags(path)
    if not read.get("available"):
        return {"ok": False, "reason": "the file's tags couldn't be read"}
    tags = read.get("tags") or {}
    seconds, expected = read.get("duration") or None, _expected_ms(context)
    recording = _known_recording(context)
    verdict = confidence.judge(
        {"mbid": recording, "acoustid_status": "skip", "duration": expected}, tags, seconds)
    if not verdict.ok:
        return {"ok": False, "reason": verdict.reason}
    return {"ok": True, "reason": "", "recording": recording, "gap": abs(seconds - expected / 1000.0)}


def approve_unknown(context: Dict[str, Any], path: Any) -> bool:
    """may this import skip Review? says why in the log and in the context,
    which is what the file's Info tab shows"""
    if not path or not enabled():
        return False
    verdict = judge_unknown(context, str(path))
    if not verdict["ok"]:
        logger.debug("not approved by its id (%s): %s", verdict["reason"], path)
        return False
    message = ("AcoustID has no entry for this song. Approved because the MusicBrainz recording in its "
               f"tags ({verdict['recording']}) is the song's, and the length is {verdict['gap']:.1f} seconds off.")
    context["_acoustid_message"] = message
    logger.info("[AcoustID] %s: %s", message, path)
    return True
