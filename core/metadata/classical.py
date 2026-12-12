"""Classical music tagging: MusicBrainz work/movement extraction and composer-first sort (Phase 9).

Handles:
- Extracting ``work``, ``musicbrainz_workid``, ``movement``, ``movementnumber``,
  ``movementtotal``, ``composer``, ``conductor``, ``lyricist``, and ``performer``
  from MusicBrainz recording/work relationships (plus structured title fallback
  like ``"Symphony No. 5 in C minor, Op. 67: I. Allegro con brio"``).
- Composer-first sorting (``albumartistsort`` / ``artistsort``) when classical
  music is detected and ``metadata_enhancement.classical_composer_first_sort``
  is enabled (default True).
- Setting ``grouping`` to the parent work name when not already populated so
  players group multi-movement works cleanly.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("metadata.classical")

CLASSICAL_GENRES = frozenset({
    "classical",
    "orchestral",
    "chamber music",
    "opera",
    "baroque",
    "renaissance",
    "contemporary classical",
    "modern classical",
    "choral",
    "symphony",
    "concerto",
    "sonata",
    "early music",
    "medieval",
    "string quartet",
})

# Matches "Work Title: I. Allegro con brio" or "Work Title: 2. Adagio"
_MOVEMENT_SPLIT_RE = re.compile(
    r"^(?P<work>.+?)\s*[:\-]\s*(?P<num>[IVXLCDM]+|\d+)\.\s*(?P<mov>.+)$"
)

_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

# Nobiliary particles that stay attached to the surname or follow the given name
# per MusicBrainz / library sort convention.
_SORT_PARTICLES = frozenset({"van", "von", "de", "del", "della", "di", "da", "du", "la", "le", "des", "der"})


def _roman_to_int(token: str) -> Optional[int]:
    s = (token or "").strip().upper()
    if not s:
        return None
    if s.isdigit():
        val = int(s)
        return val if val > 0 else None
    total = 0
    prev = 0
    for ch in reversed(s):
        v = _ROMAN_VALUES.get(ch)
        if v is None:
            return None
        if v < prev:
            total -= v
        else:
            total += v
            prev = v
    return total if total > 0 else None


def composer_sort_name(name: str, explicit_sort_name: Optional[str] = None) -> str:
    """Return 'Surname, Given Names' sort form for a composer.

    Prefers an explicit MusicBrainz ``sort-name`` when supplied; otherwise flips
    ``"Ludwig van Beethoven"`` -> ``"Beethoven, Ludwig van"`` and leaves names
    already containing a comma untouched.
    """
    if explicit_sort_name and str(explicit_sort_name).strip():
        return str(explicit_sort_name).strip()
    text = str(name or "").strip()
    if not text or "," in text:
        return text
    parts = text.split()
    if len(parts) <= 1:
        return text
    # Simple Picard/MB convention: last token is surname, preceding tokens follow comma.
    surname = parts[-1]
    given = " ".join(parts[:-1])
    return f"{surname}, {given}"


def split_work_and_movement(title: str) -> Tuple[Optional[str], Optional[str], Optional[int]]:
    """Split a classical title like 'Symphony No. 5: I. Allegro' into (work, movement, num)."""
    text = str(title or "").strip()
    if not text:
        return None, None, None
    m = _MOVEMENT_SPLIT_RE.match(text)
    if not m:
        return None, None, None
    work = m.group("work").strip()
    num_tok = m.group("num").strip()
    mov_body = m.group("mov").strip()
    mov_num = _roman_to_int(num_tok)
    movement = f"{num_tok}. {mov_body}"
    return work, movement, mov_num


def _iter_relations(entity: Any) -> Iterable[Dict[str, Any]]:
    if not isinstance(entity, dict):
        return ()
    rels = entity.get("relations") or entity.get("relation-list") or ()
    return [r for r in rels if isinstance(r, dict)]


def _extract_work_credits(work_obj: Dict[str, Any]) -> Dict[str, Any]:
    """Extract composers, lyricists, and parent work (if movement is 'parts' of a parent)."""
    composers: List[str] = []
    composer_sorts: List[str] = []
    lyricists: List[str] = []
    parent_work: Optional[Dict[str, Any]] = None
    movement_order: Optional[int] = None

    for rel in _iter_relations(work_obj):
        rtype = str(rel.get("type") or "").strip().lower()
        direction = str(rel.get("direction") or "").strip().lower()
        artist = rel.get("artist") if isinstance(rel.get("artist"), dict) else None
        if artist and rtype in ("composer", "writer"):
            aname = str(artist.get("name") or "").strip()
            if aname and aname not in composers:
                composers.append(aname)
                asort = str(artist.get("sort-name") or "").strip()
                composer_sorts.append(composer_sort_name(aname, asort))
        elif artist and rtype in ("lyricist", "librettist"):
            aname = str(artist.get("name") or "").strip()
            if aname and aname not in lyricists:
                lyricists.append(aname)
        elif rtype == "parts" and direction == "backward":
            target = rel.get("work") if isinstance(rel.get("work"), dict) else None
            if target:
                parent_work = target
                raw_order = rel.get("ordering-key")
                if raw_order is not None:
                    try:
                        movement_order = int(raw_order)
                    except (TypeError, ValueError):
                        movement_order = None

    return {
        "composers": composers,
        "composer_sorts": composer_sorts,
        "lyricists": lyricists,
        "parent_work": parent_work,
        "movement_order": movement_order,
    }


def extract_classical_from_recording(
    recording: Dict[str, Any],
    *,
    work_lookup: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Extract classical work/movement/composer/conductor metadata from a MusicBrainz
    recording payload.

    If ``work_lookup(work_id)`` is provided and the recording's linked work lacks
    nested relations, ``work_lookup`` is called to fetch the full work (including
    its composer and parent multi-movement work).
    """
    if not isinstance(recording, dict):
        return {}

    out: Dict[str, Any] = {}
    conductors: List[str] = []
    performers: List[str] = []
    linked_work: Optional[Dict[str, Any]] = None

    for rel in _iter_relations(recording):
        rtype = str(rel.get("type") or "").strip().lower()
        if rtype == "performance" and isinstance(rel.get("work"), dict):
            if linked_work is None:
                linked_work = rel["work"]
        elif rtype == "conductor" and isinstance(rel.get("artist"), dict):
            cname = str(rel["artist"].get("name") or "").strip()
            if cname and cname not in conductors:
                conductors.append(cname)
        elif rtype in ("instrument", "vocal", "orchestra", "performer") and isinstance(rel.get("artist"), dict):
            pname = str(rel["artist"].get("name") or "").strip()
            attrs = rel.get("attributes") or []
            role = str(attrs[0]).strip() if attrs else rtype
            entry = f"{pname} ({role})" if role and role != "performer" else pname
            if pname and entry not in performers:
                performers.append(entry)

    if conductors:
        out["conductor"] = conductors
    if performers:
        out["performer"] = performers

    if linked_work:
        work_id = str(linked_work.get("id") or "").strip()
        full_work = linked_work
        if work_id and not _iter_relations(linked_work) and work_lookup is not None:
            fetched = work_lookup(work_id)
            if isinstance(fetched, dict):
                full_work = fetched

        credits = _extract_work_credits(full_work)
        parent = credits["parent_work"]
        if parent is not None:
            parent_id = str(parent.get("id") or "").strip()
            parent_title = str(parent.get("title") or "").strip()
            mov_title = str(full_work.get("title") or "").strip()
            # Strip parent prefix if the movement work title repeats "Parent: Movement".
            if parent_title and mov_title.startswith(parent_title):
                trimmed = mov_title[len(parent_title):].lstrip(" :-\u2013\u2014").strip()
                if trimmed:
                    mov_title = trimmed
            if parent_title:
                out["work"] = parent_title
                out["grouping"] = parent_title
            if parent_id:
                out["musicbrainz_workid"] = parent_id
            elif work_id:
                out["musicbrainz_workid"] = work_id
            if mov_title:
                out["movement"] = mov_title
            if credits["movement_order"] is not None:
                out["movementnumber"] = str(credits["movement_order"])
            # Inherit composer from parent work if the movement work didn't repeat it.
            if not credits["composers"] and parent_id and work_lookup is not None:
                parent_full = work_lookup(parent_id)
                if isinstance(parent_full, dict):
                    p_credits = _extract_work_credits(parent_full)
                    credits["composers"] = p_credits["composers"]
                    credits["composer_sorts"] = p_credits["composer_sorts"]
                    if not credits["lyricists"]:
                        credits["lyricists"] = p_credits["lyricists"]
        else:
            w_title = str(full_work.get("title") or "").strip()
            split_w, split_m, split_num = split_work_and_movement(w_title)
            if split_w and split_m:
                out["work"] = split_w
                out["grouping"] = split_w
                out["movement"] = split_m
                if split_num is not None:
                    out["movementnumber"] = str(split_num)
            elif w_title:
                out["work"] = w_title
                out["grouping"] = w_title
            if work_id:
                out["musicbrainz_workid"] = work_id

        if credits["composers"]:
            out["composer"] = credits["composers"]
            out["composer_sort"] = credits["composer_sorts"]
        if credits["lyricists"]:
            out["lyricist"] = credits["lyricists"]
    else:
        # Fallback: parse structured work: movement from recording title if present.
        rec_title = str(recording.get("title") or "").strip()
        split_w, split_m, split_num = split_work_and_movement(rec_title)
        if split_w and split_m:
            out["work"] = split_w
            out["grouping"] = split_w
            out["movement"] = split_m
            if split_num is not None:
                out["movementnumber"] = str(split_num)

    return out


def is_classical_track(fields: Dict[str, Any]) -> bool:
    """True only when the track carries an explicit classical genre or release-level
    ``is_classical`` signal. Never infers classical from ``work`` + ``composer`` alone
    (Phase 3 writes ``work`` on pop songs too)."""
    if not isinstance(fields, dict):
        return False
    if fields.get("is_classical") is True:
        return True
    raw_genre = fields.get("genre") or fields.get("genres")
    genres: List[str] = []
    if isinstance(raw_genre, (list, tuple)):
        genres = [str(g).strip().lower() for g in raw_genre if g]
    elif isinstance(raw_genre, str):
        genres = [g.strip().lower() for g in re.split(r"[,;/]", raw_genre) if g.strip()]
    return any(g in CLASSICAL_GENRES for g in genres)


def _norm_person(val: Any) -> str:
    return "".join(ch for ch in str(val or "").casefold() if ch.isalnum())


def apply_classical_tags(
    fields: Dict[str, Any],
    *,
    composer_first_sort: Optional[bool] = None,
    composer_as_album_artist: bool = False,
) -> Dict[str, Any]:
    """Return a copy of ``fields`` enriched with classical grouping and safe composer sort.

    Following Picard/Plex/Navidrome conventions:
    - Sets ``grouping`` to ``work`` when not already set.
    - Never writes composer into ``artistsort`` when ``artist`` is a different person
      (e.g. an orchestra or soloist), because media servers treat ``artistsort`` as the
      sort key of ``artist``.
    - Sets ``albumartistsort`` only when ``album_artist`` matches the composer, or when
      ``composer_as_album_artist=True`` (which places composer in ``album_artist`` too).
    """
    result = dict(fields or {})
    if not is_classical_track(result):
        return result

    if composer_first_sort is None:
        try:
            from core.metadata.common import get_config_manager
            composer_first_sort = bool(
                get_config_manager().get("metadata_enhancement.classical_composer_first_sort", False)
            )
        except Exception:  # noqa: BLE001
            composer_first_sort = False

    if result.get("work") and not result.get("grouping"):
        result["grouping"] = result["work"]

    if composer_first_sort and result.get("composer"):
        comp = result["composer"]
        primary_comp = comp[0] if isinstance(comp, (list, tuple)) and comp else str(comp)
        explicit_sort = None
        if result.get("composer_sort"):
            cs = result["composer_sort"]
            explicit_sort = cs[0] if isinstance(cs, (list, tuple)) and cs else str(cs)
        sort_val = composer_sort_name(primary_comp, explicit_sort)
        if sort_val:
            comp_norm = _norm_person(primary_comp)
            if composer_as_album_artist:
                result["album_artist"] = primary_comp
                if not result.get("albumartistsort"):
                    result["albumartistsort"] = sort_val
            elif _norm_person(result.get("album_artist")) == comp_norm:
                if not result.get("albumartistsort"):
                    result["albumartistsort"] = sort_val
            if _norm_person(result.get("artist")) == comp_norm and not result.get("artistsort"):
                result["artistsort"] = sort_val

    return result


__all__ = [
    "CLASSICAL_GENRES",
    "composer_sort_name",
    "split_work_and_movement",
    "extract_classical_from_recording",
    "is_classical_track",
    "apply_classical_tags",
]
