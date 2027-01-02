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
# so many songs of a batch have to fail from a folder before the rest stop
# using it: one refused file is that song's matter, not the folder's (#3228)
SONGS_TO_GIVE_UP = 2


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


def key(source: Any) -> str:
    """one uploader's folder, as the batch remembers it"""
    return f"{(source or {}).get('username')}:{(source or {}).get('folder_path', '')}"


def song_failed(batch: dict, source_key: str, task_id: str) -> bool:
    """this song got nothing (more) out of the folder and searches by itself.
    true: it was one too many, and the folder is out for the whole batch.

    the first one used to end it, and the rest of an album came from wherever
    each search led (#3228). call it with the tasks lock held."""
    missed = batch.setdefault('folder_misses', {}).setdefault(source_key, set())
    missed.add(task_id)
    if len(missed) < SONGS_TO_GIVE_UP:
        return False
    batch.setdefault('failed_sources', set()).add(source_key)
    batch['last_good_source'] = None
    batch['source_folder_tracks'] = None
    return True


def stays(batch: dict, tasks: dict, username: str, filename: str) -> bool:
    """is this file the one a song found elsewhere after it failed from the
    batch's folder? then the others still come from that folder, and not from
    where the odd one was found. call it with the tasks lock held."""
    for task_id in batch.get('folder_misses', {}).get(key(batch.get('last_good_source')), ()):
        task = tasks.get(task_id) or {}
        if task.get('username') == username and task.get('filename') == filename:
            return True
    return False
