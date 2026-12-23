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
import tempfile
import zipfile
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


def place(result) -> tuple:
    """one scanned content: a file, or one member of an archive"""
    return (result.path, result.entry_index, result.archive_member)


def _packed_name(result) -> Optional[str]:
    """the content's name inside its archive, None for a loose file"""
    if result.archive_member:
        return str(result.archive_member)
    return str(result.entry_name) if result.entry_index is not None else None


def _packed_text(result) -> Optional[str]:
    """a sheet's text out of the zip or 7z it's in"""
    if result.hashes is not None and result.hashes.size > MAX_CUE_BYTES:
        return None
    try:
        if result.entry_index is not None:
            with zipfile.ZipFile(result.path) as archive:
                return decode(archive.read(archive.infolist()[result.entry_index]))
        from core.games.hashing import extract_7z_member

        with tempfile.TemporaryDirectory(prefix="soulsync_sheet_") as tmp:
            out = Path(tmp) / "sheet"
            extract_7z_member(result.path, str(result.archive_member), out)
            return read_text(out)
    except Exception:  # noqa: BLE001 - a sheet that can't be read is no sheet
        return None


def attach(results: Iterable, verified_status: str = "verified") -> None:
    """Mark each .cue or .gdi whose every track verified as one game, in place:
    status 'sheet', the game's ids, ``sheet_text`` and ``sheet_tracks`` (the
    track results, in the sheet's order). Its tracks are beside it: in its
    folder, or in the same folder of the same archive."""
    results = list(results)
    tracks: Dict[object, object] = {}
    for r in results:
        if r.status != verified_status or r.container_format in ("chd", "rvz"):
            continue
        packed = _packed_name(r)
        try:
            tracks[r.path.resolve() if packed is None else (r.path, packed.lower())] = r
        except OSError:
            continue
    for r in results:
        packed = _packed_name(r)
        name = packed or r.path.name
        if Path(name).suffix.lower() not in SHEET_EXTS or r.status == verified_status:
            continue
        text = read_text(r.path) if packed is None else _packed_text(r)
        names = track_names(text) if text else []
        if not names:
            continue
        found = []
        for n in names:
            if packed is None:
                p = _resolve(r.path, n)
                t = tracks.get(p.resolve()) if p is not None else None
            else:
                folder = packed.replace("\\", "/").rpartition("/")[0]
                member = n.replace("\\", "/")
                t = tracks.get((r.path, (f"{folder}/{member}" if folder else member).lower()))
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
        r.sheet_text = text
        n = len(found)
        r.reason = (f"Cue sheet for {first.game_name}: "
                    f"{'its track' if n == 1 else f'all {n} of its tracks'} verified.")


def rewrite(text: str, renames: Dict[str, str]) -> str:
    """The sheet with each FILE line naming its track as filed. ``renames``
    maps a FILE line's name (lowercased) to the filed file name."""
    out = []
    for line in text.splitlines():
        g = _GDI_LINE.match(line)
        if g:
            which = 1 if g.group(1) else 2
            new = renames.get(g.group(which).replace("\\", "/").rsplit("/", 1)[-1].lower())
            if new:
                a, b = (g.start(1) - 1, g.end(1) + 1) if which == 1 else g.span(2)
                line = f'{line[:a]}"{new}"{line[b:]}'
            out.append(line)
            continue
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
