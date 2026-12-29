"""100% CC0 static taste-map pack loader and offline local recommender.

Design:
* Strictly consumes CC0-1.0 open datasets (MusicBrainz + ListenBrainz
  co-listening / genre-share aggregations), never scraping or redistributing
  third-party proprietary dumps.
* Pack format (``taste-map-v1.json.gz``): gzipped JSON carrying quantized
  Int8 artist embeddings ([-127, 127]), global genre shares, and listener
  counts so a ~50k-artist map fits comfortably in a few megabytes and runs
  100% locally in milliseconds with zero outbound API calls at query time.
* Pack refresh uses ETag + SHA-256 verification against a configurable
  manifest URL (defaulting to GitHub Releases) with atomic cache swap.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import requests

from utils.logging_config import get_logger

logger = get_logger("discovery.taste_map")

DEFAULT_PACK_CACHE_SUBDIR = "cc0_packs"
TASTE_MAP_FILENAME = "taste-map-v1.json.gz"
TASTE_MAP_META_FILENAME = "taste-map-v1.meta.json"
DEFAULT_REFRESH_INTERVAL_SECONDS = 7 * 24 * 3600  # weekly ETag check
DEFAULT_HTTP_TIMEOUT_SECONDS = 25


@dataclass(frozen=True)
class TasteMapArtist:
    mbid: str
    name: str
    genres: Tuple[str, ...]
    listeners: int
    vec: Tuple[int, ...]  # quantized Int8 in [-127, 127]
    obscurity_rank: float = 0.5  # 0.0 = most mainstream, 1.0 = most obscure


@dataclass
class TasteMapIndex:
    version: int
    license_name: str
    dimensions: int
    scale: float
    generated_at: Optional[str]
    artists: Dict[str, TasteMapArtist] = field(default_factory=dict)
    genre_shares: Dict[str, float] = field(default_factory=dict)
    _name_to_mbid: Dict[str, str] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "TasteMapIndex":
        if not isinstance(payload, Mapping):
            raise ValueError("Taste-map payload must be a mapping")
        version = int(payload.get("version") or 1)
        license_name = str(payload.get("license") or "CC0-1.0")
        dims = int(payload.get("dimensions") or 0)
        scale = float(payload.get("scale") or 127.0)
        if scale <= 0:
            scale = 127.0
        generated_at = payload.get("generated_at")

        raw_artists = payload.get("artists") or {}
        entries: List[Tuple[str, str, Tuple[str, ...], int, Tuple[int, ...]]] = []
        if isinstance(raw_artists, Mapping):
            for mbid, info in raw_artists.items():
                if not isinstance(info, Mapping):
                    continue
                vec_raw = info.get("vec") or []
                if not isinstance(vec_raw, Sequence) or isinstance(vec_raw, (str, bytes)):
                    continue
                vec = tuple(max(-127, min(127, int(v))) for v in vec_raw)
                if not vec:
                    continue
                if dims == 0:
                    dims = len(vec)
                if len(vec) != dims:
                    continue
                name = str(info.get("name") or "").strip()
                genres = tuple(
                    str(g).strip().lower()
                    for g in (info.get("genres") or [])
                    if isinstance(g, str) and g.strip()
                )
                listeners = max(0, int(info.get("listeners") or 0))
                entries.append((str(mbid), name, genres, listeners, vec))

        # Rank artists by listener count descending to compute obscurity percentile.
        entries.sort(key=lambda row: (-row[3], row[0]))
        total = max(1, len(entries))
        artists: Dict[str, TasteMapArtist] = {}
        name_map: Dict[str, str] = {}
        for idx, (mbid, name, genres, listeners, vec) in enumerate(entries):
            obscurity = idx / max(1, total - 1) if total > 1 else 0.5
            artists[mbid] = TasteMapArtist(
                mbid=mbid,
                name=name,
                genres=genres,
                listeners=listeners,
                vec=vec,
                obscurity_rank=obscurity,
            )
            if name:
                key = name.lower()
                if key not in name_map:
                    name_map[key] = mbid

        raw_shares = payload.get("genre_shares") or {}
        genre_shares: Dict[str, float] = {}
        if isinstance(raw_shares, Mapping):
            for g, share in raw_shares.items():
                try:
                    val = float(share)
                except (TypeError, ValueError):
                    continue
                if val > 0:
                    genre_shares[str(g).strip().lower()] = val

        return cls(
            version=version,
            license_name=license_name,
            dimensions=dims,
            scale=scale,
            generated_at=str(generated_at) if generated_at else None,
            artists=artists,
            genre_shares=genre_shares,
            _name_to_mbid=name_map,
        )

    @classmethod
    def load_file(cls, path: Path | str) -> "TasteMapIndex":
        file_path = Path(path)
        if file_path.suffix == ".gz":
            with gzip.open(file_path, "rt", encoding="utf-8") as fh:
                payload = json.load(fh)
        else:
            with file_path.open("r", encoding="utf-8") as fh:
                payload = json.load(fh)
        return cls.from_payload(payload)

    def resolve_mbid(self, *, mbid: Optional[str] = None, name: Optional[str] = None) -> Optional[str]:
        if mbid and mbid in self.artists:
            return mbid
        if name:
            return self._name_to_mbid.get(name.strip().lower())
        return None

    def obscurity_percentile(self, mbid: str) -> Optional[float]:
        """Return 0..100 obscurity percentile (higher = more obscure)."""
        artist = self.artists.get(mbid)
        if artist is None:
            return None
        return round(artist.obscurity_rank * 100.0, 1)

    def compute_taste_vector(
        self,
        listening_entries: Iterable[Mapping[str, Any]],
    ) -> Tuple[Optional[List[float]], List[str]]:
        """Compute L2-normalized user taste vector from listening history.

        Weight formula: ``log1p(plays) + 6 * log1p(recent_plays)``.
        Returns ``(unit_vector, matched_mbids)``.
        """
        if self.dimensions <= 0 or not self.artists:
            return None, []
        accum = [0.0] * self.dimensions
        matched: List[str] = []
        inv_scale = 1.0 / self.scale

        for entry in listening_entries:
            if not isinstance(entry, Mapping):
                continue
            mbid = self.resolve_mbid(
                mbid=entry.get("mbid") or entry.get("artist_mbid"),
                name=entry.get("name") or entry.get("artist_name"),
            )
            if not mbid:
                continue
            plays = max(0.0, float(entry.get("plays") or entry.get("play_count") or 0.0))
            recent = max(0.0, float(entry.get("recent_plays") or 0.0))
            weight = math.log1p(plays) + 6.0 * math.log1p(recent)
            if weight <= 0.0:
                continue
            artist = self.artists[mbid]
            matched.append(mbid)
            for i, qv in enumerate(artist.vec):
                accum[i] += weight * (qv * inv_scale)

        norm = math.sqrt(sum(x * x for x in accum))
        if norm <= 1e-12:
            return None, matched
        return [x / norm for x in accum], matched

    def recommend_artists(
        self,
        listening_entries: Iterable[Mapping[str, Any]],
        *,
        limit: int = 25,
        exclude_mbids: Optional[Iterable[str]] = None,
        min_listeners: int = 0,
    ) -> List[Dict[str, Any]]:
        """Offline cosine/dot-product artist recommendations from the CC0 vector map."""
        user_vec, matched = self.compute_taste_vector(listening_entries)
        if user_vec is None:
            return []
        excluded = set(matched)
        if exclude_mbids:
            excluded.update(str(m) for m in exclude_mbids if m)

        inv_scale = 1.0 / self.scale
        scored: List[Tuple[float, TasteMapArtist]] = []
        for mbid, artist in self.artists.items():
            if mbid in excluded:
                continue
            if artist.listeners < min_listeners:
                continue
            dot = 0.0
            norm_sq = 0.0
            for uv, qv in zip(user_vec, artist.vec, strict=True):
                fv = qv * inv_scale
                dot += uv * fv
                norm_sq += fv * fv
            if norm_sq <= 1e-12 or dot <= 0.0:
                continue
            sim = dot / math.sqrt(norm_sq)
            scored.append((sim, artist))

        scored.sort(key=lambda pair: (-pair[0], -pair[1].listeners, pair[1].mbid))
        safe_limit = max(1, min(int(limit or 25), 100))
        return [
            {
                "mbid": artist.mbid,
                "name": artist.name,
                "genres": list(artist.genres),
                "listeners": artist.listeners,
                "score": round(sim, 4),
                "obscurity_percentile": round(artist.obscurity_rank * 100.0, 1),
                "source": "cc0_taste_map",
            }
            for sim, artist in scored[:safe_limit]
        ]

    def genre_lift(
        self,
        user_genre_shares: Mapping[str, float],
        *,
        top_n: int = 10,
    ) -> List[Dict[str, Any]]:
        """Compare profile genre shares against the global CC0 baseline.

        Returns genres sorted by lift ratio (``user_share / max(global_share, 0.001)``).
        """
        results: List[Dict[str, Any]] = []
        for raw_genre, raw_share in user_genre_shares.items():
            genre = str(raw_genre).strip().lower()
            try:
                user_share = float(raw_share)
            except (TypeError, ValueError):
                continue
            if not genre or user_share <= 0:
                continue
            global_share = self.genre_shares.get(genre, 0.001)
            lift = user_share / max(global_share, 0.001)
            results.append({
                "genre": genre,
                "user_share": round(user_share, 4),
                "global_share": round(global_share, 4),
                "lift": round(lift, 2),
            })
        results.sort(key=lambda r: (-r["lift"], -r["user_share"], r["genre"]))
        return results[: max(1, min(int(top_n or 10), 50))]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def sync_cc0_pack(
    cache_dir: Path | str,
    manifest_url: str,
    *,
    pack_key: str = "taste_map",
    target_filename: str = TASTE_MAP_FILENAME,
    meta_filename: str = TASTE_MAP_META_FILENAME,
    min_interval_seconds: int = DEFAULT_REFRESH_INTERVAL_SECONDS,
    force: bool = False,
    http_get: Any = None,
) -> Dict[str, Any]:
    """ETag + SHA-256 verified sync for a CC0 static discovery pack.

    Manifest schema:
    ``{"packs": {"taste_map": {"url": "...", "sha256": "...", "license": "CC0-1.0"}}}``
    """
    cache_path = Path(cache_dir)
    pack_file = cache_path / target_filename
    meta_file = cache_path / meta_filename
    meta: Dict[str, Any] = {}
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}

    now = time.time()
    last_checked = float(meta.get("checked_at") or 0.0)
    if not force and pack_file.exists() and (now - last_checked) < min_interval_seconds:
        return {"status": "fresh", "path": str(pack_file), "sha256": meta.get("sha256")}

    getter = http_get or requests.get
    headers: Dict[str, str] = {"Accept": "application/json"}
    if meta.get("manifest_etag") and not force:
        headers["If-None-Match"] = str(meta["manifest_etag"])

    resp = getter(manifest_url, headers=headers, timeout=DEFAULT_HTTP_TIMEOUT_SECONDS)
    if resp.status_code == 304 and pack_file.exists():
        meta["checked_at"] = now
        _atomic_write_bytes(meta_file, json.dumps(meta, indent=2).encode("utf-8"))
        return {"status": "not_modified", "path": str(pack_file), "sha256": meta.get("sha256")}
    if resp.status_code != 200:
        raise RuntimeError(f"Manifest fetch failed with HTTP {resp.status_code}")

    manifest = resp.json()
    packs = manifest.get("packs") if isinstance(manifest, dict) else None
    entry = packs.get(pack_key) if isinstance(packs, dict) else None
    if not isinstance(entry, dict) or not entry.get("url") or not entry.get("sha256"):
        raise ValueError(f"Manifest missing valid pack entry for {pack_key!r}")

    expected_sha = str(entry["sha256"]).strip().lower()
    if pack_file.exists() and meta.get("sha256") == expected_sha and not force:
        meta["checked_at"] = now
        meta["manifest_etag"] = resp.headers.get("ETag")
        _atomic_write_bytes(meta_file, json.dumps(meta, indent=2).encode("utf-8"))
        return {"status": "up_to_date", "path": str(pack_file), "sha256": expected_sha}

    pack_resp = getter(str(entry["url"]), timeout=DEFAULT_HTTP_TIMEOUT_SECONDS)
    if pack_resp.status_code != 200:
        raise RuntimeError(f"Pack download failed with HTTP {pack_resp.status_code}")
    raw_bytes = pack_resp.content
    actual_sha = _sha256_bytes(raw_bytes)
    if actual_sha != expected_sha:
        raise ValueError(
            f"SHA-256 mismatch for {pack_key}: expected {expected_sha}, got {actual_sha}"
        )

    _atomic_write_bytes(pack_file, raw_bytes)
    new_meta = {
        "checked_at": now,
        "updated_at": now,
        "sha256": actual_sha,
        "license": str(entry.get("license") or "CC0-1.0"),
        "manifest_etag": resp.headers.get("ETag"),
        "url": str(entry["url"]),
    }
    _atomic_write_bytes(meta_file, json.dumps(new_meta, indent=2).encode("utf-8"))
    return {"status": "updated", "path": str(pack_file), "sha256": actual_sha}


def get_cached_taste_map(cache_dir: Path | str) -> Optional[TasteMapIndex]:
    pack_file = Path(cache_dir) / TASTE_MAP_FILENAME
    if not pack_file.exists():
        return None
    try:
        return TasteMapIndex.load_file(pack_file)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to load cached taste-map pack %s: %s", pack_file, exc)
        return None
