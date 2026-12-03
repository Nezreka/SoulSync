"""Build the matching evaluation set from SoulSync's own history.

Every row is a song that was asked for and a Soulseek file the matcher took
for it, labelled by what happened next:

- ``wrong``: AcoustID heard a different recording and the file was
  quarantined (``quarantine_source_blocks``, trigger ``acoustid``). The
  matcher accepted it, so these are exactly its mistakes.
- ``match``: the file passed every check and was imported
  (``track_downloads``, soulseek, completed). ``strength`` is ``acoustid``
  when AcoustID confirmed it, else ``imported``.

Files quarantined for being broken (``integrity``) or for quality are left
out: they say nothing about which song a file is.

Privacy: the peer's username is dropped and only the last four parts of a
path are kept (enough for artist / album / disc / file), so the top of the
peer's own disk (drive, user folder) never travels. Read-only: the database is opened immutable.

    python scripts/matching_eval/harvest.py --db database/music_library.db --out scrap/matching_eval.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from typing import Dict, Iterator, Optional

HELD_OUT_PERCENT = 30


def short_path(filename: str, keep: int = 4) -> str:
    """The last ``keep`` parts of a Soulseek path, '/' separated."""
    parts = [p for p in re.split(r"[\\/]+", str(filename or "")) if p and not p.startswith("@@")]
    return "/".join(parts[-keep:])


_NOT_PEERS = frozenset({"youtube", "tidal", "qobuz", "hifi", "deezer_dl", "deezer", "lidarr",
                        "soundcloud", "amazon", "torrent", "usenet", "jiosaavn"})


def _is_soulseek(username: str, filename: str) -> bool:
    return bool(username) and str(username).lower() not in _NOT_PEERS and "||" not in str(filename)


def song_key(artist: str, title: str) -> str:
    return f"{(artist or '').strip().lower()}|{(title or '').strip().lower()}"


def split_of(artist: str, title: str) -> str:
    """dev or held_out, fixed by the song: every file for one song lands on
    the same side, so tuning on dev can't learn a held-out answer."""
    digest = hashlib.sha256(song_key(artist, title).encode("utf-8")).digest()
    return "held_out" if digest[0] * 100 // 256 < HELD_OUT_PERCENT else "dev"


def _row(label: str, artist: str, title: str, filename: str, *, strength: str,
         size: Optional[int] = None, quality: Optional[str] = None) -> Dict:
    path = short_path(filename)
    rid = hashlib.sha256(f"{label}|{song_key(artist, title)}|{path}".encode("utf-8")).hexdigest()[:16]
    return {"id": rid, "split": split_of(artist, title), "label": label, "strength": strength,
            "want": {"title": title, "artist": artist},
            "file": {"filename": path, "size": size or 0, "quality": quality or ""}}


def harvest(conn: sqlite3.Connection) -> Iterator[Dict]:
    blocked = set()
    for username, filename, artist, title in conn.execute(
            "SELECT username, filename, expected_artist, expected_track FROM quarantine_source_blocks "
            "WHERE trigger = 'acoustid'"):
        if not (filename and artist and title):
            continue
        blocked.add((username, filename))
        if not _is_soulseek(username, filename):
            continue   # a streaming grab ('id||title'), not a file name to match
        yield _row("wrong", artist, title, filename, strength="acoustid")

    confirmed = {r[0] for r in conn.execute(
        "SELECT source_filename FROM library_history WHERE acoustid_result = 'pass' "
        "AND source_filename IS NOT NULL")}
    for username, filename, artist, title, size, quality in conn.execute(
            "SELECT source_username, source_filename, track_artist, track_title, source_size, audio_quality "
            "FROM track_downloads WHERE source_service = 'soulseek' AND status = 'completed'"):
        if not (filename and artist and title) or (username, filename) in blocked:
            continue
        if "album_bundle_staging" in str(filename) or not _is_soulseek(username or "peer", filename):
            # a file from a whole-album download: the matcher judged the folder,
            # never this name on its own
            continue
        yield _row("match", artist, title, filename,
                   strength="acoustid" if filename in confirmed else "imported",
                   size=size, quality=quality)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    conn = sqlite3.connect(f"file:{args.db}?immutable=1", uri=True)
    seen, rows = set(), []
    for row in harvest(conn):
        if row["id"] not in seen:
            seen.add(row["id"])
            rows.append(row)
    rows.sort(key=lambda r: r["id"])
    with open(args.out, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    counts: Dict[str, int] = {}
    for row in rows:
        key = f"{row['split']}/{row['label']}"
        counts[key] = counts.get(key, 0) + 1
    print(json.dumps(counts, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
