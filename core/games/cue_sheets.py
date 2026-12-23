"""Cue sheets that go with verified tracks.

A disc dumped as .bin + .cue is one game in two kinds of file. The catalogs
verify the tracks by hash; many don't list the .cue at all (the installed PS2
set lists only the .bin), and a .cue is text any tool rewrites, so its hash
is no proof of anything. What makes a .cue trustworthy is what it points at:
when every file it names verified, in the same import, as the same game, the
sheet is that game's sheet.

Such a sheet is filed beside its tracks, with its FILE lines naming the
tracks as they were filed, and a launch prefers it to a bare track (a core
loads the sheet, not track 1 of it).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional

STATUS_SHEET = "sheet"
# a real cue sheet is a few KB at most; anything bigger isn't one
MAX_CUE_BYTES = 64 * 1024
_FILE_LINE = re.compile(r'^(\s*FILE\s+)(?:"([^"]+)"|(\S+))(\s+\S+\s*)$', re.IGNORECASE)

# "3 45000 4 2352 track03.bin 0": track, start, type, sector size, file, offset
_GDI_LINE = re.compile(r'^\s*\d+\s+\d+\s+[04]\s+\d+\s+(?:"([^"]+)"|(\S+))\s+\d+\s*$')
SHEET_EXTS = (".cue", ".gdi")


def read_text(path: Path) -> Optional[str]:
    try:
        if path.stat().st_size > MAX_CUE_BYTES:
            return None
        return decode(path.read_bytes())
    except OSError:
        return None


def decode(raw: bytes) -> Optional[str]:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def track_names(text: str) -> List[str]:
    """The files a cue sheet (or a Dreamcast .gdi) names, in order."""
    out: List[str] = [m.group(1) or m.group(2) for m in map(_GDI_LINE.match, (text or "").splitlines()) if m]
    if out:
        return out
    for line in (text or "").splitlines():
        m = _FILE_LINE.match(line)
        if m:
            out.append(m.group(2) or m.group(3))
    return out


def _resolve(cue: Path, name: str) -> Optional[Path]:
    """the file a FILE line names, beside the sheet (case-insensitive, like
    the emulators that read them on Windows); None for anything that climbs
    out of the sheet's folder"""
    name = name.replace("\\", "/")
    if name.startswith("/") or ".." in Path(name).parts:
        return None
    direct = cue.parent / name
    if direct.is_file():
        return direct
    want = direct.name.lower()
    try:
        for p in direct.parent.iterdir():
            if p.name.lower() == want and p.is_file():
                return p
    except OSError:
        return None
    return None


def attach(results: Iterable, verified_status: str = "verified") -> None:
    """Mark each loose .cue whose every track verified as one game, in place:
    status 'sheet', the game's ids, and ``sheet_tracks`` (the track results,
    in the sheet's order)."""
    results = list(results)
    tracks: Dict[Path, object] = {}
    for r in results:
        if (r.status == verified_status and r.entry_index is None and not r.archive_member
                and not r.container_format):
            try:
                tracks[r.path.resolve()] = r
            except OSError:
                continue
    for r in results:
        if (r.path.suffix.lower() != ".cue" or r.status == verified_status
                or r.entry_index is not None or r.archive_member):
            continue
        text = read_text(r.path)
        names = track_names(text) if text else []
        if not names:
            continue
        found = []
        for n in names:
            p = _resolve(r.path, n)
            t = tracks.get(p.resolve()) if p is not None else None
            if t is None:
                break
            found.append(t)
        if len(found) != len(names) or len({t.game_id for t in found}) != 1:
            continue
        first = found[0]
        r.status = STATUS_SHEET
        r.game_id, r.game_name = first.game_id, first.game_name
        r.system = first.system
        r.region, r.revision = first.region, first.revision
        r.sheet_tracks = found
        n = len(found)
        r.reason = (f"Cue sheet for {first.game_name}: "
                    f"{'its track' if n == 1 else f'all {n} of its tracks'} verified.")


def rewrite(text: str, renames: Dict[str, str]) -> str:
    """The sheet with each FILE line naming its track as filed. ``renames``
    maps a FILE line's name (lowercased) to the filed file name."""
    out = []
    for line in text.splitlines():
        m = _FILE_LINE.match(line)
        if m:
            name = m.group(2) or m.group(3)
            new = renames.get(name.replace("\\", "/").rsplit("/", 1)[-1].lower())
            if new:
                line = f'{m.group(1)}"{new}"{m.group(4)}'
        out.append(line)
    return "\r\n".join(out) + "\r\n"


def names_track(text: Optional[str], track_name: str) -> bool:
    want = track_name.lower()
    return bool(text) and any(n.replace("\\", "/").rsplit("/", 1)[-1].lower() == want
                              for n in track_names(text or ""))


def sheet_for(track: Path) -> Optional[Path]:
    """A .cue or .gdi beside ``track`` that names it, or None: for a disc the
    library holds as tracks with its sheet next to them (filed before sheets
    were imported, or by hand)."""
    try:
        sheets = [p for p in track.parent.iterdir() if p.suffix.lower() in SHEET_EXTS]
    except OSError:
        return None
    stem = track.stem.lower()
    # one folder may hold a whole console: the sheet called what the track is
    # called ("Game.cue", "Game (Track 1).bin") is read before any other
    sheets.sort(key=lambda p: (not stem.startswith(p.stem.lower()), -len(p.stem), p.name.lower()))
    return next((sheet for sheet in sheets if names_track(read_text(sheet), track.name)), None)
