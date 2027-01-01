"""One answer to "what genre is this album" (#3217).

An import merged what its sources said into the file, the library's album got
whatever provider wrote it first, and the two never met: the same album had two
genres, one for apps that read files and one for apps that ask SoulSync. This is
the one place that decides. The import writes its answer into the file and the
library album (core/library2/one_genre.py), and the Tools page's One Genre per
Album asks the same question about music that is already there.

* what is known of the album or the song itself counts. the artist's own genres
  only fill a blank: a composer's whole career is not one soundtrack's genre
* with a genre source picked in the settings, that one alone is the answer
  whenever it has any
* one spelling per genre, the genre list and Max genres, once, on the answer
"""

from __future__ import annotations

from typing import Any, Iterable, List, Optional, Sequence, Tuple

#: how close what a source said is to the album: its own genres, genres
#: nobody can say the source of, the artist's
OWN, UNKNOWN, ARTIST = 0, 1, 2

#: who decided, when it isn't one provider: several together, or only the artist
MERGED, FROM_ARTIST = "merged", "artist"

#: what one source said: (provider, how close, its genres)
Said = Tuple[Optional[str], int, Sequence[Any]]


def _names(genres: Any) -> List[str]:
    return [str(g).strip() for g in genres or () if str(g or "").strip()]


def _each_once(genres: Iterable[Any], cfg: Any) -> List[str]:
    """each genre once, in one spelling"""
    from core.genre_filter import _normalize_for_match
    from core.library2.genre_source import unify, unify_on
    from core.metadata.source import _genre_case
    names = _names(genres)
    if unify_on(cfg):
        names = unify(names)
    out, seen = [], set()
    for name in names:
        key = _normalize_for_match(name)
        if key and key not in seen:
            seen.add(key)
            out.append(_genre_case(name))
    return out


def decide(said: Iterable[Said], cfg: Any, *, names: Iterable[Any] = ()) -> Tuple[List[str], Optional[str]]:
    """the genres, and who they are from: a provider, MERGED, FROM_ARTIST or
    None when nobody had any. ``said`` in the order the sources count,
    ``names``: the artists, whose own names are no genre"""
    from core.genre_filter import filter_genres
    from core.genre_tree import max_genres
    from core.library2.genre_source import named_order
    # the limit counts on the answer, after the genre list and the duplicates
    most, heard = max_genres(cfg), []
    for provider, near, genres in said:
        kept = filter_genres(_names(genres), cfg, artist_names=list(names))
        if kept:
            heard.append((str(provider or "").strip().lower() or None, near, kept))
    for wanted in named_order(cfg):
        own = _each_once((g for provider, near, genres in heard
                          if provider == wanted and near == OWN for g in genres), cfg)
        if own:
            return own[:most], wanted
    for level in (OWN, UNKNOWN, ARTIST):
        here = [(provider, genres) for provider, near, genres in heard if near == level]
        if here:
            by = {provider for provider, _ in here}
            return (_each_once((g for _, genres in here for g in genres), cfg)[:most],
                    FROM_ARTIST if level == ARTIST else (next(iter(by)) if len(by) == 1 else None) or MERGED)
    return [], None


def remember(context: Any, metadata: Any, cfg: Any) -> None:
    """keep what the import wrote as the genre, for the library album"""
    if not isinstance(context, dict) or not isinstance(metadata, dict):
        return
    decided = metadata.get("_genre_decided")
    if decided is None and metadata.get("genre"):
        # no source answered after the download: its own genre is in the file
        genres, by = decide(
            [(metadata.get("source"), ARTIST if metadata.get("_genre_from_artist") else OWN,
              str(metadata["genre"]).split(","))],
            cfg, names=(metadata.get("artist"), metadata.get("album_artist")))
        decided = {"genres": genres, "by": by}
    if decided and decided.get("genres"):
        context["_genre_decided"] = {**decided, "by_song": bool(metadata.get("_genre_by_song"))}


__all__ = ["OWN", "UNKNOWN", "ARTIST", "MERGED", "FROM_ARTIST", "decide", "remember"]
