"""Native duplicate candidates and explicitly approved, recoverable Keep Best.

Candidate discovery never establishes recording links. Similar tags or a
download filename are review evidence only; removal additionally needs a
shared recording identity or the user's explicit recording confirmation.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from difflib import SequenceMatcher
import hashlib
import json
import os
import re
from types import SimpleNamespace
from typing import Optional

from core.library.duplicate_rules import is_lossy_companion_file, is_lossy_companion_pair, lossy_companion_exts
from core.library2.duplicate_relationship import (
    DuplicateRelationshipError, _normalized_title, same_recording,
    validate_duplicate_pair,
)
from core.library2.maintenance_subjects import active_file_subject_chunks, active_file_subjects
from core.library2.media_mappings import track_server_playlists
from core.library2.track_files import quality_order, quality_tier_columns
from core.repair_jobs.base import (
    get_scope_file_paths, hand_tagged_path_keys, is_hand_tagged_path, scoped_file_subjects,
)
from utils.logging_config import get_logger

logger = get_logger("library2.duplicate_review")

REVIEW_SCHEMA = "native_duplicate_review/v1"
DEFAULT_SETTINGS = {
    "title_similarity": 0.85, "artist_similarity": 0.80,
    "ignore_cross_album": False,
}

# Ported from the current upstream review detector: numbered performances
# differ, while years that merely describe a remaster/edition do not.
_ROMAN_SEQUENCE = re.compile(r"\b(?:pt|pts|part|parts|movement|movements|segue|interlude|chapter|act)\s*([ivx]+)\b")
_ROMAN_VALUES = dict(zip("i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(), range(1, 21), strict=True))
_EDITION_YEAR = re.compile(
    r"\b(?:remaster(?:ed)?|mix|edition|version)\s*(?P<after>(?:19|20)\d{2})\b"
    r"|\b(?P<before>(?:19|20)\d{2})(?=\s*(?:remaster(?:ed)?|mix|edition|version)\b)"
)
_LIVE_YEAR = re.compile(r"\blive\s+(?:(?:mix|edition|version)\s+)?(?P<year>(?:19|20)\d{2})\b")


def _title_numbers(title: str) -> tuple[int, ...]:
    years = {m.start("after" if m.group("after") else "before") for m in _EDITION_YEAR.finditer(title)}
    years.difference_update(m.start("year") for m in _LIVE_YEAR.finditer(title))
    numbers = [(m.start(), int(m.group())) for m in re.finditer(r"\d+", title) if m.start() not in years]
    for match in _ROMAN_SEQUENCE.finditer(title):
        if value := _ROMAN_VALUES.get(match.group(1)):
            numbers.append((match.start(1), value))
    return tuple(value for _, value in sorted(numbers))


def _filename_key(path: str) -> str:
    from core.imports.file_ops import _strip_slskd_dedup_suffix

    name = os.path.basename(str(path or "").replace("\\", "/"))
    return _strip_slskd_dedup_suffix(os.path.splitext(name)[0]).casefold()


def _physical_key(path: str):
    try:
        stat = os.stat(path)
        return stat.st_dev, stat.st_ino
    except OSError:
        return None


def _file_snapshot(subject: dict) -> dict:
    try:
        stat = os.stat(subject["resolved_path"])
        disk = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]
    except OSError:
        disk = None
    return {
        "file_id": int(subject["file_id"]), "track_id": int(subject["track_id"]),
        "path": subject["path"], "resolved_path": subject["resolved_path"],
        "owner_profile_id": subject.get("owner_profile_id"), "disk": disk,
        "title": subject["title"], "artist": subject["artist_name"],
        "album_id": subject["album_id"], "duration": subject.get("duration"),
        "isrc": subject.get("isrc"), "musicbrainz_id": subject.get("musicbrainz_id"),
        "canonical_track_id": subject.get("canonical_track_id"),
        "content_hash": subject.get("content_hash"),
    }


class StaleReview(ValueError):
    """the review no longer describes the library: a copy is gone, or a copy
    is another recording now. no retry can apply it; the next scan files the
    group as it is (#2890)"""


# what makes a copy the recording the review was about. the file's inode,
# size and mtime are not in it: every tag write and enrichment pass changed
# them, and 26 of 44 reviews went stale on SoulSync's own writes (#2890)
_IDENTITY_FIELDS = ("track_id", "path", "owner_profile_id", "title", "artist", "album_id")
# a value that was empty at review time and was filled in since (enrichment
# found the MusicBrainz ID) is the same recording
_FILLABLE_FIELDS = ("isrc", "musicbrainz_id", "canonical_track_id", "content_hash")


def _identity_change(reviewed: dict, now: dict):
    """the field that says ``now`` is not the copy ``reviewed`` saw, or None"""
    for key in _IDENTITY_FIELDS:
        if (reviewed.get(key) or None) != (now.get(key) or None):
            return key
    for key in _FILLABLE_FIELDS:
        was, is_ = reviewed.get(key) or None, now.get(key) or None
        if was is not None and was != is_:
            return key
    was, is_ = reviewed.get("duration"), now.get("duration")
    try:
        if was and is_ and abs(float(was) - float(is_)) > 2000:
            return "duration"
    except (TypeError, ValueError):
        pass
    if (reviewed.get("disk") or None) != (now.get("disk") or None):
        return _audio_change(reviewed, now)
    return None


def _stream_facts(path: str):
    """(length in seconds, bitrate in kbps) of the file's audio, or None when
    it doesn't read as audio. a tag write never changes these"""
    try:
        from mutagen import File as MutagenFile
        info = getattr(MutagenFile(path), "info", None)
    except Exception:  # noqa: BLE001 - unreadable is the answer
        return None
    if info is None:
        return None
    bitrate = getattr(info, "bitrate", None) or None
    return float(getattr(info, "length", 0) or 0), (bitrate / 1000 if bitrate else None)


def _audio_change(reviewed: dict, now: dict):
    """the file changed on disk since the review: a tag write (SoulSync's
    own, enrichment) leaves the audio as it was; a replacement doesn't"""
    if not now.get("disk"):
        return "file"
    facts = _stream_facts(now["resolved_path"])
    if facts is None:
        return "audio"
    length, kbps = facts
    duration = reviewed.get("duration")
    try:
        if length and duration and abs(length * 1000 - float(duration)) > 2000:
            return "audio length"
        was = float(reviewed.get("bitrate") or 0)
        was = was / 1000 if was > 5000 else was
        if kbps and was and abs(kbps - was) > max(8.0, was * 0.03):
            return "audio bitrate"
    except (TypeError, ValueError):
        return "audio"
    return None


def _playlist_context(playlist_membership, server_source):
    if playlist_membership is not None:
        return playlist_membership, server_source
    from core.library.playlist_membership import _active_server_and_client, server_playlist_membership

    source, _client = _active_server_and_client()
    return server_playlist_membership(), source


# all a review reads of a file's subject. the rest (tags, lyrics, provider ids,
# metadata contexts) is most of its size, and a scan holds every file at once
_REVIEW_FIELDS = (
    "file_id", "track_id", "path", "owner_profile_id", "album_id", "artist_id",
    "title", "artist_name", "album_title", "album_type", "album_image", "artist_image",
    "duration", "isrc", "musicbrainz_recording_id", "canonical_track_id", "content_hash",
    "primary_manual", "file_role", "source", "derived_from_file_id", "retention_json",
    "format", "bitrate",
)


def _load_files(database, config_manager, *, scope=None, playlist_membership=None,
                server_source=None, only_file_ids=None, reference_index=None) -> list[dict]:
    """Read native subjects and protection facts, without mutating the catalogue.

    A scan reads a chunk of albums at a time and keeps ``_REVIEW_FIELDS`` of
    each file; with a file scope, only the albums holding one of its files.

    ``only_file_ids`` (Keep Best on one group): just those subjects, and of
    the library-wide references only the rows that could be the same physical
    file as one of them (same name, or same size: a hardlink always is). The
    whole library walk -- a stat and a resolve per file row, twice per apply --
    is the scan's job, not one finding's. ``reference_index``
    (``_ReferenceIndex``): where a run over many groups finds those rows
    without reading the whole table for each."""
    from core.library2.paths import resolve_lib2_path

    # review 5 R5-E-1: one group's Keep Best read every file, every credit
    # and every mapping in the library (about 51 s of SQL on a big one),
    # twice per click, to keep two or three files. narrowed, each read below
    # covers just the group's own files, tracks, releases and artists. a file
    # scope narrows them the same way, all but the references
    one_group = only_file_ids is not None
    run = SimpleNamespace(scope=scope)
    allowed = get_scope_file_paths(run)
    narrow = one_group or allowed is not None
    wanted = {int(i) for i in only_file_ids} if one_group else set()
    if one_group:
        subjects = [s for s in scoped_file_subjects(run, active_file_subjects(
            database, config_manager, file_ids=sorted(wanted))) if int(s["file_id"]) in wanted]
    elif allowed is not None and not allowed:
        return []
    else:
        from core.imports.compilation import is_various_artists_name

        def record(subject: dict) -> dict:
            kept = {key: subject[key] for key in _REVIEW_FIELDS if key in subject}
            # the file's own artist tag only counts where no credit names one
            if not subject.get("artist_name") or is_various_artists_name(subject["artist_name"]):
                kept["tags_json"] = subject.get("tags_json")
            return kept

        subjects = []
        for chunk in active_file_subject_chunks(database, config_manager, allowed_paths=allowed,
                                                read=active_file_subjects):
            subjects.extend([record(s) for s in scoped_file_subjects(run, chunk)])
            del chunk  # before the next one is read, not after
    if not subjects:
        return []
    membership, source = _playlist_context(playlist_membership, server_source)
    hand_tags = hand_tagged_path_keys(database)
    companion_exts = lossy_companion_exts(config_manager, database)
    ids = sorted({int(s["track_id"]) for s in subjects})
    album_ids = sorted({int(s["album_id"]) for s in subjects})
    artist_ids = sorted({int(s["artist_id"]) for s in subjects if s.get("artist_id") is not None})
    file_ids = sorted({int(s["file_id"]) for s in subjects})
    each = "SELECT value FROM json_each(?)"

    def only(column: str, values) -> tuple[str, tuple]:
        """`` AND column IN (values)`` when narrowed, else nothing."""
        if not narrow:
            return "", ()
        return f" AND {column} IN ({each})", (json.dumps(list(values)),)

    with closing(database._get_connection()) as conn:
        # the quality order, and a tier that two files of the same quality
        # share (every sort column but the id), so a tie can go to the album.
        # ranks only ever compare inside one group, so the files read here
        # rank the same among themselves as among the whole library
        order, tiers = {}, {}
        last, tier = None, -1
        where, args = only("id", file_ids)
        for i, r in enumerate(conn.execute(
                f"SELECT id, {quality_tier_columns()} FROM lib2_track_files"
                f" WHERE 1=1{where} ORDER BY {quality_order()}", args)):
            if tuple(r[1:]) != last:
                last, tier = tuple(r[1:]), tier + 1
            order[int(r[0])], tiers[int(r[0])] = i, tier
        # All owners participate in reference protection, including files
        # outside this scan's allowlist or library scope.
        if not one_group:
            references = [dict(r) for r in conn.execute(
                "SELECT id,track_id,path,owner_profile_id,size FROM lib2_track_files "
                "WHERE COALESCE(file_state,'active')<>'deleted'")]
        else:
            # only rows that could be the same physical file as one of the
            # group's: same name, or same size (a hardlink always is), or a
            # size nobody recorded. sql narrows (LIKE is a superset: it
            # ignores ascii case); the exact test below still decides
            names = {os.path.basename(str(s["path"] or "").replace("\\", "/")) for s in subjects}
            names.discard("")
            sizes = {r[0] for r in conn.execute(
                f"SELECT size FROM lib2_track_files WHERE id IN ({each}) AND size"
                " AND COALESCE(file_state,'active')<>'deleted'",
                (json.dumps(sorted(wanted)),))}
            for subject in subjects:  # the group's own files, measured: a few stats
                try:
                    sizes.add(os.path.getsize(str(subject["path"])))
                except OSError:
                    pass

            def _like(name: str) -> str:
                return "%/" + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

            if reference_index is not None:
                names_sql: set = set()
            else:
                names_sql = names
            name_terms = " OR ".join(
                "path = ? OR REPLACE(path, '\\', '/') LIKE ? ESCAPE '\\'" for _ in names_sql)
            name_args = [arg for name in sorted(names_sql) for arg in (name, _like(name))]
            references = reference_index.near(names, sizes, wanted) if reference_index is not None \
                else [dict(r) for r in conn.execute(
                "SELECT id,track_id,path,owner_profile_id,size FROM lib2_track_files "
                "WHERE COALESCE(file_state,'active')<>'deleted' AND ("
                f"id IN ({each}) OR size IS NULL OR size = 0 OR size IN ({each})"
                + (f" OR {name_terms}" if name_terms else "") + ")",
                (json.dumps(sorted(wanted)), json.dumps(sorted(sizes)), *name_args))]
            references = [r for r in references
                          if r["id"] in wanted or not r["size"] or r["size"] in sizes
                          or os.path.basename(str(r["path"] or "").replace("\\", "/")) in names]
        # what a person typed in. a value Use File Tags saved came off the file
        # itself, and it stood on most albums of a library: every copy counted
        # as edited by hand and Keep Best removed nothing (#3038)
        from core.library2.tags_to_library import FILE_TAGS_REASON
        by_hand = "COALESCE(reason,'')<>?"
        if narrow:
            overrides = {(r[0], int(r[1])) for r in conn.execute(
                f"SELECT entity_type,entity_id FROM lib2_metadata_overrides WHERE {by_hand} AND ("
                f"(entity_type='track' AND entity_id IN ({each}))"
                f" OR (entity_type='release_group' AND entity_id IN ({each}))"
                f" OR (entity_type='artist' AND entity_id IN ({each})))",
                (FILE_TAGS_REASON, json.dumps(ids), json.dumps(album_ids), json.dumps(artist_ids)))}
        else:
            overrides = {(r[0], int(r[1])) for r in conn.execute(
                f"SELECT entity_type,entity_id FROM lib2_metadata_overrides WHERE {by_hand}",
                (FILE_TAGS_REASON,))}
        where, args = only("id", album_ids)
        pins = {int(r[0]) for r in conn.execute(
            f"SELECT id FROM lib2_albums WHERE canonical_locked=1{where}", args)}
        where, args = only("canonical_track_id", ids)
        dependents = {int(r[0]) for r in conn.execute(
            f"SELECT canonical_track_id FROM lib2_tracks WHERE canonical_track_id IS NOT NULL{where}",
            args)}
        where, args = only("derived_from_file_id", file_ids)
        derivative_parents = {int(r[0]) for r in conn.execute(
            "SELECT derived_from_file_id FROM lib2_track_files "
            f"WHERE derived_from_file_id IS NOT NULL AND COALESCE(file_state,'active')<>'deleted'{where}",
            args)}
        mappings = defaultdict(set)
        # the active server's own item for each track, and the file it plays
        server_items = defaultdict(list)
        active = str(source or "").lower()
        where, args = only("entity_id", ids)
        for row in conn.execute("SELECT entity_id,server_source,server_id,server_path,match_status "
                                f"FROM lib2_media_server_mappings WHERE entity_type='track'{where}", args):
            mappings[int(row[0])].add(str(row[1] or "").lower())
            if str(row[1] or "").lower() == active and row[4] == "recognized" and row[2]:
                server_items[int(row[0])].append((str(row[2]), str(row[3] or "")))
        playlists = {}
        for start in range(0, len(ids), 500):
            playlists.update(track_server_playlists(conn, ids[start:start + 500], source, membership or {}))
        credits = defaultdict(list)
        where, args = only("ta.track_id", ids)
        for row in conn.execute("SELECT ta.track_id,a.name FROM lib2_track_artists ta "
                                f"JOIN lib2_artists a ON a.id=ta.artist_id WHERE 1=1{where} "
                                "ORDER BY ta.position", args):
            credits[int(row[0])].append(row[1])
        # who performs each song, as the row says (a compilation's own credit)
        where, args = only("id", ids)
        performers = {int(r[0]): r[1] for r in conn.execute(
            "SELECT id, track_artist FROM lib2_tracks"
            f" WHERE track_artist IS NOT NULL AND track_artist <> ''{where}", args)}

    ignored = never_protecting_playlists(config_manager)
    # #2172: two files of one track share the track's one server item. the
    # path the server plays says which file it is, so only that copy is in
    # its playlists; with no path that says, both still are
    copies = defaultdict(list)
    for subject in subjects:
        copies[int(subject["track_id"])].append(subject)
    owner_of_item = {}
    for tid, members in copies.items():
        if len(members) < 2 or not server_items.get(tid):
            continue
        tails = {_path_tail(path) for _sid, path in server_items[tid] if path}
        hits = [m for m in members if _path_tail(m["path"]) in tails]
        if len(hits) == 1:
            owner_of_item[tid] = int(hits[0]["file_id"])

    reference_keys = defaultdict(set)
    inode_keys = defaultdict(set)
    mount_keys = defaultdict(set)
    for row in references:
        path = str(row["path"] or "")
        resolved = path if os.path.isfile(path) else (resolve_lib2_path(path, config_manager=config_manager) or path)
        reference_keys[os.path.realpath(resolved)].add(int(row["id"]))
        if inode := _physical_key(resolved):
            inode_keys[inode].add(int(row["id"]))
        parts = path.replace("\\", "/").split("/")
        if len(parts) > 3:
            mount_keys[tuple(parts[-3:])].add((tuple(parts[:-3]), int(row["id"])))

    for subject in subjects:
        fid, tid = int(subject["file_id"]), int(subject["track_id"])
        subject["musicbrainz_id"] = subject.get("musicbrainz_recording_id")
        subject["resolved_path"] = (subject["path"] if os.path.isfile(subject["path"]) else
                                    resolve_lib2_path(subject["path"], config_manager=config_manager) or subject["path"])
        subject["norm_title"] = _normalized_title(subject["title"])
        subject["title_numbers"] = _title_numbers(subject["norm_title"])
        subject["artist_names"] = _performer_names(
            credits.get(tid) or [subject["artist_name"]], performers.get(tid), subject)
        subject["quality_order"] = order[fid]
        subject["quality_tier"] = tiers[fid]
        attributed = owner_of_item.get(tid)
        if attributed is not None and attributed != fid:
            # the track's server item plays the other copy
            subject["playlists"], subject["server_item"] = [], None
        else:
            subject["playlists"] = playlists.get(tid, [])
            subject["server_item"] = (server_items.get(tid) or [(None, "")])[0][0]
        subject["server_item_shared"] = bool(
            subject["server_item"] and attributed is None and len(copies[tid]) > 1)
        subject["ignored_playlists"] = [p for p in subject["playlists"] if p.casefold() in ignored]
        subject["protecting_playlists"] = [p for p in subject["playlists"] if p.casefold() not in ignored]
        reasons = []
        if subject.get("primary_manual"):
            reasons.append("manual_primary")
        if is_hand_tagged_path(subject["path"], hand_tags):
            reasons.append("hand_tagged")
        if subject.get("file_role") in {"derivative", "alternate"} or subject.get("source") == "companion" or subject.get("derived_from_file_id"):
            reasons.append("intentional_format")
        if fid in derivative_parents:
            reasons.append("derivative_source")
        stem = os.path.splitext(subject["resolved_path"])[0]
        if (is_lossy_companion_file(subject["resolved_path"], companion_exts)
                or any(os.path.isfile(stem + ext) and is_lossy_companion_pair(
                    subject["resolved_path"], stem + ext, companion_exts) for ext in companion_exts)):
            reasons.append("intentional_format")
        if subject.get("retention_json") not in (None, "", "{}", "null"):
            reasons.append("retention_policy")
        if any(key in overrides for key in (("track", tid), ("release_group", int(subject["album_id"])), ("artist", int(subject["artist_id"])))):
            reasons.append("manual_metadata")
        if int(subject["album_id"]) in pins:
            reasons.append("pinned_release")
        if tid in dependents:
            reasons.append("canonical_reference")
        path = os.path.realpath(subject["resolved_path"])
        inode = _physical_key(subject["resolved_path"])
        parts = subject["path"].replace("\\", "/").split("/")
        aliases = mount_keys.get(tuple(parts[-3:]), set())
        if (reference_keys[path] - {fid} or (inode and inode_keys[inode] - {fid})
                or any(root != tuple(parts[:-3]) and other != fid for root, other in aliases)):
            reasons.append("shared_file_reference")
        if subject["protecting_playlists"]:
            reasons.append("playlist_reference")
        # The active server's playlists were read above, so its mapping alone
        # protects nothing (or every server-known copy would stay forever).
        # Another server's playlists are invisible here: never guess it safe.
        if mappings.get(tid, set()) - {str(source or "").lower()}:
            reasons.append("media_server_reference")
        if not os.path.isfile(subject["resolved_path"]):
            reasons.append("file_unavailable")
        subject["protected_reasons"] = reasons
        subject["snapshot"] = _file_snapshot(subject)
    return subjects


def _path_tail(path) -> tuple:
    """the album folder and file name: the part of a path two mounts share"""
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p]
    return tuple(p.casefold() for p in parts[-2:])


SETTINGS_KEY = "repair.jobs.native_duplicate_detector.settings"


def _job_settings(config_manager) -> dict:
    try:
        settings = (config_manager.get(SETTINGS_KEY, {}) if config_manager else {}) or {}
    except Exception:  # noqa: BLE001 - unreadable settings keep the defaults
        settings = {}
    return settings if isinstance(settings, dict) else {}


def never_protecting_playlists(config_manager) -> set:
    """#2172: playlists the user said never keep a copy, folded. a smart
    "unsorted" playlist lists every file nobody sorted yet, so it would
    protect them all. names one per ';' or line"""
    from core.imports.collab_artist import parse_kept_whole_names
    names = parse_kept_whole_names(_job_settings(config_manager).get("playlists_that_never_protect"))
    return {name.casefold() for name in names}


def move_entries_by_default(config_manager) -> bool:
    return _job_settings(config_manager).get("move_playlist_entries") is True


def settle_playlists(files: list[dict], keeper: dict, *, move: bool) -> None:
    """#2172: what each copy's playlists mean once a keeper is chosen.

    A copy in only playlists the kept copy is in too loses nothing when it
    goes: those playlists still hold the song. With ``move`` on, a copy in
    playlists the kept copy is not in has its entries there pointed at the
    kept copy first. Either way the copy is no longer protected by them.
    One server item behind both copies (no path to tell which file it
    plays) stays protected: removing the wrong file breaks the entry.
    """
    kept = set(keeper.get("playlists") or [])
    for f in files:
        f["playlists_covered"], f["playlist_moves"], f["playlists_blocked"] = [], [], ""
        f.pop("playlist_movable", None)
        if f is keeper or "playlist_reference" not in f["protected_reasons"]:
            continue
        own = list(f.get("protecting_playlists") or [])
        same_item = bool(f.get("server_item")) and f.get("server_item") == keeper.get("server_item")
        if same_item or f.get("server_item_shared"):
            f["playlists_blocked"] = "same_server_item"
            continue
        covered = [p for p in own if p in kept]
        missing = [p for p in own if p not in kept]
        if missing and not move:
            f["playlists_covered"] = covered
            f["playlists_blocked"] = "not_in_kept"
            # whether moving the entries could settle it: both copies on
            # the server (a bulk Keep Best counts what moving would unblock)
            f["playlist_movable"] = bool(keeper.get("server_item") and f.get("server_item"))
            continue
        if missing and not (keeper.get("server_item") and f.get("server_item")):
            f["playlists_covered"] = covered
            f["playlists_blocked"] = "kept_not_on_server"
            continue
        f["playlists_covered"], f["playlist_moves"] = covered, missing
        f["protected_reasons"] = [r for r in f["protected_reasons"] if r != "playlist_reference"]


# #2179: why a bulk Keep Best can't act on a duplicate finding by itself.
# the finding stays open, marked, and the run says how many and why
NEEDS_SAME_RECORDING = "same_recording"  # titles differ: a person confirms
NEEDS_PLAYLIST_MOVE = "playlist"  # a copy is in a playlist the kept copy is not in
NEEDS_PROTECTED = "protected"  # every other copy is protected for another reason
NEEDS_YOU_WORDS = {
    NEEDS_SAME_RECORDING: ("Needs you: the copies are named differently, so confirm they are the "
                           "same recording on this finding, then Keep Best."),
    NEEDS_PLAYLIST_MOVE: ("Needs you: a copy is in a playlist the kept copy is not in, so it stays. "
                          "Keep Best with moving playlist entries on, or pick a file on this finding."),
    NEEDS_PROTECTED: ("Needs you: every other copy is protected, so Keep Best had nothing to "
                      "remove. Open the finding to see why each copy stays."),
}


class NeedsRecordingConfirmation(ValueError):
    """weak evidence and no confirmation: a person has to say it's one recording"""


def _playlist_movable(copy: dict) -> bool:
    """protected only by a playlist the kept copy is not in, and moving the
    entry could settle it. a scan from before #2179 says nothing about the
    server items, so it counts as movable: the apply checks again"""
    return (list(copy.get("protected_reasons") or []) == ["playlist_reference"]
            and copy.get("playlists_blocked") == "not_in_kept"
            and copy.get("playlist_movable", True) is not False)


def keep_best_blockers(details, *, move: bool = False) -> list:
    """#2179: what stops a bulk Keep Best on this finding, from its stored
    review. empty when a bulk run can act on it. ``move``: with moving
    playlist entries on. NEEDS_YOU_SQL is the same test for move=False"""
    if not isinstance(details, dict):
        return []
    reasons = []
    if details.get("requires_recording_confirmation"):
        reasons.append(NEEDS_SAME_RECORDING)
    keeper = details.get("recommended_file_id")
    others = [t for t in details.get("tracks") or []
              if isinstance(t, dict) and t.get("file_id", t.get("id")) != keeper]
    if others and all(t.get("protected_reasons") for t in others):
        if not any(_playlist_movable(t) for t in others):
            reasons.append(NEEDS_PROTECTED)
        elif not move:
            reasons.append(NEEDS_PLAYLIST_MOVE)
    return reasons


# the same test as keep_best_blockers(move=False) != [], in SQL, so the
# finding list can sort the ones that need a person first
NEEDS_YOU_SQL = (
    "(finding_type = 'native_duplicate_tracks' AND ("
    "json_extract(details_json, '$.requires_recording_confirmation') = 1 "
    "OR NOT EXISTS (SELECT 1 FROM json_each(details_json, '$.tracks') AS copy "
    "WHERE json_extract(copy.value, '$.file_id') IS NOT json_extract(details_json, '$.recommended_file_id') "
    "AND COALESCE(json_array_length(json_extract(copy.value, '$.protected_reasons')), 0) = 0)))"
)


def keep_best_summary(details_list) -> dict:
    """#2179: what a bulk Keep Best over these findings would do, before it
    runs: how many go through, how many need a person and why, with moving
    playlist entries off and on"""
    out = {"total": 0, "ready": 0, "ready_with_move": 0,
           "needs_you": {}, "needs_you_with_move": {}}
    for details in details_list:
        out["total"] += 1
        for move, ready_key, needs_key in ((False, "ready", "needs_you"),
                                           (True, "ready_with_move", "needs_you_with_move")):
            reasons = keep_best_blockers(details, move=move)
            if not reasons:
                out[ready_key] += 1
            for reason in reasons:
                out[needs_key][reason] = out[needs_key].get(reason, 0) + 1
    return out


def _live_blocker(plan: dict) -> str:
    """why the plan removes nothing, as the run reports it"""
    others = [f for f in plan["files"] if f is not plan["keeper"]]
    if not plan["move"] and any(_playlist_movable(f) for f in others):
        return NEEDS_PLAYLIST_MOVE
    return NEEDS_PROTECTED


def _performer_names(credited: list, track_artist, subject: dict) -> list:
    """The names a song is credited to, folded, for the artist half of a
    tag match. "Various Artists" is never one of them: it is the album's
    credit on every song of a compilation, so two different performers'
    "Intro" on one compilation matched on it (#1263). A compilation song
    whose only credit is that falls back to its performer, as the row has
    it (track_artist), then as the file's own artist tag has it (3.6.1's
    #1315 healing). Nothing left means no artist evidence at all."""
    from core.imports.compilation import is_various_artists_name
    from core.library2.importer import split_artist_credits

    names = [n for n in credited if n and not is_various_artists_name(n)]
    if not names:
        tag = None
        try:
            tag = (json.loads(subject.get("tags_json") or "{}") or {}).get("artist")
        except (TypeError, ValueError):
            pass
        names = [n for n in (track_artist, tag) if n and not is_various_artists_name(n)][:1]
    from core.text.cross_script import romanized_forms
    folded = [str(n).casefold().strip() for name in names
              for n in split_artist_credits(name or "") if n and not is_various_artists_name(n)]
    # a greek or cyrillic credit also answers to its latin spellings, so the
    # copy a download filed under "Δέσποινα Βανδή" pairs with the library's
    # "Despina Vandi" (#2222)
    return list(dict.fromkeys(
        [*folded, *(form.casefold() for n in folded for form in romanized_forms(n))]))


def _strong_evidence(a: dict, b: dict) -> bool:
    if a["track_id"] == b["track_id"]:
        return True
    if a.get("canonical_track_id") == b["track_id"] or b.get("canonical_track_id") == a["track_id"]:
        return True
    if a.get("canonical_track_id") and a["canonical_track_id"] == b.get("canonical_track_id"):
        return True
    for key in ("isrc", "musicbrainz_id", "content_hash"):
        one, two = str(a.get(key) or "").strip().casefold(), str(b.get(key) or "").strip().casefold()
        if one and one == two:
            return True
    return False


class _GuestVersions:
    """Is a pair the album's two versions of one song, "To the Wilder" and "To
    the Wilder feat. Elle Fanning" (#2950)? Asked last, for pairs that would
    otherwise be filed, and remembered: almost no pair gets past the titles.

    The files' own tags are asked too. Two files the catalogue once hung on
    one track are copies by every other rule, whatever they say they are."""

    def __init__(self, database):
        self._database, self._tagged, self._known = database, {}, {}

    def _tag_title(self, conn, file_id) -> str:
        if file_id not in self._tagged:
            row = conn.execute("SELECT tags_json FROM lib2_track_files WHERE id=?", (int(file_id),)).fetchone()
            try:
                tags = json.loads(row[0] or "{}") if row else {}
            except (TypeError, ValueError):
                tags = {}
            self._tagged[file_id] = str((tags.get("title") if isinstance(tags, dict) else None) or "")
        return self._tagged[file_id]

    def apart(self, a: dict, b: dict) -> bool:
        from core.library2.guest_versions import album_has_both, differ_by_guest
        if a.get("content_hash") and a["content_hash"] == b.get("content_hash"):
            return False
        if a["track_id"] != b["track_id"]:
            for key in ("isrc", "musicbrainz_id"):
                one, two = (str(x.get(key) or "").strip().casefold() for x in (a, b))
                if one and one == two:
                    return False
        with closing(self._database._get_connection()) as conn:
            for one, two in ((a.get("title"), b.get("title")),
                             (self._tag_title(conn, a["file_id"]), self._tag_title(conn, b["file_id"]))):
                if not differ_by_guest(one, two):
                    continue
                for album_id in {a["album_id"], b["album_id"]}:
                    key = (album_id, one, two)
                    if key not in self._known:
                        self._known[key] = album_has_both(conn, album_id, one, two)
                    if self._known[key]:
                        return True
        return False


def _candidate_pair(a: dict, b: dict, settings: dict, companion_exts: set,
                    guest_versions: "_GuestVersions | None" = None) -> bool:
    if a["owner_profile_id"] != b["owner_profile_id"] or not same_recording(a, b):
        return False
    if settings["ignore_cross_album"] and a["album_id"] != b["album_id"]:
        return False
    one, two = a["title_numbers"], b["title_numbers"]
    if one and two and one != two:
        return False
    strong = _strong_evidence(a, b)
    if not strong and not _similar_tags(a, b, settings):
        return False
    # 3.6.1's Single/Album Dedup never paired a live, acoustic, remix or edit
    # with the studio cut ("Smells Like Teen Spirit (Live)" scores 0.90 on
    # the title alone); only real recording evidence overrides the words
    if not strong:
        from core.library2.version_words import DEDUP_3_6_1, versions_differ
        if versions_differ(a.get("title") or "", b.get("title") or "", DEDUP_3_6_1):
            return False
    # third #1062 review P2D-7: one file seen at two mount roots (plex's
    # /media/Music/A/B/01.flac, SoulSync's /app/Transfer/A/B/01.flac) is not
    # a duplicate; 3.6.1 never filed it, v2 filed one Keep Best can't fix
    if _mount_aliases(a, b):
        return False
    # Filesystem identity last: only plausible pairs pay for realpath/stat.
    if os.path.realpath(a["resolved_path"]) == os.path.realpath(b["resolved_path"]):
        return False
    inode = _physical_key(a["resolved_path"])
    if inode and inode == _physical_key(b["resolved_path"]):
        return False
    if (a.get("derived_from_file_id") == b["file_id"] or b.get("derived_from_file_id") == a["file_id"]
            or is_lossy_companion_pair(a["resolved_path"], b["resolved_path"], companion_exts)):
        return False
    return guest_versions is None or not guest_versions.apart(a, b)


def _mount_aliases(a: dict, b: dict) -> bool:
    """the same artist/album/file under different roots, the same length
    (within a second): 3.6.1's _is_same_physical_file"""
    parts = []
    for row in (a, b):
        parts.append([x for x in str(row.get("path") or "").replace("\\", "/").split("/") if x])
    one, two = parts
    if len(one) < 3 or len(two) < 3:
        return False
    if [x.lower() for x in one[-3:]] != [x.lower() for x in two[-3:]] or one[:-3] == two[:-3]:
        return False
    if a.get("duration") and b.get("duration"):
        return abs(int(a["duration"]) - int(b["duration"])) <= 1000
    return True


def _similar_tags(a: dict, b: dict, settings: dict) -> bool:
    artist_score = max((SequenceMatcher(None, x, y).ratio() for x in a["artist_names"] for y in b["artist_names"]), default=0)
    if a["norm_title"] and b["norm_title"] and artist_score >= settings["artist_similarity"]:
        if SequenceMatcher(None, a["norm_title"], b["norm_title"]).ratio() >= settings["title_similarity"]:
            return True
    if _filename_key(a["path"]) and _filename_key(a["path"]) == _filename_key(b["path"]):
        if a.get("duration") and b.get("duration"):
            from core.matching.recording_length import same_length
            # slskd's "_<timestamp>" twin of a file often has no artist tag at
            # all: the same name and the same length are the evidence then
            # (3.6.1 paired these); a blank never pairs without both lengths
            return same_length(a["duration"], b["duration"]) is True and (artist_score >= 0.6 or _no_artist(a) or _no_artist(b))
        return artist_score >= 0.6
    return False


_UNKNOWN_ARTISTS = frozenset({"unknown artist", "unknown", "[unknown]", "<unknown>", "various"})


def _no_artist(subject: dict) -> bool:
    """No usable artist name: none at all, or only a placeholder."""
    return all(n in _UNKNOWN_ARTISTS for n in subject.get("artist_names") or [])


def _recommended(files: list[dict]) -> dict:
    # Retain upstream's playlist-first selection, then preserve native manual
    # picks, then the native quality/profile order. Between two copies of the
    # same quality the album's wins over the single's (3.6.1's Single/Album
    # Dedup kept the album version): the album keeps the track numbering and
    # the song's place in the record. A better single is never given up for it.
    from core.library2.recording_links import _home_rank
    return min(files, key=lambda f: (
        not bool(f.get("protecting_playlists", f["playlists"])), not bool(f.get("primary_manual")),
        f.get("quality_tier", f["quality_order"]), -_home_rank(f.get("album_type")),
        f["quality_order"]))


def find_duplicate_candidates(database, config_manager=None, *, settings=None, scope=None,
                              playlist_membership=None, server_source=None, check_stop=None,
                              on_files=None) -> list[dict]:
    """Find unlinked and confirmed, multi-file and cross-format review groups.
    ``on_files(files)`` gets the files read, before they are compared."""
    options = {**DEFAULT_SETTINGS, **(settings or {})}
    for name in ("title_similarity", "artist_similarity"):
        options[name] = float(options[name])
        if not 0 <= options[name] <= 1:
            raise ValueError(f"{name} must be between 0 and 1")
    files = _load_files(database, config_manager, scope=scope, playlist_membership=playlist_membership, server_source=server_source)
    if on_files is not None:
        on_files(files)
    return _review_files(database, config_manager, files, options, scope=scope, check_stop=check_stop)


class _ReferenceIndex:
    """The stored files that could be the same physical file as one of
    ``file_ids``: same name or same size. One pass over the table serves
    every group of a run. (A file of another name whose size nobody recorded
    is only found by Keep Best's own read, which checks again.)"""

    def __init__(self, database, file_ids):
        self._by_name, self._by_size = defaultdict(list), defaultdict(list)
        each = json.dumps(sorted(int(i) for i in file_ids))
        with closing(database._get_connection()) as conn:
            names, sizes = set(), set()
            for path, size in conn.execute(
                    "SELECT path, size FROM lib2_track_files"
                    " WHERE id IN (SELECT value FROM json_each(?))", (each,)):
                names.add(self._name(path))
                sizes.add(size)
            for row in conn.execute(
                    "SELECT id,track_id,path,owner_profile_id,size FROM lib2_track_files "
                    "WHERE COALESCE(file_state,'active')<>'deleted'"):
                name = self._name(row[2])
                if row[4] and row[4] not in sizes and name not in names:
                    continue
                entry = {"id": row[0], "track_id": row[1], "path": row[2],
                         "owner_profile_id": row[3], "size": row[4]}
                self._by_name[name].append(entry)
                if row[4]:
                    self._by_size[row[4]].append(entry)

    @staticmethod
    def _name(path) -> str:
        return os.path.basename(str(path or "").replace("\\", "/"))

    def near(self, names, sizes, wanted) -> list[dict]:
        rows = {}
        for name in names:
            rows.update((r["id"], r) for r in self._by_name.get(name, ()))
        for size in sizes:
            rows.update((r["id"], r) for r in self._by_size.get(size, ()))
        return list(rows.values())


def _album_suspects(rows: list[dict], options: dict) -> set:
    """the files of one album that could be a pair, from a few columns: what
    ``_candidate_pair`` needs first, so only these get their full record"""
    suspects = set()
    for row in rows:
        row["norm_title"] = _normalized_title(row["title"])
        row["title_numbers"] = _title_numbers(row["norm_title"])
        row["name_key"] = _filename_key(row["path"])
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if a["owner_profile_id"] != b["owner_profile_id"] or not same_recording(a, b):
                continue
            if a["title_numbers"] and b["title_numbers"] and a["title_numbers"] != b["title_numbers"]:
                continue
            one, two = a["norm_title"], b["norm_title"]
            if not (_strong_evidence(a, b) or one == two or a["name_key"] == b["name_key"]):
                matcher = SequenceMatcher(None, one, two)
                limit = options["title_similarity"]
                if matcher.real_quick_ratio() < limit or matcher.quick_ratio() < limit \
                        or matcher.ratio() < limit:
                    continue
            suspects.update((a["file_id"], b["file_id"]))
    return suspects


def find_album_duplicates(database, config_manager=None, *, settings=None, playlist_membership=None,
                          server_source=None, check_stop=None, on_plan=None, batch_files=400):
    """The duplicates inside each album, for a library too large to hold:
    yields ``(files reviewed, groups)`` a batch of albums at a time.

    The same review as ``find_duplicate_candidates`` with
    ``ignore_cross_album``: the pairs are first looked for in a few columns,
    and only the files that may be one get their full record."""
    options = {**DEFAULT_SETTINGS, **(settings or {}), "ignore_cross_album": True}
    for name in ("title_similarity", "artist_similarity"):
        options[name] = float(options[name])
        if not 0 <= options[name] <= 1:
            raise ValueError(f"{name} must be between 0 and 1")
    albums: list = []

    def keep(rows):
        if len(rows) > 1 and (found := _album_suspects(rows, options)):
            albums.append(sorted(found))

    from core.library2.sql_util import owner_clause
    with closing(database._get_connection()) as conn:
        last, rows = None, []
        for r in conn.execute(
                "SELECT t.album_id, f.id AS file_id, f.track_id, f.path, f.owner_profile_id, f.content_hash,"
                " t.title, t.duration, t.isrc, t.musicbrainz_id, t.canonical_track_id"
                " FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
                " WHERE t.album_id IS NOT NULL AND f.path IS NOT NULL AND f.path<>''"
                " AND COALESCE(f.file_state,'active')='active'" + owner_clause(column="f.owner_profile_id")
                + " ORDER BY t.album_id"):
            if r[0] != last:
                keep(rows)
                last, rows = r[0], []
                if check_stop and check_stop():
                    return
            rows.append(dict(zip(("album_id", "file_id", "track_id", "path", "owner_profile_id",
                                  "content_hash", "title", "duration", "isrc", "musicbrainz_id",
                                  "canonical_track_id"), tuple(r), strict=True)))
        keep(rows)
    total = sum(len(a) for a in albums)
    if on_plan:
        on_plan(total)
    if not total:
        return
    index = _ReferenceIndex(database, (i for a in albums for i in a))
    membership, source = _playlist_context(playlist_membership, server_source)
    batch: list = []

    def review():
        # half of the review went into finding each file's folder anew
        from core.library2.paths import remembered_roots
        with remembered_roots():
            files = _load_files(database, config_manager, playlist_membership=membership,
                                server_source=source, only_file_ids=batch, reference_index=index)
        by_album = defaultdict(list)
        for f in files:
            by_album[f["album_id"]].append(f)
        return [c for members in by_album.values() for c in _review_files(
            database, config_manager, members, options, scope=None, check_stop=check_stop)]

    for file_ids in albums:
        if check_stop and check_stop():
            return
        batch.extend(file_ids)
        if len(batch) >= batch_files:
            yield len(batch), review()
            batch = []
    if batch:
        yield len(batch), review()


def _review_files(database, config_manager, files, options, *, scope=None, check_stop=None) -> list[dict]:
    """the review groups among ``files`` (full records from ``_load_files``)"""
    move_default = move_entries_by_default(config_manager)
    # a file the user tagged by hand is what they say it is (often the live
    # take or the bootleg next to the studio copy): never one of a pair, or
    # Keep Best could keep it and quarantine the studio copy (3.6.1 left
    # these out before grouping too)
    files = [f for f in files if "hand_tagged" not in f["protected_reasons"]]
    companion_exts = lossy_companion_exts(config_manager, database)
    buckets = defaultdict(list)
    artists = defaultdict(list)
    for f in files:
        owner = f.get("owner_profile_id")
        keys = [("filename", _filename_key(f["path"])), ("track", f["track_id"])]
        for name in set(f['artist_names']):
            artists[(owner, name)].append(f)
        keys.extend((key, str(f.get(key) or "").strip().casefold()) for key in ("isrc", "musicbrainz_id", "content_hash"))
        if f.get("canonical_track_id"):
            keys.append(("track", f["canonical_track_id"]))
        for kind, value in keys:
            if value:
                buckets[(owner, kind, value)].append(f)
    # Fuzzy title comparison cannot require an exact title prefix. Similar
    # credit names are compared inside blocks of the same leading or trailing
    # letters, never every name against every other name of the library.
    blocks = defaultdict(set)
    for owner, name in artists:
        buckets[(owner, 'artist', name)] = artists[(owner, name)]
        letters = re.sub(r"\W+", "", name)
        blocks[(owner, letters[:3])].add(name)
        blocks[(owner, "", letters[-3:])].add(name)
    for (owner, *_), block in blocks.items():
        block = sorted(block)
        for i, name in enumerate(block):
            if check_stop and check_stop():
                return []
            for other in block[i + 1:]:
                if SequenceMatcher(None, name, other).ratio() >= options['artist_similarity']:
                    buckets[(owner, 'artist_pair', (name, other))] = artists[(owner, name)] + artists[(owner, other)]
    neighbors = defaultdict(set)
    guest_versions = _GuestVersions(database)
    for members in buckets.values():
        for i, a in enumerate(members):
            if check_stop and check_stop():
                return []
            for b in members[i + 1:]:
                if b["file_id"] in neighbors.get(a["file_id"], ()):
                    continue
                if _candidate_pair(a, b, options, companion_exts, guest_versions):
                    neighbors[a["file_id"]].add(b["file_id"])
                    neighbors[b["file_id"]].add(a["file_id"])
    by_id = {f["file_id"]: f for f in files}
    used = set()
    candidates = []
    for fid in sorted(neighbors):
        if fid in used:
            continue
        group = [fid]
        for other in sorted(neighbors[fid] - used):
            # Every pair must agree: an incomplete-ID/numberless row must
            # never bridge genuinely conflicting recordings into one group.
            if all(other in neighbors[member] for member in group):
                group.append(other)
        if len(group) < 2:
            continue
        used.update(group)
        members = [by_id[value] for value in group]
        keeper = _recommended(members)
        settle_playlists(members, keeper, move=move_default)
        weak = any(not _strong_evidence(a, b) or a["norm_title"] != b["norm_title"]
                   for i, a in enumerate(members) for b in members[i + 1:])
        snapshots = [f["snapshot"] for f in members]
        token = hashlib.sha256(json.dumps(snapshots, sort_keys=True).encode()).hexdigest()
        candidates.append({
            "schema": REVIEW_SCHEMA, "review_token": token, "settings": options,
            "scope": scope, "count": len(members), "recommended_file_id": keeper["file_id"],
            "requires_recording_confirmation": weak, "owner_profile_id": keeper.get("owner_profile_id"),
            "tracks": [{**f["snapshot"], "id": f["file_id"], "artist_name": f["artist_name"],
                        "album": f["album_title"], "file_path": f["path"], "format": f.get("format"),
                        "bitrate": f.get("bitrate"), "playlists": f["playlists"],
                        "ignored_playlists": f.get("ignored_playlists") or [],
                        "playlists_covered": f.get("playlists_covered") or [],
                        "playlist_moves": f.get("playlist_moves") or [],
                        "playlists_blocked": f.get("playlists_blocked") or "",
                        **({"playlist_movable": f["playlist_movable"]} if "playlist_movable" in f else {}),
                        "protected_reasons": f["protected_reasons"]} for f in members],
            "artist_id": keeper["artist_id"], "album_thumb_url": keeper.get("album_image"),
            "artist_thumb_url": keeper.get("artist_image"),
            "library_v2": {
                "track_ids": sorted({f["track_id"] for f in members}),
                "file_ids": [f["file_id"] for f in members],
            },
        })
    return candidates


_PERMISSION_MARKERS = ("permission denied", "errno 13", "operation not permitted", "errno 1]",
                       "read-only file system", "errno 30")


def _quarantine_failure(failed: list, rollback: Optional[dict] = None) -> str:
    """What stopped Keep Best, in words: which file and why, and for a
    permission error what to check (3.6.1 said "usually a PUID/PGID
    permission mismatch on the media volume"; v2 said only "Duplicate
    quarantine failed"). Logged as well as returned."""
    first = (failed or [{}])[0]
    path = first.get("path") or "a copy"
    reason = str(first.get("error") or "unknown error")
    message = f"Couldn't move {path} to the deleted-files folder ({reason})."
    if (rollback or {}).get("errors"):
        message += (" Some copies already moved could not be put back; they are in the "
                    "deleted-files folder and can be restored from there.")
    else:
        message += " Nothing was removed; the copies are where they were."
    if any(marker in reason.lower() for marker in _PERMISSION_MARKERS):
        message += (" SoulSync isn't allowed to change that folder. In Docker this is "
                    "usually a PUID/PGID mismatch with the owner of your music volume.")
    if len(failed or []) > 1:
        message += f" ({len(failed)} files failed.)"
    logger.warning("Keep Best: %s", message)
    return message


def _rollback_moves(database, files: list[dict], transfer_folder: str) -> dict:
    from core.library.deleted_quarantine import list_entries, restore_entries

    entries = list_entries(transfer_folder)["entries"]
    paths = {os.path.realpath(f["resolved_path"]): f for f in files}
    ids = [e["id"] for e in entries if e["source"] == "native_duplicate_detector"
           and os.path.realpath(e["original_path"]) in paths]
    result = restore_entries(transfer_folder, ids)
    with closing(database._get_connection()) as conn:
        for f in files:
            if os.path.isfile(f["resolved_path"]):
                conn.execute("UPDATE lib2_track_files SET file_state='active',is_primary=?,primary_manual=? WHERE id=?",
                             (f.get("is_primary", 0), f.get("primary_manual", 0), f["file_id"]))
        conn.commit()
    return result


def _keep_best_plan(database, review: dict, *, config_manager, keep_file_id, confirm_recording,
                    move, playlist_membership, server_source) -> dict:
    """everything Keep Best decides before it touches a file: the keeper,
    which copies go, which stay and why, and the playlist entries that move.
    raises ValueError / DuplicateRelationshipError for a review that can't
    be applied"""
    if review.get("schema") != REVIEW_SCHEMA or not review.get("review_token"):
        raise ValueError("Native duplicate review required; legacy IDs cannot be applied")
    original = review.get("tracks") or []
    ids = [int(f["file_id"]) for f in original]
    if len(set(ids)) != len(ids) or len(ids) < 2:
        raise ValueError("Invalid duplicate group")
    move = move_entries_by_default(config_manager) if move is None else bool(move)
    # Read the server's playlists once for this group, not once per move.
    playlist_membership, server_source = _playlist_context(playlist_membership, server_source)
    ignored = never_protecting_playlists(config_manager)
    seen_by_id = {int(f["file_id"]): f for f in original}

    def load():
        by_id = {f["file_id"]: f for f in _load_files(
            database, config_manager, scope=review.get("scope"),
            playlist_membership=playlist_membership, server_source=server_source,
            only_file_ids=ids)}
        if not playlist_membership:
            # An empty answer may be a failed read: keep the scan's playlists.
            for fid, f in by_id.items():
                seen = seen_by_id.get(fid) or {}
                if seen.get("playlists") and not f["playlists"]:
                    f["playlists"] = list(seen["playlists"])
                    f["protecting_playlists"] = [p for p in f["playlists"] if p.casefold() not in ignored]
                    if f["protecting_playlists"] and "playlist_reference" not in f["protected_reasons"]:
                        f["protected_reasons"].append("playlist_reference")
        return by_id

    by_id = load()
    if any(fid not in by_id for fid in ids):
        # Keep Best failed with just the missing file id as its error (#2890)
        raise StaleReview("One of the copies is no longer in the library; "
                          "the next duplicate scan reviews what's left")
    files = [by_id[fid] for fid in ids]
    snapshots = [f["snapshot"] for f in files]
    token = hashlib.sha256(json.dumps(snapshots, sort_keys=True).encode()).hexdigest()
    if token != review["review_token"]:
        # the review is rebuilt from the files as they are now, and only a
        # copy that's another recording stops it
        for fid in ids:
            changed = _identity_change(seen_by_id[fid], by_id[fid]["snapshot"])
            if changed:
                raise StaleReview(f"A copy changed since the review ({changed}); "
                                  "the next duplicate scan reviews it again")
    keeper = by_id[int(keep_file_id)] if keep_file_id is not None else _recommended(files)
    if keeper["file_id"] not in ids or "file_unavailable" in keeper["protected_reasons"]:
        raise ValueError("The selected keeper is not an available copy on this review")
    if "hand_tagged" in keeper["protected_reasons"]:
        # tagged by hand since the review: it is its own recording now, and
        # keeping it would quarantine the copy it was paired with
        raise ValueError("The selected keeper was tagged by hand since the review, "
                         "so it is no longer a duplicate; refresh this review")
    settle_playlists(files, keeper, move=move)
    options = {**DEFAULT_SETTINGS, **(review.get("settings") or {})}
    companions = lossy_companion_exts(config_manager, database)
    guest_versions = _GuestVersions(database)
    for i, a in enumerate(files):
        for b in files[i + 1:]:
            if not _candidate_pair(a, b, options, companions, guest_versions):
                # an id one copy lacked was filled in since and it isn't the
                # other's: no retry can apply this, so it retires (#2890)
                raise StaleReview("These copies are no longer the same recording; "
                                  "the next duplicate scan reviews them again")
            if (not _strong_evidence(a, b) or a["norm_title"] != b["norm_title"]) and confirm_recording is not True:
                raise NeedsRecordingConfirmation(
                    "Similar tags are review evidence only; confirm the same recording before Keep Best")
    removable = [f for f in files if f["file_id"] != keeper["file_id"] and not f["protected_reasons"]]
    links = _recording_links(database, keeper, removable, confirm_recording)
    return {"files": files, "keeper": keeper, "removable": removable, "links": links,
            "load": load, "move": move, "server_source": server_source}


def _recording_links(database, keeper: dict, removable: list, confirm_recording) -> list:
    """Only empty tracks get a new link, and only when the existing manual
    relationship validator accepts it. No canonical choice is rewritten."""
    links = []
    removing_ids = {f["file_id"] for f in removable}
    with closing(database._get_connection()) as conn:
        target = int(keeper.get("canonical_track_id") or keeper["track_id"])
        for source in sorted({int(f["track_id"]) for f in removable} - {target, int(keeper["track_id"])}):
            remaining = conn.execute("SELECT id FROM lib2_track_files WHERE track_id=? AND COALESCE(file_state,'active')='active'", (source,)).fetchall()
            if any(int(row[0]) not in removing_ids for row in remaining):
                continue
            row = conn.execute("SELECT canonical_track_id FROM lib2_tracks WHERE id=?", (source,)).fetchone()
            if row[0] is not None:
                continue
            validate_duplicate_pair(conn, source, target, confirmed_recording=confirm_recording)
            links.append((source, target))
    return links


def _repoint_sync_cache(database, plan: dict, moved: list) -> None:
    """SoulSync's own playlist sync remembers which server item each song
    was; the removed copy's item now points at the kept one"""
    from core.library2.media_mappings import repoint_server_track_id
    keeper_item = plan["keeper"].get("server_item")
    items = {f["file_id"]: f.get("server_item") for f in plan["files"]}
    try:
        with closing(database._get_connection()) as conn:
            for entry in moved:
                old = items.get(entry["file_id"])
                if old and keeper_item:
                    repoint_server_track_id(conn, str(plan["server_source"] or ""), old, keeper_item)
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - the next sync matches again
        logger.debug("sync cache repoint after playlist move skipped: %s", exc)


def _plan_rows(plan: dict) -> list:
    keeper = plan["keeper"]
    removing = {f["file_id"] for f in plan["removable"]}
    rows = []
    for f in plan["files"]:
        action = "keep" if f is keeper else "remove" if f["file_id"] in removing else "protected"
        rows.append({
            "file_id": f["file_id"], "action": action, "path": f["path"],
            "playlists": f["playlists"], "ignored_playlists": f.get("ignored_playlists") or [],
            "playlists_covered": f.get("playlists_covered") or [],
            "playlist_moves": f.get("playlist_moves") or [],
            "playlists_blocked": f.get("playlists_blocked") or "",
            "protected_reasons": f["protected_reasons"] if action == "protected" else [],
        })
    return rows


def preview_keep_best(database, review: dict, *, config_manager=None, keep_file_id=None,
                      confirm_recording: bool = False, move_playlist_entries=None,
                      playlist_membership=None, server_source=None) -> dict:
    """#2172: what Keep Best would do, changing nothing: which copy stays,
    which go, which stay protected and why, and the playlist entries moved"""
    try:
        plan = _keep_best_plan(
            database, review, config_manager=config_manager, keep_file_id=keep_file_id,
            confirm_recording=confirm_recording, move=move_playlist_entries,
            playlist_membership=playlist_membership, server_source=server_source)
    except (KeyError, TypeError, ValueError, DuplicateRelationshipError) as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True, "kept_file_id": plan["keeper"]["file_id"],
            "move_playlist_entries": plan["move"], "copies": _plan_rows(plan)}


def _move_playlist_entries(plan: dict) -> list:
    """point each removable copy's entries at the kept copy, before any file
    moves. a copy whose entries did not all move stays, protected. returns
    what moved"""
    moving = [f for f in plan["removable"] if f.get("playlist_moves")]
    if not moving:
        return []
    from core.library.playlist_membership import _active_server_and_client, clear_cache
    from core.sync.playlist_entry_move import move_entries, server_playlists
    server, client = _active_server_and_client()
    if str(server or "").lower() != str(plan["server_source"] or "").lower():
        server, client = None, None
    listing = server_playlists(client) if client is not None else []
    keeper = plan["keeper"]
    done = []
    for f in moving:
        outcome = move_entries(str(server or ""), client, f["playlist_moves"],
                               f["server_item"], keeper["server_item"], playlists=listing)
        if outcome["moved"]:
            done.append({"file_id": f["file_id"], "playlists": outcome["moved"]})
        if outcome["failed"] or outcome["skipped"]:
            reasons = outcome["failed"] + outcome["skipped"]
            logger.warning("Keep Best: playlist entries of %s not moved (%s); the copy stays",
                           f["path"], "; ".join(f"{t}: {why}" for t, why in reasons))
            f["playlists_blocked"] = "move_failed"
            f["playlist_move_errors"] = [{"playlist": t, "error": why} for t, why in reasons]
            f["protected_reasons"] = [*f["protected_reasons"], "playlist_reference"]
    if done:
        clear_cache()
    plan["removable"] = [f for f in plan["removable"] if "playlist_reference" not in f["protected_reasons"]]
    return done


def apply_keep_best(database, review: dict, *, config_manager=None, transfer_folder: str,
                    approved: bool = False, keep_file_id=None, confirm_recording: bool = False,
                    playlist_membership=None, server_source=None,
                    move_playlist_entries=None, require_removal: bool = False) -> dict:
    """Apply a reviewed native group; legacy IDs and stale payloads fail closed.

    ``move_playlist_entries`` (#2172): None follows the job setting. When on,
    a copy in playlists the kept copy is not in has those entries pointed
    at the kept copy before it goes.

    ``require_removal`` (#2179, bulk runs): a plan that removes nothing is
    not a success. it returns ``needs_you`` with the reason, so the finding
    stays open instead of resolving like a dismiss"""
    from core.library.deleted_quarantine import quarantine_mover
    from core.library2.file_delete import delete_files_journaled

    if approved is not True:
        return {"success": False, "error": "Keep Best requires approval"}
    try:
        plan = _keep_best_plan(
            database, review, config_manager=config_manager, keep_file_id=keep_file_id,
            confirm_recording=confirm_recording, move=move_playlist_entries,
            playlist_membership=playlist_membership, server_source=server_source)
    except NeedsRecordingConfirmation as exc:
        return {"success": False, "error": str(exc), "needs_you": NEEDS_SAME_RECORDING}
    except StaleReview as exc:
        return {"success": False, "stale": True, "error": str(exc)}
    except (KeyError, TypeError, ValueError, DuplicateRelationshipError) as exc:
        return {"success": False, "error": str(exc)}
    files, keeper, load = plan["files"], plan["keeper"], plan["load"]
    if require_removal and not plan["removable"]:
        reason = _live_blocker(plan)
        return {"success": False, "needs_you": reason, "error": NEEDS_YOU_WORDS[reason]}
    moved_entries = _move_playlist_entries(plan)
    if moved_entries:
        _repoint_sync_cache(database, plan, moved_entries)
    removable = plan["removable"]
    if require_removal and not removable:
        # every entry move failed: the copies stay, and the finding with them
        return {"success": False, "needs_you": NEEDS_PROTECTED, "playlist_moves": moved_entries,
                "error": "Needs you: the playlist entries could not be moved to the kept copy, "
                         "so every copy stays. Open the finding to see which playlist."}
    try:
        # a copy that stayed (its playlist entries did not move) is not linked
        links = _recording_links(database, keeper, removable, confirm_recording)
    except (ValueError, DuplicateRelationshipError) as exc:
        return {"success": False, "error": str(exc)}

    operations = []
    moved = []
    mover = quarantine_mover(transfer_folder, "native_duplicate_detector")
    fresh = {}
    for f in removable:
        # Re-read protection facts once, right before the first physical move.
        # A playlist mapping, hand tag or shared reference added after scan wins.
        def guarded_move(path, file=f):
            if "files" not in fresh:
                fresh["files"] = load()
                if fresh["files"].get(keeper["file_id"]):
                    # the same playlist rules as the plan: a copy whose
                    # playlists the keeper covers is not protected by them
                    settle_playlists(list(fresh["files"].values()),
                                     fresh["files"][keeper["file_id"]], move=plan["move"])
            lookup = fresh["files"]
            now = lookup.get(file["file_id"])
            kept = lookup.get(keeper["file_id"])
            if not now or now["snapshot"] != file["snapshot"] or now["protected_reasons"]:
                raise ValueError("Duplicate gained protection or changed before removal")
            if not kept or kept["snapshot"] != keeper["snapshot"] or not os.path.isfile(kept["resolved_path"]):
                raise ValueError("Keeper changed before removal")
            mover(path)
        outcome = delete_files_journaled(
            database, targets=[{"path": f["resolved_path"], "stored_path": f["path"],
                                "file_ids": [f["file_id"]], "track_ids": [f["track_id"]]}],
            entity_type="albums", entity_id=int(f["album_id"]), actor="repair:native_duplicate_detector",
            actor_profile_id=f.get("owner_profile_id"), config_manager=config_manager,
            unlink=guarded_move, mode="quarantine",
        )
        operations.append(outcome["operation_id"])
        if outcome["failed"]:
            rollback = _rollback_moves(database, moved, transfer_folder)
            return {"success": False, "error": _quarantine_failure(outcome["failed"], rollback),
                    "failed": outcome["failed"],
                    "rollback": rollback, "operation_ids": operations}
        moved.append(f)
    try:
        with closing(database._get_connection()) as conn:
            for source, target in links:
                validate_duplicate_pair(conn, source, target, confirmed_recording=confirm_recording)
                conn.execute("UPDATE lib2_tracks SET canonical_track_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (target, source))
            conn.commit()
    except Exception as exc:
        rollback = _rollback_moves(database, moved, transfer_folder)
        return {"success": False, "error": str(exc), "rollback": rollback, "operation_ids": operations}
    protected = [{"file_id": f["file_id"], "reasons": f["protected_reasons"]} for f in files
                 if f["file_id"] != keeper["file_id"] and f["protected_reasons"]]
    return {
        "success": True, "action": "keep_best", "kept_file_id": keeper["file_id"],
        "kept_track_id": keeper["track_id"], "removed_file_ids": [f["file_id"] for f in moved],
        "protected_files": protected, "operation_ids": operations,
        # The journal has already retired exactly the removed rows. The
        # generic worker's single-file deletion flag would also retire the
        # keeper named by this multi-file finding, so report concrete IDs and
        # recompute ownership/wanted state without repeating retirement.
        "library_v2_recompute_wanted": bool(moved), "track_ids": sorted({f["track_id"] for f in files}),
        "playlist_moves": moved_entries,
        "message": f"Kept selected copy; quarantined {len(moved)} redundant file(s), preserved {len(protected)} protected copy/copies"
                   + (f"; moved {sum(len(m['playlists']) for m in moved_entries)} playlist entr"
                      f"{'y' if sum(len(m['playlists']) for m in moved_entries) == 1 else 'ies'} to the kept copy"
                      if moved_entries else ""),
    }


__all__ = ["apply_keep_best", "find_duplicate_candidates", "preview_keep_best",
           "keep_best_blockers", "keep_best_summary", "NEEDS_YOU_SQL", "NEEDS_YOU_WORDS",
           "DEFAULT_SETTINGS", "REVIEW_SCHEMA"]
