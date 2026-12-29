#!/usr/bin/env python3
"""Build 100% CC0 static discovery packs for SoulSync.

Generates:
* ``taste-map-v1.json.gz`` — quantized Int8 co-listening / genre-embedding
  artist map + global CC0 genre shares baseline.
* ``fresh-releases-v1.json.gz`` — ±90-day release calendar snapshot built
  exclusively from CC0 MusicBrainz / ListenBrainz inputs.
* ``manifest.json`` — SHA-256 checksums, sizes, and CC0-1.0 license metadata
  for GitHub Releases distribution.

Usage:
    python scripts/build_cc0_taste_map.py --output-dir dist/cc0-packs \\
        --artists-json path/to/cc0_artists.json \\
        --releases-json path/to/cc0_releases.json
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence, Tuple


def quantize_vector_int8(vec: Sequence[float], scale: float = 127.0) -> List[int]:
    """L2-normalize a float vector and quantize each coordinate into [-127, 127]."""
    norm = math.sqrt(sum(float(v) * float(v) for v in vec))
    if norm <= 1e-12:
        return [0 for _ in vec]
    return [
        max(-127, min(127, int(round((float(v) / norm) * scale))))
        for v in vec
    ]


def build_taste_map_payload(
    artists_input: Sequence[Mapping[str, Any]],
    *,
    dimensions: int = 32,
    generated_at: str | None = None,
) -> Dict[str, Any]:
    """Build a quantized Int8 CC0 taste-map payload from normalized CC0 inputs.

    Each artist input dict may supply:
      - ``mbid`` (str)
      - ``name`` (str)
      - ``genres`` (list[str])
      - ``listeners`` (int)
      - ``vector`` (optional list[float]; if omitted, derives a deterministic
        signed feature-hashing genre/co-listening embedding of size ``dimensions``)
    """
    ts = generated_at or datetime.now(timezone.utc).isoformat()
    genre_counter: Counter[str] = Counter()
    artists_out: Dict[str, Dict[str, Any]] = {}

    for row in artists_input:
        mbid = str(row.get("mbid") or "").strip()
        name = str(row.get("name") or "").strip()
        if not mbid or not name:
            continue
        genres = [
            str(g).strip().lower()
            for g in (row.get("genres") or [])
            if isinstance(g, str) and g.strip()
        ]
        listeners = max(0, int(row.get("listeners") or 0))
        weight = max(1, int(math.log1p(listeners) * 10))
        for g in genres:
            genre_counter[g] += weight

        raw_vec = row.get("vector")
        if isinstance(raw_vec, list) and len(raw_vec) == dimensions:
            qvec = quantize_vector_int8(raw_vec)
        else:
            # Deterministic signed random projection over genres + neighbor mbids
            accum = [0.0] * dimensions
            features: List[Tuple[str, float]] = [(f"g:{g}", 1.0) for g in genres]
            for nb in row.get("neighbors") or []:
                if isinstance(nb, str) and nb.strip():
                    features.append((f"n:{nb.strip().lower()}", 0.7))
            if not features:
                features.append((f"id:{mbid.lower()}", 1.0))
            for feat, fw in features:
                digest = hashlib.sha256(feat.encode("utf-8")).digest()
                for d in range(dimensions):
                    byte = digest[d % len(digest)]
                    sign = 1.0 if (byte & 1) else -1.0
                    mag = ((byte >> 1) / 127.0) * 0.5 + 0.5
                    accum[d] += sign * mag * fw
            qvec = quantize_vector_int8(accum)

        artists_out[mbid] = {
            "name": name,
            "genres": genres[:8],
            "listeners": listeners,
            "vec": qvec,
        }

    total_genre_weight = sum(genre_counter.values()) or 1
    genre_shares = {
        g: round(cnt / total_genre_weight, 6)
        for g, cnt in genre_counter.most_common(500)
    }

    return {
        "version": 1,
        "license": "CC0-1.0",
        "sources": ["MusicBrainz CC0", "ListenBrainz CC0"],
        "generated_at": ts,
        "dimensions": dimensions,
        "scale": 127.0,
        "artist_count": len(artists_out),
        "genre_shares": genre_shares,
        "artists": artists_out,
    }


def build_fresh_releases_payload(
    releases_input: Sequence[Mapping[str, Any]],
    *,
    generated_at: str | None = None,
) -> Dict[str, Any]:
    ts = generated_at or datetime.now(timezone.utc).isoformat()
    cleaned: List[Dict[str, Any]] = []
    for raw in releases_input:
        rg = str(raw.get("release_group_mbid") or "").strip()
        title = str(raw.get("title") or "").strip()
        artist = str(raw.get("artist_name") or "").strip()
        rdate = str(raw.get("release_date") or "").strip()[:10]
        if not (rg and title and artist and len(rdate) == 10):
            continue
        cleaned.append({
            "release_group_mbid": rg,
            "title": title,
            "artist_name": artist,
            "artist_mbid": str(raw.get("artist_mbid") or "").strip() or None,
            "release_date": rdate,
            "primary_type": str(raw.get("primary_type") or "Album").strip(),
            "genres": [
                str(g).strip().lower()
                for g in (raw.get("genres") or [])
                if isinstance(g, str) and g.strip()
            ][:6],
        })
    return {
        "version": 1,
        "license": "CC0-1.0",
        "sources": ["MusicBrainz CC0"],
        "generated_at": ts,
        "release_count": len(cleaned),
        "releases": cleaned,
    }


def _write_gzip_json(path: Path, payload: Mapping[str, Any]) -> Tuple[str, int]:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    compressed = gzip.compress(raw, compresslevel=9, mtime=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(compressed)
    return hashlib.sha256(compressed).hexdigest(), len(compressed)


def build_packs(
    output_dir: Path,
    *,
    artists_input: Sequence[Mapping[str, Any]],
    releases_input: Sequence[Mapping[str, Any]],
    base_url: str = "",
    dimensions: int = 32,
) -> Dict[str, Any]:
    ts = datetime.now(timezone.utc).isoformat()
    taste_payload = build_taste_map_payload(artists_input, dimensions=dimensions, generated_at=ts)
    fresh_payload = build_fresh_releases_payload(releases_input, generated_at=ts)

    taste_path = output_dir / "taste-map-v1.json.gz"
    fresh_path = output_dir / "fresh-releases-v1.json.gz"
    taste_sha, taste_size = _write_gzip_json(taste_path, taste_payload)
    fresh_sha, fresh_size = _write_gzip_json(fresh_path, fresh_payload)

    prefix = base_url.rstrip("/")
    manifest = {
        "version": 1,
        "license": "CC0-1.0",
        "generated_at": ts,
        "packs": {
            "taste_map": {
                "filename": taste_path.name,
                "url": f"{prefix}/{taste_path.name}" if prefix else taste_path.name,
                "sha256": taste_sha,
                "bytes": taste_size,
                "license": "CC0-1.0",
            },
            "fresh_releases": {
                "filename": fresh_path.name,
                "url": f"{prefix}/{fresh_path.name}" if prefix else fresh_path.name,
                "sha256": fresh_sha,
                "bytes": fresh_size,
                "license": "CC0-1.0",
            },
        },
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build CC0 SoulSync discovery packs")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--artists-json", type=Path, default=None)
    parser.add_argument("--releases-json", type=Path, default=None)
    parser.add_argument("--base-url", default="")
    parser.add_argument("--dimensions", type=int, default=32)
    args = parser.parse_args(argv)

    artists = json.loads(args.artists_json.read_text(encoding="utf-8")) if args.artists_json else []
    releases = json.loads(args.releases_json.read_text(encoding="utf-8")) if args.releases_json else []
    manifest = build_packs(
        args.output_dir,
        artists_input=artists,
        releases_input=releases,
        base_url=args.base_url,
        dimensions=args.dimensions,
    )
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
