"""the next song of an album from the folder the last one came from.

web_server's _try_source_reuse walks the batch's last uploader folder before it
searches. what may be taken from that folder is decided here.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, List

# a folder isn't a search result: every song in it is by the right artist, so
# the title has to say more than it does for a search hit
FOLDER_BAR = 0.70
# what the search takes (find_best_slskd_matches_enhanced)
SEARCH_BAR = 0.58


def files_for(engine: Any, track: Any, files: Iterable[Any],
              say: Callable[[str], None] = lambda _line: None) -> List[Any]:
    """the folder's files that are this song, best first.

    a file the search refuses is refused here too. only the plain score was
    asked, so with "Automotivo (REMIX)" gone the uploader's slowed and sped up
    files came next, and for "Yi" the instrumental (#3208). the bar stays on
    the plain score: a right file keeps its place."""
    taken = []
    for file in files:
        plain = engine.calculate_slskd_match_confidence(track, file)
        score, version = (engine.calculate_slskd_match_confidence_enhanced(track, file)
                          if plain >= FOLDER_BAR else (0.0, 'not this song'))
        say(f"  Match '{track.name}' vs '{file.filename}' → confidence={plain:.3f}, as the search sees it "
            f"{score:.3f} ({version})")
        if plain >= FOLDER_BAR and score > SEARCH_BAR:
            file.confidence = score
            taken.append(file)
    taken.sort(key=lambda f: f.confidence, reverse=True)
    return taken


def already_tried(used_sources: Any, username: str, files: Iterable[Any]) -> bool:
    """has this task had a file of this folder before?

    then it failed: a task only comes back for another one. the task's own
    username used to be asked, but every retry clears it first, so the next
    try went straight back to the uploader who had just said no (#3208)."""
    used = used_sources or ()
    return any(f"{username}_{file.filename}" in used for file in files)
