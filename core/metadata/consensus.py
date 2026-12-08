"""Multi-source metadata consensus and per-field provenance.

Given observations ``[(source, value), ...]`` for one track field from several
catalogues (MusicBrainz, Qobuz, Tidal, Deezer, Apple/iTunes, Spotify, Discogs,
Bandcamp, Beatport, File, Manual), picks the consensus value using field-aware
source authority weights, computes a confidence score (0.0..1.0), and records
which sources agreed so the Tags panel can show:

    label: Warp (MusicBrainz + Qobuz agree)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.consensus")

LIB2_TAG_PROVENANCE_DDL = """
CREATE TABLE IF NOT EXISTS lib2_tag_provenance (
    track_id INTEGER NOT NULL,
    field_name TEXT NOT NULL,
    value_text TEXT,
    sources_json TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.0,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (track_id, field_name)
)
"""

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_lib2_tag_provenance_track "
    "ON lib2_tag_provenance(track_id)",
)

_DISPLAY_SOURCE = {
    "musicbrainz": "MusicBrainz",
    "qobuz": "Qobuz",
    "tidal": "Tidal",
    "deezer": "Deezer",
    "itunes": "Apple Music",
    "apple": "Apple Music",
    "spotify": "Spotify",
    "discogs": "Discogs",
    "bandcamp": "Bandcamp",
    "beatport": "Beatport",
    "lastfm": "Last.fm",
    "audiodb": "AudioDB",
    "lrclib": "LRCLIB",
    "whisper": "Whisper",
    "file": "File",
    "manual": "Manual",
}

# Fields where MusicBrainz is the primary authority (IDs, credits, release catalog).
_MB_FIRST_FIELDS = frozenset({
    "composer", "lyricist", "conductor", "remixer", "producer", "engineer",
    "mixer", "arranger", "performer", "work", "movement", "grouping",
    "catalognumber", "barcode", "releasecountry", "releasestatus", "releasetype",
    "media", "script", "originaldate", "originalyear", "originalalbum",
    "discsubtitle", "artistsort", "albumartistsort", "acoustid_id",
})

# Fields where streaming catalogues are primary authority (label, copyright, ISRC, dates, DJ facts).
_STREAMING_FIRST_FIELDS = frozenset({
    "isrc", "label", "copyright", "date", "explicit", "bpm", "key",
})

_MB_FIRST_WEIGHTS: Dict[str, float] = {
    "manual": 1.00,
    "musicbrainz": 0.92,
    "qobuz": 0.84,
    "tidal": 0.84,
    "deezer": 0.80,
    "itunes": 0.80,
    "apple": 0.80,
    "discogs": 0.78,
    "spotify": 0.74,
    "bandcamp": 0.72,
    "beatport": 0.70,
    "audiodb": 0.65,
    "lastfm": 0.60,
    "file": 0.50,
}

_STREAMING_FIRST_WEIGHTS: Dict[str, float] = {
    "manual": 1.00,
    "qobuz": 0.90,
    "tidal": 0.90,
    "beatport": 0.90,
    "apple": 0.88,
    "itunes": 0.88,
    "deezer": 0.86,
    "musicbrainz": 0.84,
    "spotify": 0.82,
    "bandcamp": 0.78,
    "discogs": 0.72,
    "audiodb": 0.65,
    "lastfm": 0.60,
    "file": 0.50,
}


@dataclass(frozen=True)
class ConsensusResult:
    field_name: str
    value: Any
    sources: Tuple[str, ...]
    confidence: float
    dissenting: Tuple[Tuple[str, Any], ...] = ()

    @property
    def summary(self) -> str:
        return format_provenance_summary(self.value, self.sources)


def _source_weight(field_name: str, source: str) -> float:
    src = str(source or "").strip().lower()
    fname = str(field_name or "").strip().lower()
    if fname.startswith("musicbrainz_") or fname in _MB_FIRST_FIELDS:
        return _MB_FIRST_WEIGHTS.get(src, 0.55)
    if fname in _STREAMING_FIRST_FIELDS:
        return _STREAMING_FIRST_WEIGHTS.get(src, 0.55)
    return _MB_FIRST_WEIGHTS.get(src, 0.60)


def _norm_key(field_name: str, value: Any) -> str:
    fname = str(field_name or "").strip().lower()
    if isinstance(value, (list, tuple)):
        parts = [str(v).strip() for v in value if v is not None and str(v).strip()]
        text = "; ".join(parts)
    else:
        text = str(value or "").strip()
    if not text:
        return ""
    if fname in ("date", "originaldate"):
        m = re.match(r"^(\d{4})", text)
        return m.group(1) if m else text.casefold()
    if fname == "bpm":
        try:
            return str(int(round(float(text))))
        except (TypeError, ValueError):
            pass
    # Fold case, whitespace, and light punctuation so "Warp Records" and "warp records" agree.
    return re.sub(r"[\s\-_]+", " ", text).strip().casefold()


def _prefer_representative(field_name: str, values: List[Tuple[float, Any]]) -> Any:
    """Pick the best spelling among agreeing observations (more precise date,
    else highest-weight source, else mixed-case over all-lower/all-upper)."""
    fname = str(field_name or "").strip().lower()
    if fname in ("date", "originaldate"):
        # Longer ISO date (YYYY-MM-DD > YYYY-MM > YYYY) wins within agreeing year.
        return max(values, key=lambda pair: (len(str(pair[1]).strip()), pair[0]))[1]
    return max(
        values,
        key=lambda pair: (
            1 if (isinstance(pair[1], str) and pair[1] != pair[1].lower() and pair[1] != pair[1].upper()) else 0,
            pair[0],
        ),
    )[1]


def display_source_name(source: str) -> str:
    key = str(source or "").strip().lower()
    return _DISPLAY_SOURCE.get(key, source.strip() or "Unknown")


def format_provenance_summary(value: Any, sources: Sequence[str], *, locked: bool = False) -> str:
    """Format a human-readable provenance line, e.g. ``Warp (MusicBrainz + Qobuz agree)``."""
    if isinstance(value, (list, tuple)):
        val_str = ", ".join(str(v) for v in value if v is not None and str(v).strip())
    else:
        val_str = str(value or "").strip()
    names = list(dict.fromkeys(display_source_name(s) for s in (sources or ()) if s))
    if locked and not names:
        suffix = "locked"
    elif len(names) >= 2:
        suffix = f"{' + '.join(names)} agree" + (", locked" if locked else "")
    elif len(names) == 1:
        suffix = names[0] + (", locked" if locked else "")
    else:
        suffix = "unknown"
    return f"{val_str} ({suffix})" if val_str else f"({suffix})"


def resolve_field_consensus(
    field_name: str,
    observations: Sequence[Tuple[str, Any]],
) -> Optional[ConsensusResult]:
    """Choose the best value for ``field_name`` from ``[(source, value), ...]``."""
    cleaned: List[Tuple[str, Any, str, float]] = []
    seen_src = set()
    for raw_src, raw_val in observations or ():
        src = str(raw_src or "").strip().lower()
        if not src or src in seen_src:
            continue
        key = _norm_key(field_name, raw_val)
        if not key:
            continue
        seen_src.add(src)
        cleaned.append((src, raw_val, key, _source_weight(field_name, src)))

    if not cleaned:
        return None

    # A manual observation always wins unconditionally with confidence 1.0.
    for src, val, _key, _w in cleaned:
        if src == "manual":
            others = tuple((s, v) for s, v, _, _ in cleaned if s != "manual")
            return ConsensusResult(
                field_name=field_name,
                value=val,
                sources=("manual",),
                confidence=1.0,
                dissenting=others,
            )

    buckets: Dict[str, List[Tuple[str, Any, float]]] = {}
    for src, val, key, weight in cleaned:
        buckets.setdefault(key, []).append((src, val, weight))

    # Rank buckets by total authority weight, breaking ties by agreement count then max weight.
    ranked = sorted(
        buckets.items(),
        key=lambda item: (
            sum(w for _, _, w in item[1]),
            len(item[1]),
            max(w for _, _, w in item[1]),
        ),
        reverse=True,
    )
    win_key, win_entries = ranked[0]
    win_sources = tuple(s for s, _, _ in sorted(win_entries, key=lambda e: e[2], reverse=True))
    win_value = _prefer_representative(field_name, [(w, v) for _, v, w in win_entries])

    win_weight = sum(w for _, _, w in win_entries)
    total_weight = sum(w for _, _, _, w in cleaned)
    best_single = max(w for _, _, w in win_entries)

    # Multi-source agreement boosts confidence; dissent scales it down smoothly.
    agree_boost = 0.06 * (len(win_entries) - 1)
    agreement_ratio = win_weight / total_weight if total_weight > 0 else 1.0
    confidence = min(0.99, round((best_single + agree_boost) * (0.5 + 0.5 * agreement_ratio), 3))

    dissenting = tuple(
        (s, v) for k, entries in ranked[1:] for s, v, _ in entries
    )
    return ConsensusResult(
        field_name=field_name,
        value=win_value,
        sources=win_sources,
        confidence=confidence,
        dissenting=dissenting,
    )


def resolve_track_consensus(
    field_observations: Dict[str, Sequence[Tuple[str, Any]]],
) -> Dict[str, ConsensusResult]:
    """Run ``resolve_field_consensus`` across every field in ``field_observations``."""
    out: Dict[str, ConsensusResult] = {}
    for field_name, obs in (field_observations or {}).items():
        res = resolve_field_consensus(field_name, obs)
        if res is not None:
            out[field_name] = res
    return out


# ── SQLite persistence (lazy schema with read-only fast path) ────────────────

def _schema_present(cursor: Any) -> bool:
    names = {
        row[0]
        for row in cursor.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','index')"
        ).fetchall()
    }
    return "lib2_tag_provenance" in names and "idx_lib2_tag_provenance_track" in names


def ensure_provenance_schema(cursor: Any) -> None:
    if _schema_present(cursor):
        return
    cursor.execute(LIB2_TAG_PROVENANCE_DDL)
    for sql in _INDEXES:
        cursor.execute(sql)
    exists = cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_tracks'"
    ).fetchone()
    if exists:
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_lib2_tracks_provenance_delete
            AFTER DELETE ON lib2_tracks
            FOR EACH ROW
            BEGIN
                DELETE FROM lib2_tag_provenance WHERE track_id = OLD.id;
            END
        """)


def record_field_provenance(
    conn: Any,
    track_id: int,
    field_name: str,
    value: Any,
    sources: Iterable[str],
    confidence: float,
) -> None:
    cur = conn.cursor()
    ensure_provenance_schema(cur)
    val_text = ", ".join(str(v) for v in value) if isinstance(value, (list, tuple)) else str(value or "")
    src_list = [str(s).strip().lower() for s in (sources or ()) if str(s or "").strip()]
    cur.execute(
        """
        INSERT INTO lib2_tag_provenance (track_id, field_name, value_text, sources_json, confidence, updated_at)
        VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(track_id, field_name) DO UPDATE SET
            value_text = excluded.value_text,
            sources_json = excluded.sources_json,
            confidence = excluded.confidence,
            updated_at = CURRENT_TIMESTAMP
        """,
        (int(track_id), str(field_name).strip().lower(), val_text, json.dumps(src_list), float(confidence)),
    )


def record_track_consensus(conn: Any, track_id: int, consensus_map: Dict[str, ConsensusResult]) -> int:
    count = 0
    for field_name, res in (consensus_map or {}).items():
        record_field_provenance(conn, track_id, field_name, res.value, res.sources, res.confidence)
        count += 1
    return count


def get_track_provenance(conn: Any, track_id: int) -> Dict[str, Dict[str, Any]]:
    """Return ``{field_name: {value, sources, confidence, summary}}`` for ``track_id``."""
    cur = conn.cursor()
    if not _schema_present(cur):
        return {}
    rows = cur.execute(
        "SELECT field_name, value_text, sources_json, confidence, updated_at "
        "FROM lib2_tag_provenance WHERE track_id = ?",
        (int(track_id),),
    ).fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        field_name = str(row[0])
        val_text = row[1]
        try:
            sources = json.loads(row[2]) if row[2] else []
        except Exception:  # noqa: BLE001
            sources = []
        conf = float(row[3] or 0.0)
        out[field_name] = {
            "value": val_text,
            "sources": sources,
            "confidence": conf,
            "summary": format_provenance_summary(val_text, sources),
            "updated_at": row[4],
        }
    return out


__all__ = [
    "ConsensusResult",
    "display_source_name",
    "format_provenance_summary",
    "resolve_field_consensus",
    "resolve_track_consensus",
    "ensure_provenance_schema",
    "record_field_provenance",
    "record_track_consensus",
    "get_track_provenance",
]
