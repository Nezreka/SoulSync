"""Lyrics Filler with "Save Directly" on: synced lyrics go straight into a
``.lrc`` next to each song, with no finding to approve and the audio file left
as it is.

Nobody reviews what is written here, so a record is only taken when its title,
artist and length all fit the song: the first hit of a search is often another
version, with every line at the wrong second. One search holds every version
LRClib knows, so it is also one request per song instead of up to two.

On a large library this takes days. It works a turn at a time
(``JobContext.slice_over``), remembers the albums it finished and the songs
LRClib has nothing for, and goes on by itself.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import unicodedata
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from core.repair_jobs.base import JobContext, JobResult, get_scope_file_paths
from core.repair_jobs.empty_lookup_memory import EmptyLookupMemory
from utils.logging_config import get_logger

logger = get_logger("repair_jobs.lyrics_files")

CHUNK_FILES = 500
# LRClib's pace is set by core.lrclib_throttle; a few askers only keep a slow
# answer from holding up the next question
ASKERS = 3
WINDOW = 12
SECONDS_APART = 2
# a search answers with this many records at most
FULL_PAGE = 20
KEEP_ANSWERS = 2000
MAX_FAILURES = 5

_FEAT = re.compile(r"\s*[(\[]\s*(?:feat|ft|featuring)\b[^)\]]*[)\]]|\s+(?:feat|ft|featuring)\.?\s.*$", re.I)
_BRACKET = re.compile(r"\s*[(\[]([^)\]]*)[)\]]")
_DASH = re.compile(r"\s+-\s+([^-]*)$")
_OTHER_VERSION = re.compile(r"\b(?:live|remix|mix|acoustic|demo|instrumental|karaoke|session|edit)\b", re.I)
_TIMED = re.compile(r"^\s*\[\d+:\d+", re.M)


def _only_remaster(text: str) -> bool:
    return "remaster" in text.casefold() and not _OTHER_VERSION.search(text)


def song_title(title) -> str:
    """the title without its guests and "remastered", which LRClib often
    leaves out; anything naming another version stays"""
    text = _FEAT.sub("", str(title or ""))
    text = _BRACKET.sub(lambda m: "" if _only_remaster(m.group(1)) else m.group(0), text)
    text = _DASH.sub(lambda m: "" if _only_remaster(m.group(1)) else m.group(0), text)
    return text.strip() or str(title or "").strip()


def _letters(text) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).casefold()
    return "".join(c for c in text if c.isalnum())


def _same_artist(ours: str, theirs: str) -> bool:
    if ours == theirs:
        return bool(ours)
    short, long = sorted((ours, theirs), key=len)
    return len(short) >= 4 and short in long


def matching(records, title, artist) -> list:
    """``(length, synced, plain)`` of the records that are this song by this
    artist, at any length"""
    name, who = _letters(song_title(title)), _letters(artist)
    out = []
    for record in records or ():
        if getattr(record, "instrumental", False):
            continue
        if not name or _letters(song_title(getattr(record, "track_name", ""))) != name \
                or not _same_artist(who, _letters(getattr(record, "artist_name", ""))):
            continue
        synced = getattr(record, "synced_lyrics", None) or ""
        plain = getattr(record, "plain_lyrics", None) or ""
        try:
            length = float(record.duration)
        except (TypeError, ValueError):
            continue
        if synced and not _TIMED.search(synced):
            synced = ""
        if synced or plain:
            out.append((length, synced, bool(plain)))
    return out


def pick(records: list, seconds: int) -> tuple:
    """``(synced text or "", whether untimed lyrics exist)`` at this length"""
    near = [r for r in records if abs(r[0] - seconds) <= SECONDS_APART]
    timed = min((r for r in near if r[1]), key=lambda r: abs(r[0] - seconds), default=None)
    return (timed[1] if timed else ""), bool(near)


class _Lookup:
    """asks LRClib for a song once, however many releases hold it"""

    def __init__(self, client):
        self._client, self._answers, self._lock = client, OrderedDict(), threading.Lock()

    def __call__(self, song) -> tuple:
        """``(synced, untimed exists, failure)``"""
        title, artist, album, seconds = song
        key = (_letters(song_title(title)), _letters(artist))
        with self._lock:
            known = self._answers.get(key)
        if known is None:
            records, failure = self._client.search_records(song_title(title), artist)
            if failure is not None:
                return "", False, failure
            known = matching(records, title, artist), len(records or ()) >= FULL_PAGE
            with self._lock:
                self._answers[key] = known
                while len(self._answers) > KEEP_ANSWERS:
                    self._answers.popitem(last=False)
        synced, untimed = pick(known[0], seconds)
        if not synced and known[1] and album:
            # a full page: the right version may have been cut off
            record, failure = self._client.exact_record(title, artist, album, seconds)
            if failure is not None:
                return "", False, failure
            if record is not None:
                synced, more = pick(matching([record], title, artist), seconds)
                untimed = untimed or more
        return synced, untimed, None


def write_lrc(audio_path: str, text: str) -> bool:
    """False when the song got lyrics in the meantime. Never half a file."""
    base = os.path.splitext(audio_path)[0]
    target, part = base + ".lrc", base + ".lrc.part"
    if os.path.exists(target) or os.path.exists(base + ".txt"):
        return False
    try:
        with open(part, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(part, target)
    except OSError:
        if os.path.exists(part):
            os.remove(part)
        raise
    return True


def _without_lyrics(subjects, config_manager) -> list:
    """``(subject, path on disk)`` of the songs that are there and have no
    lyrics file; each folder is listed once"""
    from core.library2.paths import resolve_lib2_path

    out, folders = [], {}
    for subject in subjects:
        path = resolve_lib2_path(str(subject["path"]), config_manager=config_manager)
        if not path:
            continue
        folder, name = os.path.split(path)
        if folder not in folders:
            try:
                folders[folder] = set(os.listdir(folder))
            except OSError:
                folders[folder] = set()
        names, base = folders[folder], os.path.splitext(name)[0]
        if name in names and base + ".lrc" not in names and base + ".txt" not in names:
            out.append((subject, path))
    return out


def _seconds(subject) -> int:
    try:
        return int(int(subject.get("duration") or 0) / 1000)
    except (TypeError, ValueError):
        return 0


def _memory_key(song) -> str:
    title, artist, _album, seconds = song
    text = "\n".join((_letters(song_title(title)), _letters(artist), str(seconds)))
    return "song:" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


def save_directly(context: JobContext, client, job_id: str, recheck_days: float) -> JobResult:
    from core.library.read_only import is_read_only
    from core.library2 import locks
    from core.library2.maintenance_subjects import active_file_subject_chunks, active_file_subjects
    from core.library2.paths import remembered_roots

    result, lookup = JobResult(), _Lookup(client)
    changes = getattr(context, "album_changes", None)
    total, untimed_only, failures, write_errors = [0], 0, 0, 0

    def plan(files):
        total[0] = files or 0
        if context.report_progress:
            context.report_progress(phase=f"Saving lyrics for {total[0]} songs...", total=total[0])

    def out_of_time() -> bool:
        if context.slice_over():
            result.end_slice()
            return True
        return False

    with remembered_roots(), ThreadPoolExecutor(ASKERS, thread_name_prefix="lyrics") as pool:
        for subjects in active_file_subject_chunks(
                context.db, context.config_manager, read=active_file_subjects,
                allowed_paths=get_scope_file_paths(context), chunk_files=CHUNK_FILES,
                on_plan=plan, changes=changes):
            if context.check_stop() or context.wait_if_paused() or out_of_time():
                break
            unfinished, songs = set(), OrderedDict()
            for subject, path in _without_lyrics(subjects, context.config_manager):
                song = (subject.get("title") or "", subject.get("artist_name") or "",
                        subject.get("album_title") or "", _seconds(subject))
                if _letters(song[0]) and _letters(song[1]) and song[3] > 0 and not is_read_only(path):
                    songs.setdefault(_memory_key(song), (song, []))[1].append((path, subject["album_id"]))
            memory = EmptyLookupMemory.open(context.db, job_id, recheck_days, keys=list(songs))
            stopped = False
            try:
                waiting = [(key, *songs[key]) for key in songs
                           if memory is None or memory.recent(key) is None]
                for start in range(0, len(waiting), WINDOW):
                    window = waiting[start:start + WINDOW]
                    if context.check_stop() or context.wait_if_paused() or out_of_time():
                        stopped = True
                        break
                    for (key, _song, places), (synced, untimed, failure) in zip(
                            window, pool.map(lookup, [w[1] for w in window]), strict=True):
                        if failure is not None:
                            if failure.error_kind == "permanent":
                                failures = 0        # it answered: this question is the trouble
                                continue
                            failures += 1
                            unfinished.update(album for _path, album in places)
                            if failures >= MAX_FAILURES and not result.stopped_early:
                                result.stopped_early = (
                                    f"LRClib stopped answering ({failure.reason}). "
                                    "The rest is asked later.")
                                stopped = True
                            continue
                        failures = 0
                        if not synced:
                            untimed_only += bool(untimed)
                            if memory is not None:
                                memory.remember(key, "untimed" if untimed else "none")
                            continue
                        for path, album in places:
                            try:
                                if locks.blocks_file(path, "tags", "Lyrics"):
                                    continue
                                if write_lrc(path, synced):
                                    result.auto_fixed += 1
                                write_errors = 0
                            except OSError as exc:
                                logger.warning("[Lyrics Filler] could not save %s: %s",
                                               os.path.basename(path), exc)
                                result.errors += 1
                                write_errors += 1
                                unfinished.add(album)
                                if write_errors >= MAX_FAILURES and not result.stopped_early:
                                    result.stopped_early = f"Lyrics files can't be written ({exc.strerror})."
                                    stopped = True
                    if memory is not None:
                        memory.commit()
                    if stopped:
                        break
                    if context.update_progress:
                        context.update_progress(
                            result.scanned + int(len(subjects) * (start + len(window)) / len(waiting)),
                            total[0])
            finally:
                if memory is not None:
                    memory.close()
            if stopped:
                break
            result.scanned += len(subjects)
            result.skipped += len(subjects) - sum(len(places) for _song, places in songs.values())
            if changes is not None:
                changes.checked({s["album_id"] for s in subjects} - unfinished)
            if context.update_progress:
                context.update_progress(result.scanned, total[0])
    logger.info("[Lyrics Filler] %d songs looked at, %d lyrics files saved, %d with untimed "
                "lyrics only (not saved), %d errors",
                result.scanned, result.auto_fixed, untimed_only, result.errors)
    return result
