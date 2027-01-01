"""The search queries an automatic download walks for one track.

The download worker and the library's Interactive Search ask the sources the
same questions, so a hit the automatic search could find shows up in the
interactive one too.
"""

from __future__ import annotations

import re
from typing import Any, List

from utils.logging_config import get_logger

logger = get_logger("downloads.search_queries")

# a word starting with "-" is a word to EXCLUDE on Soulseek: slskd moved the
# title's "-MIKU" to the end and found nothing, while the same search without
# the dash found the song (#2885). a lone " - " between words stays
_EXCLUDED_WORD = re.compile(r'(?<!\S)-+(?=\S)')


def strip_exclusion_dashes(query: str) -> str:
    """``query`` without the leading dashes that would turn a title word
    into one Soulseek leaves out."""
    return re.sub(r'\s{2,}', ' ', _EXCLUDED_WORD.sub('', query or '')).strip()


def linked_artist_names(artist_name: Any) -> List[str]:
    """the names this artist is linked under in the library. never raises."""
    if not str(artist_name or "").strip():
        return []
    try:
        from contextlib import closing

        from core.library2.alias_filing import linked_names
        from database.music_database import get_database
        with closing(get_database()._get_connection()) as conn:
            return linked_names(conn, artist_name)
    except Exception as exc:  # noqa: BLE001 - no library, no other names
        logger.debug("linked names of %r skipped: %s", artist_name, exc)
        return []


def automatic_search_queries(matching_engine: Any, track: Any, other_names: Any = ()) -> List[str]:
    """The matching engine's smart queries, then the legacy fallbacks: the
    title with the artist's first word, the bare title and the title without
    brackets, the last two only when distinctive enough to broadcast. Last the
    title with each of ``other_names`` the artist is linked under (#2948)."""
    from core.matching_engine import _collapse_spaced_characters

    artist_name = track.artists[0] if track.artists else None
    # the fallbacks take a spaced title collapsed too, like the engine's own
    # queries: spaced, slskd refuses it (#2352, #2758)
    track_name = _collapse_spaced_characters(track.name) or track.name

    queries = list(matching_engine.generate_download_queries(track))
    if artist_name:
        artist_words = artist_name.split()
        if artist_words:
            first_word = artist_words[0]
            if first_word.lower() == 'the' and len(artist_words) > 1:
                first_word = artist_words[1]
            if len(first_word) > 1:
                queries.append(f"{track_name} {first_word}".strip())

    # Add track-only query only when it is distinctive enough to broadcast.
    # generate_download_queries() already enforces this guard; the legacy
    # fallback must honor the same contract or short wishlist titles like
    # "Vortex" still fan out to hundreds of noisy Soulseek responses.
    if track_name.strip() and matching_engine._title_is_distinctive_enough_to_broadcast(track_name.strip()):
        queries.append(track_name.strip())

    cleaned_name = re.sub(r'\s*\([^)]*\)', '', track_name).strip()
    cleaned_name = re.sub(r'\s*\[[^\]]*\]', '', cleaned_name).strip()
    if (
        cleaned_name
        and cleaned_name.lower() != track_name.lower()
        and matching_engine._title_is_distinctive_enough_to_broadcast(cleaned_name)
    ):
        queries.append(cleaned_name.strip())

    queries.extend(f"{name} {cleaned_name or track_name}".strip() for name in other_names or () if name)

    # Release plugins add the known artist/album hint locally. Keeping album
    # queries out of this list avoids sending them to Soulseek or streaming
    # sources and preserves the hybrid source order.
    unique, seen = [], set()
    for query in queries:
        query = strip_exclusion_dashes(query)
        if query and query.lower() not in seen:
            unique.append(query)
            seen.add(query.lower())
    return unique


#: how many people may answer the search below. slskd stops at 250, and with no
#: title in it the song may sit with the 251st
ARTISTS_ALONE_RESPONSES = 1000


def artists_alone_query(track: Any) -> str:
    """The song's first two artists and nothing else, '' when it has one.

    Some titles get no answer from Soulseek at all ("RATATATA"), while the files
    are there and found by their artists (#3212). One artist's name alone would
    bring everything they ever made, two together are nearly only what they made
    together. Not one of ``automatic_search_queries``: it is asked once, last,
    and only on Soulseek."""
    from core.matching_engine import _collapse_spaced_characters

    names, seen = [], set()
    for artist in getattr(track, "artists", None) or ():
        name = strip_exclusion_dashes(_collapse_spaced_characters(str(artist or "")) or str(artist or "")).strip()
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return " ".join(names[:2]) if len(names) > 1 else ""


__all__ = ["ARTISTS_ALONE_RESPONSES", "artists_alone_query", "automatic_search_queries"]
