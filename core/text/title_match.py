"""Guard against char-level title false positives in track matching.

Issue #769: playlist sync matched tracks that aren't in the library to a
DIFFERENT song by the SAME artist, with high confidence — e.g. "Dani
California" -> "Californication" (Red Hot Chili Peppers), "Under The Bridge"
-> "Around the World". The confidence formula is ``0.5*title + 0.5*artist``,
and a same-artist comparison always yields ``artist = 1.0``, so the title score
is the only thing that can tell two of an artist's songs apart. But the title
score is a ``difflib.SequenceMatcher`` character ratio, which over-credits
unrelated titles that happen to share a long substring ("californi…") or only a
stopword ("the"): 0.67 and 0.62 respectively. With the flat 0.5 artist term
that lands at 0.83 / 0.81 — well over the 0.7 sync threshold.

``titles_plausibly_same`` adds a cheap word-level sanity check on top of the
char ratio: accept a pair only when it's near-identical char-wise (so typos and
punctuation/casing variants — "Beleive"/"Believe", "HUMBLE."/"Humble" — still
match) OR the two titles share at least one significant (non-stopword) token.
Two genuinely different songs by the same artist share no content word, so they
get rejected; the real track is then correctly reported missing.
"""

from __future__ import annotations

import re
from functools import lru_cache
import unicodedata
from collections.abc import Callable, Iterable
from typing import Generic, TypeVar

from core import acceleration
from core.acceleration import ratio as _ratio

T = TypeVar("T")

# Articles / prepositions / conjunctions only. Deliberately NOT pronouns
# ("you", "me", "i") — those carry meaning in song titles and dropping them
# could strip the only shared word from a real match. "the" MUST stay here:
# without it "Under The Bridge" and "Around the World" would falsely share it.
_TITLE_STOPWORDS = frozenset({
    "the", "a", "an", "of", "and", "or", "to", "in", "on",
    "for", "with", "at", "by", "from",
})

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@lru_cache(maxsize=65536)
def _fold(text: str) -> str:
    """Casefold and drop combining accents, so 'Versión' tokenises to 'version'.

    ``_TOKEN_RE`` is ASCII by design — a CJK tail yields no tokens at all, which
    is what makes the version rules ABSTAIN on scripts whose vocabulary they
    don't know instead of guessing. But that also silently excluded accented
    Romance forms: 'Versión 1988' and 'En Directo' are the exact Spanish cases
    :data:`_VERSION_MARKER_TOKENS` lists, and they tokenised to ``['versi', 'n']``.
    NFKD + dropping the combining marks brings them back without widening the
    rule to any new script.
    """
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", (text or "").casefold())
        if not unicodedata.combining(ch)
    )

# Char ratio at/above which two titles are treated as the same regardless of
# shared words — covers typos, punctuation, casing, accents. Tuned so single-
# word typos ("Beleive"/"Believe" = 0.857) pass while the #769 false positives
# ("Dani California"/"Californication" = 0.667) do not.
_NEAR_IDENTICAL = 0.85


@lru_cache(maxsize=65536)
def _content_tokens(text: str) -> frozenset[str]:
    # cached and frozen: the pool matcher asks for the same search title's
    # tokens once per candidate, and callers only read the set
    return frozenset(t for t in _TOKEN_RE.findall(_fold(text)) if t not in _TITLE_STOPWORDS)


def titles_plausibly_same(
    title_a: str,
    title_b: str,
    char_similarity: float,
    *,
    near_identical: float = _NEAR_IDENTICAL,
) -> bool:
    """Whether two titles could be the same track, given their char similarity.

    ``title_a`` / ``title_b`` should already be normalised/cleaned (lowercased,
    brackets stripped) the same way the caller computed ``char_similarity``.

    Returns ``True`` when the pair is near-identical char-wise OR shares at
    least one significant (non-stopword) token. Returns ``False`` for two
    titles that are only moderately char-similar and share no content word —
    i.e. different songs the char ratio over-credited (#769)."""
    if char_similarity >= near_identical:
        return True
    ta = _content_tokens(title_a)
    tb = _content_tokens(title_b)
    # Word-overlap is only a reliable "different song" signal when at least one
    # side has 2+ content words — that's the #769 case where the char ratio
    # over-credits a shared substring ("Dani California"/"Californication") or
    # a stopword ("Under The Bridge"/"Around the World"). For single-word
    # titles there's no other word to share, so applying it would wrongly fail
    # legitimate stylized spellings ("Grey"/"Gray", "Tonite"/"Tonight",
    # "Thru"/"Through") that the char ratio rightly accepts. In that case defer
    # to the caller's existing char-similarity floor instead of force-failing.
    if max(len(ta), len(tb)) < 2 or not ta or not tb:
        return True
    return not ta.isdisjoint(tb)


# "(with Justin Bieber)" names a guest, the way "(feat. Justin Bieber)" does.
# only in brackets: "Dancing with Myself" is a title. and a bracket that opens
# with "with" is as often the song's own words ("(with or without you)"), so
# one that goes on with a small word no act is called by is left alone, and so
# is one naming another recording ("(with strings)", "(with X, live)").
_WITH_GROUP = re.compile(r"\s*[\(\[]\s*with\s+([^\)\]]+)[\)\]]", re.IGNORECASE)
_WITH_TITLE_WORDS = frozenset({
    "or", "and", "a", "an", "no", "all", "my", "your", "our", "his", "her", "their", "its",
    "i", "me", "you", "u", "ya", "him", "it", "us", "them", "mine", "yours", "ours",
    "myself", "yourself", "himself", "herself", "this", "that", "these", "those", "every",
    "everything", "everyone", "everybody", "someone", "somebody", "nobody", "nothing",
    "just", "only", "so", "such",
})
_WITH_TITLE_PHRASE = re.compile(r"^love(?:$|\s+(?:from|to)\b)", re.IGNORECASE)
_WITH_ACT_PHRASE = re.compile(r"^(?:a boogie|a tribe called quest|all time low)\b", re.IGNORECASE)
_WITH_VERSION = re.compile(
    r"\b(?:live|remix|rmx|(?<!little )mix|acoustic|unplugged|instrumental|demo|version|edit|extended"
    r"|remaster(?:ed)?|karaoke|orchestra|symphony|philharmonic|choir|strings|quartet)\b"
    r"|^(?:full |live )?(?:band|piano|guitar|drums|vocals?|intro|outro|rap|commentary)$",
    re.IGNORECASE)


def strip_with_credits(title: str) -> str:
    """``title`` without its bracketed "(with X)" guest credits."""
    def _drop(match: re.Match) -> str:
        name = match.group(1).strip()
        first = name.split()[0].strip("\"',") if name else ""
        # "(with the lights on)" is a title, "(with The Weeknd)" a guest
        title_words = (first.casefold() in _WITH_TITLE_WORDS or first == "the"
                       or bool(_WITH_TITLE_PHRASE.search(name)))
        if not name or _WITH_VERSION.search(name) or (title_words and not _WITH_ACT_PHRASE.search(name)):
            return match.group(0)
        return ""

    out = _WITH_GROUP.sub(_drop, title or "").strip()
    return out or (title or "")


_QUALIFIER_RE = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")


def strip_redundant_context_qualifiers(title: str, *context_texts: str) -> str:
    """Remove parenthetical/bracket qualifiers that merely restate known context.

    A qualifier whose text appears (word-bounded) in one of ``context_texts``
    — typically the release's album title, or the other side of a comparison —
    is album context, not a version difference. #808: the wishlist held
    'Champagne Supernova (OurVinyl Sessions)' while the library track was the
    bare 'Champagne Supernova' on the album '… (OurVinyl Sessions)'; the
    qualifier restated the album, but the length-ratio penalty treated the
    pair as different songs and the cleanup never recognised the owned
    edition. Version markers that do NOT appear in any context ('(Live)',
    '(Remix)' on a studio album) are kept, so their mismatch penalty stands.
    """
    if not title:
        return title

    contexts = [c.casefold() for c in context_texts if c]
    if not contexts:
        return title

    def _drop(match: re.Match) -> str:
        inner = match.group(1).strip().casefold()
        if not inner:
            return " "
        pattern = r"\b" + re.escape(inner) + r"\b"
        for ctx in contexts:
            if re.search(pattern, ctx):
                return " "
        return match.group(0)

    out = _QUALIFIER_RE.sub(_drop, title)
    return re.sub(r"\s+", " ", out).strip()


# Qualifier tokens that mark a genuinely DIFFERENT recording/cut — these must
# keep blocking a match. Union of the matching-engine keyword lists plus the
# Spanish markers seen in real libraries (#825: 'En Directo…', 'Versión 1988',
# 'Dueto 2007'). Titles reaching the matcher are unidecode-normalized, so the
# ASCII forms ('version') cover the accented ones ('versión').
_VERSION_MARKER_TOKENS = frozenset({
    # English
    "remix", "mix", "rmx", "live", "acoustic", "unplugged", "instrumental",
    "karaoke", "demo", "demos", "edit", "version", "versions", "remaster",
    "remastered", "slowed", "reverb", "sped", "spedup", "speedup", "extended",
    "club", "mashup", "bootleg", "cover", "covers", "reprise", "session",
    "sessions", "mono", "stereo", "duet", "rework", "dub", "vip", "single",
    "radio", "alt", "alternate", "alternative", "take", "edition", "orchestral",
    "symphonic", "piano", "acapella", "cappella", "nightcore", "vocal",
    "clean", "explicit", "arrangement", "arranged", "arrange",
    # Distinct-track qualifiers — '(Interlude)' etc. are SEPARATE short tracks
    # that share the base name with the full song; never treat as subtitles.
    "interlude", "intro", "outro", "skit", "freestyle", "medley", "snippet",
    # Part/volume markers whose number can be non-numeric ('Pt. II') — the
    # digit guard below only catches actual digits.
    "pt", "part", "vol", "ii", "iii", "iv", "vi", "vii", "viii",
    # Romance languages (accent-folded by `_fold`, so 'versión' → 'version'
    # above covers it). Their word order puts the marker FIRST and the modifier
    # after it ('Versión Extendida', 'Version Française'), which no positional
    # rule can generalise without re-admitting 'Radio Ga Ga' — so the modifiers
    # are vocabulary too, listed under _VERSION_TAIL_FILLERS.
    "directo", "vivo", "dueto", "extendida", "extendido",
    "versione", "versao", "fassung",
    # Performance/edition markers only the dash-tail rule needs; harmless in
    # strip_subtitle_qualifiers, where one more marker only means one more
    # qualifier is KEPT (the conservative direction).
    "recorded", "bonus", "broadcast",
    # Japanese / K-pop catalogue abbreviations. Measured against the 13,728
    # real titles in the user's library, where the JP-language releases write
    # their version tags in ASCII: 'Inst Ver.', 'Movie ver.', 'Chill Ver.',
    # 'TV Size'. None of these carried a marker before, so every one of them
    # normalized differently from its '(…)' twin.
    "ver", "inst", "size",
    # Release-format suffixes the Deezer/iTunes catalogue appends to ALBUM
    # names ('Beyoncé (Platinum Edition) - EP'). 'ep' is safe as a last-token
    # rule even though anime rows use it for episodes: 'Lord of the Mysteries
    # EP 13' ends in the number, so it is not a tail.
    "ep", "remixes", "mixes",
})

# Markers that name a DIFFERENT track sharing the base name, not an annotated
# version of the same recording. The two consumers need opposite handling:
# strip_subtitle_qualifiers keeps a qualifier containing them (so the mismatch
# penalty stands), while the dash-tail rule must never DROP them — collapsing
# 'Song - Pt. 1' and 'Song - Pt. 2' (or 'Song' and 'Song - Interlude') onto one
# normalized identity scores a wrong file at 1.00 and turns a FAIL into a PASS.
_DISTINCT_TRACK_TOKENS = frozenset({
    "interlude", "intro", "outro", "skit", "medley", "snippet", "freestyle",
    "pt", "part", "vol", "ii", "iii", "iv", "vi", "vii", "viii",
})

# The vocabulary the dash-tail rule may act on.
_VERSION_TAIL_MARKERS = _VERSION_MARKER_TOKENS - _DISTINCT_TRACK_TOKENS

# Markers that legitimately introduce a venue ('Live at Wembley'). Deliberately
# a small subset: with the full marker set, 'Take On Me' and 'Piano in the Dark'
# would read as venue tails.
_PERFORMANCE_MARKERS = frozenset({
    "live", "recorded", "unplugged", "acoustic", "session", "sessions",
    "directo", "vivo",
})
_VENUE_PREPOSITIONS = frozenset({
    "at", "from", "in", "on",          # en
    "en", "desde", "em", "ao",         # es / pt
    "aus", "im",                       # de
})

# Padding that appears inside a real version tail without carrying identity of
# its own. Kept tight ON PURPOSE — never pronouns or nouns that could be the
# point of a title ('me', 'you', 'man', 'girl'), since every word added here
# widens rule B.
_VERSION_TAIL_FILLERS = frozenset({
    "the", "a", "an", "and", "or", "of", "with", "de", "la",
    "original", "official", "super", "ultra", "full", "new", "digital",
    "track", "album", "studio", "master", "anniversary", "deluxe", "special",
    "limited", "expanded", "reissue", "up",
    # Language qualifiers: they say which version, never which song.
    "francaise", "francais", "italiana", "italiano", "espanola", "espanol",
    "deutsche", "english", "japanese", "korean",
})
_TAIL_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")

# CJK version tags, matched against the WHOLE tail by equality.
#
# `_TOKEN_RE` is ASCII, so a Japanese/Chinese/Korean tail yields no tokens and
# the token rules abstain — which is the safe default for a script whose
# vocabulary they don't know, but it also left a real '- ライブ' tail
# normalizing differently from its '(Live)' twin. Equality (not substring) is
# what keeps a song actually called 「ライブが終わって」 intact.
_CJK_VERSION_TAGS = frozenset({
    # Japanese
    "ライブ", "ライヴ", "インスト", "インストゥルメンタル", "カラオケ",
    "オフボーカル", "リミックス", "アコースティック", "バージョン", "ヴァージョン",
    "生演奏", "伴奏", "短縮版", "劇場版",
    # Chinese
    "現場", "现场", "純音樂", "纯音乐", "伴奏版", "live版",
    # Korean
    "라이브", "인스트", "리믹스", "노래방", "반주",
})
_CJK_TRIM_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def _is_tail_padding(token: str) -> bool:
    return token in _VERSION_TAIL_FILLERS or bool(_TAIL_YEAR_RE.match(token))


def is_trailing_version_qualifier(text: str) -> bool:
    """Whether a DASH-separated tail describes a version rather than a title.

    Brackets are unambiguous — anything inside ``(...)`` is an annotation, so
    a single marker token anywhere in the group is enough there. A dash is
    not: it separates artist from title, and plenty of real titles open with
    a marker word. "Contains a marker" therefore over-strips catastrophically
    (PR #1121 review — ``Queen - Radio Ga Ga`` → ``queen``, ``Billy Joel -
    Piano Man`` → ``billy joel``), and those decisions feed AcoustID
    verification, so it mis-verifies genuine tracks.

    What separates the families is WHERE the marker sits, but "ends in a
    marker" alone is too narrow to be the whole rule: Spotify's two most
    common tails, ``- Remastered 2011`` and ``- Live at Wembley Stadium``,
    both end in a non-marker word, so that rule left the dash form
    normalizing differently from the ``(Remastered 2011)`` bracket form — the
    exact drift this helper exists to prevent. Three shapes are accepted:

      A. the tail ENDS in a marker — ``Don Diablo Edit``, ``2011 Remaster``,
         ``Slowed + Reverb``, ``Live``. This is what admits the
         producer-credit forms; requiring the tail to be *entirely* marker
         words would drop them.
      B. markers plus padding ONLY — ``Remastered 2011``, ``Remaster 2009``,
         ``Sped Up``, ``Bonus Track``. Padding is a deliberately small closed
         set (:data:`_VERSION_TAIL_FILLERS`) plus 19xx/20xx years; arbitrary
         numbers are excluded so ``Take 3`` and ``Vol. 2`` stay put.
      C. a performance marker introducing a venue — ``Live at Wembley``,
         ``Live From Paris``, ``Recorded at Abbey Road``.

    and one veto that outranks all three: a tail containing a
    :data:`_DISTINCT_TRACK_TOKENS` word (``Pt. 2``, ``Interlude``) names a
    different track, so it is never dropped.

    Rule C's only known over-match is a real title of the shape ``Live in the
    Moment``. That is survivable by construction, not by luck:
    ``audio_verification.similarity`` scores the un-stripped form as well and
    keeps the better of the two, so a wrong strip costs nothing while a missed
    strip would leave a genuine ``- Remastered 2011`` track below threshold.

    ``_VERSION_MARKER_TOKENS`` stays shared with
    :func:`strip_subtitle_qualifiers` so both paths grow the same vocabulary.
    """
    tokens = _TOKEN_RE.findall(_fold(text))
    if not tokens:
        # No ASCII token at all — the only thing that can be decided here is
        # whether the whole tail IS one of the known CJK version words.
        return _CJK_TRIM_RE.sub("", (text or "").casefold()) in _CJK_VERSION_TAGS
    if any(t in _DISTINCT_TRACK_TOKENS for t in tokens):
        return False
    if tokens[-1] in _VERSION_TAIL_MARKERS:
        return True
    if any(t in _VERSION_TAIL_MARKERS for t in tokens) and all(
        t in _VERSION_TAIL_MARKERS or _is_tail_padding(t) for t in tokens
    ):
        return True
    for idx, token in enumerate(tokens):
        if token not in _VENUE_PREPOSITIONS:
            continue
        # Everything before the preposition must be version vocabulary, and at
        # least one word of it a performance marker ('En Directo en Madrid'
        # opens with a preposition of its own, hence they count as head
        # padding too). A failing head is not a verdict — a later preposition
        # may still open the venue ('Take On Me' finds none and stays put).
        head = tokens[:idx]
        if any(t in _PERFORMANCE_MARKERS for t in head) and all(
            t in _VERSION_TAIL_MARKERS or t in _VENUE_PREPOSITIONS or _is_tail_padding(t)
            for t in head
        ):
            return True
    return False


# ── Recording-level version guard (MusicBrainzService.match_recording) ──────
#
# match_recording's MusicBrainz search runs a bare phrase query with no
# version awareness (unlike match_release, which has _extract_version_qualifier
# for album editions). A query for "Firewater" happily returns a recording
# titled "Firewater (Acoustic)" or "Firewater (Live)" at ~0.6-0.7 title
# similarity, and the artist bonus + mb_score walk it past the 70-confidence
# gate — a different PERFORMANCE of the same song, not the same recording.
# This reuses _VERSION_MARKER_TOKENS (already vetted against a 13k-track
# library) to extract a comparable marker set from each side's qualifier
# text, so match_recording can require it to match exactly in both
# directions.

# Words that only restate "this is the plain single/album cut" and must NOT
# by themselves flag a version mismatch: "Album Version", "Original Mix",
# "Radio Edit", "Single Version", "2011 Remaster" are all the SAME recording
# as the bare title. ("album" and "original" aren't in _VERSION_MARKER_TOKENS
# at all, so subtracting them here is a no-op — listed anyway for the reader,
# since they're exactly the kind of word someone would expect to find there.)
#
# "edition"/"bonus"/"mono"/"stereo"/"explicit"/"clean" are PACKAGE/FORMAT
# metadata, not a different performance: "(Deluxe Edition)", "(Bonus
# Track)", "(Mono)", "(Stereo)", "(Explicit)", "(Clean)" are all the same
# recording as the bare title, so a bare-title query must still match them.
# "deluxe"/"track"/"anniversary"/"expanded"/"special" are album-EDITION
# words from match_release's _VERSION_QUALIFIERS, never added to
# _VERSION_MARKER_TOKENS in the first place — listed here too (as no-ops,
# like "album"/"original" above) so nobody re-adds them as recording
# markers later without re-reading this comment.
_RECORDING_NOISE_TOKENS = frozenset({
    "remaster", "remastered", "single", "radio", "album", "edit", "mix",
    "version", "versions", "ver", "original",
    "edition", "deluxe", "bonus", "track", "mono", "stereo", "explicit",
    "clean", "anniversary", "expanded", "special",
})

# Markers _VERSION_MARKER_TOKENS doesn't carry: bare language qualifiers
# ("(English Version)", "(English)" — a language name alone names a
# different translated performance) and re-recordings ("Rerecorded" as one
# word — a hyphenated "re-recorded" already flags via the plain "recorded"
# marker above, since the apostrophe/hyphen tokenizer splits it off).
# "Taylor's Version" is handled separately below: "taylor" alone is too
# common a featured-artist name ("feat. Taylor Swift") to list as a bare
# marker, so it only counts paired with "version".
_RECORDING_EXTRA_MARKER_TOKENS = frozenset({
    "english", "japanese", "german", "french", "spanish", "italian",
    "korean", "chinese",
    "rerecorded", "rerecord",
})

# Built on _VERSION_TAIL_MARKERS rather than the full _VERSION_MARKER_TOKENS:
# the _DISTINCT_TRACK_TOKENS it leaves out ("Pt. 2", "Interlude") name a
# different TRACK, which the digit/title check already separates — as
# markers they would only reject "Song (Pt. 2)" against MusicBrainz's own
# "Song, Pt. 2" spelling, whose comma form carries no marker.
_RECORDING_MARKER_TOKENS = (
    (_VERSION_TAIL_MARKERS - _RECORDING_NOISE_TOKENS)
    | _RECORDING_EXTRA_MARKER_TOKENS
)

# Katakana version tags mapped to the SAME canonical marker name their ASCII
# equivalent produces, so "(Live)" and "(ライブ)" compare equal. Matched by
# substring, not whole-segment equality (unlike _CJK_VERSION_TAGS above),
# because a qualifier can mix scripts with no separator: "TVサイズ" is ASCII
# "TV" glued to katakana "サイズ".
_RECORDING_KATAKANA_MARKERS = {
    "ライブ": "live", "ライヴ": "live",
    "アコースティック": "acoustic",
    "カバー": "cover",
    "リミックス": "remix",
    "インストゥルメンタル": "instrumental", "インスト": "instrumental",
    "サイズ": "size",
}

# Qualifier segment boundaries: bracketed/braced text, Japanese corner
# brackets, and the tail after the FIRST ' - ' / ' – ' / '~' separator — the
# same "first separator only" convention as base_title_before_dash, so a
# hyphen inside a real title ('Rock-A-Bye', no surrounding spaces) is never
# mistaken for a qualifier boundary. A dash tail only counts when
# is_trailing_version_qualifier says it IS a version tail: a dash also
# separates artist from title ("Billy Joel - Piano Man", "Oasis - Live
# Forever"), and reading those tails as qualifiers would reject the plain
# recording for exactly the marker words real titles open with.
_RECORDING_QUALIFIER_RE = re.compile(r"[(\[{「]([^)\]}」]*)[)\]}」]")
_RECORDING_DASH_TAIL_RE = re.compile(r"\s[-–]\s|~")


#: "Speed Up", "Speedup", "Sped-Up": one cut, spelled as everybody likes
SPED_UP_RE = re.compile(r"\bspee?d[\s-]*up\b", re.IGNORECASE)


def _recording_qualifier_segments(title: str) -> list[str]:
    """The bracketed/dashed qualifier substrings of a title, main title excluded."""
    if not title:
        return []
    title = SPED_UP_RE.sub("Sped Up", title)
    segments = _RECORDING_QUALIFIER_RE.findall(title)
    m = _RECORDING_DASH_TAIL_RE.search(title)
    if m:
        tail = title[m.end():].strip()
        if tail and is_trailing_version_qualifier(tail):
            segments.append(tail)
    return segments


def recording_version_markers(title: str) -> frozenset[str]:
    """Version markers found in ``title``'s qualifier text (brackets/dash tail).

    Only qualifier segments are examined, never the main title — a song
    literally called "Live Forever" or "Demo Lition" must not be flagged.
    Two titles carrying the SAME marker set (including both empty) are
    treated as the same performance; any asymmetry is not. Used by
    :meth:`MusicBrainzService.match_recording` as a hard, symmetric gate
    alongside the existing title-similarity floor — a bare query and a
    "(Live)"/"(Acoustic)"/"(English Version)" result must never both clear
    it. "feat"/"ft"/"featuring" are deliberately NOT markers: a featured
    guest is still the same recording.
    """
    markers: set[str] = set()
    for seg in _recording_qualifier_segments(title):
        folded = _fold(seg)
        seg_tokens = _TOKEN_RE.findall(folded)
        for tok in seg_tokens:
            if tok in _RECORDING_MARKER_TOKENS:
                markers.add(tok)
        # "Taylor's Version" only counts paired with "version" — "taylor"
        # alone is a common featured-artist name ("feat. Taylor Swift").
        if "taylor" in seg_tokens and "version" in seg_tokens:
            markers.add("taylors_version")
        nfkc = unicodedata.normalize("NFKC", seg)
        for kana, marker in _RECORDING_KATAKANA_MARKERS.items():
            if kana in nfkc:
                markers.add(marker)
    return frozenset(markers)


#: a guest is no version
_GUEST_RE = re.compile(r"^\s*(?:feat|ft|featuring|with)\b", re.IGNORECASE)
#: how fast it was made to run. the words beside these say how much
_TEMPO_MARKERS = frozenset({"slowed", "sped", "nightcore"})


def _qualifier_words(title: str) -> list[frozenset[str]]:
    """the words of each bracket or version tail, without the guests"""
    return [frozenset("version" if word == "ver" else word for word in re.findall(r"\w+", _fold(part)))
            for part in _recording_qualifier_segments(title or "") if not _GUEST_RE.match(part)]


def another_version(title: str, other: str) -> bool:
    """a live cut or a remix of the same name, or each says something else of
    itself: "(TV Ver.)" and "(YUC'e Remix)", "(TV Ver.)" and " - Movie Ver.".
    one that only one side has ("(Deluxe Edition)") is still the same thing.
    Of a slowed or sped up one every word counts: "(Ultra Slowed)" is another
    file than "(Slowed)" """
    markers = recording_version_markers(title or "")
    if markers != recording_version_markers(other or ""):
        return True
    mine, its = (frozenset().union(*_qualifier_words(text)) for text in (title, other))
    if markers & _TEMPO_MARKERS:
        return mine - _RECORDING_NOISE_TOKENS != its - _RECORDING_NOISE_TOKENS
    return bool(mine and its) and not (mine <= its or its <= mine)


def says_no_more(title: str, than: str) -> bool:
    """``title`` only leaves out what the other says of its cut: "Song" for
    "Song (Synthwave Arrangement)". but "(Slowed)" is not short for "(Ultra
    Slowed)" """
    said, wanted = (frozenset().union(*_qualifier_words(text)) for text in (title, than))
    return said <= wanted and not recording_version_markers(title or "") & _TEMPO_MARKERS


#: say which cut it is, or nothing at all: "(Album Version)", "(Radio Edit)"
_MAYBE_A_CUT = frozenset({"mix", "version", "versions", "ver", "edit", "radio", "single", "album"})


def maybe_another_cut(title: str, other: str) -> bool:
    """only one of them names a mix, an edit or a version, or not the same one.
    MusicBrainz and the stores leave that out as they like, so it is no more
    than a doubt. with a length that doesn't fit either it is another cut"""
    def cuts(text: str) -> set[frozenset[str]]:
        return {words - _SAME_SOUND for words in _qualifier_words(text) if words & _MAYBE_A_CUT}
    return cuts(title) != cuts(other)


#: a remaster is the same cut, whatever word stands beside it
_SAME_SOUND = frozenset({"remaster", "remastered", "explicit", "original", "the"})

_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9",
          "x": "10"}
#: "Pt. 2" is as often "Part Two"
_SPOKEN = {word: str(number) for number, word in enumerate(
    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 1)}
_PART_RE = re.compile(rf"\b(?:pts?|parts?|teil|partie|parte)\b\W*(\d+|[ivx]+|{'|'.join(_SPOKEN)})\b")
_GUEST_TAIL_RE = re.compile(r"\s(?:feat|ft|featuring)\b.*$")
_LAST_TAIL_RE = re.compile(r"(.+)\s[-–~]\s(.+)$")
_FROM_TAIL_RE = re.compile(r"\s-\s*from\s.*$")


def bare_name(title: str) -> str:
    """the title without its brackets, version tails, guests and film"""
    name = _RECORDING_QUALIFIER_RE.sub(" ", title or "").strip()
    while (tail := _LAST_TAIL_RE.match(name)) and is_trailing_version_qualifier(tail[2].strip()):
        name = tail[1].strip()
    return _FROM_TAIL_RE.sub("", _GUEST_TAIL_RE.sub("", _fold(name))).strip()


def _numbers_of_the_song(title: str) -> frozenset[str]:
    """the numbers that say which one of a row it is: those in the name itself,
    and a part's in the brackets too. not a year, a guest's or a film's, and
    not a 1: the first one is as often called by the name alone"""
    name = bare_name(title)
    numbers = set(_title_numbers(name))
    numbers.update(_ROMAN[word] for word in _TOKEN_RE.findall(name) if len(word) > 1 and word in _ROMAN)
    for text in (name, *map(_fold, _RECORDING_QUALIFIER_RE.findall(title or ""))):
        numbers.update(_ROMAN.get(number) or _SPOKEN.get(number, number) for number in _PART_RE.findall(text))
    return frozenset(numbers - {"1"})


def _without_numbers(title: str) -> str:
    return " ".join(word for word in re.findall(r"\w+", _PART_RE.sub(" ", bare_name(title)))
                    if not word.isdigit() and not (len(word) > 1 and word in _ROMAN))


def another_number(title: str, other: str) -> bool:
    """"Song" and "Song 2", "Pt. I" and "Pt. II": two of a row of songs, that is
    never a spelling. more numbers beside the same one ("Vol. 53/66") are. it
    takes the same name around the number, "Track 8" is no name"""
    mine, its = _numbers_of_the_song(title), _numbers_of_the_song(other)
    return (mine != its and not (mine and its and (mine <= its or its <= mine))
            and _ratio(_without_numbers(title), _without_numbers(other)) >= _NEAR_IDENTICAL)


def names_apart(title: str, other: str) -> bool:
    """each has a word that nothing in the other is like: "Cold Harbour" and
    "Cold Lantern". a word more on one side, or one spelled another way, is
    the same name"""
    mine, its = (_content_tokens(bare_name(text)) for text in (title, other))
    mine, its = mine - its, its - mine

    def its_own(words: frozenset[str], others: frozenset[str]) -> bool:
        return any(all(_ratio(word, one) < 0.5 for one in others) for word in words)
    return bool(mine and its) and its_own(mine, its) and its_own(its, mine)


def strip_subtitle_qualifiers(title: str, other_title: str) -> str:
    """Remove bracketed qualifiers that are SUBTITLES, not version markers.

    #825 (carlosjfcasero): the wishlist held 'Llamando a la tierra (Serenade
    From the Stars)' — the song's official subtitle — while the library track
    was the bare 'Llamando a la tierra'. The qualifier appears in no album or
    counterpart title, so :func:`strip_redundant_context_qualifiers` keeps it,
    and the length-ratio penalty then crushes an obviously-same song to ~0.14.
    The sync matcher reported it missing on every run (re-adding it to the
    wishlist) and the cleanup — same matcher — could never remove it.

    A qualifier is stripped only when ALL of:
      * its text does not appear in ``other_title`` (if it does, the direct
        comparison already handles it);
      * it contains no version-marker token ('(Live)', '(Versión 1988)',
        '(Dueto 2007)' keep blocking — they are different recordings);
      * it introduces no digit token absent from ``other_title`` ('(Pt. 2)',
        '(2007)' are different releases, never subtitles).

    Inputs should be normalized the same way the caller compares them
    (lowercased / unidecode'd), like strip_redundant_context_qualifiers.
    """
    if not title:
        return title

    other = (other_title or "").casefold()
    other_tokens = set(_TOKEN_RE.findall(other))

    def _drop(match: re.Match) -> str:
        inner = match.group(1).strip().casefold()
        if not inner:
            return " "
        # Restated in the counterpart title — leave for the direct comparison.
        if re.search(r"\b" + re.escape(inner) + r"\b", other):
            return match.group(0)
        tokens = _TOKEN_RE.findall(inner)
        if any(t in _VERSION_MARKER_TOKENS for t in tokens):
            return match.group(0)
        if any(any(c.isdigit() for c in t) and t not in other_tokens for t in tokens):
            return match.group(0)
        return " "

    out = _QUALIFIER_RE.sub(_drop, title)
    return re.sub(r"\s+", " ", out).strip()


def numeric_tokens_differ(title_a: str, title_b: str) -> bool:
    """True when the digit-bearing tokens of two titles differ — 'Vol.4' vs
    'Vol.4.5', 'Album' vs 'Album 2'. A numeric difference is a different
    release (volume / part / sequel), never a '(Deluxe)'-style suffix:
    string similarity ('Vol.4' vs 'Vol.4.5' = 0.97) and token-subset checks
    both wave these through, which hung volume 4.5's cover art on volume 4
    (Sokhi). Shared digits on both sides ('1989' vs '1989 (Deluxe)') are
    fine.

    Tokenises on non-word runs but KEEPS word characters of every script, so a
    digit glued to a non-latin word stays its own digit-bearing token. Stripping
    to [a-z0-9] turned CJK into spaces, collapsing 'サウンドトラック2' to a bare
    '2' that a shared number elsewhere ('第2期' = season 2) already covered — so
    'Soundtrack' and 'Soundtrack2' both reduced to {'2'} and matched, hanging the
    wrong cover (Sokhi again)."""
    def _digit_tokens(text: str) -> frozenset:
        # \W is Unicode-aware for str: CJK/kana count as word chars, so a digit
        # stays attached to its word instead of collapsing to a bare '2'.
        tokens = re.sub(r"\W+", " ", (text or "").casefold()).split()
        return frozenset(t for t in tokens if any(c.isdigit() for c in t))

    return _digit_tokens(title_a) != _digit_tokens(title_b)


_DIGIT_RUN_RE = re.compile(r"\d+")
_YEAR_RUN_RE = re.compile(r"(?:19|20)\d{2}")


def _title_numbers(text: str) -> frozenset:
    out = set()
    for run in _DIGIT_RUN_RE.findall(text or ""):
        # a year is a remaster or edition date, not which release it is
        if _YEAR_RUN_RE.fullmatch(run):
            continue
        out.add(run.lstrip("0") or "0")
    return frozenset(out)


def numbers_conflict(title_a: str, title_b: str) -> bool:
    """True when both titles carry numbers and they say different things.

    'Group Therapy 696' is never 'Group Therapy 699', and 'Messages Pt. 1
    [ABGT696]' is never 'Messages Pt. 4 [ABGT696]' (#2134). char similarity
    scores those 0.94 to 0.98, so every fuzzy matcher waved them through.

    looser than :func:`numeric_tokens_differ` on purpose, so it is safe in
    the shared matchers: digit runs only ('abgt696' and '696' agree, '01' is
    '1'), years are ignored, a side with no numbers never conflicts, and one
    side holding extra numbers is fine ('No. 9' vs 'No. 9, Op. 125', a file
    name's '[24-96]'). it only fires when each side has a number the other
    lacks."""
    a = _title_numbers(title_a)
    b = _title_numbers(title_b)
    if not a or not b:
        return False
    return not (a <= b or b <= a)


def base_title_before_dash(title: str) -> str:
    """The base title before Spotify's ' - <qualifier>' version separator.

    Spotify renders versions as 'Calma - Remix' / 'Song - Radio Edit' /
    'Track - Remastered 2019'. Libraries (and the files people actually have)
    very often store just the base — 'Calma' — so a literal search for
    'Calma - Remix' finds nothing and the OR-fuzzy fallback then floods on the
    common qualifier word ('remix' matches every remix). This returns the base
    ('Calma') for a base-title search fallback. Splits on the FIRST ' - ' (the
    spaced hyphen is Spotify's separator; a bare hyphen inside a word is left
    alone). Returns the title unchanged when there's no separator."""
    if not title:
        return title
    idx = title.find(' - ')
    return title[:idx].strip() if idx > 0 else title


def _content_text(text: str) -> str:
    return " ".join(t for t in _TOKEN_RE.findall(_fold(text)) if t not in _TITLE_STOPWORDS)


def _fuzzy_pair_holds(
    search_clean: str,
    db_clean: str,
    sim: float,
    similarity_fn: Callable[[str, str], float],
    threshold: float,
) -> bool:
    """Second look at a fuzzy pair that already cleared the char floor.

    #1292: 'The Noose' matched 'The Doomed' at 0.74 and the import page called
    it already in the library. the shared 'the ' is most of that score, so the
    words that actually name the song have to clear the floor on their own
    ('noose'/'doomed' = 0.55). 'Grey'/'Gray' and 'Tonite'/'Tonight' have no
    stopword to lean on and score the same either way.
    """
    if not titles_plausibly_same(search_clean, db_clean, sim):
        return False
    a, b = _content_text(search_clean), _content_text(db_clean)
    if not a or not b:
        return True
    return similarity_fn(a, b) >= threshold


def choose_best_title_candidate(
    search_norm: str,
    search_clean: str,
    candidates: Iterable[tuple[str, str, T]],
    similarity_fn: Callable[[str, str], float],
    *,
    threshold: float = 0.7,
) -> T | None:
    """Pick the best title candidate instead of the first acceptable one.

    Several UI/library paths strip parenthetical qualifiers for fallback matching,
    so both ``Ratata`` and ``Ratata (Afro Bros Remix)`` clean to ``ratata``.
    A first-match loop can therefore select the remix for a bare-title request
    when DB order happens to put the remix first. Rank exact normalized title
    matches before cleaned-title fallbacks, then fuzzy matches.
    """
    best_payload: T | None = None
    best_rank: tuple[float, float, float] | None = None

    for db_norm, db_clean, payload in candidates:
        if search_norm == db_norm:
            rank = (0, 0.0, abs(len(search_norm) - len(db_norm)))
        elif search_clean == db_clean:
            rank = (1, 0.0, abs(len(search_norm) - len(db_norm)))
        else:
            sim = max(similarity_fn(search_norm, db_norm), similarity_fn(search_clean, db_clean))
            if sim < threshold:
                continue
            if not _fuzzy_pair_holds(search_clean, db_clean, sim, similarity_fn, threshold):
                continue
            rank = (2, -sim, abs(len(search_norm) - len(db_norm)))

        if best_rank is None or rank < best_rank:
            best_rank = rank
            best_payload = payload

    return best_payload


def bounded_ratio(threshold: float, matchers: dict | None = None) -> Callable[[str, str], float]:
    """SequenceMatcher.ratio() that skips the full compare when the cheap
    upper bounds already fall under ``threshold`` (it answers 0.0 then).
    every caller of the similarity only asks ">= threshold", so the answer
    is the same and a miss costs a length check instead of an alignment.
    ``matchers`` keeps one matcher per right-hand string between calls (the
    candidate side, indexed once instead of once per search title)."""
    from difflib import SequenceMatcher

    if matchers is None:
        matchers = {}

    def ratio(left: str, right: str) -> float:
        total = len(left) + len(right)
        # real_quick_ratio() without building the matcher (that build indexes
        # every character of ``right`` and is most of the cost)
        if not total or 2.0 * min(len(left), len(right)) / total < threshold:
            return 1.0 if not total else 0.0
        if acceleration.native is not None and total < 200:
            return _ratio(left, right)
        sm = matchers.get(right)
        if sm is None:
            sm = matchers[right] = SequenceMatcher(None, right, right)
        sm.set_seq1(left)
        if sm.quick_ratio() < threshold:
            return 0.0
        return sm.ratio()

    return ratio


class TitleCandidatePool(Generic[T]):
    """choose_best_title_candidate over one candidate list, asked many times
    (a page of titles against one artist's catalogue). exact and cleaned
    titles are dict lookups, picked the way the full scan picks them; only a
    title with neither falls back to the fuzzy scan."""

    def __init__(self, candidates: Iterable[tuple[str, str, T]]):
        self.candidates = list(candidates)
        self._norm: dict = {}
        self._clean: dict = {}
        self._matchers: dict = {}
        for entry in self.candidates:
            self._norm.setdefault(entry[0], entry)
            self._clean.setdefault(entry[1], []).append(entry)

    def best(self, search_norm: str, search_clean: str, *, threshold: float = 0.7) -> T | None:
        hit = self._norm.get(search_norm)
        if hit is not None:
            return hit[2]
        same = self._clean.get(search_clean)
        if same:
            # the scan's rank: closest length to the search title, first on a tie
            return min(same, key=lambda e: abs(len(search_norm) - len(e[0])))[2]
        return choose_best_title_candidate(
            search_norm, search_clean, self.candidates, bounded_ratio(threshold, self._matchers),
            threshold=threshold)


__all__ = [
    "bounded_ratio",
    "TitleCandidatePool",
    "titles_plausibly_same",
    "is_trailing_version_qualifier",
    "strip_redundant_context_qualifiers",
    "strip_subtitle_qualifiers",
    "numeric_tokens_differ",
    "numbers_conflict",
    "base_title_before_dash",
    "choose_best_title_candidate",
    "another_number",
    "another_version",
    "bare_name",
    "maybe_another_cut",
    "names_apart",
    "recording_version_markers",
    "says_no_more",
]
