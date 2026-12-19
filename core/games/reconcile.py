"""match imported metadata records to the games soulsync already owns,
before anything is written (#2781).

a gamelist (or a RomM library) lists what a frontend once saw, not what's
verified: XML entries outnumber files, a playlist stands for several discs,
an archive holds the rom, a record can point at a file that's gone. so
nothing here ever creates a game or confers ownership. an entry only
matches a game soulsync already owns by a verified, DAT-checked file:

- by path: the entry's file is an owned file (a zip holding the rom
  included), or a folder holding owned files;
- by playlist: an .m3u's discs are owned discs of one multi-disc game;
- by checksum: a hash the source recorded is a DAT rom of a game that is
  owned. a hash match never makes a game owned: only indexing does.

everything else is reported, never written: a file on disk that isn't a
verified record (index it first), a path that's missing, a folder that
can't be read (an offline mount, told apart from a missing file), an entry
whose file belongs to more than one game (ambiguous, for review), and a
second entry for a game already matched (duplicate).
"""

from __future__ import annotations

import bisect
import os
from collections import defaultdict
from collections.abc import Iterable

from core.games.media_refs import (
    STATUS_MISSING,
    STATUS_OFFLINE,
    STATUS_OK,
    DirCache,
    exts_for,
    locate,
)

MATCHED = "matched"
DUPLICATE = "duplicate"
AMBIGUOUS = "ambiguous"
NOT_IN_LIBRARY = "not_in_library"
MISSING = "missing_path"
INACCESSIBLE = "inaccessible"
UNSUPPORTED = "unsupported_system"
FOLDER_ENTRY = "folder_entry"
OUTSIDE_ROOTS = "outside_roots"

STATUSES = (MATCHED, DUPLICATE, AMBIGUOUS, NOT_IN_LIBRARY, MISSING, INACCESSIBLE, UNSUPPORTED, FOLDER_ENTRY)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


class OwnedIndex:
    """the owned files of one console, looked up by path, folder and hash.
    one query per console, never one per entry"""

    def __init__(self, db, system_code: str):
        self.by_path: dict[str, set[int]] = defaultdict(set)
        self.primary: dict[int, int] = {}
        self.owned_games: set[int] = set()
        self._sid: int | None = None
        with db.connect() as conn:
            sys_row = conn.execute("SELECT id FROM game_systems WHERE code = ?", (system_code,)).fetchone()
            if sys_row is None:
                self.paths: list[str] = []
                return
            sid = int(sys_row[0])
            rows = conn.execute(
                "SELECT o.path, r.game_id FROM game_owned_files o "
                "JOIN game_roms r ON r.id = o.rom_id JOIN games g ON g.id = r.game_id "
                "WHERE g.system_id = ?",
                (sid,),
            ).fetchall()
            for r in rows:
                self.by_path[_norm(r[0])].add(int(r[1]))
                self.owned_games.add(int(r[1]))
            # a multi-disc game is one game: metadata goes on its first disc
            first_of_set: dict[str, int] = {}
            for r in conn.execute(
                "SELECT id, disc_set FROM games WHERE system_id = ? AND disc_set IS NOT NULL "
                "ORDER BY disc_set, disc_number, id",
                (sid,),
            ).fetchall():
                self.primary[int(r[0])] = first_of_set.setdefault(r[1], int(r[0]))
            self._sid = sid
        self.paths = sorted(self.by_path)

    def primary_of(self, game_id: int) -> int:
        return self.primary.get(int(game_id), int(game_id))

    def games_for_path(self, path: str) -> set[int]:
        return set(self.by_path.get(_norm(path), ()))

    def games_under(self, folder: str) -> set[int]:
        prefix = _norm(folder).rstrip(os.sep) + os.sep
        out: set[int] = set()
        i = bisect.bisect_left(self.paths, prefix)
        while i < len(self.paths) and self.paths[i].startswith(prefix):
            out |= self.by_path[self.paths[i]]
            i += 1
        return out

    def games_for_hash_batch(self, db, wanted: list[dict]) -> list[set[int]]:
        """for each ids dict, the owned games with a DAT rom of that hash: one
        IN query per hash column for the whole batch, never one per entry.
        a hash of a game that isn't owned finds nothing"""
        out: list[set[int]] = [set() for _ in wanted]
        if self._sid is None or not wanted:
            return out
        hits: dict[tuple[str, str], set[int]] = defaultdict(set)
        with db.connect() as conn:
            for col in ("sha1", "md5", "crc32"):
                values = sorted({w[col] for w in wanted if w.get(col)})
                for start in range(0, len(values), 500):
                    chunk = values[start:start + 500]
                    ph = ",".join("?" * len(chunk))
                    for r in conn.execute(
                        f"SELECT r.game_id, r.{col} FROM game_roms r JOIN games g ON g.id = r.game_id "  # noqa: S608 - col is fixed
                        f"WHERE g.system_id = ? AND r.{col} IN ({ph})",
                        (self._sid, *chunk),
                    ):
                        if int(r[0]) in self.owned_games:
                            hits[(col, str(r[1]).lower())].add(int(r[0]))
        for n, ids in enumerate(wanted):
            for col in ("sha1", "md5", "crc32"):
                found = hits.get((col, ids.get(col) or ""))
                if found:
                    out[n] = set(found)
                    break
        return out


def _m3u_discs(path: str) -> list[str] | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = [ln.strip() for ln in fh.read(1 << 20).splitlines()]
    except OSError:
        return None
    base = os.path.dirname(path)
    return [os.path.normpath(os.path.join(base, ln)) for ln in lines if ln and not ln.startswith("#")]


def _file_state(path: str, cache: DirCache) -> str:
    folder = os.path.dirname(os.path.normpath(path))
    if not cache.readable(folder):
        # the folder itself: gone while its parent is readable is "missing",
        # anything above it unreadable is an offline / inaccessible mount
        parent = os.path.dirname(folder)
        if cache.readable(parent):
            return STATUS_MISSING
        return STATUS_OFFLINE
    return STATUS_OK if cache.exists(path) else STATUS_MISSING


def match_entry(entry, index: OwnedIndex, cache: DirCache) -> tuple[str | None, set[int], str]:
    """(status, primary game ids, how) for one entry by its path; status
    None means "no path match yet" (a checksum may still match it)"""
    if not entry.system:
        return UNSUPPORTED, set(), ""
    if entry.is_folder:
        # a <folder> element describes a directory ("Hacks", "Translations"),
        # never a game: its name and art must not land on a game inside it
        return FOLDER_ENTRY, set(), ""
    path = entry.rom_path or ""
    games: set[int] = set()
    how = ""
    if path.lower().endswith(".m3u"):
        discs = _m3u_discs(path)
        if discs:
            for disc in discs:
                games |= index.games_for_path(disc)
            how = "playlist"
    if not games and path:
        games = index.games_for_path(path)
        how = "path"
    if not games and path and cache.is_dir(path):
        # a game kept as a folder (cue + bins): only when everything owned
        # under it is one game (one disc set); anything else is for review
        games = index.games_under(path)
        how = "folder"
    primaries = {index.primary_of(g) for g in games}
    if len(primaries) == 1:
        return MATCHED, primaries, how
    if len(primaries) > 1:
        return AMBIGUOUS, primaries, how
    return None, set(), ""


def _unmatched_state(path: str, cache: DirCache) -> str:
    if not path:
        return MISSING
    state = _file_state(path, cache)
    if state == STATUS_OFFLINE:
        return INACCESSIBLE
    if state == STATUS_MISSING:
        return MISSING
    return NOT_IN_LIBRARY


def check_media(media: dict[str, str], roots: dict[str, str], cache: DirCache) -> dict[str, dict]:
    """each media path: where it resolves (root + path inside) and whether
    it's there. checked separately from the game match: a game can match
    with every picture missing"""
    out = {}
    for kind, path in media.items():
        if path.startswith(("http://", "https://")):
            out[kind] = {"status": STATUS_OK, "url": path, "path": path}
            continue
        located = locate(path, roots)
        if located is None:
            out[kind] = {"status": OUTSIDE_ROOTS, "path": path}
            continue
        if os.path.splitext(path)[1].lower() not in exts_for(kind):
            out[kind] = {"status": "wrong_type", "path": path}
            continue
        folder = os.path.dirname(os.path.normpath(path))
        if not cache.readable(folder):
            parent_ok = cache.readable(os.path.dirname(folder))
            status = STATUS_MISSING if parent_ok else STATUS_OFFLINE
        else:
            status = STATUS_OK if cache.exists(path) else STATUS_MISSING
        out[kind] = {"status": status, "root": located[0], "rel": located[1], "path": path}
    return out


def reconcile(entries: Iterable, db, roots: dict[str, str], *, cache: DirCache | None = None,
              should_stop=None, progress=None) -> list[dict]:
    """every entry with its match status, game and media check. duplicates:
    a second entry for an already matched game (a visible playlist entry
    beats the hidden disc entries it stands for)"""
    cache = cache or DirCache()
    entries = list(entries)
    indexes: dict[str, OwnedIndex] = {}
    rows: list[dict] = []
    pending: dict[str, list[int]] = defaultdict(list)
    for n, entry in enumerate(entries, start=1):
        if should_stop is not None and should_stop():
            break
        if entry.system and entry.system not in indexes:
            indexes[entry.system] = OwnedIndex(db, entry.system)
        index = indexes.get(entry.system) if entry.system else None
        if index is None:
            status, games, how = UNSUPPORTED, set(), ""
        else:
            status, games, how = match_entry(entry, index, cache)
        rows.append({"entry": entry, "status": status, "games": games, "how": how})
        if status is None and entry.ids:
            pending[entry.system].append(len(rows) - 1)
        if progress is not None and n % 200 == 0:
            progress(n, len(entries))
    # checksums, batched per console
    for system, idxs in pending.items():
        found = indexes[system].games_for_hash_batch(db, [rows[i]["entry"].ids for i in idxs])
        for i, games in zip(idxs, found, strict=True):
            primaries = {indexes[system].primary_of(g) for g in games}
            if primaries:
                rows[i].update(status=MATCHED if len(primaries) == 1 else AMBIGUOUS,
                               games=primaries, how="checksum")
    for row in rows:
        entry = row["entry"]
        if row["status"] is None:
            row["status"] = _unmatched_state(entry.rom_path or "", cache)
        games = row.pop("games")
        row["game_id"] = next(iter(games)) if row["status"] == MATCHED else None
        row["candidates"] = sorted(games) if row["status"] == AMBIGUOUS else []
        row["media"] = check_media(entry.media, roots, cache) if row["status"] == MATCHED else {}
    # one entry per game: playlists and visible entries first
    by_game: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        if row["status"] == MATCHED:
            by_game[row["game_id"]].append(row)
    for group in by_game.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda r: (
            r["how"] != "playlist", r["entry"].hidden, -len(r["entry"].fields), r["entry"].rel_path,
        ))
        for dup in group[1:]:
            dup["status"] = DUPLICATE
            dup["duplicate_of"] = group[0]["entry"].rel_path
    return rows
