"""Score the Soulseek matcher against the labelled evaluation set.

The set (scripts/matching_eval/harvest.py) holds songs that were asked for and
files the matcher took for them, labelled by what happened after: ``match``
(imported, every check passed) or ``wrong`` (AcoustID heard another
recording). Each row is scored the way a real search is
(``calculate_slskd_match_confidence_enhanced``, accepted above
``ACCEPT_ABOVE``).

What the numbers mean:

- ``match`` accepted: the share of right files the matcher still takes. Lower
  means it would now skip files that were fine.
- ``wrong`` rejected, split in two. A file whose NAME says a different song
  (``name_differs``) is one the matcher can catch. A file named exactly like
  the song it isn't (a mislabelled upload, or an AcoustID false alarm) can't
  be caught from the name, so it's counted apart and never held against it.

``dev`` is for looking at and tuning; ``held_out`` is only for checking.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional

ACCEPT_ABOVE = 0.58   # MusicMatchingEngine.find_best_slskd_matches_enhanced

_WORD = re.compile(r"[\W_]+", re.UNICODE)


def _plain(text: Any) -> str:
    """lowercase, accents and apostrophes off ("Dj's" is "djs"), every other
    mark and underscore a space."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"['\u2019`]", "", text)
    return _WORD.sub(" ", text).strip()


_BRACKETS = re.compile(r"[\(\[][^\)\]]*[\)\]]")
_LEADING_NUMBER = re.compile(r"^(?:cd\s*\d+\s*)?(?:[a-d]?\d{1,3})(?:\s+|$)")


def _title_part(text: Any) -> str:
    return _plain(_BRACKETS.sub(" ", str(text or "")))


def name_agrees(row: Dict[str, Any]) -> bool:
    """The file's own name IS the wanted title: its last " - " part (track
    number and extension off, brackets off on both sides) equals it.
    "24 I'll Walk Alone" is not "Alone"."""
    want = row.get("want") or {}
    title = _title_part(want.get("title"))
    if not title:
        return False
    stem = str((row.get("file") or {}).get("filename") or "").replace("\\", "/").rsplit("/", 1)[-1]
    stem = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", stem)
    last = _LEADING_NUMBER.sub("", _title_part(stem.rsplit(" - ", 1)[-1]), count=1).strip()
    return last == title


def load(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _wanted(row: Dict[str, Any]):
    from core.spotify_client import Track
    want = row.get("want") or {}
    return Track(id=row.get("id") or "", name=want.get("title") or "",
                 artists=[want.get("artist") or ""], album=want.get("album") or "",
                 duration_ms=int(want.get("duration_ms") or 0), popularity=0)


def _candidate(row: Dict[str, Any]):
    from core.download_plugins.types import TrackResult
    f = row.get("file") or {}
    return TrackResult(username="peer", filename=f.get("filename") or "", size=int(f.get("size") or 0),
                       bitrate=None, duration=f.get("duration_ms"), quality=f.get("quality") or "",
                       free_upload_slots=1, upload_speed=0, queue_length=0)


def score(row: Dict[str, Any], engine) -> float:
    confidence, _version = engine.calculate_slskd_match_confidence_enhanced(_wanted(row), _candidate(row))
    return float(confidence or 0.0)


def evaluate(rows: Iterable[Dict[str, Any]], engine=None, *, split: Optional[str] = None) -> Dict[str, Any]:
    """Counts and rates for one split (or all), plus the rows it got wrong."""
    if engine is None:
        from core.matching_engine import MusicMatchingEngine
        engine = MusicMatchingEngine()
    out = {"match": 0, "match_accepted": 0, "wrong": 0, "wrong_rejected": 0,
           "wrong_name_differs": 0, "wrong_name_differs_rejected": 0, "misses": []}
    for row in rows:
        if split and row.get("split") != split:
            continue
        accepted = score(row, engine) > ACCEPT_ABOVE
        if row.get("label") == "match":
            out["match"] += 1
            out["match_accepted"] += accepted
            if not accepted:
                out["misses"].append(("skipped a right file", row))
        elif row.get("label") == "wrong":
            out["wrong"] += 1
            out["wrong_rejected"] += not accepted
            if not name_agrees(row):
                out["wrong_name_differs"] += 1
                out["wrong_name_differs_rejected"] += not accepted
                if accepted:
                    out["misses"].append(("took a wrong file", row))
    out["match_rate"] = out["match_accepted"] / out["match"] if out["match"] else None
    out["catch_rate"] = (out["wrong_name_differs_rejected"] / out["wrong_name_differs"]
                         if out["wrong_name_differs"] else None)
    return out


def summary(report: Dict[str, Any]) -> str:
    def pct(x):
        return "n/a" if x is None else f"{x * 100:.1f}%"
    return (f"right files taken {report['match_accepted']}/{report['match']} ({pct(report['match_rate'])}); "
            f"wrong files caught {report['wrong_name_differs_rejected']}/{report['wrong_name_differs']} "
            f"named differently ({pct(report['catch_rate'])}), "
            f"{report['wrong'] - report['wrong_name_differs']} named like the song (not judged)")
