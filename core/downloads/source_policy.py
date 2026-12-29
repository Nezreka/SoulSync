"""Shared source-selection policy for every download entry point.

The legacy orchestrator and Library-v2 acquisition must interpret source mode,
hybrid order and quality-profile search mode identically.  This module is the
pure contract; callers keep ownership of network I/O and candidate parsing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, Tuple


SEARCH_MODE_PRIORITY = "priority"
SEARCH_MODE_BEST_QUALITY = "best_quality"
SEARCH_MODES = frozenset({SEARCH_MODE_PRIORITY, SEARCH_MODE_BEST_QUALITY})

# Streaming plugins (and Torrent/Usenet) stamp their canonical source name as
# the download's "username"; Soulseek uses the real peer name instead, so
# anything not in this set is a Soulseek peer. Single source of truth for
# every consumer that needs to bucket a username by source (retry budgeting,
# engine-status fallback, candidate-source inference) — they used to each
# hardcode their own copy, which silently drifted apart whenever a new source
# was added to one copy and not the others.
STREAMING_SOURCE_NAMES = frozenset((
    'youtube', 'tidal', 'qobuz', 'hifi', 'deezer_dl', 'lidarr', 'soundcloud',
    'amazon', 'torrent', 'usenet', 'friend', 'plugin',
))

# The subset of STREAMING_SOURCE_NAMES that are release-grabbing sources
# (whole-release download engines), not per-track streaming rippers.
RELEASE_SOURCE_NAMES = frozenset(('torrent', 'usenet'))


def canonical_source_name(value: Any) -> Optional[str]:
    """Normalize config aliases without initializing the plugin registry."""
    name = str(value or "").strip().lower()
    if not name:
        return None
    return {"deezer_dl": "deezer"}.get(name, name)


def album_source_order(track_order: Sequence[Any], config_get: Callable[..., Any]) -> list:
    """The order a whole album tries the sources in, in hybrid mode.

    ``download_source.album_hybrid_order`` only rearranges the sources the
    track order already has on: one it names that isn't on is ignored (it
    turns nothing on), and one it leaves out keeps its place after the ones
    it names. Empty, or not a list: the album order is the track order.

    So "torrent first for albums" doesn't also make torrent first for
    singles, and "soulseek, deezer, torrent" can still give torrent the
    whole album: the album flow takes the album-capable sources at the head
    of this order (core/downloads/master.py)."""
    track = [s for s in (track_order or []) if canonical_source_name(s)]
    try:
        wanted = config_get("download_source.album_hybrid_order", []) or []
    except Exception:  # noqa: BLE001 - unreadable: the track order
        wanted = []
    if not isinstance(wanted, (list, tuple)) or not wanted:
        return list(track)
    by_name = {}
    for raw in track:
        by_name.setdefault(canonical_source_name(raw), raw)
    out, taken = [], set()
    for raw in wanted:
        name = canonical_source_name(raw)
        if name in by_name and name not in taken:
            out.append(by_name[name])
            taken.add(name)
    out += [raw for raw in track if canonical_source_name(raw) not in taken]
    return out


def place_friends(mode: Any, order: Sequence[Any], on: bool, *, primary: Any = "", secondary: Any = "",
                  name: str = "friend") -> tuple:
    """(mode, order) with friends' servers (core/friends) after every source of
    your own while the wishlist searches one, unless the order already places
    them. with a single source on, that source and the friends are the order;
    torrent, usenet and lidarr alone take whole releases, and stay alone.
    plugins that download (``name``) are placed by the same rule."""
    order = list(order or [])
    if not on:
        return mode, order
    if mode == "hybrid":
        order = order or [s for s in (primary, secondary) if s]
    elif mode not in ("torrent", "usenet", "lidarr", name):
        mode, order = "hybrid", [mode]
    if mode == "hybrid" and name not in order:
        order.append(name)
    return mode, order


@dataclass(frozen=True)
class SourcePolicy:
    mode: str
    search_mode: str
    source_chain: Tuple[str, ...]
    rank_candidates_by_quality: bool = False

    @property
    def search_all_sources(self) -> bool:
        return (
            self.mode == "hybrid"
            and self.search_mode == SEARCH_MODE_BEST_QUALITY
        )

    @property
    def quality_first(self) -> bool:
        return (
            self.search_mode == SEARCH_MODE_BEST_QUALITY
            or self.rank_candidates_by_quality
        )

    @property
    def source_priorities(self) -> Mapping[str, int]:
        return {source: index for index, source in enumerate(self.source_chain)}

    def permits(self, source: str) -> bool:
        return canonical_source_name(source) in self.source_chain


def resolve_source_policy(
    *,
    mode: Any,
    hybrid_order: Sequence[Any] = (),
    hybrid_primary: Any = "soulseek",
    hybrid_secondary: Any = "youtube",
    search_mode: Any = SEARCH_MODE_PRIORITY,
    rank_candidates_by_quality: Any = False,
    normalize: Optional[Callable[[Any], Optional[str]]] = None,
    available_sources: Optional[Iterable[str]] = None,
) -> SourcePolicy:
    """Resolve one deterministic source chain from existing settings."""
    normalizer = normalize or canonical_source_name
    resolved_mode = str(mode or "soulseek").strip().lower()
    resolved_search_mode = str(search_mode or SEARCH_MODE_PRIORITY).strip().lower()
    if resolved_search_mode not in SEARCH_MODES:
        resolved_search_mode = SEARCH_MODE_PRIORITY

    available_order = tuple(
        source
        for item in (available_sources or ())
        if (source := canonical_source_name(item))
    )
    available = set(available_order) if available_sources is not None else None

    def accepted(value: Any) -> Optional[str]:
        source = normalizer(value)
        source = canonical_source_name(source)
        if not source:
            return None
        if available is not None and source not in available:
            return None
        return source

    if resolved_mode != "hybrid":
        source = accepted(resolved_mode)
        fallback = accepted("soulseek") or (available_order[0] if available_order else None)
        chain = (source or fallback,) if source or fallback else ()
    else:
        ordered = []
        seen = set()
        if hybrid_order:
            # the old orchestrator dropped a name in the order that nothing
            # answers to. it never put soulseek in an order that left it out.
            for raw in hybrid_order:
                source = accepted(raw)
                if source and source not in seen:
                    ordered.append(source)
                    seen.add(source)
        else:
            # primary/secondary (the old two-slot setting): an obsolete or
            # unavailable slot falls back to soulseek, and a secondary equal
            # to the primary takes the next source there is, so hybrid still
            # means two.
            primary = accepted(hybrid_primary) or accepted("soulseek")
            secondary = accepted(hybrid_secondary) or accepted("soulseek")
            if primary:
                ordered.append(primary)
                seen.add(primary)
            if secondary and secondary == primary:
                secondary = next(
                    (name for name in available_order if name != primary), None)
            if secondary and secondary not in seen:
                ordered.append(secondary)
                seen.add(secondary)
        if not ordered:
            fallback = accepted("soulseek") or (
                available_order[0] if available_order else None
            )
            if fallback:
                ordered.append(fallback)
        chain = tuple(ordered)

    return SourcePolicy(
        mode=resolved_mode,
        search_mode=resolved_search_mode,
        source_chain=chain,
        rank_candidates_by_quality=bool(rank_candidates_by_quality),
    )


def source_policy_from_settings(
    config_get: Callable[[str, Any], Any],
    *,
    profile: Optional[Mapping[str, Any]] = None,
    normalize: Optional[Callable[[Any], Optional[str]]] = None,
    available_sources: Optional[Iterable[str]] = None,
    friends: bool = False,
    plugins: bool = False,
) -> SourcePolicy:
    profile = dict(profile or {})
    primary = config_get("download_source.hybrid_primary", "soulseek")
    secondary = config_get("download_source.hybrid_secondary", "youtube")
    mode, order = place_friends(
        config_get("download_source.mode", "soulseek"),
        config_get("download_source.hybrid_order", []) or [],
        friends, primary=primary, secondary=secondary)
    mode, order = place_friends(mode, order, plugins, primary=primary, secondary=secondary, name="plugin")
    return resolve_source_policy(
        mode=mode,
        hybrid_order=order,
        hybrid_primary=primary,
        hybrid_secondary=secondary,
        search_mode=profile.get("search_mode", SEARCH_MODE_PRIORITY),
        rank_candidates_by_quality=profile.get("rank_candidates_by_quality", False),
        normalize=normalize,
        available_sources=available_sources,
    )


__all__ = [
    "SEARCH_MODE_BEST_QUALITY",
    "SEARCH_MODE_PRIORITY",
    "SEARCH_MODES",
    "STREAMING_SOURCE_NAMES",
    "RELEASE_SOURCE_NAMES",
    "SourcePolicy",
    "canonical_source_name",
    "place_friends",
    "resolve_source_policy",
    "source_policy_from_settings",
]
