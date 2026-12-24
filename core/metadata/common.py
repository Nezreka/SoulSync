"""Shared low-level helpers for metadata enrichment."""

from __future__ import annotations

import os
import re
import shutil
import threading
import uuid
import weakref
from types import SimpleNamespace
from typing import Any

from utils.logging_config import get_logger as _create_logger


logger = _create_logger("metadata.common")

__all__ = [
    "get_logger",
    "get_config_manager",
    "get_mutagen_symbols",
    "get_file_lock",
    "is_ogg_opus",
    "is_vorbis_like",
    "save_audio_file",
    "get_image_dimensions",
    "strip_all_non_audio_tags",
    "strip_musicbrainz_identity_tags",
    "verify_metadata_written",
    "wipe_source_tags",
]

_FILE_LOCKS: "weakref.WeakValueDictionary[str, threading.RLock]" = weakref.WeakValueDictionary()
_FILE_LOCKS_LOCK = threading.Lock()


class _NullConfigManager:
    def get(self, _key: str, default: Any = None) -> Any:
        return default


def get_logger():
    return logger


def get_config_manager():
    try:
        from core.settings import config_manager as settings_config_manager

        return settings_config_manager
    except Exception:
        return _NullConfigManager()


def get_mutagen_symbols():
    """Lazy mutagen import so tests can monkeypatch this without the package installed."""
    try:
        from mutagen import File as MutagenFile
        from mutagen.apev2 import APEv2, APENoHeaderError
        from mutagen.flac import FLAC, Picture
        from mutagen.id3 import (
            APIC,
            ID3,
            TBPM,
            TCOP,
            TDOR,
            TDRC,
            TCON,
            TIT2,
            TALB,
            TPE1,
            TPE2,
            TPOS,
            TPUB,
            TRCK,
            TSRC,
            TXXX,
            UFID,
            TMED,
        )
        from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
        from mutagen.oggvorbis import OggVorbis
        try:
            from mutagen.oggopus import OggOpus
        except Exception:
            OggOpus = None
    except Exception as exc:
        logger.debug("Mutagen unavailable for metadata enrichment: %s", exc)
        return None

    return SimpleNamespace(
        File=MutagenFile,
        APEv2=APEv2,
        APENoHeaderError=APENoHeaderError,
        FLAC=FLAC,
        Picture=Picture,
        ID3=ID3,
        APIC=APIC,
        TBPM=TBPM,
        TCOP=TCOP,
        TDOR=TDOR,
        TDRC=TDRC,
        TCON=TCON,
        TIT2=TIT2,
        TALB=TALB,
        TPE1=TPE1,
        TPE2=TPE2,
        TPOS=TPOS,
        TPUB=TPUB,
        TRCK=TRCK,
        TSRC=TSRC,
        TXXX=TXXX,
        UFID=UFID,
        TMED=TMED,
        MP4=MP4,
        MP4Cover=MP4Cover,
        MP4FreeForm=MP4FreeForm,
        OggVorbis=OggVorbis,
        OggOpus=OggOpus,
    )


def get_file_lock(file_path: str) -> threading.RLock:
    """One lock per audio file for everything that writes or moves it: the
    tag writers (Re-tag, Fill empty tags, ReplayGain) and Library
    Reorganize's mover. A tag write and a move of the same file never run at
    once: a save that lands after the move recreated the file at its old
    path. Keyed by the real path, so two spellings of one file share it;
    reentrant, so a writer holding it can call another that takes it."""
    try:
        key = os.path.normcase(os.path.realpath(str(file_path)))
    except (TypeError, ValueError, OSError):
        key = str(file_path)
    # Keep a per-path lock while it is actively referenced, but let it
    # fall out of the cache once nobody is using it anymore.
    with _FILE_LOCKS_LOCK:
        lock = _FILE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _FILE_LOCKS[key] = lock
        return lock


def is_ogg_opus(audio_file: Any) -> bool:
    return type(audio_file).__name__ == "OggOpus"


def is_vorbis_like(audio_file: Any, symbols: Any) -> bool:
    vorbis_classes = tuple(
        cls for cls in (
            getattr(symbols, "FLAC", None),
            getattr(symbols, "OggVorbis", None),
        ) if cls is not None
    )
    return bool(vorbis_classes) and isinstance(audio_file, vorbis_classes) or is_ogg_opus(audio_file)


def _raw_audio_save(audio_file: Any, symbols: Any, target: Any = None) -> None:
    """The plain mutagen save with the format-specific kwargs. ``target`` None →
    save in place (the exact call used before #819, byte-for-byte unchanged); a
    path → save into that file (the atomic temp copy)."""
    if isinstance(audio_file.tags, symbols.ID3):
        # ID3 inside an AIFF/WAVE/DSD container has no ID3v1 trailer. Its save
        # implementation accepts v2_version, but rejects MP3's v1 argument.
        from mutagen.aiff import AIFF
        from mutagen.dsdiff import DSDIFF
        from mutagen.dsf import DSF
        from mutagen.wave import WAVE

        in_container = isinstance(audio_file, (AIFF, WAVE, DSF, DSDIFF))
        kwargs = {'v2_version': 4} if in_container else {'v1': 0, 'v2_version': 4}
        audio_file.save(**kwargs) if target is None else audio_file.save(target, **kwargs)
    elif isinstance(audio_file, symbols.FLAC):
        # Mutagen removes the last 128 bytes when deleteid3=True
        # and they begin with TAG. This can conflict with atomic
        # audio integrity verification and may truncate audio if
        # the signature occurs naturally in the stream.
        path = target if target is not None else audio_file.filename
        deleteid3 = True
        try:
            with open(path, "rb") as f:
                f.seek(-128, 2)
                if f.read(3) == b"TAG":
                    deleteid3 = False
        except (OSError, TypeError, ValueError):
            # If we cannot inspect the footer, avoid deleting it.
            deleteid3 = False

        if target is None:
            audio_file.save(deleteid3=deleteid3)
        else:
            audio_file.save(target, deleteid3=deleteid3)
    else:
        audio_file.save() if target is None else audio_file.save(target)


class _AudioIntegrityError(Exception):
    """Raised internally when a written temp file's AUDIO differs from the
    original — i.e. the tag write damaged the stream. Never propagates out of
    save_audio_file; it triggers an abort (original left untouched)."""


def _flac_audio_offset(path: str):
    """Byte offset where a FLAC's audio frames start (just past the last metadata
    block). None if the file isn't a plain 'fLaC' stream (e.g. ID3-prefixed) so
    the caller falls back to a structural check instead of a byte compare."""
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"fLaC":
                return None
            while True:
                hdr = f.read(4)
                if len(hdr) < 4:
                    return None
                is_last = hdr[0] & 0x80
                length = int.from_bytes(hdr[1:4], "big")
                f.seek(length, 1)
                if is_last:
                    return f.tell()
    except OSError:
        return None


def _flac_audio_identical(orig_path: str, new_path: str):
    """Compare the FLAC audio frames of two files (each from its own audio
    offset, so a metadata-size change doesn't matter). Editing tags never
    touches frame bytes, so True == provably intact, False == the write mangled
    the audio, None == couldn't locate frames (fall back to a structural check)."""
    o_off = _flac_audio_offset(orig_path)
    n_off = _flac_audio_offset(new_path)
    if o_off is None or n_off is None:
        return None
    try:
        with open(orig_path, "rb") as fo, open(new_path, "rb") as fn:
            fo.seek(o_off)
            fn.seek(n_off)
            while True:
                bo = fo.read(1 << 20)
                bn = fn.read(1 << 20)
                if bo != bn:
                    return False
                if not bo:
                    return True
    except OSError:
        return None


def _audio_stream_signature(info: Any):
    """Structural identity of the AUDIO stream (not tags) — the fields that must
    NOT change when only tags are edited. Used for non-FLAC formats."""
    if info is None:
        return None
    sig = {}
    for attr in ("sample_rate", "channels", "bits_per_sample", "total_samples"):
        v = getattr(info, attr, None)
        if v is not None:
            sig[attr] = v
    return sig or None


def _signatures_match(before, after) -> bool:
    """True when the structural signatures agree (or either is unknown — we don't
    block on what we can't compare)."""
    if not before or not after:
        return True
    for k, bv in before.items():
        av = after.get(k)
        if av is not None and av != bv:
            return False
    return True


def _audio_intact(before: Any, after: Any) -> bool:
    """Non-FLAC integrity: the structural signature must match, and if the
    original reported a real duration the new one must be within tolerance —
    which catches the #819 'empty shell' truncation (real length → 0). An
    unknown original duration can't be judged, so we allow it (the file already
    parsed as audio)."""
    if after is None:
        return False
    if not _signatures_match(_audio_stream_signature(before), _audio_stream_signature(after)):
        return False
    bl = getattr(before, "length", None) if before is not None else None
    al = getattr(after, "length", None)
    if bl and bl > 0:
        if not al or abs(float(bl) - float(al)) > max(0.25, float(bl) * 0.02):
            return False
    return True


def _is_tag_write_error(exc: Exception) -> bool:
    """Whether the tagging library refused to encode these tags.

    Distinct from "the atomic path could not run". mutagen raises its own error
    type for a tag set it cannot write at all — an over-long FLAC block being
    the one seen in the wild. Retrying that in place cannot help, so it must not
    be treated as a fallback-worthy failure.

    OSError is deliberately NOT included: a disk or permission problem is
    exactly the case the in-place fallback exists for.
    """
    try:
        import mutagen

        if isinstance(exc, mutagen.MutagenError):
            return True
    except Exception as probe_err:  # noqa: BLE001 - mutagen missing cannot make this fatal
        logger.debug("mutagen error-type probe failed: %s", probe_err)
    # mutagen.flac.error subclasses IOError on some versions rather than
    # MutagenError, so match the message it actually raises too.
    return "too long to write" in str(exc).lower()


def _locked_against_tag_writes(path: str) -> bool:
    """#2046: the last stop before a tag write. An album someone reviewed and
    locked is not written to by any job, whichever one got this far. A
    person's own edit, and a file the library doesn't hold yet, go through."""
    try:
        from core.library2 import locks
        if locks.blocks_file(path, "tags", "Tag write"):
            get_logger().info("Tag write skipped, album is locked: %s", path)
            return True
    except Exception as exc:  # noqa: BLE001 - a lock check never fails a save
        get_logger().debug("lock check skipped for %s: %s", path, exc)
    return False


def save_audio_file(audio_file: Any, symbols: Any) -> bool:
    """Persist mutagen tag changes ATOMICALLY and only if the audio survives it
    (#819 + #1000). Returns True if the file was written, False if the write was
    aborted because it would have damaged the audio (original left untouched).

    mutagen's in-place ``save()`` rewrites the file; if it's interrupted, or the
    filesystem/mutagen mangles the stream while inserting metadata, the file is
    left truncated or with skipping/mute audio. Instead: copy the original to a
    temp in the same directory, write the new tags into that copy, VERIFY the
    audio is byte-for-byte intact (FLAC frames compared directly; other formats
    checked structurally), then ``os.replace`` it in atomically. The original is
    never touched until that final swap.

    Two failure modes, handled differently:
      * The atomic path can't *run* (no filename, copy fails, a format mutagen
        can't save-to-path) → fall back to the plain in-place save, exactly as
        before, so nothing regresses.
      * The atomic path ran but the temp's AUDIO differs from the original → the
        write itself is corrupting. Do NOT retry in place (same writer + same
        filesystem would corrupt the real file too). Abort: drop the temp, leave
        the original exactly as it was, return False.
    """
    path = getattr(audio_file, "filename", None)
    try:
        path = os.fspath(path) if path else None
    except TypeError:
        path = None
    if path and _locked_against_tag_writes(path):
        return False
    if path:
        # the folder watcher leaves a file SoulSync is retagging alone, and
        # Navidrome gets to see its new tags before it moves (#2978)
        from core.library import own_writes, server_look
        own_writes.note(path)
    if not path or not os.path.isfile(path):
        _raw_audio_save(audio_file, symbols)
        return True

    # dd28-31: a FIXED temp name is only safe if writers to one file are
    # serialized, and they are not — a bulk-fix thread and a scan's own
    # auto-fix can reach the same file at the same time. The loser then fell
    # into the generic except branch and dropped back to the non-atomic
    # in-place save this whole function exists to replace.
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.sstmp"
    try:
        shutil.copy2(path, tmp)               # snapshot original (audio + tags)
        _raw_audio_save(audio_file, symbols, target=tmp)  # write new tags into the copy

        # The staging filename ends in .sstmp, which can cause
        # Mutagen's format detection to misidentify valid FLAC files.
        # Reuse the known FLAC parser without changing the staging suffix.
        flac_cls = getattr(symbols, "FLAC", None)
        if flac_cls is not None and isinstance(audio_file, flac_cls):
            check = flac_cls(tmp)
        else:
            check = symbols.File(tmp)
        if check is None:
            raise _AudioIntegrityError("temp is not a parseable audio file")

        # 2) audio stream intact? FLAC → exact frame byte-compare (definitive,
        #    and robust to legit unknown-length STREAMINFO); other formats →
        #    structural signature + duration vs the ORIGINAL.
        if flac_cls is not None and isinstance(audio_file, flac_cls):
            identical = _flac_audio_identical(path, tmp)
            if identical is False:
                raise _AudioIntegrityError("FLAC audio frames changed by the tag write")
            if identical is None and not _audio_intact(
                    getattr(audio_file, "info", None), getattr(check, "info", None)):
                raise _AudioIntegrityError("audio stream changed")
        elif not _audio_intact(getattr(audio_file, "info", None), getattr(check, "info", None)):
            raise _AudioIntegrityError("audio stream changed")

        os.replace(tmp, path)                 # atomic swap — original safe until here
        server_look.tagged(path)
        return True
    except _AudioIntegrityError as bad:
        # The write produced a corrupt file. Abort — original untouched, no
        # in-place retry (it would corrupt the real file the same way).
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        logger.error("[Atomic Save] integrity check FAILED for %s (%s) — original left "
                     "untouched, tags NOT written", os.path.basename(path), bad)
        return False
    except Exception as atomic_err:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass

        # Split by WHY it failed, because the two need opposite handling.
        #
        # A tagging-library error means the write itself is invalid — the tags
        # cannot be encoded at all, most often a FLAC picture block over the
        # 16MB a 24-bit length can express. Retrying that in place runs the same
        # doomed write against the user's real file: it fails identically, logs
        # a second traceback, and on a writer that fails part-way it would be
        # writing to the original instead of a copy. That is the same reasoning
        # the integrity-check branch above already applies.
        if _is_tag_write_error(atomic_err):
            logger.error("[Atomic Save] tags could not be encoded for %s (%s) — original "
                         "left untouched, tags NOT written",
                         os.path.basename(path), atomic_err)
            return False

        # Anything else (copy, permission, replace, unsupported edge) means the
        # atomic path couldn't RUN. Fall back to the plain in-place save so
        # those behave exactly as before #819.
        logger.warning("[Atomic Save] atomic path failed (%s) — in-place fallback for %s",
                       atomic_err, os.path.basename(path))
        try:
            _raw_audio_save(audio_file, symbols)
        except PermissionError as denied:
            # #2295: "Permission denied" on a share that looks writable. it is
            # nearly always who SoulSync runs as: the container drops to
            # PUID:PGID (1000:1000 unless set), while `docker exec` is root and
            # can write anything. say so, with the numbers, where the person
            # reads the error.
            hint = permission_hint(path)
            logger.error("[Atomic Save] cannot write %s: %s", path, hint)
            raise PermissionError(denied.errno or 13, f"Permission denied. {hint}", path) from denied
        server_look.tagged(path)
        return True


def permission_hint(path: str) -> str:
    """who SoulSync runs as, who owns the file, and what to change: the three
    facts a "permission denied" on a music folder comes down to."""
    getuid, getgid = getattr(os, "getuid", None), getattr(os, "getgid", None)
    if getuid is None or getgid is None:
        return "SoulSync could not write to this file; check that it is not read-only or open elsewhere."
    me = f"{getuid()}:{getgid()}"
    try:
        info = os.stat(path)
        folder = os.stat(os.path.dirname(path) or ".")
        owner = f"{info.st_uid}:{info.st_gid}"
        facts = (f"SoulSync runs as user {me}; the file belongs to {owner} (mode {info.st_mode & 0o777:o}) "
                 f"and its folder to {folder.st_uid}:{folder.st_gid} (mode {folder.st_mode & 0o777:o}).")
    except OSError:
        owner, facts = "", f"SoulSync runs as user {me}."
    fix = ("Set the container's PUID and PGID to the owner of your music"
           + (f" (PUID={owner.split(':')[0]} PGID={owner.split(':')[1]})" if owner and owner != me else "")
           + ", or make the folder writable by that user. `docker exec` runs as root, so a test there "
             "passes even when SoulSync itself cannot write.")
    return facts + " " + fix


def get_image_dimensions(data: bytes):
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            import struct

            w, h = struct.unpack(">II", data[16:24])
            return w, h
        if data[:2] == b"\xff\xd8":
            import struct

            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    break
                marker = data[i + 1]
                if marker in (0xC0, 0xC2):
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    return w, h
                length = struct.unpack(">H", data[i + 2 : i + 4])[0]
                i += 2 + length
    except Exception as e:
        logger.debug("parse JPEG dimensions failed: %s", e)
    return None, None


def strip_all_non_audio_tags(file_path: str) -> dict:
    summary = {"apev2_stripped": False, "apev2_tag_count": 0}
    if os.path.splitext(file_path)[1].lower() != ".mp3":
        return summary

    symbols = get_mutagen_symbols()
    if not symbols:
        return summary

    try:
        apev2_tags = symbols.APEv2(file_path)
        tag_count = len(apev2_tags)
        tag_keys = list(apev2_tags.keys())
        apev2_tags.delete(file_path)
        summary["apev2_stripped"] = True
        summary["apev2_tag_count"] = tag_count
        logger.info("Stripped %s APEv2 tags: %s", tag_count, ", ".join(tag_keys[:10]))
    except symbols.APENoHeaderError:
        pass
    except Exception as exc:
        logger.error("Could not strip APEv2 tags (non-fatal): %s", exc)
    return summary


def verify_metadata_written(file_path: str) -> bool:
    symbols = get_mutagen_symbols()
    if not symbols:
        return False

    try:
        check = symbols.File(file_path)
        if check is None or check.tags is None:
            logger.info("[VERIFY] Tags are None after save: %s", file_path)
            return False

        title_found = False
        artist_found = False
        if isinstance(check.tags, symbols.ID3):
            title_found = bool(check.tags.getall("TIT2"))
            artist_found = bool(check.tags.getall("TPE1"))
            try:
                symbols.APEv2(file_path)
                logger.info("[VERIFY] APEv2 tags still present after processing!")
                return False
            except symbols.APENoHeaderError:
                pass
        elif is_vorbis_like(check, symbols):
            title_found = bool(check.get("title"))
            artist_found = bool(check.get("artist"))
        elif isinstance(check, symbols.MP4):
            title_found = bool(check.get("\xa9nam"))
            artist_found = bool(check.get("\xa9ART"))

        if not title_found or not artist_found:
            logger.warning("[VERIFY] Missing metadata - title:%s artist:%s", title_found, artist_found)
            return False

        logger.info("[VERIFY] Metadata verified OK")
        return True
    except Exception as exc:
        logger.error("[VERIFY] Verification error (non-fatal): %s", exc)
        return False


def wipe_source_tags(file_path: str) -> bool:
    try:
        strip_all_non_audio_tags(file_path)
        symbols = get_mutagen_symbols()
        if not symbols:
            return False

        audio = symbols.File(file_path)
        if audio is None:
            return False
        if hasattr(audio, "clear_pictures"):
            audio.clear_pictures()
        if audio.tags is not None:
            tag_count = len(audio.tags)
            audio.tags.clear()
        else:
            audio.add_tags()
            tag_count = 0
        save_audio_file(audio, symbols)
        if tag_count > 0:
            logger.info("[Tag Wipe] Stripped %s source tags from: %s", tag_count, os.path.basename(file_path))
        return True
    except Exception as exc:
        logger.error("[Tag Wipe] Failed (non-fatal): %s", exc)
        return False


# MusicBrainz ALBUM-identity tags: the fields a media server keys an album on
# (navidrome groups by album + album artist + musicbrainz release id). Only
# these are surgical-stripped by strip_musicbrainz_identity_tags below — every
# per-track tag (title, artist, track number, recording id, ...) is left
# exactly as it was.
_MB_ALBUM_IDENTITY_TAGS = (
    "MUSICBRAINZ_RELEASE_ID",
    "MUSICBRAINZ_RELEASEGROUPID",
    "MUSICBRAINZ_ALBUMARTISTID",
)

# Extra spellings foreign taggers use for the same identity ids, matched
# case-insensitively alongside the canonical tag-map keys.
_MB_ALBUM_IDENTITY_EXTRA_KEYS = (
    # Vorbis/APE variants seen in the wild
    "MUSICBRAINZ_ALBUMID",
    "MUSICBRAINZ_RELEASEID",
    "MUSICBRAINZ_RELEASEGROUPID",
    "MUSICBRAINZ_ALBUMARTISTID",
)


def _norm_mb_key(key: str) -> str:
    """Normalize a MusicBrainz tag key/description for comparison: case-,
    whitespace- and underscore-insensitive ("MusicBrainz Album Id" ==
    "MUSICBRAINZ_ALBUMID" == "musicbrainz releaseid")."""
    return re.sub(r"[\s_]+", "", key).casefold()


def _strip_apev2_identity_tags(tags) -> int:
    """Delete album-identity keys from an APEv2 tag object (WavPack, Musepack,
    Monkey's Audio). mutagen's APEv2 deletion is case-insensitive but
    whitespace/underscore-sensitive, so iterate the stored keys and match
    with _norm_mb_key rather than deleting by a differently-spelled key.
    Returns the number of keys removed."""
    removed = 0
    wanted = {_norm_mb_key(k) for k in _MB_ALBUM_IDENTITY_EXTRA_KEYS}
    for stored_key in list(tags.keys()):
        if _norm_mb_key(stored_key) in wanted:
            del tags[stored_key]
            removed += 1
    return removed


def strip_musicbrainz_identity_tags(file_path: str) -> bool:
    """Remove only the MusicBrainz ALBUM-identity tags from a file, leaving
    every other tag untouched.

    #1555: when metadata enhancement throws on a clean/matched import, the
    # #804 protection preserves the file's existing tags wholesale — which
    # keeps the Soulseek uploader's FOREIGN MusicBrainz release id on this
    # one track while its siblings get SoulSync's pinned release id. The
    # media server then shows the album as two identical-looking duplicate
    # entries (one per release id). Stripping just the identity ids closes
    # the split vector without losing the preserved tags #804 protects.

    Returns True when the file is clean (or needed no work). Returns False
    when the strip could not be completed — including when the atomic save
    aborted on an audio-integrity check, in which case the original file is
    untouched. Non-fatal either way: callers must never hold up the pipeline
    for tag surgery.
    """
    try:
        from core.metadata.source import ID3_TAG_MAP, VORBIS_TAG_MAP, MP4_TAG_MAP
        symbols = get_mutagen_symbols()
        if not symbols:
            return False

        audio = symbols.File(file_path)
        if audio is None:
            return False

        stripped = 0
        tags = getattr(audio, "tags", None)
        if isinstance(tags, symbols.ID3):
            # Match TXXX descriptions with the same normalization as the
            # APEv2 branch: foreign taggers don't use Picard's exact
            # description spelling ("MUSICBRAINZ_RELEASEID", trailing
            # spaces, odd casing all occur in the wild on MP3s).
            wanted_descs = set()
            for key in _MB_ALBUM_IDENTITY_TAGS:
                _frame, desc = ID3_TAG_MAP.get(key, ("TXXX", key))
                wanted_descs.add(_norm_mb_key(str(desc)))
            # Foreign taggers also write key-style spellings as TXXX
            # descriptions ("MUSICBRAINZ_RELEASEID"), which normalize
            # differently from Picard's worded descriptions.
            wanted_descs.update(_norm_mb_key(k) for k in _MB_ALBUM_IDENTITY_EXTRA_KEYS)
            for txxx_key in list(tags.keys()):
                if not txxx_key.startswith("TXXX:"):
                    continue
                if _norm_mb_key(txxx_key[5:]) in wanted_descs:
                    hits = tags.getall(txxx_key)
                    tags.delall(txxx_key)
                    stripped += len(hits)
        elif isinstance(tags, symbols.APEv2):
            # WavPack / Musepack / Monkey's Audio: the Soulseek lossless set.
            stripped += _strip_apev2_identity_tags(tags)
        elif is_vorbis_like(audio, symbols):
            candidates = []
            for key in _MB_ALBUM_IDENTITY_TAGS:
                candidates.append(VORBIS_TAG_MAP.get(key, key))
            candidates.extend(_MB_ALBUM_IDENTITY_EXTRA_KEYS)
            for candidate in dict.fromkeys(candidates):
                if candidate in audio:
                    stripped += len(audio[candidate])
                    del audio[candidate]
        elif isinstance(audio, symbols.MP4):
            for key in _MB_ALBUM_IDENTITY_TAGS:
                mp4_key = "----:com.apple.iTunes:" + MP4_TAG_MAP.get(key, key)
                if mp4_key in audio:
                    stripped += len(audio[mp4_key])
                    del audio[mp4_key]
        else:
            # Unknown container: nothing we know how to strip — not an error,
            # but say so out loud so a future split on an exotic container
            # isn't a mystery.
            logger.info(
                "[MB Identity] No strip handler for container %s: %s",
                type(audio).__name__, os.path.basename(file_path),
            )
            return True

        if stripped:
            if save_audio_file(audio, symbols):
                logger.info(
                    "[MB Identity] Stripped %s MusicBrainz album-identity tag(s) from: %s",
                    stripped, os.path.basename(file_path),
                )
            else:
                # Integrity abort: the original file was left untouched, so
                # the foreign ids are still there — report honestly.
                logger.warning(
                    "[MB Identity] Tag write aborted (audio integrity), "
                    "file left untouched: %s", os.path.basename(file_path),
                )
                return False
        return True
    except Exception as exc:
        logger.error("[MB Identity] Failed (non-fatal): %s", exc)
        return False
