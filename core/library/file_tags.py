"""Read embedded tags from an audio file for the Audit Trail UI.

The Audit Trail modal on the Library History view needs to show
exactly what tags are currently embedded in a downloaded file —
title/artist/album metadata, MusicBrainz/Spotify/Tidal IDs,
ReplayGain values, ISRC, cover-art presence, lyrics, and anything
else SoulSync or its background enrichment workers wrote.

The file is the single source of truth. A persisted snapshot at
post-process time would drift the moment a background worker
(audiodb, lastfm, genius, deezer enrichment, lyrics fetch) writes
more tags, or if the user manually re-tags. So the audit endpoint
reads the file live on demand.

This module is the pure mutagen wrapper. Returns a canonical
JSON-serializable dict; never raises (failure modes degrade to an
``{'available': False, 'reason': '...'}`` shape so the caller can
surface a useful error to the user).

Frontend renders the canonical shape directly — no per-source
mapping at the API layer.
"""

from __future__ import annotations

import os
from typing import Any, Dict

from core.metadata.common import get_mutagen_symbols
from utils.logging_config import get_logger


logger = get_logger("library.file_tags")


# ID3 frame names that carry textual values we want to surface
# under the "core" tag group. mutagen exposes ID3 frames keyed by
# their 4-letter codes, so map those codes to friendly labels.
_ID3_TEXT_FRAMES = {
    "TIT2": "title",
    "TPE1": "artist",
    "TPE2": "album_artist",
    "TALB": "album",
    "TDRC": "date",
    "TSRC": "isrc",
    "TCON": "genre",
    "TRCK": "tracknumber",
    "TPOS": "discnumber",
    "TBPM": "bpm",
    "TMOO": "mood",
    "TCOP": "copyright",
    "TPUB": "publisher",
    "TLAN": "language",
    # the credits and classical fields, in their standard frames (tagging
    # phase 2 moved them out of TXXX:COMPOSER and friends; the labels are the
    # ones the TXXX walk gave them, so callers read the same keys)
    "TCOM": "composer",
    "TIT1": "grouping",
    "TKEY": "key",
    "TPE3": "conductor",
    "TPE4": "remixer",
    "TEXT": "lyricist",
    "MVNM": "movement",
    "TCMP": "compilation",
    "TSOP": "artistsort",
    "TSO2": "albumartistsort",
    # tagging phase 3: release & original frames
    "TMED": "media",
    "TDOR": "originaldate",
    "TSST": "discsubtitle",
    "TOAL": "originalalbum",
}

# the inspector labels the shared writer places natively (musicbrainz_tags)
_NATIVE_EDIT_FIELDS = {
    "composer": "COMPOSER", "grouping": "GROUPING", "key": "KEY", "conductor": "CONDUCTOR",
    "remixer": "REMIXER", "lyricist": "LYRICIST", "language": "LANGUAGE", "work": "WORK",
    "movement": "MOVEMENT", "compilation": "COMPILATION", "album_artists": "ALBUM_ARTISTS",
    "artistsort": "ARTISTSORT", "albumartistsort": "ALBUMARTISTSORT",
    "producer": "PRODUCER", "engineer": "ENGINEER", "mixer": "MIXER", "arranger": "ARRANGER",
    "performer": "PERFORMER", "explicit": "EXPLICIT", "mood": "MOOD",
    "discsubtitle": "DISCSUBTITLE", "originalalbum": "ORIGINALALBUM",
    "originaldate": "ORIGINALDATE", "originalyear": "ORIGINALYEAR", "media": "MEDIA",
    "catalognumber": "CATALOGNUMBER", "barcode": "BARCODE", "releasecountry": "RELEASECOUNTRY",
    "releasestatus": "RELEASESTATUS", "releasetype": "RELEASETYPE", "script": "SCRIPT",
    "asin": "ASIN", "acoustid_id": "ACOUSTID_ID",
    "musicbrainz_work_id": "MUSICBRAINZ_WORKID", "musicbrainz_workid": "MUSICBRAINZ_WORKID",
    "musicbrainz_labelid": "MUSICBRAINZ_LABELID", "synced_lyrics": "SYNCED_LYRICS",
}

# a few keys mean the same field under two spellings: one label for both,
# the one the old custom-tag walk produced
_LABEL_ALIASES = {
    "initialkey": "key",
    "movementname": "movement",
    "albumartists": "album_artists",
    "itunesadvisory": "explicit",
    "syncedlyrics": "synced_lyrics",
    "musicbrainz album id": "musicbrainz_albumid",
    "musicbrainz artist id": "musicbrainz_artistid",
    "musicbrainz album artist id": "musicbrainz_albumartistid",
    "musicbrainz release group id": "musicbrainz_releasegroupid",
    "musicbrainz release track id": "musicbrainz_releasetrackid",
    "musicbrainz track id": "musicbrainz_trackid",
    "musicbrainz work id": "musicbrainz_work_id",
    "musicbrainz label id": "musicbrainz_labelid",
    "musicbrainz album type": "releasetype",
    "musicbrainz album status": "releasestatus",
    "musicbrainz album release country": "releasecountry",
    "acoustid id": "acoustid_id",
}

_TIPL_ROLE_LABELS = {
    "producer": "producer",
    "engineer": "engineer",
    "mix": "mixer",
    "arranger": "arranger",
}


# TXXX-style ID3 frames carry user-defined keys via their `desc`
# attribute. We pick known descriptions out of those.
_KNOWN_TXXX_DESCS = {
    "MusicBrainz Album Id": "musicbrainz_albumid",
    "MusicBrainz Album Comment": "musicbrainz_albumcomment",
    "MusicBrainz Artist Id": "musicbrainz_artistid",
    "MusicBrainz Album Artist Id": "musicbrainz_albumartistid",
    "MusicBrainz Release Group Id": "musicbrainz_releasegroupid",
    "MusicBrainz Release Track Id": "musicbrainz_releasetrackid",
    "MusicBrainz Track Id": "musicbrainz_trackid",
    "MusicBrainz Work Id": "musicbrainz_work_id",
    "MusicBrainz Label Id": "musicbrainz_labelid",
    "MusicBrainz Album Type": "releasetype",
    "MusicBrainz Album Status": "releasestatus",
    "MusicBrainz Album Release Country": "releasecountry",
    "Acoustid Id": "acoustid_id",
    "ITUNESADVISORY": "explicit",
    "originalyear": "originalyear",
    "Spotify Track Id": "spotify_track_id",
    "Spotify Artist Id": "spotify_artist_id",
    "Spotify Album Id": "spotify_album_id",
    "Tidal Track Id": "tidal_track_id",
    "Tidal Artist Id": "tidal_artist_id",
    "Tidal Album Id": "tidal_album_id",
    "Deezer Track Id": "deezer_track_id",
    "Deezer Artist Id": "deezer_artist_id",
    "Deezer Album Id": "deezer_album_id",
    "JioSaavn Track Id": "jiosaavn_track_id",
    "JioSaavn Artist Id": "jiosaavn_artist_id",
    "JioSaavn Album Id": "jiosaavn_album_id",
    "AudioDB Track Id": "audiodb_track_id",
    "AudioDB Artist Id": "audiodb_artist_id",
    "AudioDB Album Id": "audiodb_album_id",
    "iTunes Track Id": "itunes_track_id",
    "iTunes Artist Id": "itunes_artist_id",
    "iTunes Album Id": "itunes_album_id",
    "Genius Track Id": "genius_track_id",
    "Genius Url": "genius_url",
    "LastFm Url": "lastfm_url",
    "ASIN": "asin",
    "BARCODE": "barcode",
    "CATALOGNUMBER": "catalognumber",
    "ISRC": "isrc",
    "ORIGINALDATE": "originaldate",
    "RELEASECOUNTRY": "releasecountry",
    "RELEASESTATUS": "releasestatus",
    "RELEASETYPE": "releasetype",
    "SCRIPT": "script",
    "MEDIA": "media",
    "TOTALDISCS": "totaldiscs",
    "TOTALTRACKS": "tracktotal",
    "STYLE": "style",
    "QUALITY": "quality",
    "Artists": "artists",
    "replaygain_track_gain": "replaygain_track_gain",
    "replaygain_track_peak": "replaygain_track_peak",
    "replaygain_album_gain": "replaygain_album_gain",
    "replaygain_album_peak": "replaygain_album_peak",
}


# Vorbis (FLAC/OGG/OPUS) tag keys map 1:1 with our friendly names —
# Vorbis is the most permissive container, every key is just a
# string. mutagen surfaces them as lowercase by convention.
# This passlist filters out the noise (encoder, comment, ...) and
# whitelists everything we want to show.
_VORBIS_ALLOWED_KEYS = frozenset({
    "title", "artist", "albumartist", "album_artist", "album",
    "date", "year", "genre", "tracknumber", "discnumber",
    "tracktotal", "totaltracks", "totaldiscs", "bpm", "mood",
    # "label" is where the writers put the record label on vorbis (tagfields):
    # it wasn't listed, so the tag view never showed it on flac, ogg or opus
    "copyright", "publisher", "label", "language", "style", "quality",
    "isrc", "barcode", "catalognumber", "asin", "script",
    "media", "originaldate", "releasecountry", "releasestatus",
    "releasetype", "artists", "composer", "performer",
    "musicbrainz_albumid", "musicbrainz_albumcomment", "musicbrainz_artistid",
    "musicbrainz_albumartistid", "musicbrainz_releasegroupid",
    "musicbrainz_releasetrackid", "musicbrainz_trackid",
    "spotify_track_id", "spotify_artist_id", "spotify_album_id",
    "tidal_track_id", "tidal_artist_id", "tidal_album_id",
    "deezer_track_id", "deezer_artist_id", "deezer_album_id",
    "jiosaavn_track_id", "jiosaavn_artist_id", "jiosaavn_album_id",
    "audiodb_track_id", "audiodb_artist_id", "audiodb_album_id",
    "itunes_track_id", "itunes_artist_id", "itunes_album_id",
    "genius_track_id", "genius_url", "lastfm_url",
    "replaygain_track_gain", "replaygain_track_peak",
    "replaygain_album_gain", "replaygain_album_peak",
    "lyrics", "unsyncedlyrics", "syncedlyrics",
    "grouping", "conductor", "remixer", "lyricist", "initialkey", "key",
    "movementname", "movement", "work", "albumartists", "album_artists",
    "compilation", "artistsort", "albumartistsort",
    "discsubtitle", "originalalbum", "originalyear",
    "producer", "engineer", "mixer", "arranger",
    "itunesadvisory", "acoustid_id", "musicbrainz_workid", "musicbrainz_labelid",
})


def read_embedded_tags(file_path: str) -> Dict[str, Any]:
    """Read embedded tags from an audio file via mutagen.

    Returns a dict with one of two shapes:

    - ``{"available": True, "format": "...", "bitrate": ..., "tags": {...}, "has_picture": bool}``
      on success. ``tags`` is a flat dict of lowercase friendly key →
      string value (lists joined with ', '). Long fields like
      ``lyrics`` are returned in full — caller decides how to display.

    - ``{"available": False, "reason": "..."}`` when the file doesn't
      exist, isn't readable, or mutagen can't recognise the format.

    Never raises. Caller surfaces ``reason`` to the user verbatim.
    """
    if not file_path or not isinstance(file_path, str):
        return {"available": False, "reason": "No file path on this row."}

    if not os.path.exists(file_path):
        return {
            "available": False,
            "reason": f"File no longer exists at: {file_path}",
        }

    symbols = get_mutagen_symbols()
    if symbols is None:
        return {"available": False, "reason": "Mutagen is unavailable."}

    try:
        audio = symbols.File(file_path)
    except Exception as exc:
        logger.debug("Mutagen open failed for %s: %s", file_path, exc)
        return {
            "available": False,
            "reason": f"Could not open file: {exc}",
        }

    if audio is None:
        return {
            "available": False,
            "reason": "File format not recognised by mutagen.",
        }

    fmt = type(audio).__name__
    bitrate = 0
    duration = 0.0
    try:
        if getattr(audio, "info", None) is not None:
            bitrate = int(getattr(audio.info, "bitrate", 0) or 0)
            duration = float(getattr(audio.info, "length", 0) or 0)
    except Exception as exc:  # noqa: S110 — optional info, missing is fine
        logger.debug("audio info read failed: %s", exc)

    has_picture = _detect_picture(audio, symbols)
    tags = _extract_tags(audio, symbols)

    return {
        "available": True,
        "format": fmt,
        "bitrate": bitrate,
        "duration": duration,
        "has_picture": has_picture,
        "tags": tags,
    }


def _detect_picture(audio: Any, symbols: Any) -> bool:
    """True when the file has at least one embedded cover-art picture."""
    # FLAC / OGG-Vorbis expose pictures via `audio.pictures` list.
    pictures = getattr(audio, "pictures", None)
    if pictures:
        return True
    # ID3 stores pictures as APIC frames.
    tags = getattr(audio, "tags", None)
    if tags is None:
        return False
    try:
        if hasattr(tags, "getall"):
            apics = tags.getall("APIC")
            if apics:
                return True
        # MP4 covers under 'covr' key.
        if "covr" in tags and tags["covr"]:
            return True
        # Vorbis embedded base64 picture frame.
        if "metadata_block_picture" in tags:
            return True
    except Exception as exc:  # noqa: S110 — optional probe, missing is fine
        logger.debug("picture detect failed: %s", exc)
    return False


def _extract_tags(audio: Any, symbols: Any) -> Dict[str, str]:
    """Flatten the audio file's tag store to a {key: string} dict.

    Handles the three container families we ship: ID3 (MP3),
    Vorbis-like (FLAC/OGG/OPUS), and MP4. Everything else falls
    through to a generic key/value dump.
    """
    out: Dict[str, str] = {}
    tags = getattr(audio, "tags", None)
    if tags is None:
        return out

    # ID3 path.
    if isinstance(tags, symbols.ID3):
        for code, label in _ID3_TEXT_FRAMES.items():
            frame = tags.get(code)
            if frame is not None:
                val = _stringify(frame)
                if val:
                    out[label] = val
        # TXXX user-defined frames (most of our extra IDs / replay
        # gain / source IDs live here).
        try:
            for frame in tags.getall("TXXX"):
                desc = getattr(frame, "desc", "")
                if not desc:
                    continue
                # mutagen's TXXX comparison is case-sensitive; the
                # dict lookup matches the exact desc string.
                key = _KNOWN_TXXX_DESCS.get(desc) or desc.lower().replace(" ", "_")
                val = _stringify(frame)
                if val:
                    out[key] = val
        except Exception as exc:  # noqa: S110 — optional TXXX walk
            logger.debug("ID3 TXXX walk failed: %s", exc)
        # UFID: picard (and soulsync's own writer) keep the musicbrainz
        # RECORDING id in a UFID frame, not a TXXX one. without this an mp3
        # showed every musicbrainz id except the recording.
        try:
            for frame in tags.getall("UFID"):
                if getattr(frame, "owner", "") != "http://musicbrainz.org":
                    continue
                data = getattr(frame, "data", b"")
                val = (data.decode("ascii", "ignore") if isinstance(data, bytes)
                       else str(data or "")).strip()
                if val:
                    out.setdefault("musicbrainz_trackid", val)
        except Exception as exc:  # noqa: S110 — optional UFID walk
            logger.debug("ID3 UFID walk failed: %s", exc)
        # USLT (unsynchronised lyrics).
        try:
            for frame in tags.getall("USLT"):
                val = _stringify(frame)
                if val:
                    out.setdefault("lyrics", val)
        except Exception as exc:  # noqa: S110 — optional USLT walk
            logger.debug("ID3 USLT walk failed: %s", exc)
        # SYLT (synchronised lyrics, millisecond format=2 only).
        try:
            sylt_frames = [f for f in tags.getall("SYLT") if getattr(f, "format", None) == 2]
            if sylt_frames:
                from core.metadata.lyrics_tags import format_lrc
                pairs = getattr(sylt_frames[0], "text", None) or []
                if pairs:
                    out.setdefault("synced_lyrics", format_lrc([(str(t), int(ms)) for t, ms in pairs]))
        except Exception as exc:  # noqa: S110 — optional SYLT walk
            logger.debug("ID3 SYLT walk failed: %s", exc)
        # TIPL / IPLS (involved people: producer, engineer, mix, arranger).
        try:
            role_buckets: Dict[str, list] = {}
            for frame_id in ("TIPL", "IPLS"):
                for frame in tags.getall(frame_id):
                    for pair in getattr(frame, "people", None) or []:
                        if len(pair) < 2:
                            continue
                        label = _TIPL_ROLE_LABELS.get(str(pair[0]).casefold())
                        person = str(pair[1] or "").strip()
                        if label and person:
                            role_buckets.setdefault(label, []).append(person)
            for label, people in role_buckets.items():
                out.setdefault(label, ", ".join(people))
        except Exception as exc:  # noqa: S110 — optional TIPL walk
            logger.debug("ID3 TIPL walk failed: %s", exc)
        # TMCL (musician credits: performer:instrument).
        try:
            performers = []
            for frame in tags.getall("TMCL"):
                for pair in getattr(frame, "people", None) or []:
                    if len(pair) < 2:
                        continue
                    inst = str(pair[0] or "").strip()
                    person = str(pair[1] or "").strip()
                    if person:
                        performers.append(f"{person} ({inst})" if inst else person)
            if performers:
                out.setdefault("performer", ", ".join(performers))
        except Exception as exc:  # noqa: S110 — optional TMCL walk
            logger.debug("ID3 TMCL walk failed: %s", exc)
        return out

    # MP4 path.
    if isinstance(audio, symbols.MP4):
        _MP4_MAP = {
            "\xa9nam": "title",
            "\xa9ART": "artist",
            "aART": "album_artist",
            "\xa9alb": "album",
            "\xa9day": "date",
            "\xa9gen": "genre",
            "trkn": "tracknumber",
            "disk": "discnumber",
            "\xa9lyr": "lyrics",
            "tmpo": "bpm",
            "cprt": "copyright",
            "\xa9wrt": "composer",
            "\xa9grp": "grouping",
            "\xa9wrk": "work",
            "\xa9mvn": "movement",
            "cpil": "compilation",
            "rtng": "explicit",
            "soar": "artistsort",
            "soaa": "albumartistsort",
        }
        for key, label in _MP4_MAP.items():
            if key in tags:
                val = _stringify(tags[key])
                if val:
                    out[label] = val
        if "lyrics" in out:
            from core.metadata.lyrics_tags import is_synced_lrc
            if is_synced_lrc(out["lyrics"]):
                out.setdefault("synced_lyrics", out["lyrics"])
        # Freeform MP4 atoms — prefix ----:com.apple.iTunes:
        for k in tags.keys():
            if not isinstance(k, str) or not k.startswith("----"):
                continue
            label = k.split(":")[-1].lower()
            label = _LABEL_ALIASES.get(label, label)
            val = _stringify(tags[k])
            if val:
                out[label] = val
        return out

    # Vorbis-like (FLAC, OGG, OPUS): tags acts dict-like, values are
    # lists of strings.
    try:
        for raw_key in tags.keys():
            if not isinstance(raw_key, str):
                continue
            lower = raw_key.lower()
            if lower not in _VORBIS_ALLOWED_KEYS:
                # Pass through anything that looks like a known
                # source/ID-style key even if not in the allowed
                # set — covers `*_id`, `*_url` shapes we didn't
                # explicitly list.
                if not (lower.endswith("_id") or lower.endswith("_url") or lower.startswith("musicbrainz_")):
                    continue
            val = _stringify(tags[raw_key])
            if val:
                out[_LABEL_ALIASES.get(lower, lower)] = val
    except Exception as exc:  # noqa: S110 — optional vorbis walk
        logger.debug("Vorbis tag walk failed: %s", exc)
    return out


def _stringify(value: Any) -> str:
    """Coerce a mutagen tag value into a human-readable string.

    mutagen returns various shapes depending on the container —
    bare strings, lists of strings, frame objects with `.text` or
    `.data` attributes, MP4Cover objects, integer tuples (trkn,
    disk), etc. Best-effort flatten.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (bytes, bytearray)):
        # MP4 freeform atoms (----:com.apple.iTunes:ARTISTS and the rest) are
        # bytes. str() on them gave "b'Above & Beyond'", which the credit
        # splitter then cut into artists called "b'Above" and "Beyond'"
        return bytes(value).decode("utf-8", errors="replace").strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            if isinstance(item, tuple):
                # (track_num, total) shape from MP4 trkn / disk.
                if len(item) >= 1 and item[0]:
                    if len(item) >= 2 and item[1]:
                        parts.append(f"{item[0]}/{item[1]}")
                    else:
                        parts.append(str(item[0]))
                continue
            s = _stringify(item)
            if s:
                parts.append(s)
        return ", ".join(parts)
    # mutagen frame objects: prefer .text, then .data, then str().
    text = getattr(value, "text", None)
    if text is not None and text is not value:
        return _stringify(text)
    data = getattr(value, "data", None)
    if isinstance(data, (str, bytes)):
        try:
            return data.decode("utf-8", errors="replace").strip() if isinstance(data, bytes) else data.strip()
        except Exception:
            return ""
    try:
        return str(value).strip()
    except Exception:
        return ""


def write_embedded_tag(
    file_path: str,
    tag_key: str,
    value: str | None,
    *,
    override_lock: bool = False,
    track_id: int | None = None,
) -> Dict[str, Any]:
    """Write or delete a tag in an audio file via mutagen.

    Atomic save via save_audio_file verifies that audio integrity is maintained.
    Refuses to overwrite/delete a field locked via ``core.metadata.field_locks``
    unless ``override_lock=True``.
    """
    if not override_lock:
        from core.metadata.field_locks import is_field_locked
        if is_field_locked(file_path, tag_key, track_id=track_id):
            return {
                "success": False,
                "locked": True,
                "error": f"Field '{tag_key}' is locked.",
            }
    symbols = get_mutagen_symbols()
    if symbols is None:
        return {"success": False, "error": "Mutagen is unavailable."}

    if not os.path.exists(file_path):
        return {"success": False, "error": f"File no longer exists at: {file_path}"}

    try:
        audio = symbols.File(file_path)
    except Exception as exc:
        logger.debug("Mutagen open failed for %s: %s", file_path, exc)
        return {"success": False, "error": f"Could not open file: {exc}"}

    if audio is None:
        return {"success": False, "error": "File format not recognised by mutagen."}

    tags = getattr(audio, "tags", None)
    if tags is None:
        if hasattr(audio, "add_tags"):
            try:
                audio.add_tags()
                tags = audio.tags
            except Exception as exc:
                logger.debug("Mutagen add_tags failed for %s: %s", file_path, exc)

    friendly_to_id3 = {v: k for k, v in _ID3_TEXT_FRAMES.items()}
    txxx_friendly_to_desc = {v: k for k, v in _KNOWN_TXXX_DESCS.items()}

    mp4_friendly_to_key = {
        "title": "\xa9nam",
        "artist": "\xa9ART",
        "album_artist": "aART",
        "album": "\xa9alb",
        "date": "\xa9day",
        "genre": "\xa9gen",
        "tracknumber": "trkn",
        "discnumber": "disk",
        "lyrics": "\xa9lyr",
        "bpm": "tmpo",
        "copyright": "cprt",
    }

    from core.metadata.common import save_audio_file

    try:
        # the credits, classical and flag fields go through the shared writer
        # every other path uses: their standard frame, the old custom-tag copy
        # taken out, a false compilation removed (tagging phase 2). edits used
        # to write the old custom keys beside the standard ones
        native = _NATIVE_EDIT_FIELDS.get(tag_key)
        if native is not None and tags is not None:
            from core.metadata import musicbrainz_tags as MBT
            if value:
                MBT.write_tag(audio, native, value, symbols)
            else:
                MBT.remove_tag(audio, native, symbols)
        # ID3 (MP3)
        elif tags is not None and isinstance(tags, symbols.ID3):
            desc = txxx_friendly_to_desc.get(tag_key)
            if desc is None and tag_key not in friendly_to_id3 and tag_key != "lyrics":
                desc = tag_key.replace("_", " ").title()

            if tag_key == "lyrics":
                from mutagen.id3 import USLT
                to_remove = [k for k in audio.tags if k.startswith("USLT")]
                for k in to_remove:
                    del audio.tags[k]
                if value:
                    audio.tags.add(USLT(encoding=3, lang='eng', desc='', text=value))
            elif tag_key in friendly_to_id3:
                frame_code = friendly_to_id3[tag_key]
                # review 5 R5-H-2: the trimmed symbols namespace has no TMOO or
                # TLAN, so a mood or language edit deleted the frame, wrote
                # nothing and said success. take the class from mutagen.id3,
                # and never delete before a replacement exists
                frame_class = getattr(symbols, frame_code, None)
                if frame_class is None:
                    import mutagen.id3
                    frame_class = getattr(mutagen.id3, frame_code, None)
                if value and frame_class is None:
                    return {"success": False,
                            "error": f"Can't write {tag_key} to this file type."}
                audio.tags.delall(frame_code)
                if value:
                    audio.tags.add(frame_class(encoding=3, text=[value]))
            else:
                # review 5 R5-H-3: this was a substring match, so editing
                # 'work' also deleted 'MusicBrainz Work Id'. only the frames
                # the reader shows under this key go, and an existing frame's
                # own desc is kept so a picard desc keeps its case
                def _reader_key(frame_desc):
                    return (_KNOWN_TXXX_DESCS.get(frame_desc)
                            or frame_desc.lower().replace(" ", "_"))

                matches = [f for f in audio.tags.getall("TXXX")
                           if getattr(f, "desc", "")
                           and (f.desc.casefold() == desc.casefold()
                                or _reader_key(f.desc) == tag_key)]
                if matches and tag_key not in txxx_friendly_to_desc:
                    desc = matches[0].desc
                for frame in matches:
                    audio.tags.pop(frame.HashKey, None)
                if value:
                    audio.tags.add(symbols.TXXX(encoding=3, desc=desc, text=[value]))

        # MP4
        elif isinstance(audio, symbols.MP4):
            key = mp4_friendly_to_key.get(tag_key)
            if key is None:
                key = f"----:com.apple.iTunes:{tag_key.upper()}"
                if not value:
                    if key in audio:
                        del audio[key]
                else:
                    audio[key] = [symbols.MP4FreeForm(value.encode('utf-8'))]
            else:
                if not value:
                    if key in audio:
                        del audio[key]
                else:
                    if key in ("trkn", "disk"):
                        try:
                            parts = value.split('/')
                            if len(parts) >= 2:
                                val = [(int(parts[0]), int(parts[1]))]
                            else:
                                val = [(int(parts[0]), 0)]
                            audio[key] = val
                        except Exception:
                            audio[key] = [value]
                    else:
                        audio[key] = [value]

        # FLAC / OGG / OPUS (Vorbis-like)
        else:
            key = tag_key.upper()
            if not value:
                if key in audio:
                    del audio[key]
                if tag_key.lower() in audio:
                    del audio[tag_key.lower()]
            else:
                audio[key] = [value]

        success = save_audio_file(audio, symbols)
        if not success:
            return {"success": False, "error": "Atomic save failed (integrity check failed)."}
        return {"success": True}

    except Exception as exc:
        logger.error("Failed to write tag %s to %s: %s", tag_key, file_path, exc)
        return {"success": False, "error": f"Failed to write tag: {exc}"}


__all__ = ["read_embedded_tags", "write_embedded_tag"]
