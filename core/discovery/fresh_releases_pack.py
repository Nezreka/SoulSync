"""Daily 100% CC0 fresh-releases static pack (±90d MusicBrainz releases).

Gives SoulSync's Calendar and Artist Watchlist zero-quota local lookups
against a daily-refreshed CC0 snapshot without hammering upstream APIs.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from core.discovery.taste_map import sync_cc0_pack
from utils.logging_config import get_logger

logger = get_logger("discovery.fresh_releases_pack")

FRESH_RELEASES_FILENAME = "fresh-releases-v1.json.gz"
FRESH_RELEASES_META_FILENAME = "fresh-releases-v1.meta.json"
DEFAULT_DAILY_REFRESH_SECONDS = 24 * 3600


@dataclass(frozen=True)
class FreshRelease:
    release_group_mbid: str
    title: str
    artist_name: str
    artist_mbid: Optional[str]
    release_date: date
    primary_type: str
    genres: Tuple[str, ...]


class FreshReleasesPack:
    """In-memory index over the CC0 fresh-releases snapshot."""

    def __init__(
        self,
        releases: List[FreshRelease],
        *,
        version: int = 1,
        license_name: str = "CC0-1.0",
        generated_at: Optional[str] = None,
    ) -> None:
        self.version = version
        self.license_name = license_name
        self.generated_at = generated_at
        self.releases = sorted(releases, key=lambda r: (r.release_date, r.artist_name.lower(), r.title.lower()))

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "FreshReleasesPack":
        if not isinstance(payload, Mapping):
            raise ValueError("Fresh-releases payload must be a mapping")
        items: List[FreshRelease] = []
        for raw in payload.get("releases") or []:
            if not isinstance(raw, Mapping):
                continue
            rg_mbid = str(raw.get("release_group_mbid") or "").strip()
            title = str(raw.get("title") or "").strip()
            artist_name = str(raw.get("artist_name") or "").strip()
            date_str = str(raw.get("release_date") or "").strip()
            if not (rg_mbid and title and artist_name and date_str):
                continue
            try:
                parsed_date = date.fromisoformat(date_str[:10])
            except ValueError:
                continue
            genres = tuple(
                str(g).strip().lower()
                for g in (raw.get("genres") or [])
                if isinstance(g, str) and g.strip()
            )
            artist_mbid = str(raw.get("artist_mbid") or "").strip() or None
            primary_type = str(raw.get("primary_type") or "Album").strip()
            items.append(
                FreshRelease(
                    release_group_mbid=rg_mbid,
                    title=title,
                    artist_name=artist_name,
                    artist_mbid=artist_mbid,
                    release_date=parsed_date,
                    primary_type=primary_type,
                    genres=genres,
                )
            )
        return cls(
            items,
            version=int(payload.get("version") or 1),
            license_name=str(payload.get("license") or "CC0-1.0"),
            generated_at=str(payload["generated_at"]) if payload.get("generated_at") else None,
        )

    @classmethod
    def load_file(cls, path: Path | str) -> "FreshReleasesPack":
        file_path = Path(path)
        if file_path.suffix == ".gz":
            with gzip.open(file_path, "rt", encoding="utf-8") as fh:
                payload = json.load(fh)
        else:
            with file_path.open("r", encoding="utf-8") as fh:
                payload = json.load(fh)
        return cls.from_payload(payload)

    def query_releases(
        self,
        *,
        today: Optional[date] = None,
        days_back: int = 90,
        days_ahead: int = 90,
        artist_mbids: Optional[Iterable[str]] = None,
        artist_names: Optional[Iterable[str]] = None,
        genres: Optional[Iterable[str]] = None,
        primary_types: Optional[Iterable[str]] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        anchor = today or date.today()
        start = anchor - timedelta(days=max(0, int(days_back)))
        end = anchor + timedelta(days=max(0, int(days_ahead)))

        mbid_set: Set[str] = {str(m).strip().lower() for m in (artist_mbids or []) if m}
        name_set: Set[str] = {str(n).strip().lower() for n in (artist_names or []) if n}
        genre_set: Set[str] = {str(g).strip().lower() for g in (genres or []) if g}
        type_set: Set[str] = {str(t).strip().lower() for t in (primary_types or []) if t}
        filter_artists = bool(mbid_set or name_set)

        matches: List[Dict[str, Any]] = []
        for rel in self.releases:
            if rel.release_date < start or rel.release_date > end:
                continue
            if filter_artists:
                mbid_ok = bool(rel.artist_mbid and rel.artist_mbid.lower() in mbid_set)
                name_ok = rel.artist_name.lower() in name_set
                if not (mbid_ok or name_ok):
                    continue
            if genre_set and not genre_set.intersection(rel.genres):
                continue
            if type_set and rel.primary_type.lower() not in type_set:
                continue
            matches.append({
                "release_group_mbid": rel.release_group_mbid,
                "title": rel.title,
                "artist_name": rel.artist_name,
                "artist_mbid": rel.artist_mbid,
                "release_date": rel.release_date.isoformat(),
                "primary_type": rel.primary_type,
                "genres": list(rel.genres),
                "upcoming": rel.release_date > anchor,
                "source": "cc0_fresh_releases",
            })
        safe_limit = max(1, min(int(limit or 100), 500))
        return matches[:safe_limit]


def sync_fresh_releases_pack(
    cache_dir: Path | str,
    manifest_url: str,
    *,
    force: bool = False,
    http_get: Any = None,
) -> Dict[str, Any]:
    return sync_cc0_pack(
        cache_dir,
        manifest_url,
        pack_key="fresh_releases",
        target_filename=FRESH_RELEASES_FILENAME,
        meta_filename=FRESH_RELEASES_META_FILENAME,
        min_interval_seconds=DEFAULT_DAILY_REFRESH_SECONDS,
        force=force,
        http_get=http_get,
    )


def get_cached_fresh_releases_pack(cache_dir: Path | str) -> Optional[FreshReleasesPack]:
    pack_file = Path(cache_dir) / FRESH_RELEASES_FILENAME
    if not pack_file.exists():
        return None
    try:
        return FreshReleasesPack.load_file(pack_file)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to load cached fresh-releases pack %s: %s", pack_file, exc)
        return None
