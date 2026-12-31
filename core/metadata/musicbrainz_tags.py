"""Release-scoped MusicBrainz metadata shared by import and album completion."""

import re


def selected_release_id(album):
    """Only a concrete release is authoritative; a release-group is not an edition."""
    if not isinstance(album, dict):
        return ""
    explicit = album.get("musicbrainz_release_id")
    if explicit:
        return str(explicit)
    url = (album.get("external_urls") or {}).get("musicbrainz", "")
    if "/release/" in url:
        return url.split("/release/", 1)[1].split("?", 1)[0].strip("/")
    return ""


def track_matches_title(title, track):
    """An explicit edition must not assign a different song by position alone."""
    import re
    import unicodedata
    def normalized(value):
        return re.sub(r"[^\w]+", "", unicodedata.normalize("NFKC", str(value or "")).casefold())
    expected = normalized(title)
    return bool(expected) and expected in {
        normalized(track.get("title")), normalized((track.get("recording") or {}).get("title"))}


def release_by_artist(release, artist_names, artist_mbid=None, mbid_name=None):
    """the release is credited to the artist we expect. an id match wins; else a
    credited name or the artist's current name folds equal to one we expect.
    equal, not similar: "Mammoth Mammoth" is a different band from "Mammoth"
    (#1426). no expected name or no credited name -> can't judge, True.

    mbid_name is the name artist_mbid was resolved from. a credit with that
    name and a different id is another band with the same name, so the names
    can't vouch for it: the finnish "Nirvana" single is not by nirvana."""
    from core.text.fold import fold_title
    credits = [c for c in (release or {}).get("artist-credit") or [] if isinstance(c, dict)]
    if isinstance(artist_names, str):
        artist_names = [artist_names]
    expected = {fold_title(n, drop_brackets=False) for n in artist_names or [] if n}
    expected.discard("")
    if not expected or not credits:
        return True
    if artist_mbid and any((c.get("artist") or {}).get("id") == artist_mbid for c in credits):
        return True
    id_name = fold_title(mbid_name or "", drop_brackets=False)
    if artist_mbid and id_name:
        for c in credits:
            cid = (c.get("artist") or {}).get("id")
            names = {fold_title(n or "", drop_brackets=False) for n in (c.get("name"), (c.get("artist") or {}).get("name"))}
            if cid and id_name in names:
                return False
    joined = "".join((c.get("name") or (c.get("artist") or {}).get("name") or "") + (c.get("joinphrase") or "")
                     for c in credits)
    names = {joined} | {c.get("name") or "" for c in credits} | {(c.get("artist") or {}).get("name") or "" for c in credits}
    folded = {fold_title(n, drop_brackets=False) for n in names if n} - {""}
    return not folded or bool(expected & folded)


def _latin(folded):
    """every letter is a-z (fold_title already took the accents off)."""
    return all(ch.isascii() for ch in folded if ch.isalpha())


def track_title_agrees(title, track, threshold=0.7):
    """a release track at the file's position is the same song, not just the
    same slot on another album (#1426). a word-prefix counts, so "Song -
    Remastered 2011" agrees with "Song". a side with no title -> can't judge, True."""
    from core.text.fold import fold_title, folded_similarity
    mine = fold_title(title or "")
    if not mine:
        return True
    track = track or {}
    theirs = {fold_title(n or "") for n in (track.get("title"), (track.get("recording") or {}).get("title"))} - {""}
    if not theirs:
        return True
    # "Hikari Saiko" vs "光、再考" is the same song in two scripts. a romanized
    # library can't be checked against native titles, so that's no-judge too
    theirs = {name for name in theirs if _latin(name) == _latin(mine)}
    if not theirs:
        return True
    for name in theirs:
        short, long_ = sorted((mine, name), key=len)
        if folded_similarity(mine, name) >= threshold or long_.startswith(short + " "):
            return True
    return False


def _credit_sort_name(entry):
    artist = entry.get("artist") or {}
    return artist.get("sort-name") or entry.get("name") or artist.get("name", "")


def _credit_matches(entry, expected):
    """A credit entry names one of the expected artists: the credited name
    or the artist's own name folds equal to an expected name (#1510)."""
    from core.text.fold import fold_title
    names = {fold_title(entry.get("name") or "", drop_brackets=False),
             fold_title((entry.get("artist") or {}).get("name") or "", drop_brackets=False)}
    return bool(names & expected)


def credit_tags(credits, album=False, expected_names=None):
    """#1510: when ``expected_names`` (the primary source's artist names) is
    given, the sort tag keeps only the sort names of the credited artists
    that match those names — join phrases are preserved between matched
    entries — and no sort tag is emitted at all when nothing matches. the
    other tags (ARTISTS, the MusicBrainz ids) keep the full credit; without
    ``expected_names`` behavior is unchanged from before."""
    entries = [c for c in credits or [] if isinstance(c, dict)]
    # Prefer the artist entity's current canonical name on MusicBrainz over the
    # historical printed credit on older releases (#2257: e.g. 16BL vs 16 Bit Lolita's).
    names = [(c.get("artist") or {}).get("name") or c.get("name") for c in entries]
    ids = [(c.get("artist") or {}).get("id") for c in entries]
    if expected_names:
        from core.text.fold import fold_title
        expected = {fold_title(n, drop_brackets=False) for n in expected_names if n}
        expected.discard("")
        sort_entries = [c for c in entries if _credit_matches(c, expected)]
        # join phrases glue matched neighbours; the last match never dangles one
        parts = []
        for i, c in enumerate(sort_entries):
            parts.append(_credit_sort_name(c))
            if i < len(sort_entries) - 1:
                parts.append(c.get("joinphrase") or "")
        sorts = "".join(parts).strip()
    else:
        sorts = "".join(_credit_sort_name(c) + c.get("joinphrase", "")
                        for c in entries).strip()
    tags = {}
    if sorts:
        tags["ALBUMARTISTSORT" if album else "ARTISTSORT"] = sorts
    if any(ids):
        tags["MUSICBRAINZ_ALBUMARTISTID" if album else "MUSICBRAINZ_ARTIST_ID"] = [i for i in ids if i]
    if not album and any(names):
        tags["ARTISTS"] = [n for n in names if n]
    return tags


def release_tags(release, album_artist_names=None):
    tags = credit_tags(release.get("artist-credit"), album=True, expected_names=album_artist_names)
    rg = release.get("release-group") or {}
    if release.get("id"):
        tags["MUSICBRAINZ_RELEASE_ID"] = release["id"]
    # the release's disambiguation ("baby punk version"), picard's album comment.
    # it's what keeps two same-named releases apart on disk (#1299).
    if (release.get("disambiguation") or "").strip():
        tags["MUSICBRAINZ_ALBUMCOMMENT"] = release["disambiguation"].strip()
    if rg.get("id"):
        tags["MUSICBRAINZ_RELEASEGROUPID"] = rg["id"]
    types = [rg.get("primary-type")] + (rg.get("secondary-types") or [])
    if any(types):
        tags["RELEASETYPE"] = [t.lower() for t in types if t]
    if rg.get("first-release-date"):
        tags["ORIGINALDATE"] = rg["first-release-date"]
        tags["ORIGINALYEAR"] = rg["first-release-date"][:4]
    for field, tag in (("date", "DATE"), ("status", "RELEASESTATUS"),
                       ("country", "RELEASECOUNTRY"), ("barcode", "BARCODE"), ("asin", "ASIN")):
        if release.get(field):
            tags[tag] = release[field].lower() if field == "status" else release[field]
    labels = release.get("label-info") or []
    for tag, values in (("LABEL", [(x.get("label") or {}).get("name") for x in labels]),
                        ("CATALOGNUMBER", [x.get("catalog-number") for x in labels]),
                        ("MUSICBRAINZ_LABELID", [(x.get("label") or {}).get("id") for x in labels])):
        if any(values):
            tags[tag] = list(dict.fromkeys(v for v in values if v))
    media = release.get("media") or []
    if media:
        tags["TOTALDISCS"] = str(len(media))
        if media[0].get("format"):
            tags["MEDIA"] = media[0]["format"]
        if len(media) == 1 and (media[0].get("title") or "").strip():
            tags["DISCSUBTITLE"] = media[0]["title"].strip()
    if (release.get("text-representation") or {}).get("script"):
        tags["SCRIPT"] = release["text-representation"]["script"]
    return tags


def media_by_disc(release):
    """each disc's format ("CD", '12" Vinyl') in disc order, entry i = disc i+1: "" for a
    medium with no format, None for a skipped disc, [] with no media."""
    media = [m for m in (release or {}).get("media") or [] if isinstance(m, dict)]
    formats = {}
    for index, medium in enumerate(media):
        try:
            disc = int(medium.get("position") or 0)
        except (TypeError, ValueError):
            disc = 0
        formats.setdefault(disc if disc > 0 else index + 1, str(medium.get("format") or "").strip())
    return [formats.get(disc) for disc in range(1, max(formats, default=0) + 1)]


def tagged_media(path):
    """the file's own MEDIA tag, "" when it has none or can't be read."""
    try:
        from mutagen import File as MutagenFile

        from core.metadata import tagfields
        from core.metadata.common import get_mutagen_symbols

        audio = MutagenFile(path)
        values = tagfields.read(audio, get_mutagen_symbols(), "media") if audio is not None else []
        return next((str(v).strip() for v in values if str(v or "").strip()), "")
    except Exception:  # noqa: BLE001 - an unreadable tag is no tag
        return ""


#: the tags that name one release (one pressing of an album), not the song:
#: what an edition switch rewrites, and takes out when the new release has
#: none. ALBUMARTISTSORT and the artist ids follow the credit, not the pressing
RELEASE_TAGS = (
    "MUSICBRAINZ_RELEASE_ID", "MUSICBRAINZ_RELEASEGROUPID", "MUSICBRAINZ_ALBUMCOMMENT",
    "MUSICBRAINZ_RELEASETRACKID", "MUSICBRAINZ_LABELID", "RELEASETYPE", "RELEASESTATUS",
    "RELEASECOUNTRY", "BARCODE", "CATALOGNUMBER", "LABEL", "MEDIA", "ASIN", "SCRIPT",
    "ORIGINALDATE", "ORIGINALYEAR", "ORIGINALALBUM", "DISCSUBTITLE",
)


RELEASE_ID_TAG, RELEASE_GROUP_TAG = "MUSICBRAINZ_RELEASE_ID", "MUSICBRAINZ_RELEASEGROUPID"


_MBID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def group_goes_in(held, wanted, release=None):
    """does the library's release group go into a file that holds ``held``?
    (both ``{tag: value}``; ``release``: the library's release id)

    every edition of an album has the same group, so it's what a media server
    can keep them together by (#2979). a blank is filled, a value that is
    there stays. a file of another release than the library's gets the group
    of the library's together with that release, and never without it: the
    group goes with its release, as in the library itself."""
    def same(a, b):
        return str(a or "").strip().lower() == str(b or "").strip().lower()
    group, own = wanted.get(RELEASE_GROUP_TAG), held.get(RELEASE_ID_TAG)
    if not group or same(group, held.get(RELEASE_GROUP_TAG)):
        return False
    if own and not same(own, release):
        return bool(wanted.get(RELEASE_ID_TAG))
    return not held.get(RELEASE_GROUP_TAG)


def artist_id_goes_in(held, wanted, *, picked=False, wrong=lambda mbid: False):
    """does the library's artist id go into a file that holds ``held``?
    ``goes``, ``stays`` (ours is among them: a duet keeps everybody's) or
    ``differs``: the file names somebody else, and one of the two is wrong.

    a blank is filled, and so is one that is no artist's (``wrong``). somebody
    else's stays: a tagger put it there on purpose, and the library's was once
    an album's id, written over thirteen right ones (#3172). ``picked``: a
    person chose the library's match, that settles it."""
    ours = str(wanted or "").strip().lower()
    theirs = [str(value or "").strip().lower() for value in held or ()]
    theirs = [value for value in theirs if _MBID.fullmatch(value) and not wrong(value)]
    if not theirs or not ours:
        return "goes"
    if ours in theirs:
        return "stays"
    return "goes" if picked else "differs"


# the tags with a frame or atom of their own (core/metadata/tagfields.py).
# every other tag is an id or a custom value: its address comes from the id
# maps in core/metadata/source.py, and failing that it is a freeform tag of
# its own name.
_NATIVE_TAGS = ("COPYRIGHT", "DATE", "ARTISTSORT", "ALBUMARTISTSORT", "LABEL", "ISRC", "LYRICS")


def tag_field(tag):
    """where ``tag`` lives in each container. write_tag and read_tag both
    ask here, so what one writes the other reads: DATE, the sort names and
    LYRICS used to be written to their native frame or atom on MP3 and M4A
    and looked for somewhere else, and read back None."""
    from core.metadata import tagfields
    from core.metadata.source import ID3_TAG_MAP, MP4_TAG_MAP, VORBIS_TAG_MAP
    known = _native_field(tag)
    if known is not None:
        if str(tag or "").upper() in _NATIVE_TAGS:
            # (the Vorbis key keeps the caller's spelling; the comment names are
            # case-blind, and a mapped id still wins)
            return tagfields.Field(known.id3, VORBIS_TAG_MAP.get(tag, tag), known.mp4, known.kind)
        return tagfields.Field(known.id3, VORBIS_TAG_MAP.get(tag, known.vorbis), known.mp4, known.kind)
    return _freeform_field(tag)


def _native_field(tag):
    """the table's entry for a tag the table knows (COMPOSER, KEY,
    COMPILATION, ALBUM_ARTISTS...), else None. every field the table knows is
    written where players and Picard read it: composer used to land in
    TXXX:COMPOSER / ----:COMPOSER, key in the vorbis "key" comment and
    compilation as the text "True" (tagging phase 2)"""
    from core.metadata import tagfields
    name = str(tag or "").lower()
    if name in ("encoder", "quality", "artists", "lyrics"):
        # encoder isn't SoulSync's to write; quality and artists keep their
        # established custom homes; lyrics are native already (_NATIVE_TAGS)
        return tagfields.FIELDS[name] if str(tag or "").upper() in _NATIVE_TAGS else None
    return tagfields.FIELDS.get(name)


def _freeform_field(tag):
    """the custom-tag address a name gets when the table doesn't know it,
    and where older SoulSync versions put the fields it does know"""
    from core.metadata import tagfields
    from core.metadata.source import ID3_TAG_MAP, MP4_TAG_MAP, VORBIS_TAG_MAP
    frame, desc = ID3_TAG_MAP.get(tag, ("TXXX", tag))
    id3 = "%s:%s" % (frame, desc) if frame in ("TXXX", "UFID") else frame
    return tagfields.Field(id3, VORBIS_TAG_MAP.get(tag, tag), "----:" + MP4_TAG_MAP.get(tag, tag))


def _legacy_field(tag):
    """where an older SoulSync wrote a field the table now places natively,
    when that's a different spot (None when it's the same one)"""
    if _native_field(tag) is None or str(tag or "").upper() in _NATIVE_TAGS:
        return None
    return _freeform_field(tag)


def write_tag(audio, tag, value, symbols):
    """Write Picard's native frames/atoms and preserve multi-value fields."""
    from core.metadata import tagfields
    field = tag_field(tag)
    if field.kind == "tmcl":
        pairs = tagfields._performer_pairs(value)
        if not pairs:
            return
        _drop_legacy(audio, tag, field, symbols)
        tagfields.write_at(audio, symbols, field, pairs)
        return
    values = [str(v) for v in (value if isinstance(value, (list, tuple)) else [value]) if v is not None]
    if not values:
        return
    if field.kind == "flag" and tagfields._flag_off(values[0]):
        # a flag set to false is no flag: the table's flag writer always
        # writes "on", so "False" used to tag a file as a compilation
        remove_tag(audio, tag, symbols)
        return
    if tagfields.container(audio, symbols) == "vorbis" and field.vorbis != tag and tag in audio:
        del audio[tag]  # Remove SoulSync's legacy alias before writing Picard's key.
    _drop_legacy(audio, tag, field, symbols)
    tagfields.write_at(audio, symbols, field, values)


def _drop_legacy(audio, tag, field, symbols):
    """take out the old custom-tag copy of a field now written natively, so a
    file never holds both (only where the old spot differs from the new)"""
    from core.metadata import tagfields
    legacy = _legacy_field(tag)
    if legacy is None:
        return False
    kind = tagfields.container(audio, symbols)
    same = (kind == "id3" and legacy.id3.lower() == field.id3.lower()) or \
           (kind == "mp4" and legacy.mp4.lower() == field.mp4.lower()) or \
           (kind == "vorbis" and legacy.vorbis.lower() == field.vorbis.lower())
    return False if same else tagfields.remove_at(audio, symbols, legacy)


def read_tag(audio, tag, symbols):
    """Read the same native frame/atom used by write_tag."""
    from core.metadata import tagfields
    values = tagfields.read_at(audio, symbols, tag_field(tag))
    if not values and _legacy_field(tag) is not None:
        # a file an older version tagged keeps its value where it was put
        values = tagfields.read_at(audio, symbols, _legacy_field(tag))
    return values[0] if values else None


def remove_tag(audio, tag, symbols):
    """Remove a tag written by write_tag (and any legacy Vorbis alias) (#2350)."""
    from core.metadata import tagfields
    field = tag_field(tag)
    removed = tagfields.remove_at(audio, symbols, field)
    if tagfields.container(audio, symbols) == "vorbis" and field.vorbis != tag and tag in audio:
        del audio[tag]
        removed = True
    removed = _drop_legacy(audio, tag, field, symbols) or removed
    return removed
