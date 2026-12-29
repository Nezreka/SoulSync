"""Shared audio-verification decision core (pure; no file/DB I/O).

Single source of truth for normalization + the PASS/SKIP/FAIL decision used by
BOTH import-time verification (``core/acoustid_verification.py``) and the library
scan (``core/repair_jobs/acoustid_scanner.py``). Historically each path had its
own ``_normalize`` and decision branches that drifted apart and produced
inconsistent results (a correct cross-script anime-OST track passed at import but
was false-flagged by the scan). Centralising the decision here means the
thresholds, normalization, alias-aware comparison, cross-script handling, version
gate and duration guard are defined exactly once.
"""

import math
import re
import unicodedata
from dataclasses import dataclass
from core.acceleration import ratio
from enum import Enum
from typing import Any, List, Optional

from core.text.title_match import (
    another_number,
    is_trailing_version_qualifier,
    maybe_another_cut,
    names_apart,
    says_no_more,
)
from utils.logging_config import get_logger

logger = get_logger("audio_verification")

# Thresholds — the single definition both paths share.
MIN_ACOUSTID_SCORE = 0.80       # Minimum fingerprint score to trust a match.
TITLE_MATCH_THRESHOLD = 0.70    # Title similarity to consider a match.
ARTIST_MATCH_THRESHOLD = 0.60   # Artist similarity to consider a match.
CLEAR_MISMATCH_THRESHOLD = 0.30  # Below this artist sim = clear wrong song.
# Spotify's version separator is a SPACED dash (' - Remastered 2011'), so the
# rule needs whitespace next to the dash — with `\s*` a bare intra-word hyphen
# matched and 'Post-Remix' normalized to 'post'. ONE side is enough, and has to
# be: real catalogue rows write ']- Single' ('Cold Water … [Anirudh Diwali
# Edition]- Single'), where the bracket strip has already eaten the space in
# front. En/em dashes appear in the same role in provider metadata.
# The dash class covers what real metadata actually writes: ASCII hyphen, the
# unicode hyphen/en/em dashes, the minus sign, and the FULLWIDTH hyphen-minus a
# Japanese tagger produces (残酷な天使のテーゼ － Instrumental).
_DASH_CHARS = r"\-‐‑‒–—―−－"
# The qualifier may carry ONE optional trailing dash: provider metadata wraps
# subtitles as '-Blue Forest Version-' (#1627), and the old dash-free-to-$ rule
# left those normalizing differently from their '(…)' twin. The OPENING
# delimiter keeps its whitespace-adjacency requirement — loosening that
# reintroduces the 'Post-Remix' → 'post' over-strip the comment above
# documents.
_DASH_QUALIFIER_RE = re.compile(
    rf"(?:\s[{_DASH_CHARS}]\s*|\s*[{_DASH_CHARS}]\s)"
    rf"(?P<qualifier>[^{_DASH_CHARS}]+)(?:[{_DASH_CHARS}])?$"
)
# Tilde/wave-dash-wrapped version qualifiers ('~Acoustic~', '〜Live〜',
# '～Remaster～'). A SEPARATE pattern, not a widened _DASH_CHARS: a bare '~'
# inside a title (stylized spellings) must never become a strip delimiter —
# only the explicit open+close pair strips, and only when the wrapped text
# reads as a version qualifier.
_TILDE_CHARS = r"~〜～"
_TILDE_QUALIFIER_RE = re.compile(
    rf"\s[{_TILDE_CHARS}](?P<qualifier>[^{_TILDE_CHARS}]+)[{_TILDE_CHARS}]\s*$"
)


def _version_tail_match(s: str):
    """The trailing version-tail annotation on ``s``, if any.

    The dash form (' - Remastered 2011', '-Blue Forest Version-') or a
    tilde/wave-dash-wrapped form ('~Acoustic~', '〜Live〜'). The caller still
    gates on :func:`is_trailing_version_qualifier`, and ``similarity`` still
    scores the un-stripped reading too — a wrong strip costs a few points,
    never a quarantine.
    """
    match = _DASH_QUALIFIER_RE.search(s)
    if match is None:
        match = _TILDE_QUALIFIER_RE.search(s)
    return match


class Decision(Enum):
    PASS = "pass"
    SKIP = "skip"
    FAIL = "fail"


@dataclass
class Outcome:
    decision: Decision
    title_sim: float = 0.0
    artist_sim: float = 0.0
    matched_title: str = ""
    matched_artist: str = ""
    reason: str = ""
    #: a FAIL that the length of the file says too, not the names alone
    by_length: bool = False


def _finish_normalization(s: str) -> str:
    s = re.sub(r'\s*-\s*from\s+.+$', '', s, flags=re.IGNORECASE)
    # Path/separator punctuation -> space so a title keeps matching a source
    # filename that substituted '_' for an illegal '/' or ':' (#851): the on-disk
    # "You See Big Girl _ T_T" must normalize the same as "You See Big Girl / T:T".
    # Done before the strip below so they become word boundaries, not joins.
    s = re.sub(r'[\\/:_]+', ' ', s)
    # Drop remaining punctuation but keep word chars (incl. CJK) + spaces.
    s = re.sub(r'[^\w\s]', '', s)
    return re.sub(r'\s+', ' ', s).strip()


def _normalized_readings(text: str) -> tuple:
    """``(canonical, verbatim)`` normalized forms of ``text``.

    ``verbatim`` is ``None`` unless a ``' - <qualifier>'`` version tail was
    actually dropped, in which case it is the same normalization with the tail
    kept. No token rule can tell ``Taylor Swift - Long Live`` (artist + title)
    from ``Halo - Long Live`` (title + version tag) — both end in a version
    marker — so :func:`similarity` scores both readings and keeps the better
    one. That is what stops the strip from being load-bearing: a wrong strip
    costs a few points instead of collapsing a real title to the artist name
    and quarantining a correct file.

    When stripping would remove the entire string (a bracket-only title like
    ``[untitled]``), the annotation IS the title, so the content is kept
    (``untitled``) instead of collapsing to ``""`` (#1353).
    """
    if not text:
        return "", None
    s = text.lower().strip()
    original = s
    # Annotations that are metadata, not core identity.
    s = re.sub(r'\s*\([^)]*\)', '', s)
    s = re.sub(r'\s*\[[^\]]*\]', '', s)
    s = re.sub(r'\s*<[^>]*>', '', s)
    # Trailing featuring / version tags.
    s = re.sub(r'\s+(?:feat\.?|ft\.?|featuring)\s+.*$', '', s, flags=re.IGNORECASE)
    tail = _version_tail_match(s)
    if tail and is_trailing_version_qualifier(tail.group("qualifier")):
        canonical = _finish_normalization(s[:tail.start()].rstrip())
        verbatim = _finish_normalization(s)
        if not canonical:
            # The base title may have been entirely inside brackets. Recover
            # it before scoring either the stripped or the verbatim reading.
            original_tail = _version_tail_match(original)
            base = original[:original_tail.start()].rstrip() if original_tail else original
            canonical = _finish_normalization(base) or base
            verbatim = _finish_normalization(original) or original
        return (
            canonical,
            verbatim,
        )
    canonical = _finish_normalization(s)
    if canonical:
        return canonical, None
    # #1353: a bracket-only annotation is the whole title. Preserve a
    # punctuation-only title too, so it stays distinct from other titles.
    return _finish_normalization(original) or original, None


def normalize(text: str, *, strip_version_tail: bool = True) -> str:
    """Normalize a title/artist for comparison.

    lowercase; strip ``()`` / ``[]`` / ``<>`` annotations (version tags,
    performer credits like ``<Vocal: MIKA KOBAYASHI>``); strip trailing
    version / featuring tags; KEEP CJK characters (``\\w`` is unicode-aware) so
    Japanese/Chinese/Korean titles produce a comparable form instead of an empty
    string; collapse whitespace. When stripping would remove the whole string
    (``[untitled]``), the bracket content is kept — the annotation is the title
    (#1353).

    ``strip_version_tail=False`` keeps a ``' - <qualifier>'`` tail — the second
    reading :func:`similarity` scores, see :func:`_normalized_readings`.
    """
    canonical, verbatim = _normalized_readings(text)
    if not strip_version_tail and verbatim is not None:
        return verbatim
    return canonical


def _annotations_kept(text: str) -> str:
    """``text`` with its brackets and spaced dashes read as plain words.

    "Night Train - Live Studio Ver. 2" and "Night Train (live studio ver. 2)" are
    one title written two ways (a store's dash tail, MusicBrainz's brackets),
    but the canonical reading strips only the bracketed one when the dash tail
    is not a known version qualifier: 41%, and a library scan reported the file
    as a wrong download. Compared only against the same reading of the other
    side, so it can lift two spellings of one title, never a bare title to a
    longer one."""
    if not text:
        return ""
    s = text.lower()
    s = re.sub(r'[()\[\]<>{}]', ' ', s)
    s = re.sub(r'\s+[-–—~〜]+\s+', ' ', s)
    return _finish_normalization(s)


def similarity(a: str, b: str) -> float:
    """Similarity (0.0–1.0) between two strings after normalization.

    Scored across both readings of each side (see :func:`_normalized_readings`),
    best pairing wins. Only a stripped dash tail produces a second reading, so
    the common path is the single comparison it has always been. The readings
    with the annotations kept (:func:`_annotations_kept`) are compared with
    each other as well.
    """
    va = [v for v in _normalized_readings(a) if v]
    vb = [v for v in _normalized_readings(b) if v]
    if not va or not vb:
        return 0.0
    best = 0.0
    for na in va:
        for nb in vb:
            if na == nb:
                return 1.0
            best = max(best, ratio(na, nb))
    ka, kb = _annotations_kept(a), _annotations_kept(b)
    if ka and kb and best < 1.0:
        if ka == kb:
            return 1.0
        # no better than the titles in front of it: "Fly - Live at Wembley
        # Stadium 1986" and "Cry (live at Wembley Stadium 1986)" are alike
        # only in where they were sung
        ta, tb = _before_annotation(a), _before_annotation(b)
        if ta and tb:
            best = max(best, min(ratio(ka, kb), ratio(ta, tb)))
    return best


def _before_annotation(text: str) -> str:
    """the title itself, up to its first bracket or spaced dash"""
    return _finish_normalization(re.split(r'[(\[<{]|\s[-–—~〜]+\s', (text or "").lower(), maxsplit=1)[0])


_match_engine = None


def _detect_title_version(title: str) -> str:
    """Version label ('original'/'instrumental'/'live'/'remix'/...) for a title."""
    global _match_engine
    if not title:
        return 'original'
    if _match_engine is None:
        from core.matching_engine import MusicMatchingEngine
        _match_engine = MusicMatchingEngine()
    version_type, _ = _match_engine.detect_version_type(title)
    # an explicit cut is the recording musicbrainz lists under the bare title
    # (it never writes "explicit" in a recording title), so for verification
    # it's the original. deezer names whole albums "(Album Version Explicit)",
    # and every track of one was quarantined as the wrong version (#1579).
    # the clean edit is the one that really differs and stays strict. ranking
    # (#923) keeps the explicit type, it reads detect_version_type directly
    if version_type in _SAME_RECORDING_AS_ORIGINAL:
        return 'original'
    return version_type


# version labels that name the same recording as the bare title
_SAME_RECORDING_AS_ORIGINAL = frozenset({'explicit'})


def _alias_aware_artist_sim(expected_artist: str, actual_artist: str,
                            aliases: Optional[Any] = None) -> float:
    """Best artist similarity across direct, multi-artist credit, and alias
    comparisons.

    Multi-artist credits (e.g. ``Cartoon`` vs ``Jéja, Cartoon & Daniel Levi``)
    are always evaluated through :func:`artist_names_match` even when no
    aliases are supplied or MusicBrainz has none for the artist — keeping the
    happy path lookup-free while never bypassing credit splitting.
    ``aliases`` is an iterable of alias strings, or a callable resolving them
    lazily (only invoked when the non-alias comparison falls below threshold).
    """
    from core.matching.artist_aliases import artist_names_match

    matched, direct = artist_names_match(
        expected_artist, actual_artist, aliases=None,
        threshold=ARTIST_MATCH_THRESHOLD, similarity=similarity,
    )
    if not matched and _same_name_in_one_script(expected_artist, actual_artist):
        return 1.0
    if matched or aliases is None:
        return direct
    resolved = aliases() if callable(aliases) else aliases
    if not resolved:
        return direct
    _matched, score = artist_names_match(
        expected_artist, actual_artist, aliases=resolved,
        threshold=ARTIST_MATCH_THRESHOLD, similarity=similarity,
    )
    # Diagnostic: an alias rescued a comparison direct similarity would have
    # failed. INFO since it's a user-visible decision (PASS instead of FAIL).
    if score >= ARTIST_MATCH_THRESHOLD and direct < ARTIST_MATCH_THRESHOLD:
        from core.matching.artist_aliases import best_alias_match
        winner, _ = best_alias_match(
            expected_artist, actual_artist, resolved, similarity=similarity,
        )
        logger.info(
            "Artist alias rescued comparison: expected=%r vs actual=%r "
            "(direct sim=%.2f, alias %r → score=%.2f)",
            expected_artist, actual_artist, direct, winner, score,
        )
    if score < CLEAR_MISMATCH_THRESHOLD:
        score = max(score, _partial_credit_floor(expected_artist, actual_artist, resolved))
    return score


def _name_in_both_scripts(name: str) -> tuple:
    """``("二口魔菜", "Futakuchi Mana")`` for "二口魔菜 Futakuchi Mana", else ().

    Only a name that is one run of each script: a credit that joins two acts
    ("初音ミク & Kagamine Rin") or a word that mixes both is not one."""
    words = str(name or "").split()
    native = []
    for word in words:
        letters = [c for c in word if c.isalpha()]
        latin = [c for c in letters if ord(c) < 0x250]
        if not letters or (latin and len(latin) != len(letters)) or word.casefold().strip(".") in _CREDIT_WORDS:
            return ()
        native.append(not latin)
    turns = [i for i in range(1, len(words)) if native[i] != native[i - 1]]
    if len(turns) != 1:
        return ()
    return " ".join(words[:turns[0]]), " ".join(words[turns[0]:])


_CREDIT_WORDS = frozenset({"feat", "ft", "featuring", "with", "and", "vs", "x", "cv", "presents", "dj", "mc"})


def _same_name_in_one_script(a: str, b: str) -> bool:
    """Whether one side writes the artist in both scripts and the other in one
    of them: the source says "二口魔菜 Futakuchi Mana", MusicBrainz "二口魔菜"
    (#2956). The half has to be the other name, letter for letter."""
    halves_a, halves_b = _name_in_both_scripts(a), _name_in_both_scripts(b)
    if not halves_a and not halves_b:
        return False
    names_a = {normalize(n) for n in (halves_a or (a,))} - {""}
    names_b = {normalize(n) for n in (halves_b or (b,))} - {""}
    return any(len(name) > 1 for name in names_a & names_b)


def _partial_credit_floor(expected_artist: str, actual_artist: str, aliases) -> float:
    """CLEAR_MISMATCH_THRESHOLD when one name in a multi-artist credit came
    close (at least that score, against the expected artist or an alias),
    else 0.

    A near-miss token no longer raises the artist score (#2788), but on this
    path it used to, and that kept a correct file ambiguous (SKIP) instead of
    a clear mismatch (FAIL, quarantined, never retried): "Adele" against
    "Glee Cast, Lea Michele, Naya Rivera & Adele Adkins". The floor keeps
    those at SKIP without lifting anything toward PASS."""
    from core.matching.artist_aliases import split_artist_credit

    credits = split_artist_credit(actual_artist)
    if len(credits) < 2:
        return 0.0
    names = [expected_artist, *(str(a) for a in aliases if a)]
    near = any(similarity(name, credit) >= CLEAR_MISMATCH_THRESHOLD
               for name in names for credit in credits)
    return CLEAR_MISMATCH_THRESHOLD if near else 0.0


def _find_best_title_artist_match(recordings, expected_title, expected_artist,
                                  aliases=None, file_duration_s=None):
    """Return (best_recording, title_sim, artist_sim) — title weighted higher.

    Ties are broken in favour of a candidate whose VERSION matches the expected
    one. `normalize` deliberately strips bracketed version tags, so "Celebrity"
    and "Celebrity (karaoke)" both score title_sim 1.0 against an expected
    "Celebrity" — an exact tie. With a strict `>` the winner was simply whichever
    MusicBrainz happened to list first, and `evaluate`'s version gate then failed
    on it and reported "Wrong download: 'Celebrity' is actually 'Celebrity
    (karaoke)'" — for a file that is perfectly correct, with the matching
    recording sitting in the same candidate list (#1132).

    Reversing the candidate order flipped the verdict between FAIL and PASS,
    which is what makes this a bug rather than a judgement call.

    A draw that is left goes to the recording that runs the file's length: a
    DJ edit and a radio edit of one song tie too, and only one of them is what
    was fingerprinted (#3039).
    """
    from core.matching.acoustid_candidates import durations_agree, recording_seconds
    expected_version = _detect_title_version(expected_title or '')
    best_rec = None
    best_title_sim = 0.0
    best_artist_sim = 0.0
    best_key = None
    for rec in recordings:
        title = rec.get('title') or ''
        artist = rec.get('artist') or ''
        title_sim = similarity(expected_title, title)
        artist_sim = _alias_aware_artist_sim(expected_artist, artist, aliases)
        combined = (title_sim * 0.6) + (artist_sim * 0.4)
        # Similarity dominates; version agreement only settles a draw.
        key = (combined, 1 if _detect_title_version(title) == expected_version else 0,
               1 if durations_agree(file_duration_s, recording_seconds(rec)) else 0,
               0 if _another_cut(expected_title, title) else 1)
        if best_key is None or key > best_key:
            best_key = key
            best_rec = rec
            best_title_sim = title_sim
            best_artist_sim = artist_sim
    return best_rec, best_title_sim, best_artist_sim


def _release_title_identity_match(expected_title, recordings, expected_version,
                                  *, fingerprint_score, accept_version=None):
    """``(recording, alternate_title, source)`` when MusicBrainz lists the
    expected title as a title of one of the fingerprinted recordings on
    another release (``source == 'release'``) or as a recording alias
    (``source == 'alias'``), else ``None``.

    AcoustID reports a recording under its canonical MusicBrainz title, but
    the same recording is sold under different track titles on different
    releases — regional editions routinely retitle it. The English release
    of a Genshin Impact soundtrack calls one recording "Myriad Sins"; the
    recording's canonical title, and the only one AcoustID lists, is the
    Chinese "众罪如霜露", and its artist credit there is the group HOYO-MiX
    where the expected metadata names the composer — so title similarity
    scored 0% and artist 11% and a correct file was reported as a wrong
    download (#1700). String similarity between two languages' titles for
    the SAME recording carries no information, but here the question can
    be answered outright instead of scored: a recording's ``alternate_titles``
    all name THIS recording (they were resolved from its MusicBrainz ID),
    so an exact match against one of them is identity, not similarity.

    Conservative on purpose — identity is only claimed when every gate
    agrees, because a PASS here overrides a clear artist mismatch:

    - the fingerprint itself must be strong in absolute terms
      (``fingerprint_score`` >= MIN_ACOUSTID_SCORE), not merely the best
      of a weak bunch;
    - only the fingerprint's TOP-scoring candidates can establish it,
      the top must be a SINGLE distinct recording, and the fingerprint
      must not be ambiguous (:func:`fingerprint_is_ambiguous`): a stray
      low-scored or mis-linked candidate naming the expected title
      proves nothing about this file, and a tied top — even two
      recordings sharing one canonical title, an original and a cover —
      is a coin flip this check must not call;
    - the candidate must have a canonical title at all: a title-less
      AcoustID result has no name for an alternate to be alternate TO;
    - only an ALTERNATE title counts. The canonical title is what the
      ordinary title/artist comparison already judges, so a same-title
      cover by a different artist fails exactly as before;
    - the match must be exact under :func:`_recording_identity`, which
      KEEPS version qualifiers — "Song (Piano Version)" on another
      release is not the expected "Song", however the bracket-stripping
      similarity score reads it;
    - the recording's own version (its canonical title's label) and the
      alternate's version label must each agree with the expected one —
      a release that dropped the "(Instrumental)" qualifier from its
      track listing does not un-instrumental the recording — unless the
      caller asked for that version on purpose (``accept_version``, the
      same loosening the version gate applies). With ``accept_version``
      set, the two labels may therefore straddle it (canonical carries
      the asked-for version, the alternate the bare title): that is the
      version gate's own semantics — the recording's version is what was
      fetched on purpose, the alternate is only the name bridge.

    Known and accepted masking, in the open like this module's other
    trade-offs: no artist evidence is required. For the reported shape
    none exists anywhere — MusicBrainz credits the group on every
    release while the provider credits the composer — so requiring some
    would make the rescue impossible. What keeps a wrong file from being
    blessed instead is the conjunction above: the wrong file's recording
    must be the fingerprint's unambiguous top match AND carry the
    expected title, qualifier for qualifier, as its own title on another
    release. A skipped wrong file costs a download slot; a failed right
    file is quarantined and never retried.
    """
    if not expected_title or not recordings:
        return None
    # A non-finite fingerprint score (NaN / inf arriving via remote JSON,
    # where 1e999 and NaN parse to them) is no score at all: NaN compares
    # False against the floor and inf clears every top-score gate, so
    # both are treated as absent rather than as evidence.
    fp_score = fingerprint_score if isinstance(
        fingerprint_score, (int, float)) else 0.0
    if not math.isfinite(fp_score) or fp_score < MIN_ACOUSTID_SCORE:
        return None
    if fingerprint_is_ambiguous(recordings):
        return None

    def _finite_score(rec):
        score = rec.get('score')
        if isinstance(score, (int, float)) and math.isfinite(score):
            return float(score)
        return None

    scored = [s for s in (_finite_score(r) for r in recordings)
              if s is not None]
    top_score = max(scored) if scored else None
    expected_identity = _recording_identity(expected_title)
    if not expected_identity:
        return None

    def _top_group_key(rec):
        return (
            rec.get('mbid') or '',
            _recording_identity(rec.get('title') or ''),
            _recording_identity(rec.get('artist') or ''),
        )

    # The candidates identity may draw on: the top-scoring group, or —
    # when no candidate carries a usable score — every candidate (an
    # unscored list must not bypass the unique-top gate below: a
    # same-title original/cover pair is a coin flip scored or not).
    if top_score is not None:
        eligible = [r for r in recordings
                    if _finite_score(r) is not None
                    and _finite_score(r) >= top_score]
    else:
        eligible = list(recordings)
    if len({_top_group_key(r) for r in eligible}) > 1:
        return None
    gated = []
    for rec in eligible:
        if not (rec.get('title') or '').strip():
            continue
        canonical_version = _detect_title_version(rec.get('title') or '')
        if (canonical_version != expected_version
                and canonical_version != accept_version):
            continue
        gated.append((rec, _recording_identity(rec.get('title') or '')))
    # Release track titles are the strong evidence and are checked
    # first — across ALL eligible candidates, so a release listing on
    # one copy is never reported as an alias match from another copy.
    # Recording aliases are also official alternate names for the
    # recording, but crowd-sourced and weaker, so they are only
    # consulted when no release title identifies it — and the caller
    # reports which kind matched, so the PASS reason never claims a
    # release listing for what was an alias.
    for key, source in (('alternate_titles', 'release'),
                        ('alias_titles', 'alias')):
        for rec, canonical_identity in gated:
            alternates = rec.get(key) or []
            if not isinstance(alternates, (list, tuple)):
                continue
            for alt in alternates:
                if not isinstance(alt, str) or not alt:
                    continue
                if _recording_identity(alt) == canonical_identity:
                    continue
                alt_version = _detect_title_version(alt)
                if (alt_version != expected_version
                        and alt_version != accept_version):
                    continue
                if _recording_identity(alt) == expected_identity:
                    return rec, alt, source
    return None


def fingerprint_is_ambiguous(recordings: List[dict]) -> bool:
    """True when the fingerprint's best-scoring recordings name DIFFERENT songs.

    AcoustID returns results, and each result carries a whole LIST of MusicBrainz
    recordings that all share that result's single score (see
    ``acoustid.parse_lookup_result``). So "the top match" is frequently a tie
    between several recordings, and their order is just MusicBrainz's — not a
    ranking. Mature AcoustID entries accumulate mis-submitted links, so that tie
    can span genuinely different songs by the same artist.

    When that happens the fingerprint honestly cannot say which track this is,
    and any single "it's actually X" claim is a coin flip. #1132: a file of
    Chicago's "You're the Inspiration" was reported as "Saturday in the Park",
    and the reporter found "almost all suggestions are wrong" — different songs,
    or instrumental/karaoke/acoustic variants of the right one.

    Deciding whether the file is MISLABELLED is still sound (that asks whether
    ANY candidate matches, which ties don't affect). Only the claim about what
    the file actually IS has to be withheld.
    """
    if not recordings:
        return False
    scored = [r for r in recordings if r.get('score') is not None]
    if not scored:
        # No per-recording scores to compare — treat >1 distinct title as
        # ambiguous, since nothing distinguishes them.
        titles = {_recording_identity(r.get('title')) for r in recordings}
        titles.discard('')
        return len(titles) > 1
    top = max(r['score'] for r in scored)
    top_titles = {
        _recording_identity(r.get('title'))
        for r in scored if r['score'] >= top
    }
    top_titles.discard('')
    return len(top_titles) > 1


def _recording_identity(title: Optional[str]) -> str:
    """Case/punctuation-insensitive key for "is this the same RECORDING".

    Deliberately NOT `normalize`: that strips bracketed version tags (so
    "Song" and "Song (Instrumental)" collapse to one string — which is what
    makes the separate version gate necessary). Here an instrumental IS a
    different recording, and reporting one in place of the other is exactly
    what #1132 complained about, so the qualifier has to survive.
    """
    if not title:
        return ""
    s = str(title).lower().strip()
    s = re.sub(r'[^\w\s]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


_RADIO_EDIT_RE = re.compile(r'\bradio\s*(?:edit|version)\b', re.IGNORECASE)


def _only_a_radio_edit(title) -> bool:
    """the title says "(Radio Edit)" and nothing else about the cut. an
    instrumental or a remix cut for the radio is still another recording, and
    so is a clean edit"""
    rest, found = _RADIO_EDIT_RE.subn(' ', title or '')
    rest = re.sub(r'(?<=[(\[])\s+|\s+(?=[)\]])', '', rest)      # "(Clean Radio Edit)" is "(Clean)"
    return bool(found) and _detect_title_version(rest) == 'original'


def _length_backs_expected_version(best_rec, matched_version,
                                   file_duration_s, expected_duration_s,
                                   expected_version=None) -> bool:
    """Whether the file's length says it IS the version that was asked for,
    whatever the matched recording's title calls it (#1804).

    the file has to run the expected track's length, tight. then either the
    match is bare titled (musicbrainz files plenty of remixes and extended
    mixes under the bare title, 77 tiesto 'suburban train' recordings from 49s
    to 627s) or the matched recording runs a different length than the file,
    so its version label belongs to some other cut.

    a radio edit is the one label that also counts when the matched recording
    runs the file's length: the plain title was asked for at that length, so
    the source sells this very cut and only leaves the label out (#3039). an
    instrumental runs the original's length as a rule, that says nothing.

    known and accepted: a remix asked for and the original delivered at the
    same length to within a few seconds now skips instead of failing. a skipped
    wrong file stays retryable, a failed right file is quarantined.
    """
    from core.matching.acoustid_candidates import (
        duration_mismatches_strongly, durations_agree, recording_seconds,
    )
    if not durations_agree(file_duration_s, expected_duration_s):
        return False
    if matched_version == 'original':
        return True
    recording_s = recording_seconds(best_rec or {})
    if (expected_version == 'original' and _only_a_radio_edit((best_rec or {}).get('title'))
            and durations_agree(file_duration_s, recording_s)):
        return True
    return duration_mismatches_strongly(file_duration_s, recording_s)


def _another_cut(wanted: str, heard: str) -> bool:
    """is the title that was heard another song's or another cut's than the
    wanted one, or no more than alike?"""
    from core.library2.version_words import names_another_version
    return names_another_version(wanted, heard) or not _spelled_alike(wanted, heard)


def _spelled_alike(one: str, other: str) -> bool:
    """the same title, but for an accent, a dash or a typo"""
    def letters(text: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFKD", normalize(re.sub(r"[-‐‑–]", " ", text or "")))
                       if c.isalnum())
    return max(similarity(one, other), ratio(letters(one), letters(other))) >= 0.85


def _what_the_length_says(wanted: str, heard: str, file_s: Optional[float], expected_s: Optional[float],
                          source_s: Optional[float], *, version_settled: bool) -> tuple:
    """``(decision, reason)`` where the title that was heard isn't the wanted
    one, else None: a file is only the song when it is called so, or when it is
    as long as the song. "Song (Ultra Slowed)" was taken for the slowed one, and
    "Song" for its a cappella, by a title that is 100% alike without its
    brackets.

    - another length than the wanted one: it is the other recording
    - as long, but another song's name ("Song 2"): that can't be told
    - nobody knows how long it should be: neither can that, unless what was
      heard only leaves something out, as MusicBrainz often does

    ``version_settled``: the version gate has already looked at the two."""
    from core.matching.script_compat import is_cross_script_mismatch
    another = _another_cut(wanted, heard)
    if not (another or maybe_another_cut(wanted, heard)) or is_cross_script_mismatch(wanted, heard):
        return None
    fits = _fits(file_s, expected_s, source_s)
    if fits is False:
        return Decision.FAIL, (f"Another recording: AcoustID hears '{heard}', and the file runs "
                               f"{_clock(file_s)}, not {_clock(expected_s or source_s)}")
    if not another:
        return None
    if another_number(wanted, heard) or names_apart(wanted, heard):
        return Decision.SKIP, f"AcoustID hears '{heard}', which is another song's name"
    if fits is None and not version_settled and not (_spelled_alike(wanted, heard) and says_no_more(heard, wanted)):
        return Decision.SKIP, f"AcoustID hears '{heard}', and the length of the wanted song isn't known"
    return None


def _fits(file_s: Optional[float], expected_s: Optional[float], source_s: Optional[float]) -> Optional[bool]:
    """does the file run the wanted song's length? None when nobody knows it"""
    from core.matching.recording_length import same_length
    return same_length((file_s or 0) * 1000, (expected_s or source_s or 0) * 1000)


def _clock(seconds: Optional[float]) -> str:
    whole = round(seconds or 0)
    return f"{whole // 60}:{whole % 60:02d}"


def evaluate(expected_title: str, expected_artist: str,
             recordings: List[dict], *, fingerprint_score: float,
             aliases_provider: Optional[Any] = None,
             accept_version: Optional[str] = None,
             file_duration_s: Optional[float] = None,
             expected_duration_s: Optional[float] = None,
             source_length_s: Optional[float] = None) -> Outcome:
    """Decide PASS / SKIP / FAIL for a fingerprinted file against expected
    title/artist. Pure: no I/O. Shared by import verification and library scan.

    ``aliases_provider``: iterable or callable of expected-artist aliases
    (kanji/cyrillic/etc) used to bridge cross-script comparisons.

    A recording dict may carry ``alternate_titles`` (its track title on
    other releases) and ``alias_titles`` (its recording aliases): the
    other titles MusicBrainz lists for that same recording. An exact
    match between the expected title and one of those titles, under the
    gates in :func:`_release_title_identity_match`, is identity — the
    same recording under a different name (#1700) — and passes
    regardless of how the canonical title/artist strings score.

    ``accept_version``: a version label the caller went and fetched ON PURPOSE
    (Settings → prefer a version), so the version gate must not call it a wrong
    song. The source title says "Song" and the file really is "Song (Extended
    Mix)" — that difference is the point, not a fault. Only the version gate
    loosens; title and artist still have to agree, so a genuinely wrong song
    fails exactly as before. None (the default, and the library scan always)
    leaves the gate strict.

    ``file_duration_s``: the file's real length. a FAIL becomes a SKIP when
    every top match runs a wildly different length (a fingerprint collision).
    ``expected_duration_s``: the length the metadata source gives for the
    expected track. with the file running that length, a version mismatch
    the title alone can't settle skips instead of failing (#1804). leave it
    None when it isn't independent of the file (the library's own length can
    be; the scan passes the one kept from the import instead, #3039).
    ``source_length_s``: the length nearest to the file's among the sources the
    song is matched to. the matches were picked by the file, so this one only
    ever speaks against a file, never for it.
    """
    outcome = _evaluate(
        expected_title, expected_artist, recordings,
        fingerprint_score=fingerprint_score,
        aliases_provider=aliases_provider,
        accept_version=accept_version,
        file_duration_s=file_duration_s,
        expected_duration_s=expected_duration_s,
        source_length_s=source_length_s,
    )
    if outcome.decision == Decision.FAIL:
        from core.matching.acoustid_candidates import fingerprint_length_contradicts
        if fingerprint_length_contradicts(recordings, file_duration_s):
            return Outcome(
                Decision.SKIP, outcome.title_sim, outcome.artist_sim,
                outcome.matched_title, outcome.matched_artist,
                f"Fingerprint matches run a very different length than the file "
                f"({file_duration_s:.0f}s), looks like a fingerprint collision")
    return outcome


def _evaluate(expected_title, expected_artist, recordings, *, fingerprint_score,
              aliases_provider, accept_version, file_duration_s,
              expected_duration_s, source_length_s) -> Outcome:
    from core.matching.script_compat import is_cross_script_mismatch
    from core.matching.version_mismatch import is_acceptable_version_mismatch

    # No expected artist on record (legacy/compilation rows): compare on title
    # only — the old scanner treated this as artist-match=1.0 and a missing DB
    # value is no evidence the file is wrong.
    no_expected_artist = not normalize(expected_artist or '')

    best_rec, title_sim, artist_sim = _find_best_title_artist_match(
        recordings, expected_title, expected_artist, aliases_provider, file_duration_s,
    )
    if no_expected_artist:
        artist_sim = 1.0
    if not best_rec:
        return Outcome(Decision.SKIP, reason="No recordings with title/artist info")

    matched_title = best_rec.get('title', '?') or '?'
    matched_artist = best_rec.get('artist', '?') or '?'

    # Is each dimension's score EVIDENCE at all? A similarity between two
    # different writing systems carries no information — romaji vs kanji scores
    # 0.00 whether or not it names the same thing — so such a dimension is
    # UNKNOWN, never FAILED, and must never be what a FAIL rests on. Two
    # production findings came from ignoring that: a 100% fingerprint with a
    # 100% title match was reported as "Wrong download" because
    # 'Sawano Hiroyuki' vs '澤野弘之' scored 0.00 and 0.00 is below
    # CLEAR_MISMATCH_THRESHOLD. Same-script disagreement stays real evidence,
    # so a genuinely wrong artist or song fails exactly as before.
    title_comparable = not is_cross_script_mismatch(expected_title, matched_title)
    artist_comparable = not is_cross_script_mismatch(expected_artist, matched_artist)

    def out(dec, reason):
        return Outcome(dec, title_sim, artist_sim, matched_title, matched_artist, reason)

    def confirmed(heard, reason):
        # the version that was fetched on purpose has its own length
        said = None if accept_version and _detect_title_version(heard) == accept_version else _what_the_length_says(
            expected_title, heard, file_duration_s, expected_duration_s, source_length_s,
            version_settled=_detect_title_version(heard) != expected_version)
        if said is None:
            return out(Decision.PASS, reason)
        decision, why = said
        return Outcome(decision, similarity(expected_title, heard), artist_sim, heard, matched_artist, why,
                       by_length=decision == Decision.FAIL)

    # Version gate: original vs instrumental/live/remix is a real difference.
    expected_version = _detect_title_version(expected_title)
    matched_version = _detect_title_version(matched_title)

    # Same recording, different release title (#1700): MusicBrainz lists
    # the expected title as this recording's title on another release, so
    # the fingerprinted recording IS the expected song under a different
    # name. Checked BEFORE the version gate: the gate judges the
    # best-by-similarity recording, which may be a different candidate
    # entirely (an instrumental namesake at a lower fingerprint score),
    # and its verdict must not veto an identity established on the
    # fingerprint's own top candidate — the identity check applies the
    # version discipline to the identity recording itself (its canonical
    # and alternate labels must both agree), so nothing the gate guards
    # is weakened for the recording that actually identifies the file.
    # The title/artist string scores against the canonical title are not
    # evidence against identity established by the recording's own
    # MusicBrainz ID — a regional retitle can score 0% on title and name
    # a differently-credited artist while naming the same recording.
    identity = _release_title_identity_match(
        expected_title, recordings, expected_version,
        fingerprint_score=fingerprint_score,
        accept_version=accept_version)
    if identity is not None and not no_expected_artist:
        # no artist evidence is only waived for a retitle into another
        # script (the reported shape: chinese canonical, english release
        # title, composer vs group credit). a same-script retitle with a
        # mismatched artist is how a wrong song by someone else that one
        # release happens to list as "Intro" would get blessed.
        _id_rec = identity[0]
        _id_artist = _id_rec.get('artist') or ''
        if not (is_cross_script_mismatch(expected_title, _id_rec.get('title') or '')
                or is_cross_script_mismatch(expected_artist, _id_artist)
                or _alias_aware_artist_sim(expected_artist, _id_artist,
                                           aliases_provider) >= ARTIST_MATCH_THRESHOLD):
            identity = None
    if identity is not None:
        id_rec, id_alt, id_source = identity
        # Reported for the log/outcome only — plain similarity, NOT the
        # alias-aware score: resolving artist aliases can trigger a
        # DB/MusicBrainz lookup chain, and the identity decision does not
        # rest on this number, so it must not pay for it.
        id_artist_sim = 1.0 if no_expected_artist else similarity(
            expected_artist, id_rec.get('artist') or '')
        logger.info(
            "Release-title identity rescued comparison: expected=%r is a "
            "%s title of the fingerprinted recording %r by %r "
            "(canonical title %r, artist sim=%.2f)",
            expected_title, id_source, id_alt, id_rec.get('artist'),
            id_rec.get('title'), id_artist_sim,
        )
        if id_source == 'alias':
            id_reason = (
                f"Same recording under a different name: MusicBrainz lists "
                f"'{id_alt}' as an alias of this recording")
        else:
            id_reason = (
                f"Same recording under a different release title: "
                f"MusicBrainz lists this recording as '{id_alt}' on "
                f"another release")
        return Outcome(
            Decision.PASS,
            similarity(expected_title, id_alt),
            id_artist_sim,
            id_rec.get('title', '?') or '?',
            id_rec.get('artist', '?') or '?',
            id_reason,
        )

    if expected_version != matched_version:
        # the caller asked for this exact version, so the file reporting it is
        # the setting working, not a mismatch.
        _asked_for_it = bool(accept_version) and matched_version == accept_version
        if not _asked_for_it and not is_acceptable_version_mismatch(
            expected_version, matched_version,
            fingerprint_score=fingerprint_score,
            title_similarity=title_sim, artist_similarity=artist_sim,
        ):
            # same song, same artist, and the file runs the length of the
            # version we asked for. the title label is the weak side here
            if (title_sim >= TITLE_MATCH_THRESHOLD
                    and artist_sim >= ARTIST_MATCH_THRESHOLD
                    and _length_backs_expected_version(
                        best_rec, matched_version,
                        file_duration_s, expected_duration_s, expected_version)):
                return out(Decision.SKIP,
                           f"File runs the length of the expected "
                           f"({expected_version}) version, AcoustID lists it "
                           f"as '{matched_title}' ({matched_version})")
            wrong = out(Decision.FAIL,
                        f"Version mismatch: expected ({expected_version}) "
                        f"but file is ({matched_version}) — matched "
                        f"'{matched_title}' by '{matched_artist}'")
            wrong.by_length = _fits(file_duration_s, expected_duration_s, source_length_s) is False
            return wrong

    # Clean match.
    if title_sim >= TITLE_MATCH_THRESHOLD and artist_sim >= ARTIST_MATCH_THRESHOLD:
        return confirmed(matched_title,
                         f"Audio verified: matches '{matched_title}' by '{matched_artist}' "
                         f"(title {title_sim:.0%}, artist {artist_sim:.0%})")

    # Title matches, artist doesn't — cover/collab vs genuinely wrong.
    if title_sim >= TITLE_MATCH_THRESHOLD and artist_sim < ARTIST_MATCH_THRESHOLD:
        for rec in recordings:
            if _alias_aware_artist_sim(
                expected_artist, rec.get('artist', ''), aliases_provider,
            ) >= ARTIST_MATCH_THRESHOLD:
                return confirmed(matched_title,
                                 f"Expected artist found in AcoustID results: "
                                 f"'{rec.get('title', '?') or '?'}' by "
                                 f"'{rec.get('artist', '?') or '?'}'")
        if not artist_comparable:
            # The title already agrees and the artist score is unreadable, so
            # there is nothing here that says the file is wrong.
            #
            # Deliberate and known: a cover of the right song by a non-Latin
            # artist is a real wrong download and is unreportable through this
            # branch. Nothing cheap distinguishes it — MusicBrainz alias lists
            # are incomplete often enough that "the aliases did not match" is
            # not evidence either, and a fingerprint bar here would re-quarantine
            # the correct files this branch exists for. A matching title after a
            # matching fingerprint is corroboration; we take it.
            return out(Decision.SKIP,
                       f"Title matches and the artist is written in a different "
                       f"script, so the names cannot be compared: "
                       f"'{matched_title}' by '{matched_artist}' "
                       f"(expected '{expected_artist}')")
        if artist_sim < CLEAR_MISMATCH_THRESHOLD:
            # #1628: the "winner" is only the best-scoring recording, not the
            # only candidate — a Latin stray credit ('They Die', 0.20) can
            # outrank the real non-Latin artist (宇多田ヒカル, 0.00
            # cross-script) on the same matching title, and the 0.20 then
            # reads as a CLEAR mismatch. But a same-title recording whose
            # artist is cross-script-incomparable with the expected one is
            # exactly the shape this module already treats as "unknown, never
            # failed": the score says nothing about the names. Scan every
            # recording — if one names this title with an unreadable artist,
            # the FAIL would rest on a ranking accident, so stay silent
            # instead of quarantining.
            #
            # Accepted masking (deliberate trade-off, not a gap): this SKIP can
            # hide a genuinely wrong file — e.g. the file is really Hamasaki's
            # and a same-title 浜崎あゆみ recording exists, where the old code
            # FAILed. Unresolvable in principle: with the artist names
            # cross-script incomparable, nothing separates "expected artist,
            # unreadable credit" from "different artist, unreadable credit",
            # and failing on the title alone would re-quarantine the correct
            # files this change exists to protect. Same standing trade-off as
            # the module's other SKIP branches: a skipped wrong file stays
            # downloadable and retryable; a failed right file is quarantined
            # and never retried. The former costs a download slot, the latter
            # costs the track.
            for rec in recordings:
                if (similarity(expected_title, rec.get('title') or '')
                        >= TITLE_MATCH_THRESHOLD
                        and is_cross_script_mismatch(expected_artist,
                                                     rec.get('artist') or '')):
                    return out(Decision.SKIP,
                               f"Title matches and a same-title recording's "
                               f"artist ('{rec.get('artist')}') is written in a "
                               f"different script, so the names cannot be "
                               f"compared")
            return out(Decision.FAIL,
                       f"Audio mismatch: '{matched_title}' by '{matched_artist}' "
                       f"— expected artist not found")
        return out(Decision.SKIP,
                   f"Title matches but artist ambiguous (cover/collab?): closest "
                   f"match '{matched_title}' by '{matched_artist}' "
                   f"(artist {artist_sim:.0%})")

    # Title doesn't match — scan all recordings for a version-matched hit.
    def _title_sim(a, b):
        return similarity(a, b)

    def _artist_sim(ea, aa):
        return _alias_aware_artist_sim(ea, aa, aliases_provider)

    candidate = None
    for rec in recordings:
        if _detect_title_version(rec.get('title') or '') != expected_version:
            continue
        if (similarity(expected_title, rec.get('title') or '') >= TITLE_MATCH_THRESHOLD
                and _alias_aware_artist_sim(
                    expected_artist, rec.get('artist', ''), aliases_provider,
                ) >= ARTIST_MATCH_THRESHOLD):
            candidate = rec
            break
    if candidate is not None:
        return confirmed(candidate.get('title') or '',
                         f"Scan match found in AcoustID results: "
                         f"'{candidate.get('title', '?') or '?'}' by "
                         f"'{candidate.get('artist', '?') or '?'}'")

    # High-confidence / cross-script skips (don't quarantine a correct file).
    has_non_ascii = (any(ord(c) > 127 for c in (expected_title or ''))
                     or any(ord(c) > 127 for c in matched_title))
    language_script_skip = (fingerprint_score >= 0.95 and has_non_ascii
                            and artist_sim >= ARTIST_MATCH_THRESHOLD)
    high_confidence_strong_match_skip = (fingerprint_score >= 0.95
                                         and title_sim >= 0.80
                                         and artist_sim >= ARTIST_MATCH_THRESHOLD)
    cross_script_artist_skip = (fingerprint_score >= MIN_ACOUSTID_SCORE
                                and artist_sim >= ARTIST_MATCH_THRESHOLD
                                and not artist_comparable)
    # The title is the dimension that disagreed — but if it is written in
    # another script its score was never readable, and the artist either agrees
    # or is unreadable too. Nothing comparable disagrees, so no claim can be
    # made. `language_script_skip` above covered a slice of this behind a
    # fingerprint >= 0.95 bar, which left an ordinary 0.90 match on a
    # Japanese-titled track quarantined; the script signal does not depend on
    # how well the fingerprint scored.
    #
    # Known and accepted: when BOTH dimensions are unreadable there is no
    # evidence in either direction, so a genuinely wrong non-Latin download is
    # unreportable here. Re-adding a fingerprint bar for that case was tried and
    # reverted — it does not separate the two, because the score says nothing
    # about the NAMES. What it does instead is quarantine the correct file this
    # branch exists for: "Zankoku na Tenshi no These" by "Yoko Takahashi" against
    # 残酷な天使のテーゼ by 高橋洋子 at a perfectly ordinary 0.90 is the same
    # shape as a wrong one, and that is the direction that costs a user their
    # file. Silence is the safe half of an unanswerable question.
    incomparable_title_skip = (
        not title_comparable
        and (not artist_comparable or artist_sim >= ARTIST_MATCH_THRESHOLD)
    )
    if (language_script_skip or high_confidence_strong_match_skip
            or cross_script_artist_skip or incomparable_title_skip):
        return out(Decision.SKIP,
                   f"Likely same song in different language/script: "
                   f"matched '{matched_title}' by '{matched_artist}' "
                   f"(fingerprint {fingerprint_score:.0%})")

    return out(Decision.FAIL,
               f"Audio mismatch: file identified as '{matched_title}' by "
               f"'{matched_artist}', expected '{expected_title}' by '{expected_artist}'")
