"""where a field lives in each kind of audio file, written down once.

a tag has three addresses: an ID3 frame (MP3, AIFF), a Vorbis comment (FLAC,
Ogg Vorbis, Opus) and an MP4 atom (M4A). the download tagger, the library
re-tagger, the MusicBrainz writer and the enrichment writer each carried
their own copy of that mapping as a three-way ``if``, and the copies
drifted: Ogg files got no cover, an M4A's artist was written differently
from an MP3's, DATE was written to one frame and read from another.

this is the one copy. ``FIELDS`` is the table; ``write`` / ``read`` /
``remove`` are the only code that knows how a frame, a comment or an atom is
put together. a name that isn't in the table is a freeform tag of that name
(``TXXX:<NAME>``, ``<NAME>``, ``----:com.apple.iTunes:<NAME>``), which is
where every custom id has always gone.

addresses, as written in the table:
  ID3     ``TPE1``; ``TXXX:Artists`` (a TXXX frame with that description);
          ``UFID:<owner>``; ``USLT`` (lyrics)
  Vorbis  the comment key
  MP4     ``\\xa9nam`` (an atom); ``----:ARTISTS`` (a freeform atom under
          com.apple.iTunes)
"""

from __future__ import annotations

import unicodedata

from typing import Any, Dict, List, NamedTuple, Optional

MP4_FREEFORM = "----:com.apple.iTunes:"


class Field(NamedTuple):
    id3: str
    vorbis: str
    mp4: str
    kind: str = "text"          # text | int | flag | advisory | tipl | tmcl | sylt


FIELDS: Dict[str, Field] = {
    # what the release is
    "title": Field("TIT2", "title", "\xa9nam"),
    "artist": Field("TPE1", "artist", "\xa9ART"),
    "album_artist": Field("TPE2", "albumartist", "aART"),
    "album": Field("TALB", "album", "\xa9alb"),
    "date": Field("TDRC", "date", "\xa9day"),
    "originaldate": Field("TDOR", "originaldate", "----:ORIGINALDATE"),
    "originalyear": Field("TXXX:originalyear", "originalyear", "----:ORIGINALYEAR"),
    "originalalbum": Field("TOAL", "originalalbum", "----:ORIGINALALBUM"),
    "genre": Field("TCON", "genre", "\xa9gen"),
    "artists": Field("TXXX:Artists", "artists", "----:ARTISTS"),
    "album_artists": Field("TXXX:Album Artists", "albumartists", "----:ALBUMARTISTS"),
    "artistsort": Field("TSOP", "artistsort", "soar"),
    "albumartistsort": Field("TSO2", "albumartistsort", "soaa"),
    "compilation": Field("TCMP", "compilation", "cpil", "flag"),
    "copyright": Field("TCOP", "copyright", "cprt"),
    "label": Field("TPUB", "label", "----:LABEL"),
    "catalognumber": Field("TXXX:CATALOGNUMBER", "catalognumber", "----:CATALOGNUMBER"),
    "barcode": Field("TXXX:BARCODE", "barcode", "----:BARCODE"),
    "releasecountry": Field("TXXX:MusicBrainz Album Release Country", "releasecountry", "----:MusicBrainz Album Release Country"),
    "media": Field("TMED", "media", "----:MEDIA"),
    "releasestatus": Field("TXXX:MusicBrainz Album Status", "releasestatus", "----:MusicBrainz Album Status"),
    "releasetype": Field("TXXX:MusicBrainz Album Type", "releasetype", "----:MusicBrainz Album Type"),
    "discsubtitle": Field("TSST", "discsubtitle", "----:DISCSUBTITLE"),
    "script": Field("TXXX:SCRIPT", "script", "----:SCRIPT"),
    "asin": Field("TXXX:ASIN", "asin", "----:ASIN"),
    "isrc": Field("TSRC", "isrc", "----:ISRC"),
    "lyrics": Field("USLT", "lyrics", "\xa9lyr"),
    "synced_lyrics": Field("SYLT", "syncedlyrics", "\xa9lyr", "sylt"),
    "quality": Field("TXXX:QUALITY", "quality", "----:QUALITY"),
    # flags and mood
    "explicit": Field("TXXX:ITUNESADVISORY", "itunesadvisory", "rtng", "advisory"),
    "mood": Field("TMOO", "mood", "----:MOOD"),
    # what the recording is: facts about the performance and the stream that
    # no metadata source SoulSync asks will supply (core/metadata/tag_keep.py)
    "bpm": Field("TBPM", "bpm", "tmpo", "int"),
    "key": Field("TKEY", "initialkey", "----:initialkey"),
    "composer": Field("TCOM", "composer", "\xa9wrt"),
    "lyricist": Field("TEXT", "lyricist", "----:LYRICIST"),
    "conductor": Field("TPE3", "conductor", "----:CONDUCTOR"),
    "remixer": Field("TPE4", "remixer", "----:REMIXER"),
    "producer": Field("TIPL:producer", "producer", "----:PRODUCER", "tipl"),
    "engineer": Field("TIPL:engineer", "engineer", "----:ENGINEER", "tipl"),
    "mixer": Field("TIPL:mix", "mixer", "----:MIXER", "tipl"),
    "arranger": Field("TIPL:arranger", "arranger", "----:ARRANGER", "tipl"),
    "performer": Field("TMCL", "performer", "----:PERFORMER", "tmcl"),
    "grouping": Field("TIT1", "grouping", "\xa9grp"),
    "work": Field("TXXX:WORK", "work", "\xa9wrk"),
    "movement": Field("MVNM", "movementname", "\xa9mvn"),
    "language": Field("TLAN", "language", "----:LANGUAGE"),
    "encoder": Field("TSSE", "encoder", "\xa9too"),
    # AcoustID and MusicBrainz IDs (Picard mapping)
    "acoustid_id": Field("TXXX:Acoustid Id", "acoustid_id", "----:Acoustid Id"),
    "musicbrainz_recording_id": Field("UFID:http://musicbrainz.org", "musicbrainz_trackid", "----:MusicBrainz Track Id"),
    "musicbrainz_releasetrackid": Field("TXXX:MusicBrainz Release Track Id", "musicbrainz_releasetrackid", "----:MusicBrainz Release Track Id"),
    "musicbrainz_release_id": Field("TXXX:MusicBrainz Album Id", "musicbrainz_albumid", "----:MusicBrainz Album Id"),
    "musicbrainz_releasegroupid": Field("TXXX:MusicBrainz Release Group Id", "musicbrainz_releasegroupid", "----:MusicBrainz Release Group Id"),
    "musicbrainz_artist_id": Field("TXXX:MusicBrainz Artist Id", "musicbrainz_artistid", "----:MusicBrainz Artist Id"),
    "musicbrainz_albumartistid": Field("TXXX:MusicBrainz Album Artist Id", "musicbrainz_albumartistid", "----:MusicBrainz Album Artist Id"),
    "musicbrainz_workid": Field("TXXX:MusicBrainz Work Id", "musicbrainz_workid", "----:MusicBrainz Work Id"),
    "musicbrainz_labelid": Field("TXXX:MusicBrainz Label Id", "musicbrainz_labelid", "----:MusicBrainz Label Id"),
    # streaming source IDs
    "spotify_track_id": Field("TXXX:SPOTIFY_TRACK_ID", "spotify_track_id", "----:SPOTIFY_TRACK_ID"),
    "spotify_artist_id": Field("TXXX:SPOTIFY_ARTIST_ID", "spotify_artist_id", "----:SPOTIFY_ARTIST_ID"),
    "spotify_album_id": Field("TXXX:SPOTIFY_ALBUM_ID", "spotify_album_id", "----:SPOTIFY_ALBUM_ID"),
    "deezer_track_id": Field("TXXX:DEEZER_TRACK_ID", "deezer_track_id", "----:DEEZER_TRACK_ID"),
    "deezer_artist_id": Field("TXXX:DEEZER_ARTIST_ID", "deezer_artist_id", "----:DEEZER_ARTIST_ID"),
    "deezer_album_id": Field("TXXX:DEEZER_ALBUM_ID", "deezer_album_id", "----:DEEZER_ALBUM_ID"),
    "itunes_track_id": Field("TXXX:ITUNES_TRACK_ID", "itunes_track_id", "----:ITUNES_TRACK_ID"),
    "itunes_artist_id": Field("TXXX:ITUNES_ARTIST_ID", "itunes_artist_id", "----:ITUNES_ARTIST_ID"),
    "itunes_album_id": Field("TXXX:ITUNES_ALBUM_ID", "itunes_album_id", "----:ITUNES_ALBUM_ID"),
}


def freeform(name: str) -> Field:
    """a custom tag of this name, in every container"""
    return Field("TXXX:" + name, name, "----:" + name)


def field_for(name: str) -> Field:
    return FIELDS.get(name) or FIELDS.get(str(name).lower()) or freeform(name)


def container(audio: Any, symbols: Any) -> Optional[str]:
    """'id3', 'vorbis' or 'mp4': which address applies. None for a file with
    no tag container this code writes."""
    from core.metadata.common import is_vorbis_like
    if audio is None:
        return None
    if isinstance(getattr(audio, "tags", None), symbols.ID3):
        return "id3"
    if isinstance(audio, symbols.MP4):
        return "mp4"
    if is_vorbis_like(audio, symbols):
        return "vorbis"
    return None


def _values(value: Any) -> List[Any]:
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    return [
        unicodedata.normalize("NFC", v) if isinstance(v, str) else v
        for v in items
        if v is not None and v != ""
    ]


def _mp4_key(address: str) -> str:
    return MP4_FREEFORM + address[5:] if address.startswith("----:") else address


def _id3_frame(symbols: Any, frame_id: str):
    from mutagen import id3
    return getattr(symbols, frame_id, None) or getattr(id3, frame_id)


def _id3_user_text_keys(tags: Any, address: str) -> List[str]:
    """Find equivalent user-text frames, preferring the table's spelling."""
    keys = [key for key in tags.keys() if key.casefold() == address.casefold()]
    return sorted(keys, key=lambda key: key != address)


_FLAG_OFF = {"", "0", "false", "no", "none", "off"}

_ADVISORY_MAP = {
    "0": 0, "none": 0, "false": 0, "no": 0, "off": 0, "unrated": 0,
    "1": 1, "4": 1, "explicit": 1, "true": 1, "yes": 1, "on": 1,
    "2": 2, "clean": 2,
}


def _flag_off(value: Any) -> bool:
    """False, 0, "False", "0", "no"... (one value or the first of several)"""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None or value is False:
        return True
    return str(value).strip().lower() in _FLAG_OFF


def _advisory_code(value: Any) -> Optional[int]:
    """Normalize an explicit/advisory value to Picard's integer code:
    0 (none), 1 (explicit), 2 (clean). None when empty or unrecognised."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int) and value in (0, 1, 2, 4):
        return 1 if value == 4 else value
    text = str(value).strip().lower()
    if not text:
        return None
    return _ADVISORY_MAP.get(text)


def _format_performer(instrument: str, name: str) -> str:
    inst = str(instrument or "").strip()
    person = str(name or "").strip()
    if not person:
        return ""
    return f"{person} ({inst})" if inst else person


def _parse_performer_entry(item: Any) -> Optional[tuple]:
    """Return ``(instrument, name)`` for one performer entry.
    Accepts ``("guitar", "Slash")`` or ``"Slash (guitar)"`` or ``"Slash"``."""
    if isinstance(item, (list, tuple)) and len(item) == 2:
        inst = unicodedata.normalize("NFC", str(item[0] or "").strip())
        name = unicodedata.normalize("NFC", str(item[1] or "").strip())
        return (inst, name) if name else None
    text = unicodedata.normalize("NFC", str(item or "").strip())
    if not text:
        return None
    if text.endswith(")") and " (" in text:
        idx = text.rfind(" (")
        name = text[:idx].strip()
        inst = text[idx + 2:-1].strip()
        if name and inst:
            return (inst, name)
    return ("", text)


def _performer_pairs(value: Any) -> List[tuple]:
    """Normalize a performer value (dict, list of pairs, list of strings, or
    one string) into ``[(instrument, name), ...]``."""
    if value is None:
        return []
    pairs: List[tuple] = []
    if isinstance(value, dict):
        for inst, names in value.items():
            items = names if isinstance(names, (list, tuple)) else [names]
            for name in items:
                person = str(name or "").strip()
                if person:
                    pairs.append((str(inst or "").strip(), person))
        return pairs
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and all(isinstance(x, str) for x in value) and not value[0].endswith(")"):
            # Ambiguous 2-element list of strings (e.g. ["Slash (guitar)", "Axl (vocals)"]).
            # Treat a tuple of 2 strings as a single pair only when it's a tuple, not a list.
            if isinstance(value, tuple):
                parsed = _parse_performer_entry(value)
                return [parsed] if parsed else []
        for item in value:
            parsed = _parse_performer_entry(item)
            if parsed:
                pairs.append(parsed)
        return pairs
    parsed = _parse_performer_entry(value)
    return [parsed] if parsed else []


def write_at(audio: Any, symbols: Any, field: Field, value: Any) -> bool:
    """write ``value`` (one or several) at this field's address, replacing
    what is there. nothing is written for an empty value. False when the file
    has no container for it."""
    kind = container(audio, symbols)
    if kind is None:
        return False
    if field.kind == "flag" and _flag_off(value):
        # a flag set to false is no flag: this wrote "on" whatever it was
        # given, so False marked a file a compilation (tagging phase 2)
        return remove_at(audio, symbols, field)
    if field.kind == "advisory":
        code = _advisory_code(value)
        if code is None:
            return False
        if kind == "id3":
            address = field.id3
            keys = _id3_user_text_keys(audio.tags, address)
            desc = (keys[0] if keys else address)[5:]
            for key in keys:
                del audio.tags[key]
            audio.tags.add(symbols.TXXX(encoding=3, desc=desc, text=[str(code)]))
        elif kind == "mp4":
            audio[_mp4_key(field.mp4)] = [code]
        else:
            audio[field.vorbis] = [str(code)]
        return True
    if field.kind == "tmcl":
        pairs = _performer_pairs(value)
        if not pairs:
            return False
        if kind == "id3":
            frame_cls = _id3_frame(symbols, "TMCL")
            audio.tags.delall("TMCL")
            audio.tags.add(frame_cls(encoding=3, people=[[inst, name] for inst, name in pairs]))
        elif kind == "mp4":
            key = _mp4_key(field.mp4)
            formatted = [_format_performer(inst, name) for inst, name in pairs]
            audio[key] = [symbols.MP4FreeForm(s.encode("utf-8")) for s in formatted]
        else:
            audio[field.vorbis] = [_format_performer(inst, name) for inst, name in pairs]
        return True
    if field.kind == "sylt":
        values = _values(value)
        if not values:
            return False
        from core.metadata.lyrics_tags import format_lrc, parse_lrc
        raw_lrc = str(values[0])
        pairs = parse_lrc(raw_lrc)
        if not pairs:
            return False
        canonical_lrc = format_lrc(pairs)
        if kind == "id3":
            from mutagen.id3 import SYLT
            audio.tags.delall("SYLT")
            audio.tags.add(SYLT(encoding=3, lang="eng", format=2, type=1, desc="", text=pairs))
        elif kind == "mp4":
            audio[_mp4_key(field.mp4)] = [canonical_lrc]
        else:
            audio[field.vorbis] = [canonical_lrc]
        return True
    values = _values(value)
    if not values:
        return False
    if kind == "id3":
        address = field.id3
        if field.kind == "tipl" and address.startswith("TIPL:"):
            role = address[5:]
            frame_cls = _id3_frame(symbols, "TIPL")
            existing = []
            for frame_id in ("TIPL", "IPLS"):
                for frame in audio.tags.getall(frame_id):
                    for pair in getattr(frame, "people", None) or []:
                        if len(pair) >= 2 and str(pair[0]).casefold() != role.casefold():
                            existing.append([str(pair[0]), str(pair[1])])
            merged = existing + [[role, str(v)] for v in values]
            audio.tags.delall("TIPL")
            audio.tags.delall("IPLS")
            audio.tags.add(frame_cls(encoding=3, people=merged))
        elif address.startswith("TXXX:"):
            keys = _id3_user_text_keys(audio.tags, address)
            desc = (keys[0] if keys else address)[5:]
            for key in keys:
                del audio.tags[key]
            audio.tags.add(symbols.TXXX(encoding=3, desc=desc, text=[str(v) for v in values]))
        elif address.startswith("UFID:"):
            audio.tags.add(symbols.UFID(owner=address[5:], data=str(values[0]).encode("utf-8")))
        elif address == "USLT":
            from mutagen.id3 import USLT
            # a USLT is keyed by language and description: one added beside an
            # old 'XXX' frame stacked a second set of lyrics (review 5 R5-A-3)
            audio.tags.delall("USLT")
            audio.tags.add(USLT(encoding=3, lang="eng", desc="", text=str(values[0])))
        else:
            text = ["1"] if field.kind == "flag" else [str(v) for v in values]
            audio.tags.add(_id3_frame(symbols, address)(encoding=3, text=text))
    elif kind == "mp4":
        key = _mp4_key(field.mp4)
        if field.kind == "flag":
            audio[key] = True
        elif field.kind == "int":
            audio[key] = [int(round(float(values[0])))]
        elif key.startswith(MP4_FREEFORM):
            audio[key] = [symbols.MP4FreeForm(str(v).encode("utf-8")) for v in values]
        else:
            audio[key] = [str(v) for v in values]
    else:
        audio[field.vorbis] = ["1"] if field.kind == "flag" else [str(v) for v in values]
    return True


def read_at(audio: Any, symbols: Any, field: Field) -> List[str]:
    """every value at this field's address, as text. [] when there is none."""
    kind = container(audio, symbols)
    if kind is None:
        return []
    if kind == "id3":
        address = field.id3
        if field.kind == "tipl" and address.startswith("TIPL:"):
            role = address[5:].casefold()
            found: List[str] = []
            for frame_id in ("TIPL", "IPLS"):
                for frame in audio.tags.getall(frame_id):
                    for pair in getattr(frame, "people", None) or []:
                        if len(pair) >= 2 and str(pair[0]).casefold() == role and str(pair[1]):
                            found.append(str(pair[1]))
            return found
        if field.kind == "tmcl":
            found = []
            for frame in audio.tags.getall("TMCL"):
                for pair in getattr(frame, "people", None) or []:
                    if len(pair) >= 2:
                        formatted = _format_performer(pair[0], pair[1])
                        if formatted:
                            found.append(formatted)
            return found
        if field.kind == "sylt":
            from core.metadata.lyrics_tags import format_lrc
            sylt_frames = [f for f in audio.tags.getall("SYLT") if getattr(f, "format", None) == 2]
            if not sylt_frames:
                return []
            pairs = getattr(sylt_frames[0], "text", None) or []
            return [format_lrc([(str(t), int(ms)) for t, ms in pairs])] if pairs else []
        if address.startswith("TXXX:"):
            keys = _id3_user_text_keys(audio.tags, address)
            raw_id3 = [str(t) for t in (audio.tags[keys[0]].text or [])] if keys else []
            if field.kind == "advisory":
                out = []
                for v in raw_id3:
                    code = _advisory_code(v)
                    if code is not None:
                        out.append(str(code))
                return out
            return raw_id3
        if address.startswith("UFID:"):
            frames = [f for f in audio.tags.getall("UFID") if f.owner == address[5:]]
            return [f.data.decode("utf-8", "replace") if isinstance(f.data, bytes) else str(f.data) for f in frames]
        if address == "USLT":
            return [str(f.text) for f in audio.tags.getall("USLT")][:1]
        return [str(t) for f in audio.tags.getall(address) for t in (f.text or [])]
    raw = audio.get(_mp4_key(field.mp4)) if kind == "mp4" else audio.get(field.vorbis)
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    if field.kind == "advisory":
        out = []
        for v in raw:
            code = _advisory_code(v.decode("utf-8", "replace") if isinstance(v, bytes) else v)
            if code is not None:
                out.append(str(code))
        return out
    if field.kind == "sylt" and kind == "mp4":
        from core.metadata.lyrics_tags import is_synced_lrc
        out = [v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in raw]
        return [t for t in out if is_synced_lrc(t)]
    return [v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in raw]


def remove_at(audio: Any, symbols: Any, field: Field) -> bool:
    kind = container(audio, symbols)
    if kind is None:
        return False
    if kind == "id3":
        address = field.id3
        if field.kind == "tipl" and address.startswith("TIPL:"):
            role = address[5:].casefold()
            remaining = []
            removed = False
            for frame_id in ("TIPL", "IPLS"):
                for frame in audio.tags.getall(frame_id):
                    for pair in getattr(frame, "people", None) or []:
                        if len(pair) >= 2 and str(pair[0]).casefold() == role:
                            removed = True
                        elif len(pair) >= 2:
                            remaining.append([str(pair[0]), str(pair[1])])
            if removed:
                audio.tags.delall("TIPL")
                audio.tags.delall("IPLS")
                if remaining:
                    frame_cls = _id3_frame(symbols, "TIPL")
                    audio.tags.add(frame_cls(encoding=3, people=remaining))
            return removed
        if address.startswith("TXXX:"):
            keys = _id3_user_text_keys(audio.tags, address)
            for key in keys:
                del audio.tags[key]
            return bool(keys)
        if address.startswith("UFID:"):
            if address in audio.tags:
                audio.tags.delall(address)
                return True
            return False
        had = bool(audio.tags.getall(address))
        audio.tags.delall(address)
        return had
    key = _mp4_key(field.mp4) if kind == "mp4" else field.vorbis
    if field.kind == "sylt" and kind == "mp4":
        if key not in audio:
            return False
        from core.metadata.lyrics_tags import is_synced_lrc
        raw = audio.get(key) or []
        if not isinstance(raw, (list, tuple)):
            raw = [raw]
        if any(is_synced_lrc(v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)) for v in raw):
            del audio[key]
            return True
        return False
    if key in audio:
        del audio[key]
        return True
    return False


def write(audio: Any, symbols: Any, name: str, value: Any) -> bool:
    return write_at(audio, symbols, field_for(name), value)


def read(audio: Any, symbols: Any, name: str) -> List[str]:
    return read_at(audio, symbols, field_for(name))


def remove(audio: Any, symbols: Any, name: str) -> bool:
    return remove_at(audio, symbols, field_for(name))


def write_track_position(audio: Any, symbols: Any, number: Any, total: Any, *, known: bool = True) -> None:
    """the track number and the album's track count.

    ID3 and MP4 carry both in one tag ("5/10", (5, 10)); Vorbis has no such
    convention, so the number goes in TRACKNUMBER bare and the total in its
    own field ("1/1" there displayed literally as the track number). a
    number that isn't ``known`` is left out: the import marks a position it
    couldn't work out, and a zero or an invented 1 is worse than nothing."""
    from core.metadata.track_number_format import (
        format_track_number_tag,
        format_track_number_tuple,
        format_vorbis_track_fields,
    )
    kind = container(audio, symbols)
    if kind == "id3":
        if known:
            audio.tags.add(symbols.TRCK(encoding=3, text=[format_track_number_tag(number, total)]))
    elif kind == "vorbis":
        vorbis_number, vorbis_total = format_vorbis_track_fields(number, total)
        if known:
            audio["tracknumber"] = [vorbis_number]
        if vorbis_total is not None:
            audio["tracktotal"] = [vorbis_total]
            audio["totaltracks"] = [vorbis_total]      # legacy readers
    elif kind == "mp4":
        if known:
            audio["trkn"] = [format_track_number_tuple(number, total)]


def write_disc_position(audio: Any, symbols: Any, number: int, total: Any) -> None:
    """the disc number, always written (a track with none floats ungrouped
    above the disc sections in Jellyfin and Plex), and the disc count."""
    from core.metadata.track_number_format import format_track_number_tag, format_track_number_tuple
    kind = container(audio, symbols)
    if kind == "id3":
        audio.tags.add(symbols.TPOS(encoding=3, text=[format_track_number_tag(number, total)]))
    elif kind == "vorbis":
        audio["discnumber"] = [str(number)]
        if total:
            audio["disctotal"] = audio["totaldiscs"] = [str(total)]
    elif kind == "mp4":
        audio["disk"] = [format_track_number_tuple(number, total)]


__all__ = ["Field", "FIELDS", "MP4_FREEFORM", "freeform", "field_for", "container",
           "write", "read", "remove", "write_at", "read_at", "remove_at",
           "write_track_position", "write_disc_position"]
