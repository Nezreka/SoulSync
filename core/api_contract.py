"""Formal capability-flagged API bootstrap contract (Phase 8.1).

Single source of truth for the unauthenticated ``GET /api/health/bootstrap``
response consumed by Web, Android, TV, Roku, and Electron Desktop clients to
negotiate feature support without hardcoding server version numbers.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

API_CONTRACT_VERSION = 1

# Stable capability flag registry (append-only; never rename existing flags)
API_FEATURES: Tuple[str, ...] = (
    "api.bootstrap.v1",
    "library.v2",
    "matching.hungarian",
    "discovery.editorial_explore",
    "discovery.cc0_packs",
    "metasync.depot_local_search",
    "friends.merged_library",
    "flows.ephemeral_staging",
    "party.sse",
    "party.pin",
    "shares.zip64",
    "plugins.sdk_v1",
    "mcp.dual_plugin_dev",
    "jobs.fenced_queue",
    "demo.guest_import",
)


def build_bootstrap_payload(
    *,
    server_version: str = "dev",
    extra_features: Optional[Iterable[str]] = None,
    sides_state: Optional[Dict[str, bool]] = None,
    mcp_enabled: bool = False,
) -> Dict[str, Any]:
    features: List[str] = list(API_FEATURES)
    if extra_features:
        for feat in extra_features:
            f = str(feat).strip()
            if f and f not in features:
                features.append(f)
    safe_mode = os.environ.get("SOULSYNC_SAFE_MODE", "").strip().lower() in ("1", "true", "yes", "on")
    return {
        "ok": True,
        "api": {
            "version": API_CONTRACT_VERSION,
            "features": features,
        },
        "server": {
            "version": str(server_version or "dev"),
            "safe_mode": safe_mode,
            "mcp_enabled": bool(mcp_enabled),
            "sides": dict(sides_state or {}),
        },
    }
