"""Retag an album's files to the edition pinned for it.

Pinning an edition (Other versions, a manual album match, an approved edition
review) changed the database only. The files kept the old release's tags:
its MusicBrainz release id, track and disc numbers, disc count, date, label
and barcode. Plex, Jellyfin, Navidrome and every other tool read the files,
so they went on showing the old edition.

This writes the pinned release into the files, after a preview the admin
confirms:

* each file is matched to a track of the new release by its recording
  (MusicBrainz recording id, then ISRC), then by disc and track number with
  the title agreeing, then by a title only one track on each side has. never
  by position alone. a file that can't be placed surely is left alone and
  listed, and so is one whose recording is another one on the new release.
* the release tags the new edition has are written, and the old release's
  ones it doesn't have (a barcode, a label, a catalogue number) come out.
* a file in a read-only folder, outside the library, in a download or
  recycle folder, hand-tagged, or held by another writer is skipped and the
  preview says why. a file that changed after the preview is not written.
* every write goes in the filled-tags history (``lib2_tag_fills``), so a
  file or the whole run can be undone from Tools like any other tag write.
* the database follows: the default edition gets the new positions, track
  count, disc count and date, so the tag check agrees with the files instead
  of filing them as wrong and writing the old numbers back.

The work is split so no database write lock is held across file I/O: reads
in one short read, the file reads and writes with no connection open, and
each database write its own short transaction.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import closing
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.edition_retag")

#: the numbers of a track's place on a release
POSITION_FIELDS = ("track_number", "total_tracks", "disc_number", "total_discs")

#: what each field is called in the preview
_LABELS = {
    "track_number": "Track", "total_tracks": "Tracks on disc", "disc_number": "Disc",
    "total_discs": "Discs", "year": "Date",
    "MUSICBRAINZ_RELEASE_ID": "MusicBrainz release", "MUSICBRAINZ_RELEASEGROUPID": "MusicBrainz release group",
    "MUSICBRAINZ_ALBUMCOMMENT": "Release comment", "MUSICBRAINZ_RELEASETRACKID": "MusicBrainz release track",
    "RELEASETYPE": "Release type", "RELEASESTATUS": "Release status", "RELEASECOUNTRY": "Country",
    "BARCODE": "Barcode", "CATALOGNUMBER": "Catalogue number", "LABEL": "Label", "MEDIA": "Media",
    "ASIN": "ASIN", "SCRIPT": "Script", "ORIGINALDATE": "Original date", "ORIGINALYEAR": "Original year",
}

#: why a file was left alone, in the words the preview shows
SKIP_REASONS = {
    "read_only": "in a read-only folder",
    "outside_library": "outside your library folders",
    "in_progress": "in a download folder or being written by something else",
    "recycled": "in the recycle bin",
    "hand_tagged": "hand-tagged, so its tags are yours",
    "missing": "not on disk",
    "unsupported": "a format SoulSync doesn't tag",
    "unreadable": "its tags couldn't be read",
    "changed": "changed since the preview",
}

_RELEASE_CACHE_KEY = "edition_retag_release"

#: the album's first release: the same on every edition. a release whose
#: release group has no first-release-date on MusicBrainz says nothing about
#: it, so the date the file has stays; one that has a date still replaces it
ALBUM_DATE_TAGS = ("ORIGINALDATE", "ORIGINALYEAR")

#: the release tags that name one pressing. switching to another source's
#: edition takes these out when nothing in the library points at that
#: MusicBrainz release; the release group, its type and original date are
#: the same album on every edition and stay
PRESSING_TAGS = ("MUSICBRAINZ_RELEASE_ID", "MUSICBRAINZ_ALBUMCOMMENT", "MUSICBRAINZ_RELEASETRACKID",
                 "RELEASESTATUS", "RELEASECOUNTRY", "BARCODE", "CATALOGNUMBER", "LABEL", "MEDIA",
                 "ASIN", "SCRIPT")


class EditionRetagError(ValueError):
    """The album or release can't be retagged; the message says why."""


# ── the release ──────────────────────────────────────────────────────────────

def _int(value: Any) -> Optional[int]:
    try:
        number = int(str(value).strip().split("/")[0])
    except (TypeError, ValueError, AttributeError):
        return None
    return number if number > 0 else None


def _mb_release(release_id: str) -> Optional[Dict[str, Any]]:
    from core.metadata.registry import get_musicbrainz_client
    client = get_musicbrainz_client()
    raw = getattr(client, "_client", None) or client
    if raw is None or not hasattr(raw, "get_release"):
        return None
    return raw.get_release(release_id, includes=[
        "release-groups", "labels", "media", "artist-credits", "recordings", "isrcs"])


def release_from_musicbrainz(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A MusicBrainz release, shaped for the matcher and the writer."""
    from core.metadata.musicbrainz_tags import RELEASE_TAGS, release_tags
    if not isinstance(payload, dict) or not payload.get("id"):
        return None
    tracks = []
    media = [m for m in payload.get("media") or [] if isinstance(m, dict)]
    for index, medium in enumerate(media):
        disc = _int(medium.get("position")) or index + 1
        for track in medium.get("tracks") or []:
            recording = track.get("recording") or {}
            tracks.append({
                "id": track.get("id"),
                "title": track.get("title") or recording.get("title") or "",
                "track_number": _int(track.get("position")) or _int(track.get("number")),
                "disc_number": disc,
                "duration_ms": _int(track.get("length")) or _int(recording.get("length")),
                "recording_id": recording.get("id"),
                "isrcs": [str(i).upper() for i in recording.get("isrcs") or [] if i],
            })
    tags = {key: value for key, value in release_tags(payload).items() if key in RELEASE_TAGS}
    return {"source": "musicbrainz", "release_id": str(payload["id"]),
            "title": payload.get("title") or "", "date": payload.get("date") or "",
            "tracks": tracks, "tags": tags,
            "facts": {"barcode": payload.get("barcode") or None,
                      "country": payload.get("country") or None,
                      "status": (payload.get("status") or "").lower() or None,
                      "label": ", ".join((tags.get("LABEL") or [])) or None}}


def release_from_tracklist(source: str, release_id: str, tracks: List[Dict[str, Any]],
                           facts: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Another source's release: its tracklist and its date. No recording ids,
    so files are placed by number and title."""
    if not tracks:
        return None
    shaped = [{"id": t.get("id"), "title": t.get("name") or t.get("title") or "",
               "track_number": _int(t.get("track_number")), "disc_number": _int(t.get("disc_number")) or 1,
               "duration_ms": _int(t.get("duration_ms")), "recording_id": None,
               "isrcs": [str(t["isrc"]).upper()] if t.get("isrc") else []} for t in tracks]
    return {"source": source, "release_id": str(release_id), "title": (facts or {}).get("title") or "",
            "date": (facts or {}).get("date") or "", "tracks": shaped, "tags": {}, "facts": {}}


def fetch_release(source: str, release_id: str) -> Optional[Dict[str, Any]]:
    """The release the album is being pinned to, from its source. Cached an
    hour so the write reads the same release the preview showed."""
    from core.library2.album_versions import _cached

    source = str(source or "").strip().lower()
    release_id = str(release_id or "").strip()
    if not source or not release_id:
        return None

    def fetch():
        if source == "musicbrainz":
            return release_from_musicbrainz(_mb_release(release_id))
        from core.imports.reassign_service import target_tracks
        from core.library2.album_versions import fetch_release_facts
        tracks = target_tracks(source, release_id)
        if not tracks:
            return None
        try:
            facts = fetch_release_facts(source, release_id) or {}
        except Exception as exc:  # noqa: BLE001 - the numbers stand without a date
            logger.debug("no facts for %s release %s: %s", source, release_id, exc)
            facts = {}
        return release_from_tracklist(source, release_id, tracks, facts)

    return _cached((_RELEASE_CACHE_KEY, source, release_id), fetch)


def _disc_totals(release: Dict[str, Any]) -> Tuple[Dict[int, int], int]:
    per_disc: Dict[int, int] = {}
    for track in release["tracks"]:
        disc = track.get("disc_number") or 1
        per_disc[disc] = per_disc.get(disc, 0) + 1
    return per_disc, len(per_disc)


def release_token(release: Dict[str, Any]) -> str:
    """Changes when the release the preview showed is not the one written."""
    body = json.dumps({k: release.get(k) for k in ("source", "release_id", "date", "tracks", "tags")},
                      sort_keys=True, default=str)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]


# ── matching files to the release ────────────────────────────────────────────

def _title_agrees(local: Any, target: Any) -> bool:
    """Two titles name the same song: equal once the guest credit is off, one
    a cut-short or version-tailed form of the other, or close enough. A
    title that names no song ("Track 2") never agrees."""
    from core.imports.reassign_album import (
        TITLE_MATCH_FLOOR, _song_similarity, _without_edition_words, is_placeholder_title, song_key,
    )
    if is_placeholder_title(local) or is_placeholder_title(target):
        return False
    left, right = song_key(local), song_key(target)
    if left == right:
        return True
    left_core, right_core = _without_edition_words(left), _without_edition_words(right)
    if left_core and right_core and (left_core == right_core or left_core.startswith(right_core + " ")
                                     or right_core.startswith(left_core + " ")):
        return True
    return _song_similarity(local, target) >= TITLE_MATCH_FLOOR


def match_tracks(locals_: List[Dict[str, Any]], targets: List[Dict[str, Any]]
                 ) -> Tuple[Dict[Any, Tuple[int, str]], Dict[Any, str]]:
    """Place each local track on one release track, surest first.

    1. the recording: the same MusicBrainz recording id, then the same ISRC,
       each only where it names one track on each side.
    2. the place: the same disc and track number, the titles agreeing and the
       lengths not another song's.
    3. the title: the only track with this song's name on each side, the
       lengths agreeing.

    A track whose recording id is known on both sides and differs is another
    recording (a remaster, a live take) and is never placed by number or name.

    Returns ``({local id: (target index, matched_by)}, {local id: reason})``.
    """
    from core.imports.reassign_album import durations_disagree, is_placeholder_title, song_key

    placed: Dict[Any, Tuple[int, str]] = {}
    claimed: set = set()

    def unique(key_of, kind):
        sides: Dict[str, Tuple[List[Any], List[int]]] = {}
        for local in locals_:
            if local["id"] in placed:
                continue
            for key in key_of(local, True):
                sides.setdefault(key, ([], []))[0].append(local["id"])
        for index, target in enumerate(targets):
            if index in claimed:
                continue
            for key in key_of(target, False):
                sides.setdefault(key, ([], []))[1].append(index)
        for local_ids, target_ids in sides.values():
            if len(set(local_ids)) == 1 and len(set(target_ids)) == 1:
                local_id, index = local_ids[0], target_ids[0]
                if local_id not in placed and index not in claimed:
                    placed[local_id] = (index, kind)
                    claimed.add(index)

    unique(lambda row, is_local: [row["recording_id"]] if row.get("recording_id") else [], "recording")
    unique(lambda row, is_local: (row.get("isrcs") or []), "isrc")

    def other_recording(local, target):
        return bool(local.get("recording_id") and target.get("recording_id")
                    and local["recording_id"] != target["recording_id"])

    many_discs = len({t.get("disc_number") or 1 for t in targets}) > 1
    for local in locals_:
        if local["id"] in placed or not local.get("track_number"):
            continue
        disc = local.get("disc_number")
        if disc is None and many_discs:
            continue   # number 3 of which disc: not a place
        disc = disc or 1
        slots = [i for i, t in enumerate(targets) if i not in claimed
                 and (t.get("disc_number") or 1) == disc and t.get("track_number") == local["track_number"]]
        if len(slots) != 1:
            continue
        target = targets[slots[0]]
        if other_recording(local, target) or not _title_agrees(local["title"], target["title"]):
            continue
        if durations_disagree(local.get("duration"), target.get("duration_ms")):
            continue
        placed[local["id"]] = (slots[0], "position")
        claimed.add(slots[0])

    def title_keys(row, is_local):
        title = row["title"]
        if is_placeholder_title(title):
            return []
        return [song_key(title)]

    before = dict(placed)
    unique(title_keys, "title")
    for local_id, (index, kind) in list(placed.items()):
        if local_id in before or kind != "title":
            continue
        local = next(row for row in locals_ if row["id"] == local_id)
        target = targets[index]
        if other_recording(local, target) or durations_disagree(local.get("duration"), target.get("duration_ms")):
            del placed[local_id]
            claimed.discard(index)

    reasons: Dict[Any, str] = {}
    for local in locals_:
        if local["id"] in placed:
            continue
        clash = local.get("recording_id") and any(
            t.get("recording_id") and t["recording_id"] != local["recording_id"]
            and _title_agrees(local["title"], t["title"]) for t in targets)
        reasons[local["id"]] = ("a different recording of this song is on this version" if clash
                                else "no surely matching track on this version")
    return placed, reasons


# ── the album and its files ──────────────────────────────────────────────────

def _album_row(conn, album_id: int):
    return conn.execute("SELECT * FROM lib2_albums WHERE id=?", (int(album_id),)).fetchone()


def _pinned(album) -> Optional[Tuple[str, str]]:
    from core.library2.editions import _canonical_pin
    return _canonical_pin(album)


def _expected_ids(album, source: str, release_id: str) -> Dict[str, str]:
    """The release ids the album stands for once ``source`` names ``release_id``."""
    from core.library2.editions import _album_own_ids
    ids = _album_own_ids(album)
    ids[source] = release_id
    return ids


def _local_tracks(conn, album_id: int) -> List[Dict[str, Any]]:
    """The album's tracks with files in the library being worked on, each
    with every file a tag write reaches."""
    from core.library2.sql_util import owner_clause
    rows = conn.execute(
        f"""SELECT t.id, t.title, t.track_number, t.disc_number, t.duration, t.musicbrainz_id, t.isrc,
                   f.id AS file_id, f.path
              FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id = t.id
             WHERE t.album_id = ? AND f.path IS NOT NULL AND f.path <> ''
               AND COALESCE(f.file_state,'active') NOT IN ('missing_confirmed','deleted','quarantined')
               {owner_clause(column='f.owner_profile_id')}
             ORDER BY COALESCE(t.disc_number,1), t.track_number, t.id, f.is_primary DESC, f.id""",
        (int(album_id),)).fetchall()
    tracks: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        track = tracks.setdefault(int(row["id"]), {
            "id": int(row["id"]), "title": row["title"] or "", "track_number": row["track_number"],
            "disc_number": row["disc_number"], "duration": row["duration"],
            "recording_id": row["musicbrainz_id"] or None,
            "isrcs": [str(row["isrc"]).upper()] if row["isrc"] else [], "files": []})
        track["files"].append({"id": int(row["file_id"]), "path": row["path"]})
    return list(tracks.values())


def _held_fields(conn, album_id: int, track_ids: Iterable[int]) -> Tuple[Dict[int, set], set]:
    """Fields a person set by hand: a track's number, the album's year."""
    from core.library2.metadata_overrides import get_field_overrides, get_field_overrides_many
    try:
        album = get_field_overrides(conn, entity_type="release_group", entity_id=int(album_id))
        tracks = get_field_overrides_many(conn, entity_type="track", entity_ids=list(track_ids))
    except Exception:  # noqa: BLE001 - no override table: nothing is hand-set
        return {}, set()
    held_tracks = {int(tid): {f for f in ("track_number", "disc_number") if f in fields}
                   for tid, fields in tracks.items()}
    held_album = {"year"} if ("year" in album or "release_date" in album) else set()
    return held_tracks, held_album


def _library_roots(conn, config) -> List[str]:
    """The library's folders: the shared one, the configured music paths and
    each profile's own, real paths with a trailing separator."""
    folders = []
    for key in ("soulseek.transfer_path", "library.music_paths"):
        try:
            value = config.get(key, "")
        except Exception:  # noqa: BLE001
            value = ""
        for item in (value if isinstance(value, (list, tuple)) else [value]):
            if isinstance(item, str) and item.strip():
                folders.append(item.strip())
    try:
        folders += [r[0] for r in conn.execute("SELECT prefix FROM lib2_library_roots")]
    except Exception as exc:  # noqa: BLE001 - no roots table yet
        logger.debug("no library roots table: %s", exc)
    out = []
    for folder in folders:
        real = os.path.realpath(os.path.expanduser(folder)).rstrip("\\/") + os.sep
        if real not in out:
            out.append(real)
    return out


def _inside(path: str, folders: Iterable[str]) -> bool:
    real = os.path.normcase(os.path.realpath(path))
    return any(real.startswith(os.path.normcase(folder)) for folder in folders)


def file_guard(path: Optional[str], *, roots: List[str], working: List[str],
               hand_tagged: Callable[[str], bool], stored: Optional[str] = None) -> Optional[str]:
    """Why this file must not be written, or None. Checked at preview and
    again right before the write."""
    from core.library import read_only
    from core.library.path_resolver import is_deleted_quarantine_path
    from core.tag_writer import SUPPORTED_EXTENSIONS

    if is_deleted_quarantine_path(stored) or (path and (
            is_deleted_quarantine_path(path) or is_deleted_quarantine_path(os.path.realpath(path)))):
        return "recycled"
    if not path or not os.path.isfile(path):
        return "missing"
    if read_only.is_read_only(path) or read_only.is_read_only(os.path.realpath(path)):
        return "read_only"
    if not roots or not _inside(path, roots):
        return "outside_library"
    if working and _inside(path, working):
        return "in_progress"
    if hand_tagged(path):
        return "hand_tagged"
    if os.path.splitext(path)[1].lower() not in SUPPORTED_EXTENSIONS:
        return "unsupported"
    if not (os.access(path, os.W_OK) and os.access(os.path.dirname(path) or ".", os.W_OK)):
        return "read_only"
    return None


# ── what each file gets ──────────────────────────────────────────────────────

def _date_change(existing: Any, new: Any) -> Optional[str]:
    """The date to write, or None when the file's already agrees. A file
    that only gives the year keeps that when the year is the same."""
    from core.tag_writer import _normalize_date_str
    from core.library2.retag import _date_only
    new = str(_date_only(new) or "").strip()
    if not new:
        return None
    old = str(existing or "").strip()
    if _normalize_date_str(old) == _normalize_date_str(new):
        return None
    if len(old) == 4 and old == new[:4]:
        return None
    return new


def _text(values: Any) -> str:
    if isinstance(values, (list, tuple)):
        return ", ".join(str(v) for v in values if v not in (None, ""))
    return "" if values in (None, "") else str(values)


def _same_value(current: List[str], wanted: Any) -> bool:
    from core.tag_writer import _normalize_for_compare
    wanted_list = [str(v) for v in (wanted if isinstance(wanted, (list, tuple)) else [wanted])
                   if v not in (None, "")]
    return ([_normalize_for_compare(v) for v in current]
            == [_normalize_for_compare(v) for v in wanted_list])


def _tag_enabled(config, tag: str) -> bool:
    from core.metadata.source import SOURCE_TAG_CONFIG
    setting = SOURCE_TAG_CONFIG.get(tag)
    try:
        return not setting or config.get(setting, True) is not False
    except Exception:  # noqa: BLE001
        return True


def _release_tags_for(release: Dict[str, Any], album, target: Dict[str, Any], config
                      ) -> Tuple[Dict[str, Any], List[str], Optional[str]]:
    """(tags to write, release tags to take out, a note) for one file.

    A MusicBrainz release brings its own release tags and the old ones it
    lacks come out. Another source brings its album id; the MusicBrainz
    release tags come out only when the library holds no MusicBrainz release
    for the album (they name a pressing nothing points at any more), and are
    left with a note when it holds another one."""
    from core.metadata.musicbrainz_tags import RELEASE_TAGS
    from core.imports.context import get_source_tag_names

    source = release["source"]
    try:
        mb_on = config.get("musicbrainz.embed_tags", True) is not False
    except Exception:  # noqa: BLE001
        mb_on = True
    write: Dict[str, Any] = {}
    clear: List[str] = []
    note = None
    if source == "musicbrainz":
        if mb_on:
            wanted = dict(release["tags"])
            if target.get("id"):
                wanted["MUSICBRAINZ_RELEASETRACKID"] = target["id"]
            for tag in RELEASE_TAGS:
                if not _tag_enabled(config, tag):
                    continue
                if tag in wanted:
                    write[tag] = wanted[tag]
                elif tag not in ALBUM_DATE_TAGS:
                    clear.append(tag)
        return write, clear, note
    album_tag = get_source_tag_names(source).get("album")
    try:
        source_on = config.get(f"{source}.embed_tags", True) is not False
    except Exception:  # noqa: BLE001
        source_on = True
    if album_tag and source_on and _tag_enabled(config, album_tag):
        write[album_tag] = release["release_id"]
    expected_mb = _expected_ids(album, source, release["release_id"]).get("musicbrainz")
    if mb_on:
        if expected_mb:
            note = "musicbrainz_kept"
        else:
            clear.extend(tag for tag in PRESSING_TAGS if _tag_enabled(config, tag))
    return write, clear, note


def _file_changes(audio, wanted: Dict[str, Any], clear: List[str]) -> List[Dict[str, Any]]:
    """old -> new for every field that would change in this file."""
    from core.tag_writer import read_tag_values
    rows = []
    for key, value in wanted.items():
        current = read_tag_values(audio, key)
        if key == "year":
            new = _date_change(current[0] if current else None, value)
            if new is None:
                continue
            value = new
        elif key in POSITION_FIELDS:
            if current and _int(current[0]) == _int(value):
                continue
        elif _same_value(current, value):
            continue
        row = {"key": key, "label": _LABELS.get(key, key), "before": _text(current), "after": _text(value)}
        if len(current) > 1:
            row["before_values"] = current
        if isinstance(value, (list, tuple)) and len(value) > 1:
            row["after_values"] = [str(v) for v in value]
        rows.append(row)
    for key in clear:
        current = read_tag_values(audio, key)
        if current:
            row = {"key": key, "label": _LABELS.get(key, key), "before": _text(current), "after": ""}
            if len(current) > 1:
                row["before_values"] = current
            rows.append(row)
    return rows


def _file_token(file_id: int, stored: str, path: str, changes: List[Dict[str, Any]]) -> str:
    try:
        stat = os.stat(path)
        shape = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        shape = (None, None)
    body = json.dumps([file_id, stored, shape, [(c["key"], c["before"], c["after"]) for c in changes]],
                      default=str)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:20]


def _config(config=None):
    if config is not None:
        return config
    from core.metadata.common import get_config_manager
    return get_config_manager()


def plan(database, album_id: int, *, source: Optional[str] = None, release_id: Optional[str] = None,
         config=None, fetch: Optional[Callable[[str, str], Optional[Dict[str, Any]]]] = None
         ) -> Dict[str, Any]:
    """What retagging the album's files to a release would change, per file.

    Without ``source``/``release_id`` the album's pinned release. Writes
    nothing. Raises :class:`EditionRetagError` when there is nothing to plan
    against."""
    from mutagen import File as MutagenFile
    from core.library2 import locks
    from core.library2.paths import resolve_lib2_path
    from core.library2.tag_fill import _working_folders
    from core.library2.validation import album_is_hand_tagged
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path

    config = _config(config)
    with closing(database._get_connection()) as conn:
        album = _album_row(conn, album_id)
        if album is None:
            raise EditionRetagError("That album is gone")
        if source is None or release_id is None:
            pin = _pinned(album)
            if not pin:
                raise EditionRetagError("Pick a version for this album first")
            source, release_id = pin
        source, release_id = str(source).strip().lower(), str(release_id).strip()
        locals_ = _local_tracks(conn, album_id)
        held_tracks, held_album = _held_fields(conn, album_id, [t["id"] for t in locals_])
        whole_album_hand_tagged = bool(locals_) and album_is_hand_tagged(conn, locals_[0]["id"])
        roots = _library_roots(conn, config)
        tag_locked = "tags" in locks.scopes_for("album", int(album_id), conn)
    release = (fetch or fetch_release)(source, release_id)
    if not release or not release.get("tracks"):
        raise EditionRetagError("Couldn't read that version's tracklist")
    working = _working_folders(config)
    keys = hand_tagged_path_keys(database)

    def hand_tagged(path):
        return whole_album_hand_tagged or is_hand_tagged_path(path, keys)

    targets = release["tracks"]
    per_disc, disc_count = _disc_totals(release)
    placed, reasons = match_tracks(locals_, targets)
    files: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    unchanged = 0
    notes = set()
    for local in locals_:
        names = [os.path.basename(str(f["path"]).replace("\\", "/")) for f in local["files"]]
        if local["id"] not in placed:
            unmatched.append({"track_id": local["id"], "title": local["title"], "files": names,
                              "reason": reasons.get(local["id"])})
            continue
        index, matched_by = placed[local["id"]]
        target = targets[index]
        disc = target.get("disc_number") or 1
        wanted: Dict[str, Any] = {}
        held = held_tracks.get(local["id"], set())
        if target.get("track_number") and "track_number" not in held:
            wanted["track_number"] = target["track_number"]
            wanted["total_tracks"] = per_disc.get(disc)
        if "disc_number" not in held:
            wanted["disc_number"] = disc
            wanted["total_discs"] = disc_count
        if held:
            notes.add("hand_set_numbers")
        if release.get("date") and not held_album:
            wanted["year"] = release["date"]
        elif held_album and release.get("date"):
            notes.add("hand_set_year")
        tags, clear, note = _release_tags_for(release, album, target, config)
        wanted.update(tags)
        if note:
            notes.add(note)
        for file in local["files"]:
            name = os.path.basename(str(file["path"]).replace("\\", "/"))
            path = resolve_lib2_path(file["path"], config)
            reason = file_guard(path, roots=roots, working=working, hand_tagged=hand_tagged,
                                stored=file["path"])
            if reason:
                skipped.append({"file_id": file["id"], "track_id": local["id"], "name": name,
                                "reason": reason, "why": SKIP_REASONS[reason]})
                continue
            try:
                audio = MutagenFile(path)
                if audio is None:
                    raise ValueError("not an audio file")
                changes = _file_changes(audio, wanted, clear)
            except Exception as exc:  # noqa: BLE001 - one bad file never stops the album
                logger.debug("edition retag could not read %s: %s", path, exc)
                skipped.append({"file_id": file["id"], "track_id": local["id"], "name": name,
                                "reason": "unreadable", "why": SKIP_REASONS["unreadable"]})
                continue
            if not changes:
                unchanged += 1
                continue
            files.append({
                "file_id": file["id"], "track_id": local["id"], "name": name, "path": file["path"],
                "title": local["title"], "matched_by": matched_by,
                "target": {"title": target["title"], "track_number": target.get("track_number"),
                           "disc_number": disc},
                "changes": changes, "token": _file_token(file["id"], file["path"], path, changes)})
    return {
        "album_id": int(album_id), "source": source, "release_id": release_id,
        "release_title": release.get("title") or "", "release_date": release.get("date") or "",
        "track_count": len(targets), "disc_count": disc_count,
        "release_token": release_token(release),
        "files": files, "skipped": skipped, "unmatched": unmatched, "unchanged": unchanged,
        "matched": len(placed), "owned": len(locals_),
        "hand_tagged": whole_album_hand_tagged, "tags_locked": tag_locked,
        "notes": sorted(notes),
        "_release": release, "_placed": placed,
    }


def public_plan(result: Dict[str, Any]) -> Dict[str, Any]:
    """The plan without what only the write needs."""
    return {k: v for k, v in result.items() if not k.startswith("_")}


# ── the write ────────────────────────────────────────────────────────────────

def bind_edition(database, album_id: int, result: Dict[str, Any]) -> int:
    """Put the release's facts on the album's default edition, one short
    transaction: each placed track's position, the track and disc count, the
    date and, from MusicBrainz, barcode, label, country and status. A number
    set by hand stays. Returns the release tracks moved."""
    from core.library2.editions import ensure_release_track
    release, placed = result["_release"], result["_placed"]
    per_disc, disc_count = _disc_totals(release)
    moved = 0
    with closing(database._get_connection()) as conn:
        album = _album_row(conn, album_id)
        if album is None or _pinned(album) != (result["source"], result["release_id"]):
            return 0
        edition = conn.execute("SELECT * FROM lib2_release_editions WHERE release_group_id=? AND is_default=1",
                               (int(album_id),)).fetchone()
        if edition is None:
            return 0
        held_tracks, held_album = _held_fields(conn, album_id, list(placed))
        others = {(int(r[1] or 1), int(r[2])): int(r[0]) for r in conn.execute(
            "SELECT id, disc_number, track_number FROM lib2_tracks WHERE album_id=? AND track_number IS NOT NULL",
            (int(album_id),))}
        cursor = conn.cursor()
        for track_id, (index, _kind) in placed.items():
            target = release["tracks"][index]
            if held_tracks.get(int(track_id)) or not target.get("track_number"):
                continue
            number, disc = int(target["track_number"]), int(target.get("disc_number") or 1)
            row = conn.execute("SELECT track_number, disc_number FROM lib2_release_tracks"
                               " WHERE release_edition_id=? AND track_id=?",
                               (edition["id"], int(track_id))).fetchone()
            if row is None:
                track_row = conn.execute(
                    "SELECT id, album_id, title, duration, isrc, musicbrainz_id, spotify_id, disc_number,"
                    " track_number FROM lib2_tracks WHERE id=?", (int(track_id),)).fetchone()
                if track_row is not None:
                    ensure_release_track(cursor, track_row, int(edition["id"]))
                    row = (track_row["track_number"], track_row["disc_number"])
            if row is not None and (row[0], row[1] or 1) != (number, disc):
                cursor.execute("UPDATE lib2_release_tracks SET track_number=?, disc_number=?"
                               " WHERE release_edition_id=? AND track_id=?",
                               (number, disc, edition["id"], int(track_id)))
                moved += 1
            holder = others.get((disc, number))
            if holder is None or holder == int(track_id) or holder in placed:
                current = conn.execute("SELECT track_number, disc_number FROM lib2_tracks WHERE id=?",
                                       (int(track_id),)).fetchone()
                if current is not None and (current[0], current[1] or 1) != (number, disc):
                    cursor.execute("UPDATE lib2_tracks SET track_number=?, disc_number=?,"
                                   " updated_at=CURRENT_TIMESTAMP WHERE id=?", (number, disc, int(track_id)))
        sets = {"track_count": len(release["tracks"]), "disc_count": disc_count}
        if release.get("date") and not held_album:
            sets["release_date"] = release["date"]
        for column, value in (release.get("facts") or {}).items():
            if value:
                sets[column] = value
        changed = {k: v for k, v in sets.items() if edition[k] != v}
        if changed:
            cursor.execute(f"UPDATE lib2_release_editions SET {', '.join(f'{k}=?' for k in changed)},"
                           " updated_at=CURRENT_TIMESTAMP WHERE id=?", (*changed.values(), edition["id"]))
        if not album["canonical_track_count"]:
            cursor.execute("UPDATE lib2_albums SET canonical_track_count=? WHERE id=?",
                           (len(release["tracks"]), int(album_id)))
        conn.commit()
    return moved


def apply(database, album_id: int, *, release_token_: str, tokens: Iterable[str], config=None,
          fetch=None, progress: Optional[Callable[[int, int], None]] = None,
          should_stop: Optional[Callable[[], bool]] = None, batch_id: Optional[str] = None
          ) -> Dict[str, Any]:
    """Write the pinned release into the files the admin confirmed.

    Plans again from the album's pin: a release that changed since the
    preview writes nothing, and a file whose plan changed (its tags, its
    size, its time) is skipped. Each write is kept in the filled-tags history
    under one run, so the run can be undone."""
    from mutagen import File as MutagenFile
    from core.library2 import tag_fill
    from core.library2.paths import resolve_lib2_path
    from core.library2.retag import _persist_file_tags
    from core.library2.tag_fill import _working_folders
    from core.metadata.common import get_file_lock
    from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path
    from core.tag_writer import read_tag_values, write_tag_fields

    config = _config(config)
    result = plan(database, album_id, config=config, fetch=fetch)
    if result["release_token"] != release_token_:
        raise EditionRetagError("This version's details changed since the preview. Preview it again")
    confirmed = set(tokens or ())
    batch_id = batch_id or tag_fill.now_batch("edition")
    out: Dict[str, Any] = {"success": True, "batch_id": batch_id, "written": 0, "fields": 0,
                           "skipped": list(result["skipped"]), "unmatched": result["unmatched"],
                           "failed": 0, "errors": [], "track_ids": []}
    if not result["hand_tagged"]:
        out["positions_moved"] = bind_edition(database, album_id, result)
    with closing(database._get_connection()) as conn:
        roots = _library_roots(conn, config)
    working = _working_folders(config)
    keys = hand_tagged_path_keys(database)
    files = result["files"]
    for index, item in enumerate(files):
        if should_stop and should_stop():
            out["stopped"] = True
            break
        if progress:
            progress(index, len(files))
        if item["token"] not in confirmed:
            out["skipped"].append({"file_id": item["file_id"], "track_id": item["track_id"], "name": item["name"],
                                   "reason": "changed", "why": SKIP_REASONS["changed"]})
            continue
        path = resolve_lib2_path(item["path"], config)
        stored = item["path"]
        # again, right before the write: a folder can turn read-only between
        # the preview and now
        reason = file_guard(path, roots=roots, working=working,
                            hand_tagged=lambda p, stored=stored: is_hand_tagged_path(p, keys)
                            or is_hand_tagged_path(stored, keys), stored=stored)
        lock = get_file_lock(path) if path else None
        if reason is None and not lock.acquire(blocking=False):
            reason = "in_progress"
        if reason:
            out["skipped"].append({"file_id": item["file_id"], "track_id": item["track_id"], "name": item["name"],
                                   "reason": reason, "why": SKIP_REASONS[reason]})
            continue
        try:
            if _file_token(item["file_id"], item["path"], path, item["changes"]) != item["token"]:
                out["skipped"].append({"file_id": item["file_id"], "track_id": item["track_id"],
                                       "name": item["name"], "reason": "changed", "why": SKIP_REASONS["changed"]})
                continue
            fields = {c["key"]: _write_value(c) for c in item["changes"] if c["after"] != ""}
            clear = [c["key"] for c in item["changes"] if c["after"] == ""]
            written = write_tag_fields(path, fields, clear=clear, track_id=item["track_id"])
            if not written.get("success"):
                out["failed"] += 1
                out["errors"].append({"file_id": item["file_id"], "name": item["name"],
                                      "error": written.get("error") or "Tag write failed"})
                continue
            audio = MutagenFile(path)
            changes = []
            for change in item["changes"]:
                now = read_tag_values(audio, change["key"])
                kept = {k: v for k, v in change.items() if k != "after_values"}
                changes.append({**kept, "after": _text(now)})
            tag_fill._record(database, batch_id=batch_id, source="edition", mode="edition",
                             file_id=item["file_id"],
                             plan={"track_id": item["track_id"], "album_id": int(album_id),
                                   "stored_path": item["path"]},
                             change={"fields": changes, "cover": None}, hold=set())
            out["written"] += 1
            out["fields"] += len(changes)
            out["track_ids"].append(item["track_id"])
            try:
                from core.metadata import field_locks as _FL
                from core.metadata import tag_history as _TH
                from core.metadata import tagfields as _TF
                th_rows = []
                for ch in changes:
                    canon = _FL.canonical_field_name(ch.get("key"))
                    if canon not in _TF.FIELDS:
                        continue
                    b_raw = ch.get("before")
                    a_raw = ch.get("after")
                    b_vals = [str(b_raw)] if b_raw not in (None, "") else []
                    a_vals = [str(a_raw)] if a_raw not in (None, "") else []
                    if b_vals != a_vals:
                        th_rows.append((item["track_id"], path, canon, b_vals, a_vals))
                if th_rows:
                    hconn = database._get_connection()
                    try:
                        _TH.record_external_batch(
                            hconn,
                            label=f"Edition retag (album #{album_id})",
                            changes=th_rows,
                            batch_id=batch_id,
                        )
                        hconn.commit()
                    finally:
                        hconn.close()
            except Exception as th_exc:  # noqa: BLE001
                logger.debug("edition_retag tag_history recording skipped: %s", th_exc)
        except Exception as exc:  # noqa: BLE001 - one file never stops the album
            logger.warning("edition retag failed for %s: %s", item["name"], exc)
            out["failed"] += 1
            out["errors"].append({"file_id": item["file_id"], "name": item["name"], "error": str(exc)})
            continue
        finally:
            lock.release()
        try:
            from core.library2.tag_cache import read_tag_snapshot
            _persist_file_tags(database, item["file_id"], read_tag_snapshot(path), config, "edition")
        except Exception as exc:  # noqa: BLE001 - the tags are written; the next scan catches up
            logger.debug("tag cache refresh after edition retag failed for %s: %s", path, exc)
    if progress:
        progress(len(files), len(files))
    out["track_ids"] = sorted(set(out["track_ids"]))
    logger.info("Edition retag of album %s: %s file(s) written, %s skipped, %s not matched",
                album_id, out["written"], len(out["skipped"]), len(out["unmatched"]))
    return out


def _write_value(change: Dict[str, Any]) -> Any:
    """What goes in the file: numbers as numbers, several values as several."""
    key = change["key"]
    if key in POSITION_FIELDS:
        return _int(change["after"])
    return change.get("after_values") or change["after"]


__all__ = ["plan", "public_plan", "apply", "bind_edition", "match_tracks", "fetch_release",
           "release_from_musicbrainz", "release_from_tracklist", "file_guard", "EditionRetagError",
           "SKIP_REASONS"]
